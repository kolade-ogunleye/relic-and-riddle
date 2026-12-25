"""A held topic is never "Ready to render" (r5 small fixes, item 7; bot review W1, 2026-12-19).

Production's Queue said "🖼 No topic has its photos ready to render" while listing #20 Amber Room as "🟢 Ready to
render": db.ranked_topics leaves out a topic production will not pick now (its review timed out or is undecided, a
provider outage stopped its run, an editorial hold, or sensitive spacing), and the offer reads the ranking, but the
labels read only the photo set. Every hold the ranking uses is one reading now (db.topic_holds): Queue labels the
topic with its reason, and the offer line, the Dashboard's queue line and Pictures say the ready-but-held sets are
held, so a label and the offer line never contradict each other."""
import html
import json

import pytest
import test_r3_fixes_b as fixes_b

from src import control
from src import db as db_module
from src.db import OUTAGE_HOLD_PREFIX, RUN_OUTAGE_PREFIX

assets = fixes_b.assets
pytestmark = pytest.mark.usefixtures("proven_facts")   # rc92: a topic is ready with its pictures and its facts
HELD = "02_topic"   # conftest's bank: 01_topic is next by rank and has no photos; 02_topic's set is ready


def _timed_out(db):
    db.create_run("r_t", HELD)
    db.update_run("r_t", "timeout")


def _undecided(db):
    db.create_run("r_w", HELD)
    db.record_approval("r_w", HELD)
    db.update_run("r_w", "pending_approval")


def _outage(db):
    db.create_run("r_o", HELD)
    db.update_run("r_o", "failed")
    db.set_setting(OUTAGE_HOLD_PREFIX + HELD, "r_o")
    db.set_setting(RUN_OUTAGE_PREFIX + "r_o", "Gemini 503")


def _editorial(db, topic_id=HELD, **fields):
    with db._conn() as conn:
        row = conn.execute("SELECT editorial_json FROM topics WHERE id = ?", (topic_id,)).fetchone()
        conn.execute("UPDATE topics SET editorial_json = ? WHERE id = ?",
                     (json.dumps({**json.loads(row[0] or "{}"), **fields}), topic_id))


def _on_hold(db):
    _editorial(db, hold="Photo searches pending")


def _spacing(db):
    _editorial(db, sensitivity=["Human remains"])
    _editorial(db, "03_topic", sensitivity=["Warfare and deaths"])
    db.create_run("r_s", "03_topic")
    db.update_run("r_s", "published")   # another sensitive topic out today: no clear day for 02_topic


HOLDS = {"timed-out review": (_timed_out, "Held: its review closed undecided"),
         "undecided review": (_undecided, "Held: its review waits for your decision"),
         "outage": (_outage, "Waits for 🔁 Try again on its stopped run"),
         "editorial hold": (_on_hold, "On hold: Photo searches pending"),
         "sensitive spacing": (_spacing, "Held: sensitive topics need a clear audience-calendar day between them")}


def _queue_label(text, title):
    """The readiness label under the topic's own line in the Queue (never the offer line naming it)."""
    lines = text.split("\n")
    at = next(i for i, line in enumerate(lines) if line.strip().endswith(f". {title}") or f"</b> 2. {title}" in line)
    return lines[at + 1].strip().removeprefix("<i>").removeprefix("<b>")


@pytest.mark.parametrize("kind", sorted(HOLDS))
def test_a_held_topic_shows_its_hold_never_ready_to_render_and_the_offer_line_agrees(db, assets, kind):
    hold, words = HOLDS[kind]
    fixes_b._photo_set(assets / HELD, 12)                     # a ready set: "🟢 Ready to render" by its photos alone
    hold(db)
    assert HELD not in [t["id"] for t in db.ranked_topics()]  # production will not pick it

    q_text, q_buttons = fixes_b._queue(db, assets)
    label = _queue_label(q_text, "Topic 2")
    assert label.startswith(f"⏸ {words}") and "Ready to render" not in label
    assert not fixes_b._render_buttons(q_buttons)
    # the offer line never says "no topic has its photos ready" bare while one has, held: it says why there is none
    assert "No topic has its photos ready to render" not in q_text
    assert "1 with photos ready is held (Queue says why)" in q_text

    text, buttons = control.dashboard_text_and_buttons(db, assets_dir=assets)
    assert not fixes_b._render_buttons(buttons)
    assert "No topic has its photos ready to render" not in text and "1 with photos ready is held" in text
    assert "1 ready · 2 waiting (1 held: Queue says why)" in text

    pictures = control.picture_list(db, assets, "all")[0]
    assert "<b>2</b>. Topic 2 · ✅ 12 in use" in pictures and words in html.unescape(pictures)
    assert db.topic_holds()[HELD].startswith(words)           # the one reading the three screens share


@pytest.mark.parametrize("kind", ["sensitive spacing", "timed-out review"])
def test_the_photos_ready_counts_say_the_held_ones(db, assets, monkeypatch, kind):
    """The Dashboard's Needs-you line and the panel's "The queue is running empty" item count the ready topics: a held
    one is said, never read as one production can start."""
    from src import config, notice_conditions
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False, raising=False)
    fixes_b._photo_set(assets / HELD, 12)
    HOLDS[kind][0](db)
    text, _ = control.dashboard_text_and_buttons(db, assets_dir=assets)
    assert "📋 Only 1 topic is ready to be made (1 held: Queue says why)." in text
    (item,) = [i for i in notice_conditions._queue(db) if i["key"].endswith("low-queue")]
    assert item["body"].startswith("Only 1 topic is ready to be made (1 held: Queue says why). ")


def test_no_label_says_ready_to_render_beside_an_offer_line_that_none_is(db, assets):
    """The invariant itself, over every hold: whatever the Queue lists as "🟢 Ready to render" is offered."""
    fixes_b._photo_set(assets / HELD, 12)
    for hold, _words in HOLDS.values():
        hold(db)
        q_text, q_buttons = fixes_b._queue(db, assets)
        assert not ("Ready to render" in q_text and not fixes_b._render_buttons(q_buttons)), q_text


def test_an_unheld_ready_topic_keeps_its_label_and_its_offer(db, assets):
    fixes_b._photo_set(assets / HELD, 12)
    q_text, q_buttons = fixes_b._queue(db, assets)
    assert _queue_label(q_text, "Topic 2") .startswith("🟢 Ready to render") and fixes_b._render_buttons(q_buttons)
    assert "Held" not in control.picture_list(db, assets, "all")[0]


def test_a_held_topic_without_a_ready_set_says_both(db, assets):
    _timed_out(db)
    q_text, _ = fixes_b._queue(db, assets)
    label = _queue_label(q_text, "Topic 2")
    assert label.startswith("⏸ Held: its review closed undecided")
    assert label.endswith("⏳ Pictures not looked for yet</i>")
    assert "No topic has its photos ready to render" in q_text   # nothing is ready, held or not


def test_the_ranking_and_the_holds_are_one_reading(db):
    """ranked_topics leaves out exactly what topic_holds names (one source, db._topic_holds)."""
    for hold, _words in HOLDS.values():
        hold(db)
    ranked = {t["id"] for t in db.ranked_topics()}
    candidates = {t["id"] for t in db.list_all_topics() if t["status"] == "queued"}
    assert set(db.topic_holds()) == candidates - ranked
    assert db_module.HOLD_WORDS   # the words a screen shows, by kind
