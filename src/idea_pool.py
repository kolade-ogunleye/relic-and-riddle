"""Proves ideas before they are offered, and adds the proven ones in one go (rc93; the operator, 25 December 2026: "I
want to be able to add mass topic ideas to the queue that have passed all required criteria").

An idea goes through these steps, the free ones first and the dearest last, each kept as it ends, so a restart goes on
where it stopped and pays for nothing twice:

  pictures  at least 9 usable ones by the video's own gate (topic_intake.pictures); before anything is paid for a text,
            when the catalogue names its Wikipedia page
  look      its question, answer, facts and pages (topic_proposer.look_up)
  facts     its fact sheet, built as a topic's is (fact_sheet.build): at least 6 facts from at least 2 sites the bot
            opened itself. Wikipedia may be one of them, never the only one
  check     another model than those that wrote it holds every fact against its quotes, and the answer, the question
            and newer research; what it corrects is corrected and checked once more. Where no other model can be asked,
            the writer's own does it and the idea says so

"Not checked" is no verdict: a service that does not answer, a search without pages, a checker that is the writer. The
idea goes to the back and is asked again; it never passed, and it is never dropped for it.

What passed waits among the pending ideas with its "stage": "ready"; "decide" when it is sensitive or a doubt stayed;
"short" with 4 or 5 facts, for the 25 to 30 s Reels that do not exist yet (never in Add all, never added by itself). An
idea with too few pictures is set aside and looked at again after AGAIN_DAYS, or when a picture source is new.
`gate` asks every criterion again each time an idea is offered, and at the moment it is added by whichever way
(topic_proposer.add_many calls it), so no stored word lets one in. Nothing here starts a run, approves or publishes: a
finished video needs your approval as before."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

from pydantic import BaseModel

from . import config

log = logging.getLogger(__name__)

PROVING_KEY = "ideas_proving"   # {slug: {"idea", "step", "record", "writers", "fixed", "tries", "aside"}}
ADDED_KEY = "ideas_added"       # the additions that can still be undone: [{"token", "until", "by", "records"}]
AUTO_KEY = "ideas_auto"         # {"on", "day", "n"}: Keep the queue full, and how many it added on that day
COST_KEY = "ideas_cost"         # {"2026-12": {"looked", "judged", "proven", "passed"}}; the money is in llm_usage
LIMIT_KEY = "ideas_limit"       # what the ideas may cost in a month, in dollars (LIMIT_USD until you change it)
REFILLED_KEY = "ideas_refilled"   # {"at", "found"}: the last night's search for new ideas
# {"night", "looked", "passed", "searched", "cancelled"}: what the night starting that evening did
TONIGHT_KEY = "ideas_tonight"
PAUSED_KEY = "ideas_paused"     # why the last night proved no more ideas, for the page ("": it went on)

SITES = 2              # as many sites as the facts must come from, Wikipedia being one at most
SHORT_FACTS = 4        # from here to fact_sheet.MIN_VERIFIED_FACTS - 1 an idea waits for the short Reel
AGAIN_DAYS = 90        # an idea with too few pictures rests this long
STOCK_LOW = 60         # under this many ideas left to check, each night looks for new ones too
REFILL = 6             # as many as one search keeps, of the field with the fewest left
WEEKS_LOW = 4          # a stock for fewer weeks than this, although it refills, is said in Needs you
PASS_RATE, RATE_FROM = 0.25, 20   # ideas that pass, until so many of the bot's own were judged (29 of a list of 120)
POOL_FULL = 30         # the night proves no more while this many wait to be added
NIGHT_IDEAS = 12       # ideas looked at in one night, at most
NIGHT_PASSED, NIGHT_PASSED_FULL = 3, 1   # and it ends with so many that passed: while ideas are short, and otherwise
TRIES, FAIL_DAYS = 3, 7   # an idea that gave no verdict this often in a row rests so many days, then it is asked again
SILENT = 3             # as many ideas without a verdict one after the other: a service is out, and the night ends
AUTO_A_DAY = 10
AUTO_UNDER, AUTO_UNDER_TWO = 14, 30   # ready topics under which Keep the queue full adds, at one and at two Reels a day
UNDO_MINUTES, AUTO_UNDO_HOURS = 10, 24
LIMIT_USD, LIMITS = 10, (0, 5, 10, 20, 40, 80)
STEP_USD = {"pictures": 0.04, "look": 0.10, "facts": 0.05, "check": 0.10, "search": 0.10}   # at December 2026's prices
STEP_SECONDS = 20 * 60   # a search, a look-up, a sheet or a check starts only if this fits before the next fixed time
NOT_PROVEN = "Not proven"   # how the reason of an idea that did not hold begins (ideas.decided)
WIKIPEDIA = "wikipedia.org"   # fact_sheet.site_of's name for it, in any language
_WORKING = threading.Lock()   # one idea at a time, by the night or by a tap


# ------------------------------------------------------------------ what is kept
def _kept(db: Any, key: str, default: Any) -> Any:
    return json.loads(db.get_setting(key) or json.dumps(default))


def _change(db: Any, key: str, default: Any, change: Callable[[Any], Any]) -> Any:
    """Reads, changes and writes one setting in one transaction. Returns what `change` returned."""
    with db._conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        value = json.loads(row[0]) if row and row[0] else default
        result = change(value)
        conn.execute("INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                     (key, json.dumps(value, ensure_ascii=False), datetime.now(UTC).isoformat()))
    return result


def proving(db: Any) -> dict[str, dict[str, Any]]:
    return _kept(db, PROVING_KEY, {})


def topic_being_proven(db: Any, slug: str) -> dict[str, Any] | None:
    """The topic an idea will be, while it is proven or waits (its picture search asks by id)."""
    from .topic_proposer import bank_topic, pending
    record = (proving(db).get(slug) or {}).get("record") or pending(db).get(slug)
    return bank_topic(record) if record else None


def slugs(db: Any) -> set[str]:
    """The ideas that have pictures of their own but are no topics."""
    from .topic_proposer import pending
    return set(proving(db)) | set(pending(db))


# ------------------------------------------------------------------ the criteria
def title_problem(title: str) -> str:
    """Why a title does not fit a heading, a search and the public: 3 to 60 characters, at most 10 words, no address,
    tag or mark-up. (The second check judges its words.)"""
    words = title.split()
    if not 3 <= len(title) <= 60 or len(words) > 10:
        return "its name is too long for a heading"
    if re.search(r"[<>#@|\\/\n]|https?:", title) or not re.search(r"[^\W\d_]{3}", title):
        return "its name does not fit a heading"
    return ""


def serious_facts(sheet: dict[str, Any], weak: tuple[str, ...] = ()) -> tuple[list[dict[str, Any]], set[str]]:
    """(the sheet's facts that rest on Wikipedia or a serious site, those sites), from pages the bot opened: every quote
    of a sheet is one. Never a page anyone can write, or a site the second check called weak."""
    from .fact_sheet import site_of
    from .models import Source
    from .topic_proposer import serious
    facts, sites = [], set()
    for f in sheet.get("facts") or []:
        good = {site_of(e["url"]) for e in f.get("evidence") or [] if site_of(e["url"]) == WIKIPEDIA
                or serious(Source(title="", url=e["url"]))} - set(weak)
        if good:
            facts.append(f)
            sites |= good
    return facts, sites


def facts_problem(sheet: dict[str, Any] | None, weak: tuple[str, ...] = (), least: int = 0) -> str:
    """Why the facts do not carry an episode ("" when they do), or with `least` a shorter one."""
    from .fact_sheet import MIN_VERIFIED_FACTS
    facts, sites = serious_facts(sheet or {}, weak)
    least = least or MIN_VERIFIED_FACTS
    if len(facts) < least:
        return f"only {len(facts)} proven facts rest on a serious source; it needs {least}"
    if sites <= {WIKIPEDIA}:
        return "Wikipedia is its only source"
    if len(sites) < SITES:
        return f"its facts come from one source; it needs {SITES}"
    return ""


def _said(fact: dict[str, Any]) -> str:
    """A fact as it may be told: a disputed one only with its hedge."""
    return str((fact.get("hedge") if fact.get("disputed") else "") or fact["statement"]).strip()


def _digest(sheet: dict[str, Any], record: dict[str, Any]) -> str:
    """What the second check saw: the facts, the question, the answer and the name. Any other words need a new one."""
    seen = [[f["id"], f["statement"], f.get("hedge") or "", bool(f.get("disputed"))] for f in sheet.get("facts") or []]
    return hashlib.sha256(json.dumps([seen, record["hook"], record.get("answer"), record["title"]],
                                     ensure_ascii=False).encode()).hexdigest()[:16]


class Taken(NamedTuple):
    near: list[str]    # what an idea must not come near: the bank (queued, made, published, rejected), what you turned
    #                    down, and what was dropped from the catalogue
    exact: set[str]    # an idea a look-up did not find true: only itself, another story of the same person may hold


def taken(db: Any) -> Taken:
    from . import ideas
    out = ideas.decided(db)
    false = {t for t, d in out.items() if str(d.get("why", "")).startswith(NOT_PROVEN)}
    return Taken([t["title"] for t in ideas.bank_topics()] + [t for t in out if t not in false]
                 + [i["title"] for i in ideas.catalogue() if i["state"] == "dropped"], false)


def repeats(title: str, known: Taken) -> str:
    from .topic_proposer import near_duplicate
    return near_duplicate(title, known.near) or (title if title in known.exact else "")


def care(record: dict[str, Any]) -> list[str]:
    """Every reason for care: what was assessed, and what its own words say."""
    from .topic_policy import care_words
    return list(dict.fromkeys([*(record.get("sensitivity") or []), *care_words(
        record["title"], record["hook"], record.get("answer") or "", *(record.get("key_facts") or []))]))


def open_questions(record: dict[str, Any]) -> dict[str, str]:
    """What only you can decide about an idea, as its card names it: the one thing your word can answer."""
    found = {}
    if reasons := care(record):
        found["sensitive"] = "It is sensitive: " + ", ".join(reasons)
    if record.get("doubt"):
        found["doubt"] = str(record["doubt"])
    return found


def question_mark(record: dict[str, Any]) -> str:
    """Which open questions a card named: your answer holds for these only."""
    return hashlib.sha256(json.dumps(open_questions(record), sort_keys=True).encode()).hexdigest()[:6]


def question_problem(record: dict[str, Any]) -> str:
    """Why an opening question may not stand over its facts ("" when it may): the one rule of the check and the gate."""
    from .topic_policy import hook_hedge_problems, hook_passes
    if not hook_passes(record["hook"]) or "?" not in record["hook"]:
        return "its opening question does not pass the opening rule"
    if problems := hook_hedge_problems(record):
        return "its opening question is surer than its facts: " + problems[0]
    return ""


def gate(db: Any, record: dict[str, Any], allow: tuple[str, ...] = (), known: Taken | None = None) -> str:
    """The first criterion an idea does not meet now, in plain words; "" when it may be added. Every way in asks it.
    `allow`: the open questions you answered on its card; nothing else can be passed over. `known`: what it must not
    repeat, when already read."""
    from . import topic_intake
    from .llm import undated
    from .topic_proposer import bank_topic
    if record.get("stage") == "short":
        return "it waits for the short Reel"
    if record.get("stage") not in ("ready", "decide"):
        return "it is not checked yet"
    for question, words in open_questions(record).items():
        if question not in allow:
            return words[:1].lower() + words[1:]
    if why := title_problem(record["title"]):
        return why
    if why := question_problem(record):
        return why
    if not str(record.get("answer") or "").strip():
        return "its facts do not answer its opening question"
    if dup := repeats(record["title"], known or taken(db)):
        return f"it repeats {dup}"
    topic, proof = bank_topic(record), record.get("proof") or {}
    sheet = topic_intake.sheet_on_file(topic)
    if why := facts_problem(sheet, tuple(proof.get("weak") or ())):
        return why
    # By the names as they were recorded: a proof is only kept when two models made it (_check), and one from before two
    # names became one model (llm.ROUTED_TO) is not taken back
    by, writers = ({undated(m) for m in proof.get(k) or []} for k in ("by", "writers"))
    if not by or not writers or by & writers:
        return "no second model checked it"
    if proof.get("saw") != _digest(sheet or {}, record):
        return "its facts changed since the second check"
    seen = topic_intake.pictures(record["slug"])
    if not seen.ready or seen.pending:
        return seen.why[:1].lower() + seen.why[1:] or "its pictures are not all checked"
    return ""


def _score(record: dict[str, Any]) -> tuple[float, str]:
    from .ideas import UNSCORED
    return -float(record.get("score") or UNSCORED), str(record["title"])


def passing(db: Any) -> list[dict[str, Any]]:
    """The ideas that pass every criterion now, those you left out of Add all too; of two that repeat each other, the
    one with the better score."""
    from .topic_proposer import near_duplicate, pending
    known, found = taken(db), []
    for r in sorted(pending(db).values(), key=_score):
        if r.get("stage") == "ready" and not near_duplicate(r["title"], [f["title"] for f in found]) and not gate(
                db, r, known=known):
            found.append(r)
    return found


def ready(db: Any, with_left_out: bool = False, found: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The ideas that pass, best first: what Add all adds, or `with_left_out` all of them. `found`: passing(db), when
    already asked."""
    from . import ideas
    return ideas.ranked([r for r in (passing(db) if found is None else found) if with_left_out or not r.get("out")],
                        ideas.queue_regions(db))


def undecided(db: Any) -> dict[str, dict[str, Any]]:
    """The proven ideas only you can decide on: sensitive, or in doubt."""
    from .topic_proposer import pending
    return {slug: r for slug, r in pending(db).items() if r.get("stage") == "decide"}


def short_ones(db: Any) -> int:
    """How many proven ideas wait for the short Reel."""
    from .topic_proposer import pending
    return sum(r.get("stage") == "short" for r in pending(db).values())


# ------------------------------------------------------------------ the second check
class FactVerdict(BaseModel):
    id: str
    in_source: bool       # its quotes say it
    too_certain: bool     # it is surer than they are
    correction: str       # the fact as they allow it; "" when it stands, or must go


class IdeaVerdict(BaseModel):
    facts: list[FactVerdict]
    answers: bool               # the facts answer the opening question
    answer_correction: str
    question_correction: str
    missing: str                # the best-known part of the story, when it is not told; "" for nothing
    contradicted: str           # newer research against a fact or the answer, with its address; "" for none
    weak_sites: list[str]       # hosts among the quotes that are no serious source
    title_fits: bool
    sensitivity: list[str]
    doubt: str                  # what neither the quotes nor the search settle; "" for nothing


class NoSecondModel(RuntimeError):
    """No model is set up for the check but the one that writes."""


CHECK_SYSTEM = f"""You are the independent second checker of a history channel. Another model wrote these facts. \
Trust nothing it wrote; hold every word against the quotes and the search.
- in_source: true only if the fact's own quotes state it. A number, date, name or cause they do not state is not in \
the source.
- too_certain: true if the fact says more surely what the quotes call probable, disputed, one view, a legend or an \
estimate.
- correction: for a fault you can mend from its own quotes, the whole fact as they allow it, hedged as they are; \
empty when the fact stands or must go.
- answers: true only if the facts together answer the opening question. answer_correction and question_correction: \
the right words, from the facts alone, when the present ones are wrong, misleading or imply something false; \
empty when they stand. A question has at most {config.HOOK_MAX_WORDS} words.
- missing: what most people know this subject for, when neither the facts nor the answer mention it; else empty.
- contradicted: newer research that speaks against a fact or the answer, with its address; else empty.
- weak_sites: the hosts, written as in the quotes' addresses, that are no serious source (a shop, a personal \
page, a content farm, a travel seller, a forum).
- title_fits: whether the title fits a public heading: true, plain, no sensation, no slur.
- sensitivity: deaths, human remains, war, living religious practice, animal harm, when the story is about one; \
else empty.
- doubt: a real doubt about the subject that neither the quotes nor the search settle; else empty. Never use it for \
a fault you can name in another field."""


TASK = "idea_check"   # the second check's own name: whether Claude may be asked for it is claude_first.ROUTES


def own_check(record: dict[str, Any]) -> bool:
    """Whether the idea's second check is by a model that wrote it, since no other one could be asked."""
    from .llm import OWN_MODEL
    return any(str(m).endswith(OWN_MODEL) for m in (record.get("proof") or {}).get("by") or [])


def second_models(writers: Iterable[str] = ()) -> list[tuple[str, list[str]]]:
    """Who may give the second check of what `writers` wrote, in the order they are asked: [(provider, its models)].
    None of them wrote: the names are those recorded when the idea was looked up and its facts were built, so Gemini
    checks what Claude wrote and Claude what Gemini wrote. [] when nobody else is there."""
    from . import claude_first, free_llm, openai_llm, openai_tier, trace_check
    from .llm import BudgetExceeded, base_model, model_chain, task
    wrote, free = {base_model(m) for m in writers}, free_llm.enabled()

    def clean(model: str) -> bool:
        return bool(model) and base_model(model) not in wrote

    def claude() -> list[str]:
        if free:
            with task(TASK):
                if not free_llm.claude_fallback_ready() or (claude_first.on() and claude_first.closed(TASK)):
                    return []
        names = dict.fromkeys([*config.SECOND_CHECK_MODELS, config.CLAUDE_MODEL, *config.CLAUDE_FALLBACK_MODELS])
        try:   # over the monthly budget every call goes to one model
            return [m for m in names if clean(m) and (claude_first.on() or clean(model_chain([m])[0]))]
        except BudgetExceeded:
            return []
    checker = config.FREE_CHECKER_MODEL
    gemini = [checker] if clean(checker) and (free or trace_check.gemini_checker_available()) else []
    with task(TASK):   # rc104: the model that answers it now (openai_tier.model_now), only a task OpenAI may take
        model = openai_tier.model_now(TASK)
        openai = ([model] if free_llm.openai_fallback_ready() and clean(model)
                  and not any(openai_llm.is_openai_model(m) for m in wrote) else [])
    first, then = (("gemini", gemini), ("claude", claude())) if free else (("claude", claude()), ("gemini", gemini))
    return [c for c in (first, then, ("openai", openai)) if c[1]]


def _verdict(who: str, models: list[str], prompt: str) -> IdeaVerdict:
    from . import claude_first, free_llm
    from .llm import LLMError, structured_call
    if who == "openai":
        from .llm import task
        with task(TASK):   # its own name whoever calls: the guard and the model are the task's (openai_tier)
            return free_llm._openai_takes(CHECK_SYSTEM, prompt, IdeaVerdict, "checker", "heavy", [],
                                          {"effort": "medium"})
    if who == "gemini":
        with claude_first.gemini():   # Gemini checks, whoever is asked first elsewhere: Claude may have written it
            return free_llm.structured(CHECK_SYSTEM, prompt, IdeaVerdict, role="checker", thinking="medium")
    if not claude_first.on():
        return structured_call(CHECK_SYSTEM, prompt, IdeaVerdict, effort="medium", models=models)
    try:
        return structured_call(CHECK_SYSTEM, prompt, IdeaVerdict, effort="medium", max_tokens=24_000, models=models,
                               request_timeout=claude_first.HEAVY_TIMEOUT, stream=True)
    except LLMError as e:
        claude_first.note_failure(e)
        raise


def _ask_second(record: dict[str, Any], sheet: dict[str, Any], news: str | None, writers: Iterable[str] = ()
                ) -> tuple[IdeaVerdict, str, list[str]]:
    """(the verdict, what the search for newer research found, the models that gave the verdict). `news`: that search's
    text, when made. `writers`: the models that wrote the idea and its facts. Where nobody else can be asked, Gemini
    checks its own work, and its name then says so (llm.OWN_MODEL): the ideas never wait for a model that is not
    there."""
    from . import free_llm, gemini, prompt_fence, trace_check
    from .llm import OWN_MODEL, LLMError, research, task, watch_answered
    from .topic_proposer import NotChecked, _billed
    asks, free = second_models(writers), free_llm.enabled()
    itself = free or trace_check.gemini_checker_available()   # Gemini, when nobody else is left
    if not asks and not itself:
        raise NoSecondModel("no second model is there for the check but the one that writes")
    facts = "\n".join(f"{f['id']}: {_said(f)}\n" + "\n".join(
        f"  [{e['url']}] {e['quote'][:600]}" for e in f["evidence"]) for f in sheet["facts"])
    told = f"Title: {record['title']}\nOpening question: {record['hook']}\nAnswer: {record.get('answer') or ''}"
    with task(TASK):
        if news is None:
            ask = (f"{told}\nFacts:\n" + "\n".join(f"- {_said(f)}" for f in sheet["facts"])
                   + "\nSearch for research or corrections of the last ten years that speak against any of these, for "
                     "what experts dispute, and for what most people know this subject for. Give each with its page; "
                     "say so when you find none.")
            system = "You look for newer research against claims about history. Report only what the pages say."
            # The pages are what counts here, and whoever gives the verdict reads them: the free engine's search is
            # Gemini's, also where Claude or OpenAI judges
            by_claude = not free and asks and asks[0][0] == "claude"
            model = config.FREE_CHECKER_MODEL or config.GEMINI_MODEL
            news, pages = (research(system, ask, web_search_uses=5, effort="medium", models=asks[0][1]) if by_claude
                           else _billed(lambda: gemini.research(system, ask, model=model), model,
                                        free_llm.SEARCH_REQUESTS))
            if not pages:   # an answer from memory is no search
                raise NotChecked("the search for newer research named no pages")
        mark = prompt_fence.new_token()
        prompt = prompt_fence.fence_note(mark) + "\n\n" + "\n\n".join((
            prompt_fence.fence("idea", told, mark), prompt_fence.fence("facts_and_their_quotes", facts, mark),
            prompt_fence.fence("search_for_newer_research", news, mark))) + "\n\nJudge every fact by its id."
        if itself and "gemini" not in dict(asks):
            asks.append(("itself", [config.FREE_CHECKER_MODEL]))
        for n, (who, models) in enumerate(asks, 1):
            try:
                with watch_answered() as by:
                    verdict = _verdict("gemini" if who == "itself" else who, models, prompt)
                break
            except (LLMError, sqlite3.Error) as e:
                if n == len(asks):
                    raise
                log.info("%s could not give the second check of an idea (%s); the next one is asked.", who, e)
        prompt_fence.check_reply(verdict, mark)
    if who == "itself":
        log.warning("The second check of %s is by the model that wrote it: no other one could be asked.",
                    record["title"])
        by = [m + OWN_MODEL for m in by]
    return verdict, news, sorted(set(by))


def _weak(sheet: dict[str, Any], said: list[str]) -> set[str]:
    """The sheet's sites the checker called weak, however it wrote them: an address, a host, or a bare name. One that
    is none of them cannot be read as a verdict."""
    from .fact_sheet import site_of
    from .topic_proposer import NotChecked
    sites = {site_of(e["url"]) for f in sheet["facts"] for e in f.get("evidence") or []}
    found = set()
    for words in said:
        host = re.sub(r"^https?://", "", words.strip().lower()).split("/")[0].split(":")[0].removeprefix("www.")
        if not host:
            continue
        hits = {s for s in sites if s == host or s.endswith("." + host) or host.endswith("." + s)
                or ("." not in host and host in s.split("."))}
        if not hits:
            raise NotChecked("the second check named a weak source that is not among the pages")
        found |= hits
    return found


def _other(words: str, now: str) -> str:
    """Corrected words that differ from the present ones, else ""."""
    words = " ".join(words.split())
    return words if words and words.casefold().rstrip(".?! ") != " ".join(now.split()).casefold().rstrip(".?! ") else ""


def _wishes(record: dict[str, Any], sheet: dict[str, Any], v: IdeaVerdict) -> list[str]:
    """What the second check would say otherwise although nothing is false."""
    out = []
    if better := _other(v.question_correction, record["hook"]):
        out.append(f"another question: {better}")
    if better := _other(v.answer_correction, record.get("answer") or ""):
        out.append(f"another answer: {better}")
    seen = {f.id: f for f in v.facts}
    out += [f"another fact {f['id']}: {better}" for f in sheet["facts"]
            if f["id"] in seen and (better := _other(seen[f["id"]].correction, _said(f)))]
    if v.missing.strip():
        out.append("the best-known part of the story is missing: " + " ".join(v.missing.split()))
    return out


def _faults(record: dict[str, Any], sheet: dict[str, Any], v: IdeaVerdict) -> list[str]:
    """What the second check found wrong, in plain words, and what the gate would refuse of the question."""
    seen = {f.id: f for f in v.facts}
    out = [f"fact {f['id']} " + ("was not judged" if f["id"] not in seen else "is not in its source" if
                                 not seen[f["id"]].in_source else "is surer than its source")
           for f in sheet["facts"] if f["id"] not in seen or not seen[f["id"]].in_source or seen[f["id"]].too_certain]
    if not v.answers:
        out.append("the facts do not answer its question")
    if v.contradicted.strip():
        out.append("newer research speaks against it: " + " ".join(v.contradicted.split())[:160])
    if not v.title_fits:
        out.append("its name does not fit a public heading")
    if why := question_problem({**record, "key_facts": [_said(f) for f in sheet["facts"]]}):
        out.append(why)
    return out


def _corrected(record: dict[str, Any], sheet: dict[str, Any], v: IdeaVerdict) -> None:
    """The sheet and the record with every correction the checker gave: a fact it worded anew from its own quotes is
    told so, with no number the quotes lack; a faulty one it could not mend goes, and with it every card made from
    it."""
    from . import fact_sheet
    from .topic_policy import hook_passes
    seen, facts, changed = {f.id: f for f in v.facts}, [], set()
    for f in sheet["facts"]:
        found = seen.get(f["id"])
        words = _other(found.correction, _said(f)) if found else ""
        if found and found.in_source and not found.too_certain and not words:
            facts.append(f)
            continue
        changed.add(f["id"])
        have = [n for e in f["evidence"] for n in fact_sheet.numbers_in(e["quote"])]
        if found and words and all(fact_sheet._number_supported(n, have) for n in fact_sheet.numbers_in(words)):
            kept = {k: x for k, x in f.items() if k not in ("quantities", "description")}
            disputed = found.too_certain or bool(f.get("disputed"))
            facts.append({**kept, "statement": words, "hedge": words if disputed else "", "disputed": disputed})
    sheet = fact_sheet._without_cards_on({**sheet, "facts": facts}, changed)
    fact_sheet.save(sheet)
    if hook_passes(v.question_correction):
        record["hook"] = v.question_correction.strip()
    if v.answer_correction.strip():
        record["answer"] = v.answer_correction.strip()
    record["hook"] = _hedged(record["hook"], [_said(f) for f in facts])


def _hedged(question: str, facts: list[str]) -> str:
    """The question with "about" before a number its facts hedge, when that makes it stand ("How did 40 smiths" over
    "about 40 smiths"), "roughly" after a word like "the"; else as it is."""
    from .topic_policy import hook_hedge_problems
    now = {"hook": question, "key_facts": facts}
    for number in re.findall(r"\d[\d,.]*\d|\d", question):
        if any(f" {number.replace(',', '')} without" in p for p in hook_hedge_problems(now)):
            alone = rf"(?<![\d.,]){re.escape(number)}(?![\d.,]*\d)"
            the = r"(?i:\b(?:the|this|that|these|those|its|his|her|their) )"
            word = "roughly" if re.search(the + alone, now["hook"]) else "about"
            now["hook"] = re.sub(alone, f"{word} {number}", now["hook"], count=1)
    return now["hook"] if not question_problem(now) else question


# ------------------------------------------------------------------ the steps
class Later(Exception):
    """This step cannot be made now, and nothing is wrong with the idea."""


class Stop(Exception):
    """No step may start now, for any idea: the time, the money, Wikimedia or a run says no."""


class TooFewPictures(Exception):
    """Everything else may hold: the idea is set aside, not dropped."""


def _sources() -> list[str]:
    """The picture sources connected now: a new one is a reason to look again."""
    from .museum_sources import SOURCES
    return ["commons", *sorted(SOURCES)]


def resting(work: dict[str, Any], now: datetime | None = None) -> bool:
    """Whether an idea set aside (too few pictures, or no verdict three times) still rests. A new picture source wakes
    the first kind."""
    aside = work.get("aside")
    if not aside:
        return False
    if "sources" in aside and not set(_sources()) <= set(aside["sources"]):
        return False
    return (now or datetime.now(UTC)) - datetime.fromisoformat(aside["at"]) < timedelta(days=aside["days"])


def _begin(idea: dict[str, Any]) -> dict[str, Any]:
    """The work on an idea nobody began: its pictures first when its Wikipedia page is known or a search described it,
    since they cost least; else the look-up, which names one."""
    from .topic_proposer import TopicProposal, _slugify, unproven
    work: dict[str, Any] = {"idea": idea, "step": "look", "tries": 0, "writers": []}
    if record := idea.get("record"):   # a search's find, or one that waited since before rc93
        if not unproven(TopicProposal.model_validate(record)) and record.get("writers"):
            work |= {"record": {**record, "slug": _slugify(idea["title"])}, "step": "pictures", "looked": True,
                     "writers": record["writers"]}
    elif page := idea.get("page"):
        work |= {"step": "pictures", "record": {
            "slug": _slugify(idea["title"]), "title": idea["title"], "sub_theme": "", "hook": idea["opening"],
            "location": {"name": page, "city": "", "region": "", "country": ""}, "key_facts": [], "hashtags": [],
            "image_queries": [page, *([idea["also"]] if idea.get("also") else [])], "image_keywords": [page.lower()],
            "why_it_works": idea["why"], "sources": [], "region_group": idea["region"], "sensitivity": []}}
    return work


def _pictures(db: Any, work: dict[str, Any]) -> str:
    from . import asset_pipeline as ap
    from . import topic_intake
    from .photo_queries import with_categories
    from .topic_proposer import NotChecked, bank_topic, keep_spec, photo_spec
    record = work["record"]

    def enough() -> bool:
        seen = topic_intake.pictures(record["slug"])
        return seen.ready and not seen.pending
    if not work.get("spec"):
        spec = with_categories(photo_spec(record), {"commons_categories": work["idea"].get("categories") or []})
        if spec.get("subject_unresolved"):
            if work.get("looked"):
                raise TooFewPictures("No exact Wikipedia page names it, so its pictures cannot be checked.")
            return "look"   # the look-up names its page
        keep_spec(record["slug"], spec)
        work["spec"] = True
    if not enough():
        ap.ensure_pool(bank_topic(record), refresh=True)
    if not enough():
        if ap.rate_limit_hold() or ap.search_rests():
            raise Later("Wikimedia asked for a pause")
        seen = topic_intake.pictures(record["slug"])
        # rc97: enough pictures, none of what its question asks to see: that is the reason, not the number
        if seen.kind == topic_intake.MISSED or (seen.kind == topic_intake.SHORT and seen.have >= seen.need):
            raise TooFewPictures(seen.why)
        if seen.kind in (topic_intake.SHORT, topic_intake.RIGHTS, topic_intake.IDENTITY):   # looked for to the end
            raise TooFewPictures(f"Only {seen.have} usable pictures were found; it needs {seen.need}.")
        raise NotChecked(seen.why or "its pictures are not all checked")
    work["seen"] = topic_intake.pictures(record["slug"]).have
    proof, sheet = record.get("proof") or {}, topic_intake.sheet_on_file(bank_topic(record))
    if sheet and proof.get("saw") == _digest(sheet, record) and not question_problem(record) and not facts_problem(
            sheet, tuple(proof["weak"]), SHORT_FACTS):   # it had passed, and only its pictures had not held
        proof["pictures"] = work["seen"]
        return "done"
    return "facts" if work.get("looked") else "look"


def _look(db: Any, work: dict[str, Any]) -> str:
    from . import topic_proposer
    idea = work["idea"]
    record = topic_proposer.look_up(idea)
    record["sensitivity"] = list(dict.fromkeys([*idea.get("sensitive", []), *record["sensitivity"]]))
    if idea.get("region"):
        record["region_group"] = idea["region"]
    work["record"] = record | {k: idea[k] for k in ("field", "score") if idea.get(k)}
    work["looked"] = True
    return "facts" if work.get("seen") else "pictures"


def _sheet(topic: dict[str, Any]) -> dict[str, Any]:
    from . import fact_sheet, topic_intake
    sheet = topic_intake.sheet_on_file(topic)
    if not sheet or len(sheet.get("facts") or []) < SHORT_FACTS:
        raise fact_sheet.FactStarvedTopicError("its fact sheet is gone")
    return sheet


def _facts(db: Any, work: dict[str, Any]) -> str:
    from . import claude_first, fact_sheet, free_llm, topic_subject
    from .topic_proposer import NotProven, bank_topic
    topic = bank_topic(work["record"])
    if fact_sheet.research_hold():
        raise Later("Wikimedia asked for a pause")
    try:
        saved = fact_sheet.load(topic["id"])
        if not saved or topic_subject.trimmed(saved, topic, SHORT_FACTS) is None:
            fact_sheet.build(topic, least=SHORT_FACTS)
        else:   # a sheet from before: who wrote it is not recorded, so whoever may have counts as its writer
            free = free_llm.enabled()
            work["writers"] += [*([config.FREE_WRITER_MODEL] if free else []),
                                *([config.CLAUDE_MODEL] if not free or claude_first.on() else [])]
        sheet = _sheet(topic)
    except fact_sheet.OffSubjectSheetError:
        raise NotProven("What was found is not about its subject.") from None
    except fact_sheet.FactStarvedTopicError:
        raise NotProven("Too few facts could be proven from the pages opened.") from None
    if why := facts_problem(sheet, least=SHORT_FACTS):
        raise NotProven(why[:1].upper() + why[1:] + ".")
    return "check"


def _check(db: Any, work: dict[str, Any]) -> str:
    from .llm import base_model
    from .topic_proposer import NotChecked, NotProven, bank_topic
    record = work["record"]
    topic = bank_topic(record)
    sheet = _sheet(topic)
    writers = {base_model(m) for m in work["writers"]}
    verdict, work["news"], by = _ask_second(record, sheet, work.get("news"), work["writers"])
    if not by or not writers or writers & {base_model(m) for m in by}:
        work.pop("news")
        raise NotChecked("the model that wrote it answered the second check")
    weak = _weak(sheet, verdict.weak_sites) | set(work.get("weak") or [])
    work["weak"] = sorted(weak)
    record["sensitivity"] = list(dict.fromkeys([*record["sensitivity"], *verdict.sensitivity]))
    faults, wishes = _faults(record, sheet, verdict), _wishes(record, sheet, verdict)
    if (faults or wishes) and not work.get("fixed"):
        _corrected(record, sheet, verdict)
        work["fixed"], sheet = True, _sheet(topic)
        if why := facts_problem(sheet, tuple(weak), SHORT_FACTS):
            raise NotProven("After the second check " + why + ".")
        return "check"
    if faults:
        raise NotProven("The second check still found: " + "; ".join(faults)[:180] + ".")
    if why := facts_problem(sheet, tuple(weak), SHORT_FACTS):
        raise NotProven("After the second check " + why + ".")
    facts, sites = serious_facts(sheet, tuple(weak))
    record["key_facts"] = [_said(f) for f in facts][:8]
    record["hook"] = _hedged(record["hook"], record["key_facts"])
    if why := question_problem(record):   # over the facts it keeps, as the gate asks it
        raise NotProven("After the second check " + why + ".")
    doubts = [" ".join(verdict.doubt.split())] if verdict.doubt.strip() else []
    if wishes:
        doubts.append("The second check still wants " + "; ".join(wishes))
    record.pop("doubt", None)   # one from an earlier check
    if doubts:
        record["doubt"] = " ".join(doubts)[:300]
    record["proof"] = {"facts": len(facts), "sites": sorted(sites), "weak": sorted(weak), "by": by,
                       "writers": sorted(writers), "pictures": work["seen"], "at": datetime.now(UTC).date().isoformat(),
                       "corrected": bool(work.get("fixed")), "saw": _digest(sheet, record)}
    return "done"


STEPS = {"pictures": _pictures, "look": _look, "facts": _facts, "check": _check}
Clock = Callable[[float], bool]   # whether work of so many seconds, begun now, ends in time


def before_the_run(seconds: float, now: datetime | None = None) -> bool:
    """For a tap at any hour: it ends before the next daily run."""
    from .local_time import zone
    local = (now or datetime.now(UTC)).astimezone(zone())
    hour, minute = (int(x) for x in config.DAILY_RUN_TIME.split(":"))
    run = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return local + timedelta(seconds=seconds) <= (run if run > local else run + timedelta(days=1))


def before_the_night(seconds: float, now: datetime | None = None) -> bool:
    """For the evening's part: it ends before the nightly pass begins."""
    from .asset_pipeline import NIGHTLY_HOUR
    from .local_time import zone
    local = (now or datetime.now(UTC)).astimezone(zone())
    start = local.replace(hour=NIGHTLY_HOUR, minute=0, second=0, microsecond=0)
    if local.hour >= 12:
        start += timedelta(days=1)
    return local + timedelta(seconds=seconds) <= start


def _may_start(db: Any, step: str, clock: Clock, by_itself: bool) -> None:
    """Asked before every step, the search for new ideas ("search") included, so whatever you or the bot decide in the
    meantime waits for one step at most. Raises Stop with the reason. `by_itself`: nobody tapped: it needs the switch,
    and it stops for Pause. A tap asks everything else."""
    from . import asset_pipeline as ap
    from . import cadence, ideas
    from .operator_jobs import checkpoint
    checkpoint()   # Cancel in Jobs
    if why := _goes_first(db, by_itself):
        raise Stop(why)
    if ideas.switched_off():
        raise Stop("the monthly limit for heavy AI tasks is $0")
    used, limit = spent(db), limit_usd(db)
    if used + STEP_USD[step] * ideas.price_factor() > limit:
        raise Stop(f"the ideas' limit for this month is reached (${used:.2f} of ${limit})")
    if ap.rate_limit_hold():   # a search engine that is too busy stops no listing of a category (rc94), nor a text
        raise Stop("Wikimedia asked for a pause")
    if step == "pictures" and ap.documentary_space_short():
        raise Stop("the disk is nearly full")
    if not clock(_seconds(step)):
        raise Stop("the time was up")
    # the episodes' money comes first, for as many a day as are made and some more; only a tap asks before their cost is
    # known
    dear = cadence._too_dear(db, lambda: False, datetime.now(UTC), cadence.A_DAY * (2 if cadence.two(db) else 1))
    if dear is None:
        raise Stop("what an episode costs could not be read")
    if dear == cadence.NOT_KNOWN:
        if by_itself:
            raise Stop(dear)
    elif dear:
        raise Stop(f"the episodes' money comes first: {dear}")


def _goes_first(db: Any, by_itself: bool) -> str:
    """What ends the work on ideas at once, a picture search included, or ""."""
    from .control import is_paused, release_waits
    if by_itself and not auto(db):
        return "Keep the queue full is off"
    if by_itself and is_paused(db):
        return "everything is paused"
    if release_waits():
        return "a new version waits to be installed"
    return "a video is being made" if db.get_active_progress() or _run_begins(db) else ""


def _run_begins(db: Any) -> bool:
    """Whether the daemon has a run in hand that is not on the progress card yet. One that only waits for your review
    is none (main.busy_lease, main._lease_review)."""
    try:
        lease = json.loads(db.get_setting("busy:the production run") or "{}")
        since = datetime.fromisoformat(lease["started"])
    except (ValueError, KeyError, TypeError):
        return False
    return not lease.get("review") and datetime.now(UTC) - since < timedelta(hours=6)


def _seconds(step: str) -> float:
    from . import asset_pipeline as ap
    if step == "pictures":
        return config.PHOTO_POOL_FETCH_PASSES * (ap.FETCH_TIMEOUT + ap.TARGET_POOL * ap.REVIEW_SECONDS_PER_PHOTO)
    return STEP_SECONDS


def spent(db: Any, month: str = "") -> float:
    """What the ideas cost in a month: every call made for them is recorded as theirs (run_cost's stage "ideas")."""
    with db._conn() as conn:
        return float(conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage WHERE stage = 'ideas' AND substr(created_at, 1, 7) = ?",
            (month or datetime.now(UTC).strftime("%Y-%m"),)).fetchone()[0])


def limit_usd(db: Any) -> int:
    kept = _kept(db, LIMIT_KEY, LIMIT_USD)
    return kept if kept in LIMITS else LIMIT_USD


def set_limit(db: Any, usd: int) -> None:
    if usd in LIMITS:
        db.set_setting(LIMIT_KEY, json.dumps(usd))


def _count(db: Any, **more: int) -> None:
    """Adds to the month's counts: ideas "looked" at, "judged" (to the end), "proven", and "passed" for Add all."""
    def change(months: dict[str, Any]) -> None:
        month = months.setdefault(datetime.now(UTC).strftime("%Y-%m"), {"usd": 0.0})   # "usd": an earlier build read it
        for name, n in more.items():
            month[name] = month.get(name, 0) + n
    _change(db, COST_KEY, {}, change)


_BEING_CHECKED: list[str] = []   # the title of the idea this process checks now


def being_checked() -> str:
    """Which idea is checked at this moment, "" while none is (a search, or between two)."""
    return next(iter(_BEING_CHECKED[-1:]), "")


def prove(db: Any, idea: dict[str, Any], clock: Clock | None = None, by_itself: bool = False) -> tuple[str, str]:
    """_prove, while the pages can say which idea it is about."""
    _BEING_CHECKED.append(str(idea["title"]))
    try:
        return _prove(db, idea, clock, by_itself)
    finally:
        _BEING_CHECKED.pop()


def _prove(db: Any, idea: dict[str, Any], clock: Clock | None = None, by_itself: bool = False) -> tuple[str, str]:
    """Takes one idea as far as it goes now: ("ready", "decide" or "short", ""), ("dropped", why), ("aside", why:
    too few pictures) or ("later", why: no verdict). Stop, a spent cap, a cancelled job and a missing second model go
    on to the caller; the step it stood at is kept."""
    from . import topic_proposer
    from .asset_pipeline import SearchStopped, stop_when
    from .commons import RateLimited
    from .credits import PoolBusy
    from .fact_sheet import MIN_VERIFIED_FACTS, ResearchHeld
    from .free_evidence import SearchUnanswered
    from .llm import watch_answered
    from .operator_jobs import JobCancelled, Refusal, checkpoint
    from .run_cost import stage_context
    slug = topic_proposer._slugify(idea["title"])
    begun = proving(db).get(slug)
    if not begun:   # what costs nothing first
        why = repeats(idea["title"], taken(db))
        if why := f"It repeats {why}." if why else title_problem(idea["title"]):
            _drop(db, slug, idea, why[:1].upper() + why[1:])
            return "dropped", why
        _count(db, looked=1)
    work = begun or _begin(idea)
    work.pop("aside", None)

    def keep() -> None:
        _change(db, PROVING_KEY, {}, lambda all_: all_.__setitem__(slug, work))

    def ended() -> bool:
        try:
            checkpoint()
        except JobCancelled:
            return True
        return bool(_goes_first(db, by_itself))
    keep()
    while work["step"] != "done":
        _may_start(db, work["step"], clock or before_the_run, by_itself)
        try:
            with stage_context("ideas"), watch_answered() as answered, stop_when(ended):
                step = STEPS[work["step"]](db, work)
            if work["step"] in ("look", "facts"):
                work["writers"] = sorted({*work["writers"], *answered})
            work["step"], work["tries"] = step, 0
        except topic_proposer.NotProven as no:
            _drop(db, slug, idea, str(no))
            _count(db, judged=1)
            return "dropped", str(no)
        except TooFewPictures as few:
            work["aside"] = {"at": datetime.now(UTC).isoformat(), "sources": _sources(), "days": AGAIN_DAYS}
            _count(db, judged=1)
            log.info("Idea set aside for %d days: %s: %s", AGAIN_DAYS, idea["title"], few)
            return "aside", str(few)
        except (Later, RateLimited, PoolBusy, ResearchHeld, SearchUnanswered) as e:   # not the idea's
            log.info("Idea left at its step %r: %s: %s", work["step"], idea["title"], e)
            return "later", str(e) if isinstance(e, Later) else "Wikimedia does not answer just now"
        except SearchStopped:   # its pictures are looked for again
            checkpoint()
            raise Stop(_goes_first(db, by_itself) or "something else goes first") from None
        except (JobCancelled, NoSecondModel):
            raise
        except Exception as e:  # noqa: BLE001 - no verdict: the next idea is asked, and this one again later
            if isinstance(e, Refusal) and not e.temporary:   # a cap or a key: it is the same for every idea
                raise
            work["tries"] += 1
            log.warning("Idea %s: no verdict at its step %r (%d of %d): %s: %s", idea["title"], work["step"],
                        work["tries"], TRIES, type(e).__name__, e)
            if work["tries"] >= TRIES:
                work["tries"] = 0
                work["aside"] = {"at": datetime.now(UTC).isoformat(), "days": FAIL_DAYS}
            return "later", str(e) if isinstance(e, topic_proposer.NotChecked) else "a service gave no answer"
        finally:
            if slug in proving(db):
                keep()
    record = work["record"]
    record["sensitivity"] = care(record)
    record["stage"] = ("short" if record["proof"]["facts"] < MIN_VERIFIED_FACTS else
                       "decide" if open_questions(record) else "ready")
    if refused := record["stage"] != "short" and gate(db, record, tuple(open_questions(record))):
        # only what the gate takes has passed, and it takes no place in the next nights
        work.update(step="pictures", aside={"at": datetime.now(UTC).isoformat(), "days": FAIL_DAYS})
        keep()
        log.info("Idea set aside for %d days, checked but not taken: %s: %s", FAIL_DAYS, idea["title"], refused)
        return "aside", str(refused)
    topic_proposer.file(db, record, idea.get("slug") or record["slug"])
    _change(db, PROVING_KEY, {}, lambda all_: all_.pop(slug, None))
    _count(db, proven=1, judged=1, passed=int(record["stage"] == "ready"))
    return record["stage"], ""


def _drop(db: Any, slug: str, idea: dict[str, Any], why: str) -> None:
    """An idea that does not hold leaves for good, with its reason. One that is a topic already only leaves the waiting
    list: its searches and pictures are the topic's."""
    from . import ideas, topic_proposer
    if slug in {t["id"] for t in ideas.bank_topics()}:
        topic_proposer.discard(db, slug)
        _change(db, PROVING_KEY, {}, lambda all_: all_.pop(slug, None))
        return
    ideas.decide(db, idea["title"], f"{NOT_PROVEN}: {why}")
    topic_proposer.discard(db, slug, idea.get("slug") or slug)
    topic_proposer.keep_spec(slug, None)
    _change(db, PROVING_KEY, {}, lambda all_: all_.pop(slug, None))
    remove_pictures(db, slug)
    log.info("Idea dropped: %s: %s", idea["title"], why)


def remove_pictures(db: Any, slug: str) -> None:
    """The picture set of an idea that is no topic and will be none. Never a topic's, nor one that waits or is worked
    on; what cannot be removed now is left."""
    import shutil

    from . import asset_pipeline as ap
    from . import host_state
    from .credits import PoolBusy, pool_lock
    root = ap.ASSETS_DIR
    folder = root / slug
    if not re.fullmatch(r"[a-z0-9_]+", slug) or db.get_topic_by_id(slug) or slug in slugs(db):
        return
    for place in dict.fromkeys((folder, host_state.host_copy(folder))):
        if place.is_dir() and not place.is_symlink() and place.resolve().name == slug:
            try:
                with pool_lock(folder, wait=0):
                    pass   # nobody writes it
                shutil.rmtree(place)
            except (PoolBusy, OSError) as e:
                log.warning("The pictures of the dropped idea %s were not removed: %s", slug, e)


def lapsed(db: Any) -> list[tuple[dict[str, Any], str]]:
    """The proven ideas that do not pass any more, with the reason: a picture was refused, a fact changed, another
    topic came first. Those behind a better idea of the same story are none."""
    from .topic_proposer import pending
    from .ideas import bank_topics
    known, topics = taken(db), {t["id"] for t in bank_topics()}
    return [(r, why) for r in pending(db).values() if r.get("stage") in ("ready", "decide") and r["slug"] not in topics
            and (why := gate(db, r, tuple(open_questions(r)), known))]


def _again(db: Any) -> None:
    """Sends every lapsed idea back to its checks, with all that is known of it: only what failed is done again. One
    that repeats a topic by now leaves."""
    from . import ideas, topic_proposer
    topics = {t["id"] for t in ideas.bank_topics()}   # a stop in the middle of an addition left them here too
    topic_proposer.discard(db, *[slug for slug in topic_proposer.pending(db) if slug in topics])
    known = taken(db)
    for r, why in lapsed(db):
        idea = {"title": r["title"], "slug": r["slug"], "opening": r["hook"], "why": r["why_it_works"],
                "field": r.get("field") or "", "region": r["region_group"], "sensitive": [], "photos": 0, "source": "",
                **({"score": r["score"]} if r.get("score") else {})}
        if repeats(r["title"], known):
            _drop(db, r["slug"], idea, why[:1].upper() + why[1:] + ".")
            continue
        proof = r.get("proof") or {}
        work = {"idea": idea, "record": r, "step": "pictures", "looked": True, "spec": True, "tries": 0,
                "writers": proof.get("writers") or [], "weak": proof.get("weak") or []}
        _change(db, PROVING_KEY, {}, lambda all_, slug=r["slug"], w=work: all_.__setitem__(slug, w))
        topic_proposer.discard(db, r["slug"])
        log.info("Idea checked again: %s: %s", r["title"], why)


def candidates(db: Any) -> list[dict[str, Any]]:
    """What is proven next: what was begun, then what a search or an earlier release left waiting, then the catalogue,
    best first. Those that gave no verdict yet stand behind the first of the others, so none holds up a night and each
    gets its turn. Of two that repeat each other only the better one stands here, and none that repeats a waiting one of
    the same score or better."""
    from . import ideas
    from .topic_proposer import pending
    work = list(proving(db).values())
    waiting = pending(db)
    begun = [w["idea"] for w in work if not resting(w) and not w["tries"]]
    again = [w["idea"] for w in work if not resting(w) and w["tries"]]
    found = [{"title": r["title"], "slug": slug, "opening": r["hook"], "why": r["why_it_works"], "record": r,
              "field": r.get("field") or "", "region": r.get("region_group") or "", "sensitive": [], "photos": 0,
              "source": " ".join(s["url"] for s in r["sources"]) or "none yet"}
             for slug, r in waiting.items() if not r.get("stage")]
    names = {w["idea"]["title"] for w in work}
    fresh = [i for i in [*found, *ideas.left(db)] if i["title"] not in names]
    others = [(r["title"], _score(r)[0]) for r in waiting.values() if r.get("stage")] + [
        (w["idea"]["title"], _score(w["idea"])[0]) for w in work if not resting(w)]
    fresh = ideas.without_twins(fresh, others)
    turn = max(0, NIGHT_IDEAS - TRIES)
    return begun + fresh[:turn] + again + fresh[turn:]


# ------------------------------------------------------------------ the night
def evening(db: Any) -> None:
    """The first part of the night, from the evening to the nightly pass: ideas alone, while nothing else runs."""
    if auto(db) and not _tonight(db).get("cancelled"):
        _pass(db, before_the_night)


def night(db: Any, notify: Callable[..., Any], now: datetime | None = None) -> None:
    """Its second part, after the queue's own pictures and facts and before the daily run; then Keep the queue full
    adds from what is ready. With that switch off nothing here does or spends anything."""
    from . import asset_pipeline as ap
    if not auto(db):
        return
    if not _tonight(db).get("cancelled"):
        _pass(db, ap.documentary_step_fits)
    if _tonight(db).get("cancelled"):   # Cancel in Jobs holds for the whole night: nothing is added either
        return
    try:
        fill(db, notify, now)
        warn_low(db, notify)
    except Exception as e:  # noqa: BLE001 - it never costs the day
        log.exception("The night's work on ideas failed: %s", e)


def some_now(db: Any) -> int:
    """Your tap on Check some now: up to NIGHT_PASSED ideas that pass, at any hour. Returns how many did."""
    before = len(passing(db))
    _pass(db, before_the_run, by_itself=False)
    return max(0, len(passing(db)) - before)


def _pass(db: Any, clock: Clock, by_itself: bool = True) -> None:
    from .operator_jobs import JobCancelled, Refusal, checkpoint
    try:
        with _WORKING:
            try:
                _again(db)
                if by_itself:
                    refill(db, clock)
                _prove_some(db, clock, by_itself)
                checkpoint()
                paused = ""
            except JobCancelled:
                paused = "you cancelled it for this night" if by_itself else "you cancelled it"
                if by_itself:
                    _tonight(db, cancelled=1)
            except (Stop, Refusal, NoSecondModel) as e:   # it is the same for every idea
                paused = str(e).rstrip(".")
            except Exception as e:  # noqa: BLE001 - what is ready can still be added
                log.exception("The night's check of ideas failed: %s", e)
                paused = "the check stopped with a fault; it goes on next time"
        db.set_setting(PAUSED_KEY, paused)
        if paused:
            log.info("No more ideas are checked now: %s.", paused)
    except Exception as e:  # noqa: BLE001 - it never costs the day
        log.exception("The night's work on ideas failed: %s", e)


def _tonight(db: Any, **more: int) -> dict[str, Any]:
    """What this night did so far, both parts together; `more` is added to it."""
    from .local_time import zone
    night = (datetime.now(UTC).astimezone(zone()) + timedelta(hours=12)).date().isoformat()

    def change(done: dict[str, Any]) -> dict[str, Any]:
        if done.get("night") != night:
            done.clear()
            done.update(night=night, looked=0, passed=0, searched=0, cancelled=0)
        for name, n in more.items():
            done[name] = done.get(name, 0) + n
        return dict(done)
    return _change(db, TONIGHT_KEY, {}, change)


def _prove_some(db: Any, clock: Clock, by_itself: bool) -> None:
    """Proves the best ideas, one after the other, until the night (or your tap) has its share. Stop says why it ended
    before."""
    from . import cadence
    waiting = len(ready(db, with_left_out=True))
    short = waiting + cadence.ready_topics(db)[0] < AUTO_UNDER_TWO
    goal, silent = NIGHT_PASSED if short or not by_itself else NIGHT_PASSED_FULL, 0
    mine = {"looked": 0, "passed": 0}   # a tap has a share of its own
    for idea in candidates(db):
        done = _tonight(db) if by_itself else mine
        if idea["sensitive"]:   # it would wait for your word: you start it from its card
            continue
        if waiting >= POOL_FULL or done["looked"] >= NIGHT_IDEAS or done["passed"] >= goal:
            return
        outcome, why = prove(db, idea, clock, by_itself)
        passed = outcome == "ready"
        waiting += passed
        mine = {"looked": mine["looked"] + 1, "passed": mine["passed"] + passed}
        if by_itself:
            _tonight(db, looked=1, passed=int(passed))
        silent = silent + 1 if outcome == "later" else 0
        if silent >= SILENT:
            raise Stop(f"{SILENT} ideas in a row got no answer: {why}")


# ------------------------------------------------------------------ the stock
def left_to_check(db: Any) -> int:
    """The ideas nobody checked yet that have enough pictures counted, and those a search found."""
    return sum(not i.get("sensitive") for i in candidates(db))


def weeks_left(db: Any, stock: int | None = None) -> int:
    """How many weeks the stock lasts, from the share of ideas that pass and the Reels a day. `stock`: left_to_check,
    when already counted."""
    from . import cadence
    months = _kept(db, COST_KEY, {}).values()
    judged, passed = (sum(m.get(k, 0) for m in months) for k in ("judged", "passed"))
    rate = passed / judged if judged >= RATE_FROM else PASS_RATE
    return int((left_to_check(db) if stock is None else stock) * rate / (7 * (2 if cadence.two(db) else 1)))


def search(db: Any, field: str = "", n: int = 3, clock: Clock | None = None, by_itself: bool = False) -> list[Any]:
    """The paid search for new ideas, by the night, a tap or the command line: it asks what every step asks (Stop), and
    its calls are booked as the ideas' money."""
    from . import topic_proposer
    from .run_cost import stage_context
    _may_start(db, "search", clock or before_the_run, by_itself)
    with stage_context("ideas"):
        return topic_proposer.propose(db, n=n, field=field)


def refill(db: Any, clock: Clock) -> None:
    """Under STOCK_LOW ideas left, one search a night for the field with the fewest, if time and money allow. What it
    finds goes through the same checks as the others."""
    from collections import Counter

    from . import ideas
    from .operator_jobs import JobCancelled, Refusal
    if left_to_check(db) >= STOCK_LOW or _tonight(db)["searched"]:
        return
    have = Counter(i.get("field") for i in candidates(db))
    field = min(ideas.FIELDS, key=lambda f: have[f])
    asked = 1
    try:
        found = search(db, field, REFILL, clock, by_itself=True)
    except (JobCancelled, Stop):
        asked = 0
        raise
    except Refusal as e:
        if not e.temporary:
            raise
        found = None
    except Exception as e:  # noqa: BLE001 - no answer: the ideas there are are checked, and it is tried next night
        log.info("No new ideas found tonight: %s: %s", type(e).__name__, e)
        found = None
    finally:
        _tonight(db, searched=asked)
    if found is not None:
        db.set_setting(REFILLED_KEY, json.dumps({"at": datetime.now(UTC).isoformat(), "found": len(found)}))
        log.info("The list of ideas ran low: %d new ones found (%s).", len(found), field)


LOW = "ideas-low"


def warn_low(db: Any, notify: Callable[..., Any]) -> None:
    """One line in Needs you while the stock is for fewer than WEEKS_LOW weeks although the nights look for new ideas;
    it goes when the stock is back."""
    from . import notifications
    weeks = weeks_left(db)
    if weeks >= WEEKS_LOW:
        notifications.resolve(db, LOW)
    elif _kept(db, REFILLED_KEY, {}) and not notifications.has_open(db, LOW):
        n = left_to_check(db)
        notifications.say(notify, f"⚠️ <b>Ideas run low</b>: {n} left to check, enough for about {weeks} "
                          f"week{'s' * (weeks != 1)}. The nightly search finds too few.", group="needs", key=LOW,
                          matter="low",
                          actions=[{"text": "💡 Ideas", "callback_data": "cideas:"}])


# ------------------------------------------------------------------ adding, and Undo
def token(records: list[dict[str, Any]]) -> str:
    """Which ideas a button offered: a tap adds those or nothing."""
    return hashlib.sha256("\n".join(r["slug"] for r in records).encode()).hexdigest()[:10]


def additions(db: Any, now: datetime | None = None) -> list[dict[str, Any]]:
    """The additions that can still be undone, the newest last."""
    at = (now or datetime.now(UTC)).isoformat()
    return [a for a in _kept(db, ADDED_KEY, []) if a["until"] > at]


def _add(db: Any, records: list[dict[str, Any]], by: str, until: datetime, allow: tuple[str, ...] = ()
         ) -> tuple[str, list[str]]:
    """(the Undo's token, the ids that joined). What Undo needs is kept first: a stop in the middle leaves a whole
    addition that can be undone, or none."""
    from .topic_proposer import add_many
    name = token(records)
    entry = {"token": name, "until": until.isoformat(), "by": by, "records": {r["slug"]: r for r in records}}

    def remember(all_: list[dict[str, Any]]) -> None:
        now = datetime.now(UTC).isoformat()
        all_[:] = [a for a in all_ if a["until"] > now and a["token"] != name] + [entry]
    _change(db, ADDED_KEY, [], remember)
    how = "added by itself" if by == "auto" else "added in Telegram"
    checks = f"passed every check but one you decided ({', '.join(allow)})" if allow else "passed every check"
    return name, add_many(db, [r["slug"] for r in records], f"{checks}, {how}", allow)


def add_ready(db: Any, offered: str, count: int | None = None) -> list[str] | None:
    """Add all, or the `count` best. `offered`: the token of what the button showed; None when the list is another one
    now (a second tap, or the night's work): nothing was added."""
    from .topic_proposer import BANK
    from .topic_store import transaction
    with transaction(BANK):   # one tap at a time, from the list it reads to the bank it writes
        records = ready(db)[:count]
        if not records or token(records) != offered:
            return None
        return _add(db, records, "you", datetime.now(UTC) + timedelta(minutes=UNDO_MINUTES))[1]


def add_one(db: Any, slug: str) -> bool:
    """One idea you asked for by name, once it passes every criterion now."""
    from .topic_proposer import BANK
    from .topic_store import transaction
    with transaction(BANK):
        records = [r for r in ready(db, with_left_out=True) if r["slug"] == slug]
        return bool(records and _add(db, records, "you", datetime.now(UTC) + timedelta(minutes=UNDO_MINUTES))[1])


def add_decided(db: Any, slug: str, asked: str) -> str:
    """Your word on a Decide card: "" when the idea joined, else why it did not. `asked`: the question_mark of what the
    card named. Your answer holds for that alone; pictures, facts and repeats are asked as for any idea."""
    from .topic_proposer import BANK
    from .topic_store import transaction
    with transaction(BANK):
        record = undecided(db).get(slug)
        if record is None:
            return "it no longer waits for your word"
        if asked != question_mark(record):
            return "its card is older than its open question; look at it again"
        allow = tuple(open_questions(record))
        if why := gate(db, record, allow):
            return why
        _add(db, [record], "you", datetime.now(UTC) + timedelta(minutes=UNDO_MINUTES), allow)
        return ""


def undo(db: Any, name: str, now: datetime | None = None) -> tuple[int, int] | None:
    """(how many ideas went back to wait, how many stay in the queue because they were touched); None: too late."""
    from .topic_proposer import take_back
    entry = next((a for a in additions(db, now) if a["token"] == name), None)
    if entry is None:
        return None
    # what you took back is yours to add again, never the bot's (fill)
    back = take_back(db, {slug: {**r, "undone": True} for slug, r in entry["records"].items()})
    _change(db, ADDED_KEY, [], lambda all_: all_.__setitem__(slice(None), [a for a in all_ if a["token"] != name]))
    return len(back), len(entry["records"]) - len(back)


# ------------------------------------------------------------------ Keep the queue full
def auto(db: Any) -> bool:
    return _kept(db, AUTO_KEY, {}).get("on") is True


def set_auto(db: Any, on: bool) -> None:
    _change(db, AUTO_KEY, {}, lambda state: state.__setitem__("on", on))


def wanted_ready(db: Any) -> int:
    from . import cadence
    return AUTO_UNDER_TWO if cadence.two(db) else AUTO_UNDER


def fill(db: Any, notify: Callable[..., Any], now: datetime | None = None) -> list[str]:
    """Keep the queue full, when you turned it on: adds the best proven ideas while too few topics are ready, at most
    AUTO_A_DAY a day, with one line in What happened. The day's count is written before the ideas join, so a stop in the
    middle never lets more in."""
    import html

    from . import cadence, notifications
    from .local_time import zone
    from .topic_proposer import BANK
    from .topic_store import transaction
    if not auto(db):
        return []
    now = now or datetime.now(UTC)
    day = now.astimezone(zone()).date().isoformat()
    with transaction(BANK):
        state = _kept(db, AUTO_KEY, {})
        left = AUTO_A_DAY - (state.get("n", 0) if state.get("day") == day else 0)
        short = wanted_ready(db) - cadence.ready_topics(db)[0]
        records = [r for r in ready(db) if not r.get("undone")][:max(0, min(left, short))]
        if not records:
            return []

        def take(state: dict[str, Any]) -> bool:
            if state.get("on") is not True:   # turned off while it counted
                return False
            state.update(day=day, n=(state.get("n", 0) if state.get("day") == day else 0) + len(records))
            return True
        if not _change(db, AUTO_KEY, {}, take):
            return []
        name, joined = _add(db, records, "auto", now + timedelta(hours=AUTO_UNDO_HOURS))
    titles = [r["title"] for r in records if r["slug"] in joined]
    if titles:
        notifications.say(notify, f"💡 <b>Added {len(titles)} topic{'s' * (len(titles) != 1)}</b>: "
                          + html.escape(", ".join(titles)), group="info", key=f"ideas-added:{name}",
                          actions=[{"text": "↩️ Undo", "callback_data": f"v2.ideaundo:{name}"}])
    return joined


# ------------------------------------------------------------------ money
def cost_line(db: Any) -> str:
    """What a proven idea cost and what this month's came to, from the bot's own records; before the first, the
    estimate."""
    from .ideas import OFF, price, switched_off
    if switched_off():
        return OFF
    used = spent(db)
    proven = (_kept(db, COST_KEY, {}).get(datetime.now(UTC).strftime("%Y-%m")) or {}).get("proven")
    each = f"${used / proven:.2f}" if proven and used else price()
    return f"{each} per proven idea · ${used:.2f} of ${limit_usd(db)} this month"
