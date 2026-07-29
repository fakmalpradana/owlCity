# OwlCity Integration, Documentation, and Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Verify the approved MVP end to end and publish practical local operating documentation.

**Architecture:** Integration tests exercise browser → API → worker → semantic store → tile identity → export. Documentation makes host prerequisites, data truth, recovery, and limitations explicit.

**Tech Stack:** pytest, Playwright, Docker Compose, Make, Markdown.

## Global Constraints

- Verify actual service behavior; do not ship on agent claims. Keep source inputs immutable/untracked and tiles rebuildable.
- Include native Ollama absence as a clear setup/health state and never make cloud services a requirement.
- Release is blocked on every approved design acceptance criterion, not merely a green unit suite.

---

## File map

- Create: `README.md`, `docs/architecture.md`, `docs/data-provenance.md`, `docs/operations.md`, `apps/api/tests/conftest.py`, `apps/api/tests/test_identity_roundtrip.py`, `apps/web/tests/import-export.spec.ts`, `apps/api/tests/test_docs.py`.

### Task 1: Prove the identity and browser workflow

**Files:** Create `test_identity_roundtrip.py`, `import-export.spec.ts`.

**Interfaces:**
- Consumes: `FeatureMetadata`, object detail route, `QueryResult`, and `ExportRequest` defined by earlier plans.
- Produces: executable proof that `gml:id → cityobject → tile → result → export` remains identical.

- [ ] **Step 1: Write failing integration test**

```python
def test_selected_lod2_feature_roundtrips_to_export(imported_lod2_client):
    feature = imported_lod2_client.get('/test/feature/101').json()
    exported = imported_lod2_client.post('/api/v1/exports', json={'datasetId':feature['datasetId'],'scope':'selection','format':'json','objectIds':[feature['cityobjectId']]}).json()
    assert exported['objectIds'] == [feature['cityobjectId']]
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/api/tests/test_identity_roundtrip.py -v`
Expected: FAIL until import/index/tile/export integrations are wired.

The `imported_lod2_client` fixture is created in `apps/api/tests/conftest.py`; it imports the immutable LoD2 fixture through the public import endpoint, waits for `ready`, then returns the API test client.

- [ ] **Step 3: Add browser proof**

```ts
test('import, pick, query highlight, and export', async ({ page }) => {
  await page.getByTestId('import-lod2').click(); await page.getByTestId('feature-101').click();
  await page.getByTestId('export-result').click(); await expect(page.getByText('Unduh')).toBeVisible();
});
```

- [ ] **Step 4: Run passing suite**

Run: `pytest apps/api/tests/test_identity_roundtrip.py -v && pnpm --dir apps/web playwright test tests/import-export.spec.ts`
Expected: PASS; execution evidence includes LoD2 900/EPSG:32748 and DTETI single logical/EPSG:32749 assertions.

- [ ] **Step 5: Commit**

```bash
git add apps/api/tests/test_identity_roundtrip.py apps/web/tests/import-export.spec.ts
git commit -m "test(e2e): prove source identity through export" -m "Exercise the required semantic-to-visual-to-result chain in API and browser flows."
```

### Task 2: Publish setup, operational, and limitation docs

**Files:** Create `README.md`, `docs/architecture.md`, `docs/data-provenance.md`, `docs/operations.md`.

**Interfaces:**
- Produces: documented commands `make setup`, `make dev`, `make stop`, `make logs`, `make test`, `make lint`; expected local URLs and health interpretations.

- [ ] **Step 1: Write failing documentation assertion**

```python
def test_readme_names_all_required_commands():
    text = Path('README.md').read_text()
    assert all(f'make {name}' in text for name in ('setup','dev','stop','logs','test','lint'))
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/api/tests/test_docs.py -v`
Expected: FAIL with missing README.

- [ ] **Step 3: Write operational content**

```markdown
Native prerequisite: install Ollama, then run `ollama pull qwen2.5:3b`.
If `/api/v1/health/llm` is degraded, imports/viewer remain available and Copilot reports the install action.
```

- [ ] **Step 4: Run passing documentation and release checks**

Run: `pytest apps/api/tests/test_docs.py -v && make lint && make test && docker compose config`
Expected: PASS; `docker compose config` resolves arm64-safe service configuration.

- [ ] **Step 5: Commit**

```bash
git add README.md docs/architecture.md docs/data-provenance.md docs/operations.md apps/api/tests/test_docs.py
git commit -m "docs: publish OwlCity local operations guide" -m "Document local setup, source provenance, Ollama recovery, architecture, and MVP limitations."
```

### Task 3: Conduct release gate

**Files:** Modify `docs/operations.md` only to append actual dated verification evidence.

**Interfaces:**
- Consumes: all prior test commands and the ten acceptance criteria in the approved design.
- Produces: a release checklist with pass/fail evidence and no unsupported ship assertion.

- [ ] **Step 1: Run all verification commands**

Run: `make lint && make test && docker compose up -d && docker compose ps && pnpm --dir apps/web playwright test`
Expected: PASS, all required services healthy, and browser workflow green.

- [ ] **Step 2: Inspect source facts and health manually**

```bash
curl -fsS http://localhost:8000/api/v1/health
curl -fsS http://localhost:8000/api/v1/health/llm
```

Expected: API health is `ok`; LLM health reports `ok` only after native Ollama/model installation, otherwise a documented actionable degraded state.

- [ ] **Step 3: Commit release evidence**

```bash
git add docs/operations.md
git commit -m "docs(release): record verified MVP acceptance evidence" -m "Record command output dates and any explicit unmet release criterion; do not claim ship readiness without all passes."
```
