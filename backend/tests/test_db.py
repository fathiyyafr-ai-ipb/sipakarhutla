"""Tes lapisan basis data."""

import re
import time

import pytest

from backend import db as dbmod
from backend import store


def test_postgres_tanpa_prepared_statement(db_path):
    """Pooler mode transaction (Supabase port 6543) tidak mendukung prepared statement
    di server; koneksi PostgreSQL harus mematikannya."""
    with store.koneksi() as db:
        if not db.pg:
            return
        assert db.conn.prepare_threshold is None
        # Query yang sama diulang (biasanya memicu prepare setelah 5 kali) tetap tanpa prepare.
        for _ in range(10):
            db.execute("SELECT COUNT(*) FROM users WHERE role = ?", ("ahli",)).fetchone()
        tersimpan = db.execute("SELECT COUNT(*) FROM pg_prepared_statements").fetchone()[0]
    assert tersimpan == 0


def test_url_postgres_dari_env(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    assert dbmod.url_postgres() is None
    monkeypatch.setenv("POSTGRES_URL", "postgresql://a@b/c")
    assert dbmod.url_postgres() == "postgresql://a@b/c"
    monkeypatch.setenv("DATABASE_URL", "postgresql://x@y/z")
    assert dbmod.url_postgres() == "postgresql://x@y/z"


def test_sekarang_dalam_utc():
    nilai = store.sekarang()
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", nilai)
    selisih = abs(time.mktime(time.strptime(nilai, "%Y-%m-%dT%H:%M:%SZ")) - time.mktime(time.gmtime()))
    assert selisih < 5


def test_indeks_dan_foreign_key(db_path):
    with store.koneksi() as db:
        if db.pg:
            ada = {r["indexname"] for r in db.execute("SELECT indexname FROM pg_indexes")}
        else:
            ada = {r["name"] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
            assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert {"idx_points_insiden", "idx_verifications_klasifikasi", "idx_points_lokasi"} <= ada
    # Titik tanpa kejadian yang ada ditolak oleh basis data.
    with pytest.raises(store.IntegrityError):
        with store.koneksi() as db:
            db.execute(
                "INSERT INTO points (insiden_id, kode, nama, lat, lon, scene, catatan, dibuat)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (999999, "X-01", "Uji", 0.0, 0.0, "K002", "", store.sekarang()),
            )


def test_koneksi_postgres_dipakai_ulang(db_path, monkeypatch):
    if db_path is not None:
        pytest.skip("khusus PostgreSQL")
    with store.koneksi() as db:
        pertama = db.conn
    with store.koneksi() as db:
        assert db.conn is pertama  # tanpa membuka koneksi baru
        db.execute("SELECT 1")

    # Koneksi yang ditinggal dalam transaksi gagal tidak disimpan.
    with pytest.raises(RuntimeError):
        with store.koneksi() as db:
            db.execute("SELECT 1")
            raise RuntimeError("galat di tengah request")
    with store.koneksi() as db:
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] >= 1

    # Koneksi rusak diganti koneksi baru.
    with store.koneksi() as db:
        rusak = db.conn
    rusak.close()
    with store.koneksi() as db:
        assert db.conn is not rusak and db.execute("SELECT 1").fetchone()[0] == 1

    # Menganggur terlalu lama -> ditutup, bukan dipakai.
    with store.koneksi() as db:
        lama = db.conn
    monkeypatch.setattr(dbmod, "IDLE_UMUR", -1)
    with store.koneksi() as db:
        assert db.conn is not lama
    assert lama.closed


def test_koneksi_menganggur_dibatasi(db_path, monkeypatch):
    if db_path is not None:
        pytest.skip("khusus PostgreSQL")
    monkeypatch.setattr(dbmod, "IDLE_MAKS", 1)
    a, b = store.koneksi(), store.koneksi()
    db_a, db_b = a.__enter__(), b.__enter__()
    assert db_a.conn is not db_b.conn
    a.__exit__(None, None, None)
    b.__exit__(None, None, None)
    assert sum(len(v) for v in dbmod._idle.values()) == 1
    assert db_b.conn.closed


def test_tabel_sessions_lama_dihapus(db_path):
    with store.koneksi() as db:
        db.execute("CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY)")
    store.init_db()
    with store.koneksi() as db:
        assert not db.ada_tabel("sessions")
