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
    row = record_story_body_withheld(payload, 2, lay2)
    record_story_body_withheld(payload, 2, lay2)
    assert row is not None and payload["layout_holds"] == [row]          # the run's ledger: once, for the card


def test_the_story_sequence_puts_the_withheld_body_on_the_runs_ledger():
    import inspect

    from src import multi_format as mf
    src = inspect.getsource(mf.MultiFormatGenerator.generate_story_sequence)
    assert "record_story_body_withheld(script_payload, i + 1, lay)" in src
