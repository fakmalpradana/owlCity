# OwlCity Ollama Copilot and Exports Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an Indonesian tool-constrained native Ollama Copilot and reproducible result exports.

**Architecture:** FastAPI calls host-native Ollama streaming API with configurable `qwen2.5:3b`, validates structured calls against only five existing tools, and streams tool-grounded answers. Exports run in the serial worker and retain a manifest.

**Tech Stack:** FastAPI, httpx, Pydantic, Ollama API JSON-schema structured output/streaming, citydb-tool, pytest.

## Global Constraints

- Ollama is absent on this machine; document install/model-pull checks before health is green. Model tag is configurable default `qwen2.5:3b`, not a quantization guarantee.
- Indonesian system/repair/tool guidance is mandatory; response follows active locale unless explicitly overridden.
- No cloud provider, raw SQL, raw CityGML prompt, more than three tool iterations, or silent synthetic values.

---

## File map

- Create: `apps/api/app/ollama.py`, `apps/api/app/copilot.py`, `apps/api/app/exporter.py`, `apps/api/tests/test_copilot.py`, `apps/api/tests/test_exporter.py`, `apps/web/src/components/copilot.tsx`.

### Task 1: Implement validated Ollama orchestration

**Files:** Create `ollama.py`, `copilot.py`, `test_copilot.py`.

**Interfaces:**
- Consumes: `ToolRegistry.execute(call: ToolCall) -> Awaitable[QueryResult]`, where `ToolRegistry.names` is exactly the five function names from `apps/api/app/tools.py`.
- Produces: `ChatMessage(role: Literal['system','user','assistant','tool'], content: str)`; `ToolCall(name: str, arguments: dict[str, object])`; `ChatEvent(kind: Literal['token','tool','final','error'], text: str, tool_name: str | None = None)`; `OllamaSettings(base_url: str, model: str = 'qwen2.5:3b')`; `stream_reply(messages: list[ChatMessage], locale: Literal['id','en']) -> AsyncIterator[ChatEvent]`.

- [ ] **Step 1: Write failing tests**

```python
async def test_prompt_is_indonesian_and_tool_is_allowlisted(mock_ollama):
    events = [event async for event in stream_reply([ChatMessage.user('Ringkas dataset')], 'id')]
    assert mock_ollama.system.startswith('Anda adalah') and events[-1].tool_name == 'get_dataset_summary'
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/api/tests/test_copilot.py -v`
Expected: FAIL with missing `stream_reply`.

- [ ] **Step 3: Implement bounded call loop**

```python
for step in range(3):
    response = await client.chat(model=settings.model, messages=messages, stream=True, format=schema)
    call = validate_allowlisted_call(response, registry)
    if call is None: return
    messages.append(tool_result(await registry.execute(call)))
raise RuntimeError('tool loop limit exceeded')
```

- [ ] **Step 4: Run passing tests**

Run: `pytest apps/api/tests/test_copilot.py -v`
Expected: PASS for Indonesian prompt, schema repair once, forbidden SQL text, missing-data honesty, and third-iteration limit.

- [ ] **Step 5: Commit**

```bash
git add apps/api/app/ollama.py apps/api/app/copilot.py apps/api/tests/test_copilot.py
git commit -m "feat(copilot): add constrained Indonesian Ollama tools" -m "Stream only validated calls to the five domain tools and ground claims in their results."
```

### Task 2: Export result scopes with manifests

**Files:** Create `exporter.py`, `test_exporter.py`, `copilot.tsx`.

**Interfaces:**
- Produces: `ExportRequest(dataset_id: UUID, scope: Literal['dataset','result','selection'], format: Literal['cityjson','csv','geojson','json','citygml'], object_ids: list[int] = [])`; `create_export(request: ExportRequest) -> UUID`.

- [ ] **Step 1: Write failing test**

```python
def test_result_export_writes_reproducible_manifest(tmp_path):
    request = ExportRequest(dataset_id='00000000-0000-0000-0000-000000000002', scope='result', format='json', object_ids=[101])
    manifest = export_result(request, tmp_path)
    assert manifest['scope'] == 'result' and manifest['objectIds'] == [101]
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/api/tests/test_exporter.py -v`
Expected: FAIL with missing `export_result`.

- [ ] **Step 3: Implement minimal manifest creation**

```python
return {'datasetId': str(request.dataset_id), 'scope': request.scope,
        'objectIds': request.object_ids, 'format': request.format, 'createdAt': now.isoformat()}
```

- [ ] **Step 4: Run passing tests**

Run: `pytest apps/api/tests/test_exporter.py -v`
Expected: PASS for all five formats, selected/current-result scope, CRS, revision, filters, and provenance notice.

- [ ] **Step 5: Commit**

```bash
git add apps/api/app/exporter.py apps/api/tests/test_exporter.py apps/web/src/components/copilot.tsx
git commit -m "feat(export): preserve result scope and provenance manifests" -m "Make query and selection exports reproducible without exposing raw database internals."
```
