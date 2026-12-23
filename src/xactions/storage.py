"""Back up selected application records without including login files."""
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from .caps import DEFAULT_CAPS_PATH
from .paths import DB_PATH, HOME


def backup_state(destination: Path) -> None:
    with TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "xactions.db"
        if DB_PATH.is_file():
            with closing(sqlite3.connect(DB_PATH)) as source, closing(sqlite3.connect(snapshot)) as target:
                source.backup(target)
        fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, "wb") as stream, ZipFile(stream, "w", ZIP_DEFLATED) as archive:
                for path in (snapshot, DEFAULT_CAPS_PATH):
                    if path.is_file() and not path.is_symlink():
                        archive.write(path, path.name)
                for directory in ("drafts", "state"):
                    folder = HOME / directory
                    if folder.is_symlink():
                        continue
                    for path in folder.glob("*.json"):
                        if path.is_file() and not path.is_symlink():
                            archive.write(path, f"{directory}/{path.name}")
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
