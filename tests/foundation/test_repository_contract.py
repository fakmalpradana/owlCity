import ast
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

NATIVE_IMAGE = "owlcity/3dcitydb-pg:5.1.0-arm64"
NATIVE_PLATFORM = "linux/arm64"
FALLBACK_IMAGE = (
    "3dcitydb/3dcitydb-pg:5.1.0"
    "@sha256:d24431923fb0b97253b5bcfba821056140976afe65ad87fe818c9cc49195fedb"
)
FALLBACK_PLATFORM = "linux/amd64"
TOOL_DIGEST = "sha256:c2e367dae1ebbe7389f0c5ca55f48ccb349f7d446611fea743cbe1566394f196"
PYTHON_IMAGE = (
    "python:3.12.10-slim-bookworm"
    "@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db"
)
OPENJDK_PACKAGE = "openjdk-17-jre-headless=17.0.20+8-1~deb12u1"
REDIS_IMAGE = (
    "redis:7.4.5-alpine"
    "@sha256:bb186d083732f669da90be8b0f975a37812b15e913465bb14d845db72a4e3e08"
)


def read(path: str) -> str:
    return Path(path).read_text(encoding="utf-8")


def compose() -> dict:
    return yaml.safe_load(read("compose.yaml"))


def make_recipe(target: str, next_target: str | None = None) -> str:
    makefile = read("Makefile")
    body = makefile.split(f"\n{target}:\n", 1)[1]
    if next_target:
        body = body.split(f"\n{next_target}:\n", 1)[0]
    return body


def dockerfile(name: str) -> str:
    return read(f"infrastructure/docker/{name}.Dockerfile")


def test_generated_and_source_inputs_are_ignored() -> None:
    lines = set(read(".gitignore").splitlines())
    assert {
        "data/",
        "*.pdf",
        ".DS_Store",
        ".env",
        ".env.*",
        "!.env.example",
        "storage/",
        "*.log",
        "__pycache__/",
        ".pytest_cache/",
    } <= lines


def test_root_docker_context_excludes_secrets_inputs_and_generated_files() -> None:
    lines = set(read(".dockerignore").splitlines())
    assert {
        ".env",
        ".env.*",
        "!.env.example",
        "*.pdf",
        "data/",
        "storage/",
        "*.log",
        ".git",
        ".git/",
        "**/.git",
        ".worktrees/",
        ".superpowers/",
        ".DS_Store",
        "__pycache__/",
        ".pytest_cache/",
        "node_modules/",
        ".next/",
    } <= lines
    assert "apps/" not in lines
    assert "infrastructure/" not in lines
    assert "tests/" not in lines


def test_compose_has_one_database_authority_and_all_healthchecks() -> None:
    services = compose()["services"]
    # citydb-tool is a one-shot CLI behind the "tools" profile, not a running
    # service, so it has no healthcheck and never starts with the stack.
    # No "web": the Next.js front end was never built and the viewer is a static
    # page served by the API at /ui, so the service had nothing to run.
    assert set(services) == {"db", "redis", "api", "worker", "citydb-tool"}
    assert "web" not in services
    assert services["citydb-tool"]["profiles"] == ["tools"]
    assert services["db"]["image"] == f"${{CITYDB_IMAGE:-{NATIVE_IMAGE}}}"
    assert services["db"]["platform"] == f"${{CITYDB_PLATFORM:-{NATIVE_PLATFORM}}}"
    long_running = {name: s for name, s in services.items() if name != "citydb-tool"}
    assert all("healthcheck" in service for service in long_running.values())
    assert "postgres" not in services
    assert "ollama" not in services


def test_every_compose_healthcheck_uses_the_exact_service_contract() -> None:
    services = compose()["services"]
    assert services["db"]["healthcheck"]["test"] == [
        "CMD-SHELL",
        "pg_isready -U $$POSTGRES_USER -d $$POSTGRES_DB",
    ]
    assert services["redis"]["healthcheck"]["test"] == ["CMD", "redis-cli", "ping"]
    assert services["api"]["healthcheck"]["test"] == [
        "CMD",
        "python",
        "-c",
        (
            "import urllib.request; "
            "urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)"
        ),
    ]
    assert services["worker"]["healthcheck"]["test"] == [
        "CMD",
        "python3",
        "-m",
        "worker.healthcheck",
    ]


def test_compose_pins_database_redis_ports_mounts_and_srid() -> None:
    services = compose()["services"]
    db = services["db"]
    assert db["ports"] == ["127.0.0.1:${POSTGRES_PORT:-5432}:5432"]
    # Metric, not 4326: citydb-tool imports coordinates verbatim, so the
    # database CRS is the data CRS and heights have to mean metres.
    assert db["environment"]["SRID"] == "${CITYDB_SRID:-32749}"
    assert "citydb_data:/var/lib/postgresql/data" in db["volumes"]
    assert (
        "./infrastructure/database/001-roles.sh:"
        "/docker-entrypoint-initdb.d/001-roles.sh:ro"
    ) in db["volumes"]
    assert services["redis"]["image"] == REDIS_IMAGE
    assert services["redis"]["ports"] == ["127.0.0.1:${REDIS_PORT:-6379}:6379"]


def test_application_services_are_numeric_non_root_and_worker_is_serial() -> None:
    services = compose()["services"]
    for name in ("api", "worker"):
        assert re.fullmatch(r"[1-9]\d*:[1-9]\d*", services[name]["user"])
    assert services["worker"]["environment"]["WORKER_CONCURRENCY"] == "1"


def test_database_credentials_are_separated_by_runtime_authority() -> None:
    services = compose()["services"]
    api_environment = compose()["services"]["api"]["environment"]
    worker_environment = services["worker"]["environment"]
    assert "MIGRATION_DATABASE_URL" not in api_environment
    assert "owlcity_api" in api_environment["DATABASE_URL"]
    assert "owlcity_reader" in api_environment["READER_DATABASE_URL"]
    assert "CITYDB_TOOL_DATABASE_URL" not in api_environment
    assert "owlcity_worker" in worker_environment["DATABASE_URL"]
    assert "owlcity_tool" in worker_environment["CITYDB_TOOL_DATABASE_URL"]
    assert "owlcity_tool" not in worker_environment["DATABASE_URL"]
    assert "READER_DATABASE_URL" not in worker_environment


def test_role_bootstrap_creates_dedicated_non_superuser_logins() -> None:
    script = read("infrastructure/database/001-roles.sh")
    for role, variable in (
        ("owlcity_api", "OWL_API_DB_PASSWORD"),
        ("owlcity_worker", "OWL_WORKER_DB_PASSWORD"),
        ("owlcity_reader", "OWL_READER_DB_PASSWORD"),
        ("owlcity_tool", "OWL_TOOL_DB_PASSWORD"),
    ):
        assert f"CREATE ROLE {role} LOGIN" in script
        assert variable in script
        assert f"ALTER ROLE {role} " in script
    assert script.count(
        "NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION"
    ) >= 4


def test_heartbeat_ttl_is_a_literal_compose_contract() -> None:
    services = compose()["services"]
    assert services["api"]["environment"]["WORKER_HEARTBEAT_TTL_S"] == "30"
    assert "WORKER_HEARTBEAT_TTL_S" not in read(".env.example")


def test_api_uses_the_settings_factory_at_process_start() -> None:
    assert compose()["services"]["api"]["command"] == [
        "uvicorn",
        "app.main:create_app",
        "--factory",
        "--host",
        "0.0.0.0",
        "--port",
        "8000",
    ]


@pytest.mark.parametrize("name", ("api", "worker"))
def test_python_images_have_complete_repo_and_reproducible_dependencies(name: str) -> None:
    content = dockerfile(name)
    assert f"3dcitydb/citydb-tool:1.3.2@{TOOL_DIGEST}" in content
    assert f"FROM {PYTHON_IMAGE}" in content
    assert OPENJDK_PACKAGE in content
    assert "pip install --no-cache-dir --require-hashes --no-deps" in content
    assert "COPY --chown=10001:10001 . ." in content
    assert "USER 10001:10001" in content


def test_no_web_build_surface_remains() -> None:
    """The Next.js front end was dropped; nothing may still reference it.

    A Dockerfile or workspace file pointing at an apps/ directory that does not
    exist makes `make setup` fail, which is exactly how this was found.
    """
    assert not Path("infrastructure/docker/web.Dockerfile").exists()
    assert not Path("pnpm-workspace.yaml").exists()
    assert not Path("apps/web").exists()
    assert "pnpm" not in read("Makefile")


def test_requirements_lock_is_fully_pinned_hashed_and_includes_yaml() -> None:
    lock = read("requirements.lock")
    direct_requirements = {
        line
        for line in read("requirements.in").splitlines()
        if line and not line.startswith("#")
    }
    assert {
        "alembic==1.16.4",
        "fastapi==0.116.1",
        # Migration 0003's column type, and the Gemini provider. Both are
        # imported by code that --no-deps would otherwise leave broken.
        "geoalchemy2==0.18.0",
        "google-genai==2.15.0",
        "httpx==0.28.1",
        # scripts/ import these; without them the CLI scripts cannot run in the
        # api/worker images at all.
        "lxml==6.0.2",
        "pyproj==3.7.2",
        "psycopg[binary]==3.2.9",
        "pydantic-settings==2.10.1",
        # FastAPI needs it for the upload route's Form/UploadFile parameters,
        # and --no-deps means an unpinned optional extra is simply absent.
        "python-multipart==0.0.20",
        "PyYAML==6.0.2",
        "pytest==8.4.1",
        "pytest-asyncio==1.1.0",
        "redis==6.2.0",
        "ruff==0.12.4",
        "SQLAlchemy==2.0.41",
        "uvicorn[standard]==0.35.0",
    } == direct_requirements
    assert "uv pip compile requirements.in" in lock
    assert re.search(r"(?m)^pyyaml==\S+ \\", lock)
    blocks = re.split(r"(?m)(?=^[a-zA-Z0-9])", lock)
    requirements = [block for block in blocks if re.match(r"^[a-zA-Z0-9]", block)]
    assert requirements
    for requirement in requirements:
        first_line = requirement.splitlines()[0]
        assert "==" in first_line
        assert "--hash=sha256:" in requirement


def test_native_build_pins_source_build_args_and_report_fields() -> None:
    script = read("infrastructure/build-3dcitydb.sh")
    assert script.startswith("#!/usr/bin/env bash\nset -euo pipefail\n")
    assert (
        "https://github.com/3dcitydb/3dcitydb/archive/refs/tags/v5.1.0.tar.gz"
        in script
    )
    assert "a3abb765000184ca0dc25610979ec8a22f680a61" in script
    assert "3d9986f8c9fa2cacabcfb1d78e13f2824a5d9e5e907944a143d023ae70888e1b" in script
    assert "--platform linux/arm64" in script
    assert "--build-arg BASEIMAGE_TAG=17-3.5" in script
    assert "--build-arg CITYDB_VERSION=5.1.0" in script
    assert "--tag owlcity/3dcitydb-pg:5.1.0-arm64" in script
    assert '"$source_root/3dcitydb-5.1.0"' in script

    python_source = script.split("python3 - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    module = ast.parse(python_source)
    fields = next(
        node.value
        for node in module.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "fields" for target in node.targets)
    )
    assert set(ast.literal_eval(fields)) == {
        "mode",
        "sourceRef",
        "sourceSha256",
        "imageId",
        "architecture",
        "postgresVersion",
        "postgisVersion",
    }


def test_native_build_rejects_wrong_database_versions_before_report() -> None:
    script = read("infrastructure/build-3dcitydb.sh")
    report_write = script.index("mkdir -p storage/reports")
    postgres_check = script.index('[[ "$postgres_version" == 17.* ]]')
    postgis_check = script.index("""[[ "$postgis_version" == *'POSTGIS="3.5.'* ]]""")
    assert postgres_check < report_write
    assert postgis_check < report_write


def test_image_verifier_pins_tool_and_amd64_digests() -> None:
    script = read("infrastructure/verify-images.sh")
    assert TOOL_DIGEST in script
    assert FALLBACK_IMAGE.removeprefix("3dcitydb/3dcitydb-pg:5.1.0@") in script
    assert "docker pull" not in script


@pytest.mark.parametrize(
    ("image", "platform"),
    ((NATIVE_IMAGE, NATIVE_PLATFORM), (FALLBACK_IMAGE, FALLBACK_PLATFORM)),
)
def test_citydb_platform_validator_accepts_only_supported_pairs(
    image: str, platform: str
) -> None:
    environment = os.environ.copy()
    environment.update(CITYDB_IMAGE=image, CITYDB_PLATFORM=platform)
    result = subprocess.run(
        ["./infrastructure/validate-citydb-platform.sh"],
        capture_output=True,
        check=False,
        env=environment,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("image", "platform"),
    (
        (NATIVE_IMAGE, FALLBACK_PLATFORM),
        (FALLBACK_IMAGE, NATIVE_PLATFORM),
        ("custom/database:latest", NATIVE_PLATFORM),
    ),
)
def test_citydb_platform_validator_rejects_mismatched_pairs(
    image: str, platform: str
) -> None:
    environment = os.environ.copy()
    environment.update(CITYDB_IMAGE=image, CITYDB_PLATFORM=platform)
    result = subprocess.run(
        ["./infrastructure/validate-citydb-platform.sh"],
        capture_output=True,
        check=False,
        env=environment,
        text=True,
    )
    assert result.returncode != 0
    assert "Unsupported CITYDB_IMAGE/CITYDB_PLATFORM pair" in result.stderr


def test_make_exposes_ordered_validated_lifecycle() -> None:
    makefile = read("Makefile")
    for target in ("setup:", "dev:", "stop:", "logs:", "test:", "lint:"):
        assert target in makefile

    setup = make_recipe("setup", "dev")
    ordered = (
        "test -f .env || cp .env.example .env",
        "./infrastructure/validate-citydb-platform.sh",
        "./infrastructure/verify-images.sh",
        "./infrastructure/build-3dcitydb.sh",
        "docker compose build api worker",
        "docker compose up -d db redis",
        "docker compose up -d --wait --wait-timeout 300 db redis",
        "./infrastructure/run-migrations.sh",
    )
    positions = [setup.index(command) for command in ordered]
    assert positions == sorted(positions)
    full_start = setup.index("\tdocker compose up -d\n", positions[-1])
    full_wait = setup.index(
        "\tdocker compose up -d --wait --wait-timeout 300", full_start
    )
    ui_url = setup.index("http://localhost:8000/ui/")
    api_url = setup.index("http://localhost:8000/api/v1/health")
    assert positions[-1] < full_start < full_wait < ui_url < api_url

    migration = read("infrastructure/run-migrations.sh")
    assert "docker compose config --format json" in migration
    assert "urllib.parse import quote" in migration
    assert "export MIGRATION_DATABASE_URL" in migration
    assert (
        "exec docker compose run --rm --env MIGRATION_DATABASE_URL "
        "api alembic upgrade head"
    ) in migration

    dev = make_recipe("dev", "stop")
    assert dev.index("./infrastructure/validate-citydb-platform.sh") < dev.index(
        "docker compose"
    )

    for target, next_target in (
        ("stop", "logs"),
        ("logs", "test"),
        ("test", "lint"),
        ("lint", None),
    ):
        recipe = make_recipe(target, next_target)
        assert "./infrastructure/validate-citydb-platform.sh" not in recipe
    assert make_recipe("stop", "logs").strip() == "docker compose down"
    assert makefile.count("./infrastructure/validate-citydb-platform.sh") == 2


def test_containerized_test_and_lint_paths_are_available() -> None:
    api_dockerfile = dockerfile("api")
    assert "COPY --chown=10001:10001 . ." in api_dockerfile
    makefile = read("Makefile")
    assert "pytest apps/api/tests tests/foundation" in makefile
    assert "ruff check apps/api apps/worker tests" in makefile
    assert re.search(r"(?m)^pyyaml==", read("requirements.lock"))


def test_stop_preserves_named_volumes() -> None:
    stop = make_recipe("stop", "logs")
    assert "docker compose down" in stop
    assert re.search(r"docker compose down(?:\s|$)", stop)
    assert not re.search(r"docker compose down[^\n]*(?:--volumes|-v)(?:\s|$)", stop)
