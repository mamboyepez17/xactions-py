import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from click.testing import CliRunner

from xactions import db, drafts, insights, notify, schedule
from xactions.cli import cli
from xactions.mcp_groups import tool_group


@pytest.fixture
def workspace(monkeypatch, tmp_path):
    for module in (db, schedule):
        monkeypatch.setattr(module, "DEFAULT_DB_PATH", tmp_path / "local.db")
    monkeypatch.setattr(drafts, "DEFAULT_DRAFTS_DIR", tmp_path / "drafts")
    tracker = db.TrackerDB()
    for followers in (100, 90):
        tracker.save_profile_snapshot("Example", {"followers": followers})
    item = schedule.ScheduleStore().add("hello", datetime(2026, 1, 2, tzinfo=timezone.utc))
    schedule.ScheduleStore().cancel(item["id"])
    drafts.discard(drafts.create_draft("like", {"tweet_id": "2"})["id"])


async def test_local_mcp(workspace):
    pytest.importorskip("mcp")
    from xactions import mcp_server as m

    assert tool_group("x_get_editorial_calendar") == "drafts"
    assert tool_group("x_get_best_posting_times") == "analytics"
    assert len(json.loads(await m.x_get_operation_history())) == 2
    assert json.loads(await m.x_get_account_analytics("@example"))["followers_change"] == -10
    assert json.loads(await m.x_get_account_health())["drafts"] == {"discarded": 1}
    assert json.loads(await m.x_get_editorial_calendar("2026-01"))[0]["status"] == "cancelled"
    assert not insights.calendar("2026-02")
    assert "Invalid" in await m.x_get_editorial_calendar("bad")


async def test_live_reports_mocked(monkeypatch):
    pytest.importorskip("mcp")
    from xactions import mcp_server as m

    monkeypatch.setattr(m, "get_client", lambda: None)
    monkeypatch.setattr(m, "scrape_profile", AsyncMock(return_value={"username": "example"}))
    tweets = [{"created_at": "Mon Jun 21 12:00:00 +0200 2026", "likes": 5, "text": "sample"}]
    monkeypatch.setattr(m, "scrape_tweets", AsyncMock(return_value=tweets))
    assert json.loads(await m.x_get_best_posting_times("example"))[0]["hour_utc"] == 10
    assert "@example" in await m.x_generate_content_report("example")


def test_workbook(workspace, tmp_path):
    excel = pytest.importorskip("openpyxl")
    path = tmp_path / "new.xlsx"
    result = CliRunner().invoke(cli, ["workbook", "example", str(path)])
    assert result.exit_code == 0, result.output
    book = excel.load_workbook(path)
    assert book["Profile"]["D2"].value == 90
    assert book["Operations"].max_row == 3


def test_telegram(monkeypatch):
    monkeypatch.setenv("XACTIONS_TELEGRAM_TOKEN", "123:mock")
    monkeypatch.setenv("XACTIONS_TELEGRAM_CHAT", "123")
    opener = MagicMock()
    monkeypatch.setattr("urllib.request.build_opener", lambda _: opener)
    opener.open.return_value.__enter__.return_value.read.return_value = b'{"ok":true}'
    assert notify.telegram_alert("check")
    opener.open.side_effect = OSError()
    assert not notify.telegram_alert("check")


def test_dashboard(workspace, tmp_path):
    payload = "<script>alert(1)</script>"
    key = drafts.create_draft("post_tweet", {"text": payload})["id"]
    path = tmp_path / "calendar.html"
    command = ["dashboard", "--month", "2026-01", "--username", "example", "-o", str(path)]
    result = CliRunner().invoke(cli, command)
    assert result.exit_code == 0, result.output
    html = path.read_text(encoding="utf-8")
    assert payload not in html and "&lt;script&gt;" in html
    assert f"drafts approve {key}" in html and "-10" in html
    assert "cancelled" in html and "2026-01-02" in html
    assert CliRunner().invoke(cli, command).exit_code != 0
    assert drafts.load_draft(key)["status"] == "pending"


async def test_proposal_needs_human(workspace, monkeypatch):
    pytest.importorskip("mcp")
    from xactions import mcp_server as m
    monkeypatch.delenv("XACTIONS_REQUIRE_APPROVAL", raising=False)
    assert tool_group("x_propose_post") == "planning"
    proposal = json.loads(await m.x_propose_post("future post", "2099-05-02T10:00:00-05:00"))
    assert not schedule.ScheduleStore().list_posts()
    args = ["drafts", "schedule", proposal["id"]]
    assert CliRunner().invoke(cli, args, input="n\n").exit_code != 0
    assert not schedule.ScheduleStore().list_posts()
    result = CliRunner().invoke(cli, args, input="y\n")
    assert result.exit_code == 0, result.output
    assert CliRunner().invoke(cli, args + ["--yes"]).exit_code != 0
    assert drafts.load_draft(proposal["id"])["status"] == "scheduled"
    assert [p["run_at"] for p in schedule.ScheduleStore().list_posts()] == ["2099-05-02T15:00:00+00:00"]
