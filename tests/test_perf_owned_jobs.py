"""Stream perf P4: owned_jobs.py, a builder's jobs drawn as the board draws them, each with a timeout.

The command is board.py's own (run_surfaces.py, so board_motion is on the path); a job past factor x its expected
seconds is stopped and reported, never a silent hang.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

BOARD = Path(__file__).resolve().parents[1] / "docs" / "reviews" / "freeze-system-2026-11-15"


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
    t.write_text(json.dumps({"seconds": {"slow one": 1.0, "fast one": 1.0}}), encoding="utf-8")
    script = tmp_path / "fake.py"   # stands in for run_surfaces.py: sleeps for "slow", writes a record for "fast"
    script.write_text(
        "import json, sys, time\n"
        "out = sys.argv[1]; jobs = open(sys.argv[sys.argv.index('--jobs') + 1]).read().strip()\n"
        "time.sleep(60 if jobs.startswith('slow') else 0)\n"
        "json.dump({'surfaces': {jobs: {'sha256': 'x'}}, 'seconds': {jobs: 0.1}, 'src_sha256': 's'}, open(out, 'w'))\n",
        encoding="utf-8")
    monkeypatch.setattr(board, "surfaces_cmd", lambda *a, **k: ([sys.executable, str(script)], []))
    monkeypatch.setattr(oj, "MIN_TIMEOUT_S", 2.0)
    monkeypatch.setattr(sys, "argv", ["owned_jobs.py", str(tmp_path), str(tmp_path), str(tmp_path / "out"),
                                      "--jobs", str(jobs), "--timings", str(t), "--factor", "2"])
    assert oj.main() == 4
    rec = json.loads((tmp_path / "out" / "owned.json").read_text(encoding="utf-8"))
    assert rec["jobs"]["slow one"]["outcome"].startswith("timed out at 2 s")
    assert rec["jobs"]["fast one"]["outcome"] == "ok" and rec["not_ok"] == ["slow one"]
    assert rec["jobs"]["slow one"]["seconds"] < 30
