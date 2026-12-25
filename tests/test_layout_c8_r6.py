"""Layout c8 round 6 (lander rulings on round 5): the Story copy budget (U-20: the body always drawn), the
then-and-now two-photo record (F9) and the 16:9 end screen's ink zone."""
import numpy as np
from PIL import Image

from src import subject_region as sr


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
