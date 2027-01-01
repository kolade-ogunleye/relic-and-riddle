"""FX-INTEG review round 2 follow-ups G1 and G2 (the Reel's compact 9:16 scale graphic).

G1 (truth of the record): the compact scale's first layout recorded "the landmark's figure 60 FEET" as dropped on the
Colossi fact; the foot-band legend of its second layout then drew it, and the row stayed on the omission ledger, so the
review card and the release gate named a drawn figure as left out. A landmark's figure or name the delivered drawing
shows (on the drawing or in its legend) is taken back off the ledger; what is truly left out stays.

G2 (test gap): the refusal path. A compact scale whose landmark has no place beside it, on it or in the foot band is
refused with code scale_landmark_unnamed, after the foot-band pass was tried, and make_all holds it: nothing ships
unlabelled.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

# card_composition takes record_graphic when it is first imported: here, before a test replaces it, or every later test
# of the same process draws cards without a lineage record (CI 2026-12-25: test_qf25_cards_composed after this file)
from src import card_composition as card_composition
from src import graphics, lineage, refusal
from src.graphics import LayoutError
from omission_ledger import omission_ledger as omission_ledger  # autouse: the ledger round each test, as make_all


@pytest.fixture(autouse=True)
def _rushmore_head_drawable(monkeypatch):
    """Changed pin, r4 fixes C lander D1 (2026-12-19): the Mount Rushmore head is out of selection (it fails the
    likeness gate) but keeps its data and drawing; these rules are pinned on its sourced figure (the Colossi, 60 ft),
    so it is selectable here."""
    from src import reference_facts
    monkeypatch.setattr(reference_facts, "INACTIVE", frozenset())

# The Colossi dev run 1792952878's verified_script: its scale_fact as recorded, and its narration's height sentence
COLOSSI = {"value": 60.0, "unit": "ft", "dimension": "height", "subject": "Colossi of Memnon", "approximate": False}
COLOSSI_NARRATION = ("Reaching a total height of 60 feet (18 m) including their 13-foot (4 m) pedestals, each colossus "
                     "weighs an estimated 720 tons.")


@pytest.fixture
def poster(monkeypatch):
    monkeypatch.setattr(graphics, "CLIP_SECONDS", 0.1)
    monkeypatch.setattr(graphics, "graded_frame", lambda *a, **k: None)


def _draw(tmp_path: Path, fact: dict, narration: str, size=(1080, 1920)) -> tuple[list[dict], list[dict]]:
    out = tmp_path / f"{size[0]}x{size[1]}" / "graphics" / "graphic_scale.mp4"
    with refusal.collecting() as rows, graphics.poster_only():
        graphics.render_scale(fact, out, width=size[0], height=size[1], narration=narration)
    side = json.loads(Path(str(out) + graphics.CONTRAST_SIDECAR).read_text(encoding="utf-8"))
    return [e for e in side.get("elements", []) if isinstance(e, dict) and e.get("text")], list(rows)


def test_g1_the_colossi_ledger_never_names_the_drawn_landmark_figure_as_omitted(tmp_path, poster):
    elements, rows = _draw(tmp_path, COLOSSI, COLOSSI_NARRATION)
    texts = {str(e.get("name")): str(e.get("text")) for e in elements}
    # the delivered drawing names the landmark in its foot-band legend, with its figure
    assert texts.get("ref_name0") == "MOUNT RUSHMORE HEAD" and texts.get("ref_label") == "60 FEET", texts
    omitted = [r["omitted"] for r in rows]
    assert "the landmark's figure 60 FEET" not in omitted, omitted
    assert not any(o.startswith("the landmark ") for o in omitted), omitted
    # what the drawing truly leaves out stays recorded: the referent note's "CARVED HEAD HEIGHT"
    assert "the referent note MOUNT RUSHMORE HEAD, CARVED HEAD HEIGHT" in omitted, omitted


def test_g1_make_all_hands_the_review_card_only_true_omissions(tmp_path, poster, monkeypatch):
    monkeypatch.setattr(lineage, "record_graphic", lambda *a, **k: None)   # poster mode writes no clip to record
    payload = {"scale_fact": dict(COLOSSI), "narration_script": COLOSSI_NARRATION}
    with graphics.poster_only():
        graphics.make_all(payload, {}, tmp_path / "graphics")
    holds = payload.get("layout_holds") or []
    assert [h.get("omitted") for h in holds] == ["the referent note MOUNT RUSHMORE HEAD, CARVED HEAD HEIGHT"], holds


def test_g1_a_figure_drawn_by_another_plate_does_not_withdraw_the_landmarks_row():
    """Only the landmark's own plates withdraw its row: the subject block's "60 FEET" is another quantity."""
    class P:
        def __init__(self, text):
            self.text = text
    fig = graphics.landmark_text("Mount Rushmore head", 60.0, "ft")   # the row's words, as the renderer writes them
    with refusal.collecting() as rows:
        refusal.omit("scale x", f"the landmark's figure {fig}", "r", "no place")
        graphics.withdraw_drawn_landmark("scale x", [("block_label", P(fig)), ("ref_name0", P("OTHER"))],
                                         "Mount Rushmore head", 60.0, "ft")
        assert [r["omitted"] for r in rows] == [f"the landmark's figure {fig}"]
        graphics.withdraw_drawn_landmark("scale x", [("ref_label", P(fig))], "Mount Rushmore head", 60.0, "ft")
        assert rows == []


SYNTHETIC = {
    "height": {"value": 200.0, "unit": "ft", "dimension": "height", "subject": "Test tower", "approximate": True},
    "depth": {"value": 300.0, "unit": "m", "dimension": "depth", "subject": "Test shaft", "approximate": True},
}


@pytest.fixture
def no_landmark_place(monkeypatch):
    """No place names the landmark: not beside or on the drawing (referent_block), nor in a legend (slide_legend, the
    shaft's and the foot band's). Records the passes the legend was tried in."""
    tried: list[float] = []

    def no_block(ground, fig_text, *a, **k):
        return None, [], None, {"reason": "test: no clear place"}

    def no_legend(ground, name, figure, f_name, f_fig, x, line_y, floor_y, *a, **k):
        tried.append(line_y)
        return None
    monkeypatch.setattr(graphics, "referent_block", no_block)
    monkeypatch.setattr(graphics, "slide_legend", no_legend)
    return tried


@pytest.mark.parametrize("kind", ["height", "depth"])
def test_g2_a_compact_scale_whose_landmark_has_no_place_is_refused(tmp_path, poster, no_landmark_place, kind):
    out = tmp_path / "graphics" / "graphic_scale.mp4"
    with refusal.collecting(), graphics.poster_only(), pytest.raises(LayoutError) as got:
        graphics.render_scale(SYNTHETIC[kind], out, width=1080, height=1920, narration="")
    assert got.value.code == "scale_landmark_unnamed", got.value
    assert "foot band" in str(got.value)
    assert no_landmark_place, "the foot-band legend pass was never tried"
    assert not out.exists() and not Path(str(out) + graphics.CONTRAST_SIDECAR).exists()


@pytest.mark.parametrize("kind", ["height", "depth"])
def test_g2_make_all_holds_the_unnamed_landmark_and_ships_nothing(tmp_path, poster, no_landmark_place, monkeypatch,
                                                                    kind):
    monkeypatch.setattr(lineage, "record_graphic", lambda *a, **k: None)
    payload = {"scale_fact": dict(SYNTHETIC[kind]), "narration_script": ""}
    with graphics.poster_only():
        made = graphics.make_all(payload, {}, tmp_path / "graphics")
    assert not any(Path(p).name.startswith("graphic_scale") for p in made), made
    held = [h for h in payload.get("layout_holds") or [] if h.get("deck") == "graphics/scale"]
    assert [h.get("code") for h in held] == ["scale_landmark_unnamed"], payload.get("layout_holds")
    assert not list((tmp_path / "graphics").glob("graphic_scale*")), list((tmp_path / "graphics").iterdir())


def test_g2_the_16x9_drawing_is_not_refused_for_its_landmark(tmp_path, poster, no_landmark_place):
    """The refusal is the compact Reel form's: the wide drawing states the landmark in its line of meaning."""
    elements, rows = _draw(tmp_path, SYNTHETIC["height"], "", size=(1920, 1080))
    assert any(str(e.get("name")).startswith("meaning") for e in elements), elements


def test_the_final_legend_shows_the_entire_person_note_even_after_the_first_layout_failed(tmp_path, poster):
    tree = {"value": 13.0, "unit": "ft", "dimension": "height", "subject": "Sanxingdui bronze tree",
            "approximate": True}
    out = tmp_path / "graphics" / "graphic_scale.mp4"
    with refusal.collecting() as rows, graphics.poster_only():
        graphics.render_scale(tree, out, evidence=[],
                              narration="One bronze tree stands about 13 feet, or 396 centimetres, tall.")
    side = json.loads(Path(str(out) + graphics.CONTRAST_SIDECAR).read_text(encoding="utf-8"))
    visible = {e["name"]: e["text"] for e in side["elements"] if isinstance(e, dict) and e.get("text")}
    assert visible["ref_name0"] == "U.S. ADULT MAN"
    assert visible["ref_label"] == "ABOUT 5 FEET 9 INCHES"
    omitted = {r["omitted"] for r in rows}
    assert "the referent note U.S. ADULT MAN" not in omitted
    assert "the derived figure about 2 times" in omitted


def test_only_a_complete_visible_note_on_this_scales_own_plates_is_restored():
    from types import SimpleNamespace

    label = "U.S. adult man"
    note = "the referent note U.S. ADULT MAN"
    full = SimpleNamespace(text="U.S. ADULT MAN")
    with refusal.collecting() as rows:
        refusal.omit("scale x", note, "r", "no place")
        refusal.omit("scale y", note, "r", "no place")
        refusal.omit("scale x", note + ", STANDING HEIGHT", "r", "no place")
        unrelated = [("subject_name", full), ("ref_name0", SimpleNamespace(text=full.text, empty=True))]
        graphics.withdraw_drawn_landmark("scale x", unrelated, label, 5.75, "ft")
        assert len(rows) == 3
        legend = [("ref_note0", SimpleNamespace(text="U.S.")), ("ref_note1", SimpleNamespace(text="ADULT MAN"))]
        graphics.withdraw_drawn_landmark("scale x", legend, label, 5.75, "ft")
        assert [(r["surface"], r["omitted"]) for r in rows] == [
            ("scale y", note), ("scale x", note + ", STANDING HEIGHT")]
