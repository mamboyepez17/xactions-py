import sqlite3
import time
from datetime import datetime, timezone
from zipfile import ZipFile

import pytest
from click.testing import CliRunner

from xactions import drafts, storage
from xactions.cli import cli
from xactions.schedule import ScheduleStore


def test_recover_schedule(tmp_path):
    db = tmp_path / "q.db"
    store = ScheduleStore(db)
    key = store.add("test", datetime.now(timezone.utc))["id"]
    assert store._transition(key, "pending", "posting")
    assert not store.recover()
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE scheduled_posts SET updated_at='2020-01-01'")
    runner = CliRunner()
    assert runner.invoke(cli, ["schedule", "recover", "--db", str(db)]).exit_code == 0
    assert not store.due() and store.get(key)["status"] == "unknown"
    assert store.resolve(key, "123")
    assert not store.resolve(key, None)
    assert [r["status"] for r in store.history()] == ["posted", "unknown", "posting"]


def test_recover_draft(tmp_path, monkeypatch):
    monkeypatch.setattr(drafts, "DEFAULT_DRAFTS_DIR", tmp_path)
    key = drafts.create_draft("like", {})["id"]
    drafts.claim(key)
    assert not drafts.recover_drafts()
    later = time.time() + 4000
    monkeypatch.setattr(time, "time", lambda: later)
    assert drafts.recover_drafts() == [key]
    assert drafts.resolve_draft(key, False)
    assert not drafts.claim(key)
    assert drafts.load_draft(key)["status"] == "failed"


def test_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "HOME", tmp_path)
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "x.db")
    monkeypatch.setattr(storage, "DEFAULT_CAPS_PATH", tmp_path / "write_caps.json")
    (tmp_path / ".env").write_text("private")
    ScheduleStore(storage.DB_PATH).add("hello", datetime.now(timezone.utc))
    dest = tmp_path / "backup.zip"
    storage.backup_state(dest)
    with ZipFile(dest) as z:
        assert z.namelist() == ["xactions.db"]
        assert ScheduleStore(z.extract("xactions.db", tmp_path)).list_posts()[0]["text"] == "hello"
    with pytest.raises(FileExistsError):
        storage.backup_state(dest)
