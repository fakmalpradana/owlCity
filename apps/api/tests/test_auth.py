"""Every route was open before this; these tests are what keeps them shut.

The gate is checked at three levels: the primitives (hashing, cookie signing),
the role ranking, and the actual HTTP surface with a real dependency override.
"""

from __future__ import annotations

import time
from uuid import UUID, uuid4

import pytest
from app import auth
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

SECRET = "s" * 48
PRINCIPAL = auth.Principal(
    user_id=UUID("11111111-1111-1111-1111-111111111111"),
    email="viewer@example.com",
    role="viewer",
)


# --- passwords ---------------------------------------------------------------


def test_password_round_trips_and_rejects_the_wrong_one() -> None:
    stored = auth.hash_password("correct horse battery")
    assert auth.verify_password("correct horse battery", stored)
    assert not auth.verify_password("Correct horse battery", stored)
    assert not auth.verify_password("", stored)


def test_the_same_password_hashes_differently_every_time() -> None:
    """A shared salt would let one cracked hash reveal every reuse of it."""
    first = auth.hash_password("correct horse battery")
    second = auth.hash_password("correct horse battery")
    assert first != second
    assert auth.verify_password("correct horse battery", second)


def test_short_passwords_are_refused() -> None:
    with pytest.raises(auth.AuthError):
        auth.hash_password("short")


@pytest.mark.parametrize(
    "stored",
    ("", "not-a-hash", "scrypt$bad", "bcrypt$1$2$3$aa$bb", "scrypt$x$8$1$aa$bb"),
)
def test_a_malformed_stored_hash_never_authenticates(stored: str) -> None:
    assert not auth.verify_password("anything at all", stored)


# --- session cookie ----------------------------------------------------------


def test_session_round_trips() -> None:
    token = auth.issue_session(PRINCIPAL, SECRET)
    user_id, role = auth.read_session(token, SECRET)
    assert user_id == PRINCIPAL.user_id
    assert role == "viewer"


def test_a_session_signed_with_another_secret_is_rejected() -> None:
    token = auth.issue_session(PRINCIPAL, SECRET)
    with pytest.raises(auth.AuthError):
        auth.read_session(token, "d" * 48)


def test_tampering_with_the_role_invalidates_the_signature() -> None:
    """The payload is readable by design; it must not be editable."""
    from base64 import urlsafe_b64decode, urlsafe_b64encode

    body, signature = auth.issue_session(PRINCIPAL, SECRET).split(".", 1)
    padded = body.encode() + b"=" * (-len(body) % 4)
    forged = urlsafe_b64decode(padded).decode().replace(":viewer:", ":admin:")
    token = urlsafe_b64encode(forged.encode()).rstrip(b"=").decode() + "." + signature
    with pytest.raises(auth.AuthError):
        auth.read_session(token, SECRET)


def test_an_expired_session_is_rejected() -> None:
    token = auth.issue_session(PRINCIPAL, SECRET, now=time.time() - auth.SESSION_TTL_S - 10)
    with pytest.raises(auth.AuthError):
        auth.read_session(token, SECRET)


@pytest.mark.parametrize("token", ("", "no-dot", "a.b", "....", "x" * 200))
def test_garbage_cookies_raise_rather_than_crash(token: str) -> None:
    with pytest.raises(auth.AuthError):
        auth.read_session(token, SECRET)


# --- the role gate over HTTP -------------------------------------------------


def make_app(principal: auth.Principal | None) -> TestClient:
    """A miniature app with the same dependencies the real routes use."""
    application = FastAPI()

    @application.get("/viewer")
    def viewer(_: auth.Principal = Depends(auth.require_role("viewer"))) -> dict[str, bool]:
        return {"ok": True}

    @application.get("/editor")
    def editor(_: auth.Principal = Depends(auth.require_role("editor"))) -> dict[str, bool]:
        return {"ok": True}

    @application.delete("/admin")
    def admin(_: auth.Principal = Depends(auth.require_role("admin"))) -> dict[str, bool]:
        return {"ok": True}

    if principal is None:
        def unauthenticated() -> auth.Principal:
            from fastapi import HTTPException

            raise HTTPException(status_code=401, detail="Silakan masuk terlebih dahulu")

        application.dependency_overrides[auth.current_principal] = unauthenticated
    else:
        application.dependency_overrides[auth.current_principal] = lambda: principal
    return TestClient(application)


def principal_with(role: auth.Role) -> auth.Principal:
    return auth.Principal(user_id=uuid4(), email=f"{role}@example.com", role=role)


@pytest.mark.parametrize("path", ("/viewer", "/editor"))
def test_no_session_is_401_not_200(path: str) -> None:
    assert make_app(None).get(path).status_code == 401


def test_deleting_a_dataset_without_a_session_is_401() -> None:
    """The route this whole change exists for: it used to return 200."""
    assert make_app(None).delete("/admin").status_code == 401


def test_a_viewer_cannot_delete() -> None:
    response = make_app(principal_with("viewer")).delete("/admin")
    assert response.status_code == 403
    assert "admin" in response.json()["detail"]


def test_an_editor_cannot_delete_but_can_import() -> None:
    client = make_app(principal_with("editor"))
    assert client.delete("/admin").status_code == 403
    assert client.get("/editor").status_code == 200


def test_admin_outranks_every_gate() -> None:
    client = make_app(principal_with("admin"))
    assert client.get("/viewer").status_code == 200
    assert client.get("/editor").status_code == 200
    assert client.delete("/admin").status_code == 200


def test_a_viewer_cannot_reach_an_editor_route() -> None:
    assert make_app(principal_with("viewer")).get("/editor").status_code == 403


# --- nothing slips through ---------------------------------------------------

# Reachable without a session on purpose. Health is what the container
# healthcheck and any uptime monitor call, and it returns service status only.
# Login and logout obviously cannot require a session.
PUBLIC_PATHS = {
    "/api/v1/health",
    "/api/v1/health/database",
    "/api/v1/health/worker",
    "/api/v1/health/llm",
    "/api/v1/auth/login",
    "/api/v1/auth/logout",
}


def test_every_api_route_requires_a_session_except_the_known_public_ones(
    monkeypatch: pytest.MonkeyPatch, tmp_path,
) -> None:
    """A new route added without a role dependency is a hole; fail loudly here."""
    for name, value in {
        "STORAGE_ROOT": str(tmp_path),
        "REDIS_URL": "redis://127.0.0.1:6379/0",
        "DATABASE_URL": "postgresql+psycopg://owlcity_api:x@127.0.0.1:5432/citydb",
        "READER_DATABASE_URL": "postgresql+psycopg://owlcity_reader:x@127.0.0.1:5432/citydb",
        "TOOL_DATABASE_URL": "postgresql+psycopg://owlcity_tool:x@127.0.0.1:5432/citydb",
        "ALLOWED_ORIGINS": "https://owlcity.example",
        "OLLAMA_BASE_URL": "http://127.0.0.1:11434",
        "OLLAMA_MODEL": "qwen2.5:7b",
        "WORKER_HEARTBEAT_TTL_S": "30",
        "SESSION_SECRET": SECRET,
    }.items():
        monkeypatch.setenv(name, value)

    from app.main import create_app
    from app.settings import Settings

    application = create_app(Settings())
    ungated = set()
    for route in application.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/v1") or path in PUBLIC_PATHS:
            continue
        gates = {dependency.call.__name__ for dependency in route.dependant.dependencies}
        # require_role returns a closure literally named "dependency".
        if not gates & {"dependency", "current_principal"}:
            ungated.add(path)
    assert ungated == set(), f"routes reachable without a session: {sorted(ungated)}"


# --- email -------------------------------------------------------------------


def test_email_is_lowercased_so_the_unique_constraint_means_what_it_says() -> None:
    assert auth.normalise_email("  Fairuz@Example.COM ") == "fairuz@example.com"


@pytest.mark.parametrize("address", ("", "no-at-sign", "@leading", "a" * 400 + "@x.com"))
def test_malformed_emails_are_refused(address: str) -> None:
    with pytest.raises(auth.AuthError):
        auth.normalise_email(address)
