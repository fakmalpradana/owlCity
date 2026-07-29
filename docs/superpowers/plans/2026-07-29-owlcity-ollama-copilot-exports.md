# OwlCity Ollama Copilot and Exports Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver a Bahasa Indonesia-first, tool-constrained native Ollama Copilot and durable, reproducible exports for datasets, result sets, and selections.

**Architecture:** The API probes and streams the host-native Ollama HTTP API with `httpx.AsyncClient`; it only executes a JSON-schema-validated member of the five-tool registry. Conversations and tool runs are durable app-schema records, while chat events are delivered in order through SSE. JSON, CSV, and GeoJSON are encoded from canonical application records; standards CityJSON and CityGML exports are serial worker jobs that invoke fixed official `citydb-tool` export commands and are published only after an immutable manifest is written.

**Tech Stack:** Python 3.12, FastAPI, httpx, Pydantic v2, SQLAlchemy/Psycopg, Server-Sent Events, native Ollama, official `citydb-tool`, pytest, Next.js/TypeScript, Vitest.

## Global Constraints

- Ollama is a macOS-host prerequisite, never a Compose service. `OLLAMA_BASE_URL` defaults to `http://host.docker.internal:11434`; `OLLAMA_MODEL` defaults to `qwen2.5:3b` and is configurable without code changes.
- The default system prompt, repair prompt, tool descriptions, schema errors, and representative evaluations are Bahasa Indonesia. The final answer uses the saved conversation locale (`id` by default, `en` when selected) unless the user explicitly asks for another language.
- The registry exposes exactly `get_dataset_summary`, `search_buildings`, `get_building_details`, `compare_buildings`, and `aggregate_buildings`. The model never receives raw CityGML, database credentials, arbitrary SQL, or a way to change server row limits/timeouts.
- A chat turn has at most three tool executions and at most one schema-repair request. Only one turn per conversation is active. Tool facts, derived values, synthetic values, and missing values must retain visible provenance.
- Export artifacts are generated below `STORAGE_ROOT/exports/<export_id>/`; user filenames never become filesystem paths. Export manifests are required for completed artifacts and use stable English machine keys.
- CityJSON and CityGML are standards-format worker jobs through the installed `citydb-tool` capability. Do not claim a standards export format is available merely because a manifest can name it.

---

## File map

- Create: `apps/api/app/ollama.py`, `apps/api/app/copilot.py`, `apps/api/app/routes/conversations.py`, `apps/api/app/routes/exports.py`, `apps/api/app/exporter.py`, `apps/api/app/repositories/conversations.py`, `apps/api/app/repositories/exports.py`, `apps/api/tests/test_ollama.py`, `apps/api/tests/test_copilot.py`, `apps/api/tests/test_conversation_routes.py`, `apps/api/tests/test_exporter.py`, `apps/api/tests/test_export_routes.py`, `apps/api/tests/fixtures/copilot/id_tool_calls.json`, `apps/api/tests/fixtures/copilot/id_final_answer.json`, `apps/worker/worker/export_jobs.py`, `apps/worker/worker/export_repository.py`, `apps/worker/tests/test_export_jobs.py`.
- Modify: `apps/api/app/api_contracts.py`, `apps/api/app/routes/api_v1.py`, `apps/worker/worker/main.py`, `apps/web/src/api/schemas.ts`, `apps/web/src/api/client.ts`, `apps/web/src/api/jobs.ts`, `apps/web/src/components/workspace-shell.tsx`, `apps/web/src/components/copilot-panel.tsx`, `apps/web/src/components/export-menu.tsx`, `apps/web/src/i18n/locales.ts`, `apps/web/src/i18n/locale-store.ts`, `apps/web/tests/copilot-panel.test.tsx`, `apps/web/tests/export-menu.test.tsx`.
- Consume without redefining: `apps/api/app/tools/contracts.py`, `apps/api/app/tools/registry.py`, and `apps/api/app/tools/service.py` from the API plan. There is one `ToolRegistry`, owned by `apps/api/app/tools/registry.py`.

### Task 1: Add the native Ollama health and ordered NDJSON adapter

**Files:**
- Create: `apps/api/app/ollama.py`, `apps/api/tests/test_ollama.py`.

**Interfaces:**
- Consumes: `GET /api/v1/health/llm` and `HealthResponse` owned by the foundation plan.
- Produces: `OllamaSettings.from_environment(environment: Mapping[str, str]) -> OllamaSettings`; `OllamaSettings(base_url: str, model: str, connect_timeout_s: float, read_timeout_s: float)`; `OllamaHealth(status: Literal['ok','degraded'], model: str, detail: str)`; `OllamaFrame(message: dict[str, object], done: bool)`; `async def check_ollama(settings: OllamaSettings, client: httpx.AsyncClient) -> OllamaHealth`; `async def stream_chat(settings: OllamaSettings, payload: dict[str, object], client: httpx.AsyncClient) -> AsyncIterator[OllamaFrame]`.

- [ ] **Step 1: Write failing adapter tests with a real NDJSON sequence**

```python
@pytest.mark.anyio
async def test_stream_chat_yields_each_frame_in_wire_order() -> None:
    body = b'{"message":{"content":"Halo"},"done":false}\n{"message":{"content":" dunia"},"done":false}\n{"message":{"content":""},"done":true}\n'
    client = AsyncClient(transport=MockTransport(lambda request: Response(200, content=body)), base_url='http://ollama.test')
    frames = [frame async for frame in stream_chat(OllamaSettings('http://ollama.test', 'qwen2.5:3b', 1.0, 1.0), {'model': 'qwen2.5:3b', 'stream': True}, client)]
    assert [frame.message['content'] for frame in frames] == ['Halo', ' dunia', '']
    assert [frame.done for frame in frames] == [False, False, True]

@pytest.mark.anyio
async def test_health_is_degraded_when_configured_model_is_not_installed() -> None:
    body = b'{"models":[{"name":"llama3:latest"}]}'
    client = AsyncClient(transport=MockTransport(lambda request: Response(200, content=body)), base_url='http://ollama.test')
    health = await check_ollama(OllamaSettings('http://ollama.test', 'qwen2.5:3b', 1.0, 1.0), client)
    assert health.status == 'degraded'
    assert health.detail == 'Model qwen2.5:3b belum tersedia; jalankan: ollama pull qwen2.5:3b'
```

- [ ] **Step 2: Run the tests to verify failure**

Run: `pytest apps/api/tests/test_ollama.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'app.ollama'`.

- [ ] **Step 3: Implement the settings, health probe, and asynchronous NDJSON reader**

```python
@dataclass(frozen=True)
class OllamaSettings:
    base_url: str
    model: str
    connect_timeout_s: float
    read_timeout_s: float

async def stream_chat(settings: OllamaSettings, payload: dict[str, object], client: httpx.AsyncClient) -> AsyncIterator[OllamaFrame]:
    async with client.stream('POST', f'{settings.base_url}/api/chat', json=payload, timeout=httpx.Timeout(settings.read_timeout_s, connect=settings.connect_timeout_s)) as response:
        response.raise_for_status()
        async for line in response.aiter_lines():
            if line:
                raw = json.loads(line)
                yield OllamaFrame(message=raw.get('message', {}), done=bool(raw.get('done', False)))

async def check_ollama(settings: OllamaSettings, client: httpx.AsyncClient) -> OllamaHealth:
    try:
        response = await client.get(f'{settings.base_url}/api/tags', timeout=httpx.Timeout(settings.read_timeout_s, connect=settings.connect_timeout_s))
        names = {str(item.get('name')) for item in response.raise_for_status().json().get('models', [])}
    except httpx.HTTPError:
        return OllamaHealth(status='degraded', model=settings.model, detail='Ollama tidak dapat dihubungi; jalankan aplikasi Ollama di host.')
    if settings.model not in names:
        return OllamaHealth(status='degraded', model=settings.model, detail=f'Model {settings.model} belum tersedia; jalankan: ollama pull {settings.model}')
    return OllamaHealth(status='ok', model=settings.model, detail='Ollama dan model siap digunakan.')
```

Implement `OllamaSettings.from_environment` with `environment.get('OLLAMA_BASE_URL', 'http://host.docker.internal:11434')` and `environment.get('OLLAMA_MODEL', 'qwen2.5:3b')`. Register `check_ollama` with the foundation-owned `/api/v1/health/llm` probe seam without changing `settings.py`, `main.py`, or the health route contract; `/api/v1/health` remains healthy when Copilot is unavailable.

- [ ] **Step 4: Run passing verification**

Run: `pytest apps/api/tests/test_ollama.py -v`

Expected: PASS; tests cover ordered frame delivery, malformed non-empty NDJSON rejection, network degradation, installed-model health, and missing-model health.

- [ ] **Step 5: Commit the narrow change**

```bash
git add apps/api/app/ollama.py apps/api/tests/test_ollama.py
git commit -m "feat(ollama): add native health and ordered NDJSON adapter" -m "Use asynchronous line streaming so host-native Ollama frames retain wire order and a missing model is an actionable degraded state."
```

### Task 2: Freeze Bahasa Indonesia prompts, response schemas, and the five-tool registry

**Files:**
- Create: `apps/api/app/copilot.py`, `apps/api/tests/test_copilot.py`, `apps/api/tests/fixtures/copilot/id_tool_calls.json`, `apps/api/tests/fixtures/copilot/id_final_answer.json`.
- Read: `apps/api/app/api_contracts.py`, `apps/api/app/tools/contracts.py`, `apps/api/app/tools/registry.py`, `apps/api/app/tools/service.py`.

**Interfaces:**
- Consumes: `ToolName` and `ToolResultResponse` from `apps/api/app/api_contracts.py` and the API-owned `ToolRegistry` from `apps/api/app/tools/registry.py`, whose exact execution interface is `ToolRegistry.execute(name: ToolName, payload: dict[str, object], locale: Literal['id','en']) -> ToolResultResponse`.
- Produces: `ToolCall(name: ToolName, arguments: dict[str, object])`; `AssistantReply(kind: Literal['tool_call','final'], text: str = '', call: ToolCall | None = None)`; `INDONESIAN_TOOL_DESCRIPTIONS: dict[ToolName, str]`; `build_tool_guidance() -> str`; `build_system_prompt(locale: Literal['id','en']) -> str`; `build_repair_prompt(error: str) -> str`; `build_payload(history: list[dict[str, str]], locale: Literal['id','en'], settings: OllamaSettings) -> dict[str, object]`; `collect_reply(frames: AsyncIterator[OllamaFrame]) -> str`; `assistant_reply_schema() -> dict[str, object]`.

- [ ] **Step 1: Write failing schema and registry tests**

```python
def test_copilot_uses_the_api_owned_allowlist(registry: ToolRegistry) -> None:
    assert registry.names == frozenset({'get_dataset_summary', 'search_buildings', 'get_building_details', 'compare_buildings', 'aggregate_buildings'})

def test_indonesian_prompt_forbids_sql_and_requires_provenance() -> None:
    prompt = build_system_prompt('id')
    assert 'Jangan pernah menulis atau menjalankan SQL.' in prompt
    assert 'Tandai nilai turunan dan sintetis beserta provenance-nya.' in prompt

def test_reply_schema_rejects_unapproved_tool() -> None:
    with pytest.raises(ValidationError):
        AssistantReply.model_validate({'kind': 'tool_call', 'call': {'name': 'execute_sql', 'arguments': {}}})
```

- [ ] **Step 2: Run the tests to verify failure**

Run: `pytest apps/api/tests/test_copilot.py -v`

Expected: FAIL with import errors for `ToolRegistry`, `AssistantReply`, and `build_system_prompt`.

- [ ] **Step 3: Implement exact prompt and response validation**

```python
class ToolCall(BaseModel):
    name: ToolName
    arguments: dict[str, object]

class AssistantReply(BaseModel):
    kind: Literal['tool_call', 'final']
    text: str = ''
    call: ToolCall | None = None

    @model_validator(mode='after')
    def require_call_only_for_tool_reply(self) -> 'AssistantReply':
        if self.kind == 'tool_call' and self.call is None:
            raise ValueError('tool_call requires call')
        if self.kind == 'final' and self.call is not None:
            raise ValueError('final must not include call')
        return self

def build_system_prompt(locale: Literal['id', 'en']) -> str:
    language = 'Bahasa Indonesia' if locale == 'id' else 'English'
    return f'Anda adalah Copilot OwlCity. Jawab dalam {language}. Untuk pertanyaan dataset, panggil satu alat yang diizinkan. Klaim hanya fakta dari hasil alat. Tandai nilai turunan dan sintetis beserta provenance-nya. Jika data tidak ada, jelaskan ketidakhadirannya tanpa menebak. Jangan pernah menulis atau menjalankan SQL. Jangan meminta atau menampilkan CityGML mentah. Balas hanya JSON yang cocok dengan skema respons.\n{build_tool_guidance()}'

def build_repair_prompt(error: str) -> str:
    return f'JSON sebelumnya tidak valid: {error}. Kirim ulang satu objek JSON yang cocok dengan skema respons; jangan menambah teks lain.'

INDONESIAN_TOOL_DESCRIPTIONS: dict[ToolName, str] = {
    'get_dataset_summary': 'Ringkas metadata, jumlah, LoD, CRS, kualitas, dan data yang hilang.',
    'search_buildings': 'Cari bangunan dengan filter semantik tervalidasi dan paginasi terbatas.',
    'get_building_details': 'Ambil detail satu objek sumber atau bangunan logis DTETI beserta provenance.',
    'compare_buildings': 'Bandingkan dua objek dan tampilkan peringatan konteks koordinat bila diperlukan.',
    'aggregate_buildings': 'Hitung agregat terbatas dengan grup dan metrik yang diizinkan server.',
}

TOOL_REQUEST_MODELS = {
    'get_dataset_summary': GetDatasetSummaryRequest,
    'search_buildings': SearchBuildingsRequest,
    'get_building_details': GetBuildingDetailsRequest,
    'compare_buildings': CompareBuildingsRequest,
    'aggregate_buildings': AggregateBuildingsRequest,
}

def build_tool_guidance() -> str:
    entries = [
        {
            'name': name,
            'description': INDONESIAN_TOOL_DESCRIPTIONS[name],
            'argumentsSchema': TOOL_REQUEST_MODELS[name].model_json_schema(by_alias=True),
        }
        for name in sorted(INDONESIAN_TOOL_DESCRIPTIONS)
    ]
    return 'Alat yang diizinkan beserta skema argumen: ' + json.dumps(entries, ensure_ascii=False)

def assistant_reply_schema() -> dict[str, object]:
    return AssistantReply.model_json_schema()

def build_payload(history: list[dict[str, str]], locale: Literal['id', 'en'], settings: OllamaSettings) -> dict[str, object]:
    return {
        'model': settings.model,
        'stream': True,
        'format': assistant_reply_schema(),
        'options': {'temperature': 0.1, 'num_predict': 1024},
        'messages': [{'role': 'system', 'content': build_system_prompt(locale)}, *history],
    }

async def collect_reply(frames: AsyncIterator[OllamaFrame]) -> str:
    parts: list[str] = []
    async for frame in frames:
        parts.append(str(frame.message.get('content', '')))
    return ''.join(parts)
```

Use `assistant_reply_schema()` as the `format` JSON schema sent to Ollama. Inject the API-owned `ToolRegistry`; Copilot must not declare another registry, dispatch table, tool contract, or tool service. The existing `apps/api/app/tools/contracts.py` validates typed tool requests and `apps/api/app/tools/service.py` performs the bounded operation, while Copilot translates an `AssistantReply` `ValidationError` into one repairable schema error.

- [ ] **Step 4: Run passing verification**

Run: `pytest apps/api/tests/test_copilot.py -v`

Expected: PASS for the exact five names, Indonesian system/repair copy, no SQL capability, unknown-field rejection, tool-argument validation, and both checked-in canonical response fixtures.

- [ ] **Step 5: Commit the narrow change**

```bash
git add apps/api/app/copilot.py apps/api/tests/test_copilot.py apps/api/tests/fixtures/copilot
git commit -m "feat(copilot): constrain Indonesian prompt and tool schemas" -m "Freeze the five-tool allowlist and validate every model response before a repository-backed tool can run."
```

### Task 3: Persist conversations and orchestrate bounded streaming tool turns

**Files:**
- Create: `apps/api/app/routes/conversations.py`, `apps/api/app/repositories/conversations.py`, `apps/api/tests/test_conversation_routes.py`.
- Modify: `apps/api/app/copilot.py`, `apps/api/app/api_contracts.py`, `apps/api/app/routes/api_v1.py`.

**Interfaces:**
- Consumes: `stream_chat`, `AssistantReply`, the API-owned `ToolRegistry`, and `app.conversation`, `app.message`, and `app.tool_run` from the foundation migration.
- Produces: `ConversationCreateRequest(locale: Literal['id','en'] = 'id')`; `MessageCreateRequest(content: str, dataset_id: UUID, locale: Literal['id','en'] | None = None)`; `ConversationResponse(conversation_id: UUID, locale: Literal['id','en'], model: str)`; `MessageResponse(message_id: UUID)`; `ChatEvent(event: Literal['token','tool','final','error'], data: dict[str, object])`; `async def ConversationRepository.claim_turn(conversation_id: UUID, user_message_id: UUID) -> None`; `async def ConversationRepository.release_turn(conversation_id: UUID, user_message_id: UUID) -> None`; `async def ConversationRepository.summarized_messages(conversation_id: UUID) -> list[dict[str, str]]`; `async def ConversationRepository.store_assistant_message(conversation_id: UUID, content: str, locale: Literal['id','en']) -> UUID`; `async def ConversationRepository.store_tool_run(conversation_id: UUID, user_message_id: UUID, tool_name: ToolName, arguments: dict[str, object], duration_ms: int) -> None`; `POST /api/v1/conversations`; `POST /api/v1/conversations/{conversationId}/messages`; `GET /api/v1/conversations/{conversationId}/stream?messageId={messageId}`. Public responses serialize these as `conversationId`, `messageId`, and `datasetId`.

- [ ] **Step 1: Write failing persistence, repair, and SSE-order tests**

```python
@pytest.mark.anyio
async def test_stream_persists_one_tool_run_and_sends_ordered_sse(client, mock_ollama, tool_registry, dataset_id) -> None:
    conversation = client.post('/api/v1/conversations', json={'locale': 'id'}).json()
    message = client.post(f"/api/v1/conversations/{conversation['conversationId']}/messages", json={'content': 'Ringkas dataset ini', 'datasetId': dataset_id, 'locale': 'id'}).json()
    body = client.get(f"/api/v1/conversations/{conversation['conversationId']}/stream?messageId={message['messageId']}").text.splitlines()
    assert body[0:4] == ['event: tool', 'data: {"name":"get_dataset_summary"}', '', 'event: token']
    assert body[-3] == 'event: final'
    assert json.loads(body[-2].removeprefix('data: '))['messageId']
    assert tool_registry.calls == ['get_dataset_summary']

@pytest.mark.anyio
async def test_invalid_reply_is_repaired_once_then_fails_safely(client, mock_ollama, dataset_id) -> None:
    mock_ollama.replies = ['{"kind":"tool_call"}', '{"kind":"tool_call"}', '{"kind":"final","text":"ignored"}']
    conversation = client.post('/api/v1/conversations', json={'locale': 'id'}).json()
    message = client.post(
        f"/api/v1/conversations/{conversation['conversationId']}/messages",
        json={'content': 'Ringkas dataset ini', 'datasetId': dataset_id, 'locale': 'id'},
    ).json()
    response = client.get(
        f"/api/v1/conversations/{conversation['conversationId']}/stream?messageId={message['messageId']}"
    )
    assert 'COPILOT_SCHEMA_INVALID' in response.text
    assert mock_ollama.request_count == 2
```

- [ ] **Step 2: Run the tests to verify failure**

Run: `pytest apps/api/tests/test_conversation_routes.py -v`

Expected: FAIL because conversation routes, durable messages, and SSE serialization do not exist.

- [ ] **Step 3: Implement the one-active-turn state transition and event sequence**

```python
async def run_turn(conversation_id: UUID, user_message_id: UUID, dataset_id: UUID, locale: Literal['id', 'en']) -> AsyncIterator[ChatEvent]:
    history = await conversation_repository.summarized_messages(conversation_id)
    executions = 0
    repairs = 0
    while executions < 3:
        reply = await collect_reply(stream_chat(settings, build_payload(history, locale, settings), client))
        try:
            parsed = AssistantReply.model_validate_json(reply)
        except ValidationError as exc:
            if repairs == 1:
                yield ChatEvent(event='error', data={'code': 'COPILOT_SCHEMA_INVALID', 'message': 'Respons Copilot tidak valid. Coba lagi.'})
                return
            repairs += 1
            history.append({'role': 'user', 'content': build_repair_prompt(str(exc))})
            continue
        if parsed.kind == 'final':
            yield ChatEvent(event='token', data={'text': parsed.text})
            assistant_id = await conversation_repository.store_assistant_message(conversation_id, parsed.text, locale)
            yield ChatEvent(event='final', data={'messageId': str(assistant_id)})
            return
        executions += 1
        yield ChatEvent(event='tool', data={'name': parsed.call.name})
        arguments = dict(parsed.call.arguments)
        if 'datasetId' in arguments and arguments['datasetId'] != str(dataset_id):
            yield ChatEvent(event='error', data={'code': 'COPILOT_DATASET_SCOPE_INVALID', 'message': 'Alat mencoba mengakses dataset lain.'})
            return
        arguments['datasetId'] = str(dataset_id)
        result = await anyio.to_thread.run_sync(registry.execute, parsed.call.name, arguments, locale)
        await conversation_repository.store_tool_run(conversation_id, user_message_id, parsed.call.name, arguments, result.result.execution.duration_ms)
        history.append({'role': 'tool', 'content': result.model_dump_json(by_alias=True)})
    yield ChatEvent(event='error', data={'code': 'COPILOT_TOOL_LIMIT', 'message': 'Batas tiga pemanggilan alat tercapai. Persempit pertanyaan Anda.'})
```

Before executing any tool, merge the message’s server-validated `datasetId` into the tool arguments and reject a model-supplied different dataset ID. Serialize events only as `event: <event>\ndata: <json>\n\n`, persist the active locale on the conversation, and call `ConversationRepository.claim_turn` before the generator starts and `release_turn` in its `finally` block so concurrent message streams return `409 CONVERSATION_BUSY`. `POST /messages` returns only the persisted user `messageId`; the final SSE event carries the newly persisted assistant `messageId`.

- [ ] **Step 4: Run passing verification**

Run: `pytest apps/api/tests/test_copilot.py apps/api/tests/test_conversation_routes.py -v`

Expected: PASS for ordered token/tool/final events, exactly one repair, maximum three executions, active-turn conflict, persisted locale/model/tool metadata, redacted tool-result storage, and provenance-bearing final-answer context.

- [ ] **Step 5: Commit the narrow change**

```bash
git add apps/api/app/copilot.py apps/api/app/api_contracts.py apps/api/app/routes/conversations.py apps/api/app/routes/api_v1.py apps/api/app/repositories/conversations.py apps/api/tests/test_conversation_routes.py
git commit -m "feat(copilot): persist bounded streaming conversation turns" -m "Persist locale and tool-run audit data while sending serialized SSE events in the same order produced by the orchestration loop."
```

### Task 4: Wire the existing Copilot and export presentation skeletons

**Files:**
- Modify: `apps/web/src/api/schemas.ts`, `apps/web/src/api/client.ts`, `apps/web/src/api/jobs.ts`, `apps/web/src/components/workspace-shell.tsx`, `apps/web/src/components/copilot-panel.tsx`, `apps/web/src/components/export-menu.tsx`, `apps/web/src/i18n/locales.ts`, `apps/web/src/i18n/locale-store.ts`, `apps/web/tests/copilot-panel.test.tsx`, `apps/web/tests/export-menu.test.tsx`.

**Interfaces:**
- Consumes the exact files and presentation ports created by Web Task 6; `POST /api/v1/conversations`, `POST /api/v1/conversations/{conversationId}/messages`, `GET /api/v1/conversations/{conversationId}/stream?messageId={messageId}`, `POST /api/v1/exports`, `GET /api/v1/exports/{exportId}`, `GET /api/v1/exports/{exportId}/download`, `Locale`, and `translate`.
- Produces `startConversation(locale: Locale): Promise<ConversationResponse>`; `sendCopilotMessage(conversationId: string, input: { content: string; datasetId: string; locale: Locale }): Promise<MessageResponse>`; `streamCopilotMessage(conversationId: string, messageId: string, onEvent: (event: ChatEvent) => void): () => void`; `createExport(input: ExportRequest): Promise<ExportResponse>`; and `getExport(exportId: string): Promise<ExportResponse>`.
- `CopilotPanel` keeps its Web-plan path and props. `ExportMenu` creates a job, polls `GET /api/v1/exports/{exportId}` by the returned `exportId`, and enables download only when `status === 'completed'` and `downloadUrl` is non-null. No parallel API/component/i18n file is created.

- [ ] **Step 1: Write failing connection and locale tests**

```tsx
const copilotPort = {
  send: vi.fn().mockResolvedValue(undefined),
};

const exportPort = {
  create: vi.fn().mockResolvedValue({
    exportId: '00000000-0000-0000-0000-000000000009',
    status: 'queued',
    format: 'json',
    scope: 'dataset',
    downloadUrl: null,
    manifestUrl: null,
    error: null,
  }),
  get: vi.fn().mockResolvedValue({
    exportId: '00000000-0000-0000-0000-000000000009',
    status: 'completed',
    format: 'json',
    scope: 'dataset',
    downloadUrl: '/api/v1/exports/00000000-0000-0000-0000-000000000009/download',
    manifestUrl: '/api/v1/exports/00000000-0000-0000-0000-000000000009/manifest',
    error: null,
  }),
};

it('opens an Indonesian Copilot conversation and renders streamed tool status', async () => {
  render(<CopilotPanel locale="id" datasetId="00000000-0000-0000-0000-000000000001" port={copilotPort} />)
  await userEvent.type(screen.getByLabelText('Pesan untuk Copilot'), 'Ringkas dataset')
  await userEvent.click(screen.getByRole('button', { name: 'Kirim' }))
  expect(await screen.findByText('Mengambil ringkasan dataset')).toBeVisible()
  expect(await screen.findByText('Dataset memiliki 900 bangunan')).toBeVisible()
})

it('uses English controls after locale changes without translating source values', () => {
  render(<CopilotPanel locale="en" datasetId="00000000-0000-0000-0000-000000000001" port={copilotPort} />)
  expect(screen.getByLabelText('Message to Copilot')).toBeVisible()
})

it('polls an export by exportId before enabling its download', async () => {
  render(<ExportMenu datasetId="00000000-0000-0000-0000-000000000001" resultObjectIds={['101']} selectedObjectIds={[]} port={exportPort} />)
  await userEvent.click(screen.getByRole('button', { name: 'Buat ekspor' }))
  expect(exportPort.get).toHaveBeenCalledWith('00000000-0000-0000-0000-000000000009')
  expect(await screen.findByRole('link', { name: 'Unduh ekspor' })).toHaveAttribute(
    'href',
    '/api/v1/exports/00000000-0000-0000-0000-000000000009/download',
  )
})
```

- [ ] **Step 2: Run the tests to verify failure**

Run: `pnpm --dir apps/web vitest run tests/copilot.test.tsx`

Expected: FAIL because there is no Copilot panel or chat API adapter.

- [ ] **Step 3: Implement the typed EventSource bridge and visible status states**

```ts
export async function startConversation(locale: Locale): Promise<ConversationResponse> {
  return parseResponse(await fetch('/api/v1/conversations', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ locale }),
  }), ConversationResponseSchema);
}

export async function sendCopilotMessage(
  conversationId: string,
  input: { content: string; datasetId: string; locale: Locale },
): Promise<MessageResponse> {
  return parseResponse(await fetch(`/api/v1/conversations/${encodeURIComponent(conversationId)}/messages`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(input),
  }), MessageResponseSchema);
}

export function streamCopilotMessage(conversationId: string, messageId: string, onEvent: (event: ChatEvent) => void): () => void {
  const source = new EventSource(`/api/v1/conversations/${encodeURIComponent(conversationId)}/stream?messageId=${encodeURIComponent(messageId)}`)
  for (const name of ['token', 'tool', 'final', 'error'] as const) {
    source.addEventListener(name, (raw) => onEvent(ChatEventSchema.parse({
      event: name,
      data: JSON.parse((raw as MessageEvent<string>).data),
    })))
  }
  source.addEventListener('final', () => source.close())
  source.addEventListener('error', () => source.close())
  return () => source.close()
}

export async function createExport(input: ExportRequest): Promise<ExportResponse> {
  return parseResponse(await fetch('/api/v1/exports', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(input),
  }), ExportResponseSchema);
}

export async function getExport(exportId: string): Promise<ExportResponse> {
  return parseResponse(
    await fetch(`/api/v1/exports/${encodeURIComponent(exportId)}`),
    ExportResponseSchema,
  );
}

function abortableDelay(milliseconds: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const timeoutId = window.setTimeout(resolve, milliseconds);
    signal.addEventListener('abort', () => {
      window.clearTimeout(timeoutId);
      reject(new DOMException('Aborted', 'AbortError'));
    }, { once: true });
  });
}

export async function waitForExport(exportId: string, signal: AbortSignal): Promise<ExportResponse> {
  for (;;) {
    const job = await getExport(exportId);
    if (job.status === 'completed' || job.status === 'failed' || job.status === 'cancelled') return job;
    await abortableDelay(500, signal);
  }
}
```

Add strict Zod schemas in `apps/web/src/api/schemas.ts` for `ConversationResponse`, `MessageResponse`, each discriminated `ChatEvent`, and the full `ExportResponse` with camelCase `exportId`, nullable URLs, and validated `ApiError`. Add the functions above to the existing `api` layout in `apps/web/src/api/client.ts`; keep the job EventSource adapter in `apps/web/src/api/jobs.ts` and add only the shared validated SSE helper there. Modify the existing panel/menu/shell and typed dictionaries in place. Render native-Ollama degradation as an actionable status using the health route, keep input disabled during an active turn, render tool provenance supplied by the API, and abort export polling on unmount. Task 4’s export adapter tests mock the exact HTTP contract; the live export route gate occurs after Task 7. Do not construct SQL, call tools from the browser, or claim the model is available when health is degraded.

- [ ] **Step 4: Run passing verification**

Run: `pnpm --dir apps/web vitest run tests/copilot-panel.test.tsx tests/export-menu.test.tsx tests/i18n.test.tsx`

Expected: PASS for Indonesian default, English switch, validated SSE token/tool/final rendering, active-turn disabled input, `exportId` polling with nullable download state, and the native `ollama pull qwen2.5:3b` recovery action.

- [ ] **Step 5: Commit the narrow change**

```bash
git add apps/web/src/api/schemas.ts apps/web/src/api/client.ts apps/web/src/api/jobs.ts apps/web/src/components/workspace-shell.tsx apps/web/src/components/copilot-panel.tsx apps/web/src/components/export-menu.tsx apps/web/src/i18n/locales.ts apps/web/src/i18n/locale-store.ts apps/web/tests/copilot-panel.test.tsx apps/web/tests/export-menu.test.tsx
git commit -m "feat(web): wire bilingual Copilot and export jobs" -m "Modify the existing presentation files to validate chat SSE and poll exportId state without moving model or query authority into the browser."
```

### Task 5: Encode application JSON, CSV, and GeoJSON exports with a manifest

**Files:**
- Create: `apps/api/app/exporter.py`, `apps/api/app/repositories/exports.py`, `apps/api/tests/test_exporter.py`.
- Modify: `apps/api/app/api_contracts.py`.

**Interfaces:**
- Consumes: `QueryResultResponse`, dataset revision metadata, and `ExportRepository.list_export_records(dataset_id: UUID, object_ids: tuple[str, ...]) -> list[ExportRecord]`.
- Produces: `ExportFormat = Literal['json','csv','geojson','cityjson','citygml']`; `ExportScope = Literal['dataset','result','selection']`; `ExportRequest(dataset_id: UUID, scope: ExportScope, format: ExportFormat, object_ids: list[str], filters: dict[str, object])`; `ExportRecord(dataset_id: UUID, object_id: str, gml_id: str | None, object_class: str, lod: str | None, attributes: dict[str, object], geometry: dict[str, object] | None, provenance: list[dict[str, object]])`; `encode_json(records: list[ExportRecord]) -> bytes`; `encode_csv(records: list[ExportRecord]) -> bytes`; `encode_geojson(records: list[ExportRecord]) -> bytes`; `sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str`; `write_manifest(export_dir: Path, export_id: UUID, dataset_id: UUID, dataset_revision: int, source_revision: int, format: ExportFormat, scope: ExportScope, filters: dict[str, object], object_ids: tuple[str, ...], crs: str | None, created_at: datetime, provenance_notice: str, artifact_path: Path) -> Path`.

- [ ] **Step 1: Write failing encoder and manifest tests**

```python
def test_geojson_encoder_emits_real_features_and_not_a_manifest_standin() -> None:
    record = ExportRecord(dataset_id=UUID('00000000-0000-0000-0000-000000000002'), object_id='7', gml_id='bldg-7', object_class='Building', lod='2', attributes={'measuredHeight': 12.5}, geometry={'type': 'Polygon', 'coordinates': [[[0, 0], [1, 0], [0, 1], [0, 0]]]}, provenance=[{'type': 'source', 'method': None, 'source': ['bldg-7'], 'confidence': None}])
    payload = json.loads(encode_geojson([record]))
    assert payload['type'] == 'FeatureCollection'
    assert payload['features'][0]['properties']['objectId'] == '7'
    assert payload['features'][0]['geometry']['type'] == 'Polygon'

def test_csv_encoder_has_stable_english_machine_headers() -> None:
    assert encode_csv([]).decode().splitlines()[0] == 'datasetId,objectId,gmlId,objectClass,lod,attributes,provenance'
```

- [ ] **Step 2: Run the tests to verify failure**

Run: `pytest apps/api/tests/test_exporter.py -v`

Expected: FAIL with import errors for `ExportRecord` and the three encoders.

- [ ] **Step 3: Implement canonical record encoders and immutable manifest content**

```python
def encode_geojson(records: list[ExportRecord]) -> bytes:
    features = [{'type': 'Feature', 'id': record.object_id, 'geometry': record.geometry, 'properties': {'datasetId': str(record.dataset_id), 'objectId': record.object_id, 'gmlId': record.gml_id, 'objectClass': record.object_class, 'lod': record.lod, 'attributes': record.attributes, 'provenance': record.provenance}} for record in records]
    return json.dumps({'type': 'FeatureCollection', 'features': features}, separators=(',', ':'), sort_keys=True).encode()

def encode_csv(records: list[ExportRecord]) -> bytes:
    output = io.StringIO(newline='')
    writer = csv.DictWriter(output, fieldnames=['datasetId', 'objectId', 'gmlId', 'objectClass', 'lod', 'attributes', 'provenance'])
    writer.writeheader()
    for record in records:
        writer.writerow({'datasetId': str(record.dataset_id), 'objectId': record.object_id, 'gmlId': record.gml_id or '', 'objectClass': record.object_class, 'lod': record.lod or '', 'attributes': json.dumps(record.attributes, sort_keys=True), 'provenance': json.dumps(record.provenance, sort_keys=True)})
    return output.getvalue().encode()
```

`write_manifest` writes `manifest.json` below `export_dir` with `exportId`, `datasetId`, `datasetRevision`, `sourceRevision`, `format`, `scope`, `filters`, `objectIds`, `crs`, `createdAt`, `provenanceNotice`, `artifactSha256`, and `artifactFilename`. `sha256_file` opens the artifact in binary mode and feeds `hashlib.sha256()` 1 MiB chunks; it never calls `Path.read_bytes()` on a potentially large export. Use an injected clock in tests; `createdAt` is the actual UTC creation timestamp in production.

- [ ] **Step 4: Run passing verification**

Run: `pytest apps/api/tests/test_exporter.py -v`

Expected: PASS for non-empty JSON/CSV/GeoJSON payloads, source and logical identities, empty result sets, deterministic header/key ordering, geometry omission handling, manifest checksum, CRS/revisions/filter/scope/object IDs, and provenance notice.

- [ ] **Step 5: Commit the narrow change**

```bash
git add apps/api/app/api_contracts.py apps/api/app/exporter.py apps/api/app/repositories/exports.py apps/api/tests/test_exporter.py
git commit -m "feat(export): encode application formats with reproducible manifests" -m "Produce actual JSON, CSV, and GeoJSON records from canonical identity-bearing export rows before publishing their checksummed manifests."
```

### Task 6: Run official CityJSON/CityGML exports in the serial worker

**Files:**
- Create: `apps/worker/worker/export_jobs.py`, `apps/worker/worker/export_repository.py`, `apps/worker/tests/test_export_jobs.py`.
- Modify: `apps/worker/worker/main.py`.

**Interfaces:**
- Consumes: export job rows in `app.job`, `STORAGE_ROOT`, the dataset’s server-owned generated citydb configuration, and a worker-local `ExportJobRepository` protocol.
- Produces: `ExportJobRecord(job_id: UUID, dataset_id: UUID, format: Literal['cityjson','citygml'], scope: Literal['dataset','result','selection'], public_object_ids: tuple[str, ...], export_dir: Path, config_path: Path)`; `async def ExportJobRepository.claim(job_id: UUID) -> ExportJobRecord`; `async def ExportJobRepository.resolve_source_gml_ids(dataset_id: UUID, public_object_ids: tuple[str, ...]) -> tuple[str, ...]`; `async def ExportJobRepository.store_artifact_digest(filename: str, digest: str) -> None`; `async def ExportJobRepository.update_terminal(job_id: UUID, status: Literal['completed','failed','cancelled'], error_code: str | None) -> None`; `CityDbExportCommand(argv: tuple[str, ...], output_path: Path)`; `build_cql2_object_id_filter(gml_ids: tuple[str, ...]) -> str`; `build_citydb_export_command(format: Literal['cityjson','citygml'], config_path: Path, output_path: Path, cql2_filter: str | None) -> CityDbExportCommand`; `async def run_export_job(job_id: UUID, repository: ExportJobRepository) -> None`; job phases `exporting`, `writing_manifest`, `completed`, `failed`, `cancelled`.

- [ ] **Step 1: Write failing command, cancellation, and publication tests**

```python
def test_cityjson_subset_export_uses_server_mapped_cql2_filter(tmp_path: Path) -> None:
    cql2_filter = build_cql2_object_id_filter(('bldg-7', "bldg-o'hare"))
    command = build_citydb_export_command('cityjson', tmp_path / 'citydb.yml', tmp_path / 'result.city.json', cql2_filter)
    assert command.argv == ('citydb', '--config-file', str(tmp_path / 'citydb.yml'), 'export', 'cityjson', '--output', str(tmp_path / 'result.city.json'), '--filter', "core:objectId IN ('bldg-7', 'bldg-o''hare')")

def test_cql2_filter_rejects_control_characters() -> None:
    with pytest.raises(ValueError, match='control character'):
        build_cql2_object_id_filter(('safe\nunsafe',))

@pytest.mark.anyio
async def test_cancelled_export_never_publishes_downloadable_artifact(worker, export_job) -> None:
    await worker.request_cancel(export_job.id)
    await run_export_job(export_job.id)
    assert await worker.export_artifact(export_job.id) is None
    assert (await worker.job(export_job.id)).status == 'cancelled'
```

- [ ] **Step 2: Run the tests to verify failure**

Run: `pytest apps/worker/tests/test_export_jobs.py -v`

Expected: FAIL with missing `export_jobs` module.

- [ ] **Step 3: Implement fixed command construction and atomic publication**

```python
def build_cql2_object_id_filter(gml_ids: tuple[str, ...]) -> str:
    def quote(value: str) -> str:
        if not value or any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError('CQL2 object ID contains a control character')
        return "'" + value.replace("'", "''") + "'"
    return 'core:objectId IN (' + ', '.join(quote(gml_id) for gml_id in gml_ids) + ')'

def build_citydb_export_command(format: Literal['cityjson', 'citygml'], config_path: Path, output_path: Path, cql2_filter: str | None) -> CityDbExportCommand:
    argv = ['citydb', '--config-file', str(config_path), 'export', format, '--output', str(output_path)]
    if cql2_filter is not None:
        argv.extend(['--filter', cql2_filter])
    return CityDbExportCommand(argv=tuple(argv), output_path=output_path)

def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as artifact:
        for chunk in iter(lambda: artifact.read(chunk_size), b''):
            digest.update(chunk)
    return digest.hexdigest()

async def publish_artifact(staging_path: Path, final_path: Path, repository: ExportJobRepository) -> None:
    digest = sha256_file(staging_path)
    await repository.store_artifact_digest(final_path.name, digest)
    staging_path.replace(final_path)
```

Before command construction, `ExportJobRepository.resolve_source_gml_ids` maps submitted public string `objectIds` to trusted source `gml:id` values within the dataset; no public object ID can enter the command. Decimal source-object IDs map to one source `gml:id`; a public `logical:*` ID maps to the ordered `gml:id` values of all of its source components. Reject an unknown, cross-dataset, or source-less public ID rather than silently dropping it. For a non-dataset scope, require at least one mapped source ID and build the escaped CQL2 filter above. For full-dataset scope pass `None` and omit `--filter`. Validate installed `citydb-tool` capabilities using its version/help output recorded in the job diagnostic, including the verified global `--config-file` option and export `--output`/`--filter` options; reject any capability advertising a SQL-filter option from this code path. The fixed command shape is `citydb --config-file <generated-config> export <cityjson|citygml> --output <generated-path> [--filter <escaped-CQL2>]`. Run without a shell, use only a generated server-side config/output path, check cancellation before and after the subprocess, hash the artifact through 1 MiB reads, and generate the manifest only after a successful non-empty artifact. A CityJSON/CityGML job reports `EXPORT_FORMAT_UNAVAILABLE` when that installed tool lacks the requested official export command; it does not create an empty file or a completed manifest.

- [ ] **Step 4: Run passing verification**

Run: `pytest apps/worker/tests/test_export_jobs.py -v`

Expected: PASS for CityJSON and CityGML fixed argv, exact `--config-file`/`--output` flags, server-side public-ID-to-`gml:id` mapping, CQL2 apostrophe escaping/control-character rejection, no shell tokens or SQL-filter path, subprocess failure, unavailable capability, cancellation before/after subprocess, chunked hashing, atomic publication, and manifest-only-after-artifact behavior.

- [ ] **Step 5: Commit the narrow change**

```bash
git add apps/worker/worker/export_jobs.py apps/worker/worker/export_repository.py apps/worker/worker/main.py apps/worker/tests/test_export_jobs.py
git commit -m "feat(export): run standards exports through serial citydb jobs" -m "Use fixed citydb-tool CityJSON and CityGML commands, capability checks, and atomic artifact publication instead of treating a manifest as an export."
```

### Task 7: Expose export creation, status, manifest, download, and cancellation routes

**Files:**
- Create: `apps/api/app/routes/exports.py`, `apps/api/tests/test_export_routes.py`.
- Modify: `apps/api/app/api_contracts.py`, `apps/api/app/routes/api_v1.py`, `apps/api/app/repositories/exports.py`, `apps/api/app/exporter.py`.

**Interfaces:**
- Consumes: `ExportRequest`, canonical encoders, serial worker queue, and completed job/artifact records.
- Produces: `POST /api/v1/exports -> 202 ExportJobResponse`; `GET /api/v1/exports/{exportId} -> ExportJobResponse`; `GET /api/v1/exports/{exportId}/manifest -> ExportManifest`; `GET /api/v1/exports/{exportId}/download -> FileResponse`; `POST /api/v1/exports/{exportId}/cancel -> ExportJobResponse`; `ExportJobResponse(export_id: UUID, status: Literal['queued','running','completed','failed','cancelled'], format: ExportFormat, scope: ExportScope, download_url: str | None, manifest_url: str | None, error: ApiError | None)` serialized with `exportId`, `downloadUrl`, and `manifestUrl`.

- [ ] **Step 1: Write failing route and traversal tests**

```python
def test_completed_json_export_has_manifest_and_download(client, completed_export) -> None:
    status = client.get(f'/api/v1/exports/{completed_export.export_id}').json()
    assert status['status'] == 'completed'
    assert client.get(status['manifestUrl']).json()['artifactSha256']
    assert client.get(status['downloadUrl']).headers['content-type'].startswith('application/json')

def test_download_rejects_unpublished_or_path_like_identifier(client) -> None:
    assert client.get('/api/v1/exports/../../etc/passwd/download').status_code == 404
    assert client.get('/api/v1/exports/00000000-0000-0000-0000-000000000099/download').status_code == 409
```

- [ ] **Step 2: Run the tests to verify failure**

Run: `pytest apps/api/tests/test_export_routes.py -v`

Expected: FAIL because the export router has not been registered.

- [ ] **Step 3: Implement scoped routes and honest job state**

```python
@router.post('/exports', response_model=ExportJobResponse, status_code=status.HTTP_202_ACCEPTED)
async def create_export(request: ExportRequest) -> ExportJobResponse:
    await export_repository.require_dataset(request.dataset_id)
    job = await export_repository.create_export_job(request)
    await queue.enqueue(job.id)
    return ExportJobResponse.from_job(job)

@router.post('/exports/{exportId}/cancel', response_model=ExportJobResponse)
async def cancel_export(export_id: UUID = Path(alias='exportId')) -> ExportJobResponse:
    job = await export_repository.request_job_cancel(export_id)
    return ExportJobResponse.from_job(job)
```

Use UUID path validation, authorize the dataset before queueing or revealing an artifact, resolve artifacts by job record rather than a request path, return `409 EXPORT_NOT_READY` before completion, and map `EXPORT_FORMAT_UNAVAILABLE`, subprocess failure, and cancellation to the existing localized `ApiError` envelope.

- [ ] **Step 4: Run passing verification**

Run: `pytest apps/api/tests/test_exporter.py apps/api/tests/test_export_routes.py apps/worker/tests/test_export_jobs.py -v`

Expected: PASS for each scope, all five requested formats, completed-file download, manifest retrieval, cancellation, absent/unpublished files, ID/path safety, and no claim that CityJSON/CityGML completed when their worker capability test failed.

- [ ] **Step 5: Commit the narrow change**

```bash
git add apps/api/app/api_contracts.py apps/api/app/routes/api_v1.py apps/api/app/routes/exports.py apps/api/app/repositories/exports.py apps/api/app/exporter.py apps/api/tests/test_export_routes.py
git commit -m "feat(api): publish cancellable export jobs and downloads" -m "Expose job-backed export state, checksummed manifests, safe downloads, and cooperative cancellation through dataset-scoped API routes."
```

## Plan self-review

- Spec coverage: design §§9–10 and acceptance criteria 6, 7, and 9 map to Tasks 1–7. The UI connection is Task 4; actual application encoders are Task 5; official standards-format worker jobs are Task 6; routes and cancellation are Task 7.
- Type consistency: API uses `dataset_id` in Python and the existing Pydantic camel-case response aliases at the public boundary; `ExportRecord` carries the same identity/provenance fields required by objects, tools, tiles, and manifests.
- No format is called exported until the encoder or worker produces an artifact, writes its checksum-bearing manifest, and the download route returns it.

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-07-29-owlcity-ollama-copilot-exports.md`. Two execution options:

1. Subagent-Driven (recommended) - Dispatch a fresh subagent per task, review between tasks, and retain the worker/API/Web ownership boundaries.
2. Inline Execution - Execute tasks in this session with task-by-task checkpoints.

Which approach?
