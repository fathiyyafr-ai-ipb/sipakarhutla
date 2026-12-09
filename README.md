# Sipakarhutla: Dashboard Pemantauan Karhutla

Sipakarhutla adalah dashboard web full-stack untuk memantau kejadian kebakaran hutan dan lahan (karhutla) di Kalimantan serta mengklasifikasikan tingkat keparahannya (**Rendah**, **Sedang**, **Tinggi**) menggunakan model CNN yang dilatih pada data citra satelit Indonesia.

## Struktur Repositori

- `backend/` — Backend aktif (FastAPI, Python 3.12, inferensi CNN berbasis NumPy murni, GeoTIFF via `tifffile`, basis data PostgreSQL atau SQLite).
  - `main.py` merakit aplikasi; rute API per domain ada di `rute/` (`auth`, `dashboard`, `insiden`, `unggah`, `titik`, `verifikasi`, `pengguna`), bagian bersama di `umum.py`.
  - `store.py` (skema & data), `db.py` (PostgreSQL/SQLite), `penyimpanan.py` (berkas), `scenes.py` (GeoTIFF), `model.py` (CNN), `konfigurasi.py` (env).
- `frontend/` — Antarmuka web pengguna (React 19, TypeScript, Vite, React Router, Recharts, Lucide).
  - `data/` — bobot model `model_indo.npz`, enam citra GeoTIFF contoh `K00x_*_data.tif`, ringkasan pelatihan, dan nama titik contoh.
- `frontend/src/` — halaman di `pages/`, komponen di `components/`, akses API di `api.ts`/`hooks.ts`, konfigurasi server (mode demo, ambang keyakinan) di `konfigurasi.ts`.
- `riset/` — Notebook pelatihan data Indonesia (`03_latih_uji_data_Indonesia.ipynb`) dan spesifikasi teknis (`PROMPT.md`).
- `tools/daftar_titik_seed.py` — Mencetak daftar 36 titik contoh (untuk menamai titik di `nama_titik_contoh.json`).
- `arsip/` — Bahan pembanding yang tidak dipakai aplikasi: checkpoint PyTorch asli `model_indo.pt`, prototipe awal, dan skrip `bandingkan_backend.py` (lihat `arsip/README.md`).
- `api/index.py` — Sisa entri Vercel lama; deploy kini memakai `services` di `vercel.json` (`backend/main.py`).

Deploy Vercel hanya mengunggah yang dibutuhkan; `arsip/`, `riset/`, `tools/`, dan tes
dikecualikan lewat `.vercelignore`.

---

## Cara Menjalankan

### 1. Menjalankan Backend
Prasyarat: Python 3.12

```powershell
# Aktifkan virtual environment
.\.venv\Scripts\Activate.ps1

# Pasang dependensi
pip install -r backend\requirements.txt

# Jalankan server FastAPI
uvicorn backend.main:app --reload --port 8000
```
Server backend akan berjalan di `http://127.0.0.1:8000` (dokumentasi API interaktif tersedia di `/docs`).

### 2. Menjalankan Frontend
Prasyarat: Node.js (v18+)

```powershell
cd frontend
npm install
npm run dev
```
Buka browser di `http://localhost:5173`. Request `/api/*` secara otomatis diarahkan ke backend (port 8000) melalui konfigurasi proxy Vite.

---

## Basis Data

Backend memilih basis data otomatis:

- **PostgreSQL** bila variabel lingkungan `DATABASE_URL` (atau `POSTGRES_URL`) diisi. Wajib untuk
  deployment Vercel supaya data tidak hilang; bisa memakai Neon atau Supabase (paket gratis).
  Isi `DATABASE_URL` di *Project Settings → Environment Variables* Vercel, misalnya
  `postgresql://user:sandi@host/dbname?sslmode=require`. Untuk Supabase, pakai URL *pooler*
  (tombol **Connect**): *Session pooler* (port 5432) maupun *Transaction pooler* (port 6543)
  sama-sama didukung. Koneksi langsung Supabase memakai IPv6 dan umumnya tidak terjangkau dari
  Vercel. Fungsi Vercel dijalankan di Singapura (`"regions": ["sin1"]` di `vercel.json`) agar
  dekat dengan basis data; samakan bila region Supabase berbeda.
- **SQLite** (`backend/data/sipakarhutla.db`) bila `DATABASE_URL` kosong — untuk pengembangan lokal.
  File ini tidak ikut Git (`.gitignore`).

Tabel dibuat dan diisi data contoh (2 akun demo + 6 kejadian + 36 titik) otomatis saat backend
pertama kali berjalan pada basis data yang kosong.

Hak akses per peran:

| Tindakan | Petugas | Ahli |
|---|---|---|
| Melihat dashboard, kejadian, titik, antrean verifikasi | ✓ | ✓ |
| Menambah/mengubah/menghapus kejadian & titik, mengganti citra | ✓ | ✓ |
| Membuat, mengubah, atau menghapus keputusan verifikasi | — | ✓ |
| Mengelola pengguna (menu **Pengguna**) | — | ✓ |

### Gambar kejadian

Saat menambah atau mengubah kejadian ada dua jenis gambar:

- **Foto area pasca karhutla** (JPG/PNG/WebP) — hanya untuk tampilan di kartu dan detail
  kejadian; **tidak** mengubah hasil model. Diperkecil di browser, lalu disimpan sebagai JPEG
  ≤ 1600 px tanpa metadata (EXIF/GPS).
- **Citra GeoTIFF untuk model** — file `.tif` hasil skrip Earth Engine Sipakarhutla (6 pita:
  R, G, B 0-255, kelas 1-3, dNBR×1000, MODIS; UTM; resolusi 10 m), maksimal 50 MB dan
  15 juta piksel (±38 × 38 km). Dipakai
  untuk kejadian baru di luar enam area bawaan, atau untuk mengganti citra kejadian (mis. yang
  lebih bebas awan). Saat diganti, semua titik kejadian itu diklasifikasi ulang dan keputusan
  ahlinya dihapus; bila ada titik di luar citra baru, penggantian dibatalkan.

### Penyimpanan berkas

Isi gambar **tidak** disimpan di basis data; basis data hanya menyimpan kuncinya
(tabel `citra_unggahan` dan `foto_kejadian`). Berkasnya disimpan di:

- **Supabase Storage** bila `SUPABASE_URL` dan kunci rahasia (`SUPABASE_SECRET_KEY` atau
  `SUPABASE_SERVICE_ROLE_KEY`) diisi — **wajib di Vercel**, karena disk Vercel tidak permanen. Bucket privat `sipakarhutla` dibuat otomatis
  (nama lain lewat `SUPABASE_BUCKET`). Browser mengunggah GeoTIFF langsung ke Supabase lewat URL
  bertanda tangan, jadi tidak kena batas badan permintaan Vercel (±4,5 MB). Foto ditampilkan
  lewat tautan bertanda tangan yang berlaku 1 jam.
- **Folder lokal** `backend/data/berkas/` (atau `SIPAKARHUTLA_BERKAS`) bila variabel Supabase
  kosong — untuk laptop. Folder ini tidak ikut Git.

Isi di Vercel (*Project Settings → Environment Variables*), dari dashboard Supabase
(*Project Settings → API*):

| Variabel | Isi |
|---|---|
| `SUPABASE_URL` | URL proyek, mis. `https://abcd1234.supabase.co` |
| `SUPABASE_SECRET_KEY` | kunci baru *secret* (`sb_secret_...`, *Project Settings → API Keys*) — diutamakan bila diisi |
| `SUPABASE_SERVICE_ROLE_KEY` | kunci lama *service_role* (JWT). Supabase menghentikannya awal 2027: buat *secret key*, isi `SUPABASE_SECRET_KEY`, uji di Preview, lalu hapus variabel ini |
| `SUPABASE_BUCKET` | opsional, default `sipakarhutla` |

Data dari versi lama (isi berkas di tabel `scene_files`/`incident_photos`) dipindahkan
otomatis ke penyimpanan berkas saat backend pertama kali berjalan.

Waktu (dibuat, diunggah, diverifikasi) disimpan dalam UTC berakhiran `Z` dan ditampilkan
dalam zona waktu browser pengguna. Data lama tanpa `Z` ditampilkan apa adanya.

### Menjalankan tes

```powershell
pip install -r requirements-dev.txt
python -m pytest backend/tests -q
```

Setiap tes dijalankan pada SQLite dan, bila `pgserver` terpasang, juga pada PostgreSQL tertanam.
`pgserver` belum tersedia untuk Python 3.14; pakai virtualenv Python 3.12 untuk tes PostgreSQL.

## Keamanan & Variabel Lingkungan Produksi

Mode produksi aktif otomatis di Vercel (env `VERCEL`), atau dengan `SIPAKARHUTLA_PRODUKSI=1`.

| Variabel | Wajib? | Isi |
|---|---|---|
| `SESSION_SECRET` | **Wajib di produksi** | Teks acak ≥ 32 karakter untuk menandatangani cookie sesi. Buat dengan `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Tanpa ini backend menolak berjalan. Mengganti nilainya membuat semua sesi lama tidak berlaku. |
| `AHLI_AWAL_USERNAME`, `AHLI_AWAL_PASSWORD` | Hanya untuk basis data kosong di produksi | Akun ahli pertama (sandi ≥ 8 karakter). Setelah masuk, buat akun lain lewat menu **Pengguna**. |
| `SIPAKARHUTLA_DEMO` | Opsional | `1` = buat & tampilkan akun demo; `0` = matikan. Bawaan: aktif di laptop, mati di produksi. |
| `CORS_ORIGINS` | Opsional | Daftar origin lain (dipisah koma) yang boleh memanggil API dengan cookie. Kosongkan bila frontend dan API satu domain (bawaan Vercel & proxy Vite). |

Di produksi cookie sesi dikirim dengan atribut `Secure` (hanya HTTPS), dan galat server tidak
lagi menampilkan detail teknis ke browser (detailnya hanya ada di log).

## Akun Demo

Hanya dibuat dan ditampilkan di layar masuk bila mode demo aktif (bawaan di laptop):

- **Petugas Lapangan**: `petugas` / `petugas123`
- **Ahli Karhutla**: `ahli` / `ahli123`

> Basis data produksi yang **sudah** berisi akun demo tidak diubah otomatis. Ganti kata sandi
> atau hapus akun `petugas`/`ahli` lewat menu **Pengguna** setelah membuat akun ahli sendiri.
