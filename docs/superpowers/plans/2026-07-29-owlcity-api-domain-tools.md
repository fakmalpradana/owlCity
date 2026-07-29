# OwlCity API and Domain Tools Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Provide typed dataset/object/result APIs and five independently testable, SQL-safe domain tools.

**Architecture:** Routes call application services, which call repositories with parameterized statements after runtime schema introspection. Tools return result envelopes usable by both web and Ollama.

**Tech Stack:** FastAPI, Pydantic v2, SQLAlchemy 2, Psycopg, pytest, PostgreSQL/PostGIS.

## Global Constraints

- No raw SQL, raw CityGML, direct frontend database access, or 3DCityDB table-name assumptions.
- Every tool requires `dataset_id`, scoped access, timeout, configured row limit, provenance, structured log metadata, and a safe human summary.
- Public errors contain `code`, localized `message`, safe `details`, `correlationId`, and `nextAction`.
- `CompareBuildingsRequest` is `dataset_id: UUID, object_a_id: int | str, object_b_id: int | str`; `AggregateBuildingsRequest` is `dataset_id: UUID, group_by: Literal['lod','object_class','roof_type'], metric: Literal['count','avg_measured_height']`; both reject unrecognized fields.

---

## File map

- Create: `apps/api/app/contracts.py`, `apps/api/app/routes/datasets.py`, `apps/api/app/routes/objects.py`, `apps/api/app/tools.py`, `apps/api/app/repositories.py`, `apps/api/tests/test_tools.py`, `apps/api/tests/test_query_result.py`.

### Task 1: Freeze result and error contracts

**Files:** Create `contracts.py`, `test_query_result.py`.

**Interfaces:**
- Produces: `Column(key: str, label: str, type: Literal['string','number','integer','boolean'])`; `Execution(tool: str, duration_ms: int, filters: dict[str,object])`; `QueryResult(query_id: UUID, dataset_id: UUID, columns: list[Column], rows: list[dict[str,object]], object_ids: list[int], total: int, page: int, page_size: int, execution: Execution)`; `ApiError(code: str, message: str, details: dict[str,object], correlation_id: str, next_action: str)`.

- [ ] **Step 1: Write failing contract test**

```python
def test_result_is_highlight_ready():
    result = QueryResult.model_validate({'query_id':'00000000-0000-0000-0000-000000000001','dataset_id':'00000000-0000-0000-0000-000000000002','columns':[],'rows':[],'object_ids':[101],'total':1,'page':1,'page_size':50,'execution':{'tool':'search_buildings','duration_ms':1,'filters':{}}})
    assert result.object_ids == [101] and result.execution.tool == 'search_buildings'
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/api/tests/test_query_result.py -v`
Expected: FAIL with import error.

- [ ] **Step 3: Implement Pydantic models**

```python
class Column(BaseModel): key: str; label: str; type: Literal['string','number','integer','boolean']
class Execution(BaseModel): tool: str; duration_ms: int; filters: dict[str, object]
class QueryResult(BaseModel): query_id: UUID; dataset_id: UUID; columns: list[Column]; rows: list[dict[str, object]]; object_ids: list[int]; total: int; page: int; page_size: int; execution: Execution
```

- [ ] **Step 4: Run passing test**

Run: `pytest apps/api/tests/test_query_result.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add apps/api/app/contracts.py apps/api/tests/test_query_result.py
git commit -m "feat(api): define typed result and error envelopes" -m "Make table, viewer, and tool results share stable highlight-ready identifiers."
```

### Task 2: Implement the five bounded tools

**Files:** Create `tools.py`, `repositories.py`, `test_tools.py`.

**Interfaces:**
- Produces: `get_dataset_summary(dataset_id: UUID) -> QueryResult`; `search_buildings(request: SearchBuildingsRequest) -> QueryResult`; `get_building_details(dataset_id: UUID, object_id: int | str) -> QueryResult`; `compare_buildings(request: CompareBuildingsRequest) -> QueryResult`; `aggregate_buildings(request: AggregateBuildingsRequest) -> QueryResult`.

- [ ] **Step 1: Write failing validation and injection tests**

```python
def test_search_rejects_oversized_limit():
    with pytest.raises(ValidationError): SearchBuildingsRequest(dataset_id=uuid4(), limit=5001)
def test_repository_uses_bound_parameters(repo):
    repo.search(SearchBuildingsRequest(dataset_id=uuid4(), text="x';drop table x;--"))
    assert repo.last_statement.params
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/api/tests/test_tools.py -v`
Expected: FAIL with missing request models and tool functions.

- [ ] **Step 3: Implement minimum schemas and repository boundary**

```python
class SearchBuildingsRequest(BaseModel):
    dataset_id: UUID; text: str | None = None; limit: int = Field(50, ge=1, le=5000)
def search_buildings(request: SearchBuildingsRequest) -> QueryResult:
    return repository.search(request, timeout_ms=3000)
```

- [ ] **Step 4: Run passing tool tests**

Run: `pytest apps/api/tests/test_tools.py -v`
Expected: PASS for all five tools, missing-data provenance, DTETI details, and timeout/limit behavior.

- [ ] **Step 5: Commit**

```bash
git add apps/api/app/tools.py apps/api/app/repositories.py apps/api/tests/test_tools.py
git commit -m "feat(api): add validated semantic domain tools" -m "Expose exactly five parameterized, dataset-scoped tools without LLM or raw SQL authority."
```
