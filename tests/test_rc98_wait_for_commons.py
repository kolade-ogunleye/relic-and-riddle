"""rc98: a run that has its voice is refused for a picture only after Commons' short rest was waited out.

Recorded (dev, The Island of California, 26 December 2026): the last search came 28 s before Commons' search might be
asked again, and the run was refused. No network, no real waiting."""
from types import SimpleNamespace

import pytest

import main
from src import commons, config, worker_deadline


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(t=1000.0, slept=[])

    def sleep(seconds):
        now.slept.append(seconds)
        now.t += seconds
    fake = SimpleNamespace(monotonic=lambda: now.t, sleep=sleep, time=lambda: now.t, perf_counter=lambda: now.t)
    monkeypatch.setattr(main, "time", fake)
    monkeypatch.setattr(commons, "time", fake)
    monkeypatch.setattr(commons, "_search_rests_until", {})
    monkeypatch.setattr(commons, "_held_until", {})
    monkeypatch.setattr(commons, "_hold_reader", None)
    return now


def test_the_rest_is_waited_out_within_its_limits(db, clock, monkeypatch):
    coord = main.PipelineCoordinator(db)
    checks = []
    monkeypatch.setattr(coord, "_check_cancel", checks.append)
    assert not coord._wait_out_commons("r1", "T") and clock.slept == []            # nothing rests
    commons.rest_search(28)
    assert coord._wait_out_commons("r1", "T") and sum(clock.slept) == pytest.approx(28)
    assert commons.search_rest_seconds() == 0 and len(checks) == len(clock.slept) + 1
    commons.rest_search(13 * 60)
    assert not coord._wait_out_commons("r1", "T")                                  # a longer rest is not waited for
    commons._search_rests_until.clear()
    commons.rest_search(600)
    commons._held_until["commons.wikimedia.org"] = clock.t + 600
    assert not coord._wait_out_commons("r1", "T")                                  # a 429 ends it
    commons._held_until.clear()
    monkeypatch.setattr(worker_deadline, "production_seconds", lambda run: config.RUN_DEADLINE_MINUTES * 60 - 1800)
    assert not coord._wait_out_commons("r1", "T")                                  # no time to render after it


def test_a_cancel_ends_the_wait(db, clock, monkeypatch):
    coord = main.PipelineCoordinator(db)
    commons.rest_search(600)

    def cancelled(_run):
        if clock.t > 1010:
            raise main.JobCancelled("Cancelled by operator")
    monkeypatch.setattr(coord, "_check_cancel", cancelled)
    with pytest.raises(main.JobCancelled):
        coord._wait_out_commons("r1", "T")
    assert sum(clock.slept) <= 15


@pytest.mark.parametrize("busy, waits, searches", [
    ("before", 1, 1), ("at the search", 1, 2), ("again", 1, 1), ("", 0, 1)])
def test_the_run_is_refused_only_after_one_wait_and_its_search(db, monkeypatch, tmp_path, busy, waits, searches):
    from src.visual_engine import MissingAssetsError
    from tests import test_rc93_filler as filler
    monkeypatch.setattr(config, "VIDEO_WIDTH", 1080)
    monkeypatch.setattr(config, "VIDEO_HEIGHT", 1920)
    monkeypatch.setattr(filler.beat_images, "FIT_CACHE_FILE", tmp_path / "fit.json")
    renders, _payload, run, asked = filler.loop(db, monkeypatch, tmp_path, [], placed=False)
    # The opening and the closing shots have a photo. Only beat 3 needs a search.
    monkeypatch.setattr(filler.beat_images, "picture_look", lambda p, q, **kw: {
        "checked": True, "burned_in_text": False, "reason": "r", "shows": "bare line" not in q,
        "intruder": "none", "line": "against" if "bare line" in q else "fits"})
    rests, waited = [600 if busy in ("before", "again") else 0], []

    def wait(self, _run, _title):
        if not rests[0]:
            return False
        waited.append(rests[0])
        rests[0] = 0
        return True
    monkeypatch.setattr(main.PipelineCoordinator, "_wait_out_commons", wait)
    search = main.beat_images.source_gaps

    def searching(*a, **k):
        if busy == "again" or (busy == "at the search" and not waited):
            rests[0] = 600                                                         # too busy: it rests from now
        return search(*a, **k)
    monkeypatch.setattr(main.beat_images, "source_gaps", searching)
    with pytest.raises(MissingAssetsError, match="a photo shown again"):
        run()
    assert (len(waited), asked, renders) == (waits, [[3]] * searches, [])


def test_no_wait_for_lines_searched_today(tmp_path):
    import json
    import time

    from src import beat_images
    beats = [{"text": "One  line."}, {"text": "Another."}]
    assert beat_images.gate_search_due(beats, [1], tmp_path)
    (tmp_path / beat_images.GATE_SEARCH_FILE).write_text(json.dumps({"One line.": {"at": time.time(), "found": []}}),
                                                         encoding="utf-8")
    assert not beat_images.gate_search_due(beats, [1], tmp_path)
    assert beat_images.gate_search_due(beats, [1, 2], tmp_path)
    source = open(main.__file__, encoding="utf-8").read()
    assert "waited = keeper.saved or not beat_images.gate_search_due(" in source   # nor beside a finished video kept
