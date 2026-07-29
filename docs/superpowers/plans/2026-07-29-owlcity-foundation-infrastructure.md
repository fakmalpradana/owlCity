# OwlCity Foundation and Infrastructure Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Establish a reproducible Apple-Silicon development stack, the application schema, durable job/event state, a serial Redis worker, and stable health seams without taking ownership of web application code.

**Architecture:** A native `linux/arm64` database image is built from the pinned official 3DCityDB v5.1.0 source and its unchanged Dockerfile; the published amd64 image is an explicit diagnostic fallback only. The official image source determines PostgreSQL 17/PostGIS 3.5—there is no second PostgreSQL image. FastAPI and the worker share the `app` schema, but Redis is only a delivery/heartbeat mechanism and one worker consumes jobs serially.

**Tech Stack:** Docker Compose, official 3DCityDB v5.1.0 source, PostgreSQL 17/PostGIS 3.5, Redis 7.4, Python 3.12, FastAPI, SQLAlchemy 2, Psycopg 3, Alembic, pytest.

## Global Constraints

- Work from `docs/superpowers/specs/2026-07-29-owlcity-mvp-design.md`; 3DCityDB remains the semantic authority and `app` stores application state only.
- Target Apple arm64. Prefer the locally built native `owlcity/3dcitydb-pg:5.1.0-arm64`; never describe the official published `linux/amd64` image as native.
- Pin official source ref `v5.1.0` (`a3abb765000184ca0dc25610979ec8a22f680a61`) and archive SHA-256 `3d9986f8c9fa2cacabcfb1d78e13f2824a5d9e5e907944a143d023ae70888e1b`.
- The explicit fallback is `3dcitydb/3dcitydb-pg:5.1.0@sha256:d24431923fb0b97253b5bcfba821056140976afe65ad87fe818c9cc49195fedb` with `platform: linux/amd64`.
- Pin the multi-architecture tool image as `3dcitydb/citydb-tool:1.3.2@sha256:c2e367dae1ebbe7389f0c5ca55f48ccb349f7d446611fea743cbe1566394f196`.
- Worker concurrency is exactly `1`. Persist a job and its event before enqueueing or publishing progress.
- Foundation owns `apps/api/app/settings.py`, `apps/api/app/db.py`, `apps/api/app/health_contracts.py`, foundation health routes, queue primitives, migrations, worker bootstrap, root tooling, and infrastructure. API plan owns `apps/api/app/api_contracts.py`.
- Foundation does not create or modify `apps/web/package.json`, web source, web tests, or web lockfiles. It may create only `infrastructure/docker/web.Dockerfile` as the container contract later consumed by the web plan.
- Use GET for every health route. Ollama is host-native and failure must degrade only the LLM component.
- Never commit `data/`, the supplied PDF, `.DS_Store`, `.env` secrets, databases, uploads, exports, reports, tiles, logs, or model files.

---

## File map and ownership

| File | Responsibility |
| --- | --- |
| `.gitignore`, `.env.example`, `Makefile`, `compose.yaml` | Safe repository defaults and exact lifecycle. |
| `pyproject.toml`, `requirements.lock`, `pnpm-workspace.yaml` | Root Python tooling and workspace declaration; no web package. |
| `infrastructure/build-3dcitydb.sh`, `infrastructure/verify-images.sh` | Verified native build and explicit fallback audit. |
| `infrastructure/docker/api.Dockerfile`, `worker.Dockerfile`, `web.Dockerfile` | Non-root application images and official citydb-tool inclusion. |
| `infrastructure/database/001-roles.sh` | Fixed app/worker/reader roles on first database initialization. |
| `apps/api/app/settings.py`, `db.py`, `health_contracts.py`, `routes/health.py`, `main.py` | Settings, engines, stable health contracts, FastAPI bootstrap. |
| `alembic.ini`, `apps/api/alembic/env.py`, `apps/api/alembic/versions/0001_app_schema.py` | Complete application schema and grants. |
| `apps/api/app/queue.py` | API-side durable-then-enqueue primitive. |
| `apps/worker/worker/queue.py`, `job_repository.py`, `runtime.py`, `healthcheck.py`, `main.py` | Serial dequeue, atomic job transitions, heartbeat, worker entrypoint. |

## Database and status matrix

The migration creates exactly these tables. `timestamptz` columns use `timezone('utc', now())`; JSON columns are `jsonb`; UUIDs are application-generated unless stated otherwise.

| Table | Columns and constraints |
| --- | --- |
| `app.upload` | `upload_id uuid PK`; `source_filename text NOT NULL`; `storage_path text UNIQUE NOT NULL`; `detected_content_type text NOT NULL`; `byte_count bigint CHECK >=0`; `checksum_sha256 char(64) UNIQUE NOT NULL`; `status text CHECK IN ('stored','quarantined')`; `created_at timestamptz NOT NULL`. |
| `app.dataset` | `dataset_id uuid PK`; `upload_id uuid FK upload`; `display_name text NOT NULL`; `source_filename text`; `source_format text CHECK IN ('citygml','cityjson')`; `source_version text`; `source_crs text`; `storage_crs text NOT NULL DEFAULT 'EPSG:4326' CHECK = 'EPSG:4326'`; `source_extent jsonb` retains the source-CRS envelope and CRS label; `bounding_box geometry(POLYGONZ,4326)` stores the transformed application envelope; `status text` using the dataset matrix below; `object_count integer CHECK >=0`; `building_count integer CHECK >=0`; `lod_summary jsonb`; `revision integer CHECK >0`; `source_checksum char(64)`; `created_at`, `updated_at`; `archived_at nullable`; unique `(source_checksum, revision)`. |
| `app.job` | `job_id uuid PK`; `type text` using the job-type matrix; `dataset_id uuid nullable FK dataset`; `status text` using the job-status matrix; `progress smallint CHECK 0..100`; `phase text`; `message text`; `input_metadata`, `output_metadata`, `error jsonb`; `cancellation_requested boolean`; `retry_of_job_id uuid nullable FK job`; timestamps; unique partial successor index on `retry_of_job_id WHERE retry_of_job_id IS NOT NULL`. |
| `app.job_event` | `event_id bigint GENERATED BY DEFAULT AS IDENTITY PK`; `job_id uuid FK job ON DELETE CASCADE`; `kind text CHECK IN ('snapshot','progress','terminal')`; durable status/progress/phase/message/error projection; `created_at`; index `(job_id,event_id)`. |
| `app.dataset_cityobject` | `dataset_id uuid`; `cityobject_id bigint`; `dataset_revision integer`; `gml_id text`; `object_class text`; `lod text`; `display_name text`; `has_geometry boolean`; `source_extent jsonb`; `bounding_box geometry(POLYGONZ,4326)`; PK `(dataset_id,cityobject_id)`; unique `(dataset_id,gml_id)`; FK dataset. No FK or write into an introspected 3DCityDB core table. |
| `app.dataset_statistics` | `dataset_id uuid`; `dataset_revision integer`; counts, `lod_counts jsonb`, `class_counts jsonb`, `source_extent jsonb`, `bounding_box geometry(POLYGONZ,4326)`, `findings jsonb`; PK `(dataset_id,dataset_revision)`. |
| `app.logical_building` | `dataset_id uuid`; `logical_id text`; `logical_name text`; `method text`; `reason text`; `source_extent jsonb`; `bounding_box geometry(POLYGONZ,4326)`; `provenance jsonb`; PK `(dataset_id,logical_id)`; logical ID CHECK begins `logical:`. |
| `app.logical_building_member` | `dataset_id uuid`; `logical_id text`; `cityobject_id bigint`; `member_order integer CHECK >=0`; PK `(dataset_id,logical_id,cityobject_id)`; unique `(dataset_id,logical_id,member_order)`; composite FKs to logical building and dataset mapping. |
| `app.field_provenance` | `provenance_id uuid PK`; `dataset_id uuid FK dataset`; `target_kind text CHECK IN ('dataset','cityobject','logical_building')`; `target_id text`; `field_name text`; `original_value`, `normalized_value jsonb`; `type text` using provenance matrix; `method text`; `source jsonb`; `confidence double precision CHECK 0..1`; `generator_version text`; unique `(dataset_id,target_kind,target_id,field_name)`. |
| `app.visual_cache` | `dataset_id uuid`; `source_revision integer`; `tile_revision integer CHECK >0`; `status text CHECK IN ('generating','ready','stale','failed')`; `root_path text`; `metadata_schema_version integer`; `generated_at`, `error jsonb`; PK `(dataset_id,source_revision,tile_revision)`; partial unique ready revision per dataset. |
| `app.conversation` | `conversation_id uuid PK`; `dataset_id uuid nullable FK dataset ON DELETE SET NULL`; `title text NOT NULL`; `locale text CHECK IN ('id','en')`; `provider text`; `model text`; `active_turn_message_id uuid nullable`; timestamps. The message FK is added after `app.message` exists. |
| `app.message` | `message_id uuid PK`; `conversation_id uuid FK conversation`; `role text CHECK IN ('user','assistant','tool')`; `locale text CHECK IN ('id','en')`; `content text`; `content_summary text`; timestamps. |
| `app.tool_run` | `tool_run_id uuid PK`; conversation/user-message FKs; `tool_name text` restricted to the five approved names; `validated_arguments jsonb`; `result_summary jsonb`; `duration_ms integer CHECK >=0`; `result_count integer CHECK >=0`; `correlation_id text`; `error jsonb`; `created_at`. |
| `app.export` | `export_id uuid PK`; `job_id uuid UNIQUE FK job`; `dataset_id uuid FK dataset`; `format text CHECK IN ('json','csv','geojson','cityjson','citygml')`; `scope text CHECK IN ('dataset','result','selection')`; `object_ids jsonb`; `filters jsonb`; `status text CHECK IN ('queued','running','completed','failed','cancelled')`; artifact/manifest paths and SHA-256; timestamps. |
| `app.saved_query` | `saved_query_id uuid PK`; `dataset_id uuid FK dataset ON DELETE CASCADE`; `name text NOT NULL`; `tool_name text` restricted to the five approved names; `arguments jsonb NOT NULL`; `locale text CHECK IN ('id','en')`; `created_at`, `updated_at`; unique `(dataset_id,name)`. |
| `app.building_profile` | `dataset_id uuid FK dataset ON DELETE CASCADE`; `object_id text NOT NULL`; `dataset_revision integer CHECK >0`; `profile jsonb NOT NULL`; `provenance jsonb NOT NULL`; `generator_version text NOT NULL`; `source_extent jsonb`; `bounding_box geometry(POLYGONZ,4326)`; `updated_at`; PK `(dataset_id,object_id,dataset_revision)`; CHECK `object_id <> ''`. |

Status values are frozen here and shared by later plans:

- Dataset: `uploaded`, `validating`, `validation_failed`, `ready_to_import`, `importing`, `import_failed`, `processing_visuals`, `ready`, `partially_ready`, `archived`.
- Job type: `inspect`, `validate`, `import`, `rebuild_tiles`, `export`.
- Job status: `queued`, `running`, `failed`, `cancelled`, `interrupted`, `completed`.
- Provenance type: `source`, `derived`, `synthetic`, `user-entered`, `external`.
- Legal job transitions: `queued → running|cancelled`; `running → completed|failed|cancelled|interrupted`. Retry creates a new `queued` row and never reopens a terminal row.

### Task 1: Pin repository hygiene, native 3DCityDB build, Compose, and Make lifecycle

**Files:**
- Create: `.gitignore`
- Create: `.env.example`
- Create: `Makefile`
- Create: `compose.yaml`
- Create: `pyproject.toml`
- Create: `requirements.lock`
- Create: `pnpm-workspace.yaml`
- Create: `infrastructure/build-3dcitydb.sh`
- Create: `infrastructure/verify-images.sh`
- Create: `infrastructure/docker/api.Dockerfile`
- Create: `infrastructure/docker/worker.Dockerfile`
- Create: `infrastructure/docker/web.Dockerfile`
- Create: `infrastructure/database/001-roles.sh`
- Create: `tests/foundation/test_repository_contract.py`

**Interfaces:**
- Produces Compose services named `db`, `redis`, `api`, `worker`, and `web`.
- Produces `make setup`, `make dev`, `make stop`, `make logs`, `make test`, and `make lint`.
- Produces default `CITYDB_IMAGE=owlcity/3dcitydb-pg:5.1.0-arm64` and `CITYDB_PLATFORM=linux/arm64`; fallback requires both explicit environment overrides.
- Produces `storage/reports/phase0-3dcitydb-image.json` with `mode`, `sourceRef`, `sourceSha256`, `imageId`, `architecture`, `postgresVersion`, and `postgisVersion`.

- [ ] **Step 1: Write failing root-contract tests**

```python
from pathlib import Path
import yaml


def test_generated_and_source_inputs_are_ignored() -> None:
    lines = set(Path('.gitignore').read_text().splitlines())
    assert {'data/', '*.pdf', '.DS_Store', '.env', '.env.*', '!.env.example',
            'storage/', '*.log', '__pycache__/', '.pytest_cache/'} <= lines


def test_compose_has_one_database_authority_and_all_healthchecks() -> None:
    compose = yaml.safe_load(Path('compose.yaml').read_text())
    assert set(compose['services']) == {'db', 'redis', 'api', 'worker', 'web'}
    assert compose['services']['db']['image'] == '${CITYDB_IMAGE:-owlcity/3dcitydb-pg:5.1.0-arm64}'
    assert compose['services']['db']['platform'] == '${CITYDB_PLATFORM:-linux/arm64}'
    assert all('healthcheck' in compose['services'][name] for name in compose['services'])
    assert 'postgres' not in compose['services']


def test_make_exposes_required_targets() -> None:
    makefile = Path('Makefile').read_text()
    for target in ('setup:', 'dev:', 'stop:', 'logs:', 'test:', 'lint:'):
        assert target in makefile
    setup_body = makefile.split('setup:', 1)[1].split('\ndev:', 1)[0]
    assert 'docker compose up -d --wait --wait-timeout 300' in setup_body
    assert 'http://localhost:3000' in setup_body
    assert 'http://localhost:8000/api/v1/health' in setup_body
```

- [ ] **Step 2: Run the tests to verify failure**

Run: `pytest tests/foundation/test_repository_contract.py -v`

Expected: FAIL because the root files do not exist.

- [ ] **Step 3: Implement the exact native build and lifecycle contracts**

`infrastructure/build-3dcitydb.sh` must use `set -euo pipefail`, download only `https://github.com/3dcitydb/3dcitydb/archive/refs/tags/v5.1.0.tar.gz`, compare its SHA-256 to the pinned value above, extract into `mktemp -d`, verify `git ls-remote` returns the pinned commit, and run:

```bash
docker build \
  --platform linux/arm64 \
  --build-arg BASEIMAGE_TAG=17-3.5 \
  --build-arg CITYDB_VERSION=5.1.0 \
  --tag owlcity/3dcitydb-pg:5.1.0-arm64 \
  "$source_root/3dcitydb-5.1.0"
```

After the build, inspect `.Architecture == arm64`; then start the database and record `SHOW server_version` and `SELECT postgis_full_version()` in the Phase-0 report. `verify-images.sh` verifies the tool manifest-list digest and verifies the amd64 fallback digest without pulling it as the default.

The Compose database uses the image variables above, binds `127.0.0.1:${POSTGRES_PORT:-5432}:5432`, mounts `citydb_data`, mounts `001-roles.sh` read-only, and sets `SRID=4326`; source CRS remains per dataset in `app.dataset`. Redis uses `redis:7.4.5-alpine@sha256:bb186d083732f669da90be8b0f975a37812b15e913465bb14d845db72a4e3e08`. API/worker use the pinned Python/tool images; all application containers run as a numeric non-root user. Ollama is not a Compose service.

`Makefile` implements the full-stack lifecycle. `setup` starts only the database dependencies long enough to migrate, then starts all five services, waits on their declared health checks, and prints the two user-facing URLs:

```make
setup:
	test -f .env || cp .env.example .env
	mkdir -p storage/uploads storage/exports storage/reports storage/tiles storage/tmp
	./infrastructure/verify-images.sh
	./infrastructure/build-3dcitydb.sh
	docker compose build api worker web
	docker compose up -d db redis
	docker compose up -d --wait --wait-timeout 300 db redis
	docker compose run --rm api alembic upgrade head
	docker compose up -d
	docker compose up -d --wait --wait-timeout 300
	@printf '%s\n' 'OwlCity UI: http://localhost:3000' 'OwlCity API health: http://localhost:8000/api/v1/health'

dev:
	docker compose up --build -d
	docker compose ps

stop:
	docker compose down

logs:
	docker compose logs --tail=200 -f

test:
	docker compose run --rm api pytest apps/api/tests tests/foundation
	docker compose run --rm worker pytest apps/worker/tests
	docker compose run --rm web pnpm test

lint:
	docker compose run --rm api ruff check apps/api apps/worker tests
	docker compose run --rm web pnpm lint
	docker compose run --rm web pnpm typecheck
```

`setup` never overwrites an existing `.env`, returns non-zero when any service does not become healthy within 300 seconds, and does not report URLs before all five health checks pass. `stop` never removes volumes. The diagnostic fallback is run only with:

```bash
CITYDB_IMAGE='3dcitydb/3dcitydb-pg:5.1.0@sha256:d24431923fb0b97253b5bcfba821056140976afe65ad87fe818c9cc49195fedb' \
CITYDB_PLATFORM=linux/amd64 make dev
```

- [ ] **Step 4: Verify configuration without starting mutable services**

Run: `pytest tests/foundation/test_repository_contract.py -v && docker compose config --quiet && make -n setup dev stop logs test lint`

Expected: PASS; Compose resolves five services, Make exposes the exact lifecycle, and no web package/source file was created.

- [ ] **Step 5: Commit**

```bash
git add .gitignore .env.example Makefile compose.yaml pyproject.toml requirements.lock pnpm-workspace.yaml infrastructure tests/foundation/test_repository_contract.py
git commit -m "feat(infra): pin native Apple Silicon foundation" -m "Build 3DCityDB v5.1.0 from verified official source for arm64 and retain the published amd64 digest only as an explicit diagnostic fallback."
```

### Task 2: Bootstrap settings, database engines, FastAPI, and stable GET health contracts

**Files:**
- Create: `apps/api/app/__init__.py`
- Create: `apps/api/app/settings.py`
- Create: `apps/api/app/db.py`
- Create: `apps/api/app/health_contracts.py`
- Create: `apps/api/app/routes/__init__.py`
- Create: `apps/api/app/routes/health.py`
- Create: `apps/api/app/main.py`
- Create: `apps/api/tests/test_bootstrap_health.py`

**Interfaces:**
- Produces `Settings(storage_root: Path, database_url: str, migration_database_url: str, redis_url: str, allowed_origins: tuple[str, ...], ollama_base_url: str, ollama_model: str, worker_heartbeat_ttl_s: int)`.
- Produces `create_engine_from_settings(settings: Settings) -> Engine` and request-scoped `get_connection() -> Iterator[Connection]`.
- Produces `HealthStatus = Literal['ok','degraded','unavailable']`, `HealthComponent(service: Literal['database','redis','worker','llm'], status: HealthStatus, detail: str, checked_at: datetime, metadata: dict[str, object])`, and `HealthResponse(status: Literal['ok','degraded'], services: list[HealthComponent])`.
- Produces GET `/api/v1/health`, `/api/v1/health/database`, `/api/v1/health/worker`, and `/api/v1/health/llm`.
- Produces `register_llm_probe(probe: Callable[[], Awaitable[HealthComponent]]) -> None`; the default LLM probe returns `degraded` and an Indonesian `ollama pull qwen2.5:3b` action.

- [ ] **Step 1: Write failing settings and route tests**

```python
def test_health_routes_are_get_only(client: TestClient) -> None:
    for path in ('/api/v1/health', '/api/v1/health/database',
                 '/api/v1/health/worker', '/api/v1/health/llm'):
        assert client.get(path).status_code == 200
        assert client.post(path).status_code == 405


def test_llm_degradation_does_not_fail_api_health(client: TestClient) -> None:
    llm = client.get('/api/v1/health/llm').json()
    overall = client.get('/api/v1/health').json()
    assert llm['status'] == 'degraded'
    assert overall['status'] == 'ok'
    assert 'ollama pull qwen2.5:3b' in llm['detail']
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/api/tests/test_bootstrap_health.py -v`

Expected: FAIL with missing settings/main/health modules.

- [ ] **Step 3: Implement typed settings and probe injection**

```python
class HealthComponent(BaseModel):
    service: Literal['database', 'redis', 'worker', 'llm']
    status: Literal['ok', 'degraded', 'unavailable']
    detail: str
    checked_at: datetime
    metadata: dict[str, object] = Field(default_factory=dict)


class HealthResponse(BaseModel):
    status: Literal['ok', 'degraded']
    services: list[HealthComponent]


LlmProbe = Callable[[], Awaitable[HealthComponent]]


class HealthProbeRegistry:
    def __init__(self, llm_probe: LlmProbe) -> None:
        self._llm_probe = llm_probe

    def register_llm_probe(self, probe: LlmProbe) -> None:
        self._llm_probe = probe

    async def llm(self) -> HealthComponent:
        return await self._llm_probe()
```

`database` executes `SELECT 1`; `worker` reads and validates the Redis heartbeat contract from Task 5; `llm` uses only the injected probe. `create_app(settings, probes)` registers the health router once, installs local-origin CORS, emits correlation IDs, and exposes no API domain contracts. Do not create `api_contracts.py`.

- [ ] **Step 4: Run passing checks**

Run: `pytest apps/api/tests/test_bootstrap_health.py -v && ruff check apps/api/app/settings.py apps/api/app/db.py apps/api/app/health_contracts.py apps/api/app/routes/health.py apps/api/app/main.py`

Expected: PASS; POST health is rejected, database failure is visible, worker absence is degraded, and LLM absence does not fail core health.

- [ ] **Step 5: Commit**

```bash
git add apps/api/app apps/api/tests/test_bootstrap_health.py
git commit -m "feat(api): bootstrap stable service health contracts" -m "Keep health GET-only and make native Ollama an injected degraded component rather than a core API dependency."
```

### Task 3: Create the complete Alembic `app` schema and fixed role grants

**Files:**
- Create: `alembic.ini`
- Create: `apps/api/alembic/env.py`
- Create: `apps/api/alembic/script.py.mako`
- Create: `apps/api/alembic/versions/0001_app_schema.py`
- Create: `apps/api/tests/test_app_schema_migration.py`

**Interfaces:**
- Consumes `MIGRATION_DATABASE_URL` only in Alembic; runtime code continues to use `DATABASE_URL`.
- Produces every table and constraint in the database matrix above.
- Produces grants: `owlcity_app` may CRUD application/API rows; `owlcity_worker` may CRUD job/import/export/visual rows and read dataset rows; `owlcity_reader` receives SELECT only. None receives DDL.

- [ ] **Step 1: Write failing migration-contract tests**

```python
EXPECTED_TABLES = {
    'upload', 'dataset', 'job', 'job_event', 'dataset_cityobject',
    'dataset_statistics', 'logical_building', 'logical_building_member',
    'field_provenance', 'visual_cache', 'conversation', 'message',
    'tool_run', 'export', 'saved_query', 'building_profile',
}


def test_upgrade_creates_complete_application_schema(migrated_connection) -> None:
    rows = migrated_connection.execute(text(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'app'"
    )).scalars()
    assert set(rows) == EXPECTED_TABLES


def test_job_and_dataset_status_constraints_reject_unknown_values(migrated_connection) -> None:
    with pytest.raises(IntegrityError):
        migrated_connection.execute(text(
            "INSERT INTO app.job(job_id,type,status,progress,phase,message,"
            "cancellation_requested,created_at) VALUES "
            "(:id,'import','imaginary',0,'queued','queued',false,now())"
        ), {'id': uuid4()})


def test_application_envelopes_use_postgis_4326_and_conversation_is_dataset_scoped(
    migrated_connection,
) -> None:
    for table in ('dataset', 'dataset_cityobject', 'dataset_statistics',
                  'logical_building', 'building_profile'):
        assert migrated_connection.scalar(
            text("SELECT Find_SRID('app', :table, 'bounding_box')"),
            {'table': table},
        ) == 4326
    columns = set(migrated_connection.execute(text(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema='app' AND table_name='conversation'"
    )).scalars())
    assert {'dataset_id', 'title'} <= columns
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/api/tests/test_app_schema_migration.py -v`

Expected: FAIL because the Alembic environment and migration do not exist.

- [ ] **Step 3: Implement exact core tables and all matrix siblings**

Use named constraints. The migration must contain these definitions verbatim for the durable core:

```python
op.create_table(
    'dataset',
    sa.Column('dataset_id', postgresql.UUID(as_uuid=True), primary_key=True),
    sa.Column('upload_id', postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column('display_name', sa.Text(), nullable=False),
    sa.Column('source_filename', sa.Text(), nullable=False),
    sa.Column('source_format', sa.Text(), nullable=False),
    sa.Column('source_version', sa.Text()),
    sa.Column('source_crs', sa.Text()),
    sa.Column('storage_crs', sa.Text(), nullable=False, server_default='EPSG:4326'),
    sa.Column('source_extent', postgresql.JSONB()),
    sa.Column('bounding_box', Geometry(geometry_type='POLYGONZ', srid=4326)),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('object_count', sa.Integer(), nullable=False, server_default='0'),
    sa.Column('building_count', sa.Integer(), nullable=False, server_default='0'),
    sa.Column('lod_summary', postgresql.JSONB(), nullable=False, server_default='{}'),
    sa.Column('revision', sa.Integer(), nullable=False, server_default='1'),
    sa.Column('source_checksum', sa.CHAR(64), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text("timezone('utc', now())")),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text("timezone('utc', now())")),
    sa.Column('archived_at', sa.DateTime(timezone=True)),
    sa.ForeignKeyConstraint(['upload_id'], ['app.upload.upload_id'], name='fk_dataset_upload'),
    sa.CheckConstraint("source_format IN ('citygml','cityjson')", name='ck_dataset_source_format'),
    sa.CheckConstraint("storage_crs = 'EPSG:4326'", name='ck_dataset_storage_crs'),
    sa.CheckConstraint("status IN ('uploaded','validating','validation_failed','ready_to_import','importing','import_failed','processing_visuals','ready','partially_ready','archived')", name='ck_dataset_status'),
    sa.CheckConstraint('object_count >= 0 AND building_count >= 0 AND revision > 0', name='ck_dataset_counts_revision'),
    sa.UniqueConstraint('source_checksum', 'revision', name='uq_dataset_checksum_revision'),
    schema='app',
)

op.create_table(
    'job',
    sa.Column('job_id', postgresql.UUID(as_uuid=True), primary_key=True),
    sa.Column('type', sa.Text(), nullable=False),
    sa.Column('dataset_id', postgresql.UUID(as_uuid=True)),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('progress', sa.SmallInteger(), nullable=False, server_default='0'),
    sa.Column('phase', sa.Text(), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('input_metadata', postgresql.JSONB(), nullable=False, server_default='{}'),
    sa.Column('output_metadata', postgresql.JSONB(), nullable=False, server_default='{}'),
    sa.Column('error', postgresql.JSONB()),
    sa.Column('cancellation_requested', sa.Boolean(), nullable=False, server_default=sa.false()),
    sa.Column('retry_of_job_id', postgresql.UUID(as_uuid=True)),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text("timezone('utc', now())")),
    sa.Column('started_at', sa.DateTime(timezone=True)),
    sa.Column('finished_at', sa.DateTime(timezone=True)),
    sa.ForeignKeyConstraint(['dataset_id'], ['app.dataset.dataset_id'], name='fk_job_dataset'),
    sa.ForeignKeyConstraint(['retry_of_job_id'], ['app.job.job_id'], name='fk_job_retry'),
    sa.CheckConstraint("type IN ('inspect','validate','import','rebuild_tiles','export')", name='ck_job_type'),
    sa.CheckConstraint("status IN ('queued','running','failed','cancelled','interrupted','completed')", name='ck_job_status'),
    sa.CheckConstraint('progress BETWEEN 0 AND 100', name='ck_job_progress'),
    schema='app',
)
op.create_index('uq_job_retry_successor', 'job', ['retry_of_job_id'], unique=True,
                schema='app', postgresql_where=sa.text('retry_of_job_id IS NOT NULL'))

op.create_table(
    'job_event',
    sa.Column('event_id', sa.BigInteger(), sa.Identity(), primary_key=True),
    sa.Column('job_id', postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('progress', sa.SmallInteger(), nullable=False),
    sa.Column('phase', sa.Text(), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('error', postgresql.JSONB()),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text("timezone('utc', now())")),
    sa.ForeignKeyConstraint(['job_id'], ['app.job.job_id'], ondelete='CASCADE', name='fk_job_event_job'),
    sa.CheckConstraint("kind IN ('snapshot','progress','terminal')", name='ck_job_event_kind'),
    sa.CheckConstraint('progress BETWEEN 0 AND 100', name='ck_job_event_progress'),
    schema='app',
)
op.create_index('ix_job_event_job_cursor', 'job_event', ['job_id', 'event_id'], schema='app')

op.create_table(
    'dataset_cityobject',
    sa.Column('dataset_id', postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column('cityobject_id', sa.BigInteger(), nullable=False),
    sa.Column('dataset_revision', sa.Integer(), nullable=False),
    sa.Column('gml_id', sa.Text()),
    sa.Column('object_class', sa.Text(), nullable=False),
    sa.Column('lod', sa.Text()),
    sa.Column('display_name', sa.Text()),
    sa.Column('has_geometry', sa.Boolean(), nullable=False, server_default=sa.false()),
    sa.Column('source_extent', postgresql.JSONB()),
    sa.Column('bounding_box', Geometry(geometry_type='POLYGONZ', srid=4326)),
    sa.PrimaryKeyConstraint('dataset_id', 'cityobject_id', name='pk_dataset_cityobject'),
    sa.ForeignKeyConstraint(['dataset_id'], ['app.dataset.dataset_id'], ondelete='CASCADE', name='fk_mapping_dataset'),
    sa.UniqueConstraint('dataset_id', 'gml_id', name='uq_mapping_dataset_gml_id'),
    sa.CheckConstraint('dataset_revision > 0', name='ck_mapping_revision'),
    schema='app',
)

op.create_table(
    'conversation',
    sa.Column('conversation_id', postgresql.UUID(as_uuid=True), primary_key=True),
    sa.Column('dataset_id', postgresql.UUID(as_uuid=True)),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('locale', sa.Text(), nullable=False, server_default='id'),
    sa.Column('provider', sa.Text(), nullable=False),
    sa.Column('model', sa.Text(), nullable=False),
    sa.Column('active_turn_message_id', postgresql.UUID(as_uuid=True)),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text("timezone('utc', now())")),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text("timezone('utc', now())")),
    sa.ForeignKeyConstraint(['dataset_id'], ['app.dataset.dataset_id'], ondelete='SET NULL', name='fk_conversation_dataset'),
    sa.CheckConstraint("locale IN ('id','en')", name='ck_conversation_locale'),
    schema='app',
)

op.create_table(
    'saved_query',
    sa.Column('saved_query_id', postgresql.UUID(as_uuid=True), primary_key=True),
    sa.Column('dataset_id', postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('tool_name', sa.Text(), nullable=False),
    sa.Column('arguments', postgresql.JSONB(), nullable=False),
    sa.Column('locale', sa.Text(), nullable=False, server_default='id'),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text("timezone('utc', now())")),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text("timezone('utc', now())")),
    sa.ForeignKeyConstraint(['dataset_id'], ['app.dataset.dataset_id'], ondelete='CASCADE', name='fk_saved_query_dataset'),
    sa.CheckConstraint("tool_name IN ('get_dataset_summary','search_buildings','get_building_details','compare_buildings','aggregate_buildings')", name='ck_saved_query_tool'),
    sa.CheckConstraint("locale IN ('id','en')", name='ck_saved_query_locale'),
    sa.UniqueConstraint('dataset_id', 'name', name='uq_saved_query_dataset_name'),
    schema='app',
)

op.create_table(
    'building_profile',
    sa.Column('dataset_id', postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column('object_id', sa.Text(), nullable=False),
    sa.Column('dataset_revision', sa.Integer(), nullable=False),
    sa.Column('profile', postgresql.JSONB(), nullable=False),
    sa.Column('provenance', postgresql.JSONB(), nullable=False),
    sa.Column('generator_version', sa.Text(), nullable=False),
    sa.Column('source_extent', postgresql.JSONB()),
    sa.Column('bounding_box', Geometry(geometry_type='POLYGONZ', srid=4326)),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text("timezone('utc', now())")),
    sa.PrimaryKeyConstraint('dataset_id', 'object_id', 'dataset_revision', name='pk_building_profile'),
    sa.ForeignKeyConstraint(['dataset_id'], ['app.dataset.dataset_id'], ondelete='CASCADE', name='fk_building_profile_dataset'),
    sa.CheckConstraint("object_id <> '' AND dataset_revision > 0", name='ck_building_profile_identity'),
    schema='app',
)
```

Create the other nine tables exactly from the matrix, including PostGIS `Geometry(geometry_type='POLYGONZ', srid=4326)` envelopes, source-extent JSON, both composite foreign keys on `logical_building_member`, the post-create conversation active-turn FK, every CHECK set, GiST indexes on each queryable `bounding_box`, and reverse-order downgrade. Grant schema/table/sequence privileges only after all tables exist.

- [ ] **Step 4: Verify upgrade, constraints, grants, and downgrade**

Run: `pytest apps/api/tests/test_app_schema_migration.py -v && alembic upgrade head && alembic downgrade base && alembic upgrade head`

Expected: PASS; all 16 tables return after re-upgrade, application envelopes report SRID 4326, conversation dataset/title columns exist, invalid statuses fail, mapping uniqueness holds, retry successor is unique, reader writes fail, and worker cannot create/drop tables.

- [ ] **Step 5: Commit**

```bash
git add alembic.ini apps/api/alembic apps/api/tests/test_app_schema_migration.py
git commit -m "feat(db): add durable OwlCity application schema" -m "Keep dataset mappings, job events, provenance, conversations, visual revisions, and exports in app without foreign-keying or writing 3DCityDB core tables."
```

### Task 4: Implement durable-then-enqueue delivery and atomic job/event transitions

**Files:**
- Create: `apps/api/app/queue.py`
- Create: `apps/worker/worker/__init__.py`
- Create: `apps/worker/worker/queue.py`
- Create: `apps/worker/worker/job_repository.py`
- Create: `apps/worker/worker/runtime.py`
- Create: `apps/worker/tests/test_job_runtime.py`

**Interfaces:**
- Produces API `enqueue(job_id: UUID) -> None` on Redis list `owlcity:jobs`.
- Produces worker `RedisJobQueue.dequeue(timeout_s: int = 5) -> UUID | None`.
- Produces `JobSnapshot(job_id: UUID, type: str, dataset_id: UUID | None, status: str, progress: int, phase: str, cancellation_requested: bool)`.
- Produces `JobRepository.claim(job_id: UUID) -> JobSnapshot | None`, `transition(job_id: UUID, status: JobStatus, progress: int, phase: str, message: str, error: dict[str, object] | None = None) -> JobSnapshot`, `is_cancellation_requested(job_id: UUID) -> bool`, and `interrupt_running_jobs() -> int`.
- Produces `JobHandler = Callable[[JobSnapshot, JobRepository], Awaitable[None]]` and `SerialWorker.run_once() -> bool`.

- [ ] **Step 1: Write failing duplicate-delivery and durability tests**

```python
@pytest.mark.anyio
async def test_duplicate_redis_delivery_claims_job_once(runtime, queued_job_id) -> None:
    await runtime.queue.push(queued_job_id)
    await runtime.queue.push(queued_job_id)
    assert await runtime.worker.run_once() is True
    assert await runtime.worker.run_once() is True
    assert runtime.handler_calls == [queued_job_id]


def test_transition_updates_job_and_event_in_one_transaction(repository, queued_job_id) -> None:
    claimed = repository.claim(queued_job_id)
    completed = repository.transition(claimed.job_id, 'completed', 100, 'completed', 'Selesai')
    events = repository.events_after(claimed.job_id, 0)
    assert completed.status == 'completed'
    assert [event.kind for event in events] == ['progress', 'terminal']
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/worker/tests/test_job_runtime.py -v`

Expected: FAIL because queue, repository, and serial runtime do not exist.

- [ ] **Step 3: Implement bound Redis delivery and legal transitions**

```python
LEGAL_TRANSITIONS = {
    'queued': frozenset({'running', 'cancelled'}),
    'running': frozenset({'completed', 'failed', 'cancelled', 'interrupted'}),
}


class SerialWorker:
    def __init__(self, queue: RedisJobQueue, repository: JobRepository,
                 handlers: Mapping[str, JobHandler]) -> None:
        self._queue = queue
        self._repository = repository
        self._handlers = handlers

    async def run_once(self) -> bool:
        job_id = await self._queue.dequeue()
        if job_id is None:
            return False
        snapshot = self._repository.claim(job_id)
        if snapshot is None:
            return True
        handler = self._handlers.get(snapshot.type)
        if handler is None:
            self._repository.transition(snapshot.job_id, 'failed', snapshot.progress,
                                        snapshot.phase, 'Jenis pekerjaan tidak didukung.',
                                        {'code': 'JOB_HANDLER_MISSING', 'retryEligible': False})
            return True
        await handler(snapshot, self._repository)
        return True
```

`claim` is a single `UPDATE app.job SET status='running', started_at=:started_at WHERE job_id=:job_id AND status='queued' RETURNING job_id,type,dataset_id,status,progress,phase,cancellation_requested` followed in the same transaction by a `progress` event. `transition` locks the row, checks `LEGAL_TRANSITIONS`, updates it, and inserts its event in one transaction; terminal transitions set `finished_at`. Redis duplicates are therefore harmless. API services first insert/commit `app.job`, then call `enqueue`; if Redis is unavailable the durable queued row remains recoverable.

- [ ] **Step 4: Run passing verification**

Run: `pytest apps/worker/tests/test_job_runtime.py -v && ruff check apps/api/app/queue.py apps/worker/worker`

Expected: PASS; duplicate delivery invokes one handler, illegal transitions fail without an event, terminal state/event commit together, and an interrupted process is recoverable.

- [ ] **Step 5: Commit**

```bash
git add apps/api/app/queue.py apps/worker/worker apps/worker/tests/test_job_runtime.py
git commit -m "feat(worker): add durable serial Redis job runtime" -m "Claim persisted jobs atomically, record each event with its transition, and make duplicate Redis delivery harmless at concurrency one."
```

### Task 5: Add worker heartbeat, Compose health commands, and Phase-0 verification

**Files:**
- Create: `apps/worker/worker/healthcheck.py`
- Create: `apps/worker/worker/main.py`
- Create: `apps/worker/tests/test_worker_health.py`
- Modify: `apps/api/app/routes/health.py`
- Modify: `compose.yaml`
- Modify: `tests/foundation/test_repository_contract.py`

**Interfaces:**
- Produces Redis key `owlcity:worker:heartbeat` with JSON `{"workerId": str, "concurrency": 1, "lastSeen": RFC3339}` and TTL `30`.
- Produces `python -m worker.healthcheck`, exiting `0` only when the heartbeat parses, concurrency is `1`, and age is at most `30` seconds.
- Produces composite health rules: database/Redis/API failures make overall health `degraded`; worker/LLM absence is a component degradation but `/api/v1/health` remains HTTP 200.

- [ ] **Step 1: Write failing heartbeat and Compose health tests**

```python
def test_heartbeat_requires_serial_worker(fake_redis, fixed_clock) -> None:
    write_heartbeat(fake_redis, 'worker-1', concurrency=1, now=fixed_clock.now())
    assert check_heartbeat(fake_redis, now=fixed_clock.now()).status == 'ok'
    write_heartbeat(fake_redis, 'worker-2', concurrency=2, now=fixed_clock.now())
    assert check_heartbeat(fake_redis, now=fixed_clock.now()).status == 'unavailable'


def test_every_compose_healthcheck_uses_the_real_service_contract() -> None:
    compose = yaml.safe_load(Path('compose.yaml').read_text())
    assert 'pg_isready' in ' '.join(compose['services']['db']['healthcheck']['test'])
    assert 'redis-cli' in ' '.join(compose['services']['redis']['healthcheck']['test'])
    assert '/api/v1/health' in ' '.join(compose['services']['api']['healthcheck']['test'])
    assert 'worker.healthcheck' in ' '.join(compose['services']['worker']['healthcheck']['test'])
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/worker/tests/test_worker_health.py tests/foundation/test_repository_contract.py -v`

Expected: FAIL until heartbeat and final health commands exist.

- [ ] **Step 3: Implement heartbeat loop and real health checks**

`main.py` creates one `SerialWorker`, starts a 10-second heartbeat task, calls `interrupt_running_jobs()` once on startup, re-enqueues recoverable queued rows, and repeatedly awaits `run_once()`. It never creates a task pool. SIGTERM stops dequeueing, requests cooperative completion of the active handler, and transitions an unfinished active job to `interrupted`.

Compose health commands must use the real contracts:

```yaml
db:
  healthcheck:
    test: ["CMD-SHELL", "pg_isready -U $$POSTGRES_USER -d $$POSTGRES_DB"]
redis:
  healthcheck:
    test: ["CMD", "redis-cli", "ping"]
api:
  healthcheck:
    test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)"]
worker:
  healthcheck:
    test: ["CMD", "python3", "-m", "worker.healthcheck"]
web:
  healthcheck:
    test: ["CMD", "node", "-e", "fetch('http://127.0.0.1:3000').then(r=>{if(!r.ok)process.exit(1)})"]
```

- [ ] **Step 4: Run the complete foundation gate**

Run: `pytest tests/foundation apps/api/tests/test_bootstrap_health.py apps/api/tests/test_app_schema_migration.py apps/worker/tests -v && ruff check apps/api apps/worker tests && docker compose config --quiet && git diff --check`

Expected: PASS. On Apple Silicon, also run `make setup && make dev && docker compose ps`; `phase0-3dcitydb-image.json` must record `mode=native-source-build`, `architecture=arm64`, PostgreSQL 17, and PostGIS 3.5. If only the amd64 fallback runs, record `mode=amd64-emulation` and treat native-performance acceptance as blocked.

- [ ] **Step 5: Commit**

```bash
git add apps/worker/worker/healthcheck.py apps/worker/worker/main.py apps/worker/tests/test_worker_health.py apps/api/app/routes/health.py compose.yaml tests/foundation/test_repository_contract.py
git commit -m "feat(infra): verify serial worker and service health" -m "Use durable jobs plus a bounded Redis heartbeat and record whether 3DCityDB runs natively or under explicit amd64 emulation."
```

## Review checklist

- The native image is built from the pinned official v5.1.0 source/Dockerfile; the official Docker Hub digest is only the explicit amd64 fallback.
- No standalone PostgreSQL/PostGIS image can drift from 3DCityDB.
- `.gitignore` explicitly covers `data/`, `*.pdf`, `.DS_Store`, secrets, and generated storage.
- Foundation owns no web package/source/test file and does not create `api_contracts.py`.
- Every app table, column, CHECK, FK, unique/index, status, and role grant is fixed in this plan.
- A job/event transition is atomic, Redis delivery may repeat safely, and the worker creates no concurrency pool.
- Database, worker, and LLM health contracts are GET-only and independently observable.

## Execution handoff

Plan complete and saved to `docs/superpowers/plans/2026-07-29-owlcity-foundation-infrastructure.md`. Execute with Subagent-Driven development: one implementing agent and one independent infrastructure reviewer per checked task.
