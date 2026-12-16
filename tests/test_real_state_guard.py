"""First release, M1: the suite also runs in the production tree (an install window), so no test may open that
tree's real database, or write its logs, host state or .env (tests/real_state.py, tests/conftest.py)."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from src import audio_engine, config, db, music
from src.db import PipelineDatabase
from tests import real_state, tracked_writes
from tests.conftest import _REAL_STATE_GUARD, REAL_DATABASE, ROOT


def _refused(act) -> list[str]:
    """What the guard recorded for `act`, which must be refused; taken, so this test's own teardown passes."""
    _REAL_STATE_GUARD.take()
    with pytest.raises(real_state.RealStateRefused):
        act()
    found = _REAL_STATE_GUARD.take()
    assert len(found) == 1, found
    return found


def test_the_real_database_is_where_production_keeps_it():
    assert REAL_DATABASE == config.DATA_DIR / "pipeline.db"
    assert REAL_DATABASE == ROOT / "data" / "pipeline.db"   # no launcher variable moves the tests' application root


def _real_state_now() -> dict:
    """What the session compares, for a test that shows it left the real state alone; nothing to compare (an empty
    record both times) in a checkout whose own bot is running and says so (real_state.BESIDE_A_BOT)."""
    return {} if real_state.beside_a_running_bot(ROOT) else real_state.session_state(ROOT)["fails"]


def test_a_database_opened_without_a_path_is_the_tests_own(tmp_path_factory):
    before = _real_state_now()
    opened = PipelineDatabase()
    assert opened.db_path != REAL_DATABASE and opened.db_path == db.DB_PATH
    assert Path(tmp_path_factory.getbasetemp()) in opened.db_path.parents
    assert opened.db_path.is_file() and opened.list_all_topics()        # made and synced there, as a new install's
    assert _real_state_now() == before


def test_each_test_starts_with_an_empty_database_of_its_own():
    first = PipelineDatabase()
    first.record_media_usage("elevenlabs-music", "made-up.mp3", 1.25, stage="media", units=15657)
    with first._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM media_usage").fetchone()[0] == 1   # this test's row and no other's


def test_the_usage_recorders_write_the_tests_own_ledger(tmp_path):
    """The code paths that wrote made-up spend into the real ledger: the voice and music recorders open the
    database themselves, without a path."""
    before = _real_state_now()
    audio_engine.AudioEngine._record_voice_usage("elevenlabs", "creator", 1200, tmp_path / "voice.mp3")
    music._record_music_usage("music_elevenlabs.mp3", 1438)
    with PipelineDatabase()._conn() as conn:
        rows = conn.execute("SELECT provider, item FROM media_usage ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("elevenlabs", "voice.mp3"), ("elevenlabs-music", "music_elevenlabs.mp3")]
    assert _real_state_now() == before
    assert not _REAL_STATE_GUARD.found


@pytest.mark.parametrize("name", [
    lambda: REAL_DATABASE, lambda: str(REAL_DATABASE), lambda: f"file:{REAL_DATABASE.as_posix()}?mode=ro",
    lambda: REAL_DATABASE.as_uri() + "?mode=ro", lambda: str(REAL_DATABASE) + "-wal",
    lambda: str(REAL_DATABASE).upper() if sys.platform == "win32" else str(REAL_DATABASE)],
    ids=["path", "text", "uri", "file-uri", "write-ahead log", "other case"])
def test_connecting_to_the_real_database_is_refused_and_recorded(name):
    existed = REAL_DATABASE.exists()
    found = _refused(lambda: sqlite3.connect(name(), uri=str(name()).startswith("file:")))
    assert found[0].startswith("sqlite3.connect data/pipeline.db")
    assert "test_real_state_guard.py" in found[0]           # the code that reached for it is named
    assert REAL_DATABASE.exists() == existed                # refused before the file is made or opened


def test_the_real_database_named_outright_is_refused_too():
    found = _refused(lambda: PipelineDatabase(REAL_DATABASE))
    assert "db.py" in found[0] and "_init_db" in found[0]


def test_the_real_database_file_cannot_be_read_copied_or_removed(tmp_path):
    import os
    import shutil
    # The three calls below would copy over, move and delete the real database for real: nothing but the refusal
    # stands between them and it, so the guard is shown to know these very paths before any of them runs.
    for path in (REAL_DATABASE, str(REAL_DATABASE) + "-shm"):
        assert _REAL_STATE_GUARD.is_database(real_state._norm(path)), path
    assert _refused(lambda: open(REAL_DATABASE, "rb"))[0].startswith("open data/pipeline.db")   # noqa: SIM115
    _refused(lambda: shutil.copyfile(tmp_path / "other.db", REAL_DATABASE))
    _refused(lambda: os.replace(REAL_DATABASE, tmp_path / "moved.db"))
    _refused(lambda: os.remove(str(REAL_DATABASE) + "-shm"))


@pytest.mark.parametrize("inner", ["logs/pipeline.log", "logs/new/deep.log", "data/host/assets/x/credits.json",
                                   ".env", ".env.reconcile-20261212t000000z.bak"])
def test_logs_host_state_and_env_cannot_be_written(inner):
    path = ROOT / inner
    existed = path.exists()
    found = _refused(lambda: open(path, "a", encoding="utf-8"))   # noqa: SIM115
    assert found[0].startswith(f"open {inner}")
    assert path.exists() == existed


def test_a_refusal_the_code_swallowed_still_fails_its_test():
    """The usage recorders catch every exception: the record is what the teardown (real_state_untouched) fails on."""
    _REAL_STATE_GUARD.take()
    try:
        sqlite3.connect(REAL_DATABASE)
    except Exception:  # noqa: BLE001 - as the code under test would
        pass
    assert len(_REAL_STATE_GUARD.found) == 1
    assert len(_REAL_STATE_GUARD.take()) == 1 and not _REAL_STATE_GUARD.found


def test_what_the_release_ships_is_still_read_and_other_databases_still_open(tmp_path):
    assert (config.TOPICS_DIR / "topic_bank.json").read_text(encoding="utf-8").startswith(("[", "{"))
    assert (ROOT / ".env.example").read_text(encoding="utf-8")            # the tracked template is not a .env
    with open(ROOT / "data" / "topics" / "topic_bank.json", "rb") as shipped:
        assert shipped.read(1)
    for name in (tmp_path / "data" / "pipeline.db", ":memory:", ""):
        if isinstance(name, Path):
            name.parent.mkdir(parents=True)
        sqlite3.connect(name).close()
    assert PipelineDatabase(tmp_path / "data" / "pipeline.db").list_all_topics()
    assert not _REAL_STATE_GUARD.found


@pytest.mark.parametrize("name, expected", [
    ("file:data/pipeline.db?mode=ro", "data/pipeline.db"), ("file:data/pipeline.db#x", "data/pipeline.db"),
    ("file:a%20b.db", "a b.db"), (b"data/pipeline.db", "data/pipeline.db")])
def test_a_database_name_is_read_as_sqlite_reads_it(name, expected, monkeypatch, tmp_path):
    import os
    monkeypatch.chdir(tmp_path)
    assert real_state.database_file(name) == os.path.normcase(str(tmp_path / expected))


@pytest.mark.parametrize("name", [":memory:", "", "file::memory:?cache=shared", None, 7])
def test_a_database_in_memory_names_no_file(name):
    assert real_state.database_file(name) is None


def test_a_file_uri_with_a_drive_or_a_host_names_its_path():
    want = real_state.database_file(str(REAL_DATABASE))
    assert real_state.database_file("file:///" + REAL_DATABASE.as_posix().lstrip("/")) == want
    assert real_state.database_file("file://localhost/" + REAL_DATABASE.as_posix().lstrip("/")) == want


# The session's check (pytest_sessionfinish): what a child process writes, which no hook in this process sees.

def _root(tmp_path) -> Path:
    root = tmp_path / "application"
    (root / "data" / "host").mkdir(parents=True)
    (root / "logs").mkdir()
    with sqlite3.connect(root / "data" / "pipeline.db") as conn:
        conn.execute("CREATE TABLE media_usage (item TEXT)")
    return root


def test_the_session_sees_a_row_a_child_process_wrote_to_the_database(tmp_path):
    root = _root(tmp_path)
    before = real_state.session_state(root)
    assert real_state.changed_since(before["fails"], real_state.session_state(root)["fails"]) == []
    child = ("import sqlite3, sys\nwith sqlite3.connect(sys.argv[1]) as c:\n"
             "    c.execute(\"INSERT INTO media_usage VALUES ('made-up.mp3')\")")
    subprocess.run([sys.executable, "-c", child, str(root / "data" / "pipeline.db")], check=True, timeout=120)
    changed = real_state.changed_since(before["fails"], real_state.session_state(root)["fails"])
    assert len(changed) == 1 and changed[0].startswith("data/pipeline.db: ") and "sha256" in changed[0]


def test_the_session_sees_a_database_that_was_not_there_before(tmp_path):
    root = tmp_path / "application"
    root.mkdir()
    before = real_state.session_state(root)
    assert before["fails"]["data/pipeline.db"] == "absent"
    PipelineDatabase(root / "data" / "pipeline.db")
    changed = real_state.changed_since(before["fails"], real_state.session_state(root)["fails"])
    assert [line.split(":")[0] for line in changed] == ["data/pipeline.db"] and "absent -> " in changed[0]


def test_the_session_sees_rows_left_in_the_write_ahead_log(tmp_path):
    root = _root(tmp_path)
    keeper = sqlite3.connect(root / "data" / "pipeline.db")
    try:
        keeper.execute("PRAGMA journal_mode=WAL")
        keeper.execute("PRAGMA wal_autocheckpoint=0")
        before = real_state.session_state(root)
        keeper.execute("INSERT INTO media_usage VALUES ('still in the log')")
        keeper.commit()
        changed = real_state.changed_since(before["fails"], real_state.session_state(root)["fails"])
        assert any(line.startswith("data/pipeline.db-wal: ") for line in changed)
    finally:
        keeper.close()


def test_the_session_sees_host_state_and_env_change_and_reports_logs_apart(tmp_path):
    root = _root(tmp_path)
    (root / "data" / "host" / "kept.json").write_text("{}", encoding="utf-8")
    (root / ".env").write_text("A=1\n", encoding="utf-8")
    before = real_state.session_state(root)
    (root / "data" / "host" / "kept.json").write_text('{"changed": true}', encoding="utf-8")
    (root / "data" / "host" / "new.json").write_text("{}", encoding="utf-8")
    (root / ".env").write_text("A=1\nB=2\n", encoding="utf-8")
    (root / "logs" / "pipeline.log").write_text("a line\n", encoding="utf-8")
    after = real_state.session_state(root)
    names = [line.split(":")[0] for line in real_state.changed_since(before["fails"], after["fails"])]
    assert names == [".env", "data/host/kept.json", "data/host/new.json"]
    assert [line.split(":")[0] for line in real_state.changed_since(before["reported"], after["reported"])] == [
        "logs/pipeline.log"]
    assert "A=1" not in repr(after) and "sha256" not in after["fails"][".env"]   # .env is never read


def test_this_session_holds_the_real_state_it_started_with(request):
    """The proof for the whole run is the session's own check (tests/conftest.py, pytest_sessionfinish): it fails
    the run when the real database, data/host/ or .env changed between the session's start and its end. This test
    shows that the check is armed, and that nothing has reached the real database in this process so far."""
    source = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    finish = source.split("def pytest_sessionfinish", 1)[1].split("\ndef ", 1)[0]
    assert "real_state.session_state(" in finish and "session.exitstatus = pytest.ExitCode.TESTS_FAILED" in finish
    assert "_real_state_before = real_state.session_state(" in source.split("def pytest_sessionstart", 1)[1]
    assert "real_state_untouched" in request.fixturenames                # the per-test check is always on
    assert not _REAL_STATE_GUARD.found


# Round 6 (the fourth fixes review, S3 to S6): what the comparison compares, how a path is recognised, the escape
# for a development checkout whose own bot is running.

def test_a_database_touched_with_the_same_bytes_has_not_changed(tmp_path):
    import os
    root = _root(tmp_path)
    before = real_state.session_state(root)["fails"]
    assert "sha256" in before["data/pipeline.db"] and "modified" not in before["data/pipeline.db"]
    os.utime(root / "data" / "pipeline.db", (1_700_000_000, 1_700_000_000))
    assert real_state.changed_since(before, real_state.session_state(root)["fails"]) == []
    os.utime(root / "data" / "host", None)
    (root / "data" / "host" / "kept.json").write_text("{}", encoding="utf-8")   # host state: its time counts
    assert len(real_state.changed_since(before, real_state.session_state(root)["fails"])) == 1


def test_the_write_ahead_log_is_compared_by_content_and_an_empty_one_is_no_log(tmp_path):
    root = _root(tmp_path)
    wal = root / "data" / "pipeline.db-wal"
    absent = real_state.session_state(root)["fails"]
    wal.write_bytes(b"")
    assert real_state.changed_since(absent, real_state.session_state(root)["fails"]) == []   # a reader's leftover
    wal.write_bytes(b"frames-one")
    first = real_state.session_state(root)["fails"]
    wal.write_bytes(b"frames-two")                                                           # the same size
    changed = real_state.changed_since(first, real_state.session_state(root)["fails"])
    assert len(changed) == 1 and changed[0].startswith("data/pipeline.db-wal: ") and "sha256" in changed[0]


def _guard(tmp_path):
    root = _root(tmp_path)
    return root, real_state.Guard({root})


def test_a_path_is_recognised_however_it_is_spelled(tmp_path):
    import os
    root, guard = _guard(tmp_path)
    database = root / "data" / "pipeline.db"
    spellings = [database, root / "data" / ".." / "data" / "pipeline.db", str(database) + "-wal"]
    if sys.platform == "win32":
        spellings += ["\\\\?\\" + str(database), str(database).upper()]
    for name in spellings:
        assert guard._hits("open", (str(name), "rb", 0)), name
        assert guard._hits("sqlite3.connect", (str(name),)), name
    link = tmp_path / "another-name"
    try:
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(root), str(link))
        else:
            os.symlink(root, link, target_is_directory=True)
    except OSError:
        pytest.skip("no link can be made here")
    try:
        try:
            os.stat(link)
        except OSError:
            # Windows can refuse to follow a junction an ordinary user made (WinError 448 in an SSH session on the
            # production VM). Then no file is reachable through the link, so the guard has nothing to recognise
            with pytest.raises(OSError):
                open(link / "data" / "pipeline.db", "rb").close()
            pytest.skip("this session cannot follow a link it made, so no file is reachable through one")
        assert guard._hits("open", (str(link / "data" / "pipeline.db"), "rb", 0))        # through a link to the root
        assert guard._hits("open", (str(link / "data" / "host" / "x.json"), "w", 0))
        assert guard._hits("open", (str(link / ".env"), "r", 0))
        assert not guard._hits("open", (str(link / "data" / "topics.json"), "w", 0))
    finally:
        os.rmdir(link) if sys.platform == "win32" else os.unlink(link)


def test_re_timing_and_hard_links_of_the_real_state_are_refused(tmp_path):
    root, guard = _guard(tmp_path)
    database, kept = root / "data" / "pipeline.db", root / "data" / "host" / "kept.json"
    assert guard._hits("os.utime", (str(database), None, None, -1))
    assert guard._hits("os.utime", (str(kept), None, None, -100))
    assert guard._hits("os.utime", (str(root / ".env"), None, None, -1))
    assert guard._hits("os.link", (str(database), str(tmp_path / "second-name.db"), -1, -1))
    assert guard._hits("os.link", (str(tmp_path / "x"), str(root / "logs" / "pipeline.log"), -1, -1))
    assert not guard._hits("os.utime", (str(root / "data" / "topics.json"), None, None, -1))
    assert not guard._hits("os.utime", (str(database), None, None, 7))      # relative to an open directory
    assert not guard._hits("os.link", (str(tmp_path / "a"), str(tmp_path / "b"), -1, -1))


def test_the_real_database_cannot_be_re_timed_or_linked(tmp_path):
    import os
    for path in (REAL_DATABASE, ROOT / "logs" / "pipeline.log"):
        assert _REAL_STATE_GUARD._hits("os.utime", (str(path), None, None, -1)), path   # before the calls below
    found = _refused(lambda: os.utime(REAL_DATABASE))
    assert found[0].startswith("os.utime data/pipeline.db")
    _refused(lambda: os.link(REAL_DATABASE, tmp_path / "second-name.db"))
    _refused(lambda: os.utime(ROOT / "logs" / "pipeline.log"))


def test_a_file_that_is_only_read_is_looked_at_by_name_alone(tmp_path, monkeypatch):
    """The hook runs for every file a test opens: a read whose name cannot be the database's or a .env file's is
    answered without resolving its path (about a tenth of the suite's time before this)."""
    root, guard = _guard(tmp_path)
    resolved = []
    monkeypatch.setattr(real_state, "_norm", lambda path: resolved.append(path) or None)
    assert guard._hits("open", (str(root / "data" / "topics.json"), "r", 0)) == []
    assert guard._hits("open", (str(tmp_path / "frame.png"), "rb", 0)) == []
    assert guard._hits("open", (7, "rb", 0)) == [] and resolved == []
    guard._hits("open", (str(root / "data" / "pipeline.db"), "rb", 0))
    guard._hits("open", (str(root / ".env"), "r", 0))
    guard._hits("open", (str(tmp_path / "frame.png"), "wb", 0))                 # a write is always resolved
    assert len(resolved) == 3


def test_the_escape_for_a_checkout_whose_own_bot_is_running_names_that_checkout(tmp_path, monkeypatch):
    assert real_state.BESIDE_A_BOT.startswith("RELIC_")       # the install notes list every RELIC_ variable set
    monkeypatch.delenv(real_state.BESIDE_A_BOT, raising=False)
    assert not real_state.beside_a_running_bot(ROOT)
    for value in ("1", "true", str(tmp_path), ""):
        monkeypatch.setenv(real_state.BESIDE_A_BOT, value)
        assert not real_state.beside_a_running_bot(ROOT), value
    monkeypatch.setenv(real_state.BESIDE_A_BOT, str(ROOT))
    assert real_state.beside_a_running_bot(ROOT) and not real_state.beside_a_running_bot(tmp_path)
    assert _real_state_now() == {}                             # the two in-test comparisons compare nothing then


def test_the_escape_turns_only_the_sessions_comparison_into_a_report():
    source = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    finish = source.split("def pytest_sessionfinish", 1)[1].split("\ndef ", 1)[0]
    reported, failed = finish.split("elif written:", 1)
    reported = reported.split("if written and real_state.beside_a_running_bot(", 1)[1]
    assert "exitstatus" not in reported and "reported, not failed" in reported
    assert "session.exitstatus = pytest.ExitCode.TESTS_FAILED" in failed
    untouched = source.split("def real_state_untouched", 1)[1].split("\ndef ", 1)[0]
    assert "beside_a_running_bot" not in untouched             # a test that reaches the real state still fails


# Round 10: the host's own audio (data/music/<mood>/, gitignored). Production keeps its library's tracks there; a
# clean checkout has none.

def test_a_test_sees_none_of_the_hosts_music_audio(tmp_path_factory):
    """music.load_library() lists a record only when its audio is under music.MUSIC_DIR. With the host's audio
    seen, a test's run picked a real library track where a clean checkout bought its stubbed score (the run-cost
    test failed in production's tree), and a Remove decided on the copied library would have moved a real file
    aside (music.review_track). The folder a test sees is its own and empty (tests/conftest.py, no_repo_writes);
    the shipped records are still read."""
    assert music.MUSIC_DIR != config.DATA_DIR / "music"
    assert Path(tmp_path_factory.getbasetemp()) in music.MUSIC_DIR.parents
    shipped = json.loads((config.DATA_DIR / "music" / "library.json").read_text(encoding="utf-8"))
    assert shipped and music.load_library() == []
    assert [t["file"] for t in music.load_library(available_only=False)] == [t["file"] for t in shipped]
    assert music.pick_library_track("mysterious", 30, strict=True) is None


# ------------------------------------------------------------------------------------------------ round 11
# The review of round 10: a refusal that hung its test, a guarded folder that is a link out of the root, two routes
# the hook did not know, and the host's music audio.

def _known_to_the_guard(monkeypatch, root: Path) -> None:
    """`root` is a root the installed guard protects (as the checkout is) until the patch is undone."""
    monkeypatch.setattr(_REAL_STATE_GUARD, "roots",
                        sorted([*_REAL_STATE_GUARD.roots, real_state._real(os.path.abspath(root))]))


def _link(target: Path, link: Path) -> None:
    """A junction (Windows) or a symbolic link naming the folder `target`; the test is skipped where none can be
    made, or where this session cannot follow one it made (WinError 448 in an SSH session on the production VM)."""
    try:
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            os.symlink(target, link, target_is_directory=True)
    except OSError:
        pytest.skip("no link to a folder can be made here")
    try:
        os.stat(link)
    except OSError:
        _unlink(link)
        pytest.skip("this session cannot follow a link it made, so no file is reachable through one")


def _unlink(link: Path) -> None:
    os.rmdir(link) if sys.platform == "win32" else os.unlink(link)


def test_a_refusal_is_not_an_error_that_is_tried_again():
    """tempfile (Windows), and the application's own atomic writers, try again on a PermissionError. A refusal is
    an OSError that is none of the kinds anything retries; code that passes over any OSError still passes over it."""
    for refusal in (real_state.RealStateRefused, tracked_writes.TrackedWriteRefused):
        assert issubclass(refusal, OSError)
        assert not issubclass(refusal, (PermissionError, FileExistsError, InterruptedError, BlockingIOError))


def test_a_refused_temporary_file_fails_at_once(tmp_path, monkeypatch):
    """tempfile.mkstemp(dir=<a guarded folder>) and mkdtemp, as the application's atomic writers call them
    (src/checkpoints.py, src/lineage.py): one refusal each, raised to the caller, nothing made. While a refusal was
    a PermissionError, Windows' tempfile took the next name up to TMP_MAX times: set small here, so this test ends
    (and fails, on FileExistsError and the count) should a refusal ever be tried again."""
    monkeypatch.setattr(tempfile, "TMP_MAX", 4)
    root = tmp_path / "root"
    (root / "output" / "run_1").mkdir(parents=True)
    _known_to_the_guard(monkeypatch, root)
    for make in (tempfile.mkstemp, tempfile.mkdtemp):
        found = _refused(lambda make=make: make(dir=root / "output" / "run_1", prefix="checkpoint."))
        assert found[0].startswith(("open output/run_1/checkpoint.", "os.mkdir output/run_1/checkpoint.")), found
    assert not list((root / "output" / "run_1").iterdir())


def test_a_refused_temporary_file_in_a_release_owned_folder_fails_at_once(tmp_path, monkeypatch):
    """The same for the tracked-tree guard (tests/tracked_writes.py), on a stand-in checkout: its hook is given the
    open that tempfile makes, as the installed one is by the interpreter."""
    monkeypatch.setattr(tempfile, "TMP_MAX", 4)
    owned = tmp_path / "checkout"
    owned.mkdir()
    monkeypatch.setattr(tracked_writes, "ignored", lambda path, root=None: False)
    guard, opened = tracked_writes.Guard(set(), root=owned), os.open

    def audited(path, flags, mode=0o777, **kwargs):
        guard.hook("open", (path, None, flags))
        return opened(path, flags, mode, **kwargs)
    monkeypatch.setattr(os, "open", audited)
    with pytest.raises(tracked_writes.TrackedWriteRefused):
        tempfile.mkstemp(dir=owned)
    assert len(guard.take()) == 1 and not list(owned.iterdir())


def test_a_guarded_folder_that_is_a_link_out_of_the_root_is_still_guarded(tmp_path, monkeypatch):
    """output/ as a junction to a folder elsewhere (a host that keeps its runs on another volume). The guard
    compares resolved paths, and a run folder then resolves to a place outside the root: its clips could be
    removed and its ledger appended to, unseen. The folder the link names is guarded as output/, whichever name
    reaches it."""
    kept = tmp_path / "another volume" / "runs"
    run = kept / "run_stand_in_1"
    (run / "motion").mkdir(parents=True)
    (run / "motion" / "scene_01.mp4").write_bytes(b"a scene clip")
    (run / "cards.jsonl").write_text('{"kind": "review"}\n', encoding="utf-8")
    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    _link(kept, root / "output")
    try:
        before = {p.relative_to(kept).as_posix(): p.read_bytes() for p in sorted(kept.rglob("*")) if p.is_file()}
        guard = real_state.Guard({root})
        through = root / "output" / "run_stand_in_1"
        for name in (through, run):   # by the guarded name, and by the name of the place the link leads to
            for event, args in [("shutil.rmtree", (str(name / "motion"), None)),
                                ("os.remove", (str(name / "motion" / "scene_01.mp4"), -1)),
                                ("open", (str(name / "cards.jsonl"), "a", 0)),
                                ("os.mkdir", (str(name / "new"), 0o777, -1)),
                                ("os.rename", (str(name / "cards.jsonl"), str(tmp_path / "taken.jsonl"), -1, -1)),
                                ("sqlite3.connect", (str(name / "state.db"),))]:
                assert guard._hits(event, args), (event, args)
            assert guard._inner(real_state._norm(str(name / "motion"))) == "output/run_stand_in_1/motion"
        assert guard._hits("os.rmdir", (str(root / "output"), -1))                      # the link itself
        assert not guard._hits("open", (str(through / "cards.jsonl"), "r", 0))          # read as before
        assert not guard._hits("open", (str(kept.parent / "other.bin"), "w", 0))        # beside the folder it names
        with monkeypatch.context() as patch:   # the acts themselves, under the hook every test runs under
            _known_to_the_guard(patch, root)
            for act in (lambda: shutil.rmtree(through / "motion"),
                        lambda: os.remove(through / "motion" / "scene_01.mp4"),
                        lambda: open(through / "cards.jsonl", "a", encoding="utf-8"),   # noqa: SIM115
                        lambda: os.mkdir(through / "new"),
                        lambda: os.rename(through / "cards.jsonl", tmp_path / "taken.jsonl"),
                        lambda: os.remove(run / "motion" / "scene_01.mp4")):
                assert " output/run_stand_in_1" in _refused(act)[0]
        assert {p.relative_to(kept).as_posix(): p.read_bytes()
                for p in sorted(kept.rglob("*")) if p.is_file()} == before
    finally:
        _unlink(root / "output")


def test_a_folder_that_was_plain_and_is_a_link_later_is_resolved_again(tmp_path):
    """A folder's resolution is kept (the hook's cost). A name that was a test's own plain folder when it was first
    written to, and is a link into a guarded folder later, is resolved again: when the link is made in this
    process, and when a link is moved onto the name."""
    root = tmp_path / "root"
    (root / "output" / "run_1").mkdir(parents=True)
    guard = real_state.Guard({root})
    work = tmp_path / "work"
    inside = str(work / "run_1" / "scene.bin")
    (work / "run_1").mkdir(parents=True)
    assert not guard._hits("open", (inside, "w", 0))          # the test's own folder: resolved, and kept
    shutil.rmtree(work)
    _link(root / "output", work)
    try:
        assert guard._hits("open", (inside, "w", 0))
    finally:
        _unlink(work)
    made = tmp_path / "made under another name"
    _link(root / "output", made)
    try:
        assert not guard._hits("open", (inside, "w", 0))      # no such folder now: resolved as named, and kept
        os.rename(made, work)
        made = work
        assert guard._hits("open", (inside, "w", 0))
    finally:
        _unlink(made)


def test_a_file_opened_to_be_deleted_when_it_is_closed_is_a_write(tmp_path, monkeypatch):
    """os.open(path, O_RDONLY | O_TEMPORARY) reads the file and Windows deletes it when the handle closes. The flag
    is Windows' own: elsewhere there is no such open, and nothing more counts as a write than did."""
    flag = getattr(os, "O_TEMPORARY", 0)
    if not flag:
        assert tracked_writes.WRITE_FLAGS == os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
        return
    root = tmp_path / "root"
    clip = root / "output" / "run_1" / "scene_01.mp4"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"a scene clip")
    assert tracked_writes.WRITE_FLAGS & flag
    assert tracked_writes.is_write("open", (str(clip), None, os.O_RDONLY | flag)) == [str(clip)]
    assert tracked_writes.is_write("open", (str(clip), None, os.O_RDONLY)) == []
    assert real_state.Guard({root})._hits("open", (str(clip), None, os.O_RDONLY | flag))
    _known_to_the_guard(monkeypatch, root)
    found = _refused(lambda: os.close(os.open(clip, os.O_RDONLY | os.O_BINARY | flag)))
    assert found[0].startswith("open output/run_1/scene_01.mp4")
    assert clip.read_bytes() == b"a scene clip"


def test_the_hosts_music_audio_cannot_be_written_moved_or_removed(tmp_path, monkeypatch):
    """data/music/<mood>/ holds the audio a host downloaded and approved (gitignored). During a test the
    application's name for the folder is the test's own (test_a_test_sees_none_of_the_hosts_music_audio); the
    refusal is what holds between tests and for a name taken by value (scripts/fetch_music.py). A Remove decided
    in a test moved a real track aside (music.review_track): that move, on a stand-in root."""
    assert "data/music" in real_state.WRITE_DIRS and "data/music" in real_state.SESSION_DIRS
    root = tmp_path / "root"
    track = root / "data" / "music" / "epic" / "a_track_0a1b2c3d.mp3"
    track.parent.mkdir(parents=True)
    track.write_bytes(b"ID3 a track the host approved")
    aside = root / "data" / "music" / ".removed"
    guard = real_state.Guard({root})
    for event, args in [("open", (str(track), "wb", 0)), ("os.remove", (str(track), -1)),
                        ("os.replace", (str(track), str(aside / "token.audio"), -1, -1)),
                        ("os.rename", (str(tmp_path / "new.mp3"), str(track.with_name("new.mp3")), -1, -1)),
                        ("os.mkdir", (str(aside), 0o777, -1)), ("shutil.rmtree", (str(track.parent), None)),
                        ("os.utime", (str(track), None, None, -1))]:
        assert guard._hits(event, args), (event, args)
    assert not guard._hits("open", (str(track), "rb", 0))                       # a run still reads its score
    assert not guard._hits("os.mkdir", (str(track.parent), 0o777, -1))          # mkdir(exist_ok=True) of what is there
    assert not guard._hits("open", (str(root / "data" / "topics.json"), "w", 0))
    before = real_state.session_state(root)["fails"]
    with monkeypatch.context() as patch:
        _known_to_the_guard(patch, root)
        assert _refused(lambda: os.replace(track, aside / "token.audio"))[0].startswith(   # announced as a rename
            "os.rename data/music/epic/a_track_0a1b2c3d.mp3, data/music/.removed/token.audio")
        assert _refused(track.unlink)[0].startswith("os.remove data/music/epic/a_track_0a1b2c3d.mp3")
        assert _refused(aside.mkdir)[0].startswith("os.mkdir data/music/.removed")
    assert track.read_bytes() == b"ID3 a track the host approved" and not aside.exists()
    # and what a child process does there fails the run at the session's end
    assert "data/music/epic/a_track_0a1b2c3d.mp3" in before
    track.unlink()
    changed = real_state.changed_since(before, real_state.session_state(root)["fails"])
    assert [line.split(":")[0] for line in changed] == ["data/music/epic/a_track_0a1b2c3d.mp3"]
    assert changed[0].endswith("-> absent")


def test_the_checkouts_own_music_folder_cannot_be_written():
    """On the checkout itself, where nothing is made: a refusal comes before the act."""
    mood = ROOT / "data" / "music" / "a_mood_no_host_has"
    assert not mood.exists()
    assert _refused(mood.mkdir)[0].startswith("os.mkdir data/music/a_mood_no_host_has")
    found = _refused(lambda: open(mood / "a_track.mp3", "wb"))   # noqa: SIM115
    assert found[0].startswith("open data/music/a_mood_no_host_has/a_track.mp3")
    assert not mood.exists()


# ------------------------------------------------------------------------------------------------ round 12

def test_a_refusal_names_its_path_from_the_guards_own_root_and_never_fails_to(tmp_path, monkeypatch):
    """The tracked-tree guard named a refused path from the module's checkout, whatever root the guard was given:
    with a stand-in root on another drive than the checkout (CI's Windows image keeps its temporary folder on C:
    and the checkout on D:) os.path.relpath raised a ValueError in the refusal's place."""
    owned = tmp_path / "checkout"
    shipped = owned / "data" / "shipped.json"
    shipped.parent.mkdir(parents=True)
    shipped.write_text("{}", encoding="utf-8")
    if sys.platform == "win32":   # a drive that is not the temporary folder's
        elsewhere = Path(("Y" if str(tmp_path)[:1].upper() == "Z" else "Z") + ":\\elsewhere")
    else:
        elsewhere = Path("/elsewhere")
    monkeypatch.setattr(tracked_writes, "ROOT", elsewhere)
    guard = tracked_writes.Guard({tracked_writes._norm(shipped)}, root=owned)
    with pytest.raises(tracked_writes.TrackedWriteRefused, match="tests may not write data.shipped.json: "):
        guard.hook("open", (str(shipped), "w", 0))
    assert guard.take()[0].startswith("open " + os.path.join("data", "shipped.json") + " <-")
    # and a release-owned path that cannot be related to the guard's root is named whole
    far = tracked_writes.Guard({tracked_writes._norm(shipped)}, root=elsewhere)
    with pytest.raises(tracked_writes.TrackedWriteRefused):
        far.hook("os.remove", (str(shipped), -1))
    named = far.take()[0].split(" <-")[0]
    if sys.platform == "win32":
        assert named == "os.remove " + tracked_writes._norm(shipped)
    else:
        assert named == "os.remove " + os.path.relpath(tracked_writes._norm(shipped), elsewhere)
    assert shipped.read_text(encoding="utf-8") == "{}"


def test_a_link_that_was_removed_and_is_a_plain_folder_now_is_resolved_again(tmp_path):
    """The other way round from test_a_folder_that_was_plain_and_is_a_link_later_is_resolved_again: a name that was
    a link into a guarded folder, was removed and is a test's own plain folder now. Its resolution was kept, so a
    file in the plain folder was refused as the guarded folder's (a false refusal, never a missed write)."""
    root = tmp_path / "root"
    (root / "output" / "run_1").mkdir(parents=True)
    guard = real_state.Guard({root})
    work = tmp_path / "work"
    inside = str(work / "run_1" / "scene.bin")
    _link(root / "output", work)
    try:
        assert guard._hits("os.remove", (inside, -1))             # through the link: the guarded folder's own file
    finally:
        _unlink(work)
    (work / "run_1").mkdir(parents=True)
    assert not guard._hits("open", (inside, "w", 0))              # the test's own folder now
    assert not guard._hits("os.remove", (inside, -1))
    assert guard._hits("os.remove", (str(root / "output" / "run_1" / "scene.bin"), -1))


# ------------------------------------------------------------------------------------------------ round 13

def _forgets(monkeypatch) -> list:
    """Each time the kept folder resolutions are forgotten from here on (they still are)."""
    times, forget = [], real_state._folders.forget

    def counted():
        times.append(1)
        forget()
    monkeypatch.setattr(real_state._folders, "forget", counted)
    return times


def test_removing_a_plain_tree_forgets_nothing_and_removing_a_link_forgets_once(tmp_path, monkeypatch):
    """Forgetting costs every later write a resolution (milliseconds each on Windows), and removing a folder's
    files has just resolved the folder: while any removal of a name seen before forgot the lot, a clean-up of
    3,000 folders forgot 3,000 times. Only a link's removal changes what a name resolves to."""
    root = tmp_path / "root"
    (root / "output" / "run_1").mkdir(parents=True)
    work = tmp_path / "work"
    for n in range(120):                                    # made through Python's own calls: each folder is resolved
        (work / f"set_{n % 12:02d}" / f"folder_{n:03d}").mkdir(parents=True)
        (work / f"set_{n % 12:02d}" / f"folder_{n:03d}" / "scene.bin").write_bytes(b"a scene clip")
    assert real_state._folders.seen(work / "set_00" / "folder_000")
    times = _forgets(monkeypatch)
    shutil.rmtree(work / "set_00")
    (work / "set_01" / "folder_001" / "scene.bin").unlink()
    (work / "set_01" / "folder_001").rmdir()
    assert times == []
    link = work / "a link"
    _link(root / "output", link)
    del times[:]                                            # making the link forgets, as it must
    try:
        assert real_state.Guard({root})._hits("open", (str(link / "run_1" / "scene.bin"), "w", 0))
        assert times == []
    finally:
        _unlink(link)
    assert times == [1]
    link.mkdir()                                            # a plain folder at the link's name: resolved again
    assert not real_state.Guard({root})._hits("open", (str(link / "run_1" / "scene.bin"), "w", 0))
    # a link inside a tree that is removed whole (outside Windows it is unlinked relative to an open directory)
    inner = work / "set_02" / "an inner link"
    _link(root / "output", inner)
    assert real_state.Guard({root})._hits("open", (str(inner / "run_1" / "scene.bin"), "w", 0))
    del times[:]
    shutil.rmtree(work / "set_02")
    assert times == [1]
    assert (root / "output" / "run_1").is_dir()             # the link went, not what it named
    shutil.rmtree(work)
    assert times == [1]


def _from_a_frame_with_a_relative_name(act):
    """`act` called from a frame whose file name is relative, as code run by exec or runpy is ("<string>")."""
    scope = {"act": act}
    exec(compile("def run():\n    return act()\n", "<string>", "exec"), scope)   # noqa: S102
    return scope["run"]


def test_a_refusal_is_the_refusal_also_when_the_working_folder_is_gone(tmp_path, monkeypatch):
    """Outside Windows os.path.abspath of a relative name asks os.getcwd, which raises FileNotFoundError once the
    working folder has been removed (a test that works in a temporary folder and leaves it). The hook made a
    relative frame name absolute to say where a refusal came from: the act was stopped, by a FileNotFoundError
    that nothing recorded and that code passing over a missing file lets through. Simulated the same way on every
    system: a relative name cannot be made absolute."""
    root = tmp_path / "root"
    clip = root / "output" / "run_1" / "scene_01.mp4"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"a scene clip")
    owned = tmp_path / "checkout"
    owned.mkdir()
    shipped = owned / "shipped.json"
    shipped.write_text("{}", encoding="utf-8")
    state = real_state.Guard({root})
    tracked = tracked_writes.Guard({tracked_writes._norm(shipped)}, root=owned)
    assert state._hits("os.remove", (str(clip), -1))        # resolved while the working folder is there
    absolute = os.path.abspath

    def gone(*_):
        raise FileNotFoundError(2, "No such file or directory")

    def abspath(path):
        return absolute(path) if os.path.isabs(os.fsdecode(path)) else gone()
    with monkeypatch.context() as patch:
        patch.setattr(os, "getcwd", gone)
        patch.setattr(os.path, "abspath", abspath)
        for guard, refusal, event, args, said in (
                (state, real_state.RealStateRefused, "os.remove", (str(clip), -1), "os.remove output/run_1/"),
                (tracked, tracked_writes.TrackedWriteRefused, "open", (str(shipped), "w", 0), "open shipped.json")):
            with pytest.raises(refusal):
                _from_a_frame_with_a_relative_name(lambda guard=guard, event=event, args=args:
                                                   guard.hook(event, args))()
            found = guard.take()
            assert len(found) == 1 and found[0].startswith(said), found
        # A relative path cannot be placed there, and outside Windows "../output/run_1/scene.bin" still opens from
        # a removed working folder: a guard that cannot show the path is not its own refuses the act and records
        # it (passing it let such writes and removals through, with nothing recorded)
        assert real_state._folders.seen("work") is False
        for guard, refusal, acts in (
                (state, real_state.RealStateRefused, (
                    ("open", ("../output/run_1/new.bin", "w", 0)),
                    ("os.remove", ("../output/run_1/scene_01.mp4", -1)),
                    ("os.rename", (str(tmp_path / "a.bin"), "b.bin", -1, -1)),
                    ("shutil.rmtree", ("../output/run_1", None)),
                    ("os.mkdir", ("../output/run_2", 0o777, -1)),
                    ("os.utime", ("../output/run_1/scene_01.mp4", None, None, -1)),
                    ("sqlite3.connect", ("../data/pipeline.db",)),
                    ("open", ("../.env", "r", 0)))),            # a read the guard judges: it could be the .env file
                (tracked, tracked_writes.TrackedWriteRefused, (
                    ("open", ("../checkout/shipped.json", "w", 0)),
                    ("os.remove", ("shipped.json", -1)),
                    ("shutil.copyfile", (str(shipped), "a copy.json"))))):
            for event, args in acts:
                with pytest.raises(refusal, match="could not be placed"):
                    _from_a_frame_with_a_relative_name(lambda guard=guard, event=event, args=args:
                                                       guard.hook(event, args))()
                found = guard.take()
                named = [a for a in args if isinstance(a, str) and not os.path.isabs(a)]
                assert len(found) == 1, found
                assert found[0].startswith(f"{event} {named[0]!r}, a path that could not be placed"), found
            # a read of the same names is no write: not refused (nor is an act relative to an open directory)
            guard.hook("open", ("../output/run_1/scene_01.mp4", "r", 0))
            guard.hook("open", ("shipped.json", "rb", os.O_RDONLY))
            guard.hook("os.remove", ("scene_01.mp4", 3))
            assert guard.take() == []
    assert clip.read_bytes() == b"a scene clip" and shipped.read_text(encoding="utf-8") == "{}"
    # with a working folder to ask, a relative path is placed and judged as it always was
    for guard in (state, tracked):
        guard.hook("open", ("scene.bin", "w", 0))
        guard.hook("os.remove", (os.path.join("..", "scene.bin"), -1))
        assert guard.take() == []
    monkeypatch.chdir(clip.parent)
    with pytest.raises(real_state.RealStateRefused, match="output/run_1/scene_01.mp4"):
        state.hook("os.remove", ("scene_01.mp4", -1))
    monkeypatch.chdir(owned)
    with pytest.raises(tracked_writes.TrackedWriteRefused, match="shipped.json"):
        tracked.hook("open", ("shipped.json", "w", 0))
    assert len(state.take()) == 1 and len(tracked.take()) == 1
