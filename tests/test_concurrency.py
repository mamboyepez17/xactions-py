import asyncio
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock, Mock

import pytest

from xactions import actions, caps, drafts
from xactions.client import AuthError


async def test_last_slot(monkeypatch, tmp_path):
    monkeypatch.setattr(caps, "DEFAULT_CAPS_PATH", tmp_path / "caps.json")
    caps.save_caps({"events": [], "limits": {"like": 1}})

    async def like(*args, **kwargs):
        await asyncio.sleep(0)
        return {"data": {"favorite_tweet": "Done"}}

    client = Mock(spec=["graphql", "is_authenticated"], graphql=AsyncMock(side_effect=like))
    results = await asyncio.gather(*(actions.like_tweet(client, str(i)) for i in range(6)), return_exceptions=True)
    assert client.graphql.await_count == 1
    assert sum(isinstance(r, caps.WriteCapExceeded) for r in results) == 5


def test_independent_writers(tmp_path):
    path = tmp_path / "caps.json"
    caps.save_caps({"events": [], "limits": {"like": 1}}, path)

    def charge(_):
        try:
            return caps.try_charge("like", "a", path)["allowed"]
        except caps.WriteCapExceeded:
            return False

    with ThreadPoolExecutor(6) as pool:
        assert sum(pool.map(charge, range(12))) == 1
        draft = drafts.create_draft("like", {}, path=tmp_path)
        assert sum(bool(x) for x in pool.map(lambda _: drafts.claim(draft["id"], tmp_path), range(10))) == 1
    assert not drafts.discard(draft["id"], tmp_path)


@pytest.mark.parametrize("error,used", [(AuthError("rejected"), 0), (TimeoutError(), 1)])
async def test_refunds(monkeypatch, tmp_path, error, used):
    monkeypatch.setattr(caps, "DEFAULT_CAPS_PATH", tmp_path / "caps.json")
    client = Mock(spec=["graphql", "is_authenticated"], graphql=AsyncMock(side_effect=error))
    with pytest.raises(type(error)):
        await actions.like_tweet(client, "1")
    assert len(caps.load_caps()["events"]) == used


async def test_draft_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(drafts, "DEFAULT_DRAFTS_DIR", tmp_path)
    for result, status in (({"success": False}, "failed"), (TimeoutError(), "unknown"), ({"success": True}, "executed")):
        key = drafts.create_draft("like", {})["id"]
        monkeypatch.setattr(drafts, "execute_draft", AsyncMock(side_effect=[result]))
        await asyncio.gather(drafts.approve_and_run(None, key), return_exceptions=True)
        assert drafts.load_draft(key)["status"] == status
        with pytest.raises(ValueError):
            await drafts.approve_and_run(None, key)


def test_claim_approved_once(tmp_path):
    key = drafts.create_draft("like", {}, path=tmp_path)["id"]
    drafts.approve(key, tmp_path)
    assert drafts.get_approved_to_run(key, tmp_path)["status"] == "executing"
    assert drafts.get_approved_to_run(key, tmp_path) is None


@pytest.mark.parametrize("data", [{"events": None}, {"events": ["x"]}, {"limits": {"like": -1}}])
def test_invalid_nested_caps(data, tmp_path):
    path = tmp_path / "caps.json"
    caps.save_caps(data, path)
    with pytest.raises(caps.CapsFileError):
        caps.try_charge("like", "test", path)
