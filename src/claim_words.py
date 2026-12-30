"""
src/claim_words.py
==================
What a wording says more than its quotes, read by code (rc103). No model is asked here and no topic is named.

The source checks (src/own_quotes.py, src/second_source.py) let a model compare a claim with a quote; these rules hold
its answer to the quote's own words. A new wording is refused when it states a number, a name, a superlative, a proof or
a cause that the quotes do not state, or when it is surer than they are. Refusing a good wording costs one more
question; letting a bad one through would put an error on the screen, so every rule here errs towards refusing.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable

from . import sentence_ends
from .narrative_hedges import values


FUNCTION_WORDS = frozenset(
    "a an the of in on at to by for from with and or but nor is are was were be been being am it its it's this "
    "that these those as into onto than then so such has have had do does did he she they we you i him her them "
    "us his hers their theirs our ours your who whom whose which what when where why how there here also very "
    "just s".split())


# irregular past forms folded to their verb, so "built" and "build" are one word to every check (round 3 review 1:
# "Slaves built it" passed against "Slaves did not build it")
_IRREGULAR = {
    "built": "build", "made": "make", "took": "take", "taken": "take", "saw": "see", "seen": "see", "found": "find",
    "laid": "lay", "began": "begin", "begun": "begin", "wrote": "write", "written": "write", "said": "say",
    "stood": "stand", "held": "hold", "brought": "bring", "thought": "think", "rose": "rise", "risen": "rise",
    "fell": "fall", "fallen": "fall", "gave": "give", "given": "give", "knew": "know", "known": "know",
    "led": "lead", "ran": "run", "dug": "dig", "grew": "grow", "grown": "grow", "drew": "draw", "drawn": "draw",
    "came": "come", "went": "go", "gone": "go", "kept": "keep", "left": "leave",
    "lost": "lose", "met": "meet", "paid": "pay", "sent": "send", "spent": "spend", "stole": "steal",
    "stolen": "steal", "struck": "strike", "swept": "sweep", "threw": "throw", "thrown": "throw", "told": "tell",
    "wore": "wear", "worn": "wear", "won": "win", "hid": "hide", "hidden": "hide", "sank": "sink", "sunk": "sink",
    "bore": "bear", "borne": "bear", "carried": "carry", "buried": "bury", "died": "die", "lived": "live"}


def content_stem(w: str) -> str:
    """Fold common verb forms, shared by the fact sheet and the text on cards."""
    w = w.removesuffix("'s")
    if w in _IRREGULAR:
        return _IRREGULAR[w]
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[:-len(suf)]
    return w


_PASSIVE = re.compile(r"(?P<object>[\w' -]+?) (?:was|were) (?P<verb>[a-z]+)"
                      r"(?P<date> in \d{1,4}(?: (?:bce?|ce|ad))?)? by (?P<agent>[\w' -]+)")


def same_assertion(left: str, right: str) -> bool:
    """Conservative proof for a supplied fact. Keep the order of names, prepositions, quantities and units.
    Allow a simple past passive with an explicit agent to match its active form, preserving both roles and the year.
    A less literal paraphrase can still be a fact on the sheet, without attesting to this particular claim."""
    def normalized(s: str) -> str:
        s = " ".join(unicodedata.normalize("NFC", _plain(s)).casefold().split()).removesuffix(".")
        return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", s)

    a, b = normalized(left), normalized(right)
    if not any(w not in FUNCTION_WORDS for w in re.findall(r"[^\W\d_]+", a)):
        return False
    if a == b:
        return True
    for passive, active in ((a, b), (b, a)):
        m = _PASSIVE.fullmatch(passive)
        if not m or not (m["verb"].endswith("ed") or m["verb"] in _IRREGULAR):
            continue
        start, end = m["agent"] + " ", " " + m["object"] + (m["date"] or "")
        verb = active.removeprefix(start).removesuffix(end)
        if (active == start + verb + end and verb.isalpha()
                and (verb == m["verb"] or verb in _IRREGULAR and _IRREGULAR[verb] == _IRREGULAR.get(m["verb"]))):
            return True
    return False


# How sure a sentence is of itself. "may" and "might" only in small letters: May is a month.
_BELIEF = re.compile(
    r"\b(?:(?i:(?:un)?likely|probabl[ey]|possibl[ey]|perhaps|maybe|apparent(?:ly)?|presum\w+|seem(?:s|ed|ingly)?|reported(?:ly)?|"
    r"alleged(?:ly)?|supposed(?:ly)?|arguabl[ey]|suggest\w*|impl(?:y|ies|ied)|believ\w+|"
    r"thought|said to|appears?|appeared|attribut\w+|ascrib\w+|credited|tradition(?:ally|s)?|legend\w*|myths?|folklore|"
    r"according to|claim(?:s|ed)?|argu(?:e|es|ed)|propos\w+|theor(?:y|ies|ised|ized)|hypothes\w+|interpret\w+|"
    r"speculat\w+|assum\w+|disput\w+|debat\w+|disagree\w*|uncertain|unclear|unproven|unconfirmed|"
    r"unknown|controvers\w+)|may|might|could have|could be)\b")
_ABOUT = re.compile(
    r"\b(?:about|around|roughly|nearly|almost|approximately|approx|circa|ca|c|some|over|more than|less than|fewer than|"
    r"up to|at least|at most|as (?:many|much) as|estimat\w+|or so|between|range[sd]?|ranging)\b", re.IGNORECASE)
_LIMIT = re.compile(r"\b(?:more than|less than|fewer than|up to|at least|at most)\b", re.IGNORECASE)
_PROOF = re.compile(
    r"\b(?:prov(?:e|es|ed|en|ing)|confirm\w*|determin(?:e|es|ed)|demonstrat\w+|show(?:s|ed|n)?|"
    r"reveal\w*|verif\w+|undoubtedly|certainly|definite(?:ly)?|conclusive(?:ly)?|settled|clearly|"
    r"(?:in|as a matter of) fact|actual(?:ly)?)\b", re.IGNORECASE)
_CAUSE = re.compile(
    r"\b(?:because|caus(?:e|es|ed|ing)|due to|owing to|thanks to|(?:lead|leads|led|leading) to|"
    r"result(?:s|ed|ing)? (?:in|from)|as a result|therefore|thus|hence|consequently|so that|forc(?:ed|ing)|trigger\w*|"
    r"driv(?:en|ing) by|drove|brought about|"
    r"made (?:it )?possible|enabl\w+|prevent\w*|allow(?:s|ed|ing)|destroyed by|broke|ended|which is why|explains? why|"
    r"in order to|designed to|adapted to|(?:built|made) to|to (?:withstand|resist|survive|protect))\b", re.IGNORECASE)
_CREATED = (r"(?:built|designed|made|painted|carved|written|wrote|founded|ordered|commissioned|invented|discovered|"
            r"rediscovered|excavated|created|composed|sculpted|erected|decreed|donated|gifted|stolen|looted)")
_MAKER = re.compile(rf"\b{_CREATED}\b[^.;]{{0,60}}\bby\b|\b(?:commissioned|invented|discovered|founded|ordered|"
                    r"designed|decreed|gifted|attributed|ascribed|credited)\b", re.IGNORECASE)
# One meaning each: a claim may swap a word for another of its group, never for one the quotes have no word for.
_FIRSTS = (
    ("largest", "biggest", "greatest", "most extensive", "most massive", "heaviest", "record"),
    ("smallest", "tiniest", "least"), ("tallest", "highest"), ("longest",), ("deepest", "lowest"), ("widest",),
    ("oldest", "earliest", "first", "most ancient"), ("youngest", "latest", "newest", "last", "final"),
    ("only", "sole", "solely", "unique", "uniquely", "unmatched", "unrivalled", "unparalleled", "exclusively"),
    ("best", "finest", "most famous", "best-known", "most important"), ("strongest", "hardest", "most durable"),
    ("fastest",), ("richest", "most valuable"),
    ("all", "every", "entire", "entirely", "whole", "wholly", "each", "always", "completely", "everyone", "everything"),
    ("never", "no", "none", "nobody", "nothing", "not", "without", "neither", "cannot", "nowhere"),
)
_OPENERS = set("""the a an this that these those its their his her it they one some many most in on at by after before
    from during under about around today later early according researchers scholars archaeologists experts historians
    scientists legend tradition""".split())
_NAME = re.compile(r"[A-Z][\w'\u2019\u2010-]+")


def fold(text: str) -> str:
    """Letters without accents or case, quotation marks and dashes made plain, spaces single."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode() if text else ""
    return " ".join(text.casefold().split())


def _plain(text: str) -> str:
    for a, b in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u2013", "-"), ("\u2014", "-"),
                 ("\u2010", "-"), ("\u2011", "-"), ("\u00ad", ""), ("\u2212", "-"), ("\ufb01", "fi"), ("\ufb02", "fl")):
        text = text.replace(a, b)
    return text


def squash(text: str) -> str:
    """The words alone, for "is this passage in that text": case, accents, marks and spacing aside."""
    return " ".join(re.findall(r"[a-z0-9]+", fold(_plain(text or ""))))


def holds(text: str, passage: str, least: int = 4) -> bool:
    """Whether `text` has `passage` word for word, a passage given with "..." piece by piece. `least`: a shorter one
    proves nothing."""
    whole = f" {squash(text)} "
    pieces = [p for p in (squash(x) for x in re.split(r"\.{3}|\u2026|\[[^\]]{0,20}\]", passage or "")) if p]
    return (sum(len(p.split()) for p in pieces) >= least and all(f" {p} " in whole for p in pieces))


def unsure(text: str) -> list[str]:
    """The words by which a text says that it is not sure, or whose view it is."""
    return list(dict.fromkeys(m.group(0).lower() for m in _BELIEF.finditer(_plain(text or ""))))


def lost_doubt(claim: str, quotes: list[str]) -> list[str]:
    """The doubt that every one of `quotes` has and the claim does not. "Indicates" keeps one: nobody reads it as a
    proof."""
    doubts = unsure(" ".join(quotes))
    if not doubts or not all(unsure(q) for q in quotes) or unsure(claim) or _INDICATES.search(claim or ""):
        return []
    return doubts


_INDICATES = re.compile(r"\bindicat(?:e|es|ed|ing|ion|ions)\b", re.IGNORECASE)
# What a measurement, a dig or a test did with its result. For a reader these are one word.
_FINDING = re.compile(r"\b(?:indicat|show|reveal|establish|determin|confirm|demonstrat|find|found)\w*$")
_LITTLE = frozenset("a an the that which was were is are to of in on at and has have had been be by it its".split())


def same_finding(before: str, after: str) -> bool:
    """Whether two wordings differ only in how a result is brought in ("established" for "indicated")."""
    changed = _changed(before, after)
    return bool(changed) and all(_FINDING.match(w) for w in changed)


_DOUBT_TOO = frozenset("could would can might may have probably around about circa back date dates dated".split())


def _changed(before: str, after: str) -> list[str]:
    old, new = (Counter(w for w in squash(t).split() if w not in _LITTLE) for t in (before, after))
    return [*(old - new).elements(), *(new - old).elements()]


def same_doubt(before: str, after: str) -> bool:
    """Whether two wordings differ only in how unsure they are, and both are."""
    changed = _changed(before, after)
    return (bool(changed) and bool(unsure(before)) and bool(unsure(after))
            and all(w in _DOUBT_TOO or unsure(w) for w in changed))


def taken_out(before: str, after: str) -> str:
    """The words of `before` that `after` no longer has, in their order; "" when none, or when `after` is nothing."""
    if not after.strip():
        return ""
    left = Counter(squash(after).split())
    out = []
    for word in before.split():
        for w in squash(word).split():
            if left[w]:
                left[w] -= 1
            elif word not in out and w not in _LITTLE:
                out.append(word)
    return " ".join(out).strip(" ,.;:")


def strong_detail(detail: str, claim: str) -> bool:
    """Whether a detail is one that must have a source: a number, a date, a cause, a proof, a superlative, a name."""
    names = set(_names(claim))
    return (bool(numbers(detail)) or bool(_CAUSE.search(detail)) or bool(_PROOF.search(detail))
            or bool(_MAKER.search(detail)) or any(g[0] not in ("all",) for _, g in firsts(detail))
            or any(w.strip(".,;:'\u2019") in names for w in _plain(detail).split()))


def all_in(detail: str, text: str) -> bool:
    """Whether every word of a detail that carries something is somewhere in `text`, its ending aside."""
    have = {_stem(w) for w in re.findall(r"[\w'-]+", _plain(text))}
    words = [w for w in re.findall(r"[\w'-]+", _plain(detail)) if fold(w) not in _LITTLE and len(w) > 2]
    return bool(words) and all(_known(w, have) for w in words)


def approximate(text: str) -> bool:
    return bool(_ABOUT.search(text or ""))


def _has(word: str, text: str) -> bool:
    if word == "not" and re.search(r"n['\u2019]t\b", text):
        return True
    return re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text, re.IGNORECASE) is not None


def firsts(text: str) -> list[tuple[str, tuple[str, ...]]]:
    """The superlatives and absolutes a text states, each with its group."""
    return [(word, group) for group in _FIRSTS for word in group if _has(word, text or "")]


def numbers(text: str) -> list[float]:
    """Every number of a text, in digits or words. "One" counts nothing ("one scholar")."""
    from .fact_sheet import numbers_in
    said = re.sub(r"\bboth\b|\bpair of\b", "two", text or "", flags=re.IGNORECASE)
    words = re.sub(r"\d[\d,]*(?:\.\d+)?", " ", said)
    return numbers_in(said) + [v for v in values(words) if v != 1]


def missing_numbers(text: str, quotes: Iterable[str]) -> list[float]:
    """The numbers of `text` that no quote states, as they are or converted to another unit."""
    from .fact_sheet import _number_supported
    have = [n for q in quotes for n in numbers(q)]
    return [n for n in dict.fromkeys(numbers(text)) if not _number_supported(n, have)]


_BREAK = re.compile(r"(?<=[.!?:])\s+")


def _names(text: str) -> list[str]:
    """The proper names of a text by their capitals: every word of a run, a sentence's first word only when it is no
    ordinary opener."""
    out = []
    for sentence in sentence_ends.split(_plain(text or ""), _BREAK):
        words = sentence.split()
        for i, raw in enumerate(words):
            m = _NAME.search(raw)
            if m and not raw.isupper() and not (i == 0 and (fold(m.group(0)) in _OPENERS or len(words) > 1
                                                            and not _NAME.search(words[1]))):
                out.append(m.group(0))
    return out


def _stem(word: str) -> str:
    return re.sub(r"'s?$", "", fold(_plain(word)))


def _known(name: str, have: set[str]) -> bool:
    """Whether a name is among words, its ending aside ("Egyptian" beside "Egypt")."""
    name = _stem(name)
    return any(h.startswith(name[:5]) or (len(h) > 3 and name.startswith(h)) for h in have)


def adds(wording: str, quotes: list[str], known: str = "") -> list[str]:
    """What `wording` says that `quotes` do not, in plain words; [] when code finds nothing. `known`: text whose names
    are no news (the topic, the claim as it was)."""
    joined = " ".join(quotes)
    out = [f"the number {n:g} is in no quote" for n in missing_numbers(wording, quotes)]
    out += [f"\u201c{word}\u201d is in no quote" for word, group in firsts(wording)
            if not any(_has(w, joined) for w in group)]
    have = {_stem(w) for w in re.findall(r"[\w'\u2019\u2010-]+", f"{joined} {known}")}
    have |= {_stem(p) for w in re.findall(r"[\w'\u2019\u2010-]+", f"{joined} {known}") for p in w.split("-")}
    out += [f"the name {n} is in no quote" for n in dict.fromkeys(_names(wording)) if not _known(n, have)]
    for what, pattern in (("a proof", _PROOF), ("a cause or purpose", _CAUSE)):
        said = pattern.search(wording or "")
        if said and not pattern.search(joined):
            out.append(f"\u201c{said.group(0)}\u201d states {what} the quotes do not")
    if doubts := lost_doubt(wording, quotes):
        out.append(f"the quotes say \u201c{doubts[0]}\u201d; the wording is sure")
    return out


def look_at(claim: str, quotes: list[str], sheet: list[str] | None = None) -> list[str]:
    """What code sees between a claim and its quotes, given to the model as places to look, never as a verdict.
    `sheet`: all its quotes; a detail that one of them gives is not pointed at."""
    joined = " ".join(quotes)
    out = []
    lost = [w for w in unsure(joined) if not _has(w, claim or "")]
    if lost and not unsure(claim) and not _INDICATES.search(claim or ""):
        out.append("a quote says " + ", ".join(f"\u201c{w}\u201d" for w in lost[:4]) + "; the claim has no such word")
    if _LIMIT.search(joined) and numbers(claim) and not approximate(claim) and not unsure(claim):
        out.append("a quote gives a number as a limit")
    rounded = approximate(claim)        # "around 300" for a range from 290 to 325
    return out + [x for x in adds(claim, sheet or quotes, claim) if "the wording is sure" not in x
                  and not (rounded and x.startswith("the number"))][:4]


# What makes something what it is: a cause too, though no cause word is said ("traces of tin made the blade hard").
_EFFECT = re.compile(r"\b(?:to make|makes?|made|making|gives?|gave|keeps?|kept|turns?|turned)\b[^.;]{0,60}\b(?:hard\w*|"
                     r"strong\w*|flexible|stable|firm|waterproof|last\w*|glow\w*|possible|resistant|durable|light\w*|"
                     r"tough\w*|sharp\w*|heavy|visible)\b|\b(?:responsible for|helped)\b", re.IGNORECASE)


def strong(statement: str, kind: str = "") -> bool:
    """Whether a statement is one that must not rest on a single site: a number, a date, a superlative, who made or
    ordered it, or a cause."""
    text = statement or ""
    if _EFFECT.search(text):
        return True
    return (kind in ("number", "date") or bool(numbers(text)) or bool(_CAUSE.search(text)) or bool(_MAKER.search(text))
            or any(group[0] not in ("all", "never") for _, group in firsts(text)))
