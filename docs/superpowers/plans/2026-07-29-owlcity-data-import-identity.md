# OwlCity Data Import, Identity, and Visual Cache Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Safely inspect/import CityGML and CityJSON, persist the source-to-3DCityDB identity chain including DTETI, and generate an honest rebuildable CityJSON→GLB→3D Tiles 1.1 cache.

**Architecture:** Uploads and archives are streamed to generated paths; XML and JSON inspection is incremental and produces bounded typed findings. The official `citydb` executable receives fixed argv and a generated server-side config. Runtime `information_schema` discovery resolves capabilities without hard-coded 3DCityDB table names. A two-pass, disk-backed CityJSON parser triangulates one building at a time, writes one valid GLB per public building identity, and publishes a shallow revisioned 3D Tiles 1.1 tileset atomically.

**Tech Stack:** Python 3.12, Pydantic v2, lxml/defused XML rules, ijson, SQLAlchemy/Psycopg, official citydb-tool 1.3.2, NumPy, mapbox-earcut, pytest.

## Global Constraints

- Original files under `data/citygml/` are immutable, ignored inputs. Never rewrite, move, normalize, or commit them.
- LoD2 is expected to inspect as 900 `Building` objects in EPSG:32748. DTETI remains EPSG:32749 source `GenericCityObject` components and exactly one derived `logical:dteti`.
- Stream potentially large input/output. Do not use `ZipFile.read`, `ZipFile.writestr` for production extraction, `Path.read_bytes`, `Path.write_bytes`, `json.load` on an unbounded source, or whole-document XML trees.
- XML parsing disables DTD loading, entity resolution, and network access. Duplicate source identifiers are rejected before import.
- Every path is generated server-side and verified with `Path.is_relative_to` after `resolve`.
- Never invent a 3DCityDB core table name. Discover non-system schemas/tables/columns through `information_schema`, then select an unambiguous verified capability.
- Browser strings cannot become database identifiers, shell fragments, SQL filters, file paths, timeouts, or row limits.
- Execute without a shell. Official argv order is:
  - preview: `citydb --config-file CONFIG import citygml SOURCE --preview`
  - import: `citydb --config-file CONFIG import citygml SOURCE`
  - export: `citydb --config-file CONFIG export citygml|cityjson --output OUTPUT --filter FILTER`
- A standards artifact is not complete until citydb-tool or a format parser accepts the non-empty output. A GLB/tileset wrapper alone is not a visual pipeline.

---

## File map and published interfaces

| File | Responsibility |
| --- | --- |
| `apps/api/app/upload_security.py` | API-consumable streamed upload primitive and format sniffing. |
| `apps/worker/worker/archive.py` | Safe streamed ZIP extraction. |
| `apps/worker/worker/inspection.py`, `validation.py` | Typed incremental CityGML/CityJSON inspection and finding codes. |
| `apps/worker/worker/citydb_schema.py` | `(schema,table)` metadata discovery and capability selection. |
| `apps/worker/worker/citydb_tool.py` | Config writer, fixed commands, bounded subprocess adapter, CQL2 filter. |
| `apps/worker/worker/import_contracts.py`, `import_repository.py`, `import_job.py` | Exact persistence protocols and idempotent import phases. |
| `apps/worker/worker/indexing.py`, `statistics.py`, `dteti.py` | Mapping, counts, logical grouping, provenance persistence. |
| `apps/worker/worker/cityjson_intermediate.py` | Official CityJSON intermediate export and parse check. |
| `apps/worker/worker/cityjson_mesh.py`, `glb.py` | Disk-backed streaming semantic triangulation and valid GLB 2.0 output. |
| `apps/worker/worker/tiles.py` | 3D Tiles 1.1 shallow grouping, revision publication, invalidation. |
| `apps/worker/tests/fixtures.py` | Every byte/path/archive fixture helper referenced below. |

## Typed inspection and persistence contracts

```python
FindingSeverity = Literal['info', 'warning', 'error']
FindingCode = Literal[
    'ARCHIVE_PATH_UNSAFE', 'ARCHIVE_SYMLINK', 'ARCHIVE_ENTRY_LIMIT',
    'ARCHIVE_SIZE_LIMIT', 'ARCHIVE_RATIO_LIMIT', 'ARCHIVE_MEMBER_UNSUPPORTED',
    'UPLOAD_SIZE_LIMIT', 'CONTENT_TYPE_MISMATCH', 'XML_ENTITY_FORBIDDEN',
    'XML_MALFORMED', 'JSON_MALFORMED', 'CITYGML_NAMESPACE_MISSING',
    'CITYGML_VERSION_UNSUPPORTED', 'CITYJSON_VERSION_UNSUPPORTED',
    'CRS_MISSING', 'CRS_UNSUPPORTED', 'ADE_UNSUPPORTED',
    'GML_ID_MISSING', 'GML_ID_DUPLICATE', 'ENVELOPE_INVALID',
    'ENVELOPE_MISMATCH', 'GEOMETRY_EMPTY', 'RING_INVALID',
    'COORDINATE_IMPLAUSIBLE',
]


class Finding(BaseModel):
    code: FindingCode
    severity: FindingSeverity
    message: str
    details: dict[str, object] = Field(default_factory=dict)


class InspectionReport(BaseModel):
    format: Literal['citygml', 'cityjson']
    version: str | None
    namespaces: dict[str, str]
    ade_namespaces: list[str]
    crs: list[str]
    byte_count: int
    identifier_count: int
    missing_identifier_count: int
    duplicate_identifiers: list[str]
    object_counts: dict[str, int]
    lod_counts: dict[str, int]
    envelope: list[float] | None
    coordinate_bounds: list[float] | None
    geometry_count: int
    empty_geometry_count: int
    findings: list[Finding]
```

Repository records and protocols are frozen in Task 4. All public object IDs are strings: database IDs serialize as decimal strings; logical IDs begin `logical:`.

### Task 1: Define fixtures, stream uploads, and safely extract archives

**Files:**
- Create: `apps/api/app/upload_security.py`
- Create: `apps/worker/worker/archive.py`
- Create: `apps/worker/tests/fixtures.py`
- Create: `apps/worker/tests/test_upload_archive.py`

**Interfaces:**
- Produces `UploadLimits(max_bytes: int = 512 * 1024 * 1024, chunk_size: int = 1024 * 1024)`.
- Produces `StoredUpload(path: Path, byte_count: int, checksum_sha256: str, detected_format: Literal['citygml','cityjson','zip'], detected_content_type: str)`.
- Produces `stream_upload(source: BinaryIO, destination_root: Path, original_filename: str, declared_content_type: str, limits: UploadLimits) -> StoredUpload`.
- Produces `ArchiveLimits(max_entries: int = 128, max_total_uncompressed_bytes: int = 768 * 1024 * 1024, max_member_uncompressed_bytes: int = 512 * 1024 * 1024, max_ratio: float = 100.0, chunk_size: int = 1024 * 1024)`.
- Produces `extract_zip(source: Path, extraction_root: Path, limits: ArchiveLimits) -> tuple[Path, ...]`.
- Produces test helpers `citygml_bytes`, `cityjson_bytes`, `zip_bytes`, `zip_with_symlink`, and `write_fixture`; each returns bytes or a generated test path and never touches sample data.

- [ ] **Step 1: Write failing stream/safety tests using only defined helpers**

```python
def test_upload_streams_to_generated_name_and_hashes(tmp_path: Path) -> None:
    payload = citygml_bytes(ids=('b-1',), crs='EPSG:32748')
    stored = stream_upload(BytesIO(payload), tmp_path, 'client-name.gml',
                           'application/gml+xml', UploadLimits(max_bytes=4096, chunk_size=17))
    assert stored.path.parent == tmp_path.resolve()
    assert stored.path.name != 'client-name.gml'
    assert stored.byte_count == len(payload)
    assert stored.checksum_sha256 == hashlib.sha256(payload).hexdigest()


@pytest.mark.parametrize('member', ('/absolute.gml', '../../outside.gml',
                                    'safe/../../../outside.gml', 'C:\\outside.gml'))
def test_archive_rejects_absolute_and_traversal_members(tmp_path: Path, member: str) -> None:
    archive = write_fixture(tmp_path, 'unsafe.zip', zip_bytes({member: b'<CityModel/>'}))
    with pytest.raises(ArchiveRejected) as error:
        extract_zip(archive, tmp_path / 'out', ArchiveLimits())
    assert error.value.code == 'ARCHIVE_PATH_UNSAFE'


def test_archive_permits_safe_directory_and_empty_file(tmp_path: Path) -> None:
    archive = write_fixture(tmp_path, 'safe.zip',
                            zip_bytes({'nested/': None, 'nested/empty.gml': b''}))
    extracted = extract_zip(archive, tmp_path / 'out', ArchiveLimits())
    assert extracted == ((tmp_path / 'out/nested/empty.gml').resolve(),)
```

`zip_bytes` accepts `dict[str, bytes | None]`; `None` writes a directory `ZipInfo` in tests. Production code never uses this helper.

- [ ] **Step 2: Run failure**

Run: `pytest apps/worker/tests/test_upload_archive.py -v`

Expected: FAIL with missing fixture/upload/archive modules.

- [ ] **Step 3: Implement chunked upload and archive member copying**

`stream_upload` writes first to `{destination_root}/{uuid4()}.part`, updates SHA-256 for each bounded chunk, retains at most 64 KiB for sniffing, scans XML bytes with an overlap window for case-insensitive `<!DOCTYPE` or `<!ENTITY`, fsyncs, then renames to `{uuid}.{gml|json|zip}`. On any exception it unlinks only that generated `.part` file. Extension and detected format must agree.

Archive path validation is exact:

```python
def resolve_member(root: Path, name: str) -> Path:
    if not name or any(ord(character) < 32 or ord(character) == 127 for character in name):
        raise ArchiveRejected('ARCHIVE_PATH_UNSAFE')
    posix = PurePosixPath(name.replace('\\', '/'))
    windows = PureWindowsPath(name)
    if posix.is_absolute() or windows.is_absolute() or windows.drive or '..' in posix.parts:
        raise ArchiveRejected('ARCHIVE_PATH_UNSAFE')
    candidate = (root.resolve() / Path(*posix.parts)).resolve()
    if not candidate.is_relative_to(root.resolve()):
        raise ArchiveRejected('ARCHIVE_PATH_UNSAFE')
    return candidate
```

Reject symlinks with `stat.S_ISLNK(info.external_attr >> 16)`, reject non-directory special modes, count directory entries toward `max_entries`, allow safe directories and zero-byte regular files, and preflight declared member/total sizes and `file_size / max(compress_size, 1)`. During extraction wrap `archive.open(info)` in a `LimitedReader` and call:

```python
with archive.open(info, 'r') as source_stream, target.open('xb') as target_stream:
    shutil.copyfileobj(
        LimitedReader(source_stream, limits.max_member_uncompressed_bytes),
        target_stream,
        length=limits.chunk_size,
    )
```

After copying, verify actual bytes equal `ZipInfo.file_size`. Return only supported regular input paths in archive order; reject an archive with no supported member. Never call `ZipFile.read`.

- [ ] **Step 4: Run passing security checks**

Run: `pytest apps/worker/tests/test_upload_archive.py -v && ruff check apps/api/app/upload_security.py apps/worker/worker/archive.py apps/worker/tests/fixtures.py`

Expected: PASS for chunk boundaries, source-size ceiling, type mismatch, entity declaration, absolute/traversal/drive paths, symlink/special files, entry/size/ratio ceilings, declared-size mismatch, safe directory, and empty safe file.

- [ ] **Step 5: Commit**

```bash
git add apps/api/app/upload_security.py apps/worker/worker/archive.py apps/worker/tests/fixtures.py apps/worker/tests/test_upload_archive.py
git commit -m "feat(import): stream uploads and reject unsafe archives" -m "Use generated paths, bounded copyfileobj extraction, canonical containment, and explicit ZIP entry size ratio and symlink checks."
```

### Task 2: Incrementally inspect and validate CityGML and CityJSON

**Files:**
- Create: `apps/worker/worker/inspection.py`
- Create: `apps/worker/worker/validation.py`
- Create: `apps/worker/tests/test_inspection_validation.py`
- Modify: `apps/worker/tests/fixtures.py`

**Interfaces:**
- Produces `InspectionLimits(max_json_bytes: int = 512 * 1024 * 1024, max_identifier_samples: int = 100, max_coordinate_abs: float = 100_000_000.0)`.
- Produces `inspect_citygml(path: Path, limits: InspectionLimits) -> InspectionReport`.
- Produces `inspect_cityjson(path: Path, limits: InspectionLimits) -> InspectionReport`.
- Produces `inspect_city_model(path: Path, format: Literal['citygml','cityjson'], limits: InspectionLimits) -> InspectionReport`.
- Produces `validate_inspection(report: InspectionReport, supported_crs: frozenset[str] = frozenset({'EPSG:32748','EPSG:32749'})) -> tuple[Finding, ...]`.
- Produces streaming `SourceObject(gml_id: str, object_class: str, lod: str | None, display_name: str | None, has_geometry: bool, bounding_box: tuple[float, ...] | None)` and `iter_source_objects(path: Path, format: Literal['citygml','cityjson']) -> Iterator[SourceObject]`.

- [ ] **Step 1: Write failing typed findings and sample-fact tests**

```python
def test_citygml_inspection_reports_crs_ids_lod_and_no_tree(tmp_path: Path) -> None:
    source = write_fixture(tmp_path, 'two.gml',
        citygml_bytes(ids=('b-1', 'b-2'), crs='EPSG:32748', lod='2'))
    report = inspect_citygml(source, InspectionLimits())
    assert report.format == 'citygml'
    assert report.crs == ['EPSG:32748']
    assert report.object_counts == {'Building': 2}
    assert report.lod_counts == {'2': 2}
    assert report.identifier_count == 2


def test_validation_codes_duplicate_missing_ade_envelope_and_geometry(tmp_path: Path) -> None:
    source = write_fixture(tmp_path, 'invalid.gml',
        citygml_bytes(ids=('same', 'same', None), crs=None, ade_namespace='urn:unsafe:ade',
                      invalid_envelope=True, empty_geometry=True))
    codes = {item.code for item in validate_inspection(inspect_citygml(source, InspectionLimits()))}
    assert {'CRS_MISSING', 'ADE_UNSUPPORTED', 'GML_ID_DUPLICATE',
            'GML_ID_MISSING', 'ENVELOPE_INVALID', 'GEOMETRY_EMPTY'} <= codes


def test_cityjson_is_size_bounded_and_streamed(tmp_path: Path) -> None:
    source = write_fixture(tmp_path, 'city.json',
                           cityjson_bytes(ids=('a', 'b'), crs='EPSG:32749'))
    report = inspect_cityjson(source, InspectionLimits(max_json_bytes=4096))
    assert report.object_counts['Building'] == 2
    assert report.crs == ['EPSG:32749']
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/worker/tests/test_inspection_validation.py -v`

Expected: FAIL because inspection and validation functions do not exist.

- [ ] **Step 3: Implement bounded parsers and exact validation rules**

Before `lxml.etree.iterparse`, scan binary chunks with a 32-byte overlap and fail `XML_ENTITY_FORBIDDEN` on `<!DOCTYPE` or `<!ENTITY`. Use:

```python
events = etree.iterparse(
    str(path),
    events=('start', 'end', 'start-ns'),
    resolve_entities=False,
    load_dtd=False,
    no_network=True,
    huge_tree=False,
)
```

Track namespace URI/version, every `srsName`, feature-depth state for `Building` and `GenericCityObject`, Clark-notation `gml:id`, geometry descendants, LoD names, envelope corners, `pos`/`posList` coordinate bounds, and ring closure/minimum four positions. Clear each ended element and delete previous siblings. Store at most `max_identifier_samples` duplicate values, never full elements. Map parse errors to `XML_MALFORMED`.

CityJSON uses `ijson.parse(BoundedReader(file, max_json_bytes))`; count `CityObjects.<id>.type`, geometry LoD, `metadata.referenceSystem`, extent, and streamed vertices without retaining the `CityObjects` map or vertex array. Map bounds/JSON failures to `JSON_MALFORMED` or `UPLOAD_SIZE_LIMIT`.

Validation is deterministic:

- no supported core CityGML namespace → `CITYGML_NAMESPACE_MISSING`;
- version outside CityGML `1.0|2.0|3.0` or CityJSON `1.0|1.1|2.0` → version code;
- missing/unsupported CRS → `CRS_MISSING`/`CRS_UNSUPPORTED`;
- namespace outside the GML/core/building/generic/appearance/xlink allowlist → `ADE_UNSUPPORTED`;
- any duplicate or missing feature ID → error;
- lower corner dimension mismatch, lower greater than upper, or coordinate outside declared envelope tolerance `0.01` → envelope code;
- feature with no geometry → `GEOMETRY_EMPTY`;
- ring not closed or fewer than four positions → `RING_INVALID`;
- non-finite coordinate, absolute coordinate above limit, or UTM easting outside `100_000..1_000_000` for EPSG:32748/32749 → `COORDINATE_IMPLAUSIBLE`.

- [ ] **Step 4: Run passing checks including immutable samples**

Run: `pytest apps/worker/tests/test_inspection_validation.py -v && PYTHONPATH=apps/worker python -m worker.inspection data/citygml/lod2_AS_18_A.gml data/citygml/lod3_DTETI1.gml`

Expected: PASS; CLI prints JSON reports, LoD2 reports EPSG:32748 and 900 Buildings, DTETI reports EPSG:32749 GenericCityObjects, and source checksums before/after are unchanged.

- [ ] **Step 5: Commit**

```bash
git add apps/worker/worker/inspection.py apps/worker/worker/validation.py apps/worker/tests/fixtures.py apps/worker/tests/test_inspection_validation.py
git commit -m "feat(import): inspect and validate city models incrementally" -m "Produce bounded typed findings for XML JSON identifiers CRS namespaces envelopes geometry rings and coordinates without materializing large source documents."
```

### Task 3: Discover 3DCityDB capabilities and build fixed official commands

**Files:**
- Create: `apps/worker/worker/citydb_schema.py`
- Create: `apps/worker/worker/citydb_tool.py`
- Create: `apps/worker/tests/test_citydb_schema_tool.py`

**Interfaces:**
- Produces `CityDbTable(schema_name: str, table_name: str, columns: frozenset[str])`.
- Produces `CityDbSchema(tables: Mapping[tuple[str, str], CityDbTable])`; keys are exactly `(schema_name, table_name)`.
- Produces `discover_citydb_schema(connection: Connection) -> CityDbSchema`.
- Produces `CityObjectCapability(table: CityDbTable, database_id_column: str, source_id_column: str)`.
- Produces `select_cityobject_capability(schema: CityDbSchema) -> CityObjectCapability`; it chooses one table containing verified case-insensitive `id` and `objectid` columns or fails unavailable/ambiguous.
- Produces `CityDbConnection(host: str, port: int, database: str, schema: str, user: str, password: SecretStr)`.
- Produces `write_citydb_config(config_path: Path, connection: CityDbConnection) -> Path`.
- Produces `CityDbCommand(argv: tuple[str, ...], environment: dict[str, str], expected_output: Path | None)`.
- Produces `build_import_command(config: Path, source: Path, preview: bool) -> CityDbCommand`, `build_export_command(format: Literal['citygml','cityjson'], config: Path, output: Path, cql2_filter: str | None) -> CityDbCommand`, and `run_citydb(command: CityDbCommand, timeout_s: int, cancellation_requested: Callable[[], bool]) -> CityDbRunResult`.

- [ ] **Step 1: Write failing discovery and exact-argv tests**

```python
def test_schema_is_keyed_by_schema_and_table_and_ignores_system_relations(connection) -> None:
    schema = discover_citydb_schema(connection)
    assert all(isinstance(key, tuple) and len(key) == 2 for key in schema.tables)
    assert all(key[0] not in {'app', 'information_schema', 'pg_catalog'}
               and not key[0].startswith('pg_') for key in schema.tables)


def test_official_command_order_is_fixed(tmp_path: Path) -> None:
    config, source, output = tmp_path / 'citydb.json', tmp_path / 'source.gml', tmp_path / 'out.city.json'
    assert build_import_command(config, source, True).argv == (
        'citydb', '--config-file', str(config), 'import', 'citygml', str(source), '--preview')
    assert build_export_command('cityjson', config, output, "core:objectId = 'b-1'").argv == (
        'citydb', '--config-file', str(config), 'export', 'cityjson',
        '--output', str(output), '--filter', "core:objectId = 'b-1'")
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/worker/tests/test_citydb_schema_tool.py -v`

Expected: FAIL because discovery/config/commands are absent.

- [ ] **Step 3: Implement metadata discovery, capability selection, and subprocess safety**

Discovery executes one bound metadata query:

```sql
SELECT table_schema, table_name, column_name
FROM information_schema.columns
WHERE table_schema <> ALL(:excluded)
  AND table_schema NOT LIKE 'pg\_%' ESCAPE '\'
ORDER BY table_schema, table_name, ordinal_position
```

with `excluded=['app','information_schema','pg_catalog']`. Fold column names only for comparison; preserve actual verified names for quoting. A capability is valid only when exactly one discovered table contains case-insensitive `id` and `objectid`; zero yields `CITYDB_SCHEMA_UNAVAILABLE`, multiple yields `CITYDB_SCHEMA_AMBIGUOUS`. No table name literal appears in production code.

`write_citydb_config` writes mode `0o600` JSON:

```python
payload = {
    'databaseOptions': {
        'connections': {
            'owlcity': {
                'host': connection.host,
                'port': connection.port,
                'database': connection.database,
                'schema': connection.schema,
                'user': connection.user,
            }
        },
        'defaultConnection': 'owlcity',
    }
}
```

Password appears only in subprocess environment `CITYDB_PASSWORD`. `run_citydb` calls `subprocess.Popen(command.argv, shell=False, env=allowlisted_environment)`, captures stdout/stderr into bounded 1 MiB diagnostic buffers, polls cooperative cancellation, terminates then kills after five seconds, enforces timeout, and requires a non-empty `expected_output` when present.

- [ ] **Step 4: Run passing checks**

Run: `pytest apps/worker/tests/test_citydb_schema_tool.py -v && ruff check apps/worker/worker/citydb_schema.py apps/worker/worker/citydb_tool.py`

Expected: PASS; system schemas are absent, ambiguous discovery stops before a semantic query, secrets are absent from argv/diagnostics, commands have exact order, shell is false, cancellation/timeout are bounded, and required output cannot be empty.

- [ ] **Step 5: Commit**

```bash
git add apps/worker/worker/citydb_schema.py apps/worker/worker/citydb_tool.py apps/worker/tests/test_citydb_schema_tool.py
git commit -m "feat(import): discover CityDB capabilities and fix tool argv" -m "Resolve runtime schema tables without invented names and invoke the official citydb executable with generated config, bounded diagnostics, and no shell."
```

### Task 4: Freeze repository protocols and orchestrate idempotent preview/import recovery

**Files:**
- Create: `apps/worker/worker/import_contracts.py`
- Create: `apps/worker/worker/import_repository.py`
- Create: `apps/worker/worker/import_job.py`
- Create: `apps/worker/tests/test_import_job.py`
- Modify: `apps/worker/worker/main.py`

**Interfaces:**
- Produces `DatasetImport(dataset_id: UUID, revision: int, source_checksum: str, source_path: Path, source_format: Literal['citygml','cityjson'], status: str)`.
- Produces `MappingRecord(dataset_id: UUID, cityobject_id: int, dataset_revision: int, gml_id: str, object_class: str, lod: str | None, display_name: str | None, has_geometry: bool, bounding_box: tuple[float, ...] | None)`.
- Produces `StatisticsRecord(dataset_id: UUID, dataset_revision: int, object_count: int, building_count: int, lod_counts: dict[str,int], class_counts: dict[str,int], bounding_box: tuple[float, ...] | None, findings: tuple[dict[str,object], ...])`.
- Produces `LogicalBuildingRecord(dataset_id: UUID, logical_id: str, logical_name: str, method: str, reason: str, member_cityobject_ids: tuple[int, ...], bounding_box: tuple[float, ...] | None, provenance: dict[str, object])`.
- Produces protocol `ImportRepository` with exact methods:
  - `get_dataset_for_update(dataset_id: UUID) -> DatasetImport`
  - `set_dataset_status(dataset_id: UUID, expected: frozenset[str], status: str) -> None`
  - `source_id_conflicts(source_ids: Sequence[str], capability: CityObjectCapability) -> tuple[str, ...]`
  - `resolve_cityobject_ids(source_ids: Sequence[str], capability: CityObjectCapability) -> dict[str, int]`
  - `replace_mapping_batch(dataset_id: UUID, revision: int, records: Sequence[MappingRecord]) -> None`
  - `replace_statistics(record: StatisticsRecord) -> None`
  - `replace_logical_building(record: LogicalBuildingRecord) -> None`
  - `clear_incomplete_derived_state(dataset_id: UUID, revision: int) -> None`
  - `record_phase(job_id: UUID, progress: int, phase: str, message: str, output_patch: dict[str, object]) -> None`
  - `cancellation_requested(job_id: UUID) -> bool`
- Produces `run_import_job(job_id: UUID, dataset_id: UUID, repository: ImportRepository, connection: Connection, citydb: CityDbRunner) -> None`.

- [ ] **Step 1: Write failing preview/import/recovery tests with a complete fake**

```python
def test_preview_precedes_import_and_duplicate_source_ids_never_reach_tool(import_fixture) -> None:
    import_fixture.report.duplicate_identifiers = ['b-1']
    with pytest.raises(ImportRejected) as error:
        run_import_job(**import_fixture.arguments())
    assert error.value.code == 'GML_ID_DUPLICATE'
    assert import_fixture.citydb.commands == []


def test_retry_adopts_verified_completed_import_without_second_subprocess(import_fixture) -> None:
    import_fixture.repository.phase_output = {'citydbImportStarted': True}
    import_fixture.repository.resolved_ids = {'b-1': 101, 'b-2': 102}
    run_import_job(**import_fixture.arguments())
    assert [command.argv for command in import_fixture.citydb.commands] == []
    assert import_fixture.repository.mapping_ids() == {101, 102}
```

`ImportFixture` is defined in this test with concrete `FakeImportRepository` implementing every protocol method and `FakeCityDbRunner.commands: list[CityDbCommand]`.

- [ ] **Step 2: Run failure**

Run: `pytest apps/worker/tests/test_import_job.py -v`

Expected: FAIL because contracts, SQL repository, and orchestration do not exist.

- [ ] **Step 3: Implement phase order and retry adoption**

The phase sequence is fixed: `inspection 0–10`, `validation 10–25`, `database_import 25–70`, `indexing 70–80`, `statistics 80–90`, `visual_processing 90–100`. Import accepts only a report with no error finding. Re-stream source IDs in batches of 1,000.

Before the first import, resolve every source ID through the discovered capability; any match is `CITYDB_ID_CONFLICT`. Run preview, then record `{'citydbPreviewCompleted': True}`, then run import, then record `{'citydbImportStarted': True}` before integrity resolution. After a successful subprocess, require a one-to-one source-ID→database-ID map and persist mappings. On retry after `citydbImportStarted`, first resolve all IDs:

- exact one-to-one coverage: adopt the already imported objects and skip the subprocess;
- zero coverage: clear incomplete app-derived state and rerun preview/import;
- partial or ambiguous coverage: fail `IMPORT_RECOVERY_AMBIGUOUS` without importing.

`SqlImportRepository` quotes only the previously verified capability identifiers, keeps every source ID as a bind value, batches `ANY(:source_ids)`, and performs clear/replace operations transactionally. It never updates a discovered 3DCityDB table.

- [ ] **Step 4: Run passing import checks**

Run: `pytest apps/worker/tests/test_import_job.py -v && ruff check apps/worker/worker/import_contracts.py apps/worker/worker/import_repository.py apps/worker/worker/import_job.py`

Expected: PASS for validation gate, exact preview-before-import, collision rejection, cancellation boundaries, complete retry adoption, zero-coverage rerun, partial-coverage refusal, batched parameters, and no duplicate app mapping.

- [ ] **Step 5: Commit**

```bash
git add apps/worker/worker/import_contracts.py apps/worker/worker/import_repository.py apps/worker/worker/import_job.py apps/worker/worker/main.py apps/worker/tests/test_import_job.py
git commit -m "feat(import): orchestrate recoverable official CityDB import" -m "Validate before preview, adopt only complete verified retry state, and persist app mappings without writing or guessing CityDB relations."
```

### Task 5: Persist statistics, field provenance, and the DTETI logical building

**Files:**
- Create: `apps/worker/worker/indexing.py`
- Create: `apps/worker/worker/statistics.py`
- Create: `apps/worker/worker/dteti.py`
- Create: `apps/worker/tests/test_indexing_dteti.py`

**Interfaces:**
- Produces `build_mapping_records(dataset: DatasetImport, source_objects: Iterable[SourceObject], resolved_ids: Mapping[str,int]) -> Iterator[MappingRecord]`.
- Produces `accumulate_statistics(dataset_id: UUID, revision: int, records: Iterable[MappingRecord], findings: Sequence[Finding]) -> StatisticsRecord`.
- Produces `derive_dteti(dataset_id: UUID, records: Sequence[MappingRecord]) -> LogicalBuildingRecord`.
- `derive_dteti` accepts only a DTETI dataset whose records are `GenericCityObject`, orders members by `(gml_id, cityobject_id)`, and emits exactly:
  - `logical_id='logical:dteti'`
  - `logical_name='DTETI'`
  - `method='dteti_generic_cityobject_group_v1'`
  - `reason='source file identifies DTETI while geometry is represented as GenericCityObject components'`
  - provenance `{'type':'derived','method':'dteti_generic_cityobject_group_v1','source':[gml ids in member order],'reason': reason}`.

- [ ] **Step 1: Write failing identity/statistics/DTETI tests**

```python
def test_mapping_preserves_source_identity_and_database_identity(dataset_import) -> None:
    records = list(build_mapping_records(
        dataset_import,
        [SourceObject('b-1', 'Building', '2', None, True, (0, 0, 0, 1, 1, 1))],
        {'b-1': 101},
    ))
    assert records[0].gml_id == 'b-1'
    assert records[0].cityobject_id == 101
    assert records[0].dataset_revision == dataset_import.revision


def test_dteti_is_one_derived_logical_record_with_ordered_components(dteti_records) -> None:
    logical = derive_dteti(DTETI_DATASET_ID, tuple(reversed(dteti_records)))
    assert logical.logical_id == 'logical:dteti'
    assert logical.member_cityobject_ids == tuple(
        record.cityobject_id for record in sorted(dteti_records, key=lambda item: (item.gml_id, item.cityobject_id)))
    assert logical.provenance['source'] == sorted(record.gml_id for record in dteti_records)
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/worker/tests/test_indexing_dteti.py -v`

Expected: FAIL because mapping/statistics/grouping modules do not exist.

- [ ] **Step 3: Implement streaming aggregation and one transactional logical replacement**

`build_mapping_records` rejects missing/unresolved/duplicate IDs. `accumulate_statistics` updates counts, class/LoD dictionaries, and six-value bounds one record at a time. `derive_dteti` rejects empty input, a `Building` source class, duplicate member IDs, and absent `gml_id`. `replace_logical_building` deletes the previous logical row/members for this dataset and inserts the logical row, ordered members, and field provenance in one transaction; it never replaces source mapping rows.

- [ ] **Step 4: Run passing checks**

Run: `pytest apps/worker/tests/test_indexing_dteti.py -v && ruff check apps/worker/worker/indexing.py apps/worker/worker/statistics.py apps/worker/worker/dteti.py`

Expected: PASS; counts are streaming, LoD2 mapping retains source/database IDs, DTETI has one logical parent, source members remain individually queryable, and provenance has the exact method/source/reason.

- [ ] **Step 5: Commit**

```bash
git add apps/worker/worker/indexing.py apps/worker/worker/statistics.py apps/worker/worker/dteti.py apps/worker/tests/test_indexing_dteti.py
git commit -m "feat(identity): persist statistics and DTETI derivation" -m "Preserve every source component mapping while presenting one provenance-bearing logical DTETI building in app state."
```

### Task 6: Export and validate the CityJSON intermediate with safe CQL2 identifiers

**Files:**
- Create: `apps/worker/worker/cityjson_intermediate.py`
- Create: `apps/worker/tests/test_cityjson_intermediate.py`
- Modify: `apps/worker/worker/citydb_tool.py`

**Interfaces:**
- Produces `build_cql2_object_id_filter(gml_ids: tuple[str, ...], max_ids: int = 10_000, max_utf8_bytes: int = 1_000_000) -> str`.
- Produces `export_cityjson(dataset_id: UUID, source_revision: int, config_path: Path, output_root: Path, gml_ids: tuple[str, ...] | None, runner: CityDbRunner) -> Path`.
- Full dataset passes `gml_ids=None` and omits `--filter`; a subset requires at least one trusted source ID.
- Produces `validate_cityjson_artifact(path: Path, max_bytes: int) -> InspectionReport`.

- [ ] **Step 1: Write failing escaping/limit/artifact tests**

```python
def test_cql2_uses_core_object_id_literals_and_escapes_quotes() -> None:
    assert build_cql2_object_id_filter(('b-1', "o'hare")) == (
        "core:objectId IN ('b-1', 'o''hare')")


@pytest.mark.parametrize('ids', (('line\nbreak',), tuple(), tuple(str(i) for i in range(10_001))))
def test_cql2_rejects_control_empty_and_count_limits(ids: tuple[str, ...]) -> None:
    with pytest.raises(ValueError):
        build_cql2_object_id_filter(ids)


def test_intermediate_requires_nonempty_parseable_cityjson(intermediate_fixture) -> None:
    path = export_cityjson(**intermediate_fixture.arguments())
    assert path.stat().st_size > 0
    assert validate_cityjson_artifact(path, 10_000_000).format == 'cityjson'
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/worker/tests/test_cityjson_intermediate.py -v`

Expected: FAIL because filter/intermediate functions do not exist.

- [ ] **Step 3: Implement safe literal filtering and immutable intermediate paths**

```python
def build_cql2_object_id_filter(
    gml_ids: tuple[str, ...], max_ids: int = 10_000,
    max_utf8_bytes: int = 1_000_000,
) -> str:
    if not gml_ids or len(gml_ids) > max_ids:
        raise ValueError('CQL2 object ID count is outside the allowed range')
    if len(set(gml_ids)) != len(gml_ids):
        raise ValueError('CQL2 object IDs must be unique')
    if any(not value or any(ord(character) < 32 or ord(character) == 127
                            for character in value) for value in gml_ids):
        raise ValueError('CQL2 object ID contains an empty value or control character')
    literals = tuple("'" + value.replace("'", "''") + "'" for value in gml_ids)
    expression = 'core:objectId IN (' + ', '.join(literals) + ')'
    if len(expression.encode('utf-8')) > max_utf8_bytes:
        raise ValueError('CQL2 object ID filter exceeds the byte limit')
    return expression
```

`export_cityjson` writes only under `{output_root}/{dataset_id}/{source_revision}/intermediate/`, invokes `build_export_command('cityjson', config_path, output_path, cql2_filter)`, and validates the artifact with Task 2's bounded parser before returning it. Never accept SQL filter text and never expose this helper to the browser.

- [ ] **Step 4: Run passing checks**

Run: `pytest apps/worker/tests/test_cityjson_intermediate.py -v && ruff check apps/worker/worker/cityjson_intermediate.py apps/worker/worker/citydb_tool.py`

Expected: PASS for quote escaping, duplicate/control/count/byte limits, full-dataset filter omission, exact official argv, generated path containment, non-empty output, and bounded CityJSON parse.

- [ ] **Step 5: Commit**

```bash
git add apps/worker/worker/cityjson_intermediate.py apps/worker/worker/citydb_tool.py apps/worker/tests/test_cityjson_intermediate.py
git commit -m "feat(visual): create validated CityJSON intermediates" -m "Filter only trusted mapped gml identifiers through bounded CQL2 literals and require an official non-empty parseable export before triangulation."
```

### Task 7: Stream semantic CityJSON surfaces and write one valid GLB per building

**Files:**
- Create: `apps/worker/worker/cityjson_mesh.py`
- Create: `apps/worker/worker/glb.py`
- Create: `apps/worker/tests/test_cityjson_mesh_glb.py`

**Interfaces:**
- Produces `FeatureLink(dataset_id: UUID, object_id: str, gml_id: str | None, object_class: str, lod: str | None, member_object_ids: tuple[str, ...] = ())`.
- Produces `BuildingMesh(feature: FeatureLink, positions: numpy.ndarray, indices: numpy.ndarray, bounding_box: tuple[float,float,float,float,float,float])`; positions are little-endian float32 `N×3`, indices little-endian uint32 `M×3`.
- Produces `CityJsonMeshReader(source: Path, scratch_root: Path)` context manager. First pass writes transformed vertices to a generated SQLite file in batches of 10,000; second pass yields `iter_building_meshes(links: Mapping[str,FeatureLink]) -> Iterator[BuildingMesh]`.
- Produces `triangulate_surface(rings: Sequence[Sequence[tuple[float,float,float]]]) -> tuple[numpy.ndarray,numpy.ndarray]`.
- Produces `write_building_glb(mesh: BuildingMesh, output_path: Path) -> Path` and `validate_glb(path: Path) -> FeatureLink`.

- [ ] **Step 1: Write failing hole/metadata/binary-validation tests**

```python
def test_triangulator_handles_a_closed_outer_ring_and_hole() -> None:
    positions, triangles = triangulate_surface((
        ((0,0,0), (4,0,0), (4,4,0), (0,4,0), (0,0,0)),
        ((1,1,0), (1,2,0), (2,2,0), (2,1,0), (1,1,0)),
    ))
    assert triangles.shape[1] == 3
    assert positions.dtype == numpy.dtype('<f4')


def test_glb_is_valid_v2_and_contains_only_stable_linkage(tmp_path: Path, building_mesh) -> None:
    output = write_building_glb(building_mesh, tmp_path / 'building.glb')
    link = validate_glb(output)
    assert link == building_mesh.feature
    assert output.open('rb').read(4) == b'glTF'
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/worker/tests/test_cityjson_mesh_glb.py -v`

Expected: FAIL because the two-pass reader, triangulator, GLB writer, and validator are absent.

- [ ] **Step 3: Implement the full geometry path**

Apply CityJSON `transform.scale` and `transform.translate` while inserting vertices into SQLite `(vertex_index INTEGER PRIMARY KEY,x REAL,y REAL,z REAL)`. Stream each CityObject geometry and semantic surface boundary with `ijson`; fetch only referenced vertices for that feature. Project each planar ring onto the dominant normal axis, reject non-closed/degenerate rings, pass flattened 2D rings and hole offsets to `mapbox_earcut`, then emit original 3D positions and triangle indices. Merge DTETI component meshes into one `logical:dteti` mesh while retaining ordered `member_object_ids`.

`write_building_glb` must write an actual GLB 2.0:

1. pack aligned POSITION float32 bytes and index uint32 bytes;
2. create matching bufferViews/accessors with component types `5126` and `5125`, targets `34962` and `34963`, counts, and POSITION min/max;
3. create one mesh primitive (`mode=4`), one node, one scene;
4. set `asset.version='2.0'`;
5. store only `owlcityFeature={datasetId,objectId,gmlId,objectClass,lod,memberObjectIds}` in the node `extras`;
6. encode compact UTF-8 JSON padded with spaces and BIN padded with zero bytes;
7. write the 12-byte GLB header plus JSON chunk type `0x4E4F534A` and BIN chunk type `0x004E4942` using streamed file writes and fsync.

`validate_glb` checks magic/version/declared length/chunk bounds, parses JSON, verifies accessor byte ranges against BIN, requires triangle indices within POSITION count, rejects any feature key outside the allowlist, and returns the reconstructed `FeatureLink`. Tests also invoke Khronos glTF Validator when its executable is installed; validator errors fail the task.

- [ ] **Step 4: Run passing mesh/GLB checks**

Run: `pytest apps/worker/tests/test_cityjson_mesh_glb.py -v && ruff check apps/worker/worker/cityjson_mesh.py apps/worker/worker/glb.py`

Expected: PASS for transformed disk-backed vertices, semantic surfaces, holes, invalid rings, per-feature bounded memory, DTETI merge, GLB headers/chunks/accessors/indices, linkage allowlist, and optional Khronos validation.

- [ ] **Step 5: Commit**

```bash
git add apps/worker/worker/cityjson_mesh.py apps/worker/worker/glb.py apps/worker/tests/test_cityjson_mesh_glb.py
git commit -m "feat(visual): triangulate semantic buildings into valid GLB" -m "Use disk-backed CityJSON vertices, per-building semantic triangulation, and complete GLB buffers/accessors with minimal stable linkage metadata."
```

### Task 8: Publish shallow 3D Tiles 1.1 revisions and enforce cache invalidation

**Files:**
- Create: `apps/worker/worker/tiles.py`
- Create: `apps/worker/tests/test_tiles_pipeline.py`
- Modify: `apps/worker/worker/import_job.py`

**Interfaces:**
- Produces `GlbArtifact(feature: FeatureLink, path: Path, bounding_box: tuple[float,float,float,float,float,float])`.
- Produces `TileRevision(dataset_id: UUID, source_revision: int, tile_revision: int, generated_at: datetime, root: Path, status: Literal['ready','stale'])`.
- Produces `write_tileset_11(artifacts: Iterable[GlbArtifact], output_path: Path, max_contents_per_group: int = 64) -> Path`.
- Produces `generate_visual_cache(dataset_id: UUID, source_revision: int, tile_revision: int, intermediate: Path, output_root: Path, repository: ImportRepository, clock: Clock) -> TileRevision`.
- Produces `classify_cache_invalidation(changed_fields: frozenset[str]) -> Literal['none','style','geometry']`; geometry/source/metadata-linkage changes rebuild, other attributes do not.

- [ ] **Step 1: Write failing standards/grouping/revision tests**

```python
def test_tileset_is_11_shallow_and_every_content_is_a_valid_building_glb(tmp_path: Path, glb_artifacts) -> None:
    path = write_tileset_11(glb_artifacts, tmp_path / 'tileset.json', max_contents_per_group=2)
    payload = json.loads(path.read_text())
    assert payload['asset']['version'] == '1.1'
    assert all('children' not in group for group in payload['root']['children'])
    assert all(len(group['contents']) <= 2 for group in payload['root']['children'])
    uris = [content['uri'] for group in payload['root']['children'] for content in group['contents']]
    assert len(uris) == len(glb_artifacts)
    assert all(validate_glb(tmp_path / uri) for uri in uris)


def test_attribute_change_does_not_force_geometry_rebuild() -> None:
    assert classify_cache_invalidation(frozenset({'owner'})) == 'none'
    assert classify_cache_invalidation(frozenset({'styleColor'})) == 'style'
    assert classify_cache_invalidation(frozenset({'geometry'})) == 'geometry'
```

- [ ] **Step 2: Run failure**

Run: `pytest apps/worker/tests/test_tiles_pipeline.py -v`

Expected: FAIL because tileset grouping, revision publication, and invalidation do not exist.

- [ ] **Step 3: Implement complete revision generation and atomic publication**

`write_tileset_11` sorts artifacts by `(feature.object_id, path.name)`, partitions at 64, computes each group/root axis-aligned bounding box as 3D Tiles `box=[cx,cy,cz,hx,0,0,0,hy,0,0,0,hz]`, uses `geometricError=0`, `refine='ADD'`, and `contents=[{'uri':'content/<generated>.glb'}]`. It rejects absolute/traversing URIs and duplicate object IDs.

`generate_visual_cache`:

1. creates a generated staging root under the target filesystem;
2. opens `CityJsonMeshReader`;
3. streams each mesh to `content/{zero-padded-sequence}.glb`;
4. validates every GLB and writes `tileset.json`;
5. validates the tileset structure and all referenced files;
6. writes `revision.json` containing `datasetId`, `sourceRevision`, `tileRevision`, `generatedAt`, `status='ready'`, and `featureCount`;
7. fsyncs files/directories and renames the staging directory to `{output_root}/{dataset_id}/{source_revision}/{tile_revision}` only when the final path does not exist;
8. transactionally inserts the ready `app.visual_cache` row and marks older ready revisions stale.

Failure removes only the generated staging directory and records `failed`; the prior ready revision remains. `classify_cache_invalidation` returns `geometry` for `geometry`, `sourceRevision`, `objectId`, `gmlId`, `objectClass`, `lod`, or `logicalMembers`; `style` for `styleColor`/`styleClass`; otherwise `none`.

- [ ] **Step 4: Run the complete data gate**

Run: `pytest apps/worker/tests -v && ruff check apps/api/app/upload_security.py apps/worker/worker && git diff --check`

Expected: PASS; malicious streams fail safely, both parsers are bounded, official commands and capability discovery are exact, mappings/DTETI/statistics persist, every visual feature has stable linkage, all GLBs validate, tileset is 1.1/shallow/revisioned, and failed rebuild preserves the last ready cache.

- [ ] **Step 5: Commit**

```bash
git add apps/worker/worker/tiles.py apps/worker/worker/import_job.py apps/worker/tests/test_tiles_pipeline.py
git commit -m "feat(visual): publish revisioned 3D Tiles 1.1 cache" -m "Validate every per-building GLB, group content shallowly, and atomically publish a cache revision without moving semantic authority out of 3DCityDB."
```

## Review checklist

- Fixture helpers referenced in tests are defined in Task 1; test doubles implement every published repository method.
- Safe upload/archive code uses chunking/`copyfileobj`, `Path.is_relative_to`, and permits safe directory/empty entries while rejecting absolute/traversal/symlink/control/count/size/ratio hazards.
- CityGML uses safe `iterparse`; CityJSON uses `ijson` and a byte-bounded reader; every required validation code has a deterministic trigger.
- `CityDbSchema` keys by `(schema,table)` and capability selection contains no hard-coded 3DCityDB table name.
- Import/export argv starts `citydb --config-file CONFIG` before the `import` or `export` command and never accepts SQL filter text.
- Public IDs map to trusted source `gml:id` before CQL2; literals escape apostrophes and enforce control/count/byte limits.
- Repository signatures match every call. Retry adopts only complete unambiguous database state.
- CityJSON export, two-pass parser, triangulator, GLB writer/validator, tileset writer, revision store, and invalidation classifier are each produced before use.
- The visual result is a validated GLB/3D Tiles pipeline, not a manifest-only or three-line wrapper claim.

## Execution handoff

Plan complete and saved to `docs/superpowers/plans/2026-07-29-owlcity-data-import-identity.md`. Execute with Subagent-Driven development: one implementing agent and one independent data/security reviewer per checked task.
