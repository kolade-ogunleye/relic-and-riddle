"""Freeze cycle 8, stream CAPTYPE, fix round F1 (re-review r3, lander ruling 2026-12-02): the scale graphic reads the
run's unit decision.

The scale-comparison graphic (graphics.render_scale, also the carousel's scale slide) drew "ABOUT 138 FT LONG" on the
Aswan run whose narration, captions, number card and cover say FEET. It now takes the narration and draws every unit
token through typography.run_unit_forms (graphics.scale_run_form); the drawn-figure gate reads a spelled length unit
as its abbreviation, with no rule changed. Expectations are literal strings (R11 ruling: a pin computed with the
function under test cannot fail).
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from src import figure_gate, graphics, multi_format, refusal
from omission_ledger import omission_ledger  # noqa: F401


@pytest.fixture(autouse=True)
def _rushmore_head_drawable(monkeypatch):
    """Changed pin, r4 fixes C lander D1 (2026-12-19): the Mount Rushmore head is out of selection (it fails the
    likeness gate) but keeps its data and drawing; these rules are pinned on its sourced figure (the Colossi, 60 ft),
    so it is selectable here."""
    from src import reference_facts
    monkeypatch.setattr(reference_facts, "INACTIVE", frozenset())

ROOT = Path(__file__).resolve().parents[1]
OBELISK = {"value": 138.0, "unit": "ft", "dimension": "length", "subject": "Unfinished obelisk", "approximate": True}
ASWAN = "The obelisk would have stood between roughly 137 and 138 feet (41.75 to 42 m) tall."
SHAFT = {"value": 280.0, "unit": "ft", "dimension": "depth", "subject": "The shaft", "approximate": True}
SHAFT_NARRATION = "The shaft drops some 280 feet into the rock."


@pytest.fixture
def poster(monkeypatch):
    monkeypatch.setattr(graphics, "CLIP_SECONDS", 0.1)
    monkeypatch.setattr(graphics, "graded_frame", lambda *a, **k: None)


def _texts(tmp_path, fact, size, narration, floor=None, axis=False) -> list[str]:
    out = tmp_path / f"{size[0]}x{size[1]}_{bool(narration)}_{floor}" / "graphics" / "graphic_scale.mp4"
    with refusal.collecting(), graphics.poster_only():
        graphics.render_scale(fact, out, width=size[0], height=size[1], drawing_floor=floor, narration=narration)
    side = json.loads(Path(str(out) + graphics.CONTRAST_SIDECAR).read_text(encoding="utf-8"))
    # the ruler's tick marks are axis labels (lander ruling on F1: exempt, short form); the stated figures are the rest
    return [str(e.get("text")) for e in side.get("elements", []) if isinstance(e, dict) and e.get("text")
            and (axis or not str(e.get("name") or "").startswith("ruler"))]


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)], ids=["9x16", "16x9"])
def test_f1_the_scale_graphic_draws_the_runs_feet(tmp_path, poster, size):
    texts = _texts(tmp_path, OBELISK, size, ASWAN)
    joined = " | ".join(texts)
    assert any("ABOUT 138 FEET" in t for t in texts), joined            # the heading's figure (9:16 one row, 16:9 rows)
    if size[0] > size[1]:   # FX-MOTION round 4: the Reel's compact scale leaves the line of meaning to the narration
        assert "Unfinished obelisk: about 138 feet long." in texts or any("about 138 feet" in t for t in texts), joined
    else:
        assert not any("about 138 feet" in t for t in texts), joined
    if size[0] > size[1]:   # the conversion line (round 4: not on the Reel's compact form)
        assert "42 M" in texts, joined                                   # the narration writes "42 m": its form is M
    assert not [t for t in texts if " FT" in f" {t} " or t.endswith(" FT") or " ft" in f" {t} "], joined


def test_f1_the_revert_bites_without_the_decision(tmp_path, poster):
    """The same render without the narration (no run decision) draws the graphic's own FT: the literal FEET pin above
    fails when render_scale stops reading run_unit_forms."""
    texts = _texts(tmp_path, OBELISK, (1080, 1920), "")
    assert "ABOUT 138 FT LONG" in texts and not any("FEET" in t for t in texts)


def test_f1_a_depth_heading_takes_the_form_and_its_ruler_keeps_its_axis_labels(tmp_path, poster):
    """Lander ruling on F1 (2026-12-02): the ruler's tick marks (zero, steps, the floor mark) are axis labels, exempt
    as the map scale bar is; the stated figures follow the run."""
    texts = _texts(tmp_path, SHAFT, (1080, 1920), SHAFT_NARRATION, axis=True)
    assert "ABOUT 280 FEET DEEP" in texts and "0 FT" in texts, texts
    assert "0 FEET" not in texts, texts


def test_f1_the_ruler_marks_are_axis_labels_in_the_short_form():
    assert graphics.height_ruler(60.0, "FT")[0] == (0.0, "0 FT")
    tok = graphics._SCALE_FORMS.set({("length", "imperial", "ft"): ("foot", "feet")})
    try:
        assert graphics.height_ruler(60.0, "FT")[0] == (0.0, "0 FT")
        assert graphics._depth_ruler(280.0, "ABOUT ", "FT")[-1][1] == "ABOUT 280 FT"
        assert graphics.scale_run_form("ABOUT 280 FT DEEP") == "ABOUT 280 FEET DEEP"
    finally:
        graphics._SCALE_FORMS.reset(tok)


COLOSSI = {"value": 60.0, "unit": "ft", "dimension": "height", "subject": "Colossi of Memnon", "approximate": False}
COLOSSI_NARRATION = "Each statue rises some 60 feet above the plain."


def test_f1_the_landmark_figure_steps_down_before_the_comparison_is_withheld(tmp_path, poster):
    """Colossi 1792952878 9:16 (lander ruling on F1): "60 FEET" found no clear place at 28 px and the comparison was
    withheld; stepped down its ladder (27 px, the label floor) it is placed and the comparison is drawn, as at base."""
    texts = _texts(tmp_path, COLOSSI, (1080, 1920), COLOSSI_NARRATION)
    # FX-MOTION round 4 (lander ruling) / FX-INTEG R4-1: the Reel's compact drawing names its landmark with its figure
    # on the drawing (no line of meaning): "Mount Rushmore head" and "60 feet" are still found there
    assert any("MOUNT RUSHMORE HEAD" in t.upper() for t in texts), texts
    # the landmark's figure (the block's own "60 FEET" repeated the heading's and is not drawn twice: round 5 ruling)
    assert "60 FEET" in texts and "60 FEET TALL" in texts, texts


def test_f1_the_carousel_drawing_takes_the_form(tmp_path, poster):
    texts = _texts(tmp_path, OBELISK, (920, 1000), ASWAN, floor=graphics.diagram_label_floor(1080))
    assert texts and not any(t.endswith(" FT") or " FT " in t for t in texts), texts
    assert any("FEET" in t for t in texts), texts


def test_f1_the_carousel_slide_passes_the_narration(tmp_path, monkeypatch):
    seen = {}

    def spy(spec, out, **kw):
        seen.update(kw)
        return None
    monkeypatch.setattr(graphics, "render_scale", spy)
    stale = tmp_path / "graphics" / "graphic_scale.jpg"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"")
    multi_format.current_poster(tmp_path, stale, {"scale_fact": OBELISK, "narration_script": ASWAN})
    assert seen.get("narration") == ASWAN


def test_f1_every_render_scale_call_passes_the_narration():
    """Construction guard: no caller in src draws the scale graphic without the run's narration."""
    calls = []
    for path in (ROOT / "src").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                f = node.func
                name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
                if name == "render_scale":
                    calls.append((path.name, node.lineno, {k.arg for k in node.keywords}))
    assert len(calls) >= 3, calls
    assert all("narration" in kws for _p, _l, kws in calls), calls


def _gate(tmp_path, fact, rows, narration):
    d = tmp_path / f"run_{len(list(tmp_path.glob('run_*')))}"
    (d / "graphics").mkdir(parents=True)
    els = [{"name": n, "text": t, "planned": 7.0} for n, t in rows]
    (d / "graphics" / "graphic_scale.mp4.contrast.json").write_text(json.dumps({"elements": els}), encoding="utf-8")
    return figure_gate.check_run(d, {"scale_fact": fact, "narration_script": narration})


def test_f1_the_gate_reads_a_spelled_unit_and_keeps_every_rule(tmp_path):
    ok = _gate(tmp_path, SHAFT, [("figure", "ABOUT 280 FEET DEEP"), ("figure_metric", "85 METERS"),
                                 ("ruler0", "0 FEET")], SHAFT_NARRATION)
    assert ok["faults"] == [] and ok["judged"] >= 2, ok
    bare = _gate(tmp_path, SHAFT, [("figure", "280 FEET DEEP")], SHAFT_NARRATION)   # the hedge dropped
    assert any("graphic_scale.mp4 (figure)" in f for f in bare["faults"]), bare
    wrong = _gate(tmp_path, SHAFT, [("figure", "ABOUT 290 FEET DEEP")], SHAFT_NARRATION)   # not the signed value
    assert wrong["faults"], wrong


def test_f1_an_unsigned_spelled_figure_still_fails_the_gate(tmp_path):
    """Lander ruling on F1: the spelled-unit reader makes the gate see more, never less. A spelled figure that no
    signed value states fails exactly as its abbreviation does; the hedge and the unit are still required."""
    for drawn in ("ABOUT 290 FEET DEEP", "ABOUT 88 METRES", "ABOUT 280 METERS DEEP"):
        res = _gate(tmp_path, SHAFT, [("figure", drawn)], SHAFT_NARRATION)
        assert any("graphic_scale.mp4 (figure)" in f for f in res["faults"]), (drawn, res)
    short = _gate(tmp_path, SHAFT, [("figure", "ABOUT 290 FT DEEP")], SHAFT_NARRATION)
    spelled = _gate(tmp_path, SHAFT, [("figure", "ABOUT 290 FEET DEEP")], SHAFT_NARRATION)
    assert len(short["faults"]) == len(spelled["faults"]) >= 1


def test_f1_the_gate_parses_spelled_lengths_as_their_abbreviation():
    assert figure_gate.drawn_quantities("ABOUT 138 FEET") == [(138.0, True, "ft", "ABOUT 138 FEET")]
    assert figure_gate.drawn_quantities("42 METRES")[0][2] == "m"
    assert figure_gate.drawn_quantities("6 INCHES")[0][2] == "in"
    assert figure_gate.drawn_numbers("15 FEET 6 INCHES") == [15.5]
    # a landmark figure drawn spelled is judged against its reference exactly as its abbreviation is
    from src.reference_facts import references
    lib = next(r for r in references() if "Liberty" in str(r.get("label")))
    for drawn in ("305 FEET", "ABOUT 305 FEET", "ABOUT 999 FEET"):
        short = drawn.replace("FEET", "FT")
        assert figure_gate.landmark_faults(drawn, lib) == [f.replace(repr(short), repr(drawn))
                                                           for f in figure_gate.landmark_faults(short, lib)]
    assert figure_gate.landmark_faults("ABOUT 999 FEET", lib)                # still refused
