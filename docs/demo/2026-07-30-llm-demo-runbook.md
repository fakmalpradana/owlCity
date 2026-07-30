# Runbook Demo LLM OwlCity — 30 Juli 2026

Dokumen ini mencatat apa yang benar-benar berjalan pada demo sore ini, apa yang
belum, dan perintah persisnya. Tidak ada klaim `SHIP` atau production-ready.

## Cakupan yang terbukti

- PostGIS hidup, migration `0001_app_schema` **berhasil dijalankan pada database
  live** (residual risk dari handover Codex sudah tertutup).
- Metadata dua file CityGML nyata sudah dimuat ke schema `app`.
- API demo: dataset list/summary/object detail, provider status, dan Copilot SSE.
- Copilot Bahasa Indonesia dengan tool-calling nyata di atas basis data,
  provider default Qwen lokal via Ollama.
- UI chat bilingual (ID/EN) dengan panel status provider dan transkrip tool.

## Yang belum dan sengaja ditunda

| Item | Status | Alasan |
|---|---|---|
| Image `owlcity/3dcitydb-pg:5.1.0-arm64` | belum dibuild | dipakai `postgis/postgis:16-3.4` untuk demo; schema `citydb`/`citydb_pkg` dibuat kosong sebagai shim agar grant migration lulus |
| Import geometry via `citydb-tool` | belum | loader hanya memuat metadata; `findings.geometryImported = false` |
| Viewer 3D (`apps/web`, Three.js/3D Tiles) | belum ada | scope hari ini adalah LLM; presentasi 3DCityDB besok |
| UI di port 3000 | tidak dipakai | UI statis disajikan API di `/ui/`; port 8000 sudah dipakai container `convertwin-api-1` di mesin ini, jadi API demo memakai **8010** |
| Persistensi conversation/tool_run ke DB | belum | riwayat chat dipegang browser; tabel `app.conversation` sudah ada untuk nanti |
| Gemini | jalur siap, belum diuji | butuh `GEMINI_API_KEY` yang diisi sendiri oleh pengguna |

## Menyalakan demo

```bash
cd /Users/akmal/Desktop/3_dummy/owlCity/.worktrees/owlcity-mvp && ./scripts/demo_up.sh
```

Skrip itu menyalakan `db` + `redis` di Compose, memastikan Ollama hidup, lalu
menjalankan API di host pada port 8010. Buka UI di:

```
http://127.0.0.1:8010/ui/
```

Health dan provider:

```bash
curl -s http://127.0.0.1:8010/api/v1/health
curl -s http://127.0.0.1:8010/api/v1/copilot/providers
```

## Menyiapkan ulang data dari nol

Migration (sekali saja per database baru):

```bash
docker compose exec -T db psql -U postgres -d citydb -q -c "CREATE SCHEMA IF NOT EXISTS citydb; CREATE SCHEMA IF NOT EXISTS citydb_pkg;"
```

```bash
MIGRATION_DATABASE_URL="postgresql+psycopg://postgres:owlcity-postgres-dev@127.0.0.1:5432/citydb" python3 -m alembic upgrade head
```

Muat metadata CityGML (file sumber tidak diubah, tidak dipindah, tidak masuk Git):

```bash
MIGRATION_DATABASE_URL="postgresql+psycopg://postgres:owlcity-postgres-dev@127.0.0.1:5432/citydb" python3 scripts/ingest_citygml.py --file ../../data/citygml/lod3_DTETI1.gml --display-name "DTETI UGM (LOD3)" --logical-building DTETI
```

```bash
MIGRATION_DATABASE_URL="postgresql+psycopg://postgres:owlcity-postgres-dev@127.0.0.1:5432/citydb" python3 scripts/ingest_citygml.py --file ../../data/citygml/lod2_AS_18_A.gml --display-name "AS 18 A (LOD2)"
```

Hasil yang teramati:

| Dataset | Objek | Building | LOD | CRS sumber | Catatan |
|---|---|---|---|---|---|
| DTETI UGM (LOD3) — `lod3_DTETI1.gml` | 1722 | 0 | lod3 | EPSG:32749 | 1722 `GenericCityObject`, 6 `gml:id` duplikat dilewati dan dicatat di `findings.duplicateGmlIds`; satu logical building `logical:DTETI` |
| AS 18 A (LOD2) — `lod2_AS_18_A.gml` | 450 | 450 | lod2 | EPSG:32748 | 450 `Building` |

## Mengaktifkan Gemini

Isi sendiri di `.env.demo` (file ini diabaikan Git, jangan kirim key lewat chat):

```dotenv
GEMINI_ENABLED=true
GEMINI_MODEL=gemini-2.5-flash
GEMINI_API_KEY=<isi sendiri>
```

Lalu jalankan ulang `./scripts/demo_up.sh`. Provider Gemini hanya dipakai bila
dipilih eksplisit di UI; tidak ada fallback otomatis dari Ollama ke Gemini, dan
Gemini hanya menerima hasil tool yang sudah dibatasi — bukan CityGML mentah atau
kredensial database.

## Run-of-show

1. Buka UI. Tunjukkan panel **Status provider**: Ollama hijau (`qwen2.5:3b`),
   Gemini merah bila belum diaktifkan. Ini bukti tidak ada fallback tersembunyi.
2. Pilih dataset **DTETI UGM (LOD3)**. Panel Info dataset menampilkan 1722 objek,
   LOD3, EPSG:32749 → EPSG:4326, langsung dari basis data.
3. Tanya: *"Ringkas dataset yang aktif"*. Tunjukkan urutan transkrip:
   `Memanggil tool: get_dataset_summary` → `Hasil tool` → jawaban Bahasa Indonesia.
   Tekankan angkanya sama dengan panel, jadi bukan halusinasi.
4. Tanya: *"Cari objek bernama Tangga lalu tampilkan detail salah satunya"*.
   Model merangkai dua tool: `search_buildings` → `get_building_details`.
5. Ganti **Bahasa antarmuka** ke English. Label UI berubah, prompt sistem Copilot
   tetap Bahasa Indonesia (lihat panel Catatan).
6. Ganti dataset ke **AS 18 A (LOD2)** dan tanya ringkasannya untuk menunjukkan
   tool bekerja per-dataset, bukan hardcode.

Fallback bila Ollama mati saat demo: panel provider akan merah dengan pesan
`ollama pull qwen2.5:3b`; pilih Gemini secara eksplisit bila sudah diaktifkan.
Jangan berpura-pura jalur lokal masih hidup.

## Gate yang dijalankan

```bash
PYTHONPATH=apps/api:apps/worker python3 -m pytest tests/foundation apps/api/tests apps/worker/tests -q
```

Hasil teramati: **140 passed, 11 skipped**. Sebelas skip adalah pemeriksaan
PostGIS/grant yang memerlukan `MIGRATION_DATABASE_URL` di environment pytest.

```bash
python3 -m ruff check apps/api apps/worker tests scripts
```

Hasil teramati: **All checks passed**. `make lint` dan `make test` belum
dijalankan karena keduanya membutuhkan image `api`/`web` yang belum dibuild.
