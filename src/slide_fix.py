"""
src/slide_fix.py
================
✏️ Correct the slides: the words of an approved carousel that still waits, put right before it goes out (rc102).
Production, 28 December 2026: a fact check found wrong facts on the slides of three waiting carousels, and an approved
one could only be cancelled.

- The review you approved is never touched: not its text in the database, nor its carousel plan, nor its card. They bind
  the Reel too, so its booking, its files and its fingerprint stay as they are. A correction is a record of its own
  (setting KEY + the run) with a plan and a drawing in a folder of its own (carousel_lazy.CORRECTED).
- Whoever sends new words says that the old ones are wrong. So the carousel is held first (`_stop`, before any check)
  and stays held whatever comes of the check: a refusal, an episode being made, a stop. It takes no slot, so another
  ready one can. Only ✅ Use the corrected slides or ↩️ Keep the old slides ends that. No lock is held during the check.
- Judged is what the carousel says (all its slides and its own caption), on the facts as they are now, and nothing of
  the episode that is out already. While only the writer's own provider has checked it (src/second_check.py), the
  slides cannot be used; the missing check is asked for by itself (`_second`).
- The slides are drawn in the background (`draw_new`), again after a restart (`resume`), also while posting is paused.
  They go out only after your own tap on ✅ Use the corrected slides, which names the very drawing you were shown
  (`_seal`). The caption, Facebook's copy, the alt texts and a later Facebook gallery then all come from the corrected
  words (`of_slides`).
- ↩️ Keep the old slides lets the carousel wait again, drawn from what you had approved: never from the files a stop or
  a full disk left where the publisher posts from.
- Never once its posting has begun or may have begun: the hold is a compare-and-set on a booking that waits.
- A correction belongs to the approval it corrects ("was"): an Undo ends it, and what you approve then is what posts.
- An older release reads the held booking as one held at its slot: it posts nothing of it and offers no way on, so it
  expires there. One in use has its slides in its booking, as any drawn carousel has: it posts them, with the caption
  the review showed.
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
# "new"'s status: open (no words accepted yet), drawing, second (drawn, its second check missing), ready, held
CHECKING = "slide-check:"    # + the run: the OS lock held while its new words are checked
WAIT = "slidewords"          # the bot's one typed input (awaiting_reply) while the page asks for words
WAIT_SECONDS = 1800
CAPTION = "carousel_caption"
CAPTION_MAX = 2200           # Instagram's
HELD = "correcting"          # a held booking's detail: {"n", "detail": what it is put back to}
WHY = "its corrected slides wait for you"
ROOM = 3900                  # characters of a page, within Telegram's 4,096
BUSY = "This carousel is being drawn or posted right now. Nothing was changed. Try again in a minute."
GONE = "This carousel does not wait any more, so its slides stay as they are. Nothing was changed."
STOPPED = "⛔ This carousel is held: it does not post until you use corrected slides, or keep the old ones."
NOT_SAVED = "The carousel was changed while your words were checked, so they were not saved."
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


def _change(db: Any, run_id: str, n: int, **fields: Any) -> bool:
    """Writes these fields of the open correction `n`, in one transaction; False when another one is open, or none."""
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (KEY + run_id,)).fetchone()
        kept = json.loads(row["value"]) if row else {}
        if (kept.get("new") or {}).get("n") != n:
            return False
        kept["new"].update(fields)
        conn.execute("UPDATE settings SET value = ?, updated_at = ? WHERE key = ?",
                     (json.dumps(kept), datetime.now(UTC).isoformat(), KEY + run_id))
        return True


def words(payload: dict[str, Any], fix: dict[str, Any] | None) -> dict[str, Any]:
    """The run's text with the corrected slides and caption in it; the text as it is without a correction."""
    return {**payload, slide_words.CARDS: fix["cards"], CAPTION: fix["caption"]} if fix else payload


def _posts(db: Any, run: dict[str, Any]) -> dict[str, Any]:
    """The text that would post without the open correction."""
    return words(run["script_payload"], used(db, run))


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
        return ("An older version of the bot drew these slides once, so their words cannot be changed. Cancel carousel "
                "on its page stops it.")
    return ""


@contextlib.contextmanager
def _locked(db: Any, run_id: str, wait: float) -> Iterator[None]:
    from .publication_lock import publication_lock
    with publication_lock(db.db_path, "carousel:" + run_id, wait=wait):
        yield


def _hold(db: Any, post: dict[str, Any], run_id: str, kept: dict[str, Any]) -> bool:
    """Holds the booking for the correction in `kept` and saves that, together or not at all. False when the booking
    changed since it was read."""
    before = post["detail"][HELD] if is_held(post) else {"detail": post.get("detail") or {}}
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
    """The operator's new words: the carousel is held for them, then they are checked and saved. The answer in HTML; it
    starts with ✅ only when they were saved, and says that the carousel is held whenever it is. Takes as long as a fact
    check: never on the thread that answers the chat."""
    from .operator_jobs import JobCancelled
    from .publication_lock import exclusive
    db = coordinator.db
    run = db.get_run(run_id) or {}
    if why := _cannot(run):
        return f"❌ {why}"
    with exclusive(db.db_path, CHECKING + run_id) as mine:
        n = _stop(db, run)
        if n is None:
            return f"❌ {GONE}"
        if not mine:
            return f"❌ Your last words are still being checked. Send these again when that is done.\n\n{STOPPED}"
        try:
            said = _correct(coordinator, run, n, text)
        except JobCancelled:
            raise
        except Exception:  # noqa: BLE001 - its answer must say that the carousel is held
            log.exception("The new words for the slides of %s could not be checked.", run_id)
            said = "❌ Not changed: the check could not be finished. Send your words again."
        if not said.startswith("✅"):
            post = waiting(db, run_id)
            if post is None or not is_held(post):   # the old slides were kept, or it was cancelled, meanwhile
                return said
            if (new(db, run) or {}).get("status") == "open":
                _change(db, run_id, n, why=said, told=True)
            return f"{said}\n\n{STOPPED}"
    start_drawing(coordinator, run_id)
    return said


def _stop(db: Any, run: dict[str, Any]) -> int | None:
    """Holds the carousel before anything is checked: the number of the open correction, or None when it does not wait.
    A compare-and-set: a slot that has already chosen it draws in vain, and one that is sending it wins."""
    run_id = run["run_id"]
    for _ in range(3):   # its booking may be written between the read and the hold
        post = waiting(db, run_id)
        if post is None:
            return None
        if is_held(post) and (fix := new(db, run)):
            return int(fix["n"])
        now, kept = _posts(db, run), state(db, run_id)
        kept["n"] = int(kept.get("n") or 0) + 1
        kept["new"] = {"n": kept["n"], "was": _was(db, run), "cards": now[slide_words.CARDS],
                       "caption": now.get(CAPTION), "at": datetime.now(UTC).isoformat(), "status": "open", "why": "",
                       "told": False}
        if _hold(db, post, run_id, kept):
            log.info("Carousel %s of %s is held: new words were sent for its slides.", post["id"], run_id)
            return int(kept["n"])
    return None


def _correct(coordinator: Any, run: dict[str, Any], n: int, text: str) -> str:
    from . import edit_refusal
    from .operator_jobs import checkpoint
    from .trace_check import carousel_sentences
    db, run_id = coordinator.db, run["run_id"]
    if broken := coordinator._approval_broken(run_id):
        return f"❌ Not changed: {html.escape(broken)}."
    approved = run["script_payload"]
    now = words(approved, new(db, run))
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
                           "at": datetime.now(UTC).isoformat(), "status": "drawing", "why": "", "told": False}
    if fix["caption"] != approved.get(CAPTION):
        said, why = _posted_caption(db, run, after)
        if why:
            return f"❌ Not changed: {html.escape(why)}."
        fix.update(said)
    if db.get_active_progress() is not None:   # the checkers take one call at a time, and the run is using them
        return "❌ Not checked: an episode is being made and uses the fact check. Send your words again after it."
    checked = copy.deepcopy(after)
    if refused := coordinator._edit_refused(run_id, checked, approved, changes, only=carousel_sentences(checked)):
        return str(refused)
    fix["fact_review"] = checked.get("fact_review")   # the signed record of this check
    checkpoint()   # Cancel job, asked before anything is put in place, saves nothing
    kept = state(db, run_id)
    fix["n"] = kept["n"] = int(kept.get("n") or 0) + 1
    kept["new"] = fix
    home = _home(run, fix)
    carousel_lazy.open_home(home.parent, home, after)
    post = waiting(db, run_id)
    if (post is None or not is_held(post) or (new(db, run) or {}).get("n") != n
            or not _hold(db, post, run_id, kept)):   # the old slides were kept, or it was cancelled, meanwhile
        return f"❌ {NOT_SAVED}"
    log.info("The slides of %s are corrected (%s).", run_id, names)
    return f"✅ Fact-checked and saved: {html.escape(names)}."


def _under_lock(db: Any, run_id: str, wait: float, act: Callable[[], str]) -> str | None:
    """`act()` under the carousel's lock, or None when that is not free within `wait` seconds."""
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(_locked(db, run_id, wait))
        except ValueError:
            return None
        return act()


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
    """Every minute, also while posting is paused: a drawing, or a second check, that is still to be made is begun again
    (one that runs is left alone: its lock), and what a stop kept from being said is said."""
    from .publication_lock import exclusive
    db = coordinator.db
    try:
        for post in db.list_scheduled_posts(("failed",)):
            fix = new(db, db.get_run(post["run_id"]) or {}) if is_held(post) else None
            if fix is None:
                continue
            if fix["status"] in ("drawing", "second"):
                start_drawing(coordinator, post["run_id"])
            elif not fix["told"]:
                with exclusive(db.db_path, CHECKING + post["run_id"]) as free:   # else the check answers
                    fix = new(db, db.get_run(post["run_id"]) or {}) if free else None
                    if fix and not fix["told"] and fix["status"] not in ("drawing", "second"):
                        _tell(coordinator, post["run_id"], fix)
    except Exception:  # noqa: BLE001 - the next pass asks again
        log.exception("The corrected slides that wait could not be read.")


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
                if fix is None or fix["status"] not in ("drawing", "second") or fix["n"] == done:
                    return
                done = fix["n"]
                _draw(coordinator, run, fix)
    except Exception:  # noqa: BLE001 - the end of a thread: the next pass, or its page, begins it again
        log.exception("The corrected slides of %s were not drawn.", run_id)


def _draw(coordinator: Any, run: dict[str, Any], fix: dict[str, Any]) -> None:
    from .run_cost import run_context, stage_context
    from .video_qa import QualityAuditor
    db, run_id, home = coordinator.db, run["run_id"], _home(run, fix)
    payload, why = words(run["script_payload"], fix), ""
    if fix["status"] == "second" and carousel_lazy.ready(home.parent, payload, home):
        record = carousel_lazy.load(home) or {}
    else:
        with run_context(run_id), stage_context("media"):
            record = carousel_lazy.draw(home.parent, payload, coordinator.multiformat_gen, QualityAuditor(),
                                        in_use=coordinator._photo_in_use(run_id), home=home)
        why = str(record.get("held") or "") or _slot_would_refuse(coordinator, run, fix, record)
    status = "held" if why else "ready"
    if not why:
        with run_context(run_id), stage_context("media"):
            status, why = _second(db, run, fix)
    found = {"status": status, "why": why, "seal": _seal(fix, record) if status == "ready" else "",
             "words_only": status == "held" and not record.get("held")}   # drawing them again would change nothing
    if not _change(db, run_id, fix["n"], **found):   # other words since, or the old slides were kept
        carousel_lazy.discard(home)
    elif status != "second":
        _tell(coordinator, run_id, {**fix, **found})


def _slot_would_refuse(coordinator: Any, run: dict[str, Any], fix: dict[str, Any], record: dict[str, Any]) -> str:
    """What its slot would ask of the slides, asked now: the credits of their photos, their caption. "" when nothing."""
    folder = _home(run, fix) / carousel_lazy.STAGE / "carousel"
    try:
        coordinator._carousel_request(run["run_id"], run["script_payload"],
                                      [str(folder / s["name"]) for s in record["slides"]["carousel"]], fix)
    except Exception as e:  # noqa: BLE001 - whatever stops it here would stop it at its slot: said now
        log.warning("The corrected slides of %s would not post: %s", run["run_id"], e)
        return str(e) or type(e).__name__
    return ""


def _second(db: Any, run: dict[str, Any], fix: dict[str, Any]) -> tuple[str, str]:
    """("ready", "") when another provider than the writer's has checked these words too, or none has to; ("second",
    why) while that check is missing (asked for here, with its growing wait: src/second_check.py); ("held", why) when it
    said no. It is kept in the correction's own folder: the episode's own check is another."""
    from . import second_check
    from .trace_check import carousel_sentences
    home, payload = _home(run, fix), {**words(run["script_payload"], fix), "fact_review": fix.get("fact_review")}
    payload["topic_id"] = payload.get("topic_id") or run["topic_id"]
    got = second_check.state(payload, home)
    if got == second_check.MISSING:
        if db.get_active_progress() is not None:   # the checkers are left to the episode being made
            return "second", second_check.WAITS
        try:
            got = second_check.ask(db, f"{run['run_id']}:slides{fix['n']}", payload, home,
                                   only=carousel_sentences(payload))
        except second_check.StillMissing as e:
            return "second", str(e)
    if got == second_check.FAILED:
        return "held", f"the second fact check did not pass: {second_check.why_failed(home)}"
    return "ready", ""


def _seal(fix: dict[str, Any], record: dict[str, Any]) -> str:
    """What your tap approves: these words and these very pictures, on both platforms."""
    text = json.dumps([fix["n"], fix["cards"], fix["caption"], record.get("slides")], sort_keys=True,
                      ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _tell(coordinator: Any, run_id: str, fix: dict[str, Any]) -> None:
    """The message that rings once there is something for you to decide; marked as said only when it was sent."""
    from main import _notice
    db = coordinator.db
    head, said = {
        "ready": ("the corrected slides are ready",
                  "Look at them, then use them. Until then this carousel does not post."),
        "held": ("the corrected slides would not post", html.escape(str(fix["why"])[:600]) + "\n\nThe carousel stays "
                 "held. Change the words, or keep the old slides."),
        "open": ("your new words were not saved", "The bot stopped while it checked them. The carousel stays held. "
                 "Send them again, or keep the old slides."),
    }[fix["status"]]
    if _notice(coordinator, f"✏️ <b>{html.escape(db.run_name(run_id))}: {head}</b>\n\n{said}",
               section="needs", key=f"slide-fix:{run_id}", run=run_id, replace=True,
               buttons=[[{"text": "👀 See the correction", "callback_data": f"v2.slides:{db.run_key(run_id)}"}]]):
        _change(db, run_id, fix["n"], told=True)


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


def keep_old(coordinator: Any, run_id: str, n: str) -> str:
    """↩️ Keep the old slides: the correction `n`, the one the page showed, goes, and the carousel waits again. Its slot
    draws, or takes, what was approved before: files left where the publisher posts from are never sent."""
    db = coordinator.db

    def act(run: dict[str, Any], post: dict[str, Any], kept: dict[str, Any]) -> str:
        home = _home(run, kept["new"])
        if str(kept["new"]["n"]) != n:
            return "✋ That page is older than your last words, so nothing was changed. This is the correction now."
        kept["new"] = None
        if not _put_back(db, post, run_id, kept, []):
            return f"✋ {GONE}"
        carousel_lazy.uninstall(home.parent)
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
            _change(coordinator.db, run_id, kept["new"]["n"], status="drawing", why="", told=False)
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
    """{field: its corrected words} of all that differs from `payload`."""
    after = words(payload, fix)
    names = [slide_words.key_of(label) for label, _ in slide_words.fields(after)] + [CAPTION]
    return {f: text for f in names if (text := slide_words.value(after, f)) != slide_words.value(payload, f)}


# ------------------------------------------------------------------ the pages
def _head(db: Any, run_id: str, lead: str) -> str:
    return (f"{lead}\n\n" if lead else "") + f"✏️ <b>Correct the slides</b>\n{html.escape(db.run_name(run_id))}"


def _own(text: str) -> str:
    """A caption's own words: its hashtags and credit lines are kept for you."""
    from .credits import is_attribution_line, is_hashtag_line
    return "\n".join(ln for ln in text.splitlines() if not is_attribution_line(ln) and not is_hashtag_line(ln)).strip()


def _paged(blocks: list[str], at: int, prefix: str, rows: Rows) -> tuple[str, Rows]:
    """The blocks as pages of one message each, nothing cut, with the arrows between them."""
    from .control import pager
    pages = [""]
    for block in blocks:
        if pages[-1] and len(pages[-1]) + 2 + len(block) > ROOM:
            pages.append("")
        pages[-1] += ("\n\n" if pages[-1] else "") + block
    at = max(0, min(at, len(pages) - 1))
    count = f"\n\n<i>Page {at + 1} of {len(pages)}</i>" if len(pages) > 1 else ""
    return pages[at] + count, [*pager(prefix, at, len(pages)), *rows]


def _parts(text: str, room: int = 3000) -> list[str]:
    """A long text in parts that each fit a page as HTML, split between words, nothing left out."""
    parts = []
    while len(html.escape(text)) > room:
        size = room
        while len(html.escape(text[:size])) > room:
            size -= 100
        space = text.rfind(" ", size // 2, size)
        size = space + 1 if space > 0 else size
        parts.append(text[:size])
        text = text[size:]
    return [*parts, text]


def _templates(rows: list[tuple[str, str]]) -> list[str]:
    """The labelled texts to copy, in as few blocks as pages allow."""
    blocks: list[list[tuple[str, str]]] = [[]]
    for label, text in rows:
        for n, part in enumerate(_parts(text)):
            row = (f"{label} (goes on)" if n else label, part)
            if blocks[-1] and len(slide_words.template([*blocks[-1], row])) > ROOM - 300:
                blocks.append([])
            blocks[-1].append(row)
    return [slide_words.template(block) for block in blocks]


def _keep_button(key: Any, fix: dict[str, Any]) -> list[dict[str, str]]:
    return [{"text": "↩️ Keep the old slides", "callback_data": f"v2.slidekeep:{key}:{fix['n']}"}]


def ask(db: Any, run_id: str, now: datetime, lead: str = "", at: int = 0) -> tuple[str, Rows]:
    """The page that asks for the new words: the operator's next message is they, for half an hour."""
    from .own_time import _review_waits
    run, head, key = db.get_run(run_id) or {}, _head(db, run_id, lead), db.run_key(run_id)
    rows, post = [[{"text": "🗓 Episode", "callback_data": f"cpost:{key}"}]], waiting(db, run_id)
    if post is None or (why := _cannot(run)):
        return f"{head}\n\n{why if post else GONE}", rows
    fix = new(db, run) if is_held(post) else None
    if fix:
        rows = [_keep_button(key, fix), *rows]
        head += "" if STOPPED in lead else f"\n\n{STOPPED}"
    if _review_waits(db, now):
        return head + "\n\nThe open review waits for your text. Finish it first, then come back.", rows
    db.set_setting("awaiting_reply", json.dumps([WAIT, now.timestamp() + WAIT_SECONDS, key]))
    payload = words(run["script_payload"], fix or used(db, run))
    fields, caption = slide_words.fields(payload), _own(str(payload.get(CAPTION) or ""))
    body = ("Send the new text as a message, with its label, such as “slide 4:”. Send only what changes. Below is the "
            "text as it is now, to copy.\n\n"
            "• When you send it, this carousel is held: it does not post until you use the new slides, or keep the old "
            "ones.\n• The facts are checked again.\n• The slides are drawn again, and you look at them.\n"
            "• Its Reel is not touched.")
    return _paged([head, body, *_templates([*fields, ("carousel caption", caption)] if caption else fields)], at,
                  f"v2.slidetype:{key}:", rows)


def page(coordinator: Any, db: Any, run_id: str, lead: str = "", at: int = 0) -> tuple[str, Rows]:
    """The correction as it stands: the wording that would post and the new one, and what you can do. Without one: its
    episode."""
    from .posting_view import posting_episode
    run, key, post = db.get_run(run_id) or {}, db.run_key(run_id), waiting(db, run_id)
    fix = new(db, run)
    if fix is None or post is None or not is_held(post):
        text, rows = posting_episode(db, run_id)
        return (f"{lead}\n\n" if lead else "") + text, rows
    why = html.escape(str(fix["why"]))
    says = {"open": (fix["why"] + "\n\n" if fix["why"] else "") + "No new words are saved. Send them again.",
            "drawing": "⏳ The new slides are being drawn. It takes about 8 minutes, and a message says when they are "
                       "ready.",
            "second": f"⏳ The new slides are drawn, but {why}. It is asked for again by itself, and a message says "
                      "when they can be used.",
            "ready": "✅ The new slides are drawn. Look at them, then use them.",
            "held": f"⛔ The new slides would not post: {why}"}[fix["status"]]
    blocks, old = [_head(db, run_id, lead), says, STOPPED], _posts(db, run)
    for field, text in _changed(old, fix).items():
        blocks += _pair(field, slide_words.value(old, field), text)
    blocks.append("Another carousel can take its time. Its Reel is not touched.")
    rows = []
    if fix["status"] == "ready":
        rows.append([{"text": "🖼 See the new slides", "callback_data": f"v2.slidedeck:{key}"}])
    elif fix["status"] == "held" and not fix["words_only"]:
        rows.append([{"text": "🔁 Draw again", "callback_data": f"v2.slidedraw:{key}"}])
    elif fix["status"] in ("drawing", "second") and coordinator is not None:
        start_drawing(coordinator, run_id)   # one that a restart stopped; one that runs is left alone
    rows += [[{"text": "✏️ Change the words", "callback_data": f"v2.slidetype:{key}"}], _keep_button(key, fix)]
    return _paged(blocks, at, f"v2.slides:{key}:", rows)


def _pair(field: str, old: str, now: str) -> list[str]:
    """A field's old and new words, whole: in one block, or in several when they are long."""
    if field == CAPTION:
        old, now = _own(old), _own(now)
    label = slide_words.named([field])
    label = label[:1].upper() + label[1:]
    both = f"<b>{label}</b>\nOld: <s>{html.escape(old)}</s>\nNew: {html.escape(now)}"
    if len(both) <= 3000:
        return [both]
    return [f"<b>{label}, old</b>\n<s>{html.escape(t)}</s>" for t in _parts(old)] + [
        f"<b>{label}, new</b>\n{html.escape(t)}" for t in _parts(now)]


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
    run_id, now, at = db.resolve_run(ref), datetime.now(UTC), int(rest) if rest.isdigit() else 0
    if command == "v2.slides":
        return page(coordinator, db, run_id, at=at)
    if command == "v2.slidetype":
        return ask(db, run_id, now, at=at)
    if command == "v2.slidedeck":
        return deck(db, run_id, rest, send_photo)
    if coordinator is None:
        return "That works while the bot is running.", [[{"text": "🗓 Episode", "callback_data": f"cpost:{ref}"}]]
    if command == "v2.slideset":
        said = correct(coordinator, run_id, rest)
        return page(coordinator, db, run_id, said) if said.startswith("✅") else ask(db, run_id, now, said)
    if command == "v2.slidedraw":
        return page(coordinator, db, run_id, draw_again(coordinator, run_id))
    said = use(coordinator, run_id, rest) if command == "v2.slideuse" else keep_old(coordinator, run_id, rest)
    if said.startswith("✋"):
        return page(coordinator, db, run_id, said)
    text, rows = posting_episode(db, run_id)
    return f"{said}\n\n{text}", rows
