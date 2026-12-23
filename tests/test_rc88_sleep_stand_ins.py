"""rc88: a test's stand-in for time.sleep answers only that test's threads (tests/conftest.py, sleep_for_this_test).

Before: monkeypatch.setattr(<module>.time, "sleep", stand_in) replaced the process's one time.sleep, so a loop an
earlier test had left running (a bot loop's review sweep) turned on a stand-in that returns at once, logging each turn
into the running test's capture, and one pytest-xdist worker grew past 12 GB inside a carousel test.
"""
import threading
import time

import pytest


def _already_running():
    """A thread started before the stand-in is set; once `go` is set it sleeps 0.2 s and records how long it took."""
    go, took = threading.Event(), []

    def run():
        go.wait(10)
        start = time.monotonic()
        time.sleep(0.2)
        took.append(time.monotonic() - start)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return go, took, thread


@pytest.mark.parametrize("form", ["module attribute", "import path"])
def test_a_thread_already_running_sleeps_for_real_while_this_test_s_threads_get_the_stand_in(monkeypatch, form):
    from src import scene_planner
    go, took, earlier = _already_running()
    calls = []
    if form == "module attribute":   # as the planner's retry wait is stubbed (scene_planner.time is the time module)
        monkeypatch.setattr(scene_planner.time, "sleep", calls.append)
    else:
        monkeypatch.setattr("time.sleep", calls.append)
    go.set()
    earlier.join(10)
    assert took and took[0] >= 0.15 and calls == []       # the thread that was already running slept for real
    time.sleep(30)                                         # this test's own thread: the stand-in, at once
    later = threading.Thread(target=lambda: time.sleep(40))
    later.start()
    later.join(10)
    assert calls == [30, 40]                               # and a thread this test started after setting it
