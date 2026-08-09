"""Demo API surface: dataset reads and the dual-provider Copilot stream."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Literal
from uuid import UUID, uuid4

import httpx
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from app import auth, exports, importer, llm, ratelimit, tools
from app.db import get_connection, get_reader_connection
from app.queue import persist_and_enqueue_job
from app.settings import Settings

router = APIRouter(prefix="/api/v1", tags=["demo"])
MAX_TOOL_ROUNDS = 3

# One Copilot turn is tens of seconds of local inference; one import is a
# citydb-tool run over a file up to 512 MB. Both are per-account.
CHAT_LIMIT, CHAT_WINDOW_S = 10, 60
IMPORT_LIMIT, IMPORT_WINDOW_S = 5, 600
# Login is by IP, because a password guesser has no account yet.
LOGIN_LIMIT, LOGIN_WINDOW_S = 10, 300


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["ollama", "gemini"]
    dataset_id: str | None = Field(default=None, alias="datasetId")
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)


def config_of(request: Request) -> llm.CopilotConfig:
    return request.app.state.copilot_config


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


@router.post("/auth/login")
def login(
    body: LoginRequest, request: Request, response: Response,
    connection: Connection = Depends(get_connection),
) -> dict[str, Any]:
    client = request.client.host if request.client else "unknown"
    ratelimit.enforce(request, "login", client, LOGIN_LIMIT, LOGIN_WINDOW_S)
    secret = auth.session_secret(request)
    try:
        principal = auth.authenticate(connection, body.email, body.password)
    except auth.AuthError as error:
        raise HTTPException(status_code=401, detail=str(error)) from None
    # No connection.begin() here: authenticate() has already run a SELECT, which
    # autobegins the transaction, and begin() on an autobegun connection raises.
    auth.touch_last_login(connection, principal.user_id)
    connection.commit()
    response.set_cookie(
        auth.COOKIE_NAME, auth.issue_session(principal, secret),
        max_age=auth.SESSION_TTL_S, httponly=True, samesite="lax",
        # Secure would make the cookie unusable over plain http://127.0.0.1,
        # which is how the demo script runs. In deployment the reverse proxy
        # terminates TLS and every origin is https anyway.
        secure=request.url.scheme == "https", path="/",
    )
    return {"email": principal.email, "role": principal.role}


@router.post("/auth/logout")
def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"loggedOut": True}


@router.get("/auth/me")
def read_me(principal: auth.Principal = Depends(auth.current_principal)) -> dict[str, Any]:
    return {"email": principal.email, "role": principal.role}


@router.get("/datasets")
def read_datasets(
    connection: Connection = Depends(get_reader_connection),
    _: auth.Principal = Depends(auth.require_role("viewer")),
) -> dict[str, Any]:
    return {"datasets": tools.list_datasets(connection)}


@router.get("/datasets/{dataset_id}/summary")
def read_dataset_summary(
    dataset_id: str, connection: Connection = Depends(get_reader_connection),
    _: auth.Principal = Depends(auth.require_role("viewer")),
) -> dict[str, Any]:
    try:
        return tools.get_dataset_summary(connection, {"datasetId": dataset_id})
    except tools.ToolError as error:
        raise HTTPException(status_code=404, detail=str(error)) from None


@router.get("/datasets/{dataset_id}/objects/{gml_id}")
def read_object_details(
    dataset_id: str, gml_id: str, connection: Connection = Depends(get_reader_connection),
    _: auth.Principal = Depends(auth.require_role("viewer")),
) -> dict[str, Any]:
    try:
        return tools.get_building_details(connection, {"datasetId": dataset_id, "gmlId": gml_id})
    except tools.ToolError as error:
        raise HTTPException(status_code=404, detail=str(error)) from None


@router.get("/datasets/{dataset_id}/buildings")
def read_building_footprints(
    dataset_id: str, connection: Connection = Depends(get_reader_connection),
    _: auth.Principal = Depends(auth.require_role("viewer")),
) -> dict[str, Any]:
    try:
        return tools.building_footprints(connection, tools.dataset_uuid({"datasetId": dataset_id}))
    except tools.ToolError as error:
        raise HTTPException(status_code=404, detail=str(error)) from None


TILE_MEDIA_TYPES = {".json": "application/json", ".glb": "model/gltf-binary",
                    ".subtree": "application/octet-stream", ".b3dm": "application/octet-stream"}


@router.get("/datasets/{dataset_id}/tiles/{tile_path:path}")
def read_tile(
    dataset_id: str, tile_path: str, request: Request,
    connection: Connection = Depends(get_reader_connection),
    _: auth.Principal = Depends(auth.require_role("viewer")),
) -> Response:
    """Serve one file of a dataset's ready 3D Tiles cache.

    The cache is application-owned and disposable, so the database decides which
    revision is current and this route only ever reads inside that directory.
    """
    try:
        identifier = UUID(dataset_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Dataset tidak dikenal") from None
    root_path = connection.execute(
        text("""SELECT root_path FROM app.visual_cache
                WHERE dataset_id = :dataset_id AND status = 'ready'"""),
        {"dataset_id": identifier},
    ).scalar_one_or_none()
    if root_path is None:
        raise HTTPException(status_code=404, detail="Dataset ini belum punya 3D Tiles")

    storage_root = Settings().storage_root.resolve()
    base = (storage_root / root_path).resolve()
    target = (base / tile_path).resolve()
    # A tile path arrives from the browser: it may not climb out of its own cache.
    if not target.is_relative_to(base) or not target.is_file():
        raise HTTPException(status_code=404, detail="Berkas tile tidak ditemukan")
    return Response(
        content=target.read_bytes(),
        media_type=TILE_MEDIA_TYPES.get(target.suffix, "application/octet-stream"),
        # "private": the route now needs a session, so no shared cache may keep
        # a copy that a later, unauthenticated request could be served from.
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.delete("/datasets/{dataset_id}")
def delete_dataset(
    dataset_id: str, request: Request,
    _: auth.Principal = Depends(auth.require_role("admin")),
) -> dict[str, Any]:
    """Remove a dataset from citydb, from app, and from the tile cache.

    Synchronous and irreversible: re-importing the source file is the only undo.
    Deleting features is fast because citydb_pkg.delete_feature does it in the
    database; nothing streams through this process.
    """
    try:
        identifier = UUID(dataset_id)
    except ValueError:
        raise HTTPException(
            status_code=400, detail=f"datasetId '{dataset_id}' bukan UUID"
        ) from None
    settings = Settings()
    try:
        database_url = settings.require_tool_database_url()
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="TOOL_DATABASE_URL belum diisi, penghapusan tidak bisa dijalankan",
        ) from None

    completed = importer.run_script("delete_dataset.py",
                                    ["--dataset-id", str(identifier)], database_url)
    if completed.returncode != 0:
        detail = completed.stderr[-importer.MAX_ERROR_CHARS:]
        if "not found" in detail:
            raise HTTPException(status_code=404, detail=f"Dataset {dataset_id} tidak ditemukan")
        raise HTTPException(status_code=500, detail=f"Penghapusan gagal: {detail}")
    return importer.summary_of(completed)


@router.post("/datasets/import", status_code=202)
async def import_dataset(
    request: Request,
    file: UploadFile = File(...),
    display_name: str = Form(..., alias="displayName", min_length=1, max_length=200),
    principal: auth.Principal = Depends(auth.require_role("editor")),
) -> dict[str, str]:
    """Store the upload and queue it. The worker does the import, not this process."""
    ratelimit.enforce(request, "import", str(principal.user_id),
                      IMPORT_LIMIT, IMPORT_WINDOW_S)
    settings = Settings()
    engine = request.app.state.db_engine
    redis = request.app.state.redis_client
    try:
        path = await run_in_threadpool(
            importer.save_upload, file.file, file.filename or "", settings.storage_root
        )
    except importer.UploadRejected as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    except OSError as error:
        raise HTTPException(status_code=500, detail=f"Gagal menyimpan berkas: {error}") from None

    job_id = uuid4()
    try:
        persist_and_enqueue_job(
            engine, redis, job_id=job_id, job_type="import",
            # storagePath is what the worker opens; it is in another process, so
            # the location cannot be passed as a function argument any more.
            input_metadata={"sourceFilename": path.name, "displayName": display_name,
                            "storagePath": str(path)},
        )
    except RedisError:
        # The row exists and says "queued", so the worker will pick it up on its
        # next start via queued_job_ids(). Telling the user it failed would be
        # wrong; telling them it is running would be too.
        raise HTTPException(
            status_code=503,
            detail="Antrean tidak tersedia. Impor tercatat dan akan berjalan "
                   "saat worker kembali hidup.",
        ) from None
    return {"jobId": str(job_id)}


@router.get("/jobs/{job_id}")
def read_job(
    job_id: str, connection: Connection = Depends(get_connection),
    _: auth.Principal = Depends(auth.require_role("viewer")),
) -> dict[str, Any]:
    try:
        identifier = UUID(job_id)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"jobId '{job_id}' bukan UUID") from None
    row = connection.execute(
        text("""SELECT job_id, type, dataset_id, status, progress, phase, message, error,
                output_metadata FROM app.job WHERE job_id = :job_id"""),
        {"job_id": identifier},
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Job {job_id} tidak ditemukan")
    return {
        "jobId": str(row["job_id"]),
        "type": row["type"],
        "datasetId": str(row["dataset_id"]) if row["dataset_id"] else None,
        "status": row["status"],
        "progress": row["progress"],
        "phase": row["phase"],
        "message": row["message"],
        "error": row["error"],
        "output": row["output_metadata"],
    }


class ExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: str = Field(alias="datasetId")
    format: Literal["geojson", "cityjson", "citygml"]
    building_ids: list[str] | None = Field(default=None, alias="buildingIds", max_length=5000)


def export_citygml(dataset_id: UUID, storage_root: Path) -> Response:
    """The dataset as CityGML, straight out of 3DCityDB via citydb-tool.

    Whole dataset only: the tool filters by lineage, and mapping a selection of
    logical buildings back to their source gml:id values is a different feature.
    GeoJSON and CityJSON already cover the selection case.
    """
    destination = storage_root / "exports" / str(uuid4()) / f"owlcity-{dataset_id}.gml"
    completed = subprocess.run(  # noqa: S603 - fixed argument vector, id is a UUID
        ["bash", str(importer.SCRIPTS / "citydb_export.sh"), "citygml",
         str(dataset_id), str(destination)],
        capture_output=True, text=True, check=False,
    )
    if completed.returncode != 0 or not destination.is_file():
        raise HTTPException(
            status_code=503,
            detail="Ekspor CityGML gagal dijalankan oleh citydb-tool",
        )
    try:
        return Response(
            content=destination.read_bytes(),
            media_type="application/gml+xml",
            headers={"Content-Disposition": f'attachment; filename="{destination.name}"'},
        )
    finally:
        shutil.rmtree(destination.parent, ignore_errors=True)


@router.post("/exports")
def create_export(
    body: ExportRequest, connection: Connection = Depends(get_reader_connection),
    _: auth.Principal = Depends(auth.require_role("editor")),
) -> Response:
    """Download the current selection, or the whole dataset, as a real file.

    ponytail: the file is returned inline instead of being stored and listed in
    app.export. Add the row and a downloadUrl when exports must be re-downloaded.
    """
    try:
        dataset_id = tools.dataset_uuid({"datasetId": body.dataset_id})
        if body.format == "citygml":
            tools.require_dataset(connection, dataset_id)
            return export_citygml(dataset_id, Settings().storage_root)
        footprints = tools.building_footprints(connection, dataset_id)
    except tools.ToolError as error:
        raise HTTPException(status_code=404, detail=str(error)) from None

    origin = footprints.get("origin") or [0.0, 0.0]
    absolute = [
        dict(building, ring=[[point[0] + origin[0], point[1] + origin[1]]
                             for point in building["ring"]])
        for building in footprints["buildings"]
    ]
    if body.building_ids:
        wanted = list(dict.fromkeys(body.building_ids))
        available = {building["buildingId"] for building in absolute}
        missing = [identifier for identifier in wanted if identifier not in available]
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"Bangunan tidak ada di dataset ini: {', '.join(missing[:10])}",
            )
        absolute = [building for building in absolute if building["buildingId"] in set(wanted)]

    build, media_type, suffix = exports.FORMATS[body.format]
    try:
        document = build(str(dataset_id), absolute, footprints.get("crs"))
    except exports.ExportError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    return Response(
        content=json.dumps(document, ensure_ascii=False),
        media_type=media_type,
        headers={"Content-Disposition":
                 f'attachment; filename="owlcity-{dataset_id}.{suffix}"'},
    )


@router.get("/copilot/providers")
async def read_providers(
    request: Request,
    _: auth.Principal = Depends(auth.require_role("viewer")),
) -> dict[str, Any]:
    settings = config_of(request)
    async with httpx.AsyncClient() as client:
        ollama = await llm.ollama_status(settings.ollama_base_url, settings.ollama_model, client)
    if not settings.gemini_enabled:
        gemini = llm.ProviderStatus("gemini", False, settings.gemini_model,
                                    "Gemini dimatikan (GEMINI_ENABLED=false)")
    elif not settings.gemini_api_key or not settings.gemini_model:
        gemini = llm.ProviderStatus("gemini", False, settings.gemini_model,
                                    "GEMINI_API_KEY atau GEMINI_MODEL belum diisi di .env")
    else:
        gemini = llm.ProviderStatus("gemini", True, settings.gemini_model,
                                    f"Gemini siap dengan model {settings.gemini_model}")
    return {
        "defaultProvider": settings.llm_default_provider,
        "providers": [
            {"provider": status.provider, "available": status.available,
             "model": status.model, "detail": status.detail}
            for status in (ollama, gemini)
        ],
    }


def narrates_a_tool(text: str, already_ran: set[str] | None = None) -> bool:
    """True when the model wrote about a tool it has not actually called.

    Naming a tool that did run is a legitimate citation. Naming one that did not
    is the model describing work it never did, and the numbers that follow such a
    sentence are invented — which is exactly what this whole design exists to
    prevent. So the check is per tool, and stays armed for the whole turn.
    """
    return any(name in text for name in tools.SCHEMAS if name not in (already_ran or set()))


def sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def run_tool(engine: Any, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute one tool on the reader role. Errors become model-visible text."""
    try:
        with engine.connect() as connection:
            return tools.execute(connection, name, arguments)
    except tools.ToolError as error:
        return {"error": str(error)}
    except SQLAlchemyError:
        return {"error": "Database tidak tersedia untuk menjalankan tool ini"}


def provider_stream(
    provider: str, settings: Any, history: list[dict[str, Any]], client: httpx.AsyncClient,
    dataset_id: str | None = None,
) -> AsyncIterator[dict[str, Any]]:
    specifications = tools.specifications()
    if provider == "ollama":
        return llm.ollama_chat(settings.ollama_base_url, settings.ollama_model,
                               history, specifications, client, dataset_id,
                               keep_alive=settings.ollama_keep_alive)
    if not settings.gemini_enabled or not settings.gemini_api_key or not settings.gemini_model:
        raise llm.ProviderUnavailable(
            "Gemini belum aktif; isi GEMINI_ENABLED, GEMINI_MODEL, dan GEMINI_API_KEY di .env"
        )
    return llm.gemini_chat(settings.gemini_api_key, settings.gemini_model,
                           history, specifications, dataset_id)


async def turn_events(request: Request, body: ChatRequest) -> AsyncIterator[str]:
    settings = config_of(request)
    engine = request.app.state.reader_db_engine
    model = settings.ollama_model if body.provider == "ollama" else settings.gemini_model
    history: list[dict[str, Any]] = [
        {"role": message.role, "content": message.content} for message in body.messages
    ]
    yield sse("start", {"provider": body.provider, "model": model})
    repaired = False
    ran: set[str] = set()
    try:
        async with httpx.AsyncClient() as client:
            for round_index in range(MAX_TOOL_ROUNDS):
                answer: list[str] = []
                calls: list[dict[str, Any]] = []
                async for frame in provider_stream(body.provider, settings, history, client,
                                                   body.dataset_id):
                    if frame["type"] == "delta":
                        answer.append(frame["text"])
                        yield sse("delta", {"text": frame["text"]})
                    else:
                        calls = frame["toolCalls"]
                if not calls:
                    narration = "".join(answer)
                    if not repaired and narrates_a_tool(narration, ran):
                        # Small models sometimes describe the call instead of making
                        # it. Ask once, visibly, rather than passing the narration
                        # off as a real answer.
                        repaired = True
                        history.append({"role": "assistant", "content": narration})
                        history.append({"role": "user", "content": llm.REPAIR_PROMPT})
                        yield sse("repair", {"reason": "tool_described_not_called"})
                        continue
                    yield sse("done", {"round": round_index, "toolCalls": 0})
                    return
                history.append({"role": "assistant", "content": "".join(answer),
                                "toolCalls": calls})
                for call in calls:
                    yield sse("toolCall", {"name": call["name"], "arguments": call["arguments"]})
                    result = await run_in_threadpool(engine_tool, engine, call, body.dataset_id)
                    if "error" not in result:
                        ran.add(call["name"])
                    yield sse("toolResult", {"name": call["name"], "result": result})
                    history.append({"role": "tool", "name": call["name"],
                                    "content": json.dumps(result, ensure_ascii=False)})
            # Reaching the round limit is only an error when nothing was answered.
            if "".join(answer).strip():
                yield sse("done", {"round": MAX_TOOL_ROUNDS - 1,
                                   "roundLimitReached": True})
            else:
                yield sse("error", {"detail": f"Batas {MAX_TOOL_ROUNDS} putaran tool tercapai"})
    except llm.ProviderUnavailable as error:
        yield sse("error", {"detail": str(error)})


def valid_uuid(value: Any) -> bool:
    try:
        UUID(str(value))
    except (TypeError, ValueError):
        return False
    return True


def engine_tool(engine: Any, call: dict[str, Any],
                dataset_id: str | None = None) -> dict[str, Any]:
    """Run a tool, supplying the UI's active dataset when the model omitted it.

    The dataset is chosen in the UI, so a model that forgets to repeat the UUID
    should not turn into a tool error. An explicit datasetId from the model is
    kept, so asking about another dataset still works.
    """
    arguments = dict(call.get("arguments") or {})
    if dataset_id and "datasetId" in tools.SCHEMAS.get(call["name"], {}).get("properties", {}):
        arguments.setdefault("datasetId", dataset_id)
        # Models copy a 36-character UUID by hand and sometimes drop or double a
        # character. A malformed one is never a request for a different dataset,
        # so fall back to the one the user actually picked.
        if not valid_uuid(arguments["datasetId"]):
            arguments["datasetId"] = dataset_id
    return run_tool(engine, call["name"], arguments)


@router.post("/copilot/chat")
async def copilot_chat(
    request: Request, body: ChatRequest,
    principal: auth.Principal = Depends(auth.require_role("viewer")),
) -> StreamingResponse:
    # Enforced before the stream opens: once the response starts streaming a
    # 429 can no longer be sent as a status code.
    ratelimit.enforce(request, "chat", str(principal.user_id), CHAT_LIMIT, CHAT_WINDOW_S)
    return StreamingResponse(
        turn_events(request, body),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
