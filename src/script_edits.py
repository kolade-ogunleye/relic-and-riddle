"""
src/script_edits.py
===================
The narration edited by position (rc97, S2), and the repairs code makes on its own: closing the last sentence, and
dropping a sentence no other text leans on. No model is asked here. A text match failed when the model quoted the
sentence loosely, or when the text stood in the narration twice, and each such failure cost a whole new draft
(production 2026-12-26). Every result goes through the draft checks and the fact checks like any other draft.
"""

import difflib
import re
from collections.abc import Iterable
from typing import Any

# A last fragment on one of these needs another word: it was cut off, and only its writer can finish it.
_UNFINISHED = {"into", "between", "among", "toward", "towards", "than", "its", "their", "his", "her", "this", "these",
               "those", "is", "was", "were", "are", "has", "had", "have", "an", "or", "nor", "with", "from"}
_ENDS = re.compile(r"[.!?][\"'”’)\]]*$")
_VERB = r"(?:is|are|was|were|did|do|does|can|could|will|would|has|have|had|should)"
_ASKS = re.compile(rf"^(?:{_VERB}|(?:how|why|what|who|where|when)\s+{_VERB})\b", re.IGNORECASE)
# A full stop that may belong to an abbreviation ("210 B.C.", "St."): the split there may be inside a sentence.
_ABBREVIATED = re.compile(r"(?:\b[A-Za-z]\.|\b(?:St|Dr|Mr|Mrs|Ms|Mt|Ft|No|Nos|vs|ca|approx|Jr|Sr|Prof|Gen|Capt|Lt"
                          r"|Col|Sgt|etc|AD|BC|BCE|CE|Inc|Co|Ltd)\.)[\"'”’)]*$")
_STARTS = re.compile(r"[\"'“‘(]*[A-Z0-9]")
_FINITE = re.compile(r"\b(?:is|are|was|were|has|had|stands?|stood|lies|lay|remains?|became|becomes|still|now|once"
                     r"|nobody|no one)\b", re.IGNORECASE)
_DENIES = re.compile(r"\b(?:never|nothing|nobody|not|no|but)\b", re.IGNORECASE)
# A sentence that opens on one of these answers, counters or continues the one before it.
_CONTINUES = re.compile(r"^\W*(?:" + "|".join("""however another
    the\\s+(?:other|rest|first|second|third|last|latter|former) other others one some most
    none neither either each first second third fourth fifth last next finally also and or nor
    yet though although only even instead meanwhile therefore thus hence similarly likewise today now no not
    """.split()) + r")\b", re.IGNORECASE)
# Words that say how sure something is, or point at what was said (_DENIES: that it is not so): without
# the sentence they are in, its neighbour says more than is known.
_QUALIFIES = re.compile(r"\b(?:" + "|".join("""this that these those it they them he she him her disput\\w* debat\\w*
    sources? evidence estimat\\w* agree\\w* disagree\\w* legends? legendary tradition\\w* myths? folklore
    may might could perhaps maybe possibl[ey] probabl[ey] likely doubt\\w* uncertain\\w* unclear unproven unconfirmed
    claim\\w* theor(?:y|ies) hypothes[ie]s suggest\\w* propos\\w* believ\\w* thought said says? reported\\w*
    supposed\\w*
    alleged\\w* experts? scholars? records? recorded account\\w* contradict\\w* confirm\\w* prov(?:e|es|ed|en)
    """.split()) + r")\b", re.IGNORECASE)
SAME_SENTENCE = 0.75      # how alike a quoted sentence and the narration's are to be the same one
MIN_CLOSED_WORDS = 4      # a shorter last fragment is not a sentence to close


def ended(narration: str) -> bool:
    """Whether the narration's last sentence is closed: a full stop, question or exclamation mark, and any closing
    quote or bracket after it."""
    return _ENDS.search((narration or "").rstrip()) is not None


def _norm(text: str) -> str:
    from .script_engine import _norm_words
    return _norm_words(text)


def alike(a: str, b: str) -> float:
    a, b = _norm(a), _norm(b)
    return 1.0 if a == b else difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def sentences(narration: str) -> list[str]:
    from .script_engine import _split_sentences
    return _split_sentences(narration)


def numbered(narration: str) -> str:
    """The narration's sentences with the numbers an edit names them by."""
    return "\n".join(f"{i}. {s}" for i, s in enumerate(sentences(narration), 1))


def place_of(narration: str, find: str) -> int | None:
    """The index of the one sentence `find` quotes, or None when no sentence, or no single one, is it. A sentence the
    narration says twice is the later one (a repeat is reworded where it is said again)."""
    parts = sentences(narration)
    if not _norm(find):
        return None
    same = [i for i, s in enumerate(parts) if _norm(s) == _norm(find)]
    if same:
        return same[-1]
    scores = sorted(((alike(s, find), i) for i, s in enumerate(parts)), reverse=True)
    if not scores or scores[0][0] < SAME_SENTENCE or (len(scores) > 1 and scores[0][0] - scores[1][0] < 0.1):
        return None
    return scores[0][1]


def replaced_at(narration: str, edits: dict[int, str], adding: bool = False) -> str:
    """The narration with sentence `i` replaced by edits[i] ("" removes it), every other sentence as it was. `adding` (a
    narration to extend): a replacement of several sentences keeps the replaced one word for word, and an edit of the
    opening or of one of the last two that does not repeat it adds to it, so the hook, the payoff and the close are
    never lost to an extension."""
    parts = sentences(narration)
    out = []
    for i, old in enumerate(parts):
        if i not in edits:
            out.append(old)
            continue
        new = sentences(edits[i])
        at = max(range(len(new)), key=lambda j: alike(new[j], old), default=0)
        if adding and len(new) > 1 and alike(new[at], old) >= SAME_SENTENCE:
            new[at] = old
        elif adding and (i == 0 or i >= len(parts) - 2) and not (new and alike(new[at], old) >= SAME_SENTENCE):
            new = [old, *new] if i == 0 else [*new, old]
        out.extend(new)
    return " ".join(s.strip() for s in out if s.strip())


def marked(old: str, new: str) -> str | None:
    """`new`, put in place of the closed `old`, with the mark its own words ask for when it came without one, or None
    when they do not say which, or its last word needs another."""
    if not new or not ended(old) or ended(new):
        return new
    words = _norm(new).split()
    from .script_engine import BANNED_ENDINGS
    if not words or words[-1] in _UNFINISHED | BANNED_ENDINGS:
        return None
    bare = re.sub(r"[\s,;:…–—-]+$", "", new)
    mark = _mark_for(sentences(bare)[-1]) if bare else None
    return None if mark is None else bare + mark


def part_replaced(sentence: str, find: str, replace: str) -> str | None:
    """`sentence` with the part of it that `find` quotes replaced, the rest as it was; None when `find` is the whole of
    it (its last mark aside), or is not in it word for word."""
    if not find or find not in sentence or _norm(find) == _norm(sentence):
        return None
    at = sentence.index(find)
    rest = sentence[at + len(find):]
    if re.match(r"\s*[\w,;:(]", rest):   # the sentence goes on: a full stop the new words came with is not its end
        replace = re.sub(r"[.!?]+$", "", replace)
    return " ".join((sentence[:at] + replace + rest).split())


def lost_hedge(before: str, after: str, sheet: dict[str, Any] | None) -> str:
    """The changed sentence that states a disputed fact's figure flatly where the narration hedged it before, or ""."""
    from . import fact_sheet
    from .narrative_hedges import is_question, markers
    disputed: set[float] = set()
    for f in (sheet or {}).get("facts") or []:
        if f.get("disputed"):
            disputed |= set(fact_sheet.numbers_in(str(f.get("statement") or "")))
    old = sentences(before)
    hedged = {n for s in old if markers(s) for n in fact_sheet.numbers_in(s)} & disputed
    return next((s for s in sentences(after) if s not in old and not is_question(s) and not markers(s)
                 and hedged & set(fact_sheet.numbers_in(s))), "")


def followed(before: str, after: str, edits: dict[int, str], fields: dict[str, Any]) -> dict[str, str]:
    """hook_sentence, payoff_sentence and closing_sentence as the edited narration says them, for each that held its
    own sentence before and whose sentence was changed, not removed."""
    old, new = sentences(before), sentences(after)
    if len(old) < 3 or len(new) < 3:
        return {}
    out = {}
    for name, was, now in (("hook_sentence", 0, 0), ("payoff_sentence", len(old) - 2, -2),
                           ("closing_sentence", len(old) - 1, -1)):
        if (was in edits and edits[was].strip() and old[was] != new[now]
                and _norm(fields.get(name) or "") == _norm(old[was])):
            out[name] = new[now]
    return out


# A rejected claim is a quote followed by its reason in brackets; quotes inside the reason (the required hedge, the
# source's wording) are what the draft should say, not claims.
_CLAIM = re.compile(r"['\"`]([^'\"`]{20,})['\"`]\s*\(")
# Where a rejection's own findings end and earlier drafts' begin (main.with_earlier_rejections, repair_blocked).
_EARLIER = re.compile(r"Rejected in earlier drafts of this script|NOT EDITS: claims rejected in earlier drafts")
_NOT_COPY = ("sentence_trace", "sources")   # the writer's records about the copy: nobody reads them on a surface


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def _copy_sentences(draft: dict[str, Any]) -> set[str]:
    """Every sentence of the draft's texts, in plain words."""
    found: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, str):
            found.update(_plain(s) for line in value.splitlines() for s in sentences(line))
        elif isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
    walk({k: v for k, v in draft.items() if k not in _NOT_COPY})
    return found - {""}


def kept_claims(before: dict[str, Any], after: dict[str, Any], findings: str) -> list[str]:
    """The rejected claims of `findings` that a revision left where they were: a sentence that holds one and was not
    changed. A changed sentence is the fix, also when it says the claim again inside its hedge ("By one estimate,
    <claim>"), and the fact checks read it; a claim of an earlier draft counts only when a sentence says it and nothing
    more. The writer's trace of its sentences is no text of the draft: it held the old sentence after every edit of the
    narration alone, and a sound revision was thrown away for it."""
    now, was = _copy_sentences(after), _copy_sentences(before)
    split = _EARLIER.search(findings)
    current, earlier = (findings[:split.start()], findings[split.start():]) if split else (findings, "")

    def pieces(claim: str) -> list[str]:   # several sentences, or one the splitter parts at "St.": each has to stand
        return [p for p in (_plain(s) for s in sentences(claim)) if p]

    def stands(claim: str) -> bool:
        return all(any(p in s for s in now & was) or p in now for p in pieces(claim))
    return ([c for c in _CLAIM.findall(current) if stands(c)]
            + [c for c in _CLAIM.findall(earlier) if all(p in now for p in pieces(c))])


def _mark_for(text: str) -> str | None:
    """The mark a sentence without one takes by its own words, or None when they do not say: "What was once a quarry is
    now a tomb" may be a question or a statement, and only its writer knows."""
    asked = re.sub(r"^(?:But|And|So|Yet|Then),?\s+", "", text)
    opens = re.match(r"(?:how|why|what|who|whose|where|when|which)\b", asked, re.IGNORECASE)
    if opens and (not _ASKS.match(asked) or _FINITE.search(" ".join(asked.split()[2:]))):
        return None
    return "?" if _ASKS.match(asked) else "."


def closed(narration: str, closing: str) -> str:
    """The narration with its last sentence closed by code, or as it was when its words are not plainly complete. Two
    cases: the writer gave the same words as closing_sentence, so only the mark is missing; or closing_sentence, itself
    closed, is the whole of a last sentence the narration breaks off."""
    text = (narration or "").rstrip()
    if not text or ended(text):
        return narration
    parts = sentences(text)
    last, closing = parts[-1].strip(), " ".join((closing or "").split())
    said, whole = _norm(last), _norm(closing)
    if ended(closing) and len(said) < len(whole) and whole.startswith(said + " ") and len(said.split()) > 1:
        return " ".join([*parts[:-1], closing])
    bare = re.sub(r"[\s…]+$", "", last)
    words = said.split()
    from .script_engine import BANNED_ENDINGS
    mark = _mark_for(bare)
    if mark is None:
        return narration
    if (len(words) < MIN_CLOSED_WORDS or words[-1] in _UNFINISHED | BANNED_ENDINGS or said != whole
            or not re.search(r"[\w\"'”’)%]$", bare)):
        return narration
    return " ".join([*parts[:-1], bare + mark])


def _names(text: str) -> set[str]:
    return {w for w in re.findall(r"(?<![.!?]\s)(?<!^)\b[A-Z][\w'’-]+", text)}


def _said_words(text: str) -> set[str]:
    """The words a later sentence can lean on: four letters or more, by their first five letters."""
    from .script_engine import _PHRASE_STOPWORDS
    return {w[:5] for w in _norm(text).split() if len(w) > 3 and w not in _PHRASE_STOPWORDS
            and w not in ("were", "from", "have", "they", "their", "then", "than", "when", "into", "about", "over")}


# Headline words that promise nothing a sentence has to deliver.
_VAGUE = set("""the and was were its that this with from into over under why how what who where when which did does are
has had have not one your you they them their his her she but than then still ever just really about nearly roughly
almost more most very down out off all can could would will never without inside beneath behind below above after before
until between across upon during ancient old secret secrets mystery mysteries mysterious riddle puzzle enigma marvel
wonder story history truth massive colossal giant huge strange real""".split())


def _stem(word: str) -> str:
    word = re.sub(r"(?:ied|ies|y)$", "i", re.sub(r"'s?$", "", word))   # buried, bury: buri(al)
    for end in ("ings", "ing", "ed", "es", "s", "ly", "ers", "er", "ions", "ion"):
        if word.endswith(end) and len(word) - len(end) >= 3:
            word = word[:-len(end)]
            break
    if len(word) > 4 and (word[-1] == "e" or word[-1] == word[-2]):
        word = word[:-1]
    return word


def _says(stem: str, text: str) -> bool:
    return any(stem == w or min(len(stem), len(w)) >= 4 and (stem.startswith(w) or w.startswith(stem))
               for w in map(_stem, _norm(text).split()))


def promised(copy: dict[str, Any]) -> dict[str, str]:
    """The words the title and the cover's headline promise, {stem: word as written}: names, figures, what happened."""
    cover = copy.get("thumbnail") or {}
    text = " ".join(str(x or "") for x in (copy.get("title"), cover.get("line1"), cover.get("line2")))
    return {_stem(w): w for w in reversed(_norm(text).split()) if w not in _VAGUE and (len(w) > 2 or w.isdigit())}


def carriers(copy: dict[str, Any]) -> dict[int, list[str]]:
    """The narration's sentences that alone say a promised word, by index, with those words."""
    parts, out = sentences(copy.get("narration_script") or ""), {}
    for stem, word in promised(copy).items():
        at = [i for i, s in enumerate(parts) if _says(stem, s)]
        if len(at) == 1:
            out.setdefault(at[0], []).append(word)
    return out


def broken_promises(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """The words the edited title and cover still promise, that the narration said before the edit and no longer says.
    A word it never said is not counted: headlines say things in other words far more often than they mislead (96
    stored scripts: 77 with such a word, 2 of them a promise truly not kept)."""
    was, now = before.get("narration_script") or "", after.get("narration_script") or ""
    return [w for stem, w in promised(after).items() if _says(stem, was) and not _says(stem, now)]


def promise_note(copy: dict[str, Any]) -> str:
    """The line an edit's findings end with: which sentences alone keep the title's and the cover's promise."""
    held = carriers(copy)
    if not held:
        return ""
    return ("\n\nPROMISE: the title and the cover say these words, and only one sentence of the narration "
            "says each: " + "; ".join(f"sentence {i + 1}: {', '.join(w)}" for i, w in sorted(held.items()))
            + ". Shorten or correct those sentences in place, the word kept with the verified fact it belongs to; "
              "never remove the last one that says it. Only when no verified fact supports the word, take it out of "
              "the title and the cover too, and say there what the narration says.")


def spare_sentences(narration: str, shown: str, held: Iterable[int] = ()) -> list[int]:
    """The body sentences the narration can lose, by index: never the opening, the sentence after it (the stake, where
    the subject and its place are named), the payoff or the close; none that `shown` (the title, the cover, the
    caption's first line, the graphics and emphasis words) states a figure or a name of; none that may be half of a
    sentence split at an abbreviation; none that brings in a word a later sentence uses, or that the next sentence
    refers back to or continues; none that itself refers back, continues, or says how sure something is ("No early
    source supports this." answers the sentence before it), nor the one such a sentence follows; none
    of `held` (carriers: it alone keeps the headline's promise).
    The one least tied to its neighbours first, then the shortest."""
    from . import fact_sheet
    from .script_engine import _BACK_REFERENCE, spelled_numbers
    parts = sentences(narration)
    shown_numbers = set(fact_sheet.numbers_in(shown)) | set(spelled_numbers(shown))
    out = []
    for i in range(2, len(parts) - 2):
        s = parts[i]
        before, after = " ".join(parts[:i]), " ".join(parts[i + 1:])
        numbers = set(fact_sheet.numbers_in(s)) | set(spelled_numbers(s))
        whole = (not any(_ABBREVIATED.search(p) for p in (parts[i - 1], s))
                 and all(_STARTS.match(p) for p in (s, parts[i + 1])))
        tied = _DENIES.search(s) or any(_BACK_REFERENCE.match(p) or _CONTINUES.match(p) or _QUALIFIES.search(p)
                                         for p in (s, parts[i + 1]))
        if (i in held or not whole or tied or numbers & shown_numbers
                or any(n.lower() in shown.lower() and n not in before + after for n in _names(s))
                or (_said_words(s) - _said_words(before)) & _said_words(after)):
            continue
        out.append(i)

    def ties(i: int) -> tuple[int, int]:
        beside = _said_words(parts[i - 1]) | _said_words(parts[i + 1])
        return len(_said_words(parts[i]) & beside), len(parts[i].split())
    return sorted(out, key=ties)
