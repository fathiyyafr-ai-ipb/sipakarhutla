"""Masuk, keluar, profil sesi, dan konfigurasi publik."""

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

try:
    from .. import konfigurasi, store
    from ..model import AMBANG_KEYAKINAN
    from ..umum import (
        COOKIE,
        UMUR_SESI,
        user_dari,
    )
except ImportError:  # Vercel menjalankan folder backend/ sebagai akar
    import konfigurasi
    import store
    from model import AMBANG_KEYAKINAN
    from umum import (
        COOKIE,
        UMUR_SESI,
        user_dari,
    )


router = APIRouter()


class LoginBody(BaseModel):
    username: str
    password: str


@router.get("/api/konfigurasi")
def konfigurasi_publik():
    """Pengaturan yang boleh diketahui sebelum masuk: tampilkan akun demo atau tidak, dan
    ambang keyakinan model (frontend menampilkannya, tidak menulis angkanya sendiri)."""
    return {"demo": konfigurasi.mode_demo(), "ambang": AMBANG_KEYAKINAN}


@router.post("/api/auth/login")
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


@router.post("/api/auth/logout")
def logout(response: Response):
    # Token HMAC tidak disimpan di DB, cukup hapus cookie
    response.delete_cookie(COOKIE, httponly=True, samesite="lax", secure=konfigurasi.produksi())
    return {"ok": True}


@router.get("/api/me")
def me(request: Request):
    user = user_dari(request)
    if not user:
        raise HTTPException(401, "Belum masuk.")
    return user
