"""Whether a topic counts as queued (the intake gate, rc92): at least 9 usable, approved pictures and a fact sheet of
at least 6 proven facts. Any other topic waits, with its reason, and joins by itself once the reason is gone.

The answer is worked out each time from the picture record and the fact sheet on this host (no network, no model); no
status is stored, so a release before this one reads the same database and queue. Pictures are judged by
asset_pipeline.pool_readiness alone, the video's own rule. A sheet's age does not count: the run refreshes it.

Only selection, the nightly pass, the ideas count and the screens ask. A run asked for by name, a review, a booking, a
post, a retry and a documentary never do (tests/test_rc92_gate.py holds that)."""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from itertools import groupby
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

IN = "in"
FACTS, APPROVE, UNMEASURED = "facts", "approve", "unmeasured"
SHORT, RIGHTS, IDENTITY, UNREADABLE = "short", "rights", "identity", "unreadable"
DATED = "dated"
MISSED = "missed"   # approved, but what its whole question asks to see is in none of its pictures: never made by itself
KINDS = {DATED: "kept for their day", MISSED: "without the picture they ask about",
         FACTS: "facts not proven yet", APPROVE: "waiting for approval",
         UNMEASURED: "pictures not looked for yet",
         SHORT: "too few pictures", RIGHTS: "pictures held back for rights", IDENTITY: "subject page not confirmed",
         UNREADABLE: "picture record unreadable"}

LOW_QUEUE = 3   # at this many ready topics or fewer the queue is said to run empty (one episode is made a day)
LOW_QUEUE_OVER = 6   # and it is said until this many are ready: a count that goes 3, 4, 3 each day rings once
# A night looks for pictures for at most this many waiting topics, one after the other. Measured on development
# (2026-12-03): ten thin sets searched in one pass took 24 minutes, so four take about ten.
SEARCHES_PER_NIGHT = 4
REVIEWS_PER_NIGHT = 2   # and sets with unchecked pictures shown to the model, apart from the searches
SHEETS_PER_NIGHT = 1   # the free model quota falls through to the billed key: one more fact sheet a night, no more
# While fewer than FILL_UNTIL topics are ready (two Reels a day need a week of topics: cadence.TWO_FROM) a night does
# more, one after the other as before (docs/reviews/rc92-topics-2026-12-25). A sheet took 4 to 7 minutes and cost
# $0.025 to $0.05 at December's prices when the free quota was used up, a set's pictures 5 to 20 minutes.
FILL_UNTIL = 14
FILL_SEARCHES, FILL_REVIEWS, FILL_SHEETS = 8, 4, 5
SHEET_SECONDS = 10 * 60   # a waiting topic's sheet starts only if this fits before the daily run
ANNIVERSARY_DAYS = 30   # a topic whose own anniversary, or planned day, is this near is looked for first
SEARCH_AGAIN_DAYS = 30   # a complete search that left a topic short is not made again before


# rc97: while one page is drawn, each set's record is looked at once (a Queue page asked for its time 830 times)
ONE_LOOK: ContextVar[dict[str, tuple[str, float]] | None] = ContextVar("one_look_at_each_set", default=None)


@contextmanager
def one_look() -> Iterator[None]:
    """For the drawing of one page, after what the tap changed was written: never around a change."""
    token = ONE_LOOK.set({}) if ONE_LOOK.get() is None else None
    try:
        yield
    finally:
        if token is not None:
            ONE_LOOK.reset(token)


@dataclass(frozen=True)
class Intake:
    kind: str
    have: int = 0          # usable pictures, by the video's count
    need: int = 0
    why: str = ""          # "" for a topic in the queue
    authority: str = ""    # AUTHORITY or WIKIPEDIA_ONLY once its facts are proven: shown, never required
    pending: bool = False  # approved, with pictures no one looked at that could make it enough: a run asked for by name
    # looks at them first (rc104: none of them counts before, so the topic is not ready)
    failed: bool = False   # its facts were researched and did not suffice

    @property
    def ready(self) -> bool:
        return self.kind == IN

    @property
    def pictures_ready(self) -> bool:
        return self.kind in (IN, FACTS, DATED)


# ------------------------------------------------------------------ pictures

def last_picture_shortage(db, topic_id: str) -> str:
    """Show the last Reel's actual count, never use it as a requirement for a new cut.

    Read only the newest Reel for this topic. A later attempt supersedes an older
    failure even when both started in the same second. rc103 recorded the numbers
    in scene_planner.coverage_refusal, before any retry could replace the plan.
    """
    with db._conn() as conn:
        row = conn.execute(
            "SELECT status, error FROM runs WHERE topic_id=? AND content_format='reel' "
            "ORDER BY rowid DESC LIMIT 1", (topic_id,)
        ).fetchone()
    if not row or row[0] != "failed":
        return ""
    error = str(row[1] or "")
    if not error.startswith("MissingAssetsError: Reel photo coverage: "):
        return ""
    counts = re.search(r"\. The photo set is too thin \(([0-9]{1,4}) distinct photos for "
                       r"([0-9]{1,4}) photo beats\)", error.partition(" What to do:")[0])
    if not counts:
        return ""
    have, shots = map(int, counts.groups())
    if have >= shots:
        return ""
    return (f"The last Reel stopped with {have} distinct photos for {shots} shots. "
            "Check for more matching pictures before retrying.")


def _when(value: object) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value or ""))
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo is not None else None


SEARCH_COMPLETE = "pool_search_complete_at"   # in a set's credits.json: when a search last ran to its end ("": never)


OPEN_ONLY = "pool_search_open_only"   # in it too: a search ran to its end since share-alike photos are no longer used


def rule_search_due(credits: dict[str, Any]) -> bool:
    """Whether the set is short only because share-alike photos are no longer used, and was not looked for since: the
    month's rest does not hold it back, as the search before the rule counted them."""
    from .image_review import short_by_rule
    return not credits.get(OPEN_ONLY) and short_by_rule(credits.get("images") or [])


LONG_AGO = datetime(2026, 1, 1, tzinfo=UTC)   # before this project's first search: "searched, no one knows when"


def last_complete_search(credits: dict[str, Any]) -> datetime | None:
    """When the set's pictures were last looked for to the end, or None. A search cut short (a Wikimedia hold, no
    network, a timeout) is not one. A record from before the mark was kept counts its recorded search date, or its
    review (a set reviewed was fetched), so the first day does not search every topic again."""
    if SEARCH_COMPLETE in credits:
        at = _when(credits[SEARCH_COMPLETE])
        return max(at, LONG_AGO) if at else None   # (rc92's first build could write the year 1)
    if credits.get("fetch_held"):
        return None   # held before its search began
    if (at := _when(credits.get("pool_fetched_at"))) is not None:
        return at
    return LONG_AGO if credits.get("review_note") or credits.get("reviewed") is True else None


def _record(topic_id: str, assets_dir: Path | None) -> dict[str, Any]:
    from . import asset_pipeline
    from .credits import load_credits
    return load_credits(Path(assets_dir or asset_pipeline.ASSETS_DIR) / topic_id)


def pictures(topic_id: str, assets_dir: Path | None = None) -> Intake:
    """_pictures, or UNREADABLE when anything in it fails: one topic's damaged record never stops the choice of
    another."""
    try:
        return _pictures(topic_id, assets_dir)
    except Exception as e:  # noqa: BLE001 - as said above
        from .config import MIN_SCENE_IMAGES
        log.warning("The picture record of %s cannot be read: %s", topic_id, e)
        return Intake(UNREADABLE, 0, MIN_SCENE_IMAGES, "Its picture record cannot be read")


def _pictures(topic_id: str, assets_dir: Path | None) -> Intake:
    """The topic's pictures alone: `in` when the video could be made from them (approved, 9 usable, one of them clear
    enough to open it), else what they wait for. rc104: an approved set whose pictures nobody had looked at counted too;
    a set of twelve such pictures was ready (28 December 2026)."""
    from . import fitting
    from .asked_pictures import holding, missed
    from .asset_pipeline import pool_readiness
    from .image_review import needs_text, rights_held_text
    r = pool_readiness(topic_id, assets_dir)
    credits = _record(topic_id, assets_dir)

    def says(kind: str, why: str) -> Intake:
        return Intake(kind, r["usable"], r["need"], why)
    needs = needs_text(r["usable"], r["need"])
    needs = needs[0].upper() + needs[1:]
    if r["ready"] or r["pending"]:
        if unseen := missed(credits):
            return says(MISSED, unseen[0].upper() + unseen[1:])
        if not r["ready"]:
            return replace(says(APPROVE, f"{r['unchecked_usable']} of its pictures were not looked at yet"),
                           pending=True)
        if fitting.unopened(credits.get("images") or []):
            return says(SHORT, fitting.UNOPENED)
        return says(IN, "")
    if r["usable"] >= r["need"] and (unseen := holding(credits)) and not r["unchecked_usable"]:
        return says(SHORT, unseen[0].upper() + unseen[1:])
    if r["usable"] >= r["need"]:
        return says(APPROVE, "Enough pictures: waiting for approval")
    if credits.get("fetch_held"):
        return says(IDENTITY, "Its subject page is not confirmed: set it in Pictures")
    if not r["rights_short"] and r["usable"] + r["unchecked_usable"] >= r["need"]:
        return says(APPROVE, "Its pictures are not checked yet")
    if r["rights_short"]:
        needs += "; " + rights_held_text(r["rights_held"])
    if last_complete_search(credits) is None:   # it may hold pictures all the same: an upload, a search cut short
        return says(UNMEASURED, needs if credits["images"] else "Pictures not looked for yet")
    if r["rights_short"]:
        return says(RIGHTS, needs)
    return says(SHORT, needs)


def release_hold(topic_id: str, assets_dir: Path | None = None) -> None:
    """A topic's subject page was set: its picture search is no longer held for one, and has not been made for this
    page yet, so the next nightly check or run makes it. Its record is left as
    it is when it cannot be written; Fetch then clears the hold."""
    from . import asset_pipeline
    from .asked_pictures import LOOKED
    from .asset_pipeline import LISTED_AT
    from .credits import PHOTO_RECORD_ERRORS, PoolBusy, load_credits, pool_lock, save_credits
    folder = Path(assets_dir or asset_pipeline.ASSETS_DIR) / topic_id
    try:
        if not {"fetch_held", "pool_fetched_at", SEARCH_COMPLETE, LISTED_AT} & set(_record(topic_id, assets_dir)):
            return
        with pool_lock(folder, wait=5):
            credits = load_credits(folder, include_missing=True)
            credits.pop("fetch_held", None)
            credits.pop("pool_fetch_added", None)
            credits.pop(LISTED_AT, None)   # another page, another category
            credits.pop(LOOKED, None)
            credits[SEARCH_COMPLETE] = ""
            save_credits(folder, credits)
    except (PoolBusy, *PHOTO_RECORD_ERRORS) as e:
        log.warning("The held picture search of %s was not released: %s", topic_id, e)


# ------------------------------------------------------------------ facts

FACTS_NEEDED = "at least 6 proven facts"   # fact_sheet.MIN_VERIFIED_FACTS, in the screens' words
AUTHORITY, WIKIPEDIA_ONLY = "Backed by an authority", "Wikipedia only"


def sheet_on_file(topic: dict[str, Any]) -> dict[str, Any] | None:
    """The topic's fact sheet as it stands on this host, whatever its age or the rules it was built under (every fact
    in it was kept with its quote), with the facts about something else left out. None: no sheet, an unreadable
    one, or one of another version of the topic's record."""
    from . import fact_sheet, topic_subject
    from .script_library import SHEET_FILE, entry_dir
    try:
        path = fact_sheet.current_path(topic["id"])
        if not path.is_file():   # the release's own research, copied when the topic is first made (fact_sheet.load)
            path = entry_dir(topic["id"]) / SHEET_FILE
        if not path.is_file():
            return None
        sheet = json.loads(path.read_text(encoding="utf-8"))
        return None if fact_sheet.outdated(sheet, topic) else topic_subject.left_in(sheet, topic)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
        log.warning("The fact sheet of %s cannot be read: %s", topic.get("id"), e)
        return None


def authority(sheet: dict[str, Any]) -> str:
    """AUTHORITY when the sheet rests on a tier-1 site (an official or heritage body, a university, a peer-reviewed
    journal, a major reference work) or on two independent tier 1-2 sites, else WIKIPEDIA_ONLY. Pages reached through
    Wikipedia's own links never count."""
    from .fact_sheet import FETCH_WIKIPEDIA_CITED, corroborating_sites, quote_tier
    evidence = [e for f in sheet.get("facts") or [] for e in f.get("evidence") or [] if e.get("url")]
    first = any(quote_tier(e) == 1 and e.get("fetch") != FETCH_WIKIPEDIA_CITED for e in evidence)
    return AUTHORITY if first or len(corroborating_sites(evidence)) >= 2 else WIKIPEDIA_ONLY


def state(topic: dict[str, Any], assets_dir: Path | None = None, seen: Intake | None = None) -> Intake:
    """Whether `topic` is in the queue, or what it waits for: a topic planned for a day is ready and kept for it until
    the day is near (anniversaries.kept_for). `seen`: its pictures(), when already known (the screens' kept count).
    Never raises."""
    from . import fact_sheet, topic_subject
    from .anniversaries import MONTHS, kept_for
    seen = seen or pictures(topic["id"], assets_dir)
    if not seen.ready:
        return seen
    try:
        sheet = sheet_on_file(topic)
        if sheet and len(sheet.get("facts") or []) >= fact_sheet.MIN_VERIFIED_FACTS and not topic_subject.off_subject(
                sheet, topic, fact_sheet.MIN_VERIFIED_FACTS):
            if (day := kept_for(topic)) is not None:
                return replace(seen, kind=DATED, authority=authority(sheet),
                               why=f"Ready: kept for {day.day} {MONTHS[day.month - 1]} ({topic['season']['why']})")
            return replace(seen, authority=authority(sheet))
        if fact_sheet.rebuild_refused_recently(topic["id"]):
            return replace(seen, kind=FACTS, failed=True,
                           why=f"Pictures ready: research found too few, it needs {FACTS_NEEDED}")
    except Exception as e:  # noqa: BLE001 - as an unreadable sheet: its facts are not proven
        log.warning("The facts of %s could not be judged: %s", topic.get("id"), e)
    return replace(seen, kind=FACTS, why=f"Pictures ready: needs {FACTS_NEEDED}")


# ------------------------------------------------------------------ choosing

_RANK = {IN: 1, FACTS: 2, APPROVE: 3, UNMEASURED: 4, SHORT: 5, RIGHTS: 6, IDENTITY: 7, UNREADABLE: 9, MISSED: 9.5,
         DATED: 10}


def in_order(topics: Sequence[dict[str, Any]], states: dict[str, Intake]) -> list[dict[str, Any]]:
    """The topics as the next episode is chosen from them, production's order kept inside each group (one whose run just
    stopped comes last until its next try, also when you had moved it to the front: "resting", db.ranked_topics): those
    you bumped; those in the queue; those whose pictures are ready and whose facts the run can research (one whose
    research failed after them: it costs one research, the topics below cost a picture search each); then the waiting
    ones, the most hopeful first; last those kept for a planned day that is not near (anniversaries.kept_for), whatever
    they wait for (the daily run takes none of these: for_today). Every topic stays in the list, so a day is never lost
    to the gate: with nothing in the queue the run looks for pictures as it did before the gate.
    rc104: inside each group but yours the categories take turns (src/variety.py), from the episodes made last on."""
    from . import variety
    from .anniversaries import kept_for, today
    day = today()

    def group(t: dict[str, Any]) -> float:
        s = states.get(t["id"])
        if t.get("resting"):
            return _RANK[DATED] + 1
        if (t.get("priority") or 0) > 0:
            return 0
        if kept_for(t, day):
            return _RANK[DATED]
        if s is None:   # not known: as a topic never looked at
            return _RANK[UNMEASURED]
        return 2.5 if s.failed else _RANK[s.kind]
    ordered = sorted(topics, key=group)
    said = list(next((t[variety.BEFORE] for t in ordered if t.get(variety.BEFORE)), ()))
    out: list[dict[str, Any]] = []
    for _, some in groupby(ordered, key=group):
        some = list(some)
        if not (group(some[0]) == 0 or some[0].get("resting") or kept_for(some[0], day)):   # yours, and not these
            some = variety.mix(some, said)
        out += some
        said += [variety.category(t) for t in some]
    return out


def for_today(topics: Sequence[dict[str, Any]], held_out: list[Any] | None = None) -> list[dict[str, Any]]:
    """The topics the daily run may take: all but those kept for a planned day that is not near. Each of those is added
    to `held_out` with its reason (db.ranked_topics' form), so a day with nothing else to make says why. A topic
    whose question asks to see what is in none of its pictures (MISSED) is not taken either, moved to the front or not:
    a run you start by name takes it. A topic
    planned for February was otherwise made in January, whenever only sensitive topics were left and the day before had
    one (docs/reviews/rc92-topics-2026-12-25)."""
    from .anniversaries import MONTHS, kept_for, today
    from .asked_pictures import missed
    now, out = today(), []
    for t in topics:
        try:
            unseen = missed(_record(t["id"], None))
        except Exception:  # noqa: BLE001 - a damaged record is the gate's to say (UNREADABLE)
            unseen = ""
        if unseen:
            if held_out is not None:
                held_out.append((t, unseen))
        elif (day := kept_for(t, now)) is None:
            out.append(t)
        elif held_out is not None:
            held_out.append((t, f"kept for {day.day} {MONTHS[day.month - 1]}"))
    return out


def states(topics: Sequence[dict[str, Any]], assets_dir: Path | None = None) -> dict[str, Intake]:
    return {t["id"]: state(t, assets_dir) for t in topics}


def choose(topics: Sequence[dict[str, Any]],
           assets_dir: Path | None = None) -> tuple[list[dict[str, Any]], dict[str, Intake]]:
    """(the topics in_order, their states). A fault of the gate never costs the day: it is logged, and production's own
    order comes back with no states."""
    try:
        known = states(topics, assets_dir)
        return in_order(topics, known), known
    except Exception as e:  # noqa: BLE001 - as said above
        log.exception("The intake gate failed (%s); production's own order is kept.", e)
        return list(topics), {}


def why_none(states_: dict[str, Intake]) -> str:
    """One sentence for a day with nothing to make: how many topics wait, and for what."""
    from collections import Counter
    counts = Counter(s.kind for s in states_.values() if not s.ready)
    if not counts:
        return ""
    n = sum(counts.values())
    return (f"{n} topic{' waits' if n == 1 else 's wait'} for pictures or proven facts ("
            + ", ".join(f"{c} {KINDS[k]}" for k, c in counts.most_common()) + ").")


# ------------------------------------------------------------------ the nightly pass

def _never(at: datetime | None) -> datetime:
    return at or LONG_AGO


YOU, SEARCH, LOOK = "you", "search", "look"


def next_step(seen: Intake, credits: dict[str, Any]) -> tuple[str, datetime | None]:
    """What brings the pictures of a waiting topic on: YOU, or a night that looks at the pictures it has (LOOK) or for
    others (SEARCH, from that time on). ("", None): its pictures are ready."""
    if seen.kind in (IDENTITY, UNREADABLE):
        return YOU, None
    if seen.kind == APPROVE:
        return (YOU if credits.get("reviewed_by") == "operator" and not seen.pending else LOOK), None
    if seen.kind in (UNMEASURED, SHORT, RIGHTS, MISSED):
        start = search_from(seen, credits)
        return (SEARCH, start) if start else (YOU, None)
    return "", None


def missed_search_from(credits: dict[str, Any]) -> datetime | None:
    """From when what a MISSED topic asks to see is looked for once more: the rest of a complete search after the last
    attempt, whole or not. None: it is no such topic."""
    from .asked_pictures import MISSED as SINCE, missed
    from .asset_pipeline import LISTED_AT, TRIED_AT
    if not missed(credits):
        return None
    last = [_when(credits.get(key)) for key in (SINCE, SEARCH_COMPLETE, "pool_fetched_at", LISTED_AT, TRIED_AT)]
    return max(_never(at) for at in last) + timedelta(days=SEARCH_AGAIN_DAYS)


def search_from(seen: Intake, credits: dict[str, Any]) -> datetime | None:
    """From when a night may look for the pictures of a waiting topic, or None: it waits for something else, or for
    you (a set you decided on). A complete search that left it short rests SEARCH_AGAIN_DAYS, except once for the
    share-alike rule (rule_search_due)."""
    from . import fitting
    from .image_review import short_by_rule
    if seen.kind == MISSED:
        return missed_search_from(credits)
    if seen.kind not in (UNMEASURED, SHORT, RIGHTS):
        return None
    if fitting.search_due(credits):   # rc104: enough until its pictures were judged by what they show
        return LONG_AGO
    if credits.get("reviewed_by") == "operator" and not (
            credits.get("reviewed") is True and short_by_rule(credits["images"])):
        return None
    done = last_complete_search(credits)
    return LONG_AGO if done is None or rule_search_due(credits) else done + timedelta(days=SEARCH_AGAIN_DAYS)


def due_for_search(topics: Sequence[dict[str, Any]], assets_dir: Path | None = None, now: datetime | None = None
                   ) -> list[dict[str, Any]]:
    """The waiting topics whose pictures may be looked for now, in the night's order: bumped, then an anniversary or
    a planned day within 30 days, the nearest first, then never looked for (those kept for a later day last), then
    the longest ago (an attempt cut short counts as one, so a topic whose search never ends does not take every
    night's place). Those never looked for go by their chance of success (rc94): the topics that are not sensitive
    first, then the most free photos measured in their category (`free_photos`). A topic left short by a complete
    search waits SEARCH_AGAIN_DAYS, except once for the share-alike rule (rule_search_due); one whose subject page
    is not confirmed, or whose set you decided on, waits for you. A set you approved that is short only by that rule
    is looked for as the others are (what you approved is not touched: asset_pipeline._ensure_pool).
    MISSED ones come last."""
    from .anniversaries import kept_for, near, today
    from .asset_pipeline import LISTED_AT, TRIED_AT
    now = now or datetime.now(UTC)
    day = today()
    rows = []
    for t in topics:
        seen = pictures(t["id"], assets_dir)
        if seen.kind not in (UNMEASURED, SHORT, RIGHTS, MISSED):
            continue
        try:
            credits = _record(t["id"], assets_dir)
        except Exception as e:  # noqa: BLE001 - its record changed since it was judged; the next night reads it again
            log.warning("The picture record of %s cannot be read: %s", t["id"], e)
            continue
        start = search_from(seen, credits)
        if start is None or start > now:
            continue
        done = last_complete_search(credits)
        soon = near(t, day, ANNIVERSARY_DAYS)
        rows.append(((seen.kind == MISSED, -(t.get("priority") or 0), ANNIVERSARY_DAYS + 1 if soon is None else soon,
                      soon is None and kept_for(t, day) is not None, done is not None or bool(credits["images"]),
                      max(_never(_when(credits.get(key))) for key in ("pool_fetched_at", LISTED_AT, TRIED_AT)),
                      bool(t.get("sensitivity")), -t.get("free_photos", 1)), t))   # not measured: it may have some
    return [t for _, t in sorted(rows, key=lambda row: row[0])]


RULE_TOLD = "share-alike-topics-told"   # when the one notice about the topics the rule emptied was sent


def say_rule(db: Any, notify: Any, topics: Sequence[dict[str, Any]], assets_dir: Path | None = None) -> list[str]:
    """Once after the install, quietly: which topics were ready and wait now because share-alike photos are no longer
    used. Returns their ids. Not sent: it is tried again the next night."""
    import html

    from . import notifications
    from .image_review import short_by_rule, usable_photos
    if db.get_setting(RULE_TOLD):
        return []
    dropped = []
    for t in topics:
        try:
            credits = _record(t["id"], assets_dir)
            if credits.get("reviewed") is True and short_by_rule(credits["images"]):
                dropped.append((t, len(usable_photos(credits["images"]))))
        except Exception as e:  # noqa: BLE001 - one damaged record never stops the notice
            log.warning("The picture record of %s cannot be read: %s", t["id"], e)
    if dropped:
        from .config import MIN_SCENE_IMAGES
        n = len(dropped)
        sent = notifications.say(
            notify, "🖼 <b>Fewer usable pictures</b>\n\nNew videos no longer use share-alike (CC BY-SA) photos. "
            + (f"{n} topics that were ready now wait" if n > 1 else "1 topic that was ready now waits")
            + f" (at least {MIN_SCENE_IMAGES} are needed):\n"
            + "\n".join(f"• {html.escape(str(t.get('title') or t['id']))}: has {have}" for t, have in dropped)
            + "\n\nThe nightly check looks for other pictures. What you approved stays as it is.",
            section="info", key="share-alike-topics", actions=[{"text": "📋 Queue", "callback_data": "qrefresh:"}])
        if sent is False:
            return []
    db.set_setting(RULE_TOLD, datetime.now(UTC).isoformat())
    return [t["id"] for t, _ in dropped]


def filling(ready: int) -> bool:
    """Whether so few topics are ready that the night does its larger share (FILL_*)."""
    return ready < FILL_UNTIL


def to_look_at(topics: Sequence[dict[str, Any]], assets_dir: Path | None = None
               ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(the waiting topics whose judged pictures are enough and only lack the review's word, those with pictures to
    judge). A set you decided on is only among the second, for pictures nobody looked at. Pictures an unfinished
    episode kept here are removed on the way."""
    from . import asset_pipeline as ap
    from . import fitting
    from .credits import pool_lock
    from .image_review import rating_due, remove_surplus
    folder = Path(assets_dir or ap.ASSETS_DIR)
    judged, unchecked = [], []
    for t in topics:
        seen = pictures(t["id"], assets_dir)
        if seen.kind in (IDENTITY, UNREADABLE):
            continue
        try:
            credits = _record(t["id"], assets_dir)
        except Exception as e:  # noqa: BLE001 - its record changed since it was judged; the next night reads it again
            log.warning("The picture record of %s cannot be read: %s", t["id"], e)
            continue
        if any(row.get("surplus") for row in credits.get("rejected_by_review") or []):
            try:   # those that an unfinished episode kept here
                with pool_lock(folder / t["id"], wait=0):
                    remove_surplus(t["id"], folder / t["id"])
            except (OSError, ValueError, RuntimeError) as e:
                log.info("The surplus pictures of %s stay for now: %s", t["id"], e)
        if fitting.due(credits.get("images") or []) or seen.pending:   # rc104: whoever approved the set
            unchecked.append(t)
        elif seen.kind == APPROVE and credits.get("reviewed_by") != "operator":
            (judged if seen.have >= seen.need else unchecked).append(t)
        elif rating_due(credits, folder / t["id"], t):   # never a set you decided on
            unchecked.append(t)
    return judged, unchecked


def look_for_pictures(topics: Sequence[dict[str, Any]], assets_dir: Path | None = None,
                      now: datetime | None = None, fill: bool = False,
                      paused: Callable[[], bool] | None = None) -> list[str]:
    """The nightly pass for waiting topics, in one line, never two at once: sets that only lack a review get it (no
    model is asked about a photo already judged, except once more after the rule changed (image_review.rating_due); at
    most REVIEWS_PER_NIGHT sets have ones to judge, others each night), then pictures are looked for
    (due_for_search) for at most SEARCHES_PER_NIGHT topics (`fill`: few topics are ready, so FILL_REVIEWS and
    FILL_SEARCHES); none starts
    while Wikimedia asks for a pause or when it could not end before the daily run; while its search is too busy only
    topics whose own categories can be listed (asset_pipeline.listing_due, rc94) are looked for. A set you decided on
    is left to you (but see due_for_search). One topic that fails is logged and the night goes on.
    Returns the ids of the topics worked on."""
    from . import asset_pipeline as ap
    from . import config
    from .image_review import review_pool
    folder = Path(assets_dir or ap.ASSETS_DIR)
    review_seconds = ap.TARGET_POOL * ap.REVIEW_SECONDS_PER_PHOTO
    search_seconds = config.PHOTO_POOL_FETCH_PASSES * (ap.FETCH_TIMEOUT + review_seconds)
    worked: list[str] = []
    reviews, searches = (FILL_REVIEWS, FILL_SEARCHES) if fill else (REVIEWS_PER_NIGHT, SEARCHES_PER_NIGHT)
    judged, unchecked = to_look_at(topics, assets_dir)
    if unchecked:   # sets whose review keeps failing take turns: none stands before the others every night
        turn = (now or datetime.now(UTC)).toordinal() * reviews % len(unchecked)
        unchecked = (unchecked[turn:] + unchecked[:turn])[:reviews]
        if not ap.documentary_step_fits(reviews * review_seconds, now):
            unchecked = []
    for t in judged + unchecked:
        if paused and paused():
            return worked
        try:
            log.info("Waiting topic %s: %s.", t["id"], review_pool(t, folder / t["id"], again=True)["status"])
            worked.append(t["id"])
        except Exception as e:  # noqa: BLE001 - one set's failure never ends the night
            log.warning("Waiting topic %s: its review failed: %s", t["id"], e)
    from . import commons_pause
    left, again = searches, 1   # of the MISSED topics one a night
    for t in due_for_search(topics, assets_dir, now):
        if (left <= 0 or (paused and paused()) or ap.rate_limit_hold()
                or not ap.documentary_step_fits(search_seconds, now)):
            break
        if ap.search_rests() or commons_pause.paused():
            break
        try:
            if pictures(t["id"], assets_dir).kind == MISSED:
                if not again:
                    continue
                again -= 1
            left -= 1
            worked.append(t["id"])
            ready = ap.ensure_pool(t, assets_dir, refresh=True)
        except Exception as e:  # noqa: BLE001 - one topic's failure never ends the night
            log.warning("Waiting topic %s: the search for its pictures failed: %s", t["id"], e)
            continue
        log.info("Waiting topic %s: %s.", t["id"],
                 "its pictures are ready" if ready else pictures(t["id"], assets_dir).why)
    return worked
