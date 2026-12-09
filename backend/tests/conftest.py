"""Fixture basis data: setiap tes dijalankan pada SQLite dan, bila paket `pgserver`
terpasang (requirements-dev.txt), juga pada PostgreSQL sungguhan."""

import itertools
import os
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import db as dbmod  # noqa: E402
from backend import penyimpanan, scenes, store  # noqa: E402

try:
    import pgserver
    import psycopg
except ImportError:  # pragma: no cover
    pgserver = None

ENV_PG = ("DATABASE_URL", "POSTGRES_URL")


@pytest.fixture(autouse=True)
def penyimpanan_sementara(tmp_path, monkeypatch):
    """Setiap tes memakai folder penyimpanan berkas sendiri (tidak menyentuh data asli,
    tidak meninggalkan file), dan tidak pernah menghubungi Supabase sungguhan."""
    for k in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_SECRET_KEY"):
        monkeypatch.delenv(k, raising=False)
    p = penyimpanan.PenyimpananLokal(tmp_path / "berkas")
    penyimpanan.atur_ulang(p)
    yield p
    penyimpanan.atur_ulang(None)
    for kode in list(scenes._tambahan):
        scenes.lupakan(kode)


def _tanpa_env_pg():
    simpan = {k: os.environ.pop(k) for k in ENV_PG if k in os.environ}
    return simpan


@pytest.fixture(scope="session")
def db_seed_template(tmp_path_factory):
    """SQLite seed dibuat sekali (inferensi model butuh beberapa detik), lalu disalin per tes."""
    simpan = _tanpa_env_pg()
    path = tmp_path_factory.mktemp("template") / "seed.db"
    asli = store.DB_PATH
    store.DB_PATH = path
    try:
        store.init_db()
    finally:
        store.DB_PATH = asli
        os.environ.update(simpan)
    # Pindahkan isi WAL ke file utama supaya cukup file .db yang disalin.
    db = sqlite3.connect(path)
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    return path


@pytest.fixture(scope="session")
def pg_server(tmp_path_factory):
    if pgserver is None:
        pytest.skip("pgserver tidak terpasang; tes PostgreSQL dilewati")
    srv = pgserver.get_server(str(tmp_path_factory.mktemp("pgdata")), cleanup_mode="stop")
    with psycopg.connect(srv.get_uri(), autocommit=True) as c:
        c.execute("DROP DATABASE IF EXISTS seed_template")
        c.execute("CREATE DATABASE seed_template")
    simpan = _tanpa_env_pg()
    os.environ["DATABASE_URL"] = srv.get_uri("seed_template")
    try:
        store.init_db()
    finally:
        # Koneksi menganggur ke template harus ditutup: CREATE DATABASE ... TEMPLATE menolak
        # template yang masih dipakai sesi lain.
        dbmod.tutup_semua()
        del os.environ["DATABASE_URL"]
        os.environ.update(simpan)
    return srv


_nomor = itertools.count()


@pytest.fixture(params=["sqlite", "postgres"])
def db_path(request, tmp_path, monkeypatch, db_seed_template):
    """Basis data segar berisi data seed. Hasil: path SQLite, atau None untuk PostgreSQL."""
    for k in ENV_PG:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(store, "_initialized", False)
    if request.param == "sqlite":
        path = tmp_path / "sipakarhutla.db"
        shutil.copy(db_seed_template, path)
        monkeypatch.setattr(store, "DB_PATH", path)
        yield path
        return
    srv = request.getfixturevalue("pg_server")
    nama = f"uji_{os.getpid()}_{next(_nomor)}"
    with psycopg.connect(srv.get_uri(), autocommit=True) as c:
        c.execute(f"CREATE DATABASE {nama} TEMPLATE seed_template")
    monkeypatch.setenv("DATABASE_URL", srv.get_uri(nama))
    # SQLite tidak boleh tersentuh saat memakai PostgreSQL.
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "tidak_dipakai" / "x.db")
    yield None
    dbmod.tutup_semua()
    with psycopg.connect(srv.get_uri(), autocommit=True) as c:
        c.execute(f"DROP DATABASE IF EXISTS {nama} WITH (FORCE)")
    assert not (tmp_path / "tidak_dipakai").exists(), "SQLite terpakai padahal DATABASE_URL diisi"
