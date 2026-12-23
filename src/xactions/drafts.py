"""
XActions-PY — Write drafts + human approval gate.

When enabled (env XACTIONS_REQUIRE_APPROVAL=1 or explicit flag), write
actions are saved as drafts instead of hitting X. A human lists and
approves them; only then the action runs.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from .paths import HOME
from .state import state_lock

_log = logging.getLogger(__name__)

DEFAULT_DRAFTS_DIR = HOME / "drafts"

APPROVAL_ENV = "XACTIONS_REQUIRE_APPROVAL"


def approval_required() -> bool:
    return os.getenv(APPROVAL_ENV, "").strip().lower() in {"1", "true", "yes"}


_last_created_at = 0.0


def _creation_time() -> float:
    """
    Strictly increasing timestamp within a process, so drafts created back to
    back keep their order even where time.time() is coarse (~15ms on Windows).
    """
    global _last_created_at
    now = max(time.time(), _last_created_at + 1e-6)
    _last_created_at = now
    return now


def _drafts_dir(path: Path | str | None = None) -> Path:
    return Path(path) if path else DEFAULT_DRAFTS_DIR


def create_draft(
    action: str,
    params: dict[str, Any],
    account: str = "default",
    path: Path | str | None = None,
) -> dict[str, Any]:
    """Persist a pending write. Returns the draft dict."""
    d = _drafts_dir(path)
    d.mkdir(parents=True, exist_ok=True)
    draft_id = uuid.uuid4().hex[:12]
    created_at = _creation_time()
    draft = {
        "id": draft_id,
        "action": action,
        "params": params,
        "account": account,
        "status": "pending",
        "created_at": created_at,
        "updated_at": created_at,
    }
    save_draft(draft, path)
    _log.info("Draft saved: %s %s", action, draft_id)
    return draft


def load_draft(draft_id: str, path: Path | str | None = None) -> dict[str, Any] | None:
    if not re.fullmatch(r"[a-f0-9]{12}", draft_id):
        return None
    p = _drafts_dir(path) / f"{draft_id}.json"
    if not p.exists():
        return None
    try:
        item = json.loads(p.read_text(encoding="utf-8"))
        return item if isinstance(item, dict) and item.get("id") == draft_id else None
    except (OSError, json.JSONDecodeError):
        return None


def save_draft(draft: dict[str, Any], path: Path | str | None = None) -> None:
    draft["updated_at"] = time.time()
    d = _drafts_dir(path)
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(draft, f, ensure_ascii=False, indent=2)
        os.replace(tmp, d / f"{draft['id']}.json")
    finally:
        Path(tmp).unlink(missing_ok=True)


def list_drafts(
    status: str | None = "pending",
    path: Path | str | None = None,
) -> list[dict[str, Any]]:
    d = _drafts_dir(path)
    if not d.exists():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(d.glob("*.json")):
        try:
            draft = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(draft, dict) or draft.get("id") != p.stem:
            continue
        if status is None or draft.get("status") == status:
            out.append(draft)
    out.sort(key=lambda x: x.get("created_at") or 0)
    return out


def _transition(draft_id: str, expected: tuple[str, ...], status: str,
                path: Path | str | None = None, **fields: Any) -> dict[str, Any] | None:
    with state_lock(_drafts_dir(path)):
        draft = load_draft(draft_id, path)
        if not draft or draft.get("status") not in expected:
            return None
        draft.setdefault("history", []).append({"at": time.time(), "from": draft["status"], "to": status})
        draft.update(status=status, **fields)
        save_draft(draft, path)
        return draft


def claim(draft_id: str, path: Path | str | None = None) -> dict[str, Any] | None:
    """Human approval and exclusive claim in a single transition."""
    return _transition(draft_id, ("pending",), "executing", path, approved_at=time.time())


def approve(draft_id: str, path: Path | str | None = None) -> dict[str, Any] | None:
    return _transition(draft_id, ("pending",), "approved", path)


def discard(draft_id: str, path: Path | str | None = None) -> dict[str, Any] | None:
    return _transition(draft_id, ("pending",), "discarded", path)


def get_approved_to_run(draft_id: str, path: Path | str | None = None) -> dict[str, Any] | None:
    """Exclusively claim an already approved draft for execution."""
    return _transition(draft_id, ("approved",), "executing", path)


def mark_executed(draft_id: str, result: dict[str, Any] | None = None, path: Path | str | None = None) -> None:
    status = "failed" if result is not None and not result.get("success") else "executed"
    _transition(draft_id, ("approved", "executing"), status, path, result=result)


async def approve_and_run(client: Any, draft_id: str) -> dict[str, Any]:
    from .caps import CapsFileError, WriteCapExceeded
    from .client import AuthError, ForbiddenError, NotFoundError, RateLimitError, RejectedError

    draft = claim(draft_id)
    if not draft:
        raise ValueError("Draft missing or no longer pending")
    try:
        result = await execute_draft(client, draft)
    except BaseException as exc:
        rejected = isinstance(exc, (AuthError, ForbiddenError, NotFoundError, RateLimitError,
                                    RejectedError, WriteCapExceeded, CapsFileError))
        _transition(draft_id, ("executing",), "failed" if rejected else "unknown", error=type(exc).__name__)
        raise
    mark_executed(draft_id, result)
    return result


async def maybe_draft_or_run(
    action_name: str,
    params: dict[str, Any],
    runner,
    account: str = "default",
    drafts_path: Path | str | None = None,
) -> dict[str, Any]:
    """
    If approval is required, save a draft and return {drafted: True, draft}.
    Else await runner(**params) and return its result with drafted=False.
    """
    if approval_required():
        draft = create_draft(action_name, params, account=account, path=drafts_path)
        return {"drafted": True, "draft": draft, "success": True}
    result = await runner(**params)
    if isinstance(result, dict):
        return {**result, "drafted": False}
    return {"success": True, "drafted": False, "result": result}


# Draft actions that execute_draft() knows how to run.
DRAFT_ACTIONS = frozenset(
    {
        "post_tweet",
        "post_thread",
        "like",
        "unlike",
        "retweet",
        "delete",
        "follow",
        "unfollow",
        "bookmark",
        "unbookmark",
        "list_create",
        "list_add",
        "list_remove",
    }
)


async def execute_draft(client, draft: dict[str, Any]) -> dict[str, Any]:
    """
    Run the write stored in `draft` against X and return the action result.
    Raises ValueError for an unknown action. Does not change the draft status.
    """
    from .actions import (
        create_bookmark,
        create_list,
        delete_bookmark,
        delete_tweet,
        follow_user,
        like_tweet,
        list_add_member,
        list_remove_member,
        post_thread,
        post_tweet,
        retweet,
        unfollow_user,
        unlike_tweet,
    )
    from .scrapers import get_user_id

    action = draft.get("action")
    params = dict(draft.get("params") or {})

    if action == "post_tweet":
        return await post_tweet(client, params["text"], reply_to_id=params.get("reply_to_id"))
    if action == "post_thread":
        return await post_thread(client, params["tweets"], delay_seconds=params.get("delay_seconds", 1.5))
    if action == "list_create":
        return await create_list(
            client, params["name"], params.get("description", ""), bool(params.get("private"))
        )
    if action in {"list_add", "list_remove"}:
        user_id = params.get("user_id") or await get_user_id(client, params["username"])
        member_op = list_add_member if action == "list_add" else list_remove_member
        return await member_op(client, params["list_id"], user_id)
    if action in {"follow", "unfollow"}:
        user_id = params.get("user_id") or await get_user_id(client, params["username"])
        runner = follow_user if action == "follow" else unfollow_user
        return await runner(client, user_id)

    by_tweet_id = {
        "like": like_tweet,
        "unlike": unlike_tweet,
        "retweet": retweet,
        "delete": delete_tweet,
        "bookmark": create_bookmark,
        "unbookmark": delete_bookmark,
    }
    if action in by_tweet_id:
        return await by_tweet_id[action](client, params["tweet_id"])
    raise ValueError(f"Unknown draft action: {action}")


def recover_drafts(minutes: int = 60) -> list[str]:
    cutoff = time.time() - max(1, minutes) * 60
    changed = []
    for item in list_drafts(None):
        if item["status"] in ("executing", "approved") and item["updated_at"] <= cutoff:
            if _transition(item["id"], (item["status"],), "unknown"):
                changed.append(item["id"])
    return changed


def resolve_draft(draft_id: str, executed: bool) -> bool:
    return bool(_transition(draft_id, ("unknown",), "executed" if executed else "failed", reviewed=True))


def propose_post(text: str, when: str = "") -> dict[str, Any]:
    """Store a proposal, irrespective of the general approval setting."""
    from datetime import datetime, timezone

    from .schedule import parse_when

    text = text.strip()
    if not text or len(text) > 25000:
        raise ValueError("Enter 1–25000 characters")
    params = {"text": text}
    if when:
        suggestion = parse_when(when)
        if suggestion <= datetime.now(timezone.utc):
            raise ValueError("Choose a future date")
        params["suggested_at"] = suggestion.isoformat(timespec="seconds")
    return create_draft("post_tweet", params)


def queue_draft(draft_id: str, when: str = "") -> dict[str, Any]:
    """Human approval for scheduling. Claim before touching the queue."""
    from datetime import datetime, timezone

    from .schedule import ScheduleStore, parse_when

    draft = load_draft(draft_id)
    if not draft or draft["action"] != "post_tweet" or draft["status"] != "pending":
        raise ValueError("Expected a pending post_tweet draft")
    params = draft["params"]
    run_at = parse_when(when or params.get("suggested_at", ""))
    if run_at <= datetime.now(timezone.utc):
        raise ValueError("Choose a future date with --at")
    store = ScheduleStore()
    claimed = claim(draft_id)
    if not claimed:
        raise ValueError("Draft is no longer pending")
    if claimed["params"] != params or claimed["action"] != draft["action"]:
        _transition(draft_id, ("executing",), "failed", error="Proposal changed")
        raise ValueError("Draft changed during review")
    try:
        post = store.add(params["text"], run_at, reply_to_id=params.get("reply_to_id"))
    except BaseException:
        _transition(draft_id, ("executing",), "unknown")
        raise
    _transition(draft_id, ("executing",), "scheduled", post_id=post["id"])
    return post
