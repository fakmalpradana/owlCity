# OwlCity Web Viewer and I18N Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver a Bahasa Indonesia-default, English-switchable workspace whose viewer/table/inspector/URL selection is synchronized.

**Architecture:** Next.js holds only rendering and interaction state, calls typed API routes, and loads minimal 3D feature metadata. Full records come from object endpoints after a pick.

**Tech Stack:** Next.js, TypeScript, React, Three.js, TanStack Query/Table, Zustand, Zod, Playwright, Vitest.

## Global Constraints

- All visible UI text uses translation keys; source CityGML values and machine export fields remain unchanged.
- Indonesian is default; saved conversation locale persists; desktop 3D is primary.
- Never store complete semantic records as viewer authority or call database tables from the client.
- Pin Next.js `>=15,<16`, React `>=19,<20`, TypeScript `>=5.7,<6`, Three.js `>=0.170,<1`, Zustand `>=5,<6`, Zod `>=3.24,<4`, TanStack Query/Table `>=5,<6`, Vitest `>=3,<4`, and Playwright `>=1.50,<2` in lockfiles.

---

## File map

- Create: `apps/web/app/page.tsx`, `apps/web/src/i18n.ts`, `apps/web/src/viewer-state.ts`, `apps/web/src/api.ts`, `apps/web/src/components/workspace.tsx`, `apps/web/tests/i18n.test.ts`, `apps/web/tests/selection.spec.ts`.

### Task 1: Implement locale contract

**Files:** Create `i18n.ts`, `i18n.test.ts`, `page.tsx`.

**Interfaces:**
- Produces: `Locale = 'id' | 'en'`; `translate(locale: Locale, key: string): string`; `DEFAULT_LOCALE: Locale = 'id'`.

- [ ] **Step 1: Write failing test**

```ts
it('defaults to Indonesian and translates import', () => {
  expect(DEFAULT_LOCALE).toBe('id'); expect(translate('id', 'import.title')).toBe('Impor dataset');
});
```

- [ ] **Step 2: Run failure**

Run: `pnpm --dir apps/web vitest run tests/i18n.test.ts`
Expected: FAIL with cannot resolve `src/i18n`.

- [ ] **Step 3: Implement minimal dictionary**

```ts
export type Locale = 'id' | 'en'; export const DEFAULT_LOCALE: Locale = 'id';
export const translate = (locale: Locale, key: string) => dictionaries[locale][key] ?? key;
```

- [ ] **Step 4: Run passing test**

Run: `pnpm --dir apps/web vitest run tests/i18n.test.ts`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add apps/web/app/page.tsx apps/web/src/i18n.ts apps/web/tests/i18n.test.ts
git commit -m "feat(web): add Indonesian-default translation contract" -m "Keep UI labels localized while retaining source attribute values unchanged."
```

### Task 2: Synchronize pick, table, inspector, and URL

**Files:** Create `viewer-state.ts`, `api.ts`, `workspace.tsx`, `selection.spec.ts`.

**Interfaces:**
- Consumes: `GET /api/v1/datasets/{datasetId}/objects/{cityobjectId}` returning `QueryResult`-compatible object data.
- Produces: `selectObject(datasetId: string, objectId: number): void`; `ViewerState { activeDatasetId: string | null; selectedObjectIds: number[]; resultObjectIds: number[] }`.

- [ ] **Step 1: Write failing browser test**

```ts
test('tile pick selects matching row and writes URL', async ({ page }) => {
  await page.getByTestId('feature-101').click();
  await expect(page.getByTestId('row-101')).toHaveAttribute('aria-selected', 'true');
  await expect(page).toHaveURL(/objectId=101/);
});
```

- [ ] **Step 2: Run failure**

Run: `pnpm --dir apps/web playwright test tests/selection.spec.ts`
Expected: FAIL because workspace/test IDs are absent.

- [ ] **Step 3: Implement minimal state transition**

```ts
export const selectObject = (datasetId: string, objectId: number) =>
  useViewerStore.setState({ activeDatasetId: datasetId, selectedObjectIds: [objectId] });
```

- [ ] **Step 4: Run passing browser test**

Run: `pnpm --dir apps/web playwright test tests/selection.spec.ts`
Expected: PASS; table click must exercise the reverse transition in the same test file.

- [ ] **Step 5: Commit**

```bash
git add apps/web/src apps/web/tests/selection.spec.ts
git commit -m "feat(viewer): synchronize feature selection surfaces" -m "Resolve stable tile metadata through the API and persist shared selection in the URL."
```
