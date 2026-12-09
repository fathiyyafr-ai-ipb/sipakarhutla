"""Pengaturan keamanan yang dibaca dari variabel lingkungan.

Juga lokasi folder data (`SIPAKARHUTLA_DATA`, bawaan `backend/data`).

Mode produksi aktif di Vercel (env `VERCEL` diisi otomatis) atau bila
`SIPAKARHUTLA_PRODUKSI=1`. Di mode produksi:

- `SESSION_SECRET` wajib diisi (tidak ada nilai bawaan);
- cookie sesi hanya dikirim lewat HTTPS (`Secure`);
- akun demo tidak dibuat dan tidak ditampilkan, kecuali `SIPAKARHUTLA_DEMO=1`.
"""

import os
from pathlib import Path

# Folder data bawaan: bobot model, citra K002-K007, ringkasan evaluasi, nama titik contoh.
DATA_DIR = Path(os.environ.get("SIPAKARHUTLA_DATA") or Path(__file__).resolve().parent / "data")

# Hanya untuk laptop/tes. Tidak pernah dipakai di mode produksi.
_RAHASIA_PENGEMBANGAN = "sipakarhutla-dev-secret-hanya-untuk-laptop"


class KonfigurasiSalah(RuntimeError):
    pass


def _ya(nama: str) -> bool | None:
    nilai = os.environ.get(nama, "").strip().lower()
    if nilai in ("1", "true", "ya", "yes", "on"):
        return True
    if nilai in ("0", "false", "tidak", "no", "off"):
        return False
    return None


def produksi() -> bool:
    paksa = _ya("SIPAKARHUTLA_PRODUKSI")
    if paksa is not None:
        return paksa
    return bool(os.environ.get("VERCEL"))


def rahasia_sesi() -> bytes:
    """Kunci HMAC untuk cookie sesi dan token unggah lokal."""
    rahasia = os.environ.get("SESSION_SECRET", "").strip()
    if rahasia:
        if produksi() and len(rahasia) < 32:
            raise KonfigurasiSalah("SESSION_SECRET terlalu pendek; pakai minimal 32 karakter acak.")
        return rahasia.encode()
    if produksi():
        raise KonfigurasiSalah(
            "SESSION_SECRET belum diisi. Isi dengan teks acak minimal 32 karakter "
            "(mis. hasil `python -c \"import secrets; print(secrets.token_urlsafe(48))\"`)."
        )
    return _RAHASIA_PENGEMBANGAN.encode()


def mode_demo() -> bool:
    """Akun demo (petugas/petugas123, ahli/ahli123) dibuat & ditampilkan di layar masuk."""
    paksa = _ya("SIPAKARHUTLA_DEMO")
    if paksa is not None:
        return paksa
    return not produksi()


def ahli_awal() -> tuple[str, str] | None:
    """Akun ahli pertama untuk basis data kosong saat mode demo mati."""
    username = os.environ.get("AHLI_AWAL_USERNAME", "").strip().lower()
    password = os.environ.get("AHLI_AWAL_PASSWORD", "")
    if not username or not password:
        return None
    if len(password) < 8:
        raise KonfigurasiSalah("AHLI_AWAL_PASSWORD minimal 8 karakter.")
    return username, password


def origin_cors() -> list[str]:
    """Origin lain yang boleh memanggil API dengan cookie (pisahkan dengan koma).
    Kosong = CORS mati; frontend dan API di domain yang sama tidak memerlukannya."""
    return [o.strip().rstrip("/") for o in os.environ.get("CORS_ORIGINS", "").split(",") if o.strip()]


def periksa():
    """Panggil saat server mulai: galat konfigurasi muncul di log sejak awal."""
    rahasia_sesi()
    if not mode_demo():
        ahli_awal()
