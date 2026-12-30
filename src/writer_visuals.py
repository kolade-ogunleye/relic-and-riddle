"""Visual options for the picture-first writer. No new research, drawing or model request."""
from __future__ import annotations

import logging
import re
from typing import Any

from . import config, figures, footage, geo, image_gen, prompt_fence

log = logging.getLogger(__name__)
MAX_CLIPS = 6
MAX_FACTS = 8


def _plain(text: Any) -> str:
    """Clean a clip description for the writer. Paths, links and markup have no part in the description."""
    raw = re.sub(r"(?:https?://|www\.|\S*[\\/])\S+|\S+\.(?:mp4|mov|mkv|webm)\b", "", str(text or ""), flags=re.I)
    clean = prompt_fence.safe_caption(raw, 110)
    return "" if clean == '""' else clean


def _films(topic: dict[str, Any]) -> list[str]:
    lines = []
    for record, seconds in footage.approved_clips(str(topic.get("id") or "")):
        title = _plain(record.get("title"))
        if not title:
            continue
        context = record.get("match") == "context" or (record.get("segment") and record.get("match") != "strong")
        note = ""
        if context:
            names = record.get("line_names")
            if not isinstance(names, list):
                continue
            safe = [s for n in names if isinstance(n, str) and (s := _plain(n))]
            if not safe:
                continue
            note = ", context only for a line naming " + " or ".join(safe[:3])
        lines.append(f"Film ({footage.footage_kind(record)}, up to {seconds:g} seconds{note}) {title}")
        if len(lines) >= MAX_CLIPS:
            break
    return lines


def _graphics(topic: dict[str, Any], facts: list[dict[str, Any]]) -> list[str]:
    lines = []
    place = geo.locate(topic, local_only=True)
    if place and place.get("matched") == "name" and not place.get("approximate"):
        lines.append("A locator map of the named site, only after ten seconds.")
    numbers, dates = [], {}
    for fact in facts:
        statement = fact["statement"]
        for fig in figures.parse(statement):
            if fig.era or (not fig.unit and not fig.scale and re.search(
                    r"\b(?:in|by|from|to|between|until|since|during|around|about)\s*$",
                    statement[:fig.start], flags=re.I) and re.fullmatch(r"[12]\d{3}", fig.lo)):
                for year in fig.years:
                    dates.setdefault(year, fact["id"])
            elif fig.measured or fig.unit or fig.scale:
                if fact["id"] not in numbers:
                    numbers.append(fact["id"])
    if numbers:
        lines.append("A number card for a figure spoken with its unit and hedge from " + ", ".join(numbers[:MAX_FACTS]))
    sources = list(dict.fromkeys(dates.values()))[:MAX_FACTS]
    if len(sources) >= 2:  # a single event with a date range is still one event
        lines.append("A timeline if distinct years are spoken from " + ", ".join(sources))
    return lines


def _drawings(topic: dict[str, Any], facts: list[dict[str, Any]]) -> list[str]:
    cap = config.MAX_GAP_IMAGES_PER_RUN
    if not facts or not config.GENERATIVE_GAP_FILLING or cap <= 0 or not image_gen.is_available():
        return []
    lines = []
    for fact in facts:
        text = fact["statement"]
        # Keep each option attached to a single source. A neighbouring fact cannot lend a missing descriptor.
        if image_gen.is_reconstruction_line(text):
            continue
        trace = {"sentence_trace": [{"sentence": text, "fact_ids": [fact["id"]]}]}
        spec, _ = image_gen.spec_from_facts(text, topic, {"facts": [fact]}, trace)
        if not spec:
            continue
        words = _plain(", ".join(spec["required"]))
        if words:
            lines.append(f'{fact["id"]} {words}')
        if len(lines) >= MAX_FACTS:
            break
    return ([f"Possible labelled illustration, never the opening, at most {cap} in all. " + ". ".join(lines)]
            if lines else [])


def options(topic: dict[str, Any], sheet: dict[str, Any] | None) -> str:
    """Local candidates only. The later line, rights, placement and spending checks still decide what can be used."""
    facts = [f for f in (sheet or {}).get("facts") or [] if isinstance(f, dict)
             and isinstance(f.get("id"), str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", f["id"])
             and isinstance(f.get("statement"), str)
             and f.get("statement") and not f.get("disputed") and not f.get("conflicts_with")]
    lines: list[str] = []
    for make in (_graphics, _drawings):
        try:
            lines.extend(make(topic, facts))
        except (OSError, KeyError, TypeError, ValueError, AttributeError) as e:
            log.info("No %s in the visual brief (%s).", make.__name__.lstrip("_"), type(e).__name__)
    try:
        lines.extend(_films(topic))
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as e:
        log.info("No film in the visual brief (%s).", type(e).__name__)
    return "\n".join(lines)
