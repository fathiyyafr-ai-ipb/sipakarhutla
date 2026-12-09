"""Ringkasan dashboard dan info kualitas model."""

import json

from fastapi import APIRouter, Request

try:
    from .. import konfigurasi, store
    from ..model import AMBANG_KEYAKINAN, KELAS, MODEL_NAMA
    from ..umum import (
        wajib_user,
        KELAS_EFEKTIF,
        KOLOM_KELAS,
        dengan_bool,
        baris_insiden,
    )
except ImportError:  # Vercel menjalankan folder backend/ sebagai akar
    import konfigurasi
    import store
    from model import AMBANG_KEYAKINAN, KELAS, MODEL_NAMA
    from umum import (
        wajib_user,
        KELAS_EFEKTIF,
        KOLOM_KELAS,
        dengan_bool,
        baris_insiden,
    )


router = APIRouter()
RINGKASAN = konfigurasi.DATA_DIR / "ringkasan_indo.json"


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
        "model": MODEL_INFO,
    }
