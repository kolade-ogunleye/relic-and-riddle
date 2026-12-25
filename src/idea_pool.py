"""Proves ideas before they are offered, and adds the proven ones in one go (rc93; the operator, 25 December 2026: "I
want to be able to add mass topic ideas to the queue that have passed all required criteria").

An idea goes through four steps, each kept as it ends, so a restart goes on where it stopped and pays for nothing twice:

  look      its question, answer, facts and pages (topic_proposer.look_up)
  facts     its fact sheet, built as a topic's is (fact_sheet.build): at least 6 facts from at least 2 sites the bot
            opened itself. Wikipedia may be one of them, never the only one
  check     another model than the writer's holds every fact against its quotes, and the answer, the question and newer
            research; what it can correct is corrected and checked once more, a second fault drops the idea
  pictures  at least 9 usable ones by the video's own gate (topic_intake.pictures)

What passed waits among the pending ideas with its "stage": "ready"; "decide" when it is sensitive or a doubt stayed;
"short" with 4 or 5 facts, for the 25 to 30 s Reels that do not exist yet (never in Add all, never added by itself). An
idea with too few pictures is set aside and looked at again after AGAIN_DAYS, or when a picture source is new.
`why_not` asks every criterion again each time an idea is offered or added, so no stored word lets one in. Nothing here
starts a run, approves or publishes: a finished video needs your approval as before."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel

from . import config

log = logging.getLogger(__name__)

PROVING_KEY = "ideas_proving"   # {slug: {"idea", "step", "record", "fixed", "tries"}}
ADDED_KEY = "ideas_added"       # the additions that can still be undone: [{"token", "until", "by", "records"}]
AUTO_KEY = "ideas_auto"         # {"on", "day", "n"}: Keep the queue full, and how many it added on that day
COST_KEY = "ideas_cost"         # {"2026-12": {"usd", "looked", "judged", "proven", "passed"}}
REFILLED_KEY = "ideas_refilled"   # {"at", "found"}: the last night's search for new ideas
PAUSED_KEY = "ideas_paused"     # why the last night proved no more ideas, for the page ("": it went on)

SITES = 2              # as many sites as the facts must come from, Wikipedia being one at most
SHORT_FACTS = 4        # from here to fact_sheet.MIN_VERIFIED_FACTS - 1 an idea waits for the short Reel
AGAIN_DAYS = 90        # an idea with too few pictures rests this long
STOCK_LOW = 60         # under this many ideas left to check, each night looks for new ones too
REFILL = 6             # as many as one search keeps, of the field with the fewest left
WEEKS_LOW = 4          # a stock for fewer weeks than this, although it refills, is said in Needs you
PASS_RATE, RATE_FROM = 0.25, 20   # ideas that pass, until so many of the bot's own were judged (29 of a list of 120)
POOL_FULL = 30         # the night proves no more while this many wait to be added
NIGHT_IDEAS = 6        # and at most this many a night
TRIES = 3              # an idea whose step fails for a reason of its own this often is dropped
AUTO_A_DAY = 10
AUTO_UNDER, AUTO_UNDER_TWO = 14, 30   # ready topics under which Keep the queue full adds, at one and at two Reels a day
UNDO_MINUTES, AUTO_UNDO_HOURS = 10, 24
STEP_SECONDS = 15 * 60   # a look-up, a sheet or a check starts only if this fits before the daily run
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


def why_not(db: Any, record: dict[str, Any], others: list[str] | None = None) -> str:
    """The first criterion an idea does not meet now, in plain words; "" when it may be added without another look.
    `others`: the titles it must not repeat (taken_titles), when already read."""
    from . import topic_intake
    from .topic_policy import hook_hedge_problems, hook_passes
    from .topic_proposer import bank_topic, near_duplicate
    if record.get("doubt"):
        return str(record["doubt"])
    if record.get("sensitivity"):
        return "sensitive: " + ", ".join(record["sensitivity"])
    if why := title_problem(record["title"]):
        return why
    if not hook_passes(record["hook"]) or "?" not in record["hook"] or hook_hedge_problems(record):
        return "its opening question does not pass the opening rule"
    if not str(record.get("answer") or "").strip():
        return "its facts do not answer its opening question"
    if dup := near_duplicate(record["title"], taken_titles(db) if others is None else others):
        return f"it repeats {dup}"
    topic, proof = bank_topic(record), record.get("proof") or {}
    sheet = topic_intake.sheet_on_file(topic)
    if why := facts_problem(sheet, tuple(proof.get("weak") or ())):
        return why
    if not proof.get("by"):
        return "no second model checked it"
    if proof.get("saw") != _digest(sheet or {}, record):
        return "its facts changed since the second check"
    seen = topic_intake.pictures(record["slug"])
    if not seen.ready or seen.pending:
        return seen.why[:1].lower() + seen.why[1:] or "its pictures are not all checked"
    return ""


def taken_titles(db: Any) -> list[str]:
    """What an idea must not repeat: the bank (queued, made, published, rejected), what you turned down, and what was
    dropped from the catalogue."""
    from . import ideas
    return ([t["title"] for t in ideas.bank_topics()] + list(ideas.decided(db))
            + [i["title"] for i in ideas.catalogue() if i["state"] == "dropped"])


def passing(db: Any) -> list[dict[str, Any]]:
    """The ideas that pass every criterion now, those you left out of Add all too."""
    from .topic_proposer import pending
    others = taken_titles(db)
    return [r for r in pending(db).values() if r.get("stage") == "ready" and not why_not(db, r, others)]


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
otherwise empty.
- answers: true only if the facts together answer the opening question. answer_correction and question_correction: \
better words from the facts alone, else empty. A question has at most {config.HOOK_MAX_WORDS} words and implies \
nothing false.
- contradicted: newer research that speaks against a fact or the answer, with its address; else empty.
- weak_sites: hosts among the quotes that are no serious source (a shop, a personal page, a content farm, a travel \
seller, a forum).
- title_fits: whether the title fits a public heading: true, plain, no sensation, no slur.
- sensitivity: deaths, human remains, war, living religious practice, animal harm, when the story is about one; \
else empty.
- doubt: a real doubt about the subject that neither the quotes nor the search settle; else empty. Never use it for \
a fault you can name in another field."""


def second_model() -> str:
    """The model of the second check: never one that may have written what it checks."""
    from . import free_llm
    from .llm import second_check_pool
    if free_llm.enabled():
        model = config.FREE_CHECKER_MODEL
        if model and model not in (config.FREE_WRITER_MODEL, config.GEMINI_MODEL):
            return model
    else:
        writers = [config.CLAUDE_MODEL, *config.CLAUDE_FALLBACK_MODELS]
        if models := second_check_pool(config.SECOND_CHECK_MODELS, {"llm_models": {"writer": writers}}):
            return models[0]
    raise NoSecondModel("no second model is set up for the check")


def _ask_second(record: dict[str, Any], sheet: dict[str, Any], news: str | None) -> tuple[IdeaVerdict, str, str]:
    """(the verdict, what the search for newer research found, the model). `news`: that search's text, when made."""
    from . import free_llm, gemini, prompt_fence
    from .llm import research, structured_call
    from .topic_proposer import _billed
    model, free = second_model(), free_llm.enabled()
    facts = "\n".join(f"{f['id']}: {_said(f)}\n" + "\n".join(
        f"  [{e['url']}] {e['quote'][:600]}" for e in f["evidence"]) for f in sheet["facts"])
    told = f"Title: {record['title']}\nOpening question: {record['hook']}\nAnswer: {record.get('answer') or ''}"
    if news is None:
        ask = (f"{told}\nFacts:\n" + "\n".join(f"- {_said(f)}" for f in sheet["facts"])
               + "\nSearch for research or corrections of the last ten years that speak against any of these, and for "
                 "what experts dispute. Give each with its page; say so when you find none.")
        system = "You look for newer research against claims about history. Report only what the pages say."
        news = (_billed(lambda: gemini.research(system, ask, model=model), model) if free else
                research(system, ask, web_search_uses=5, effort="medium", models=[model]))[0]
    mark = prompt_fence.new_token()
    prompt = prompt_fence.fence_note(mark) + "\n\n" + "\n\n".join((
        prompt_fence.fence("idea", told, mark), prompt_fence.fence("facts_and_their_quotes", facts, mark),
        prompt_fence.fence("search_for_newer_research", news, mark))) + "\n\nJudge every fact by its id."
    verdict = (free_llm.structured(CHECK_SYSTEM, prompt, IdeaVerdict, role="checker", thinking="medium") if free else
               structured_call(CHECK_SYSTEM, prompt, IdeaVerdict, effort="medium", models=[model]))
    prompt_fence.check_reply(verdict, mark)
    return verdict, news, model


def _faults(record: dict[str, Any], sheet: dict[str, Any], v: IdeaVerdict) -> list[str]:
    """What the second check found wrong, in plain words."""
    from .topic_policy import hook_passes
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
    if not hook_passes(record["hook"]):
        out.append("its opening question does not pass the opening rule")
    return out


def _corrected(record: dict[str, Any], sheet: dict[str, Any], v: IdeaVerdict) -> None:
    """The sheet and the record with the checker's corrections: a fact it mended from its own quotes is told so, with
    no number the quotes lack; any other faulty one goes, and with it every card made from it."""
    from . import fact_sheet
    from .topic_policy import hook_passes
    seen, facts, changed = {f.id: f for f in v.facts}, [], set()
    for f in sheet["facts"]:
        found = seen.get(f["id"])
        if found and found.in_source and not found.too_certain:
            facts.append(f)
            continue
        changed.add(f["id"])
        words = " ".join((found.correction if found else "").split())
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


# ------------------------------------------------------------------ the steps
class Later(Exception):
    """This step cannot be made now, and nothing is wrong with the idea."""


class TooFewPictures(Exception):
    """Everything else holds: the idea is set aside, not dropped."""


def _sources() -> list[str]:
    """The picture sources connected now: a new one is a reason to look again."""
    from .museum_sources import SOURCES
    return ["commons", *sorted(SOURCES)]


def resting(work: dict[str, Any], now: datetime | None = None) -> bool:
    """Whether an idea set aside for its pictures still rests."""
    aside = work.get("aside")
    return bool(aside) and set(_sources()) <= set(aside["sources"]) and (
        (now or datetime.now(UTC)) - datetime.fromisoformat(aside["at"]) < timedelta(days=AGAIN_DAYS))


def _look(db: Any, work: dict[str, Any]) -> str:
    from . import topic_proposer
    idea = work["idea"]
    if dup := topic_proposer.near_duplicate(idea["title"], taken_titles(db)):
        raise topic_proposer.NotProven(f"It repeats {dup}.")
    if why := title_problem(idea["title"]):
        raise topic_proposer.NotProven(why[:1].upper() + why[1:] + ".")
    record = topic_proposer.look_up(idea)
    record["sensitivity"] = list(dict.fromkeys([*idea.get("sensitive", []), *record["sensitivity"]]))
    spec = topic_proposer.photo_spec(record)
    if spec.get("subject_unresolved"):
        raise topic_proposer.NotProven("No exact Wikipedia page names it, so its pictures could not be checked.")
    topic_proposer.keep_spec(record["slug"], spec)
    if idea.get("region"):
        record["region_group"] = idea["region"]
    work["record"] = record | {k: idea[k] for k in ("field", "score") if idea.get(k)}
    return "facts"


def _sheet(topic: dict[str, Any]) -> dict[str, Any]:
    from . import fact_sheet, topic_intake
    sheet = topic_intake.sheet_on_file(topic)
    if not sheet or len(sheet.get("facts") or []) < SHORT_FACTS:
        raise fact_sheet.FactStarvedTopicError("its fact sheet is gone")
    return sheet


def _facts(db: Any, work: dict[str, Any]) -> str:
    from . import fact_sheet, topic_subject
    from .topic_proposer import NotProven, bank_topic
    topic = bank_topic(work["record"])
    if fact_sheet.research_hold():
        raise Later("Wikimedia asked for a pause")
    try:
        saved = fact_sheet.load(topic["id"])
        if not saved or topic_subject.trimmed(saved, topic, SHORT_FACTS) is None:
            fact_sheet.build(topic, least=SHORT_FACTS)
        sheet = _sheet(topic)
    except fact_sheet.OffSubjectSheetError:
        raise NotProven("What was found is not about its subject.") from None
    except fact_sheet.FactStarvedTopicError:
        raise NotProven("Too few facts could be proven from the pages opened.") from None
    if why := facts_problem(sheet, least=SHORT_FACTS):
        raise NotProven(why[:1].upper() + why[1:] + ".")
    return "check"


def _check(db: Any, work: dict[str, Any]) -> str:
    from .topic_proposer import NotProven, bank_topic
    record = work["record"]
    topic = bank_topic(record)
    sheet = _sheet(topic)
    verdict, work["news"], model = _ask_second(record, sheet, work.get("news"))
    faults = _faults(record, sheet, verdict)
    if faults and work.get("fixed"):
        raise NotProven("The second check still found: " + "; ".join(faults)[:180] + ".")
    if faults:
        _corrected(record, sheet, verdict)
        work["fixed"], sheet = True, _sheet(topic)
        if why := facts_problem(sheet, least=SHORT_FACTS):
            raise NotProven("After the second check " + why + ".")
        return "check"
    weak = tuple(sorted({w.lower().removeprefix("www.") for w in verdict.weak_sites}))
    if why := facts_problem(sheet, weak, SHORT_FACTS):
        raise NotProven("After the second check " + why + ".")
    facts, sites = serious_facts(sheet, weak)
    record["sensitivity"] = list(dict.fromkeys([*record["sensitivity"], *verdict.sensitivity]))
    record["key_facts"] = [_said(f) for f in facts][:8]
    if verdict.doubt.strip():
        record["doubt"] = " ".join(verdict.doubt.split())[:200]
    record["proof"] = {"facts": len(facts), "sites": sorted(sites), "weak": list(weak), "by": model,
                       "at": datetime.now(UTC).date().isoformat(), "corrected": bool(work.get("fixed")),
                       "saw": _digest(sheet, record)}
    return "pictures"


def _pictures(db: Any, work: dict[str, Any]) -> str:
    from . import asset_pipeline as ap
    from . import topic_intake
    from .topic_proposer import bank_topic
    record = work["record"]

    def enough() -> bool:
        seen = topic_intake.pictures(record["slug"])
        return seen.ready and not seen.pending
    if not enough():
        seconds = config.PHOTO_POOL_FETCH_PASSES * (ap.FETCH_TIMEOUT + ap.TARGET_POOL * ap.REVIEW_SECONDS_PER_PHOTO)
        if ap.rate_limit_hold() or ap.search_rests():
            raise Later("Wikimedia asked for a pause")
        if work.get("night") and not ap.documentary_step_fits(seconds):
            raise Later("the daily run is near")
        ap.ensure_pool(bank_topic(record), refresh=True)
    if not enough():
        if ap.rate_limit_hold() or ap.search_rests():
            raise Later("Wikimedia asked for a pause")
        seen = topic_intake.pictures(record["slug"])
        if seen.kind in (topic_intake.SHORT, topic_intake.RIGHTS, topic_intake.IDENTITY):   # looked for to the end
            raise TooFewPictures(f"Only {seen.have} usable pictures were found; it needs {seen.need}.")
        raise RuntimeError(seen.why or "its pictures are not all checked")
    record["proof"]["pictures"] = topic_intake.pictures(record["slug"]).have
    return "done"


STEPS = {"look": _look, "facts": _facts, "check": _check, "pictures": _pictures}


def _spent(db: Any, after: int = -1) -> tuple[int, float]:
    with db._conn() as conn:
        last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM llm_usage").fetchone()[0]
        usd = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage WHERE id > ?", (after,)).fetchone()[0]
    return last, float(usd)


def _count(db: Any, usd: float = 0.0, **more: int) -> None:
    """Adds to the month's money and counts: ideas "looked" at, "judged" (to the end), "proven", and "passed" for
    Add all."""
    def change(months: dict[str, Any]) -> None:
        month = months.setdefault(datetime.now(UTC).strftime("%Y-%m"), {"usd": 0.0})
        month["usd"] = round(month["usd"] + usd, 6)
        for name, n in more.items():
            month[name] = month.get(name, 0) + n
    _change(db, COST_KEY, {}, change)


def prove(db: Any, idea: dict[str, Any], night: bool = False) -> tuple[str, str]:
    """Takes one idea as far as it goes now: ("ready", "decide" or "short", ""), ("dropped", why), ("aside", why:
    too few pictures) or ("later", why). A spent
    cap, a cancelled job and a missing second model go on to the caller; the step it stood at is kept."""
    from . import ideas, topic_proposer
    from .commons import RateLimited
    from .credits import PoolBusy
    from .fact_sheet import MIN_VERIFIED_FACTS, ResearchHeld
    from .free_evidence import SearchUnanswered
    from .llm import ProviderUnavailable
    from .operator_jobs import JobCancelled, Refusal, checkpoint
    slug = topic_proposer._slugify(idea["title"])
    work = proving(db).get(slug) or {"idea": idea, "step": "look", "tries": 0}
    work["night"] = night
    work.pop("aside", None)
    if work["step"] == "look":
        _count(db, looked=1)

    def keep() -> None:
        _change(db, PROVING_KEY, {}, lambda all_: all_.__setitem__(slug, work))

    def forget() -> None:
        _change(db, PROVING_KEY, {}, lambda all_: all_.pop(slug, None))
    keep()
    while work["step"] != "done":
        checkpoint()
        last = _spent(db)[0]
        try:
            work["step"] = STEPS[work["step"]](db, work)
            work["tries"] = 0
        except topic_proposer.NotProven as no:
            ideas.decide(db, idea["title"], f"Not proven: {no}")
            topic_proposer.discard(db, slug, idea.get("slug") or slug)
            topic_proposer.keep_spec(slug, None)
            forget()
            _count(db, judged=1)
            log.info("Idea dropped: %s: %s", idea["title"], no)
            return "dropped", str(no)
        except TooFewPictures as few:
            work["aside"] = {"at": datetime.now(UTC).isoformat(), "sources": _sources()}
            _count(db, judged=1)
            log.info("Idea set aside for %d days: %s: %s", AGAIN_DAYS, idea["title"], few)
            return "aside", str(few)
        except (Later, RateLimited, PoolBusy, ResearchHeld, SearchUnanswered, ProviderUnavailable) as e:
            log.info("Idea left for later at its step %r: %s: %s", work["step"], idea["title"], e)
            return "later", str(e) if isinstance(e, Later) else "a service does not answer just now"
        except (JobCancelled, Refusal, NoSecondModel):
            raise
        except Exception as e:  # noqa: BLE001 - one idea's fault never ends the night
            work["tries"] += 1
            log.warning("Idea %s: its step %r failed (%d of %d): %s", idea["title"], work["step"], work["tries"],
                        TRIES, e)
            if work["tries"] >= TRIES:
                ideas.decide(db, idea["title"], f"Not proven: a step failed {TRIES} times")
                topic_proposer.discard(db, slug, idea.get("slug") or slug)
                topic_proposer.keep_spec(slug, None)
                forget()
                return "dropped", "It could not be checked."
            return "later", "a step failed; it is tried again"
        finally:
            _count(db, usd=_spent(db, last)[1])
            if slug in proving(db):
                keep()
    record = work["record"]
    record["stage"] = ("short" if record["proof"]["facts"] < MIN_VERIFIED_FACTS else
                       "decide" if record["sensitivity"] or record.get("doubt") else "ready")
    topic_proposer.file(db, record, idea.get("slug") or record["slug"])
    forget()
    _count(db, proven=1, judged=1, passed=int(record["stage"] == "ready"))
    return record["stage"], ""


def candidates(db: Any) -> list[dict[str, Any]]:
    """What is proven next: what was begun, then what a search or an earlier release left waiting, then the catalogue,
    best first."""
    from . import ideas
    from .topic_proposer import pending
    work = proving(db).values()
    begun = [w["idea"] for w in work if not resting(w)]
    left_waiting = [{"title": r["title"], "slug": slug, "opening": r["hook"], "why": r["why_it_works"],
                     "field": r.get("field") or "", "sensitive": [], "photos": 0,
                     "source": " ".join(s["url"] for s in r["sources"]) or "none yet"}
                    for slug, r in pending(db).items() if not r.get("stage")]
    names = {w["idea"]["title"] for w in work}
    return begun + [i for i in [*left_waiting, *ideas.left(db)] if i["title"] not in names]


def night(db: Any, notify: Callable[..., Any], now: datetime | None = None) -> None:
    """The night's share, after the queue's own pictures and facts: ideas are proven while money, time and Wikimedia
    allow, then Keep the queue full adds from what is ready."""
    try:
        with _WORKING:
            try:
                paused = refill(db) or _prove_some(db, now or datetime.now(UTC))
            except Exception as e:  # noqa: BLE001 - what is ready can still be added
                log.exception("The night's check of ideas failed: %s", e)
                paused = "the check stopped with a fault; it goes on next night"
        db.set_setting(PAUSED_KEY, paused)
        if paused:
            log.info("No more ideas are checked tonight: %s.", paused)
        fill(db, notify, now)
        warn_low(db, notify)
    except Exception as e:  # noqa: BLE001 - it never costs the day
        log.exception("The night's work on ideas failed: %s", e)


# ------------------------------------------------------------------ the stock
def left_to_check(db: Any) -> int:
    """The ideas nobody checked yet that have enough pictures counted, and those a search found."""
    return sum(not i.get("sensitive") for i in candidates(db))


def weeks_left(db: Any) -> int:
    """How many weeks the stock lasts, from the share of ideas that pass and the Reels a day."""
    from . import cadence
    months = _kept(db, COST_KEY, {}).values()
    judged, passed = (sum(m.get(k, 0) for m in months) for k in ("judged", "passed"))
    rate = passed / judged if judged >= RATE_FROM else PASS_RATE
    return int(left_to_check(db) * rate / (7 * (2 if cadence.two(db) else 1)))


def refill(db: Any) -> str:
    """Under STOCK_LOW ideas left, one search a night for the field with the fewest. What it finds goes through the same
    checks as the others. Returns why the night stops ("": it goes on)."""
    from collections import Counter

    from . import ideas
    from . import topic_proposer
    from .llm import ProviderUnavailable
    from .operator_jobs import Refusal
    if left_to_check(db) >= STOCK_LOW or ideas.switched_off():
        return ""
    have = Counter(i.get("field") for i in candidates(db))
    field = min(ideas.FIELDS, key=lambda f: have[f])
    last = _spent(db)[0]
    try:
        found = topic_proposer.propose(db, n=REFILL, field=field)
    except ProviderUnavailable as e:
        log.info("No new ideas looked for tonight: %s", e)
        return ""
    except Refusal as e:
        return "" if e.temporary else str(e).rstrip(".")
    finally:
        _count(db, usd=_spent(db, last)[1])
    db.set_setting(REFILLED_KEY, json.dumps({"at": datetime.now(UTC).isoformat(), "found": len(found)}))
    log.info("The list of ideas ran low: %d new ones found (%s).", len(found), field)
    return ""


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
        notifications.say(notify, f"💡 <b>Ideas run low</b>: {n} left to check, enough for about {weeks} "
                          f"week{'s' * (weeks != 1)}. The nightly search finds too few.", group="needs", key=LOW,
                          actions=[{"text": "💡 Ideas", "callback_data": "cideas:"}])


def _prove_some(db: Any, now: datetime) -> str:
    """Proves up to NIGHT_IDEAS ideas; returns why it stopped before, or ""."""
    from . import asset_pipeline as ap
    from . import cadence
    from .operator_jobs import Refusal
    for idea in candidates(db)[:NIGHT_IDEAS]:
        if len(ready(db, with_left_out=True)) >= POOL_FULL:
            return ""
        if ap.rate_limit_hold() or ap.search_rests():
            return "Wikimedia asked for a pause"
        if not ap.documentary_step_fits(STEP_SECONDS):
            return "the daily run was near"
        dear = cadence._too_dear(db, lambda: False, now)   # the coming episodes come first
        if dear or dear is None:
            return dear or "what an episode costs could not be read"
        try:
            prove(db, idea, night=True)
        except (Refusal, NoSecondModel) as e:   # a cap is spent, or nothing can check: no idea is any different
            return str(e).rstrip(".")
    return ""


# ------------------------------------------------------------------ adding, and Undo
def token(records: list[dict[str, Any]]) -> str:
    """Which ideas a button offered: a tap adds those or nothing."""
    return hashlib.sha256("\n".join(r["slug"] for r in records).encode()).hexdigest()[:10]


def additions(db: Any, now: datetime | None = None) -> list[dict[str, Any]]:
    """The additions that can still be undone, the newest last."""
    at = (now or datetime.now(UTC)).isoformat()
    return [a for a in _kept(db, ADDED_KEY, []) if a["until"] > at]


def _add(db: Any, records: list[dict[str, Any]], by: str, until: datetime) -> tuple[str, list[str]]:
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
    return name, add_many(db, [r["slug"] for r in records], f"passed every check, {how}")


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


def undo(db: Any, name: str, now: datetime | None = None) -> tuple[int, int] | None:
    """(how many ideas went back to wait, how many stay in the queue because they were touched); None: too late."""
    from .topic_proposer import take_back
    entry = next((a for a in additions(db, now) if a["token"] == name), None)
    if entry is None:
        return None
    back = take_back(db, entry["records"])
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
        records = ready(db)[:max(0, min(left, short))]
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
    month = _kept(db, COST_KEY, {}).get(datetime.now(UTC).strftime("%Y-%m")) or {}
    each = f"${month['usd'] / month['proven']:.2f}" if month.get("proven") else price()
    return f"{each} per proven idea · ${month.get('usd', 0):.2f} this month"
