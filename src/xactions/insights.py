"""Local snapshots and operational history. No network requests."""
from datetime import datetime, timezone
from typing import Any

from .db import TrackerDB
from .drafts import list_drafts
from .schedule import ScheduleStore


def account_history(username: str, limit: int = 30) -> dict[str, Any]:
    rows = TrackerDB().get_profile_history(username.lstrip("@"), max(1, min(limit, 500)))
    delta = None
    if len(rows) >= 2 and rows[0]["followers"] is not None and rows[-1]["followers"] is not None:
        delta = rows[0]["followers"] - rows[-1]["followers"]
    return {"username": username, "snapshots": rows, "followers_change": delta}


def operations(limit: int = 100) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 500))
    rows = [{"at": r["at"], "kind": "schedule", "id": str(r["post_id"]),
             "previous": r["previous"], "status": r["status"]} for r in ScheduleStore().history(limit)]
    for draft in list_drafts(None):
        for event in reversed(draft.get("history", [])):
            rows.append({"at": datetime.fromtimestamp(event["at"], timezone.utc).isoformat(timespec="seconds"),
                         "kind": "draft", "id": draft["id"], "previous": event["from"], "status": event["to"]})
    return sorted(rows, key=lambda r: r["at"], reverse=True)[:limit]


def calendar(month: str = "") -> list[dict[str, Any]]:
    if month:
        parsed = datetime.strptime(month, "%Y-%m")
        if month != parsed.strftime("%Y-%m"):
            raise ValueError("Use YYYY-MM")
    return [{k: row[k] for k in ("id", "run_at", "status", "text", "tweet_id", "reply_to_id")}
            for row in ScheduleStore().list_posts(None) if row["run_at"].startswith(month)]


def health() -> dict[str, Any]:
    from collections import Counter

    from .caps import status_report
    from .drafts import approval_required

    return {"approval_required": approval_required(), "writes_24h": status_report()["by_operation"],
            "drafts": Counter(d["status"] for d in list_drafts(None)),
            "scheduled": Counter(r["status"] for r in calendar())}
