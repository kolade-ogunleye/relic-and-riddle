"""FX-TYPE (pre-panel-10 type fixes, 2026-12-04): Fable pre-read findings S4, S2, S1, S7, S3, S11."""
from PIL import Image

from src import cover_design as cd


def _cover_rows(copy, style="badge"):
    im = Image.new("RGB", (1080, 1920))
    rec = {}
    rows, _ = cd._rows(im, copy, 912, style, False, lay_record=rec)
    return rows, rec


def test_s4_lockup_last_row_keeps_block_gap_when_one_heading_returns_under_line1():
    # the board's Amber reel cover words: the two fields set as ONE heading, every row under line1
    rows, rec = _cover_rows({"eyebrow": "HISTORICAL HEIST", "line1": "THE ROOM", "line2": "STOLEN IN 36 HOURS",
                             "tagline": "VANISHED IN 1944"})
    assert rec["lockup"].get("form") == "one heading"
    titles = [r for r in rows if r["name"].startswith("title")]
    start = max(i for i, r in enumerate(titles) if not r.get("same_line"))
    last_line = titles[start:]
    assert len(titles) > len(last_line)
    assert all(r["gap"] == cd.TITLE_BLOCK_GAP for r in last_line)
    # the rows inside the lockup keep its leading
    assert titles[0]["gap"] == 10


def test_s4_block_gap_is_one_value_for_both_lockup_forms():
    rows, rec = _cover_rows({"eyebrow": "SUBTERRANEAN MARVEL", "line1": "CARVED", "line2": "FROM SOLID SALT",
                             "tagline": "MASSIVE LABYRINTH"})
    titles = [r for r in rows if r["name"].startswith("title")]
    assert titles[-1]["gap"] == cd.TITLE_BLOCK_GAP == 26
    one, _ = _cover_rows({"eyebrow": "DESERT ANOMALY", "line1": "SAHARA EYE", "tagline": "CARVED BY NATURE"})
    t1 = [r for r in one if r["name"].startswith("title")]
    assert t1[-1]["gap"] == cd.TITLE_BLOCK_GAP


def _story_lay(tmp_path, slide, i=1):
    from src import multi_format
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (1620, 2880), (120, 112, 100)).save(photo, quality=90)
    return multi_format.MultiFormatGenerator()._render_story_frame(photo, slide, i, 2, {})[1]


def test_s2_story_title_lone_last_row_is_rebroken_as_one_heading(tmp_path):
    # the board's Nazca Story reveal (run 1793247464): WOODEN STAKES / FOUND (a one-word last row, balance 0.38)
    lay = _story_lay(tmp_path, {"kicker": "SIMPLE TOOLS", "line1": "WOODEN STAKES", "line2": "FOUND",
                                "body": "Cords and stakes were enough."})
    title = next(b for b in lay.meta["line_records"] if b["role"] == "title")
    assert title["lines"] == ["WOODEN", "STAKES FOUND"]
    assert not title["faults"]
    assert lay.meta["title_rebreak"]["ruled"] == ["WOODEN STAKES", "FOUND"]
    # each word keeps its field's colour: the payoff field gold, the first bone
    fills = {p.text: tuple(p.fill)[:3] for k in ("title_1", "title_2") for p in lay.plates[k]}
    assert fills["WOODEN"] == fills["STAKES"] != fills["FOUND"]
    assert [p.text for p in lay.plates["title_2"]] == ["FOUND"]


def test_s2_a_balanced_two_field_title_is_not_rebroken(tmp_path):
    lay = _story_lay(tmp_path, {"kicker": "ORBITAL MYSTERY", "line1": "THE DESERT EYE", "line2": "SEEN FROM SPACE",
                                "body": "A ring seen from space."}, i=0)
    title = next(b for b in lay.meta["line_records"] if b["role"] == "title")
    assert title["lines"] == ["THE DESERT EYE", "SEEN FROM SPACE"]
    assert "title_rebreak" not in lay.meta


def test_s2_line_record_reports_a_display_blocks_lone_last_row():
    from src import line_policy
    blk = line_policy.line_block("title", ["WOODEN STAKES", "FOUND"])
    assert [f["fault"] for f in blk["faults"]] == [line_policy.LONE_LAST]
    # body copy keeps its own reading (no heading rule)
    assert not line_policy.line_block("body", ["WOODEN STAKES", "FOUND"])["faults"]
    # a name split stays reported on a title block
    assert line_policy.line_block("title", ["THE ROOM", "STOLEN"])["faults"] == []


# the real Richat deep dive's act titles (run 1792740961_long, verified_deep_dive.json)
RICHAT_ACTS = ["Introduction: A Desert Landmark from Space", "Documented Physical Architecture",
               "Origin Debates and Rock Dating", "Archaeological Evidence and Refuted Claims",
               "International Heritage Recognition"]


def test_s7_chapter_title_set_only_by_its_last_resort_goes_back_at_authoring():
    from src import design_cards as dc
    got = dc.chapter_fit_problems(RICHAT_ACTS)
    assert len(got) == 1 and got[0].startswith(dc.CHAPTER_FIT_PROBLEM + "chapter 4 ")
    assert "EVIDENCE AND /" in got[0] and "AND" in got[0]


def test_s7_titles_with_a_legal_form_pass():
    from src import design_cards as dc
    assert dc.chapter_fit_problems([t for t in RICHAT_ACTS if "Refuted" not in t]) == []
    assert dc.chapter_fit_problems(RICHAT_ACTS[:3] + ["Archaeological Evidence", RICHAT_ACTS[4]]) == []


def test_s7_deep_dive_retry_asks_for_the_retitle():
    import inspect

    import main
    src = inspect.getsource(main)
    assert "chapter_fit_problems([a.act_title for a in deep_dive_pkg.acts])" in src
