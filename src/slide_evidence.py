"""
src/slide_evidence.py
=====================
A corrected slide is drawn with the very words that were checked (rc102). The figure gate (visual_engine.gate_drawn)
lifts out every figure the episode's own facts do not state in that form, so a corrected "The trench is 75 centimetres
wide and long." was drawn as "The trench is and long.".

- `evidence`: a sentence you corrected signs its own figures, on its own slide only, when both checkers passed the check
  and each of them named every figure in it as supported. Kept with it: who checked it, which facts, and their sources.
- `not_said`: what the gate would still lift out is said before anything is saved.
- `differs`: once drawn, the words on the pictures are compared with the saved ones. A slide that lost or changed any of
  them is held, whatever took them.
"""
from __future__ import annotations

import html
import json
import re
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .slide_words import CARDS

KEY = "corrected_slides"    # in the corrected text: {slide number: what `evidence` kept of it}
SIGNED = "signed_words"     # on a card, and in what the gate reads for that card: the sentences that sign their figures
FIELDS = ("heading", "body")
_SUPPORTED = {"traced", "supported", "hedged_ok"}


def corrected(approved: Mapping[str, Any], payload: Mapping[str, Any]) -> list[int]:
    """The numbers of the slides whose words are not the approved ones."""
    old, new = approved.get(CARDS) or [], payload.get(CARDS) or []
    return [n for n, card in enumerate(new, 1)
            if n > len(old) or any(_plain(card.get(f)) != _plain(old[n - 1].get(f)) for f in FIELDS)]


def _plain(text: Any) -> str:
    return " ".join(str(text or "").split())


def _same(a: Any, b: Any) -> bool:
    from .figures import _canon
    return bool(a.values == b.values and _canon(a.unit) == _canon(b.unit))


def _named(sentence: str, slide: str, claims: list[str]) -> bool:
    """Whether these claims, of one checker, name every figure of `sentence`; only claims in the words of its slide."""
    from .figures import parse
    own = set(re.findall(r"\w+", slide.lower()))
    about = [c for c in claims if (said := re.findall(r"\w+", c.lower())) and
             sum(w in own for w in said) * 2 >= len(said)]
    stated = [f for c in about for f in parse(c)]
    return all(any(_same(f, g) for g in stated) for f in parse(sentence))


def evidence(checked: Mapping[str, Any], numbers: list[int], at: str) -> dict[str, Any]:
    """{slide number: {"signed": the sentences whose figures both checkers supported, "by": the two models, "facts": the
    facts they rest on with their sources, "at"}} of the text main._verify_final_copy has just passed. A slide without
    such a sentence is in it too, with none."""
    from .figures import parse
    from .trace_check import checker_models, sentences
    second = checked.get("second_check") or {}
    audits = [[a for a in given or [] if a.get("verdict") in _SUPPORTED and "slide" in str(a.get("where"))]
              for given in (checked.get("final_fact_audits"), second.get("audits"))]
    claims = [[str(a.get("claim") or "") for a in given] for given in audits]
    passed = checked.get("guardrail_passed") is True and second.get("status") == "pass"
    record = (checked.get("fact_review") or {}).get("check") or {}
    named = checker_models()
    by = [str((record.get(kept) or {}).get("model") or named.get(name) or "")
          for kept, name in (("trace", "trace_check"), ("evidence", "evidence_check"))]
    facts, out = _facts(checked), {}
    for n in numbers:
        card = checked[CARDS][n - 1]
        slide = " ".join(str(card.get(f) or "") for f in FIELDS)
        said = [s for f in FIELDS for s in sentences(str(card.get(f) or "")) if parse(s)]
        signed = [s for s in said if passed and all(_named(s, slide, given) for given in claims)]
        ids = dict.fromkeys(str(i) for a in audits[0]
                            if any(_named(s, slide, [str(a.get("claim") or "")]) for s in signed)
                            for i in a.get("fact_ids") or [])
        out[str(n)] = {"signed": signed, "by": by if signed else [], "at": at,
                       "facts": [{"id": i, "sources": facts.get(i, [])} for i in ids]}
    return out


def checked_by(kept: dict[str, Any], model: str) -> dict[str, Any]:
    """What `evidence` kept, with a model that has checked the same words since."""
    return {n: {**e, "by": [*e["by"], model]} if e["signed"] and model not in e["by"] else e for n, e in kept.items()}


def _facts(checked: Mapping[str, Any]) -> dict[str, list[str]]:
    """{fact id: the addresses of its sources} of the sheet the check was made on."""
    try:
        sheet = json.loads(Path((checked.get("fact_review") or {}).get("sheet_path") or "").read_text(encoding="utf-8"))
        return {str(f.get("id")): list(dict.fromkeys(str(e["url"]) for e in f.get("evidence") or [] if e.get("url")))
                for f in sheet.get("facts") or []}
    except (OSError, ValueError, AttributeError):
        return {}


# ------------------------------------------------------------------ what is drawn
def marked(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The cards, each corrected one with the sentences that sign their own figures (none: an empty list)."""
    kept = payload.get(KEY) or {}
    return [{**card, SIGNED: list(kept[str(n)].get("signed") or [])} if str(n) in kept else card
            for n, card in enumerate(payload.get(CARDS) or [], 1)]


def in_units(cards: list[dict[str, Any]], narration: str, lead: str | None) -> list[dict[str, Any]]:
    """The cards as the deck draws them: each figure in the unit the narration speaks, except on a corrected slide,
    which is drawn word for word as it was checked."""
    from .typography import spoken_units
    return [card if SIGNED in card else {**card, **{f: spoken_units(card[f], narration, lead) for f in FIELDS
                                                    if isinstance(card.get(f), str)}} for card in cards]


def _to_draw(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    from .figures import deck_lead
    return in_units(marked(payload), str(payload.get("narration_script") or ""), deck_lead(payload))


def for_gate(payload: dict[str, Any], card: Mapping[str, Any]) -> dict[str, Any]:
    """What the figure gate holds this card to: the run's evidence, and the card's own checked sentences."""
    return {**payload, SIGNED: card[SIGNED]} if card.get(SIGNED) else payload


def not_said(payload: dict[str, Any]) -> str:
    """Why the corrected text cannot be saved (HTML), or "": a figure that would be left off a slide."""
    from .figures import parse
    from .visual_engine import gate_drawn
    for n, card in enumerate(_to_draw(payload), 1):
        texts = {f: str(card.get(f) or "") for f in FIELDS}
        own, hedged = str(n) in (payload.get(KEY) or {}), []
        _, rows = gate_drawn(texts, for_gate(payload, card), f"slide {n}", FIELDS, hedged=None if own else hedged)
        if not rows:
            continue
        row = rows[0]
        text = texts[row["field"]]
        said = next((text[f.start:f.end] for f in parse(text) if f.drawn() == row["drawn"]), row["drawn"])
        why = (f"{said} is said without the “about” or “more than” that this episode's facts give it"
               if "is hedged" in row["reason"] else f"{said} is in none of this episode's facts")
        return f"❌ Not saved: {html.escape(why, quote=False)} (slide {n})." + (
            "" if own else f" You did not change that slide. Send its new text too, with the label “slide {n}:”.")
    return ""


# ------------------------------------------------------------------ what was drawn
def _letters(text: str) -> str:
    """The text without spaces, breaks, capitals and typographic marks; a figure's own marks stay."""
    return re.sub(r"(?<!\d)[.,]|[.,](?!\d)|[^\w.,%°$€£]", "", text).casefold()


def _words(text: str) -> list[str]:
    return [w for t in text.split() if (w := _letters(t))]


def differs(stage: Path, payload: dict[str, Any], copies: tuple[str, ...]) -> str:
    """Why the slides drawn in `stage` do not say what was saved, or "". Read from each picture's own record of what was
    drawn on it (still_layout.json); one that cannot be read is no proof, so it holds too."""
    from .multi_format import typeset
    from .script_engine import facebook_photo_caption, neutral_cues
    cards = _to_draw(payload)
    for copy in copies:
        if not (stage / copy).is_dir():   # Facebook's copy could not be made: it gets Instagram's slides
            continue
        try:
            drawn = json.loads((stage / copy / "still_layout.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "the words on the new slides could not be read back, so nobody can say they are the checked ones"
        clean = facebook_photo_caption if copy == "carousel_fb" else neutral_cues
        slides = [drawn[name] for name in sorted(drawn)]
        if len(slides) != len(cards):
            first = (slides[0].get("recipe") or {}) if slides else {}
            gone = [str(r.get("omitted")) for r in first.get("deck_dropped") or []]
            return f"only {len(slides)} of its {len(cards)} slides were drawn" + (
                f": {', '.join(gone)} is missing" if gone else "")
        for n, (card, slide) in enumerate(zip(cards, slides, strict=True), 1):
            recipe = slide.get("recipe") or {}
            for field in FIELDS:
                saved, shown = typeset(clean(str(card.get(field) or ""))), _shown(slide, field)
                if _letters(saved) == _letters(shown):
                    continue
                line = str((recipe.get("comparator") or {}).get("line") or "") if field == "body" else ""
                gone = Counter(_words(saved)) - Counter(_words(shown))
                more = Counter(_words(shown)) - Counter(_words(saved)) - Counter(_words(line))
                if recipe.get("figure_hedged") and str(n) not in (payload.get(KEY) or {}):
                    more = Counter()   # a slide you did not change, drawn with the "about" its facts give the figure
                if not gone and not more:
                    continue
                where = f"slide {n}" + (" of Facebook's copy" if copy == "carousel_fb" else "")
                lost = [t for t in saved.split() if _letters(t) in gone]
                return (f"{where} would not say what was checked: " + (
                    f"“{' '.join(lost)}” is missing" if lost else f"“{' '.join(more)}” was added")
                    + f". It would say “{shown}”")
    return ""


def _shown(slide: Mapping[str, Any], field: str) -> str:
    """The words of a field as they stand on the picture."""
    parts = [e for e in slide.get("elements") or [] if e.get("name") == field]
    if any("text" not in e for e in parts):   # measured without its words: those that were given to be drawn
        return str(((slide.get("recipe") or {}).get("card") or {}).get(field) or "")
    return " ".join(str(e["text"]) for e in parts)
