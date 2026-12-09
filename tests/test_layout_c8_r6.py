"""Layout c8 round 6 (lander rulings on round 5): the Story copy budget (U-20: the body always drawn), the
then-and-now two-photo record (F9) and the 16:9 end screen's ink zone."""
import numpy as np
import pytest
from PIL import Image

from tests.test_layout_c8_r3 import SLIDE, _photo
from src import subject_region as sr


# U-20 (2026-12-08): the real hook bodies of Nazca 1796654372 and Richat 1796358116, withheld by round 6's budget
NAZCA_HOOK = {"kicker": "ANCIENT MYSTERY", "line1": "DRAWN ON EARTH", "line2": "SEEN FROM ABOVE",
              "body": "Massive geoglyphs stretch across Peru’s Nazca Desert."}
RICHAT_HOOK = {"kicker": "ORBITAL MYSTERY", "line1": "THE EYE", "line2": "OF THE SAHARA",
               "body": "Astronauts track a giant circular landmark across the Mauritanian desert."}


def test_the_story_copy_budget_never_withholds_the_body():
    from src import multi_format as mf
    # round 2 (lander ruling 4): the budget leaves the photograph its readable floor under the fallback edge
    assert mf.STORY_INK_FOOT == mf.VIDEO_HEIGHT - mf.STORY_BAR_FOOT - mf.STORY_PHOTO_FLOOR - mf.STORY_ZONE_GAP == 1056
    assert mf.story_copy_budget(1100, True) == {"budget": mf.STORY_INK_FOOT, "ink_foot": 1100, "body": "drawn",
                                                 "over_by": 0}
    assert mf.story_copy_budget(900, False)["body"] == "none"
    # the note only on the ruled fallback edge with the photograph under its floor: never on the real hooks
    assert mf.story_copy_budget(1100, True, "band_below_block")["over_by"] == 1100 - mf.STORY_INK_FOOT
    for hook_foot in (982, 1025):                     # Nazca 1796654372/1796698298, Richat 1796358116 (531-574 px)
        assert mf.story_copy_budget(hook_foot, True, "band_below_block")["over_by"] == 0


@pytest.mark.parametrize("slide", [SLIDE, NAZCA_HOOK, RICHAT_HOOK], ids=["derinkuyu", "nazca", "richat"])
def test_a_zoned_story_frame_draws_its_body_whole_and_the_band_reflows_under_it(tmp_path, slide):
    from src import multi_format as mf
    from src.multi_format import MultiFormatGenerator
    sr.clear_cache()
    p = _photo(tmp_path)
    _im, lay = MultiFormatGenerator()._render_story_frame(p, slide, 0, 2, {})      # the hook: its pointer drawn
    b, z = lay.meta["copy_budget"], lay.meta["zones"]
    assert b["body"] == "drawn" and lay.meta["body_drawn"] == " ".join(slide["body"].split())
    assert [e for e in lay.elements if e.get("name") == "body"] and not lay.problems()
    assert z["mode"] == "zoned" and z["band_top"] >= b["ink_foot"] + mf.STORY_ZONE_GAP
    # the photograph keeps the rows under the copy: never the 201 px strip copy_bottom's 470 edge left on Nazca
    assert z["construction"] == "copy_top" and mf.VIDEO_HEIGHT - mf.STORY_BAR_FOOT - z["band_top"] >= 400
    below = mf.VIDEO_HEIGHT - mf.STORY_BAR_FOOT - z["band_top"] < mf.STORY_PHOTO_FLOOR
    assert bool(b["over_by"]) == (z["fallback"] == "band_below_block" and below)


def test_the_release_check_holds_any_story_body_not_drawn_whole(tmp_path):
    import json

    from src.video_qa import QualityAuditor
    (tmp_path / "stories").mkdir()
    frame = tmp_path / "stories" / "story_01_hook.jpg"
    Image.new("RGB", (1080, 1920), (40, 40, 40)).save(frame)
    entry = {"frame": frame.name, "size": [1080, 1920], "text_box": [110, 300, 970, 900],
             "safe_box": [65, 269, 1015, 1248], "body_source": NAZCA_HOOK["body"], "body_drawn": "",
             "copy_budget": {"budget": 788, "ink_foot": 844, "ink_foot_with_body": 982, "body": "withheld",
                             "over_by": 0}}                                   # a round-6 record, as Nazca's
    (tmp_path / "stories" / "layout.json").write_text(json.dumps([entry]), encoding="utf-8")
    found = [i for i in QualityAuditor().audit_story_cards(tmp_path)["issues"] if i["type"] == "story_text_incomplete"]
    assert found and found[0]["severity"] == "major"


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
