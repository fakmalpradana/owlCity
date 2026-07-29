# OwlCity MVP Master Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Execute the six approved subsystem plans in dependency order, preserve one canonical contract per boundary, and collect reviewer-backed evidence for all ten acceptance criteria.

**Architecture:** 3DCityDB v5/PostGIS is semantic authority, `app` holds application state and durable jobs, one Redis worker produces a rebuildable visual cache, FastAPI owns every public wire contract, Next.js consumes those contracts, and native Ollama/Qwen can call exactly five tools. Each subsystem task is implemented by a fresh agent and gated by a separate reviewer before its dependants start.

**Tech Stack:** Docker Compose on Apple arm64, official 3DCityDB v5.1.0 source, PostgreSQL 17/PostGIS 3.5, citydb-tool 1.3.2, Redis, Python 3.12/FastAPI/Pydantic, Next.js/TypeScript/Three.js, native Ollama.

## Global Constraints

- The approved authority and acceptance source is `docs/superpowers/specs/2026-07-29-owlcity-mvp-design.md`.
- Preserve untracked `data/`, the source PDF, `.DS_Store`, and all unrelated user work. Never commit inputs, generated storage, secrets, databases, logs, tiles, exports, reports, or model files.
- Use TDD, fixed public interfaces, parameterized SQL, streaming large I/O, one worker at concurrency `1`, narrow Conventional Commits, and one independent reviewer gate per implementation task.
- Foundation owns `apps/api/app/health_contracts.py`, `settings.py`, `db.py`, health routes, root infrastructure, and queues. API owns `apps/api/app/api_contracts.py`, public camelCase HTTP models, `packages/shared-types`, and `/api/v1` domain routes.
- Python fields are snake_case. HTTP/TypeScript JSON is camelCase. Public object IDs are strings.
- A conflicting code excerpt in a downstream plan does not override the canonical contract ledger below; correct it in that task's implementation and reviewer report.
- Major design changes require an ADR and user approval before execution continues.

---

## Plan inventory, exact task counts, and owner boundaries

| Order | Plan | Tasks | Exclusive production boundary | Depends on |
| --- | --- | ---: | --- | --- |
| 1 | `2026-07-29-owlcity-foundation-infrastructure.md` | 5 | root tooling, `infrastructure/`, migrations, foundation API files, worker runtime | none |
| 2 | `2026-07-29-owlcity-data-import-identity.md` | 8 | streamed data safety, inspection, citydb adapter, import/index/DTETI/visual worker modules | Foundation |
| 3 | `2026-07-29-owlcity-api-domain-tools.md` | 6 | `api_contracts.py`, domain routes/services/repositories/tools, shared wire types | Foundation plus named Data contracts |
| 4 | `2026-07-29-owlcity-web-viewer-i18n.md` | 6 | `apps/web/` presentation, API parsing, viewer, i18n, browser tests | API contracts, Data tiles |
| 5 | `2026-07-29-owlcity-ollama-copilot-exports.md` | 7 | Ollama/Copilot backend and export backend; web changes only through canonical Web files | API tools, Data citydb/export helpers, Web shell |
| 6 | `2026-07-29-owlcity-integration-docs-release.md` | 7 | cross-system tests, README/operator docs, release evidence | all prior tasks |

Total implementation tasks: **39**.

Foundation does not create `apps/web/package.json`; Web Task 1 creates it even if that subsystem plan labels the absent path “Modify”. The Ollama plan must not create parallel `apps/web/src/api.ts`, `workspace.tsx`, `i18n.ts`, or `components/copilot.tsx`; its Web connection work modifies the canonical Web-owned `src/api/client.ts`, `components/copilot-panel.tsx`, `components/workspace-shell.tsx`, and `src/i18n/locales.ts`.

## Canonical cross-plan contract ledger

| Boundary | Canonical contract |
| --- | --- |
| Health | Foundation `HealthComponent`/`HealthResponse`; GET `/api/v1/health`, `/health/database`, `/health/worker`, `/health/llm`. Ollama registers an async probe through `register_llm_probe`; it does not change health models/routes. |
| Public models | API `apps/api/app/api_contracts.py`; camelCase serialization and strict camelCase validation. No `contracts.py` alias. |
| Upload | Data `stream_upload(source, destination_root, original_filename, declared_content_type, limits) -> StoredUpload`; API `/uploads` persists `app.upload` and returns API-owned `UploadResponse`. |
| Jobs | Foundation `app.job`/`app.job_event`, queue, atomic transitions; API `JobResponse` projection. SSE uses `id: <eventId>`, `event: snapshot|progress|terminal`, and JSON data `{"eventId":str,"kind":str,"job":JobResponse}` so the Web `JobEventSchema` receives one envelope. |
| Dataset fields | Public API uses `sourceCrs`, `storageCrs`, `sourceFormat`, `sourceVersion`, counts, status, and revision. Tests must not use an undefined `crs` shortcut. |
| Imported schema | Data discovers `CityDbSchema` by `(schema,table)` and imports without guessed table names. API performs the same capability-gated rule for reads and may consume a shared verified capability; neither plan hard-codes a 3DCityDB table. |
| Identity | `source gml:id → discovered 3DCityDB numeric ID → app.dataset_cityobject → GLB owlcityFeature → object/tool row → export manifest`. Public numeric IDs are decimal strings; DTETI is `logical:dteti`. |
| Official commands | Data owns `build_import_command`, `build_export_command`, and `build_cql2_object_id_filter`. Exact order begins `citydb --config-file CONFIG import` or `citydb --config-file CONFIG export`. Ollama/Export Task 6 imports these helpers and removes its duplicate/wrong-order builders. |
| Tiles | Data publishes `{STORAGE_ROOT}/tiles/{datasetId}/{sourceRevision}/{tileRevision}/tileset.json`; API serves only the ready current revision; Web treats GLB feature extras as linkage, never semantic authority. |
| Tools | API `ToolRegistry.execute(name, payload, locale)` and exactly five approved names. Ollama injects this registry and does not define another dispatcher. |
| Conversations | Requests use `locale: 'id'|'en'` (not `language`); saved locale controls the answer. Routes are POST `/conversations`, POST `/conversations/{conversationId}/messages`, GET `/conversations/{conversationId}/stream?messageId={messageId}`. |
| Chat SSE | `event: token|tool|final|error`; each `data` is strict JSON. Browser validates before rendering or applying only `highlight`, `openTable`, `zoom`. |
| Exports | `ExportRequest` has `datasetId`, `scope`, `format`, `objectIds`, and `filters` (default `{}`). POST `/exports` returns `202 ExportJobResponse`; Web polls status until `downloadUrl`/`manifestUrl` are non-null. It does not assume immediate download. |

## Dependency waves and parallel-safe boundaries

No task starts while a prerequisite reviewer gate is open.

1. **Wave 0 — Foundation sequential:** Foundation Tasks 1→5. The Task 1 reviewer must verify native arm64 source-build evidence or record amd64 emulation as a blocker. The Task 3 reviewer freezes the migration/status matrix before any repository task.
2. **Wave 1A — Contracts in parallel:** Data Tasks 1→3 run sequentially in one stream; API Task 1 may run in parallel after Foundation Task 5. API Task 1 creates `api_contracts.py` and shared types only.
3. **Wave 1B — Persistence and HTTP in parallel:** Data Tasks 4→6 run sequentially. After Data Task 1 review, API Task 2 may run; API Task 3 may run after API Task 1; after Data Task 5 review, API Task 4 may run. These API tasks may be separate parallel streams because their files do not overlap except `api_contracts.py`/router registration; serialize those two small integration edits during merge review.
4. **Wave 1C — Visuals and semantic API:** Data Tasks 7→8 run sequentially. API Task 5 starts after Data Task 8. API Task 6 starts after API Task 4. Review the complete Data gate before viewer work.
5. **Wave 2A — Web foundation and Ollama backend:** Web Tasks 1→5 run sequentially after API Tasks 1–5 and Data Task 8. Ollama Tasks 1→3 may run in parallel after API Task 6; its health registration consumes the foundation seam.
6. **Wave 2B — Exports in parallel with Web assembly:** Ollama Tasks 5→7 run sequentially after Data Task 6 and API contracts. Web Task 6 then integrates the already-reviewed conversation/export routes. Ollama Task 4 is folded into that same Web Task 6 implementation/review using the canonical Web files, so it must not create a second component/client/i18n stack.
7. **Wave 3 — Integration sequential:** Integration Tasks 1→7. Task 7 may conclude `SHIP` only when every acceptance row is observed PASS; otherwise it records `DO NOT SHIP`.

## Reviewer gate protocol

For every subsystem task:

- [ ] **Dispatch one fresh implementer with one task section and the ledger**

```text
Implement exactly <Plan, Task N> using TDD. Respect the master contract ledger.
Do not edit another owner's public contract. Run the failing and passing commands,
commit only named paths, and report command output plus commit hash.
```

- [ ] **Dispatch a different reviewer after implementation finishes**

```text
Review <commit> against the approved spec, <Plan, Task N>, and the master contract
ledger. Check correctness, security, interface names/casing, test honesty, scope,
and over-engineering. Return APPROVED or exact blocking findings with file/line.
```

- [ ] **Return findings to the same implementer once**

```text
Address only these reviewer findings. Re-run the task's complete passing command,
commit the correction separately, and report evidence.
```

- [ ] **Director verifies and advances the dependency cursor**

Run: `git show --check --stat <commit> && git diff <task-base>..<commit> -- <owned-paths>`

Expected: no whitespace errors, no unowned paths, task tests pass, reviewer returns APPROVED, and the master ledger remains unchanged.

## Ten-criterion acceptance mapping

| Criterion | Required implementation/release evidence |
| ---: | --- |
| 1. Make/Compose healthy on Apple Silicon | Foundation Tasks 1, 2, 5; Integration Tasks 6, 7. Native Phase-0 arm64 evidence is preferred; amd64 emulation remains a recorded performance blocker. |
| 2. Both samples inspect/import with LoD2 900/EPSG:32748 and one logical DTETI/EPSG:32749 | Data Tasks 1, 2, 4, 5; API Tasks 2–4; Integration Tasks 2, 3, 7. |
| 3. 3DCityDB/tool authority and rebuildable application tiles | Foundation Tasks 1, 3; Data Tasks 3, 4, 6–8; API Task 5; Integration Tasks 3, 4, 7. |
| 4. Complete source→DB→mapping→feature→row/tool→export identity | Data Tasks 4–8; API Tasks 4, 6; Web Tasks 4, 5; Ollama Tasks 5–7; Integration Tasks 3–5, 7. |
| 5. Viewer/table/inspector/URL synchronization and result highlighting | API Tasks 4, 5; Web Tasks 4–6; Integration Task 5 and release evidence. |
| 6. Five tools independently validated/scoped/limited/parameterized | API Tasks 4, 6; Integration Tasks 1, 3, 7. |
| 7. Native Ollama/Qwen Indonesian validated tool calls without SQL/raw CityGML | Foundation Tasks 2, 5; API Task 6; Ollama Tasks 1–4; Integration Tasks 5–7 including enabled native smoke. |
| 8. Indonesian-default full UI with English switch | Web Tasks 2, 3, 5, 6; Ollama Task 4 folded into Web Task 6; Integration Tasks 5–7. |
| 9. Dataset/result/selection exports and reproducible manifests | Data Task 6; API Task 6 for result IDs; Ollama Tasks 5–7; Web Task 6; Integration Tasks 4, 5, 7. |
| 10. Security/unit/integration/browser tests and actionable bilingual failures | Every subsystem passing command; Integration Tasks 1–7; final release evidence must include each mandatory command and blocker. |

## Final execution gate

- [ ] Run all 39 task gates in the dependency waves above.
- [ ] Confirm every task has an implementer commit, independent APPROVED review, and passing command evidence.
- [ ] Run Integration Task 7 exactly; do not replace native Qwen or standards-export evidence with mocks/manifests.
- [ ] Record `SHIP` only if all ten rows pass. Otherwise record `DO NOT SHIP` with observed blockers and next commands.

## Execution handoff

Plan complete and saved to `docs/superpowers/plans/2026-07-29-owlcity-mvp-master.md`. Execution is Subagent-Driven: use a fresh implementer per task, a separate reviewer per gate, and the dependency waves above.
