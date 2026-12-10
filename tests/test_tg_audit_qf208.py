"""QF-208: a run's card checks are stored by run, attempt and rule version when its attempt is finalized; the
dashboard and History read that record (never the run's files again); missing evidence, an unavailable check, a
checked run with no finding and one with findings are four different answers; two filers at once file one
observation; retired findings leave the current totals."""

import json
import sqlite3
import threading
from contextlib import contextmanager

import pytest

from src import card_ledger, config, control, improve
from src.control import make_command_handler

PLACEHOLDER = "🎬 <b>APPROVAL RECORDED</b> (by -)"


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr("src.free_llm.ready", lambda: False)
    improve._buffer.clear()
    yield
    improve._buffer.clear()


def _run(db, tmp_path, run_id, status="simulated"):
    db.create_run(run_id, db.list_all_topics()[0]["id"])
    (tmp_path / run_id).mkdir()
    db.update_run(run_id, status, master_video_path=str(tmp_path / run_id / "m.mp4"))
    return tmp_path / run_id


def _finalize(db, tmp_path, run_id, cards=(), raw=None):
    d = _run(db, tmp_path, run_id)
    for text in cards:
        card_ledger.record(run_id, "decision", text)
    if raw is not None:
        (d / card_ledger.LEDGER).write_bytes(raw)
    improve.begin_attempt(db, run_id)
    improve.collect_run(db, run_id, d, outcome="finished")
    return d


def test_missing_unavailable_clean_and_found_are_four_answers_on_history_and_the_dashboard(db, tmp_path):
    _finalize(db, tmp_path, "run_none")                                             # no card ledger at all
    _finalize(db, tmp_path, "run_bad", raw=b"{not json\n\x00\x01\n")                # a ledger nothing can be read from
    _finalize(db, tmp_path, "run_ok", cards=["✅ <b>Approved</b> by Kolade"])
    _finalize(db, tmp_path, "run_found", cards=[PLACEHOLDER])
    _run(db, tmp_path, "run_old")                                                   # ended before checks were stored
    h = make_command_handler(db, lambda: None, lambda: "")
    said = {rid: h("chist", db.run_key(rid))[0] for rid in ("run_none", "run_bad", "run_ok", "run_found", "run_old")}
    assert "card checks: no card evidence" in said["run_none"]
    assert "card checks unavailable" in said["run_bad"]
    assert "card checks: 0 findings (1 cards" in said["run_ok"]
    assert "card checks: 1 finding (its cards" in said["run_found"]
    assert "card checks: not recorded" in said["run_old"]
    assert not any("clean" in text for text in said.values())
    listing = h("chistory", "")[0]
    for answer in ("no card evidence", "card checks unavailable", "card checks: 0 findings", "card checks: 1 finding",
                   "card checks: not recorded"):
        assert answer in listing, answer
    assert control.health_line(db).endswith(
        "card checks: 1 finding filed · 2 runs checked · unavailable in 1 · 1 without cards · 1 not recorded "
        f"(#{db.run_key('run_old')})")   # the run named (batch 2026-12-09)
    stored = improve.audit_assessment(db, "run_found")
    assert (stored["attempt"], stored["rule_version"], stored["rules"]["placeholder_name"]) == (
        1, card_ledger.RULES_VERSION, "checked")
    assert stored["rules"]["estimate"].startswith("skipped")


def test_history_reads_the_stored_assessment_not_the_runs_files_as_they_are_now(db, tmp_path):
    d = _finalize(db, tmp_path, "run_c", cards=["✅ <b>Approved</b> by Kolade"])
    card_ledger.record("run_c", "decision", PLACEHOLDER)          # the ledger changes after the run was finalized
    (d / "release_report.json").write_text("{broken", encoding="utf-8")
    h = make_command_handler(db, lambda: None, lambda: "")
    text = h("chist", db.run_key("run_c"))[0]
    assert "card checks: 0 findings (1 cards" in text and "1 finding" not in text


def test_a_query_error_is_unavailable_never_clean(db, tmp_path, monkeypatch):
    _run(db, tmp_path, "run_q")
    real = db._conn

    @contextmanager
    def broken():
        with real() as conn:
            if threading.current_thread().name == "MainThread":
                raise sqlite3.OperationalError("database is locked")
            yield conn
    monkeypatch.setattr(db, "_conn", broken)
    assert control.card_checks_line(improve.audit_totals(db, ["run_q"], "2000")) == "card checks unavailable"
    assert improve.assessment_text(improve.audit_assessment(db, "run_q")) == "card checks unavailable"


def test_two_filers_at_once_file_one_observation(db, tmp_path, monkeypatch):
    """The second filer's duplicate check runs before the first one's insert commits (two processes): one row."""
    from src.db import PipelineDatabase
    _run(db, tmp_path, "run_r")
    other = PipelineDatabase(db.db_path)
    real = db._conn
    raced = []

    class Racing:
        def __init__(self, conn):
            self.conn = conn

        def execute(self, sql, *args):
            if sql.startswith("SELECT 1 FROM findings") and not raced:
                raced.append(1)
                improve.record(other, "video.timing", "beat 2 early", "qa", run_id="run_r")   # the other filer
                return self.conn.execute("SELECT 1 WHERE 0")
            return self.conn.execute(sql, *args)

        def __getattr__(self, name):
            return getattr(self.conn, name)

    @contextmanager
    def racing():
        with real() as conn:
            yield Racing(conn)
    improve.ensure_schema(db)
    monkeypatch.setattr(db, "_conn", racing)
    assert improve.record(db, "video.timing", "beat 2 early", "qa", run_id="run_r") is False
    monkeypatch.setattr(db, "_conn", real)
    with db._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM findings WHERE run_id = 'run_r'").fetchone()[0] == 1


def test_a_late_finalization_measuring_the_run_again_files_no_second_observation(db, tmp_path):
    d = _run(db, tmp_path, "run_l")
    (d / "timings.json").write_text(json.dumps([
        {"stage": "script_and_fact_check", "seconds": 300, "at": "2026-10-24T10:05:00Z"},
        {"stage": "review_proxy", "seconds": 15, "at": "2026-10-24T10:20:00Z"}]), encoding="utf-8")
    card_ledger.record("run_l", "progress", "🔄 <b>Step 5/5:</b> x\n<b>Time left:</b> ~79 min")
    improve.begin_attempt(db, "run_l")
    improve.collect_run(db, "run_l", d, outcome="finished")
    (d / "timings.json").write_text(json.dumps([                  # a later stage moved the run's measured length
        {"stage": "script_and_fact_check", "seconds": 300, "at": "2026-10-24T10:05:00Z"},
        {"stage": "review_proxy", "seconds": 15, "at": "2026-10-24T10:25:00Z"}]), encoding="utf-8")
    improve.collect_run(db, "run_l", d)                           # the review settled later: finalized again
    with db._conn() as conn:
        rows = conn.execute("SELECT detail FROM findings WHERE run_id = 'run_l' AND klass = 'ui.estimate'").fetchall()
    assert len(rows) == 1 and improve.audit_assessment(db, "run_l")["findings"] == 1


def test_retired_findings_leave_the_current_totals(db, tmp_path):
    _finalize(db, tmp_path, "run_t", cards=[PLACEHOLDER])
    with db._conn() as conn:
        conn.execute("UPDATE findings SET klass = 'retired.' || klass WHERE run_id = 'run_t'")
    assert improve.audit_assessment(db, "run_t")["state"] == improve.CLEAN
    assert control.health_line(db).endswith("card checks: 0 findings in 1 checked run")


def test_an_old_database_gains_the_columns_and_keeps_its_rows(tmp_path):
    from src.db import PipelineDatabase
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE findings (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, topic_id TEXT, source TEXT NOT NULL,
            klass TEXT NOT NULL, detail TEXT, created_at TEXT NOT NULL);
        INSERT INTO findings (run_id, source, klass, detail, created_at) VALUES
            ('run_o', 'self_audit', 'ui.cut_short', 'x', '2026-11-01'),
            ('run_o', 'self_audit', 'ui.cut_short', 'x', '2026-11-01');
        CREATE TABLE audit_runs (run_id TEXT NOT NULL, attempt INTEGER NOT NULL, started_at TEXT, finalized_at TEXT,
            outcome TEXT, late_at TEXT, PRIMARY KEY (run_id, attempt));
        INSERT INTO audit_runs VALUES ('run_o', 1, NULL, '2026-11-01', 'finished', NULL);""")
    conn.commit()
    conn.close()
    db = PipelineDatabase(path)
    improve.ensure_schema(db)
    improve._schema_ready.clear()
    improve.ensure_schema(db)                                                # idempotent
    with db._conn() as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(findings)")}
        assert {"attempt", "obs_key"} <= cols and c.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 2
    assert improve.audit_assessment(db, "run_o")["state"] == improve.NOT_RECORDED   # finalized before records: said so
    assert improve.record(db, "ui.cut_short", "y", "self_audit", run_id="run_o", attempt=1) is True
