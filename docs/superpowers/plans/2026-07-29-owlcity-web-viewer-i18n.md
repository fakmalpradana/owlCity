# OwlCity Web Viewer and I18N Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver a polished Bahasa Indonesia-default and English-switchable Next.js workspace that drives the approved API, loads real 3D Tiles, and keeps viewer, table, inspector, Copilot, exports, and URL selection synchronized.

**Architecture:** The browser stores interaction state plus minimal tile linkage metadata; semantic object records always come from the API. The API plan owns `packages/shared-types` and public camelCase contracts; Zod validates every HTTP/SSE payload before it enters React state. A client-only Three.js/`3d-tiles-renderer` viewport owns graphics lifecycle while React owns controls, table, inspector, and accessible loading/error surfaces.

**Tech Stack:** Node.js 22, pnpm, Next.js 15, React 19, TypeScript 5.7, Three.js 0.170, 3d-tiles-renderer, Zustand 5, TanStack Query/Table 5, Zod 3.24, Vitest 3, Playwright 1.50.

## Global Constraints

- Pin `next >=15,<16`, `react >=19,<20`, `react-dom >=19,<20`, `typescript >=5.7,<6`, `three >=0.170,<1`, `3d-tiles-renderer >=0.4,<1`, `zustand >=5,<6`, `@tanstack/react-query >=5,<6`, `@tanstack/react-table >=8,<9`, `zod >=3.24,<4`, `vitest >=3,<4`, and `@playwright/test >=1.50,<2`.
- All app-owned visible text, validation, empty/loading/error text, job labels, ARIA labels, provenance badges, and Copilot/export controls use typed translation keys. Indonesian (`id`) is the default and locale persists under `owlcity.locale`; English is `en`.
- Source CityGML attributes, `gml:id`, CRS values, tool names, and machine export format/field labels remain unchanged.
- The browser uses only `/api/v1`; it never reads database tables, raw CityGML, worker paths, SQL, or semantic details from tile metadata.
- Wire and TypeScript state casing is camelCase. Python snake_case does not appear in web contracts.
- Viewer state is exactly `activeDatasetId`, `visibleDatasetIds`, `selectedObjectIds`, `resultObjectIds`, `hoveredObjectId`, `comparisonObjectIds`, `camera`, and render flags. It never treats a full semantic object as authoritative viewer state.
- Do not imply EPSG:32748 and EPSG:32749 layers are adjacent. Show a localized coordinate-context warning while visible datasets have different source CRS values.
- Desktop 3D is primary. At narrow widths, import, jobs, table, inspector, Copilot, export, and an honest viewer-availability message remain usable; mobile 3D editing is not offered.

---

## File map

| File | Responsibility |
| --- | --- |
| `apps/web/package.json` | Pinned web packages and `dev/build/lint/typecheck/test/test:e2e` scripts; the foundation/master owner maintains the root pnpm workspace and lockfile. |
| `apps/web/next.config.ts`, `tsconfig.json` | Strict Next and TypeScript configuration. |
| `apps/web/vitest.config.ts`, `playwright.config.ts`, `tests/setup.ts` | jsdom and Chromium test runners. |
| `apps/web/app/layout.tsx`, `page.tsx`, `globals.css` | Root document, workspace entry, tokenized responsive style. |
| `apps/web/src/i18n/locales.ts`, `locale-store.ts` | Typed dictionaries and persisted language. |
| `apps/web/src/api/schemas.ts`, `client.ts`, `jobs.ts` | Zod contracts, fetch/multipart client, validated job SSE. |
| `apps/web/src/state/workspace-store.ts` | Viewer/table/URL interaction state. |
| `apps/web/src/components/workspace-shell.tsx` | Shell, service status, language switcher, resizable regions. |
| `apps/web/src/components/import-panel.tsx`, `job-status.tsx`, `error-panel.tsx` | Import workflow and safe recovery feedback. |
| `apps/web/src/viewer/feature-metadata.ts`, `tiles-viewer.ts`, `components/city-viewer.tsx` | Real tile renderer, lifecycle, pick/highlight/camera bridge. |
| `apps/web/src/components/object-table.tsx`, `object-inspector.tsx` | Server-side TanStack table and provenance detail. |
| `apps/web/src/components/copilot-panel.tsx`, `export-menu.tsx` | Presentation-only chat and export surfaces. |
| `apps/web/tests/*.test.tsx`, `apps/web/tests/*.spec.ts` | Vitest and Playwright evidence named below. |

### Task 1: Scaffold the strict pnpm/Next application and runners

**Files:**
- Create: `apps/web/next.config.ts`
- Create: `apps/web/tsconfig.json`
- Create: `apps/web/vitest.config.ts`
- Create: `apps/web/playwright.config.ts`
- Create: `apps/web/tests/setup.ts`
- Create: `apps/web/app/layout.tsx`
- Create: `apps/web/app/page.tsx`
- Create: `apps/web/app/globals.css`
- Create: `apps/web/tests/app-shell.test.tsx`
- Modify: `apps/web/package.json`

**Interfaces:**
- Produces scripts `dev`, `build`, `start`, `lint`, `typecheck`, `test`, `test:e2e`.
- Produces `GET /` with title `OwlCity` and `<main aria-label="OwlCity workspace">`.
- Produces TypeScript alias `@/* -> src/*`, `strict: true`, `noUncheckedIndexedAccess: true`, and Vitest `jsdom`.

- [ ] **Step 1: Write a failing app-shell test**

```tsx
import { render, screen } from '@testing-library/react';
import Home from '@/../app/page';

it('renders the OwlCity application landmark', () => {
  render(<Home />);
  expect(screen.getByRole('main', { name: 'OwlCity workspace' })).toBeInTheDocument();
});
```

- [ ] **Step 2: Run it to verify failure**

Run: `pnpm --dir apps/web vitest run tests/app-shell.test.tsx`

Expected: FAIL because the page, Vitest configuration, and setup file are absent.

- [ ] **Step 3: Implement the package scripts and minimal entry point**

```json
{
  "scripts": {
    "dev": "next dev",
    "build": "next build",
    "start": "next start",
    "lint": "next lint",
    "typecheck": "tsc --noEmit",
    "test": "vitest run",
    "test:e2e": "playwright test"
  },
  "engines": { "node": ">=22 <23" }
}
```

```tsx
export default function Home(): JSX.Element {
  return <main aria-label="OwlCity workspace">OwlCity</main>;
}
```

Set `reactStrictMode: true` in `next.config.ts`. Configure the alias in both TypeScript and Vitest. Configure Playwright to run Chromium against `pnpm dev` on port 3000. Pin every Global Constraint dependency in `apps/web/package.json`; do not create or modify a package-local lockfile. The foundation/master owner runs the root `pnpm install --lockfile-only` after merging this package manifest. Do not add a UI component library.

- [ ] **Step 4: Run passing verification**

Run: `pnpm --dir apps/web vitest run tests/app-shell.test.tsx && pnpm --dir apps/web typecheck && pnpm --dir apps/web build`

Expected: PASS; strict build succeeds and the labeled main landmark is rendered.

- [ ] **Step 5: Commit**

```bash
git add apps/web/package.json apps/web/next.config.ts apps/web/tsconfig.json apps/web/vitest.config.ts apps/web/playwright.config.ts apps/web/tests/setup.ts apps/web/app/layout.tsx apps/web/app/page.tsx apps/web/app/globals.css apps/web/tests/app-shell.test.tsx
git commit -m "feat(web): scaffold strict Next workspace" -m "Pin the browser runtime, strict TypeScript, unit runner, and Chromium workflow before feature work."
```

### Task 2: Build a persistent bilingual shell with accessible responsive regions

**Files:**
- Create: `apps/web/src/i18n/locales.ts`
- Create: `apps/web/src/i18n/locale-store.ts`
- Create: `apps/web/src/components/workspace-shell.tsx`
- Create: `apps/web/tests/i18n.test.tsx`
- Create: `apps/web/tests/workspace-shell.test.tsx`
- Modify: `apps/web/app/layout.tsx`
- Modify: `apps/web/app/page.tsx`
- Modify: `apps/web/app/globals.css`

**Interfaces:**
- Produces `type Locale = 'id' | 'en'`, `DEFAULT_LOCALE: Locale = 'id'`, `type TranslationKey = keyof typeof dictionaries.id`, `translate(locale: Locale, key: TranslationKey): string`, and `useLocale(): { locale: Locale; setLocale(locale: Locale): void; t(key: TranslationKey): string }`.
- Produces `WorkspaceShell({ children }: { children: ReactNode }): JSX.Element` with navigation, language switcher, service status, layer rail, viewer region, inspector/Copilot region, and results/jobs region.
- Server HTML starts `<html lang="id">`; hydration changes it only from a validated persisted locale.

- [ ] **Step 1: Write failing default, persistence, and keyboard tests**

```tsx
it('defaults to Indonesian, persists English, and updates document language', async () => {
  render(<WorkspaceShell><div>Konten</div></WorkspaceShell>);
  expect(screen.getByRole('button', { name: 'Ganti bahasa' })).toBeInTheDocument();
  expect(screen.getByText('Impor dataset')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Ganti bahasa' }));
  await userEvent.click(screen.getByRole('menuitemradio', { name: 'English' }));
  expect(window.localStorage.getItem('owlcity.locale')).toBe('en');
  expect(document.documentElement.lang).toBe('en');
  expect(screen.getByText('Import dataset')).toBeInTheDocument();
});


it('keeps the workspace landmark and focusable shell controls', () => {
  render(<WorkspaceShell><button>Action</button></WorkspaceShell>);
  expect(screen.getByRole('main', { name: 'OwlCity workspace' })).toBeInTheDocument();
});
```

- [ ] **Step 2: Run failure**

Run: `pnpm --dir apps/web vitest run tests/i18n.test.tsx tests/workspace-shell.test.tsx`

Expected: FAIL because dictionaries, locale store, and shell are absent.

- [ ] **Step 3: Implement typed dictionaries and the language control**

```ts
export const dictionaries = {
  id: {
    'app.workspace': 'Ruang kerja OwlCity',
    'locale.switch': 'Ganti bahasa',
    'import.title': 'Impor dataset',
    'viewer.unavailable': 'Penampil 3D belum tersedia',
    'status.loading': 'Memuat',
  },
  en: {
    'app.workspace': 'OwlCity workspace',
    'locale.switch': 'Switch language',
    'import.title': 'Import dataset',
    'viewer.unavailable': '3D viewer is unavailable',
    'status.loading': 'Loading',
  },
} as const;

export type Locale = keyof typeof dictionaries;
export type TranslationKey = keyof typeof dictionaries.id;
export const DEFAULT_LOCALE: Locale = 'id';
```

```ts
export function readStoredLocale(): Locale {
  const value = window.localStorage.getItem('owlcity.locale');
  return value === 'en' || value === 'id' ? value : DEFAULT_LOCALE;
}
```

Use a button plus `role="menu"` and `role="menuitemradio"` choices with `aria-checked`. CSS grid names the aside/main/inspector/results regions. Add `:focus-visible { outline: 3px solid var(--focus-ring); outline-offset: 3px; }`; at 960px stack the panels while keeping the viewer region at least 320px tall.

- [ ] **Step 4: Run passing verification**

Run: `pnpm --dir apps/web vitest run tests/i18n.test.tsx tests/workspace-shell.test.tsx && pnpm --dir apps/web typecheck`

Expected: PASS; Indonesian is initial, English survives remount, `html[lang]` changes, and landmarks stay discoverable.

- [ ] **Step 5: Commit**

```bash
git add apps/web/src/i18n/locales.ts apps/web/src/i18n/locale-store.ts apps/web/src/components/workspace-shell.tsx apps/web/tests/i18n.test.tsx apps/web/tests/workspace-shell.test.tsx apps/web/app/layout.tsx apps/web/app/page.tsx apps/web/app/globals.css
git commit -m "feat(web): add persistent bilingual workspace shell" -m "Make Indonesian the initial UI language while preserving accessible English switching and responsive regions."
```

### Task 3: Add Zod/API contracts, upload-inspection-validation-import controls, and job SSE UI

**Files:**
- Create: `apps/web/src/api/schemas.ts`
- Create: `apps/web/src/api/client.ts`
- Create: `apps/web/src/api/jobs.ts`
- Create: `apps/web/src/components/import-panel.tsx`
- Create: `apps/web/src/components/job-status.tsx`
- Create: `apps/web/src/components/error-panel.tsx`
- Create: `apps/web/tests/api-client.test.ts`
- Create: `apps/web/tests/import-panel.test.tsx`
- Create: `apps/web/tests/fixtures/small-city.gml`
- Create: `apps/web/tests/import-flow.spec.ts`
- Modify: `apps/web/app/page.tsx`

**Interfaces:**
- Consumes API plan types `UploadResponse`, `DatasetResponse`, `JobResponse`, and `ApiError` from `packages/shared-types`.
- Produces `type JobEvent = { eventId: string; kind: 'snapshot' | 'progress' | 'terminal'; job: JobResponse }`, `api.upload(file: File): Promise<UploadResponse>`, `api.createDataset(input: { uploadId: string; displayName?: string }): Promise<DatasetResponse>`, `api.requestInspection(datasetId: string): Promise<JobResponse>`, `api.requestValidation(datasetId: string): Promise<JobResponse>`, `api.requestImport(datasetId: string): Promise<JobResponse>`, `api.cancelJob(jobId: string): Promise<JobResponse>`, `api.getObject(datasetId: string, objectId: string): Promise<ObjectDetailResponse>`, and `subscribeJob(jobId: string, onEvent: (event: JobEvent) => void): () => void`.
- `ImportPanel` has explicit upload, inspect, validate, and import actions; import stays disabled until inspection and validation permit it.

- [ ] **Step 1: Write failing schema and browser workflow tests**

Create `apps/web/tests/fixtures/small-city.gml` before the Playwright test refers to it:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<core:CityModel xmlns:core="http://www.opengis.net/citygml/2.0"
  xmlns:gml="http://www.opengis.net/gml"
  xmlns:bldg="http://www.opengis.net/citygml/building/2.0"
  gml:id="small-city">
  <gml:boundedBy>
    <gml:Envelope srsName="urn:ogc:def:crs:EPSG::32748">
      <gml:lowerCorner>430000 9140000 0</gml:lowerCorner>
      <gml:upperCorner>430010 9140010 10</gml:upperCorner>
    </gml:Envelope>
  </gml:boundedBy>
  <core:cityObjectMember>
    <bldg:Building gml:id="small-building-1"/>
  </core:cityObjectMember>
</core:CityModel>
```

```ts
it('rejects snake_case and malformed API data before it reaches state', () => {
  expect(() => DatasetResponseSchema.parse({ dataset_id: 'x' })).toThrow();
  expect(() => JobEventSchema.parse({ eventId: '1', kind: 'progress', job: { jobId: 'x' } })).toThrow();
});
```

```ts
test('uploads, inspects, validates, then imports', async ({ page }) => {
  await page.goto('/');
  await page.getByLabel('Upload CityGML').setInputFiles('tests/fixtures/small-city.gml');
  await page.getByRole('button', { name: 'Inspect dataset' }).click();
  await expect(page.getByText('Inspection complete')).toBeVisible();
  await page.getByRole('button', { name: 'Validate dataset' }).click();
  await expect(page.getByText('Validation passed')).toBeVisible();
  await page.getByRole('button', { name: 'Import dataset' }).click();
  await expect(page.getByText('Database import')).toBeVisible();
});
```

- [ ] **Step 2: Run failure**

Run: `pnpm --dir apps/web vitest run tests/api-client.test.ts tests/import-panel.test.tsx && pnpm --dir apps/web playwright test tests/import-flow.spec.ts`

Expected: FAIL because parser, client, controls, and SSE handling are absent.

- [ ] **Step 3: Implement strict parsing and event subscription**

```ts
export const ApiErrorSchema = z.object({
  code: z.string(), message: z.string(), details: z.record(z.unknown()),
  correlationId: z.string(), nextAction: z.string(),
}).strict();

export const JobResponseSchema = z.object({
  jobId: z.string().uuid(), type: z.enum(['inspect', 'validate', 'import', 'rebuild_tiles', 'export']),
  datasetId: z.string().uuid().nullable(), status: z.enum(['queued', 'running', 'failed', 'cancelled', 'interrupted', 'completed']), progress: z.number().int().min(0).max(100),
  phase: z.string(), message: z.string(), cancellationRequested: z.boolean(),
  retryOfJobId: z.string().uuid().nullable(), createdAt: z.string(), startedAt: z.string().nullable(),
  finishedAt: z.string().nullable(), error: z.object({
    code: z.string(),
    phase: z.string(),
    details: z.record(z.unknown()),
    retryEligible: z.boolean(),
  }).strict().nullable(),
}).strict();

export async function parseResponse<T>(response: Response, schema: z.ZodType<T>): Promise<T> {
  const body: unknown = await response.json();
  if (!response.ok) throw ApiErrorSchema.parse(body);
  return schema.parse(body);
}
```

```ts
export function subscribeJob(jobId: string, onEvent: (event: JobEvent) => void): () => void {
  const source = new EventSource(`/api/v1/jobs/${encodeURIComponent(jobId)}/events`);
  const receive = (kind: JobEvent['kind']) => (event: MessageEvent<string>) => onEvent(JobEventSchema.parse({
    eventId: event.lastEventId,
    kind,
    job: JSON.parse(event.data),
  }));
  source.addEventListener('snapshot', receive('snapshot'));
  source.addEventListener('progress', receive('progress'));
  source.addEventListener('terminal', receive('terminal'));
  return () => source.close();
}
```

Use `FormData` field `file` and never set multipart Content-Type. Announce phase changes through `aria-live="polite"`; label percent as estimate. `ErrorPanel` renders only validated `message`, `code`, `nextAction`, and `correlationId`.

- [ ] **Step 4: Run passing verification**

Run: `pnpm --dir apps/web vitest run tests/api-client.test.ts tests/import-panel.test.tsx && pnpm --dir apps/web playwright test tests/import-flow.spec.ts`

Expected: PASS; malformed/snake_case payloads never enter state, action order is enforced, SSE drives job phase, and cancellation/retry surface actionable errors.

- [ ] **Step 5: Commit**

```bash
git add apps/web/src/api/schemas.ts apps/web/src/api/client.ts apps/web/src/api/jobs.ts apps/web/src/components/import-panel.tsx apps/web/src/components/job-status.tsx apps/web/src/components/error-panel.tsx apps/web/tests/api-client.test.ts apps/web/tests/import-panel.test.tsx apps/web/tests/fixtures/small-city.gml apps/web/tests/import-flow.spec.ts apps/web/app/page.tsx
git commit -m "feat(web): add validated import and job workflow" -m "Drive upload inspection validation import and durable progress through verified camelCase API contracts."
```

### Task 4: Implement real Three.js and 3D Tiles load, pick, highlight, and camera control

**Files:**
- Create: `apps/web/src/state/workspace-store.ts`
- Create: `apps/web/src/viewer/feature-metadata.ts`
- Create: `apps/web/src/viewer/tiles-viewer.ts`
- Create: `apps/web/src/components/city-viewer.tsx`
- Create: `apps/web/tests/feature-metadata.test.ts`
- Create: `apps/web/tests/tiles-viewer.test.ts`
- Modify: `apps/web/app/page.tsx`
- Modify: `apps/web/app/globals.css`

**Interfaces:**
- Produces `TileFeatureMetadata = { datasetId: string; cityobjectId?: string; logicalId?: string; gmlId?: string; objectClass: string; lod?: string }` and `parseTileFeatureMetadata(value: unknown): TileFeatureMetadata | null`.
- Produces `FeaturePicker = { pick(clientX: number, clientY: number): TileFeatureMetadata | null }` and concrete `RaycastFeaturePicker(canvas: HTMLCanvasElement, camera: THREE.Camera, scene: THREE.Scene)`. `TilesViewer` receives an optional picker factory for tests and constructs `RaycastFeaturePicker` in production.
- Produces store actions `setActiveDataset`, `setVisibleDatasets`, `selectObject(datasetId, objectId)`, `setResultObjectIds`, `setHoveredObjectId`, `setComparisonObjectIds`, and `setCamera`.
- Produces `TilesViewer.loadDataset({ datasetId, tilesetUrl }): Promise<void>`, `unloadDataset(datasetId)`, `setSelection(objectIds)`, `setResults(objectIds)`, `focusObject(objectId)`, `resize()`, and `dispose()`.
- Produces `ViewerController = Pick<TilesViewer, 'focusObject'>` and `getViewerController(): ViewerController | null` for the constrained Copilot UI action bridge.
- A valid pick calls `api.getObject(datasetId, objectId)` then `selectObject`; tile metadata is not an object detail.

- [ ] **Step 1: Write failing metadata and separate-highlight tests**

```ts
it('accepts only minimal tile linkage metadata', () => {
  const datasetId = '00000000-0000-0000-0000-000000000001';
  expect(parseTileFeatureMetadata({ datasetId, cityobjectId: '101', gmlId: 'b-101', objectClass: 'Building', lod: '2' }))
    .toEqual({ datasetId, cityobjectId: '101', gmlId: 'b-101', objectClass: 'Building', lod: '2' });
  expect(parseTileFeatureMetadata({ datasetId, cityobjectId: '101', attributes: { owner: 'secret' } })).toBeNull();
});


it('keeps selection separate from result highlighting', () => {
  useWorkspaceStore.getState().selectObject('d1', '101');
  useWorkspaceStore.getState().setResultObjectIds(['102', '103']);
  expect(useWorkspaceStore.getState().selectedObjectIds).toEqual(['101']);
  expect(useWorkspaceStore.getState().resultObjectIds).toEqual(['102', '103']);
});
```

- [ ] **Step 2: Run failure**

Run: `pnpm --dir apps/web vitest run tests/feature-metadata.test.ts tests/tiles-viewer.test.ts`

Expected: FAIL because parser, state store, and renderer are absent.

- [ ] **Step 3: Implement metadata guard and real renderer lifecycle**

```ts
export function parseTileFeatureMetadata(value: unknown): TileFeatureMetadata | null {
  const parsed = z.object({
    datasetId: z.string().uuid(), cityobjectId: z.string().optional(), logicalId: z.string().startsWith('logical:').optional(),
    gmlId: z.string().optional(), objectClass: z.string(), lod: z.string().optional(),
  }).strict().safeParse(value);
  if (!parsed.success || (!parsed.data.cityobjectId && !parsed.data.logicalId)) return null;
  return parsed.data;
}
```

```ts
export interface FeaturePicker {
  pick(clientX: number, clientY: number): TileFeatureMetadata | null;
}

export class RaycastFeaturePicker implements FeaturePicker {
  private readonly raycaster = new THREE.Raycaster();
  private readonly pointer = new THREE.Vector2();

  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly camera: THREE.Camera,
    private readonly scene: THREE.Scene,
  ) {}

  pick(clientX: number, clientY: number): TileFeatureMetadata | null {
    const rect = this.canvas.getBoundingClientRect();
    this.pointer.set(
      ((clientX - rect.left) / rect.width) * 2 - 1,
      -((clientY - rect.top) / rect.height) * 2 + 1,
    );
    this.raycaster.setFromCamera(this.pointer, this.camera);
    for (const hit of this.raycaster.intersectObjects(this.scene.children, true)) {
      const metadata = parseTileFeatureMetadata(hit.object.userData.featureMetadata);
      if (metadata) return metadata;
    }
    return null;
  }
}

export class TilesViewer {
  private readonly scene = new THREE.Scene();
  private readonly camera = new THREE.PerspectiveCamera(60, 1, 0.1, 1_000_000);
  private readonly renderer: THREE.WebGLRenderer;
  private readonly featurePicker: FeaturePicker;

  constructor(
    private readonly container: HTMLElement,
    pickerFactory: (canvas: HTMLCanvasElement, camera: THREE.Camera, scene: THREE.Scene) => FeaturePicker =
      (canvas, camera, scene) => new RaycastFeaturePicker(canvas, camera, scene),
  ) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.container.appendChild(this.renderer.domElement);
    this.featurePicker = pickerFactory(this.renderer.domElement, this.camera, this.scene);
    this.renderer.domElement.addEventListener('pointerup', this.onPointerUp);
  }

  private readonly onPointerUp = async (event: PointerEvent): Promise<void> => {
    const metadata = this.featurePicker.pick(event.clientX, event.clientY);
    const objectId = metadata?.logicalId ?? metadata?.cityobjectId;
    if (!metadata || !objectId) return;
    const detail = await api.getObject(metadata.datasetId, objectId);
    useWorkspaceStore.getState().selectObject(metadata.datasetId, detail.objectId);
  };
}

export type ViewerController = Pick<TilesViewer, 'focusObject'>;
let activeViewerController: ViewerController | null = null;

export function registerViewerController(viewer: TilesViewer): () => void {
  activeViewerController = viewer;
  return () => {
    if (activeViewerController === viewer) activeViewerController = null;
  };
}

export function getViewerController(): ViewerController | null {
  return activeViewerController;
}
```

`ViewerController` is the declared `Pick<TilesViewer, 'focusObject'>`; `CityViewer` calls `registerViewerController(viewer)` after construction and invokes the returned cleanup before `viewer.dispose()`. Create orbit controls, lights, and a `TilesRenderer` for each visible dataset, and load `/api/v1/datasets/{datasetId}/tiles/tileset.json`. When tile content becomes visible, copy only its validated linkage record into `Object3D.userData.featureMetadata`; never copy semantic attributes. Each animation frame calls `tiles.update()`, `controls.update()`, and `this.renderer.render(this.scene, this.camera)`. `dispose()` cancels its frame, removes `this.onPointerUp` and resize listeners, disposes geometries/materials/textures, and removes the canvas. Style selected/result/hover/validation-warning/comparison-A/comparison-B states separately. `ResizeObserver` calls `resize`. Focus uses feature bounds and never automatic-focuses a distinct CRS layer. `tests/tiles-viewer.test.ts` injects a `FeaturePicker` returning a known metadata record and proves one pointer event invokes the API-backed selection transition.

- [ ] **Step 4: Run passing verification**

Run: `pnpm --dir apps/web vitest run tests/feature-metadata.test.ts tests/tiles-viewer.test.ts && pnpm --dir apps/web typecheck`

Expected: PASS; metadata has no full attributes, states have distinct inputs, and renderer cleanup is verified.

- [ ] **Step 5: Commit**

```bash
git add apps/web/src/state/workspace-store.ts apps/web/src/viewer/feature-metadata.ts apps/web/src/viewer/tiles-viewer.ts apps/web/src/components/city-viewer.tsx apps/web/tests/feature-metadata.test.ts apps/web/tests/tiles-viewer.test.ts apps/web/app/page.tsx apps/web/app/globals.css
git commit -m "feat(viewer): load and pick revisioned 3D Tiles" -m "Use Three.js and 3d-tiles-renderer for minimal-metadata picking while semantic details remain API-backed."
```

### Task 5: Add server-side TanStack table, inspector provenance, and bidirectional URL selection

**Files:**
- Create: `apps/web/src/components/object-table.tsx`
- Create: `apps/web/src/components/object-inspector.tsx`
- Create: `apps/web/tests/object-table.test.tsx`
- Create: `apps/web/tests/object-inspector.test.tsx`
- Create: `apps/web/tests/selection-sync.spec.ts`
- Modify: `apps/web/src/api/client.ts`
- Modify: `apps/web/src/components/city-viewer.tsx`
- Modify: `apps/web/app/page.tsx`

**Interfaces:**
- Consumes `GET /datasets/{datasetId}/objects?page={page}&pageSize={pageSize}&sortBy={sortBy}&sortDirection={sortDirection}&objectClass={objectClass}&lod={lod}&q={q}&hasGeometry={hasGeometry}` and detail route.
- Produces `ObjectTable({ datasetId }: { datasetId: string }): JSX.Element`, `ObjectInspector({ datasetId, objectId }: { datasetId: string; objectId: string | null }): JSX.Element`, and selection URL `?datasetId={datasetId}&objectId={objectId}`.
- Produces one transition `selectWorkspaceObject(datasetId: string, objectId: string): Promise<void>`; viewer/table/inspector/history use it.

- [ ] **Step 1: Write failing server-query, provenance, and reverse-sync tests**

```tsx
it('sends sorting to the server rather than filtering loaded rows', async () => {
  render(<ObjectTable datasetId="d1" />);
  await userEvent.click(screen.getByRole('button', { name: 'Sort by GML ID' }));
  expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining('sortBy=gmlId&sortDirection=asc'), expect.anything());
});


it('renders derived provenance and DTETI components', async () => {
  render(<ObjectInspector datasetId="d1" objectId="logical:dteti" />);
  expect(await screen.findByText('Derived')).toBeInTheDocument();
  expect(screen.getByText('dteti-component-01')).toBeInTheDocument();
});
```

```ts
test('tile pick table inspector and URL synchronize both ways', async ({ page }) => {
  await page.goto('/?datasetId=d1&objectId=101');
  await expect(page.getByTestId('row-101')).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByTestId('inspector-object-id')).toHaveText('101');
  await page.getByTestId('tile-feature-102').click();
  await expect(page).toHaveURL(/datasetId=d1&objectId=102/);
  await page.getByTestId('row-101').click();
  await expect(page).toHaveURL(/objectId=101/);
});
```

- [ ] **Step 2: Run failure**

Run: `pnpm --dir apps/web vitest run tests/object-table.test.tsx tests/object-inspector.test.tsx && pnpm --dir apps/web playwright test tests/selection-sync.spec.ts`

Expected: FAIL because table, inspector, URL transition, and reverse selection are absent.

- [ ] **Step 3: Implement manual table and a single selection transition**

```ts
export function writeSelectionUrl(datasetId: string, objectId: string): void {
  const url = new URL(window.location.href);
  url.searchParams.set('datasetId', datasetId);
  url.searchParams.set('objectId', objectId);
  window.history.pushState({}, '', url);
}

export async function selectWorkspaceObject(datasetId: string, objectId: string): Promise<void> {
  const detail = await api.getObject(datasetId, objectId);
  useWorkspaceStore.getState().selectObject(datasetId, detail.objectId);
  writeSelectionUrl(datasetId, detail.objectId);
}
```

Use TanStack `manualPagination: true`, `manualSorting: true`, and controlled filter state. Each row uses `aria-selected`, `data-testid="row-{objectId}"`, and `data-object-id={objectId}` with the public string unchanged; no client-only row filtering occurs. Inspector fetches detail on selected ID, shows original and normalized values together, renders provenance type/method/source/confidence, and makes DTETI component IDs navigable. `popstate` invokes the exact transition with parsed URL values.

- [ ] **Step 4: Run passing verification**

Run: `pnpm --dir apps/web vitest run tests/object-table.test.tsx tests/object-inspector.test.tsx && pnpm --dir apps/web playwright test tests/selection-sync.spec.ts`

Expected: PASS; server-side requests reflect controls, provenance is explicit, reload/history restore selection, and selected vs result highlight are distinct.

- [ ] **Step 5: Commit**

```bash
git add apps/web/src/components/object-table.tsx apps/web/src/components/object-inspector.tsx apps/web/tests/object-table.test.tsx apps/web/tests/object-inspector.test.tsx apps/web/tests/selection-sync.spec.ts apps/web/src/api/client.ts apps/web/src/components/city-viewer.tsx apps/web/app/page.tsx
git commit -m "feat(web): synchronize object table inspector and URL" -m "Use server-side operations and one API-backed selection transition across viewer rows inspector and history."
```

### Task 6: Add Copilot/export presentation plus workspace quality tests

**Files:**
- Create: `apps/web/src/components/copilot-panel.tsx`
- Create: `apps/web/src/components/export-menu.tsx`
- Create: `apps/web/tests/copilot-panel.test.tsx`
- Create: `apps/web/tests/export-menu.test.tsx`
- Create: `apps/web/tests/workspace-accessibility.test.tsx`
- Create: `apps/web/tests/copilot-export.spec.ts`
- Create: `apps/web/tests/workspace-responsive.spec.ts`
- Create: `apps/web/tests/workspace-error.spec.ts`
- Modify: `apps/web/src/api/client.ts`
- Modify: `apps/web/src/components/workspace-shell.tsx`
- Modify: `apps/web/app/page.tsx`
- Modify: `apps/web/app/globals.css`

**Interfaces:**
- Reserves the later owner routes `POST /api/v1/conversations`, `POST /api/v1/conversations/{conversationId}/messages`, `GET /api/v1/conversations/{conversationId}/stream?messageId={messageId}`, `POST /api/v1/exports`, `GET /api/v1/exports/{exportId}`, and `GET /api/v1/exports/{exportId}/download`; this task does not call them.
- Produces presentation ports `CopilotPort.send({ datasetId, locale, content }): Promise<void>` and `ExportPort.create(request): Promise<void>`. The later Ollama/export plan modifies these exact component/client/schema/i18n files to supply network adapters; it must not create parallel `api.ts`, `workspace.tsx`, `copilot.tsx`, or `i18n.ts`.
- Produces `CopilotPanel({ datasetId, locale, port }: { datasetId: string | null; locale: Locale; port: CopilotPort }): JSX.Element` and `ExportMenu({ datasetId, resultObjectIds, selectedObjectIds, port }: { datasetId: string; resultObjectIds: string[]; selectedObjectIds: string[]; port: ExportPort }): JSX.Element`.
- Conversation creation will send `{ locale: 'id' | 'en' }`; message creation will send `{ content, datasetId, locale }`. Export will send `{ datasetId, scope: 'dataset' | 'result' | 'selection', format: 'cityjson' | 'csv' | 'geojson' | 'json' | 'citygml', objectIds: string[], filters: Record<string, unknown> }`.
- Produces `type ExportRequest = { datasetId: string; scope: 'dataset' | 'result' | 'selection'; format: 'cityjson' | 'csv' | 'geojson' | 'json' | 'citygml'; objectIds: string[]; filters: Record<string, unknown> }`, `type ExportResponse = { exportId: string; status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'; format: ExportRequest['format']; scope: ExportRequest['scope']; downloadUrl: string | null; manifestUrl: string | null; error: ApiError | null }`, and `type UiAction = { kind: 'highlight' | 'openTable' | 'zoom'; objectIds: string[] }`.
- Every API region has explicit loading/empty/error state. Distinct CRS visibility renders a non-dismissed localized `role="note"`.

- [ ] **Step 1: Write failing Copilot/export/error/responsive tests**

```tsx
it('passes the active locale and dataset to the Copilot port', async () => {
  const port = { send: vi.fn().mockResolvedValue(undefined) };
  render(<CopilotPanel datasetId="00000000-0000-0000-0000-000000000001" locale="id" port={port} />);
  await userEvent.type(screen.getByRole('textbox', { name: 'Tanya OwlCity' }), 'Ringkas dataset ini');
  await userEvent.click(screen.getByRole('button', { name: 'Kirim pesan' }));
  expect(port.send).toHaveBeenCalledWith({
    datasetId: '00000000-0000-0000-0000-000000000001',
    locale: 'id',
    content: 'Ringkas dataset ini',
  });
});


it('exports current result IDs unchanged', async () => {
  const port = { create: vi.fn().mockResolvedValue(undefined) };
  render(<ExportMenu datasetId="00000000-0000-0000-0000-000000000001" resultObjectIds={['101', '102']} selectedObjectIds={['101']} port={port} />);
  await userEvent.selectOptions(screen.getByLabelText('Cakupan ekspor'), 'result');
  await userEvent.selectOptions(screen.getByLabelText('Format ekspor'), 'geojson');
  await userEvent.click(screen.getByRole('button', { name: 'Buat ekspor' }));
  expect(port.create).toHaveBeenCalledWith(expect.objectContaining({
    datasetId: '00000000-0000-0000-0000-000000000001',
    scope: 'result',
    format: 'geojson',
    objectIds: ['101', '102'],
    filters: {},
  }));
});
```

```ts
test('small screens retain controls and explain 3D availability', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Ganti bahasa' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Penampil 3D' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Buat ekspor' })).toBeVisible();
});
```

- [ ] **Step 2: Run failure**

Run: `pnpm --dir apps/web vitest run tests/copilot-panel.test.tsx tests/export-menu.test.tsx tests/workspace-accessibility.test.tsx && pnpm --dir apps/web playwright test tests/copilot-export.spec.ts tests/workspace-responsive.spec.ts tests/workspace-error.spec.ts`

Expected: FAIL because the Copilot/export surfaces and assembled quality states are absent.

- [ ] **Step 3: Implement presentation-only ports and explicit state surfaces**

```ts
export interface CopilotPort {
  send(input: { datasetId: string; locale: Locale; content: string }): Promise<void>;
}

export interface ExportPort {
  create(input: ExportRequest): Promise<void>;
}

export function applyUiAction(action: UiAction): void {
  if (action.kind === 'highlight') useWorkspaceStore.getState().setResultObjectIds(action.objectIds);
  if (action.kind === 'openTable') document.getElementById('objects-table')?.scrollIntoView({ behavior: 'smooth' });
  if (action.kind === 'zoom' && action.objectIds.length === 1) getViewerController()?.focusObject(action.objectIds[0]);
}
```

```tsx
export function RegionState({ kind, text }: { kind: 'loading' | 'empty' | 'error'; text: string }): JSX.Element {
  if (kind === 'error') return <div role="alert">{text}</div>;
  return <div role="status" aria-live="polite">{text}</div>;
}
```

The initial `WorkspaceShell` supplies disabled ports that return localized `COPILOT_NOT_WIRED` and `EXPORT_NOT_WIRED` presentation states; there is no speculative fetch or invented route response. Copilot owns the message/tool/provenance layout but does not yet open a conversation. Export owns the scope/format/result/selection controls but does not yet create a job. The later Ollama/export plan replaces those ports in `apps/web/src/api/client.ts`, modifies these exact two components to render validated streaming/status data, and polls an export by its `exportId` before enabling its nullable `downloadUrl`. Both components apply only validated `highlight`, `openTable`, and `zoom`; they never show raw SQL. Apply `aria-busy`, `role="alert"`, visible retry when API allows it, CRS warning, `@media (max-width: 960px)` stacking, and reduced-motion CSS.

- [ ] **Step 4: Run the complete quality gate**

Run: `pnpm --dir apps/web lint && pnpm --dir apps/web typecheck && pnpm --dir apps/web vitest run && pnpm --dir apps/web playwright test`

Expected: PASS; keyboard focus is visible, errors include correlation ID/next action, narrow layout retains core controls, Copilot/export ports receive locale and string IDs, and no backend route is claimed before the later owner wires it.

- [ ] **Step 5: Commit**

```bash
git add apps/web/src/components/copilot-panel.tsx apps/web/src/components/export-menu.tsx apps/web/src/components/workspace-shell.tsx apps/web/src/api/client.ts apps/web/app/page.tsx apps/web/app/globals.css apps/web/tests/copilot-panel.test.tsx apps/web/tests/export-menu.test.tsx apps/web/tests/workspace-accessibility.test.tsx apps/web/tests/copilot-export.spec.ts apps/web/tests/workspace-responsive.spec.ts apps/web/tests/workspace-error.spec.ts
git commit -m "feat(web): add grounded Copilot exports and quality states" -m "Present locale-aware Copilot/export results and prove loading errors focus and narrow layouts without moving authority into the browser."
```

## Review checklist

- Web consumes the API plan's camelCase source and contains no Python snake_case wire fields.
- Three.js plus 3d-tiles-renderer load real API-supplied tiles, pick minimal metadata, release resources, and obtain semantic detail through API.
- Table uses server-side pagination/sort/filter; viewer/table/inspector/history use one selection transition.
- Dictionaries cover app-owned visible and accessible text; source values/machine formats remain unchanged.
- Copilot/export remain presentation skeletons with typed ports; the later plan modifies the exact same files to add validated backend adapters.
- Vitest and Playwright prove import SSE, selection sync, provenance, locale persistence, loading/error/empty state, keyboard focus, reduced motion, responsive layout, coordinate-context warning, Copilot, and exports.

## Execution handoff

Plan complete and saved to `docs/superpowers/plans/2026-07-29-owlcity-web-viewer-i18n.md`. Execute with Subagent-Driven development: one implementing agent and one independent web/accessibility reviewer per checked task.
