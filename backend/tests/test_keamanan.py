"""Tes pengaturan keamanan: SESSION_SECRET, cookie Secure, CORS, mode demo, dan galat 500."""

import pytest
from fastapi.testclient import TestClient

from backend import konfigurasi, main, store

from .test_titik import _login

RAHASIA_UJI = "r" * 40


@pytest.fixture
def produksi(monkeypatch):
    monkeypatch.setenv("SIPAKARHUTLA_PRODUKSI", "1")
    monkeypatch.setenv("SESSION_SECRET", RAHASIA_UJI)
    for k in ("SIPAKARHUTLA_DEMO", "AHLI_AWAL_USERNAME", "AHLI_AWAL_PASSWORD"):
        monkeypatch.delenv(k, raising=False)


def test_vercel_dianggap_produksi(monkeypatch):
    monkeypatch.delenv("SIPAKARHUTLA_PRODUKSI", raising=False)
    monkeypatch.setenv("VERCEL", "1")
    assert konfigurasi.produksi()
    monkeypatch.setenv("SIPAKARHUTLA_PRODUKSI", "0")
    assert not konfigurasi.produksi()


def test_produksi_wajib_session_secret(produksi, monkeypatch):
    monkeypatch.delenv("SESSION_SECRET")
    with pytest.raises(konfigurasi.KonfigurasiSalah):
        konfigurasi.rahasia_sesi()
    monkeypatch.setenv("SESSION_SECRET", "pendek")
    with pytest.raises(konfigurasi.KonfigurasiSalah):
        konfigurasi.rahasia_sesi()
    monkeypatch.setenv("SESSION_SECRET", RAHASIA_UJI)
    assert konfigurasi.rahasia_sesi() == RAHASIA_UJI.encode()


def test_token_lama_tidak_berlaku_setelah_secret_diganti(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", RAHASIA_UJI)
    token = store.buat_token({"id": 1, "username": "ahli", "nama": "Ahli", "role": "ahli"})
    assert store.verifikasi_token(token)["role"] == "ahli"
    monkeypatch.setenv("SESSION_SECRET", "s" * 40)
    assert store.verifikasi_token(token) is None


def test_cookie_secure_hanya_di_produksi(db_path, monkeypatch):
    with TestClient(main.app) as c:
        res = c.post("/api/auth/login", json={"username": "petugas", "password": "petugas123"})
        assert "secure" not in res.headers["set-cookie"].lower()
    monkeypatch.setenv("SIPAKARHUTLA_PRODUKSI", "1")
    monkeypatch.setenv("SESSION_SECRET", RAHASIA_UJI)
    with TestClient(main.app, base_url="https://testserver") as c:
        res = c.post("/api/auth/login", json={"username": "petugas", "password": "petugas123"})
        cookie = res.headers["set-cookie"].lower()
        assert "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie


def test_cors_mati_secara_bawaan(db_path):
    with TestClient(main.app) as c:
        res = c.get("/api/konfigurasi", headers={"Origin": "https://situs-lain.example"})
        assert "access-control-allow-origin" not in res.headers
        pra = c.options(
            "/api/auth/login",
            headers={"Origin": "https://situs-lain.example", "Access-Control-Request-Method": "POST"},
        )
        assert "access-control-allow-origin" not in pra.headers


def test_origin_cors_dari_env(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", " https://a.example/ , https://b.example ,")
    assert konfigurasi.origin_cors() == ["https://a.example", "https://b.example"]


def test_konfigurasi_publik_dan_mode_demo(db_path, monkeypatch):
    with TestClient(main.app) as c:
        assert c.get("/api/konfigurasi").json() == {"demo": True, "ambang": 0.6}
    monkeypatch.setenv("SIPAKARHUTLA_PRODUKSI", "1")
    monkeypatch.setenv("SESSION_SECRET", RAHASIA_UJI)
    with TestClient(main.app) as c:
        assert c.get("/api/konfigurasi").json()["demo"] is False
    monkeypatch.setenv("SIPAKARHUTLA_DEMO", "1")
    assert konfigurasi.mode_demo()


def test_produksi_tanpa_akun_demo(produksi, monkeypatch):
    # Basis data kosong tanpa mode demo: wajib ada akun ahli awal dari env.
    with pytest.raises(konfigurasi.KonfigurasiSalah):
        store._akun_awal()
    monkeypatch.setenv("AHLI_AWAL_USERNAME", "Kepala.Ahli")
    monkeypatch.setenv("AHLI_AWAL_PASSWORD", "pendek")
    with pytest.raises(konfigurasi.KonfigurasiSalah):
        store._akun_awal()
    monkeypatch.setenv("AHLI_AWAL_PASSWORD", "sandi-yang-panjang")
    akun = store._akun_awal()
    assert [(u, r) for u, _, r, _ in akun] == [("kepala.ahli", "ahli")]
    assert store.cocok_password("sandi-yang-panjang", akun[0][3])


def test_galat_500_tidak_membocorkan_detail(db_path, monkeypatch):
    with TestClient(main.app, raise_server_exceptions=False) as c:
        _login(c, "petugas", "petugas123")

        def rusak():
            raise RuntimeError("SELECT rahasia FROM tabel_internal /srv/path")

        monkeypatch.setattr(store, "koneksi", rusak)
        res = c.get("/api/dashboard")
        assert res.status_code == 500
        assert "rahasia" not in res.text and "/srv/path" not in res.text
        assert res.json()["detail"].startswith("Terjadi kesalahan di server")
