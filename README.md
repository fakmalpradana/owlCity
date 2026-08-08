# OwlCity

Platform digital twin kota 3D dengan Copilot LLM Bahasa Indonesia di atas data
standar **CityGML / 3DCityDB**. Anda bertanya dengan bahasa sehari-hari, sistem
menerjemahkannya menjadi query ke basis data kota, lalu menjawab dengan angka
yang bisa ditelusuri sumbernya dan menyorot hasilnya di viewer 3D.

> **Status: v0.1 — demo yang berjalan, bukan rilis produksi.**
> Yang ada di sini benar-benar dijalankan dan diamati. Yang belum ada dicatat
> terbuka di [Batasan v0.1](#batasan-v01), bukan disembunyikan.

## Bagaimana OwlCity menjawab pertanyaan

![Alur prompting OwlCity](docs/diagram/owlcity_prompting_flow.drawio.png)

Inti desainnya: **LLM tidak pernah menjadi sumber angka.** LLM hanya bertugas
memahami maksud pertanyaan dan memilih alat yang tepat.

1. **Pengguna bertanya** dengan bahasa biasa, misalnya *"pilih bangunan di atas
   50 meter"*.
2. **LLM memahami maksudnya** dan memilih satu *tool* read-only beserta
   argumen JSON-nya, misalnya `select_buildings_by_height` dengan
   `{minHeightM: 50}`. Model tidak punya akses ke SQL, kredensial, maupun file
   CityGML mentah.
3. **Basis data kota** menjalankan query itu di atas schema `app` (PostGIS)
   dengan peran database read-only. Batas jumlah baris ditentukan server, bukan
   oleh model.
4. **LLM menyusun jawaban** hanya dari hasil tool tadi. Prompt sistem melarang
   mengarang nilai dan mewajibkan menyebut sumber angkanya.
5. **Hasil ditampilkan**: jawaban teks di chat, dan bangunan yang cocok tersorot
   di viewer 3D.

Karena setiap angka harus melewati langkah 3, transkrip tool ditampilkan apa
adanya di UI. Anda bisa membandingkan sendiri angka di jawaban dengan hasil
mentah tool-nya.

## Tampilan

Prompt *"Pilih bangunan dengan tinggi di atas 50 meter"* — 6 bangunan tersorot,
id dan tingginya disebut di chat:

![Seleksi bangunan di atas 50 meter](docs/image/copilot-select-above-50m.png)

Prompt *"Pilih bangunan yang tingginya antara 10 dan 20 meter"* — 26 bangunan
tersorot:

![Seleksi bangunan 10-20 meter](docs/image/copilot-select-10-to-20m.png)

## Yang sudah berjalan di v0.1

- **Dua provider LLM**, dipilih eksplisit, tanpa fallback diam-diam:
  Qwen lokal (`qwen2.5:7b` via Ollama) dan Gemini (`gemini-flash-latest`).
  Status tiap provider terlihat di UI.
- **Empat tool read-only**: `get_dataset_summary`, `search_buildings`,
  `get_building_details`, `select_buildings_by_height`. `search_buildings` bisa
  menyaring berdasarkan atribut CityGML dan ikut menyorot hasilnya di viewer;
  nama atribut yang tersedia diumumkan lewat `attributeVocabulary` pada
  `get_dataset_summary`, supaya model tidak menebak nama field.
- **Loader CityGML** yang membaca file sumber tanpa mengubahnya dan mengisi
  schema `app`: dataset, city object, statistik, logical building, profil objek.
- **Penurunan tinggi bangunan** dari boundary surface CityGML
  (`max(z RoofSurface) - min(z GroundSurface)`), divalidasi silang dengan
  `bldg:measuredHeight`.
- **Viewer 3D** tanpa build step: footprint diekstrusi setinggi bangunan, orbit,
  zoom, klik untuk memilih, dan penyorotan dari hasil tool LLM.
- **UI dwibahasa** Indonesia/English. Bahasa antarmuka tidak mengubah bahasa
  prompt sistem Copilot, yang selalu Bahasa Indonesia.
- **Streaming SSE** dengan urutan event deterministik:
  `start → toolCall → toolResult → delta → done`.
- **Impor dataset lewat UI**: unggah `.gml`, statusnya dipantau lewat `app.job`,
  lalu dataset baru langsung terpilih. Menjalankan skrip loader yang sama dengan
  jalur CLI.
- **Ekspor** seleksi atau seluruh dataset ke GeoJSON (WGS84, siap dibuka di QGIS)
  dan CityJSON 1.1 (solid LOD1 hasil ekstrusi footprint, pada CRS sumber).

Data yang dipakai pada demo:

| Dataset | Objek | Bangunan | LOD | CRS sumber |
|---|---|---|---|---|
| DTETI UGM — `lod3_DTETI1.gml` | 1722 | — | LOD3 | EPSG:32749 |
| AS 18 A — `lod2_AS_18_A.gml` | 450 | 150 logis | LOD2 | EPSG:32748 |

## Instalasi

### Prasyarat

- macOS atau Linux, Docker, dan Python 3.12+
- [Ollama](https://ollama.com) untuk provider LLM lokal
- Data CityGML Anda sendiri (repo ini tidak menyertakan data)

### Langkah

1. **Klon dan siapkan environment**

   ```bash
   git clone <url-repo-ini> owlcity && cd owlcity
   ```

   ```bash
   cp .env.example .env.demo
   ```

   Sesuaikan `.env.demo`: `STORAGE_ROOT`, `DATABASE_URL`, `READER_DATABASE_URL`,
   `REDIS_URL`, dan `API_PORT` bila 8000 sudah terpakai. File ini diabaikan Git.

2. **Pasang dependensi Python**

   ```bash
   python3 -m pip install -r requirements.lock
   ```

3. **Ambil model LLM lokal**

   ```bash
   ollama pull qwen2.5:7b
   ```

4. **Nyalakan basis data dan jalankan migration**

   ```bash
   docker compose up -d db redis
   ```

   ```bash
   MIGRATION_DATABASE_URL="postgresql+psycopg://postgres:<password>@127.0.0.1:5432/citydb" python3 -m alembic upgrade head
   ```

5. **Muat data CityGML Anda**

   ```bash
   MIGRATION_DATABASE_URL="postgresql+psycopg://postgres:<password>@127.0.0.1:5432/citydb" python3 scripts/ingest_citygml.py --file /path/ke/data.gml --display-name "Nama Dataset"
   ```

   Bila sumbernya memisahkan bangunan menjadi feature `_FLOOR`, `_WALL`, dan
   `_ROOF` yang berbagi prefiks nama, turunkan tingginya:

   ```bash
   MIGRATION_DATABASE_URL="postgresql+psycopg://postgres:<password>@127.0.0.1:5432/citydb" python3 scripts/derive_building_heights.py --file /path/ke/data.gml --source-filename data.gml
   ```

Langkah lengkap beserta hasil yang teramati ada di
[runbook demo](docs/demo/2026-07-30-llm-demo-runbook.md).

## Penggunaan

Nyalakan seluruh stack dengan satu perintah:

```bash
./scripts/demo_up.sh
```

Skrip itu menyalakan `db` + `redis`, memastikan Ollama hidup, lalu menjalankan
API. Buka UI di **`http://127.0.0.1:8010/ui/`** (sesuaikan dengan `API_PORT`).

Periksa kesehatan sistem dan provider yang tersedia:

```bash
curl -s http://127.0.0.1:8010/api/v1/health
```

```bash
curl -s http://127.0.0.1:8010/api/v1/copilot/providers
```

### Contoh prompt

| Prompt | Tool yang dipanggil |
|---|---|
| "Ringkas dataset yang aktif" | `get_dataset_summary` |
| "Pilih bangunan dengan tinggi di atas 50 meter" | `select_buildings_by_height` |
| "Bangunan mana yang di bawah 3 meter?" | `select_buildings_by_height` |
| "Cari objek yang namanya mengandung Tangga" | `search_buildings` |
| "Pilih kos yang berstatus sewa dan dibangun setelah 2020" | `get_dataset_summary` lalu `search_buildings` |
| "Detail objek dengan gml_id X" | `get_building_details` |

### Mengaktifkan Gemini

Isi sendiri di `.env.demo`, lalu jalankan ulang `./scripts/demo_up.sh`:

```dotenv
GEMINI_ENABLED=true
GEMINI_MODEL=gemini-flash-latest
GEMINI_API_KEY=<isi sendiri>
```

Gemini hanya dipakai bila dipilih eksplisit di UI, dan hanya menerima hasil tool
yang sudah dibatasi — bukan CityGML mentah atau kredensial database.

### API

| Endpoint | Kegunaan |
|---|---|
| `GET /api/v1/health` | status database, redis, worker, dan LLM |
| `GET /api/v1/datasets` | daftar dataset |
| `GET /api/v1/datasets/{id}/summary` | ringkasan satu dataset |
| `GET /api/v1/datasets/{id}/objects/{gmlId}` | detail satu objek kota |
| `GET /api/v1/datasets/{id}/buildings` | footprint dan tinggi untuk viewer |
| `POST /api/v1/datasets/import` | unggah `.gml`, jalankan impor, kembalikan `jobId` |
| `GET /api/v1/jobs/{jobId}` | status impor yang sedang berjalan |
| `POST /api/v1/exports` | ekspor seleksi/dataset ke GeoJSON atau CityJSON |
| `GET /api/v1/copilot/providers` | status provider LLM |
| `POST /api/v1/copilot/chat` | percakapan Copilot sebagai SSE |

## Batasan v0.1

Ini yang **belum** ada, supaya tidak ada yang salah paham:

| Item | Status |
|---|---|
| Image 3DCityDB resmi | belum dibuild; demo memakai `postgis/postgis:16-3.4` dengan schema `citydb`/`citydb_pkg` kosong sebagai shim |
| Import geometry via `citydb-tool` | belum; loader hanya memuat metadata, `findings.geometryImported = false` |
| Viewer produksi (Next.js, 3D Tiles) | belum; viewer v0.1 adalah footprint yang diekstrusi di halaman statis, bukan mesh LOD2/LOD3 asli |
| Persistensi percakapan ke database | belum; riwayat chat dipegang browser meski tabelnya sudah ada |
| Ekspor CityGML | belum; butuh `citydb-tool`. GeoJSON dan CityJSON sudah ada |

Catatan teknis lain: tinggi bangunan bersifat relatif terhadap bidang tanah
model karena sumber yang diuji tidak menyimpan elevasi absolut. Model kecil
sesekali menjelaskan tool alih-alih memanggilnya; server menangani ini dengan
satu putaran perbaikan yang terlihat di UI.

### Pilihan model lokal

Diuji dengan lima prompt demo terhadap dataset nyata, ground truth diambil
langsung dari database. "Benar" berarti tool yang tepat dipanggil **dan** jumlah
bangunan tersorot persis sama dengan hasil query.

| Prompt | Seharusnya | `qwen2.5:7b` | `qwen3.5:9b` |
|---|---|---|---|
| Ringkas dataset | `get_dataset_summary` | benar · 19 dtk | benar · 96 dtk |
| Tinggi di atas 50 m | 6 tersorot | benar · 35 dtk | benar · 65 dtk |
| Tinggi 10–20 m | 26 tersorot | benar · 116 dtk | benar · 134 dtk |
| Kos sewa, dibangun >2020 | 21 tersorot | benar · 188 dtk | benar · 242 dtk |
| Ada berapa ruko | 132 tersorot | benar · 141 dtk | benar · 171 dtk |
| **Total** | | **5/5 · 499 dtk** | **5/5 · 707 dtk** |

Keduanya menjawab Bahasa Indonesia pada kelima prompt, tidak ada putaran
perbaikan, dan tidak ada angka yang tidak berasal dari hasil tool.

**Pakai `qwen2.5:7b` sebagai default.** Sama benarnya dengan `qwen3.5:9b` tetapi
~40% lebih cepat dan 1,9 GB lebih kecil. `qwen3.5` adalah model *reasoning*: ia
menulis blok `thinking` panjang sebelum menjawab, yang membayar latensi tanpa
menambah ketepatan pada tugas ini.

Model 3B tidak lagi direkomendasikan: ia gagal menyusun `attributeFilters` yang
bersarang dan menjawab "tidak ada yang cocok". Jawabannya tetap jujur, tapi
salah.

> `OLLAMA_CONTEXT_TOKENS` di `apps/api/app/llm.py` menaikkan context Ollama ke
> 16384. Default Ollama 4096 tidak cukup: prompt sistem + satu hasil tool +
> blok `thinking` menghabiskannya, dan giliran berakhir tanpa satu karakter pun
> jawaban. Jangan turunkan nilai ini bila memakai model reasoning.

## Pengembangan

```bash
PYTHONPATH=apps/api:apps/worker python3 -m pytest tests/foundation apps/api/tests apps/worker/tests -q
```

> **Jangan `source .env.demo` sebelum menjalankan pytest.** Test verifikasi
> migration menjalankan `alembic downgrade base`, yang menghapus seluruh schema
> `app`. Test itu kini menolak berjalan bila database tujuan masih berisi
> dataset; untuk sengaja menimpanya, set `ALLOW_DESTRUCTIVE_MIGRATION_TESTS=1`.

```bash
python3 -m ruff check apps/api apps/worker tests scripts
```

Struktur singkat:

```text
apps/api/app/        FastAPI: tools, adapter LLM, route, UI statis + viewer
apps/worker/         worker job durable
scripts/             loader CityGML, penurunan tinggi, skrip demo
docs/                arsitektur, rencana, runbook demo
tests/               kontrak fondasi
```

## Lisensi

Belum ditentukan.
