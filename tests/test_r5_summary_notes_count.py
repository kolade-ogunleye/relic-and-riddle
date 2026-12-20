"""The review Summary's "Notes to check · N" always lists a note, or says where they are (r5, 2026-12-19).

The Summary lists the notes that fit whole (ReviewPanel._note_lines) and counts the rest ("…and N more: Checks lists
them all."). When no note fitted (an advisory note is never cut, and each was longer than the room), the block read
"Notes to check · 3" over "…and 3 more: Checks lists them all." and listed no note at all. Now the top note is shown,
cut at a word to the room, with the rest counted; where even that cannot fit, "3 notes: open Checks.", with no
"and ... more" under nothing."""
import re

import pytest

from src.review_panel import NOTE_FLOOR, ReviewPanel
from tests.test_tg_g10_delivery import a_review, deliver, make_bot, telegram_parse, wired
from tests.test_ui01e_review_panel import clean_chat as clean_chat  # noqa: F401 - the clean chat, as g10's tests

LONG = "a finding the operator has to read before approving, said at length " * 20   # ~1400 characters: never whole


def _counted(lines: list[str], total: int) -> None:
    """The lines list at least one note before any "…and N more", and the notes listed plus N make `total`."""
    listed = [ln for ln in lines if ln.startswith(("• ", "⛔ "))]
    more = [ln for ln in lines if ln.startswith("…and ")]
    if more:
        assert listed, f"an 'and N more' line with no note above it: {lines}"
        assert int(re.match(r"…and (\d+) more", more[0])[1]) == total - len(listed)
    elif not listed:
        assert lines == [f"{total} note{'s' if total != 1 else ''}: open Checks."]


@pytest.mark.parametrize("n", [1, 2, 3, 6])
@pytest.mark.parametrize("room", [120, 300, 600])
def test_notes_too_long_to_list_whole_still_show_the_top_one(n, room):
    notes = [f"Note {k}: {LONG}" for k in range(1, n + 1)]
    lines = ReviewPanel._note_lines(notes, [], [], room)
    _counted(lines, n)
    assert lines[0].startswith("• Note 1: ") and lines[0].endswith("…")   # the top note, cut at a word


@pytest.mark.parametrize("n", [1, 4])
def test_a_room_too_small_for_any_note_says_how_many_and_where(n):
    notes = [f"Note {k}: {LONG}" for k in range(1, n + 1)]
    lines = ReviewPanel._note_lines(notes, [], [], NOTE_FLOOR)
    assert lines == [f"{n} note{'s' if n != 1 else ''}: open Checks."]


@pytest.mark.parametrize("n", [2, 5])
def test_short_notes_are_listed_as_before(n):
    notes = [f"Note {k}: a short one" for k in range(1, n + 1)]
    lines = ReviewPanel._note_lines(notes, [], [], 600)
    assert lines == [f"• Note {k}: a short one" for k in range(1, n + 1)]


@pytest.mark.parametrize("count", [1, 3, 6])
def test_the_delivered_summary_lists_a_note_under_its_count(db, tmp_path, monkeypatch, count):
    bot, fake = make_bot(db, monkeypatch)
    wired(bot, fake, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "notes")
    keys = ("scene_plan_note", "topic_origin_note", "fact_sheet_note", "hook_signal_note", "payoff_note",
            "picture_lines_note")[:count]
    payload.update({k: f"{k.replace('_', ' ')}: {LONG}" for k in keys})
    db.update_run("notes", "pending_approval", script_payload=payload)
    mid = deliver(bot, db, root, payload, "notes")
    summary = telegram_parse(fake.messages[mid]["caption"])[0]
    total = int(re.search(r"Notes to check · (\d+)", summary)[1])
    block = summary[summary.index("Notes to check"):].splitlines()[1:]
    lines = [ln for ln in block if ln.startswith(("• ", "⛔ ", "…and ")) or ln.endswith(": open Checks.")]
    assert lines, summary
    _counted(lines, total)
