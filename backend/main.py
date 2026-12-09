"""API Sipakarhutla + penyajian SPA React.

Rute API ada di `rute/` (satu modul per domain); bagian bersama (sesi, peran, kolom
kelas efektif) di `umum.py`. File ini hanya merakit aplikasi FastAPI.
"""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

try:
    from . import konfigurasi, store
    from .model import model
    from .rute import auth, dashboard, insiden, pengguna, titik, unggah, verifikasi
    from .umum import log
except ImportError:  # Vercel menjalankan folder backend/ sebagai akar
    import konfigurasi
    import store
    from model import model
    from rute import auth, dashboard, insiden, pengguna, titik, unggah, verifikasi
    from umum import log

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "frontend" / "dist"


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

for modul in (auth, dashboard, insiden, unggah, titik, verifikasi, pengguna):
    app.include_router(modul.router)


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


# ---------- SPA (frontend hasil build, bila dijalankan sebagai satu server) ----------
# Harus dipasang terakhir: rute "/{path}" menangkap semua yang belum cocok.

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
