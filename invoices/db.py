import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from django.conf import settings

SCHEMA_PATH = Path(settings.BASE_DIR) / "schema.sql"


def get_db_path() -> str:
    """Return the configured SQLite database path."""
    return str(settings.DATABASES["default"]["NAME"])


def init_db(db_path: str | None = None) -> None:
    """Create tables and indexes defined in schema.sql if they do not exist."""
    target = db_path or get_db_path()
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    conn = sqlite3.connect(target)
    try:
        conn.executescript(schema_sql)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection with foreign keys and dict-like rows enabled."""
    db_path = get_db_path()
    init_db(db_path)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
    finally:
        conn.close()
