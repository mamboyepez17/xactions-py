"""Self-contained local editorial dashboard. No scripts, remote assets or cookies."""
import json
import re
from calendar import Calendar
from datetime import datetime, timezone
from html import escape

from .drafts import list_drafts
from .insights import account_history, calendar, health, operations
from .paths import PROFILE
from .report import render_follower_chart_svg

_STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f5f5ef;color:#1b3030;font:15px/1.5 system-ui,sans-serif}
main{max-width:1220px;margin:auto;padding:24px 4% 60px}header,nav,.stats{display:flex;justify-content:space-between;
align-items:center;gap:14px;flex-wrap:wrap}header{border-bottom:1px solid #c4cfc7;padding-bottom:18px}
strong{font-size:19px;letter-spacing:-.7px}a{color:#00675c;text-underline-offset:4px}
h1{font-size:clamp(30px,5vw,48px);letter-spacing:-.05em;margin:28px 0 16px}h2{margin:32px 0 12px}
.stats div,section,details{background:white;border:1px solid #d9dfd9;border-radius:14px;padding:16px}
.stats div{flex:1;min-width:130px}.stats b{display:block;font-size:30px}
.stats div:first-child{background:#10493f;color:white}small,time{color:#48645f;font-size:13px}
.grid{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:5px}
.grid>div{background:#f3f6f4;min-height:100px;border-radius:7px;padding:6px}
.grid>span{text-align:center;font-size:13px;color:#48645f}.grid .blank{background:none}
.grid a{display:block;background:#ccebe1;font-size:12px;padding:4px;margin:3px 0;border-radius:5px;
text-decoration:none;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.grid a[data-state=unknown],.grid a[data-state=failed]{background:#ffdec8}
.grid a[data-state=cancelled]{text-decoration:line-through;background:#e1e4e4}
.grid a[data-state=posted]{background:#dce9fa}
details{margin-top:8px;overflow-wrap:anywhere}summary{cursor:pointer}details:target{border-color:#00866e}
code,pre{background:#eef3f0;font-size:13px;white-space:pre-wrap;overflow-wrap:anywhere;padding:6px}
pre{padding:12px;border-radius:5px}svg{max-width:100%;height:auto}
p{white-space:pre-wrap;overflow-wrap:anywhere}.scroll{overflow:auto}table{width:100%;text-align:left;border-collapse:collapse}
td,th{padding:9px;border-bottom:1px solid #d9dfd9;white-space:nowrap}
@media(max-width:700px){.grid>div{min-height:48px;padding:2px}.grid a{font-size:0;padding:3px}
.grid a:before{content:attr(data-hour);font-size:10px}.grid{gap:2px}section{padding:6px}header{align-items:start}}
"""


def render_dashboard(month: str = "", username: str = "") -> str:
    now = datetime.now(timezone.utc)
    month = month or now.strftime("%Y-%m")
    posts = calendar(month)
    first = datetime.strptime(month, "%Y-%m")
    pending = list_drafts("pending")
    metrics = health()
    review = sum(metrics[k].get("unknown", 0) for k in ("drafts", "scheduled"))
    parts = [f"""<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>XActions · {month}</title><style>{_STYLE}</style><main>
    <header><strong>XActions / {escape(PROFILE or 'Local')}</strong>
    <nav><a href="#month">Calendar</a><a href="#drafts">Drafts</a><a href="#activity">Activity</a></nav>
    <time>Snapshot · {now:%d %b %Y · %H:%M} UTC</time></header>
    <h1>Editorial desk</h1><div class="stats">
    <div>Pending drafts<b>{len(pending)}</b></div>
    <div>Queued · {month}<b>{sum(p['status']=='pending' for p in posts)}</b></div>
    <div>Unknown · all dates<b>{review}</b></div>
    <div>Reserved writes · 24h<b>{sum(metrics['writes_24h'].values())}</b></div></div>"""]
    if review:
        parts.append("<p>Verify on X before resolving. Inspect with <code>xactions drafts list --all</code> "
                     "and <code>xactions schedule list --all</code>.</p>")
    if username:
        history = account_history(username)
        change = history["followers_change"]
        parts.append(f'<h2>@{escape(username.lstrip("@"))} · Followers</h2><section>')
        if change is None:
            parts.append("Track at least two snapshots to show growth.")
        else:
            parts.append(f"<b>{change:+,}</b> over {len(history['snapshots'])} snapshots")
            parts.append(render_follower_chart_svg(history["snapshots"]))
        parts.append("</section>")
    parts.append(f'<h2 id="month">{first:%B %Y} · UTC</h2><section><div class="grid">')
    parts.extend(f"<span>{day}</span>" for day in "Mon Tue Wed Thu Fri Sat Sun".split())
    for day in Calendar().itermonthdays(first.year, first.month):
        if not day:
            parts.append('<div class="blank"></div>')
            continue
        parts.append(f"<div>{day}")
        for post in posts:
            if int(post["run_at"][8:10]) == day:
                hour = post["run_at"][11:16]
                parts.append(f'<a href="#p{post["id"]}" data-state="{escape(post["status"])}" data-hour="{hour}">'
                             f'{hour} · {escape(post["text"])}</a>')
        parts.append("</div>")
    parts.append("</div></section>")
    if not posts:
        parts.append("<p>No posts scheduled for this month.</p>")
    for post in posts:
        parts.append(f'<details id="p{post["id"]}"><summary>#{post["id"]} · {post["run_at"][:16]} · '
                     f'{escape(post["status"])} · {escape(post["text"][:55])}</summary>'
                     f'<p>{escape(post["text"])}</p></details>')
    parts.append('<h2 id="drafts">Pending drafts</h2><small>Review the full payload. '
                 'Check the active profile and account before running a command in your terminal.</small>')
    if not pending:
        parts.append("<p>Inbox clear.</p>")
    for draft in pending:
        key = draft["id"]
        if not re.fullmatch("[a-f0-9]{12}", key):
            continue
        payload = escape(json.dumps(draft["params"], ensure_ascii=False, indent=2))
        prefix = f"XACTIONS_PROFILE={PROFILE} " if PROFILE else ""
        queue = ""
        if draft["action"] == "post_tweet":
            option = "" if draft["params"].get("suggested_at") else " --at +1h"
            queue = f"<p>Schedule after review</p><code>{prefix}xactions drafts schedule {key}{option}</code>"
        parts.append(f'<details><summary>{escape(draft["action"])} · {key}</summary><pre>{payload}</pre>{queue}'
                     f'<p>Publish or execute now</p><code>{prefix}xactions drafts approve {key}</code>'
                     f'<p>Discard</p><code>{prefix}xactions drafts discard {key}</code></details>')
    parts.append('<h2 id="activity">Recent activity</h2><section class="scroll"><table>'
                 '<tr><th>Time · UTC</th><th>Item</th><th>From</th><th>To</th></tr>')
    for row in operations(30):
        parts.append("<tr>" + "".join(f"<td>{escape(value)}</td>" for value in
                     (row["at"][:19], row["kind"] + " #" + row["id"], row["previous"], row["status"])) + "</tr>")
    return "".join(parts) + "</table></section></main></html>"
