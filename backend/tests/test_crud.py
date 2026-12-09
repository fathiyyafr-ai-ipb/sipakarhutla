"""Tes tambah/ubah/hapus untuk kejadian, titik, verifikasi, dan pengguna.

Kejadian dan titik boleh diubah/dihapus semua pengguna yang masuk. Keputusan
verifikasi (buat/ubah/hapus) dan pengelolaan pengguna khusus akun ahli.
"""

import pytest
from fastapi.testclient import TestClient

from backend import main, store

from .test_titik import _insiden, _login, _titik


@pytest.fixture
def client(db_path):
    with TestClient(main.app) as c:
        yield _login(c, "petugas", "petugas123")


@pytest.fixture
def ahli(db_path):
    with TestClient(main.app) as c:
        yield _login(c, "ahli", "ahli123")


def _verifikasi(client, titik, kelas_final, catatan=""):
    _login(client, "ahli", "ahli123")
    res = client.post(
        "/api/verifikasi",
        json={"klasifikasi_id": titik["klasifikasi_id"], "kelas_final": kelas_final, "catatan": catatan},
    )
    assert res.status_code == 200, res.text
    _login(client, "petugas", "petugas123")
    return client.get(f"/api/titik/{titik['id']}").json()["verifikasi"][0]


# ---------- kejadian ----------

def test_ubah_kejadian(client):
    k = _insiden(client, "K003")
    res = client.put(
        f"/api/insiden/{k['id']}",
        json={"nama": "  Kebakaran  Pulang Pisau ", "tahun": 2023, "provinsi": "Kalimantan Tengah",
              "ringkasan": "Uji ubah."},
    )
    assert res.status_code == 200, res.text
    assert res.json()["nama"] == "Kebakaran Pulang Pisau"
    detail = client.get(f"/api/insiden/{k['id']}").json()
    assert detail["provinsi"] == "Kalimantan Tengah" and detail["kode"] == "K003"


def test_ubah_kejadian_validasi(client):
    k = _insiden(client, "K003")
    res = client.put(f"/api/insiden/{k['id']}", json={"nama": "ab", "tahun": 2023, "provinsi": "Kalteng"})
    assert res.status_code == 422
    assert client.put("/api/insiden/99999", json={"nama": "Abc", "tahun": 2023, "provinsi": "Kal"}).status_code == 404


def test_hapus_kejadian_menghapus_titiknya(client):
    k = _insiden(client, "K002")
    titik = _titik(client, "K002-01")
    _verifikasi(client, titik, "Tinggi")
    sebelum = client.get("/api/dashboard").json()["statistik"]

    res = client.delete(f"/api/insiden/{k['id']}")
    assert res.status_code == 200 and res.json()["titik_terhapus"] == k["titik"]

    assert all(i["kode"] != "K002" for i in client.get("/api/insiden").json())
    assert all(t["insiden"] != "K002" for t in client.get("/api/titik").json())
    sesudah = client.get("/api/dashboard").json()["statistik"]
    assert sesudah["titik"] == sebelum["titik"] - k["titik"]
    assert sesudah["kejadian"] == sebelum["kejadian"] - 1
    with store.koneksi() as db:
        assert db.execute("SELECT COUNT(*) FROM verifications").fetchone()[0] == 0
    assert client.get(f"/api/insiden/{k['id']}").status_code == 404


def test_tambah_kejadian_pada_area_kosong(client):
    k = _insiden(client, "K002")
    client.delete(f"/api/insiden/{k['id']}")
    area = next(a for a in client.get("/api/scene-areas").json() if a["kode"] == "K002")
    assert area["insiden"] is None

    res = client.post(
        "/api/insiden",
        json={"scene": "K002", "kode": "k002b", "nama": "Kejadian ulang K002", "tahun": 2023,
              "provinsi": "Kalimantan Selatan", "ringkasan": ""},
    )
    assert res.status_code == 200, res.text
    baru = res.json()
    assert baru["kode"] == "K002B" and baru["scene"] == "K002" and baru["titik"] == 0

    # Titik baru di area itu memakai awalan kode kejadian baru.
    acuan = {"lat": -3.159158, "lon": 114.839307}  # bekas K002-01 (sudah terhapus)
    res = client.post(
        "/api/titik",
        json={"nama": "Desa Uji Baru", "lat": acuan["lat"], "lon": acuan["lon"], "insiden_id": baru["id"]},
    )
    assert res.status_code == 200, res.text
    assert res.json()["kode"] == "K002B-01"


def test_tambah_kejadian_ditolak(client):
    # Area sudah dipakai.
    res = client.post(
        "/api/insiden",
        json={"scene": "K003", "nama": "Dobel", "tahun": 2023, "provinsi": "Kalteng"},
    )
    assert res.status_code == 409
    # Area tidak ada.
    res = client.post(
        "/api/insiden", json={"scene": "K999", "nama": "Tidak ada", "tahun": 2023, "provinsi": "Kalteng"}
    )
    assert res.status_code == 400
    # Kode tidak valid.
    res = client.post(
        "/api/insiden",
        json={"scene": "K003", "kode": "K-01", "nama": "Kode salah", "tahun": 2023, "provinsi": "Kalteng"},
    )
    assert res.status_code == 422


# ---------- titik ----------

def test_ubah_nama_titik_tanpa_klasifikasi_ulang(client):
    t = _titik(client, "K003-02")
    v = _verifikasi(client, t, "Tinggi")
    res = client.put(
        f"/api/titik/{t['id']}",
        json={"nama": " Desa  Baru ", "catatan": "catatan baru", "lat": t["lat"], "lon": t["lon"]},
    )
    assert res.status_code == 200, res.text
    assert res.json() == {"ok": True, "diklasifikasi_ulang": False, "verifikasi_dihapus": 0}
    d = client.get(f"/api/titik/{t['id']}").json()
    assert d["nama"] == "Desa Baru" and d["catatan"] == "catatan baru" and d["kode"] == "K003-02"
    assert [x["id"] for x in d["verifikasi"]] == [v["id"]]


def test_pindah_titik_klasifikasi_ulang_dan_hapus_verifikasi(client):
    t = _titik(client, "K003-02")
    _verifikasi(client, t, "Tinggi")
    sebelum = client.get(f"/api/titik/{t['id']}").json()
    for dlat, dlon in [(0.001, 0), (0, 0.001), (-0.001, 0), (0, -0.001), (0.002, 0.002)]:
        res = client.put(
            f"/api/titik/{t['id']}",
            json={"nama": t["nama"], "lat": t["lat"] + dlat, "lon": t["lon"] + dlon},
        )
        if res.status_code == 200:
            break
        assert res.status_code in (400, 409), res.text
    assert res.status_code == 200
    assert res.json()["diklasifikasi_ulang"] is True and res.json()["verifikasi_dihapus"] == 1
    d = client.get(f"/api/titik/{t['id']}").json()
    assert d["verifikasi"] == [] and d["status"] != "terverifikasi"
    assert d["kode"] == "K003-02"
    assert (d["lat"], d["lon"]) != (sebelum["lat"], sebelum["lon"])


def test_pindah_titik_ke_dekat_titik_lain_409(client):
    t = _titik(client, "K003-02")
    lain = _titik(client, "K003-01")
    res = client.put(
        f"/api/titik/{t['id']}", json={"nama": t["nama"], "lat": lain["lat"] + 0.00003, "lon": lain["lon"]}
    )
    assert res.status_code == 409
    assert res.json()["detail"]["titik_ada"] == "K003-01"


def test_pindah_titik_keluar_area_400(client):
    t = _titik(client, "K003-02")
    res = client.put(f"/api/titik/{t['id']}", json={"nama": t["nama"], "lat": 0.0, "lon": 100.0})
    assert res.status_code == 400


def test_hapus_titik(client):
    t = _titik(client, "K004-03")
    _verifikasi(client, t, "Sedang")
    assert client.delete(f"/api/titik/{t['id']}").status_code == 200
    assert client.get(f"/api/titik/{t['id']}").status_code == 404
    assert client.delete(f"/api/titik/{t['id']}").status_code == 404
    with store.koneksi() as db:
        assert db.execute(
            "SELECT COUNT(*) FROM classifications WHERE id = ?", (t["klasifikasi_id"],)
        ).fetchone()[0] == 0


# ---------- verifikasi ----------

def test_ubah_verifikasi(client):
    t = next(x for x in client.get("/api/titik").json() if x["kelas_model"] == "Rendah")
    v = _verifikasi(client, t, "Rendah")
    assert v["keputusan"] == "dikonfirmasi"
    _login(client, "ahli", "ahli123")
    res = client.put(f"/api/verifikasi/{v['id']}", json={"kelas_final": "Tinggi", "catatan": "revisi"})
    assert res.status_code == 200 and res.json()["keputusan"] == "dikoreksi"
    sesudah = _titik(client, t["kode"])
    assert sesudah["kelas"] == "Tinggi" and sesudah["dikoreksi"] is True
    assert client.put(f"/api/verifikasi/{v['id']}", json={"kelas_final": "Besar"}).status_code == 400


def test_hapus_verifikasi_mengembalikan_status(client):
    t = next(x for x in client.get("/api/titik").json() if x["status"] == "menunggu_ahli")
    v = _verifikasi(client, t, "Tinggi")
    assert _titik(client, t["kode"])["status"] == "terverifikasi"
    _login(client, "ahli", "ahli123")
    res = client.delete(f"/api/verifikasi/{v['id']}")
    assert res.status_code == 200 and res.json()["status"] == "menunggu_ahli"
    kembali = _titik(client, t["kode"])
    assert kembali["status"] == "menunggu_ahli" and kembali["dikoreksi"] is False
    assert client.delete(f"/api/verifikasi/{v['id']}").status_code == 404


def test_verifikasi_baru_tetap_khusus_ahli(client):
    t = client.get("/api/titik").json()[0]
    res = client.post("/api/verifikasi", json={"klasifikasi_id": t["klasifikasi_id"], "kelas_final": "Rendah"})
    assert res.status_code == 403


def test_petugas_tidak_bisa_ubah_atau_hapus_verifikasi(client):
    t = next(x for x in client.get("/api/titik").json() if x["kelas_model"] == "Rendah")
    v = _verifikasi(client, t, "Rendah")
    res = client.put(f"/api/verifikasi/{v['id']}", json={"kelas_final": "Tinggi"})
    assert res.status_code == 403
    assert client.delete(f"/api/verifikasi/{v['id']}").status_code == 403
    sesudah = _titik(client, t["kode"])
    assert sesudah["kelas"] == "Rendah" and sesudah["status"] == "terverifikasi"


def test_petugas_tidak_bisa_kelola_pengguna(client):
    me = client.get("/api/me").json()
    pengguna = {"username": "uji_p", "nama": "Uji Petugas", "role": "ahli", "password": "rahasia1"}
    assert client.get("/api/pengguna").status_code == 403
    assert client.post("/api/pengguna", json=pengguna).status_code == 403
    # Termasuk menaikkan peran diri sendiri menjadi ahli.
    naik = {"username": me["username"], "nama": me["nama"], "role": "ahli"}
    assert client.put(f"/api/pengguna/{me['id']}", json=naik).status_code == 403
    assert client.delete("/api/pengguna/1").status_code == 403
    assert client.get("/api/me").json()["role"] == "petugas"
    with store.koneksi() as db:
        assert db.execute("SELECT COUNT(*) FROM users WHERE username = 'uji_p'").fetchone()[0] == 0


# ---------- pengguna ----------

def test_crud_pengguna(ahli):
    res = ahli.post(
        "/api/pengguna",
        json={"username": " Sari.P ", "nama": "Sari Petugas", "role": "petugas", "password": "rahasia1"},
    )
    assert res.status_code == 200, res.text
    baru = res.json()
    assert baru["username"] == "sari.p" and baru["jumlah_verifikasi"] == 0
    assert "password" not in baru and "password_hash" not in baru
    assert any(u["username"] == "sari.p" for u in ahli.get("/api/pengguna").json())

    # Duplikat username.
    dup = ahli.post(
        "/api/pengguna", json={"username": "sari.p", "nama": "Lain", "role": "ahli", "password": "rahasia1"}
    )
    assert dup.status_code == 409

    # Ubah tanpa kata sandi -> sandi lama tetap berlaku.
    res = ahli.put(
        f"/api/pengguna/{baru['id']}",
        json={"username": "sari.p", "nama": "Sari Ahli", "role": "ahli", "password": ""},
    )
    assert res.status_code == 200 and res.json()["role"] == "ahli"
    with TestClient(main.app) as lain:
        assert lain.post("/api/auth/login", json={"username": "sari.p", "password": "rahasia1"}).status_code == 200
        # Ganti sandi.
        ahli.put(
            f"/api/pengguna/{baru['id']}",
            json={"username": "sari.p", "nama": "Sari Ahli", "role": "ahli", "password": "sandibaru"},
        )
        assert lain.post("/api/auth/login", json={"username": "sari.p", "password": "rahasia1"}).status_code == 401
        assert lain.post("/api/auth/login", json={"username": "sari.p", "password": "sandibaru"}).status_code == 200
        # Hapus -> sesi yang masih ada ikut tidak berlaku.
        assert ahli.delete(f"/api/pengguna/{baru['id']}").status_code == 200
        assert lain.get("/api/me").status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {"username": "ab", "nama": "Nama", "role": "petugas", "password": "rahasia1"},
        {"username": "a b c", "nama": "Nama", "role": "petugas", "password": "rahasia1"},
        {"username": "valid1", "nama": "Nm", "role": "petugas", "password": "rahasia1"},
        {"username": "valid1", "nama": "Nama", "role": "admin", "password": "rahasia1"},
        {"username": "valid1", "nama": "Nama", "role": "petugas", "password": "123"},
        {"username": "valid1", "nama": "Nama", "role": "petugas"},
    ],
)
def test_pengguna_validasi_422(ahli, body):
    assert ahli.post("/api/pengguna", json=body).status_code == 422


def test_tidak_bisa_hapus_diri_sendiri(ahli):
    me = ahli.get("/api/me").json()
    assert ahli.delete(f"/api/pengguna/{me['id']}").status_code == 400


def test_ahli_terakhir_dilindungi(ahli):
    satu = next(u for u in ahli.get("/api/pengguna").json() if u["role"] == "ahli")
    res = ahli.put(
        f"/api/pengguna/{satu['id']}",
        json={"username": satu["username"], "nama": satu["nama"], "role": "petugas"},
    )
    assert res.status_code == 409
    # Satu-satunya ahli adalah akun yang sedang dipakai, jadi tidak bisa dihapus.
    assert ahli.delete(f"/api/pengguna/{satu['id']}").status_code == 400


def test_pengguna_dengan_verifikasi_tidak_bisa_dihapus(ahli):
    ahli.post(
        "/api/pengguna",
        json={"username": "ahli2", "nama": "Ahli Kedua", "role": "ahli", "password": "rahasia1"},
    )
    t = ahli.get("/api/titik").json()[0]
    _login(ahli, "ahli2", "rahasia1")
    ahli.post("/api/verifikasi", json={"klasifikasi_id": t["klasifikasi_id"], "kelas_final": "Tinggi"})
    _login(ahli, "ahli", "ahli123")
    ahli2 = next(u for u in ahli.get("/api/pengguna").json() if u["username"] == "ahli2")
    assert ahli2["jumlah_verifikasi"] == 1
    res = ahli.delete(f"/api/pengguna/{ahli2['id']}")
    assert res.status_code == 409 and "verifikasi" in res.json()["detail"]


def test_semua_endpoint_ubah_butuh_login(db_path):
    insiden = {"scene": "K003", "nama": "Uji", "tahun": 2023, "provinsi": "Kalteng"}
    titik = {"nama": "Desa Uji", "lat": -2.74, "lon": 114.16}
    pengguna = {"username": "uji_anon", "nama": "Uji Anon", "role": "petugas", "password": "rahasia1"}
    with TestClient(main.app) as anon:
        for metode, url, body in [
            ("post", "/api/insiden", insiden), ("put", "/api/insiden/1", insiden),
            ("delete", "/api/insiden/1", None),
            ("put", "/api/titik/1", titik), ("delete", "/api/titik/1", None),
            ("put", "/api/verifikasi/1", {"kelas_final": "Rendah"}), ("delete", "/api/verifikasi/1", None),
            ("get", "/api/pengguna", None), ("post", "/api/pengguna", pengguna),
            ("put", "/api/pengguna/1", pengguna), ("delete", "/api/pengguna/1", None),
        ]:
            kirim = getattr(anon, metode)
            res = kirim(url) if body is None else kirim(url, json=body)
            assert res.status_code == 401, (metode, url, res.status_code)
    with store.koneksi() as db:
        assert db.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 6
        assert db.execute("SELECT COUNT(*) FROM users WHERE username = 'uji_anon'").fetchone()[0] == 0
