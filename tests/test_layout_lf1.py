"""Layout post-merge fix row LF1 (lander ruling on the early read, 2026-12-02): the deck's band tops, the photo
window's top edge, and the Story body the copy budget withholds, recorded."""
from tests.test_layout_c8_r3 import SLIDE, _photo
from src import subject_region as sr


def test_a_story_body_the_budget_withholds_is_on_the_open_omissions_ledger_once(tmp_path):
    from src import refusal
    from src.multi_format import STORY_BUDGET_RULE, MultiFormatGenerator
    sr.clear_cache()
    p = _photo(tmp_path)
    gen = MultiFormatGenerator()
    with refusal.collecting() as rows:
        _im, lay = gen._render_story_frame(p, SLIDE, 1, 3, {})
        gen._render_story_frame(p, SLIDE, 1, 3, {})          # drawn again in the same round: no second row
    assert lay.meta["copy_budget"]["body"] == "withheld"
    mine = [r for r in rows if r["rule"] == STORY_BUDGET_RULE]
    assert len(mine) == 1
    assert mine[0]["surface"] == "Story frame 2" and mine[0]["omitted"] == lay.meta["body_source"]
    assert mine[0]["drawn"] is True and "copy budget" in mine[0]["reason"]


def test_a_drawn_body_records_nothing_and_no_open_ledger_never_refuses_the_frame(tmp_path):
    from src import refusal
    from src.multi_format import STORY_BUDGET_RULE, MultiFormatGenerator, record_story_body_withheld
    sr.clear_cache()
    p = _photo(tmp_path, credited=False)
    with refusal.collecting() as rows:
        _im, lay = MultiFormatGenerator()._render_story_frame(p, dict(SLIDE, body="Stone doors."), 1, 3, {})
    assert lay.meta["copy_budget"]["body"] == "drawn"
    assert not [r for r in rows if r["rule"] == STORY_BUDGET_RULE]
    (tmp_path / "c").mkdir()
    _im, lay2 = MultiFormatGenerator()._render_story_frame(_photo(tmp_path / "c"), SLIDE, 1, 3, {})  # no ledger
    payload: dict = {}
    row = record_story_body_withheld(payload, 2, lay2.meta)
    record_story_body_withheld(payload, 2, lay2.meta)
    assert row is not None and payload["layout_holds"] == [row]          # the run's ledger: once, for the card


def test_the_review_card_keeps_story_omissions_when_packaging_reuses_frames(db, tmp_path, monkeypatch, curated_payload):
    from copy import deepcopy

    from main import PipelineCoordinator
    from src import multi_format as mf
    from src.telegram_bot import layout_hold_lines
    from tests.test_qf65c_illustration_stills import _make_run

    photo = _photo(tmp_path)
    monkeypatch.setattr(PipelineCoordinator, "_prepare_images", staticmethod(lambda media, hero, run: (media, hero, 0)))
    script = dict(curated_payload, story_slides=[SLIDE, SLIDE], caption="Story.", topic_id="01_topic")
    first = deepcopy(script)
    _make_run(db, tmp_path, monkeypatch, first, [photo], photo)
    expected = [row for row in first["layout_holds"] if row.get("rule") == mf.STORY_BUDGET_RULE]
    assert [row["slide"] for row in expected] == [1, 2]
    assert all(row["omitted"] == SLIDE["body"] for row in expected)

    # Resume the same run. Its stored JPEGs must be reused and its card must still say what was withheld and why.
    monkeypatch.setattr(db, "create_run", lambda *args: None)
    def unexpected_draw(*args, **kwargs):
        raise AssertionError("the Story should be read from the packaging cache")
    monkeypatch.setattr(mf.MultiFormatGenerator, "generate_story_sequence", unexpected_draw)
    resumed = deepcopy(script)
    _make_run(db, tmp_path, monkeypatch, resumed, [photo], photo)
    actual = [row for row in resumed.get("layout_holds", []) if row.get("rule") == mf.STORY_BUDGET_RULE]
    assert actual == expected
    for row, line in zip(expected, layout_hold_lines(actual), strict=True):
        assert row["omitted"] in line and row["reason"] in line


# ---------------------------------------------------------------- item 1: two band tops per ratio, by construction
GEN_CARD_ONE = {"heading": "Global heritage", "body": "Named one of the top hundred heritage sites in 2022."}


def _deck_slide(tmp_path, archetype, card, facebook=False):
    from src.multi_format import MultiFormatGenerator
    sr.clear_cache()
    p = _photo(tmp_path)
    return MultiFormatGenerator()._render_carousel_slide(archetype, p, p, card, 3, 7, {}, "", facebook,
                                                          subject="SUBJECT")


def _top(lay):
    return min(b[1] for b in lay.meta["layout_record"]["text_boxes"] if b[1] > 300)


import pytest  # noqa: E402


@pytest.mark.parametrize("archetype", ["immersive", "editorial_split"])
@pytest.mark.parametrize("facebook", [False, True])
def test_a_one_line_slide_takes_the_second_band_position_with_no_empty_ink_band(tmp_path, archetype, facebook):
    # Richat s06 (immersive, zoned) and Nazca s05 (editorial split): a one-line heading's kicker line sits 8 px under
    # the second position; the photograph stood at the first over an empty ink band (a third band top)
    from src.multi_format import MultiFormatGenerator as G
    px = G._px(1440)
    _im, lay = _deck_slide(tmp_path, archetype, GEN_CARD_ONE, facebook)
    z = lay.meta["zones"]
    first = px(G.SPLIT_PHOTO_H)      # one split height for both copies (lander ruling on LF1)
    assert z["mode"] in ("zoned", "split") and z["fallback"] is None
    assert z["band_top"] == first + px(G.ZONE_STEP)
    # the type under the band edge at the same offset on both copies
    assert 0 <= _top(lay) - z["band_top"] <= px(48)


def test_a_body_longer_than_the_frame_lifts_the_band_to_the_other_kicker_line(tmp_path):
    # Aswan s04: a four-line body under a one-line heading lifted the band by its overflow (kicker 1025, between the
    # deck's two kicker lines); the lift is whole display-line pitches, so the kicker lands on the two-line frame's
    from src.multi_format import MultiFormatGenerator as G
    long = dict(GEN_CARD_ONE, body="Surveys place the completed length between roughly 137 and 138 feet, drawn to "
                                   "scale beside the Statue of Liberty, ground to torch tip, as the quarry shows it.")
    _im, two = _deck_slide(tmp_path, "editorial_split", {"heading": "Unmatched weight of stone",
                                                          "body": "Calculations range from 1,090 tonnes."})
    (tmp_path / "b").mkdir()
    _im, lay = _deck_slide(tmp_path / "b", "editorial_split", long)
    b = lay.meta["baselines"]
    assert b.get("lift") == 1 and two.meta["baselines"]["heading_lines"] == 2
    assert b["kicker"] == two.meta["baselines"]["kicker"]
    assert lay.meta["zones"]["band_top"] == G._px(1440)(G.SPLIT_PHOTO_H)


# ---------------------------------------------------------------- item 2: the photo window's top edge
def _hard_rows(im, y0=40, y1=900):
    import numpy as np
    a = np.asarray(im.convert("L"), np.float32)
    frac = (np.abs(np.diff(a, axis=0)) > 30).mean(axis=1)
    return [y for y in range(y0, y1) if frac[y] >= 0.8]


def test_a_facebook_interior_photo_window_starts_at_the_canvas_top(tmp_path):
    # Richat FB 03-07: no masthead on a Facebook interior slide, yet its window started under the masthead's box (y 151)
    # on a hard full-width edge under an empty ink band
    im, lay = _deck_slide(tmp_path, "editorial_split", GEN_CARD_ONE, facebook=True)
    assert lay.meta["layout_record"]["photo"]["out_box"][1] == 0
    assert _hard_rows(im) == []


def test_an_instagram_window_under_the_masthead_fades_in_from_the_band_ink(tmp_path):
    # a guard, not a revert test: an Instagram window under the masthead's band shows no hard edge (the masthead's own
    # top-edge ground softens it; a fade-in ramp was built and removed as unneeded: its revert failed no test, and
    # Aswan IG 07 measures 52 % of the width at y 151, under the ruled 80 %)
    import numpy as np
    from PIL import Image

    from src.multi_format import MultiFormatGenerator
    sr.clear_cache()
    folder = tmp_path / "topic"
    folder.mkdir()
    Image.fromarray(np.full((1200, 2000, 3), 235, np.uint8)).save(folder / "p.jpg")
    im, lay = MultiFormatGenerator()._render_carousel_slide("editorial_split", folder / "p.jpg", folder / "p.jpg",
                                                            GEN_CARD_ONE, 3, 7, {}, "", False, subject="SUBJECT")
    top = int(lay.meta["layout_record"]["photo"]["out_box"][1])
    assert top > 0
    assert _hard_rows(im) == []


def test_both_copies_put_a_one_line_kicker_at_one_offset_under_its_band_edge(tmp_path):
    # lander ruling on LF1: the Facebook one-line type stood 241 px under its 927 edge (Instagram: 8 px under 1080);
    # the mark is the same offset within 8 px on both copies
    offs = []
    for fb in (False, True):
        (tmp_path / str(fb)).mkdir()
        _im, lay = _deck_slide(tmp_path / str(fb), "editorial_split", GEN_CARD_ONE, fb)
        offs.append(_top(lay) - lay.meta["zones"]["band_top"])
    assert abs(offs[0] - offs[1]) <= 8


# ------------------------------------------- LF1 review S1-1: the Facebook closing question and figure keep base's scale
LADDER_CARDS = {
    "colossal_stat": ({"heading": "A FIGURE",
                       "body": "A massive stone cornice projects outward by 11.5 feet over the gallery below."}, ""),
    "debate": ({"heading": "Was the whispering gallery an accident of the dome or a design?",
                "body": "A clap at one side of the gallery returns seven times, and a whisper carries across "
                        "thirty-eight metres of open air. Which was it built for?"}, "Send this to someone who argues."),
}


def test_the_first_band_position_is_base_s_for_facebook_ladder_archetypes_only():
    # lander ruling on the LF1 review, option (a): two band positions per archetype family on Facebook
    from src.multi_format import MultiFormatGenerator as G
    for arch in G.ZONE_LADDER:
        assert G.band_first(arch, True) == G.SPLIT_PHOTO_H_FB_LADDER == 560
        assert G.band_first(arch, False) == G.SPLIT_PHOTO_H
    for arch in ("editorial_split", "blueprint", "comparison", "immersive", "cover"):
        assert G.band_first(arch, True) == G.band_first(arch, False) == G.SPLIT_PHOTO_H
    # the pickers ask the renderer's question: the figure slide's window ends at its first band position
    px = G._px(1440)
    assert G.photo_window("colossal_stat", True).view[3] == px(G.SPLIT_PHOTO_H_FB_LADDER)
    assert G.photo_window("colossal_stat", False).view[3] == px(G.SPLIT_PHOTO_H)


def test_a_facebook_closing_question_or_figure_is_not_scaled_below_base(tmp_path):
    # LF1 review S1-1: at 675 the Facebook debate and figure stacks that cleared base's 747 but not 900 took their
    # scale ladder (Richat s05 figure -32 %, Nazca and Gol Gumbaz s07 -8 %). Each stack below clears 747 at full
    # scale and reaches above 900: the Facebook copy draws it at full scale, every element at least Instagram's size
    from src.multi_format import MultiFormatGenerator as G
    px = G._px(1440)
    for arch, (card, share) in LADDER_CARDS.items():
        drawn = {}
        for fb in (False, True):
            d = tmp_path / f"{arch}{fb}"
            d.mkdir()
            sr.clear_cache()
            p = _photo(d)
            _im, lay = G()._render_carousel_slide(arch, p, p, card, 6, 7, {}, share, fb, subject="SUBJECT")
            drawn[fb] = ({e["name"]: e["box"][3] - e["box"][1] for e in lay.elements if e.get("box")},
                         lay.meta["zones"])
        z = drawn[True][1]
        assert z["band_top"] == px(G.SPLIT_PHOTO_H_FB_LADDER) and z["fallback"] is None, arch
        assert not z.get("stack_ladder"), arch
        assert drawn[False][1].get("stack_ladder") or drawn[False][1]["fallback"], arch   # the card bites at 675
        for name, h in drawn[False][0].items():
            if name != "header_brand":
                assert drawn[True][0][name] >= h, (arch, name)


def test_the_pickers_facebook_interior_window_protects_no_masthead_box():
    # LF1 fix 2b (review S3-1: its revert failed no test). Not redundant with 2a: 2a is the renderer's state (a
    # Facebook interior slide draws no masthead); 2b is the photo pickers' question (_slide_unfit asks photo_window),
    # which would otherwise judge a photograph unfit for the Facebook copy over a mark that copy never draws
    from src.multi_format import MultiFormatGenerator as G
    for arch in ("cover", "immersive", "comparison", "blueprint", "colossal_stat", "debate", "editorial_split"):
        assert G.photo_window(arch, False).protected, arch
        assert bool(G.photo_window(arch, True).protected) == (arch == "cover"), arch
