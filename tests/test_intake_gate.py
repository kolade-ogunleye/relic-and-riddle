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


@pytest.fixture
def gate(monkeypatch, tmp_path):
    """The check on, the photo sets in this test's own folder, and any search of a source refused."""
    monkeypatch.setattr(config, "INTAKE_PHOTO_CHECK", True)
    assets = tmp_path / "assets"
    assets.mkdir()
    monkeypatch.setattr(asset_pipeline, "ASSETS_DIR", assets)

    def refused(*a, **k):
        raise AssertionError("a photo search was started")
    monkeypatch.setattr(asset_pipeline, "_fetch", refused)
    monkeypatch.setattr(asset_pipeline, "ensure_pool", refused)
    monkeypatch.setattr(intake_gate, "_retry_at", {})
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
GATE, PASSES_ON, SETTLES, NOT_A_TOPIC = "gate", "passes on", "settles", "not a topic status"
# Every place outside a comparison where the code holds the value "queued", writes it in SQL, or asks the gate.
#   GATE: writes db.entry_status() (the gate decides what the topic becomes)
#   PASSES_ON: hands "queued" to db.record_topic_status, which writes entry_status() for it
#   SETTLES: the gate's own two exits to "queued" (the photo check's pass; the undo of the operator's own check)
#   NOT_A_TOPIC: a job's, a backup's or a proposal's state, a record's key, the column's default no insert relies on
WRITERS = {
    "main.py::PipelineCoordinator._after_approval": PASSES_ON,
    "main.py::PipelineCoordinator._publish_run_locked": PASSES_ON,
    "main.py::PipelineCoordinator._request_approval.act": PASSES_ON,
    "main.py::PipelineCoordinator._topic_after_failure": PASSES_ON,
    "main.py::PipelineCoordinator.cancel_post": PASSES_ON,
    "main.py::PipelineCoordinator.post_now": PASSES_ON,
    "main.py::PipelineCoordinator.promote_run": PASSES_ON,
    "main.py::PipelineCoordinator.publish_run": PASSES_ON,
    "main.py::PipelineCoordinator.resume_run": PASSES_ON,
    "main.py::PipelineCoordinator.run_cycle": PASSES_ON,
    "main.py::reconcile_interrupted_runs": PASSES_ON,
    "src/telegram_bot.py::TelegramApprovalBot._mark_interrupted": PASSES_ON,
    "scripts/archive_validation_runs.py::archive_runs": GATE,
    "scripts/production_reset.py::apply_db": GATE,
    "src/db.py::PipelineDatabase._move_choice": GATE,
    "src/db.py::PipelineDatabase._seed_topics_from_json": GATE,
    "src/db.py::PipelineDatabase.bump_topic": GATE,
    "src/db.py::PipelineDatabase.mark_review_stale": GATE,
    "src/db.py::PipelineDatabase.record_topic_status": GATE,
    "src/db.py::PipelineDatabase.repair_simulated_publications": GATE,
    "src/db.py::PipelineDatabase.requeue_topic": GATE,
    "src/db.py::PipelineDatabase.undo_queue_archive": GATE + " + " + SETTLES,
    "src/worker_deadline.py::requeue_topic": GATE,
    "src/db.py::PipelineDatabase.settle_ready": GATE,   # asks whether the check is on; writes nothing itself
    "src/db.py::PipelineDatabase.settle_photo_check": SETTLES,
    "src/db.py::entry_status": GATE,
    "src/db.py::PipelineDatabase._init_db": NOT_A_TOPIC,
    "main.py::main.drain_manual_queue": NOT_A_TOPIC,
    "src/backup.py::backup_run": NOT_A_TOPIC,
    "src/improve.py::<module>": NOT_A_TOPIC,
    "src/improve.py::adopt": NOT_A_TOPIC,
    "src/operator_jobs.py::Jobs.submit": NOT_A_TOPIC,
    "src/probe.py::evidence": NOT_A_TOPIC,
}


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


def _holders_of_queued() -> set[str]:
    found = set()
    for path in SOURCES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parent = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            called = getattr(node.func, "id", getattr(node.func, "attr", "")) if isinstance(node, ast.Call) else ""
            if called == "entry_status":
                found.add(_where(path, parent, node))
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            if node.value == "queued":
                if not _compared(parent, node):
                    found.add(_where(path, parent, node))
            elif (SQL_QUEUED.search(re.split(r"\bWHERE\b", node.value, flags=re.IGNORECASE)[0])
                  and not isinstance(parent.get(node), ast.Expr)):   # a docstring is not a statement
                found.add(_where(path, parent, node))
    return found


def test_every_writer_of_queued_is_listed_and_goes_through_the_gate():
    found = _holders_of_queued()
    new = sorted(found - set(WRITERS))
    assert not new, (f"{new} hold the value 'queued' outside a comparison. A way into the queue writes "
                     "db.entry_status() (or calls db.record_topic_status), never 'queued': add it to WRITERS with "
                     "what it is once it does.")
    assert not sorted(set(WRITERS) - found), "WRITERS names code that is gone; take it out"
    assert sorted(k for k, v in WRITERS.items() if SETTLES in v) == [
        "src/db.py::PipelineDatabase.settle_photo_check", "src/db.py::PipelineDatabase.undo_queue_archive"]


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


def test_the_gate_is_on_by_default_and_off_only_for_the_test_session(monkeypatch):
    assert entry_status() == "queued"                      # this session (tests/conftest.py)
    source = (ROOT / "src" / "config.py").read_text(encoding="utf-8")
    assert 'os.getenv("INTAKE_PHOTO_CHECK", "true")' in source
    monkeypatch.setattr(config, "INTAKE_PHOTO_CHECK", True)
    assert entry_status() == CHECKING


def test_a_new_bank_topic_waits_for_its_check_and_is_not_in_the_queue(gate, tmp_path):
    db = PipelineDatabase(db_path=tmp_path / "t.db", topic_bank_file=_bank(tmp_path))
    assert {t["status"] for t in db.list_all_topics()} == {CHECKING}
    with pytest.raises(QueueEmpty, match="3 topic.s. need photos or are being checked"):
        db.ranked_topics()


WAYS_BACK = {
    "requeue": lambda db, t: db.requeue_topic(t),
    "bump": lambda db, t: db.bump_topic(t),
    "undo of a drop": lambda db, t: db.undo_queue_archive(),
    "record_topic_status": lambda db, t: db.record_topic_status(t, "queued"),
    "repair": lambda db, t: db.repair_simulated_publications(),
    "deadline": lambda db, t: worker_deadline.requeue_topic(db, {"topic_id": t, "run_id": "run_x"}),
    "stale review": lambda db, t: db.mark_review_stale("run_x"),
    "not posted, back to queue": lambda db, t: db.choose_not_posted("run_x", db.CHOICE_REQUEUED),
}


def _before(db, way, topic_id):
    """The state each way back starts from, set with the check off."""
    now = datetime.now(UTC).isoformat()
    if way == "undo of a drop":
        db.archive_topics([topic_id], "Drop of one")
        return
    start = {"requeue": "failed", "bump": "archived", "record_topic_status": "in_production", "repair": "published",
             "deadline": "in_production", "stale review": "in_production",
             "not posted, back to queue": "failed"}[way]
    with db._conn() as conn:
        conn.execute("UPDATE topics SET status = ?, last_run_id = 'run_x' WHERE id = ?", (start, topic_id))
        conn.execute("INSERT INTO runs (run_id, topic_id, status, created_at, updated_at) VALUES "
                     "('run_x', ?, ?, ?, ?)", (topic_id, "pending_approval" if way == "stale review" else "failed",
                                                now, now))
        conn.execute("INSERT INTO approvals (run_id, topic_id, decision, created_at) VALUES ('run_x', ?, 'pending', ?)",
                     (topic_id, now))
    if way == "not posted, back to queue":
        db.set_setting(db.NOT_POSTED_PREFIX + "run_x", db.CHOICE_OPEN)


@pytest.mark.parametrize("way", sorted(WAYS_BACK))
def test_each_way_back_into_the_queue_waits_for_the_check(way, db, gate, monkeypatch):
    monkeypatch.setattr(config, "INTAKE_PHOTO_CHECK", False)
    _before(db, way, "01_topic")
    monkeypatch.setattr(config, "INTAKE_PHOTO_CHECK", True)
    WAYS_BACK[way](db, "01_topic")
    assert _status(db, "01_topic") == CHECKING              # no photo set: it is not queued
    assert "01_topic" not in [t["id"] for t in db.ranked_topics()]


@pytest.mark.parametrize("way", sorted(WAYS_BACK))
def test_a_topic_back_with_a_ready_set_is_queued_at_once(way, db, gate, monkeypatch):
    """A topic a run gives back still has the photos that run used: "back in the queue" stays true, and no slot
    finds it missing. The read is local (the search is refused by the fixture)."""
    monkeypatch.setattr(config, "INTAKE_PHOTO_CHECK", False)
    _before(db, way, "01_topic")
    monkeypatch.setattr(config, "INTAKE_PHOTO_CHECK", True)
    _pool(gate, "01_topic")
    WAYS_BACK[way](db, "01_topic")
    assert _status(db, "01_topic") == "queued"


# ------------------------------------------------------------------ the check and its answers
def test_a_topic_that_passes_joins_the_queue_and_one_that_fails_is_parked_with_the_reason(db, gate, monkeypatch):
    for t in ("01_topic", "02_topic"):
        _set(db, t, CHECKING)
    asked = []
    _pool(gate, "01_topic")   # what the search and review left for it; nothing for the other
    monkeypatch.setattr(asset_pipeline, "_ensure_pool",
                        lambda topic, *a, **k: asked.append(topic["id"]) or topic["id"] == "01_topic")
    settled = intake_gate.check_waiting(db)
    assert asked == ["01_topic", "02_topic"]
    assert [(t["id"], bool(reason)) for t, reason in settled] == [("01_topic", False), ("02_topic", True)]
    assert _status(db, "01_topic") == "queued" and _status(db, "02_topic") == NEEDS_PHOTOS
    reason = db.photo_check_reasons()["02_topic"]
    assert reason == asset_pipeline.not_ready_reason("02_topic") and reason.startswith("no photos: no search terms")
    assert [t["id"] for t in db.ranked_topics()] == ["03_topic", "01_topic"] or \
        {t["id"] for t in db.ranked_topics()} == {"01_topic", "03_topic"}       # the parked one is never selected
    assert intake_gate.result_lines(settled) == ["Topic 1: joined the queue", f"Topic 2: needs photos ({reason})"]


@pytest.mark.parametrize("failure", [PoolBusy("held"), RuntimeError("the model did not answer")])
def test_a_check_that_could_not_be_made_parks_nothing_and_is_asked_again_later(failure, db, gate, monkeypatch):
    _set(db, "01_topic", CHECKING)
    calls = []

    def fails(topic, *a, **k):
        calls.append(topic["id"])
        raise failure
    monkeypatch.setattr(asset_pipeline, "_ensure_pool", fails)
    assert intake_gate.check_waiting(db) == [] and _status(db, "01_topic") == CHECKING
    assert intake_gate.check_waiting(db) == [] and calls == ["01_topic"]   # not asked again at once
    monkeypatch.setattr(intake_gate.time, "monotonic", lambda: 1e12)
    intake_gate.check_waiting(db)
    assert calls == ["01_topic", "01_topic"]


def test_a_set_the_operator_reviewed_is_never_searched_again(db, gate):
    """The existing rule (asset_pipeline._ensure_pool: a human decision stands) holds at intake: the fixture refuses
    any search, and the topic is parked on the set as the operator left it."""
    _pool(gate, "01_topic", usable=3, reviewed_by="operator")
    _set(db, "01_topic", CHECKING)
    settled = intake_gate.check_waiting(db)
    assert [(t["id"], r) for t, r in settled] == [("01_topic", db.photo_check_reasons()["01_topic"])]
    assert _status(db, "01_topic") == NEEDS_PHOTOS and "3 of 9 usable" in settled[0][1]


def test_a_parked_topic_is_checked_again_on_request_and_after_a_photo_is_added(db, gate, monkeypatch):
    _set(db, "01_topic", NEEDS_PHOTOS)
    db.set_setting("photo_check:01_topic", "no photos")
    assert db.recheck_photos("01_topic") and _status(db, "01_topic") == CHECKING
    assert "01_topic" not in db.photo_check_reasons()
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
    assert intake_gate.admit_ready(db) == ["02_topic"]
    assert _status(db, "01_topic") == CHECKING and _status(db, "02_topic") == "queued"


def test_a_run_with_nothing_else_to_make_asks_about_the_waiting_topics_as_selection_did(db, gate, monkeypatch):
    for t in ("01_topic", "02_topic", "03_topic"):
        _set(db, t, CHECKING)
    _pool(gate, "02_topic")
    monkeypatch.setattr(asset_pipeline, "ensure_pool", lambda topic, *a, **k: topic["id"] == "02_topic")
    assert intake_gate.admit_first_passing(db)["id"] == "02_topic"
    assert [_status(db, t) for t in ("01_topic", "02_topic", "03_topic")] == [CHECKING, "queued", CHECKING]
    source = inspect.getsource(app.PipelineCoordinator.run_cycle)
    assert source.index("intake_gate.admit_ready(self.db)") < source.index("self.db.ranked_topics()")
    assert "intake_gate.admit_first_passing(self.db)" in source


def test_the_background_job_says_the_outcome_and_holds_no_run_lock(db, gate, monkeypatch):
    _set(db, "01_topic", CHECKING)
    monkeypatch.setattr(asset_pipeline, "_ensure_pool", lambda topic, *a, **k: False)
    said = []
    app.check_waiting_photos(db, lambda text, **kw: said.append((text, kw)))
    assert len(said) == 1 and "Topic 1: needs photos (no photos: no search terms" in said[0][0]
    assert app.check_waiting_photos(db, lambda text, **kw: said.append(text)) == [] and len(said) == 1
    # module-level functions with no closure: the daemon's run_lock (a local of main()) is out of their reach
    for fn in (app.check_waiting_photos, app.start_photo_checks):
        assert fn.__closure__ is None and "run_lock" not in fn.__code__.co_names
    stop = threading.Event()
    stop.set()
    thread = app.start_photo_checks(db, lambda text, **kw: None, stop)
    thread.join(5)
    assert thread.name == "intake-photo-check" and thread.daemon and not thread.is_alive()


# ------------------------------------------------------------------ flawed photos do not make a set "enough"
def _flaw(folder, names, verdict):
    """The run's own screen record beside the photos (beat_images.TEXT_SCREEN_FILE), as a render leaves it."""
    from src import beat_images
    record = {credits.sha256_file(folder / n): {"screen": beat_images.TEXT_SCREEN_VERSION,
                                                "answer_check": beat_images.ANSWER_CHECK, "edge": "none", "box": [],
                                                "text": False, "reason": "", **verdict} for n in names}
    (folder / beat_images.TEXT_SCREEN_FILE).write_text(json.dumps(record), encoding="utf-8")


def test_a_photo_kept_only_for_want_of_others_does_not_count_at_intake(db, gate, monkeypatch):
    """Operator addition 2026-12-13 (development log 16:25: "burned-in text: ... kept, too few photos otherwise"):
    nine usable photos, two with text the screen could not crop away. The render's rule still calls the set ready
    (unchanged here); the intake decision counts seven clean photos and parks it, saying so."""
    need = config.MIN_SCENE_IMAGES
    folder = _pool(gate, "01_topic", usable=need)
    _flaw(folder, ["00_commons.jpg", "01_commons.jpg"], {"text": True, "reason": "a museum placard"})
    assert asset_pipeline.pool_ready("01_topic") is True                      # the render's rule, as before
    assert asset_pipeline.intake_ready("01_topic") is False
    said = f"{need - 2} clean photos of {need} needed: 2 of its {need} usable photos carry burned-in text"
    assert asset_pipeline.clean_shortfall("01_topic").startswith(said)
    _set(db, "01_topic", CHECKING)
    monkeypatch.setattr(asset_pipeline, "_ensure_pool", lambda topic, *a, **k: True)
    assert intake_gate.admit_ready(db) == []                                  # not on the way in...
    monkeypatch.setattr(asset_pipeline, "ensure_pool", lambda topic, *a, **k: True)
    assert intake_gate.admit_first_passing(db) is None                        # ...nor at a slot
    [(topic, reason)] = intake_gate.check_waiting(db)
    assert reason.startswith(said) and _status(db, "01_topic") == NEEDS_PHOTOS
    _set(db, "01_topic", "queued")
    assert intake_gate.not_ready(db, gate)["01_topic"].startswith(said)       # and `/queue check` parks it


def test_a_set_with_enough_clean_photos_passes_whatever_its_flawed_ones(db, gate):
    need = config.MIN_SCENE_IMAGES
    folder = _pool(gate, "01_topic", usable=need + 2)
    _flaw(folder, ["00_commons.jpg", "01_commons.jpg"], {"text": True, "reason": "a caption strip"})
    assert asset_pipeline.clean_shortfall("01_topic") == "" and asset_pipeline.intake_ready("01_topic")
    (folder / ".picture_text.json").unlink()
    assert asset_pipeline.clean_shortfall("01_topic") == ""    # never screened: not known to be flawed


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
    assert "2 of 3 queued topics set aside under Needs photos, 1 stay queued" in text
    assert "Topic 2: approved, but short for a video" in text and "Topic 3: no photos: no search terms" in text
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


# ------------------------------------------------------------------ readiness and the render: one rights rule
def test_readiness_does_not_count_a_photo_whose_licence_the_ledger_refuses_as_unchecked():
    photos = [{"file": f"{i}.jpg", "title": f"File:P{i}.jpg", "license": "CC BY-SA 4.0", "artist": "A",
               "license_url": "https://creativecommons.org/licenses/by-sa/4.0/", "provider": "openverse",
               "source_url": f"https://commons.wikimedia.org/wiki/File:P{i}.jpg", "source_sha256": f"h{i}",
               "vision_review": dict(OK)} for i in range(config.MIN_SCENE_IMAGES)]
    assert all(credits.licence_unchecked(p) and not credits.rights_evidence_ok(p) for p in photos)   # the ledger
    assert {image_review.tier(p) for p in photos} == {"weak"}                                        # readiness
    assert image_review.readiness(photos)["ready"] is False and image_review.usable_photos(photos) == []
    checked = [{**p, "license_verified_at": "2026-12-13T10:00:00+00:00"} for p in photos]
    assert {image_review.tier(p) for p in checked} == {"topic"} and image_review.readiness(checked)["ready"]
    # one definition: both sides call it
    assert "licence_unchecked(rec)" in inspect.getsource(credits.rights_evidence_ok)
    assert "licence_unchecked(img)" in inspect.getsource(image_review.tier)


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
