"""
src/control.py
==============
Operations over Telegram: slash commands, the daily heartbeat, and the dead-man's-switch ping.

Commands (approvers only, in the configured chat): the public list, its subcommands and groups are in
src/telegram_commands.py (GROUPS); /help shows them.
"""

import html
import json
import time as clock  # "time" is imported locally inside handle(), which shadows a plain name
import logging
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
import re
import sqlite3
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from .config import ASSETS_DIR, CLAUDE_MONTHLY_BUDGET_USD, MEDIA_MONTHLY_BUDGET_USD, HEALTHCHECK_PING_URL, MIN_SCENE_IMAGES, is_configured
from .credits import (CONTACT_SHEET, CREDITS_FILE, PHOTO_RECORD_ERRORS, PHOTO_UNDO_MINUTES, STALE_PHOTOS, PoolBusy,
                      StalePhotoSelection, approve_set, available_photo_drops, drop_images, keep_images, load_credits,
                      save_credits, undo_photo_drop, write_contact_sheet)
from .db import REVIEW_STALE_PREFIX, PipelineDatabase
from . import anniversaries, config, today, topic_intake
from .telegram_images import UnknownReference, numbered_topic, topic_ref
from .topic_store import serialized


def readiness(images: List[Dict[str, Any]], reviewed: bool = True) -> Dict[str, Any]:
    """image_review.readiness, the one rule every screen judges a photo set by (2026-10-28); imported when
    called, as image_review pulls in the model clients."""
    from .image_review import readiness as _readiness
    return _readiness(images, reviewed)

log = logging.getLogger(__name__)

PAUSED_KEY = "scheduler_paused"
COLLAPSE_OVER = 280  # characters: longer text starts collapsed (Telegram's chevron), shorter stays plain


EDIT_OPEN_KEY = "edit_open"   # the review an Edit card was last opened for, and when
EDIT_OPEN_SECONDS = 30 * 60   # a pasted template without a reply counts for that review this long
EDIT_LABELS = (("title", "title"), ("first comment", "first_comment"),
               ("carousel caption", "carousel_caption"), ("caption", "caption"))
COPY_BUTTON_LIMIT = 256  # Telegram's copy_text button holds at most this many characters


EDIT_ROOM = 3900         # characters of an Edit card: within Telegram's 4,096-character message limit


def edit_prompt(payload: Dict[str, Any], run_key: str):
    """✏️ Edit text: the current copy as a ready-to-edit template in a code block (Telegram offers Copy
    on it), plus one-tap copy buttons for the short fields. Credit lines are left out: an edited
    caption keeps them automatically. Unchanged fields sent back are ignored."""
    from .credits import is_attribution_line, is_hashtag_line
    def own(text):  # the wording only: hashtags and credits are kept for the operator
        kept = [ln for ln in (text or "").splitlines() if not is_attribution_line(ln) and not is_hashtag_line(ln)]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    fields = [(label, own(payload.get(key)) if "caption" in key else (payload.get(key) or "").strip())
              for label, key in EDIT_LABELS]
    template = "\n\n".join(f"{label}: {value}" for label, value in fields if value)  # a blank line between fields
    marker = f"[edit run {run_key}]\n" if "@" in run_key else ""
    paste = ("Paste it within 30 minutes with its [edit run] line." if marker
             else "You can also paste it within 30 minutes.")
    # A heading and short lines, not one nine-sentence paragraph (operator, 2026-10-23 UI review).
    intro = ("✏️ <b>Edit text</b>\n\n"
             f"Copy the block below, make your changes and reply to this message. {paste}\n\n"
             "• Unchanged fields are ignored: send the whole block or only the lines you change.\n"
             "• Each field starts with its label; a caption can run over several lines.\n"
             "• A blank field (<code>title:</code> alone) is ignored, never emptied.\n"
             "• Hashtags and credit lines are kept (add a hashtag line to replace the hashtags).\n"
             "• The fact check runs again before the card updates.\n"
             "• Narration and the words in the video are part of it: use Regenerate for those.")
    trailer = "" if marker else f"\n[edit run {html.escape(run_key)}]"
    template = marker + template
    block = f"\n\n<pre><code class=\"language-text\">{html.escape(template)}</code></pre>" if template else ""
    if len(intro) + len(template) + len(trailer) > EDIT_ROOM:
        short = "\n".join(f"{label}: {value}" for label, value in fields if value and "caption" not in label)
        block = (f"\n\n<pre><code class=\"language-text\">{html.escape(marker + short)}</code></pre>"
                 f"\n<b>Caption</b> (too long to copy here as a block):\n{collapsible(dict(fields).get('caption', ''), 0)}")
    buttons = [[{"text": f"📎 Copy {label}", "copy_text": {"text": value}}]
               for label, value in fields if value and label in ("title", "first comment") and len(value) <= COPY_BUTTON_LIMIT]
    return (intro + block + trailer, buttons) if buttons else intro + block + trailer


def collapsible(text: str, over: int = COLLAPSE_OVER) -> str:
    """Escaped text, in an expandable block once it is long: a card stays short until opened."""
    escaped = html.escape(text or "")
    return f"<blockquote expandable>{escaped}</blockquote>" if len(text or "") > over else escaped
# Set by the production launcher: where /deploy leaves its request for the release deployer, and
# where the deployer reports what it is doing.
DEPLOY_REQUEST_ENV = "RELIC_DEPLOY_REQUEST"
DEPLOY_STATUS_ENV = "RELIC_DEPLOY_STATUS"


def request_deploy(db: PipelineDatabase) -> str:
    """/deploy: asks the release deployer to look for a signed release now instead of at its next
    2-minute check. It still installs only a signed release, only when production is idle, and only
    after the tests pass on this machine."""
    import os
    target = os.environ.get(DEPLOY_REQUEST_ENV)
    if not target:
        return "🚀 Automatic deployment runs on production only; this bot installs nothing."
    Path(target).write_text(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "by": "telegram"}), encoding="utf-8")
    text = ("🚀 <b>Deployment check requested.</b> The deployer looks for a new signed release within a minute. "
            "It installs one only when nothing is running, reviewing or due, and only after its tests pass here. "
            "While it installs, this bot is quiet for about five minutes; I'll report when it is back on the release.")
    try:
        status = json.loads(Path(os.environ.get(DEPLOY_STATUS_ENV, "")).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return text
    try:
        from .release_info import release_label
        running = release_label()
    except Exception:
        running = None
    tag = str(status.get("Tag") or "")
    if tag and running and running == tag:
        # A /deploy tapped during the install is answered by the daemon that just started on it: the status
        # file still said "Installing rc43" (operator, 2026-10-25: "a false notification"). Say what is true.
        text += f"\n\n✅ <b>{html.escape(tag)} is installed and running.</b> Nothing newer is waiting to install."
    else:
        said = str(status.get("Status", ""))[:400]
        if status.get("NextAtUtc"):   # a tag waiting to be tried again: its time in the operator's zone too
            from .local_time import show_labelled
            said = re.sub(r"\b(\d\d:\d\d) UTC\b", lambda m: f"{m.group(1)} UTC ({show_labelled(status['NextAtUtc'])})", said, count=1)
        text += f"\n\nLast deployer status: {html.escape(said)}"
    return text


DEPLOY_NOTICE_KEY = "deploy_notice"  # the last "tag:phase" said, so each is said once


def deployer_notice(db: PipelineDatabase) -> Optional[str]:
    """What the release deployer is about to do, from its status file, said once per release and phase:
    a release waiting to install, or installing now. The operator found the bot silent for five minutes
    with no warning (2026-10-24: taps during the rc20 install went unanswered). None when nothing is new."""
    import os
    path = os.environ.get(DEPLOY_STATUS_ENV, "")
    if not path:
        return None
    try:
        status = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    text, tag = str(status.get("Status", "")), html.escape(str(status.get("Tag", "")))
    if not tag:
        return None
    try:  # the status outlives the install: a daemon just restarted on the release must not announce it
        from .release_info import release_label
        if release_label() == str(status.get("Tag", "")):
            db.set_setting(DEPLOY_NOTICE_KEY, f"{tag}:installed")
            return None
    except Exception:
        pass
    if text.startswith("Installing "):
        phase, notice = "installing", (f"⏸ <b>Version {tag} is being installed</b>\n\nThe bot is quiet for about five "
                                       "minutes.")
    elif re.match(r"^\S+ is ready", text):
        phase, notice = "ready", (f"📦 <b>Version {tag} is ready</b>\n\nIt is installed when nothing runs or waits for "
                                  "your decision; the bot is then quiet for about five minutes.")
    else:
        return None
    key = f"{tag}:{phase}"
    if db.get_setting(DEPLOY_NOTICE_KEY) == key:
        return None
    db.set_setting(DEPLOY_NOTICE_KEY, key)
    return notice

SendPhoto = Callable[[Path, str, Optional[list]], bool]
PHOTO_UNDO_KEPT_FOR_RUN = ("This topic's video is being made — your Undo is kept; you'll be told here when it "
                           "runs.")
UNDO_POLL_SECONDS = 30   # how often a kept photo, film or clip Undo looks whether the topic's run has ended
from .telegram_ui import HOME
from .telegram_ui import hourglass  # 🏠 Dashboard, the one home button of every screen (2026-10-25 overhaul)
from .local_time import show as show_time
from . import host_state


def running_job(db, resource: str):
    """When a job for this resource is running in this process (a record left by a stopped process is not
    running), its start time for the operator; else None."""
    import os
    with db._conn() as conn:
        for (value,) in conn.execute("SELECT value FROM settings WHERE key LIKE 'operator_job:%'"):
            job = json.loads(value)
            if job.get("resource") == resource and job.get("state") in ("queued", "running") and job.get("owner_pid") == os.getpid():
                return show_time(job.get("updated_at"), "%H:%M %Z")
    return None


def job_button(db, resource: str, label: str, running: str = "⏳ Fetching… · Jobs") -> Dict[str, str]:
    """A button that starts a job, or, while that job runs, says so and opens Jobs (as Render does):
    a second tap on "Fetch more" looked like nothing happened, or was refused as a duplicate."""
    if running_job(db, resource):
        return {"text": running, "callback_data": "jobs:"}
    return {"text": label, "callback_data": resource}


def short_reason(error: str, limit: int = 280) -> str:
    """A failure reason for the dashboard: no exception class name, no host path or asset file (r5 item 6), and cut at
    a word, never mid-word."""
    from .asset_names import operator_text
    text = operator_text(re.sub(r"^[A-Z]\w*(Error|Exception):\s*", "", (error or "").strip()))
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def pager(prefix: str, page: int, pages: int) -> list:
    """⏮ first, ◀ previous, ▶ next, ⏭ last for a paged panel; a button that would not move is left out."""
    row = []
    if page > 1:
        row.append({"text": "⏮", "callback_data": f"{prefix}0"})
    if page > 0:
        row.append({"text": "◀", "callback_data": f"{prefix}{page - 1}"})
    if page < pages - 1:
        row.append({"text": "▶", "callback_data": f"{prefix}{page + 1}"})
    if page < pages - 2:
        row.append({"text": "⏭", "callback_data": f"{prefix}{pages - 1}"})
    return [row] if row else []
from .telegram_commands import help_text
HELP = help_text()

# Plain-language names for run statuses in Telegram.
STATUS_WORDS = {
    "producing": "being made", "pending_approval": "waiting for you", "approved": "approved",
    "published": "published", "simulated": "test run (not posted)", "rejected": "rejected",
    "regenerate": "regenerated", "timeout": "review timed out", "failed": "failed",
    "timed_out": "stopped at its deadline", "waiting_research": "waited for Wikimedia, not made",
    "cancelled": "cancelled by operator", "publish_unknown": "not sure it posted", "scheduled": "scheduled to post",
}


# A review decided but not yet acted on by its worker (its run still reads pending_approval): the decision, in words
DECIDED_WORDS = {"approved": "approved, being carried out", "rejected": "rejected, being carried out",
                 "regenerate": "regenerate chosen, being carried out", "cancelled": "cancelled, being carried out"}


UNDELIVERED = "undelivered"   # run_state: a review not yet recorded in the chat


def run_state(db: PipelineDatabase, r: dict[str, Any]) -> str:
    """A run's state as run_state_word words it, as a key: "timeout" for a review still pending whose window passed
    (QF-70: db.timed_out_reviews, REVIEW_STALE_PREFIX), "decided:<decision>" for one decided that its worker has not
    acted on yet, UNDELIVERED for a review not yet in the chat; otherwise the run's status. Status's icon reads the same
    key, so the icon and the word never say two things (r5 review F6)."""
    status = r.get("status")
    if status == "pending_approval" and r.get("run_id"):
        try:
            approval = db.get_approval(r["run_id"])
            decision = (approval or {}).get("decision")
            stale = db.get_setting(REVIEW_STALE_PREFIX + r["run_id"])
        except (sqlite3.Error, AttributeError):   # unreadable: its status as recorded, never a guess
            approval, decision, stale = {}, "pending", None
        if approval is None:   # no review recorded in the chat yet: Reviews does not list it, so it waits for nobody
            return UNDELIVERED
        if decision == "timeout" or (decision == "pending" and stale):
            return "timeout"
        if decision in DECIDED_WORDS:
            return "decided:" + decision
    return str(status or "")


def run_state_word(db: PipelineDatabase, r: dict[str, Any], state: str | None = None) -> str:
    """A run's state in words, as Status, Reviews and the notifications panel read it (r5, 2026-12-19: the Details
    card of a run whose review timed out said "Waiting for you" while the panel said "Review timed out"). A review
    still pending whose window passed is timed out (QF-70: db.timed_out_reviews, REVIEW_STALE_PREFIX); one decided
    that its worker has not acted on yet says the decision; otherwise STATUS_WORDS by the run's status. `state`:
    run_state's key, when the caller has it already."""
    state = run_state(db, r) if state is None else state
    if state == UNDELIVERED:
        return "review not delivered yet"
    if state.startswith("decided:"):
        return DECIDED_WORDS[state.partition(":")[2]]
    return STATUS_WORDS.get(state, state or "unknown")


def _fetched_sets(assets_dir: Path) -> List[Path]:
    root = assets_dir.resolve()
    return sorted(d for d in assets_dir.iterdir() if d.is_dir() and d.resolve() == root / d.name
                  and host_state.exists(d / CREDITS_FILE)) if assets_dir.is_dir() else []   # QF-111


def _topic_asset_dir(assets_dir: Path, ref: str) -> Path:
    """The direct child for a topic ID, whether its first photo has arrived or not."""
    from pathlib import PureWindowsPath
    if not ref or ref in (".", "..") or any(c in ref for c in "/\\:") or PureWindowsPath(ref).drive:
        raise UnknownReference("Use a topic number or ID from /photos")
    candidate = assets_dir / ref
    if candidate.resolve().parent != assets_dir.resolve():
        raise UnknownReference("Use a topic number or ID from /photos")
    return candidate


def _resolve_topic_dir(ref: str, assets_dir: Path, db: Optional[PipelineDatabase] = None) -> Path:
    """Resolve only a single known folder inside the canonical asset root."""
    ref = ref.strip()
    if ref.isdecimal() or ref.startswith("t:"):
        _, topic = numbered_topic(db.list_all_topics() if db else [], ref)
        if topic is None:
            raise UnknownReference("Unknown topic ID")
        ref = topic["id"]
    elif ref.startswith("~"):
        matches = [d for d in _fetched_sets(assets_dir) if topic_ref(d.name) == ref]
        if len(matches) != 1:
            raise UnknownReference("No unique fetched image set; open /photos")
        return matches[0]
    candidate = _topic_asset_dir(assets_dir, ref).resolve()
    if candidate != assets_dir.resolve() / ref or not host_state.exists(candidate / CREDITS_FILE):
        raise UnknownReference("This topic has no fetched images; open /photos to fetch or upload")
    return candidate


@serialized
def _add_topic_to_bank(db: PipelineDatabase, title: str, u_site=None,
                       source_url: str = "") -> Tuple[str, str, Dict[str, Any]]:
    from . import topic_proposer
    bank = topic_proposer._bank()
    existing_titles = [t["title"] for t in bank.get("topics", [])]
    dup = topic_proposer.near_duplicate(title, existing_titles)
    if dup:
        raise ValueError(f"Duplicate detected! Matches existing topic: {dup}")
    slug = topic_proposer._slugify(title)
    topic_id = slug

    from .unesco import UNESCOEngine
    unesco_engine = UNESCOEngine()
    if not u_site:
        u_site = unesco_engine.find_site(title)
    unesco_desc = None
    loc_country = "Global"
    loc_lat, loc_lon = 0.0, 0.0
    u_tag = ""
    if u_site:
        unesco_desc = f"{u_site.site} (UNESCO #{u_site.id_number}): {u_site.short_description or u_site.justification}"
        loc_country = u_site.states or loc_country
        loc_lat = u_site.latitude or 0.0
        loc_lon = u_site.longitude or 0.0
        u_tag = f"\n🏛️ <b>UNESCO Verified:</b> #{u_site.id_number} ({html.escape(u_site.site)})"

    # QF-73: a topic joins the bank with a source: the page the operator gives (/add Title | https://page), else the
    # matched UNESCO record, else the English Wikipedia page of the title, the exact page its photo subject is
    # verified by (photo_queries: a title that is no exact page holds the photo search). No fact or hook is made up:
    # key facts are the UNESCO record's own description when one matched, and research writes the opening.
    from urllib.parse import quote

    from .topic_policy import UNASSESSED, UNCLASSIFIED, sources_valid
    if source_url:
        sources = [{"title": title, "url": source_url}]
    elif u_site:
        sources = [{"title": f"UNESCO World Heritage List: {u_site.site}",
                    "url": f"https://whc.unesco.org/en/list/{u_site.id_number}/"}]
    else:
        sources = [{"title": f"Wikipedia: {title}",
                    "url": "https://en.wikipedia.org/wiki/" + quote(title.replace(" ", "_"), safe="_(),'-")}]
    if not sources_valid(sources):
        raise ValueError("The source must be a public https:// page: /add Title | https://source-page")
    described = [x.strip() for x in re.split(r"(?<=[.!?])\s+", (u_site.short_description or "") if u_site else "")
                 if x.strip()]

    new_topic = {
        "id": topic_id,
        "title": title,
        "sub_theme": "Historical Curiosities & Ancient Marvels",
        "hook": "",
        # latitude/longitude: the keys every reader uses (lat/lon here were never read).
        "location": {"name": title, "country": loc_country, "latitude": loc_lat, "longitude": loc_lon},
        "key_facts": described[:5],
        "meta_categories": ["History & Philosophy", "Travel & Culture"],
        "hashtags": [f"#{slug[:20].replace('_', '')}", "#ancienthistory", "#archaeology", "#relicandriddle"],
        "sources": sources,
        "region_group": UNCLASSIFIED,
        "sensitivity": [UNASSESSED],   # counted as sensitive until someone assesses it in the bank
        "added": topic_proposer.added_record("operator", "added by title in Telegram"
                                             + (f" (UNESCO #{u_site.id_number})" if u_site else "")),
    }
    bank["topics"].append(new_topic)
    bank["total"] = len(bank["topics"])

    from .shot_archetypes import decompose_topic_visuals
    decomp = decompose_topic_visuals(
        title,
        context_facts=new_topic["key_facts"],
        unesco_context=unesco_desc,
    )
    from .topic_store import read_queries
    queries = read_queries(topic_proposer.QUERIES)   # with this host's own topics' searches (QF-111)
    queries[topic_id] = {
        "queries": decomp["queries"],
        "keywords": decomp["keywords"],
        "archetypes": decomp.get("archetypes", {})
    }
    from .photo_queries import new_topic_spec
    queries[topic_id] = new_topic_spec(queries[topic_id], wikipedia_title=title, places=(loc_country,))
    from .topic_store import commit
    commit(topic_proposer.BANK, topic_proposer.QUERIES, bank, queries)
    db._seed_topics_from_json()
    return topic_id, u_tag, decomp


# What an added topic is told (rc92): it is not queued yet, and what makes it so
JOINS = (f"⏳ It joins the queue with at least {MIN_SCENE_IMAGES} usable pictures and {topic_intake.FACTS_NEEDED}; a "
         "nightly check looks for them.")


def _added_buttons(topic_id: str) -> list[list[dict[str, str]]]:
    return [[{"text": "🔎 Find its pictures now", "callback_data": f"fetchimages:{topic_ref(topic_id)}"}],
            [{"text": "📋 Queue", "callback_data": "qrefresh:"}, HOME]]


def _added_topic_notes(db: PipelineDatabase, topic_id: str) -> str:
    """The /add reply's lines on the new topic (QF-73): the source it was added with, whether it has a concrete fact
    yet, and that its sensitivity is unassessed (it is spaced as sensitive until someone assesses it)."""
    from .topic_policy import readiness
    topic = db.get_topic_by_id(topic_id) or {}
    lines = [f"📚 <b>Source:</b> {html.escape(str(s.get('url', '')))}" for s in (topic.get("sources") or [])[:1]]
    if not readiness(topic)["concrete_fact"]:
        lines.append("ℹ️ No concrete fact (a number, a scale or a contrast) yet: its first run relies on research "
                     "to find one.")
    lines.append("⚠️ Sensitivity not assessed: it keeps a clear day from other sensitive topics until it is.")
    return "\n".join(lines) + "\n"




def _photo_set_status(topic_dir: Path) -> tuple[int, bool, dict, list] | None:
    """Count and measure one saved set (with its photo records). An unreadable set contributes to no readiness
    total."""
    try:
        cr = load_credits(topic_dir)
        reviewed = cr["reviewed"]
        return len(cr["images"]), reviewed, readiness(cr["images"], reviewed), cr["images"]
    except PHOTO_RECORD_ERRORS:
        return None


def documentary_photos(topic_id: str, images: list[dict[str, Any]]) -> str:
    """doc-adaptive: 'documentary: N of M photos' for a documentary candidate, M being what its documentary needs at
    DOC_TARGET_MINUTES (documentary_length.photo_target) and N its usable photos as the video counts them; '' for any
    other topic, whose screens read as before."""
    from .documentary_length import photo_target
    from .image_review import usable_photos
    target = photo_target(topic_id)
    return "" if target is None else f"documentary: {len(usable_photos(images))} of {target} photos"


def images_text(assets_dir: Path = ASSETS_DIR, db: Optional[PipelineDatabase] = None) -> str:
    review, short, unreadable, documentary, approved, held = [], [], [], [], 0, []
    # approved, yet production will not pick it now (r5, 2026-12-19)
    holds = db.topic_holds() if db is not None and hasattr(db, "topic_holds") else {}
    topics = {t["id"]: (i, t["title"]) for i, t in enumerate(db.list_all_topics() if db else [], 1)}
    sets = sorted(_fetched_sets(assets_dir), key=lambda d: topics.get(d.name, (len(topics) + 1,))[0])

    for d in sets:
        status = _photo_set_status(d)
        if status is None:   # a damaged record is listed as unreadable, never counted (TG-G4 review S1-2)
            unreadable.append(html.escape(topics[d.name][1] if d.name in topics else d.name.replace("_", " ")))
            continue
        n, reviewed, r, images = status
        if d.name in topics:
            serial, title = topics[d.name]
            label = f"#{serial} · {html.escape(title)}"
        else:
            label = f"Unlisted set · <code>{html.escape(d.name)}</code>"
        doc = documentary_photos(d.name, images)
        if doc:   # doc-adaptive: a documentary candidate, listed apart so the Reel's lines read as before
            documentary.append(f"{label} · {doc}")
        label += f" · {n} photo{'s' if n != 1 else ''}"
        # Counted as the video counts (image_review.readiness): an approved set of 2 Topic + 4 Context showed
        # as approved here and failed at run start (production 2026-10-28).
        if r["ready"] or r["pending"]:
            approved += 1
            if d.name in holds:
                held.append(f"{label} · {html.escape(holds[d.name])}")
        elif reviewed or r["rights_short"]:   # short because of photos held back for rights: a review cannot help
            from .image_review import needs_text, rights_held_text
            rights = rights_held_text(r["rights_held"])   # its own name: `held` is the list above (rc86 A2)
            short.append(f"{label} · {needs_text(r['usable'])}" + (f" · {rights}" if rights else ""))
        elif n >= MIN_SCENE_IMAGES:
            review.append(label)
        else:
            short.append(label)
    lines = [f"<b>Photo sets</b> · {approved} approved · {len(review)} to review · {len(short)} short"]
    if held:   # the Queue's hold reason, so an approved set is never taken for one a Render can start
        lines += ["", f"<b>Approved but held</b> · {len(held)} · production will not pick them now"]
        lines += shown_and_more(held)
    if review:
        lines += ["", "<b>To review</b> · <code>/photos N review</code>"] + shown_and_more(review)
    if short:
        lines += ["", f"<b>Short of at least {MIN_SCENE_IMAGES} usable pictures</b> · <code>/photos N fetch</code> or upload"] + shown_and_more(short)
    if unreadable:
        lines += ["", f"<b>Photo credits unreadable</b> · {len(unreadable)}"] + shown_and_more(unreadable)
    if documentary:
        lines += ["", "<b>For a documentary</b> · photos its target length needs"] + shown_and_more(documentary)
    return "\n".join(lines)


SECTION_SHOWN = 5


def shown_and_more(items: List[str], shown: int = SECTION_SHOWN, where: str = "Photo sets") -> List[str]:
    """A section's first `shown` lines, then '…and N more in <where>': the one way a screen says it holds more."""
    out = [f"  • {x}" for x in items[:shown]]
    if len(items) > shown:
        out.append(f"  <i>…and {len(items) - shown} more in {html.escape(where)}</i>")
    return out


COVER_VARIANTS = {"a": "thumbnail_variant_a_blueprint.jpg", "b": "thumbnail_variant_b_intrigue.jpg",
                  "c": "thumbnail_variant_c_minimal.jpg"}


def is_documentary_run(run_dir: Path, run: dict[str, Any] | None) -> bool:
    """Whether the run at `run_dir` posts as the 16:9 documentary, whose posted cover is its 16:9 thumbnail and not
    thumbnail_cover.jpg: by its delivery profile or content format, or a recorded cover path naming another file;
    for a folder without a run row, by its documentary master."""
    if run:
        from .publishable import is_documentary
        recorded = run.get("thumbnail_cover_path")
        return (is_documentary(run.get("script_payload") or {}) or run.get("content_format") == "deep_dive"
                or bool(recorded and Path(recorded).name != "thumbnail_cover.jpg"))
    return any(Path(run_dir).glob("*_documentary_16x9.mp4"))


def chosen_cover(run_dir: Path) -> Optional[str]:
    """Which variant the run's cover (thumbnail_cover.jpg) is: the same file, or else the closest picture."""
    cover = run_dir / "thumbnail_cover.jpg"
    if not cover.is_file():
        return None
    from .credits import sha256_file
    digest = sha256_file(cover)
    found = {v: run_dir / f for v, f in COVER_VARIANTS.items() if (run_dir / f).is_file()}
    for v, path in found.items():
        if sha256_file(path) == digest:
            return v
    try:
        import numpy as np
        from PIL import Image
        small = lambda path: np.asarray(Image.open(path).convert("L").resize((36, 64)), dtype=np.float32)  # noqa: E731
        target = small(cover)
        scores = {v: float(np.abs(small(path) - target).mean()) for v, path in found.items()}
        best = min(scores, key=scores.get) if scores else None
        return best if best and scores[best] < 12 else None
    except Exception:
        return None


def review_caption(topic_dir: Path, ref_hint: Optional[str] = None, title: Optional[str] = None,
                   *, credits: dict | None = None) -> str:
    """The sheet's caption: what the set holds and which photos a video may use (operator, 2026-10-25: weak
    photos reached the video, and the old storyboard list repeated one caption under keyword picks)."""
    from .image_review import CONTEXT_SHOTS_MAX, TIER_LABELS, readiness_text, tier, usable_photos
    cr = load_credits(topic_dir) if credits is None else credits
    images = cr["images"]
    r = readiness(images, bool(cr.get("reviewed")))
    status_tag = (" (approved)" if r["ready"] or r["pending"] else " (approved, short for a video)") if cr.get("reviewed") else ""
    name = title or topic_dir.name.replace("_", " ").capitalize()   # the topic's title, not its folder id
    lines = [f"🖼 <b>{html.escape(name)}</b> · {len(images)} photos{status_tag}"]
    drop_ref = ref_hint or topic_ref(topic_dir.name)
    lines.append(f"<i>Copy an edit command and add the tile numbers. Change keep to unkeep to clear a mark. "
                 f"Reopen the sheet with /photos {html.escape(drop_ref)} review.</i>")
    counts: Dict[str, int] = {}
    for c in images:
        counts[tier(c)] = counts.get(tier(c), 0) + 1
    lines.append("\n" + " · ".join(f"{TIER_LABELS[t]} {counts[t]}" for t in ("topic", "kept", "context", "unchecked", "weak")
                                   if counts.get(t)))
    strong = counts.get("topic", 0) + counts.get("kept", 0)
    # One fact a line, counted in words ("A video uses the 0 Topic and Kept photos … (1 in all)": review, 2026-10-25)
    usable = len(usable_photos(images))
    lines.append(f"A video can use {usable} of them: " + (
        f"{strong} Topic or Kept photo{'s' if strong != 1 else ''}, plus up to {CONTEXT_SHOTS_MAX} Context ones."
        if strong else f"no Topic or Kept photo yet, so only up to {CONTEXT_SHOTS_MAX} Context ones."))
    if r["rights_held"]:   # the release would hold a video that shows one (production 2026-12-18)
        from .image_review import rights_held_text
        lines.append(html.escape(rights_held_text(r["rights_held"])) + ": a video may not use them. "
                     "Upload or fetch photos whose author and licence are recorded.")
    # The count the run checks, and what is short (production 2026-10-28: "2 Topic, 4 Context" failed at start).
    lines.append(("Ready for a video: " if r["usable"] >= MIN_SCENE_IMAGES else "Short for a video: ")
                 + html.escape(readiness_text(images)) + ".")
    doc = documentary_photos(topic_dir.name, images)
    if doc:   # a documentary candidate: what its 16:9 documentary needs at its target length
        lines.append(doc[0].upper() + doc[1:] + ", what its 16:9 documentary needs at its target length.")
    lines.append("The carousel uses Topic and Kept photos only.")
    lines.append("Unchecked photos are looked at before a run. Use Keep to include a Weak photo.")

    def _int(v):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return 0
    sharp = sum(1 for c in images if min(_int(c.get("width")), _int(c.get("height"))) >= 1080)
    from .credits import needs_attribution  # a CC BY / BY-SA photo is credited even when its source left the flag unset
    credit = sum(1 for c in images if needs_attribution(c))
    lines.append(f"Quality: {sharp} sharp enough as they are, {len(images) - sharp} to be AI-upscaled · "
                 f"licences: {len(images) - credit} need no credit, {credit} credited in the caption")
    return "\n".join(lines)


def is_paused(db: PipelineDatabase) -> bool:
    return db.get_setting(PAUSED_KEY, "false") == "true"


def ping_healthcheck(suffix: str = "") -> None:
    """Pings the dead-man's-switch URL (suffix '/fail' reports a failure). Never raises."""
    if not is_configured(HEALTHCHECK_PING_URL):
        return
    try:
        requests.get(HEALTHCHECK_PING_URL.rstrip("/") + suffix, timeout=10)
    except requests.RequestException as e:
        log.warning("Healthcheck ping failed: %s", e)


SCRIPT_CHARS = 750  # a 45-second narration is ~650-750 characters


def check_azure_speech() -> dict:
    from .config import AZURE_SPEECH_KEY, AZURE_SPEECH_REGION, is_configured
    if not is_configured(AZURE_SPEECH_KEY):
        return {"configured": False, "ok": False, "status": "Not configured"}
    region = AZURE_SPEECH_REGION if is_configured(AZURE_SPEECH_REGION) else "eastus"
    url = f"https://{region}.api.cognitive.microsoft.com/sts/v1.0/issueToken"
    try:
        r = requests.post(url, headers={"Ocp-Apim-Subscription-Key": AZURE_SPEECH_KEY}, timeout=3)
        if r.status_code == 200:
            # QF-127: a working key is a licensed fallback only on a paid tier the operator declared
            from . import voice_licence
            tier = voice_licence.azure_tier()
            if voice_licence.licensed("azure", tier):
                return {"configured": True, "ok": True, "licensed": True, "region": region,
                        "status": f"Ready (licensed fallback · {tier.upper()} · {region})"}
            return {"configured": True, "ok": True, "licensed": False, "region": region,
                    "status": f"Ready (test runs only: {tier.upper()} has no commercial licence · {region})"}
        elif r.status_code == 401:
            return {"configured": True, "ok": False, "region": region, "status": f"❌ 401 Auth Error (invalid key or wrong region: {region})"}
        else:
            return {"configured": True, "ok": False, "region": region, "status": f"⚠️ HTTP {r.status_code} ({region})"}
    except Exception:
        return {"configured": True, "ok": False, "region": region, "status": f"⚠️ Probe failed ({region})"}


def quota_lines(voice_quota: Optional[dict]) -> List[str]:
    """Voice quota and provider fallback summary."""
    lines = []
    from .config import AZURE_SPEECH_KEY, is_configured

    has_azure = is_configured(AZURE_SPEECH_KEY)
    az = check_azure_speech() if has_azure else {"configured": False, "ok": False}

    if not voice_quota or not voice_quota.get("limit"):
        if az.get("configured"):
            lines.append(f"Azure Speech: {az['status']}")
            if not az.get("ok"):
                lines.append("🚨 <b>Voice alert:</b> Azure Speech has auth errors and ElevenLabs is unconfigured. " + _sentence(_unlicensed_consequence()))
            elif not az.get("licensed"):
                lines.append("🚨 <b>Licence alert:</b> no commercially licensed voice is set up. " + _sentence(_unlicensed_consequence()))
        return lines

    left = max(0, voice_quota["limit"] - voice_quota["used"])
    reset = ""
    if voice_quota.get("resets"):
        reset = ", resets " + show_time(int(voice_quota["resets"]), "%d %b")
    from . import voice_licence
    plan_ok, plan_basis = voice_licence.elevenlabs_licence(voice_quota)
    if not plan_ok:
        # QF-127: characters on a plan the licence table does not license are not Reels to come. No "(~N Reels)";
        # the Licence alert gives the basis and what happens to a real run.
        az_licensed = bool(az.get("ok") and az.get("licensed"))
        gate = bool(config.VOICE_REQUIRE_LICENSED)
        line = (f"ElevenLabs ({html.escape(str(voice_quota.get('tier') or 'plan not read'))}): {left:,} of "
                f"{voice_quota['limit']:,} characters left{reset}")
        if gate:
            lines.append(f"⚠️ {line}. Not used for real runs: no commercial licence on this plan.")
        else:   # the gate is off: a real run is voiced on this plan while it has characters, then by a test voice
            after = (f"runs use Azure Speech ({az.get('region')}), which has no commercial licence on its tier."
                     if az.get("ok") and not az_licensed else
                     f"runs use Azure Speech ({az.get('region')})." if az_licensed else _unlicensed_consequence())
            lines.append(f"⚠️ {line}. No commercial licence on this plan. When it runs out: {after}")
        if az.get("configured"):
            lines.append(f"Azure Speech: {az['status']}")
        alert = f"🚨 <b>Licence alert:</b> {html.escape(plan_basis)}. "
        if not gate:
            lines.append(alert + "The licence gate is off (VOICE_REQUIRE_LICENSED=false): real runs are voiced on "
                                 "this plan, and may be posted with it.")
        elif az_licensed:
            lines.append(alert + f"Real runs are voiced by Azure Speech ({az.get('region')}) instead.")
        else:
            lines.append(alert + _sentence(_unlicensed_consequence()))
        return lines
    line = (f"ElevenLabs ({html.escape(str(voice_quota.get('tier')))}): {left:,} of {voice_quota['limit']:,} "
            f"characters left (~{left // SCRIPT_CHARS} Reels){reset}")

    if left < 3 * SCRIPT_CHARS:
        if az.get("ok") and az.get("licensed"):
            lines.append(f"⚠️ {line}. Falls back to Azure Speech ({az.get('region')}) when exhausted.")
        else:
            lines.append(f"⚠️ {line}. When it runs out: " + _unlicensed_consequence())
    else:
        lines.append(line)

    if az.get("configured"):
        lines.append(f"Azure Speech: {az['status']}")
        if left < 3 * SCRIPT_CHARS and not (az.get("ok") and az.get("licensed")):
            lines.append("🚨 <b>Licence alert:</b> both ElevenLabs and Azure Speech are unavailable. " + _sentence(_unlicensed_consequence()))

    return lines


AGENT_MINUTES, AGENT_MOST = 60, 240   # how long an agent's session counts when its end is not sent


def agent_session(db: PipelineDatabase, args: str) -> str:
    """/activity agent on [minutes] and /activity agent off (rc92): an agent testing through the operator's own account
    marks its session, so Activity counts its taps apart (db.record_audit_event writes them as "agent"). It ends by
    itself, so a session left open never takes the operator's own taps for long."""
    from .db import AGENT_SESSION
    word, _, rest = args.strip().lower().partition(" ")
    if word == "off":
        db.set_setting(AGENT_SESSION, "")
        return "🤖 The agent's session has ended. Taps count as yours again."
    minutes = min(AGENT_MOST, max(1, int(rest))) if rest.strip().isdigit() else AGENT_MINUTES
    until = clock.time() + minutes * 60
    db.set_setting(AGENT_SESSION, f"{until:.0f}")
    return (f"🤖 An agent's session until {html.escape(show_time(until, '%H:%M %Z'))}. Every tap and command counts as "
            "the agent's until then.\nEnd it with <code>/activity agent off</code>.")


def agent_line(db: PipelineDatabase) -> str:
    """While an agent's session runs: until when. "" otherwise."""
    until = db.agent_until() if hasattr(db, "agent_until") else None
    ends = html.escape(show_time(until, "%H:%M %Z")) if until else ""
    return f"🤖 An agent tests here until {ends}; its taps count apart" if until else ""


AUDIT_NAMES = {"cdash": "Dashboard", "approve": "Approve", "reject": "Reject", "regen": "Regenerate",
               "cancel": "Cancel review", "rsn": "Reason", "cprog": "Refresh progress", "qrender": "Render",
               "qretry": "Try again",
               "qdoc": "Render with documentary", "qrefresh": "Refresh queue", "qbump": "Bump", "qdrop": "Drop",
               "resend": "Resend review", "requeue": "Back to the queue", "rerender": "Re-render", "postreal": "Post for real?", "promote": "Post for real",
               "cdigest": "Weekly digest", "chistory": "Review history", "chist": "Review details", "postnow": "Post now", "produce": "Produce a batch",
               "cposts": "Posting", "cpost": "Posting: one episode", "posts": "Posting", "cancelpost": "Cancel a booking", "movepost": "Next free slot / Book again",
               "retrypost": "Retry the failed platform", "retryreel": "Retry the Reel's failed platform", "fbcaptions": "Add captions on Facebook", "fbcover": "Set the Facebook cover", "ytshort": "Post the YouTube Short", "ytshortask": "Post Short now?", "retryreelask": "Retry Reel?", "retrypostask": "Retry?", "rebookask": "Book again?", "carspaceask": "Post anyway?", "carredrawask": "Redraw carousel?", "rpok": "The retry posted", "rpno": "The retry didn't post", "npqueueask": "Back to queue?", "npqueue": "Back to queue (not posted)", "rebook": "Book missing posts again", "ytthumb": "Set the YouTube thumbnail",
               "newversionask": "Make a new version?", "newversion": "Make a new version",
               "edit": "Edit text", "runstop": "Cancel run", "runstopok": "Confirm cancel",
               "unqueue": "Cancel a queued version",
               "simpub": "Simulated publish", "pubok": "It posted", "pubno": "It didn't post", "creviews": "Reviews",
               "cideas": "Topic ideas", "cdisc": "UNESCO marvels", "cprop": "Waiting ideas", "cpropose": "Research ideas",
               "cimages": "Images", "cmusic": "Music", "cstat": "Full status", "jobs": "Jobs", "jobcancel": "Cancel job",
               "uadd": "Add marvel", "uskip": "Skip marvel", "tadd": "Add idea", "tskip": "Skip idea",
               "cpause": "Pause", "cresume": "Resume", "caccounts": "Check accounts", "cov": "Cover", "covlock": "Lock cover",
               # rc84 item 5: the panels' own taps, now in the log too (review panel, notifications, progress)
               "v2.time": "Change time", "v2.timetype": "Own time", "v2.timeat": "Post it then?",
               "v2.timeok": "Book this time", "v2.timeundo": "Undo a changed time",
               "v2.ok": "Approve & post", "v2.undo": "Undo approval", "v2.off": "A label",
               "rva": "Approve & post (older button)",
               "rvr": "Reject", "rvg": "Regenerate", "rvk": "Keep it", "rvs": "Reason",
               "rvn": "Redo without a note", "rvd": "Note done", "rvu": "Undo note", "rve": "Edit text",
               "rvf": "Full caption", "rvc": "Cancel typing", "rvua": "Undo decision", "rvb": "Why it's blocked",
               "rvt": "Review tab", "rvp": "Review page", "rvi": "Review picture", "rvx": "Carousel preview",
               "rvshow": "Show review", "np": "Notifications page", "nall": "Dismiss all info",
               "nundo": "Undo dismiss all", "pstop": "Cancel run?", "pkeep": "Keep making", "pstopok": "Cancel run",
               # rc86 A4: what was typed to the review panel, by what it was for (never its words)
               "rvtw": "In my words", "rvte": "New post text", "rvtn": "Decision note"}
NOTE_VERB_NAMES = {"": "Open notification", "x": "Dismiss notification", "l": "Later?", "b": "Bring back",
                   "u": "Undo", "o": "Open in the group"}


def audit_action_name(payload: str) -> str:
    """A button's or command's plain name for the audit log ("" when unknown or already readable)."""
    if payload.startswith("/"):
        return ""
    # A screen's name comes from telegram_ui.SCREENS, the one table of names (these said "Full status" and
    # "Images", and Alerts, Audience or Help had none: review, 2026-10-25); actions keep their own.
    from .telegram_ui import SCREENS
    key = payload.partition(":")[0]
    if key == "n":   # a notification item's tap: n:<id>[:<verb>]; its other verbs are the item's own buttons
        verb = payload.split(":")[2] if payload.count(":") >= 2 else ""
        return NOTE_VERB_NAMES.get(verb, "Later" if verb.startswith("l") else "Notification part" if verb[:1] == "p"
                                   and verb[1:].isdigit() else "Notification button")
    return SCREENS[key][1] if key in SCREENS else AUDIT_NAMES.get(key, "")


def clip_words(text: str, limit: int) -> str:
    """Text cut to `limit` at a word boundary, with an ellipsis ("…(Catherine " and "resolv" were cut
    mid-word: 2026-10-23 UI review)."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:·(—-")
    return (cut or text[:limit - 1]) + "…"


def _sentence(text: str) -> str:
    """Capitalised as a sentence start ("… unconfigured. real runs stop" read as a typo)."""
    return text[:1].upper() + text[1:] if text else text


def _unlicensed_consequence() -> str:
    from . import config
    return ("real runs are held (a licensed voice is required); dry runs use the free test voice."
            if config.VOICE_REQUIRE_LICENSED else "runs use the free edge-tts voice, which is not licensed for monetized posts.")


def spend_lines(db: PipelineDatabase) -> List[str]:
    """This month's spend by what it is, against each cap."""
    from . import config
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    by_task = {r["task"]: r["cost"] for r in db.llm_spend_by_task(month)}
    light, heavy = by_task.pop("paid-fallback:light", 0.0), by_task.pop("paid-fallback:heavy", 0.0)
    lines = [f"AI on the billed key this month: light ${light:.2f} of ${config.PAID_FALLBACK_LIGHT_MONTHLY_USD:.2f}, "
             f"heavy ${heavy:.2f} of ${config.PAID_FALLBACK_HEAVY_MONTHLY_USD:.2f}"]
    claude = sum(c for task, c in by_task.items() if not task.startswith(("paid-fallback", "groq", "openai-fallback")))
    if claude or config.SCRIPT_ENGINE == "claude":
        lines.append(f"Claude this month: ${claude:.2f}" + (f" of ${CLAUDE_MONTHLY_BUDGET_USD:.2f}" if CLAUDE_MONTHLY_BUDGET_USD > 0 else ""))
    # rc-openai: the OpenAI tier against its own cap, once switched on or once it has spent
    openai = sum(c for task, c in by_task.items() if task.startswith("openai-fallback:"))
    if openai or config.OPENAI_FALLBACK:
        lines.append(f"OpenAI this month: ${openai:.2f} of ${config.OPENAI_MONTHLY_BUDGET_USD:.2f}")
    from .media_budget import AI_IMAGES
    from .run_cost import MEDIA_CAP_EXCLUDED_PROVIDERS, MEDIA_CAP_EXCLUDED_STAGES

    images = db.media_spend(month, AI_IMAGES)
    try:
        capped_media = db.media_spend(
            month,
            exclude_providers=MEDIA_CAP_EXCLUDED_PROVIDERS,
            exclude_stages=MEDIA_CAP_EXCLUDED_STAGES,
        )
    except TypeError:
        capped_media = db.media_spend(month)
    media = capped_media - images
    lines.append(f"AI motion this month: ${media:.2f} of ${MEDIA_MONTHLY_BUDGET_USD:.2f}")
    # Illustrations share the media cap with motion (QF-46): their own line, so the bill is legible.
    lines.append(f"AI images this month: ${images:.2f} (same ${MEDIA_MONTHLY_BUDGET_USD:.2f} media cap)")
    return lines


def spend_summary(db: PipelineDatabase) -> str:
    """The same spend as one dashboard line (three unmarked lines read as loose text: 2026-10-23 UI
    review). Full status keeps one line per budget."""
    parts = [re.sub(r" this month: ", " ", line).replace(" of $", "/$") for line in spend_lines(db)]
    parts = [p.replace("AI on the billed key ", "billed AI ") for p in parts]
    return "💳 This month · " + " · ".join(parts)


REACHED_REVIEW = {"pending_approval", "approved", "rejected", "regenerate", "timeout", "simulated", "published",
                  "scheduled", "publish_unknown", "publishing"}
STOPPED = ("failed", "timed_out")  # a run that ended unfinished: timed_out stopped at its deadline (QF-74)
# rc89: a run a Wikimedia hold ended before its script. It is no failure and made nothing: it is not in STOPPED, it
# stands in for no other run of its topic, and it counts no new version.
WAITED = "waiting_research"
RERENDER_HOURS = 48  # a late failure older than this is not offered on the dashboard (Render it afresh)


def _worth_resuming(run: Dict[str, Any]) -> bool:
    from .resume_points import worth_resuming
    return worth_resuming(config.OUTPUT_DIR / run["run_id"], run)


def rerenderable_runs(db: PipelineDatabase) -> list[dict[str, Any]]:
    """Every recent run, newest first, that failed after its video was made (or was rejected or sent back to
    Regenerate) and whose topic has not been made again since: one per topic, each offered Re-render or Make again.
    A run whose new version is queued is not among them; its queued item says so (U-26: only the newest was
    offered, and an older one sent back to Regenerate was in no list)."""
    from datetime import datetime, timedelta, timezone
    since = (datetime.now(timezone.utc) - timedelta(hours=RERENDER_HOURS)).isoformat()
    queued = queued_run_ids(db)
    made_since: set = set()
    tried_since: set = set()  # topics with any later run at all
    out: list[dict[str, Any]] = []
    for r in db.list_recent_runs(limit=10):
        if (r.get("updated_at") or r.get("created_at") or "") < since:
            break
        if r.get("status") == WAITED:
            continue
        if r.get("topic_id") not in made_since and r.get("run_id") not in queued and (
                (r.get("status") == "rejected" and r.get("master_video_path"))
                # sent back with Regenerate and no new version followed (production 2026-10-25)
                or (r.get("status") == "regenerate" and r.get("master_video_path") and r.get("topic_id") not in tried_since)
                or (r.get("status") in STOPPED and _worth_resuming(r)
                    and db.not_posted_choice(r["run_id"]) is None)):   # a not-posted run has its own choice
            out.append(r)
            made_since.add(r.get("topic_id"))
        if r.get("status") in REACHED_REVIEW:
            made_since.add(r.get("topic_id"))
        tried_since.add(r.get("topic_id"))
    return out


MAX_REGENERATIONS = 2             # the new versions one video may have (a chain of Regenerates)
REGENERATIONS_PREFIX = "regenerations:"   # settings row: a run's place in its chain (written by main.run_cycle)
NO_MORE_VERSIONS = "No more new versions"


def regenerations_of(db: PipelineDatabase, run_id: str | None) -> int:
    """How many new versions came before `run_id` in its chain: 0 for a first render."""
    try:
        return int(db.get_setting(REGENERATIONS_PREFIX + str(run_id)) or 0) if run_id else 0
    except (TypeError, ValueError):
        return 0


def regeneration_limit_reached(db: PipelineDatabase, run_id: str | None) -> bool:
    """Whether `run_id` is the last new version its video may have: a Regenerate decided on it makes nothing (the
    worker refuses the next one), so every place that records that decision refuses it first (rc86 A1: production,
    20 Dec, a review at the limit was consumed with "New version started")."""
    return regenerations_of(db, run_id) >= MAX_REGENERATIONS


def no_more_versions_words(approve: bool = True) -> str:
    """Why Regenerate is refused at the limit and what still works, in the review's own words. `approve`: whether
    the review offers Approve now. A version a check blocks does not (its button is "Why it's blocked"), so the
    words name only the buttons that are there (fix round 1, R9: it said "Approve it" on a blocked version)."""
    return (f"This video has had {MAX_REGENERATIONS}, the most allowed.\n"
            + ("Approve it, edit its text, or reject it." if approve else "Edit its text, or reject it."))


REGEN_STARTING_PREFIX = "regen_starting:"   # settings row: a regeneration's worker is starting it (epoch seconds)
REGEN_TAP_GRACE_SECONDS = 180    # from the tap to the worker's own start record: the worker is launched, then imports
REGEN_STARTING_SECONDS = 15 * 60  # a start record this old is a worker that died: the item is said after all


def regeneration_starting(db: PipelineDatabase, run: dict[str, Any], now: float | None = None) -> bool:
    """Whether a run sent back with Regenerate (or Make a new version) is still starting its new version, so "Regenerate
    did not start" is not said yet (rc84 item 6: the 20 s scan ran between the tap and the new run's row, and posted a
    Needs-you item that resolved itself seconds later; Hal 18 Dec, Colossi 18 Dec). Starting means: the worker's own
    start record is there (regenerate_from writes it before it waits for the reason chip, and removes it when it ends),
    or the tap was less than REGEN_TAP_GRACE_SECONDS ago (the worker is launched after the decision is acted on)."""
    if run.get("status") != "regenerate":
        return False
    now = clock.time() if now is None else now
    try:
        started = float(db.get_setting(REGEN_STARTING_PREFIX + str(run["run_id"])) or 0)
    except (TypeError, ValueError):
        started = 0.0
    if started and now - started < REGEN_STARTING_SECONDS:
        return True
    taps = [run.get("updated_at")]
    try:
        approval = db.get_approval(run["run_id"]) if hasattr(db, "get_approval") else None
    except Exception:  # noqa: BLE001 - the run's own time is still known
        approval = None
    if approval and approval.get("decision") == "regenerate":
        taps.append(approval.get("decision_timestamp"))
    for tap in taps:
        try:
            at = datetime.fromisoformat(str(tap).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        at = at if at.tzinfo else at.replace(tzinfo=UTC)
        if now - at.timestamp() < REGEN_TAP_GRACE_SECONDS:   # a tap stamped a moment ahead (another clock) counts
            return True
    return False


def rerenderable(db: PipelineDatabase) -> Optional[Dict[str, Any]]:
    """The newest of rerenderable_runs: the one Re-render on the dashboard offers."""
    runs = rerenderable_runs(db)
    return runs[0] if runs else None


BATCH_REMAINING_KEY = "produce_remaining"   # the /produce batch's episodes still to start
BATCH_STARTED_KEY = "produce_started_at"
BATCH_MAX_HOURS = 24  # a /produce batch is for now: one left over for days is dropped, not continued
BATCH_ENDED_KEY = "batch-stopped"   # its panel item (a new /produce answers it: main.reserve_batch)


def batch_expired(db) -> bool:
    """Whether the /produce batch in the settings is older than BATCH_MAX_HOURS (or has no start recorded: a
    batch from before 2026-10-28 is treated as expired)."""
    try:
        started = datetime.fromisoformat(db.get_setting(BATCH_STARTED_KEY) or "")
    except (TypeError, ValueError, AttributeError):
        return True
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    return datetime.now(UTC) - started > timedelta(hours=BATCH_MAX_HOURS)


def batch_remaining(db) -> int:
    """The /produce batch's episodes still to start: 0 once the batch has ended by its age (batch_expired), whatever
    the counter still says (rc84 item 7: an expired batch kept "produce_remaining=3", and the Queue said "Batch in
    progress · 3 more" days later)."""
    try:
        left = int(db.get_setting(BATCH_REMAINING_KEY) or 0)
    except (TypeError, ValueError, AttributeError):
        return 0
    return 0 if left > 0 and batch_expired(db) else max(0, left)


def batch_ended_notice(left: int, started_iso: str | None) -> str:
    """What an expired batch says, once: what ended, what was not started and why, with its start in the operator's
    zone (rc84 item 7: it said "Batch stopped … (or before this release)", read as something that had just failed)."""
    from .local_time import show
    began = ""
    try:
        began = show(datetime.fromisoformat(str(started_iso)), "%a %d %b %H:%M %Z") if started_iso else ""
    except (TypeError, ValueError):
        began = ""
    since = f"it began {began}" if began else "its start was not recorded"
    return (f"⏹ <b>Batch ended</b>: {left} episode{'s' if left != 1 else ''} not started. A /produce batch runs for "
            f"{BATCH_MAX_HOURS} h, and {since}. Send /produce N to make more.")


def end_expired_batch(db, notify: Callable[..., Any] | None = None) -> int:
    """Ends a /produce batch older than BATCH_MAX_HOURS: its counter goes to 0, once (compare-and-set, so two
    processes never both say it), and it is said as one Info item (key BATCH_ENDED_KEY, answered by a new /produce).
    Returns the episodes it dropped (0 when the batch is live or there is none). `notify` is the bot's; without it
    the item is written to the panel directly."""
    raw = db.get_setting(BATCH_REMAINING_KEY)
    try:
        left = int(raw or 0)
    except (TypeError, ValueError):
        left = 0
    if left <= 0 or not batch_expired(db):
        return 0
    conn_of = getattr(db, "_conn", None)
    if conn_of is None:   # a settings stand-in
        db.set_setting(BATCH_REMAINING_KEY, "0")
    else:
        with conn_of() as conn:
            if conn.execute("UPDATE settings SET value = '0' WHERE key = ? AND value = ?",
                            (BATCH_REMAINING_KEY, raw)).rowcount != 1:
                return 0   # another process ended it (and said so)
    log.info("A /produce batch older than %d h ended with %d episode(s) not started.", BATCH_MAX_HOURS, left)
    text = batch_ended_notice(left, db.get_setting(BATCH_STARTED_KEY))
    try:
        from .notifications import resolve
        resolve(db, "batch-failed")   # "The batch goes on" is no longer true (rc92)
        if notify is not None:
            notify(text, group="runs", section="info", key=BATCH_ENDED_KEY, replace=True)
        else:
            from . import notifications as notes
            notes.post(db, notes.INFO, BATCH_ENDED_KEY, "Batch ended", text.split(": ", 1)[1], emoji="⏹",
                       replace=True)
    except Exception as e:  # noqa: BLE001 - the counter is ended either way
        log.warning("The ended batch was not said: %s", e)
    return left


MANUAL_QUEUE_KEY = "manual-runs-queued"   # QF-70: manual runs waiting for the run slot (persisted)
_MANUAL_QUEUE_LOCK = threading.Lock()


def queue_manual_run(db, run: dict[str, Any]) -> int:
    """Puts a manual production run (a /produce batch's next episode, a regeneration, a re-render) behind the run in
    progress, persisted so a restart keeps it (QF-70 review 2: it found the run lock held and was dropped with a log
    line, after the operator had been told it was queued). Returns how many wait. A /produce batch's episode is
    marked "batch": its outcome moves the batch on (main.batch_step)."""
    with _MANUAL_QUEUE_LOCK:
        queued = json.loads(db.get_setting(MANUAL_QUEUE_KEY) or "[]")
        queued.append({k: run.get(k) for k in ("content_format", "extra", "resume")}
                      | ({"batch": True} if run.get("batch") else {}))
        db.set_setting(MANUAL_QUEUE_KEY, json.dumps(queued))
        return len(queued)


def startable_manual_run(db) -> dict[str, Any] | None:
    """The first queued manual run nothing holds (queue_wait_reason), left on the queue: it is taken off only once it
    has started (remove_manual_run), so a launch that fails or loses the slot keeps its place (U-26 round 2, F5). A
    batch's next episode held by the pause never blocks a version queued behind it (b1209 L3 review F3)."""
    try:
        queued = json.loads(db.get_setting(MANUAL_QUEUE_KEY) or "[]")
    except (AttributeError, TypeError, ValueError):
        return None
    return next((entry for entry in queued if not queue_wait_reason(db, entry)), None)


def remove_manual_run(db, entry: dict[str, Any]) -> bool:
    """Takes this queued run off the queue once it has started; False when it is no longer there (a second start of
    the same entry, or a Cancel that came first)."""
    with _MANUAL_QUEUE_LOCK:
        queued = json.loads(db.get_setting(MANUAL_QUEUE_KEY) or "[]")
        wanted = {k: entry.get(k) for k in ("content_format", "extra", "resume")} | {"batch": bool(entry.get("batch"))}
        for i, e in enumerate(queued):
            if {k: e.get(k) for k in wanted} | {"batch": bool(e.get("batch"))} == wanted:
                db.set_setting(MANUAL_QUEUE_KEY, json.dumps(queued[:i] + queued[i + 1:]))
                return True
        return False


RELEASE_PROBATION_SECONDS = 7 * 60   # the deployer's 3-minute check that the daemon stays up, and a slow restart


def queue_wait_reason(db, entry: dict[str, Any] | None = None) -> str | None:
    """Why the queue does not start its next run (`entry`) although the slot is free (U-26 round 2, F8): a release is
    being installed (the launcher's control/Pipeline.hold, which the deployer writes while it installs and tests a
    release, or the deployer's 3-minute check after it restarted the daemon on it, from control/release.json), or,
    for a /produce batch's next episode, paused. A Regenerate, a Re-render or a Render is the operator's own run and
    starts while paused, as /render does (item 6, 2026-12-09: run #57's Regenerate sat queued with the slot free)."""
    if (entry or {}).get("batch") and is_paused(db):
        return "paused (/resume starts it)"
    import os
    receipt = os.environ.get("RELIC_RELEASE_RECEIPT")
    if not receipt:
        return None
    path = Path(receipt)
    if (path.parent / "Pipeline.hold").exists():
        return "an update is being installed"
    try:
        done = json.loads(path.read_text(encoding="utf-8-sig"))
        at = datetime.fromisoformat(str(done.get("at")))
        at = at if at.tzinfo else at.replace(tzinfo=UTC)
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    if done.get("outcome") == "deployed" and (datetime.now(UTC) - at).total_seconds() < RELEASE_PROBATION_SECONDS:
        return "an update is being installed"
    return None


def queued_wait_text(db, run_id: str) -> str:
    """When a queued version starts, said one way in its reply and its item (F4): after the current run (or that
    run's review, when its worker waits on one) and the versions queued before it; and why it waits, if it does."""
    ids = queued_run_ids(db)
    ahead = ids.index(run_id) if run_id in ids else len(ids)
    current = "the current run"
    if not (db.get_active_progress() if hasattr(db, "get_active_progress") else None):
        try:   # a worker that holds the slot while it waits on its review (its owner record is set)
            for p in db.list_pending_approvals():
                if db.get_setting("run_owner:" + p["run_id"]):
                    current = f"the review of {db.run_label(p['run_id'])}"
                    break
        except (AttributeError, TypeError, KeyError):
            pass
    text = f"Starts after {current}" + (f" and {ahead} queued" if ahead else "") + "."
    reason = queue_wait_reason(db)
    return text + (f" Waiting: {reason}." if reason else "")


def queued_run_id(entry: dict[str, Any]) -> str | None:
    """The run a queued manual run makes again (Re-render resumes it, Regenerate or Make again starts from it)."""
    extra = list(entry.get("extra") or [])
    if "--regenerate-from" in extra[:-1]:
        return extra[extra.index("--regenerate-from") + 1]
    return entry.get("resume") or None


def queued_run_ids(db) -> list[str]:
    """The runs whose new version or re-render waits for the run slot, in the order they start (U-26)."""
    try:
        queued = json.loads(db.get_setting(MANUAL_QUEUE_KEY) or "[]")
    except (AttributeError, TypeError, ValueError):
        return []
    return [r for r in (queued_run_id(e) for e in queued) if r]


def unqueue_run(db, run_id: str) -> bool:
    """Takes a run's queued new version or re-render off the queue (its item's Cancel); False when none waited."""
    with _MANUAL_QUEUE_LOCK:
        queued = json.loads(db.get_setting(MANUAL_QUEUE_KEY) or "[]")
        kept = [e for e in queued if queued_run_id(e) != run_id]
        if len(kept) == len(queued):
            return False
        db.set_setting(MANUAL_QUEUE_KEY, json.dumps(kept))
        return True


def health_line(db: PipelineDatabase, days: int = 7) -> str:
    """How the system has been doing, on one dashboard line: runs, how many reached review, failures,
    the median length of finished runs, and what the post-run self-audit found (src/card_ledger.py).
    The operator had to ask for every one of these (2026-10-24)."""
    import statistics
    from . import card_ledger, improve
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    runs = [r for r in db.list_recent_runs(limit=80) if (r.get("created_at") or "") >= since]
    reached = sum(1 for r in runs if r.get("status") in REACHED_REVIEW)
    failed = sum(1 for r in runs if r.get("status") in STOPPED)
    waited = sum(1 for r in runs if r.get("status") == WAITED)
    lengths = []
    unreadable = 0
    for r in runs:
        try:
            timings = json.loads((config.OUTPUT_DIR / r["run_id"] / "timings.json").read_text(encoding="utf-8"))
        except FileNotFoundError:  # A run can stop before it records a stage.
            continue
        except (OSError, ValueError, RecursionError):
            unreadable += 1
            continue
        seconds, damaged = card_ledger.run_timing(timings)
        unreadable += damaged
        if seconds is not None:
            lengths.append(seconds / 60)
    text = f"🩺 Last {days} days · {len(runs)} run(s) · {reached} reached review · {failed} failed" + (
        f" · {waited} waited for Wikimedia" if waited else "")
    if lengths:
        text += f" · median {statistics.median(lengths):.0f} min"
    if unreadable:
        text += f" · Timing data unreadable in {unreadable} run{'s' if unreadable != 1 else ''}"
    # a run waiting for review has not ended: its checks are recorded once the review is decided (the Reel's
    # _produce_and_publish includes the wait), so it was counted "not recorded" while it waited (batch 2026-12-09)
    ended = [r["run_id"] for r in runs if r.get("status") not in (
        "producing", "queued", "pending_approval", WAITED)]
    return text + " · " + card_checks_line(improve.audit_totals(db, ended, since), lambda r: f"#{db.run_key(r)}")


def card_checks_line(totals: dict[str, Any] | None, name: Callable[[str], str] | None = None) -> str:
    """QF-208: the window's card checks from their stored records, each state said as itself: findings filed,
    runs checked, runs with no card evidence, checks unavailable, runs ended before checks were recorded. Never
    "clean" for missing or unreadable evidence."""
    if totals is None:
        return "card checks unavailable"
    n, checked = totals["findings"], totals["checked"]
    if n:
        parts = [f"card checks: {n} finding{'s' if n != 1 else ''} filed"]
        if checked:
            parts.append(f"{checked} run{'s' if checked != 1 else ''} checked")
    elif checked:
        parts = [f"card checks: 0 findings in {checked} checked run{'s' if checked != 1 else ''}"]
    else:   # nothing checked: the first state there is, never "clean"
        parts = ["card checks"]
    if totals["unavailable"]:
        parts.append(f"unavailable in {totals['unavailable']}")
    if totals["no_cards"]:
        parts.append(f"{totals['no_cards']} without cards")
    if totals["not_recorded"]:
        # batch 2026-12-09: a bare "3 not recorded" did not say which runs (to open them in Recent runs)
        runs = totals.get("not_recorded_runs") or []
        named = ", ".join(name(r) for r in runs[:4]) + (", …" if len(runs) > 4 else "") if name and runs else ""
        parts.append(f"{totals['not_recorded']} not recorded" + (f" ({named})" if named else ""))
    if totals.get("legacy"):
        parts.append(f"{totals['legacy']} filed before checks were stored")
    if parts == ["card checks"]:
        return "card checks: no runs ended"
    if len(parts) == 1:
        return parts[0]
    return parts[0] + (": " if parts[0] == "card checks" else " · ") + " · ".join(parts[1:])


# credits.json path -> (mtime, ready, startable): ready by pool_ready; startable also when a run's start would make it
# ready (asset_pipeline.pool_readiness "pending": its unchecked photos are screened first)
_READY_CACHE: Dict[str, Tuple[float, bool, bool]] = {}
_SEEN: dict[str, tuple[float, topic_intake.Intake]] = {}   # the same sets' pictures as the intake gate judges them
# QF-115: the sets not counted yet are counted in the background; a dashboard waits for them only
# DASHBOARD_POOL_COUNT_WAIT_SECONDS and otherwise says it is counting, then is drawn again (when_pools_counted).
COUNTING_POOLS = "counting photo sets…"
_count_lock = threading.Condition()
_count_pending: dict[str, tuple[dict[str, Any], Path | None]] = {}   # credits path -> (topic, assets_dir) to count
_counter: threading.Thread | None = None
_count_listener: Callable[[], None] | None = None   # the process's bot (when_pools_counted)
_count_shown = False   # a caller was told "counting": the listeners are called once the count is done


def _ready_key(t: dict[str, Any], assets_dir: Path | None = None) -> tuple[str, float]:
    # this host's copy (QF-111)
    credits = host_state.current(Path(assets_dir or ASSETS_DIR) / t["id"] / "credits.json")
    return str(credits), (credits.stat().st_mtime if credits.is_file() else -1.0)


def _counted(t: dict[str, Any], assets_dir: Path | None = None, startable: bool = False) -> bool | None:
    """The set's answer (ready, or with `startable` ready or pending) when it is known for its credits.json as it is
    now, else None."""
    try:
        key, stamp = _ready_key(t, assets_dir)
    except (OSError, KeyError):
        return False
    cached = _READY_CACHE.get(key)
    return cached[2 if startable else 1] if cached is not None and cached[0] == stamp else None


def _count(t: dict[str, Any], assets_dir: Path | None = None) -> bool:
    key, stamp = _ready_key(t, assets_dir)
    seen = topic_intake.pictures(t["id"], assets_dir)
    _SEEN[key] = (stamp, seen)
    cached = _READY_CACHE[key] = (stamp, seen.ready and not seen.pending, seen.ready)
    return cached[1]


def _count_in_background() -> None:
    """The counter thread: the sets asked for, one at a time; a set that cannot be read counts as not ready."""
    global _counter, _count_shown
    done = False
    try:
        while True:
            with _count_lock:
                if not _count_pending:
                    _counter = None
                    shown, _count_shown = _count_shown, False
                    _count_lock.notify_all()
                    done = True
                    break
                t, where = _count_pending.pop(next(iter(_count_pending)))
            try:
                _count(t, where)
            except Exception as e:  # noqa: BLE001 - the dashboard shows the set as not ready, as ready_pools always did
                log.debug("Photo set %s not counted: %s", t.get("id"), e)
                try:
                    key, stamp = _ready_key(t, where)
                    _READY_CACHE[key] = (stamp, False, False)
                except (OSError, KeyError):
                    pass
            with _count_lock:
                _count_lock.notify_all()
    finally:
        if not done:   # the thread died: the next ask starts a counter again, never "counting" until a restart (N3)
            with _count_lock:
                _counter = None
                _count_lock.notify_all()
    listener = _count_listener
    if shown and listener is not None:
        try:
            listener()
        except Exception as e:  # noqa: BLE001 - the next dashboard draw counts them
            log.warning("Could not draw the counted photo sets: %s", e)


def when_pools_counted(listener: Callable[[], None] | None) -> None:
    """`listener` (one a process: its bot's) is called in the counter's thread each time a count a caller was told
    about has finished: the bot draws its dashboard again with the number."""
    global _count_listener
    _count_listener = listener


def ready_pools(db: PipelineDatabase, topics: List[Dict[str, Any]], wait: float | None = None,
                assets_dir: Path | None = None) -> int | None:
    """Queued topics whose photo pool passes the same readiness rule production uses. Each set's answer is
    kept until its credits.json changes: the dashboard read and parsed every set on every tap (2026-10-25).
    `wait` None counts the sets not known yet here and now. With a number of seconds they are counted in the
    background (QF-115: a restart's first dashboard waited minutes on every pool's photo hashes); None is returned
    when they are not all counted within it, and the when_pools_counted listener is called once they are.
    A process with no listener (a run's worker, a command) cannot draw again once they are counted, so a wait
    there counts them in place: its dashboard never says "counting" (QF-115 round 2). wait=0 never blocks (the
    renderer's notice conditions keep their item as it is meanwhile)."""
    global _counter, _count_shown
    if wait is None or (wait > 0 and _count_listener is None):
        n = 0
        for t in topics:
            try:
                known = _counted(t, assets_dir)
                n += known if known is not None else _count(t, assets_dir)
            except Exception:
                pass
        return n
    missing = [t for t in topics if _counted(t, assets_dir) is None]

    def ask(topics_):
        for t in topics_:
            try:
                _count_pending[_ready_key(t, assets_dir)[0]] = (t, assets_dir)
            except (OSError, KeyError):
                pass
    if missing:
        deadline = clock.monotonic() + max(0.0, wait)
        with _count_lock:
            ask(missing)
            while True:
                missing = [t for t in missing if _counted(t, assets_dir) is None]
                if not missing:
                    break
                if _counter is None:   # (again when a credits.json changed while it was counted)
                    ask(missing)
                    _counter = threading.Thread(target=_count_in_background, name="photo-set-count", daemon=True)
                    _counter.start()
                left = deadline - clock.monotonic()
                if left <= 0:
                    _count_shown = True
                    return None
                _count_lock.wait(left)
    return sum(bool(_counted(t, assets_dir)) for t in topics)


def intakes(db: PipelineDatabase, topics: list[dict[str, Any]], wait: float | None = None,
            assets_dir: Path | None = None) -> dict[str, topic_intake.Intake] | None:
    """{topic id: whether it is in the queue, or what it waits for} (topic_intake.state) from the sets the screens
    keep counted; None while they are still being counted (ready_pools)."""
    if ready_pools(db, topics, wait=wait, assets_dir=assets_dir) is None:
        return None
    out = {}
    for t in topics:
        try:
            key, stamp = _ready_key(t, assets_dir)
            kept = _SEEN.get(key)
        except OSError:
            kept, stamp = None, -1.0
        out[t["id"]] = topic_intake.state(t, assets_dir, seen=kept[1] if kept and kept[0] == stamp else None)
    return out


def known_intakes(db: PipelineDatabase, topics: list[dict[str, Any]],
                  assets_dir: Path | None = None) -> dict[str, topic_intake.Intake]:
    """intakes() when every set is counted already, else {}: never counts, never waits."""
    if any(_counted(t, assets_dir) is None for t in topics):
        return {}
    return intakes(db, topics, wait=0, assets_dir=assets_dir) or {}


def next_topic(db: PipelineDatabase, assets_dir: Path | None = None) -> dict[str, Any]:
    """The topic the next episode is chosen from first, as run_cycle orders them (topic_intake.in_order), once the
    sets are counted; before that production's own order. Raises QueueEmpty as ranked_topics does."""
    first = db.get_next_topic()
    known = known_intakes(db, ranked := db.ranked_topics(), assets_dir)
    return topic_intake.in_order([first] + [t for t in ranked if t["id"] != first["id"]], known)[0] if known else first


def queue_counts(states: dict[str, topic_intake.Intake] | None) -> str:
    """'1 ready · 18 waiting', the one count of the queue every screen gives."""
    if states is None:
        return COUNTING_POOLS
    ready = sum(s.ready for s in states.values())
    return f"{ready} ready · {len(states) - ready} waiting"


def intake_note(db: PipelineDatabase, topic_id: str, assets_dir: Path | None = None) -> str:
    """What a topic just added or put back waits for, in one sentence, or "" when it is in the queue."""
    s = topic_intake.state(db.get_topic_by_id(topic_id) or {"id": topic_id}, assets_dir)
    return "" if s.ready else f"⏳ It waits: {html.escape(s.why[:1].lower() + s.why[1:])}. It joins the queue by itself."


def render_offer(db: PipelineDatabase, assets_dir: Path | None = None) -> tuple[dict[str, Any] | None, bool]:
    """(the topic a one-tap Render offers, whether a set ahead of it is still being counted). The topic is the first
    in production order whose photo set a run can start on: ready now, or approved with unchecked photos that the
    run's start screens and that could make it ready (asset_pipeline.pool_readiness "pending", as ensure_pool settles
    it; the queue's "🟢 Ready to render" label). None when no set is, or the queue is empty. The next topic by rank was
    offered whatever its photos (production 2026-12-17: "Render #29 now" for a topic without a photo set while #25
    was the only ready one; the run did not start).
    Sets are known from the count the dashboard keeps (ready_pools, QF-115): one not counted yet is counted in the
    background in a bot process, never here, and a set ahead of any known one that is still being counted gives
    (None, True): the screen says it is counting and is drawn again once the count is done."""
    from .db import QueueEmpty
    try:
        ranked = db.ranked_topics()
    except (QueueEmpty, IndexError):
        return None, False
    ranked = topic_intake.in_order(ranked, known_intakes(db, ranked, assets_dir))   # rc92: the queue's own first
    for i, t in enumerate(ranked):
        try:
            known = _counted(t, assets_dir, startable=True)
            if known is None:
                rest = [x for x in ranked[i:] if _counted(x, assets_dir) is None]
                if ready_pools(db, rest, wait=count_wait(), assets_dir=assets_dir) is None:
                    return None, True
                known = _counted(t, assets_dir, startable=True)
            if known:
                return t, False
        except Exception as e:  # noqa: BLE001 - a set that cannot be read is not ready, as ready_pools counts it
            log.debug("Photo set %s not counted: %s", t.get("id"), e)
    return None, False


def offer_day(offer: dict[str, Any]) -> str:
    """The planned day an offered topic is still kept for ("22 Feb"), said before one tap makes it early, or ""."""
    day = anniversaries.kept_for(offer)
    return f"{day.day} {anniversaries.MONTHS[day.month - 1][:3]}" if day else ""


def offer_button(offer: dict[str, Any], number: int | None, words: str) -> dict[str, str]:
    """The one-tap Render of an offered topic; `words`: "⚡ Render" or "🎬 Make"."""
    day, what = offer_day(offer), f"{words} #{number}" if number else words
    return {"text": f"{what} · for {day}" if day else f"{what} now",
            "callback_data": f"qrender:{topic_ref(offer['id'])}"}


def offer_line(offer: dict[str, Any], serial: int | None, assets_dir: Path | None = None) -> str:
    """The screens' line for a Render offer that is not the next topic, or is kept for its day, saying when its new
    photos are checked first (a "pending" set, as the queue's label)."""
    first = "" if _counted(offer, assets_dir) else " · its new photos get their check first"
    first += f" · planned for {day}: Render now makes it early" if (day := offer_day(offer)) else ""
    return f"⚡ Ready to render: <b>{f'{serial}. ' if serial else ''}{html.escape(offer['title'])}</b>{first}"


def counting() -> bool:
    """Whether photo sets are being counted in the background now."""
    return _counter is not None


def count_wait() -> float:
    """How long a dashboard waits for the photo sets to be counted (DASHBOARD_POOL_COUNT_WAIT_SECONDS)."""
    return config.DASHBOARD_POOL_COUNT_WAIT_SECONDS


DASHBOARD_HEADING = "🏛️ <b><u>RELIC &amp; RIDDLE</u></b>"   # the dashboard's first line (a screen may lead with a note)


# The dashboard's line for the run being made, and how the renderer reads it back (D-18: the line said "step 1 of 5"
# through steps 2-5 and after the run ended; telegram_bot.draw_reviews_dashboard now draws home again when it differs).
MAKING_RE = re.compile(r"^⏳ (?:Making|Last recorded run \(worker not active/verified\)): (.*) · step (\d+) of (\d+)$",
                       re.MULTILINE)


def making_line(db, active: dict) -> str:
    """'⏳ Making: <run label> · step N of M' for get_active_progress's record (the label says when its worker is
    not verified)."""
    label = "Making" if active.get("worker_state") == "running" else "Last recorded run (worker not active/verified)"
    return (f"⏳ {label}: {html.escape(db.run_label(active['run_id']))} · step {active.get('step', 1)} of "
            f"{active.get('total_steps', 5)}")


def queue_line(states: dict[str, topic_intake.Intake] | None, holds: dict[str, str]) -> str:
    """The dashboard's queue line (queue_counts); while the photo sets are being counted, it says so (QF-115). The
    ready ones production will not pick now (db.topic_holds) are said, so "3 ready" never stands beside "No topic has
    its photos ready to render" (r5, 2026-12-19)."""
    held = sum(s.ready and t in holds for t, s in (states or {}).items())
    return f"📋 Queue: {queue_counts(states)}" + (f" ({held} held: Queue says why)" if held else "")


LOW_QUEUE_KEY = "cond:low-queue"   # the item's key (notice_conditions.PREFIX + "low-queue")


def low_queue(db: PipelineDatabase, states: dict[str, topic_intake.Intake] | None, holds: dict[str, str]) -> str:
    """The warning that the queue runs empty, from LOW_QUEUE ready topics down, and once said until LOW_QUEUE_OVER are
    ready; "" above that, when none is queued, or while the sets are still being counted."""
    ready = [t for t, s in (states or {}).items() if s.ready]
    if not states or len(ready) >= topic_intake.LOW_QUEUE_OVER:
        return ""
    if len(ready) > topic_intake.LOW_QUEUE:
        from .notifications import has_open
        if not has_open(db, LOW_QUEUE_KEY):
            return ""
    held = sum(t in holds for t in ready)
    head = ("No topic is ready to be made" if not ready else "Only 1 topic is ready to be made" if len(ready) == 1 else
            f"Only {len(ready)} topics are ready to be made")
    return head + (f" ({held} held: Queue says why)" if held else "") + "."


def held_ready(db: PipelineDatabase, topics: list[dict[str, Any]], holds: dict[str, str],
               assets_dir: Path | None = None, startable: bool = True) -> int:
    """How many of `topics` have a photo set a run could start on (the queue's "🟢 Ready to render"; ready only
    without `startable`, as ready_pools counts) yet are held (db.topic_holds): counted from the sets already
    counted, never waiting on a count."""
    n = 0
    for t in topics:
        if t["id"] in holds:
            try:
                n += bool(_counted(t, assets_dir, startable=startable))
            except Exception:  # noqa: BLE001 - a set that cannot be read is not ready, as ready_pools counts it
                pass
    return n


def make_now_buttons(db: PipelineDatabase) -> list[dict[str, str]]:
    """What "No video today" offers: the topic a run can start on now (render_offer), and the Queue."""
    try:
        offer = render_offer(db)[0] or {}
        number = next((i for i, t in enumerate(db.list_all_topics(), 1) if t["id"] == offer.get("id")), 0)
    except Exception as e:  # noqa: BLE001 - said without the button
        log.debug("No topic to offer: %s", e)
        offer, number = {}, 0
    return ([offer_button(offer, number, "🎬 Make")] if number else []) + [
        {"text": "📋 Queue", "callback_data": "qrefresh:"}]


def no_offer_words(held: int) -> str:
    """Why there is no one-tap Render: no topic production can pick has a ready photo set; with `held` ready ones
    held (an undecided or timed-out review, an outage, an editorial hold or sensitive spacing), that they are."""
    if not held:
        return "No topic has its photos ready to render"
    return (f"No topic production can pick has its photos ready to render: {held} with photos ready "
            f"{'is' if held == 1 else 'are'} held (Queue says why)")


DIGEST_DAY = "sun"   # the daemon's weekly digest job (main: CronTrigger day_of_week), at HEARTBEAT_TIME in TIMEZONE
_DAY_NAMES = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday",
              "sat": "Saturday", "sun": "Sunday"}


def digest_due_words(next_run: Optional[str]) -> str:
    """When the next weekly digest is made, from the scheduler's own day, time and zone (QF-221: an empty Digest
    promised Monday for a Sunday job); a process with no scheduler makes none."""
    if next_run == ON_DEMAND:
        return "Digests are made by the daemon's weekly schedule; this bot runs on demand, so it makes none."
    from .local_time import zone_label
    return (f"The next is made on {_DAY_NAMES[DIGEST_DAY]} at {html.escape(config.HEARTBEAT_TIME)} "
            f"{html.escape(zone_label())}.")


ON_DEMAND = "on demand"   # next_run of a process with no scheduler (the bot supervisor): runs start only when asked


def schedule_state(db: PipelineDatabase, next_run: Optional[str]) -> tuple[str, str]:
    """(the schedule's line, the next run's words) as they are (QF-221): a paused schedule gives no next run, and a
    process with no scheduler is "On demand", never "Schedule active" beside "no scheduled runs"."""
    if next_run == ON_DEMAND:
        return "▶️ On demand · no schedule in this process", "on demand (Render or /produce)"
    if is_paused(db):
        return "⏸ Schedule paused", "none while paused"
    return "▶️ Schedule active", next_run or "not scheduled"


def reviews_waiting(db: PipelineDatabase) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(pending, timed_out): every review waiting for your decision, the one count the dashboard's 🎬 Reviews (N), the
    Reviews screen and Status share (D-03: Status said "Waiting for your review: 0" beside "Reviews (1)"). A review
    whose window passed (timed out, QF-70) still waits for Resend or Reject; the two lists never share a run."""
    pending = db.list_pending_approvals()
    timed_out = db.timed_out_reviews() if hasattr(db, "timed_out_reviews") else []
    return pending, timed_out


def reviews_waiting_count(db: PipelineDatabase) -> int:
    """len(pending) + len(timed_out) of reviews_waiting, counted by the same queries (db.count_reviews_waiting) without
    reading a script: the renderer's D-13 check asks it every few seconds while home is shown."""
    count = getattr(db, "count_reviews_waiting", None)
    if callable(count):
        return int(count())
    pending, timed_out = reviews_waiting(db)
    return len(pending) + len(timed_out)


# The message rules (message_table) whose open message is something wrong; 1 to 3 wait for a decision, 9 is today's line
WRONG_RULES = frozenset({4, 5, 6, 7, 8, 10, 11, 12, 18})
WRONG_SHOWN = 6


def wrong_lines(db: PipelineDatabase, now: float | None = None) -> list[str]:
    """What is wrong now, one line each (HTML), the most urgent first (rc92: it stands first on Status): paused or no
    video today, then what the pages below say of sign-ins, services, the voice licence and backups, then the open
    messages about a fault. Empty: all in order."""
    from . import accounts, backup_health, message_table, provider_status
    from . import notifications as notes
    out = [today.not_in_order(db, now)]
    out += ["⚠️ " + html.escape(p) for p in accounts.cached(db).get("problems") or []]
    out += provider_status.dashboard_lines() + voice_gate_lines(db) + [backup_health.dashboard_line() or ""]
    said = ("cond:accounts", "accounts", "cond:providers", "voice-gate-off", "backups")
    if config.TELEGRAM_CLEAN_CHAT:
        for item in notes.shown_items(db):
            kind = message_table.find(item["dedupe_key"])
            wrong = (kind.rule in WRONG_RULES and (item["section"] == notes.NEEDS or kind.where == message_table.WAITS)
                     if kind else item["section"] == notes.NEEDS)
            if wrong and item["dedupe_key"] not in said:
                about = f" · {html.escape(item['subject'])}" if item.get("subject") else ""
                out.append(f"{html.escape(item.get('emoji') or '⚠️')} <b>{html.escape(item['title'])}</b>{about}")
        if notes.checks(db) == "failed":
            out.append("⚠️ Some checks could not run, so something may be missing here")
    return [x for x in out if x]


def status_text(db: PipelineDatabase, next_run: Optional[str], voice_quota: Optional[dict] = None) -> str:
    e = html.escape
    state, upcoming = schedule_state(db, next_run)
    wrong = wrong_lines(db)
    lines = ["📊 <b>Status</b>"]
    if wrong:
        need = "thing needs" if len(wrong) == 1 else "things need"
        lines += [f"<b>{len(wrong)} {need} a look</b>", *wrong[:WRONG_SHOWN]]
        lines += [f"<i>…and {len(wrong) - WRONG_SHOWN} more on the pinned card</i>"] if len(wrong) > WRONG_SHOWN else []
    else:
        lines.append("✅ All in order")
    lines += [x for x in (today.line(db) if not today.not_in_order(db) else "", agent_line(db)) if x]
    lines += ["", state, "", "<b>Production</b>", f"• Next run: {e(upcoming)}"]
    try:
        nxt = next_topic(db)
        if nxt:
            serial = {t["id"]: i for i, t in enumerate(db.list_all_topics(), 1)}.get(nxt["id"], 1)
            lines.append(f"• Next topic: <b>{serial}. {e(nxt['title'])}</b>")
    except Exception:
        pass
    pending, timed_out = reviews_waiting(db)
    waiting = [(p, "") for p in pending] + [(r, " · timed out") for r in timed_out]
    lines.append(f"• Waiting for your review: {len(waiting)}")
    from .review_evidence import MADE_BEFORE_NOTE, made_before_release
    for p, note in waiting[:3]:
        # r5: a card an earlier release wrote says so here too, as its card does
        stale = f" · {MADE_BEFORE_NOTE}" if made_before_release(db, p["run_id"]) else ""
        lines.append(f"   ◦ {e(db.run_label(p['run_id']))}{note}{stale}")
    if len(waiting) > 3:  # every capped list says so (review, 2026-10-25: 6 waiting, 3 listed)
        lines.append(f"   <i>…and {len(waiting) - 3} more in Reviews</i>")
    upcoming = db.list_scheduled_posts(("pending", "waiting", "posting"))   # QF-69b: an upload in flight still counts
    if upcoming:
        from .posting_view import carousel_outlook, carousel_slot_words, spacing_wait, spacing_words
        outlook = carousel_outlook(db)   # QF-73: the one plan Posting and the daemon's alerts use
        plan = outlook["plan"]
        names = {"reel": "Reel", "carousel": "Carousel"}
        lines.append("• Upcoming posts:")
        for p in upcoming[:6]:
            slot = plan.get(p["id"]) if not p["due_at"] else None   # a carousel's real slot, as Posting shows it
            wait = spacing_wait(db, p, outlook=outlook) if not p["due_at"] else None   # QF-73: a wait says so
            when = "posting now" if p["status"] == "posting" else _when(p["due_at"], ahead=False) if p["due_at"] else (
                spacing_words(wait, slot) if wait else carousel_slot_words(slot) if slot else "after its Reel")
            lines.append(f"   ◦ {names.get(p['kind'], p['kind'])} {e(when)} — {e(db.run_label(p['run_id']))}")
        if len(upcoming) > 6:
            lines.append(f"   <i>…and {len(upcoming) - 6} more in Posting</i>")
    from .posting_view import facebook_days_line
    facebook_days = facebook_days_line()   # only while FACEBOOK_CAROUSEL_DAYS narrows Facebook or was set aside
    if facebook_days:
        lines.append("• " + e(facebook_days))

    icons = {"failed": "❌", "simulated": "🧪", "published": "✅", "pending_approval": "🎬", "producing": "⏳",
             "rejected": "✖", "approved": "👍", "scheduled": "🗓", "cancelled": "⏹", "regenerate": "🔄",
             "timeout": "⌛", "publish_unknown": "⚠️", "timed_out": "⏱", WAITED: "⏳"}  # every status an icon (Regenerated had a bare bullet)
    recent = db.list_recent_runs(5)
    lines += ["", "<b>Recent runs</b>"]
    for r in recent:
        # the icon reads the state the word says (r5 review F6: 🎬 beside "Review timed out"): a timed-out review's ⌛,
        # a decision not carried out yet its decision's icon, a review not delivered yet a review's
        state = run_state(db, r)
        word = run_state_word(db, r, state)
        icon = icons.get("pending_approval" if state == UNDELIVERED else state.removeprefix("decided:"), "•")
        lines.append(f"{icon} {e(word[:1].upper() + word[1:])} · {e(db.run_label(r['run_id']))}")
    if not recent:
        lines.append("None yet.")

    topics = db.list_all_topics()
    published = sum(1 for t in topics if t.get("times_published", 0) > 0)
    queued = intakes(db, [t for t in topics if t.get("status") == "queued"], wait=count_wait())
    lines += ["", f"<b>Topics</b> · {queue_counts(queued)} · {published} published · {len(topics)} total"]

    lines += ["", "<b>Budgets and voices this month</b>"]
    lines += [f"• {line.replace(' this month', '')}"
              for line in spend_lines(db) + quota_lines(voice_quota) + voice_gate_lines(db)]

    from . import accounts
    lines += ["", "<b>Accounts and issues</b>", "• " + accounts.status_line(db).replace("Publishing accounts: ", "Publishing: ")]
    try:
        from . import improve
        improve.sync_issue_files(db)
        still_open, fixed = len(db.list_open_issues()), db.count_issues("fixed")
        lines.append(f"• Issues: ⚠️ {still_open} open (see /improve)" + (f" · {fixed} fixed" if fixed else "") if still_open
                     else "• Issues: ✅ none open" + (f" · {fixed} fixed" if fixed else ""))
    except Exception as exc:
        log.debug("Issue counts unavailable: %s", exc)
    from . import backup_health
    if backup_health.monitored():  # last snapshot / last drill / hourly copy, from the backup worker's receipt (QF-72)
        lines += backup_health.status_lines()
    return "\n".join(lines)


LAST_REVIEW_KEY = "last_review_outcome"
LAST_REVIEW_HOURS = 12


def last_review_outcome(db: PipelineDatabase) -> Optional[str]:
    """The latest decided review's receipt (HTML), for the dashboard, for LAST_REVIEW_HOURS."""
    try:
        record = json.loads(db.get_setting(LAST_REVIEW_KEY) or "{}")
    except ValueError:
        return None
    if not record.get("text") or clock.time() - float(record.get("at") or 0) > LAST_REVIEW_HOURS * 3600:
        return None
    return f"🧾 <b>Last review</b> · {record['text']}"


HISTORY_BLOCKED = {"rejected", "failed", "cancelled", "timed_out"}   # timed_out: stopped at its deadline (QF-194)
HISTORY_APPROVED = {"approved", "simulated", "published"}
HELD_STATUSES = {"approved", "simulated"}   # History's held group: finished, not posted, its own gate failed (QF-156)
HISTORY_BUTTON = {"text": "📚 Review history", "callback_data": "chistory:"}


def _read_run_json(run_id: str, name: str):
    """A run's JSON record (an object), or None when it is missing, unreadable or of another shape."""
    try:
        value = json.loads((config.OUTPUT_DIR / run_id / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _run_findings(db: PipelineDatabase, r: Dict[str, Any]) -> List[str]:
    """Why a run was blocked, in words: your reason, then the release gate's own lines, else the error."""
    from . import improve
    from .release import release_problems
    out: List[str] = []
    from .asset_names import naming_for, operator_text, topic_dir_of
    if r.get("status") == "timed_out" and r.get("error"):   # its deadline is why it stopped, whatever its gate said
        out.append(clip_words(operator_text(str(r["error"]), topic_dir_of(r.get("topic_id"))), 240))
    fb = improve.operator_feedback(db, r["run_id"]) or {}
    if fb.get("reason") or fb.get("text"):
        # "Other" is the button that asks for your words: your words say it, not the button's name
        reason = None if fb.get("text") and str(fb.get("reason") or "").lower() == "other" else fb.get("reason")
        out.append("your reason: " + " · ".join(x for x in (reason, fb.get("text")) if x))
    report = _read_run_json(r["run_id"], "release_report.json")
    # UI-01h: in a failed run's words; this screen offers Make again or names the queue, never Edit or a re-send
    from .hold_advice import FAILED, for_surface
    with naming_for(topic_dir_of(r.get("topic_id"))):   # its photos by their sheet numbers, never a file (r5 item 6)
        if report:
            out += release_problems(report, dry_run=True, surface=FAILED)[:4]
        if not out and r.get("error"):   # at a word, never mid-word
            out.append(clip_words(operator_text(current_names(for_surface(str(r["error"]), FAILED))), 240))
    return out or ["no reason recorded"]


# The commands older records name, in their current form (a reason stored before 2026-10-25 said "/keep")
_RETIRED_NAMES = [("keep", "/photos N keep"), ("unkeep", "/photos N unkeep"), ("drop", "/photos N drop"),
                  ("review", "/photos N review"), ("fetchimages", "/photos N fetch"), ("images?", "/photos"),
                  ("requeue", "/queue requeue"), ("bump", "/queue bump"), ("undo", "/queue undo"),
                  ("propose", "/ideas research"), ("run", "/render")]   # the old name, after its slash


def failed_heading(db, run_id: str) -> str:
    """A failed run's heading: a dry run is a test (a development test read "Production failed": 2026-10-27)."""
    return "Test run failed" if db.get_setting("run_mode:" + run_id) == "dry_run" else "Production failed"


def topic_disposition(db, run_id: str) -> str:
    """Where a run's topic stands now, read from its committed row (QF-194: a cancelled or failed run said "the
    topic is back in the queue" while its topic was set aside); "" when the topic cannot be read. "Restore it from
    Queue" only for a status Queue lists under Can be restored (db.SET_ASIDE_STATUSES)."""
    from .db import SET_ASIDE_STATUSES
    run = db.get_run(run_id) or {}
    try:
        status = (db.get_topic_by_id(run.get("topic_id") or "") or {}).get("status")
    except (AttributeError, sqlite3.Error):
        status = None
    if not status:
        return ""
    if status == "queued":
        return "The topic is back in the queue."
    if status == "published":
        return "The topic stays published."
    if status == "scheduled":
        return "The topic is held by its booking: see Posting."
    if status in ("in_production", "publishing", "publish_unknown", "approved"):
        return "The topic is held by another run of it."
    if status in SET_ASIDE_STATUSES:
        return "The topic is set aside: restore it from Queue."
    return "Open Queue to see where its topic stands."


def disposition_actions(db, run_id: str) -> list[dict[str, str]]:
    """The button topic_disposition's words name: Posting for a booked topic, Queue for one to restore."""
    words = topic_disposition(db, run_id)
    return ([{"text": "🗓️ Posting", "callback_data": "cposts:"}] if "see Posting" in words else
            [{"text": "📋 Queue", "callback_data": "qrefresh:"}] if "Queue" in words else [])


def nothing_posted(db, run_id: str) -> str:
    """"Nothing was posted." only where the record shows it (QF-194): a run no longer recorded, or one with an upload
    under way, of unknown outcome or recorded posted, makes no posting claim ("")."""
    run = db.get_run(run_id) or {}
    if not run or run.get("status") in ("publishing", "publish_unknown", "published"):
        return ""
    try:
        pubs = db.list_publications(run_id)
    except (AttributeError, sqlite3.Error):
        return ""
    return "" if any(p.get("status") in ("published", "unknown") for p in pubs) else "Nothing was posted."


def render_options(db, args: str) -> Tuple[List[str], str]:
    """/render fresh STEP and /render reuse N as the worker's options; or why they cannot be used."""
    from .script_library import STEPS
    words, extra = args.split(), []
    usage = ("Use /render fresh STEP (" + ", ".join(STEPS) + ": that step and the later ones made again) "
             "or /render reuse N (what run N made and passed), or both.")
    while words:
        word = words.pop(0).lower()
        value = words.pop(0) if words else ""
        if word == "fresh" and value.lower() in STEPS:
            extra += ["--fresh-from", value.lower()]
        elif word == "reuse" and value:
            run_id = db.resolve_run(value)
            if not db.get_run(run_id):
                return [], f"⚠️ There is no run {html.escape(value)}. {usage}"
            extra += ["--reuse-from", run_id]
        else:
            return [], "⚠️ " + usage
    return extra, ""


def _next_topic_or_none(db, assets_dir: Path | None = None) -> dict[str, Any] | None:
    """The topic production would make next, or None for an empty queue (next_topic raises then)."""
    from .db import QueueEmpty
    try:
        return next_topic(db, assets_dir)
    except (QueueEmpty, IndexError):
        return None


def render_blocker(db, topic: dict[str, Any], assets_dir: Path | None = None) -> str:
    """Why a named Render of `topic` would start a worker that cannot make it, or "" (QF-173). A worker is never
    launched for it: an editorial hold or a sensitive topic's spacing (QF-73) judged on the day its run would post,
    as selection judges it (db.selection_problem, r4 fixes C), or a photo set whose last word was yours that neither
    is ready nor could be once its run's start screens its unchecked photos (asset_pipeline.pool_readiness "pending":
    ensure_pool screens them before it keeps your decision, so the Render offer and the queue's "🟢 Ready to render ·
    N photos get their check first" start it)."""
    problem = db.selection_problem(topic)
    if problem:
        return problem[:1].lower() + problem[1:]
    if db.outage_hold(topic["id"]):   # RC-LLMFAIL M3: its stopped run's work is kept; it is never made twice
        return ("it waits for its run a provider outage stopped: 🔁 Try again on that run's item in Notifications "
                "continues it")
    from .asset_pipeline import not_ready_reason, pool_readiness
    folder = Path(assets_dir or ASSETS_DIR) / topic["id"]
    try:
        if load_credits(folder).get("reviewed_by") == "operator":
            r = pool_readiness(topic["id"], folder.parent)
            if not (r["ready"] or r["pending"]):
                return "its photo set is not ready: " + not_ready_reason(topic["id"], folder.parent)
    except PHOTO_RECORD_ERRORS as e:
        return f"its photo credits are unreadable ({e})"
    return ""


def current_names(text: str) -> str:
    """A stored message with any retired command named in its current form."""
    for old, new in _RETIRED_NAMES:
        text = re.sub("/" + old + r"\b", new, text)
    return text


def _card_check_lines(db: PipelineDatabase, run_id: str) -> list[str]:
    """QF-215: the run's card checks and each current finding itself (safety first), not only a count."""
    from . import improve
    e = html.escape
    lines = [f"• {e(_audit_text(db, run_id))} (its cards against its records)"]
    for klass, detail in improve.run_card_findings(db, run_id)[:6]:
        lines.append(f"  – {e(improve.plain_name(klass))}: {e(clip_words(detail, 200))}")
    legacy = improve.legacy_card_findings(db, run_id)
    if legacy:   # review TG-AUDIT F3: said as what they are, never as the stored result
        lines.append(f"• {len(legacy)} card finding{'s' if len(legacy) != 1 else ''} filed before checks were stored:")
        lines += [f"  – {e(improve.plain_name(k))}: {e(clip_words(d, 200))}" for k, d in legacy[:6]]
    return lines


def _audit_text(db: PipelineDatabase, run_id: str) -> str:
    """QF-208: the run's card checks as stored when its attempt was finalized (src/improve.audit_assessment): a run's
    files change after it, and a missing ledger or a failed check is never read as clean."""
    from . import improve
    return improve.assessment_text(improve.audit_assessment(db, run_id))


def _audience_line(db: PipelineDatabase, run_id: str) -> str:
    """The latest audience numbers per platform, when the collector has any (after publishing)."""
    try:
        with db._conn() as conn:
            rows = conn.execute("SELECT platform, metrics_json FROM audience_metrics WHERE run_id=? ORDER BY fetched_at DESC",
                                (run_id,)).fetchall()
    except Exception:
        return ""
    seen, parts = set(), []
    for platform, metrics_json in rows:
        if platform in seen:
            continue
        seen.add(platform)
        try:
            metrics = json.loads(metrics_json)
        except ValueError:
            continue
        nums = [f"{k} {v:,}" for k, v in metrics.items()
                if isinstance(v, (int, float)) and k in ("plays", "views", "reach", "likes", "shares", "saves", "comments")][:3]
        if nums:
            parts.append(f"{platform}: " + ", ".join(nums))
    return " · ".join(parts)


# ------------------------------------------------------------------ analytics dashboard
# The audience as a dashboard (operator, 2026-10-28): an overview across every platform (/analytics), one
# screen per platform (/analytics ig|fb|yt|ytlong|carousels), one per video (/analytics run 14, /analytics 3),
# and a picker (/analytics videos). The numbers come from audience.dashboard(); nothing here calls an API.
ANALYTICS_PAGE = 5      # videos on one platform page
PICKER_PAGE = 10        # videos on one page of the picker
ANALYTICS_BUDGET = 3900  # HTML characters a screen may use: one message, under Telegram's 4096
ANALYTICS_WORDS = {"ig": "ig", "instagram": "ig", "insta": "ig", "reels": "ig", "fb": "fb", "facebook": "fb",
                   "yt": "yt", "youtube": "yt", "shorts": "yt", "short": "yt", "ytlong": "ytlong", "long": "ytlong",
                   "documentary": "ytlong", "doc": "ytlong", "carousel": "carousels", "carousels": "carousels",
                   "stories": "carousels"}   # "stories": the screen's name until 2026-12-24, on older buttons too
ANALYTICS_USAGE = ("<code>/analytics</code>   <code>/analytics ig</code>   <code>/analytics fb</code>   "
                   "<code>/analytics yt</code>   <code>/analytics ytlong</code>   <code>/analytics carousels</code>   "
                   "<code>/analytics videos</code>   <code>/analytics 3</code>   <code>/analytics run 14</code>   "
                   "<code>/analytics chart</code>")
SOURCE_NAMES = {"instagram-graph": "Instagram Graph", "facebook-graph": "Facebook Graph", "upload-post": "Upload-Post",
                "expired": "expired", "youtube-graph": "no Graph"}


def _channel_names() -> Dict[str, Tuple[str, str]]:
    from .audience import CHANNELS, EXTRAS
    return {key: (name, icon) for key, name, icon in (*CHANNELS, EXTRAS)}


def _plural(n: float, word: str) -> str:
    from .audience import compact
    return f"{compact(n)} {word}{'' if n == 1 else 's'}"


def _counts(m: Dict[str, Any], full: bool = False) -> List[str]:
    """Views, reach (full), shares, saves, follows, likes, comments (full) as short parts; a count the
    platform did not report is left out, never shown as 0."""
    from .audience import compact
    parts = [f"{compact(m['views'])} views" if m.get("views") is not None else "",
             f"reach {compact(m['reach'])}" if full and m.get("reach") is not None else ""]
    for key, word in (("shares", "share"), ("saves", "save"), ("follows", "follow"), ("likes", "like")):
        if m.get(key) is not None and (full or m[key] or key == "shares"):
            parts.append(_plural(m[key], word))
    if full and m.get("comments") is not None:
        parts.append(_plural(m["comments"], "comment"))
    return [p for p in parts if p]


def _retention(m: Dict[str, Any], duration_s: Optional[float] = None) -> List[str]:
    from .audience import compact
    parts = [f"{m['watch_ratio']:.0%} watched" if m.get("watch_ratio") is not None else "",
             f"avg {compact(m['avg_s'])} s" + (f" of {compact(duration_s)} s" if duration_s and m.get("avg_s") else "")
             if m.get("avg_s") is not None else "",
             f"skip {m['skip_rate']:.0f}%" if m.get("skip_rate") is not None else ""]
    return [p for p in parts if p]


def _measured_text(m: Dict[str, Any], duration_s: Optional[float] = None, full: bool = False) -> str:
    """A snapshot's numbers in one line, or "not measurable: <short reason>" (the whole reason goes in the
    screen's details)."""
    from .telegram_ui import label
    if not m.get("measured"):
        reason = m.get("unavailable") or "no numbers returned"
        return "not measurable: " + (reason if full else label(reason, 48))
    return ", ".join(_counts(m, full) + _retention(m, duration_s if full else None)) or "no numbers yet"


def _extra_name(platform_label: str) -> str:
    from .audience import PLATFORM_NAMES
    base, _, kind = platform_label.partition("_")
    kind = re.sub(r"^story(\d+)$", r"story \1", kind)   # a past Story post's row
    return f"{PLATFORM_NAMES.get(base, base)} {kind}".strip()


def _upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def _posted(v: Dict[str, Any], now: datetime) -> str:
    from .local_time import show
    if not v.get("posted_at"):
        return "posting time not recorded"
    days = max(0, (now - v["posted_at"]).days)
    return f"posted {show(v['posted_at'], '%d %b')} ({'today' if days == 0 else f'{days} d ago'})"


def _next_snapshot(v: Dict[str, Any], snaps: Dict[str, Any], now: datetime) -> str:
    """The next snapshot after the latest one taken (a skipped earlier one is never taken late)."""
    from .audience import SNAPSHOT_ORDER, SNAPSHOTS
    from .local_time import show
    taken = max((SNAPSHOT_ORDER.get(s, 0) for s in snaps), default=0)
    for name, days in SNAPSHOTS:
        if SNAPSHOT_ORDER[name] > taken and v.get("posted_at"):
            due = v["posted_at"] + timedelta(days=days)
            return f"next {name} {'due now' if due <= now else 'on ' + show(due, '%d %b')}"
    return "all snapshots taken"


def _details(v: Dict[str, Any], groups: List[Tuple[str, Dict[str, Dict[str, Any]]]], limit: int = 900) -> str:
    """Every snapshot of `groups` [(name, {snapshot: measures})], in full, for an expandable blockquote."""
    from .audience import SNAPSHOT_ORDER, STORY_SNAPSHOT
    from .local_time import show
    lines = []
    for name, snaps in groups:
        for snap in sorted(snaps, key=lambda s: SNAPSHOT_ORDER.get(s, 9)):
            m = snaps[snap]
            source = SOURCE_NAMES.get(m.get("source") or "", m.get("source") or "")
            when = "" if snap == STORY_SNAPSHOT else f"{snap} "
            lines.append(f"{name} {when}({show(m.get('fetched_at'), '%d %b %H:%M %Z')}, {source}): "
                         f"{_measured_text(m, v.get('duration_s'), full=True)}")
    body = "\n".join(lines)
    body = body if len(body) <= limit else body[:limit - 1].rsplit("\n", 1)[0] + "\n…"
    return f"<blockquote expandable>{html.escape(body)}</blockquote>" if body else ""


def _video_totals(v: Dict[str, Any]) -> Tuple[Optional[float], Optional[float]]:
    """(views across the video channels, mean watch ratio) at each channel's latest measured snapshot."""
    from .audience import latest
    cells = [found[1] for snaps in v["channels"].values() if (found := latest(snaps))]
    views = [c["views"] for c in cells if c.get("views") is not None]
    watch = [c["watch_ratio"] for c in cells if c.get("watch_ratio") is not None]
    return (sum(views) if views else None), (sum(watch) / len(watch) if watch else None)


def _totals_line(cells: List[Dict[str, Any]]) -> str:
    from .audience import compact
    def total(key):
        vals = [c[key] for c in cells if c.get(key) is not None]
        return sum(vals) if vals else None
    watch = [c["watch_ratio"] for c in cells if c.get("watch_ratio") is not None]
    parts = [f"{compact(total('views'))} views" if total("views") is not None else "",
             f"{sum(watch) / len(watch):.0%} watched" if watch else ""]
    parts += [_plural(total(k), w) for k, w in (("shares", "share"), ("saves", "save"), ("follows", "follow"))
              if total(k) is not None]
    return ", ".join(p for p in parts if p) or "no numbers yet"


def _sources_line(db: PipelineDatabase) -> str:
    """Which source answered each platform at the last collection; ⚠ when a platform's Meta Graph failed."""
    from .audience import PLATFORM_NAMES, sources_health
    from .local_time import show
    health = sources_health(db)
    if not health["collected_at"]:
        return "📡 <b>Sources</b>: no collection yet (hourly, once something is published)."
    tokens = []
    for base, sources in health["platforms"].items():
        name = PLATFORM_NAMES.get(base, base)
        answered = [SOURCE_NAMES.get(s, s) for s, e in sources.items() if e.get("ok")]
        graph = sources.get(f"{base}-graph") or {}
        if graph.get("failed"):
            tokens.append(f"⚠ {name}: Graph failed" + (f", {' + '.join(answered)} answered" if answered else ", nothing answered"))
        elif answered:
            tokens.append(f"✓ {name}: {' + '.join(answered)}")
        else:
            tokens.append(f"✗ {name}: nothing answered")
    detail = f"<blockquote expandable>{html.escape(chr(10).join(health['lines']))}</blockquote>" if health["lines"] else ""
    return (f"📡 <b>Sources</b> at the last collection, {html.escape(show(health['collected_at'], '%d %b %H:%M %Z'))}\n"
            + "\n".join(html.escape(t) for t in tokens) + ("\n" + detail if detail else ""))


def _analytics_buttons() -> List[List[Dict[str, str]]]:
    from .telegram_ui import button
    return [[button("📸 Instagram", "caplat:ig"), button("📘 Facebook", "caplat:fb")],
            [button("▶️ YouTube Shorts", "caplat:yt"), button("🎬 YouTube long", "caplat:ytlong")],
            [button("🗂 Carousels", "caplat:carousels"), button("🎞 Pick a video", "capick:0")],
            # The 7-day views of the last six Reels as one picture (audience_chart, 2026-10-29).
            [button("📊 Chart", "cachart:")]]


def audience_chart_text(db: PipelineDatabase, note: str = ""):
    """The chart's figures as text: what /analytics chart shows when no photo can be sent (2026-10-29)."""
    from . import audience, audience_chart
    from .telegram_ui import title, with_nav
    reels = audience_chart.reels_at_7d(db)
    lines = [title("cachart", summary=note or None), html.escape(audience_chart.headline(reels)) + "."]
    for r in reels:
        figures = " · ".join(f"{name} {audience.compact(r['views'][p]) if r['views'].get(p) is not None else '—'}"
                             for p, name in audience_chart.NAMES.items())
        lines.append(f"<b>{html.escape(str(r['title']))}</b>\n{figures}")
    return "\n\n".join(lines), with_nav([], "canalytics:")


def _fit(blocks: List[str], note: str = "") -> str:
    """The screen's blocks within ANALYTICS_BUDGET: expandable details go first, then trailing blocks."""
    from .telegram_ui import compose
    text = compose(*blocks)
    if len(text) <= ANALYTICS_BUDGET:
        return text
    blocks = [re.sub(r"\n?<blockquote expandable>.*?</blockquote>", "", b, flags=re.S) for b in blocks]
    while len(compose(*blocks, note)) > ANALYTICS_BUDGET and len(blocks) > 1:
        blocks.pop()
    return compose(*blocks, note)


def analytics_overview(db: PipelineDatabase, now: Optional[datetime] = None, note: str = ""):
    """/analytics: the last 7 and 28 days across platforms, a row per platform with its trend, the best and
    worst video, how much data there is, and which sources answered."""
    from . import audience
    from .telegram_ui import label, title, with_nav
    now = now or datetime.now(timezone.utc)
    buttons = with_nav(_analytics_buttons(), "cstat:")
    videos = audience.dashboard(db)
    head = title("canalytics", summary=note or None)
    if not videos:
        return _fit([head, "Nothing measured yet. Each published post is measured 1, 3, 7 and 28 days after posting "
                           "(Instagram, Facebook and YouTube: Reels, Shorts, the long video and carousels).",
                     _sources_line(db)]), buttons

    def window(days):
        since = now - timedelta(days=days)
        return [v for v in videos if v["posted_at"] and v["posted_at"] >= since]

    def cells(group, channel=None):
        return [found[1] for v in group for ch, snaps in v["channels"].items()
                if (channel is None or ch == channel) and (found := audience.latest(snaps))]

    published = audience.published_at(db)
    period = []
    for days in (7, 28):
        group = window(days)
        # QF-223: a post published in the window counts whether or not its figures came back
        posts = {v["run_id"] for v in group} | {rid for rid, t in published.items() if t >= now - timedelta(days=days)}
        figures = cells(group)
        period.append(f"<b>{days} days</b> ({_plural(len(posts), 'video')}): " +
                      (_totals_line(figures) if figures else "figures unavailable" if posts else "nothing posted"))
    month = window(28)
    month_posts = {v["run_id"] for v in month} | {rid for rid, t in published.items() if t >= now - timedelta(days=28)}
    rows = []
    for key, name, icon in audience.CHANNELS:
        ever = [v for v in videos if key in v["channels"]]
        recent = [v for v in month if audience.latest(v["channels"].get(key, {}))]
        checked = [v for v in month if key in v["channels"]]   # QF-223: posted recently, figures or not
        unmeasured = len(checked) - len(recent)
        arrow = audience.trend(videos, key) or "—"
        if not ever:
            rows.append(f"{icon} <b>{name}</b>: no data yet")
        elif not recent and checked:   # a recent post whose figures are missing is a recent post
            rows.append(f"{icon} <b>{name}</b>: {_plural(len(checked), 'recent post')} · figures unavailable")
        elif not recent:
            measured = [v for v in ever if audience.latest(v["channels"][key])]
            if measured:
                # QF-223: "nothing posted" only when nothing was published; a post without figures is not none
                rows.append(f"{icon} <b>{name}</b> {arrow} " + ("no figures in 28 days" if month_posts else
                                                                "nothing posted in 28 days"))
            else:
                why = (audience.latest(ever[0]["channels"][key], measured=False) or ("", {}))[1]
                rows.append(f"{icon} <b>{name}</b>: no data yet, {html.escape(_measured_text(why))}")
        else:
            rows.append(f"{icon} <b>{name}</b> {arrow} {_plural(len(recent), 'video')}: {_totals_line(cells(recent, key))}"
                        + (f" · {unmeasured} without figures" if unmeasured else ""))
    carousels = [snaps for v in month for k, snaps in v["extras"].items() if not audience.past_story(k)]
    extras = [found[1] for snaps in carousels if (found := audience.latest(snaps))]
    tried = len(carousels)
    _, extra_name, extra_icon = audience.EXTRAS
    rows.append(f"{extra_icon} <b>{html.escape(extra_name)}</b>: " + (
        f"{len(extras)} of {tried} measured, {_totals_line(extras)}" if extras else
        f"none of {tried} measurable" if tried else "no data yet"))
    legend = (f"<i>▲ ▼ ≈ the newest video against the platform's own median at the same snapshot; "
              f"— under {audience.MIN_FOR_TREND} videos.</i>")

    ranked = [(v, *_video_totals(v)) for v in month]
    best = []
    by_views = sorted((r for r in ranked if r[1] is not None), key=lambda r: r[1], reverse=True)
    by_watch = sorted((r for r in ranked if r[2] is not None), key=lambda r: r[2], reverse=True)
    t = lambda v: html.escape(label(v["title"], 34))  # noqa: E731
    if by_views:
        best.append(f"🏆 Most views: {t(by_views[0][0])}, {audience.compact(by_views[0][1])}")
        if len(by_views) > 1:
            best.append(f"🔻 Fewest views: {t(by_views[-1][0])}, {audience.compact(by_views[-1][1])}")
    if len(by_watch) > 1:
        best.append(f"🏆 Best watched: {t(by_watch[0][0])}, {by_watch[0][2]:.0%}")
        best.append(f"🔻 Least watched: {t(by_watch[-1][0])}, {by_watch[-1][2]:.0%}")
    elif by_watch:
        best.append(f"Watch %: only {t(by_watch[0][0])} so far, {by_watch[0][2]:.0%}")

    measured = [v for v in videos if any(audience.latest(s) for s in v["channels"].values())]
    need = audience.MIN_FOR_PATTERNS - len(measured)
    if need <= 0:
        so_far = f"📊 <b>Data so far</b>: {_plural(len(measured), 'video')}; enough to read patterns."
    else:
        pace = len(month) / 4  # videos a week over the last 28 days
        when = ""
        if pace:
            from math import ceil
            from .local_time import show
            when = f", around {show(now + timedelta(weeks=ceil(need / pace)), '%d %b')} at {audience.compact(pace)} a week"
        so_far = (f"📊 <b>Data so far</b>: {_plural(len(measured), 'video')}. Patterns from "
                  f"{audience.MIN_FOR_PATTERNS}: {need} more{when or ', once more are posted'}. Until then these "
                  "describe single videos.")
    return _fit([head, "\n".join(period), "\n".join(rows) + "\n" + legend,
                 ("<b>Best and worst</b> (28 days)\n" + "\n".join(best)) if best else "",
                 so_far, _sources_line(db)]), buttons


def analytics_platform(db: PipelineDatabase, channel: str, page: int = 0, now: Optional[datetime] = None):
    """One platform: each video, newest first, its snapshots, numbers and retention, details folded."""
    from . import audience
    from .telegram_ui import label, title, with_nav
    now = now or datetime.now(timezone.utc)
    names = _channel_names()
    name, icon = names.get(channel, (channel, "📊"))
    extras = channel == audience.EXTRAS[0]
    videos = [v for v in audience.dashboard(db) if (v["extras"] if extras else v["channels"].get(channel))]
    pages = max(1, -(-len(videos) // ANALYTICS_PAGE))
    page = min(max(0, page), pages - 1)
    shown = videos[page * ANALYTICS_PAGE:(page + 1) * ANALYTICS_PAGE]
    trend = None if extras else audience.trend(videos, channel)
    # the rows each video is counted by: a past Story post is listed below, in no count of the carousels
    groups = [g for v in videos if (g := [s for k, s in v["extras"].items() if not audience.past_story(k)]
                                    if extras else [v["channels"][channel]])]
    measured = sum(1 for g in groups if any(audience.latest(s) for s in g))
    # QF-223: a post checked without figures is not a measured one
    counted = ("Past Story posts only" if not groups else f"{_plural(measured, 'video')} measured"
               if measured == len(groups) else f"{len(groups)} checked · {measured} measured")
    summary = (f"{counted}, newest first" +
               (f"; page {page + 1} of {pages}" if pages > 1 else "") +
               ("" if extras else f"\nTrend of the newest: {trend or '—'}" +
                ("" if trend else f" (from {audience.MIN_FOR_TREND} videos at one snapshot)")))
    head = title(icon, name, summary if videos else "No data yet: nothing on this platform has been measured.")
    blocks = [head]
    for n, v in enumerate(shown, page * ANALYTICS_PAGE + 1):
        lines = [f"<b>{n}. {html.escape(label(v['title'], 60))}</b>"]
        if extras:
            lines.append(html.escape(_upper(_posted(v, now))))
            for kind, snaps in sorted(v["extras"].items()):
                snap, m = audience.latest(snaps) or audience.latest(snaps, measured=False)
                lines.append(f"{html.escape(_extra_name(kind))} ({snap}): {html.escape(_measured_text(m))}")
            lines.append(_details(v, [(_extra_name(k), s) for k, s in sorted(v["extras"].items())], limit=500))
        else:
            snaps = v["channels"][channel]
            order = sorted(snaps, key=lambda s: audience.SNAPSHOT_ORDER.get(s, 9))
            lines.append(html.escape(_upper(f"{_posted(v, now)} · snapshots {', '.join(order)} · {_next_snapshot(v, snaps, now)}")))
            snap, m = audience.latest(snaps) or audience.latest(snaps, measured=False)
            if m.get("measured"):
                lines.append(f"{snap}: " + html.escape(", ".join(_counts(m)) or "no counts reported"))
                kept = _retention(m, v.get("duration_s"))
                lines.append("Retention: " + html.escape(", ".join(kept)) if kept else
                             "Retention: not reported" + (" by Upload-Post" if m.get("source") == "upload-post" else ""))
            else:
                lines.append(f"{snap}: {html.escape(_measured_text(m))}")
            lines.append(_details(v, [(name, snaps)], limit=500))
        blocks.append("\n".join(x for x in lines if x))
    rows = number_buttons([f"cavideo:{v['key']}" for v in shown], page * ANALYTICS_PAGE + 1)
    rows += pager(f"caplat:{channel}:", page, pages)
    return _fit(blocks, "<i>More on the next page, or open a video.</i>"), with_nav(rows, "canalytics:")


def analytics_video(db: PipelineDatabase, ref: str, now: Optional[datetime] = None):
    """One video on every platform side by side, snapshot by snapshot, then its carousels."""
    from . import audience
    from .telegram_ui import title, with_nav
    now = now or datetime.now(timezone.utc)
    videos = audience.dashboard(db)
    run_id = db.resolve_run(str(ref).strip()) if str(ref).strip() else ""
    v = next((x for x in videos if run_id and (x["run_id"] == run_id or x["key"] == str(ref).strip())), None)
    nav_rows = with_nav([], "capick:0")
    if v is None:
        return (title("🎞", "Video audience", "No audience numbers for this video yet: each post is measured 1, 3, 7 "
                      "and 28 days after posting.") + "\n\n" + ANALYTICS_USAGE), nav_rows
    present = [(k, n, i) for k, n, i in audience.CHANNELS if k in v["channels"]]
    kind = "long video" if v["format"] == "deep_dive" else "Reel and Short"
    length = f", {audience.compact(v['duration_s'])} s" if v.get("duration_s") else ""
    head = title("🎞", v["title"][:80], html.escape(_upper(f"{_posted(v, now)} · {kind}{length}")))
    blocks = [head]
    if present:
        short = {"ig": "IG", "fb": "FB", "yt": "YT", "ytlong": "YT-L"}
        snaps = sorted({s for k, _, _ in present for s in v["channels"][k]}, key=lambda s: audience.SNAPSHOT_ORDER.get(s, 9))
        table = ["      " + "".join(f"{short[k]:>7}" for k, _, _ in present)]
        for s in snaps:
            cells = []
            for k, _, _ in present:
                m = v["channels"][k].get(s)
                cells.append("·" if m is None else "×" if not m.get("measured") else
                             audience.compact(m["views"]) if m.get("views") is not None else "✓")
            table.append(f"{s:<6}" + "".join(f"{c:>7}" for c in cells))
        blocks.append("<b>Views by snapshot</b>\n<pre>" + html.escape("\n".join(table)) + "</pre>\n"
                      "<i>× not measurable, · not taken yet</i>")
        latest_lines = []
        for k, n, i in present:
            snap, m = audience.latest(v["channels"][k]) or audience.latest(v["channels"][k], measured=False)
            latest_lines.append(f"{i} {n} ({snap}): {html.escape(_measured_text(m, v.get('duration_s')))}")
        blocks.append("<b>Latest per platform</b>\n" + "\n".join(latest_lines))
    else:
        blocks.append("No Reel, Short or long video measured for this post yet.")
    if v["extras"]:
        extra_lines = []
        for label, snaps in sorted(v["extras"].items()):
            snap, m = audience.latest(snaps) or audience.latest(snaps, measured=False)
            extra_lines.append(f"{html.escape(_extra_name(label))} ({snap}): {html.escape(_measured_text(m))}")
        blocks.append(f"<b>{html.escape(audience.EXTRAS[1])}</b>\n" + "\n".join(extra_lines))
    groups = [(n, v["channels"][k]) for k, n, _ in present] + [(_extra_name(k), s) for k, s in sorted(v["extras"].items())]
    blocks.append("<b>Every snapshot</b>\n" + _details(v, groups, limit=1500))
    jump = [{"text": f"{i} {n}"[:28], "callback_data": f"caplat:{k}"} for k, n, i in present]
    rows = [jump[j:j + 2] for j in range(0, len(jump), 2)]
    return _fit(blocks), with_nav(rows, "capick:0")


def analytics_picker(db: PipelineDatabase, page: int = 0, now: Optional[datetime] = None):
    """Every measured video, newest first, numbered as /analytics N opens it."""
    from . import audience
    from .telegram_ui import label, title, with_nav
    now = now or datetime.now(timezone.utc)
    videos = audience.dashboard(db)
    pages = max(1, -(-len(videos) // PICKER_PAGE))
    page = min(max(0, page), pages - 1)
    shown = videos[page * PICKER_PAGE:(page + 1) * PICKER_PAGE]
    lines = []
    for n, v in enumerate(shown, page * PICKER_PAGE + 1):
        views, watch = _video_totals(v)
        where = "/".join({"ig": "IG", "fb": "FB", "yt": "YT", "ytlong": "YT-L"}[k] for k, _, _ in audience.CHANNELS
                         if audience.latest(v["channels"].get(k, {})))
        numbers = (f"{audience.compact(views)} views" if views is not None else "no data yet") + \
                  (f", {watch:.0%} watched" if watch is not None else "") + (f" ({where})" if where else "")
        lines.append(f"{n}. <b>{html.escape(label(v['title'], 48))}</b>\n    {html.escape(_upper(_posted(v, now)))}: {numbers}")
    summary = (f"{_plural(len(videos), 'video')}, newest first" + (f"; page {page + 1} of {pages}" if pages > 1 else "")
               if videos else "No data yet: nothing has been measured.")
    rows = number_buttons([f"cavideo:{v['key']}" for v in shown], page * PICKER_PAGE + 1) + pager("capick:", page, pages)
    return _fit([title("capick", summary=summary), "\n".join(lines),
                 "<i>Tap a number, or type <code>/analytics 3</code>.</i>" if videos else ""]), with_nav(rows, "canalytics:")


def analytics_screen(db: PipelineDatabase, args: str = "", now: Optional[datetime] = None):
    """Typed /analytics and its subcommands: ig|fb|yt|ytlong|carousels [page], videos [page], N (the picker's
    number), run <run key or id>."""
    from . import audience
    raw = (args or "").replace(":", " ").split()
    words = [w.lower() for w in raw]
    if not words:
        return analytics_overview(db, now)
    if words[:2] == ["youtube", "long"]:
        words = ["ytlong"] + words[2:]
    if words[0] == "video" and len(words) > 1:  # /analytics video 3: the picker's number
        words = words[1:]
    first, rest = words[0], words[1:]
    page = int(rest[0]) - 1 if rest and rest[0].isdigit() else 0  # typed pages count from 1
    if first in ANALYTICS_WORDS:
        return analytics_platform(db, ANALYTICS_WORDS[first], page, now)
    if first in ("videos", "video", "list", "pick"):
        return analytics_picker(db, page, now)
    if first == "run" and rest:
        return analytics_video(db, raw[1], now)
    if first.isdigit():
        videos = audience.dashboard(db)
        n = int(first)
        if 1 <= n <= len(videos):
            return analytics_video(db, videos[n - 1]["run_id"], now)
        return analytics_overview(db, now, note=f"No video {n} on the list: there are {len(videos)}.")
    return analytics_overview(db, now, note="Not a view I know. " + ANALYTICS_USAGE)


# Posting actions on one episode: their answer is shown on that episode's card, redrawn
EPISODE_ACTIONS = {"retryreel", "fbcaptions", "fbcover", "ytshort", "rebook", "ytthumb"}
# rc84 item 4: the posting screen's other actions answer the same way, on the episode's card redrawn in the panel
# (Post now, Post for real and Make a new version, confirmed on their question, came as a message of their own under
# the question still asking; the carousel's Post anyway, Redraw and Let it expire too)
EPISODE_ANSWERS = EPISODE_ACTIONS | {"postnow", "promote", "newversion"}


def on_episode(db: PipelineDatabase, run_id: str | None, result: Any) -> Any:
    """`result` (a handler's reply) over the episode's Posting card drawn as it is now, with 🏠: how every posting
    action answers, in place (rc84 item 4). Whether it was done (notifications.Outcome) is kept for an item's
    action. A reply that is already a screen, or one with no episode, is returned as it is."""
    if not isinstance(result, str) or not run_id or not db.get_run(run_id):
        return result
    text, buttons = posting_episode(db, run_id)
    answer = f"{result}\n\n{text}" if str(result).strip() else text
    if getattr(result, "done", None) is not None:
        from .notifications import Outcome
        answer = Outcome(answer, done=result.done)
    return answer, buttons + [[HOME]]


def booking_run(db: PipelineDatabase, post_id: Any) -> str | None:
    """The run a booking (scheduled post) belongs to, whatever its status; None for an unknown id."""
    try:
        wanted = int(str(post_id).strip())
    except (TypeError, ValueError):
        return None
    return next((p["run_id"] for p in db.list_scheduled_posts(
        ("pending", "waiting", "published", "failed", "unknown", "cancelled", "expired", "blocked", "posting"))
        if p["id"] == wanted), None)
LIST_PAGE = 5  # items on a page of a numbered list (Reviews, Review history)


def number_buttons(callbacks: List[str], first: int) -> List[List[Dict[str, str]]]:
    """One button per item, its number on the list: a row of up to five (operator, 2026-10-25: numbers, not
    a run's name cut to fit a button)."""
    row = [{"text": str(first + i), "callback_data": cb} for i, cb in enumerate(callbacks)]
    return [row[i:i + 5] for i in range(0, len(row), 5)]


def remakeable(r: Dict[str, Any]) -> bool:
    """Whether Make again can rebuild this run: a rejected or sent-back one that had a video (regenerated with
    your reason), or a failed one whose script had passed the fact check (resumed where it stopped)."""
    if r.get("status") in ("rejected", "regenerate"):
        return bool(r.get("master_video_path"))
    return r.get("status") in STOPPED and _worth_resuming(r)


def history_runs(db: PipelineDatabase, limit: int = 20) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The runs 📚 Review history lists, newest first: (blocked, approved). Reviews' pointers count from the same
    lists, so what they say is in History is there (QF-154)."""
    runs = db.list_recent_runs(limit=80)
    blocked = [
        r for r in runs
        if r.get("status") in HISTORY_BLOCKED and (r.get("master_video_path") or r.get("status") == "rejected")
    ][:limit]
    approved = [r for r in runs if r.get("status") in HISTORY_APPROVED][:limit]
    return blocked, approved


def review_history(db: PipelineDatabase, page: int = 0, limit: int = 20) -> Tuple[str, List[List[Dict[str, str]]]]:
    """📚 Review history, from the runs' own records: what was blocked (to address whenever it suits you)
    and what was approved (to see what did well) (operator, 2026-10-24). One numbered list across both,
    five to a page, a number button for each (2026-10-25)."""
    e = html.escape
    blocked, approved = history_runs(db, limit)
    # A finished run its own release report held is not "approved · passed": its own group, read as its details
    # page and every Post for real surface read it (QF-156). A published run went through the live gate.
    held = [r for r in approved if r.get("status") in HELD_STATUSES and _held_by_release_gate(r)]
    approved = [r for r in approved if r not in held]
    items = [("blocked", r) for r in blocked] + [("held", r) for r in held] + [("approved", r) for r in approved]
    pages = max(1, (len(items) + LIST_PAGE - 1) // LIST_PAGE)
    page = max(0, min(page, pages - 1))
    shown = items[page * LIST_PAGE:(page + 1) * LIST_PAGE]
    lines = [f"📚 <b>Review history</b> · {len(blocked)} blocked" + (f" · {len(held)} held" if held else "")
             + f" · {len(approved)} approved" + (f" · page {page + 1} of {pages}" if pages > 1 else ""),
             "Tap a number for its reasons, its checks and, once posted, its audience."]
    heads = {"blocked": "⛔ <b>Not posted</b> · rejected by you, stopped by a check or its deadline, or cancelled",
             "held": "⛔ <b>Held by the release gate</b> · finished, not posted: its own checks failed",
             "approved": "✅ <b>Approved</b> · passed, with its card checks"}
    from .run_cost import format_run_cost_line, summarize_runs_cost

    cost_summaries = summarize_runs_cost(db, [r["run_id"] for _, r in shown])
    section = None
    for n, (kind, r) in enumerate(shown, page * LIST_PAGE + 1):
        if kind != section:
            section = kind
            lines += ["", heads[kind]]
        if kind == "blocked":
            why = "; ".join(e(x) for x in _run_findings(db, r)[:2])
            note = ((why or e(r["status"])) + (" · <b>can be made again</b>" if remakeable(r) else "")
                    + " · " + e(_audit_text(db, r["run_id"])))   # QF-215: every status shows its card checks
        elif kind == "held":
            note = "release gate: " + e(_gate_problems(r)[0]) + " · " + e(_audit_text(db, r["run_id"]))
        else:
            audience = _audience_line(db, r["run_id"])
            note = e(_audit_text(db, r["run_id"])) + (f" · {e(audience)}" if audience else "")
        word = run_state_word(db, r)
        cost_line = format_run_cost_line(cost_summaries.get(r["run_id"]))
        entry = f"{n}. {e(db.run_label(r['run_id']))} · {e(word)}\n    <i>{note}</i>"   # the label carries the date
        if cost_line:
            entry += f"\n    {cost_line}"
        lines.append(entry)
    if not items:
        lines += ["", "Nothing among the recent runs yet."]
    buttons = number_buttons([f"chist:{db.run_key(r['run_id'])}" for _, r in shown], page * LIST_PAGE + 1)
    return "\n".join(lines), buttons + pager("chistory:", page, pages)


def history_details(db: PipelineDatabase, key: str) -> Tuple[str, List[List[Dict[str, str]]]]:
    """One run from the history: its reasons when blocked; its audit, gate and audience when approved."""
    from .release import release_problems
    e = html.escape
    run_id = db.resolve_run(key)
    r = db.get_run(run_id) or {}
    word = run_state_word(db, {**r, "run_id": run_id}) if r else "unknown"
    from .run_cost import format_run_cost_line

    cost_line = format_run_cost_line(db, run_id)
    lines = [f"📄 <b>{e(db.run_label(run_id))}</b>",        # the label carries the time, in your zone
             f"{e(word[:1].upper() + word[1:])} · Run ID: <code>{e(run_id)}</code>"]
    if cost_line:
        lines.append(cost_line)
    lines.append("")
    if r.get("status") == "timed_out":
        # Stopped at its deadline: its saved reason and checkpoint first, never a clean "How it did" (QF-194)
        from .worker_deadline import kept_line
        lines += ["<b>Stopped at its deadline</b>",
                  f"• {e(clip_words(str(r.get('error') or 'no reason recorded'), 240))}",
                  f"• {e(kept_line(run_id, r))}"]
        lines += ["", "<b>Card checks</b>"] + _card_check_lines(db, run_id)   # QF-215: every status shows them
        if remakeable(r):
            lines += ["", "<b>Re-render</b>: it continues from that checkpoint and comes back to you for review."]
            return "\n".join(lines), [[{"text": "🔁 Re-render", "callback_data": f"rerender:{db.run_key(run_id)}"}],
                                      [HOME]]
        lines += ["", "It can't be made again from here: render the topic again from the queue."]
    elif r.get("status") == WAITED:
        lines += ["<b>It waited, it did not fail</b>",
                  f"• {e(clip_words(str(r.get('error') or 'Wikimedia asked us to slow down'), 240))}",
                  "• Nothing was made, and its topic was not set aside."]
    elif r.get("status") in HISTORY_BLOCKED:
        lines.append("<b>Why it was blocked</b>")
        lines += [f"• {e(x)}" for x in _run_findings(db, r)[:8]]
        lines += ["", "<b>Card checks</b>"] + _card_check_lines(db, run_id)   # QF-215: every status shows them
        if remakeable(r):
            how = ("a new version is written with the reason you gave, reusing the voice and clips already paid for"
                   if r.get("status") in ("rejected", "regenerate") else
                   "it resumes where it stopped, reusing everything it made after its script passed the fact check")
            lines += ["", f"<b>Make again</b>: {how}. It comes back to you for review."]
            return "\n".join(lines), [[{"text": "🔁 Make again", "callback_data": f"rerender:{db.run_key(run_id)}"}],
                                      [HOME]]
        lines += ["", "It can't be made again from here: render the topic again from the queue."]
    else:
        audience = _audience_line(db, run_id)
        report = _read_run_json(run_id, "release_report.json")
        lines.append("<b>How it did</b>")
        lines += _card_check_lines(db, run_id)
        if report:
            from .hold_advice import FAILED
            problems = release_problems(report, dry_run=True, surface=FAILED)   # this screen offers no remedy (UI-01h)
            lines.append("• release gate: passed" if not problems else "• release gate: " + e("; ".join(problems[:3])))
        lines.append(f"• audience: {e(audience)}" if audience else "• audience: no numbers yet (collected after publishing)")
        if _postable(r, db):
            # Not where its own release gate line failed: the page would contradict itself (QF-154 review, S3-2);
            # the same check as Reviews, the dashboard and Needs you (QF-155).
            # A finished dry run past the post-candidate window leaves Reviews; it is posted from here (QF-154).
            # The button opens the same confirmation as everywhere else (postreal asks, promote does it).
            lines += ["", "<b>Post for real</b>: a finished dry run. It asks you to confirm before anything is posted."]
            return "\n".join(lines), [[{"text": "🚀 Post for real", "callback_data": f"postreal:{db.run_key(run_id)}"}],
                                      [HOME]]
    return "\n".join(lines), [[HOME]]


SHEET_SHOWN_KEY = "photo_sheet_shown"   # the topic folder whose review sheet the navigator showed last
POST_ICON = {"pending": "🗓", "waiting": "⏳", "published": "✅", "failed": "❌", "unknown": "❓", "cancelled": "⏹",
             "blocked": "⛔", "posting": "📤"}
# ("story": the Story pictures posted until 2026-12-24, src/story_retired.py, in an episode's history only)
POST_NAME = {"reel": "Reel", "story": "Stories", "carousel": "Carousel", "fb_text": "Facebook text post",
             "fb_photo": "Facebook photo card",
             "tiktok": "TikTok"}


def _channel_kind(channel: str) -> str:
    """Which booking a publication receipt belongs to: ":carousel" the carousel, "upload-post:story" a past
    Stories post, any other (the Reel's own, YouTube Shorts, a retry) the Reel."""
    for kind in ("story", "carousel", "fb_text", "fb_photo", "tiktok"):
        if str(channel).endswith(":" + kind):
            return kind
    return "reel"


def _post_links(db: PipelineDatabase, run_id: str, kind: Optional[str] = None) -> str:
    """The links from a run's publication receipts, one per platform; with `kind`, only that post's own (another
    post's line showed the Reel's YouTube link: operator, 2026-10-25)."""
    urls: Dict[str, str] = {}
    unlinked: List[str] = []  # posted, but the platform gave no link
    for pub in db.list_publications(run_id):
        if kind and _channel_kind(pub.get("channel", "")) != kind:
            continue
        try:
            payload = json.loads(pub.get("response_payload_json") or "{}")
        except ValueError:
            continue
        for platform, url in (payload.get("post_urls") or {}).items():
            if url and platform not in urls:
                urls[platform] = str(url)
            elif not url and pub.get("status") == "published" and platform not in unlinked:
                unlinked.append(platform)
    parts = [f'<a href="{html.escape(u)}">{html.escape(p)}</a>' for p, u in urls.items()]
    parts += [f"{html.escape(p)} (posted; it gives no link)" for p in unlinked if p not in urls]
    return " · ".join(parts)


def _when(iso: Optional[str], ahead: bool = True) -> str:
    """A stored time as the screens show it: "" when none is stored, "time unreadable" when one is stored but cannot
    be read (post_schedule.booking_time), so a slot is never shown blank (TG-G4 review S2-1)."""
    from .post_schedule import booking_time, fmt, fmt_ahead
    try:
        moment = booking_time(iso)
    except ValueError:
        return "time unreadable"
    if moment is None:
        return ""
    return fmt_ahead(moment) if ahead else fmt(moment)


def _episode_bookings(db: PipelineDatabase) -> List[Tuple[str, List[Dict[str, Any]]]]:
    """Every run with bookings, those with something still to post first (soonest first), then the rest
    (newest first); each run's bookings in posting order: Reel, (past) Stories, carousel."""
    every = db.list_scheduled_posts(("pending", "waiting", "published", "failed", "unknown", "cancelled", "expired",
                                     "blocked", "posting"))
    runs: Dict[str, List[Dict[str, Any]]] = {}
    for p in every:
        runs.setdefault(p["run_id"], []).append(p)
    order = {"reel": 0, "story": 1, "carousel": 2}
    for run_id, posts in runs.items():
        # A booking cancelled with a failed slot and booked again since shows once, as its new booking: Göbekli
        # Tepe's list read "Stories cancelled" above "Stories posted" after its Reel's retry (operator, 2026-10-27).
        newest = {}
        for p in posts:
            newest[p["kind"]] = max(newest.get(p["kind"], 0), p["id"])
        posts[:] = [p for p in posts if p["status"] not in ("cancelled", "expired") or p["id"] == newest[p["kind"]]]
        posts.sort(key=lambda p: order.get(p["kind"], 3))

    def key(item):
        _, posts = item
        open_due = [p.get("due_at") or "9999" for p in posts if p["status"] in ("pending", "waiting", "blocked")]
        return (0, min(open_due), 0) if open_due else (1, "", -max(p["id"] for p in posts))
    return sorted(runs.items(), key=key)


def posting_panel(db: PipelineDatabase, page: int = 0) -> Tuple[str, List[List[Dict[str, str]]]]:
    """🗓 Posting (src/posting_view.py): the episodes as a numbered list, each post on its own line."""
    from .posting_view import posting_panel as panel
    return panel(db, page)


def posting_episode(db: PipelineDatabase, run_id: str) -> Tuple[str, List[List[Dict[str, str]]]]:
    """One episode's posts (src/posting_view.py)."""
    from .posting_view import posting_episode as episode
    return episode(db, run_id)


POST_CANDIDATE_HOURS = 48  # the window of post_candidates: a finished dry run older than this leaves Reviews


def post_candidates(db: PipelineDatabase, hours: int = POST_CANDIDATE_HOURS, limit: int = 3) -> list[dict[str, Any]]:
    """Finished dry runs (simulated) of the last `hours`, newest first: what "Post for real" can publish.
    Newest by when they finished: a run re-rendered in place keeps its old created_at, and stopping at the first
    older row (the runs come in created_at order) hid it from Reviews and the dashboard (QF-154 review, S2-2)."""
    since = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
    recent = [r for r in db.list_recent_runs(limit=80) if _stamp(r) >= since and _postable(r, db)]
    return sorted(recent, key=_stamp, reverse=True)[:limit]


def _stamp(r: dict[str, Any]) -> str:
    return r.get("updated_at") or r.get("created_at") or ""


def stopped_after_render(db: PipelineDatabase, hours: int = RERENDER_HOURS) -> list[dict[str, Any]]:
    """Runs of the last `hours` (the window failed runs already use: RERENDER_HOURS) that stopped after their
    video was made, failed or timed out, newest first. None of them can be approved: below the bar is below
    the bar; their Needs-you item and their Details say why (QF-154)."""
    since = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
    stopped = [r for r in db.list_recent_runs(limit=80)
               if r.get("status") in STOPPED and r.get("master_video_path") and _stamp(r) >= since]
    return sorted(stopped, key=_stamp, reverse=True)   # newest by when it stopped: "Newest" opens it (QF-155)


def _gate_problems(r: dict[str, Any]) -> list[str]:
    """The failed lines of the run's own release report, as History's details page reads them; [] when it has no
    report, an unreadable one, or one that passed."""
    from .hold_advice import FAILED
    from .release import release_problems
    report = _read_run_json(r["run_id"], "release_report.json")
    return list(release_problems(report, dry_run=True, surface=FAILED)) if report else []


def _held_by_release_gate(r: dict[str, Any]) -> bool:
    """Whether the run's own release report holds it (the release gate's lines, as History reads them)."""
    return bool(_gate_problems(r))


def _promotion_problem(r: dict[str, Any], db: PipelineDatabase | None = None) -> str | None:
    """Why Post for real is not offered for this run, or None: read as the live gate reads it, from the master's
    own folder: the master must be there, with its validated release report beside it, and no check that holds a
    live post (needs_review included). A missing, unreadable or malformed report is never read as "no blockers".
    With `db`, the run must also be the review you approved (telegram_state.publication_problem, the publishers'
    own check): a held run is never offered Post for real (TG G1 round 3c)."""
    from .hold_advice import FAILED
    from .release import release_problems
    from .review_evidence import read_gate
    master = r.get("master_video_path")
    if not master or not Path(master).is_file():
        return "This run has no video to post."
    report = read_gate(master)
    if report is None:
        return "Its release report is missing or cannot be read, so it cannot be checked for posting."
    problems = release_problems(report, dry_run=False, surface=FAILED)
    if problems:
        return f"The release gate held this run: {'; '.join(problems[:3])}"
    if db is not None and r.get("run_id"):
        from .telegram_state import publication_problem
        try:
            broken = publication_problem(db, r["run_id"])
        except Exception:  # noqa: BLE001 - its proof cannot be read: never offered
            broken = "the record of the review you approved cannot be read"
        if broken:
            return f"It is held: {broken}."
    return None


def _postable(r: dict[str, Any], db: PipelineDatabase | None = None) -> bool:
    """Whether Post for real? is offered for this run: a finished dry run (simulated) that the live gate's reading of
    its own master and report does not hold (_promotion_problem). One check for Reviews, the dashboard, Needs you,
    History, the Pin and the confirmation itself, so no surface offers what another withholds (QF-155; TG G1
    review). promote_run still runs the live gate itself."""
    return bool(r.get("status") == "simulated" and not _promotion_problem(r, db))


PROMOTE_CONSENT = "promote-consent"   # telegram_state namespace: one Post for real confirmation, used once
PROMOTE_CONSENT_SECONDS = 300         # a confirmation is good for this long


def _promotion_binding(db: PipelineDatabase, run_id: str) -> dict[str, Any] | None:
    """What a Post for real confirmation is for: the approval it confirms (its revision and card) and the bytes
    and copy that would post (the review fingerprint), with the posting plan. None when it cannot be read."""
    from .telegram_state import _sha256, review_fingerprint
    approval = db.get_approval(run_id) or {}
    try:
        fingerprint = review_fingerprint(db, run_id)
    except (OSError, ValueError):
        # A run without its full review set (no cover): bound to its master's bytes
        try:
            fingerprint = "master:" + _sha256(Path((db.get_run(run_id) or {}).get("master_video_path") or ""))
        except OSError:
            return None
    from .posting_view import posting_plan
    try:   # what the confirmation's words promised (QF-162): targets, slot or now, the booking, the run's state
        plan = posting_plan(db, run_id)
    except Exception:  # noqa: BLE001 - a plan that cannot be read confirms nothing
        return None
    return {"run": run_id, "decision": approval.get("decision"), "revision": approval.get("revision"),
            "card": approval.get("telegram_message_id"), "fingerprint": fingerprint,
            **{k: plan[k] for k in ("plan", "targets", "slot", "booking", "status")}}


def issue_consent(db: PipelineDatabase, namespace: str, run_id: str, binding: dict[str, Any] | None,
                  seconds: float = PROMOTE_CONSENT_SECONDS, exclusive: bool = False) -> str | None:
    """A one-use confirmation in `namespace` for this run as `binding` reads it now, good for `seconds`; None when
    the binding cannot be read (nothing is offered then). `exclusive`: the run's earlier confirmations in the
    namespace are revoked as this one is written (one transaction), so only the newest screen's button acts."""
    import secrets
    from .telegram_state import initialize, put
    initialize(db)
    if binding is None:
        return None
    token = secrets.token_urlsafe(6)
    with db._conn() as conn:
        if exclusive:
            conn.execute("DELETE FROM telegram_transport WHERE namespace = ? AND json_extract(value, '$.run') = ?",
                         (namespace, run_id))
        put(db, namespace, token, {**binding, "run": run_id, "until": clock.time() + seconds}, conn=conn)
    return token


def take_consent(db: PipelineDatabase, namespace: str, run_id: str, token: str,
                 current: Callable[[], dict[str, Any] | None]) -> str | None:
    """Uses the confirmation up (one statement, so two taps never both act) and says why it no longer stands, or
    None when it confirms this run exactly as `current()` reads it now, within its time."""
    from .telegram_state import initialize
    initialize(db)
    with db._conn() as conn:
        row = conn.execute("DELETE FROM telegram_transport WHERE namespace=? AND key=? RETURNING value",
                           (namespace, token)).fetchone() if token else None
    try:
        held = json.loads(row[0]) if row else None
    except ValueError:
        held = None
    if not isinstance(held, dict) or held.get("run") != run_id:
        return "This confirmation was already used or is no longer valid."
    if clock.time() >= float(held.get("until") or 0):
        return "This confirmation expired."
    now = current()
    if now is None or any(held.get(k) != v for k, v in {**now, "run": run_id}.items()):
        moved = ""
        if now is not None and held.get("slot") and now.get("slot") and held["slot"] != now["slot"]:
            from . import post_schedule   # the one change people puzzle over, named (review N2)
            try:
                moved = f" Its slot is now {post_schedule.fmt(post_schedule.booking_time(now['slot']))}."
            except ValueError:
                moved = ""
        return "The run, its approval, its accounts or its posting plan changed since you confirmed." + moved
    return None


def promotion_consent(db: PipelineDatabase, run_id: str) -> str | None:
    """A one-use confirmation for this run as it is now (_promotion_binding), good for PROMOTE_CONSENT_SECONDS."""
    return issue_consent(db, PROMOTE_CONSENT, run_id, _promotion_binding(db, run_id))


def consume_promotion_consent(db: PipelineDatabase, run_id: str, token: str) -> str | None:
    """Uses the Post for real / Post now confirmation up; why it no longer stands, or None (take_consent)."""
    return take_consent(db, PROMOTE_CONSENT, run_id, token, lambda: _promotion_binding(db, run_id))


ASKED_ACTIONS = ("retryreel", "retrypost", "rebook", "carspace", "carredraw", "npqueue")   # posting_view.ASKED_ACTIONS
SHORT_CONSENT = "short-consent"   # QF-159: one Post Short now confirmation, used once


def _short_binding(db: PipelineDatabase, run_id: str) -> dict[str, Any] | None:
    """What a Post Short now confirmation is for: the approval and bytes it posts (as Post for real binds them), the
    Short's own record (none posted or unknown) and the Shorts setting."""
    base = _promotion_binding(db, run_id)
    if base is None:
        return None
    from .short_upload import copy_states
    shorts = [p.get("status") for p in db.list_publications(run_id) if p.get("channel") == "youtube-shorts"]
    private = copy_states(db, run_id)   # rc90: a private copy that moved on since makes the confirmation stale
    return {**{k: base[k] for k in ("decision", "revision", "card", "fingerprint")}, "shorts": shorts,
            "enabled": bool(config.YOUTUBE_SHORTS), "privacy": config.YOUTUBE_SHORTS_PRIVACY,
            **({"private": private} if private else {})}


def _short_repost_binding(db: PipelineDatabase, run_id: str) -> dict[str, Any] | None:
    """What a "Not there, post it" answer is for (posting_view.short_check_screen): the Post Short now binding and
    the Short's own rows, so a row written since (a re-check, a lookup, another answer) makes the answer stale."""
    base = _short_binding(db, run_id)
    if base is None:
        return None
    return {**base, "rows": [p["id"] for p in db.list_publications(run_id) if p.get("channel") == "youtube-shorts"]}


def earlier_dry_runs(db: PipelineDatabase, listed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The finished dry runs 📚 Review history lists that Reviews does not list as post candidates (`listed`), newest
    first by when they finished: past the window, beyond the cap of three, on a Reviews page that lists reviews
    instead, or held by their own release gate. History keeps Post for real on the page of each one that is
    _postable. One rule, so no finished render is in neither list (QF-154)."""
    shown = {r["run_id"] for r in listed}
    _, approved = history_runs(db)
    earlier = [r for r in approved
               if r.get("status") == "simulated" and r.get("master_video_path") and r["run_id"] not in shown]
    return sorted(earlier, key=_stamp, reverse=True)   # "Newest" opens the one that finished last (QF-155)


def _in_needs_you(db: PipelineDatabase, runs: list[dict[str, Any]]) -> bool:
    """Whether 🔔 Needs you holds an open item for one of these runs (its failure or gate item), so a pointer
    there finds something: a handled item closes (QF-154 review, S2-1)."""
    from . import notifications
    try:
        return any(notifications.has_open(db, f"{kind}:{r['run_id']}") for r in runs for kind in ("fail", "gate"))
    except (sqlite3.Error, AttributeError):
        return False


REMADE_GAP = timedelta(hours=2)   # finished this long after it was created: re-rendered or resumed in place


def finish_label(db: PipelineDatabase, r: dict[str, Any]) -> str:
    """A run's label for a list ordered by when runs finished (QF-156): its created time, as History, its details
    page and the Post confirmation show it; both, "28 Nov 19:58 → 30 Nov 09:58", when it finished REMADE_GAP or
    more after it was created (re-rendered or resumed in place), so a re-rendered run listed first says why.
    Lander ruling, 2026-12-03: below the gap the created time, the same label as everywhere else; the order
    stays by finish time."""
    from .local_time import local, strftime
    label = db.run_label(r["run_id"])
    try:
        made, done = (datetime.fromisoformat(str(r[k])) for k in ("created_at", "updated_at"))
        made_txt, done_txt = (strftime(local(r[k]), "%d %b %H:%M %Z") for k in ("created_at", "updated_at"))
        made_bare = local(r["created_at"]).strftime("%d %b %H:%M")
        remade = done - made >= REMADE_GAP
    except (TypeError, ValueError, KeyError):
        return label
    if not label.endswith(" · " + made_txt):
        return label
    # one zone label, at the end: "28 Nov 19:58 → 30 Nov 09:58 ABT"
    return label[:-len(made_txt)] + f"{made_bare} → {done_txt}" if remade else label


def _capped(db: PipelineDatabase, runs: list[dict[str, Any]], held=None) -> list[str]:
    """Up to POINTER_SHOWN labels (by finish time), then "and N more" (the dashboard's capped-list rule). With
    `held`, a held run's label ends "· held" and "and N more" says how many of those are held (QF-156)."""
    mark = held or (lambda r: False)
    lines = [f"  • {html.escape(finish_label(db, r))}" + (" · held" if mark(r) else "") for r in runs[:POINTER_SHOWN]]
    rest = runs[POINTER_SHOWN:]
    hidden = sum(1 for r in rest if mark(r))
    return lines + ([f"  • and {len(rest)} more" + (f", {hidden} held" if hidden else "")] if rest else [])


POINTER_SHOWN = 3  # labels a Reviews pointer names before "and N more" (the dashboard's capped-list rule)


def reviews_pointers(
    db: PipelineDatabase, listed: list[dict[str, Any]]
) -> tuple[list[str], list[list[dict[str, str]]]]:
    """The lines Reviews ends with, so it is never a dead end (QF-154): renders that stopped after rendering (the
    release gate, mostly) and the finished dry runs Reviews does not list as post candidates (`listed`), which
    History keeps. Lines and buttons; none of the buttons approves anything."""
    lines: list[str] = []
    buttons: list[list[dict[str, str]]] = []
    stopped = stopped_after_render(db)
    if stopped:
        n, gate = len(stopped), sum(1 for r in stopped if _held_by_release_gate(r))
        what = (f"{n} blocked at the release gate" if gate == n else
                f"{n} stopped after rendering" + (f" ({gate} at the release gate)" if gate else ""))
        where = "see 🔔 Needs you" if _in_needs_you(db, stopped) else "their Details say why"
        lines += ["", f"⛔ {what} · {where}"] + _capped(db, stopped)
        buttons.append([{"text": "⛔ Newest blocked run" if gate == n else "⛔ Newest stopped run",
                         "callback_data": f"chist:{db.run_key(stopped[0]['run_id'])}"}])
    earlier = earlier_dry_runs(db, listed)
    if earlier:
        # "finished", not "earlier": a dry run of the last two days is listed here too when Reviews lists reviews
        # instead, or when its release gate held it (QF-155)
        n, held = len(earlier), sum(1 for r in earlier if not _postable(r, db))
        where = ("Post for real is on each one's page" if not held else
                 f"Post for real is on each one's page, except the {held} held by the release gate" if held < n else
                 "the release gate held " + ("it: its page says why" if n == 1 else "them: their pages say why"))
        lines += ["", f"{n} finished dry run{'s' if n != 1 else ''} · in 📚 History",
                  f"<i>Not listed here as post candidates; {where}.</i>"]
        lines += _capped(db, earlier, held=lambda r: not _postable(r, db))   # "· held" on each held one (QF-156)
        newest = earlier[0]
        buttons.append([{"text": ("🚀" if _postable(newest, db) else "📄") + " Newest dry run",
                         "callback_data": f"chist:{db.run_key(newest['run_id'])}"}])
    return lines, buttons


# Whether the runs this process starts are dry runs, recorded when the bot or the daemon starts (QF-47: the docs
# said production was a dry run while it posted live; the masthead now says which, from the process itself).
RUNS_DRY_KEY = "process_runs_dry"


def record_run_mode(db: PipelineDatabase, dry_run: bool) -> None:
    """Keeps the starting process's run mode for the dashboard masthead; never stops a start."""
    try:
        db.set_setting(RUNS_DRY_KEY, "true" if dry_run else "false")
    except (sqlite3.Error, OSError, AttributeError) as e:  # a stand-in database without settings
        log.debug("Run mode not recorded: %s", e)


def runs_are_dry(db: PipelineDatabase) -> bool:
    """Whether the runs of the service on this database are dry runs: the mode its bot or daemon recorded at its
    start, else the bot's setting (BOT_RUNS_DRY)."""
    from . import config
    try:
        recorded = db.get_setting(RUNS_DRY_KEY)
    except (sqlite3.Error, OSError, AttributeError):
        recorded = None
    return {"true": True, "false": False}.get(recorded or "", bool(config.BOT_RUNS_DRY))


def voice_gate_lines(db: PipelineDatabase) -> list[str]:
    """The status screen's voice section while VOICE_REQUIRE_LICENSED=false on a service whose runs are real
    (QF-127): one line saying the licence gate is off and how to turn it on. Nothing on a dry-run service."""
    from . import voice_licence
    note = voice_licence.gate_off_note(dry=runs_are_dry(db))
    return [f"🚨 <b>Licence alert:</b> {html.escape(note)}"] if note else []


def run_mode_label(db: PipelineDatabase) -> str:
    """"📡 LIVE posting" or "🧪 dry run" for the masthead; "" before a bot or daemon recorded its mode."""
    try:
        recorded = db.get_setting(RUNS_DRY_KEY)
    except (sqlite3.Error, OSError, AttributeError):
        return ""
    return {"false": "📡 LIVE posting", "true": "🧪 dry run"}.get(recorded or "", "")


def dashboard_text_and_buttons(db: PipelineDatabase, next_run: Optional[str] = None, assets_dir: Path = ASSETS_DIR) -> Tuple[str, List[List[Dict[str, str]]]]:
    """What needs you first (reviews, proposals, problems), then the state of production."""
    e = html.escape
    paused = is_paused(db)
    topics = db.list_all_topics()
    queued = [t for t in topics if t.get("status") == "queued"]
    states = intakes(db, queued, wait=count_wait(), assets_dir=assets_dir)   # None: still being counted (QF-115)
    holds = db.topic_holds()   # queued topics production will not pick now, and why
    pending, timed_out = reviews_waiting(db)
    try:
        from . import improve
        waiting_proposals = [p for p in improve.proposals(db) if p["status"] == "ready"]
    except Exception:
        waiting_proposals = []
    from . import accounts
    account_problems = accounts.cached(db).get("problems") or []
    next_t = None
    try:
        next_t = next_topic(db, assets_dir)
    except Exception:
        pass
    next_serial = next((i for i, t in enumerate(topics, 1) if next_t and t["id"] == next_t["id"]), None)
    # what Render now starts (item (3)); while a set ahead of it is counted, nothing yet (the screen says so)
    offer, offer_counting = render_offer(db, assets_dir) if next_t else (None, False)
    offer_serial = next((i for i, t in enumerate(topics, 1) if offer and t["id"] == offer["id"]), None)

    needs = []
    if pending:  # one run a line (two titles shared a line: 2026-10-25 overhaul)
        needs.append(f"🎬 <b>{len(pending)} review{'s' if len(pending) != 1 else ''} waiting</b>\n"
                     + "\n".join(f"  • {e(db.run_label(p['run_id']))}" for p in pending[:3])
                     + (f"\n  • and {len(pending) - 3} more" if len(pending) > 3 else ""))
    if timed_out:  # their topics wait for this decision instead of being made again
        needs.append(f"⌛ <b>{len(timed_out)} review{'s' if len(timed_out) != 1 else ''} timed out</b> · resend it from Reviews to decide it\n"
                     + "\n".join(f"  • {e(db.run_label(r['run_id']))}" for r in timed_out[:2]))
    if waiting_proposals:
        needs.append(f"🧭 <b>{len(waiting_proposals)} improvement proposal(s)</b> — /improve")
    if account_problems:
        needs.append("⚠️ " + e(account_problems[0]))
    from . import provider_status
    needs += provider_status.dashboard_lines()  # a provider shut by a limit or cap, said here not only in the log
    if low := low_queue(db, states, holds):   # rc92: said while there is still time to add ideas or pictures
        needs.append("📋 " + low)
    # a failed run's reason in its words (UI-01h): its item offers Re-render, not Edit
    from .hold_advice import FAILED, for_surface
    recent = db.list_recent_runs(limit=1)
    active = db.get_active_progress() if hasattr(db, "get_active_progress") else None
    late = rerenderable(db) if not active else None
    late = None if late and version_wait(db, late["run_id"]) else late   # its own item asks for it again
    if late and not (recent and late["run_id"] == recent[0]["run_id"]):
        # A run that failed after its video was made is waiting for a decision too, even when a later run
        # (a cancelled scheduled one) is the latest: the panel said "Nothing needs you" above a Re-render
        # button (2026-10-24).
        reason = short_reason(for_surface(late.get("error") or "", FAILED), limit=1200)
        what = {"rejected": "Rejected, can be made again",
                "regenerate": "Sent back to Regenerate; its new version did not start",
                "timed_out": "Stopped at its deadline, files kept"}.get(late.get("status"), "")
        if not what:  # said as it stopped: before or after its video was made
            what = "Failed after rendering" if late.get("master_video_path") else "Failed after its fact check"
        # The run id in code, not italics: Telegram linked its digits as a phone number (2026-10-24).
        needs.append(f"🔁 <b>{what}</b>\n  • {e(db.run_label(late['run_id']))}\n  <code>{e(late['run_id'])}</code>"
                     + (f"\n<blockquote expandable>{e(reason)}</blockquote>" if reason else ""))
    if recent and recent[0].get("status") in STOPPED:
        # Which run, on one line; the whole reason folded underneath (it was cut off mid-sentence:
        # operator, 2026-10-23).
        reason = short_reason(for_surface(recent[0].get("error") or "", FAILED), limit=1200)
        heading = "⏱ <b>Last run stopped at its deadline</b>" if recent[0]["status"] == "timed_out" else "❌ <b>Last run failed</b>"
        needs.append(f"{heading}\n  • {e(db.run_label(recent[0]['run_id']))}\n  <code>{e(recent[0]['run_id'])}</code>"
                     + (f"\n<blockquote expandable>{e(reason)}</blockquote>" if reason else ""))

    from . import config
    from .bot_identity import tag
    try:
        from .release_info import release_label
        release = release_label()
    except Exception:  # the dashboard never fails over a version label
        release = None
    # rc92: which bot this is, and whether it posts, is every card's first line (bot_identity.first_line); a bot of
    # neither identity says so here, with its run mode
    known = bool(tag(config.TELEGRAM_BOT_TOKEN))
    mode = "" if known else run_mode_label(db)
    lines = [" · ".join([DASHBOARD_HEADING] + ([] if known else ["IDENTITY UNVERIFIED"])
                        + ([e(release)] if release else []) + ([f"<b>{mode}</b>"] if mode else [])), ""]
    lines += [x for x in (today.line(db), agent_line(db)) if x] + [""]
    # The clean chat (UI-01b): what needs you is the pinned notifications panel's (its condition items); the
    # dashboard keeps the state of production, so the two never repeat each other. The decided review's receipt
    # is an info item and 📜 History.
    clean = config.TELEGRAM_CLEAN_CHAT
    # A blank line between items: they ran together (operator, 2026-10-25).
    if not clean:
        lines += (["<b>Needs you</b>"] + [ln for item in needs for ln in (item, "")]) if needs else ["✅ <b>Nothing needs you right now.</b>", ""]
    outcome = None if clean else last_review_outcome(db)
    if outcome:  # the decided review's receipt lives here, so the chat keeps one panel
        lines += [outcome, ""]
    # One fact a line (the 2026-10-25 overhaul): the schedule, what is being made, the queue, the next slot.
    lines.append("<b>Production</b>")
    state, _ = schedule_state(db, next_run)   # QF-221: on demand, paused or active, as it is
    lines.append(state.replace("paused", "<b>paused</b>")
                 + (f" · next run {e(next_run)}" if next_run and next_run != ON_DEMAND and not paused else ""))
    if active:
        lines.append(making_line(db, active))
    lines.append(queue_line(states, holds))
    if next_t:
        lines.append(f"➡️ Next up: <b>{f'{next_serial}. ' if next_serial else ''}{e(next_t['title'])}</b>")
        lines += [line for line in (anniversaries.card_line(next_t),) if line]   # the anniversary calendar
        if offer and (offer["id"] != next_t["id"] or offer_day(offer)):
            # Render now names the first topic whose photos are ready
            lines.append(offer_line(offer, offer_serial, assets_dir))
        elif offer_counting and states is not None:   # (the queue line says it when the queued sets are counted)
            lines.append(f"🖼 Render: {COUNTING_POOLS}")
        elif not offer and not offer_counting and not active:
            lines.append("🖼 " + no_offer_words(held_ready(db, queued, holds, assets_dir)))
    booked = db.list_scheduled_posts(("pending", "waiting", "posting"))   # QF-69b: an upload in flight still waits
    lines.append("🗓 Posting: " + e(next_slot_line(db, booked)))
    lines += ["", "<b>This month</b>", spend_summary(db).replace("💳 This month · ", "💳 ")]
    lines += ["", "<b>Last 7 days</b>", health_line(db).replace("Last 7 days · ", "").replace(" · median", "\n⏱ median")]
    beat = heartbeat_line(db, on_demand=next_run == ON_DEMAND)
    if beat:  # the daily heartbeat lives on the panel, not in its own message (operator, 2026-10-25)
        lines.append(beat)
    from .backup_health import dashboard_line
    stale = dashboard_line()  # only while a backup or drill is overdue (QF-72); /status always has the line
    if stale:
        lines.append(stale)
    digest, digest_error = (None, "") if clean else _digest_record(db)
    if digest:
        lines.append(f"📰 This week's digest is ready ({e(digest['label'])})")
    elif digest_error:
        lines.append(f"📰 {digest_error}")

    waiting_reviews = len(pending) + len(timed_out)  # timed-out reviews are decisions waiting too
    row1 = []  # what waits for a decision; Reviews itself is counted on its own button below
    if waiting_proposals and not clean:
        row1.append({"text": f"🧭 Proposals ({len(waiting_proposals)})", "callback_data": "cimprove:"})
    candidates = post_candidates(db, limit=1) if not (active or clean) else []
    if candidates:  # a finished dry run can be posted for real from here (asked to confirm first)
        # The run is named with what needs you, not squeezed into the button (operator, 2026-10-24).
        candidate_line = f"🚀 <b>Post candidate</b>\n  • {e(db.run_label(candidates[0]['run_id']))}"
        needs_index = lines.index("<b>Needs you</b>") + 1 if "<b>Needs you</b>" in lines else None
        if needs_index is None:
            lines[0:2] = [lines[0], "", "<b>Needs you</b>", candidate_line, ""]
            lines.remove("✅ <b>Nothing needs you right now.</b>")
        else:
            lines[needs_index:needs_index] = [candidate_line, ""]
        row1.append({"text": "🚀 Post for real", "callback_data": f"postreal:{db.run_key(candidates[0]['run_id'])}"})
    if late and not clean:   # the clean chat: the late failure's item carries Re-render
        # A run that failed after its video was made (the release gate, say) is made again in place. Not only
        # the latest run: a cancelled scheduled run hid the button for the run that mattered (2026-10-24).
        verb = "Make again" if late.get("status") in ("rejected", "regenerate") else "Re-render"  # rejected: regenerated with the reason given
        # The run is named in Needs you above; the button is the verb (a name on it ran past 28 characters).
        row1.append({"text": f"🔁 {verb}", "callback_data": f"rerender:{db.run_key(late['run_id'])}"})
    if digest or digest_error:
        row1.append({"text": "📰 Weekly digest", "callback_data": "cdigest:"})
    try:   # QF-215: the card check the week's count is about opens from here (a safety finding first)
        from . import improve
        focus = improve.card_check_focus(db, (datetime.now(UTC) - timedelta(days=7)).isoformat())
    except Exception as exc:  # noqa: BLE001 - the dashboard is drawn without it
        log.info("Card-check focus unavailable: %s", exc)
        focus = None
    if focus:
        row1.append({"text": f"🔎 Card checks #{db.run_key(focus)}", "callback_data": f"chist:{db.run_key(focus)}"})
    buttons = [row1] if row1 else []
    # The button names the topic it starts by its number (QF-173): the first whose photos are ready (render_offer); an
    # empty queue, or one without a ready set, has no Render
    render_btn = ({"text": "⚡ Progress", "callback_data": "cprog:"} if active else
                  offer_button(offer, offer_serial, "⚡ Render") if offer else None)
    # One action per topic: when the offered topic is the one Re-render / Make again above is for, Render now
    # would make it a second way (operator, 2026-10-25). The Queue still starts it afresh.
    same_topic = bool(late and offer and not active and late.get("topic_id") == offer.get("id"))
    # The sections of the studio, two a row, in the order of a day's work (the 2026-10-25 overhaul): make,
    # review and post, then the material, then the health of the whole. Ideas live under Queue, Covers and
    # uploads under Pictures, accounts, jobs, alerts and the digest under Status.
    from .telegram_ui import counted
    reviews_btn = {"text": counted("🎬 Reviews", waiting_reviews), "callback_data": "creviews:"}
    if waiting_reviews:  # what needs you leads: Reviews heads the first row while any wait
        row1.insert(0, reviews_btn)
        buttons = [row1]
    sections = ([] if same_topic or render_btn is None else [render_btn]) + [{"text": "📋 Queue", "callback_data": "qrefresh:"}]
    sections += [] if waiting_reviews else [reviews_btn]
    sections += [{"text": counted("🗓 Posting", len({p["run_id"] for p in booked})), "callback_data": "cposts:"},
                 {"text": "🖼 Pictures", "callback_data": "cimages:"}, {"text": "🎵 Music", "callback_data": "cmusic:"},
                 {"text": "📊 Status", "callback_data": "cstat:"}]
    buttons += [sections[i:i + 2] for i in range(0, len(sections), 2)]
    # rc92: Pause beside Help, never alone in a row
    buttons.append([{"text": "▶️ Resume" if paused else "⏸ Pause", "callback_data": "cresume:" if paused else "cpause:"},
                    {"text": "❓ Help", "callback_data": "chelp:Everyday"}])
    return "\n".join(lines), buttons


def still_to_post(booked: List[Dict[str, Any]]) -> str:
    """'still to post: 1 Reel, 2 carousels, from 3 episodes': what waits, by kind, at any time."""
    if not booked:
        return "nothing waiting to post"
    names = {"reel": ("Reel", "Reels"), "carousel": ("carousel", "carousels")}
    counts: Dict[str, int] = {}
    for p in booked:
        counts[p["kind"]] = counts.get(p["kind"], 0) + 1
    parts = [f"{n} {names.get(k, (k, k + 's'))[n != 1]}" for k, n in sorted(counts.items(), key=lambda x: list(names).index(x[0]) if x[0] in names else 9)]
    episodes = len({p["run_id"] for p in booked})
    return "still to post: " + ", ".join(parts) + f", from {episodes} episode{'s' if episodes != 1 else ''}"


# A run in one of these is still going or still waits for someone; any other last run is over
LIVE_RUN_STATUSES = {"producing", "pending", "started", "pending_approval", "approved", "scheduled", "publishing",
                     "publish_unknown"}


def stale_topics(db: PipelineDatabase) -> Dict[str, str]:
    """Topics still marked in production whose newest run is over: sent back to Regenerate with no new version,
    rejected, failed or cancelled. {topic_id: that run's status}. They could not be restored (/queue requeue
    refused an in-production topic) and the dashboard stops offering a Re-render after RERENDER_HOURS, so
    Antikythera sat out of the queue from 25 Oct (operator, 2026-10-27)."""
    out: Dict[str, str] = {}
    marked = [t for t in db.list_all_topics() if t.get("status") == "in_production"]
    if not marked:
        return out
    queued = set(queued_run_ids(db))   # U-26: a topic whose new version waits for the run slot is held by it
    with db._conn() as conn:
        for t in marked:
            row = conn.execute("SELECT run_id, status FROM runs WHERE topic_id = ? AND status <> ? ORDER BY rowid "
                               "DESC LIMIT 1", (t["id"], WAITED)).fetchone()
            if row and row["status"] not in LIVE_RUN_STATUSES and row["run_id"] not in queued:
                out[t["id"]] = row["status"]
    return out


STALE_WORDS = {"regenerate": "sent back to Regenerate; its new version never started", "rejected": "its last run was rejected",
               "failed": "its last run failed", "cancelled": "its last run was cancelled", "timeout": "its review timed out"}


RESEARCH_WAIT = "research-wait"   # rc89: the item of a run, or a batch, a Wikimedia hold keeps from being made


def version_wait(db: PipelineDatabase, run_id: str) -> bool:
    """Whether the item that a new version (or the Re-render) of `run_id` waits for Wikimedia is open, its topic as it
    was then (notifications.version_waits): it has the button that asks for it again, so the panel says it once, and
    Queue says the same (main._waits_for_research)."""
    from . import notifications
    return bool(run_id) and run_id in notifications.version_waits(db)


def stale_words(db: PipelineDatabase, topic_id: str, status: str) -> str:
    """Why a topic still marked in production is over, for Queue (`status`: stale_topics')."""
    if status == "regenerate":
        with db._conn() as conn:
            row = conn.execute("SELECT run_id FROM runs WHERE topic_id = ? AND status <> ? ORDER BY rowid DESC LIMIT 1",
                               (topic_id, WAITED)).fetchone()
        if row and version_wait(db, row["run_id"]):
            return "sent back to Regenerate; its new version waits for Wikimedia (ask again from Notifications)"
    return STALE_WORDS.get(status, "its last run is over")


def next_slot_line(db: PipelineDatabase, booked: List[Dict[str, Any]]) -> str:
    """'next free Reel slot Wed 28 Oct 17:00 MDT · still to post: 3 carousels, from 3 episodes'. The slot is the
    first one with no Reel in it; what waits is counted apart, by kind: "next Reel slot ... 3 episode(s) booked"
    read as three episodes booked into a slot that Slots showed free (operator, 2026-10-27)."""
    from . import cadence, post_schedule
    try:
        taken = cadence.taken(db, booked)
        slot = post_schedule.fmt(post_schedule.next_reel_slot(datetime.now(timezone.utc), taken))
    except Exception:  # an unreadable booking or a schedule misconfiguration never breaks the dashboard
        return still_to_post(booked)
    return f"next free Reel slot {slot} · {still_to_post(booked)}"


HEARTBEAT_KEY = "heartbeat_at"
DIGEST_KEY = "weekly_digest"


def _recorded_time(value: object) -> datetime | None:
    """An offset is needed to establish the age of a saved measurement."""
    if not isinstance(value, str):
        return None
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        return None
    return when if when.tzinfo else None


HEARTBEAT_DUE = timedelta(hours=26)   # the heartbeat beats daily: older than this, the next one is overdue


def heartbeat_line(db: PipelineDatabase, on_demand: bool = False) -> Optional[str]:
    """The daily heartbeat's line on the dashboard (it replaced a message that repeated the full status: operator,
    2026-10-25). It says when the daemon last beat, never that it is running now (QF-221: a 20-hour-old heartbeat
    said "daemon running"); an overdue one says so, except in a process with no schedule (`on_demand`)."""
    at = db.get_setting(HEARTBEAT_KEY)
    if at is None:
        return None
    when = _recorded_time(at)
    if when is None or when > datetime.now(UTC):
        return "💓 Heartbeat time unreadable"
    from .local_time import show
    if datetime.now(UTC) - when > HEARTBEAT_DUE:
        due = None if on_demand else _beat_expected_by(db, when)
        if due is not None and datetime.now(UTC) <= due:   # a daemon that stayed up since after its last beat
            up = _recorded_time(db.get_setting(DAEMON_UP_KEY))
            nxt = show(due - BEAT_GRACE, '%a %H:%M %Z')
            return (f"💓 Last heartbeat {html.escape(show(at, '%a %d %b %H:%M %Z'))} · daemon up since "
                    f"{html.escape(show(up, '%a %H:%M %Z'))}, next beat {html.escape(nxt)}")
        return None if on_demand else (f"⚠️ Last heartbeat {html.escape(show(at, '%a %d %b %H:%M %Z'))}: overdue, "
                                       "the daemon may not be running")
    return f"💓 Last heartbeat {html.escape(show(at, '%a %H:%M %Z'))}"


def record_heartbeat(db: PipelineDatabase) -> None:
    from datetime import datetime, timezone
    db.set_setting(HEARTBEAT_KEY, datetime.now(timezone.utc).isoformat())


# The first daemon start since the last daily beat that stayed up DAEMON_UP_AFTER (main: a job that many minutes
# after the start). Its own key: the overdue rule stays on the daily beat (HEARTBEAT_KEY). A daemon restarted after
# its beat time (17 Dec: down 09:31-16:58 UTC over the 08:00 beat) is not "overdue" until its first scheduled beat
# since that start has had its grace; a daemon that keeps restarting without staying up, or whose daily job never runs,
# still goes overdue (the first start kept is the earliest since the beat, so restarts never move it on).
DAEMON_UP_KEY = "daemon_up_since_beat"
DAEMON_UP_AFTER = timedelta(minutes=10)
BEAT_GRACE = timedelta(hours=1)        # main's heartbeat job may run this late (it has no misfire limit)


def record_daemon_up(db: PipelineDatabase, started: datetime) -> None:
    """A daemon started at `started` stayed up (DAEMON_UP_AFTER): kept unless a start since the last daily beat is
    kept already (the earliest stands)."""
    beat = _recorded_time(db.get_setting(HEARTBEAT_KEY))
    kept = _recorded_time(db.get_setting(DAEMON_UP_KEY))
    if kept is not None and (beat is None or kept > beat):
        return
    db.set_setting(DAEMON_UP_KEY, started.astimezone(UTC).isoformat())


def _beat_expected_by(db: PipelineDatabase, beat: datetime) -> datetime | None:
    """When the daily beat is due at the latest for a daemon that stayed up since after `beat`: its first scheduled
    beat (HEARTBEAT_TIME in TIMEZONE) after the kept start, plus BEAT_GRACE; None without such a start."""
    from . import config
    from .local_time import local
    up = _recorded_time(db.get_setting(DAEMON_UP_KEY))
    if up is None or up <= beat:
        return None
    try:
        hour, minute = (int(x) for x in str(config.HEARTBEAT_TIME).split(":"))
    except ValueError:
        return None
    start = local(up)
    first = start.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if first <= start:
        first += timedelta(days=1)
    return first.astimezone(UTC) + BEAT_GRACE


def _digest_record(db: PipelineDatabase) -> tuple[dict[str, str] | None, str]:
    """The current digest, or the reason the Digest screen cannot show one."""
    raw = db.get_setting(DIGEST_KEY)
    if raw is None:
        return None, ""
    try:
        record = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        record = None
    if not isinstance(record, dict):
        return None, "Weekly digest unavailable. Saved record unreadable."
    when = _recorded_time(record.get("at"))
    if when is None:
        return None, "Weekly digest unavailable. Saved timestamp unreadable."
    age = datetime.now(UTC) - when
    if age < timedelta(0):
        return None, "Weekly digest unavailable. Saved timestamp is in the future."
    if age > timedelta(days=7):
        return None, ""
    if not _sendable(record.get("text")):
        return None, "Weekly digest unavailable. Saved text unreadable."
    if not _sendable(record.get("label")):   # the saved time names it (TG-G4 review S2-3)
        from .local_time import show
        record["label"] = show(when, "%a %d %b")
    return record, ""


def _sendable(text: object) -> bool:
    """Text Telegram can carry: a non-blank string that encodes as UTF-8 (an unpaired surrogate does not)."""
    if not isinstance(text, str) or not text.strip():
        return False
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def weekly_digest(db: PipelineDatabase) -> Optional[Dict[str, str]]:
    """A readable, current digest for the Dashboard and its ready notification."""
    return _digest_record(db)[0]


def record_weekly_digest(db: PipelineDatabase, text: str) -> None:
    """Keeps the digest for the dashboard's 📰 Weekly digest panel (it was its own message for a week)."""
    from datetime import datetime, timezone
    from .local_time import show
    now = datetime.now(timezone.utc).isoformat()
    db.set_setting(DIGEST_KEY, json.dumps({"text": text, "at": now, "label": show(now, "%a %d %b")}))


STARTED_MARKS = ("🟢 Daemon started", "🟢 Bot started")   # the startup card's own line (startup_dashboard_card)


def startup_dashboard_card(db: PipelineDatabase, mode: str = "bot", time_str: Optional[str] = None,
                           timezone_str: Optional[str] = None, assets_dir: Path = ASSETS_DIR) -> Tuple[str, List[List[Dict[str, str]]]]:
    """Keep the dashboard heading, with startup state in its body."""
    from .local_time import zone_label   # the operator's zone by its label (TIMEZONE_LABEL), another by its name
    zone = zone_label() if timezone_str and timezone_str == config.TIMEZONE else (timezone_str or "UTC")
    started = (f"{STARTED_MARKS[0]}: daily run at {html.escape(time_str or '09:00')} {html.escape(zone)}"
               if mode == "daemon" else f"{STARTED_MARKS[1]} (commands and reviews; no scheduled runs)")
    # QF-221: the bot alone has no scheduler, so its card says "On demand", never "Schedule active"
    text, buttons = dashboard_text_and_buttons(db, None if mode == "daemon" else ON_DEMAND, assets_dir=assets_dir)
    heading, _, body = text.partition("\n\n")
    return heading + "\n\n" + started + "\n\n" + body, buttons


RUN_STARTING_KEY = "run_starting"  # the topic a queue Render just started, until its worker marks it
RUN_STARTING_SECONDS = 15 * 60     # a backstop only: the run's end (or its own run record) ends the record (QF-173 F5)


def mark_run_starting(db, topic_id: str) -> str:
    """Records the topic a Render (or a batch's first episode) is starting; returns the record, for end_run_starting."""
    record = json.dumps({"topic": topic_id, "at": clock.time()})
    db.set_setting(RUN_STARTING_KEY, record)
    return record


def end_run_starting(db, started_before: float | None = None, record: str | None = None) -> bool:
    """Ends the "starting" record when the run it stands for has ended (QF-173 F5: a run that ended at once, not
    ready, refused or crashed, left every Render refused as "already starting" for 15 minutes). `started_before`: only
    a record written before that time (one written later is a newer Render's, still starting); `record`: only that
    exact record. The record is replaced only if it is still the one read (a newer Render's is never lost)."""
    current = db.get_setting(RUN_STARTING_KEY) or ""
    try:
        at = float(json.loads(current or "{}").get("at") or 0)
    except (ValueError, TypeError, AttributeError):
        at = 0.0
    if not current or current == "{}" or (record is not None and current != record) or (
            started_before is not None and at > started_before):
        return False
    conn_of = getattr(db, "_conn", None)
    if conn_of is None:   # a settings stand-in
        db.set_setting(RUN_STARTING_KEY, "{}")
        return True
    with conn_of() as conn:
        return conn.execute("UPDATE settings SET value = '{}' WHERE key = ? AND value = ?",
                            (RUN_STARTING_KEY, current)).rowcount == 1


def topic_refs(args: str) -> List[str]:
    """Topic references in a /queue argument: numbers or ids separated by spaces or commas, and number ranges
    ("7-9"; at most 50 a range). One reference for anything else."""
    out: List[str] = []
    for part in re.split(r"[\s,]+", (args or "").strip()):
        m = re.fullmatch(r"(\d+)-(\d+)", part)
        if m and int(m.group(1)) <= int(m.group(2)) <= int(m.group(1)) + 49:
            out += [str(n) for n in range(int(m.group(1)), int(m.group(2)) + 1)]
        elif part:
            out.append(part)
    return out


def carousel_preview_screen(db: PipelineDatabase, args: str, preview: Callable[[str], dict[str, Any]] | None,
                            send_photo: SendPhoto | None) -> Any:
    """ccar:<run>[:<page>]: a review's or a booked episode's carousel as it would post (QF-81), drawn by `preview`
    (main.PipelineCoordinator.preview_carousel: both copies, audited as at its slot, reused while nothing changed).
    Page 0 is both copies on one sheet (Instagram above, Facebook's grid copy below) with the verdict and every
    finding; page n is Instagram's slide n with its alt text (and Facebook's, where it differs). In the one panel."""
    from .carousel_lazy import SHEET, STAGE, summary
    nl = chr(10)
    ref, _, page_arg = args.strip().partition(":")
    if preview is None:
        return "🖼 The carousel preview works while the bot or daemon is running.", [[HOME]]
    run_id = db.resolve_run(ref)
    status = (db.get_run(run_id) or {}).get("status")   # once its review is decided it was opened from its Posting page
    decided = status not in (None, "pending_approval")
    episode = [[{"text": "🗓 Episode", "callback_data": f"cpost:{ref}"}]] if decided else []
    try:
        record = preview(run_id)
    except ValueError as e:
        return "🖼 <b>Carousel preview</b>" + nl * 2 + html.escape(str(e)), episode + [[HOME]]
    stage = Path(record["run_dir"]) / STAGE
    slides = (record.get("slides") or {}).get("carousel") or []
    alts = record.get("alts") or {}
    label = html.escape(db.run_label(run_id))
    verdict = carousel_preview_verdict(record)
    found = summary(record, limit=500)
    if not slides:
        text = f"🖼 <b>Carousel preview</b> · {label}" + nl * 2 + verdict + (nl * 2 + html.escape(found) if found else "")
        return text, episode + [[HOME]]
    page = min(int(page_arg), len(slides)) if page_arg.isdigit() else 0
    buttons = pager(f"ccar:{ref}:", page, len(slides) + 1) + episode
    if page == 0:
        path = stage / SHEET
        caption = (f"🖼 <b>Carousel preview</b> · {label}" + nl + verdict + nl
                   + f"{len(slides)} slides: Instagram above, Facebook's grid copy below; ▶ for each slide and its "
                   "alt text." + (nl * 2 + html.escape(found) if found else ""))
    else:
        path = stage / "carousel" / slides[page - 1]["name"]
        ig = (alts.get("carousel") or [""] * len(slides))[page - 1]
        fb_alts = alts.get("carousel_fb") or []
        fb = fb_alts[page - 1] if page - 1 < len(fb_alts) else ig
        caption = (f"🖼 <b>Slide {page} of {len(slides)}</b> · {label}" + nl
                   + f"Alt text (Instagram): {html.escape(ig or 'none')}"
                   + (nl + f"Alt text (Facebook): {html.escape(fb)}" if fb != ig else ""))
    # Whole: send_photo fits a caption on its displayed text, its tags closed (QF-216 review F1: a raw slice of this
    # HTML cut the Facebook alt text, and could cut inside an entity)
    if send_photo is not None and path.is_file() and send_photo(path, caption, buttons):
        return ""
    return caption, buttons + [[HOME]]


def carousel_preview_verdict(record: dict[str, Any]) -> str:
    """Whether the drawing would post, in the preview's words (the dashboard's preview and the review panel's)."""
    held = record.get("held")
    return (f"⛔ Held: {html.escape(str(held)[:300])}. It will not post like this." if held else
            "✅ Its checks pass: this is what posts when it takes its carousel slot.")


def carousel_preview_pages(db: PipelineDatabase, ref: str, preview: Callable[[str], dict[str, Any]] | None) -> dict[str, Any]:
    """The review panel's carousel preview (UI-01g): the same drawing as ccar (`preview`, QF-81), as that panel's
    pages: both copies on one sheet with the verdict and every finding, then each Instagram slide with its alt text
    (and Facebook's, where it differs). {"pages": [{"path", "caption"}], "note": what to say when there is no
    picture to show}. Draws nothing in Telegram."""
    from .carousel_lazy import SHEET, STAGE, summary
    nl = chr(10)
    if preview is None:
        return {"pages": [], "note": "The carousel preview works while the bot or daemon is running."}
    try:
        record = preview(db.resolve_run(ref.strip()))
    except ValueError as e:
        return {"pages": [], "note": html.escape(str(e))}
    stage = Path(record["run_dir"]) / STAGE
    slides = (record.get("slides") or {}).get("carousel") or []
    alts = record.get("alts") or {}
    verdict = carousel_preview_verdict(record)
    found = summary(record, limit=500)
    pages: list[dict[str, str]] = []
    if slides and (stage / SHEET).is_file():
        pages.append({"path": str(stage / SHEET), "caption": verdict + nl + f"{len(slides)} slides: Instagram above, "
                      "Facebook's grid copy below; ▶ for each slide and its alt text."
                      + (nl * 2 + html.escape(found) if found else "")})
    for n, slide in enumerate(slides, 1):
        path = stage / "carousel" / slide["name"]
        if not path.is_file():
            continue
        ig = (alts.get("carousel") or [""] * len(slides))[n - 1]
        fb_alts = alts.get("carousel_fb") or []
        fb = fb_alts[n - 1] if n - 1 < len(fb_alts) else ig
        pages.append({"path": str(path), "caption": f"Slide {n} of {len(slides)}" + nl
                      + f"Alt text (Instagram): {html.escape(ig or 'none')}"
                      + (nl + f"Alt text (Facebook): {html.escape(fb)}" if fb != ig else "")})
    return {"pages": pages, "note": verdict + (nl * 2 + html.escape(found) if found else "")}


NOTICES_SHOWN = 10   # lines a page of 📊 Status › 🗒️ What happened, each with its number
NOTICE_STATES = {"open": "on the pinned card", "handled": "dealt with", "dismissed": "dismissed",
                 "dropped": "dropped from the pinned card", "resolved": "dealt with",
                 "expired": "left the pinned card by its time"}


def _service_seen(db) -> None:
    """The operator opened 🗓 Posting or 📚 History (a tap or a typed command): the clean chat's "Back online" item,
    which asks for that look after an outage, is dealt with (UI-01g, operator 2026-11-14). The screen is drawn
    whether or not the item could be closed."""
    if not config.TELEGRAM_CLEAN_CHAT:
        return
    try:
        from . import notifications as notes
        notes.service_seen(db)
    except (sqlite3.Error, OSError) as e:  # the item stays open and says so; the screen asked for comes first
        log.warning("Could not close the Back online item: %s", e)


def notices_screen(db, args: str = "") -> tuple[str, list[list[dict[str, str]]]]:
    """📊 Status › 🗒️ What happened (rc92; Notices before): every message of the last 90 days, newest first, the silent
    ones that were on no card included; a number opens one whole ("i<id>"), "p<n>" another page. `/alerts clear` is
    Dismiss all info (Undo for 30 s)."""
    from . import notifications as notes
    from .telegram_ui import title, with_nav
    word, _, rest = (args or "").strip().partition(" ")
    note = ""
    if word.lower() == "clear":
        ids = notes.dismiss_all_info(db)
        note = (f"✅ {len(ids)} info dismissed from the panel. Undo there for {notes.UNDO_SECONDS} s, or restore "
                "them below." if ids else "There was no info to dismiss.")
    elif word.lower() == "restore" and rest.strip().isdigit():
        note = {notes.RESTORED: "↩️ Back in the panel.",   # QF-200: what happened, never a restore that did not
                notes.PANEL_FULL: "The panel is full of items that need you, so this one stays here, out of the panel.",
                notes.SUPERSEDED: "A newer notice of the same kind replaced this one: it stays here as history.",
                notes.ALREADY_OPEN: "It is already in the panel.",
                }.get(notes.restore(db, int(rest)), "That item can't be restored: it has gone or was dealt with.")
    elif word[:1] == "i" and word[1:].isdigit():
        item = notes.get(db, int(word[1:]))
        if item:
            return _what_happened(db, item)
        note = "That line has gone: it was older than 90 days."
    page = int(word[1:]) if word[:1] == "p" and word[1:].isdigit() else 1
    total = notes.recent_count(db)
    last = max(1, -(-total // NOTICES_SHOWN))
    page = min(max(1, page), last)
    items = notes.recent(db, limit=NOTICES_SHOWN, offset=(page - 1) * NOTICES_SHOWN)
    lines, day = [], ""
    for n, item in enumerate(items, 1):
        on = show_time(item["updated_at"], "%a %d %b")
        if on != day:
            lines.append(("\n" if lines else "") + f"<b>{html.escape(on)}</b>")
            day = on
        subject = f" · {html.escape(item['subject'])}" if item.get("subject") else ""
        count = f" ×{item['count']}" if int(item.get("count") or 1) > 1 else ""
        lines.append(f"{n}. {show_time(item['updated_at'], '%H:%M %Z')} {html.escape(item.get('emoji') or '•')} "
                     f"{html.escape(item['title'])}{subject}{count}")
    summary = (f"Kept for {notes.RETAIN_DAYS} days, newest first" + (f" · page {page} of {last}" if last > 1 else "")
               if items else f"Nothing in the last {notes.RETAIN_DAYS} days.")
    text = "\n\n".join(x for x in (title("🗒️", "What happened", summary), note, "\n".join(lines)) if x)
    rows = [[{"text": str(n), "callback_data": f"cnotices:i{i['id']}"} for n, i in list(enumerate(items, 1))[k:k + 5]]
            for k in range(0, len(items), 5)]
    turn = notes.arrows(page, last, lambda p: f"cnotices:p{p}")
    return text, with_nav(rows + ([turn] if turn else []), "cstat:")


def _what_happened(db, item: dict[str, Any]) -> tuple[str, list[list[dict[str, str]]]]:
    """One line of What happened, whole: what it said, when, and where it stands; Restore while it can go back."""
    from . import notifications as notes
    from .telegram_ui import nav
    quiet = notes.noted_only(item)   # it never was on the card: nothing to put back
    state = "no need to act" if quiet else NOTICE_STATES.get(item["state"], item["state"])
    subject = f" · {html.escape(item['subject'])}" if item.get("subject") else ""
    text = (f"{html.escape(item.get('emoji') or '•')} <b>{html.escape(item['title'])}</b>{subject}\n"
            f"<i>{show_time(item['updated_at'], '%a %d %b %H:%M %Z')} · {state}</i>"
            + (f"\n\n{item['body']}" if item.get("body") else ""))
    back = (not quiet and item["state"] in (notes.DISMISSED, notes.DROPPED, notes.EXPIRED)
            and not notes.superseded(db, item["id"]))   # QF-200: a replaced notice is history, without Restore
    return text, ([[{"text": "↩️ Restore", "callback_data": f"cnotices:restore {item['id']}"}]] if back else []) + nav(
        "cnotices:")


def make_command_handler(db: PipelineDatabase, next_run: Callable[[], Optional[str]],
                         trigger_run: Callable[[], str], send_photo: Optional[SendPhoto] = None,
                         assets_dir: Path = ASSETS_DIR,
                         voice_quota: Callable[[], Optional[dict]] = lambda: None,
                         apply_updates: Optional[Callable[[], str]] = None,
                         propose_topics: Optional[Callable[[], str]] = None,
                         run_actions: Optional[dict] = None,
                         produce_batch: Optional[Callable[[int], str]] = None,
                         send_audio: Optional[SendPhoto] = None,
                         send_message: Optional[Callable[[str, Optional[list]], Any]] = None
                         ) -> Callable[[str, str], str]:
    start_lock = threading.Lock()   # a Render's or a batch's start: busy check, launch and record as one step

    def already_making() -> str:
        """The refusal of a Render or a batch while a topic is starting or being made, naming it."""
        making = busy_topic()
        serial = next((i for i, t in enumerate(db.list_all_topics(), 1) if t["id"] == making), None)
        title = (db.get_topic_by_id(making) or {}).get("title") if making else None
        name = f"#{serial} {title}" if serial and title else "Another topic"
        return f"{html.escape(name)} is already starting or being made; nothing new was started. Its progress is below."

    def busy_topic(starting: Optional[str] = None) -> Optional[str]:
        """The topic being made now: the live run's, one marked in production, or the one just started (its
        job may not have begun yet, so its status still says queued)."""
        if starting:
            return starting
        prog = db.get_active_progress() if hasattr(db, "get_active_progress") else None
        if prog and prog.get("run_id"):
            run = db.get_run(prog["run_id"]) or {}
            if run.get("topic_id"):
                return run["topic_id"]
        # A topic stays "in_production" while its video waits for review, so the mark alone is not a run being
        # made: the queue said "Rendering #8 · progress" all day for a run waiting for review (operator,
        # 2026-10-25). Marked counts only while its newest run is still being made, or none has begun.
        recent = db.list_recent_runs(limit=40)
        for t in db.list_all_topics():
            if t.get("status") != "in_production":
                continue
            newest = next((r for r in recent if r.get("topic_id") == t["id"]), None)
            if newest is None or newest.get("status") in ("producing", "pending", "started"):
                return t["id"]
        # A run started from the queue whose worker has not yet marked its topic (a second Render tap on
        # another page still showed "Render #20 Now"): the record kept for its first minutes.
        try:
            record = json.loads(db.get_setting(RUN_STARTING_KEY) or "{}")
        except ValueError:
            record = {}
        recent = record.get("at") and clock.time() - float(record["at"]) < RUN_STARTING_SECONDS
        if not recent:
            return None
        # Once the worker has made its run of the topic, the run's own state (above) says whether it is still made
        since = datetime.fromtimestamp(float(record["at"]) - 1, UTC).isoformat()
        with db._conn() as conn:
            made = conn.execute("SELECT 1 FROM runs WHERE topic_id = ? AND created_at >= ?",
                                (record.get("topic"), since)).fetchone()
        return None if made else record.get("topic")

    def render_queue_text_and_buttons(show_all: bool = False, page: int = 0,
                                      starting: Optional[str] = None) -> Tuple[str, List[Dict[str, str]]]:
        busy = busy_topic(starting)
        holds = db.topic_holds()   # what production will not pick now, and why (the ranking's own reading)
        # rc92: which topics are in the queue, and what each other one waits for (None while the sets are counted)
        states = intakes(db, [t for t in db.list_all_topics() if t.get("status") == "queued"], wait=count_wait(),
                         assets_dir=assets_dir)

        def _waits(topic_id: str) -> bool:
            return bool(states and topic_id in states and not states[topic_id].ready)

        def _readiness(topic_id: str) -> str:
            if topic_id == busy:
                return "🔄 In production"
            if topic_id in holds:   # never "Ready to render" for a topic production will not pick (r5, 2026-12-19)
                photos = _photos(topic_id)
                return f"⏸ {holds[topic_id]}" + ("" if photos.startswith("🟢") else f" · {photos}")
            return _photos(topic_id)

        def _photos(topic_id: str) -> str:
            if _waits(topic_id) and states:
                return "⏳ " + states[topic_id].why
            backed = states[topic_id].authority if states and topic_id in states else ""
            return _set_label(topic_id) + (f" · {backed}" if backed else "")

        def _set_label(topic_id: str) -> str:
            try:
                td = _resolve_topic_dir(topic_ref(topic_id), assets_dir, db=db)
                if td.exists():
                    cr = load_credits(td)
                    imgs = cr.get("images", [])
                    # The video's own count (image_review.readiness, 2026-10-28), not every photo in the set.
                    r = readiness(imgs, bool(cr.get("reviewed")))
                    doc = documentary_photos(topic_id, imgs)
                    doc = f" · {doc}" if doc else ""
                    if r["ready"]:
                        return "🟢 Ready to render" + doc
                    if r["pending"]:
                        return f"🟢 Ready to render · {r['unchecked']} photos get their check first" + doc
                    held = sum(r["rights_held"].values())   # a review cannot clear them (2026-12-18)
                    if cr.get("reviewed") or r["rights_short"]:
                        from .image_review import needs_text
                        return (f"🟠 {needs_text(r['usable']).capitalize()}"
                                + (f" · {held} held back for rights" if held else ""))
                    elif imgs:
                        return "🟡 Needs image review"
            except Exception:
                pass
            return "🔵 Script Ready"

        topics = db.list_all_topics()
        queued = [t for t in topics if t.get("status") == "queued"]
        stale = stale_topics(db)
        from .db import RESTORABLE_STATUSES   # one list with the empty-queue reason's count (QF-194 round 2)
        requeueable = [t for t in topics if t.get("status") in RESTORABLE_STATUSES or t["id"] in stale]
        next_t = None
        try:
            next_t = next_topic(db, assets_dir)
        except Exception:
            pass
        topic_serial = {t["id"]: i for i, t in enumerate(topics, 1)}
        day = anniversaries.today()

        def _anniversary(topic: dict[str, Any]) -> str:   # the anniversary calendar's line, under the readiness
            line = anniversaries.card_line(topic, day)
            return f"\n    {line}" if line else ""

        lines = ["📋 <b>Queue</b> · " + (queue_counts(states) if states is not None else
                                          f"{len(queued)} topics · {COUNTING_POOLS}"), ""]
        limit = max(5, len(queued)) if show_all else 5  # /queue all: every topic on one page
        page = max(0, min(page, max(0, (len(queued)-2)//limit)))
        lines[0] += f" · page {page+1} of {max(1, (max(0,len(queued)-1)+limit-1)//limit)}"

        buttons = []
        if next_t and (next_t.get("status") == "queued" or next_t["id"] == busy):
            sn = topic_serial.get(next_t['id'], 1)
            p_badge = " [🚀 Priority #1]" if next_t.get("priority", 0) > 0 else ""
            r_badge = _readiness(next_t['id'])
            lines.append(f"🎯 <b>Next:</b> {sn}. {html.escape(next_t['title'])}{p_badge}\n    <b>{r_badge}</b>"
                         f"{_anniversary(next_t)}\n")
            if busy:  # Telegram has no disabled button: it says what is happening and opens the progress instead
                buttons.append({"text": f"⏳ Rendering #{topic_serial.get(busy, sn)} · progress", "callback_data": "cprog:"})
            else:   # as on the dashboard: the first topic whose photos are ready (render_offer), by its number
                offer, offer_counting = render_offer(db, assets_dir)
                if offer:
                    buttons.append(offer_button(offer, topic_serial.get(offer["id"], sn), "⚡ Render"))
                    if offer["id"] != next_t["id"] or offer_day(offer):
                        lines.append(offer_line(offer, topic_serial.get(offer["id"]), assets_dir) + "\n")
                elif offer_counting:   # Refresh shows the Render once the sets are counted
                    lines.append(f"🖼 <i>Render: {COUNTING_POOLS}</i>\n")
                else:
                    # the labels' own reading of the held sets, so the line and the labels agree
                    held_n = sum(t["id"] in holds and _photos(t["id"]).startswith("🟢") for t in queued)
                    lines.append(f"🖼 <i>{no_offer_words(held_n)}</i>\n")
            remaining = sorted((t for t in queued if t["id"] != next_t["id"]), key=lambda t: _waits(t["id"]))
            if remaining:
                n_waiting = sum(_waits(t["id"]) for t in queued)
                heading = None
                for t in remaining[page*limit:(page+1)*limit]:
                    under = (f"<b>Waiting</b> · {n_waiting}" if _waits(t["id"]) else
                             f"<b>In the queue</b> · {len(queued) - n_waiting}")
                    if under != heading:   # each page says which part of the list it shows
                        lines.append(("\n" if heading else "") + under)
                        heading = under
                    s = topic_serial.get(t['id'], '')
                    p_badge = " [🚀 Priority]" if t.get("priority", 0) > 0 else ""
                    rb = _readiness(t['id'])
                    lines.append(f"  {s}. {html.escape(t['title'])}{p_badge}\n    <i>{rb}</i>{_anniversary(t)}")
                if len(remaining) > limit:
                    lines.append(f"  <i>{len(remaining)} other topics · use the page buttons below</i>")
            # Bump and Drop act on topics production would pick, in its order (batch 2026-12-09: the first queued
            # topic by number was offered during a render, a topic its review wait or an outage held, and one
            # already next after the render, where Bump changes nothing)
            try:
                rank = {t["id"]: i for i, t in enumerate(topic_intake.in_order(db.ranked_topics(), states or {}))}
            except Exception:
                rank = {}
            in_line = sorted((t for t in remaining if t["id"] in rank), key=lambda t: rank[t["id"]])
            made = next_t["id"] == busy   # the topic being made is "next": the first in line comes after it
            bump = in_line[1] if made and len(in_line) > 1 else None if made else in_line[0] if in_line else None
            if bump:
                buttons.append({"text": f"⬆ Bump #{topic_serial.get(bump['id'], 2)}", "callback_data": f"qbump:{topic_ref(bump['id'])}"})
            if not made:  # never drop the topic being made
                buttons.append({"text": f"🗑 Drop #{sn}", "callback_data": f"qdrop:{topic_ref(next_t['id'])}"})
            elif in_line:  # while it is made, Drop pairs with Bump on the topic after it (Bump alone was offered)
                after = in_line[0]
                buttons.append({"text": f"🗑 Drop #{topic_serial.get(after['id'], 2)}", "callback_data": f"qdrop:{topic_ref(after['id'])}"})
        elif queued:
            for t in queued[page*limit:(page+1)*limit]:
                s = topic_serial.get(t['id'], '')
                rb = _readiness(t['id'])
                lines.append(f"  {s}. {html.escape(t['title'])}\n    <i>{rb}</i>{_anniversary(t)}")
            if len(queued) > limit + 1:
                lines.append(f"  <i>…and {len(queued) - (limit + 1)} more · <code>/queue all</code></i>")
        else:
            lines.append("  <i>The queue is empty. Add one with <code>/add Title</code> or research ideas with <code>/ideas research</code>.</i>")

        # Several episodes back to back (/produce N, operator 2026-10-24) from the panel too: the sizes offered
        # never exceed what is queued; a running batch says how many more will follow. Typed, not tapped: the
        # Produce 3/5/7 buttons bloated the queue (operator, 2026-10-25).
        if produce_batch is not None and len(queued) >= 2:
            end_expired_batch(db)   # rc84 item 7: an expired batch's count is never shown as in progress
            left = batch_remaining(db)
            if busy and left > 0:
                lines.append(f"\n🎬 <b>Batch in progress</b> · {left} more episode(s) start after this one, each after your review decision.")
            elif not busy:
                lines.append("\n<b>Several back to back:</b> send <code>/produce N</code> (1–14). "
                             "Each episode comes to you for review; the next starts after your decision.")

        if requeueable:
            lines.append(f"\n<b>Can be restored</b> · {len(requeueable)}")
            for t in (requeueable if show_all else requeueable[:5]):
                s = topic_serial.get(t['id'], '')
                st = t.get("status", "")
                said = stale_words(db, t["id"], stale[t["id"]]) if t["id"] in stale else STATUS_WORDS.get(st, st)
                lines.append(f"  {s}. {html.escape(t['title'])} · {html.escape(said)}")
            if len(requeueable) > 5 and not show_all:
                lines.append(f"  <i>…and {len(requeueable) - 5} more · <code>/queue all</code></i>")
            example = topic_serial.get(requeueable[0]["id"], 1)
            lines.append(f"\nRestore one with its number: <code>/queue requeue {example}</code>")

        pages = max(1, (max(0, len(queued) - 1) + limit - 1) // limit)
        # Rows, not a flat list: Render beside Refresh, Bump beside Drop, every page button on one row.
        render = [b for b in buttons if b["callback_data"].startswith(("qrender:", "cprog:"))]
        changes = [b for b in buttons if b["callback_data"].startswith(("qbump:", "qdrop:"))]
        rows = [render + [{"text": "🔄 Refresh", "callback_data": "qrefresh:"}]]
        from . import config as app_config
        if render and not busy and app_config.documentary_enabled():  # the same topic as a Reel plus the 16:9 documentary (paused while rebuilt)
            rows.append([{"text": "🎬 Reel + 16:9 documentary", "callback_data": "qdoc:" + render[0]["callback_data"].partition(":")[2]}])
        if changes:
            rows.append(changes)
        # New topics are found from the queue: Ideas sits under the pages, above the way home.
        return "\n".join(lines), rows + pager("qpage:", page, pages) + [[{"text": "💡 Ideas", "callback_data": "cideas:"}], [HOME]]

    """run_actions: button actions on a run, e.g. {"pubok": fn(run_id) -> reply, "pubno": ..., "resend": ...}."""
    def set_title(topic_dir: Path) -> str:
        serial, topic = numbered_topic(db.list_all_topics(), topic_ref(topic_dir.name))
        return f"#{serial} · {topic['title']}" if topic else topic_dir.name

    def producing(topic_id: str) -> bool:
        with db._conn() as conn:
            return bool(conn.execute("SELECT 1 FROM runs WHERE topic_id=? AND status='producing'",
                                     (topic_id,)).fetchone())

    def undo_topic(ref: str) -> dict:
        """The topic of an Undo, whether or not a video of it is being made (an Undo is never refused for that)."""
        from .telegram_images import topic_for
        return topic_for(db, ref, check_producing=False)

    kept_now: set = set()        # the kept Undos with a waiter in this process (one waiter each, K3)
    kept_guard = threading.Lock()

    def claim(key: str) -> bool:
        with kept_guard:
            if key in kept_now:
                return False
            kept_now.add(key)
            return True

    def keep_undo(key: str, topic: dict, run: Callable[[], str], name: str, until: float,
                  settle: Callable[[], None]) -> str:
        """A film or clip Undo asked for while a video of the topic is being made: its receipt is kept past its
        window, and it runs once the run ends, with the outcome said in the chat (TG-G3 review R4). It is honoured
        until `until` (its window plus KEPT_UNDO_HOURS); then it expires, said in the chat, and `settle` removes
        its request and lapsed receipt (K1)."""
        from .credits import UNDO_ALREADY_KEPT
        if not claim(key):
            return UNDO_ALREADY_KEPT

        def later():
            try:
                while True:
                    if clock.time() >= until:
                        settle()
                        outcome = ("This kept Undo expired: a video of this topic was still being made a day after "
                                   "its window ended. The decision stands.")
                        break
                    if producing(topic["id"]):
                        clock.sleep(UNDO_POLL_SECONDS)
                        continue
                    try:
                        outcome = run()
                        break
                    except ValueError:   # its lock is held for a moment: tried again
                        clock.sleep(5)
                    except Exception as exc:  # noqa: BLE001 - said in the chat, never lost in a thread
                        outcome = f"The kept Undo could not run: {exc}"
                        break
            finally:
                with kept_guard:
                    kept_now.discard(key)
            if send_message:
                send_message(f"↩️ {html.escape(outcome)}\n<b>{name}</b>", [[HOME]])

        threading.Thread(target=later, name=f"undo-{topic['id'][:16]}", daemon=True).start()
        return ("A video of this topic is being made and may be using this clip. Your Undo is kept and runs as soon "
                "as the run ends; you are told here when it is done.")

    def wait_photo_undo(topic_dir: Path, revision: str) -> bool:
        """Run a kept photo Undo once the set is free and no video of the topic is being made (as film and clip
        Undos wait out a run, TG-G3 review P1), hash-checked under the pool lock as any Undo, inside the topic's
        image lock a run takes to start; say the outcome in the chat. Past its window plus KEPT_UNDO_HOURS it
        expires instead (K1). False when a waiter for it already runs in this process."""
        from contextlib import ExitStack

        from .credits import UNDO_KEPT_EXPIRED, kept_photo_undo_deadline
        from .publication_lock import publication_lock
        key = f"photo:{topic_dir.name}:{revision}"
        if not claim(key):
            return False

        def attempt() -> str | None:
            """The outcome, or None while it has to wait (a run, a fetch, a moment's lock). The topic's image lock
            is held only for the producing check and the Undo itself, never while waiting for the pool: a run start
            and a photo tap take it with no wait (TG-G3 review W1: a waiter that held it through a fetch refused
            them)."""
            from .asset_pipeline import pool_busy
            expired = clock.time() >= kept_photo_undo_deadline(topic_dir, revision)
            if pool_busy(topic_dir):
                return UNDO_KEPT_EXPIRED if expired else None   # marker and archive go at the next drop or tap
            with ExitStack() as stack:
                try:   # held for a moment by a run starting or a photo tap: tried again
                    stack.enter_context(publication_lock(db.db_path, "topic-images:" + topic_dir.name))
                except ValueError:
                    return None
                if producing(topic_dir.name) and not expired:
                    return None
                try:
                    return undo_photo_drop(topic_dir, revision, wait=0)   # past its cap this only expires it
                except PoolBusy:   # a fetch took the pool since the check above
                    return UNDO_KEPT_EXPIRED if expired else None

        def run_later():
            try:
                while True:
                    try:
                        outcome = attempt()
                    except Exception as exc:  # noqa: BLE001 - said in the chat, never lost in a thread
                        outcome = f"The kept Undo could not run: {exc}"
                    if outcome is not None:
                        break
                    clock.sleep(UNDO_POLL_SECONDS if producing(topic_dir.name) else 1)
            finally:
                with kept_guard:
                    kept_now.discard(key)
            if send_message:
                send_message(f"↩️ {html.escape(outcome)}\n<b>{html.escape(set_title(topic_dir))}</b>",
                             [[{"text": "Open current set", "callback_data": f"review:{topic_ref(topic_dir.name)}"}],
                              [HOME]])

        threading.Thread(target=run_later, name=f"photo-undo-{revision[:8]}", daemon=True).start()
        return True

    def queue_photo_undo(topic_dir: Path, revision: str, kept: str = "") -> str:
        """An Undo tapped inside its window while a fetch or check holds the set, or while a video of the topic is
        made: kept, and run as soon as both end, with the outcome said in the chat (TG-G3 review R4, P1)."""
        from .credits import UNDO_ALREADY_KEPT, UNDO_QUEUED, request_photo_undo
        if not request_photo_undo(topic_dir, revision):
            return "The Undo window for this drop has ended."
        return (kept or UNDO_QUEUED) if wait_photo_undo(topic_dir, revision) else UNDO_ALREADY_KEPT

    def film_undo_use(topic: dict, token: str) -> Callable[[], str]:
        from . import archive_film

        def undo_use() -> str:
            done, said = archive_film.undo_decision(assets_dir, topic["id"], token)
            return f"Back on the sheet: {said}" if done else said
        return undo_use

    def resume_kept_undos() -> int:
        """Bot start: every photo, film or clip Undo kept before a restart runs once now (or when its set or run
        frees), hash-checked under its lock, with its outcome said in the chat as its receipt promised; one past
        its window plus KEPT_UNDO_HOURS expires with a message instead (TG-G3 review K1: the waiting thread died
        with the bot). Returns how many were resumed."""
        from . import archive_film, footage
        from .credits import kept_photo_undos
        resumed = 0
        try:
            topics = {t["id"]: t for t in db.list_all_topics()}
        except Exception as exc:  # noqa: BLE001 - the photo Undos still resume; a bot start never fails on this
            log.warning("Could not list the topics to resume their kept film and clip Undos: %s", exc)
            topics = {}
        for folder in sorted(p for p in Path(assets_dir).iterdir() if p.is_dir()) if Path(assets_dir).is_dir() else []:
            try:
                for revision in kept_photo_undos(folder):
                    resumed += wait_photo_undo(folder, revision)
                topic = topics.get(folder.name)
                if not topic:
                    continue
                topic = undo_topic(topic_ref(topic["id"]))
                name = f"#{topic['serial']} · {html.escape(topic['title'])}"
                clips = folder / "footage"
                for token in archive_film.kept_undos(assets_dir, topic["id"]):
                    keep_undo(f"film:{topic['id']}:{token}", topic, film_undo_use(topic, token), name,
                              archive_film.undo_deadline(token, True),
                              lambda t=token, i=topic["id"]: archive_film.settle_kept_undo(assets_dir, i, t))
                    resumed += 1
                for token in footage.kept_undos(clips):
                    keep_undo(f"clip:{topic['id']}:{token}", topic,
                              lambda t=token, c=clips: footage.undo_upload(c, t), name,
                              archive_film.undo_deadline(token, True),
                              lambda t=token, c=clips: footage.settle_kept_undo(c, t))
                    resumed += 1
            except Exception as exc:  # noqa: BLE001 - one unreadable folder never stops the others
                log.warning("Could not resume the kept Undos in %s: %s", folder.name, exc)
        return resumed

    def photo_undo_button(ref, revision):
        # "phundo": 7 + a 21-character topic ref + "@" + 32 = 61 bytes, under Telegram's 64 ("photoundo" was 64)
        return {"text": "Undo drop", "callback_data": f"phundo:{ref}@{revision}"}

    def send_sheet(topic_dir: Path) -> bool:
        if send_photo is None:
            return False
        from .telegram_images import review_digest
        ref = topic_ref(topic_dir.name)
        revision = review_digest(topic_dir)
        credits = load_credits(topic_dir)
        caption = review_caption(topic_dir, ref_hint=ref, title=set_title(topic_dir))
        write_contact_sheet(topic_dir, credits["images"])
        from .credits import unreadable_tiles
        bad = unreadable_tiles(topic_dir, credits["images"])
        if bad:   # named, so the operator can drop or replace them while reviewing the rest
            caption += "\n⚠️ Cannot be opened: " + "; ".join(html.escape(name) for _n, name in bad[:4])
        if revision != review_digest(topic_dir):
            raise StalePhotoSelection(STALE_PHOTOS)
        key = f"{ref}@{revision}"
        buttons = [[{"text": "✅ Approve", "callback_data": f"imgok:{key}"},
                    {"text": "← Topic pictures", "callback_data": f"imgcancel:{key}"}],
                   [{"text": "📎 Copy drop command", "copy_text": {"text": f"/photos {ref} drop @{revision} "}},
                    {"text": "📎 Copy keep command", "copy_text": {"text": f"/photos {ref} keep @{revision} "}}]]
        undos = available_photo_drops(topic_dir)
        if undos:
            buttons.append([photo_undo_button(ref, undos[0])])   # the newest Drop first
        from .credits import review_dropped
        dropped = len(review_dropped(topic_dir))
        if dropped:   # row A3: the photos the automatic review dropped can be put back
            buttons.append([{"text": f"♻️ Dropped by review ({dropped})", "callback_data": f"restore:{ref}"}])
        caption += replaced_sheet_line(topic_dir)
        sent = send_photo(topic_dir / CONTACT_SHEET, caption, [*buttons, [{"text": "🖼 Other topics", "callback_data": "reviewpick:0"}], [HOME]])
        if sent:
            db.set_setting(SHEET_SHOWN_KEY, topic_dir.name)
        return sent

    def replaced_sheet_line(topic_dir: Path) -> str:
        """One review sheet is shown at a time (the navigator is one card: telegram-two-card-2026-10-29), so a
        second sheet takes the first one's place. When that one's set still waits for review, the new sheet says
        so, naming it, instead of dropping it silently (batch 2026-12-09)."""
        before = db.get_setting(SHEET_SHOWN_KEY) or ""
        if not before or before == topic_dir.name:
            return ""
        try:
            other = _topic_asset_dir(assets_dir, before)
            status = _photo_set_status(other)
        except ValueError:
            return ""
        if not status or not status[0]:
            return ""
        count, reviewed, readiness, _ = status
        if readiness["ready"] or readiness["pending"] or reviewed or count < MIN_SCENE_IMAGES:
            return ""   # approved, or past review: nothing of it is left waiting
        return (f"\n↪ Shown in place of {html.escape(set_title(other))}, whose sheet still waits for your review: "
                "🖼 Other topics opens it again.")

    def match_topic(topics, ref):
        """A topic by its /queue number or id (the single-topic commands' own rule)."""
        if ref.isdigit() and 0 <= int(ref) - 1 < len(topics):
            return topics[int(ref) - 1]
        return next((t for t in topics if t["id"].lower() == ref.lower()), None)

    def queue_batch(command, refs):
        """/queue drop|requeue|bump with several topics ("7 8 11", "7,8", "7-9"; operator, 2026-10-28). Every
        number is resolved before anything changes, so the numbering can't shift under the batch; one /queue
        undo reverses a whole drop."""
        topics = db.list_all_topics()
        found, missing = [], []
        for ref in refs:
            t = match_topic(topics, ref)
            if t is None:
                missing.append(ref)
            elif t not in found:
                found.append(t)
        done, refused = [], []
        if command == "drop_topic":
            archived = db.archive_topics([t["id"] for t in found], f"Drop of {len(found)} topics")
            for t in found:
                (done if t["id"] in archived else refused).append(t)
            head = f"🗑 Archived {len(done)} topic(s) from the queue"
        elif command == "requeue":
            stale = stale_topics(db)
            for t in found:
                (done if db.requeue_topic(t["id"], stale=t["id"] in stale) else refused).append(t)
            head = f"🔄 Restored {len(done)} topic(s) to the queue"
        else:  # bump: the last one first, so the first one named ends up at the front
            for t in reversed(found):
                (done if db.bump_topic(t["id"]) else refused).append(t)
            done.reverse()
            head = f"🚀 Moved {len(done)} topic(s) to the front, in the order given"
        lines = [head + (":" if done else ".")] + [f"• {html.escape(t['title'])}" for t in done]
        if refused:
            lines.append("\nNot changed (their state doesn't allow it): " + ", ".join(html.escape(t["title"]) for t in refused))
        if missing:
            lines.append("\nNot found: " + ", ".join(html.escape(m) for m in missing) + ". Send /queue for the numbers.")
        if command == "drop_topic" and done:
            lines.append("\n<code>/queue undo</code> restores them all.")
        return "\n".join(lines)

    def handle(command: str, args: str, _confirmed: bool = False) -> str:
        if command in ASKED_ACTIONS and not _confirmed:
            from .posting_view import ACTION_CONSENT, _booking, action_binding, confirm_action
            # QF-167: only on the confirmation its question issued (one use, five minutes, the state it described).
            # A tap without one (an older card's button, a typed retry) opens the question instead of acting.
            ref, _, token = args.strip().partition(":")
            if not token:
                return handle(command + "ask", ref)
            stale = take_consent(db, ACTION_CONSENT, f"{command}:{ref}", token,
                                 lambda: action_binding(db, command, ref))
            if stale:
                text, buttons = confirm_action(db, command, ref)
                return f"Nothing was done. {stale}\n\n{text}", buttons + [[HOME]]
            reply = handle(command, ref, _confirmed=True)
            post_id = ref if command in ("retrypost", "carspace", "carredraw") else ""
            booking = _booking(db, post_id) if post_id else None
            if booking:
                from . import notifications as notes
                item = notes.open_item(db, f"post-failed:{booking['id']}")
                said = reply[0] if isinstance(reply, tuple) else reply   # on its episode's card (rc84 item 4)
                done = getattr(said, "done", None)
                if item and (done or (command == "retrypost" and booking.get("status") == "published")):
                    notes.close(db, item["id"], notes.HANDLED)   # done from any screen: its Needs-you item answered
                elif item and done is False:   # refused: its item stays open, its page saying why (UI-01)
                    notes.note(db, item["id"], " ".join(notes.plain(str(said).split("\n\n", 1)[0]).split()))
                shown = notes.view(db)
                if shown.get("item") and (notes.get(db, int(shown["item"])) or {}).get("state") != notes.OPEN:
                    notes.set_view(db)   # its view is gone with it: the panel's default view (the top entry)
            return reply
        from . import fb_text_post
        if command in fb_text_post.COMMANDS:   # a Facebook text post or photo card: its card and decisions (QF-151)
            return fb_text_post.handle(db, command, args, send_photo=send_photo)
        if command in ("ttok", "ttno"):   # QF-152: a TikTok of unknown outcome, settled once by you
            from .posting_view import tiktok_settle
            return tiktok_settle(db, int(args) if str(args).isdigit() else -1, posted=command == "ttok")
        if command == "runstop":
            run_id = db.resolve_run(args)
            return ("⏹ <b>Cancel this run after its current stage?</b>\n\n"
                    f"{html.escape(db.run_label(run_id))}\nAlready incurred provider usage is retained. An in-flight stage may finish. This does not cancel an upload.",
                    [[{"text": "Confirm cancellation", "callback_data": f"runstopok:{db.run_key(run_id)}"}], [HOME]])
        if command == "unqueue":   # U-26: a queued new version's Cancel; never a running run's (that one asks first)
            run_id = db.resolve_run(args)
            label = html.escape(db.run_label(run_id))
            if not unqueue_run(db, run_id):
                started = (db.get_run(run_id) or {}).get("status") == "producing" or db.newer_run(run_id)
                if not started:   # N1: cancelled already (a second tap), or never queued
                    return f"⏹ {label} is no longer queued; nothing was cancelled.", [[HOME]]
                return (f"⏹ {label} has already started; use Cancel run on its progress panel (it asks first).",
                        [[{"text": "⏳ Progress", "callback_data": "cprog:"}], [HOME]])
            run = db.get_run(run_id) or {}
            if run.get("topic_id") in stale_topics(db):   # nothing else holds its topic now
                db.requeue_topic(run["topic_id"], stale=True)
            return (f"⏹ Not started: the queued new version of {label} was cancelled. Its run keeps Make again.",
                    [[HOME]])
        if command == "runstopok":
            accepted = db.request_run_cancel(db.resolve_run(args))
            text = "Cancellation requested; the worker will acknowledge at its next stage boundary." if accepted else "This run is no longer producing. Inspect its current status; no upload was cancelled."
            return text, [[{"text": "Jobs", "callback_data": "jobs:"}], [HOME]]
        if command in ("qrender", "qdoc", "qretry"):
            from . import config as app_config
            if command == "qdoc" and not app_config.documentary_enabled():  # a button left on an older message
                q_text, q_buttons = render_queue_text_and_buttons()
                return ("⏸ The 16:9 documentary is paused while it is rebuilt; nothing was started. "
                        "Use Render for the Reel.\n\n" + q_text), q_buttons
            # QF-173: the topic a Render names is the one the worker makes (--topic-id), with its options; a
            # Render that names nothing current (an empty queue, an earlier queue's button, a blocked topic) starts
            # nothing and says why, with the Queue as it is now.
            ref, _, options = args.strip().partition(" ")
            if command == "qretry":
                # Try again on a run a provider outage stopped before its work was worth keeping (L-3): it names that
                # run (its key), whose topic stays queued, and starts the topic now, as a typed Render does. Refused
                # once the topic was made again since (RC-LLMFAIL M3): its item then closes, nothing left to do.
                from .notifications import Outcome
                from .telegram_images import topic_ref as _topic_ref
                stopped = db.get_run(db.resolve_run(ref)) if ref.isdigit() else None
                if ref.isdigit() and not stopped:   # round 3, L5: never read as a queue position (/render N)
                    q_text, q_buttons = render_queue_text_and_buttons()
                    return Outcome(f"🔁 Not started: that run is gone; open the Queue.\n\n{q_text}",
                                   done=False), q_buttons
                if stopped:
                    newer = db.newer_run(stopped["run_id"])
                    if newer:
                        from .notifications import close_key
                        close_key(db, f"fail:{stopped['run_id']}")
                        q_text, q_buttons = render_queue_text_and_buttons()
                        return Outcome(f"🔁 Not started: its topic was made again since "
                                       f"({html.escape(db.run_label(newer))}); the newer run is the one to follow, "
                                       f"and this item is closed.\n\n{q_text}", done=True), q_buttons
                    ref = _topic_ref(stopped["topic_id"])
            # typed /render N (telegram_commands.normalise_command), or Try again (qretry, above)
            typed = ref.startswith("#") or command == "qretry"
            move_to_front = False
            ref = ref.lstrip("#")
            current = _next_topic_or_none(db, assets_dir)
            topics = db.list_all_topics()

            def refused(why: str):
                text, buttons = render_queue_text_and_buttons()
                return f"⚠️ {why}\n\n" + text, buttons
            if busy_topic():   # a second tap (or a typed Render) while one is starting or being made (QF-173 F4)
                return refused(already_making())
            if current is None and not typed:
                return refused("Nothing was started: the queue is empty. Add a topic or restore one below.")
            if ref.isdigit() and not typed:
                # A number from a button made before Render named its topic (an empty queue's "Render #1")
                return refused("That button was for an earlier queue; nothing was started. Check the queue below.")
            from .telegram_images import topic_id_of
            requested = ({str(i): t["id"] for i, t in enumerate(topics, 1)}.get(ref) if typed and ref.isdigit()
                         else topic_id_of(db, ref))
            extra, problem = render_options(db, options) if options.strip() else ([], "")
            if problem:
                return refused(problem.removeprefix("⚠️ ") + " Nothing was started.")
            if typed and (not current or current["id"] != requested):
                # Typed /render N: that topic, now (it refused any topic but the next, saying "the queue
                # changed" when it had not: review, 2026-10-25). It moves to the front, then starts.
                wanted = next((t for t in topics if t["id"] == requested), None)
                if not wanted or wanted.get("status") != "queued":
                    why = "there is no such topic" if not wanted else f"it is {STATUS_WORDS.get(wanted.get('status'), wanted.get('status'))}, not queued"
                    return refused(f"Topic {html.escape(ref)} can't be rendered: {html.escape(why)}.")
                blocked = render_blocker(db, wanted, assets_dir)
                if blocked:
                    return refused(f"Topic {html.escape(ref)} can't be rendered: {html.escape(blocked)}. Nothing was started.")
                current, move_to_front = wanted, True   # to the front once started (a declined start keeps the order)
            elif not typed and current and current["id"] != requested:
                # Render now offers the first topic whose photos are ready, not always the next (render_offer)
                offered, _ = render_offer(db, assets_dir)
                if offered and offered["id"] == requested:
                    current = offered   # started as it is: its place and priority in the queue are not changed
            if not current or current["id"] != requested:
                # A Render button made for an earlier queue: the topic it names is no longer next
                return refused("That button was for an earlier queue; the next topic is now different. Check it below.")
            blocked = render_blocker(db, current, assets_dir)
            if blocked:
                return refused(f"{html.escape(current['title'])} can't be rendered: {html.escape(blocked)}. Nothing was started.")
            if "--reuse-from" in extra:
                reused = extra[extra.index("--reuse-from") + 1]
                if (db.get_run(reused) or {}).get("topic_id") != current["id"]:
                    return refused(f"Run {html.escape(db.run_label(reused))} was made for another topic: only the same "
                                   "topic's work is reused. Nothing was started.")
            extra = ["--topic-id", current["id"]] + extra
            # The documentary is made after the Reel and reviewed separately; approving it uploads it to YouTube.
            with start_lock:   # two taps handled at once start one run: the second finds the first starting
                if busy_topic():
                    return refused(already_making())
                # Recorded before the launch, so the run's end (which may come at once) is always after it (F5)
                record = mark_run_starting(db, current["id"])
                try:
                    res = trigger_run("dual", extra=extra) if command == "qdoc" else trigger_run(extra=extra)
                except BaseException:
                    end_run_starting(db, record=record)
                    raise
                # Not started: another run is busy (the panel shows it), or this process cannot start runs
                started = getattr(res, "done", "already" not in res.lower())
                if not started:
                    end_run_starting(db, record=record)
                elif move_to_front:
                    db.bump_topic(current["id"])   # typed /render N: that topic is at the front once it has started
            q_text, q_buttons = render_queue_text_and_buttons(starting=current["id"] if started else None)
            said = f"⚡ <b>Run:</b> {html.escape(res)}\n\n{q_text}"
            if command == "qretry":   # Try again says whether it started the topic: its item closes only then
                from .notifications import Outcome
                return Outcome(said, done=bool(started)), q_buttons
            return said, q_buttons
        if command in ("qbump", "qdrop"):
            from .telegram_images import topic_id_of
            args = topic_id_of(db, args)   # the button's compact token (TG-G4 integration N1)
        if command == "qbump":
            if not db.bump_topic(args):
                return "Queue changed; this item cannot be bumped.", [[HOME]]
            q_text, q_buttons = render_queue_text_and_buttons()
            waits = intake_note(db, args, assets_dir)
            return ("🚀 Bumped: the next run takes it first." + (f"\n{waits}" if waits else "") + f"\n\n{q_text}",
                    q_buttons)
        if command == "qdrop":
            t_obj = db.get_topic_by_id(args)
            if not db.archive_topics([args], f"Drop of {t_obj['title'] if t_obj else args}"):
                return "Queue changed; this item cannot be dropped.", [[HOME]]
            q_text, q_buttons = render_queue_text_and_buttons()
            return f"🗑 Dropped topic from queue (<code>/queue undo</code> restores it).\n\n{q_text}", q_buttons
        if command in ("qrefresh", "qpage"):
            return render_queue_text_and_buttons(page=int(args) if args.isdigit() else 0)
        if command in ("pickbump", "pickdrop"):
            # One paged topic picker for bump and drop: full numbered titles in the message (they wrap),
            # number buttons, the shared pager, back to the queue.
            verb = "bump" if command == "pickbump" else "drop"
            topics = db.list_all_topics()
            serial = {t["id"]: i for i, t in enumerate(topics, 1)}
            # Bump leaves out the topic already next (by rank, not the first in the bank: it dropped #7 and
            # offered #28, already next: review, 2026-10-25)
            nxt = _next_topic_or_none(db, assets_dir) if verb == "bump" else None
            queued = [t for t in topics if t.get("status") == "queued" and not (nxt and t["id"] == nxt["id"])]
            if not queued:
                return "📋 Nothing in the queue to " + verb + ".", [[{"text": "← Queue", "callback_data": "qrefresh:"}], [HOME]]
            pages = -(-len(queued) // 8)
            page = min(int(args) if args.isdigit() else 0, pages - 1)
            shown = queued[page * 8:page * 8 + 8]
            title = ("⬆ <b>Bump a topic to the front of the queue</b>" if verb == "bump" else
                     "🗑 <b>Drop a topic from the queue</b> (<code>/queue undo</code> restores it)")
            text = title + (f" · page {page + 1} of {pages}" if pages > 1 else "") + "\n\n" + "\n".join(
                f"<b>{serial[t['id']]}.</b> {html.escape(t['title'])}" for t in shown)
            numbers = [{"text": str(serial[t["id"]]), "callback_data": f"q{verb}:{topic_ref(t['id'])}"} for t in shown]
            return text, ([row for row in (numbers[:4], numbers[4:]) if row] + pager(command + ":", page, pages)
                          + [[{"text": "← Queue", "callback_data": "qrefresh:"}], [HOME]])
        if command in ("bump", "drop_topic", "requeue") and len(topic_refs(args)) > 1:
            return queue_batch(command, topic_refs(args))
        if command == "bump":
            ref = args.strip()
            if not ref:
                queued = [t for t in db.list_all_topics() if t.get("status") == "queued"]
                if len(queued) > 1:
                    text, buttons = handle("pickbump", "0")
                    if send_message:
                        send_message(text, buttons)
                        return ""
                    return text, buttons
                return (
                    "⬆ <b>Bump a topic</b>\n\nTap to copy &amp; edit: <code>/queue bump 2</code>\n\n"
                    "<i>Usage: <code>/queue bump &lt;number or topic_id&gt;</code>\n"
                    "Tip: Tap the code box above to copy instantly to input box.</i>"
                )
            topics = db.list_all_topics()
            match = None
            if ref.isdigit():
                idx = int(ref) - 1
                if 0 <= idx < len(topics):
                    match = topics[idx]
            if not match:
                for t in topics:
                    if t["id"] == ref or t["id"].lower() == ref.lower():
                        match = t
                        break
            if not match:
                return f"⚠️ Topic '{html.escape(ref)}' not found in database."
            if not db.bump_topic(match["id"]):
                return "Queue changed; topic cannot be bumped."
            return f"🚀 Promoted <b>{html.escape(match['title'])}</b> (<code>{html.escape(match['id'])}</code>) to priority #1 in the queue!"
        if command == "drop_topic":
            ref = args.strip()
            if not ref:
                return handle("pickdrop", "0")
            topics = db.list_all_topics()
            match = None
            if ref.isdigit():
                idx = int(ref) - 1
                if 0 <= idx < len(topics):
                    match = topics[idx]
            if not match:
                for t in topics:
                    if t["id"] == ref or t["id"].lower() == ref.lower():
                        match = t
                        break
            if not match:
                return f"⚠️ Topic '{html.escape(ref)}' not found."
            if not db.archive_topics([match["id"]], f"Drop of {match['title']}"):
                return "Queue changed; topic cannot be archived."
            return f"🗑 Archived <b>{html.escape(match['title'])}</b> from the queue. <code>/queue undo</code> restores it."
        if command == "undo":
            # The newest drop, as recorded in the database (it survives a restart), undone once; a topic requeued,
            # published or changed since keeps that state (QF-193)
            last = db.undo_queue_archive()
            if last is None:
                return "ℹ️ Nothing to undo."
            back, changed = last["restored"], last["changed"]
            if not back:
                return (f"Nothing restored: {html.escape(last['description'])} cannot be undone, as the topic changed "
                        "since (requeued, made or published). Its current state is kept; /queue shows it.")
            names = ", ".join(html.escape((db.get_topic_by_id(t) or {}).get("title") or t) for t in back)
            return (f"↩️ <b>Undone:</b> {html.escape(last['description'])}. Back in the queue: {names}"
                    + (f" ({len(changed)} changed since and kept their state)" if changed else "") + ".")
        if command == "covers":
            # A video awaiting review is what this opens; otherwise the newest run that has covers, as a
            # preview. A run folder without covers (cancelled, failed, still producing) is never chosen.
            # Runs since QF-82 hold only the final cover and its profile-grid tile (`<run>:final` / `<run>:grid`
            # pick which is shown); an older run's A/B/C variants keep the Lock screen below.
            ref = args.strip()
            cover_view = "final"
            if ref.endswith((":final", ":grid")):
                ref, cover_view = ref.rsplit(":", 1)
            from .config import OUTPUT_DIR
            back = [[{"text": "🎬 Reviews", "callback_data": "creviews:"}], [HOME]]

            def has_covers(d):
                # Only a Reel's covers: this screen never shows a picture the run does not post. A documentary
                # posts its 16:9 thumbnail (shown on its review card, which has no Covers button for it), and
                # its 9:16 cover and grid tile are never posted (QF-82 review 1).
                if is_documentary_run(d, db.get_run(d.name)):
                    return False
                return ((d / "thumbnail_cover.jpg").exists()
                        or any((d / f"thumbnail_variant_{v}.jpg").exists()
                               for v in ("a_blueprint", "b_intrigue", "c_minimal")))

            def run_folder(run):
                if run and run.get("master_video_path"):
                    d = Path(run["master_video_path"]).resolve().parent
                    if not d.is_relative_to(OUTPUT_DIR.resolve()):
                        raise ValueError("Run output lies outside the configured output root")
                    return d
                return None

            run_dir = None
            cover_page = int(ref[1:]) if re.fullmatch(r"p\d+", ref or "") else None
            if cover_page is not None:
                ref = ""
            if ref:
                run = db.get_run(db.resolve_run(ref))
                run_dir = run_folder(run)
                if run_dir is None:
                    topic_dir = _resolve_topic_dir(ref, assets_dir, db=db)
                    runs = [p for p in OUTPUT_DIR.glob(f"run_{topic_dir.name}_*") if p.is_dir() and has_covers(p)]
                    run_dir = max(runs, key=lambda p: p.stat().st_mtime) if runs else None
                if run_dir and is_documentary_run(run_dir, db.get_run(run_dir.name)):
                    return ("🎨 A documentary has no Reel covers: it posts its 16:9 thumbnail, shown on its review "
                            "card."), back
                if not run_dir or not has_covers(run_dir):
                    return "🎨 This run has no covers yet (they are made when the video is rendered).", back
            else:
                waiting = [d for d in (run_folder(db.get_run(a["run_id"])) for a in db.list_pending_approvals()) if d and has_covers(d)]
                if len(waiting) > 1:  # every video in review, five to a page (the sixth had no button: 2026-10-25)
                    pages = max(1, (len(waiting) + LIST_PAGE - 1) // LIST_PAGE)
                    page = max(0, min(cover_page or 0, pages - 1))
                    shown = waiting[page * LIST_PAGE:(page + 1) * LIST_PAGE]
                    first = page * LIST_PAGE + 1
                    text = ("🎨 <b>Covers</b>" + (f" · page {page + 1} of {pages}" if pages > 1 else "")
                            + "\nChoose the video in review.\n\n"
                            + "\n".join(f"{i}. {html.escape(db.run_label(d.name))}" for i, d in enumerate(shown, first)))
                    return text, (number_buttons([f"ccov:{db.run_key(d.name)}" for d in shown], first)
                                  + pager("ccov:p", page, pages) + back)
                if waiting:
                    run_dir = waiting[0]
                else:
                    rendered = sorted((p for p in OUTPUT_DIR.glob("run_*") if p.is_dir() and not p.name.startswith("_") and has_covers(p)),
                                      key=lambda p: p.stat().st_mtime, reverse=True)
                    if not rendered:
                        return ("🎨 <b>Covers</b>\n\nNo rendered video has covers yet. They are made when a video is "
                                "rendered, and chosen from its review card."), back
                    run_dir = rendered[0]
            run_rec = db.get_run(run_dir.name) or {}
            reviewable = run_rec.get("status") == "pending_approval" and (db.get_approval(run_dir.name) or {}).get("decision") == "pending"
            var_a = run_dir / "thumbnail_variant_a_blueprint.jpg"
            var_b = run_dir / "thumbnail_variant_b_intrigue.jpg"
            var_c = run_dir / "thumbnail_variant_c_minimal.jpg"
            final_cover = run_dir / "thumbnail_cover.jpg"
            if final_cover.exists() and not any(path.exists() for path in (var_a, var_b, var_c)):
                grid_cover = run_dir / "thumbnail_profile_grid.jpg"
                if cover_view == "grid" and not grid_cover.exists():
                    return "The profile-grid image is not available for this run.", back
                selected_file = grid_cover if cover_view == "grid" else final_cover
                key = db.run_key(run_dir.name) if run_rec else run_dir.name
                def shown(view, name):   # 👁 the one on screen, as on the variant flip
                    return ("👁 " if view == cover_view else "") + name
                buttons = [[{"text": shown("final", "Final cover"), "callback_data": f"ccov:{key}:final"}]]
                if grid_cover.exists():
                    buttons[0].append({"text": shown("grid", "Profile-grid tile"),
                                       "callback_data": f"ccov:{key}:grid"})
                buttons.extend(back)
                label = (html.escape(db.run_label(run_dir.name)) if run_rec
                         else f"<code>{html.escape(run_dir.name)}</code>")
                surface = "Profile-grid tile" if cover_view == "grid" else "Final cover"
                caption = (f"🎨 <b>{surface}</b> · {label}\n\n"
                           "The cover style is fixed while cover tests are paused. They resume once a "
                           "cover-specific measure exists (YouTube thumbnail click-through or a manual Instagram test).")
                if send_photo:
                    from .credits import sha256_file
                    # Bound to the file's bytes, so a redrawn cover is never shown from Telegram's older copy.
                    send_photo(selected_file, caption, buttons,
                               cache_key=f"cover:{run_dir.name}:{cover_view}:{sha256_file(selected_file)}")
                    return ""
                return caption, buttons
            # The variant the video's cover is now (it always said B: review, 2026-10-25)
            chosen = chosen_cover(run_dir)
            selected = chosen or ("b" if var_b.exists() else "a" if var_a.exists() else "c")   # the one previewed
            mark = lambda v, name: ("✓ " if v == chosen else "📌 ") + f"{v.upper()}: {name}"  # noqa: E731
            run_ref = db.run_key(run_dir.name) if run_rec else run_dir.name   # its folder name carries the topic ID
            buttons = [
                [
                    {"text": mark("a", "Blueprint"), "callback_data": f"cov:{run_ref}:a"},
                    {"text": mark("b", "Intrigue"), "callback_data": f"cov:{run_ref}:b"},
                ],
                [
                    {"text": mark("c", "Minimal"), "callback_data": f"cov:{run_ref}:c"},
                    {"text": "🔄 Refresh", "callback_data": "ccov:"},
                ],
            ]
            if reviewable:
                buttons.append([{"text": f"🔒 Lock Variant {selected.upper()}", "callback_data": f"covlock:{run_ref}:{selected}"}])
            buttons.append([HOME])
            label = html.escape(db.run_label(run_dir.name)) if run_rec else f"<code>{html.escape(run_dir.name)}</code>"
            caption = (
                f"🎨 <b>Cover Studio</b> · {label}\n\n"
                f"Previewing: <b>Variant {selected.upper()}</b>\n"
                + ("Tap A, B or C to flip the preview, or Lock to choose it for this video."
                   if reviewable else "<i>Preview only: this video isn't awaiting review, so its cover can't be "
                   "changed. Covers are chosen from a video's review card.</i>")
            )
            cover_to_show = {"a": var_a, "b": var_b, "c": var_c}[selected]
            if not cover_to_show.exists():
                cover_to_show = var_b if var_b.exists() else (var_a if var_a.exists() else var_c)
            if send_photo and cover_to_show.exists():
                from .credits import sha256_file
                # The key names the cover's bytes: a redrawn cover is never shown from an older upload (TG-G3 R5)
                send_photo(cover_to_show, caption, buttons,
                           cache_key=f"cover:{run_dir.name}:{selected}:{sha256_file(cover_to_show)}")
                return ""
            return caption
        if command in ("cov", "covlock"):
            parts = args.split(":")
            if len(parts) >= 2:
                r_name, var_letter = db.resolve_run(parts[0]), parts[1].lower()   # a run key or its full ID
                from .config import OUTPUT_DIR
                if Path(r_name).name != r_name or r_name in (".","..") or var_letter not in ("a","b","c"):
                    raise ValueError("Invalid cover reference")
                r_dir = (OUTPUT_DIR / r_name).resolve()
                if r_dir.parent != OUTPUT_DIR.resolve():
                    raise ValueError("Invalid cover path")
                run = db.get_run(r_name)
                if not run or run.get("status") != "pending_approval":
                    return "This run is not awaiting review; its cover cannot be changed."
                if (db.get_approval(r_name) or {}).get("decision") != "pending":
                    return "This review is closed; its cover cannot be changed."
                if command == "cov":
                    return "Preview selection only. Use the cover panel to preview and Lock to commit."
                var_file = (r_dir / f"thumbnail_variant_{var_letter}_blueprint.jpg" if var_letter == "a"
                            else r_dir / f"thumbnail_variant_{var_letter}_intrigue.jpg" if var_letter == "b"
                            else r_dir / f"thumbnail_variant_{var_letter}_minimal.jpg")
                if var_file.exists():
                    approval = db.get_approval(r_name) or {}
                    with db._conn() as conn:
                        changed = conn.execute("UPDATE approvals SET telegram_message_id=NULL, revision=revision+1 WHERE run_id=? AND decision='pending' AND revision=?", (r_name, approval.get("revision",0))).rowcount
                    if not changed:
                        return "Review changed; cover was not modified."
                    import shutil
                    from PIL import Image
                    shutil.copy2(var_file, r_dir / "thumbnail_cover.jpg")
                    try:
                        im = Image.open(r_dir / "thumbnail_cover.jpg")
                        # lane B cycle 3 (QF-101): the grid tile is a 4:4:4 cover JPEG like every cover
                        from .visual_engine import grid_crop, save_cover_jpeg
                        save_cover_jpeg(grid_crop(im), r_dir / "thumbnail_profile_grid.jpg", "grid")
                    except Exception:
                        pass
                    style_name = "Forensic Blueprint" if var_letter == "a" else "Discovery Intrigue" if var_letter == "b" else "Cinematic Minimal"
                    action_word = "locked" if command == "covlock" else "selected and locked"
                    locked = f"✅ Cover {action_word}: <b>Variant {var_letter.upper()} ({style_name})</b>"
                    # The review in the chat shows the new cover and can be approved at once: its cover photo is
                    # replaced in place and the same card bound to the new copy. Resending the whole review (rc72)
                    # put a second card in the chat (prod, 2026-10-29); it stays the fallback, and replaces the
                    # earlier card. A resend that fails says what it always said.
                    refresh = (run_actions or {}).get("cover")
                    if refresh is not None:
                        try:
                            if refresh(r_name):
                                return f"{locked}. The review card above now shows it; approve from there."
                        except Exception as e:
                            log.warning("Review card not updated in place after the cover lock for %s: %s", r_name, e)
                    resend = (run_actions or {}).get("resend")
                    if resend is not None:
                        try:
                            resend(r_name)   # queues the send (the review wait sends the card)
                            return f"{locked}. The review card is being sent again with it, below."
                        except Exception as e:
                            log.warning("Review card not re-sent after the cover lock for %s: %s", r_name, e)
                    return (f"{locked} for <code>{html.escape(r_name)}</code>. Its review card no longer matches it, so it cannot "
                            "be approved until the review is sent again.")
            return "Cover was not changed: the requested variant is missing or invalid."
        if command == "audit" and args.split()[:1] == ["agent"]:
            from .telegram_ui import nav
            return agent_session(db, args.partition(" ")[2]), nav("caudit:")
        if command == "audit":
            limit = 10
            if args.strip().isdigit():
                limit = min(50, max(1, int(args.strip())))
            logs = db.list_audit_logs(limit=limit)
            if not logs:
                return "🛡️ No audit log entries recorded yet."
            lines = [f"🛡 <b>Activity</b> · last {len(logs)}", ""]
            for l in logs:
                st_icon = "🟢" if l.get("status") == "allowed" else "🔴"
                ts = show_time(l.get("created_at"), "%d %b %H:%M:%S %Z") if l.get("created_at") else ""   # as elsewhere
                actor = str(l.get("username") or "").strip()
                uid = str(l.get("user_id") or "").strip()
                if not actor or actor in ("-", "_", "none", "unknown"):
                    actor = f"op:{uid[-4:]}" if uid else "operator"
                elif actor == "agent":   # rc92: an agent's marked session
                    actor = "🤖 agent"
                elif not actor.startswith("@") and not actor.startswith("op:"):
                    actor = f"@{actor}"

                act = str(l.get("action") or l.get("event_type") or "").strip()
                raw_pl = str(l.get("payload") or "").strip()
                header = f"{st_icon} <code>{ts}</code> • <b>{html.escape(actor)}</b>"
                if act:
                    header += f" (<i>{html.escape({'callback_query': 'button'}.get(act, act))}</i>)"

                if len(raw_pl) <= 35 and "\n" not in raw_pl:
                    # What was done, then the raw record as evidence (it showed only "cdash:", "rsn:16:other").
                    name = audit_action_name(raw_pl)
                    lines.append(f"{header} → " + (f"{html.escape(name)} " if name else "") + f"<code>{html.escape(raw_pl)}</code>")
                else:
                    lines.append(f"{header}:\n<blockquote expandable>{html.escape(raw_pl)}</blockquote>")
            return "\n".join(lines)
        if command in ("start", "dashboard"):  # /start is Telegram's own first command
            dash_text, dash_buttons = dashboard_text_and_buttons(db, next_run(), assets_dir=assets_dir)
            if send_message:
                send_message(dash_text, dash_buttons)
                return ""
            return dash_text
        if command == "cdash":
            dash_text, _ = dashboard_text_and_buttons(db, next_run(), assets_dir=assets_dir)
            return dash_text
        if command in ("accounts", "caccounts"):
            from . import accounts
            accounts.check(db, force=True)
            return "🔗 <b>Accounts</b>\n\n" + accounts.status_line(db), [[{"text": "🔄 Check again", "callback_data": "caccounts:"}], [HOME]]
        if command in ("help", "chelp", "commands"):
            from .telegram_commands import GROUPS, help_text
            if not send_message and command == "help":
                return HELP
            from .telegram_commands import find_group
            group = find_group(args) or "Everyday"
            others = [{"text": f"📖 {name}", "callback_data": f"chelp:{name}"} for name in GROUPS if name != group]
            return (f"❓ <b>Help</b> · {html.escape(group)}\n\n" + help_text(group),
                    [others[i:i + 2] for i in range(0, len(others), 2)] + [[HOME]])
        if command in ("progress", "cprog"):
            active_prog = db.get_active_progress() if hasattr(db, "get_active_progress") else None
            if args and (not active_prog or db.resolve_run(args) != active_prog.get("run_id")):
                run = db.get_run(db.resolve_run(args)) or {}
                status = run.get("status", "")
                # What happened to it, in words: "Run status: producing" on a run nobody was making read as alive
                # (a development test stopped from outside, 2026-10-28)
                said = ("is no longer being made: the process making it ended without finishing. Nothing was posted; "
                        "it is cleared within 10 minutes and its topic goes back to the queue" if status == "producing"
                        else f"ended: {run_state_word(db, run)}" if status else "is no longer recorded")
                note = f"\n<blockquote expandable>{html.escape(short_reason(run.get('error') or '', 600))}</blockquote>" if run.get("error") else ""
                return (f"ℹ️ This progress card is no longer current: {html.escape(db.run_label(run['run_id']) if run else 'the run')} "
                        f"{html.escape(said)}.{note}", [[HOME]])
            if not active_prog:
                return ("⏸ <b>Nothing is being made right now</b>\n\nStart the next topic from the queue, or check "
                        "the last run in Full status.",
                        [[{"text": "📋 Queue", "callback_data": "qrefresh:"}, {"text": "📊 Full status", "callback_data": "cstat:"}], [HOME]])
            step = active_prog.get("step", 1)
            total_steps = active_prog.get("total_steps", 5)
            topic_title = active_prog.get("topic_title", "Unknown Topic")
            run_id = active_prog.get("run_id", "active_run")
            details = active_prog.get("details", "")
            mode = db.get_setting("run_mode:" + run_id)
            mode_text = "🧪 Dry run · publishing/scheduling skipped · generation may incur API costs" if mode == "dry_run" else "🔴 Live production" if mode == "live" else "⚠️ Run mode not recorded"
            worker_state = active_prog.get("worker_state", "unverified")
            if worker_state != "running":
                note = "The worker has exited or its PID was reused." if worker_state == "interrupted" else "Worker ownership is not recorded or cannot be verified."
                updated = show_time(active_prog.get("updated_at"), "%d %b %H:%M %Z") if active_prog.get("updated_at") else "unknown"
                return (f"⚠️ <b>Last recorded progress — {worker_state}</b>\n\n{html.escape(note)}\n"
                        f"{html.escape(topic_title)} · step {step}/{total_steps}\n"
                        f"Last update: {html.escape(updated)}\n"
                        "This is not confirmation of an active run. Check Jobs before starting another.",
                        [[{"text": "🧰 Jobs", "callback_data": "jobs:"}], [HOME]])

            from .telegram_bot import PROGRESS_STEPS as milestones
            lines = [
                mode_text,
                f"{hourglass()} <b>Progress</b>\n\n<b>{html.escape(topic_title)}</b> · started "
                + (show_time(active_prog.get('start_time'), '%H:%M %Z') if active_prog.get('start_time')
                   else 'earlier'),
                "",
            ]
            from .telegram_bot import progress_estimate, step_running_note
            bar, pct, eta, elapsed_sec, step_elapsed = progress_estimate(db, active_prog, step, total_steps)
            for idx, m in enumerate(milestones, start=1):
                if idx < step:
                    lines.append(f"✅ <b>Step {idx}/{total_steps}:</b> {m}")
                elif idx == step:
                    detail_str = f" <i>({html.escape(details)})</i>" if details else ""
                    lines.append(f"🔄 <b>Step {idx}/{total_steps}:</b> {m}...{detail_str}{step_running_note(step_elapsed)}")
                else:
                    lines.append(f"◽ <b>Step {idx}/{total_steps}:</b> {m}")

            lines.append(f"\nProgress: <code>[{bar}] {pct}%</code>")
            lines.append(f"⏱ <b>Elapsed:</b> {elapsed_sec // 60:02d}:{elapsed_sec % 60:02d} · <b>Time left:</b> {eta}")
            lines.append(f"Last stage update: {show_time(active_prog.get('updated_at'), '%H:%M:%S %Z') if active_prog.get('updated_at') else 'unknown'}")
            return "\n".join(lines)
        if command in ("ideas", "cideas"):
            from . import free_llm
            text = ("💡 <b>Ideas</b>\n\nResearch new ones, browse UNESCO marvels, or decide on ideas "
                    "already waiting (each has Add/Skip).\n\n<i>" + (
                        "Research is switched off: the monthly limit for heavy AI tasks is $0."
                        if config.PAID_FALLBACK_HEAVY_MONTHLY_USD <= 0 and not free_llm.claude_engine() else
                        "Research runs only when you press it. One press costs about $0.10, inside the monthly AI "
                        "limit.") + "</i>")
            started = running_job(db, "topic-research")
            research = ({"text": "🧰 Research running: Jobs", "callback_data": "jobs:"} if started else
                        {"text": "🔬 Research 3 new ideas", "callback_data": "cpropose:"})
            if started:
                text += f"\n\n🔬 <b>Research is running</b> (started {started}). Its result opens here when it finishes; keep browsing meanwhile."
            buttons = [[research],
                       [{"text": "🏛️ UNESCO marvels", "callback_data": "cdisc:"},
                        {"text": "📥 Waiting ideas", "callback_data": "cprop:"}],
                       [HOME]]
            if command == "cideas":
                return text, buttons
            if send_message:
                send_message(text, buttons)
                return ""
            return text
        if command == "edit":
            ref, _, user = args.strip().partition(" ")
            ref, _, wanted = ref.partition("@")   # a card's Edit names the revision it was delivered at
            run_id = db.resolve_run(ref)
            payload = (db.get_run(run_id) or {}).get("script_payload") or {}
            approval = db.get_approval(run_id) or {}
            if wanted and str(approval.get("revision")) != wanted:
                return "✏️ This review changed since that card was sent, so nothing was opened for editing."
            key = db.run_key(run_id)
            if approval.get("revision") is not None:
                key += f"@{approval['revision']}"
            setting = f"{EDIT_OPEN_KEY}:{user}" if user else EDIT_OPEN_KEY
            db.set_setting(setting, json.dumps({"run": key, "at": clock.time()}))
            return edit_prompt(payload, key)
        if command == "edittext":
            from . import story_retired
            key, _, text = args.partition(" ")
            if story_retired.EDIT_LINE.search(text):   # sent back from an earlier release's card: never a caption's words
                return story_retired.EDIT_REFUSED
            fields = {"title": "title", "first comment": "first_comment", "carousel caption": "carousel_caption",
                      "caption": "caption"}
            # Several fields in one reply ("title: X; first comment: Y", or one per line): a reply that did
            # this set the title to the whole text (dev, 2026-10-23).
            # After a label's colon, only spaces on the same line: "title:" left blank above "first comment: …"
            # made the title the whole next line (blank fields are ignored instead).
            parts = re.split(r"(?:^|\n|;\s*)[ \t]*(title|first comment|carousel caption|caption)[ \t]*:[ \t]*",
                             text.strip(), flags=re.IGNORECASE)
            changes = {fields[label.lower()]: value.strip().rstrip(";").strip()
                       for label, value in zip(parts[1::2], parts[2::2]) if value.strip()}
            if not changes and text.strip():
                changes = {"caption": text.strip()}  # no label: the whole reply is the caption, as before
            action = (run_actions or {}).get("edit")
            if action is None:
                return "Editing works while the bot or daemon is running."
            bound = re.fullmatch(r"([0-9]{1,19})@([0-9]{1,19})", key)
            if bound:
                return action(db.resolve_run(bound[1]), changes, expected_revision=int(bound[2]))
            return action(db.resolve_run(key), changes)
        if command == "cimprove":
            from . import improve
            text, buttons = improve.improve_text(db)
            return text, buttons + [[HOME]]
        if command in ("reviews", "creviews"):  # typed /reviews opens the same panel as the dashboard button
            pending, timed_out = reviews_waiting(db)
            candidates = post_candidates(db)
            if not pending and not timed_out and not candidates:
                # Not a dead end (QF-154): what stopped after rendering, and dry runs past the window, are named
                lines, buttons = reviews_pointers(db, [])
                return "\n".join(["No reviews are waiting."] + lines), buttons + [[HISTORY_BUTTON], [HOME]]
            if not pending and not timed_out:
                lines = ["🚀 <b>Post candidates</b> · finished dry runs of the last two days; each asks you to confirm.", ""]
                buttons = []
                for n, r in enumerate(candidates, 1):
                    lines.append(f"{n}. {html.escape(finish_label(db, r))}")   # ordered by finish (QF-156)
                    buttons.append([{"text": f"🚀 Post for real ({n})", "callback_data": f"postreal:{db.run_key(r['run_id'])}"}])
                more, more_buttons = reviews_pointers(db, candidates)   # the same trailing pointers (QF-154)
                return "\n".join(lines + more), buttons + more_buttons + [[HISTORY_BUTTON], [HOME]]
            # One numbered list, five to a page, a number button each (operator, 2026-10-25: every review is
            # listed; the list stopped at five and the buttons carried names cut to fit).
            items = [("waiting", p["run_id"]) for p in pending] + [("timed_out", r["run_id"]) for r in timed_out]
            pages = max(1, (len(items) + LIST_PAGE - 1) // LIST_PAGE)
            page = max(0, min(int(args) if args.strip().isdigit() else 0, pages - 1))
            shown = items[page * LIST_PAGE:(page + 1) * LIST_PAGE]
            lines = [f"🎬 <b>Reviews waiting</b> · {len(items)}" + (f" · page {page + 1} of {pages}" if pages > 1 else ""),
                     "Tap a number to open that video for review."]
            section = None
            for n, (kind, run_id) in enumerate(shown, page * LIST_PAGE + 1):
                if kind != section:
                    section = kind
                    if kind == "timed_out":  # its topic waits for this decision (TIMEOUT_HOLD_DAYS)
                        lines += ["", "⌛ <b>Timed out</b> · its topic waits for you: tap its number to resend it; "
                                  "its card then has the decision buttons"]
                    else:
                        lines.append("")
                from .review_evidence import MADE_BEFORE_NOTE, made_before_release
                stale = f" · {MADE_BEFORE_NOTE}" if made_before_release(db, run_id) else ""   # r5: as its card says
                lines.append(f"{n}. {html.escape(db.run_label(run_id))}{stale}")
            from .review_panel import STATE, has_delivery_manifest
            from .telegram_state import get_record
            panel = config.TELEGRAM_CLEAN_CHAT and db.get_telegram_card("layout:review")
            actions = []
            for kind, run_id in shown:
                record = get_record(db, STATE, run_id) if panel and kind == "waiting" else None
                action = "rvshow" if has_delivery_manifest(record) else "resend"
                actions.append(f"{action}:{db.run_key(run_id)}")
            buttons = number_buttons(actions, page * LIST_PAGE + 1)
            more, more_buttons = reviews_pointers(db, [])   # this page lists no candidates: History keeps them
            return ("\n".join(lines + more), buttons + pager("creviews:", page, pages) + more_buttons
                    + [[HISTORY_BUTTON], [HOME]])
        if command in ("digest", "cdigest"):  # the week's digest, in the panel (operator, 2026-10-25)
            record, reason = _digest_record(db)
            from . import improve
            return (record["text"] if record else "📰 <b>Weekly digest</b>\n"
                    + (reason or "No digest recorded in the last 7 days.") + " " + digest_due_words(next_run())
                    ), improve.safety_buttons(db) + [[HOME]]
        if command in ("history", "chistory"):  # typed /reviews history opens Review history
            _service_seen(db)   # UI-01g: "Back online" asked for this look
            text, buttons = review_history(db, int(args) if args.strip().isdigit() else 0)
            return text, buttons + [[HOME]]
        if command == "chist":
            if not args.strip():
                return handle("chistory", "")
            return history_details(db, args.strip())
        if command in ("cstat", "status"):
            # The health of the whole, and the doors to its records (the 2026-10-25 overhaul): audience,
            # accounts, alerts, activity, improvements, the digest and the jobs all live here.
            offer = None if is_paused(db) or not today.not_in_order(db) else render_offer(db, assets_dir)[0]
            number = next((i for i, t in enumerate(db.list_all_topics(), 1) if offer and t["id"] == offer["id"]), None)
            # rc92: the way out stands beside the fault
            way_out = ([{"text": "▶️ Resume", "callback_data": "cresume:"}] if is_paused(db) else
                       [offer_button(offer, number, "🎬 Make")]
                       if offer and number and not db.get_active_progress() else [])
            return status_text(db, next_run(), voice_quota()), ([way_out] if way_out else []) + [
                [{"text": "📈 Audience", "callback_data": "canalytics:"}, {"text": "🔗 Accounts", "callback_data": "caccounts:"}],
                [{"text": "🗒️ What happened", "callback_data": "cnotices:"} if config.TELEGRAM_CLEAN_CHAT
                 else {"text": "🔔 Alerts", "callback_data": "calerts:"}, {"text": "🛡 Activity", "callback_data": "caudit:"}],
                [{"text": "🧭 Improvements", "callback_data": "cimprove:"}, {"text": "📰 Digest", "callback_data": "cdigest:"}],
                [{"text": "🧰 Jobs", "callback_data": "jobs:"}], [HOME]]
        if command in ("analytics", "canalytics"):  # the dashboard; typed subcommands open its other screens
            if args.replace(":", " ").lower().split()[:1] in (["chart"], ["graph"]):  # /analytics chart (2026-10-29)
                return handle("cachart", "")
            return analytics_screen(db, args)
        if command in ("cachart", "chart"):
            # The audience chart as a photo, like the contact sheet: sent, then "" so no text reply follows.
            # Without a photo sender (or when sending fails) its figures come as text (2026-10-29).
            if send_photo is None:
                return audience_chart_text(db)
            from . import audience_chart
            from .config import OUTPUT_DIR
            from .font_engine import GlyphRefused
            from .telegram_ui import with_nav
            from .typography import LayoutError
            try:
                info = audience_chart.chart_for(db, Path(OUTPUT_DIR) / "audience_chart.png")
            except GlyphRefused as e:     # QF-94: a title no bundled face draws is never drawn short
                chars, scripts = html.escape(" ".join(e.missing)), html.escape(", ".join(e.scripts))
                return audience_chart_text(db, note=f"The chart could not draw {chars} ({scripts}); its figures are "
                                                    "below.")
            except LayoutError:   # QF-23: a Reel's name that fits the chart only cut: the figures as text instead
                return audience_chart_text(db, note="A Reel's name does not fit the chart whole; its figures are below.")
            if send_photo(Path(info["path"]), html.escape(info["caption"]), with_nav([], "canalytics:")):
                return ""
            return audience_chart_text(db, note="The chart could not be sent; its figures are below.")
        if command == "caplat":  # caplat:<ig|fb|yt|ytlong|carousels>[:<page from 0>]
            channel, _, page = args.partition(":")
            return analytics_platform(db, ANALYTICS_WORDS.get(channel, "ig"),
                                      int(page) if page.isdigit() else 0)
        if command == "cavideo":
            return analytics_video(db, args)
        if command == "capick":
            return analytics_picker(db, int(args) if args.strip().isdigit() else 0)
        if config.TELEGRAM_CLEAN_CHAT and command in ("cnotices", "calerts", "alerts"):
            return notices_screen(db, args)   # the clean chat's notices (UI-01): the panel's items, 90 days
        if command in ("caudit", "calerts"):
            # The screen's own reply, not wrapped again: a (text, buttons) pair inside another showed its repr,
            # quotes and escapes on the Alerts screen (operator, 2026-10-25).
            reply = handle("audit" if command == "caudit" else "alerts", "10")
            return reply if isinstance(reply, tuple) else (reply, [[HOME]])
        if command == "ccov":
            return handle("covers", args)  # the latest render, whichever topic it is
        if command == "ccar":   # ccar:<run>[:<page>] the review's carousel preview (QF-81)
            return carousel_preview_screen(db, args, (run_actions or {}).get("carpreview"), send_photo)
        if command in ("carredraw", "carspace", "carexpire"):
            # carredraw:<booking id>: a held carousel drawn again for its next slot; carspace / carexpire (QF-73): a
            # carousel sensitive-topic spacing leaves no slot for, posted anyway at its next slot or let expire
            action = (run_actions or {}).get(command)
            if action is None:   # not done: the hold's item stays open (UI-01)
                from .notifications import Outcome
                return Outcome("That button only works while the daemon is running.", done=False)
            return on_episode(db, booking_run(db, args.strip()), action(args.strip()))   # rc84 item 4: in place
        if command == "cprop":
            from . import topic_proposer
            from .models import TopicProposal
            waiting = topic_proposer.pending(db)
            if not waiting:
                return "💡 No topic proposals waiting. Research new ideas from Topic ideas.", [[{"text": "← Topic ideas", "callback_data": "cideas:"}], [HOME]]
            slugs = list(waiting)
            index = slugs.index(args) if args in waiting else min(int(args), len(slugs) - 1) if args.isdigit() else 0
            slug = slugs[index]
            p = TopicProposal.model_validate(waiting[slug])
            text = f"💡 <b>Waiting idea {index + 1} of {len(slugs)}</b>\n\n" + topic_proposer.proposal_text(p)
            return text, [[{"text": "➕ Add", "callback_data": f"ptadd:{index}:{slug}"}, {"text": "✖ Skip", "callback_data": f"ptskip:{index}:{slug}"}],
                          *pager("cprop:", index, len(slugs)), [{"text": "← Topic ideas", "callback_data": "cideas:"}], [HOME]]
        if command in ("ptadd", "ptskip"):
            from . import topic_proposer
            index, _, slug = args.partition(":") if args.partition(":")[0].isdigit() else ("0", "", args)
            if slug in topic_proposer.pending(db):
                (topic_proposer.add if command == "ptadd" else topic_proposer.skip)(db, slug)
            return handle("cprop", index)  # the idea that moved into this place
        if command == "cdisc":
            return handle("discoverpanel", args or ":0")   # every theme, as typed /ideas unesco shows
        if command == "cmusic":
            return handle("music", "")
        if command in ("mfmenu", "musicmenu") or (command == "music" and not args):
            from . import music
            pending = music.pending_tracks()
            library = music.load_library()
            approved = sum(bool(t.get("reviewed")) for t in library)
            retired = music.retired_tracks()   # QF-84's set: data/music/rotation.json
            rotating = sum(music.in_rotation(t, retired) for t in library)
            text = (f"🎵 <b>Music</b>\n{approved} approved ({rotating} in rotation) · {len(pending)} waiting for review\n\n"
                    "<i>Instrumental tracks for historical documentaries. Find them, listen, then approve; nothing new is approved on its own.</i>")
            if command == "mfmenu":
                return f"🎵 <b>Find music</b>\n\nChoose a documentary mood. Fetches up to {config.MUSIC_FETCH_PER_MOOD} new CC0/CC BY tracks per mood; no paid generation. Each one waits for your review.", [[job_button(db, f"mfetch:{mood}", mood.title(), f"⏳ Fetching {mood}… · Jobs")] for mood in music.MOODS] + [[job_button(db, "mfetch:all", "All moods", "⏳ Fetching all moods… · Jobs")], [{"text": "← Music", "callback_data": "musicmenu:"}], [HOME]]
            buttons = [[{"text": "🔎 Find tracks", "callback_data": "mfmenu:"}, {"text": f"🎧 Review ({len(pending)})" if pending else "🎧 Review", "callback_data": "mreview:"}],
                       [{"text": "📚 Approved tracks", "callback_data": "mlibrary:0"}]]
            removed = music.latest_track_removal()
            if removed:
                token, title = removed
                text += f"\n\nLast removed · {html.escape(title)}"
                buttons.append([{"text": "Undo last removal", "callback_data": f"mreview:undo {token}"}])
            return text, buttons + [[HOME]]
        if command == "mlibrary":
            from . import music
            tracks = [t for t in music.load_library() if t.get("reviewed")]
            page = max(0, int(args)) if args.isdigit() else 0
            start = page * 5
            lines = [f"🎵 <b>Music library</b> · {len(tracks)} tracks"]
            published = db.music_published_uses()   # a use is a published Reel (QF-84), not a pick or a dry run
            retired = music.retired_tracks()
            for track in tracks[start:start+5]:
                state = " · retired" if track["file"] in retired else f" · {published.get(track['file'], 0)} published"
                lines.append(f"\n<b>{html.escape(track['title'])}</b>\n{html.escape(track['mood'])} · "
                             f"{html.escape(music.license_name(track))}{state}")
            pages = max(1, -(-len(tracks) // 5))
            if pages > 1:
                lines[0] += f" · page {page + 1} of {pages}"
            return "\n".join(lines), pager("mlibrary:", page, pages) + [[{"text": "← Music", "callback_data": "musicmenu:"}], [HOME]]
        if command == "mfetch":
            from scripts.fetch_music import fetch_music_tracks
            added = fetch_music_tracks(mood=None if args == "all" else args, add_count=config.MUSIC_FETCH_PER_MOOD)
            return f"🎵 Downloaded {added} new track(s). Listen and approve before use.", [[{"text": "Review waiting", "callback_data": "mreview:"}], [{"text": "← Music", "callback_data": "musicmenu:"}], [HOME]]
        if command == "music" and args:
            action, _, ref = args.partition(" ")
            if action == "fetch":
                return handle("mfetch", ref) if ref else handle("mfmenu", "")
            if action in ("review", "approved"):
                return handle("mreview" if action == "review" else "mlibrary", ref)
        if command == "cimages":
            # The Pictures hub (2026-10-25 overhaul): where every set stands, then the doors: the sets
            # themselves, the covers of the latest render, and footage you hold the rights to.
            return ("🖼 <b>Pictures</b>\n\n" + images_text(assets_dir, db=db),
                    [[{"text": "📂 Photo sets", "callback_data": "imagepick:0"}, {"text": "🎨 Covers", "callback_data": "ccov:"}],
                     [{"text": "🎞 Footage", "callback_data": "cfootage:"}], [HOME]])
        if command == "cfootage":
            reply = handle("footage", "")  # its own (text, buttons): never a pair wrapped in a pair
            return reply if isinstance(reply, tuple) else (reply, [[HOME]])
        if command == "imagepick":
            topics = db.list_all_topics()
            pages = max(1, -(-len(topics) // 8))
            page = min(int(args) // 8 if args.isdigit() else 0, pages - 1)  # the argument is the first item's offset
            shown = list(enumerate(topics, 1))[page * 8:page * 8 + 8]
            # Full titles wrap in the message; the buttons carry only the numbers.
            lines = ["🖼 <b>Photo sets</b>" + (f" · page {page + 1} of {pages}" if pages > 1 else ""), ""]
            lines += [f"<b>#{i}</b> · {html.escape(t['title'])}" for i, t in shown]
            numbers = [{"text": str(i), "callback_data": f"imagehelp:{topic_ref(t['id'])}"} for i, t in shown]
            nav = [[{**b, "callback_data": "imagepick:" + str(int(b["callback_data"].rpartition(":")[2]) * 8)} for b in row]
                   for row in pager("imagepick:", page, pages)]
            return "\n".join(lines), [row for row in (numbers[:4], numbers[4:]) if row] + nav + [[HOME]]
        if command in ("image", "imagehelp"):
            if not args:
                return handle("imagepick", "")
            from .telegram_images import topic_for
            topic = topic_for(db, args)
            args = topic_ref(topic["id"])
            # The registered topic, whether or not it has a photo set yet: Fetch and Upload are how a first set is
            # made (TG-G3 review: 8 of 39 development topics had none, and this screen failed before offering them).
            heading = f"🖼 <b>#{topic['serial']} · {html.escape(topic['title'])}</b>"
            back = [[{"text": "← Photo sets", "callback_data": "imagepick:0"}], [HOME]]
            try:
                t_dir = _topic_asset_dir(assets_dir, topic["id"])
                cr = load_credits(t_dir)
                # where the set stands (operator, 2026-10-25)
                summary = ("\n".join(review_caption(t_dir, title=topic["title"], credits=cr).split("\n")[2:]).strip()
                           if cr["images"] else "No photos yet.")
            except PHOTO_RECORD_ERRORS:   # a damaged record is named, never a crash (TG-G4 review S1-2)
                return heading + "\n\nPhoto credits unreadable.", back
            from .telegram_images import fetch_hold, subject_line
            hold = fetch_hold(topic["id"])   # Fetch is offered only where it can run (TG-G4 review S2-2)
            upload = {"text": "📎 Upload my image", "callback_data": f"upload:{args}"}
            buttons = [[upload] if hold else
                       [job_button(db, f"fetchimages:{args}", "🔎 Fetch more" if cr["images"] else "🔎 Fetch photos"), upload]]
            if cr["images"]:
                buttons.append([{"text": "🖼 Review the set", "callback_data": f"review:{args}"}])
            # The page its photos are checked against, and the way to set it on a topic of this host (rc87)
            subject, settable = subject_line(topic["id"], topic["serial"])
            if settable:
                buttons.append([{"text": "📖 Set the subject page",
                                 "copy_text": {"text": f"/photos {args} subject "}}])
            note = (f"\n\n{html.escape(subject)}" if subject else "") + (f"\n\n🔎 {html.escape(hold)}" if hold else "")
            doors = ("Fetch licensed photos, upload your own with guided prompts, or review this set." if cr["images"]
                     else "Fetch licensed photos or upload your own with guided prompts.")
            return f"{heading}\n\n{summary}{note}\n\n{doors} New images need human review.", buttons + back
        if command == "fetchimages":
            if not args:
                return handle("imagepick", "")
            from .telegram_images import fetch_images, held_licences_text
            topic_id, count, licences = fetch_images(db, assets_dir, args)
            args = topic_ref(topic_id)
            name = (db.get_topic_by_id(topic_id) or {}).get("title") or topic_id.replace("_", " ")   # its name, not its id
            held = held_licences_text(licences)   # photos whose licence was read again at its source (rc87)
            return (f"🖼 <b>Photos fetched</b>\n{count} eligible photo{'s' if count != 1 else ''} for "
                    f"<b>{html.escape(name)}</b>; review {'it' if count == 1 else 'them'} before a video uses "
                    f"{'it' if count == 1 else 'them'}." + (f"\n{html.escape(held)}" if held else ""),
                    [[{"text": "🖼 Review the set", "callback_data": f"review:{args}"}],
                     [{"text": "← Topic pictures", "callback_data": f"imagehelp:{args}"}], [HOME]])
        if command == "cpause":
            handle("pause", "")
            dash_text, dash_buttons = dashboard_text_and_buttons(db, next_run(), assets_dir=assets_dir)
            return f"⏸ <b>Paused</b>: no scheduled runs or posts until you resume.\n\n{dash_text}", dash_buttons
        if command == "cresume":
            handle("resume", "")
            dash_text, dash_buttons = dashboard_text_and_buttons(db, next_run(), assets_dir=assets_dir)
            return f"▶️ <b>Resumed</b>: scheduled runs and posts are back on.\n\n{dash_text}", dash_buttons
        if command == "images":
            action, _, ref = args.partition(" ")
            if action in {"fetch", "upload", "review"}:
                return handle({"fetch": "fetchimages", "upload": "image", "review": "review"}[action], ref)
            if args:
                return handle("imagehelp", args)
            if send_message:
                return handle("cimages", "")
            return images_text(assets_dir, db=db)
        if command == "reviewpick":
            # Every topic with fetched images, paged, each marked approved / needs review / too few images
            # (the picker used to stop at the first five queued topics, which hid the rest).
            sets = []
            for serial, t in enumerate(db.list_all_topics(), 1):
                try:
                    status = _photo_set_status(_topic_asset_dir(assets_dir, t["id"]))
                except ValueError:
                    status = None
                if status is None:   # listed as unreadable, so it can be opened and fixed (TG-G4 review S1-2)
                    sets.append((serial, t, None, "⚠️", ""))
                elif status[0]:
                    count, reviewed, r, images = status   # the video's count (2026-10-28)
                    mark = ("✅" if r["ready"] or r["pending"] else
                            "⛔" if reviewed or count < MIN_SCENE_IMAGES or r["rights_short"] else "⚠️")
                    sets.append((serial, t, count, mark, documentary_photos(t["id"], images)))
            back = [[{"text": "← Pictures", "callback_data": "cimages:"}], [HOME]]
            if not sets:
                return "🖼 <b>Photo sets</b>\n\nNo topic has fetched photos yet. Open Pictures to fetch or upload some.", back
            pages = -(-len(sets) // 8)
            page = min(int(args) if args.isdigit() else 0, pages - 1)
            shown = sets[page * 8:page * 8 + 8]
            counts = {m: sum(1 for _, _, count, mark, _ in sets if count is not None and mark == m)
                      for m in ("✅", "⚠️", "⛔")}
            lines = [f"{mark} <b>#{n}</b> · {html.escape(t['title'])} · "
                     + (f"{count} images" if count is not None else "Photo credits unreadable")
                     + (f" · {doc}" if doc else "")
                     for n, t, count, mark, doc in shown]
            text = ("🖼 <b>Photo sets</b>" + (f" · page {page + 1} of {pages}" if pages > 1 else "")
                    + f"\n✅ approved {counts['✅']} · ⚠️ needs your review {counts['⚠️']} · ⛔ fewer than at least {MIN_SCENE_IMAGES} usable pictures {counts['⛔']}\n\n"
                    + "\n".join(lines))
            numbers = [{"text": str(n), "callback_data": f"{'imagehelp' if count is None else 'review'}:{topic_ref(t['id'])}"}
                       for n, t, count, _, _ in shown]
            return text, [row for row in (numbers[:4], numbers[4:]) if row] + pager("reviewpick:", page, pages) + back
        if command == "review":
            ref = args.strip()
            if not ref:
                text, buttons = handle("reviewpick", "0")
                if send_message:
                    send_message(text, buttons)
                    return ""
                return text, buttons
            topic_dir = _resolve_topic_dir(ref, assets_dir, db=db)
            if send_sheet(topic_dir):
                return ""
            return review_caption(topic_dir, title=set_title(topic_dir))
        if command in ("drop", "keep", "unkeep"):
            parts = args.split()
            revision = parts[1][1:] if len(parts) >= 2 and parts[1].startswith("@") else ""
            nums = parts[2:] if revision else parts[1:]
            if not nums or not all(n.isdecimal() for n in nums):
                title = "Remove photos from a set" if command == "drop" else "Keep photos for the video"
                return (f"<b>{title}</b>\n\nOpen the numbered sheet, copy the edit command, and add the tile numbers.",
                        [[{"text": "🖼 Photo sets", "callback_data": "imagepick:0"}], [HOME]])
            topic_dir = _resolve_topic_dir(parts[0], assets_dir, db=db)
            ref = topic_ref(topic_dir.name)
            back = [[{"text": "Open current set", "callback_data": f"review:{ref}"}], [HOME]]
            try:
                numbers = [int(n) for n in nums]
                if command == "drop":
                    msg = drop_images(topic_dir, numbers, revision) + f" Undo is available for {PHOTO_UNDO_MINUTES} minutes."
                else:
                    msg = keep_images(topic_dir, numbers, revision, keep=command == "keep")
            except (StalePhotoSelection, PoolBusy) as stale:   # a fetch or screening holds the set: nothing changed
                msg = str(stale)
            if revision in available_photo_drops(topic_dir):
                back.insert(0, [photo_undo_button(ref, revision)])
            return html.escape(msg) + f"\n<b>{html.escape(set_title(topic_dir))}</b>", back
        if command == "photosubject":   # the English Wikipedia page a topic's photos are checked against (rc87)
            ref, _, page = args.strip().partition(" ")
            page = " ".join(page.split())
            if not ref or not page:
                return ("📖 <b>Subject page</b>\n\nType /photos N subject and the exact title of the topic's English "
                        "Wikipedia page, as the page writes it.",
                        [[{"text": "🖼 Photo sets", "callback_data": "imagepick:0"}], [HOME]])
            from .telegram_images import topic_for
            topic = topic_for(db, ref, check_producing=False)   # searches only: the next fetch reads them
            ref = topic_ref(topic["id"])
            named = f"\n<b>{html.escape(topic['title'])}</b>"
            back = [[{"text": "🖼 Topic pictures", "callback_data": f"imagehelp:{ref}"}], [HOME]]
            from .photo_queries import subject_names
            found = subject_names(page)   # asked before the topic store is locked: it can wait out a rate limit
            if not found.get("qid"):
                why = ("Wikidata did not answer, so the page could not be checked. Try again in a few minutes."
                       if found.get("unchecked") else
                       f"“{page}” is not an exact English Wikipedia page title (nor a redirect to one), or it is a "
                       "disambiguation page. Copy the title from the top of the page.")
                return f"📖 <b>Subject page not set</b>\n{html.escape(why)}{named}", back
            # A spec written before its page's names were recorded: the earlier page's names, asked now (review R1)
            from .telegram_images import _image_queries
            earlier = _image_queries().get(topic["id"]) or {}
            previous = None
            if earlier.get("wikidata_title") and not isinstance(earlier.get("subject_derived"), dict):
                previous = subject_names(str(earlier["wikidata_title"]))
                if previous.get("unchecked"):
                    return ("📖 <b>Subject page not set</b>\nWikidata did not answer for the earlier page, so its "
                            f"names could not be taken out. Try again in a few minutes.{named}", back)
            from . import topic_proposer
            try:
                spec = topic_proposer.set_subject_page(topic["id"], page, found, previous=previous)
            except ValueError as refused:
                return f"📖 <b>Subject page not set</b>\n{html.escape(str(refused))}{named}", back
            topic_intake.release_hold(topic["id"], assets_dir)   # rc92: the nightly check may look for its pictures now
            page = spec["wikidata_title"]   # as Wikipedia writes it
            label = str(found.get("label") or "")
            item = f" ({label})" if label and label.casefold() != page.casefold() else ""
            return (f"📖 <b>Subject page set</b>: {html.escape(page + item)}{named}\nThe next photo fetch checks its "
                    f"photos against this page and searches first for “{html.escape(spec['queries'][0])}”.", back)
        if command == "restore":   # the photos the automatic review dropped, back as kept by you (row A3)
            from .credits import dropped_revision, restore_images, review_dropped
            parts = args.split()
            if not parts:
                return ("<b>Dropped photos</b>\n\nOpen a photo set and tap its Dropped by review button.",
                        [[{"text": "🖼 Photo sets", "callback_data": "imagepick:0"}], [HOME]])
            topic_dir = _resolve_topic_dir(parts[0], assets_dir, db=db)
            ref = topic_ref(topic_dir.name)
            title = f"\n<b>{html.escape(set_title(topic_dir))}</b>"
            back = [[{"text": "Open current set", "callback_data": f"review:{ref}"}], [HOME]]
            if len(parts) > 1:
                revision, nums = parts[1].removeprefix("@"), parts[2:]
                if not parts[1].startswith("@") or not nums or not all(n.isdecimal() for n in nums):
                    return ("Copy the restore command from the dropped photos' sheet and add the tile numbers."
                            + title, back)
                try:
                    msg = restore_images(topic_dir, [int(n) for n in nums], revision)
                except ValueError as refused:   # a changed list (StalePhotoSelection), a busy set, a wrong number
                    msg = str(refused)
                return html.escape(msg) + title, back
            rows = review_dropped(topic_dir)
            if not rows:
                return "No photos dropped by the automatic review can be put back in this set." + title, back
            revision = dropped_revision(topic_dir, rows)
            from .credits import dropped_name, rights_gap
            listed = [f"{dropped_name(n, row)}: "
                      + ((row.get("vision_review") or {}).get("reason") or "no reason recorded")
                      + (f" · held back for rights: {rights_gap(row)}" if rights_gap(row) else "")
                      for n, row in enumerate(rows, 1)]
            caption = (f"🖼 <b>Dropped photos</b> · {len(rows)}{title}\n<i>The automatic review dropped these. Copy the "
                       "restore command and add the tile numbers: each comes back as kept by you.</i>\n"
                       + html.escape(clip_words("\n".join(listed), 560)))
            buttons = [[{"text": "📎 Copy restore command",
                         "copy_text": {"text": f"/photos {ref} restore @{revision} "}}], *back]
            if send_photo is not None:
                import tempfile
                with tempfile.TemporaryDirectory() as scratch:   # never in the set: its sheet's digest covers it
                    sheet = write_contact_sheet(topic_dir, rows, path=Path(scratch) / "dropped_sheet.jpg")
                    if send_photo(sheet, caption, buttons):
                        return ""
            return caption, buttons
        if command in ("phundo", "photoundo"):   # photoundo: buttons sent before the shorter name
            ref, _, revision = args.partition("@")
            topic_dir = _resolve_topic_dir(ref, assets_dir, db=db)
            from .credits import UNDO_ALREADY_KEPT
            with kept_guard:
                waiting = f"photo:{topic_dir.name}:{revision}" in kept_now
            try:
                if waiting:
                    msg = UNDO_ALREADY_KEPT
                elif producing(topic_dir.name):   # a run may be reading the photos: kept until it ends (P1)
                    msg = queue_photo_undo(topic_dir, revision, PHOTO_UNDO_KEPT_FOR_RUN)
                else:
                    msg = undo_photo_drop(topic_dir, revision)
            except PoolBusy:
                msg = queue_photo_undo(topic_dir, revision)
            return msg + f"\n<b>{html.escape(set_title(topic_dir))}</b>", [
                [{"text": "Open current set", "callback_data": f"review:{topic_ref(topic_dir.name)}"}], [HOME]]
        if command in ("music", "mreview", "mkeep", "mdel", "mcancel", "mnext"):
            from . import music
            reply = ""
            undo = []
            if command in ("mkeep", "mdel"):
                decision, token = music.review_track(args, keep=command == "mkeep")
                reply = html.escape(decision)
                if token:
                    undo = [[{"text": f"Undo removal ({music.REMOVE_UNDO_MINUTES} min)", "callback_data": f"mreview:undo {token}"}]]
            elif command == "mreview" and args.startswith("undo "):
                reply = html.escape(music.undo_track_removal(args[5:]))
            elif command == "mcancel":  # Cancel on cards from earlier releases: up to the Music menu
                return handle("musicmenu", "")
            to_music = {"text": "← Music", "callback_data": "musicmenu:"}
            pending = music.review_queue()   # each waiting track with its own review key
            if not pending:
                approved = sum(1 for t in music.load_library() if t.get("reviewed"))
                return (reply + "\n" if reply else "") + (
                    f"🎵 No tracks waiting for review ({approved} approved). Find new tracks from Music."), undo + [[to_music], [HOME]]

            cur_idx = 0
            if command == "mnext":
                for idx, t in enumerate(pending):
                    if music.track_key(t) == args:
                        cur_idx = (idx + 1) % len(pending)
                        break
                reply = f"⏭ Skipped to track {cur_idx + 1} of {len(pending)}."
            elif command == "music" and args.strip():
                if args.strip().isdigit():
                    num = int(args.strip())
                    if 1 <= num <= len(pending):
                        cur_idx = num - 1

            nxt = pending[cur_idx]
            key = music.track_key(nxt)
            decide = music.decision_key(nxt)   # Keep and Remove name the audio and rights this card plays and shows
            buttons = [
                [
                    {"text": "✅ Keep Track", "callback_data": f"mkeep:{decide}"},
                    {"text": "🗑 Remove Track", "callback_data": f"mdel:{decide}"},
                ]
            ]
            # Leaving the review goes up one level (the track stays waiting), not all the way to the dashboard.
            buttons.append([{"text": "⏭ Next Track", "callback_data": f"mnext:{key}"}, to_music] if len(pending) > 1 else [to_music])
            buttons.extend(undo + [[HOME]])

            if send_audio is None or not send_audio(music.MUSIC_DIR / nxt["file"], (reply + "\n\n" if reply else "") + music.review_caption(nxt, len(pending)), buttons):
                caption = (reply + "\n" if reply else "") + music.review_caption(nxt, len(pending))
                return (caption, undo + [[to_music], [HOME]]) if undo else caption
            return reply or ""
        if command in ("post", "postreal"):
            # Your per-video go-ahead for a finished dry run: asked once, then "promote" does it (the daemon
            # stays in dry-run mode; only this run is posted or booked). Before, a good dry-run output could
            # be posted only from the command line as the pipeline account (2026-10-24).
            run_id = db.resolve_run(args.strip())
            run = db.get_run(run_id)
            if not run:
                return "🚀 Unknown run. Use the Run ID from its card or receipt."
            if run.get("status") not in ("simulated", "approved"):
                return f"🚀 {html.escape(db.run_label(run_id))} is {html.escape(run['status'].replace('_', ' '))}; only a finished dry run (simulated) can be posted."
            why = _promotion_problem(run, db)
            token = None if why else promotion_consent(db, run_id)
            if why or not token:
                # A typed /post or an old chat button: not offered where no list or page offers it (QF-156), read as
                # the live gate reads it (_promotion_problem). promote_run's live gate stays the last guard.
                why = why or "Its files cannot be read, so it cannot be checked for posting."
                label = html.escape(db.run_label(run_id))
                details = [{"text": "📄 Details", "callback_data": f"chist:{db.run_key(run_id)}"}]
                from .posting_view import legacy_new_version, new_version_button
                if legacy_new_version(db, run_id):   # what works for it, named and on this screen (TG G1 round 3c)
                    from .telegram_state import NEW_VERSION_ADVICE
                    return (f"🚀 <b>Not offered for posting</b>\n\n{label}\n\n{html.escape(why)} "
                            f"{html.escape(NEW_VERSION_ADVICE)}",
                            [[new_version_button(db, run_id)], details, [HOME]])
                return (f"🚀 <b>Not offered for posting</b>\n\n{label}\n\n{html.escape(why)}", [details, [HOME]])
            from .posting_view import consent_words, daily_mode_words, posting_plan
            what = consent_words(db, run_id, now=False)
            if what is None:
                return (f"🚀 <b>Not offered for posting</b>\n\n{html.escape(db.run_label(run_id))}\n\nNo posting "
                        "account is set up, so nothing can be posted. Set one up first.", [[HOME]])
            # One confirmation, used once, for this run as it is now (its approval, bytes, targets and plan), for
            # 5 minutes; its words say what posts, where and when (QF-162)
            buttons = [[{"text": "✅ Yes, post it", "callback_data": f"promote:{db.run_key(run_id)}:{token}"}]]
            later = posting_plan(db, run_id)["plan"] == "slots"
            if later:  # on demand (operator, 2026-10-24): the Reel at once, its carousel after it
                buttons.append([{"text": "⚡ Post now instead",
                                 "callback_data": f"postnow:{db.run_key(run_id)}:{token}"}])
            instead = (f"\n\n⚡ Post now instead: {html.escape(consent_words(db, run_id, now=True) or '')}"
                       if later else "")
            return (f"🚀 <b>Post this for real?</b>\n\n{html.escape(db.run_label(run_id))}\n\n"
                    f"{html.escape(what)} The release checks run in live mode first.{instead}\n\n"
                    f"{html.escape(daily_mode_words(db))}",
                    buttons + [[HOME]])
        if command in ("posts", "cposts"):
            _service_seen(db)   # UI-01g: "Back online" asked for this look
            page = int(args) if args.strip().isdigit() else 0
            text, buttons = posting_panel(db, page)
            from .posting_view import posting_pages
            pages = posting_pages(db)
            if page >= pages:   # rc86 A9: a page past the end is said; the last page is what is shown
                text = (f"<i>That page does not exist: Posting has {pages} page{'s' if pages != 1 else ''}. "
                        f"This is the last one.</i>\n\n{text}")
            return text, buttons + [[HOME]]
        if command == "cslots":  # the coming week's slots, booked or free (review, 2026-10-25)
            from .posting_view import slots_screen
            text, buttons = slots_screen(db, int(args) if args.strip().isdigit() else 0)
            return text, buttons + [[{"text": "🎬 Reels a day", "callback_data": "v2.reels:"}], [HOME]]
        if command in ("v2.reels", "v2.reelset"):   # rc92: one Reel a day, or up to two
            from . import cadence
            before = cadence.two(db)
            if command == "v2.reelset":
                cadence.set_allowed(db, args.strip())
            text, buttons = cadence.screen(db)
            if before and not cadence.two(db):
                text += "\n\nBooked Reels keep their times." + cadence.moved(db)
            return text, buttons + [[HOME]]
        if command.startswith("v2.time"):   # rc93: a post at your own day and time (src/own_time.py)
            from .own_time import answer
            text, buttons = answer(db, command, args, run_actions or {})
            return text, buttons + [[HOME]]
        if command == "postnowask":  # Post now publishes at once: it asks first
            from .posting_view import confirm_post_now
            text, buttons = confirm_post_now(db, db.resolve_run(args.strip()))
            return text, buttons + [[HOME]]
        if command.endswith("ask") and command[:-3] in ASKED_ACTIONS:
            from .posting_view import _booking, confirm_action
            # QF-167: retry, book again, post anyway and redraw say what they do first; Yes acts once
            text, buttons = confirm_action(db, command[:-3], args.strip())
            offered = any(b.get("callback_data", "").startswith(command[:-3] + ":") for row in buttons for b in row)
            booking = _booking(db, args.strip()) if command[:-3] in ("retrypost", "carspace", "carredraw") else None
            if booking and not offered:   # not offered: its Needs-you item stays open, its page saying why (UI-01)
                from . import notifications as notes
                item = notes.open_item(db, f"post-failed:{booking['id']}")
                if item:
                    notes.note(db, item["id"], " ".join(notes.plain(text.rsplit("\n\n", 1)[-1]).split()))
            return text, buttons + [[HOME]]
        if command in ("rpok", "rpno"):   # a Retry Reel of unknown outcome, answered once (review F1)
            from .posting_view import choice_words
            from .publication_lock import exclusive
            ref, _, number = args.strip().partition(":")   # rpok:<key>:<retry n>: the retry it answers (R2-2)
            run_id = db.resolve_run(ref)
            n = int(number) if number.isdigit() else None
            posted = command == "rpok"
            with exclusive(db.db_path, run_id) as free:   # held for the answer: no retry starts or ends meanwhile
                answerable = db.retry_unanswered(run_id, lock_free=free)   # its upload lock held: under way (R2-4)
                already = db.answer_retry(run_id, n, posted) if answerable else None
            if not answerable:
                text, buttons = posting_episode(db, run_id)
                said = choice_words(db, run_id, db.not_posted_choice(run_id))
                return f"Nothing was changed. {html.escape(said)}\n\n{text}", buttons + [[HOME]]
            text, buttons = posting_episode(db, run_id)
            if already == db.RETRY_SUPERSEDED:   # an older retry's answer: the current retry's own, on this screen
                from .posting_view import PLATFORM_WORDS, not_posted_buttons
                claim = db.retry_claim(run_id) or {}
                where = " and ".join(PLATFORM_WORDS.get(p, p) for p in claim.get("platforms") or []) or "the platforms"
                which = (f"that answer was for retry {n}, which is already settled" if n
                         else "that button does not say which retry it answers")
                return (f"Nothing was changed: {which}. Retry "
                        f"{claim.get('n')}'s outcome is not known: check {html.escape(where)}, then answer It posted "
                        f"or It didn't post below for retry {claim.get('n')}.\n\n{text}",
                        [not_posted_buttons(db, run_id)] + buttons + [[HOME]])
            if already:
                return (f"Nothing was changed. {html.escape(choice_words(db, run_id, already))}\n\n{text}",
                        buttons + [[HOME]])
            label = html.escape(db.run_label(run_id))
            if posted:
                return f"✅ Recorded: the retry of {label} posted.\n\n{text}", buttons + [[HOME]]
            from .posting_view import not_posted_buttons
            choices = not_posted_buttons(db, run_id)   # the choice, open again, on this screen
            names = " or ".join(c["text"] for c in choices)
            return (f"🔁 Recorded: the retry of {label} did not post. Its choice is open again: {names} below."
                    f"\n\n{text}", [choices] + buttons + [[HOME]])
        if command == "npqueue":   # after "It didn't post": Back to queue, chosen once (QF-166 ruling)
            run_id = db.resolve_run(args.strip())
            already = db.choose_not_posted(run_id, db.CHOICE_REQUEUED)
            text, buttons = posting_episode(db, run_id)
            if already:
                from .posting_view import choice_words
                said = choice_words(db, run_id, already)
                return f"Nothing was changed. {said}\n\n{text}", buttons + [[HOME]]
            from . import notifications as notes
            for key in (f"cond:notposted:{run_id}", notes.UNCONFIRMED_PREFIX + run_id,
                        notes.FAIL_PREFIX + run_id):
                notes.close_key(db, key, notes.HANDLED)
            from .fb_text_post import stays
            text_post, _ = stays(db, run_id)   # cand14 review S6: its Cancel buttons are on the episode below
            return (f"↩️ Not posted: {html.escape(db.run_label(run_id))} is closed and its topic is back in the queue."
                    + (f" {html.escape(text_post)}" if text_post else "") + f"\n\n{text}", buttons + [[HOME]])
        if command in ("shfind", "shlive", "shnot", "shundo"):
            # A Short of unknown or failed outcome (operator ruling 2026-12-19): the lookup, then your answer in
            # YouTube Studio; only "Not there, post it" sends anything, with its one-use confirmation. "It's on
            # YouTube" can be undone for notifications.UNDO_SECONDS (shundo, review round 1 M1).
            action = (run_actions or {}).get(command)
            if action is None:
                from .notifications import Outcome
                return Outcome("That button only works while the daemon is running.", done=False)
            if command == "shlive":   # the button, or a reply to the check screen with the Short's link
                ref, _, link = args.strip().partition(" ")
            else:
                ref, _, link = args.strip().partition(":")
            run_id = db.resolve_run(ref)
            if command == "shfind":
                text, buttons = action(run_id)
                return text, buttons + [[HOME]]
            if command == "shundo":
                result = action(run_id, link.strip())
                text, buttons = posting_episode(db, run_id)
                return f"{result}\n\n{text}", buttons + [[HOME]]
            if command == "shnot":
                from .posting_view import SHORT_REPOST_CONSENT
                stale = take_consent(db, SHORT_REPOST_CONSENT, run_id, link, lambda: _short_repost_binding(db, run_id))
                if stale:
                    text, buttons = posting_episode(db, run_id)
                    return (f"▶️ Nothing was sent. {stale} Tap 🔎 Check YouTube Short to look again.\n\n{text}",
                            buttons + [[HOME]])
                result = action(run_id)
            else:
                result = action(run_id, link.strip() or None)
            text, buttons = posting_episode(db, run_id)
            from .posting_view import short_undo_row
            undo = short_undo_row(db, run_id) if command == "shlive" else []
            return f"{result}\n\n{text}", undo + buttons + [[HOME]]
        if command == "ytshortask":  # Post Short now publishes at once: it asks first (QF-159)
            from .posting_view import confirm_short
            text, buttons = confirm_short(db, db.resolve_run(args.strip()))
            return text, buttons + [[HOME]]
        if command == "newversionask":  # a blocked booking's new version replaces it: it asks first (QF-110)
            from .posting_view import confirm_new_version
            text, buttons = confirm_new_version(db, db.resolve_run(args.strip()))
            return text, buttons + [[HOME]]
        if command == "cancelask":  # cancelling a Reel takes its carousel with it: it asks first
            from .posting_view import confirm_cancel
            try:
                text, buttons = confirm_cancel(db, int(args.strip()))
            except ValueError:
                return "That booking id is not valid.", [[HOME]]
            return text, buttons + [[HOME]]
        if command == "postsdo":  # typed /posts now|move|cancel|retry N, N the episode's number on Posting
            from .posting_view import episode_by_number
            verb, _, number = args.strip().partition(" ")
            run_id = episode_by_number(db, number)
            if not run_id:
                text, buttons = posting_panel(db)
                return f"🗓 There is no episode {html.escape(number or '?')} on Posting.\n\n" + text, buttons + [[HOME]]
            posts = [p for p in db.list_scheduled_posts(("pending", "waiting", "failed", "unknown", "posting"),
                                                        run_id=run_id) if p["kind"] != "story"]   # past ones: no retry
            reel = next((p for p in posts if p["kind"] == "reel" and p["status"] == "pending"), None)
            if verb == "now":
                return handle("postnowask", db.run_key(run_id))
            held = next((p for p in db.list_scheduled_posts(("blocked",), run_id=run_id) if p["kind"] == "reel"), None)
            if verb == "move" and (reel or held):   # of a held one it says why not, and what can be done
                return handle("v2.time", f"b{(reel or held)['id']}")
            if verb == "cancel" and reel:
                return handle("cancelask", str(reel["id"]))
            if verb == "retry":
                failed_reel = next((p for p in posts if p["kind"] == "reel" and p["status"] in ("failed", "unknown")), None)
                if failed_reel:
                    return handle("retryreel", db.run_key(run_id))
                # A failed or unknown booking first; one being posted only when nothing else is (RETRY_BUSY then).
                other = next((p for p in posts if p["kind"] != "reel" and p["status"] in ("failed", "unknown")), None)\
                    or next((p for p in posts if p["kind"] != "reel" and p["status"] == "posting"), None)
                if other:
                    return handle("retrypost", str(other["id"]))
            text, buttons = posting_episode(db, run_id)
            return f"🗓 Nothing to {html.escape(verb)} for episode {html.escape(number)} now.\n\n" + text, buttons + [[HOME]]
        if command == "cpost":  # one episode's posts
            text, buttons = posting_episode(db, db.resolve_run(args.strip()))
            return text, buttons + [[HOME]]
        if command in ("cancelpost", "movepost", "retrypost"):
            action = (run_actions or {}).get(command)
            if action is None:
                return "Booking changes work while the bot or daemon is running."
            ref, _, revision = args.strip().partition(":")
            try:
                post_id = int(ref)
            except ValueError:
                return "That booking id is not valid."
            run_of = next((p["run_id"] for p in db.list_scheduled_posts(
                ("pending", "waiting", "published", "failed", "unknown", "cancelled", "expired", "blocked", "posting"))
                if p["id"] == post_id), None)
            if command == "movepost" and any(p["id"] == post_id for p in db.list_scheduled_posts(("pending",))):
                return handle("v2.time", f"b{post_id}")   # an older page's Next free slot: the page that has it now
            try:
                if command == "movepost":
                    # QF-197: only from the time its button showed; an older button without it moves nothing
                    result = (action(post_id, revision=revision) if revision else
                              "⏭ That button is from an older screen; nothing was moved.")
                else:
                    result = action(post_id)
            except ValueError as exc:   # the action's own words, never "not valid" for a valid id (N2)
                result = "⚠️ " + html.escape(str(exc))
            text, buttons = posting_episode(db, run_of) if run_of else posting_panel(db)  # back to where it was
            if command == "movepost" and not revision and any(
                    b.get("callback_data", "").startswith("movepost:") for row in buttons for b in row):
                result += " Use ⏭ Book again below."
            return f"{result}\n\n{text}", buttons + [[HOME]]
        if command == "produce":
            if produce_batch is None:
                return "Batch production works while the bot is running."
            try:
                n = int(args.strip() or "1")
            except ValueError:
                n = None
            if n is None or not 1 <= n <= 14:   # 0, negative or past 14 starts nothing (it became one, or 14: QF-174)
                return ("⚠️ /produce takes a number of episodes from 1 to 14, for example <code>/produce 3</code>: that "
                        "many queued topics back to back, each to review. Nothing was started.")
            try:
                current = next_topic(db, assets_dir)
            except Exception:
                current = None
            with start_lock:   # never a batch's first episode on top of a Render that is starting (QF-173 F4)
                if busy_topic():
                    q_text, q_buttons = render_queue_text_and_buttons()
                    return f"⚠️ {already_making()}\n\n{q_text}", q_buttons
                record = mark_run_starting(db, current["id"]) if current else None
                try:
                    res = produce_batch(n)
                except BaseException:
                    if record:
                        end_run_starting(db, record=record)
                    raise
                # A refusal (a run or batch in progress) leaves the batch as it was: the panel shows the one running
                started = getattr(res, "done", "already" not in res.lower())
                if record and not started:
                    end_run_starting(db, record=record)
            q_text, q_buttons = render_queue_text_and_buttons(starting=current["id"] if started and current else None)
            return f"{res}\n\n{q_text}", q_buttons                       # the Queue panel, now showing the batch
        if command in ("pubok", "pubno", "resend", "simpub", "rerender", "promote", "postnow", "retryreel", "fbcaptions",
                       "fbcover", "ytshort", "rebook", "ytthumb", "newversion"):
            action = (run_actions or {}).get(command)
            if action is None:   # not done: an item offering it stays open (UI-01a)
                from .notifications import Outcome
                return Outcome("That button only works while the daemon is running.", done=False)
            ref, _, token = args.partition(":") if command in ("promote", "postnow", "ytshort") else (args, "", "")
            run_id = db.resolve_run(ref)
            if command == "rerender" and db.not_posted_choice(run_id) in db.CHOICE_HOLDS:
                from .notifications import Outcome   # QF-166 ruling: its own choice, never a paid re-production
                return Outcome("Not re-rendered: this run did not post and waits for your choice, Retry Reel or Back "
                               "to queue (Posting shows both).", done=False)
            if command == "ytshort" and not token:   # an older card's bare button, or typed: it asks (QF-159)
                return handle("ytshortask", ref)
            if command == "ytshort":
                # QF-159: only with the Post Short now confirmation of this run as it is now, used once, in time
                stale = take_consent(db, SHORT_CONSENT, run_id, token, lambda: _short_binding(db, run_id))
                if stale:
                    text, buttons = posting_episode(db, run_id)
                    from .posting_view import short_refusal
                    offered = any(b.get("callback_data", "").startswith("ytshortask:") for row in buttons for b in row)
                    now_why = short_refusal(db, run_id)   # the question would refuse: say why, not "tap" (N3)
                    return (f"▶️ Short not posted. {stale}"
                            + (f" {html.escape(now_why)}" if now_why else
                               " Tap ▶️ Post Short now below to confirm it as it is now." if offered else "")
                            + f"\n\n{text}", buttons + [[HOME]])
            if command in ("promote", "postnow"):
                # Post for real and Post now (of a run booked or not) publish: only with the confirmation issued for
                # this run as it is now, used once, within five minutes (TG G1 review; QF-163: a booked run's Post
                # now carried none, so a replayed tap posted)
                stale = consume_promotion_consent(db, run_id, token)
                if stale:
                    run = db.get_run(run_id) or {}
                    if run.get("status") == "scheduled":   # Post now of its booking, asked again as it is now
                        return (f"⚡ Not posted. {stale} Open it again to confirm it as it is now.",
                                [[{"text": "⚡ Instantly", "callback_data": f"postnowask:{db.run_key(run_id)}"}],
                                 [HOME]])
                    again = _postable(run, db)   # offered again only where it can post
                    return (f"🚀 Not posted. {stale}" + (" Open Post for real again to confirm it as it is now."
                                                        if again else ""),
                            ([[{"text": "🚀 Post for real?", "callback_data": f"postreal:{db.run_key(run_id)}"}]]
                             if again else []) + [[HOME]])
            result = action(run_id)
            blocked = command in ("postnow", "retryreel", "rebook") and any(
                p["kind"] == "reel" for p in db.list_scheduled_posts(("blocked",), run_id=run_id))
            if (command in EPISODE_ANSWERS or blocked) and isinstance(result, str):
                # The result on the episode's own card, redrawn (operator, 2026-10-27: the answer came as a separate
                # message with only Dashboard, under a card still saying "Facebook cover: not set"; rc84 item 4: Post
                # now, Post for real and Make a new version too)
                return on_episode(db, run_id, result)
            return result
        if command == "proposals":
            return handle("cprop", args)
        if command in ("propose", "cpropose"):
            started = running_job(db, "topic-research")
            if started:  # a second tap must not look like a failure, nor start a duplicate (and its cost)
                return (f"🔬 <b>Research is already running</b> (started {started}).\n\nIts result opens here "
                        "when it finishes, usually within a few minutes.",
                        [[{"text": "🧰 Jobs", "callback_data": "jobs:"}], [{"text": "← Topic ideas", "callback_data": "cideas:"}], [HOME]])
            if not propose_topics:
                return "Topic proposals need the bot or daemon running with a script engine configured."
            # The research job now owns the panel ("⏳ Researching topic ideas", then its result): None tells
            # the bot not to draw over it with an empty "Done".
            return propose_topics() or None
        if command == "tadd":
            from . import topic_proposer
            topic_id = topic_proposer.add(db, args)
            return (f"➕ Added <code>{html.escape(topic_id)}</code>. {JOINS}", _added_buttons(topic_id))
        if command == "tskip":
            from . import topic_proposer
            topic_proposer.skip(db, args)
            return f"✖ Skipped {html.escape(args)}."
        if command == "upd":
            if apply_updates is None:
                from .notifications import Outcome
                return Outcome("Updates can only be applied while the daemon is running.", done=False)
            return apply_updates()
        if command in ("imgok", "imgcancel"):
            # Both end on the topic's image menu (where the review was opened), not on a dead card.
            ref, _, digest = args.rpartition("@") if "@" in args else (args, "", "")
            if not ref:
                return "This review is obsolete. Open its photo set again (<code>/photos N review</code>) before approving.", [[HOME]]
            t_dir = _resolve_topic_dir(ref, assets_dir, db=db)
            back = [[{"text": "← Topic pictures", "callback_data": f"imagehelp:{topic_ref(t_dir.name)}"}], [HOME]]
            t_name = set_title(t_dir)
            if command == "imgcancel":
                state = "approved" if load_credits(t_dir).get("reviewed") else "not approved"
                return f"🖼 Photo set review closed for <b>{html.escape(t_name)}</b>; the set stays {state}.", back
            from .telegram_images import review_digest
            if not digest:
                return "This review is obsolete. Open its photo set again (<code>/photos N review</code>) before approving.", back
            if digest != review_digest(t_dir):
                return "Images changed since this review. Open its photo set again (<code>/photos N review</code>); nothing was approved.", back
            if load_credits(t_dir).get("reviewed"):
                return f"ℹ️ The photo set of <b>{html.escape(t_name)}</b> was already approved.", back
            try:   # the sheet's digest is compared again under the pool lock (TG-G3 review R2)
                return "✅ " + html.escape(approve_set(t_dir, MIN_SCENE_IMAGES, digest)), back
            except StalePhotoSelection:
                return ("Images changed since this review. Open its photo set again (<code>/photos N review</code>); "
                        "nothing was approved."), back
            except PoolBusy:   # its way back stays (TG-G3 review R7)
                from .credits import POOL_BUSY_APPROVE
                return html.escape(POOL_BUSY_APPROVE), back
        if command == "status":
            return status_text(db, next_run(), voice_quota())
        if command == "next":
            t = next_topic(db, assets_dir)
            serial = {x["id"]: i for i, x in enumerate(db.list_all_topics(), 1)}.get(t["id"], 1)
            return (f"🎯 <b>Next topic:</b> {serial}. {html.escape(t['title'])}",
                    [[{"text": "📋 Queue", "callback_data": "qrefresh:"}], [HOME]])
        if command == "pause":
            db.set_setting(PAUSED_KEY, "true")
            return "⏸ Scheduled runs and posts paused. Send /resume to re-enable."
        if command == "deploy":
            return request_deploy(db), [[HOME]]
        if command == "resume":
            db.set_setting(PAUSED_KEY, "false")
            return f"▶️ Scheduled runs and posts resumed. Next: {html.escape(next_run() or 'not scheduled')}"
        if command in ("filmlist", "filmfind", "filmuse", "filmreal", "filmdrop", "filmundo"):
            # Archive film (src/archive_film.py): found where its licence is stated, used only once approved
            from . import archive_film
            from .telegram_bot import safe_html_truncate
            from .telegram_images import topic_for
            ref, *numbers = args.split() or [""]   # rc86 A9: no topic named is an unknown topic, not a bad unpack
            if command == "filmundo":
                topic = undo_topic(ref)
                receipt = archive_film.decision_receipt(assets_dir, topic["id"], numbers[0] if numbers else "")
                token = numbers[0] if numbers else ""
                key = f"film:{topic['id']}:{token}"
                with kept_guard:
                    waiting = key in kept_now
                if waiting or (receipt and receipt.get("target") and producing(topic["id"])):
                    # Taking back a Use while a video of the topic is made: kept, and run when the run ends.
                    name = f"#{topic['serial']} · {html.escape(topic['title'])}"
                    kept = waiting or archive_film.request_undo(assets_dir, topic["id"], token)
                    reply = (keep_undo(key, topic, film_undo_use(topic, token), name,
                                       archive_film.undo_deadline(token, True),
                                       lambda: archive_film.settle_kept_undo(assets_dir, topic["id"], token))
                             if kept else "This decision can no longer be undone.")
                    sheet = {"text": "🎞 Archive film", "callback_data": f"filmlist:{topic_ref(topic['id'])}"}
                    return html.escape(reply) + f"\n<b>{name}</b>", [[sheet], [HOME]]
            else:
                topic = topic_for(db, ref)
            key = topic_ref(topic["id"])
            ask = None
            note = ""
            if command == "filmfind":
                from .topic_store import read_queries
                specs = read_queries(config.TOPICS_DIR / "image_queries.json")   # with this host's own (QF-111)
                spec = specs.get(topic["id"]) or {"queries": [topic["title"]], "keywords": [topic["title"]]}
                found = archive_film.find(topic, spec, assets_dir)
                ask = found["ask"]
                note = (f"🔎 Found {len(found['saved'])} new film(s) with an open licence." if found["saved"]
                        else "🔎 No new openly licensed film was found for this topic.") + "\n\n"
            elif command == "filmundo":   # a dropped film back on the sheet (its Undo, on any reopened sheet)
                done, said = archive_film.undo_decision(assets_dir, topic["id"], numbers[0] if numbers else "")
                note = (f"↩️ Back on the sheet: {safe_html_truncate(html.escape(said), 85)}" if done
                        else html.escape(said)) + "\n\n"
            elif command in ("filmuse", "filmreal", "filmdrop"):
                by = next((x[3:] for x in numbers if x.startswith("by:")), "")
                numbers = [x for x in numbers if not x.startswith("by:")]
                pairs = zip(numbers[::2], numbers[1::2], strict=False)
                picked = [(int(n), tag) for n, tag in pairs if re.fullmatch("[0-9]{1,6}", n)]
                done = archive_film.decide(assets_dir, topic["id"], picked if len(picked) * 2 == len(numbers) else [],
                                           "real" if command == "filmreal" else command == "filmuse", by)
                if done is None:
                    note = "Choose again from the current film sheet.\n\n"
                elif done:
                    titles = safe_html_truncate(", ".join(map(html.escape, done)), 85)
                    note = ("✅ In use as real film: " if command == "filmreal" else
                            "✅ In use: " if command == "filmuse" else "🗑 Dropped: ") + titles + "\n\n"
                else:
                    note = "No film by those numbers.\n\n"
            page = int(numbers[0]) if command == "filmlist" and numbers and re.fullmatch("[0-9]{1,6}", numbers[0]) else 0
            with archive_film.review(assets_dir, topic, ask, key, bool(send_photo), page) as (body, choices, still, cache_key):
                text = note + body
                buttons = [*choices, [{"text": "🔎 Find film", "callback_data": f"filmfind:{key}"}], [HOME]]
                if still and send_photo:
                    # Telegram's caption limit, on displayed text (safe_html_truncate counts it so: QF-216 review N2)
                    if send_photo(still, safe_html_truncate(text, 1024), buttons, cache_key=cache_key):
                        return ""
                return text, buttons
        if command == "footundo":   # the Undo on an uploaded clip's receipt (src/footage.py save_upload)
            from . import footage
            ref, _, token = args.strip().partition("@")
            topic = undo_topic(ref)
            folder = Path(assets_dir) / topic["id"] / "footage"
            name = f"#{topic['serial']} · {html.escape(topic['title'])}"
            key = f"clip:{topic['id']}:{token}"
            with kept_guard:
                waiting = key in kept_now
            if waiting or producing(topic["id"]):   # a run may be reading the clip: kept, and run when it ends
                from .archive_film import undo_deadline
                reply = (keep_undo(key, topic, lambda: footage.undo_upload(folder, token), name,
                                   undo_deadline(token, True), lambda: footage.settle_kept_undo(folder, token))
                         if waiting or footage.request_undo(folder, token) else "This Undo is no longer available.")
            else:
                reply = footage.undo_upload(folder, token)
            return (f"🎞 {html.escape(reply)}\n<b>{name}</b>",
                    [[{"text": "🎞 Footage", "callback_data": "cfootage:"}], [HOME]])
        if command == "footage":
            # Footage is supplied as a file the operator holds the rights to (send the video with the
            # caption "/footage <topic>"). Links are not downloaded: a downloaded clip carries no licence
            # evidence, and downloading from YouTube conflicts with its Terms of Service.
            # A ready-to-copy caption for the next topic (the copy button needs a concrete command). It names the
            # topic by its ID, never its list number: a saved caption sent after the list was renumbered wrote another
            # topic's clip (TG-G3 review). A number typed from the current list still works.
            try:
                nxt = next_topic(db, assets_dir)
            except Exception:
                nxt = None
            example, named = (nxt["id"], f" (here: {html.escape(nxt['title'])})") if nxt else ("topic_id", "")
            # The whole caption, rights included: the short form saved a clip the release gate then held
            # (review, 2026-10-25). The copy button fills it in, ready for the URLs.
            form = f"/footage {example} | source: URL | licence: CC BY 4.0 | licence_url: URL | author: Name"
            page = ("🎞 <b>Footage</b>\nA licensed clip for a topic, used where it shows the place itself.\n\n"
                    f"Send the video file to this chat (up to 20 MB) with this caption, the topic first{named}:\n"
                    f"<code>{html.escape(form)}</code>\n\n"
                    "Add <code>| shows: real</code> when it films the real thing; without it the clip is shown "
                    "with the word RECONSTRUCTION.\n\n"
                    "<i>Without its source, licence, licence URL and author it is not used. Links "
                    "aren't downloaded: their rights can't be verified, and YouTube's terms prohibit downloading.</i>")
            if args.strip():   # a caption typed without its video: it stays in the chat, to be copied (rc92)
                from .notifications import Outcome
                page = Outcome("⚠️ <b>No video came with that, so nothing was saved.</b>\n\n" + page, done=False)
            return (page,
                    [[{"text": "📎 Copy the caption", "copy_text": {"text": form}}], [HOME]])
        if command == "queue":
            ref = args.strip().lower()
            q_text, q_buttons = render_queue_text_and_buttons(show_all=(ref in ("all", "full")))
            if send_message:
                send_message(q_text, q_buttons)
                return ""
            return q_text
        if command == "requeue":
            ref = args.strip()
            if not ref or ref.lower() in ("list", "all", "ls"):
                q_text, _ = render_queue_text_and_buttons(show_all=True)
                return q_text
            topics = db.list_all_topics()
            # a button's compact token (TG-G4 integration N1) names its topic, even one whose ID is a number
            match = numbered_topic(topics, ref)[1] if ref.startswith(("~", "t:")) else None
            if not match and ref.isdigit():
                idx = int(ref) - 1
                if 0 <= idx < len(topics):
                    match = topics[idx]
            if not match:
                for t in topics:
                    if t["id"] == ref or t["id"].lower() == ref.lower():
                        match = t
                        break
                    if ref.isdigit() and t["id"].split("_")[0] == f"{int(ref):02d}":
                        match = t
                        break
                    if t["id"].split("_", 1)[-1] == ref:
                        match = t
                        break
            if not match:
                return f"⚠️ Topic '{html.escape(ref)}' not found in database. Send /queue for list."
            if not db.requeue_topic(match["id"], stale=match["id"] in stale_topics(db)):
                unanswered = db.unanswered_upload(match["id"])
                if unanswered and db.not_posted_choice(unanswered) in db.CHOICE_HOLDS:   # QF-166 ruling
                    # worded from the choice's state, naming only the buttons on this screen (review F1)
                    from .posting_view import choice_words, not_posted_buttons
                    choices = not_posted_buttons(db, unanswered)
                    verbs = {c["callback_data"].partition(":")[0] for c in choices}
                    label = html.escape(db.run_label(unanswered))
                    if "npqueueask" in verbs:
                        said = (f"{label} did not post and waits for your choice. Back to queue closes it and "
                                "requeues the topic" + ("; Retry Reel re-sends the video you approved."
                                                        if "retryreelask" in verbs else "."))
                    else:
                        said = f"{label}: {html.escape(choice_words(db, unanswered, db.not_posted_choice(unanswered)))}"
                    details = [{"text": "📚 Details", "callback_data": f"chist:{db.run_key(unanswered)}"}]
                    return f"🔄 Not back in the queue yet: {said}", [choices or details, [HOME]]
                if unanswered and (db.get_run(unanswered) or {}).get("status") == "publishing":
                    return (f"🔄 Not back in the queue: {html.escape(db.run_label(unanswered))} is being uploaded "
                            "now.", [[HOME]])
                if unanswered:   # QF-187: the question that settles it, never a second post of the topic
                    from .notifications import upload_question
                    return (f"🔄 Not back in the queue: {html.escape(db.run_label(unanswered))} may already be live "
                            "(its upload's outcome is unknown). Check Facebook and Instagram, then answer; if it did "
                            "not post, you then choose Retry Reel or Back to queue.",
                            [upload_question(db.run_key(unanswered)), [HOME]])
                return "This item cannot be requeued from its current state.", [[HOME]]
            waits = intake_note(db, match["id"], assets_dir)
            return (f"🔄 Topic <b>{html.escape(match['title'])}</b> (<code>{html.escape(match['id'])}</code>) restored"
                    + (f".\n{waits}" if waits else " to the queue."))
        if command == "alerts":
            limit = 10
            if args.strip().isdigit():
                limit = min(50, max(1, int(args.strip())))
            alerts = db.list_recent_alerts(limit=limit)
            if not alerts:
                return "🔔 No alerts recorded in the database yet."
            lines = [f"🔔 <b>Alerts</b> · last {len(alerts)}", ""]
            # The same alert sent again (a review reminder each hour) is one entry with its count and latest time
            # (review, 2026-10-25: 9 of the last 10 were the same reminders).
            grouped: List[Dict[str, Any]] = []
            for a in alerts:
                # Alerts are stored as the HTML that was sent: shown here as plain text (they were escaped a
                # second time, so their tags appeared on screen).
                plain = html.unescape(re.sub(r"<[^>]+>", "", a.get("text", ""))).strip()
                first, _, rest = plain.partition("\n")
                if re.sub(r"[^A-Za-z]", "", first).isupper():  # older alerts were headed in capitals
                    first = re.sub(r"^(\W*)(\w)", lambda m: m[1] + m[2].upper(), first.lower())  # "❌ Production failed"
                same = next((g for g in grouped if g["first"] == first and g["rest"] == rest), None)
                if same:
                    same["count"] += 1
                    continue
                grouped.append({"first": first, "rest": rest, "count": 1, "alert": a})
            for g in grouped:
                a = g["alert"]
                ts = show_time(a.get("created_at"), "%d %b %H:%M %Z") if a.get("created_at") else ""   # zone: L-e
                note = " · removed from chat" if a.get("purged") else ""
                times = f" · {g['count']} times" if g["count"] > 1 else ""
                # Each its own look (operator, 2026-10-25: the whole line was bold): what happened in plain words
                # with the run's title in bold, and when it was sent, in italics, under it.
                said = html.escape(clip_words(g["first"], 240))
                said = re.sub(r"(&quot;.+?&quot;)", r"<b>\1</b>", said, count=1)
                gap = "" if len(lines) <= 2 else "\n"          # a blank line between alerts, none under the title
                lines.append(f"{gap}• {said}\n   <i>{'last ' if times else ''}sent {ts}{times}{note}</i>")
                body = re.sub(r"\n{2,}", "\n", g["rest"]).strip()
                if body:
                    lines.append(f"<blockquote expandable>{html.escape(clip_words(body, 600))}</blockquote>")
            return "\n".join(lines), [[HOME]]
        if command == "add":
            title, _, source_url = args.strip().partition("|")
            title, source_url = title.strip(), source_url.strip()
            if not title:
                return ("➕ <b>Add a topic</b>\n\nSend /add followed by the title, for example "
                        "<code>/add The Lost Labyrinth of Hawara</code>, or with the page it comes from: "
                        "<code>/add Title | https://source-page</code>\n\n"
                        "<i>Its facts are researched and checked before it can be made.</i>",
                        [[{"text": "💡 Topic ideas", "callback_data": "cideas:"}], [HOME]])
            try:
                topic_id, u_tag, decomp = _add_topic_to_bank(db, title, source_url=source_url)
            except ValueError as e:
                return f"⚠️ {html.escape(str(e))}.\nTopic was not added."
            arch_lines = [f"  • <b>{arch_name.capitalize()}:</b> {html.escape(arch_q)}" for arch_name, arch_q in decomp.get("archetypes", {}).items()]
            arch_summary = "\n" + "\n".join(arch_lines) if arch_lines else ""
            return (f"➕ Added <b>{html.escape(title)}</b> (<code>{html.escape(topic_id)}</code>). {JOINS}{u_tag}\n"
                    + _added_topic_notes(db, topic_id) +
                    f"🎬 <b>Documentary Shot Archetypes:</b>{arch_summary}\n\n"
                    f"Open <code>/photos {html.escape(topic_id)}</code> to upload or review photos.",
                    _added_buttons(topic_id))
        if command in ("discover", "discoverpanel"):
            from .unesco import UNESCOEngine
            from . import topic_proposer
            engine = UNESCOEngine()
            bank = topic_proposer._bank()
            existing_titles = [t["title"] for t in bank.get("topics", [])]
            skipped = json.loads(db.get_setting("unesco_skipped", "[]"))
            existing_titles += [s.site for key, s in engine.load_sites().items() if str(key) in skipped]

            theme = None
            offset = 0
            if command == "discoverpanel":
                parts = args.split(":", 1)
                theme = parts[0].strip() or None
                if len(parts) > 1 and parts[1].strip().isdigit():
                    offset = int(parts[1].strip())
            else:
                parts = args.strip().split()
                if parts:
                    if not parts[0].isdigit():
                        theme = parts[0]
                        if len(parts) > 1 and parts[1].isdigit():
                            offset = int(parts[1])
                    else:
                        offset = int(parts[0])

            # One marvel per page, like Waiting ideas: its full text wraps in the message, and the buttons stay
            # short (three per page cut both the descriptions and the "Add <name>" buttons off).
            back = [[{"text": "← Topic ideas", "callback_data": "cideas:"}], [HOME]]
            matches = engine.discover_engineering_wonders(limit=10_000, offset=0, sub_theme=theme, exclude_titles=existing_titles)
            if not matches:
                return (f"🏛️ No unqueued UNESCO engineering marvels found for '{html.escape(theme or 'all')}'. "
                        "Every matching site has been added or skipped."), back
            index = min(offset, len(matches) - 1)
            w = matches[index]
            about = (w.get("short_description") or "").strip()
            if len(about) > 900:
                about = about[:900].rsplit(" ", 1)[0] + "…"
            text = (f"🏛️ <b>UNESCO marvel {index + 1} of {len(matches)}</b>" + (f" · {html.escape(theme)}" if theme else "")
                    + f"\n\n<b>{html.escape(w['title'])}</b> · {html.escape(w['country'].replace(',', ', '))}\n\n{collapsible(about)}")
            place = f"{w['id_number']}:{theme or ''}:{index}"
            buttons = [[{"text": "➕ Add", "callback_data": f"uadd:{place}"}, {"text": "✖ Skip", "callback_data": f"uskip:{place}"}]]
            buttons += [[{**b, "callback_data": f"cdisc:{theme or ''}:{b['callback_data'].rpartition(':')[2]}"} for b in row]
                        for row in pager("cdisc:", index, len(matches))]
            # A switch between themes (the button always opened "subterranean", with no way to another: 2026-10-25)
            from .unesco import THEME_KEYWORDS
            themes = [("", "All")] + [(k, k.replace("_", " ").capitalize()) for k in THEME_KEYWORDS]
            row = [{"text": ("✓ " if (theme or "") == k else "") + name, "callback_data": f"cdisc:{k}:0"} for k, name in themes]
            buttons += [row[i:i + 3] for i in range(0, len(row), 3)]
            return text, buttons + back

        if command == "uadd":
            ref, _, place = args.strip().partition(":")  # place: "<theme>:<index>" when added from the panel
            if not ref.isdigit():
                return "Usage: uadd:&lt;unesco_id&gt;"
            from .unesco import UNESCOEngine
            engine = UNESCOEngine()
            sites = engine.load_sites()
            site = sites.get(int(ref))
            if not site:
                return f"⚠️ UNESCO site #{html.escape(ref)} not found in database."
            try:
                topic_id, u_tag, decomp = _add_topic_to_bank(db, site.site, u_site=site)
            except ValueError as e:
                err_str = str(e)
                if "Duplicate detected" in err_str:
                    return f"ℹ️ <b>{html.escape(site.site)}</b> is already queued in the topic bank."
                return f"⚠️ {html.escape(err_str)}"
            added = (f"➕ Added UNESCO Marvel <b>{html.escape(site.site)}</b> (<code>{html.escape(topic_id)}</code>). {JOINS}{u_tag}\n\n"
                     f"Open <code>/photos {html.escape(topic_id)}</code> to fetch, upload or review photos.")
            if place:  # from the panel: the next marvel moves into this place
                text, buttons = handle("discoverpanel", place)
                return added.split("\n\n")[0] + "\n\n" + text, buttons
            return added
        if command == "uskip":
            with db._conn() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT value FROM settings WHERE key='unesco_skipped'").fetchone()
                skipped = set(json.loads(row[0]) if row else [])
                site_id, _, page = args.strip().partition(":")
                skipped.add(site_id)
                conn.execute("INSERT OR REPLACE INTO settings (key,value,updated_at) VALUES ('unesco_skipped',?,?)", (json.dumps(sorted(skipped)), datetime.now(timezone.utc).isoformat()))
            if page:  # from the panel: show the same page again, without the skipped site
                return handle("discoverpanel", page)
            return f"Skipped UNESCO site #{html.escape(site_id)}."
        if command == "ask":
            from .probe import probe_system
            return probe_system(args.strip(), db=db, assets_dir=assets_dir)

        if command == "issue":
            raw_input = args.strip()
            if not raw_input:
                return ("🛠️ <b>Report a problem</b>\n\n"
                        "✍️ <b>Describe it now</b> in your next message (within 10 minutes), or send a screenshot with "
                        "the description as its caption. Name the run (its number on the card) if it's about one.\n\n"
                        "Example: <code>/issue run 12 the map label covers the pin</code>\n\n"
                        "<i>Your reports are listed in /improve.</i>")
            evidence_path = None
            critique = raw_input
            if "--evidence" in raw_input:
                crit_part, _, ev_part = raw_input.partition("--evidence")
                critique, evidence_path = crit_part.strip(), ev_part.strip()
            from .probe import resolve_run
            subject = critique.partition("\n\n[Replied card]:")[0]
            named = re.search(r"\brun[ _#]?(\d+)\b|\b(run_\w+)", subject, re.IGNORECASE)
            run = resolve_run(db, subject) if named else None
            run_id = run["run_id"] if run else None
            from . import config as _config
            _config.ISSUES_DIR.mkdir(parents=True, exist_ok=True)
            stamp = "iss_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            # The database row reserves the ID (its primary key, safe across processes): a report in the same second
            # takes the next suffix, and an ID whose report file already exists (a reset database) is never reused,
            # so each report keeps its own row and its own file (QF-176).
            for n in range(1, 1000):
                issue_id = stamp if n == 1 else f"{stamp}_{n}"
                if (_config.ISSUES_DIR / f"{issue_id}.md").exists():
                    continue
                try:
                    db.record_issue(issue_id, critique, run_id=run_id, evidence_path=evidence_path)
                    break
                except sqlite3.IntegrityError:
                    continue
            else:
                from .operator_jobs import Refusal   # shown as it is (fix round 1, A9)
                raise Refusal("Could not give the report an issue number; send it again.")
            from . import improve
            klass = improve.triage_issue(db, issue_id, critique, run_id)
            with open(_config.ISSUES_DIR / f"{issue_id}.md", "x", encoding="utf-8", newline="\n") as report_file:
                report_file.write(
                    f"# {issue_id}\n\n- Created: {datetime.now(timezone.utc).isoformat()}\n- Run: {run_id or 'not named'}\n"
                    f"- Class: {klass}\n- Evidence: {evidence_path or 'none'}\n- Status: open\n\n## Report\n{critique}\n")
            recurring = next((r for r in improve.recurring(db, min_count=1) if r["klass"] == klass), None)
            similar = recurring["count"] - 1 if recurring else 0
            area = klass.partition(".")[2] or "other"
            said = subject.strip()
            said = said if len(said) <= 80 else said[:80].rsplit(" ", 1)[0] + "…"
            return (f"✅ <b>Report saved</b> as <code>{html.escape(issue_id)}</code>: “{html.escape(said)}”, "
                    f"under <i>{html.escape(improve.AREA_NAMES.get(area, area))}</i>"
                    + (f" for {html.escape(db.run_label(run_id))}" if run_id else "")
                    + (" with your screenshot" if evidence_path else "") + ".\n\n"
                    + (f"{similar} similar report{'s' if similar != 1 else ''} in the last {improve.RECURRENCE_DAYS} days. " if similar else "")
                    + f"{len(db.list_open_issues())} open in total; /improve lists them.")

        if command == "improve":
            from . import improve
            text, buttons = improve.improve_text(db)
            if send_message:
                send_message(text, buttons + [[HOME]])
                return ""
            return text
        if command == "impinfo":
            from . import improve
            p = improve.get_proposal(db, args.strip())
            if not p:
                return "That proposal no longer exists."
            text, buttons = improve.card(p)
            buttons = buttons + [[{"text": "← Improvements", "callback_data": "cimprove:"}, HOME]]
            if send_message:   # in the panel it was tapped in (telegram_bot.PANEL_ACTIONS), never a message of its own
                send_message(text, buttons)
                return ""
            return text, buttons
        if command in ("impok", "impno", "imprev"):
            from . import improve
            pid = args.strip()
            fn = {"impok": improve.adopt, "impno": improve.decline, "imprev": improve.revert}[command]
            return fn(db, pid, by="telegram")
        if command == "rsn":
            from . import improve
            key, _, reason = args.partition(":")
            run_id = db.resolve_run(key)
            appr = db.get_approval(run_id) or {}
            improve.record_reason(db, run_id, reason, appr.get("decision", ""))
            # The reason chips sit on the decided review card itself: this text replaces that card, so it
            # keeps what was decided.
            decided = (f"🔄 <b>Regeneration requested.</b> In the new version, "
                       f"{improve.REGENERATE_EFFECT.get(reason, 'it is logged for improvement')}. Its review replaces this card."
                       if appr.get("decision") == "regenerate"
                       else "❌ <b>Rejected.</b> Nothing was posted." if appr.get("decision") == "rejected" else "")
            return (f"🎬 <b>{html.escape(db.run_label(run_id))}</b>\n\n" + (f"{decided}\n\n" if decided else "")
                    + f"✅ Reason: <b>{html.escape(improve.REASONS.get(reason, reason))}</b>. "
                    f"Reply to this card to add details." + (
                        " It leaves the chat once you do, or in 30 minutes; the run stays in History."
                        if appr.get("decision") == "rejected" else "") + f" [run {html.escape(key)}]")
        if command == "whytext":
            from . import improve
            key, _, text = args.partition(" ")
            run_id = db.resolve_run(key)
            prev = improve.operator_feedback(db, run_id) or {}
            improve.record_reason(db, run_id, prev.get("reason", "other"), prev.get("decision", ""), text.strip())
            # Said as it is: the new version reads these words at its script and picture steps, so only
            # the steps it has not reached yet can use them.
            return "📝 Thanks, noted" + (". Steps of the new version that haven't run yet use it."
                                         if prev.get("decision") == "regenerate" else ".")
        if command == "run":
            return trigger_run()
        if command == "runopt":
            extra, problem = render_options(db, args)
            if problem:
                return problem
            return trigger_run(extra=extra)
        return f"Unknown command /{html.escape(command)}. Send /help."
    original_handle = handle

    def reference_refusal(command, args):
        """rc86 A9: the sentence refusing `command` for the topic or photo set its first word names, or None. The bot
        asks before it starts a job for the command, so a mistyped number or a button of a set that has gone is
        answered at once: it was a "failed" job with a Try again that could not work."""
        from .telegram_commands import normalise_command
        from .telegram_images import topic_for
        command, args = normalise_command(command, args)
        ref = (args.split() or [""])[0].split("@", 1)[0]
        try:
            if command in ("fetchimages", "filmfind", "photosubject") and (ref or command == "filmfind"):
                topic_for(db, ref, check_producing=False)
            elif command == "review" and ref:
                _resolve_topic_dir(ref, assets_dir, db=db)
        except UnknownReference as refusal:
            return str(refusal)
        return None
    def guarded_handle(command, args):
        from .telegram_commands import normalise_command
        command, args = normalise_command(command, args)
        if command == "covlock" and ":" in args:
            from .publication_lock import publication_lock
            run_id = db.resolve_run(args.partition(":")[0])   # the run's own lock, whichever way the button names it
            with publication_lock(db.db_path, run_id):
                return original_handle(command, run_id + ":" + args.partition(":")[2])
        parts = args.split()
        valid_mutation_args = (command not in {"drop", "keep", "unkeep", "restore"}
                               or (len(parts) > 1 and parts[1].startswith("@")))
        if (command in {"review", "imgok", "photoundo", "phundo", "drop", "keep", "unkeep", "restore"} and parts
                and valid_mutation_args):
            args = args.strip()
            ref = parts[0].split("@",1)[0]
            directory = _resolve_topic_dir(ref, assets_dir, db=db)
            from .publication_lock import publication_lock
            with publication_lock(db.db_path, "topic-images:" + directory.name):
                with db._conn() as conn:
                    # An Undo is never refused for a run: it is kept and runs when the run ends (TG-G3 review P1)
                    if command not in {"phundo", "photoundo"} and conn.execute(
                            "SELECT 1 FROM runs WHERE topic_id=? AND status='producing'", (directory.name,)).fetchone():
                        raise ValueError("This topic is producing; images cannot be changed or approved")
                # The handler acts on the set locked here, never on a second lookup of the typed reference (TG-G4 S1-1)
                return original_handle(command, topic_ref(directory.name) + args[len(ref):])
        return original_handle(command, args)
    # UI-01g: the review panel draws the carousel preview in itself; it asks for the pages here (never a command)
    guarded_handle.resume_kept_undos = resume_kept_undos   # called once at bot start (main.py)
    guarded_handle.reference_refusal = reference_refusal
    guarded_handle.carousel_pages = lambda ref: carousel_preview_pages(db, ref, (run_actions or {}).get("carpreview"))
    return guarded_handle
