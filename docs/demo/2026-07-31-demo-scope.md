# OwlCity — Scope dan Run-of-Show Demo 31 Juli 2026

## Pesan utama

OwlCity mendemonstrasikan satu digital twin bangunan DTETI: data CityGML
dipetakan ke objek yang dapat dilihat dan dipilih pada viewer 3D, dijelaskan
dengan metadata terstruktur, dan dapat ditanyakan melalui Copilot Bahasa
Indonesia menggunakan Qwen lokal atau Gemini yang dipilih secara eksplisit.

Demo ini adalah **demo candidate**, bukan klaim seluruh platform production-ready.

## Acceptance P0

- [ ] `docker compose ps` menunjukkan semua service demo sehat.
- [ ] UI terbuka di `http://localhost:3000`.
- [ ] API health terbuka di `http://localhost:8000/api/v1/health`.
- [ ] Viewer memuat geometry DTETI nyata tanpa error console fatal.
- [ ] Orbit, zoom, pick, highlight, dan reset camera bekerja.
- [ ] Inspector menampilkan nama DTETI, object ID, class, LoD, dan provenance.
- [ ] Pemilih bahasa Indonesia/English bekerja dan persisten.
- [ ] Qwen `qwen2.5:3b-instruct` menjawab dalam Bahasa Indonesia.
- [ ] Gemini hanya aktif setelah diaktifkan dan dipilih pengguna.
- [ ] Tidak ada secret terlihat pada UI, log, repository, atau network payload.

## Persiapan sebelum audiens hadir

```bash
cd /Users/akmal/Desktop/3_dummy/owlCity/.worktrees/owlcity-mvp
git status --short
docker compose config --quiet
docker compose ps
curl --fail http://localhost:8000/api/v1/health
curl --fail http://localhost:3000
ollama list
```

Pastikan asset preloaded DTETI sudah dihasilkan, revision yang aktif diketahui,
Qwen sudah tersedia secara lokal, dan Gemini hanya diaktifkan jika key telah
diisi sendiri oleh pengguna pada `.env`.

Tutup aplikasi berat lain, nonaktifkan notifikasi, dan buka tab cadangan:

- UI utama.
- API health.
- Screenshot/video pendek viewer yang sudah berhasil.
- Terminal dengan log dibatasi pada service terkait.

## Run-of-show 7–10 menit

### 1. Konteks — 45 detik

Jelaskan bahwa input berasal dari CityGML dan contoh demo difokuskan pada satu
bangunan logis, DTETI. Jangan menyatakan seluruh kota telah diimpor.

### 2. Health dan dataset — 45 detik

Buka health/status dan tunjukkan dataset DTETI yang siap. Sebutkan provider LLM
yang sedang aktif.

### 3. Viewer 3D — 2 menit

Muat viewer, orbit dan zoom, lalu pilih DTETI. Tunjukkan highlight terpisah dari
geometry serta inspector metadata/provenance.

### 4. UI bilingual — 30 detik

Ubah Indonesia → English → Indonesia dan tunjukkan bahwa selection/viewer tetap
stabil.

### 5. Copilot Qwen lokal — 2 menit

Pilih `Lokal — Qwen`, lalu tanyakan:

> Ringkas dataset DTETI dan jelaskan bangunan yang sedang saya pilih.

Tunjukkan bahwa jawaban berbahasa Indonesia dan berasal dari semantic tools,
bukan akses SQL bebas.

### 6. Gemini opsional — 1 menit

Hanya jika health hijau dan key sudah dikonfigurasi, pilih `Cloud — Gemini` dan
ulang pertanyaan ringkas. Jelaskan bahwa pemilihan cloud bersifat eksplisit.

### 7. Penutup — 45 detik

Tegaskan nilai demo: identity-preserving 3D view, metadata terstruktur, bilingual
interaction, serta pilihan AI lokal/cloud. Jelaskan singkat fitur production
hardening yang dilanjutkan setelah demo.

## Fallback yang jujur

### Live import gagal

Jangan mencoba memperbaiki pipeline di depan audiens. Gunakan revision DTETI
preloaded yang sebelumnya telah divalidasi. Katakan bahwa live import sedang
dikeraskan, sementara viewer memakai output pipeline yang sudah diproses.

### Viewer gagal memuat

Refresh satu kali. Jika tetap gagal, buka screenshot/video cadangan dan API
metadata. Catat error setelah sesi; jangan mengganti dengan geometry palsu.

### Qwen lambat atau unavailable

Tunjukkan status provider. Jika Gemini sehat, pilih Gemini secara eksplisit dan
jelaskan perpindahannya. Bila tidak, tampilkan semantic endpoint langsung dan
lanjutkan demo tanpa membuat jawaban palsu.

### Gemini gagal

Kembali ke Qwen. Gemini adalah provider opsional dan tidak boleh menjadi
dependency keberhasilan demo.

### Database/service gagal

Jangan menjalankan command destruktif. Ambil:

```bash
docker compose ps
docker compose logs --tail=100 api worker db redis web
```

Gunakan capture cadangan bila recovery tidak selesai dalam dua menit.

## Batas klaim

Pada demo, jangan mengklaim:

- platform production-ready;
- seluruh CityGML telah terimpor;
- semua format ekspor sudah divalidasi;
- full offline operation ketika Gemini dipilih;
- release gate `SHIP`;
- keamanan/skalabilitas yang belum diuji.

Klaim hanya perilaku yang benar-benar diamati pada rehearsal terakhir.
