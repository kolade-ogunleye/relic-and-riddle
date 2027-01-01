"""Late Meta Reel receipts. An explicit history lookup can never settle, schedule or resend a post."""
from __future__ import annotations

import html
import json
import re

from .publisher import UploadPostPublisher

SITES = {"facebook": "Facebook", "instagram": "Instagram"}
UNCHANGED = "Do not resend. Check both profiles before answering the original question."
UNAVAILABLE = "No current upload could be verified. " + UNCHANGED


def lookup(pub, error, platforms):
    """Keep only the poll identity. A network error before polling supplies no usable identity."""
    key = error.request_id
    if (isinstance(pub, UploadPostPublisher) and platforms and set(platforms) <= SITES.keys()
            and _valid(key) and _valid(pub.user)):
        return {"reel_lookup": {"request_id": key, "profile": pub.user}}
    return {}


def _valid(value):
    return isinstance(value, str) and 0 < len(value) <= 200 and value.isprintable() and value.strip() == value


def pending(db, run_id):
    """One original upload still awaiting a human answer. Never guess from a run key or title."""
    if (db.get_run(run_id) or {}).get("status") != "publish_unknown" or db.upload_answer(run_id):
        return None
    rows = db.list_publications(run_id)
    if any(p["channel"] in ("reel-retry", "dry-run") for p in rows):
        return None
    row = next((p for p in reversed(rows) if p["channel"] == "upload-post"), None)
    if not row or row["status"] != "unknown":
        return None
    try:
        said = json.loads(row["response_payload_json"])
        ref = said["reel_lookup"]
        key, profile, sites = ref["request_id"], ref["profile"], said["platforms"]
        if not (_valid(key) and _valid(profile) and isinstance(sites, list) and sites
                and set(sites) <= SITES.keys() and len(set(sites)) == len(sites)):
            return None
    except (KeyError, ValueError, TypeError):
        return None
    return row["id"], key, profile, tuple(sorted(sites))


def _result(history, site, key, profile):
    """Keep success on one site visible even when the other is delayed. No provider text in Telegram."""
    records = [r for r in history if isinstance(r, dict) and r.get("platform") == site
               and r.get("request_id") == key and r.get("profile_username") == profile
               and r.get("media_type") == "video"]
    if len(records) != 1:
        return "no unambiguous receipt"
    item = records[0]
    if item.get("success") is False:
        return "reported failure, verify on the site"
    if item.get("success") is not True:
        return "no clear result"
    url = item.get("post_url")
    if isinstance(url, str) and re.fullmatch(rf"https://(?:www\.)?{site}\.com/reel/[A-Za-z0-9_-]{{1,100}}/?", url):
        return f'reported success · <a href="{url}">Open Reel</a>'
    return "reported success, verify on the site"


def screen(db, run_id, publishers, *, dry):
    """One read on demand. An operator answer or a changed receipt while waiting takes precedence."""
    from .control import runs_are_dry
    from .rehearsal import under_way

    rows = [[{"text": "← Episode", "callback_data": f"cpost:{db.run_key(run_id)}"}]]
    ref = pending(db, run_id)
    if not ref or dry or runs_are_dry(db) or under_way():
        return UNAVAILABLE, rows
    _, key, profile, sites = ref
    matches = [p for p in publishers if isinstance(p, UploadPostPublisher) and p.user == profile and p.configured()]
    if len(matches) != 1:
        return UNAVAILABLE, rows
    try:
        answer = matches[0].upload_history(key, timeout=(4, 6))
    except (TypeError, ValueError, OSError):
        return UNAVAILABLE, rows
    if not isinstance(answer, dict) or not isinstance(answer.get("history"), list) or pending(db, run_id) != ref:
        return UNAVAILABLE, rows
    lines = [f"<b>{html.escape(db.run_name(run_id))}</b>", "Upload-Post history"]
    for site in sites:
        lines.append(f"• {SITES[site]} · {_result(answer['history'], site, key, profile)}")
    return "\n".join([*lines, "", UNCHANGED, "This check leaves the booking and your answer unchanged."]), rows
