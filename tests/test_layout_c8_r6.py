"""Layout c8 round 6 (lander rulings on round 5): the Story copy budget, the then-and-now two-photo record (F9) and the
16:9 end screen's ink zone."""
import numpy as np
from PIL import Image

from tests.test_layout_c8_r3 import SLIDE, _photo
from src import subject_region as sr


def test_the_story_copy_budget_draws_a_body_whole_or_withholds_it_whole():
    from src import multi_format as mf
    assert mf.STORY_INK_FOOT == mf.STORY_BAND_TOPS[0] - mf.STORY_ZONE_GAP
    under = mf.story_copy_budget(mf.STORY_INK_FOOT, 600)
    assert under["body"] == "drawn" and under["ink_foot"] == mf.STORY_INK_FOOT and under["over_by"] == 0
    over = mf.story_copy_budget(mf.STORY_INK_FOOT + 1, 700)
    assert over["body"] == "withheld" and over["ink_foot"] == 700 and over["ink_foot_with_body"] == mf.STORY_INK_FOOT + 1
    assert mf.story_copy_budget(900, None)["body"] == "none"
    assert mf.story_copy_budget(1100, 1000, zoned=False)["body"] == "drawn"        # zones off: the body is kept
    # over the budget only past the upper band edge (the ruled fallback)
    assert mf.story_copy_budget(1100, 1000)["over_by"] == 1000 - (mf.STORY_BAND_TOPS[-1] - mf.STORY_ZONE_GAP)


def test_a_zoned_story_frame_over_the_budget_withholds_its_body_and_lifts_the_band_edge(tmp_path, monkeypatch):
    from src import multi_format as mf
    from src.multi_format import MultiFormatGenerator
    sr.clear_cache()
    p = _photo(tmp_path)
    _im, lay = MultiFormatGenerator()._render_story_frame(p, SLIDE, 1, 3, {})
    b, z = lay.meta["copy_budget"], lay.meta["zones"]
    assert b["body"] == "withheld" and b["ink_foot_with_body"] > mf.STORY_INK_FOOT
    assert lay.meta["body_drawn"] == "" and lay.meta["body_source"]               # withheld whole, never cut
    assert not [e for e in lay.elements if e.get("name") == "body"]
    assert z["construction"] == "copy_top" and z["band_top"] == mf.STORY_BAND_TOPS[0]
    assert lay.meta["photo_credit"]["box"][3] <= z["band_top"]
    # restated 2026-12-02 (layout c8 r9, the test-only switch removed): the shipped Story copy budget applies;
    # a body that fits it is drawn whole on the same frame, which keeps copy_top at the upper edge.
    # Restated again 2026-12-02 (layout c8 r10, lander ruling on the blind A/B/C: the r9 restatement failed in CI):
    # with the credit's lines under it, even "Stone doors." passes the budget on this frame (ink foot 819 > 788,
    # measured); the same frame on a photograph that asks no credit draws it (foot 677)
    (tmp_path / "plain").mkdir()
    p2 = _photo(tmp_path / "plain", credited=False)
    _im, lay2 = MultiFormatGenerator()._render_story_frame(p2, dict(SLIDE, body="Stone doors."), 1, 3, {})
    b2 = lay2.meta["copy_budget"]
    assert b2["body"] == "drawn" and b2["ink_foot"] <= mf.STORY_INK_FOOT
    assert lay2.meta["body_drawn"] == lay2.meta["body_source"]
    assert lay2.meta["zones"]["construction"] == "copy_top" and lay2.meta["zones"]["band_top"] == mf.STORY_BAND_TOPS[0]


def test_a_withheld_body_is_not_a_shortened_text_on_the_release_check():
    import inspect

    from src import video_qa
    src = inspect.getsource(video_qa)
    assert 'budget.get("body") == "withheld" and not drawn' in src and "story_copy_over_budget" in src


def test_the_then_and_now_clip_records_both_panes_and_the_worse_one_is_measured():
    from src import then_now
    W, H = 1080, 1920
    groups = {"then": (141, 316, 400, 508), "now": (141, 850, 396, 1042)}
    rec = then_now.pane_records(groups, None, W, H)
    assert set(rec["panes"]) == {"then", "now"}
    for w, r in rec["panes"].items():
        pb = then_now.panel_box(w, W, H)
        sb = r["subject_box"]
        assert sb[0] >= pb[0] and sb[1] >= pb[1] and sb[2] <= pb[2] and sb[3] <= pb[3]   # the pane's own region
        assert r["text_boxes"] == [list(map(float, groups[w]))] and r["covered_share"] > 0
    assert rec["pane"] == max(rec["panes"], key=lambda w: rec["panes"][w]["covered_share"])
    assert rec["subject_box"] == rec["panes"][rec["pane"]]["subject_box"]
    mask = Image.new("L", (W, H), 0)                                              # a known subject: its box
    mask.paste(255, (600, 100, 900, 300))
    known = then_now.pane_records(groups, mask, W, H)["panes"]["then"]
    assert known["subject_box"] == [600.0, 100.0, 900.0, 300.0] and known["covered_share"] == 0.0


def test_the_wide_end_screen_draws_its_text_column_on_an_ink_zone_and_records_the_photo_zone():
    from src import brand, end_card
    ground = Image.fromarray((np.random.default_rng(1).random((1080, 1920, 3)) * 200 + 40).astype("uint8"))
    st: dict = {}
    frames = list(end_card.frames(ground, "SHARE THIS WITH SOMEONE", st))
    z = st["zones"]
    x = end_card.endscreen_ink_x(1920)
    assert z["ink_to_x"] == x == end_card.END_SCREEN_SLOTS["video"][0] - end_card.END_SCREEN_GAP
    rest = np.asarray(frames[-1].convert("RGB")).astype(int)
    col = rest[600:640, 40:80]                                                     # a calm patch of the column
    assert np.abs(col - np.array(brand.INK)).max() <= 3                            # INK at rest
    assert rest[:, 1500:].std() > 10                                               # the photograph beyond
    subj = sr.frame_region((1920, 1080), z["photo_zone"])
    rec = sr.layout_record(subj, (1920, 1080), [{"name": "title", "box": st["box"]}], None, ground="last_frame")
    sb, tb = rec["subject_box"], rec["text_boxes"][0]
    assert sb[0] >= x and tb[2] <= x                                                 # the text never on the region
