"""Tes unggah foto kejadian (tampilan) dan ganti citra GeoTIFF (dipakai model)."""

import uuid
from io import BytesIO

import numpy as np
import pytest
import tifffile
from fastapi.testclient import TestClient
from PIL import Image

from backend import main, scenes, store

from .test_titik import GESERAN_JAUH, _insiden, _login, _titik

POTONGAN = 3 * 1024 * 1024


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
    upload_id = uuid.uuid4().hex
    potongan = [data[i:i + POTONGAN] for i in range(0, len(data), POTONGAN)]
    for idx, isi in enumerate(potongan):
        res = client.put(f"/api/unggah/{upload_id}/{idx}", content=isi)
        assert res.status_code == 200, res.text
    return {"upload_id": upload_id, "jumlah": len(potongan)}


def _file_citra(kode):
    nama = next(n for k, n, _ in scenes.SCENE_FILES if k == kode)
    return (scenes.DARI_FILE / nama).read_bytes()


def _jumlah_citra_db():
    with store.koneksi() as db:
        return db.execute("SELECT COUNT(*) FROM scene_files").fetchone()[0]


# ---------- foto ----------

def test_unggah_ganti_hapus_foto(client):
    k = _insiden(client, "K003")
    assert k["foto_diunggah"] is None

    res = client.put(f"/api/insiden/{k['id']}/foto", content=_gambar(), headers={"Content-Type": "image/png"})
    assert res.status_code == 200, res.text
    assert max(res.json()["lebar"], res.json()["tinggi"]) == store.FOTO_SISI_MAKS
    pertama = res.json()["foto_diunggah"]

    foto = client.get(f"/api/insiden/{k['id']}/foto")
    assert foto.status_code == 200 and foto.headers["content-type"] == "image/jpeg"
    with Image.open(BytesIO(foto.content)) as img:
        assert img.format == "JPEG" and max(img.size) <= store.FOTO_SISI_MAKS
        assert not img.getexif()  # metadata (mis. GPS) dibuang
    assert _insiden(client, "K003")["foto_diunggah"] == pertama
    assert client.get(f"/api/insiden/{k['id']}").json()["foto_diunggah"] == pertama

    # Ganti foto.
    res = client.put(f"/api/insiden/{k['id']}/foto", content=_gambar(800, 600, "JPEG"))
    assert res.status_code == 200 and res.json()["lebar"] == 800

    # Hapus foto.
    assert client.delete(f"/api/insiden/{k['id']}/foto").status_code == 200
    assert client.get(f"/api/insiden/{k['id']}/foto").status_code == 404
    assert client.delete(f"/api/insiden/{k['id']}/foto").status_code == 404
    assert _insiden(client, "K003")["foto_diunggah"] is None


def test_foto_ditolak(client):
    k = _insiden(client, "K003")
    assert client.put(f"/api/insiden/{k['id']}/foto", content=b"bukan gambar").status_code == 400
    besar = b"\xff" * (store.MAKS_FOTO_BYTE + 1)
    assert client.put(f"/api/insiden/{k['id']}/foto", content=besar).status_code == 413
    gif = BytesIO()
    Image.new("RGB", (10, 10)).save(gif, format="GIF")
    assert client.put(f"/api/insiden/{k['id']}/foto", content=gif.getvalue()).status_code == 400
    assert client.put("/api/insiden/99999/foto", content=_gambar(100, 100)).status_code == 404


def test_hapus_kejadian_ikut_hapus_foto(client):
    k = _insiden(client, "K003")
    client.put(f"/api/insiden/{k['id']}/foto", content=_gambar(200, 200))
    client.delete(f"/api/insiden/{k['id']}")
    with store.koneksi() as db:
        assert db.execute("SELECT COUNT(*) FROM incident_photos").fetchone()[0] == 0


# ---------- ganti citra ----------

def test_ganti_citra_klasifikasi_ulang(client):
    k = _insiden(client, "K003")
    titik_lama = {t["kode"]: t for t in client.get("/api/titik").json() if t["insiden"] == "K003"}
    contoh = titik_lama["K003-01"]
    _login(client, "ahli", "ahli123")
    client.post("/api/verifikasi", json={"klasifikasi_id": contoh["klasifikasi_id"], "kelas_final": "Tinggi"})
    _login(client, "petugas", "petugas123")

    # Citra yang sama diunggah ulang -> hasil model identik, tetapi kini dari citra unggahan.
    res = client.post(f"/api/insiden/{k['id']}/citra", json=_unggah(client, _file_citra("K003")))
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
    assert _jumlah_citra_db() == 1

    # Ganti lagi: citra unggahan lama dibuang.
    res = client.post(f"/api/insiden/{k['id']}/citra", json=_unggah(client, _file_citra("K003")))
    assert res.status_code == 200
    assert _jumlah_citra_db() == 1
    with store.koneksi() as db:
        assert db.execute("SELECT kode FROM scene_files").fetchone()[0] == res.json()["scene"]
        assert db.execute("SELECT COUNT(*) FROM upload_chunks").fetchone()[0] == 0


def test_ganti_citra_yang_tidak_mencakup_titik_409(client):
    k = _insiden(client, "K003")
    res = client.post(f"/api/insiden/{k['id']}/citra", json=_unggah(client, _file_citra("K004")))
    assert res.status_code == 409
    assert "K003-01" in res.json()["detail"]
    # Tidak ada yang berubah.
    assert _insiden(client, "K003")["scene"] == "K003"
    assert _jumlah_citra_db() == 0


@pytest.mark.parametrize("jenis", ["acak", "tiga_pita", "resolusi"])
def test_citra_tidak_valid_400(client, jenis, tmp_path):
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


def test_unggahan_belum_lengkap_400(client):
    k = _insiden(client, "K003")
    unggahan = _unggah(client, b"x" * 100)
    unggahan["jumlah"] = 2
    res = client.post(f"/api/insiden/{k['id']}/citra", json=unggahan)
    assert res.status_code == 400 and "belum lengkap" in res.json()["detail"]


def test_potongan_unggahan_dibatasi(client):
    uid = uuid.uuid4().hex
    assert client.put(f"/api/unggah/{uid}/0", content=b"x" * (store.MAKS_POTONGAN_BYTE + 1)).status_code == 413
    assert client.put(f"/api/unggah/{uid}/0", content=b"").status_code == 400
    assert client.put(f"/api/unggah/bukan-id/0", content=b"x").status_code == 400
    assert client.put(f"/api/unggah/{uid}/999", content=b"x").status_code == 400


# ---------- tambah kejadian dengan citra unggahan ----------

def test_tambah_kejadian_dengan_citra_unggahan(client):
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

    # Hapus kejadian -> citra unggahannya ikut dihapus.
    assert client.delete(f"/api/insiden/{baru['id']}").status_code == 200
    assert _jumlah_citra_db() == 0


def test_tambah_kejadian_harus_pilih_satu_sumber(client):
    k = {"nama": "Uji sumber", "tahun": 2023, "provinsi": "Kalteng"}
    assert client.post("/api/insiden", json=k).status_code == 400
    both = {**k, "scene": "K002", "citra": {"upload_id": uuid.uuid4().hex, "jumlah": 1}}
    assert client.post("/api/insiden", json=both).status_code == 400


def test_citra_unggahan_dimuat_ulang_dari_db(client):
    """Setelah cache lokal hilang (mis. cold start Vercel), citra dimuat dari basis data."""
    k = _insiden(client, "K003")
    res = client.post(f"/api/insiden/{k['id']}/citra", json=_unggah(client, _file_citra("K003")))
    kode = res.json()["scene"]
    scenes.lupakan(kode)
    store._path_cache(kode).unlink()
    t = _titik(client, "K003-02")
    assert client.get(f"/api/titik/{t['id']}/patch.png").status_code == 200
    assert store._path_cache(kode).exists()
