"""Antrean dan keputusan verifikasi ahli."""

import json

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

try:
    from .. import store
    from ..model import KELAS
    from ..umum import (
        wajib_user,
        wajib_ahli,
        PESAN_UBAH_VERIFIKASI,
    )
except ImportError:  # Vercel menjalankan folder backend/ sebagai akar
    import store
    from model import KELAS
    from umum import (
        wajib_user,
        wajib_ahli,
        PESAN_UBAH_VERIFIKASI,
    )


router = APIRouter()


@router.get("/api/verifikasi")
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


@router.post("/api/verifikasi")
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


class VerifikasiUbah(BaseModel):
    kelas_final: str
    catatan: str = Field(default="", max_length=500)


@router.put("/api/verifikasi/{verifikasi_id}")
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


@router.delete("/api/verifikasi/{verifikasi_id}")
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
