"""First release, round 10: no test can clear, or write into, a real run folder (tests/real_state.py,
tests/conftest.py).

The suite is the install gate and runs in production's own tree, beside production's run folders. A coordinator
built by a test took its run clean-up's folder from a default bound when src.ops was imported (the tree's real
output/), so every test whose run_cycle reached the clean-up un-stubbed freed the scene clips of each real run
older than a week that its own empty database did not know: 74 files of one real run in the install window of
2026-12-14. Made-up review cards were appended to real ledgers there as well, by the tests that followed a
test which executed src.config again on the same worker.

Two things hold now, and each is shown here on a stand-in tree (never on the real folder: a test that had to put
a file there to prove it cannot would be the fault itself):

- the application's names for its output folder are on a scratch folder before every test, the clean-up's
  default among them, so the code under test does not reach for the real folder;
- a write, a removal or a new folder under a real output/ is refused where it is made and fails its test,
  whatever aimed it there; a child process is outside that, and the session's comparison names what it changed.
"""
import ast
import importlib
import os
import shutil
import subprocess
import sys
import time
import warnings
from pathlib import Path

import pytest

from src import config, ops, retention
from tests import real_state
from tests.conftest import _REAL_STATE_GUARD, REAL_OUTPUT, ROOT

OLD = 30 * 86400   # the clean-up frees a finished run's scratch after 7 days


def _old_run(output: Path, name: str = "run_stand_in_topic_1700000000") -> Path:
    """A finished run's folder as a host keeps it, last changed a month ago: scene clips and a stage cache (what
    the run clean-up frees) beside a master and a card ledger (what it keeps)."""
    run = output / name
    (run / "motion").mkdir(parents=True)
    (run / "motion" / "scene_01.mp4").write_bytes(b"a scene clip")
    (run / "stage_cache").mkdir()
    (run / "stage_cache" / "narration.json").write_text("{}", encoding="utf-8")
    (run / "master.mp4").write_bytes(b"the master")
    (run / "cards.jsonl").write_text('{"kind": "review"}\n', encoding="utf-8")
    then = time.time() - OLD
    os.utime(run, (then, then))
    return run


def _files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def _coordinator(db, monkeypatch):
    """A coordinator as the run tests build one: its own database, the pre-flight answered, the production step
    stubbed. Its run clean-up is the real one."""
    import main
    coordinator = main.PipelineCoordinator(db)
    monkeypatch.setattr(coordinator.health_checker, "run_all",
                        lambda require_live=False, dry_run=False: {"all_passed": True, "details": {}})
    monkeypatch.setattr(coordinator, "_produce_and_publish",
                        lambda topic, run_id, *a, **k: {"status": "dry_run", "run_id": run_id, "topic_id": topic["id"]})
    monkeypatch.setattr(coordinator, "_finish_progress", lambda *a, **k: None)
    monkeypatch.setattr(coordinator, "_collect_findings", lambda *a, **k: None)
    return coordinator


def _cleaned(monkeypatch) -> list[Path]:
    """The folders the run clean-up is called on from here on (it still runs)."""
    asked, real = [], retention.free_run_intermediates

    def spy(output_dir, *args, **kwargs):
        asked.append(Path(output_dir))
        return real(output_dir, *args, **kwargs)
    monkeypatch.setattr(retention, "free_run_intermediates", spy)
    return asked


def _a_real_tree(tmp_path, monkeypatch) -> Path:
    """A stand-in application root holding a real old run, known to the guard as a root it protects (as the
    checkout and config.BASE_DIR are). The run is made before the guard knows the folder."""
    tree = tmp_path / "tree"
    _old_run(tree / "output")
    monkeypatch.setattr(_REAL_STATE_GUARD, "roots", sorted([*_REAL_STATE_GUARD.roots,
                                                             real_state._real(os.path.abspath(tree))]))
    return tree


# ---------------------------------------------------------------- the clean-up of a test's run cycle

def test_a_run_cycle_whose_clean_up_is_aimed_at_a_real_output_folder_cannot_clear_it(db, tmp_path, monkeypatch):
    """The fault as it happened, on a stand-in tree: the coordinator's clean-up names a real output folder (as the
    default bound at import named the checkout's), the test's database knows none of its runs, and run_cycle
    reaches the clean-up un-stubbed. Nothing of the old run is removed, no retention log is written beside it,
    and the refusal is on record for the test's teardown to fail on."""
    tree = _a_real_tree(tmp_path, monkeypatch)
    output = tree / "output"
    before = _files(output)
    assert "run_stand_in_topic_1700000000/motion/scene_01.mp4" in before
    coordinator = _coordinator(db, monkeypatch)
    coordinator.lifecycle_manager = ops.AssetLifecycleManager(output_dir=output, db=coordinator.db)
    asked = _cleaned(monkeypatch)
    _REAL_STATE_GUARD.take()
    result = coordinator.run_cycle("01_topic", dry_run=True, run_id="run_01_topic_1")
    found = _REAL_STATE_GUARD.take()   # taken: this test shows the refusal; left, its own teardown would fail on it
    assert result["status"] == "dry_run" and asked == [output]          # the cycle ran, through the clean-up
    assert _files(output) == before                                     # every file, byte for byte
    assert not (output / retention.LOG_NAME).exists()
    assert sorted(f.split(" <- ")[0] for f in found) == [
        "shutil.rmtree output/run_stand_in_topic_1700000000/motion",
        "shutil.rmtree output/run_stand_in_topic_1700000000/stage_cache"], found
    assert all("retention.py" in f and "free_run_intermediates" in f for f in found)   # the code that tried is named


def test_a_coordinators_own_clean_up_works_in_the_sessions_scratch_folder(db, monkeypatch, scratch_output_dir):
    """What a test's coordinator does unaided: its clean-up's folder is the session's scratch folder, never the
    checkout's output/, and it is still the real clean-up (an old finished run there is freed, its master kept)."""
    assert REAL_OUTPUT == config.BASE_DIR / "output" and REAL_OUTPUT == ROOT / "output"
    assert scratch_output_dir != REAL_OUTPUT and REAL_OUTPUT not in scratch_output_dir.parents
    coordinator = _coordinator(db, monkeypatch)
    assert coordinator.lifecycle_manager.output_dir == scratch_output_dir
    assert ops.AssetLifecycleManager().output_dir == scratch_output_dir
    old = _old_run(scratch_output_dir, f"run_stand_in_topic_{os.getpid()}_{time.time_ns()}")
    asked = _cleaned(monkeypatch)
    try:
        coordinator.run_cycle("01_topic", dry_run=True, run_id="run_01_topic_1")
        assert asked == [scratch_output_dir]
        assert not (old / "motion").exists() and not (old / "stage_cache").exists()
        assert (old / "master.mp4").read_bytes() == b"the master" and (old / "cards.jsonl").is_file()
    finally:
        shutil.rmtree(old, ignore_errors=True)
    assert not _REAL_STATE_GUARD.found


def test_a_test_that_executes_the_settings_again_does_not_put_the_real_folder_back(scratch_output_dir):
    """importlib.reload(src.config) defines OUTPUT_DIR again as the application root's output/. The names are sent
    to the scratch folder before every test (output_folder_is_scratch), so the tests that follow on the same
    worker do not write there: this is how made-up cards reached output/run_stone/cards.jsonl and others."""
    assert config.OUTPUT_DIR == scratch_output_dir
    try:
        importlib.reload(config)
        assert config.OUTPUT_DIR == REAL_OUTPUT                        # the hazard, for the rest of this test
        assert real_state.send_output_folder_to(scratch_output_dir, REAL_OUTPUT) == ["src.config.OUTPUT_DIR"]
        assert config.OUTPUT_DIR == scratch_output_dir                 # what the next test's fixture does
    finally:
        config.OUTPUT_DIR = scratch_output_dir
    assert real_state.send_output_folder_to(scratch_output_dir, REAL_OUTPUT) == []   # nothing else held it


def test_every_name_for_the_output_folder_is_sent_to_the_scratch_folder_and_back(tmp_path):
    import main
    real, scratch = tmp_path / "real", tmp_path / "scratch"
    held = {"src.config": config.OUTPUT_DIR, "main": main.OUTPUT_DIR, "src.ops": ops.OUTPUT_DIR}
    defaults = ops.AssetLifecycleManager.__init__.__defaults__
    try:
        for name in held:
            sys.modules[name].OUTPUT_DIR = real
        ops.AssetLifecycleManager.__init__.__defaults__ = (real,) + defaults[1:]
        moved = real_state.send_output_folder_to(scratch, real)
        assert sorted(moved) == ["main.OUTPUT_DIR", "src.config.OUTPUT_DIR", "src.ops.AssetLifecycleManager's default",
                                 "src.ops.OUTPUT_DIR"]
        assert config.OUTPUT_DIR == main.OUTPUT_DIR == ops.OUTPUT_DIR == scratch
        assert ops.AssetLifecycleManager().output_dir == scratch
        assert ops.AssetLifecycleManager.__init__.__defaults__[1:] == defaults[1:]   # the retention days stay
        assert real_state.send_output_folder_to(scratch, real) == []                  # a test's own folder stays
        assert len(real_state.send_output_folder_to(real, scratch)) == 4              # the session's end
        assert ops.AssetLifecycleManager().output_dir == real
    finally:
        for name, folder in held.items():
            sys.modules[name].OUTPUT_DIR = folder
        ops.AssetLifecycleManager.__init__.__defaults__ = defaults


def _at_import(tree: ast.Module) -> list[str]:
    """Where a module names OUTPUT_DIR in code that runs when it is imported: outside every function body (a
    function's defaults, decorators and annotations run at import; its body does not)."""
    found = []

    def names(node, where):
        for inner in ast.walk(node):
            if (isinstance(inner, ast.Name) and inner.id == "OUTPUT_DIR") \
                    or (isinstance(inner, ast.Attribute) and inner.attr == "OUTPUT_DIR") \
                    or (isinstance(inner, ast.alias) and inner.name == "OUTPUT_DIR"):
                found.append(where)

    def visit(body, scope):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for part in [*node.args.defaults, *node.args.kw_defaults, *node.decorator_list]:
                    if part is not None:
                        names(part, f"a default of {scope}{node.name}")
            elif isinstance(node, ast.ClassDef):
                visit(node.body, f"{scope}{node.name}.")
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                names(node, "import")
            elif isinstance(node, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                for field in ("test", "iter", "items"):
                    part = getattr(node, field, None)
                    for item in part if isinstance(part, list) else [part] if part is not None else []:
                        names(item, f"{scope}module code")
                for field in ("body", "orelse", "finalbody"):
                    visit(getattr(node, field, []), scope)
                for handler in getattr(node, "handlers", []):
                    visit(handler.body, scope)
            else:
                names(node, f"{scope}module code")
    visit(tree.body, "")
    return found


def test_the_names_bound_at_import_are_the_ones_the_harness_sends_to_the_scratch_folder():
    """Every place the application names its output folder in code that runs at import, by file. The fixture
    re-points exactly these (a module's own OUTPUT_DIR, and AssetLifecycleManager's default); everything else
    reads config.OUTPUT_DIR, or imports the name, when it is called. A new default or module constant bound to the
    folder at import changes this list: send it to the scratch folder too (real_state.send_output_folder_to), or
    read the folder when the code is called."""
    found = {}
    for path in [ROOT / "main.py", *sorted(p for folder in ("src", "scripts", "deployment")
                                           for p in (ROOT / folder).rglob("*.py"))]:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")   # a source's own escape warnings are not this test's
            at_import = _at_import(ast.parse(path.read_text(encoding="utf-8")))
        if at_import:
            found[path.relative_to(ROOT).as_posix()] = sorted(at_import)
    assert found == {
        "main.py": ["import"],
        "scripts/export_script_library.py": ["import"],            # from main, when a test loads the script
        "src/config.py": ["module code", "module code"],            # its definition, and the folders made at import
        "src/ops.py": ["a default of AssetLifecycleManager.__init__", "import"],
    }


# ---------------------------------------------------------------- the refusal, on a stand-in tree and on the real one

def test_every_way_to_change_a_real_output_folder_is_recognised(tmp_path):
    root = tmp_path / "root"
    run = _old_run(root / "output")
    guard = real_state.Guard({root})
    clip, elsewhere = run / "motion" / "scene_01.mp4", tmp_path / "elsewhere.bin"
    changes = [("open", (str(run / "cards.jsonl"), "a", 0)), ("open", (str(root / "output" / "new.json"), "w", 0)),
               ("open", (str(clip), None, os.O_WRONLY | os.O_CREAT)),
               ("os.remove", (str(clip), -1)), ("os.truncate", (str(clip), 0)),
               ("shutil.rmtree", (str(run / "motion"), None)), ("shutil.rmtree", (str(root / "output"), None)),
               ("os.rmdir", (str(run / "motion"), -1)),
               ("os.mkdir", (str(root / "output" / "run_new_1"), 0o777, -1)),
               ("os.rename", (str(clip), str(elsewhere), -1, -1)),
               ("os.replace", (str(elsewhere), str(clip), -1, -1)),
               ("shutil.move", (str(run), str(tmp_path / "moved"))), ("shutil.copyfile", (str(elsewhere), str(clip))),
               ("os.utime", (str(run), None, None, -1)),
               ("os.link", (str(elsewhere), str(run / "second-name"), -1, -1)),
               ("os.symlink", (str(elsewhere), str(run / "a-link"), -1)),
               ("_winapi.CreateJunction", (str(tmp_path), str(run / "a-junction")))]
    for event, args in changes:
        assert guard._hits(event, args), (event, args)
    assert {event for event, _ in changes} >= real_state.TREE_EVENTS
    if sys.platform == "win32":
        assert guard._hits("os.remove", (str(clip).upper(), -1))
        assert guard._hits("os.remove", ("\\\\?\\" + str(clip), -1))
    # read, listed and measured as before; a folder that is there may be asked for again (mkdir(exist_ok=True))
    for event, args in [("open", (str(run / "cards.jsonl"), "r", 0)), ("open", (str(clip), "rb", 0)),
                        ("os.mkdir", (str(root / "output"), 0o777, -1)), ("os.mkdir", (str(run), 0o777, -1)),
                        ("shutil.copyfile", (str(clip), str(elsewhere))),
                        ("os.rmdir", (str(run / "motion"), 7)), ("os.mkdir", ("run_new_1", 0o777, 7)),
                        ("shutil.rmtree", (str(tmp_path / "moved"), None)),
                        ("os.mkdir", (str(tmp_path / "x"), 0o777, -1))]:
        assert not guard._hits(event, args), (event, args)


def _refused(act) -> list[str]:
    _REAL_STATE_GUARD.take()
    with pytest.raises(real_state.RealStateRefused):
        act()
    found = _REAL_STATE_GUARD.take()
    assert len(found) == 1, found
    return found


def test_the_checkouts_own_output_folder_cannot_be_written_or_cleared():
    """On the real folder, with calls that change nothing even where no guard stands (a name that is not there: an
    append is the one that would make a file, and it is shown known to the guard before it is tried)."""
    gone = REAL_OUTPUT / "run_that_no_host_has_1" / "motion"
    assert not gone.parent.exists()
    for event, args in [("open", (str(gone.parent / "cards.jsonl"), "a", 0)), ("shutil.rmtree", (str(gone), None)),
                        ("os.mkdir", (str(gone), 0o777, -1)), ("os.remove", (str(gone / "scene_01.mp4"), -1))]:
        assert _REAL_STATE_GUARD._hits(event, args), event
    assert _refused(lambda: shutil.rmtree(gone))[0].startswith("shutil.rmtree output/run_that_no_host_has_1/motion")
    assert "test_real_output_guard.py" in _refused(lambda: os.remove(gone / "scene_01.mp4"))[0]
    _refused(lambda: os.mkdir(gone))
    _refused(lambda: os.rmdir(gone))
    found = _refused(lambda: open(gone.parent / "cards.jsonl", "a", encoding="utf-8"))   # noqa: SIM115
    assert found[0].startswith("open output/run_that_no_host_has_1/cards.jsonl")
    assert not gone.parent.exists()
    REAL_OUTPUT.mkdir(parents=True, exist_ok=True)      # the folder itself, which is there: not a change
    assert sorted(p.name for p in REAL_OUTPUT.iterdir()) is not None and not _REAL_STATE_GUARD.found   # and it is read


def test_a_database_cannot_be_made_under_a_real_output_folder(tmp_path):
    """sqlite writes its own files, past the "open" event: the connection is refused, as the real database's is."""
    import sqlite3
    root = tmp_path / "root"
    _old_run(root / "output")
    guard = real_state.Guard({root})
    inside = root / "output" / "run_stand_in_topic_1700000000" / "state.db"
    assert guard._hits("sqlite3.connect", (str(inside),)) and guard._hits("sqlite3.connect", (inside.as_uri(),))
    assert guard._hits("sqlite3.connect", (str(root / "logs" / "x.db"),))
    assert not guard._hits("sqlite3.connect", (str(tmp_path / "other.db"),))
    assert not guard._hits("sqlite3.connect", (":memory:",))
    made = REAL_OUTPUT / "run_that_no_host_has_1.db"
    assert not made.exists()
    assert _refused(lambda: sqlite3.connect(made))[0].startswith("sqlite3.connect output/run_that_no_host_has_1.db")
    assert not made.exists()


def test_a_clean_up_the_guard_refused_says_what_it_could_not_free_and_logs_nothing(tmp_path, monkeypatch, caplog):
    """The clean-up itself, aimed at a real folder with apply on: each removal is refused before its first delete
    (shutil.rmtree announces the folder), the code passes the refusal over as any OSError, and counts nothing."""
    tree = _a_real_tree(tmp_path, monkeypatch)
    before = _files(tree / "output")
    _REAL_STATE_GUARD.take()
    with caplog.at_level("WARNING"):
        result = retention.free_run_intermediates(tree / "output", None, 7, apply=True)
    assert len(_REAL_STATE_GUARD.take()) == 2
    assert result["purged_count"] == 0 and result["runs"] == [] and _files(tree / "output") == before
    assert caplog.text.count("Could not free") == 2 and "real state" in caplog.text


# ---------------------------------------------------------------- a child process: the session's comparison

def test_the_session_sees_what_a_child_process_did_to_the_output_folder(tmp_path):
    root = tmp_path / "root"
    (root / "data" / "host").mkdir(parents=True)
    (root / "logs").mkdir()
    run = _old_run(root / "output")
    before = real_state.session_state(root)["fails"]
    assert before["output/run_stand_in_topic_1700000000/master.mp4"].startswith("10 bytes, modified ")
    assert before["output/run_stand_in_topic_1700000000/motion/"] == "folder"
    assert real_state.changed_since(before, real_state.session_state(root)["fails"]) == []
    child = ("import shutil, sys; from pathlib import Path; run = Path(sys.argv[1]); shutil.rmtree(run / 'motion'); "
             "open(run / 'cards.jsonl', 'a').write('made up\\n'); (run.parent / 'run_new_1').mkdir(); "
             "(run.parent / 'retention_log.jsonl').write_text('{}')")
    subprocess.run([sys.executable, "-c", child, str(run)], check=True, timeout=120)
    after = real_state.session_state(root)["fails"]
    changed = [line.split(": ")[0] for line in real_state.changed_since(before, after)]
    assert changed == ["output/retention_log.jsonl", "output/run_new_1/",
                       "output/run_stand_in_topic_1700000000/cards.jsonl",
                       "output/run_stand_in_topic_1700000000/motion/",
                       "output/run_stand_in_topic_1700000000/motion/scene_01.mp4"]


def test_the_session_holds_the_output_folder_it_started_with():
    source = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert "real_state.OUTPUT" in source and real_state.OUTPUT in real_state.WRITE_DIRS
    assert any(name.startswith("output/") for name in real_state.session_state(ROOT)["fails"]) \
        or not any(REAL_OUTPUT.iterdir())
    fixture = source.split("def output_folder_is_scratch", 1)[1].split("\ndef ", 1)[0]
    before, after = fixture.split("    yield\n", 1)      # at the test's start, and again at its end
    assert "send_output_folder_to(scratch_output_dir, REAL_OUTPUT)" in before
    assert "send_output_folder_to(scratch_output_dir, REAL_OUTPUT)" in after
    assert "autouse=True" in source.split("def output_folder_is_scratch", 1)[0].rsplit("@pytest.fixture", 1)[1]
