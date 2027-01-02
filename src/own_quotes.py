"""
src/own_quotes.py
=================
Each claim against its own quotes (rc103, check D): the facts of a new fact sheet before the writer sees them, and the
sentences of a finished script before they are voiced.

The fact checks that were there ask whether a claim traces to the sheet and whether a quote states it. Neither asked
whether the quote is about the same thing, measures the same thing and is as sure (a sentence of
UNESCO's on a living city was told of the ruin beside it, "suggests" became "demonstrates"). A model that did not write
the claim compares them; code then holds a new wording to the quotes' own words (src/claim_words.py), and the wording is
judged again as a claim of its own before it is used. A claim ends as one of RESULTS, and what cannot be judged keeps
its words and is said to be not checked.

Quotes are web text: fenced, escaped, and never instructions (src/prompt_fence.py).
"""
from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel

from . import claim_words, prompt_fence
from .check_call import NotChecked, Purse, ask, by_place, complete
from .llm import task as llm_task
from .operator_jobs import JobCancelled
from .topic_updates import traps_check

log = logging.getLogger(__name__)

FITS, REWORDED, DROPPED, NOT_CHECKED = "fits", "reworded", "dropped", "not_checked"
RESULTS = (FITS, REWORDED, DROPPED, NOT_CHECKED)
ROUNDS = 3                 # the claim, its new wording, and one more try
MOST_QUOTES = 90           # shown with one question: the claims' own first
AT_ONCE = 30               # claims in one question
FAULTS = Literal["none", "subject", "place", "number", "measure", "date", "certainty", "whose_view", "cause", "scope",
                 "not_in_quotes"]
UNSURE_FAULTS = ("certainty", "whose_view")   # the claim is told with its doubt from then on


class Change(BaseModel):
    find: str                  # exact words of the claim
    put: str = ""              # what stands there instead; "" takes them out


class Judged(BaseModel):
    id: str                    # the claim's number
    quote_ids: list[int] = []  # the quotes that carry it
    passage: str = ""          # the words of one of them that decide
    verdict: Literal["fits", "reword", "drop", "no_claim"]
    fault: FAULTS = "none"
    detail: str = ""           # words of the claim that nothing on the sheet gives
    changes: list[Change] = []     # the smallest replacements that put it right
    wording: str = ""          # the whole claim anew, only where `changes` cannot say it
    changes_meaning: bool = True   # an ordinary reader would believe something else after it
    why: str = ""              # one short sentence; "" when it fits


class Judgement(BaseModel):
    claims: list[Judged]


SYSTEM = """You compare the claims of a history channel with the quotes they rest on. Another model wrote the claims. \
The quotes are the only evidence: what you know yourself counts for nothing, neither for a claim nor \
against it.

Most claims are right. A fault is only what a careful editor would print a correction for: a reader would come away \
believing something that the quotes do not say. Anything less fits, and a claim that fits is not touched.

For each claim find the quote words that carry it, read that sentence to its end, and compare:
1. subject, place: WHO or WHAT the quote's own sentence is about. A sentence on a nearby town, the region, another \
building, a copy, a modern replica or a tested sample says nothing about the subject itself. Settle what "the city", \
"it" or "the buildings" stand for before you go on; a quote that is cut off, or given in another language, takes its \
subject from the fuller quote of the same page.
2. number, measure, date: the same value and unit, and the same thing measured: length or width, inside or outside, a \
part or the whole, each or all together, a limit ("at least", "up to") or a value, a range or one end of it. A date \
belongs to the same event: begun or finished, made or found, reigned or built, from or until.
3. certainty: a doubt that the quote has and the claim has lost altogether: "likely", "possibly", "may have", \
"suggests", "believed", "perhaps". Two degrees of doubt are one and the same: "possibly" for "likely", "may date back \
to" for "probably around". So are "could throw" and "threw" for what a thing was able to do, and a test or a \
measurement that "indicated", "showed", "found", "determined" or "established" its result.
4. whose_view: one author's reading, a legend, a tradition or "attributed to" that has become a plain fact.
5. cause: "contributed to", "one of several", "followed by" and "after" are not "caused". A purpose nobody stated is \
no purpose; what a thing was used for it was also built for.
6. scope: some, many or all; one place or everywhere; in turn or together; what two true halves say once joined.
7. not_in_quotes: a detail that is nowhere on the sheet. Look for it in ALL the quotes and the other facts, not only \
in those the claim rests on: a material, a place, a maker, a size that any of them gives is no fault, nor is what \
belongs to the subject itself. Put a detail you find nowhere into `detail`, in the claim's own words. If it is a \
number, a date, a cause, a person or a superlative, it is a fault. If it is plain description, the claim fits, with \
`detail` filled in.
When quotes differ in how sure they are, the claim may follow the better source; when they give different facts, it \
must say so or leave the point open.

verdict:
- fits: the quotes say it, or the claim says less. Synonyms, a right conversion of units, rounding, a left-out \
detail, a lively tone and colour are no faults.
- reword: a fault that a few words put right. changes: the smallest replacements that do it. find: exact words of the \
claim, as few as possible, copied letter by letter; put: what stands there instead, "" to take them out. Everything \
else of the claim stays as it is: never smooth, shorten or restyle it. The result must read as one good sentence, \
keep the quote's own doubt, limit or author, and bring in no new name, number, cause or detail and no surer word.
- drop: its main point is not in the quotes, and what would be left is not worth telling.
- no_claim: a question, an invitation or a phrase that states nothing about the subject.
changes_meaning: false when an ordinary reader would believe the same before and after; the claim then keeps its \
words.
passage: the exact quote words that decide, copied, at most 40. quote_ids: every quote the claim needs. why: one \
short sentence that names the fault. The claims are numbered: give exactly one verdict for every number, in their \
order, also for those that fit. id: the claim's number and nothing else."""


@dataclass
class Claim:
    """One claim and what it rests on. `quotes`: [{"url", "quote"}]. `where`: "fact", or the surface a sentence is
    on. `shown`: words that belong to it on the screen (a slide's heading), for reading it only."""
    id: str
    text: str
    quotes: list[dict[str, Any]]
    where: str = "fact"
    topic: str = ""
    shown: str = ""
    near: list[str] = field(default_factory=list)   # the quotes code compares a sentence with first (its facts')
    context: list[dict[str, Any]] = field(default_factory=list)    # the sheet's other quotes: they may give a detail
    told: list[str] = field(default_factory=list)   # the sheet's facts, for the same
    traps: list[str] = field(default_factory=list)  # what is never said of the topic (topic_updates.traps_check)


@dataclass
class Result:
    result: str
    text: str                  # the claim as it may be told; as it was when dropped or not checked
    fault: str = "none"
    passage: str = ""
    url: str = ""
    why: str = ""
    said: str = ""             # the claim before
    seen: bool = False         # a fault was found, and no second look settled it (NOT_CHECKED)
    detail: str = ""           # plain words of it that nothing on the sheet gives: for the second source
    notes: list[str] = field(default_factory=list)

    @property
    def doubtful(self) -> bool:
        return self.fault in UNSURE_FAULTS


@dataclass
class _Open:
    claim: Claim
    text: str                  # what is asked about now: the claim, or its new wording
    note: str = ""             # what was wrong with the last answer
    first: Judged | None = None    # the answer that found the fault
    drops: int = 0
    faulted: bool = False      # a reword stands: from then on the old words are never cleared
    missing_citation: bool = False


def _flat(text: Any) -> str:
    """On one line: a line of a quote's own could pass for the next quote ("Q5: [site] ...")."""
    return " ".join(str(text or "").split())


def _pool(claims: Sequence[_Open]) -> tuple[list[dict[str, Any]], dict[tuple[str, str], int]]:
    """Every quote once, numbered from 1."""
    quotes: list[dict[str, Any]] = []
    at: dict[tuple[str, str], int] = {}
    own, beside = [q for c in claims for q in c.claim.quotes], [q for c in claims for q in c.claim.context]
    for q in [*own, *beside]:
        if len(quotes) < MOST_QUOTES:
            key = (str(q.get("url") or ""), str(q.get("quote") or ""))
            if key[1] and key not in at:
                quotes.append(q)
                at[key] = len(quotes)
    return quotes, at


def _prompt(claims: Sequence[_Open], quotes: list[dict[str, Any]], at: dict[tuple[str, str], int], mark: str) -> str:
    lines = []
    everything = [str(q["quote"]) for q in quotes]
    for number, c in enumerate(claims, 1):
        own = [at[k] for q in c.claim.quotes if (k := (str(q.get("url") or ""), str(q.get("quote") or ""))) in at]
        rests = ("any of the quotes" if len(own) == len(quotes) and not c.missing_citation
                 else ", ".join(f"Q{n}" for n in own))
        used = c.claim.near or ([str(quotes[n - 1]["quote"]) for n in own] if c.claim.where == "fact" else [])
        hints = [c.note] if c.note else claim_words.look_at(c.text, used, everything) if used else []
        lines.append(f"{number} [{c.claim.where}; rests on {rests}]: {_flat(c.text)}"
                     + (f"\n   (on the screen with it: {_flat(c.claim.shown)})" if c.claim.shown else "")
                     + (f"\n   look at: {'; '.join(hints)}" if hints else ""))
    listing = "\n".join(f"Q{n}: [{urlparse(str(q.get('url') or '')).hostname or 'source'}] {_flat(q['quote'])[:700]}"
                        for n, q in enumerate(quotes, 1))
    topic = next((c.claim.topic for c in claims if c.claim.topic), "")
    asked = {c.claim.text for c in claims if c.claim.where == "fact"}
    told = [_flat(t) for t in dict.fromkeys(t for c in claims for t in c.claim.told) if t not in asked][:MOST_QUOTES]
    retry = ""
    if any(c.missing_citation for c in claims):
        retry = ("The previous answer lacked usable citations. Recheck the listed claims independently. "
                 "For each supported verdict give quote_ids as a list of integers from this question "
                 "(Q3 means [3]), and copy the deciding words from that quote into passage. "
                 "Do not guess, cite unrelated quotes or reuse numbers from a previous question.\n\n")
    return prompt_fence.fence_note(mark) + "\n\n" + retry + "\n\n".join((
        prompt_fence.fence("subject", topic, mark), prompt_fence.fence("quotes", listing, mark),
        prompt_fence.fence("other_facts_of_the_sheet", "\n".join(told) or "none", mark),
        prompt_fence.fence("claims", "\n".join(lines), mark))) + traps_check(
        {"traps": next((c.claim.traps for c in claims if c.claim.traps), [])}, "drop, with the fault \"scope\"") + (
        f"\n\nThere are {len(claims)} claims: answer with {len(claims)} verdicts, numbered 1 to {len(claims)}.")


def _judge(claims: Sequence[_Open], purse: Purse, wrote: Sequence[str]
           ) -> dict[str, tuple[Judged, list[dict[str, Any]]]]:
    """{claim id: (its verdict, the quotes it names)} for every claim that got a usable one."""
    found = complete(claims, lambda some: _asked(some, purse, wrote), purse, "Own quotes")
    return {claims[n].claim.id: answer for n, answer in found.items()}


def _asked(claims: Sequence[_Open], purse: Purse, wrote: Sequence[str]
           ) -> dict[int, tuple[Judged, list[dict[str, Any]]]]:
    quotes, at = _pool(claims)
    mark = prompt_fence.new_token()
    reply = ask(SYSTEM, _prompt(claims, quotes, at, mark), Judgement, purse=purse, wrote=wrote,
                what="the comparison with the quotes")
    try:
        prompt_fence.check_reply(reply, mark)
    except prompt_fence.FenceEchoed as e:
        raise NotChecked("the comparison with the quotes: a quote steered the answer, so it is not used") from e
    out = {}
    for n, j in by_place(reply.claims, len(claims)).items():
        named = _named(j, claims[n].claim, quotes)
        if j.verdict == "reword" and not named:
            if j.fault == "not_in_quotes":     # there is none to name: its new wording is judged as every other
                out[n] = (j, named)
                continue
            if j.changes_meaning:
                claims[n].first, claims[n].faulted = claims[n].first or j, True   # asked again, and named anyhow
        if j.verdict in ("fits", "reword") and not named:
            claims[n].missing_citation = True
            log.info("Own quotes: the verdict on %s names no quote of its own (%s).", claims[n].claim.id, j.quote_ids)
            continue
        claims[n].missing_citation = False
        out[n] = (j, named)
    log.info("Own quotes: %d claims asked, %d rows, %d usable.", len(claims), len(reply.claims), len(out))
    return out


def _named(j: Judged, claim: Claim, quotes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The quotes of the claim's sheet that a verdict rests on: by their numbers, the claim's own first, else the one
    that has the words it copied."""
    def key(q: dict[str, Any]) -> tuple[str, str]:
        return str(q.get("url") or ""), str(q.get("quote") or "")
    own, sheet = {key(q) for q in claim.quotes}, {key(q) for q in [*claim.quotes, *claim.context]}
    named = [quotes[n - 1] for n in dict.fromkeys(j.quote_ids)
             if 1 <= n <= len(quotes) and key(quotes[n - 1]) in sheet]
    return sorted(named, key=lambda q: key(q) not in own) or [
        q for q in [*claim.quotes, *claim.context] if claim_words.holds(str(q.get("quote") or ""), j.passage)][:2]


def _anew(text: str, j: Judged) -> str:
    """The claim with an answer's changes made and every other letter as it was; its whole new wording where the words
    to change are not in the claim."""
    out = text
    for c in j.changes:
        if not c.find.strip() or c.find not in out:
            return " ".join(j.wording.split())
        out = out.replace(c.find, c.put, 1)
    if out == text:
        return " ".join(j.wording.split())
    out = re.sub(r"\s+([,.;:!?])", r"\1", re.sub(r",\s*([.,;])", r"\1", " ".join(out.split()))).strip(" ,")
    return out[:1].upper() + out[1:] if text[:1].isupper() else out


def _short(text: str, limit: int = 300) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "\u2026"


def _refused(before: str, wording: str, named: list[dict[str, Any]], claim: Claim, room: int) -> list[str]:
    """Why a new wording is not used, by code alone: what it says that neither the claim said nor the sheet's quotes."""
    sheet = [str(q.get("quote") or "") for q in [*claim.quotes, *claim.context]]
    was = claim_words.adds(before, sheet, claim.topic)
    out = [x for x in claim_words.adds(wording, sheet, f"{claim.topic} {before}") if x not in was]
    if lost := claim_words.lost_doubt(wording, [str(q["quote"]) for q in named]):
        out.append(f"the quotes say \u201c{lost[0]}\u201d; the wording is sure")
    if len(wording.split()) > len(before.split()) + room:
        out.append("it is much longer than the claim")
    return out


@llm_task("own_quotes")
def settle(claims: Sequence[Claim], purse: Purse, wrote: Sequence[str], room: int = 14,
           done: dict[str, Result] | None = None) -> dict[str, Result]:
    """The result of every claim. A new wording counts only once it was judged itself and fits; one that never does is
    dropped. `room`: how many words longer a wording may be. A question that gets no answer leaves its claims, and what
    was not settled yet, NOT_CHECKED with their old words. `done`: filled as they are settled, and also when a cancel
    ends the work (JobCancelled), with the faults found until then."""
    done = {} if done is None else done
    todo = []
    for c in claims:
        if any(str(q.get("quote") or "").strip() for q in c.quotes):
            todo.append(_Open(c, c.text))
        else:
            done[c.id] = Result(NOT_CHECKED, c.text, why="it has no quote", said=c.text)
    for _ in range(ROUNDS):
        later: list[_Open] = []
        for at in range(0, len(todo), AT_ONCE):
            part = todo[at:at + AT_ONCE]
            try:
                found = _judge(part, purse, wrote)
            except NotChecked as e:
                log.warning("Own quotes: %d claims not checked (%s).", len(part), e)
                for o in part:   # a fault already seen is said, though nothing was settled
                    done[o.claim.id] = _unsettled(o, str(e))
                continue
            except JobCancelled:
                for o in [*later, *todo[at:]]:
                    done[o.claim.id] = _unsettled(o, "the check was cancelled")
                raise
            for o in part:
                if o.claim.id not in found:
                    done[o.claim.id] = _unsettled(o, "it got no usable verdict, asked twice")
                    continue
                result = _step(o, *found[o.claim.id], room)
                if result is None:
                    later.append(o)
                else:
                    done[o.claim.id] = result
        todo = later
        if not todo:
            break
    for o in todo:
        said = o.claim.text
        first = o.first or Judged(id="", verdict="drop")
        done[o.claim.id] = Result(DROPPED, said, first.fault, _short(first.passage), why=_short(first.why), said=said,
                                  notes=[o.note] if o.note else [])
    return done


def _unsettled(o: _Open, why: str) -> Result:
    """A claim that got no answer, with the fault an earlier look found in it."""
    if o.first is None:
        return Result(NOT_CHECKED, o.claim.text, why=why, said=o.claim.text)
    return Result(NOT_CHECKED, o.claim.text, o.first.fault, _short(o.first.passage), why=_short(o.first.why),
                  said=o.claim.text, seen=True)


def _same(judged: Judged, said: str, wording: str, quotes: list[str]) -> bool:
    """Whether a new wording changes nothing for an ordinary reader, so that the claim keeps its own. Never when the
    claim lost a doubt its quotes have, whatever the answer says of it."""
    if claim_words.lost_doubt(said, [judged.passage]) or claim_words.lost_doubt(said, quotes):
        return False
    return (not judged.changes_meaning or claim_words.same_finding(said, wording)
            or judged.fault in UNSURE_FAULTS and claim_words.same_doubt(said, wording))


def _plain_detail(judged: Judged, claim: Claim, wording: str) -> str | None:
    """The words that make a claim faulty only because no quote gives them, when they are plain description: "" when
    the sheet gives them after all. None for a strong detail (a number, a date, a cause, a person, a superlative) and
    for every other fault."""
    if judged.fault != "not_in_quotes":
        return None
    detail = judged.detail if judged.detail and judged.detail in claim.text else claim_words.taken_out(
        claim.text, wording)
    if not detail or claim_words.strong_detail(detail, claim.text):
        return None
    sheet = " ".join([*(str(q.get("quote") or "") for q in [*claim.quotes, *claim.context]),
                      *(t for t in claim.told if t != claim.text), claim.topic])
    return "" if claim_words.all_in(detail, sheet) else detail


def _step(o: _Open, judged: Judged, named: list[dict[str, Any]], room: int) -> Result | None:
    """What one answer makes of a claim: its result, or None when it is asked again (`o` then holds what is asked)."""
    faulted = o.faulted
    result = _verdict(o, judged, named, room)
    o.faulted = faulted or judged.verdict == "reword" or o.drops > 1
    if result is not None and result.result == FITS and faulted:
        # a fault was found and nothing put it right: the old words are not cleared by a refused or empty wording
        return _unsettled(o, "a later look did not settle it")
    return result


def _verdict(o: _Open, judged: Judged, named: list[dict[str, Any]], room: int) -> Result | None:
    said = o.claim.text
    url = str(named[0].get("url") or "") if named else ""
    if judged.verdict == "no_claim" or (judged.verdict == "fits" and o.text == said):
        detail = judged.detail if judged.verdict == "fits" and judged.detail in said else ""
        return Result(FITS, said, passage=_short(judged.passage), url=url, said=said, detail=_short(detail, 120))
    if judged.verdict == "fits":
        first = o.first or judged
        return Result(REWORDED, o.text, first.fault, _short(first.passage or judged.passage), url, _short(first.why),
                      said)
    if o.first is None:
        o.first = judged
    if judged.verdict == "drop":
        o.drops += 1
        if o.drops > 1 or o.text != said:
            return Result(DROPPED, said, o.first.fault, _short(o.first.passage), url, _short(o.first.why), said)
        o.note = (f"a first look would drop it ({_short(judged.why, 160)}); say so again, or give the smaller claim "
                  "the quotes carry")
        return None
    wording = _anew(o.text, judged)
    if o.text == said and wording and _same(judged, said, wording, [str(q["quote"]) for q in named]):
        return Result(FITS, said, passage=_short(judged.passage), url=url, said=said)
    if o.text == said and (detail := _plain_detail(judged, o.claim, wording)) is not None:
        return Result(FITS, said, passage=_short(judged.passage), url=url, said=said, detail=_short(detail, 120))
    if not wording or wording == o.text:
        o.note = "a first look found a fault but gave no new wording: " + _short(judged.why, 160)
        return None
    why = _refused(said, wording, named, o.claim, room)
    if why:
        o.note = (f"a new wording was refused (\u201c{_short(wording, 200)}\u201d): {'; '.join(why[:3])}. "
                  f"The fault was: {_short(o.first.why, 160)}")
        return None
    o.text, o.note = wording, ""
    return None
