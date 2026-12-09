"""Bagian bersama rute API: sesi & peran, kolom kelas efektif, dan pembantu query."""

import logging
from datetime import timedelta

from fastapi import HTTPException, Request

try:
    from . import penyimpanan, scenes, store
except ImportError:  # Vercel menjalankan folder backend/ sebagai akar
    import penyimpanan
    import scenes
    import store


COOKIE = "siparhutla_sesi"
UMUR_SESI = timedelta(days=7)


log = logging.getLogger("sipakarhutla")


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


def dengan_bool(item: dict) -> dict:
    if "dikoreksi" in item:
        item["dikoreksi"] = bool(item["dikoreksi"])
    return item


def status_kejadian(tinggi, sedang):
    if tinggi:
        return "Siaga"
    if sedang:
        return "Waspada"
    return "Pantau"


def baris_insiden(db, where="", params=()):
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
        item["status"] = status_kejadian(r["tinggi"], r["sedang"])
        item["citra_unggahan"] = r["scene"] not in scenes.SCENES
        item["lat"] = round(r["lat"], 5)
        item["lon"] = round(r["lon"], 5)
        hasil.append(item)
    return hasil


def ambil_scene(kode):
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


def baris_titik(db, where, params):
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
            **dengan_bool(dict(r)),
            "lat": round(r["lat"], 5),
            "lon": round(r["lon"], 5),
            "keyakinan": round(r["keyakinan"], 4),
        }
        for r in rows
    ]


def galat_duplikat(titik_ada, jarak):
    return HTTPException(409, {"kode": "titik_duplikat", "titik_ada": titik_ada, "jarak_m": jarak})


def rapikan_teks(nilai: str, minimal: int, label: str) -> str:
    """Pangkas spasi di tepi, rapikan spasi ganda, dan cek panjang minimal."""
    nilai = " ".join(nilai.split())
    if len(nilai) < minimal:
        raise ValueError(f"{label} minimal {minimal} karakter.")
    return nilai
