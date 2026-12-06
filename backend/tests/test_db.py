"""Tes lapisan basis data."""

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
