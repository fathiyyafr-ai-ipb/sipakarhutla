"""Ringkasan dashboard."""

from fastapi import APIRouter, Request

try:
    from .. import store
    from ..model import KELAS
    from ..umum import (
        wajib_user,
        KELAS_EFEKTIF,
        KOLOM_KELAS,
        dengan_bool,
        baris_insiden,
    )
except ImportError:  # Vercel menjalankan folder backend/ sebagai akar
    import store
    from model import KELAS
    from umum import (
        wajib_user,
        KELAS_EFEKTIF,
        KOLOM_KELAS,
        dengan_bool,
        baris_insiden,
    )


router = APIRouter()


@router.get("/api/dashboard")
def dashboard(request: Request):
    user = wajib_user(request)
    with store.koneksi() as db:
        insiden = baris_insiden(db)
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
        "terbaru": [dengan_bool(dict(r)) for r in terbaru],
    }
