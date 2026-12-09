"""Basis data (PostgreSQL atau SQLite): skema, akun demo, penyemaian titik, dan
fungsi bersama untuk menyimpan titik."""

import base64
import hashlib
import hmac
import json
import math
import os
import random
import re
import secrets
import time
import uuid
from io import BytesIO
from pathlib import Path

import numpy as np
import utm

try:
    from . import db as dbmod
    from . import konfigurasi
    from . import penyimpanan
    from . import scenes
    from .model import AMBANG_KEYAKINAN, KELAS, MODEL_NAMA, klasifikasi_patch
except ImportError:
    import db as dbmod
    import konfigurasi
    import penyimpanan
    import scenes
    from model import AMBANG_KEYAKINAN, KELAS, MODEL_NAMA, klasifikasi_patch

IntegrityError = dbmod.IntegrityError

DATA_DIR = Path(__file__).resolve().parent / "data"
NAMA_TITIK_CONTOH = DATA_DIR / "nama_titik_contoh.json"

# Dua titik yang berjarak kurang dari ini (meter) dianggap duplikat.
JARAK_DUPLIKAT_M = 30
# Berapa kali pembuatan kode + INSERT diulang bila bentrok UNIQUE pada points.kode.
MAKS_PERCOBAAN_KODE = 3
# Awalan kode untuk titik yang tidak terkait kejadian mana pun.
AWALAN_TANPA_KEJADIAN = "T"

# Foto dikirim lewat API (sudah diperkecil di browser); GeoTIFF diunggah langsung ke
# penyimpanan berkas (lihat penyimpanan.py), batasnya penyimpanan.aktif().batas_byte.
MAKS_FOTO_BYTE = 4 * 1024 * 1024
FOTO_SISI_MAKS = 1600

DB_PATH = Path(
    os.environ.get(
        "SIPAKARHUTLA_DB",
        "/tmp/sipakarhutla.db"
        if os.environ.get("VERCEL")
        else str(Path(__file__).resolve().parent / "data" / "sipakarhutla.db"),
    )
)

SKEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  nama TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('petugas','ahli')),
  password_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  dibuat TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS incidents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kode TEXT UNIQUE NOT NULL,
  nama TEXT NOT NULL,
  tahun INTEGER NOT NULL,
  provinsi TEXT NOT NULL,
  lat REAL NOT NULL,
  lon REAL NOT NULL,
  cakupan_ha REAL NOT NULL,
  scene TEXT NOT NULL,
  ringkasan TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS points (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  insiden_id INTEGER NOT NULL REFERENCES incidents(id),
  kode TEXT UNIQUE NOT NULL,
  nama TEXT NOT NULL,
  lat REAL NOT NULL,
  lon REAL NOT NULL,
  scene TEXT NOT NULL,
  catatan TEXT NOT NULL,
  dibuat TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS classifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  point_id INTEGER UNIQUE NOT NULL REFERENCES points(id),
  kelas TEXT NOT NULL,
  probabilitas TEXT NOT NULL,
  keyakinan REAL NOT NULL,
  status TEXT NOT NULL,
  label_referensi TEXT NOT NULL,
  dnbr REAL NOT NULL,
  modis INTEGER NOT NULL,
  model TEXT NOT NULL,
  dibuat TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS foto_kejadian (
  insiden_id INTEGER PRIMARY KEY REFERENCES incidents(id),
  lokasi TEXT NOT NULL,
  lebar INTEGER NOT NULL,
  tinggi INTEGER NOT NULL,
  diunggah TEXT NOT NULL,
  oleh TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS citra_unggahan (
  kode TEXT PRIMARY KEY,
  nama TEXT NOT NULL,
  tahun INTEGER NOT NULL,
  lokasi TEXT UNIQUE NOT NULL,
  ukuran INTEGER NOT NULL,
  diunggah TEXT NOT NULL,
  oleh TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS verifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  classification_id INTEGER NOT NULL REFERENCES classifications(id),
  user_id INTEGER NOT NULL REFERENCES users(id),
  kelas_final TEXT NOT NULL,
  catatan TEXT NOT NULL,
  keputusan TEXT NOT NULL,
  dibuat TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_points_insiden ON points (insiden_id);
CREATE INDEX IF NOT EXISTS idx_points_lokasi ON points (lat, lon);
CREATE INDEX IF NOT EXISTS idx_points_scene ON points (scene);
CREATE INDEX IF NOT EXISTS idx_incidents_scene ON incidents (scene);
CREATE INDEX IF NOT EXISTS idx_verifications_klasifikasi ON verifications (classification_id, id);
CREATE INDEX IF NOT EXISTS idx_verifications_user ON verifications (user_id);
CREATE INDEX IF NOT EXISTS idx_classifications_status ON classifications (status);
"""


def koneksi():
    """Pakai sebagai `with store.koneksi() as db:` — commit otomatis, lalu ditutup.

    PostgreSQL bila DATABASE_URL (atau POSTGRES_URL) diisi, selain itu SQLite di DB_PATH.
    """
    return dbmod.sesi(DB_PATH)


def jenis_db():
    return "postgres" if dbmod.url_postgres() else "sqlite"


def sekarang():
    """Waktu sekarang dalam UTC, format ISO 8601 dengan akhiran Z (mis. 2026-12-09T03:15:00Z).

    Disimpan dalam UTC supaya sama di laptop (WIB/WITA) maupun Vercel (UTC); browser
    mengubahnya ke zona waktu pengguna saat ditampilkan. Data lama tanpa akhiran Z
    tetap dibaca apa adanya."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def hash_password(password: str, salt: bytes | None = None):
    salt = salt or os.urandom(16)
    kunci = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000)
    return f"{salt.hex()}${kunci.hex()}"


def cocok_password(password: str, tersimpan: str):
    salt_hex, _ = tersimpan.split("$", 1)
    return secrets.compare_digest(hash_password(password, bytes.fromhex(salt_hex)), tersimpan)


_initialized = False


def ensure_initialized():
    global _initialized
    if not _initialized:
        _initialized = True
        try:
            init_db()
        except Exception:
            _initialized = False
            raise


def init_db():
    with koneksi() as db:
        # PostgreSQL: cegah dua instance serverless menyemai bersamaan.
        db.kunci(dbmod.KUNCI_INIT)
        db.skema(SKEMA)
        dipindah = _migrasi_berkas(db)
        if db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            db.executemany(
                "INSERT INTO users (username, nama, role, password_hash) VALUES (?,?,?,?)",
                _akun_awal(),
            )
            _seed(db)
    if dipindah and jenis_db() == "sqlite":
        dbmod.vacuum_sqlite(DB_PATH)  # kembalikan ruang bekas isi berkas ke sistem


AKUN_DEMO = (
    ("petugas", "Rani Petugas Lapangan", "petugas", "petugas123"),
    ("ahli", "Dr. Bima Ahli Karhutla", "ahli", "ahli123"),
)


def _akun_awal():
    """Akun untuk basis data kosong: akun demo (mode demo), atau satu akun ahli dari
    env AHLI_AWAL_USERNAME/AHLI_AWAL_PASSWORD (produksi)."""
    if konfigurasi.mode_demo():
        return [(u, n, r, hash_password(p)) for u, n, r, p in AKUN_DEMO]
    awal = konfigurasi.ahli_awal()
    if awal is None:
        raise konfigurasi.KonfigurasiSalah(
            "Basis data belum punya akun dan mode demo mati. Isi AHLI_AWAL_USERNAME dan "
            "AHLI_AWAL_PASSWORD untuk membuat akun ahli pertama (atau SIPAKARHUTLA_DEMO=1)."
        )
    username, password = awal
    return [(username, "Ahli Karhutla", "ahli", hash_password(password))]


def _migrasi_berkas(db):
    """Versi lama menyimpan isi GeoTIFF/foto di basis data (scene_files, incident_photos,
    upload_chunks). Pindahkan ke penyimpanan berkas, simpan kuncinya saja, lalu hapus
    tabel lama. Aman dijalankan berulang. Hasil: True bila ada yang dipindah."""
    p = penyimpanan.aktif()
    dipindah = False
    if db.ada_tabel("scene_files"):
        for r in db.execute("SELECT kode, nama, tahun, data, diunggah, oleh FROM scene_files").fetchall():
            if db.execute("SELECT 1 FROM citra_unggahan WHERE kode = ?", (r["kode"],)).fetchone():
                continue
            data = bytes(r["data"])
            kunci = penyimpanan.kunci_baru("citra", "tif")
            p.simpan(kunci, data, "image/tiff")
            db.execute(
                "INSERT INTO citra_unggahan (kode, nama, tahun, lokasi, ukuran, diunggah, oleh)"
                " VALUES (?,?,?,?,?,?,?)",
                (r["kode"], r["nama"], r["tahun"], kunci, len(data), r["diunggah"], r["oleh"]),
            )
        db.execute("DROP TABLE scene_files")
        dipindah = True
    if db.ada_tabel("incident_photos"):
        for r in db.execute(
            "SELECT insiden_id, data, lebar, tinggi, diunggah, oleh FROM incident_photos"
        ).fetchall():
            if db.execute("SELECT 1 FROM foto_kejadian WHERE insiden_id = ?", (r["insiden_id"],)).fetchone():
                continue
            kunci = penyimpanan.kunci_baru("foto", "jpg")
            p.simpan(kunci, bytes(r["data"]), "image/jpeg")
            db.execute(
                "INSERT INTO foto_kejadian (insiden_id, lokasi, lebar, tinggi, diunggah, oleh) VALUES (?,?,?,?,?,?)",
                (r["insiden_id"], kunci, r["lebar"], r["tinggi"], r["diunggah"], r["oleh"]),
            )
        db.execute("DROP TABLE incident_photos")
        dipindah = True
    if db.ada_tabel("upload_chunks"):
        db.execute("DROP TABLE upload_chunks")
        dipindah = True
    return dipindah


def _kandidat(scene, rng, per_kelas=4, maks_percobaan=4000):
    data = scenes.muat(scene)
    k = data.kelas
    rgb = data.rgb
    hasil = {0: [], 1: [], 2: []}
    dipakai = set()
    percobaan = 0
    while percobaan < maks_percobaan and any(len(v) < per_kelas for v in hasil.values()):
        percobaan += 1
        baris = rng.randrange(24, scene.tinggi - 24)
        kolom = rng.randrange(24, scene.lebar - 24)
        if (baris // 6, kolom // 6) in dipakai:
            continue
        if k[baris, kolom] not in (1, 2, 3):
            continue
        win_k = k[baris - 15 : baris + 16, kolom - 15 : kolom + 16]
        win_rgb = rgb[baris - 15 : baris + 16, kolom - 15 : kolom + 16]
        valid = (win_k > 0) & (win_rgb.sum(axis=-1) > 0)
        if valid.mean() < scenes.MIN_VALID:
            continue
        suara = np.bincount(win_k[valid], minlength=4)
        label = int(np.argmax(suara[1:]))
        if suara[1:].sum() == 0 or suara[label + 1] / valid.sum() < 0.5:
            continue
        if len(hasil[label]) >= per_kelas:
            continue
        try:
            titik = scenes.ekstrak(scene, baris, kolom)
        except (scenes.TitikDiLuar, scenes.KualitasRendah):
            continue
        dipakai.add((baris // 6, kolom // 6))
        hasil[titik["label_index"]].append(titik)
    return [(t["label_index"], t) for daftar in hasil.values() for t in daftar]


def _seed(db):
    rng = random.Random(20231123)
    nama_contoh = _muat_nama_contoh()
    for scene in scenes.SCENES.values():
        kandidat = _kandidat(scene, rng)
        if not kandidat:
            continue
        prediksi = klasifikasi_patch([t["patch"] for _, t in kandidat])

        pilihan = []
        for label in (0, 1, 2):
            kelompok = [
                (i, t) for i, (lb, t) in enumerate(kandidat) if lb == label
            ]
            if not kelompok:
                continue
            urut = sorted(kelompok, key=lambda it: prediksi[it[0]]["keyakinan"])
            pilihan.append(urut[0])
            if len(urut) > 2:
                pilihan.append(urut[-1])
        if not pilihan:
            continue

        insiden_id = simpan_insiden(
            db,
            scene,
            kode=scene.kode,
            nama=f"Area {scene.kode}",
            tahun=scene.tahun,
            provinsi="Kalimantan",
            ringkasan="Area contoh dari dataset Sipakarhutla. Prediksi dihitung model CNN pada citra "
            "Sentinel-2 asli; titik dipilih dari patch berlabel dNBR untuk keperluan demo.",
        )

        for idx, titik in pilihan:
            lat, lon = utm.to_latlon(
                scene.x0 + (titik["kolom"] + 0.5) * scene.pixel,
                scene.y0 - (titik["baris"] + 0.5) * scene.pixel,
                scene.zona,
                northern=scene.utara,
            )
            simpan_titik(
                db,
                insiden_id=insiden_id,
                kode_insiden=scene.kode,
                nama=lambda kode: nama_contoh.get(kode, "").strip() or f"Titik contoh {kode}",
                lat=round(lat, 6),
                lon=round(lon, 6),
                scene=scene.kode,
                catatan="Titik contoh pada citra "
                f"{scene.kode}; label referensi dNBR: {KELAS[titik['label_index']]}.",
                hasil=prediksi[idx],
                titik=titik,
            )


def pusat_scene(scene):
    lat, lon = utm.to_latlon(
        scene.x0 + scene.lebar * scene.pixel / 2,
        scene.y0 - scene.tinggi * scene.pixel / 2,
        scene.zona,
        northern=scene.utara,
        strict=False,
    )
    return round(float(lat), 6), round(float(lon), 6)


def simpan_insiden(db, scene, *, kode, nama, tahun, provinsi, ringkasan):
    """INSERT kejadian untuk satu area citra; pusat & cakupan dihitung dari citra."""
    pusat_lat, pusat_lon = pusat_scene(scene)
    return db.insert(
        "INSERT INTO incidents (kode, nama, tahun, provinsi, lat, lon, cakupan_ha, scene, ringkasan)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (
            kode,
            nama,
            tahun,
            provinsi,
            round(float(pusat_lat), 6),
            round(float(pusat_lon), 6),
            scene.cakupan_ha,
            scene.kode,
            ringkasan,
        ),
    )


def hapus_titik(db, point_ids):
    """Hapus titik beserta klasifikasi dan verifikasinya. Hasil: jumlah titik terhapus."""
    ids = [int(i) for i in point_ids]
    if not ids:
        return 0
    tanda = ",".join("?" * len(ids))
    db.execute(
        "DELETE FROM verifications WHERE classification_id IN"
        f" (SELECT id FROM classifications WHERE point_id IN ({tanda}))",
        ids,
    )
    db.execute(f"DELETE FROM classifications WHERE point_id IN ({tanda})", ids)
    return db.execute(f"DELETE FROM points WHERE id IN ({tanda})", ids).rowcount


def status_dari_keyakinan(keyakinan):
    return "menunggu_ahli" if keyakinan < AMBANG_KEYAKINAN else "terverifikasi_model"


def _muat_nama_contoh():
    """Nama daerah titik seed (kode -> nama), diisi manual. Tanpa geocoding."""
    try:
        data = json.loads(NAMA_TITIK_CONTOH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, str)}


# ---------- kode titik & duplikat ----------

class TitikDuplikat(Exception):
    def __init__(self, titik_ada: str, jarak_m: float):
        super().__init__(f"Titik berdekatan dengan {titik_ada} ({jarak_m} m).")
        self.titik_ada = titik_ada
        self.jarak_m = jarak_m


def kode_berikutnya(db, insiden_id, kode_insiden):
    """Kode titik berikutnya: '<kode_insiden>-NN', NN = urutan terbesar + 1.

    Memakai angka terbesar (bukan COUNT) supaya tidak bentrok bila ada titik yang
    dihapus. Titik tanpa kejadian memakai awalan 'T' dengan urutan sendiri.
    """
    awalan = kode_insiden if insiden_id is not None and kode_insiden else AWALAN_TANPA_KEJADIAN
    pola = re.compile(rf"^{re.escape(awalan)}-(\d+)$")
    terbesar = 0
    for row in db.execute(
        "SELECT kode FROM points WHERE kode LIKE ? ESCAPE '\\'",
        (awalan.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "-%",),
    ):
        cocok = pola.match(row["kode"])
        if cocok:
            terbesar = max(terbesar, int(cocok.group(1)))
    return f"{awalan}-{terbesar + 1:02d}"


def jarak_m(lat1, lon1, lat2, lon2):
    """Jarak haversine dalam meter."""
    r = 6_371_008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def cari_titik_dekat(db, lat, lon, batas_m=None, kecuali_id=None):
    """Titik terdekat dalam jarak JARAK_DUPLIKAT_M, atau None.

    `kecuali_id` dilewati (dipakai saat memindahkan titik itu sendiri).
    Hasil: {"id", "kode", "jarak_m"}.
    """
    batas_m = JARAK_DUPLIKAT_M if batas_m is None else batas_m
    # Saring kasar dengan kotak lintang/bujur, lalu hitung haversine.
    dlat = batas_m / 111_000 * 1.5
    dlon = dlat / max(math.cos(math.radians(lat)), 0.01)
    terdekat = None
    for row in db.execute(
        "SELECT id, kode, lat, lon FROM points"
        " WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
        (lat - dlat, lat + dlat, lon - dlon, lon + dlon),
    ):
        if kecuali_id is not None and row["id"] == kecuali_id:
            continue
        d = jarak_m(lat, lon, row["lat"], row["lon"])
        if d < batas_m and (terdekat is None or d < terdekat["jarak_m"]):
            terdekat = {"id": row["id"], "kode": row["kode"], "jarak_m": d}
    if terdekat:
        terdekat["jarak_m"] = round(terdekat["jarak_m"], 1)
    return terdekat


def simpan_titik(
    db, *, insiden_id, kode_insiden, nama, lat, lon, scene, catatan, hasil, titik, cek_duplikat=False
):
    """Buat kode + INSERT titik dan klasifikasinya secara atomik.

    `nama` boleh string atau fungsi kode -> nama. Kunci tulis diambil sebelum kode
    dihitung (SQLite: BEGIN IMMEDIATE; PostgreSQL: advisory lock). Bila koneksi
    sudah dalam transaksi (mis. saat seed), dipakai SAVEPOINT. Galat UNIQUE pada
    points.kode diulang paling banyak MAKS_PERCOBAAN_KODE kali.

    Hasil: (point_id, kode, klasifikasi_id, status).
    """
    milik_sendiri = not db.in_transaction
    for percobaan in range(1, MAKS_PERCOBAAN_KODE + 1):
        if milik_sendiri:
            db.mulai_tulis()
        else:
            db.execute("SAVEPOINT simpan_titik")
        try:
            db.kunci(dbmod.KUNCI_KODE_TITIK)
            if cek_duplikat:
                dekat = cari_titik_dekat(db, lat, lon)
                if dekat:
                    raise TitikDuplikat(dekat["kode"], dekat["jarak_m"])
            kode = kode_berikutnya(db, insiden_id, kode_insiden)
            point_id = db.insert(
                "INSERT INTO points (insiden_id, kode, nama, lat, lon, scene, catatan, dibuat)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (
                    insiden_id,
                    kode,
                    nama(kode) if callable(nama) else nama,
                    lat,
                    lon,
                    scene,
                    catatan,
                    sekarang(),
                ),
            )
            status = status_dari_keyakinan(hasil["keyakinan"])
            klasifikasi_id = db.insert(
                "INSERT INTO classifications (point_id, kelas, probabilitas, keyakinan, status,"
                " label_referensi, dnbr, modis, model, dibuat)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    point_id,
                    hasil["kelas"],
                    json.dumps(hasil["probabilitas"]),
                    hasil["keyakinan"],
                    status,
                    KELAS[titik["label_index"]],
                    titik["dnbr"],
                    1 if titik["modis"] else 0,
                    MODEL_NAMA,
                    sekarang(),
                ),
            )
        except BaseException as exc:
            if milik_sendiri:
                db.rollback()
            else:
                db.execute("ROLLBACK TO simpan_titik")
                db.execute("RELEASE simpan_titik")
            bentrok_kode = isinstance(exc, IntegrityError) and _bentrok_kode_titik(exc)
            if bentrok_kode and percobaan < MAKS_PERCOBAAN_KODE:
                continue
            raise
        if milik_sendiri:
            db.commit()
        else:
            db.execute("RELEASE simpan_titik")
        return point_id, kode, klasifikasi_id, status


# ---------- citra unggahan (GeoTIFF di penyimpanan berkas) ----------

POLA_KUNCI_CITRA = re.compile(r"citra/[a-f0-9]{32}\.tif")


def _pemuat_scene(kode):
    """Muat scene unggahan: kuncinya dari basis data, berkasnya dari penyimpanan."""
    with koneksi() as db:
        row = db.execute("SELECT nama, tahun, lokasi FROM citra_unggahan WHERE kode = ?", (kode,)).fetchone()
    if not row:
        return None
    path = penyimpanan.aktif().path_lokal(row["lokasi"])
    return scenes.baca_scene(kode, path, row["tahun"], nama=row["nama"])


scenes.pasang_pemuat(_pemuat_scene)


def scene_kandidat(db):
    """Scene dari semua kejadian (untuk deteksi area otomatis dari koordinat)."""
    hasil = []
    for row in db.execute("SELECT DISTINCT scene FROM incidents ORDER BY scene"):
        try:
            hasil.append(scenes.ambil(row["scene"]))
        except (KeyError, penyimpanan.GagalPenyimpanan):
            continue  # citra hilang/tak terjangkau tidak menghalangi deteksi area lain
    return hasil


def siapkan_citra(lokasi: str, *, tahun, nama):
    """Validasi GeoTIFF yang sudah diunggah ke penyimpanan (kunci `lokasi`).
    Hasil: Scene dengan kode baru. Belum dicatat di basis data: panggil simpan_citra
    setelah semua pemeriksaan lolos. Galat: scenes.CitraTidakValid."""
    if not POLA_KUNCI_CITRA.fullmatch(lokasi or ""):
        raise scenes.CitraTidakValid("Kunci unggahan tidak valid.")
    p = penyimpanan.aktif()
    try:
        path = p.path_lokal(lokasi)
    except penyimpanan.BerkasTidakAda as exc:
        raise scenes.CitraTidakValid("File citra belum terunggah; ulangi unggah.") from exc
    if path.stat().st_size > p.batas_byte:
        raise scenes.CitraTidakValid(f"File citra lebih dari {p.batas_byte // (1024 * 1024)} MB.")
    kode = "U" + uuid.uuid4().hex[:10].upper()
    try:
        scene = scenes.baca_scene(kode, path, tahun, nama=nama)
        scenes.validasi(scene)
    except scenes.CitraTidakValid:
        raise
    except Exception as exc:
        raise scenes.CitraTidakValid(
            "File bukan GeoTIFF yang bisa dibaca. Pakai file .tif hasil ekspor skrip Earth Engine."
        ) from exc
    scenes.daftarkan(scene)
    return scene


def simpan_citra(db, scene, lokasi: str, oleh: str):
    db.execute(
        "INSERT INTO citra_unggahan (kode, nama, tahun, lokasi, ukuran, diunggah, oleh) VALUES (?,?,?,?,?,?,?)",
        (scene.kode, scene.nama, scene.tahun, lokasi, Path(scene.path).stat().st_size, sekarang(), oleh),
    )


def lupakan_scene(scene):
    if scene is not None and scene.kode not in scenes.SCENES:
        scenes.lupakan(scene.kode)


def buang_berkas(kunci_list):
    """Hapus berkas dari penyimpanan (setelah basis data di-commit). Galat diabaikan:
    berkas yatim tidak merusak data, hanya memakan ruang."""
    for kunci in kunci_list:
        if not kunci:
            continue
        try:
            penyimpanan.aktif().hapus(kunci)
        except penyimpanan.GagalPenyimpanan:
            pass


def hapus_citra_bila_yatim(db, kode):
    """Hapus catatan citra unggahan yang tidak lagi dipakai kejadian mana pun.
    Hasil: daftar kunci berkas untuk dibuang setelah commit (buang_berkas)."""
    if kode in scenes.SCENES:
        return []
    if db.execute("SELECT 1 FROM incidents WHERE scene = ?", (kode,)).fetchone():
        return []
    row = db.execute("SELECT lokasi FROM citra_unggahan WHERE kode = ?", (kode,)).fetchone()
    db.execute("DELETE FROM citra_unggahan WHERE kode = ?", (kode,))
    scenes.lupakan(kode)
    return [row["lokasi"]] if row else []


# ---------- foto kejadian ----------

class FotoTidakValid(ValueError):
    pass


def olah_foto(data: bytes):
    """Ubah foto unggahan menjadi JPEG ≤ FOTO_SISI_MAKS px, tanpa metadata (EXIF/GPS).
    Hasil: (jpeg_bytes, lebar, tinggi)."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if len(data) > MAKS_FOTO_BYTE:
        raise FotoTidakValid("Foto lebih dari 4 MB.")
    try:
        with Image.open(BytesIO(data)) as cek:
            if cek.format not in ("JPEG", "PNG", "WEBP"):
                raise FotoTidakValid("Format foto harus JPG, PNG, atau WebP.")
            cek.verify()
        with Image.open(BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img)
            img = img.convert("RGB")
            img.thumbnail((FOTO_SISI_MAKS, FOTO_SISI_MAKS))
            out = BytesIO()
            img.save(out, format="JPEG", quality=85, optimize=True)
            return out.getvalue(), img.width, img.height
    except FotoTidakValid:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise FotoTidakValid("File bukan foto yang bisa dibaca.") from exc


def simpan_foto(db, insiden_id, jpeg: bytes, lebar, tinggi, oleh):
    """Simpan foto ke penyimpanan dan catat kuncinya. Hasil: (diunggah, kunci lama untuk dibuang)."""
    kunci = penyimpanan.kunci_baru("foto", "jpg")
    penyimpanan.aktif().simpan(kunci, jpeg, "image/jpeg")
    lama = hapus_foto(db, insiden_id)
    diunggah = sekarang()
    db.execute(
        "INSERT INTO foto_kejadian (insiden_id, lokasi, lebar, tinggi, diunggah, oleh) VALUES (?,?,?,?,?,?)",
        (insiden_id, kunci, lebar, tinggi, diunggah, oleh),
    )
    return diunggah, lama


def hapus_foto(db, insiden_id):
    """Hapus catatan foto. Hasil: daftar kunci berkas untuk dibuang setelah commit."""
    row = db.execute("SELECT lokasi FROM foto_kejadian WHERE insiden_id = ?", (insiden_id,)).fetchone()
    db.execute("DELETE FROM foto_kejadian WHERE insiden_id = ?", (insiden_id,))
    return [row["lokasi"]] if row else []


# ---------- klasifikasi ulang ----------

def klasifikasi_ulang(db, titik_rows, scene):
    """Klasifikasi ulang titik pada scene (mis. citra baru). Semua titik harus bisa
    diekstrak; bila tidak, ValueError berisi daftar kode bermasalah dan tidak ada yang diubah.
    Verifikasi lama titik-titik itu dihapus. Hasil: (jumlah titik, verifikasi dihapus)."""
    siap, gagal = [], []
    for t in titik_rows:
        posisi = scenes.baris_kolom(scene, t["lat"], t["lon"])
        if posisi is None:
            gagal.append(f"{t['kode']} (di luar citra)")
            continue
        try:
            siap.append((t, scenes.ekstrak(scene, *posisi)))
        except scenes.TitikDiLuar:
            gagal.append(f"{t['kode']} (terlalu dekat tepi citra)")
        except scenes.KualitasRendah:
            gagal.append(f"{t['kode']} (piksel valid kurang)")
    if gagal:
        raise ValueError(
            "Citra baru tidak bisa menilai titik " + ", ".join(gagal)
            + ". Pindahkan atau hapus titik itu dulu, atau pakai citra yang mencakupnya."
        )
    if not siap:
        return 0, 0
    prediksi = klasifikasi_patch([p["patch"] for _, p in siap])
    dihapus = 0
    for (t, p), hasil in zip(siap, prediksi):
        dihapus += db.execute(
            "DELETE FROM verifications WHERE classification_id = ?", (t["klasifikasi_id"],)
        ).rowcount
        db.execute(
            "UPDATE classifications SET kelas = ?, probabilitas = ?, keyakinan = ?, status = ?,"
            " label_referensi = ?, dnbr = ?, modis = ?, model = ?, dibuat = ? WHERE id = ?",
            (
                hasil["kelas"],
                json.dumps(hasil["probabilitas"]),
                hasil["keyakinan"],
                status_dari_keyakinan(hasil["keyakinan"]),
                KELAS[p["label_index"]],
                p["dnbr"],
                1 if p["modis"] else 0,
                MODEL_NAMA,
                sekarang(),
                t["klasifikasi_id"],
            ),
        )
        db.execute("UPDATE points SET scene = ? WHERE id = ?", (scene.kode, t["id"]))
    return len(siap), dihapus


def _bentrok_kode_titik(exc):
    """Galat UNIQUE pada points.kode (pesan SQLite / nama constraint PostgreSQL)."""
    pesan = str(exc)
    return "points.kode" in pesan or "points_kode_key" in pesan


# ---------- HMAC stateless token (tidak butuh DB) ----------

_SESSION_TTL = 7 * 24 * 3600  # 7 hari


def buat_token(user_dict: dict) -> str:
    """Buat signed token dari data user. Tidak menyimpan apapun ke DB."""
    payload = json.dumps({
        "id": user_dict["id"],
        "username": user_dict["username"],
        "nama": user_dict["nama"],
        "role": user_dict["role"],
        "exp": int(time.time()) + _SESSION_TTL,
    }, ensure_ascii=False, separators=(",", ":"))
    b64 = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
    tanda = hmac.new(konfigurasi.rahasia_sesi(), b64.encode(), "sha256").hexdigest()
    return f"{b64}.{tanda}"


def verifikasi_token(token: str) -> dict | None:
    """Verifikasi signed token. Tidak ada query ke DB."""
    try:
        b64, tanda = token.rsplit(".", 1)
    except ValueError:
        return None
    expected = hmac.new(konfigurasi.rahasia_sesi(), b64.encode(), "sha256").hexdigest()
    if not secrets.compare_digest(tanda, expected):
        return None
    # padding base64
    pad = 4 - len(b64) % 4
    try:
        payload = json.loads(base64.urlsafe_b64decode(b64 + "=" * pad))
    except Exception:
        return None
    if payload.get("exp", 0) < int(time.time()):
        return None
    return payload


# ---------- fungsi lama (dipertahankan sebagai no-op agar tidak error) ----------

def buat_sesi(db, user_id):
    """Deprecated: gunakan buat_token() sebagai gantinya."""
    return buat_token({"id": user_id, "username": "", "nama": "", "role": "petugas"})


def hapus_sesi(db, token):
    """Deprecated: token HMAC tidak disimpan di DB, tidak perlu dihapus."""
    pass
