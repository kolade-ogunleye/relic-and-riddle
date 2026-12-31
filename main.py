"""
main.py
=======
CLI orchestrator and daily scheduler for the Relic & Riddle Reels pipeline.

Usage:
  python main.py run [--topic-id ID] [--auto-approve] [--dry-run]
  python main.py resume <run_id> [--auto-approve] [--dry-run]   (continue a failed run without re-paying)
  python main.py daemon [--time 09:00]
  python main.py bot                                          (Telegram commands only; no scheduled runs)
  python main.py update [--apply]                             (outdated / vulnerable packages; test-gated apply)
  python main.py policy [--telegram]                          (new Meta policy changes, sourced)
  python main.py review list
  python main.py review approve|reject|regenerate <run_id>   (while a run is waiting)
  python main.py review publish <run_id> [--dry-run]         (publish a finished, unpublished run)
  python main.py topic next | list | requeue <topic_id> | repair | propose | add <slug>
  python main.py assets list | approve <topic_id>            (review fetched scene images)
  python main.py health [--live]
  python main.py test                                        (end-to-end dry run, nothing published)
"""

import argparse
import concurrent.futures
import contextlib
import contextvars
import functools
import html
import inspect
import json
import re
import os
import shutil
import sqlite3
import subprocess
import threading
import logging
import sys
import time
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from collections.abc import Callable, Sequence
from typing import Any, ClassVar, Dict, List, Optional, Tuple

from src.config import ASSETS_DIR, CURATED_SCRIPTS_DIR, DAILY_RUN_TIME, OUTPUT_DIR, POST_SCHEDULING, TIMEZONE
from src.credits import caption_credit_line, generate_provenance_ledger, load_credits
from src.db import REVIEW_CLAIM_PREFIX, UNDONE_BY, UNDOABLE, PipelineDatabase, QueueEmpty, short_title
from src.telegram_bot import HANDED_OFF
from src.control import clip_words, is_paused, make_command_handler, making_paused, ping_healthcheck, record_run_mode
from src.control import (MANUAL_QUEUE_KEY, queue_manual_run, queue_wait_reason, startable_manual_run, queued_run_id,
                         queued_run_ids, queued_wait_text, launch_if_current, keep_first_batch)
from src.run_cost import run_context, stage_context, submit_with_context
from src import autopilot, recovery
from src import beat_images, cadence, callouts, colour_balance, config, footage, graphics, motion, notifications, post_schedule, then_now, worker_deadline
from src import photo_focus
from src.llm import claude_available as llm_available
from src.scene_planner import degraded_note, documentary_cuts, fit_findings, fit_note, fit_to_lines, plan_scenes, segment_beats
from src.topic_proposer import origin_note as topic_origin_note
from src.upscale import ensure_all, ensure_resolution
from src import own_lettering
from src.music import music_for, music_note, music_selection_rows
from src.parallax import render_scenes as render_parallax
from src.video_composer import TRANS_DUR, caption_cut_times
from src.video_qa import QualityAuditor, audit_scene_feedback, audit_scene_findings, qa_summary_html, review_render
from src.control import DIGEST_DAY, ON_DEMAND, disposition_actions, failed_heading, nothing_posted, topic_disposition
# A /produce batch's age limit, its start and its end are control's (the Queue screen reads them too: rc84 item 7)
from src.control import BATCH_MAX_HOURS as BATCH_MAX_HOURS
from src.control import UPLOAD_NAME
from src.recovery import failure_signature as failure_signature
from src.control import MAX_REGENERATIONS as MAX_REGENERATIONS   # one limit, read by the review too (rc86 A1)
from src.control import REGENERATIONS_PREFIX, new_version_short, regeneration_limit_reached, regenerations_of
from src.control import RESEARCH_WAIT, WAITED, version_wait
from src.control import BATCH_STARTED_KEY, batch_expired, batch_remaining, end_expired_batch
from src.ops import AssetLifecycleManager, PreFlightHealthChecker, setup_logging
from src.fact_sheet import FactStarvedTopicError, ResearchHeld
from src.local_time import until_words
from src.stage_timer import StageTimer
from src.improve import REASONS, SCRIPT_REASONS
from src.operator_jobs import JobCancelled, checkpoint
from src.audio_engine import BrokenTimingsHeld, NoLicensedVoice
from src import voice_licence
from src import host_state

log = logging.getLogger("pipeline")


def fact_sheet_path(topic_id: str) -> Path:
    """The topic's fact sheet as this host uses it (QF-111, fact_sheet.chosen): the shipped
    data/fact_sheets/<topic>.json or this host's own copy under data/host/, whichever is usable (the newer when both
    are). What the script is written on, stamped with and hashed."""
    from src import config as pipeline_config
    from src.fact_sheet import chosen
    return chosen(pipeline_config.DATA_DIR / "fact_sheets" / f"{topic_id}.json")

# Ends of a run that are outcomes, not failures (the run command exits 0 for these).
class PreflightRefused(SystemExit):
    """P-02: the pre-flight refused the run (its Needs-you item, keyed "preflight", already says why). A SystemExit, as
    before, for a run started from the command line; a worker writes {"status": "preflight_failed"} and exits with
    PREFLIGHT_EXIT_CODE, so the daemon never reports it a second time as a crash."""


class TopicOnHold(ValueError):
    """A named topic on an editorial hold (QF-73): the run is refused before its run row."""


class ResumeRefused(ValueError):
    """A Re-render refused before it starts (resume_run: an unknown run, a state that cannot be resumed, its topic
    made again since, its folder gone). Any other error is the started run's failure (review round 2, N4: a
    LayoutError was listed as "did not start" and said as "Re-render not started")."""


PREFLIGHT_EXIT_CODE = 3   # a worker the pre-flight refused; known by its result file, never by this code alone (S-1)


def _run_title(db, topic_id: str | None) -> str:
    """How Jobs names a run: "Render <short title>" for a named topic, else "Run"."""
    topic = db.get_topic_by_id(topic_id) if topic_id else None
    return f"Render {short_title(topic.get('title') or topic['id'])}" if topic else "Run"


def not_started(coordinator, title: str | Callable[[Any], str], reason: str) -> None:
    """A run refused before its run row was made is listed in Jobs with its reason (item (8): it left only a
    notification). `title` is a name, or a function of the database that gives it. Never fails the worker's exit:
    the database and the title are read here, inside the guard (a coordinator read at the call left the daemon no
    result: test_daemon_wiring's empty queue)."""
    try:
        from src.operator_jobs import record_not_started
        db = coordinator.db
        record_not_started(db, title(db) if callable(title) else title, reason)
    except Exception as e:  # noqa: BLE001 - its notification still says why
        log.warning("Could not list the run that did not start in Jobs: %s", e)


EDIT_WAITS_FOR_RUN = ("✏️ Not checked yet: a run is being made and is using the fact checkers, which take one call at a "
                      "time. Nothing was changed; send the edit again once that run has finished (its review stays "
                      "open).")
EDIT_OVERTAKEN = "Review changed while checking the edit. Nothing was changed; open the current review."
RUN_COMPLETED_STATUSES = ("published", "simulated", "scheduled", "rejected", "regenerate", "timeout",
                          "cancelled", "publish_unknown", "not_ready", WAITED)
DOCUMENTARY_PAUSED = ("The 16:9 documentary is paused while it is rebuilt (add \"documentary\" to VIDEO_FORMATS "
                      "to make one; see docs/documentary-rebuild.md).")
MAX_FACT_REVISIONS = 2  # rewrites of a Claude script that failed fact-checking, before failing closed


PROCESS_STARTED = time.time()   # when this process began: a worker's answer goes to the page that asked for it (rc92)
MISSED_SLOT_GRACE = timedelta(hours=3)
EXPIRY_NOTICE = "expiry_notice"   # an expired carousel's detail: "owed" from its expiry until its Info notice is "sent"
# A Reel's own carousel and TikTok cross-post (QF-152), cancelled with it when it does not post. A Facebook text post
# booked from the run's facts (QF-151) is a post of its own and stands.
REEL_FOLLOWERS = ("carousel", "tiktok")
# The reason Cancel Reel writes on its followers: unlike "cancelled by the operator" (a TikTok cancelled alone, which
# stays cancelled), a TikTok cancelled with its Reel is booked again when the run is posted again (cand14 review S1)
CANCELLED_WITH_REEL = "cancelled with its Reel"
SCHEDULED_POSTING_LOCK = "scheduled-posting"  # one post_due pass at a time across processes
PHOTO_POSTING = "posting"   # a carousel or card booking whose upload has begun (db.POSTING_BOOKING, QF-69b)
# NOT_CANCELLED_PHOTOS' {name}, the recovery notice's: control's, which the Cancel page reads too
PHOTO_UPLOAD_NAME = UPLOAD_NAME
RETRY_BUSY = "🔁 Not retried: that booking is being posted now. Posting shows what happened."
# The booking the current publish_run makes (PipelineCoordinator._publish_booking), checked under its upload lock
_POSTING_BOOKING: contextvars.ContextVar[int | None] = contextvars.ContextVar("posting_booking", default=None)
# ... and the time its slot read, which its claim asks for again: one moved meanwhile is not posted (rc93)
_POSTING_DUE: contextvars.ContextVar[str | None] = contextvars.ContextVar("posting_due", default=None)
# Scope this guard to the scheduler, including the waiting carousel. An explicit Post now,
# a rehearsal or a retry in another thread has its own authorization.
_SCHEDULED_PASS = contextvars.ContextVar("scheduled_posting_pass", default=False)


class _PausedBeforeUpload(Exception):
    """The operator paused the scheduler before the Reel could claim its slot."""


def _scheduled_claim(conn) -> bool:
    """Called under the SQLite write lock. A pause that won the race leaves the slot intact."""
    from src.control import PAUSED_KEY

    row = conn.execute("SELECT value FROM settings WHERE key=?", (PAUSED_KEY,)).fetchone()
    hold = release_hold_path()
    return not ((row and row[0] == "true") or (hold is not None and hold.exists()))


def _scheduled_reel_claim(conn) -> bool:
    if not _scheduled_claim(conn):
        raise _PausedBeforeUpload
    return True


# A YouTube Short of unknown outcome is asked again (PipelineCoordinator.recheck_shorts) every SHORT_RECHECK_MINUTES, at
# most SHORT_RECHECK_TRIES unanswered times (6 h), and never once its record is older than SHORT_RECHECK_HOURS
SHORT_RECHECK_MINUTES, SHORT_RECHECK_TRIES, SHORT_RECHECK_HOURS = 10, 36, 72
SHORT_RECHECK_PREFIX = "short-recheck:"   # setting per unknown Short row: {"tries": n}


def compute_act_chapters(acts: List[Any], words: List[Dict[str, Any]], total_dur: float) -> Tuple[List[Dict[str, Any]], str, List[float]]:
    """
    Computes exact start times and mm:ss formatted chapter marks for documentary acts.
    Returns:
      - chapters: list of dicts with act_number, title, start_sec, timestamp_str
      - formatted_text: YouTube/Facebook formatted timestamp block
      - cue_timestamps: list of act transition seconds (> 0)
    """
    chapters = []
    cue_timestamps = []
    w_idx = 0
    total_words = len(words)

    for i, act in enumerate(acts):
        act_num = getattr(act, "act_number", None) or (act.get("act_number") if isinstance(act, dict) else i + 1)
        act_title = getattr(act, "act_title", None) or (act.get("act_title") if isinstance(act, dict) else f"Act {act_num}")
        narration = getattr(act, "narration_text", None) or (act.get("narration_text") if isinstance(act, dict) else "")

        if i == 0 or not words:
            start_sec = 0.0
        else:
            tokens = [re.sub(r"[^\w]", "", w).lower() for w in narration.split()[:5] if re.sub(r"[^\w]", "", w)]
            matched_time = None
            if tokens:
                for scan_i in range(w_idx, total_words):
                    scan_word = re.sub(r"[^\w]", "", words[scan_i]["word"]).lower()
                    if scan_word == tokens[0]:
                        if len(tokens) > 1 and scan_i + 1 < total_words:
                            next_word = re.sub(r"[^\w]", "", words[scan_i + 1]["word"]).lower()
                            if next_word == tokens[1]:
                                matched_time = words[scan_i]["start"]
                                w_idx = scan_i
                                break
                        else:
                            matched_time = words[scan_i]["start"]
                            w_idx = scan_i
                            break
            if matched_time is not None:
                start_sec = matched_time
            else:
                start_sec = round(total_dur * (i / max(1, len(acts))), 2)

        minutes = int(start_sec) // 60
        seconds = int(start_sec) % 60
        ts_str = f"{minutes}:{seconds:02d}"

        chapters.append({
            "act_number": act_num,
            "title": act_title,
            "start_sec": round(start_sec, 2),
            "timestamp": ts_str,
        })
        if start_sec > 0:
            cue_timestamps.append(start_sec)

    lines = ["CHAPTERS:"]
    for ch in chapters:
        lines.append(f"{ch['timestamp']} {ch['title']}")   # doc-S1: no "Act N" label, so no act number to check
    formatted_text = "\n".join(lines)

    return chapters, formatted_text, cue_timestamps


def documentary_cover(title: str, max_line: int = 22, payload: Dict[str, Any] | None = None,
                      hero: Any = None) -> Dict[str, str]:
    """Documentary cover text: the fact-checked title over two lines split on whole words (the first line up to
    max_line characters, the rest of the title whole on the second), with an eyebrow and tagline that make no
    factual claim. QF-23: never cut; it was cut mid-word with an ellipsis at max_line characters. A title the
    cover cannot set whole is refused there (cover_design's strict fit, typography.TextFitError)."""
    # lane B cycle 3 follow-up (production sample: 2 of 34 documentary titles refused for an emoji, "no bundled face
    # draws"): a pictograph in the title is decoration, never a cover word; the cover sets the title's words
    import unicodedata
    title = "".join(ch for ch in str(title or "") if unicodedata.category(ch) not in ("So", "Cs", "Co")
                    and not 0xFE00 <= ord(ch) <= 0xFE0F and ch != "\u200d")
    words, line1 = title.upper().split(), ""
    while words and (not line1 or len(f"{line1} {words[0]}") <= max_line):
        line1 = f"{line1} {words.pop(0)}".strip()
    split = {"eyebrow": "DOCUMENTARY", "line1": line1, "line2": " ".join(words), "tagline": "EXPLORE THE EVIDENCE"}
    # Cycle 0 round 8 (lander ruling: a headline that cannot set is closed upstream): of the title's whole-word
    # splits, the first (the 22-character one, then the others, most even first) that the YouTube thumbnail and the
    # Reel cover set at their floors (src/cover_fit.py: the renderers' own rule); else the 22-character split, which
    # the deep dive's draft retry then sends back for a shorter title. Lane B cycle 1: with the run's `payload` (the
    # render's inputs: its figure check and badge) and `hero` when known, so the check is the render's decision
    from src import cover_fit
    from src.visual_engine import youtube_cover_copy
    ctx = dict(payload or {})

    def problems(cand):
        return cover_fit.fit_problems(youtube_cover_copy(dict(ctx, thumbnail=cand)),
                                      str(ctx.get("youtube_title") or ""), payload=ctx, hero=hero)
    from src.youtube_thumbnail import LINE_WORDS

    def within(c):
        return all(len(c[k].split()) <= LINE_WORDS for k in ("line1", "line2"))
    all_words = title.upper().split()
    if len(all_words) < 2 or (within(split) and not problems(split)):
        return split
    cands = [dict(split, line1=" ".join(all_words[:k]), line2=" ".join(all_words[k:])) for k in
             sorted(range(1, len(all_words)), key=lambda k: abs(len(" ".join(all_words[:k])) - len(" ".join(all_words[k:]))))]
    # QF-109 (lane B cycle 1, the split part): a split whose two lines both hold the YouTube headline's line budget
    # first (youtube_thumbnail.LINE_WORDS: a longer line is left out of the thumbnail whole), most even first
    for cand in [c for c in cands if within(c)] + [split] + [c for c in cands if not within(c)]:
        if not problems(cand):
            return cand
    # lane B cycle 1: no split sets on both (the YouTube check without a hero holds every column a hero can leave):
    # the first one the Reel cover sets, so only the YouTube problem goes back to the draft retry
    for cand in [split] + cands:
        if not cover_fit.fit_problems(cand, youtube=False):
            return cand
    return split


def signed_youtube_headline(lines: Any, cover: Dict[str, str], payload: Dict[str, Any] | None = None,
                            hero: Any = None, sheet: Dict[str, Any] | None = None) -> tuple[Dict[str, str], List[str]]:
    """Lane B cycle 3 follow-up: the deep dive's youtube_headline (one or two short lines) as the cover copy's
    youtube_line1 / youtube_line2 when it passes the same gates as the cover's lines: the truth and figure rules
    (trace_check.youtube_headline_problems) and the thumbnail's own render at every column a hero can leave
    (src/cover_fit.py). Returns (the cover copy, with the lines when they pass), problems): a failing headline is left
    out (the thumbnail falls back to the title's split) and its problems go to the draft retry."""
    from src import cover_fit, trace_check
    from src.visual_engine import youtube_cover_copy
    got = [" ".join(str(t or "").split()) for t in (lines or []) if str(t or "").strip()]
    if not got:
        return cover, []
    if len(got) > 2:
        return cover, [f"{cover_fit.COVER_FIT_PROBLEM}YouTube headline: {len(got)} lines; write at most 2"]
    cand = dict(cover, youtube_line1=got[0].upper(), youtube_line2=(got[1].upper() if len(got) > 1 else ""))
    ctx = dict(payload or {}, thumbnail=cand)
    problems = trace_check.youtube_headline_problems(ctx, sheet or {})
    if not problems:
        problems = [p.replace(cover_fit.COVER_FIT_PROBLEM, cover_fit.COVER_FIT_PROBLEM + "YouTube headline: ", 1)
                    for p in cover_fit.fit_problems(youtube_cover_copy(ctx), str(ctx.get("youtube_title") or ""),
                                                    reel=False, payload=ctx, hero=hero)]
    return (cover, problems) if problems else (cand, [])


def warn_missing_geo_files() -> List[str]:
    """A WARNING at run start for each map data file not on disk (tools/ is gitignored, so a deploy from GitHub
    has neither until they are fetched): without the country outlines no locator or route map is made, without the
    shaded relief they render flat, without the 1:10m map subunits a route sets no neighbour name of its own (only
    the names its base map sets at their 1:50m label points) and a locator close-up is drawn from the 1:50m
    outlines. Returns the warnings logged."""
    from src import geo
    lines = []
    for path, command in geo.missing_files():
        try:
            shown = path.relative_to(config.BASE_DIR)
        except ValueError:
            shown = path
        if path == geo.COUNTRIES_10M_FILE:
            effect = ("route maps set no neighbour name of their own (only the names their base map sets at their "
                      "1:50m label points) and locator close-ups are drawn from the 1:50m outlines")
        else:
            effect = "maps render flat (no shaded relief)" if "relief" in path.parts else "no map graphics are made"
        lines.append(f"Map data missing: {shown} is not on disk, so {effect}. Fetch it with: {command}")
        log.warning(lines[-1])
    return lines


def warn_missing_raqm() -> List[str]:
    """A WARNING at run start when Pillow cannot lay text out with raqm (operator decision 2026-11-05: raqm everywhere,
    so every machine renders what review measured). Pillow's wheels load FriBiDi at run time: on Linux the libfribidi0
    package, on Windows libfribidi-0.dll on PATH (docs/HANDOVER-design.md). Without it text falls back to BASIC layout
    (no shaping, no GPOS kerning) and lines measure wider than reviewed. Returns the warnings logged."""
    from PIL import features
    if features.check("raqm"):
        return []
    line = ("Pillow raqm text layout is unavailable (FriBiDi not found), so text renders with BASIC layout and "
            "measures wider than reviewed. Install FriBiDi: Linux libfribidi0; Windows libfribidi-0.dll on PATH "
            "(docs/HANDOVER-design.md).")
    log.warning(line)
    return [line]


def held_ready_reason(held: list[Any], assets_dir: Path | None = None, *, skipped: Sequence[Any] = (),
                      waiting: str = "") -> str:
    """Why nothing ran (the QueueEmpty detail). A topic a hold or the sensitive spacing kept out with its photo pool
    ready (db.ranked_topics' held_out: (topic, reason)) is named with its reason (r4 fixes C: production said "No
    queued topic has an approved photo pool" on 2026-12-19 while Amber Room's pool was ready and the spacing held it).
    `skipped`: the topics whose approved set could not make a video at the run's start (first_ready), named as that and
    never as without pictures. `waiting`: what the others it could pick wait for (topic_intake.why_none). Reads each held
    pool's record only (asset_pipeline.pool_ready): nothing is fetched or reviewed for a held topic."""
    from src.asset_pipeline import pool_ready
    ready = []
    for topic, why in held:
        try:
            if pool_ready(topic["id"], assets_dir):
                ready.append((topic, why))
        except (OSError, ValueError, TypeError, KeyError) as e:   # an unreadable pool is not ready
            log.info("Held topic %s: its photo pool could not be read (%s).", topic.get("id"), e)

    def listed(rows: Sequence[Any]) -> str:
        names = "; ".join(f"{t.get('title') or t['id']}: {why}" for t, why in rows[:4])
        return names + (f"; and {len(rows) - 4} more" if len(rows) > 4 else "")
    parts = [f"Every queued topic with photos ready is held ({listed(ready)})."] if ready else []
    if skipped:
        parts.append(f"{'Its' if len(skipped) == 1 else 'These'} approved photo "
                     f"{'set' if len(skipped) == 1 else 'sets'} cannot make a video ({listed(skipped)}).")
    return " ".join(parts + ([waiting] if waiting else []))


def warn_shipped_changes(owner=None) -> List[str]:
    """QF-111 review 1 (B2): the files whose shipped version changed since this host made its own copy
    (host_state.shipped_changed: a photo pool's record or storyboard, the music library), so the release's change does
    not reach this host. A WARNING naming every one, and, when an owner (the coordinator) is given, one line in What
    happened naming those that could matter here (host_state.worth_saying). Every run's start asks this (run_cycle); an
    install does not. A photo's attribution arrives when the release lists the same photo
    (credits.with_shipped_attribution: the same source);
    the rest does not (new photos, review marks, other fields). Returns the files."""
    from src import host_state
    try:
        changed = host_state.shipped_changed()
    except OSError as e:
        log.warning("Could not compare this host's copies with the shipped files: %s", e)
        return []
    if not changed:
        return []
    log.warning("Shipped files changed under this host's own copies (data/host/), so their changes are not used "
                "here: %s", ", ".join(changed))
    if owner is not None:
        # r4 fixes C: it names only what could matter here (host_state.worth_saying: a pool of a
        # topic still in play whose host review is not the newer, the music this host's real runs can play, the rest)
        from src.music import real_run_track
        try:
            said = host_state.worth_saying(changed, owner.db.topic_in_play, real_run_track)
        except (OSError, ValueError, AttributeError, sqlite3.Error) as e:   # unsure what matters: all are said
            log.warning("Could not tell which shipped changes matter here (%s); naming them all.", e)
            said = changed
        if not said:
            return changed
        shown = said[:8]
        more = f"\n…and {len(said) - len(shown)} more" if len(said) > len(shown) else ""
        try:
            _notice(owner, "🗄 <b>A release changed files this host keeps its own copy of</b>\n\n"
                    + "\n".join(f"• {html.escape(name)}" for name in shown) + more
                    + "\n\nThis host still uses its own copy of each (data/host/), so the release's change is not "
                      "used here. A photo's credit is still taken from the release when the release lists the same "
                      "photo (the same source). To take a file's new version, compare the two and merge what you want "
                      "to keep into the copy under data/host/.",
                    section="info", key="shipped-changed")
        except Exception as e:  # noqa: BLE001 - a notice that cannot be sent is logged above
            log.warning("Could not send the shipped-changes notice: %s", e)
    return changed


# QF-114: a Telegram approval whose review card record no longer exists cannot be checked against what was approved.
CARD_RECORD_GONE = "the record of the review card you approved is gone, so what posts cannot be checked against it"


class ReviewSettled(ValueError):
    """A review that has no approval to (re-)send: its run is no longer waiting for one (acted on, or never sent).
    A ValueError, as before; the launchers tell it apart from a wait that failed while acting (b1209 L3 R2-1)."""


class CarouselCreditHold(ValueError):
    """A carousel that cannot carry the photo credits its licences ask for as it is drawn (QF-126): not posted, and
    held (PipelineCoordinator._hold_carousel) with the hold alert's Redraw when a redraw can be made, and as a
    carousel that will not post when it cannot (no plan to draw from). A ValueError, so every caller that refuses
    a carousel request still does. Its message is the reason, without the action.

    final: no redraw can help (the same photos ask the same credits under the caption its review approved), so it
    is held as a carousel that will not post, whatever its plan. redraw: what a redraw does about it, said beside
    the Redraw button when one can be made."""

    REDRAW = "A redraw gives its slides records, so its caption credits only the photos they show"
    RESTORE = ("Restore or correct the photo's credit record (credits.json beside the photo) first; a redraw "
               "then credits the photo from it")

    def __init__(self, reason: str, *, final: bool = False, redraw: str = "") -> None:
        super().__init__(reason)
        self.final = final
        self.redraw = redraw or self.REDRAW


def voice_identity(engine) -> dict:
    """The voice a take was made with, for its voice.json (QF-78): the ElevenLabs voice id, or the Azure/Edge voice
    name. No run recorded one before, so narrator continuity could not be audited from run records. {} when the
    engine has none to say."""
    provider = getattr(engine, "last_provider", "")
    voice = getattr(engine, "eleven_voice", "") if provider == "elevenlabs" else getattr(engine, "voice", "")
    return {"voice_id": voice} if provider and isinstance(voice, str) and voice.strip() else {}


def _edit_review(approved, payload, sheet_path):
    """(the check record of `approved`'s review, the sentences an edit changed or added: trace_check.edit_scope) when
    `approved`, the copy before an edit, carries a review that is current, signed and passing on the sheet at
    `sheet_path`; else (None, None) and the whole copy is checked. rc87: Edit text checked the whole copy again, so a
    sentence that passed at generation could be refused on the next edit (production, 2026-12-21)."""
    if not isinstance(approved, dict):
        return None, None
    from src import second_check, trace_check
    if second_check.needed(approved):   # rc102: nobody but its writer's provider has checked the unchanged sentences
        log.info("The edit is checked in full: the copy before it still lacks its second check.")
        return None, None
    from src.fact_evidence import checked_fact_review
    ok, why = checked_fact_review(approved)
    review = approved.get("fact_review") if isinstance(approved.get("fact_review"), dict) else {}
    try:
        same_sheet = Path(str(review.get("sheet_path") or "")).resolve() == Path(sheet_path).resolve()
    except (OSError, ValueError):
        same_sheet = False
    if not ok or not same_sheet:
        log.info("The edit is checked in full: the copy before it has no current review on this sheet (%s).",
                 why or "its review is of another fact sheet")
        return None, None
    only = trace_check.edit_scope(approved, payload)
    if only is None:
        log.info("The edit is checked in full: it changed copy outside Edit text's fields.")
        return None, None
    return review["check"], only


def _distinct_photos(media):
    """The photographs of `media`, each once: a prepared or cropped copy is its original (picture_id)."""
    from src.scene_planner import picture_id
    from src.typography import is_video
    return {picture_id(path) for path in media if not is_video(Path(path))}


def look_for_a_line(db) -> str:
    """The nightly pass, one topic a night (rc98): more pictures for one whose last video had a line without a picture
    of its own (fewer_shots), or whose run waits for one with its voice (recovery): by the same search, limits and
    review as any thin set. A run that still waits has its set looked for again after a week. Not while a video of it is
    made or in your hands: its set stays as you see it. Returns the topic looked for, or ""."""
    from src.asset_pipeline import ensure_pool, want_more
    with db._conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE ? AND value <> '' ORDER BY rowid",
                            (recovery.SHORT_FOR_A_LINE + "%",)).fetchall()
    now = datetime.now(UTC)
    for key, value in rows:
        topic = db.get_topic_by_id(key[len(recovery.SHORT_FOR_A_LINE):])
        if (later := recovery._at(value)) and later > now:
            continue
        if topic and topic["status"] not in ("queued", "failed", "published"):
            continue
        row = recovery.record(db, topic["id"]) if topic else {}
        if row.get("state") == recovery.OVER:   # three failures: set aside, and yours
            db.set_setting(key, "")
            continue
        waits = row.get("resume")
        db.set_setting(key, (now + recovery.LINE_AGAIN).isoformat() if waits else "")
        try:
            if topic and want_more(topic["id"]):
                log.info("More pictures are looked for: %s had a line without its own.", topic["id"])
                ensure_pool(topic, refresh=True)
                return topic["id"]
        except Exception as e:  # noqa: BLE001 - one topic's failure never ends the nightly pass
            log.warning("More pictures of %s could not be looked for: %s", topic["id"], e)
    return ""


def _takes(planner: Any, name: str) -> bool:
    """Whether the planner takes the argument `name`."""
    try:
        args = inspect.signature(planner).parameters
    except (ValueError, TypeError):
        return True
    return name in args or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in args.values())


def _reel_beats(payload, words, vo_dur, scene_media):
    """The beats the picture is cut on, for the scene plan and for the bed's whooshes alike. A spoken span is kept in
    one beat where that needs no photo the topic does not have: a prepared photo counts as its original does."""
    from src.scene_planner import script_asks_for_graphics
    spare = len(_distinct_photos(scene_media)) + (1 if script_asks_for_graphics(payload) else 0)
    return segment_beats(words, vo_dur, most=spare)


class PipelineCoordinator:
    def __init__(self, db: Optional[PipelineDatabase] = None, schedule_posts: bool = False):
        # schedule_posts: approved Reels wait for their posting slot (daemon); otherwise post at once (CLI).
        self.schedule_posts = schedule_posts
        self.only_promoted = False  # a dry-run daemon: booked posts fire only for runs promoted with "Post for real"
        self.scheduled = False   # the daily run (--scheduled): a Pause stops it while it still waits for a topic
        self.runs_dry: bool | None = None  # this process's own mode (BOT_RUNS_DRY, --dry-run), set at its start
        self.paid_voice_in_dry_run = False  # `--paid-voice`: this dry run may use ElevenLabs
        self.paid_motion_in_dry_run = False  # `--paid-motion`: this dry run may buy a motion clip
        self.reuse_from: Optional[str] = None  # `--reuse-from`: an earlier run of the same topic whose work is reused
        # Imported here so `health`/`topic`/`review` work even if a media dependency is broken.
        from src.audio_engine import AudioEngine
        from src.multi_format import MultiFormatGenerator
        from src.publisher import MetaPublisher
        from src import llm
        from src.script_engine import ScriptEngine
        from src.telegram_bot import TelegramApprovalBot
        from src.topic_engine import TopicEngine
        from src.video_composer import VideoComposer
        from src.visual_engine import VisualEngine

        self.db = db or PipelineDatabase()
        from src import meta_token
        meta_token.keep_in(self.db)      # which token a cover, captions and figures worked with is kept here
        llm.configure_usage(self.db.record_llm_usage, self.db.claude_cap_spend)
        self.health_checker = PreFlightHealthChecker()
        self.lifecycle_manager = AssetLifecycleManager(db=self.db)   # never a pending run's files (QF-110)
        self.topic_engine = TopicEngine(db=self.db)
        self.script_engine = ScriptEngine()
        self.audio_engine = AudioEngine()
        self.visual_engine = VisualEngine()
        self.video_composer = VideoComposer()
        self.multiformat_gen = MultiFormatGenerator()
        self.telegram_bot = TelegramApprovalBot(db=self.db)
        self.telegram_bot.approval_window = self._approval_window  # the review card says when it closes (QF-43)
        self.telegram_bot.approve_posting = self._approve_posting  # ...and whether Approve books a slot
        # A review this process waits on itself (no bot polling) applies Edit text here (TG G1 F4)
        self.telegram_bot.standalone_actions = {"edit": self.edit_copy}
        self.publisher = MetaPublisher(db=self.db)

    def _named_topic_not_ready(self, topic: dict[str, Any]) -> dict[str, Any] | None:
        """A Render that named its topic (QF-173): the topic's photo pool is made ready as first_ready makes the next
        topic's (fetched and reviewed now when it can be). Still not ready: nothing is made or spent, the topic stays
        queued (never set aside: a pool is not a failed run) and the reason is said. None when the run can go on."""
        from src.asset_pipeline import first_ready
        skipped: list[Any] = []
        if first_ready([topic], skipped=skipped) is not None:
            return None
        reason = skipped[0][1] if skipped else "its photo set is not ready"
        try:
            # P-03: the topic is the item's subject and the reason a sentence of its own ("was not started not
            # approved" read as one line); the item closes once the set is ready (notice_conditions) or the topic runs
            from src.notice_conditions import NOT_READY_ACTIONS, not_ready_text
            said = not_ready_text(topic, reason)
            _notice(self, said, section="info", key=f"not-ready:{topic['id']}", replace=True, actions=NOT_READY_ACTIONS)
            answer = getattr(self.telegram_bot, "answer_asked", None)
            if config.TELEGRAM_CLEAN_CHAT and callable(answer):   # rc92: and on the page where it was asked for
                from src.telegram_images import topic_ref
                answer(said, [[{"text": "🖼 Its pictures", "callback_data": f"v2.pics:{topic_ref(topic['id'])}"}],
                              [{"text": "📋 Queue", "callback_data": "qrefresh:"},
                               {"text": "🏠 Home", "callback_data": "cdash:"}]], PROCESS_STARTED)
        except (OSError, RuntimeError, ValueError) as e:   # requests' errors are OSErrors
            log.warning("Could not say why %s was not started: %s", topic["id"], e)
        return {"status": "not_ready", "topic_id": topic["id"], "reason": reason}

    def run_cycle(
        self,
        topic_id: Optional[str] = None,
        auto_approve: bool = False,
        dry_run: bool = False,
        require_live: bool = False,
        content_format: str = "reel",
        _regenerations: int = 0,
        run_id: Optional[str] = None,
        named: bool = False,
        offered: bool = False,   # ... by the bot (a bare /render, the day's second episode), not by you
        advancing: bool = False,   # the topic is the next one after a topic that could not be made, nobody's choice
    ) -> Dict[str, Any]:
        # freeze cycle 7 round 4 (re-review note): each run starts with no other run's name numbers (figures.names_from)
        from src.figures import names_from
        names_from("")
        # VIDEO_FORMATS decides what runs: a request is narrowed to the listed formats before anything is spent.
        first_topic = (getattr(self, "_operator_feedback", None) or {}).get("first_topic")
        if first_topic and (topic_id != first_topic or content_format != "reel" or offered):
            raise ValueError("A render note can only start the named Reel.")
        allowed = config.effective_format(content_format)
        if allowed is None:
            log.info("Run declined: %s is not in VIDEO_FORMATS (%s).", content_format, ",".join(config.VIDEO_FORMATS))
            return {"status": "paused", "topic_id": topic_id, "reason": f"{content_format} is not in VIDEO_FORMATS"
                    + (f". {DOCUMENTARY_PAUSED}" if content_format == "deep-dive" else "")}
        if allowed != content_format:
            log.info("Run format %s narrowed to %s by VIDEO_FORMATS.", content_format, allowed)
        content_format = allowed
        self.documentary_follows = content_format == "dual"   # its Reel's review stays in this worker (item 5)
        # QF-127: the pre-flight's licensed-voice requirement is a real run's; a dry run is voiced by any voice
        health = self.health_checker.run_all(require_live=require_live, dry_run=dry_run)
        for k, v in health["details"].items():
            log.info("Health %-11s %s %s", k, "OK " if v["passed"] else ("FAIL" if v["required"] else "warn"), v["msg"])
        if config.FONT_SIZE == 72:   # the caption size before 2026-11-03, most likely an old .env line
            log.warning("FONT_SIZE=72 is set (a .env from before 2026-11-03?): Reel captions draw at 72 px, not the "
                        "approved 80. Remove the line or set FONT_SIZE=80.")
        warn_missing_geo_files()
        warn_missing_raqm()
        warn_shipped_changes(self)
        say_voice_fallback(self, getattr(self.health_checker, "voice_fallback", None))
        if not health["all_passed"]:
            # Said in Telegram, not only logged: production's scheduled runs failed this way unnoticed (ffprobe).
            failed = [f"{k}: {v['msg']}" for k, v in health["details"].items() if v["required"] and not v["passed"]]
            checks = [k for k, v in health["details"].items() if v["required"] and not v["passed"]]
            try:
                _notice(self, "🩺 <b>No run could start</b>\n\n"   # one item; each day it stops a run is a new matter
                            + "\n".join(f"• {html.escape(line[:200])}" for line in failed)
                            + "\nNothing was made or spent. Put it right, then start the run again.", section="needs",
                        key="preflight", matter=_day_matter(checks),   # rc103: their words hold the free space
                        actions=[{"text": "📊 Status", "callback_data": "cstat:"}])
            except Exception as e:
                log.warning("Could not send the pre-flight alert: %s", e)
            preflight_failed(self.db, require_live, dry_run)
            ping_healthcheck("/fail")
            raise PreflightRefused("Pre-flight health check failed; not starting a run: "
                                   + "; ".join(line[:200] for line in failed))
        preflight_passed(self.db, require_live, dry_run)   # P-03: answers a failure of this strength or weaker
        self.lifecycle_manager.purge_intermediate_assets()

        # rc89: while Wikimedia holds us, a topic whose facts must be researched is never started, nor set aside for it
        from src.fact_sheet import needs_research, research_hold
        hold, deep_only = research_hold(), content_format == "deep-dive"
        if topic_id:
            topic = self.topic_engine.get_topic_by_id(topic_id)
            if not topic:
                raise ValueError(f"Topic ID '{topic_id}' not found in topic bank.")
            if topic.get("hold"):   # QF-73: an editorial hold is cleared in the bank, never bypassed by naming it
                raise TopicOnHold(f"Topic '{topic_id}' is on hold: {topic['hold']}")
            if named:   # QF-173: a topic a Render named gets the pool the queue's next would (fetched, reviewed)
                not_ready = self._named_topic_not_ready(topic)
                if not_ready:
                    return not_ready
            if hold and needs_research(topic, deep=deep_only):
                return self._waits_for_research(hold, topic, again=self._version_source(), documentary=deep_only)
        else:
            # The first topic in production order whose photo pool is approved, or can be made so now
            # (fetched and reviewed on merit); topics without usable photos are skipped, not failed.
            from src.asset_pipeline import choosing, first_ready, search_rests
            skipped = []
            # rc92: the topics in the queue (src/topic_intake) before those that wait. Every topic stays in it, the
            # most hopeful first, so with none in the queue the run looks for pictures now, as it did before the gate.
            held_out: list = []   # topics a hold or the sensitive spacing kept out: named when nothing else is ready
            ranked = self.db.ranked_topics(held_out=held_out)
            # rc89: a topic whose new version waits for Wikimedia is made by its item's button, with the reason given
            asked = set(notifications.version_waits(self.db).values())
            waiting = [t for t in ranked if t["id"] in asked and t.get("status") == "in_production"]
            ranked = [t for t in ranked if t not in waiting]
            if waiting and not ranked:
                raise QueueEmpty("The only topic left waits for its new version: ask for it again from Notifications.")
            from src import topic_intake
            ranked, intake = topic_intake.choose(topic_intake.for_today(ranked, held_out))
            from src.fact_sheet import unanswered
            not_known = unanswered()   # rc92: Wikipedia's search did not answer for these in this very run

            def last(rows: list) -> tuple[list, set]:
                """(rows, ids that wait): those that can be made without research first, each order kept."""
                wait = {t["id"] for t in rows if (hold or t["id"] in not_known) and needs_research(t, deep=deep_only)}
                return [t for t in rows if t["id"] not in wait] + [t for t in rows if t["id"] in wait], wait
            ranked, waits = last(ranked)
            if hold:
                log.info("Wikimedia holds us until %s UTC: %d of %d topics need research and go last.",
                         hold.strftime("%d %b %H:%M"), len(waits), len(ranked))
            with choosing():
                give_up = datetime.now(UTC) + SEARCH_WAIT_LIMIT   # from the first choice, its listing included
                topic = first_ready(ranked, skipped=skipped)
                try:
                    for _ in range(SEARCH_WAITS):   # rc92: only a day that would end empty waits, and only for this
                        rests = search_rests()
                        if topic is not None or rests is None or rests > give_up:
                            break
                        _wait_for_search(self, rests)
                        if self.scheduled and making_paused(self.db):
                            return {"status": "paused", "topic_id": None, "reason": (
                                "making was paused while the daily run waited for Commons. Nothing was made.")}
                        held_out.clear()   # the queue as it is now: a topic may have been dropped, bumped or added
                        asked = set(notifications.version_waits(self.db).values())
                        ranked, intake = topic_intake.choose(topic_intake.for_today([
                            t for t in self.db.ranked_topics(held_out=held_out)
                            if not (t["id"] in asked and t.get("status") == "in_production")], held_out))
                        ranked, waits = last(ranked)
                        skipped.clear()
                        topic = first_ready(ranked, skipped=skipped)
                finally:
                    notifications.resolve(self.db, SEARCH_WAIT_ITEM)
            # said, with the video's own count: an approved set it could not use failed at start (audit 2026-10-28).
            # rc92: only of a topic that was in the queue or that you bumped; what a waiting one needs is on Queue
            failed = [(t, why) for t, why in skipped if t["id"] not in intake or intake[t["id"]].ready
                      or (t.get("priority") or 0) > 0]
            if failed:
                try:
                    _notice(self, "🖼 <b>Topics skipped: too few pictures</b>\n\nA video needs at least 9 usable pictures.\n"
                                + "\n".join(f"• {html.escape(t.get('title') or t['id'])}: {html.escape(why)}"
                                            for t, why in failed[:8]), section="info", key="photos-skipped")
                except Exception as e:
                    log.warning("Could not send the skipped-topics alert: %s", e)
            if topic is None:
                intake = topic_intake.choose(ranked)[1]   # as the topics stand after this run looked for their pictures
                unusable = [(t, why) for t, why in skipped if t["id"] in intake and intake[t["id"]].pictures_ready]
                left = {k: s for k, s in intake.items() if k not in {t["id"] for t, _ in unusable}}
                raise QueueEmpty((held_ready_reason(held_out, skipped=unusable, waiting=topic_intake.why_none(left)) or
                                  "No topic in the queue has enough pictures yet.")
                                 + (f" Photo searches wait for Wikimedia until {until_words(hold)}." if hold else "")
                                 + (" Commons' picture search was too busy just now." if search_rests() else ""))
            if topic["id"] in waits:   # every topic with photos ready needs research
                return self._waits_for_research(hold or not_known[topic["id"]])
        tid = topic["id"]
        # P-03: a topic was selected and starts now: its "not started" item and the skipped-run items are answered
        notifications.resolve(self.db, f"not-ready:{tid}", "run-skipped", "queue-empty", "daily-skipped",
                              "no-video", RESEARCH_WAIT, f"research-named:{tid}", *version_wait_items(self.db, tid))
        # Where the topic goes after a simulated publish: back to the queue unless it has really been
        # published (as resume_run already did). Inheriting the pre-run status sent an approved regeneration's
        # topic back to "rejected" (2026-10-24).
        previous_status = "published" if topic.get("times_published") else "queued"

        if content_format == "deep-dive":
            made = self.produce_deep_dive(topic, parent_run_id=None, auto_approve=auto_approve, dry_run=dry_run,
                                          run_id=run_id)
            if made.get("status") == WAITED:   # the 429 its research met itself
                return self._after_research_hold(made, topic, topic_id is None or advancing, auto_approve, dry_run,
                                                 require_live, content_format)
            return self._review_documentary(made, dry_run)

        run_id = run_id or (f"run_{tid}_{int(time.time())}" + ("_short" if content_format == "dual" else ""))
        run_dir = OUTPUT_DIR / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        from src.publication_lock import publication_lock
        from src.topic_updates import as_claimed
        with publication_lock(self.db.db_path, "topic-images:" + tid):
            from src import render_note
            feedback = getattr(self, "_operator_feedback", None) or {}
            settings = render_note.settings(run_id, tid, feedback)
            settings["run_mode:" + run_id] = "dry_run" if dry_run else "live"
            if source := feedback.get("from_run"):
                if source == run_id or (self.db.get_run(source) or {}).get("topic_id") != tid:
                    raise ValueError("Cannot verify the original run for this topic.")
                settings[VERSION_OF_PREFIX + run_id] = source
            if _regenerations:
                settings[REGENERATIONS_PREFIX + run_id] = str(_regenerations)
            self.db.create_run(run_id, tid, content_format="reel", settings=settings)
            claim_run(self.db, run_id)  # this process makes it, reviews it and acts on it (resume_reviews)
            self.topic_engine.record_status(tid, "in_production", run_id=run_id)
            topic = as_claimed(self.topic_engine, topic)   # rc103: a file may have changed it since it was chosen
        self._outage_records_at_start(run_id, tid)
        _begin_audit(self.db, run_id)   # QF-186: its findings are finalized by run and attempt on every exit
        log.info("Run %s: topic '%s'", run_id, topic["title"])

        from src.ops import RunLog
        sink = RunLog(run_dir).start()  # the run's own DEBUG log and model-call record (output/<run>/)
        try:
            with run_context(run_id):
                result = self._produce_and_publish(topic, run_id, run_dir, auto_approve, dry_run, previous_status)
                notifications.settle_outage_streak(self.db, tid)   # M4: a success ends the count
                self._finish_progress(topic.get("title", tid), run_id, success=True)
                self._collect_findings(run_id, run_dir, tid)
        except worker_deadline.RunDeadlineExceeded as e:  # stopped at its deadline (_stop_at_deadline), files kept
            self._collect_findings(run_id, run_dir, tid, error=f"RunDeadlineExceeded: {e}", outcome="timed_out")
            return {"status": "timed_out", "run_id": run_id, "topic_id": tid}
        except JobCancelled:
            # QF-186: a cancelled run's notes and cards are its own; left buffered they were filed under the next run
            self._collect_findings(run_id, run_dir, tid, outcome="cancelled")
            return {"status": "cancelled", "run_id": run_id, "topic_id": tid}
        except FactStarvedTopicError as e:
            # its words name the cause: too few sources, or research about something else (OffSubjectSheetError)
            self._collect_findings(run_id, run_dir, tid, error=f"{type(e).__name__}: {e}", outcome="fact_starved")
            if getattr(self, "progress_msg_id", None):
                try:
                    self.telegram_bot.finish_progress_card(self.progress_msg_id, topic["title"], run_id, success=False,
                                                           error=e.card)
                except Exception:
                    pass
                self.progress_msg_id = None
            self.db.update_run(run_id, "failed", error=f"{type(e).__name__}: {e}")
            self.topic_engine.record_status(tid, "fact_starved", run_id=run_id)
            if autopilot.active(self.db):   # rc98: looked up again after a week
                recovery.note(self.db, run_id)
            log.warning("Topic '%s' is fact-starved: %s. Gracefully skipping to protect pipeline integrity.", tid, e)
            try:   # the next topic is named only once it is selected (QF-194); the day's second episode has none (rc92)
                # rc100: a Render that named its topic makes that one or none
                next_t = (None if (named and not offered) or cadence.is_second(self.db, tid)
                          else self.topic_engine.get_next_topic())
            except QueueEmpty:
                next_t = None
            held = research_hold()   # rc89: then the next is one that needs no research, chosen when it starts
            # rc92: the next one waits for its pictures, so the choice looks for them (it was started without any)
            from src import topic_intake
            choose = held or (next_t and not topic_intake.pictures(next_t["id"]).ready)
            second = cadence.is_second(self.db, tid)
            then = ("The day's second episode is not made; the next one starts with tomorrow's daily run."
                    if second else
                    "You asked for this topic, so no other is made instead." if named and not offered else
                    "The next topic that can be made without research starts now." if held and next_t else
                    "The next topic whose pictures can be made ready starts now." if choose and next_t else
                    f"The next topic, {html.escape(short_title(next_t.get('title') or next_t['id']))}, starts now."
                    if next_t and next_t["id"] != tid else "No other topic is ready, so nothing is made.")
            # then today still gets its video, or has it already (a second episode): it can wait
            goes_on = bool(next_t and next_t["id"] != tid) or second
            _notice(self, f"⚠️ <b>{html.escape(e.headline)}</b> · "
                          f"{html.escape(short_title(topic.get('title') or tid))}\n\n"
                          f"{html.escape(str(e))}\nThe topic is set aside. {then}",
                    section="info" if goes_on else "needs",
                    key=f"fact-starved-next:{run_id}" if goes_on else f"fact-starved:{run_id}", run=run_id,   # QF-185
                    actions=[{"text": "📋 Queue", "callback_data": "qrefresh:"}])
            if next_t and next_t["id"] != tid:
                log.info("Auto-advancing to next topic '%s'...", next_t['id'])
                return self.run_cycle(None if choose else next_t["id"], auto_approve, dry_run, require_live,
                                      content_format, advancing=True)
            return {"status": "skipped", "reason": "fact_starved", "topic_id": tid}
        except ResearchHeld as e:   # rc89: the 429 this topic's research met itself
            again = self._version_source()   # a new version's topic goes back to where it was, still that version's
            waiting = self._stop_for_research(run_id, run_dir, tid, topic.get("title") or tid, e,
                                              topic_status=str(topic.get("status")) if again else "queued")
            return self._after_research_hold(waiting, topic, topic_id is None or advancing, auto_approve, dry_run,
                                             require_live, content_format, again=again)
        except NoLicensedVoice as e:   # held, never voiced by an unlicensed provider (QF-127)
            card, self.progress_msg_id = getattr(self, "progress_msg_id", None), None
            held = self._hold_for_voice(run_id, tid, topic["title"], e, card=card)
            self._collect_findings(run_id, run_dir, tid, error=f"NoLicensedVoice: {e}", outcome="held")
            return held
        except Exception as e:
            self.db.update_run(run_id, "failed", error=f"{type(e).__name__}: {e}")
            outage = self._topic_after_failure(run_id, tid, e)   # L-3: an outage keeps its topic queued
            card_shown = False
            if getattr(self, "progress_msg_id", None):
                try:  # the progress card becomes the run's one failure card
                    card_shown = bool(self.telegram_bot.finish_progress_card(self.progress_msg_id, topic["title"], run_id, success=False, error=str(e)))
                except Exception:
                    pass
                self.progress_msg_id = None
            self._collect_findings(run_id, run_dir, tid, error=f"{type(e).__name__}: {e}")
            log.error("Run %s failed: %s", run_id, e)
            if not card_shown:
                _notice(self, self._failure_notice(run_id, e, outage), section="needs", key=f"fail:{run_id}", run=run_id,
                             actions=notifications.failure_actions(self.db, run_id))
            ping_healthcheck("/fail")
            raise
        finally:
            sink.stop()
            release_run(self.db, run_id)

        if result["status"] == "regenerate":
            if _regenerations < MAX_REGENERATIONS:
                log.info("Regeneration requested; starting a fresh run for '%s'.", tid)
                with regeneration_starting(self.db, run_id):   # rc84 item 6: never "did not start" while it starts
                    self._operator_feedback = self._await_reason(run_id)
                    try:
                        return self.run_cycle(tid, auto_approve, dry_run, require_live, content_format,
                                              _regenerations + 1)
                    finally:
                        self._operator_feedback = None
            log.warning("Regeneration limit reached for '%s'.", tid)
            self.topic_engine.record_status(tid, "failed", run_id=run_id)
            # rc86 A1: said, never a topic set aside in silence (the review refuses a Regenerate at the limit first)
            _notice(self, regeneration_limit_notice(self.db, run_id), section="needs", key=f"regen-limit:{run_id}",
                    run=run_id, actions=REGENERATION_LIMIT_ACTIONS)

        if content_format == "dual":
            log.info("Dual-format requested; producing child 16:9 widescreen documentary...")
            try:
                deep_res = self._review_documentary(
                    self.produce_deep_dive(topic, parent_run_id=run_id, auto_approve=auto_approve, dry_run=dry_run), dry_run)
                if deep_res.get("status") == WAITED:
                    self._waits_for_research(datetime.fromisoformat(deep_res["until"]), topic, documentary=True)
                result["deep_dive_run"] = deep_res
                result["dual_format"] = True
            except Exception as e:
                log.error("Dual-format deep dive child run failed: %s", e)
                result["deep_dive_run"] = {"status": "failed", "error": str(e)}

        return result

    def _stop_for_research(self, run_id: str, run_dir: Path, tid: str, title: str, held: Exception,
                           card: Any = None, topic_status: str | None = "queued",
                           leave: tuple[str, str, str] | None = None) -> dict[str, Any]:
        """A run whose research a Wikimedia hold stopped (fact_sheet.ResearchHeld, rc89) ends here, as WAITED: no
        failure, in no count of failures or findings, and no new version used up. Its topic takes `topic_status` (None:
        left as it is, a documentary beside its Reel), never set aside, and its progress card one line. Nothing is
        notified here: the caller moves on to another topic, or says what waits. `leave`: a resumed run's own (status,
        error, place in its chain), given back first and never WAITED, so a stop at any point leaves it able to
        be re-rendered."""
        status, error, chain = leave or (WAITED, f"Waits: {held}", "")
        self.db.update_run(run_id, status, error=error)
        self.db.set_setting(REGENERATIONS_PREFIX + run_id, chain)
        if topic_status is not None:
            self.topic_engine.record_status(tid, topic_status, run_id=run_id)
            card, self.progress_msg_id = getattr(self, "progress_msg_id", None), None
        log.warning("Run %s stopped before its script: %s. Topic %s is not set aside.", run_id, held, tid)
        if card:
            try:
                self.telegram_bot.pause_progress_card(card, title, run_id, str(held))
            except Exception as e:  # noqa: BLE001 - the card is a courtesy
                log.debug("Could not end the progress card of %s: %s", run_id, e)
        self._collect_findings(run_id, run_dir, tid, outcome=WAITED)
        return {"status": WAITED, "run_id": run_id, "topic_id": tid, "reason": str(held),
                "until": held.until.isoformat()}

    def _after_research_hold(self, waiting: dict[str, Any], topic: dict[str, Any], next_one: bool, auto_approve: bool,
                             dry_run: bool, require_live: bool, content_format: str,
                             again: str | None = None) -> dict[str, Any]:
        """After a run a Wikimedia hold stopped: when the queue chose its topic (`next_one`), the next topic that can
        be made without research (run_cycle, whose choice keeps those that need it last while the hold runs, so it
        never comes back here for the same hold); a topic someone named waits, and it is said."""
        if next_one:
            log.info("Moving on to the next topic that can be made without research.")
            return self.run_cycle(None, auto_approve, dry_run, require_live, content_format)
        self._waits_for_research(datetime.fromisoformat(waiting["until"]), topic, again=again,
                                 documentary=content_format == "deep-dive")
        return waiting

    def _version_source(self) -> str | None:
        """The run this one is a new version of (Regenerate, Make again), or None."""
        return (getattr(self, "_operator_feedback", None) or {}).get("from_run")

    def _waits_for_research(self, until: datetime, topic: dict[str, Any] | None = None, again: str | None = None,
                            documentary: bool = False, resumed: bool = False) -> dict[str, Any]:
        """One Needs-you notice for a run a Wikimedia hold keeps from being made (rc89), in the words of what was
        asked for: the queue's next (no `topic`), a named topic, a new version of the run `again`, its Re-render
        (`resumed`), or a documentary. A version's and a Re-render's item is the run's own, with the button that asks
        for the same again: the reason and note given stay recorded for that run (improve.operator_feedback)."""
        when = until_words(until)
        from src.fact_sheet import research_hold, unanswered
        silent = bool(unanswered()) and not research_hold()
        if topic is None:
            head = "No video yet: Wikipedia " + ("does not answer" if silent else "asked us to wait")
            what = (("Every topic that is ready needs its facts from Wikipedia, whose search does not answer just "
                     f"now. We wait until <b>{when}</b>. " if silent else
                     f"Wikipedia asked us to wait until <b>{when}</b>, and every topic that is ready needs its facts "
                     "from there. ") + "Nothing was made or spent.")
            then = "The next daily run after that makes it, or start one from Queue then."
        else:
            head = ("The documentary" if documentary else "The Re-render" if resumed else
                    "The new version" if again else "This topic") \
                + " waits for Wikimedia"
            name = html.escape(short_title(topic.get("title") or topic["id"]))
            what = (f"<b>{name}</b> needs facts from Wikipedia, "
                    + (f"whose search does not answer just now; we wait until <b>{when}</b>. " if silent else
                       f"which asked us to wait until <b>{when}</b>. ") + "Nothing was set aside.")
            then = ("It does not start by itself: tap 🔁 then." + ("" if resumed else " Your reason is kept, and this "
                    "try does not count as a new version.") if again else
                    "It does not start by itself: ask for it again then.")
        try:
            if again:   # the item holds while its topic is as it is now (notifications.version_waits)
                now = self.topic_engine.get_topic_by_id((topic or {}).get("id") or "") or {}
                self.db.set_setting(notifications.VERSION_WAIT_TOPIC + again, str(now.get("status") or ""))
            _notice(self, f"🔁 <b>{head}</b>\n\n{what}\n{then}", section="needs", replace=True,
                    key=notifications.VERSION_WAIT + again if again else   # rc99: a topic you named has its own
                    f"research-named:{topic['id']}" if topic else RESEARCH_WAIT,
                    matter=when if again or topic else _day_matter([when]),   # rc92: another day without a video rings
                    **({"run": again} if again else {}),
                    actions=([{"text": "🔁 Re-render" if resumed else "🔁 Make the new version",
                               "callback_data": f"rerender:{self.db.run_key(again)}"}] if again else [])
                    + [{"text": "📋 Queue", "callback_data": "qrefresh:"}])
        except (OSError, RuntimeError, ValueError) as e:   # requests' errors are OSErrors
            log.warning("Could not say that the run waits for Wikimedia: %s", e)
        return {"status": WAITED, "topic_id": (topic or {}).get("id"), "until": until.isoformat(),
                "reason": f"waits for Wikimedia until {when}: its facts need research. Nothing was made or spent"}

    def _inherit_graphics_data(self, tid: str, parent_run_id: Optional[str], payload: Dict[str, Any]) -> None:
        """The verified graphics data a documentary inherits into `payload` (fields it lacks): the parent Reel's, else
        the topic's curated script's. One place, read by the payload and by the thumbnail's copy-stage fit check
        (lane B cycle 1: the thumbnail's badge is read from these fields, so the check reads them too). Photo labels
        only while CALLOUTS_ENABLED is on: off, they are neither checked nor drawn, so they never sign a figure."""
        keys = ("stat_cards", "cross_section", "timeline", "scale_fact", "route")\
            + (("photo_labels",) if config.CALLOUTS_ENABLED else ())
        if parent_run_id:
            parent_run = self.db.get_run(parent_run_id)
            if parent_run and parent_run.get("script_payload"):
                p_pay = parent_run["script_payload"]
                for k in keys:
                    if p_pay.get(k) and not payload.get(k):
                        payload[k] = p_pay[k]
                # lane B cycle 3: the parent Reel's signed hook lines, read only by the YouTube thumbnail's ranked
                # headline chain (visual_engine.youtube_headline_chain); its figures are still held to this run's text
                if not payload.get("parent_copy"):
                    payload["parent_copy"] = {
                        "thumbnail": {k: (p_pay.get("thumbnail") or {}).get(k) for k in ("eyebrow", "tagline")},
                        "carousel_slides": list(p_pay.get("carousel_slides") or [])[:1]}
        curated_path = CURATED_SCRIPTS_DIR / f"{tid}.json"
        if curated_path.exists():
            try:
                c_data = json.loads(curated_path.read_text(encoding="utf-8"))
                for k in keys:
                    if c_data.get(k) and not payload.get(k):
                        payload[k] = c_data[k]
            except Exception:
                pass

    def _check_cancel(self, run_id):
        """A stage boundary: an operator's cancel, or the run deadline (src/worker_deadline.py), stops the run here."""
        if worker_deadline.stopped_here(run_id):  # already stopped: a stage that swallowed the stop meets it again
            raise worker_deadline.RunDeadlineExceeded(worker_deadline.stop_reason(config.RUN_DEADLINE_MINUTES))
        if worker_deadline.overdue(run_id):
            self._stop_at_deadline(run_id)
        if not self.db.get_setting("cancel_run:" + run_id):
            return
        run = self.db.get_run(run_id)
        if not run or run["status"] in {"publishing", "publish_unknown", "published"}:
            return
        self.db.update_run(run_id, "cancelled", error="Cancelled by operator at a stage boundary")
        self.topic_engine.record_status(run["topic_id"], "cancelled", run_id=run_id)
        self._finish_progress(self.db.run_label(run_id), run_id, False, "Cancelled by operator")
        raise JobCancelled("Cancelled by operator")

    def _stop_at_deadline(self, run_id: str) -> None:
        """Past its production deadline at a stage boundary: a run still being made stops as timed_out, keeping
        every file it made; its topic goes back in the queue (unless another run of it is booked or posted: a dual
        run's Reel), its progress card says why, one Needs-you notice."""
        minutes = config.RUN_DEADLINE_MINUTES
        reason = worker_deadline.stop_reason(minutes)
        with self.db._conn() as conn:  # only from producing: a review, an upload or a cancel is never overwritten
            stopped = conn.execute("UPDATE runs SET status = 'timed_out', error = ?, updated_at = ? "
                                   "WHERE run_id = ? AND status = 'producing'",
                                   (reason + " and stopped at a stage boundary.", datetime.now(UTC).isoformat(),
                                    run_id)).rowcount
        if not stopped:
            return
        worker_deadline.mark_stopped(run_id)
        run = self.db.get_run(run_id) or {}
        log.warning("Run %s %s; stopped at a stage boundary, files kept.", run_id, reason.lower())
        requeued = worker_deadline.requeue_topic(self.db, run)
        label = self.db.run_label(run_id)
        self._finish_progress(label, run_id, False, reason)
        worker_deadline.notice_once(self.db, run_id, worker_deadline.deadline_notice(
            label, minutes, worker_deadline.kept_line(run_id, run), requeued=requeued), self._alert)
        raise worker_deadline.RunDeadlineExceeded(reason)

    def _progress_note(self, run_id: str, title: str, step: int, text: str) -> None:
        """A word on the progress card about the long sub-stage under way (the card went 5.6 minutes
        without a change through motion, parallax and the master render: production, 2026-10-24).
        Never fails the run."""
        if not getattr(self, "progress_msg_id", None):
            return
        try:
            self.telegram_bot.update_progress_card(self.progress_msg_id, step, 5, title, run_id, text)
        except Exception as e:
            log.debug("Progress note not shown: %s", e)

    def _compare_with_sources(self, run_id: str, title: str, payload: dict[str, Any], run_dir: Path) -> None:
        """The episode's sentences against their sources, for the review card (src/source_warn.py; off until switched
        on). While the run is still being made: a crash here is an interrupted run, resumed as after any other step.
        It never costs the run its finished video: it ends well before the supervisor would stop the worker."""
        from src import source_warn
        if not source_warn.on(self.db):
            return
        room = ((config.RUN_DEADLINE_MINUTES + config.RUN_DEADLINE_GRACE_MINUTES) * 60
                - (worker_deadline.production_seconds(run_id) or 0) - 300)
        if room < 60:
            log.warning("The sentences are not compared with their sources: the run's time is nearly over.")
            return

        def cancelled() -> bool:
            try:
                return bool(self.db.get_setting("cancel_run:" + run_id))
            except sqlite3.Error:
                return False
        self._progress_note(run_id, title, 5, "comparing its sentences with their sources")
        source_warn.look(self.db, payload, run_id, run_dir, stop=cancelled, seconds=room)

    def _hold_for_voice(self, run_id: str, tid: str, title: str, error: Exception, card: Any = None,
                        set_topic_aside: bool = True) -> dict[str, Any]:
        """A real run with no commercially licensed voice (QF-127: ElevenLabs on a paid plan, or Azure Speech on a
        declared paid tier) is held: nothing is voiced by an unlicensed voice, approved or posted, and the run
        says so once, as the Needs-you item of its own key (fail:<run>, so the progress panel's ending and this
        notice are one item). Its script and checkpoints are kept: Re-render continues once a licensed voice is back."""
        reason = str(error)
        self.db.update_run(run_id, "failed", error=f"NoLicensedVoice: {reason}")
        if set_topic_aside:
            self.topic_engine.record_status(tid, "failed", run_id=run_id)
        log.warning("Run %s held: %s", run_id, reason)
        card_shown = False
        try:   # the card first: in the clean chat its ending files the run's failure item, which the notice replaces
            if card:
                card_shown = bool(self.telegram_bot.finish_progress_card(card, title, run_id, success=False, error=reason))
        finally:   # the hold is said whether or not the card could be finished
            if config.TELEGRAM_CLEAN_CHAT or not card_shown:   # the earlier chat's failure card already says it
                actions = notifications.failure_actions(self.db, run_id)
                # UI-01h: the way back named by the button the item offers (Back to the queue when the run cannot be
                # resumed: its script is then not kept)
                again = ("Restore it, then Re-render: the script is kept."
                         if any(a.get("text") == "Re-render" for a in actions) else
                         "Restore it, then Back to the queue: the topic is made again from the start." if any(
                             a.get("text") == "Back to the queue" for a in actions) else
                         "Restore it; this run cannot be made again.")
                head, why = ("no licensed voice", "Nothing was voiced by an unlicensed voice, approved or posted: "
                             "a real run is voiced only by a commercially licensed voice (ElevenLabs on a paid "
                             "plan). " + again)
                if isinstance(error, BrokenTimingsHeld):   # the cause is the timings, not a licence (review F3)
                    head, why = "broken word timings", "Nothing was approved or posted. " + (
                        "Re-render makes a new take: the script is kept." if "Re-render" in again else
                        again.removeprefix("Restore it, then ").removeprefix("Restore it; "))
                _notice(self, f"🛑 <b>Held: {head}</b>\n\n<b>{html.escape(self.db.run_label(run_id))}</b>\n"
                              f"<blockquote expandable>{html.escape(reason[:600])}</blockquote>\n{why}",
                        group="needs", section="needs", key=f"fail:{run_id}", run=run_id, replace=True,
                        actions=actions)
            ping_healthcheck("/fail")
        return {"status": "held", "reason": "no_licensed_voice", "run_id": run_id, "topic_id": tid, "error": reason}

    def _outage_records_at_start(self, run_id: str, tid: str) -> None:
        """A run (re)starts (RC-LLMFAIL M2, S4): an outage that stopped it before no longer describes it, and the items
        of earlier runs of its topic that a provider outage stopped close (their Try again would make it twice)."""
        try:
            notifications.clear_outage(self.db, run_id)
            for item in notifications.open_items(self.db):
                key = str(item.get("dedupe_key") or "")
                older = key.removeprefix("fail:")
                if (key.startswith("fail:") and older != run_id and notifications.outage_of(self.db, older)
                        and (self.db.get_run(older) or {}).get("topic_id") == tid):
                    notifications.close_key(self.db, key)
        except Exception as e:  # noqa: BLE001 - bookkeeping never stops a run from starting
            log.warning("Could not settle earlier outage records for %s: %s", run_id, e)

    def _topic_after_failure(self, run_id: str, tid: str, error: BaseException) -> str:
        """Where a failed run leaves its topic; returns what was unavailable when a provider outage stopped it, or "".
        A content failure sets the topic aside ('failed'). An outage keeps it 'queued', the status the run took it
        from, whatever it was published before (M1: never 'published', never a publish counted). When the run's work
        is worth keeping the topic waits for Try again (Re-render) on this run, never made twice (M3). The
        OUTAGE_STOP_CAP-th outage stop in a row sets it aside with the reason (M4)."""
        outage = self._outage_stopped(run_id, error)
        try:
            return self._topic_left(run_id, tid, outage)
        finally:
            try:   # rc98: whether and when the bot tries it again, before the failure is said
                if autopilot.active(self.db):
                    recovery.note(self.db, run_id)
            except Exception as e:  # noqa: BLE001 - noted by the daemon's next look (recovery.sweep)
                log.warning("What becomes of %s was not noted: %s", tid, e)

    def _topic_left(self, run_id: str, tid: str, outage: str) -> str:
        try:
            step = json.loads(self.db.get_setting("active_progress") or "{}")
            step = step.get("step") if isinstance(step, dict) and step.get("run_id") == run_id else None
        except (TypeError, ValueError):
            step = None
        if not outage:   # a content failure sets the topic aside; it does not end an outage count (L4)
            self.topic_engine.record_status(tid, "failed", run_id=run_id)
            return ""
        if notifications.count_outage_stop(self.db, tid, run_id, step):
            log.warning("Topic %s set aside: %s.", tid, notifications.OUTAGE_CAP_REASON)
            self.topic_engine.record_status(tid, "failed", run_id=run_id)
            return outage
        self.topic_engine.record_status(tid, "queued", run_id=run_id)
        from src.resume_points import worth_resuming
        run = self.db.get_run(run_id) or {}
        if run and worth_resuming(OUTPUT_DIR / run_id, run):
            notifications.hold_for_outage(self.db, tid, run_id)
        log.warning("Run %s stopped on a provider outage (%s); its topic stays in the queue.", run_id, outage)
        return outage

    def _outage_stopped(self, run_id: str, error: BaseException) -> str:
        """What was unavailable when a provider outage stopped this run ("Gemini and Claude were unavailable"), or
        "": every LLM tier quota-refused, overloaded or failing on its side (llm.ProviderUnavailable, raised or raised
        from). Recorded for the run's ending (its card, its item and Try again; notifications.note_outage) before it
        is said. A content failure (a fact check rejecting the script) is not one (L-3, U-12), and it clears an
        outage recorded for an earlier attempt of the run (M2)."""
        from src.llm import provider_outage
        outage = provider_outage(error)
        if outage is None:
            try:
                notifications.clear_outage(self.db, run_id)
            except Exception as e:  # noqa: BLE001 - the failure is still said
                log.warning("Could not clear the earlier outage record of %s: %s", run_id, e)
            return ""
        headline = outage.headline()
        try:
            notifications.note_outage(self.db, run_id, headline)
        except Exception as e:  # noqa: BLE001 - the failure is still said; only its outage wording is lost
            log.warning("Could not record the outage that stopped %s: %s", run_id, e)
        return headline

    def _failure_notice(self, run_id: str, error: BaseException, outage: str = "") -> str:
        """The failure notice sent when no progress card could say it: an outage's cause and Try again (L-3), else
        the topic set aside."""
        head = (f"❌ <b>{failed_heading(self.db, run_id)}</b>\n\n<b>{html.escape(self.db.run_label(run_id))}</b>\n"
                f"<blockquote expandable>{html.escape(str(error)[:600])}</blockquote>\n")
        if outage:
            from src.resume_points import kept_phrase, worth_resuming
            run = self.db.get_run(run_id) or {}
            late = bool(run) and worth_resuming(OUTPUT_DIR / run_id, run)
            kept = kept_phrase(OUTPUT_DIR / run_id, run) if late else ""
            return head + html.escape(notifications.outage_body(outage, late, kept,
                                                                notifications.outage_capped(self.db, run_id)))
        return head + "Nothing was posted. The topic is set aside; Queue puts it back."

    def _finish_progress(self, title: str, run_id: str, success: bool, error: str = "") -> None:
        """Ends the run's progress card and its 'in production' record (idempotent)."""
        mid, self.progress_msg_id = getattr(self, "progress_msg_id", None), None
        try:
            if success:   # before the card's finisher clears the record (rc84 item 3: it never learned)
                _record_step_lengths(self.db, run_id)
            if mid:
                self.telegram_bot.finish_progress_card(mid, title, run_id, success=success, error=error)
            active = self.db.get_active_progress() if hasattr(self.db, "get_active_progress") else None
            if active and active.get("run_id") == run_id:
                self.db.clear_active_progress()
        except Exception as e:
            log.debug("Could not finish the progress card: %s", e)

    def _collect_findings(self, run_id: str, run_dir: Path, topic_id: str, error: str | None = None,
                          outcome: str | None = None) -> None:
        """Files what this run found into the improvement ledger and finalizes its attempt, `outcome` saying how it
        ended (QF-186); never fails the run."""
        try:
            from src import improve
            run = self.db.get_run(run_id) or {}
            n = improve.collect_run(self.db, run_id, run_dir, run.get("script_payload"), topic_id=topic_id, error=error,
                                    outcome=outcome)
            from src.stage_timer import file_findings
            n += file_findings(self.db, run_id, run_dir) if run_dir else 0  # a stage over 150% of its budget
            log.info("Improvement ledger: %d finding(s) recorded for %s.", n, run_id)
        except Exception as e:
            log.warning("Could not record findings for %s: %s", run_id, e)
            return
        try:
            _raise_unsafe_approval(self, run_id)
        except Exception as e:  # noqa: BLE001 - said on the digest and History either way
            log.warning("Could not raise the unsafe approval of %s: %s", run_id, e)

    # The documentary's targets (docs/documentary-rebuild.md): what the audit ledger checks it against. Its length
    # target is config.DOC_TARGET_MINUTES (doc-adaptive: a documentary may be shorter, down to the floor, when its
    # supply is; it is noted, never failed).
    DOC_MAX_STILL_SECONDS = 12.0

    @classmethod
    def _audit_documentary(cls, seconds: float, acts: int, scenes: List[Path], durations: List[float]) -> None:
        """Notes where a documentary falls short of its targets, for the audit ledger (never fails the run)."""
        from src import improve
        from src.typography import is_video
        if seconds < config.DOC_TARGET_MINUTES * 60:
            improve.note("documentary.length", f"{seconds / 60:.1f} min; the target is "
                         f"{config.DOC_TARGET_MINUTES:g} min (mid-roll ads need 8+)", source="documentary")
        graphics = {Path(s).name for s in scenes if Path(s).stem.startswith("graphic_")}
        if len(graphics) < acts:
            improve.note("documentary.graphics", f"{len(graphics)} original graphic(s) for {acts} acts; "
                         "the target is at least one per act", source="documentary")
        static = [d for s, d in zip(scenes, durations) if not is_video(Path(s)) and d > cls.DOC_MAX_STILL_SECONDS]
        if static:
            improve.note("documentary.static_stills", f"{len(static)} still(s) held over "
                         f"{cls.DOC_MAX_STILL_SECONDS:.0f}s (longest {max(static):.0f}s)", source="documentary")

    def _await_reason(self, run_id: str, wait_seconds: int = 120, detail_seconds: Optional[int] = None) -> Dict[str, Any]:
        """After Regenerate, waits briefly for your reason chip (and words) so the new run can act on it.
        Under "Other" the words decide what is kept (revises_script), and a reason whose card asks for a note
        (improve.NOTE_ASKED) waits for it, so it waits up to detail_seconds more, ending as soon as they come or
        Done is tapped (production 2026-10-26, Roman concrete: Other at 14:22:41, the run
        began at 14:22:45, the words came at 14:22:52, and the script was kept word for word three runs in a
        row). The decided card then says what the new version keeps and redoes."""
        from src import improve
        from src.telegram_bot import REGEN_DETAIL_SECONDS
        live = self.telegram_bot.is_configured()
        deadline = time.monotonic() + (wait_seconds if live else 0)
        fb = improve.operator_feedback(self.db, run_id)
        while fb is None and time.monotonic() < deadline:
            time.sleep(3)
            fb = improve.operator_feedback(self.db, run_id)
        if improve.waiting_for_words(fb) and live:
            # Counted from the Regenerate tap, so a regeneration started long after it waits only briefly. rc85: a
            # reason whose card asks for a note ("type it now, or tap Done") waits too, until the note, Done or the
            # window's end (production rc83/rc84: Pictures started at the tap; the note 20 s later was not used).
            words_by = time.monotonic() + (reason_window(self.db, run_id, REGEN_DETAIL_SECONDS)
                                           if detail_seconds is None else detail_seconds)
            log.info("Reason %s without a note; waiting up to %.0fs for it (or Done) before starting.",
                     fb.get("reason") or "none", max(0.0, words_by - time.monotonic()))
            while improve.waiting_for_words(fb) and time.monotonic() < words_by:
                time.sleep(3)
                fb = improve.operator_feedback(self.db, run_id) or fb
        fb = dict(fb or {})
        fb["previous"] = (self.db.get_run(run_id) or {}).get("script_payload")
        fb["from_run"] = run_id  # so later steps can read details added after the run began (_feedback)
        if fb.get("reason"):
            log.info("Regenerating with your feedback: %s %s", fb["reason"], fb.get("text", ""))
        plan = regeneration_plan(fb)
        log.info("Regeneration of %s: %s", run_id, re.sub(r"<[^>]+>", "", plan))
        return fb

    def _feedback(self) -> Dict[str, Any]:
        """This regeneration's feedback as it stands now: a reason or details added (a reply to the reason
        card) after the run began still reach the steps that have not run yet."""
        fb = dict(getattr(self, "_operator_feedback", None) or {})
        if fb.get("from_run"):
            from src import improve
            from src.photo_directions import FIELD
            current = improve.operator_feedback(self.db, fb["from_run"])
            if current is not None:
                # The latest note replaces its own fields together. Preserve the run and its earlier draft.
                for name in ("text", "note", FIELD):
                    fb.pop(name, None)
                fb.update(current)
        return fb

    def _previous_run_dir(self) -> Optional[Path]:
        """The run this regeneration replaces (Regenerate from its review), or the one this run was told to
        reuse (--reuse-from), if its folder is still there."""
        previous = self._feedback().get("from_run") or getattr(self, "reuse_from", None)
        if previous and (OUTPUT_DIR / previous).is_dir():
            return OUTPUT_DIR / previous
        return None

    def _script_from_previous(self, fb: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The verified script of the run a regeneration replaces, when the review was not about the words
        (pictures, sound, cover, other): the script-stage payload as it was saved, guardrail passed. None
        when the reason concerns the script, there is no previous run, or its saved script did not pass."""
        from src.script_library import reuses
        reason = fb.get("reason")
        if not reuses("script") or revises_script(fb):
            return None
        if fb.get("from_run"):
            if not reason or reason in SCRIPT_REASONS:
                return None
        elif not getattr(self, "reuse_from", None):  # --reuse-from: the script that run passed, as it was
            return None
        previous = self._previous_run_dir()
        if previous is None:
            return None
        try:
            saved = json.loads((previous / "verified_script.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not (isinstance(saved, dict) and saved.get("guardrail_passed") and saved.get("narration_script")):
            return None
        if not PipelineCoordinator._passes_today(saved, previous.name):
            return None
        from src import topic_updates
        if topic_updates.script_outdated(self.db, previous.name):   # rc103: its facts are the ones of before
            log.info("Script of %s not kept: the topic's record was changed since.", previous.name)
            return None
        # review F3: a landmark the previous run's video check found misread stays excluded for this script's fact
        from src import graphic_repair
        graphic_repair.restore_exclusions(saved, previous)
        return saved

    def _with_operator_copy(self, topic: dict[str, Any], run_id: str, script: dict[str, Any]) -> dict[str, Any]:
        """A kept script with the text the operator corrected on the review it comes from (src/operator_copy.py), the
        changed sentences fact-checked again. Refused beside this script, a correction is left out and the card says so.
        While no checker answers, the script goes on with it, unchecked: its final fact check then stops the run, which
        can be resumed (_script_for_voice)."""
        from src import operator_copy
        from src.llm import ProviderUnavailable
        corrected = operator_copy.put_in(self.db, run_id, script)
        if corrected is script:
            return script
        try:
            self._verify_final_copy(corrected, topic, approved=script)
        except ProviderUnavailable as e:
            log.warning("The operator's corrected text of %s is not checked yet: %s", run_id, e)
        except ValueError as e:
            log.warning("The operator's corrected text is not kept in %s: %s", run_id, e)
            operator_copy.lose(self.db, run_id, script, operator_copy.REFUSED)
            return script
        return corrected

    @staticmethod
    def _passes_today(saved: Dict[str, Any], origin: str) -> bool:
        """A kept script must pass today's checks, not only those it passed when written (2026-10-25: a kept
        script carried the repeated "By one estimate" past the check added after it was written)."""
        from src.models import ScriptPackage
        from src.script_engine import normalize_saved, spoken_length_problems, validate_structure
        try:
            # Today's copy rules by what they remove first (review REL-BAIT F3: a share line written before the
            # ruling of 2026-12-05 is dropped, not a reason to pay for the script again); the caller's dict is updated
            saved.update(normalize_saved(saved))
            # The spoken length too, at the voice's current measured pace: a script whose take ran over is
            # shortened rather than voiced again unchanged (2026-10-25).
            kept_pkg = ScriptPackage.model_validate(saved)
            problems = validate_structure(kept_pkg) or spoken_length_problems(kept_pkg)
        except Exception as e:
            problems = [f"the saved script no longer reads as a script package ({type(e).__name__})"]
        if problems:
            log.info("Script of %s not kept: it fails today's checks (%s).", origin, problems[0][:160])
            return False
        return True

    def _script_from_library(self, topic: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The script shipped in the script library for this topic, when it was checked against this very fact
        sheet and passes today's checks (development's step 1, not paid for again: operator, 2026-10-27)."""
        from src import script_library
        saved = script_library.kept_script(topic["id"], fact_sheet_path(topic["id"]))
        if saved is None:
            return None
        from src.models import ScriptPackage
        from src.script_engine import normalize_saved, validate_structure
        try:
            saved = normalize_saved(saved)   # today's copy rules by what they remove first (review REL-BAIT F3)
            problems = validate_structure(ScriptPackage.model_validate(saved))
        except Exception as e:
            problems = [f"it no longer reads as a script package ({type(e).__name__})"]
        from src import fact_sheet
        sheet = fact_sheet.load(topic["id"], max_age_days=3650)
        judged = fact_sheet.on_subject(sheet, topic) if sheet else None
        if sheet and judged is None:   # L2: its sheet is about something else; the writer's path researches it again
            problems = [f"its fact sheet is not about the topic's subject "
                        f"({fact_sheet.topic_subject.off_subject(sheet, topic, fact_sheet.MIN_VERIFIED_FACTS)})"]
        if problems:
            log.info("Library script for %s not used: it fails today's checks (%s).", topic["id"], problems[0][:160])
            return None
        # Too long for this environment's narrator (production's ElevenLabs reads slower than development's
        # measurement: three library scripts ran 51.8-53.7 s for a 51.5 s limit, 2026-10-27): the caller shortens
        # it to the measured word count and fact-checks the revision, instead of paying for a new script.
        saved["_too_long_here"] = self._spoken_length_now(saved)
        # QF-14: a hook fault blocks. A library script written before the rule gets the one opening edit, fact-checked
        # again as any revision is, the same way (all four shipped entries open on 17-26 words, 2026-11-10).
        # QF-15: so does a payoff fault, in the same one edit (no shipped entry has a payoff_sentence).
        # QF-16: and a hedge in the opening, payoff or loop, read against the topic's own sheet.
        from src.script_engine import (
            hedge_problems,
            hook_problems,
            opening_edit_findings,
            payoff_problems,
        )
        hook = (hook_problems(saved.get("narration_script") or "")
                + payoff_problems(saved.get("narration_script") or "", saved.get("payoff_sentence") or "")
                + hedge_problems(saved.get("narration_script") or "", sheet))
        saved["_weak_hook_here"] = opening_edit_findings(hook) if hook else ""
        # L2: a claim traced to a fact left out for this run (about something else than the subject) is replaced
        # from the facts that remain, in the same one revision, fact-checked again (never a new script)
        saved["_off_subject_here"] = library_off_subject_findings(saved, sheet, judged) if judged else ""
        return saved

    def _library_payload(self, topic, run_id, run_dir, dry_run, library: Dict[str, Any]) -> Dict[str, Any]:
        """The library script as this run's script: as it is when it fits this narrator and passes the hook rule, else
        shortened to the measured word count and/or given the opening edit, and fact-checked again, as any revision
        is (never thrown away for a new one)."""
        too_long = library.pop("_too_long_here", "")
        weak_hook = library.pop("_weak_hook_here", "")
        off_subject = library.pop("_off_subject_here", "")
        source = (library.get("from_library") or {}).get("run_id", "another environment")
        if too_long or weak_hook or off_subject:
            notes = " ".join(n for n in (too_long, weak_hook, off_subject) if n)
            log.info("Library script (from %s) is edited before use (too long for this voice: %s; hook fault: %s; "
                     "claims on facts left out: %s): %s", source, bool(too_long), bool(weak_hook), bool(off_subject),
                     notes[:160])
            return self._write_and_check_script(topic, run_id, run_dir, dry_run, initial_payload=library, initial_notes=notes)
        log.info("Script taken from the script library (checked against this same fact sheet, from %s).", source)
        return library

    BED_FILES = ("ambient_bed.wav", "ambient_bed.wav.rights.json", "music_selection.json", "sound_plan.json")

    def _seed_bed_from_previous(self, run_dir: Path, vo_path: Path) -> None:
        """A regeneration whose voiceover was carried over keeps the music bed made for it too (2 min 48 s
        to make again, 2026-10-24), unless the review was about the sound. The bed's checkpoint record is
        carried with it; the stage's own check then decides whether it is still good."""
        from src.script_library import reuses
        previous = self._previous_run_dir()
        if (previous is None or not reuses("music") or (run_dir / "ambient_bed.wav").exists()
                or self._feedback().get("reason") == "sound"):
            return
        from src.checkpoints import Checkpoints
        from src.credits import sha256_file
        try:
            from src.audio_engine import voiceover_file
            same_voice = vo_path.is_file() and sha256_file(vo_path) == sha256_file(voiceover_file(previous))
            record = Checkpoints(previous).read().get("bed") or {}
        except OSError:
            return
        if not same_voice or not record.get("inputs") or not all((previous / n).is_file() for n in self.BED_FILES):
            return
        try:
            from src.audio_provenance import rebind_rights
            for n in self.BED_FILES:
                shutil.copy2(previous / n, run_dir / n)
            rebind_rights(run_dir / "ambient_bed.wav")  # before adopt: the checkpoint records the rebound file
            Checkpoints(run_dir).adopt("bed", record["inputs"], [run_dir / n for n in self.BED_FILES])
        except (OSError, ValueError) as e:
            log.warning("Could not carry the music bed over from %s: %s", previous.name, e)
            return
        log.info("Music bed carried over from %s: made for this same voiceover.", previous.name)

    def _previous_motion_dirs(self) -> List[Path]:
        from src.script_library import reuses
        previous = self._previous_run_dir()
        return [previous / "motion"] if previous and reuses("clips") and (previous / "motion").is_dir() else []

    def _seed_voice_from_previous(self, run_dir: Path, narration: str, wanted: Optional[str] = None) -> None:
        """A regeneration for pictures, sound or a cover keeps the narration: the previous run's voiceover,
        its timing, provider record and checkpoint are copied in, so the voice stage reuses it instead of
        paying for it again (a Regenerate made a new run folder and re-voiced the same words, 2026-10-24).
        Whether a copied voice may be used is still the voice stage's rule (a test voice never goes live);
        `wanted` is the provider this run would use first, and a voice from another one is not carried. A review
        whose reason is the voice is never carried: it is voiced again (U-27, operator ruling 2026-12-08)."""
        from src.script_library import reuses
        previous = self._previous_run_dir()
        from src.audio_engine import rights_file, voiceover_file
        if (previous is None or not reuses("voice") or voiceover_file(run_dir).exists()
                or self._feedback().get("reason") == "voice"):
            return
        from src.checkpoints import Checkpoints
        try:
            meta = json.loads((previous / "script_metadata.json").read_text(encoding="utf-8"))
            record = Checkpoints(previous).read().get("voice") or {}
        except (OSError, ValueError):
            return
        take = voiceover_file(previous).name  # the WAV, or a take made before QF-08 (MP3)
        names = [take, "words.json", "voice.json"]
        if meta.get("narration_script") != narration or not record.get("inputs") or not all((previous / n).is_file() for n in names):
            return
        try:
            made_by = (json.loads((previous / "voice.json").read_text(encoding="utf-8")) or {}).get("provider")
        except (OSError, ValueError):
            made_by = None
        if wanted and made_by and made_by != wanted:
            log.info("Voiceover not carried over from %s: it was made by %s and this run uses %s.", previous.name, made_by, wanted)
            return
        for extra in (rights_file(take).name,):
            if (previous / extra).is_file():
                names.append(extra)
        try:
            from src.audio_provenance import rebind_rights
            for n in names:
                shutil.copy2(previous / n, run_dir / n)
            rebind_rights(run_dir / take)  # its rights record named the previous run's folder
            Checkpoints(run_dir).adopt("voice", record["inputs"], [run_dir / n for n in names[:3]])
        except (OSError, ValueError) as e:
            log.warning("Could not carry the voiceover over from %s: %s", previous.name, e)
            return
        log.info("Voiceover carried over from %s: the same narration, already made.", previous.name)

    def _previous_tracks(self, fb: Dict[str, Any]) -> List[str]:
        """The library files the run sent back for its music used, so its regeneration picks others."""
        if fb.get("reason") != "sound" or not fb.get("from_run"):
            return []
        try:
            chosen = json.loads((OUTPUT_DIR / fb["from_run"] / "music_selection.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [t.get("file") for t in chosen.get("tracks") or [] if t.get("file")] or ([chosen["file"]] if chosen.get("file") else [])

    @staticmethod
    def _own_music(run_dir: Path) -> dict[str, Any] | None:
        """The music this run already has, when its script had one line reworded after it (line_rewording.TAKEN): the
        bed is made again for the new take from it, and no second score is bought, nor on a resume. {} when it
        cannot be read; None for any other run."""
        from src import line_rewording
        if line_rewording.read(run_dir).get("outcome") != line_rewording.TAKEN:
            return None
        try:
            chosen = json.loads((run_dir / "music_selection.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return chosen if isinstance(chosen, dict) else {}

    def _previous_music(self, fb: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """A regeneration not about the sound: the music selection of the run it replaces ({} when unreadable), so its
        Eleven Music score is reused and no new one is bought (QF-33 round 3). None for a new run and for
        Regenerate > Music / sound, which may make a new score."""
        if not fb.get("from_run") or fb.get("reason") == "sound":
            return None
        try:
            chosen = json.loads((OUTPUT_DIR / fb["from_run"] / "music_selection.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return chosen if isinstance(chosen, dict) else {}

    def produce_deep_dive(
        self,
        topic: Dict[str, Any],
        parent_run_id: Optional[str] = None,
        auto_approve: bool = False,
        dry_run: bool = False,
        run_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Produces a 16:9 widescreen broadcast documentary (4:00-12:00 by default) according to the 5 pillars:
        - Its length set by its supply (doc-S2, doc-adaptive: src/documentary_length.py): the deep fact sheet's facts
          and the approved pictures (and approved archive film, once the 16:9 cut shows it); under the floor
          (DOC_FLOOR_MINUTES) the topic stays Reel-only, and under the target (DOC_TARGET_MINUTES) the progress card
          says what would reach it
        - Act-by-act chunked fact verification (3-8 acts by length, outlined first, each act checked and rewritten on
          its own)
        - Sidechain audio ducking with multi-movement score
        - 16:9 aspect-aware compositing (blurred backdrops for vertical/square photos)
        - The production encoder on every machine (libx264, QF-134)
        - Child run persistence in DB with fault isolation
        """
        tid = topic["id"]
        if not config.documentary_enabled():  # the last line of defence for any caller outside run_cycle
            log.info("Documentary for '%s' not made: %s", tid, DOCUMENTARY_PAUSED)
            return {"status": "paused", "topic_id": tid, "parent_run_id": parent_run_id,
                    "reason": DOCUMENTARY_PAUSED}
        if not run_id:
            ts = int(time.time())
            run_id = f"run_{tid}_{ts}_long"
        run_dir = OUTPUT_DIR / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        from src import topic_updates
        from src.publication_lock import publication_lock
        with publication_lock(self.db.db_path, "topic-images:" + tid):
            if not self.db.get_run(run_id):
                self.db.create_run(run_id, tid, parent_run_id=parent_run_id, content_format=config.LONG_RUN)
                self.db.set_setting("run_mode:" + run_id, "dry_run" if dry_run else "live")
            claim_run(self.db, run_id)  # released once its review is settled (_review_documentary)
            topic = topic_updates.as_claimed(self.db, topic)
            topic_updates.kept_record(self.db, run_id, topic)
        _begin_audit(self.db, run_id)   # QF-186: finalized by run and attempt (finish(), and again once reviewed)
        log.info("Starting Deep-Dive Documentary run %s for topic '%s'", run_id, topic["title"])
        # The documentary has its own progress card, like the Reel: without one it ran (and failed) unseen.
        card_title = f"{topic['title']} · 16:9 documentary"
        card = None
        try:
            card = self.telegram_bot.send_progress_card(run_id, card_title)
        except Exception:
            pass

        def step(n: int, details: str) -> None:
            if card:
                try:
                    self.telegram_bot.update_progress_card(card, n, 5, card_title, run_id, details)
                except Exception:
                    pass

        def finish(success: bool, error: str = "", alert: bool = True, outcome: str | None = None) -> None:
            # The documentary files its findings like a Reel (it never did, so the audit never saw it).
            self._collect_findings(run_id, run_dir, tid, error=None if success else error,
                                   outcome=outcome or ("finished" if success else "failed"))
            shown = False
            if success:   # its own step lengths, before the card's finisher clears the record (rc84 item 3)
                _record_step_lengths(self.db, run_id)
            if card:
                try:
                    shown = bool(self.telegram_bot.finish_progress_card(card, card_title, run_id, success=success, error=error))
                except Exception as e:
                    log.debug("Could not finish the documentary progress card: %s", e)
            if not success and not shown and alert:  # no card to turn into the failure card: say so in a message
                from src.control import short_reason
                try:
                    _notice(self, f"❌ <b>Documentary failed:</b> {html.escape(card_title)}\n\n"
                                f"{html.escape(short_reason(error, 600))}\n\nNothing was posted.", section="needs", key=f"fail:{run_id}", run=run_id,
                                 actions=notifications.failure_actions(self.db, run_id))
                except Exception:
                    pass

        with run_context(run_id):
            try:
                self._check_cancel(run_id)
                # 1. Visual assets
                self._screen_photos(topic)
                scene_media = self.visual_engine.get_scene_sequence(topic)
                hero_img = self.visual_engine.hero_image(scene_media, avoid=self._photo_in_use(run_id))
                log.info("Deep-Dive scene media: %d items.", len(scene_media))

                # doc-S2: the length the topic's supply sets (its deep fact sheet's facts, its approved pictures and the
                # graphics the planner places), before a word is written; under the floor the topic stays Reel-only
                from src.scene_planner import MAX_GRAPHICS
                from src.fact_sheet import current_path as sheet_path
                length = self.script_engine.documentary_length(topic, photos=len(scene_media), graphics=MAX_GRAPHICS,
                                                               footage=footage.approved_seconds(tid))
                if not length.documentary:
                    note = length.reel_only_note()
                    log.info("Documentary for '%s' not made: %s", tid, note)
                    step(1, note)
                    self.db.update_run(run_id, "failed", error=note)
                    finish(False, note, outcome="reel_only")
                    return {"run_id": run_id, "parent_run_id": parent_run_id, "topic_id": tid, "status": "reel_only",
                            "reason": note}
                step(1, f"Writing the documentary: {length.status()}")

                from src.checkpoints import Checkpoints, file_inputs, topic_inputs, cached_artifacts
                from src.models import DeepDivePackage
                checkpoints = Checkpoints(run_dir)
                script_inputs = {"topic": topic_inputs(topic), "length": length.words,
                                 "research_and_rules": file_inputs([
                                     fact_sheet_path(tid), sheet_path(tid, deep=True), Path("src/script_engine.py"),
                                     Path("src/trace_check.py"), Path("src/unit_trace.py"),
                                     Path("src/sentence_ends.py"), Path("src/line_policy.py"),
                                     Path("src/documentary_length.py")])}
                package_path = run_dir / "verified_deep_dive.json"
                if checkpoints.reusable("deep_script", script_inputs):
                    deep_dive_pkg = DeepDivePackage.model_validate_json(package_path.read_text(encoding="utf-8"))
                    passed, act_issues = True, []
                else:
                    # Like the Reel, a rejected draft is rewritten with the checker's findings (up to 3 drafts);
                    # one shot failed Richat on a single untraced place name after 10 minutes of writing.
                    feedback = ""
                    kept = None   # FX-TYPE S7: the last passed draft whose only problem is a chapter last resort
                    for draft in range(1, 4):
                        self._check_cancel(run_id)
                        deep_dive_pkg = self.script_engine.generate_deep_dive(topic, feedback=feedback)
                        passed, act_issues = self.script_engine.verify_deep_dive_act_by_act(deep_dive_pkg, topic)
                        log.info("Deep-dive draft %d: %s", draft, "all acts trace to the fact sheet" if passed
                                 else f"REJECTED ({len(act_issues)} finding(s))")
                        # Cycle 0 round 8 (lander ruling): the title is the documentary's cover copy
                        # (documentary_cover); one the YouTube thumbnail or the Reel cover cannot set at its floors
                        # (the renderers' own rule, src/cover_fit.py) goes back in this retry for a shorter title,
                        # never refused after the render; past the last draft it renders and a refusal holds the run
                        # on the review card
                        # SYS-R8-3: the copy the thumbnail render sets (visual_engine.youtube_cover_copy: each
                        # figure in the narration's unit), so the check and the render never read different words
                        # Lane B cycle 1: and with the render's own inputs (the graphics data the badge is read
                        # from, the hero), so the check never passes a title the thumbnail render refuses
                        from src import cover_fit
                        from src.visual_engine import youtube_cover_copy
                        fit = []
                        if passed:
                            fit_ctx = {"topic_id": tid, "title": deep_dive_pkg.title,
                                       "youtube_title": getattr(deep_dive_pkg, "youtube_title", "") or "",
                                       "narration_script": " ".join(a.narration_text for a in deep_dive_pkg.acts)}
                            self._inherit_graphics_data(tid, parent_run_id, fit_ctx)
                            fit_ctx["thumbnail"] = documentary_cover(
                                deep_dive_pkg.title, payload=fit_ctx, hero=hero_img)
                            # lane B cycle 3 follow-up: the signed short YouTube headline, gated as the cover's
                            # lines; it sets the thumbnail first, so a title that only the thumbnail refuses is no
                            # longer sent back
                            fit_ctx["thumbnail"], yt_problems = signed_youtube_headline(
                                getattr(deep_dive_pkg, "youtube_headline", None), fit_ctx["thumbnail"],
                                fit_ctx, hero_img, getattr(self.script_engine, "deep_sheet", lambda _t: None)(topic))
                            # lane B cycle 3: the Reel cover on the title's lines, the YouTube thumbnail on its
                            # ranked headline chain (any signed line that sets), so only a chain that fails whole
                            # costs a retry
                            fit = (cover_fit.fit_problems(youtube_cover_copy(fit_ctx), fit_ctx["youtube_title"],
                                                          youtube=False, payload=fit_ctx, hero=hero_img)
                                   + cover_fit.youtube_chain_problems(fit_ctx, hero_img))
                            if yt_problems and fit:
                                fit += yt_problems
                        # FX-TYPE S7: a chapter title whose card sets it only with its recorded last resort
                        # (a row ending on a conjunction) goes back in the same retry for a retitle
                        # (design_cards' own rule); past the last draft the card draws the recorded last resort
                        # as before
                        from src.design_cards import chapter_fit_problems
                        chapters = chapter_fit_problems([a.act_title for a in deep_dive_pkg.acts]) if passed else []
                        if (fit or chapters) and draft < 3:
                            if chapters and not fit:
                                kept = (deep_dive_pkg, act_issues)
                            feedback = ""
                            if fit:
                                log.warning(
                                    "Deep-dive draft %d: the title does not set on its covers (%s)", draft, fit)
                                feedback = (
                                    "The title is the cover's headline and does not set on the YouTube thumbnail "
                                    "or the Reel cover at its size floor; write a shorter title (fewer, shorter "
                                    "words, each half a whole phrase), stating only what the fact sheet says:\n"
                                    + "\n".join(f"- {p}" for p in fit))
                            if chapters:
                                log.warning("Deep-dive draft %d: a chapter title sets only with a last resort (%s)",
                                            draft, chapters)
                                feedback += ("\n\n" if feedback else "") + (
                                    "A chapter title is drawn on its chapter card and sets there only with a row "
                                    "ending on a conjunction; retitle each act named below (fewer or shorter words), "
                                    "stating only what the fact sheet says:\n" + "\n".join(f"- {p}" for p in chapters))
                            continue
                        if passed:
                            break
                        feedback = ("The fact checker rejected these sentences; remove or reword each so it states only "
                                    "what the fact sheet says:\n" + "\n".join(f"- {i}" for i in act_issues))
                    if not passed and kept is not None:
                        # a chapter's recorded last resort is drawable: it never costs a run that had a
                        # verified script
                        log.warning("Deep-dive: no later draft passed; using the verified draft whose chapter title "
                                    "sets only with its recorded last resort")
                        (deep_dive_pkg, act_issues), passed = kept, True
                    if passed:
                        package_path.write_text(deep_dive_pkg.model_dump_json(indent=2), encoding="utf-8")
                        checkpoints.complete("deep_script", script_inputs, [package_path])
                if act_issues:
                    log.warning("Act-by-act verification notes: %s", act_issues)

                full_script_text = deep_dive_pkg.full_narration
                raw_narration = " ".join([act.narration_text for act in deep_dive_pkg.acts])

                if not passed:
                    raise ValueError("Deep-dive fact verification failed: " + "; ".join(act_issues or []))
                step(1, f"Documentary script verified ({len(deep_dive_pkg.acts)} acts)")
                # Cover copy is the fact-checked title only; the eyebrow and tagline assert nothing.
                fit_ctx = {"topic_id": tid, "title": deep_dive_pkg.title,
                           "youtube_title": getattr(deep_dive_pkg, "youtube_title", "") or "", "narration_script": raw_narration}
                self._inherit_graphics_data(tid, parent_run_id, fit_ctx)
                thumbnail_copy = documentary_cover(deep_dive_pkg.title, payload=fit_ctx, hero=hero_img)
                thumbnail_copy, yt_problems = signed_youtube_headline(
                    getattr(deep_dive_pkg, "youtube_headline", None), thumbnail_copy, fit_ctx, hero_img,
                    getattr(self.script_engine, "deep_sheet", lambda _t: None)(topic))
                if yt_problems:
                    log.warning("Deep dive: the YouTube headline is left out (the title's lines set the thumbnail): %s",
                                "; ".join(yt_problems))

                payload = {
                    "topic_id": tid,
                    "topic_origin_note": topic_origin_note(topic),
                    "title": deep_dive_pkg.title,
                    "youtube_title": deep_dive_pkg.youtube_title,
                    "hook": deep_dive_pkg.acts[0].narration_text[:120],
                    "narration_script": raw_narration,
                    "full_act_script": full_script_text,
                    "caption": f"{deep_dive_pkg.title}\n\n" + deep_dive_pkg.description,
                    "description": deep_dive_pkg.description,
                    "tags": deep_dive_pkg.tags,
                    "closing_debate_question": deep_dive_pkg.closing_debate_question,
                    # The closing question only: a fixed tail ("ancient megastructures") was wrong for most topics.
                    "first_comment": deep_dive_pkg.closing_debate_question,
                    "location": topic.get("location") or {},
                    "acts": [act.model_dump() for act in deep_dive_pkg.acts],
                    "thumbnail": thumbnail_copy,
                    "guardrail_passed": bool(passed),
                    "verification_issues": act_issues or [],
                    "origin": "deep_dive_engine",
                    "delivery_profile": "deep_dive_16x9",
                }
                from src import claude_first
                if claude_first.on():   # nobody recorded (a package kept from before) counts as Claude
                    wrote = getattr(self.script_engine, "deep_writers", lambda *_: [])(tid, deep_dive_pkg.acts)
                    payload["llm_models"] = {"writer": wrote, "order": claude_first.ENGINE}
                from src.atomic_files import write_json
                write_json(run_dir / "script_metadata.json", payload)
                self.db.update_run(run_id, "producing", script_payload=payload)

                # Each authored chapter title receives its own signed fact gate before voice spending, against the
                # sheet the acts were verified on (doc-S2: the deep sheet, fact_sheet.path_for(deep=True), where
                # script_engine.deep_sheet keeps it). No acts, or no sheet: no chapter cards, as before QF-25.
                from src import card_composition
                chapter_sheet = card_composition.check_chapter_fields(
                    payload, sheet_path(tid, deep=True), run_dir / "card-fact-sheet.json")
                if chapter_sheet is not None:
                    payload["design_card_sheet"] = str(chapter_sheet)

                # 3. Audio generation
                from src.audio_engine import VOICEOVER_FILE, rights_file, voiceover_file
                vo_path = voiceover_file(run_dir)
                words_path = run_dir / "words.json"
                voice_inputs = self.voice_inputs(raw_narration, dry_run)
                licensed_req, allow_paid = voice_inputs["licensed_only"], voice_inputs["allow_paid"]
                kept_take = checkpoints.reusable("deep_voice", voice_inputs)
                if kept_take and licensed_req:
                    # QF-127: a real run keeps a take only if the licence table licenses it
                    try:
                        kept_rights = json.loads(rights_file(vo_path).read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        kept_rights = {}
                    kept_take = voice_licence.record_licensed(kept_rights)
                if kept_take:
                    words = json.loads(words_path.read_text(encoding="utf-8"))
                    vo_dur = self.audio_engine.get_duration(vo_path)
                    log.info(
                        "Deep-Dive Voiceover: reusing existing audio (%.2fs, %d words timed)", vo_dur, len(words))
                else:
                    self._check_cancel(run_id)
                    vo_path = run_dir / VOICEOVER_FILE  # a new take is always the WAV (QF-08)
                    self.audio_engine.timing_retries = 0   # one timing retry per voice stage (rc-wordtiming F7)
                    with stage_context("voice"):
                        words = self.audio_engine.generate_narration(
                            raw_narration, vo_path, licensed_only=licensed_req, allow_paid=allow_paid
                        )
                    words_path.write_text(json.dumps(words), encoding="utf-8")
                    vo_dur = self.audio_engine.get_duration(vo_path)
                    log.info("Deep-Dive Voiceover: %.2fs (%d words timed)", vo_dur, len(words))
                    from src.audio_provenance import record_voice
                    record_voice(
                        vo_path, self.audio_engine.last_provider, self.audio_engine.last_licensed,
                        raw_narration, tier=getattr(self.audio_engine, "last_tier", None),
                        plan_status=getattr(self.audio_engine, "last_plan_status", None))
                    checkpoints.complete("deep_voice", voice_inputs,
                                         [vo_path, words_path, rights_file(vo_path)])

                step(2, f"Voiceover mastered ({vo_dur:.0f}s)")
                # Compute precise chapter timestamps for description, metadata, and cinematic act-transition cues
                chapters, chapter_text, cue_timestamps = compute_act_chapters(
                    card_composition.chapter_acts(deep_dive_pkg.acts, chapter_sheet), words, vo_dur)
                payload["chapters"] = chapters
                description = card_composition.public_description(deep_dive_pkg.description, deep_dive_pkg.acts,
                                                                  chapter_sheet)
                payload["description"] = f"{description}\n\n{chapter_text}"
                payload["caption"] = f"{deep_dive_pkg.title}\n\n{description}\n\n{chapter_text}"
                (run_dir / "script_metadata.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
                self.db.update_run(run_id, "producing", script_payload=payload)

                self._check_cancel(run_id)
                bed_path = run_dir / "ambient_bed.wav"
                from src.music import load_library, MUSIC_DIR
                from src.config import MUSIC_PREFER
                library_tracks = load_library()
                from src.audio_provenance import audio_source_inputs
                # The same complete chapter intervals drive picture cuts and their sound cues.
                card_chapters = card_composition.gated_chapters(chapters, chapter_sheet)
                cuts = card_composition.chapter_cuts(documentary_cuts(words, vo_dur), card_chapters, words, vo_dur)
                doc_scene_cuts = caption_cut_times([c["end"] - c["start"] for c in cuts])
                bed_inputs = {"voice_and_rules": file_inputs([vo_path, words_path, Path("src/audio_engine.py"),
                                                              Path("src/sound_plan.py"), Path("src/music.py")]),
                              "cues": cue_timestamps, "scene_cuts": doc_scene_cuts, "music_preference": MUSIC_PREFER,
                              "selected_sources": audio_source_inputs(bed_path),
                              "library": [{k: v for k, v in t.items() if k != "uses"} for t in library_tracks],
                              "library_files": file_inputs([MUSIC_DIR / t["file"] for t in library_tracks])}
                doc_music_path = run_dir / "music_selection.json"
                if not checkpoints.reusable("deep_bed", bed_inputs):
                    # Background score with broadcast sidechain ducking and act-boundary risers. The sound plan comes
                    # first: its dominant mood chooses the music (QF-84; never a default mood).
                    from src import sound_plan as sound_plan_mod
                    with stage_context("media"):
                        plan, mood_record = sound_plan_mod.plan_and_mood(words, topic.get("title", ""))
                        (run_dir / "sound_plan.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")
                        music = music_for(
                            dict(payload, topic_id=topic.get("id")),
                            vo_dur + 0.5,
                            run_dir,
                            self.audio_engine.voice_quota(),
                            is_documentary=True,
                            mood_record=mood_record,
                            published=self.db.music_published_uses(),
                            dry_run=dry_run, previous=self._previous_music(self._feedback()))
                    payload["music_note"] = music_note(music)
                    self.db.record_music_selection(run_id, music_selection_rows(music))
                    if music.get("credit"):
                        payload["music_credit"] = music["credit"]
                        payload["description"] += f"\n\n{music['credit']}"
                        payload["caption"] += f"\n\n{music['credit']}"
                        (run_dir / "script_metadata.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
                    self.audio_engine.generate_ambient_bed(
                        vo_dur + 0.5, bed_path, words=words,
                        music_path=music.get("path"), music_paths=music.get("paths"),
                        cue_timestamps=cue_timestamps, sound_plan=plan, scene_cuts=doc_scene_cuts
                    )
                    from src.audio_provenance import record_bed
                    record_bed(bed_path, music, sfx=self.audio_engine.last_sfx_sources,
                               endings=self.audio_engine.last_music_endings)
                    # Kept with the bed, so a resumed documentary restores its music line (a held one too) (QF-84)
                    doc_music_path.write_text(json.dumps(music, default=str, indent=2), encoding="utf-8")
                    bed_inputs["selected_sources"] = audio_source_inputs(bed_path)
                    checkpoints.complete(
                        "deep_bed", bed_inputs,
                        [bed_path, bed_path.with_suffix(".wav.rights.json"), doc_music_path])
                else:
                    try:
                        music = json.loads(doc_music_path.read_text(encoding="utf-8"))
                        payload["music_note"] = music_note(music)
                        self.db.record_music_selection(run_id, music_selection_rows(music))
                    except (OSError, ValueError) as e:   # a bed made before QF-84 kept no selection
                        log.warning("Documentary music selection unreadable (%s); its music line is not shown.", e)
                    rights = json.loads(bed_path.with_suffix(".wav.rights.json").read_text(encoding="utf-8"))
                    attribution = rights.get("required_attribution", "")
                    if attribution and attribution not in payload["caption"]:
                        payload["caption"] += "\n\n" + attribution
                        payload["description"] += "\n\n" + attribution

                self._check_cancel(run_id)
                step(3, "Preparing 16:9 scenes, graphics & music")
                # 4. Visual preparation & compositing
                scene_media, _ = ensure_all(scene_media)
                scene_media = colour_balance.balance_all(scene_media)   # a gentle cast and exposure balance
                hero_img = prepared_still(hero_img)

                # Inherit or load verified graphics data into payload
                self._inherit_graphics_data(tid, parent_run_id, payload)

                # Generate original channel graphics concurrently (map, cross-section, numbers, callouts, then/now)
                graphics_dir = run_dir / "graphics"
                graphics_dir.mkdir(parents=True, exist_ok=True)
                t_graphics = time.perf_counter()
                # QF-23: this render's holds only (a resumed run's old payload had some)
                payload.pop("layout_holds", None)
                payload.pop("figure_hedges", None)  # lane B c3c: likewise, the figures drawn with their hedge
                with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                    from src import art_direction
                    doc_art = art_direction.record(run_dir, hero_img)
                    payload["art_direction"] = doc_art
                    # the documentary master grades its photos at bias 0 (compose_deep_dive), so do the
                    # graphics' photos
                    from src.font_engine import on_surface
                    with stage_context("media"):
                        fut_graphics = submit_with_context(
                            pool, graphics.make_all, payload, topic, graphics_dir, photo=hero_img,
                            width=1920, height=1080, palette=doc_art, grade_bias=0.0, words=words,
                        )
                        # each glyph event names what it was drawn on (QF-94)
                        fut_callouts = submit_with_context(
                            pool, on_surface, "photo callouts", callouts.make, payload, topic, scene_media,
                            graphics_dir, width=1920, height=1080, words=words,
                            auto_approve=auto_approve, grade_bias=0.0,
                        )
                        fut_then_now = submit_with_context(
                            pool, on_surface, "graphic then/now", then_now.make, topic, graphics_dir,
                            width=1920, height=1080, grade_bias=0.0,
                        )

                    own_graphics = fut_graphics.result()
                    labelled = fut_callouts.result()
                    then_clip, _ = fut_then_now.result()
                StageTimer(run_dir).record("deep_graphics", time.perf_counter() - t_graphics)

                if labelled:
                    own_graphics.append(labelled)
                if then_clip:
                    own_graphics.append(then_clip)

                # Pictures: the topic's reviewed images (each distinct file once) and the channel's own
                # graphics, matched to the narration by the scene planner, exactly as for Reels.
                import hashlib
                unique_media: List[Path] = []
                seen_hashes = set()
                for p in scene_media:
                    if p.is_file():
                        h = hashlib.sha256(p.read_bytes()).hexdigest()
                        if h not in seen_hashes:
                            seen_hashes.add(h)
                            unique_media.append(p)

                extended_scenes, durations, plan_notes = plan_scenes(
                    cuts, unique_media + own_graphics, use_storyboard=False, documentary_chapters=True)
                if card_chapters:
                    card_composition.require_chapters(extended_scenes, card_chapters)
                payload["scene_plan_note"] = degraded_note(plan_notes)
                self._audit_documentary(vo_dur, len(deep_dive_pkg.acts), extended_scenes, durations)
                log.info("Documentary timeline: %d cuts, sum=%.2fs (target=%.2fs); %s",
                         len(extended_scenes), sum(durations), vo_dur, plan_notes[:120])

                master_mp4 = run_dir / f"{tid}_documentary_16x9.mp4"
                # Thumbnails need only the hero photo and the cover copy, which nothing below changes,
                # so they are drawn while the documentary renders (one worker: the engine keeps per-call state).
                thumb_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="deep-thumbs")
                from src.font_engine import on_surface
                # Cycle 0 round 8 (ruling 6, panel MG-3): each surface is drawn and refused on its own
                # (refusal.LayoutError recorded per surface, cover_job_results), so a YouTube refusal never
                # discards a drawn Reel cover and grid
                with stage_context("media"):
                    fut_thumbs = submit_with_context(thumb_pool, cover_job, (
                        ("cover", lambda: on_surface("cover", self.visual_engine.generate_thumbnails, hero_img,
                                                     payload, run_dir, variants=False)),
                        ("YouTube thumbnail", lambda: on_surface(
                            "YouTube thumbnail", self.visual_engine.generate_youtube_thumbnail, hero_img, payload,
                            run_dir / "thumbnail_youtube_16x9.jpg"))))
                thumb_pool.shutdown(wait=False)
                step(4, "Rendering the documentary, preparing review")
                try:
                    result = self._render_and_certify_deep_dive(
                        topic, tid, run_id, run_dir, parent_run_id, payload, words, vo_dur, vo_path, bed_path, words_path,
                        extended_scenes, durations, cuts, master_mp4, checkpoints, file_inputs, cached_artifacts,
                        fut_thumbs, auto_approve, dry_run, act_cuts=cue_timestamps, cover_photo=hero_img)
                finally:
                    concurrent.futures.wait([fut_thumbs])  # never leave a writer running past the run
                finish(result.get("status") not in ("failed", "blocked"), result.get("error", ""))  # blocked at the gate is no success
                return result

            except worker_deadline.RunDeadlineExceeded as e:  # stopped at its deadline (_stop_at_deadline), files kept
                finish(False, str(e), alert=False, outcome="timed_out")  # the deadline notice already said so
                return {"status": "timed_out", "run_id": run_id, "parent_run_id": parent_run_id, "topic_id": tid}
            except JobCancelled:
                finish(False, "Cancelled by operator", outcome="cancelled")
                return {"status": "cancelled", "run_id": run_id, "topic_id": tid}
            except NoLicensedVoice as e:   # held, never voiced by an unlicensed provider (QF-127)
                held = self._hold_for_voice(run_id, tid, card_title, e, card=card, set_topic_aside=False)
                self._collect_findings(run_id, run_dir, tid, error=f"NoLicensedVoice: {e}", outcome="held")
                return {**held, "parent_run_id": parent_run_id}
            except ResearchHeld as e:   # rc89: its deep sheet's research; the caller says it, or moves on
                return {**self._stop_for_research(run_id, run_dir, tid, card_title, e, card=card, topic_status=None),
                        "parent_run_id": parent_run_id}
            except Exception as e:
                log.error("Deep-dive production failed for run %s: %s", run_id, e, exc_info=True)
                self.db.update_run(run_id, "failed", error=f"{type(e).__name__}: {e}")
                finish(False, str(e))  # the card becomes the documentary's failure card
                return {
                    "run_id": run_id,
                    "parent_run_id": parent_run_id,
                    "topic_id": tid,
                    "status": "failed",
                    "error": str(e),
                }

    def _render_and_certify_deep_dive(self, topic, tid, run_id, run_dir, parent_run_id, payload, words, vo_dur,
                                      vo_path, bed_path, words_path, extended_scenes, durations, cuts, master_mp4,
                                      checkpoints, file_inputs, cached_artifacts, fut_thumbs, auto_approve, dry_run,
                                      act_cuts=None, cover_photo=None):
        timer = StageTimer(run_dir)
        t0 = time.perf_counter()
        cached_artifacts(run_dir, "caption_exports", {"words": words,
            "rules": file_inputs([Path("src/video_composer.py"), Path("src/sentence_ends.py"),
                                  Path("src/line_policy.py")])},
            lambda: [self.video_composer.export_subtitles_srt(words, master_mp4.with_suffix(".srt")),
                     self.video_composer.export_subtitles_vtt(words, master_mp4.with_suffix(".vtt"))])
        from src import card_composition
        from src.image_presentation import policy_inputs
        render_inputs = {"design_cards": card_composition.cache_inputs(extended_scenes),
                         "presentation": policy_inputs(extended_scenes),
                         "sources": file_inputs([*extended_scenes, vo_path, bed_path, words_path,
                         Path("src/video_composer.py"), Path("src/encoded_audio.py"), Path("src/encoding.py"),
                         Path("src/sentence_ends.py"), Path("src/line_policy.py"),
                         Path("src/still_camera.py"), Path("src/camera_motion.py"), Path("src/graphic_timing.py"),
                         Path("src/ai_label.py")]),   # rc87: which scenes carry the on-screen AI label
                         "durations": durations, "emphasis": topic.get("key_facts", [])[:5],
                         "act_cuts": act_cuts or []}
        if checkpoints.reusable("deep_render", render_inputs):
            log.info("Master documentary video already rendered: %s", master_mp4.name)
        else:
            log.info("Composing 16:9 widescreen documentary with aspect-aware compositing...")
            self.video_composer.compose_deep_dive(
                scene_images=extended_scenes,
                vo_path=vo_path,
                bed_path=bed_path,
                words=words,
                vo_dur=vo_dur,
                output_mp4_path=master_mp4,
                durations=durations,
                emphasis=topic.get("key_facts", [])[:5],
                act_cuts=act_cuts,
            )

            checkpoints.complete("deep_render", render_inputs, [master_mp4,
                master_mp4.with_suffix(".composition.json"), master_mp4.with_name(master_mp4.stem + "_captions.ass"), master_mp4.with_suffix(".srt"),
                master_mp4.with_suffix(".vtt")])
        timer.record("deep_master_render", time.perf_counter() - t0)

        # Review proxy is tied to its current master rather than its filename.
        review_proxy = run_dir / "review_proxy.mp4"
        proxy_inputs = file_inputs([master_mp4])
        if not checkpoints.reusable("deep_proxy", proxy_inputs):
            self.video_composer.make_review_proxy(master_mp4, review_proxy)
            checkpoints.complete("deep_proxy", proxy_inputs, [review_proxy])

        # Quality audit of the master (stored under the payload's historical "self_healing" key,
        # which the release gate and existing runs read)
        timeline_cuts = []
        t_cursor = 0.0
        for c_idx, (asset, dur) in enumerate(zip(extended_scenes, durations)):
            txt = cuts[c_idx]["text"] if c_idx < len(cuts) else ""
            timeline_cuts.append({
                "scene_index": c_idx,
                "start": t_cursor,
                "end": t_cursor + dur,
                "dur": dur,
                "text": txt,
                "asset": asset,
            })
            t_cursor += dur

        t0 = time.perf_counter()
        quality_audit = QualityAuditor().certify(
            video_path=master_mp4,
            timeline=timeline_cuts,
            words=words,
            run_dir=run_dir,
            width=1920,
            height=1080,
            caption_path=master_mp4.with_name(master_mp4.stem + "_captions.ass"),
        )
        payload["self_healing"] = quality_audit
        timer.record("deep_qa", time.perf_counter() - t0)
        log.info("Documentary quality audit: score=%d/100, certified=%s",
                 quality_audit["score"], quality_audit["certified"])

        self._verify_final_copy(payload, topic)
        # Cryptographic Provenance Ledger
        prov_ledger = generate_provenance_ledger(
            run_dir=run_dir,
            topic=topic,
            payload=payload,
            master_mp4=master_mp4,
            vo_path=vo_path,
            bed_path=bed_path,
            media_items=extended_scenes,
            self_healing=quality_audit,
            cover_photo=cover_photo,
        )
        log.info("Recorded cryptographic provenance ledger -> %s", prov_ledger.name)
        from src.credits import add_provenance_attributions, short_link_lookup
        add_provenance_attributions(payload, prov_ledger, lookup=short_link_lookup())

        self._check_cancel(run_id)
        # Thumbnails: vertical cover, square grid, and 16:9 widescreen YouTube key-art
        # Cycle 0 round 8 (lander ruling): a refused cover surface holds the run with its LayoutError on the review
        # card (payload["layout_holds"]; the release gate's thumbnail checks then fail), never a silent stop
        covers, thumb_yt = cover_job_results(fut_thumbs.result(), payload)
        thumb_916, thumb_1x1 = covers or (None, None)
        payload["thumbnail_youtube"] = str(thumb_yt) if thumb_yt else ""
        (run_dir / "script_metadata.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        self._compare_with_sources(run_id, topic.get("title", tid), payload, run_dir)

        self.db.update_run(
            run_id,
            "pending_approval",
            master_video_path=master_mp4,
            script_payload=payload,
            thumbnail_cover_path=thumb_yt or thumb_916,
            thumbnail_grid_path=thumb_1x1,
            parent_run_id=parent_run_id,
            content_format=config.LONG_RUN,
        )

        from src.release import ReleaseReportLocked, locked_report, write_release_report
        try:
            release = write_release_report(self.db.get_run(run_id), dry_run=dry_run)
        except ReleaseReportLocked as e:   # held, with the reason on the card; the card re-runs the gate
            log.warning("Release report not saved: %s", e)
            release = locked_report(e)
        auto_approve = (self._auto_approve_allowed(run_id, payload, auto_approve, scenes=extended_scenes)
                        and not self._held_for_look(run_id, release))
        blocked = self._blocked_at_gate(run_id, release, dry_run, "auto-approve flag") if auto_approve else None
        if blocked:
            return {"run_id": run_id, "parent_run_id": parent_run_id, "topic_id": tid, "status": "blocked",
                    "error": blocked, "master_video": str(master_mp4), "format": "deep_dive_16x9"}
        if auto_approve:
            self.db.record_approval(run_id, tid)
            if not self.db.update_approval_decision(run_id, "approved", decided_by="auto-approve-flag"):
                raise ValueError("The review changed before approval. Check the current version.")
            self.db.update_run(run_id, "simulated" if dry_run else "approved")

        return {
            "run_id": run_id,
            "parent_run_id": parent_run_id,
            "topic_id": tid,
            # Only an auto-approved documentary is decided here; a dry run still goes to review first
            # (a dry run reported "simulated" and skipped the review card, as the Richat test showed).
            "status": ("simulated" if dry_run else "approved") if auto_approve else "pending_approval",
            "master_video": str(master_mp4),
            "thumbnail_youtube": str(thumb_yt) if thumb_yt else "",
            "duration_seconds": vo_dur,
            "format": "deep_dive_16x9",
        }

    def _review_documentary(self, produced: Dict[str, Any], dry_run: bool) -> Dict[str, Any]:
        """Sends a rendered documentary for review and acts on the decision (approve publishes it to YouTube,
        or simulates that in dry run). An auto-approved one is already decided."""
        if produced.get("status") != "pending_approval":
            if produced.get("run_id"):
                release_run(self.db, produced["run_id"])
            return produced
        if dry_run:
            self.db.set_setting("run_mode:" + produced["run_id"], "dry_run")
        else:   # rc98: as a Reel's package
            run = self.db.get_run(produced["run_id"]) or {}
            payload = run.get("script_payload") or {}
            noted = payload.pop("rehearsal_note", None)
            note = self._rehearsed(produced["run_id"], None, dry_run, slides=False)
            if noted or note:
                self.db.update_run(produced["run_id"], run["status"], error=run.get("error"),
                                   script_payload={**payload, "rehearsal_note": note})
        try:
            return {**produced, **self.request_approval(produced["run_id"], dry_run=dry_run)}
        finally:
            release_run(self.db, produced["run_id"])

    def _alert(self, text: str, buttons: Optional[list] = None, group: Optional[str] = None, **item: Any) -> Any:
        """A notice for the operator. In the clean chat it is an item of the pinned panel: `item` names its
        section ("needs" or "info"), and where it coalesces its key, run, replace and its actions (UI-01, design
        §10.2). Returns what the bot's notify returned: False when the notice was not sent or recorded."""
        return notifications.say(self.telegram_bot.notify, text, buttons=buttons, group=group or "studio", **item)

    def _episode_action(self, run_id: str) -> list[dict[str, str]]:
        """🗓️ Posting for a notice about one episode's posts: its page on Posting (design §10.2)."""
        return [{"text": "🗓️ Posting", "callback_data": f"cpost:{self.db.run_key(run_id)}"}]

    def _receipt_settled(self, run_id: str) -> None:
        """A partial receipt corrected to full success (Retry Reel or Post Short now reached what it missed) leaves
        Needs you for Info and says so (QF-198: it stayed in Needs you as "posted with problems")."""
        try:
            from src.posting_view import reel_unsure
            if self._reel_failed_platforms(run_id)[0] or reel_unsure(self.db, run_id):
                return
            run = self.db.get_run(run_id) or {}
            payload = run.get("script_payload") or {}
            if config.YOUTUBE_SHORTS and (payload.get("delivery_profile") or "reel_9x16") == "reel_9x16":
                shorts = [p.get("status") for p in self.db.list_publications(run_id)
                          if p.get("channel") == "youtube-shorts"]
                if shorts and "published" not in shorts:
                    return
            item = notifications.open_item(self.db, f"posted:{run_id}")
            if not item or item.get("section") != notifications.NEEDS:
                return
            notifications.post(self.db, notifications.INFO, f"posted:{run_id}", "Posted",
                               "Every part it missed is now posted. Posting has its links.", emoji="✅",
                               subject=self.db.run_label(run_id), run=run_id, replace=True,
                               actions=self._episode_action(run_id))
        except Exception as e:  # noqa: BLE001 - the post stands; the receipt catches up at the next outcome
            log.debug("Could not settle the receipt of %s: %s", run_id, e)

    def confirm_posted(self, run_id: str) -> str:
        """Human confirmed an 'unknown' publish did go live: count it as published (one transaction: QF-166)."""
        return self._settle_upload(run_id, posted=True)

    def confirm_not_posted(self, run_id: str) -> str:
        """Human confirmed an 'unknown' publish did not go live: its booking is cancelled and the run waits for your
        choice, Retry Reel or Back to queue (QF-166 lander ruling)."""
        return self._settle_upload(run_id, posted=False)

    def _settle_upload(self, run_id: str, posted: bool) -> str:
        """It posted / It didn't post: the run, topic, receipt, booking and follower reason settle together, only
        while the run still waits for the answer (db.settle_upload_answer). The first answer wins everywhere; a
        second (or a replayed) tap changes nothing and says what was recorded. Its question items close."""
        label = html.escape(self.db.run_label(run_id))
        result = self.db.settle_upload_answer(run_id, posted)
        if not result["settled"]:
            said = {"published": "recorded as posted", self.db.NOT_POSTED: "recorded as not posted"}.get(
                result.get("answer") or "")
            if said:
                return f"Already answered: {label} is {said}. Nothing was changed."
            if result.get("status") is None:
                raise ValueError("That run is no longer recorded.")
            raise ValueError("That Reel isn't waiting for a posted/not-posted answer.")
        for key in (notifications.UNCONFIRMED_PREFIX + run_id, notifications.FAIL_PREFIX + run_id):
            try:   # the question is answered: its items leave the panel, wherever it was answered from
                notifications.close_key(self.db, key, notifications.HANDLED)
            except Exception as e:  # noqa: BLE001 - the answer is recorded; the panel catches up at its next sync
                log.debug("Could not close %s: %s", key, e)
        if not posted:   # lander ruling: nothing is retried or requeued until you choose; each choice asks first
            from src.fb_text_post import stays
            from src.posting_view import not_posted_buttons
            text_post, cancels = stays(self.db, run_id)   # cand14 review S6 (QF-151 C2): said, with its Cancel
            return (f"🔁 <b>Not posted</b>: {label}\n\nIts booking is cancelled. Nothing is retried or requeued "
                    "until you choose: 🔁 Retry Reel re-sends the video you approved; ↩️ Back to queue closes this run "
                    "and makes the topic again (a new run and review). Its topic stays out of the queue until then."
                    + (f"\n\n{html.escape(text_post)}" if text_post else ""),
                    [not_posted_buttons(self.db, run_id), *[[c] for c in cancels],
                     [{"text": "🗓️ Posting", "callback_data": f"cpost:{self.db.run_key(run_id)}"}]])
        # QF-127: an upload the licence gate let through while switched off is on the record as posted only now
        confirm = getattr(getattr(self, "publisher", None), "voice_posted_confirmed", None)
        said = confirm(run_id, "Reel") if callable(confirm) else ""
        return f"✅ Recorded as published: {label}" + (f"\n⚠️ {html.escape(said)}" if said else "")

    def simulate_publish(self, run_id: str) -> str:
        """Execute a simulated publish for a rendered run without broadcasting live to Meta."""
        self.publish_run(run_id, dry_run=True)
        return f"🧪 <b>Simulated Publish Complete</b> for {html.escape(self.db.run_label(run_id))}. Nothing was posted."

    def _approval_window(self) -> int:
        """How many seconds a review that arrives now stays open."""
        return post_schedule.review_seconds(datetime.now(timezone.utc))

    EDITABLE_FIELDS = ("caption", "title", "first_comment", "carousel_caption")

    def _edit_closed(self, run_id: str, run: dict[str, Any] | None, approval: dict[str, Any]) -> str:
        """Why a run's text can no longer be changed (Edit text): only a review that waits can."""
        said = "That run is no longer waiting for review"
        if run and run.get("status") == "published":
            return said + ": it has been posted, so its text stays as it is."
        posts = self.db.list_scheduled_posts(("pending", "waiting", "blocked", "posting", "unknown"), run_id=run_id)
        if run and posts:
            slides = any(p["kind"] == "carousel" and p["status"] == "waiting" for p in posts)
            return said + ": it is approved and booked to post, so its text stays as it is." + (
                " Its carousel's slides can still be corrected on its page on Posting." if slides else "")
        if approval.get("decision") == "approved":
            return said + ": it is approved. If the review still offers Undo approval, tap it, then edit the text."
        return said + "."

    def edit_copy(self, run_id: str, field, text: str = "", *, expected_revision: int | None = None) -> str:
        """✏️ Edit text on a review card: the new wording is fact-checked like the rest of the public copy;
        if it passes, the payload, metadata and release report are updated and a fresh card replaces the old
        one. Credit lines the caption must carry (music, CC BY images) are kept by the release gate check.
        `field` is one field name (with `text`) or {field: text} for several, checked and re-sent together. A slide's
        words are fields too (src/slide_words.py): the carousel is then drawn again beside the review."""
        changes = dict(field) if isinstance(field, dict) else {field: text}
        typed = dict(changes)
        run = self.db.get_run(run_id)
        appr = self.db.get_approval(run_id) or {}
        if not run or appr.get("decision") != "pending":
            return self._edit_closed(run_id, run, appr)
        if expected_revision is not None and appr.get("revision") != expected_revision:
            from src.review_panel import CHANGED_REVIEW
            return CHANGED_REVIEW
        from src import carousel_lazy, slide_words
        changes = {f: v.strip() for f, v in changes.items()
                   if (f in self.EDITABLE_FIELDS or slide_words.is_slide(f)) and (v or "").strip()}
        if not changes:
            return "Nothing to change."
        import copy
        approved = copy.deepcopy(run["script_payload"])   # the copy as its review checked it (rc87: edit scope)
        payload = dict(run["script_payload"])
        if why := slide_words.no_such_slide(payload, changes):
            return why
        run_dir = Path(run["master_video_path"]).parent
        old = {f: slide_words.value(payload, f) for f in changes}
        changes = self._kept_lines(run_id, payload, changes)
        # The edit card's template carries every field: what comes back unchanged is not an edit.
        def same(a, b):  # spacing and blank lines are not edits
            return " ".join((a or "").split()) == " ".join((b or "").split())
        changes = {f: v for f, v in changes.items() if not same(v, old[f])}
        if not changes:
            return "Nothing changed: the text you sent matches the current copy."
        from src import edit_refusal
        for f in changes:
            if why := edit_refusal.unreadable(typed[f]):
                return f"❌ Not changed: the new {f.replace('_', ' ')} cannot be used: {html.escape(why)}."
        if len(changes.get("title", "")) > 60:
            return f"Titles are at most 60 characters (this one is {len(changes['title'])})."
        slides = any(slide_words.is_slide(f) for f in changes)
        if slides and not carousel_lazy.planned(run_dir) and carousel_lazy.drawn(run_dir):
            return ("❌ Not changed: an older version of the bot drew these slides, so their words cannot be changed. "
                    "Make a new version instead.")
        if why := slide_words.does_not_fit(payload, changes):
            return why
        if self.db.get_active_progress() is not None:
            # The fact checkers take one call at a time (the free tier stays serial): with the run slot free while a
            # review is open (b1209 L3), the next episode may be using them now; refused and said, as _recheck_facts
            # holds a booking while a run is active (review F1)
            return EDIT_WAITS_FOR_RUN
        old = {f: old[f] for f in changes}
        payload = slide_words.put(payload, changes)
        if slides:   # what was said of the slides as they were
            for note in ("slide_fit_note", "carousel_review_note"):
                payload.pop(note, None)
            if payload.get("rehearsal_note"):
                payload["rehearsal_note"] = "\n".join(ln for ln in str(payload["rehearsal_note"]).splitlines()
                                                      if not ln.startswith("🎭 The carousel "))
        # Credit lines written before QF-42 are rewritten with any edit (caption, description, carousel caption, first
        # comment), so a run the gate's credit_lines check holds for an old line can be fixed here.
        from src.credits import rewrite_payload_credits
        rewrite_payload_credits(payload)
        # ... and the credits the run's licences ask for are written again from its ledger (QF-126): a caption
        # shortened so its credits fit gets them, and a music credit written before QF-126 becomes the complete line.
        ledger = Path(run["master_video_path"]).parent / "provenance.json"
        if ledger.is_file():
            from src.credits import add_provenance_attributions, short_link_lookup
            try:
                add_provenance_attributions(payload, ledger, lookup=short_link_lookup())
            except (OSError, ValueError, TypeError, AttributeError) as e:   # the release gate says what is missing
                log.warning("Credits not rewritten from the ledger after the edit: %s", e)
        names = slide_words.named(changes)
        if refused := self._edit_refused(run_id, payload, approved, changes):
            return refused
        checkpoint()   # Cancel job, asked before anything is put in place, changes nothing
        if not self.db.commit_review_copy(run_id, appr.get("revision", 0), payload):
            return EDIT_OVERTAKEN   # decided or edited during the check
        from src import operator_copy
        operator_copy.edited(self.db, run_id, changes)   # a new version that keeps the script keeps them too
        if slides and carousel_lazy.planned(run_dir):
            # rc102: the plan, which the new card binds, names the new words, and the old drawing goes. A stop right
            # here is mended before the card goes out (telegram_state.ReviewDelivery.capture)
            carousel_lazy.seal_words(run_dir, payload)
        from src.atomic_files import write_json
        write_json(run_dir / "script_metadata.json", payload)
        from src.release import ReleaseReportLocked, locked_report, write_release_report
        try:
            report = write_release_report(self.db.get_run(run_id))
        except ReleaseReportLocked as e:   # the edit stands; the card's own re-check saves the report later
            log.warning("Release report not saved after the edit: %s", e)
            report = locked_report(e)
        # The review copy, as every re-send uses: the master (78 MB) was over Telegram's upload limit, so the
        # edited card failed with "A deliverable review video is required" (dev, 2026-10-23).
        from src.telegram_state import proven_review_proxy
        cover = Path(run["thumbnail_cover_path"] or run_dir / "thumbnail_cover.jpg")
        video = proven_review_proxy(run)   # the proxy only when it is proven to be of this master
        if video is not None:
            self.telegram_bot.send_approval_request(video, cover, payload, run_id)
            where = "the review shows the new text"
        else:   # made again first (minutes): never on the thread that answers the chat (TG G1 F6)
            from src.telegram_bot import send_prepared_review
            threading.Thread(target=send_prepared_review, args=(self.telegram_bot, self.db, run, cover, payload),
                             name="review-video", daemon=True).start()
            where = "its video is being prepared, then the review shows the new text"
        if slides and carousel_lazy.planned(run_dir):
            threading.Thread(target=self._redraw_edited, args=(run_id,), name="slides-edited", daemon=True).start()
            where += ". The slides are drawn again, in about 8 minutes: 🖼 Preview carousel shows them"
        for f in changes:
            log.info("Edited %s of %s: %r -> %r", f, run_id, old[f][:60], changes[f][:60])
        open_checks = [c["name"] for c in report.get("checks", []) if c.get("status") != "pass"]
        return (f"✅ {names[:1].upper() + names[1:]} updated and fact-checked; {where}."
                + (f" Release gate still open: {', '.join(open_checks)}." if open_checks else ""))

    def _kept_lines(self, run_id: str, payload: dict[str, Any], changes: dict[str, str]) -> dict[str, str]:
        """The new texts with what the pipeline keeps in a caption: its hashtags (unless they are replaced) and its
        credit lines."""
        from src import publishable
        from src.credits import keep_attribution, keep_hashtags, without_short_lines
        from src.platform_copy import without_lone_emoji
        shortened = bool(publishable.shown_record(self.db, run_id).get(publishable.SHORT_COPY))
        out = dict(changes)
        for f in ("caption", "carousel_caption"):
            if f in out:
                was = payload.get(f) or ""
                if shortened:   # rc91: a short caption's one credit line is the pipeline's own
                    out[f] = without_short_lines(out[f])
                out[f] = without_lone_emoji(keep_attribution(was, keep_hashtags(was, out[f])))
        return out

    def _edit_refused(self, run_id: str, payload: dict[str, Any], approved: dict[str, Any], changes: dict[str, str],
                      only: list[tuple[str, str]] | None = None) -> str:
        """Why the fact check does not pass `payload`, the text of `approved` with these fields changed (HTML), or "":
        it passed, and its record is in the payload. `only`: as _verify_final_copy's."""
        from src import edit_refusal, slide_words
        run = self.db.get_run(run_id) or {}
        revision = (self.db.get_approval(run_id) or {}).get("revision")
        labels, names = [f.replace("_", " ") for f in changes], slide_words.named(changes)
        topic = self.topic_engine.get_topic_by_id(run["topic_id"]) or {"id": run["topic_id"]}
        from src.llm import ProviderUnavailable
        from src.trace_check import FactCheckRefused
        try:
            self._verify_final_copy(payload, topic, approved=approved, **({"only": only} if only is not None else {}))
        except FactCheckRefused as e:
            # every refused claim said, and kept with the run for this review (rc87)
            try:   # a reason names a fact in its words, never by its id
                facts = json.loads(fact_sheet_path(topic["id"]).read_text(encoding="utf-8")).get("facts")
            except (OSError, ValueError, AttributeError):
                facts = None
            found = edit_refusal.claims(e.findings, facts)
            log.warning("The edit of %s was refused by the fact check: %s", run_id, e)
            if not found:   # no claim refused: the check could not run (an evidence check unavailable or rejected)
                return (f"❌ Not changed: the fact check could not run, so the new {names} could not be fact-checked. "
                        f"Try again later.\n<i>{html.escape(edit_refusal.clip(str(e), 300))}</i>")
            edit_refusal.save(Path(run["master_video_path"]).parent, revision, labels, found, str(e))
            return edit_refusal.reply(names, found)
        except ValueError as e:
            return f"❌ Not changed: the new {names} failed the fact check.\n<i>{html.escape(str(e)[:500])}</i>"
        except ProviderUnavailable as e:
            # rc86 fix round 2, F1: an outage's own message carries each tier's error (the SDK's or the server's
            # text), which is for the log; what was unavailable is said in this program's words. A checker's own
            # sentence (its budget, its credit, no key, no independent model) leaves as the Refusal it is
            log.warning("The edit of %s was not fact-checked: %s", run_id, e)
            return (f"❌ Not changed: {html.escape(e.headline())}, so the new {names} could not be fact-checked. "
                    "Try again later.")
        return ""

    def _redraw_edited(self, run_id: str) -> None:
        """The carousel of a review whose slides were edited, drawn again beside it (rc102), so that Preview carousel
        shows it and its slot posts it. A drawing its checks hold is said; one that was not made is made at the
        preview or at the slot, as any other."""
        from src import carousel_lazy
        from src.publication_lock import publication_lock
        try:
            with publication_lock(self.db.db_path, "carousel:" + run_id, wait=900), run_context(run_id):
                run = self.db.get_run(run_id) or {}   # its words now: they may have been edited again meanwhile
                if (self.db.get_approval(run_id) or {}).get("decision") not in ("pending", "approved"):
                    return
                with stage_context("media"):
                    record = carousel_lazy.draw(Path(run["master_video_path"]).parent, run["script_payload"],
                                                self.multiformat_gen, QualityAuditor(),
                                                in_use=self._photo_in_use(run_id))
        except Exception as e:  # noqa: BLE001 - the edit stands; Preview carousel draws it
            log.warning("The edited carousel of %s was not drawn: %s", run_id, e)
            return
        if record.get("held"):
            _notice(self, f"🖼 <b>{html.escape(self.db.run_name(run_id))}: its new slides would not post</b>\n\n"
                          f"{html.escape(clip_words(str(record['held']), 400))}\n\nThe video is not affected.",
                    section="info", key=f"slides-edited:{run_id}", run=run_id, replace=True)

    def request_approval(self, run_id: str, dry_run: bool = False, resend: bool = True,
                         on_decided: Callable[[str], Any] | None = None) -> Dict[str, Any]:
        """Re-sends the review card for a rendered run (resend=False: the card is already in the chat, as
        after a restart), then acts on the decision. A Regenerate is returned with the run's topic: the
        caller starts the regeneration run in its own worker (start_regeneration).
        QF-186: the wait and its acting run in the run's context, and once the decision is acted on the run's attempt
        is finalized again: the documentary's review and a review the worker handed to the daemon both end after the
        run's own collection, so their cards and notes (a receipt, a decision) were never audited. The decision is read
        again from the database in `finally`: an acting that raises after the decision was recorded (Approved, then
        refused by the release gate; a publish error) is finalized too (review TG-AUDIT F1). `on_decided(decision)`:
        called once an Approve or Reject is tapped, before its Undo window (_decide_review)."""
        try:
            with run_context(run_id):
                return PipelineCoordinator._request_approval(self, run_id, dry_run, resend, on_decided)
        finally:
            _finalize_after_review(self, run_id)

    def _request_approval(self, run_id: str, dry_run: bool, resend: bool,
                          on_decided: Callable[[str], Any] | None = None) -> dict[str, Any]:
        run = self.db.get_run(run_id)
        if not run or run["status"] not in ("timeout", "pending_approval"):
            raise ReviewSettled(f"Run status '{run and run['status']}' has no approval to re-send.")
        dry_run = dry_run or self.db.get_setting("run_mode:" + run_id) == "dry_run"
        appr = self.db.get_approval(run_id)
        closed = (appr or {}).get("decision") == "timeout" or self.db.review_stale(run_id)
        if resend and closed and (gone := self.db.review_gone(run_id)):
            raise ReviewSettled(gone)
        if resend and appr and appr["decision"] == "approved":  # never a fresh card with Approve on an approved run
            raise ValueError("That review was already approved; it is being posted or booked.")
        if appr and appr["decision"] == "timeout":
            self.db.reopen_approval(run_id)
        elif not appr:
            self.db.record_approval(run_id, run["topic_id"])
        self.db.update_run(run_id, "pending_approval")
        if resend:
            from src.telegram_bot import review_video_notice
            from src.telegram_state import review_video
            run_dir = Path(run["master_video_path"]).parent
            # The proxy only when it is proven to be of this master, else made again first: this runs in the review
            # wait's own thread (follow_review), never the bot's; What happened notes that it is made again, and a
            # video that cannot be delivered raises ReviewVideoUnavailable, said with Resend (TG G1 F6)
            video = review_video(run, on_encode=review_video_notice(self.telegram_bot, self.db, run_id))
            # QF-126: the card shows, and Approve posts, the copy with its credits
            run = PipelineCoordinator._recredited(self, run)
            sent = self.telegram_bot.send_approval_request(
                video, Path(run["thumbnail_cover_path"] or run_dir / "thumbnail_cover.jpg"), run["script_payload"],
                run_id)
            if sent is None and _undelivered(self.telegram_bot, run_id):
                # No card reached the chat: no wait, no reminder, no later "timed out" (lander F4). The delivery's
                # "Review not delivered" item, with Resend, is what stands.
                return {"run_id": run_id, "decision": "pending", "status": "pending_approval", "undelivered": True,
                        "topic_id": run["topic_id"]}
        def act(decision):
            if decision != "approved":
                return self._settle_decision(run_id, run["topic_id"], decision)
            # Where a dry run's topic goes after its simulated publish, as the worker's own wait has it: a new version
            # of a published topic stays published (b1209 L3 review F2: every bot review is acted on here now)
            topic = self.db.get_topic_by_id(run["topic_id"]) or {}
            previous = "published" if topic.get("times_published") else "queued"
            return self._after_approval(run_id, dry_run=dry_run, previous_status=previous)
        decision, acted = self._decide_review(run_id, act, on_decided=on_decided)
        if decision is None or decision == HANDED_OFF:  # another wait owns (or takes on) this review
            return {"run_id": run_id, "decision": "pending", "already_waiting": True, "topic_id": run["topic_id"],
                    "handed_off": decision == HANDED_OFF}
        if decision == "approved":
            return {"run_id": run_id, "decision": decision, **(acted or {"already_acted": True})}
        return {"run_id": run_id, "decision": decision, "status": decision, "topic_id": run["topic_id"]}

    def _recredited(self, run: dict[str, Any]) -> dict[str, Any]:
        """`run` with the credits its licences ask for written again from its ledger, saved when that changed its
        copy (QF-126): a run rendered before a credit was asked for (the adapted notice, the complete music line)
        gets it when its review is sent again, so the release gate holds only a run whose credits cannot fit. The
        writing is the render's own (credits.add_provenance_attributions) and changes nothing on a second pass. A
        run without a readable ledger is returned as it is (the gate says so)."""
        import copy

        from src.credits import add_provenance_attributions, short_link_lookup
        payload = run.get("script_payload")
        ledger = Path(run.get("master_video_path") or "").parent / "provenance.json"
        if not isinstance(payload, dict) or not run.get("master_video_path") or not ledger.is_file():
            return run
        credited = copy.deepcopy(payload)
        try:
            add_provenance_attributions(credited, ledger, lookup=short_link_lookup())   # QF-126b: the form that fits
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as e:
            log.warning("Credits not written again for %s before its review: %s", run.get("run_id"), e)
            return run
        if credited == payload:
            return run
        self.db.update_run(run["run_id"], "pending_approval", script_payload=credited)
        from src.atomic_files import write_json
        try:
            write_json(ledger.parent / "script_metadata.json", credited)
        except OSError as e:
            log.warning("script_metadata.json not rewritten for %s: %s", run.get("run_id"), e)
        log.info("Credits written again from the ledger for %s before its review was sent.", run.get("run_id"))
        return {**run, "script_payload": credited}

    REVIEW_ACTED_PREFIX = "review-acted:"

    def _decide_review(self, run_id: str, act, decided: str | None = None, hand_off: bool = False,
                       on_decided: Callable[[str], Any] | None = None) -> Tuple[str | None, Any]:
        """The one wait on a review's decision, and acting on it, across every process: a Resend (the Reviews
        list, the reminder's "Bring the card down") while the first wait ran started a second wait, and one
        Approve was acted on twice: two Reel bookings and the carousel posted twice (reviews of
        2026-10-25). The wait and `act(decision)` both run under the run's review lock; an Approve already acted
        on (its decision time is recorded first) is never acted on again by a later wait. Returns (None, None)
        when another wait owns the review, (decision, None) when this Approve was already acted on.
        `decided` is a decision already made (the auto-approve flag): it is acted on under the same lock and
        marker, without a wait, so a review wait resumed elsewhere cannot act on it again (dev, 2026-10-29).
        `hand_off` (the Reel's review in a launcher's worker, review_hand_off_at): the wait goes to the launcher once the
        card is out, so the run slot is free while the review is open (item 5, 2026-12-09). `on_decided(decision)`: an
        Approve or Reject read, before its Undo window: a /produce batch's next episode starts then (item 4)."""
        db_path = getattr(self.db, "db_path", None)
        if db_path is None:
            decision = decided or self.telegram_bot.wait_for_decision(run_id, self._approval_window())
            return decision, act(decision)
        from src.publication_lock import exclusive
        with exclusive(db_path, "review-wait:" + run_id) as mine:
            if not mine:
                log.info("A wait on %s's review is already running; it acts on the decision, not this one.", run_id)
                return None, None
            while True:
                if decided:
                    decision = decided
                else:
                    self.telegram_bot.approval_window = self._approval_window   # a resend's window is sized again from it
                    with review_wait_lease(self.db, run_id):   # QF-70: an open review alone is idle for a release
                        hand_off_at = review_hand_off_at(self.db, hand_off)
                        decision = (self.telegram_bot.wait_for_decision(run_id, self._approval_window(),
                                                                        hand_off_at=hand_off_at)
                                    if hand_off_at is not None else
                                    self.telegram_bot.wait_for_decision(run_id, self._approval_window()))
                    if decision == HANDED_OFF:   # the launcher takes the wait on: this worker ends, the slot frees
                        return HANDED_OFF, None
                    if on_decided is not None and decision in UNDOABLE:
                        try:
                            on_decided(decision)
                        except Exception as e:  # noqa: BLE001 - the decision is acted on either way
                            log.warning("The decision hook for %s failed: %s", run_id, e)
                if decided or decision not in UNDOABLE or not undone_before_acting(
                        self.db, run_id, decision, getattr(self, "telegram_bot", None)):
                    break
            if decision in ("approved", "rejected", "regenerate"):
                wait_while_release_held()   # QF-70: never act inside a release install's stop window
            if decision != "approved":
                with ACTING.acting():
                    return decision, act(decision)
            stamp = str((self.db.get_approval(run_id) or {}).get("decision_timestamp") or "")
            key = self.REVIEW_ACTED_PREFIX + run_id
            if stamp and self.db.get_setting(key) == stamp:
                run = self.db.get_run(run_id) or {}
                booked = self.db.list_scheduled_posts(("pending", "waiting", "published", "unknown", "failed", "posting"),
                                                     run_id=run_id)
                if run.get("status") != "pending_approval" or booked:
                    log.info("The Approve of %s was already acted on; not again.", run_id)
                    return decision, None
                # Marked, yet nothing happened (the process ended part-way): booking and publishing are
                # idempotent, so it is acted on again rather than left approved and never posted.
                log.warning("The Approve of %s was marked acted on but nothing was posted or booked; acting now.", run_id)
            self.db.set_setting(key, stamp)  # before acting: two waits never act on one Approve
            try:
                with ACTING.acting():
                    done = act(decision)
                notifications.resolve(self.db, f"review-lost:{run_id}")   # what an earlier try said is over
                return decision, done
            except Exception as e:
                if self._refused_for_good(e):
                    # The gate (or the run itself) refuses it: settled as failed, with its reason, once. Left
                    # waiting, the sweep tried it again every two minutes, an alert each time (dev, 2026-10-26).
                    run = self.db.get_run(run_id) or {}
                    self.db.update_run(run_id, "failed", error=f"Approved, then refused: {e}")
                    if run.get("topic_id") and TOPIC_MADE_AGAIN not in str(e):   # else the topic is the later run's now
                        self.topic_engine.record_status(run["topic_id"], "failed", run_id=run_id)
                else:
                    self.db.set_setting(key, "")  # a passing failure: a later wait (or a resend) acts on it again
                raise

    def _note_voice_provider(self, run_id: str, payload: dict[str, Any], provider: str) -> None:
        """QF-77: records the narrator provider on the payload and, when it differs from the latest real
        publication's, a `voice_provider_review` the review card says on its own line and auto-approval honours. A
        publication from before the record (no `voice_provider`) is no change."""
        from src.provider_watch import voice_provider_change
        payload["voice_provider"] = provider
        try:
            change = voice_provider_change(self.db, run_id, provider)
        except Exception as e:  # noqa: BLE001 - a lookup failure is no evidence of a change
            log.debug("Voice provider comparison failed: %s", e)
            change = None
        if change:   # its own card line (never inside voice_note, which the QF-127 overclaim line replaces)
            payload["voice_provider_review"] = change
        else:
            payload.pop("voice_provider_review", None)

    def _auto_approve_allowed(self, run_id: str, payload: dict[str, Any] | None, auto_approve: bool,
                              scenes: list[Any] | tuple[Any, ...] = ()) -> bool:
        """Whether the auto-approve flag may decide this run: never when it shows an AI illustration (operator,
        2026-11-02: an illustration must reliably depict its subject, and the operator approves each one on the review
        card), read from payload["picture_fit"] and from the rendered `scenes` themselves (the deep dive records no
        picture_fit). A refused flag sends the run to review instead, with the reason logged and alerted."""
        if not auto_approve:
            return False
        from src.image_gen import auto_approve_refusal
        why = auto_approve_refusal(payload, scenes)
        change = (payload or {}).get("voice_provider_review")
        if not why and change:   # QF-77: a new narrator is heard by the operator before it posts
            from src.provider_watch import voice_name
            why = f"the narrator changed from {voice_name(change.get('previous'))} to {voice_name(change.get('current'))}"
        from src import second_check
        if not why and second_check.needed(payload):   # rc102
            why = second_check.WAITS
        if not why:
            return True
        log.warning("%s: %s; sent for review instead.", run_id, why)
        try:
            _notice(self, f"🏛 <b>Auto-approve refused</b>\n\n<b>{html.escape(self.db.run_label(run_id))}</b>\n"
                        + html.escape(why) + ("\nListen to the voiceover on the review card." if change and why.startswith("the narrator")
                                              else "\nThe review card lists each illustration with its reference(s)."), section="needs", run=run_id,
                         key=f"autoapprove-illustration:{run_id}", replace=True,   # QF-88c: one item per run
                         actions=[{"text": "🎬 Reviews", "callback_data": "creviews:"}])
        except Exception as e:  # noqa: BLE001 - the refusal stands whether or not the alert is delivered
            log.warning("Auto-approve refusal alert not sent (%s).", e)
        return False

    def _held_for_look(self, run_id: str, report: dict[str, Any] | None) -> bool:
        """QF-88: a possible flash the gate holds for the operator's look is never decided by the auto-approve flag
        (nor recorded as blocked): the run goes to review, its card says why, and it posts only once the operator
        has cleared the stretch and approved it."""
        from src.release import held_flash
        held = held_flash(report)
        if not held:
            return False
        log.warning("%s: possible flash held for the operator's look; sent for review instead.", run_id)
        try:
            _notice(self, f"⚠️ <b>Auto-approve refused</b>\n\n<b>{html.escape(self.db.run_label(run_id))}</b>\n"
                        "Possible flash; needs your look. The review card says where.", section="needs", run=run_id,
                    key=f"autoapprove-flash:{run_id}", replace=True,   # QF-88c: one item per run
                    actions=[{"text": "🎬 Reviews", "callback_data": "creviews:"}])
        except Exception as e:  # noqa: BLE001 - the refusal stands whether or not the alert is delivered
            log.warning("Auto-approve refusal alert not sent (%s).", e)
        return True

    def _blocked_at_gate(self, run_id: str, report: Optional[Dict[str, Any]], dry_run: bool, by: str) -> Optional[str]:
        """An approval that does not come from the Telegram card (the auto-approve flag, the CLI) meets the
        same release gate first: the card offers no Approve on a blocked version (review_card.verdict), and these
        paths approved it anyway, to be refused at release (dev, 2026-10-27: Trepanation approved seven times,
        Odessa and Roman approved by the flag 0-11 s after their reports failed). A blocked run is recorded as
        blocked at the gate, never approved; returns why, or None when the gate passes."""
        from src.hold_advice import FAILED
        from src.release import release_problems
        # UI-01h: in a failed run's words (its item offers Details, and its Details Make again or the queue), never
        # "re-send the review" or "Edit", which a failed run does not offer
        problems = release_problems(report, dry_run, surface=FAILED)
        if not problems:
            return None
        why = f"Blocked at the release gate, not approved ({by}): " + "; ".join(problems)
        run = self.db.get_run(run_id) or {}
        self.db.update_run(run_id, "failed", error=why[:2000])
        if run.get("topic_id"):
            self.topic_engine.record_status(run["topic_id"], "failed", run_id=run_id)
        log.warning("%s: %s", run_id, why)
        _notice(self, f"⛔ <b>Its checks stopped it</b> · {html.escape(self.db.run_label(run_id))}\n\n"
                    "It did not pass its checks, so nothing goes out.\nDetails says why, and whether it can be made "
                    "again.\n<blockquote expandable>"
                    + html.escape(f"{by}: " + "\n".join(problems)[:900]) + "</blockquote>",
                    section="needs", key=f"gate:{run_id}", run=run_id,
                     actions=[{"text": "Details", "callback_data": f"chist:{self.db.run_key(run_id)}"}])
        return why

    @staticmethod
    def _refused_for_good(error: Exception) -> bool:
        """An approval that acting again cannot change: the release gate blocks this version, it has no video,
        or its curated script was never reviewed. A busy lock or a network error passes and is retried."""
        from src.release import ReleaseBlocked
        text = str(error)
        if isinstance(error, ReleaseBlocked):   # rc102: every refusal of the checks, but one that only could not read
            return CARD_RECORD_GONE not in text and not (
                "can no longer be read" in text and "[Errno 2]" not in text)
        return isinstance(error, ValueError) and (
            text.startswith("Release blocked") or "has no rendered video" in text or "unreviewed curated script" in text)

    def _settle_decision(self, run_id: str, topic_id: str, decision: str) -> None:
        """A review decided anything but Approve: the run's and the topic's state, the same whichever wait
        saw it (the run's own, a Resend's, or one resumed after a restart). The two paths had drifted:
        a timeout failed the topic in one and left it in production in the other, and one of them alerted
        a second time after the wait's own "no decision" notice (2026-10-23 audit).
        A timeout is no decision (QF-70): the review stays pending and stale, its render kept for Resend and its topic
        queued (db.mark_review_stale, done by the wait); it had failed the run and the topic."""
        if decision == "undelivered":   # no card reached the chat: its "Review not delivered" item stands (F4)
            log.info("Not publishing %s: its review was not delivered; Resend delivers it.", run_id)
            return
        if decision == "timeout":
            mark = getattr(self.db, "mark_review_stale", None)
            # Only the delivery the wait saw expire (QF-191): a card resent since keeps its own window
            waited = (getattr(getattr(self, "telegram_bot", None), "waited_revision", None) or {}).get(run_id)
            if callable(mark):
                mark(run_id, waited) if waited is not None else mark(run_id)
            log.info("Not publishing %s: no decision within its window; the review stays pending.", run_id)
            return
        outcomes = {
            "rejected": ("rejected", "rejected"),
            "regenerate": ("regenerate", None),   # the regeneration run takes the topic on
            "cancelled": ("failed", "failed"),
        }
        if decision not in outcomes or (self.db.get_approval(run_id) or {}).get("decision") != decision:
            log.warning("Ignoring review outcome %r for %s without a matching terminal decision.", decision, run_id)
            return
        run_status, topic_status = outcomes[decision]
        self.db.update_run(run_id, run_status)
        if topic_status:
            self.topic_engine.record_status(topic_id, topic_status, run_id=run_id)
        log.info("Not publishing %s: decision was '%s'.", run_id, decision)

    def _saved_feedback(self, run_id: str) -> dict[str, Any] | None:
        from src import render_note
        first = render_note.for_run(self.db, run_id)
        source = self.db.get_setting(VERSION_OF_PREFIX + run_id)
        if source is None:
            return first
        if first or not source or not self.db.earlier_version(run_id, source):
            raise ValueError("Cannot verify the original run for this topic. Check its version before resuming.")
        return {"from_run": source, "previous": (self.db.get_run(source) or {}).get("script_payload")}

    @contextlib.contextmanager
    def _resume_feedback(self, run_id: str):
        """A nested resume cannot inherit an unrelated note, even with no version link."""
        previous = getattr(self, "_operator_feedback", None)
        self._operator_feedback = self._saved_feedback(run_id)
        try:
            yield
        finally:
            self._operator_feedback = previous

    def resume_mode(self, run_id: str, dry_run: bool) -> bool:
        return resume_mode(self.db, run_id, dry_run)

    def resume_run(self, run_id: str, auto_approve: bool = False, dry_run: bool = False,
                   require_live: bool = False) -> Dict[str, Any]:
        """
        Continues a failed run from where it stopped, reusing its approved script and
        voiceover, so a late failure (e.g. rendering) doesn't mean paying for them again.
        """
        run = self.db.get_run(run_id)
        if not run:
            raise ResumeRefused(f"Unknown run '{run_id}'.")
        if run["status"] not in ("failed", "timed_out", "producing"):
            raise ResumeRefused(f"Run status '{run['status']}' can't be resumed.")
        try:
            self._saved_feedback(run_id)  # refuse a broken link before resetting an approval or changing status
        except ValueError as exc:
            raise ResumeRefused(str(exc)) from exc
        newer = self.db.newer_run(run_id)
        if newer:   # RC-LLMFAIL M3: the topic was made again since; resuming this run would make it twice
            notifications.close_key(self.db, f"fail:{run_id}")
            raise ResumeRefused(made_again_refusal(self.db, newer))
        run_dir = OUTPUT_DIR / run_id
        if not run_dir.is_dir():
            raise ResumeRefused(f"Run folder {run_dir} no longer exists.")
        dry_run = resume_mode(self.db, run_id, dry_run)
        self.documentary_follows = False   # a resumed Reel's review goes to the launcher (item 5)
        topic = self.topic_engine.get_topic_by_id(run["topic_id"])
        previous_status = "published" if topic["times_published"] else "queued"
        outage = notifications.outage_of(self.db, run_id)   # as they were, should a Wikimedia hold stop it (rc89)
        chain = self.db.get_setting(REGENERATIONS_PREFIX + run_id) or ""
        from src.publication_lock import publication_lock
        from src.topic_updates import as_claimed
        with publication_lock(self.db.db_path, "topic-images:" + topic["id"]):
            self.db.update_run(run_id, "producing")
            claim_run(self.db, run_id)
            self.db.reset_approval(run_id)  # the new version waits for its own decision
            self.topic_engine.record_status(topic["id"], "in_production", run_id=run_id)
            topic = as_claimed(self.topic_engine, topic)   # rc103: as run_cycle's
        self._outage_records_at_start(run_id, topic["id"])
        _begin_audit(self.db, run_id)   # QF-186: a resume is the run's next attempt
        notifications.resolve(self.db, *version_wait_items(self.db, topic["id"]))
        log.info("Resuming run %s", run_id)
        from src.ops import RunLog
        sink = RunLog(run_dir).start()
        try:
            with run_context(run_id), self._resume_feedback(run_id):
                result = self._produce_and_publish(topic, run_id, run_dir, auto_approve, dry_run, previous_status)
                notifications.settle_outage_streak(self.db, topic["id"])   # M4: a success ends the count
                # As run_cycle does: the progress card ends and the run's findings (the self-audit among them) are
                # filed. A resumed run skipped both, so its cards were never checked (2026-10-24).
                self._finish_progress(topic.get("title", run_id), run_id, success=True)
                self._collect_findings(run_id, run_dir, topic["id"])
        except worker_deadline.RunDeadlineExceeded as e:  # stopped at its deadline (_stop_at_deadline), files kept
            self._collect_findings(run_id, run_dir, topic["id"], error=f"RunDeadlineExceeded: {e}", outcome="timed_out")
            return {"status": "timed_out", "run_id": run_id, "topic_id": topic["id"]}
        except NoLicensedVoice as e:   # held, never voiced by an unlicensed provider (QF-127)
            card, self.progress_msg_id = getattr(self, "progress_msg_id", None), None
            held = self._hold_for_voice(run_id, topic["id"], topic["title"], e, card=card)
            self._collect_findings(run_id, run_dir, topic["id"], error=f"NoLicensedVoice: {e}", outcome="held")
            return held
        except ResearchHeld as e:   # rc89: a run stopped before its script, resumed while Wikimedia holds us
            # nothing was made: the run, its reason and its outage are as they were, so Re-render works as before
            if outage:
                notifications.note_outage(self.db, run_id, outage)
            waiting = self._stop_for_research(
                run_id, run_dir, topic["id"], topic["title"], e, topic_status=str(topic.get("status")),
                leave=("timed_out" if run["status"] == "timed_out" else "failed", run.get("error") or "", chain))
            self._waits_for_research(e.until, topic, again=run_id, resumed=True)
            return waiting
        except Exception as e:
            self.db.update_run(run_id, "failed", error=f"{type(e).__name__}: {e}")
            outage = self._topic_after_failure(run_id, topic["id"], e)   # L-3: an outage keeps its topic queued
            log.error("Run %s failed: %s", run_id, e)
            card_shown = False
            if getattr(self, "progress_msg_id", None):  # as in run_cycle: the progress card becomes the failure card
                try:
                    card_shown = bool(self.telegram_bot.finish_progress_card(self.progress_msg_id, topic["title"], run_id,
                                                                             success=False, error=str(e)))
                except Exception:
                    pass
                self.progress_msg_id = None
            # QF-186: a failed resume files its findings (the failure card's self-audit among them), as run_cycle does
            self._collect_findings(run_id, run_dir, topic["id"], error=f"{type(e).__name__}: {e}", outcome="failed")
            if not card_shown:
                _notice(self, self._failure_notice(run_id, e, outage), section="needs", key=f"fail:{run_id}", run=run_id,
                             actions=notifications.failure_actions(self.db, run_id))
            ping_healthcheck("/fail")
            raise
        finally:
            sink.stop()
            release_run(self.db, run_id)
        if result.get("status") == "regenerate":
            # Regenerate on a re-rendered run's review starts the new version, as it does after a first render
            # (production 2026-10-25: it was recorded and nothing followed).
            return self.regenerate_from(run_id, auto_approve=auto_approve, dry_run=dry_run, require_live=require_live)
        return result

    def regenerate_from(self, run_id: str, auto_approve: bool = False, dry_run: bool = False,
                        require_live: bool = False) -> Dict[str, Any]:
        """A new version of a run sent back with Regenerate, guided by the reason given on its card. The live
        preflight travels with it (a regeneration after a resume ran without it: review, 2026-10-25)."""
        run = self.db.get_run(run_id) or {}
        # Its place in its chain, kept (fix round 1: it was 1 again on a resumed run's review, one more paid version
        # per resume). At the limit nothing is made and it is said, as run_cycle does after its own review.
        count = regenerations_of(self.db, run_id) + 1
        if count > MAX_REGENERATIONS:
            log.warning("Regeneration limit reached for '%s'.", run.get("topic_id"))
            self.topic_engine.record_status(run.get("topic_id"), "failed", run_id=run_id)
            _notice(self, regeneration_limit_notice(self.db, run_id), section="needs", key=f"regen-limit:{run_id}",
                    run=run_id, actions=REGENERATION_LIMIT_ACTIONS)
            return {"status": "regenerate", "run_id": run_id}
        log.info("Regeneration requested; starting a fresh run for '%s'.", run.get("topic_id"))
        with regeneration_starting(self.db, run_id):   # rc84 item 6: its own start record, before the reason wait
            self._operator_feedback = self._await_reason(run_id)
            try:
                return self.run_cycle(run["topic_id"], auto_approve, dry_run, require_live,
                                      run.get("content_format") or "reel", count)
            finally:
                self._operator_feedback = None

    def _upright_photos(self, topic: Dict[str, Any]) -> set:
        """Photos stored turned over (fetched before 2026-10-25) are fetched again upright; returns those that could
        not be, which the run leaves out (src/photo_orientation.py). Never fails a run."""
        try:
            from src.photo_orientation import put_upright
            done, still = put_upright(self.visual_engine.assets_dir / topic["id"])
        except Exception as e:
            log.warning("Photo orientation check for %s did not run: %s", topic.get("id"), e)
            return set()
        if done:
            _notice(self, f"🔄 <b>Photos turned over</b> in {html.escape(topic.get('title') or topic['id'])}:\n"
                        + "\n".join("• " + html.escape(x) for x in done), section="info",
                    key=f"photos-turned:{topic['id']}")
        return still

    def _video_photos(self, topic: dict[str, Any]) -> tuple[list, set]:
        """(the photos a video of this topic can use, in order; the names left out because they are still turned
        over). A run's first step, and the same for a trial of the writer's picture list (photo_lines): photos never
        looked at are screened, turned ones are fetched upright or left out, and photos with text printed into them
        (a placard, a caption strip) are set aside, looked at once each."""
        still_turned = self._upright_photos(topic)   # before screening: a photo fetched again is screened as it is now
        self._screen_photos(topic)
        scene_media = self.visual_engine.get_scene_sequence(topic)
        if still_turned:  # never used turned over
            scene_media = [m for m in scene_media if Path(str(m)).name not in still_turned]
        scene_media = beat_images.without_burned_in_text(
            scene_media, topic.get("title", ""), config.MIN_SCENE_IMAGES, about=own_lettering.about(topic)
        )
        return scene_media, set(still_turned or ())

    def photo_lines(self, topic: dict[str, Any], scene_media: list | None = None) -> list[dict[str, str]]:
        """What the photos a video of this topic can use show, a line each (prevoice_lines.pool_descriptions): for
        the script writer's picture list. `scene_media`: the run's photos; None makes them as a run's first step
        does (_video_photos), for a trial that is no run (src/claude_compare.py)."""
        from src.prevoice_lines import pool_descriptions
        if scene_media is None:
            scene_media, _ = self._video_photos(topic)
        return pool_descriptions(self.visual_engine.assets_dir / topic["id"], scene_media)

    def _writer_list(self, topic: dict[str, Any], scene_media: list) -> list[dict[str, str]]:
        """The picture list for this run's writer: photo_lines, or [] while WRITER_PICTURE_INVENTORY is off. Never
        raises: a writer without the list writes as before."""
        if not config.WRITER_PICTURE_INVENTORY:
            return []
        try:
            return self.photo_lines(topic, scene_media)
        except Exception as e:  # noqa: BLE001 - the list is a help, never a reason to stop a run
            log.warning("The writer's picture list could not be made (%s); it writes without one.", e)
            return []

    def _screen_photos(self, topic: Dict[str, Any]) -> None:
        """Vision verdicts for the topic's photos that have none (src/image_review.py). Never fails a run:
        a photo left unscreened is simply not used."""
        try:
            from src.image_review import screen_unchecked
            screen_unchecked(topic, self.visual_engine.assets_dir / topic["id"])
        except Exception as e:
            log.warning("Photo screening for %s did not run: %s", topic.get("id"), e)

    def rerender_refusal(self, run_id: str) -> Optional[str]:
        """Why a failed run can't be re-rendered in place, or None. A failed run qualifies once its script has
        passed the fact check (src/resume_points.py): everything it completed after that is reused where its
        inputs are unchanged. A rejected run is regenerated with the reason given (its own rule, unchanged)."""
        from src.resume_points import worth_resuming
        run = self.db.get_run(run_id)
        if not run:
            return "That run is no longer recorded."
        if run["status"] not in REMAKE_STATUSES:
            return f"That run is {run['status'].replace('_', ' ')}, not failed or rejected."
        if run["status"] in ("rejected", "regenerate") and regeneration_limit_reached(self.db, run_id):
            # rc86 fix round 1, R2: Make again is a new version (remake_args); at the limit the worker made nothing
            return regeneration_limit_refusal(self.db, run_id)
        if run["status"] in ("rejected", "regenerate") and (short := new_version_short(self.db, run_id)):
            return f"A new version cannot be made now: {short}. Look for pictures first."
        if not (OUTPUT_DIR / run_id).is_dir():
            # round 3, L3: a run a late outage stopped held its topic for this Re-render; it can't be resumed now, so
            # the hold ends here and Render works, as this answer says
            notifications.release_hold(self.db, str(run.get("topic_id") or ""), run_id)
            return "That run's files are no longer kept; Render the topic again instead."
        newer = self.db.newer_run(run_id) if run["status"] in ("failed", "timed_out", "producing") else None
        if newer:   # RC-LLMFAIL M3: never a second making of a topic made again since (its item then closes)
            return made_again_refusal(self.db, newer)
        if run["status"] in ("rejected", "regenerate"):  # regenerate: sent back, and its new version never began
            if not run.get("master_video_path"):
                return "That run stopped before it had a video; Render the topic again instead."
            return research_wait_words(self.db, run)
        if not worth_resuming(OUTPUT_DIR / run_id, run):
            return "That run stopped before its script passed the fact check, so nothing it made is worth keeping; Render the topic again instead."
        return None

    def remake_args(self, run_id: str) -> List[str]:
        """How a run is made again: a failed one is resumed in place; a rejected one is regenerated with the
        reason you gave (a new run that carries the old one's voiceover and clips over)."""
        run = self.db.get_run(run_id) or {}
        if run.get("status") not in ("rejected", "regenerate"):
            return []
        return ["--regenerate-from", run_id, "--topic-id", str(run.get("topic_id") or "")]

    # ------------------------------------------------------------ posting a dry-run result for real
    def post_now(self, run_id: str) -> str:
        """Post for real at once (operator, 2026-10-24): the Reel now, its carousel booked after it. For a run
        already booked into a slot, the booking is posted now and its TikTok re-timed after it."""
        run = self.db.get_run(run_id) or {}
        if run.get("status") != "scheduled":
            return self.promote_run(run_id, now=True)
        booking = next((p for p in self.db.list_scheduled_posts(("pending", "blocked"), run_id=run_id) if p["kind"] == "reel"), None)
        if booking is None:
            return "⚡ No pending Reel booking for that run."
        from src.release import ReleaseBlocked
        try:   # the checks: nothing is uploaded yet, so any failure here means it was not posted
            self._ask_second_check(run)
            self._require_release(run, dry_run=False, retry_now=True)
        except ValueError as e:
            return self._blocked_reply("⚡", run_id, e)
        except Exception as e:  # noqa: BLE001 - the checker or network: nothing was posted, the booking stands
            return f"⚡ Not posted: it could not be checked just now ({html.escape(_error_words(e))}). Try again later."
        try:   # the upload: from its claim on, a failure means the outcome is unknown, never "not posted"
            res = self._publish_booking(booking["id"], run_id, dry_run=False,
                                        previous_status="published" if run.get("times_published") else "queued")
        except ReleaseBlocked as e:
            return self._blocked_reply("⚡", run_id, e)
        except Exception as e:  # noqa: BLE001
            if (self.db.get_run(run_id) or {}).get("status") != "publish_unknown":
                return f"⚡ Not posted: {html.escape(_error_words(e))}"
            self._unknown_booking(booking, e)
            from src.posting_view import where_unsure
            return ("⚡ <b>Outcome unknown</b>: the upload started and no answer came "
                    f"({html.escape(_error_words(e))}). Check {where_unsure(self.db, run_id)} before trying again, so "
                    "nothing posts twice; then answer It posted or It didn't post.")
        now = datetime.now(timezone.utc)
        self.db.update_scheduled_post(booking["id"], res["status"], detail={
            "error": res.get("publish_result", {}).get("error"), "posted_at": now.isoformat()})
        if res.get("status") != "published":
            return f"⚡ Publishing ended with status '{html.escape(str(res.get('status')))}'; see the receipt above."
        for other in self.db.list_scheduled_posts(("pending",), run_id=run_id):
            if other["kind"] in post_schedule.TIMED_FOLLOWERS:   # its TikTok, timed from now
                _write_booking(self.db, other["id"], "pending", expect=other.get("status"),
                               due_at=post_schedule.follower_time(other["kind"], now).astimezone(UTC).isoformat())
        # Its carousel's slot counts from now, when the Reel really posted (post_schedule.carousel_reel): the
        # booking's confirmation named one counted from the Reel's slot (operator, 2026-11-03)
        carousels = [p for p in self.db.list_scheduled_posts(("waiting",), run_id=run_id) if p["kind"] == "carousel"]
        then = f"; {html.escape(self._carousel_words(carousels[-1], now, now)[1])}" if carousels else ""
        return f"⚡ <b>{html.escape(self.db.run_label(run_id))}</b> is posted{then}."

    def _carousel_words(self, post: dict[str, Any], now: datetime, reel_slot: datetime) -> tuple[str, str]:
        """What a reply says of a waiting carousel (rc86: the approval receipt and Post now named
        post_schedule.first_carousel_slot, a slot the carousel plan may give to another carousel): the slot the plan
        gives it (posting_view.carousel_receipt, the answer Posting, Slots and the slot loop share), or why it has
        none. `reel_slot`: its Reel's slot, or `now` when the Reel has posted. Returns (what follows "🖼 Carousel" on
        a booking's receipt, the same as a clause of a reply)."""
        from src.posting_view import AFTER_REEL, carousel_reach, carousel_receipt
        car, why = carousel_receipt(self.db, post["id"], now, self._may_post)
        first = post_schedule.first_carousel_slot(post_schedule.carousel_reel(self.db, post)[1], now=reel_slot,
                                                  slots=cadence.carousel_slots(self.db))
        gap = f"{config.CAROUSEL_GAP_HOURS:g} h"
        if car:
            at = post_schedule.fmt(car)
            reach = carousel_reach(self.db, slot=car)      # as its slot will post it
            only = f", {reach}" if reach else ""
            return (f": {at} (" + (f"its first carousel slot {gap} after the Reel)" if car == first else
                                   "the first carousel slot free for it)") + only, f"the carousel {at}{only}")
        if why:
            return f" {why}", f"its carousel is {why}"
        if first:   # nothing is held against it and no slot is named: as Posting says it
            return f": {AFTER_REEL}", f"the carousel {AFTER_REEL}"
        # only when booked again too late (its Reel posted days ago and its last carousel slot has passed)
        passed = (f"last carousel slot ({config.CAROUSEL_MAX_AGE_DAYS:g} days after the Reel, or its first slot {gap} "
                  "after it) has passed, so it won't post")
        return f": its {passed}", f"its carousel's {passed}"

    def _blocked_reply(self, icon: str, run_id: str, exc: Exception, verb: str = "posted") -> str:
        """A release refusal in plain words, with what can work (QF-110): trying again re-runs the same checks."""
        from src.posting_view import BLOCKED_NEXT
        reasons = self._block_reasons(run_id, exc)
        from src.release import ReleaseBlocked
        return (f"{icon} Not {verb}: " + "; ".join(html.escape(r) for r in reasons)
                + ("\n\n" + BLOCKED_NEXT if isinstance(exc, ReleaseBlocked) else ""))

    def prepare_new_version(self, run_id: str) -> str | None:
        """For "Make a new version" on a blocked booking (QF-110), or on a finished run that is not booked and is held
        only because it was approved before the review proof existed (posting_view.legacy_new_version, TG G1 round
        3c): its bookings are cancelled and the run is sent
        back for a new version (status regenerate: Re-render makes it from this one, reusing what was paid for, and
        it comes to review). Returns why not, or None. Every refusal comes before anything is changed: never for a
        run whose Reel may be live (being uploaded, posted, or its outcome unknown: It posted / It didn't post
        decides that), nor while a run is being made."""
        run = self.db.get_run(run_id) or {}
        posts = self.db.list_scheduled_posts(("pending", "waiting", "blocked"), run_id=run_id)
        from src.rehearsal import would_not_post
        blocked = [p for p in posts if p["kind"] == "reel" and (p["status"] == "blocked"
                   or p["status"] == "pending" and would_not_post(self.db, p["id"]))]   # rc98: found before its slot
        from src.posting_view import legacy_new_version
        held_unbooked = not blocked and legacy_new_version(self.db, run_id)   # TG G1 round 3c
        if not blocked and not held_unbooked:
            return "That episode has no blocked booking."
        if run.get("status") not in ("scheduled", "approved", "simulated") or any(
                x.get("status") in ("published", "unknown") for x in self.db.list_publications(run_id)):
            return ("Its Reel may already be live (it was uploaded, or its outcome is unknown), so no new version is "
                    "made: check the platforms first.")
        if regeneration_limit_reached(self.db, run_id):   # rc86 fix round 1, R1: the worker would refuse it later
            return regeneration_limit_refusal(self.db, run_id, booked=bool(blocked))
        if short := new_version_short(self.db, run_id):   # rc93: before its booking is given up
            return f"A new version cannot be made now: {short}. Look for pictures first; nothing was changed."
        if self.db.get_active_progress() is not None:
            return "A run is being made now; make the new version when it has finished."
        if waits := research_wait_words(self.db, run):
            return waits
        if self._cancel_bookings(run_id, "replaced by a new version") is None:   # QF-69: began to post meanwhile
            return ("Its Reel may already be live (it was uploaded, or its outcome is unknown), so no new version is "
                    "made: check the platforms first.")
        self.db.set_setting(PROMOTED_PREFIX + run_id, "")
        # The reason the regeneration acts on, recorded now, so it never waits for a reason chip that is not coming
        reasons = ((blocked[0].get("detail") or {}).get("reasons")
                   or [r for r in [would_not_post(self.db, blocked[0]["id"])] if r] if blocked
                   else ["Approved before the review proof existed; made again for a fresh review"])
        facts = any(str(r).startswith("Fact check") for r in reasons)
        self.db.set_setting(f"decision_reason:{run_id}", json.dumps({
            "reason": "facts" if facts else "other", "decision": "regenerate",
            "text": "" if facts else ("Blocked at its posting slot: " if blocked else "Held before posting: ")
            + "; ".join(map(str, reasons))[:500]}))
        self.db.update_run(run_id, "regenerate")
        return None

    def _cancel_bookings(self, run_id: str, reason: str, follower_reason: str | None = None) -> int | None:
        """A Reel's open bookings cancelled in one transaction with the check that nothing of it has begun to post
        (db.cancel_reel_bookings); None when it refused. The upload's claim checks the booking in its own transaction
        (db.claim_publication(booking=)), so the two are serialized by the database: a cancel during the release
        checks before the claim (the upload lock is held then, nothing posted) cancels, and the upload stops; a cancel
        after the claim is refused. QF-69: the cancel read the bookings and then wrote "cancelled" over them, so an Undo
        or a cancel tapped while the Reel was being posted called it cancelled and "a post candidate again"; and a pass
        that had read the booking posted it anyway."""
        cancelled = self.db.cancel_reel_bookings(run_id, reason, follower_reason=follower_reason)
        if cancelled:   # rc102: the carousel held for a correction went too, so its message asks for nothing any more
            from src import notifications
            notifications.resolve(self.db, f"slide-fix:{run_id}")
        return cancelled

    def cancel_post(self, post_id: int) -> str:
        """Cancels a booking (operator, 2026-10-24). A Reel's carousel and TikTok go with it, and the run is a post
        candidate again; any other booking goes alone."""
        from src import slide_fix
        post = next((p for p in self.db.list_scheduled_posts(("pending", "waiting", "blocked", PHOTO_POSTING, "failed"))
                     if p["id"] == int(post_id) and (p["status"] != "failed" or slide_fix.is_held(p))), None)
        if post is None:
            return "⏹ That booking is no longer pending."
        run_id = post["run_id"]
        if slide_fix.is_held(post):   # rc102: held for a correction of its slides, which waits for it
            from src.posting_view import carousel_again
            return slide_fix.cancel(self, run_id) or (
                f"⏹ Carousel booking cancelled for {html.escape(self.db.run_label(run_id))}. "
                f"{html.escape(carousel_again(self.db, run_id))}")
        if post["kind"] != "reel":
            # QF-69b: one compare-and-set with the poster's claim (db.cancel_photo_booking), never a blind write
            cancelled = (self.db.cancel_photo_booking(post["id"]) if hasattr(self.db, "cancel_photo_booking") else
                         _write_booking(self.db, post["id"], "cancelled", detail={"reason": "cancelled by the operator"},
                                        expect=post.get("status")))
            if cancelled is None:
                from src.posting_view import NOT_CANCELLED_PHOTOS
                return NOT_CANCELLED_PHOTOS.format(name=PHOTO_UPLOAD_NAME.get(post["kind"], post["kind"]))
            if not cancelled:   # settled between the read and the cancel
                return "⏹ That booking is no longer pending."
            name = PHOTO_UPLOAD_NAME.get(post["kind"], post["kind"])
            again = ""
            if post["kind"] == "carousel":
                from src.posting_view import carousel_again
                again = " " + html.escape(carousel_again(self.db, run_id))
            return (f"⏹ {name[:1].upper() + name[1:]} booking cancelled for "
                    f"{html.escape(self.db.run_label(run_id))}.{again}")
        was = (self.db.get_run(run_id) or {}).get("status")
        cancelled = self._cancel_bookings(run_id, "cancelled by the operator", follower_reason=CANCELLED_WITH_REEL)
        if cancelled is None:
            from src.posting_view import NOT_CANCELLED
            return NOT_CANCELLED
        if not cancelled:   # settled between the read and the cancel
            return "⏹ That booking is no longer pending."
        self.db.set_setting(PROMOTED_PREFIX + run_id, "")
        run = self.db.get_run(run_id) or {}
        if was == "scheduled" and run.get("status") == "simulated":
            self.topic_engine.record_status(run.get("topic_id"), "queued", run_id=run_id)
        from src.fb_text_post import stays
        text_post, _ = stays(self.db, run_id)   # review C2: said on the receipt; its card and Posting have its Cancel
        also = f" {html.escape(text_post)}" if text_post else ""
        from src.short_upload import copies
        if any(c["state"] == "private" for c in copies(self.db, run_id)):
            also += " Its Short stays private on YouTube."
        label = html.escape(self.db.run_label(run_id))
        # QF-195: "a post candidate again" only when Post for real would offer it (the one check every surface uses);
        # a gate-held Reel was promised a promotion the next screen refused
        from src.control import _postable, _promotion_problem
        if _postable(run, self.db):
            return f"⏹ Booking cancelled: {label} is a post candidate again." + also
        why = _promotion_problem(run, self.db) if run.get("status") == "simulated" else None
        return f"⏹ Booking cancelled: {label}. Nothing is booked for it" + (
            f"; it is not offered for posting: {html.escape(why.rstrip('.'))}" if why else "") + "." + also

    def move_post(self, post_id: int, revision: str | None = None) -> str:
        """⏭ Book again: a Reel held at its slot is booked into the next free slot, its TikTok with it. `revision`: the
        booking's time as the button showed it (posting_view.booking_revision), so a replayed or doubled tap books it
        once (QF-197). A booked Reel's time is changed on its own page (src/own_time.py)."""
        post = next((p for p in self.db.list_scheduled_posts(("pending", "blocked"))
                     if p["id"] == int(post_id) and p["kind"] == "reel"), None)
        if post is None:
            return "⏭ That Reel booking is no longer pending."
        from src.posting_view import booking_revision
        if post["status"] == "pending":
            return self._already_moved(post)
        if revision is not None and booking_revision(post["due_at"]) != revision:
            return ("⏭ Not booked again: that button is from an older page, and the checks hold this Reel. "
                    "Nothing was changed.")
        # r5: booked again only when what held it no longer does (a release that fixes it, lander ruling 2026-12-19),
        # checked now with the checks its slot runs; else it stays as it is
        why = self._rebook_problem(post)
        if why:
            return f"⏭ Not booked again: {html.escape(why)}"
        now = datetime.now(UTC)
        after = max(post_schedule._parse(post["due_at"]) or now, now) + timedelta(minutes=1)
        with self._choosing_a_slot():
            slot = self._reel_slot(post["run_id"], after, self._booked_reel_days(
                post["id"], (self.db.get_run(post["run_id"]) or {}).get("topic_id") or "", post["run_id"]))
            written = _write_booking(self.db, post["id"], "pending", due_at=slot.astimezone(timezone.utc).isoformat(),
                                     expect="blocked", expect_due=post["due_at"],   # QF-69, QF-197: booked once
                                     detail={"rebooked_from": "blocked", "was": post.get("detail") or {}})
        if not written:
            moved = next((p for p in self.db.list_scheduled_posts(("pending",)) if p["id"] == post["id"]), None)
            return self._already_moved(moved) if moved else "⏭ That Reel booking is no longer pending."
        for other in self.db.list_scheduled_posts(("pending",), run_id=post["run_id"]):
            if other["kind"] in post_schedule.TIMED_FOLLOWERS:   # its TikTok moves with it
                _write_booking(self.db, other["id"], "pending", expect=other.get("status"),
                               due_at=post_schedule.follower_time(other["kind"], slot).astimezone(UTC).isoformat())
        lines = self._rebook_tiktok(post["run_id"], slot)
        notifications.resolve(self.db, f"post-held:{post['id']}")   # its "Not posted" item: booked again now
        if (self.db.get_run(post["run_id"]) or {}).get("status") in ("approved", "failed"):
            self.db.update_run(post["run_id"], "scheduled")
        return (f"⏭ {html.escape(self.db.run_label(post['run_id']))} booked again for "
                f"{html.escape(post_schedule.fmt(slot))}." + "".join(f"\n{html.escape(x)}" for x in lines))

    REBOOKABLE = ("scheduled", "approved", "failed")   # the run statuses a held booking leaves (review F1)
    REEL_CHANNELS = ("upload-post", "instagram-graph", "facebook-page", "reel-retry")   # a Reel's publication rows

    def _rebook_problem(self, post: dict[str, Any]) -> str:
        """Why a blocked Reel booking cannot be booked again now, or "": the approval's binding, then the envelope
        its slot would send (publisher.build_envelope: the approved text, its checks and credits), as the slot runs
        them. Nothing is sent."""
        from src.release import ReleaseBlocked
        run = self.db.get_run(post["run_id"]) or {}
        if not run.get("master_video_path"):
            return "its run has no rendered video"
        # never a second upload (review F1): publish_run's own guard reads these statuses, and a booking set pending
        # again would post at its slot what already posted, or what may have
        answer = self.db.UPLOAD_ANSWER_CHANNEL   # your It posted / It didn't post answer (db.settle_upload_answer)
        reel = [pub for pub in self.db.list_publications(post["run_id"])
                if set(str(pub.get("channel") or "").split("+")) & set(self.REEL_CHANNELS + (answer,))]
        last: dict[Any, Any] = {}   # each channel's latest; It didn't post settles every upload not known before it
        for pub in reel:
            if pub.get("channel") == answer and pub.get("status") == self.db.NOT_POSTED:
                last = {channel: status for channel, status in last.items() if status not in ("unknown", "publishing")}
            elif pub.get("channel") != answer:
                last[pub.get("channel")] = pub.get("status")
        if (run.get("status") not in self.REBOOKABLE or any(pub.get("status") == "published" for pub in reel)
                or {"unknown", "publishing"} & set(last.values())):
            return ("its Reel has posted, or its upload's outcome is not known yet, so booking it again could post "
                    "it twice: see its Posting page")
        broken = self._binding_problem(post["run_id"])
        if broken:
            return broken
        try:
            self.publisher.build_envelope(post["run_id"], Path(run["master_video_path"]),
                                          Path(run.get("thumbnail_cover_path") or run["master_video_path"]),
                                          Path(run.get("thumbnail_grid_path") or run["master_video_path"]),
                                          run.get("script_payload") or {})
        except (ReleaseBlocked, ValueError) as e:
            return _unprefixed(e)
        return ""

    def _rebook_tiktok(self, run_id: str, slot: datetime) -> list[str]:
        """The TikTok of a blocked Reel booked again: one still booked moved with it; one cancelled meanwhile ("the
        Reel did not post") is booked again after its new slot, as _book_followers books it, never a second time
        beside one still booked or posted."""
        live = {p["kind"] for p in self.db.list_scheduled_posts(("pending", "waiting", "published", "unknown",
                                                                  "posting"), run_id=run_id)}
        return [] if "tiktok" in live else self._book_tiktok(self.db.get_run(run_id) or {}, slot)

    def _already_moved(self, post: dict[str, Any]) -> str:
        try:
            when = post_schedule.fmt(post_schedule.booking_time(post["due_at"]))
        except ValueError:
            when = "a time that cannot be read"
        return (f"⏭ Already moved: {html.escape(self.db.run_label(post['run_id']))} is booked for "
                f"{html.escape(when)}. Nothing was changed.")

    def retry_post(self, post_id: int) -> str:
        """Re-sends a partially published carousel to the platform(s) that failed, under a fresh idempotency key, so
        the platform that posted is never sent twice (operator, 2026-10-24: a post went to Facebook but not
        Instagram, and the only choice was to leave it)."""
        post = next((p for p in self.db.list_scheduled_posts(("unknown", "failed", PHOTO_POSTING))
                     if p["id"] == int(post_id)), None)
        if post is not None and post["kind"] == "fb_gallery" and post["status"] != PHOTO_POSTING:
            from src import fb_gallery
            return fb_gallery.retry(self, post, datetime.now(UTC))
        if post is None or post["kind"] not in ("carousel", "fb_gallery"):
            return "🔁 Nothing to retry for that booking."
        if post["status"] == PHOTO_POSTING:   # QF-69b: a retry (or its slot) is uploading it now
            return RETRY_BUSY
        detail = dict(post.get("detail") or {})
        from src.posting_view import answer_first, photo_failed_platforms
        if post["kind"] == "carousel" and (first := answer_first(self.db, post)):
            return f"🔁 Not retried: {html.escape(first)}"
        failed = photo_failed_platforms(detail)   # the one reader: Retry's confirmation names the same (QF-167)
        if not failed:
            return "🔁 That booking's failed platform is not recorded; nothing was retried."
        # Never a blind repeat (operator, 2026-10-24): a retry whose outcome is unknown may have posted, so the
        # platform is checked by hand before another; and two retries are the most a booking gets.
        last = detail.get("last_retry") or {}
        if last.get("status") == "unknown":
            return ("🔁 The last retry's outcome is unknown (the upload started, the answer never came): check the "
                    "platform before retrying, so nothing posts twice.")
        if int(detail.get("retries") or 0) >= 2:
            return "🔁 This booking has been retried twice; it is not retried again automatically."
        from src.posting_view import carousel_feed_refusal
        feed = carousel_feed_refusal(self.db, post)   # cand14 review S5: one non-Reel Facebook feed post a day
        if feed:
            return f"🔁 Not retried: {html.escape(feed)}"
        slides = [f for f in post["files"] if Path(f).exists()]
        if not slides:
            return "🔁 The slides to retry are no longer on disk."
        run = self.db.get_run(post["run_id"]) or {}
        try:
            caption, comment = self._carousel_request(post["run_id"], run.get("script_payload") or {}, slides)
        except ValueError as e:   # its caption is not the one the review card showed (QF-43)
            return f"🔁 Not retried: {html.escape(str(e))}"
        broken = self._binding_problem(post["run_id"])
        if broken:   # QF-114: a retry posts only the review you approved
            return f"🔁 Not retried: {html.escape(broken)}."
        attempt = int(detail.get("retries") or 0) + 1
        platforms = sorted(failed)
        with self._photo_claim(post, retry=True) as claimed:
            if not claimed:   # QF-69b: another retry (a second tap) has begun, or the booking changed since it was read
                return RETRY_BUSY
            res = self.publisher.publish_photos(post["run_id"], run.get("topic_id"), post["kind"], slides,
                                                caption=caption, platforms=platforms,
                                                retry_tag=f"retry{attempt}-{'-'.join(platforms)}",
                                                **({"first_comment": comment} if comment else {}))
            new_detail = dict(detail, retries=attempt,
                              last_retry={k: res.get(k) for k in ("status", "error", "post_urls")})
            if res.get("status") == "published":
                new_detail["failed"] = {}
                _write_booking(self.db, post["id"], "published", detail=new_detail, expect=PHOTO_POSTING)
                label = html.escape(self.db.run_label(post["run_id"]))
                return f"🔁 {', '.join(platforms)} retried for {label}: posted."
            known = {**(res.get("failed") or {}), **(res.get("ok") or {})}
            unsure = res.get("status") == "unknown" and not set(platforms) <= set(known)
            if known and not unsure:   # rc102: it reached some of them, and each is known: only the rest is left to retry
                new_detail.update(failed=dict(res.get("failed") or {}), ok={**(detail.get("ok") or {}),
                                                                         **(res.get("ok") or {})})
                new_detail["last_retry"]["status"] = "failed"
            # ... else one that never answered is asked about, also when the first upload had failed outright
            _write_booking(self.db, post["id"], "unknown" if res.get("status") == "unknown" else post["status"],
                           detail=new_detail, expect=PHOTO_POSTING)
        return f"🔁 Retry on {', '.join(platforms)} ended with status '{html.escape(str(res.get('status')))}': {html.escape(str(res.get('error') or '')[:200])}"

    @contextlib.contextmanager
    def _photo_claim(self, post: dict[str, Any], retry: bool = False):
        """Claims a carousel or card booking for its upload (QF-69b), yielding whether this caller may upload.
        The claim is a compare-and-set from the status the caller read to "posting", taken just before the upload
        under the booking's own OS lock, which is held until the outcome is written: a cancel before the claim wins
        and nothing is uploaded; a cancel after it is refused (db.cancel_photo_booking), and the outcome is written
        over the claim only (expect="posting"), so "published" never replaces "cancelled". A claim whose holder died
        mid-upload is found by _recover_photo_claims (its lock is free) and settled as "unknown", never re-sent."""
        from src.publication_lock import PHOTO_CLAIM_LOCK, publication_lock
        db_path = getattr(self.db, "db_path", None)
        with contextlib.ExitStack() as stack:
            try:
                if db_path is not None:
                    stack.enter_context(publication_lock(db_path, PHOTO_CLAIM_LOCK + str(post["id"])))
            except ValueError:   # its upload is under way in another process (or thread)
                claimed = False
            else:
                guard = {"when": _scheduled_claim} if _SCHEDULED_PASS.get() and not retry else {}
                claimed = _write_booking(self.db, post["id"], PHOTO_POSTING, **guard, expect=post.get("status"),
                                         expect_due=post.get("due_at") or "", detail=dict(
                    post.get("detail") or {}, claim={"at": datetime.now(timezone.utc).isoformat(), "retry": retry}))
            yield claimed

    def _release_unsent_rows(self, post: dict[str, Any]) -> None:
        """A carousel claimed for some of its platforms only (posting_view.SENT_TO on its booking: a slot on a day
        that is not a Facebook carousel day) gives up the ledger rows its booking holds for the others. Their copy
        is never sent, by this upload or by a retry, so it must not count against a later post there: a Facebook
        text post or photo card reads the facts Facebook was shown (content_ledger.unused_facts). Rows of a
        platform it is sent to are not touched, nor any row of a carousel sent to all, nor a published row.
        Written at the claim, before the request, and again when an interrupted claim is settled
        (_recover_photo_claims): no stop leaves such a row live. Never raises (logged): the post goes on."""
        from src.posting_view import SENT_TO
        sent = (post.get("detail") or {}).get(SENT_TO)
        unsent = [p for p in post_schedule.CAROUSEL_PLATFORMS if p not in sent] if sent else []
        if post.get("kind") != "carousel" or not unsent:
            return
        try:
            with self.db._conn() as conn:
                conn.execute("DELETE FROM content_ledger WHERE post_key = ? AND state = 'booked' AND platform IN "
                             f"({','.join('?' * len(unsent))})", (f"{post['run_id']}:carousel", *unsent))
        except Exception:   # noqa: BLE001 - as content_ledger.record_booked: a record never stops a post
            log.exception("Content ledger: the rows of the copies carousel %s was not sent could not be released.",
                          post["id"])

    def _recover_photo_claims(self) -> None:
        """A carousel or card booking left "posting" by a process that ended mid-upload (its lock is free) is set
        "unknown" (QF-69b): some platforms may be live, so it is never sent again by itself, and you are
        asked to check, as for any upload whose answer never came. One still being uploaded (its lock held) is left."""
        from src.publication_lock import PHOTO_CLAIM_LOCK, exclusive
        db_path = getattr(self.db, "db_path", None)
        if db_path is None:
            return
        for post in self.db.list_scheduled_posts((PHOTO_POSTING,)):
            with exclusive(db_path, PHOTO_CLAIM_LOCK + str(post["id"])) as mine:
                if not mine:
                    continue
                detail = dict(post.get("detail") or {})
                claim = detail.pop("claim", None) or {}
                error = "the upload was interrupted before its answer came"
                if claim.get("retry"):   # retry_post then refuses a blind repeat
                    detail.update(retries=int(detail.get("retries") or 0) + 1,
                                  last_retry={"status": "unknown", "error": error})
                if not _write_booking(self.db, post["id"], "unknown", expect=PHOTO_POSTING,
                                      detail=dict(detail, error=error, tried_at=claim.get("at"))):
                    continue
                self._release_unsent_rows(post)   # a claim that ended before it released them
            name = PHOTO_UPLOAD_NAME.get(post["kind"], post["kind"])
            log.warning("Booking %s (%s, %s) was left posting by an upload that ended without an answer; "
                        "outcome unknown.", post["id"], post["kind"], post["run_id"])
            from src.posting_view import unknown_answer
            post = {**post, "status": "unknown", "detail": detail}
            where, answer = unknown_answer(post, self.db)   # cand14 review N1: its own platform and its own answer
            _notice(self, f"⚠️ <b>Not sure the {name} posted</b> for {html.escape(self.db.run_label(post['run_id']))} "
                          f"({error}). Not retried, to avoid a duplicate post. Check {where}.", section="needs",
                    key=f"post-failed:{post['id']}", run=post["run_id"],
                    actions=answer + self._episode_action(post["run_id"]))

    def _reel_failed_platforms(self, run_id: str) -> Tuple[List[str], int]:
        """The platforms a Reel did not reach and its retries so far (posting_view.reel_failed_platforms, the one
        reader: the Retry Reel confirmation names the same platforms)."""
        from src.posting_view import reel_failed_platforms
        return reel_failed_platforms(self.db, run_id)

    @staticmethod
    def facebook_video_id(db, run_id: str) -> Optional[str]:
        """The posted Facebook Reel's video id, from its link in the publication receipts."""
        for pub in db.list_publications(run_id):
            try:
                url = (json.loads(pub.get("response_payload_json") or "{}").get("post_urls") or {}).get("facebook") or ""
            except ValueError:
                continue
            m = re.search(r"/(?:reel|videos)/(\d+)", str(url))
            if m and pub.get("status") == "published":
                return m.group(1)
        return None

    def add_facebook_captions(self, run_id: str) -> str:
        """Uploads the run's caption file (its SRT, the same words as the burned-in captions) to its posted
        Facebook Reel as closed captions (operator, 2026-10-25: try Meta's caption endpoint on a posted Reel)."""
        from src.publisher import FacebookPageReelsPublisher, NotConfigured, PublishFailed
        run = self.db.get_run(run_id) or {}
        video_id = self.facebook_video_id(self.db, run_id)
        if not video_id:
            return "💬 No posted Facebook Reel is recorded for that run."
        master = Path(run.get("master_video_path") or "")
        srt = master.with_suffix(".srt")
        if not srt.is_file():
            return f"💬 The run's caption file ({html.escape(srt.name)}) is no longer kept."
        broken = self._binding_problem(run_id, require_approval=True)
        if broken:   # QF-114: only the review you approved goes up
            return f"💬 Captions not added: {_held_words(broken, live=True, any_reason=True)}"
        try:
            res = FacebookPageReelsPublisher().upload_captions(video_id, srt)
        except NotConfigured:
            log.warning("Facebook captions need META_ACCESS_TOKEN and META_PAGE_ID in the environment file.")
            return "💬 Not added: Facebook captions need a sign-in that is not set up yet. Ask for it to be added."
        except PublishFailed as e:
            self.db.record_upkeep(run["topic_id"], run_id, "facebook:captions", "failed", {"error": graph_reason(e)})
            return f"💬 Facebook did not take the captions: {html.escape(graph_reason(e))}"
        self.db.record_upkeep(run["topic_id"], run_id, "facebook:captions", "published",
                                   {k: v for k, v in res.items() if k != "result"})
        return (f"💬 Captions added to the Facebook Reel ({'replaced' if res.get('replaced') else 'new'}, "
                f"{res['locale']}). Check them with the CC button on the Reel.")

    def _facebook_finishing(self, run_id: str) -> None:
        """The chosen cover and the closed captions on a Reel just posted to Facebook, automatically (operator,
        2026-10-27: the cover button worked; make it automatic). Best-effort: a refusal is alerted once and the
        episode keeps its buttons; it never touches the post itself. Skipped where either is already done."""
        if not self.facebook_video_id(self.db, run_id):
            return
        from src.publisher import FacebookPageReelsPublisher
        if not FacebookPageReelsPublisher().configured():
            return  # no Page token: the episode's buttons say what to add
        done = {p.get("channel") for p in self.db.list_publications(run_id) if p.get("status") == "published"}
        problems = []
        for channel, action, ok in (("facebook:cover", self.set_facebook_cover, "🖼 Cover set"),
                                    ("facebook:captions", self.add_facebook_captions, "💬 Captions added")):
            if channel in done:
                continue
            try:
                reply = action(run_id)
            except Exception as e:  # never costs the Reel anything
                reply = f"{channel}: {type(e).__name__}: {str(e)[:200]}"
            if not reply.startswith(ok):
                problems.append(reply)
        if problems:
            # What did not happen and what to do, not Graph's whole reply with its URL (operator, 2026-10-27)
            _notice(self, f"⚠️ <b>Facebook finishing</b> for {html.escape(self.db.run_label(run_id))}\n\n"
                        "The Reel posted fine; this extra step on Facebook did not:\n" + "\n".join(problems)
                        + "\n\nTry it again from the episode: 🗓 Posting, its number, then the button.", section="info",
                    run=run_id, key=f"fb-finishing:{run_id}")

    def set_facebook_cover(self, run_id: str) -> str:
        """Sets the run's chosen cover (thumbnail_cover.jpg, 9:16 as the Reel) on its posted Facebook Reel."""
        from src.publisher import FacebookPageReelsPublisher, NotConfigured, PublishFailed
        run = self.db.get_run(run_id) or {}
        video_id = self.facebook_video_id(self.db, run_id)
        if not video_id:
            return "🖼 No posted Facebook Reel is recorded for that run."
        cover = Path(run.get("thumbnail_cover_path") or Path(run.get("master_video_path") or "").parent / "thumbnail_cover.jpg")
        if not cover.is_file():
            return f"🖼 The run's cover ({html.escape(cover.name)}) is no longer kept."
        broken = self._binding_problem(run_id, require_approval=True)
        if broken:   # QF-114: only the review you approved goes up
            return f"🖼 Cover not set: {_held_words(broken, live=True, any_reason=True)}"
        try:
            res = FacebookPageReelsPublisher().set_cover(video_id, cover)
        except NotConfigured:
            log.warning("The Facebook cover needs META_ACCESS_TOKEN, and META_PAGE_ID or UPLOAD_POST_FACEBOOK_PAGE_ID, "
                        "in the environment file.")
            return "🖼 Not set: the Facebook cover needs a sign-in that is not set up yet. Ask for it to be added."
        except PublishFailed as e:
            self.db.record_upkeep(run["topic_id"], run_id, "facebook:cover", "failed", {"error": graph_reason(e)})
            return f"🖼 Facebook did not take the cover: {html.escape(graph_reason(e))}"
        self.db.record_upkeep(run["topic_id"], run_id, "facebook:cover", "published",
                                   {k: v for k, v in res.items() if k != "result"})
        return "🖼 Cover set on the Facebook Reel. It can take a few minutes to show; check the Reel on the Page."

    @staticmethod
    def youtube_short_id(db, run_id: str) -> Optional[str]:
        """The video id of the run's posted YouTube Short, from its recorded link."""
        from src.short_cover import video_of
        return video_of(db, run_id)

    def set_youtube_thumbnail(self, run_id: str) -> str:
        """The button: sets the run's chosen cover as its posted Short's thumbnail now. A Short gets it by itself
        (src/short_cover.py); this is for an older one, and for one YouTube did not take."""
        from src.publisher import UploadPostPublisher
        run = self.db.get_run(run_id) or {}
        video_id = self.youtube_short_id(self.db, run_id)
        if not video_id:
            return "▶️ No posted YouTube Short is recorded for that run."
        cover = Path(run.get("thumbnail_cover_path") or Path(run.get("master_video_path") or "").parent / "thumbnail_cover.jpg")
        if not cover.is_file():
            return f"▶️ The run's cover ({html.escape(cover.name)}) is no longer kept."
        broken = self._binding_problem(run_id, require_approval=True)
        if broken:   # QF-114: only the review you approved goes up
            return f"▶️ Thumbnail not set: {_held_words(broken, live=True, any_reason=True)}"
        from src.short_cover import other_run
        if other := other_run(self.db, run_id, video_id):
            return ("▶️ Thumbnail not set: the recorded link is the YouTube Short of "
                    f"{html.escape(self.db.run_label(other))}.")
        if dry := self._short_dry(run_id):   # a dry run sends nothing
            return dry
        res = UploadPostPublisher().set_youtube_thumbnail(video_id, cover)
        from src.short_cover import outcome
        self.db.record_upkeep(run["topic_id"], run_id, "youtube:thumbnail", outcome(res),
                              {**{k: v for k, v in res.items() if k != "thumbnails"}, "video_id": video_id})
        if res.get("set"):
            from src.short_cover import KEY
            notifications.close_key(self.db, KEY + run_id)
            return "▶️ Cover set on the YouTube Short: in search, on its page and on the Shorts tab."
        if res.get("pending"):
            return ("▶️ Not set yet: YouTube is still processing the video. The cover follows by itself; look again in a "
                    "few minutes.")
        error = str(res.get("error") or "")
        hint = (" The channel must be verified for custom thumbnails (youtube.com/verify)." if "403" in error else "")
        return f"▶️ YouTube did not take the thumbnail: {html.escape(error[:300])}.{hint}"

    def send_short_cover(self, run_id: str, video_id: str) -> dict[str, Any]:
        """The worker's one try at a Short's cover (src/short_cover.py): the cover of the review you approved, or
        nothing. {"set", "error"}, the error in plain words."""
        from src.publisher import UploadPostPublisher
        run = self.db.get_run(run_id) or {}
        cover = Path(run.get("thumbnail_cover_path")
                     or Path(run.get("master_video_path") or "").parent / "thumbnail_cover.jpg")
        if not cover.is_file():
            return {"set": False, "error": f"the run's cover ({cover.name}) is no longer kept"}
        broken = self._binding_problem(run_id, require_approval=True)
        if broken:   # QF-114: only the review you approved goes up
            return {"set": False, "error": broken}
        return UploadPostPublisher().set_youtube_thumbnail(video_id, cover)

    def rebook_followers(self, run_id: str) -> str:
        """Books again the carousel (and TikTok) of a Reel that posted after all (it was cancelled when its slot
        failed: operator, 2026-10-26), in its next slot; never while it is still booked or already posted."""
        from src.publication_lock import publication_lock
        db_path = getattr(self.db, "db_path", None)
        with contextlib.ExitStack() as stack:
            try:   # rc99: never at the same moment as a Redraw of its held carousel: two bookings of one would stand
                if db_path is not None:
                    stack.enter_context(publication_lock(db_path, "carousel:" + run_id, wait=30))
            except ValueError:
                return "📱 Its carousel is being drawn or posted now. Nothing was changed: look at Posting."
            return self._rebook_followers(run_id)

    def _rebook_followers(self, run_id: str) -> str:
        run = self.db.get_run(run_id) or {}
        if run.get("status") != "published" or not run.get("master_video_path"):
            return "📱 The Reel must be posted first; its carousel follows it."
        live = [p for p in self.db.list_scheduled_posts(("pending", "waiting", "published", "unknown", "posting"),
                                                        run_id=run_id) if p["kind"] == "carousel"]
        from src import slide_fix
        if live or any(slide_fix.is_held(p) for p in self.db.list_scheduled_posts(("failed",), run_id=run_id)):
            return "📱 Its carousel is already booked or posted: see Posting."
        every = ("pending", "waiting", "blocked", "posting", "published", "unknown", "failed", "cancelled", "expired")
        before = {p["id"] for p in self.db.list_scheduled_posts(every, run_id=run_id)}
        lines = self._book_followers(run_id, Path(run["master_video_path"]).parent, datetime.now(timezone.utc))
        if not lines:
            return "📱 This episode has no carousel slides to post."
        booked = any(p["id"] not in before for p in self.db.list_scheduled_posts(every, run_id=run_id))
        # nothing booked (a carousel held, a TikTok you cancelled alone): its lines say so, without "Booked again"
        return ("📱 Booked again:\n" if booked else "") + "\n".join(html.escape(x) for x in lines)

    def post_youtube_short(self, run_id: str) -> str:
        """The YouTube Short of a Reel that posted without one (a Reel posted by Retry, or a Short that failed):
        never when a Short is posted or its outcome is unknown, so nothing goes up twice."""
        run = self.db.get_run(run_id) or {}
        if not run.get("master_video_path"):
            return "▶️ That run has no rendered Reel."
        dry = self._short_dry(run_id)   # review round 2 (L-a): as every other Short action, before any call
        if dry:
            return dry
        shorts = [p for p in self.db.list_publications(run_id) if p.get("channel") == "youtube-shorts"]
        if any(p.get("status") == "published" for p in shorts):
            return "▶️ The YouTube Short is already posted."
        if any(p.get("status") == "unknown" for p in shorts):
            return ("▶️ The last YouTube Short's outcome is unknown: tap 🔎 Check YouTube Short on Posting, so it never "
                    "goes up twice.")
        if not config.YOUTUBE_SHORTS:
            return "▶️ YouTube Shorts are turned off (YOUTUBE_SHORTS)."
        broken = self._binding_problem(run_id, require_approval=True)
        if broken:   # QF-114: the Short uploads the master you approved, or nothing
            return f"▶️ Not posted: {_held_words(broken, live=True, any_reason=True)}"
        from src.posting_view import short_waits
        waits = short_waits(self.db, run_id)   # never in public before its Reel, however it was asked for
        if waits:
            return f"▶️ Not posted: {html.escape(waits)}"
        # private first follows a Reel posted here; one that failed, or that you posted by hand, leaves the public way
        private = self._post_private_short(run_id) if run.get("status") == "published" else None
        if private:
            return private
        if any(p.get("status") == "failed" for p in shorts):   # sent and failed: looked up and settled by you first
            # (operator ruling 2026-12-19: Upload-Post's "failed" is not YouTube refusing the video)
            from src.posting_view import SHORT_SENT_BEFORE
            return "▶️ " + SHORT_SENT_BEFORE
        envelope = self.publisher.build_envelope(run_id, Path(run["master_video_path"]), Path(run["thumbnail_cover_path"]),
                                                 Path(run["thumbnail_grid_path"]), run["script_payload"])
        instead = self._before_public_short(run_id)   # rc90: a run with private copies
        if instead and instead["status"] == "unknown":
            return f"▶️ Nothing was uploaded: {html.escape(instead['error'])}."
        short = instead or self.publisher.publish_short(envelope, dry_run=False)   # behind the voice licence gate
        if short.get("status") == "published":
            self._receipt_settled(run_id)
            notifications.resolve(self.db, f"short:{run_id}")   # P-03: its failed or unconfirmed Short is posted now
            links = " ".join(html.escape(str(v)) for v in (short.get("post_urls") or {}).values())
            return (f"▶️ YouTube Short posted ({html.escape(config.YOUTUBE_SHORTS_PRIVACY)}). {links}"
                    + _voice_gate_off_line(self.publisher, run_id, "YouTube Short"))
        if short.get("status") == "unknown":   # sent, not confirmed: never "not posted" (QF-198)
            said = html.escape(_plain_reason(short.get("reason") or short.get("error")))   # never its answer dumped
            return (f"▶️ YouTube Short unconfirmed ({said}). Check YouTube Studio before retrying, so it never goes up "
                    "twice.")
        if short.get("status") == "blocked_unlicensed":   # the master's voice: nothing was uploaded
            return (f"▶️ YouTube Short {html.escape(str(short.get('error') or 'not posted')[:400])}. "
                    + html.escape(voice_licence.recovery(resend=False)))
        why = html.escape(_short_words(short)[:300])   # R6-2: never a dump
        if short.get("status") == "failed" and _short_limit(short):   # rc88: YouTube's limit, said as its own
            return f"▶️ Upload-Post says the YouTube Short failed ({why}).{html.escape(_short_limit(short))}"
        if short.get("status") == "failed":   # Upload-Post's word, not YouTube's (operator ruling 2026-12-19)
            return (f"▶️ Upload-Post says the YouTube Short failed ({why}). That is not YouTube refusing it (on 17 Dec "
                    "a Short it called failed was live): look in YouTube Studio, then tap 🔎 Check YouTube Short.")
        return f"▶️ YouTube Short not sent ({html.escape(str(short.get('status')))}): {why}."   # nothing went out

    def check_youtube_short(self, run_id: str) -> tuple[str, list]:
        """🔎 Check YouTube Short (operator ruling 2026-12-19): Upload-Post's own record first (its upload history and
        its retry record: MetaPublisher.find_short, read only). Found with its YouTube link: recorded posted, its
        notices settled, the episode shown. Not found: YouTube Studio and your answer
        (posting_view.short_check_screen)."""
        from src.posting_view import posting_episode, short_check_screen
        dry = self._short_dry(run_id)
        if dry:
            text, rows = posting_episode(self.db, run_id)
            return f"{dry}\n\n{text}", rows
        private = self._check_private_short(run_id)   # rc90: a private copy YouTube does not show
        if private:
            return private
        try:
            found = self.publisher.find_short(run_id)
        except Exception as e:  # noqa: BLE001 - a lookup that fails found nothing, and proves nothing either
            log.warning("The YouTube Short lookup of %s failed: %s", run_id, e)
            found = {"status": "not_found", "asked": False, "running": False, "complete": False,
                     "note": "Upload-Post could not be asked"}
        if found.get("status") == "published":
            self._short_settled(run_id)
            links = " ".join(html.escape(str(v)) for v in (found.get("post_urls") or {}).values())
            text, rows = posting_episode(self.db, run_id)
            return f"▶️ Found on YouTube: Upload-Post's records show it posted. {links}\n\n{text}", rows
        return short_check_screen(self.db, run_id, found)

    def _short_dry(self, run_id: str) -> str | None:
        """Why no Short action may reach Upload-Post for this run (review round 1, L6; round 2, L-a: Post Short now
        too), checked before any network call: this process's runs are dry runs and you did not promote this run with
        Post for real (the rule _may_post keeps for every post: a promoted run posts for real, so its Short is checked
        as on a live service); or a Short of the run recorded "simulated" (a dry run's). The process's mode is its
        own (runs_dry: BOT_RUNS_DRY in the bot, --dry-run in the daemon, set at its start whatever POST_SCHEDULING) and
        the mode recorded on the database (control.runs_are_dry): either one saying dry refuses (review round 3,
        R3-1: only_promoted is set only under POST_SCHEDULING, so it read a dry process as live)."""
        from src.control import runs_are_dry
        shorts = [p.get("status") for p in self.db.list_publications(run_id) if p.get("channel") == "youtube-shorts"]
        if "simulated" in shorts:
            return "▶️ Nothing was asked or sent: this YouTube Short was a dry run's (simulated)."
        dry = getattr(self, "runs_dry", None) is True or runs_are_dry(self.db)
        if dry and not self.db.get_setting(PROMOTED_PREFIX + run_id):
            return ("▶️ Nothing was asked or sent: this service runs dry runs, and this run was not promoted with "
                    "Post for real.")
        return None

    def youtube_short_live(self, run_id: str, link: str | None = None) -> str:
        """✅ It's on YouTube (or the check screen answered with the Short's link): recorded posted by you, with an
        ↩️ Undo for notifications.UNDO_SECONDS (review round 1, M1: as Dismiss all info's); after that it is final."""
        from src.posting_view import SHORT_UNDO_PREFIX, short_busy
        dry = self._short_dry(run_id)
        if dry:
            return dry
        from src import short_upload
        out = (short_upload.settle_missing(self.db, self.publisher, run_id, link)
               if short_upload.is_missing(self.db, run_id) else self.publisher.settle_short(run_id, link))
        if out["status"] == "busy":
            return short_busy(out)
        if out["status"] == "refused":
            return (f"▶️ Nothing was recorded: {html.escape(out['error'])}. Reply with the Short's YouTube link, or "
                    "tap ✅ It's on YouTube.")
        if out["status"] != "published":
            return "▶️ Nothing changed: this YouTube Short is already settled."
        row = int(out["row"])
        self.db.set_setting(SHORT_UNDO_PREFIX + run_id, json.dumps({
            "row": row, "until": time.time() + notifications.UNDO_SECONDS, "token": notifications.bulk_token([row])}))
        self._short_settled(run_id)
        links = " ".join(html.escape(str(v)) for v in (out.get("post_urls") or {}).values())
        links += " Its cover is not set by itself: ▶️ YouTube thumbnail on Posting sets it." if links else ""
        return ("▶️ Recorded: the YouTube Short is on YouTube." + (f" {links}" if links else " No link was kept.")
                + f" Undo for {notifications.UNDO_SECONDS} s.")

    def undo_youtube_short(self, run_id: str, token: str) -> str:
        """↩️ Undo of "It's on YouTube", within notifications.UNDO_SECONDS and only its own answer (its token): the
        Short waits for 🔎 Check YouTube Short again (MetaPublisher.unsettle_short) and its Needs-you item is back."""
        from src.posting_view import SHORT_UNDO_PREFIX, short_busy
        try:
            record = json.loads(self.db.get_setting(SHORT_UNDO_PREFIX + run_id) or "null")
        except ValueError:
            record = None
        record = record if isinstance(record, dict) else {}
        if not token or (record.get("undone") or record.get("token")) != token:
            return "▶️ That Undo was for an earlier answer: nothing changed."
        if record.get("undone"):
            return "▶️ Already undone."
        if time.time() >= float(record.get("until") or 0):
            return "▶️ Too late to undo: the YouTube Short stays recorded as on YouTube."
        from src.short_upload import undo_settled
        row = int(record.get("row") or 0)
        out = undo_settled(self.db, self.publisher, run_id, row) or self.publisher.unsettle_short(run_id, row)
        if out["status"] == "busy":
            return short_busy(out)
        if out["status"] != "undone":
            return "▶️ Nothing changed: the YouTube Short's record moved on since."
        self.db.set_setting(SHORT_UNDO_PREFIX + run_id, json.dumps({"undone": token}))
        try:   # L-c: the receipt _receipt_settled moved to Info ("every part it missed is now posted") goes back
            posted = notifications.open_item(self.db, f"posted:{run_id}")
            if posted and posted.get("section") == notifications.INFO and posted.get("title") == "Posted":
                notifications.post(self.db, notifications.NEEDS, f"posted:{run_id}", "Posted, its Short unconfirmed",
                                   "Its YouTube Short is unconfirmed again: you undid “It's on YouTube”. See its "
                                   "YouTube Short item.", emoji="⚠️", subject=self.db.run_label(run_id), run=run_id,
                                   replace=True, actions=self._episode_action(run_id))
        except Exception as e:  # noqa: BLE001 - the Short's own Needs-you item below says it
            log.warning("The undone Short of %s: its receipt could not be moved back: %s", run_id, e)
        try:
            _notice(self, "⚠️ <b>YouTube Short unconfirmed</b>\n"
                          f"<b>{html.escape(self.db.run_label(run_id))}</b>\nYou undid “It's on YouTube”. Check "
                          "YouTube Short when you know where it is; the Reel is unaffected.", section="needs",
                    run=run_id, key=f"short:{run_id}", replace=True, actions=self._short_actions(run_id))
        except Exception as e:  # noqa: BLE001 - the record is undone; the check stays on Posting
            log.warning("The undone Short of %s: its item could not be posted: %s", run_id, e)
        return "▶️ Undone: the YouTube Short waits for 🔎 Check YouTube Short again."

    def repost_youtube_short(self, run_id: str) -> str:
        """📤 Not there, post it (control takes its one-use confirmation first): the Retry endpoint for the Short's
        upload, else one fresh upload under a new key (MetaPublisher.repost_short). Never from anywhere else."""
        run = self.db.get_run(run_id) or {}
        if not run.get("master_video_path"):
            return "▶️ That run has no rendered Reel."
        dry = self._short_dry(run_id)
        if dry:
            return dry
        if not config.YOUTUBE_SHORTS:
            return "▶️ YouTube Shorts are turned off (YOUTUBE_SHORTS)."
        broken = self._binding_problem(run_id, require_approval=True)
        if broken:   # QF-114: the Short uploads the master you approved, or nothing
            return f"▶️ Not posted: {_held_words(broken, live=True, any_reason=True)}"
        from src.short_upload import is_missing
        if is_missing(self.db, run_id):   # rc90: you answered for the private copy YouTube does not show
            if not self._private_shorts().not_there(run_id):
                return "▶️ Not noted: another action on this YouTube Short is running. Tap 🔎 Check YouTube Short again."
            from src.posting_view import short_waits
            waits = short_waits(self.db, run_id)
            if waits:
                return f"▶️ Noted: that copy is not there. {html.escape(waits)}"
            return self.post_youtube_short(run_id)   # private first, or in public with the switch off
        envelope = self.publisher.build_envelope(run_id, Path(run["master_video_path"]),
                                                 Path(run["thumbnail_cover_path"]), Path(run["thumbnail_grid_path"]),
                                                 run["script_payload"])
        out = self.publisher.repost_short(envelope)
        if out.get("status") == "published" and out.get("how") == "found":
            self._short_settled(run_id)
            links = " ".join(html.escape(str(v)) for v in (out.get("post_urls") or {}).values())
            return f"▶️ Nothing was sent: Upload-Post's records show it on YouTube. {links}"
        if out.get("status") == "busy":
            from src.posting_view import short_busy
            return short_busy(out)
        if out.get("status") == "look_again" and out.get("sending"):   # R3-2: an upload may still be streaming
            from src.posting_view import short_sending_line
            line = short_sending_line(out["sending"], out.get("sending_timed", True))
            return (f"▶️ Nothing was sent: {html.escape(line)}. Tap 🔎 Check YouTube "
                    "Short later; it is never uploaded again while one is being sent.")
        if out.get("status") == "look_again" and out.get("how") == "limit":   # rc88: refused until its reset
            return (f"▶️ Nothing was sent.{html.escape(_short_limit(out))} Tap 🔎 Check YouTube Short after then."
                    if _short_limit(out) else "▶️ Nothing was sent: tap 🔎 Check YouTube Short again.")
        if out.get("status") == "look_again":   # H1: Upload-Post's record stands; nothing was sent
            note = html.escape(str(out.get("note") or "Upload-Post's record says it may be up"))
            return (f"▶️ Nothing was sent: {note}. Look in YouTube Studio again, then tap 🔎 Check YouTube Short; "
                    "it is never uploaded again while Upload-Post's record says it went up or is still going.")
        how = "Upload-Post's retry" if out.get("how") == "retry" else "a new upload"
        if out.get("status") == "published":
            self._short_settled(run_id)
            links = " ".join(html.escape(str(v)) for v in (out.get("post_urls") or {}).values())
            return (f"▶️ YouTube Short posted by {how} ({html.escape(config.YOUTUBE_SHORTS_PRIVACY)}). {links}"
                    + _voice_gate_off_line(self.publisher, run_id, "YouTube Short"))
        if out.get("status") == "settled":
            return "▶️ Nothing was sent: this YouTube Short is already settled."
        if out.get("status") == "unknown":
            said = html.escape(_plain_reason(out.get("reason") or out.get("error")))   # never its answer dumped
            return (f"▶️ YouTube Short unconfirmed after {how} ({said}). It is "
                    "checked again on its own; tap 🔎 Check YouTube Short later, so it never goes up twice.")
        if out.get("status") == "blocked_unlicensed":
            return (f"▶️ YouTube Short {html.escape(str(out.get('error') or 'not posted')[:400])}. "
                    + html.escape(voice_licence.recovery(resend=False)))
        # R3-3: Upload-Post's own words (its message or error field, else its status), never its record dumped
        reason = html.escape(_short_words(out)[:300])
        if out.get("status") == "failed" and out.get("refused"):   # the retry request itself: nothing was re-sent
            return f"▶️ Nothing was sent: Upload-Post refused the retry ({reason})."
        if out.get("status") == "failed":
            # Review round 2 (N4), the ruling's words: Upload-Post's "failed" is not YouTube refusing it (17 Dec)
            said = "its retry" if out.get("how") == "retry" else "the new upload"
            if _short_limit(out):   # rc88: YouTube's daily limit, with when a retry can work
                return f"▶️ Upload-Post says {said} failed ({reason}).{html.escape(_short_limit(out))}"
            return (f"▶️ Upload-Post says {said} failed ({reason}). That is not YouTube refusing it (on 17 Dec a "
                    "Short it called failed was live): look in YouTube Studio before you answer, then tap 🔎 Check "
                    "YouTube Short.")
        return (f"▶️ YouTube Short not sent by {how} ({html.escape(str(out.get('status')))}): {reason}")

    # -- the Short, private first (rc90, src/short_upload.py; SHORTS_PRIVATE_FIRST)
    def _private_shorts(self):
        from src.short_upload import PrivateShorts
        return PrivateShorts(self.db, self.publisher, self._private_short_envelope, self._private_short_dry)

    def _private_short_dry(self, run_id: str) -> bool:
        """Whether this service may only build and log the run's requests: it posts only promoted runs, or its runs
        are dry runs, and you did not promote this one."""
        from src.control import runs_are_dry
        dry = getattr(self, "runs_dry", None) is True or runs_are_dry(self.db) or not self._may_post(run_id)
        return dry and not self.db.get_setting(PROMOTED_PREFIX + run_id)

    def _private_short_envelope(self, run_id: str) -> dict[str, Any]:
        """The approved run as its Short would send it, or raises why it may not go: the approval, the copy it was given
        for and every release check. Before its Reel has posted, a copy that needs a fact re-check is refused as it is
        (its tries are the slot's); after it, the re-check runs here."""
        from src.release import ReleaseBlocked
        run = self.db.get_run(run_id) or {}
        broken = self._binding_problem(run_id, require_approval=True)
        if broken:
            raise ReleaseBlocked(broken)
        self._require_release(run, recheck=run.get("status") == "published")
        return self.publisher.build_envelope(run_id, Path(run["master_video_path"]), Path(run["thumbnail_cover_path"]),
                                             Path(run["thumbnail_grid_path"]), run["script_payload"])

    def _private_first(self, run_id: str, envelope: dict[str, Any], dry_run: bool) -> dict[str, Any] | None:
        """The slot's part of a private-first Short, or None when it is uploaded here in public as before (never for a
        run with a private copy and any record of a Short: short_upload.before_public). Its copy is made public in a
        few short calls, never an upload: the carousel is not kept waiting. What is not public now follows
        by itself ("later"). A dry run logs the requests, and is then recorded as before. The Reel is up and stands, so
        nothing here ever raises."""
        from src import short_upload
        try:
            if not short_upload.owns(self.db, run_id):
                return None if dry_run else self._before_public_short(run_id, at_slot=True)
            if dry_run:
                self._private_shorts().simulate(envelope)
                return None
            out = self._private_shorts().release(run_id, envelope=envelope)
            self._after_release(run_id, out, say=False)
            if out["state"] == "public":
                return {"status": "published", "post_urls": out["post_urls"]}
            return {"status": "later", "error": self._private_short_words(run_id)}
        except Exception as e:   # the next pass goes on with the Short; switched off, see below
            log.exception("The YouTube Short of %s could not be made public yet: %s", run_id, e)
            if short_upload.switched_on() and not dry_run:
                return {"status": "later", "error": "goes on by itself (see Posting)"}
            try:   # uploaded in public as before only when it is known to have no private copy
                if dry_run or not short_upload.copies(self.db, run_id):
                    return None
            except Exception:
                log.exception("Whether %s has a private copy could not be read.", run_id)
            return {"status": "unknown",
                    "error": "it could not be checked, so nothing was uploaded; try ▶️ Post Short now"}

    def _before_public_short(self, run_id: str, at_slot: bool = False) -> dict[str, Any] | None:
        """short_upload.before_public, and what it says you are to be told."""
        out = self._private_shorts().before_public(run_id, at_slot=at_slot)
        if out and out.get("tell"):
            self._after_release(run_id, out, say=False)
        return out

    def _private_short_words(self, run_id: str) -> str:
        from src import short_upload
        reel = next((p for p in self.db.list_scheduled_posts(("pending", "blocked", "posting"), run_id=run_id)
                     if p["kind"] == "reel"), None)
        said = short_upload.state(self.db, run_id, reel)
        return said[1] if said else "goes on by itself (see Posting)"

    def _post_private_short(self, run_id: str) -> str | None:
        """Post Short now for a Short posted private first: its copy is made public, uploaded first when there is
        none; or None when the Short is not posted that way. One whose copy YouTube does not show waits for your
        answer to 🔎 Check YouTube Short."""
        from src import short_upload
        return self._go_on_with_private_short(run_id) if short_upload.owns(self.db, run_id) else None

    def _go_on_with_private_short(self, run_id: str) -> str:
        private = self._private_shorts()
        out = private.release(run_id)
        self._after_release(run_id, out, say=False)
        if out["state"] == "none":
            out = private.upload(run_id)
            self._after_release(run_id, out, say=False)
            self._say_refused_short(run_id)
            if out["state"] == "private":
                out = private.release(run_id)
                self._after_release(run_id, out, say=False)
        if out["state"] == "public":
            links = " ".join(html.escape(str(v)) for v in out["post_urls"].values())
            return (f"▶️ YouTube Short posted ({html.escape(config.YOUTUBE_SHORTS_PRIVACY)}). {links}"
                    + _voice_gate_off_line(self.publisher, run_id, "YouTube Short"))
        return f"▶️ YouTube Short: {html.escape(self._private_short_words(run_id))}. It never goes up twice."

    def _check_private_short(self, run_id: str) -> tuple[str, list] | None:
        """🔎 Check YouTube Short for a private-first Short whose copy YouTube does not show: a fresh look first; still
        not shown, YouTube Studio and your answer (posting_view.short_check_screen). None for any other Short."""
        from src import short_upload
        from src.posting_view import posting_episode, short_check_screen
        if not short_upload.is_missing(self.db, run_id):
            return None
        out = self._private_shorts().release(run_id)
        self._after_release(run_id, out, say=False)
        if out["state"] in ("missing", "busy"):
            posted = (self.db.get_run(run_id) or {}).get("status") == "published"
            then = ("another private copy is uploaded, and it goes public once the Reel has posted."
                    if short_upload.switched_on() else "" if posted else "the Short goes up with its Reel.")
            return short_check_screen(self.db, run_id, {"status": "not_found" if out["state"] == "missing" else "busy",
                                                        "asked": True, "complete": True, "private": True,
                                                        "then": then})
        text, rows = posting_episode(self.db, run_id)
        return f"▶️ YouTube shows it again.\n\n{text}", rows

    def upload_private_shorts(self, now: datetime | None = None) -> None:
        """The early job (every minute, on its own): the ready copies of booked Reels are compared with the approved
        run, then the Shorts due are uploaded as private, one after the other. Nothing while posting is paused or a
        release is being installed."""
        if self._posting_held():
            return
        private, at = self._private_shorts(), now or datetime.now(UTC)
        for run_id, out in private.check_copies(at):
            self._after_release(run_id, out)
        for run_id in private.due(at):
            if self._posting_held():
                return
            try:
                self._after_release(run_id, private.upload(run_id, now))
                self._say_refused_short(run_id)
            except Exception as e:   # one Short's failure never stops the others; its row says where it stands
                log.exception("The private upload of %s's YouTube Short failed: %s", run_id, e)

    def release_private_shorts(self, now: datetime | None = None) -> None:
        """The second job (every minute): uploads with no final answer are asked about and looked for on our channel,
        the private copies of posted Reels are made public, and their first comments follow. Nothing while posting is
        paused or a release is being installed, except marking an upload that ended without an answer."""
        from src import short_upload
        private, at, held = self._private_shorts(), now or datetime.now(UTC), self._posting_held()
        for run_id, out in private.settle(at, ask=not held):
            self._after_release(run_id, out)
        if held:
            return
        for run_id in private.releases_due(at):
            if self._posting_held():
                return
            try:
                self._after_release(run_id, private.release(run_id, at))
            except Exception as e:   # the next pass goes on with it
                log.exception("Making the YouTube Short of %s public failed: %s", run_id, e)
        for run_id, what in short_upload.late(self.db, at):
            self._say_private_short(run_id, what)
        private.comments()

    def _posting_held(self) -> bool:
        hold = release_hold_path()
        return is_paused(self.db) or bool(hold is not None and hold.exists())

    def _after_release(self, run_id: str, out: dict[str, Any], say: bool = True) -> None:
        """What you are told of a private-first Short's step (short_upload's "state" and "tell"): that it is public
        (`say`), and what needs you. A release that failed is said only once it is late."""
        if out["state"] == "public":
            self._short_settled(run_id)
            if say:
                links = " ".join(html.escape(str(v)) for v in out["post_urls"].values())
                _notice(self, f"▶️ <b>YouTube Short posted</b> ({html.escape(config.YOUTUBE_SHORTS_PRIVACY)})\n"
                              f"<b>{html.escape(self.db.run_label(run_id))}</b>\n{links}", section="info", run=run_id,
                        key=f"went-out:short:{run_id}")
        for what in out.get("tell") or []:
            self._say_private_short(run_id, what)

    def _say_refused_short(self, run_id: str) -> None:
        from src import short_upload
        what, why = short_upload.refusal(self.db, run_id)
        if what:
            self._say_private_short(run_id, what, why)

    # what needs you of a private-first Short: (heading, what is said; {words} is where it stands)
    PRIVATE_SHORT_NOTICES: ClassVar[dict[str, tuple[str, str]]] = {
        "late": ("YouTube Short not public yet", "Its Reel posted over 3 hours ago. Now: {words}. It goes on by "
                 "itself. To do it now: look in YouTube Studio, and set the Short to Public if it is private there."),
        "unasked": ("YouTube Short not public yet", "Upload-Post cannot say whether another upload of this Short was "
                    "made public. Look in YouTube Studio first: if a public one is there, leave the private copy as "
                    "it is; if not, set the private copy to Public."),
        "said_public": ("YouTube Short not confirmed", "Upload-Post says it is public, but YouTube has not confirmed "
                        "it. Check in YouTube Studio."),
        "unread": ("YouTube Short not seen yet", "It was uploaded as private, but YouTube has not shown it, so it is "
                   "not made public. It is looked for again by itself. Check in YouTube Studio."),
        "held": ("YouTube Short not public", "It is on YouTube as private: {words}. It is checked again every hour."),
        "missing": ("YouTube Short not found", "YouTube does not show its private copy. Nothing more is uploaded until "
                    "you look: tap 🔎 Check YouTube Short."),
        "refused": ("YouTube Short not uploaded", "{words}. If the cause is yours to put right, do that (reconnect "
                    "YouTube at Upload-Post, say), then tap ▶️ Post Short now on Posting, or leave it to the next try."),
        "blocked": ("YouTube Short not uploaded", "{words}."),
        "unsettled": ("YouTube Short unconfirmed", "Another upload of this Short is on record and is not settled, so "
                      "its private copy is not made public. Tap 🔎 Check YouTube Short."),
        "limit": ("YouTube Short not uploaded", "It was refused several days in a row. Now: {words}. It is tried again "
                  "by itself."),
        "early": ("YouTube Short public early", "YouTube shows it as public, though its Reel has not posted. It is "
                  "recorded as posted. If you make a new version of the episode, that version uploads its own Short: "
                  "delete this one in YouTube Studio then."),
        "older": ("Earlier YouTube Short is public", "YouTube shows an earlier copy of this Short as public. It is "
                  "recorded as the Short and no other is made public. Check in YouTube Studio that you want it."),
        "second": ("Look for a second YouTube Short", "This Short is public. Upload-Post also knows another public "
                   "upload of it, and its outcome is not known. If YouTube Studio shows two, delete one."),
        "two": ("Two public YouTube Shorts", "YouTube shows two public copies of this Short. Delete one in YouTube "
                "Studio; its Posting page names the second."),
        "ai": ("Check the Short's AI label", "The Short is public, but YouTube did not confirm its AI label. In "
               "YouTube Studio, open the Short, then Show more, and check that “Altered content” says Yes."),
    }

    def _say_private_short(self, run_id: str, what: str, why: str = "") -> None:
        """A private-first Short that needs you, said once per run and reason (a refusal: once for each refusal's own
        words)."""
        from src import short_upload
        head, said = self.PRIVATE_SHORT_NOTICES[what]
        said = said.format(words=self._private_short_words(run_id))
        if not short_upload.note(self.db, run_id, f"{what}: {why}" if why else what):
            return
        _notice(self, f"⚠️ <b>{head}</b>\n<b>{html.escape(self.db.run_label(run_id))}</b>\n"
                      f"{html.escape(said)} The Reel is unaffected.", section="needs", run=run_id,
                key=f"short{'-' + what if what in ('ai', 'early', 'older', 'second', 'two') else ''}:{run_id}",
                replace=True, actions=self._short_actions(run_id))

    def _short_actions(self, run_id: str) -> list[dict[str, str]]:
        """A Short notice's buttons: 🔎 Check YouTube Short while it waits for it (ruling 2026-12-19), and its
        episode."""
        from src.posting_view import short_check_button, short_unsettled
        shorts = [p for p in self.db.list_publications(run_id) if p.get("channel") == "youtube-shorts"]
        from src.short_upload import is_missing
        check = [short_check_button(self.db.run_key(run_id))] if (
            short_unsettled(shorts) or is_missing(self.db, run_id)) else []
        return check + self._episode_action(run_id)

    def _short_settled(self, run_id: str) -> None:
        """A Short now recorded posted: its failed or unconfirmed item closes and the receipt settles (P-03)."""
        for step in (lambda: notifications.resolve(self.db, f"short:{run_id}"), lambda: self._receipt_settled(run_id)):
            try:
                step()
            except Exception as e:  # noqa: BLE001
                log.warning("The settled Short of %s: a follow-up failed: %s", run_id, e)

    def recheck_shorts(self, now: datetime | None = None) -> dict[str, str]:
        """Each YouTube Short of unknown outcome asked again (stability row D: the 17 Dec Short went live after the
        upload's poll gave up, and nothing asked again): one status read per Short per pass, never an upload
        (MetaPublisher.recheck_short). Confirmed: its unconfirmed item closes, the receipt settles and Info has the
        link. Failed: its item says Upload-Post's reason. A Short older than SHORT_RECHECK_HOURS is not asked; each
        read is counted before it is made (a read that raises counts too), and one still unanswered after
        SHORT_RECHECK_TRIES reads is asked no more and its item says so. A Short the re-check confirmed whose notices
        are still open (a fault after its row) has them settled on a later pass. Each run's fault is caught and
        logged. Returns {run_id: outcome} for what was asked."""
        now = now or datetime.now(UTC)
        seen: dict[str, str] = {}
        for row in self.publisher.unconfirmed_shorts():
            run_id = row["run_id"]
            try:
                at = datetime.fromisoformat(row["created_at"])
                at = at if at.tzinfo else at.replace(tzinfo=UTC)
                state_key = f"{SHORT_RECHECK_PREFIX}{row['id']}"   # per unknown row: a later upload starts again
                tries = int(json.loads(self.db.get_setting(state_key) or "{}").get("tries", 0))
                if tries >= SHORT_RECHECK_TRIES or now - at > timedelta(hours=SHORT_RECHECK_HOURS):
                    continue
                self.db.set_setting(state_key, json.dumps({"tries": tries + 1}))   # counted before it is asked
                try:
                    out = self.publisher.recheck_short(run_id)
                except Exception as e:  # noqa: BLE001 - a read that raised is a read with no answer
                    log.warning("YouTube Short re-check of %s failed: %s", run_id, e)
                    out = {"status": "unknown"}
                seen[run_id] = out["status"]
                if out["status"] == "unknown" and out.get("asked", True) is False:
                    self.db.set_setting(state_key, json.dumps({"tries": tries}))   # nothing was asked: not counted
                elif out["status"] == "unknown" and tries + 1 >= SHORT_RECHECK_TRIES:
                    _notice(self, "⚠️ <b>YouTube Short still unconfirmed</b>\n"
                                  f"<b>{html.escape(self.db.run_label(run_id))}</b>"
                                  f"\nUpload-Post gave no final answer in {tries + 1} checks, so I stopped asking. "
                                  "Check YouTube Studio for it; the Reel is unaffected.", section="needs", run=run_id,
                            key=f"short:{run_id}", replace=True, actions=self._short_actions(run_id))
                elif out["status"] == "published":
                    self._short_confirmed(run_id, out)
                elif out["status"] == "failed":
                    _notice(self, f"❌ <b>YouTube Short failed</b>\n<b>{html.escape(self.db.run_label(run_id))}</b>\n"
                                  f"Upload-Post says it failed: "
                                  f"{html.escape(_short_words(out).rstrip('.'))}."
                                  f"{html.escape(_short_limit(out))} The Reel is unaffected.",
                            section="needs", run=run_id, key=f"short:{run_id}", replace=True,
                            actions=self._short_actions(run_id))
            except Exception as e:  # noqa: BLE001 - one run's fault never stops the others' check
                log.warning("YouTube Short re-check of %s failed: %s", run_id, e)
        for run_id in self.publisher.rechecked_shorts():   # confirmed, its notices left open by a fault: settled now
            try:
                posted = notifications.open_item(self.db, f"posted:{run_id}")
                if (notifications.has_open(self.db, f"short:{run_id}")
                        or (posted or {}).get("section") == notifications.NEEDS):
                    notifications.resolve(self.db, f"short:{run_id}")
                    self._receipt_settled(run_id)
            except Exception as e:  # noqa: BLE001
                log.warning("The confirmed Short of %s: its notices could not be settled: %s", run_id, e)
        return seen

    def _short_confirmed(self, run_id: str, out: dict[str, Any]) -> None:
        """A Short the status re-check confirmed: its unconfirmed item closes, the receipt settles, Info says so with
        its link (or that there is none). Each step on its own: the row stands, and a later pass settles the rest."""
        for step in (lambda: notifications.resolve(self.db, f"short:{run_id}"), lambda: self._receipt_settled(run_id)):
            try:
                step()
            except Exception as e:  # noqa: BLE001
                log.warning("The confirmed Short of %s: a follow-up failed: %s", run_id, e)
        links = " ".join(html.escape(str(v)) for v in (out.get("post_urls") or {}).values() if v)
        said = links or f"{html.escape(out.get('link_note') or 'Upload-Post gave no link')}: find it in YouTube Studio."
        try:
            _notice(self, f"▶️ <b>YouTube Short confirmed</b>\n<b>{html.escape(self.db.run_label(run_id))}</b>\n"
                          f"Upload-Post now reports it posted. {said}", section="info", run=run_id,
                    key=f"went-out:short:{run_id}")
        except Exception as e:  # noqa: BLE001
            log.warning("The confirmed Short of %s: its message could not be sent: %s", run_id, e)

    def retry_reel(self, run_id: str) -> str:
        """Re-sends a Reel only to the platform(s) it did not reach, under its own request key (operator,
        2026-10-24: the Reel path had no targeted re-send; a partial ended as "unknown" with a question).
        It holds the run's upload lock (as publish_run does) from its checks through its claim, upload and receipt,
        so a retry whose lock is free is not under way: ended or died (db.retry_unanswered, lander ruling R2-4)."""
        from contextlib import ExitStack
        from src.publication_lock import publication_lock
        with ExitStack() as held:
            try:
                held.enter_context(publication_lock(self.db.db_path, run_id, wait=10))
            except ValueError:   # the lock's own refusal: another upload of this run holds it
                return "🔁 An upload of this Reel is under way now, so nothing more was sent."
            return self._retry_reel_locked(run_id)

    def _retry_reel_locked(self, run_id: str) -> str:
        run = self.db.get_run(run_id)
        if not run or not run.get("master_video_path"):
            return "🔁 That run has no rendered Reel."
        from src.posting_view import _is_documentary
        if _is_documentary(run):   # whatever the dispatch did: a documentary is never sent as a Reel (review R2-1)
            return "🔁 A documentary is not re-sent from here; nothing was sent."
        answered = self.db.upload_answer(run_id)   # QF-166: your answer settled the upload; never sent again
        if answered == "published":
            return "🔁 You confirmed this Reel posted, so nothing is re-sent."
        choice = self.db.not_posted_choice(run_id) if answered == self.db.NOT_POSTED else None
        if answered == self.db.NOT_POSTED and choice != self.db.CHOICE_OPEN:
            from src.posting_view import choice_words
            return "🔁 " + choice_words(self.db, run_id, choice)
        from src.posting_view import nothing_to_retry, reel_targets, reel_unsure, where_unsure
        platforms, retries = self._reel_failed_platforms(run_id)
        # rc100: a Reel retry's own receipt only: a later cover, thumbnail or Short receipt with "retry" in its words hid
        # a retry of unknown outcome, and the next tap sent the Reel again
        last = next((p for p in reversed(self.db.list_publications(run_id)) if p.get("channel") == "reel-retry"), None)
        if last and last.get("status") == "unknown":
            return ("🔁 The last Reel retry's outcome is unknown: check the platform before another, so nothing "
                    "posts twice. Its page in Posting has the two answers, It posted and It didn't post.")
        if not platforms:
            return "🔁 " + (nothing_to_retry(self.db, run_id) if reel_targets()
                           else "No posting account is set up, so nothing was sent.")
        if retries >= 2:
            return "🔁 This Reel has been retried twice; check the platforms by hand."
        try:   # a tap tries the fact re-check once more even after its automatic tries ran out
            self._require_release(run, dry_run=False, retry_now=True)
        except ValueError as e:
            return self._blocked_reply("🔁", run_id, e, verb="retried")
        except Exception as e:  # noqa: BLE001 - the checker or network: nothing was sent
            return (f"🔁 Not retried: it could not be checked just now ({html.escape(_error_words(e))}). Nothing was "
                    "sent; tap 🔁 Retry Reel again later.")
        payload = run["script_payload"]
        envelope = self.publisher.build_envelope(run_id, Path(run["master_video_path"]), Path(run["thumbnail_cover_path"]),
                                                 Path(run["thumbnail_grid_path"]), payload, platforms=platforms)
        tag = f"retry{retries + 1}-{'-'.join(platforms)}"
        envelope["request_id"] = f"{run_id}-{tag}"
        from src.publisher import _assert_recovery_unlocked
        _assert_recovery_unlocked()   # an isolated recovery copy sends nothing: said before anything is recorded
        if choice is not None:   # QF-166 ruling: the retry claims the choice, so Back to queue is refused meanwhile
            already = self.db.choose_not_posted(run_id, self.db.CHOICE_RETRYING,   # which retry: its own answer (R2-2)
                                                retry={"n": retries + 1, "platforms": platforms})
            if already:
                from src.posting_view import choice_words
                return "🔁 " + choice_words(self.db, run_id, already)
        # rc100: the receipt is written before anything is sent, as an upload whose answer is not known. A process that
        # dies on the way leaves it, and the next tap is refused; without it the Reel was sent a second time.
        said = {"retry": tag, "platforms": platforms}
        receipt = self.db.record_publication(run["topic_id"], run_id, "reel-retry", "unknown",
                                             {**said, "error": "sent; the answer is not known"})
        from src.publisher import watched_send
        with watched_send() as seen:
            try:
                res = self.publisher.publish_reel(envelope, dry_run=False)
            except Exception as e:
                if seen["known"] and not seen["went"]:   # a missing file: nothing left this machine
                    res = {"status": "failed", "error": f"nothing was sent: {_error_words(e)}"}
                elif choice is None:
                    log.warning("The Reel retry of %s raised before an answer (%s); its receipt stays unknown.",
                                run_id, e)
                    raise
                else:
                    res = {"status": "unknown", "error": "the upload raised before an answer"}   # held: check first
        if choice is not None:   # posted: closed; a definite failure: the choice is open again; unknown: held
            outcome = {"published": self.db.CHOICE_POSTED, "unknown": None}.get(res.get("status"), self.db.CHOICE_OPEN)
            if outcome:
                self.db.choose_not_posted(run_id, outcome, expect=(self.db.CHOICE_RETRYING,))
        out, refused = set(res.get("ok") or {}), set(res.get("failed") or {})
        partly = choice is None and res.get("status") == "unknown" and bool(out) and out | refused >= set(platforms)
        if partly:   # each platform answered for itself: none is unknown, and the one that refused may be tried again
            res = {**res, "missing_platforms": sorted(refused)}
        self.db.settle_receipt(receipt, "published" if partly else res.get("status", "unknown"),
                               {**said, **{k: res.get(k) for k in (
                                   "post_urls", "post_ids", "missing_platforms", "error", "failed", "ok")
                                         if res.get(k)}})
        label = html.escape(self.db.run_label(run_id))
        if res.get("status") == "published":
            # another platform of its first upload may have it: the run stays unconfirmed, and so its question
            unsure = where_unsure(self.db, run_id) if reel_unsure(self.db, run_id) else ""
            if choice is None and not unsure and run.get("status") in (
                    "publish_unknown", "failed", "scheduled", "approved"):
                # (after "It didn't post" the choice's move to posted settled run, topic and booking: F3)
                self.db.update_run(run_id, "published")
                self.topic_engine.record_status(run["topic_id"], "published", run_id=run_id)
            now = datetime.now(timezone.utc)
            # Its booking says it posted, and the carousel cancelled when the Reel failed is booked again after it
            # (production, 2026-10-26: a failed slot, then a retry, left it cancelled for good)
            for booking in self.db.list_scheduled_posts(("failed", "unknown"), run_id=run_id):
                if booking["kind"] == "reel" and not unsure:
                    self.db.update_scheduled_post(booking["id"], "published",
                                                  detail={"posted_at": now.isoformat(), "retry": tag})
            from src.posting_view import carousel_standing  # the one rule: Retry Reel's confirmation reads it too
            booked, stands = [], carousel_standing(self.db, run_id)
            if stands != "live" and POST_SCHEDULING:
                booked = self._book_followers(run_id, Path(run["master_video_path"]).parent, now,
                                              carousel=stands is None)
            links = ", ".join(f"{html.escape(k)}: {html.escape(str(v))}" for k, v in (res.get("post_urls") or {}).items())
            then = ("\n" + "\n".join(html.escape(x) for x in booked)) if booked else ""
            self._facebook_finishing(run_id)  # a Reel posted by Retry gets its cover and captions too
            short = ""
            if config.YOUTUBE_SHORTS and (payload.get("delivery_profile") or "reel_9x16") == "reel_9x16":
                short = "\n" + self.post_youtube_short(run_id)   # it went only with a publish that succeeded first time
            self._receipt_settled(run_id)
            said = _voice_gate_off_line(self.publisher, run_id, "Reel")   # QF-127: re-sent with the licence gate off
            credits_said = self._reel_credits_line(envelope)
            said += f"\n{credits_said}" if credits_said else ""
            missed = [p for p in platforms if p in (res.get("missing_platforms") or [])]
            posted_on = ", ".join(p for p in platforms if p not in missed)
            if missed:
                said = f" Not on {', '.join(missed)}: {html.escape(str(res.get('error') or '')[:200])}{said}"
            if unsure:
                said = f" It is still not known whether {unsure} has it: look, then answer its question.{said}"
            return f"🔁 Reel re-sent to {posted_on} for {label}: posted. {links}{then}{said}{short}"
        if res.get("status") == "unknown" and not partly and choice is None:
            why = html.escape(str(res.get("error") or "")[:200])
            return (f"🔁 Reel retry on {', '.join(platforms)}: its outcome is not known ({why}). Look there, then answer "
                    "It posted or It didn't post on its page in Posting; nothing is sent again before that.")
        return f"🔁 Reel retry on {', '.join(platforms)} ended with status '{html.escape(str(res.get('status')))}': {html.escape(str(res.get('error') or '')[:200])}"

    def promote_run(self, run_id: str, now: bool = False, at: datetime | None = None) -> str:
        """Your per-video go-ahead: a finished dry run (simulated) is posted for real while the daemon
        stays in dry-run mode. The live release gate decides first. With posting slots on, the Reel is
        booked and this daemon posts it when due (from a dry-run daemon only promoted runs post);
        with `now`, or without slots, it posts at once and its carousel is booked after it. `at`: booked at the
        operator's own time instead of the next free slot (src/own_time.py).
        Returns what happened, in words (never raises for the operator)."""
        run = self.db.get_run(run_id)
        if not run:
            return "🚀 That run is no longer recorded."
        if run["status"] not in PROMOTABLE_STATUSES:
            return f"🚀 That run is {run['status'].replace('_', ' ')}; only a finished dry run (simulated) can be posted."
        from src import publishable
        from src.release import require_release
        try:   # the approved text, as the slot's own check reads it; one that is gone is refused there
            approved = publishable.approved_card_copy(self.db, run_id)
        except ValueError:
            approved = None
        try:
            require_release({**run, **({publishable.APPROVED_COPY: approved} if approved is not None else {})},
                            dry_run=False)
        except ValueError as e:
            return f"🚀 Not posted: {html.escape(_unprefixed(e))}"
        booked = self.schedule_posts and POST_SCHEDULING and run.get("content_format") != config.LONG_RUN and not now
        try:   # rc102: before anything is written; one that is only booked may still get its check until its slot
            self._ask_second_check(run)
        except Exception as e:  # noqa: BLE001 - said, never raised
            from src.second_check import StillMissing
            if not (booked and isinstance(e, StillMissing)):
                return f"🚀 Not posted: {html.escape(_unprefixed(e) if isinstance(e, ValueError) else _error_words(e))}"
        self.db.set_setting(PROMOTED_PREFIX + run_id, datetime.now(timezone.utc).isoformat())
        label = html.escape(self.db.run_label(run_id))
        later: list[str] = []
        try:
            if booked:
                res = self.schedule_run(run_id, **({"at": at} if at else {}))
                when = post_schedule.fmt(datetime.fromisoformat(res["scheduled_for"]))
                return (f"🚀 <b>{label}</b> is booked for real posting: Reel at {html.escape(when)}, the carousel in "
                        "its next slot. This daemon posts it when due; you get the receipt here.")
            res = self.publish_run(run_id, dry_run=False, previous_status="published" if run.get("times_published") else "queued")
        except Exception as e:  # noqa: BLE001 - said, never raised; what is or may be out, or is booked, keeps its mark
            why = html.escape(_unprefixed(e) if isinstance(e, ValueError) else _error_words(e))
            stands = (self.db.get_run(run_id) or {}).get("status")
            if not isinstance(e, ValueError) or stands not in PROMOTABLE_STATUSES:
                log.exception("Posting %s for real failed.", run_id)
            if stands in ("publishing", "publish_unknown"):
                from src.posting_view import where_unsure
                return (f"🚀 <b>Outcome unknown</b>: the upload started and no answer came "
                        f"({why}). Check {where_unsure(self.db, run_id)} before trying again.")
            if stands == "scheduled" or (booked and any(
                    p["kind"] == "reel" for p in self.db.list_scheduled_posts(("pending",), run_id=run_id))):
                return (f"🚀 <b>{label}</b> is booked for real posting. A later step failed: {why}. Look at Posting for "
                        "its time and its carousel.")
            if stands != "published":
                self.db.set_setting(PROMOTED_PREFIX + run_id, "")
                return f"🚀 Not posted: {why}"
            res, later = {"status": "published"}, [f"⚠️ The Reel is out. A later step failed: {why}"]
        if res.get("status") == "published":
            followers = []
            if POST_SCHEDULING and run.get("content_format") != "deep_dive" and run.get("master_video_path"):
                try:  # the Reel is out; its carousel follows in its slot, posted by the daemon
                    followers = self._book_followers(run_id, Path(run["master_video_path"]).parent, datetime.now(timezone.utc))
                except Exception as e:
                    log.warning("Could not book the carousel after posting %s: %s", run_id, e)
                    later.append(f"⚠️ What follows the Reel could not all be booked: {html.escape(_error_words(e))}")
            return "\n".join([f"🚀 <b>{label}</b> is posted.", *later, *(html.escape(x) for x in followers)])
        return f"🚀 <b>{label}</b>: publishing ended with status '{html.escape(str(res.get('status')))}'; see the receipt above."

    def _may_post(self, run_id: str) -> bool:
        """From a dry-run daemon only a run you promoted posts; a live daemon posts every booked run."""
        return (not self.only_promoted) or bool(self.db.get_setting(PROMOTED_PREFIX + run_id))

    def voice_inputs(self, script: str, dry_run: bool) -> Dict[str, Any]:
        """What a voiceover depends on (its checkpoint inputs): a change to any of these re-voices.
        Real runs need a licensed voice; dry runs don't spend ElevenLabs credits."""
        return {"script": script, "voice": self.audio_engine.voice, "rate": self.audio_engine.rate,
                "pitch": self.audio_engine.pitch, "eleven_voice": self.audio_engine.eleven_voice,
                "eleven_model": config.ELEVENLABS_MODEL,
                # Takes made before 2026-10-25 may have been time-stretched (heard as awkward): never reused.
                "take": "natural",
                "licensed_only": (not dry_run) and config.VOICE_REQUIRE_LICENSED,
                "allow_paid": (not dry_run) or config.ELEVENLABS_IN_DRY_RUNS or self.paid_voice_in_dry_run}

    @staticmethod
    def voice_reusable(checkpoints, voice_inputs: Dict[str, Any], saved_voice: Dict[str, Any], dry_run: bool) -> bool:
        """Whether the run's voiceover is kept. A real run never reuses an unlicensed (test) voiceover; a
        licensed one already paid for this exact script satisfies any run (a resume with paid voice off
        re-voiced it with the free voice, and a live run would have paid for it again). Licensed is the saved
        record read against the per-provider/tier table (QF-127): an Azure take marked licensed before the tier
        was saved is a test voice."""
        kept_licensed = voice_licence.record_licensed(saved_voice)
        if checkpoints.reusable("voice", voice_inputs):
            return dry_run or not config.VOICE_REQUIRE_LICENSED or kept_licensed
        if kept_licensed and any(
                checkpoints.reusable("voice", {**voice_inputs, "allow_paid": True, "licensed_only": lic}) for lic in (True, False)):
            log.info("Keeping the licensed voiceover already made for this script.")
            return True
        return False

    def _run_voice_key(self, dry_run: bool) -> str | None:
        """The voice this run will narrate with, as the voice stage picks it (voice_inputs: paid only where allowed,
        licensed only on a real run; AudioEngine.run_voice_key): its pace judges the script's spoken length. None
        (production's voice) for a coordinator built without a voice engine."""
        if getattr(self, "audio_engine", None) is None:
            return None
        inputs = self.voice_inputs("", dry_run)
        key = self.audio_engine.run_voice_key(inputs["allow_paid"], inputs["licensed_only"])
        return key if isinstance(key, str) else None

    def _produce_and_publish(self, topic, run_id, run_dir, auto_approve, dry_run, previous_status) -> Dict[str, Any]:
        """The run's stages. rc100: given up for one line without a photo, that line is said again once toward a photo
        the topic has, and the stages run again on the script with that one other sentence (a new take, every check)."""
        from src.visual_engine import MissingAssetsError
        try:
            return self._run_stages(topic, run_id, run_dir, auto_approve, dry_run, previous_status)
        except MissingAssetsError as refused:
            if refused.line is None:
                raise
            said_again, note = self._reword_line(topic, run_id, run_dir, dry_run, refused.line)
            if not said_again:
                if note:   # what was tried and what it cost, on the run's own failure card
                    refused.args = (f"{refused} {note}",)
                raise
        return self._run_stages(topic, run_id, run_dir, auto_approve, dry_run, previous_status, again=True)

    @staticmethod
    def _script_inputs(topic, sheet: Path | None = None, *, request: str = "") -> dict[str, Any]:
        """What the script is made from, as it is now: the writer builds a missing fact sheet, so a record made from the
        state before it named no sheet, and every resume of a topic's first run wrote and voiced its script again
        (rc98; dev, 26 December 2026)."""
        from src.checkpoints import file_inputs, topic_inputs
        return {"topic": topic_inputs(topic), "engine": config.SCRIPT_ENGINE,
                **({"wording": request} if request else {}),
                "fact_sheet": file_inputs([sheet or fact_sheet_path(topic["id"])])}

    def _reword_line(self, topic, run_id, run_dir, dry_run, line: dict[str, Any]) -> tuple[bool, str]:
        """One sentence of the run's verified script said again toward an unused photo (src/line_rewording.py), through
        the writer, both fact checks and the length rules. (True, "") when the script now has it, with the run's record;
        (False, what the card says of the try, "" when none was made), and the script as it was, when it may not be
        tried, was tried in this run, or is not taken. Raises a cancel, and a provider outage: the topic then stays
        queued and the try is not used up."""
        import copy

        from src import fact_sheet, improve
        from src import line_rewording as lw
        from src import prevoice_lines as pl
        from src.checkpoints import Checkpoints
        from src.llm import ProviderUnavailable, provider_outage
        from src.run_cost import summarize_run_cost, voice_cost_usd
        saved_script, feedback = run_dir / "verified_script.json", self._feedback()

        def not_tried(why: str) -> tuple[bool, str]:
            log.info("Beat %s has no photo; its line is not said again: %s.", line["beat"], why)
            return False, ""
        before = lw.read(run_dir).get("outcome")
        if (before == lw.KEPT or getattr(self, "reuse_from", None) or not pl.enabled()
                or (feedback.get("from_run") and not pl.rewords_for(feedback))):
            return not_tried("the script is kept word for word")
        if before:
            return not_tried("this run did that once")
        try:
            payload = json.loads(saved_script.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return not_tried("there is no saved script")
        if payload.get("human_reviewed") or payload.get("origin") not in ("claude", "gemini-free"):
            return not_tried("the script is not the writer's")
        sentence = lw.sentence_of(payload.get("narration_script") or "", line["text"])
        from src.operator_photos import requests
        chosen = requests(topic["id"], payload.get("narration_script") or "", feedback)
        if not sentence or sentence in chosen or sentence in pl.protected_sentences(payload):
            return not_tried("it is the opening, the payoff, the closing line or one with a figure the cover shows"
                             if sentence else "the script does not have it")
        left = config.RUN_DEADLINE_MINUTES * 60 - (worker_deadline.production_seconds(run_id) or 0)
        if left < self.ROOM_TO_RENDER + lw.ROOM_SECONDS:
            return not_tried(f"the run has {left / 60:.0f} minutes left")
        photos = pl.pool_descriptions(self.visual_engine.assets_dir / topic["id"], line["unused"])
        if not photos:
            return not_tried("no unused photo has a description")
        title, new, why, photo = topic.get("title", run_id), "", "", ""
        try:
            voice = json.loads((run_dir / "voice.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            voice = {}
        letters = len(payload["narration_script"])
        price = voice_cost_usd(str(voice.get("provider") or ""), letters, voice.get("tier"))
        take = f"one voice take of {letters} characters, about ${price:.2f}"
        spent = summarize_run_cost(self.db, run_id)["total_usd"]
        log.info("Beat %s has no photo: its line is said again once, toward one of %d unused photo(s): “%s”. It "
                 "costs the writer, both fact checks and, when it is taken, %s.",
                 line["beat"], len(photos), sentence, take)
        self._progress_note(run_id, title, 1, "Rewording the one line no photo shows")
        lw.record(run_dir, sentence=sentence, outcome="started")

        def as_it_was() -> None:
            (run_dir / "script_metadata.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False),
                                                         encoding="utf-8")
            self.db.update_run(run_id, "producing", script_payload=payload)
        script: dict[str, Any] = {}
        try:
            draft = copy.deepcopy(payload)   # its credits are added again after the checks, never twice
            draft["caption"] = beat_images.credit_caption(draft.get("caption") or "", {"images": []}, [])
            revised = self._write_and_check_script(topic, run_id, run_dir, dry_run, initial_payload=draft,
                                                   initial_notes=lw.brief(sentence, photos), keep_opening=True)
            sheet = fact_sheet.used_sheet(topic["id"], topic) or {}
            new, why = lw.problem(payload, revised, sentence, [
                *(str(f.get("statement") or "") for f in sheet.get("facts") or []), *(p["text"] for p in photos)])
            if new:
                verdicts = pl.judge(revised["narration_script"], photos, title)
                if verdicts is None:
                    raise ProviderUnavailable("No model could say whether a photo shows the reworded line")
                photo = lw.shown_by(verdicts, new, photos)
                if not photo:
                    new, why = "", "no unused photo shows it as it is said now"
            if new:   # the old script with that one sentence, checked as the copy it is
                script = lw.with_sentence(payload, revised, sentence, new)
                self._verify_final_copy(script, topic, approved=payload)
        except JobCancelled:
            as_it_was()
            raise
        except Exception as e:  # noqa: BLE001 - a repair: the run ends as it would have
            if provider_outage(e) is not None:
                lw.forget(run_dir)
                as_it_was()
                log.info("Beat %s: a provider outage stopped the rewording; it may be tried again.", line["beat"])
                raise
            new, why = "", f"it did not pass its checks: {pl.clip(str(e), 160)}"
        cost = max(0.0, summarize_run_cost(self.db, run_id)["total_usd"] - spent)
        if not new:
            log.info("Beat %s: the reworded line is not taken: %s. The writer and the checks cost $%.2f.", line["beat"],
                     why, cost)
            lw.record(run_dir, sentence=sentence, outcome="not taken", why=why, cost_usd=round(cost, 4))
            improve.note("video.picture_relevance", f"before the run was given up, the line “{pl.clip(sentence, 120)}” "
                         f"was said again once and not taken: {why}", source="line_rewording")
            as_it_was()
            return False, (f"That line was said again once and not used: {why}. The writer and the checks for it cost "
                           f"${cost:.2f}.")
        log.info("Beat %s: said again as “%s” (%s shows it). The writer and the checks cost $%.2f; now %s.",
                 line["beat"], new, photo, cost, take)
        # before the script is saved: a run that dies between the two never buys a second score (_own_music)
        lw.record(run_dir, sentence=sentence, outcome=lw.TAKEN, now=new, photo=photo, cost_usd=round(cost, 4))
        script["picture_lines_note"] = "\n".join(n for n in (
            payload.get("picture_lines_note"),
            f"{pl.NOTE_LABEL}: one line was reworded so that a photo shows it, with the same facts: “{new}” "
            f"(it was “{sentence}”). It cost ${cost:.2f} for the writer and the checks, and {take}.") if n)
        saved_script.write_text(json.dumps(script, indent=2, ensure_ascii=False), encoding="utf-8")
        self.db.update_run(run_id, "producing", script_payload=script)
        from src import note_check
        inputs = self._script_inputs(topic, request=note_check.identity(feedback))
        Checkpoints(run_dir).complete("script", inputs, [saved_script])
        return True, ""

    def _run_stages(self, topic, run_id, run_dir, auto_approve, dry_run, previous_status,
                    again: bool = False) -> dict[str, Any]:
        """The stages from the photos to the review. `again`: a second pass of the same run, on the same card."""
        from src.audio_engine import run_voice
        with run_context(run_id), run_voice(self._run_voice_key(dry_run)):
            self._check_cancel(run_id)
            card, self.progress_msg_id = (getattr(self, "progress_msg_id", None) if again else None), None
            feedback = self._feedback()
            if feedback.get("reason") and not feedback.get("first_topic"):
                self.db.set_setting("regenerating:" + run_id, regeneration_note(feedback))
            try:
                self.progress_msg_id = card or self.telegram_bot.send_progress_card(run_id, topic["title"])
            except Exception:
                pass

            self._check_cancel(run_id)
            # 1. Visual assets first: fail before spending on LLM/TTS calls. Any photo never looked at (added after
            # an approval) is screened first, so the video uses only photos with a verdict (2026-10-25).
            # before screening: a photo fetched again is screened as it is now
            scene_media, still_turned = self._video_photos(topic)
            self._still_turned = set(still_turned or ())  # the reserve photos (_reserve_stills) skip these too
            from src.image_review import strong_stems
            # The carousel: no context
            self._strong_stems = strong_stems(self.visual_engine.assets_dir / topic["id"])
            hero_img = self.visual_engine.hero_image(scene_media, avoid=self._photo_in_use(run_id))
            log.info("Scene media: %d items.", len(scene_media))
            self._writer_pictures = (run_id, self._writer_list(topic, scene_media))

            from src.checkpoints import Checkpoints, file_inputs
            # rc98: a process that died in a repair left the best pass aside, with its bed and its stage records: back
            # in place before any stage reads them
            from src import best_pass
            best_pass.resume(run_dir)
            checkpoints = Checkpoints(run_dir)
            timer, t0 = StageTimer(run_dir), time.perf_counter()

            from src import note_check
            fb = self._feedback()
            request = note_check.identity(fb)
            script_inputs = functools.partial(self._script_inputs, topic, request=request)
            saved_script = run_dir / "verified_script.json"
            saved = json.loads(saved_script.read_text(encoding="utf-8")) if saved_script.exists() else {}
            keeps = bool(saved.get("guardrail_passed")) and self._keeps_script(checkpoints, script_inputs, saved,
                                                                               topic["id"])
            # a take already made of it says how long it runs: no measurement does better
            too_long_now = keeps and not self._take_fits(checkpoints, run_dir, saved, dry_run) and \
                self._spoken_length_now(saved)
            kept_words = False  # a script carried over word for word: its voiceover carries over too
            from src import operator_copy
            operator_copy.carry(self.db, fb.get("from_run") or getattr(self, "reuse_from", None), run_id)
            if too_long_now:
                # A re-render of a run whose take ran over: the saved script is shortened for the voice's measured
                # pace (ElevenLabs is never stretched), then fact-checked again as any revision is.
                log.info("The saved script runs long for this voice; revising it: %s", too_long_now[:160])
                payload = self._write_and_check_script(topic, run_id, run_dir, dry_run,
                                                       initial_payload=saved, initial_notes=too_long_now)
                saved_script.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
                checkpoints.complete("script", script_inputs(), [saved_script])
            elif keeps:
                payload = self._with_operator_copy(topic, run_id, saved)
                log.info("Resuming with verified script inputs and intact metadata.")
                if payload is not saved:
                    saved_script.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
                    checkpoints.complete("script", script_inputs(), [saved_script])
            else:
                if (fb.get("reason") in SCRIPT_REASONS or revises_script(fb)) and fb.get("previous"):
                    # Regenerate after your review: the previous script is revised for what you said,
                    # instead of being rewritten blind.
                    reason = REASONS.get(fb.get("reason"), "the wording")
                    note = (f"The reviewer sent the previous version back for {reason}. "
                            "Revise the script using only the verified facts.")
                    payload = self._write_and_check_script(topic, run_id, run_dir, dry_run,
                                                           initial_payload=fb["previous"], initial_notes=note)
                else:
                    kept = self._script_from_previous(fb)
                    skip_library = kept is not None or fb.get("from_run") or fb.get("first_topic") or request
                    library = None if skip_library else self._script_from_library(topic)
                    if kept is not None:
                        # The review was about pictures, sound or the cover: the script it passed stays word for
                        # word, so its voiceover carries over too (a regeneration rewrote it, 2026-10-24).
                        payload, kept_words = self._with_operator_copy(topic, run_id, kept), True
                        from src import line_rewording, prevoice_lines
                        if not fb.get("from_run") or not prevoice_lines.rewords_for(fb):
                            # in the run's folder: a resume no longer knows that the words were to be kept
                            line_rewording.record(run_dir, outcome=line_rewording.KEPT)
                        log.info("Script kept from %s: %s.", fb.get("from_run") or self.reuse_from,
                                 f"the review was about {fb.get('reason')}, not the words" if fb.get("from_run") else "reused as asked")
                    elif library is not None:
                        payload = self._library_payload(topic, run_id, run_dir, dry_run, library)
                    else:
                        payload = self._write_and_check_script(topic, run_id, run_dir, dry_run)
                saved_script.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
                checkpoints.complete("script", script_inputs(), [saved_script])
            from src import topic_updates
            topic_updates.kept_record(self.db, run_id, topic)   # after its script: one of before is never named as new

            def for_voice(script: dict[str, Any], kept: bool) -> dict[str, Any]:
                note_check.unchanged(self._feedback(), request)
                from src import operator_photos
                final = self._script_for_voice(topic, run_id, run_dir, dry_run, script, scene_media, checkpoints, kept,
                                               saved_script, script_inputs, expected_note=request)
                ordered = operator_photos.requests(topic["id"], final["narration_script"], self._feedback())
                operator_photos.prepare(ordered, scene_media)
                return final
            payload = for_voice(payload, kept_words)

            timer.record("script_and_fact_check", time.perf_counter() - t0)
            if getattr(self, "progress_msg_id", None):
                try:
                    self.telegram_bot.update_progress_card(self.progress_msg_id, 1, 5, topic["title"], run_id, "Fact check & script verified")
                except Exception:
                    pass

            self._photo_pool_gate(topic, run_id, payload)

            # 4-5. Audio (reused when resuming)
            self._check_cancel(run_id)
            note_check.unchanged(self._feedback(), request)
            from src.audio_engine import VOICEOVER_FILE, voiceover_file
            words_path = run_dir / "words.json"
            voice_path = run_dir / "voice.json"  # which provider made it, and whether it's licensed
            voice_inputs = self.voice_inputs(payload["narration_script"], dry_run)
            # A regeneration keeps its paid voice, unless this run would be voiced by another provider now.
            self._seed_voice_from_previous(run_dir, payload["narration_script"],
                                           wanted=self.audio_engine.preferred_provider(voice_inputs["allow_paid"]))
            vo_path = voiceover_file(run_dir)  # after the carry-over: the WAV, or a take made before QF-08
            saved_voice = json.loads(voice_path.read_text(encoding="utf-8")) if voice_path.exists() else {}
            # A real run never reuses an unlicensed (test) voiceover. Older runs without voice.json
            # predate this record, so they are re-voiced too.
            # A narration a little over the limit is spoken slightly faster (the script stage accepted it so).
            speech_speed = self._speech_speed(payload["narration_script"], voice_inputs)
            licensed_req, allow_paid = voice_inputs["licensed_only"], voice_inputs["allow_paid"]
            t0 = time.perf_counter()
            reusable = self.voice_reusable(checkpoints, voice_inputs, saved_voice, dry_run)
            if reusable and vo_path.exists():
                from src.script_engine import duration_problem as _too_long
                if _too_long(self.audio_engine.get_duration(vo_path)):  # a saved take that failed the limit: made again
                    log.info("The saved voiceover does not fit the length limit; making it again.")
                    reusable = False
            if reusable:
                words = json.loads(words_path.read_text(encoding="utf-8"))
                log.info("Resuming with the existing voiceover.")
            else:
                from src.audio_engine import calibrate_pace
                from src.script_engine import refit_speed
                vo_path = run_dir / VOICEOVER_FILE  # a new take is always the WAV (QF-08)

                def voice_at(speed):
                    note_check.unchanged(self._feedback(), request)
                    made = self.audio_engine.generate_narration(payload["narration_script"], vo_path, licensed_only=licensed_req,
                                                                allow_paid=allow_paid, speed=speed)
                    calibrate_pace(self.audio_engine.last_provider,
                                   self.audio_engine.eleven_voice if self.audio_engine.last_provider == "elevenlabs" else self.audio_engine.voice,
                                   payload["narration_script"], self.audio_engine.get_duration(vo_path), speed=speed)
                    return made
                self.audio_engine.timing_retries = 0   # one timing retry per voice stage, a recovery take too (F7)
                self.last_short_take = None
                with stage_context("voice"):
                    words = voice_at(speech_speed)
                    # A read that came out over the voice ceiling: a voice that honours its rate setting (Azure, Edge)
                    # is made once more at the rate the overrun needs; ElevenLabs (seeded: the same text reads the same
                    # length) is not read again. A take is never time-stretched (the operator heard a 4% stretch as
                    # awkward, 2026-10-25).
                    words, speech_speed = self._fit_take(vo_path, words, speech_speed, voice_at, voice_inputs)
                # A take still under the minimum, from any provider: the script is extended with verified facts at the
                # take's own pace, checked again in full (the script stage's calls), and voiced once more (never
                # slowed or stretched). voice_at reads the extended payload.
                extended = self._extend_short_take(topic, run_id, run_dir, dry_run, payload, vo_path, for_voice)
                if extended is not None:
                    payload, short_take = extended
                    voice_inputs = self.voice_inputs(payload["narration_script"], dry_run)
                    speech_speed = self._speech_speed(payload["narration_script"], voice_inputs)
                    first_band = self.last_take_band
                    with stage_context("voice"):
                        words = voice_at(speech_speed)
                        # the same ceiling handling as a first take (review F3); its short branch does nothing
                        words, speech_speed = self._fit_take(vo_path, words, speech_speed, voice_at, voice_inputs)
                    self.last_take_band = first_band   # voice.json's first_take stays the first take
                    short_take["seconds_after"] = round(self.audio_engine.get_duration(vo_path), 2)
                    self.last_short_take = short_take
                words_path.write_text(json.dumps(words), encoding="utf-8")
                v_tier = getattr(self.audio_engine, "last_tier", None)   # QF-127: the tier and the basis of the status
                v_plan = None if v_tier is None else getattr(self.audio_engine, "last_plan_status", None)
                voice_path.write_text(json.dumps({"provider": self.audio_engine.last_provider,
                                                  **voice_identity(self.audio_engine),
                                                  **({} if v_tier is None else {"tier": v_tier}),
                                                  **({} if v_plan is None else {"plan_status": v_plan}),
                                                  "licensed": self.audio_engine.last_licensed,
                                                  "licence_basis": getattr(self.audio_engine, "last_licence_basis", ""),
                                                  # takes made again for broken word timings (rc-wordtiming F7)
                                                  **({"timing_retries": self.audio_engine.timing_retries}
                                                     if getattr(self.audio_engine, "timing_retries", 0) else {}),
                                                  **({"first_take": self.last_take_band}
                                                     if getattr(self, "last_take_band", None) else {}),
                                                  **({"short_take_recovery": self.last_short_take}
                                                     if getattr(self, "last_short_take", None) else {})}),
                                  encoding="utf-8")
                from src.audio_provenance import record_voice
                record_voice(vo_path, self.audio_engine.last_provider, self.audio_engine.last_licensed,
                             payload["narration_script"], tier=v_tier, plan_status=v_plan)
                checkpoints.complete("voice", voice_inputs, [vo_path, words_path, voice_path])
                if self.audio_engine.fallback_reason:
                    r_label = html.escape(self.db.run_label(run_id))
                    _notice(self, f"🔁 <b>Voice fallback</b>\n\n<b>{r_label}</b>\n\n"
                            f"{html.escape(self.audio_engine.fallback_reason)}\n\nVoiced by: <b>{html.escape(self.audio_engine.last_provider)}</b>.",
                            section="info",
                            key=f"voice-fallback-run:{run_id}", run=run_id)
            v_prov = (saved_voice.get("provider") if reusable else self.audio_engine.last_provider) or "unknown"
            v_lic = voice_licence.record_licensed(saved_voice) if reusable else self.audio_engine.last_licensed
            # the provider as the operator knows it (ElevenLabs, Edge TTS), its licence in words inside the brackets:
            # "Elevenlabs (🟢 Commercially Licensed)" read "Elevenlabs ( Commercially Licensed)" where the dot is not
            # drawn (dev review card, 2026-12-18)
            from src.provider_watch import voice_name
            lic_badge = "commercially licensed" if v_lic else "not commercially licensed: review and test only"
            payload["voice_note"] = (f"🎙️ Voice: {voice_name(v_prov)} ({lic_badge})"
                                     + (f", read {round((speech_speed - 1) * 100)}% faster to fit the time limit"
                                        if speech_speed > 1 else ""))
            self._note_voice_provider(run_id, payload, v_prov)
            vo_dur = self.audio_engine.get_duration(vo_path)
            timer.record("voiceover", time.perf_counter() - t0)
            log.info("Voiceover: %.2fs, %d words timed.", vo_dur, len(words))
            if getattr(self, "progress_msg_id", None):
                try:
                    self.telegram_bot.update_progress_card(self.progress_msg_id, 2, 5, topic["title"], run_id,
                                                           f"voiceover {'reused' if reusable else 'made'}, {vo_dur:.1f} s long")
                except Exception:
                    pass
            if lost := operator_copy.lose(self.db, run_id, payload):   # the words are final now: said on the card
                payload["operator_copy_note"] = lost
            # Checked before any rendering: the master is exactly as long as the voiceover.
            from src.script_engine import duration_problem
            too_long_or_short = duration_problem(vo_dur)
            if too_long_or_short:
                raise RuntimeError(too_long_or_short)
            # Image preparation (upscaling, colour balance) needs neither music nor the bed, so it runs
            # while they are made. It starts only once the voiceover has passed, as before.
            prep_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="image-prep")
            with stage_context("media"):
                prepared = submit_with_context(prep_pool, self._prepare_images, scene_media, hero_img, run_dir)
            prep_pool.shutdown(wait=False)  # the worker finishes its one job; the caller collects it
            try:
                return self._produce_bed_and_render(topic, run_id, run_dir, payload, scene_media, hero_img,
                                                    vo_path, words_path, vo_dur, words, checkpoints, file_inputs,
                                                    auto_approve, dry_run, previous_status, prepared)
            except BaseException:
                if not prepared.done():
                    log.info("Run stopped; waiting for image preparation to finish before cleaning up.")
                concurrent.futures.wait([prepared])
                raise

    def _photo_pool_gate(self, topic, run_id, payload) -> None:
        """Before the paid voice (decisions/QF-58-gate.md, Option A): the pool is refilled for the photo beats the
        checked script will have (scene_planner.estimated_photo_beats; one bounded search, not repeated within the
        refresh period), and a Reel whose pool is no longer ready at the floor (photos removed or replaced since the
        run started) stops here, with its checked script saved, before any voice is paid for. Run before the first take
        and again before a short take's extension is voiced (its added sentences add photo beats; review F1)."""
        tid = topic["id"]
        if not (config.VIDEO_HEIGHT > config.VIDEO_WIDTH and host_state.exists(ASSETS_DIR / tid / "credits.json")):
            return
        from src.asset_pipeline import ensure_pool, not_ready_reason, pool_ready
        from src.scene_planner import estimated_photo_beats, script_asks_for_graphics
        from src.visual_engine import MissingAssetsError
        expected = estimated_photo_beats(payload.get("narration_script") or "", script_asks_for_graphics(payload))
        if not ensure_pool(topic, ASSETS_DIR, beats=[{}] * expected) and not pool_ready(tid, ASSETS_DIR):
            self.db.update_run(run_id, "producing", script_payload=payload)
            raise MissingAssetsError(f"Photo pool for {tid} not ready before the voice: {not_ready_reason(tid, ASSETS_DIR)}")

    def _speech_speed(self, script: str, voice_inputs: dict[str, Any]) -> float:
        """A narration a little over the limit is spoken slightly faster (the script stage accepted it so); a voiceover
        made at another speed is not reused (voice_inputs["speed"], set here; normal ones keep their inputs)."""
        from src.script_engine import fit_speed
        speed = fit_speed(script) or 1.0
        if speed != 1.0 and self.audio_engine.preferred_provider(voice_inputs["allow_paid"]) == "elevenlabs":
            # Production's ElevenLabs model ignores its speed setting (a take asked to be 5% faster read 1%
            # slower), so it is never asked (the script stage already plans its narration to fit as written).
            speed = 1.0
        if speed != 1.0:
            voice_inputs["speed"] = speed
        return speed

    def _script_for_voice(self, topic, run_id, run_dir, dry_run, payload, scene_media, checkpoints, kept_words,
                          saved_script, script_inputs, *, expected_note: str | None = None) -> dict[str, Any]:
        """The checks a passed script goes through before it is voiced, saved as they change it: its final copy's fact
        verification, each line against the photos, and the review card's opening/payoff/hedge flags. The run's
        script, and a short take's extension (_extend_short_take), take the same path."""
        from src.fact_evidence import current_fact_review
        if not current_fact_review(payload):
            self._script_progress(topic, run_id, "Final fact check")
            try:
                self._verify_final_copy(payload, topic)
            except ValueError as exc:
                payload = self._write_and_check_script(topic, run_id, run_dir, dry_run,
                                                       initial_payload=payload, initial_notes=str(exc))
            saved_script.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            checkpoints.complete("script", script_inputs(), [saved_script])

        # Before the paid voice, each sentence against the photos the video can show (audit 2026-10-28): a
        # concrete line no photo shows goes back to the writer once, while it is still only words.
        checked = self._lines_against_pictures(topic, run_id, run_dir, dry_run, payload, scene_media,
                                               checkpoints, kept_words)
        # A retained review binds the text, but a change in sentence boundaries can expose a dispute.
        from src import fact_sheet
        if checked.get("fact_review"):
            from src import trace_check
            trace_check.confirm_readings(checked, fact_sheet.used_sheet(topic["id"], topic))
        # QF-14 (operator ruling 2026-11-10): an opening that ships without an early signal is flagged on the review
        # card for the operator to judge; the flag follows the words the run will voice.
        # QF-15 (operator ruling 2026-11-10): likewise a payoff that names none of the opening's nouns.
        # QF-16 (ruling 2026-11-11): likewise an opening, payoff or loop that keeps a qualifier.
        from src.script_engine import hedge_note, hook_signal_note, payoff_note
        hedge_sheet = (fact_sheet.load(checked.get("topic_id") or topic.get("id") or "", max_age_days=3650)
                       if checked.get("fact_sheet") else None)
        for key, flag in (("hook_signal_note", hook_signal_note(checked.get("narration_script") or "")),
                          ("payoff_note", payoff_note(checked.get("narration_script") or "",
                                                      checked.get("payoff_sentence") or "")),
                          ("hedge_note", hedge_note(checked.get("narration_script") or "", hedge_sheet)),
                          # L2: a script about the topic's place, not its subject (dev #62), said on the card
                          ("subject_note", fact_sheet.topic_subject.script_subject_note(checked, topic))):
            if flag != (checked.get(key) or ""):
                checked = {k: v for k, v in checked.items() if k != key} | ({key: flag} if flag else {})
        if checked is not payload:
            payload = checked
            saved_script.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            checkpoints.complete("script", script_inputs(), [saved_script])
        from src import note_check
        feedback = self._feedback()
        request = note_check.identity(feedback) if expected_note is None else expected_note
        note_check.unchanged(feedback, request)
        if request:
            self._script_progress(topic, run_id, "Checking your note against the final words")
            sheet = fact_sheet.used_sheet(topic["id"], topic)
            note_check.before_voice(feedback, payload, sheet, checkpoints, saved_script)
            note_check.unchanged(self._feedback(), request)
        return payload

    def _fit_take(self, vo_path, words, speech_speed: float, voice_at, voice_inputs) -> Tuple[List[Dict[str, Any]], float]:
        """One more take when the first ran over the ceiling, never a time-stretch (the operator heard a 4%
        stretch as awkward, 2026-10-25). A voice that honours its rate (Azure, Edge) is read at the rate the
        overrun needs, within SPEECH_SPEEDUP_MAX. ElevenLabs ignores its speed setting and, with its fixed seed
        (QF-08, ELEVENLABS_SEED), reads the same text to the same length (dev 2026-12-09,
        run_toxic_rivers_first_emperor_1796853806: 39.44 s, read again 39.44 s), so it is never read again as it
        is: a short take goes to _extend_short_take, one still over is left for the length check, which stops the
        run; its re-render then shortens the script for the pace just measured. Returns (words, speed)."""
        from src.audio_engine import honours_speed
        from src.script_engine import TARGET_DURATION_MIN, refit_speed, take_band
        seconds = self.audio_engine.get_duration(vo_path)
        # The take against the band its script was planned for (rc72: planned on the middle half of the takes, so
        # how often a take falls outside it is watched): inside, short (read again), long but kept, or over.
        band = take_band(seconds)
        self.last_take_band = {"seconds": round(seconds, 2), "band": band}
        log.info("Voice take: %.1fs, %s (planned %g-%g s; kept up to %g s).", seconds, band, TARGET_DURATION_MIN,
                 config.HARD_DURATION_CEILING, config.VOICE_DURATION_CEILING)
        if band != "inside":
            from src import improve
            improve.note("voice.take_band", f"first take {seconds:.1f}s: {band}", source="voice")
        # A take under the minimum, from any voice, is not read again as it is (the same text reads the same
        # length): its script is extended (_extend_short_take). One within VOICE_DURATION_CEILING is kept.
        if seconds <= config.VOICE_DURATION_CEILING:
            return words, speech_speed
        if not honours_speed(self.audio_engine.last_provider):
            log.warning("Voiceover ran %.1fs; the same text would read the same length, so it is not read again.",
                        seconds)
            return words, speech_speed
        faster = refit_speed(seconds, speech_speed)
        if not faster:
            log.warning("Voiceover ran %.1fs; fitting it would need more than %.0f%% faster, so it is not "
                        "made again.", seconds, (config.SPEECH_SPEEDUP_MAX - 1) * 100)
            return words, speech_speed
        log.info("Voiceover ran %.1fs; making it once more %.0f%% faster to fit.", seconds, (faster - 1) * 100)
        voice_inputs["speed"] = faster
        return voice_at(faster), faster

    def _extend_short_take(self, topic, run_id, run_dir, dry_run, payload, vo_path, for_voice
                           ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """A take under TARGET_DURATION_MIN after _fit_take (any provider; dev 2026-12-09: Azure read a 90-word script
        in 41.14 s and the run failed with nothing tried): the script goes back through the length edit with
        script_engine.short_take_problems' "extend to N words with more verified facts", worked out at the take's
        own pace, then both fact checks and every pre-voice check again (for_voice). Returns (the extended script,
        the record for voice.json) to voice once more, or None when the take reached the minimum. Raises with the
        take's length and why when the script could not be extended, and MissingAssetsError (the QF-58 gate,
        _photo_pool_gate) when the pool cannot cover the extension's photo beats, before the second take is paid for.
        The take is never slowed or stretched."""
        from src.script_engine import duration_problem, short_take_problems
        seconds = self.audio_engine.get_duration(vo_path)
        notes = short_take_problems(payload["narration_script"], seconds)
        if not notes:
            return None
        before = len(payload["narration_script"].split())
        log.info("Voiceover ran %.1fs, under the minimum; extending the script with verified facts: %s", seconds,
                 notes[0][:200])
        self._check_cancel(run_id)
        self._progress_note(run_id, topic.get("title", run_id), 2,
                            f"Voiceover ran {seconds:.1f} s, under the minimum; extending the script")
        try:
            extended = self._write_and_check_script(topic, run_id, run_dir, dry_run, initial_payload=payload,
                                                    initial_notes=" ".join(notes))
            extended = for_voice(extended, False)
        except (RuntimeError, ValueError) as e:
            raise RuntimeError(f"{duration_problem(seconds)} Extending the script with verified facts failed: "
                               f"{str(e)[:300]}") from e
        after = len(extended["narration_script"].split())
        if after <= before:
            raise RuntimeError(f"{duration_problem(seconds)} The extended script is not longer ({before} -> {after} "
                               "words), so it is not voiced again.")
        self._photo_pool_gate(topic, run_id, extended)   # its added sentences add photo beats: checked before paying
        log.info("Script extended from %d to %d words after a %.1fs take; voicing it once more.", before, after, seconds)
        return extended, {"seconds": round(seconds, 2), "words_before": before, "words_after": after}

    @staticmethod
    def _keeps_script(checkpoints, script_inputs, saved: dict[str, Any], topic_id: str) -> bool:
        """Whether a resumed run goes on with its script: its record holds; or, for a run from before rc98 whose own
        script stage built the topic's first fact sheet, the record names none and the script's signed fact review is
        current. Where a sheet was shipped the record alone decides: the review reads the sheet it names, not the one
        this host uses today."""
        if checkpoints.reusable("script", script_inputs()):
            return True
        from src.fact_evidence import current_fact_review
        shipped = config.DATA_DIR / "fact_sheets" / f"{topic_id}.json"
        return not shipped.is_file() and checkpoints.reusable("script", script_inputs(shipped)) and \
            current_fact_review(saved)

    def _take_fits(self, checkpoints, run_dir: Path, saved: dict[str, Any], dry_run: bool) -> bool:
        """Whether this run has a take of exactly this script that it may use and that fits the length limits."""
        from src.audio_engine import voiceover_file
        from src.script_engine import duration_problem
        take = voiceover_file(run_dir)
        if not take.is_file():
            return False
        try:
            voice = json.loads((run_dir / "voice.json").read_text(encoding="utf-8"))
            made_for = self.voice_inputs(saved.get("narration_script") or "", dry_run)
            return self.voice_reusable(checkpoints, made_for, voice, dry_run) and not duration_problem(
                self.audio_engine.get_duration(take))
        except Exception as e:  # noqa: BLE001 - a take that cannot be judged keeps nothing: it is measured as before
            log.debug("The saved take was not judged: %s", e)
            return False

    def _spoken_length_now(self, saved: Dict[str, Any]) -> str:
        """Why a saved script would run too long or short when spoken at the voice's current measured pace,
        or "" (also when it can't be measured)."""
        from src.models import ScriptPackage
        from src.script_engine import recall_kept_length, spoken_length_problems
        try:
            recall_kept_length(saved)   # a draft kept at its length stays kept after a restart
            return " ".join(spoken_length_problems(ScriptPackage.model_validate(saved)))
        except Exception as e:  # a resume must not fail on the measurement
            log.debug("Spoken length of the saved script not measured: %s", e)
            return ""

    @staticmethod
    def _prepare_images(scene_media, hero_img, run_dir=None):
        """Upscales low-resolution stills and balances their colour (hero is one of the scenes)."""
        t0 = time.perf_counter()
        scene_media, low_res = ensure_all(scene_media)
        scene_media = colour_balance.balance_all(scene_media)   # a gentle cast and exposure balance (2026-10-29)
        hero_img = prepared_still(hero_img)
        if run_dir is not None:
            StageTimer(run_dir).record("image_prep", time.perf_counter() - t0)
        return scene_media, hero_img, low_res

    def _produce_bed_and_render(self, topic, run_id, run_dir, payload, scene_media, hero_img, vo_path, words_path,
                                vo_dur, words, checkpoints, file_inputs, auto_approve, dry_run, previous_status, prepared):
        self._check_cancel(run_id)
        bed_path = run_dir / "ambient_bed.wav"
        t0 = time.perf_counter()
        from src.delivery_profiles import get_delivery_profile
        from src.audio_provenance import record_bed, audio_source_inputs
        from src.music import load_library, MUSIC_DIR
        profile = get_delivery_profile(payload.setdefault("delivery_profile", "reel_9x16"))
        library_tracks = load_library()
        music_path = run_dir / "music_selection.json"
        self._seed_bed_from_previous(run_dir, vo_path)  # a regeneration keeps the bed made for its voiceover
        from src.checkpoints import portable_inputs
        from src import end_card
        # A Reel ends on the loop bridge (end_card.LOOP_SECONDS; the 2.9 s end card until 2026-11-03), whose sound
        # the bed carries: the bed is sized to the bridge.
        card = profile.width < profile.height
        bed_seconds = vo_dur + end_card.bed_tail(card)
        # The picture's cuts: the narration's beat boundaries (segment_beats, the grid the scene plan cuts on), for the
        # transition whooshes (QF-05: only on a cut, at most two).
        scene_cuts = caption_cut_times([b["end"] - b["start"]
                                        for b in _reel_beats(payload, words, vo_dur, scene_media)])
        bed_inputs = {"voice_and_rules": portable_inputs(run_dir, [vo_path, words_path, Path("src/audio_engine.py"),
                                                                    Path("src/end_card.py"), Path("src/sound_plan.py"),
                                                                    Path("src/music.py")]),
                      "end_card": end_card.LOOP_VARIANT if card else None,
                      "profile": profile.model_dump(),
                      "library": [{k: v for k, v in t.items() if k != "uses"} for t in library_tracks],
                      "library_files": file_inputs([MUSIC_DIR / t["file"] for t in library_tracks]),
                      "selected_sources": audio_source_inputs(bed_path), "scene_cuts": scene_cuts}
        if checkpoints.reusable("bed", bed_inputs):
            music = json.loads(music_path.read_text(encoding="utf-8"))
        else:
            if getattr(self, "progress_msg_id", None):
                try:
                    self.telegram_bot.update_progress_card(
                        self.progress_msg_id, 2, 5, topic["title"], run_id,
                        "Scoring music & sound bed; photos being prepared")
                except Exception:
                    pass
            # The sound plan first: its dominant mood chooses the music (QF-84; never a default mood).
            from src import sound_plan as sound_plan_mod
            with stage_context("media"):
                plan, mood_record = sound_plan_mod.plan_and_mood(words, topic.get("title", ""))  # plan None: word cues
                plan_path = run_dir / "sound_plan.json"
                plan_path.write_text(json.dumps(plan, indent=1), encoding="utf-8")
                own = self._own_music(run_dir)
                if own and isinstance(own.get("mood_record"), dict):
                    mood_record = own["mood_record"]   # one sentence is new: the score it has stays the right one
                # "Music / sound": not the same track
                music = music_for(dict(payload, topic_id=topic.get("id")), bed_seconds, run_dir,
                                  self.audio_engine.voice_quota(),
                                  exclude=self._previous_tracks(self._feedback()),
                                  mood_record=mood_record, published=self.db.music_published_uses(), dry_run=dry_run,
                                  previous=self._previous_music(self._feedback()) if own is None else own)
            self.audio_engine.generate_ambient_bed(bed_seconds, bed_path, words=words,
                                                  music_path=music["path"], sr=profile.audio_sample_rate,
                                                  loop_seamless=profile.loop_seamless, sound_plan=plan,
                                                  end_card_at=vo_dur if card else None, scene_cuts=scene_cuts)
            if bed_path.is_file():
                record_bed(bed_path, music, sfx=self.audio_engine.last_sfx_sources,
                           endings=self.audio_engine.last_music_endings)
                music_path.write_text(json.dumps(music, default=str, indent=2), encoding="utf-8")
                bed_inputs["selected_sources"] = audio_source_inputs(bed_path)
                checkpoints.complete("bed", bed_inputs, [bed_path, music_path, plan_path,
                                                         bed_path.with_suffix(".wav.rights.json")])
        payload["music_note"] = music_note(music)
        if music["credit"] and music["credit"] not in payload["caption"]:  # CC BY needs attribution
            payload["caption"] = f"{payload['caption']}\n{music['credit']}"
        # The tracks this bed was made from (a carried-over bed too); a use counts only once the Reel is published.
        self.db.record_music_selection(run_id, music_selection_rows(music))
        StageTimer(run_dir).record("music_and_bed", time.perf_counter() - t0)

        def bed_for_cuts(durations, *, opening_offset_s=0.0):
            # Picture holds/repairs can remove planned cuts after the first bed was made.
            # Re-mix locally from the selected music and saved plan, without selecting
            # or generating another score, before the master hashes its audio input.
            nonlocal scene_cuts
            if opening_offset_s:
                from src import card_composition
                saved_plan = json.loads((run_dir / "sound_plan.json").read_text(encoding="utf-8"))
                return card_composition.mix_opening_bed(
                    self.audio_engine, music, bed_path, words, saved_plan, bed_seconds, vo_dur,
                    durations, opening_offset_s, sample_rate=profile.audio_sample_rate,
                    loop_seamless=profile.loop_seamless, end_card=card)
            actual_cuts = caption_cut_times(durations)
            if actual_cuts == scene_cuts:
                return
            saved_plan = json.loads((run_dir / "sound_plan.json").read_text(encoding="utf-8"))
            self.audio_engine.generate_ambient_bed(
                bed_seconds, bed_path, words=words, music_path=music["path"],
                sr=profile.audio_sample_rate, loop_seamless=profile.loop_seamless,
                sound_plan=saved_plan, end_card_at=vo_dur if card else None,
                scene_cuts=actual_cuts)
            record_bed(bed_path, music, sfx=self.audio_engine.last_sfx_sources,
                       endings=self.audio_engine.last_music_endings)
            scene_cuts = actual_cuts
            bed_inputs["scene_cuts"] = actual_cuts
            bed_inputs["selected_sources"] = audio_source_inputs(bed_path)
            checkpoints.complete("bed", bed_inputs, [bed_path, music_path, run_dir / "sound_plan.json",
                                                     bed_path.with_suffix(".wav.rights.json")])

        return self._render_approve_publish(topic, run_id, run_dir, payload, scene_media, hero_img,
                                            vo_path, bed_path, words, vo_dur, auto_approve, dry_run, previous_status,
                                            prepared, bed_for_cuts)

    def _write_and_check_script(self, topic, run_id, run_dir, dry_run, initial_payload=None, initial_notes="",
                                keep_opening: bool = False) -> Dict[str, Any]:
        """The writer and both fact checks, until a draft passes or the run's drafts are used up. `keep_opening`: a
        passed draft is not revised for the form of its first sentence (only another line was asked for)."""
        tid = topic["id"]
        from src import note_check
        feedback = self._feedback()
        revision_notes, payload = initial_notes, initial_payload
        # The hook's form, learned from how earlier Reels' first three seconds did (src/hook_learning.py). The
        # writer is steered; the form it actually wrote is what is measured.
        from src import hook_learning
        hook_form, hook_why = hook_learning.for_run(self.db, run_id, topic)
        from src import engagement_learning
        asks, asks_why = engagement_learning.for_run(self.db, run_id)   # share line and caption question forms
        topic = {**topic, "hook_form": hook_form, "engagement_forms": asks}

        revision, claims = 0, findings_count(revision_notes)   # claims: those the latest rejection names
        revising = bool(revision_notes and payload)   # a script asked to be revised (its notes given)

        def stage() -> str:   # the draft being made, numbered as the fact checks number it
            named = f"Revising draft {revision}" if revision else "Revising the script" if revising else "Writing draft 1"
            return named + (f" ({claims} claim{'s' * (claims != 1)})" if claims and (revision or revising) else "")

        def show(text: str) -> None:  # step 1 is long; the card names the sub-step it is on (batch 2026-12-09)
            # The engine counts its own attempts at each draft ("Writing draft 2 of 3" is attempt 2 of draft 1):
            # they are shown as attempts of the draft the fact checks number, the claims count kept beside them
            attempt = re.match(r"(?:Writing draft|Draft) (\d+ of \d+)( rejected .*| by .*)?$", text)
            self._script_progress(topic, run_id, f"{stage()} · attempt {attempt[1]}{attempt[2] or ''}"
                                  if attempt else text)
        self.script_engine.progress = show
        self.script_engine.length_run = run_id  # its drafts' length window is this run's (script_engine)
        # The picture list of this run alone: another run's, or none, leaves the writer without one
        for_run, pictures = getattr(self, "_writer_pictures", None) or ("", [])
        self.script_engine.picture_inventory = list(pictures) if for_run == run_id else []
        given = len(self.script_engine.picture_inventory)
        self.script_engine.picture_topic = topic if given else None
        self.script_engine.visual_options = None
        if given:
            log.info("The writer is given what %d photo%s of this topic show.", given, "s" * (given != 1))
        earlier: List[str] = []  # every draft's rejection, so a later draft can't restate one in new words
        drafts, structural = 0, []  # every draft written, the engine's own structural rejections included
        for revision in range(MAX_FACT_REVISIONS + 1):
            self._check_cancel(run_id)
            if revision_notes and payload:
                show(stage())
            with note_check.writing(feedback):
                payload = self.script_engine.generate_script(topic, revision_notes=revision_notes, previous=payload)
            drafts += getattr(self.script_engine, "last_drafts", 0) or 1
            structural += list(getattr(self.script_engine, "last_draft_problems", None) or [])
            show(f"Fact check of draft {revision + 1}")
            passed, payload, notes = self.script_engine.verify_claims(payload, topic=topic, allow_unreviewed_curated=dry_run)
            log.info("Guardrail (draft %d): %s", revision + 1, notes)
            if passed or payload.get("origin") not in ("claude", "gemini-free"):
                break
            revision_notes, claims = with_earlier_rejections(notes, earlier), findings_count(notes)
            earlier.append(notes)
        if not passed and payload.get("origin") in ("claude", "gemini-free"):
            # The last draft failed on a sentence or two the checker quoted: those are taken out (never
            # rewritten) and the draft is checked again in full, before the run fails closed.
            from src.script_engine import MAX_TRIMMED_SENTENCES, without_blocked_sentences
            trimmed = without_blocked_sentences(payload, notes)
            if trimmed is not None:
                log.info("Last draft blocked on %d sentence(s); checking it without them: %s",
                         len(trimmed["trimmed_sentences"]), " | ".join(trimmed["trimmed_sentences"])[:300])
                self._check_cancel(run_id)
                show(f"Fact check of draft {revision + 1} without its {len(trimmed['trimmed_sentences'])} "
                     "blocked sentence(s)")
                t_passed, t_payload, t_notes = self.script_engine.verify_claims(
                    trimmed, topic=topic, allow_unreviewed_curated=dry_run)
                log.info("Guardrail (draft %d without the blocked sentences): %s", revision + 1, t_notes)
                if t_passed:
                    passed, payload, notes = t_passed, t_payload, t_notes
                else:
                    earlier.append(notes)
                    notes = t_notes
            elif 1 <= findings_count(notes) <= MAX_TRIMMED_SENTENCES:
                # L2: blocked on a claim or two that cannot be taken out as they stand (the closing sentence carries
                # one: #43 draft 3): one surgical edit of only those sentences, then every check again; a draft the
                # edit cannot fix, or that fails a check after it, fails the run as before
                self._check_cancel(run_id)
                blocked = blocked_claims(notes)
                # this draft's findings to edit; the earlier drafts' only as claims never to restate (should-fix 4)
                with note_check.writing(feedback):
                    repaired = self.script_engine.repair_blocked(topic, payload, notes, earlier[:-1])
                if repaired is not None:
                    drafts += 1
                    show(f"Fact check of draft {revision + 1} after its repair")
                    r_passed, r_payload, r_notes = self.script_engine.verify_claims(
                        repaired, topic=topic, allow_unreviewed_curated=dry_run)
                    log.info("Guardrail (draft %d after its repair): %s", revision + 1, r_notes)
                    if r_passed:
                        passed, payload, notes = r_passed, dict(r_payload, repaired_claims=blocked), r_notes
                    else:
                        earlier.append(notes)
                        notes = r_notes
        if not passed:
            curated = self.script_engine._load_curated(tid)
            if curated:
                pkg, reviewed = curated
                if reviewed or dry_run:
                    log.info("Claude script revisions rejected by guardrail; falling back to curated script for '%s'.", tid)
                    payload = self.script_engine._finalize(pkg, topic, origin="curated")
                    payload["human_reviewed"] = reviewed
                    from src.script_engine import curated_human_review
                    review = curated_human_review(tid) if reviewed else None
                    if review:   # who reviewed it and when, signed apart; never counted as a fact check
                        payload["human_review"] = review
                    passed, payload, notes = self.script_engine.verify_claims(payload, topic=topic, allow_unreviewed_curated=dry_run)

        # Soft check on the hook's form: a passed draft that opens in another form than asked is revised once,
        # its first sentence only, and the revision is kept only if it passes the fact checks again and is in
        # the asked form. Accuracy outranks the form: otherwise the passed draft stands. It runs before the
        # share line, the credits and the guardrail record, so an accepted revision gets all of them as any
        # passed draft does (PR review, 2026-11-02: it lost guardrail_passed and failed the fact record).
        written = hook_learning.classify(payload.get("hook_sentence", ""))
        revised = None
        if (passed and hook_form and not keep_opening and written and written != hook_form
                and payload.get("origin") in ("claude", "gemini-free")):
            revised = False
            show("Revising the opening line to the asked hook form")
            try:
                with note_check.writing(feedback):
                    retry = self.script_engine.generate_script(
                        topic, revision_notes=hook_learning.revision_note(hook_form, payload.get("hook_sentence", "")),
                        previous=payload)
                r_passed, retry, r_notes = self.script_engine.verify_claims(retry, topic=topic,
                                                                           allow_unreviewed_curated=dry_run)
                if r_passed and hook_learning.classify(retry.get("hook_sentence", "")) == hook_form:
                    payload, notes, written, revised = retry, r_notes, hook_form, True
                    drafts += 1
            except Exception as e:  # noqa: BLE001 - the passed draft stands whatever the revision does
                log.warning("Hook form revision not used (%s); the passed draft stands.", e)
        if passed:
            # Meta's creator tips (2026-10-25): ask viewers to share, invite them to follow. One line, the
            # writer's when it passes its checks, before the hashtags of both captions; the same line closes
            # the video and the carousel. Placed before the fact review is recorded, so it is part of the copy.
            # Only where every platform the captions reach allows the ask (bait_check.ask_allowed; operator ruling
            # 2026-12-05): the plain line was added and then cut as bait before posting, and the cut took a credit's
            # mark with it (production, 2026-12-18; next release item (23)).
            from src.bait_check import ask_allowed
            from src.script_engine import share_prompt, with_share_line
            share = share_prompt(payload) if ask_allowed(None) else ""
            payload["caption_share"] = share   # what the learning credits (engagement_learning.posted_share)
            if payload.get("caption"):
                # The caption's credits are the pipeline's own (the line below, and the render's). A regeneration
                # starts from the last render's payload, whose credit lines generate_script hands back with the new
                # copy (credits.restore_attribution): kept, they were counted beside the new credit line, and a
                # caption of 2,016 characters came back at 2,319 (production, 2026-12-18). A revision of a verified
                # script (the line-picture rewording) likewise carries the credit line already (Derinkuyu 2026-10-29).
                from src.credits import without_credit_lines   # credit-shaped lines only, never a writer's 🎵 line
                payload["caption"] = with_share_line(without_credit_lines(payload["caption"]), share)
            if payload.get("carousel_caption"):
                payload["carousel_caption"] = with_share_line(payload["carousel_caption"], share)
            # What the video shows is not known yet: every photo it may show, until the plan names those it does
            # (_credit_caption) and the ledger has the last word (credits.add_provenance_attributions; rc97)
            from src.credits import retired_licence
            credit = caption_credit_line({"images": [c for c in load_credits(ASSETS_DIR / tid).get("images", [])
                                                     if not retired_licence(c)]})
            if credit:  # CC BY images must be attributed where the work is shared (the only credit block above)
                payload["caption"] = f"{payload['caption']}\n\n{credit}"
                if len(payload["caption"]) > 2200:
                    passed, notes = False, "Caption plus image credits exceeds Instagram's 2,200 characters."
        payload["guardrail_passed"] = passed
        # How many drafts it took and why: a run of more than two is a finding for the improvement ledger.
        # Every draft the writer produced, not only the fact-check rounds (the record read "1 round" for a run
        # whose log showed two drafts rejected inside the engine: Memnon, 2026-10-25).
        payload["script_rounds"] = max(drafts, revision + 1)
        payload["fact_rounds"] = revision + 1 + (1 if revised else 0)
        payload["script_round_reasons"] = [r[:200] for r in structural + earlier]
        payload["hook_plan"] = {"asked": hook_form, "written": written, "revised": revised, "why": hook_why}
        # QF-150: the caption plan's kept never-end breaks on the narration as it now stands (a trimmed or library
        # script included), with the outcome of the script stage's one caption edit, if one was asked
        from src.script_engine import caption_break_record
        payload["caption_lint"] = {**caption_break_record(payload.get("narration_script") or "",
                                                          payload.get("emphasis_words")),
                                   "edit": (payload.get("caption_lint") or {}).get("edit")}
        payload["engagement_plan"] = {
            "asked": list(asks) if asks else None, "why": asks_why,
            "written": [engagement_learning.classify_share(engagement_learning.posted_share(payload)),
                        engagement_learning.classify_question(
                            engagement_learning.caption_question(payload.get("caption", "")))]}
        from src.fact_evidence import current_fact_review, unchecked_pass
        if passed and not current_fact_review(payload):
            # Operator decision 2026-11-04: a stamp exists only where the automated checkers ran and passed on this
            # copy. No script-stage pass is one (a human-reviewed curated script, an unreviewed one in a dry run,
            # or a draft checked before its share line and credits were added), so nothing is stamped here: the
            # final copy goes through trace_check and evidence_check (_verify_final_copy), the same path for every
            # script, and is stamped there with their signed record.
            payload.pop("fact_review", None)
            log.info("Script passed its stage%s; its final copy is fact-checked before any fact review is recorded.",
                     " without a fact checker (unreviewed curated, dry run)" if unchecked_pass(payload)
                     else " (human reviewed: the review is recorded, not counted as a fact check)"
                     if payload.get("human_reviewed") else "")
        if given:   # how many photos the writer's picture list held, with the run's script
            payload["writer_pictures"] = given
        (run_dir / "script_metadata.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        self.db.update_run(run_id, "producing", script_payload=payload)
        if not passed:
            raise RuntimeError(f"Script rejected by guardrail: {notes}")
        return payload

    def _fit_slides(self, topic, run_dir: Path, payload: dict[str, Any]) -> None:
        """A carousel text that no size sets whole is said shorter before the deck is drawn: one rewrite of those
        slides, fact-checked as an Edit text is, used only when all of them then fit. Else the deck is held with its
        reason, as before. Never raises, except a cancel."""
        import copy
        from src import carousel_lazy
        from src.multi_format import slides_that_do_not_fit
        before = copy.deepcopy(payload)
        try:
            if not carousel_lazy.planned(run_dir) or not (long := slides_that_do_not_fit(payload)):
                return
            log.info("Carousel text that does not fit its slide: %s.", "; ".join(f"{n}: {w}" for n, w in long.items()))
            from src.llm import watch_served
            with watch_served() as wrote:
                cards = self.script_engine.shorten_slides(topic, payload, long)
            if cards is None or slides_that_do_not_fit({**payload, "carousel_slides": cards}):
                log.warning("The slides' text was not shortened to fit; the deck says so.")
                return
            payload["carousel_slides"] = cards
            if (models := payload.get("llm_models")) and wrote:   # its check is by whoever did not write this either
                payload["llm_models"] = {**models, "writer": list(dict.fromkeys(
                    [*(models.get("writer") or []), *wrote]))}
            self._verify_final_copy(payload, topic, approved=before)
            carousel_lazy.seal_words(run_dir, payload)
            payload["slide_fit_note"] = "✂️ Said shorter to fit its slide: " + "; ".join(
                f"slide {n}, “{cards[n - 1]['body']}”" for n in long)
        except Exception as e:  # noqa: BLE001 - the video is finished; its carousel is held with its own reason
            payload.clear()
            payload.update(before)
            if isinstance(e, JobCancelled):
                raise
            log.warning("The slides keep their text (%s).", e)

    def _script_progress(self, topic, run_id: str, text: str) -> None:
        """Step 1's sub-step on the run's progress card ("Revising draft 1 (5 claims)", "Final fact check")."""
        if getattr(self, "progress_msg_id", None):
            try:
                self.telegram_bot.update_progress_card(self.progress_msg_id, 1, 5, topic["title"], run_id, text)
            except Exception as e:  # noqa: BLE001 - the card is a courtesy: it never stops the run
                log.debug("Progress card not updated: %s", e)

    def _verify_final_copy(self, payload, topic, approved=None, only=None):
        """Both fact checks on the public copy, then the signed stamp (FactCheckRefused, a ValueError, when either
        refuses: its findings name every refused claim). `approved` (Edit text, rc87): the copy before the edit; when
        its own review is current and signed on this sheet, only the sentences the edit changed or added are judged
        (trace_check.edit_scope) and the rest keeps that review's verdict, its audits carried into the new record.
        `only` (a correction of an approved carousel, rc102): exactly these sentences are judged, on the sheet as it is
        now, whatever the earlier review was; the record says that nothing else was."""
        from src.fact_evidence import current_fact_review
        from src import fact_sheet, trace_check
        alone = only is not None
        checked = not alone and current_fact_review(payload)
        if not checked:
            # production with no FACT_RECORD_KEY stops before a checker call: nothing could be signed (decision A)
            from src.fact_evidence import require_signing_key
            require_signing_key()
        sheet_path = fact_sheet_path(topic["id"])   # this host's sheet (QF-111), the one the script was written on
        if not sheet_path.is_file():
            raise ValueError("Final package verification requires a fact sheet")
        # checked against the on-subject facts the writer was given (L2 round 3: a left-out fact supports nothing);
        # the signed review still binds the file's digest, a superset of the facts checked
        sheet = fact_sheet.used_sheet(topic["id"], topic, json.loads(sheet_path.read_text(encoding="utf-8")))
        if sheet is None:
            raise ValueError("Final package verification refused an outdated fact sheet. Research it again.")
        if checked:
            trace_check.confirm_readings(payload, sheet)
            return
        prior, only = (None, only) if alone else _edit_review(approved, payload, sheet_path)
        if only == [] and not alone:
            trace_check.confirm_readings(payload, sheet)
        scope = {} if only is None else {"only": only}
        # the models that ANSWERED go on the gate record, not the configured ones
        from src.llm import watch_served
        with watch_served() as t_served:
            if only == []:   # the edit only removed or moved text: nothing new to judge
                passed, audits, notes = True, [], "Edit: no sentence changed or added."
            else:
                passed, _, audits, notes = trace_check.check(payload, sheet, **scope,
                                                             **({"alone": True} if alone else {}))
        payload["copy_check_note"] = trace_check.copy_check_note(payload, sheet)   # rc88: advisory, on the card
        payload["guardrail_passed"] = passed
        payload["final_fact_audits"] = audits
        if not passed:
            raise trace_check.FactCheckRefused("Final public copy failed fact verification: " + notes,
                                               getattr(notes, "items", ()))
        with watch_served() as e_served, trace_check.may_be_missing():   # marked, and made up before it posts (rc102)
            if only == []:
                evidence = ("pass", 100.0, [], "Edit: no sentence changed or added.")
            else:
                evidence = trace_check.evidence_check(payload, sheet, **scope, **({"alone": True} if alone else {}))
        status, confidence, evidence_audits, evidence_notes = evidence
        payload["second_check"] = {"status": status, "confidence": confidence,
                                    "audits": evidence_audits, "summary": evidence_notes}
        if status != "pass":
            payload["guardrail_passed"] = False
            raise trace_check.FactCheckRefused("Final public copy failed evidence verification: " + evidence_notes,
                                               getattr(evidence_notes, "items", ()))
        from src import claude_first
        if e_served and (payload.get("llm_models") or {}).get("order") == claude_first.ENGINE:   # the card names it
            by = [*((payload["llm_models"].get("second_check") or []) if prior is not None else []), *e_served]
            payload["llm_models"] = {**payload["llm_models"], "second_check": list(dict.fromkeys(by))}
            payload["models_note"] = claude_first.card_line(payload["llm_models"])
        from src.fact_evidence import stamp_checked_review
        from src.record_signing import key_problem
        models = trace_check.checker_models()
        served = {"trace_check": t_served, "evidence_check": e_served}
        models = {k: " + ".join(dict.fromkeys(served[k])) if served[k] else v for k, v in models.items()}
        if prior is not None:
            # the unchanged copy keeps its review: that review's audits go on with the edit's; with nothing new to
            # judge no checker ran, and the record says so, naming the earlier review's checker as earlier (D2)
            from src.fact_evidence import EDIT_KEPT, NO_CHECKER
            kept = f"; {EDIT_KEPT} ({str(prior.get('public_fingerprint') or '')[:12]})"
            if only == []:
                for key, run in (("trace_check", prior["trace"]), ("evidence_check", prior["evidence"])):
                    models[key] = f"{NO_CHECKER} (the earlier review's: {run['model']})"
            elif (payload.get("llm_models") or {}).get("order") == claude_first.ENGINE:
                # rc102: who checked the unchanged sentences stays named, so nobody's part of the check is forgotten
                models["evidence_check"] = " + ".join(dict.fromkeys(
                    [*str(prior["evidence"]["model"]).split(" + "), *models["evidence_check"].split(" + ")]))
            audits = audits + list(prior["trace"]["audits"])
            evidence_audits = evidence_audits + list(prior["evidence"]["audits"])
            notes, evidence_notes = str(notes) + kept, str(evidence_notes) + kept
            payload["final_fact_audits"] = audits
            payload["second_check"].update(audits=evidence_audits, summary=evidence_notes)
        if alone:
            said = "; only the carousel's own sentences were judged"
            notes, evidence_notes = str(notes) + said, str(evidence_notes) + said
        if key_problem():
            # development with no FACT_RECORD_KEY (production stopped above): no record can be signed, so none is
            # stamped; the release gate says why and nothing publishes, as with an unsigned record before
            payload.pop("fact_review", None)
            return
        # each run signed as the checkers returned it (FACT_RECORD_KEY), then the gate record and the stamp
        stamp_checked_review(payload, sheet_path, (passed, None, audits, notes),
                             (status, confidence, evidence_audits, evidence_notes), models)

    def _lines_against_pictures(self, topic, run_id, run_dir, dry_run, payload, scene_media, checkpoints,
                                kept_words=False) -> Dict[str, Any]:
        """Each verified sentence against the descriptions of the photos the video can use, before the paid voice
        (src/prevoice_lines.py; production Roman concrete x3, 2026-10-26: "modern concrete / infrastructure" was
        voiced with no licensed photo of it, so after the render it could only be flagged). The concrete sentences
        no photo shows are sent back to the writer once, through the same revision as a fact-check rewrite (the
        writer, both fact checks, length and structure again); a rewording that fails, or still names something
        no photo shows, leaves the verified script as it was, said on the card. Returns the payload to voice,
        stamped with its verdict (a new dict when stamped). One light text-only call per new (script, photos);
        none for a kept or already-voiced script, or one already judged against these photos (resume, re-render,
        a library script that was judged). Never raises, except a cancel."""
        from src import improve, prevoice_lines as pl
        # A regeneration whose reason is the pictures keeps its script, but a line no picture can show may be
        # reworded, minimally (production Derinkuyu re-render, 2026-10-29: "Pictures" kept the script word for word,
        # so the three lines no photo showed went on screen over unrelated photos again). Only those lines change,
        # through the same writer and both fact checks; every other line is kept word for word or the rewording is
        # refused; a reworded script is voiced again (its old take is for other words).
        for_pictures = bool(kept_words) and pl.rewords_for(self._feedback())
        if not pl.enabled() or (kept_words and not for_pictures) or not payload.get("narration_script"):
            return payload
        from src.audio_engine import voiceover_file
        if voiceover_file(run_dir).is_file() and (run_dir / "words.json").is_file():
            return payload  # a take this run already paid for is never thrown away by this check
        try:  # a regeneration resumed before its voice was copied still keeps the words (review, 2026-10-28)
            previous = self._previous_run_dir()
            if not for_pictures and previous is not None and voiceover_file(previous).is_file() and json.loads(
                    (previous / "script_metadata.json").read_text(encoding="utf-8")).get("narration_script") == payload["narration_script"]:
                return payload  # the previous run's paid take is for these exact words: never reworded here
        except (OSError, ValueError, AttributeError):
            pass
        photos = pl.pool_descriptions(self.visual_engine.assets_dir / topic["id"], scene_media)
        if not photos:
            return payload
        # The photos this run's picture side already found for a line are part of the pool (a resume judges the
        # pool it judged before, and pays nothing again).
        side = pl.load_side(run_dir)
        known = {p["file"] for p in photos}
        photos += [p for p in side.get("photos") or [] if isinstance(p, dict) and p.get("file") not in known]
        key = pl.keys(payload["narration_script"], photos)
        stamp = payload.get(pl.STAGE) or {}
        # The kept script's stamp is the previous run's verdict, which left its lines unshown: a pictures regeneration
        # asks again (this run's own checkpoint still holds on a resume). So does a new run of a script whose stamp
        # left lines unshown (a library script whose rewording was refused, production Derinkuyu 2026-10-29, by a
        # caption bug since fixed): another run tries the rewording once more, a resume of this one does not.
        stamped = all(stamp.get(k) == v for k, v in key.items()) and not stamp.get("left")
        # QF-60b: judged under this version or one that differs only in the reconstruction's structured fields (cause,
        # subject words), the record stays current unless it holds a reconstruction verdict without them; one that
        # does is asked again once, for that answer alone.
        current = (stamped and not for_pictures) or checkpoints.reusable(pl.STAGE, key)
        legacy = key if current else pl.legacy_key(stamp, key, checkpoints, for_pictures)
        old_verdicts = pl.record_verdicts(run_dir, legacy) if legacy is not None else None
        if legacy is not None and pl.needs_new_plan(legacy, old_verdicts):
            legacy = None  # the previous question may have treated a specific event as an abstract date
        if legacy is not None and pl.current_without_reconstruction(old_verdicts):
            log.info("Line-picture check before the voice: already judged for this script and these photos.")
            return payload
        title = topic.get("title", run_id)
        self._check_cancel(run_id)
        self._progress_note(run_id, title, 1, "Checking each line against the photos before the voice")
        verdicts = pl.judge(payload["narration_script"], photos, title)
        if verdicts is None:  # not stamped: asked again on the next run of this script
            return payload
        if legacy is not None and old_verdicts:
            # Only the reconstruction fields change: no kind, photo or visual class, so no rewording, no picture
            # search and no other line; the script and its stamp's outcome stand.
            record = run_dir / pl.RECORD_FILE
            try:
                saved = json.loads(record.read_text(encoding="utf-8"))
                saved.update(key)
                saved["verdicts"] = pl.refresh_reconstruction(old_verdicts, verdicts)
                record.write_text(json.dumps(saved, indent=1, ensure_ascii=False), encoding="utf-8")
                checkpoints.complete(pl.STAGE, key, [record])
            except (OSError, ValueError, AttributeError) as e:
                log.debug("Line-picture reconstruction answers not refreshed: %s", e)
                return payload
            return dict(payload, **{pl.STAGE: {k: v for k, v in saved.items() if k not in ("verdicts", "photos")}})
        # Only a line naming a particular thing goes back (prevoice_lines.needs_rewrite); an unshown kind-of-thing line
        # is left to the render's fallback cascade (src/picture_coverage.py).
        # With the payload, protected "marvel" lines the fact check supports with a source are kept from the writer and
        # routed to the render's cascade (illustration panel, 2026-11-02).
        from src.operator_photos import requests
        ordered = requests(topic["id"], payload["narration_script"], self._feedback())

        def unassigned(rows):
            return [v for v in rows if " ".join(v["sentence"].split()) not in ordered]

        missing = unassigned(pl.needs_rewrite(verdicts, payload))
        side_report: Dict[str, Any] = {}
        if missing:  # the picture side first: the reserve photos, then a bounded search for just these lines
            missing, verdicts, photos, side_report = self._picture_side(topic, run_id, run_dir, payload["narration_script"],
                                                                        verdicts, missing, photos)
            missing = unassigned(pl.needs_rewrite(verdicts, payload)) if missing else missing
        protected = [*pl.protected_sentences(payload), *ordered]
        final, final_verdicts, rewritten, left, why_left = payload, verdicts, [], [], ""
        if missing and for_pictures:
            # QF-14: a kept script written before the hook rule may open over the cap or on a label (blocking faults).
            # Its rewording would be refused at its opening and rewritten, and a pictures regeneration refuses any
            # change outside the asked lines: every call would be spent on a result that is always refused. Unless the
            # first sentence is itself an asked line, its words are kept and no call is made. A weak signal alone does
            # not block (operator ruling 2026-11-10): that script is reworded as before, and its opening is not
            # edited again (script_engine._edit_story, once per opening).
            # QF-15: likewise a kept script with a blocking payoff fault (every script written before the rule has no
            # payoff_sentence): its edit would change the penultimate sentence, unless that is itself an asked line. A
            # payoff that only names no opening noun is reworded as before and not edited again (once per payoff).
            # QF-16: likewise a kept script whose opening, payoff or loop states a disputed fact, unless that
            # sentence is itself an asked line.
            from src import fact_sheet
            from src.script_engine import (
                _close_sentences,
                _first_sentence,
                _split_sentences,
                blocking_problems,
                hedge_problems,
                hook_problems,
                payoff_problems,
            )
            narration, asked = payload["narration_script"], [v["sentence"] for v in missing]
            penultimate = (_split_sentences(narration)[-2:-1] or [""])[0]
            hedge_sheet = (fact_sheet.load(payload.get("topic_id") or topic.get("id") or "", max_age_days=3650)
                           if payload.get("fact_sheet") else None)
            hedged = blocking_problems(hedge_problems(narration, hedge_sheet))
            if (blocking_problems(hook_problems(narration)) and _first_sentence(narration) not in asked):
                left, missing = missing, []
                why_left = "the kept script's opening fails the hook rule's cap or label; a rewording would be refused"
                log.info("Line-picture check: the kept script stands (%s).", why_left)
            elif (blocking_problems(payoff_problems(narration, payload.get("payoff_sentence") or ""))
                  and penultimate not in asked):
                left, missing = missing, []
                why_left = "the kept script has no payoff the payoff rule accepts; a rewording would be refused"
                log.info("Line-picture check: the kept script stands (%s).", why_left)
            elif hedged and not any(f"the {w} (" in p and x in asked for p in hedged for w, x in _close_sentences(narration)):
                left, missing = missing, []
                why_left = "the kept script states a disputed fact in its opening, payoff or loop; a rewording would be refused"
                log.info("Line-picture check: the kept script stands (%s).", why_left)
        if missing:
            log.info("Before the voice, %d line(s) name something no photo shows; sent back to the writer once: %s",
                     len(missing), " | ".join(v["sentence"] for v in missing)[:300])
            import copy
            # One rewording, through the writer and both fact checks; only a rewording that leaves no such line is
            # voiced. Decommission 2026-12-08: one round reworded 4 of 17 times; the second round (added
            # 2026-11-02) never ran in a recorded run, so its value is unmeasured, while each try costs that whole
            # pass (once 898 s).
            draft = copy.deepcopy(payload)
            # The writer revises the copy as it wrote it: the image credit block is added again after its checks,
            # never twice (production Derinkuyu, 2026-10-29).
            draft["caption"] = beat_images.credit_caption(draft.get("caption") or "", {"images": []}, [])
            revised = None
            try:
                revised = self._write_and_check_script(topic, run_id, run_dir, dry_run, initial_payload=draft,
                                                       initial_notes=pl.revision_note(missing, photos, minimal=for_pictures))
                from src.fact_evidence import current_fact_review
                if not current_fact_review(revised):
                    self._verify_final_copy(revised, topic)
            except JobCancelled:
                raise
            except Exception as e:  # never lose a verified script: the rewording is a saving, not a new way to fail
                revised, why_left = None, f"the rewording did not pass its checks: {pl.clip(str(e), 120)}"
            if revised is not None and revised.get("origin") != payload.get("origin"):
                # The revision fell back to another script (the curated one): not a rewording of these lines, so
                # the card would name sentences it never changed (review, 2026-10-28)
                revised, why_left = None, "the rewording fell back to another script"
            if revised is not None and for_pictures:
                changed = pl.other_lines_changed(payload["narration_script"], revised["narration_script"],
                                                 [v["sentence"] for v in missing])
                if changed:   # a pictures regeneration keeps every other line word for word, or nothing changes
                    revised, why_left = None, f"the rewording changed other lines too (“{pl.clip(changed[0], 60)}”)"
            if revised is not None:
                lost = pl.protected_rewrite_problem(payload["narration_script"], revised["narration_script"], protected)
                if lost:  # a protected line keeps its numbers and names, or the rewording is refused
                    revised, why_left = None, lost
            if revised is not None:
                again = pl.judge(revised["narration_script"], photos, title)
                now = pl.sentences(revised["narration_script"])
                still = (unassigned(pl.needs_rewrite(again, revised)) if again is not None else
                         [v for v in missing if v["sentence"] in now])
                if still:
                    revised, why_left = None, "the rewording still names something no photo shows"
                else:
                    final, final_verdicts, rewritten = revised, again or [], missing
            if revised is None:
                left = missing
                log.info("Line-picture check: the verified script stands (%s).", why_left)
                try:  # the failed rewording wrote its own payload; the run's record is the verified script again
                    (run_dir / "script_metadata.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False),
                                                                 encoding="utf-8")
                    self.db.update_run(run_id, "producing", script_payload=payload)
                except Exception as e:
                    log.debug("Script record not restored: %s", e)
        for text in pl.findings(rewritten, left, why_left):
            improve.note("video.picture_relevance", text, source="prevoice_lines")
        done = pl.keys(final["narration_script"], photos)
        unshown = unassigned(pl.unshown(final_verdicts))
        out = dict(final, **{pl.STAGE: {**done, "unshown": [v["sentence"] for v in unshown],
                                        "rewritten": [v["sentence"] for v in rewritten],
                                        "left": [v["sentence"] for v in left],
                                        **({"pictured": side_report["covered"],
                                            "writer_calls_saved": side_report["writer_calls_saved"]}
                                           if side_report else {}),
                                        # why a kept script was looked at again, and that its rewording is the only change
                                        **({"regeneration": pl.PICTURES_REASON} if for_pictures else {})}})
        card = pl.note(rewritten, left, why_left, pictured=side_report.get("covered"),
                       regeneration=pl.PICTURES_REASON if for_pictures else "")
        if card:
            out["picture_lines_note"] = card
        else:
            out.pop("picture_lines_note", None)
        try:
            record = run_dir / pl.RECORD_FILE
            record.write_text(json.dumps({**out[pl.STAGE], "verdicts": final_verdicts, "photos": photos}, indent=1,
                                         ensure_ascii=False), encoding="utf-8")
            checkpoints.complete(pl.STAGE, done, [record])
        except (OSError, ValueError) as e:
            log.debug("Line-picture verdict not recorded: %s", e)
        return out

    def _picture_side(self, topic, run_id, run_dir, narration, verdicts, missing, photos):
        """Before a line no photo shows goes back to the writer (production Derinkuyu, 2026-10-29: four such lines
        cost a writer call, both fact checks again and a length edit, 20 minutes, and the rewording was refused),
        the pictures are looked for: the pool's reserve context shots (their descriptions; no call), then a Commons
        search for just those lines (at most pl.GAP_LINES lines, beat_images.PER_BEAT photos each, through the
        same licence, relevance, text and look screens as the render's repair search). After each, the lines are
        judged again against the larger pool (one light text-only call). Returns (the lines still unshown, the
        verdicts, the pool, a report); a photo that shows a line is recorded in run_dir/pl.SIDE_FILE for the
        render, which checks it against its line again. Never raises, except a cancel: on any failure the lines
        go to the writer as before."""
        from src import prevoice_lines as pl
        from src.credits import load_credits
        title, first, started = topic.get("title", run_id), len(photos), time.monotonic()
        topic_dir = self.visual_engine.assets_dir / topic["id"]
        pool, reserve_files, found = list(photos), set(), {}

        def judged_again(lines):
            again = pl.judge(" ".join(v["sentence"] for v in lines), pool, title)
            if again is None:
                return lines, None
            return pl.needs_rewrite(again), again

        merged = {v["sentence"]: v for v in verdicts}
        still = missing
        try:
            try:
                turned = getattr(self, "_still_turned", set()) or set()
                reserve = [p for p in self.visual_engine.reserve_sequence(topic) if p.name not in turned]
            except Exception:
                reserve = []
            more = [d for d in pl.pool_descriptions(topic_dir, reserve) if d["file"] not in {p["file"] for p in pool}]
            if more:
                pool += more
                reserve_files = {d["file"] for d in more}
                still, again = judged_again(still)
                merged.update({v["sentence"]: v for v in again or []})
            if still:
                self._check_cancel(run_id)
                self._progress_note(run_id, title, 1, "Looking for photos of the lines no photo shows")
                lines = pl.sentences(narration)
                wanted = [lines.index(v["sentence"]) + 1 for v in still if v["sentence"] in lines][:pl.GAP_LINES]
                try:
                    seen = {r.get("title") for r in load_credits(topic_dir).get("images", []) if isinstance(r, dict)}
                except (OSError, ValueError):
                    seen = set()
                _, credits = beat_images.source_gaps(
                    [{"text": s} for s in lines], wanted, topic, run_dir / "beat_images", seen=seen,
                    notes="\n".join(f"Beat {lines.index(v['sentence']) + 1}: no photo shows it ({v.get('reason', '')})"
                                    for v in still if v["sentence"] in lines), prefix=pl.GAP_PREFIX,
                    deadline=started + pl.SEARCH_SECONDS)   # the run's whole picture side stays within its budget
                for cred in credits:
                    d = pl.found_description(cred)
                    if d["file"] and d["file"] not in {p["file"] for p in pool}:
                        pool.append(d)
                        found[d["file"]] = dict(cred, line=lines[cred["beat"] - 1] if 0 < cred.get("beat", 0) <= len(lines) else "")
                if found:
                    still, again = judged_again(still)
                    merged.update({v["sentence"]: v for v in again or []})
        except JobCancelled:
            raise
        except Exception as e:  # the picture side is a saving, never a new way for a run to fail
            log.warning("Picture side before the voice could not run (%s); the lines go to the writer.", e)
            return missing, verdicts, photos, {}
        final_verdicts = [merged.get(v["sentence"], v) for v in verdicts]
        names = pl.cited(final_verdicts, pool, first)
        kept = [p for p in pool[first:] if p["file"] in names]
        covered = [v["sentence"] for v in missing if v["sentence"] not in {s["sentence"] for s in still}]
        report = {"covered": covered, "writer_calls_saved": 1 if covered and not still else 0,
                  "reserve": sorted(reserve_files & set(names)), "searched": sorted(found)}
        if kept:
            side = pl.load_side(run_dir)
            had = {p.get("file") for p in side.get("photos") or []}
            record = {"photos": (side.get("photos") or []) + [p for p in kept if p["file"] not in had],
                      "reserve": sorted(set(side.get("reserve") or []) | (reserve_files & set(names))),
                      "found": (side.get("found") or []) + [found[n] for n in names if n in found and n not in had]}
            try:
                (run_dir / pl.SIDE_FILE).write_text(json.dumps(record, indent=1, ensure_ascii=False, default=str),
                                                     encoding="utf-8")
            except OSError as e:
                log.debug("Picture-side record not written: %s", e)
        # The pool the verdicts number: the photos given, then the ones that show a line, in the record's order.
        pool_out = photos + kept
        renumber = {p["file"]: i for i, p in enumerate(pool_out, 1)}
        for v in final_verdicts:
            n = v.get("photo")
            if isinstance(n, int) and 0 < n <= len(pool):
                v["photo"] = renumber.get(pool[n - 1]["file"])
        log.info("Picture side before the voice: %d of %d line(s) now have a photo (%d reserve, %d found by a search "
                 "of %d); %s.", len(covered), len(missing), len(report["reserve"]),
                 len([n for n in names if n in found]), len(found),
                 "no writer call needed" if report["writer_calls_saved"] else
                 f"{len(still)} line(s) still go to the writer")
        return still, final_verdicts, pool_out, report

    def _fit_pictures(self, run_id, topic, beats, scenes, durations, candidates, beat_credits, file_findings=True,
                      kept=None, demoted=None, judged=None, last=False, storyboard=False, run_dir=None, pinned=None):
        """Each photo beat's picture against its line before the render (src/scene_planner.fit_to_lines): a picture
        that does not show it is swapped for one that does, else our matching graphic, else the previous shot is
        held; a line nothing shows is filed (video.picture_relevance, unless `file_findings` is off: the caller
        files them after the hold) and said on the card. Never raises, except a cancel: the plan stays as it was when
        the check fails. `kept` / `demoted`: the last repair rounds' passed fallbacks and failed rungs;
        `judged` / `last`: what the video checks said of the pictures, and whether this is the last repair round;
        `storyboard`: the plan is the operator's approved one (fit_to_lines)."""
        from src import improve
        title = topic.get("title", run_id)
        self._progress_note(run_id, title, 3, "Synthesizing graphics, stills & motion · checking each picture against its line")
        line_beat = {Path(c["upscaled"]): c.get("beat") for c in beat_credits or [] if c.get("upscaled")}
        try:
            from src.config import OUTPUT_DIR
            run_dir = Path(run_dir) if run_dir is not None else OUTPUT_DIR / run_id
            # The reserve photos, offered where the previous shot would otherwise be held over a second line.
            reserve = [Path(r) for r in getattr(self, "_fit_reserve", None) or []]
            fitted, report = fit_to_lines(beats, scenes, candidates, title, durations=durations, line_beat=line_beat,
                                          cancel=lambda: self._check_cancel(run_id),
                                          topic=topic, work_dir=run_dir, kept=kept, demoted=demoted,
                                          judged=judged, last=last, storyboard=storyboard,
                                          **({"pinned": pinned} if pinned else {}),
                                          **({"reserve": reserve} if reserve else {}))
        except JobCancelled:
            raise
        except Exception as e:  # the check is a saving, never a new way for a run to fail
            if pinned:
                from src.visual_engine import MissingAssetsError
                raise MissingAssetsError("Could not place your chosen photo. Check Pictures and retry.") from e
            log.warning("Picture-line check could not run (%s); the plan is kept.", e)
            return list(scenes), {"judged": 0, "cached": 0, "swapped": [], "graphic": [], "held": [], "unshown": [],
                                  "stopped": f"error: {e}"}
        if file_findings:
            for text in fit_findings(report):
                improve.note("video.picture_relevance", text, source="picture_fit")
        if report.get("judged") or report.get("cached"):
            log.info("Picture-line check: %d new look(s), %d cached; %d swapped, %d graphic, %d held, %d with no picture%s.",
                     report["judged"], report["cached"], len(report["swapped"]), len(report["graphic"]),
                     len(report["held"]), len(report["unshown"]), f" ({report['stopped']})" if report["stopped"] else "")
        return fitted, report

    def _picture_side_media(self, topic, run_dir, beats, beat_credits):
        """(reserve stills, found photos' credit records) the check before the voice found for a line
        (prevoice_lines.SIDE_FILE), prepared like the render's own (text and edge screen, prepared_still); a found
        photo is filed under the beat that says its line. ([], []) when none; never raises."""
        from src import prevoice_lines as pl
        side = pl.load_side(run_dir)
        if not side:
            return [], []
        try:
            topic_dir = self.visual_engine.assets_dir / topic["id"]
            turned = getattr(self, "_still_turned", set()) or set()
            stills = [topic_dir / n for n in side.get("reserve") or [] if (topic_dir / n).is_file() and n not in turned]
            if stills:
                stills = beat_images.without_burned_in_text(stills, topic.get("title", ""), 0,
                                                            about=own_lettering.about(topic))
                stills = [prepared_still(p) for p in stills]
            have = {c.get("title") for c in beat_credits}
            found = [dict(c) for c in side.get("found") or [] if isinstance(c, dict) and c.get("file")
                     and Path(c["file"]).is_file() and c.get("title") not in have]
            for cred in found:
                cred["upscaled"] = str(prepared_still(Path(cred["file"])))
                cred["beat"] = beat_of_line(beats, cred.get("line") or "") or cred.get("beat")
            if stills or found:
                log.info("Pictures: %d photo(s) found before the voice for its lines (%d reserve, %d searched).",
                         len(stills) + len(found), len(stills), len(found))
            return stills, found
        except Exception as e:  # a saving, never a new way for a run to fail
            log.warning("Photos found before the voice not offered (%s).", e)
            return [], []

    def _reserve_stills(self, topic, beats, candidates) -> List[Path]:
        """The pool's context shots beyond the usual cap, prepared like the others (text and edge screen,
        prepared_still), as many as the photo beats the candidates' distinct stills cannot cover (still_shortfall):
        offered only where a picture would otherwise repeat (scene_planner.no_repeats). Never raises (none then)."""
        from src.scene_planner import still_shortfall
        try:
            short = still_shortfall(len(beats), candidates)
            if short <= 0:
                return []
            turned = getattr(self, "_still_turned", set())
            offered = {Path(c).stem for c in candidates}  # one found before the voice is offered already
            reserve = [p for p in self.visual_engine.reserve_sequence(topic) if p.name not in turned
                       and not any(o.startswith(p.stem) for o in offered)][:short]
            if not reserve:
                return []
            reserve = beat_images.without_burned_in_text(reserve, topic.get("title", ""), 0,
                                                         about=own_lettering.about(topic))
            reserve = [prepared_still(p) for p in reserve]
            log.info("Pictures: %d photo beat(s) short; %d context photo(s) held in reserve against a repeat: %s.",
                     short, len(reserve), ", ".join(Path(p).name for p in reserve))
            return reserve
        except Exception as e:  # the reserve is a saving, never a new way for a run to fail
            log.warning("Reserve photos not prepared (%s); a short pool repeats or holds pictures instead.", e)
            return []

    HELD_CHECK_CALLS = 8   # new looks a run's held shots may ask for (a cached verdict costs nothing)
    _held_looks: Optional[int] = None   # what is left of it this run (reset where the render stage starts)

    def _line_check(self, run_id, topic, fit_report):
        """(check, keep): check(picture, line) is the light model's verdict on a picture under a line it was not
        planned for (True, False, or None when nobody could look): the fit check's cached verdicts first, at most
        HELD_CHECK_CALLS new looks a run, none once a look fails or the fit check found the model down. keep() saves
        the new verdicts."""
        from src import picture_checks, picture_coverage, picture_sentence
        from src.credits import sha256_file
        folder = Path(config.OUTPUT_DIR) / run_id
        digests = {}
        cache = beat_images.load_fit_cache()
        subject = topic.get("title", topic.get("id", ""))
        down = str(fit_report.get("stopped") or "")
        if self._held_looks is None:
            self._held_looks = self.HELD_CHECK_CALLS
        spent = [False]

        def check(picture, line):
            if (not config.PICTURE_VISION_CHECK or not getattr(config, "PRE_RENDER_PICTURE_FIT", True)
                    or down.startswith(("the picture check could not run", "off", "error"))):
                check.why = "the picture check is off or was found down"
                return None
            # A hold can join two fragments or move the cut. Without a span, require a unique occurrence.
            ask = [{"text": line}]
            plan = picture_coverage.beat_verdicts(folder, ask, subject)
            full = picture_checks.lines_for(folder, ask, plan)[0]
            if not full:
                check.why = "the words cannot be placed in the checked narration"
                return None
            path = Path(picture)
            if not path.is_file() or not (kind := picture_checks.still_kind(path)):
                check.why = "no photo to check"
                return None
            info = path.stat()
            key = (path, info.st_size, info.st_mtime_ns, info.st_ino)
            if kind == "photo" and key not in digests:
                digests[key] = sha256_file(path)
            hit = picture_checks.known(cache, path, full, subject, folder, digests.get(key))
            if hit:
                return hit["fits"]
            if self._held_looks <= 0:
                check.why = "the run's looks are spent"
                return None
            self._check_cancel(run_id)
            self._held_looks -= 1
            spent[0] = True
            if kind == "photo":
                verdict = beat_images.line_fit(path, full, subject, cache, digest=digests[key],
                                               context=picture_sentence.identify(folder, full))
            else:
                verdict = picture_checks.Checks({}, cache, [full], subject, folder, 1).look(0, path)
            if verdict is None:   # the model is down: every further look would wait out its retry
                self._held_looks = 0
                check.why = "the light model could not look"
                return None
            return verdict["fits"]

        check.why = ""   # why the last look without a verdict had none

        def keep():
            if spent[0]:
                beat_images.save_fit_cache(cache)
        return check, keep

    @staticmethod
    def _credit_caption(tid, caption_base, beat_credits, then_clip, then_credits, used_footage, shown, cover=None):
        """(the beat images among the pictures `shown`, the caption crediting them, the topic's photos among them and
        the one the `cover` is drawn from, and the footage)."""
        on = beat_images.used_credits(shown, beat_credits)
        pictured = [*shown, *([cover] if cover else [])]
        text = beat_images.credit_caption(caption_base, beat_images.shown_credits(ASSETS_DIR / tid, pictured),
                                          on + (then_credits if then_clip and then_clip in shown else []))
        return on, footage.with_credits(text, used_footage)

    @staticmethod
    def _number_ground(run_dir, said, pool, shown, credit):
        """The photo a number card stands on (rc104): the photo of its own sentence (`said`: its beat's words) that none
        of `shown` shows (the other beats' pictures, and the hero under an opening card; scene_planner.card_ground),
        when the caption holds its credit with the others' (`credit`: _credit_caption of the pictures shown); else
        None, its plain ground: a photo that cannot be credited is not used."""
        from src.scene_planner import card_ground
        ground = card_ground(run_dir, said, pool, shown)
        if ground is None:
            return None
        try:
            fits = len(credit([*shown, ground])[1]) <= 2200
        except (ValueError, KeyError, OSError) as e:   # its lineage cannot be read
            fits = False
            log.warning("The credit of %s could not be read (%s).", ground.name, e)
        if not fits:
            log.warning("The number card keeps its plain ground: %s cannot be credited in the caption.", ground.name)
        return ground if fits else None

    @staticmethod
    def _redraw_scale(payload, topic, run_dir, hero_img, art, words) -> list:
        """The scale graphic drawn again in place from the payload as it is now (graphics.make_all(only=...)); on a
        failure the clip, its poster and records, and the run's layout holds are put back as they were ([])."""
        folder = Path(run_dir) / "graphics"
        kept = {p: p.read_bytes() for p in folder.glob("graphic_scale.*") if p.is_file()} if folder.is_dir() else {}
        holds = json.loads(json.dumps(payload.get("layout_holds") or []))
        try:
            made = graphics.make_all(payload, topic, folder, photo=hero_img, palette=art, words=words,
                                     only={"scale"})
        except Exception as e:  # noqa: BLE001 - make_all never raises; a broken draw keeps the old one
            log.warning("Scale graphic redraw failed: %s", e)
            made = []
        if not made:
            for p in folder.glob("graphic_scale.*"):
                if p not in kept:
                    p.unlink(missing_ok=True)
            for p, data in kept.items():
                p.write_bytes(data)
            payload["layout_holds"] = holds
        return made

    def _early_scale_check(self, payload, topic, run_dir, hero_img, art, words) -> list:
        """r4 fixes C, item 1c: the scale graphic's still judged by the video check as soon as it is drawn, with a
        direct likeness question on its comparison drawing (video_qa.review_scale_still; review F4). A drawing that
        does not read as its label is excluded for this run and the graphic drawn again
        (graphic_repair.exclude_landmarks), before any video is rendered with it; recorded in the run folder
        (graphic_repair.record_exclusions, review F3) and as a self-healing action (attempt 0). Advisory (review F7):
        bounded by video_qa.SCALE_STILL_TIMEOUT_S, and a timeout or an error leaves the run as it was. Returns the
        recorded rows ([] when nothing changed)."""
        from src import graphic_repair, video_qa
        from src.reference_facts import likeness_name, selected_reference
        still = Path(run_dir) / "graphics" / "graphic_scale.jpg"
        ref = selected_reference(payload.get("scale_fact")) if isinstance(payload.get("scale_fact"), dict) else None
        if ref is None or not still.is_file() or not likeness_name(ref):   # the person is never asked (review G5)
            return []
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            # in the run's context (review G1): its cost is the run's and stage's, and a free-only guard holds
            job = pool.submit(contextvars.copy_context().run, video_qa.review_scale_still, still,
                              video_qa.scale_line(payload), likeness_name(ref))
            report = job.result(timeout=video_qa.SCALE_STILL_TIMEOUT_S)
        except Exception as e:  # noqa: BLE001 - advisory: a timeout or a failure never holds the run
            log.warning("Scale graphic's early check left behind (%s); the video check judges the render.", e)
            report = None
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        if not isinstance(report, video_qa.ScaleStillReport) or report.comparison_reads_as_label:
            return []
        reads_as = " ".join(str(report.comparison_reads_as or "something else").split())
        miss = {"beat": 0, "id": ref["id"], "label": ref["label"],
                "finding": f"the comparison drawing reads as {reads_as}, not as {likeness_name(ref)}"}
        rows = graphic_repair.exclude_landmarks(
            [miss], payload, lambda: self._redraw_scale(payload, topic, run_dir, hero_img, art, words))
        if rows:
            graphic_repair.record_exclusions(run_dir, payload, rows)
            payload.setdefault("self_healing_actions", []).append(
                {"attempt": 0, "before_render": True, "landmark_excluded": rows})
            log.warning("Scale graphic checked before the render: %s", rows)
        return rows

    @staticmethod
    def _repair_stopped(payload, attempt, same):
        """D-16: the card's note and the payload's record when a repair pass would render the flagged span(s) `same`
        exactly as they were (the caller shows the last render and leaves the loop)."""
        from src import graphic_repair
        note = graphic_repair.stop_note(same)
        payload["scene_plan_note"] = "\n".join(n for n in (note, payload.get("scene_plan_note")) if n)
        payload.setdefault("self_healing_actions", []).append(
            {"attempt": attempt, "stopped": "the repair could not change the flagged span(s)",
             "unchanged": graphic_repair.record(same)})
        log.warning("Self-healing stopped before attempt %d's render: %s", attempt, note)

    def _repair_long_holds(self, run_id, topic, beats, scenes, durations, words, pool, fit_report, credited,
                           line_beat=None):
        """A still its own words keep on screen past the Reel's hold limit, repaired as
        scene_planner.repair_long_holds does: a cut moved across whole words to the still beside it, else the still
        cut in two with an unused photo on the second part (those fetched for that beat first, `line_beat`; none
        whose credit the caption has no room for, `credited(shown)` as _credit_caption returns it). Every changed
        line needs the light model's True verdict (_line_check): with the looks spent, the model down or the check
        off nothing changes. Returns (beats, scenes, durations, fit_report, origin, repairs, credit, unrepaired):
        the fit report with the new lines and numbering, its findings filed again under it; credit is `credited`
        of the new plan when a photo taken brought a credit, else None; unrepaired says, per hold left, why (logged
        too). Never raises, except a cancel: the plan stays as it was (and the gate refuses it) on a failure."""
        from src import improve
        from src.scene_planner import repair_long_holds, repaired_fit_report
        same = (beats, scenes, durations, fit_report, list(range(len(scenes))), [], None)
        try:
            check, keep_looks = self._line_check(run_id, topic, fit_report)
            credits = len(credited(scenes)[0])

            def right(picture, line):
                on, text = credited([*same[1], picture])
                return (len(on) == credits or len(text) <= 2200) and check(picture, line)   # Instagram's limit

            try:
                from src.operator_photos import indices
                beats, scenes, durations, origin, repairs, unrepaired = repair_long_holds(
                    beats, scenes, durations, words, pool, right, line_beat=line_beat, locked=indices(fit_report))
            finally:
                keep_looks()
            for row in unrepaired:
                if row.pop("unjudged", 0) and check.why:   # why a look gave no verdict
                    row["reason"] += f" ({check.why})"
                log.info("Beat %d: a still %.2f s on screen was not repaired: %s.", row["beat"], row["seconds"],
                         row["reason"])
            if not repairs:
                return (*same, unrepaired)
            credit = credited(scenes)
            had_findings = bool(fit_report.get("unshown"))
            fit_report = repaired_fit_report(fit_report, origin, repairs)
            if had_findings:   # the ledger's picture findings name the beats and the lines the video now has
                improve.supersede("picture_fit", "a still over the hold limit was repaired (a cut moved or added)")
                for text in fit_findings(fit_report):
                    improve.note("video.picture_relevance", text, source="picture_fit")
            return (beats, scenes, durations, fit_report, origin, repairs,
                    credit if len(credit[0]) != credits else None, [])
        except JobCancelled:
            raise
        except Exception as e:  # a repair, never a new way for a run to fail
            log.warning("A still over the hold limit could not be repaired (%s); the plan is kept.", e)
            return (*same, [{"beat": None, "seconds": None, "reason": f"the repair itself failed ({e})"}])

    COMMONS_REST_MOST = 12 * 60     # s a run waits for Commons' search before it is refused for pictures
    ROOM_TO_RENDER = 45 * 60        # s before its deadline a run must have left after that wait

    def _wait_out_commons(self, run_id: str, title: str) -> bool:
        """Waits until Commons' search may be asked again (rc98: a run with its voice was refused for a picture 28 s
        before the rest ended). Only for the short rest of a search that was too busy (commons.search_rest_seconds):
        never while a host that answered 429 is held, nor where the rest or the run's deadline leaves no room. A
        cancel and the deadline are met within seconds. Returns whether it waited."""
        from src import commons
        rest = commons.search_rest_seconds()
        left = config.RUN_DEADLINE_MINUTES * 60 - (worker_deadline.production_seconds(run_id) or 0)
        if not 0 < rest <= self.COMMONS_REST_MOST or commons.wikimedia_held() or left < rest + self.ROOM_TO_RENDER:
            return False
        log.info("Commons' search rests for another %d s; waiting before this run is refused for a picture.", rest)
        self._progress_note(run_id, title, 3, f"Waiting {rest // 60 + 1} min for the picture search")
        ends = time.monotonic() + rest
        while (more := ends - time.monotonic()) > 0:
            self._check_cancel(run_id)
            time.sleep(min(5.0, more))
        self._check_cancel(run_id)
        return True

    def _gap_pictures(self, beats, gaps, topic, run_dir, beat_credits, where, origin, notes, once=False):
        """(credits, the re-plan's feedback) of the photos a search finds for the beats `gaps` (the video's numbers):
        prepared stills, each filed under the first of the narration's beats its own carried. ([], "") when none.
        `once`: each line is searched at most once a day (beat_images.source_gaps_once)."""
        from src.scene_planner import original_beats
        search = beat_images.source_gaps_once if once else beat_images.source_gaps
        paths, found = search(beats, gaps, topic, run_dir / "beat_images",
                                               seen={c.get("title") for c in beat_credits}, notes=notes)
        lines_of = original_beats([c["beat"] for c in found], where, origin)
        for cred, path in zip(found, paths, strict=False):
            cred["upscaled"] = str(prepared_still(path))
            cred["beat"] = (lines_of.get(cred["beat"]) or [cred["beat"]])[0]
        if not found:
            return [], ""
        return found, ("New pictures were found for beat(s) " + ", ".join(map(str, sorted({c["beat"] for c in found})))
                       + ": use them where they show what is said.")

    WEAK_GIVEN_UP = 2   # details of one video, at most, that give their time to the photos beside them

    def _without_weak(self, run_id, topic, beats, scenes, durations, fit_report, held, where, words):
        """A detail that is only not against its line (picture_coverage.ALLOWED), or that nobody could look at, gives
        its words to the photos beside it where they have the time (rc98); else it stays."""
        plan = (beats, scenes, durations, fit_report, held, where)
        weak = [scenes[r["beat"] - 1] for r in fit_report.get("tiers") or [] if r.get("grade")
                and 0 < r["beat"] <= len(scenes) and Path(scenes[r["beat"] - 1]).name == r.get("to")]
        for detail in weak[:self.WEAK_GIVEN_UP]:
            plan = self._fewer_shots(run_id, topic, *plan, words, weak=detail)
        return plan

    def _fewer_shots(self, run_id, topic, beats, scenes, durations, fit_report, held, where, words, weak=None):
        """The plan after fewer_shots.recut (rc98): a Reel line whose photo is still shown twice, or held past the
        limit, when every fallback is spent gives its words to the photos beside it, so the plan gate does not end a
        run whose script and voice are paid for. Unchanged where that is not possible. Never raises, except a cancel.
        `weak`: a detail to do without, though the gate would pass it."""
        same = (beats, scenes, durations, fit_report, held, where)
        try:
            from src import fewer_shots, operator_photos
            from src.config import OUTPUT_DIR
            from src.scene_planner import crop_repeats, reel_photo_coverage
            title, folder = topic.get("title", run_id), OUTPUT_DIR / run_id
            check, keep_looks = self._line_check(run_id, topic, fit_report)
            try:
                made = fewer_shots.recut(
                    beats, scenes, durations, words, {b - 1 for b in fit_report.get("fits") or []},
                    lambda b, s, d: {**reel_photo_coverage(s, d, crop_repeats(b, s, title, folder)),
                                     "weak": [i + 1 for i, p in enumerate(s) if p == weak]}, check,
                    strict=weak is not None, locked=operator_photos.indices(fit_report))
            finally:
                keep_looks()
            if made is None:
                return same
            beats, scenes, durations, went, rows = made
            fit_report = fewer_shots.shared_report(fit_report, went, beats, scenes, rows)
            rows = [*({**r, "over": sorted({went[b - 1] + 1 for b in r["over"]})} for r in held.get("shared") or []),
                    *({**r, "beat": where.index(r["beat"] - 1) + 1} for r in rows)]   # numbered as the plan was
            fit_report["shared"] = rows
            held = {**held, "merged": sorted({went[b - 1] + 1 for b in held.get("merged") or [] if 0 < b <= len(went)}),
                    "repeats": [], "shared": rows}
            self.db.set_setting(recovery.SHORT_FOR_A_LINE + topic["id"], str(rows[0]["line"])[:200])
            return beats, scenes, durations, fit_report, held, [went[w] for w in where]
        except JobCancelled:
            raise
        except Exception as e:  # a repair, never a new way for a run to fail
            log.warning("A line could not be given to the shots beside it (%s); the plan is kept.", e)
            return same

    def _settle_repeats(self, run_id, topic, beats, scenes, durations, fit_report, held, where, pool, judged=None,
                        line_beat=None, words=None):
        """_hold_short_pool's result after scene_planner.settle_repeats: a Reel photo still shown twice, which the plan
        gate would end the run on, gets its last fallbacks (rc93). Never raises, except a cancel: the plan stays as it
        was on a failure."""
        same = (beats, scenes, durations, fit_report, held, where)
        try:
            from src.config import OUTPUT_DIR
            from src.scene_planner import picture_id, reel_photo_coverage, settle_repeats
            from src.typography import is_video
            found = {p: where[b - 1] + 1 for p, b in (line_beat or {}).items()
                     if isinstance(b, int) and 0 < b <= len(where)}
            reserve = [Path(p) for p in getattr(self, "_fit_reserve", None) or []]
            known = {"topic": topic, "work_dir": OUTPUT_DIR / run_id, "judged": judged,
                     "cancel": lambda: self._check_cancel(run_id)}
            title, least = topic.get("title", run_id), len(beats)
            if words:   # rc98: before a detail nobody chose for the line, the photos beside it may have the time
                shown, fit = settle_repeats(beats, scenes, durations, fit_report, pool, reserve, title,
                                            line_beat=found, crops=False, **known)
                made = self._fewer_shots(run_id, topic, beats, shown, durations, fit, held, where, words)
                if len(made[0]) < least:
                    beats, scenes, durations, fit_report, held, where = same = made
            if len(beats) == least:
                shown, fit = settle_repeats(beats, scenes, durations, fit_report, pool, reserve, title,
                                            line_beat=found, **known)
                if fit is fit_report:
                    return same
                scenes, fit_report = shown, fit
            again = reel_photo_coverage(scenes, durations)["repeats"]   # as the gate counts: a crop repeats nothing
            held = {**held, "distinct": len({picture_id(p) for p in scenes if not is_video(Path(p))}),
                    "repeats": [{**r, "picture": Path(scenes[r["beat"] - 1]).name} for r in again]}
            settled = (beats, scenes, durations, fit_report, held, where)
            # a detail may have settled one of two beats: the other may now go to the photos beside it
            return self._fewer_shots(run_id, topic, *settled, words) if words and len(beats) == least else settled
        except JobCancelled:
            raise
        except Exception as e:  # a repair, never a new way for a run to fail
            log.warning("A photo shown twice could not be settled (%s); the plan is kept.", e)
            return same

    def _hold_short_pool(self, run_id, topic, beats, scenes, durations, fit_report, available, storyboard=False,
                         settle=None):
        """A picture held over two lines instead of cut back in later (scene_planner.hold_for_short_pool): a line
        takes a neighbour's different picture only when the light model judges that picture right for it (the fit
        check's cached verdicts first; at most HELD_CHECK_CALLS new looks a run, none once a look fails or the fit
        check found the model down). An approved storyboard is not changed (its repeats are said). The fit check's
        findings are filed here, for the lines still unshown after the hold. `settle` (pool, judged, line_beat:
        _settle_repeats' own): a photo the plan would still show twice gets its last fallbacks.
        Returns (beats, scenes, durations, fit_report, hold_report, where) for the video from here on, the fit report in
        its numbering. Never raises, except a cancel: the plan stays as it was on a failure."""
        from src import improve
        from src.scene_planner import hold_for_short_pool, remap_beats
        same = (list(beats), list(scenes), list(durations), fit_report,
                {"merged": [], "shown": [], "repeats": [], "distinct": 0, "still_beats": 0, "short": False},
                list(range(len(beats))))
        try:
            fits = {b - 1: True for b in fit_report.get("fits") or []}
            fits.update({u["beat"] - 1: False for u in fit_report.get("unshown") or [] if isinstance(u.get("beat"), int)})
            check, keep_looks = self._line_check(run_id, topic, fit_report)
            try:
                from src.operator_photos import indices
                beats, scenes, durations, where, held = hold_for_short_pool(beats, scenes, durations, fits=fits,
                                                                             check=check, available=available,
                                                                             merge=not storyboard,
                                                                             locked=indices(fit_report))
            finally:
                keep_looks()
            if held["merged"]:
                fit_report = remap_beats(fit_report, where, scenes, held["shown"])
            result = (beats, scenes, durations, fit_report, held, where)
        except JobCancelled:
            raise
        except Exception as e:  # the hold is a saving, never a new way for a run to fail
            log.warning("Held shots could not be planned (%s); the plan is kept.", e)
            result = same
        if settle is not None and not storyboard:
            result = self._settle_repeats(run_id, topic, *result, **settle)
            if settle.get("words"):
                result = self._without_weak(run_id, topic, *result, settle["words"])
        # freeze c6 opfb (F6a): an earlier plan's picture findings are closed (the ledger describes the shipped
        # attempt's pictures); this plan files its own, a defect it still has included
        improve.supersede("picture_fit", "the pictures were planned again (a later attempt or re-plan replaced them)")
        for text in fit_findings(result[3]):
            improve.note("video.picture_relevance", text, source="picture_fit")
        return result

    @staticmethod
    def _scene_sources(pool, beats, topic, run_dir, query_plan):
        """Only the online search needs a query plan. Approved film already lives in the topic folder."""
        photos = (submit_with_context(pool, beat_images.source, beats, topic, run_dir / "beat_images",
                                      plan=query_plan) if query_plan else None)
        film = (submit_with_context(pool, footage.source, beats, topic, run_dir / "footage")
                if config.FOOTAGE_ENABLED else None)
        return photos, film

    def _render_approve_publish(self, topic, run_id, run_dir, payload, scene_media, hero_img,
                                vo_path, bed_path, words, vo_dur, auto_approve, dry_run, previous_status,
                                prepared=None, bed_for_cuts=None):
        tid = topic["id"]
        from src import best_pass, improve
        # 6. Source quality: upscale stills too small for a sharp 1080x1920 crop (local Real-ESRGAN)
        # and balance their colour. Usually already done in the background while the music bed was made (`prepared`).
        timer, t0 = StageTimer(run_dir), time.perf_counter()
        if prepared is not None:
            scene_media, hero_img, low_res = prepared.result()
            timer.record("image_prep_wait", time.perf_counter() - t0)  # what was left after the bed
        else:
            scene_media, hero_img, low_res = self._prepare_images(scene_media, hero_img, run_dir)
        from src import card_composition
        design_candidates = card_composition.make_all(
            payload, run_dir / "graphics" / "design_cards", photo=hero_img,
            width=config.VIDEO_WIDTH, height=config.VIDEO_HEIGHT, words=words)
        beats = card_composition.card_cuts(_reel_beats(payload, words, vo_dur, scene_media), design_candidates,
                                           words)
        if config.VIDEO_HEIGHT > config.VIDEO_WIDTH:
            from src.image_review import required_photos
            from src.scene_planner import script_asks_for_graphics
            had = len(_distinct_photos(scene_media))
            # Photo beats: the narration's beats less the one a graphic takes when the script asks for one.
            photo_beats = [{}] * max(0, len(beats) - (1 if script_asks_for_graphics(payload) else 0))
            if had < required_photos(photo_beats) and host_state.exists(ASSETS_DIR / tid / "credits.json"):
                # Fewer distinct photos than photo beats: one bounded refill (asset_pipeline.ensure_pool; not
                # repeated within the refresh period, so after the refill before the voice it only re-reads the
                # pool), and the pool's sequence again when it gained photos, with
                # the same selection as at run start (turned and text-bearing photos out, strong photos for the
                # carousel, the cover's photograph by hero_photo).
                from src.asset_pipeline import ensure_pool
                from src.image_review import strong_stems
                from src.visual_engine import MissingAssetsError, VisualEngine
                self._check_cancel(run_id)
                ensure_pool(topic, ASSETS_DIR, beats=photo_beats)
                engine = VisualEngine(ASSETS_DIR)
                try:
                    refreshed = [m for m in engine.get_scene_sequence(topic)
                                 if Path(str(m)).name not in getattr(self, "_still_turned", set())]
                except MissingAssetsError:
                    refreshed = []
                found = len(_distinct_photos(refreshed))
                if found > had:
                    refreshed = beat_images.without_burned_in_text(refreshed, topic.get("title", ""),
                                                                   config.MIN_SCENE_IMAGES,
                                                                   about=own_lettering.about(topic))
                    log.info("Photo pool refilled for %d beats: %d distinct photos, was %d.", len(beats),
                             found, had)
                    self._strong_stems = strong_stems(ASSETS_DIR / tid)
                    hero = engine.hero_image(refreshed, avoid=self._photo_in_use(run_id))
                    scene_media, hero_img, low_res = self._prepare_images(refreshed, hero, run_dir)
        if low_res:
            payload["source_note"] = (f"🖼 {low_res} of {len(scene_media)} source images were below video resolution "
                                      "and were AI-upscaled; sharper originals would look better.")
            log.info(payload["source_note"])

        # Stills setup
        # The cover style: fixed while cover selection is frozen (src/cover_selector.py, QF-82; a bandit on Reel
        # metrics from 2026-11-01, a per-run rotation before). The renderer fits it to the copy and the hero.
        from src import cover_selector
        style, _style_why = cover_selector.for_run(self.db, run_id, payload, hero=hero_img)

        # 7. Master render
        self._check_cancel(run_id)
        # Match pictures to narration beats; cuts land on the beat boundaries.
        # Kept with the run: the audience's retention curve is read beat by beat later (audience.beat_drops).
        payload["beat_times"] = [{"start": round(float(b["start"]), 2), "text": str(b.get("text") or "")} for b in beats]
        # Extra candidates searched for the concrete subject of individual beats (openly licensed).
        query_plan = None
        if llm_available():
            try:
                query_plan = beat_images.plan_queries(beats, topic)
            except Exception as e:
                log.warning("Beat query planning failed (%s). No online picture search this run.", e)

        from src.checkpoints import Checkpoints, cached_artifacts, file_inputs
        from src.image_presentation import policy_inputs
        from src.typography import FALLBACK_FILES, FONT_FILES, FONTS_DIR
        packaging_inputs = {"presentation": policy_inputs([hero_img, *scene_media]),
                            "photos": file_inputs([hero_img, *scene_media]), "style": style,
                            "strong": sorted(getattr(self, "_strong_stems", None) or []),  # which may face out
                            "picks": file_inputs([Path("src/image_review.py")]),
                            "copy": {key: payload.get(key) for key in ("title", "thumbnail", "carousel_slides", "poll", "share_line")},
                            "rules": file_inputs([Path("src/visual_engine.py"), Path("src/multi_format.py"),
                                                  Path("src/typography.py"), Path("src/config.py"), Path("src/safe_zones.py"),
                                                  Path("src/script_engine.py"), Path("src/still_layout.py"),
                                                  Path("src/sentence_ends.py"), Path("src/line_policy.py"),
                                                  Path("src/cover_design.py"), Path("src/photo_fitness.py")]),
                            "fonts": file_inputs([FONTS_DIR / name for name in (*FONT_FILES.values(),
                                                                                *FALLBACK_FILES.values())])}
        if getattr(self, "progress_msg_id", None):
            try:
                self.telegram_bot.update_progress_card(self.progress_msg_id, 3, 5, topic["title"], run_id, "Synthesizing graphics, stills & motion")
            except Exception:
                pass

        # Concurrently generate thumbnails (the carousel is drawn only when it takes a carousel slot: carousel_lazy,
        # QF-81) and source media candidates (beat images, footage, channel graphics, callouts, then/now)
        # Carousel slides use the topic's own photos only, never a context shot (2026-10-25).
        from src.image_review import only_strong
        strong_media = only_strong(scene_media, getattr(self, "_strong_stems", None))
        # QF-65c: the AI-made stills only_strong left out go with them to the carousel plan, which
        # never draws one but counts and name them when they are all there is (the hold's reason, said once each)
        from src.ai_label import is_ai_picture
        from src.typography import is_video as _is_video
        ai_left_out = [p for p in scene_media if not _is_video(Path(p)) and is_ai_picture(p)]
        t0 = time.perf_counter()
        payload.pop("layout_holds", None)   # QF-23: this render's holds only (a resumed run's old payload had some)
        payload.pop("figure_hedges", None)  # lane B c3c: likewise, the figures drawn with their hedge
        payload.pop("photo_holds", None)    # QF-65c: likewise
        from src.photo_fitness import loads_cleared
        # perf2 F5: the pictures the covers' loads kept (PHOTO_LOAD_MEMO_MB; off unless set) are
        # dropped when these renders end, so the rest of the run never holds them
        with loads_cleared(), concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool, stage_context("media"):
            # each glyph event names what it was drawn on (QF-94)
            from src.font_engine import on_surface
            from src import art_direction, carousel_lazy
            from src.multi_format import write_companion

            fut_thumb = submit_with_context(
                pool, cached_artifacts, run_dir, "thumbnails", packaging_inputs,
                lambda: on_surface("cover", self.visual_engine.generate_thumbnails, hero_img, payload,
                                   run_dir, style=style),
            )
            write_companion(run_dir, payload)   # the captions and metadata of each platform, kept with the run
            # QF-126c: the shortest address of each photo's page, recorded now for the credits of a carousel made of
            # these photos: its caption is written at its slot, where nothing is looked up
            fut_pages = submit_with_context(pool, note_photo_pages, run_dir, [*strong_media, hero_img])
            art = art_direction.record(run_dir, hero_img)  # the topic's accent and grade bias, recorded in palette.json
            payload["art_direction"] = art
            fut_graphics = submit_with_context(
                pool, graphics.make_all, payload, topic, run_dir / "graphics",
                photo=hero_img, palette=art, words=words,
            )
            # The carousel is not drawn here: only the episode that takes a carousel slot draws it, then (QF-81:
            # seven a week were drawn for three slots). The run records the photos it will be drawn from.
            carousel_plan = carousel_lazy.plan(run_dir, strong_media + ai_left_out, payload)
            # QF-65c: a carousel whose plan left out AI pictures and cannot make a deck without them is known to be
            # held now: the review card says so (✋ Held, its "Also posted" list) and Approve books it held, not at
            # its slot 48 h later
            carousel_problem = carousel_lazy.no_real_photo(run_dir) if carousel_plan else None
            if carousel_problem:
                payload.setdefault("photo_holds", []).append({"deck": "carousel", "error": carousel_problem,
                                                              "moved": []})

            fut_beats, fut_footage = self._scene_sources(pool, beats, topic, run_dir, query_plan)
            fut_callouts = submit_with_context(
                pool, on_surface, "photo callouts",
                callouts.make, payload, topic, scene_media, run_dir / "graphics", words=words,
                auto_approve=auto_approve,
            )
            fut_then_now = submit_with_context(
                pool, on_surface, "graphic then/now", then_now.make, topic, run_dir / "graphics",
                grade_bias=float(art.get("grade_bias") or 0.0),  # the master's bias (QF-86)
            )

            thumb_916, thumb_1x1 = fut_thumb.result()
            fut_pages.result()
            carousel_slides: list[Path] = []   # drawn at its slot (carousel_lazy.render)

            beat_paths, beat_credits = fut_beats.result() if fut_beats else ([], [])
            footage_clips, footage_credits = fut_footage.result() if fut_footage else ([], [])
            own_graphics = fut_graphics.result()
            labelled = fut_callouts.result()
            then_clip, then_credits = fut_then_now.result()
        self._early_scale_check(payload, topic, run_dir, hero_img, art, words)
        timer.record("stills_graphics_sourcing", time.perf_counter() - t0)

        for cred, path in zip(beat_credits, beat_paths):
            cred["upscaled"] = str(prepared_still(path))
        # The channel's own animated graphics (map, timeline, scale) as further candidates.
        own_graphics += [g for g in (labelled, then_clip) if g]
        # D-16b: a graphic this run withdrew stays out of a resume's plans (the run folder's record)
        from src import graphic_repair
        own_graphics = graphic_repair.without_withdrawn(run_dir, own_graphics)
        # The photos the check before the voice found for a line (the picture side): offered like the others, and
        # each checked against its line again before the render (_fit_pictures).
        side_stills, side_credits = self._picture_side_media(topic, run_dir, beats, beat_credits)
        beat_credits += side_credits
        candidates = (scene_media + [Path(c["upscaled"]) for c in beat_credits] + own_graphics + footage_clips
                      + side_stills)
        # Fewer distinct pictures than photo beats (Nazca, 2026-10-28): the pool's further context shots, held in
        # reserve against a repeat; what is still short is held over two lines (_hold_short_pool) or said.
        reserve = self._reserve_stills(topic, beats, candidates)
        reserve_arg = {"reserve": reserve} if reserve else {}
        # rc100: a Reel's opening fills the 9:16 frame with its subject large (src/opening_shot.py)
        reel_title = {"title": str(topic.get("title") or "")} if _takes(plan_scenes, "title") else {}
        self._fit_reserve = reserve   # the fit check prefers one over holding a shot across two lines
        master_mp4 = run_dir / f"{tid}_master.mp4"
        caption_base, feedback, qa = payload["caption"], "", None
        fb = self._feedback()
        from src import operator_photos, photo_directions
        ordered = operator_photos.requests(tid, payload.get("narration_script", ""), fb)
        choices = operator_photos.prepare(ordered, scene_media)
        pins = operator_photos.locked(operator_photos.place(choices, run_dir, beats))
        fit_pins = {"pinned": pins} if pins else {}
        if fb.get("reason") == "pictures":
            if not fb.get("first_topic"):
                feedback = "The human reviewer sent the previous version back for its pictures."
            if fb.get("text") and _takes(plan_scenes, "operator_note"):
                reel_title["operator_note"] = photo_directions.without_orders(fb["text"])
        motion_memo: Dict[str, Any] = {}
        # The narration's own beats: every plan starts from them; a hold (_hold_short_pool) joins some for the video
        # it makes, and the video check numbers the beats that video has (`where` maps one to the other).
        from src.typography import is_video
        plan_beats, where = beats, list(range(len(beats)))
        short_noted, self._held_looks = False, None   # the held shots' look budget is the run's
        planned: List[Path] = []   # the plan the repair pass judges
        durations: List[float] = []
        pinned_beats: Dict[int, Path] = {}
        gate_searched = False   # the one search for new photos before the plan gate refuses a run (rc93)
        # rc92: each rendered round's beats (picture, tier, flagged), so the next keeps a lower-tier picture the check
        # passed and leaves a rung a line failed on twice (picture_coverage.repair_round)
        repair_rounds: list[list[dict[str, Any]]] = []
        from src import picture_coverage
        # D-16: the spans the last video check flagged (a repair that cannot change any flagged span stops before
        # rendering it again, and the review shows the best render)
        repair_spans: list[Any] = []
        # rc97: the best pass goes on, whole (src/best_pass.py); a pass that is no better and was flagged only where
        # the pass before it was ends the repairs: they do not mend it
        flagged_before: set[int] = set()
        keeper = best_pass.Keeper(run_dir, master_mp4.stem)
        render_schedule: dict[str, Any] = {}
        render_beats: list[dict[str, Any]] = []
        hook = None

        def stand_on_best(why: str, tried: int) -> None:
            nonlocal scenes, planned, qa, render_schedule, render_beats, hook
            made = keeper.restore(payload)
            scenes, planned, qa, hook = made["scenes"], made["planned"], made["qa"], made["hook"]
            render_schedule, render_beats = made["render_schedule"], made["render_beats"]
            improve.stand_on_notes(made["notes"], f"pass {keeper.attempt} goes on instead")
            payload.setdefault("self_healing_actions", []).append(
                {"attempt": tried, "kept_pass": keeper.attempt, "why": why})
            log.info("Pass %d goes on (attempt %d: %s).", keeper.attempt, tried, why)
        self._check_cancel(run_id)
        scenes: list[Path] = []

        def one_pass(attempt: int) -> bool:
            """Plans, renders and looks at the Reel once, and prepares the repair when a picture is wrong. True when
            another pass is to follow."""
            nonlocal beats, scenes, durations, where, planned, candidates, own_graphics, beat_credits, feedback, qa
            nonlocal hook, render_schedule, render_beats, pinned_beats, repair_spans, flagged_before, gate_searched
            nonlocal short_noted
            # D-16b (lander ruling 2026-12-08): an optional graphic never blocks a release on its own. When the next
            # plan leaves a span the video check or the audit found a major fault in exactly as it was, and that span
            # is one of our graphics, the graphic is withdrawn for this run and the beat is planned again with its own
            # picture; that plan is this pass's render (never an extra pass). No real picture there: the plan before
            # it stands, and the stop below when it changes no flagged span (rc89: also beside a finding it answers).
            judged = picture_coverage.judged_pictures(repair_rounds)   # rc93: what the video checks said so far

            def settle(pool, credits, judged=judged):
                return {"pool": pool, "judged": judged, "words": words,
                        "line_beat": {Path(c["upscaled"]): c.get("beat") for c in credits if c.get("upscaled")}}
            withdrawn: list[Any] = []
            pending: list[dict[str, Any]] = []   # its record rows, written once the plan reaches the render
            while True:
                from src.scene_planner import picture_id
                available = len({picture_id(c) for c in candidates + reserve if not is_video(Path(c))})
                beats = plan_beats
                plan_kwargs = {**reserve_arg, **reel_title}
                if attempt >= 2 and pinned_beats and _takes(plan_scenes, "pinned"):
                    plan_kwargs["pinned"] = pinned_beats
                if pins:
                    plan_kwargs["pinned"] = {**plan_kwargs.get("pinned", {}), **pins}
                scenes, durations, plan_notes = plan_scenes(beats, candidates, feedback=feedback, **plan_kwargs)
                from src.scene_planner import STORYBOARD_NOTES, last_footage_trace
                plan_trace = last_footage_trace()
                log.info("Scene plan: %d beats (%s).", len(beats), plan_notes[:120])
                # Each photo against its own line, before motion, parallax and the render (render audit 2026-10-28).
                scenes, fit_report = self._fit_pictures(run_id, topic, beats, scenes, durations, candidates,
                                                        beat_credits, file_findings=False, run_dir=run_dir,
                                                        kept=picture_coverage.kept_fallbacks(repair_rounds),
                                                        demoted=picture_coverage.demotions(repair_rounds),
                                                        judged=judged, last=attempt == 3,
                                                        storyboard=plan_notes == STORYBOARD_NOTES, **fit_pins)
                beats, scenes, durations, fit_report, held, where = self._hold_short_pool(
                    run_id, topic, beats, scenes, durations, fit_report, available,
                    storyboard=plan_notes == STORYBOARD_NOTES, settle=settle(candidates, beat_credits))
                same = graphic_repair.unchanged(repair_spans, scenes, durations) if repair_spans else []
                if withdrawn or not same:
                    break
                withdrawn = graphic_repair.withdrawable(same, candidates)
                if not withdrawn:
                    break
                kept = (candidates, own_graphics, feedback, available, beats, scenes, durations, plan_notes, plan_trace,
                        fit_report, held, where, same)
                candidates = graphic_repair.without(candidates, withdrawn)
                own_graphics = graphic_repair.without(own_graphics, withdrawn)
                feedback = "\n".join(f for f in (feedback, graphic_repair.replan_note(withdrawn)) if f)
                log.info("Withdrawing %s before attempt %d's render.",
                         ", ".join(fl.source.name for fl in withdrawn), attempt)
            gate = (graphic_repair.passes_gate(beats, scenes, durations, words, topic.get("title", run_id), run_dir,
                                               fit_report.get("macro_drifts") or ())
                    if withdrawn and graphic_repair.replaced(withdrawn, scenes, durations) else None)
            if withdrawn and not (gate or {}).get("ok"):
                # no real picture took the span, or the plan without it fails the Reel's photo coverage gate (it
                # would fail the run, not leave it for review): nothing is withdrawn, and the plan with it stands
                log.info("Not withdrawing: %s.",
                         "; ".join((gate or {}).get("problems") or ["no real picture took its span"]))
                (candidates, own_graphics, feedback, available, beats, scenes, durations, plan_notes, plan_trace,
                 fit_report, held, where, same) = kept
            elif withdrawn:
                pending = graphic_repair.withdrawal_rows(withdrawn, scenes, durations, attempt)
            if repair_spans and len(same) == len(repair_spans):
                # D-16 (Nazca, 2026-12-07: three passes, ~40 min, re-rendered the same map): never a pass on an
                # identical span. The review shows the best render, the card says what the repair could not change
                own = keeper.stands
                stand_on_best("the plan left every flagged span as it was", attempt)
                if own:   # said only of the pass that goes on
                    self._repair_stopped(payload, attempt, same)
                return False
            planned = list(scenes)
            used = beat_images.used_credits(scenes, beat_credits)
            used_footage = [c for c in footage_credits if Path(c["file"]) in scenes]
            # Then-and-now photos are Commons images too: credited with the others when that graphic is used.
            _, caption = self._credit_caption(tid, caption_base, beat_credits, then_clip, then_credits, used_footage,
                                              scenes, cover=hero_img)
            if len(caption) > 2200:  # can't credit them within Instagram's limit, so don't use them
                log.warning("Image/footage credits would overflow the caption; using the topic's images and our graphics only.")
                candidates, used, used_footage = scene_media + own_graphics, [], []
                beats = plan_beats    # a fresh plan: from the narration's own beats again
                available = len({picture_id(c) for c in candidates + reserve if not is_video(Path(c))})
                scenes, durations, plan_notes = plan_scenes(beats, candidates, feedback=feedback, **reserve_arg,
                                                            **reel_title, **fit_pins)
                from src.scene_planner import last_footage_trace
                plan_trace = last_footage_trace()
                scenes, fit_report = self._fit_pictures(run_id, topic, beats, scenes, durations, candidates, [],
                                                        file_findings=False, run_dir=run_dir, judged=judged,
                                                        last=attempt == 3,
                                                        storyboard=plan_notes == STORYBOARD_NOTES, **fit_pins)
                beats, scenes, durations, fit_report, held, where = self._hold_short_pool(
                    run_id, topic, beats, scenes, durations, fit_report, available,
                    storyboard=plan_notes == STORYBOARD_NOTES, settle=settle(candidates, []))
                planned = list(scenes)  # the plan the repair pass judges (the overflow re-plan replaced the first)
                _, caption = self._credit_caption(tid, caption_base, [], then_clip, then_credits, [], scenes,
                                                  cover=hero_img)
            # FX-MOTION F01: a graphic too short to read even with its build played faster gets a later cut
            from src.scene_planner import fit_graphic_beats
            beats, durations, graphic_moves = fit_graphic_beats(beats, scenes, durations, words)
            # every attempt's moves kept (a repair re-plan reuses the moved durations: its own record would be empty)
            payload["graphic_beats"] = [*(r for r in payload.get("graphic_beats") or [] if r.get("attempt") != attempt),
                                        *({**m, "attempt": attempt} for m in graphic_moves)]
            origin = list(range(len(scenes)))   # each beat of the video -> the plan's beat it shows (a split hold: two)
            bound = {}
            holds_repaired: list[dict[str, Any]] = []
            if config.VIDEO_HEIGHT > config.VIDEO_WIDTH:
                from src.scene_planner import fit_holds, reel_photo_coverage, split_numbers

                def judged_plan(beats, scenes, durations, fit_report):
                    # Compare a crop with its photo once the final camera windows are known (check_plan).
                    return reel_photo_coverage(scenes, durations, ())
                from src.visual_engine import MissingAssetsError
                # A still kept past the hold limit only by a pause gets its cut moved into that pause.
                beats, durations, hold_moves = fit_holds(beats, scenes, durations, words)
                coverage_gate = judged_plan(beats, scenes, durations, fit_report)
                holds_unrepaired: list[dict[str, Any]] = []
                if coverage_gate.get("long_holds") and plan_notes == STORYBOARD_NOTES:
                    holds_unrepaired = [{"beat": h["beats"][0], "seconds": h["seconds"],
                                         "reason": "an approved storyboard is not changed"}
                                        for h in coverage_gate["long_holds"]]
                    log.info("Long hold(s) not repaired: an approved storyboard is not changed.")
                elif coverage_gate.get("long_holds"):
                    # One its own words keep there: a cut moves across whole words to the still beside it, else it is
                    # cut in two, where a picture is right for the second part.
                    (beats, scenes, durations, fit_report, origin, holds_repaired, credit,
                     holds_unrepaired) = self._repair_long_holds(
                        run_id, topic, beats, scenes, durations, words, candidates + reserve, fit_report,
                        functools.partial(self._credit_caption, tid, caption_base, beat_credits, then_clip,
                                          then_credits, used_footage, cover=hero_img),
                        # the photos fetched for a line, by the video's beat that says it (tried first)
                        {Path(c["upscaled"]): where[c["beat"] - 1] + 1 for c in beat_credits if c.get("upscaled")
                         and isinstance(c.get("beat"), int) and 0 < c["beat"] <= len(where)})
                    if credit:   # the picture taken brought a credit (never after the overflow re-plan)
                        used, caption = credit
                if holds_repaired and repair_spans:
                    # D-16 again, on the plan the render would show: a flagged added shot is not rendered unchanged
                    same = graphic_repair.unchanged(repair_spans, scenes, durations)
                    if len(same) == len(repair_spans):
                        own = keeper.stands
                        stand_on_best("the plan left every flagged span as it was", attempt)
                        if own:
                            self._repair_stopped(payload, attempt, same)
                        return False
                if holds_repaired:   # every record made before the cut, in the numbering the video now has
                    coverage_gate, planned = judged_plan(beats, scenes, durations, fit_report), list(scenes)
                    held = {**held, "merged": split_numbers(origin, held["merged"]),
                            "repeats": split_numbers(origin, held["repeats"], ("beat", "first"))}
                    hold_moves = split_numbers(origin, hold_moves)
                    payload["graphic_beats"] = [*(r for r in payload["graphic_beats"] if r.get("attempt") != attempt),
                                                *split_numbers(origin, [r for r in payload["graphic_beats"]
                                                                        if r.get("attempt") == attempt])]
                from src.scene_planner import place_clips_again
                scenes, clips_out = place_clips_again(beats, scenes, durations, scene_media, plan_trace)
                if clips_out:   # rc92: judged on the beats as they now are; the pictures and credits are the new ones
                    used_footage = [c for c in used_footage if Path(c["file"]) in scenes]
                    used, caption = self._credit_caption(tid, caption_base, beat_credits, then_clip, then_credits,
                                                         used_footage, scenes, cover=hero_img)
                    coverage_gate, planned = judged_plan(beats, scenes, durations, fit_report), list(scenes)
                from src import picture_checks
                if choices:
                    confirmed = operator_photos.requests(tid, payload["narration_script"], self._feedback())
                    if operator_photos.prepare(confirmed, scene_media) != choices:
                        raise MissingAssetsError(photo_directions.STALE)
                    bound = operator_photos.certify(choices, run_dir, beats, scenes, fit_report)
                coverage_gate = picture_checks.check_plan(
                    run_dir, beats, scenes, fit_report, topic.get("title", ""), coverage_gate,
                    lambda: self._check_cancel(run_id))
                payload["photo_coverage_gate"] = {**coverage_gate, "cuts_moved": hold_moves,
                                                  "holds_repaired": holds_repaired,
                                                  "holds_unrepaired": holds_unrepaired}
                refused_beats = sorted({r["beat"] for shown_twice in ("repeats", "crop_repeats")
                                        for r in coverage_gate.get(shown_twice) or []}
                                       | {u["beat"] for u in fit_report.get("unshown") or [] if u.get("hold_refused")}
                                       | {u["beat"] for u in coverage_gate.get("picture_lines") or []
                                          if u.get("match") in ("against", "neutral", "obstructed")})
                missing_check = any(u.get("match") == picture_coverage.UNJUDGED
                                    for u in coverage_gate.get("picture_lines") or [])
                if (not coverage_gate["ok"] and refused_beats and attempt < 3 and not pending and not gate_searched
                        and not missing_check and not coverage_gate.get("missing_plan")
                        and plan_notes != STORYBOARD_NOTES):
                    # rc93: the search the video check would have sent these lines to, once a run and once a day per
                    # line (a resume or a Re-render gets its finds again), before the plan is refused: what it finds
                    # goes into the next pass's plan. This pass renders nothing, so no render is added; nothing found:
                    # refused as before.
                    gate_searched = True
                    named = topic.get("title", run_id)
                    # no wait where a finished video of an earlier pass goes on instead, or nothing would be asked
                    waited = keeper.saved or not beat_images.gate_search_due(
                        beats, refused_beats, run_dir / "beat_images") or self._wait_out_commons(run_id, named)
                    while True:
                        gap_credits, said = self._gap_pictures(
                            beats, refused_beats, topic, run_dir, beat_credits, where, origin,
                            "\n".join(f"Beat {b}: no picture shows its line." for b in refused_beats),
                            once=True)
                        # Commons may turn out too busy only now: waited for once in all, then the run is refused
                        if gap_credits or waited or not (waited := self._wait_out_commons(run_id, named)):
                            break
                    if gap_credits:
                        beat_credits += gap_credits
                        candidates += [Path(c["upscaled"]) for c in gap_credits]
                        feedback = "\n".join(f for f in (feedback, said) if f)
                        payload["graphic_beats"] = [r for r in payload["graphic_beats"] if r.get("attempt") != attempt]
                        payload.setdefault("self_healing_actions", []).append(
                            {"attempt": attempt, "not_rendered": coverage_gate["problems"],
                             "new_pictures": [c.get("title") for c in gap_credits]})
                        log.info("The plan would be refused (%s); planning again with %d new picture(s), nothing "
                                 "rendered.", "; ".join(coverage_gate["problems"]), len(gap_credits))
                        return True
                if not coverage_gate["ok"]:
                    # what the looks said of the details: a refused plan writes no picture_fit
                    payload["refused_crop_check"] = fit_report.get("crop_check") or []
                    self.db.update_run(run_id, "producing", script_payload=payload)
                    from src.scene_planner import coverage_refusal
                    refused = MissingAssetsError(coverage_refusal(coverage_gate, fit_report, held,
                                                                  storyboard=plan_notes == STORYBOARD_NOTES))
                    if plan_notes != STORYBOARD_NOTES:
                        from src.line_rewording import asked_line
                        refused.line = asked_line(coverage_gate, beats, scenes, scene_media)
                    raise refused
            if holds_repaired:   # beside the other repairs (no card section lists them)
                payload.setdefault("self_healing_actions", []).append({"attempt": attempt,
                                                                       "holds_repaired": holds_repaired})
            if pending:   # D-16b (review R2): recorded only once the plan passed the caption re-plan and the gate
                graphic_repair.write_withdrawals(run_dir, pending)
                payload.setdefault("self_healing_actions", []).append({"attempt": attempt,
                                                                       "withdrawn_graphics": pending})
            payload["caption"] = caption
            # rc85: a cut after the first word of the line it opens keeps the shot before under that line's words and
            # caption (production Borobudur: a map 0.8 s into the next line). None is made; any left is recorded.
            from src.scene_planner import late_cuts
            payload["late_cuts"] = late_cuts(beats, durations, words, tolerance=0.5 / config.VIDEO_FPS)
            if payload["late_cuts"]:
                log.warning("Cut(s) after their line's first word: %s", payload["late_cuts"])
            from src.scene_planner import hold_note, map_note, storyboard_opening_note
            reserve_used = sorted({Path(r).name for r in reserve if picture_id(r) in {picture_id(s) for s in scenes}})
            payload["scene_plan_note"] = "\n".join(n for n in (degraded_note(plan_notes), storyboard_opening_note(plan_notes, scenes),
                                                               map_note(beats, scenes, candidates),
                                                               operator_photos.note(fit_report),
                                                               fit_note(fit_report), hold_note(held, reserve_used, fit_report),
                                                               graphic_repair.withdrawal_note(run_dir),
                                                               graphic_repair.exclusion_note(run_dir)) if n)
            payload["picture_hold"] = {**held, "reserve_used": reserve_used}
            if hold_note(held, reserve_used) and not short_noted:  # for the audit ledger, once per run
                short_noted = True
                improve.note("pictures.short_pool", f"{held['distinct']} distinct pictures for {held['still_beats']} photo "
                             f"beats: {len(held['merged'])} held over two or more lines, {len(held['repeats'])} repeated, "
                             f"{len(reserve_used)} reserve context photo(s) used", source="scene_plan")
            payload["picture_fit"] = {k: fit_report.get(k) for k in ("judged", "cached", "swapped", "graphic", "generated", "held",
                                                                      "unshown", "stopped", "stand_in",
                                                                      "crop_summary", "crop_check")}
            # Which cascade tier filled each beat (src/picture_coverage.py), in the run folder for the video check and
            # the operator; a beat a lower tier covered is a warning there, not a blocker (video_qa.coverage_severity).
            coverage = picture_coverage.write(run_dir, beats, scenes, fit_report, subject=topic.get("title", ""))
            on_beats = list(scenes)   # the plan's pictures, before motion and parallax make clips of them
            payload["beat_coverage"] = {"file": picture_coverage.COVERAGE_FILE, "summary": coverage["summary"]}
            if config.VIDEO_HEIGHT > config.VIDEO_WIDTH:
                if picture_coverage.sentence_problems(coverage) or picture_coverage.load(run_dir) != coverage:
                    raise MissingAssetsError("The picture check changed or could not be saved. "
                                             "Check the episode folder before rendering again.")
                payload["beat_coverage"]["picture_sentences"] = picture_checks.proof(coverage)
            used_graphics = [p.stem.replace("graphic_", "") for p in own_graphics if p in scenes]
            payload["graphics_note"] = ("🗺 Original graphics in this video: " + ", ".join(used_graphics)) if used_graphics else ""
            generated_list = fit_report.get("generated", [])
            if generated_list:
                # Every illustrated beat on the review card with its narrated line, the illustration and its
                # reference(s) (reliable depiction, 2026-11-02); the run waits for the operator (never auto-approved).
                from src.image_gen import review_note
                payload["reconstruction_note"] = review_note(generated_list)
                for g in generated_list:
                    improve.note(
                        "visual.archaeological_reconstruction",
                        f"Beat {g['beat']}: synthesized era-matched linework on archival substrate for unphotographed line '{g.get('line', '')[:80]}'",
                        source="generative_gap_filler"
                    )
            payload["footage_credits"] = used_footage
            # follow-up ruling (freeze c6 opfb): each clip says what its own record makes it (footage.footage_kind)
            payload["footage_note"] = (f"🎥 {len(used_footage)} film clip(s): "
                                       + "; ".join(f"{footage.footage_kind(c)}, {c['provider']}: {c['source_url']}"
                                                   for c in used_footage)) if used_footage else ""
            # Freeze c6 opfb (F3): a curated clip offered and not placed says why (this attempt's plan; no model call)
            unused_footage = footage.unused_records(footage_credits, scenes, beats, plan_trace, attempt)
            payload["footage_unused"] = unused_footage
            for rec in unused_footage:
                log.info("Curated footage %s (%s) not used (attempt %d): %s", rec["id"], rec["title"], attempt,
                         rec["reason"])
            if unused_footage:
                payload["footage_note"] = "\n".join(n for n in (payload["footage_note"],
                                                                footage.unused_note(unused_footage)) if n)
            left_out = footage.left_out_note(run_dir / "footage")   # rc92: a clip never loaded says why too
            payload["footage_note"] = "\n".join(n for n in (payload["footage_note"], left_out) if n)
            # A reference image of a named subject shown as its exact photo (src/scene_planner._show_reference) is
            # credited like any beat image (reliable depiction, 2026-11-02).
            on_screen = {str(Path(p)) for p in scenes}
            used = list(used) + [c for c in fit_report.get("reference_credits") or []
                                 if isinstance(c, dict) and str(Path(str(c.get("file") or ""))) in on_screen]
            def note_beat_images(used):   # again once a number card's ground is known (its photo is shown too)
                payload["beat_image_credits"] = used
                # What each one is and which line it is for: the card said only "check they show the right thing",
                # and a Wells Cathedral clock came into an Antikythera video unnoticed (2026-10-25).
                payload["beat_image_note"] = (
                    f"🔍 {len(used)} photo(s) from outside the topic's set, fetched for one line each: "
                    + "; ".join(f"line {c.get('beat', '?')}: {clip_words(str(c.get('looked') or c.get('title', '')).removeprefix('File:'), 110)}"
                                for c in used) if used else "")
                payload["beat_image_lines"] = [f"line {c.get('beat', '?')}: {str(c.get('looked') or c.get('title', '')).removeprefix('File:')}"
                                               for c in used]   # whole, for the card's folded list
                left_out = beat_images.unchecked(run_dir / "beat_images")
                if left_out:  # the gate held: said, so a Re-render can try them once the check runs again
                    payload["beat_image_note"] = ((payload["beat_image_note"] + "\n") if payload["beat_image_note"] else "") + (
                        f"⚠️ {len(left_out)} photo(s) found for single lines were left out: their picture check could not run "
                        "(the lines use the topic's screened photos). Re-render to try them again.")
            note_beat_images(used)
            if config.VIDEO_HEIGHT > config.VIDEO_WIDTH:
                from src import foreground
                try:
                    scenes = foreground.render_frames(run_dir, scenes, coverage)
                except (OSError, ValueError, TypeError, KeyError) as e:
                    raise MissingAssetsError("The checked photo window could not be prepared for this cut.") from e
            # AI motion for the opening photo (only with a media budget; real footage and our graphics come first).
            self._check_cancel(run_id)
            paid_motion = (not dry_run) or self.paid_motion_in_dry_run or config.MOTION_IN_DRY_RUNS
            with stage_context("motion"):
                scenes, motion_used = motion.apply(
                    self.db, scenes, run_dir / "motion", memo=motion_memo, topic=topic,
                    allow_paid=paid_motion,
                    seed_dirs=self._previous_motion_dirs(),  # a regeneration keeps its paid clips
                    durations=durations,
                    **({"keep_still": set(bound)} if bound else {}),
                )
            payload["motion_note"] = (f"🤖 AI motion ({', '.join(motion_used)}) animates {len(motion_used)} real photo(s); "
                                      "the Reel carries the AI label") if motion_used else ""
            from src import hook_learning
            payload["opening"] = {"shot": hook_learning.opening_shot(scenes, run_dir / "motion")}
            if not motion_used and config.MOTION_MAX_CLIPS > 0:  # a paid provider out of credit: said on the card
                try:
                    payload["motion_note"] = motion.fallback_note(motion_used, paid_motion)
                except Exception as e:
                    log.debug("Motion fallback note not made: %s", e)
            self._check_cancel(run_id)
            # Ken Burns clips for the stills (src/parallax.py, rigid pan and zoom); falls back to flat camera moves.
            self._progress_note(run_id, topic.get("title", run_id), 3, "Synthesizing graphics, stills & motion · animating the stills")
            t0 = time.perf_counter()
            # a crop choice's "none" findings describe this attempt's pictures only (like picture_fit's)
            improve.supersede("crop_choice", "the pictures were rendered again (a later attempt replaced them)")
            try:
                scenes = render_parallax(scenes, durations, run_dir / "parallax", TRANS_DUR,
                                         exempt_indices=fit_report.get("macro_drifts", []),
                                         lines=[str(r.get("sentence") or r.get("line") or "")
                                                for r in coverage["beats"]],
                                         title=str(topic.get("title") or "")) or scenes
            except Exception as e:
                log.warning("Parallax rendering failed (%s); using flat camera moves.", e)
            timer.record(f"parallax_attempt{attempt}", time.perf_counter() - t0)
            t0 = time.perf_counter()
            render_checkpoint = Checkpoints(run_dir / "stage_cache" / "render")
            from src.script_engine import end_card_share
            from src.end_card import LOOP_LINE, end_card_note, end_card_record, follow_requested
            # The share line (end_card.LOOP_LINE draws it on the loop bridge; off since 2026-11-03): non-empty, it
            # also tells the composer to end the Reel on the bridge.
            card_share, card_fallback = end_card_share(payload)
            # This 9:16 master's cache keys on the share line only while the bridge draws it (review, 2026-11-03):
            # with LOOP_LINE off a reworded share line changes nothing in the master, only whether a bridge is there.
            # (No 16:9 master ends on a card: compose_video adds the tail to a 9:16 master only.)
            card_key = card_share if LOOP_LINE else bool((card_share or "").strip())
            from src import card_composition
            hook = card_composition.opening_card(run_dir / "graphics" / "design_cards")
            render_schedule = card_composition.opening_schedule(
                hook, words, durations, beats, vo_path, bed_path, vo_dur, run_dir / "stage_cache" / "opening")
            if hook:
                if bed_for_cuts is None:
                    raise ValueError("An opening hook requires the normal scheduled music mixer")
                render_schedule["bed"] = bed_for_cuts(
                    render_schedule["durations"], opening_offset_s=render_schedule["offset"])
            elif bed_for_cuts is not None:
                bed_for_cuts(durations)
            render_words, render_durations = render_schedule["words"], render_schedule["durations"]
            render_beats = render_schedule["beats"]
            payload["opening_card"] = {"file": str(hook) if hook else None,
                                       "start": 0.0, "end": render_schedule["offset"],
                                       "offset_s": render_schedule["offset"], "music_from_existing_mixer": bool(hook)}
            payload["beat_times"] = [{"start": round(float(b["start"]), 2), "text": b["text"]}
                                     for b in render_beats]
            cached_artifacts(run_dir, "caption_exports", {"words": render_words,
                "rules": file_inputs([Path("src/video_composer.py"), Path("src/sentence_ends.py"),
                                      Path("src/line_policy.py")])},
                lambda rendered=render_words: [self.video_composer.export_subtitles_srt(rendered, master_mp4.with_suffix(".srt")),
                                               self.video_composer.export_subtitles_vtt(rendered, master_mp4.with_suffix(".vtt"))])
            # rc92: each graphic is drawn for its beat (its exact length, every figure on its spoken word; cached per
            # beat) and shown in its place; the plan's own records keep its name
            # rc104: a number card stands on the photo of its own sentence that no other beat (nor the opening card,
            # drawn on the hero) shows, else on its plain ground
            credit = functools.partial(self._credit_caption, tid, caption_base, beat_credits, then_clip, then_credits,
                                       used_footage, cover=hero_img)
            render_scenes, payload["graphics_on_beats"] = graphics.draw_for_beats(
                scenes, render_durations, render_schedule["total"], render_words, payload, topic,
                run_dir / "graphics", photo=hero_img, palette=payload.get("art_direction"),
                number_ground=lambda k, said, pool=[*candidates, *reserve], shown=on_beats: self._number_ground(
                    run_dir, said, pool, [*shown[:k], *shown[k + 1:], *([hero_img] if hook else [])], credit))
            operator_photos.check_media(bound, render_scenes)
            if any("ground" in r for r in payload["graphics_on_beats"]):
                # the photo a card stands on is shown: credited like a beat's photo, through the plan's clip, which
                # names it (graphics._stand_on); one it stood on in an earlier pass and left is credited no more
                try:
                    on, payload["caption"] = credit(on_beats)
                    note_beat_images([*used, *(c for c in on if c not in used)])
                except (ValueError, KeyError, OSError) as e:   # a card left half drawn: the ledger names and holds it
                    log.warning("The caption's credits were not written again for the number card (%s).", e)
            render_inputs = {"design_cards": card_composition.cache_inputs([*render_scenes, *([hook] if hook else [])]),
                             "opening_offset_s": render_schedule["offset"],
                             "picture_sentences": payload["beat_coverage"].get("picture_sentences"),
                             "presentation": policy_inputs(render_scenes),
                             "media": file_inputs([*render_scenes, render_schedule["voice"], render_schedule["bed"]]), "words": render_words,
                             "film_clips": footage.render_facts(render_scenes),   # rc92: its record draws its word
                             "durations": render_durations, "emphasis": payload.get("emphasis_words"), "end_card": card_key,
                             "loop_follow_overlay": follow_requested(),   # QF-83 (clean loop 2026-11-28): drawn into the master
                             "grade_bias": (payload.get("art_direction") or {}).get("grade_bias") or 0.0,  # part of the master
                             "rules": file_inputs([Path("src/video_composer.py"), Path("src/end_card.py"), Path("src/config.py"),
                                                   Path("src/encoding.py"), Path("src/encoded_audio.py"), Path("src/delivery_profiles.py"),
                                                   Path("src/still_camera.py"), Path("src/camera_motion.py"),
                                                   Path("src/graphic_timing.py"),
                                                   Path("src/sentence_ends.py"), Path("src/line_policy.py"),
                                                   Path("src/ai_label.py")]),   # rc87: the on-screen AI label's rule
                             "fonts": packaging_inputs["fonts"]}
            self._check_cancel(run_id)
            if not render_checkpoint.reusable("master", render_inputs):
                self._progress_note(run_id, topic.get("title", run_id), 3, "Synthesizing graphics, stills & motion · rendering the master video")
                self.video_composer.compose_video(render_scenes, render_schedule["voice"], render_schedule["bed"],
                                                  render_words, render_schedule["total"], master_mp4, durations=render_durations,
                                                  **({"opening_card": hook, "caption_offset_s": render_schedule["offset"]} if hook else {}),
                                                  emphasis=payload.get("emphasis_words"),
                                                  grade_bias=float((payload.get("art_direction") or {}).get("grade_bias") or 0.0),
                                                  end_card=card_share,
                                                  picture_sentences=render_inputs["picture_sentences"],
                                                  macro_drifts=fit_report.get("macro_drifts", []))
                outputs = [master_mp4, master_mp4.with_name(master_mp4.stem + "_captions.ass"),
                           master_mp4.with_suffix(".composition.json"), master_mp4.with_suffix(".srt"), master_mp4.with_suffix(".vtt")]
                if all(path.is_file() for path in outputs):
                    render_checkpoint.complete("master", render_inputs, outputs)
            timer.record(f"master_render_attempt{attempt}", time.perf_counter() - t0)
            payload["end_card"] = end_card_record(master_mp4, card_fallback)  # audience analysis compares with and without
            if getattr(self, "progress_msg_id", None):
                try:
                    self.telegram_bot.update_progress_card(self.progress_msg_id, 4, 5, topic["title"], run_id, "Video composited, preparing review")
                except Exception:
                    pass

            # The automated look (an LLM call) and the deterministic audit only read the finished
            # master and cover, so the LLM review runs while the audit measures.
            t0 = time.perf_counter()
            qa_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            with stage_context("checks"):
                # a declared stand-in still on its beat is said as one beside its frame (src/scene_planner._stand_in)
                from src.scene_planner import stand_in_beats
                stand_ins = stand_in_beats(fit_report, scenes)
                fut_qa = submit_with_context(qa_pool, review_render, master_mp4, render_beats, thumb_916, run_dir,
                                             scenes, stand_ins, own_lettering.about(topic))
            # Deterministic quality audit (payload key "self_healing" kept for existing runs)
            try:
                timeline_cuts = []
                t_cursor = 0.0
                for c_idx, (asset, drawn, dur) in enumerate(zip(scenes, render_scenes, render_durations)):
                    b_txt = render_beats[c_idx]["text"] if c_idx < len(render_beats) else ""
                    prefix = render_schedule["offset"] if c_idx == 0 else 0.0
                    timeline_cuts.append({
                        "scene_index": c_idx,
                        "start": t_cursor + prefix,
                        "end": t_cursor + dur,
                        "dur": dur - prefix,
                        "text": b_txt,
                        "asset": asset,
                        "drawn": drawn,   # the file the master shows: a graphic is drawn again for its beat
                    })
                    t_cursor += dur
                payload["is_generated_by_ai"] = True
                payload.pop("self_healing", None)   # never an earlier pass's audit beside this master
                quality_audit = QualityAuditor().certify(
                    video_path=master_mp4,
                    timeline=timeline_cuts,
                    words=render_words,
                    run_dir=run_dir,
                    carousel_dir=run_dir / "carousel",
                    cover_path=thumb_916,
                    grid_path=thumb_1x1,
                    payload=payload,
                )
                payload["self_healing"] = quality_audit
                note = end_card_note(payload.get("end_card"))
                if note:  # shown on the card (info), never a block
                    quality_audit.setdefault("issues", []).append(note)
                # Each line no picture shows, in the card's issue list as "no picture shows: <line>" (info: shown,
                # never a block; operator, 2026-10-29), from the fit check's record of this render's plan.
                from src.scene_planner import no_picture_issues
                quality_audit.setdefault("issues", []).extend(no_picture_issues(payload.get("picture_fit")))
            except Exception as e:
                log.warning("Quality audit could not run: %s", e)

            # Automated look at the finished video; findings go on the review card.
            try:
                qa = fut_qa.result()
            finally:
                qa_pool.shutdown(wait=True)
            timer.record(f"qa_attempt{attempt}", time.perf_counter() - t0)
            # Self-healing: picture mismatches from the video check and the audit's repairable scene
            # defects go back to the scene planner for up to two corrected renders (three passes). A declared
            # stand-in the check graded as one is no gap to repair (src/scene_planner.without_declared).
            from src.scene_planner import without_declared
            fix_qa = without_declared(qa, fit_report, scenes)
            # rc97: the kept answer to where the subject is may be why the picture misses it: asked again when next used
            for found in beat_images.picture_findings(fix_qa):
                if 0 < found.beat <= len(planned) and not beat_images.repeat_finding(found.issue):
                    photo_focus.doubt(planned[found.beat - 1], found.issue, topic.get("title", run_id))
            feedback = "\n".join(f for f in (beat_images.picture_issues(fix_qa),
                                             audit_scene_feedback(payload.get("self_healing"))) if f)
            found = best_pass.rank(qa, payload.get("self_healing"), picture_coverage.load(run_dir),
                                   len(beat_images.picture_findings(fix_qa)))
            flagged_beats = {f.beat for f in [*beat_images.picture_findings(fix_qa),
                                              *audit_scene_findings(payload.get("self_healing"))]}
            better = keeper.offer(attempt, found)
            if not better and (not feedback or attempt == 3 or flagged_beats <= flagged_before):
                stand_on_best("nothing better: " + (feedback.replace("\n", " | ")[:300] or "no picture finding"),
                              attempt)
                return False
            if not feedback or attempt == 3:
                return False
            flagged_before = flagged_beats
            # a pass that is no better leads to the next one, and the best stays kept beside it
            unkept = "" if not better else keeper.save(
                payload, notes=improve.run_notes(), scenes=list(scenes), planned=list(planned), qa=qa,
                hook=hook, render_schedule=render_schedule, render_beats=render_beats)
            if unkept:   # a repair writes over the only video there is: it goes on as it is
                log.warning("No repair: the finished pass could not be kept (%s).", unkept)
                payload.setdefault("self_healing_actions", []).append(
                    {"attempt": attempt, "not_repaired": feedback.splitlines(), "why": unkept})
                return False
            payload.setdefault("self_healing_actions", []).append({"attempt": attempt, "fixing": feedback.splitlines()})
            log.info("Repairing before review; re-planning scenes once:\n%s", feedback)
            # D-16: each flagged span (the plan's source and its bytes) is checked against the next plan. A finding on
            # one of our graphics goes to the re-plan like a photo's; the planner locks a graphic to the beat that names
            # it, so the re-plan may leave that span as it was (then D-16b withdraws a graphic with a major finding).
            # rc89 (Las Medulas): the audit's scene defects are flagged spans too. Kept apart from them, one alone
            # switched the stop and the withdrawal off, and the same map was rendered three times.
            scene_findings = audit_scene_findings(payload.get("self_healing"))
            repair_spans = graphic_repair.flags([*beat_images.picture_findings(fix_qa), *scene_findings], planned,
                                                durations)
            # r4 fixes C: a landmark the check found misdrawn or mislabelled on the scale graphic is not drawn again
            # for this run; the graphic is drawn in place against the next that fits (its bytes change, so the span
            # does). The payload's scale_fact records the exclusion; every reader of its reference honours it.
            relandmarked = graphic_repair.exclude_misread_landmarks(
                repair_spans, payload, lambda: self._redraw_scale(payload, topic, run_dir, hero_img, art, words))
            if relandmarked:
                graphic_repair.record_exclusions(run_dir, payload, relandmarked)
                payload["self_healing_actions"][-1]["landmark_excluded"] = relandmarked
                log.info("Scale graphic landmark: %s.", "; ".join(
                    f"{r['excluded']} excluded, " + (f"drawn against {r['drawn']}" if r.get("drawn") else
                                                     f"kept ({r['kept']})") for r in relandmarked))
            if not relandmarked and graphic_repair.beyond_repair(repair_spans, flagged_beats):
                # rc97: a small remark on our own drawing, which no other picture would answer: no pass starts for it
                own = keeper.stands
                stand_on_best("no repair answers a small finding on our own graphic", attempt + 1)
                if own:   # said only of the pass that goes on
                    self._repair_stopped(payload, attempt + 1, repair_spans)
                return False
            # Beats whose picture doesn't show what is said get their own Commons search when the first
            # pictures did not cover them (same licence and relevance steps as the first search).
            gaps = beat_images.mismatched_beats(fix_qa)
            # The re-plan works on the narration's own beats: the findings' beat numbers (the video's) are said in
            # those, and the photos found for a beat are filed under the first line it carried.
            from src.scene_planner import renumber_feedback, withdrawals
            feedback = renumber_feedback(feedback, where, origin)
            if gaps:
                gap_credits, said = self._gap_pictures(beats, gaps, topic, run_dir, beat_credits, where, origin,
                                                       beat_images.picture_issues(fix_qa))
                if gap_credits:
                    beat_credits += gap_credits
                    candidates += [Path(c["upscaled"]) for c in gap_credits]
                    feedback += "\n" + said
                    payload["self_healing_actions"][-1]["new_pictures"] = [c.get("title") for c in gap_credits]
            # A picture the check found wrong for its line is not offered again: told only "beat 5 shows a
            # car", the re-plan moved the car to beat 6 (Nazca, 2026-10-25). Never for a finding that a picture
            # repeats (it was right where first used: Nazca, 2026-10-28), and only while 3 distinct stills stay,
            # counted with the photos the gap search just found.
            # A declared stand-in graded as one stays offered (fix_qa): that is what it declares.
            flagged = withdrawals(planned, beat_images.wrong_subject_beats(fix_qa), candidates)
            if flagged:
                candidates = [c for c in candidates if c not in flagged]
                feedback += "\nThe picture(s) flagged above are no longer offered; choose among the others."
                payload["self_healing_actions"][-1]["withdrawn"] = sorted({Path(f).name for f in flagged})
            # Hard-pin verified beats that fit their line, were not flagged by QA, and are not gap beats
            disqualified_beats = (set(beat_images.wrong_subject_beats(fix_qa)) | set(gaps or [])
                                  | {f.beat for f in scene_findings})
            # rc92: the round as rendered, so the next keeps its passed lower-tier pictures (a detail crop is no
            # candidate: it was drawn again, and failed, where it had passed) and leaves a rung failed twice
            repair_rounds.append(picture_coverage.repair_round(beats, planned, disqualified_beats, fit_report))
            again = picture_coverage.flagged_unchanged(repair_rounds)
            if again:   # the finding stands (the conservative rule); said, and counted for the measurement
                payload["self_healing_actions"][-1]["flagged_unchanged"] = again
                log.info("Video check flagged %d beat(s) it passed unchanged in the last round: %s", len(again),
                         ", ".join(f"beat {r['beat']} ({r['picture']})" for r in again))
            if planned:
                from src.scene_planner import planned_on
                said_by = planned_on(where, origin)
                pinned_beats = {
                    said_by[k]: planned[k]   # a split hold pins its kept part, on the beat the plan has
                    for k in range(len(planned))
                    if (k + 1) not in disqualified_beats
                    and planned[k] in candidates
                    and not is_video(planned[k])
                    and (k == 0 or origin[k] != origin[k - 1])
                }
                if pinned_beats:
                    log.info("Self-healing: pinned %d verified passing beat(s) for attempt %d: %s",
                             len(pinned_beats), attempt + 1, [f"Beat {k+1}: {p.name}" for k, p in pinned_beats.items()])
            return True

        for attempt in (1, 2, 3):  # up to 3 passes: the best one goes on
            another, failed = best_pass.attempted(functools.partial(one_pass, attempt), keeper)
            if failed:   # a repair never costs the video that is made
                stand_on_best("the repair failed: " + failed, attempt)
                improve.note("pictures.repair_failed", failed, source="repair")
                break
            if not another:
                break
        self._check_cancel(run_id)
        if getattr(self, "progress_msg_id", None):
            # Every step is reported, so its length is recorded for the next run's estimate (step 5 never
            # was, and the history that needs all five stayed empty).
            try:
                self.telegram_bot.update_progress_card(self.progress_msg_id, 5, 5, topic["title"], run_id,
                                                       "review video, final copy check and release report")
            except Exception:
                pass
        def review_proxy(started):   # the review copy: ffmpeg on the finished master, no model call
            made = self.video_composer.make_review_proxy(master_mp4, run_dir / "review_proxy.mp4")
            timer.record("review_proxy", time.perf_counter() - started)
            return made
        payload["qa_summary"] = qa_summary_html(qa, render_beats)   # the look's times, on the master's clock
        # The look's findings in the record, so the release gate reads them (src/release.py): a major picture
        # finding was shown on the card beside "all checks pass" (Nazca, 2026-10-25).
        payload["video_check"] = {"run": qa is not None,
                                  "issues": [{"beat": i.beat, "severity": str(i.severity).lower(), "issue": i.issue,
                                              "where": beat_where(i.beat, render_beats)}
                                             for i in (qa.issues if qa is not None else [])]}
        # A beat the fallback cascade covered honestly (a same-kind photo, a detail, film, map, graphic or labelled
        # reconstruction) is a warning when the look says only that the very thing named is not shown; a wrong or
        # invented subject still blocks (src/video_qa.coverage_severity, src/picture_coverage.py).
        try:
            from src import picture_coverage
            from src.video_qa import coverage_severity
            payload["video_check"]["issues"] = coverage_severity(payload["video_check"]["issues"],
                                                                 picture_coverage.load(run_dir))
            payload["video_check"]["coverage_warnings"] = sum(
                1 for i in payload["video_check"]["issues"] if isinstance(i, dict) and i.get("warning"))
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:  # the findings stand as they were
            log.warning("Picture coverage could not grade the video check (%s); its findings stand.", e)
        operator_photos.bind_review(master_mp4, payload)
        (run_dir / "qa_report.json").write_text(qa.model_dump_json(indent=2) if qa else "null", encoding="utf-8")
        log.info("%s", re.sub(r"<[^>]+>", "", payload["qa_summary"]).replace("\n", " | "))
        self._fit_slides(topic, run_dir, payload)
        self._verify_final_copy(payload, topic)
        # Persist the final payload: publishing reads it back (caption incl. music/image credits). The run stays
        # "producing" until its progress panel is finished below (D-18): every progress consumer reads any other
        # status as "ended" (the reaper deleted the panel 30 s later, Progress said nothing was being made), and
        # the dry run's carousel draw still had ~7 minutes to go. A crash before the flip is an interrupted run.
        self.db.update_run(run_id, "producing", master_video_path=master_mp4, script_payload=payload,
                           thumbnail_cover_path=thumb_916, thumbnail_grid_path=thumb_1x1)
        (run_dir / "script_metadata.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

        ledger = generate_provenance_ledger(run_dir, topic, payload, master_mp4,
                                   render_schedule["voice"], render_schedule["bed"],
                                   media_items=[*scenes, *([hook] if hook else [])], cover_photo=hero_img,
                                   self_healing=payload.get("self_healing"))
        from src.credits import add_provenance_attributions, short_link_lookup
        add_provenance_attributions(payload, ledger, lookup=short_link_lookup())
        from src.multi_format import write_companion
        write_companion(run_dir, payload)   # again, with the credits of what the video shows (rc97)
        self.db.update_run(run_id, "producing", script_payload=payload)
        (run_dir / "script_metadata.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        from src.release import ReleaseReportLocked, locked_report, write_release_report
        try:
            release = write_release_report(self.db.get_run(run_id), dry_run=dry_run)
        except ReleaseReportLocked as e:   # held, with the reason on the card; the card re-runs the gate
            log.warning("Release report not saved: %s", e)
            release = locked_report(e)

        # Freeze c6 opfb (F2), rc97 (production too): the review shows everything the run would post, so its carousel is
        # drawn now, through the slot's own path (carousel_lazy.draw_for_review), and the slot posts this drawing while
        # nothing it is made from changes; nothing is booked or posted. Before the gate, so a run the gate blocks still
        # shows it. One that cannot be drawn never holds the review: its card says so (carousel_review_note).
        carousel_lazy.seal_posters(run_dir)   # F2: the plan's posters as production finished them (every run)
        carousel_review = None
        noted = payload.pop("carousel_review_note", None)
        # F-05: the review copy is made beside the drawing (77 s of the drawing's 7.4 min in run #53); the drawing stays
        # on this thread, where its inputs are final and its model calls the only ones (the free tier stays serial).
        # Both are done before the review.
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as proxy_pool:
            fut_proxy = submit_with_context(proxy_pool, review_proxy, time.perf_counter())
            if carousel_lazy.planned(run_dir) and (dry_run or config.CAROUSEL_DAYS):
                self._progress_note(run_id, topic.get("title", tid), 5, "drawing the carousel for review")
                t0 = time.perf_counter()
                carousel_review = self._draw_carousel_for_review(run_id, run_dir, payload, dry_run=dry_run)
                timer.record("carousel_for_review", time.perf_counter() - t0)
            review_mp4 = fut_proxy.result()
        # rc98: what its slots would refuse is found now, with their own code, and said on the card (src/rehearsal.py)
        noted = payload.pop("rehearsal_note", None) or noted
        if note := self._rehearsed(run_id, release, dry_run, slides=not payload.get("carousel_review_note")
                                   and carousel_review is not None):
            payload["rehearsal_note"] = note
        if noted or payload.get("carousel_review_note") or note:
            self.db.update_run(run_id, "producing", script_payload=payload)
            (run_dir / "script_metadata.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False),
                                                          encoding="utf-8")
        self._compare_with_sources(run_id, topic.get("title", tid), payload, run_dir)
        # Production ends, then the last stage boundary: from the flip request_run_cancel refuses (the run is no longer
        # being made), so a cancel asked before it is honoured here and none is left to cancel the approved run at its
        # upload (_publish_run_locked); the deadline no longer applies (_stop_at_deadline acts only on a run being
        # made): a run that made its master and passed its checks goes to review.
        self.db.update_run(run_id, "pending_approval")
        self._check_cancel(run_id)
        # 8-9. Human approval (never implicit). The production card is finished either way.
        self._finish_progress(topic.get("title", tid), run_id, success=True)
        decision = None
        auto_approve = (self._auto_approve_allowed(run_id, payload, auto_approve, scenes=scenes)
                        and not self._held_for_look(run_id, release))
        blocked = self._blocked_at_gate(run_id, release, dry_run, "auto-approve flag") if auto_approve else None
        if blocked:
            return {"run_id": run_id, "topic_id": tid, "decision": None, "status": "blocked", "error": blocked,
                    "master_video": str(master_mp4), "carousel_review": carousel_review}
        if auto_approve:
            self.db.record_approval(run_id, tid)
            if not self.db.update_approval_decision(run_id, "approved", decided_by="auto-approve-flag"):
                raise ValueError("The review changed before approval. Check the current version.")
            decision = "approved"
        result: Dict[str, Any] = {
            "run_id": run_id, "topic_id": tid, "decision": decision if auto_approve else None,
            "master_video": str(master_mp4), "thumbnails": [str(thumb_916), str(thumb_1x1)],
            "carousel": [str(c) for c in carousel_slides],
            "carousel_review": carousel_review,
        }
        # 10. Publish (or book the posting slot when running as the daemon); a decision other than Approve is
        # settled. Under the review lock with the wait itself, so no second wait can act on the same Approve.
        act = (lambda d: self._after_approval(run_id, dry_run=dry_run, previous_status=previous_status)
               if d == "approved" else self._settle_decision(run_id, tid, d))
        if auto_approve:
            decision, acted = self._decide_review(run_id, act, decided=decision)
            if decision is None:  # a wait elsewhere holds this review and acts on the Approve: not twice
                return {**result, "decision": "pending", "status": "pending_approval"}
        else:
            sent = self.telegram_bot.send_approval_request(review_mp4, thumb_916, payload, run_id)
            if sent is None and _undelivered(self.telegram_bot, run_id):   # no card in the chat: no wait (lander F4)
                return {**result, "decision": "pending", "status": "pending_approval", "undelivered": True}
            # Handed to the launcher once the card is out (item 5), unless this worker makes a documentary after it
            decision, acted = self._decide_review(run_id, act, hand_off=not getattr(self, "documentary_follows", False))
            if decision is None:  # another wait owns this review (it acts on the decision): nothing to do here
                return {**result, "decision": "pending", "status": "pending_approval"}
            if decision == HANDED_OFF:   # the launcher follows the review from here (review_hand_off_at)
                return {**result, "decision": "pending", "status": "pending_approval", "handed_off": True}
            result["decision"] = decision
        if decision != "approved":
            result["status"] = decision
            return result
        result.update(acted or {"already_acted": True})
        return result

    def _after_approval(self, run_id: str, dry_run: bool = False, previous_status: str = "queued") -> Dict[str, Any]:
        dry_run = dry_run or self.db.get_setting("run_mode:" + run_id) == "dry_run"
        # The slot is picked from the decision's time, fixed before the backup: the Undo wait and the copy of the run
        # folder never push a last-moment approval past its slot (review 2 of UI-02)
        picked_from = slot_clock(self.db, run_id)
        if getattr(config, "BACKUP_ENABLED", True):
            try:
                from src.backup import backup_run
                run = self.db.get_run(run_id) or {}
                if run.get("master_video_path"):
                    backup_run(Path(run["master_video_path"]).parent, db_path=getattr(self.db, "db_path", None))
            except Exception as e:
                log.warning("Tier 2 Gold Backup skipped: %s", e)
        posting = self._approve_posting(run_id, dry_run)
        if posting == "slot":
            booked = self.schedule_run(run_id, now=picked_from)
            self._publish_credits_page(run_id)   # rc91: live long before the slot; checked again there
            return booked
        if posting == "now":
            self._publish_credits_page(run_id, wait=self.CREDITS_PAGE_WAIT)
        return self.publish_run(run_id, dry_run=dry_run, previous_status=previous_status)

    def _approve_posting(self, run_id: str, dry_run: bool = False) -> str:
        """What Approve does with the run (_after_approval): "dry_run" (a simulated publish, nothing posted),
        "slot" (schedule_run books its Reel a posting slot) or "now" (publish_run posts it at once: no scheduled
        posting, or a documentary, which goes to YouTube at once). The review card says which (QF-43)."""
        if dry_run or self.db.get_setting("run_mode:" + run_id) == "dry_run":
            return "dry_run"
        if self.schedule_posts and POST_SCHEDULING and (self.db.get_run(run_id) or {}).get("content_format") != "deep_dive":
            return "slot"
        return "now"

    # ------------------------------------------------------------ posting slots
    def schedule_run(self, run_id: str, now: Optional[datetime] = None, at: datetime | None = None) -> Dict[str, Any]:
        """Books an approved run's Reel into the next free slot and its
        carousel into the carousel queue. The daemon's post_due() publishes them when due. Under the run's
        booking lock: the check for an existing booking and the booking itself are one step (two interleaved
        calls booked two Reels: review, 2026-10-25). `at`: the operator's own time (src/own_time.py)."""
        db_path = getattr(self.db, "db_path", None)
        if db_path is None:
            return self._schedule_run(run_id, now, at)
        from src.publication_lock import publication_lock
        with publication_lock(db_path, "booking:" + run_id, wait=30):
            return self._schedule_run(run_id, now, at)

    def _choosing_a_slot(self):
        """Choosing a free Reel slot and booking it are one step, for every Reel: two Reels approved together took the
        same slot (rc92 review)."""
        db_path = getattr(self.db, "db_path", None)
        if db_path is None:
            return contextlib.nullcontext()
        from src.publication_lock import publication_lock
        return publication_lock(db_path, "reel-slot", wait=60)

    def _schedule_run(self, run_id: str, now: Optional[datetime] = None, at: datetime | None = None) -> Dict[str, Any]:
        now = now or datetime.now(timezone.utc)
        run = self.db.get_run(run_id)
        if not run or not run.get("master_video_path"):
            raise ValueError(f"Run '{run_id}' has no rendered video.")
        booked = [p for p in self.db.list_scheduled_posts(("pending", "published", "unknown"), run_id=run_id) if p["kind"] == "reel"]
        if booked or run.get("status") in ("scheduled", "published"):
            # Booked once only: a second booking would post the carousel twice (2026-10-25)
            log.warning("Not booking %s again: it is already %s.", run_id, run.get("status"))
            return {"status": run.get("status") or "scheduled", "already_booked": True,
                    "scheduled_for": booked[0]["due_at"] if booked else None}
        payload = run["script_payload"]
        if payload.get("origin") == "curated" and not payload.get("human_reviewed"):
            from src.release import ReleaseBlocked
            raise ReleaseBlocked("This run used an unreviewed curated script; it can only be published after review.")
        self._require_release(run, posting=False)   # booked, not posted: a missing second check may still come
        run_dir = Path(run["master_video_path"]).parent
        with self._choosing_a_slot():   # never around the re-check of its facts above, which can take minutes
            taken = self._booked_reel_days(topic_id=run["topic_id"], run_id=run_id)
            from src.own_time import TAKEN, own_mark, slot_taken
            if at and slot_taken(self.db, "reel", at, taken):
                raise ValueError(TAKEN)
            slot = at or self._reel_slot(run_id, now, taken)
            booking = self.db.add_scheduled_post(run_id, "reel", slot.astimezone(timezone.utc).isoformat(), [],
                                                 **({"detail": own_mark(self.db, "reel", at)} if at else {}))
        from src import content_ledger   # REL-LEDGER: what it says and shows holds while its booking does
        try:
            plan = content_ledger.run_plans(run, self._ledger_platforms(), kinds=("reel",))["reel"]
        except Exception as e:   # noqa: BLE001 - the booking stands (review F2); it is only not recorded
            self._ledger_error(run_id, "reel", e)
        else:
            content_ledger.record_booked(self.db, plan, booking)
        # A run approved after the slot it was made for is booked later, and says so (it did silently: QF-74)
        if not at:
            worker_deadline.missed_slot_notice(self.db, run, slot, now, taken,   # Needs you, as _reschedule's (QF-71)
                                               lambda text: _notice(self, text, section="info", group="info",
                                                                    ring=notifications.LOUD, key=f"slot-moved:{run_id}",
                                                                    run=run_id, replace=True,
                                                                    actions=self._episode_action(run_id)))
        worker_deadline.forget(self.db, run_id)  # decided and booked: its production start has served its purpose
        from src.anniversaries import slot_reason   # a slot days out says why (its anniversary)
        why = slot_reason(self.db.get_topic_by_id(run["topic_id"]), slot)
        lines = ([f"🎬 Reel: {post_schedule.fmt(slot)}" + (f" ({why})" if why else "")]
                 + self._book_followers(run_id, run_dir, slot))
        self.db.update_run(run_id, "scheduled")
        self.topic_engine.record_status(run["topic_id"], "scheduled", run_id=run_id)
        # The review card becomes the schedule's receipt (a separate alert said the same thing again).
        if not self.telegram_bot.stamp_review_outcome(run_id, "🗓 <b>Approved · scheduled</b>\n" + "\n".join(html.escape(x) for x in lines)):
            _notice(self, f"🗓 <b>Post scheduled</b>\n\n<b>{html.escape(self.db.run_label(run_id))}</b>\n\n" + "\n".join(html.escape(x) for x in lines), section="info", key=f"approved:{run_id}", run=run_id, replace=True)
        return {"status": "scheduled", "scheduled_for": slot.isoformat()}

    def _book_followers(self, run_id: str, run_dir: Path, reel_slot: datetime, carousel: bool = True) -> List[str]:
        """Books a Reel's TikTok and its carousel (waiting for the carousel slot the carousel plan gives it, from 48 h
        after the Reel to its deadline: the receipt names that slot, _carousel_words); the daemon's post_due()
        publishes them when due. Shared by slot booking and Post now. reel_slot is the Reel's slot, or now when the
        Reel has posted. `carousel` False: the TikTok only (a Reel's retry, whose carousel you had cancelled)."""
        lines: List[str] = []
        from src import content_ledger
        run = self.db.get_run(run_id) or {"run_id": run_id}
        lines += self._book_tiktok(run, reel_slot)   # QF-152: before the carousel, whose hold ends this list
        if not carousel:
            return lines
        # REL-LEDGER: the carousel is checked against the other posts (its own Reel's photos are its family's) and
        # recorded with its booking; one that repeats another post is held, said why
        # A check that cannot run books it unchecked, said once (review F2: fail open)
        try:
            plans = (content_ledger.run_plans(run, self._ledger_platforms(), kinds=("carousel",))
                     if run.get("topic_id") else {})
        except Exception as e:   # noqa: BLE001
            self._ledger_error(run_id, "carousel", e)
            plans = {}
        from src import carousel_lazy
        # A run made from QF-81 on books its carousel undrawn: it is drawn when it takes its slot.
        slides = [] if carousel_lazy.planned(run_dir) else carousel_lazy.drawn(run_dir)
        if slides or carousel_lazy.planned(run_dir):
            post_id = self.db.add_scheduled_post(run_id, "carousel", None, slides, status="waiting")
            post = next(p for p in self.db.list_scheduled_posts(("waiting",), run_id=run_id) if p["id"] == post_id)
            # QF-65c: a plan with no real photo to draw on (every photo it could use AI-made: the review card said it
            # is held) is known now, and its slot would only hold it (final, as there): held at once, so the notice
            # and Posting say so now and no slot is ever planned for it (the slot loop plans waiting carousels only)
            problem = None if slides else carousel_lazy.no_real_photo(run_dir)
            # REL-LEDGER: its photos are checked only once its plan is sound, so a broken plan is held at its slot
            # with its own reason (QF-81c), never as a repeat of another post's photo
            sound = not problem and "carousel" in plans and (slides or carousel_lazy.plan_problem(run_dir) is None)
            repeat = self._ledger_check(run, "carousel", plans["carousel"]) if sound else None
            if repeat is not None and not repeat.ok:
                problem = str(repeat)
            elif sound:   # checked, or unchecked after an error (_ledger_check said so): it holds from now on
                content_ledger.record_booked(self.db, plans["carousel"], post_id)
            if problem:
                self._hold_carousel(post, carousel_lazy.CarouselHeld(problem), final=True, when="when it was booked")
                lines.append(f"🖼 Carousel: held, it won't post ({problem})")
                return lines
            # The slot it will take, as the daemon will see it (it named the next carousel slot, which the 48 h gap
            # and the 7-day expiry could rule out: operator, 2026-11-03)
            from src import slide_fix
            if slide_fix.follow(self.db, post):   # rc102: a correction of its slides still waits for your answer
                lines.append("🖼 Carousel: held until you use its corrected slides, or keep the old ones")
                return lines
            lines.append("🖼 Carousel" + self._carousel_words(post, min(datetime.now(UTC), reel_slot), reel_slot)[0])
        return lines

    def _book_tiktok(self, run: dict[str, Any], reel_slot: datetime) -> list[str]:
        """Books the Reel's TikTok cross-post (QF-152) TIKTOK_OFFSET_MINUTES after `reel_slot` (the Reel's slot, or now
        when the Reel has posted), while TIKTOK_POSTS is on. Only what the approved review card listed for TikTok word
        for word is booked (publishable.tiktok_caption), and only once per run (a booking open, posting, posted or of
        unknown outcome stands, and one you cancelled stays cancelled); one the content ledger refuses is not booked.
        Returns the receipt's line, or nothing when off. Never raises (review S3): an error is logged and said once,
        and the Reel's own booking and carousel go on without it."""
        if not getattr(config, "TIKTOK_POSTS", False) or not run.get("master_video_path"):
            return []
        try:
            return self._book_tiktok_checked(run, reel_slot)
        except Exception as e:   # noqa: BLE001 - the TikTok is extra: it never costs the Reel its booking
            log.exception("The TikTok of %s could not be booked.", run.get("run_id"))
            _notice(self, f"⚠️ <b>TikTok not booked</b> for {html.escape(self.db.run_label(run['run_id']))}: "
                          f"{html.escape(_error_words(e))}. The Reel and its carousel are booked as usual.",
                    section="needs", key=f"tiktok-not-booked:{run['run_id']}", run=run["run_id"], replace=True,
                    actions=self._episode_action(run["run_id"]))
            return [f"🎵 TikTok: not booked ({_error_words(e)})"]

    def _book_tiktok_checked(self, run: dict[str, Any], reel_slot: datetime) -> list[str]:
        run_id = run["run_id"]
        from src.posting_view import tiktok_standing   # the one rule; the confirmations read it too (cand14 S2)
        standing = tiktok_standing(self.db, run_id)
        if standing == "live":
            notifications.resolve(self.db, f"tiktok-not-booked:{run_id}")   # P-03: it is booked (or further) now
            return []   # booked, posting, posted, or unknown (never sent twice)
        if standing == "cancelled":
            # withdrawn by you alone (QF-152 review S1): said, never dropped in silence. One cancelled with its
            # Reel (CANCELLED_WITH_REEL) is booked again, as the review card approved it (cand14 review S1)
            return ["🎵 TikTok: not booked (you cancelled it)"]
        from src import content_ledger, publishable
        if publishable.is_documentary(run.get("script_payload") or {}):
            return []
        try:
            meta = publishable.envelope_metadata(run["script_payload"], publishable.topic_for(self.db, run["topic_id"]))
            text = publishable.tiktok_caption(self.db, run_id, meta)   # the approved caption (lander ruling r5)
        except ValueError as e:   # ReleaseBlocked included: the card did not cover it, or its text would be held
            return [f"🎵 TikTok: not booked ({_unprefixed(e)})"]
        try:
            # Under the Reel's own post key (<run>:reel), as the YouTube Short: it is the same video on another
            # platform, and its caption is the Reel's sentences reordered by design (platform_copy), which the ledger
            # would refuse as a near-duplicate of its own Reel under a key of its own; identical text across platforms
            # is refused by publishable.post_problems instead (lander ruling Q5, 2026-12-06).
            plan = content_ledger.run_plan(self.db, run_id, "reel", ["tiktok"], caption=text)
        except Exception as e:   # noqa: BLE001 - booked unchecked, said once (fail open, as the other companions)
            self._ledger_error(run_id, "tiktok", e)
            plan = None
        verdict = self._ledger_check(run, "reel", plan) if plan is not None else None
        if verdict is not None and not verdict.ok:
            return [f"🎵 TikTok: not booked ({verdict})"]
        when = post_schedule.tiktok_time(reel_slot)
        booking = self.db.add_scheduled_post(run_id, "tiktok", when.astimezone(UTC).isoformat(), [])
        notifications.resolve(self.db, f"tiktok-not-booked:{run_id}")   # P-03: an earlier booking error is answered
        if plan is not None:
            content_ledger.record_booked(self.db, plan, booking)
        from src.telegram_bot import TIKTOK_PRIVACY_WORDS
        level = publishable.tiktok_card_privacy(self.db, run_id)   # the approved card's level binds (review B1)
        held = ("; held at its slot: TIKTOK_PRIVACY_LEVEL is now " + config.TIKTOK_PRIVACY_LEVEL
                if level != config.TIKTOK_PRIVACY_LEVEL else "")
        return [f"🎵 TikTok: {post_schedule.fmt(when)} ({TIKTOK_PRIVACY_WORDS.get(level, level)}{held})"]

    def _reel_slot(self, run_id: str, after: datetime, taken: set) -> datetime:
        """The next free Reel slot after `after` that keeps a sensitive topic a clear audience day from another
        (src/topic_policy.next_safe_slot, QF-73); the plain next free slot for any other topic."""
        from src.topic_policy import next_safe_slot
        return next_safe_slot(self.db, (self.db.get_run(run_id) or {}).get("topic_id") or "", after, taken,
                              run_id=run_id)

    def _booked_reel_days(self, exclude_id: Optional[int] = None, topic_id: str = "", run_id: str = "") -> set:
        """The days booked Reels hold (with two a day: the slots, for a Reel of `topic_id`; src/cadence.py), and those
        an approval other than `run_id`'s named to you and books when its Undo time is over.
        A Reel whose time cannot be read holds only itself (it is held at
        _post_one_due), so the others book normally beside it (TG-G4 integration Q3)."""
        from src.publishable import promised
        return cadence.taken(self.db, [p for p in self.db.list_scheduled_posts(("pending",)) if p["id"] != exclude_id]
                             + promised(self.db, run_id), topic_id)

    def post_due(self, now: Optional[datetime] = None) -> None:
        """Publishes every post whose slot has come. A Reel slot missed by more than
        MISSED_SLOT_GRACE (daemon off, or paused) moves to the next free slot instead of
        posting at an odd hour; a carousel or TikTok only follows a Reel that really posted.
        The daemon and the bot both call this; one pass runs at a time, the other skips."""
        if self._posting_held():
            return
        db_path = getattr(self.db, "db_path", None)
        if db_path is None:
            return self._post_due(now)
        self._ask_for_slots(now or datetime.now(UTC))
        from src.publication_lock import exclusive
        with exclusive(db_path, SCHEDULED_POSTING_LOCK) as mine:
            if not mine:
                log.info("Another process is posting scheduled items; skipping this pass.")
                return None
            try:
                return self._post_due(now)
            except Exception as e:
                e.booking = self._posting_now   # type: ignore[attr-defined]   # which post it was (say_posting_error)
                raise
            finally:
                self._posting_now = None

    _posting_now: dict[str, Any] | None = None   # the booking this pass is at

    def _post_due(self, now: Optional[datetime] = None) -> None:
        now = now or datetime.now(timezone.utc)
        # Each booking on its own (QF-110): a refusal or error on one never stops the others.
        #  - ReleaseBlocked (the release checks refused this version): "blocked", said once with what can work.
        #  - an upload whose outcome is unknown (the run is publish_unknown): the booking is "unknown", never posted
        #    again by this loop, and It posted / It didn't post decides (the existing reconciliation).
        #  - anything else (an upload in progress elsewhere, its lock held, a locked report, the network, a checker
        #    without a verdict): kept booked, tried again, said once per distinct error.
        if self._posting_held():
            return
        from src import story_retired
        story_retired.cancel_bookings(self.db)   # any an earlier release's process still booked
        self._recover_photo_claims()   # QF-69b: a carousel or card upload its process never finished
        self._facebook_galleries(now)   # rc99: before the pass, so one whose day was taken has moved
        token = _SCHEDULED_PASS.set(True)
        try:
            for post in self.db.list_scheduled_posts(("pending",)):
                if self._posting_held():
                    break
                self._posting_now = post
                self._post_booking(post, now)
            self._posting_now = None
            if not self._posting_held():
                self._post_carousel_if_due(now)
        finally:
            _SCHEDULED_PASS.reset(token)
        self._recover_photo_claims()   # one whose upload raised in this pass is settled now, said once

    def _post_booking(self, post: dict[str, Any], now: datetime) -> None:
        """One pending booking, posted when its time has come, or blocked or held with its reason (_post_due). A
        rehearsal runs this same code days before (src/rehearsal.py)."""
        from src.release import ReleaseBlocked
        try:
            self._post_one_due(post, now)
            self._close_held_item(post)
        except _PausedBeforeUpload:
            return
        except ReleaseBlocked as e:
            self._block_booking(post, e, now)
        except Exception as e:  # one booking's failure is said, and the others still post
            if not isinstance(e, ValueError):
                log.exception("Booking %s (%s) could not post.", post["id"], post["kind"])
            if post["kind"] == "reel" and (self.db.get_run(post["run_id"]) or {}).get("status") == "publish_unknown":
                self._unknown_booking(post, e)
            elif self.db.booking_open(post["id"], due=post["due_at"]):   # one moved meanwhile posts at its new time
                self._hold_booking(post, e)

    def _post_one_due(self, post: dict[str, Any], now: datetime) -> None:
        try:
            due = post_schedule.booking_time(post["due_at"])
        except ValueError:
            due = None
        if due is None:   # held, said once with its fix; a ValueError is never logged as a crash each pass (N2)
            if post["kind"] == "reel":
                raise post_schedule.UnreadableBooking(post_schedule.UNREADABLE_BOOKING)
            if post["kind"] == "tiktok" and (self.db.get_run(post["run_id"]) or {}).get("status") != "published":
                raise post_schedule.UnreadableBooking(
                    "Its booked time is unreadable, so it is held: on Posting, its Reel's Change time books it "
                    "again with the Reel, or Cancel TikTok removes it")
            from src.fb_text_post import LANES  # no Reel action is left for it, or it has none
            what = LANES[post["kind"]].noun if post["kind"] in LANES else "TikTok"
            raise post_schedule.UnreadableBooking(
                f"Its booked time is unreadable, so it is held: remove it on Posting with Cancel {what}")
        if due > now or (self._posting_now is post and self._posting_held()):
            return
        if post["kind"] in ("fb_text", "fb_photo"):   # its own approval is its consent; a dry run never sends
            self._post_fb_text(post, due, now)
            return
        if not self._may_post(post["run_id"]) or (self._posting_now is post and self._posting_held()):
            return
        run = self.db.get_run(post["run_id"]) or {}
        if post["kind"] == "reel":
            if now - due > MISSED_SLOT_GRACE:
                self._reschedule(post, run, now)
                return
            self._need_second_check(run)   # rc102: asked for before the pass began (_ask_for_slots)
            # Scheduled work rechecks after any lengthy gate. A rehearsal calls _post_booking directly.
            if self._posting_now is post and self._posting_held():
                return
            res = self._publish_booking(post["id"], post["run_id"], due=post["due_at"])
            own = {post_schedule.OWN_TIME: post["due_at"]} if post_schedule.own_at(post) else {}   # it was extra
            self.db.update_scheduled_post(post["id"], res["status"], detail={
                "error": res.get("publish_result", {}).get("error"), "posted_at": now.isoformat(), **own})
            if res["status"] != "published":
                for other in self.db.list_scheduled_posts(("pending", "waiting"), run_id=post["run_id"]):
                    if other["kind"] in REEL_FOLLOWERS:   # one you cancelled since the list keeps your reason (R-C4)
                        self.db.update_scheduled_post(other["id"], "cancelled", expect=other["status"],
                                                      detail={"reason": "the Reel did not post"})
        elif post["kind"] == "tiktok":
            if run.get("status") == "scheduled":
                return  # its Reel was moved; the TikTok moved with it
            if run.get("status") != "published":
                _write_booking(self.db, post["id"], "cancelled", detail={"reason": "the Reel did not post"},
                               expect=post.get("status"))
                return
            self._post_tiktok(post, run, due, now)
        elif post["kind"] == "fb_gallery":
            self._post_gallery(post, run, now)

    def _facebook_galleries(self, now: datetime) -> None:
        """The Facebook galleries of carousels that went to Instagram alone (src/fb_gallery.py): each has a day that is
        still free, or gets one. An error is logged and never stops the posting pass; no gallery is then posted in it
        (its day is not known to be free)."""
        from src import fb_gallery
        self._galleries_ready = set()
        try:
            self._galleries_ready = fb_gallery.arrange(self, now)
        except Exception:   # noqa: BLE001
            log.exception("The Facebook galleries could not be planned in this pass.")

    _galleries_ready: set[int] | None = None   # None: a rehearsal, which asks about a slot that was planned

    def _post_gallery(self, post: dict[str, Any], run: dict[str, Any], now: datetime) -> None:
        """A carousel's Facebook gallery at its slot: every check of a carousel, then Facebook alone, sent once. What
        may pass (its day taken since the plan, a database or a file that cannot be read) leaves it booked for the next
        pass."""
        from src import fb_gallery
        from src.release import ReleaseBlocked
        self._need_second_check(run)   # rc102: its words are the episode's
        if post.get("status") != "pending" or (self._galleries_ready is not None
                                               and post["id"] not in self._galleries_ready):
            return
        try:
            why = fb_gallery.refusal(self, post["run_id"], post["files"], post)
        except fb_gallery.PASSING as e:
            log.warning("Gallery %s of %s is not posted in this pass: %s", post["id"], post["run_id"], e)
            return
        if why:
            raise ReleaseBlocked(why)
        try:
            caption, comment = self._carousel_request(post["run_id"], run.get("script_payload") or {}, post["files"])
        except fb_gallery.PASSING as e:
            log.warning("Gallery %s of %s is not posted in this pass: %s", post["id"], post["run_id"], e)
            return
        except ValueError as e:   # its credits or its caption: a carousel is held for them; nothing to redraw here
            raise ReleaseBlocked(str(e)) from e
        with self._photo_claim(post) as claimed:
            if not claimed:
                log.info("Gallery %s of %s not posted: cancelled or changed since it was read.", post["id"],
                         post["run_id"])
                return
            final = ""
            try:   # everything once more, right before the upload: the checks above and a Reel's upload take time
                final = (fb_gallery.on_facebook(self.db, post["run_id"], post)
                         or fb_gallery.changed(post["files"], post)
                         or self._binding_problem(post["run_id"], require_approval=True, raising=True) or "")
                wait = "" if final else fb_gallery.not_now(self.db, post, max(now, datetime.now(UTC)))
            except fb_gallery.PASSING as e:
                wait = f"a record or a picture could not be read ({e})"
            if final or wait:   # nothing was sent
                log.warning("Gallery %s of %s not posted: %s.", post["id"], post["run_id"], final or wait)
                kept = dict(post.get("detail") or {})
                if final:
                    kept.update(reason=final.rstrip("."), expired_at=datetime.now(UTC).isoformat())
                _write_booking(self.db, post["id"], "expired" if final else "pending", expect=PHOTO_POSTING,
                               detail=kept)
                return
            res = self.publisher.publish_photos(
                post["run_id"], run.get("topic_id"), "carousel", post["files"], caption=caption,
                platforms=["facebook"], retry_tag=fb_gallery.key_tag(post), once=True,
                **({"first_comment": comment} if comment else {}))
            status, error = res["status"], str(res.get("error") or "")
            detail = {**(post.get("detail") or {}), **res}
            _write_booking(self.db, post["id"], status, expect=PHOTO_POSTING,
                           detail=fb_gallery.failed(detail, error) if status == "failed" else detail)
        name = html.escape(self.db.run_name(post["run_id"]))
        if status == "published":
            _notice(self, f"✅ <b>{name}</b>: its gallery is on Facebook.", section="info",
                    key=f"went-out:{post['id']}", run=post["run_id"])
        elif status == "unknown":
            from src.posting_view import unknown_answer
            where, answer = unknown_answer(post)
            _notice(self, f"⚠️ <b>Not sure the Facebook gallery posted</b> for {name} ({html.escape(error[:200])}). It "
                          f"is not sent again, to avoid a duplicate post. Check {where}.", section="needs",
                    key=f"post-failed:{post['id']}", run=post["run_id"],
                    actions=answer + self._episode_action(post["run_id"]))
        elif status == "failed":
            _notice(self, f"❌ <b>Facebook gallery not posted</b> for {name}: {html.escape(error[:300])}",
                    section="needs", key=f"post-failed:{post['id']}", run=post["run_id"],
                    actions=[{"text": "🔁 Retry", "callback_data": f"retrypostask:{post['id']}"}]
                    + self._episode_action(post["run_id"]))

    def _post_fb_text(self, post: dict[str, Any], due: datetime, now: datetime) -> str:
        """A booked Facebook text post or photo card at its slot (QF-151, src/fb_text_post.py and its photo lane
        src/fb_photo_card.py): claimed like a carousel (a cancel before the claim wins; an upload that never
        answered is settled as unknown, never sent again), posted word for word as approved, and said. A slot missed by
        more than MISSED_SLOT_GRACE is not posted at an odd hour: it expires, and its facts are free again. A dry-run
        daemon records the request and sends nothing."""
        import importlib

        from src import fb_text_post
        if post.get("status") != "pending":   # only an open booking posts; a settled one is never sent again
            return str(post.get("status"))
        lane = fb_text_post.lane_of(post["kind"])
        what = f"Facebook {lane.noun}"
        label = html.escape(self.db.run_label(post["run_id"]))
        open_post = [[{"text": f"{lane.icon} Open {lane.noun}", "callback_data": f"{lane.cb}:{post['id']}"}]]
        if now - due > MISSED_SLOT_GRACE:
            if _write_booking(self.db, post["id"], "expired", expect=post.get("status"),
                              detail=dict(post.get("detail") or {}, reason="its slot passed while the bot was off "
                                                                           "or paused")):
                _notice(self, f"⏰ <b>{what} not posted</b> for {label}: its "
                              f"{html.escape(post_schedule.fmt(due))} slot passed (the bot was off or paused).",
                        section="needs", key=f"post-failed:{post['id']}", run=post["run_id"], replace=True,
                        buttons=open_post)
            return "expired"
        taken = fb_text_post.slot_problem(self.db, post, due, now)
        if taken:   # S1: another Facebook feed post took its day since it was booked (a carousel retry, a setting)
            if _write_booking(self.db, post["id"], "expired", expect=post.get("status"),
                              detail=dict(post.get("detail") or {}, reason=f"not posted: {taken}")):
                _notice(self, f"⛔ <b>{what} not posted</b> for {label}: {html.escape(taken)}. Its facts are free "
                              "for another day.", section="needs",
                        key=f"post-failed:{post['id']}", run=post["run_id"], replace=True, buttons=open_post)
            return "expired"
        dry_run = bool(self.only_promoted)
        with self._photo_claim(post) as claimed:
            if not claimed:
                return "cancelled"
            res = importlib.import_module(lane.hooks).publish_post(self.db, self.publisher, post, dry_run=dry_run)
            result = {k: v for k, v in res.items() if k != "envelope"}
            _write_booking(self.db, post["id"], res["status"], expect=PHOTO_POSTING,
                           detail=dict(post.get("detail") or {}, result=result, posted_at=now.isoformat()))
        from src.posting_view import unknown_answer
        if res["status"] == "published":
            _notice(self, f"✅ {what} posted for {label}", section="info", run=post["run_id"], buttons=open_post,
                    key=f"went-out:{post['id']}")
        elif res["status"] == "simulated":
            _notice(self, f"🧪 <b>{what}: dry run</b> · {label}\n\nThe request was recorded and not sent.",
                    section="info", run=post["run_id"], buttons=open_post, key=f"fb-dry:{post['id']}")
        elif res["status"] == "unknown":
            _notice(self, f"⚠️ <b>Not sure the {what} posted</b> for {label} "
                          f"({html.escape(clip_words(str(res.get('error', '')), 200))}). Not retried, to avoid a "
                          f"duplicate: check the Facebook Page, then say whether it posted.",
                    section="needs", key=f"post-failed:{post['id']}", run=post["run_id"],   # N5: G9 groups it
                    buttons=[unknown_answer(post)[1]])   # its It posted / It didn't post, and its Open button
        else:
            why = html.escape(clip_words(str(res.get("error", "")), 300))
            _notice(self, f"❌ {what} not posted for {label}: {why}", section="needs",
                    key=f"post-failed:{post['id']}", run=post["run_id"], buttons=open_post)
        return res["status"]

    def _post_tiktok(self, post: dict[str, Any], run: dict[str, Any], due: datetime, now: datetime) -> str:
        """A booked TikTok cross-post at its slot (QF-152), its Reel posted (_post_one_due checked). Claimed like a
        carousel (a cancel before the claim wins; an upload that never answered is settled as unknown, never
        sent again). Not posted: while TIKTOK_POSTS is off (cancelled, said), a slot missed by more than
        MISSED_SLOT_GRACE (expired, said), a run that is no longer the review you approved (QF-114), or a caption the
        card did not show (ReleaseBlocked: failed, said). Kept booked while the vendor's limit is reached."""
        from src.release import ReleaseBlocked
        from src.posting_view import tiktok_settle_row
        from src.publisher import TIKTOK_CHANNEL
        if post.get("status") != "pending":
            return str(post.get("status"))
        label = html.escape(self.db.run_label(post["run_id"]))
        details = [[{"text": "📋 Details", "callback_data": f"cpost:{self.db.run_key(post['run_id'])}"}]]

        def settle(status: str, reason: str, head: str) -> str:
            if _write_booking(self.db, post["id"], status, expect=post.get("status"),
                              detail=dict(post.get("detail") or {}, reason=reason, error=reason)):
                _notice(self, f"{head} for {label}: {html.escape(reason)}", section="needs",
                        key=f"post-failed:{post['id']}", run=post["run_id"], replace=True, buttons=details)
            return status
        if not getattr(config, "TIKTOK_POSTS", False):
            return settle("cancelled", "TikTok posts were turned off (TIKTOK_POSTS)", "⏹ <b>TikTok not posted</b>")
        if now - due > MISSED_SLOT_GRACE:
            return settle("expired", f"its {post_schedule.fmt(due)} slot passed (the bot was off or paused)",
                          "⏰ <b>TikTok not posted</b>")
        broken = self._binding_problem(post["run_id"])
        if broken:   # QF-114: only the review you approved posts
            return settle("failed", f"not the review you approved: {broken}", "❌ <b>TikTok not posted</b>")
        try:   # the Reel's own envelope, checked against the card (a ValueError keeps it booked: _hold_booking)
            envelope = self.publisher.build_envelope(
                post["run_id"], Path(run["master_video_path"]), Path(run["thumbnail_cover_path"]),
                Path(run["thumbnail_grid_path"]), run["script_payload"])
        except ReleaseBlocked as e:
            return settle("failed", _unprefixed(e), "❌ <b>TikTok not posted</b>")
        with self._photo_claim(post) as claimed:
            if not claimed:   # cancelled (or changed) since this pass read it: nothing sent, written or said
                return "cancelled"
            try:
                res = self.publisher.publish_tiktok(envelope, post["id"], now=now)
            except ReleaseBlocked as e:   # its caption is not what the card showed, or would be held: no retry helps
                res = {"status": "failed", "error": _unprefixed(e)}
            status = {"held": "pending", "published": "published", "unknown": "unknown"}.get(res["status"], "failed")
            _write_booking(self.db, post["id"], status, expect=PHOTO_POSTING,
                           detail=dict(post.get("detail") or {}, result=res, posted_at=now.isoformat(),
                                       **({"held": res["error"]} if status == "pending" else
                                          {"error": res["error"]} if res.get("error") else {})))
        if status == "pending":   # the vendor's limit: nothing sent, tried again at the next pass, said once
            if (post.get("detail") or {}).get("held") != res["error"]:
                _notice(self, f"⚠️ <b>TikTok not posted yet</b> for {label}: {html.escape(res['error'])}. It stays "
                              "booked and is tried again.", section="needs", key=f"post-held:{post['id']}",
                        run=post["run_id"], replace=True, buttons=details)
            return status
        links = " ".join(html.escape(str(v)) for v in (res.get("post_urls") or {}).values() if v)
        if status == "published":
            self._close_booking_item(post)
            _notice(self, f"✅ TikTok posted for {label}" + (f" {links}" if links else "")
                    + _voice_gate_off_line(self.publisher, post["run_id"], "TikTok"), section="info",
                    run=post["run_id"], key=f"went-out:{post['id']}")
        elif status == "unknown":
            _notice(self, f"⚠️ <b>Not sure the TikTok posted</b> for {label} "
                          f"({html.escape(clip_words(str(res.get('error', '')), 200))}). Not retried, to avoid a "
                          "duplicate: check TikTok, then say whether it posted.", section="needs",
                    key=f"post-failed:{post['id']}", run=post["run_id"],
                    buttons=[tiktok_settle_row(post["id"])] + details)
        else:
            _notice(self, f"❌ <b>TikTok not posted</b> for {label}: "
                          f"{html.escape(clip_words(str(res.get('error', '')), 300))}", section="needs",
                    key=f"post-failed:{post['id']}", run=post["run_id"], buttons=details)
        log.info("TikTok booking %s (%s): %s via %s.", post["id"], post["run_id"], status, TIKTOK_CHANNEL)
        return status

    def plan_fb_text_posts(self, now: datetime | None = None) -> list[int]:
        """Drafts each coming Facebook text post slot's post and puts it on its review card (src/fb_text_post.py)."""
        from src import fb_text_post
        return fb_text_post.plan_drafts(self.db, now, say=self._alert)

    def swap_fb_posts(self, now: datetime | None = None) -> list[int]:
        """Writes the posts you asked another one for on 📝 Facebook week (src/fb_text_week.py)."""
        from src import fb_text_week
        return fb_text_week.do_swaps(self.db, self._alert, now)

    def plan_fb_photo_cards(self, now: datetime | None = None) -> list[int]:
        """Drafts each coming Facebook photo card slot's card and puts it on its review card (src/fb_photo_card.py)."""
        from src import fb_photo_card
        return fb_photo_card.plan_drafts(self.db, now, say=self._alert)

    def _block_reasons(self, run_id: str, exc: Exception) -> list[str]:
        """Why the release refused, in plain words: from the release report it has just written, else its message.
        Their advice is in a held booking's words (UI-01h: it offers Make a new version, not Edit or a re-send)."""
        from src.hold_advice import BOOKED, for_surface
        from src.release import plain_block_reasons
        if str(exc).startswith("Release blocked"):
            try:
                master = Path((self.db.get_run(run_id) or {}).get("master_video_path") or "")
                from src.rehearsal import place
                report = json.loads(place(master.parent / "release_report.json").read_text(encoding="utf-8"))
                found = plain_block_reasons(report, surface=BOOKED)
                if found:
                    return found
            except (OSError, ValueError, TypeError):
                pass
        return [for_surface(str(exc).removeprefix("Release blocked: "), BOOKED)[:400]]

    def _still(self, post: dict[str, Any]) -> bool:
        """True while the booking is still as this pass read it (a Post now may have changed it meanwhile)."""
        return any(p["id"] == post["id"] for p in self.db.list_scheduled_posts((post["status"],), run_id=post["run_id"]))

    def _unknown_booking(self, post: dict[str, Any], exc: Exception) -> None:
        """The Reel's upload started and its outcome is unknown: the booking is "unknown" (this loop never posts it
        again), its carousel and TikTok are cancelled as for any Reel that did not post for sure, and the operator is
        asked once whether it posted (the pubok/pubno reconciliation; a remake is never offered)."""
        if not self._still(post):
            return
        self.db.update_scheduled_post(post["id"], "unknown", detail={"error": _error_words(exc)})
        for other in self.db.list_scheduled_posts(("pending", "waiting"), run_id=post["run_id"]):
            if other["kind"] in REEL_FOLLOWERS:   # one you cancelled since the list keeps your reason (R-C4)
                self.db.update_scheduled_post(other["id"], "cancelled", detail={"reason": "the Reel did not post"},
                                              expect=other["status"])
        from src.posting_view import where_unsure
        key = self.db.run_key(post["run_id"])
        text = (f"⚠️ <b>Publish unconfirmed</b>\n\n<b>{html.escape(self.db.run_label(post['run_id']))}</b>\n\n"
                f"The upload may have gone through ({html.escape(_error_words(exc))}). I won't retry automatically, "
                f"to avoid a duplicate post. Check {where_unsure(self.db, post['run_id'])}, then tell me:")
        # UI-01g: one Needs-you item per run's unconfirmed Reel (the same key as publish_run's), through _notice
        _notice(self, text, buttons=notifications.upload_question(key), group="needs", section="needs",
                key=notifications.UNCONFIRMED_PREFIX + post["run_id"],
                run=post["run_id"], replace=True)

    def _block_booking(self, post: dict[str, Any], exc: Exception, now: datetime) -> None:
        """Sets a booking aside: it is not posted, and trying again cannot change that (QF-110). A Reel's day is
        freed for other episodes; its carousel waits with it. Said once, with what can work."""
        if not self._still(post):
            return
        reasons = self._block_reasons(post["run_id"], exc)
        label = html.escape(self.db.run_label(post["run_id"]))
        log.warning("Booking %s (%s, %s) blocked: %s", post["id"], post["kind"], post["run_id"], "; ".join(reasons))
        if post["kind"] == "fb_gallery":   # nothing about it can be put right, so nothing is asked (rc99)
            why = "; ".join(reasons).rstrip(".")
            if _write_booking(self.db, post["id"], "expired", expect=post.get("status"), detail={
                    **(post.get("detail") or {}), "reason": why, "expired_at": now.isoformat()}):
                _notice(self, f"⌛ <b>{html.escape(self.db.run_name(post['run_id']))}</b>: its gallery did not go to "
                              f"Facebook: {html.escape(why[:300])}. Its carousel is on Instagram.", section="info",
                        key=f"gallery-booked:{post['run_id']}", run=post["run_id"], replace=True,
                        actions=self._episode_action(post["run_id"]))
            return
        if post["kind"] != "reel":
            name = {"carousel": "Carousel", "tiktok": "TikTok"}.get(post["kind"], post["kind"])
            if not _write_booking(self.db, post["id"], "failed", detail={"error": "; ".join(reasons)},
                                                 expect=post.get("status")):
                return   # QF-69: cancelled or changed since this pass read it
            _notice(self, f"❌ {name} not posted for {label}: " + html.escape("; ".join(reasons)[:300]), section="needs",
                         key=f"post-failed:{post['id']}", actions=self._episode_action(post["run_id"]))
            return
        if not _write_booking(self.db, post["id"], "blocked", expect=post.get("status"), detail={
                "reason": "; ".join(reasons), "reasons": reasons, "blocked_at": now.isoformat(), "error": str(exc)[:1000]}):
            return   # QF-69: cancelled or changed since this pass read it
        from src.posting_view import BLOCKED_NEXT, blocked_buttons
        lines = "\n".join(f"• {html.escape(r)}" for r in reasons)
        # UI-01h: the label is the item's subject (or its first line), not a title cut on the list and said again
        # whole below it
        text = f"⛔ <b>Not posted</b> · {label}\n\nIts Reel was held at its slot because:\n{lines}\n\n{BLOCKED_NEXT}"
        # UI-01g: one Needs-you item per blocked booking, under the key its earlier hold used (_hold_booking)
        _notice(self, text, buttons=blocked_buttons(self.db, post), group="needs", section="needs",
                key=f"post-held:{post['id']}", run=post["run_id"], replace=True)

    def _hold_booking(self, post: dict[str, Any], exc: Exception) -> None:
        """Keeps a booking that hit an error which may pass: it is tried again at the next pass, and the error is
        said once (again only when it changes), never every minute (QF-110)."""
        from src.fact_evidence import RecheckUnavailable
        from src.second_check import StillMissing
        said = str(exc) if isinstance(exc, post_schedule.UnreadableBooking) else _error_words(exc)   # plain words (N2)
        detail = dict(post.get("detail") or {})
        if detail.get("held") == said or not self._still(post):
            return
        if not _write_booking(self.db, post["id"], post["status"], detail={**detail, "held": said},
                                             expect=post.get("status")):
            return   # QF-69: cancelled or changed since this pass read it
        from src.posting_view import POST_NAME   # every kind's name, the fb ones included (cand14 review N2)
        name = POST_NAME.get(post["kind"], post["kind"])
        why = (f"its fact check, made before a code update, must be run again under the current rules first, and "
               f"that cannot happen now ({html.escape(said)}). It is tried again with a growing wait"
               if isinstance(exc, RecheckUnavailable) and not isinstance(exc, StillMissing) else html.escape(said))
        _notice(self, f"⚠️ <b>{name} not posted yet</b> for {html.escape(self.db.run_label(post['run_id']))}: "
                    f"{why}\n\nIt stays booked and is tried again; you'll hear again only if the error changes.", section="needs", key=f"post-held:{post['id']}",
                     run=post["run_id"], actions=self._episode_action(post["run_id"]))

    def _reschedule(self, post: Dict[str, Any], run: Dict[str, Any], now: datetime) -> None:
        with self._choosing_a_slot():
            taken = self._booked_reel_days(post["id"], run.get("topic_id") or "", post["run_id"])
            slot = self._reel_slot(post["run_id"], now, taken)
            written = _write_booking(self.db, post["id"], "pending", due_at=slot.astimezone(timezone.utc).isoformat(),
                                     expect=post.get("status"))
        if not written:
            return   # QF-69: cancelled (or changed) since this pass read it: it is never brought back
        for other in self.db.list_scheduled_posts(("pending",), run_id=post["run_id"]):
            if other["kind"] in post_schedule.TIMED_FOLLOWERS:   # its TikTok moves with it
                when = post_schedule.follower_time(other["kind"], slot).astimezone(UTC).isoformat()
                _write_booking(self.db, other["id"], "pending", due_at=when, expect=other.get("status"))
        missed = post_schedule.fmt(datetime.fromisoformat(post["due_at"]))
        label = html.escape(self.db.run_label(post["run_id"]))
        name = html.escape(self.db.run_name(post["run_id"]))
        detail = dict(post.get("detail") or {})
        held = detail.get("held")
        if held:   # held at its slot (QF-110): said with why, and once per reason, never again each day
            if detail.get("moved_said") == held:
                return
            _write_booking(self.db, post["id"], "pending", detail={**detail, "moved_said": held}, expect="pending")
            _notice(self, f"⏰ <b>Still held at its slot</b> · {name}\n\n{label} could not post at its "
                        f"{html.escape(missed)} slot: it is still held "
                        f"({html.escape(held)}). Moved to {html.escape(post_schedule.fmt(slot))}; it keeps moving to "
                        "the next free slot until it can post, and you'll hear again only if the reason changes.", section="needs", key=f"missed:{post['id']}",
                         run=post["run_id"], actions=self._episode_action(post["run_id"]))
            return
        _notice(self, f"⏰ <b>Slot missed</b> · {name}\n\nMissed the {html.escape(missed)} slot for {label} "
                    f"(the bot was off or paused). Moved to {html.escape(post_schedule.fmt(slot))}: nothing to do.",
                section="info", group="info", ring=notifications.LOUD, key=f"slot-moved:{post['id']}",
                run=post["run_id"], replace=True, actions=self._episode_action(post["run_id"]))
        notifications.resolve(self.db, f"missed:{post['id']}")   # "still held": it is not any more

    CAROUSEL_CAPTION_MAX = 2200  # Instagram's caption and comment limit

    def _carousel_request(self, run_id: str, payload: dict[str, Any], slides: list[str],
                          fix: dict[str, Any] | None = None) -> tuple[str, str]:
        """(caption, first comment) the carousel posts: its caption as the run's review card showed it (the
        hashtags from the topic's list; publishable.carousel_post_base raises ValueError when the card showed
        another), then the photo credits (_carousel_post). QF-43.

        QF-126: every credit a licence asks for is in the caption, or the carousel is not posted
        (CarouselCreditHold). A shown photo is credited from its own record (credits.json beside it); one whose
        record cannot be read (the file missing or damaged, a derived copy's lineage file gone) from the run's
        ledger, where its record decides. When neither says what that photo asks, the carousel is held: the credits
        of the run's other photos do not credit it (a carousel may show a photo its Reel did not use, which the
        ledger then does not hold). When a slide has no record of what it shows, the caption credits every photo of
        the run (_ledger_credited_carousel) or the carousel is held.

        QF-126b: photo credits whose one-photo lines do not fit are written one line a licence (every photo with its
        five parts: credits.with_compact_photo_lines), and a caption that holds them so carries them.

        rc102: slides whose words you corrected after the approval go out with the caption of that correction, which
        you approved with them (src/slide_fix.py). `fix`: the correction, before you have (its check)."""
        from src.carousel_lazy import run_folder
        from src import publishable, slide_fix
        fix = fix or slide_fix.of_slides(self.db, self.db.get_run(run_id) or {}, slides)
        payload = slide_fix.words(payload, fix)
        _, final = publishable.carousel_post_base(payload, self.db, run_id,
                                                  (self.db.get_run(run_id) or {}).get("topic_id", ""))
        # A first comment is posted after the carousel and its failure does not fail the post
        # (publisher.publish_photos), so a credit moved there could be lost with the carousel already public; lines
        # that fit neither the caption nor the comment were left out with a log line only.
        from src.credits import (
            _credit_subject,
            asset_attribution,
            credit_present,
            incomplete_credit,
            is_share_alike,
            ledger_photo_credits,
            with_compact_photo_lines,
            with_page_ids,
            withdrawn_credit,
        )
        from src.multi_format import (
            CAROUSEL_ADAPTED,
            CAROUSEL_SHARE_ALIKE,
            carousel_credits,
            photo_credit,
            slide_photos,
        )
        shown = self._carousel_slides(slides)
        slide_lines, readable = carousel_credits(shown)
        entries: list[dict[str, Any]] = []
        from_ledger: list[dict[str, Any]] = []
        unread, ledger, withdrawn = 0, None, []
        for photo in dict.fromkeys(photo for slide in shown for photo in slide_photos(slide)):
            # QF-65e: a credit withdrawn since render is not credited from the ledger's older record: held
            why = withdrawn_credit(photo)
            if why:
                withdrawn.append(why)
                continue
            entry = photo_credit(photo)
            if entry:
                entries.append(entry)
                continue
            # Review of QF-126, round 2: a photo without a readable entry was skipped, and the carousel went out
            # without its credit. The run's ledger recorded the photo when the Reel was made: its record decides.
            if ledger is None:
                ledger = self._run_ledger(run_folder(shown[0])) or {}
            try:
                found = ledger_photo_credits(ledger, photo) if ledger else None
            except (TypeError, AttributeError, ValueError):
                found = None
            if found is None:
                unread += 1
            else:
                from_ledger += found
        restore = CarouselCreditHold.RESTORE
        if withdrawn:
            raise CarouselCreditHold(f"the credit of {len(withdrawn)} of its photos was withdrawn after the video was "
                                     f"made, so it may not be shown ({'; '.join(withdrawn)})", redraw=restore)
        if unread:
            # The run's other credits are no credit for this photo, so the caption is not filled from them: held.
            ledger_file = run_folder(shown[0]) / "provenance.json"
            state = ("is missing" if not ledger_file.is_file()
                     else "could not be read" if self._run_ledger(ledger_file.parent) is None
                     else f"does not hold {'that photo' if unread == 1 else 'those photos'} with a licence")
            raise CarouselCreditHold(
                f"the credit record of {unread} of its photos (credits.json beside the photo) cannot be read, and "
                f"the episode's provenance record {state}, so nothing says what credit "
                f"{'its licence asks' if unread == 1 else 'their licences ask'}", redraw=restore)
        for entry in entries + from_ledger:
            item = {"kind": "image", "line": asset_attribution(entry), "record": entry}
            lacking = incomplete_credit(item, regenerate=False) if item["line"] else ""
            if lacking:
                raise CarouselCreditHold(f"the credit of a photo it shows ({_credit_subject(item)}) lacks {lacking}, "
                                         "which its licence asks for", redraw=restore)
        if from_ledger:
            notices = (CAROUSEL_SHARE_ALIKE, CAROUSEL_ADAPTED)
            photo_lines = [ln for ln in slide_lines if ln not in notices]
            photo_lines += [ln for ln in dict.fromkeys(asset_attribution(r) for r in from_ledger)
                            if ln and ln not in photo_lines]
            share_alike = CAROUSEL_SHARE_ALIKE in slide_lines or any(
                is_share_alike(r.get("license") or "") for r in from_ledger)
            slide_lines = (([CAROUSEL_SHARE_ALIKE] if share_alike else []) + photo_lines
                           + ([CAROUSEL_ADAPTED] if photo_lines else []))
        caption, comment = self._carousel_post(payload, slides, hashtags=final, credits=(slide_lines, readable))
        # QF-126b: one-photo lines that do not fit are written in the compact form (one line a licence, each photo
        # with its five parts), with the page ids the run's folder records; never a lookup at posting time.
        records = with_page_ids(entries + from_ledger, run_folder(shown[0])) if shown else []
        if comment and readable:
            compacted = with_compact_photo_lines(slide_lines, records)
            if compacted != slide_lines:
                slide_lines = compacted
                caption, comment = self._carousel_post(payload, slides, hashtags=final,
                                                       credits=(slide_lines, readable))
        if shown and not readable:
            caption, comment = self._ledger_credited_carousel(caption, comment, shown)
        have = {ln.strip() for ln in caption.splitlines()}
        by_line = {asset_attribution(r): r for r in records}
        # a photo's line is in the caption as written, or as a compact line with the same five parts (credit_present)
        outside = [ln for ln in slide_lines if ln.strip() not in have
                   and not (ln in by_line and credit_present(by_line[ln], caption))]
        outside += [ln for ln in comment.splitlines() if ln.strip() and ln not in outside and ln.strip() not in have]
        if outside:
            # Review of QF-126, round 2: this carousel's review is approved and its Reel posted, so its caption
            # cannot be edited any more, and a redraw shows the same photos: nothing makes these credits fit.
            raise CarouselCreditHold(
                f"{len(outside)} credit line(s) of its photos ({len(chr(10).join(outside)):,} characters) do not fit "
                f"its caption ({len(caption):,} of {self.CAROUSEL_CAPTION_MAX:,} characters used). A credit its "
                "licence asks for is never shortened, left out or moved to a comment, and the caption was approved "
                "with its review and cannot be changed now", final=True)
        approved = publishable.approved_carousel(self.db, run_id)
        if approved and fix and fix.get("copy"):
            approved = {p: fix["copy"].get(f"carousel.{p}") or text for p, text in approved.items()}
        if approved:
            # Lander ruling r5: each platform posts the caption its approved card showed, with the same credit lines
            # after it; never this release's rebuild of the text (publisher.ApprovedCaptions)
            from src.publisher import ApprovedCaptions
            # the credit lines are those of the caption made above that its base does not hold (as _carousel_post or
            # _ledger_credited_carousel placed them), added to each approved text it lacks them in (review F2)
            base_lines = {ln.strip() for ln in publishable.carousel_base(payload, final).splitlines()}
            credit_lines = [ln for ln in caption.splitlines() if ln.strip() and ln.strip() not in base_lines]
            by_platform = {}
            for name, text in approved.items():
                have = {ln.strip() for ln in text.splitlines()}
                missing = list(dict.fromkeys(ln for ln in credit_lines if ln.strip() not in have))
                sent = text.rstrip() + "\n\n" + "\n".join(missing) if missing else text
                have = {ln.strip() for ln in sent.splitlines()}
                # the text sent is checked as the caption above was: every credit line in it, within the limit
                lacking = [ln for ln in slide_lines if ln.strip() not in have
                           and not (ln in by_line and credit_present(by_line[ln], sent))]
                if lacking or len(sent) > self.CAROUSEL_CAPTION_MAX:
                    why = (f"still lacks {len(lacking)} credit line(s) of its photos" if lacking else
                           f"is {len(sent):,} characters, over the {self.CAROUSEL_CAPTION_MAX:,} a caption holds")
                    raise CarouselCreditHold(
                        f"its {name.title()} caption as approved, with the credits of its photos added, {why}. A "
                        "credit its licence asks for is never shortened, left out or moved to a comment, and the "
                        "caption was approved with its review and cannot be changed now", final=True)
                by_platform[name] = sent
            caption = (self._short_carousel(run_id, shown, slide_lines, records, fix) if readable else None) \
                or ApprovedCaptions(by_platform.get("instagram", caption), by_platform)
        return caption, comment

    def _short_carousel(self, run_id: str, shown: list[Path], slide_lines: list[str],
                        records: list[dict[str, Any]], fix: dict[str, Any] | None = None) -> Any:
        """The carousel's approved short captions (rc91, publishable.short_copy) with the one credit line of the photos
        its own slides show, or None: the full captions, already checked, are posted. The credits page is read now and
        must hold each of those photos whole."""
        from src.carousel_lazy import run_folder
        from src import credits_page, publishable, short_caption
        from src.credits import asset_attribution, credit_carried
        from src.multi_format import CAROUSEL_SHARE_ALIKE
        from src.publisher import ApprovedCaptions
        record = publishable.load_record(self.db, run_id)
        now = publishable.short_copy_now(record, run_id, run_folder(shown[0]))
        base = (((record or {}).get(publishable.SHORT_COPY) or {}).get("copy") or {}) if now.copy else {}
        if base and fix and fix.get("copy"):   # rc102: a corrected caption has short forms of its own, or none
            base = fix.get("short") or {}
        if "carousel.instagram" not in base or "carousel.facebook" not in base:
            if now.why:
                log.info("The carousel of %s is posted with its full credits: %s.", run_id, now.why)
            return None
        items = [{"kind": "image", "line": asset_attribution(r), "record": r} for r in records if asset_attribution(r)]
        items += [{"kind": "share_alike", "line": "", "record": None}] if CAROUSEL_SHARE_ALIKE in slide_lines else []
        ours = short_caption.OUR_EDIT if record[publishable.SHORT_COPY].get(publishable.OUR_EDIT_SAID) else ""
        credit, address = short_caption.credit_of(items, ours), now.on_page.address
        try:
            page = credits_page.live(address, run_id) if items else now.on_page.page
        except credits_page.PageProblem as e:
            log.info("The carousel of %s is posted with its full credits: %s.", run_id, e)
            return None
        said = credits_page.printed(address)
        for extra in range(credit.optional, -1, -1):   # as many of the names as fit; those that must stand always do
            texts = {p: "\n\n".join(t for t in (base[f"carousel.{p}"], credit.line(extra, said)) if t)
                     for p in ("instagram", "facebook")}
            if all(short_caption.count(t) <= short_caption.limit_of(p) for p, t in texts.items()):
                break
        if texts["instagram"] == texts["facebook"]:   # no credit line to tell them apart: never one text twice
            return None
        on_page = short_caption.OnPage(page, credit, address)
        if not all(credit_carried(item, text, on_page) for item in items for text in texts.values()):
            log.info("The carousel of %s is posted with its full credits: its credits page does not hold every photo "
                     "of its slides.", run_id)
            return None
        return ApprovedCaptions(texts["instagram"], texts)

    # ------------------------------------------------------------ the public credits page (rc91, src/credits_page.py)
    CREDITS_PAGE_WAIT = 180            # seconds a post made at once waits for the page it just published
    CREDITS_PAGE_AGAIN = 30 * 60       # a page that is not live is published again after this long, a few times
    CREDITS_PAGE_TRIES = 6
    _credits_page_failed = ""          # why the last publishing failed, in plain words; "" when it did not

    def _publish_credits_page(self, run_id: str, wait: float = 0) -> bool:
        """Publishes an approved run's credits page and says whether it is live and complete (asked for `wait` seconds).
        Whatever goes wrong is logged and costs nothing: the post then carries its full credits."""
        from src import credits_page, publishable
        self._credits_page_failed = ""
        try:
            if not credits_page.enabled() or self.db.get_setting("run_mode:" + run_id) == "dry_run":
                return False
            record, run = publishable.shown_record(self.db, run_id), self.db.get_run(run_id) or {}
            if not (record.get(publishable.SHORT_COPY) or {}).get("copy") or not run.get("master_video_path"):
                return False
            slugs = credits_page.publish_pages([credits_page.update_for(self.db, run)])
            log.info("Credits page of %s written: %s.", run_id, ", ".join(slugs))
            if not config.CREDITS_PAGE_GIT_REMOTE:   # nothing was published, so nothing new comes live by waiting
                wait = 0
            run_dir, until = Path(run["master_video_path"]).parent, time.monotonic() + wait
            while True:
                if publishable.short_copy_now(record, run_id, run_dir).copy:
                    return True
                if time.monotonic() >= until:
                    return False
                time.sleep(credits_page.FAILED_SECONDS / 2)
                credits_page.forget(str(record[publishable.SHORT_COPY].get("address")))
        except Exception as e:  # noqa: BLE001 - an approval and a post never fail for the page
            log.warning("The credits page of %s could not be published: %s", run_id, e)
            self._credits_page_failed = str(e) if isinstance(e, credits_page.PageProblem) else type(e).__name__
            return False

    def follow_credits(self, now: datetime | None = None) -> None:
        """The daemon's pass every few minutes: the page of each booked run is live and complete, or published again."""
        from src import credits_page, publishable
        if not credits_page.enabled() or self._posting_held():
            return
        at = (now or datetime.now(UTC)).timestamp()
        booked = {p["run_id"] for p in self.db.list_scheduled_posts(("pending", "waiting"))
                  if p["kind"] in ("reel", "carousel")}
        for run_id in sorted(booked):
            record, run = publishable.shown_record(self.db, run_id), self.db.get_run(run_id) or {}
            if not (record.get(publishable.SHORT_COPY) or {}).get("copy") or not run.get("master_video_path"):
                continue
            key, item = f"credits-page:{run_id}", f"credits-page:{run_id}"
            state = json.loads(self.db.get_setting(key) or "{}")
            found = publishable.short_copy_now(record, run_id, Path(run["master_video_path"]).parent)
            if found.copy:
                if state.pop("said", None):
                    notifications.close_key(self.db, item)
                    self.db.set_setting(key, json.dumps(state))
                continue
            if (at - float(state.get("at") or 0) < self.CREDITS_PAGE_AGAIN
                    or state.get("tries", 0) >= self.CREDITS_PAGE_TRIES):
                continue
            state.update(at=at, tries=int(state.get("tries") or 0) + 1)
            live = self._publish_credits_page(run_id)
            if not live and state["tries"] > 2 and not state.get("said"):
                state["said"] = True
                _notice(self, f"⚠️ <b>Credits page not live</b> for {html.escape(self.db.run_label(run_id))}: "
                        f"{html.escape((self._credits_page_failed or found.why)[:300])}\n\nIts posts go out with "
                        "their full credits until the page is live; nothing is held. It is tried again by itself.",
                        section="info", key=item, run=run_id,
                        actions=self._episode_action(run_id))
            self.db.set_setting(key, json.dumps(state))

    @staticmethod
    def _reel_credits_line(envelope: dict[str, Any]) -> str:
        """What the Reel's receipt says when a run with short captions went out with its full credits: why (rc91)."""
        form = envelope.get("credits") or {}
        return (f"◽ Posted with the full credits: {html.escape(form['why'])}"
                if form.get("form") == "full" and form.get("why") else "")

    @staticmethod
    def _run_ledger(run_dir: Path) -> dict[str, Any] | None:
        """A run folder's provenance ledger, None when it is missing or cannot be read."""
        try:
            data = json.loads((Path(run_dir) / "provenance.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _ledger_credited_carousel(self, caption: str, comment: str, shown: list[Path]) -> tuple[str, str]:
        """(caption, "") for a carousel with a slide that has no record (drawn before slide records were kept), which
        cannot say whose photo it shows: the caption credits every photo of its run, from the run's ledger
        (credits.required_credits: a superset of what the slides show), with the slides' own share-alike and
        adapted notices, in place of the Reel caption's summary line it borrowed ("Images via ...: name (licence)":
        no title, no link). Raises CarouselCreditHold when the ledger is missing or cannot be read, a credit is
        incomplete, or the credits do not fit the caption (review of QF-126, round 1; ruled 2026-11-14: never posted
        without). What can be done about it is said by the caller (_post_photos: a redraw, whose new slides keep
        records, when the run has a plan to draw from).

        A run folder with no ledger file is held whatever its copy says (review of QF-126, round 2, and its
        ruling 1): the copy's own credit lines are never taken as the whole set, and a copy without one cannot
        show that no credit is asked."""
        from src.carousel_lazy import run_folder
        from src.credits import (
            _credit_subject,
            compact_credit_works,
            incomplete_credit,
            recorded_photos,
            required_credits,
            split_attribution,
            with_compact_photo_lines,
            withdrawn_credit,
        )
        from src.multi_format import CAROUSEL_ADAPTED, CAROUSEL_SHARE_ALIKE
        run_dir = run_folder(shown[0])
        why = "its slides were drawn before slide records were kept, so it must credit every photo of its episode"
        if not (run_dir / "provenance.json").is_file():
            raise CarouselCreditHold(f"{why}, and the episode's provenance record is missing")
        try:
            asked = required_credits(json.loads((run_dir / "provenance.json").read_text(encoding="utf-8")), run_dir)
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as e:
            raise CarouselCreditHold(f"{why}, and the episode's provenance record could not be read "
                                     f"({type(e).__name__})") from e
        photos = [item for item in asked if item["kind"] == "image"]
        withdrawn = [why for item in photos for photo in recorded_photos(item.get("record"))
                     for why in [withdrawn_credit(photo)] if why]
        if withdrawn:   # QF-65e: a photo of the episode whose credit was withdrawn after render
            raise CarouselCreditHold(f"{why}, and the credit of one was withdrawn after the video was made "
                                     f"({'; '.join(dict.fromkeys(withdrawn))})")
        for item in photos:
            lacking = incomplete_credit(item, regenerate=False)
            if lacking:
                raise CarouselCreditHold(f"{why}, and the credit of one lacks {lacking} ({_credit_subject(item)})")
        if not photos:   # nothing in the episode asks for a photo credit
            return caption, comment
        body, held = split_attribution(caption)
        held += [ln for ln in comment.splitlines() if ln.strip()]
        notices = (CAROUSEL_SHARE_ALIKE, CAROUSEL_ADAPTED)
        lines = ([CAROUSEL_SHARE_ALIKE] if any(i["kind"] == "share_alike" for i in asked) or CAROUSEL_SHARE_ALIKE in held
                 else []) + [item["line"] for item in photos]
        lines += [ln for ln in held if ln not in notices and not ln.startswith(beat_images.CREDIT_PREFIXES)
                  and not compact_credit_works(ln)]   # a compact line is the pipeline's own, written again below
        lines = list(dict.fromkeys(ln.strip() for ln in lines)) + [CAROUSEL_ADAPTED]
        credited = body.rstrip() + chr(10) * 2 + chr(10).join(lines)
        if len(credited) > self.CAROUSEL_CAPTION_MAX:   # QF-126b: the same credits, one line a licence
            compacted = with_compact_photo_lines(lines, [item["record"] for item in photos])
            credited = min(credited, body.rstrip() + chr(10) * 2 + chr(10).join(compacted), key=len)
        if len(credited) > self.CAROUSEL_CAPTION_MAX:
            raise CarouselCreditHold(
                f"{why} ({len(photos)} photo credit line(s)), and with them its caption is {len(credited):,} "
                f"characters, over the {self.CAROUSEL_CAPTION_MAX:,} a caption takes")
        return credited, ""

    @staticmethod
    def _carousel_slides(slides: list[str] | None) -> list[Path]:
        """The slides whose photos a carousel's one caption credits: Instagram's and, when the run made one,
        Facebook's copy (a carousel packaged before rc68 matched its photos apart)."""
        slides = [Path(s) for s in slides or []]
        if slides and (slides[0].parent.parent / "carousel_fb").is_dir():
            slides += sorted((slides[0].parent.parent / "carousel_fb").glob("carousel_slide_*.jpg"))
        return slides

    @staticmethod
    def _carousel_post(payload: Dict[str, Any], slides: Optional[List[str]] = None,
                       hashtags: list[str] | None = None,
                       credits: tuple[list[str], bool] | None = None) -> Tuple[str, str]:
        """(caption, first comment) for a carousel. The caption is the carousel's own text (Meta and Upload-Post
        flag duplicate captions; older scripts without one fall back to the Reel caption), with no hashtag outside
        `hashtags` when given (publishable.carousel_base: the topic's list, as the review card shows), then a credit line
        for every photo the slides show whose licence asks for one (credits.asset_attribution, read from each
        slide's record): the Reel caption's first credit line covered neither every photo nor only these
        (platform audit, 2026-10-28). Credits that would take the caption over Instagram's 2,200 characters go
        in the first comment instead. A slide without a record (drawn before records were kept) adds the Reel
        caption's summary credit line, as before. `credits`: the slides' credit lines and whether every one could
        be read, when the caller has them (_carousel_request, which also reads the run's ledger: QF-126)."""
        from src.multi_format import carousel_credits
        if hashtags is not None:
            from src.publishable import carousel_base
            base = carousel_base(payload, hashtags)
        else:
            base = (payload.get("carousel_caption") or "").strip() or payload.get("caption", "")
        slides = PipelineCoordinator._carousel_slides(slides)   # one caption goes to both platforms
        lines, readable = credits if credits is not None else carousel_credits(slides)
        if not readable:  # some slide has no record: the Reel caption's summary line covers what it showed
            from src.credits import CREDIT_ADAPTED
            from src.multi_format import CAROUSEL_ADAPTED
            borrowed = [ln.replace(CREDIT_ADAPTED, "") for ln in payload.get("caption", "").splitlines()
                        if ln.startswith(beat_images.CREDIT_PREFIXES)][:1]
            lines = [ln for ln in lines if ln != CAROUSEL_ADAPTED] + borrowed + ([CAROUSEL_ADAPTED] if borrowed or lines else [])
        have = {ln.strip() for ln in base.splitlines()}
        missing = [ln for ln in lines if ln.strip() not in have]
        if not missing:
            return base, ""
        limit = PipelineCoordinator.CAROUSEL_CAPTION_MAX
        block = "\n".join(missing)
        if len(base.rstrip()) + 2 + len(block) <= limit:
            return base.rstrip() + "\n\n" + block, ""
        comment, left = [], []
        for ln in missing:
            (comment if len("\n".join(comment + [ln])) <= limit else left).append(ln)
        if left:
            log.warning("Carousel credits do not fit the caption or its first comment; %d line(s) left out: %s",
                        len(left), "; ".join(left)[:300])
        return base, "\n".join(comment)

    def _post_photos(self, post: Dict[str, Any], run: Dict[str, Any], kind: str,
                     platforms: list[str] | None = None) -> str:
        """Posts a due carousel booking. `platforms`: the only platforms a carousel goes to at this slot
        (_post_carousel_if_due, on a day that is not a Facebook carousel day: Instagram); None for all, as before.
        A narrowed carousel makes no request for the others, and its booking records the platforms it was for
        (posting_view.SENT_TO) from its claim on, so no screen, notice or retry ever counts Facebook as owed."""
        files = [f for f in post["files"] if Path(f).exists()]
        name = {"carousel": "Carousel"}.get(kind, kind)
        if not files:
            if _write_booking(self.db, post["id"], "failed", detail={"error": "image files are missing"},
                              expect=post.get("status")):
                # QF-196: one incident linked to its booking (it failed with zero notices); a Retry would find no
                # file either, so its episode's Posting page is the way on (Cancel booking, Rebook)
                _notice(self, f"❌ <b>{name} not posted</b> for {html.escape(self.db.run_label(post['run_id']))}: "
                              "its booked image files are missing. Nothing was posted.", section="needs",
                        key=f"post-failed:{post['id']}", run=post["run_id"], replace=True,
                        actions=self._episode_action(post["run_id"]))
            return "failed"
        broken = self._binding_problem(post["run_id"])
        if broken:   # QF-114: only the review you approved posts; a retry would find the same change
            if not _write_booking(self.db, post["id"], "failed", expect=post.get("status"),   # QF-69: compare-and-set
                                  detail={"error": f"not the review you approved: {broken}", "binding": True}):
                return "failed"   # cancelled (or changed) since this pass read it: nothing written or said
            # after its Reel posted (they follow it): nothing here can make them match the review (TG G1 3d)
            _notice(self, f"❌ <b>{name} not posted</b> for {html.escape(self.db.run_label(post['run_id']))}: "
                    + _held_words(broken, live=True, any_reason=True, nothing_posted=True),
                    section="needs", key=f"post-failed:{post['id']}", run=post["run_id"], replace=True,
                    buttons=[[{"text": "📋 Details", "callback_data": f"cpost:{self.db.run_key(post['run_id'])}"}]])
            return "failed"
        from src.release import ReleaseBlocked
        try:
            caption, comment = self._carousel_request(post["run_id"], run["script_payload"], files)
        except CarouselCreditHold as e:   # QF-126: never posted without its credits
            # A redraw is offered when one can be made and can help: it gives the slides records, so the caption
            # then credits only the photos they show (or reads a credit record that was restored). A run drawn
            # before carousels were planned (QF-81) has nothing to redraw from, and the Redraw button would only
            # answer that: said here instead, as a carousel that will not post. Credits that are incomplete or do
            # not fit beside the slides' own records (e.final) are the same after any redraw, and the caption was
            # approved with its review: that carousel will not post either, and no button says otherwise.
            from src import carousel_lazy
            no_plan = None if e.final else carousel_lazy.plan_problem(carousel_lazy.run_folder(files[0]))
            if e.final:
                self._hold_carousel(post, e, final=True)
            elif no_plan:
                self._hold_carousel(post, CarouselCreditHold(f"{e}. It cannot be redrawn: {no_plan}"), final=True)
            else:
                self._hold_carousel(post, CarouselCreditHold(f"{e}. {e.redraw}"))
            return "failed"
        except ReleaseBlocked as e:   # a deterministic refusal (review REL-BAIT F1): held, no Retry (it would repeat)
            self._hold_carousel(post, e, final=True)
            return "failed"
        except ValueError as e:   # its caption is not the one the review card showed (QF-43)
            if not _write_booking(self.db, post["id"], "failed", detail={"error": str(e)}, expect=post.get("status")):
                return "failed"   # QF-69: cancelled (or changed) since this pass read it: nothing written or said
            # a preparation failure: a Retry meets the same caption, so its episode's page, never Retry (QF-196)
            _notice(self, f"❌ Carousel not posted for {html.escape(self.db.run_label(post['run_id']))}: "
                        + html.escape(str(e)[:300]), section="needs", key=f"post-failed:{post['id']}",
                         actions=self._episode_action(post["run_id"]))
            return "failed"
        from src.posting_view import INSTAGRAM_ONLY, SENT_TO
        sent_to = {SENT_TO: platforms} if platforms else {}
        if sent_to:   # on its booking from the claim on: an upload that never answers is still known as narrowed
            post = {**post, "detail": {**(post.get("detail") or {}), **sent_to}}
        with self._photo_claim(post) as claimed:
            if not claimed:   # QF-69b: cancelled (or changed) since this pass read it: nothing uploaded, written or said
                log.info("Booking %s (%s, %s) not posted: cancelled or changed since it was read.", post["id"], kind,
                         post["run_id"])
                return "cancelled"
            if sent_to:   # before the request: no stop after it can leave a row for the copy that is not sent
                self._release_unsent_rows(post)
            res = self.publisher.publish_photos(post["run_id"], run["topic_id"], kind, files, caption=caption,
                                                **({"first_comment": comment} if comment else {}),
                                                **({"platforms": platforms} if platforms else {}))
            _write_booking(self.db, post["id"], res["status"], detail={**res, **sent_to} if sent_to else res,
                           expect=PHOTO_POSTING)
        label = html.escape(self.db.run_label(post["run_id"]))
        held = "; ".join((res.get("held_platforms") or {}).values())   # QF-65a: AI media never posted unlabelled
        # said with its outcome: it was for Instagram only, and why (nothing is said of Facebook as failed or owed)
        only = ""
        if sent_to:
            from src.posting_view import instagram_why
            only = f" {INSTAGRAM_ONLY}: {instagram_why(self.db, datetime.now(UTC), 'today')}."
            if res["status"] == "published":
                only += self._gallery_words(post)
        if res["status"] == "published":
            self._close_booking_item(post)   # QF-73b: a spacing or no-slot notice it had is answered
            _notice(self, f"✅ {name} posted for {label}" + (f" (with the AI label; {html.escape(held[:300])})" if held else "")
                    + ("." + only if only else ""), section="info", key=f"went-out:{post['id']}")
        elif res["status"] == "unknown":
            from src.posting_view import unknown_answer
            where, answer = unknown_answer({**post, "status": "unknown", "detail": {**res, **sent_to}}, self.db)
            _notice(self, f"⚠️ <b>Not sure the {name.lower()} posted</b> for {label} "
                        f"({html.escape(str(res.get('error', ''))[:200])}). Not retried, to avoid a duplicate. "
                        f"{'Check ' + where if answer else 'Look at ' + where}." + only, section="needs",
                         key=f"post-failed:{post['id']}",
                         actions=answer + self._episode_action(post["run_id"]) if answer else
                         self._photo_failure_actions(post, res))
        else:
            _notice(self, f"❌ {name} not posted for {label}: {html.escape(str(res.get('error', ''))[:300])}"
                    + ("." + only if only else ""), section="needs",
                         key=f"post-failed:{post['id']}", actions=self._photo_failure_actions(post, res))
        return res["status"]

    def _gallery_words(self, post: dict[str, Any]) -> str:
        """Books the Facebook gallery of a carousel that has just gone to Instagram alone, and says when it goes out;
        nothing while it is not booked."""
        from src import fb_gallery
        now = datetime.now(UTC)
        try:
            fb_gallery.arrange(self, now, quiet=post["run_id"])
            slot = next((post_schedule._parse(p["due_at"]) for p in self.db.list_scheduled_posts(
                ("pending",), run_id=post["run_id"]) if p["kind"] == fb_gallery.KIND), None)
        except Exception:   # noqa: BLE001 - the next pass books it
            log.exception("The Facebook gallery of %s could not be booked now.", post["run_id"])
            return ""
        return f" Its gallery goes to Facebook {html.escape(post_schedule.fmt(slot))}." if slot else ""

    def _photo_failure_actions(self, post: dict[str, Any], res: dict[str, Any]) -> list[dict[str, str]]:
        """A failed carousel booking's way on (QF-196): Retry only for a recorded failed platform and part
        (retry_post re-sends exactly that; with none recorded it refused and made zero provider calls); a missing
        account opens Accounts; anything else its episode's Posting page, which shows the cause."""
        from src.posting_view import photo_failed_platforms
        if photo_failed_platforms(res):
            return [{"text": "🔁 Retry", "callback_data": f"retrypostask:{post['id']}"}]
        if "not configured" in str(res.get("error") or "").lower():
            return [{"text": "🔗 Accounts", "callback_data": "caccounts:"}] + self._episode_action(post["run_id"])
        return self._episode_action(post["run_id"])

    def _spacing_holds(self, post: dict[str, Any], run: dict[str, Any], slot: datetime) -> bool:
        """QF-73: whether sensitive-topic spacing keeps this ready carousel from its slot. Its booking records why
        (detail "waiting_for": "spacing", "spacing": the reason) and keeps it: a carousel spacing held back that then
        loses its spaced slot to another carousel still waited for spacing (posting_view.carousel_outlook). Post
        anyway (post_carousel_anyway) sets spacing aside for this carousel."""
        detail = post.get("detail") or {}
        if detail.get("spacing_override") or (post_schedule.own_at(post) and detail.get(post_schedule.AGAINST_RULE)):
            return False
        problem = self.db.topic_problem(run["topic_id"], slot, run_id=post["run_id"], spacing_only=True)
        self._record_spacing(post, slot, problem)
        return bool(problem)

    def _record_spacing(self, post: dict[str, Any], slot: datetime, problem: str) -> None:
        """Keeps on a waiting carousel's booking why spacing refused it at `slot` (_spacing_holds; the slot loop,
        from the carousel plan's own refusals: QF-73b)."""
        detail = dict(post.get("detail") or {})
        if problem and (detail.get("waiting_for"), detail.get("spacing")) != ("spacing", problem):
            detail.update(waiting_for="spacing", spacing=problem, spacing_at=slot.isoformat())
            _write_booking(self.db, post["id"], "waiting", detail=detail, expect=post.get("status"))
            post["detail"] = detail

    def _booking_item_open(self, post: dict[str, Any]) -> bool:
        """Whether the clean chat still shows this booking's Needs-you item (UI-01g): only then is its notice
        brought up to date. The earlier chat (switch off) has no items: its notice is sent once, as before."""
        if not config.TELEGRAM_CLEAN_CHAT:
            return False
        try:
            return notifications.has_open(self.db, f"post-failed:{post['id']}")
        except (sqlite3.Error, OSError) as e:  # the database could not be read: not known, the notice is left as it is
            log.warning("Could not read the notice of booking %s: %s", post["id"], e)
            return False

    def _withdraw_booking_notice(self, post: dict[str, Any]) -> None:
        """UI-01g: a waiting carousel's "no slot before its deadline" notice is withdrawn once the carousel plan gives
        it a slot again (the carousel that took its slot was cancelled, posted elsewhere or expired). Its item said
        it has no slot, who takes it and that it expires if nothing is done, and offered Let it expire: none of that
        is so any more, so the item is closed as resolved, and what the booking keeps of the notice (that it was
        raised, what it offered) is cleared: if the slot is lost again, the notice is raised again, as new. Only a
        waiting booking comes here (the same key carries a held carousel's notice, whose booking is "failed"). The
        earlier chat (switch off) has no item to withdraw and its notice is said once, as before: nothing changes."""
        detail = dict(post.get("detail") or {})
        said = [k for k in ("plan_alert", "slot_alert", "spacing_alert", "notice_offer") if k in detail]
        if not said or not config.TELEGRAM_CLEAN_CHAT:
            return
        try:
            notifications.close_key(self.db, f"post-failed:{post['id']}")
        except (sqlite3.Error, OSError) as e:  # not closed: the booking still says it was raised; the next pass tries again
            log.warning("Could not withdraw the notice of booking %s: %s", post["id"], e)
            return
        for k in said:
            detail.pop(k)
        _write_booking(self.db, post["id"], "waiting", detail=detail, expect=post.get("status"))
        post["detail"] = detail

    def _expire_held_carousels(self, now: datetime) -> None:
        """UI-01g: a carousel held at its slot (QF-81) with no carousel slot left in its window can no longer be
        redrawn into a slot: its booking expires (the rule redraw_carousel applies on a tap), at the first pass of
        the posting loop after its last slot, and its item, while it is still open, is written again in place with
        what happened and without the Redraw: it said "Redraw it ...; it then posts in the next carousel slot",
        which had stopped being true. The last slot can come before the window's end (and the hold itself can be at
        that last slot), so the item says that no slot is left and until when the window runs, never that the
        window "ended". While a slot is left nothing changes. A hold that already says "This carousel will not
        post" (binding, final) is left as it is. Clean chat only: with the switch off the earlier chat's message
        and its booking stay exactly as before."""
        if not config.TELEGRAM_CLEAN_CHAT:
            return
        for post in self.db.list_scheduled_posts(("failed",)):
            detail = post.get("detail") or {}
            if post["kind"] != "carousel" or not detail.get("held") or detail.get("binding") or detail.get("final"):
                continue
            reel_at = post_schedule.carousel_reel(self.db, post)[1]
            if post_schedule.first_carousel_slot(reel_at, now=now, slots=cadence.carousel_slots(self.db)):
                continue
            ended = post_schedule.carousel_deadline(reel_at)
            open_ = self._booking_item_open(post)
            # LAND-32 port 2: a credit hold (QF-126) stored its reason with what a Redraw does about it. This carousel
            # will not post and nothing offers a Redraw any more, so its reason is kept without that advice (the
            # item and Details' note both say it so).
            why = self._held_reason(detail)
            from src import slide_fix
            if slide_fix.is_held(post):   # rc102: it was never drawn into a slot: it waited for your answer
                slide_fix.expire(self, post, now, ended)
                continue
            _write_booking(self.db, post["id"], "expired", detail={
                **detail, "reason": "held at its slot, and no carousel slot was left in its window",
                **({"error": f"held at its slot: {why}"} if why else {}),
                "window_end": ended.isoformat(), "expired_at": now.isoformat()}, expect=post.get("status"))   # Posting says why (round 3)
            log.info("Carousel %s of %s expired: held at its slot, no carousel slot left in its window.",
                     post["id"], post["run_id"])
            if not open_:   # dismissed: it is not brought back
                continue
            label = html.escape(self.db.run_label(post["run_id"]))
            until = html.escape(post_schedule.fmt(ended))

            def item(said: str, label: str = label, until: str = until) -> str:
                return (f"❌ <b>Carousel not posted</b> for {label}: it was held at its slot"
                        + (f" ({html.escape(said)})" if said else "")
                        + f", and no carousel slot is left in its window (until {until})." + chr(10) * 2
                        + "This carousel will not post. Nothing was posted, and its Reel and other posts are not "
                          "affected.")

            # The reason is quoted whole when the item's folded text (notifications.QUOTE_LIMIT) holds it beside the
            # rest of the item, else it ends at a word with an ellipsis and says where the whole of it is: Details
            # (posting_view.post_error keeps a held carousel's reason whole up to that same limit). Never mid-word.
            room = notifications.QUOTE_LIMIT - len(" ".join(notifications.plain(item("x")).split())) + 1
            if len(why) > room:
                from src.posting_view import HELD_NOTE
                where = ("; the whole reason is on Details" if len(why) <= HELD_NOTE
                         else "; more of the reason is on Details")
                why = clip_words(why, room - len(where)) + where
            _notice(self, item(why),
                    buttons=[[{"text": "📋 Details", "callback_data": f"cpost:{self.db.run_key(post['run_id'])}"}]],
                    section="needs", key=f"post-failed:{post['id']}", run=post["run_id"], replace=True)

    @staticmethod
    def _held_reason(detail: dict[str, Any]) -> str:
        """Why a carousel was held at its slot, as its booking recorded it, without the Redraw advice a credit hold
        (QF-126) stored beside its reason: said only where a Redraw is offered."""
        why = str(detail.get("error") or "").removeprefix("held at its slot: ").strip()
        for action in (CarouselCreditHold.REDRAW, CarouselCreditHold.RESTORE):
            why = why.removesuffix(". " + action)
        return why

    def _close_held_item(self, post: dict[str, Any]) -> None:
        """A booking's "not posted yet" item (post-held:<id>: a passing error, a vendor limit or a privacy hold) is
        answered once the booking is settled (posted, failed, of unknown outcome, cancelled or expired): closed as
        resolved, never left open saying it is still held (cand14 review N3). One still booked keeps its item."""
        try:
            keys = [k for k in (f"post-held:{post['id']}", f"missed:{post['id']}")
                    if notifications.has_open(self.db, k)]
            if not keys:
                return
            if any(p["id"] == post["id"] for p in self.db.list_scheduled_posts(("pending",))):
                return
            for key in keys:   # P-03: its "missed the slot, moved to …" item too, once it is settled
                notifications.close_key(self.db, key)
        except Exception as e:  # noqa: BLE001 - the outcome stands whether or not its item is closed
            log.warning("Could not close the held notice of booking %s: %s", post["id"], e)

    def _close_booking_item(self, post: dict[str, Any]) -> None:
        """QF-73b: a carousel's Needs-you item (its spacing or no-slot notice, under its booking's key) is answered
        once the carousel posts or expires: it is closed as resolved, never left open with buttons that no longer
        apply. The earlier chat (switch off) has no items."""
        if post.get("kind") == "carousel" and config.TELEGRAM_CLEAN_CHAT:
            try:
                notifications.close_key(self.db, f"post-failed:{post['id']}")
            except Exception as e:  # noqa: BLE001 - the post or expiry stands whether or not its item is closed
                log.warning("Could not close the notice of booking %s: %s", post["id"], e)

    def _spacing_expiry(self, post: dict[str, Any], now: datetime) -> dict[str, Any] | None:
        """The detail an expiring carousel records when the carousel plan kept it from a slot, for sensitive-topic
        spacing (QF-73) or because other carousels took every slot of its window (posting_view.expiry_reason: its true
        reason, rc86), else None (its detail is kept, as before)."""
        detail = dict(post.get("detail") or {})
        why = detail.get("spacing_why") if isinstance(detail.get("spacing_why"), dict) else None
        if detail.get("waiting_for") != "spacing" and why is None:
            return None
        from src.posting_view import expiry_reason
        return {**detail, "reason": expiry_reason(why), "expired_at": now.isoformat()}

    def _expire_carousel(self, post: dict[str, Any], detail: dict[str, Any] | None) -> None:
        """rc86: a waiting carousel expires, recording `detail` (None: what its booking holds) and, in the same
        write, that its Info notice is owed (EXPIRY_NOTICE); the notice is then sent (_say_carousel_expired). Written
        first and said after, the notice was lost when the send failed or the process stopped in between."""
        owed = {**(post.get("detail") or {} if detail is None else detail), EXPIRY_NOTICE: "owed"}
        if _write_booking(self.db, post["id"], "expired", detail=owed, expect=post.get("status")):
            self._say_carousel_expired({**post, "status": "expired", "detail": owed})

    def _say_owed_expiries(self) -> None:
        """Every pass of the posting loop: an expired carousel whose Info notice is still owed (its send failed, or
        the process stopped between the booking's write and the send) is said now. Only a booking whose expiry
        recorded the notice as owed: one that expired before this record existed is never announced late."""
        for post in self.db.list_scheduled_posts(("expired",)):
            if post["kind"] == "carousel" and (post.get("detail") or {}).get(EXPIRY_NOTICE) == "owed":
                self._say_carousel_expired(post)

    def _say_carousel_expired(self, post: dict[str, Any]) -> None:
        """rc86: a waiting carousel that expired is said, once, as an Info item with the reason its booking stores
        (nothing was sent: an expiry was found on Posting, days later). `post`: the expired booking, its notice
        owed; it is recorded as sent only once the send returned success (_notice), else it stays owed and the next
        pass sends it (_say_owed_expiries)."""
        from src.posting_view import PLAN_REASONS, why_words
        detail = post.get("detail") or {}
        state, reel_at = post_schedule.carousel_reel(self.db, post)
        if detail.get("reason") in PLAN_REASONS:
            why = detail.get("spacing_why")
            reason = why_words(why if isinstance(why, dict) else None, past=True)
        else:
            reason = ("it waited past its deadline, " + post_schedule.fmt(post_schedule.carousel_deadline(reel_at))
                      + ("" if state == "posted" else ", and its Reel had not posted"))
        if not _notice(self, f"🖼 <b>Carousel expired</b> for {html.escape(self.db.run_label(post['run_id']))}: "
                             f"{html.escape(reason)}. It was not posted; its Reel and other posts are not affected.",
                       section="info", key=f"carousel-expired:{post['id']}", run=post["run_id"], replace=True,
                       actions=self._episode_action(post["run_id"])):
            log.warning("The expiry notice of carousel %s was not sent: the next pass sends it.", post["id"])
            return
        _write_booking(self.db, post["id"], "expired", detail={**detail, EXPIRY_NOTICE: "sent"}, expect="expired")

    def _watch_carousel_spacing(self, now: datetime) -> None:
        """QF-73: a carousel the carousel plan leaves no slot for, because sensitive-topic spacing held it back (also
        when a spaced slot is then lost to another carousel), because another carousel you chose to post anyway takes
        its slot, because you chose to post it anyway and another choice holds the only slot, or (QF-73b) because
        other carousels, their deadlines earlier as a rule, take every slot of its window, never expires silently.
        "No slot left" is decided once, by the plan itself (posting_view.carousel_outlook: the same order
        the slot loop uses), the answer every screen shows. At every pass of the posting loop such a carousel raises
        ONE Needs-you alert, as soon as that is so (posting_view.no_slot_told: one that only loses its slots to other
        carousels while its Reel is only booked too, rc86; spacing from the moment its Reel has posted, when its
        window is known): why, until when and, once its Reel has posted (posting_view.acts_offered), Post anyway
        (only when the plan would then give it a slot: that slot is named, with the carousel that would lose it) and
        Let it expire (what happens if you do nothing); the item said while booked is written again then. Its booking
        keeps the reason while that is so, and once its deadline has passed it expires recording it, said once as an
        Info item. Spacing that waits only for an unconfirmed publication raises no alert: it is decided once that
        publication is known."""
        from src.posting_view import (
            SPACING,
            acts_offered,
            carousel_outlook,
            carousel_reach,
            expiry_reason,
            left_without,
            no_slot_told,
            carousel_slot_words,
            post_anyway_outcome,
            spacing_buttons,
            why_words,
        )
        outlook = None
        for post in self.db.list_scheduled_posts(("waiting",)):
            if post["kind"] != "carousel" or not self._may_post(post["run_id"]):
                continue
            outlook = outlook or carousel_outlook(self.db, now, may_post=self._may_post)
            wait = outlook["waits"].get(post["id"])
            if not wait or not no_slot_told(wait):
                self._withdraw_booking_notice(post)   # UI-01g: the plan gives it a slot again
                self._forget_slot_loss(post, outlook)
                continue
            detail = dict(post.get("detail") or {})
            record = {"spacing_why": wait["why"], "deadline": wait["deadline"].isoformat()}
            if wait["kind"] == "spacing":
                record.update(waiting_for="spacing", spacing=wait["reason"] or detail.get("spacing") or "")
            # only once its Reel has posted: until then its deadline is a forecast, and the slot loop ends its wait
            if now > wait["deadline"] and wait["state"] == "posted":
                self._expire_carousel(post, {**detail, **record, "reason": expiry_reason(wait["why"]),
                                             "expired_at": now.isoformat()})
                log.info("Carousel %s of %s expired: %s.", post["id"], post["run_id"], why_words(wait["why"], past=True))
                self._close_booking_item(post)   # QF-73b: its notice said it would expire then; it has
                continue
            if not wait["unconfirmed"] and any(detail.get(k) != v for k, v in record.items()):
                detail.update(record)
                _write_booking(self.db, post["id"], "waiting", detail=detail, expect=post.get("status"))
            # rc86: one that only loses its slots is said while its Reel is only booked ("plan_alert"); Post anyway
            # and Let it expire come once its Reel has posted ("slot_alert", as before): until then the plan is a
            # forecast, and a choice made on it does not hold when a Reel's booking then moves (measured:
            # docs/reviews/rc86-carousel-2026-12-20/README.md, "Post anyway")
            acts = acts_offered(wait)
            flag = "spacing_alert" if wait["kind"] == "spacing" else "slot_alert" if acts else "plan_alert"
            raised = bool(detail.get(flag))
            if wait["unconfirmed"] or (raised and not self._booking_item_open(post)):
                continue
            outcome = ({"slot": None, "blocked_by": None} if wait["override"] or not acts
                       else post_anyway_outcome(self.db, post, outlook=outlook))
            # UI-01g: what the notice says (the cause, the slot Post anyway would give it, or who holds that slot).
            # The clean chat's item is written again when that is no longer so (another carousel's Post anyway took
            # the slot it named), so an open notice never offers a slot it cannot have; an unchanged one is left.
            offer = [wait["kind"], bool(wait["lost"]), why_words(wait["why"]),
                     outcome["slot"].isoformat() if outcome["slot"] else None, outcome["blocked_by"]]
            if outcome["slot"] and carousel_reach(self.db, slot=outcome["slot"]):
                offer.append(carousel_slot_words(self.db, outcome["slot"]))   # the slot is Instagram only: said
            lose = left_without(self.db, outcome.get("displaced", ()))
            if wait["kind"] == "slot":   # what its notice also says (rc86): the carousel Post anyway would leave
                # without a slot, with its deadline, or, while its Reel is only booked, its own deadline as booked
                offer += [sorted([p["id"], until] for p, _, until in lose)] if acts else [wait["deadline"].isoformat()]
            if raised and detail.get("notice_offer") == offer:
                continue
            label = html.escape(self.db.run_label(post["run_id"]))
            deadline = html.escape(post_schedule.fmt(wait["deadline"]))
            if not acts:
                self._say_no_slot(post, detail, flag, offer, now, wait, (
                    f"🖼 <b>Carousel without a slot</b>\n\n<b>{label}</b>\n\nIts carousel has no slot before "
                    f"its deadline, {deadline}: {html.escape(why_words(wait['why']))}. Its Reel has not "
                    "posted yet: this is the plan as booked, and it changes if the bookings do.\n\nPost "
                    "anyway and Let it expire are offered here once its Reel has posted."),
                    actions=self._episode_action(post["run_id"]))
                continue
            if wait["kind"] == "spacing" and not wait["lost"]:
                why = str(wait["reason"] or "it is too close to another sensitive topic's post")
                head = (f"🖼 <b>Carousel waiting: {SPACING}</b>\n\n<b>{label}</b>\n\nIts carousel would post too close "
                        f"to another sensitive topic ({html.escape(why[:1].lower() + why[1:])}), and no spaced "
                        f"carousel slot comes before its deadline, {deadline}.\n\n")
            else:
                title = f"Carousel waiting: {SPACING}" if wait["kind"] == "spacing" else "Carousel without a slot"
                head = (f"🖼 <b>{title}</b>\n\n<b>{label}</b>\n\nIts carousel has no slot before its deadline, "
                        f"{deadline}: {html.escape(why_words(wait['why']))}.\n\n")
            if outcome["slot"] and wait["kind"] == "slot":   # rc86: what the button does, to which carousel, and
                # when that one expires
                gone = "; ".join(f"the carousel of {html.escape(label)} then has no slot before its deadline, "
                                 f"{html.escape(until)}, and expires then unless a slot comes free"
                                 for _, label, until in lose)
                then = html.escape(carousel_slot_words(self.db, outcome["slot"]))
                head += (f"▶️ Post anyway: it posts at {then}, after the "
                         "checks every carousel passes; " + (gone or "every other waiting carousel keeps a slot")
                         + ".\n")
            elif outcome["slot"]:
                then = html.escape(carousel_slot_words(self.db, outcome["slot"]))
                head += (f"▶️ Post anyway: it posts at {then}, after the "
                         "checks every carousel passes.\n")
            elif outcome["blocked_by"]:
                other = next((p for p in self.db.list_scheduled_posts(("waiting",)) if p["id"] == outcome["blocked_by"]),
                             None)
                head += ("Post anyway can't give it a slot: the carousel of "
                         f"{html.escape(self.db.run_label(other['run_id']) if other else 'another episode')}, which you "
                         "chose to post anyway, holds it.\n")
            text = head + (
                "⏹ Let it expire: it expires now and is not posted; this can't be undone. If you do nothing, it keeps "
                "waiting: it posts if a carousel slot comes free before its deadline, and expires then if none does."
                if wait["kind"] == "slot" else
                "⏹ Let it expire: nothing is posted. If you do nothing, it expires at its deadline.")
            # The clean chat (UI-01): one Needs-you item per carousel booking, under the key its holds use, so a later
            # notice for it (no slot, then held at its slot) replaces this one; Post anyway and Let it expire are its
            # actions and close it only when they were done (notifications.Outcome). With the switch off, say()
            # leaves the item fields out and the notice is sent exactly as before.
            self._say_no_slot(post, detail, flag, offer, now, wait, text,
                              buttons=spacing_buttons(post, {"next": outcome["slot"]}))

    def _say_no_slot(self, post: dict[str, Any], detail: dict[str, Any], flag: str, offer: list, now: datetime,
                     wait: dict[str, Any], text: str, *, buttons: list | None = None,
                     actions: list | None = None) -> None:
        """Sends a waiting carousel's Needs-you notice (_watch_carousel_spacing) and only then, when the send
        returned success (_notice), records on its booking that it was said (`flag`) and what it offered. rc86: the
        record was written first, so a send that failed, or a stop of the process between the two, left a booking
        that said its notice was raised and an operator who never got it. Until it is recorded the notice is owed:
        its booking keeps why it has no slot, and the next pass sends it. The panel opens the soonest deadline first
        (`due`). Its caller gives the buttons of the choice, or the item's actions while there is none yet; say()
        leaves out the one that is None."""
        if not _notice(self, text, section="needs", key=f"post-failed:{post['id']}", run=post["run_id"], replace=True,
                       due=wait["deadline"].timestamp(), buttons=buttons, actions=actions):
            log.warning("The no-slot notice of carousel %s was not sent: the next pass sends it.", post["id"])
            return
        detail.setdefault(flag, now.isoformat())
        detail["notice_offer"] = offer
        _write_booking(self.db, post["id"], "waiting", detail=detail, expect=post.get("status"))

    def _forget_slot_loss(self, post: dict[str, Any], outlook: dict[str, Any]) -> None:
        """rc86: what a waiting carousel's booking keeps of a slot it lost to other carousels ("spacing_why",
        "deadline") is dropped once the carousel plan gives it a slot again. Said while its Reel is only booked, the
        loss is a forecast: left on the booking, it kept Let it expire working on a carousel that has a slot, and
        would be stored as the reason of an expiry it did not cause. Spacing's own record is left as it was."""
        detail = dict(post.get("detail") or {})
        why = detail.get("spacing_why")
        if post["id"] not in outlook["plan"] or not isinstance(why, dict) or why.get("kind") != "slot":
            return
        for k in ("spacing_why", "deadline"):
            detail.pop(k, None)
        _write_booking(self.db, post["id"], "waiting", detail=detail, expect=post.get("status"))
        post["detail"] = detail

    def _spaced_carousel(self, post_id: Any) -> dict[str, Any] | None:
        """The waiting carousel a QF-73 alert's button names, while the plan still keeps it from a slot, or it waited
        for spacing, or you chose Post anyway for it."""
        from src.posting_view import spacing_wait
        post = next((p for p in self.db.list_scheduled_posts(("waiting",)) if str(p["id"]) == str(post_id)), None)
        if post is None or post["kind"] != "carousel":
            return None
        detail = post.get("detail") or {}
        return post if (spacing_wait(self.db, post) or detail.get("waiting_for") == "spacing"
                        or detail.get("spacing_override") or isinstance(detail.get("spacing_why"), dict)) else None

    def post_carousel_anyway(self, post_id: Any) -> str:
        """The spacing alert's ▶️ Post anyway (QF-73): spacing is set aside for this one carousel, which goes first
        at the slot the carousel plan then gives it (posting_view.post_anyway_outcome), and the reply names that
        slot; the checks every carousel passes there (QF-81 draw and audit, the approved review, its slides) still
        apply. When a carousel you chose to post anyway earlier holds the only slot, nothing is changed and the reply
        says so (the first choice keeps its slot). A later choice never moves an earlier one (QF-73b: posting_view._rank
        puts the earlier choice first), so the slot a reply names is the slot it posts at unless a check there holds
        it. A carousel that only loses its slots to other carousels (QF-73b) goes ahead of them the same way.

        The reply is a notifications.Outcome (UI-01): done only when spacing is set aside and the plan gives it a
        slot, so its item closes then and stays open, saying why, on every refusal."""
        from src.notifications import Outcome
        from src.posting_view import (
            carousel_outlook,
            carousel_slot_words,
            gives_up,
            post_anyway_outcome,
            sets_spacing_aside,
        )
        post = self._spaced_carousel(post_id)
        if post is None:   # a button of an earlier notice: what is true of that carousel now
            from src.posting_view import stale_choice_words
            return Outcome(stale_choice_words(self.db, post_id), done=False)
        label = html.escape(self.db.run_label(post["run_id"]))
        state, reel_at = post_schedule.carousel_reel(self.db, post)
        if state != "posted":   # rc86: never offered before (posting_view.acts_offered); an old button gets this
            return Outcome(f"🖼 The carousel of {label} waits for its Reel, which has not posted yet: Post anyway "
                           "is offered once it has. Nothing was changed.", done=False)
        now = datetime.now(UTC)
        outlook = carousel_outlook(self.db, now)
        outcome = post_anyway_outcome(self.db, post, outlook=outlook)
        deadline = html.escape(post_schedule.fmt(post_schedule.carousel_deadline(reel_at)))
        waiting = {p["id"]: p for p in self.db.list_scheduled_posts(("waiting",))}
        # QF-73b: a carousel that only loses its slots to other carousels gets priority alone; spacing still applies
        spaced = sets_spacing_aside(post, outlook)
        if outcome["blocked_by"]:
            other = waiting.get(outcome["blocked_by"])
            held = outlook["plan"].get(outcome["blocked_by"])
            return Outcome(f"🖼 The carousel of {label} can't take that slot: the carousel of "
                           f"{html.escape(self.db.run_label(other['run_id']) if other else 'another episode')}, which "
                           "you chose to post anyway first, holds its only carousel slot"
                           + (f", {html.escape(post_schedule.fmt(held))}" if held else "")
                           + f". Nothing was changed. If you do nothing, it expires at its deadline, {deadline}.",
                           done=False)
        slot = outcome["slot"]
        if not slot:
            return Outcome(f"🖼 The carousel of {label} has no carousel slot left before its deadline, so it can't "
                           "post.", done=False)
        detail = post.get("detail") or {}
        # a second Post anyway (now setting spacing aside) keeps the time of the first choice: its place among the
        # choices, so the slot each reply named stays its own (QF-73b round 2)
        chosen_at = detail.get("priority_at") or now.isoformat()
        if spaced and not detail.get("spacing_override"):
            _write_booking(self.db, post["id"], "waiting", detail={
                **detail, "spacing_override": True, "spacing_override_at": now.isoformat(),
                "priority": True, "priority_at": chosen_at}, expect=post.get("status"))
        elif not spaced and not detail.get("post_anyway"):   # ahead of the others; spacing keeps applying
            _write_booking(self.db, post["id"], "waiting", detail={
                **detail, "post_anyway": True, "priority": True, "priority_at": chosen_at}, expect=post.get("status"))
        sensitive = bool((self.db.get_topic_by_id((self.db.get_run(post["run_id"]) or {}).get("topic_id"))
                          or {}).get("sensitivity"))
        first = post_schedule.first_carousel_slot(reel_at, now=now - MISSED_SLOT_GRACE,
                                                  slots=cadence.carousel_slots(self.db))
        where = "its next carousel slot, " if slot == first else ""
        gone = gives_up(self.db, outcome["displaced"])   # each with its deadline: when it expires
        named = html.escape(carousel_slot_words(self.db, slot))
        return Outcome(f"▶️ The carousel of {label} posts at {where}{named}, if its "
                       "checks pass. " + ("Sensitive-topic spacing is set aside for this carousel only." if spaced
                                          else "It goes ahead of the other waiting carousels."
                                          + (" Sensitive-topic spacing still applies: if another sensitive topic "
                                             "posts too close to that slot, it waits and you are told."
                                             if sensitive else ""))
                       + "".join(f" {html.escape(said)}, and you will get a notice for it." for said in gone),
                       done=True)

    def expire_spaced_carousel(self, post_id: Any) -> str:
        """The alert's ⏹ Let it expire (QF-73): it expires now, its booking recording why. While its Reel is only
        booked nothing is changed (rc86 fix round 1: the button is offered once the Reel has posted, as Post anyway
        is, and a call before that expired a carousel on a plan that is still a forecast). The reply is a
        notifications.Outcome (UI-01): done only when it expired."""
        from src.notifications import Outcome
        from src.posting_view import expiry_reason, spacing_wait
        post = self._spaced_carousel(post_id)
        if post is None:   # a button of an earlier notice: what is true of that carousel now
            from src.posting_view import stale_choice_words
            return Outcome(stale_choice_words(self.db, post_id), done=False)
        label = html.escape(self.db.run_label(post["run_id"]))
        if post_schedule.carousel_reel(self.db, post)[0] != "posted":   # as Post anyway: offered once it has posted
            return Outcome(f"🖼 The carousel of {label} waits for its Reel, which has not posted yet: Let it expire "
                           "is offered once it has. Nothing was changed.", done=False)
        wait = spacing_wait(self.db, post) or {}
        detail = {**(post.get("detail") or {}), **({"spacing_why": wait["why"]} if wait.get("why") else {})}
        why = detail.get("spacing_why") if isinstance(detail.get("spacing_why"), dict) else None
        reason = expiry_reason(why)   # rc86: its true reason (a slot lost to other carousels was stored as spacing)
        _write_booking(self.db, post["id"], "expired", detail={
            **detail, "reason": reason, "by": "operator", "expired_at": datetime.now(UTC).isoformat()},
            expect=post.get("status"))
        return Outcome(f"⏹ The carousel of {label} won't post: you let it expire ({reason}). Its Reel and other "
                       "posts are not affected.", done=True)

    def _post_carousel_if_due(self, now: datetime) -> None:
        self._say_owed_expiries()           # rc86: an expiry whose Info notice was not sent is said now
        self._watch_carousel_spacing(now)   # QF-73: a carousel spacing leaves no slot for is said, never silent
        self._expire_held_carousels(now)    # UI-01g: a held carousel past its window stops offering a Redraw
        from src import own_time
        from src.posting_view import carousel_outlook
        for post, said in own_time.moved_by_itself(self.db, now, self._may_post):   # rc93: never learned by chance
            _notice(self, f"🖼 {html.escape(said)}.", section="info", key=f"carousel-moved:{post['id']}",
                    run=post["run_id"], replace=True, actions=self._episode_action(post["run_id"]))
        waiting = [p for p in self.db.list_scheduled_posts(("waiting",)) if self._may_post(p["run_id"])]
        # Before anything is posted: the release gate, which can read no plan, keeps an install clear of this slot
        coming = carousel_outlook(self.db, now, may_post=self._may_post)["plan"].values() if waiting else ()
        self.db.set_setting(CAROUSEL_NEXT_KEY, json.dumps({
            "at": min(coming).astimezone(UTC).isoformat() if coming else None, "looked": now.isoformat()}))
        # rc93: one at your own time posts then, takes no slot and leaves no mark for the day (src/own_time.py)
        outlook = (carousel_outlook(self.db, now, may_post=self._may_post)
                   if any(post_schedule.own_at(p) for p in waiting) else {"own": set()})
        chosen = outlook["own"]
        slot = own = next((outlook["plan"][pid] for pid in sorted(chosen) if outlook["plan"][pid] <= now), None)
        local = now.astimezone(post_schedule.tz())
        mark = self.db.get_setting("carousel_posted_on")
        slot = slot or next((s for s in cadence.carousel_slots(self.db)(local.date())
                             if s <= now < s + MISSED_SLOT_GRACE and not post_schedule.carousel_taken(mark, s)), None)
        if not slot:
            return

        def mark_day(value: str) -> None:
            if not own:
                self.db.set_setting("carousel_posted_on", value)
        # One rule with Posting and the booking's confirmation (post_schedule.carousel_may_take), measured at the
        # slot: from 48 h after its Reel posted (or its slot, while it hasn't) to its deadline, 7 days after it or its
        # first carousel slot when later
        for post in waiting:
            reel_at = post_schedule.carousel_reel(self.db, post)[1]
            if post["id"] not in chosen and post_schedule.carousel_expired(slot, reel_at):   # stale next to newer Reels
                self._expire_carousel(post, self._spacing_expiry(post, now))
                self._close_booking_item(post)   # QF-73b: its spacing or slot notice is answered by the expiry
        # QF-73b: the slot posts the carousel plan's pick (posting_view.carousel_outlook, the one answer every screen,
        # notice and reply gives): priority (QF-81's redraw, QF-73's Post anyway, the earlier choice first), then the
        # one whose deadline is earliest (rc86), its Reel posted, in its window; a sensitive topic's carousel too
        # close to another sensitive topic's post waits for a later slot (its reason recorded; another ready episode
        # may take this one), unless you chose Post anyway for it. One that no longer matches the review you approved
        # (QF-81b) can never post: it is set aside before the slot is taken, and the plan, asked again, gives the slot
        # to the next ready episode. So can one with nothing left to post (QF-81c): its slides gone (any of them:
        # QF-81d), or (booked undrawn) its plan missing, unreadable, corrupt or without a photo to draw; it is held
        # with one alert.
        from src import second_check
        self._say_feed_day(slot, now)   # cand14 review S5: a text post or photo card holds today's Facebook feed
        tried: set = set()
        unchecked: set = set()   # rc102: held for their second check in this pass, so the plan names the next one
        while True:
            if self._posting_held():
                return
            outlook = carousel_outlook(self.db, now, may_post=lambda r: r not in unchecked and self._may_post(r))
            for post in waiting:
                for at, problem in outlook["refused"].get(post["id"], ()):
                    if at == slot:
                        self._record_spacing(post, slot, problem)
            post = next((p for p in waiting if outlook["plan"].get(p["id"]) == slot and p["id"] not in tried), None)
            if post is None:
                return
            tried.add(post["id"])
            post = next((p for p in self.db.list_scheduled_posts(("waiting",)) if p["id"] == post["id"]), post)
            run = self.db.get_run(post["run_id"])
            try:   # rc102: its words are the episode's; its Reel may be posted elsewhere, or not at all
                self._need_second_check(run or {})
            except (ValueError, second_check.StillMissing) as e:
                self._hold_booking(post, e)
                unchecked.add(post["run_id"])
                continue
            refused = self._carousel_refused(post, run)
            if not refused:
                break
            self._hold_carousel(post, refused[0], **refused[1])
        taken_on = self.db.get_setting("carousel_posted_on")
        mark_day(post_schedule.carousel_mark(slot))  # before posting: never twice (an own time: by its claim alone)
        from src.publication_lock import publication_lock
        db_path = getattr(self.db, "db_path", None)
        with contextlib.ExitStack() as stack:
            try:
                if db_path is not None:
                    stack.enter_context(publication_lock(db_path, "carousel:" + post["run_id"], wait=900))
            except ValueError as e:
                if not post["files"]:
                    self._hold_carousel(post, e)   # as before: an undrawn carousel whose lock was not freed is held
                    return
                # a drawn one is tried again at the next pass of its posting window
                log.warning("Carousel %s of %s not posted at %s: %s", post["id"], post["run_id"], slot, e)
                mark_day(taken_on or "")
                return
            # rc102: as it is now that the lock is held. Its slides may have been corrected while it was awaited
            # (src/slide_fix.py): it is then held for them, or waits with other slides, and is never sent as it was
            post = next((p for p in self.db.list_scheduled_posts(("waiting",)) if p["id"] == post["id"]), None)
            if post is None:
                mark_day(taken_on or "")
                return
            # The platforms are read here, at the slot (post_schedule.carousel_platforms, the answer every screen
            # gave before it): on a carousel day that is not a Facebook carousel day the carousel goes to Instagram
            # only, also one booked while the day still was one; nothing is booked again or moved. On every other
            # day the call is as it was, without the argument: a Facebook carousel day, and a day outside
            # CAROUSEL_DAYS, where the helper names no platform (only a stand-in slot is on one).
            reach = post_schedule.carousel_platforms(outlook["plan"][post["id"]])   # a day's second: Instagram only
            only = {"platforms": list(reach)} if reach and reach != post_schedule.CAROUSEL_PLATFORMS else {}
            if self._posting_held() or self._send_carousel(post, run, slot, only):   # a held slot remains free
                mark_day(taken_on or "")

    def _carousel_refused(self, post: dict[str, Any], run: dict[str, Any]) -> tuple[Exception, dict[str, bool]] | None:
        """Why a waiting carousel can never post as it stands: (the hold, how _hold_carousel says it), or None."""
        from src import carousel_lazy
        if post["files"]:
            # a drawn booking posts exactly the deck it booked, or nothing (QF-81d): never what is left of it
            gone = [f for f in post["files"] if not Path(f).is_file()]
            if gone:
                where = Path(post["files"][0]).parent.name
                return carousel_lazy.CarouselHeld(
                    f"its {len(post['files'])} slides in {where}/ are no longer on disk"
                    if len(gone) == len(post["files"]) else
                    f"{len(gone)} of its {len(post['files'])} slides in {where}/ are no longer on disk "
                    f"({', '.join(Path(f).name for f in gone[:3])}{', …' if len(gone) > 3 else ''}), so the rest "
                    f"is not the carousel you approved"), {"final": True}
        elif missing := carousel_lazy.plan_problem(Path(run["master_video_path"]).parent):
            return carousel_lazy.CarouselHeld(missing), {"final": True}
        broken = self._approval_broken(post["run_id"])   # its slides' bytes, or its plan, bound by the review card
        return (carousel_lazy.CarouselHeld(broken), {"binding": True}) if broken else None

    def _draw_for_slot(self, run: dict[str, Any]) -> list[str]:
        """The slides the slot posts, drawn or reused, and installed where the publisher posts from; CarouselHeld."""
        from src import carousel_lazy
        from src import slide_fix
        home, payload = slide_fix.source(self.db, run)
        files = carousel_lazy.render(Path(run["master_video_path"]).parent, payload, self.multiformat_gen,
                                     QualityAuditor(), in_use=self._photo_in_use(run["run_id"]), home=home)
        slide_fix.installed(self.db, run, files)
        return files

    def _send_carousel(self, post: dict[str, Any], run: dict[str, Any], slot: datetime, only: dict[str, Any]) -> bool:
        """The carousel its slot has chosen, drawn, checked and posted, under its lock. True when nothing was posted
        and the slot is free for another. A rehearsal runs this same code days before (src/rehearsal.py)."""
        from src import carousel_lazy, slide_fix
        if slide_fix.outdated(self.db, run, post["files"]):   # rc102: not the corrected slides you chose: drawn again
            post = {**post, "files": []}
        if not post["files"]:
            # Only the episode that takes the slot is drawn (QF-81), or its preview's drawing reused when nothing
            # changed; the slot is taken first, so a held carousel is never drawn again the same day, nor again
            # by itself later: the operator's "Redraw" button books it for the next slot.
            missing = broken = None
            try:
                # checked again under the lock (QF-81c): a plan changed or removed while the lock was awaited is
                # never drawn
                missing = carousel_lazy.plan_problem(slide_fix.source(self.db, run)[0]
                                                     or Path(run["master_video_path"]).parent)
                broken = None if missing else self._approval_broken(post["run_id"])
                if not (missing or broken):
                    with run_context(post["run_id"]), stage_context("media"):
                        files = self._draw_for_slot(run)
            except (carousel_lazy.CarouselHeld, ValueError) as e:
                self._hold_carousel(post, e)
                return False
            except OSError as e:   # a file that could not be read, written or installed: held, with the reason
                self._hold_carousel(post, carousel_lazy.CarouselHeld(
                    f"its slides could not be drawn or installed ({e})"))
                return False
            if missing or broken:   # nothing was drawn or posted: the slot is left to the next ready episode
                self._hold_carousel(post, carousel_lazy.CarouselHeld(missing or broken), binding=bool(broken),
                                    final=bool(missing))
                return True
            _write_booking(self.db, post["id"], "waiting", files=files, expect=post.get("status"))
            post = {**post, "files": files}
        # QF-151 P1 round 4 (review F1): the drawn deck's photos against the ledger, just before posting (the
        # booking checked an undrawn deck: no photos); a repeat is held with the reason, never posted
        repeat = self._carousel_repeat(post, run)
        if repeat:
            self._hold_carousel(post, carousel_lazy.CarouselHeld(repeat))
            return True
        # QF-73b: sensitive-topic spacing checked again under the lock, after any drawing, just before posting:
        # another sensitive publication claimed (or posted) while this carousel was chosen or drawn keeps it
        # waiting (its drawing kept, its reason recorded) and frees the slot for the next pass, unless you chose
        # Post anyway for it
        if self._spacing_holds(post, run, slot):
            log.info("Carousel %s of %s waits: sensitive-topic spacing changed while it was prepared.",
                     post["id"], post["run_id"])
            return True
        return self._post_photos(post, run, "carousel", **only) == "cancelled"   # QF-69b: cancelled meanwhile

    def _say_feed_day(self, slot: datetime, now: datetime) -> None:
        """A carousel that would have taken today's slot but for the day's text post or photo card (one non-Reel
        Facebook feed post a day: posting_view.carousel_outlook keeps it from that day) is told once, with the slot it
        takes instead (cand14 review S5), never left to wait in silence."""
        from src.fb_text_post import feed_post_on
        from src.posting_view import carousel_outlook, carousel_slot_words
        day = slot.astimezone(post_schedule.tz()).date()
        held = feed_post_on(self.db, slot)
        if not held:
            return
        ruled = carousel_outlook(self.db, now, may_post=self._may_post)
        free = carousel_outlook(self.db, now, may_post=self._may_post, feed_rule=False)
        for pid, at in free["plan"].items():
            if at != slot or ruled["plan"].get(pid) == slot:
                continue
            post = next((p for p in self.db.list_scheduled_posts(("waiting",)) if p["id"] == pid), None)
            said = f"carousel_feed_day:{pid}"
            if post is None or self.db.get_setting(said) == day.isoformat():
                continue
            self.db.set_setting(said, day.isoformat())
            nxt = ruled["plan"].get(pid)
            then = (f"It posts at {html.escape(carousel_slot_words(self.db, nxt))} instead." if nxt else
                    "No other carousel slot is left before its deadline, so it won't post.")
            _notice(self, f"🖼 <b>Carousel waits</b> for {html.escape(self.db.run_label(post['run_id']))}: "
                          f"{html.escape(held)}, and the Facebook Page takes one non-Reel feed post a day. {then}",
                    section="info", key=f"carousel-feed-day:{pid}", run=post["run_id"], replace=True,
                    actions=self._episode_action(post["run_id"]))

    def _approved_fingerprint(self, run_id: str) -> str | None:
        """The run's review fingerprint when it is still the one on the review card you approved (QF-110: the
        copy, video, cover and carousel unchanged since), else None."""
        from src.telegram_state import get, review_fingerprint
        approval = self.db.get_approval(run_id) or {}
        if approval.get("decision") != "approved" or approval.get("telegram_message_id") is None:
            return None
        try:
            shown = get(self.db, "review-card", f"{run_id}:{approval['telegram_message_id']}")
            now = review_fingerprint(self.db, run_id)
        except Exception:  # noqa: BLE001 - no card record (a command-line database) or a file missing: no binding
            return None
        return now if shown and shown == now else None

    def _approval_broken(self, run_id: str) -> str | None:
        """Why the carousel no longer matches the review card you approved (QF-81b), or None: the one proof reader
        (telegram_state.publication_problem), worded for the carousel."""
        broken = self._binding_problem(run_id)
        from src.telegram_state import NAMES_ITS_ACTION
        if broken in NAMES_ITS_ACTION:
            return broken
        return f"{broken}, so it is not the carousel you approved" if broken else None

    def _binding_problem(self, run_id: str, require_approval: bool = False, raising: bool = False) -> str | None:
        """Why this run is no longer the review you approved (QF-114), or None. Checked before every real post (the
        Reel, its carousel, their retries, Post now, the booking, the Short and the Facebook finishing):
        one reader for all of them (telegram_state.publication_problem). A record that is missing is never taken
        as permission; only an explicit command-line or auto-approve origin with no card is unbound. `raising`: a
        database that cannot be read raises, for a caller that tries again."""
        from src.telegram_state import publication_problem
        try:
            return publication_problem(self.db, run_id, require_approval=require_approval)
        except sqlite3.Error:
            if raising:
                raise
            return CARD_RECORD_GONE

    def _require_binding(self, run_id: str) -> None:
        """Raises ReleaseBlocked when the run is not the review you approved (QF-114)."""
        broken = self._binding_problem(run_id)
        if broken:
            from src.release import ReleaseBlocked
            raise ReleaseBlocked(f"Not posted: {broken}.")   # each surface says what works there (TG G1 3d)

    RECHECK_WAIT_PREFIX = "fact_recheck_wait:"
    RECHECK_MAX_TRIES = 6            # then it waits for Post now (which tries once more)
    RECHECK_FIRST_WAIT_S = 300       # doubling: 5, 10, 20, 40, 80 min

    def _recheck_facts(self, run: dict[str, Any], retry_now: bool = False) -> None:
        """QF-110: a fact review made before a code update changed the checkers' rules or the copy's fingerprint is
        checked again under the current rules, on the copy you approved (never another), once per copy and rules;
        the signed result, pass or fail, is kept beside the master (fact_evidence.RECHECK_FILE) for the release gate.
        A changed sheet, reference file or copy is not re-checked: the gate blocks it. A checker that gives no verdict
        (quota, rate limit, outage) raises RecheckUnavailable and nothing is stored: the booking is held and tried
        again after a doubling wait, at most RECHECK_MAX_TRIES times (Post now tries once more). While a run is being
        made the checkers are left to it (the free tier stays serial): the re-check waits and the booking is held."""
        from src import fact_evidence as fe
        payload = run.get("script_payload") or {}
        payload = {**payload, "topic_id": payload.get("topic_id") or run.get("topic_id")}   # a documentary's has none
        if not run.get("master_video_path") or not fe.fact_review_problem(payload) or not fe.drift_only(payload):
            return
        approved = self._approved_fingerprint(run["run_id"])
        if not approved:
            return
        path = Path(run["master_video_path"]).parent / fe.RECHECK_FILE   # a rehearsal's too: one answer for both (rc98)
        try:
            if fe.recheck_matches(payload, json.loads(path.read_text(encoding="utf-8")), approved):
                return
        except (OSError, ValueError):
            pass
        key = self.RECHECK_WAIT_PREFIX + run["run_id"]
        try:
            state = json.loads(self.db.get_setting(key) or "{}")
        except ValueError:
            state = {}
        if self.db.get_active_progress() is not None:
            raise fe.RecheckUnavailable("a run is using the checkers now; checked when it has finished")
        if not retry_now:
            if int(state.get("tries") or 0) >= self.RECHECK_MAX_TRIES:
                raise fe.RecheckUnavailable(f"the checkers gave no verdict {state['tries']} times; choose Instantly "
                                            "among its times on Posting to try once more")
            if float(state.get("next_at") or 0) > time.time():
                raise fe.RecheckUnavailable(str(state.get("why") or "waiting before the next try"))
        from src import trace_check
        models = trace_check.checker_models()
        try:
            rec = fe.run_recheck(payload, approved)
        except fe.RecheckUnavailable as e:
            tries = int(state.get("tries") or 0) + 1
            self.db.set_setting(key, json.dumps({"tries": tries, "why": str(e)[:200],
                                                 "next_at": time.time() + self.RECHECK_FIRST_WAIT_S * 2 ** (tries - 1)}))
            raise
        self.db.set_setting(key, "")
        from src.atomic_files import write_json
        write_json(path, rec)
        log.info("Fact check of %s made before a code update, checked again under the current rules: %s.",
                 run["run_id"], "passed" if rec.get("passed") else "did not pass")
        paid = not all("gemini" in str(m).lower() for m in models.values())
        _notice(self, f"🔎 <b>Fact check run again</b> for {html.escape(self.db.run_label(run['run_id']))} before it "
                    "posts (a code update since you approved it): trace check "
                    f"({html.escape(str(models.get('trace_check')))}) and evidence check "
                    f"({html.escape(str(models.get('evidence_check')))}), "
                    + ("paid API calls" if paid else "free tier") + ". "
                    + ("Passed." if rec.get("passed") else "It did not pass, so the Reel is held."), section="info",
                key=f"facts-again:{run['run_id']}")

    def _second_check_of(self, run: dict[str, Any]) -> tuple[dict[str, Any], Path] | None:
        """(its package, its folder) of a run whose words only their writer's provider has checked (rc102,
        src/second_check.py), else None."""
        from src import second_check
        payload = {**(run.get("script_payload") or {})}
        payload["topic_id"] = payload.get("topic_id") or run.get("topic_id")
        if not run.get("master_video_path") or not second_check.needed(payload):
            return None
        return payload, Path(run["master_video_path"]).parent

    def _need_second_check(self, run: dict[str, Any], posting: bool = True) -> None:
        """Nothing of an episode goes out that only its writer's provider has checked, and one whose missing check said
        no is not booked either. It only looks (it is asked inside upload locks): _ask_second_check asks."""
        from src import second_check
        from src.release import ReleaseBlocked
        if (found := self._second_check_of(run)) is None:
            return
        got = second_check.state(*found)
        if got == second_check.FAILED:
            raise ReleaseBlocked(second_check.refused(found[1]))
        if got == second_check.MISSING and posting:
            raise second_check.StillMissing(second_check.key_missing() or second_check.WAITS)

    def _ask_second_check(self, run: dict[str, Any]) -> None:
        """Before a post you tapped, outside every lock: the missing check is asked for once, for three minutes at
        most; raises as _need_second_check while there is none."""
        from src import second_check
        if (found := self._second_check_of(run)) is not None:
            second_check.ask(self.db, run["run_id"], *found, within=second_check.AT_A_POST, at_once=True)
            self._need_second_check(run)

    _asking_for_slots: threading.Thread | None = None

    def _ask_for_slots(self, now: datetime) -> None:
        """The missing second checks of what posts within ten minutes, or should have posted, asked for beside the
        posting pass: the pass never waits for them, and holds what still lacks its own. Never raises."""
        from src import second_check
        if self._asking_for_slots is not None and self._asking_for_slots.is_alive():
            return
        try:
            runs = [r for r in self._soon_posted(now + timedelta(seconds=second_check.SOON))
                    if (found := self._second_check_of(r)) and second_check.state(*found) == second_check.MISSING]
        except Exception as e:  # noqa: BLE001 - the pass goes on; it holds what lacks its check
            log.warning("The second checks of the next posts could not be looked for: %s", e)
            return
        if not runs:
            return

        def ask() -> None:
            for run in runs:
                try:
                    got = second_check.ask(self.db, run["run_id"], *self._second_check_of(run),
                                           within=second_check.AT_A_POST, at_slot=True)
                except second_check.StillMissing as e:
                    log.info("%s: %s", run["run_id"], e)
                except Exception as e:  # noqa: BLE001 - this one's own fault
                    log.warning("The second check of %s could not be asked for: %s", run["run_id"], e)
                else:
                    self._say_second_check(run["run_id"], got, Path(run["master_video_path"]).parent)
        # with the caller's context: whatever holds for this pass holds for its requests
        self._asking_for_slots = threading.Thread(target=contextvars.copy_context().run, args=(ask,),
                                                  name="second-check-for-a-slot", daemon=True)
        self._asking_for_slots.start()

    def _soon_posted(self, until: datetime) -> list[dict[str, Any]]:
        """The runs with a post of their own words whose time comes before `until`, each once."""
        from src.posting_view import carousel_outlook
        wanted = []
        for post in self.db.list_scheduled_posts(("pending",)):
            try:
                due = post_schedule.booking_time(post["due_at"])
            except ValueError:
                continue
            if due and due <= until and post["kind"] in ("reel", "fb_gallery") and self._may_post(post["run_id"]):
                wanted.append(post["run_id"])
        waiting = [p for p in self.db.list_scheduled_posts(("waiting",)) if self._may_post(p["run_id"])]
        if any(self._second_check_of(self.db.get_run(p["run_id"]) or {}) for p in waiting):
            plan = carousel_outlook(self.db, until, may_post=self._may_post)["plan"]
            wanted += [p["run_id"] for p in waiting if p["id"] in plan and plan[p["id"]] <= until]
        return [run for r in dict.fromkeys(wanted) if (run := self.db.get_run(r))]

    def _say_second_check(self, run_id: str, got: str, run_dir: Path) -> None:
        from src import second_check
        name, passed = html.escape(self.db.run_label(run_id)), got == second_check.PASSED
        _notice(self, f"✅ <b>Second fact check made up</b> · {name}\n\nIt was missing while Gemini was out. It "
                "passed." if passed else f"⛔ <b>Second fact check did not pass</b> · {name}\n\n"
                f"{html.escape(second_check.why_failed(run_dir))}\n\nNothing of it posts. Make a new version.",
                section="info" if passed else "needs", run=run_id,
                key=f"second-check-passed:{run_id}" if passed else f"second-check:{run_id}",
                actions=self._episode_action(run_id))

    def make_up_second_checks(self) -> list[str]:
        """rc102: the second checks still missing, as soon as a provider answers (second_check.sweep); each is said
        once. Returns the runs whose check was made."""
        from src import second_check
        return second_check.sweep(self.db, self._say_second_check)

    def _require_release(self, run: dict[str, Any], dry_run: bool = False, retry_now: bool = False,
                         recheck: bool = True, posting: bool = True) -> dict[str, Any]:
        """The release gate, after the fact re-check a code update calls for (QF-110). `recheck` False (a Short's
        early upload): a copy that needs that re-check is refused as it is, so its tries are kept for the slot.
        `posting`: something goes out now, so another provider than the writer's must have checked the words."""
        from src.release import require_release
        if not dry_run:
            if run.get("run_id"):
                self._require_binding(run["run_id"])   # QF-114: only the review you approved posts
                newer = (self.db.made_again(run["run_id"], posting=_POSTING_BOOKING.get() is not None)
                         if hasattr(self.db, "made_again") and run.get("status") != "published" else None)
                if newer:   # rc93: checked at the approval too; a topic never goes out twice
                    from src.release import ReleaseBlocked
                    raise ReleaseBlocked(f"Its topic {TOPIC_MADE_AGAIN} ({self.db.run_label(newer)}), so this one is "
                                         "not posted.")
            if recheck:
                self._recheck_facts(run, retry_now=retry_now)
            self._need_second_check(run, posting)
        if not dry_run and run.get("run_id"):
            from src import publishable   # r5 review F4: the gate reads the approved text's credits, as the slot sends
            approved = publishable.approved_card_copy(self.db, run["run_id"])
            if approved is not None:
                run = {**run, publishable.APPROVED_COPY: approved}
        checked = require_release(run, dry_run=dry_run)
        if not dry_run and run.get("run_id"):
            self._ledger_gate(run)
        return checked

    def _photo_in_use(self, run_id: str):
        """The hero planner's check (REL-LEDGER): why a photo may not lead this run's cover, or None."""
        from src import content_ledger

        def in_use(path):
            try:
                return content_ledger.photo_in_use(self.db, path, run_id)
            except Exception:   # noqa: BLE001 - the planner goes on; the booking's gate checks again
                log.exception("Content ledger: could not check %s for reuse.", path)
                return None
        return in_use

    def _ledger_platforms(self) -> list[str]:
        """The platforms a live Reel post attempts (publisher.attempted_platforms); Facebook and Instagram when
        unknown."""
        from src.publisher import attempted_platforms
        try:
            pubs = getattr(self.publisher, "publishers", None)
            return attempted_platforms(pubs if isinstance(pubs, list) else []) or ["facebook", "instagram"]
        except Exception:   # noqa: BLE001 - a publisher that cannot say: the Reel's usual pair
            return ["facebook", "instagram"]

    def _ledger_gate(self, run: dict[str, Any]) -> None:
        """REL-LEDGER: a Reel whose caption repeats another post's, or whose cover photo another post showed within
        PHOTO_REUSE_DAYS, is not booked or posted (src/content_ledger.check); ReleaseBlocked says why. The ledger is a
        duplicate-content gate, not a truth or rights gate (lander ruling, review F2): when the check itself cannot run,
        the Reel goes on unchecked and one Needs-you notice names the error."""
        from src.release import ReleaseBlocked
        verdict = self._ledger_check(run, "reel")
        if verdict is not None and not verdict.ok:
            raise ReleaseBlocked(str(verdict) + ".")   # _blocked_reply says "Not posted:" (review F3)

    def _photo_in_use(self, run_id: str):
        """The deck's photo guard (QF-151 P1 round 4, review F1): why another run's post (a Reel cover, a carousel, a
        photo card) already showed a photo, so the carousel never draws it (content_ledger.photo_in_use; its own
        run's Reel is its family). A check that cannot run lets the photo through, said once."""
        from src import content_ledger

        def in_use(path: Any) -> str | None:
            try:
                return content_ledger.photo_in_use(self.db, path, run_id, kind="carousel")
            except Exception as e:   # noqa: BLE001 - fail open, as the booking's check (_ledger_check)
                self._ledger_error(run_id, "carousel", e)
                return None
        return in_use

    def _carousel_repeat(self, post: dict[str, Any], run: dict[str, Any]) -> str | None:
        """Why the carousel's drawn photos repeat another post's (content_ledger.check on its photos alone), or None;
        with none, its booking's ledger rows are recorded again with the drawn photos (the booking recorded an
        undrawn deck). The backstop behind the deck's own guard (_photo_in_use)."""
        import dataclasses

        from src import content_ledger
        try:
            from src import slide_fix
            run = self.db.get_run(post["run_id"]) or run
            run = {**run, "script_payload": slide_fix.source(self.db, run)[1]}   # rc102: its corrected words
            plan = content_ledger.run_plans(run, self._ledger_platforms(), kinds=("carousel",))["carousel"]
        except Exception as e:   # noqa: BLE001 - fail open, said once
            self._ledger_error(post["run_id"], "carousel", e)
            return None
        if not plan.photos:
            return None
        verdict = self._ledger_check(run, "carousel", dataclasses.replace(plan, facts=[], caption="", captions={}))
        if verdict is not None and not verdict.ok:
            return str(verdict)
        content_ledger.record_booked(self.db, plan, post["id"])
        return None

    def _ledger_check(self, run: dict[str, Any], kind: str, plan: Any = None):
        """content_ledger.check of the run's `kind` post (or `plan`), or None when the check could not run: the error is
        logged and said once (_ledger_error), and the caller goes on as if it passed (fail open)."""
        from src import content_ledger
        try:
            if plan is None:
                plan = content_ledger.run_plans(run, self._ledger_platforms(), kinds=(kind,))[kind]
            return content_ledger.check(self.db, plan, label=self.db.run_label)
        except Exception as e:   # noqa: BLE001 - sqlite, an image library, a malformed record: never a block
            self._ledger_error(run.get("run_id") or "", kind, e)
            return None

    def _ledger_error(self, run_id: str, kind: str, exc: Exception) -> None:
        """One Needs-you notice per run: the repeat check could not run, so the post went on without it."""
        log.exception("Content ledger: the repeat check of the %s of %s could not run.", kind, run_id)
        try:
            what = {"reel": "Reel", "carousel": "carousel"}.get(kind, kind)
            _notice(self, f"⚠️ <b>Repeat check skipped</b> for {html.escape(self.db.run_label(run_id))}: the check "
                          f"for a repeated caption or photo could not run ({html.escape(_error_words(exc))}), so its "
                          f"{what} goes on without it. Nothing else changes.",
                    section="info", key=f"ledger-error:{run_id}", run=run_id, replace=True,
                    actions=self._episode_action(run_id))
        except Exception:   # noqa: BLE001 - the notice is best effort; the post goes on
            log.exception("Content ledger: the notice about %s could not be sent.", run_id)

    def _hold_carousel(self, post: dict[str, Any], held: Exception, binding: bool = False,
                       final: bool = False, when: str = "at its slot") -> None:
        """A carousel its slot could not post (carousel_lazy): its booking says why, and one alert gives every
        finding of its drawing and the button that redraws it and posts it in the next slot.

        binding: it no longer matches the review you approved (QF-81b). Its Reel is posted, so that review cannot be
        approved again and a redraw would only hold it again: the alert says it will not post and offers only its
        Details (and the 🏠 every notice has).

        final: nothing is left to draw or post from (QF-81c: its slides gone, all or some (QF-81d), or its plan missing,
        unreadable, corrupt or without a photo to draw), so a redraw cannot help either: the same alert, naming what
        is missing.

        when: when it was held, as its booking records it ("when it was booked": QF-65c, a plan known at Approve to
        have no photo to draw on is held then, final)."""
        from src import carousel_lazy
        # A credit hold's reason is written to be read whole (QF-126): it is never cut inside a clause.
        why = str(held) if isinstance(held, CarouselCreditHold) else str(held)[:400]
        if binding or final:
            if not _write_booking(self.db, post["id"], "failed", expect=post.get("status"), detail={
                    "error": f"held {when}: {held}", "held": True, ("binding" if binding else "final"): True}):
                return   # rc102: cancelled, or held for new words, since it was read: that has its own message
            _notice(self, f"❌ <b>Carousel not posted</b> for {html.escape(self.db.run_label(post['run_id']))}: "
                    f"{html.escape(why)}." + chr(10) * 2
                    + "This carousel will not post. Nothing was posted, and its Reel and other posts are not "
                      "affected.",
                    buttons=[[{"text": "📋 Details", "callback_data": f"cpost:{self.db.run_key(post['run_id'])}"}]],
                    section="needs", key=f"post-failed:{post['id']}", run=post["run_id"], replace=True)
            return
        record = getattr(held, "record", None) or {}
        if not _write_booking(self.db, post["id"], "failed", expect=post.get("status"),
                              detail={"error": f"held at its slot: {held}", "held": True}):
            return
        found = carousel_lazy.summary(record, limit=2400)
        # The clean chat (UI-01): one Needs-you item per held booking (its key), its Redraw an item action that
        # closes it only when redraw_carousel says it was done (notifications.Outcome); the earlier chat's message
        # is sent exactly as before (say() leaves the item fields out with the switch off).
        _notice(self, f"❌ <b>Carousel held</b> for {html.escape(self.db.run_label(post['run_id']))}: "
                f"{html.escape(why)}" + (chr(10) * 2 + html.escape(found) if found else "")
                + chr(10) * 2 + "Nothing was posted. Redraw it once the cause is dealt with; it then posts in the "
                  "next carousel slot, ahead of the other waiting carousels.",
                buttons=[[{"text": "🔁 Redraw and post next slot", "callback_data": f"carredrawask:{post['id']}"}]],
                section="needs", key=f"post-failed:{post['id']}", run=post["run_id"], replace=True)

    def correct_slides(self, command: str, args: str, send_photo: Any = None) -> Any:
        """✏️ Correct the slides of an approved carousel that waits (rc102): its pages, taps and typed words."""
        from src import slide_fix
        return slide_fix.answer(self.db, command, args, self, send_photo)

    def redraw_carousel(self, post_id: Any) -> str:
        """The hold alert's 🔁: the held carousel's drawing is discarded and it waits again, first in line for the
        next carousel slot inside its window, where it is drawn afresh and audited before it posts (QF-81).

        The reply is a notifications.Outcome (UI-01): done only when it waits again for a slot, so the hold's item
        closes then and stays open, saying why, on every refusal."""
        from src import carousel_lazy
        from src.notifications import Outcome
        post = next((p for p in self.db.list_scheduled_posts(("failed",)) if str(p["id"]) == str(post_id)), None)
        if post is None or post["kind"] != "carousel" or not (post.get("detail") or {}).get("held"):
            return Outcome("🖼 That carousel is not held any more: see Posting.", done=False)
        from src import slide_fix
        if slide_fix.is_held(post):   # rc102: it waits for your answer on its corrected slides, not for a drawing
            return Outcome("🖼 That carousel waits for you: see its corrected slides on its page on Posting.",
                           done=False)
        from src.posting_view import carousel_elsewhere
        if other := carousel_elsewhere(self.db, post):   # rc99: another booking of it is booked or out; never twice
            self._close_booking_item(post)
            return Outcome(f"🖼 Not redrawn: the carousel of {html.escape(self.db.run_label(post['run_id']))} "
                           f"{other}. Nothing was changed.", done=False)
        from src.publication_lock import publication_lock
        db_path = getattr(self.db, "db_path", None)
        with run_context(post["run_id"]), stage_context("media"), contextlib.ExitStack() as stack:
            run = self.db.get_run(post["run_id"]) or {}
            if not run.get("master_video_path"):
                return Outcome("🖼 That episode has no run folder to draw from.", done=False)
            try:   # its slot, a preview and "Book again" hold it too: only one of them has this carousel at a time
                if db_path is not None:
                    stack.enter_context(publication_lock(db_path, "carousel:" + post["run_id"], wait=30))
            except ValueError:
                return Outcome("🖼 That carousel is being drawn or posted now. Nothing was changed: look at Posting.",
                               done=False)
            if other := carousel_elsewhere(self.db, post):   # booked again since it was asked above
                self._close_booking_item(post)
                return Outcome(f"🖼 Not redrawn: the carousel of {html.escape(self.db.run_label(post['run_id']))} "
                               f"{other}. Nothing was changed.", done=False)
            # QF-81d: a redraw makes a new deck, not the one booked
            if post["files"] and post["detail"].get("final"):
                return Outcome(
                    f"🖼 The carousel of {html.escape(self.db.run_label(post['run_id']))} can't be redrawn: "
                    "its booked slides are gone, and a new drawing would not be the carousel you approved. "
                    "It will not post, and nothing was changed.",
                    done=False,
                )
            broken = self._approval_broken(post["run_id"])
            if broken:   # QF-81b: it would only be held again at its slot, and take that slot from another episode
                return Outcome(
                    f"🖼 The carousel of {html.escape(self.db.run_label(post['run_id']))} can't be redrawn: "
                    f"{html.escape(broken)}. It will not post, and nothing was changed.",
                    done=False,
                )
            home = slide_fix.source(self.db, run)[0] or Path(run["master_video_path"]).parent
            missing = carousel_lazy.plan_problem(home)
            if missing:  # QF-81c: a redraw draws from this plan, so it would only be held again
                return Outcome(
                    f"🖼 The carousel of {html.escape(self.db.run_label(post['run_id']))} can't be redrawn: "
                    f"{html.escape(missing)}. It will not post, and nothing was changed.",
                    done=False,
                )
            carousel_lazy.discard(home)
            now = datetime.now().astimezone()
            again = {"redraw": True, "priority": True, "priority_at": now.isoformat(),
                     "held_before": post["detail"].get("error")}
            if not _write_booking(self.db, post["id"], "waiting", files=[], detail=again, expect=post.get("status")):
                return Outcome("🖼 That carousel is not held any more: see Posting.", done=False)   # changed meanwhile
            reel_at = post_schedule.carousel_reel(self.db, post)[1]
            label = html.escape(self.db.run_label(post["run_id"]))
            if not post_schedule.first_carousel_slot(reel_at, now=now, slots=cadence.carousel_slots(self.db)):
                # UI-01g round 3: the expiry records why, so Posting says so ("expired: ..."), not "it waited over 7
                # days" (a carousel held at its slot can be past its window well before 7 days after its Reel)
                _write_booking(self.db, post["id"], "expired", detail={
                    **again, "reason": "held at its slot, and a Redraw found no carousel slot left in its window",
                    "window_end": post_schedule.carousel_deadline(reel_at).isoformat(), "expired_at": now.isoformat()}, expect="waiting")
                # UI-01g: the booking has expired, so its hold item goes with it (as a carousel's notice does when it
                # posts or expires: QF-73b). It is never left open offering a Redraw that can no longer work; this
                # reply says why, and Posting shows the booking as expired.
                self._close_booking_item(post)
                return Outcome(f"🖼 The carousel of {label} has no carousel slot left in its window, so it won't post.",
                               done=False)
            # QF-73b: the slot the carousel plan gives it (a carousel chosen first keeps its own); rc86: when the
            # plan gives it none, the reply says so and why (it named its window's first slot, which another holds)
            from src.posting_view import AFTER_REEL, carousel_receipt, carousel_slot_words
            car, why = carousel_receipt(self.db, post["id"], now, self._may_post)
            if not car:
                return Outcome(f"🔁 The carousel of {label} is drawn again and "
                               + html.escape(f"is {why}" if why else f"posts {AFTER_REEL}") + ".", done=True)
            return Outcome(
                f"🔁 The carousel of {label} is drawn again and posts "
                f"{html.escape(carousel_slot_words(self.db, car))}, "
                "if its checks pass.",
                done=True,
            )

    def _rehearsed(self, run_id: str, release: dict[str, Any] | None, dry_run: bool, slides: bool) -> str:
        """What the slots would refuse of a finished package, for its review card ("" when nothing). Its video is not
        asked in a dry run (a test voice or music would be refused each time) nor when the card says already that the
        release gate holds it (`release`, else the report beside its master). A rehearsal that breaks never costs the
        review."""
        from src import rehearsal
        from src.release import release_problems
        try:
            if release is None:
                master = Path((self.db.get_run(run_id) or {})["master_video_path"])
                release = json.loads((master.parent / "release_report.json").read_text(encoding="utf-8"))
            reel = not dry_run and not release_problems(release, dry_run=False)
            kinds = (("reel",) if reel else ()) + (("carousel",) if slides else ())
            return rehearsal.review_note(rehearsal.before_review(self, run_id, kinds))
        except JobCancelled:
            return ""   # the stage boundary after it stops the run
        except Exception:  # noqa: BLE001 - the review goes out; the booked post is rehearsed again each night
            log.exception("The package of %s could not be rehearsed.", run_id)
            return ""

    def _draw_carousel_for_review(self, run_id: str, run_dir: Path, payload: Dict[str, Any], dry_run: bool = True
                                  ) -> Optional[Dict[str, Any]]:
        """A run's carousel drawn for its review (freeze c6 opfb, F2; rc97: production's too): carousel_lazy.
        draw_for_review under the carousel's own lock, with the photos its slot may use. Nothing is booked, queued,
        scheduled or posted, and no slot is consumed. A drawing that fails, or that its checks hold, never fails or
        delays the review: payload["carousel_review_note"] says it on the card. Returns the drawing's record, or None."""
        from src import carousel_lazy
        from src.publication_lock import publication_lock
        try:
            with publication_lock(self.db.db_path, "carousel:" + run_id, wait=30), run_context(run_id):
                with stage_context("media"):
                    record = carousel_lazy.draw_for_review(
                        run_dir, payload, self.multiformat_gen, QualityAuditor(), in_use=self._photo_in_use(run_id),
                        dry_run=dry_run)
        except JobCancelled:
            raise
        except Exception as e:  # noqa: BLE001 - a review drawing never costs the run
            log.warning("Carousel not drawn for review (%s).", e)
            payload["carousel_review_note"] = (
                f"🖼 The carousel could not be drawn yet: {clip_words(str(e) or type(e).__name__, 160)}. Tap 🖼 Preview "
                "carousel to try again; otherwise it is drawn when it takes its slot.")
            return None
        if record is not None:
            if record.get("held") and not payload.get("photo_holds"):   # that hold has its own line on the card
                payload["carousel_review_note"] = (
                    f"🖼 The carousel will not post as it is: {clip_words(str(record['held']), 220)}. The video is not "
                    "affected.")
            log.info("Carousel %s%s.", record["review"]["status"] if record.get("review") else "drawn for review",
                     f"; it would be held at its slot: {record['held']}" if record.get("held") else "")
        return record

    def preview_carousel(self, run_id: str) -> dict[str, Any]:
        """The review card's 🖼 Preview carousel: both copies drawn and audited as the slot would (carousel_lazy.draw;
        reused while nothing changed, so the slot reuses it too). Returns the drawing's record with "run_dir"."""
        from src import carousel_lazy
        from src.publication_lock import publication_lock
        run = self.db.get_run(run_id) or {}
        if not run.get("master_video_path"):
            raise ValueError("This run has no run folder.")
        run_dir = Path(run["master_video_path"]).parent
        if not carousel_lazy.planned(run_dir):
            raise ValueError("This run has no carousel to preview.")
        with publication_lock(self.db.db_path, "carousel:" + run_id, wait=900), run_context(run_id):
            run = self.db.get_run(run_id) or run   # its words now, not those before the wait
            # cancelling its booking leaves an approved run "simulated": the approval itself still says so
            approved = (self.db.get_approval(run_id) or {}).get("decision") == "approved" or run.get("status") in (
                "approved", "scheduled", "publishing", "publish_unknown", "published")
            with stage_context("preview"):   # D-08: every call it makes is the preview's cost, never "writer"
                from src import slide_fix
                home, payload = slide_fix.source(self.db, run) if approved else (None, run.get("script_payload") or {})
                kept = carousel_lazy.load(home or run_dir) or {}
                record = carousel_lazy.draw(   # the slot's photo guard too, so the preview is what posts
                    run_dir, payload, self.multiformat_gen, QualityAuditor(),
                    reuse=not kept.get("held"),   # rc98: one that is held is drawn anew, never shown again as it was
                    in_use=self._photo_in_use(run_id), approved=approved, home=home)
        if not record.get("held"):   # rc98: and what its slot asks after the drawing: its credits, its captions
            from src import rehearsal
            try:
                found = rehearsal.asked(self, run_id, ("carousel",))["carousel"]
            except Exception:  # noqa: BLE001 - the drawing is shown either way
                log.exception("The carousel of %s could not be rehearsed.", run_id)
                found = None
            if found and found.sure and found.problem:
                record = {**record, "held": found.problem}
            elif found and found.sure:
                rehearsal.answered(self.db, run_id)
        return {**record, "run_dir": str(home or run_dir)}   # the folder its drawing is in

    def publish_run(self, run_id: str, dry_run: bool = False, previous_status: str = "queued") -> Dict[str, Any]:
        from src.publication_lock import publication_lock
        with publication_lock(self.db.db_path, run_id, wait=30):
            booking = _POSTING_BOOKING.get()
            if booking is not None and hasattr(self.db, "booking_open") and not self.db.booking_open(booking):
                raise ValueError("Its booking was cancelled; nothing was posted.")
            return self._publish_run_locked(run_id, dry_run, previous_status)

    def _publish_booking(self, booking: int, run_id: str, due: str | None = None, **kw: Any) -> dict[str, Any]:
        """publish_run for a scheduled post: the booking is checked under the run's upload lock, so a booking
        cancelled (an Undo, Posting's cancel) after the caller read it is never posted (QF-69), nor one moved from the
        time `due` its slot read (None: Post now, whatever its time)."""
        token, at = _POSTING_BOOKING.set(int(booking)), _POSTING_DUE.set(due)
        try:
            return self.publish_run(run_id, **kw)
        finally:
            _POSTING_BOOKING.reset(token)
            _POSTING_DUE.reset(at)

    def _claim_with(self, run_id: str, shorts: bool) -> dict[str, Any]:
        """What the claim of a slot is given: its booking, and whose Short its Reel's will be (short_upload.claim_mark),
        written with the claim. Each only when there is one."""
        from src.short_upload import claim_mark
        booking, mark = _POSTING_BOOKING.get(), claim_mark(self.db, run_id) if shorts else {}
        due = _POSTING_DUE.get()
        return {**({"booking": booking} if booking is not None else {}), **({"settings": mark} if mark else {}),
                **({"due": due} if due else {}),
                **({"when": _scheduled_reel_claim} if _SCHEDULED_PASS.get() and booking is not None else {})}

    def _timed_upload(self, run: dict[str, Any], upload):
        """An upload, timed as the run's "upload" stage; its stage budgets are checked once it ends (QF-74)."""
        from src.stage_timer import file_findings
        run_dir = Path(run["master_video_path"]).parent
        try:
            with StageTimer(run_dir).stage("upload"):
                return upload()
        finally:
            try:   # observational: the upload's receipt or error stands, never the budget check's (TG-G4 S1-4)
                file_findings(self.db, run["run_id"], run_dir)
            except Exception as e:  # noqa: BLE001
                log.warning("Stage budgets of %s not checked: %s", run["run_id"], e)

    def _publish_run_locked(self, run_id: str, dry_run: bool = False, previous_status: str = "queued") -> Dict[str, Any]:
        self._check_cancel(run_id)
        run = self.db.get_run(run_id)
        if not run or not run.get("master_video_path"):
            raise ValueError(f"Run '{run_id}' has no rendered video.")
        if run.get("status") == "published":
            return {"status": "published", "already_published": True}
        if run.get("status") in ("publishing", "publish_unknown"):
            raise ValueError("Publication is in progress or its outcome is unknown; reconcile it before retrying.")
        payload, tid = run["script_payload"], run["topic_id"]
        payload = {**payload, "topic_id": payload.get("topic_id") or tid}  # a documentary's payload had none
        from src.delivery_profiles import get_delivery_profile
        profile_name = payload.get("delivery_profile") or ("deep_dive" if run.get("content_format") == "deep_dive" else "reel")
        profile = get_delivery_profile(profile_name).name
        if profile not in ("reel_9x16", "deep_dive_16x9"):
            raise ValueError("No uploader is configured for this delivery profile; use the exported artifacts.")
        if not dry_run and payload.get("origin") == "curated" and not payload.get("human_reviewed"):
            from src.release import ReleaseBlocked
            raise ReleaseBlocked("This run used an unreviewed curated script; it can only be published after review.")
        self._require_release(run, dry_run=dry_run)
        envelope = self.publisher.build_envelope(
            run_id, Path(run["master_video_path"]), Path(run["thumbnail_cover_path"]),
            Path(run["thumbnail_grid_path"]), payload,
            platforms=["youtube"] if profile == "deep_dive_16x9" else None,
        )
        shorts = config.YOUTUBE_SHORTS and profile == "reel_9x16"
        if dry_run:
            self.db.update_run(run_id, "approved")
        elif not self.db.claim_publication(run_id, **self._claim_with(run_id, shorts)):
            if _POSTING_BOOKING.get() is not None and not self.db.booking_open(_POSTING_BOOKING.get()):
                raise ValueError("Its booking was cancelled; nothing was posted.")   # QF-69: cancelled during the checks
            # QF-73: a sensitive topic too close to another one is refused with that reason
            raise ValueError(self.db.topic_problem(run["topic_id"], run_id=run_id, spacing_only=True)
                             or "Publication was already claimed or this run is not ready")
        try:
            pub = self._timed_upload(run, lambda: self.publisher.publish_reel(envelope, dry_run=dry_run))
        except Exception as exc:
            if not dry_run:
                self.db.update_run(run_id, "publish_unknown", error=type(exc).__name__)
                self.topic_engine.record_status(tid, "publish_unknown", run_id=run_id)
                self.db.record_publication(tid, run_id, "coordinator", "unknown",
                                           {"error_type": type(exc).__name__})
            raise
        status = pub["status"]
        credits_said = self._reel_credits_line(envelope) if status == "published" else ""
        if credits_said:
            pub["credits_said"] = credits_said
        receipt = None
        if (status == "published" and config.TELEGRAM_CARDS_V2 and hasattr(self, "telegram_bot")
                and hasattr(self.telegram_bot, "create_publish_receipt")):
            # Made once the Reel's outcome is known, from what was attempted: each platform live or failed as it
            # came out, the Short listed only when it will be attempted (it showed every platform "live", and
            # "Reel & Short" with Shorts off or failed: UI-02). A Reel that failed outright has the alert below.
            receipt = self.telegram_bot.create_publish_receipt(
                run_id, payload.get("title", tid), platforms=_receipt_platforms(envelope["platforms"], shorts),
                initial=_receipt_outcomes(pub, envelope["platforms"]))

        if status == "published":
            self.db.update_run(run_id, "published")
            self.topic_engine.record_status(tid, "published", run_id=run_id)
            log.info("Published %s.", run_id)
            if not receipt:
                urls, missed = pub.get("post_urls") or {}, _missing_reasons(pub)
                links = "\n".join(f"✅ {html.escape(_PLATFORM_NAMES.get(p, p))}: {html.escape(str(urls.get(p) or 'posted'))}"
                                  for p in envelope["platforms"] if p not in missed)
                failed = "".join(f"\n{_failed_line(p, why)}" for p, why in missed.items())
                head = "⚠️ <b>Posted with problems</b>" if failed else "✅ <b>Published</b>"
                # QF-127: posted with the gate off and an unlicensed voice
                said = _voice_gate_off_line(self.publisher, run_id) + (f"\n{credits_said}" if credits_said else "")
                _notice(self, f"{head}\n\n<b>{html.escape(payload.get('title', tid))}</b>\n\n{links}{failed}{said}",
                            section="needs" if failed else "info", key=f"posted:{run_id}", run=run_id, replace=True,
                             actions=self._episode_action(run_id) if failed else None)
        elif status == "simulated":
            self.db.update_run(run_id, "simulated")
            self.topic_engine.record_status(tid, previous_status, run_id=run_id)
            # Back in the queue after a dry run, its Bump was spent on this run: it waits as a fresh topic would, not
            # first again (item 3, 2026-12-09: Yakhchāls came back with priority 7 and /produce made it again)
            self.db.clear_bump(tid)
        elif status == "blocked_unlicensed":
            self.db.update_run(run_id, "approved", error=pub.get("error"))
            self.topic_engine.record_status(tid, "approved", run_id=run_id)
            log.warning("Publishing halted for %s: commercial voice license required.", run_id)
            key = self.db.run_key(run_id)
            from src.provider_watch import voice_name
            _notice(
                self,
                f"🛑 <b>Blocked: unlicensed voice</b>\n\n"
                f"Topic: <b>{html.escape(payload.get('title', tid))}</b>\n"
                f"Voice used: <b>{html.escape(voice_name(pub.get('provider') or 'unknown'))}</b> (not commercially "
                "licensed)\n\n"
                f"{html.escape(voice_licence.vendor_sentence(pub.get('provider')))}\n\n"
                f"👉 <i>Options:</i>\n"
                f"• Voice it again with ElevenLabs on a paid plan (Azure's free tier and edge-tts are test voices). "
                f"{html.escape(voice_licence.recovery())}\n"
                f"• Or execute a simulated publish for testing",
                buttons=[
                    {"text": "🧪 Simulate Publish Only", "callback_data": f"simpub:{key}"},
                    {"text": "🎬 Open it again", "callback_data": f"resend:{key}"}
                ],
                group="needs", section="needs", key=f"unlicensed:{run_id}", run=run_id, replace=True,   # UI-01g
            )
            self._stamp_review(run_id, status, pub)
            return {"status": status, "publish_result": pub}
        elif status == "unknown":
            self.db.update_run(run_id, "publish_unknown", error=pub.get("error"))
            self.topic_engine.record_status(tid, "publish_unknown", run_id=run_id)
            log.error("Publish outcome UNKNOWN for %s. Check the accounts, then `topic requeue %s` if it did not post.", run_id, tid)
            from src.posting_view import where_unsure
            key = self.db.run_key(run_id)
            _notice(
                self,
                f"⚠️ <b>Publish unconfirmed</b>\n\n<b>{html.escape(self.db.run_label(run_id))}</b>\n\n"
                f"The upload may have gone through ({html.escape(str(pub.get('error') or 'no confirmation received')[:200])}). "
                f"I won't retry automatically, to avoid a duplicate post. Check {where_unsure(self.db, run_id)}, then "
                "tell me:",
                buttons=notifications.upload_question(key),
                group="needs", section="needs", key=notifications.UNCONFIRMED_PREFIX + run_id, run=run_id,
                replace=True,   # UI-01g
            )
        else:
            self.db.update_run(run_id, "failed", error=pub.get("error"))
            self.topic_engine.record_status(tid, "failed", run_id=run_id)
            log.error("Publishing failed for %s: %s", run_id, pub.get("error"))
            from src.posting_view import LOOK_FIRST
            from src.recovery import POST_FAILED
            if not dry_run:   # before it is said: the video is made, so this waits for you (recovery.yours_to_send)
                self.db.set_setting(POST_FAILED + run_id, "1")
            retry = [{"text": "🔁 Retry Reel", "callback_data": f"retryreelask:{self.db.run_key(run_id)}"}] if (
                not dry_run and profile == "reel_9x16") else []
            _notice(self, f"❌ <b>Publish failed</b>\n\n<b>{html.escape(self.db.run_label(run_id))}</b>\n<blockquote expandable>{html.escape(str(pub.get('error') or 'no error details were returned')[:500])}</blockquote>\n"
                    + (f"{LOOK_FIRST} " if "upload-post:" in str(pub.get("error") or "") else "Nothing was posted. ")
                    # QF-194: its topic is set aside (failed), never "back in the queue for a retry"
                    + html.escape(topic_disposition(self.db, run_id)
                                  or "Open Queue to see where its topic stands."),
                    group="needs", section="needs", key=f"fail:{run_id}", run=run_id,
                    actions=retry + [{"text": "Details", "callback_data": f"chist:{self.db.run_key(run_id)}"}]
                    + (disposition_actions(self.db, run_id) or [{"text": "📋 Queue", "callback_data": "qrefresh:"}]))
        if profile == "reel_9x16" and status == "published" and not dry_run:
            self._facebook_finishing(run_id)  # its cover and captions on Facebook, as soon as it is up
        if shorts and status in ("published", "simulated"):
            pub["youtube_short"] = short = self._private_first(run_id, envelope, dry_run) or self._timed_upload(
                run, lambda: self.publisher.publish_short(envelope, dry_run=dry_run))
            if short["status"] == "later":   # private first: not public yet, and nothing for you to do
                if receipt:
                    receipt.update_platform("youtube", "later", error=short["error"])
            elif short["status"] == "published":
                if receipt:
                    yt_urls = list(short.get("post_urls", {}).values())
                    receipt.update_platform("youtube", "live", url=yt_urls[0] if yt_urls else None)
                else:
                    links = "\n".join(html.escape(str(v)) for v in short.get("post_urls", {}).values())
                    _notice(self, f"▶️ <b>YouTube Short posted</b> ({html.escape(config.YOUTUBE_SHORTS_PRIVACY)})\n"
                                f"<b>{html.escape(payload.get('title', tid))}</b>\n{links}", section="info", run=run_id,
                            key=f"went-out:short:{run_id}")
            elif short["status"] == "skipped" and receipt:   # no uploader set up: not attempted, said in plain words
                receipt.update_platform("youtube", "skipped", error="no account that can upload Shorts is set up")
            elif short["status"] in ("failed", "unknown", "blocked_unlicensed"):
                # R6-2: Upload-Post's own words, never its answer dumped; its "failed" is not YouTube refusing the
                # Short (operator ruling 2026-12-19), so it is unconfirmed until looked up, never "not posted"
                said = _short_words(short)
                if short["status"] == "failed":
                    said = f"Upload-Post says it failed: {said}" + _short_limit(short)
                if receipt:
                    receipt.update_platform("youtube", "failed" if short["status"] == "blocked_unlicensed"
                                            else "unknown", error=said)
                else:
                    # The Reel stands either way; an unknown Short is checked by hand, never re-sent blindly.
                    head = "not posted" if short["status"] == "blocked_unlicensed" else "unconfirmed"
                    _notice(self, f"⚠️ <b>YouTube Short {head}</b>\n"
                                f"<b>{html.escape(payload.get('title', tid))}</b>: the Reel is unaffected.\n"
                                f"{html.escape(said[:500])}", section="needs", run=run_id,
                                key=f"short:{run_id}", replace=True,   # UI-01g: one item per run's Short
                                 actions=self._short_actions(run_id))
        if receipt and status == "published":
            # Its carousel and TikTok as booked, never a fixed promise (it said "its next slot" whether or not any
            # was booked: UI-02); Posting has their times.
            booked = {p["kind"] for p in self.db.list_scheduled_posts(("pending", "waiting"), run_id=run_id)}
            follow = [name for kind, name in (("carousel", "carousel"), ("tiktok", "TikTok")) if kind in booked]
            verb = "follow" if len(follow) > 1 else "follows"
            lines = [credits_said] if credits_said else []
            lines += [f"◽ Its {' and '.join(follow)} {verb} as booked (see Posting)."] if follow else []
            receipt.finalize(follow_up="\n".join(lines)
                             + _voice_gate_off_line(self.publisher, run_id, lead="\n" if lines else ""))
        if dry_run and profile == "reel_9x16" and status == "simulated":
            # A live approval books the carousel for its slot; a dry run skipped it entirely, so it never tested it.
            # It is simulated here, each request as it would be sent.
            run_dir = Path(run["master_video_path"]).parent
            slides = sorted(str(p) for p in (run_dir / "carousel").glob("carousel_slide_*.jpg"))
            if getattr(config, "TIKTOK_POSTS", False):   # QF-152: its TikTok request as it would be sent
                from src.release import ReleaseBlocked
                try:
                    pub["tiktok"] = self.publisher.publish_tiktok(envelope, "dry-run", dry_run=True)
                except ReleaseBlocked as e:   # the card did not cover it: a live approval would not book it either
                    pub["tiktok"] = {"status": "failed", "error": _unprefixed(e)}
            from src import carousel_lazy
            if carousel_lazy.planned(run_dir) and not slides:   # drawn only when it takes a real slot (QF-81)
                pub["carousel"] = {"status": "deferred", "reason": "drawn only when it takes a carousel slot"}
            if slides:
                try:
                    caption, comment = self._carousel_request(run_id, payload, slides)
                    pub["carousel"] = self.publisher.publish_photos(run_id, tid, "carousel", slides, caption=caption,
                                                                    dry_run=True, **({"first_comment": comment} if comment else {}))
                except ValueError as e:   # its caption is not the one the review card showed (QF-43)
                    pub["carousel"] = {"status": "failed", "error": str(e)}
        self._stamp_review(run_id, status, pub)
        return {"status": status, "publish_result": pub}

    def _stamp_review(self, run_id: str, status: str, pub: Dict[str, Any]) -> None:
        """The review card's receipt: what was approved and what actually happened (never fails publishing)."""
        try:
            if status == "simulated":
                done = ["Reel"] + (["YouTube Short"] if (pub.get("youtube_short") or {}).get("status") == "simulated" else [])
                if (pub.get("carousel") or {}).get("status") == "simulated":
                    done.append("carousel" + (" (Instagram and Facebook copies)" if pub["carousel"].get("planned_parts", 0) > 1 else ""))
                if (pub.get("tiktok") or {}).get("status") == "simulated":
                    done.append("TikTok")
                text = "✅ <b>Approved · dry run</b>: nothing was posted. Simulated: " + ", ".join(done) + "."
                if (pub.get("carousel") or {}).get("status") == "deferred":
                    text += " The carousel is drawn only when it takes a carousel slot, so a dry run does not draw it."
                if (pub.get("tiktok") or {}).get("status") == "failed":
                    text += " TikTok: " + html.escape(str(pub["tiktok"].get("error") or "")[:300])
                elif (pub.get("tiktok") or {}).get("status") == "held":   # review round 4, F2
                    text += " TikTok: held, not simulated: " + html.escape(str(pub["tiktok"].get("error") or "")[:300])
            elif status == "published":
                urls = dict(pub.get("post_urls") or {})
                for url in ((pub.get("youtube_short") or {}).get("post_urls") or {}).values():
                    urls["youtube short"] = url
                problems = dict(_missing_reasons(pub))
                short = pub.get("youtube_short") or {}
                if short.get("status") == "blocked_unlicensed":   # the voice gate: nothing was uploaded
                    problems["youtube short"] = str(short.get("error") or "")
                # An unknown Short is unconfirmed, never a ❌ (QF-198: the stamp, receipt and Runs say the same); a
                # failed one is Upload-Post's word, not YouTube's (ruling 2026-12-19, R6-2)
                why = html.escape(_short_words(short))   # never a dump
                unsure = (f"\n⚠️ YouTube Short: unconfirmed ({why}); check YouTube before retrying"
                          if short.get("status") == "unknown" else
                          f"\n⚠️ YouTube Short: Upload-Post says it failed ({why}).{html.escape(_short_limit(short))}"
                          if short.get("status") == "failed" and _short_limit(short) else
                          f"\n⚠️ YouTube Short: Upload-Post says it failed ({why}), which is not YouTube refusing it: "
                          "look in YouTube Studio before retrying" if short.get("status") == "failed" else "")
                # The outcome as it is: a platform that failed is named, never folded into "posted" (UI-02)
                text = (("⚠️ <b>Approved · posted with problems</b>" if problems else
                         "⚠️ <b>Approved · posted, partly unconfirmed</b>" if unsure else "✅ <b>Approved · posted</b>")
                        + "".join(f"\n✅ {html.escape(_PLATFORM_NAMES.get(k, k))}: {html.escape(str(v))}" for k, v in urls.items())
                        + "".join(f"\n{_failed_line(k, why)}" for k, why in problems.items()) + unsure
                        + _voice_gate_off_line(getattr(self, "publisher", None), run_id)
                        + (f"\n{pub['credits_said']}" if pub.get("credits_said") else ""))
            elif status == "unknown":
                text = ("⚠️ <b>Approved · publish unconfirmed</b>: check the accounts, then answer the "
                        "PUBLISH UNCONFIRMED alert (It posted / It didn't post).")  # it sits above the panel
            elif status == "blocked_unlicensed":
                text = "🛑 <b>Approved · blocked</b>: the voice has no commercial licence; nothing was posted."
            else:
                from src.posting_view import LOOK_FIRST
                text = "❌ <b>Approved · not posted</b>: " + html.escape(str(pub.get("error") or status)[:300])
                if "upload-post:" in str(pub.get("error") or ""):
                    text += f"\n{LOOK_FIRST}"
            self.telegram_bot.stamp_review_outcome(run_id, text)
        except Exception as e:
            log.debug("Could not stamp the review card for %s: %s", run_id, e)


def run_outputs_line(res: Dict[str, Any]) -> str:
    """The `test` command's line on what the run made, read from the run's folder (beside the master), not from the
    result: a run the release gate blocked returns no "carousel" key, and the line said "carousel slides: 0" with
    slides on disk (freeze c6 capgate, audit item 12). A carousel is drawn at its
    posting slot (carousel_lazy, QF-81): a run that reached none says so instead of counting no slides."""
    master = res.get("master_video")
    if not master:
        return f"Carousel slides: {len(res.get('carousel') or [])} (no run folder recorded)"
    from src import carousel_lazy
    run_dir = Path(master).parent
    slides = carousel_lazy.drawn(run_dir)
    status = f" (status: {res['status']})" if res.get("status") else ""
    if slides:
        return f"Carousel slides on disk: {len(slides)}"
    review = carousel_lazy.review_line(run_dir)   # F2: a dry run's carousel drawn for review, as it lies on disk
    if review:
        return review[:1].upper() + review[1:] + status
    if carousel_lazy.planned(run_dir):
        return "Carousel not drawn: it is drawn at its posting slot, and this run reached none" + status
    return "Carousel slides on disk: 0"


def regeneration_note(feedback: dict[str, Any]) -> str:
    """A regeneration's reason and the operator's whole note, as its cards show it: each card shortens it only past
    its own limit (rc88: a 160-character cap cut it at 'inhabited' with 2,366 characters to spare)."""
    from src.improve import REASONS
    text = " ".join(str(feedback.get("text") or "").split())
    return REASONS.get(feedback["reason"], feedback["reason"]) + (f": {text}" if text else "")


_FINDINGS = re.compile(r"(\d+) (?:untraceable|blocking) claim\(s\)")


def findings_count(notes: str) -> int:
    """How many claims a rejection names (the fact checkers' "N untraceable/blocking claim(s)"), for the progress
    card; 0 when it names none (a structural rejection)."""
    return sum(int(n) for n in _FINDINGS.findall(notes or ""))


_BLOCKED_CLAIM = re.compile(r"(?:^|[:;]\s)'(.{8,}?)' \(", re.MULTILINE)


def blocked_claims(notes: str) -> list[str]:
    """The claims a rejection quotes ("'<claim>' ([narration]; unsupported: ...)"), in order, for the review card's
    record of a repaired draft (L2)."""
    return list(dict.fromkeys(_BLOCKED_CLAIM.findall(notes or "")))


def library_off_subject_findings(saved: dict[str, Any], sheet: dict[str, Any], judged: dict[str, Any]) -> str:
    """A library script's claims its fact check traced to facts the sheet gate leaves out for this run (L2,
    fact_sheet.on_subject), as revision findings: each is replaced from the facts that remain or removed, and the
    revision is fact-checked again. "" when none rests on them alone."""
    left_out = {f["id"] for f in sheet.get("facts") or []} - {f["id"] for f in judged.get("facts") or []}
    claims = [a for a in saved.get("fact_audits") or []   # only those no remaining fact also supports
              if isinstance(a, dict) and a.get("fact_ids") and set(a["fact_ids"]) <= left_out]
    if not claims:
        return ""
    quoted = "; ".join(f"'{a.get('claim')}' ([{a.get('where') or 'narration'}])" for a in claims)
    return (f"OFF SUBJECT: {len(claims)} claim(s) rest on facts that are not about the topic's subject and are no "
            f"longer verified facts for it: {quoted}. Replace each with a verified fact, or remove it.")


def with_earlier_rejections(notes: str, earlier: List[str]) -> str:
    """This draft's findings, plus every earlier draft's, as claims never to restate. Each revision saw
    only the latest findings, and the same unsupported premise came back reworded in each draft until
    the run failed ("built before farming", production 2026-10-23)."""
    if not earlier:
        return notes
    history = "\n".join(f"- {n[:600]}" for n in earlier)
    return (notes + "\n\nRejected in earlier drafts of this script. Do not restate these claims or their idea in "
            "any wording, anywhere: title, caption, first comment, narration, on-screen text, slides or graphics. "
            "If the topic's framing depends on one, frame it with facts the research notes do support:\n" + history)


_undo_clock = time.time    # the Undo window's clock and wait (tests replace them)
_undo_sleep = time.sleep
UNDO_POLL_SECONDS = 2.0


def undone_before_acting(db, run_id: str, decision: str, bot=None) -> bool:
    """Claims the review's decision before acting on it (REVIEW_CLAIM_PREFIX: its decision time), then reads
    it again: True when the card's Undo reopened it first, so the wait goes on. The undo
    (db.undo_review_decision) refuses once the claim holds the decision's time; both are single writes, so
    exactly one of them wins.

    A decision tapped in Telegram is claimed only once its Undo window (config.REVIEW_UNDO_MINUTES) has
    passed, so the card's Undo works for the whole window it offers (it lasted one 5 s poll: review 1 of UI-02).
    The wait reads the decision again every UNDO_POLL_SECONDS meanwhile. On the claim the card's Undo button is
    removed (`bot.close_undo`)."""
    if not (hasattr(db, "get_approval") and hasattr(db, "set_setting")):
        return False
    approval = db.get_approval(run_id) or {}
    stamp = str(approval.get("decision_timestamp") or "")
    if approval.get("decision") != decision:
        return _reopened(approval)
    if not stamp:
        return False
    from src.telegram_bot import telegram_decision, undo_until

    def changed(now: dict) -> bool:
        return now.get("decision") != decision or str(now.get("decision_timestamp") or "") != stamp

    tapped = telegram_decision(approval)
    until = undo_until(approval) if tapped else None
    if until is not None and _undo_clock() < until:
        log.info("The %s of %s can be undone on its card until its window ends; acting after it.", decision, run_id)
    while until is not None and _undo_clock() < until:
        _undo_sleep(max(0.0, min(UNDO_POLL_SECONDS, until - _undo_clock())))
        now = db.get_approval(run_id) or {}
        if changed(now):
            log.info("The %s of %s was undone on its card before it was acted on; waiting again.", decision, run_id)
            return bool(now)
    db.set_setting(REVIEW_CLAIM_PREFIX + run_id, stamp)
    now = db.get_approval(run_id) or {}
    if changed(now) and _reopened(now):
        log.info("The %s of %s was undone on its card before it was acted on; waiting again.", decision, run_id)
        return True
    if tapped and bot is not None and hasattr(bot, "close_undo"):
        bot.close_undo(run_id)      # claimed: no Undo stays tappable
    return False


def slot_clock(db, run_id: str) -> datetime | None:
    """The time an approved Reel's slot is picked from: its decision's time when that was at most the Undo window and
    half an hour ago (the window was sized for a slot from then: _approval_window), otherwise None (now)."""
    try:
        decided = datetime.fromisoformat(str((db.get_approval(run_id) or {}).get("decision_timestamp")))
    except (TypeError, ValueError, AttributeError):
        return None
    if decided.tzinfo is None:
        return None
    age = datetime.fromtimestamp(_undo_clock()).astimezone() - decided
    return decided if timedelta(0) <= age <= timedelta(minutes=float(config.REVIEW_UNDO_MINUTES) + 30) else None


def _reopened(approval: dict[str, Any]) -> bool:
    """The review changed after the wait read its decision: an Undo reopened it, or it was decided again since."""
    return approval.get("decided_by") == UNDONE_BY or approval.get("decision") not in (None, "pending") and bool(approval)


_PLATFORM_NAMES = {"instagram": "Instagram", "facebook": "Facebook", "youtube": "YouTube",
                   "youtube short": "YouTube Short"}


def _missing_reasons(pub: dict[str, Any]) -> dict[str, str]:
    """{platform: why it was not posted} for each platform a published Reel missed (publisher.platform_errors,
    or the merged error for a result recorded before it)."""
    reasons = pub.get("platform_errors") or {}
    return {p: str(reasons.get(p) or pub.get("error") or "no reason was returned") for p in pub.get("missing_platforms") or []}


def _short_limit(out: dict[str, Any]) -> str:
    """" <when YouTube's daily upload limit resets>." for a Short refused for it, while that is still ahead (rc88:
    a retry before then fails again), else ""."""
    from src.posting_view import short_limit_line
    from src.publisher import short_retry_after
    until = short_retry_after([{"retry_after": out.get("retry_after")}])
    return f" {short_limit_line(until)}." if until else ""


def _short_words(out: dict[str, Any]) -> str:
    """A Short outcome's reason in plain words; with the daily limit's reset said in operator time (_short_limit),
    without Upload-Post's own UTC repeat of it (rc88 round 2)."""
    from src.posting_view import without_reset
    reason = str(out.get("reason") or out.get("error") or "")
    return _plain_reason(without_reset(reason) if _short_limit(out) else reason)


def _plain_reason(reason: Any) -> str:
    from src.telegram_bot import plain_reason
    return plain_reason(reason)


def _failed_line(platform: str, reason: str) -> str:
    """'❌ Instagram: <plain reason>' (HTML)."""
    return f"❌ {html.escape(_PLATFORM_NAMES.get(platform, platform))}: {html.escape(_plain_reason(reason))}"


def _voice_gate_off_line(publisher: Any, run_id: str, what: str = "", lead: str = "\n") -> str:
    """The receipt's line for an upload of this run that went out with a voice the licence table does not license
    because the gate is switched off, as the publisher noted it once the upload had returned published
    (publisher.MetaPublisher.voice_posted, QF-127), as HTML; "" for any other upload, and for one that did not
    publish. `what`: "Reel" or "YouTube Short"; by default the Reel's note, else
    the Short's."""
    notes = (getattr(publisher, "voice_notes", None) or {}).get(run_id) or {}
    said = notes.get(what) if what else (notes.get("Reel") or notes.get("YouTube Short"))
    return f"{lead}⚠️ {html.escape(str(said))}" if said else ""


def _start_notice_errors() -> tuple[type[BaseException], ...]:
    """What a start notice catches and logs: the store, the network and whatever the sender can raise on a message it
    cannot build or send (a ValueError or TypeError from a malformed item, a KeyError or IndexError from its fields, a
    RuntimeError from a closed client). Named, not `except Exception`; a notice never stops a start (REVIEW-ops0 b)."""
    import sqlite3

    import requests
    return (sqlite3.Error, OSError, AttributeError, requests.RequestException, ValueError, TypeError, LookupError,
            RuntimeError)


def say_voice_gate(db, bot, dry_run: bool) -> None:
    """At a service's start (QF-127): with VOICE_REQUIRE_LICENSED=false on a process whose runs are real, the one
    Needs-you item "Voice licence gate is off" (key voice-gate-off, replaced, never stacked); with the gate on, or
    on a dry-run process (`dry_run`: the mode the bot or the daemon starts its runs in), nothing is said and an
    earlier item is resolved. Never stops a start: what the store or the sender can raise is logged."""
    try:
        note = voice_licence.gate_off_note(dry=bool(dry_run))
        if note:
            notifications.say(bot.notify, "⚠️ <b>Voice licence is not checked</b>\n\n" + html.escape(note)
                              + " Until then each post with such a voice is marked.",
                              group="needs", section="needs", key=voice_licence.GATE_OFF_KEY, replace=True,
                              actions=[{"text": "📊 Status", "callback_data": "cstat:"}])
        elif config.TELEGRAM_CLEAN_CHAT:
            notifications.close_key(db, voice_licence.GATE_OFF_KEY)
    except _start_notice_errors() as e:   # a notice never stops a start
        log.warning("The voice licence gate's state was not said: %r", e)


NARRATOR_KEY = "narrator-identity"


def say_narrator_identity(db, bot) -> None:
    """At a service's start (QF-78 review): when ElevenLabs is configured and its voice is not the narrator of
    data/voice/voices.json (or the listening record no longer backs it), the one Needs-you item "Narrator is not the
    reviewed voice" (key narrator-identity, replaced, never stacked), on a dry-run process too: a dry run never
    checks the narrator, so a development bot would otherwise hear of it only from health --live or a real run's
    pre-flight. With the narrator in order nothing is said and an earlier item is resolved. Data only, no request;
    never stops a start: what the store or the sender can raise is logged."""
    from src.ops import PreFlightHealthChecker
    try:
        problems = PreFlightHealthChecker.narrator_problems() if config.is_configured(config.ELEVENLABS_API_KEY) else []
        if problems:
            log.warning("Narrator check at start: %s", "; ".join(problems))
            notifications.say(bot.notify, "⚠️ <b>The voice is not the approved one</b>\n\n"
                              + "\n".join("• " + html.escape(p) for p in problems)
                              + "\nNo video for posting starts until it is; a test run uses the voice in the settings.",
                              group="needs", section="needs", key=NARRATOR_KEY, replace=True,
                              matter="; ".join(problems),
                              actions=[{"text": "📊 Status", "callback_data": "cstat:"}])
        elif config.TELEGRAM_CLEAN_CHAT:
            notifications.close_key(db, NARRATOR_KEY)
    except _start_notice_errors() as e:   # a notice never stops a start
        log.warning("The narrator's state was not said: %r", e)


def _receipt_platforms(requested: list[str], shorts: bool) -> list[str]:
    """The publish receipt's rows: what was attempted, in order (a documentary's YouTube video is "youtube-video";
    "youtube" is the Reel's Short, listed only when it will be attempted)."""
    rows = [p for p in ("instagram", "facebook") if p in requested]
    rows += ["youtube-video"] if "youtube" in requested else []
    return rows + (["youtube"] if shorts and rows and "youtube" not in requested else [])


def _receipt_outcomes(pub: dict[str, Any], requested: list[str]) -> dict[str, dict[str, Any]]:
    """The receipt's first state from a published result: each requested platform it did not miss is live (with
    its link when one was returned), each missed one failed with its reason."""
    urls, missed = pub.get("post_urls") or {}, _missing_reasons(pub)
    row = {"youtube": "youtube-video"}
    out = {row.get(p, p): {"status": "live", "url": urls.get(p) if isinstance(urls.get(p), str) else None}
           for p in requested if p not in missed}
    out.update({row.get(p, p): {"status": "failed", "error": why} for p, why in missed.items()})
    return out


# What a worker's result file carries: "handed_off" too, or the launcher never learnt its review was handed over (the
# daemon read every hand-off as an undelivered review, and stopped the batch)
WORKER_RESULT_KEYS = ("status", "run_id", "handed_off", "error", "reason")


def _write_result(path: Optional[str], result: Dict[str, Any]) -> None:
    """The worker's outcome for the daemon that started it (never fails the run)."""
    if not path:
        return
    try:
        Path(path).write_text(json.dumps(result, default=str), encoding="utf-8")
    except OSError as e:
        log.warning("Could not write the run result to %s: %s", path, e)


def end_suggestions(db) -> None:
    """At each start: what is left of the suggestions that asked you something is closed quietly
    (improve.end_suggestions); a failure never keeps the bot from starting."""
    from src import improve
    try:
        improve.end_suggestions(db)
    except Exception as e:  # noqa: BLE001 - tried again at the next start
        log.warning("The old suggestions were not closed: %s", e)


RULES_TEST_FAILED = "rules-test-failed"   # setting: since when the test of writing rules fails; "" once one ends well


def rules_tested(bot, db, error: Exception | None) -> None:
    """How the night's test of new writing rules ended. The first failure is said once, silently (2026-10-24: it failed
    every night for days as a log line only); the nights after it only in the log, until one has ended well."""
    failed = bool(db.get_setting(RULES_TEST_FAILED))
    if error is None:
        if failed:
            db.set_setting(RULES_TEST_FAILED, "")
        return
    log.warning("The test of new writing rules failed: %s", error)
    if failed:
        return
    from src.control import short_reason
    bot.notify("🧭 <b>The test of writing rules stopped</b>\n\nVideos and posts go on as before. It tries "
               "again each night; this is said once.\n"
               f"<blockquote expandable>{html.escape(short_reason(str(error), 600))}</blockquote>", silent=True,
               group="info", key="improvement-cycle")
    db.set_setting(RULES_TEST_FAILED, datetime.now(UTC).isoformat())


def proposal_notice(bot, db, proposal: dict[str, Any]) -> None:
    """A writing rule that won its test, for the operator's yes or no. The clean chat makes them one item (design
    §6.1.3: the 29 Oct three-card complaint); otherwise each is its own card with its buttons."""
    from src import improve
    if not config.TELEGRAM_CLEAN_CHAT:
        text, buttons = improve.card(proposal)
        bot.notify(text, buttons=buttons, record_alert=False, group="needs")   # Needs you: it rings (QF-71)
        return
    # A condition item (UI-01b): it follows the ledger, and resolves itself once every rule is decided.
    from src import notice_conditions
    notice_conditions.sync(db)
    kick = getattr(getattr(bot, "layout", None), "kick", None)
    if callable(kick):
        kick()


POLL_BACKOFF_SECONDS, POLL_BACKOFF_MAX = 10, 120


def booked_share_alike(db: Any) -> list[str]:
    """Each run with a post still to go out whose approved copy has today's share-alike sentence: what a release before
    rc92 would refuse (docs/deployment.md, "Recovery and rollback"). Read only."""
    from src import publishable
    from src.credits import SHARE_ALIKE_NOTICE
    kinds: dict[str, list[str]] = {}
    for post in db.list_scheduled_posts(("pending", "waiting", "blocked")):
        kinds.setdefault(post["run_id"], []).append(f"{post['kind']} {post.get('due_at') or 'waiting for its slot'}")
    out = []
    for run_id, posts in kinds.items():
        copy = publishable.shown_record(db, run_id).get("copy") or {}
        payload = (db.get_run(run_id) or {}).get("script_payload") or {}
        texts = [*copy.values(), payload.get("caption"), payload.get("description")]
        if any(SHARE_ALIKE_NOTICE in str(text) for text in texts):
            out.append(f"{db.run_label(run_id)} ({run_id}): {'; '.join(posts)}")
    return out


def credits_pages_command(db: Any, action: str, run_ids: list[str], out: Path | None, push: bool) -> int:
    """`credits-pages`: writes files only, into --out, unless --push says to publish them (rc91)."""
    from src import credits_page
    if action == "share-alike":
        booked = booked_share_alike(db)
        print(f"{len(booked)} booked run(s) carry the share-alike sentence rc91 and rc89 do not know.")
        for line in booked:
            print(line)
        return 0
    why = credits_page.setup_problem()
    if action == "status":
        print(f"Short captions are {'off: ' + why if why else 'on, at ' + credits_page.address_of('')}")
        print(credits_page.token_report() if config.CREDITS_PAGE_GIT_REMOTE else
              "CREDITS_PAGE_GIT_REMOTE is empty: files are written and nothing is published.")
        return 0
    if push and (why or not config.CREDITS_PAGE_GIT_REMOTE):
        print(f"Nothing was published: {why or 'CREDITS_PAGE_GIT_REMOTE is empty'}.")
        return 1
    if not push and out is None:
        print("Say where to write the files with --out, or publish them with --push.")
        return 1
    try:
        updates, left = credits_page.past_updates(db, run_ids)
        slugs = credits_page.publish_pages(updates) if push else credits_page.write_files(Path(out or "."), updates)
    except credits_page.PageProblem as e:
        print(f"Not done: {e}.")
        return 1
    print(f"{'Published' if push else 'Written'}: {len(set(slugs))} page(s) for {len(updates)} run(s).")
    for line in left:
        print(f"Left out: {line}")
    return 0


def _undelivered(bot, run_id: str) -> bool:
    """The review of `run_id` was not delivered (a configured bot said so with its "Review not delivered" item)."""
    check = getattr(bot, "review_undelivered", None)
    return bool(callable(check) and bot.is_configured() and check(run_id))


def poll_loop(bot, handler) -> None:
    """Polls Telegram until interrupted. A transport failure (a timeout, a 5xx, a dropped connection) is
    routine on a long poll: one line and a growing wait, not a traceback (hundreds of them buried the real
    errors in both logs, 2026-10-24). Anything else is still logged in full."""
    from src.control import short_reason
    from src.telegram_bot import transport_error
    backoff = POLL_BACKOFF_SECONDS
    while True:
        try:
            bot.poll_once(handler)
            backoff = POLL_BACKOFF_SECONDS
        except KeyboardInterrupt:
            raise
        except BaseException as e:
            if transport_error(e):
                log.warning("Telegram unreachable (%s); polling again in %d s.", short_reason(str(e), 160), backoff)
                time.sleep(backoff)
                backoff = min(backoff * 2, POLL_BACKOFF_MAX)
            else:
                log.exception("Telegram polling error (will retry): %s", e)
                time.sleep(POLL_BACKOFF_SECONDS)


REMAKE_STATUSES = ("failed", "timed_out", "rejected", "regenerate")  # runs with a video that Re-render makes again without paying twice
PROMOTABLE_STATUSES = ("simulated", "approved")  # a finished dry run that "Post for real" may publish
PROMOTED_PREFIX = "promoted:"  # setting: the run was promoted to real posting (and when)
# Whether the posting process posts only promoted runs (a dry-run daemon or bot), so Posting and Slots show what
# will really go out (src/posting_view.py, as _may_post decides).
POSTS_ONLY_PROMOTED_KEY = "posts_only_promoted"


def record_posting_mode(coordinator) -> None:
    """Keeps whether this process posts only promoted runs, for Posting and Slots; never stops a start."""
    try:
        coordinator.db.set_setting(POSTS_ONLY_PROMOTED_KEY, "true" if coordinator.only_promoted else "false")
    except Exception as e:
        log.debug("Posting mode not recorded: %s", e)


def graph_reason(error: Exception) -> str:
    """What a Graph refusal means, in words of ours with its numbers (never Meta's own sentence, which may repeat the
    token: src/token_mask.py); any other error as it is, masked before it is cut."""
    from src.token_mask import meta_tokens, words
    if getattr(error, "status", None) is not None:
        return words(error.status, getattr(error, "code", None), getattr(error, "subcode", None))
    return meta_tokens(str(error))[:300]


def cover_job(jobs) -> list[tuple[str, Any, Any]]:
    """Cycle 0 round 8 (operator ruling 6, panel MG-3): the deep dive's cover surfaces drawn one by one, each refusal
    (refusal.LayoutError, the one refusal type) kept with its surface instead of aborting the rest: [(surface,
    result or None, error or None)]. Any other error propagates."""
    from src.refusal import LayoutError
    out = []
    for name, fn in jobs:
        try:
            out.append((name, fn(), None))
        except LayoutError as e:
            out.append((name, None, e))
    return out


def cover_job_results(results, payload: dict[str, Any]) -> list[Any]:
    """The cover job's results in order, None for a refused surface; every refusal recorded in payload["layout_holds"]
    (surface, class, code, reason) for the review card (telegram_bot.layout_hold_lines). Round 8 (lander ruling): the
    run is held, not stopped: it reaches the review card with the refusal on it, and the release gate's thumbnail
    checks fail, so it cannot be approved without its covers."""
    from src.refusal import record
    for name, _, e in results:
        if e is not None:
            log.error("%s refused: %s", name, e)
            payload.setdefault("layout_holds", []).append(record(e, name))
    return [r for _, r, _ in results]


def note_photo_pages(run_dir: Path, photos: list[Path]) -> int:
    """Records the Commons page id of each real photo that must be credited in the run's folder
    (credits.find_page_ids), and returns how many were found; none when CREDIT_SHORT_SOURCE_LINKS is off."""
    from src.ai_label import real_stills
    from src.credits import find_page_ids, short_link_lookup
    from src.multi_format import photo_credit
    from src.typography import is_video
    lookup = short_link_lookup()
    stills, _ = real_stills([p for p in photos if p and not is_video(Path(p))])
    return find_page_ids(run_dir, [photo_credit(p) for p in dict.fromkeys(stills)], lookup) if lookup else 0


def prepared_still(path):
    """A still as the video uses it: upscaled when low-resolution, then gently colour and brightness balanced
    (src/colour_balance.py). Nothing else is altered: the people in it are shown as its source published them."""
    return colour_balance.balanced(ensure_resolution(path))


def beat_of_line(beats: List[Dict[str, Any]], line: str) -> Optional[int]:
    """The beat (1-based) that says most of `line`'s words (a narration sentence; beats are cut by time, not by
    sentence), None when none says any."""
    words = set(re.findall(r"[a-z0-9']+", (line or "").lower()))
    if not words:
        return None
    best, at = 0, None
    for i, b in enumerate(beats or [], 1):
        n = len(words & set(re.findall(r"[a-z0-9']+", str(b.get("text") or "").lower())))
        if n > best:
            best, at = n, i
    return at


def beat_where(beat: int, beats: List[Dict[str, Any]]) -> str:
    """Where a video-check finding is: "beat 6, 0:21-0:26" (the failure card gave only its sentence)."""
    if beat == 0:
        return "cover"
    if not 1 <= beat <= len(beats or []):
        return f"beat {beat}"
    b = beats[beat - 1]
    clock = lambda s: f"{int(float(s) // 60)}:{int(float(s) % 60):02d}"  # noqa: E731
    return f"beat {beat}, {clock(b['start'])}-{clock(b['end'])}"


def _reuse_options(p) -> None:
    from src.script_library import STEPS
    p.add_argument("--render-note", help=argparse.SUPPRESS)
    p.add_argument("--reuse-from", metavar="RUN",
                   help="Reuse what this earlier run of the same topic made and passed (script, voice, music, clips)")
    p.add_argument("--fresh-from", choices=STEPS,
                   help="Make this step and every later one again: nothing from the script library or an earlier run")


def apply_reuse_options(coordinator, args) -> Optional[str]:
    """Sets up --reuse-from and --fresh-from for this run; returns why the run cannot start, if it cannot."""
    from src.script_library import set_fresh_from
    set_fresh_from(getattr(args, "fresh_from", None))
    reuse = getattr(args, "reuse_from", None)
    coordinator.reuse_from = None
    ticket = getattr(args, "render_note", None)
    topic_id = getattr(args, "topic_id", None)
    if ticket is not None and (not topic_id or any(getattr(args, flag, False) for flag in (
            "regenerate_from", "offered", "scheduled")) or getattr(args, "format", "reel") != "reel"):
        return "A render note needs a named Reel. Nothing was started."
    if reuse:
        reuse = coordinator.db.resolve_run(reuse) or reuse
        topic = regeneration_topic(coordinator.db, reuse)
        if not topic or not (OUTPUT_DIR / reuse).is_dir():
            return f"Run '{reuse}' is not recorded or its files are no longer kept."
        if topic_id and topic_id != topic:
            return f"Run '{reuse}' was made for {topic}, not {topic_id}: only the same topic's work is reused."
        args.topic_id, coordinator.reuse_from = topic, reuse
    if ticket is not None:
        from src import render_note
        first = render_note.consume(coordinator.db, args.topic_id, ticket)
        if first is None:
            return "The render note expired or belongs to a different request. Send the command again."
        coordinator._operator_feedback = first
    return None


def regeneration_topic(db, previous: str) -> Optional[str]:
    """The topic a regeneration is for: the one the run it replaces was made for."""
    return (db.get_run(previous) or {}).get("topic_id")


def revises_script(fb: Dict[str, Any]) -> bool:
    """A wording request can arrive under any reason, including Pictures and Sound."""
    from src.note_check import concerns_words
    return concerns_words(fb)


def _panel_shows(db) -> str | None:
    """The run whose review is open in Telegram now, or None."""
    try:
        from src.review_panel import OPEN
        return (json.loads(db.get_setting(OPEN) or "{}") or {}).get("run")
    except Exception:  # noqa: BLE001 - nothing readable on screen: the generic refusal
        return None


def cli_review_problem(db, run_id: str, approval: dict) -> str | None:
    """Why a command-line Approve may not decide this run's review in Telegram, or None. A review delivered in
    Telegram is decided on what that card showed: its current delivery (the bound card, its files and copy as on
    disk now), its posting checks, before its deadline. A run never delivered for review has no card to match."""
    from src.review_evidence import ReviewEvidence
    from src.telegram_state import card_matches, reviewed_in_telegram
    if approval.get("decision") != "pending" or not reviewed_in_telegram(db, run_id):
        return None
    mid = approval.get("telegram_message_id")
    if mid is None or not card_matches(db, run_id, mid):
        shown = _panel_shows(db)
        if shown and shown != run_id:
            # Only the open review can be decided (TG G1 F7): name it, and how to approve this one instead
            return (f"is not the review that is open in Telegram (that is run #{db.run_key(shown)}). Open run "
                    f"#{db.run_key(run_id)} there, then approve it there or here")
        if not shown:
            return "is not open in Telegram. Open it there from the pinned card, then approve it there or here"
        return "is open in Telegram, but its card does not match its files. Tap Open it again there first"
    try:
        if float(approval.get("expires_at") or 0) <= time.time():
            return "has a review whose window has closed"
    except (TypeError, ValueError):
        return "has a review whose window cannot be read"
    hold = ReviewEvidence.load(db, run_id).hold
    return f"is held on its review card ({hold})" if hold else None


def gate_problems(db, run_id: str, dry_run: Optional[bool] = None) -> List[str]:
    """What the release gate blocks in this run as it stands, one line per finding ([] when it passes): the
    check the Telegram card applies (no Approve on a blocked version), for approvals made elsewhere."""
    from src.release import release_problems, write_release_report
    run = db.get_run(run_id) or {}
    if newer := db.made_again(run_id):
        return [f"Its topic was made again since: {db.run_label(newer)}"]
    from src import topic_updates
    if topic_updates.other_record(db, run_id):
        return ["Its facts are outdated: its topic was given new ones since. Make a new version"]
    if not run.get("master_video_path"):
        return []   # nothing rendered: publish_run refuses it with its own reason
    if dry_run is None:  # the mode it would post in: production has no dry run, whatever the run was made as (review 2026-10-28)
        dry_run = resume_mode(db, run_id, False)
    return release_problems(write_release_report(run, dry_run=dry_run), dry_run)


def reason_window(db, run_id: str, seconds: float, least: float = 10) -> float:
    """What is left of a reason window counted from the Regenerate tap, at least `least` seconds: the bot's
    worker starts `run --regenerate-from` seconds after the tap, and a fixed 10 s missed the words that came
    later (2026-10-26); a regeneration started long after (a resend, a restart) waits only briefly."""
    try:
        decided = datetime.fromisoformat(str((db.get_approval(run_id) or {}).get("decision_timestamp")))
        elapsed = (datetime.now(timezone.utc) - decided).total_seconds()
    except (AttributeError, TypeError, ValueError):   # no record of the tap: the short wait
        return least
    return max(least, seconds - elapsed)


def regeneration_plan(fb: Dict[str, Any]) -> str:
    """What a regeneration keeps and redoes, by the same rules _produce_and_publish applies (HTML, one or two
    sentences for the decided card: the operator could not tell the script would be kept, 2026-10-26)."""
    from src.script_library import reuses
    reason = fb.get("reason")
    if not reason:
        return "No reason came, so it is made fresh: a <b>new script</b>, voiceover and music."
    if reason in SCRIPT_REASONS or revises_script(fb):
        return "Redoes the <b>script</b>, revised for what you said (so a new voiceover and music bed follow)."
    if not reuses("script"):
        return "It is made fresh from the script step (this run was told to), so nothing is carried over."
    from src import prevoice_lines
    if reason == "pictures" and prevoice_lines.enabled():
        # Said as it is done (2026-10-29): a line no picture shows may be reworded before the voice
        # (_lines_against_pictures), so the voice is kept only when no line needs that.
        return ("Keeps the <b>script word for word</b> (if it still passes today's checks). Redoes the <b>pictures</b>: "
                "they are re-planned, and photos are searched for again (Commons, then open museum archives) for any "
                "line no picture shows. Only a line that still has none is reworded, with the same verified facts and "
                "fact-checked again; then the voiceover is recorded again and a new music bed follows. Otherwise its "
                "voiceover and music bed carry over.")
    redo = {"pictures": " Redoes the <b>pictures</b>: they are re-planned.",
            "sound": " Redoes the <b>music</b>: a different track is used.",
            "other": " Your words are noted for improvement; a script, voiceover or caption problem needs "
                     "them to say so (for example \"the narration repeats\")."}.get(reason, "")
    if reason == "voice":   # U-27 (operator ruling, 2026-12-08)
        return ("Keeps the <b>script word for word</b> (if it still passes today's checks). Redoes the <b>voiceover</b>: "
                "a new take, with new word timings and captions.")
    return ("Keeps the <b>script word for word</b> (if it still passes today's checks), so its voiceover"
            + (" carries" if reason == "sound" else " and music bed carry") + " over." + redo)


def render_options_words(extra: list[str] | None) -> str:
    """A run's options as the operator gave them, without the topic the Render named (its card names it)."""
    words, skip = [], False
    for word in extra or []:
        if skip:
            skip = False
            continue
        if word in ("--topic-id", "--render-note"):
            if word == "--render-note":
                words.append("with your note")
            skip = True
            continue
        if word != "--offered":
            words.append(word)
    return " ".join(words)


BATCH_LIMIT = 14      # /produce takes 1 to BATCH_LIMIT episodes (control refuses any other number)
_BATCH_LOCK = threading.RLock()   # a scheduled launch can finish before reserve_batch returns


def reserve_batch(db, n: int, launch: Callable[[], str], busy: Callable[[], str | None]) -> str:
    """/produce N in either launcher (QF-174): a batch is reserved only when it is accepted. A run in progress, or a
    batch still with episodes to start and one that will move it on (batch_live), refuses the new one and leaves the
    batch that is running as it was (a refusal zeroed its remaining count); two requests at once reserve one batch
    (the second finds the first busy). A batch nothing will move on any more is replaced, and the reply says so."""
    if not 1 <= n <= BATCH_LIMIT:
        return notifications.Outcome(f"⚠️ /produce takes 1 to {BATCH_LIMIT} episodes; nothing was started.", done=False)
    with _BATCH_LOCK:
        end_expired_batch(db)
        # A parked final episode still owns the queue even when the counter has reached zero.
        pending = json.loads(db.get_setting(MANUAL_QUEUE_KEY) or "[]")
        if any(item.get("batch") for item in pending):
            return notifications.Outcome("A batch episode is already queued. Nothing new was started.", done=False)
        try:
            left = int(db.get_setting("produce_remaining") or 0)
        except (TypeError, ValueError):
            left = 0
        replaced = left > 0 and not batch_expired(db)
        if replaced and batch_live(db):
            return notifications.Outcome(f"A batch is already in progress: {left} more episode(s) to start, each after "
                                         "your review decision. Nothing new was started.", done=False)
        reason = busy()
        if reason:
            return notifications.Outcome(reason, done=False)
        before = {key: db.get_setting(key) for key in ("produce_remaining", BATCH_STARTED_KEY)}
        stamp = datetime.now(UTC).isoformat()
        with db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # A first episode can park after the initial busy check. Its queue write shares this lock.
            from src.control import batch_queued
            if batch_queued(conn):
                return notifications.Outcome("A batch episode is already queued. Nothing new was started.", done=False)
            db.set_setting("produce_remaining", str(n - 1), connection=conn)
            db.set_setting(BATCH_STARTED_KEY, stamp, connection=conn)
        try:
            started = launch()
        except BaseException:
            started = None
            raise
        finally:
            if started is None or "already in progress" in str(started) or getattr(started, "done", True) is False:
                with db._conn() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    if db.get_setting(BATCH_STARTED_KEY) == stamp:   # never restore over another reservation
                        for key, value in before.items():
                            db.set_setting(key, value if value is not None else "", connection=conn)
        if "already in progress" in str(started) or getattr(started, "done", True) is False:
            return started
    # P-03: a new batch is under way: the stopped one's item is answered
    notifications.resolve(db, "batch-stopped", "batch-failed", RESEARCH_WAIT)
    if replaced:
        log.info("A /produce batch with %d left and no live episode was replaced by /produce %d.", left, n)
    return (f"🎬 Producing {n} episode(s) back to back: each comes to you for review, the next starts after "
            f"your decision. {started}" + (f" It replaces the earlier batch ({left} left), which had no episode "
                                           "in progress any more." if replaced else ""))


BATCH_EPISODE_KEY = "produce_episode"     # the batch's episode whose outcome moves it on (batch, run_id, topic, done)
BATCH_FAILURES_KEY = "produce_failures"   # the batch's failed episodes in a row (batch, reason, count)
# The same failure this many times in a row is systemic: one repeat can be two topics failing one check (two short
# voiceovers, 2026-12-09), a third in a row is the setup (a provider, a setting), and each costs a paid episode.
BATCH_SAME_FAILURE_LIMIT = 3
BATCH_DECIDED = ("published", "simulated", "rejected", "scheduled", "approved", "publish_unknown", "ended")
BATCH_STOPS = {   # outcomes no next topic would get past: the batch stops and says why
    "crashed": "the program that makes the video crashed",
    "queue_empty": "no queued topic is ready to make",
    WAITED: "what it would make next needs research, and Wikimedia asked us to slow down",
    "preflight_failed": "the pre-flight refused the run (its item says why)",
    "held": "no licensed voice is available (its item says why)",
    "paused": "the Reel is not in VIDEO_FORMATS",
    "cancelled": "its episode was cancelled",
    "timeout": "its episode's review closed without a decision",
    "pending_approval": "its episode's review card could not be delivered",
}
BATCH_WAITS = (None, "", "pending", "regenerate", "handed_off")   # no outcome yet: the review or its new version


def _batch_setting(db, key: str) -> dict[str, Any]:
    """The record under `key` when it belongs to the batch in the settings (its start), else {}."""
    try:
        record = json.loads(db.get_setting(key) or "{}")
    except (TypeError, ValueError, AttributeError):
        return {}
    return record if isinstance(record, dict) and record.get("batch") == db.get_setting(BATCH_STARTED_KEY) else {}


def _batch_remaining(db) -> int:
    """The batch's episodes still to start; 0 once it has ended by its age (control.batch_remaining)."""
    return batch_remaining(db)


def note_batch_episode(db, run_id: str | None) -> None:
    """The run a batch launch made (or the new version of the batch's episode): its outcome moves the batch on."""
    if not run_id or _batch_remaining(db) <= 0:
        return
    run = db.get_run(run_id) if hasattr(db, "get_run") else None
    db.set_setting(BATCH_EPISODE_KEY, json.dumps({"batch": db.get_setting(BATCH_STARTED_KEY), "run_id": run_id,
                                                  "topic": (run or {}).get("topic_id"), "done": False}))


def batch_owns(db, run_id: str | None) -> bool:
    """Whether `run_id` is the running batch's own episode, whose decision moves the batch on (item 2, 2026-12-09: a
    restart resumed the batch episode's review, and its approval never continued the batch). The batch's episode is
    recorded when its launch ends or hands its review over (note_batch_episode); a new version of it (Regenerate,
    Make again) is a run made from it or from one of its versions (version_of), never any later run of its topic (a
    Make again of an older run of the topic is not the batch's). With no record for this batch (a review from before
    the record), the batch's episode is the newest run, started after the batch. Never a forgotten batch's (older
    than BATCH_MAX_HOURS: batch_expired),
    nor a run from before the batch began: rejecting a 2-day-old Richat card started a forgotten batch's last episode
    (production, 2026-10-28)."""
    if not run_id or _batch_remaining(db) <= 0 or batch_expired(db):
        return False
    record = _batch_setting(db, BATCH_EPISODE_KEY)
    if record.get("done"):
        return False
    if record.get("run_id") == run_id:
        return True
    if record:
        return descends_from(db, run_id, record.get("run_id"))
    try:
        with db._conn() as conn:
            def find(rid):
                return conn.execute("SELECT rowid, topic_id, created_at FROM runs WHERE run_id = ?", (rid,)).fetchone()
            run = find(run_id)
            newest = conn.execute("SELECT run_id FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()
        if run is None:
            return False
        started, made = (datetime.fromisoformat(str(v)) for v in (db.get_setting(BATCH_STARTED_KEY), run["created_at"]))
    except (AttributeError, TypeError, ValueError, sqlite3.Error):
        return False
    made, started = (t if t.tzinfo else t.replace(tzinfo=UTC) for t in (made, started))
    return newest["run_id"] == run_id and made >= started


VERSION_OF_PREFIX = "version-of:"   # setting per run made as a new version of another run: that run's id


def record_version(db, run_id: str, feedback: dict[str, Any] | None) -> None:
    """A run made as a new version of another (Regenerate, Make again: its feedback's from_run) records that run, so
    a /produce batch follows its episode's versions only (batch_owns). New setting: older code ignores it."""
    source = (feedback or {}).get("from_run")
    if source:
        db.set_setting(VERSION_OF_PREFIX + run_id, source)


def descends_from(db, run_id: str | None, ancestor: str | None) -> bool:
    """Whether `run_id` is a new version of `ancestor`, or of one of its versions (version_of records)."""
    seen: set = set()
    while run_id and ancestor and run_id not in seen and len(seen) < 50:
        seen.add(run_id)
        run_id = db.get_setting(VERSION_OF_PREFIX + run_id)
        if run_id == ancestor:
            return True
    return False


# "regenerate" is not among them: a sent-back episode is live only while its new version is queued (the queue) or
# being made (the launcher's busy check, after batch_live); one whose regeneration never started (the daemon
# restarted during the reason wait) would refuse /produce for 24 h.
BATCH_LIVE_RUNS = (None, "", "pending", "producing", "pending_approval", "handed_off", "approved")


def batch_live(db) -> bool:
    """Whether something will still move the /produce batch on: its next episode queued, no episode recorded yet (the
    first is being made) or one already stepped (its next is being made), or the episode's newest version (it, or a run
    made from it: descends_from) being made, under review or queued again. A batch whose episode's newest version
    ended without moving it (a new version that failed before this release: production, 2026-12-18) is not live;
    unsure is live."""
    try:
        if any(entry.get("batch") for entry in json.loads(db.get_setting(MANUAL_QUEUE_KEY) or "[]")):
            return True
        record = _batch_setting(db, BATCH_EPISODE_KEY)
        if not record or record.get("done"):
            return True
        with db._conn() as conn:
            first = conn.execute("SELECT rowid FROM runs WHERE run_id = ?", (record.get("run_id"),)).fetchone()
            versions = conn.execute("SELECT run_id, status FROM runs WHERE topic_id = ? AND rowid >= ? ORDER BY rowid "
                                    "DESC", (record.get("topic"), first["rowid"])).fetchall() if first else []
        versions = [v for v in versions if v["run_id"] == record.get("run_id")
                    or descends_from(db, v["run_id"], record.get("run_id"))]
    except (AttributeError, TypeError, ValueError, sqlite3.Error):
        return True
    remade = set(queued_run_ids(db))
    return not versions or versions[0]["status"] in BATCH_LIVE_RUNS or any(v["run_id"] in remade for v in versions)


def launch_run_id(db, result: dict[str, Any], since: float, batch: bool, extra: list[str] | None,
                  resume: str | None) -> str | None:
    """The run a worker's outcome is about: the one its result names; else, for a batch's launch or a new version or
    Re-render, the run it made (a failed worker's result names none), or the run it was to make again when it failed
    before making one. A /produce episode's new version that failed then moves the batch on (production 2026-12-18:
    only a batch launch's run was looked up, and the batch waited for good); batch_step decides whether it is the
    batch's."""
    remade = queued_run_id({"extra": extra, "resume": resume})
    return result.get("run_id") or ((run_made_since(db, since) if batch or remade else None) or remade)


def acted_meanwhile(db, run_id: str, resend: bool, error: Exception) -> str | None:
    """The run's status when a launcher's wait on a handed-over review (not a Resend) found it settled before the wait
    began (ReviewSettled): the decided-review sweep can act between the worker's hand-off and the launcher's wait
    (review minor). That is the review's end, said by its own outcome, not a "Couldn't resume the review" item. Any
    other error is the wait's own (a release gate refusing the Approve, a publish that failed after "approved"): it
    is said (b1209 L3 R2-1)."""
    status = (db.get_run(run_id) or {}).get("status")
    if resend or not isinstance(error, ReviewSettled) or status in (None, "timeout", "pending_approval"):
        return None
    log.info("The review of %s was acted on before its wait began (%s).", run_id, status)
    return status


def run_made_since(db, since: float) -> str | None:
    """The newest run created at or after `since` (epoch seconds): the run a worker started then made (a failed
    worker's result names none)."""
    try:
        when = datetime.fromtimestamp(since, UTC).isoformat()
        with db._conn() as conn:
            row = conn.execute("SELECT run_id FROM runs WHERE created_at >= ? ORDER BY rowid DESC LIMIT 1",
                               (when,)).fetchone()
    except (AttributeError, TypeError, ValueError, OSError, sqlite3.Error):
        return None
    return row["run_id"] if row else None


def batch_step(db, status: str | None, notify: Callable[..., Any], run_id: str | None = None, launched: bool = False,
               error: str | None = None, *, batch_at: str | None = None) -> bool:
    """A worker may finish after its slot passed to another batch, even for a one-episode order."""
    with _BATCH_LOCK:
        if batch_at is not None and batch_at != db.get_setting(BATCH_STARTED_KEY):
            return False
        return _settle_batch(db, status, notify, run_id, launched, error)


def _settle_batch(db, status: str | None, notify: Callable[..., Any], run_id: str | None, launched: bool,
                  error: str | None) -> bool:
    """/produce N moves on by its own episode's outcome (both launchers; `launched`: this run was the batch's launch,
    else the run must be the batch's episode, batch_owns). A decision (Approve, Reject; at the decision, before the
    Undo window, item 4) queues the next episode. A failed episode is said, with its reason, and the next topic is
    queued (item 1, 2026-12-09: one short voiceover ended the whole batch); the batch stops on an outcome no topic gets
    past (BATCH_STOPS) and on the same failure BATCH_SAME_FAILURE_LIMIT times in a row. Each outcome counts once.
    Returns True when the next episode was queued."""
    from src.asset_pipeline import rate_limit_hold
    if end_expired_batch(db, notify):   # rc84 item 7: an expired batch ends here, its counter cleared, said once
        return False
    remaining = _batch_remaining(db)
    begun = db.get_setting(BATCH_STARTED_KEY)
    if remaining <= 0 and launched and not run_id and status in ("failed", "paused"):   # rc92: no run speaks for it
        why = re.sub(r"^\w+(?:Error|Exception): ", "", str(error or BATCH_STOPS.get(status) or status).strip())[:300]
        notify(f"⚠️ <b>Batch ended</b>: its last episode did not begin: {html.escape(why.rstrip('.'))}."
               + _next_in_queue(db), group="needs",
               key="batch-failed", replace=True, matter=f"{begun} ended",
               buttons=[{"text": "📊 Status", "callback_data": "cstat:"}])
        return False
    if remaining <= 0 or status in BATCH_WAITS:
        return False
    if not (launched or batch_owns(db, run_id)):
        return False
    if run_id:
        note_batch_episode(db, run_id)
    # Its outcome counts once. An episode that failed before making a run is recorded too: the no-record fallback in
    # batch_owns is then never applied to a batch that has stepped (it adopted the daily run; review F6).
    record = _batch_setting(db, BATCH_EPISODE_KEY) if run_id else {"batch": db.get_setting(BATCH_STARTED_KEY),
                                                                    "run_id": None}
    db.set_setting(BATCH_EPISODE_KEY, json.dumps({**record, "done": True}))
    label = html.escape(db.run_label(run_id)) if run_id and hasattr(db, "run_label") else "The episode"

    def stop(why: str) -> bool:
        db.set_setting("produce_remaining", "0")
        hold = rate_limit_hold() if status == WAITED else None
        after = f" Start it again after {html.escape(until_words(hold))}." if hold else ""
        # a batch a Wikimedia hold stops is one item with the episode's own (rc89: replaced, never beside it)
        # rc92: the same matter as the episode's own, so one ring; and one ring per batch that stops
        over = {"replace": True, "matter": _day_matter([until_words(hold)]) if hold else f"{begun} stopped"}
        if status == WAITED and not hold:
            over.pop("matter")
        # what stopped it has rung by itself; an episode with no run to speak for it has not
        silent = status == "paused" or (status not in BATCH_STOPS and not run_id)
        if not silent:
            notifications.resolve(db, "batch-failed")   # "The batch goes on" is no longer true
        last = f" Its last episode: {label}." if run_id else ""
        notify(f"⚠️ <b>Batch stopped</b>: {why}. {remaining} episode(s) were not started.{last}{after}",
               group="needs", key=RESEARCH_WAIT if status == WAITED else "batch-failed" if silent else "batch-stopped",
               **over,
               buttons=[{"text": "📊 Status", "callback_data": "cstat:"}])
        return False
    if status in BATCH_STOPS:
        return stop(BATCH_STOPS[status])
    failed = status not in BATCH_DECIDED
    if failed:
        run = (db.get_run(run_id) or {}) if run_id and hasattr(db, "get_run") else {}
        error = str(error or run.get("error") or status).strip()
        reason = re.sub(r"^\w+(?:Error|Exception): ", "", error)[:300]
        topic = db.get_topic_by_id(run["topic_id"]) if run.get("topic_id") and hasattr(db, "get_topic_by_id") else None
        same = failure_signature(error, (run.get("topic_id"), (topic or {}).get("title")))
        streak = _batch_setting(db, BATCH_FAILURES_KEY)
        count = streak.get("count", 0) + 1 if streak.get("reason") == same else 1
        db.set_setting(BATCH_FAILURES_KEY, json.dumps({"batch": db.get_setting(BATCH_STARTED_KEY), "reason": same,
                                                       "count": count}))
        if count >= BATCH_SAME_FAILURE_LIMIT:
            return stop(f"the same failure {count} times in a row ({html.escape(reason)})")
    else:
        db.set_setting(BATCH_FAILURES_KEY, "")
    from src.control import queue_batch_episode
    if not queue_batch_episode(db, begun, remaining):
        return False
    # Queued, which is all that is known here: the run itself says when it starts (a release install restarted the
    # daemon a minute after this said "starting", and nothing started; 2026-10-28)
    if failed:
        notify(f"⚠️ <b>Batch episode failed</b>: {label}: {html.escape(reason)}. The batch goes on: the next topic is "
               f"queued ({remaining - 1} more after it); its progress card shows when it starts.", group="runs",
               key="batch-next" if run_id else "batch-failed", replace=True,   # one with a run has rung (fail:<run>)
               matter=f"{begun} {same}")
    else:
        notify(f"🎬 Next episode of the batch is queued ({remaining - 1} more after it); its progress card shows when "
               f"it starts.{_next_in_queue(db)}", group="runs", key="batch-next")
    return True


def resume_mode(db, run_id: str, dry_run: bool) -> bool:
    """The mode a resumed run continues in. In development, as it was made (a dry run never posts by
    surprise). In production there is no dry run (operator, 2026-10-25): a run made before the activation
    continues live, so its approval books it like any other; the record says so."""
    made_dry = db.get_setting("run_mode:" + run_id) == "dry_run"
    if dry_run or not made_dry:
        return dry_run or made_dry
    if config.BACKUP_ENVIRONMENT == "production":
        db.set_setting("run_mode:" + run_id, "live")
        log.info("Run %s was made as a dry run; production has none now, so it continues live.", run_id)
        return False
    return True


def rerender_started(db, run_id: str) -> str:
    """What a Re-render keeps, from the run's own records (src/resume_points.py), not a fixed sentence."""
    from src.resume_points import kept_phrase
    run = db.get_run(run_id) or {}
    if run.get("status") in ("rejected", "regenerate"):
        return (f"🔁 <b>{html.escape(db.run_label(run_id))}</b> is being made again with the reason you gave, keeping "
                "its voiceover (unless the reason was the voice) and accepted motion clips. Its progress shows here, "
                "and a new review card comes when it's ready.")
    kept = kept_phrase(OUTPUT_DIR / run_id, run) or "what it had made"
    return (f"🔁 <b>{html.escape(db.run_label(run_id))}</b> is being re-rendered, keeping {html.escape(kept)} "
            "(a stage whose inputs changed, or a voiceover outside the length limits, is made again). Its progress shows here.")


MADE_AGAIN = "Not resumed: its topic was made again since"


def made_again_refusal(db, newer: str) -> str:
    """Why an older run of a topic is not resumed once the topic was made again (RC-LLMFAIL M3)."""
    return f"{MADE_AGAIN} ({db.run_label(newer)}); the newer run is the one to follow, and this item is closed."


def queued_reply(db, run_id: str) -> "notifications.Outcome":
    """A Regenerate, Make again or Re-render chosen while another run holds the run slot: it waits, persisted, and
    starts by itself when that run ends (U-26: it was refused, and the operator's decision was lost)."""
    label = html.escape(db.run_label(run_id))
    return notifications.Outcome(f"🔁 <b>New version queued</b> · {label}. {html.escape(queued_wait_text(db, run_id))}",
                                 done=True)


def rerender_reply(coordinator, run_id: str, launch) -> "notifications.Outcome":
    """Re-render's reply with its outcome (notifications.Outcome): refused, a run already in progress, or started.
    `launch(extra)` starts it and returns an Outcome that is not done when it could not start. The outcome is the
    handler's own, never read from the reply's words (a topic called "Notre-Dame" is not a refusal)."""
    if run_id in queued_run_ids(coordinator.db):   # U-26: never queued twice
        return notifications.Outcome("🔁 Already queued: it starts when the current run finishes.", done=True)
    refusal = coordinator.rerender_refusal(run_id)
    if refusal:   # a run whose topic was made again since: its item has nothing left to do, so it closes (M3)
        return notifications.Outcome(f"🔁 {html.escape(refusal)}", done=refusal.startswith(MADE_AGAIN))
    started = launch(coordinator.remake_args(run_id))
    if getattr(started, "done", True) is False or run_id in queued_run_ids(coordinator.db):   # refused, or it waits
        return started
    return notifications.Outcome(rerender_started(coordinator.db, run_id), done=True)


UPDATES_BUSY = "A production run is in progress; try again when it finishes."
UPDATES_ACTING = "A review decision is being acted on (a backup, a booking); try again in a minute."


class ActingGate:
    """Review decisions being acted on in this process, and package updates (🧰 Apply updates), kept apart: with the
    run slot free while a review is open (b1209 L3), the run lock no longer covers acting on its decision (a backup,
    a booking, a re-check), and pip replacing a package under it made the act fail (review F4). Updates are refused
    while a decision is acted on; a decision read while updates are applied is acted on once they are done."""

    def __init__(self):
        self._cond = threading.Condition()
        self._acting = 0
        self._updating = False

    @contextlib.contextmanager
    def acting(self):
        with self._cond:
            self._cond.wait_for(lambda: not self._updating)
            self._acting += 1
        try:
            yield
        finally:
            with self._cond:
                self._acting -= 1
                self._cond.notify_all()

    @contextlib.contextmanager
    def updating(self):
        """Holds acting off while updates are applied; raises RuntimeError when a decision is being acted on."""
        with self._cond:
            if self._acting:
                raise RuntimeError(UPDATES_ACTING)
            self._updating = True
        try:
            yield
        finally:
            with self._cond:
                self._updating = False
                self._cond.notify_all()

    def busy(self) -> bool:
        with self._cond:
            return bool(self._acting or self._updating)


ACTING = ActingGate()
UPDATES_STARTED = "🧰 Applying updates on a branch and running the tests. I'll report back."
UPDATES_ITEM_KEY = "maintenance:apply"   # the Needs-you item offering 🧰 Apply updates


def apply_updates_reply(busy: bool | str, start) -> "notifications.Outcome":
    """🧰 Apply updates' reply with its outcome: refused in production, while a production run is in progress or a
    review decision is acted on (`busy`: True, or the reason; its item stays open, saying why), else started in the
    background."""
    from src import maintenance
    if not maintenance.apply_allowed():  # an old Apply button pressed in production
        return notifications.Outcome(html.escape(maintenance.refusal()), done=False)
    if busy:
        return notifications.Outcome(busy if isinstance(busy, str) else UPDATES_BUSY, done=False)
    start()
    return notifications.Outcome(UPDATES_STARTED, done=True)


POLICY_FAILS = "policy-watch-fails"   # how often in a row Meta's rules could not be read


def say_policy_watch(db, bot, check) -> None:
    """The weekly look at Meta's rules (rc92): a change that asks you to act rings; a look that failed twice in a row
    waits on the pinned card; everything else is a line in What happened."""
    from src import policy_watch
    try:
        changes = check()
    except Exception as e:  # noqa: BLE001 - said, and looked at again next week
        fails = int(db.get_setting(POLICY_FAILS) or 0) + 1
        db.set_setting(POLICY_FAILS, str(fails))
        bot.notify(f"📜 <b>Meta's rules could not be read</b>\n\n{fails} time(s) in a row; it looks again next week.\n"
                   f"<i>{html.escape(str(e)[:300])}</i>", group="info",
                   key="policy:failed" if fails > 1 else "policy:weekly")
        return
    db.set_setting(POLICY_FAILS, "")
    notifications.resolve(db, "policy:failed")
    act = [c for c in changes if c.action_needed]
    if act:
        bot.notify("⚠️ <b>A Meta rule asks you to act</b>\n" + policy_watch.digest_text(act).partition("\n")[2],
                   group="needs", key="policy:action", actions=[{"text": "📊 Status", "callback_data": "cstat:"}],
                   matter="\n".join(sorted(f"{c.area} {c.date} {c.summary}" for c in act)))
    bot.notify(policy_watch.digest_text(changes), transient=True, ttl_minutes=10070, group="info", key="policy:weekly")


def say_update_report(bot, plan) -> None:
    """The weekly update report (design §8: every sender writes into the notifications panel, never a message).
    With something to apply outside production it is a Needs-you item whose action is 🧰 Apply updates; otherwise an
    info item until next week's, and an Apply item still open is resolved (nothing is left to apply)."""
    from src import maintenance
    buttons = maintenance.apply_buttons(plan)  # none in production: updates arrive as a signed release
    if buttons:
        notifications.say(bot.notify, maintenance.report_text(plan), buttons=[buttons], group="needs",
                          key=UPDATES_ITEM_KEY, replace=True, record_alert=False)
        return
    flaw = any(u.advisories for u in plan.updates)   # rc92: only a known security flaw stands on the pinned card
    if config.TELEGRAM_CLEAN_CHAT:
        notifications.close_key(bot.db, UPDATES_ITEM_KEY)
        if not flaw:
            notifications.resolve(bot.db, "maintenance:flaw")
    text = maintenance.report_text(plan)
    if flaw:
        text = ("🧰 <b>A program part has a security flaw</b>\n\nIt is a known one, and the next version repairs it.\n"
                + text.partition("\n")[2])
    bot.notify(text, transient=True, ttl_minutes=10070, group="info",  # until next week's
               key="maintenance:flaw" if flaw else "maintenance:weekly")



def run_in_worker(content_format: str, dry_run: bool, schedule_posts: bool, timeout: Optional[float] = None,
                  extra: Optional[List[str]] = None, resume: Optional[str] = None, db=None, *,
                  attempt: str = "", dispatch: Callable | None = None) -> Dict[str, Any]:
    """Runs one production cycle in its own process (main.py run), as the development bot already does.
    A native crash in a run (2026-10-23: a GPU library brought a worker down) then costs that run only,
    not the daemon with its bot and schedule. The daemon's poller keeps handling Telegram; the worker
    reads decisions from the database (--background-polling). Returns the worker's result, with
    "crashed" (and the exit code) when it ended without writing one, and "timed_out" with stopped=True when
    its production outran the deadline plus its grace without stopping itself (src/worker_deadline.py):
    `timeout` seconds of production, review waits excluded (default: config.run_deadline_limits)."""
    import tempfile
    import uuid
    limit = config.run_deadline_limits()[1] if timeout is None else timeout
    if not 0 < limit < float("inf"):
        raise ValueError("The worker's limit must be a positive number of seconds")
    attempt = attempt or uuid.uuid4().hex  # the runs this worker claims carry it (claim_run)
    fd, result_path = tempfile.mkstemp(prefix="rr-run-", suffix=".json")
    os.close(fd)
    # `resume`: re-render that failed run in place (its script, voice and clips are reused).
    command = ["resume", resume, "--require-live"] if resume else ["run", "--require-live", "--format", content_format]
    cmd = ([sys.executable, "-u", "main.py", *command, "--background-polling", "--result-file", result_path]
           + (["--dry-run"] if dry_run else []) + (["--schedule-posts"] if schedule_posts else []) + list(extra or []))
    try:
        # Finish command preparation before the daemon makes its final, serialized start decision.
        options = worker_deadline.launch_options()
        environment = dict(os.environ, RELIC_WORKER_ATTEMPT=attempt)

        def spawn():
            return subprocess.Popen(cmd, cwd=str(config.BASE_DIR), stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                    env=environment, **options)

        proc = dispatch(spawn) if dispatch else spawn()
        if proc is None:
            return {"status": "deferred"}
        try:
            _, stderr, stopped = worker_deadline.supervise(proc, limit, db, attempt)
        except BaseException:  # never leave an unsupervised worker behind
            worker_deadline.stop_worker_tree(proc)
            raise
        if stopped:
            return {"status": "timed_out", "stopped": True, "attempt": attempt, "exit_code": proc.returncode}
        try:
            result = json.loads(Path(result_path).read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError):
            result = {}
        # P-02: a refusal is known only by its result file ("preflight_failed"). An exit code alone is never read as
        # one (S-1: a native abort() on Windows can exit 3): with no result written, the process died.
        if not result:  # no result written: the process died (a native crash ends it without one)
            result = {"status": "crashed", "exit_code": proc.returncode,
                      "stderr_tail": "\n".join((stderr or "").strip().splitlines()[-8:])}
        result["exit_code"] = proc.returncode
        return result
    finally:
        Path(result_path).unlink(missing_ok=True)


def _write_booking(db, post_id: int, status: str, expect: str | None = None, **kw: Any) -> bool:
    """A poster's write to a booking, as a compare-and-set on the status it read (QF-69: db.update_scheduled_post's
    `expect`); a database stand-in without it (tests) gets the plain write. True when it applied."""
    import inspect
    try:
        params = inspect.signature(db.update_scheduled_post).parameters
    except (TypeError, ValueError):
        params = {}
    takes = "expect" in params
    if "expect_due" not in params:
        kw.pop("expect_due", None)
    applied = db.update_scheduled_post(post_id, status, expect=expect, **kw) if takes else         db.update_scheduled_post(post_id, status, **kw)
    return applied is not False


@contextlib.contextmanager
def busy_lease(db: PipelineDatabase, job: str):
    """Marks a daemon job as running, so the release deployer (scripts/release_gate.py) never stops
    production in the middle of it. A lease left by a process that died is cleared at daemon startup."""
    key = "busy:" + job
    try:
        db.set_setting(key, json.dumps({"pid": os.getpid(), "started": datetime.now(timezone.utc).isoformat()}))
    except Exception as e:
        log.debug("Could not record the %s lease: %s", job, e)
    try:
        yield
    finally:
        try:
            db.set_setting(key, "")
        except Exception as e:
            log.debug("Could not clear the %s lease: %s", job, e)


PRODUCTION_LEASE = "the production run"   # scripts/release_gate.py names it too


def _lease_review(db: PipelineDatabase, run_id: str | None) -> bool:
    """Writes (or, with None, removes) the review the production lease's worker is waiting on; only while the daemon
    holds that lease. True when the lease was there to mark."""
    key = "busy:" + PRODUCTION_LEASE
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if not row or not row["value"]:
            return False
        lease = json.loads(row["value"])
        if run_id:
            lease["review"] = run_id
        else:
            lease.pop("review", None)
        conn.execute("UPDATE settings SET value = ?, updated_at = ? WHERE key = ?",
                     (json.dumps(lease), datetime.now(UTC).isoformat(), key))
        return True


DAEMON_SCHEDULE_KEY = "daemon_schedule"   # the daily run's time, recorded by the daemon (release_gate reads it)
CAROUSEL_NEXT_KEY = "carousel_next_slot"   # the carousel plan's next slot, kept at every posting pass (release_gate)
DAILY_HAND_OFF = timedelta(minutes=15)   # the release gate's own margin before the daily run (BEFORE_DAILY)


def daily_hand_off_at(db: PipelineDatabase, now: datetime | None = None) -> float | None:
    """When the daemon's production worker gives an undecided review's wait to the daemon (operator ruling 1,
    2026-11-16): 15 minutes before the next daily run, so the daily run, which needs the run lock the worker holds,
    always starts. Only in a worker the daemon supervises (RELIC_WORKER_ATTEMPT, its production lease held, its
    schedule recorded); None otherwise (the bot's own workers, the command line)."""
    if not config.WORKER_ATTEMPT_ID:
        return None
    try:
        if not db.get_setting("busy:" + PRODUCTION_LEASE):
            return None
        schedule = json.loads(db.get_setting(DAEMON_SCHEDULE_KEY) or "{}")
        from zoneinfo import ZoneInfo
        hour, minute = (int(x) for x in str(schedule["time"]).split(":"))
        zone = ZoneInfo(str(schedule["timezone"]))
    except (AttributeError, KeyError, TypeError, ValueError, LookupError):
        return None
    local = (now or datetime.now(UTC)).astimezone(zone)
    start = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if start <= local:
        start += timedelta(days=1)
    return (start - DAILY_HAND_OFF).timestamp()


def review_hand_off_at(db: PipelineDatabase, hand_off: bool) -> float | None:
    """When a worker gives its open review's wait to its launcher. The Reel's review (`hand_off`) in a worker a
    launcher started (RELIC_WORKER_ATTEMPT; both launchers follow a handed-over review): at once, so the run slot is
    free while the review is open (item 5, 2026-12-09: the wait held the run lock for up to 12 h, and /produce, Render
    and a batch's next episode waited on it). Otherwise the daemon's daily hand-off (daily_hand_off_at); a run from
    the command line keeps its own wait."""
    if hand_off and config.WORKER_ATTEMPT_ID:
        return time.time()
    return daily_hand_off_at(db)


def review_holding_slot(db: PipelineDatabase) -> str | None:
    """The review the production lease names (review_wait_lease: its worker waits on that decision), None while a
    run is being made or when the lease names none. Never read from the runs: an undecided review the lease does not
    name holds nothing (the slot is held after Approve while publishing, at a worker's start, or by the next worker
    once the wait hands off), and naming it sent the operator to decide a review that frees nothing."""
    progress = db.get_active_progress() if hasattr(db, "get_active_progress") else None
    if progress and progress.get("run_id"):
        return None
    try:
        lease = json.loads(db.get_setting("busy:" + PRODUCTION_LEASE) or "{}")
    except (TypeError, ValueError):
        lease = {}
    return (lease.get("review") or None) if isinstance(lease, dict) else None


def _source_checks(db, bot) -> Callable[[Any], None]:
    """/sources check, once confirmed (development's bot): an operator job, shown in Jobs with its Cancel."""
    def start(asked: Any) -> None:
        from src import source_eval
        bot.start_operator_job("Checking sources", lambda: source_eval.job(db, asked), resource=source_eval.RESOURCE,
                               late=True, subject=f"{asked.name}, at most ${asked.limit:.2f}")
    return start


# What holds the run slot while the booked posts are rehearsed (src/rehearsal.py): no video is being made
REHEARSING = "The bot is checking the posts booked for the next days, one at a time (a few minutes)."


def _script_comparison(coordinator, bot) -> Callable[[list[dict[str, Any]], int], None]:
    """/claude compare, once confirmed (development's bot): an operator job, shown in Jobs with its Cancel."""
    def start(topics: list[dict[str, Any]], limit: int, mode: str = "") -> None:
        from src import claude_compare
        bot.start_operator_job("Trying the picture list" if mode == claude_compare.PICTURES else "Comparing scripts",
                               lambda: claude_compare.job(coordinator, topics, limit, mode),
                               resource=claude_compare.RESOURCE, late=True,
                               subject=f"{len(topics)} topic{'s' * (len(topics) != 1)}, at most ${limit}")
    return start


def busy_reply(db: PipelineDatabase, pid: int | None = None) -> str:
    """/produce (or Render) refused because the production slot is taken (batch 2026-12-09): a worker waiting on a
    review holds it as a run being made does, and the bare "already in progress" sent the operator looking for a
    run that was not there. Names the review and how to free the slot. run_lock itself is unchanged."""
    waiting = review_holding_slot(db)
    if waiting:
        run = db.get_run(waiting) or {}
        title = (run.get("script_payload") or {}).get("title") or db.run_label(waiting)
        return (f"Nothing new was started: run #{db.run_key(waiting)} “{html.escape(title)}” is waiting for your "
                "review, and the production run that made it stays open until you decide: it already holds the one "
                "production slot. Decide it on its review card; the slot frees once that run finishes.")
    return (f"A production run is already in progress{f' (PID {pid})' if pid else ''}. Watch Telegram for progress "
            "updates.")


@contextlib.contextmanager
def review_wait_lease(db: PipelineDatabase, run_id: str):
    """While the daemon's production worker only waits on a human review, its lease names that review, so the release
    deployer counts it idle as long as the review is undecided (scripts/release_gate.py, QF-70): the wait is stored,
    and the daemon resumes it after the restart (resume_reviews). A decision makes the run busy again by its state.
    Only in a supervised worker (RELIC_WORKER_ATTEMPT); best effort, never stops the wait."""
    marked = False
    if config.WORKER_ATTEMPT_ID:
        try:
            marked = _lease_review(db, run_id)
        except Exception as e:  # noqa: BLE001 - the lease stays busy: a release then waits, as before
            log.debug("Could not mark the production lease as a review wait: %s", e)
    try:
        yield
    finally:
        if marked:
            try:
                _lease_review(db, None)
            except Exception as e:  # noqa: BLE001 - the daemon clears the lease when the worker ends
                log.debug("Could not unmark the production lease: %s", e)


def clear_busy_leases(db: PipelineDatabase) -> None:
    with db._conn() as conn:
        conn.execute("UPDATE settings SET value = '' WHERE key LIKE 'busy:%'")


RELEASE_RECEIPT_ENV = "RELIC_RELEASE_RECEIPT"  # set by the production launcher; written by the release deployer
RELEASE_HOLD_POLL_SECONDS = 5.0


def release_hold_path() -> Path | None:
    """control/Pipeline.hold, the release deployer's request to stop the worker tree (beside control/release.json,
    which the production launcher names in RELIC_RELEASE_RECEIPT); None outside the production launcher."""
    receipt = os.environ.get(RELEASE_RECEIPT_ENV)
    return Path(receipt).parent / "Pipeline.hold" if receipt else None


def wait_while_release_held(sleep=time.sleep) -> None:
    """A review decision is acted on only while no release hold is pending (QF-70 review 2): the launcher asks the
    release gate again just before it stops the worker tree, and a decision recorded after that check (a V1 card or
    the command line, acted on at the next poll) could otherwise be acted on and killed mid-act. While the hold
    exists the decision stays recorded and waits; if the tree is stopped, the daemon acts on it after the restart
    (resume_reviews), and if the hold is declined or cleared, it is acted on now."""
    hold = release_hold_path()
    said = False
    while hold is not None and hold.exists():
        if not said:
            log.info("A release is being installed; the review decision is acted on once it is done.")
            said = True
        sleep(RELEASE_HOLD_POLL_SECONDS)


def announce_release(db: PipelineDatabase, bot, startup: bool = False) -> Optional[str]:
    """Tells the operator once what the release deployer did, from its receipt. At startup after a release
    was installed or rolled back (the daemon has just restarted on it), the chat is cleared the way /clear
    does (open reviews with their media and the live progress card stay) and the notice is returned for
    the top of the one dashboard panel; otherwise (a release refused while running) it is sent as a notice."""
    path = os.environ.get(RELEASE_RECEIPT_ENV)
    if not path:
        return None
    try:
        receipt = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    key = f"{receipt.get('tag')}:{receipt.get('outcome')}:{receipt.get('at')}"
    if db.get_setting("release_announced") == key:
        return None
    tag, running = html.escape(str(receipt.get("tag"))), html.escape(str(receipt.get("running") or ""))
    quiet = False
    if receipt.get("outcome") == "deployed":
        text = f"🚀 <b>Version {tag} runs</b> (before: {html.escape(str(receipt.get('previous') or 'unknown'))})."
    elif receipt.get("outcome") == "rolled_back" and receipt.get("retry") and not receipt.get("paused"):
        # A window try that could not finish is no verdict on the release (R3): one short line, and the chat is not
        # cleared (review L4). The pause and every refusal keep their full notice.
        from src.local_time import show_labelled
        when = show_labelled(receipt["next_at"]) if receipt.get("next_at") else "its next check"
        if receipt.get("interrupted"):   # a restart or power loss cut the deployment short; no check ran to a stop
            text = (f"↩️ <b>Version {tag} is not installed yet</b>: a restart or a power loss cut it short. The bot is "
                    f"back on {running}. It is tried again after {html.escape(when)}.")
        else:
            text = (f"↩️ <b>Version {tag} is not installed yet</b>: its check could not finish. The bot is back on "
                    f"{running}. It is tried again after {html.escape(when)}.")
        quiet = True
    elif receipt.get("outcome") in ("rolled_back", "rejected", "paused"):
        # Only a receipt without "retry" is a refusal. "paused": the deployer's check could not finish 6 times in a
        # row beside production, or twice in the window; it waits for /deploy or a newer signed release (R3).
        where = "is back on" if receipt.get("outcome") == "rolled_back" else "stays on"
        reason = html.escape(str(receipt.get("reason") or "its checks failed")[:400])
        if receipt.get("retry") and receipt.get("unrecorded"):
            after = ("Its try could not be recorded, so it is paused, not refused: /deploy tries it again, or a newer "
                     "one replaces it.")
        elif receipt.get("retry"):
            after = (f"Its check could not finish {receipt.get('attempt')} times in a row, so it is paused, not "
                     "refused: /deploy tries it again, or a newer one replaces it.")
        else:
            after = "It is not tried again."
        head = "is paused" if receipt.get("outcome") == "paused" else "was not installed"
        text = f"⚠️ <b>Version {tag} {head}</b>: {reason}. The bot {where} {running}. {after}"
    else:
        return None
    db.set_setting("release_announced", key)
    if receipt.get("outcome") == "deployed":   # rc103: one overview of the lost videos follows (report_release)
        from src import lost_videos
        lost_videos.released(db, str(receipt.get("tag")))
    if startup:  # the restart that installed it ended any job that was running: say which, not silently
        try:
            from src.operator_jobs import Jobs
            from src.telegram_bot import QUIET_PAGES
            jobs = Jobs(db)   # rc103: each is told once: not again by the bot's own look at its start
            lost = [jobs.named(j["id"]) or j["title"] for j in jobs.interrupted(
                datetime.now(UTC) - timedelta(hours=2), QUIET_PAGES)]
            if lost:
                text += ("\n⏹ Interrupted by the restart: " + ", ".join(html.escape(t) for t in lost)
                         + ". Start them again from their screens.")
        except Exception as e:
            log.debug("Could not list interrupted jobs: %s", e)
    if startup and not quiet and receipt.get("outcome") in ("deployed", "rolled_back") and hasattr(bot, "clear_chat"):
        try:
            bot.clear_chat()
        except Exception as e:  # a clear never stops the daemon starting
            log.warning("Could not clear the chat after the release: %s", e)
        return text
    bot.notify(text, group="info", key=f"release:{key}")   # QF-185: per receipt, never the policy report's key
    return None


INTERRUPTED_GRACE_SECONDS = 30 * 60  # a run this young may still be starting (no progress record yet)


def reconcile_interrupted_runs(db: PipelineDatabase, topic_engine=None) -> List[str]:
    """At startup: runs still recorded as being made whose process has ended (a crash, a stopped process)
    are marked failed as interrupted, their topic goes back to the queue and their progress record is
    cleared. A crashed dev worker left its run "producing", which blocked the next deployment stop; in
    production it would also have kept a dead run's progress on the dashboard. A run whose process is
    alive or can't be checked, or one too young to have a progress record, is left alone."""
    from src.process_state import identity
    try:
        record = json.loads(db.get_setting("active_progress") or "{}")
    except ValueError:
        record = {}
    with db._conn() as conn:
        rows = conn.execute("SELECT run_id, topic_id, updated_at FROM runs WHERE status = 'producing'").fetchall()
    done = []
    for row in rows:
        run_id = row["run_id"]
        if record.get("run_id") == run_id and record.get("owner_pid"):
            observed = identity(record["owner_pid"])
            if observed is not None and (observed == "unknown" or observed == record.get("owner_identity")):
                continue  # its process is alive, or can't be checked: never declared dead on a guess
        else:
            try:
                started = datetime.fromisoformat(row["updated_at"])
                started = started if started.tzinfo else started.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                continue
            if (datetime.now(timezone.utc) - started).total_seconds() < INTERRUPTED_GRACE_SECONDS:
                continue
        from src.telegram_bot import INTERRUPTED_ERROR
        db.update_run(run_id, "failed", error=INTERRUPTED_ERROR)
        db.clear_active_progress(run_id)
        if topic_engine is not None and row["topic_id"]:
            topic_engine.record_status(row["topic_id"], "queued", run_id=run_id)
        worker_deadline.forget(db, run_id)  # its process cannot release it any more (QF-74)
        log.warning("Run %s was interrupted (its process ended); marked failed, topic back in the queue.", run_id)
        done.append(run_id)
    return done


RUN_OWNER_PREFIX = "run_owner:"


def claim_run(db, run_id: str) -> None:
    """Records this process (pid and creation identity) as the one making run_id, until it releases it or
    ends. Another process never resumes a review wait for a run a live process owns (resume_reviews)."""
    from src.process_state import identity
    worker_deadline.mark_started(run_id)  # its production deadline counts from here (src/worker_deadline.py)
    now = datetime.now(timezone.utc).isoformat()
    try:
        # attempt: the supervisor that launched this worker finds its runs by it (worker_deadline.owned_runs)
        db.set_setting(RUN_OWNER_PREFIX + run_id, json.dumps({"pid": os.getpid(), "identity": identity(os.getpid()),
                                                              "attempt": config.WORKER_ATTEMPT_ID, "at": now}))
        db.set_setting(worker_deadline.STARTED_PREFIX + run_id, now)  # the slot it was made for (missed_slot_notice)
    except Exception as e:  # never fails the run; the review lock still guards the act itself
        log.warning("Could not record the owner of %s: %s", run_id, e)
    try:
        from src import autopilot
        autopilot.claimed(db, run_id, config.WORKER_ATTEMPT_ID)
    except Exception as e:  # losing a Home receipt must not lose the run
        log.warning("Could not identify who started %s: %s", run_id, e)


def release_run(db, run_id: str) -> None:
    """Clears the owner record, only when it is this process's."""
    try:
        record = json.loads(db.get_setting(RUN_OWNER_PREFIX + run_id) or "{}")
        if record.get("pid") == os.getpid():
            db.set_setting(RUN_OWNER_PREFIX + run_id, "")
            worker_deadline.release(db, run_id)  # its deadline bookkeeping ends with the run (QF-74)
    except Exception as e:
        log.debug("Could not release the owner of %s: %s", run_id, e)


def _claimed_before_boot(record: dict) -> bool:
    """Whether an owner record was written before this machine last started. After a reboot a dead owner's pid
    is often reused by a service process this account may not open, which identity() reports as "unknown"
    (alive): without this its review was never resumed again. False when it can't be told."""
    try:
        claimed = datetime.fromisoformat(str(record["at"]))
        claimed = claimed if claimed.tzinfo else claimed.replace(tzinfo=timezone.utc)
        if os.name == "nt":
            import ctypes
            tick = ctypes.WinDLL("kernel32").GetTickCount64
            tick.restype = ctypes.c_ulonglong
            uptime = tick() / 1000.0
        else:
            uptime = float(Path("/proc/uptime").read_text().split()[0])
    except Exception:
        return False
    return claimed.timestamp() < time.time() - uptime - 60  # a minute's margin for clock adjustment


def run_owned_elsewhere(db, run_id: str) -> Optional[int]:
    """The pid of another live process that owns run_id, else None. A process that can't be checked counts
    as alive (never declared dead on a guess); a pid reused by a new process (other identity) does not."""
    from src.process_state import identity
    try:
        record = json.loads(db.get_setting(RUN_OWNER_PREFIX + run_id) or "{}")
    except (TypeError, ValueError):
        return None
    pid = record.get("pid")
    if not isinstance(pid, int) or pid == os.getpid():
        return None
    if _claimed_before_boot(record):  # its process ended with the last boot, whoever has the pid now
        return None
    observed = identity(pid)
    if observed is None:
        return None
    if observed == "unknown" or record.get("identity") in (None, "unknown") or observed == record.get("identity"):
        return pid
    return None


def resume_reviews(coordinator, follow, waiting: Optional[set] = None, decided_only: bool = False) -> List[str]:
    """Every rendered run still awaiting its decision gets a wait, without re-sending the card: at startup
    all of them, and then periodically those already decided (a decision made from the command line, or
    any that nothing acted on). A review card's buttons act only while something waits on them: after a
    restart a tapped Regenerate was recorded and nothing acted on it (dev, 2026-10-23). Runs this process
    already waits on (`waiting`) are skipped; callers never sweep while a production worker is alive,
    since that worker may be the one waiting."""
    # rc102: one approved to post at once whose second check is still missing waits for it (make_up_second_checks, a job
    # of its own): acting on the Approve every two minutes meanwhile only failed, and said so each time
    def held(run_id: str) -> bool:
        from src import second_check
        run = coordinator.db.get_run(run_id) or {}
        at_once = run.get("content_format") == config.LONG_RUN or not getattr(coordinator, "schedule_posts", False)
        found = getattr(coordinator, "_second_check_of", lambda _: None)(run) if decided_only and at_once else None
        return found is not None and second_check.state(*found) == second_check.MISSING
    if not decided_only:   # at startup: approvals recorded before the posting copy's digest (TG G1 F2), once
        try:
            from src.publishable import stamp_legacy_review_copies
            migrated = stamp_legacy_review_copies(coordinator.db)
            if migrated["stamped"] or migrated["held"]:
                log.info("Posting copies recorded before their digest: %d proven and stamped, %d held for a resend.",
                         len(migrated["stamped"]), len(migrated["held"]))
        except Exception as e:  # noqa: BLE001 - never stops startup; an unstamped approval stays held, with its reason
            log.warning("Could not check posting copies recorded before their digest: %s", e)
    query = ("SELECT r.run_id FROM runs r JOIN approvals a ON a.run_id = r.run_id WHERE r.status = 'pending_approval'"
             + (" AND a.decision NOT IN ('pending', 'timeout')" if decided_only else ""))
    try:
        with coordinator.db._conn() as conn:
            runs = [r["run_id"] for r in conn.execute(query) if r["run_id"] not in (waiting or set())]
    except Exception as e:
        log.warning("Could not resume review waits: %s", e)
        return []
    # A run another live process is making or finishing is its own: the CLI's auto-approved dry run was
    # still acting on its Approve (status pending_approval) when the bot resumed its wait and published it
    # a second time (dev, 2026-10-29 06:19, Richat). In production that would be a second post.
    owned = {r: run_owned_elsewhere(coordinator.db, r) for r in runs}
    for run_id, pid in owned.items():
        if pid:
            log.info("Not resuming the review wait for %s: process %s owns it.", run_id, pid)
    runs = [r for r in runs if not owned[r] and not held(r)]
    for run_id in runs:
        log.info("Resuming the review wait for %s.", run_id)
        follow(run_id, resend=False)
    return runs


# A live worker's own Regenerate waits for its reason (120 s, then REGEN_DETAIL_SECONDS for words) after it released
# the run, before its new run row exists: a decision younger than this may still be starting its new version.
REGENERATE_RELEASE_SECONDS = INTERRUPTED_GRACE_SECONDS


def release_unstarted_regenerations(db) -> list[str]:
    """At startup and in the daemon's 10-minute reconcile (U-26): a topic still "in production" whose newest run was
    sent back to Regenerate, whose new version never started and is not queued, goes back to the queue. Only once
    the decision is older than REGENERATE_RELEASE_SECONDS, never while a run is being made, and never for a run a live
    process still owns (round 2, F3). Returns the topics released."""
    from src.control import stale_topics
    if db.get_active_progress() is not None:
        return []
    released = []
    for topic_id, status in stale_topics(db).items():
        if status != "regenerate":
            continue
        with db._conn() as conn:
            row = conn.execute("SELECT run_id, updated_at FROM runs WHERE topic_id = ? AND status <> ? "
                               "ORDER BY rowid DESC LIMIT 1", (topic_id, WAITED)).fetchone()
        if version_wait(db, row["run_id"]):   # rc89: its item asks for it again, with the reason given
            continue
        decided = (db.get_approval(row["run_id"]) or {}).get("decision_timestamp") or row["updated_at"]
        try:
            when = datetime.fromisoformat(str(decided))
            when = when if when.tzinfo else when.replace(tzinfo=UTC)
        except ValueError:
            continue
        if (datetime.now(UTC) - when).total_seconds() < REGENERATE_RELEASE_SECONDS:
            continue
        if run_owned_elsewhere(db, row["run_id"]) or not db.requeue_topic(topic_id, stale=True):
            continue
        log.info("Topic %s is back in the queue: its new version never started.", topic_id)
        released.append(topic_id)
    return released


def _report_interrupted(coordinator, bot) -> None:
    import sqlite3
    try:   # once per database: the runs made before music_selections existed (QF-84), so their publications count
        filled = coordinator.db.backfill_music_selections(OUTPUT_DIR)
        if filled:
            log.info("Music selections recorded for %d earlier run(s).", filled)
    except (OSError, ValueError, AttributeError, sqlite3.Error) as e:   # AttributeError: a stand-in database
        log.warning("Could not record the earlier runs' music selections: %s", e)
    try:   # once per database (REL-LEDGER): the posts published before the content ledger existed, from their receipts
        from src import content_ledger
        rows = content_ledger.backfill(coordinator.db)
        if rows:
            log.info("Content ledger: %d item(s) recorded from earlier publications.", rows)
    except Exception as e:   # noqa: BLE001 - never stops startup; the next start tries again (the key is unset)
        log.warning("Could not record the earlier publications in the content ledger: %s", e)
    from src import story_retired
    story_retired.retire(coordinator.db, OUTPUT_DIR)   # what an earlier release still had booked or half made
    try:   # U-26: never "in_production" with no live or queued run; the run keeps Make again
        release_unstarted_regenerations(coordinator.db)
    except Exception as e:  # noqa: BLE001 - never stops startup; /queue requeue still restores it
        log.warning("Could not release topics whose new version never started: %s", e)
    try:
        notifications.resolve(coordinator.db, SEARCH_WAIT_ITEM)   # rc92: the run that waited ended with its process
        stale = reconcile_interrupted_runs(coordinator.db, coordinator.topic_engine)
    except Exception as e:
        log.warning("Could not reconcile interrupted runs: %s", e)
        return
    if stale and config.TELEGRAM_CLEAN_CHAT:
        say_interrupted(coordinator.db, bot, stale)
    elif stale:
        bot.notify("⚠️ <b>Interrupted run(s) cleared</b>: the process making them ended before they finished. "
                   "Nothing was posted; the topics are back in the queue.\n"
                   + "\n".join(f"• {html.escape(coordinator.db.run_label(r))}" for r in stale), group="needs")


def _finalize_after_review(owner, run_id: str) -> None:
    """QF-186: once a review has a decision (whatever its acting did after), the run's attempt is finalized again, so
    the decision's cards and notes are audited and a confirmed unsafe approval is raised. Never raises."""
    collect = getattr(owner, "_collect_findings", None)
    if not callable(collect):
        return
    try:
        decision = (owner.db.get_approval(run_id) or {}).get("decision")
        if decision in (None, "pending"):
            return
        run = owner.db.get_run(run_id) or {}
        collect(run_id, OUTPUT_DIR / run_id, run.get("topic_id"))
    except Exception as e:  # noqa: BLE001 - the review's own outcome or error stands
        log.warning("Late audit of %s not finalized: %s", run_id, e)


def _raise_unsafe_approval(owner, run_id: str) -> None:
    """QF-215: a run the operator approved while its card offered Approve on a version its release gate blocked is a
    Needs-you item with its Details (History, where the finding is), raised once per run."""
    from src import improve
    db = owner.db
    found = improve.unsafe_approval_to_raise(db, run_id)
    if not found:
        return
    key = db.run_key(run_id)
    actions = [{"text": "🗓️ Posting", "callback_data": f"cpost:{key}"},   # its bookings, posts and their links
               {"text": "Details", "callback_data": f"chist:{key}"}]       # History: the finding and the gate
    _notice(owner, f"⛔ <b>Approved while its gate blocked it</b> · {html.escape(db.run_label(run_id))}\n\n"
                   "The review card offered Approve on a version its release gate had blocked, and it was approved. "
                   "🗓️ Posting shows what was booked or posted, with its links; Details shows the finding."
                   f"\n<blockquote expandable>{html.escape(found['detail'][:600])}</blockquote>",
            section="needs", key=f"unsafe:{run_id}", run=run_id, actions=actions, buttons=[actions])
    improve.mark_unsafe_raised(db, run_id)


def _begin_audit(db, run_id: str) -> None:
    """QF-186: a production attempt of `run_id` begins (never fails the run)."""
    try:
        from src import improve
        improve.begin_attempt(db, run_id)
    except Exception as e:  # noqa: BLE001 - the audit never costs a run
        log.warning("Audit attempt of %s not recorded: %s", run_id, e)


# The limit notice's one button (design §14.2: a Needs-you item offers its action): its fresh start is in the queue
REGENERATION_LIMIT_ACTIONS = [{"text": "📋 Queue", "callback_data": "qrefresh:"}]


def regeneration_limit_notice(db, run_id: str) -> str:
    """What is said when a new version of `run_id` is refused because its video has had them all, and the fresh start
    that works for its topic as it stands (_fresh_start_words)."""
    return (f"🔁 <b>Regeneration limit reached</b> · {html.escape(db.run_label(run_id))}\n\n"
            f"This video has had {MAX_REGENERATIONS} new versions, the most allowed, so nothing new was made. "
            f"{_fresh_start_words(db, run_id)}")


# What a topic held by a run of it waits for, by the topic's status: Queue lists it in neither of its lists
_TOPIC_WAITS_FOR = {
    "approved": "an approved video of it to be posted",
    "in_production": "a run of it that is being made or waits for its review",
    "scheduled": "its booked post (see Posting)",
    "publishing": "a post of it that is being sent now",
    "publish_unknown": "your answer on whether a post of it went out (see Posting)",
}
# rc86 fix rounds 4-5, O2: topic statuses a finished run of it can hold, and the finished statuses that hold them (a
# simulated run never does: it puts its topic back to queued or published)
_HELD_BY_A_FINISHED_RUN = ("approved", "in_production", "scheduled")
_FINISHED_HOLDING = ("approved", "scheduled")
# fix round 6, O2: what another run that holds the topic is, by its status, in the words that name it. The keys are
# exactly control.LIVE_RUN_STATUSES (a test walks them); a run that holds it only by a booking in
# _HOLDING_BOOKINGS is a post being sent or still booked, whatever its own status.
_BEING_MADE = "a run of it that is being made or waits for its review"
_FINISHED = "a run of it that is approved or booked"
_POSTING = "a run of it whose post is being sent or still booked (see Posting)"
_ANOTHER = "another run of it (see Reviews and Posting)"   # a live status not in _HOLDER_KINDS: never untrue
_HOLDER_KINDS = {"producing": _BEING_MADE, "pending": _BEING_MADE, "started": _BEING_MADE,
                 "pending_approval": _BEING_MADE, "approved": _FINISHED, "scheduled": _FINISHED,
                 "publishing": _POSTING, "publish_unknown": _POSTING}
_HOLDING_BOOKINGS = ("pending", "waiting", "blocked", "posting")   # nothing has posted it yet, or it is posting now


def _other_holders(db, run_id: str) -> list[str]:
    """What the other runs of `run_id`'s topic that hold it are (fix rounds 5-6, O2), as _HOLDER_KINDS words, one per
    run: live (control.LIVE_RUN_STATUSES) or with a booking in _HOLDING_BOOKINGS."""
    from src.control import LIVE_RUN_STATUSES
    with db._conn() as conn:
        rows = conn.execute("SELECT o.run_id, o.status FROM runs r JOIN runs o ON o.topic_id = r.topic_id "
                            "AND o.run_id != r.run_id WHERE r.run_id = ?", (run_id,)).fetchall()
    kinds = []
    for row in rows:
        if row["status"] in LIVE_RUN_STATUSES:
            kinds.append(_HOLDER_KINDS.get(row["status"], _ANOTHER))
        elif db.list_scheduled_posts(_HOLDING_BOOKINGS, run_id=row["run_id"]):
            kinds.append(_POSTING)
    return kinds


def _fresh_start_words(db, run_id: str) -> str:
    """The fresh start that works for the topic of `run_id` as it stands, as Queue shows it (rc86 fix round 3, O2:
    every topic not set aside was told to render again from the queue): still queued, under "Set aside"
    (set aside, published, archived, or marked in production with its last run over: control.stale_topics), or held
    by a run of it, with what it waits for, or by this approved or booked video itself when no other run of it holds
    it (fix rounds 4-5: then it waits for nothing else, and nothing is promised)."""
    from src.control import stale_topics
    from src.db import RESTORABLE_STATUSES, SET_ASIDE_STATUSES
    topic = db.get_topic_by_id((db.get_run(run_id) or {}).get("topic_id") or "") or {}
    status = topic.get("status")
    if status == "queued":
        return "Render the topic again from the queue for a fresh start."
    if status in SET_ASIDE_STATUSES:
        return "Its topic is set aside: restore it from the queue's “Set aside” list for a fresh start."
    if status in RESTORABLE_STATUSES or (status == "in_production" and topic.get("id") in stale_topics(db)):
        return "Its topic is in the queue's “Set aside” list: restore it from there for a fresh start."
    if status in _TOPIC_WAITS_FOR:
        waits = _TOPIC_WAITS_FOR[status]
        if status in _HELD_BY_A_FINISHED_RUN:
            from src.control import LIVE_RUN_STATUSES
            own, others = (db.get_run(run_id) or {}).get("status"), _other_holders(db, run_id)
            if not others and own in _FINISHED_HOLDING:   # this video holds it: nothing else is waited for
                return "Its topic is held by this video, so the queue does not offer it now."
            if not others and own not in LIVE_RUN_STATUSES:   # no run of it holds it (a simulated run never does)
                return "Open Queue to see where its topic stands."
            if status == "in_production" and others:   # each kind of run that holds it, named once
                waits = ", and ".join(k for k in (_BEING_MADE, _FINISHED, _POSTING, _ANOTHER) if k in others)
        return (f"Its topic waits for {waits}, so the queue does not offer it now; a fresh start "
                "can be made once that is settled.")
    return "Open Queue to see where its topic stands."


def regeneration_limit_refusal(db, run_id: str, booked: bool | None = None) -> str:
    """Why nothing new is made of a video that has had all its new versions, said before anything is changed, and
    what still works. Plain words: the caller escapes them. For "Make a new version" (`booked` says whether a blocked
    booking stands: rc86 fix round 1, R1: the bookings were cancelled and the run sent back, then the worker
    refused); for Make again on a rejected run (`booked` None, R2: it said "is being made again" and the worker
    refused), with the fresh start that works for its topic. A run held before it was booked has no booking to
    book again or cancel: it too is told its topic's fresh start (fix round 2, F2: it ended at "Nothing was
    changed." and named nothing that works)."""
    said = f"This video has had {MAX_REGENERATIONS} new versions, the most allowed, so no new version is made. "
    if booked:
        return said + "Nothing was changed: its booking stays as it was, and Book again or Cancel booking still work."
    return said + ("" if booked is None else "Nothing was changed. ") + _fresh_start_words(db, run_id)


@contextlib.contextmanager
def regeneration_starting(db, run_id: str):
    """The start record of a regeneration of `run_id` (control.REGEN_STARTING_PREFIX), from before it waits for the
    reason chip until it ends: the panel's "Regenerate did not start" waits while it is there (rc84 item 6). Removed
    when the regeneration returns or raises; one a killed worker leaves is stale after control.REGEN_STARTING_SECONDS.
    Never fails the run."""
    from src.control import REGEN_STARTING_PREFIX
    key = REGEN_STARTING_PREFIX + run_id
    try:
        db.set_setting(key, str(time.time()))
    except Exception as e:  # noqa: BLE001 - the tap's grace still holds
        log.warning("The start record of the regeneration of %s was not written: %s", run_id, e)
    try:
        yield
    finally:
        try:
            with db._conn() as conn:
                conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        except Exception as e:  # noqa: BLE001 - it goes stale by itself
            log.warning("The start record of the regeneration of %s was not removed: %s", run_id, e)


def _record_step_lengths(db, run_id: str) -> None:
    """A run made in one go ends well: each progress step's length is kept for its format's next estimates (rc84
    item 3). A regeneration that reused its voice and music is not a full run: the estimate reads step lengths from
    full runs only (telegram_bot.progress_estimate). Never fails the run."""
    try:
        if not hasattr(db, "record_progress_history") or db.get_setting("regenerating:" + run_id):
            return
        db.record_progress_history(run_id)
    except Exception as e:  # noqa: BLE001 - an estimate never costs a run
        log.debug("Step lengths of %s not recorded: %s", run_id, e)


def _notice(owner, text: str, **item: Any) -> bool:
    """A coordinator's notice with its clean-chat item fields (section, key, run, replace, actions: UI-01), through
    its _alert. A stand-in owner or _alert (tests use a namespace holding a list's append) gets what it takes.
    A Needs-you notice (section "needs") is sent in the needs group, so it rings in either layout: with the clean chat
    off say() leaves the section out, and _alert sent it as "studio", silent (QF-71).
    Returns whether it was sent: False only when the sender said so (TelegramApprovalBot.notify never raises and
    returns False for a send that failed or an item that was not recorded, a message id or True otherwise); a
    stand-in that returns nothing counts as sent. A caller that owes a notice records it as said on True only."""
    if item.get("section") == "needs" and not item.get("group"):
        item["group"] = "needs"
    return notifications.say(owner._alert, text, **item) is not False


PREFLIGHT_MODE = "preflight-failed-mode"   # the strength of the pre-flight that raised the open "preflight" item


def _preflight_mode(require_live: bool, dry_run: bool) -> str:
    """A pre-flight's strength: "live" (the licensed services a real run needs) or "dry" (any weaker one)."""
    return "live" if require_live and not dry_run else "dry"


def preflight_failed(db, require_live: bool, dry_run: bool) -> None:
    """Records the failed pre-flight's strength with its item (S2): the strongest one failing while it is open."""
    try:
        mode = _preflight_mode(require_live, dry_run)
        if mode == "dry" and notifications.has_open(db, "preflight") and db.get_setting(PREFLIGHT_MODE) == "live":
            mode = "live"
        db.set_setting(PREFLIGHT_MODE, mode)
    except Exception as e:  # noqa: BLE001 - not recorded: the item then closes on any later pass, as before
        log.debug("Could not record the pre-flight's mode: %s", e)


def preflight_passed(db, require_live: bool, dry_run: bool) -> None:
    """P-03/S2: a passing pre-flight closes the "preflight" item when it is at least as strong as the one that
    failed (a dry pass answers a dry failure; only a live pass answers a live one). An item with no recorded
    strength (raised before this rule) closes on any pass."""
    try:
        failed = db.get_setting(PREFLIGHT_MODE) or "dry"
    except Exception as e:  # noqa: BLE001 - not known: treated as the weaker, as before the rule
        log.debug("Could not read the pre-flight's mode: %s", e)
        failed = "dry"
    if failed == "dry" or _preflight_mode(require_live, dry_run) == "live":
        notifications.resolve(db, "preflight")


VOICE_FALLBACK_KEY = "voice-fallback"


def say_voice_fallback(owner, fault: str | None) -> None:
    """P-01: the fallback voice (Azure Speech) failed its live check while ElevenLabs voices the run: one line in What
    happened, with what to do, never a reason not to start. No fault, or no live probe (None): nothing."""
    if not fault:
        return
    try:
        _notice(owner, f"🎙 <b>Fallback voice unavailable</b>\n\n{html.escape(fault)}: runs continue on ElevenLabs. "
                       "Its sign-in or its region is wrong: ask for it to be put right.",
                section="info", group="info", key=VOICE_FALLBACK_KEY, replace=True)
    except Exception as e:  # noqa: BLE001 - an info item never stops a run
        log.warning("Could not say the fallback voice's fault: %s", e)


def recheck_accounts(db) -> bool:
    """P-04: the publishing accounts are checked again in the background once their cached result is due (old, of
    another configuration, or a temporary error waiting for its next check), so an old result never raises an alarm
    of its own. The daemon's scheduler and the bot-only process call this every few minutes; accounts.refresh_if_due
    keeps it to one check in flight and one every RECHECK_MINUTES. Never raises."""
    from src import accounts
    try:
        return accounts.refresh_if_due(db)
    except Exception as e:  # noqa: BLE001 - the next turn asks again
        log.warning("Automatic account check not started: %s", e)
        return False


def start_account_rechecks(db, stop: threading.Event | None = None, tell: Callable[..., Any] | None = None
                           ) -> threading.Thread:
    """The bot-only process has no scheduler: a thread asks recheck_accounts every RECHECK_POLL_MINUTES (P-04), and what
    the one Meta token may do (`tell`: how that is said) at its start and then once a day."""
    from src import accounts, meta_token
    stop = stop or threading.Event()

    def loop() -> None:
        starts = 5                 # without an answer the token is asked about again, a few turns long
        while True:
            recheck_accounts(db)
            if tell is not None:
                starts = 0 if meta_token.check(db, tell, start=starts > 0) else max(0, starts - 1)
            if stop.wait(accounts.RECHECK_POLL_MINUTES * 60):
                return
    thread = threading.Thread(target=loop, name="account-rechecks", daemon=True)
    thread.start()
    return thread


def no_daily_run(db) -> None:
    """The bot alone runs no schedule: the time a daemon recorded here counts no more. Never stops a start."""
    try:
        db.set_setting(DAEMON_SCHEDULE_KEY, "")
    except (sqlite3.Error, OSError, AttributeError) as e:   # a stand-in database without settings
        log.debug("The daily run's time was not cleared: %s", e)


def _day_matter(also: Sequence[str] = ()) -> str:
    """rc92: what a message about a day without a video is about: that day (another day without one rings again), and
    what stopped it."""
    from src.local_time import show
    return "\n".join([show(time.time(), "%Y-%m-%d"), *sorted(also)])


def say_queue_empty(bot, result: dict[str, Any]) -> None:
    """The worker's queue_empty result as its Needs-you item, in the selector's own words (QF-194)."""
    if "under Older reviews" in str(result.get("detail", "")):  # held, not exhausted
        # UI-01g: one item, whichever day it is said again
        notifications.say(bot.notify, "⌛ <b>No video today</b>\n\nEvery topic that is left has a video under Older "
                          "reviews. Open one of them again, or add topics.",
                          buttons=[{"text": "🎬 Reviews", "callback_data": "creviews:"}], group="needs",
                          key="run-skipped", replace=True, matter=_day_matter())
    else:
        # QF-194: the selector's own reason ("every topic has been published" was said with three
        # failed topics and zero publications)
        why = str(result.get("detail") or "").strip() or "the topic selector picked none."
        notifications.say(bot.notify, "📭 <b>No video today</b>\n\nNo topic is ready. "
                          f"{html.escape(why[:1].upper() + why[1:])}",
                          buttons=[{"text": "📋 Queue", "callback_data": "qrefresh:"},
                                   {"text": "💡 Propose new topics", "callback_data": "propose:"}],
                          group="needs", key="queue-empty", replace=True, matter=_day_matter())


def say_no_video(db, bot, why: str, due: datetime | None = None) -> None:
    """The day (of `due`, else today) has no video, and nothing else says so (rc92): rings once a day, with the way to
    make one."""
    from src import today
    from src.control import make_now_buttons
    now = time.time()
    text, matter = today.no_video(db, due.timestamp() if due else now, why, now)
    notifications.say(bot.notify, text, group="needs", key="no-video", replace=True, matter=matter,
                      actions=make_now_buttons(db))


def said_by_its_run(db, since: float) -> bool:
    """Whether a run was made since `since` whose own message tells how it ended. A topic set aside for too few facts is
    none: its message only says that the next topic starts."""
    from src import today
    since -= 0.001   # a record keeps microseconds: one made in the same instant would read as made before it
    return any(not notifications.has_key(db, f"fact-starved-next:{run['run_id']}")
               for run in today.runs_since(db, since))


def say_run_not_begun(coordinator, bot, daily: bool, why: str, since: float) -> None:
    """A run that ended before it had a record of its own (rc92, review B3): its message comes from the run, so there
    was none. The daily run: the day has no video. One you asked for: it did not start. A batch says it in batch_step.
    Never fails the launcher."""
    try:
        db = coordinator.db
        if said_by_its_run(db, since) or (daily and making_paused(db)):
            return
        why = re.sub(r"^\w+(?:Error|Exception): ", "", why.strip())[:300]
        why = why or "It ended before it began, with no reason given."
        why = why[:1].upper() + why[1:]
        from src import today
        if not today.refused_since(db, since):
            not_started(coordinator, "Daily run" if daily else "Run", why)
        if daily:
            say_no_video(db, bot, f"The daily run could not begin. {why}")
        else:
            notifications.say(bot.notify, f"⛔ <b>The run did not start</b>\n\n{html.escape(why)}", group="needs",
                              key="rerender-refused", replace=True, matter=why,
                              actions=[{"text": "📋 Queue", "callback_data": "qrefresh:"}])
    except Exception as e:  # noqa: BLE001 - the log has the failure itself
        log.warning("The run that did not begin was not said: %s", e)


def say_worker_crash(db, bot, code: Any, cleared: list[str], run_id: str | None = None) -> None:
    """A crashed worker's item, claiming only what the stored state proves (QF-194 round 2): a run cleared from
    "producing" posted nothing; a run left "publishing" crashed mid-upload, so it is quarantined as unknown
    (db.recover_interrupted_publication: never retried) and asks It posted / It didn't post; otherwise no claim."""
    exit_words = f"exit {html.escape(str(code))}" + (f" / 0x{int(code) & 0xFFFFFFFF:08X}" if isinstance(code, int) else "")
    uploading: list[str] = []
    try:
        with db._conn() as conn:
            rows = [r["run_id"] for r in conn.execute("SELECT run_id FROM runs WHERE status = 'publishing'")]
    except (AttributeError, sqlite3.Error):   # a stand-in database: nothing can be proved
        rows = []
    for run_id in rows:
        try:
            if db.recover_interrupted_publication(run_id):
                uploading.append(run_id)
        except ValueError:   # its upload lock is held: a live upload of this daemon, not the crashed worker's
            continue
    head = "💥 <b>A run crashed</b>\n\nThe bot and the schedule go on."
    if uploading:
        run_id = uploading[0]
        notifications.say(bot.notify, head + f" It was sending <b>{html.escape(db.run_label(run_id))}</b>, so its "
                          "outcome is unknown; it is not sent again. Look at the accounts, then answer below.",
                          buttons=notifications.upload_question(db.run_key(run_id)), group="needs",
                          key=notifications.UNCONFIRMED_PREFIX + run_id, run=run_id, replace=True)
        return
    said = (" Nothing was posted, and its topic is back in the queue." if cleared
            else " Check Posting before you do anything with its run.") + f"\n<i>{exit_words}</i>"
    notifications.say(bot.notify, head + said, group="needs", key="worker-crash",
                      matter=str(time.time()),   # rc92: each crash rings
                      # rc99: it goes when that run is settled. `run_id`: what it had made when none was left to clear
                      run=cleared[0] if len(cleared) == 1 else None if cleared else run_id,
                      actions=[{"text": "📊 Status", "callback_data": "cstat:"}])


def say_interrupted(db, bot, runs: List[str], why: str = "") -> None:
    """The clean chat (UI-01): each run whose process ended before it finished is the Needs-you item "⚠️ Run
    interrupted · <run>" under its failure key fail:<run>, so a worker crash, the reaper and the start-up clearing
    are one item for one run, never three (design §5.6, §10.2)."""
    for run_id in runs:
        # QF-194: the posting claim and the topic's place as committed, never assumed
        said = " ".join(x for x in (nothing_posted(db, run_id), topic_disposition(db, run_id)) if x)
        notifications.say(bot.notify, f"⚠️ <b>Run interrupted</b> · {html.escape(db.run_label(run_id))}\n\n"
                        "It was cut off before it was finished." + (f" {html.escape(said)}" if said else "")
                        + (f" {why}" if why else ""),
            group="needs", key=f"fail:{run_id}", run=run_id, replace=True,
            actions=notifications.failure_actions(db, run_id))


# rc92: Commons' search, too busy at a run's start (commons.busy_error: it rests for 10 minutes), is waited for when no
# topic can be made without it, at most three times and never past 35 minutes from the first choice. A daily run at 9:00
# Eastern then still starts by 9:35, is in review about an hour and a half later, and has the noon slot ahead of it.
SEARCH_WAITS = 3
SEARCH_WAIT_LIMIT = timedelta(minutes=35)
SEARCH_WAIT_ITEM = "commons-search-busy"


def _wait_for_search(owner, rests: datetime) -> None:
    """Until Commons' search may be asked again; said once, as an item that does not ring and closes when the choice is
    made. No run exists yet, so there is nothing to cancel meanwhile; a Pause ends the daily run after the wait."""
    log.info("No topic is ready and Commons' search is too busy; chosen again at %s UTC.", rests.strftime("%H:%M"))
    try:
        _notice(owner, "🖼 <b>Waiting for Commons</b>\n\nIts picture search is too busy just now, and no topic is ready "
                       f"without it. Today's run tries again at {until_words(rests)}.", section="info",
                key=SEARCH_WAIT_ITEM, replace=True)
    except Exception as e:  # noqa: BLE001 - a notice never costs the run
        log.warning("Could not say that the run waits: %s", e)
    while (left := (rests - datetime.now(UTC)).total_seconds()) > -1:   # a second past its end
        time.sleep(min(5.0, left + 1.1))


def prebuild_candidates(db: PipelineDatabase, n: int, waiting: int = 0, but: Sequence[str] = ()) -> list:
    """The next n topics production would pick (queued first) that have approved images, then up to `waiting` more
    (none of `but`) whose pictures are ready and whose facts are not proven yet (rc92: the topics in the queue go first,
    so nothing would ever research these), those whose day is near first. A topic kept for its planned day is not among
    the n."""
    from src import topic_intake
    from src.visual_engine import MissingAssetsError, VisualEngine
    out, ve = [], VisualEngine()
    try:  # the order production really picks in (it used a simpler sort, so it could prepare other topics)
        ranked = db.ranked_topics()
    except QueueEmpty:
        return []
    ordered, intake = topic_intake.choose(ranked)
    for t in ordered:
        if t["status"] not in ("queued", "failed") or (s := intake.get(t["id"])) and s.kind in (
                topic_intake.DATED, topic_intake.MISSED):
            continue
        try:
            ve.get_scene_sequence(t)
        except MissingAssetsError:
            continue
        if len(out) >= n:
            break
        out.append(t)
    taken = {t["id"] for t in out}
    unproven = [t for t in ordered if (s := intake.get(t["id"])) and s.kind == topic_intake.FACTS and not s.failed
                and t["id"] not in taken and t["id"] not in but]
    from src import anniversaries
    day, span = anniversaries.today(), topic_intake.ANNIVERSARY_DAYS

    def day_near(t: dict) -> int:
        soon = anniversaries.near(t, day, span)
        return span + 1 if soon is None else soon
    return out + sorted(unproven, key=day_near)[:waiting]


def research_wait_words(db, run: dict[str, Any]) -> str | None:
    """Why a new version of `run` cannot be made now: a Wikimedia hold runs and its topic's facts must be researched
    (rc89). Asked before anything is changed, so what was asked for stays as it is."""
    from src.fact_sheet import needs_research, research_hold
    hold = research_hold()
    topic = db.get_topic_by_id(str(run.get("topic_id") or "")) if hold else None
    return (f"It waits for Wikimedia until {until_words(hold)}: its facts must be researched again. Nothing was "
            "changed; ask again then." if hold and topic and needs_research(topic) else None)


def version_wait_items(db, topic_id: str) -> list[str]:
    """The keys of the open items that a new version or a Re-render of this topic waits for Wikimedia (rc89)."""
    keys = [str(i.get("dedupe_key") or "") for i in notifications.open_items(db)]
    return [k for k in keys if k.startswith(notifications.VERSION_WAIT)
            and (db.get_run(k.partition(":")[2]) or {}).get("topic_id") == topic_id]


def prebuild_sheets(db: PipelineDatabase, bot, waiting: int | None = None, upcoming: int = 3,
                    fits: Callable[[float], bool] | None = None, but: Sequence[str] = (),
                    begins: Callable[[str], None] = lambda topic_id: None) -> int:
    """The nightly pass's fact sheets for the next three topics production would pick, and for `waiting` more
    (prebuild_candidates; topic_intake.SHEETS_PER_NIGHT), none of which starts unless it ends before the daily run.
    rc89: while Wikimedia holds us
    those that need research are left for another night, with one log line and no item (the photo searches' own item
    says the hold); a hold met on the way does the same."""
    from src import fact_sheet
    from src import topic_intake
    from src.asset_pipeline import documentary_step_fits
    from src.commons import RateLimited
    from src.free_evidence import SearchUnanswered
    said, looked = False, 0   # rc98: the day worker asks for one waiting topic (`upcoming` 0), by its own clock
    waiting = topic_intake.SHEETS_PER_NIGHT if waiting is None else waiting
    for t in prebuild_candidates(db, upcoming, waiting=waiting, **({"but": but} if but else {})):
        if db is not None and making_paused(db):
            break
        # a waiting topic's sheet can wait; one of the next topics is what the run itself would research
        if topic_intake.state(t).kind == topic_intake.FACTS and not (fits or documentary_step_fits)(
                topic_intake.SHEET_SECONDS):
            log.info("Fact sheet pre-build stopped before %s: the daily run is near.", t["id"])
            break
        if (held := fact_sheet.research_hold()) and fact_sheet.needs_research(t):
            if not said:
                log.info("Fact sheet pre-build skipped: Wikimedia asked us to slow down until %s UTC.",
                         held.strftime("%d %b %H:%M"))
            said = True
            continue
        looked += 1
        begins(t["id"])
        try:
            cached = fact_sheet.load(t["id"])
            if not (cached and fact_sheet.on_subject(cached, t)) and fact_sheet.rebuild_refused_recently(t["id"]):
                continue   # L2: researched lately and off its subject, or too few facts: the operator's call now
            if not cached or not fact_sheet.on_subject(cached, t):
                fact_sheet.build(t)   # missing, stale, or about something else (L2)
            notifications.resolve(db, f"fact-sheet:{t['id']}")   # P-03: its sheet is built now
        except Exception as e:
            if isinstance(e, SearchUnanswered):   # rc92: not known, so nothing is recorded and nothing is said
                log.info("Fact sheet pre-build left for another night: %s: %s", t["id"], e)
                continue
            if isinstance(e, RateLimited) and fact_sheet.research_hold():
                log.info("Fact sheet pre-build stopped at %s: %s", t["id"], e)
                said = True
                continue
            if isinstance(e, fact_sheet.OffSubjectSheetError):   # recorded: not paid for again each night
                fact_sheet.note_rebuild_refused(t["id"], str(e))
            elif isinstance(e, fact_sheet.FactStarvedTopicError):
                fact_sheet.note_rebuild_refused(t["id"], str(e), fact_sheet.STARVED_AGAIN_DAYS)
            log.warning("Fact sheet pre-build failed for %s: %s", t["id"], e)
            if topic_intake.state(t).kind == topic_intake.FACTS:
                continue   # rc92: it was not in the queue; it waits, and Queue says why. No message
            bot.notify(f"🧾 <b>Its facts could not be looked up</b> · {html.escape(short_title(t['title']))}\n\n"
                       f"Its run tries again.\n<blockquote expandable>{html.escape(str(e)[:200])}</blockquote>",
                       group="info", key=f"fact-sheet:{t['id']}",
                       actions=[{"text": "📋 Queue", "callback_data": "qrefresh:"}])
    return looked


def new_version(coordinator: "PipelineCoordinator", run_id: str, rerender, busy=lambda: False) -> str:
    """♻️ Make a new version of an episode whose booking was blocked (QF-110): its bookings are cancelled and it is
    remade from this run (Re-render), then it comes to review like any new version. Every refusal comes first: while
    a run is being made (`busy`) nothing is cancelled."""
    if busy():
        return "♻️ A run is in progress; make the new version when it has finished (nothing was changed)."
    refusal = coordinator.prepare_new_version(run_id)
    return f"♻️ {html.escape(refusal)}" if refusal else rerender(run_id)


def _resend_row(db, run_id: str) -> list[dict[str, str]]:
    return [{"text": "🎬 Open it again", "callback_data": f"resend:{db.run_key(run_id)}"}]


TOPIC_MADE_AGAIN = "was made again since"   # in the refusal of an episode whose topic has a later run (_require_release)


def say_review_not_done(db, notify: Callable[..., Any], run_id: str, resend: bool, error: Exception) -> None:
    """What a review's wait, or an approval acted on, failed on, with a button that can work there (rc102): "Open it
    again" was offered for one the gate had refused and for one already approved, and could never open either."""
    from src import autopilot
    status = (db.get_run(run_id) or {}).get("status")
    approved = (db.get_approval(run_id) or {}).get("decision") == "approved"
    why, name = html.escape(_unprefixed(error)[:300]), html.escape(db.run_name(run_id))
    details = [{"text": "Details", "callback_data": f"chist:{db.run_key(run_id)}"}]
    actions, refused, unsure = details, status == "failed" and approved, status == "publish_unknown"
    if refused:
        again = ""
        if TOPIC_MADE_AGAIN not in str(error):   # else its topic is the later run's
            actions = notifications.failure_actions(db, run_id)
            if autopilot.handles(db, run_id):
                again = " " + html.escape(autopilot.words(db, (db.get_run(run_id) or {}).get("topic_id") or ""))
        text = (f"⛔ <b>Approved, but not posted</b> · {name}\n\nThe last checks before it is booked stopped it, so "
                f"nothing goes out: {why}{again}")
    elif unsure:
        actions = notifications.failure_actions(db, run_id)
        text = (f"⚠️ <b>Publish unconfirmed</b> · {name}\n\nThe upload started and no answer came ({why}). It is "
                "not sent again by itself, to avoid a duplicate post. Look at the accounts, then say whether it posted.")
    elif status == "pending_approval" and approved and not resend:
        text = (f"⚠️ <b>Approved, not booked yet</b> · {name}\n\n{why}\n\nThe bot tries it again every 2 minutes. "
                "This message goes when it is booked.")
    elif status in ("pending_approval", "timeout") and not approved:
        actions = _resend_row(db, run_id)
        text = f"⚠️ Couldn't {'re-send' if resend else 'resume'} the review: {why}"
    else:
        text = f"⚠️ <b>That review is over</b> · {name}\n\n{why}"
    if refused or unsure:
        notifications.resolve(db, f"review-lost:{run_id}")
    notifications.say(notify, text, group="needs", run=run_id, replace=True, buttons=actions, actions=actions,
                      key=f"gate:{run_id}" if refused else f"unconfirmed:{run_id}" if unsure else
                      f"review-lost:{run_id}")


def _unprefixed(error: Exception) -> str:
    """An error's words without its own "Not posted: " (the reply already says it: TG G1 round 3c)."""
    return re.sub(r"^\s*Not posted:\s*", "", str(error))


def _held_words(broken: str, live: bool = False, any_reason: bool = False, nothing_posted: bool = False) -> str:
    """A held step's reason in HTML, with advice that names only what works on that screen (TG G1 rounds 3c, 3d):
    where its Reel is live, the plain words that it is not done here, for an approval from before the proof existed
    (and, with `any_reason`, for every reason: a carousel follows a live Reel)."""
    from src.telegram_state import LIVE_REEL_ADVICE, NAMES_ITS_ACTION
    said = " Nothing was posted." if nothing_posted else ""
    if live and (any_reason or broken in NAMES_ITS_ACTION):
        return f"{html.escape(broken)}.{said} {html.escape(LIVE_REEL_ADVICE)}"
    return f"{html.escape(broken)}.{said}"


def _error_words(error: Exception) -> str:
    """An error as said to the operator and compared for "said once": its type and first line, with object
    addresses, long numbers and ids taken out (a network error carries a new address every minute). A refusal is its
    own sentence (operator_jobs.refusal_of), with no Python class name before it (rc86 fix round 3, O1:
    "RecheckUnavailable: ...", "ValueError: Not posted: ...")."""
    from src.operator_jobs import refusal_of
    own = refusal_of(error)
    text = (own or str(error)).strip()
    text = text.splitlines()[0] if text else ""
    text = re.sub(r"0x[0-9a-fA-F]+", "0x…", text)
    text = re.sub(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b", "…", text)
    text = re.sub(r"\b\d{5,}\b", "…", text)
    return (text if own and text else f"{type(error).__name__}: {text}")[:300]


POSTING_ERROR_KEY = "posting_error_said"


def _booking_name(db, post: dict[str, Any] | None) -> str:
    """" at Petra · Reel · Sun 18:00 ABT", or "" when the error was at no one booking."""
    if not post:
        return ""
    from src.fb_text_post import LANES
    from src.local_time import show
    kind = LANES[post["kind"]].noun if post.get("kind") in LANES else {"tiktok": "TikTok"}.get(
        str(post.get("kind")), str(post.get("kind") or "post").capitalize())
    try:
        name = db.run_name(post["run_id"]) if post.get("run_id") else ""
    except Exception as e:  # noqa: BLE001 - the error itself is said all the same
        log.debug("The post of the error has no name: %s", e)
        name = ""
    when = show(post["due_at"], "%a %H:%M %Z") if post.get("due_at") else ""
    return " at " + html.escape(" · ".join(x for x in (name, kind, when) if x))


def _run_under_way(db) -> str:
    """": Petra · run #12", the run that is being made now, or ""."""
    try:
        with db._conn() as conn:
            row = conn.execute("SELECT run_id FROM runs WHERE status = 'producing' "
                               "ORDER BY rowid DESC LIMIT 1").fetchone()
        return f": {html.escape(db.run_name(row[0]))} · run #{db.run_key(row[0])}" if row else ""
    except Exception as e:  # noqa: BLE001 - said without its name
        log.debug("The run under way has no name: %s", e)
        return ""


def _next_in_queue(db) -> str:
    """" Next in the queue: Petra.", as the queue stands now, or ""."""
    try:
        from src.control import next_made
        from src.db import short_title
        topic = next_made(db)[0]
        return f" Next in the queue: {html.escape(short_title(topic['title']))}." if topic else ""
    except Exception as e:  # noqa: BLE001 - said without it
        log.debug("The next topic is not known: %s", e)
        return ""


def say_posting_error(db, bot, error: Exception | None) -> None:
    """A posting pass's error is said once, and again only when it changes or after a pass that worked (QF-110:
    one blocked Reel was reported about once a minute for days). `error` None: the pass worked."""
    said = "" if error is None else _error_words(error)
    try:
        if (db.get_setting(POSTING_ERROR_KEY) or "") == said:
            return
        db.set_setting(POSTING_ERROR_KEY, said)
    except Exception as e:  # noqa: BLE001 - a database that cannot be read still gets the message said
        log.debug("Posting error state not kept: %s", e)
    if error is None:
        notifications.resolve(db, "posting-error")   # P-03: a pass that worked answers the error's item
    else:
        about = _booking_name(db, getattr(error, "booking", None))
        bot.notify(f"⚠️ Scheduled posting hit an error{about}: {html.escape(str(error)[:300])}\n\nIt is tried again "
                   "each minute; you'll hear again only if the error changes.", group="needs", key="posting-error",
                   actions=[{"text": "🗓️ Posting", "callback_data": "cposts:"}])


def start_post_ticker(coordinator: "PipelineCoordinator", bot, stop: threading.Event | None = None) -> threading.Thread:
    """Bot mode's scheduled posting: every minute, publish what is due (held while paused),
    as the daemon's post_due job does. `stop`: set when the bot loop that started it ends, and the ticker ends with
    it (rc88: it slept on time.sleep in a loop with no end, so it outlived its loop)."""
    stop = stop or threading.Event()

    def tick():
        while not stop.wait(60):
            if is_paused(coordinator.db):
                continue
            try:
                coordinator.post_due()
                say_posting_error(coordinator.db, bot, None)
            except Exception as e:
                log.exception("Posting scheduled items failed: %s", e)
                say_posting_error(coordinator.db, bot, e)

    thread = threading.Thread(target=tick, name="post-due", daemon=True)
    thread.start()
    return thread


def private_short_jobs(coordinator: "PipelineCoordinator") -> list[tuple[str, Any]]:
    """[(name, job)] of a Short posted private first (rc90), each run every minute on its own so an upload never keeps
    a Reel, a carousel or a release waiting. None while SHORTS_PRIVATE_FIRST is off, unless a copy is being made public:
    that ends."""
    from src import short_upload
    try:
        wanted = short_upload.switched_on() or short_upload.unfinished(coordinator.db)
    except (sqlite3.Error, AttributeError) as e:
        log.warning("The YouTube Shorts' private copies could not be read: %s", e)
        return []
    if not wanted:
        return []

    def job(work, name):
        def run():
            try:
                work()
            except Exception as e:   # the next pass tries again
                log.exception("%s failed: %s", name, e)
        run.__name__ = name
        return run
    return [(name, job(work, name)) for name, work in (
        ("upload_private_shorts", coordinator.upload_private_shorts),
        ("release_private_shorts", coordinator.release_private_shorts))]


def start_second_checks(coordinator: "PipelineCoordinator", stop: threading.Event) -> threading.Thread:
    """Bot mode's own loop for the second fact checks still missing (rc102; the daemon has a job): a check may take
    minutes, which no review and no post waits for. It ends with the bot loop that started it (`stop`)."""
    def loop():
        while not stop.wait(600):
            try:
                coordinator.make_up_second_checks()
            except Exception as e:  # noqa: BLE001 - asked again at the next pass, at the latest at the slot
                log.warning("The missing second fact checks could not be made: %s", e)
    thread = threading.Thread(target=loop, name="second-checks", daemon=True)
    thread.start()
    return thread


def start_slide_fixes(coordinator: "PipelineCoordinator", stop: threading.Event) -> threading.Thread:
    """Bot mode's own loop for corrected slides still to be drawn or said (rc102; the daemon has a job), also while
    posting is paused. It ends with the bot loop that started it (`stop`)."""
    from src import slide_fix

    def loop():
        while not stop.wait(60):
            slide_fix.resume(coordinator)
    thread = threading.Thread(target=loop, name="slide-fixes", daemon=True)
    thread.start()
    return thread


def start_private_shorts(coordinator: "PipelineCoordinator", stop: threading.Event) -> list[threading.Thread]:
    """Bot mode's private_short_jobs, one loop each; both end with the bot loop that started them (`stop`)."""
    def loop(job):
        while not stop.wait(60):
            job()
    threads = [threading.Thread(target=loop, args=(job,), name=name, daemon=True)
               for name, job in private_short_jobs(coordinator)]
    for thread in threads:
        thread.start()
    return threads


def ideas_job(bot, db: PipelineDatabase, work) -> None:
    """The night's work on ideas, here and now, shown in Jobs with its Cancel (rc93). It is made only while Keep the
    queue full is on; a look-up you started goes first."""
    from src import idea_pool, ideas

    class Here:   # it runs in the schedule's own thread: no worker of the bot is taken for hours
        _max_workers = getattr(getattr(bot, "jobs", None), "slots", 2)

        @staticmethod
        def submit(run) -> None:
            run()
    try:
        if not idea_pool.auto(db):
            return
        if getattr(bot, "jobs", None) is None:
            work()
        else:
            bot.jobs.submit(Here, "Checking ideas", work, lambda job, result: None, resource=ideas.RESOURCE)
    except ValueError as e:   # one runs already, or the list of jobs is full
        log.info("No ideas are checked now: %s", e)
    except Exception as e:  # noqa: BLE001 - it never costs the night's other work
        log.exception("The night's work on ideas did not start: %s", e)


def _proposal_trigger(db: PipelineDatabase, bot) -> Any:
    """Proving one idea, or a search for new ones, is an operator job: cancellable and tied to its originating panel.
    Only a tap starts it (operator, 2026-12-25: no scheduled idea search)."""
    def trigger(idea: dict[str, Any] | None = None, field: str = "", some: bool = False) -> str:
        from src import ideas
        from src.telegram_ui import with_nav

        def work():
            text, buttons = ideas.job(db, idea, field, some)
            return text, with_nav(buttons, "cideas:")
        bot.start_operator_job("Checking an idea" if idea else "Checking ideas" if some else
                               "Searching for ideas", work, resource=ideas.RESOURCE, late=True,
                               subject=idea["title"] if idea else ideas.FIELDS.get(field))
        return ""
    return trigger


def _print_health(res: Dict[str, Any]):
    for k, v in res["details"].items():
        icon = "✓" if v["passed"] else ("✗" if v["required"] else "!")
        print(f"  [{icon}] {k.upper()}: {v['msg']}")
    print(f"Overall: {'READY' if res['all_passed'] else 'ATTENTION REQUIRED'}")


def main(argv=None) -> int:
    from src.asset_pipeline import clean_stored_hold, register_holds
    register_holds()   # rc88: a Wikimedia 429 met in this process is held by every process (the daemon, a run)
    if (config.BASE_DIR / ".restore-isolated").exists():
        print("This is an isolated recovery copy. Runtime commands are disabled until recovery review is complete.")
        return 2
    setup_logging()
    clean_stored_hold()   # rc89: one stored over the cap by an earlier release
    parser = argparse.ArgumentParser(description="Relic & Riddle: Reels research, production & publishing pipeline")
    sub = parser.add_subparsers(dest="command")

    run_p = sub.add_parser("run", help="Produce (and, once approved, publish) one Reel")
    run_p.add_argument("--topic-id")
    run_p.add_argument("--offered", action="store_true",
                       help="The bot chose the topic, nobody named it: another may be made in its place")
    run_p.add_argument("--auto-approve", action="store_true", help="Skip human review (records who approved)")
    run_p.add_argument("--dry-run", action="store_true", help="Do everything except publish")
    run_p.add_argument(
        "--format",
        choices=["reel", "deep-dive", "dual"],
        default="reel",
        help="Format to produce: 'reel' (9:16 vertical), 'deep-dive' (16:9 widescreen), or 'dual' (both)",
    )
    run_p.add_argument("--require-live", action="store_true", help="Enforce production preflight credentials check")
    run_p.add_argument("--run-id", help="Re-use existing run directory to re-render without re-synthesizing voiceover")
    run_p.add_argument("--scheduled", action="store_true", help="The daily run: a Pause stops it while it waits")
    run_p.add_argument("--background-polling", action="store_true", help="Tell bot that supervisor is polling getUpdates")
    run_p.add_argument("--result-file", help="Write the outcome here as JSON (the daemon's worker contract)")
    run_p.add_argument("--regenerate-from", help="A run whose review asked to Regenerate: its reason guides this run")
    _reuse_options(run_p)
    run_p.add_argument("--paid-voice", action="store_true",
                       help="With --dry-run: voice with ElevenLabs anyway (spends credits); real runs always may")
    run_p.add_argument("--paid-motion", action="store_true",
                       help="With --dry-run: buy a motion clip anyway (spends media budget); real runs always may")
    run_p.add_argument("--schedule-posts", action="store_true",
                       help="Once approved, book the Reel into the next posting slot instead of posting at once")

    resume_p = sub.add_parser("resume", help="Continue a failed run, reusing its approved script and voiceover")
    resume_p.add_argument("run_id")
    resume_p.add_argument("--auto-approve", action="store_true")
    resume_p.add_argument("--dry-run", action="store_true")
    resume_p.add_argument("--require-live", action="store_true", help="A regeneration after this resume runs the live preflight")
    resume_p.add_argument("--background-polling", action="store_true", help="Tell bot that supervisor is polling getUpdates")
    resume_p.add_argument("--result-file", help="Write the outcome here as JSON (the daemon's worker contract)")
    resume_p.add_argument("--schedule-posts", action="store_true",
                          help="Once approved, book the Reel into the next posting slot instead of posting at once")

    sub.add_parser("bot", help="Run only the Telegram bot (image review, approvals, /status); no scheduled runs")
    facts_p = sub.add_parser("facts", help="Build verified fact sheets ahead of production")
    facts_p.add_argument("--topic-id")
    facts_p.add_argument("--next", type=int, default=3, help="Build for the next N queued topics without a fresh sheet")
    facts_p.add_argument("--force", action="store_true", help="Rebuild even if a fresh sheet exists")
    credits_p = sub.add_parser("credits-pages", help="The public credits pages of past episodes")
    credits_p.add_argument("action", choices=("backfill", "status", "share-alike"),
                           help="backfill: pages for past episodes; status: whether short captions are on, or why not, "
                                "and whether the token works and when it ends; "
                                "share-alike: the booked posts a rollback to rc91 or rc89 would refuse")
    credits_p.add_argument("run_ids", nargs="*", help="only these runs (default: every run that has posted)")
    credits_p.add_argument("--out", type=Path, help="the folder to write the site into (required without --push)")
    credits_p.add_argument("--push", action="store_true", help="publish to the GitHub repository of the settings")
    policy_p = sub.add_parser("policy", help="Check for new Meta policy changes now (web-searched, sourced)")
    policy_p.add_argument("--telegram", action="store_true", help="Also send the digest to Telegram")
    update_p = sub.add_parser("update", help="Check pinned packages for updates and known vulnerabilities")
    update_p.add_argument("--apply", action="store_true", help="Apply safe/security updates (test-gated, on a branch)")
    daemon_p = sub.add_parser("daemon", help="Run the daily scheduler")
    daemon_p.add_argument("--time", default=DAILY_RUN_TIME, help="Daily run time HH:MM")
    daemon_p.add_argument("--dry-run", action="store_true",
                          help="Everything runs (renders, reviews, approvals) but nothing is posted: approved runs are simulated")

    review_p = sub.add_parser("review", help="Inspect and decide pending approvals")
    review_sub = review_p.add_subparsers(dest="review_action")
    review_sub.add_parser("list")
    for action in ("approve", "reject", "regenerate"):
        decide_p = review_sub.add_parser(action)
        decide_p.add_argument("run_id")
        if action != "approve":
            from src.improve import REASONS as _reasons
            decide_p.add_argument("--reason", choices=sorted(_reasons), default="other",
                                  help="What was wrong (goes to the improvement ledger and, for regenerate, the new version)")
            decide_p.add_argument("--note", default="", help="Your words on what to change")
    send_p = review_sub.add_parser("send", help="Re-send the Telegram review card for a timed-out run and wait")
    send_p.add_argument("run_id")
    send_p.add_argument("--dry-run", action="store_true")
    flash_p = review_sub.add_parser("clear-flash", help="Clear a held possible flash after looking at it (QF-88)")
    flash_p.add_argument("run_id")
    flash_p.add_argument("--looked", action="store_true",
                         help="I watched the held stretch and nothing in it flashes more than 3 times a second")
    pub_p = review_sub.add_parser("publish", help="Publish a rendered run that was never published")
    pub_p.add_argument("run_id")
    pub_p.add_argument("--dry-run", action="store_true")

    topic_p = sub.add_parser("topic", help="Inspect topic rotation")
    topic_sub = topic_p.add_subparsers(dest="topic_action")
    topic_sub.add_parser("next")
    topic_sub.add_parser("list")
    topic_sub.add_parser("requeue").add_argument("topic_id")
    topic_sub.add_parser("repair", help="Requeue topics wrongly counted as published by simulated runs")
    topic_sub.add_parser("propose", help="Search for new ideas (candidates: the bot checks each before it is offered)")
    topic_sub.add_parser("add", help="Add an idea that passes every check now").add_argument("slug")

    assets_p = sub.add_parser("assets", help="Review fetched scene images")
    assets_sub = assets_p.add_subparsers(dest="assets_action")
    assets_sub.add_parser("list")
    assets_sub.add_parser("approve", help="Mark a topic's fetched images as reviewed").add_argument("topic_id")
    review_p = assets_sub.add_parser("review", help="Vision review of photo pools: keep, drop and approve on merit")
    review_p.add_argument("topic_id", nargs="?", help="One topic (default: every pool not decided by the operator)")

    health_p = sub.add_parser("health", help="Pre-flight checks")
    health_p.add_argument("--live", action="store_true", help="Also require production credentials")
    test_p = sub.add_parser("test", help="End-to-end dry run on one topic (publishes nothing)")
    test_p.add_argument("--topic-id", help="Topic to test (default: the next topic production would make)")
    test_p.add_argument("--paid-voice", action="store_true", help="Voice this dry run with ElevenLabs (spends credits)")
    _reuse_options(test_p)
    test_p.add_argument("--paid-motion", action="store_true", help="Let this dry run buy a motion clip (spends media budget)")
    backup_p = sub.add_parser("backup", help="Sync completed runs to OneDrive / Cloud archive")
    backup_p.add_argument("--run-id", help="Specific run ID to backup")
    backup_p.add_argument("--all", action="store_true", help="Backup all finished runs in output/")

    args = parser.parse_args(argv)

    if args.command == "run":
        try:
            coordinator = PipelineCoordinator(schedule_posts=True) if args.schedule_posts else PipelineCoordinator()
            coordinator.paid_voice_in_dry_run = args.paid_voice
            coordinator.paid_motion_in_dry_run = args.paid_motion
            coordinator.scheduled = getattr(args, "scheduled", False)
            if getattr(args, "background_polling", False):
                coordinator.telegram_bot.background_polling = True
            refused = apply_reuse_options(coordinator, args)
            if refused:
                log.error(refused)
                not_started(coordinator, lambda db: _run_title(db, args.topic_id), refused)
                _write_result(getattr(args, "result_file", None), {"status": "refused", "error": refused})
                return 1
            regenerations = 0
            previous = getattr(args, "regenerate_from", None)
            if previous:  # a Regenerate decided outside a running cycle (Resend, or after a restart)
                coordinator._operator_feedback = coordinator._await_reason(
                    previous, wait_seconds=reason_window(coordinator.db, previous, 120))
                # The same topic as the run it replaces, never the next one in the queue: a Kailasa
                # regeneration started on Greek Fire with Kailasa's feedback attached (2026-10-24).
                args.topic_id = args.topic_id or regeneration_topic(coordinator.db, previous)
                if not args.topic_id:
                    not_started(coordinator, "New version", f"Unknown run '{previous}'")
                    _write_result(getattr(args, "result_file", None), {"status": "refused", "error": f"Unknown run '{previous}'"})
                    return 1
                # The chain's count lives with the runs, so the limit holds across restarts (each resumed
                # regeneration counted as the first: 2026-10-23 audit).
                regenerations = regenerations_of(coordinator.db, previous) + 1
                if regenerations > MAX_REGENERATIONS:
                    # rc86 A1: a Needs-you item (it rings): as an Info line nothing said the new version never came
                    notifications.say(
                        coordinator.telegram_bot.notify, regeneration_limit_notice(coordinator.db, previous),
                        group="needs", section="needs", key=f"regen-limit:{previous}", run=previous,
                        actions=REGENERATION_LIMIT_ACTIONS)
                    _write_result(getattr(args, "result_file", None), {"status": "regeneration_limit"})
                    return 0
            # A topic named without a regeneration or reused work is a Render of that topic (QF-173)
            named = bool(args.topic_id) and not previous and coordinator.reuse_from is None
            res = coordinator.run_cycle(args.topic_id, args.auto_approve, args.dry_run, require_live=getattr(args, "require_live", False),
                                        content_format=args.format, _regenerations=regenerations, run_id=getattr(args, "run_id", None),
                                        named=named, offered=bool(getattr(args, "offered", False)))
        except QueueEmpty as e:
            not_started(coordinator, "Run", str(e))
            _write_result(getattr(args, "result_file", None), {"status": "queue_empty", "detail": str(e)})
            return 0  # healthy: nothing new to make
        except PreflightRefused as e:   # P-02: said once, by the pre-flight's own item
            log.error("%s", e)
            not_started(coordinator, lambda db: _run_title(db, args.topic_id), str(e))
            _write_result(getattr(args, "result_file", None), {"status": "preflight_failed"})
            return PREFLIGHT_EXIT_CODE
        except Exception as e:
            if isinstance(e, TopicOnHold):   # refused before its run row: Jobs says so (review L2)
                not_started(coordinator, lambda db: _run_title(db, args.topic_id), str(e))
            _write_result(getattr(args, "result_file", None), {"status": "failed", "error": f"{type(e).__name__}: {e}"[:500]})
            return 1  # already logged and recorded on the run
        if res.get("status") == "not_ready":   # a named Render refused before its run row (item (8))
            not_started(coordinator, lambda db: _run_title(db, res.get("topic_id")),
                        f"its photo set is not ready ({res.get('reason')}). Nothing was made or spent.")
        elif res.get("status") == "paused":   # VIDEO_FORMATS leaves this format out (review L2)
            not_started(coordinator, lambda db: _run_title(db, res.get("topic_id")), str(res.get("reason") or ""))
        elif res.get("status") == WAITED and not res.get("run_id"):   # rc89: no run row was made
            not_started(coordinator, lambda db: _run_title(db, res.get("topic_id")), f"{res.get('reason')}.")
        _write_result(getattr(args, "result_file", None), {k: res.get(k) for k in WORKER_RESULT_KEYS if k in res})
        summary_keys = ["status", "run_id", "master_video", "dual_format"]
        out_dict = {k: res.get(k) for k in summary_keys if k in res}
        if "deep_dive_run" in res:
            out_dict["deep_dive_run"] = {
                k: res["deep_dive_run"].get(k) for k in ("run_id", "status", "master_video", "duration_seconds")
            }
        print(json.dumps(out_dict, indent=2))
        # A decided review is a normal end, not a failure: a Reject made bot mode log the worker as
        # "failed with code 1" (dev, 2026-10-23). Only a run that failed exits non-zero.
        return 0 if res["status"] in RUN_COMPLETED_STATUSES or res.get("handed_off") else 1

    if args.command == "resume":
        result_file = getattr(args, "result_file", None)
        try:
            coordinator = PipelineCoordinator(schedule_posts=True) if args.schedule_posts else PipelineCoordinator()
            if args.background_polling:
                coordinator.telegram_bot.background_polling = True
            res = coordinator.resume_run(args.run_id, args.auto_approve, args.dry_run,
                                         require_live=bool(getattr(args, "require_live", False)))
        except ResumeRefused as e:   # a Re-render the run's state does not allow (review L2); a failure is "failed"
            print(f"Refusing: {e}")
            not_started(coordinator, lambda db: f"Re-render {db.run_label(args.run_id)}", str(e))
            _write_result(result_file, {"status": "refused", "error": str(e)[:500]})
            return 1
        except PreflightRefused as e:   # P-02: said once, by the pre-flight's own item
            log.error("%s", e)
            not_started(coordinator, lambda db: f"Re-render {db.run_label(args.run_id)}", str(e))
            _write_result(result_file, {"status": "preflight_failed"})
            return PREFLIGHT_EXIT_CODE
        except Exception as e:
            _write_result(result_file, {"status": "failed", "error": f"{type(e).__name__}: {e}"[:500]})
            return 1  # already logged and recorded on the run
        _write_result(result_file, {k: res.get(k) for k in WORKER_RESULT_KEYS if k in res})
        print(json.dumps({k: res.get(k) for k in ("status", "run_id", "master_video")}, indent=2))
        return 0 if res["status"] in RUN_COMPLETED_STATUSES or res.get("handed_off") else 1

    if args.command == "credits-pages":
        return credits_pages_command(PipelineDatabase(), args.action, args.run_ids, args.out, args.push)

    if args.command == "policy":
        import re
        from src import llm, policy_watch
        db = PipelineDatabase()
        llm.configure_usage(db.record_llm_usage, db.claude_cap_spend)
        text = policy_watch.digest_text(policy_watch.check(db))
        print(html.unescape(re.sub(r"<[^>]+>", "", text)))
        if args.telegram:
            from src.telegram_bot import TelegramApprovalBot
            TelegramApprovalBot(db=db).notify(text, group="info", key="policy:weekly")
        return 0

    if args.command == "update":
        import re
        from src import maintenance
        plan = maintenance.check()
        print(re.sub(r"<[^>]+>", "", maintenance.report_text(plan)))
        if args.apply:
            if not maintenance.apply_allowed():
                print(maintenance.refusal())
                return 1
            try:
                print(maintenance.apply(plan))
            except Exception as e:
                print(f"Not applied (rolled back): {e}")
                return 1
        return 0

    if args.command == "facts":
        from src import fact_sheet, free_evidence
        db = PipelineDatabase()
        topics = [db.get_topic_by_id(args.topic_id)] if args.topic_id else prebuild_candidates(db, args.next)
        for t in topics:
            if t is None:
                print("Unknown topic"); return 1
            cached = fact_sheet.load(t["id"])
            if cached and not args.force and fact_sheet.on_subject(cached, t):   # L2: else built again, subject first
                print(f"{t['id']}: fresh fact sheet exists"); continue
            if held := fact_sheet.research_hold():   # rc89: the same wait as a run's
                print(f"{t['id']}: {fact_sheet.ResearchHeld(held)}")
                return 1
            try:
                sheet = fact_sheet.build(t)
            except free_evidence.SearchUnanswered as e:   # rc92: not known; nothing is recorded
                print(f"{t['id']}: {e}")
                continue
            except fact_sheet.OffSubjectSheetError as e:
                fact_sheet.note_rebuild_refused(t["id"], str(e))
                print(f"{t['id']}: {e}")
                continue
            print(f"{t['id']}: {len(sheet['facts'])} facts ({sum(f['disputed'] for f in sheet['facts'])} disputed), "
                  f"{len(sheet['dropped'])} dropped")
        return 0

    if args.command in ("bot", "daemon"):
        # A process told not to read its own .env (config.ENV_FILE_SWITCH; only a test session sets it) has the
        # code's defaults for settings: it is refused by name, before the identity check, which would report a
        # missing token as a mismatch on production and start a deaf bot in development.
        if config.ENV_FILE_IGNORED:
            log.error(config.ENV_FILE_IGNORED_REFUSAL)
            print(config.ENV_FILE_IGNORED_REFUSAL, file=sys.stderr)
            return 2
        # Both manual entry points run as this environment's own bot, checked before any Telegram request (QF-190;
        # the managed launchers check it too: scripts/windows_runtime.ps1, src/service_runtime.py).
        from src.bot_identity import identity_problem
        refused = identity_problem(config.TELEGRAM_BOT_TOKEN, config.RELIC_ENVIRONMENT)
        if refused:
            log.error(refused)
            print(refused, file=sys.stderr)
            return 2

        # rc102: said and never a reason not to start, or the booked posts would stop too (the notice: announce)
        from src import claude_first
        if held := claude_first.without_key():
            log.error(held)

    if args.command == "bot":
        from src.local_time import log_zone
        log_zone()   # the effective operator zone and its label, once per start
        db = PipelineDatabase()
        coordinator = PipelineCoordinator(db=db, schedule_posts=POST_SCHEDULING)
        bot = coordinator.telegram_bot
        _report_interrupted(coordinator, bot)  # runs left "producing" by a process that ended
        record_run_mode(db, config.BOT_RUNS_DRY)  # the first line of every card says whether these runs post
        no_daily_run(db)   # so no day misses one (src/today.py)
        coordinator.runs_dry = bool(config.BOT_RUNS_DRY)  # whatever POST_SCHEDULING: the Short guard reads it
        say_voice_gate(db, bot, config.BOT_RUNS_DRY)  # QF-127: a real process with the licence gate off says so
        say_narrator_identity(db, bot)  # QF-78: one Needs-you item while ElevenLabs' voice is not the narrator
        if not bot.is_configured():
            print("Telegram is not configured (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID / TELEGRAM_APPROVER_IDS; "
                  "the chat and approvers must identify people, not the bot).")
            return 1
        bot.register_commands()
        run_lock = threading.Lock()
        launch_lock = threading.RLock()   # a launch's busy check and its start are one step (two drains at once
        worker_proc = None                # launched the same queued run twice)

        review_waits: set = set()  # runs this process is waiting on (the sweep must not start a second)

        def follow_review(run_id: str, resend: bool) -> None:
            """Waits on a review and acts on its decision; a Regenerate starts its run in a worker. The batch's own
            episode (a review its worker handed over, or one resumed after a restart: item 2) moves its /produce batch
            on at the decision, before its Undo window (item 4), and at the wait's end otherwise (once)."""
            def batch_outcome(status: str | None) -> None:
                try:
                    if batch_step(db, status, bot.notify, run_id=run_id):
                        drain_queue()   # the slot is free while the review is open: the next episode starts now
                except Exception as e:  # noqa: BLE001 - the batch says what happened; the wait goes on
                    log.warning("Batch continuation after the review failed: %s", e)

            def work():
                owner = run_id not in review_waits  # only the wait that added it takes it out (a resend's
                review_waits.add(run_id)            # early return removed the id the running wait still needed)
                result: dict[str, Any] = {}
                try:
                    result = coordinator.request_approval(run_id, resend=resend, on_decided=batch_outcome)
                except Exception as e:
                    if (acted := acted_meanwhile(coordinator.db, run_id, resend, e)) is not None:
                        result = {"status": acted}   # the batch still moves on by it
                        return
                    say_review_not_done(coordinator.db, bot.notify, run_id, resend, e)
                    return
                finally:
                    if owner:
                        review_waits.discard(run_id)
                    batch_outcome(result.get("status") or result.get("decision"))
                if result.get("decision") == "regenerate":
                    run = coordinator.db.get_run(run_id) or {}
                    started = launch_worker(run.get("content_format") or "reel",
                                            ["--topic-id", result["topic_id"], "--regenerate-from", run_id], queue=True)
                    if run_id in queued_run_ids(coordinator.db):
                        bot.notify(started, group="runs", key=f"regenerating:{run_id}", run=run_id)
                    else:
                        notifications.say(bot.notify, f"🔄 <b>Regenerating</b> · "
                                          f"{html.escape(coordinator.db.run_name(run_id))}\n\n"
                                          f"With your feedback. {started}", group="runs", run=run_id,
                                          key=f"regenerating:{run_id}")
            threading.Thread(target=work, name="review-wait", daemon=True).start()

        def resend_for_review(run_id: str) -> str:
            follow_review(run_id, resend=True)
            return f"📨 Sending {html.escape(coordinator.db.run_label(run_id))} for review again…"

        def trigger_run(content_format: str = "reel", extra: list[str] | None = None) -> str:
            # A named Render's topic and /render's options reach the worker as the daemon passes them (QF-173)
            return launch_worker(content_format, extra)

        def launch_worker(*args, **kwargs) -> str:
            with launch_lock:   # a Render, a decision, the drain's timer and its sweep never start two workers
                return start_worker(*args, **kwargs)

        def start_worker(content_format: str = "reel", extra: list[str] | None = None, resume: str | None = None,
                         queue: bool = False, batch: bool = False,
                         pending: dict[str, Any] | None = None) -> str:
            """Starts a worker; with `queue` (a regeneration, a re-render, a batch's next episode) a busy slot queues
            the run, persisted, and drain_queue starts it when the worker ends (U-26), as the daemon does."""
            nonlocal worker_proc
            busy = run_lock.locked() or (worker_proc is not None and worker_proc.poll() is None)
            entry = {"content_format": content_format, "extra": extra, "resume": resume, "batch": batch}
            if busy or (queue and queue_wait_reason(db, entry)):   # F8: installing (or a paused batch), it waits too
                if queue:
                    queue_manual_run(db, entry)
                    run_ref = queued_run_id(entry)
                    return queued_reply(db, run_ref) if run_ref else notifications.Outcome(
                        "🎬 Queued: it starts when the current run finishes.", done=True)
                return notifications.Outcome(busy_reply(db, worker_proc.pid if worker_proc else None), done=False)

            def monitor_worker(proc, attempt, limits, result_path, started_at):
                deadline, hard_stop = limits  # seconds: the worker's deadline, and that plus its grace
                handed_off = None
                with run_lock:
                    log.info("Isolated production worker PID %d started.", proc.pid)
                    # Bounded: a worker that outruns its deadline and grace is stopped (src/worker_deadline.py)
                    stdout, stderr, stopped = worker_deadline.supervise(proc, hard_stop, coordinator.db, attempt)
                    rc = proc.returncode
                    if stopped:
                        worker_deadline.finalize_stopped_worker(coordinator.db, attempt, bot.notify, deadline / 60,
                                                                (hard_stop - deadline) / 60, bot.finish_progress_card)
                    if rc != 0:   # S-1: exit 3 too (no result file here: a pre-flight refusal or a native abort)
                        log.error("Production worker PID %d failed with code %d:\n%s", proc.pid, rc, stdout or stderr)
                    else:
                        log.info("Production worker PID %d completed successfully.", proc.pid)
                    # As the daemon does: a worker that ended without finishing its run (a crash) leaves it
                    # "producing" with a live progress card until the next restart otherwise.
                    try:
                        cleared = reconcile_interrupted_runs(coordinator.db, coordinator.topic_engine)
                    except Exception as e:
                        log.warning("Could not check for an interrupted run: %s", e)
                        cleared = []
                    if cleared and config.TELEGRAM_CLEAN_CHAT:
                        log.error("The run's worker ended without finishing (exit %s).", rc)
                        say_interrupted(coordinator.db, bot, cleared, "The program that makes the video ended.")
                    elif cleared:
                        bot.notify(f"💥 <b>The run's worker process ended without finishing</b> (exit {rc}"
                                   + (f" / 0x{rc & 0xFFFFFFFF:08X}" if isinstance(rc, int) and rc else "")
                                   + "). Nothing was posted; the run was cleared and its topic is back in the queue.", group="needs")
                    # The Render that started this worker is no longer "starting" (QF-173 F5): only one worker runs
                    # at a time, so the record is this worker's or older
                    try:
                        from src.control import end_run_starting
                        end_run_starting(db, started_before=time.time())
                    except Exception as e:  # noqa: BLE001 - the 15-minute expiry is the backstop
                        log.warning("Could not end the run's starting record: %s", e)
                    # The worker's outcome (its result file): a review it handed over is followed here, with the slot
                    # free (item 5); a /produce batch's episode moves the batch on (batch_step: item 1)
                    try:
                        result = json.loads(Path(result_path).read_text(encoding="utf-8") or "{}")
                    except (OSError, ValueError):
                        result = {}
                    Path(result_path).unlink(missing_ok=True)
                    status = ("timed_out" if stopped else "crashed" if cleared or (rc != 0 and not result)
                              else result.get("status") or "ended")
                    run_id = launch_run_id(db, result, started_at, batch, extra, resume)
                    if result.get("handed_off") and run_id:
                        handed_off = run_id
                        if batch or batch_owns(db, run_id):
                            note_batch_episode(db, run_id)
                    else:
                        try:
                            batch_step(db, status, bot.notify, run_id=run_id, launched=batch,
                                       error=result.get("error"), batch_at=started)
                        except Exception as e:  # noqa: BLE001 - the worker's end is handled either way
                            log.warning("Batch continuation failed: %s", e)
                if handed_off:
                    follow_review(handed_off, resend=False)
                threading.Timer(5, drain_queue).start()  # after this lock is released: the next queued run starts

            import tempfile
            import uuid

            from src.config import BASE_DIR
            from src.control import launch_if_current
            started = db.get_setting(BATCH_STARTED_KEY) if batch else None
            environment = config.worker_environment()  # an .env edit applies from the next run, not the next restart
            limits = config.run_deadline_limits(environment)  # the deadline this worker reads, and that plus its grace
            attempt = environment["RELIC_WORKER_ATTEMPT"] = uuid.uuid4().hex  # the runs it claims carry it
            # With posting slots on, the worker books the approved Reel like the daemon does.
            command = ["resume", resume, "--require-live"] if resume else ["run", "--require-live", "--format", content_format]
            fd, result_path = tempfile.mkstemp(prefix="rr-run-", suffix=".json")
            os.close(fd)
            started_at = time.time()
            def spawn():
                return subprocess.Popen(
                    [sys.executable, "-u", "main.py", *command, "--background-polling", "--result-file", result_path]
                    + (["--dry-run"] if config.BOT_RUNS_DRY else [])  # nothing posts from a bot-started run by default
                    + (["--schedule-posts"] if POST_SCHEDULING else []) + list(extra or []),
                    cwd=str(BASE_DIR),
                    env=environment,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace",
                    **worker_deadline.launch_options(),
                )

            launched = None
            try:
                launched = launch_if_current(db, pending if pending is not None else entry,
                                             pending is not None, started, spawn)
            finally:
                if launched is None:
                    Path(result_path).unlink(missing_ok=True)
            if launched is None:
                return notifications.Outcome("The request changed or is on hold. Nothing was started.", done=False)
            worker_proc = launched
            threading.Thread(target=monitor_worker, args=(worker_proc, attempt, limits, result_path, started_at),
                             name="worker-monitor", daemon=True).start()
            return notifications.Outcome(f"🎬 Production run launched in isolated worker (PID {worker_proc.pid}). Live "
                                         "progress updates will stream here.", done=True)

        def drain_queue() -> None:
            with launch_lock:   # its look at the queue, the launch and the removal are one step
                take_queue_head()

        def take_queue_head() -> None:
            """Starts the first run waiting for the slot (QF-70, U-26): when a worker has ended, at startup and every 2
            minutes. It leaves the queue only once its worker is launched: a launch that fails or finds the slot taken
            keeps its place (F5); a release install holds the queue and the pause a batch's episode (F8, item 6)."""
            queued = startable_manual_run(db)
            if not queued or run_lock.locked() or (worker_proc is not None and worker_proc.poll() is None):
                return   # the worker holding the slot starts it when it ends; a held queue waits for the sweep
            try:
                launch_worker(queued.get("content_format") or "reel", queued.get("extra"),
                              queued.get("resume"), batch=bool(queued.get("batch")), pending=queued)
            except Exception as e:  # noqa: BLE001 - kept at the front; the next worker's end or the sweep tries again
                log.warning("A queued run could not be launched; it keeps its place: %s", e)
                return

        def rerender_in_bot(run_id: str) -> str:
            return rerender_reply(coordinator, run_id, lambda extra: launch_worker(extra=extra, queue=True) if extra
                                  else launch_worker(resume=run_id, queue=True))

        def produce_batch(n: int) -> str:
            """/produce N (operator, 2026-10-24: a week of episodes in one go): the next N queued topics,
            one worker at a time; each comes to review, and the next starts once that worker has ended
            cleanly, i.e. after your decision."""
            def busy() -> str | None:
                if run_lock.locked() or (worker_proc is not None and worker_proc.poll() is None):
                    return busy_reply(db, worker_proc.pid if worker_proc else None)
                return None
            return reserve_batch(db, n, lambda: launch_worker(batch=True), busy)

        bot.next_run_func = lambda: ON_DEMAND   # no scheduler here: Status and the dashboard say "On demand" (QF-221)
        handler = make_command_handler(
            db, bot.next_run_func,
            trigger_run,
            send_photo=bot.send_photo, pictures=lambda *a, **k: bot.pictures.open(*a, **k), send_audio=bot.send_audio, send_message=lambda text, buttons=None: bot.notify(text, buttons=buttons, record_alert=False, group="studio"), voice_quota=coordinator.audio_engine.voice_quota,
            propose_topics=_proposal_trigger(db, bot),
            run_actions={"pubok": coordinator.confirm_posted,
                         "pubno": coordinator.confirm_not_posted,
                         "resend": resend_for_review,
                         "v2.srccheck": _source_checks(db, bot),
                         "edit": getattr(coordinator, "edit_copy", None),
                         "simpub": coordinator.simulate_publish,
                         "v2.claudecmp": _script_comparison(coordinator, bot),
                         "rerender": rerender_in_bot,
                         "promote": getattr(coordinator, "promote_run", None),
                         "postnow": getattr(coordinator, "post_now", None),
                         "cancelpost": getattr(coordinator, "cancel_post", None),
                         "movepost": getattr(coordinator, "move_post", None),
                         "retrypost": getattr(coordinator, "retry_post", None),
                         "retryreel": getattr(coordinator, "retry_reel", None),
                         "fbcaptions": getattr(coordinator, "add_facebook_captions", None),
                         "fbcover": getattr(coordinator, "set_facebook_cover", None),
                         "rebook": getattr(coordinator, "rebook_followers", None),
                         "newversion": lambda run_id: new_version(coordinator, run_id, rerender_in_bot,
                                                                  busy=lambda: db.get_active_progress() is not None),
                         "ytthumb": getattr(coordinator, "set_youtube_thumbnail", None),
                         "ytshort": getattr(coordinator, "post_youtube_short", None),
                         "shfind": getattr(coordinator, "check_youtube_short", None),
                         "shlive": getattr(coordinator, "youtube_short_live", None),
                         "shnot": getattr(coordinator, "repost_youtube_short", None),
                         "shundo": getattr(coordinator, "undo_youtube_short", None),
                         "carpreview": getattr(coordinator, "preview_carousel", None),
                         "carredraw": getattr(coordinator, "redraw_carousel", None),
                         "slidefix": getattr(coordinator, "correct_slides", None),
                         "carspace": getattr(coordinator, "post_carousel_anyway", None),
                         "carexpire": getattr(coordinator, "expire_spaced_carousel", None)},
            produce_batch=produce_batch,
        )
        # rc88: the loops this mode starts in the background (scheduled posting, the review sweep, the account
        # rechecks) wait on this event, which is set when the bot loop ends, however it ends: none outlives its loop
        # (the sweep and the ticker slept on time.sleep with no end and outlived it; with a sleep that returns at
        # once, a test's stand-in, the sweep turned without a pause and grew without bound)
        services = threading.Event()
        try:
            if POST_SCHEDULING:  # what this mode books, it also posts when due
                # bot-started runs are dry: only promoted ones post
                coordinator.only_promoted = bool(config.BOT_RUNS_DRY)
                record_posting_mode(coordinator)
                start_post_ticker(coordinator, bot, stop=services)
            start_private_shorts(coordinator, services)
            bot.background_polling = True  # set before any review wait starts (see below)
            drain_queue()   # U-26: runs queued before a restart start now, before a resumed decision queues behind them
            resume_reviews(coordinator, follow_review, review_waits)
            handler.resume_kept_undos()  # Undos kept before a restart run now, their outcome said (TG-G3 K1)
            end_suggestions(coordinator.db)

            def sweep_reviews():
                """Every 2 minutes: decided reviews nothing is acting on (a command-line decision, say)."""
                from src import claude_first
                while not services.wait(120):
                    try:
                        claude_first.announce(db, bot)   # rc102: who writes now and why (the daemon has its own job)
                        if not (worker_proc is not None and worker_proc.poll() is None):  # a worker may be the waiter
                            resume_reviews(coordinator, follow_review, review_waits, decided_only=True)
                        drain_queue()   # a queue held by a pause or an install starts once that ends
                    except Exception as e:
                        log.debug("Review sweep failed: %s", e)
            threading.Thread(target=sweep_reviews, name="review-sweep", daemon=True).start()
            start_second_checks(coordinator, services)   # rc102
            start_slide_fixes(coordinator, services)
            start_account_rechecks(db, services, bot.notify)   # P-04: an old account check is redone, no alarm
            from src.control import startup_dashboard_card, when_pools_counted
            # QF-115: drawn at once; the photo sets it has not counted yet are counted in the background, and the card
            # is built again by this builder (its started line kept) once they are
            began = time.time()   # the start itself: Home is built again and must not move it
            bot.startup_card = lambda: startup_dashboard_card(
                db, mode="bot", assets_dir=config.ASSETS_DIR, began=began)
            when_pools_counted(getattr(bot, "pools_counted", None))
            card_text, card_buttons = bot.startup_card()
            bot.warm_up()
            bot.show_dashboard(card_text, card_buttons)
            # This loop owns getUpdates. A review wait this process runs itself (Resend) must read decisions
            # from the database: polling as well made Telegram cut one poller off with 409 Conflict every few
            # seconds, which can drop taps (dev, 2026-10-23). The daemon sets the same.
            bot.background_polling = True
            log.info("Studio Control Center: listening for Telegram commands. Ctrl+C to stop.")
            try:
                poll_loop(bot, handler)
            except KeyboardInterrupt:
                if config.TELEGRAM_CLEAN_CHAT:
                    # UI-01f (design §7.3): the dashboard's footer and the service-state item; the panel is drawn once
                    # more and the renderer lease given up (service_stopped), so the next start renders at once
                    bot.service_stopped()
                else:
                    bot.notify("🔴 <b>Studio Control Center Offline</b> • Service stopped.", record_alert=False,
                               group="info", key="service-state")
            return 0
        finally:
            services.set()

    if args.command == "daemon":
        from apscheduler.schedulers.blocking import BlockingScheduler
        from apscheduler.triggers.cron import CronTrigger

        from src.config import HEARTBEAT_TIME
        from src.local_time import log_zone

        log_zone()   # the effective operator zone and its label, once per start
        post_schedule.log_carousel_days()   # what FACEBOOK_CAROUSEL_DAYS' reading set aside, if anything
        hour, minute = (int(x) for x in args.time.split(":"))
        hb_hour, hb_minute = (int(x) for x in HEARTBEAT_TIME.split(":"))
        coordinator = PipelineCoordinator(schedule_posts=True)
        bot = coordinator.telegram_bot
        _report_interrupted(coordinator, bot)  # nothing runs in this process yet: any "producing" run is orphaned
        record_run_mode(coordinator.db, bool(args.dry_run))  # the masthead: 📡 LIVE posting or 🧪 dry run
        coordinator.runs_dry = bool(args.dry_run)  # whatever POST_SCHEDULING: the Short guard reads it
        say_voice_gate(coordinator.db, bot, bool(args.dry_run))  # QF-127: one Needs-you item while the gate is off
        say_narrator_identity(coordinator.db, bot)  # QF-78: dry runs too, a dry run never checks the narrator
        release_note = None  # after an installed release: the notice that opens the one dashboard panel
        by_itself = POST_SCHEDULING and not args.dry_run   # rc98: only where a finished video can post
        try:  # leases left by the previous process; the schedule the release deployer keeps clear of
            clear_busy_leases(coordinator.db)
            coordinator.db.set_setting(autopilot.LIVE, "1" if by_itself else "")
            recovery.release_seen(coordinator.db)
            coordinator.db.set_setting(DAEMON_SCHEDULE_KEY, json.dumps({"time": args.time, "timezone": TIMEZONE}))
            release_note = announce_release(coordinator.db, bot, startup=True)
        except Exception as e:
            log.warning("Could not record the daemon's release state: %s", e)
        try:  # .env kept up to date with the release's template, nothing changed, no secret shown (src/env_sync.py)
            from src.env_sync import sync_on_start
            settings_note = sync_on_start()
            if settings_note and settings_note != coordinator.db.get_setting("env_sync_reported"):
                bot.notify(settings_note, record_alert=False, group="info", key="settings-check")
                coordinator.db.set_setting("env_sync_reported", settings_note)
        except Exception as e:
            log.warning("Settings check did not run: %s", e)
        bot.register_commands()
        run_lock = threading.Lock()  # one production run at a time (daily job or /run)
        # Only the first callback with the accepted stamp may relinquish this reservation.
        # Subsequent episodes already have a durable entry in the manual queue.
        starting_batches: set[str] = set()

        def batch_starting() -> bool:
            db = coordinator.db
            return bool(starting_batches and db.get_setting(BATCH_STARTED_KEY) in starting_batches
                        and not batch_expired(db))

        rehearsing = threading.Event()   # the run lock is held by a rehearsal of the booked posts, not by a run (rc98)

        def continue_batch(status: str | None, run_id: str | None = None, batch: bool = False,
                           error: str | None = None, drain: bool = False, batch_at: str | None = None) -> None:
            """/produce N in the daemon (operator, 2026-10-25: "bot says I don't know /produce"; production runs the
            daemon, where the batch was never wired): the batch's own episode moves it on (batch_step: `batch`, its
            launch; else the run must be the batch's, never the daily run's or a forgotten batch's). `drain`: the
            queued next episode starts now (a decision on a review the daemon follows; a run's end drains anyway)."""
            if batch_step(coordinator.db, status, bot.notify, run_id=run_id, launched=batch,
                          error=error, batch_at=batch_at) and drain:
                drain_manual_queue()

        def daily_due_soon() -> bool:
            """The daily run starts within the hand-off window: the slot is kept for it (round 2, F2)."""
            when = getattr(daily, "next_run_time", None)
            return (bool(when) and not making_paused(coordinator.db)
                    and when - datetime.now(when.tzinfo) <= DAILY_HAND_OFF)

        def finish_daily_wait(lost: datetime | None = None) -> None:
            """Report a wait that this callback has already cleared in the database."""
            from src import today
            if today.waiting(coordinator.db) is None:
                notifications.resolve(coordinator.db, "daily-skipped")
            if lost:
                not_started(coordinator, today.job_title(lost, time.time()),
                            "skipped: it waited, and its turn came too late for its slot.")
                say_no_video(coordinator.db, bot, "The daily run waited for another run to end, and its turn came too "
                             "late for that day's slot.", lost)

        def end_daily_wait(due: datetime, *, lost: bool = False) -> None:
            """A later request may already have taken the place of the one we saw."""
            from src import today
            db = coordinator.db
            with db._conn() as conn:
                conn.execute("BEGIN IMMEDIATE")
                if today.waiting(db) != due:
                    return
                today.wait(db, None, connection=conn)
            finish_daily_wait(due if lost else None)

        def start_waiting_daily() -> bool:
            """The daily run that found another run still going starts when that one ends (rc92, operator: such a day
            may not end without a new video in silence): asked at each run's end, at the start and in the 10-minute
            reconcile, before the manual queue. Not once the day has its video; while everything is paused it waits on;
            too late for its slot: that rings, also when it is found a day later."""
            from src import today
            from src.control import queue_wait_reason
            db = coordinator.db
            due = today.waiting(db)
            if due is None or making_paused(db):
                return False
            late = datetime.now(due.tzinfo) > today.start_until(db, due)
            if run_lock.locked() and (not late or today.making(db, due)):
                return False   # it waits on; one that is made today may still be the day's video
            if late or today.made_on(db, due):   # the run it waited for may have made it
                end_daily_wait(due, lost=not today.made_on(db, due))
                return False
            if queue_wait_reason(db) or daily_due_soon():
                return False
            scheduler.add_job(production_run, kwargs={"content_format": "dual", "waited": True, "wait_due": due})
            return True

        def drain_manual_queue() -> None:
            """Starts the first manual run nothing holds, waiting behind the one that just ended (or, at startup, behind
            a restart, and in the 10-minute reconcile). It stays queued until its run takes the lock (F5); the queue
            waits while a release is installed (F8) and while the daily run is due within the hand-off window (F2); a
            batch's episode waits while paused, never blocking the versions behind it (item 6)."""
            try:
                if start_waiting_daily():
                    return   # the manual ones go on when it ends
            except Exception as e:  # noqa: BLE001 - it still waits; the next run's end, or 10 minutes, tries again
                log.warning("The daily run that waits could not be started: %s", e)
            try:
                queued = startable_manual_run(coordinator.db)
                if not queued or run_lock.locked() or daily_due_soon():
                    return
            except Exception as e:  # noqa: BLE001 - the queue is kept; the next run's end tries again
                log.warning("Could not read the queued manual runs: %s", e)
                return
            batch_at = {"batch_at": coordinator.db.get_setting(BATCH_STARTED_KEY)} if queued.get("batch") else {}
            scheduler.add_job(production_run, kwargs={"manual": True, **queued, "queued": True, **batch_at})

        def production_run(manual: bool = False, content_format: str = "reel", extra: list[str] | None = None,
                           resume: str | None = None, queued: bool = False, batch: bool = False,
                           batch_at: str | None = None,
                           second: dict[str, str] | None = None,   # rc92: the day's second episode (src/cadence.py)
                           waited: bool = False, wait_due: datetime | None = None,
                           own: dict[str, Any] | None = None):   # rc98: a run by itself after a failure (autopilot)
            # `waited`: the daily run that waited for the one before it (start_waiting_daily)
            # `batch`: a /produce batch's episode (its launch, or its queued next episode): its outcome moves the batch
            import uuid

            from src import today
            db = coordinator.db
            entry = {"content_format": content_format, "extra": extra, "resume": resume, "batch": batch}
            if batch:
                current = db.get_setting(BATCH_STARTED_KEY)
                if batch_at is not None and batch_at != current:
                    if not queued:
                        starting_batches.discard(batch_at)
                    return
                batch_at = current
                if batch_expired(db):
                    end_expired_batch(db)
                    if not queued:
                        starting_batches.discard(batch_at)
                    return
            if (not manual or batch) and making_paused(db):
                log.info("Scheduled run skipped: paused.")
                if batch:
                    if not queued:
                        keep_first_batch(db, entry, batch_at)
                        starting_batches.discard(batch_at)
                    return
                if own or second:
                    return
                if waited:
                    return   # it waits on: after Resume it starts, or rings when that is too late
                scope = "everything" if is_paused(coordinator.db) else "making"
                not_started(coordinator, "Daily run", f"skipped: {scope} was paused when it was due.")
                if by_itself and not second and not own:   # rc103: a day whose run would have rested is no lost one
                    stock_full()
                bot.notify(f"⏸ Daily run left out: {scope} was paused at its time.",
                           transient=True, ttl_minutes=23 * 60 + 50, group="runs", key="paused-skip")
                return
            acquired = run_lock.acquire(blocking=False)
            run_started = time.time()   # a "starting" record written before this is this run's (or older): F5
            if batch and not queued:
                if not acquired:
                    keep_first_batch(db, entry, batch_at)
                starting_batches.discard(batch_at)
                if not acquired:
                    return
            if acquired and queued and startable_manual_run(db) is None:
                run_lock.release()
                return
            if acquired and second and today.waiting(coordinator.db):
                run_lock.release()   # the day's first run still waits for its turn: it goes first
                return
            if acquired and waited:
                selected = today.waiting(db)
                if selected is None or (wait_due is not None and selected != wait_due):
                    run_lock.release()   # started, cleared or replaced before this callback
                    return
                wait_due = selected
            if acquired and by_itself and not manual and not second and not own and stock_full(wait_due):
                run_lock.release()   # rc98: enough finished videos are ahead
                return
            attempt = uuid.uuid4().hex if not manual else ""
            daily_due = daily_wait = None
            if not manual and not second and not own and not (waited and not acquired):
                daily_due, daily_wait = today.due_time(db, run_started), today.waiting(db)
                if daily_wait and not waited and not (daily_due and today.same_day(daily_wait, daily_due)):
                    end_daily_wait(daily_wait, lost=not today.made_on(db, daily_wait))
                    daily_wait = None
            if not acquired and (queued or second or waited or own):
                return   # still at the front of the queue; the run holding the lock starts it when it ends
            if not acquired:
                if manual:   # QF-70: queued behind the run in progress, started when it ends (never dropped)
                    waiting = queue_manual_run(coordinator.db, entry)
                    log.info("A run is in progress; this manual run waits behind it (%d queued).", waiting)
                    return
                # QF-70: the daily run is never skipped silently; rc92: it waits for its turn (start_waiting_daily)
                log.warning("A run is already in progress; the daily run waits for it.")
                due = today.due_time(coordinator.db, time.time()) or datetime.now(UTC)
                today.wait(coordinator.db, due)
                try:
                    from src.local_time import show
                    until = show(today.start_until(coordinator.db, due).timestamp(), "%H:%M %Z")
                except Exception as e:  # noqa: BLE001 - it waits all the same
                    log.warning("How long the daily run can wait is not known: %s", e)
                    until = "its slot"
                notifications.say(bot.notify, "⏰ <b>Today's video waits</b>\n\nAnother run is still going"
                                  f"{_run_under_way(coordinator.db)}. The daily run starts when that one ends, if that "
                                  f"is before {until}. If not, a message rings.",
                                  group="info", key="daily-skipped", replace=True)
                return
            wait_ended = lost_wait = False
            worker_launched = failed_launch = False

            def record(conn):
                nonlocal wait_ended, lost_wait
                if manual:
                    return True
                if not second and not own:
                    # The scheduler and command preparation can outlive a wait. Check the
                    # precise request again under the same write lock as the start record.
                    current_wait = today.waiting(db)
                    if current_wait != daily_wait or (waited and current_wait != wait_due):
                        return False
                    if waited and current_wait is not None:
                        made_today = today.made_on(db, current_wait)
                        deadline = today.start_until(db, current_wait)
                        if made_today or datetime.now(current_wait.tzinfo) > deadline:
                            today.wait(db, None, connection=conn)
                            wait_ended, lost_wait = True, not made_today
                            return False
                try:
                    what = own["what"] if own else "second" if second else "daily"
                    autopilot.started(db, datetime.now(UTC), what, preview=not by_itself and own is None,
                                      attempt=attempt, connection=conn)
                except Exception as e:
                    if own:
                        log.error("No run starts by itself: its start could not be written down: %s", e)
                        return False
                    log.warning("The start of this run was not counted: %s", e)
                if second:
                    cadence.claim(db, second, connection=conn)
                elif not own:
                    if daily_wait:
                        today.wait(db, None, connection=conn)
                    today.started(db, daily_wait if waited else daily_due, run_started, connection=conn)
                return True

            def dispatch(spawn):
                def launch():
                    nonlocal worker_launched
                    proc = spawn()
                    worker_launched = True
                    return proc

                proc = launch_if_current(db, entry, queued, batch_at, launch,
                                         automatic=not manual, record=record, park_first=batch and not queued)
                if wait_ended:
                    finish_daily_wait(daily_wait if lost_wait else None)
                elif proc is not None and daily_wait:
                    try:
                        notifications.resolve(db, "daily-skipped")
                    except Exception as e:
                        log.warning("Could not close the daily wait notice after launch: %s", e)
                return proc

            status, result = None, {}
            handed_off = daily_hand_off = False
            try:
                if second:
                    extra = ["--topic-id", second["topic"], "--offered"]
                if own:
                    extra, resume = (autopilot.arguments(own)[k] for k in ("extra", "resume"))
                # Each run in its own process: a crash costs the run, never the daemon (its bot and schedule).
                worker_began = time.time()
                with busy_lease(coordinator.db, PRODUCTION_LEASE):
                    result = run_in_worker(content_format, dry_run=args.dry_run, schedule_posts=POST_SCHEDULING,
                                           extra=extra if manual or second or own else ["--scheduled", *(extra or [])],
                                           resume=resume, dispatch=dispatch,
                                           **({"attempt": attempt} if attempt else {}))
                status = result.get("status")
                if status == "pending_approval" and result.get("handed_off") and result.get("run_id"):
                    # The worker gave its open review's wait to the daemon (item 5: once its card is out; QF-70
                    # operator ruling 1: before the daily run). The review stays open with its own window and the run
                    # slot is free; a /produce batch goes on at the decision (follow_review).
                    handed_off, daily_hand_off = True, daily_due_soon()
                    ping_healthcheck()
                    if batch or batch_owns(coordinator.db, result["run_id"]):
                        note_batch_episode(coordinator.db, result["run_id"])
                    # no drain from the daily hand-off's wait: the daily run it is for starts the queue when it ends
                    # (a late drain from this wait put a queued run ahead of it)
                    follow_review(result["run_id"], resend=False, drain=not daily_hand_off)
                    if daily_hand_off:
                        label = html.escape(coordinator.db.run_label(result["run_id"]))
                        name = html.escape(coordinator.db.run_name(result["run_id"]))
                        notifications.say(bot.notify, f"🎬 <b>Review still waiting</b> · {name}\n\n{label} still "
                                          "waits for your review; the daily run can start meanwhile."
                                          + (" The batch's next episode starts after your decision." if batch_owns(
                                              coordinator.db, result["run_id"]) else ""),
                                          group="runs", run=result["run_id"], key=f"review-still:{result['run_id']}")
                elif status in ("published", "simulated", "rejected", "scheduled"):
                    ping_healthcheck()
                elif status == WAITED:
                    ping_healthcheck()  # rc89: healthy, waiting for Wikimedia; the worker's own item says until when
                elif status == "queue_empty":
                    ping_healthcheck()  # the system is healthy; it just has nothing new to make
                    say_queue_empty(bot, result)
                elif status == "refused" and str(result.get("error", "")).startswith(MADE_AGAIN):
                    # RC-LLMFAIL M3: its topic was made again since; the run's item was closed, said once as info
                    said = html.escape(str(result["error"]))
                    notifications.say(bot.notify, f"🔁 <b>Re-render not started</b>: {said}", group="needs",
                                      key="rerender-refused", matter=said)
                elif status == "refused":  # a re-render the run's state no longer allows
                    run_ref = coordinator.db.resolve_run(resume) if resume else None
                    notifications.say(bot.notify, f"🔁 <b>Re-render not started</b>: {html.escape(str(result.get('error', '')))}", group="needs",
                        key=f"fail:{run_ref}" if run_ref else "rerender-refused", run=run_ref,
                        actions=[{"text": "Details", "callback_data": f"chist:{coordinator.db.run_key(run_ref)}"}] if run_ref else None)
                elif status == "timed_out" and result.get("stopped"):  # the worker did not stop itself at its deadline
                    deadline, hard_stop = config.run_deadline_limits()
                    worker_deadline.finalize_stopped_worker(coordinator.db, result["attempt"], bot.notify, deadline / 60,
                                                            (hard_stop - deadline) / 60, bot.finish_progress_card)
                elif status == "preflight_failed":
                    # P-02: the pre-flight's own Needs-you item ("preflight") says why; never a crash as well
                    log.warning("The run's pre-flight refused it; its item says why. Nothing else is said.")
                elif status == "crashed":
                    code = result.get("exit_code")
                    log.error("Run worker crashed (exit %s); the daemon carries on.\n%s", code, result.get("stderr_tail", ""))
                    cleared = reconcile_interrupted_runs(coordinator.db, coordinator.topic_engine)
                    if cleared and config.TELEGRAM_CLEAN_CHAT:   # the run's own item (one item for one failure)
                        say_interrupted(coordinator.db, bot, cleared, "The program that makes the video crashed; the "
                                        "bot and the schedule go on.")   # its exit code is in the log above
                    else:
                        say_worker_crash(coordinator.db, bot, code, cleared,
                                         result.get("run_id") or run_made_since(coordinator.db, worker_began))
            except BaseException as e:  # keep the daemon alive; the run is already recorded and alerted
                log.exception("Run failed: %s", e)
                result = {**result, "error": result.get("error") or f"{type(e).__name__}: {e}"}
                failed_launch = not worker_launched
                if failed_launch and batch and not queued:
                    try:
                        if keep_first_batch(db, entry, batch_at):
                            result["error"] += " The first episode is queued for another attempt."
                    except Exception as failure:
                        log.warning("Could not put the batch's first episode back in the queue: %s", failure)
            finally:
                try:   # the Render that scheduled this run is no longer "starting", however it ended (QF-173 F5)
                    from src.control import end_run_starting
                    end_run_starting(coordinator.db, started_before=run_started)
                except Exception as e:  # noqa: BLE001 - the 15-minute expiry is the backstop
                    log.warning("Could not end the run's starting record: %s", e)
                run_lock.release()
                if failed_launch or (status in (None, "failed", "paused") and not batch and not resume):
                    why = str(result.get("error") or result.get("reason") or "")
                    say_run_not_begun(coordinator, bot, not manual and not second and (
                        not own or own["what"] == "again"), why, run_started)
                try:
                    # Without a worker there was no run to settle. The next periodic check
                    # handles work that is still queued, without a tight launch loop.
                    if not failed_launch and not handed_off and status != "deferred":
                        made = launch_run_id(coordinator.db, result, run_started, batch, extra, resume)
                        continue_batch(status, run_id=made, batch=batch, error=result.get("error"), batch_at=batch_at)
                except Exception as e:
                    log.warning("Batch continuation failed: %s", e)
                if by_itself and not failed_launch and status != "deferred":
                    try:
                        if not manual:
                            died = status == "crashed" and not resume and not run_made_since(
                                coordinator.db, run_started)
                            autopilot.ended(coordinator.db, datetime.now(UTC), "died" if died else status, own,
                                            waits_until(result), attempt=attempt)
                        scheduler.add_job(own_start)   # rc98: at once, not at the next ten minutes
                    except Exception as e:  # noqa: BLE001 - the ten-minute look goes on
                        log.warning("What comes after this run was not looked up: %s", e)
                if not failed_launch and not daily_hand_off and status != "deferred":
                    drain_manual_queue()   # QF-70: the next manual run waiting behind this one starts now

        def waits_until(result: dict[str, Any]) -> datetime | None:
            try:
                return datetime.fromisoformat(str(result.get("until")))
            except ValueError:
                return None

        def stock_full(expected: datetime | None = None) -> bool:
            from src import today
            try:
                due = expected or today.waiting(coordinator.db)
                if not autopilot.rests(coordinator.db, datetime.now(UTC)):
                    return False
                log.info("The daily run rests: enough finished videos are ahead.")
                if due is not None:
                    end_daily_wait(due)
                return True
            except Exception as e:  # noqa: BLE001 - it never costs the daily run
                log.warning("The finished videos ahead could not be counted: %s", e)
                return False

        def nothing_waits() -> bool:
            """Nothing runs, waits to run or is due soon, and no version is installed: a run by itself may start."""
            from src import today
            from src.control import release_waits
            db = coordinator.db
            if run_lock.locked() or is_paused(db) or release_waits() or queue_wait_reason(db):
                return False
            if making_paused(db):  # posting rehearsals can run while automatic production and batches wait
                return not startable_manual_run(db)
            return not (batch_starting() or daily_due_soon() or today.waiting(db) or queued_run_ids(db)
                        or json.loads(db.get_setting(MANUAL_QUEUE_KEY) or "[]")
                        or (int(db.get_setting("produce_remaining") or 0) and batch_live(db)))

        def goes_first() -> str:
            """What a rehearsal makes way for now, in words for the day's message."""
            from src import today
            from src.control import release_waits
            db = coordinator.db
            if is_paused(db):
                return "everything is paused"
            if release_waits() or queue_wait_reason(db):
                return "a new version waits to be installed"
            if run_lock.locked() or db.get_active_progress() is not None:
                return "a video is being made"
            if today.waiting(db):
                return "the daily run waits for its turn"
            return "the daily run is about to start" if daily_due_soon() else "a run waits for its turn"

        def own_start():
            """rc98: the records brought up to date, then the next run by itself, when one is wanted (autopilot)."""
            db = coordinator.db
            try:
                if not autopilot.active(db):
                    return
                autopilot.tend(db, bot.notify)
                if making_paused(db) or not nothing_waits():
                    return
                voice = coordinator.audio_engine
                quota = voice.voice_quota if config.is_configured(voice.eleven_key) else lambda: False
                start, why = autopilot.next_start(db, datetime.now(UTC), quota)
                autopilot.looked(db, datetime.now(UTC), why)   # rc103: said on Status, on Home and on its own page
                refusal = coordinator.rerender_refusal(start["resume"]) if start and "resume" in start else None
                if refusal:
                    log.info("Not resumed by itself: %s", refusal)
                    recovery.give_up(db, start["topic"])
                    return
            except Exception as e:  # noqa: BLE001 - asked again in ten minutes
                log.exception("The next run by itself was not looked up: %s", e)
                return
            if start:
                log.info("A run starts by itself: %s.", start)
                production_run(own=start)
            else:
                log.debug("No run starts by itself: %s.", why)

        def produce_batch(n: int) -> str:
            def busy() -> str | None:
                if run_lock.locked() and not rehearsing.is_set():
                    return busy_reply(coordinator.db)
                return "A run is already in progress." if batch_starting() else None

            def launch() -> str:
                # Set before the run is scheduled (the scheduler may start it at once, and its clear must come after
                # this set: else the flag stayed set with nothing running); cleared again when the launch is refused
                stamp = coordinator.db.get_setting(BATCH_STARTED_KEY)
                starting_batches.clear()   # reserve_batch serializes all launches
                starting_batches.add(stamp)
                try:
                    started = trigger_run(batch=True)
                except BaseException:
                    starting_batches.discard(stamp)
                    raise
                if "already in progress" in started or getattr(started, "done", True) is False:
                    starting_batches.discard(stamp)
                return started
            return reserve_batch(coordinator.db, n, launch, busy)

        scheduler = BlockingScheduler(timezone=TIMEZONE)
        # The daily run asks for every format; run_cycle narrows it to VIDEO_FORMATS (default: the Reel only).
        daily = scheduler.add_job(production_run, CronTrigger(hour=hour, minute=minute, timezone=TIMEZONE),
                                  kwargs={"content_format": "dual"},
                                  max_instances=1, coalesce=True, misfire_grace_time=3600)
        drain_manual_queue()   # QF-70: manual runs queued before a restart start once it is up

        def next_run() -> Optional[str]:
            when = getattr(daily, "next_run_time", None)  # set once the scheduler is running
            from src.local_time import strftime   # the zone label (TIMEZONE_LABEL), not tzdata's abbreviation
            return strftime(when, "%a %d %b %H:%M %Z") if when else None

        def heartbeat():
            # On the panel, not a message of its own (operator, 2026-10-25: it repeated the full status): the
            # dashboard is redrawn with a "💓 heartbeat" line. Silent, as the message was; the outside
            # health check still hears from the daemon.
            from src.control import record_heartbeat
            record_heartbeat(coordinator.db)
            backup_check()
            try:   # rc98: the day in one message, silently, in place of the last one
                from src import daily_message
                daily_message.send(coordinator.db, bot.notify)
            except Exception as e:  # noqa: BLE001 - never in the way of the heartbeat
                log.warning("The day's message was not sent: %s", e)
            bot.show_dashboard()
            ping_healthcheck()

        def backup_check():
            # The backup worker's receipt, read hourly: a stale snapshot, lapsed drill or missing hourly copy is a
            # Needs-you notice once a day per set of alerts (QF-72). Production only; dev has no backup worker.
            from src.backup_health import monitored, notify_stale
            try:
                if monitored():
                    notify_stale(coordinator.db, bot)
            except Exception as e:  # noqa: BLE001 - never in the way of the heartbeat it runs inside
                log.warning("Backup freshness check failed: %s", e)

        # No grace limit: a beat missed while the machine slept runs once it wakes (coalesced), so a running daemon
        # never reads as overdue until the next day's beat; a beat missed while the daemon was down is the start's.
        scheduler.add_job(heartbeat, CronTrigger(hour=hb_hour, minute=hb_minute, timezone=TIMEZONE),
                          max_instances=1, coalesce=True, misfire_grace_time=None)
        scheduler.add_job(backup_check, "interval", hours=1, max_instances=1, coalesce=True)

        def graph_dates_check():
            # The Graph token's expiry and the Graph API version's expiration date (QF-34): a Needs-you notice at
            # 14 days and again at 3 days. It only notifies; no post is held by it.
            from src import graph_watch
            graph_watch.notify_due(coordinator.db, bot)

        scheduler.add_job(graph_dates_check, "interval", hours=6, max_instances=1, coalesce=True,
                          next_run_time=datetime.now(timezone.utc))

        meta_asked: list[bool] = []

        def meta_token_check():   # what the one Meta token may do: at each start, then once a day (src/meta_token.py)
            from src import meta_token
            if meta_token.check(coordinator.db, bot.notify, start=not meta_asked):   # without an answer: asked again
                meta_asked.append(True)

        scheduler.add_job(meta_token_check, "interval", hours=6, max_instances=1, coalesce=True,
                          next_run_time=datetime.now(UTC))

        def credits_token_check():   # nothing while no credits page is set up; one notice 14 days before the end
            from src import credits_page
            credits_page.notify_token(coordinator.db, bot)

        scheduler.add_job(credits_token_check, "interval", hours=6, max_instances=1, coalesce=True,
                          next_run_time=datetime.now(UTC))

        def say_claude_first():   # rc102: Gemini took over and why, or Claude is back; nothing to say while it is off
            from src import claude_first
            claude_first.announce(coordinator.db, bot)

        scheduler.add_job(say_claude_first, "interval", minutes=2, max_instances=1, coalesce=True)

        def second_checks():   # rc102: what Gemini could not check in time, as soon as it answers
            try:
                coordinator.make_up_second_checks()
            except Exception as e:  # noqa: BLE001 - asked again at the next pass, at the latest before the post
                log.warning("The missing second fact checks could not be made: %s", e)

        scheduler.add_job(second_checks, "interval", minutes=10, max_instances=1, coalesce=True)

        def monetised_names_check():
            # MONETISED_PLATFORMS names no platform this pipeline knows ("insta"): said once at start, in the log and
            # as an ops notice; every platform then counts as monetised (fail closed; QF-33 review F4).
            from src.music import monetised_setting_notice
            monetised_setting_notice(bot)

        scheduler.add_job(monetised_names_check, next_run_time=datetime.now(timezone.utc))

        def post_due():
            if is_paused(coordinator.db):
                return  # held; slots missed while paused move to the next free slot on resume
            try:
                coordinator.post_due()
                say_posting_error(coordinator.db, bot, None)
            except Exception as e:
                log.exception("Posting scheduled items failed: %s", e)
                say_posting_error(coordinator.db, bot, e)

        def report_release():  # a release refused before the stop window causes no restart to announce it
            try:
                announce_release(coordinator.db, bot)
            except Exception as e:
                log.debug("Release receipt check failed: %s", e)
            from src import lost_videos
            try:
                lost_videos.tend(coordinator.db, bot.notify)
            except Exception as e:  # noqa: BLE001 - an overview: tried again at the next look
                log.warning("The overview of lost videos could not be sent: %s", e)

        scheduler.add_job(report_release, "interval", minutes=5, max_instances=1, coalesce=True)

        def watch_the_outcome():
            """rc98: one ring a day when no Reel is booked and none is coming (src/standstill.py)."""
            from src import standstill
            try:
                standstill.tend(coordinator.db, bot.notify)
            except Exception as e:  # noqa: BLE001 - asked again in ten minutes
                log.exception("Whether the channel stands still was not looked up: %s", e)

        renewing: dict[str, float] = {}   # {run: when its review was last recorded anew by this process}

        def keep_reviews_open():
            """rc98: a review of the stock that would close, or that an earlier version recorded, is recorded anew with
            today's checks, silently; one that no longer passes them is on the pinned card
            (src/review_state.py). Also beside a run."""
            from src import stock
            try:
                for run_id in stock.to_renew(coordinator.db):
                    if time.time() - renewing.get(run_id, 0) < stock.UNKNOWN_FOR.total_seconds():
                        continue   # begun a moment ago; one that did not succeed is tried again after that
                    page = getattr(bot, "review", None)
                    if page is not None and page.view().get("run") == run_id and page.view().get("face"):
                        continue   # its page asks you something, or waits for your words: they would be lost
                    renewing[run_id] = time.time()
                    log.info("The review of %s is recorded anew.", run_id)
                    follow_review(run_id, resend=True)
                stock.look(coordinator.db)
            except Exception as e:  # noqa: BLE001 - asked again in ten minutes
                log.exception("The reviews of the stock were not looked after: %s", e)

        def reconcile_runs():
            if by_itself:
                keep_reviews_open()
            # A run whose process ended mid-way (killed, crashed) is said and cleared now, not at the next daemon
            # start: a stopped development test sat "producing" behind a card that said "no longer current. Run
            # status: producing" (operator, 2026-10-28). A run whose process is alive or can't be checked is untouched.
            if run_lock.locked():
                return  # this daemon's own run: its worker is checked by its own supervision
            _report_interrupted(coordinator, bot)
            drain_manual_queue()   # a queue held by a pause, an install or the daily run starts once that ends
            if by_itself and not run_lock.locked():
                watch_the_outcome()

        scheduler.add_job(reconcile_runs, "interval", minutes=10, max_instances=1, coalesce=True)

        def second_episode():
            """rc92: the day's second episode, when nothing else runs or waits to run (src/cadence.py)."""
            from src import today
            from src import stock
            if today.waiting(coordinator.db) or stock.target(coordinator.db):   # the first goes first
                return
            if (run_lock.locked() or batch_starting() or making_paused(coordinator.db) or daily_due_soon()
                    or queue_wait_reason(coordinator.db) or queued_run_ids(coordinator.db)
                    or json.loads(coordinator.db.get_setting(MANUAL_QUEUE_KEY) or "[]")
                    or (int(coordinator.db.get_setting("produce_remaining") or 0) and batch_live(coordinator.db))):
                return
            voice = coordinator.audio_engine
            quota = voice.voice_quota if config.is_configured(voice.eleven_key) else lambda: False
            chosen = cadence.plan_second(coordinator.db, bot.notify, quota)
            if chosen:
                production_run(second=chosen)

        if POST_SCHEDULING and not args.dry_run:
            scheduler.add_job(second_episode, "interval", minutes=10, max_instances=1, coalesce=True)

        if by_itself:
            scheduler.add_job(own_start, "interval", minutes=10, max_instances=1, coalesce=True)

        def day_work():
            """rc98: one step for the waiting topics (src/day_worker.py), when nothing else goes on."""
            from src import day_worker
            db = coordinator.db
            try:
                if not autopilot.active(db) or run_lock.locked() or daily_due_soon() or day_worker.held(db):
                    return
                with busy_lease(db, day_worker.JOB):
                    day_worker.step(db, lambda fits, but, begins: prebuild_sheets(
                        db, bot, 1, upcoming=0, fits=fits, but=but, begins=begins))
            except Exception as e:  # noqa: BLE001 - the next ten minutes try again
                log.exception("The day worker's step failed: %s", e)

        if by_itself:
            scheduler.add_job(day_work, "interval", minutes=10, max_instances=1, coalesce=True)

        def recheck_shorts():
            # A YouTube Short of unknown outcome asked again (status only, never an upload): stability row D
            try:
                coordinator.recheck_shorts()
            except Exception as e:  # noqa: BLE001 - the next pass asks again
                log.warning("YouTube Short re-check failed: %s", e)
            try:
                short_cover.work(coordinator)   # rc99: each Short that is out gets its cover by itself
            except Exception as e:  # noqa: BLE001 - the next pass goes on
                log.warning("The covers of the YouTube Shorts could not be followed: %s", e)

        from src import short_cover
        try:
            short_cover.begin(coordinator.db)
        except Exception as e:  # noqa: BLE001 - the first pass begins it: a cover never keeps the bot from starting
            log.warning("The start of the YouTube Shorts' covers could not be kept: %s", e)
        scheduler.add_job(recheck_shorts, "interval", minutes=SHORT_RECHECK_MINUTES, max_instances=1, coalesce=True)

        def follow_credits():   # rc91: nothing while no credits page is set up
            try:
                coordinator.follow_credits()
            except Exception as e:  # noqa: BLE001 - the posts carry their full credits; the next pass goes on
                log.warning("The credits pages could not be followed: %s", e)

        scheduler.add_job(follow_credits, "interval", minutes=6, max_instances=1, coalesce=True)

        def watch_deployer():  # a release about to install is announced before the bot goes quiet for it
            try:
                from src.control import deployer_notice
                notice = deployer_notice(coordinator.db)
                if notice:
                    bot.notify(notice, silent=True, record_alert=False, group="info", key="release")
            except Exception as e:
                log.debug("Deployer status check failed: %s", e)

        scheduler.add_job(watch_deployer, "interval", seconds=20, max_instances=1, coalesce=True)

        if POST_SCHEDULING:  # approved Reels are booked into slots; this publishes them when due
            coordinator.only_promoted = bool(args.dry_run)  # a dry-run daemon posts only runs promoted with "Post for real"
            record_posting_mode(coordinator)
            scheduler.add_job(post_due, "interval", minutes=1, max_instances=1, coalesce=True)

            def slide_fixes():   # rc102: corrected slides still to be drawn or said, also while posting is paused
                from src import slide_fix
                slide_fix.resume(coordinator)

            scheduler.add_job(slide_fixes, "interval", minutes=1, max_instances=1, coalesce=True)

            def plan_fb_text_posts():
                # QF-151: each coming Facebook text post slot's draft, on its review card, while they are on
                from src import feed_switch
                if not feed_switch.on(coordinator.db, feed_switch.TEXT) or is_paused(coordinator.db):
                    return
                try:
                    coordinator.plan_fb_text_posts()
                except Exception as e:  # noqa: BLE001 - said in the log; the next pass tries again
                    log.exception("Facebook text posts could not be planned: %s", e)

            scheduler.add_job(plan_fb_text_posts, "interval", minutes=30, max_instances=1, coalesce=True,
                              next_run_time=datetime.now(UTC))

            def swap_fb_posts():
                # rc100: another post for a day you tapped Swap for; nothing is read or written while none is asked for
                try:
                    coordinator.swap_fb_posts()
                except Exception as e:  # noqa: BLE001 - said in the log; the next minute tries again
                    log.exception("Another Facebook post could not be written: %s", e)

            scheduler.add_job(swap_fb_posts, "interval", minutes=1, max_instances=1, coalesce=True)

            def plan_fb_photo_cards():
                # QF-151 P1: each coming Facebook photo card slot's draft, on its review card, while they are on
                from src import feed_switch
                if not feed_switch.on(coordinator.db, feed_switch.PHOTO) or is_paused(coordinator.db):
                    return
                try:
                    coordinator.plan_fb_photo_cards()
                except Exception as e:  # noqa: BLE001 - said in the log; the next pass tries again
                    log.exception("Facebook photo cards could not be planned: %s", e)

            scheduler.add_job(plan_fb_photo_cards, "interval", minutes=30, max_instances=1, coalesce=True,
                              next_run_time=datetime.now(UTC))

        for _, job in private_short_jobs(coordinator):   # with or without booked slots: a posted Reel's Short follows
            scheduler.add_job(job, "interval", minutes=1, max_instances=1, coalesce=True)

        from src import maintenance

        def weekly_update_check():
            try:
                plan = maintenance.check()
            except Exception as e:
                bot.notify(f"🧰 Weekly update check failed: {html.escape(str(e)[:300])}", group="info",
                           key="maintenance:weekly")
                return
            say_update_report(bot, plan)   # an item of the notifications panel, never a message of its own

        scheduler.add_job(weekly_update_check, CronTrigger(day_of_week="mon", hour=hb_hour, minute=hb_minute + 5 if hb_minute < 55 else 0,
                                                           timezone=TIMEZONE), max_instances=1, coalesce=True, misfire_grace_time=3600)

        from src import policy_watch

        def weekly_policy_watch():
            say_policy_watch(coordinator.db, bot, lambda: policy_watch.check(coordinator.db))

        scheduler.add_job(weekly_policy_watch, CronTrigger(day_of_week="wed", hour=hb_hour, minute=hb_minute,
                                                           timezone=TIMEZONE), max_instances=1, coalesce=True,
                          misfire_grace_time=3600)

        def weekly_model_check():
            # QF-77: each configured Gemini model id still served; a retired or unknown one is one Needs-you notice
            # (said again only after it was fixed and broke again). Metadata reads only; nothing is changed.
            from src import provider_watch
            provider_watch.notify_models(coordinator.db, bot)

        scheduler.add_job(weekly_model_check, CronTrigger(day_of_week="thu", hour=hb_hour, minute=hb_minute,
                                                          timezone=TIMEZONE), max_instances=1, coalesce=True,
                          misfire_grace_time=3600)
        from src.provider_watch import model_check_due
        if model_check_due(coordinator.db):   # the daemon was down across the weekly slot: catch up once now
            scheduler.add_job(weekly_model_check, next_run_time=datetime.now(UTC))

        review_waits: set = set()  # runs this process is waiting on (the sweep must not start a second)

        def follow_review(run_id: str, resend: bool, drain: bool = True) -> None:
            """Waits on a review in the background and acts on its decision; a Regenerate becomes a
            production run of the same topic, in its worker, guided by the reason given. The batch's own episode
            (a review the worker handed over, or one resumed after a restart: item 2) moves its /produce batch on at
            the decision, before its Undo window (item 4), and at the wait's end otherwise (continue_batch: once).
            `drain`: the batch's next episode starts at once (not from the daily hand-off's wait: F2)."""
            def batch_outcome(status: str | None) -> None:
                try:
                    continue_batch(status, run_id=run_id, drain=drain)
                except Exception as e:  # noqa: BLE001 - the batch says what happened; the wait goes on
                    log.warning("Batch continuation after the review failed: %s", e)

            def work():
                owner = run_id not in review_waits  # only the wait that added it takes it out (a resend's
                review_waits.add(run_id)            # early return removed the id the running wait still needed)
                result: dict[str, Any] = {}
                try:
                    result = coordinator.request_approval(run_id, dry_run=args.dry_run, resend=resend,
                                                          on_decided=batch_outcome)
                except Exception as e:
                    if (acted := acted_meanwhile(coordinator.db, run_id, resend, e)) is not None:
                        result = {"status": acted}   # the batch still moves on by it
                        return
                    say_review_not_done(coordinator.db, bot.notify, run_id, resend, e)
                    return
                finally:
                    if owner:
                        review_waits.discard(run_id)
                    batch_outcome(result.get("status") or result.get("decision"))
                if result.get("decision") == "regenerate":
                    run = coordinator.db.get_run(run_id) or {}
                    extra = ["--topic-id", result["topic_id"], "--regenerate-from", run_id]
                    waits = start_or_queue(run_id, {"content_format": run.get("content_format") or "reel", "extra": extra})
                    if waits:
                        bot.notify(waits, group="runs", key=f"regenerating:{run_id}", run=run_id)
                    else:
                        notifications.say(bot.notify, f"🔄 <b>Regenerating</b> · "
                                          f"{html.escape(coordinator.db.run_name(run_id))}\n\n"
                                          "With your feedback; its progress card follows.", group="runs", run=run_id,
                                          key=f"regenerating:{run_id}")
            threading.Thread(target=work, name="review-wait", daemon=True).start()

        def resend_for_review(run_id: str) -> str:
            """Re-sends a Reel's review card (in the background; the wait can be long)."""
            follow_review(run_id, resend=True)
            return f"📨 Sending {html.escape(coordinator.db.run_label(run_id))} for review again…"

        propose_topics = _proposal_trigger(coordinator.db, bot)
        def prebuild_fact_sheets():
            """Nightly: verified fact sheets for the next queued topics, so research (and any trouble with
            it) happens well before the daily run, not at 9:00."""
            if making_paused(coordinator.db):
                return
            with busy_lease(coordinator.db, "the nightly fact-sheet build"):
                _prebuild_fact_sheets()

        def _prebuild_fact_sheets():
            from src import topic_intake
            from src.asset_pipeline import documentary_refresh_pick, documentary_space_notice, ensure_pool
            sheets = None
            try:   # rc88 R2: the documentary's intake skips on a full disk, said once until it has room
                documentary_space_notice(coordinator.db, bot.notify)
            except Exception as e:  # noqa: BLE001 - a notice never stops the nightly pass
                log.warning("Nightly disk room check failed: %s", e)
            try:  # photo pools for the next topics too, so a run never waits on review; ready sets are topped up here
                ranked = coordinator.db.ranked_topics()
                ordered, intake = topic_intake.choose(ranked)
                upcoming = [t for t in ordered if t["id"] not in intake or intake[t["id"]].ready][:3]
                documentary = documentary_refresh_pick(upcoming)   # rc88: one documentary photo search a night
                for t in upcoming:
                    if making_paused(coordinator.db):
                        return
                    ensure_pool(t, refresh=True, documentary=t["id"] == documentary)
                if making_paused(coordinator.db):
                    return
                try:   # rc98: a step of its own: its failure never costs the night its search for the waiting topics
                    look_for_a_line(coordinator.db)
                except Exception as e:  # noqa: BLE001
                    log.warning("The nightly look for a line's picture failed: %s", e)
                if making_paused(coordinator.db):
                    return
                topic_intake.say_rule(coordinator.db, bot.notify, ranked)   # once, before the first search changes it
                # rc92: then a few waiting topics. One still short is said on Queue, never in a message
                ready = sum(s.ready for s in intake.values())
                fill = topic_intake.filling(ready)   # few topics are ready: a larger share of the waiting ones tonight
                if fill:
                    sheets = min(topic_intake.FILL_SHEETS, topic_intake.FILL_UNTIL - ready)
                topic_intake.look_for_pictures(
                    [t for t in ranked if t["id"] in intake and not intake[t["id"]].ready], fill=fill,
                    paused=lambda: making_paused(coordinator.db))
            except QueueEmpty as e:
                log.info("Nightly photo pool preparation: %s", e)
            except Exception as e:
                log.warning("Nightly photo pool preparation failed: %s", e)
            if making_paused(coordinator.db):
                return
            prebuild_sheets(coordinator.db, bot, sheets)
            if making_paused(coordinator.db):
                return
            if not args.dry_run:   # rc93: after the queue's own topics
                from src import idea_pool
                ideas_job(bot, coordinator.db, lambda: idea_pool.night(coordinator.db, bot.notify))
            if POST_SCHEDULING and not args.dry_run and not making_paused(coordinator.db):
                cadence.check(coordinator.db, bot.notify)   # rc92: one or two Reels a day, by the topics ready now

        # rc88 ruling D: a pass the misfire grace starts late does no documentary work (documentary_window)
        from src.asset_pipeline import NIGHTLY_HOUR
        scheduler.add_job(prebuild_fact_sheets, CronTrigger(hour=NIGHTLY_HOUR, minute=0, timezone=TIMEZONE),
                          max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
        def check_ideas():
            """rc93: the evening's part of the ideas' checks; it ends before the nightly pass."""
            from src import idea_pool
            if not making_paused(coordinator.db) and idea_pool.auto(coordinator.db):
                with busy_lease(coordinator.db, "the evening check of ideas"):
                    ideas_job(bot, coordinator.db, lambda: idea_pool.evening(coordinator.db))
        def rehearse_posts():
            """rc98: the booked posts of the next week, as their slots will treat them: a round each night and one with
            each new version, a post at a time while nothing is being made (src/rehearsal.py)."""
            from src import rehearsal

            @contextlib.contextmanager
            def idle():
                # asked before each post: a run made, waiting or due soon, an install and a pause go first
                if not nothing_waits() or coordinator.db.get_active_progress() is not None or not run_lock.acquire(
                        blocking=False):
                    yield goes_first()
                    return
                rehearsing.set()
                try:
                    with busy_lease(coordinator.db, "rehearsing the booked posts"):
                        yield True
                finally:
                    rehearsing.clear()
                    run_lock.release()
            try:
                if rehearsal.work(coordinator, idle):
                    bot.show_dashboard()
            except Exception:  # noqa: BLE001 - tried again at the next pass; no post depends on it
                log.exception("Rehearsing the booked posts failed.")
            drain_manual_queue()   # a run asked for meanwhile found the slot taken: it starts now

        if POST_SCHEDULING and not args.dry_run:
            scheduler.add_job(rehearse_posts, "interval", minutes=10, max_instances=1, coalesce=True)
        if not args.dry_run:
            scheduler.add_job(check_ideas, CronTrigger(hour=22, minute=15, timezone=TIMEZONE), max_instances=1,
                              coalesce=True, misfire_grace_time=3600)

        def improvement_cycle():
            """Nightly: old rows are pruned and the posting accounts checked; then, in silence, a problem of the scripts
            that keeps coming back gets a candidate writing rule, tested on the eval (free quota only, a few drafts a
            night, never during a production run). Only a rule that wins is put to you; none is adopted without you."""
            with busy_lease(coordinator.db, "the improvement cycle"):
                _improvement_cycle()

        def _improvement_cycle():
            from src import accounts, improve
            try:
                pruned = coordinator.db.prune_history()
                if any(pruned.values()):
                    log.info("Pruned old rows: %s", pruned)
            except Exception as e:
                log.warning("History pruning failed: %s", e)
            try:  # the publishing accounts really work (not just "a key is set")
                accounts.forced_check(coordinator.db)   # what it finds is said by its condition (cond:accounts), once
            except Exception as e:
                log.warning("Account check failed: %s", e)
            try:
                improve.make_proposals(coordinator.db)
                if improve.proposals(coordinator.db, "testing") and run_lock.acquire(blocking=False):
                    try:
                        from scripts.eval_prompts import run_candidates
                        rows = run_candidates(coordinator.db)
                    finally:
                        run_lock.release()
                    for p in improve.update_gates(coordinator.db, rows):
                        if p["status"] == "ready":
                            proposal_notice(bot, coordinator.db, p)
                rules_tested(bot, coordinator.db, None)
            except Exception as e:  # noqa: BLE001 - the next night tries again
                rules_tested(bot, coordinator.db, e)

        def weekly_digest():
            from src import improve
            try:
                # Kept for the dashboard's 📰 Weekly digest panel, and a nudge that leaves after a minute
                # (operator, 2026-10-25): no message that stays in the chat for a week.
                from src.control import record_weekly_digest
                record_weekly_digest(coordinator.db, improve.digest_text(coordinator.db))
                bot.show_dashboard()
                from src import notice_conditions
                notice_conditions.announce_digest(coordinator.db, bot)
            except Exception as e:
                log.warning("Weekly digest failed: %s", e)

        def collect_audience():
            from src import audience
            try:
                n = audience.collect(coordinator.db)
                if n:
                    log.info("Audience metrics: %d snapshot(s) stored.", n)
                    log.info("Audience sources: %s", " | ".join(audience.sources_health(coordinator.db)["lines"]))
                audience.fill_retention(coordinator.db)   # rc99: the Facebook graphs that no token could read before
                from src import fb_caption_check
                fb_caption_check.check(coordinator.db, coordinator._alert)   # rc103: the credit line, read back once
                audience.star_slots(coordinator.db)   # rc93: the posting times that did better so far
                from src import fb_post_report
                fb_post_report.collect(coordinator.db)   # rc100: the Facebook text posts and photo cards, apart
                fb_post_report.say_once(coordinator.db, coordinator._alert)
                # Weak results go to the audit ledger, where a recurring one becomes a proposal.
                filed = audience.file_findings(coordinator.db)
                if filed:
                    log.info("Audience: %d finding(s) filed to the improvement ledger.", filed)
            except Exception as e:
                log.warning("Audience metrics collection failed: %s", e)

        scheduler.add_job(improvement_cycle, CronTrigger(hour=4, minute=0, timezone=TIMEZONE),
                          max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
        scheduler.add_job(weekly_digest, CronTrigger(day_of_week=DIGEST_DAY, hour=hb_hour, minute=hb_minute, timezone=TIMEZONE),
                          max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
        # Hourly: a pass with nothing due is one query
        scheduler.add_job(collect_audience, CronTrigger(minute=20, timezone=TIMEZONE),
                          max_instances=1, coalesce=True, misfire_grace_time=3 * 3600)

        def check_accounts_now():  # so status and the dashboard show real account state from the start
            try:
                from src import accounts
                accounts.forced_check(coordinator.db)
            except Exception as e:
                log.warning("Account check failed: %s", e)
        threading.Thread(target=check_accounts_now, name="account-check", daemon=True).start()

        def account_rechecks():   # P-04: an old account check is checked again, never an alarm of its own
            recheck_accounts(coordinator.db)
        from src.accounts import RECHECK_POLL_MINUTES
        scheduler.add_job(account_rechecks, "interval", minutes=RECHECK_POLL_MINUTES, max_instances=1, coalesce=True)

        def apply_updates() -> str:
            def work():
                try:   # never under a running production cycle, nor while a review decision is acted on (ACTING)
                    with run_lock, ACTING.updating(), busy_lease(coordinator.db, "package updates"):
                        try:
                            bot.notify(maintenance.apply(maintenance.check()), group="info", key="updates-done")
                        except Exception as e:
                            bot.notify(f"❌ Updates not applied (rolled back): {html.escape(str(e)[:500])}",
                                       group="info", key="updates",
                                       actions=[{"text": "Details", "callback_data": "cstat:"}])
                except RuntimeError as e:   # a decision began to be acted on between the reply and this start
                    bot.notify(f"⚠️ Updates not applied: {html.escape(str(e))}", group="info", key="updates",
                               actions=maintenance.retry_buttons())

            held = (rehearsing.is_set() and REHEARSING) or run_lock.locked()
            return apply_updates_reply(held or (ACTING.busy() and UPDATES_ACTING),
                                       threading.Thread(target=work, name="apply-updates", daemon=True).start)

        def trigger_run(content_format: str = "reel", extra: List[str] | None = None, batch: bool = False) -> str:
            checks = rehearsing.is_set()   # rc98: no run holds the slot: this one is queued behind the check
            if run_lock.locked() and not checks:
                return "A run is already in progress."
            mark = {"batch": True, "batch_at": coordinator.db.get_setting(BATCH_STARTED_KEY)} if batch else {}
            scheduler.add_job(production_run, kwargs={"manual": True, "content_format": content_format,
                                                      "extra": extra, **mark})
            options = render_options_words(extra)
            if checks:
                asked = f" ({html.escape(options)})" if options else ""
                return (f"🎬 {REHEARSING} Your video{asked} starts right after it. "
                        "You'll get the review card when it's rendered; nothing posts without your approval.")
            if options:  # /render fresh STEP, /render reuse N
                return ("🎬 Starting a run now (" + html.escape(options) + "). You'll get the review card when "
                        "it's rendered; nothing posts without your approval.")
            return "🎬 Starting a run now. You'll get the review card when it's rendered; nothing posts without your approval."

        def start_or_queue(run_id: str, run: dict[str, Any]) -> str | None:
            """A regeneration or a re-render starts now, or waits behind the run in progress (U-26), while paused or a
            release is installed (F8), or for the daily run due within the hand-off window (F2), said by the reply it
            returns; None when it was started."""
            if run_lock.locked() or queue_wait_reason(coordinator.db, run) or daily_due_soon():
                queue_manual_run(coordinator.db, run)
                return queued_reply(coordinator.db, run_id)
            scheduler.add_job(production_run, kwargs={"manual": True, **run})
            return None

        def rerender_run(run_id: str) -> str:
            # rejected: a regeneration with the recorded reason, reusing what was paid for; failed: resumed in place
            return rerender_reply(coordinator, run_id, lambda extra: start_or_queue(
                run_id, {"content_format": "reel", "extra": extra or None, "resume": None if extra else run_id}))

        bot.next_run_func = next_run
        handler = make_command_handler(coordinator.db, next_run, trigger_run, send_photo=bot.send_photo, pictures=lambda *a, **k: bot.pictures.open(*a, **k), send_audio=bot.send_audio, send_message=lambda text, buttons=None: bot.notify(text, buttons=buttons, record_alert=False, group="studio"),
                                       voice_quota=coordinator.audio_engine.voice_quota,
                                       apply_updates=apply_updates, propose_topics=propose_topics,
                                       run_actions={"pubok": coordinator.confirm_posted,
                                                    "pubno": coordinator.confirm_not_posted,
                                                    "resend": resend_for_review,
                                                    "edit": getattr(coordinator, "edit_copy", None),
                                                    "simpub": coordinator.simulate_publish,
                                                    "rerender": rerender_run,
                                                    "promote": getattr(coordinator, "promote_run", None),
                                                    "postnow": getattr(coordinator, "post_now", None),
                                                    "cancelpost": getattr(coordinator, "cancel_post", None),
                                                    "movepost": getattr(coordinator, "move_post", None),
                                                    "retrypost": getattr(coordinator, "retry_post", None),
                                                    "retryreel": getattr(coordinator, "retry_reel", None),
                         "fbcaptions": getattr(coordinator, "add_facebook_captions", None),
                         "fbcover": getattr(coordinator, "set_facebook_cover", None),
                         "rebook": getattr(coordinator, "rebook_followers", None),
                         "newversion": lambda run_id: new_version(coordinator, run_id, rerender_run,
                                                                  busy=lambda: (run_lock.locked()
                                                                                and not rehearsing.is_set())
                                                                  or coordinator.db.get_active_progress() is not None),
                         "ytthumb": getattr(coordinator, "set_youtube_thumbnail", None),
                         "ytshort": getattr(coordinator, "post_youtube_short", None),
                         "shfind": getattr(coordinator, "check_youtube_short", None),
                         "shlive": getattr(coordinator, "youtube_short_live", None),
                         "shnot": getattr(coordinator, "repost_youtube_short", None),
                         "shundo": getattr(coordinator, "undo_youtube_short", None),
                         "carpreview": getattr(coordinator, "preview_carousel", None),
                         "carredraw": getattr(coordinator, "redraw_carousel", None),
                         "slidefix": getattr(coordinator, "correct_slides", None),
                         "carspace": getattr(coordinator, "post_carousel_anyway", None),
                         "carexpire": getattr(coordinator, "expire_spaced_carousel", None)},
                                       produce_batch=produce_batch)

        def poll_telegram():
            poll_loop(bot, handler)

        if bot.is_configured():
            bot.warm_up()
            bot.background_polling = True  # this thread owns getUpdates; approval waits read the database
            threading.Thread(target=poll_telegram, name="telegram-poller", daemon=True).start()
        resume_reviews(coordinator, follow_review, review_waits)  # cards still in the chat keep working after a restart
        handler.resume_kept_undos()  # Undos kept before a restart run now, their outcome said (TG-G3 K1)
        end_suggestions(coordinator.db)

        def sweep_reviews():  # decided reviews nothing is acting on (a command-line decision, say)
            if not run_lock.locked():  # a production worker may be the one waiting
                resume_reviews(coordinator, follow_review, review_waits, decided_only=True)

        scheduler.add_job(sweep_reviews, "interval", minutes=2, max_instances=1, coalesce=True)

        log.info("Daemon scheduled daily at %s (%s); heartbeat at %s. Ctrl+C to stop.", args.time, TIMEZONE, HEARTBEAT_TIME)
        try:
            from src.control import startup_dashboard_card, when_pools_counted

            began = time.time()   # the start itself: Home is built again and must not move it

            def startup_card():
                card_text, card_buttons = startup_dashboard_card(
                    coordinator.db, mode="daemon", time_str=args.time, timezone_str=TIMEZONE,
                    assets_dir=config.ASSETS_DIR, began=began)
                if args.dry_run:
                    card_text = card_text.replace("\n\n", "\n\n🧪 <b>Validation mode</b>: runs, reviews and approvals work, but nothing is posted.\n\n", 1)
                if release_note:  # the chat was just cleared: the release leads the panel (one panel, not two)
                    card_text = card_text.replace("\n\n", f"\n\n{release_note}\n\n", 1)
                return card_text, card_buttons
            # QF-115: built again by the same builder once the photo sets it had not counted yet are counted
            bot.startup_card = startup_card
            when_pools_counted(getattr(bot, "pools_counted", None))
            from src import ideas
            threading.Thread(target=ideas.compare_once, args=(coordinator.db,), name="ideas-compared",
                             daemon=True).start()
            # A daemon restarted after its beat time (17 Dec: down 09:31-16:58 UTC over the 08:00 beat) was said
            # "overdue, the daemon may not be running" by its own dashboard until the next day's beat. Once it has
            # stayed up DAEMON_UP_AFTER, its start is kept under its own key (control.record_daemon_up): the overdue
            # rule stays on the daily beat, excused only until the first beat due since that start.
            from src.control import DAEMON_UP_AFTER, record_daemon_up
            daemon_started = datetime.now(UTC)

            def stayed_up():
                try:
                    record_daemon_up(coordinator.db, daemon_started)
                except Exception as e:  # noqa: BLE001 - the daily beat still comes
                    log.warning("Daemon start not recorded: %s", e)
            scheduler.add_job(stayed_up, "date", run_date=daemon_started + DAEMON_UP_AFTER, misfire_grace_time=None)
            card_text, card_buttons = startup_card()
            scheduler.add_job(lambda: bot.show_dashboard(card_text, card_buttons))
            scheduler.start()
        except (KeyboardInterrupt, SystemExit):
            log.info("Daemon stopped.")
            if config.TELEGRAM_CLEAN_CHAT:
                bot.service_stopped()   # UI-01f: footer, service-state item, the lease given up (design §7.3)
            else:
                bot.notify("🔴 <b>Production Daemon Offline</b> • Scheduled runs stopped.", record_alert=False,
                           group="info", key="service-state")
        return 0

    if args.command == "review":
        db = PipelineDatabase()
        if args.review_action == "list":
            pending = db.list_pending_approvals()
            print(f"Pending approvals: {len(pending)}")
            for item in pending:
                print(f"  {item['run_id']} | {item['script_payload'].get('title', item['topic_id'])} | {item['created_at']}")
        elif args.review_action in ("approve", "reject", "regenerate"):
            decision = {"approve": "approved", "reject": "rejected", "regenerate": "regenerate"}[args.review_action]
            appr = db.get_approval(args.run_id) or {}
            if decision == "regenerate" and regeneration_limit_reached(db, args.run_id):
                # rc86 A1: refused here as on the review panel: the worker would make nothing
                print(f"Refusing: {args.run_id} has had {MAX_REGENERATIONS} new versions, the most allowed. "
                      "The review stays open: approve, edit or reject it.")
                return 1
            if decision == "regenerate" and (short := new_version_short(db, args.run_id)):
                print(f"Refusing: no new version can be made now: {short}. The review stays open. "
                      "Look for pictures first.")
                return 1
            blocked = gate_problems(db, args.run_id) if decision == "approved" and appr.get("decision") == "pending" else []
            stale = cli_review_problem(db, args.run_id, appr) if decision == "approved" and not blocked else None
            if stale:
                print(f"Refusing: {args.run_id} {stale}." + ("" if "review send" in stale else
                      f" The review stays open: resend it (`review send {args.run_id}`), then decide on the current "
                      "card."))
                return 1
            if blocked:
                # As on the card, which offers no Approve here: the review stays open for Edit, Regenerate or
                # Reject (dev, 2026-10-27: approved seven times, refused at release each time).
                print(f"Refusing: {args.run_id} is blocked at the release gate, so it is not approved:\n  - "
                      + "\n  - ".join(blocked) + "\nThe review stays open: edit, regenerate or reject it.")
                return 1
            if db.update_approval_decision(args.run_id, decision, decided_by="cli"):
                if decision != "approved":
                    from src import improve
                    improve.record_reason(db, args.run_id, args.reason, decision, args.note)
                try:  # the card in Telegram must not stay tappable after a CLI decision
                    from src.telegram_bot import TelegramApprovalBot
                    TelegramApprovalBot(db=db).dismiss_approval_buttons(args.run_id)
                except Exception as e:
                    log.debug("Could not update the Telegram card: %s", e)
                print(f"{args.run_id}: {decision}. The waiting run picks this up within seconds.")
            else:
                appr = db.get_approval(args.run_id)
                print(f"{args.run_id}: no pending approval (current: {appr and appr['decision']}). "
                      f"To publish a finished run, use `review publish {args.run_id}`.")
                return 1
        elif args.review_action == "clear-flash":
            from src.release import (
                clear_flash_hold,
                flash_failure,
                held_flash,
                write_release_report,
            )
            run = db.get_run(args.run_id)
            if not run or not run.get("master_video_path"):
                print(f"Unknown run or no rendered video: {args.run_id}")
                return 1
            report = write_release_report(run, dry_run=False)
            failing = flash_failure(report)
            if failing:     # QF-88 round 7: a failing flash is a hazard, never cleared by a look
                print(f"Refusing: {args.run_id} fails the flash check, so it cannot be cleared; re-render it "
                      f"without that flashing.\n  {failing}")
                return 1
            held = held_flash(report)
            if not held:
                print(f"{args.run_id}: no flash stretch is held for this master; nothing to clear.")
                return 1
            flash = next(c for c in report["checks"] if c["name"] == "picture_flash")
            run_dir = Path(run["master_video_path"]).parent
            print(flash["detail"])
            for sheet in flash.get("contact_sheets") or []:
                print(f"  contact sheet: {run_dir / sheet['path']}")
            if not args.looked:
                print("Not cleared. Watch the stretch, then run this again with --looked to clear it.")
                return 1
            clear_flash_hold(run_dir, report, by="cli")
            print(f"{args.run_id}: the held stretch is cleared for these bytes. Approve it on the card or with "
                  f"`review approve {args.run_id}`.")
        elif args.review_action == "send":
            try:
                res = PipelineCoordinator(db).request_approval(args.run_id, dry_run=args.dry_run)
            except ValueError as e:
                print(f"Refusing: {e}")
                return 1
            print(json.dumps(res, indent=2, default=str))
            return 0 if res["status"] in ("published", "simulated") else 1
        elif args.review_action == "publish":
            run = db.get_run(args.run_id)
            if not run:
                print(f"Unknown run {args.run_id}")
                return 1
            if run["status"] in ("published", "publish_unknown"):
                print(f"Refusing: run status is '{run['status']}'.")
                return 1
            if run["status"] not in ("pending_approval", "timeout", "approved", "simulated"):
                print(f"Refusing: run status '{run['status']}' is not a finished, unpublished render.")
                return 1
            blocked = gate_problems(db, args.run_id, dry_run=bool(args.dry_run) or None)
            if blocked:
                print(f"Refusing: {args.run_id} is blocked at the release gate, so it is not approved:\n  - "
                      + "\n  - ".join(blocked))
                return 1
            db.record_approval(args.run_id, run["topic_id"])
            if not db.update_approval_decision(args.run_id, "approved", decided_by="cli-publish"):
                from src import topic_updates
                if topic_updates.other_record(db, args.run_id):
                    print("Refusing: its facts changed before approval. Make a new version.")
                    return 1
            try:
                res = PipelineCoordinator(db).publish_run(args.run_id, dry_run=args.dry_run)
            except ValueError as e:
                print(f"Refusing: {e}")
                return 1
            print(json.dumps(res, indent=2, default=str))
            return 0 if res["status"] in ("published", "simulated") else 1
        else:
            review_p.print_help()
        return 0

    if args.command == "topic":
        db = PipelineDatabase()
        if args.topic_action == "next":
            t = db.get_next_topic()
            print(f"Next topic: {t['title']} ({t['id']})\nHook: {t['hook']}\n"
                  f"Location: {t['location'].get('name')}, {t['location'].get('country')}")
        elif args.topic_action == "list":
            topics = db.list_all_topics()
            print(f"Topic bank: {len(topics)} topics, {sum(1 for t in topics if t['times_published'])} published")
            for t in topics:
                print(f"  [{t['status']:<15}] x{t['times_published']} {t['id']}: {t['title']}")
        elif args.topic_action == "requeue":
            t = db.get_topic_by_id(args.topic_id)
            if t and t["times_published"]:
                answer = input(f"'{t['title']}' has already been published {t['times_published']}x. Repeating a topic "
                               "risks Meta's unoriginal-content rules. Requeue anyway? [y/N] ")
                if answer.strip().lower() != "y":
                    print("Not requeued.")
                    return 1
            db.requeue_topic(args.topic_id)
            print(f"Requeued {args.topic_id}.")
        elif args.topic_action == "propose":
            from src import idea_pool, llm
            llm.configure_usage(db.record_llm_usage, db.claude_cap_spend)
            try:
                found = idea_pool.search(db)
            except idea_pool.Stop as stop:
                print(f"Nothing was searched for: {stop}.")
                return 1
            for p in found:
                print(f"\n[{p.slug}] {p.title}\n  {p.hook}\n  sources: {', '.join(s.url for s in p.sources[:2])}")
            print("\nThey are candidates: the bot checks each at night, and those that pass stand on its Ideas page.")
        elif args.topic_action == "add":
            from src import topic_proposer
            try:
                print(f"Added {topic_proposer.add(db, args.slug)}.")
            except ValueError as e:
                print(e)
                return 1
        elif args.topic_action == "repair":
            fixed = db.repair_simulated_publications()
            print(f"Requeued {len(fixed)} topic(s) with no live publication: {fixed}")
        else:
            topic_p.print_help()
        return 0

    if args.command == "assets":
        from src.config import MIN_SCENE_IMAGES
        from src.credits import approve_set, load_credits
        from src.visual_engine import MissingAssetsError, VisualEngine

        if args.assets_action == "list":
            ve = VisualEngine()
            for t in PipelineDatabase().list_all_topics():
                topic_dir = ASSETS_DIR / t["id"]
                try:
                    n = len(ve.get_scene_sequence(t))
                    state = f"ready ({n})"
                except MissingAssetsError:
                    cr = load_credits(topic_dir)
                    n = len(cr["images"])
                    state = f"needs review ({n})" if n >= MIN_SCENE_IMAGES else f"short ({n}/{MIN_SCENE_IMAGES})"
                print(f"  {state:<20} {t['id']}")
        elif args.assets_action == "approve":
            try:
                print(approve_set(ASSETS_DIR / args.topic_id, MIN_SCENE_IMAGES))
                from src import topic_intake
                why = topic_intake.state(PipelineDatabase().get_topic_by_id(args.topic_id) or {"id": args.topic_id}).why
                if why:   # approved, and what it still waits for before it counts as queued
                    print(f"Note: {args.topic_id} is not in the queue yet: {why}.")
            except ValueError as e:
                print(e)
                return 1
        elif args.assets_action == "review":
            from src.image_review import review_pool
            db = PipelineDatabase()
            topics = [db.get_topic_by_id(args.topic_id)] if args.topic_id else db.list_all_topics()
            for t in topics:
                if t and host_state.exists(ASSETS_DIR / t["id"] / "credits.json"):
                    if not args.topic_id and load_credits(ASSETS_DIR / t["id"]).get("reviewed_by") == "vision":
                        continue  # already reviewed on merit; name the topic to review it again
                    s = review_pool(t, ASSETS_DIR / t["id"], force=bool(args.topic_id))  # a named topic is re-reviewed
                    print(f"{s['status']:26} {t['id']:40} kept {s['kept']}"
                          + "".join(f"\n    - {f}: {why}" for f, why in s.get("dropped", [])))
        else:
            assets_p.print_help()
        return 0

    if args.command == "health":
        res = PreFlightHealthChecker().run_all(require_live=args.live)
        _print_health(res)
        return 0 if res["all_passed"] else 1

    if args.command == "test":
        try:
            coordinator = PipelineCoordinator()
            coordinator.paid_voice_in_dry_run = args.paid_voice
            coordinator.paid_motion_in_dry_run = args.paid_motion
            refused = apply_reuse_options(coordinator, args)
            if refused:
                print(refused)
                return 1
            res = coordinator.run_cycle(args.topic_id, auto_approve=True, dry_run=True)
        except Exception:
            return 1
        print(json.dumps({k: res.get(k) for k in ("status", "master_video", "thumbnails")}, indent=2))
        print(run_outputs_line(res))
        return 0 if res.get("status") in ("published", "simulated") else 1

    if args.command == "backup":
        from src.backup import backup_run
        db = PipelineDatabase()
        output_dirs = []
        if args.run_id:
            target = OUTPUT_DIR / args.run_id
            if not target.is_dir():
                print(f"Run directory not found: {target}")
                return 1
            output_dirs.append(target)
        else:
            for d in sorted(OUTPUT_DIR.iterdir()):
                if d.is_dir() and list(d.glob("*_master.mp4")):
                    output_dirs.append(d)
        if not output_dirs:
            print("No completed runs found to backup.")
            return 0
        for d in output_dirs:
            res = backup_run(d, db_path=db.db_path)
            print(f"  {d.name}: {res['status']} ({res.get('copied_count', 0)} files -> {res.get('archive_path')})")
            if res["status"] in {"failed", "skipped"}:
                return 2
            if config.BACKUP_TRANSPORT == "onedrive-api":
                print("Full recovery snapshot queued; run scripts/backupctl.py sync to verify cloud upload.")
                break
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
