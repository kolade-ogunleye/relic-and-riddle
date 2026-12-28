"""The Ideas pages (rc93). The main page adds every idea that passed all checks in one tap; a list shows them ten a
page, to leave some out; Keep the queue full adds them by itself; and one by one is the exception: a card with an idea's
opening question, why people would share it, its field, region and counted pictures, and whether it was checked.

The ideas come from the catalogue the release ships (data/topics/ideas.json). src/idea_pool.py proves them and
adds them; nothing here does more than ask it. Left out of the cards: what is in the bank or waits already (this host's
own topics too), what you decided ("Not for us", or a question the look-up did not find true), what was dropped when
the catalogue was read, and an idea with fewer free pictures than an episode needs."""
from __future__ import annotations

import html
import json
import logging
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from . import config, topic_intake
from .config import TOPICS_DIR

log = logging.getLogger(__name__)

CATALOGUE = TOPICS_DIR / "ideas.json"
DECIDED_KEY = "ideas_decided"   # {title: {"why", "at"}}: never shown or searched for again, until you bring it back
NOT_FOR_US = "Not for us"
ALL = "all"
FIELDS = {
    "people": "People, presidents", "art": "Art, portraits", "fossils": "Dinosaurs, fossils",
    "science": "Science, inventions", "codes": "Codes, scripts", "maps": "Maps, explorers",
    "myths": "Fakes, folklore", "black": "Black, Native history", "cold": "Cold cases",
    "wrecks": "Wrecks, disasters", "objects": "Treasures, objects", "building": "Engineering",
    "places": "Lost places", "tombs": "Tombs, sacred places", "daily": "Everyday life",
}
UNSCORED = 50          # what an idea nobody scored counts as
REGION_WEIGHT = 20     # points an idea loses when every queued topic is of its region
REPEAT_WEIGHT = 8      # points it loses for each of the last three ideas of its field, and of its region
# Estimates at December 2026's prices until the bot has its own (idea_pool.cost_line): a search is two or three calls;
# an idea that passes carries the cost of those that did not: 4 sets of pictures reviewed ($0.04 each), 2 to 3 look-ups
# ($0.05 to $0.10), 2 fact sheets ($0.025 to $0.05) and 1 to 2 second checks ($0.05 to $0.10)
SEARCH_USD, PROVEN_USD = 0.10, 0.50
A_PAGE, BEST = 10, 10
STATES = {"unchecked": "🔎 Not checked yet", "checked": "✅ Its question was checked",
          "reserve": "✅ Its question was checked · a weaker one"}
PASSED = "✅ Passed every check"
OFF = "Checking ideas is switched off: the monthly limit for heavy AI tasks is $0."
JOBS = {"text": "🧰 Jobs", "callback_data": "jobs:"}
RESOURCE = "topic-research"   # the job that looks up or searches: one at a time
Screen = tuple[str, list[list[dict[str, str]]]]


# ------------------------------------------------------------------ the catalogue
@lru_cache(maxsize=2)
def _read(path: str, _changed: float) -> tuple[dict[str, Any], ...]:
    with open(path, encoding="utf-8") as f:
        return tuple(json.load(f)["ideas"])


def catalogue() -> tuple[dict[str, Any], ...]:
    """Every entry of the shipped list, the dropped ones too. Without a readable list there is none: Ideas then offers
    the search alone."""
    try:
        return _read(str(CATALOGUE), CATALOGUE.stat().st_mtime)
    except (OSError, ValueError, KeyError) as e:
        log.warning("The list of ideas could not be read: %s", e)
        return ()


def decided(db: Any) -> dict[str, dict[str, str]]:
    return json.loads(db.get_setting(DECIDED_KEY) or "{}")


def decide(db: Any, title: str, why: str | None) -> None:
    """Keeps an idea off the cards, with the reason; None brings it back. In one transaction of its own, never under
    the topic store's lock: two taps keep both answers, and none waits."""
    from .idea_pool import _change

    def change(kept: dict[str, Any]) -> None:
        kept.pop(title, None)
        if why is not None:
            kept[title] = {"why": why, "at": datetime.now(UTC).date().isoformat()}
    _change(db, DECIDED_KEY, {}, change)


def bank_topics() -> list[dict[str, Any]]:
    """The bank, read without its lock (every write replaces the file whole), so a page never waits for one."""
    from . import topic_proposer
    from .topic_store import read_bank
    return read_bank(topic_proposer.BANK).get("topics", [])


@lru_cache(maxsize=2048)
def _repeating(title: str, ideas: tuple[str, ...]) -> frozenset[str]:
    """Those of `ideas` that repeat this title. Kept for each title, so one new topic costs one comparison with the
    catalogue, not all of them again (rc97)."""
    from .topic_proposer import near_duplicate
    return frozenset(i for i in ideas if near_duplicate(i, [title]))


def _known(titles: tuple[str, ...], ideas: tuple[str, ...]) -> frozenset[str]:
    return frozenset().union(*(_repeating(title, ideas) for title in dict.fromkeys(titles)))


def left(db: Any, field: str = ALL) -> list[dict[str, Any]]:
    """The ideas of the catalogue nobody proved or decided on yet, best first."""
    from .idea_pool import proving
    from .topic_proposer import pending
    ideas = [i for i in catalogue() if i["state"] != "dropped" and i["photos"] >= config.MIN_SCENE_IMAGES]
    known = _known(tuple(t["title"] for t in bank_topics()) + tuple(p["title"] for p in pending(db).values())
                   + tuple(w["idea"]["title"] for w in proving(db).values()), tuple(i["title"] for i in ideas))
    out = decided(db)
    return ranked([i for i in ideas if i["title"] not in known and i["title"] not in out
                   and field in (ALL, i["field"])], queue_regions(db))


@lru_cache(maxsize=2)
def _twins(titles: tuple[str, ...]) -> dict[str, frozenset[str]]:
    """Which of these titles repeat one another (topic_proposer.near_duplicate)."""
    from .topic_proposer import near_duplicate
    found: dict[str, set[str]] = {}
    for k, title in enumerate(titles):
        for other in titles[k + 1:]:
            if near_duplicate(title, [other]):
                found.setdefault(title, set()).add(other)
                found.setdefault(other, set()).add(title)
    return {title: frozenset(others) for title, others in found.items()}


def _pairs(titles: set[str]) -> dict[str, frozenset[str]]:
    """_twins of these titles: the catalogue's are kept as a whole, whichever of them are left (rc97: each idea taken
    out had all pairs compared again); the few of a search are compared here."""
    from .topic_proposer import near_duplicate
    shipped = tuple(sorted({i["title"] for i in catalogue() if i["state"] != "dropped"}))
    pairs, more = dict(_twins(shipped)), titles - set(shipped)
    for title in more:
        for other in _twins_of(title, shipped) | {o for o in more if o != title and near_duplicate(
                min(title, o), [max(title, o)])}:
            pairs[title] = pairs.get(title, frozenset()) | {other}
            pairs[other] = pairs.get(other, frozenset()) | {title}
    return pairs


@lru_cache(maxsize=1024)
def _twins_of(title: str, others: tuple[str, ...]) -> frozenset[str]:
    from .topic_proposer import near_duplicate
    return frozenset(o for o in others if near_duplicate(min(title, o), [max(title, o)]))


def compare_once(db: Any) -> None:
    """At the bot's start, beside everything else: the titles are compared, so the first Ideas page does not wait."""
    from . import idea_pool
    try:
        idea_pool.left_to_check(db)
    except Exception as e:  # noqa: BLE001 - the page then compares them itself
        log.debug("The ideas' titles were not compared at the start: %s", e)


def without_twins(ideas: list[dict[str, Any]], others: list[tuple[str, float]]) -> list[dict[str, Any]]:
    """`ideas`, best first, without one that repeats a better one before it, or one of `others` (title, score negated:
    the smaller the better) that is as good. It comes back by itself once the other is gone."""
    from .topic_proposer import near_duplicate
    pairs = _pairs({i["title"] for i in ideas})
    out: list[dict[str, Any]] = []
    kept: set[str] = set()
    for i in ideas:
        score = -float(i.get("score") or UNSCORED)
        better = [t for t, s in others if s <= score]
        if pairs.get(i["title"], frozenset()) & kept or near_duplicate(i["title"], better):
            continue
        out.append(i)
        kept.add(i["title"])
    return out


def ranked(ideas: list[dict[str, Any]], share: Counter[str]) -> list[dict[str, Any]]:
    """Ideas (of the catalogue, or proven ones) best first: not sensitive before sensitive; then by score, less for a
    region the queue has much of (`share`) and for the field and region of the three just before."""
    total = sum(share.values()) or 1

    def region(i: dict[str, Any]) -> str:
        return str(i.get("region") or i.get("region_group") or "")

    # Ideas of one field, one region and one worth stand in one line: only its first can be next, so the next is looked
    # for among some hundred lines' firsts, not among all ideas each time (rc97)
    lines: dict[tuple[Any, ...], list[tuple[int, int, dict[str, Any]]]] = {}
    for n, i in enumerate(sorted(ideas, key=lambda i: str(i["title"]))):
        worth = i.get("score", UNSCORED) - REGION_WEIGHT * share[region(i)] / total
        lines.setdefault((i.get("field"), region(i), worth, 1000 if i.get("sensitive") or i.get("sensitivity") else 0),
                         []).append((-i.get("photos", 0), n, i))
    for line in lines.values():
        line.sort(key=lambda row: row[:2], reverse=True)   # its first at the end
    out: list[dict[str, Any]] = []
    while lines:
        last = [(x.get("field"), region(x)) for x in out[-3:]]

        def place(key: tuple[Any, ...], last: list[tuple[Any, str]] = last) -> tuple[float, int, int]:
            field, place_, worth, care = key
            repeats = sum((f == field) + (r == place_) for f, r in last)
            photos, n, _ = lines[key][-1]
            return float(worth - REPEAT_WEIGHT * repeats - care), -photos, -n
        best = max(lines, key=place)
        out.append(lines[best].pop()[2])
        if not lines[best]:
            del lines[best]
    return out


def queue_regions(db: Any) -> Counter[str]:
    """How many queued topics each region has."""
    return Counter(str(t.get("region_group") or "unclassified") for t in db.list_all_topics()
                   if t.get("status") == "queued")


def find(number: str) -> dict[str, Any] | None:
    return next((i for i in catalogue() if str(i["n"]) == number and i["state"] != "dropped"), None)


# ------------------------------------------------------------------ words and buttons
def price_factor() -> float:
    """Today's prices against December 2026's: they double on 1 January 2027."""
    from . import free_llm
    return free_llm.paid_price("gemini-3.8-flash")[1] / free_llm.PAID_PRICES["gemini-3.8-flash"][1]


def price(usd: float = PROVEN_USD) -> str:
    """An estimate in today's prices."""
    return f"about ${usd * price_factor():.2f}"


def switched_off() -> bool:
    from . import free_llm
    return config.PAID_FALLBACK_HEAVY_MONTHLY_USD <= 0 and not free_llm.claude_engine()


def _name(field: str) -> str:
    return FIELDS.get(field, "All fields")


def _button(text: str, data: str) -> dict[str, str]:
    from .telegram_ui import button
    return button(text, data)


def _main(button: dict[str, str]) -> dict[str, str]:
    """The page's main button, as Home and Queue show theirs."""
    return {**button, "style": "primary"}


def _running(db: Any) -> str | None:
    from .control import running_job
    return running_job(db, RESOURCE)


def _which() -> str:
    """", now <b>Amber Kettle</b>": the idea that is being checked."""
    from .idea_pool import being_checked
    title = being_checked()
    return f", now <b>{html.escape(title)}</b>" if title else ""


def _topic_states(db: Any) -> dict[str, Any] | None:
    """The queued topics' states as Home and Queue keep them counted (control.intakes); None while they are counted."""
    from .control import count_wait, intakes
    return intakes(db, [t for t in db.list_all_topics() if t.get("status") == "queued"], wait=count_wait())


def _joined(*blocks: str) -> str:
    return "\n\n".join(b for b in blocks if b)


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _undo_rows(db: Any) -> list[list[dict[str, str]]]:
    """Undo of your last addition, while its time runs."""
    from . import idea_pool
    from .control import show_time
    mine = [a for a in idea_pool.additions(db) if a["by"] == "you"]
    return [[_button(f"↩️ Undo · until {show_time(mine[-1]['until'], '%H:%M %Z')}",
                     f"v2.ideaundo:{mine[-1]['token']}")]] if mine else []


# ------------------------------------------------------------------ the page
@topic_intake.one_look()
def home(db: Any, said: str = "") -> Screen:
    from . import cadence, idea_pool
    from .control import COUNTING_POOLS
    found = idea_pool.passing(db)
    ready = idea_pool.ready(db, found=found)
    out = len(found) - len(ready)
    decisions, short = len(idea_pool.undecided(db)), idea_pool.short_ones(db)
    begun = sum(not idea_pool.resting(w) for w in idea_pool.proving(db).values())
    stock = idea_pool.left_to_check(db)
    weeks = idea_pool.weeks_left(db, stock)
    on, started, n = idea_pool.auto(db), _running(db), len(ready)
    lines = [f"<b>{_count(n, 'idea', 'ideas')} passed every check</b>" if n else
             "<b>No idea has passed every check yet</b>"]
    if out:
        lines.append(f"<i>{out} more you left out</i>")
    check = f"🔎 Still being checked: {begun}"
    if not switched_off():
        check += " · more each night" if on else " · nothing by itself while the switch is off"
    if paused := db.get_setting(idea_pool.PAUSED_KEY):
        check += f"\n⏸ The last check stopped: {html.escape(paused)}"
    facts = [check, f"📚 {_count(stock, 'idea', 'ideas')} left to check · enough for about "
                    f"{_count(weeks, 'week', 'weeks')}"]
    if decisions:
        facts.append(f"❓ {_count(decisions, 'waits', 'wait')} for your word: sensitive, or in doubt")
    if again := len(idea_pool.lapsed(db)):
        facts.append(f"♻️ {_count(again, 'idea that passed needs', 'ideas that passed need')} another check")
    if short:
        facts.append(f"⏱ {_count(short, 'waits', 'wait')} for the short Reel: 4 or 5 proven facts")
    want, known = idea_pool.wanted_ready(db), _topic_states(db)
    # Home and Queue count what can be made now; the stock has those that wait for a clear day too
    apart = 0 if known is None else cadence.spaced_topics(db, known)
    facts.append(f"📋 The queue's topics: {COUNTING_POOLS}" if known is None else
                 f"📋 {_count(cadence.ready_topics(db, known)[0] - apart, 'topic is', 'topics are')} ready in the queue"
                 + (f", {_count(apart, 'more waits', 'more wait')} for a clear day between sensitive ones"
                    if apart else ""))
    if on:
        facts.append(f"🔁 Under {want}{' with those' if apart else ''}, the best ideas join by themselves, at most "
                     f"{idea_pool.AUTO_A_DAY} a day")
    if started:
        facts.append(f"⏳ Ideas are being checked since {html.escape(started)}{_which()}: Jobs can stop it")
    some = not started and not switched_off() and stock + again + begun > 0
    if some:
        facts.append(f"▶️ Check some now: up to {idea_pool.NIGHT_PASSED} that pass, "
                     f"{price(PROVEN_USD * idea_pool.NIGHT_PASSED)}")
    buttons = [[_main(b) for b in row] for row in _undo_rows(db)]
    offered = idea_pool.token(ready)
    if n:
        add = _button(f"➕ Add all {n}" if n > 1 else "➕ Add it", f"v2.ideaall:{offered}")
        buttons.append([add if buttons else _main(add)])
    row = [_button(f"⭐ Add {BEST} best", f"v2.ideabest:{idea_pool.token(ready[:BEST])}")] if n > BEST else []
    if n + out:
        row.append(_button("📋 Look at them", "v2.idealist:0"))
    if row:
        buttons.append(row)
    row = [_button("👆 One by one", f"v2.idea:{ALL}")]
    if decisions:
        row.append(_button(f"❓ Decide ({decisions})", "cprop:"))
    buttons += [row, [JOBS] if started else [_button("▶️ Check some now", "v2.ideago:")] if some else [],
                [_button("🔁 Keep the queue full: " + ("On" if on else "Off"),
                         "v2.ideafill:" + ("off" if on else "on"))],
                [_button(f"💰 Limit: ${idea_pool.limit_usd(db)} a month", "v2.idealimit:")]]
    buttons = [row for row in buttons if row]
    return _joined("💡 <b>Ideas</b>", said, "\n".join(lines), "\n".join(facts),
                   f"<i>{idea_pool.cost_line(db)}</i>"), buttons


def limit_screen(db: Any) -> Screen:
    """What the ideas may cost in a month, and the choice of another limit."""
    from . import idea_pool
    now = idea_pool.limit_usd(db)
    text = _joined(f"💰 <b>Limit for ideas</b>\n<i>${idea_pool.spent(db):.2f} of ${now} used this month</i>",
                   f"A proven idea costs {price()}. At the limit the checks stop until the next month.",
                   "The episodes' own limits stay as they are. Their money is kept first as soon as the bot knows what "
                   "an episode costs.")
    cells = [_button(("✅ " if usd == now else "") + (f"${usd}" if usd else "$0: nothing"), f"v2.idealimit:{usd}")
             for usd in idea_pool.LIMITS]
    return text, [cells[k:k + 3] for k in range(0, len(cells), 3)]


def list_screen(db: Any, args: str = "0", said: str = "") -> Screen:
    """The ideas that passed, ten a page, with their questions; a number leaves one out, or takes it in again."""
    from . import idea_pool
    from .control import pager
    found = idea_pool.passing(db)
    ideas = idea_pool.ready(db, with_left_out=True, found=found)
    if not ideas:
        return home(db, said)
    page = args.partition(":")[0]
    pages = -(-len(ideas) // A_PAGE)
    at = min(int(page), pages - 1) if page.isdecimal() else 0
    shown = list(enumerate(ideas, 1))[at * A_PAGE:(at + 1) * A_PAGE]
    taken = idea_pool.ready(db, found=found)   # in Add all's own order, so its button is the page's too
    lines = []
    for number, i in shown:
        words = f"<b>{html.escape(i['title'])}</b>\n{html.escape(i['hook'])}"
        lines.append(f"{number}. " + (f"✖ <s>{words}</s>" if i.get("out") else words)
                     + (f"\n⚠️ Checked by {ITSELF}" if idea_pool.own_check(i) else ""))
    cells = [_button(f"✖ {number}" if i.get("out") else str(number),
                     f"v2.idealeave:{at}:{_mark(i['slug'])}:{int(not i.get('out'))}") for number, i in shown]
    head = (f"📋 <b>Ideas that passed</b>\n<i>{len(taken)} to add" + (f" · {len(ideas) - len(taken)} left out"
            if len(taken) < len(ideas) else "") + (f" · page {at + 1} of {pages}" if pages > 1 else "") + "</i>")
    rows = [cells[k:k + 5] for k in range(0, len(cells), 5)]
    add = [[_main(_button(f"➕ Add all {len(taken)}", f"v2.ideaall:{idea_pool.token(taken)}"))]] if taken else []
    return _joined(head, said, "\n".join(lines), "Tap a number to leave it out."), [
        *add, *rows, *pager("v2.idealist:", at, pages)]


ITSELF = "the model that wrote it: no other one could be asked"


def _mark(slug: str) -> str:
    import hashlib
    return hashlib.sha256(slug.encode()).hexdigest()[:10]


# ------------------------------------------------------------------ one by one
def card_screen(db: Any, args: str = "", said: str = "", undo: str = "") -> Screen:
    """One idea on a card: `args` is "<field>" or "<field>:<idea number>"; `said`: what the tap before it did; `undo`:
    the number of the idea that tap put away."""
    field, _, number = args.strip().partition(":")
    field = field if field in FIELDS else ALL
    ideas = left(db, field)
    at = next((k for k, i in enumerate(ideas) if str(i["n"]) == number), 0)
    started = _running(db)
    stock = f"{len(ideas)} left" if ideas else "none left"
    head = f"👆 <b>One by one</b>\n<i>{html.escape(_name(field))} · {stock}</i>"
    buttons: list[list[dict[str, str]]] = []
    note = f"⏳ A look-up is running since {html.escape(started)}{_which()}." if started else ""
    if ideas:
        idea = ideas[at]
        body = card(idea)
        note = note or (f"<i>{OFF}</i>" if switched_off() else
                        f"<i>Add checks it now, {price()}. If it passes, it joins the queue.</i>")
        buttons.append([JOBS if started else _main(_button("➕ Add to queue", f"v2.ideaadd:{field}:{idea['n']}"))])
        row = [_button("✖ Not for us", f"v2.ideano:{field}:{idea['n']}")]
        if len(ideas) > 1:
            row.append(_button("Next idea ▶", f"v2.idea:{field}:{ideas[(at + 1) % len(ideas)]['n']}"))
        buttons.append(row)
    else:
        body = "You decided on every idea here, or it is checked or in the queue."
        note = note or (f"<i>{OFF}</i>" if switched_off() else
                        f"<i>A search for three new ones: {price(SEARCH_USD)}.</i>")
        buttons.append([JOBS if started else _button("🔎 Search for new ideas", f"v2.ideaseek:{field}")])
    if undo:
        buttons.append([_button("↩️ Bring it back", f"v2.ideaback:{field}:{undo}")])
    return _joined(said, head, body, note), [*buttons, [_button("🗂 Fields", "v2.ideaf:")]]


def card(idea: dict[str, Any]) -> str:
    e = html.escape
    care = f"⚠️ Sensitive: {e(', '.join(idea['sensitive']))}" if idea["sensitive"] else "🟢 Not sensitive"
    unsure = " · some may show other things" if idea.get("photos_unsure") else ""
    return (f"<b>{e(idea['title'])}</b>\n<i>“{e(idea['opening'])}”</i>\n\n"
            f"💬 {e(idea['why'])}\n\n"
            f"🗂 {e(_name(idea['field']))} · {e(idea['region'])}\n"
            f"🖼 {idea['photos']} free pictures counted{unsure}\n{care}\n{STATES[idea['state']]}")


def fields_screen(db: Any) -> Screen:
    """The filter: every field with the number of ideas left in it, and the search."""
    ideas = left(db)
    counts, every = Counter(i["field"] for i in ideas), len(ideas)
    text = _joined(f"🗂 <b>Fields</b>\n<i>{_count(every, 'idea', 'ideas')} not checked yet, "
                   f"{sum(bool(i['sensitive']) for i in ideas)} of them sensitive</i>",
                   "Pick a field. One with none left offers the search.",
                   f"<i>{OFF if switched_off() else f'A search for three new ones: {price(SEARCH_USD)}.'}</i>")
    cells = [_button(f"{name} · {counts[key]}", f"v2.idea:{key}") for key, name in FIELDS.items()]
    search = [JOBS] if _running(db) else [_button("🔎 Search every field", f"v2.ideaseek:{ALL}")]
    return text, [[_button(f"👆 All fields · {every}", f"v2.idea:{ALL}")],
                  *[cells[k:k + 2] for k in range(0, len(cells), 2)], search]


WORD = "word"   # the "field" of a Bring it back on Decide


def decide_screen(db: Any, args: str = "", said: str = "", undo: str = "") -> Screen:
    """The proven ideas only you can decide on, one on a card that names the open question; the next takes its place.
    `args`: an idea's slug; `undo`: the one that tap put away. Add stands there only while everything else holds."""
    from . import idea_pool, topic_intake, topic_proposer
    from .models import TopicProposal
    waiting = idea_pool.undecided(db)
    back = [[_button("↩️ Bring it back", f"v2.ideaback:{WORD}:{_mark(undo)}")]] if undo else []
    if not waiting:
        return _joined(said, "❓ <b>Nothing waits for your word</b>",
                       "A proven idea waits here only when it is sensitive, or when a doubt stayed."), [
                           *back, *_undo_rows(db)]
    slug = args if args in waiting else next(iter(waiting))
    record = waiting[slug]
    questions = idea_pool.open_questions(record)
    proof = record.get("proof") or {}
    checks = (f"✅ {proof.get('facts', 0)} facts from {len(proof.get('sites') or [])} sites, checked by "
              f"{ITSELF if idea_pool.own_check(record) else 'a second model'}"
              f"\n🖼 {topic_intake.pictures(slug).have} usable pictures")
    why = idea_pool.gate(db, record, tuple(questions))
    if why:
        checks = f"⛔ It cannot be added now: {html.escape(why)}"
    add = [] if why else [[_main(_button("➕ Add to queue", f"ptadd:{idea_pool.question_mark(record)}:{slug}"))]]
    return _joined(said, f"❓ <b>Your word is needed</b>\n<i>{_count(len(waiting), 'idea waits', 'ideas wait')}</i>",
                   "\n".join(f"❓ {html.escape(q)}" for q in questions.values()),
                   topic_proposer.proposal_text(TopicProposal.model_validate(record)), checks), [
        *add, [_button("✖ Not for us", f"ptskip:0:{slug}")], *back, *_undo_rows(db)]


# ------------------------------------------------------------------ taps
CHANGED = "The list has changed since. Nothing was added."


def answer(db: Any, command: str, args: str, research: Callable[..., Any] | None) -> Screen | str | None:
    """A tap on the Ideas pages. `research(idea=, field=)` starts the job that proves one idea or searches a field;
    nothing back from it: the job draws the panel."""
    from . import idea_pool, topic_proposer
    if command in ("v2.ideaall", "v2.ideabest"):
        joined = idea_pool.add_ready(db, args.strip(), BEST if command == "v2.ideabest" else None)
        if joined is None:   # the same button tapped twice says again what it did
            joined = next((list(a["records"]) for a in idea_pool.additions(db) if a["token"] == args.strip()), None)
        return home(db, f"✅ <b>Added {_count(len(joined), 'topic', 'topics')}</b>" if joined else CHANGED)
    if command == "v2.ideaundo":
        back = idea_pool.undo(db, args.strip())
        if back is None:
            return home(db, "Too late to undo. Nothing was changed; 📋 Queue takes a topic out.")
        stay = f" {_count(back[1], 'stays: it was', 'stay: they were')} moved or made since." if back[1] else ""
        return home(db, f"↩️ {_count(back[0], 'topic is', 'topics are')} out of the queue again.{stay}")
    if command == "v2.ideafill":
        idea_pool.set_auto(db, args.strip() == "on")
        return home(db)
    if command == "v2.idealimit":
        if args.strip().isdecimal():
            idea_pool.set_limit(db, int(args.strip()))
        return limit_screen(db)
    if command == "v2.ideago":
        if _running(db):
            return home(db, "Nothing new was started: ideas are being checked already.")
        if research is None:
            return home(db, "Nothing was started: this process cannot check ideas.")
        return research(some=True) or None
    if command == "v2.idealist":
        return list_screen(db, args)
    if command == "v2.idealeave":
        page, _, rest = args.partition(":")
        mark, _, out = rest.partition(":")
        slug = next((s for s in topic_proposer.pending(db) if _mark(s) == mark), None)
        if slug and out in ("0", "1"):   # says which way, so a second tap changes nothing
            topic_proposer.leave_out(db, slug, out == "1")
        return list_screen(db, page)
    field, _, number = args.strip().partition(":")
    if command == "v2.ideaback" and field == WORD:
        slug = str(topic_proposer._put_away(db).get("slug") or "")
        title = topic_proposer.bring_back(db, slug) if slug and _mark(slug) == number else ""
        return decide_screen(db, slug if title else "", f"↩️ Back on this page: {html.escape(title)}" if title else
                             "It cannot be brought back any more. Nothing was changed.")
    field = field if field in FIELDS else ALL
    if command == "v2.ideaf":
        return fields_screen(db)
    if command == "v2.idea":
        return card_screen(db, args)
    idea = None if command == "v2.ideaseek" else find(number)
    if idea is None and command != "v2.ideaseek":
        return card_screen(db, field, "That idea is no longer on the list. Nothing was done.")
    if idea is not None:
        name = html.escape(idea["title"])
        if command == "v2.ideaback":
            decide(db, idea["title"], None)
            return card_screen(db, f"{field}:{number}", f"↩️ Back on the list: {name}")
        if command == "v2.ideano":
            decide(db, idea["title"], NOT_FOR_US)
            return card_screen(db, field, f"✖ Not for us: {name}\nIt is not offered again.", undo=number)
        if all(i["n"] != idea["n"] for i in left(db)):
            return card_screen(db, field, f"Nothing was started: {name} is checked or in the queue already, or you put "
                                          "it away.")
    if _running(db):
        return card_screen(db, args, "Nothing new was started: one look-up runs at a time.")
    if research is None:
        return card_screen(db, args, "Nothing was started: this process cannot look up facts.")
    return research(idea=idea, field="" if field == ALL else field) or None


def job(db: Any, idea: dict[str, Any] | None = None, field: str = "", some: bool = False) -> Screen:
    """The work behind Add on one card, behind Check some now, and behind the search: what came of it, as a page."""
    from . import idea_pool, topic_proposer
    if some:   # why it ended before stands on the page
        n = idea_pool.some_now(db)
        return home(db, f"▶️ {_count(n, 'more idea', 'more ideas')} passed every check.")
    if idea is None:
        try:
            found = idea_pool.search(db, field)
        except idea_pool.Stop as stop:
            return card_screen(db, field, f"Nothing was searched for: {html.escape(str(stop))}.")
        return home(db, f"🔎 {_count(len(found), 'new idea', 'new ideas')} found. Each is checked before it is offered."
                    if found else "🔎 No new idea held up this time. Nothing was added.")
    name = html.escape(idea["title"])
    if not idea_pool._WORKING.acquire(blocking=False):
        return card_screen(db, field, "Nothing was started: another check is still running. "
                                      f"{name} stays on the list.")
    try:
        outcome, why = idea_pool.prove(db, idea)
    except idea_pool.Stop as stop:
        return card_screen(db, f"{field}:{idea['n']}", f"⏸ {name} is not finished: {html.escape(str(stop))}. "
                                                       "It goes on with the next check.")
    finally:
        idea_pool._WORKING.release()
    slug = topic_proposer._slugify(idea["title"])
    if outcome == "ready":
        return home(db, f"✅ <b>Added</b>: {name}" if idea_pool.add_one(db, slug) else
                    f"✅ {name} passed every check.")
    if outcome == "short":
        return home(db, f"⏱ {name} holds, with too few facts for a normal Reel. It waits for the short one.")
    if outcome == "aside":   # too few pictures, or checked and not taken: each rests its own time
        rest = ((idea_pool.proving(db).get(slug) or {}).get("aside") or {}).get("days", idea_pool.AGAIN_DAYS)
        return card_screen(db, field, f"⏸ Not added: {name}\n{html.escape(why.rstrip('.'))}. It is looked at again in "
                                      f"{rest} days.")
    if outcome == "decide":
        return decide_screen(db, slug)
    if outcome == "dropped":
        return card_screen(db, field, f"✖ Not added: {name}\n{html.escape(why)}", undo=str(idea["n"]))
    return home(db, f"⏸ {name} is not finished: {html.escape(why)}. It goes on with the next check.")
