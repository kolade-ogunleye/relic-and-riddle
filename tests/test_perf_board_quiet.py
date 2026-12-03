"""Stream perf P3 (queue/RCA-evidence-2026-12-01, option C): a board refuses to start on a busy machine.

board_quiet.py times one end-card ground and refuses above 2x the measured quiet baseline; run_palette.sh runs it
before board.py and stops there on a refusal.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BOARD = ROOT / "docs" / "reviews" / "freeze-system-2026-11-15"


@pytest.fixture()
def quiet(monkeypatch):
    monkeypatch.syspath_prepend(str(BOARD))
    import board_quiet
    return board_quiet


def test_the_stored_baseline_is_a_measurement_and_the_ruled_factor(quiet):
    base, factor = quiet.stored_baseline()
    rec = json.loads((BOARD / "quiet_baseline.json").read_text(encoding="utf-8"))
    assert 0.05 < base < 1.0 and base == rec["baseline_s"] and rec["how"]
    assert factor == 2.0


def test_a_busy_machine_is_refused_and_a_quiet_one_passes(quiet):
    go, line = quiet.verdict(0.69, 0.34, 2.0)
    assert not go and "REFUSED" in line and "2.03x" in line
    go, line = quiet.verdict(0.68, 0.34, 2.0)
    assert go and line.endswith(": go")
    go, _ = quiet.verdict(0.30, 0.34, 2.0)
    assert go
    go, line = quiet.verdict(0.30, 0.0, 2.0)   # no baseline: never a silent pass
    assert not go and "no measured quiet baseline" in line


@pytest.mark.parametrize("median, code", [(1.56, 3), (0.36, 0)])   # the RCA's contended and quiet grounds
def test_the_gate_exits_on_its_measurement(quiet, monkeypatch, tmp_path, median, code):
    monkeypatch.setattr(quiet, "measure", lambda builds=5: {"median_s": median, "builds_s": [median] * builds})
    monkeypatch.setattr(sys, "argv", ["board_quiet.py", str(ROOT), "--json", str(tmp_path / "q.json"),
                                      "--baseline", "0.34"])
    assert quiet.main() == code
    rec = json.loads((tmp_path / "q.json").read_text(encoding="utf-8"))
    assert rec["go"] is (code == 0) and rec["median_s"] == median


def test_the_build_is_the_end_card_ground(quiet):
    base, soft = quiet.fixture()
    im = quiet.build_once(base, soft, 1.0)
    assert im.size == quiet.SIZE and im.mode == "RGB"
    assert quiet.build_once(base, soft, 1.0).tobytes() == im.tobytes()   # fixed: the same work every time


def test_run_palette_stops_before_the_board_on_a_refusal():
    sh = (BOARD / "run_palette.sh").read_text(encoding="utf-8")
    gate, board = sh.index('board_quiet.py "$tree"'), sh.index('board.py "$tree"')
    assert gate < board
    between = sh[gate:board]
    assert "exit $qrc" in between and "refused by the quiet gate" in between and "BOARD_QUIET" in sh


@pytest.mark.skipif(sys.platform != "win32" and not Path("/bin/bash").exists(), reason="needs bash")
def test_run_palette_refuses_with_a_slow_gate(tmp_path):
    """The script itself: a gate that refuses (a baseline no machine meets) leaves no board and says why."""
    bash = Path(r"C:\Program Files\Git\bin\bash.exe") if sys.platform == "win32" else Path("/bin/bash")
    if not bash.exists():
        pytest.skip("no bash")
    tree = tmp_path / "tree"
    here = tree / "docs" / "reviews" / "freeze-system-2026-11-15"
    here.mkdir(parents=True)
    (here / "board_quiet.py").write_text("import sys\nprint('board_quiet: REFUSED (test)')\nsys.exit(3)\n",
                                         encoding="utf-8")
    (here / "board.py").write_text("raise SystemExit('the board must not start')\n", encoding="utf-8")
    env = {"BOARD_PY": sys.executable, "BOARD_DEV": str(tmp_path), "PATH": "/usr/bin:/bin"}
    rc = subprocess.run([str(bash), str(BOARD / "run_palette.sh"), "default", str(tree).replace("\\", "/"),
                         str(tmp_path / "out").replace("\\", "/"), "1"], env=env, capture_output=True,
                        text=True).returncode
    assert rc == 3
    done = (tmp_path / "out" / "default.done").read_text(encoding="utf-8")
    assert done.startswith("exit 3 ") and "refused by the quiet gate" in done


@pytest.mark.skipif(sys.platform != "win32" and not Path("/bin/bash").exists(), reason="needs bash")
def test_run_palette_says_a_gate_crash_is_a_crash_not_a_refusal(tmp_path):
    """perf2 F4: a gate that fails (here a corrupt baseline file: exit 1 and a traceback) stops the board as a
    refusal does, but its .done line says the gate crashed, never that the machine was refused."""
    bash = Path(r"C:\Program Files\Git\bin\bash.exe") if sys.platform == "win32" else Path("/bin/bash")
    if not bash.exists():
        pytest.skip("no bash")
    tree = tmp_path / "tree"
    here = tree / "docs" / "reviews" / "freeze-system-2026-11-15"
    here.mkdir(parents=True)
    (here / "board_quiet.py").write_text("import json\njson.loads('{not json')\n", encoding="utf-8")
    (here / "board.py").write_text("raise SystemExit('the board must not start')\n", encoding="utf-8")
    env = {"BOARD_PY": sys.executable, "BOARD_DEV": str(tmp_path), "PATH": "/usr/bin:/bin"}
    rc = subprocess.run([str(bash), str(BOARD / "run_palette.sh"), "default", str(tree).replace("\\", "/"),
                         str(tmp_path / "out").replace("\\", "/"), "1"], env=env, capture_output=True,
                        text=True).returncode
    assert rc == 1
    done = (tmp_path / "out" / "default.done").read_text(encoding="utf-8")
    assert done.startswith("exit 1 ") and "crashed" in done and "refused" not in done
    log = (tmp_path / "out" / "default.log").read_text(encoding="utf-8")
    assert "Traceback" in log and "JSONDecodeError" in log
