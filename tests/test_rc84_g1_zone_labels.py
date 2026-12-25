"""rc84 Group 1, item 1: every clock time the operator reads says its zone (ruling 2026-12-19: "ABT").

Status listed its runs as "Recent runs … · 19 Dec 12:01" with no zone, beside "Next run … ABT"; the run label is
the one every screen uses for a run, so it carries the label. The other unlabelled times on the screens (the
reviewer's inventory R8): a deadline said in a sentence, Later's "until …", an item's earlier occurrences,
🗒️ Notices, 🛡 Activity and the audience screen's measured times. The <tg-time> stamps Telegram draws in the
device's zone stay as they are (an earlier ruling, tests/test_r3_zone_label.py), and so does a deadline on a pin or
list line ("closes 07:09"): the 12-19 phone layout has no room for its label (it cut the subject's words)."""
from __future__ import annotations

import re
import time
from pathlib import Path

import pytest

from src import config

CREATED = "2026-12-19T18:01:00+00:00"   # 12:01 Alberta Time


@pytest.fixture(autouse=True)
def alberta(monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    monkeypatch.setattr(config, "TIMEZONE_LABEL", "", raising=False)


def _run(db, run_id="run_z", created=CREATED, updated=None):
    tid = db.list_all_topics()[0]["id"]
    db.create_run(run_id, tid)
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at=?, updated_at=?, status='failed' WHERE run_id=?",
                     (created, updated or created, run_id))
    return run_id


def test_a_run_label_says_its_zone(db):
    assert db.run_label(_run(db)).endswith(" · 19 Dec 12:01 ABT")


def test_status_recent_runs_say_their_zone(db):
    from src.control import status_text
    _run(db)
    text = status_text(db, None)
    recent = text.split("<b>Recent runs</b>", 1)[1].split("\n\n", 1)[0]
    assert "19 Dec 12:01 ABT" in recent, recent
    assert not re.search(r"\d\d:\d\d(?! ABT)", recent), recent


def test_a_remade_run_says_one_zone_at_the_end(db):
    from src.control import finish_label
    run_id = _run(db, updated="2026-12-21T15:58:00+00:00")
    label = finish_label(db, db.get_run(run_id))
    assert label.endswith(" · 19 Dec 12:01 → 21 Dec 09:58 ABT"), label


def test_a_deadline_in_a_sentence_and_later_say_their_zone():
    from src import notifications as notes
    now = time.time()
    assert re.fullmatch(r"\d\d:\d\d (ABT|MST|MDT)", notes.due_text(now + 3600, now, short=True, zone=True))
    assert re.fullmatch(r"[A-Z][a-z]{2} \d\d:\d\d (ABT|MST|MDT)",
                        notes.due_text(now + 3 * 86400, now, short=True, zone=True))
    assert re.fullmatch(r"closes \d\d:\d\d", notes.due_text(now + 3600, now))   # a line's: the phone budget
    later = {"later": [{"id": 7, "parked_until": now + 7200, "title": "Backups need attention", "emoji": "⚠️",
                        "section": "needs", "subject": "", "count": 1}]}
    text, _ = notes._later_page(later, now)
    assert re.search(r"until [A-Z][a-z]{2} \d\d:\d\d (ABT|MST|MDT) or a change", text), text


def test_an_items_earlier_occurrences_say_their_zone():
    from src import notifications as notes
    now = time.time()
    text = notes.members_text({"members": [{"at": now - 600, "subject": "Hal", "body": "x"}]}, now)
    assert re.search(r"\d\d:\d\d (ABT|MST|MDT) · Hal", text), text


def test_activity_and_notices_say_their_zone(db):
    from src import notifications as notes
    from src.control import make_command_handler, notices_screen
    db.record_audit_event("1", "op", action="callback", payload="cdash")
    reply = make_command_handler(db, lambda: None, lambda: "")("audit", "")
    text = reply[0] if isinstance(reply, tuple) else reply
    assert re.search(r"\d\d [A-Z][a-z]{2} \d\d:\d\d:\d\d (ABT|MST|MDT)", text), text
    notes.post(db, "info", "fixture", "A fixture notice", "body", emoji="🧪")
    text, _ = notices_screen(db)   # rc92: the day over its lines, each with its time; a line opened says both
    assert re.search(r"[A-Z][a-z]{2} \d\d [A-Z][a-z]{2}</b>\n1\. \d\d:\d\d (ABT|MST|MDT) 🧪", text), text
    text, _ = notices_screen(db, f"i{notes.recent(db)[0]['id']}")
    assert re.search(r"[A-Z][a-z]{2} \d\d [A-Z][a-z]{2} \d\d:\d\d (ABT|MST|MDT) · ", text), text


# A line that says its zone's label once: the review card's compact slot line (rc83, r5 review F1) labels the slot
# and leaves the close beside it bare ("🗓 Slot: Sat 18:00 ABT · closes Sun 01:30"), as finish_label's "made → done"
# carries one label at the end. Its close is labelled when there is no slot to carry it.
# rc92: the approved card's Undo time gets its label from the caller (review_panel._undo_ends: `zone`).
LABEL_ONCE_PER_LINE = ('"%a %H:%M" if slot_said else "%a %H:%M %Z"',
                       '("%H:%M" if today else "%a %H:%M") + zone')


def test_no_operator_clock_time_is_formatted_without_its_zone():
    """Source guard for the class: every show()/show_time() format with a clock time has "%Z", but for the
    <tg-time> fallbacks (Telegram draws those in the device's zone) and a line that says the label once."""
    root = Path(__file__).resolve().parent.parent
    bare = []
    for path in [root / "main.py", *sorted((root / "src").glob("*.py"))]:
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "tg-time" in line or "fallback" in line or any(s in line for s in LABEL_ONCE_PER_LINE):
                continue
            for call in re.finditer(r"\b(?:show|show_time|show_labelled)\((.*)", line):
                fmts = re.findall(r"""["']([^"']*%H[^"']*)["']""", call.group(1))
                if any("%Z" not in f for f in fmts) and "show_labelled" not in call.group(0):
                    bare.append(f"{path.name}:{n}")
    assert not bare, bare


def test_the_compact_slot_line_says_its_zone_once():
    """rc83's compact slot line (r5 review F1) already says the zone, once, on the slot: rc84 item 1 adds no second
    label to its close; with no slot to carry it, the close says it."""
    from datetime import UTC, datetime, timedelta

    from src.telegram_bot import _compact_schedule_line
    slot = datetime.now(UTC) + timedelta(days=1)
    closes = slot - timedelta(hours=2)
    zone = r"(?:ABT|MST|MDT)"
    both = _compact_schedule_line({"posting": "live"}, slot, closes)
    assert len(re.findall(zone, both)) == 1, both
    assert re.search(r"Slot:</b> [A-Z][a-z]{2} \d\d:\d\d " + zone + r" · <b>closes</b> [A-Z][a-z]{2} \d\d:\d\d\n$",
                     both), both
    held = _compact_schedule_line({"posting": "live", "scheduling_hold": "the Reel before it"}, slot, closes)
    assert re.search(r"closes</b> [A-Z][a-z]{2} \d\d:\d\d " + zone + r"\n$", held), held
