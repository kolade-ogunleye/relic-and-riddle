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

ROOT = Path(__file__).resolve().parents[1]
OBELISK = {"value": 138.0, "unit": "ft", "dimension": "length", "subject": "Unfinished obelisk", "approximate": True}
ASWAN = "The obelisk would have stood between roughly 137 and 138 feet (41.75 to 42 m) tall."
SHAFT = {"value": 280.0, "unit": "ft", "dimension": "depth", "subject": "The shaft", "approximate": True}
SHAFT_NARRATION = "The shaft drops some 280 feet into the rock."


@pytest.fixture
def poster(monkeypatch):
    monkeypatch.setattr(graphics, "CLIP_SECONDS", 0.1)
    monkeypatch.setattr(graphics, "graded_frame", lambda *a, **k: None)


def _texts(tmp_path, fact, size, narration, floor=None) -> list[str]:
    out = tmp_path / f"{size[0]}x{size[1]}_{bool(narration)}_{floor}" / "graphics" / "graphic_scale.mp4"
    with refusal.collecting(), graphics.poster_only():
        graphics.render_scale(fact, out, width=size[0], height=size[1], drawing_floor=floor, narration=narration)
    side = json.loads(Path(str(out) + graphics.CONTRAST_SIDECAR).read_text(encoding="utf-8"))
    return [str(e.get("text")) for e in side.get("elements", []) if isinstance(e, dict) and e.get("text")]


@pytest.mark.parametrize("size", [(1080, 1920), (1920, 1080)], ids=["9x16", "16x9"])
def test_f1_the_scale_graphic_draws_the_runs_feet(tmp_path, poster, size):
    texts = _texts(tmp_path, OBELISK, size, ASWAN)
    joined = " | ".join(texts)
    assert any("ABOUT 138 FEET" in t for t in texts), joined            # the heading's figure (9:16 one row, 16:9 rows)
    assert "Unfinished obelisk: about 138 feet long." in texts or any("about 138 feet" in t for t in texts), joined
    assert "42 M" in texts, joined                                       # the narration writes "42 m": its form is M
    assert not [t for t in texts if " FT" in f" {t} " or t.endswith(" FT") or " ft" in f" {t} "], joined


def test_f1_the_revert_bites_without_the_decision(tmp_path, poster):
    """The same render without the narration (no run decision) draws the graphic's own FT: the literal FEET pin above
    fails when render_scale stops reading run_unit_forms."""
    texts = _texts(tmp_path, OBELISK, (1080, 1920), "")
    assert "ABOUT 138 FT LONG" in texts and not any("FEET" in t for t in texts)


def test_f1_a_depth_rulers_and_bracket_take_the_form(tmp_path, poster):
    texts = _texts(tmp_path, SHAFT, (1080, 1920), SHAFT_NARRATION)
    assert "ABOUT 280 FEET DEEP" in texts and "0 FEET" in texts, texts
    assert not any(t.endswith(" FT") or " FT " in t for t in texts), texts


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
    d = tmp_path / f"run_{abs(hash(str(rows))) % 10 ** 8}"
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
