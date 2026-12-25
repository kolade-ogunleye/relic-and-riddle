"""rc89: the Windows CI runner's exit status is never read half-written (a green shard of 775 tests was marked failed on
23 Dec 2026: the parent read the status file between its creation and its writing, and an empty file became exit 1),
and the installed packages are compared with requirements.txt's pins (the development environment trailed four)."""
import codecs
import importlib.metadata
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAL_SLEEP = time.sleep


@pytest.fixture
def runner():
    spec = importlib.util.spec_from_file_location("as_basic_user", ROOT / ".github/windows-ci/as_basic_user.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_reader_beside_the_writer_sees_the_whole_status_or_none(runner, tmp_path):
    """The race itself: written in place, thousands of reads of these meet an empty file (105 of 5,999 on 23 Dec)."""
    path, stop, seen = tmp_path / "status", threading.Event(), []

    def read():
        while not stop.is_set():
            seen.append(runner.read_status(path))
    reader = threading.Thread(target=read)
    reader.start()
    try:
        for _ in range(300):
            for _attempt in range(200):   # Windows refuses a delete or a rename onto a file a reader has open
                try:
                    path.unlink(missing_ok=True)
                    runner.write_status(path, 10)
                    break
                except PermissionError:
                    REAL_SLEEP(0.001)
        # the last one stays: a reader that never got its turn between a delete and the next write reads it now
        until = time.monotonic() + 30
        while 10 not in seen and time.monotonic() < until:
            REAL_SLEEP(0.001)
    finally:
        stop.set()
        reader.join()
    assert set(seen) <= {None, 10} and 10 in seen


def test_a_status_held_open_for_a_moment_is_written_once_it_is_let_go(runner, tmp_path, monkeypatch):
    """Fix round 4: one refused rename lost the status, and the parent waited out its whole time limit."""
    tries = []
    replace = os.replace

    def held(source, target):
        tries.append(1)
        if len(tries) < 4:
            raise PermissionError(13, "held open")
        replace(source, target)
    monkeypatch.setattr(runner, "os", SimpleNamespace(replace=held))
    monkeypatch.setattr(runner, "time", SimpleNamespace(sleep=lambda s: None))
    runner.write_status(tmp_path / "status", 0)
    assert runner.read_status(tmp_path / "status") == 0 and len(tries) == 4


@pytest.mark.parametrize("content", [None, "", " \n", "no number"])
def test_no_whole_status_is_not_yet(runner, tmp_path, content):
    if content is not None:
        (tmp_path / "status").write_text(content, encoding="ascii")
    assert runner.read_status(tmp_path / "status") is None


def test_the_child_leaves_its_commands_status_and_no_temporary_file(runner, tmp_path):
    job = {"argv": [sys.executable, "-c", "import sys; sys.exit(7)"], "cwd": str(tmp_path), "env": dict(os.environ),
           "stdout": str(tmp_path / "out"), "stderr": str(tmp_path / "out"), "status": str(tmp_path / "status")}
    (tmp_path / "job.json").write_text(json.dumps(job), encoding="utf-8")
    assert runner.child(str(tmp_path / "job.json")) == 7 and runner.read_status(tmp_path / "status") == 7
    assert not (tmp_path / "status.part").exists()


@pytest.fixture
def windows_names(monkeypatch):
    """What the runner takes from Windows beside the commands it starts (stand-ins here): its user's names, and the
    "mbcs" encoding. With them its parent side runs on Linux too, where the suite allows no new skip."""
    monkeypatch.setenv("USERDOMAIN", "HOST")
    monkeypatch.setenv("USERNAME", "runner")

    def mbcs(name):
        return codecs.lookup("cp1252") if name == "mbcs" else None
    codecs.register(mbcs)   # asked last: Windows' own is found first
    yield
    codecs.unregister(mbcs)


@pytest.mark.parametrize("status", [0, 5])
def test_the_parent_waits_past_an_empty_status_file(runner, windows_names, tmp_path, monkeypatch, capfd, status):
    def run(command, **kwargs):
        if command[0] == "runas":
            folder = Path(command[-1]).parent
            (folder / "status").write_text("", encoding="ascii")   # created, not written yet

            def finish():
                REAL_SLEEP(0.3)
                (tmp_path / "log").write_bytes(b"775 passed\n")
                runner.write_status(folder / "status", status)
            threading.Thread(target=finish).start()
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(runner, "subprocess", SimpleNamespace(run=run))
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=time.monotonic, sleep=lambda s: REAL_SLEEP(0.01)))
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    assert runner.main(["--stdout", str(tmp_path / "log"), "--", "x"]) == status
    assert "775 passed" in capfd.readouterr().out


# --- the pins ---------------------------------------------------------------------------------------------------------

PINS = """# a comment
alpha==1.2.0  # why
beta==2.0; sys_platform == "win32"
gamma==2.0; sys_platform != "win32"
"""


def _versions(**installed):
    def version(name):
        if name not in installed:
            raise importlib.metadata.PackageNotFoundError(name)
        return installed[name]
    return version


@pytest.fixture
def pins(tmp_path):
    path = tmp_path / "requirements.txt"
    path.write_text(PINS, encoding="utf-8")
    return path


@pytest.mark.parametrize("platform, installed, found", [
    ("win32", {"alpha": "1.2.0", "beta": "2.0"}, []),
    ("win32", {"alpha": "1.2", "beta": "2.0"}, []),                                   # 1.2 is 1.2.0
    ("win32", {"alpha": "1.1.9", "beta": "2.0"}, ["alpha: 1.1.9 installed, the pin is ==1.2.0"]),
    ("win32", {"alpha": "1.2.0", "gamma": "2.0"}, ["beta: not installed, the pin is ==2.0"]),
    ("linux", {"alpha": "1.2.0", "gamma": "2.0"}, []),
    ("linux", {"alpha": "1.2.0", "beta": "2.0", "gamma": "2.1rc1"}, ["gamma: 2.1rc1 installed, the pin is ==2.0"]),
])
def test_each_pin_that_applies_here_is_compared(pins, platform, installed, found):
    from scripts.check_installed import differences
    assert differences(pins, _versions(**installed), {"sys_platform": platform}) == (found, 2)


def test_by_hand_it_exits_1_with_each_difference_and_the_command(tmp_path):
    pins = "pytest==0.0.1\nrelic-package-not-installed==1\n"
    (tmp_path / "requirements.txt").write_text(pins, encoding="utf-8")
    run = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_installed.py"), str(tmp_path)],
                         capture_output=True, text=True, timeout=120)
    assert run.returncode == 1 and "installed, the pin is ==0.0.1" in run.stdout, run.stdout + run.stderr
    assert "relic-package-not-installed: not installed" in run.stdout
    assert "pip install -r requirements.txt" in run.stdout


def test_the_release_check_reports_a_difference_and_never_fails_for_it(tmp_path, monkeypatch, capsys):
    from scripts import release_check
    for folder in ("scripts", "tests"):
        (tmp_path / folder).mkdir()
    (tmp_path / "scripts" / "release_check_tests.txt").write_text("tests/test_x.py\n", encoding="utf-8")
    (tmp_path / "tests" / "test_x.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(release_check, "run_bounded", lambda *a, **k: (0, "ok"))
    monkeypatch.setattr(release_check, "run_tests_step", lambda *a, **k: (0, "ok"))
    arguments = ["--code-root", str(tmp_path), "--app-root", str(tmp_path), "--min-free-gb", "0", "--beside-production"]

    (tmp_path / "requirements.txt").write_text("pytest==0.0.1\n", encoding="utf-8")
    assert release_check.main(arguments) == 0
    said = capsys.readouterr().out
    assert "pins: 1 of 1 differ from requirements.txt (reported, not a failure):" in said and "pytest: " in said

    (tmp_path / "requirements.txt").unlink()   # a report that cannot be made is not a failure either
    assert release_check.main(arguments) == 0
    assert "pins: could not be compared (FileNotFoundError); not a failure" in capsys.readouterr().out
