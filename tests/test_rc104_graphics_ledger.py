"""Account for the plan, the final cut, and only the last kept attempt in the weekly totals."""
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src import improve


def test_the_final_pass_records_omitted_timeline_and_scale_beside_the_still_map(
        db, monkeypatch, tmp_path, curated_payload):
    from tests.test_d16_graphic_repair import _locked, _photos, _setup
    photos = _photos(tmp_path)
    _, _, start = _setup(db, monkeypatch, tmp_path, photos, _locked(photos), [])
    db.create_run("r_plan", "01_topic")
    payload = dict(curated_payload, caption="Story.", timeline=[{"year": -130}, {"year": 123}],
                   scale_fact={"value": 13.0, "unit": "ft", "dimension": "height", "subject": "A tree"})
    start(payload, tmp_path / "run", "r_plan")
    rows = payload["graphics_ledger"]
    assert rows["map"]["placed"] == [2] and rows["map"]["drawn"] == []
    assert "Map on beat 2 (still picture)" in payload["graphics_note"]
    assert "no word timings" in payload["graphics_note"]
    assert "dates_matched" not in rows["timeline"]
    for name in ("timeline", "scale"):
        assert rows[name]["planned"] and not rows[name]["made"] and rows[name]["why"]
        assert f"{name.title()} omitted" in payload["graphics_note"]


def test_dates_use_the_audio_matcher_once_per_year_even_if_spoken_twice():
    from src.graphic_log import record
    words = [{"word": w, "start": i} for i, w in enumerate("In 1922 and again 1922 then 45 days".split())]
    payload = {"timeline": [{"year": 1922}, {"year": "1922"}, {"year": -45}]}
    clip = Path("graphic_timeline.mp4")
    record(payload, [clip], [clip], [], {}, [{"word": "Only", "start": 0}])
    assert "0 of 2 planned years matched in narration" in payload["graphics_note"]
    record(payload, [clip], [clip], [], {}, words)
    assert "1 of 2 planned years matched in narration" in payload["graphics_note"]
    assert payload["graphics_ledger"]["timeline"]["dates_matched"] == 1
    record(payload, [clip], [clip], [clip], {}, words + [{"word": "45", "start": 9}, {"word": "BCE", "start": 10}])
    assert "Timeline on beat 1 · 2 of 2 planned years matched in narration" in payload["graphics_note"]


@pytest.mark.parametrize("with_map", [False, True])
def test_every_requested_type_is_accounted_for_once_without_inventing_a_map(with_map):
    from src.graphic_log import record
    payload = {"timeline": [{}], "scale_fact": {"feet": 16}, "stat_cards": [{}], "route": [{}],
               "cross_section": {"labels": [1]}, "photo_labels": [{}]}
    parts = ["numbers", "section", "route", "timeline", "labels"] + (["map"] if with_map else [])
    built = [Path(f"graphic_{s}.mp4") for s in parts]
    shots = [built[0], Path("photo.jpg"), built[0], built[1]]
    payload["graphics_on_beats"] = [
        {"beat": 1, "clip": built[0].name, "drawn": "graphic_numbers.beat1.mp4"},
        {"beat": 3, "clip": built[0].name, "drawn": None, "why": "failed: private folder"},
        {"beat": 4, "clip": built[1].name, "drawn": "graphic_section.beat4.mp4", "why": "too short"},
    ]
    record(payload, built, [p for p in built if p != built[2]], shots, {"scale": "no supported figure"})
    rows = payload["graphics_ledger"]
    assert set(rows) == {"numbers", "cross-section", "route", "timeline", "scale", "labels"} | (
        {"map"} if with_map else set())
    assert rows["numbers"]["placed"] == [1, 3] and rows["numbers"]["drawn"] == [1]
    assert rows["cross-section"]["drawn"] == [4]
    assert rows["route"]["why"] == "withdrawn after review"
    assert rows["timeline"]["why"] == "left out of the final plan"
    assert rows["scale"]["why"] == "no supported figure"
    note = payload["graphics_note"]
    assert "private folder" not in note and "still" in note and "as designed" in note
    record(payload, built, built, [built[2]], {})
    assert payload["graphics_ledger"]["route"]["placed"] == [1]
    assert not payload["graphics_ledger"]["numbers"]["placed"]
    assert "withdrawn" not in payload["graphics_note"]


def test_weekly_counts_are_per_kept_run_and_ignore_old_and_incomplete_records(db):
    for name, visible in (("visible", True), ("left", False), ("old", True), ("other", True)):
        db.create_run(name, "01_topic")
        row = {"planned": True, "made": True, "placed": [1, 3] if visible else [], "drawn": [1] if visible else []}
        ledger = {"numbers": row} if name != "other" else {"numbers": None, "<bad>": row}
        db.update_run(name, "pending_approval", script_payload={"graphics_ledger": ledger})
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = ? WHERE run_id = 'old'",
                     ((datetime.now(UTC) - timedelta(days=9)).isoformat(),))
    message = improve.digest_text(db)
    assert "Graphics shown / planned" in message and "numbers 1/2" in message
    assert "<bad>" not in message
