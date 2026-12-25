"""Freeze cycle 8, stream CAPTYPE, round 11b-2 (lander ruling R11, 2026-12-02): one unit form per run across surfaces.

Tunguska drew "OVER 830 SQUARE MILES" on the cover and "EST. >830 SQ MI" on the number card: each surface drew the
unit token its own source field carried. ONE place now decides the run's form per unit (typography.run_unit_forms,
from the narration the captions and the YouTube description draw word for word) and every drawn path reads it: the
still copy (typography.spoken_units), the posted text (publishable.run_units: title, caption, first comment, YouTube
title and description, the carousel caption) and the companion manifest (multi_format).
"""
from __future__ import annotations

import pytest

from src import publishable, typography

TUNGUSKA = ("In 1908 a blast over Siberia flattened more than 830 square miles of forest, felling trees 200 feet "
            "tall as far as the eye could see.")
GOL = "Could a whisper travel across an estimated 144-foot (44 m) masonry dome?"


def _forms(text: str) -> set[tuple[tuple, str]]:
    """(unit, abbr|spelled) for every figure drawn in `text`."""
    out = set()
    for m in typography._FIGURE.finditer(text):
        key = typography.unit_key(m.group("unit"))
        if key:
            tok = " ".join(m.group("unit").lower().split())
            out.add((key, "abbr" if tok in typography._ABBREVIATED else "spelled"))
    return out


def test_r11_the_run_form_is_the_narrations():
    forms = typography.run_unit_forms(TUNGUSKA)
    assert forms[("area", "imperial", "sq mi")] == ("square mile", "square miles")
    assert forms[("length", "imperial", "ft")] == ("foot", "feet")
    gol = typography.run_unit_forms(GOL)
    assert gol[("length", "imperial", "ft")] == ("foot", "feet") and gol[("length", "metric", "m")] == "m"
    assert typography.run_unit_forms("") == {}


@pytest.mark.parametrize("narration, drawn, want", [
    (TUNGUSKA, "EST. >830 SQ MI", "EST. >830 SQUARE MILES"),          # the number card's signed value
    (TUNGUSKA, "Est. >830 sq mi", "Est. >830 square miles"),
    (TUNGUSKA, "830 Sq Mi", "830 Square Miles"),                     # a title's case
    (TUNGUSKA, "OVER 830 SQUARE MILES", "OVER 830 SQUARE MILES"),
    (GOL, "EST. 144 FT (44 METERS)", "EST. 144 FEET (44 M)"),
    (GOL, "THE 144-FT DOME", "THE 144-FOOT DOME"),                    # singular before a noun
    (GOL, "1 ft", "1 foot"),
    (TUNGUSKA, "25 mi", "25 miles"),                                 # a unit the narration does not write: spelled
    (TUNGUSKA, "5 KM", "5 KILOMETERS"),
    ("It sank 5 kilometres down.", "2,150 sq km", "2,150 square kilometres"),   # in the narration's spelling
    (TUNGUSKA, "2,150 square kilometres", "2,150 square kilometres"),          # spelled already: left as written
])
def test_r11_every_still_draws_the_run_form(narration, drawn, want):
    assert typography.spoken_units(drawn, narration) == want


def test_r11_one_place_decides_for_every_surface():
    """The still path and the posted text read the same decision: a run's surfaces draw one form per unit."""
    payload = {"narration_script": TUNGUSKA, "title": "The 830 Sq Mi Blast", "caption": "Over 830 sq mi flattened.",
               "first_comment": "Would 830 square miles surprise you?", "youtube_title": "830 SQ MI of forest",
               "description": "Over 830 sq mi.", "hashtags": [], "carousel_caption": ""}
    meta = publishable.envelope_metadata(payload, None, {"on": False})
    stills = [typography.spoken_units(t, TUNGUSKA) for t in ("EST. >830 SQ MI", "830 SQUARE MILES", "830 sq mi")]
    texts = [TUNGUSKA, meta["title"], meta["caption"], meta["first_comment"], meta["youtube_title"],
             meta["description"], publishable.carousel_base(payload, []), *stills]
    forms = set().union(*(_forms(t) for t in texts))
    assert forms == {(("area", "imperial", "sq mi"), "spelled"), (("length", "imperial", "ft"), "spelled")}, forms


def test_r11_the_still_path_reads_the_run_decision(monkeypatch):
    """Revert guard: the decision is read, not re-made per surface. Pointing run_unit_forms at another form moves
    every surface with it (the still path and the posted text both)."""
    monkeypatch.setattr(typography, "run_unit_forms", lambda narration: {("area", "imperial", "sq mi"): "sq mi"})
    assert typography.spoken_units("830 SQUARE MILES", TUNGUSKA) == "830 SQ MI"
    assert publishable.run_units({"narration_script": TUNGUSKA})("830 square miles") == "830 sq mi"


def test_r11_the_number_card_draws_one_form_in_both_ratios(monkeypatch):
    """The 16:9 number card converted its figure without the narration, so a unit the voice abbreviates ("(44 m)")
    drew spelled there and abbreviated on 9:16. Both ratios now draw the run's form."""
    from src import graphics, number_card
    drawn = {}
    monkeypatch.setattr(graphics, "_stat_clip", lambda cards, plans, bg, out, n, w, h: drawn.setdefault((w, h), [
        c["value"] for c in cards]) and out)
    monkeypatch.setattr(number_card, "render", lambda card, out, photo, w, h: drawn.setdefault((w, h), [
        card["value"]]) and out)
    cards = [{"value": "Est. 144 ft (44 meters)", "label": "External dome diameter"}]
    for size in ((1080, 1920), (1920, 1080)):
        graphics.render_stat_cards(cards, graphics.Path("x.mp4"), None, *size, narration=GOL)
    assert drawn[(1080, 1920)] == drawn[(1920, 1080)] == ["Est. 144 feet (44 m)"], drawn


def test_r11_the_16x9_number_card_reads_the_narration(monkeypatch):
    """Lander ruling on round 11b-2: the 16:9 pass-through must bite. The narration spells POUNDS; without it the
    variant rule alone would draw LB. The 16:9 card converts its figure once, with the run's narration."""
    from src import graphics, number_card
    drawn = {}
    monkeypatch.setattr(graphics, "_stat_clip", lambda cards, plans, bg, out, n, w, h: drawn.setdefault((w, h), [
        c["value"] for c in cards]) and out)
    monkeypatch.setattr(number_card, "render", lambda card, out, photo, w, h: drawn.setdefault((w, h), [
        card["value"]]) and out)
    narration = "The panels held over 13,000 pounds of amber."
    for size in ((1080, 1920), (1920, 1080)):
        graphics.render_stat_cards([{"value": "Est. >13,000 lbs", "label": "Amber"}], graphics.Path("x.mp4"), None,
                                   *size, narration=narration)
    assert drawn[(1920, 1080)] == drawn[(1080, 1920)] == ["Est. >13,000 pounds"], drawn
