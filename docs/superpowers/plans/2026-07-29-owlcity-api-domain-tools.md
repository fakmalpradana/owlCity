# OwlCity API and Domain Tools Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver versioned HTTP contracts for dataset management, durable jobs, semantic objects, visual tiles, and exactly five independently testable safe domain tools.

**Architecture:** FastAPI exposes camelCase JSON at `/api/v1`; Python keeps snake_case Pydantic fields and changes casing only at the boundary. Routes call services, services apply dataset scope and recovery rules, and repositories issue parameterized statements only after a runtime schema capability check. The foundation plan owns `health_contracts.py`, `settings.py`, `db.py`, database bootstrap, and queue primitives; this plan owns `api_contracts.py` and `packages/shared-types` as the public query-contract boundary.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Psycopg 3, Redis-backed worker queue, pytest, httpx.

## Global Constraints

- Public JSON is camelCase only. Python attributes, SQL bind keys, and service parameters are snake_case. Every response uses `model_dump(by_alias=True)`; request models have `populate_by_name=False` and `extra='forbid'`.
- Foundation owns `apps/api/app/health_contracts.py`, `apps/api/app/settings.py`, and `apps/api/app/db.py`; do not modify them or health routes. This plan owns `apps/api/app/api_contracts.py` and `packages/shared-types`. The only `main.py` change is mounting this plan's router.
- A public object ID is always a string: ordinary IDs are decimal strings; logical IDs have the `logical:` prefix. Clients never infer ID class from numeric shape.
- Every error is `ApiError(code, message, details, correlation_id, next_action)`, serialized as `code`, `message`, `details`, `correlationId`, `nextAction`. Message locale is Indonesian by default and English when `Accept-Language: en`.
- Every semantic operation takes a `DatasetScope`, uses parameterized SQL, checks runtime schema capabilities before imported-object access, has a fixed server timeout/row limit, and returns provenance without full geometry.
- Client data cannot become an SQL identifier, filesystem path, shell argument, timeout, or row-limit override.
- Only `get_dataset_summary`, `search_buildings`, `get_building_details`, `compare_buildings`, and `aggregate_buildings` are callable tools.

---

## File map and route catalogue

| File | Responsibility |
| --- | --- |
| `packages/shared-types/package.json` | Private workspace package for API wire types. |
| `packages/shared-types/src/api.ts` | CamelCase TypeScript types consumed by web. |
| `apps/api/app/api_contracts.py` | Snake-case Pydantic wire models and camel aliases. |
| `apps/api/app/api_errors.py` | Correlation-aware localized API error handlers. |
| `apps/api/app/routes/api_v1.py` | Aggregates only this plan's routers. |
| `apps/api/app/routes/datasets.py` | Dataset CRUD, upload, statistics, and phase requests. |
| `apps/api/app/routes/jobs.py` | Durable job read/cancel/retry/SSE endpoints. |
| `apps/api/app/routes/objects.py` | Server-paginated object list and semantic detail endpoints. |
| `apps/api/app/routes/tiles.py` | Revisioned tileset/assets/rebuild endpoints. |
| `apps/api/app/routes/tools.py` | HTTP adapters for the five tools. |
| `apps/api/app/services/*.py` | Dataset/job/object/tile application services. |
| `apps/api/app/repositories/schema_capabilities.py` | Runtime imported-schema check and safe dynamic identifiers. |
| `apps/api/app/repositories/datasets.py` | Application-schema dataset/job/mapping persistence. |
| `apps/api/app/repositories/city_objects.py` | Capability-gated semantic queries. |
| `apps/api/app/tools/*.py` | Strict tool schemas, allowlist registry, and tool services. |
| `apps/api/tests/test_*.py` | Exact HTTP, repository, SSE, tiles, and direct-tool tests below. |

All routes are relative to `/api/v1`:

| Method | Route | Contract |
| --- | --- | --- |
| POST | `/uploads` | Multipart `file` to `UploadResponse`. |
| POST, GET | `/datasets` | `CreateDatasetRequest` and paginated `DatasetPageResponse`. |
| GET, PATCH, DELETE | `/datasets/{datasetId}` | Read/update/soft archive; delete requires `X-Confirm-Archive: archive`. |
| GET | `/datasets/{datasetId}/statistics` | `DatasetStatisticsResponse`. |
| POST | `/datasets/{datasetId}/inspection`, `/validation`, `/import` | `202 JobResponse`. |
| GET, POST, POST | `/jobs/{jobId}`, `/jobs/{jobId}/cancel`, `/jobs/{jobId}/retry` | Durable job projection and recovery. |
| GET | `/jobs/{jobId}/events` | SSE: `snapshot`, `progress`, `terminal`; honors `Last-Event-ID`. |
| GET | `/datasets/{datasetId}/objects` | `ObjectPageResponse`, query `page,pageSize,sortBy,sortDirection,objectClass,lod,q,hasGeometry`. |
| GET | `/datasets/{datasetId}/objects/{objectId}` | `ObjectDetailResponse`. |
| GET, GET, POST | `/datasets/{datasetId}/tiles/tileset.json`, `/tiles/{assetPath}`, `/tiles/rebuild` | 3D Tiles cache/read/rebuild. |
| POST | `/tools/{toolName}` | One of the five strict request schemas to `ToolResultResponse`. |

### Task 1: Freeze camelCase public contracts and mount the API router

**Files:**
- Create: `packages/shared-types/package.json`
- Create: `packages/shared-types/src/api.ts`
- Create: `apps/api/app/api_contracts.py`
- Create: `apps/api/app/api_errors.py`
- Create: `apps/api/app/routes/api_v1.py`
- Create: `apps/api/tests/test_api_contracts.py`
- Modify: `apps/api/app/main.py`

**Interfaces:**
- Produces `WireModel` with snake_case Python fields and camelCase validation/serialization aliases.
- Produces `CreateDatasetRequest(upload_id: UUID, display_name: str | None = None)`, `DatasetResponse(dataset_id: UUID, display_name: str, source_filename: str, source_crs: str | None, storage_crs: str | None, status: DatasetStatus, revision: int, object_count: int, building_count: int, created_at: datetime, updated_at: datetime)`.
- Produces `QueryResultResponse(query_id: UUID, dataset_id: UUID, columns: list[ColumnResponse], rows: list[dict[str, object]], object_ids: list[str], total: int, page: int, page_size: int, execution: ExecutionResponse)`.
- Produces shared primitives consumed by later tasks: `FindingResponse(code: str, severity: Literal['info','warning','error'], message: str, details: dict[str, object])`; `FieldProvenanceResponse(type: Literal['source','derived','synthetic','user-entered','external'], method: str | None, source: list[str], confidence: float | None)`; `JobType = Literal['inspect','validate','import','rebuild_tiles','export']`; `JobStatus = Literal['queued','running','failed','cancelled','interrupted','completed']`; `JobErrorResponse(code: str, phase: str, details: dict[str, object], retry_eligible: bool)`; `JobResponse(job_id: UUID, type: JobType, dataset_id: UUID | None, status: JobStatus, progress: int, phase: str, message: str, error: JobErrorResponse | None, cancellation_requested: bool, retry_of_job_id: UUID | None, created_at: datetime, started_at: datetime | None, finished_at: datetime | None)`; `UiActionResponse(kind: Literal['highlight','openTable','zoom'], object_ids: list[str])`; and `ToolName = Literal['get_dataset_summary','search_buildings','get_building_details','compare_buildings','aggregate_buildings']`.
- `main.py` imports `api_v1_router` and includes it exactly once with `prefix='/api/v1'`.

- [ ] **Step 1: Write failing alias and unknown-field tests**

```python
def test_wire_model_accepts_camel_case_and_serializes_camel_case() -> None:
    model = CreateDatasetRequest.model_validate({
        'uploadId': '00000000-0000-0000-0000-000000000001',
        'displayName': 'Kampus',
    })
    assert str(model.upload_id) == '00000000-0000-0000-0000-000000000001'
    assert model.model_dump(by_alias=True) == {
        'uploadId': UUID('00000000-0000-0000-0000-000000000001'),
        'displayName': 'Kampus',
    }


def test_wire_model_rejects_snake_case_and_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        CreateDatasetRequest.model_validate({'upload_id': '00000000-0000-0000-0000-000000000001'})
    with pytest.raises(ValidationError):
        CreateDatasetRequest.model_validate({
            'uploadId': '00000000-0000-0000-0000-000000000001',
            'unsafe': True,
        })
```

- [ ] **Step 2: Run the focused test to verify failure**

Run: `pytest apps/api/tests/test_api_contracts.py -v`

Expected: FAIL with missing `api_contracts` imports.

- [ ] **Step 3: Implement the exact alias base and TypeScript twin**

```python
from pydantic import AliasGenerator, BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class WireModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=AliasGenerator(
            validation_alias=to_camel,
            serialization_alias=to_camel,
        ),
        extra='forbid',
        populate_by_name=False,
    )


class ApiError(WireModel):
    code: str
    message: str
    details: dict[str, object]
    correlation_id: str
    next_action: str
```

```ts
export type DatasetStatus =
  | 'uploaded' | 'validating' | 'validation_failed' | 'ready_to_import'
  | 'importing' | 'import_failed' | 'processing_visuals' | 'ready'
  | 'partially_ready' | 'archived';

export interface ApiError {
  code: string;
  message: string;
  details: Record<string, unknown>;
  correlationId: string;
  nextAction: string;
}

export interface QueryResultResponse {
  queryId: string;
  datasetId: string;
  columns: Array<{ key: string; label: string; type: 'string' | 'number' | 'integer' | 'boolean' }>;
  rows: Array<Record<string, unknown>>;
  objectIds: string[];
  total: number;
  page: number;
  pageSize: number;
  execution: { tool: string; durationMs: number; filters: Record<string, unknown> };
}
```

`api_errors.py` maps `RequestValidationError` to `REQUEST_INVALID`, assigns a UUID correlation ID when absent, and returns `JSONResponse(ApiError(code=code, message=message, details=details, correlation_id=correlation_id, next_action=next_action).model_dump(mode='json', by_alias=True))`. `api_v1.py` initially exports an empty `APIRouter`; later tasks register routers there.

- [ ] **Step 4: Run passing contract checks**

Run: `pytest apps/api/tests/test_api_contracts.py -v && pnpm --dir packages/shared-types exec tsc --noEmit`

Expected: PASS; snake_case and extra fields fail, and the TypeScript package exposes camelCase fields only.

- [ ] **Step 5: Commit**

```bash
git add packages/shared-types/package.json packages/shared-types/src/api.ts apps/api/app/api_contracts.py apps/api/app/api_errors.py apps/api/app/routes/api_v1.py apps/api/app/main.py apps/api/tests/test_api_contracts.py
git commit -m "feat(api): freeze camelCase public contracts" -m "Keep Python fields snake_case and make the HTTP/shared TypeScript boundary explicitly camelCase."
```

### Task 2: Implement dataset CRUD, statistics, streamed upload, and phase requests

**Files:**
- Create: `apps/api/app/routes/datasets.py`
- Create: `apps/api/app/services/datasets.py`
- Create: `apps/api/app/repositories/datasets.py`
- Create: `apps/api/tests/test_dataset_routes.py`
- Modify: `apps/api/app/api_contracts.py`
- Modify: `apps/api/app/routes/api_v1.py`

**Interfaces:**
- Consumes `enqueue(job_id: UUID) -> None` from foundation queue and foundation-created `app.dataset`/`app.job`.
- Produces `UploadResponse(upload_id: UUID, filename: str, detected_content_type: str, byte_count: int, checksum_sha256: str)`.
- Produces `DatasetPageResponse(items: list[DatasetResponse], total: int, page: int, page_size: int)` and `DatasetStatisticsResponse(dataset_id: UUID, revision: int, object_count: int, building_count: int, lod_counts: dict[str, int], bounding_box: list[float] | None, source_crs: str | None, findings: list[FindingResponse])`.
- Produces `request_phase_job(dataset_id: UUID, job_type: Literal['inspect', 'validate', 'import', 'rebuild_tiles']) -> JobResponse`.

- [ ] **Step 1: Write failing lifecycle and confirmation tests**

```python
def test_upload_create_list_patch_statistics_and_archive(client: TestClient) -> None:
    upload = client.post('/api/v1/uploads', files={'file': ('kampus.gml', b'<CityModel/>', 'application/gml+xml')})
    assert upload.status_code == 201
    created = client.post('/api/v1/datasets', json={'uploadId': upload.json()['uploadId'], 'displayName': 'Kampus'})
    dataset_id = created.json()['datasetId']
    listed = client.get('/api/v1/datasets?page=1&pageSize=25&sortBy=createdAt&sortDirection=desc')
    assert listed.json()['items'][0]['datasetId'] == dataset_id
    assert client.patch(f'/api/v1/datasets/{dataset_id}', json={'displayName': 'Kampus Uji'}).json()['displayName'] == 'Kampus Uji'
    assert client.get(f'/api/v1/datasets/{dataset_id}/statistics').json()['datasetId'] == dataset_id
    assert client.delete(f'/api/v1/datasets/{dataset_id}').status_code == 422
    assert client.delete(f'/api/v1/datasets/{dataset_id}', headers={'X-Confirm-Archive': 'archive'}).status_code == 204


def test_phase_endpoints_create_distinct_durable_jobs(client: TestClient, ready_dataset_id: str) -> None:
    jobs = [client.post(f'/api/v1/datasets/{ready_dataset_id}/{phase}').json() for phase in ('inspection', 'validation', 'import')]
    assert [job['type'] for job in jobs] == ['inspect', 'validate', 'import']
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/api/tests/test_dataset_routes.py -v`

Expected: FAIL with missing routes/services.

- [ ] **Step 3: Implement fixed sort mapping, generated upload paths, and phase orchestration**

```python
ALLOWED_DATASET_SORTS = {'createdAt': 'created_at', 'displayName': 'display_name', 'status': 'status'}


def list_datasets(page: int, page_size: int, sort_by: str, sort_direction: str, status: str | None, q: str | None) -> DatasetPageResponse:
    column = ALLOWED_DATASET_SORTS[sort_by]
    direction = 'DESC' if sort_direction == 'desc' else 'ASC'
    statement = text(
        f'SELECT dataset_id, display_name, source_filename, status, revision, object_count, building_count, created_at, updated_at '
        f'FROM app.dataset WHERE (:status IS NULL OR status = :status) '
        f'AND (:q IS NULL OR display_name ILIKE :pattern) ORDER BY {column} {direction} LIMIT :limit OFFSET :offset'
    )
    return run_dataset_page(statement, {'status': status, 'q': q, 'pattern': f'%{q}%' if q else None, 'limit': page_size, 'offset': (page - 1) * page_size})


@router.post('/datasets/{dataset_id}/validation', response_model=JobResponse, status_code=202)
def validate_dataset(dataset_id: UUID, service: DatasetService = Depends(get_dataset_service)) -> JobResponse:
    return service.request_phase_job(dataset_id, 'validate')
```

Upload streams chunks under `STORAGE_ROOT/uploads/{generated_uuid}`, hashes bytes during write, compares permitted extension to detected content type, and never uses the client filename as a path. Delete changes status to `archived`; it never removes source/semantic records.

- [ ] **Step 4: Run passing checks**

Run: `pytest apps/api/tests/test_dataset_routes.py -v && ruff check apps/api/app/routes/datasets.py apps/api/app/services/datasets.py apps/api/app/repositories/datasets.py`

Expected: PASS; phase requests produce queued durable jobs, upload paths are generated, archive needs exact confirmation, and sort direction/field stays server-owned.

- [ ] **Step 5: Commit**

```bash
git add apps/api/app/api_contracts.py apps/api/app/routes/api_v1.py apps/api/app/routes/datasets.py apps/api/app/services/datasets.py apps/api/app/repositories/datasets.py apps/api/tests/test_dataset_routes.py
git commit -m "feat(api): add dataset lifecycle and import requests" -m "Expose streamed upload, soft archive, statistics, and durable inspection validation import requests."
```

### Task 3: Project durable jobs through read, cancel, retry, and resumable SSE

**Files:**
- Create: `apps/api/app/routes/jobs.py`
- Create: `apps/api/app/services/jobs.py`
- Create: `apps/api/tests/test_job_routes.py`
- Modify: `apps/api/app/api_contracts.py`
- Modify: `apps/api/app/routes/api_v1.py`

**Interfaces:**
- Consumes `JobResponse(job_id: UUID, type: JobType, dataset_id: UUID | None, status: JobStatus, progress: int, phase: str, message: str, error: JobErrorResponse | None, cancellation_requested: bool, retry_of_job_id: UUID | None, created_at: datetime, started_at: datetime | None, finished_at: datetime | None)` from Task 1.
- Produces `JobEvent(event_id: str, kind: Literal['snapshot', 'progress', 'terminal'], job: JobResponse)`.
- Produces `cancel_job(job_id: UUID) -> JobResponse` and `retry_job(job_id: UUID) -> JobResponse`. Retry is only for `failed`, `cancelled`, or `interrupted` without a successor; it creates a new queued job with `retry_of_job_id`.

- [ ] **Step 1: Write failing recovery and SSE-resume tests**

```python
def test_cancel_is_cooperative_and_retry_has_lineage(client: TestClient, importing_job_id: str) -> None:
    cancelled = client.post(f'/api/v1/jobs/{importing_job_id}/cancel')
    assert cancelled.json()['cancellationRequested'] is True
    failed_job_id = force_job_status(importing_job_id, 'failed')
    retry = client.post(f'/api/v1/jobs/{failed_job_id}/retry')
    assert retry.status_code == 202
    assert retry.json()['retryOfJobId'] == failed_job_id
    assert retry.json()['jobId'] != failed_job_id


def test_sse_honors_last_event_id(client: TestClient, completed_job_id: str) -> None:
    with client.stream('GET', f'/api/v1/jobs/{completed_job_id}/events', headers={'Last-Event-ID': '1'}) as response:
        body = ''.join(response.iter_text())
    assert 'event: terminal' in body
    assert '"eventId":"2"' in body
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/api/tests/test_job_routes.py -v`

Expected: FAIL with missing job routes.

- [ ] **Step 3: Implement guards and durable event encoding**

```python
RETRYABLE_JOB_STATUSES = {'failed', 'cancelled', 'interrupted'}


def retry_job(job_id: UUID) -> JobResponse:
    job = repository.get_job_for_update(job_id)
    if job.status not in RETRYABLE_JOB_STATUSES or repository.has_successor(job_id):
        raise ApiProblem('JOB_NOT_RETRYABLE', 'Pekerjaan ini tidak dapat dicoba ulang.', {'jobId': str(job_id)}, 'Review the job phase and create a new import if needed.')
    retry = repository.create_retry(job)
    enqueue(retry.job_id)
    return retry


async def encode_events(job_id: UUID, after_event_id: int) -> AsyncIterator[str]:
    for event in service.events_after(job_id, after_event_id):
        yield f'id: {event.event_id}\\nevent: {event.kind}\\ndata: {event.job.model_dump_json(by_alias=True)}\\n\\n'
```

Cancellation changes only `cancellation_requested`; the worker writes the terminal result after cleanup. Persist each phase/status record before publishing, so reconnecting clients recover from application rows even after Redis restarts.

- [ ] **Step 4: Run passing verification**

Run: `pytest apps/api/tests/test_job_routes.py -v`

Expected: PASS; ready jobs return `JOB_NOT_RETRYABLE`, cancellation does not fabricate completion, and reconnect returns only event IDs after the supplied cursor.

- [ ] **Step 5: Commit**

```bash
git add apps/api/app/api_contracts.py apps/api/app/routes/api_v1.py apps/api/app/routes/jobs.py apps/api/app/services/jobs.py apps/api/tests/test_job_routes.py
git commit -m "feat(api): expose durable job recovery streams" -m "Project persisted phases through resumable SSE while keeping cancellation cooperative and retries lineage-safe."
```

### Task 4: Add introspection-gated paginated object/detail repositories

**Files:**
- Create: `apps/api/app/repositories/schema_capabilities.py`
- Create: `apps/api/app/repositories/city_objects.py`
- Create: `apps/api/app/services/objects.py`
- Create: `apps/api/app/routes/objects.py`
- Create: `apps/api/tests/test_schema_capabilities.py`
- Create: `apps/api/tests/test_object_routes.py`
- Modify: `apps/api/app/api_contracts.py`
- Modify: `apps/api/app/routes/api_v1.py`

**Interfaces:**
- Produces `ImportedSchemaCapabilities(mapping_table: SafeIdentifier, cityobject_table: SafeIdentifier, cityobject_id_column: SafeIdentifier, gml_id_column: SafeIdentifier | None, object_class_column: SafeIdentifier | None, lod_column: SafeIdentifier | None, geometry_column: SafeIdentifier | None)`.
- Produces `SchemaCapabilityInspector.inspect(connection: Connection) -> ImportedSchemaCapabilities`. It reads runtime metadata, requires `app.dataset_cityobject`, and refuses to query imported objects if required resolved relations/columns are absent.
- Produces `ObjectListQuery(page: int = 1, page_size: int = 50, sort_by: Literal['objectId','gmlId','objectClass','lod'] = 'objectId', sort_direction: Literal['asc','desc'] = 'asc', object_class: str | None = None, lod: str | None = None, q: str | None = None, has_geometry: bool | None = None)`.
- Produces `ObjectSummaryResponse(dataset_id: UUID, object_id: str, gml_id: str | None, logical_parent_id: str | None, object_class: str, lod: str | None, display_name: str | None, provenance: list[FieldProvenanceResponse])`, `ObjectPageResponse(items: list[ObjectSummaryResponse], total: int, page: int, page_size: int)`, and `ObjectDetailResponse(dataset_id: UUID, object_id: str, gml_id: str | None, logical_parent_id: str | None, object_class: str, lod: str | None, display_name: str | None, attributes: dict[str, object], component_ids: list[str], bounding_box: list[float] | None, provenance: list[FieldProvenanceResponse])`; details never contain full geometry.

- [ ] **Step 1: Write failing capability/bound-parameter/object tests**

```python
class SpyConnection:
    def __init__(self) -> None:
        self.executions: list[tuple[str, dict[str, object]]] = []

    def execute(self, statement: TextClause, parameters: dict[str, object]) -> SpyResult:
        self.executions.append((statement.text, parameters))
        return SpyResult([])


def test_repository_cannot_query_before_capability_check() -> None:
    connection = SpyConnection()
    repository = CityObjectRepository(connection=connection, capabilities=None)
    with pytest.raises(SchemaCapabilitiesUnavailable):
        repository.list_objects(UUID('00000000-0000-0000-0000-000000000001'), ObjectListQuery(q="x'; DROP TABLE app.dataset; --"))
    assert connection.executions == []


def test_object_page_and_dteti_detail_use_stable_string_ids(client: TestClient, dataset_id: str) -> None:
    page = client.get(f'/api/v1/datasets/{dataset_id}/objects?page=1&pageSize=2&sortBy=gmlId&sortDirection=asc&objectClass=Building')
    assert page.json()['items'][0]['objectId'].isdigit()
    detail = client.get(f'/api/v1/datasets/{dataset_id}/objects/logical:dteti')
    assert detail.json()['componentIds'] == ['dteti-component-01', 'dteti-component-02']
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/api/tests/test_schema_capabilities.py apps/api/tests/test_object_routes.py -v`

Expected: FAIL because the capability inspector and object routes are absent.

- [ ] **Step 3: Implement safe identifiers and a bound query**

```python
@dataclass(frozen=True)
class SafeIdentifier:
    value: str

    def quoted(self) -> str:
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', self.value):
            raise SchemaCapabilitiesUnavailable(f'Unsafe database identifier: {self.value}')
        return f'"{self.value}"'


def list_objects(self, dataset_id: UUID, query: ObjectListQuery) -> ObjectPageResponse:
    capabilities = self.require_capabilities()
    order_column = {'objectId': 'cityobject_id', 'gmlId': 'gml_id', 'objectClass': 'object_class', 'lod': 'lod'}[query.sort_by]
    direction = 'DESC' if query.sort_direction == 'desc' else 'ASC'
    statement = text(
        f'SELECT m.cityobject_id, m.gml_id, m.object_class, m.lod FROM app.dataset_cityobject AS m '
        f'WHERE m.dataset_id = :dataset_id AND (:object_class IS NULL OR m.object_class = :object_class) '
        f'AND (:lod IS NULL OR m.lod = :lod) AND (:q IS NULL OR m.gml_id ILIKE :pattern) '
        f'ORDER BY {order_column} {direction} LIMIT :limit OFFSET :offset'
    )
    return self.fetch_page(statement, {'dataset_id': dataset_id, 'object_class': query.object_class, 'lod': query.lod, 'q': query.q, 'pattern': f'%{query.q}%' if query.q else None, 'limit': query.page_size, 'offset': (query.page - 1) * query.page_size})
```

The inspector binds values while reading `information_schema.tables` and `information_schema.columns`, caches only verified capability records, and emits `IMPORTED_SCHEMA_UNAVAILABLE` rather than guessing a 3DCityDB core table. Dynamic identifiers originate only in `SafeIdentifier`; all filter values remain bind parameters. The service maps normal IDs to decimal strings and resolves `logical:dteti` through application logical-building mappings.

- [ ] **Step 4: Run passing checks**

Run: `pytest apps/api/tests/test_schema_capabilities.py apps/api/tests/test_object_routes.py -v && ruff check apps/api/app/repositories/schema_capabilities.py apps/api/app/repositories/city_objects.py apps/api/app/services/objects.py apps/api/app/routes/objects.py`

Expected: PASS; invalid sort fields are 422, failed capability discovery executes no semantic query, injection text remains a bound value, and DTETI details show component/source/derived evidence without geometry.

- [ ] **Step 5: Commit**

```bash
git add apps/api/app/api_contracts.py apps/api/app/routes/api_v1.py apps/api/app/routes/objects.py apps/api/app/services/objects.py apps/api/app/repositories/schema_capabilities.py apps/api/app/repositories/city_objects.py apps/api/tests/test_schema_capabilities.py apps/api/tests/test_object_routes.py
git commit -m "feat(api): add capability-gated object queries" -m "Expose stable source and logical object identities only after runtime schema checks and parameterized repository access."
```

### Task 5: Serve revisioned 3D Tiles through path-safe routes

**Files:**
- Create: `apps/api/app/routes/tiles.py`
- Create: `apps/api/app/services/tiles.py`
- Create: `apps/api/tests/test_tiles_routes.py`
- Modify: `apps/api/app/routes/api_v1.py`

**Interfaces:**
- Consumes visual cache at `STORAGE_ROOT/tiles/{dataset_id}/{source_revision}/{tile_revision}/`.
- Produces `GET /datasets/{datasetId}/tiles/tileset.json`, `GET /datasets/{datasetId}/tiles/{assetPath}`, and `POST /datasets/{datasetId}/tiles/rebuild`.
- Produces `TilesetResponse(dataset_id: UUID, source_revision: int, tile_revision: int, generated_at: datetime, status: Literal['ready','stale','missing'], tileset_url: str)` for service-level readiness checks.
- Tile feature metadata allows only `datasetId`, `cityobjectId`, `logicalId`, `gmlId`, `objectClass`, and `lod`.

- [ ] **Step 1: Write failing revision and traversal tests**

```python
def test_tileset_is_current_and_metadata_is_minimal(client: TestClient, tiled_dataset_id: str) -> None:
    response = client.get(f'/api/v1/datasets/{tiled_dataset_id}/tiles/tileset.json')
    feature = response.json()['root']['content']['metadata']['extras']
    assert set(feature) <= {'datasetId', 'cityobjectId', 'logicalId', 'gmlId', 'objectClass', 'lod'}


def test_tile_asset_cannot_escape_revision_root(client: TestClient, tiled_dataset_id: str) -> None:
    assert client.get(f'/api/v1/datasets/{tiled_dataset_id}/tiles/%2e%2e/%2e%2e/uploads/source.gml').status_code == 400
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/api/tests/test_tiles_routes.py -v`

Expected: FAIL with missing tiles routes.

- [ ] **Step 3: Implement safe asset resolution and rebuild request**

```python
def resolve_tile_asset(dataset_id: UUID, asset_path: str) -> Path:
    revision_root = tile_revision_root(dataset_id).resolve()
    candidate = (revision_root / asset_path).resolve()
    if candidate == revision_root or revision_root not in candidate.parents or not candidate.is_file():
        raise ApiProblem('TILE_ASSET_NOT_FOUND', 'Aset ubin tidak ditemukan.', {'datasetId': str(dataset_id)}, 'Rebuild the visual cache if the dataset is ready.')
    return candidate


@router.post('/datasets/{dataset_id}/tiles/rebuild', response_model=JobResponse, status_code=202)
def rebuild_tiles(dataset_id: UUID, service: TileService = Depends(get_tile_service)) -> JobResponse:
    return service.request_rebuild(dataset_id)
```

Serve only a cache whose tile revision matches current source revision. Return `409 TILESET_NOT_READY` with a localized next action when cache is stale/missing; never return an empty tileset as success.

- [ ] **Step 4: Run passing checks**

Run: `pytest apps/api/tests/test_tiles_routes.py -v && ruff check apps/api/app/routes/tiles.py apps/api/app/services/tiles.py`

Expected: PASS; current revision is served, stale cache is actionable, and encoded traversal cannot read outside the revision root.

- [ ] **Step 5: Commit**

```bash
git add apps/api/app/routes/api_v1.py apps/api/app/routes/tiles.py apps/api/app/services/tiles.py apps/api/tests/test_tiles_routes.py
git commit -m "feat(api): serve revisioned dataset tiles" -m "Deliver minimal feature linkage metadata through a dataset-scoped rebuildable visual-cache route."
```

### Task 6: Implement and expose exactly five bounded semantic tools

**Files:**
- Create: `apps/api/app/tools/contracts.py`
- Create: `apps/api/app/tools/registry.py`
- Create: `apps/api/app/tools/service.py`
- Create: `apps/api/app/routes/tools.py`
- Create: `apps/api/tests/test_domain_tools.py`
- Modify: `apps/api/app/routes/api_v1.py`

**Interfaces:**
- Produces strict schemas: `GetDatasetSummaryRequest(dataset_id: UUID)`; `SearchBuildingsRequest(dataset_id: UUID, text: str | None = None, object_class: Literal['Building','GenericCityObject'] | None = None, lod: Literal['0','1','2','3'] | None = None, page: int = 1, page_size: int = Field(50, ge=1, le=200))`; `GetBuildingDetailsRequest(dataset_id: UUID, object_id: str)`; `CompareBuildingsRequest(dataset_id: UUID, object_a_id: str, object_b_id: str)`; `AggregateBuildingsRequest(dataset_id: UUID, group_by: Literal['lod','object_class','roof_type'], metric: Literal['count','avg_measured_height'], text: str | None = None)`.
- Produces `ToolResultResponse(tool: ToolName, result: QueryResultResponse, summary: str, provenance: list[FieldProvenanceResponse], ui_actions: list[UiActionResponse])`.
- Produces `ToolRegistry.names` exactly equal to the five approved names and `ToolRegistry.execute(name: ToolName, payload: dict[str, object], locale: Literal['id','en']) -> ToolResultResponse`.

- [ ] **Step 1: Write failing direct/HTTP tool safety tests**

```python
def test_registry_has_exactly_five_names(registry: ToolRegistry) -> None:
    assert registry.names == frozenset({
        'get_dataset_summary', 'search_buildings', 'get_building_details',
        'compare_buildings', 'aggregate_buildings',
    })


def test_search_has_bound_page_size_and_keeps_injection_as_text(client: TestClient, dataset_id: str, spy_cityobject_repository: SpyCityObjectRepository) -> None:
    invalid = client.post('/api/v1/tools/search_buildings', json={'datasetId': dataset_id, 'pageSize': 201})
    valid = client.post('/api/v1/tools/search_buildings', json={'datasetId': dataset_id, 'text': "x'; DROP TABLE app.dataset; --", 'pageSize': 50})
    assert invalid.status_code == 422
    assert valid.status_code == 200
    assert spy_cityobject_repository.calls[0].text == "x'; DROP TABLE app.dataset; --"


def test_compare_includes_coordinate_context_warning(registry: ToolRegistry, dataset_id: UUID) -> None:
    result = registry.execute('compare_buildings', {'datasetId': str(dataset_id), 'objectAId': '101', 'objectBId': 'logical:dteti'}, 'id')
    assert 'jangan simpulkan kedekatan' in result.summary.lower()
```

`SpyCityObjectRepository` is a complete test double: it has `calls: list[SearchCall]`; `SearchCall` has `dataset_id: UUID`, `text: str | None`, `page: int`, and `page_size: int`; its `search` appends a typed call and returns fixture rows. Do not invent a `last_statement` field.

- [ ] **Step 2: Run failure**

Run: `pytest apps/api/tests/test_domain_tools.py -v`

Expected: FAIL with missing contracts/registry/services/routes.

- [ ] **Step 3: Implement strict registry and fixed service limits**

```python
TOOL_NAMES = frozenset({
    'get_dataset_summary', 'search_buildings', 'get_building_details',
    'compare_buildings', 'aggregate_buildings',
})


class ToolRegistry:
    @property
    def names(self) -> frozenset[str]:
        return TOOL_NAMES

    def execute(self, name: str, payload: dict[str, object], locale: Literal['id', 'en']) -> ToolResultResponse:
        if name not in TOOL_NAMES:
            raise ApiProblem('TOOL_NOT_ALLOWED', 'Alat yang diminta tidak tersedia.', {'tool': name}, 'Use one of the documented dataset tools.')
        request = self._models[name].model_validate(payload)
        return self._handlers[name](request, locale)


def search_buildings(request: SearchBuildingsRequest, locale: Literal['id', 'en']) -> ToolResultResponse:
    page = objects.search_buildings(request.dataset_id, request.text, request.object_class, request.lod, request.page, request.page_size, timeout_ms=3000)
    return ToolResultResponse(tool='search_buildings', result=page, summary=summary_for_search(page, locale), provenance=collect_provenance(page.rows), ui_actions=[UiActionResponse(kind='highlight', object_ids=page.object_ids)])
```

All handlers verify local dataset access; they use a fixed 3,000 ms query timeout and 200-row maximum; they record tool name/duration/count/correlation ID in `app.tool_run`; they return source/derived/synthetic provenance and missing-data evidence. Aggregate maps its enum fields to server-owned expressions and never interpolates request text.

- [ ] **Step 4: Run passing tool checks**

Run: `pytest apps/api/tests/test_domain_tools.py -v && ruff check apps/api/app/tools apps/api/app/routes/tools.py`

Expected: PASS; each tool works with injected services and no Ollama, unknown tools/fields fail, limits cannot rise, DTETI provenance survives, and no response exposes full geometry.

- [ ] **Step 5: Commit**

```bash
git add apps/api/app/routes/api_v1.py apps/api/app/routes/tools.py apps/api/app/tools/contracts.py apps/api/app/tools/registry.py apps/api/app/tools/service.py apps/api/tests/test_domain_tools.py
git commit -m "feat(api): expose five bounded semantic tools" -m "Make the approved allowlist callable without Ollama through scoped provenance-aware repository operations."
```

## Review checklist

- Only router registration changes `main.py`; foundation `health_contracts.py`, `settings.py`, and `db.py` remain untouched.
- Every external JSON example is camelCase and every Python interface is snake_case.
- Capability failure runs no semantic query; the only SQL spy is the fully defined `SpyConnection`.
- Jobs are durable before SSE projection; cancellation is cooperative; retries preserve lineage.
- Tiles remain a rebuildable visual cache and tools are exactly the five approved names.
- Copilot streaming/export creation are owned by the later Ollama/export plan and only consume these public contracts.

## Execution handoff

Plan complete and saved to `docs/superpowers/plans/2026-07-29-owlcity-api-domain-tools.md`. Execute with Subagent-Driven development: one implementing agent and one independent API/security reviewer per checked task.
