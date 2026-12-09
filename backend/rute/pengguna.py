"""Pengelolaan akun petugas dan ahli (khusus ahli)."""

import re

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

try:
    from .. import store
    from ..umum import (
        wajib_ahli,
        PESAN_KELOLA_PENGGUNA,
        rapikan_teks,
    )
except ImportError:  # Vercel menjalankan folder backend/ sebagai akar
    import store
    from umum import (
        wajib_ahli,
        PESAN_KELOLA_PENGGUNA,
        rapikan_teks,
    )


router = APIRouter()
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
        return rapikan_teks(v, 3, "Nama")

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


@router.get("/api/pengguna")
def daftar_pengguna(request: Request):
    wajib_ahli(request, PESAN_KELOLA_PENGGUNA)
    with store.koneksi() as db:
        return _pengguna_rows(db)


@router.post("/api/pengguna")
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


@router.put("/api/pengguna/{user_id}")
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


@router.delete("/api/pengguna/{user_id}")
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
