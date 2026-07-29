# OwlCity Data Import and Identity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Safely inspect/import immutable CityGML and prove source-to-tile identity, including derived DTETI grouping.

**Architecture:** The worker streams source inspection, invokes generated `citydb import citygml` configuration, introspects runtime schema before indexing, and emits minimal feature metadata. Source files remain unchanged.

**Tech Stack:** Python 3.12, defused XML streaming, Pydantic, official citydb-tool, PostgreSQL/PostGIS, pytest.

## Global Constraints

- Use `citydb import citygml --preview` for no-write tool validation; duplicate source `gml:id` values are rejected before tool invocation.
- Preserve EPSG:32748/EPSG:32749 and every source `gml:id`; never invent 3DCityDB table names.
- DTETI is one derived app logical building, never a rewritten source Building.

---

## File map

- Create: `apps/worker/worker/inspection.py`, `apps/worker/worker/importer.py`, `apps/worker/worker/identity.py`, `apps/worker/tests/test_inspection.py`, `apps/worker/tests/test_importer.py`, `apps/worker/tests/test_dteti_grouping.py`, `apps/worker/tests/test_feature_metadata.py`.

### Task 1: Stream inspection and reject unsafe input

**Files:** Create `inspection.py` and `test_inspection.py`.

**Interfaces:**
- Produces: `Inspection(format: str, crs: str, building_count: int, gml_ids: list[str], findings: list[str])`; `inspect_citygml(path: Path) -> Inspection`.

- [ ] **Step 1: Write failing tests**

```python
def test_lod2_has_expected_identity_facts():
    result = inspect_citygml(Path('data/citygml/lod2_AS_18_A.gml'))
    assert result.crs == 'EPSG:32748' and result.building_count == 900
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/worker/tests/test_inspection.py::test_lod2_has_expected_identity_facts -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement minimal streaming parser**

```python
def inspect_citygml(path: Path) -> Inspection:
    for _, node in iterparse(path, events=('end',)):
        # count Building, collect gml:id, read envelope CRS, then node.clear()
        node.clear()
```

- [ ] **Step 4: Run passing test**

Run: `pytest apps/worker/tests/test_inspection.py -v`
Expected: PASS, including duplicate-ID and external-entity rejection cases.

- [ ] **Step 5: Commit**

```bash
git add apps/worker/worker/inspection.py apps/worker/tests/test_inspection.py
git commit -m "feat(import): stream CityGML inspection safely" -m "Prove LoD2 CRS and 900-building baseline without loading source into memory."
```

### Task 2: Model DTETI and tile metadata

**Files:** Create `identity.py`, `test_dteti_grouping.py`, `test_feature_metadata.py`.

**Interfaces:**
- Produces: `LogicalBuilding(id: str, name: str, component_gml_ids: tuple[str,...], provenance: dict[str,object])`; `group_dteti(inspection: Inspection) -> LogicalBuilding`; `FeatureMetadata(dataset_id: str, cityobject_id: int | None, logical_id: str | None, gml_id: str | None, object_class: str, lod: str)`.

- [ ] **Step 1: Write failing tests**

```python
def test_dteti_is_single_derived_group():
    logical = group_dteti(inspect_citygml(Path('data/citygml/lod3_DTETI1.gml')))
    assert logical.name == 'DTETI' and logical.provenance['type'] == 'derived'
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/worker/tests/test_dteti_grouping.py apps/worker/tests/test_feature_metadata.py -v`
Expected: FAIL with missing `group_dteti`.

- [ ] **Step 3: Implement exact mapping**

```python
def group_dteti(inspection: Inspection) -> LogicalBuilding:
    return LogicalBuilding('dteti', 'DTETI', tuple(inspection.gml_ids),
      {'type':'derived','method':'dteti_generic_cityobject_group_v1','source':inspection.gml_ids})
```

- [ ] **Step 4: Run passing tests**

Run: `pytest apps/worker/tests/test_dteti_grouping.py apps/worker/tests/test_feature_metadata.py -v`
Expected: PASS; source component IDs remain present.

- [ ] **Step 5: Commit**

```bash
git add apps/worker/worker/identity.py apps/worker/tests/test_dteti_grouping.py apps/worker/tests/test_feature_metadata.py
git commit -m "feat(identity): preserve DTETI component provenance" -m "Represent DTETI as one derived logical building without altering GenericCityObject source identity."
```

### Task 3: Invoke citydb-tool through a generated command contract

**Files:** Create `importer.py` and `test_importer.py`.

**Interfaces:**
- Consumes: `Inspection` from `inspect_citygml(path: Path) -> Inspection`.
- Produces: `ImportCommand(argv: tuple[str,...], config_path: Path)`; `build_import_command(source: Path, config_path: Path, preview: bool) -> ImportCommand`.

- [ ] **Step 1: Write failing command test**

```python
def test_preview_import_has_no_browser_supplied_arguments(tmp_path):
    command = build_import_command(Path('data/citygml/lod2_AS_18_A.gml'), tmp_path / 'tool.yml', True)
    assert command.argv[:3] == ('citydb', 'import', 'citygml') and '--preview' in command.argv
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/worker/tests/test_importer.py -v`
Expected: FAIL with missing `build_import_command`.

- [ ] **Step 3: Implement fixed argument construction**

```python
def build_import_command(source: Path, config_path: Path, preview: bool) -> ImportCommand:
    argv = ['citydb', 'import', 'citygml', '--config', str(config_path), str(source)]
    if preview: argv.append('--preview')
    return ImportCommand(tuple(argv), config_path)
```

- [ ] **Step 4: Run passing test**

Run: `pytest apps/worker/tests/test_importer.py -v`
Expected: PASS for preview/non-preview and rejection of duplicate source IDs before command construction.

- [ ] **Step 5: Commit**

```bash
git add apps/worker/worker/importer.py apps/worker/tests/test_importer.py
git commit -m "feat(import): constrain citydb-tool invocation" -m "Generate the verified official import command without accepting browser shell fragments."
```
