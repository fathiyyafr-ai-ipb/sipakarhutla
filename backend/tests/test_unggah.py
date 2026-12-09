"""Tes unggah foto kejadian (tampilan) dan citra GeoTIFF (dipakai model).

Berkas disimpan di penyimpanan berkas (folder lokal per tes, atau Supabase Storage
tiruan); basis data hanya menyimpan kuncinya.
"""

import json
import re
import urllib.parse
from io import BytesIO

import numpy as np
import pytest
import tifffile
from fastapi.testclient import TestClient
from PIL import Image

from backend import main, penyimpanan, scenes, store

from .test_titik import GESERAN_JAUH, _insiden, _login, _titik


@pytest.fixture
def client(db_path):
    with TestClient(main.app) as c:
        yield _login(c, "petugas", "petugas123")


def _gambar(lebar=3000, tinggi=2000, fmt="PNG"):
    img = Image.new("RGB", (lebar, tinggi), (180, 90, 40))
    out = BytesIO()
    img.save(out, format=fmt)
    return out.getvalue()


def _unggah(client, data: bytes):
    """Alur browser: minta tujuan unggah, kirim file ke sana, kembalikan kuncinya."""
    res = client.post("/api/unggah/citra", json={"ukuran": len(data)})
    assert res.status_code == 200, res.text
    tujuan = res.json()
    kirim = client.put(tujuan["url"], content=data, headers=tujuan["headers"])
    assert kirim.status_code == 200, kirim.text
    return {"kunci": tujuan["kunci"]}


def _file_citra(kode):
    nama = next(n for k, n, _ in scenes.SCENE_FILES if k == kode)
    return (scenes.DARI_FILE / nama).read_bytes()


def _citra_db():
    with store.koneksi() as db:
        return [dict(r) for r in db.execute("SELECT kode, lokasi, ukuran FROM citra_unggahan")]


def _berkas(p, awalan):
    folder = p.folder / awalan
    return sorted(x.name for x in folder.glob("*")) if folder.exists() else []


# ---------- foto ----------

def test_unggah_ganti_hapus_foto(client, penyimpanan_sementara):
    k = _insiden(client, "K003")
    assert k["foto_diunggah"] is None

    res = client.put(f"/api/insiden/{k['id']}/foto", content=_gambar(), headers={"Content-Type": "image/png"})
    assert res.status_code == 200, res.text
    assert max(res.json()["lebar"], res.json()["tinggi"]) == store.FOTO_SISI_MAKS
    pertama = res.json()["foto_diunggah"]
    # Isi foto ada di penyimpanan berkas; basis data hanya menyimpan kuncinya.
    assert len(_berkas(penyimpanan_sementara, "foto")) == 1
    with store.koneksi() as db:
        kolom = db.execute("SELECT * FROM foto_kejadian").fetchone()
    assert kolom["lokasi"].startswith("foto/") and "data" not in kolom

    foto = client.get(f"/api/insiden/{k['id']}/foto")
    assert foto.status_code == 200 and foto.headers["content-type"] == "image/jpeg"
    with Image.open(BytesIO(foto.content)) as img:
        assert img.format == "JPEG" and max(img.size) <= store.FOTO_SISI_MAKS
        assert not img.getexif()  # metadata (mis. GPS) dibuang
    assert _insiden(client, "K003")["foto_diunggah"] == pertama
    assert client.get(f"/api/insiden/{k['id']}").json()["foto_diunggah"] == pertama

    # Ganti foto: berkas lama ikut dibuang.
    res = client.put(f"/api/insiden/{k['id']}/foto", content=_gambar(800, 600, "JPEG"))
    assert res.status_code == 200 and res.json()["lebar"] == 800
    assert len(_berkas(penyimpanan_sementara, "foto")) == 1

    # Hapus foto.
    assert client.delete(f"/api/insiden/{k['id']}/foto").status_code == 200
    assert client.get(f"/api/insiden/{k['id']}/foto").status_code == 404
    assert client.delete(f"/api/insiden/{k['id']}/foto").status_code == 404
    assert _insiden(client, "K003")["foto_diunggah"] is None
    assert _berkas(penyimpanan_sementara, "foto") == []


def test_foto_ditolak(client):
    k = _insiden(client, "K003")
    assert client.put(f"/api/insiden/{k['id']}/foto", content=b"bukan gambar").status_code == 400
    besar = b"\xff" * (store.MAKS_FOTO_BYTE + 1)
    assert client.put(f"/api/insiden/{k['id']}/foto", content=besar).status_code == 413
    gif = BytesIO()
    Image.new("RGB", (10, 10)).save(gif, format="GIF")
    assert client.put(f"/api/insiden/{k['id']}/foto", content=gif.getvalue()).status_code == 400
    assert client.put("/api/insiden/99999/foto", content=_gambar(100, 100)).status_code == 404


def test_hapus_kejadian_ikut_hapus_foto(client, penyimpanan_sementara):
    k = _insiden(client, "K003")
    client.put(f"/api/insiden/{k['id']}/foto", content=_gambar(200, 200))
    client.delete(f"/api/insiden/{k['id']}")
    with store.koneksi() as db:
        assert db.execute("SELECT COUNT(*) FROM foto_kejadian").fetchone()[0] == 0
    assert _berkas(penyimpanan_sementara, "foto") == []


# ---------- ganti citra ----------

def test_ganti_citra_klasifikasi_ulang(client, penyimpanan_sementara):
    k = _insiden(client, "K003")
    titik_lama = {t["kode"]: t for t in client.get("/api/titik").json() if t["insiden"] == "K003"}
    contoh = titik_lama["K003-01"]
    _login(client, "ahli", "ahli123")
    client.post("/api/verifikasi", json={"klasifikasi_id": contoh["klasifikasi_id"], "kelas_final": "Tinggi"})
    _login(client, "petugas", "petugas123")

    # Citra yang sama diunggah ulang -> hasil model identik, tetapi kini dari citra unggahan.
    unggahan = _unggah(client, _file_citra("K003"))
    res = client.post(f"/api/insiden/{k['id']}/citra", json=unggahan)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["scene"].startswith("U") and body["titik_diklasifikasi_ulang"] == len(titik_lama)
    assert body["verifikasi_dihapus"] == 1

    baru = _insiden(client, "K003")
    assert baru["scene"] == body["scene"] and baru["citra_unggahan"] is True
    for t in client.get("/api/titik").json():
        if t["insiden"] != "K003":
            continue
        assert t["scene"] == body["scene"]
        assert t["kelas_model"] == titik_lama[t["kode"]]["kelas_model"]
        assert t["keyakinan"] == pytest.approx(titik_lama[t["kode"]]["keyakinan"], abs=1e-4)
        assert t["dikoreksi"] is False
    assert client.get(f"/api/titik/{contoh['id']}/patch.png").status_code == 200
    assert client.get(f"/api/insiden/{k['id']}/thumbnail").status_code == 200
    # Basis data hanya menyimpan kunci; isinya di penyimpanan berkas.
    assert [c["lokasi"] for c in _citra_db()] == [unggahan["kunci"]]
    assert len(_berkas(penyimpanan_sementara, "citra")) == 1

    # Ganti lagi: citra unggahan lama (catatan + berkas) dibuang.
    kedua = _unggah(client, _file_citra("K003"))
    assert client.post(f"/api/insiden/{k['id']}/citra", json=kedua).status_code == 200
    assert [c["lokasi"] for c in _citra_db()] == [kedua["kunci"]]
    assert _berkas(penyimpanan_sementara, "citra") == [kedua["kunci"].split("/")[1]]


def test_ganti_citra_yang_tidak_mencakup_titik_409(client, penyimpanan_sementara):
    k = _insiden(client, "K003")
    res = client.post(f"/api/insiden/{k['id']}/citra", json=_unggah(client, _file_citra("K004")))
    assert res.status_code == 409
    assert "K003-01" in res.json()["detail"]
    # Tidak ada yang berubah, dan unggahan yang ditolak dibuang dari penyimpanan.
    assert _insiden(client, "K003")["scene"] == "K003"
    assert _citra_db() == []
    assert _berkas(penyimpanan_sementara, "citra") == []


@pytest.mark.parametrize("jenis", ["acak", "tiga_pita", "resolusi"])
def test_citra_tidak_valid_400(client, jenis, penyimpanan_sementara):
    k = _insiden(client, "K003")
    if jenis == "acak":
        data = b"bukan tiff" * 1000
    elif jenis == "tiga_pita":
        out = BytesIO()
        tifffile.imwrite(out, np.zeros((200, 200, 3), np.int16))
        data = out.getvalue()
    else:
        # Georeferensi benar tetapi resolusi 30 m.
        asli = tifffile.TiffFile(scenes.SCENES["K003"].path)
        page = asli.pages[0]
        tags = [
            (33550, "d", 3, (30.0, 30.0, 0.0), True),
            (33922, "d", 6, page.tags["ModelTiepointTag"].value, True),
            (34735, "H", len(page.tags["GeoKeyDirectoryTag"].value), page.tags["GeoKeyDirectoryTag"].value, True),
        ]
        asli.close()
        out = BytesIO()
        tifffile.imwrite(
            out, np.zeros((300, 300, 6), np.int16), photometric="minisblack",
            planarconfig="contig", extratags=tags,
        )
        data = out.getvalue()
    res = client.post(f"/api/insiden/{k['id']}/citra", json=_unggah(client, data))
    assert res.status_code == 400, res.text
    if jenis == "resolusi":
        assert "10 m" in res.json()["detail"]
    assert _insiden(client, "K003")["scene"] == "K003"
    assert _berkas(penyimpanan_sementara, "citra") == []


def test_unggahan_belum_terkirim_400(client):
    k = _insiden(client, "K003")
    tujuan = client.post("/api/unggah/citra", json={"ukuran": 1000}).json()
    res = client.post(f"/api/insiden/{k['id']}/citra", json={"kunci": tujuan["kunci"]})
    assert res.status_code == 400 and "belum terunggah" in res.json()["detail"]


def test_batas_unggah_dan_token(client, penyimpanan_sementara):
    batas = penyimpanan_sementara.batas_byte
    assert client.post("/api/unggah/citra", json={"ukuran": batas + 1}).status_code == 413
    tujuan = client.post("/api/unggah/citra", json={"ukuran": 10}).json()
    assert tujuan["penyimpanan"] == "lokal" and tujuan["url"].startswith("/api/berkas/")
    # Token dipalsukan / dibuat sendiri -> ditolak.
    assert client.put(tujuan["url"] + "x", content=b"x").status_code == 403
    assert client.put("/api/berkas/abc.def", content=b"x").status_code == 403
    assert client.put(tujuan["url"], content=b"").status_code == 400
    # Kunci di luar pola tidak diterima.
    k = _insiden(client, "K003")
    assert client.post(f"/api/insiden/{k['id']}/citra", json={"kunci": "../../rahasia.tif"}).status_code == 422
    # Tanpa login tidak bisa minta tujuan unggah.
    with TestClient(main.app) as anon:
        assert anon.post("/api/unggah/citra", json={"ukuran": 10}).status_code == 401


def test_kunci_tidak_bisa_dipakai_dua_kali(client):
    unggahan = _unggah(client, _file_citra("K002"))
    data = {"nama": "Kejadian A", "tahun": 2023, "provinsi": "Kalsel", "citra": unggahan}
    assert client.post("/api/insiden", json=data).status_code == 200
    res = client.post("/api/insiden", json={**data, "nama": "Kejadian B"})
    assert res.status_code == 409


# ---------- tambah kejadian dengan citra unggahan ----------

def test_tambah_kejadian_dengan_citra_unggahan(client, penyimpanan_sementara):
    res = client.post(
        "/api/insiden",
        json={"nama": "Kejadian citra baru", "tahun": 2023, "provinsi": "Kalimantan Selatan",
              "citra": _unggah(client, _file_citra("K002"))},
    )
    assert res.status_code == 200, res.text
    baru = res.json()
    assert baru["kode"] == "K008" and baru["citra_unggahan"] is True and baru["scene"].startswith("U")
    area = [a for a in client.get("/api/scene-areas").json() if a["unggahan"]]
    assert [a["insiden"]["kode"] for a in area] == ["K008"]

    # Titik pada kejadian baru memakai kode K008-NN.
    acuan = _titik(client, "K002-01")
    for dlat, dlon in GESERAN_JAUH:
        res = client.post(
            "/api/titik",
            json={"nama": "Desa Uji", "lat": acuan["lat"] + dlat, "lon": acuan["lon"] + dlon,
                  "insiden_id": baru["id"]},
        )
        if res.status_code == 200:
            break
    assert res.status_code == 200 and res.json()["kode"] == "K008-01"

    # Hapus kejadian -> catatan dan berkas citra unggahannya ikut dihapus.
    assert client.delete(f"/api/insiden/{baru['id']}").status_code == 200
    assert _citra_db() == []
    assert _berkas(penyimpanan_sementara, "citra") == []


def test_tambah_kejadian_gagal_membuang_unggahan(client, penyimpanan_sementara):
    unggahan = _unggah(client, _file_citra("K002"))
    res = client.post(
        "/api/insiden",
        json={"kode": "K003", "nama": "Kode bentrok", "tahun": 2023, "provinsi": "Kalsel", "citra": unggahan},
    )
    assert res.status_code == 409
    assert _berkas(penyimpanan_sementara, "citra") == []


def test_tambah_kejadian_harus_pilih_satu_sumber(client):
    k = {"nama": "Uji sumber", "tahun": 2023, "provinsi": "Kalteng"}
    assert client.post("/api/insiden", json=k).status_code == 400
    both = {**k, "scene": "K002", "citra": {"kunci": "citra/" + "a" * 32 + ".tif"}}
    assert client.post("/api/insiden", json=both).status_code == 400


def test_citra_unggahan_dimuat_ulang_dari_penyimpanan(client):
    """Setelah proses dimulai ulang (registri scene kosong), citra dimuat dari penyimpanan."""
    k = _insiden(client, "K003")
    kode = client.post(f"/api/insiden/{k['id']}/citra", json=_unggah(client, _file_citra("K003"))).json()["scene"]
    scenes.lupakan(kode)
    t = _titik(client, "K003-02")
    assert client.get(f"/api/titik/{t['id']}/patch.png").status_code == 200
    assert kode in scenes._tambahan


def test_berkas_citra_hilang_404_bukan_500(client, penyimpanan_sementara):
    """Catatan citra unggahan ada di basis data, tetapi berkasnya terhapus dari penyimpanan."""
    k = _insiden(client, "K003")
    kunci = _unggah(client, _file_citra("K003"))
    kode = client.post(f"/api/insiden/{k['id']}/citra", json=kunci).json()["scene"]
    penyimpanan_sementara.hapus(kunci["kunci"])
    scenes.lupakan(kode)  # seperti proses baru (cold start)
    t = _titik(client, "K003-02")
    for url in (f"/api/titik/{t['id']}", f"/api/titik/{t['id']}/patch.png",
                f"/api/insiden/{k['id']}", f"/api/insiden/{k['id']}/thumbnail"):
        res = client.get(url)
        assert res.status_code == 404, (url, res.status_code)
        assert "tidak ada di penyimpanan" in res.json()["detail"]
    # Halaman lain tetap jalan; area yang citranya hilang dilewati.
    assert client.get("/api/dashboard").status_code == 200
    area = client.get("/api/scene-areas")
    assert area.status_code == 200 and kode not in [a["kode"] for a in area.json()]


# ---------- migrasi dari versi lama (isi berkas di basis data) ----------

def test_migrasi_berkas_dari_basis_data(db_path, penyimpanan_sementara):
    isi_citra = _file_citra("K003")
    isi_foto = _gambar(50, 40, "JPEG")
    with store.koneksi() as db:
        insiden_id = db.execute("SELECT id FROM incidents WHERE kode = 'K003'").fetchone()[0]
        blob = "BYTEA" if db.pg else "BLOB"
        db.execute(
            f"CREATE TABLE scene_files (kode TEXT PRIMARY KEY, nama TEXT, tahun INTEGER, data {blob},"
            " ukuran INTEGER, diunggah TEXT, oleh TEXT)"
        )
        db.execute(
            f"CREATE TABLE incident_photos (insiden_id INTEGER PRIMARY KEY, mime TEXT, data {blob},"
            " lebar INTEGER, tinggi INTEGER, diunggah TEXT, oleh TEXT)"
        )
        db.execute("CREATE TABLE upload_chunks (upload_id TEXT, idx INTEGER, data TEXT, dibuat TEXT)")
        db.execute(
            "INSERT INTO scene_files VALUES (?,?,?,?,?,?,?)",
            ("ULAMA00001", "Citra unggahan K003", 2023, isi_citra, len(isi_citra), "2026-11-29T21:02:20", "Rani"),
        )
        db.execute(
            "INSERT INTO incident_photos VALUES (?,?,?,?,?,?,?)",
            (insiden_id, "image/jpeg", isi_foto, 50, 40, "2026-11-29T21:05:00", "Rani"),
        )
        db.execute("UPDATE incidents SET scene = 'ULAMA00001' WHERE id = ?", (insiden_id,))
        db.execute("UPDATE points SET scene = 'ULAMA00001' WHERE insiden_id = ?", (insiden_id,))

    store.init_db()
    store.init_db()  # aman dijalankan ulang

    with store.koneksi() as db:
        for lama in ("scene_files", "incident_photos", "upload_chunks"):
            assert not db.ada_tabel(lama)
        citra = db.execute("SELECT * FROM citra_unggahan").fetchone()
        foto = db.execute("SELECT * FROM foto_kejadian").fetchone()
    assert citra["kode"] == "ULAMA00001" and citra["ukuran"] == len(isi_citra)
    assert penyimpanan_sementara.baca(citra["lokasi"]) == isi_citra
    assert penyimpanan_sementara.baca(foto["lokasi"]) == isi_foto
    assert foto["insiden_id"] == insiden_id and foto["diunggah"] == "2026-11-29T21:05:00"
    with TestClient(main.app) as c:
        _login(c, "petugas", "petugas123")
        t = _titik(c, "K003-02")
        assert c.get(f"/api/titik/{t['id']}/patch.png").status_code == 200
        assert c.get(f"/api/insiden/{insiden_id}/foto").content == isi_foto


# ---------- Supabase Storage (tiruan REST API) ----------

class SupabaseTiruan:
    """Meniru endpoint Supabase Storage yang dipakai penyimpanan.PenyimpananSupabase."""

    def __init__(self):
        self.objek = {}
        self.bucket = set()
        self.permintaan = []

    def __call__(self, metode, path, data=None, headers=None):
        self.permintaan.append((metode, path, dict(headers or {})))
        path, _, query = path.partition("?")

        def js(status, isi):
            return status, {}, json.dumps(isi).encode()

        if metode == "GET" and path.startswith("/bucket/"):
            nama = path.split("/")[2]
            return js(200, {"id": nama}) if nama in self.bucket else js(404, {"error": "not found"})
        if metode == "POST" and path == "/bucket":
            self.bucket.add(json.loads(data)["id"])
            return js(200, {"name": json.loads(data)["id"]})
        if m := re.fullmatch(r"/object/upload/sign/([^/]+)/(.+)", path):
            if metode == "POST":
                return js(200, {"url": f"{path}?token=tok-{m.group(2)}"})
            if metode == "PUT":  # browser mengirim file ke URL bertanda tangan
                assert query == "token=tok-" + m.group(2)
                self.objek[urllib.parse.unquote(m.group(2))] = data
                return js(200, {"Key": m.group(2)})
        if m := re.fullmatch(r"/object/sign/([^/]+)/(.+)", path):
            kunci = urllib.parse.unquote(m.group(2))
            if kunci not in self.objek:
                return js(400, {"error": "not_found"})
            return js(200, {"signedURL": f"/object/sign/{m.group(1)}/{m.group(2)}?token=unduh"})
        if m := re.fullmatch(r"/object/authenticated/([^/]+)/(.+)", path):
            kunci = urllib.parse.unquote(m.group(2))
            if kunci not in self.objek:
                return js(400, {"error": "not_found"})
            return 200, {}, self.objek[kunci]
        if metode == "DELETE" and re.fullmatch(r"/object/[^/]+", path):
            for k in json.loads(data)["prefixes"]:
                self.objek.pop(k, None)
            return js(200, [])
        if m := re.fullmatch(r"/object/([^/]+)/(.+)", path):
            if metode == "POST":
                assert headers.get("x-upsert") == "true"
                self.objek[urllib.parse.unquote(m.group(2))] = data
                return js(200, {"Key": m.group(2)})
        return js(404, {"error": f"tidak ditiru: {metode} {path}"})


@pytest.fixture
def supabase(tmp_path, monkeypatch):
    tiruan = SupabaseTiruan()
    p = penyimpanan.PenyimpananSupabase("https://proyek.supabase.co", "kunci-rahasia", "sipakarhutla", tmp_path / "cache")
    monkeypatch.setattr(p, "_kirim", tiruan)
    penyimpanan.atur_ulang(p)
    return p, tiruan


def _kirim_dari_browser(tiruan, url, data):
    """Simulasikan PUT browser ke URL bertanda tangan Supabase."""
    assert url.startswith("https://proyek.supabase.co/storage/v1/object/upload/sign/")
    return tiruan("PUT", url.removeprefix("https://proyek.supabase.co/storage/v1"), data, {})


def test_supabase_alur_citra_dan_foto(client, supabase):
    p, tiruan = supabase
    k = _insiden(client, "K003")

    # Unggah citra: browser mengirim langsung ke Supabase, kunci rahasia tidak ikut keluar.
    tujuan = client.post("/api/unggah/citra", json={"ukuran": 100}).json()
    assert tujuan["penyimpanan"] == "supabase" and "kunci-rahasia" not in json.dumps(tujuan)
    assert tiruan.bucket == {"sipakarhutla"}
    _kirim_dari_browser(tiruan, tujuan["url"], _file_citra("K003"))
    res = client.post(f"/api/insiden/{k['id']}/citra", json={"kunci": tujuan["kunci"]})
    assert res.status_code == 200, res.text
    assert list(tiruan.objek) == [tujuan["kunci"]]

    # Cache lokal hilang (cold start) -> diunduh ulang dari Supabase.
    import shutil
    shutil.rmtree(p.cache)
    scenes.lupakan(res.json()["scene"])
    t = _titik(client, "K003-02")
    assert client.get(f"/api/titik/{t['id']}/patch.png").status_code == 200

    # Foto: disimpan di Supabase, GET dialihkan ke tautan bertanda tangan.
    assert client.put(f"/api/insiden/{k['id']}/foto", content=_gambar(300, 200)).status_code == 200
    kunci_foto = [x for x in tiruan.objek if x.startswith("foto/")]
    assert len(kunci_foto) == 1
    foto = client.get(f"/api/insiden/{k['id']}/foto", follow_redirects=False)
    assert foto.status_code == 302
    assert foto.headers["location"].startswith("https://proyek.supabase.co/storage/v1/object/sign/sipakarhutla/foto/")

    # Hapus kejadian -> objek di Supabase ikut dihapus.
    assert client.delete(f"/api/insiden/{k['id']}").status_code == 200
    assert tiruan.objek == {}
    # Semua permintaan ke Supabase memakai kunci layanan lewat header, bukan URL.
    assert all("kunci-rahasia" not in path for _, path, _ in tiruan.permintaan)


def test_supabase_batas_50mb(client, supabase):
    assert client.post("/api/unggah/citra", json={"ukuran": 50 * 1024 * 1024 + 1}).status_code == 413
    # Penyimpanan Supabase tidak menerima unggahan lewat endpoint lokal.
    assert client.put("/api/berkas/abc.def", content=b"x").status_code == 404


def test_supabase_tidak_terjangkau_502(client, supabase, monkeypatch):
    p, _ = supabase

    def mati(*a, **k):
        raise penyimpanan.GagalPenyimpanan("Supabase Storage tidak bisa dihubungi: timeout")

    monkeypatch.setattr(p, "_kirim", mati)
    assert client.post("/api/unggah/citra", json={"ukuran": 100}).status_code == 502


def test_supabase_kunci_baru_dan_lama(monkeypatch):
    penyimpanan.atur_ulang(None)
    monkeypatch.setenv("SUPABASE_URL", "https://proyek.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "eyJ.lama.jwt")
    lama = penyimpanan.aktif()
    assert lama.jenis == "supabase"
    assert lama.header_kunci() == {"Authorization": "Bearer eyJ.lama.jwt", "apikey": "eyJ.lama.jwt"}

    # Kunci baru diutamakan dan tidak dikirim di Authorization (bukan JWT).
    penyimpanan.atur_ulang(None)
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_abc123")
    baru = penyimpanan.aktif()
    assert baru.header_kunci() == {"apikey": "sb_secret_abc123"}

    # Header itulah yang benar-benar dikirim.
    terkirim = {}

    class Balasan:
        status, headers = 200, {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"

    def urlopen(req, timeout):
        terkirim.update({k.lower(): v for k, v in req.header_items()})
        return Balasan()

    monkeypatch.setattr(penyimpanan.urllib.request, "urlopen", urlopen)
    baru._kirim("GET", "/bucket/sipakarhutla")
    assert terkirim["apikey"] == "sb_secret_abc123" and "authorization" not in terkirim
    penyimpanan.atur_ulang(None)
