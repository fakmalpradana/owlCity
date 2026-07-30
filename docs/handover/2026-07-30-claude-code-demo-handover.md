# Handover Claude Code — OwlCity Demo Candidate

Dokumen ini adalah titik masuk operasional untuk melanjutkan OwlCity pada Kamis,
30 Juli 2026. Targetnya adalah demo stabil pada Jumat, 31 Juli 2026, bukan
menyatakan seluruh rencana produksi telah selesai.

## Mulai dari sini

- Repository utama: `/Users/akmal/Desktop/3_dummy/owlCity`
- Worktree implementasi: `/Users/akmal/Desktop/3_dummy/owlCity/.worktrees/owlcity-mvp`
- Branch: `feat/owlcity-mvp`
- Baseline fondasi: `04567b1367996aec8deca7ea5671f3329ebd5bf6`
- Review independen baseline: **APPROVED**, tanpa temuan P0/P1/P2. Residual risk
  hanya eksekusi migration/grant pada PostGIS live yang belum tersedia.
- Data sumber immutable:
  `/Users/akmal/Desktop/3_dummy/owlCity/data/citygml`

Jangan memindahkan, mengganti nama, mengedit, atau memasukkan data sumber ke Git.
Semua hasil olahan harus masuk ke `storage/`, yang memang diabaikan Git.

```bash
cd /Users/akmal/Desktop/3_dummy/owlCity/.worktrees/owlcity-mvp
git status --short
git log --oneline -8
git branch --show-current
```

Hasil yang diharapkan sebelum implementasi: branch `feat/owlcity-mvp` dan
working tree bersih. Jangan melakukan reset terhadap perubahan yang bukan milik
Anda.

## Kondisi yang sudah terbukti

- Repository/Compose/Make lifecycle dan image pinning telah dibuat.
- FastAPI health contracts, typed settings, database engine lifecycle, serta
  correlation ID telah dibuat.
- Skema `app`, role database terpisah, durable job state, Redis queue, worker,
  dan heartbeat telah dibuat.
- Gate lokal terakhir oleh implementer dan Director: `133 passed, 11 skipped`.
- Sebelas skip adalah pemeriksaan PostGIS/grant live karena
  `MIGRATION_DATABASE_URL` belum tersedia.
- `make setup` belum pernah dinyatakan berhasil.
- `apps/web` belum ada. Karena itu, `localhost:3000` dan full Make lifecycle
  memang belum dapat bekerja.

Perintah baseline:

```bash
pytest tests/foundation \
  apps/api/tests/test_bootstrap_health.py \
  apps/api/tests/test_app_schema_migration.py \
  apps/worker/tests -q
docker compose config --quiet
git diff --check
```

## Target demo yang harus dijaga

P0:

1. Stack dapat dinyalakan secara berulang.
2. UI tersedia di `http://localhost:3000`.
3. API health tersedia di `http://localhost:8000/api/v1/health`.
4. Satu bangunan logis bernama `DTETI` tampil dari asset preloaded.
5. Orbit, zoom, pick/highlight, dan inspector metadata bekerja.
6. UI dapat beralih antara Bahasa Indonesia dan English.
7. Copilot memakai prompt sistem Bahasa Indonesia.
8. Qwen lokal melalui Ollama menjadi provider default.
9. Gemini tersedia sebagai provider cloud yang dipilih secara eksplisit.
10. Demo memiliki runbook dan fallback yang tidak menyembunyikan kegagalan.

P1 hanya setelah seluruh P0 lulus:

- Upload/inspection CityGML dasar.
- Statistik dan tabel objek.
- Progres job melalui SSE.
- `get_dataset_summary`, `get_object_details`, dan pencarian terbatas.
- Ekspor JSON/GeoJSON sederhana.

Ditunda setelah demo:

- Semua jalur archive/import/recovery production-grade.
- Lima semantic tools lengkap.
- Semua ekspor standar dan round-trip release gate.
- Full acceptance matrix 39 task dan klaim `SHIP`.

## Urutan implementasi Kamis

### Tahap 1 — Bekukan kontrak demo

Gunakan **Sonnet**. Baca:

- `docs/superpowers/plans/2026-07-29-owlcity-mvp-master.md`
- `docs/superpowers/plans/2026-07-29-owlcity-data-import-identity.md`
- `docs/superpowers/plans/2026-07-29-owlcity-api-domain-tools.md`
- `docs/superpowers/plans/2026-07-29-owlcity-web-viewer-i18n.md`
- `docs/superpowers/plans/2026-07-29-owlcity-ollama-copilot-exports.md`

Jangan mengubah kontrak foundation yang telah dibekukan. Buat contract types
API/Web hanya untuk P0 dan mulai dengan failing tests.

Definition of Done:

- Kontrak dataset, building selection, LLM stream, dan provider status tunggal.
- Unknown fields ditolak dan public JSON memakai `camelCase`.
- Satu commit Conventional Commit dengan body yang mencatat tests dan trade-off.

### Tahap 2 — Golden path DTETI preloaded

Mulai dengan **Opus** untuk meninjau desain geometry/identity, kemudian gunakan
**Sonnet** untuk implementasi mekanis. Baca data tanpa mengubah sumber. Hasil
konversi harus revisioned di `storage/tiles`.

Golden path:

```text
CityGML sumber → inspeksi bounded → satu logical building DTETI
→ CityJSON intermediate → GLB valid → tileset.json revisioned
→ endpoint path-safe → viewer
```

Untuk deadline demo, asset preloaded boleh dibuat sebelum presentasi. Live
import bukan syarat P0. Jangan mengganti geometry nyata dengan kubus palsu.

Definition of Done:

- DTETI dapat dimuat dari fresh generated storage.
- ID dari viewer dapat dipetakan kembali ke dataset/object metadata.
- GLB/tileset divalidasi dan tidak memakai path dari input pengguna.
- Test fixture kecil dan data nyata dipisahkan.

### Tahap 3 — API demo

Gunakan **Sonnet**. Implementasikan hanya route yang dibutuhkan viewer dan
Copilot P0: dataset summary, object detail, current tileset, tile asset, dan LLM
stream. Gunakan reader engine untuk query baca; jangan memakai role tool pada
request API normal.

Definition of Done:

- Health tetap kompatibel.
- Traversal, unknown object, dan unavailable provider menjadi error eksplisit.
- Route tests lulus tanpa memerlukan browser.
- Tidak ada credential atau database URL di response/log.

### Tahap 4 — Web viewer bilingual

Gunakan **Sonnet**. Ikuti plan Web untuk pnpm/Next.js, i18n typed dictionaries,
Three.js/3D Tiles, selection, dan inspector. Jangan membuat komponen duplikat
untuk integrasi Copilot berikutnya.

Setelah `apps/web` benar-benar ada dan unit tests lulus, baru jalankan lifecycle:

```bash
cp .env.example .env
make setup
docker compose ps
curl --fail http://localhost:8000/api/v1/health
curl --fail http://localhost:3000
```

Jangan mengklaim sukses bila command tersebut belum diamati.

### Tahap 5 — Dual-provider Copilot

Gunakan **Sonnet** untuk adapter/provider dan **Opus** hanya jika tool orchestration
atau streaming sulit didiagnosis.

- Default: Ollama `qwen2.5:3b-instruct`.
- Opsional: Gemini melalui SDK resmi.
- Prompt sistem: Bahasa Indonesia untuk kedua provider.
- UI locale tidak mengubah bahasa system prompt.
- Provider dipilih eksplisit; jangan otomatis mengirim data ke Gemini.
- Provider cloud hanya menerima hasil semantic tool yang bounded, bukan raw
  CityGML atau database credential.

Environment yang direncanakan:

```dotenv
LLM_DEFAULT_PROVIDER=ollama
OLLAMA_BASE_URL=http://host.docker.internal:11434
OLLAMA_MODEL=qwen2.5:3b-instruct
GEMINI_ENABLED=false
GEMINI_MODEL=
GEMINI_API_KEY=
```

Pengguna sendiri yang mengisi `GEMINI_API_KEY` pada `.env`. Jangan meminta key
melalui chat, memasukkannya ke test, commit, log, screenshot, atau report.

Definition of Done:

- Qwen memberikan respons Bahasa Indonesia pada native smoke test.
- Gemini memberi respons hanya ketika diaktifkan dan dipilih.
- Stream memiliki event order deterministik dan error terminal.
- Minimal dua tools read-only bekerja: `get_dataset_summary` dan
  `get_object_details`.
- Provider aktif terlihat jelas di UI.

### Tahap 6 — Rehearsal dan freeze

Gunakan **Opus** untuk final cross-workstream review, lalu **Sonnet** untuk fix
mekanis yang ditemukan.

```bash
make test
make lint
docker compose config --quiet
docker compose ps
git diff --check
git status --short
```

Jalankan run-of-show pada
`docs/demo/2026-07-31-demo-scope.md`. Catat hasil yang benar-benar diamati.
Jangan menyebut production-ready atau `SHIP` bila release gate lengkap belum
dijalankan.

## Strategi model Claude Code

Gunakan alias resmi agar tidak mengunci nama versi yang mungkin berubah:

```bash
claude --model sonnet
claude --model opus
```

Pembagian yang disarankan:

| Pekerjaan | Model |
|---|---|
| Membaca handover, TDD harian, API, UI, adapter, dokumentasi | Sonnet |
| Review arsitektur awal dan dependency boundary | Opus |
| CityGML identity, GLB, 3D Tiles | Opus review, Sonnet implementasi |
| Database security dan durable jobs | Opus |
| Debug lint/test biasa | Sonnet |
| Debug lintas-service yang berulang | Opus |
| Final review sebelum demo | Opus |

Jangan menjalankan Opus sepanjang hari. Mulai dengan Sonnet, naikkan ke Opus
hanya pada checkpoint di atas, lalu kembali ke Sonnet.

## Aturan Git dan koordinasi

- Satu logical change per commit.
- Gunakan detailed Conventional Commit; jangan amend commit yang sudah direview.
- Test harus gagal sebelum implementasi dan lulus sesudahnya.
- Jangan mencampur refactor di luar P0.
- Jangan menjalankan implementer paralel pada file yang sama.
- Reviewer tidak boleh menjadi implementer commit yang sama.
- Setelah setiap commit: `git status --short` harus bersih.

Format commit:

```text
feat(scope): concise outcome

- explain contract or behavior added
- explain safety or failure behavior
- record tests executed and observed result
```

## Risiko dan eskalasi

- **Native 3DCityDB build:** dapat memakan waktu atau gagal karena dependency.
  Jangan mengubah image pin secara spontan; simpan log dan gunakan Opus untuk
  analisis.
- **Live migration/grants:** belum terbukti sampai PostGIS hidup. Jalankan
  migration sebelum route/data work dianggap selesai.
- **Geometry nyata:** risiko teknis tertinggi. Bila golden path belum valid
  Kamis siang, prioritaskan pre-generation asset DTETI, bukan live import.
- **Ollama unavailable:** perlihatkan status lokal unavailable dan pilih Gemini
  secara eksplisit. Jangan diam-diam fallback.
- **Gemini unavailable/key kosong:** demo tetap harus bekerja dengan Qwen.
- **Quota/waktu:** hentikan P1 segera ketika P0 belum hijau.

## Informasi yang harus dikembalikan ke Codex

Pada setiap handback, sertakan:

1. exact commit hash dan `git status`;
2. test commands beserta jumlah pass/skip/fail;
3. service/URL yang benar-benar berhasil dibuka;
4. asset DTETI yang dihasilkan dan revision ID;
5. provider LLM yang benar-benar diuji;
6. residual blocker dan command reproduksinya;
7. perubahan scope P0, bila ada.
