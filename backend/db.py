"""Lapisan basis data: PostgreSQL bila DATABASE_URL diisi, selain itu SQLite.

Kode lain menulis SQL bergaya SQLite (placeholder `?`) dan memakai objek `Db`
yang sama untuk kedua mesin. Perbedaan dialek ditangani di sini:
placeholder, id hasil INSERT, kunci tulis, skema, dan jenis galat.
"""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path


def url_postgres() -> str | None:
    """URL PostgreSQL dari env (DATABASE_URL, atau POSTGRES_URL dari integrasi Vercel)."""
    url = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
    return url or None


class Baris(dict):
    """Baris hasil query: bisa diakses dengan nama kolom maupun indeks (`row[0]`)."""

    def __getitem__(self, kunci):
        if isinstance(kunci, int):
            return list(self.values())[kunci]
        return super().__getitem__(kunci)


def _baris_sqlite(cursor, nilai):
    return Baris(zip([d[0] for d in cursor.description], nilai))


def _baris_pg(cursor):
    nama = [c.name for c in cursor.description] if cursor.description else []

    def buat(nilai):
        return Baris(zip(nama, nilai))

    return buat


# Galat UNIQUE/FK dari kedua driver, untuk ditangkap kode pemanggil.
IntegrityError: tuple[type[Exception], ...] = (sqlite3.IntegrityError,)
try:  # psycopg opsional: hanya perlu bila memakai PostgreSQL
    import psycopg

    IntegrityError = (sqlite3.IntegrityError, psycopg.IntegrityError)
except ImportError:  # pragma: no cover
    psycopg = None

# Kunci advisory PostgreSQL (angka bebas, asal konsisten).
KUNCI_KODE_TITIK = 7_201_001
KUNCI_INIT = 7_201_002


class Db:
    """Pembungkus koneksi yang sama untuk SQLite dan PostgreSQL."""

    def __init__(self, conn, dialek: str):
        self.conn = conn
        self.dialek = dialek

    @property
    def pg(self) -> bool:
        return self.dialek == "postgres"

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.pg else sql

    def execute(self, sql: str, params=()):
        params = tuple(params)
        if self.pg:
            return self.conn.execute(self._sql(sql), params or None)
        return self.conn.execute(sql, params)

    def executemany(self, sql: str, daftar):
        if self.pg:
            with self.conn.cursor() as cur:
                cur.executemany(self._sql(sql), [tuple(p) for p in daftar])
        else:
            self.conn.executemany(sql, daftar)

    def insert(self, sql: str, params=()) -> int:
        """INSERT satu baris dan kembalikan id-nya."""
        if self.pg:
            return self.execute(sql + " RETURNING id", params).fetchone()[0]
        return self.conn.execute(sql, tuple(params)).lastrowid

    def skema(self, skema_sqlite: str):
        if self.pg:
            sql = (
                skema_sqlite.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
                .replace(" REAL", " DOUBLE PRECISION")
                .replace(" BLOB", " BYTEA")
            )
            self.conn.execute(sql)
        else:
            self.conn.executescript(skema_sqlite)

    def ada_tabel(self, nama: str) -> bool:
        if self.pg:
            return self.execute("SELECT to_regclass(CAST(? AS text))", (nama,)).fetchone()[0] is not None
        return (
            self.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (nama,)).fetchone()
            is not None
        )

    @property
    def in_transaction(self) -> bool:
        if self.pg:
            return self.conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE
        return self.conn.in_transaction

    def mulai_tulis(self):
        """Mulai transaksi tulis yang langsung memegang kunci (SQLite: BEGIN IMMEDIATE)."""
        if not self.pg:
            self.conn.execute("BEGIN IMMEDIATE")
        # PostgreSQL: transaksi dimulai otomatis pada perintah pertama.

    def kunci(self, nomor: int):
        """Kunci eksklusif sampai transaksi selesai (hanya perlu di PostgreSQL;
        di SQLite kunci tulis sudah dipegang oleh BEGIN IMMEDIATE / INSERT)."""
        if self.pg:
            self.conn.execute("SELECT pg_advisory_xact_lock(%s)", (nomor,))

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        self.conn.close()


def buka(path_sqlite: Path) -> Db:
    url = url_postgres()
    if url:
        if psycopg is None:
            raise RuntimeError("DATABASE_URL diisi tetapi paket psycopg belum terpasang.")
        # prepare_threshold=None: jangan pakai prepared statement di server. Pooler mode
        # transaction (mis. Supabase port 6543, PgBouncer) bisa mengoper perintah berikutnya ke
        # koneksi server lain, sehingga prepared statement "tidak ditemukan". Aman juga untuk
        # session pooler dan koneksi langsung; selisih kinerjanya kecil untuk aplikasi ini.
        conn = psycopg.connect(url, row_factory=_baris_pg, connect_timeout=15, prepare_threshold=None)
        return Db(conn, "postgres")
    path_sqlite.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path_sqlite, timeout=30)
    conn.row_factory = _baris_sqlite
    conn.execute("PRAGMA journal_mode=WAL")
    return Db(conn, "sqlite")


def vacuum_sqlite(path_sqlite: Path):
    """Padatkan file SQLite (mis. setelah isi berkas dipindah keluar). Di luar transaksi."""
    conn = sqlite3.connect(path_sqlite, timeout=30)
    try:
        conn.execute("VACUUM")
    finally:
        conn.close()


@contextmanager
def sesi(path_sqlite: Path):
    """Buka koneksi; commit bila sukses, rollback bila galat, lalu tutup."""
    db = buka(path_sqlite)
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
