"""
src/review_panel.py
===================
The clean chat's review panel (UI-01e, design docs/design/telegram-clean-chat-2026-11-11.md §6.5, §6.5.1, §6.6;
mock-ups 9, 10 and 11): one video message for every review waiting, below the dashboard.

- **The pager.** The reviews waiting, soonest-closing window first; the caption's first line says where you are
  ("🎬 Review 1 of 3") and the pager row shows only the arrows that lead somewhere. Paging swaps the message's media
  with editMessageMedia from the video's file_id: the video is uploaded once, the first time it is shown, and never
  again. A review that arrives while another is shown only raises the count.
- **Tabs.** Summary (the verdict, with the decision rows), Script, Posts (what Approve posts, word for word: it
  replaces "In full"), Checks (the release gate, a blocking check first) and Pictures (each illustration beside its
  reference, then the carousel slides, one photo a page). Every face fits a 1,024-character caption;
  a longer text continues on the tab's own pages.
- **Decisions.** Approve is one tap (rc92), on a button that names the episode. The card stays on that episode: it
  says what was approved, when and where it goes out, a label that does nothing stands where Approve stood, and Undo
  stands under it until 15 minutes before the post (the info item "✅ Approved" carries the same Undo). The next review
  opens only when you tap Next. Approve counts only on a card that has stood still for APPROVE_STILL_SECONDS, and only
  with the number the bot gives out now (APPROVE_NUMBER): a tap from before a restart, or from a gap in which the bot
  heard nothing from Telegram, carries an older one and is only answered "Not approved yet". Telegram gives a tap no
  time of its own: the bot knows when it arrived, never when it was made.
  A version the release gate blocks names the blocking checks in its lede, lists
  them first among its notes (each marked ⛔) and shows "⛔ Why it's blocked" in Approve's place: it opens Checks,
  where the blocking checks lead with what the operator can do (rc-blockline). Reject and Regenerate open the
  reason step (improve.REASONS, "Other" shown as "In my words"), which is their confirmation; after a reason the
  face asks for a note for 2 minutes (90 s for a new version).
- **Typed input** is asked inside this panel (Edit text, In my words, the note): no message is sent, the operator's
  text is read and deleted. One input waits at a time (the bot's `awaiting_reply`); a /command still runs.
- **Endings.** A decision or a timeout takes a review out of the pager; with none left the panel is deleted.

Every value shown comes from the run's own records: its script payload, its release gate report, the copy Approve
posts (publishable.card_record, the QF-43 record the envelope must match) and the files under its folder.
"""
from __future__ import annotations

import contextlib
import functools
import html
import json
import logging
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from . import config, publishable
from .credits import sha256_file
from .hold_advice import REVIEW
from .review_evidence import ReviewEvidence

log = logging.getLogger(__name__)

SLOT = "review"
STATE = "review-panel"              # telegram_state namespace: each delivered review's record (files, file ids)
HANDLES = "review-media-handle"     # telegram_state namespace: a Telegram file handle -> its uploaded bytes' digest
JOURNAL = "review-edit-journal"     # telegram_state namespace: a panel edit in flight, by message ID (its controls are
                                    # suspended until Telegram's answer is known)
# The two lines over the caption that Full caption sends
CAPTION_HEAD = "📄 <b>Current caption</b>\nTap the text to copy it whole, edit it, then send it as a new message."
CAPTION_LIMIT = 1024 - 34           # Telegram's caption, after entities (F9), less the LIVE or TEST line (rc92)
ROOM = CAPTION_LIMIT - 10                         # what a face's text may use: a margin for the head line's digits
SENSITIVE_CHIP = "Sensitive topic · "   # topic_policy.sensitivity_note's chip (QF-73), in the topic's origin note
REASON_SECONDS = 300                # the reason step restores itself after this (design §6.5.1)
REJECT_NOTE_SECONDS = 120           # a note after a Reject's reason can be typed this long
INPUT_SECONDS = 600                 # Edit text and In my words wait this long (as today's /ask, 600 s)
INPUT = "rvin"                      # the review panel's name in the bot's one armed input (awaiting_reply)
TABS = {"sum": "Summary", "scr": "Script", "pst": "Posts", "chk": "Checks", "pic": "Pictures", "cov": "Covers"}
PICTURE_TABS = {"pic": "pictures", "cov": "covers"}   # the tabs drawn as photos: their record's list
FULL_CAPTION_KEY = "review-full-caption"   # the message Edit text's 📄 Full caption sent (D-10)
EDIT_FAILED = "❌ Not changed: the edit could not be finished. Try other words, or send it again in a minute."
EDIT_BUSY = "❌ Not changed: another edit of this episode is still being checked. Send yours again in a minute."
# A tab's way back (batch 2026-12-09): the open tab is named in the head line (U-05's intent); a "✓ <tab>" button
# beside Summary re-opened the same tab, so its tap changed nothing and read as broken
BACK_TO_SUMMARY = "← Summary"
REDRAW_KEY = "review-panel-redraw"   # set by a process that is not the renderer: the renderer draws the panel
APPROVE, UNDO, LABEL = "v2.ok", "v2.undo", "v2.off"   # rc92: Approve, its Undo, and the label that does nothing
REVIEW_ACTIONS = {APPROVE, UNDO, LABEL,
                  "rvp", "rvt", "rvi", "rvb", "rvr", "rvg", "rvk", "rvs", "rvn", "rvd", "rvu", "rve", "rvc",
                  "rvshow", "rvua", "rvx", "rvf"}
DECISION_CONTROLS = {APPROVE, UNDO, "rvr", "rvg", "rvk", "rvs", "rvn", "rvd", "rvu", "rve", "rvc", "rvf"}
COPY_LIMIT = 256                    # what Telegram's copy_text button holds (CopyTextButton.text: 1-256 characters)
APPROVE_STILL_SECONDS = 3.0         # Approve counts on a card that has stood still this long
OTHER_STILL_SECONDS = 1.0           # ... and an Undo, or a reason that decides, this long (the end of a double tap)
APPROVE_NUMBER = "review-approve-number"   # setting: the number an Approve must carry to count (renumber)
CHAT_MOVED = "review-chat-moved"    # setting: when a process of the bot last sent or deleted a message
APPROVED_CLOSE_SECONDS = 300        # an approved card leaves this long after its Undo ended, when no review waits
BOOKING_SECONDS = 600               # how long "its time is being booked" is said after the Undo window
NOT_YET_MOVED = ("☝️ Not approved yet: the screen had just changed when you tapped. "
                 "Tap Approve again if you meant it.")
NOT_YET_AWAY = ("☝️ Not approved yet: the bot was away between drawing this button and your tap. "
                "Tap Approve again if you meant it.")
NOT_YET_REFUSED = ("☝️ Not approved yet: Telegram refuses to redraw this card. Tap Resend for review in the "
                   "notifications, then Approve on the new card.")
JUST_MOVED = "Nothing was done: the card had just changed. Tap it again if you meant it."
CHANGED_REVIEW = "This review changed since this card was drawn, so nothing was done."
REASON_VERBS = {"rej": "Reject", "reg": "Regenerate"}   # a reason step's stamp -> the button that opens it again
NOTE_SHOWN = 160                    # a kept note's words on a face (the whole note is stored): rc86 A5
TITLE_ROOM = 160                    # a title longer than this is cut at a word on every face (UI-01g)
HOOK_FLOOR = 60                     # ... and a hook or a typed note is never cut below this to make a face fit
PREVIEW_SECONDS = 20 * 60           # a carousel preview still being drawn after this is given up (UI-01g)
BLOCKED_LABEL = "⛔ Why it's blocked"   # a blocked version's button in Approve's place: opens the blocking checks
NOTE_FLOOR = 60                     # a blocking note is cut to fit the Summary, never below this (rc-blockline)
MORE_ROOM = 52                      # the Summary's "…and N more (K blocking): Checks lists them all." line
OVERFLOW_ROOM = 40                  # ... and its "…and N more: Checks lists them all." when nothing blocks


# Where a blocking check's finding is, for what fixes it (rc-blockline): in the rendered picture or sound, which a new
# render replaces (Regenerate makes one, checked again), or in the post's words, which Edit text changes. A check in
# neither (rights, sources, credits) says its own remedy in its finding (hold_advice).
RENDER_CHECKS = {"visual_checks", "sync_drift", "loudness", "true_peak", "dimensions", "channels", "sample_rate",
                 "graphic_colour_vision", "caption_rate", "caption_fades"}
RENDER_PREFIXES = ("picture_", "audio_")
TEXT_CHECKS = {"caption_length"}
# A measurement check that fails is the checker failing ("… could not be checked: <error>"), not a fault found in the
# video (round 2, F4): a new render runs it again
MEASUREMENT_CHECKS = {"media_measurement", "picture_measurement", "audio_measurement"}
ONE_LINE = 100                      # a blocking finding's first line on Checks' page 1 when the whole list is longer


def blocked_options(stop) -> str:
    """What the operator can do about a blocked version, under Checks' blocking checks (rc-blockline, U-17): which of
    them a new render or an Edit text replaces, then the three decisions the review offers. Approve is not one."""
    from .release import plain_check

    def named(test) -> str:
        return ", ".join(dict.fromkeys(plain_check(c.get("name")) for c in stop if test(str(c.get("name") or ""))))
    measured = named(lambda n: n in MEASUREMENT_CHECKS)
    render = named(lambda n: n not in MEASUREMENT_CHECKS and (n in RENDER_CHECKS or n.startswith(RENDER_PREFIXES)))
    words = named(lambda n: n in TEXT_CHECKS)
    lines = ["<b>What you can do</b>"]
    if measured:
        lines.append(f"• {_e(measured)}: the check could not measure the video. Regenerate runs it again.")
    if render:
        lines.append(f"• {_e(render)}: in the video itself. Regenerate makes a new render, and it is checked again.")
    if words:
        lines.append(f"• {_e(words)}: in the post's words. Edit text changes them.")
    lines.append("• Edit text, Regenerate or Reject below. Approve stays off while a check blocks.")
    return "\n".join(lines)


def check_notes(checks) -> list[str]:
    """Each check's problems as the review reads them, "Plain name: problem" (D-12; hold_advice.REVIEW's advice). The
    Summary's notes, its blocking notes (rc-blockline) and Checks' Notes all match on these words."""
    from .release import check_problems, plain_check
    return [f"{plain_check(c['name'])}: {p}" for c in checks for p in check_problems(c, surface=REVIEW)]


def enabled() -> bool:
    return bool(getattr(config, "TELEGRAM_CLEAN_CHAT", False))


def has_delivery_manifest(record: dict[str, Any] | None) -> bool:
    return bool(isinstance(record, dict) and record.get("revision") is not None and record.get("fingerprint")
                and record.get("files") and record.get("video_hash"))


def _control_revision(view: dict[str, Any]) -> str:
    """The delivered cut, plus the particular question when a button answers a prompt."""
    revision = view.get("revision")
    if revision is None:
        return ""
    if view.get("face"):
        return f"{revision:x}.{view['face'][:3]}.{view.get('prompt', '')}"
    return f"{revision:x}"


def reason_labels() -> dict[str, str]:
    """improve.REASONS as the reason step shows them: "Other" is "In my words", which asks for your words (operator
    ruling, 2026-11-11). The codes are unchanged, so the ledger and the regenerated run read them as before."""
    from .improve import REASONS
    return {**REASONS, "other": "In my words"}


def _e(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def visible_len(text: str) -> int:
    """A caption's length as Telegram counts it: after its entities are parsed (tags gone, entities decoded), in
    UTF-16 code units."""
    from .notifications import plain
    return len(plain(text).encode("utf-16-le")) // 2


def _split_words(text: str, room: int) -> list[str]:
    """A plain text cut into pieces of at most `room` visible characters, at word boundaries (nothing is lost)."""
    words, out, cur = str(text or "").split(" "), [], ""
    for w in words:
        cand = (cur + " " + w) if cur else w
        if cur and len(cand) > room:
            out.append(cur)
            cur = w
        else:
            cur = cand
    if cur:
        out.append(cur)
    return out


def cut(text: Any, room: int) -> str:
    """A plain text within `room` visible characters: whole when it fits, else cut at a word with an ellipsis."""
    from .notifications import clip
    text = str(text if text is not None else "")
    limit = max(1, int(room))
    while visible_len(_e(text)) > room and limit > 0:
        text = clip(text, limit)
        limit -= max(1, visible_len(_e(text)) - room)
    return text


def fit_caption(caption: str) -> str:
    """The last guard of every face (UI-01g): a caption Telegram would refuse (more than 1,024 characters after
    entities) is cut with its tags closed. The faces fit by their own rules; this holds when a record is far longer
    than any real one."""
    if visible_len(caption) <= CAPTION_LIMIT:
        return caption
    from .telegram_bot import safe_html_truncate
    out, limit = caption, len(caption)
    while visible_len(out) > CAPTION_LIMIT and limit > 1:
        limit -= max(1, visible_len(out) - CAPTION_LIMIT)
        out = safe_html_truncate(caption, limit)
    return out


def paginate(blocks: list[str], room: int) -> list[str]:
    """HTML blocks packed into pages of at most `room` visible characters, in order; a block longer than a page
    is split at a line and then at a word (its tags are those of a plain line: no block that long carries any)."""
    pieces: list[str] = []
    for block in blocks:
        if visible_len(block) <= room:
            pieces.append(block)
            continue
        for line in block.split("\n"):
            if visible_len(line) <= room:
                pieces.append(line)
            else:
                from .notifications import plain
                pieces += [_e(p) for p in _split_words(plain(line), room)]
    pages, cur = [], ""
    for piece in pieces:
        cand = (cur + "\n" + piece) if cur else piece
        if cur and visible_len(cand) > room:
            pages.append(cur)
            cur = piece
        else:
            cur = cand
    if cur or not pages:
        pages.append(cur)
    return pages


# ------------------------------------------------------------------ the run's records
def _run_dir(db, run_id: str) -> Path | None:
    run = db.get_run(run_id) or {}
    return Path(run["master_video_path"]).parent if run.get("master_video_path") else None


def measured_length(release: dict[str, Any] | None) -> float | None:
    for c in (release or {}).get("checks") or []:
        if c.get("name") == "duration":
            m = re.search(r"Measured ([\d.]+)s", str(c.get("detail") or ""))
            if m:
                return float(m.group(1))
    return None


def side_by_side(images: list[Path], out: Path, height: int = 720) -> Path | None:
    """One picture of an illustration beside its reference(s), as the review albums showed them in turn."""
    try:
        from PIL import Image
        opened = []
        for p in images:
            with Image.open(p) as im:
                im = im.convert("RGB")
                w = max(1, round(im.width * height / max(1, im.height)))
                opened.append(im.resize((w, height)))
        gap = 16
        canvas = Image.new("RGB", (sum(i.width for i in opened) + gap * (len(opened) - 1), height), (18, 18, 18))
        x = 0
        for im in opened:
            canvas.paste(im, (x, 0))
            x += im.width + gap
        if canvas.width > 2560:   # a photo Telegram shows whole: width at most 2,560
            canvas = canvas.resize((2560, max(1, round(height * 2560 / canvas.width))))
        out.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(out, "JPEG", quality=85)
        return out
    except Exception as e:  # noqa: BLE001 - the illustration and its reference are then shown one after the other
        log.warning("Could not put the illustration beside its reference (%s): %s", out.name, e)
        return None


def covers_of(payload: dict[str, Any], run_dir: Path, cover: Path) -> list[dict[str, Any]]:
    """The Covers tab: the Reel's final cover and its profile-grid tile, the covers Approve posts (a documentary
    posts its 16:9 thumbnail, which its video shows: none). The dashboard's Covers screen shows the same two."""
    if payload.get("delivery_profile") == "deep_dive_16x9" or not cover.is_file():
        return []
    out = [{"path": str(cover), "caption": "Final cover · the Reel's cover"}]
    grid = run_dir / "thumbnail_profile_grid.jpg"
    if grid.is_file():
        out.append({"path": str(grid), "caption": "Profile-grid tile · how the Reel shows in the profile grid"})
    return out


def pictures_of(payload: dict[str, Any], run_dir: Path) -> list[dict[str, Any]]:
    """The Pictures tab, in order: each illustration beside its reference(s) (one picture; the narrated line, the
    reference's title and licence as its caption, from the run's picture_fit record), then the
    carousel slides Approve posts."""
    out: list[dict[str, Any]] = []
    for g in (payload.get("picture_fit") or {}).get("generated") or []:
        if not isinstance(g, dict):
            continue
        art = Path(str(g.get("path") or "")) if g.get("path") else run_dir / str(g.get("to") or "")
        if not art.is_file():
            continue
        refs = [r for r in g.get("references") or [] if isinstance(r, dict) and Path(str(r.get("path") or "")).is_file()]
        beat = str(g.get("beat"))
        pair = side_by_side([art] + [Path(str(r["path"])) for r in refs], run_dir / "review_pairs" / f"beat_{beat}.jpg") \
            if refs else None
        line = f"“{_e(str(g.get('line') or '')[:400])}”"
        if refs:
            said = "; ".join(f"{_e(str(r.get('title') or '')[:160])} ({_e(r.get('licence') or '?')})" for r in refs)
            caption = f"{line}\nBeat {_e(beat)} · illustration, then its reference: {said}"
        else:
            caption = f"{line}\nBeat {_e(beat)} · illustration · no reference: a kind of thing, drawn from the facts"
        if pair:
            out.append({"path": str(pair), "caption": caption})
        else:
            out.append({"path": str(art), "caption": caption})
            out += [{"path": str(r["path"]), "caption": f"Beat {_e(beat)} · reference: {_e(str(r.get('title') or '')[:160])} "
                                                        f"({_e(r.get('licence') or '?')})"} for r in refs]
    slides = sorted((run_dir / "carousel").glob("carousel_slide_*.jpg"))
    out += [{"path": str(p), "caption": f"Carousel slide {n} of {len(slides)} · posted on approval"} for n, p in enumerate(slides, 1)]
    return out


def video_photos(run_dir: Path) -> int | None:
    """How many photos the video shows: the distinct source pages of the photos its provenance ledger records
    (origin "source_media"; a graphic drawn over a photo counts that photo once, a drawn map or timeline none). None
    when the ledger cannot be read. The card's facts line says this, and the Pictures tab's button counts its own
    pages (pictures_of: illustrations, carousel slides): "2 pictures" on a video of 7 photos counted
    those (dev Derinkuyu, 2026-12-18). The operator's own photographs count too, each by its file (its
    sha256, else its name): they have no public page (their source is "Own work ...", image_upload), and every
    upload has the same title ("Operator-supplied image": review round 2, L-a counted 3 of them as 1)."""
    try:
        assets = json.loads((Path(run_dir) / "provenance.json").read_text(encoding="utf-8")).get("assets") or []
    except (OSError, ValueError, AttributeError):
        return None

    def photo(a: dict[str, Any]) -> str | None:
        source = str(a.get("source_url") or "").strip()
        if source.startswith("http"):
            return source
        if a.get("own_work") or source.lower().startswith("own work"):
            return "own:" + str(a.get("sha256") or a.get("file") or a.get("title"))
        return None   # a drawn map or timeline
    return len({photo(a) for a in assets if isinstance(a, dict) and a.get("origin") == "source_media"} - {None})


# ------------------------------------------------------------------ the panel
def _serial(fn):
    """One entry at a time into the panel (its own lock). The panel's lock is the innermost of telegram_layout's one
    lock order (Layout._rebuild_lock -> the bot's _dashboard_lock -> Layout._lock -> ReviewPanel._lock): the
    renderer's tick may hold Layout._lock when it is taken, never the other way. While it is held the panel never
    calls into the layout (kick, redraw, ensure, rebuild), the dashboard (show_dashboard) or a command handler
    (edittext, cancelpost: they draw the dashboard); those calls are deferred until both locks are released.
    An entry that draws the panel takes Layout._lock first (UI-01f), so a draw never lands on a copy the ordered
    re-post is replacing: a page turn during a re-post waits for its swap, then edits the new copy. Delivery does
    not (`_serial_record`): its first draw uploads the video, which must not hold the renderer's tick."""
    return _entry(fn, layout_first=True)


def _serial_record(fn):
    """_serial without Layout._lock first: for delivery (an upload can take minutes)."""
    return _entry(fn, layout_first=False)


def _entry(fn, layout_first: bool):
    @functools.wraps(fn)
    def run(self, *args, **kwargs):
        layout = self.bot.layout if layout_first else None
        outer = (layout._lock if layout is not None and not self._lock._is_owned()   # nested: already in order
                 else contextlib.nullcontext())
        with outer, self._lock:
            self._depth += 1
            try:
                result = fn(self, *args, **kwargs)
            finally:
                self._depth -= 1
                later = []
                if self._depth == 0:
                    later, self._deferred = self._deferred, []
        for call in later:
            try:
                call()
            except Exception as e:  # noqa: BLE001 - a deferred redraw never breaks the tap that asked for it
                log.warning("Review panel follow-up failed: %s", e)
        return result
    return run


def _text_to_edit(posted: Any, payload: dict[str, Any]) -> str:
    """The caption Edit text offers. With short captions (rc91) it is the stored caption whole, without its credit
    lines, which the pipeline writes: both forms of the post are made from it, so a cut form is never sent back as the
    caption. "" while there are none: the posted caption is then offered as before."""
    from .credits import without_credit_lines
    return without_credit_lines(str(payload.get("caption") or "")) if isinstance(posted, dict) and posted.get(
        "short_copy") else ""


SHORT_EDIT_NOTE = ("This is the whole caption. The short captions are cut from it, and the credits are written again "
                   "by themselves.\n")


class ReviewPanel:
    """The one review panel of a bot. Only the renderer process sends, edits or deletes it (design §5.4): another
    process (a run worker, a CLI run beside the daemon) writes the review's records and asks the renderer to draw."""

    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self.clock = time.time
        self._lock = threading.RLock()
        self._depth = 0
        self._deferred: list = []
        self._wrote = False

    def _later(self, call) -> None:
        """Runs `call` once the panel's lock is released (now, when it is not held)."""
        if self._depth:
            self._deferred.append(call)
        else:
            call()

    def _kick(self) -> None:
        self._wrote = True
        self._later(self.bot.layout.kick)

    def _redraw_notes(self) -> None:
        """A tap wrote an item (Approved, Rejected, an Undo): the renderer draws the notifications panel now, as a
        tap on that panel does (Layout.redraw, under Layout._lock); another process leaves it to the renderer."""
        layout = self.bot.layout
        if layout.is_renderer():
            layout.redraw()
        else:
            layout.kick()

    def _not_here(self, focus: str | None = None) -> bool:
        """Only the renderer sends, edits or deletes the panel (design §5.4, UI-01b's lease rule): another process
        asks the renderer to draw it (REDRAW_KEY) and returns True."""
        if self._may_draw():
            return False
        with self.db._conn() as conn:
            conn.execute("INSERT INTO settings(key,value,updated_at) VALUES(?,?,datetime('now')) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at "
                         "WHERE settings.value='' OR ?", (REDRAW_KEY, "show:" + focus if focus else "draw", bool(focus)))
        self._kick()
        return True

    def _may_draw(self) -> bool:
        """Only the renderer draws (design §5.4): this process when it holds the lease, or takes it because nobody
        holds it (a CLI run alone)."""
        from .telegram_layout import holder
        other = holder(self.db, self.clock())
        layout = self.bot.layout
        return other == layout.owner or (other is None and layout.take())

    # ---------------------------------------------------------- state
    def record(self, run_id: str) -> dict[str, Any] | None:
        from .telegram_state import get_record
        value = get_record(self.db, STATE, run_id)
        if isinstance(value, dict) and value.get("pictures"):   # an earlier release listed its Story pictures too
            value["pictures"] = [p for p in value["pictures"] if Path(str(p.get("path") or "")).parent.name != "stories"]
        return value

    def _put_record(self, run_id: str, value: dict[str, Any]) -> None:
        from .telegram_state import put
        put(self.db, STATE, run_id, value)

    def message(self) -> int | None:
        from .telegram_layout import slot_message
        return slot_message(self.db, SLOT)

    def view(self) -> dict[str, Any]:
        from .telegram_layout import slot
        card = slot(self.db, SLOT) or {}
        return dict(card.get("payload") or {})

    def _save(self, view: dict[str, Any], message_id: int | None = None, *, conn=None) -> None:
        from .telegram_layout import SLOT_PREFIX
        mid = message_id or self.message()
        if mid:
            self.db.put_telegram_card(SLOT_PREFIX + SLOT, 0, mid, "layout", view, conn=conn)
            if conn is None:
                self._sync_input(view)

    def pager(self, view: dict[str, Any] | None = None) -> list[str]:
        """The reviews in the panel, soonest-closing window first: every review waiting for a decision that was
        delivered here, and the one whose decided face (a note after its reason, an approval) is still shown."""
        view = self.view() if view is None else view
        runs = []
        for p in self.db.list_pending_approvals():
            run = self.db.get_run(p["run_id"]) or {}
            if run.get("status") == "pending_approval" and self.record(p["run_id"]):
                runs.append(p["run_id"])
        if ((view.get("face") == "noted" or self.approved(view)) and view.get("run") and view["run"] not in runs
                and self.record(view["run"])):
            runs.append(view["run"])

        def closes(run_id: str) -> tuple:
            approval = self.db.get_approval(run_id) or {}
            try:
                at = float(approval.get("expires_at"))
            except (TypeError, ValueError):
                at = float("inf")
            return at, str(approval.get("created_at") or ""), run_id
        return sorted(runs, key=closes)

    def waiting(self) -> list[str]:
        """The reviews that wait for a decision, soonest-closing first: the pager without a decided card."""
        return self.pager({"face": None})

    # ---------------------------------------------------------- an approved card (rc92)
    def approved(self, view: dict[str, Any]) -> bool:
        """Whether this view is the card of a review approved on it: it stays there with its Undo. Read from the
        approval itself, so a card whose approval was undone (here, from the item, elsewhere) is a review again."""
        run_id = view.get("run")
        return bool(run_id and view.get("approved") == run_id
                    and (self.db.get_approval(run_id) or {}).get("decision") == "approved")

    def _stands(self, view: dict[str, Any]) -> list[Any]:
        """What time or the worker changes on an approved card: [its state, when its Undo ends, its booked time].
        "undo": it can be undone; "booking": the Undo window is over and its time is being booked (Undo comes back
        with the booking); "over": too late to undo here; "out": it went out; "back": taken back from its booked
        time."""
        run_id = view["run"]
        booked = next((p for p in self.db.list_scheduled_posts(("pending",), run_id=run_id)
                       if p["kind"] == "reel"), None)
        due = str(booked["due_at"]) if booked else None
        until, now = self.undo_until(run_id), self.clock()
        status = (self.db.get_run(run_id) or {}).get("status")
        out = status == "published"
        # A part of it is being posted, went out, may have or is held: neither taken back nor waiting for its Undo
        begun = not booked and (status in ("published", "publishing", "publish_unknown")
                                or bool(self.db.list_scheduled_posts(("posting", "published", "unknown", "blocked"),
                                                                     run_id=run_id)))
        if view.get("back") == run_id and not booked and not begun:
            return ["back", None, None]
        if until and now < until and not begun:
            return ["undo", int(until), due]
        if (not booked and not begun and until and now < until + BOOKING_SECONDS
                and publishable.shown_record(self.db, run_id).get("posting") == "slot"
                and (self.db.get_run(run_id) or {}).get("status") in ("pending_approval", "approved")):
            return ["booking", None, None]
        return ["out" if out else "over", None, due]

    def _undo_ends(self, until: float, zone: str = " %Z") -> str:
        """When an Undo ends: the time, with its day unless that is today."""
        from .local_time import local, show
        today = local(until).date() == local(self.clock()).date()
        return show(until, ("%H:%M" if today else "%a %H:%M") + zone)

    def _approved_lines(self, view: dict[str, Any], posted: dict[str, Any], held: str = "") -> list[str]:
        """The top of an approved card: what was approved, by its name; when and where it goes out; its Undo. `held`:
        why it will not go out all the same."""
        from .local_time import show
        run_id = view["run"]
        state, until, due = self._stands(view)
        name = _e(self.db.run_name(run_id))
        if state == "back":
            more = self.db.list_scheduled_posts(("pending", "waiting"), run_id=run_id)   # a Facebook post stays booked
            return [f"↩️ <b>Taken back · {name}</b>", "Its Reel does not go out. Posting shows what is still booked."
                    if more else "Nothing goes out. Posting has the next steps."]
        when, where = due or posted.get("slot"), _where(posted)
        to = f": {where}." if where else "."
        if state == "out":
            goes = "It went out" + to
        elif posted.get("posting") == "dry_run":
            goes = "Dry run: nothing is posted."
        elif held:
            goes = held
        elif state == "over" and not due:   # being posted, refused, held or moved: Posting knows, this card does not
            goes = "Posting shows where it stands."
        elif when:
            goes = f"Goes out {show(when, '%a %d %b %H:%M %Z')}" + to
        elif posted.get("scheduling_hold"):
            goes = f"Waits for a time: {posted['scheduling_hold']}"
        else:
            goes = "Goes out when the Undo time is over" + to
        if state == "undo":
            then = f"Undo until {self._undo_ends(until)}."
        elif state == "booking":
            then = "Its time is being booked; then Undo comes back."
        elif due:
            then = "Undo time is over. Cancel on Posting works until the upload begins."
        else:
            then = "Undo time is over." if float(config.REVIEW_UNDO_MINUTES) > 0 else ""
        return [f"✅ <b>Approved · {name}</b>", _e(goes), *([then] if then else [])]

    def _approved_rows(self, view: dict[str, Any], key: str, record: dict[str, Any]) -> list[list[dict[str, Any]]]:
        """An approved card's buttons, row for row where the review's stood: the label for Approve, Undo for Edit text
        and Regenerate, then only pages to look at, and Next last, as the pager. Nothing here approves, posts or
        cancels but the Undo, and that waits OTHER_STILL_SECONDS (_undo_approved)."""
        state, until, _ = self._stands(view)

        def dead(words: str) -> dict[str, Any]:
            return {"text": words, "callback_data": f"{LABEL}:{key}"}
        rows: list[list[dict[str, Any]]] = [[dead("↩️ Taken back" if state == "back" else "✅ Approved")]]
        if state == "undo":
            rows.append([{"text": f"↩️ Undo · until {self._undo_ends(until, '')}", "style": "primary",
                          "callback_data": f"{UNDO}:{key}"}])
        else:
            rows.append([dead({"booking": "⏳ Booking its time", "back": "Undone"}.get(state,
                                                                                             "Undo time is over"))])
        if record.get("covers"):
            rows.append([{"text": "🎨 Covers", "callback_data": f"rvt:{key}:cov"}])
        pictures = len(record.get("pictures") or [])
        rows.append([{"text": "Script", "callback_data": f"rvt:{key}:scr"},
                     {"text": "Posts", "callback_data": f"rvt:{key}:pst"}])
        rows.append([{"text": "Checks", "callback_data": f"rvt:{key}:chk"}]
                    + ([{"text": f"Pictures · {pictures}", "callback_data": f"rvt:{key}:pic"}] if pictures else []))
        after = [r for r in self.waiting() if r != view["run"]]
        if after:
            rows.append([{"text": f"Next: {short_name(self.db.run_name(after[0]), 20)} ▶",
                          "callback_data": f"rvp:{self.db.run_key(after[0])}"}])
        return rows

    def _approve_label(self, run_id: str) -> str:
        return approve_label(self.db.run_name(run_id), self.db.run_key(run_id),
                             [self.db.run_name(other) for other in self.waiting() if other != run_id])

    @_serial
    def show(self, run_id: str) -> bool:
        """This review's own page, when it waits for you (an old button of it was tapped)."""
        if run_id not in self.waiting():
            return False
        return self.draw(view={**self._summary_view(self.view(), run_id), "opened": self.clock()})

    @_serial
    def redraw_approved(self, run_id: str) -> None:
        """The approved card of this run, drawn again where it is shown (its booking came, its Undo ended)."""
        view = self.view()
        if view.get("run") == run_id and self.approved(view):
            self.draw(view=view)

    # ---------------------------------------------------------- when Approve counts (rc92)
    def number(self) -> str:
        return str(self.db.get_setting(APPROVE_NUMBER) or "0")

    @_serial
    def renumber(self) -> None:
        """The number changed: the bot started, or heard nothing from Telegram for a while (TelegramApprovalBot.
        _heard_from_telegram). The Approve shown is drawn again with the one that counts now. It is kept in the
        database, so the process that draws and the one that reads the taps agree."""
        view = self.view()
        if (self.message() and view.get("number") != self.number() and not view.get("face")
                and (view.get("tab") or "sum") == "sum" and view.get("run") in self.waiting()):
            self.draw(view=view)

    def _still(self, view: dict[str, Any], received: float) -> float:
        """How long the card had stood still when a tap arrived, in seconds: since its last acknowledged drawing and
        since a process of the bot last moved the chat (TelegramApprovalBot._chat_moved). Below 0: it changed after. A
        time still to come was written before the computer's clock was set back: it says nothing."""
        moved = (float(view.get("shown_at") or 0), float(getattr(self.bot, "_chat_moved_at", 0.0)),
                 float(self.db.get_setting(CHAT_MOVED) or 0))
        return received - max((at for at in moved if at <= self.clock()), default=0.0)

    def _approve(self, view: dict[str, Any], mid: Any, run_id: str | None, number: str, stamp: str | None, by: str,
                 received: float) -> tuple[str, str | None]:
        """A tap on Approve: (the toast, "approved" when it decided). One tap decides, with no question; it is held
        back only when it cannot be told from a tap that was meant for something else."""
        if not run_id:
            return "That review is not known. Nothing was approved.", None
        name = self.db.run_name(run_id)
        decided = (self.db.get_approval(run_id) or {}).get("decision")
        if decided == "approved":   # a second tap, another device, a tap that came late
            return f"Already approved: {name}. Nothing changed.", None
        if run_id not in self.waiting():
            return f"{name} no longer waits for you. Nothing was approved.", None
        if not self.message():   # its card went from the chat
            self.draw(view=self._summary_view(view, run_id))
            return "That card was gone. Nothing was approved; here it is again.", None
        if mid != self.message() or run_id != view.get("run") or not stamp or stamp != _control_revision(view):
            if mid == self.message() and view.get("revision") is None:
                self.draw(view=view)   # show Resend on a panel delivered before revisioned controls
            return CHANGED_REVIEW, None
        set_back = float(view.get("shown_at") or 0) > self.clock()   # the clock was: the wait is begun anew
        why = (NOT_YET_AWAY if number != self.number() else
               NOT_YET_MOVED if set_back or self._still(view, received) < APPROVE_STILL_SECONDS else "")
        if why:
            # Said on the card too; not drawn again when it says so already with the number that counts: a quick second
            # tap would start the wait again each time
            if view.get("notice") != why or view.get("number") != self.number() or set_back:
                drawn = self.draw(view={**view, "notice": why})
                if not drawn and why == NOT_YET_AWAY and self.message() == mid and self._may_draw():
                    # Its Approve keeps the old number while Telegram refuses the edit, so no tap on it can count:
                    # the way on is a new card. Its item says so once, with the button (closed when a card is drawn).
                    # The card is in the chat, so the item is not "undelivered:", which would end the run's wait
                    from .notifications import has_open
                    self._save({**self.view(), "refused": True})
                    if not has_open(self.db, f"redraw-refused:{run_id}"):
                        self._later(lambda: self.bot._review_undelivered(
                            run_id, "Telegram refuses to redraw the review card.", key="redraw-refused"))
                    return NOT_YET_REFUSED, None
            return why, None
        if not self._decide(view, int(mid), "approved", by):
            return self._refused_decision(view), None
        until, drawn = self.undo_until(run_id), False
        try:   # decided: whatever fails from here on, the answer says so
            self._after_decision(run_id, "approved")
            drawn = self.draw(view=self.view())   # as _decide saved it
        except Exception as e:  # noqa: BLE001 - the panel's clock draws it again (tick)
            log.warning("The approved card of %s could not be drawn: %s", run_id, e)
        return (f"Approved: {name}." + (f" Undo until {self._undo_ends(until)}." if until else "")
                + ("" if drawn else " The card is not redrawn yet; Undo is also in the notifications.")), "approved"

    def _undo_approved(self, view: dict[str, Any], run_id: str | None, stamp: str | None, received: float,
                       command_handler) -> Any:
        """Undo on the approved card: _undo_item with its rules. It counts whatever its number is (it is the safe
        direction), but not as the second half of a double tap on Approve."""
        approval = (self.db.get_approval(run_id) or {}) if run_id else {}
        if approval.get("decision") != "approved" or stamp != f"{approval.get('revision') or 0:x}":
            name = self.db.run_name(run_id) if run_id else "That review"
            return f"{name} is not approved any more, so there was nothing to undo."
        if view.get("run") == run_id and self._still(view, received) < OTHER_STILL_SECONDS:
            return JUST_MOVED
        return self._undo_item(run_id, command_handler)

    # ---------------------------------------------------------- delivery
    @_serial_record
    def deliver(self, run_id: str, video_path: Path, thumbnail_path: Path, payload: dict[str, Any],
                release: dict[str, Any] | None, *, revision: int, delivery) -> int | None:
        """The review joins the panel: the panel is sent (silently) when it is the first, otherwise only its count
        goes up (or, when it is the review shown, its face is drawn again). Records what Approve posts first."""
        from . import publishable
        from .telegram_state import put
        run = self.db.get_run(run_id) or {}
        root = video_path.resolve().parent
        assets = delivery.assets
        video_hash = assets[video_path.name]
        cover_hash = assets[thumbnail_path.resolve().relative_to(root).as_posix()]
        try:
            sizer = getattr(self.bot, "approval_window", None)
            decider = getattr(self.bot, "approve_posting", None)
            mode = self.db.get_setting("run_mode:" + run_id)
            posting = decider(run_id) if callable(decider) else ("dry_run" if mode == "dry_run" else "now")
            posted = publishable.card_record(payload, self.db, run_dir=video_path.parent,
                                             window_seconds=sizer() if callable(sizer) else None,
                                             topic_id=run.get("topic_id") or "", posting=posting,
                                             # the media Approve posts decide the AI label, as on the live card
                                             # (QF-65a; without them the label is on for no media reason)
                                             master=run.get("master_video_path") or None,
                                             cover=run.get("thumbnail_cover_path") or None,
                                             # QF-73: its own run never spaces it; the Waiting line as both cards
                                             run_id=run_id)
        except Exception as e:  # noqa: BLE001 - shown on Posts; with no copy recorded the envelope refuses to post
            log.warning("Could not work out what Approve posts for %s: %s", run_id, e)
            posted = {"error": f"{type(e).__name__}: {e}"}
        old = self.record(run_id) or {}
        same_video = video_hash == old.get("video_hash")
        known = {p.get("sha256"): p.get("id") for p in (old.get("pictures") or []) + (old.get("covers") or [])
                 if p.get("sha256")}
        pictures = pictures_of(payload, root)
        covers = covers_of(payload, root, thumbnail_path)
        for picture in pictures + covers:
            path = Path(picture["path"])
            relative = path.resolve().relative_to(root).as_posix() if path.resolve().is_relative_to(root) else None
            digest = assets.get(relative) or sha256_file(path)
            picture.update(sha256=digest, id=known.get(digest))
        record = {
            "revision": revision, "files": delivery.files, "assets": assets,
            "video": str(video_path), "video_hash": video_hash,
            "video_id": old.get("video_id") if same_video else None,
            "cover": str(thumbnail_path), "cover_hash": cover_hash,
            "cover_id": old.get("cover_id") if same_video and cover_hash == old.get("cover_hash") else None,
            "pictures": pictures, "covers": covers, "photos": video_photos(root), "fingerprint": delivery.fingerprint,
            "width_height": _dims(video_path)}
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            pending = conn.execute("SELECT 1 FROM approvals WHERE run_id=? AND revision=? AND decision='pending'",
                                   (run_id, revision)).fetchone()
            if not pending:
                return None
            publishable.save_record(self.db, run_id, posted, release=release, conn=conn)
            put(self.db, STATE, run_id, record, conn=conn)
        if self._not_here(focus=run_id if old else None):
            return self.message()   # the renderer will acknowledge the media when this page is displayed
        view = self.view()
        if not view or view.get("run") == run_id or old:
            view = self._summary_view(view, run_id)
        shown, before = self.message(), self.view()
        if not self.draw(view=view):
            # This card's edits were refused already and its answer asked for this Resend (NOT_YET_REFUSED): a new card
            # takes its place. Any other refused delivery changes nothing in the chat, and is said with a Resend
            if not (before.get("refused") and before.get("run") == run_id and shown == self.message()
                    and self._replace_uncertain(shown, view)):
                raise RuntimeError("Telegram did not acknowledge the review panel.")
            self._save({**self.view(), "refused": True})   # until an edit is accepted, a Resend is a new card
        self._kick()
        return self.message()

    @staticmethod
    def _summary_view(view: dict[str, Any], run_id: str) -> dict[str, Any]:
        # a refused decision's Resend belongs to that review only (TG G1 round 3e, R3D-1)
        return {**view, "run": run_id, "tab": "sum", "sub": 1, "face": None, "input": None, "notice": None,
                "resend": None, "refused": None}

    @_serial
    def redraw_if_asked(self) -> bool:
        """Show a worker's pending delivery. Only the page actually displayed acquires a media binding."""
        with self.db._conn() as conn:
            request = conn.execute("DELETE FROM settings WHERE key=? RETURNING value", (REDRAW_KEY,)).fetchone()
        if not request or not request[0]:
            return False
        pager = self.pager()
        if not pager:
            return False
        view = self.view()
        requested = request[0][5:] if request[0].startswith("show:") else None
        if requested in pager or view.get("run") not in pager:
            view = self._summary_view(view, requested if requested in pager else pager[0])
        if self.draw(view=view):
            return True
        self.bot._review_undelivered(view["run"], "Telegram did not acknowledge the review panel.")
        return False

    def bind_copy(self, mid: int, old: int | None, *, conn) -> dict[str, Any] | None:
        """Activate the acknowledged review within the layout's message-ID swap."""
        from .telegram_state import get
        view = get(self.db, "review-layout-copy", mid, conn=conn) or {}
        if not view:
            return None
        run_id, revision = view["run"], view["revision"]
        approval = conn.execute("SELECT decision, telegram_message_id FROM approvals WHERE run_id=? AND revision=?",
                                (run_id, revision)).fetchone()
        if not approval:
            return None
        if view.get("face") == "noted":
            prompt = view.get("input") or {}
            if (approval["decision"] != view.get("decision") or not isinstance(prompt, dict)
                    or approval["telegram_message_id"] != prompt.get("decided_on", old)):
                return None
            # A note follows its decided card through reposts. The original decision keeps its publication proof.
            prompt["decided_on"] = approval["telegram_message_id"]
        elif view.get("approved") == run_id and approval["decision"] == "approved":
            pass   # an approved card follows its copy; the approval keeps the message it was given on
        elif (approval["telegram_message_id"] not in (None, old)
              or not get(self.db, "review-card", f"{run_id}:{mid}", conn=conn)
              or not self.db.bind_review_message(run_id, revision, mid, conn=conn)):
            return None
        conn.execute("UPDATE approvals SET telegram_message_id=NULL WHERE telegram_message_id=? AND decision='pending'",
                     (old,))
        return view

    # ---------------------------------------------------------- faces
    def _head(self, index: int, total: int, tab: str, extra: str = "") -> str:
        head = f"🎬 Review {index} of {total}" if index else "🎬 Review"   # 0: approved, so none of those waiting
        if tab != "sum":
            head += f" · {TABS[tab]}"
        return f"<b>{head}{extra}</b>"

    def face(self, view: dict[str, Any]) -> tuple[str, list[list[dict[str, Any]]], dict[str, Any] | None]:
        """(caption, keyboard rows, picture) for the face in view; picture is None for the video. The caption
        always fits Telegram's 1,024 characters (fit_caption)."""
        from .asset_names import naming_for, topic_dir_of
        run = self.db.get_run(view.get("run")) if view.get("run") else None
        with naming_for(topic_dir_of((run or {}).get("topic_id"))):   # its photos by their sheet numbers (r5 item 6)
            caption, rows, picture = self._face(view)
        for row in rows:
            for button in row:
                data = button.get("callback_data", "")
                if data.partition(":")[0] in DECISION_CONTROLS:
                    button["callback_data"] = f"{data}:{_control_revision(view)}"
        return fit_caption(caption), rows, picture

    def _face(self, view: dict[str, Any]) -> tuple[str, list[list[dict[str, Any]]], dict[str, Any] | None]:
        pager = self.pager(view)
        run_id = view.get("run")
        if run_id not in pager:
            return "", [], None
        index, total = (0, 0) if self.approved(view) else (pager.index(run_id) + 1, len(pager))
        key = self.db.run_key(run_id)
        run = self.db.get_run(run_id) or {}
        payload = run.get("script_payload") or {}
        title = f"Run #{key} · " + _e(cut(payload.get("title") or self.db.run_label(run_id), TITLE_ROOM))
        evidence = ReviewEvidence.load(self.db, run_id, run)
        posted = evidence.posted
        face, tab = view.get("face"), view.get("tab") or "sum"
        if face in ("edit", "words", "noted") and view.get("revision") is not None:
            title += f" · revision {view['revision'] + 1}"
        record = self.record(run_id) or {}
        notice = f"\n<i>{_e(view['notice'])}</i>" if view.get("notice") else ""
        if face in ("reject", "regen"):
            return self._reason_face(view, index, total, key, title, payload)
        if face == "limit":
            # rc86 A1: Regenerate at the limit opens no reason step (the worker would make nothing): the face says
            # so, the review stays open and undecided, and the way back is its Summary
            from .control import NO_MORE_VERSIONS, no_more_versions_words
            # fix round 1, R9: Approve is named only when the Summary this face goes back to offers it
            summary = self._face({**view, "face": None, "tab": "sum"})[1]
            approve = any(b.get("callback_data", "").partition(":")[0] == APPROVE for row in summary for b in row)
            text = (f"{self._head(index, total, 'sum')}\n{title}\n\n🔄 <b>{NO_MORE_VERSIONS}</b>\n"
                    f"{no_more_versions_words(approve)}")
            return text, [[{"text": "← Back to the review", "callback_data": f"rvt:{key}:sum"}]], None
        if face == "noted":
            labels = reason_labels()
            regen = view.get("decision") == "regenerate"
            said = labels.get(view.get("reason") or "", "")
            head = (f"🔄 <b>New version</b> · {_e(said)}" if regen else f"❌ <b>Rejected</b> · {_e(said)}")
            ask = ("Add a note for the new version: type it now, or tap Done." if regen
                   else "Add a note for the improvement log: type it now, or tap Done.")
            if view.get("kept"):   # rc86 A5: typed at the reason step, already saved with the decision
                ask = f"📝 Note kept: “{_e(view['kept'])}”\nAdd to it: type now, or tap Done."
            row = [{"text": "Done", "callback_data": f"rvd:{key}"}]
            if not regen and float(config.REVIEW_UNDO_MINUTES) > 0:
                row.append({"text": "↩️ Undo", "callback_data": f"rvu:{key}"})
            return (f"{self._head(index, total, 'sum')}\n{title}\n\n{head}\n{ask}{notice}", [row], None)
        if face == "words":
            regen = view.get("decision") == "regenerate"
            text = (f"{self._head(index, total, 'sum')}\n{title}\n\n✍️ <b>In your words</b>\n"
                    + ("Type what to change below and send it; that starts the new version."
                       if regen else "Type what was wrong below and send it; that rejects it.")
                    + f"\nWaiting for your text · {INPUT_SECONDS // 60} min{notice}")
            return text, [[{"text": "Cancel", "callback_data": f"rvc:{key}"}]], None
        if face == "edit":
            copy = (posted.get("copy") or {}) if isinstance(posted, dict) else {}
            current = _text_to_edit(posted, payload) or copy.get("reel.caption") or payload.get("caption") or ""
            # QF-175: a copy button holds COPY_LIMIT characters, so it is offered only for a caption it holds whole
            # (a 565-character caption copied as 256 and sent back lost its ending and acknowledgement); a longer
            # one is sent whole by Full caption, to copy, edit and send back.
            whole = len(current.encode("utf-16-le")) // 2 <= COPY_LIMIT   # in UTF-16 units, as Telegram counts (F3)
            head = (f"{self._head(index, total, 'pst')}\n{title}\n\n✏️ <b>Edit the post text</b>\n"
                    "Type the new caption below and send it. It replaces the Reel caption on Instagram and Facebook.\n"
                    + ("" if whole or not current else "📄 Full caption sends the whole text to copy and edit.\n")
                    + (SHORT_EDIT_NOTE if _text_to_edit(posted, payload) else ""))
            tail = f"\nWaiting for your text · {INPUT_SECONDS // 60} min{notice}"
            room = ROOM - visible_len(head + tail) - 2
            shown = current if len(current) <= room else current[:max(0, room - 1)].rsplit(" ", 1)[0] + "…"
            text = head + (f"<blockquote>{_e(shown)}</blockquote>" if shown else "") + tail
            offer = ({"text": "Copy current text", "copy_text": {"text": current}} if whole
                     else {"text": "📄 Full caption", "callback_data": f"rvf:{key}"})
            rows = [[offer] if current else [],
                    [{"text": "Cancel", "callback_data": f"rvc:{key}"}]]
            return text, [r for r in rows if r], None
        if face == "got":
            text = (f"{self._head(index, total, 'pst')}\n{title}\n\n✅ Got it: ‘{_e(view.get('said') or '')}’\n"
                    + "⏳ Re-checking the release gate…")
            return text, [[{"text": BACK_TO_SUMMARY, "callback_data": f"rvt:{key}:sum"}]], None
        if face in ("carwait", "car"):
            return self._carousel_face(view, index, total, key, title, record, notice)
        pager_row = self._review_pager(index, total, pager) if index else []
        if tab in PICTURE_TABS:
            pictures = record.get(PICTURE_TABS[tab]) or []
            if not pictures:
                tab = "sum"
            else:
                n = max(1, min(int(view.get("sub") or 1), len(pictures)))
                pic = pictures[n - 1]
                head = self._head(index, total, tab, f" {n} of {len(pictures)}")
                head += f"\nRun #{key} · "
                caption = f"{head}{pic.get('caption') or ''}{notice}"
                if visible_len(caption) > CAPTION_LIMIT:
                    caption = f"{head}{_e(_split_words(re.sub('<[^>]+>', '', pic.get('caption') or ''), ROOM - 80)[0])}…"
                from .notifications import pager_row as arrows
                rows = [arrows(n, len(pictures), lambda p: f"rvi:{key}:{p}")]
                rows.append([{"text": BACK_TO_SUMMARY, "callback_data": f"rvt:{key}:sum"}])
                return caption, [r for r in rows if r], {**pic, "n": n}
        if tab == "sum":
            return self._summary(view, index, total, key, title, payload, evidence, record, pager_row, notice)
        pages = self._text_pages(tab, index, total, title, payload, evidence, view)
        n = max(1, min(int(view.get("sub") or 1), len(pages)))
        head = self._head(index, total, tab, f" {n}/{len(pages)}" if len(pages) > 1 else "")
        caption = f"{head}\n{title}\n\n{pages[n - 1]}{notice}"
        from .notifications import pager_row as arrows
        rows = [arrows(n, len(pages), lambda p: f"rvi:{key}:{p}")] if len(pages) > 1 else []
        rows.append([{"text": BACK_TO_SUMMARY, "callback_data": f"rvt:{key}:sum"}])
        if tab == "pst" and posted.get("error"):
            rows.append([{"text": "Resend for review", "callback_data": f"resend:{key}"}])
        if tab == "chk" and evidence.blockers and evidence.report is not None and not posted.get("error"):
            # rc-blockline (U-17): the decisions Checks' "What you can do" names, where it names them (no Approve)
            rows.append([{"text": "Edit text", "callback_data": f"rve:{key}"},
                         {"text": "Regenerate", "callback_data": f"rvg:{key}"},
                         {"text": "Reject", "style": "danger", "callback_data": f"rvr:{key}"}])
        if (tab == "pst" and isinstance(posted, dict) and posted.get("carousel_at_slot")
                and not posted.get("carousel_held")):   # QF-65c: a held plan has nothing to preview
            # QF-81: a carousel drawn at its slot is previewed on demand (both copies, audited as at its slot); the
            # Posts text names this button. UI-01g: the preview is this panel's own face (rvx), one picture a page.
            rows.append([{"text": "🖼 Preview carousel", "callback_data": f"rvx:{key}"}])
        return caption, [r for r in rows if r], None

    def _carousel_face(self, view, index, total, key, title, record, notice):
        """The carousel preview inside the panel (UI-01g; QF-81's drawing): while it is drawn the video stays with a
        line saying so; then both copies on one sheet with the verdict and every finding, and each slide with its alt
        text, one photo a page. With nothing to show (no carousel, a drawing that failed) the video stays and the
        face says why."""
        back = [{"text": "Posts", "callback_data": f"rvt:{key}:pst"}, {"text": "Summary", "callback_data": f"rvt:{key}:sum"}]
        shown = record.get("carousel") or {}
        pages = shown.get("pages") or []
        if view.get("face") == "carwait":
            text = (f"{self._head(index, total, 'pst')}\n{title}\n\n🖼 <b>Carousel preview</b>\n"
                    "⏳ Drawing both copies and checking them as its slot would. You can keep using the bot.")
            return text, [back], None
        if not pages:
            text = (f"{self._head(index, total, 'pst')}\n{title}\n\n🖼 <b>Carousel preview</b>\n"
                    f"{shown.get('note') or 'There is no carousel drawing to show.'}{notice}")
            return text, [back], None
        n = max(1, min(int(view.get("sub") or 1), len(pages)))
        page = pages[n - 1]
        head = self._head(index, total, "sum", f" · Carousel preview {n} of {len(pages)}")
        from .notifications import pager_row as arrows
        rows = [arrows(n, len(pages), lambda p: f"rvx:{key}:{p}"), back]
        return f"{head}\n{title}\n\n{page.get('caption') or ''}{notice}", [r for r in rows if r], {**page, "n": n}

    def _review_pager(self, index: int, total: int, pager: list[str]) -> list[dict[str, str]]:
        from .notifications import pager_row as arrows
        row = arrows(index, total, lambda p: f"rvp:{self.db.run_key(pager[p - 1])}")
        names = {"◀": "◀ Prev", "▶": "Next ▶"}
        return [{**b, "text": names.get(b["text"], b["text"])} for b in row]

    def _notes(self, view, payload, release) -> tuple[list[str], list[str], str]:
        """(every note the Summary lists, those of them that are the open checks' own problems, the voice flag).
        The Summary shows the first that fit and says how many more there are; Checks lists the checks' problems
        under its own headings and every other note under Notes, so each note left off is there (QF-219)."""
        from .telegram_bot import V2_NOTE_KEYS, _plain, _run_json
        from .voice_licence import overclaim_flag
        found = check_notes(c for c in (release or {}).get("checks") or [] if c.get("status") != "pass")
        # QF-127: a saved "licensed" the licence table denies (a master voiced by Azure before its tier was recorded)
        # leads the notes, in place of the saved note that still says "Commercially Licensed"
        # The panel's note is the flag's short form (the lede says what Approve does; the live card and the V2 card
        # carry the whole sentence), and with it the note that holds the sensitivity chip (QF-73) comes next: the
        # two lines the panel must show stand before any note that may be cut for room.
        voice_flag = overclaim_flag(_run_json(_run_dir(self.db, view["run"]), "voice.json"), short=True)
        from .asset_names import operator_text   # a photo by its /photos sheet number, never its file (r5 item 6)
        kept = [operator_text(_plain(payload[k])) for k in V2_NOTE_KEYS
                if payload.get(k) and _plain(payload[k]) and not (voice_flag and k == "voice_note")]
        chip = [n for n in kept if voice_flag and SENSITIVE_CHIP in n]
        from .provider_watch import voice_change_line
        change = voice_change_line(payload.get("voice_provider_review"))   # QF-77: own line, never cut for room
        notes = ([voice_flag] if voice_flag else []) + ([change] if change else []) + chip + found + [
            n for n in kept if n not in chip]
        return notes, found, voice_flag

    @staticmethod
    def _note_lines(notes: list[str], found: list[str], stop: list[dict], room: int) -> list[str]:
        """The Summary's note lines within `room`, and the line that counts the rest.
        rc-blockline (U-17): what blocks comes first, each marked ⛔ (run #52: the one blocking finding came third,
        unmarked, after two advisory notes). A blocking note too long for what is left is cut at a word, never below
        NOTE_FLOOR; one that cannot be is counted with the blocking notes after it, and the lines _notes puts before
        the checks' (QF-127's voice flag, QF-77's voice change, QF-73's chip) are still placed: the blocking notes
        leave them their room whenever that room allows a blocking note at all. The advisory notes follow while they
        fit and no blocking note was left out. "(K blocking)" counts checks, as the lede and Checks do. A card nothing
        blocks is laid out as before (its count line is shorter: OVERFLOW_ROOM)."""
        blocking = [(c.get("name"), n) for c in stop for n in check_notes([c]) if n in notes]
        said = {n for _, n in blocking}
        pinned = notes[:next((i for i, n in enumerate(notes) if n in found), len(notes))] if blocking else []
        rest = [n for n in notes if n not in said and n not in pinned]
        margin = MORE_ROOM if blocking else OVERFLOW_ROOM
        reserve = visible_len("\n".join("• " + _e(n) for n in pinned)) + 1 if pinned else 0
        if room - margin - reserve < NOTE_FLOOR + 2:
            reserve = 0
        shown: list[str] = []
        unshown: list[tuple[str, Any]] = []   # (note, its blocking check's name, or None)

        def left() -> int:   # the next line's room, its mark too
            return room - margin - visible_len("\n".join([*shown, ""]))
        for name, n in blocking:
            line, room_left = "⛔ " + _e(n), left() - reserve
            if unshown:   # a blocking note left out: those after it are too (their order kept)
                unshown.append((n, name))
                continue
            if visible_len(line) > room_left and room_left - 2 >= NOTE_FLOOR:
                line = "⛔ " + _e(cut(n, room_left - 2))
            if visible_len(line) > room_left:
                unshown.append((n, name))
                continue
            shown.append(line)
        held = bool(unshown)
        for n in pinned + rest:
            line = "• " + _e(n)
            if (held and n not in pinned) or visible_len(line) > left():
                unshown.append((n, None))
                held = held or n not in pinned
                continue
            shown.append(line)
        if unshown and not shown:
            # r5: none fitted whole, and "…and N more" under "Notes to check · N" listed no note at all: the top
            # note, cut at a word to the room, else the count alone
            first, name = unshown[0]
            mark, after = ("⛔ " if name is not None else "• "), unshown[1:]
            blocked_after = len({nm for _, nm in after if nm is not None})
            tail = (f"…and {len(after)} more" + (f" ({blocked_after} blocking)" if blocked_after else "")
                    + ": Checks lists them all.") if after else ""
            room_left = room - visible_len(mark) - (visible_len(tail) + 1 if tail else 0)
            if room_left >= NOTE_FLOOR:
                return [mark + _e(cut(first, room_left)), *([tail] if tail else [])]
            checks = len({nm for _, nm in unshown if nm is not None})
            count = f"{len(unshown)} note{'s' if len(unshown) != 1 else ''}"
            return [count + (f" ({checks} blocking)" if checks else "") + ": open Checks."]
        if unshown:
            checks = len({name for _, name in unshown if name is not None})
            shown.append(f"…and {len(unshown)} more" + (f" ({checks} blocking)" if checks else "")
                         + ": Checks lists them all.")
        return shown

    def _summary(self, view, index, total, key, title, payload, evidence, record, pager_row, notice):
        from .telegram_bot import _plain, _schedule_line, gate_recheck_button
        posted, release, stop = evidence.posted, evidence.report, evidence.blockers
        open_checks = [c for c in (release or {}).get("checks") or [] if c.get("status") != "pass"]
        length = measured_length(release)
        notes, found, voice_flag = self._notes(view, payload, release)
        from .voice_licence import gate_on
        regen = self.db.get_setting("regenerating:" + view["run"])
        approved = self.approved(view)
        if approved:
            unlicensed = voice_flag and gate_on()   # as the review said: Approve does not post it
            lede = "\n".join(self._approved_lines(
                view, posted, "It will not go out: its voice is not commercially licensed." if unlicensed else ""))
        elif posted.get("error") or release is None:
            lede = f"⚠️ <b>{evidence.hold}</b>"
        elif stop:
            # rc-blockline (U-17): the lede names what blocks it ("1 check blocks it" named none)
            lede = f"⛔ <b>Can't be approved yet</b> · blocked by: {_e(evidence.blocker_names)}"
        elif open_checks:
            lede = f"⚠️ <b>Needs review before a live post</b> · {len(open_checks)} open check{'s' if len(open_checks) != 1 else ''}"
        elif voice_flag:
            # with the gate off the flag itself says a real post would go out
            lede = ("⚠️ <b>Voice not commercially licensed</b> · "
                    + ("Approve will not post it" if gate_on() else "the licence gate is off"))
        else:
            lede = "✅ <b>Ready to approve</b>" + (f" · {len(notes)} note{'s' if len(notes) != 1 else ''} to check" if notes else "")
        hook = payload.get("hook_sentence") or payload.get("hook")
        slot = _plain(_schedule_line(posted)) if isinstance(posted, dict) and posted and not approved else ""
        from .telegram_bot import _ai_label_line
        ai = _ai_label_line(posted, brief=True)   # QF-65a: whether the post carries the AI label; whole on Posts
        ai = ai.replace("; more in the reply", "; all of it on Posts") if ai else ""
        from .run_cost import format_run_cost_line

        cost_line = format_run_cost_line(getattr(self, "db", None), view["run"])

        def above(regen, hook) -> list[str]:
            return [self._head(index, total, "sum", " · approved" if approved else ""), title,
                    *([f"🔄 New version · your note: {_e(regen)}"] if regen else []), lede,
                    *([f"<i>“{_e(hook)}”</i>"] if hook else []), *([_e(slot)] if slot else []), *([ai] if ai else []),
                    *([cost_line] if cost_line else [])]
        # UI-01g: the face always fits the caption. A typed note or a hook far longer than any real one is cut at a
        # word, the longer first (never below HOOK_FLOOR), with room kept for the facts line; real ones are whole.
        for _ in range(2):
            over = visible_len("\n".join(above(regen, hook))) + visible_len(notice) + 80 - ROOM
            name = max(("regen", "hook"), key=lambda k: len(str({"regen": regen, "hook": hook}[k] or "")))
            value = str({"regen": regen, "hook": hook}[name] or "")
            if over <= 0 or len(value) <= HOOK_FLOOR:
                break
            short = cut(value, max(HOOK_FLOOR, visible_len(_e(value)) - over))
            regen, hook = (short, hook) if name == "regen" else (regen, short)
        lines = above(regen, hook)
        facts = []
        if length is not None:
            facts.append(f"{length:.0f} s")
        if payload.get("word_count"):
            facts.append(f"{int(payload['word_count'])} words")
        photos = record.get("photos")   # the video's photos; the Pictures button counts its tab's pages
        if photos:
            facts.append(f"{photos} photo{'s' if photos != 1 else ''} in the video")
        pictures = len(record.get("pictures") or [])
        rights = [c for c in (release or {}).get("checks") or [] if "rights" in str(c.get("name"))]
        if rights:
            # QF-127: a report saved before the licence table still passes the voice's rights; with the flag, never ✅
            facts.append("rights " + ("✅" if all(c.get("status") == "pass" for c in rights) and not voice_flag else "⚠️"))
        if facts:
            lines.append(" · ".join(facts))
        if (float(config.REVIEW_UNDO_MINUTES) <= 0 and not approved and isinstance(posted, dict)
                and not posted.get("error") and posted.get("posting") == "now"
                and not posted.get("slot") and release is not None and not stop):
            # QF-167: with no Undo window, Approve acts at once: the card says so before the tap
            lines.append("⚡ Approve posts at once: there is no Undo.")
        text = "\n".join(lines) + notice
        if notes:
            head = f"<b>Notes to check · {len(notes)}</b>"
            room = ROOM - visible_len(text) - visible_len(head) - 4
            shown = self._note_lines(notes, found, stop, room)
            if shown and visible_len("\n".join(shown)) <= room:
                text += f"\n<blockquote expandable>{head}\n" + "\n".join(shown) + "</blockquote>"
        if approved:
            return text, self._approved_rows(view, key, record), None
        rows: list[list[dict[str, Any]]] = []
        made_before = bool(posted.get(publishable.MADE_BEFORE_RELEASE))
        if view.get("resend") == [view.get("run"), view.get("revision")] or made_before:
            # its own refused decision (3d, 3e); r5: a card an earlier release wrote is made again by a Resend, with
            # the text this release posts (Approve stays off: it is held)
            rows.append([{"text": "Resend for review", "callback_data": f"resend:{key}"}])
        if posted.get("error"):
            rows.append([{"text": "Open Posts", "callback_data": f"rvt:{key}:pst"}])
        elif release is None:
            rows.append([gate_recheck_button(key)])
        elif stop:
            # rc-blockline (U-17): in Approve's place, a button that opens the blocking checks (a disabled "Blocked by
            # a check" did nothing); Approve is not drawn, and a tap on an older one is refused (_decide)
            rows.append([{"text": BLOCKED_LABEL, "callback_data": f"rvb:{key}"}])
        else:
            rows.append([{"text": self._approve_label(view["run"]), "style": "success",
                          "callback_data": f"{APPROVE}:{key}:{view.get('number') or self.number()}"}])
        rows.append([{"text": "Edit text", "callback_data": f"rve:{key}"},
                     {"text": "Regenerate", "callback_data": f"rvg:{key}"}])
        # 🎨 Covers opens in this panel, where the operator is looking (batch 2026-12-09: drawn in the dashboard
        # above, nothing changed in view and the tap read as dead); a review delivered before the panel recorded
        # its covers still opens the dashboard's Covers screen
        covers = ([] if payload.get("delivery_profile") == "deep_dive_16x9"
                  else [{"text": "🎨 Covers", "callback_data": f"rvt:{key}:cov"}] if record.get("covers")
                  else [{"text": "🎨 Covers", "callback_data": f"ccov:{key}"}])
        rows.append(covers + [{"text": "Reject", "style": "danger", "callback_data": f"rvr:{key}"}])
        rows.append([{"text": "Script", "callback_data": f"rvt:{key}:scr"}]
                    + ([] if posted.get("error") else [{"text": "Posts", "callback_data": f"rvt:{key}:pst"}]))
        rows.append([{"text": "Checks", "callback_data": f"rvt:{key}:chk"}]
                    + ([{"text": f"Pictures · {pictures}", "callback_data": f"rvt:{key}:pic"}] if pictures else []))
        if pager_row:
            rows.append(pager_row)
        return text, rows, None

    def _text_pages(self, tab, index, total, title, payload, evidence, view=None) -> list[str]:
        posted, release = evidence.posted, evidence.report
        # a notice under the page is said whole (rc90: an edit's refusal under a full page was cut to its first words)
        notice = _e((view or {}).get("notice") or "")
        room = ROOM - visible_len(f"{self._head(index, total, tab, ' 9/9')}\n{title}\n\n{notice}")
        blocks: list[str] = []
        if tab == "scr":
            narration = str(payload.get("narration_script") or "").strip()
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", narration) if s.strip()]
            blocks = [_e(s) for s in sentences] or ["<i>The run records no narration.</i>"]
            pages = paginate(blocks, room - 4)
            return [f"<blockquote expandable>{p}</blockquote>" for p in pages]
        if tab == "pst":
            from .telegram_bot import (
                _also_posted,
                _plain,
                _posted_hashtags_line,
                _schedule_line,
                short_caption_lines,
            )
            if posted.get("error"):
                return [f"⚠️ <b>{evidence.hold}</b>\n{_e(posted['error'])}"]
            run_id = (view or {}).get("run")
            if run_id:   # rc87: an Edit text the fact check refused on this revision, every claim it refused
                from . import edit_refusal
                revision = (self.db.get_approval(run_id) or {}).get("revision")
                refused = edit_refusal.load(self.db.get_run(run_id), revision)
                blocks += edit_refusal.blocks(refused) if refused else []
            if evidence.hold:
                blocks.append(f"⚠️ <b>{evidence.hold}</b>")
            copy = posted.get("copy") or {}
            from .telegram_bot import _ai_label_line
            ai = _ai_label_line(posted)   # QF-65a: the whole AI-label line, as the live card's reply has it
            if ai:
                blocks.append(ai)
            shorts = short_caption_lines(posted)   # rc91: posted while the credits page stands; else what follows
            for said in shorts:
                head, _, whole = said.partition("\n")
                blocks.append(f"<b>{_e(head)}</b>\n{_e(whole)}" if whole else _e(said))
            if shorts:
                blocks.append("<b>With the full credits</b>")
            for label, value in (("Title", copy.get("reel.title")), ("Caption", copy.get("reel.caption")),
                                 ("First comment", copy.get("reel.first_comment")),
                                 ("Carousel caption", copy.get("carousel.instagram") if posted.get("carousel_own") else "")):
                if value:
                    blocks.append(f"<b>{label}</b>\n{_e(value)}")
            if not posted.get("documentary"):
                blocks.append(_e(_plain(_posted_hashtags_line(posted))))
            also = _also_posted(posted, copy, short_captions=False)
            if also:
                blocks.append("<b>Also posted</b>\n" + "\n".join("• " + _e(_plain(a)) for a in also))
            slot = _plain(_schedule_line(posted))
            if slot:
                blocks.append(_e(slot))
            return paginate(blocks, room)
        # Checks: what blocks first, then what is open, then the Summary's other notes, then what passed (the gate's
        # own words). Every note the Summary lists is here, so its "…and N more: Checks lists them all" is true
        # (QF-219: the voice, music and video-check notes it left off were nowhere in Checks).
        from .release import check_problems, plain_check   # D-12: each check by its plain name, never its key
        checks = (release or {}).get("checks") or []
        notes, found, _ = self._notes(view or {"run": ""}, payload, release)
        others = [n for n in notes if n not in found]
        noted = (f"📝 <b>Notes</b> · {len(others)}\n" + "\n".join("• " + _e(n) for n in others)) if others else ""
        if not checks:
            return paginate(["⚠️ Release checks unavailable for this version. Recheck the release gate from Summary."]
                            + ([noted] if noted else []), room)
        stop = evidence.blockers
        if stop:
            head = f"⛔ <b>Blocked</b> · {len(stop)} check{'s' if len(stop) != 1 else ''}\n"
            found_lines = [f"• {_e(plain_check(c['name']))}: {_e(p)}" for c in stop
                           for p in check_problems(c, surface=REVIEW)]
            whole = head + "\n".join(found_lines) + "\n" + blocked_options(stop)
            if visible_len(whole) <= room:
                blocks.append(whole)
            else:
                # rc-blockline round 2 (F5): what can be done stays on page 1, after the first blocking check and a
                # line of its finding; every finding follows whole on the pages after
                first = stop[0]
                line = cut(check_problems(first, surface=REVIEW)[0], ONE_LINE)
                lead = f"• {_e(plain_check(first['name']))}: {_e(line)}"
                others = [n for n in dict.fromkeys(plain_check(c["name"]) for c in stop[1:])
                          if n != plain_check(first["name"])]
                also = (f"\n• Also blocking: {_e(', '.join(others[:3]))}"
                        + (f" and {len(others) - 3} more" if len(others) > 3 else "")) if others else ""
                blocks.append(head + lead + also + "\n" + blocked_options(stop))
                blocks.append("⛔ <b>Blocking findings, in full</b>\n" + "\n".join(found_lines))
        rest = [c for c in checks if c.get("status") != "pass" and not any(c is s for s in stop)]
        if rest:
            blocks.append("⚠️ <b>Open, not blocking</b>\n"
                          + "\n".join(f"• {_e(plain_check(c['name']))}: {_e(p)}" for c in rest
                                      for p in check_problems(c, surface=REVIEW)))
        minor = [f"• {_e(plain_check(c['name']))}: {_e(p)}" for c in checks
                 for p in check_problems(c, "notes", surface=REVIEW)]
        if minor:
            blocks.append("<b>Minor findings</b>\n" + "\n".join(minor))
        if noted:
            blocks.append(noted)
        passed = list(dict.fromkeys(plain_check(c["name"]) for c in checks if c.get("status") == "pass"))
        if passed:
            blocks.append(f"✅ <b>Passed</b> · {len(passed)}\n" + _e(", ".join(passed)))
        return paginate(blocks, room)

    def _full_caption(self, view: dict[str, Any], run_id: str) -> str:
        """📄 Full caption on Edit text (QF-175): the current caption sent whole, once a prompt, as a message of its own
        (a code block: one tap copies it all) that leaves when the prompt does; a second tap says where it is."""
        if view.get("face") != "edit" or not self.waiting_input():
            return "The text prompt has closed. Tap Edit text again."
        if view.get("full_sent") == view.get("prompt"):
            return "The full caption is already below the panel."
        run = self.db.get_run(run_id) or {}
        payload = run.get("script_payload") or {}
        posted = ReviewEvidence.load(self.db, run_id, run).posted
        copy = (posted.get("copy") or {}) if isinstance(posted, dict) else {}
        current = _text_to_edit(posted, payload) or copy.get("reel.caption") or payload.get("caption") or ""
        if not current:
            return "There is no caption to copy."
        self._send_for_edit(view, (
            f"{CAPTION_HEAD}\n"
            f"<pre>{_e(current)}</pre>"))
        return "The full caption is below the panel. Copy it, edit it and send it."

    def _send_for_edit(self, view: dict[str, Any], text: str) -> None:
        """A text to copy and edit, sent below the panel until the prompt closes; noted on the view and in the
        settings, so _drop_edit_text takes it away."""
        until = float(view.get("input_until") or self.clock() + INPUT_SECONDS)
        bot = self.bot

        def send() -> None:   # outside the panel's lock: the layout keeps it until the prompt closes
            try:
                result = bot._api("sendMessage", data={"chat_id": bot.chat_id, "text": text, "parse_mode": "HTML",
                                                       "disable_web_page_preview": "true",
                                                       "disable_notification": "true"})
            except Exception as e:  # noqa: BLE001 - the tap was answered; the prompt still waits
                log.warning("Could not send the text to edit: %s", e)
                return
            mid = result.get("message_id") if isinstance(result, dict) else None
            if mid:
                bot.layout.keep_until(int(mid), until)
                self.db.set_setting(FULL_CAPTION_KEY, str(int(mid)))   # Cancel or the saved text takes it away
        view["full_sent"] = view.get("prompt")
        self._save(view)
        self._later(send)

    def _drop_edit_text(self) -> None:
        """D-10: the message Full caption sent leaves with the prompt it served (Cancel, or the new
        text taken), never left in the chat until the prompt's time runs out."""
        mid = self.db.get_setting(FULL_CAPTION_KEY)
        if mid and mid.isdigit():
            self.db.set_setting(FULL_CAPTION_KEY, "")
            self._later(lambda: self.bot.delete_message(int(mid)))

    def _reason_face(self, view, index, total, key, title, payload):
        regen = view.get("face") == "regen"
        if regen:
            from .telegram_bot import typical_run_seconds
            typical = typical_run_seconds()
            estimate = f" About {max(1, round(typical / 60))} min." if typical else ""
            head = f"🔄 <b>Make a new version?</b>\nPick what to change; that starts it.{estimate}"
        else:
            head = ("❌ <b>Reject this version?</b>\nPick what was wrong; that rejects it. Nothing is posted, and the "
                    "topic is set aside (restore it from the queue's “Can be restored” list).")
        left = max(0, int(float(view.get("face_until") or 0) - self.clock()))
        note = self._kept_note(view)   # rc86 A5: words typed at this step go with the reason picked
        kept = f"\n📝 Note kept: “{_e(cut(note, NOTE_SHOWN))}”" if note else ""
        text = (f"{self._head(index, total, 'sum')}\n{title}\n\n{head}{kept}\n"
                f"Expires in {max(1, (left + 59) // 60)} min")
        chips = [{"text": label, "callback_data": f"rvs:{key}:{code}"} for code, label in reason_labels().items()]
        rows = [chips[i:i + 2] for i in range(0, len(chips), 2)]
        if regen:
            rows.append([{"text": "Redo without a note", "callback_data": f"rvn:{key}"}])
        rows.append([{"text": "← Keep it", "callback_data": f"rvk:{key}"}])
        return text, rows, None

    # ---------------------------------------------------------- Telegram
    def _media(self, run_id, record, caption, picture) -> tuple[dict[str, Any], dict[str, Any]]:
        """(InputMedia, files): from the file_id when the file was uploaded before, else attached once."""
        from .telegram_state import review_matches
        if not review_matches(self.db, run_id, record.get("fingerprint"), record.get("files")):
            raise ValueError("The review files changed. Resend this review.")
        files: dict[str, Any] = {}
        if picture is not None:
            if not picture.get("sha256") or sha256_file(Path(picture["path"])) != picture["sha256"]:
                raise ValueError("The review picture changed. Resend this review.")
            media = {"type": "photo", "caption": caption, "parse_mode": "HTML"}
            if self._handle_of(picture.get("id"), picture["sha256"]):
                media["media"] = picture["id"]
            else:
                media["media"] = "attach://photo"
                files["photo"] = (Path(picture["path"]), picture["sha256"])
            return media, files
        media = {"type": "video", "caption": caption, "parse_mode": "HTML", "supports_streaming": True,
                 **(record.get("width_height") or {})}
        # A cached handle is used only when it is bound to the very bytes it stands for (the digest of the upload
        # that returned it): a damaged or swapped handle uploads the verified file again (TG G1 review, S1-11).
        if self._handle_of(record.get("video_id"), record["video_hash"]):
            media["media"] = record["video_id"]
        else:
            media["media"] = "attach://video"
            files["video"] = (Path(record["video"]), record["video_hash"])
        if self._handle_of(record.get("cover_id"), record.get("cover_hash")):
            media["cover"] = record["cover_id"]
        elif record.get("cover"):
            media["cover"] = "attach://cover"
            files["cover"] = (Path(record["cover"]), record["cover_hash"])
        return media, files

    def _handle_of(self, handle: str | None, digest: str | None) -> bool:
        """True when this Telegram file handle was returned for an upload of exactly these bytes."""
        from .telegram_state import get
        if not handle or not digest:
            return False
        try:
            return get(self.db, HANDLES, handle) == digest
        except ValueError:
            return False

    def _returned_matches(self, result, picture, record, sent: dict) -> bool:
        """Telegram's returned media is the media meant: a handle it returns that is bound to other bytes is not."""
        from .telegram_state import get
        if picture is not None:
            items, digest = (result.get("photo") or [])[-1:], picture["sha256"]
        else:
            items, digest = [result.get("video") or {}], record["video_hash"]
        for item in items:
            for handle in (item.get("file_unique_id"), item.get("file_id")):
                try:
                    known = get(self.db, HANDLES, handle) if handle else None
                except ValueError:
                    known = None
                if known is not None and known != digest:
                    return False
        return True

    @staticmethod
    def _remember(record, result, picture, sent: dict) -> list[tuple[str, str]]:
        """Save Telegram file IDs against the specific bytes used for this request; returns the handles to bind to
        their digests (only for bytes this request uploaded: `sent`, by attachment name)."""
        bound: list[tuple[str, str]] = []
        if picture is not None:
            sizes = result.get("photo") or []
            if sizes and "photo" in sent:
                for p in ((record.get("pictures") or []) + (record.get("covers") or [])
                          + ((record.get("carousel") or {}).get("pages") or [])):
                    if p.get("sha256") == picture["sha256"]:
                        p["id"] = sizes[-1].get("file_id")
                handles = (sizes[-1].get("file_id"), sizes[-1].get("file_unique_id"))
                bound += [(h, picture["sha256"]) for h in handles if h]
            return bound
        video = result.get("video") or {}
        if video.get("file_id") and "video" in sent:
            record["video_id"] = video["file_id"]
            bound += [(h, record["video_hash"]) for h in (video.get("file_id"), video.get("file_unique_id")) if h]
        covers = video.get("cover") or []
        if covers and "cover" in sent and record.get("cover_hash"):
            record["cover_id"] = covers[-1].get("file_id")
            handles = (covers[-1].get("file_id"), covers[-1].get("file_unique_id"))
            bound += [(h, record["cover_hash"]) for h in handles if h]
        return bound

    def _ack_media(self, view, mid, record, picture, result, *, keep=True, sent=None) -> bool:
        """Associate this message with the media Telegram accepted. Never bind a caption edit or an off-page run."""
        from .telegram_state import get, put, review_matches
        run_id, revision = view["run"], view["revision"]
        fingerprint, files = record["fingerprint"], record["files"]
        view["media_hash"] = record["video_hash"] if picture is None else picture["sha256"]
        sent = sent or {}
        verified = (review_matches(self.db, run_id, fingerprint, files)
                    and (picture is None or sha256_file(Path(picture["path"])) == picture["sha256"])
                    and self._returned_matches(result, picture, record, sent))
        # A photo page can carry forward a video already acknowledged for this revision (e.g. an ordered re-post).
        # It cannot establish the video binding for a new delivery.
        prior_key = f"{run_id}:{self.message()}"
        video_seen = picture is None or (self.view().get("revision") == revision
                                         and get(self.db, "review-card", prior_key) == fingerprint
                                         and get(self.db, "review-files", prior_key) == files)
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            pending = conn.execute("SELECT 1 FROM approvals WHERE run_id=? AND revision=? AND decision='pending'",
                                   (run_id, revision)).fetchone()
            if pending and verified:
                for handle, digest in self._remember(record, result, picture, sent):
                    put(self.db, HANDLES, handle, digest, conn=conn)
                put(self.db, STATE, run_id, record, conn=conn)
                if video_seen:
                    put(self.db, "review-card", f"{run_id}:{mid}", fingerprint, files=files, conn=conn)
                    put(self.db, "review-assets", run_id, record["assets"], conn=conn)
                    if keep:
                        self.db.bind_review_message(run_id, revision, mid, conn=conn)
            if pending and keep and not (verified and video_seen):
                # The message was edited, but the uploaded bytes could not be verified. Old proof at this ID
                # must not become usable again if someone restores the original files on disk.
                conn.execute("UPDATE approvals SET telegram_message_id=NULL WHERE run_id=? AND telegram_message_id=?",
                             (run_id, mid))
                put(self.db, "review-card", f"{run_id}:{mid}", None, conn=conn)
            put(self.db, "message-run", f"{self.bot.chat_id}:{mid}", run_id, conn=conn)
            if keep:
                # The old run is still in the pager. It can decide again when its own media is on screen.
                conn.execute("UPDATE approvals SET telegram_message_id=NULL WHERE telegram_message_id=? "
                             "AND run_id<>? AND decision='pending'", (mid, run_id))
                self._save(view, mid, conn=conn)
            else:
                put(self.db, "review-layout-copy", mid, view, conn=conn)
        if keep:
            self._sync_input(view)
        if pending and verified and video_seen and keep:
            self.bot.review_delivered(run_id)
        return verified

    def _call(self, method: str, data: dict[str, Any], files: dict[str, tuple[Path, str]]) -> Any:
        from contextlib import ExitStack
        from .telegram_state import reviewed_upload
        with ExitStack() as stack:
            handles = {name: stack.enter_context(reviewed_upload(path, digest))
                       for name, (path, digest) in files.items()}
            return self.bot._api(method, timeout=300 if files else 30, data=data,
                                 **({"files": handles} if handles else {}))

    def _replace_uncertain(self, mid: int, view: dict[str, Any]) -> bool:
        """An edit may have reached Telegram. Retire the ambiguous controls and obtain a positive video receipt."""
        from .telegram_state import put
        approved = self.approved(view)   # no review waits on it, so none is lost with this card
        with self.db._conn() as conn:
            conn.execute("UPDATE approvals SET telegram_message_id=NULL "
                         "WHERE telegram_message_id=? AND decision='pending'", (mid,))
            conn.execute("DELETE FROM telegram_transport WHERE namespace=? AND key=?", (JOURNAL, str(mid)))
            self._save({**self.view(), "revision": None, "input": None}, mid, conn=conn)
            put(self.db, "message-run", f"{self.bot.chat_id}:{mid}", None, conn=conn)
        self._disarm()
        run_id = view["run"]
        try:
            new = self._send(self._summary_view(view, run_id))
        except (ValueError, OSError) as error:
            log.warning("Could not verify the replacement review video: %s", error)
            new = None
        if new:
            self.bot.delete_message(mid)
        elif not approved:
            self._later(lambda: self.bot._review_undelivered(run_id, "The displayed video could not be verified."))
        return bool(new)

    @_serial
    def copy_send(self) -> int | None:
        """The panel sent again as it is (the ordered re-post, UI-01f): from the file ids, so nothing is uploaded;
        the caller swaps the slot to it and rebinds the reviews."""
        view = self.view()
        pager = self.pager(view)
        if not pager:
            return None
        if view.get("run") not in pager:
            view = self._summary_view(view, pager[0])
        return self._send(view, keep=False)

    def _send(self, view: dict[str, Any], keep: bool = True) -> int | None:
        """The panel's message: born last, under the dashboard and any progress panel, silently (the push alert
        rings for it)."""
        if self._not_here():
            return None
        run_id = view["run"]
        record = self.record(run_id) or {}
        view = {**view, "revision": record.get("revision"), "number": self.number()}
        view["stands"] = self._stands(view) if self.approved(view) else None
        caption, rows, picture = self.face(view)
        if not caption:
            return None
        media, files = self._media(run_id, record, caption, picture)
        kind = media["type"]
        data = {"chat_id": self.bot.chat_id, "caption": caption, "parse_mode": "HTML", "disable_notification": "true",
                "reply_markup": json.dumps({"inline_keyboard": rows})}
        if kind == "video":
            data.update(supports_streaming="true", **{k: v for k, v in media.items() if k in ("width", "height")})
            if "video" not in files:
                data["video"] = media["media"]          # its file id: no upload
            if "cover" in media:
                data["cover"] = media["cover"]          # a file id, or attach://cover with the file
        elif "photo" not in files:
            data["photo"] = media["media"]
        try:
            result = self._call("sendVideo" if kind == "video" else "sendPhoto", data, files)
        except Exception as e:  # noqa: BLE001 - the review stays in the pager; a Resend delivers it again
            log.warning("Could not send the review panel: %s", e)
            return None
        mid = result.get("message_id") if isinstance(result, dict) else None
        if not mid:
            return None
        self.bot._record_kind(mid, media=True)
        view.update(sent_at=self.clock(), shown_at=self.clock(), media=kind)
        verified = self._ack_media(view, mid, record, picture, result, keep=keep, sent=files)
        from .layout_repost import chat_scope, seen
        seen(self.db, mid, chat_scope(self.bot))
        if not verified and not keep:
            self.bot.delete_message(mid)
        return int(mid) if verified else None

    def draw(self, media: bool = False, *, view: dict[str, Any] | None = None) -> bool:
        """Draws the face in view: its caption and keyboard in place, or its media too (paging, Pictures) with
        editMessageMedia from the file id. With no review left the panel is deleted. Renderer only."""
        from .telegram_bot import TelegramEditUncertain
        if self._not_here():
            return False
        mid = self.message()
        previous = self.view()
        view = dict(previous if view is None else view)
        pager = self.pager(view)
        if not pager:
            if mid:
                self.close()
            return False
        if view.get("run") not in pager:
            # The review shown left (decided, timed out): the next one in the same place, or the last.
            old = view.get("index") or 1
            view = self._summary_view(view, pager[min(len(pager), max(1, int(old))) - 1])
        record = self.record(view["run"]) or {}
        if not has_delivery_manifest(record):
            # Older panels did not bind the displayed bytes. They can recover through an explicit new delivery.
            reason = "This review needs a fresh delivery to verify its video."
            run_id = view["run"]
            self._later(lambda: self.bot._review_undelivered(run_id, reason))
            if mid and previous.get("run") == run_id:
                key = self.db.run_key(run_id)
                self.bot._api("editMessageCaption", data={"chat_id": self.bot.chat_id, "message_id": mid,
                              "caption": reason, "reply_markup": json.dumps({"inline_keyboard": [
                                  [{"text": "Resend for review", "callback_data": f"resend:{key}"}]]})})
            return False
        if previous.get("run") != view["run"] or previous.get("revision") != record.get("revision"):
            view = self._summary_view(view, view["run"])
            media = True
        view["revision"] = record.get("revision")
        view["index"] = pager.index(view["run"]) + 1
        view["number"] = self.number()
        view["stands"] = self._stands(view) if self.approved(view) else None
        caption, rows, picture = self.face(view)
        kind = "photo" if picture is not None else "video"
        media = media or kind != previous.get("media")
        view["media"] = kind
        markup = json.dumps({"inline_keyboard": rows})
        if not mid:
            try:
                return bool(self._send(view))
            except Exception as e:  # noqa: BLE001 - a failed draw keeps the panel as it was
                log.warning("Could not draw the review panel: %s", e)
                return False
        if self._journaled(mid):
            # An earlier edit of this message was interrupted (a restart while it was in flight): what it shows is
            # not known, so it is replaced by a fresh, acknowledged delivery before anything is drawn on it.
            return self._replace_uncertain(mid, view)
        # An edit that changes what the message's controls mean (another video, another question) first suspends
        # them, durably: until Telegram's answer is known, no saved button decides anything (TG G1 review, S1-1).
        changes = media or _control_revision(previous) != _control_revision(view) or previous.get("run") != view["run"]
        if changes:
            self._suspend(mid, previous)
        restore = None   # what the message's controls are once the edit's outcome is known (None: unbound)
        try:
            if media:
                spec, files = self._media(view["run"], record, caption, picture)
                result = self._call("editMessageMedia", {"chat_id": self.bot.chat_id, "message_id": mid,
                                                         "media": json.dumps(spec), "reply_markup": markup}, files)
                if not isinstance(result, dict) or result.get("message_id") != mid:
                    if isinstance(result, dict) and result.get("message_not_modified"):
                        fields = ("run", "revision", "tab", "sub", "face", "prompt")
                        same_page = all(previous.get(k) == view.get(k) for k in fields)
                        digest = record["video_hash"] if picture is None else picture["sha256"]
                        if same_page and previous.get("media_hash") == digest:
                            restore = previous
                            return True
                        return self._replace_uncertain(mid, view)
                    self._replace_uncertain(mid, previous if previous.get("run") in pager else view)
                    return False
                view["shown_at"] = self.clock()
                return self._ack_media(view, mid, record, picture, result, sent=files)
            result = self.bot._api("editMessageCaption", data={
                "chat_id": self.bot.chat_id, "message_id": mid, "caption": caption,
                "parse_mode": "HTML", "reply_markup": markup})
            if not isinstance(result, dict) or not (result.get("message_id") == mid
                                                    or result.get("message_not_modified")):
                self._replace_uncertain(mid, view)
                return False
            view["shown_at"] = self.clock()   # the card stands still from here (_still)
            if view.pop("refused", None):   # Telegram takes its edits again: the item that asked for a Resend is done
                run_id = view["run"]
                self._later(lambda: self.bot.review_delivered(run_id))
            self._save(view, mid)
            restore = view
            return True
        except TelegramEditUncertain:
            self._replace_uncertain(mid, previous if previous.get("run") in pager else view)
            return False
        except Exception as e:  # noqa: BLE001 - a failed draw keeps the panel as it was
            reason = str(e).lower()
            if "message to edit not found" in reason or "message_id_invalid" in reason:
                # Missing (deleted by hand, a Clear history): the layout is posted again from this panel down
                # (design §5.3), or, outside the renderer, sent again at the bottom where it belongs.
                log.warning("The review panel is gone (%s); posting it again in order.", e)
                from .telegram_layout import drop_slot
                drop_slot(self.db, SLOT)
                self._settle(mid, None)
                return bool(self._send(view))
            # A definite refusal on every attempt: Telegram still shows what it showed, with its controls
            log.warning("Could not draw the review panel: %s", e)
            restore = previous
            return False
        except BaseException:
            changes = False   # stopped mid-edit: the journal stays, and the next start delivers the panel afresh
            raise
        finally:
            if changes:
                self._settle(mid, restore)

    # ---------------------------------------------------------- the edit journal
    def _journaled(self, mid: int) -> bool:
        from .telegram_state import get_record
        return get_record(self.db, JOURNAL, mid) is not None

    def _suspend(self, mid: int, previous: dict[str, Any]) -> None:
        """Before an edit that changes what this message's controls mean: journal it and unbind its pending
        review, in one transaction, so a crash or a lost answer leaves no saved button able to decide."""
        from .telegram_state import put
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            put(self.db, JOURNAL, mid, {"run": previous.get("run"), "revision": previous.get("revision"),
                                        "at": time.time()}, conn=conn)
            conn.execute("UPDATE approvals SET telegram_message_id=NULL WHERE telegram_message_id=? "
                         "AND decision='pending'", (mid,))

    def _settle(self, mid: int, restore: dict[str, Any] | None) -> None:
        """The edit's outcome is known: the journal goes, and the controls of `restore` (the page Telegram shows
        now, when it is known) are bound again, only while its review still matches the card proof at this ID."""
        from .telegram_state import get
        run_id, revision = (restore or {}).get("run"), (restore or {}).get("revision")
        record = self.record(run_id) if run_id else None
        # The stored proof, not a fresh hash of every file on each redraw: a decision hashes the files itself (_decide)
        proof = bool(record and revision is not None and record.get("revision") == revision
                     and get(self.db, "review-card", f"{run_id}:{mid}") == record.get("fingerprint"))
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM telegram_transport WHERE namespace=? AND key=?", (JOURNAL, str(mid)))
            if proof and self.message() == mid:
                self.db.bind_review_message(run_id, revision, mid, conn=conn)

    def recover_interrupted(self) -> bool:
        """At start-up and on the reaper's round: a panel whose edit was interrupted is delivered afresh."""
        mid = self.message()
        if not mid or not self._journaled(mid):
            return False
        view = self.view()
        pager = self.pager(view)
        if not pager:
            self._settle(mid, None)
            return False
        if view.get("run") not in pager:
            view = self._summary_view(view, pager[0])
        return self._replace_uncertain(mid, view)

    def close(self) -> None:
        """No review left: the panel goes (design §6.5)."""
        from .telegram_layout import drop_slot
        mid = self.message()
        if mid:
            self.bot.delete_message(mid)
        drop_slot(self.db, SLOT)
        self._disarm()

    @_serial
    def refresh(self) -> bool:
        """The pager changed elsewhere (a decision from the command line, a timeout): drawn again."""
        if not self.message():
            return False
        return self.draw()

    # ---------------------------------------------------------- typed input
    def _arm(self, view: dict[str, Any], user: str, seconds: float) -> None:
        view["input"] = {k: view[k] for k in ("run", "revision", "face", "prompt")}
        view["input"]["user"] = user
        view["input_until"] = self.clock() + seconds

    def _sync_input(self, view: dict[str, Any]) -> None:
        """Only an acknowledged input prompt takes ownership of the next message."""
        prompt = self._input_prompt(view)
        if not prompt:
            self._disarm()
            return
        deadline = view["input_until"]
        waiting = self.bot._awaiting
        if waiting == (INPUT, deadline):
            return
        if waiting and waiting[0] != INPUT and float(waiting[1]) > self.clock():
            from .own_time import waits_for
            text = (f"⌨️ {_e(waits_for(waiting[0]))} is no longer waiting for your text: the review panel asked for it "
                    "instead.")
            from .telegram_ui import HOME
            self._later(lambda: self.bot.show_dashboard(text, [[HOME]]))   # never a screen with no way home
        self.bot._awaiting = (INPUT, deadline)

    def _input_prompt(self, view: dict[str, Any], user: str | None = None) -> dict[str, Any] | None:
        prompt = view.get("input")
        if (isinstance(prompt, dict) and prompt.get("user") and (user is None or prompt["user"] == user)
                and self.clock() < float(view.get("input_until") or 0)
                and all(prompt.get(k) == view.get(k) for k in ("run", "revision", "face", "prompt"))):
            return prompt
        return None

    def _disarm(self) -> None:
        waiting = self.bot._awaiting
        if waiting and waiting[0] == INPUT:
            self.bot._awaiting = None

    def waiting_input(self, user: str | None = None) -> dict[str, Any] | None:
        waiting = self.bot._awaiting
        if waiting and waiting[0] == INPUT and float(waiting[1]) > self.clock():
            return self._input_prompt(self.view(), user)
        return None

    def armed(self, user: str | None = None) -> bool:
        return self.waiting_input(user) is not None

    @_serial
    def cancelled_by(self, command: str) -> None:
        """Another input took the place of this panel's (a bare /ask): the panel says so and restores its face."""
        view = self.view()
        if view.get("face") in ("edit", "words", "noted"):
            leaving = view.get("face") == "noted"
            view.update(face=None, input=None, notice=f"Your text is now for /{command}, not this review.")
            if view.get("tab") == "pst" and leaving:
                view["tab"] = "sum"
            self.draw(view=view)

    @_serial
    def passed_by(self, command: str) -> None:
        """rc92: a command was typed while this panel waits for words: it says that nothing
        was sent to it, and waits on."""
        view = self.view()
        view["notice"] = f"You sent /{command}. Nothing was sent here; it still waits for your words."
        self.draw(view=view)

    @_serial
    def say(self, words: str) -> None:
        """A line under the face in view (UI-01g: a screen asked for from this panel could not be opened)."""
        if not self.message():
            return
        view = self.view()
        view["notice"] = words
        self.draw(view=view)

    @_serial
    def typed_photo(self) -> None:
        view = self.view()
        view["notice"] = "That was a photo; type the text instead."
        self.draw(view=view)

    @staticmethod
    def _words(text: str) -> str:
        """What was typed for the caption, without the lines the bot put over it: the whole message of Full caption
        copied instead of its text brought "LIVE BOT · …" and its heading into the caption (rc92)."""
        from .bot_identity import without_first_line
        from .notifications import plain
        for head in plain(CAPTION_HEAD).split("\n"):
            text = without_first_line(text).lstrip()
            if text.startswith(head):
                text = text[len(head):].lstrip()
        return text

    @_serial
    def typed(self, text: str, command_handler, prompt: dict[str, Any], reply: dict[str, Any] | None = None) -> bool:
        """The operator's text answers the panel's armed input. Returns True when it was taken."""
        view = self.view()
        if prompt != self.waiting_input(prompt["user"]):
            return False
        purpose, run_id, revision = prompt["face"], prompt["run"], prompt["revision"]
        if purpose == "edit":
            text = self._words(text)
        message_id = self.message()
        if reply:
            from .notifications import plain
            from .telegram_state import decode
            caption = plain(reply.get("caption") or "")
            if reply.get("message_id") != message_id and not caption.startswith("🎬 Review "):
                return False
            expected = f"{self.db.run_key(run_id)}:{_control_revision(view)}"
            keyboard = (reply.get("reply_markup") or {}).get("inline_keyboard")
            same_prompt = (any(decode(self.db, b.get("callback_data", "")) in {f"rvc:{expected}", f"rvd:{expected}"}
                               for row in keyboard for b in row) if keyboard else caption == self._delivered(view))
            if reply.get("message_id") != message_id or not same_prompt:
                self.bot.keep_words()   # rc92: words this review does not take stay in the chat
                self.say("That reply was for an earlier review. Send your text on the current prompt.")
                return True
        approval = self.db.get_approval(run_id) or {}
        self._disarm()
        expected_decision = view.get("decision") if purpose == "noted" else "pending"
        decision_mid = prompt.get("decided_on", message_id) if purpose == "noted" else message_id
        if (not message_id or approval.get("revision") != revision or approval.get("decision") != expected_decision
                or approval.get("telegram_message_id") != decision_mid):
            self.bot.keep_words()
            self._toast_into(view, CHANGED_REVIEW)
            return True
        key = self.db.run_key(run_id)
        from .improve import record_reason
        said = text if len(text) <= 60 else text[:59].rsplit(" ", 1)[0] + "…"
        if purpose == "edit":
            mid = self.bot.keep_words()   # it leaves once the check has passed; a refused text is not typed again
            if command_handler is None:   # nothing here can apply it: said, never consumed in silence (TG G1 F4)
                self._toast_into(view, "Edit text works while the bot is running; your text was not applied.")
                return True
            view.update(face="got", said=said, input=None, notice=None, drawn_by=self._process())
            self.draw(view=view)
            self._drop_edit_text()

            def check() -> None:   # the fact check of the new text can take a while: not under the panel's lock
                reply = self._edited(command_handler, f"{key}@{revision} {text}")
                if str(reply or "").startswith("✅"):
                    self.bot.drop_words(mid)
                self._edit_result(run_id, revision, reply)
            self._later(lambda: self._edit_beside(run_id, revision, check))
            return True
        if purpose == "words":
            decision = view.get("decision") or "rejected"
            if self._no_more_versions(view, run_id, decision):   # rc86 A1: typed, as tapped
                self.bot.keep_words()
                return True
            if not self._decide(view, message_id, decision, f"telegram:{prompt['user']}"):
                self.bot.keep_words()
                self._toast_into(view, "This review is no longer waiting for a decision.")
                return True
            record_reason(self.db, run_id, "other", decision, text)
            self._after_decision(run_id, decision, "other")
            view.update(face=None, input=None, notice=None)
            self.draw(view=view, media=True)
            return True
        if purpose == "noted":
            feedback = json.loads(self.db.get_setting(f"decision_reason:{run_id}") or "{}")
            record_reason(self.db, run_id, feedback.get("reason") or view.get("reason") or "other",
                          feedback.get("decision") or view.get("decision") or "",
                          "\n".join(t for t in (feedback.get("text") if view.get("kept") else "", text) if t))
            view.update(face=None, input=None, notice=None, kept=None)
            self.draw(view=view, media=True)
            return True
        return False

    def _delivered(self, view: dict[str, Any]) -> str:
        """The face's caption as Telegram shows it (after the bot's formatter), in plain text."""
        from .notifications import plain
        from .telegram_presentation import format_payload
        shown = format_payload("editMessageCaption", {"caption": self.face(view)[0], "parse_mode": "HTML"})
        return plain(shown["caption"])

    @staticmethod
    def _edited(command_handler, args: str) -> str:
        """The edit's answer. Whatever stops it is an answer too, so the panel gets its buttons back (rc90 F2)."""
        from .operator_jobs import JobCancelled, refusal_of
        try:
            reply = command_handler("edittext", args)
        except JobCancelled:   # Cancel job: _edit_beside says it
            raise
        except Exception as e:  # noqa: BLE001 - said in plain words; the details are the log's
            log.exception("An edit from the review panel did not finish")
            why = refusal_of(e)
            return f"❌ Not changed: {_e(why)}" if why else EDIT_FAILED
        return str((reply[0] if isinstance(reply, tuple) else reply) or "")

    def _edit_beside(self, run_id: str, revision: int, check) -> None:
        """An edit is checked for up to about a minute: it runs as an operator job, so every
        other tap is answered meanwhile. One at a time for a review; a second is refused in words."""
        key = self.db.run_key(run_id)
        answered = []

        def work() -> None:
            check()
            answered.append(True)

        def complete(job, _result):
            if not answered:   # cancelled in Jobs, or stopped
                self._edit_result(run_id, revision, "❌ Not changed: the edit was cancelled."
                                  if job.get("state") == "cancelled" else EDIT_FAILED)
            return True
        try:
            self.bot.jobs.submit(self.bot._background(), "Editing text", work, complete, resource=f"edittext:{key}")
        except ValueError as e:
            log.info("The edit of %s was not started: %s", run_id, e)
            busy = any(job.get("resource") == f"edittext:{key}" for job, _event in list(self.bot.jobs.active.values()))
            self._edit_result(run_id, revision, EDIT_BUSY if busy else
                              "❌ Not changed: too many jobs are waiting. Send it again when one has finished.")

    @_serial
    def _edit_result(self, run_id: str, revision: int, reply: str) -> None:
        """After Edit text: a copy delivered again shows its Summary (deliver did it); one that was not (refused, or
        the same words) says why on Posts. A refusal's list of claims is left to Posts, which shows every one from
        the run (rc87: the notice was the reply cut at 300 characters, so one claim at most); its line before them is
        whole in itself. The owner may have gone on meanwhile, or the panel closed: said there too, never lost."""
        after = self.view()
        if after.get("run") == run_id and after.get("revision") == revision and after.get("face") == "got":
            from .notifications import clip, plain
            said = plain(reply or "").split("\n• ", 1)[0]
            after.update(face=None, tab="pst", sub=1, notice=clip(said, 300) or None)
            self.draw(view=after)
        elif reply and not reply.startswith("✅"):   # said under what is open now
            from .notifications import clip, plain
            words = f"Run #{self.db.run_key(run_id)}: " + clip(plain(reply).split("\n• ", 1)[0], 250)
            if self.message():
                self.say(words)
            else:
                self._later(lambda: self.bot.notify(_e(words), transient=True, record_alert=False, group="studio"))

    REFUSED = "Not decided: this copy is not verified or changed, or the review has closed. Resend it for review."

    def _refused_decision(self, view: dict[str, Any]) -> str:
        """A decision the review refused: the toast, and the panel redrawn with the Resend for review it names. The
        view is read again first: one that changed meanwhile (a prompt replaced) is kept as it is now, never drawn
        over with the one this tap read."""
        current = self.view()
        if current.get("run") == view.get("run") and current.get("revision") == view.get("revision"):
            current.update(notice=self.REFUSED, resend=[current.get("run"), current.get("revision")])
            self.draw(view=current)
        return self.REFUSED

    @staticmethod
    def _kept_note(view: dict[str, Any]) -> str:
        """rc86 A5: the words typed at this review's reason step (reason_note), for the version in view."""
        note = view.get("note")
        if isinstance(note, dict) and all(note.get(k) == view.get(k) for k in ("run", "revision")):
            return str(note.get("text") or "")
        return ""

    @_serial
    def reason_note(self, text: str, reply: dict[str, Any] | None = None) -> bool:
        """rc86 A5: plain text (or a reply to this panel) while a reason step is open is that decision's note: kept
        with the review, shown on the face, and saved with the reason picked. It was deleted with "Type a command, or
        use the buttons." (a reply became an /ask question). Returns True when the text was taken. Typing gives the
        step its five minutes again; a second message is added to the first."""
        view = self.view()
        message_id = self.message()
        if (not message_id or view.get("face") not in ("reject", "regen") or view.get("revision") is None
                or self.clock() >= float(view.get("face_until") or 0)):
            return False
        if reply is not None and self.bot._current_panel(reply.get("message_id")) != message_id:
            return False
        view["note"] = {"run": view.get("run"), "revision": view.get("revision"),
                        "text": "\n".join(t for t in (self._kept_note(view), text.strip()) if t)}
        view["face_until"] = self.clock() + REASON_SECONDS
        self.draw(view=view)
        return True

    def _no_more_versions(self, view: dict[str, Any], run_id: str, wanted: str = "regenerate") -> str | None:
        """rc86 A1: a Regenerate on a video that has had every new version it may have is refused before anything
        is decided: the face says so (it goes back to the Summary by its button, or by itself like a reason step),
        the review stays open and nothing is queued. Returns the toast, or None when a new version can be made."""
        from .control import NO_MORE_VERSIONS, regeneration_limit_reached
        if wanted != "regenerate" or not regeneration_limit_reached(self.db, run_id):
            return None
        self._disarm()
        view.update(run=run_id, tab="sum", face="limit", face_until=self.clock() + REASON_SECONDS, input=None,
                    notice=None, opened=self.clock())
        self.draw(view=view, media=view.get("media") == "photo")
        return NO_MORE_VERSIONS

    def _timed_out(self, view: dict[str, Any], action: str, run_id: str | None, message_id, stamp) -> str | None:
        """rc86 A5: the button ("Reject" / "Regenerate") that opens again the reason step this tap answers, when the
        tap is late for that step and for no other cause: the step is still drawn past its time, or the panel's
        clock restored it (tick kept its stamp). None for anything else (a changed review says so itself)."""
        if (action not in {"rvs", "rvn", "rvk"} or not stamp or message_id != self.message()
                or run_id != view.get("run") or stamp.count(".") != 2):
            return None
        late = (self.clock() >= float(view.get("face_until") or 0) if stamp == _control_revision(view)
                else not view.get("face") and stamp == view.get("timed_out"))
        return REASON_VERBS.get(stamp.split(".")[1]) if late else None

    def _toast_into(self, view: dict[str, Any], words: str) -> None:
        view.update(face=None, input=None, notice=words)
        self.draw(view=view)

    # ---------------------------------------------------------- decisions
    class _ApprovalHeld(Exception):
        """The operator needs current release checks and posting copy to approve."""

    def _decide(self, view: dict[str, Any], mid: int, decision: str, by: str) -> bool:
        from .telegram_layout import SLOT_PREFIX
        from .telegram_state import card_matches
        run_id = view["run"]
        if not mid or not card_matches(self.db, run_id, mid):
            return False
        # A different renderer can change the prompt while the video is being hashed. Compare the acknowledged
        # view again in the transaction that decides, including the deadline at the point of consumption.
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT payload FROM telegram_cards WHERE card_id=? AND message_id=?",
                               (SLOT_PREFIX + SLOT, mid)).fetchone()
            shown = json.loads(row[0]) if row else {}
            if shown.get("run") != run_id or _control_revision(shown) != _control_revision(view):
                return False
            until = (shown.get("input_until") if shown.get("face") == "words" else
                     shown.get("face_until") if shown.get("face") in {"reject", "regen"} else None)
            if until is not None and self.clock() >= until:
                return False
            if decision == "approved":
                evidence = ReviewEvidence.load(self.db, run_id)
                if evidence.hold:
                    tab = "Posts" if evidence.posted.get("error") else "Checks"
                    raise self._ApprovalHeld(f"{evidence.hold}. Open {tab} for details.")
            decided = self.db.decide_telegram_review(run_id, mid, decision, by, revision=view["revision"], conn=conn)
            if decided and decision == "approved":
                # In the same transaction the card becomes this approval's: an edit Telegram refuses, a crash or a
                # restart leaves it approved, and the panel's clock draws it (tick)
                self._save({**shown, "approved": run_id, "back": None, "ended": None, "notice": None,
                            "opened": self.clock()}, mid, conn=conn)
            return decided

    def undo_until(self, run_id: str) -> float | None:
        """When the decided item's Undo ends, as it is enforced: for an Approve whose slot is booked, 15 minutes
        before the slot (Posting's cancel then takes the booking back); until the booking exists, the end of the
        UI-02 Undo window (db.undo_review_decision's limit), before the worker acts on the decision. The slot the
        review showed is not booked yet, so its time is no Undo deadline (QF-191: 225 minutes were shown and the
        Undo was refused at minute 12)."""
        from datetime import datetime

        from .telegram_bot import undo_until
        lead = float(config.REVIEW_APPROVE_UNDO_LEAD_MINUTES) * 60
        approval = self.db.get_approval(run_id) or {}
        if approval.get("decision") == "approved":
            booked = [p for p in self.db.list_scheduled_posts(("pending",), run_id=run_id) if p["kind"] == "reel"]
            if booked:
                try:
                    return datetime.fromisoformat(booked[0]["due_at"]).timestamp() - lead
                except (TypeError, ValueError):
                    return None
        if float(config.REVIEW_UNDO_MINUTES) <= 0:
            return None
        return undo_until(approval)

    def _after_decision(self, run_id: str, decision: str, reason: str | None = None) -> None:
        """The decided review's item (design §6.5): "✅ Approved" with Undo until 15 minutes before its slot,
        "❌ Rejected" with Undo for the Undo window, or "🔄 New version" (its progress panel follows)."""
        from . import notifications as notes
        from . import publishable
        from .local_time import show
        label = self.db.run_label(run_id)
        key = self.db.run_key(run_id)
        until = self.undo_until(run_id)
        undo = [{"text": "Undo approval" if decision == "approved" else "Undo", "callback_data": f"rvua:{key}"}] \
            if until and until > self.clock() and decision in ("approved", "rejected") else []
        then = f"Undo until {show(until, '%H:%M %Z')}." if undo else ""
        if decision == "approved":
            posted = publishable.shown_record(self.db, run_id)
            body = "\n".join(x for x in (self._posting_line(posted), then) if x)
            notes.post(self.db, notes.INFO, f"posted:{run_id}", "Approved", body, emoji="✅", subject=label,
                       actions=undo, run=run_id, replace=True)
        elif decision == "rejected":
            said = reason_labels().get(reason or "", "")
            body = ("Nothing was posted." + (f" Reason: {said}." if said else "")
                    + (f"\n{then} Then the topic is set aside." if then else " The topic is set aside."))
            notes.post(self.db, notes.INFO, f"rejected:{run_id}", "Rejected", body, emoji="❌", subject=label,
                       actions=undo, run=run_id, replace=True)
        elif decision == "regenerate":
            said = reason_labels().get(reason or "", "")
            notes.post(self.db, notes.INFO, f"regen:{run_id}", "New version", (f"Your note: {said}. " if said else "")
                       + "Its progress panel follows.", emoji="🔄", subject=label, run=run_id, replace=True)
        self._kick()

    @staticmethod
    def _posting_line(posted: dict[str, Any]) -> str:
        """What the Approve does, from the copy record the card showed (QF-43): its slot, at once, or a dry run."""
        from datetime import datetime

        from . import post_schedule
        if not posted or posted.get("error"):
            return ""
        if posted.get("slot"):
            try:
                why = f" ({posted['slot_reason']})" if posted.get("slot_reason") else ""
                return f"Posts {post_schedule.fmt(datetime.fromisoformat(str(posted['slot'])))}{why}."
            except (TypeError, ValueError):
                return ""
        if posted.get("posting") == "dry_run":
            return "Dry run: nothing is posted."
        return "Posts once the Undo window has passed." if float(config.REVIEW_UNDO_MINUTES) > 0 else "Posting now."

    @_serial_record
    def booked(self, run_id: str) -> None:
        """The Approve booked its slot: the "✅ Approved" item says when it posts, and keeps Undo until 15 minutes
        before it."""
        from datetime import datetime

        from . import notifications as notes
        from . import post_schedule
        from .local_time import show
        booked = [p for p in self.db.list_scheduled_posts(("pending",), run_id=run_id) if p["kind"] == "reel"]
        if not booked:
            return
        try:
            when = post_schedule.fmt(datetime.fromisoformat(booked[0]["due_at"]))
        except (TypeError, ValueError):
            return
        until = self.undo_until(run_id)
        undo = until and until > self.clock()
        notes.post(self.db, notes.INFO, f"posted:{run_id}", "Approved", f"Posts {when}."
                   + (f"\nUndo until {show(until, '%H:%M %Z')}." if undo else ""), emoji="✅",
                   subject=self.db.run_label(run_id), run=run_id, replace=True, ring=False,
                   actions=[{"text": "Undo approval", "callback_data": f"rvua:{self.db.run_key(run_id)}"}] if undo else [])
        self._kick()
        self._later(lambda: self.redraw_approved(run_id))   # its card: the booked time, and Undo until near it

    @_serial_record
    def remind(self, run_id: str, closes: float) -> None:
        """Half an hour into the wait: the reviews item rings once more, "⏰ Review closes 16:40 · Petra" (design
        §6.5: the reminder message is retired)."""
        from . import notice_conditions
        from . import notifications as notes
        from .local_time import show
        notice_conditions.sync(self.db)
        line = notes.clip(f"⏰ Review closes {show(closes, '%H:%M %Z')} · {self.db.run_name(run_id)}", 38)
        with self.db._conn() as conn:
            conn.execute("UPDATE notifications SET push_pending = 1, alert = ? WHERE dedupe_key = ? AND state = 'open'",
                         (line, notice_conditions.PREFIX + "reviews"))   # the alert keeps its ⏰ (design §9)
        self._kick()

    @_serial_record
    def claimed(self, run_id: str) -> None:
        """The worker acts on the decision now (main.undone_before_acting): an Undo that can no longer work leaves
        the item. A booked Approve keeps it until 15 minutes before its slot (the tick removes it then)."""
        until = self.undo_until(run_id)
        if until and until > self.clock() and (self.db.get_approval(run_id) or {}).get("decision") == "approved":
            from . import publishable
            if publishable.shown_record(self.db, run_id).get("posting") == "slot":
                return
        self._drop_undo(run_id)
        self._later(lambda: self.redraw_approved(run_id))

    def _drop_undo(self, run_id: str) -> None:
        from . import notifications as notes
        for prefix in ("posted:", "rejected:"):
            with self.db._conn() as conn:
                row = conn.execute("SELECT * FROM notifications WHERE dedupe_key = ? AND state = 'open' ORDER BY id DESC LIMIT 1",
                                   (prefix + run_id,)).fetchone()
            if not row:
                continue
            item = dict(row)
            actions = [a for a in json.loads(item.get("actions") or "[]") if not str(a.get("callback_data", "")).startswith("rvua:")]
            body = re.sub(r"\n?Undo until [^.]*\.( Then the topic is set aside\.)?", lambda m: " The topic is set aside." if m.group(1) else "",
                          item.get("body") or "").strip()
            notes.post(self.db, item["section"], item["dedupe_key"], item["title"], body, emoji=item.get("emoji") or "",
                       subject=item.get("subject") or "", actions=actions, run=run_id, replace=True, ring=False,
                       keep_time=True)   # UI-01g: losing its Undo is not news; its time stays the decision's
        self._kick()

    @_serial
    def tick(self, now: float | None = None) -> None:
        """The panel's own clock (the renderer's reaper round): a reason step restores itself after 5 minutes, a
        note's time ends, an input expires, a decided item and an approved card lose their Undo when its time is up,
        and the pager follows decisions made elsewhere."""
        now = self.clock() if now is None else now
        if self.recover_interrupted():
            return
        view = self.view()
        changed = False
        if view.get("face") in ("reject", "regen", "limit") and now >= float(view.get("face_until") or 0):
            if view.get("face") != "limit":   # rc86 A5: its buttons then answer "timed out", not "changed"
                verb = REASON_VERBS[view["face"][:3]]
                view.update(timed_out=_control_revision(view),
                            notice=f"That prompt timed out. Tap {verb} again: your note is kept."
                            if self._kept_note(view) else view.get("notice"))
            view.update(face=None)
            changed = True
        if view.get("face") == "carwait" and view.get("drawn_by") not in (None, self._process()):
            # UI-01g: its drawing was a job of a process that is gone (a restart): nothing is drawing it, so the
            # face says so at this start's first round, never "Drawing ..." until its time runs out
            view.update(face=None, tab="pst", sub=1, drawn_by=None,
                        notice="The carousel preview was interrupted: the bot stopped while drawing it. Tap "
                               "🖼 Preview carousel to try again.")
            changed = True
        elif view.get("face") == "carwait" and now >= float(view.get("face_until") or 0):
            # a preview whose drawing never came back says so
            view.update(face=None, tab="pst", sub=1, drawn_by=None,
                        notice="The carousel preview was not drawn in time. Tap 🖼 Preview carousel to try again.")
            changed = True
        if view.get("face") == "got" and view.get("drawn_by") not in (None, self._process()):
            # rc90: its check was a job of a process that is gone (a restart): never "Checking ..." for good
            approval = self.db.get_approval(view.get("run")) or {}
            changed_copy = approval.get("revision") != view.get("revision")
            view.update(face=None, tab="sum" if changed_copy else "pst", sub=1, drawn_by=None, notice=(
                "The bot restarted after your edit was saved, before its new review was sent. Resend for review."
                if changed_copy else
                "Your edit was interrupted by a restart. Nothing was changed; send it again."))
            if changed_copy:
                view.update(resend=[view.get("run"), view.get("revision")])
            changed = True
        if view.get("input") and now >= float(view.get("input_until") or 0):
            if view.get("face") == "noted":
                view.update(face=None)
            elif view.get("face") in ("edit", "words"):
                view.update(face=None, notice="Nothing was typed in time; nothing changed.")
            view["input"] = None
            self._disarm()
            changed = True
        if self.message() and (changed or view.get("run") not in self.pager(view)):
            self.draw(view=view)
        elif self.message() and self.approved(view) and view.get("face") in (None, "", "car"):   # on any of its pages
            stands = self._stands(view)
            ended = stands[0] in ("over", "out", "back") and (view.get("ended") or now)
            if stands != view.get("stands") or ended != (view.get("ended") or False):
                view["ended"] = ended or None   # its Undo ended, its time was booked or moved, or a drawing failed
                self.draw(view=view)
            elif (ended and not self.waiting()
                  and now >= max(float(ended), float(view.get("opened") or 0)) + APPROVED_CLOSE_SECONDS):
                self.close()   # nothing left to do on it; with a review waiting it stays until you tap Next
        else:
            self.renumber()
        from . import notifications as notes
        for item in notes.open_items(self.db):
            key = str(item.get("dedupe_key") or "")
            if key.startswith(("posted:", "rejected:")) and any(str(a.get("callback_data", "")).startswith("rvua:")
                                                                for a in item.get("actions") or []):
                run_id = key.partition(":")[2]
                until = self.undo_until(run_id)
                if not until or now >= until:
                    self._drop_undo(run_id)

    # ---------------------------------------------------------- taps
    @_serial
    def tap(self, cq: dict[str, Any], command_handler=None) -> str | None:
        """A tap on the panel (or a review action from an item). Answers with a toast and draws in place; returns
        the decision it recorded, if any."""
        action, _, rest = str(cq.get("data", "")).partition(":")
        stamp = None
        if action in DECISION_CONTROLS:
            rest, _, stamp = rest.rpartition(":")
        ref, _, arg = rest.partition(":")
        bot = self.bot
        sender = cq.get("from") or {}
        by = f"telegram:{sender.get('id', '')}"
        # When the tap reached the bot, not when its turn came. Telegram does not say when it was made.
        received = float(cq.get("_received") or self.clock())
        view = self.view()
        message_id = (cq.get("message") or {}).get("message_id")
        if action in {"rvt", "rvi", "rvp"}:  # browsing can follow an ordered re-post to the current message
            message_id = bot._current_panel(message_id)
        run_id = self.db.resolve_run(ref) if ref else None
        answer: Any = ""
        decision = None
        self._wrote = False
        try:
            if action == LABEL:
                answer = ("This is only a label: it was taken back." if run_id and view.get("back") == run_id else
                          "This is only a label. Undo stands under it while it can be undone.")
            elif action == APPROVE:
                answer, decision = self._approve(view, message_id, run_id, arg, stamp, by, received)
            elif action == UNDO:
                answer = self._undo_approved(view, run_id, stamp, received, command_handler)
            elif stamp is not None and run_id == view.get("run") and self.approved(view):
                # a late tap on the card as it was before the approval: Reject, Regenerate, Edit text
                answer = f"Already approved: {self.db.run_name(run_id)}. Nothing changed. Undo is on the card."
            elif action == "rvshow":
                pager = self.waiting()
                if not pager or (ref and run_id not in pager):
                    answer = ("That review no longer waits for you. Nothing was opened." if ref else
                              "No review waits for you.")
                else:
                    selected = run_id if ref else pager[0]
                    target = self._summary_view(view, selected)
                    target["opened"] = self.clock()
                    if self.draw(media=True, view=target):
                        answer = "Review opened" if ref else "The soonest-closing review"
                    else:
                        answer = "The review was not opened: its video could not be shown. Try again."
            elif action == "rvua":
                answer = self._undo_item(run_id, command_handler)
            elif (verb := self._timed_out(view, action, run_id, message_id, stamp)):
                # rc86 A5: the step's own five minutes ran out; nothing about the review changed
                answer = ("That prompt timed out; the review is as it was." if action == "rvk" else
                          f"That prompt timed out, so nothing was done. Tap {verb} again."
                          + (" Your note is kept." if self._kept_note(view) else ""))
                if view.get("face") in ("reject", "regen"):   # the panel's clock has not restored it yet
                    view.update(timed_out=_control_revision(view), face=None, notice=None)
                    self.draw(view=view)
            elif (message_id != self.message() or (action != "rvp" and run_id != view.get("run"))
                  or (stamp is not None and (not stamp or stamp != _control_revision(view)))
                  or (action in {"rvs", "rvn", "rvk"} and self.clock() >= float(view.get("face_until") or 0))):
                answer = CHANGED_REVIEW
                if message_id == self.message() and view.get("run") and view.get("revision") is None:
                    self.draw(view=view)   # show Resend on a panel delivered before revisioned controls
            elif not self.message() or not run_id or run_id not in self.pager(view):
                answer = "That review no longer waits for you. Nothing was done."
                if self.message():
                    self.draw()
            elif action in {"rvs", "rvn", "rvu", "rvd"} and self._still(view, received) < OTHER_STILL_SECONDS:
                answer = JUST_MOVED   # a double tap on what stood there before
            elif action == "rvp":
                target = self._summary_view(view, run_id)
                target["opened"] = self.clock()
                if not self.draw(media=True, view=target):
                    answer = "The review was not opened: its video could not be shown. Try again."
            elif action == "rvt":
                tab = arg if arg in TABS else "sum"
                view.update(tab=tab, sub=1, face=None, notice=None, input=None, opened=self.clock())
                self.draw(view=view)
            elif action == "rvi":
                view.update(sub=int(arg) if arg.isdigit() else 1, opened=self.clock(), notice=None)
                self.draw(view=view, media=view.get("tab") in PICTURE_TABS)
            elif action == "rvx":
                if arg.isdigit() and view.get("face") == "car" and view.get("run") == run_id:
                    view.update(sub=int(arg), opened=self.clock(), notice=None)   # a page of the preview shown
                    self.draw(view=view, media=True)
                else:
                    view.update(run=run_id, tab="pst", sub=1, face="carwait", input=None, notice=None,
                                drawn_by=self._process(), face_until=self.clock() + PREVIEW_SECONDS,
                                opened=self.clock())
                    self.draw(view=view, media=view.get("media") == "photo")
                    self._later(lambda: self._start_preview(run_id, command_handler))   # outside the panel's lock
                    answer = "Drawing the carousel preview"
            elif action == "rvb":
                # rc-blockline (U-17): opens Checks at its first page, where the blocking checks lead with what the
                # operator can do; the answer names them (D-12). Approve stays off: it is not drawn while blocked.
                # Round 2 (F3): the answer is the version's state at the tap (the button is not stamped): a hold
                # that is not a blocking check gets its own way out, and a version nothing blocks is redrawn.
                from .review_evidence import ReviewEvidence
                evidence = ReviewEvidence.load(self.db, run_id)
                if evidence.posted.get(publishable.MADE_BEFORE_RELEASE):
                    tab = "pst"
                    answer = f"{evidence.hold}. Posts says what this release writes differently."
                elif evidence.posted.get("error"):
                    tab = "pst"
                    answer = f"{evidence.hold}. Posts says what; Resend for review sends it again."
                elif evidence.report is None:
                    tab = "sum"
                    answer = f"{evidence.hold}. Recheck release gate checks it again."
                elif evidence.blockers:
                    tab = "chk"
                    answer = f"{evidence.hold}. Below: why, and what you can do."
                else:
                    tab = "sum"
                    answer = "Nothing blocks this version now: the card is redrawn."
                view.update(tab=tab, sub=1, face=None, notice=None, input=None, opened=self.clock())
                self.draw(view=view)
            elif action == "rvg" and (refused := self._no_more_versions(view, run_id)):
                answer = refused
            elif action in ("rvr", "rvg"):
                view.update(run=run_id, tab="sum", face="reject" if action == "rvr" else "regen",
                            face_until=self.clock() + REASON_SECONDS, prompt=secrets.token_urlsafe(6),
                            input=None, notice=None, opened=self.clock())
                if self.draw(view=view, media=view.get("media") == "photo"):
                    answer = "Pick a reason" if action == "rvr" else "Pick what to change"
                else:
                    answer = "Could not open that prompt. Try again."
            elif action == "rvk":
                answer = "Kept. Your note was dropped." if self._kept_note(view) else "Kept"
                view.update(face=None, notice=None, note=None)
                self.draw(view=view)
            elif action == "rvs":
                regen = view.get("face") == "regen"
                wanted = "regenerate" if regen else "rejected"
                if view.get("face") not in ("reject", "regen"):
                    answer = "Nothing was done. Tap Reject or Regenerate first."
                elif arg not in reason_labels():
                    answer = "That reason is no longer offered. Nothing was done; pick another."
                elif refused := self._no_more_versions(view, run_id, wanted):   # a reason step drawn before the limit
                    answer = refused
                elif arg == "other" and not self._kept_note(view):
                    view.update(face="words", decision=wanted, notice=None)
                    self._arm(view, str(sender["id"]), INPUT_SECONDS)
                    answer = "Type it below and send" if self.draw(view=view) else "Could not open the text prompt."
                elif self._decide(view, message_id, wanted, by):
                    decision = wanted
                    from .improve import record_reason
                    note = self._kept_note(view)   # rc86 A5: typed at this step, saved with the reason
                    # rc85: with no note kept, the card asks for one and the new version starts on the note, Done or
                    # the window's end; a note kept at the reason step (rc86 A5) is that note, so nothing is waited for
                    record_reason(self.db, run_id, arg, wanted, note, note_asked=regen)
                    self._after_decision(run_id, wanted, arg)
                    if regen and not note:
                        answer = f"New version ({reason_labels()[arg]}): type a note or tap Done to start it"
                    else:
                        answer = ("New version started" if regen else "Rejected") + f" ({reason_labels()[arg]})"
                    if arg == "other":   # the kept note is the operator's words: nothing more to ask
                        view.update(face=None, notice=None, note=None)
                        self.draw(view=view, media=True)
                    else:
                        from .telegram_bot import REGEN_DETAIL_SECONDS
                        seconds = REGEN_DETAIL_SECONDS if regen else REJECT_NOTE_SECONDS
                        view.update(face="noted", decision=wanted, reason=arg, notice=None, note=None,
                                    kept=cut(note, NOTE_SHOWN) or None)
                        self._arm(view, str(sender["id"]), seconds)
                        self.draw(view=view)
                else:
                    answer = self._refused_decision(view)
            elif action == "rvn":
                if view.get("face") != "regen":
                    answer = "No new version was started. Tap Regenerate first."
                elif refused := self._no_more_versions(view, run_id):
                    answer = refused
                elif self._decide(view, message_id, "regenerate", by):
                    decision = "regenerate"
                    note = self._kept_note(view)
                    if note:   # rc86 A5: words typed first are kept, as "In my words" keeps them
                        from .improve import record_reason
                        record_reason(self.db, run_id, "other", "regenerate", note)
                    else:
                        from .improve import note_done
                        note_done(self.db, run_id)   # rc85: no note is coming, so the new version does not wait for one
                    self._after_decision(run_id, "regenerate", "other" if note else None)
                    view.update(face=None, notice=None, note=None)
                    self.draw(view=view, media=True)
                    answer = "New version started" + (" (your note is kept)" if note else "")
                else:
                    answer = self._refused_decision(view)
            elif action == "rvd":
                regen = view.get("face") == "noted" and view.get("decision") == "regenerate"
                if view.get("face") == "noted" and view.get("run") == run_id:
                    from .improve import note_done
                    note_done(self.db, run_id, view.get("decision") or "regenerate")   # rc85: starts the new version
                view.update(face=None, input=None, notice=None)
                self.draw(view=view, media=True)
                answer = "Starting the new version" if regen else "Done"
            elif action == "rvu":
                answer = self._undo_item(run_id, command_handler)
            elif action == "rve":
                if view.get("face") != "edit":   # D-10: Cancel goes back to the tab Edit text was tapped on
                    view["edit_from"] = [view.get("tab") or "sum", view.get("sub") or 1]
                view.update(tab="pst", sub=1, face="edit", prompt=secrets.token_urlsafe(6), notice=None,
                            opened=self.clock())
                self._arm(view, str(sender["id"]), INPUT_SECONDS)
                if self.draw(view=view, media=view.get("media") == "photo"):
                    answer = "Type the new caption below and send it"
                else:
                    answer = "Could not open the text prompt."
            elif action == "rvf":
                answer = self._full_caption(view, run_id)
            elif action == "rvc":
                came = view.get("edit_from") if view.get("face") == "edit" else None
                view.update(face=None, input=None, notice=None, edit_from=None)
                if came:   # D-10: Edit text's Cancel goes back to the tab it was tapped on (Summary)
                    view.update(tab=came[0], sub=came[1])
                self.draw(view=view, media=view.get("tab") in PICTURE_TABS)
                self._drop_edit_text()
                answer = "Cancelled"
        except self._ApprovalHeld as held:
            answer = f"Not approved. {held}"
        except Exception as e:  # noqa: BLE001 - a tap always gets its answer
            log.warning("Review panel tap %s failed: %s", action, e)
            answer = "That did not finish. Look at the card before you tap again."
        if callable(answer):   # Posting's cancel draws the dashboard: it runs once the panel's lock is released
            finish = answer

            def cancel_then_answer() -> None:
                try:
                    said = finish()
                except Exception as e:  # noqa: BLE001 - a tap always gets its answer
                    log.warning("Review panel Undo of a booking failed: %s", e)
                    said = "The Undo did not finish. Posting shows whether it is still booked."
                bot._answer_callback(cq.get("id", ""), said)
            self._later(cancel_then_answer)
        else:
            bot._answer_callback(cq.get("id", ""), answer)
        if self._wrote:
            self._later(self._redraw_notes)   # the item it wrote is drawn now (round 2: a tap redraws)
        return decision

    # ---------------------------------------------------------- the carousel preview (UI-01g)
    def _start_preview(self, run_id: str, command_handler) -> None:
        """The drawing runs as an operator job (it can take a while: both copies are drawn and audited), holding
        none of the panel's locks; its pages come back through _preview_done. One at a time for a review."""
        pages_of = getattr(command_handler, "carousel_pages", None)
        if not callable(pages_of):
            self._preview_done(run_id, {"pages": [], "note": "The carousel preview works while the bot or daemon is "
                                                              "running."})
            return
        key = self.db.run_key(run_id)

        def complete(job, result):
            if job.get("state") == "completed" and isinstance(result, dict):
                self._preview_done(run_id, result)
            else:
                from .operator_jobs import said as job_said
                why = ("It was cancelled." if job.get("state") == "cancelled" else "It could not be drawn"
                       + (f": {_e(job_said(job).rstrip('.'))}." if job_said(job) else "."))   # rc86 A9
                self._preview_done(run_id, {"pages": [], "note": f"⚠️ {why} Tap 🖼 Preview carousel to try again."})
            return True
        try:
            self.bot.jobs.submit(self.bot._background(), "Carousel preview", lambda: pages_of(key), complete,
                                 resource=f"rvx:{key}")
        except ValueError as e:
            if any(job.get("resource") == f"rvx:{key}" for job, _event in list(self.bot.jobs.active.values())):
                log.info("The carousel preview of %s is already being drawn.", run_id)   # a second tap
                return
            # UI-01g: refused for another reason (the job queue is full): nothing is drawing, and the face says so
            # at once, never "Drawing ..." until its time runs out
            log.info("The carousel preview of %s was not started: %s", run_id, e)
            self._preview_done(run_id, {"pages": [], "note": "⚠️ It was not drawn: the job queue is full. Wait for "
                                        "a job to finish or cancel one in /jobs, then tap 🖼 Preview carousel again."})

    def _process(self) -> str:
        """This process, as the renderer lease names it: a preview's drawing belongs to the process that started it."""
        from .telegram_layout import PROCESS_IDENTITY
        return PROCESS_IDENTITY

    @_serial
    def _preview_done(self, run_id: str, result: dict[str, Any]) -> None:
        """The drawing's pages are kept with the review's record (a page already uploaded keeps its file id while
        its file is unchanged) and shown when the panel still waits for them; a face the operator moved on to is
        left as it is."""
        record = self.record(run_id)
        if record is None:
            return
        known = {p["sha256"]: p.get("id") for p in (record.get("carousel") or {}).get("pages") or []
                 if p.get("sha256")}
        pages = []
        for p in result.get("pages") or []:
            digest = sha256_file(Path(p["path"]))
            pages.append({"path": p["path"], "caption": p.get("caption") or "", "sha256": digest,
                          "id": known.get(digest)})
        record["carousel"] = {"pages": pages, "note": str(result.get("note") or "")}
        self._put_record(run_id, record)
        view = self.view()
        if view.get("run") == run_id and view.get("face") == "carwait" and self.message():
            view.update(face="car", sub=1, notice=None)
            self.draw(media=bool(pages), view=view)

    @_serial
    def _taken_back(self, run_id: str) -> None:
        """A booked approval was undone: its card says that nothing goes out."""
        view = self.view()
        if view.get("run") == run_id and self.approved(view):
            view.update(back=run_id, face=None, tab="sum", sub=1, notice=None, opened=self.clock())
            self.draw(view=view)

    def _undo_item(self, run_id: str | None, command_handler) -> Any:
        """Undo from a decided item (or the rejected face): within the Undo window the review is reopened in the
        pager (db.undo_review_decision, UI-02's rules); an Approve whose slot is booked has the booking cancelled
        (Posting's cancel) until 15 minutes before its slot. Returns the answer, or for a booking's cancel a call
        that makes it and returns the answer: tap() runs it once the panel's lock is released (lock order)."""
        from . import notifications as notes
        from .local_time import show
        from .telegram_bot import APPROVAL_TIMEOUT_SECONDS, undo_minutes
        from .telegram_state import get, put
        if not run_id:
            return "That review is not known. Nothing was undone."
        approval = self.db.get_approval(run_id) or {}
        decision = approval.get("decision")
        sizer = getattr(self.bot, "approval_window", None)
        try:
            window = float(sizer()) if callable(sizer) else float(APPROVAL_TIMEOUT_SECONDS)
        except Exception:  # noqa: BLE001 - sized as a review without the coordinator's slot rules
            window = float(APPROVAL_TIMEOUT_SECONDS)
        with self.db._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            reopened = decision in ("approved", "rejected") and undo_minutes() > 0 and self.db.undo_review_decision(
                run_id, decision, approval.get("telegram_message_id"), undo_minutes() * 60, window,
                revision=approval["revision"], conn=conn)
            if reopened:
                record = get(self.db, STATE, run_id, {}, conn=conn)
                if record.get("revision") == approval["revision"]:
                    put(self.db, STATE, run_id, {**record, "revision": approval["revision"] + 1}, conn=conn)
        if reopened:
            notes.close_key(self.db, f"{'posted' if decision == 'approved' else 'rejected'}:{run_id}", notes.HANDLED)
            self._disarm()
            if not self.draw(media=True, view=self._summary_view(self.view(), run_id)):
                self._later(lambda: self.bot._review_undelivered(run_id, "The reopened video needs to be resent."))
            closes = (self.db.get_approval(run_id) or {}).get("expires_at")
            self._kick()
            return (("Rejection" if decision == "rejected" else "Approval") + " undone. The review is open"
                    + (f" until {show(float(closes), '%H:%M %Z')}." if closes else " again."))
        if decision == "approved":
            booked = [p for p in self.db.list_scheduled_posts(("pending",), run_id=run_id) if p["kind"] == "reel"]
            until = self.undo_until(run_id)
            if booked and until and self.clock() < until and command_handler is not None:
                booking = str(booked[0]["id"])

                def cancel() -> str:
                    reply = command_handler("cancelpost", booking)
                    reply = reply[0] if isinstance(reply, tuple) else reply
                    # A cancel refused because the Reel began to post (QF-69) keeps the item: it is not undone.
                    # Decided by the cancel's own answer, not the run's state read afterwards.
                    from .posting_view import NOT_CANCELLED
                    if NOT_CANCELLED not in str(reply):
                        notes.close_key(self.db, f"posted:{run_id}", notes.HANDLED)
                        self._taken_back(run_id)
                    else:
                        self.redraw_approved(run_id)
                    self._redraw_notes()
                    # its first words: Posting's page follows them
                    return notes.clip(notes.plain(str(reply or "Booking cancelled.").split("\n\n", 1)[0]), 190)
                return cancel
            if booked and until and self.clock() >= until:
                self._drop_undo(run_id)
                self.redraw_approved(run_id)
                return ("Too late to undo: it goes out in less than 15 minutes. Nothing was undone; "
                        "Posting can cancel it.")
        self._drop_undo(run_id)
        return self.bot._undo_refusal(run_id, decision or "approved", True)


def short_name(name: str, room: int) -> str:
    """An episode's name within `room` characters: whole, else its first words with "…" (never ending on a joining
    word). Where that leaves room for more, the next word is cut instead: "Operation Acousti…" names the episode,
    "Operation…" does not. Never empty for a name that is not."""
    from .notifications import words_within
    name = " ".join(str(name or "").split())
    if len(name) <= room:
        return name
    words, part = words_within(name, lambda t: len(t) < room), name[:max(1, room - 1)].rstrip()
    return (words if words and len(part) - len(words) < 6 else part) + "…"


def approve_label(name: str, key: str, others: list[str]) -> str:
    """Approve's words, "Approve · <the episode>", whole on a phone (telegram_ui.BUTTON_LIMIT) and like no other
    waiting review's: `others` are their names. Two that would read the same (two versions of one episode, two names
    with the same first words) carry the run number the card's second line shows."""
    from .telegram_ui import BUTTON_LIMIT
    room = BUTTON_LIMIT - len("Approve · ")
    said = short_name(name, room)
    if any(short_name(other, room).casefold() == said.casefold() for other in others):
        mark = f" #{key}"
        said = short_name(name, room - len(mark)) + mark
    return f"Approve · {said}"


def _where(posted: dict[str, Any]) -> str:
    """Where an approved episode goes, from the copy its card showed: "Reel on Instagram and Facebook, Short on
    YouTube, a carousel"; "" when it is not on record."""
    copy = posted.get("copy") if isinstance(posted, dict) else None
    if not isinstance(copy, dict):
        return ""
    if posted.get("documentary"):
        return "the long film on YouTube"
    platforms = publishable._posted_platforms(copy)
    parts = ["Reel on Instagram and Facebook"]
    if "youtube_short" in platforms:
        parts.append("Short on YouTube")
    if "tiktok" in platforms:
        parts.append("TikTok")
    if not posted.get("carousel_held") and (posted.get("carousel_at_slot")
                                            or any(name.startswith("carousel.") for name in copy)):
        parts.append("a carousel")
    return ", ".join(parts)


def _dims(path: Path) -> dict[str, int]:
    from .telegram_bot import _video_dimensions
    try:
        return dict(_video_dimensions(path) or {})
    except Exception:  # noqa: BLE001 - Telegram works the size out itself
        return {}
