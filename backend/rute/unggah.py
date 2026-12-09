"""Unggah GeoTIFF langsung ke penyimpanan berkas (Supabase Storage atau folder lokal)."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

try:
    from .. import penyimpanan
    from ..umum import (
        wajib_user,
    )
except ImportError:  # Vercel menjalankan folder backend/ sebagai akar
    import penyimpanan
    from umum import (
        wajib_user,
    )


router = APIRouter()


class MintaUnggah(BaseModel):
    ukuran: int = Field(gt=0)


@router.post("/api/unggah/citra")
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


@router.put("/api/berkas/{token}")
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
