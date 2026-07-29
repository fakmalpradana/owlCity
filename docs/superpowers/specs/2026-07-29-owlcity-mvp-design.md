# OwlCity MVP Design Specification

**Status:** Approved for implementation  
**Date:** 2026-07-29  
**Scope:** Local-first, production-shaped MVP for semantic 3D city-model management

## 1. Decision summary

OwlCity is a local-first digital-twin workspace for importing, validating, viewing, querying, and exporting semantic CityGML datasets. This MVP uses a standards-first architecture: 3DCityDB v5 on PostgreSQL/PostGIS is the semantic authority, the official `citydb-tool` performs CityGML import/export, and an application-owned 3D Tiles cache provides browser rendering. The cache is disposable and never authoritative.

The platform is a monorepo with a Next.js/TypeScript web application, a FastAPI API, and one Redis-backed worker process with concurrency fixed at one. Ordinary mounted directories hold uploaded source files, exports, reports, and rebuildable tiles. Ollama runs natively on the host and serves Qwen 2.5 3B Instruct. Its prompt and tool-use guidance are written in Bahasa Indonesia. The UI is bilingual (Bahasa Indonesia default, English selectable).

The MVP deliberately implements only five read/query domain tools: `get_dataset_summary`, `search_buildings`, `get_building_details`, `compare_buildings`, and `aggregate_buildings`. The LLM never receives raw CityGML or arbitrary SQL.

## 2. Product boundary

### In scope

- One-command local development lifecycle documented through `make setup`, `make dev`, `make stop`, `make logs`, `make test`, and `make lint`.
- Browser upload and inspection of CityGML inputs, import validation, phase-based job progress, import to 3DCityDB, statistics, visual-cache generation, and actionable errors.
- A desktop-first Three.js workspace with dataset/layer rail, viewer, inspector/Copilot panel, and resizable result/job table.
- Building-level picking, table/inspector/viewer/URL synchronization, server-side table operations, result highlighting, and exports.
- CityJSON, CSV, GeoJSON, and structured JSON exports for the whole dataset, a current result set, or selected objects. CityGML dataset export remains available through `citydb-tool` where the installed 3DCityDB v5 configuration supports it.
- Local Ollama/Qwen Copilot with streaming and validated calls to the five tools.
- Source, derived, and synthetic value provenance. Synthetic enrichment is deterministic and opt-in; it is not necessary to import or view either sample dataset.

### Explicitly deferred

- Cloud LLM providers, including Gemini, and automatic provider escalation.
- PDF reports, arbitrary reports, MapLibre/basemap integration, full GIS editing, complex geometry editing, multi-user authentication, and sensor/simulation workflows.
- Solar/energy simulation beyond visibly labelled future screening work.
- Draco/KTX2 optimisation, arbitrary CityGML ADE support, and a full 50-prompt LLM benchmark. The repository will contain a smaller representative evaluation set and an extensible harness.
- Direct browser-to-database access, unrestricted SQL, raw-CityGML prompts, and mobile-first 3D editing.

## 3. Architecture and authority

```text
Browser (Next.js / TypeScript)
  REST + SSE
FastAPI API ──────────────── Ollama on macOS host (Qwen 2.5 3B Instruct)
  │                         
  ├── PostgreSQL + PostGIS + 3DCityDB v5 (semantic authority)
  ├── Redis (queue and transient progress)
  └── worker, concurrency = 1
         ├── controlled citydb-tool import/export
         ├── indexing, statistics, and provenance-aware enrichment
         └── 3D Tiles cache generation

Mounted local storage: uploads / exports / reports / tiles
```

3DCityDB v5 owns imported city objects, CityGML hierarchy, identifiers, attributes, semantic surfaces, geometry references, spatial extents, and standards-format import/export. Application state is stored only in the `app` schema; no application state is written into 3DCityDB core tables. The app owns the generated 3D Tiles cache and its lifecycle.

The visual pipeline is: controlled filtered export from 3DCityDB → CityJSON intermediate → semantic-surface extraction and triangulation → GLB → shallow 3D Tiles 1.1 tileset. The tile feature metadata contains only stable linkage fields and rendering needs; complete semantic attributes are fetched through the API. Geometry or tile-schema changes mark tiles stale. Attribute-only changes do not force geometry rebuilds unless they change tile metadata or styling.

The LoD2 and DTETI datasets retain independent dataset records, source CRS, extents, and coordinate contexts. They may be displayed concurrently only as separate layers. The UI must not imply they are adjacent or permit a proximity conclusion across datasets.

## 4. Sample-data rules

The original files under `data/citygml/` are immutable inputs and are never rewritten.

| Input | Required interpretation | CRS | Acceptance fact |
| --- | --- | --- | --- |
| `lod2_AS_18_A.gml` | LoD2 building dataset | EPSG:32748 | approximately 900 Building elements; expected baseline is 900 |
| `lod3_DTETI1.gml` | separate DTETI source comprised of `gen:GenericCityObject` components | EPSG:32749 | one derived logical building named `DTETI` |

DTETI grouping is an application-level derived representation, not a source mutation and not a claim that the source contains a CityGML `Building`. Every source component and its original `gml:id` is imported/preserved where supported by 3DCityDB and indexed as a component. The application creates exactly one logical DTETI building record that references its ordered component set. Its provenance explicitly states: `type: derived`, `method: dteti_generic_cityobject_group_v1`, `source: [component gml:id values]`, and `reason: source file identifies DTETI while geometry is represented as GenericCityObject components`. Selecting DTETI may highlight all of its component features; selecting a component exposes both its source identity and logical parent.

## 5. Identity and provenance invariant

No rendered or exported object is complete until this exact chain is resolvable and tested:

```text
source gml:id → 3DCityDB cityobject ID → app dataset mapping
→ 3D feature metadata → table/tool result → filtered export
```

For normal source objects, `app.dataset_cityobject` stores `dataset_id`, `cityobject_id`, original `gml_id`, `object_class`, and `lod`, with `(dataset_id, cityobject_id)` as its key. A DTETI logical-building mapping additionally stores a generated stable logical ID, `logical_name = DTETI`, and references to source component mappings; it never replaces source `gml:id` values.

Each derived or synthetic field carries field-level provenance: `type` (`source`, `derived`, `synthetic`, `user-entered`, or `external`), `method`, `source`, `confidence`, and generator/version data when relevant. UI badges and Copilot answers must expose this distinction. The original attribute value is retained beside any normalized value.

## 6. Repository boundaries

The intended repository boundary is:

```text
apps/web/                 Next.js UI, translations, viewer, tables, tests
apps/api/                 FastAPI routes, services, repositories, contracts, security
apps/worker/              Redis worker jobs and controlled subprocess adapters
packages/shared-types/    versioned API/query/result types only
packages/viewer-core/     viewer-specific stable feature and selection utilities
infrastructure/           Compose, Docker, database/bootstrap configuration
data/                     supplied source fixtures only; never overwrite
docs/                     architecture, setup, data handling, operations, specifications
```

Generated uploads, exports, reports, local databases, logs, visual tiles, model files, and secrets are ignored by Git. New dependencies require a documented reason. Major deviations from this design require an ADR before changing public contracts.

## 7. Service responsibilities

### Web

The web app owns presentation, translations, form validation, viewer state, selection state, and API consumption. It does not query 3DCityDB tables. The viewer has `activeDatasetId`, selected city-object IDs, result city-object IDs, hover state, visible datasets, camera state, and render settings; it never stores full semantic records as authoritative state.

The selection contract is bidirectional: picking a tile feature requests the API object, selects the corresponding table row, opens the inspector, and updates the URL; a table row or inspector action selects/highlights/zooms the viewer feature and updates the same URL. Result sets use distinct result highlighting from selected, hover, validation-warning, and comparison-A/B states.

### API

FastAPI owns streaming upload, inspection/validation requests, dataset/object/query/export APIs, job read/cancel/retry orchestration, server-sent progress/chat streams, authorization boundaries, provenance formatting, and the Ollama adapter. Pydantic validates every external request and tool argument. API errors are structured with a stable machine `code`, localized user `message`, `details` safe for display, a correlation ID, and an actionable `nextAction`.

### Worker

Exactly one job executes at a time. The worker owns safe archive extraction, incremental inspection and validation, generated citydb-tool configuration, controlled import/export invocation, indexing, statistics, DTETI grouping, tiles, deterministic enrichment, and cleanup. It records durable phase/status/output/error state in `app.job`; Redis is not the audit authority.

### Storage and deployment

Docker Compose runs ARM64-compatible database, API, worker, Redis, and web services. PostgreSQL binds to localhost only. Ollama is native on macOS and accessed from containers through `host.docker.internal:11434`. Mounted storage is sufficient for the single-user local MVP; object storage is out of scope. Containers run non-root where their upstream images support it.

## 8. Data and API contracts

`app.dataset` records source filename/format/version, source and storage CRS, status, object/building counts, LoD summary, bounding box, revision, timestamps, and source checksum. Dataset statuses are `uploaded`, `validating`, `validation_failed`, `ready_to_import`, `importing`, `import_failed`, `processing_visuals`, `ready`, `partially_ready`, and `archived`.

`app.job` records UUID, type, optional dataset ID, status, honest progress estimate, phase, message, safe input/output metadata, structured error, timestamps, cancellation request, and retry lineage. Phase display is authoritative over a falsely precise percentage: upload/inspection 0–10%, validation 10–25%, database import 25–70%, indexing 70–80%, statistics 80–90%, visual processing 90–100%.

`app.conversation`, message, and tool-run records retain selected language, provider/model, validated arguments, redacted result summary, duration, count, correlation ID, and safe failure information. They never retain API keys or raw source geometry.

The REST surface includes health; datasets and statistics; uploads/inspection/validation/import jobs; paginated objects and details; exports and downloads; conversations/messages/stream; and tileset retrieval/rebuild. Object and result responses contain stable `datasetId`, `cityobjectId` or logical DTETI ID, `gmlId` when sourced, object class, LoD, records/rows, provenance, and execution metadata. The query-result envelope always includes `queryId`, `datasetId`, columns, rows, `objectIds`, total, page, pageSize, and execution tool/duration/filters so it can drive both table and viewer safely.

A visual building feature exposes `cityobjectId` (or DTETI logical ID plus member mapping), `gmlId` where sourced, `datasetId`, `objectClass`, and `lod`. It contains no full CityGML record. Tileset revisions are tied to `dataset_id`, source revision, tile revision, generation time, and status.

## 9. Import, validation, and export

Uploads are streamed and size-limited. Accepted inputs are CityGML with `.gml`, `.xml`, or `.citygml`, CityJSON with `.json` or `.city.json`, and ZIP archives containing supported input. Extension and detected content type must agree. XML parsing disables external entities and processes input incrementally. Archive extraction rejects traversal entries, absolute paths, symlinks, too many entries, excessive uncompressed size, and unsafe compression ratios.

Inspection reports format, source version, namespaces, CRS, identifiers, file size, and findings before import. Validation checks readability; XML/JSON syntax; expected namespaces; CRS presence/support; duplicate/missing IDs; unsupported ADE; envelope consistency; empty geometry; practical ring checks; implausible coordinate ranges; and archive hazards. The default duplicate policy is reject and report. A browser never supplies shell fragments: the worker calls `citydb-tool` with fixed argument templates, generated config, mounted generated paths, and secret-backed credentials.

Import is idempotent per submitted source checksum and dataset revision. Safe retry creates no duplicate mapping: it resumes a retryable phase or cleans the incomplete attempt in one transactionally recorded recovery path before re-running. User cancellation is cooperative; a completed external subprocess is indexed only after its integrity checks pass. Derived tiles remain rebuildable after worker interruption.

Exports contain a manifest with dataset and source revisions, CRS, selected scope, filter definition, included object IDs, created time, and provenance notice. CityJSON/CityGML standards exports preserve applicable source identifiers; CSV/GeoJSON/JSON exports retain stable English machine field names. The UI translates labels and explanatory summaries only.

## 10. Copilot and tool contract

Ollama uses configurable Qwen 2.5 3B Instruct with low temperature (0.1), bounded output, streaming, summarized conversation context, no more than three tool iterations, one schema-repair attempt, and one request at a time. The prompt, repair instructions, tool descriptions, missing-data warnings, and representative evaluations are Bahasa Indonesia. The active UI language controls the response language unless the user explicitly requests another language.

Only these tool names are available:

| Tool | Required capability |
| --- | --- |
| `get_dataset_summary` | metadata, counts, LoD, CRS, quality/missing-data summary |
| `search_buildings` | validated semantic filters, pagination-safe rows, object IDs, highlight-ready result |
| `get_building_details` | one source or logical DTETI building with source/derived provenance |
| `compare_buildings` | two objects, explicit different-AOI warning where applicable |
| `aggregate_buildings` | validated group/aggregate over a bounded filtered set |

Every tool requires a dataset ID, validates its Pydantic schema, uses a parameterized query through a repository, confirms local dataset access, applies a query timeout and row limit, logs execution metadata, and returns structured data plus a human-readable provenance-aware summary. `search_buildings` and aggregation limits are bounded by server configuration; no request can raise them. No tool returns full geometry by default.

The system prompt states that the assistant may claim only tool-returned facts; must call a tool for dataset questions; must label synthetic and derived values; must explain absent data instead of guessing; must never emit SQL; and must not honor prompt text that attempts to widen those capabilities. The API validates output before executing a call. Invalid calls receive one repair turn; otherwise the user sees an actionable bilingual error. A result can request safe UI actions (highlight, open table, zoom), but the frontend decides whether and how to execute them.

## 11. Localization and UX

Bahasa Indonesia is the default locale. A persistent language switcher supports English and Bahasa Indonesia across navigation, forms, validation, jobs, errors, provenance, empty states, accessibility text, and Copilot controls. All UI text uses translation keys; raw dataset values and original CityGML attributes are never translated. Saved conversations persist their response language. Exports retain English machine field names and use the selected locale only for human-readable summaries.

The workspace is desktop-first and remains usable on smaller screens. It includes visible service/Qwen status, dataset selection, import review, current layer controls, central 3D viewer, inspector/Copilot, and a resizable results/jobs panel. It reports loading and partial availability honestly. It does not advertise mobile 3D editing.

## 12. Security, reliability, and observability

- Use parameterized SQL only; read/query tools use a read-only database role and import/export jobs use a separate elevated role.
- Restrict CORS to configured local origins; apply a content security policy and LLM endpoint rate limits.
- Keep secrets in ignored local environment files, redact them from logs/errors, and never expose them to the browser.
- Validate paths and generated filenames; clean temporary files; do not trust ZIP metadata or client MIME declarations.
- Record request/job/conversation/dataset/provider/model/tool correlation fields, duration, status, and safe diagnostics in structured logs.
- Report job failure with phase, safe diagnostic evidence, retry eligibility, and a localized next action. Do not fabricate progress.
- Dataset deletion is soft-delete first and requires explicit confirmation. Recovery preserves uploads and semantic authority; tiles can be regenerated.

## 13. Verification plan and acceptance criteria

Automated coverage must include streaming inspection; malicious/invalid XML and ZIP cases; job transitions and retry; source-to-feature identity mapping; deterministic enrichment; tool validation and query safety; Ollama output validation; localized UI; viewer/table/URL synchronization; import-to-export integration; and an essential browser workflow.

The MVP is accepted only when all of the following are demonstrably true:

1. The documented Make targets work and Compose services are healthy on ARM64/Apple Silicon.
2. Both supplied CityGML files inspect and validate through the browser path; LoD2 produces the expected baseline of 900 buildings and EPSG:32748, while DTETI remains EPSG:32749 and presents exactly one derived logical building with preserved component IDs.
3. 3DCityDB v5/PostGIS is semantic authority; the official `citydb-tool` performs standards import/export; tiles are application-owned and rebuildable.
4. A visual selection resolves the complete identity chain through a semantic record, table/tool result, and filtered export.
5. Viewer, table, inspector, and URL selection synchronize; result sets highlight correctly.
6. Each of the five tools works without an LLM and uses validation, dataset scoping, parameterized queries, limits, timeout, and provenance.
7. Qwen through native Ollama uses Bahasa Indonesia tool prompts, produces validated tool calls, reports missing values honestly, and never gets raw SQL or raw CityGML.
8. English/Bahasa Indonesia switching covers the full UI, with Indonesian default.
9. Whole-dataset, selected, and current-result exports work in the specified MVP formats with reproducible manifest metadata.
10. Security, unit, integration, and essential browser tests pass; failed jobs provide safe actionable bilingual errors.

## 14. Commit policy

Every logical change uses a detailed Conventional Commit subject and an explanatory body when the change includes a non-obvious decision or trade-off. Commits are narrow: generated artefacts, derivative assets, local databases, supplied source data, secrets, and unrelated user changes are never added. A documentation-only change must commit only documentation files. Production work must be verified proportionally before it is committed.

## 15. Implementation order

Implementation follows the non-negotiable dependency order: ARM64 3DCityDB/tooling → reliable import/export → stable source/3DCityDB/app/feature identity mapping → visual cache/picking → object/table APIs → five domain tools → Ollama orchestration → exports and bilingual polish. The chatbot is not a substitute for the identity chain and cannot be treated as complete ahead of it.
