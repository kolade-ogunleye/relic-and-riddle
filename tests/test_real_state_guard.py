"""First release, M1: the suite also runs in the production tree (an install window), so no test may open that
tree's real database, or write its logs, host state or .env (tests/real_state.py, tests/conftest.py)."""
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from src import audio_engine, config, db, music
from src.db import PipelineDatabase
from tests import real_state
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


def test_a_database_opened_without_a_path_is_the_tests_own(tmp_path_factory):
    before = real_state.session_state(ROOT)["fails"]
    opened = PipelineDatabase()
    assert opened.db_path != REAL_DATABASE and opened.db_path == db.DB_PATH
    assert Path(tmp_path_factory.getbasetemp()) in opened.db_path.parents
    assert opened.db_path.is_file() and opened.list_all_topics()        # made and synced there, as a new install's
    assert real_state.session_state(ROOT)["fails"] == before


def test_each_test_starts_with_an_empty_database_of_its_own():
    first = PipelineDatabase()
    first.record_media_usage("elevenlabs-music", "made-up.mp3", 1.25, stage="media", units=15657)
    with first._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM media_usage").fetchone()[0] == 1   # this test's row and no other's


def test_the_usage_recorders_write_the_tests_own_ledger(tmp_path):
    """The code paths that wrote made-up spend into the real ledger: the voice and music recorders open the
    database themselves, without a path."""
    before = real_state.session_state(ROOT)["fails"]
    audio_engine.AudioEngine._record_voice_usage("elevenlabs", "creator", 1200, tmp_path / "voice.mp3")
    music._record_music_usage("music_elevenlabs.mp3", 1438)
    with PipelineDatabase()._conn() as conn:
        rows = conn.execute("SELECT provider, item FROM media_usage ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("elevenlabs", "voice.mp3"), ("elevenlabs-music", "music_elevenlabs.mp3")]
    assert real_state.session_state(ROOT)["fails"] == before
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
