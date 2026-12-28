"""
src/slide_fix.py
================
✏️ Correct the slides: the words of an approved carousel that still waits, put right before it goes out (rc102).
Production, 28 December 2026: a fact check found wrong facts on the slides of three waiting carousels, and an approved
one could only be cancelled.

- The review you approved is never touched: not its text in the database, nor its carousel plan, nor its card. They bind
  the Reel too, so its booking, its files and its fingerprint stay as they are. A correction is a record of its own
  (setting KEY + the run) with a plan and a drawing in a folder of its own (carousel_lazy.CORRECTED).
- New words are fact-checked first, under the carousel's lock: a slot that begins meanwhile waits for the answer, and a
  refused text, or a stop, leaves everything as it was. Accepted, they are saved and the carousel is held in one
  transaction (`_hold`). A held carousel takes no slot, so another ready one can, and it says what it waits for.
- The slides are drawn in the background (`draw_new`), again after a restart (`resume`). They go out only after your own
  tap on ✅ Use the corrected slides, which names the very drawing you were shown (`_seal`). The caption, Facebook's
  copy, the alt texts and a later Facebook gallery then all come from the corrected words (`of_slides`).
- ↩️ Keep the old slides puts the booking back as it was.
- Never once its posting has begun or may have begun: the hold is a compare-and-set on a booking that waits.
- A correction belongs to the approval it corrects ("was"): an Undo ends it, and what you approve then is what posts.
- An older release reads the held booking as one held at its slot: it posts nothing by itself. One in use has its slides
  in its booking, as any drawn carousel has: it posts them, with the caption the review showed.
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import html
import json
import logging
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import carousel_lazy, slide_words

log = logging.getLogger(__name__)

KEY = "carousel-fix:"        # setting per run: {"n": the last number, "new": the one being decided, "used": in use}
WAIT = "slidewords"          # the bot's one typed input (awaiting_reply) while the page asks for words
WAIT_SECONDS = 1800
CAPTION = "carousel_caption"
CAPTION_MAX = 2200           # Instagram's
HELD = "correcting"          # a held booking's detail: {"n", "files", "detail"}: what it is put back to
WHY = "its corrected slides wait for you"
ROOM = 3900                  # characters of a page, within Telegram's 4,096
BUSY = "This carousel is being drawn or posted right now. Nothing was changed. Try again in a minute."
GONE = "This carousel does not wait any more, so its slides stay as they are. Nothing was changed."
MOVED = "The slides changed since you opened them. Nothing was used. Look at them again."
Rows = list[list[dict[str, str]]]


# ------------------------------------------------------------------ the record
def state(db: Any, run_id: str) -> dict[str, Any]:
    kept: dict[str, Any] = json.loads(db.get_setting(KEY + run_id) or "{}")
    return kept


def _was(db: Any, run: dict[str, Any]) -> str:
    payload, approval = run.get("script_payload") or {}, db.get_approval(run["run_id"]) or {}
    text = json.dumps([payload.get(slide_words.CARDS), payload.get(CAPTION), approval.get("revision")], sort_keys=True,
                      ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _of(db: Any, run: dict[str, Any], which: str) -> dict[str, Any] | None:
    if not run.get("run_id"):
        return None
    found = state(db, run["run_id"]).get(which)
    return found if found and found["was"] == _was(db, run) else None


def new(db: Any, run: dict[str, Any]) -> dict[str, Any] | None:
    """The correction you have not decided on yet."""
    return _of(db, run, "new")


def used(db: Any, run: dict[str, Any]) -> dict[str, Any] | None:
    """The correction you said is to post."""
    return _of(db, run, "used")


def words(payload: dict[str, Any], fix: dict[str, Any] | None) -> dict[str, Any]:
    """The run's text with the corrected slides and caption in it; the text as it is without a correction."""
    return {**payload, slide_words.CARDS: fix["cards"], CAPTION: fix["caption"]} if fix else payload


def _now(db: Any, run: dict[str, Any], post: dict[str, Any]) -> dict[str, Any]:
    """The text a new correction starts from: the open one while the carousel is held for it, else what would post."""
    return words(run["script_payload"], (new(db, run) if is_held(post) else None) or used(db, run))


def _home(run: dict[str, Any], fix: dict[str, Any]) -> Path:
    return Path(run["master_video_path"]).parent / f"{carousel_lazy.CORRECTED}{fix['n']}"


def source(db: Any, run: dict[str, Any]) -> tuple[Path | None, dict[str, Any]]:
    """What the carousel is drawn from now: (the folder of the correction in use, None for the approved plan; the
    words)."""
    fix = used(db, run)
    return (_home(run, fix) if fix else None), words(run.get("script_payload") or {}, fix)


def _digests(files: list[str] | list[Path]) -> list[str]:
    return [hashlib.sha256(Path(f).read_bytes()).hexdigest() for f in files if Path(f).is_file()]


def installed(db: Any, run: dict[str, Any], files: list[str]) -> None:
    """Records which slides stand where the publisher posts from, after a slot drew a correction in use again."""
    if used(db, run):
        kept = state(db, run["run_id"])
        kept["used"]["slides"] = _digests(files)
        db.set_setting(KEY + run["run_id"], json.dumps(kept))


def of_slides(db: Any, run: dict[str, Any], slides: list[str] | list[Path]) -> dict[str, Any] | None:
    """The correction in use when these are its slides (as drawn, or as installed), else None: the caption that goes out
    is always the one of the slides it stands under."""
    fix = used(db, run)
    if not fix or not slides:
        return None
    if Path(slides[0]).parent.parent.parent == _home(run, fix):
        return fix
    return fix if _digests(slides) == fix.get("slides") else None


def outdated(db: Any, run: dict[str, Any], files: list[str]) -> bool:
    """Whether a booking's slides are not those of the correction in use (an older release drew them again)."""
    return bool(files and used(db, run) and not of_slides(db, run, files))


# ------------------------------------------------------------------ its booking
def is_held(post: dict[str, Any]) -> bool:
    return post["kind"] == "carousel" and post["status"] == "failed" and bool((post.get("detail") or {}).get(HELD))


def waiting(db: Any, run_id: str) -> dict[str, Any] | None:
    """The carousel booking whose slides can be corrected: one that waits, or one held for a correction."""
    posts = [p for p in db.list_scheduled_posts(("waiting", "failed"), run_id=run_id) if p["kind"] == "carousel"
             and (p["status"] == "waiting" or is_held(p))]
    return max(posts, key=lambda p: p["id"]) if posts else None


def button(db: Any, run: dict[str, Any], post: dict[str, Any]) -> dict[str, str] | None:
    """The way to the correction on its episode's page, or None when its slides cannot be changed."""
    key = db.run_key(run["run_id"]) if run else ""
    if post["kind"] != "carousel" or _cannot(run):
        return None
    if is_held(post):
        return {"text": "👀 See the correction", "callback_data": f"v2.slides:{key}"}
    return ({"text": "✏️ Correct the slides", "callback_data": f"v2.slidetype:{key}"}
            if post["status"] == "waiting" else None)


def _cannot(run: dict[str, Any]) -> str:
    if not run.get("master_video_path"):
        return "That episode has no files here."
    if not carousel_lazy.planned(Path(run["master_video_path"]).parent):
        return "An older version of the bot drew these slides once, so their words cannot be changed."
    return ""


@contextlib.contextmanager
def _locked(db: Any, run_id: str, wait: float) -> Iterator[None]:
    from .publication_lock import publication_lock
    with publication_lock(db.db_path, "carousel:" + run_id, wait=wait):
        yield


def _hold(db: Any, post: dict[str, Any], run_id: str, kept: dict[str, Any]) -> bool:
    """Holds the booking for the correction in `kept` and saves that, together or not at all. False when the booking
    changed since it was read."""
    before = post["detail"][HELD] if is_held(post) else {"files": post["files"], "detail": post.get("detail") or {}}
    return bool(db.update_scheduled_post(
        post["id"], "failed", expect=post["status"], settings={KEY + run_id: json.dumps(kept)},
        detail={"held": True, "error": WHY, HELD: {**before, "n": kept["new"]["n"]}}))


def _put_back(db: Any, post: dict[str, Any], run_id: str, kept: dict[str, Any], files: list[str]) -> bool:
    return bool(db.update_scheduled_post(post["id"], "waiting", expect="failed", files=files,
                                         detail=post["detail"][HELD]["detail"],
                                         settings={KEY + run_id: json.dumps(kept)}))


def follow(db: Any, post: dict[str, Any]) -> bool:
    """A carousel booked again (its Reel's booking was cancelled, say) while its correction is not decided is held for
    it from the start: the words you wanted changed never go out in between."""
    run = db.get_run(post["run_id"]) or {}
    return bool(new(db, run) and _hold(db, post, post["run_id"], state(db, post["run_id"])))


# ------------------------------------------------------------------ new words
def correct(coordinator: Any, run_id: str, text: str) -> str:
    """The operator's new words, checked, saved and the carousel held for them. The answer in HTML; it starts with ✅
    only when that was done. Takes as long as a fact check: never on the thread that answers the chat."""
    if why := _cannot(coordinator.db.get_run(run_id) or {}):
        return f"❌ {why}"
    said = _under_lock(coordinator.db, run_id, 30, lambda: _correct(coordinator, run_id, text)) or f"❌ {BUSY}"
    if said.startswith("✅"):
        start_drawing(coordinator, run_id)
    return said


def _under_lock(db: Any, run_id: str, wait: float, act: Callable[[], str]) -> str | None:
    """`act()` under the carousel's lock, or None when that is not free within `wait` seconds."""
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(_locked(db, run_id, wait))
        except ValueError:
            return None
        return act()


def _correct(coordinator: Any, run_id: str, text: str) -> str:
    from . import edit_refusal
    from .operator_jobs import checkpoint
    db, run = coordinator.db, coordinator.db.get_run(run_id)
    post = waiting(db, run_id)
    if post is None:
        return f"❌ {GONE}"
    if broken := coordinator._approval_broken(run_id):
        return f"❌ Not changed: {html.escape(broken)}."
    approved = run["script_payload"]
    now = _now(db, run, post)
    typed = slide_words.typed(text)
    changes = {f: t for f, t in typed.items() if slide_words.is_slide(f) or f == CAPTION}
    if not changes:
        return ("❌ Nothing was changed: start each text with its label, such as “slide 4:”. Only the slides and the "
                "carousel caption can be changed now.")
    if why := slide_words.no_such_slide(now, changes):
        return why
    changes = coordinator._kept_lines(run_id, now, changes)
    changes = {f: t for f, t in changes.items() if t.split() != slide_words.value(now, f).split()}
    if not changes:
        return "❌ Nothing changed: the text you sent is the text it has."
    names = slide_words.named(changes)
    for f in changes:
        if why := edit_refusal.unreadable(typed[f]):
            return f"❌ Not changed: the new {slide_words.named([f])} cannot be used: {html.escape(why)}."
    if why := slide_words.does_not_fit(now, changes):
        return why
    after = slide_words.put(now, changes)
    fix: dict[str, Any] = {"was": _was(db, run), "cards": after[slide_words.CARDS], "caption": after.get(CAPTION),
                           "at": datetime.now(UTC).isoformat(), "status": "drawing", "why": ""}
    if fix["caption"] != approved.get(CAPTION):
        said, why = _posted_caption(db, run, after)
        if why:
            return f"❌ Not changed: {html.escape(why)}."
        fix.update(said)
    if db.get_active_progress() is not None:   # the checkers take one call at a time, and the run is using them
        return ("❌ Not checked: an episode is being made and uses the fact check. Nothing was changed. Send it again "
                "when it is finished.")
    checked = copy.deepcopy(after)
    if refused := coordinator._edit_refused(run_id, checked, approved, changes):
        return str(refused)
    fix["fact_review"] = checked.get("fact_review")   # the signed record of this check
    checkpoint()   # Cancel job, asked before anything is put in place, changes nothing
    kept = state(db, run_id)
    fix["n"] = kept["n"] = int(kept.get("n") or 0) + 1
    kept["new"] = fix
    home = _home(run, fix)
    carousel_lazy.open_home(home.parent, home, after)
    post = waiting(db, run_id)
    if post is None or not _hold(db, post, run_id, kept):   # cancelled while it was checked
        return f"❌ {GONE}"
    log.info("The slides of %s are corrected (%s); carousel %s is held until they are used.", run_id, names, post["id"])
    return f"✅ Fact-checked and saved: {html.escape(names)}."


def _posted_caption(db: Any, run: dict[str, Any], payload: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """({"copy", "short"}: the corrected caption as each platform's request carries it, made as the review card makes
    it; why it cannot go out)."""
    from . import publishable
    record = publishable.card_record(
        payload, db, run_dir=Path(run["master_video_path"]).parent, topic_id=run["topic_id"], posting="slot",
        master=run["master_video_path"], cover=run.get("thumbnail_cover_path") or None, run_id=run["run_id"])
    copies = {k: v for k, v in record["copy"].items() if k.startswith("carousel.")}
    if held := publishable.post_problems(copies, screen="booking"):
        why = held[0].removeprefix("Not posted: ").split(" Make a new version")[0].rstrip(".")
        return {}, why + (". Give it more than one sentence" if "word for word" in why else "")
    if (size := max(map(len, copies.values()), default=0)) > CAPTION_MAX:
        return {}, f"the new carousel caption is {size:,} characters, and {CAPTION_MAX:,} is the most"
    short = (record.get(publishable.SHORT_COPY) or {}).get("copy") or {}
    return {"copy": copies, "short": {k: v for k, v in short.items() if k in copies}}, ""


# ------------------------------------------------------------------ drawing them
def start_drawing(coordinator: Any, run_id: str) -> None:
    threading.Thread(target=draw_new, args=(coordinator, run_id), name="slide-fix", daemon=True).start()


def resume(coordinator: Any) -> None:
    """The posting pass: a drawing that a restart stopped is begun again. One that runs is left alone (its lock)."""
    db = coordinator.db
    try:
        for post in db.list_scheduled_posts(("failed",)):
            if is_held(post) and (new(db, db.get_run(post["run_id"]) or {}) or {}).get("status") == "drawing":
                start_drawing(coordinator, post["run_id"])
    except Exception:  # noqa: BLE001 - the posting pass goes on, and the next one asks again
        log.exception("The corrected slides that wait to be drawn could not be read.")


def draw_new(coordinator: Any, run_id: str) -> None:
    """Draws the corrected slides, one process at a time for a run, and says when they can be looked at. Words that were
    changed again meanwhile are drawn next."""
    from .publication_lock import exclusive
    db, done = coordinator.db, 0
    try:
        with exclusive(db.db_path, "slide-fix:" + run_id) as mine:
            while mine:
                run = db.get_run(run_id) or {}
                fix = new(db, run)
                if fix is None or fix["status"] != "drawing" or fix["n"] == done:
                    return
                done = fix["n"]
                _draw(coordinator, run, fix)
    except Exception:  # noqa: BLE001 - the end of a thread: the next posting pass, or its page, begins it again
        log.exception("The corrected slides of %s were not drawn.", run_id)


def _draw(coordinator: Any, run: dict[str, Any], fix: dict[str, Any]) -> None:
    from .run_cost import run_context, stage_context
    from .video_qa import QualityAuditor
    db, run_id, home = coordinator.db, run["run_id"], _home(run, fix)
    with run_context(run_id), stage_context("media"):
        record = carousel_lazy.draw(home.parent, words(run["script_payload"], fix), coordinator.multiformat_gen,
                                    QualityAuditor(), in_use=coordinator._photo_in_use(run_id), home=home)
    why = str(record.get("held") or "")
    if not why:   # what its slot would ask of them, asked now: the credits of its photos, its caption
        slides = [str(home / carousel_lazy.STAGE / "carousel" / s["name"]) for s in record["slides"]["carousel"]]
        try:
            coordinator._carousel_request(run_id, run["script_payload"], slides, fix)
        except Exception as e:  # noqa: BLE001 - whatever stops it here would stop it at its slot: said now
            log.warning("The corrected slides of %s would not post: %s", run_id, e)
            why = str(e) or type(e).__name__
    with _locked(db, run_id, 900):
        kept = state(db, run_id)
        if (kept.get("new") or {}).get("n") != fix["n"]:   # other words since, or the old slides were kept
            carousel_lazy.discard(home)
            return
        kept["new"].update(status="held" if why else "ready", why=why, seal="" if why else _seal(fix, record))
        db.set_setting(KEY + run_id, json.dumps(kept))
    _tell(coordinator, run_id, why)


def _seal(fix: dict[str, Any], record: dict[str, Any]) -> str:
    """What your tap approves: these words and these very pictures, on both platforms."""
    text = json.dumps([fix["n"], fix["cards"], fix["caption"], record.get("slides")], sort_keys=True,
                      ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _tell(coordinator: Any, run_id: str, why: str) -> None:
    from main import _notice
    db = coordinator.db
    name = html.escape(db.run_name(run_id))
    _notice(coordinator, (f"✏️ <b>{name}: the corrected slides would not post</b>\n\n{html.escape(why[:600])}\n\n"
                          "The carousel stays held. Change the words, draw them again, or keep the old slides."
                          if why else
                          f"✏️ <b>{name}: the corrected slides are ready</b>\n\nLook at them, then use them. Until then "
                          "this carousel does not post."),
            section="needs", key=f"slide-fix:{run_id}", run=run_id, replace=True,
            buttons=[[{"text": "👀 See the correction", "callback_data": f"v2.slides:{db.run_key(run_id)}"}]])


# ------------------------------------------------------------------ your decision
def _decide(coordinator: Any, run_id: str, act: Callable[[dict[str, Any], dict[str, Any], dict[str, Any]], str]) -> str:
    """`act(run, booking, state)` under the carousel's lock, which it waits for only a moment: this is the chat's
    thread."""
    db = coordinator.db

    def decide() -> str:
        run, post = db.get_run(run_id) or {}, waiting(db, run_id)
        if post is None or not is_held(post) or new(db, run) is None:
            return f"✋ {GONE}"
        return act(run, post, state(db, run_id))
    said = _under_lock(db, run_id, 2, decide)
    if said is None:
        return f"✋ {BUSY}"
    if not said.startswith("✋"):
        from . import notifications
        notifications.close_key(db, f"slide-fix:{run_id}")
    return said


def use(coordinator: Any, run_id: str, seal: str) -> str:
    """✅ Use the corrected slides: your approval of the drawing `seal` names. They are put where the publisher posts
    from, and the carousel waits for its slot again."""
    db = coordinator.db

    def act(run: dict[str, Any], post: dict[str, Any], kept: dict[str, Any]) -> str:
        from . import operator_copy
        from .posting_view import carousel_elsewhere
        fix, home = kept["new"], _home(run, kept["new"])
        record = carousel_lazy.load(home) or {}
        if fix["status"] != "ready" or fix["seal"] != seal or _seal(fix, record) != seal:
            return f"✋ {MOVED}"
        if other := carousel_elsewhere(db, post):
            return f"✋ This carousel {other}. Nothing was changed."
        if broken := coordinator._approval_broken(run_id):
            return f"✋ Not used: {html.escape(broken)}."
        try:
            files = carousel_lazy.install(home.parent, record, home)
        except (carousel_lazy.CarouselHeld, OSError) as e:
            return f"✋ Not used: {html.escape(str(e))}. Nothing was changed."
        kept.update(new=None, used={**fix, "used_at": datetime.now(UTC).isoformat(), "slides": _digests(files)})
        if not _put_back(db, post, run_id, kept, files):
            return f"✋ {GONE}"
        operator_copy.edited(db, run_id, _changed(run["script_payload"], fix))   # a new version keeps them too
        log.info("The corrected slides of %s are used in carousel %s.", run_id, post["id"])
        return "✅ <b>The corrected slides are used.</b> " + _next(coordinator, post["id"])
    return _decide(coordinator, run_id, act)


def keep_old(coordinator: Any, run_id: str) -> str:
    """↩️ Keep the old slides: the correction goes, and the booking is as it was before it."""
    db = coordinator.db

    def act(run: dict[str, Any], post: dict[str, Any], kept: dict[str, Any]) -> str:
        home = _home(run, kept["new"])
        kept["new"] = None
        if not _put_back(db, post, run_id, kept, post["detail"][HELD]["files"]):
            return f"✋ {GONE}"
        carousel_lazy.discard(home)
        return "↩️ <b>The slides stay as they were.</b> " + _next(coordinator, post["id"])
    return _decide(coordinator, run_id, act)


def cancel(coordinator: Any, run_id: str) -> str:
    """⏹ Cancel carousel while it is held for a correction: that ends with it. "" when it was done."""
    db = coordinator.db

    def act(run: dict[str, Any], post: dict[str, Any], kept: dict[str, Any]) -> str:
        home = _home(run, kept["new"])
        kept["new"] = None
        if not db.update_scheduled_post(post["id"], "cancelled", expect="failed", settings={
                KEY + run_id: json.dumps(kept)}, detail={"reason": "cancelled by the operator"}):
            return f"✋ {GONE}"
        carousel_lazy.discard(home)
        return ""
    return _decide(coordinator, run_id, act)


def draw_again(coordinator: Any, run_id: str) -> str:
    """🔁 Draw again: slides that would not post, drawn afresh. "" when that has begun."""
    def act(run: dict[str, Any], post: dict[str, Any], kept: dict[str, Any]) -> str:
        if kept["new"]["status"] == "held":
            carousel_lazy.discard(_home(run, kept["new"]))
            kept["new"].update(status="drawing", why="")
            coordinator.db.set_setting(KEY + run_id, json.dumps(kept))
        return ""
    return _decide(coordinator, run_id, act)


def expire(coordinator: Any, post: dict[str, Any], now: datetime, ended: datetime) -> None:
    """No carousel slot is left for one that waits for your answer: it expires, and says so."""
    from main import _notice
    from .post_schedule import fmt
    db, run_id = coordinator.db, post["run_id"]
    if not db.update_scheduled_post(post["id"], "expired", expect="failed", detail={
            "reason": "its corrected slides were not used before its last slot", "window_end": ended.isoformat(),
            "expired_at": now.isoformat()}):
        return
    log.info("Carousel %s of %s expired: its corrected slides were not used in time.", post["id"], run_id)
    _notice(coordinator, f"✏️ <b>{html.escape(db.run_name(run_id))}: its carousel does not post</b>\n\nIts corrected "
                         f"slides were not used before its last slot (until {html.escape(fmt(ended))}). Nothing was "
                         "posted, and its Reel is not affected.",
            section="info", key=f"slide-fix:{run_id}", run=run_id, replace=True)


def _next(coordinator: Any, post_id: int) -> str:
    """When it goes out now, as Posting says it."""
    from .posting_view import AFTER_REEL, carousel_receipt, carousel_slot_words
    slot, why = carousel_receipt(coordinator.db, post_id, may_post=coordinator._may_post)
    return "It " + html.escape(f"posts {carousel_slot_words(coordinator.db, slot)}" if slot else
                               f"is {why}" if why else f"posts {AFTER_REEL}") + "."


def _changed(payload: dict[str, Any], fix: dict[str, Any]) -> dict[str, str]:
    """{field: its corrected words} of all that differs from the approved text."""
    after = words(payload, fix)
    names = [slide_words.key_of(label) for label, _ in slide_words.fields(after)] + [CAPTION]
    return {f: text for f in names if (text := slide_words.value(after, f)) != slide_words.value(payload, f)}


# ------------------------------------------------------------------ the pages
def _head(db: Any, run_id: str, lead: str) -> str:
    return (f"{lead}\n\n" if lead else "") + f"✏️ <b>Correct the slides</b>\n{html.escape(db.run_name(run_id))}\n\n"


def _own(text: str) -> str:
    """A caption's own words: its hashtags and credit lines are kept for you."""
    from .credits import is_attribution_line, is_hashtag_line
    return "\n".join(ln for ln in text.splitlines() if not is_attribution_line(ln) and not is_hashtag_line(ln)).strip()


def ask(db: Any, run_id: str, now: datetime, lead: str = "") -> tuple[str, Rows]:
    """The page that asks for the new words: the operator's next message is they, for half an hour."""
    from .own_time import _review_waits
    run, head, key = db.get_run(run_id) or {}, _head(db, run_id, lead), db.run_key(run_id)
    back = [[{"text": "🗓 Episode", "callback_data": f"cpost:{key}"}]]
    post = waiting(db, run_id)
    if post is None or (why := _cannot(run)):
        return head + (why if post else GONE), back
    if _review_waits(db, now):
        return head + "The open review waits for your text. Finish it first, then come back.", back
    db.set_setting("awaiting_reply", json.dumps([WAIT, now.timestamp() + WAIT_SECONDS, key]))
    payload = _now(db, run, post)
    rows, caption = slide_words.fields(payload), _own(str(payload.get(CAPTION) or ""))
    body = ("Send the new text as a message, with its label, such as “slide 4:”. Send only what changes. Below is the "
            "text as it is now, to copy.\n\n"
            "• The facts are checked again.\n• The slides are drawn again, and you look at them.\n"
            "• Until you use them, this carousel does not post. Its Reel is not touched.\n\n")
    block = slide_words.template([*rows, ("carousel caption", caption)] if caption else rows)
    if len(head) + len(body) + len(block) > ROOM:
        block = (slide_words.template(rows)
                 + "\nThe carousel caption is too long to show here. Its label is “carousel caption:”.")
    return head + body + block, back


def page(coordinator: Any, db: Any, run_id: str, lead: str = "") -> tuple[str, Rows]:
    """The correction as it stands: the old and the new wording, and what you can do. Without one: its episode."""
    from .posting_view import posting_episode
    run, key, post = db.get_run(run_id) or {}, db.run_key(run_id), waiting(db, run_id)
    fix = new(db, run)
    if fix is None or post is None or not is_held(post):
        text, rows = posting_episode(db, run_id)
        return (f"{lead}\n\n" if lead else "") + text, rows
    says = {"drawing": "⏳ The new slides are being drawn. It takes about 8 minutes, and a message says when they are "
                       "ready.",
            "ready": "✅ The new slides are drawn. Look at them, then use them.",
            "held": f"⛔ The new slides would not post: {html.escape(fix['why'][:400])}"}[fix["status"]]
    tail = ("\n\nUntil you use them, this carousel does not post, and another one can take its time. Its Reel is not "
            "touched.")
    text = _head(db, run_id, lead) + says
    changed = _changed(run["script_payload"], fix)
    new_size = sum(len(html.escape(t)) + 60 for t in changed.values())   # always whole: they are what you approve
    room = max(60, (ROOM - len(text) - len(tail) - new_size) // max(1, len(changed)))
    text += "".join(_pair(f, slide_words.value(run["script_payload"], f), t, room) for f, t in changed.items())
    rows: Rows = []
    if fix["status"] == "ready":
        rows.append([{"text": "🖼 See the new slides", "callback_data": f"v2.slidedeck:{key}"}])
    elif fix["status"] == "held":
        rows.append([{"text": "🔁 Draw again", "callback_data": f"v2.slidedraw:{key}"}])
    elif coordinator is not None:
        start_drawing(coordinator, run_id)   # one that a restart stopped; one that runs is left alone
    rows += [[{"text": "✏️ Change the words", "callback_data": f"v2.slidetype:{key}"}],
             [{"text": "↩️ Keep the old slides", "callback_data": f"v2.slidekeep:{key}"}]]
    return text + tail, rows


def _pair(field: str, old: str, now: str, room: int) -> str:
    """A field's old and new words."""
    if field == CAPTION:
        old, now = _own(old), _own(now)
    if len(old) > room:
        old = old[:room].rsplit(" ", 1)[0] + "…"
    label = slide_words.named([field])
    return f"\n\n<b>{label[:1].upper() + label[1:]}</b>\nOld: <s>{html.escape(old)}</s>\nNew: {html.escape(now)}"


def deck(db: Any, run_id: str, wanted: str, send_photo: Any) -> tuple[str, Rows] | str:
    """The new slides, drawn: both copies on one sheet, then each slide with its alt texts, with ✅ Use the corrected
    slides under each."""
    from .control import pager
    run, key = db.get_run(run_id) or {}, db.run_key(run_id)
    fix = new(db, run)
    if fix is None or fix["status"] != "ready":
        return page(None, db, run_id)
    record = carousel_lazy.load(_home(run, fix)) or {}
    stage, copies = _home(run, fix) / carousel_lazy.STAGE, record.get("slides") or {}
    count = len(copies.get("carousel") or [])
    at = min(int(wanted), count) if wanted.isdigit() else 0
    name = html.escape(db.run_name(run_id))
    if at == 0:
        path = stage / carousel_lazy.SHEET
        text = (f"✏️ <b>The corrected slides</b> · {name}\n{count} slides: Instagram above, Facebook below. "
                "▶ shows each one.")
    else:
        path = stage / "carousel" / copies["carousel"][at - 1]["name"]
        alts = [(record.get("alts", {}).get(c) or [])[at - 1:at] for c in carousel_lazy.COPIES]
        ig, fb = (a[0] if a else "" for a in alts)
        text = (f"✏️ <b>Corrected slide {at} of {count}</b> · {name}\nAlt text (Instagram): {html.escape(ig or 'none')}"
                + (f"\nAlt text (Facebook): {html.escape(fb)}" if fb and fb != ig else ""))
    rows = [*pager(f"v2.slidedeck:{key}:", at, count + 1),
            [{"text": "✅ Use the corrected slides", "callback_data": f"v2.slideuse:{key}:{fix['seal']}"}],
            [{"text": "✏️ Old and new words", "callback_data": f"v2.slides:{key}"}]]
    if send_photo is not None and path.is_file() and send_photo(path, text, rows):
        return ""
    return "The new slides cannot be shown right now. Try again.", rows[-1:]


def answer(db: Any, command: str, args: str, coordinator: Any = None, send_photo: Any = None) -> tuple[str, Rows] | str:
    """The buttons of a correction, and its typed words (v2.slideset). Only those are slow: the bot runs them as a
    job."""
    from .posting_view import posting_episode
    ref, _, rest = args.strip().partition(":")
    run_id, now = db.resolve_run(ref), datetime.now(UTC)
    if command == "v2.slides":
        return page(coordinator, db, run_id)
    if command == "v2.slidetype":
        return ask(db, run_id, now)
    if command == "v2.slidedeck":
        return deck(db, run_id, rest, send_photo)
    if coordinator is None:
        return "That works while the bot is running.", [[{"text": "🗓 Episode", "callback_data": f"cpost:{ref}"}]]
    if command == "v2.slideset":
        said = correct(coordinator, run_id, rest)
        return page(coordinator, db, run_id, said) if said.startswith("✅") else ask(db, run_id, now, said)
    if command == "v2.slidedraw":
        return page(coordinator, db, run_id, draw_again(coordinator, run_id))
    said = use(coordinator, run_id, rest) if command == "v2.slideuse" else keep_old(coordinator, run_id)
    if said.startswith("✋"):
        return page(coordinator, db, run_id, said)
    text, rows = posting_episode(db, run_id)
    return f"{said}\n\n{text}", rows
