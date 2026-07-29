# OwlCity MVP Master Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver the approved local-first OwlCity MVP without breaking source identity, provenance, or the implementation gate.

**Architecture:** 3DCityDB v5/PostGIS is the semantic authority; FastAPI exposes application contracts and a single worker derives rebuildable 3D Tiles. Next.js consumes APIs only; native Ollama runs configurable `qwen2.5:3b` through a strictly validated tool adapter.

**Tech Stack:** Docker Compose on Apple arm64, PostgreSQL/PostGIS/3DCityDB v5, Redis, Python 3.12/FastAPI/Pydantic, Next.js/TypeScript/Three.js, Ollama.

## Global Constraints

- Work from the approved design at `docs/superpowers/specs/2026-07-29-owlcity-mvp-design.md`; preserve its authority hierarchy and acceptance criteria.
- The repository currently contains only documentation plus immutable, untracked inputs; never add `data/`, the source PDF, `.DS_Store`, secrets, local databases, tiles, uploads, exports, reports, or model files.
- Target Apple arm64; Docker and Docker Compose are installed; native Ollama is currently absent and is a documented host prerequisite, not a container dependency.
- LoD2 input is 35 MB, EPSG:32748, and contains 900 `Building` elements; LoD3 input is 149 MB, EPSG:32749 GenericCityObject components grouped only in app state as one derived `DTETI` logical building.
- Use streaming input/output and worker concurrency exactly `1`; do not load complete CityGML documents in memory.
- Never invent 3DCityDB core table names. Runtime schema introspection precedes every repository query touching imported city objects.
- Use TDD, DRY, YAGNI, parameterized SQL, Pydantic/Zod boundary validation, narrow Conventional Commits, and one reviewer gate per task.
- `citydb import citygml` and `--preview` are the verified official import interface; app validation rejects duplicate IDs before invoking tool duplicate modes. References: [3DCityDB docs](https://docs.3dcitydb.org/1.3/), [Ollama API](https://docs.ollama.com/api).

---

## File map and ownership

| Plan | Owner boundary | Depends on | Reviewer gate |
| --- | --- | --- | --- |
| foundation-infrastructure | `infrastructure/`, root tooling, API/worker boot contracts | none | infrastructure reviewer |
| data-import-identity | inspection, worker import/index/tile contracts | foundation | data reviewer |
| api-domain-tools | `apps/api/` public HTTP and five tools | foundation, data contracts | API/security reviewer |
| web-viewer-i18n | `apps/web/`, shared types consumption | API contracts | web/accessibility reviewer |
| ollama-copilot-exports | LLM adapter and export orchestration | API tools, web contracts | LLM/security reviewer |
| integration-docs-release | end-to-end tests and user docs | all prior plans | release reviewer |

No owner changes another owner’s exported type or route without a design-review commit. Execution uses subagent-driven development: one fresh implementing agent per checked task, then a separate reviewer; defects return once to the same agent before escalation.

## Dependency order and acceptance mapping

1. Foundation establishes ignored artefacts, compose health, migrations, queues, and contracts (design §§3,6,7,12,13.1).
2. Data establishes safe import, CRS/id/provenance/DTETI truth, citydb-tool, and tiles (design §§4,5,8,9,13.2–4).
3. API establishes object/result and five-tool contracts (design §§7–10,13.5–6).
4. Web establishes bilingual workspace, picking and synchronized selection (design §§7,11,13.4,13.8).
5. Ollama/export establishes Indonesian constrained Copilot and reproducible exports (design §§9–10,13.7,13.9).
6. Integration proves all ten acceptance criteria, docs, and ship evidence (design §13.10 and §15).

### Task 1: Dispatch and review each plan task

**Files:**
- Read: every file listed in this plan’s File map
- Modify: only the task-owned files named in that subsystem plan

**Interfaces:**
- Consumes: exported interfaces explicitly defined in each subsystem plan.
- Produces: reviewed commits with their test command output recorded in the commit body or PR description.

- [ ] **Step 1: Dispatch one task with its plan section and acceptance test**

```text
Implement exactly Task N in the named plan. Do not change unowned public contracts.
Run its failing and passing commands verbatim; report paths, output, and commit hash.
```

- [ ] **Step 2: Review the resulting diff against its plan**

```bash
git show --check --stat HEAD
```

Expected: no whitespace error; only task-owned paths are changed.

- [ ] **Step 3: Commit the accepted task**

```bash
git commit -m "feat(scope): deliver planned task" -m "State the verified contract, test command, and non-obvious constraint."
```

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-07-29-owlcity-mvp-master.md`. Execution uses Subagent-Driven development: dispatch a fresh subagent per task and review between tasks.
