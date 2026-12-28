"""
src/source_eval.py
==================
`/sources check <name>`: the comparison of sentences with their sources (src/own_quotes.py, which src/source_warn.py
uses for its warnings) over a list of facts and sentences, to measure it. A job of the development bot.

The list is data/evals/sources/<name>.json: a JSON list (or {"items": [...]}) of
  {"topic": "a topic id or name", "statement": "...",
   "kind": "fact" (default) or "sentence" (a finished sentence of a script),
   "quotes": ["...", {"url": "https://...", "quote": "...", "tier": 1}],   optional: else its topic's sheet
   "sheet_quotes": ["...", {"quote": "...", "url": "..."}, {"statement": "..."}],   optional: what else the topic's
                    sheet holds, given to the check beside the item's own quotes as an episode gives the whole sheet
   "id": "..."}                                                 optional
Any other field is ignored: a list may carry the right answers, and they are never read.

It asks first, with the calls, the price and the time, and asks no model before its button. It is refused in production,
one runs at a time, Cancel stops it before the next request, a video being made goes first, and no request is sent that
could pass the limit shown. Nothing in the pipeline changes: besides the ledger of what was spent it writes only
data/evals/sources/<name>/<UTC>/result.json, after each group (the items of one topic: what an episode checks in one
go), so what was finished is kept whatever stops it. Each item has its verdict, its new wording, what was found and
where, and its share of its group's cost and time.

scripts/eval_sources.py says what a list would cost, without any key.
"""
from __future__ import annotations

import argparse
import contextvars
import html
import json
import logging
import math
import re
import secrets
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import check_call, config, own_quotes
from .operator_jobs import JobCancelled, Refusal, checkpoint

log = logging.getLogger(__name__)

FACT, SENTENCE = "fact", "sentence"
QUOTES = "quotes"
CHECKS = {QUOTES: [QUOTES]}
GROUP_LIMITS = {FACT: (1.30, 480.0), SENTENCE: (0.50, 180.0)}     # (dollars, seconds) one group may take
MODELS = {"opus": "claude-opus-5-5", "sonnet": "claude-sonnet-5-5", "fable": "claude-fable-5-1"}
RESOURCE = "source-check"
CONFIRM = "v2.srccheck"
ASKED = "source-check"         # telegram_state: the check a confirmation stands for
CONSENT_SECONDS = 300
MOST_USD = 40
LOOK_AGAIN = 20.0              # seconds between two looks whether the video that goes first is finished
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,59}")
Screen = tuple[str, list[list[dict[str, str]]]]


@dataclass(frozen=True)
class Asked:
    """One check as it was asked for."""
    name: str
    checks: str
    model: str                 # a key of MODELS, "" for the engine's own checker
    limit: float

    @property
    def models(self) -> list[str]:
        return [MODELS[self.model]] if self.model else []


def read_items(path: Path) -> list[dict[str, Any]]:
    """The items with their defaults filled in; ValueError names the first one that cannot be used."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    rows = raw.get("items") if isinstance(raw, dict) else raw
    if not isinstance(rows, list) or not rows:
        raise ValueError("no items in the file")
    out: list[dict[str, Any]] = []
    for n, row in enumerate(rows, 1):
        statement, topic = str(row.get("statement") or "").strip(), str(row.get("topic") or "").strip()
        if not statement or not topic:
            raise ValueError(f"item {n} has no statement or no topic")
        kind = str(row.get("kind") or FACT)
        if kind not in (FACT, SENTENCE):
            raise ValueError(f"item {n}: kind is {FACT} or {SENTENCE}")
        quotes = [q if isinstance(q, dict) else {"url": "", "quote": str(q)} for q in row.get("quotes") or []]
        out.append({"id": str(row.get("id") or f"item-{n}"), "topic": topic, "kind": kind, "statement": statement,
                    "quotes": [{"url": str(q.get("url") or ""), "quote": str(q.get("quote") or ""),
                                **({"tier": q["tier"]} if q.get("tier") in (1, 2, 3) else {})}
                               for q in quotes if str(q.get("quote") or "").strip()],
                    "beside": _beside(row.get("sheet_quotes"))})
    if len({i["id"] for i in out}) != len(out):
        raise ValueError("two items have the same id")
    return out


def _beside(rows: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """(quotes, statements) of a list's "sheet_quotes": each a string, or an object with a quote, a statement or
    both."""
    quotes: list[dict[str, Any]] = []
    told: list[str] = []
    for row in rows or []:
        found = row if isinstance(row, dict) else {"quote": row}
        if text := str(found.get("quote") or "").strip():
            quotes.append({"url": str(found.get("url") or ""), "quote": text})
        if text := str(found.get("statement") or "").strip():
            told.append(text)
    return quotes, told


def _sheet(topic: str) -> dict[str, Any]:
    from . import fact_sheet
    return fact_sheet.load(topic, max_age_days=36500) or {}


def with_quotes(items: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The items, those without quotes given their topic's stored ones: a fact's own, for a sentence all of them."""
    out = []
    for item in items:
        quotes = item["quotes"]
        if not quotes:
            facts = _sheet(item["topic"]).get("facts") or []
            mine = [f for f in facts if item["statement"] in (f.get("statement"), f.get("hedge"))]
            quotes = [e for f in (mine if item["kind"] == FACT else facts) for e in f.get("evidence") or []]
        out.append({**item, "quotes": quotes})
    return out


def _found(r: own_quotes.Result) -> dict[str, Any]:
    out: dict[str, Any] = {"check": QUOTES, "result": r.result, "fault": r.fault, "why": r.why, "passage": r.passage,
                           "url": r.url, "detail": r.detail}
    return {k: v for k, v in out.items() if v and v != "none"}


def _topic(name: str) -> dict[str, Any]:
    from . import fact_sheet
    return fact_sheet.topic_record(name) or {"id": name, "title": name.replace("_", " ")}


def groups(items: Sequence[dict[str, Any]]) -> list[tuple[str, str, list[dict[str, Any]]]]:
    """(topic, kind, its items): what one episode would check in one go."""
    keys = dict.fromkeys((i["topic"], i["kind"]) for i in items)
    return [(t, k, [i for i in items if (i["topic"], i["kind"]) == (t, k)]) for t, k in keys]


def _limit(kind: str) -> tuple[float, float]:
    return GROUP_LIMITS[kind]


@dataclass(frozen=True)
class Estimate:
    calls: int
    usd: float                 # what it should cost
    most: float                # what it can cost at most, by an episode's own limits
    minutes: int


def estimate(items: Sequence[dict[str, Any]], models: Sequence[str]) -> Estimate:
    """What a list should take, for the engine and the models as they are set."""
    rate_in, rate_out = check_call.price(models or config.SOURCE_CHECK_MODELS, bool(models))
    calls = usd = most = seconds = 0.0
    for _, kind, rows in groups(items):
        chars = len(own_quotes.SYSTEM) + sum(len(r["statement"]) + 60 for r in rows) + sum(
            len(q) for q in {q["quote"] for r in rows for q in [*r["quotes"], *r["beside"][0]]}
            | {t for r in rows for t in r["beside"][1]})
        calls += 1.8
        seconds += 40 + 5 * len(rows)
        usd += 1.5 * chars / 4 / 1e6 * rate_in + (2500 + 150 * len(rows)) / 1e6 * rate_out
        most += _limit(kind)[0]
    return Estimate(math.ceil(calls), usd, most, math.ceil(seconds / 60))


def run_group(topic: str, kind: str, items: list[dict[str, Any]], models: Sequence[str],
              left: float = math.inf) -> list[dict[str, Any]]:
    """The items of one topic, checked in one go for at most `left` dollars."""
    wrote = [config.FREE_WRITER_MODEL]      # the lists come from sheets it wrote
    record = _topic(topic)
    most, seconds = _limit(kind)
    purse = check_call.Purse(min(most, left), seconds, models=models)
    with purse.open(f"eval-{topic}"):
        results = own_quotes.settle([own_quotes.Claim(
            i["id"], i["statement"], i["quotes"], FACT if kind == FACT else "narration",
            str(record.get("title") or topic), near=[q["quote"] for q in i["quotes"]] if kind == SENTENCE else [],
            context=i["beside"][0], told=i["beside"][1]) for i in items], purse, wrote, room=14 if kind == FACT else 6)
        told = {k: r.text for k, r in results.items() if r.result != own_quotes.DROPPED}
        found = {k: [_found(r)] for k, r in results.items()}
        spent, seconds = purse.spent(), purse.seconds()
    share = len(items)
    return [{"id": i["id"], "topic": topic, "kind": kind, "statement": i["statement"],
             "verdict": verdict(found[i["id"]]), "wording": told.get(i["id"], ""), "found": found[i["id"]],
             "cost_usd": round(spent / share, 4), "seconds": round(seconds / share, 1),
             "group": {"items": share, "cost_usd": round(spent, 4), "seconds": round(seconds),
                       "models": list(purse.answered), "asked_again": purse.left_out,
                       "without_verdict": purse.still_out}} for i in items]


def verdict(found: Sequence[dict[str, Any]]) -> str:
    """One word for an item over all its checks: what happened to it, else what is known of it."""
    results = [f["result"] for f in found]
    for word in (own_quotes.DROPPED, own_quotes.REWORDED):
        if word in results:
            return word
    return results[-1] if results else own_quotes.NOT_CHECKED


def rows_cost(rows: Sequence[dict[str, Any]]) -> list[float]:
    """What each group cost, once."""
    return [g["cost_usd"] for g in {(r["topic"], r["kind"]): r["group"] for r in rows}.values()]


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    done = {(r["topic"], r["kind"]): r["group"] for r in rows}
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    return {"items": len(rows), "verdicts": counts, "groups": len(done), "cost_usd": round(sum(rows_cost(rows)), 4),
            "dearest_group_usd": max(rows_cost(rows), default=0),
            "minutes": round(sum(g["seconds"] for g in done.values()) / 60, 1),
            "slowest_group_minutes": round(max((g["seconds"] for g in done.values()), default=0) / 60, 1),
            "asked_again": sum(g.get("asked_again", 0) for g in done.values()),
            "without_verdict": sum(g.get("without_verdict", 0) for g in done.values()),
            "models": list(dict.fromkeys(m for g in done.values() for m in g["models"]))}


# ------------------------------------------------------------------ the command
def folder() -> Path:
    return config.DATA_DIR / "evals" / "sources"


def _allowed() -> None:
    from .bot_identity import DEVELOPMENT_BOT_ID, bot_id
    if config.RELIC_ENVIRONMENT != "development" or bot_id(config.TELEGRAM_BOT_TOKEN) != DEVELOPMENT_BOT_ID:
        raise Refusal("The source checks are measured in the development bot only")


def load(name: str) -> list[dict[str, Any]]:
    """The items of a list by its name, never by a path."""
    if not _NAME.fullmatch(name):
        raise Refusal("A list is named by letters, digits, - and _ only, without a path")
    path = folder() / f"{name}.json"
    if not path.is_file():
        raise Refusal(f"There is no list data/evals/sources/{name}.json")
    try:
        return with_quotes(read_items(path))
    except (OSError, ValueError, AttributeError) as e:
        raise Refusal(f"The list {name} cannot be used: {e}") from e


def parse(args: str) -> tuple[str, str, str, float]:
    """(name, checks, model, limit; 0 when none was typed) of what follows /sources check."""
    limit = 0.0
    if found := re.search(r"\bmax\s+\$?(\d+(?:\.\d+)?)\s*$", args, re.IGNORECASE):
        args, limit = args[:found.start()], float(found[1])
        if not 0 < limit <= MOST_USD:
            raise Refusal(f"The limit is at most ${MOST_USD}")
    name, *words = args.split() or [""]
    checks = model = ""
    for word in (w.lower() for w in words):
        if word in CHECKS and not checks:
            checks = word
        elif word in MODELS and not model:
            model = word
        else:
            raise Refusal(f"Not understood: {word}. After the name: {', '.join(CHECKS)}; {', '.join(MODELS)}; max 3")
    return name, checks or next(iter(CHECKS)), model, limit


def _ready(asked: Asked) -> None:
    from .llm import claude_available
    if asked.model and not claude_available():
        raise Refusal("ANTHROPIC_API_KEY is not configured: leave the model out")


def usage(note: str = "") -> Screen:
    names = sorted(p.stem for p in folder().glob("*.json") if _NAME.fullmatch(p.stem))
    listed = "\n".join(f"<code>/sources check {n}</code>" for n in names[:20]) or (
        "No list is there yet: put one in data/evals/sources.")
    return (f"\U0001f50e <b>Source checks</b>\n\n{note}Runs the checks over a list and changes nothing.\n\n{listed}\n\n"
            f"<i>After the name: {', '.join(CHECKS)} \u00b7 {', '.join(MODELS)} \u00b7 max 3. It asks first, with the "
            "price.</i>", [])


def screen(db: Any, args: str) -> Screen:
    """The question: what is checked, by whom, and what it costs."""
    from .telegram_state import initialize, put
    name, checks, model, limit = parse(args)
    items = load(name)
    costs = estimate(items, [MODELS[model]] if model else [])
    asked = Asked(name, checks, model, limit or round(min(costs.most, MOST_USD, max(0.5, 2 * costs.usd)), 2))
    _ready(asked)
    token = secrets.token_urlsafe(6)
    initialize(db)
    put(db, ASKED, token, {"asked": asdict(asked), "until": time.time() + CONSENT_SECONDS})
    count = {k: sum(i["kind"] == k for i in items) for k in (FACT, SENTENCE)}
    who = MODELS.get(model) or f"the engine's own checker ({config.FREE_CHECKER_MODEL} first; free on its free key)"
    return (f"\U0001f50e <b>Check {html.escape(name)}?</b>\n\n{len(items)} items: {count[FACT]} facts, "
            f"{count[SENTENCE]} sentences, {len(groups(items))} groups\nCheck: {checks}\nModel: {html.escape(who)}\n\n"
            f"About {costs.calls} calls, <b>${costs.usd:.2f}</b>, {costs.minutes} min. It stops before "
            f"${asked.limit:.2f}.\n\nNo sheet, topic or episode changes. A video being made goes first, and it waits. "
            "You can cancel it in Jobs; finished groups are kept.",
            [[{"text": f"\u2705 Check them \u00b7 ${costs.usd:.2f}", "callback_data": f"{CONFIRM}:{token}"}],
             [{"text": "\u2716 Not now", "callback_data": "v2.sources:"}]])


def answer(db: Any, command: str, args: str, start: Callable[[Asked], Any] | None) -> Screen | None:
    """/sources and its confirmation, for the command handler. None: the job draws its own screen."""
    from .telegram_state import initialize, take
    _allowed()
    verb, _, rest = args.strip().partition(" ")
    if command == CONFIRM:
        if start is None:
            raise Refusal("The source checks are measured in the development bot only")
        initialize(db)
        kept = take(db, ASKED, args.strip()) if args.strip() else None
        if not isinstance(kept, dict) or time.time() >= float(kept.get("until") or 0):
            raise Refusal("This confirmation was used or ran out; send /sources check again")
        asked = Asked(**kept["asked"])
        _ready(asked)
        start(asked)
        return None
    if not verb:
        return usage()
    if verb.lower() != "check" or not rest.strip():
        return usage("Name a list.\n\n" if verb.lower() == "check" else "")
    return screen(db, rest)


# ------------------------------------------------------------------ the job
def job(db: Any, asked: Asked) -> Screen:
    """All of it, on the job's own thread and in a context of its own."""
    return contextvars.copy_context().run(_job, db, asked)


def _video_first(db: Any) -> None:
    checkpoint()
    while db.get_active_progress() is not None:
        time.sleep(LOOK_AGAIN)
        checkpoint()


def _job(db: Any, asked: Asked) -> Screen:
    _allowed()
    items = load(asked.name)
    where = folder() / asked.name / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    where.mkdir(parents=True)
    rows: list[dict[str, Any]] = []
    stopped = ""
    listed = groups(items)

    def save(why: str) -> None:
        (where / "result.json").write_text(json.dumps({
            "asked": asdict(asked), "stopped": why, "items_asked": len(items), "summary": summary(rows),
            "items": rows}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    save("not finished")
    try:
        for n, (topic, kind, group) in enumerate(listed, 1):
            _video_first(db)
            left = asked.limit - sum(rows_cost(rows))
            if left < 1.2 * estimate(group, asked.models).usd:
                stopped = f"the limit of ${asked.limit:.2f}"
                break
            rows += run_group(topic, kind, group, asked.models, left)
            save("not finished")
            log.info("Source checks of %s: group %d of %d, $%.3f, %d s.", asked.name, n, len(listed),
                     rows[-1]["group"]["cost_usd"], rows[-1]["group"]["seconds"])
    except JobCancelled:
        save("you cancelled it")
        raise
    save(stopped)
    return card(asked, rows, len(items), stopped, where), []


WORDS = {own_quotes.FITS: "fit", own_quotes.REWORDED: "reworded", own_quotes.DROPPED: "dropped",
         own_quotes.NOT_CHECKED: "not checked"}


def card(asked: Asked, rows: list[dict[str, Any]], asked_for: int, stopped: str, where: Path) -> str:
    found = summary(rows)
    counts = "\n".join(f"{n} {WORDS.get(k, k)}" for k, n in found["verdicts"].items()) or "Nothing was checked."
    left = (f"\n\u26a0\ufe0f It stopped at {html.escape(stopped)}: {asked_for - len(rows)} items were not asked."
            if stopped else "")
    return (f"\U0001f50e <b>Source checks \u00b7 {html.escape(asked.name)}</b>\n\n{counts}{left}\n\n"
            f"${found['cost_usd']:.2f}, {found['minutes']} min. Dearest group ${found['dearest_group_usd']:.2f}, "
            f"slowest {found['slowest_group_minutes']} min.\n"
            f"{found['asked_again']} had no usable verdict at first and were asked again; "
            f"{found['without_verdict']} still have none.\n"
            f"By {html.escape(', '.join(found['models']) or 'nobody')}.\n\n"
            f"<code>data/evals/sources/{asked.name}/{where.name}/result.json</code>")


# ------------------------------------------------------------------ the price without a key (scripts/eval_sources.py)
def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="What /sources check would cost for a list. It asks no model.")
    ap.add_argument("list", type=Path)
    ap.add_argument("--model", choices=list(MODELS), default="")
    args = ap.parse_args(argv)
    try:
        items = with_quotes(read_items(args.list))
    except (OSError, ValueError) as e:
        print(f"The list cannot be used: {e}")
        return 2
    costs = estimate(items, [MODELS[args.model]] if args.model else [])
    print(f"{len(items)} items in {len(groups(items))} groups: about {costs.calls} calls, ${costs.usd:.2f}, "
          f"{costs.minutes} min; at most ${costs.most:.2f}. Nothing was asked.")
    return 0
