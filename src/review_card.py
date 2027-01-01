""" src/review_card.py ================== What a review shows, as one card (rc93, step 4 of the bot remodel): the
blocks of a Telegram rich message, in the operator's order: LIVE or TEST, title, verdict, what is said, cover and
pictures, facts and checks, posts, cost, and the verdict once more just above the buttons (a phone opens a long card
at its bottom: phone test of 25 December).

Nothing is shortened to fit: a rich message holds 32,768 characters, 500 blocks and 50 pictures, and a review of a Reel
has about 6,000. Every value comes from the run's own records: its script payload, its release gate report, the copy
Approve posts (publishable.card_record) and the files under its folder. This module only builds; review_panel sends.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from . import publishable
from .hold_advice import REVIEW
from .review_evidence import ReviewEvidence

LIMIT, BLOCKS, MEDIA = 32_000, 480, 50  # Telegram: 32,768 characters, 500 blocks, 50 pictures
FRAMES = 10  # pictures of the finished video: one every few seconds
SENSITIVE_CHIP = "Sensitive topic · "  # topic_policy.sensitivity_note's chip (QF-73), in the topic's origin note

# Where a blocking check's finding is, for what fixes it: in the rendered picture or sound, which a new version
# replaces, or in the post's words, which Edit text changes. A check in neither says its own remedy in its finding
# (hold_advice).
RENDER_CHECKS = {
    "visual_checks",
    "sync_drift",
    "loudness",
    "true_peak",
    "dimensions",
    "channels",
    "sample_rate",
    "graphic_colour_vision",
    "caption_rate",
    "caption_fades",
}
RENDER_PREFIXES = ("picture_", "audio_")
TEXT_CHECKS = {"caption_length"}
# A measurement check that fails is the checker failing, not a fault found in the video
MEASUREMENT_CHECKS = {"media_measurement", "picture_measurement", "audio_measurement"}
NOTE_KEYS = (
    "operator_copy_note",
    "slide_fit_note",
    "carousel_review_note",
    "rehearsal_note",
    "scene_plan_note",
    "topic_origin_note",
    "fact_sheet_note",
    "copy_check_note",
    "length_note",
    "promise_note",
    "subject_note",
    "hook_signal_note",
    "payoff_note",
    "hedge_note",
    "picture_lines_note",
    "voice_note",
    "models_note",
    "music_note",
    "motion_note",
    "graphics_note",
    "thumbnail_note",
    "reconstruction_note",
    "footage_note",
    "source_note",
)


# ------------------------------------------------------------------ the parts of a rich message
def bold(text: str) -> dict[str, Any]:
    return {"type": "bold", "text": text}


def para(*parts: Any) -> dict[str, Any]:
    return {"type": "paragraph", "text": parts[0] if len(parts) == 1 else list(parts)}


def head(text: Any) -> dict[str, Any]:
    """A heading: a bold line. Telegram draws its own heading block in another typeface (operator, 27 December)."""
    return para(bold(text))


def quote(text: str) -> dict[str, Any]:
    return {"type": "blockquote", "blocks": [para(p) for p in str(text).split("\n") if p.strip()]}


def folded(summary: str, blocks: list[dict[str, Any]]) -> dict[str, Any]:
    """What is read only when wanted: one line that opens."""
    return {"type": "details", "summary": summary, "blocks": blocks}


def simple(blocks: list[dict[str, Any]], pictures: bool = True) -> list[dict[str, Any]]:
    """The same words in the plainest form, for a card Telegram refused: nothing folded, and `pictures` or none."""
    out: list[dict[str, Any]] = []
    for b in blocks:
        if b["type"] == "details":
            out += [para(bold(b["summary"])), *b["blocks"]]
        elif pictures or b["type"] not in ("photo", "slideshow", "collage"):
            out.append(b)
    return out


def photo(handle: str) -> dict[str, Any]:
    return {"type": "photo", "photo": {"type": "photo", "media": handle}}


def photos(handles: list[str], kind: str = "slideshow") -> dict[str, Any]:
    """Several pictures as one block to swipe through ("slideshow") or side by side ("collage"); one stands alone."""
    return photo(handles[0]) if len(handles) == 1 else {"type": kind, "blocks": [photo(h) for h in handles]}


def lines(text: Any) -> list[dict[str, Any]]:
    """A text of the bot's (HTML) as plain paragraphs, one for each line."""
    return [para(line) for line in plain_text(text).split("\n") if line.strip()]


def plain_text(value: Any) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", str(value if value is not None else ""))).strip()


def words(text: Any) -> str:
    """The words of a rich text: a string, a list of parts, or one with a style."""
    if isinstance(text, list):
        return "".join(words(t) for t in text)
    return words(text.get("text", "")) if isinstance(text, dict) else str(text)


def read(blocks: list[dict[str, Any]]) -> str:
    """A card's words, a line for each block (the tests and the card ledger read a card with it)."""
    out: list[str] = []
    for b in blocks:
        out += [words(b[k]) for k in ("summary", "text") if k in b]
        if b.get("type") == "buttons":
            out.append(" | ".join(x["text"] for x in b["buttons"]))
        if "blocks" in b:
            out.append(read(b["blocks"]))
    return "\n".join(t for t in out if t)


def size(blocks: list[dict[str, Any]]) -> tuple[int, int, int]:
    """(characters, blocks, pictures) as Telegram counts them, nested ones included."""
    chars = count = media = 0
    for b in blocks:
        count += 1
        media += b.get("type") == "photo"
        chars += sum(len(words(b[k]).encode("utf-16-le")) // 2 for k in ("summary", "text") if k in b)
        chars += sum(len(x["text"]) for x in b.get("buttons") or [])
        if "blocks" in b:
            inner = size(b["blocks"])
            chars, count, media = chars + inner[0], count + inner[1], media + inner[2]
    return chars, count, media


CUT = "… The rest did not fit in one Telegram message; the run's folder has all of it."


def fit(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The last guard: a record far longer than any real one is cut in its longest quote or paragraph, with a word that
    says so, never refused by Telegram. The verdict and what stands above the buttons are short, so they stay."""
    blocks = json.loads(json.dumps(blocks))

    def leaves(items):
        for b in items:
            if "blocks" in b:
                yield from leaves(b["blocks"])
            elif b.get("type") == "paragraph":
                yield b

    while size(blocks)[0] > LIMIT:
        longest = max(leaves(blocks), key=lambda b: len(words(b["text"])))
        text, over = words(longest["text"]), size(blocks)[0] - LIMIT
        if len(text) < 200:
            break
        longest["text"] = text[: max(100, len(text) - over - 200)].rsplit(" ", 1)[0] + CUT
    chars, count, media = size(blocks)
    if chars > LIMIT or count > BLOCKS or media > MEDIA:  # too many, not too long: from the middle, the ends stay
        keep = max(10, BLOCKS // 3)
        blocks = [b for n, b in enumerate(blocks) if n < keep or n >= len(blocks) - keep]
        while size(blocks)[2] > MEDIA:
            show = max((b for b in blocks if b.get("type") in ("slideshow", "collage")), key=lambda b: len(b["blocks"]))
            show["blocks"] = show["blocks"][:-1]
    return blocks


# ------------------------------------------------------------------ the run's records
@dataclass
class Review:
    """One review as it is on record now."""

    run_id: str
    key: str
    name: str
    title: str
    payload: dict[str, Any]
    evidence: ReviewEvidence
    record: dict[str, Any]
    run_dir: Path | None
    live: bool = False
    who: str = ""
    short: str = ""  # its name in a few words ("Derinkuyu")
    place: str = ""  # "review 1 of 2": its number, the newest is 1 (review_order)
    first: str = ""  # another one's time is over first: which, and when
    stays: str = ""  # until when it is renewed by itself (review_order.stays_open): its closing time closes nothing
    cost: str = ""
    refused: list[str] = field(default_factory=list)  # what the fact check refused in the last Edit text
    note: str = ""  # what was asked for, on a new version
    effect: str = ""  # what an approval would do to other episodes' carousels (own_time.approve_effect)
    sources: bool | None = False  # whether the source check's lines are shown (source_warn.shown)

    @property
    def posted(self) -> dict[str, Any]:
        return self.evidence.posted if isinstance(self.evidence.posted, dict) else {}

    @property
    def checks(self) -> list[dict[str, Any]]:
        return (self.evidence.report or {}).get("checks") or []

    def top(self) -> list[dict[str, Any]]:
        """The first lines of every page of the review: which bot, which video."""
        return [
            *([para(bold(self.who))] if self.who else []),
            head(self.title),
            para(" · ".join(x for x in (f"Run #{self.key}", self.name, self.place) if x)),
        ]


def _by_name(r: Review, value: Any) -> Any:
    """These words with every picture and file as the operator knows it ("photo 3, …", "carousel slide 1"), never by its
    file name or a folder of this computer. Not for what is posted: that stands word for word."""
    from .asset_names import naming_for, operator_text, topic_dir_of

    def told(x: Any) -> Any:
        if isinstance(x, list):
            return [told(i) for i in x]
        if isinstance(x, dict):
            return {k: told(v) if k in ("text", "summary", "blocks") else v for k, v in x.items()}
        return operator_text(x) if isinstance(x, str) else x

    with naming_for(topic_dir_of(r.payload.get("topic_id"))):
        return told(value() if callable(value) else value)


def check_notes(checks) -> list[str]:
    """Each check's problems as the review reads them, "Plain name: problem" (hold_advice.REVIEW's advice)."""
    from .release import check_problems, plain_check

    return [f"{plain_check(c['name'])}: {p}" for c in checks for p in check_problems(c, surface=REVIEW)]


def measured_length(report: dict[str, Any] | None) -> float | None:
    for c in (report or {}).get("checks") or []:
        found = re.search(r"Measured ([\d.]+)s", str(c.get("detail") or "")) if c.get("name") == "duration" else None
        if found:
            return float(found.group(1))
    return None


def _in(names) -> Any:
    return lambda c: str(c.get("name") or "") in names


def _render(c: dict[str, Any]) -> bool:
    name = str(c.get("name") or "")
    return name not in MEASUREMENT_CHECKS and (name in RENDER_CHECKS or name.startswith(RENDER_PREFIXES))


def fixes(stop: list[dict[str, Any]]) -> list[str]:
    """What the operator can do about each kind of blocking check."""
    from .release import plain_check

    def named(test) -> str:
        return ", ".join(dict.fromkeys(plain_check(c.get("name")) for c in stop if test(c)))

    out = []
    if any(c.get("name") == "picture_flash" and c.get("hold") and not c.get("intervals") for c in stop):
        out.append("It may flash: watch that part of the video. If it does not flash, say so below; if it does, order "
                   "a new version.")
    if said := named(_in(MEASUREMENT_CHECKS)):
        out.append(f"{said}: the check could not measure the video. A new version runs it again.")
    if said := named(_render):
        out.append(f"{said}: in the video itself. A new version replaces it and is checked again.")
    if said := named(_in(TEXT_CHECKS)):
        out.append(f"{said}: in the post's words. Edit text changes them.")
    return out


# ------------------------------------------------------------------ the verdict
@dataclass
class Verdict:
    """Whether the review can be approved: `head` stands at the top and again above the buttons, `more` under it at the
    top, `short` with it above the buttons; `fix` is what stands in Approve's place when it cannot."""

    ok: bool
    head: str
    more: list[str] = field(default_factory=list)
    short: str = ""
    fix: dict[str, Any] | None = None
    brief: list[str] = field(default_factory=list)  # the same in a line each, for the words under the video
    way: str = ""  # what makes it approvable, for the lines of other screens (review_state.WORDS)


BLOCKED = "⛔ Cannot be approved yet"
NO_FLASH = "v2.noflash"  # rc102: your look at a possible flash, which only the computer's command line could record
UNSETTLED = "⚠️ Not settled:"   # how a line of source_warn begins that names a sentence
CLEAN = "🔎"   # and the one that names none (source_warn.CLEAN)


def verdict(r: Review, *, seen: bool, late: bool = False, undo: bool = True) -> Verdict:
    """`seen`: its video stands above the card. `late`: its time is over. `undo`: an approval can be taken back."""
    found: list[Verdict] = []

    def words() -> list[Any]:
        v = _verdict(r, seen=seen, late=late, undo=undo)
        found.append(v)
        return [v.more, v.short, v.brief]

    more, short, brief = _by_name(r, words)
    v = found[0]
    v.more, v.short, v.brief = more, short, brief
    return v


def _way(stop: list[dict[str, Any]]) -> str:
    """What makes a version with these blocking checks approvable, by what this card offers for each: EDIT, TEXT or
    FLASH while every one of them has a way out here, NEW once one has none but a new version."""
    from . import review_state as ways

    def flash(c: dict[str, Any]) -> bool:
        return bool(c.get("name") == "picture_flash" and c.get("hold") and not c.get("intervals"))

    def by_text(c: dict[str, Any]) -> bool:   # its own advice, in the review's words, names Edit text
        return _in(TEXT_CHECKS)(c) or any("Edit text" in note for note in check_notes([c]))

    if all(_in(TEXT_CHECKS)(c) for c in stop):
        return ways.EDIT
    if all(by_text(c) for c in stop):
        return ways.TEXT
    return ways.FLASH if all(flash(c) or by_text(c) for c in stop) else ways.NEW


def _then(ev: ReviewEvidence, key: str) -> str:
    """What becomes of an older review once the later run of its topic is out of its way."""
    from . import review_state as ways

    own = blocked(replace(ev, making=False, again="", later=""), key)
    return f"this one is next, and it {OWN_STEP[own.way]} first" if own and own.way != ways.READY else (
        "you can approve this one"
    )


OWN_STEP = {
    "open": "must be opened again",
    "checks": "must run its checks again",
    "edit": "needs a shorter caption",
    "text": "needs a change to its text",
    "flash": "needs your look at a possible flash",
    "new": "needs a new version",
}


def blocked(ev: ReviewEvidence, key: str) -> Verdict | None:
    """Why the review of this version cannot be approved and what mends it, None when nothing on record holds it. The
    one source of both for the card and for every line about it (review_state)."""
    from . import review_state as ways

    posted, stop = ev.posted if isinstance(ev.posted, dict) else {}, ev.blockers
    again = {"text": "🎬 Open it again", "style": "primary", "callback_data": f"resend:{key}"}
    if ev.making:  # nothing to decide yet, and nothing to give up
        return Verdict(
            False,
            "⏳ Its topic is being made again now",
            [f"If that run ends without a video, {_then(ev, key)}."],
            f"If that run ends without a video, {_then(ev, key)}.",
            {"text": "⏳ Progress", "style": "primary", "callback_data": "cprog:"},
            way=ways.MAKING,
        )
    if ev.again and ev.later:  # neither can go out as it is: giving this one up could leave none
        return Verdict(
            False,
            "⛔ Its topic was made again since",
            [
                f"Why: {ev.again} is the later one, and it cannot be approved now: {ev.later}.",
                f"What fixes it: settle that one first. If you reject it, {_then(ev, key)}.",
            ],
            f"Why: {ev.again} is the later one, and it cannot be approved now: {ev.later}.",
            {"text": "🎬 Reviews", "style": "primary", "callback_data": "creviews:"},
            way=ways.AGAIN,
        )
    if ev.again:  # two episodes of one topic never go out
        return Verdict(
            False,
            "⛔ Its topic was made again since",
            [f"Why: {ev.again} is the later one.", "What fixes it: nothing. Reject this one, or leave it."],
            f"Why: {ev.again} is the later one.",
            {"text": "🗓 Posting", "style": "primary", "callback_data": "cposts:"},
            way=ways.AGAIN,
        )
    if ev.outdated:
        return Verdict(
            False,
            "⛔ Its facts are outdated",
            ["Why: its topic was given new facts since.", "What fixes it: a new version, which uses the new ones."],
            "Why: its topic was given new facts since.",
            {"text": "🔄 Choose a new version", "style": "primary", "callback_data": f"rvg:{key}"},
            way=ways.NEW,
        )
    if posted.get("error"):
        fix = (
            "“Open it again” writes the posts as this release does (no cost)."
            if posted.get(publishable.MADE_BEFORE_RELEASE)
            else "open it again (no cost)."
        )
        return Verdict(
            False,
            BLOCKED,
            [f"Why: {ev.hold}.", plain_text(posted["error"]), f"What fixes it: {fix}"],
            f"Why: {ev.hold}.",
            again,
            way=ways.OPEN,
        )
    if ev.report is None:
        return Verdict(
            False,
            BLOCKED,
            [
                "Why: the checks did not finish, so nobody knows if it is safe to post.",
                "What fixes it: run them again (no cost).",
            ],
            "Why: the checks did not finish.",
            {**again, "text": "🔍 Run the checks again"},
            way=ways.CHECKS,
        )
    if stop:
        way = _way(stop)
        fix = (
            {"text": "✏️ Shorten the caption" if way == ways.EDIT else "✏️ Edit text", "callback_data": f"rve:{key}"}
            if way in (ways.EDIT, ways.TEXT)
            else {"text": "✅ I looked: no flashing", "callback_data": f"{NO_FLASH}:{key}"}
            if way == ways.FLASH
            else {"text": "🔄 Choose a new version", "callback_data": f"rvg:{key}"}
        )
        more = [f"Why: {check_notes(stop[:1])[0]}" if len(stop) == 1 else f"Why: {ev.blocker_names}."]
        more += [f"What fixes it: {f}" for f in fixes(stop)] or [
            "What fixes it: what the check says, or a new version."
        ]
        return Verdict(False, BLOCKED, more, more[0], {**fix, "style": "primary"}, way=way)
    return None


def _verdict(r: Review, *, seen: bool, late: bool, undo: bool) -> Verdict:
    from .notifications import clip
    from .voice_licence import gate_on

    posted = r.posted
    if late:
        return Verdict(
            False,
            "🕘 This review is closed. Nothing was posted.",
            ["Open it again and you can decide."],
            fix={"text": "🎬 Open again", "style": "primary", "callback_data": f"v2.again:{r.key}"},
        )
    if found := blocked(r.evidence, r.key):
        return found
    if not seen:
        return Verdict(
            False,
            BLOCKED,
            ["Why: its video could not be shown, so you have not seen it.", "What fixes it: send it again (no cost)."],
            "Why: its video could not be shown.",
            {"text": "🎞 Send the video again", "style": "primary", "callback_data": f"rvshow:{r.key}"},
        )
    open_checks = [c for c in r.checks if c.get("status") != "pass"]
    flag = voice_flag(r)
    package = _review_package(r)
    more = [when_line(r, package)]
    held = bool(flag) and gate_on()  # QF-127: with the gate on a post is stopped; with it off a real one would go out
    if flag and not held:
        more.append("⚠️ Its voice is not commercially licensed: the licence gate is off.")
    if not undo and r.live and posted.get("posting") == "now" and not posted.get("slot"):
        more.append("⚡ Approve posts at once: there is no Undo.")  # QF-167: said before the tap
    held_copy = [plain_text(h) for h in posted.get("copy_held") or []]
    findings, _ = _review_notes(r)
    sensitive = [n for n in findings if SENSITIVE_CHIP in n]
    unsettled = [n for n in findings if n.startswith(UNSETTLED)]   # rc102: whole under Facts and checks
    groups = ((open_checks, "open check"), (held_copy, "held text"), (findings, "note"))
    said = " · ".join(f"{len(rows)} {name}{'s' if len(rows) != 1 else ''}" for rows, name in groups if rows)
    said = said or ("check the carousel" if package[1] else "nothing blocks it")
    return Verdict(
        True,
        "⚠️ Voice not commercially licensed · Approve will not post it" if held else f"✅ Can be approved · {said}",
        [m for m in more if m],
        "\n".join(m for m in more if m),
        # what can change the decision stands beside Approve, not only in the card above
        brief=[
            *when_brief(r, package),
            *more[1:],
            *(clip(n, BRIEF) for n in sensitive),
            *(clip(f"⚠️ {h}", BRIEF) for h in held_copy),
            *(clip(n, BRIEF) for n in unsettled[:3]),
            *([f"⚠️ and {len(unsettled) - 3} more like these, under Facts and checks"] if len(unsettled) > 3 else []),
        ],
    )


def _current_rehearsal(r: Review) -> str:
    """A redraw alone cannot clear a refusal about captions or photo credits."""
    note = str(r.payload.get("rehearsal_note") or "")
    preview = r.record.get("carousel") or {}
    if preview.get("rehearsal_passed") is True:
        return "\n".join(line for line in note.splitlines() if not line.startswith("🎭 The carousel "))
    return note


def _review_package(r: Review) -> tuple[dict[str, Any], str]:
    """Describe the current slide drawing without changing a booking or disabling Preview."""
    from .carousel_lazy import load

    posted = r.posted
    copy = posted.get("copy")
    if posted.get("documentary") or not isinstance(copy, dict) or not (
        posted.get("carousel_at_slot") or any(k.startswith("carousel.") for k in copy)
    ):
        return posted, ""
    held = "⚠️ Carousel held. The video can still be reviewed."
    if posted.get("carousel_held"):
        return posted, held
    drawn = (load(r.run_dir) if r.run_dir is not None else None) or {}
    preview = str((r.record.get("carousel") or {}).get("note") or "")
    note = str(r.payload.get("carousel_review_note") or "")
    if (drawn.get("held") or preview.startswith("⛔ Held:") or
            any(line.startswith("🎭 The carousel would not post") for line in _current_rehearsal(r).splitlines())):
        warning = held
    elif not drawn.get("slides") and note.startswith("🖼 The carousel will not post as it is"):
        warning = held
    elif preview.startswith("⚠️ The slides were drawn."):
        warning = "⚠️ Carousel posting check incomplete. Try Preview carousel again."
    elif preview and not preview.startswith("✅"):
        warning = "⚠️ Carousel preview unavailable. Check the preview before approving."
    elif note and not drawn.get("slides"):
        warning = "⚠️ Carousel preview unavailable. Try Preview carousel again."
    else:
        return posted, ""
    # Only the displayed channel list changes. The original evidence is used for
    # Preview, approval, booking effects and the receipt after a decision.
    return {**posted, "carousel_held": warning}, warning


def when_brief(r: Review, package: tuple[dict[str, Any], str] | None = None) -> list[str]:
    """when_line in a line each: "Goes out Fri 25 Dec 18:00 ABT · Reel, Short, carousel", "Decide by 10:00 ABT"."""
    from .review_panel import where_it_goes

    posted, warning = package or _review_package(r)
    if posted.get("posting") == "dry_run" or posted.get("scheduling_hold") or posted.get("booking_note"):
        return when_line(r, (posted, warning)).split("\n")
    slot, where = moment(posted.get("slot")), where_it_goes(posted, brief=True)
    until = moment(posted.get("closes"), brief=True)
    why = f" ({posted['slot_reason']})" if slot and posted.get("slot_reason") else ""
    return [
        (f"Goes out {slot}{why}" if slot else "Goes out as soon as you approve") + (f" · {where}" if where else ""),
        *([warning] if warning else []),
        *([r.effect] if r.effect else []),
        *([f"No hurry: it stays open until {r.stays}"] if r.stays else [f"Decide by {until}"] if until else []),
    ]


def when_line(r: Review, package: tuple[dict[str, Any], str] | None = None) -> str:
    """When and where it goes out once approved, and until when it can be decided: in the operator's own time."""
    from .review_panel import where_it_goes

    posted, warning = package or _review_package(r)
    if posted.get("posting") == "dry_run":
        first = "Approving posts nothing: this run is a test."
    elif posted.get("scheduling_hold"):  # QF-73: Approve cannot post it yet
        first = f"Waits for a time: {posted['scheduling_hold']}"
    else:
        slot, where = moment(posted.get("slot")), where_it_goes(posted)
        why = f" ({posted['slot_reason']})" if slot and posted.get("slot_reason") else ""
        first = (f"Goes out {slot}{why}" if slot else "Goes out as soon as you approve") + (
            f": {where}." if where else "."
        )
    until = moment(posted.get("closes"))
    note = f"⚠️ {posted['booking_note']}" if posted.get("booking_note") else ""
    return "\n".join(x for x in (first, warning, r.effect, f"No hurry: it stays open until {r.stays}." if r.stays else
                                f"Decide by {until}." if until else "", note) if x)


def moment(value: Any, brief: bool = False) -> str:
    """A time in the operator's zone, with its day; `brief`: today's without it."""
    from datetime import datetime

    from .local_time import local, show

    try:
        at = datetime.fromisoformat(str(value))
        return show(at, "%H:%M %Z" if brief and local(at).date() == local().date() else "%a %d %b %H:%M %Z")
    except (TypeError, ValueError):
        return ""


def _said(v: Verdict, more: list[str]) -> dict[str, Any]:
    return para(bold(v.head), *(["\n" + "\n".join(more)] if more else []))


CAPTION_ROOM = 1024 - 40  # a video's text, less the line that says LIVE or TEST


def markup(text: Any) -> str:
    """A rich text as the HTML of a caption."""
    if isinstance(text, list):
        return "".join(markup(t) for t in text)
    if isinstance(text, dict):
        inner = markup(text.get("text", ""))
        return f"<b>{inner}</b>" if text.get("type") == "bold" else inner
    return html.escape(str(text))


def as_caption(first: str, blocks: list[dict[str, Any]]) -> str:
    """A page as a video's words, a line under the other with no empty ones, so the video itself stays in sight. One
    that is too long has its longest part cut at a word, and says where the whole of it stands. A folded block is only
    above."""
    parts = [["plain", first]]
    for b in blocks:
        if b["type"] == "blockquote":
            parts.append(["quote", "\n".join(words(x["text"]) for x in b["blocks"])])
        elif b["type"] in ("paragraph", "heading"):
            parts.append(["plain", b["text"]])
    over = sum(_units(words(t)) + 1 for _, t in parts) - CAPTION_ROOM
    while over > 0:
        n = max(range(1, len(parts)), key=lambda i: (parts[i][0] == "quote", _units(words(parts[i][1]))))
        kind, text = parts[n][0], words(parts[n][1])
        kept = text[: max(40, len(text) - over - 30)].rsplit(" ", 1)[0] + "… (whole in the card above)"
        if len(kept) >= len(text):
            break
        parts[n] = [kind, kept]
        over = sum(_units(words(t)) + 1 for _, t in parts) - CAPTION_ROOM
    out = ""
    for kind, text in parts:  # a quote stands apart by itself: a line break beside it would be an empty line
        out += (
            f"<blockquote>{markup(text)}</blockquote>"
            if kind == "quote"
            else ("\n" if out and not out.endswith("</blockquote>") else "") + markup(text)
        )
    return out


# ------------------------------------------------------------------ the sections
def pictures(r: Review) -> list[dict[str, Any]]:
    """The cover, pictures of the finished video, each drawn picture beside its sources, and the carousel. One that
    Telegram did not take is counted, never left out in silence."""
    out: list[dict[str, Any]] = []
    missing = 0

    def ready(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        nonlocal missing
        shown = [i for i in items if i.get("id")]
        missing += len(items) - len(shown)
        return shown

    covers = ready(r.record.get("covers") or [])
    if covers:
        out += [head("Cover"), photos([c["id"] for c in covers], "collage")]
        if len(covers) > 1:
            out.append(para("Left: the Reel. Right: how it stands on your profile."))
    frames = ready(r.record.get("frames") or [])
    if frames:
        out += [head(f"Pictures · {len(frames)} from the video"), photos([f["id"] for f in frames])]
    listed = r.record.get("pictures") or []
    drawn = ready([p for p in listed if not _slide(p)])
    if drawn:
        out.append(head(f"Drawn pictures · {len(drawn)}, each beside its source"))
        for p in drawn:
            out += [photo(p["id"]), *lines(p.get("caption"))]
    slides = ready([p for p in listed if _slide(p)])
    preview = r.record.get("carousel") or {}
    if slides:
        out += [head(f"Carousel · {len(slides)} slides, posted too"), photos([s["id"] for s in slides])]
    elif preview:
        pages = ready(preview.get("pages") or [])
        out.append(head("Carousel · preview"))
        out += lines(preview.get("note"))
        if pages:
            out.append(photos([p["id"] for p in pages]))
            for p in pages:
                out += lines(p.get("caption"))
    if missing:
        out.append(para(f"⚠️ {missing} picture{'s' if missing != 1 else ''} could not be shown here."))
    return out


def _slide(picture: dict[str, Any]) -> bool:
    return Path(str(picture.get("path") or "")).parent.name == "carousel"


def voice_flag(r: Review) -> str:
    from .telegram_bot import _run_json
    from .voice_licence import overclaim_flag

    return overclaim_flag(_run_json(r.run_dir, "voice.json"), short=True)


def _source_lines(r: Review) -> list[str]:
    from . import source_warn

    return source_warn.card_lines(r.payload, r.run_dir, r.sources)


def notes(r: Review, source_lines: list[str] | None = None) -> list[str]:
    """Every note the run left for this decision, but the checks' own: whole, each on its own line. The voice's licence
    and a change of the voice come first (QF-127, QF-77), then a sensitive topic (QF-73)."""
    from .asset_names import operator_text
    from .provider_watch import voice_change_line
    from .story_retired import about_story
    from .telegram_bot import (
        _second_check_line,
        design_card_notes,
        figure_hedge_lines,
        glyph_notes,
        layout_hold_lines,
    )
    from .video_qa import REEL_GRAPHIC

    p, flag = {**r.payload, "rehearsal_note": _current_rehearsal(r)}, voice_flag(r)
    out = [flag, plain_text(voice_change_line(p.get("voice_provider_review")))]
    from .carousel_lazy import load as slides

    drawn = (slides(r.run_dir) if r.run_dir is not None else None) or {}
    done = bool(drawn.get("slides")) and not drawn.get("held")   # a later Preview drew it: that note is answered
    from .second_check import card_note   # rc102: what was missing when the video was made may be made up since

    kept = [plain_text(card_note(str(p[k]), p, r.run_dir) if k == "models_note" else p[k]) for k in NOTE_KEYS
            if p.get(k) and not (flag and k == "voice_note") and not (done and k == "carousel_review_note")]
    out += [n for n in kept if SENSITIVE_CHIP in n]
    out += _source_lines(r) if source_lines is None else source_lines
    out += [n for n in kept if SENSITIVE_CHIP not in n]
    where = list(p.get("trimmed_from") or [])
    out += [
        f"✂️ Removed after the fact check blocked it: “{s}”"
        + (f" ({where[n]})" if n < len(where) and where[n] and where[n] != "narration" else "")
        for n, s in enumerate(p.get("trimmed_sentences") or [])
    ]
    out += [f"🩹 Rewritten after the fact check blocked it: “{s}”" for s in p.get("repaired_claims") or []]
    if held := layout_hold_lines(p.get("layout_holds")):  # each with its rule: for the repairer, in the run's record
        out.append(
            f"✋ {len(held)} label{'s' if len(held) != 1 else ''} or figure{'s' if len(held) != 1 else ''} left off "
            "the graphics, because they would not read or are not proven. The run's record lists them."
        )
    out += [f"〰 Drawn with the signed hedge: {x}" for x in figure_hedge_lines(p.get("figure_hedges"))]
    out += [f"✋ Held, no real photo to draw on: {x}" for x in layout_hold_lines(p.get("photo_holds"))]
    found = p.get("beat_image_lines") or [
        f"line {c.get('beat', '?')}: {str(c.get('looked') or c.get('title', '')).removeprefix('File:')}"
        for c in p.get("beat_image_credits") or []
        if isinstance(c, dict)
    ]
    if p.get("beat_image_note"):
        note = plain_text(p["beat_image_note"])
        out.append(note.partition(":")[0] + ": " + "; ".join(found) if found else note)
    out += [plain_text(x).lstrip("· ") for x in str(p.get("qa_summary") or "").splitlines()]
    for issue in (p.get("self_healing") or {}).get("issues") or []:
        if (
            isinstance(issue, dict)
            and str(issue.get("severity", "")).lower() == "info"
            and issue.get("issue")
            and not about_story(issue)
        ):
            on = str(issue.get("card") or issue.get("type") or "")
            out.append(f"👀 {'' if on == REEL_GRAPHIC or not on else on + ': '}{issue['issue']}")
    if r.run_dir is not None and r.run_dir.is_dir():
        out += [f"🃏 {x}" for x in design_card_notes(r.run_dir)] + [f"🔤 {x}" for x in glyph_notes(r.run_dir)]
    out.append(plain_text(_second_check_line(p.get("second_check"))))
    return list(dict.fromkeys(operator_text(n) for n in out if n))


def _review_notes(r: Review, source_lines: list[str] | None = None) -> tuple[list[str], list[str]]:
    """Count the same notes in both places. A magnifier alone can also mean a check never ran."""
    findings: list[str] = []
    summaries: list[str] = []
    for line in notes(r, source_lines):
        summary = re.fullmatch(
            rf"{CLEAN} (?:\d+ sentences compared with their sources: none says more than they do\."
            r"|Automated video check: (?:no issues found|\d+ issue\(s\)))", line
        )
        (summaries if summary else findings).append(line)
    return findings, summaries


def integrity(r: Review, source_lines: list[str] | None = None) -> str:
    """Keep the claim audit distinct from any warnings about the finished sentences."""
    from .models import GOOD_VERDICTS

    lines = _source_lines(r) if source_lines is None else source_lines
    flagged = sum(line.startswith(UNSETTLED) for line in lines)
    incomplete = any(line.startswith("⚠") and not line.startswith(UNSETTLED) for line in lines)
    warning = ""
    if flagged:
        warning += f" Source check flagged {flagged} sentence{'s' if flagged != 1 else ''}."
    if incomplete:
        warning += " Source check incomplete or unavailable."
    audits, sure = r.payload.get("fact_audits") or [], r.payload.get("consensus_confidence")
    if not audits or sure is None:
        return "⚠️ Facts: no fact check is on record." + warning
    odd = sum(a.get("verdict") not in GOOD_VERDICTS for a in audits)
    return (
        ("⚠️ " if odd or warning else "")
        + f"Facts: {len(audits)} claims checked, "
        + (f"{odd} disputed or hedged" if odd or warning else "all in order")
        + f" ({sure}%)"
        + warning
    )


def checks(r: Review) -> list[dict[str, Any]]:
    """The gate's own words: what blocks first, then what is open, then the smaller findings and what passed; the run's
    other notes and its sources after them."""
    from .release import check_problems, plain_check

    stop, out = r.evidence.blockers, [head("Facts and checks")]
    if not r.checks:
        out.append(para("⚠️ Not finished: this version has no result of its checks."))
    if stop:
        out.append(
            para(
                bold(f"⛔ Blocks it · {len(stop)} check{'s' if len(stop) != 1 else ''}"),
                "".join(f"\n• {n}" for n in check_notes(stop)),
            )
        )
    rest = [c for c in r.checks if c.get("status") != "pass" and not any(c is s for s in stop)]
    if rest:
        out.append(para(bold("⚠️ To look at, not blocking"), "".join(f"\n• {n}" for n in check_notes(rest))))
    minor = [f"{plain_check(c['name'])}: {p}" for c in r.checks for p in check_problems(c, "notes", surface=REVIEW)]
    # what a passing check still says: a master made before a rule, a measure near its limit (QF-10b, QF-88)
    minor += [
        n for c in r.checks if c.get("status") == "pass" and (c.get("grandfathered") or c.get("note"))
        for n in check_notes([c])
    ]
    if minor:
        out.append(para(bold("Small findings"), "".join(f"\n• {n}" for n in minor)))
    facts = (
        [f"✅ {sum(c.get('status') == 'pass' for c in r.checks)} of {len(r.checks)} checks passed"] if r.checks else []
    )
    if r.record.get("photos"):
        facts.append(f"{r.record['photos']} photo{'s' if r.record['photos'] != 1 else ''} in the video")
    rights = [c for c in r.checks if "rights" in str(c.get("name"))]
    if rights:
        good = all(c.get("status") == "pass" for c in rights) and not voice_flag(r)
        facts.append("rights " + ("✅" if good else "⚠️"))
    if facts:
        out.append(para(" · ".join(facts)))
    # Use one snapshot even when another check finishes during the redraw.
    source_lines = _source_lines(r)
    out.append(para(integrity(r, source_lines)))
    said, summaries = _review_notes(r, source_lines)
    if summaries:
        out.append(para(bold("Check summaries"), "".join(f"\n• {n}" for n in summaries)))
    if said:
        out.append(para(bold(f"Notes · {len(said)}"), "".join(f"\n• {n}" for n in said)))
    if sources := [str(s.get("url") or "") for s in (r.payload.get("sources") or [])[:4] if isinstance(s, dict)]:
        out.append(para(bold("Sources"), "".join(f"\n📚 {s}" for s in sources if s)))
    return out


def posts(r: Review) -> list[dict[str, Any]]:
    """What Approve posts, word for word on each platform (publishable.card_record), and what the last Edit text could
    not change."""
    from .telegram_bot import _ai_label_line, _also_posted, short_caption_lines

    posted, out = r.posted, []  # the hashtags stand in the captions
    for claim in r.refused:
        out += lines(claim)
    if posted.get("error"):
        return [head("Posts"), *out, para(f"⚠️ {plain_text(posted['error'])}")]
    copy = posted.get("copy") or {}
    shorts = short_caption_lines(posted)  # rc91: posted while the credits page stands; else what follows
    main = str(copy.get("reel.caption") or r.payload.get("caption") or "")
    out.append(head("Posts"))
    for said in shorts:
        label, _, whole = said.partition("\n")
        out += [para(bold(label)), *caption_parts(whole)] if whole else [para(said)]
    if shorts:
        out.append(para(bold("With the full credits")))
    for label, value in (
        ("Title", copy.get("reel.title")),
        (f"Caption · {_units(main)} characters", main),
        ("First comment", copy.get("reel.first_comment")),
        ("Carousel caption", copy.get("carousel.instagram") if posted.get("carousel_own") else ""),
    ):
        if value:
            out += [para(bold(label)), *caption_parts(str(value))]
    if held := [plain_text(h) for h in posted.get("copy_held") or []]:
        out += [para(bold("⚠️ In these words")), *[para(f"• {h}") for h in held]]
    if posted.get("carousel_held"):
        out.append(para(f"⚠️ The carousel will not go out: {plain_text(posted['carousel_held'])}"))
    if also := _also_posted({**posted, "copy_held": []}, copy, short_captions=False):
        out.append(folded(f"Also posted, word for word · {len(also)}", [para(f"• {plain_text(a)}") for a in also]))
    poll = r.payload.get("poll") or {}
    if poll.get("question") and len(poll.get("options") or []) >= 2:
        out.append(para(f"📊 Poll: {poll['question']} (A: {poll['options'][0]} / B: {poll['options'][1]})"))
    return out + _by_name(r, lambda: lines(_ai_label_line(posted)))


def caption_parts(text: str) -> list[dict[str, Any]]:
    """A caption as it is posted: its words open, its long block of credits folded to one line."""
    from .credits import split_attribution

    own, credits = split_attribution(text)
    if len(credits) < 2:
        return [quote(text)]
    return [quote(own), folded(f"Credits · {len(credits)}", [para(c) for c in credits])]


def _units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


BRIEF = 84  # a finding under the video is cut to about two lines; the card above has it whole


def brief(r: Review, v: Verdict, notice: str = "") -> list[dict[str, Any]]:
    """What stands under the video: the verdict, and in a line each when it goes out and until when it can be decided,
    or why it cannot be approved and what fixes it (the words of the button in Approve's place)."""
    rest = v.brief
    if not v.ok:
        from .notifications import clip

        fix = (v.fix or {}).get("text", "").partition(" ")[2].lower()
        rest = [clip(v.more[0], BRIEF), *([f"Fix: {fix} (more above)"] if fix else [])]
    said = v.head + (" above" if re.search(r" notes?$", v.head) else "")  # they stand in the card over the video
    return [para(bold(said), *("\n" + x for x in rest))] + ([para(bold(notice))] if notice else [])


def decision(r: Review, v: Verdict | None, lead: list[str] | None = None, notice: str = "") -> list[dict[str, Any]]:
    """What stands with the buttons: whether it can be approved, when it goes out, which episode this decides. `lead`: a
    decided review's own lines instead. `notice`: what the last tap or text did."""
    out = []
    if lead:
        out = [para(bold(lead[0]), "".join("\n" + x for x in lead[1:]))]
    elif v:
        out = [para(bold(v.head), *(["\n" + v.short] if v.short else []))]
    return out + ([para(bold(notice))] if notice else [])


def named(r: Review, tag: str) -> str:
    """The first line under the video: "🔴 LIVE · Derinkuyu · run #89 · review 1 of 2". The title stands in the card."""
    return " · ".join(x for x in (tag, r.short, f"run #{r.key}", r.place) if x)


def card(
    r: Review, v: Verdict | None = None, *, lead: list[str] | None = None, notice: str = "", under: bool = False
) -> list[dict[str, Any]]:
    """The whole review. With its video under it (`under`) the decision stands there, and the card has the verdict only
    when it is more than fits there. Alone it has the verdict at the top and, with the buttons, once more at the end."""
    length, narration = measured_length(r.evidence.report), str(r.payload.get("narration_script") or "").strip()
    count = int(r.payload.get("word_count") or len(narration.split()))
    facts = [f"{length:.0f} s"] if length is not None else []
    out = r.top()
    if lead:
        out.append(decision(r, v, lead)[0])
    elif v and not (under and v.ok):
        out.append(_said(v, v.more))
    if r.first:
        out.append(para("⏰ ", r.first))
    if r.note:
        out.append(para("🔄 ", bold("You asked for: "), r.note))
    out += [head(" · ".join(["What is said", *facts, f"{count} words"]))]
    out.append(quote(narration) if narration else para("The run records no narration."))
    out += pictures(r) + _by_name(r, lambda: checks(r)) + posts(r)
    from .telegram_bot import origin_label

    made = (
        [f"Written by {origin_label(str(r.payload['origin']), r.payload.get('llm_models'))}"]
        if r.payload.get("origin")
        else []
    )
    cost = plain_text(r.cost)
    if cost or made:
        out += [head("Cost"), para("\n".join([*([cost] if cost else []), *made]))]
    if (v or lead) and not under:
        if not lead:
            out.append(para("You are deciding ", bold(r.short), f", run #{r.key}."))
        out += decision(r, v, lead, notice)
    return fit(out)
