"""Serialize local state changes across processes, including Windows."""
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path


@contextmanager
def state_lock(directory: Path) -> Iterator[sqlite3.Connection]:
    # Keep the existing JSON files readable by older CLI installations.
    # No network calls while holding the writer lock.
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / ".state.sqlite", timeout=10)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        yield db
