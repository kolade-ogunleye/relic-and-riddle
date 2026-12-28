"""
src/fb_post_report.py
=====================
How the Facebook text posts and photo cards do (operator, 2026-12-27), and whether posting one every day costs the
Reels reach.

`collect` takes each published post's numbers 1, 3, 7 and 28 days after it (audience.SNAPSHOTS) from where the project
already reads Facebook's figures without a video id: Upload-Post's post analytics, by the request id the post went out
with. They are kept in feed_post_metrics, apart from the episodes' audience_metrics, so no Reel figure anywhere counts
them. Numbers Facebook does not give (reach, follows) stay unknown.

`report` compares the formats once REPORT_AFTER_DAYS have passed since the first post: per format the median of
reactions, comments and shares for 100 people reached (for 100 views where only views are known, and it says so). Then
the Facebook Reels of the REPORT_AFTER_DAYS before the first post against those since. Medians, so one lucky post
decides nothing, and with too few posts it says that no conclusion can be drawn.
"""
from __future__ import annotations

import html
import json
import logging
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any

from . import fb_text_post as ft

log = logging.getLogger(__name__)

REPORT_AFTER_DAYS = 28
SNAPSHOT = "7d"                 # every post at the same age
FROM_POSTS = 4                  # measured posts of a format before its median is given
FROM_REELS = 8                  # measured Reels on each side before they are compared
CHANGED = 0.15                  # a smaller difference between the Reels' medians is no difference
SAID = "fb_post_report_said"
_CHANNELS = {ft.KIND: ft.CHANNEL, ft.PHOTO_LANE.kind: "upload-post:fb_photo"}


def ensure_schema(db: Any) -> None:
    with db._conn() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS feed_post_metrics (
            post_id INTEGER NOT NULL, snapshot TEXT NOT NULL, metrics_json TEXT NOT NULL, fetched_at TEXT NOT NULL,
            PRIMARY KEY (post_id, snapshot))""")


def first_line(detail: dict[str, Any]) -> str:
    return ft.body_of(str(detail.get("text") or "")).split("\n", 1)[0]


def published(db: Any) -> list[dict[str, Any]]:
    """Every text post and photo card on the Page: {"id", "kind", "at", "format", "hook", "words", "request_id"}."""
    with db._conn() as conn:
        rows = conn.execute("SELECT channel, response_payload_json, created_at FROM publications WHERE status = "
                            "'published' AND channel IN (?, ?)", tuple(_CHANNELS.values())).fetchall()
    sent = []
    for r in rows:
        try:
            sent.append((r["channel"], str(json.loads(r["response_payload_json"] or "{}").get("request_id") or ""),
                         r["created_at"]))
        except (ValueError, AttributeError):
            continue
    out = []
    for p in db.list_scheduled_posts(("published",)):
        if p["kind"] not in ft.FEED_KINDS:
            continue
        d = p["detail"]
        mark = f"fbtext-{p['id']}-r" if p["kind"] == ft.KIND else f"-p{p['id']}-r"
        found = next(((key, at) for channel, key, at in sent if channel == _CHANNELS[p["kind"]] and mark in key), None)
        at = ft.post_schedule._parse(found[1] if found else d.get("posted_at") or p.get("due_at"))
        if at:
            out.append({"id": p["id"], "kind": p["kind"], "at": at, "format": d.get("format") or "F1",
                        "hook": first_line(d), "words": ft.words(ft.body_of(d.get("text") or "")),
                        "request_id": found[0] if found else ""})
    return sorted(out, key=lambda x: x["at"])


def collect(db: Any, now: datetime | None = None) -> int:
    """Takes every number that is due; returns how many were stored. A post Upload-Post cannot measure is stored as
    unavailable, so it never holds up the others; a failed request is tried again at the next pass."""
    import requests

    from .audience import SNAPSHOTS, upload_post_analytics
    ensure_schema(db)
    now = now or datetime.now(UTC)
    with db._conn() as conn:
        have = {(r["post_id"], r["snapshot"]) for r in conn.execute("SELECT post_id, snapshot FROM feed_post_metrics")}
    stored = 0
    for post in published(db):
        due = [name for name, days in SNAPSHOTS if now - post["at"] >= timedelta(days=days)
               and (post["id"], name) not in have]
        if not due or not post["request_id"]:
            continue
        try:
            found = upload_post_analytics(post["request_id"], "facebook").get("facebook")
        except (RuntimeError, requests.RequestException) as e:
            if "HTTP 404" not in str(e):
                log.warning("The numbers of the Facebook post %s could not be read: %s", post["id"], e)
                continue
            found = None
        with db._conn() as conn:   # the numbers are today's: they stand for the oldest age due, never for a missed one
            for name in due:
                kept = found if name == due[-1] and found else {"unavailable": "not measured at that age"}
                conn.execute("INSERT OR REPLACE INTO feed_post_metrics VALUES (?, ?, ?, ?)",
                             (post["id"], name, json.dumps(kept), now.isoformat()))
        stored += 1
    return stored


def _numbers(metrics: dict[str, Any]) -> dict[str, float | None]:
    def num(*keys: str) -> float | None:
        return next((float(metrics[k]) for k in keys if isinstance(metrics.get(k), (int, float))
                     and not isinstance(metrics.get(k), bool)), None)
    return {"reach": num("reach", "impressions_unique", "post_impressions_unique"),
            "views": num("views", "impressions"),
            "reactions": num("reactions", "likes"), "comments": num("comments"), "shares": num("shares"),
            "follows": num("follows")}


def rows(db: Any) -> list[dict[str, Any]]:
    """The published posts with their numbers at SNAPSHOT, and their answers for 100 people reached (or views)."""
    ensure_schema(db)
    with db._conn() as conn:
        kept = {r["post_id"]: json.loads(r["metrics_json"] or "{}") for r in conn.execute(
            "SELECT post_id, metrics_json FROM feed_post_metrics WHERE snapshot = ?", (SNAPSHOT,))}
    out = []
    for post in published(db):
        n = _numbers(kept.get(post["id"]) or {})
        base = n["reach"] or n["views"]
        answers = [x for k in ("reactions", "comments", "shares") if (x := n[k]) is not None]
        out.append({**post, **n, "by": "reached" if n["reach"] else "views",
                    "per_100": 100 * sum(answers) / base if base and answers else None})
    return out


def _format_lines(found: list[dict[str, Any]]) -> list[str]:
    out = []
    for code, fmt in ft.ALL_FORMATS.items():
        mine = [r for r in found if r["format"] == code]
        measured = [r for r in mine if r["per_100"] is not None]
        if not mine:
            continue
        if len(measured) < FROM_POSTS:
            out.append(f"• {fmt.name}: {len(mine)} posted, {len(measured)} measured. Too few to tell "
                       f"(from {FROM_POSTS}).")
            continue
        by = "people reached" if all(r["by"] == "reached" for r in measured) else "views"
        seen = [r["reach"] or r["views"] for r in measured]
        best = max(measured, key=lambda r: r["per_100"])
        out.append(f"• {fmt.name}: {median(r['per_100'] for r in measured):.1f} answers for 100 {by}, "
                   f"{median(seen):.0f} {by} (medians of {len(measured)}), {median(r['words'] for r in measured):.0f} "
                   f"words.\n  Best first line: {html.escape(best['hook'])}")
    return out


def _reels(db: Any, first: datetime, now: datetime) -> str:
    """The Facebook Reels since the first post against those before it."""
    from .audience import _at_snapshot
    kept = {run: v for (run, label), v in _at_snapshot(db, SNAPSHOT).items() if label == "facebook"}
    with db._conn() as conn:
        posted = {r["run_id"]: ft.post_schedule._parse(r["at"]) for r in conn.execute(
            "SELECT run_id, MIN(created_at) AS at FROM publications WHERE status = 'published' AND channel NOT LIKE "
            "'%:%' GROUP BY run_id")}
    span = timedelta(days=REPORT_AFTER_DAYS)
    for name, words in (("reach", "people reached"), ("views", "views")):
        dated = [(at, n) for run, v in kept.items() if (n := v[name]) and (at := posted.get(run))]
        before = [n for at, n in dated if first - span <= at < first]
        since = [n for at, n in dated if first <= at <= now]
        if min(len(before), len(since)) >= FROM_REELS:
            a, b = median(before), median(since)
            change = (b - a) / a
            said = ("no clear difference" if abs(change) < CHANGED else f"{abs(change):.0%} "
                    + ("more" if change > 0 else "fewer"))
            return (f"Reels on Facebook: {b:.0f} {words} since daily posting, {a:.0f} in the four weeks before "
                    f"(medians of {len(since)} and {len(before)}): {said}. Other things changed "
                    "too, so this is a hint, not proof.")
    few = [sum(1 for run in kept if (at := posted.get(run)) and low <= at < high)
         for low, high in ((first - span, first), (first, now))]
    return (f"Reels on Facebook: too few are measured to tell whether daily posting costs them reach ({few[1]} since, "
            f"{few[0]} before; from {FROM_REELS} on each side).")


def report(db: Any, now: datetime | None = None) -> list[str]:
    now = now or datetime.now(UTC)
    found = rows(db)
    if not found:
        return ["No text post or photo card is on the Page yet."]
    first = found[0]["at"]
    days = (now - first).days
    if days < REPORT_AFTER_DAYS:
        measured = sum(r["per_100"] is not None for r in found)
        return [f"{len(found)} posted since {ft.post_schedule.fmt(first)}, {measured} measured a week after posting.",
                f"The formats are compared from {REPORT_AFTER_DAYS} days on ({REPORT_AFTER_DAYS - days} to go)."]
    return [f"Since {ft.post_schedule.fmt(first)}, each post a week after it went out:", *_format_lines(found), "",
            _reels(db, first, now)]


def screen(db: Any, now: datetime | None = None) -> tuple[str, list[list[dict[str, str]]]]:
    return "📊 <b>How the Facebook posts do</b>\n\n" + "\n".join(report(db, now)), []


def digest_lines(db: Any) -> list[str]:
    """The weekly digest's part: nothing before the first post is out."""
    return ["\n<b>Facebook posts</b>", *report(db)] if published(db) else []


def say_once(db: Any, say: Any, now: datetime | None = None) -> bool:
    """The first comparison, told once when the four weeks are over."""
    now = now or datetime.now(UTC)
    found = published(db)
    if not found or (now - found[0]["at"]).days < REPORT_AFTER_DAYS or db.get_setting(SAID):
        return False
    db.set_setting(SAID, now.isoformat())
    from . import notifications
    notifications.say(say, "📊 <b>Four weeks of Facebook posts</b>\n\n" + "\n".join(report(db, now)), section="info",
                      key="fb-post-report", replace=True)
    return True
