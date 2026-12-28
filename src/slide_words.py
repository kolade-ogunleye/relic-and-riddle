"""
src/slide_words.py
==================
The words of a carousel's slides as fields of ✏️ Edit text (rc102): one label a slide for its text ("slide 4:") and one
for its heading ("slide 4 heading:"). Production, 28 December 2026: a fact check found a trench's width and length
swapped on slide 4 of a carousel that waited, and nothing could change it.
"""
from __future__ import annotations

import html
import re
from collections.abc import Iterable, Mapping
from typing import Any

CARDS = "carousel_slides"
_KEY = re.compile(r"slide_(\d{1,2})(_heading)?")
# What Edit text's template names, before its ":"
LABELS = r"title|first comment|carousel caption|caption|slide[ \t]*\d{1,2}(?:[ \t]+(?:heading|text))?"
_FIELD = re.compile(rf"(?:^|\n|;\s*)[ \t]*({LABELS})[ \t]*:[ \t]*", re.IGNORECASE)


def key_of(label: str) -> str:
    """The field a label names: "Slide 4 heading" -> "slide_4_heading", "slide 4 text" -> "slide_4", "Title" ->
    "title"."""
    words = " ".join(label.lower().split())
    if m := re.fullmatch(r"slide ?0*(\d{1,2})(?: (heading|text))?", words):
        return f"slide_{m[1]}" + ("_heading" if m[2] == "heading" else "")
    return words.replace(" ", "_")


def typed(text: str) -> dict[str, str]:
    """{field: its new text} of a typed template; a field left blank is not in it. {} when no label is named."""
    parts = _FIELD.split(str(text or "").strip())
    return {key_of(label): value.strip().rstrip(";").strip()
            for label, value in zip(parts[1::2], parts[2::2], strict=True) if value.strip()}


def is_slide(field: str) -> bool:
    return bool(_KEY.fullmatch(field))


def _where(field: str) -> tuple[int, str]:
    m = _KEY.fullmatch(field)
    if m is None:
        raise KeyError(field)
    return int(m[1]), "heading" if m[2] else "body"


def _cards(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [dict(c) for c in payload.get(CARDS) or []]


def value(payload: Mapping[str, Any], field: str) -> str:
    """A field's text in the payload: a slide's heading or text, or any other field."""
    if not is_slide(field):
        return str(payload.get(field) or "")
    number, part = _where(field)
    cards = _cards(payload)
    return str(cards[number - 1].get(part) or "") if 1 <= number <= len(cards) else ""


def fields(payload: Mapping[str, Any]) -> list[tuple[str, str]]:
    """(label, text) of every slide, in order: its heading, then its text."""
    return [(label, text) for n, card in enumerate(_cards(payload), 1)
            for label, part in ((f"slide {n} heading", "heading"), (f"slide {n}", "body"))
            if (text := " ".join(str(card.get(part) or "").split()))]


def put(payload: Mapping[str, Any], changes: Mapping[str, str]) -> dict[str, Any]:
    """A copy of `payload` with these fields' new texts; a slide's text is one line."""
    out, cards = dict(payload), _cards(payload)
    for field, text in changes.items():
        if is_slide(field):
            number, part = _where(field)
            cards[number - 1][part] = " ".join(text.split())
        else:
            out[field] = text
    if any(is_slide(f) for f in changes):
        out[CARDS] = cards
    return out


def no_such_slide(payload: Mapping[str, Any], changes: Iterable[str]) -> str:
    """The refusal of a text for a slide there is none of (HTML), or ""."""
    count = len(_cards(payload))
    number = next((_where(f)[0] for f in changes if is_slide(f) and not 1 <= _where(f)[0] <= count), None)
    if number is None:
        return ""
    return ("❌ Not changed: this episode has no carousel slides." if not count else
            f"❌ Not changed: there is no slide {number}. This carousel has {count} slides.")


def does_not_fit(payload: Mapping[str, Any], changes: Mapping[str, str]) -> str:
    """The refusal of a text its slide has no room for (HTML), with the length that always fits, or "". Whether it fits
    is the renderer's own answer (multi_format.slides_that_do_not_fit), not a count of characters: wide letters and long
    words need more room."""
    numbers = {_where(f)[0] for f in changes if is_slide(f)}
    if not numbers:
        return ""
    from .multi_format import SLIDE_FIT_SURE, slides_that_do_not_fit
    after = put(payload, changes)
    long = sorted(numbers & set(slides_that_do_not_fit(after)))
    if not long:
        return ""
    size = len(f"{value(after, f'slide_{long[0]}_heading')} {value(after, f'slide_{long[0]}')}")
    return (f"❌ Not changed: the new text does not fit slide {long[0]}. Its heading and text are {size} characters "
            f"together; up to {SLIDE_FIT_SURE} always fit. Say it shorter.")


def named(changed: Iterable[str]) -> str:
    """Fields in words: "title, slide 4 and slide 4 heading"."""
    labels = [f.replace("_", " ") for f in changed]
    return labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]


def template(rows: Iterable[tuple[str, str]]) -> str:
    """The fields as a text to copy, change and send back."""
    return f"<pre><code class=\"language-text\">{html.escape(chr(10).join(f'{k}: {v}' for k, v in rows))}</code></pre>"
