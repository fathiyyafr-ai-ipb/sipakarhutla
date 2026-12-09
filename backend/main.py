"""API Sipakarhutla + penyajian SPA React."""

import json
import logging
import os
import re
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response as RawResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

try:
    from . import konfigurasi, penyimpanan, scenes, store
    from .model import AMBANG_KEYAKINAN, KELAS, MODEL_NAMA, klasifikasi_patch, model
except ImportError:
    import konfigurasi
    import penyimpanan
    import scenes
    import store
    from model import AMBANG_KEYAKINAN, KELAS, MODEL_NAMA, klasifikasi_patch, model

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "frontend" / "dist"
DATA_DIR = Path(os.environ.get("SIPAKARHUTLA_DATA", str(Path(__file__).resolve().parent / "data")))
RINGKASAN = DATA_DIR / "ringkasan_indo.json"
COOKIE = "siparhutla_sesi"
UMUR_SESI = timedelta(days=7)

log = logging.getLogger("sipakarhutla")

MODEL_INFO = {
    "nama": MODEL_NAMA,
    "ambang": AMBANG_KEYAKINAN,
    "akurasi": 0.841,
    "macro_f1": 0.709,
    "recall_sedang": 0.626,
    "auc_tinggi": 0.974,
    "catatan": "Skor resmi dari uji leave-one-event-out di enam kejadian Kalimantan. "
    "Label berasal dari dNBR (satelit), bukan pengamatan lapangan.",
}
try:
    _ringkasan = json.loads(RINGKASAN.read_text(encoding="utf-8"))
    _cnn = next(r for r in _ringkasan["tabel_model"] if r["model"].startswith("CNN dari nol"))
    MODEL_INFO.update(
        akurasi=_cnn["akurasi"],
        macro_f1=_cnn["macro_F1"],
        recall_sedang=_cnn["recall_Sedang"],
        auc_tinggi=_cnn["AUC_Tinggi"],
    )
    _amb = next(r for r in _ringkasan["ambang"] if abs(r["ambang"] - AMBANG_KEYAKINAN) < 1e-6)
    MODEL_INFO["porsi_diputuskan"] = _amb["persen_diputuskan_model"]
    MODEL_INFO["akurasi_diputuskan"] = _amb["akurasi_diputuskan"]
except (OSError, ValueError, KeyError, StopIteration):
    pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    konfigurasi.periksa()
    store.init_db()
    model()
    yield


app = FastAPI(title="Sipakarhutla API", lifespan=lifespan)

# Frontend dan API berada di domain yang sama (Vercel rewrites / proxy Vite), jadi CORS
# hanya dipasang bila ada origin lain yang diizinkan secara eksplisit (CORS_ORIGINS).
if konfigurasi.origin_cors():
    app.add_middleware(
        CORSMiddleware,
        allow_origins=konfigurasi.origin_cors(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type"],
    )

# Thumbnail PNG per kode citra (±100-300 KB). Dibatasi agar memori tidak terus bertambah.
_thumb_cache: "OrderedDict[str, bytes]" = OrderedDict()
MAKS_THUMBNAIL = 32


# ---------- auth ----------

class LoginBody(BaseModel):
    username: str
    password: str


def user_dari(request: Request):
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    payload = store.verifikasi_token(token)
    if not payload:
        return None
    store.ensure_initialized()  # pastikan DB siap untuk data insiden/titik
    # Akun bisa diubah/dihapus lewat menu Pengguna: ambil data terbaru dari DB.
    with store.koneksi() as db:
        row = db.execute(
            "SELECT id, username, nama, role FROM users WHERE id = ?", (payload["id"],)
        ).fetchone()
    return dict(row) if row else None


def wajib_user(request: Request):
    user = user_dari(request)
    if not user:
        raise HTTPException(401, "Sesi berakhir. Silakan masuk kembali.")
    return user


def wajib_ahli(request: Request, pesan="Hanya akun ahli yang dapat memverifikasi klasifikasi."):
    user = wajib_user(request)
    if user["role"] != "ahli":
        raise HTTPException(403, pesan)
    return user


PESAN_KELOLA_PENGGUNA = "Hanya akun ahli yang dapat mengelola pengguna."
PESAN_UBAH_VERIFIKASI = "Hanya akun ahli yang dapat mengubah atau menghapus keputusan verifikasi."


@app.get("/api/konfigurasi")
def konfigurasi_publik():
    """Pengaturan yang boleh diketahui sebelum masuk (mis. tampilkan akun demo atau tidak)."""
    return {"demo": konfigurasi.mode_demo()}


@app.post("/api/auth/login")
def login(body: LoginBody, response: Response):
    store.ensure_initialized()
    with store.koneksi() as db:
        row = db.execute("SELECT * FROM users WHERE username = ?", (body.username.strip(),)).fetchone()
        if not row or not store.cocok_password(body.password, row["password_hash"]):
            raise HTTPException(401, "Nama pengguna atau kata sandi salah.")
    # Buat stateless HMAC token — tidak disimpan ke DB
    token = store.buat_token(dict(row))
    response.set_cookie(
        COOKIE, token, max_age=int(UMUR_SESI.total_seconds()), httponly=True, samesite="lax",
        secure=konfigurasi.produksi(),
    )
    return {"id": row["id"], "username": row["username"], "nama": row["nama"], "role": row["role"]}


@app.post("/api/auth/logout")
def logout(response: Response):
    # Token HMAC tidak disimpan di DB, cukup hapus cookie
    response.delete_cookie(COOKIE, httponly=True, samesite="lax", secure=konfigurasi.produksi())
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    user = user_dari(request)
    if not user:
        raise HTTPException(401, "Belum masuk.")
    return user


# ---------- data ----------

STATUS_INSIDEN = ("Siaga", "Waspada", "Pantau")

# Kelas efektif: keputusan ahli terakhir bila ada, selain itu kelas model.
# classifications.kelas tidak pernah ditimpa.
KELAS_EFEKTIF = (
    "COALESCE((SELECT v.kelas_final FROM verifications v WHERE v.classification_id = c.id"
    " ORDER BY v.id DESC LIMIT 1), c.kelas)"
)
# Kolom kelas untuk data titik: kelas (efektif), kelas_model, dikoreksi.
KOLOM_KELAS = (
    f"{KELAS_EFEKTIF} AS kelas, c.kelas AS kelas_model,"
    f" ({KELAS_EFEKTIF} <> c.kelas) AS dikoreksi"
)


def _dengan_bool(item: dict) -> dict:
    if "dikoreksi" in item:
        item["dikoreksi"] = bool(item["dikoreksi"])
    return item


def _status(tinggi, sedang):
    if tinggi:
        return "Siaga"
    if sedang:
        return "Waspada"
    return "Pantau"


def _insiden_rows(db, where="", params=()):
    rows = db.execute(
        "SELECT i.*, COUNT(p.id) AS titik,"
        " CAST(COALESCE(SUM(CASE WHEN ke.kelas = 'Tinggi' THEN 1 ELSE 0 END), 0) AS INTEGER) AS tinggi,"
        " CAST(COALESCE(SUM(CASE WHEN ke.kelas = 'Sedang' THEN 1 ELSE 0 END), 0) AS INTEGER) AS sedang,"
        " CAST(COALESCE(SUM(CASE WHEN ke.kelas = 'Rendah' THEN 1 ELSE 0 END), 0) AS INTEGER) AS rendah,"
        " (SELECT f.diunggah FROM foto_kejadian f WHERE f.insiden_id = i.id) AS foto_diunggah"
        " FROM incidents i"
        " LEFT JOIN points p ON p.insiden_id = i.id"
        f" LEFT JOIN (SELECT c.point_id, {KELAS_EFEKTIF} AS kelas FROM classifications c) ke"
        " ON ke.point_id = p.id"
        f" {where} GROUP BY i.id ORDER BY i.kode",
        params,
    ).fetchall()
    hasil = []
    for r in rows:
        item = dict(r)
        item["status"] = _status(r["tinggi"], r["sedang"])
        item["citra_unggahan"] = r["scene"] not in scenes.SCENES
        item["lat"] = round(r["lat"], 5)
        item["lon"] = round(r["lon"], 5)
        hasil.append(item)
    return hasil


@app.get("/api/dashboard")
def dashboard(request: Request):
    user = wajib_user(request)
    with store.koneksi() as db:
        insiden = _insiden_rows(db)
        total_titik = db.execute("SELECT COUNT(*) FROM points").fetchone()[0]
        menunggu = db.execute(
            "SELECT COUNT(*) FROM classifications WHERE status = 'menunggu_ahli'"
        ).fetchone()[0]
        terverifikasi = db.execute(
            "SELECT COUNT(*) FROM classifications WHERE status = 'terverifikasi'"
        ).fetchone()[0]
        hitung = {
            r["kelas"]: r["jumlah"]
            for r in db.execute(
                f"SELECT kelas, COUNT(*) AS jumlah FROM (SELECT {KELAS_EFEKTIF} AS kelas"
                " FROM classifications c) ke GROUP BY kelas"
            )
        }
        distribusi = [{"kelas": k, "jumlah": hitung.get(k, 0)} for k in KELAS]
        per_insiden = db.execute(
            "SELECT kode, kelas, COUNT(*) AS jumlah FROM ("
            f" SELECT i.kode AS kode, {KELAS_EFEKTIF} AS kelas FROM classifications c"
            " JOIN points p ON p.id = c.point_id JOIN incidents i ON i.id = p.insiden_id"
            ") ke GROUP BY kode, kelas"
        ).fetchall()
        terbaru = db.execute(
            "SELECT p.id, p.kode, p.nama, p.lat, p.lon, i.kode AS insiden,"
            f" {KOLOM_KELAS}, c.keyakinan, c.status"
            " FROM points p JOIN incidents i ON i.id = p.insiden_id"
            " JOIN classifications c ON c.point_id = p.id"
            " ORDER BY p.id DESC LIMIT 6"
        ).fetchall()
    sebaran = {}
    for r in per_insiden:
        sebaran.setdefault(r["kode"], {"kode": r["kode"], **{k: 0 for k in KELAS}})
        sebaran[r["kode"]][r["kelas"]] = r["jumlah"]
    return {
        "pengguna": user,
        "statistik": {
            "kejadian": len(insiden),
            "titik": total_titik,
            "menunggu": menunggu,
            "terverifikasi": terverifikasi,
            "tinggi": next((d["jumlah"] for d in distribusi if d["kelas"] == "Tinggi"), 0),
        },
        "insiden": insiden,
        "distribusi": distribusi,
        "sebaran": list(sebaran.values()),
        "terbaru": [_dengan_bool(dict(r)) for r in terbaru],
        "model": MODEL_INFO,
    }


@app.get("/api/insiden")
def daftar_insiden(request: Request, q: str = "", status: str = ""):
    wajib_user(request)
    with store.koneksi() as db:
        rows = _insiden_rows(db)
    if q:
        kata = q.lower()
        rows = [
            r for r in rows
            if kata in r["kode"].lower() or kata in r["nama"].lower() or kata in r["provinsi"].lower()
        ]
    if status:
        rows = [r for r in rows if r["status"].lower() == status.lower()]
    return rows


@app.get("/api/insiden/{insiden_id}")
def detail_insiden(insiden_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        insiden = db.execute(
            "SELECT i.*, (SELECT f.diunggah FROM foto_kejadian f WHERE f.insiden_id = i.id)"
            " AS foto_diunggah FROM incidents i WHERE i.id = ?",
            (insiden_id,),
        ).fetchone()
        if not insiden:
            raise HTTPException(404, "Kejadian tidak ditemukan.")
        titik = db.execute(
            f"SELECT p.*, c.id AS klasifikasi_id, {KOLOM_KELAS}, c.keyakinan, c.probabilitas, c.status,"
            " c.label_referensi, c.dnbr, c.modis, c.model"
            " FROM points p JOIN classifications c ON c.point_id = p.id"
            " WHERE p.insiden_id = ? ORDER BY p.kode",
            (insiden_id,),
        ).fetchall()
    data = dict(insiden)
    data["status"] = _status(
        sum(1 for t in titik if t["kelas"] == "Tinggi"),
        sum(1 for t in titik if t["kelas"] == "Sedang"),
    )
    data["titik"] = []
    for t in titik:
        item = _dengan_bool(dict(t))
        item["probabilitas"] = json.loads(t["probabilitas"])
        data["titik"].append(item)
    data["distribusi"] = [
        {"kelas": k, "jumlah": sum(1 for t in titik if t["kelas"] == k)} for k in KELAS
    ]
    data["menunggu"] = sum(1 for t in titik if t["status"] == "menunggu_ahli")
    data["scene_info"] = _scene(data["scene"]).meta()
    data["citra_unggahan"] = data["scene"] not in scenes.SCENES
    return data


def _scene(kode):
    try:
        return scenes.ambil(kode)
    except KeyError as exc:
        raise HTTPException(404, f"Citra area {kode} tidak ditemukan.") from exc
    except penyimpanan.BerkasTidakAda as exc:
        # Catatan citra ada di basis data, tetapi berkasnya hilang dari penyimpanan.
        raise HTTPException(
            404, f"File citra area {kode} tidak ada di penyimpanan. Ganti citra kejadian ini."
        ) from exc
    except penyimpanan.GagalPenyimpanan as exc:
        raise HTTPException(502, f"Penyimpanan berkas tidak bisa diakses: {exc}") from exc


def _titik_rows(db, where, params):
    rows = db.execute(
        "SELECT p.id, p.kode, p.nama, p.lat, p.lon, p.scene, p.dibuat,"
        " i.id AS insiden_id, i.kode AS insiden,"
        f" c.id AS klasifikasi_id, {KOLOM_KELAS}, c.keyakinan, c.status, c.label_referensi, c.dnbr"
        " FROM points p JOIN incidents i ON i.id = p.insiden_id"
        " JOIN classifications c ON c.point_id = p.id"
        f" {where} ORDER BY p.kode",
        params,
    ).fetchall()
    return [
        {
            **_dengan_bool(dict(r)),
            "lat": round(r["lat"], 5),
            "lon": round(r["lon"], 5),
            "keyakinan": round(r["keyakinan"], 4),
        }
        for r in rows
    ]


@app.get("/api/titik")
def daftar_titik(request: Request, insiden_id: int | None = None, kelas: str = "", status: str = ""):
    wajib_user(request)
    with store.koneksi() as db:
        rows = _titik_rows(db, "", ())
    if insiden_id:
        rows = [r for r in rows if r["insiden_id"] == insiden_id]
    if kelas:
        rows = [r for r in rows if r["kelas"].lower() == kelas.lower()]
    if status:
        rows = [r for r in rows if r["status"] == status]
    return rows


@app.get("/api/titik/{point_id}")
def detail_titik(point_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        row = db.execute(
            "SELECT p.*, i.kode AS insiden, i.id AS insiden_id, i.nama AS insiden_nama,"
            " i.provinsi, i.tahun,"
            f" c.id AS klasifikasi_id, {KOLOM_KELAS}, c.probabilitas, c.keyakinan, c.status,"
            " c.label_referensi, c.dnbr, c.modis, c.model, c.dibuat AS diklasifikasi"
            " FROM points p JOIN incidents i ON i.id = p.insiden_id"
            " JOIN classifications c ON c.point_id = p.id WHERE p.id = ?",
            (point_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Titik tidak ditemukan.")
        verifikasi = db.execute(
            "SELECT v.*, u.nama AS ahli FROM verifications v JOIN users u ON u.id = v.user_id"
            " WHERE v.classification_id = ? ORDER BY v.id DESC",
            (row["klasifikasi_id"],),
        ).fetchall()
    data = _dengan_bool(dict(row))
    data["probabilitas"] = json.loads(row["probabilitas"])
    data["lat"] = round(row["lat"], 5)
    data["lon"] = round(row["lon"], 5)
    data["verifikasi"] = [dict(v) for v in verifikasi]
    data["scene_info"] = _scene(data["scene"]).meta()
    return data


class TitikBaru(BaseModel):
    # Nama lokasi (desa/kecamatan), wajib. Kode titik selalu dibuat server.
    nama: str = Field(max_length=120)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    insiden_id: int | None = None
    catatan: str = Field(default="", max_length=500)

    @field_validator("nama")
    @classmethod
    def rapikan_nama(cls, nilai: str) -> str:
        nilai = " ".join(nilai.split())
        if len(nilai) < 3:
            raise ValueError("Nama lokasi minimal 3 karakter.")
        return nilai


@app.post("/api/titik")
def tambah_titik(body: TitikBaru, request: Request):
    user = wajib_user(request)
    with store.koneksi() as db:
        if body.insiden_id:
            insiden = db.execute("SELECT * FROM incidents WHERE id = ?", (body.insiden_id,)).fetchone()
            if not insiden:
                raise HTTPException(404, "Kejadian tidak ditemukan.")
            scene = _scene(insiden["scene"])
            posisi = scenes.baris_kolom(scene, body.lat, body.lon)
            if posisi is None:
                raise HTTPException(
                    400,
                    f"Koordinat berada di luar area citra {scene.kode}. "
                    f"Batas: {scene.lat_min:.4f}–{scene.lat_max:.4f} L, "
                    f"{scene.lon_min:.4f}–{scene.lon_max:.4f} B.",
                )
        else:
            scene, posisi = scenes.cari_scene(body.lat, body.lon, store.scene_kandidat(db))
            if scene is None:
                raise HTTPException(
                    400,
                    "Koordinat berada di luar area citra kejadian yang tersedia. "
                    "Pilih kejadian yang mencakup titik ini, atau tambahkan kejadian dengan citranya.",
                )
            insiden = db.execute("SELECT * FROM incidents WHERE scene = ?", (scene.kode,)).fetchone()
            if not insiden:
                # points.insiden_id NOT NULL: titik tanpa kejadian belum bisa disimpan.
                raise HTTPException(400, f"Belum ada kejadian untuk area citra {scene.kode}.")
        # Cek duplikat sebelum ekstraksi & inferensi supaya tidak membuang waktu.
        dekat = store.cari_titik_dekat(db, body.lat, body.lon)
        if dekat:
            raise _galat_duplikat(dekat["kode"], dekat["jarak_m"])
        try:
            titik = scenes.ekstrak(scene, *posisi)
        except (scenes.TitikDiLuar, scenes.KualitasRendah) as exc:
            raise HTTPException(400, str(exc)) from exc
        hasil = klasifikasi_patch([titik["patch"]])[0]
        try:
            point_id, kode, klasifikasi_id, status = store.simpan_titik(
                db,
                insiden_id=insiden["id"],
                kode_insiden=insiden["kode"],
                nama=body.nama,
                lat=body.lat,
                lon=body.lon,
                scene=scene.kode,
                catatan=body.catatan.strip() or f"Ditambahkan oleh {user['nama']}.",
                hasil=hasil,
                titik=titik,
                # Diulang di dalam kunci tulis untuk menutup celah balapan.
                cek_duplikat=True,
            )
        except store.TitikDuplikat as exc:
            raise _galat_duplikat(exc.titik_ada, exc.jarak_m) from exc
    return {
        "id": point_id,
        "kode": kode,
        "klasifikasi_id": klasifikasi_id,
        "nama": body.nama,
        "kelas": hasil["kelas"],
        "keyakinan": hasil["keyakinan"],
        "status": status,
        "scene": scene.kode,
    }


def _galat_duplikat(titik_ada, jarak):
    return HTTPException(409, {"kode": "titik_duplikat", "titik_ada": titik_ada, "jarak_m": jarak})


@app.get("/api/verifikasi")
def daftar_verifikasi(request: Request):
    user = wajib_user(request)
    with store.koneksi() as db:
        rows = db.execute(
            "SELECT c.id AS klasifikasi_id, c.kelas, c.keyakinan, c.probabilitas, c.status,"
            " c.label_referensi, c.dnbr, c.modis, c.dibuat,"
            " p.id AS point_id, p.kode, p.nama, p.lat, p.lon, i.kode AS insiden,"
            " v.kelas_final, v.catatan AS catatan_verifikasi, v.keputusan, u.nama AS ahli,"
            " v.dibuat AS diverifikasi"
            " FROM classifications c JOIN points p ON p.id = c.point_id"
            " JOIN incidents i ON i.id = p.insiden_id"
            " LEFT JOIN verifications v ON v.id = ("
            "   SELECT id FROM verifications WHERE classification_id = c.id ORDER BY id DESC LIMIT 1)"
            " LEFT JOIN users u ON u.id = v.user_id"
            " ORDER BY CASE WHEN c.status = 'menunggu_ahli' THEN 0 ELSE 1 END, c.keyakinan ASC"
        ).fetchall()
    hasil = []
    for r in rows:
        item = dict(r)
        item["probabilitas"] = json.loads(r["probabilitas"])
        item["lat"] = round(r["lat"], 5)
        item["lon"] = round(r["lon"], 5)
        hasil.append(item)
    return {
        "pengguna": user,
        "menunggu": sum(1 for r in hasil if r["status"] == "menunggu_ahli"),
        "daftar": hasil,
    }


class VerifikasiBody(BaseModel):
    klasifikasi_id: int
    kelas_final: str
    catatan: str = Field(default="", max_length=500)


@app.post("/api/verifikasi")
def simpan_verifikasi(body: VerifikasiBody, request: Request):
    user = wajib_ahli(request)
    if body.kelas_final not in KELAS:
        raise HTTPException(400, "Kelas final harus Rendah, Sedang, atau Tinggi.")
    with store.koneksi() as db:
        row = db.execute("SELECT * FROM classifications WHERE id = ?", (body.klasifikasi_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Klasifikasi tidak ditemukan.")
        keputusan = "dikonfirmasi" if row["kelas"] == body.kelas_final else "dikoreksi"
        db.execute(
            "INSERT INTO verifications (classification_id, user_id, kelas_final, catatan, keputusan, dibuat)"
            " VALUES (?,?,?,?,?,?)",
            (body.klasifikasi_id, user["id"], body.kelas_final, body.catatan.strip(), keputusan, store.sekarang()),
        )
        db.execute("UPDATE classifications SET status = 'terverifikasi' WHERE id = ?", (body.klasifikasi_id,))
    return {"ok": True, "keputusan": keputusan, "kelas_final": body.kelas_final}


# ---------- ubah & hapus ----------
# Kejadian & titik: semua pengguna yang masuk. Verifikasi & pengguna: khusus ahli.

def _teks(nilai: str, minimal: int, label: str) -> str:
    """Pangkas spasi di tepi, rapikan spasi ganda, dan cek panjang minimal."""
    nilai = " ".join(nilai.split())
    if len(nilai) < minimal:
        raise ValueError(f"{label} minimal {minimal} karakter.")
    return nilai


# -- kejadian --

class InsidenUbah(BaseModel):
    nama: str = Field(max_length=120)
    tahun: int = Field(ge=2000, le=2100)
    provinsi: str = Field(max_length=80)
    ringkasan: str = Field(default="", max_length=1000)

    @field_validator("nama")
    @classmethod
    def _nama(cls, v):
        return _teks(v, 3, "Nama kejadian")

    @field_validator("provinsi")
    @classmethod
    def _provinsi(cls, v):
        return _teks(v, 3, "Provinsi")

    @field_validator("ringkasan")
    @classmethod
    def _ringkasan(cls, v):
        return v.strip()


class Unggahan(BaseModel):
    """GeoTIFF yang sudah diunggah langsung ke penyimpanan lewat POST /api/unggah/citra."""
    kunci: str = Field(pattern=r"citra/[a-f0-9]{32}\.tif")


class InsidenBaru(InsidenUbah):
    # Pilih salah satu: area citra bawaan (`scene`) atau GeoTIFF unggahan (`citra`).
    scene: str | None = None
    citra: Unggahan | None = None
    # Awalan kode titik (mis. K002 -> K002-01). Default: kode area citra / K berikutnya.
    kode: str | None = Field(default=None, max_length=20)

    @field_validator("kode")
    @classmethod
    def _kode(cls, v):
        if v is None or not v.strip():
            return None
        v = v.strip().upper()
        if not re.fullmatch(r"[A-Z0-9_]{2,20}", v):
            raise ValueError("Kode hanya huruf, angka, atau garis bawah (2-20 karakter).")
        return v


def _insiden_satu(db, insiden_id):
    rows = _insiden_rows(db, "WHERE i.id = ?", (insiden_id,))
    if not rows:
        raise HTTPException(404, "Kejadian tidak ditemukan.")
    return rows[0]


def _kode_insiden_berikutnya(db):
    angka = [
        int(m.group(1))
        for r in db.execute("SELECT kode FROM incidents")
        if (m := re.fullmatch(r"K(\d+)", r["kode"]))
    ]
    return f"K{max(angka, default=0) + 1:03d}"


def _citra_dari_unggahan(db, citra: Unggahan, *, tahun, nama):
    """Validasi GeoTIFF unggahan. Hasil: scene (belum dicatat di basis data)."""
    if db.execute("SELECT 1 FROM citra_unggahan WHERE lokasi = ?", (citra.kunci,)).fetchone():
        raise HTTPException(409, "File citra ini sudah dipakai kejadian lain; unggah ulang.")
    try:
        return store.siapkan_citra(citra.kunci, tahun=tahun, nama=nama)
    except scenes.CitraTidakValid as exc:
        raise HTTPException(400, f"Citra tidak bisa dipakai model: {exc}") from exc
    except penyimpanan.GagalPenyimpanan as exc:
        raise HTTPException(502, str(exc)) from exc


class MintaUnggah(BaseModel):
    ukuran: int = Field(gt=0)


@app.post("/api/unggah/citra")
def minta_unggah_citra(body: MintaUnggah, request: Request):
    """Siapkan unggahan GeoTIFF langsung ke penyimpanan (Supabase Storage atau folder lokal).
    Browser lalu mengirim file ke `url`, dan memakai `kunci` saat menambah/mengganti citra."""
    wajib_user(request)
    p = penyimpanan.aktif()
    if body.ukuran > p.batas_byte:
        raise HTTPException(413, f"File citra lebih dari {p.batas_byte // (1024 * 1024)} MB.")
    kunci = penyimpanan.kunci_baru("citra", "tif")
    try:
        tujuan = p.url_unggah(kunci, "image/tiff")
    except penyimpanan.GagalPenyimpanan as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"kunci": kunci, "batas_byte": p.batas_byte, "penyimpanan": p.jenis, **tujuan}


@app.put("/api/berkas/{token}")
async def terima_berkas_lokal(token: str, request: Request):
    """Tujuan unggah untuk penyimpanan lokal (pengganti URL bertanda tangan Supabase)."""
    wajib_user(request)
    p = penyimpanan.aktif()
    if not isinstance(p, penyimpanan.PenyimpananLokal):
        raise HTTPException(404, "Endpoint tidak ditemukan.")
    kunci = p.kunci_dari_token(token)
    if not kunci:
        raise HTTPException(403, "Tautan unggah tidak valid atau kedaluwarsa.")
    data = await request.body()
    if not data:
        raise HTTPException(400, "File kosong.")
    if len(data) > p.batas_byte:
        raise HTTPException(413, f"File lebih dari {p.batas_byte // (1024 * 1024)} MB.")
    p.simpan(kunci, data, request.headers.get("content-type", "application/octet-stream"))
    return {"ok": True, "kunci": kunci}


@app.post("/api/insiden")
def tambah_insiden(body: InsidenBaru, request: Request):
    user = wajib_user(request)
    if (body.scene is None) == (body.citra is None):
        raise HTTPException(400, "Pilih area citra yang tersedia atau unggah GeoTIFF (salah satu).")
    scene_baru = None
    try:
        with store.koneksi() as db:
            if body.scene is not None:
                scene = scenes.SCENES.get(body.scene)
                if scene is None:
                    raise HTTPException(400, f"Area citra {body.scene} tidak tersedia.")
                dipakai = db.execute("SELECT kode FROM incidents WHERE scene = ?", (scene.kode,)).fetchone()
                if dipakai:
                    raise HTTPException(
                        409, f"Area citra {scene.kode} sudah dipakai kejadian {dipakai['kode']}."
                    )
                kode = body.kode or scene.kode
            else:
                kode = body.kode or _kode_insiden_berikutnya(db)
            if db.execute("SELECT 1 FROM incidents WHERE kode = ?", (kode,)).fetchone():
                raise HTTPException(409, f"Kode kejadian {kode} sudah dipakai.")
            if body.citra is not None:
                scene_baru = _citra_dari_unggahan(db, body.citra, tahun=body.tahun, nama=f"Citra unggahan {kode}")
                store.simpan_citra(db, scene_baru, body.citra.kunci, user["nama"])
                scene = scene_baru
            try:
                insiden_id = store.simpan_insiden(
                    db, scene, kode=kode, nama=body.nama, tahun=body.tahun,
                    provinsi=body.provinsi, ringkasan=body.ringkasan,
                )
            except store.IntegrityError as exc:
                raise HTTPException(409, f"Kode kejadian {kode} sudah dipakai.") from exc
            return _insiden_satu(db, insiden_id)
    except BaseException:
        # Unggahan yang tidak jadi dipakai dibuang dari penyimpanan.
        store.lupakan_scene(scene_baru)
        if body.citra is not None:
            store.buang_berkas([body.citra.kunci])
        raise


@app.post("/api/insiden/{insiden_id}/citra")
def ganti_citra(insiden_id: int, body: Unggahan, request: Request):
    """Ganti citra GeoTIFF yang dipakai model untuk kejadian ini. Semua titiknya
    diklasifikasi ulang; bila ada titik yang tidak tercakup citra baru, dibatalkan (409)."""
    user = wajib_user(request)
    scene_baru = None
    try:
        with store.koneksi() as db:
            insiden = db.execute("SELECT * FROM incidents WHERE id = ?", (insiden_id,)).fetchone()
            if not insiden:
                raise HTTPException(404, "Kejadian tidak ditemukan.")
            scene_baru = _citra_dari_unggahan(
                db, body, tahun=insiden["tahun"], nama=f"Citra unggahan {insiden['kode']}"
            )
            titik = db.execute(
                "SELECT p.id, p.kode, p.lat, p.lon, c.id AS klasifikasi_id FROM points p"
                " JOIN classifications c ON c.point_id = p.id WHERE p.insiden_id = ? ORDER BY p.kode",
                (insiden_id,),
            ).fetchall()
            try:
                jumlah, verifikasi_dihapus = store.klasifikasi_ulang(db, titik, scene_baru)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            store.simpan_citra(db, scene_baru, body.kunci, user["nama"])
            pusat = store.pusat_scene(scene_baru)
            db.execute(
                "UPDATE incidents SET scene = ?, lat = ?, lon = ?, cakupan_ha = ? WHERE id = ?",
                (scene_baru.kode, pusat[0], pusat[1], scene_baru.cakupan_ha, insiden_id),
            )
            buang = store.hapus_citra_bila_yatim(db, insiden["scene"])
    except BaseException:
        store.lupakan_scene(scene_baru)
        store.buang_berkas([body.kunci])
        raise
    store.buang_berkas(buang)
    _thumb_cache.pop(insiden["scene"], None)
    return {
        "ok": True,
        "scene": scene_baru.kode,
        "titik_diklasifikasi_ulang": jumlah,
        "verifikasi_dihapus": verifikasi_dihapus,
    }


# -- foto kejadian (tampilan saja; tidak dipakai model) --

@app.put("/api/insiden/{insiden_id}/foto")
async def unggah_foto(insiden_id: int, request: Request):
    user = wajib_user(request)
    data = await request.body()
    if not data:
        raise HTTPException(400, "Foto kosong.")
    if len(data) > store.MAKS_FOTO_BYTE:
        raise HTTPException(413, "Foto lebih dari 4 MB.")
    try:
        jpeg, lebar, tinggi = store.olah_foto(data)
    except store.FotoTidakValid as exc:
        raise HTTPException(400, str(exc)) from exc
    with store.koneksi() as db:
        if not db.execute("SELECT 1 FROM incidents WHERE id = ?", (insiden_id,)).fetchone():
            raise HTTPException(404, "Kejadian tidak ditemukan.")
        try:
            diunggah, buang = store.simpan_foto(db, insiden_id, jpeg, lebar, tinggi, user["nama"])
        except penyimpanan.GagalPenyimpanan as exc:
            raise HTTPException(502, str(exc)) from exc
    store.buang_berkas(buang)
    return {"ok": True, "foto_diunggah": diunggah, "lebar": lebar, "tinggi": tinggi}


@app.get("/api/insiden/{insiden_id}/foto")
def foto_insiden(insiden_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        row = db.execute("SELECT lokasi FROM foto_kejadian WHERE insiden_id = ?", (insiden_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Kejadian ini belum punya foto.")
    p = penyimpanan.aktif()
    try:
        url = p.url_unduh(row["lokasi"])
        if url:  # Supabase: browser mengambil langsung dari Storage (tautan berlaku 1 jam)
            return RedirectResponse(url, status_code=302, headers={"Cache-Control": "private, max-age=300"})
        return FileResponse(
            p.path_lokal(row["lokasi"]), media_type="image/jpeg",
            headers={"Cache-Control": "private, max-age=86400"},
        )
    except penyimpanan.BerkasTidakAda as exc:
        raise HTTPException(404, "File foto tidak ditemukan di penyimpanan.") from exc
    except penyimpanan.GagalPenyimpanan as exc:
        raise HTTPException(502, str(exc)) from exc


@app.delete("/api/insiden/{insiden_id}/foto")
def hapus_foto(insiden_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        buang = store.hapus_foto(db, insiden_id)
        if not buang:
            raise HTTPException(404, "Kejadian ini belum punya foto.")
    store.buang_berkas(buang)
    return {"ok": True}


@app.put("/api/insiden/{insiden_id}")
def ubah_insiden(insiden_id: int, body: InsidenUbah, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        n = db.execute(
            "UPDATE incidents SET nama = ?, tahun = ?, provinsi = ?, ringkasan = ? WHERE id = ?",
            (body.nama, body.tahun, body.provinsi, body.ringkasan, insiden_id),
        ).rowcount
        if not n:
            raise HTTPException(404, "Kejadian tidak ditemukan.")
        return _insiden_satu(db, insiden_id)


@app.delete("/api/insiden/{insiden_id}")
def hapus_insiden(insiden_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        insiden = db.execute("SELECT scene FROM incidents WHERE id = ?", (insiden_id,)).fetchone()
        if not insiden:
            raise HTTPException(404, "Kejadian tidak ditemukan.")
        ids = [r["id"] for r in db.execute("SELECT id FROM points WHERE insiden_id = ?", (insiden_id,))]
        terhapus = store.hapus_titik(db, ids)
        buang = store.hapus_foto(db, insiden_id)
        db.execute("DELETE FROM incidents WHERE id = ?", (insiden_id,))
        # Citra unggahan milik kejadian ini ikut dihapus; citra bawaan tetap.
        buang += store.hapus_citra_bila_yatim(db, insiden["scene"])
    store.buang_berkas(buang)
    _thumb_cache.pop(insiden["scene"], None)
    return {"ok": True, "titik_terhapus": terhapus}


# -- titik --

class TitikUbah(BaseModel):
    nama: str = Field(max_length=120)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    catatan: str = Field(default="", max_length=500)

    @field_validator("nama")
    @classmethod
    def _nama(cls, v):
        return _teks(v, 3, "Nama lokasi")


# Pergeseran di bawah ini dianggap koordinat tidak berubah (pembulatan tampilan).
GESER_MIN_M = 1.0


@app.put("/api/titik/{point_id}")
def ubah_titik(point_id: int, body: TitikUbah, request: Request):
    """Ubah nama/catatan; bila koordinat berubah, titik diklasifikasi ulang
    dan verifikasi lamanya dihapus (tidak berlaku untuk patch baru)."""
    wajib_user(request)
    with store.koneksi() as db:
        lama = db.execute(
            "SELECT p.*, c.id AS klasifikasi_id FROM points p"
            " JOIN classifications c ON c.point_id = p.id WHERE p.id = ?",
            (point_id,),
        ).fetchone()
        if not lama:
            raise HTTPException(404, "Titik tidak ditemukan.")
        dipindah = store.jarak_m(lama["lat"], lama["lon"], body.lat, body.lon) >= GESER_MIN_M
        verifikasi_dihapus = 0
        if dipindah:
            scene = _scene(lama["scene"])
            posisi = scenes.baris_kolom(scene, body.lat, body.lon)
            if posisi is None:
                raise HTTPException(
                    400,
                    f"Koordinat baru berada di luar area citra {scene.kode}. "
                    f"Batas: {scene.lat_min:.4f}–{scene.lat_max:.4f} L, "
                    f"{scene.lon_min:.4f}–{scene.lon_max:.4f} B.",
                )
            dekat = store.cari_titik_dekat(db, body.lat, body.lon, kecuali_id=point_id)
            if dekat:
                raise _galat_duplikat(dekat["kode"], dekat["jarak_m"])
            try:
                titik = scenes.ekstrak(scene, *posisi)
            except (scenes.TitikDiLuar, scenes.KualitasRendah) as exc:
                raise HTTPException(400, str(exc)) from exc
            hasil = klasifikasi_patch([titik["patch"]])[0]
            verifikasi_dihapus = db.execute(
                "DELETE FROM verifications WHERE classification_id = ?", (lama["klasifikasi_id"],)
            ).rowcount
            db.execute(
                "UPDATE classifications SET kelas = ?, probabilitas = ?, keyakinan = ?, status = ?,"
                " label_referensi = ?, dnbr = ?, modis = ?, model = ?, dibuat = ? WHERE id = ?",
                (
                    hasil["kelas"],
                    json.dumps(hasil["probabilitas"]),
                    hasil["keyakinan"],
                    store.status_dari_keyakinan(hasil["keyakinan"]),
                    KELAS[titik["label_index"]],
                    titik["dnbr"],
                    1 if titik["modis"] else 0,
                    MODEL_NAMA,
                    store.sekarang(),
                    lama["klasifikasi_id"],
                ),
            )
        db.execute(
            "UPDATE points SET nama = ?, catatan = ?, lat = ?, lon = ? WHERE id = ?",
            (
                body.nama,
                body.catatan.strip(),
                body.lat if dipindah else lama["lat"],
                body.lon if dipindah else lama["lon"],
                point_id,
            ),
        )
    return {"ok": True, "diklasifikasi_ulang": dipindah, "verifikasi_dihapus": verifikasi_dihapus}


@app.delete("/api/titik/{point_id}")
def hapus_titik(point_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        if not store.hapus_titik(db, [point_id]):
            raise HTTPException(404, "Titik tidak ditemukan.")
    return {"ok": True}


# -- verifikasi --

class VerifikasiUbah(BaseModel):
    kelas_final: str
    catatan: str = Field(default="", max_length=500)


@app.put("/api/verifikasi/{verifikasi_id}")
def ubah_verifikasi(verifikasi_id: int, body: VerifikasiUbah, request: Request):
    wajib_ahli(request, PESAN_UBAH_VERIFIKASI)
    if body.kelas_final not in KELAS:
        raise HTTPException(400, "Kelas final harus Rendah, Sedang, atau Tinggi.")
    with store.koneksi() as db:
        row = db.execute(
            "SELECT v.id, c.kelas FROM verifications v"
            " JOIN classifications c ON c.id = v.classification_id WHERE v.id = ?",
            (verifikasi_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Verifikasi tidak ditemukan.")
        keputusan = "dikonfirmasi" if row["kelas"] == body.kelas_final else "dikoreksi"
        db.execute(
            "UPDATE verifications SET kelas_final = ?, catatan = ?, keputusan = ? WHERE id = ?",
            (body.kelas_final, body.catatan.strip(), keputusan, verifikasi_id),
        )
    return {"ok": True, "keputusan": keputusan, "kelas_final": body.kelas_final}


@app.delete("/api/verifikasi/{verifikasi_id}")
def hapus_verifikasi(verifikasi_id: int, request: Request):
    """Hapus satu keputusan ahli. Bila tidak ada keputusan tersisa, status titik
    kembali mengikuti keyakinan model (menunggu ahli / estimasi model)."""
    wajib_ahli(request, PESAN_UBAH_VERIFIKASI)
    with store.koneksi() as db:
        row = db.execute(
            "SELECT v.classification_id, c.keyakinan FROM verifications v"
            " JOIN classifications c ON c.id = v.classification_id WHERE v.id = ?",
            (verifikasi_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Verifikasi tidak ditemukan.")
        db.execute("DELETE FROM verifications WHERE id = ?", (verifikasi_id,))
        sisa = db.execute(
            "SELECT COUNT(*) FROM verifications WHERE classification_id = ?", (row["classification_id"],)
        ).fetchone()[0]
        status = "terverifikasi" if sisa else store.status_dari_keyakinan(row["keyakinan"])
        db.execute("UPDATE classifications SET status = ? WHERE id = ?", (status, row["classification_id"]))
    return {"ok": True, "status": status}


# -- pengguna --

PERAN = ("petugas", "ahli")


class PenggunaUbah(BaseModel):
    username: str = Field(max_length=32)
    nama: str = Field(max_length=80)
    role: str
    # Kosong saat mengubah = kata sandi lama dipakai.
    password: str | None = Field(default=None, max_length=128)

    @field_validator("username")
    @classmethod
    def _username(cls, v):
        v = v.strip().lower()
        if not re.fullmatch(r"[a-z0-9_.]{3,32}", v):
            raise ValueError("Nama pengguna 3-32 karakter: huruf kecil, angka, titik, atau garis bawah.")
        return v

    @field_validator("nama")
    @classmethod
    def _nama(cls, v):
        return _teks(v, 3, "Nama")

    @field_validator("role")
    @classmethod
    def _role(cls, v):
        if v not in PERAN:
            raise ValueError("Peran harus petugas atau ahli.")
        return v

    @field_validator("password")
    @classmethod
    def _password(cls, v):
        if v is None or v == "":
            return None
        if len(v) < 6:
            raise ValueError("Kata sandi minimal 6 karakter.")
        return v


class PenggunaBaru(PenggunaUbah):
    password: str = Field(min_length=6, max_length=128)


def _pengguna_rows(db, where="", params=()):
    return [
        dict(r)
        for r in db.execute(
            "SELECT u.id, u.username, u.nama, u.role,"
            " (SELECT COUNT(*) FROM verifications v WHERE v.user_id = u.id) AS jumlah_verifikasi"
            f" FROM users u {where} ORDER BY u.role, u.username",
            params,
        )
    ]


def _jumlah_ahli(db):
    return db.execute("SELECT COUNT(*) FROM users WHERE role = 'ahli'").fetchone()[0]


@app.get("/api/pengguna")
def daftar_pengguna(request: Request):
    wajib_ahli(request, PESAN_KELOLA_PENGGUNA)
    with store.koneksi() as db:
        return _pengguna_rows(db)


@app.post("/api/pengguna")
def tambah_pengguna(body: PenggunaBaru, request: Request):
    wajib_ahli(request, PESAN_KELOLA_PENGGUNA)
    with store.koneksi() as db:
        if db.execute("SELECT 1 FROM users WHERE username = ?", (body.username,)).fetchone():
            raise HTTPException(409, f"Nama pengguna {body.username} sudah dipakai.")
        try:
            uid = db.insert(
                "INSERT INTO users (username, nama, role, password_hash) VALUES (?,?,?,?)",
                (body.username, body.nama, body.role, store.hash_password(body.password)),
            )
        except store.IntegrityError as exc:
            raise HTTPException(409, f"Nama pengguna {body.username} sudah dipakai.") from exc
        return _pengguna_rows(db, "WHERE u.id = ?", (uid,))[0]


@app.put("/api/pengguna/{user_id}")
def ubah_pengguna(user_id: int, body: PenggunaUbah, request: Request):
    wajib_ahli(request, PESAN_KELOLA_PENGGUNA)
    with store.koneksi() as db:
        lama = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not lama:
            raise HTTPException(404, "Pengguna tidak ditemukan.")
        if db.execute(
            "SELECT 1 FROM users WHERE username = ? AND id <> ?", (body.username, user_id)
        ).fetchone():
            raise HTTPException(409, f"Nama pengguna {body.username} sudah dipakai.")
        if lama["role"] == "ahli" and body.role != "ahli" and _jumlah_ahli(db) <= 1:
            raise HTTPException(409, "Harus ada minimal satu akun ahli untuk verifikasi.")
        sandi = store.hash_password(body.password) if body.password else lama["password_hash"]
        try:
            db.execute(
                "UPDATE users SET username = ?, nama = ?, role = ?, password_hash = ? WHERE id = ?",
                (body.username, body.nama, body.role, sandi, user_id),
            )
        except store.IntegrityError as exc:
            raise HTTPException(409, f"Nama pengguna {body.username} sudah dipakai.") from exc
        return _pengguna_rows(db, "WHERE u.id = ?", (user_id,))[0]


@app.delete("/api/pengguna/{user_id}")
def hapus_pengguna(user_id: int, request: Request):
    user = wajib_ahli(request, PESAN_KELOLA_PENGGUNA)
    if user["id"] == user_id:
        raise HTTPException(400, "Tidak bisa menghapus akun yang sedang dipakai.")
    with store.koneksi() as db:
        row = db.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Pengguna tidak ditemukan.")
        if row["role"] == "ahli" and _jumlah_ahli(db) <= 1:
            raise HTTPException(409, "Harus ada minimal satu akun ahli untuk verifikasi.")
        n = db.execute("SELECT COUNT(*) FROM verifications WHERE user_id = ?", (user_id,)).fetchone()[0]
        if n:
            raise HTTPException(
                409, f"Pengguna ini punya {n} keputusan verifikasi. Hapus keputusan itu dulu."
            )
        db.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return {"ok": True}


@app.get("/api/scene-areas")
def scene_areas(request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        contoh = {
            r["scene"]: dict(r)
            for r in db.execute(
                "SELECT scene, lat, lon, kode FROM points WHERE id IN"
                " (SELECT MIN(id) FROM points GROUP BY scene)"
            )
        }
        insiden = {
            r["scene"]: {"id": r["id"], "kode": r["kode"]}
            for r in db.execute("SELECT id, kode, scene FROM incidents")
        }
    # Area bawaan + citra unggahan yang dipakai kejadian.
    daftar = list(scenes.SCENES.values())
    for kode in sorted(set(insiden) - set(scenes.SCENES)):
        try:
            daftar.append(scenes.ambil(kode))
        except (KeyError, penyimpanan.GagalPenyimpanan):
            continue  # citra hilang/tak terjangkau: area lain tetap ditampilkan
    hasil = []
    for scene in daftar:
        contoh_titik = contoh.get(scene.kode)
        hasil.append(
            {
                **scene.meta(),
                "unggahan": scene.kode not in scenes.SCENES,
                "insiden": insiden.get(scene.kode),
                "contoh": (
                    {"lat": round(contoh_titik["lat"], 5), "lon": round(contoh_titik["lon"], 5),
                     "kode": contoh_titik["kode"]}
                    if contoh_titik
                    else None
                ),
            }
        )
    return hasil


# ---------- citra ----------

@app.get("/api/insiden/{insiden_id}/thumbnail")
def thumbnail(insiden_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        row = db.execute("SELECT scene FROM incidents WHERE id = ?", (insiden_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Kejadian tidak ditemukan.")
    kode = row["scene"]
    png = _thumb_cache.get(kode)
    if png is None:
        png = scenes.thumbnail_png(_scene(kode))
        _thumb_cache[kode] = png
        while len(_thumb_cache) > MAKS_THUMBNAIL:
            _thumb_cache.popitem(last=False)
    else:
        _thumb_cache.move_to_end(kode)
    return RawResponse(png, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/titik/{point_id}/patch.png")
def patch(point_id: int, request: Request):
    wajib_user(request)
    with store.koneksi() as db:
        row = db.execute("SELECT scene, lat, lon FROM points WHERE id = ?", (point_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Titik tidak ditemukan.")
    scene = _scene(row["scene"])
    posisi = scenes.baris_kolom(scene, row["lat"], row["lon"])
    if posisi is None:
        raise HTTPException(404, "Koordinat titik tidak valid.")
    try:
        titik = scenes.ekstrak(scene, *posisi)
    except (scenes.TitikDiLuar, scenes.KualitasRendah) as exc:
        raise HTTPException(404, str(exc)) from exc
    return RawResponse(
        scenes.patch_png(titik["rgb10"]), media_type="image/png",
        headers={"Cache-Control": "private, max-age=86400"},
    )


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


@app.exception_handler(Exception)
async def unhandled_error(request: Request, exc: Exception):
    # Detail galat (SQL, path, URL penyimpanan) hanya ke log server, tidak ke browser.
    log.exception("Galat tak tertangani pada %s %s", request.method, request.url.path)
    return JSONResponse(
        {"detail": "Terjadi kesalahan di server. Coba lagi; bila berulang, hubungi pengelola."},
        status_code=500,
    )


# ---------- SPA ----------

if (DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/{path:path}")
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404, "Endpoint tidak ditemukan.")
    if not DIST.exists():
        return JSONResponse(
            {"detail": "Frontend belum dibangun. Jalankan `npm run build` di folder frontend."},
            status_code=503,
        )
    berkas = (DIST / path).resolve()
    if path and berkas.is_file() and DIST.resolve() in berkas.parents:
        return FileResponse(berkas)
    return FileResponse(DIST / "index.html")
