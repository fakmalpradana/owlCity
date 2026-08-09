# OwlCity

Platform digital twin kota 3D dengan Copilot LLM Bahasa Indonesia di atas data
standar **CityGML / 3DCityDB**. Anda bertanya dengan bahasa sehari-hari, sistem
menerjemahkannya menjadi query ke basis data kota, lalu menjawab dengan angka
yang bisa ditelusuri sumbernya dan menyorot hasilnya di viewer 3D.

> **Status: v0.2 — demo yang berjalan, bukan rilis produksi.**
> Yang ada di sini benar-benar dijalankan dan diamati. Yang belum ada dicatat
> terbuka di [Batasan v0.2](#batasan-v02), bukan disembunyikan.

## Yang berubah di v0.2

v0.1 memakai loader Python sendiri: hanya metadata dan bounding box yang masuk
basis data, `citydb` kosong, dan viewer mengekstrusi persegi. v0.2 memindahkan
model kotanya ke 3DCityDB yang sebenarnya.

| | v0.1 | v0.2 |
|---|---|---|
| Impor | loader lxml sendiri, metadata saja | `citydb-tool` 1.3.2 resmi, fitur + geometri |
| Isi `citydb` | kosong (shim) | 5.628 fitur, geometri LOD2/LOD3 |
| Tinggi & footprint | parsing XML, footprint = bbox | PostGIS di atas `citydb.geometry_data`, footprint asli |
| Viewer | ekstrusi footprint (three.js) | mesh CityGML asli lewat 3D Tiles 1.1 |
| Tool Copilot | 4 | 6 (tambah spasial dan agregasi) |
| Ekspor | GeoJSON, CityJSON | + CityGML lewat `citydb-tool export` |
| Hapus dataset | — | `DELETE /api/v1/datasets/{id}` |

Migrasi dari v0.1: SRID basis data berubah dari 4326 ke 32749 dan 3DCityDB hanya
menerapkannya saat inisialisasi pertama, jadi volume lama perlu dibuat ulang
(`docker compose down -v`) lalu datanya diimpor ulang. Dataset lama yang tidak
bisa diimpor ulang tetap terbaca dan ditandai `geometry_source = 'legacy-lxml'`.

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
3. **Basis data kota** menjalankan query itu di atas schema `app` (PostGIS),
   indeks dan angka turunan di atas model kota di schema `citydb`, dengan peran
   database read-only. Batas jumlah baris ditentukan server, bukan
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

> Kedua tangkapan layar ini dibuat sebelum jalur 3D Tiles masuk, jadi bangunan
> yang terlihat masih footprint yang diekstrusi. Angka dan jumlah yang tersorot
> tidak berubah: keduanya masih 6 dan 26 setelah tinggi diturunkan dari
> geometri di basis data.

## Yang sudah berjalan di v0.2

- **Dua provider LLM**, dipilih eksplisit, tanpa fallback diam-diam:
  Qwen lokal (`qwen2.5:7b` via Ollama) dan Gemini (`gemini-flash-latest`).
  Status tiap provider terlihat di UI.
- **Enam tool read-only**: `get_dataset_summary`, `search_buildings`,
  `get_building_details`, `select_buildings_by_height`, `select_buildings_near`
  (radius dalam meter, diukur antar outline footprint), dan
  `get_building_statistics` (tinggi dan luas agregat, plus satu atribut numerik).
  `search_buildings` bisa menyaring berdasarkan atribut CityGML dan ikut menyorot hasilnya di viewer;
  nama atribut yang tersedia diumumkan lewat `attributeVocabulary` pada
  `get_dataset_summary`, supaya model tidak menebak nama field.
- **Impor lewat `citydb-tool` resmi** (1.3.2): fitur dan geometrinya masuk ke
  schema `citydb` 3DCityDB v5. Schema `app` hanya memegang identitas dataset,
  indeks objek, dan statistik — bukan salinan kedua dari model kota.
- **Penurunan tinggi bangunan** lewat PostGIS di atas `citydb.geometry_data`
  (`max(z RoofSurface) - min(z GroundSurface)`), divalidasi silang dengan
  `bldg:measuredHeight` yang ikut terimpor.
- **3D Tiles 1.1** dibangun dengan pg2b3dm langsung dari basis data, dicatat di
  `app.visual_cache`, dan disajikan lewat API.
- **Viewer 3D** tanpa build step: merender permukaan LOD2/LOD3 asli dari tiles,
  orbit, zoom, klik untuk memilih, dan penyorotan per bangunan dari hasil tool
  LLM. Dataset tanpa tiles jatuh ke ekstrusi footprint.
- **UI dwibahasa** Indonesia/English. Bahasa antarmuka tidak mengubah bahasa
  prompt sistem Copilot, yang selalu Bahasa Indonesia.
- **Streaming SSE** dengan urutan event deterministik:
  `start → toolCall → toolResult → delta → done`.
- **Impor dataset lewat UI**: unggah `.gml`, statusnya dipantau lewat `app.job`,
  lalu dataset baru langsung terpilih. Menjalankan skrip loader yang sama dengan
  jalur CLI.
- **Ekspor** seleksi atau seluruh dataset ke GeoJSON (WGS84, siap dibuka di QGIS)
  dan CityJSON 1.1 (solid LOD1 hasil ekstrusi footprint, pada CRS simpan), serta
  **CityGML penuh lewat `citydb-tool export`** — geometri asli, bukan ekstrusi.

Data yang dipakai pada demo:

| Dataset | Objek | Bangunan | LOD | CRS sumber | CRS simpan |
|---|---|---|---|---|---|
| DTETI UGM — `lod3_DTETI1.gml` | 1722 | — | LOD3 | EPSG:32749 | EPSG:32749 |
| AS 18 A — `lod2_AS_18_A.gml` | 900 | 150 logis | LOD2 | EPSG:32748 | EPSG:32749 |
| Pogung Batch 2 — `pogung-batch2.gml` | 3000 | 755 | LOD2 | EPSG:32749 | EPSG:32749 |

Kolom "Bangunan" menghitung bangunan logis: AS 18 A memecah tiap bangunan nyata
menjadi tiga fitur `_FLOOR`/`_WALL`/`_ROOF`, dan ketiganya digabung kembali.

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

5. **Ambil image citydb-tool dan pg2b3dm**

   ```bash
   docker compose --profile tools pull citydb-tool
   ```

   ```bash
   docker pull geodan/pg2b3dm:latest
   ```

6. **Muat data CityGML Anda**

   Impor lewat UI menjalankan ketiga langkah di bawah secara berurutan. Lewat
   CLI, jalankan satu per satu:

   ```bash
   MIGRATION_DATABASE_URL="postgresql+psycopg://postgres:<password>@127.0.0.1:5432/citydb" python3 scripts/ingest_citygml.py --file /path/ke/data.gml --display-name "Nama Dataset"
   ```

   Itu mereproyeksi bila perlu, menjalankan `citydb-tool import citygml` dengan
   `--lineage <dataset id>`, lalu mengisi indeks di schema `app`. Tinggi dan
   footprint diturunkan dari geometri yang baru masuk:

   ```bash
   MIGRATION_DATABASE_URL="postgresql+psycopg://postgres:<password>@127.0.0.1:5432/citydb" python3 scripts/derive_building_heights.py --dataset-id <dataset id>
   ```

   Terakhir, bangun 3D Tiles supaya viewer menampilkan mesh asli:

   ```bash
   MIGRATION_DATABASE_URL="postgresql+psycopg://postgres:<password>@127.0.0.1:5432/citydb" python3 scripts/build_tiles.py --dataset-id <dataset id>
   ```

   Untuk mengimpor ulang, hapus dulu dataset lamanya. Ini menghapus fitur di
   `citydb` lewat `citydb_pkg.delete_feature`, baris di `app`, dan cache tiles:

   ```bash
   MIGRATION_DATABASE_URL="postgresql+psycopg://postgres:<password>@127.0.0.1:5432/citydb" python3 scripts/delete_dataset.py --dataset-id <dataset id>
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
| "Pilih bangunan tertinggi" | `select_buildings_by_height` (`extreme`) |
| "Pilih 3 bangunan tertinggi" | `select_buildings_by_height` (`extreme`, `count`) |
| "Bangunan apa saja dalam radius 40 m dari bangunan tertinggi?" | `select_buildings_by_height` lalu `select_buildings_near` |
| "Berapa rata-rata tinggi bangunan?" | `get_building_statistics` |
| "Berapa total luas footprint?" | `get_building_statistics` |
| "Berapa rata-rata tahun dibangun?" | `get_building_statistics` (`attributeName`) |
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

Semua endpoint di bawah `/api/v1` butuh sesi, kecuali `health` dan
`auth/login`. Perannya berjenjang: `viewer` boleh membaca dan bertanya ke
Copilot, `editor` menambah impor dan ekspor, `admin` menambah penghapusan
dataset. Belum ada pendaftaran mandiri; akun dibuat di mesin:

```bash
DATABASE_URL="postgresql+psycopg://owlcity_api:<password>@127.0.0.1:5432/citydb" python3 scripts/create_user.py --email anda@contoh.com --role admin
```

| Endpoint | Kegunaan | Peran |
|---|---|---|
| `POST /api/v1/auth/login` | masuk, menyetel cookie sesi | — |
| `POST /api/v1/auth/logout` | keluar | — |
| `GET /api/v1/auth/me` | akun dan peran saat ini | viewer |

| Endpoint | Kegunaan |
|---|---|
| `GET /api/v1/health` | status database, redis, worker, dan LLM |
| `GET /api/v1/datasets` | daftar dataset |
| `GET /api/v1/datasets/{id}/summary` | ringkasan satu dataset |
| `GET /api/v1/datasets/{id}/objects/{gmlId}` | detail satu objek kota |
| `GET /api/v1/datasets/{id}/buildings` | footprint dan tinggi untuk viewer |
| `POST /api/v1/datasets/import` | unggah `.gml`, jalankan impor, kembalikan `jobId` |
| `DELETE /api/v1/datasets/{id}` | hapus dataset: fitur di `citydb`, baris di `app`, dan cache tiles |
| `GET /api/v1/jobs/{jobId}` | status impor yang sedang berjalan |
| `GET /api/v1/datasets/{id}/tiles/{path}` | 3D Tiles dataset (`tiles.json`, `tileset.json`, `content/*.glb`) |
| `POST /api/v1/exports` | ekspor seleksi/dataset ke GeoJSON, CityJSON, atau CityGML |
| `GET /api/v1/copilot/providers` | status provider LLM |
| `POST /api/v1/copilot/chat` | percakapan Copilot sebagai SSE |

## Batasan v0.2

Ini yang **belum** ada, supaya tidak ada yang salah paham:

| Item | Status |
|---|---|
| Viewer Next.js | dibatalkan; viewer adalah halaman statis di `/ui` dan sudah merender mesh 3D Tiles, jadi build step-nya tidak dibayar oleh apa pun |
| Streaming tile per geometric error | belum; seluruh tile dimuat sekaligus. Cukup untuk 1–4 tile per dataset, bukan untuk kota penuh |
| Ekspor CityGML per seleksi | belum; ekspor CityGML selalu satu dataset penuh. Seleksi tersedia di GeoJSON dan CityJSON |
| Persistensi percakapan ke database | belum; riwayat chat dipegang browser meski tabelnya sudah ada |
| Tekstur dan appearance | belum dirender; tiles memakai warna datar |

Catatan teknis lain:

- **Tinggi bersifat relatif** terhadap bidang tanah model karena sumber yang
  diuji tidak menyimpan elevasi absolut. Dua bangunan di Pogung punya
  RoofSurface di bawah GroundSurface-nya sendiri; keduanya ditandai
  `heightSuspect` dan tidak "diperbaiki" diam-diam.
- **Satu basis data, satu CRS.** `citydb-tool` mengimpor koordinat apa adanya
  dan sebuah instance 3DCityDB hanya punya satu SRID, jadi basis data dibuat
  di EPSG:32749. Sumber di zona lain direproyeksi dulu oleh
  `scripts/reproject_citygml.py`. Untuk AS 18 A (zona 48) faktor skala
  horizontalnya 1,002235 — melar ~0,22% — dan angka itu dicatat di
  `findings.horizontalScaleFactor`, bukan disembunyikan. Nilai Z tidak
  direproyeksi, jadi tinggi tetap tepat.
- **Dataset legacy tetap terbaca.** Dataset yang dimuat loader lxml lama
  ditandai `geometry_source = 'legacy-lxml'`, tidak punya geometri di `citydb`,
  dan ditampilkan viewer sebagai ekstrusi footprint. Tool Copilot menerima
  generator versi lama maupun baru, jadi keduanya bisa ditanyai.
- Model kecil sesekali menjelaskan tool alih-alih memanggilnya; server
  menangani ini dengan satu putaran perbaikan yang terlihat di UI.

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

`qwen3.5:9b` sudah dihapus dari mesin pengembangan; tabel di atas tetap
dipertahankan sebagai catatan mengapa ia tidak dipakai.

### Kecepatan jawaban

Prompt sistem plus enam skema tool berjumlah ~2200 token dan identik di setiap
giliran. Ollama menyimpan KV cache untuk awalan itu, jadi biayanya dibayar
sekali per pemuatan model:

| | prefill |
|---|---|
| Permintaan pertama setelah model dimuat | 11,0 dtk (2203 token) |
| Awalan yang sama berikutnya | 0,2 dtk |
| Giliran kedua (hasil tool ditambahkan) | 0,3 dtk |
| Setelah `num_ctx` diubah | 10,9 dtk — cache batal |

Masalahnya, Ollama membongkar model setelah 5 menit menganggur, jadi setiap
pertanyaan sesudah jeda membayar 11 detik itu lagi. Dua perubahan menutupnya:

- **`OLLAMA_KEEP_ALIVE`** (default `30m`) dikirim di setiap permintaan, sehingga
  model dan cache-nya tetap tinggal.
- **`scripts/warm_ollama.py`**, dijalankan oleh `demo_up.sh`, membayar prefill
  pertama di awal supaya pertanyaan pertama demo tidak yang menanggungnya.

Hasil terukur untuk *"Pilih bangunan dengan tinggi di atas 50 meter"*:

| Jalur | Waktu |
|---|---|
| Ollama, cache dingin (angka lama di tabel atas) | 35 dtk |
| Ollama, setelah warm-up | **7,3 dtk** |
| Gemini `gemini-flash-latest` | 24–36 dtk |

Gemini justru **lebih lambat** dari Ollama lokal yang sudah hangat: tiap putaran
tool adalah satu perjalanan jaringan ke Google. Untuk demo di mesin ini, jalur
lokal yang menang.

> Jangan ubah `num_ctx` untuk "menyetel" kecepatan. Tiap nilai `num_ctx` adalah
> runner tersendiri dengan cache-nya sendiri, jadi mengubahnya justru membuang
> cache dan mengembalikan prefill 11 detik.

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
scripts/             impor citydb-tool, reproyeksi, penurunan tinggi, 3D Tiles
infrastructure/      build image 3DCityDB, peran database, view tiles
docs/                arsitektur, rencana, runbook demo
tests/               kontrak fondasi
```

## Deployment

Berkas di [`infrastructure/deploy/`](infrastructure/deploy) untuk satu VPS:

| Berkas | Kegunaan |
|---|---|
| `Caddyfile` | TLS otomatis, proxy ke API di loopback, `flush_interval -1` supaya SSE tidak di-buffer |
| `owlcity-worker.service` | unit systemd untuk worker. Berjalan di host, bukan di Compose: `build_tiles.py` memanggil `docker run pg2b3dm`, dan kontainer yang punya akses Docker socket setara root di host |
| `backup.sh` | `pg_dump` harian, verifikasi arsipnya terbaca sebelum merotasi yang lama |

Sandi database tidak lagi punya nilai default di `compose.yaml`. Bila `.env`
belum diisi, inisialisasi database berhenti dengan pesan yang jelas alih-alih
membuat peran tanpa sandi.

> Belum diuji di server sungguhan. Berkas-berkas ini lolos pemeriksaan sintaks
> dan `docker compose config`, tetapi belum pernah dijalankan end-to-end di VPS.

## Lisensi

[MIT](LICENSE).
