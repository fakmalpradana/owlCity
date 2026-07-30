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
- Tinggi 150 bangunan AS 18 A diturunkan dari boundary surface CityGML dan
  divalidasi silang dengan `bldg:measuredHeight`.
- Viewer 3D sederhana: footprint diekstrusi setinggi bangunan, orbit/zoom/pick,
  dan seleksi hasil tool LLM ikut tersorot di viewer.
- Kedua provider terbukti memanggil tool dengan benar: Qwen lokal dan Gemini.

## Yang belum dan sengaja ditunda

| Item | Status | Alasan |
|---|---|---|
| Image `owlcity/3dcitydb-pg:5.1.0-arm64` | belum dibuild | dipakai `postgis/postgis:16-3.4` untuk demo; schema `citydb`/`citydb_pkg` dibuat kosong sebagai shim agar grant migration lulus |
| Import geometry via `citydb-tool` | belum | loader hanya memuat metadata; `findings.geometryImported = false` |
| Viewer 3D produksi (`apps/web`, Next.js, 3D Tiles) | belum ada | viewer demo adalah footprint yang diekstrusi di halaman statis, bukan mesh LOD2/LOD3 asli |
| Geometri LOD3 DTETI di viewer | belum | dataset DTETI belum punya footprint turunan, viewer menampilkan pesan kosong untuk dataset itu |
| UI di port 3000 | tidak dipakai | UI statis disajikan API di `/ui/`; port 8000 sudah dipakai container `convertwin-api-1` di mesin ini, jadi API demo memakai **8010** |
| Persistensi conversation/tool_run ke DB | belum | riwayat chat dipegang browser; tabel `app.conversation` sudah ada untuk nanti |
| Gemini | **terbukti jalan** | model `gemini-flash-latest`; `gemini-2.5-flash` menolak dengan 404 "no longer available to new users" |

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

## Menurunkan tinggi bangunan

Sumber AS 18 A memecah setiap bangunan nyata menjadi tiga `bldg:Building`
(`<base>_FLOOR`, `<base>_WALL`, `<base>_ROOF`) yang berbagi prefiks `gml:name`.
Tinggi dihitung dari geometri, bukan dari atribut:

```text
tinggi = max(z RoofSurface) - min(z GroundSurface)
```

```bash
MIGRATION_DATABASE_URL="postgresql+psycopg://postgres:owlcity-postgres-dev@127.0.0.1:5432/citydb" python3 scripts/derive_building_heights.py --file ../../data/citygml/lod2_AS_18_A.gml --source-filename lod2_AS_18_A.gml
```

Hasil yang teramati: **150 bangunan**, tidak ada grup yang tidak lengkap,
tinggi 1.907 m sampai 225.682 m, median 6.544 m. `bldg:measuredHeight` dipakai
sebagai pembanding independen dan **cocok untuk seluruh 150 bangunan** dalam
toleransi 0.5 m, jadi angka geometris ini bukan tebakan. Tinggi bersifat relatif
terhadap bidang tanah model (GroundSurface z = 0 pada sumber ini); tidak ada
elevasi absolut dan tidak ada yang dikarang.

Setiap bangunan disimpan sebagai satu `app.logical_building`
(`method = 'shared_name_prefix'`, tiga feature sumber sebagai member) plus satu
`app.building_profile` berisi tinggi, ring footprint, dan provenance formulanya.

## Viewer 3D dan seleksi lewat LLM

Viewer memakai Three.js yang di-vendor ke `apps/api/app/static/vendor/`, tanpa
CDN dan tanpa build step. Footprint diekstrusi setinggi bangunan; drag = orbit,
scroll = zoom, klik = pilih satu bangunan.

Tool `select_buildings_by_height` mengembalikan `highlightedBuildingIds`, dan UI
menyorot id tersebut di viewer. Contoh yang sudah diuji:

| Prompt | Argumen tool | Hasil |
|---|---|---|
| "Pilih bangunan dengan tinggi di atas 50 meter" | `minHeightM: 50` | 6 bangunan tersorot, id dan tinggi disebut di chat |
| "Pilih bangunan yang tingginya antara 10 dan 20 meter" | `minHeightM: 10, maxHeightM: 20` | 26 bangunan tersorot |

Batas baris untuk daftar di chat adalah 25, sedangkan penyorotan di viewer
memakai seluruh hasil yang cocok.

### Kalau model hanya menjelaskan tool, bukan memanggilnya

qwen2.5:3b kadang menulis "saya akan memakai `select_buildings_by_height`
dengan `{minHeightM: 10}`" sebagai teks biasa, tanpa benar-benar memanggil tool.
Ini sifat model kecil, bukan bug ambang tinggi: prompt yang sama bisa berhasil
sekali lalu gagal berikutnya.

Dua penanganan yang sudah dipasang:

1. `temperature = 0` untuk kedua provider, supaya perilaku lebih deterministik.
2. Satu putaran repair: bila jawaban tidak berisi tool call tetapi menyebut nama
   tool, server meminta ulang satu kali dengan instruksi memanggil tool. UI
   menampilkan catatan "Model menjelaskan tool alih-alih memanggilnya", jadi
   kejadian ini terlihat, tidak disembunyikan. Repair dibatasi satu kali per
   giliran.

### Soal ukuran model lokal

`qwen2.5:7b` sudah terpasang, tetapi **jangan dipakai untuk demo ini**. Pada
lima prompt seleksi tinggi, 3b benar 5/5 sedangkan 7b menukar arah dua kali
("diatas 10 meter" dan "lebih tinggi dari 5 meter" menjadi `maxHeightM`). Tetap
di `qwen2.5:3b`. Untuk berganti tanpa ubah kode:

```dotenv
OLLAMA_MODEL=qwen2.5:7b
```

### Tabel bukti pemanggilan tool

Diuji pada kedua provider, seluruhnya `start → toolCall → toolResult → done`:

| Prompt | Ollama qwen2.5:3b | Gemini flash-latest |
|---|---|---|
| "pilih bangunan diatas 10 meter" | 42 cocok | 42 cocok |
| "bangunan mana yang di bawah 3 meter?" | 12 cocok | 12 cocok |
| "ringkas dataset yang aktif" | `get_dataset_summary` | `get_dataset_summary` |

## Mengaktifkan Gemini

Isi sendiri di `.env.demo` (file ini diabaikan Git, jangan kirim key lewat chat):

```dotenv
GEMINI_ENABLED=true
GEMINI_MODEL=gemini-flash-latest
GEMINI_API_KEY=<isi sendiri>
```

Pakai alias `gemini-flash-latest`. Nama `gemini-2.5-flash` dan
`gemini-2.5-flash-lite` masih muncul di `models.list()` tetapi menolak
`generateContent` dengan 404 "no longer available to new users".

Lalu jalankan ulang `./scripts/demo_up.sh`. Provider Gemini hanya dipakai bila
dipilih eksplisit di UI; tidak ada fallback otomatis dari Ollama ke Gemini, dan
Gemini hanya menerima hasil tool yang sudah dibatasi — bukan CityGML mentah atau
kredensial database.

## Run-of-show

1. Buka UI. Tunjukkan panel **Status provider**: Ollama hijau (`qwen2.5:3b`),
   Gemini merah bila belum diaktifkan. Ini bukti tidak ada fallback tersembunyi.
2. Pilih dataset **DTETI UGM (LOD3)**. Panel Info dataset menampilkan 1722 objek,
   LOD3, EPSG:32749 → EPSG:4326, langsung dari basis data.
3. Pilih dataset **AS 18 A (LOD2)** untuk bagian 3D: 150 bangunan muncul di
   viewer. Orbit, zoom, lalu klik satu bangunan untuk melihat id dan tingginya.
4. Tanya: *"Pilih bangunan dengan tinggi di atas 50 meter"*. Tunjukkan bahwa
   bangunan tersorot biru di viewer dan chat menyebut id beserta tingginya.
5. Kembali ke **DTETI UGM (LOD3)**. Tanya: *"Ringkas dataset yang aktif"*. Tunjukkan urutan transkrip:
   `Memanggil tool: get_dataset_summary` → `Hasil tool` → jawaban Bahasa Indonesia.
   Tekankan angkanya sama dengan panel, jadi bukan halusinasi.
6. Tanya: *"Cari objek bernama Tangga lalu tampilkan detail salah satunya"*.
   Model merangkai dua tool: `search_buildings` → `get_building_details`.
7. Ganti **Bahasa antarmuka** ke English. Label UI berubah, prompt sistem Copilot
   tetap Bahasa Indonesia (lihat panel Catatan).
8. Tekankan viewer DTETI masih kosong: geometri LOD3 belum diimpor, dan itu
   memang pekerjaan 3DCityDB besok.

Fallback bila Ollama mati saat demo: panel provider akan merah dengan pesan
`ollama pull qwen2.5:3b`; pilih Gemini secara eksplisit bila sudah diaktifkan.
Jangan berpura-pura jalur lokal masih hidup.

## Gate yang dijalankan

```bash
PYTHONPATH=apps/api:apps/worker python3 -m pytest tests/foundation apps/api/tests apps/worker/tests -q
```

Hasil teramati: **152 passed, 11 skipped**. Sebelas skip adalah pemeriksaan
PostGIS/grant yang memerlukan `MIGRATION_DATABASE_URL` di environment pytest.

```bash
python3 -m ruff check apps/api apps/worker tests scripts
```

Hasil teramati: **All checks passed**. `make lint` dan `make test` belum
dijalankan karena keduanya membutuhkan image `api`/`web` yang belum dibuild.
