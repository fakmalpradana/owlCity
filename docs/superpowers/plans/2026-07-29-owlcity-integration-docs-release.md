# OwlCity Integration, Documentation, and Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prove the approved MVP through public contracts and real sample-data workflows, then publish sufficient local operating and release evidence to make an honest ship decision.

**Architecture:** Tests use only the public REST/SSE/tile/export contracts after a controlled fixture import; their IDs are discovered at runtime from API responses rather than fabricated. Browser tests exercise the user path. Documentation describes the authority split, host-native Ollama, safe data handling, backup/recovery, and each known limitation. The final release gate records command output and observed facts rather than a claim inferred from unit tests.

**Tech Stack:** pytest, httpx/FastAPI TestClient, PostgreSQL/PostGIS/3DCityDB, Redis worker, Docker Compose, Playwright, Vitest, Make, Markdown.

## Global Constraints

- The immutable inputs are `data/citygml/lod2_AS_18_A.gml` and `data/citygml/lod3_DTETI1.gml`; tests may read but never write, reformat, move, or commit them.
- Test only documented public casing: JSON route payloads/responses use camelCase; Python Pydantic fields use snake_case. Every boundary test must assert this rather than relying on internal model dumps.
- No test may use an invented feature fixture route or assume a database city-object primary key. Discover dataset and object IDs from the completed import, list/object APIs, tile metadata, and export manifest at runtime.
- The browser must never query 3DCityDB directly. The semantic authority remains 3DCityDB; application mappings and rebuildable tiles are tested as parts of the documented identity chain.
- A degraded native Ollama health state permits imports, browsing, and non-Copilot tests to continue, but it blocks a shipped MVP because approved acceptance criterion 7 requires Qwen through native Ollama to execute validated Bahasa Indonesia tool calls. Mocked Copilot tests are mandatory; native smoke is mandatory for a `SHIP` outcome.
- A release cannot claim CityJSON/CityGML success from a manifest alone. Each standards format requires a non-empty worker artifact and parse/preview round trip on the installed `citydb-tool` capability.

---

## File map

- Create: `apps/api/tests/conftest.py`, `apps/api/tests/test_public_contracts.py`, `apps/api/tests/test_upload_security.py`, `apps/api/tests/test_job_recovery.py`, `apps/api/tests/test_identity_roundtrip.py`, `apps/api/tests/test_export_roundtrips.py`, `apps/api/tests/test_native_ollama_smoke.py`, `apps/api/tests/test_docs.py`, `README.md`, `docs/architecture.md`, `docs/api.md`, `docs/data-provenance.md`, `docs/operations.md`, `docs/release-evidence.md`.
- Modify: `apps/api/tests/test_copilot.py`, `apps/api/tests/test_exporter.py`, `apps/web/playwright.config.ts`, `apps/web/tests/import-flow.spec.ts`, `apps/web/tests/selection-sync.spec.ts`, `apps/web/tests/copilot-export.spec.ts`, `apps/web/src/components/workspace-shell.tsx`, `apps/web/src/components/copilot-panel.tsx`, `apps/web/src/components/export-menu.tsx`, `docs/superpowers/specs/2026-07-29-owlcity-mvp-design.md` only if an evidence-discovered public-contract correction requires a separately approved ADR.

### Task 1: Freeze real public contracts at the HTTP boundary

**Files:**
- Create: `apps/api/tests/conftest.py`, `apps/api/tests/test_public_contracts.py`.

**Interfaces:**
- Consumes: `GET /api/v1/datasets`, `GET /api/v1/datasets/{datasetId}/objects`, `POST /api/v1/tools/search_buildings`, `POST /api/v1/exports`, and the common `ApiError` envelope.
- Produces `public_client` that calls FastAPI through HTTP, `searchable_dataset` whose `datasetId` and source/logical object IDs come from repository inserts, and `assert_camel_case_payload(payload: object) -> None`. Dataset, object, query, and export IDs are captured from route responses or repository-created test records; there are no checked-in invented IDs.

- [ ] **Step 1: Write failing casing and fixture-conformance tests**

```python
def test_query_result_route_uses_public_camel_case(public_client, searchable_dataset) -> None:
    payload = public_client.post('/api/v1/tools/search_buildings', json={
        'datasetId': searchable_dataset['datasetId'],
        'page': 1,
        'pageSize': 50,
    }).json()['result']
    assert payload['datasetId'] == searchable_dataset['datasetId']
    assert isinstance(payload['objectIds'], list)
    assert 'dataset_id' not in payload and 'object_ids' not in payload

def test_error_response_has_only_public_error_keys(public_client) -> None:
    response = public_client.get('/api/v1/datasets/not-a-uuid')
    assert response.status_code == 422
    body = response.json()
    assert set(body) == {'code', 'message', 'details', 'correlationId', 'nextAction'}

def test_export_creation_uses_export_id_camel_case(public_client, searchable_dataset) -> None:
    payload = public_client.post('/api/v1/exports', json={
        'datasetId': searchable_dataset['datasetId'],
        'scope': 'dataset',
        'format': 'json',
        'objectIds': [],
        'filters': {},
    }).json()
    assert UUID(payload['exportId'])
    assert 'id' not in payload and 'export_id' not in payload
```

- [ ] **Step 2: Run the tests to verify failure**

Run: `pytest apps/api/tests/test_public_contracts.py -v`

Expected: FAIL because the public-boundary assertions and runtime test records do not exist.

- [ ] **Step 3: Add runtime records and recursive casing checks**

```python
def assert_camel_case_payload(payload: object) -> None:
    if isinstance(payload, dict):
        for key, value in payload.items():
            assert not re.search(r'_[a-z]', key), key
            assert_camel_case_payload(value)
    elif isinstance(payload, list):
        for value in payload:
            assert_camel_case_payload(value)
```

Create dataset/object/query/export test records through repository fixtures that return their generated public IDs, then call every listed route through `public_client`. Validate route bodies with the public Pydantic models and recursively reject snake-case JSON keys. Assert the object list is an `items` envelope, every `objectId` is a string, a logical DTETI ID matches `logical:*`, details contain `displayName`, `componentIds`, and a provenance list, and export creation returns `exportId`. Do not construct a fixed city-object ID, test-only route, or private snake-case boundary payload.

- [ ] **Step 4: Run passing verification**

Run: `pytest apps/api/tests/test_public_contracts.py -v`

Expected: PASS for fixture schema conformance, HTTP response casing, route parameter validation, and common error-envelope casing.

- [ ] **Step 5: Commit the narrow change**

```bash
git add apps/api/tests/conftest.py apps/api/tests/test_public_contracts.py
git commit -m "test(contract): freeze OwlCity public JSON casing" -m "Use checked-in camel-case HTTP fixtures so web and integration callers cannot silently depend on Pydantic internal snake-case fields."
```

### Task 2: Prove upload, archive, XML, and job-recovery security paths

**Files:**
- Create: `apps/api/tests/test_upload_security.py`, `apps/api/tests/test_job_recovery.py`.
- Modify: `apps/api/tests/conftest.py`.

**Interfaces:**
- Consumes: `POST /api/v1/uploads`, inspection/validation/import job routes, `GET /api/v1/jobs/{jobId}`, `POST /api/v1/jobs/{jobId}/retry`, and `POST /api/v1/jobs/{jobId}/cancel`.
- Produces: `uploaded_fixture(path: Path) -> dict[str, object]`; `submit_bytes_for_phase(client, filename: str, content: bytes, phase: Literal['inspection','validation']) -> dict[str, object]`; `wait_for_job(client, job_id: str, terminal: set[str]) -> dict[str, object]`; `RecoveryHarness.interrupt_during(phase: str) -> dict[str, object]`, `.retry(job_id: str) -> dict[str, object]`, `.dataset() -> dict[str, object]`, `.mapping_count() -> int`, and `.distinct_mapping_count() -> int`; test-owned ZIP/XML byte builders.

- [ ] **Step 1: Write failing unsafe-input and retry tests**

```python
def test_zip_traversal_is_rejected_before_write(public_client) -> None:
    body = make_zip({'../../outside.gml': b'<CityModel/>'})
    job = submit_bytes_for_phase(public_client, 'attack.zip', body, 'inspection')
    assert job['status'] == 'failed'
    assert job['error']['code'] == 'ARCHIVE_PATH_UNSAFE'

def test_external_entity_xml_is_rejected(public_client) -> None:
    xml = b'<!DOCTYPE x [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><CityModel>&xxe;</CityModel>'
    job = submit_bytes_for_phase(public_client, 'attack.gml', xml, 'validation')
    assert job['status'] == 'failed'
    assert job['error']['code'] == 'XML_ENTITY_FORBIDDEN'

def test_interrupted_import_retry_does_not_duplicate_mapping(imported_lod2) -> None:
    failed = imported_lod2.interrupt_during('indexing')
    retried = imported_lod2.retry(failed['jobId'])
    assert retried['status'] == 'completed'
    assert imported_lod2.dataset()['status'] == 'ready'
    assert imported_lod2.mapping_count() == imported_lod2.distinct_mapping_count()
```

- [ ] **Step 2: Run the tests to verify failure**

Run: `pytest apps/api/tests/test_upload_security.py apps/api/tests/test_job_recovery.py -v`

Expected: FAIL until the public upload/job paths, safe error codes, and durable retry recovery are wired.

- [ ] **Step 3: Implement fixture builders and durable assertions through public job state**

```python
def make_zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()

def wait_for_job(client: TestClient, job_id: str, terminal: set[str]) -> dict[str, object]:
    for _ in range(120):
        job = client.get(f'/api/v1/jobs/{job_id}').json()
        if job['status'] in terminal:
            return job
        time.sleep(0.25)
    raise AssertionError(f'job {job_id} did not reach {terminal}')

@dataclass
class RecoveryHarness:
    client: TestClient
    dataset_id: str
    repository: IntegrationRepository

    def interrupt_during(self, phase: str) -> dict[str, object]:
        return self.repository.force_single_interruption(self.dataset_id, phase)

    def retry(self, job_id: str) -> dict[str, object]:
        response = self.client.post(f'/api/v1/jobs/{job_id}/retry')
        response.raise_for_status()
        return wait_for_job(self.client, response.json()['jobId'], {'completed', 'failed'})

    def mapping_count(self) -> int:
        return self.repository.mapping_count(self.dataset_id)

    def distinct_mapping_count(self) -> int:
        return self.repository.distinct_mapping_count(self.dataset_id)

    def dataset(self) -> dict[str, object]:
        response = self.client.get(f'/api/v1/datasets/{self.dataset_id}')
        response.raise_for_status()
        return response.json()
```

`submit_bytes_for_phase` posts multipart `file` to `/api/v1/uploads`, creates the dataset through `POST /api/v1/datasets`, requests `/inspection` or `/validation`, and waits on the returned `jobId`. Extension/content-type disagreement may fail at upload; archive/XML content hazards fail through the durable job because safe extraction and incremental parsing are worker responsibilities. Exercise absolute ZIP entry, symlink ZIP entry, entry-count ceiling, uncompressed-size ceiling, compression-ratio ceiling, malformed XML, duplicate `gml:id`, unsupported ADE, cancellation at a cooperative boundary, and interrupted import recovery. Assert the job’s failure phase and structured safe error; where an HTTP `ApiError` is returned, assert localized `message`, `correlationId`, and `nextAction`. Assert recovery uses the same dataset revision and produces no duplicate `(dataset_id, cityobject_id)` mapping.

- [ ] **Step 4: Run passing verification**

Run: `pytest apps/api/tests/test_upload_security.py apps/api/tests/test_job_recovery.py -v`

Expected: PASS; all unsafe content is rejected before unsafe extraction/parsing, and retry preserves one durable semantic mapping per source object.

- [ ] **Step 5: Commit the narrow change**

```bash
git add apps/api/tests/conftest.py apps/api/tests/test_upload_security.py apps/api/tests/test_job_recovery.py
git commit -m "test(import): cover hostile input and durable recovery" -m "Exercise public upload/job error contracts for archive/XML hazards, cancellation, and retry without duplicating source-to-cityobject mappings."
```

### Task 3: Import both real samples and prove runtime identity mapping

**Files:**
- Create: `apps/api/tests/test_identity_roundtrip.py`.
- Modify: `apps/api/tests/conftest.py`.

**Interfaces:**
- Consumes: the two immutable sample paths; `GET /api/v1/datasets/{datasetId}/objects`; `GET /api/v1/datasets/{datasetId}/objects/{objectId}`; `GET /api/v1/datasets/{datasetId}/tiles/tileset.json`; and `POST /api/v1/exports`.
- Produces: `imported_lod2` and `imported_dteti` session fixtures; `discover_first_visual_identity(client, dataset_id: str) -> dict[str, object]`; `wait_for_export(client, export_id: str) -> dict[str, object]`.

- [ ] **Step 1: Write failing dynamic identity-chain tests**

```python
def test_lod2_runtime_identity_roundtrips_without_assumed_primary_key(imported_lod2, public_client) -> None:
    dataset = imported_lod2['dataset']
    identity = discover_first_visual_identity(public_client, dataset['datasetId'])
    detail = public_client.get(f"/api/v1/datasets/{dataset['datasetId']}/objects/{identity['cityobjectId']}").json()
    created = public_client.post('/api/v1/exports', json={'datasetId': dataset['datasetId'], 'scope': 'selection', 'format': 'json', 'objectIds': [identity['cityobjectId']], 'filters': {}}).json()
    exported = wait_for_export(public_client, created['exportId'])
    manifest = public_client.get(exported['manifestUrl']).json()
    assert identity['gmlId'] == detail['gmlId']
    assert manifest['objectIds'] == [identity['cityobjectId']]

def test_dteti_is_one_logical_building_with_runtime_component_ids(imported_dteti, public_client) -> None:
    dataset = imported_dteti['dataset']
    items = public_client.get(f"/api/v1/datasets/{dataset['datasetId']}/objects?page=1&pageSize=50").json()['items']
    dteti = next(item for item in items if item['objectId'].startswith('logical:'))
    detail = public_client.get(f"/api/v1/datasets/{dataset['datasetId']}/objects/{dteti['objectId']}").json()
    assert detail['displayName'] == 'DTETI'
    assert any(item['method'] == 'dteti_generic_cityobject_group_v1' for item in detail['provenance'])
    assert detail['componentIds']
```

- [ ] **Step 2: Run the tests to verify failure**

Run: `pytest apps/api/tests/test_identity_roundtrip.py -v`

Expected: FAIL until public imports, mapping, tileset metadata, object details, and job-backed JSON export have been integrated.

- [ ] **Step 3: Add the real-fixture import harness and metadata traversal**

```python
def discover_first_visual_identity(client: TestClient, dataset_id: str) -> dict[str, object]:
    tileset = client.get(f'/api/v1/datasets/{dataset_id}/tiles/tileset.json').json()
    feature = next(item for item in walk_tileset_features(tileset) if item.get('cityobjectId') or item.get('logicalId'))
    assert feature['datasetId'] == dataset_id
    assert feature['gmlId']
    return feature

def walk_tileset_features(tileset: dict[str, object]) -> Iterator[dict[str, object]]:
    stack = [tileset['root']]
    while stack:
        tile = stack.pop()
        content = tile.get('content', {})
        extras = content.get('metadata', {}).get('extras')
        if isinstance(extras, dict):
            yield extras
        stack.extend(tile.get('children', []))

def wait_for_export(client: TestClient, export_id: str) -> dict[str, object]:
    for _ in range(240):
        response = client.get(f'/api/v1/exports/{export_id}')
        response.raise_for_status()
        export = response.json()
        if export['status'] in {'completed', 'failed', 'cancelled'}:
            return export
        time.sleep(0.25)
    raise AssertionError(f'export {export_id} did not reach a terminal state')
```

The LoD2 fixture uploads `data/citygml/lod2_AS_18_A.gml` through the public browser-equivalent route, waits for `ready`, then asserts dataset `sourceCrs == 'EPSG:32748'`, dataset `buildingCount == 900`, and the object-list `items` envelope before obtaining actual object IDs. The DTETI fixture independently uploads `data/citygml/lod3_DTETI1.gml`, waits for `ready` or documented `partially_ready`, asserts `sourceCrs == 'EPSG:32749'`, and discovers exactly one object whose public string `objectId` matches `logical:*`. Its detail must have `displayName == 'DTETI'`, non-empty `componentIds`, and a provenance list containing method `dteti_generic_cityobject_group_v1`. Never hard-code an ID, a synthetic route, or cross-dataset proximity.

- [ ] **Step 4: Run passing verification**

Run: `pytest apps/api/tests/test_identity_roundtrip.py -v`

Expected: PASS for LoD2 900/EPSG:32748, DTETI one derived logical building/EPSG:32749, source `gmlId` through feature/object/export, preserved DTETI component IDs, and API-driven runtime IDs.

- [ ] **Step 5: Commit the narrow change**

```bash
git add apps/api/tests/conftest.py apps/api/tests/test_identity_roundtrip.py
git commit -m "test(identity): prove both sample datasets through runtime IDs" -m "Discover actual imported mappings from public responses rather than inventing cityobject IDs or test-only feature routes."
```

### Task 4: Test every export format with an artifact-level round trip

**Files:**
- Create: `apps/api/tests/test_export_roundtrips.py`.
- Modify: `apps/api/tests/conftest.py`, `apps/api/tests/test_exporter.py`.

**Interfaces:**
- Consumes: `POST /api/v1/exports`, status/manifest/download routes, `citydb-tool`, and a completed LoD2 dataset fixture.
- Produces: `request_export(client, dataset_id: str, scope: Literal['dataset','result','selection'], format: Literal['json','csv','geojson','cityjson','citygml'], object_ids: list[str]) -> dict[str, object]`; `assert_export_roundtrip(format: str, payload: bytes, manifest: dict[str, object], tmp_path: Path) -> None`; `run_citydb_preview(format: Literal['cityjson','citygml'], payload: bytes, tmp_path: Path) -> int`.

- [ ] **Step 1: Write failing artifact validators**

```python
@pytest.mark.parametrize('format', ['json', 'csv', 'geojson', 'cityjson', 'citygml'])
def test_selected_export_is_a_real_artifact_for_each_format(imported_lod2, public_client, format: str, tmp_path: Path) -> None:
    identity = discover_first_visual_identity(public_client, imported_lod2['dataset']['datasetId'])
    export = request_export(public_client, imported_lod2['dataset']['datasetId'], 'selection', format, [identity['cityobjectId']])
    payload = public_client.get(export['downloadUrl']).content
    manifest = public_client.get(export['manifestUrl']).json()
    assert_export_roundtrip(format, payload, manifest, tmp_path)
    assert manifest['objectIds'] == [identity['cityobjectId']]
```

- [ ] **Step 2: Run the tests to verify failure**

Run: `pytest apps/api/tests/test_export_roundtrips.py -v`

Expected: FAIL until each format creates a non-empty downloadable artifact.

- [ ] **Step 3: Implement format-specific, non-manifest round-trip checks**

```python
def assert_export_roundtrip(format: str, payload: bytes, manifest: dict[str, object], tmp_path: Path) -> None:
    assert payload
    assert hashlib.sha256(payload).hexdigest() == manifest['artifactSha256']
    if format == 'json':
        assert json.loads(payload)['records']
    elif format == 'csv':
        assert list(csv.DictReader(io.StringIO(payload.decode())))[0]['objectId']
    elif format == 'geojson':
        assert json.loads(payload)['type'] == 'FeatureCollection'
    elif format == 'cityjson':
        assert run_citydb_preview('cityjson', payload, tmp_path) == 0
    elif format == 'citygml':
        assert run_citydb_preview('citygml', payload, tmp_path) == 0
    else:
        raise AssertionError(format)

def request_export(
    client: TestClient,
    dataset_id: str,
    scope: Literal['dataset', 'result', 'selection'],
    format: Literal['json', 'csv', 'geojson', 'cityjson', 'citygml'],
    object_ids: list[str],
) -> dict[str, object]:
    response = client.post('/api/v1/exports', json={
        'datasetId': dataset_id,
        'scope': scope,
        'format': format,
        'objectIds': object_ids,
        'filters': {},
    })
    response.raise_for_status()
    export = wait_for_export(client, response.json()['exportId'])
    assert export['status'] == 'completed', export
    return export

def run_citydb_preview(format: Literal['cityjson', 'citygml'], payload: bytes, tmp_path: Path) -> int:
    suffix = '.city.json' if format == 'cityjson' else '.gml'
    artifact = tmp_path / f'roundtrip{suffix}'
    artifact.write_bytes(payload)
    config = Path(os.environ['CITYDB_CONFIG']).resolve()
    completed = subprocess.run(
        ('citydb', '--config-file', str(config), 'import', format, str(artifact), '--preview'),
        shell=False,
        check=False,
        capture_output=True,
        text=True,
    )
    return completed.returncode
```

Pass `tmp_path` from the parametrized test to the helper. Run dataset, current-result, and selection scopes: obtain current-result IDs from `POST /api/v1/tools/search_buildings` response `result.objectIds`, use API-discovered selected IDs for selection, and use no object IDs for full dataset. For CityJSON/CityGML, invoke the installed official `citydb --config-file ... import <format> <artifact> --preview` capability on the downloaded artifact; skip only when the explicit capability check reports unavailable, recording the reason as a release blocker instead of passing from a manifest.

- [ ] **Step 4: Run passing verification**

Run: `pytest apps/api/tests/test_export_roundtrips.py -v`

Expected: PASS for JSON, CSV, GeoJSON, CityJSON, and CityGML only when each format has a valid non-empty artifact, matching checksum/manifest, preserved selected identity, and successful format-specific parse or preview.

- [ ] **Step 5: Commit the narrow change**

```bash
git add apps/api/tests/conftest.py apps/api/tests/test_exporter.py apps/api/tests/test_export_roundtrips.py
git commit -m "test(export): round-trip all published export artifacts" -m "Verify dataset, result, and selection scopes against downloaded bytes; standards formats require the installed citydb-tool validation path."
```

### Task 5: Exercise viewer/table/URL, import-to-export, and mocked Copilot browser paths

**Files:**
- Modify: `apps/web/playwright.config.ts`, `apps/web/tests/import-flow.spec.ts`, `apps/web/tests/selection-sync.spec.ts`, `apps/web/tests/copilot-export.spec.ts`, `apps/web/src/components/workspace-shell.tsx`, `apps/web/src/components/copilot-panel.tsx`, `apps/web/src/components/export-menu.tsx`.

**Interfaces:**
- Consumes: visible import workflow, runtime table rows, feature metadata, query highlighting, `objectId` URL parameter, export controls, and the Copilot SSE endpoint.
- Produces: Playwright helper `async function importSample(page: Page, sourcePath: string): Promise<void>` in `apps/web/tests/import-flow.spec.ts`, imported by the other two final test files, and route mocks returning validated public camel-case payloads.

- [ ] **Step 1: Write failing browser tests using dynamic UI IDs**

```ts
export async function importSample(page: Page, sourcePath: string): Promise<void> {
  await page.goto('/')
  await page.getByRole('button', { name: 'Ganti bahasa' }).click()
  await page.getByRole('menuitemradio', { name: 'English' }).click()
  await page.getByLabel('Upload CityGML').setInputFiles(path.resolve(sourcePath))
  await page.getByRole('button', { name: 'Inspect dataset' }).click()
  await expect(page.getByText('Inspection complete')).toBeVisible()
  await page.getByRole('button', { name: 'Validate dataset' }).click()
  await expect(page.getByText('Validation passed')).toBeVisible()
  await page.getByRole('button', { name: 'Import dataset' }).click()
  await expect(page.getByText('Ready')).toBeVisible({ timeout: 180_000 })
}

test('viewer pick, table row, inspector, and URL share the runtime selection', async ({ page }) => {
  await importSample(page, 'data/citygml/lod2_AS_18_A.gml')
  await page.locator('canvas[aria-label="3D viewer"]').click({ position: { x: 320, y: 240 } })
  await expect.poll(() => new URL(page.url()).searchParams.get('objectId')).not.toBeNull()
  const runtimeObjectId = new URL(page.url()).searchParams.get('objectId')
  const row = page.locator(`[data-object-id="${runtimeObjectId}"]`)
  await expect(row).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByTestId('inspector-object-id')).toHaveText(runtimeObjectId ?? '')
  await row.click()
  await expect(page).toHaveURL(new RegExp(`objectId=${encodeURIComponent(runtimeObjectId ?? '')}`))
})

test('current search result highlights then exports its actual runtime IDs', async ({ page }) => {
  await importSample(page, 'data/citygml/lod2_AS_18_A.gml')
  await page.getByLabel('Cari bangunan').fill('bldg')
  await page.getByRole('button', { name: 'Cari' }).click()
  const ids = await page.locator('[data-result-object-id]').evaluateAll(nodes => nodes.map(node => node.getAttribute('data-result-object-id')))
  await page.getByRole('button', { name: 'Ekspor hasil' }).click()
  await expect(page.getByTestId('export-object-ids')).toHaveText(ids.filter(Boolean).join(','))
})
```

- [ ] **Step 2: Run the tests to verify failure**

Run: `pnpm --dir apps/web playwright test tests/import-flow.spec.ts tests/selection-sync.spec.ts tests/copilot-export.spec.ts`

Expected: FAIL because runtime selection attributes, import harness, and mockable Copilot stream are absent.

- [ ] **Step 3: Implement stable runtime attributes and public-contract stream mocks**

```ts
await page.route('**/api/v1/conversations/*/stream?messageId=*', async route => {
  const assistantMessageId = crypto.randomUUID()
  await route.fulfill({
    contentType: 'text/event-stream',
    body: `event: tool\ndata: {"name":"get_dataset_summary"}\n\nevent: token\ndata: {"text":"Dataset memiliki 900 bangunan"}\n\nevent: final\ndata: {"messageId":"${assistantMessageId}"}\n\n`
  })
})
```

Make each rendered table row expose the actual public string `objectId` in `data-object-id`; do not create a DOM proxy for a 3D feature. The Playwright test clicks the real viewer canvas and discovers the picked public ID from the URL before locating the matching row. Tile metadata carries only its documented `cityobjectId` or `logicalId` linkage field, and the browser resolves it through the public object route before storing selection. Assert the reverse direction (row selection focuses the actual viewer controller), inspector provenance display, result highlight distinct from selection, URL restoration on reload, and mocked tool/final/error Copilot states. The mocked Copilot response must use the public SSE schema, generates message IDs at runtime, and must not bypass frontend Zod parsing.

- [ ] **Step 4: Run passing verification**

Run: `pnpm --dir apps/web playwright test tests/import-flow.spec.ts tests/selection-sync.spec.ts tests/copilot-export.spec.ts`

Expected: PASS for browser import → runtime selection → URL/table/inspector/viewer synchronization → search highlight → result export, plus Indonesian mocked Qwen tool streaming and actionable error rendering.

- [ ] **Step 5: Commit the narrow change**

```bash
git add apps/web/playwright.config.ts apps/web/src/components/workspace-shell.tsx apps/web/src/components/copilot-panel.tsx apps/web/src/components/export-menu.tsx apps/web/tests/import-flow.spec.ts apps/web/tests/selection-sync.spec.ts apps/web/tests/copilot-export.spec.ts
git commit -m "test(web): prove runtime selection, export, and Copilot stream" -m "Use public runtime IDs and public SSE payloads so browser proof does not depend on invented test routes or database keys."
```

### Task 6: Add the release-mandatory native Qwen smoke and operator documentation

**Files:**
- Create: `apps/api/tests/test_native_ollama_smoke.py`, `apps/api/tests/test_docs.py`, `README.md`, `docs/architecture.md`, `docs/api.md`, `docs/data-provenance.md`, `docs/operations.md`.

**Interfaces:**
- Consumes: `GET /api/v1/health`, `GET /api/v1/health/llm`, the five domain tool routes/registry, Make targets, and Compose service names.
- Produces: documented lifecycle commands and URLs; `native_client` as the live-service HTTP client (never an Ollama mock); the gated native test under `OLLAMA_NATIVE_SMOKE`; operational sections `Install Ollama`, `Backup`, `Recovery`, `Troubleshooting`, and `Limitations`.

- [ ] **Step 1: Write failing documentation and native-smoke gate tests**

```python
def test_readme_documents_every_required_make_target() -> None:
    text = Path('README.md').read_text()
    assert all(f'make {target}' in text for target in ('setup', 'dev', 'stop', 'logs', 'test', 'lint'))

def test_operations_documents_backup_recovery_and_ollama_degraded_state() -> None:
    text = Path('docs/operations.md').read_text()
    assert 'pg_dump' in text
    assert 'tiles can be regenerated' in text
    assert 'ollama pull qwen2.5:3b' in text

@pytest.mark.skipif(os.getenv('OLLAMA_NATIVE_SMOKE') != '1', reason='set OLLAMA_NATIVE_SMOKE=1 only with native Ollama configured')
def test_native_qwen_can_call_one_validated_tool(native_client, imported_lod2) -> None:
    assert native_client.get('/api/v1/health/llm').json()['status'] == 'ok'
    conversation = native_client.post('/api/v1/conversations', json={'locale': 'id'}).json()
    message = native_client.post(
        f"/api/v1/conversations/{conversation['conversationId']}/messages",
        json={
            'content': 'Gunakan alat yang sesuai untuk meringkas dataset aktif, lalu jelaskan provenance dalam Bahasa Indonesia.',
            'datasetId': imported_lod2['dataset']['datasetId'],
            'locale': 'id',
        },
    ).json()
    stream = native_client.get(
        f"/api/v1/conversations/{conversation['conversationId']}/stream?messageId={message['messageId']}"
    ).text
    tool_names = re.findall(r'event: tool\ndata: \{"name":"([^"]+)"\}', stream)
    assert tool_names and set(tool_names) <= {
        'get_dataset_summary', 'search_buildings', 'get_building_details',
        'compare_buildings', 'aggregate_buildings',
    }
    token_text = ' '.join(re.findall(r'event: token\ndata: \{"text":"([^"]*)"\}', stream)).lower()
    assert any(term in token_text for term in ('dataset', 'bangunan', 'sumber', 'provenance'))
    assert 'event: final' in stream
```

- [ ] **Step 2: Run the tests to verify failure**

Run: `pytest apps/api/tests/test_docs.py apps/api/tests/test_native_ollama_smoke.py -v`

Expected: FAIL for absent documentation; native smoke is SKIPPED in ordinary test runs unless explicitly enabled. A skip is never release evidence.

- [ ] **Step 3: Write exact operator documentation and one bounded smoke flow**

````markdown
## Install Ollama

Install Ollama for macOS, start it, then pull the configured local model:

```bash
ollama pull qwen2.5:3b
curl -fsS http://localhost:11434/api/tags
```

If `GET /api/v1/health/llm` is `degraded`, imports, browsing, and exports remain available. Follow the returned Indonesian action; no cloud fallback is attempted.

## Backup and recovery

Back up the semantic authority and application schema before upgrades:

```bash
docker compose exec -T db pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB" > storage/backups/owlcity-$(date -u +%Y%m%dT%H%M%SZ).dump
```

Restore only while OwlCity services are stopped, then restart the stack and request a tiles rebuild. Uploaded sources and 3DCityDB/app state are authoritative; `storage/tiles/` is rebuildable.
````

README documents prerequisites, `make setup`, `make dev`, `make stop`, `make logs`, `make test`, `make lint`, local URLs, supplied data handling, and the UI locale switch. `docs/architecture.md` documents 3DCityDB authority/cache separation and service boundaries. `docs/api.md` gives every public route, camel-case request/response examples, SSE sequence, and error envelope. `docs/data-provenance.md` documents source/derived/synthetic fields and DTETI component mapping. `docs/operations.md` documents backup, recovery, job retry/cancel, native Ollama, troubleshooting, and limitations including no cloud LLM, no raw SQL, no mobile editing, and standards-export capability dependence.

- [ ] **Step 4: Run passing verification**

Run: `pytest apps/api/tests/test_docs.py apps/api/tests/test_native_ollama_smoke.py -v`

Expected: PASS for documentation assertions. The native test is SKIPPED during ordinary local tests when its opt-in variable is absent so imports, browsing, tools without the LLM, and exports remain usable; that state is a release blocker. A `SHIP` gate runs `OLLAMA_NATIVE_SMOKE=1 pytest apps/api/tests/test_native_ollama_smoke.py -v` and requires PASS with LLM health `ok`, at least one approved validated tool event, and a final Bahasa Indonesia response.

- [ ] **Step 5: Commit the narrow change**

```bash
git add README.md docs/architecture.md docs/api.md docs/data-provenance.md docs/operations.md apps/api/tests/test_docs.py apps/api/tests/test_native_ollama_smoke.py
git commit -m "docs: publish setup, API, provenance, and recovery guide" -m "Document native Ollama operation, data authority, backup/recovery, troubleshooting, and the MVP limits alongside executable documentation checks."
```

### Task 7: Run the full release gate and record evidence without unsupported claims

**Files:**
- Create: `docs/release-evidence.md`.
- Modify: `docs/operations.md`.

**Interfaces:**
- Consumes: every test/health command in Tasks 1–6 and the ten approved acceptance criteria at `docs/superpowers/specs/2026-07-29-owlcity-mvp-design.md` §13.
- Produces: dated evidence table with `criterion`, `command`, `observed`, `status`, and `blocker`; an explicit `SHIP` or `DO NOT SHIP` conclusion.

- [ ] **Step 1: Execute the complete reproducible release command set**

Run: `make lint && make test && docker compose config && docker compose up -d && docker compose ps && pytest apps/api/tests/test_public_contracts.py apps/api/tests/test_upload_security.py apps/api/tests/test_job_recovery.py apps/api/tests/test_identity_roundtrip.py apps/api/tests/test_export_roundtrips.py -v && pnpm --dir apps/web playwright test tests/import-flow.spec.ts tests/selection-sync.spec.ts tests/copilot-export.spec.ts`

Expected: every mandatory command exits `0`; Compose shows healthy `db`, `redis`, `api`, `worker`, and `web` services. Preserve the actual terminal output in the evidence file, redacting credentials and local absolute paths.

- [ ] **Step 2: Inspect health, samples, standards exports, and optional native LLM state**

```bash
curl -fsS http://localhost:8000/api/v1/health
curl -fsS http://localhost:8000/api/v1/health/llm
OLLAMA_NATIVE_SMOKE=1 pytest apps/api/tests/test_native_ollama_smoke.py -v
```

Expected: API health is `ok`; LLM health must be `ok` and the explicitly enabled native smoke must pass for `SHIP`. If the model is absent or health is degraded, the command fails or blocks, the non-Copilot services remain usable, and the evidence records an unmet Copilot acceptance criterion rather than marking the MVP shipped.

- [ ] **Step 3: Write evidence from observed output only**

```markdown
| Criterion | Command | Observed | Status | Blocker |
| --- | --- | --- | --- | --- |
| LoD2 source facts | `pytest apps/api/tests/test_identity_roundtrip.py -v` | `900 buildings; EPSG:32748` | PASS | — |
| DTETI derivation | `pytest apps/api/tests/test_identity_roundtrip.py -v` | `one logical DTETI; component IDs preserved; EPSG:32749` | PASS | — |
| Native Qwen | `pytest apps/api/tests/test_native_ollama_smoke.py -v` | `SKIPPED: set OLLAMA_NATIVE_SMOKE=1` | BLOCKED | Native model not installed |
```

Include one row for every §13 acceptance criterion, every published export format/scope, both data samples, identity mapping, localization, security/recovery, browser workflow, and native Ollama state. `SHIP` is allowed only when all rows are PASS. Otherwise write `DO NOT SHIP` and list only observed blockers and their next commands.

- [ ] **Step 4: Run evidence consistency checks**

Run: `pytest apps/api/tests/test_docs.py -v && git diff --check && scan_pattern=$'\124\117\104\117|\124\102\104|implement\x20later|fill\x20in\x20details|fixed\x20feature\x20fixture\x20route' && rg -n "$scan_pattern" docs/release-evidence.md docs/operations.md`

Expected: PASS, no whitespace errors, and no provisional or invented-ID text in release evidence. `rg` exits `1` when it finds no prohibited text; treat that exit as the expected clean result.

- [ ] **Step 5: Commit release evidence only after the outcome is honest**

```bash
git add docs/release-evidence.md docs/operations.md
git commit -m "docs(release): record verified OwlCity acceptance evidence" -m "Record dated commands and observed outcomes for every acceptance criterion; retain explicit blockers instead of claiming ship readiness."
```

## Plan self-review

- Spec coverage: Task 1 proves public contracts/casing; Task 2 covers archive/XML safety and durable recovery; Task 3 proves both sources and runtime identity; Task 4 validates each artifact; Task 5 exercises the browser; Task 6 covers mocked/native Qwen and operational docs; Task 7 records every acceptance criterion.
- Dynamic IDs: all identity and browser tests derive IDs from completed imports, tile metadata, result rows, or DOM attributes. No invented feature route or fixed feature selector appears in this plan.
- Release integrity: standards exports require actual download bytes plus parser/official preview success. Native Ollama absence is documented but is never converted into a pass or a cloud fallback.

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-07-29-owlcity-integration-docs-release.md`. Two execution options:

1. Subagent-Driven (recommended) - Dispatch a fresh subagent per task, review each boundary, and preserve public contract ownership.
2. Inline Execution - Execute tasks in this session with task-by-task checkpoints.

Which approach?
