"""Database connections (psycopg 3 pool)."""
from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .settings import DATABASE_URL

_pool: ConnectionPool | None = None


def init_pool(url: str = DATABASE_URL, min_size: int = 1, max_size: int = 8) -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(url, min_size=min_size, max_size=max_size, open=True,
                               kwargs={"row_factory": dict_row, "autocommit": True}, timeout=5)
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def connection():
    pool = init_pool()
    with pool.connection() as conn:
        yield conn


def db_available() -> bool:
    try:
        with connection() as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False
