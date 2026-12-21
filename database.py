import os
import sqlite3
from contextlib import contextmanager

SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")


def connect(path):
    """Open the database, creating the tables from schema.sql the first time."""
    # Autocommit; writes that must happen together use transaction().
    # The timeout makes a busy database wait instead of failing when several server workers write at once.
    db = sqlite3.connect(path, isolation_level=None, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    # Write-ahead logging lets phones keep reading manifests while an upload is being written.
    db.execute("PRAGMA journal_mode = WAL")
    if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'users'").fetchone() is None:
        with open(SCHEMA_PATH) as schema:
            db.executescript("BEGIN;\n" + schema.read() + "\nCOMMIT;")
    return db


@contextmanager
def transaction(db):
    db.execute("BEGIN")
    try:
        yield
    except BaseException:
        db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")
