"""Freeze cycle 8, stream captype, round 2 (lander rulings RULINGS-captype-c8 C2 and C4, 2026-12-01).

C2: the caption measure A/B is a setting (config.CAPTION_REEL_MEASURE), default unchanged.
C4: every still renderer records its drawn lines once per text block, on the still's own layout; only a SAVED still
publishes them (line_policy.line_records), so a trial fit is never measured (panel ruling V1, TY2).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from src import line_policy, still_layout

ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ C2: the caption measure setting
def _measure(env_value: str | None) -> dict:
    env = dict(os.environ)
    env.pop("RR_CAPTION_REEL_MEASURE", None)
    if env_value is not None:
        env["RR_CAPTION_REEL_MEASURE"] = env_value
    code = ("import json; from src import video_composer as vc; print(json.dumps({'max': vc.MAX_CAPTION_WIDTH, "
            "'ink': vc._ink_budget(), 'cx': vc.reel_caption_centre_x(), 'span': vc.reel_caption_span()}))")
    out = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), env=env, capture_output=True, text=True,
                         check=True, timeout=300)
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_the_default_caption_measure_is_the_reviewed_640():
    got = _measure(None)
    assert got == {"max": 640, "ink": 640, "cx": 480, "span": 734}


def test_the_safe_box_measure_is_the_reel_box_less_a_pad_a_side_centred_on_the_box():
    got = _measure("safe_box")
    assert got["max"] == got["ink"] == 679 and got["cx"] == 480
    from src import safe_zones
    x0, _, x1, _ = safe_zones.safe_box("reel")
    assert (x0, x1) == (113, 848) and got["cx"] == round((x0 + x1) / 2)


def test_an_unknown_measure_reads_as_the_reviewed_one():
    assert _measure("wide")["max"] == 640


# ------------------------------------------------------------------ C4: drawn-line records
def test_a_block_carries_its_lines_flags_and_faults():
    blk = line_policy.line_block("body", ["Divers raised 82 fragments in", " 1901,  and nobody knew "], [True])
    assert blk["lines"] == ["Divers raised 82 fragments in", "1901, and nobody knew"]
    assert blk["last_resort"] == [True, False]
    assert blk["faults"] == line_policy.violations(blk["lines"])


def test_one_block_per_role_on_a_layout_the_last_fit_wins():
    lay = still_layout.Layout("t", (100, 100), (0, 0, 100, 100))
    line_policy.record_block(lay, line_policy.line_block("heading", ["A FIRST", "FIT"]))
    line_policy.record_block(lay, line_policy.line_block("heading", ["THE FIT", "AS DRAWN"]))
    line_policy.record_block(lay, line_policy.line_block("body", ["Body line."]))
    assert [(b["role"], b["lines"]) for b in lay.meta["line_records"]] == [
        ("heading", ["THE FIT", "AS DRAWN"]), ("body", ["Body line."])]


def test_two_tone_runs_on_one_baseline_make_one_line():
    rows = [{"name": "heading", "text": "1,200 TONS", "y": 100, "x": 300}, {"name": "heading", "text": "IT WEIGHED",
                                                                           "y": 100, "x": 0},
            {"name": "heading", "text": "AND MORE", "y": 160}]
    assert line_policy.rows_blocks(rows)[0]["lines"] == ["IT WEIGHED 1,200 TONS", "AND MORE"]


def test_a_form_flags_its_illegal_ends_only_when_the_engine_took_a_last_resort():
    class F:
        lines = ("WHEN THE", "ROOM BURNED")
        record = {}
    assert line_policy.form_block("heading", F())["last_resort"] == [False, False]
    F.record = {"conjunction_end": True}
    assert line_policy.form_block("heading", F())["last_resort"] == [True, False]


def test_only_a_saved_still_publishes_its_lines(tmp_path):
    trial = still_layout.Layout("t", (100, 100), (0, 0, 100, 100))
    line_policy.record_block(trial, line_policy.line_block("heading", ["A TRIAL"]))
    kept = still_layout.Layout("t", (100, 100), (0, 0, 100, 100))
    line_policy.record_block(kept, line_policy.line_block("heading", ["AS SAVED"]))
    still = tmp_path / "slide_01.jpg"
    Image.new("RGB", (100, 100)).save(still)
    with line_policy.line_records() as got:
        still_layout.save(still, kept, {})
    assert got == [{"still": f"{tmp_path.name}/slide_01.jpg", "blocks": kept.meta["line_records"]}]
    assert json.loads(still_layout.sidecar(still).read_text(encoding="utf-8"))["slide_01.jpg"]["line_records"] == \
        kept.meta["line_records"]
    still_layout.save(still, kept, {})   # no collector open: nothing collected, nothing raised


def test_a_carousel_stat_slide_records_heading_body_and_its_figure_lockup(tmp_path):
    from src import config
    from src.multi_format import MultiFormatGenerator as G
    config.STILL_VISION_CHECK = False
    ground = tmp_path / "g.jpg"
    Image.new("RGB", (2000, 2500), (60, 60, 60)).save(ground)
    card = {"heading": "It weighed 1,200 tons", "body": "About 20,000 people lived in levels 85 meters deep, with "
                                                        "ventilation and rolling stone doors."}
    _, lay = G()._render_carousel_slide("colossal_stat", ground, ground, card, 4, 7, {}, "", False)
    blocks = {b["role"]: b for b in lay.meta["line_records"]}
    assert blocks["heading"]["lines"] and blocks["body"]["lines"]
    # restated 2026-12-01 (lander ruling F8 on the independent review: the stat lockup is recorded row by row as drawn,
    # never joined into one line): the hedge's row, then the number with its unit
    assert blocks["stat"]["lines"] == ["ABOUT", "20,000 PEOPLE"]
    assert " ".join(blocks["body"]["lines"]) == card["body"]


def test_a_card_records_every_drawn_field_once_with_its_kept_ends_flagged():
    import tests.test_freeze_cards_2026_11_04 as F
    from src import design_cards as dc
    plan = F.plan_myth()
    blocks = dc.card_line_records(plan)
    rows = {}
    for key, text in plan.drawn_text.items():
        m = dc._FIELD_ROW.fullmatch(str(key))
        if m and str(text).strip():
            rows.setdefault(m.group(1), []).append(str(text))
    for field, lines in rows.items():
        blk = next(b for b in blocks if b["role"] == field)
        assert len(blk["lines"]) == len(lines) and len(blk["last_resort"]) == len(lines)
        assert [i for i, f in enumerate(blk["last_resort"]) if f] == sorted(
            line_policy.fault_lines(line_policy.violations(blk["lines"]) if len(lines) > 1 else []))
    with line_policy.line_records() as got:
        dc._publish_card_lines(plan, Path("graphic_mythfact_01.mp4"))
    assert got == [{"still": "graphic_mythfact_01.mp4", "blocks": blocks}]


def test_the_end_card_publishes_its_share_lines_when_the_board_collects():
    from src import end_card
    last = Image.new("RGB", (1080, 1920), (70, 70, 70))
    with line_policy.line_records() as got:
        stats: dict = {}
        list(end_card.frames(last, "Send this to a friend who loves a mystery.", stats))
    share = [b for e in got for b in e["blocks"] if b["role"] == "share"]
    assert got and got[0]["still"] == "endcard" and share
    assert share[0]["lines"] == stats["share_lines"]


def test_a_still_saved_on_another_thread_reaches_the_open_collector():
    import threading
    with line_policy.line_records() as got:
        t = threading.Thread(target=line_policy.publish_lines, args=("x/slide_01.jpg",),
                             kwargs={"blocks": [line_policy.line_block("body", ["A line."])]})
        t.start()
        t.join()
    assert [g["still"] for g in got] == ["x/slide_01.jpg"]
