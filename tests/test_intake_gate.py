"""The intake photo check (operator ruling 2026-12-13): "for every topic added, before it is added, check with the
existing sources whether it has a sufficient, appropriate photo set for rendering. If not, it is not added to the
queue." The audit of that day found no photo check on any way into the queue: on development 19 of 19 queued topics
failed the render's readiness rule, 8 of them with no search terms, and 13 read "Script Ready".

Every way into the queue writes db.entry_status(); src/intake_gate asks with the render's own routine and settles the
topic: queued, or parked as "needs_photos" with the reason. The session runs with the check off (tests/conftest.py);
these tests turn it on. No test here reaches a source: the search is a stand-in or is refused outright.
"""
import ast
import inspect
import json
import re
import sqlite3
import subprocess
import threading
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import main as app
from src import asset_pipeline, config, credits, image_review, intake_gate, museum_sources, worker_deadline
from src.control import make_command_handler
from src.credits import PoolBusy, save_credits
from src.db import CHECKING, NEEDS_PHOTOS, PipelineDatabase, QueueEmpty, entry_status

ROOT = Path(__file__).resolve().parent.parent
OK = {"shows_topic": "yes", "usable": True, "safe": True, "quality": 3, "depiction": "original"}


REAL_FETCH = asset_pipeline._fetch
REAL_ANSWER = asset_pipeline.intake_ready   # read at import, before the suite's stand-in is put in for a test


@pytest.fixture
def gate(monkeypatch, tmp_path):
    """The check as production runs it: the suite's stand-in answer taken away (tests/conftest.py), the photo sets
    in this test's own folder, any search of a source refused, and the picture screen off unless a test turns it
    on."""
    monkeypatch.setattr(asset_pipeline, "intake_ready", REAL_ANSWER)
    monkeypatch.setattr(config, "INTAKE_PHOTO_CHECK", True)
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", False)
    assets = tmp_path / "assets"
    assets.mkdir()
    monkeypatch.setattr(asset_pipeline, "ASSETS_DIR", assets)

    def refused(*a, **k):
        raise AssertionError("a photo search was started")
    monkeypatch.setattr(asset_pipeline, "_fetch", refused)
    monkeypatch.setattr(asset_pipeline, "ensure_pool", refused)
    return assets


def _bank(tmp_path, n=3):
    bank = tmp_path / "topic_bank.json"
    bank.write_text(json.dumps({"topics": [
        {"id": f"0{i}_topic", "title": f"Topic {i}", "hook": "h", "location": {"name": "X", "country": "Y"}}
        for i in range(1, n + 1)]}), encoding="utf-8")
    return bank


def _pool(assets, topic_id, usable=config.MIN_SCENE_IMAGES, **record):
    """A reviewed photo set with `usable` photos that show the topic, each a real file with its licence record."""
    folder = assets / topic_id
    folder.mkdir(parents=True, exist_ok=True)
    images = []
    for i in range(usable):
        name = f"{i:02d}_commons.jpg"
        Image.fromarray(np.random.default_rng(i).integers(0, 256, (48, 64, 3), dtype=np.uint8)).save(folder / name)
        images.append({"file": name, "title": f"File:Photo {i}.jpg", "license": "CC0", "artist": f"Photographer {i}",
                       "source_url": f"https://commons.wikimedia.org/wiki/File:Photo_{i}.jpg", "relevance": i,
                       "shot_class": ("wide", "interior", "detail")[i % 3], "vision_review": dict(OK)})
    save_credits(folder, {"reviewed": True, "images": images, "pool_fetched_at": datetime.now(UTC).isoformat(),
                          **record})
    return folder


def _status(db, topic_id):
    return db.get_topic_by_id(topic_id)["status"]


def _set(db, topic_id, status):
    with db._conn() as conn:
        conn.execute("UPDATE topics SET status = ? WHERE id = ?", (status, topic_id))


# ------------------------------------------------------------------ one gate, every way in
SOURCES = [ROOT / "main.py", *sorted((ROOT / "src").glob("*.py")), *sorted((ROOT / "scripts").glob("*.py")),
           *sorted((ROOT / "tools").rglob("*.py"))]
SQL_QUEUED = re.compile(r"status\s*=\s*'queued'|DEFAULT\s+'queued'", re.IGNORECASE)
INTAKE, GIVE_BACK, SETTLES, NOT_A_TOPIC = "intake", "give-back", "settles", "not a topic status"
# Every place outside a comparison where the code holds the value "queued", writes it in SQL, or asks for the status
# to write. Each is declared as one kind, and the test reads the kind from the code:
#   INTAKE: a way INTO the queue; writes db.entry_status(), so the topic waits for its photo check
#   GIVE_BACK: a run returns the topic it took; writes db.returned_status() (or hands "queued" to
#       db.record_topic_status, which does): the status the run took it from, no check (review round 1, B2)
#   SETTLES: the gate's own exit to "queued" (the photo check's pass)
#   NOT_A_TOPIC: a job's, a backup's or a proposal's state, a record's key, the column's default no insert relies on
WRITERS = {
    "main.py::PipelineCoordinator._after_approval": GIVE_BACK,
    "main.py::PipelineCoordinator._publish_run_locked": GIVE_BACK,
    "main.py::PipelineCoordinator._request_approval.act": GIVE_BACK,
    "main.py::PipelineCoordinator._topic_after_failure": GIVE_BACK,
    "main.py::PipelineCoordinator.cancel_post": GIVE_BACK,
    "main.py::PipelineCoordinator.post_now": GIVE_BACK,
    "main.py::PipelineCoordinator.promote_run": GIVE_BACK,
    "main.py::PipelineCoordinator.publish_run": GIVE_BACK,
    "main.py::PipelineCoordinator.resume_run": GIVE_BACK,
    "main.py::PipelineCoordinator.run_cycle": GIVE_BACK,
    "main.py::reconcile_interrupted_runs": GIVE_BACK,
    "src/telegram_bot.py::TelegramApprovalBot._mark_interrupted": GIVE_BACK,
    "src/db.py::PipelineDatabase.record_topic_status": GIVE_BACK,
    "src/db.py::PipelineDatabase._move_choice": GIVE_BACK,          # not posted, back to the queue
    "src/db.py::PipelineDatabase.mark_review_stale": GIVE_BACK,
    "src/worker_deadline.py::requeue_topic": GIVE_BACK,
    "src/db.py::returned_status": GIVE_BACK,
    "scripts/archive_validation_runs.py::archive_runs": INTAKE,
    "scripts/production_reset.py::apply_db": INTAKE,
    "src/db.py::PipelineDatabase._seed_topics_from_json": INTAKE,
    "src/db.py::PipelineDatabase.bump_topic": INTAKE,
    "src/db.py::PipelineDatabase.repair_simulated_publications": INTAKE,
    "src/db.py::PipelineDatabase.requeue_topic": INTAKE,
    "src/db.py::PipelineDatabase.undo_queue_archive": INTAKE,       # its bare "queued": the undo of `/queue check`
    "src/db.py::PipelineDatabase.settle_ready": INTAKE,   # asks whether the check is on; writes nothing itself
    "src/db.py::entry_status": INTAKE,
    "src/db.py::PipelineDatabase.settle_photo_check": SETTLES,
    "src/db.py::PipelineDatabase._init_db": NOT_A_TOPIC,
    "main.py::main.drain_manual_queue": NOT_A_TOPIC,
    "src/backup.py::backup_run": NOT_A_TOPIC,
    "src/improve.py::<module>": NOT_A_TOPIC,
    "src/improve.py::adopt": NOT_A_TOPIC,
    "src/operator_jobs.py::Jobs.submit": NOT_A_TOPIC,
    "src/probe.py::evidence": NOT_A_TOPIC,
}
# The functions of main.py and telegram_bot.py declared GIVE_BACK hand "queued" to record_topic_status (through
# topic_engine.record_status); the test checks that this, and nothing else, is where their "queued" goes.
STATUS_SETTERS = {"record_topic_status", "record_status"}
# Where a bare "queued" may stand beside the declared kind: the two functions that decide the status and the undo of
# the operator's own `/queue check`. Anywhere else a bare literal fails the test, also inside a listed function.
MAY_HOLD_LITERAL = {"src/db.py::entry_status", "src/db.py::returned_status",
                    "src/db.py::PipelineDatabase.undo_queue_archive"}


def _where(path, parent, node) -> str:
    names = []
    while node in parent:
        node = parent[node]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(node.name)
    return f"{path.relative_to(ROOT).as_posix()}::{'.'.join(reversed(names)) or '<module>'}"


def _compared(parent, node) -> bool:
    above = parent.get(node)
    if isinstance(above, (ast.Tuple, ast.List, ast.Set)):
        above = parent.get(above)
    return isinstance(above, ast.Compare)


def _holders_of_queued() -> dict[str, set[str]]:
    """{where: the kinds the code shows there}: "intake" for a call of entry_status, "give-back" for a call of
    returned_status or "queued" handed to a status setter, "literal" for any other "queued" or SQL that writes it."""
    found: dict[str, set[str]] = {}
    for path in SOURCES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parent = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            called = getattr(node.func, "id", getattr(node.func, "attr", "")) if isinstance(node, ast.Call) else ""
            if called in ("entry_status", "returned_status"):
                kind = INTAKE if called == "entry_status" else GIVE_BACK
                found.setdefault(_where(path, parent, node), set()).add(kind)
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            if node.value == "queued":
                if _compared(parent, node):
                    continue
                above = parent.get(node)
                handed = isinstance(above, ast.Call) and node in above.args and getattr(
                    above.func, "attr", getattr(above.func, "id", "")) in STATUS_SETTERS
                found.setdefault(_where(path, parent, node), set()).add(GIVE_BACK if handed else "literal")
            elif (SQL_QUEUED.search(re.split(r"\bWHERE\b", node.value, flags=re.IGNORECASE)[0])
                  and not isinstance(parent.get(node), ast.Expr)):   # a docstring is not a statement
                found.setdefault(_where(path, parent, node), set()).add("literal")
    return found


def test_every_writer_of_queued_is_declared_as_intake_or_give_back():
    found = _holders_of_queued()
    new = sorted(set(found) - set(WRITERS))
    assert not new, (f"{new} hold the value 'queued' outside a comparison. Declare each in WRITERS: INTAKE (it writes "
                     "db.entry_status()) or GIVE_BACK (a run returns its topic: db.returned_status()).")
    assert not sorted(set(WRITERS) - set(found)), "WRITERS names code that is gone; take it out"
    wrong = {}
    for where, kinds in found.items():
        declared = WRITERS[where]
        if declared == NOT_A_TOPIC:
            continue
        # main.py and telegram_bot.py hold "queued" only to hand it to record_topic_status (a default argument, a
        # "previous status"); no SQL of theirs writes it (test_no_sql_statement_writes_queued_literally)
        hands_on = where.split("::")[0] in ("main.py", "src/telegram_bot.py")
        allowed = {"literal"} if declared == SETTLES else {declared} | (
            {"literal"} if where in MAY_HOLD_LITERAL or hands_on else set())
        shown = declared in kinds or declared == SETTLES or hands_on or where in (
            "src/db.py::entry_status", "src/db.py::returned_status")
        if not kinds <= allowed or not shown:
            wrong[where] = sorted(kinds)
    assert wrong == {}, "declared as one kind, written as another (or with a bare 'queued')"


def test_no_sql_statement_writes_queued_literally():
    """After the gate, 'queued' is never a literal in a statement that sets a topic's status."""
    literal = []
    for path in SOURCES:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and "topics" in node.value.lower():
                head = re.split(r"\bWHERE\b", node.value, flags=re.IGNORECASE)[0]
                if re.search(r"UPDATE\s+topics\s+SET[^;]*status\s*=\s*'queued'", head, re.IGNORECASE | re.DOTALL):
                    literal.append(f"{path.name}:{node.lineno}")
    assert literal == []


def test_the_gate_is_on_in_the_test_session_and_no_setting_gives_its_answer(monkeypatch, tmp_path):
    """Review round 1, S6, and the re-review's R2: the suite does not turn the gate off, and the stand-in answer is
    a test fixture only (tests/conftest.py). Production code reads no name that makes a set ready: the round-1 name
    worked from a .env file on production."""
    assert config.INTAKE_PHOTO_CHECK is True and entry_status() == CHECKING
    conftest = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert 'os.environ["INTAKE_PHOTO_CHECK"]' not in conftest and "def intake_answer_given" in conftest
    assert asset_pipeline.intake_ready("no_such_topic")          # the fixture's stand-in, in this process only
    monkeypatch.setattr(asset_pipeline, "ASSETS_DIR", tmp_path)
    monkeypatch.setenv("RELIC_TEST_INTAKE_READY", "1")
    assert not REAL_ANSWER("no_such_topic")
    read = [p.name for p in [ROOT / "main.py", *sorted((ROOT / "src").rglob("*.py")),
                             *sorted((ROOT / "scripts").rglob("*.py"))]
            if "RELIC_TEST" in p.read_text(encoding="utf-8")]
    assert read == []


def test_a_new_bank_topic_waits_for_its_check_and_is_not_in_the_queue(gate, tmp_path):
    db = PipelineDatabase(db_path=tmp_path / "t.db", topic_bank_file=_bank(tmp_path))
    assert {t["status"] for t in db.list_all_topics()} == {CHECKING}
    with pytest.raises(QueueEmpty, match="0 topic.s. need photos and 3 are being checked"):
        db.ranked_topics()


INTAKE_WAYS = {
    "requeue": lambda db, t: db.requeue_topic(t),
    "bump": lambda db, t: db.bump_topic(t),
    "undo of a drop": lambda db, t: db.undo_queue_archive(),
    "repair": lambda db, t: db.repair_simulated_publications(),
}
GIVE_BACKS = {
    "a run gives it back": lambda db, t: db.record_topic_status(t, "queued"),
    "deadline": lambda db, t: worker_deadline.requeue_topic(db, {"topic_id": t, "run_id": "run_x"}),
    "stale review": lambda db, t: db.mark_review_stale("run_x"),
    "not posted, back to queue": lambda db, t: db.choose_not_posted("run_x", db.CHOICE_REQUEUED),
}


def _before(db, way, topic_id):
    """The state each way starts from. A give-back starts as a run leaves it: taken from the queue."""
    now = datetime.now(UTC).isoformat()
    if way == "undo of a drop":
        _set(db, topic_id, "queued")
        db.archive_topics([topic_id], "Drop of one")
        return
    start = {"requeue": "failed", "bump": "archived", "repair": "published",
             "not posted, back to queue": "failed"}.get(way, "in_production")
    if way in GIVE_BACKS:
        _set(db, topic_id, "queued")
        db.record_topic_status(topic_id, "in_production", run_id="run_x")   # the run takes it
    with db._conn() as conn:
        conn.execute("UPDATE topics SET status = ?, last_run_id = 'run_x' WHERE id = ?", (start, topic_id))
        conn.execute("INSERT INTO runs (run_id, topic_id, status, created_at, updated_at) VALUES "
                     "('run_x', ?, ?, ?, ?)", (topic_id, "pending_approval" if way == "stale review" else "failed",
                                                now, now))
        conn.execute("INSERT INTO approvals (run_id, topic_id, decision, created_at) VALUES ('run_x', ?, 'pending', ?)",
                     (topic_id, now))
    if way == "not posted, back to queue":
        db.set_setting(db.NOT_POSTED_PREFIX + "run_x", db.CHOICE_OPEN)


@pytest.mark.parametrize("way", sorted(INTAKE_WAYS))
def test_each_way_into_the_queue_waits_for_the_check(way, db, gate):
    _before(db, way, "01_topic")
    INTAKE_WAYS[way](db, "01_topic")
    assert _status(db, "01_topic") == CHECKING              # no photo set: it is not queued
    assert "01_topic" not in [t["id"] for t in db.list_all_topics() if t["status"] == "queued"]


@pytest.mark.parametrize("way", sorted(INTAKE_WAYS))
def test_a_topic_entering_with_a_ready_set_is_queued_at_once(way, db, gate):
    """The read is local (the search is refused by the fixture)."""
    _before(db, way, "01_topic")
    _pool(gate, "01_topic")
    INTAKE_WAYS[way](db, "01_topic")
    assert _status(db, "01_topic") == "queued"


@pytest.mark.parametrize("photos", ["no photo set", "ready for a render, short of clean photos"])
@pytest.mark.parametrize("way", sorted(GIVE_BACKS))
def test_a_topic_a_run_gives_back_is_queued_again_with_no_check(way, photos, db, gate, monkeypatch):
    """Review round 1, B2: an outage, an interrupt, a deadline, a stale review or "not posted" returns the topic the
    run took; it is not a new intake. On the first version it became "checking", the probe parked it by the stricter
    clean-photo rule, and Try again refused it. No probe is started (any ask fails the test)."""
    if photos != "no photo set":
        folder = _pool(gate, "01_topic")
        _flaw(folder, ["00_commons.jpg", "01_commons.jpg"], {"text": True, "reason": "a placard"})
    _before(db, way, "01_topic")
    monkeypatch.setattr(asset_pipeline, "intake_state", lambda *a, **k: pytest.fail("a give-back was checked"))
    monkeypatch.setattr(asset_pipeline, "_ensure_pool", lambda *a, **k: pytest.fail("a give-back was searched"))
    GIVE_BACKS[way](db, "01_topic")
    assert _status(db, "01_topic") == "queued"
    assert "01_topic" not in [t["id"] for t in intake_gate.waiting(db)] and db.photo_check_reasons() == {}


def test_a_typed_render_finds_the_given_back_topic_queued(db, gate, monkeypatch):
    """The outage give-back of a set the render accepted, short of clean photos: /render N is not refused with "it
    is set aside for photos, not queued" (src/control.py, the check Try again's topic also has to pass)."""
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    for t in ("01_topic", "02_topic"):
        _flaw(_pool(gate, t), ["00_commons.jpg", "01_commons.jpg"], {"text": True, "reason": "a placard"})
    for t in ("01_topic", "02_topic", "03_topic"):
        _set(db, t, "queued")
    assert asset_pipeline.pool_ready("02_topic") and not asset_pipeline.intake_state("02_topic")["ready"]
    db.record_topic_status("02_topic", "in_production", run_id="run_x")
    db.record_topic_status("02_topic", "queued")                    # main._topic_after_failure on an outage
    assert _status(db, "02_topic") == "queued"
    started = []
    handle = make_command_handler(db, lambda: None, lambda *a, **k: started.append((a, k)) or "started",
                                  assets_dir=gate)
    said = str(handle("qrender", "#2"))
    assert "can't be rendered" not in said and len(started) == 1


def test_a_run_of_a_parked_topic_gives_it_back_parked(db, gate):
    """The command line can run any topic. One taken while parked goes back to parked, reason kept: a give-back
    returns the status the run took it from, so a failed run is not a way round the check."""
    _set(db, "01_topic", NEEDS_PHOTOS)
    db.set_setting("photo_check:01_topic", "no photos")
    db.record_topic_status("01_topic", "in_production", run_id="run_x")
    db.record_topic_status("01_topic", "queued")
    assert _status(db, "01_topic") == NEEDS_PHOTOS and db.photo_check_reasons() == {"01_topic": "no photos"}
    _set(db, "02_topic", "queued")
    db.record_topic_status("02_topic", "in_production", run_id="run_y")
    db.record_topic_status("02_topic", "queued")
    assert _status(db, "02_topic") == "queued"


# ------------------------------------------------------------------ the check and its answers
def _search(monkeypatch, code=asset_pipeline.FETCH_SHORT_EXIT, raises=None):
    """The real _fetch with the fetcher's process stood in for: it ends with `code`, or `raises`."""
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if raises:
            raise raises
        return type("Done", (), {"returncode": code, "stdout": "", "stderr": ""})()
    monkeypatch.setattr(asset_pipeline, "_fetch", REAL_FETCH)
    monkeypatch.setattr(asset_pipeline.subprocess, "run", run)
    monkeypatch.setattr(asset_pipeline, "has_search_terms", lambda topic_id: True)
    return calls


def test_a_topic_that_passes_joins_the_queue_and_one_that_fails_is_parked_with_the_reason(db, gate, monkeypatch):
    for t in ("01_topic", "02_topic"):
        _set(db, t, CHECKING)
    _pool(gate, "01_topic")   # ready as it stands; the other's search completes and finds nothing
    calls = _search(monkeypatch)
    settled = intake_gate.check_waiting(db)
    assert len(calls) >= 1 and all("02_topic" in cmd for cmd in calls)
    assert [(t["id"], bool(reason)) for t, reason in settled] == [("01_topic", False), ("02_topic", True)]
    assert _status(db, "01_topic") == "queued" and _status(db, "02_topic") == NEEDS_PHOTOS
    reason = db.photo_check_reasons()["02_topic"]
    assert reason.startswith("no photos: the fetch found nothing new") and db.photo_check_waits() == {}
    assert "02_topic" not in [t["id"] for t in db.ranked_topics()]          # the parked one is never selected
    assert intake_gate.result_lines(settled) == ["Topic 1: joined the queue", f"Topic 2: needs photos ({reason})"]


def _unreviewed(monkeypatch, assets, topic_id, n=12):
    """Twelve photos nobody has reviewed, a search that completes, and a vision model that does not answer."""
    folder = _pool(assets, topic_id, usable=n)
    record = credits.load_credits(folder)
    for image in record["images"]:
        image.pop("vision_review")
    record.update(reviewed=False)
    save_credits(folder, record)
    monkeypatch.setattr(asset_pipeline, "_fetch", lambda *a, **k: True)
    monkeypatch.setattr(image_review, "_verdicts", lambda *a, **k: None)


def _screen(monkeypatch, assets, topic_id, looked=True, text=(), usable=config.MIN_SCENE_IMAGES):
    """A ready set nobody has screened, the picture screen on, and its look stood in for: unavailable, or an
    answer (text inside the pictures named, where no edge band can cut it away)."""
    from src import beat_images
    folder = _pool(assets, topic_id, usable=usable)
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    monkeypatch.setattr(beat_images, "TEXT_CROP_DIR", assets.parent / "text_crop")
    looks = []

    def look(path, query, size=512, ask=None):
        looks.append(Path(path).name)
        if not looked:
            return {"checked": False, "shows": False, "burned_in_text": False, "reason": beat_images.UNAVAILABLE}
        return {"checked": True, "shows": True, "burned_in_text": Path(path).name in text, "reason": "seen",
                "text_reason": "a placard", "text_edge": "none", "text_box": [300, 300, 600, 600]}
    monkeypatch.setattr(beat_images, "picture_look", look)
    monkeypatch.setattr(asset_pipeline, "_ensure_pool", lambda topic, *a, **k: True)
    return folder, looks


def _busy(monkeypatch):
    def held(*a, **k):
        raise PoolBusy("held")
    monkeypatch.setattr(asset_pipeline, "_fetch", held)


FAILURES = {
    "the search timed out": ("the photo search timed out",
                             lambda mp, assets: _search(mp, raises=subprocess.TimeoutExpired("fetch", 1))),
    "a source did not answer": ("the photo search failed: a source did not answer",
                                lambda mp, assets: _search(mp, code=credits.FETCH_FAILED_EXIT)),
    "the fetcher crashed": ("the photo search stopped with an error", lambda mp, assets: _search(mp, code=1)),
    "the vision review was unavailable": ("the photo review was unavailable",
                                          lambda mp, assets: _unreviewed(mp, assets, "01_topic")),
    "the set was busy": ("its photos are being fetched or checked right now", lambda mp, assets: _busy(mp)),
    "the picture screen was unavailable": ("9 photos could not be screened for burned-in text yet",
                                           lambda mp, assets: _screen(mp, assets, "01_topic", looked=False)),
}


@pytest.mark.parametrize("kind", sorted(FAILURES))
def test_a_failure_to_ask_is_never_an_answer(kind, db, gate, monkeypatch):
    """Review round 1, B1, each kind through the probe's real path (asset_pipeline._ensure_pool, _fetch, the review
    and the screen run; only the process, the model or the look is stood in for). The first version parked the topic:
    "no photos: the fetch found nothing new" after a failed search, "not approved" after a review that never ran."""
    said, arrange = FAILURES[kind]
    _set(db, "01_topic", CHECKING)
    arrange(monkeypatch, gate)
    assert intake_gate.check_waiting(db) == []
    assert _status(db, "01_topic") == CHECKING and db.photo_check_reasons() == {}
    wait = db.photo_check_waits()["01_topic"]
    assert wait["why"].startswith("could not check photos yet: ") and said in wait["why"] and wait["tries"] == 1
    card = make_command_handler(db, lambda: None, lambda *a, **k: "", assets_dir=gate)("queue", "all")
    assert "<b>Checking photos</b> · 1" in card and "could not check photos yet: " in card
    assert "Needs photos" not in card and "found nothing" not in card and "not approved" not in card


def test_the_fetcher_says_a_failed_request_apart_from_a_short_search(db, monkeypatch):
    import requests

    import scripts.fetch_commons_images as fetcher
    monkeypatch.setattr(fetcher, "PipelineDatabase", lambda: db)
    monkeypatch.setattr("src.topic_store.read_queries", lambda path: {"01_topic": {"queries": ["x"]}})
    monkeypatch.setattr("sys.argv", ["fetch_commons_images.py", "--topic-id", "01_topic"])

    def no_route(*a, **k):
        raise requests.ConnectionError("no route")
    monkeypatch.setattr(fetcher, "fetch_topic", no_route)
    assert fetcher.main() == credits.FETCH_FAILED_EXIT == 4
    monkeypatch.setattr(fetcher, "fetch_topic", lambda *a, **k: 0)
    assert fetcher.main() == asset_pipeline.FETCH_SHORT_EXIT


def test_a_check_that_cannot_be_made_backs_off_and_an_operator_recheck_asks_now(db, gate, monkeypatch):
    """Review round 1, S3: 15 minutes, 1 hour, 6 hours, then daily; kept in the database (a restart does not ask at
    once); never a search every 15 minutes for ever. `/queue check N` asks now and starts the wait over."""
    from src.db import PHOTO_CHECK_BACKOFF
    assert PHOTO_CHECK_BACKOFF == (900, 3600, 21600, 86400)
    for t in ("02_topic", "03_topic"):
        _set(db, t, "queued")
    _set(db, "01_topic", CHECKING)
    calls = _search(monkeypatch, raises=subprocess.TimeoutExpired("fetch", 1))
    waits = []
    for _ in range(5):
        before, asked = datetime.now(UTC), len(calls)
        assert intake_gate.check_waiting(db) == [] and len(calls) > asked
        wait = db.photo_check_waits()["01_topic"]
        waits.append(round((datetime.fromisoformat(wait["next"]) - before).total_seconds()))
        asked = len(calls)
        assert intake_gate.check_waiting(db) == [] and len(calls) == asked            # not due: no search
        assert intake_gate.due(PipelineDatabase(db_path=db.db_path, topic_bank_file=db.topic_bank_file)) == []
        with db._conn() as conn:   # the wait passes
            conn.execute("UPDATE settings SET value = ? WHERE key = 'photo_check_wait:01_topic'",
                         (json.dumps({**wait, "next": "2000-01-01T00:00:00+00:00"}),))
    assert waits == [900, 3600, 21600, 86400, 86400]
    intake_gate.check_waiting(db)
    asked = len(calls)
    handle = make_command_handler(db, lambda: None, lambda *a, **k: "", assets_dir=gate)
    assert "Checking the photos of <b>Topic 1</b> again" in handle("qcheck", "1")[0]
    assert db.photo_check_waits() == {} and [t["id"] for t in intake_gate.due(db)] == ["01_topic"]
    intake_gate.check_waiting(db)
    assert len(calls) > asked and db.photo_check_waits()["01_topic"]["tries"] == 1


def test_a_burst_of_adds_is_probed_one_topic_at_a_time(db, gate, monkeypatch):
    import time
    for t in ("01_topic", "02_topic", "03_topic"):
        _set(db, t, CHECKING)
    running, most, order = [], [], []

    def search(topic, *a, **k):
        running.append(topic["id"])
        most.append(len(running))
        order.append(topic["id"])
        time.sleep(0.05)
        running.remove(topic["id"])
        return False
    monkeypatch.setattr(asset_pipeline, "_ensure_pool", search)
    threads = [threading.Thread(target=intake_gate.check_waiting, args=(db,)) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    intake_gate.check_waiting(db)
    assert max(most) == 1 and sorted(order) == ["01_topic", "02_topic", "03_topic"]


def test_a_set_the_operator_reviewed_is_never_searched_again(db, gate):
    """The existing rule (asset_pipeline._ensure_pool: a human decision stands) holds at intake: the fixture refuses
    any search, and the topic is parked on the set as the operator left it."""
    _pool(gate, "01_topic", usable=3, reviewed_by="operator")
    _set(db, "01_topic", CHECKING)
    settled = [s for s in intake_gate.check_waiting(db) if s[0]["id"] == "01_topic"]
    assert [(t["id"], r) for t, r in settled] == [("01_topic", db.photo_check_reasons()["01_topic"])]
    assert _status(db, "01_topic") == NEEDS_PHOTOS and "3 of 9 usable" in settled[0][1]


def test_a_parked_topic_is_checked_again_on_request_and_after_a_photo_is_added(db, gate, monkeypatch):
    _set(db, "01_topic", NEEDS_PHOTOS)
    db.set_setting("photo_check:01_topic", "no photos")
    assert db.recheck_photos("01_topic") and _status(db, "01_topic") == CHECKING
    assert "01_topic" not in db.photo_check_reasons()
    _set(db, "02_topic", "queued")
    assert not db.recheck_photos("02_topic")                      # a queued topic is left as it is
    # the upload flow's own entry point asks for the same check
    from src import telegram_images
    _set(db, "01_topic", NEEDS_PHOTOS)
    monkeypatch.setattr(telegram_images, "write_contact_sheet", lambda *a, **k: None)
    buffer = __import__("io").BytesIO()
    Image.new("RGB", (64, 48), "white").save(buffer, "JPEG")
    telegram_images.add_image(db, gate, "01_topic", {"source": "https://example.org/p", "licence": "CC0",
                                                     "licence_url": "", "author": "A"}, buffer.getvalue(), 1)
    assert _status(db, "01_topic") == CHECKING


def test_a_runs_selection_queues_ready_waiting_topics_without_a_search(db, gate):
    for t in ("01_topic", "02_topic"):
        _set(db, t, CHECKING)
    _pool(gate, "02_topic")
    assert "02_topic" in intake_gate.admit_ready(db)
    assert _status(db, "01_topic") == CHECKING and _status(db, "02_topic") == "queued"


def test_a_run_with_nothing_else_to_make_asks_about_the_waiting_topics_as_selection_did(db, gate, monkeypatch):
    for t in ("01_topic", "02_topic", "03_topic"):
        _set(db, t, CHECKING)
    _pool(gate, "02_topic")
    monkeypatch.setattr(asset_pipeline, "ensure_pool", lambda topic, *a, **k: topic["id"] == "02_topic")
    assert intake_gate.admit_first_passing(db)["id"] == "02_topic"
    assert [_status(db, t) for t in ("01_topic", "02_topic", "03_topic")] == [CHECKING, "queued", CHECKING]
    assert db.photo_check_waits() == {}                       # a slot's ask never defers or parks
    source = inspect.getsource(app.PipelineCoordinator.run_cycle)
    assert source.index("intake_gate.admit_ready(self.db)") < source.index("self.db.ranked_topics()")
    assert "intake_gate.admit_first_passing(self.db)" in source


def test_the_background_job_says_the_outcome_and_holds_no_run_lock(db, gate, monkeypatch):
    for t in ("02_topic", "03_topic"):
        _set(db, t, "queued")
    _set(db, "01_topic", CHECKING)
    monkeypatch.setattr(asset_pipeline, "_ensure_pool", lambda topic, *a, **k: False)
    said = []
    app.check_waiting_photos(db, lambda text, **kw: said.append((text, kw)))
    assert len(said) == 1 and "Topic 1: needs photos (no photos: it has no image search terms yet" in said[0][0]
    assert app.check_waiting_photos(db, lambda text, **kw: said.append(text)) == [] and len(said) == 1
    # module-level functions with no closure: the daemon's run_lock (a local of main()) is out of their reach
    for fn in (app.check_waiting_photos, app.start_photo_checks):
        assert fn.__closure__ is None and "run_lock" not in fn.__code__.co_names
    stop = threading.Event()
    stop.set()
    thread = app.start_photo_checks(db, lambda text, **kw: None, stop)
    thread.join(5)
    assert thread.name == "intake-photo-check" and thread.daemon and not thread.is_alive()


# ------------------------------------------------------------------ flawed and unscreened photos are not "enough"
def _flaw(folder, names, verdict):
    """The run's own screen record beside the photos (beat_images.TEXT_SCREEN_FILE), as a render leaves it: a
    verdict for every photo of the set, text or an object in those named."""
    from src import beat_images
    clean = {"screen": beat_images.TEXT_SCREEN_VERSION, "answer_check": beat_images.ANSWER_CHECK, "edge": "none",
             "box": [300, 300, 600, 600], "text": False, "reason": ""}
    record = {credits.sha256_file(p): {**clean, **(verdict if p.name in names else {})}
              for p in sorted(folder.glob("*.jpg"))}
    (folder / beat_images.TEXT_SCREEN_FILE).write_text(json.dumps(record), encoding="utf-8")


def test_a_photo_kept_only_for_want_of_others_does_not_count_at_intake(db, gate, monkeypatch):
    """Operator addition 2026-12-13 (development log 16:25: "burned-in text: ... kept, too few photos otherwise"):
    nine usable photos, two with text the screen could not crop away. The render's rule still calls the set ready
    (unchanged here); the intake decision counts seven clean photos and parks it, saying so."""
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    need = config.MIN_SCENE_IMAGES
    folder = _pool(gate, "01_topic", usable=need)
    _flaw(folder, ["00_commons.jpg", "01_commons.jpg"], {"text": True, "reason": "a museum placard"})
    assert asset_pipeline.pool_ready("01_topic") is True                      # the render's rule, as before
    assert asset_pipeline.intake_ready("01_topic") is False
    said = f"{need - 2} clean photos of {need} needed: 2 of its {need} usable photos carry burned-in text"
    assert asset_pipeline.intake_reason("01_topic").startswith(said)
    for t in ("02_topic", "03_topic"):
        _set(db, t, "archived")
    _set(db, "01_topic", CHECKING)
    monkeypatch.setattr(asset_pipeline, "_ensure_pool", lambda topic, *a, **k: True)
    assert intake_gate.admit_ready(db) == []                                  # not on the way in...
    monkeypatch.setattr(asset_pipeline, "ensure_pool", lambda topic, *a, **k: True)
    assert intake_gate.admit_first_passing(db) is None                        # ...nor at a slot
    [(topic, reason)] = intake_gate.check_waiting(db)
    assert reason.startswith(said) and _status(db, "01_topic") == NEEDS_PHOTOS
    _set(db, "01_topic", "queued")
    assert intake_gate.not_ready(db, gate)[0]["01_topic"].startswith(said)    # and `/queue check` parks it


def test_a_set_with_enough_clean_photos_passes_whatever_its_flawed_ones(db, gate, monkeypatch):
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    need = config.MIN_SCENE_IMAGES
    folder = _pool(gate, "01_topic", usable=need + 2)
    _flaw(folder, ["00_commons.jpg", "01_commons.jpg"], {"text": True, "reason": "a caption strip"})
    assert asset_pipeline.intake_state("01_topic") == {"ready": True, "reason": "", "unscreened": [], "unchecked": 0}


def test_a_set_nobody_screened_does_not_pass_until_the_probe_has_screened_it(db, gate, monkeypatch):
    """Review round 1, S4: "never screened" counted as clean, silently. The local read says how many are not
    screened and admits nothing; the probe runs the render's own screen (cached beside the photos), then the clean
    rule: here two photos carry text, so seven clean of nine park the topic."""
    from src import beat_images
    folder, looks = _screen(monkeypatch, gate, "01_topic", text=("00_commons.jpg", "01_commons.jpg"))
    state = asset_pipeline.intake_state("01_topic")
    assert state["ready"] is False and len(state["unscreened"]) == 9
    assert state["reason"] == "0 clean photos of 9 needed; 9 not yet screened for burned-in text"
    for t in ("02_topic", "03_topic"):
        _set(db, t, "archived")
    _set(db, "01_topic", CHECKING)
    assert intake_gate.admit_ready(db) == [] and looks == []                  # a local read never asks the model
    [(topic, reason)] = intake_gate.check_waiting(db)
    assert sorted(looks) == sorted(p.name for p in folder.glob("*.jpg"))      # one look each
    assert reason.startswith("7 clean photos of 9 needed: 2 of its 9 usable photos carry burned-in text")
    assert (folder / beat_images.TEXT_SCREEN_FILE).is_file()
    looks.clear()                                                             # a later render pays nothing
    beat_images.without_burned_in_text(sorted(folder.glob("*.jpg")), "Topic 1", config.MIN_SCENE_IMAGES)
    assert looks == []


def test_a_screened_clean_set_joins_the_queue_and_one_probe_screens_at_most_its_cap(db, gate, monkeypatch):
    folder, looks = _screen(monkeypatch, gate, "01_topic")
    for t in ("02_topic", "03_topic"):
        _set(db, t, "archived")
    _set(db, "01_topic", CHECKING)
    [(topic, reason)] = intake_gate.check_waiting(db)
    assert reason is None and _status(db, "01_topic") == "queued" and len(looks) == 9
    monkeypatch.setattr(asset_pipeline, "INTAKE_SCREEN_MAX", 4)
    looks.clear()
    _pool(gate, "02_topic", usable=12)
    assert asset_pipeline.screen_for_intake({"id": "02_topic", "title": "Topic 2"},
                                            asset_pipeline.intake_state("02_topic")["unscreened"]) == 4
    assert len(looks) == 4 and len(asset_pipeline.intake_state("02_topic")["unscreened"]) == 8


def test_reading_the_screen_record_writes_nothing_and_never_calls_an_unlooked_crop_a_flaw(gate, monkeypatch):
    """Review round 1, S4: the first read cut crop copies into cache/text_crop (34 files from a read-only run) and
    counted a copy nobody had looked at as a flaw."""
    from src import beat_images
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    crops = gate.parent / "text_crop"
    monkeypatch.setattr(beat_images, "TEXT_CROP_DIR", crops)
    monkeypatch.setattr(beat_images, "picture_look", lambda *a, **k: pytest.fail("the model was asked"))
    folder = _pool(gate, "01_topic")
    # text in a bottom band the screen would crop away, the copy never made: unknown, not flawed
    _flaw(folder, ["00_commons.jpg"], {"text": True, "reason": "a caption", "edge": "bottom",
                                        "box": [900, 0, 1000, 1000]})
    before = sorted(p.name for p in folder.iterdir())
    states = beat_images.screen_states(folder, [f"{i:02d}_commons.jpg" for i in range(9)])
    assert states["00_commons.jpg"] is None and all(states[f"{i:02d}_commons.jpg"] == "" for i in range(1, 9))
    assert not crops.exists() and sorted(p.name for p in folder.iterdir()) == before
    assert asset_pipeline.intake_state("01_topic")["unscreened"] == ["00_commons.jpg"]


# ------------------------------------------------------------------ existing data
OLD_SHAPE = """
CREATE TABLE topics (id TEXT PRIMARY KEY, title TEXT NOT NULL, sub_theme TEXT, hook TEXT, location_json TEXT,
    key_facts_json TEXT, hashtags_json TEXT, meta_categories_json TEXT, status TEXT DEFAULT 'queued',
    times_published INTEGER DEFAULT 0, last_run_id TEXT, updated_at TEXT);
INSERT INTO topics (id, title, status, updated_at) VALUES
    ('01_topic', 'Topic 1', 'queued', '2026-10-25T09:00:00+00:00'),
    ('02_topic', 'Topic 2', 'published', '2026-10-26T09:00:00+00:00'),
    ('09_old', 'Old', 'failed', '2026-10-27T09:00:00+00:00');
"""


def test_start_up_changes_no_existing_topic_of_an_old_shape_database(gate, tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(OLD_SHAPE)
    conn.commit()
    conn.close()
    for _ in range(2):   # opened twice: the migration is idempotent
        db = PipelineDatabase(db_path=path, topic_bank_file=_bank(tmp_path))
    rows = {t["id"]: (t["status"], t["updated_at"]) for t in db.list_all_topics()}
    assert rows["01_topic"] == ("queued", "2026-10-25T09:00:00+00:00")       # queued before the check: still queued
    assert rows["02_topic"] == ("published", "2026-10-26T09:00:00+00:00")
    assert rows["09_old"] == ("failed", "2026-10-27T09:00:00+00:00")
    assert rows["03_topic"][0] == CHECKING                                   # new to this database: checked first
    assert [t["id"] for t in db.ranked_topics()] == ["01_topic"] and db.photo_check_reasons() == {}


def test_queue_check_parks_the_queued_topics_that_are_not_ready_and_undo_puts_them_back(db, gate, tmp_path):
    _pool(gate, "01_topic")
    _pool(gate, "02_topic", usable=2)
    handle = make_command_handler(db, lambda: None, lambda *a, **k: "", assets_dir=gate)
    text, _ = handle("qcheck", "")
    assert "<b>Photo check</b> of 3 queued topics · 2 need photos · 0 checking photos · 1 stay queued" in text
    assert "Topic 2: approved, but short for a video" in text
    assert "Topic 3: no photos: it has no image search terms yet" in text
    assert [_status(db, t) for t in ("01_topic", "02_topic", "03_topic")] == ["queued", NEEDS_PHOTOS, NEEDS_PHOTOS]
    assert set(db.photo_check_reasons()) == {"02_topic", "03_topic"}
    assert [t["id"] for t in db.ranked_topics()] == ["01_topic"]
    assert "All 1 queued topics have a photo set ready" in handle("qcheck", "")[0]     # nothing left to park
    undone = handle("undo", "")
    assert "Photo check of the queue (2 set aside)" in undone and "Back in the queue: Topic 2, Topic 3" in undone
    assert {_status(db, t) for t in ("01_topic", "02_topic", "03_topic")} == {"queued"}
    assert db.photo_check_reasons() == {}


def test_queue_check_n_checks_one_parked_topic_again(db, gate):
    handle = make_command_handler(db, lambda: None, lambda *a, **k: "", assets_dir=gate)
    handle("qcheck", "")
    assert _status(db, "02_topic") == NEEDS_PHOTOS
    assert "Checking the photos of <b>Topic 2</b> again" in handle("qcheck", "2")[0]
    assert _status(db, "02_topic") == CHECKING
    _set(db, "03_topic", NEEDS_PHOTOS)
    _pool(gate, "03_topic")
    assert "has enough usable photos now and joined the queue" in handle("qcheck", "3")[0]
    assert _status(db, "03_topic") == "queued"
    _set(db, "01_topic", "published")
    assert "Only a topic listed under Needs photos" in handle("qcheck", "1")[0]
    assert _status(db, "01_topic") == "published"


def test_typed_queue_check_reaches_the_handler_as_a_background_job():
    from src import telegram_bot, telegram_commands
    assert telegram_commands.normalise_command("queue", "check") == ("qcheck", "")
    assert telegram_commands.normalise_command("queue", "check 4") == ("qcheck", "4")
    assert "qcheck" in telegram_bot.SLOW_COMMANDS and telegram_bot.JOB_TITLES["qcheck"] == "Checking photo sets"
    assert "/queue check" in telegram_commands.help_text("Topics")


def test_a_handler_never_searches_and_says_where_the_topic_stands(db, gate, monkeypatch):
    """Requeue, Bump and Undo in a handler only mark the topic (the fixture refuses a search and the public
    ensure_pool), and no reply says "restored to the queue" of a topic that waits for its check."""
    monkeypatch.setattr(asset_pipeline, "_ensure_pool", lambda *a, **k: pytest.fail("asked in a handler"))
    handle = make_command_handler(db, lambda: None, lambda *a, **k: "", assets_dir=gate)
    _set(db, "01_topic", "failed")
    said = handle("requeue", "1")
    assert "restored to the queue" not in said and "Its photos are checked first" in said
    _set(db, "02_topic", "archived")
    assert "Its photos are checked first" in handle("bump", "2")
    db.archive_topics(["03_topic"], "Drop of Topic 3")
    undone = handle("undo", "")
    assert "Back in the queue" not in undone and "Photos checked first" in undone and "Topic 3" in undone
    assert [_status(db, t) for t in ("01_topic", "02_topic", "03_topic")] == [CHECKING] * 3


# ------------------------------------------------------------------ what the Queue card says
def test_the_queue_card_lists_checking_and_parked_topics_outside_the_queue(db, gate):
    _pool(gate, "01_topic")
    _set(db, "02_topic", NEEDS_PHOTOS)
    db.set_setting("photo_check:02_topic", "approved, but short for a video: 2 topic photos, 0 context: 2 of 9 usable")
    _set(db, "03_topic", CHECKING)
    text = make_command_handler(db, lambda: None, lambda *a, **k: "", assets_dir=gate)("queue", "")
    assert text.startswith("📋 <b>Queue</b> · 1 queued")
    assert "<b>Checking photos</b> · 1\n  3. Topic 3 · joins the queue if they pass" in text
    assert ("<b>Needs photos</b> · 1\n  2. Topic 2 · approved, but short for a video: 2 topic photos, 0 context: "
            "2 of 9 usable") in text
    assert "<code>/photos 2 upload</code>" in text and "<code>/queue check 2</code>" in text
    assert "Can be restored" not in text and "Script Ready" not in text
    queue_part = text.split("<b>Checking photos</b>")[0]
    assert "Topic 2" not in queue_part and "Topic 3" not in queue_part


def test_every_queue_row_states_its_photo_state_and_none_says_script_ready(tmp_path, monkeypatch):
    names = ["ready", "short", "review", "held", "rejected", "noterms", "unsearched", "searched", "damaged"]
    bank = tmp_path / "bank.json"
    bank.write_text(json.dumps({"topics": [{"id": n, "title": n.capitalize(), "hook": "h",
                                            "location": {"name": "X", "country": "Y"}} for n in names]}),
                    encoding="utf-8")
    db = PipelineDatabase(db_path=tmp_path / "t.db", topic_bank_file=bank)
    assets = tmp_path / "assets"
    _pool(assets, "ready")
    _pool(assets, "short", usable=2)
    _pool(assets, "review", usable=4, reviewed=False)
    for name, record in (("held", {"fetch_held": "no verified subject"}), ("searched", {}),
                         ("rejected", {"rejected_by_review": [{"title": "File:X.jpg"}]})):
        (assets / name).mkdir()
        save_credits(assets / name, {"reviewed": False, "images": [],
                                     "pool_fetched_at": datetime.now(UTC).isoformat(), **record})
    (assets / "damaged").mkdir()
    (assets / "damaged" / "credits.json").write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(asset_pipeline, "has_search_terms", lambda topic_id: topic_id != "noterms")
    text = make_command_handler(db, lambda: None, lambda *a, **k: "", assets_dir=assets)("queue", "all")
    said = {m.group(1): m.group(2) for m in re.finditer(r"\d+\. (\w+)(?: \[[^\]]*\])?\n\s+<[bi]>(.*?)</[bi]>", text)}
    assert said == {
        "Ready": "🟢 Ready to render", "Short": f"🟠 Short of usable photos (2 of {config.MIN_SCENE_IMAGES})",
        "Review": "🟡 Needs image review", "Held": "🔴 No photos · the search is held",
        "Rejected": "🔴 No photos · none passed review", "Noterms": "🔴 No photos · no search terms",
        "Unsearched": "⚪ No photos yet · not searched", "Searched": "⚪ No photos yet",
        "Damaged": "🔴 Photo record unreadable"}
    assert "Script Ready" not in text


# ------------------------------------------------------------------ no search terms
def test_a_topic_with_no_search_terms_is_said_so_by_the_reason_and_by_the_fetcher(db, gate, monkeypatch, capsys):
    assert asset_pipeline.not_ready_reason("01_topic") == asset_pipeline.NO_SEARCH_TERMS
    monkeypatch.setattr(asset_pipeline, "has_search_terms", lambda topic_id: True)
    assert asset_pipeline.not_ready_reason("01_topic").startswith("no photos: the fetch found nothing new")
    import scripts.fetch_commons_images as fetcher
    monkeypatch.setattr(fetcher, "PipelineDatabase", lambda: db)
    monkeypatch.setattr(fetcher, "fetch_topic", lambda *a, **k: pytest.fail("searched a topic with no terms"))
    monkeypatch.setattr("sys.argv", ["fetch_commons_images.py", "--topic-id", "01_topic"])
    assert fetcher.main() == credits.NO_SEARCH_TERMS_EXIT == 3
    assert "01_topic: not searched: no image search terms" in capsys.readouterr().out


def test_a_search_that_was_not_made_for_want_of_terms_is_not_recorded_as_made(monkeypatch, tmp_path):
    import importlib
    real = importlib.reload(asset_pipeline)   # the fixture-free module: _fetch as shipped
    monkeypatch.setattr(real.subprocess, "run", lambda *a, **k: type("Done", (), {
        "returncode": credits.NO_SEARCH_TERMS_EXIT, "stdout": "t: no image search terms", "stderr": ""})())
    assert real._fetch("t", tmp_path) is False
    monkeypatch.setattr(real.subprocess, "run", lambda *a, **k: type("Done", (), {
        "returncode": real.FETCH_SHORT_EXIT, "stdout": "", "stderr": ""})())
    assert real._fetch("t", tmp_path) is True


def test_the_shipped_bank_topics_without_search_terms_are_the_eight_the_audit_named():
    bank = json.loads((ROOT / "data" / "topics" / "topic_bank.json").read_text(encoding="utf-8"))["topics"]
    queries = json.loads((ROOT / "data" / "topics" / "image_queries.json").read_text(encoding="utf-8"))
    assert sorted(t["id"] for t in bank if not queries.get(t["id"])) == [
        "angkor", "borobudur", "great_zimbabwe", "lalibela", "monte_alban", "nan_madol", "palenque", "rapa_nui"]


# ------------------------------------------------------------------ the rights rule: at intake only
def _photo(i, **changed):
    return {"file": f"{i}.jpg", "title": f"File:P{i}.jpg", "license": "CC BY 4.0", "artist": "A",
            "license_url": "https://creativecommons.org/licenses/by/4.0/", "provider": "commons",
            "source_url": f"https://commons.wikimedia.org/wiki/File:P{i}.jpg", "source_sha256": f"h{i}",
            "vision_review": dict(OK), **changed}


UNVERIFIED = {
    "an Openverse licence never checked at the source": {"provider": "openverse"},
    "CC BY with no author to credit": {"artist": ""},
    "CC BY with an unknown author": {"artist": "Unknown"},
    "no source page": {"source_url": ""},
    "no licence link": {"license_url": ""},
    "a licence the project does not accept": {"license": "CC BY-NC 4.0"},
}


@pytest.mark.parametrize("case", sorted(UNVERIFIED))
def test_intake_counts_only_rights_verified_photos_and_a_render_picks_as_it_did(case, gate):
    """Review round 1, S1, as split by the re-review (R1): credits.rights_verified is the ledger's whole test (a
    photo it fails is written "rights_status": "unverified", and the release check then holds the video:
    run_trepanation_miracle_1793711111, 9 of 9). The intake count applies it; a render's tiers, its usable photos
    and its readiness are as on base (the rule in tier() changed which photos 14 of 34 production-sample runs would
    pick), so intake is stricter than a render, never looser."""
    need = config.MIN_SCENE_IMAGES
    good = [_photo(i) for i in range(need)]
    bad = [_photo(i, **UNVERIFIED[case]) for i in range(need)]
    assert all(credits.rights_verified(p) for p in good) and not any(credits.rights_verified(p) for p in bad)
    assert asset_pipeline.intake_photos(good + bad) == good
    for photos in (good, bad):                                 # the render side: unchanged by the rights rule
        assert {image_review.tier(p) for p in photos} == {"topic"}
        assert image_review.usable_photos(photos) == photos and image_review.readiness(photos, True)["ready"]
    for name, photos in (("01_topic", good), ("02_topic", bad)):
        record = credits.load_credits(_pool(gate, name))       # real files, with these rights records
        record["images"] = [{**photo, "file": image["file"]}
                            for image, photo in zip(record["images"], photos, strict=True)]
        save_credits(gate / name, record)
    assert asset_pipeline.pool_ready("01_topic") and asset_pipeline.pool_ready("02_topic")
    assert asset_pipeline.intake_ready("01_topic") and not asset_pipeline.intake_ready("02_topic")
    assert asset_pipeline.intake_reason("02_topic") == (
        f"0 of {need} usable photos have a verified licence; {need} photos' licences are not verified yet")


def test_the_rights_rule_is_in_the_ledger_and_the_intake_count_and_not_in_a_render():
    source = (ROOT / "src" / "credits.py").read_text(encoding="utf-8")
    assert "rights_known = rights_verified(rec)" in source
    assert "licence_unchecked(rec)" in inspect.getsource(credits.rights_evidence_ok)
    assert "rights_verified(image)" in inspect.getsource(asset_pipeline.intake_photos)
    assert "intake_photos(every)" in inspect.getsource(asset_pipeline.intake_state)
    users = [p.name for p in [ROOT / "main.py", *sorted((ROOT / "src").glob("*.py"))]
             if "rights_verified(" in p.read_text(encoding="utf-8")]
    assert users == ["asset_pipeline.py", "credits.py"]        # R2-RIGHTS aligns the render in its own row


def test_the_parked_reason_says_how_many_licences_are_not_verified(db, gate):
    folder = _pool(gate, "01_topic")
    record = credits.load_credits(folder)
    for image in record["images"][:4]:
        image.update(license="CC BY 4.0", license_url="https://creativecommons.org/licenses/by/4.0/", artist="")
    save_credits(folder, record)
    assert asset_pipeline.pool_ready("01_topic") is True       # a render would make it, as before
    reason = asset_pipeline.intake_reason("01_topic")
    assert reason == "5 of 9 usable photos have a verified licence; 4 photos' licences are not verified yet"
    for t in ("02_topic", "03_topic"):
        _set(db, t, "archived")
    _set(db, "01_topic", CHECKING)
    record["reviewed_by"] = "operator"      # the operator's set: never searched again
    save_credits(folder, record)
    [(topic, said)] = intake_gate.check_waiting(db)
    assert said == reason and _status(db, "01_topic") == NEEDS_PHOTOS
    record["images"][0]["artist"] = "A"                        # one left unverified, and the set short for a render
    record["images"] = record["images"][:8]
    save_credits(folder, record)
    assert asset_pipeline.intake_reason("01_topic").endswith("8 of 9 usable; 3 photos' licences are not verified yet")
    record["images"] = [im for n, im in enumerate(record["images"]) if n not in (1, 2)]
    save_credits(folder, record)
    assert asset_pipeline.intake_reason("01_topic").endswith("; 1 photo's licence is not verified yet")


# ------------------------------------------------------------------ never beside a run that is producing (R3)
def test_the_check_waits_while_a_run_is_producing_and_goes_on_after(db, gate, monkeypatch):
    """Re-review of 2026-12-13, R3: the check's searches and up to 24 model looks a topic ran beside a render's own
    calls. While a run is producing no topic is asked; a check under way finishes the photo in hand and stops,
    with no failed try counted; the next pass goes on from the photos already screened."""
    folder, looks = _screen(monkeypatch, gate, "01_topic")
    for t in ("02_topic", "03_topic"):
        _set(db, t, "archived")
    _set(db, "01_topic", CHECKING)
    searched = []
    monkeypatch.setattr(asset_pipeline, "_ensure_pool", lambda topic, *a, **k: searched.append(topic["id"]) or True)
    assert intake_gate.check_waiting(db, lambda: True) == []
    assert searched == [] and looks == [] and db.photo_check_waits() == {}    # not asked at all
    assert app.check_waiting_photos(db, lambda *a, **k: pytest.fail("a notice was sent"), lambda: True) == []
    assert db.get_setting("busy:the intake photo check") in (None, "")       # nor a lease taken for nothing
    assert intake_gate.check_waiting(db, lambda: len(looks) >= 3) == []       # a run starts during the third look
    assert len(looks) == 3 and _status(db, "01_topic") == CHECKING
    assert db.photo_check_waits() == {} and [t["id"] for t in intake_gate.due(db)] == ["01_topic"]
    [(topic, reason)] = intake_gate.check_waiting(db, lambda: False)          # the run is over
    assert reason is None and _status(db, "01_topic") == "queued" and len(looks) == 9 == len(set(looks))


def test_a_run_is_producing_while_the_run_lock_is_held_and_not_while_it_waits_for_its_review(db):
    """The signal the scheduler and the Stop and restart guards read, looked at and never taken. A run that waits
    for the operator's decision on its review (the production lease's mark) is not producing: that wait can last
    until the next daily run."""
    lock = threading.Lock()
    assert app.run_producing(db, lock) is False
    with lock:
        assert app.run_producing(db, lock) is True                            # a run with no lease (bot-only)
        with app.busy_lease(db, app.PRODUCTION_LEASE):
            assert app.run_producing(db, lock) is True
            assert app._lease_review(db, "run_1") and app.run_producing(db, lock) is False
            assert app._lease_review(db, None) and app.run_producing(db, lock) is True
        db.set_setting("busy:" + app.PRODUCTION_LEASE, "{not json")
        assert app.run_producing(db, lock) is True                            # unreadable: not known to be idle
    assert not lock.locked()
    source = inspect.getsource(app.start_photo_checks) + inspect.getsource(app.run_producing)
    assert "run_lock.locked()" in source and "with run_lock" not in source and "run_lock.acquire" not in source
    assert inspect.getsource(app).count("start_photo_checks(") == 3 == 1 + inspect.getsource(app).count(
        "bot.notify, run_lock=run_lock)")


def test_an_unavailable_screen_is_asked_once_and_not_for_every_photo(db, gate, monkeypatch):
    folder, looks = _screen(monkeypatch, gate, "01_topic", looked=False)
    names = asset_pipeline.intake_state("01_topic")["unscreened"]
    assert len(names) == 9 and asset_pipeline.screen_for_intake({"id": "01_topic", "title": "Topic 1"}, names) == 1
    assert 1 <= len(looks) <= 2 and set(looks) == {names[0]}   # the one photo, with the screen's own second try


# ------------------------------------------------------------------ stored source links
def test_tracking_parameters_are_stripped_and_nothing_else_of_the_link():
    strip = credits.strip_tracking
    assert strip("https://example.org/item/1?utm_source=a&utm_medium=b&utm_campaign=c") == "https://example.org/item/1"
    assert strip("https://example.org/i?a=1&utm_source=x&b=2") == "https://example.org/i?a=1&b=2"
    assert strip("https://example.org/i?a=1&utm_campaign=x") == "https://example.org/i?a=1"
    assert strip("https://example.org/i?utm_medium=x#part") == "https://example.org/i#part"
    for kept in ("https://commons.wikimedia.org/wiki/File:A_utm_b.jpg", "https://example.org/i?q=utm_source=3", "",
                 "Own work (photographed by the operator)"):
        assert strip(kept) == kept


def test_every_provider_stores_its_record_link_without_tracking_parameters(monkeypatch):
    stored = museum_sources._candidate(source_url="https://example.org/r/9?utm_source=one&utm_campaign=tag&id=9",
                                       license="CC0")
    assert stored["source_url"] == "https://example.org/r/9?id=9"
    assert stored["worldwide_basis"]["evidence"] == "https://example.org/r/9?id=9"
    monkeypatch.setattr(config, "EUROPEANA_API_KEY", "k")
    monkeypatch.setattr(museum_sources, "_get", lambda *a, **k: {"items": [{
        "rights": ["http://creativecommons.org/licenses/by/4.0/"], "edmIsShownBy": ["https://files.example.org/a.jpg"],
        "guid": "https://www.europeana.eu/item/1/abc?utm_source=one&utm_medium=two&utm_campaign=made-up-tag",
        "title": ["A"], "dataProvider": ["Holder"]}]})
    found = museum_sources.europeana_search("a")
    assert [c["source_url"] for c in found] == ["https://www.europeana.eu/item/1/abc"]


def test_no_tracked_photo_record_keeps_a_tracking_parameter_in_a_source_link():
    kept = [path.parent.name for path in sorted((ROOT / "assets").glob("*/credits.json"))
            if re.search(r'"source_url": "[^"]*[?&]utm_', path.read_text(encoding="utf-8"))]
    assert kept == []


def test_tracked_records_carry_no_tracking_parameter_outside_wikimedia_file_hosts():
    """Review round 1, S5: any utm_* on a host that is not Wikimedia's own file server (whose three parameters name
    the host, the API module and original/thumbnail, none of them the caller) fails. Values are never printed."""
    link = re.compile(r'https?://([^/"\s]+)[^"\s]*[?&]utm_')
    kept = sorted({f"{path.parent.name}: {host}" for path in (ROOT / "assets").glob("*/credits.json")
                   for host in link.findall(path.read_text(encoding="utf-8"))
                   if not host.endswith(".wikimedia.org")})
    assert kept == []


def test_a_stored_link_loses_its_tracking_parameter_on_every_read_and_the_next_save(tmp_path):
    folder = tmp_path / "t"
    folder.mkdir()
    Image.new("RGB", (64, 48), "white").save(folder / "00_commons.jpg")
    tracked = "https://www.europeana.eu/item/1/abc?utm_source=one&utm_campaign=made-up-tag"
    row = {"file": "00_commons.jpg", "title": "A", "license": "CC0", "source_url": tracked}
    (folder / "credits.json").write_text(json.dumps({"reviewed": False, "images": [row],
                                                     "rejected_by_review": [dict(row, file="x.jpg")]}),
                                         encoding="utf-8")
    record = credits.load_credits(folder)                      # what every credit, ledger and card reads
    assert record["images"][0]["source_url"] == "https://www.europeana.eu/item/1/abc"
    assert "utm_" in (folder / "credits.json").read_text(encoding="utf-8")     # a read writes nothing
    record["images"][0]["source_url"] = tracked                # a writer that kept the old value
    save_credits(folder, record)
    assert "utm_" not in (folder / "credits.json").read_text(encoding="utf-8")


# ------------------------------------------------------------------ the empty queue says why
def test_with_everything_parked_or_checking_the_selector_status_and_notice_say_so(db, gate):
    """Review round 1, S2: a timed-out run of a topic that is no longer queued made the reason "Every topic left
    waits for a timed-out review" (4 such runs in the production sample), sending the operator to Reviews."""
    now = datetime.now(UTC).isoformat()
    with db._conn() as conn:
        conn.execute("INSERT INTO runs (run_id, topic_id, status, created_at, updated_at) VALUES "
                     "('run_t', '01_topic', 'timeout', ?, ?)", (now, now))
    for t, status in (("01_topic", NEEDS_PHOTOS), ("02_topic", NEEDS_PHOTOS), ("03_topic", CHECKING)):
        _set(db, t, status)
    with pytest.raises(QueueEmpty) as empty:
        db.ranked_topics()
    said = str(empty.value)
    assert said == ("Nothing is queued; 2 topic(s) need photos and 1 are being checked for them (Queue lists each "
                    "with its reason).")
    notices = []
    app.say_queue_empty(type("Bot", (), {"notify": lambda self, text, **kw: notices.append(text), "db": db})(),
                        {"status": "queue_empty", "detail": said})
    assert len(notices) == 1 and "No topic is ready to render" in notices[0]
    assert "2 topic(s) need photos and 1 are being checked" in notices[0] and "timed-out review" not in notices[0]
    handle = make_command_handler(db, lambda: None, lambda *a, **k: "", assets_dir=gate)
    status = handle("status", "")
    assert "0 queued · 2 need photos · 1 checking photos" in (status if isinstance(status, str) else status[0])
    card = handle("queue", "")
    assert "Nothing is queued: 2 need photos and 1 are being checked (below)." in card
    assert "The queue is empty. Add one" not in card
    _set(db, "01_topic", "queued")                             # a queued topic with a timed-out review still holds,
    with pytest.raises(QueueEmpty) as held:                    # and the parked ones are said with it
        db.ranked_topics()
    assert str(held.value) == ("Every topic left waits for a timed-out review: Resend or Reject it (Reviews). 1 more "
                               "topic(s) need photos and 1 are being checked for them (Queue).")
    notices.clear()
    app.say_queue_empty(type("Bot", (), {"notify": lambda self, text, **kw: notices.append(text), "db": db})(),
                        {"status": "queue_empty", "detail": str(held.value)})
    assert "timed-out review. Resend or Reject it. 1 more topic(s) need photos and 1 are being checked" in notices[0]


def test_queue_check_never_parks_a_set_nobody_screened_or_reviewed_and_undo_restores_it(tmp_path, gate, monkeypatch):
    """No answer yet is not "needs photos" (re-review, R4: a set the review never looked at was parked as "N not
    yet checked"): a queued topic short because its photos were never screened, or never reviewed, waits under
    Checking photos and is checked like an intake, in the same undo. The reply counts the three outcomes apart."""
    db = PipelineDatabase(db_path=tmp_path / "four.db", topic_bank_file=_bank(tmp_path, 4))
    for t in db.list_all_topics():
        _set(db, t["id"], "queued")
    monkeypatch.setattr(config, "PICTURE_VISION_CHECK", True)
    _pool(gate, "01_topic")                                    # ready for a render, never screened
    _flaw(_pool(gate, "02_topic"), [], {})                     # screened, clean
    folder = _pool(gate, "04_topic", reviewed=False)           # fetched, never reviewed
    record = credits.load_credits(folder)
    for image in record["images"]:
        del image["vision_review"]
    save_credits(folder, record)
    assert asset_pipeline.intake_state("04_topic")["unchecked"] == 9
    assert intake_gate.not_ready(db, gate) == ({"03_topic": asset_pipeline.NO_SEARCH_TERMS}, ["01_topic", "04_topic"])
    handle = make_command_handler(db, lambda: None, lambda *a, **k: "", assets_dir=gate)
    text, _ = handle("qcheck", "")
    assert "<b>Photo check</b> of 4 queued topics · 1 need photos · 2 checking photos · 1 stay queued" in text
    assert "2 wait under Checking photos: their photos have not all been looked at yet" in text
    assert "Topic 4" not in text and "not yet checked" not in text
    assert [_status(db, f"0{i}_topic") for i in (1, 2, 3, 4)] == [CHECKING, "queued", NEEDS_PHOTOS, CHECKING]
    assert set(db.photo_check_reasons()) == {"03_topic"}
    handle("undo", "")
    assert {_status(db, f"0{i}_topic") for i in (1, 2, 3, 4)} == {"queued"}
