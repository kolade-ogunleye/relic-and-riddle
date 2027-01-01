"""📋 Queue (rc93): one line and one number for each topic, the ready ones first; the number opens the topic's own page
with what can be done with it. And the queue in two lines, for this page and for Home: how many are ready, what the
others wait for, and what the next night does about it.

What a topic waits for is topic_intake's answer, from the sets the screens keep counted (control.intakes); what the
night takes on is counted by the night's own rules (topic_intake.next_step). Nothing here is stored."""

from __future__ import annotations

import html
import re
import sqlite3
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from . import anniversaries, config, topic_intake, variety
from .telegram_ui import BUTTON_LIMIT, HOME

PAGE = 8  # topics a page: two rows of numbers
BACK = [{"text": "← Queue", "callback_data": "qrefresh:"}, HOME]
NAME = 26  # characters of a topic's name in a line


def name(topic: dict[str, Any], room: int = NAME) -> str:
    from .db import name_within, short_title

    return name_within(
        short_title(topic.get("title") or topic["id"]), room, str((topic.get("location") or {}).get("name") or "")
    )


# a name in a button neither ends nor begins with one of these
SMALL = {"a", "an", "the", "of", "with", "and", "&", "in", "at", "to", "for", "on", "from", "by", "who", "is", "not"}
KINDS_OF_PLACE = {"city", "town", "gallery"}  # "Underground City of Derinkuyu" is known as Derinkuyu


def on_button(topic: dict[str, Any], room: int) -> str:
    """A topic's name in a button: its short title whole when that fits, else the part of it that names the thing, in
    whole words, or "" when no part does (a lone adjective names nothing): what is somebody's ("Jefferson's Giant
    Claw": "Giant Claw"), the first of two ("Mary Anning and the Seashells": "Mary Anning"), the place when the title
    has it, what it is ("Unicorn Throne of Denmark": "Unicorn Throne"), what name_within finds, else its last words,
    two at least ("Roman Self-Healing Concrete": "Self-Healing Concrete")."""
    from .db import short_title

    whole = " ".join(short_title(topic.get("title") or topic["id"]).split()).replace("’", "'")
    if len(whole) <= room:
        return whole
    place = str((topic.get("location") or {}).get("name") or "")
    of, _, _ = whole.rpartition(" of ")
    found = name(topic, room)
    both = re.split(r" and | & ", whole)[0]
    parts = [
        whole.partition("'s ")[2],
        whole.partition(", ")[0],  # "Joyeuse, the Sword of Charlemagne"
        both if " " in both else "",  # not "Natural" of "Natural and Cultural Heritage"
        place if place and place.casefold() in whole.casefold() else "",
        of if " " in of and of.split()[-1].casefold() not in KINDS_OF_PLACE else "",
        "" if found.endswith("…") or "'s " in whole else found,  # never "Youth" of "Florida's Fountain of Youth"
    ]
    words = whole.split()
    parts += [" ".join(words[k:]) for k in range(1, len(words) - 1) if words[k].casefold() not in SMALL]
    return next((p for p in parts if p and p != whole and len(p) <= room), "")


def make_words(verb: str, topic: dict[str, Any]) -> str:
    """ "🎬 Make Lycurgus Cup now", within a button's room; without "now" where the name then stands whole."""
    room = BUTTON_LIMIT - len(f"{verb} ")
    whole = on_button(topic, room)
    if not whole:
        return f"{verb} the next one now"  # its name stands in the text above
    return f"{verb} {whole} now" if len(whole) + len(" now") <= room else f"{verb} {whole}"


# ------------------------------------------------------------------ the queue in two lines
def summary(db, topics: list[dict[str, Any]], states, holds: dict[str, str], assets_dir=None) -> list[str]:
    """ "3 topics ready, 57 wait: 48 for pictures, 9 for facts" and what the next night does (HTML)."""
    from .control import COUNTING_POOLS, search_steps

    if not topics:
        return ["📋 The queue is empty"]
    if states is None:  # drawn again once they are counted
        return [f"📋 {len(topics)} topics in the queue · {COUNTING_POOLS}"]
    held = [t for t in topics if t["id"] in holds]  # neither a run nor the night takes one
    ready = [t for t in topics if states[t["id"]].ready and t["id"] not in holds]
    rest = [t for t in topics if not states[t["id"]].ready and t["id"] not in holds]
    free = len(ready)
    head = f"📋 <b>{free or 'No'} topic{' is' if free == 1 else 's are' if free else ' is'} ready</b>" + (
        f", {len(held)} on hold" if held else ""
    )
    if not rest:
        return [head]
    waiting, steps = [states[t["id"]] for t in rest], search_steps(rest, assets_dir)
    counts = Counter(waits(db, topics, states, holds, assets_dir).values())
    said = ", ".join(f"{counts[kind]} {WAITS[kind]}" for kind in WAITS if counts[kind])
    return [f"{head}, {len(rest)} wait{'s' if len(rest) == 1 else ''}: {said}", night(db, waiting, steps, free)]


# what a topic waits for, in the words of every page (summary, the buttons, Pictures)
PICTURES, FACTS, DAY, TONIGHT, LOOK, PAGE_ = "pictures", "facts", "day", "tonight", "look", "page"
WAITS = {
    PICTURES: "for pictures",
    FACTS: "for facts",
    DAY: "for their day",
    TONIGHT: "for the bot's look",   # a few topics a night (night), so none is promised tonight
    LOOK: "for your look",
    PAGE_: "for a Wikipedia page",
}
YOURS = (LOOK, PAGE_)  # these wait for you


def waits(db, topics: list[dict[str, Any]], states, holds: dict[str, str], assets_dir=None) -> dict[str, str]:
    """{topic id: what it waits for} of the topics that are neither ready nor on hold; {} while the sets are counted.
    The one answer of Home, Queue and Pictures. Enough pictures that nobody approved wait for a look: the night's, or
    yours where you decided on the set or this bot has no night. A subject page to confirm is a matter of its own. Too
    few pictures are pictures, whoever chose them."""
    from . import today
    from .control import search_steps

    if states is None:
        return {}
    rest = [t for t in topics if not states[t["id"]].ready and t["id"] not in holds]
    steps, nightly = search_steps(rest, assets_dir), today.due_time(db, time.time()) is not None
    out = {}
    for t in rest:
        kind = states[t["id"]].kind
        if kind == topic_intake.APPROVE:
            out[t["id"]] = TONIGHT if nightly and steps[t["id"]][0] == topic_intake.LOOK else LOOK
        else:
            out[t["id"]] = {
                topic_intake.FACTS: FACTS,
                topic_intake.DATED: DAY,
                topic_intake.IDENTITY: PAGE_,
                topic_intake.UNREADABLE: LOOK,
            }.get(kind, PICTURES)
    return out


def look_button(topics: list[dict[str, Any]], waiting: dict[str, str]) -> dict[str, str] | None:
    """The way to what waits for you (waits): one topic's own pictures, or the list that begins with those."""
    from .telegram_images import topic_ref

    for kind, many, one, bare in (
        (LOOK, "🖼 Pictures for your look", "🖼 See", "the pictures"),
        (PAGE_, "📖 Pages to confirm", "📖 Page for", "its pictures"),
    ):
        found = [t for t in topics if waiting.get(t["id"]) == kind]
        if len(found) > 1:
            return {"text": many, "callback_data": "cimages:"}
        if found:
            called = on_button(found[0], BUTTON_LIMIT - len(one) - 1) or bare
            return {"text": f"{one} {called}", "callback_data": f"v2.pics:{topic_ref(found[0]['id'])}"}
    return None


def night(db, waiting: list[topic_intake.Intake], steps: dict[str, tuple[str, datetime | None]], ready: int) -> str:
    """What the next night does about the topics it may work on: at most its share. `waiting`, `steps`, `ready`: without
    the topics on hold, which it never sees. A bot with no daily run has no night."""
    from . import today
    from .asset_pipeline import rate_limit_hold

    if today.due_time(db, time.time()) is None:
        return "🌙 This bot has no nightly search: it looks when you ask"
    by = datetime.now(UTC) + timedelta(days=1)
    fill = topic_intake.filling(ready)
    searches = topic_intake.FILL_SEARCHES if fill else topic_intake.SEARCHES_PER_NIGHT
    reviews = topic_intake.FILL_REVIEWS if fill else topic_intake.REVIEWS_PER_NIGHT
    sheets = min(topic_intake.FILL_SHEETS, topic_intake.FILL_UNTIL - ready) if fill else topic_intake.SHEETS_PER_NIGHT
    search = sum(step == topic_intake.SEARCH and at is not None and at <= by for step, at in steps.values())
    look = sum(step == topic_intake.LOOK for step, _ in steps.values())
    facts = sum(s.kind == topic_intake.FACTS and not s.failed for s in waiting)
    n = min(searches, search) + min(reviews, look) + min(sheets, facts)
    if not n:
        return "🌙 None of them is due tonight"
    if (held := rate_limit_hold()) and held > by - timedelta(hours=12):
        return "🌙 Wikipedia asked us to wait, so tonight may bring nothing"
    return f"🌙 Tonight it works on {'one' if n == 1 else f'up to {n}'} of them"


def verb(states, offer: dict[str, Any]) -> str:
    """The one-tap button's words: a topic whose facts are not proven yet can be tried, not promised."""
    state = (states or {}).get(offer["id"])
    return "🎬 Make" if state is None or state.ready or state.kind == topic_intake.DATED else "🎬 Try"


# ------------------------------------------------------------------ one topic, in words
def short_state(
    topic_id: str, state: topic_intake.Intake | None, hold: str, busy: str | None, waiting: str = ""
) -> str:
    """What a topic's line says after its name. `waiting`: what it waits for (waits)."""
    from .db import HOLD_OUTAGE, HOLD_REVIEW, HOLD_TIMEOUT, HOLD_WORDS

    if topic_id == busy:
        return "being made"
    if hold:
        return {
            HOLD_WORDS[HOLD_REVIEW]: "its review waits",
            HOLD_WORDS[HOLD_TIMEOUT]: "review closed undecided",
            HOLD_WORDS[HOLD_OUTAGE]: "its run stopped",
        }.get(hold, "on hold")
    if state is None:
        return "being counted"
    if state.ready:
        return "ready"
    if state.kind == topic_intake.FACTS:
        return "too few facts" if state.failed else "facts to prove"
    if state.kind == topic_intake.DATED:
        return state.why.partition(" (")[0].removeprefix("Ready: ")
    if state.kind == topic_intake.MISSED:
        return "its picture not found"
    if state.kind == topic_intake.IDENTITY:
        return "which page is it about?"
    if state.kind == topic_intake.UNREADABLE:
        return "pictures unreadable"
    if state.kind == topic_intake.APPROVE:
        return "the bot looks at them" if waiting == TONIGHT else "pictures to look at"
    return f"pictures {state.have} of {state.need}" if state.have else "no pictures yet"


def _order(db, queued: list[dict[str, Any]], states, holds: dict[str, str]) -> list[dict[str, Any]]:
    """As production would take them: ready, then the waiting ones, the most hopeful first; those on hold after the
    ready ones."""
    try:
        rank = {t["id"]: n for n, t in enumerate(topic_intake.in_order(db.ranked_topics(), states or {}))}
    except Exception:  # noqa: BLE001 - every topic is held, or the order cannot be read: as they were added
        rank = {}
    from . import autopilot, recovery

    resting = recovery.resting(db) if autopilot.active(db) else set()

    def key(t):
        state = states[t["id"]] if states else None
        can, held = state is None or state.pictures_ready, t["id"] in holds
        moved, ready = (t.get("priority") or 0) > 0 and t["id"] not in resting, state is None or state.ready
        # as the run takes them: what you moved to the front, once it can be started; the ready ones; those on hold
        place = 0 if moved and can and not held else 1 if ready and not held else 2 if ready else 3 if moved else 4
        return place, rank.get(t["id"], len(rank))

    return sorted(queued, key=key)


def _screen(db, assets_dir=None):
    from .control import count_wait, intakes

    topics = db.list_all_topics()
    queued = [t for t in topics if t.get("status") == "queued"]
    return (
        {t["id"]: n for n, t in enumerate(topics, 1)},
        queued,
        intakes(db, queued, wait=count_wait(), assets_dir=assets_dir),
        db.topic_holds(),
    )


@topic_intake.one_look()
def page(
    db,
    assets_dir,
    busy: str | None,
    number: int = 0,
    show_all: bool = False,
    said: str = "",
    undo: dict[str, str] | None = None,
) -> tuple[str, list[list[dict[str, str]]]]:
    """The queue. `busy`: the topic being made or started; `said`: what a tap just did, above the list."""
    from .control import batch_remaining, batch_waits, end_expired_batch, offer_button, pager, render_offer
    from .telegram_images import topic_ref

    serial, queued, states, holds = _screen(db, assets_dir)
    aside = restorable(db)
    rows = _order(db, queued, states, holds)
    pages = 1 if show_all else max(1, -(-len(rows) // PAGE))
    number = max(0, min(number, pages - 1))
    shown = rows if show_all else rows[number * PAGE : (number + 1) * PAGE]
    lines = ["📋 <b>Queue</b>" + (f" · page {number + 1} of {pages}" if pages > 1 else "")]
    if said:
        lines += ["", said]
    if not queued:
        lines += ["", "Nothing waits here. No video can be made until a topic is added."]
    else:
        lines += ["", *(x.removeprefix("📋 ") for x in summary(db, queued, states, holds, assets_dir))]
    making = next((t for t in db.list_all_topics() if t["id"] == busy), None) if busy else None
    if making:
        lines += ["", f"⏳ <b>{html.escape(name(making, 40))}</b> is being made"]
        end_expired_batch(db)
        if left := batch_remaining(db):
            lines.append(f"{left} more start{'s' if left == 1 else ''} after it")
    if held := batch_waits(db):   # rc102
        lines += ["", held]
    lines += [""] if shown else []
    waiting = waits(db, queued, states, holds, assets_dir)
    for t in shown:
        state = states.get(t["id"]) if states else None
        said_ = short_state(t["id"], state, holds.get(t["id"], ""), busy, waiting.get(t["id"], ""))
        mark = "🟢 " if said_ == "ready" else ""
        first = "⬆️ " if (t.get("priority") or 0) > 0 else ""
        lines.append(f"{serial[t['id']]}. {first}{html.escape(name(t))} · {mark}{html.escape(said_)}")
    # Make stands under the numbers, never where a tap on this page's first row (Put it back) or on another page's
    # button was: the second half of a double tap started a run
    buttons: list[list[dict[str, str]]] = [[undo]] if undo else []
    if held:
        from .control import resume_button
        buttons.append([resume_button(db)])
    if busy:
        buttons.append([{"text": "⏳ Show the progress", "callback_data": "cprog:"}])
    numbers = [
        {"text": str(serial[t["id"]]), "callback_data": f"v2.topic:{topic_ref(t['id'])}"}
        for t in sorted(shown[:80], key=lambda t: serial[t["id"]])  # by their number: easy to find
    ]
    buttons += [numbers[k : k + 4] for k in range(0, len(numbers), 4)]
    buttons += pager("qpage:", number, pages)
    if len(shown) > 80:   # a message holds about 100 buttons
        lines += ["", "Buttons for the first 80; the others have theirs on the Queue pages."]
        buttons.append([{"text": "📋 Queue pages", "callback_data": "qpage:0"}])
    if look := look_button(queued, waiting) if not number else None:
        buttons.append([look])
    if not busy:
        offer, _ = render_offer(db, assets_dir) if queued and not number else (None, False)
        if offer:
            make = offer_button(offer, serial.get(offer["id"]), verb(states, offer))
            buttons.append([make if undo else {**make, "style": "primary"}])
    ideas = {"text": "💡 Ideas", "callback_data": "cideas:"}
    if not queued:
        ideas["style"] = "primary"
    buttons.append(
        [ideas] + ([{"text": f"📥 Set aside ({len(aside)})", "callback_data": "v2.aside:"}] if aside else [])
    )
    return "\n".join(lines), buttons + [[HOME]]


# ------------------------------------------------------------------ one topic's page
def find(db, ref: str) -> tuple[int, dict[str, Any]] | None:
    from .telegram_images import topic_id_of

    wanted = topic_id_of(db, ref)
    return next(((n, t) for n, t in enumerate(db.list_all_topics(), 1) if t["id"] == wanted), None)


@topic_intake.one_look()
def topic_page(db, assets_dir, ref: str, busy: str | None, said: str = "") -> tuple[str, list[list[dict[str, str]]]]:
    """One topic: whether it can be made, or what it waits for, and what can be done with it."""
    from .control import STATUS_WORDS, intakes, count_wait, render_blocker
    from .telegram_images import last_picture_shortage, topic_ref

    found = find(db, ref)
    if not found:
        return "📋 <b>That topic is gone</b>\nNothing was changed.", [[HOME]]
    serial, t = found
    token = topic_ref(t["id"])
    lines = ([said, ""] if said else []) + [f"<b>{serial}. {html.escape(t['title'])}</b>"]
    pictures = {"text": "🖼 Its pictures", "callback_data": f"v2.pics:{token}"}
    if t.get("status") != "queued":
        status = str(t.get("status") or "")
        where = STATUS_WORDS.get(status) or status
        lines += [
            "",
            "⏳ It is being made now." if t["id"] == busy else f"It is not in the queue: {html.escape(where)}.",
        ]
        if t["id"] != busy and (shortage := last_picture_shortage(db, t["id"])):
            lines.append("⚠️ " + shortage)
        back = t["id"] in {r["id"] for r in restorable(db)}
        if back and t.get("times_published"):
            lines.append("A video of it went out already. Back in the queue, it gets a new one.")
        return "\n".join(lines), (
            [[{"text": "⏳ Show the progress", "callback_data": "cprog:"}]] if t["id"] == busy else []
        ) + [[pictures]] + ([[{"text": "↩️ Put it back", "callback_data": f"v2.back:{token}"}]] if back else []) + [BACK]
    states = intakes(db, [t], wait=count_wait(), assets_dir=assets_dir)
    state, hold = (states or {}).get(t["id"]), db.topic_holds().get(t["id"], "")
    from .recovery import rest_until

    rest = rest_until(db, t["id"])   # its run has just stopped: the others go first, wherever you had moved it
    front = (t.get("priority") or 0) > 0 and not rest
    lines.append("In the queue" + (" · moved to the front" if front else "") + f" · about {variety.category(t)}")
    blocked = "" if state is None else render_blocker(db, t, assets_dir)
    missed = state is not None and state.kind == topic_intake.MISSED  # a run you start takes it, none by itself
    can = state is not None and (state.pictures_ready or missed or state.pending) and not hold and not blocked
    if state is None:
        from .control import COUNTING_POOLS

        lines += ["", f"⏳ {COUNTING_POOLS}"]
    elif hold:
        lines += ["", f"⏸ {html.escape(hold)}"]
    elif can:
        if state.kind == topic_intake.DATED:
            lines += ["", f"🟢 <b>{html.escape(state.why)}.</b>"]
        elif missed:
            lines += ["", f"🟡 <b>{html.escape(state.why)}.</b> So it is not made by itself; you can start it."]
        elif state.kind == topic_intake.FACTS:
            lines += [
                "",
                "🟡 <b>Its pictures are ready, its facts are not proven.</b> A run looks them up first; with too "
                "few it stops, and nothing is made.",
            ]
        elif state.pending:
            lines += ["", f"🟡 <b>{html.escape(state.why)}.</b> The bot looks at them by itself, or first when you "
                      "start it."]
        else:
            lines += ["", "🟢 <b>Ready.</b>"]
        if state.need and state.have == state.need and not state.pending:
            lines.append(f"⚠️ Only the minimum of {state.need} pictures. The final edit may need more.")
        if t["id"] != busy and (shortage := last_picture_shortage(db, t["id"])):
            lines.append("⚠️ " + shortage)
        if not busy and config.POST_SCHEDULING:
            from . import own_time
            try:
                spacing = own_time.queue_spacing(db, t["id"])
            except (KeyError, ValueError, TypeError, AttributeError, OverflowError, sqlite3.Error):
                spacing = "Check Posting first. The effect on other carousels is unavailable."
            if spacing:
                lines.append("⚠️ <b>Before rendering</b> · " + html.escape(spacing))
        lines.append("The video comes to you for review; nothing goes out without your yes.")
        if (seconds := _usual()) is not None:
            lines.append(f"It takes about {round(seconds / 60)} minutes.")
    else:
        lines += ["", f"🟡 {html.escape(state.why or blocked)}."]
        lines.append(_what_helps(db, t, state, assets_dir))
    if rest:
        from .daily_message import CAUSES
        from .local_time import show

        until, cause, ends = rest
        lines.append(f"🕒 The other topics go first until {show(until.timestamp(), '%a %d %b %H:%M %Z')}: "
                     f"{CAUSES[cause]}." + (" Move to the front ends this wait." if ends else ""))
    if state and state.authority:
        backed = state.authority
        backed = backed[:1].lower() + backed[1:] if backed.startswith("Backed") else backed
        lines.append(f"📚 Its facts: {backed}")
    if day := anniversaries.card_line(t):
        lines.append(day)
    make = {"text": f"{verb(states, t)} it now", "callback_data": f"v2.make:{token}", "style": "primary"}
    rows = [[pictures]]  # Make comes last: a second tap on this topic's number never lands on it
    if hold and (way := _hold_ends(db, t["id"], hold)):
        rows.append([way])
    if not front and (not rest or rest[2]):
        rows.append([{"text": "⬆️ Move to the front", "callback_data": f"v2.front:{token}"}])
    rows.append([{"text": "🗑 Take it out", "callback_data": f"v2.out:{token}"}])
    if can and not busy:
        if config.documentary_enabled():
            rows.append([{"text": "🎬 Reel + 16:9 documentary", "callback_data": f"qdoc:{token}"}])
        rows.append([make])
    return "\n".join(lines), rows + [BACK]


def _hold_ends(db, topic_id: str, hold: str) -> dict[str, str] | None:
    """The button that ends a topic's hold, when a tap of yours can: its review, or its stopped run (rc103: the page
    named the place and had no way there)."""
    from . import notifications
    from .db import HOLD_OUTAGE, HOLD_REVIEW, HOLD_TIMEOUT, HOLD_WORDS

    def of(runs) -> str | None:
        return next((r for r in runs if (db.get_run(r) or {}).get("topic_id") == topic_id), None)

    if hold == HOLD_WORDS[HOLD_TIMEOUT] and (run := of(r["run_id"] for r in db.older_reviews())):
        return {"text": "🎬 Open again", "callback_data": f"v2.again:{db.run_key(run)}"}
    if hold == HOLD_WORDS[HOLD_REVIEW] and (run := of(r[0] for r in db.waiting_reviews())):
        return {"text": "🎬 Open the review", "callback_data": f"rvshow:{db.run_key(run)}"}
    if hold == HOLD_WORDS[HOLD_OUTAGE] and (run := db.outage_hold(topic_id)):
        return notifications.try_again_action(db, run, late=True)   # only a run whose work is kept holds its topic
    return None


def _moved(db, topic: dict[str, Any], called: str, assets_dir) -> str:
    """What Move to the front did: "The next video" only of the one that is."""
    from .control import next_made, search_steps

    moved = f"⬆️ Moved to the front: {called}"
    if hold := db.topic_holds().get(topic["id"]):
        why = hold.removeprefix("Held: ").rstrip(".")
        return f"{moved}\n⏸ On hold: {html.escape(why)}. It is made after that."
    found, _ = next_made(db, assets_dir)
    if found and found["id"] == topic["id"]:
        return f"⬆️ The next video: {called}"
    state = topic_intake.state(topic, assets_dir)
    if state.kind == topic_intake.DATED:
        return f"{moved}\n🗓 {html.escape(state.why)}: it is not made before."
    if state.kind == topic_intake.MISSED:
        return (f"{moved}\n🟡 It is still not made by itself: open it to make it now, or send a picture of what it "
                "asks about.")
    if state.pictures_ready:
        return moved
    waiting = waits(db, [topic], {topic["id"]: state}, {}, assets_dir).get(topic["id"])
    if waiting in YOURS or search_steps([topic], assets_dir)[topic["id"]][0] == topic_intake.YOU:
        return f"{moved}\n🟡 {_what_helps(db, topic, state, assets_dir)}"
    said = html.escape(short_state(topic["id"], state, "", None))
    return (f"{moved}\n⏳ It waits ({said}), so the next run looks for its pictures first and makes another topic if "
            "it finds too few.")


def _what_helps(db, topic: dict[str, Any], state: topic_intake.Intake, assets_dir) -> str:
    """What brings a waiting topic on: nothing of yours, or what it asks of you."""
    from .control import search_steps

    waiting = waits(db, [topic], {topic["id"]: state}, {}, assets_dir).get(topic["id"])
    if waiting == LOOK:
        return "Look through its pictures and approve them."
    if waiting == TONIGHT:
        return "The bot looks through them by itself, a few topics a night."
    if waiting == PAGE_:
        return "Name its Wikipedia page on its pictures' page; then its pictures are looked for."
    if waiting == PICTURES and search_steps([topic], assets_dir)[topic["id"]][0] == topic_intake.YOU:
        return "You decided on this set, so the nights leave it alone: find more pictures, or send your own."
    return "It joins the ready ones by itself."


def _usual() -> float | None:
    from .telegram_bot import typical_run_seconds

    try:
        return typical_run_seconds()
    except OSError:
        return None


def act(db, assets_dir, verb: str, ref: str, busy: str | None) -> tuple[str, list[list[dict[str, str]]]]:
    """Move to the front, Take it out, Put it back: done at once, said above the queue, each with its way back."""
    from .control import stale_topics

    ref, _, bumped = ref.partition(":")
    found = find(db, ref)
    if not found:
        return page(db, assets_dir, busy, said="That topic is gone. Nothing was changed.")
    t = found[1]
    called = f"<b>{html.escape(name(t, 40))}</b>"
    if verb == "v2.front":
        from .recovery import to_front

        if not to_front(db, t["id"]):
            return topic_page(
                db, assets_dir, ref, busy, "It could not be moved: it left the queue. Nothing was changed."
            )
        return page(db, assets_dir, busy, said=_moved(db, db.get_topic_by_id(t["id"]) or t, called, assets_dir))
    if verb == "v2.out":
        first = (t.get("priority") or 0) > 0
        if not db.archive_topics([t["id"]], f"Take out {t['title']}"):
            return topic_page(db, assets_dir, ref, busy, "It is not in the queue any more. Nothing was changed.")
        undo = {"text": "↩️ Put it back", "callback_data": f"v2.back:{ref}{':1' if first else ''}", "style": "primary"}
        return page(db, assets_dir, busy, said=f"🗑 Taken out: {called}", undo=undo)
    if not db.requeue_topic(t["id"], stale=t["id"] in stale_topics(db)):
        there = t.get("status") == "queued"
        return page(
            db,
            assets_dir,
            busy,
            said=f"{called} is in the queue already."
            if there
            else f"{called} cannot go back now: a video of it is still open. Nothing was changed.",
        )
    if bumped:
        db.bump_topic(t["id"])
    return page(db, assets_dir, busy, said=f"↩️ Back in the queue: {called}")


# ------------------------------------------------------------------ the topics set aside
def restorable(db) -> list[dict[str, Any]]:
    from .control import stale_topics
    from .db import RESTORABLE_STATUSES

    stale = stale_topics(db)
    return [t for t in db.list_all_topics() if t.get("status") in RESTORABLE_STATUSES or t["id"] in stale]


def aside_page(db, number: int = 0) -> tuple[str, list[list[dict[str, str]]]]:
    """The topics that left the queue and can go back: a number opens the topic's page, where Put it back is."""
    from .control import STATUS_WORDS, pager, stale_topics, stale_words
    from .telegram_images import topic_ref

    rows, stale = restorable(db), stale_topics(db)
    serial = {t["id"]: n for n, t in enumerate(db.list_all_topics(), 1)}
    pages = max(1, -(-len(rows) // PAGE))
    number = max(0, min(number, pages - 1))
    shown = rows[number * PAGE : (number + 1) * PAGE]
    lines = ["📥 <b>Set aside</b>" + (f" · page {number + 1} of {pages}" if pages > 1 else "")]
    lines += ["Open one by its number to put it back.", ""] if rows else ["", "Nothing is set aside."]
    for t in shown:
        why = (
            stale_words(db, t["id"], stale[t["id"]]) if t["id"] in stale else STATUS_WORDS.get(t["status"], "taken out")
        )
        lines.append(f"{serial[t['id']]}. {html.escape(name(t))} · {html.escape(why)}")
    numbers = [
        {"text": str(serial[t["id"]]), "callback_data": f"v2.topic:{topic_ref(t['id'])}"}
        for t in sorted(shown, key=lambda t: serial[t["id"]])
    ]
    return "\n".join(lines), [numbers[k : k + 4] for k in range(0, len(numbers), 4)] + pager(
        "v2.aside:", number, pages
    ) + [[HOME]]
