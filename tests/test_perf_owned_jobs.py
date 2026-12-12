"""Stream perf P4: owned_jobs.py, a builder's jobs drawn as the board draws them, each with a timeout.

The command is board.py's own (run_surfaces.py, so board_motion is on the path); a job past factor x its expected
seconds is stopped and reported, never a silent hang.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

BOARD = Path(__file__).resolve().parents[1] / "docs" / "reviews" / "freeze-system-2026-11-15"
NEVER_S = 300   # the slow job's sleep: far past any time a loaded machine takes to stop it (its limit is 2 s)


@pytest.fixture()
def owned(monkeypatch):
    monkeypatch.syspath_prepend(str(BOARD))
    import board
    import owned_jobs
    return owned_jobs, board


def test_jobs_start_through_run_surfaces_as_the_board_starts_them(owned):
    oj, board = owned
    base, common = board.surfaces_cmd(BOARD, Path("tree"), Path("dev"), 2, "second")
    assert base[1].endswith("run_surfaces.py") and common[-2:] == ["--brand", "second"]
    src = (BOARD / "owned_jobs.py").read_text(encoding="utf-8")
    assert "board.surfaces_cmd(" in src and "faulthandler" not in src.split('"""', 2)[2]


def test_expected_seconds_come_from_the_last_board(owned, tmp_path):
    oj, board = owned
    t = tmp_path / "surfaces.json"
    t.write_text(json.dumps({"seconds": {"endcard 0 x": 691.0}}), encoding="utf-8")
    got = oj.expected(["endcard 0 x", "cover y"], t)
    assert got == {"endcard 0 x": 691.0, "cover y": float(board.JOB_SECONDS.get("cover", 60))}


def test_a_job_past_its_limit_is_stopped_and_reported(owned, monkeypatch, tmp_path):
    oj, board = owned
    jobs = tmp_path / "jobs.txt"
    jobs.write_text("slow one\nfast one\n", encoding="utf-8")
    t = tmp_path / "surfaces.json"
    t.write_text(json.dumps({"seconds": {"slow one": 1.0, "fast one": 150.0}}), encoding="utf-8")
    script = tmp_path / "fake.py"   # stands in for run_surfaces.py: sleeps for "slow", writes a record for "fast"
    script.write_text(
        "import json, sys, time\n"
        "out = sys.argv[1]; jobs = open(sys.argv[sys.argv.index('--jobs') + 1]).read().strip()\n"
        f"time.sleep({NEVER_S} if jobs.startswith('slow') else 0)\n"
        "json.dump({'surfaces': {jobs: {'sha256': 'x'}}, 'seconds': {jobs: 0.1}, 'src_sha256': 's'}, open(out, 'w'))\n",
        encoding="utf-8")
    started = []

    class Recorded(subprocess.Popen):   # every process the run starts, to ask afterwards whether it is still there
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            started.append(self)
    monkeypatch.setattr(subprocess, "Popen", Recorded)
    monkeypatch.setattr(board, "surfaces_cmd", lambda *a, **k: ([sys.executable, str(script)], []))
    monkeypatch.setattr(oj, "MIN_TIMEOUT_S", 2.0)
    monkeypatch.setattr(sys, "argv", ["owned_jobs.py", str(tmp_path), str(tmp_path), str(tmp_path / "out"),
                                      "--jobs", str(jobs), "--timings", str(t), "--factor", "2"])
    try:
        assert oj.main() == 4
        rec = json.loads((tmp_path / "out" / "owned.json").read_text(encoding="utf-8"))
        assert rec["jobs"]["slow one"]["outcome"].startswith("timed out at 2 s")
        assert rec["jobs"]["fast one"]["outcome"] == "ok" and rec["not_ok"] == ["slow one"]
        # Stopped, by what happened to the process and not by the clock (a busy machine took 37 s to stop it, against
        # a 30 s bound): the slow job's process is gone when the run returns, it was ended and did not finish, and it
        # left no record. A job left running is still alive here; one never stopped finishes with "ok" above.
        slow = [p for p in started if len(p.args) > 2 and Path(p.args[2]).name == "job0.json"]
        assert len(slow) == 1 and slow[0].poll() is not None, "the job past its limit is still running"
        assert slow[0].returncode != 0
        assert not list((tmp_path / "out").rglob("job0.json"))
    finally:
        for p in started:   # a failing run leaves nothing asleep behind it
            if p.poll() is None:
                oj.kill_tree(p)


class _Process:
    """A render as kill_tree sees it: alive until something ends it. `killable` is whether its own kill() ends it."""

    pid = 4242

    def __init__(self, killable: bool):
        self.killable, self.alive, self.kills = killable, True, 0

    def poll(self):
        return None if self.alive else 1

    def wait(self, timeout=None):
        if self.alive:
            raise subprocess.TimeoutExpired("render", timeout)
        return 1

    def kill(self):
        self.kills += 1
        self.alive = self.alive and not self.killable


def _taskkill(monkeypatch, oj, does):
    """kill_tree on its Windows path with taskkill replaced by `does` (the calls made are returned)."""
    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs.get("timeout")))
        return does(cmd, kwargs)
    monkeypatch.setattr(oj.sys, "platform", "win32")
    monkeypatch.setattr(oj.subprocess, "run", run)
    return calls


def _raises(exc):
    def does(cmd, kwargs):
        raise exc
    return does


@pytest.mark.parametrize("failure", [OSError("taskkill is not there"), subprocess.TimeoutExpired("taskkill", 30)],
                         ids=["cannot start", "does not return"])
def test_a_render_is_killed_directly_when_taskkill_fails(owned, monkeypatch, failure):
    oj, _ = owned
    p = _Process(killable=True)
    with monkeypatch.context() as patched:
        calls = _taskkill(patched, oj, _raises(failure))
        assert oj.kill_tree(p) is True
    assert calls == [(["taskkill", "/F", "/T", "/PID", "4242"], oj.KILL_WAIT_S)]   # tried once, with a limit
    assert p.kills == 1 and p.poll() is not None


def test_taskkill_ending_the_tree_needs_no_direct_kill(owned, monkeypatch):
    oj, _ = owned
    p = _Process(killable=True)

    def ends_it(cmd, kwargs):
        p.alive = False
    with monkeypatch.context() as patched:
        _taskkill(patched, oj, ends_it)
        assert oj.kill_tree(p) is True
    assert p.kills == 0


def test_a_render_nothing_can_end_is_reported_as_still_running(owned, monkeypatch):
    oj, _ = owned
    p = _Process(killable=False)
    with monkeypatch.context() as patched:
        _taskkill(patched, oj, lambda cmd, kwargs: None)
        assert oj.kill_tree(p) is False       # never "stopped" on the word of a kill that did nothing
    assert p.kills == 1


def test_a_job_that_could_not_be_stopped_says_so_in_its_outcome(owned, monkeypatch, tmp_path):
    oj, board = owned
    jobs = tmp_path / "jobs.txt"
    jobs.write_text("slow one\n", encoding="utf-8")
    t = tmp_path / "surfaces.json"
    t.write_text(json.dumps({"seconds": {"slow one": 1.0}}), encoding="utf-8")
    script = tmp_path / "fake.py"
    script.write_text(f"import time\ntime.sleep({NEVER_S})\n", encoding="utf-8")
    left = []

    def not_stopped(p):   # kill_tree reporting that the process is still there
        left.append(p)
        return False
    monkeypatch.setattr(oj, "kill_tree", not_stopped)
    monkeypatch.setattr(board, "surfaces_cmd", lambda *a, **k: ([sys.executable, str(script)], []))
    monkeypatch.setattr(oj, "MIN_TIMEOUT_S", 2.0)
    monkeypatch.setattr(sys, "argv", ["owned_jobs.py", str(tmp_path), str(tmp_path), str(tmp_path / "out"),
                                      "--jobs", str(jobs), "--timings", str(t), "--factor", "2"])
    try:
        assert oj.main() == 4
        rec = json.loads((tmp_path / "out" / "owned.json").read_text(encoding="utf-8"))
        assert rec["jobs"]["slow one"]["outcome"] == ("timed out at 2 s (2x expected); NOT stopped: its process is "
                                                      "still running")
        assert rec["not_ok"] == ["slow one"]
    finally:
        for p in left:   # the test's own clean-up: nothing asleep behind it
            p.kill()
            p.wait(60)
