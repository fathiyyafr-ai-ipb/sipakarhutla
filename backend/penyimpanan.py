"""Penyimpanan berkas (citra GeoTIFF unggahan dan foto kejadian).

Basis data hanya menyimpan *kunci* berkas (mis. `citra/3f2a….tif`); isinya ada di:

- **supabase**: Supabase Storage (bucket privat) bila SUPABASE_URL dan kunci rahasia diisi:
  SUPABASE_SECRET_KEY (kunci baru `sb_secret_...`) atau SUPABASE_SERVICE_ROLE_KEY (kunci
  JWT lama, dihentikan Supabase awal 2027). Dipakai di Vercel, karena disk Vercel tidak permanen.
- **lokal**: folder di disk (default `backend/data/berkas`, atau SIPAKARHUTLA_BERKAS).
  Untuk laptop/server dengan disk permanen, dan untuk tes.

Browser mengunggah GeoTIFF langsung ke penyimpanan lewat URL bertanda tangan
(`url_unggah`), sehingga batas badan permintaan Vercel (±4,5 MB) tidak berlaku.
Kunci rahasia Supabase hanya dipakai di server dan tidak pernah dikirim ke browser.
"""

import base64
import hashlib
import hmac
import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

try:
    from . import konfigurasi
except ImportError:
    import konfigurasi

DIR_LOKAL_DEFAULT = Path(__file__).resolve().parent / "data" / "berkas"
# Salinan lokal berkas dari Supabase (dibaca model). Boleh hilang; diunduh ulang bila perlu.
CACHE_DEFAULT = Path(tempfile.gettempdir()) / "sipakarhutla_cache"

# Batas ukuran satu berkas paket gratis Supabase; lokal disamakan agar perilakunya sama.
BATAS_SUPABASE = 50 * 1024 * 1024
BATAS_LOKAL = BATAS_SUPABASE
UMUR_URL = 15 * 60  # detik


class GagalPenyimpanan(RuntimeError):
    pass


class BerkasTidakAda(GagalPenyimpanan):
    pass


def _rahasia():
    return konfigurasi.rahasia_sesi()


def kunci_baru(jenis: str, ekstensi: str) -> str:
    """Kunci unik, mis. `citra/<32 hex>.tif`."""
    return f"{jenis}/{uuid.uuid4().hex}.{ekstensi}"


class PenyimpananLokal:
    jenis = "lokal"

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.batas_byte = BATAS_LOKAL

    def _path(self, kunci: str) -> Path:
        path = (self.folder / kunci).resolve()
        if self.folder.resolve() not in path.parents:
            raise GagalPenyimpanan("Kunci berkas tidak valid.")
        return path

    def simpan(self, kunci: str, data: bytes, mime: str):
        path = self._path(kunci)
        path.parent.mkdir(parents=True, exist_ok=True)
        sementara = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        sementara.write_bytes(data)
        os.replace(sementara, path)

    def path_lokal(self, kunci: str) -> Path:
        path = self._path(kunci)
        if not path.exists():
            raise BerkasTidakAda(f"Berkas {kunci} tidak ada.")
        return path

    def baca(self, kunci: str) -> bytes:
        return self.path_lokal(kunci).read_bytes()

    def hapus(self, kunci: str):
        self._path(kunci).unlink(missing_ok=True)

    def ada(self, kunci: str) -> bool:
        return self._path(kunci).exists()

    # Unggah lewat API sendiri (PUT /api/berkas/{token}); token = kunci + kedaluwarsa, ditandatangani.
    def url_unggah(self, kunci: str, mime: str) -> dict:
        muatan = json.dumps({"k": kunci, "exp": int(time.time()) + UMUR_URL}, separators=(",", ":"))
        b64 = base64.urlsafe_b64encode(muatan.encode()).decode().rstrip("=")
        tanda = hmac.new(_rahasia(), b64.encode(), hashlib.sha256).hexdigest()
        return {"url": f"/api/berkas/{b64}.{tanda}", "metode": "PUT", "headers": {"Content-Type": mime}}

    @staticmethod
    def kunci_dari_token(token: str) -> str | None:
        try:
            b64, tanda = token.rsplit(".", 1)
        except ValueError:
            return None
        if not hmac.compare_digest(tanda, hmac.new(_rahasia(), b64.encode(), hashlib.sha256).hexdigest()):
            return None
        try:
            muatan = json.loads(base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)))
        except ValueError:
            return None
        if muatan.get("exp", 0) < time.time():
            return None
        return muatan.get("k")

    def url_unduh(self, kunci: str) -> str | None:
        return None  # disajikan langsung oleh API


class PenyimpananSupabase:
    """Supabase Storage lewat REST API (tanpa dependensi tambahan)."""

    jenis = "supabase"

    def __init__(self, url: str, kunci_layanan: str, bucket: str, cache: Path):
        self.url = url.rstrip("/") + "/storage/v1"
        self.kunci_layanan = kunci_layanan
        self.bucket = bucket
        self.cache = Path(cache)
        self.batas_byte = BATAS_SUPABASE
        self._bucket_siap = False

    # -- HTTP (diganti tiruan dalam tes) --
    def _kirim(self, metode: str, path: str, data: bytes | None = None, headers: dict | None = None):
        """Hasil: (status, header, isi)."""
        req = urllib.request.Request(self.url + path, data=data, method=metode)
        for k, v in self.header_kunci().items():
            req.add_header(k, v)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=60) as res:
                return res.status, dict(res.headers), res.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers or {}), exc.read()
        except urllib.error.URLError as exc:
            raise GagalPenyimpanan(f"Supabase Storage tidak bisa dihubungi: {exc.reason}") from exc

    def header_kunci(self) -> dict:
        """Header autentikasi. Kunci baru (`sb_secret_...`) bukan JWT: dikirim hanya di
        `apikey` (Supabase menolak kunci non-JWT di `Authorization: Bearer`). Kunci lama
        `service_role` (JWT) dikirim di kedua header seperti sebelumnya."""
        if self.kunci_layanan.startswith("sb_"):
            return {"apikey": self.kunci_layanan}
        return {"Authorization": f"Bearer {self.kunci_layanan}", "apikey": self.kunci_layanan}

    def _json(self, metode, path, isi=None):
        data = json.dumps(isi).encode() if isi is not None else None
        status, _, raw = self._kirim(metode, path, data, {"Content-Type": "application/json"})
        try:
            balasan = json.loads(raw or b"null")
        except ValueError:
            balasan = None
        return status, balasan

    def _obj(self, kunci: str) -> str:
        return f"{self.bucket}/{urllib.parse.quote(kunci)}"

    def siapkan_bucket(self):
        """Buat bucket privat bila belum ada (sekali per proses)."""
        if self._bucket_siap:
            return
        status, _ = self._json("GET", f"/bucket/{self.bucket}")
        if status != 200:
            status, balasan = self._json(
                "POST",
                "/bucket",
                {"id": self.bucket, "name": self.bucket, "public": False, "file_size_limit": self.batas_byte},
            )
            pesan = json.dumps(balasan or {}).lower()
            if status not in (200, 201) and "exist" not in pesan and "duplicate" not in pesan:
                raise GagalPenyimpanan(f"Bucket {self.bucket} tidak bisa dibuat (HTTP {status}): {balasan}")
        self._bucket_siap = True

    def simpan(self, kunci: str, data: bytes, mime: str):
        self.siapkan_bucket()
        status, _, raw = self._kirim(
            "POST", f"/object/{self._obj(kunci)}", data, {"Content-Type": mime, "x-upsert": "true"}
        )
        if status not in (200, 201):
            raise GagalPenyimpanan(f"Gagal menyimpan {kunci} (HTTP {status}): {raw[:200]!r}")

    def baca(self, kunci: str) -> bytes:
        status, _, raw = self._kirim("GET", f"/object/authenticated/{self._obj(kunci)}")
        if status in (400, 404):
            raise BerkasTidakAda(f"Berkas {kunci} tidak ada di Supabase Storage.")
        if status != 200:
            raise GagalPenyimpanan(f"Gagal mengunduh {kunci} (HTTP {status}).")
        return raw

    def path_lokal(self, kunci: str) -> Path:
        """Salinan lokal di cache (diunduh sekali). Model membaca GeoTIFF dari disk."""
        path = (self.cache / kunci).resolve()
        if self.cache.resolve() not in path.parents:
            raise GagalPenyimpanan("Kunci berkas tidak valid.")
        if not path.exists():
            data = self.baca(kunci)
            path.parent.mkdir(parents=True, exist_ok=True)
            sementara = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
            sementara.write_bytes(data)
            os.replace(sementara, path)
        return path

    def hapus(self, kunci: str):
        self._json("DELETE", f"/object/{self.bucket}", {"prefixes": [kunci]})
        path = self.cache / kunci
        path.unlink(missing_ok=True)

    def ada(self, kunci: str) -> bool:
        status, _, _ = self._kirim("HEAD", f"/object/authenticated/{self._obj(kunci)}")
        return status == 200

    def url_unggah(self, kunci: str, mime: str) -> dict:
        self.siapkan_bucket()
        status, balasan = self._json("POST", f"/object/upload/sign/{self._obj(kunci)}", {})
        if status != 200 or not balasan or "url" not in balasan:
            raise GagalPenyimpanan(f"URL unggah tidak bisa dibuat (HTTP {status}): {balasan}")
        return {"url": self.url + balasan["url"], "metode": "PUT", "headers": {"Content-Type": mime}}

    def url_unduh(self, kunci: str) -> str | None:
        status, balasan = self._json("POST", f"/object/sign/{self._obj(kunci)}", {"expiresIn": 3600})
        if status != 200 or not balasan:
            raise BerkasTidakAda(f"Berkas {kunci} tidak ada di Supabase Storage.")
        tanda = balasan.get("signedURL") or balasan.get("signedUrl")
        return self.url + tanda


_aktif = None


def aktif():
    """Penyimpanan sesuai env (dibuat sekali; `atur_ulang()` untuk tes)."""
    global _aktif
    if _aktif is None:
        url = os.environ.get("SUPABASE_URL")
        # Kunci baru diutamakan; kunci lama tetap diterima selama masih berlaku.
        kunci = os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
        if url and kunci:
            _aktif = PenyimpananSupabase(
                url,
                kunci,
                os.environ.get("SUPABASE_BUCKET", "sipakarhutla"),
                Path(os.environ.get("SIPAKARHUTLA_CACHE", str(CACHE_DEFAULT))),
            )
        else:
            _aktif = PenyimpananLokal(Path(os.environ.get("SIPAKARHUTLA_BERKAS", str(DIR_LOKAL_DEFAULT))))
    return _aktif


def atur_ulang(penyimpanan=None):
    """Ganti penyimpanan aktif (tes), atau None agar dibaca ulang dari env."""
    global _aktif
    _aktif = penyimpanan
