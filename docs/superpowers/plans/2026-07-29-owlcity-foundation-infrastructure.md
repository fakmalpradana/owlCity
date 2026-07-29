# OwlCity Foundation and Infrastructure Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Create an arm64 local stack with safe ignored storage, health endpoints, migrations, and a one-concurrency worker.

**Architecture:** Compose starts database, Redis, API, worker, and web; mounted directories are local operational storage. FastAPI writes only application state in `app`; imported schema access is discovered at runtime.

**Tech Stack:** Docker Compose, PostgreSQL/PostGIS/3DCityDB v5 compatible images, Redis, Python 3.12, FastAPI, SQLAlchemy, Alembic, pytest.

## Global Constraints

- Apply all master-plan constraints; `.gitignore` is created before any generated artefact or service start.
- Bind database ports to localhost, run containers non-root when supported, and use worker concurrency `1`.
- Do not guess 3DCityDB table names; expose introspected metadata only after a running DB confirms it.
- Pin Python `3.12`, Node.js `22`, PostgreSQL `16`, Redis `7`, FastAPI `>=0.115,<1`, Pydantic `>=2.10,<3`, SQLAlchemy `>=2.0,<3`, Alembic `>=1.14,<2`, and Psycopg `>=3.2,<4` in lockfiles.

---

## File map

- Create: `.gitignore`, `.env.example`, `docker-compose.yml`, `Makefile`, `infrastructure/docker/api.Dockerfile`, `infrastructure/docker/worker.Dockerfile`, `apps/api/pyproject.toml`, `apps/api/app/main.py`, `apps/api/app/contracts.py`, `apps/api/tests/test_repository_hygiene.py`, `apps/api/tests/test_health.py`, `apps/worker/pyproject.toml`, `apps/worker/worker/main.py`, `apps/worker/tests/test_worker_config.py`.

### Task 1: Establish repository hygiene and compose contracts

**Files:** Create the root files in the File map through `docker-compose.yml`.

**Interfaces:**
- Produces: `POST /api/v1/health -> {"status":"ok","services":{...}}`; environment keys `DATABASE_URL`, `REDIS_URL`, `STORAGE_ROOT`, `OLLAMA_BASE_URL`.

- [ ] **Step 1: Write the failing configuration test**

```python
def test_gitignore_excludes_operational_storage():
    text = Path('.gitignore').read_text()
    assert 'storage/' in text and '.env' in text and 'data/' not in text
```

- [ ] **Step 2: Run it to verify it fails**

Run: `pytest apps/api/tests/test_repository_hygiene.py -v`
Expected: FAIL with `FileNotFoundError: .gitignore`.

- [ ] **Step 3: Write the minimal configuration**

```gitignore
.env
storage/
__pycache__/
node_modules/
.DS_Store
```

Use the current official PostgreSQL/PostGIS 3DCityDB v5-compatible image documented at https://docs.3dcitydb.org/1.3/ after verifying its arm64 manifest with `docker buildx imagetools inspect IMAGE_REFERENCE`; record the exact immutable image digest in `.env.example` as `CITYDB_IMAGE`. Compose uses `${CITYDB_IMAGE}` and binds `127.0.0.1:5432:5432`; Redis uses `redis:7-alpine`.

- [ ] **Step 4: Run configuration checks**

Run: `pytest apps/api/tests/test_repository_hygiene.py -v && docker compose config`
Expected: PASS and valid compose expansion.

- [ ] **Step 5: Commit**

```bash
git add .gitignore .env.example docker-compose.yml Makefile infrastructure/docker apps/api/tests/test_repository_hygiene.py
git commit -m "feat(infra): establish ignored local stack storage" -m "Ignore generated operational state before services create it and bind database access locally."
```

### Task 2: Add API health and worker configuration

**Files:** Create `apps/api/app/main.py`, `apps/api/app/contracts.py`, `apps/api/tests/test_health.py`, `apps/worker/worker/main.py`, `apps/worker/tests/test_worker_config.py`.

**Interfaces:**
- Produces: `HealthResponse(status: Literal['ok','degraded'], services: dict[str,str])`; `worker_concurrency() -> int` returning `1`.

- [ ] **Step 1: Write failing tests**

```python
def test_health_contract(client):
    assert client.get('/api/v1/health').json()['status'] == 'ok'
def test_worker_is_serial():
    assert worker_concurrency() == 1
```

- [ ] **Step 2: Run them to verify failure**

Run: `pytest apps/api/tests/test_health.py apps/worker/tests/test_worker_config.py -v`
Expected: FAIL with module import errors.

- [ ] **Step 3: Implement minimal boot code**

```python
@app.get('/api/v1/health', response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status='ok', services={'api': 'ok'})
def worker_concurrency() -> int: return 1
```

- [ ] **Step 4: Run passing checks**

Run: `pytest apps/api/tests/test_health.py apps/worker/tests/test_worker_config.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add apps/api apps/worker
git commit -m "feat(platform): add health and serial worker contracts" -m "Expose a typed health boundary and lock heavy local work to one concurrent job."
```
