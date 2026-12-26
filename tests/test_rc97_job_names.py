"""rc97 (phone, 26 December 2026): "⏳ Fetching images", and no word of which topic; ten such lines in Jobs. A job names
its topic, its run, its track or the words typed, everywhere it is named (src/job_names.py)."""
import html
import json
import re
from datetime import UTC, datetime, timedelta

import pytest

from src import job_names, telegram_bot, telegram_images
from src.operator_jobs import Jobs, NotNow
from src.telegram_images import topic_ref
from tests.test_rc92_replies import _navigator as _page
from tests.test_rc92_replies import rig as rig
from tests.test_rc97_typed import _buttons, _tap
from tests.test_ui01e_review_panel import clean_chat as clean_chat


def _navigator(rig):
    mid, text = _page(rig)
    return mid, html.unescape(text)


TITLE = "Nefertiti's Bust: The Unfinished Eye"


@pytest.fixture
def named(rig, monkeypatch):
    """Topic 2 of the queue is Nefertiti's bust."""
    topic = rig.db.list_all_topics()[1]
    real = type(rig.db).list_all_topics
    monkeypatch.setattr(type(rig.db), "list_all_topics", lambda self: [
        {**t, "title": TITLE} if t["id"] == topic["id"] else t for t in real(self)])
    rig.ref = topic_ref(topic["id"])
    rig.topic = topic["id"]
    return rig


# ------------------------------------------------------------------ every kind has its rule
def _kinds():
    """The kinds of job the program starts: the titles' table, the slow commands, the taps that become jobs, and the
    resources written in the code."""
    from pathlib import Path
    root = Path(telegram_bot.__file__).parents[1]
    code = "".join(p.read_text(encoding="utf-8") for p in [*(root / "src").glob("*.py"), root / "main.py"])
    taps = re.search(r"if action in (\{'ccar', 'fetchimages'[^}]*\})", code)
    written = set(re.findall(r"resource=f\"([a-z][\w.-]*):", code))
    return (set(telegram_bot.JOB_TITLES) | telegram_bot.SLOW_COMMANDS | set(re.findall(r"'([^']+)'", taps[1]))
            | written | {"topic-research"})


def test_every_kind_of_job_says_whom_it_is_about_or_that_it_is_about_nobody():
    assert len(_kinds()) > 25 and _kinds() - set(job_names.KINDS) == set()


@pytest.mark.parametrize("kind", sorted(job_names.KINDS))
def test_the_subject_of_each_kind(named, kind):
    rule = job_names.KINDS[kind]
    ref = {job_names.TOPIC: named.ref, job_names.RUN: named.key, job_names.WORDS: "The Lost Labyrinth"}.get(rule, "x")
    whole, short = job_names.subject(named.db, f"{kind}:{ref}")
    assert (whole, short) == {
        job_names.TOPIC: (f"{TITLE} · #2", "Nefertiti's Bust"),
        job_names.RUN: (f"{named.db.run_name('r1')} · run #{named.key}", named.db.run_name("r1")),
        job_names.WORDS: ("“The Lost Labyrinth”", "The Lost Labyrinth")}.get(rule, ("", ""))
    assert job_names.subject(named.db, kind) == ("", "") == job_names.subject(named.db, f"{kind}:")


def test_a_track_and_a_post_are_named(named, monkeypatch):
    from src import music
    track = {"title": "Slow Dawn", "file": "a.mp3", "review_key": "abc"}
    monkeypatch.setattr(music, "load_library", lambda available_only=True: [track])
    assert job_names.subject(named.db, "mkeep:abc.d1")[0] == "Slow Dawn"
    with named.db._conn() as conn:
        columns = [r[1] for r in conn.execute("PRAGMA table_info(scheduled_posts)")]
        row = {"run_id": "r1", "kind": "fb_text", "due_at": "2026-12-26T21:15:00+00:00", "status": "draft",
               "created_at": "2026-12-26T00:00:00+00:00", "updated_at": "2026-12-26T00:00:00+00:00"}
        row = {k: v for k, v in row.items() if k in columns}
        post = conn.execute(f"INSERT INTO scheduled_posts ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                            tuple(row.values())).lastrowid
    whole = job_names.subject(named.db, f"fbtextset:{post}@2 my new words")[0]
    assert whole.startswith(f"{named.db.run_name('r1')} · Facebook · ") and "my new words" not in whole


@pytest.mark.parametrize("resource", ["fetchimages:nobody_knows_this", "fetchimages:~0123456789abcdef0123",
                                      "ccar:99999", "ccov:run_20261226_x", "mkeep:ffff", "fbtextset:9999@1 x",
                                      "unheard:of"])
def test_what_names_nothing_shows_no_id(named, resource):
    assert job_names.subject(named.db, resource) == ("", "")


# ------------------------------------------------------------------ everywhere the job is named
class _Later:
    _max_workers = 2

    def __init__(self):
        self.runs = []

    def submit(self, run, *a):
        self.runs.append(run)


def test_running_waiting_the_list_and_the_cancel_question(named, monkeypatch):
    seen, later = [], _Later()
    monkeypatch.setattr(named.bot, "_background", lambda: later)
    monkeypatch.setattr(telegram_images, "fetch_images", lambda db, a, ref: (named.topic, 3, None))
    real = named.bot.update_navigation_target
    monkeypatch.setattr(named.bot, "update_navigation_target", lambda to, text, *a, **k: (
        seen.append(html.unescape(text)) or real(to, text, *a, **k)))
    named.say("/photos 1 fetch")
    named.say("/photos 3 fetch")
    named.say("/photos 2 fetch")
    assert "Waits behind 2 jobs." in _navigator(named)[1] and f"{TITLE} · #2" in _navigator(named)[1]
    named.say("/jobs")
    text = _navigator(named)[1]
    assert "Fetching images · Nefertiti's Bust · waiting behind 2 jobs" in text
    cancel = [t for t in _buttons(named) if t.startswith("✖")]
    assert "✖ Cancel · Nefertiti's Bust" in cancel and all(len(t) <= 28 for t in cancel)
    key = next(k for k, (j, _) in named.bot.jobs.active.items() if j.get("short") == "Nefertiti's Bust")
    question = html.unescape(named.bot.job_cancel_question(key, named.bot.jobs.stakes(key))[0])
    assert f"Fetching images\n{TITLE} · #2" in question
    assert "It stops after the step it is on; what was found is kept." in question
    assert html.unescape(named.bot.job_tap_note({"cancelled": True}, key)) == (
        "⏹ Cancellation requested. Fetching images · Nefertiti's Bust stops after the step it is on.\n\n")
    with pytest.raises(NotNow, match="Fetching images for Nefertiti's Bust is already running"):
        named.bot.jobs.submit(later, "Fetching images", None, None, resource=f"fetchimages:{named.ref}")
    for run in later.runs:
        run()
    assert re.search(rf"Fetching images</b>\n{re.escape(TITLE)} · #2\n\nStarted \d\d:\d\d \w+\. "
                     r"You can keep using the bot\.", "\n".join(seen)), seen
    named.say("/jobs")
    recent = _navigator(named)[1].partition("<b>Recent</b>")[2]
    assert recent.count("Fetching images · ") == 3 and "Fetching images · Nefertiti's Bust" in recent
    assert named.topic not in text + question + recent


def test_failed_refused_and_moved_on(named, monkeypatch):
    met = [NotNow("Commons is busy.")]

    def fetch(db, assets, ref):
        raise met[0]
    monkeypatch.setattr(telegram_images, "fetch_images", fetch)
    named.say("/photos 2 fetch")
    assert _navigator(named)[1].startswith(
        f"⚠️ <b>Fetching images</b>: failed.\n\n{TITLE} · #2\nCommons is busy.\nYou sent: <code>/photos 2 fetch</code>")
    assert _buttons(named)["Try again"] == f"fetchimages:{named.ref}"
    later = _Later()
    monkeypatch.setattr(named.bot, "_background", lambda: later)
    named.say("/photos 2 fetch")
    named.say("/queue")                                        # you went on
    later.runs[0]()
    from src import notifications as notes
    item = next(i for i in notes.open_items(named.db) if i["dedupe_key"].startswith("job:"))
    assert item["title"] == "Fetching images: not done" and item["subject"] == "Nefertiti's Bust"


def test_a_page_that_takes_a_moment_and_one_that_failed_name_their_run(named, monkeypatch):
    later = _Later()
    monkeypatch.setattr(named.bot, "_background", lambda: later)
    drawn = []
    monkeypatch.setattr(named.bot, "update_navigation_target", lambda to, text, *a, **k: drawn.append(text) or True)
    named.say(f"/covers {named.key}")
    later.runs[0]()
    assert drawn[0] == f"⏳ <b>Working…</b>\n{named.db.run_name('r1')} · run #{named.key}"
    assert named.bot._whom("ccov", named.key, ": ") == f": {named.db.run_name('r1')} · run #{named.key}"


def test_the_usual_time_is_said_from_three_records_on(named):
    began = datetime(2026, 12, 26, 12, tzinfo=UTC)

    def record(n, minutes, state="completed", kind="fetchimages"):
        named.db.set_setting(f"operator_job:t{n}", json.dumps({
            "id": f"t{n}", "title": "Fetching images", "resource": f"{kind}:x", "state": state,
            "running_at": began.isoformat(), "ended_at": (began + timedelta(minutes=minutes)).isoformat(),
            "updated_at": began.isoformat()}))
    record(1, 4)
    record(2, 60, "failed")
    record(3, 60, kind="filmfind")
    record(4, 5)
    assert job_names.usually(named.db, "fetchimages:y") == ""
    record(5, 40)
    assert job_names.usually(named.db, "fetchimages:y") == "Usually about 5 min."
    assert job_names.usually(named.db, "accounts") == ""


def test_a_record_of_a_topic_that_is_gone_keeps_the_name_it_had(named, monkeypatch):
    jobs = Jobs(named.db)
    later = _Later()
    job = jobs.submit(later, "Fetching images", None, lambda *a: None, resource=f"fetchimages:{named.ref}")
    monkeypatch.setattr(type(named.db), "list_all_topics", lambda self: [])
    assert jobs.named(job) == "Fetching images · Nefertiti's Bust"


def test_a_tapped_fetch_names_its_topic_at_once(named, monkeypatch):
    later = _Later()
    monkeypatch.setattr(named.bot, "_background", lambda: later)
    drawn = []
    real = named.bot.edit_message_any
    monkeypatch.setattr(named.bot, "edit_message_any", lambda mid, text, **k: (
        drawn.append(text) or real(mid, text, **k)))
    _tap(named, f"fetchimages:{named.ref}")
    assert html.unescape(drawn[0]) == f"⏳ <b>Fetching images</b>\n{TITLE} · #2"


def test_a_fetch_that_was_cut_short_says_what_the_set_has(named, monkeypatch, tmp_path):
    from src import commons, today, topic_intake

    def cut_short(*a, **k):
        raise commons.requests.RequestException("too busy")
    monkeypatch.setattr("scripts.fetch_commons_images.fetch_topic", cut_short)
    monkeypatch.setattr("scripts.fetch_commons_images.reconfirm_held", lambda *a: None)
    monkeypatch.setattr(telegram_images, "_image_queries", lambda: {named.topic: {"queries": ["x"], "keywords": ["x"]}})
    monkeypatch.setattr(commons, "search_rest_seconds", lambda *a: 600)
    monkeypatch.setattr(topic_intake, "pictures", lambda *a: topic_intake.Intake(topic_intake.SHORT, 7, 9, "x"))
    for night, more in ((None, False), (datetime.now(UTC), True)):
        monkeypatch.setattr(today, "due_time", lambda db, now, night=night: night)
        with pytest.raises(NotNow) as said:
            telegram_images.fetch_images(named.db, tmp_path / "assets", named.ref)
        words = str(said.value)
        assert "What was found is kept." in words and "It has 7 usable pictures, 9 are needed." in words
        assert ("The nights look for more by themselves." in words) == more


def test_a_job_about_nobody_keeps_its_title_on_its_cancel_button(named, monkeypatch):
    later = _Later()
    monkeypatch.setattr(named.bot, "_background", lambda: later)
    named.say("/accounts")
    named.say("/jobs")
    assert "✖ Cancel Checking accounts" in _buttons(named)
