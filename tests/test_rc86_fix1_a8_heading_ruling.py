"""rc86 bot fixes 1, fix round 1, A8 (lander's ruling): what gives way in the open item's heading.

A8 named the weekday of a deadline that is not today and, where it fitted, the zone's label. The label was tried
before the run number, and the weekday's four units were taken from the subject: in the common case (one review due
tomorrow) multi-word subjects cut to one word went from 4 to 17 of 48 with "(+2)" ("Roman Self-Healing" -> "Roman",
"Claw of Archimedes" -> "Claw"). The ruling: the zone's label leaves the heading (the body keeps the full time with
its zone); past 50 units the run number goes first, then subject words from the end; a subject of two or more words
is never cut to one word while the run number or the "(+N)" count can still be dropped or shortened; the weekday
stays for any deadline that is not today.

Measured as the review measured it (its fork-a8 method): the topic bank's subjects and the panel fixtures', three
kinds of timed item, two run keys, six deadlines, with and without "(+2)"."""
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from src import notifications as n
from src.db import short_title
from src.local_time import label, local
from src.posting_view import SPACING
from tests import panel_phone_data as ppd

ROOT = Path(__file__).resolve().parents[1]


def _at(day: int, hour: int, minute: int = 0) -> float:
    base = local(datetime(2026, 12, 20, 12, 0).timestamp())
    return (base + timedelta(days=day)).replace(hour=hour, minute=minute, second=0, microsecond=0).timestamp()


NOW = _at(0, 15, 56)
ZONE = label(local(NOW))
DUE = {"today 23:40": _at(0, 23, 40), "tomorrow 15:29": _at(1, 15, 29), "tomorrow 00:00": _at(1, 0, 0),
       "in 3 days 19:00": _at(3, 19, 0), "yesterday 15:29 (closed)": _at(-1, 15, 29), "in 7 days 15:29": _at(7, 15, 29)}
KINDS = {"review": ("🎬", "Review waiting"), "no slot": ("⏳", "Carousel without a slot"),
         "spacing": ("⏳", f"Carousel waiting: {SPACING}")}


def _subjects() -> list[tuple[str, str]]:
    bank = json.loads((ROOT / "data" / "topics" / "topic_bank.json").read_text(encoding="utf-8"))["topics"]
    subjects = [(short_title(t["title"]), (t.get("location") or {}).get("name") or "") for t in bank]
    have = {s for s, _ in subjects}
    return subjects + [(s, "") for s in sorted({row[3] for row in list(ppd.NEEDS) + list(ppd.INFO) if row[3]})
                       if s not in have]


def _head(subject, place, kind, run, due, more) -> str:
    emoji, title = KINDS[kind]
    item = {"id": 1, "emoji": emoji, "title": title, "subject": subject, "place": place, "run_id": "run_x",
            "due_at": due, "section": n.NEEDS, "dedupe_key": "k", "body": "", "actions": []}
    return n.plain(n.open_heading(item, lambda r: run, NOW, more))


def _shown(head: str) -> str:
    """The subject as the compact heading shows it (after the emoji, before the first " · ")."""
    return re.sub(r"^\S+ ", "", head).split(" · ")[0]


def _one_word(subject: str, head: str) -> bool:
    return len(subject.split()) > 1 and len(_shown(head).split()) == 1


@pytest.fixture(scope="module")
def grid():
    rows = [{"subject": s, "kind": k, "run": run, "due": name, "more": more, "head": _head(s, place, k, run, due, more),
             "weekday": local(due).strftime("%a")}
            for s, place in _subjects() for k in KINDS for run in ("86", "127") for name, due in DUE.items()
            for more in (0, 2)]
    assert len({r["subject"] for r in rows}) >= 48                     # the review's 48 real subjects, or more since
    return rows


@pytest.mark.parametrize("more", [0, 2], ids=["alone", "with (+2)"])
def test_the_common_case_one_review_due_tomorrow(grid, more):
    """The acceptance: multi-word subjects cut to one word <= 4 of 48 (the tip: 4, and 17 with "(+2)"), 0 headings
    over 50, the weekday in every heading."""
    rows = [r for r in grid if (r["kind"], r["run"], r["due"], r["more"]) == ("review", "86", "tomorrow 15:29", more)]
    one = sorted(r["subject"] for r in rows if _one_word(r["subject"], r["head"]))
    assert len(one) <= 4, one
    assert [r["head"] for r in rows if n.tg_len(r["head"]) > n.HEADING_ROOM] == []
    assert [r["head"] for r in rows if f" closes {r['weekday']} 15:29" not in r["head"]] == []
    assert [r["head"] for r in rows if ZONE in r["head"].split("closes")[-1]] == []


def test_no_heading_is_over_its_room_and_the_day_is_named_exactly_when_it_is_not_today(grid):
    assert [r["head"] for r in grid if n.tg_len(r["head"]) > n.HEADING_ROOM] == []
    later = [r for r in grid if not r["due"].startswith("today")]
    assert [r["head"] for r in later if f" {r['weekday']} " not in r["head"]] == []
    assert [r["head"] for r in grid if r["due"].startswith("today") and f" {r['weekday']} " in r["head"]] == []
    assert [r["head"] for r in grid if re.search(rf"\d\d:\d\d {re.escape(ZONE)}", r["head"])] == []   # no zone label


def test_a_subject_goes_to_one_word_only_when_nothing_else_can_give_way(grid):
    """Every heading whose multi-word subject is down to one word: it names no run, and its second word would not
    fit even with the run and the "(+N)" count both gone."""
    cut = [r for r in grid if _one_word(r["subject"], r["head"])]
    assert cut, "the grid has such subjects (4th-Century Lycurgus Cup, Antikythera Mechanism)"
    for r in cut:
        assert "· run " not in r["head"], r["head"]
        emoji, _title = KINDS[r["kind"]]
        words, two = r["subject"].split(), []
        for word in words:   # its first two content words (a cut never ends on "of" or "the")
            two.append(word)
            if sum(w.lower() not in n._DANGLING for w in two) == 2:
                break
        two = " ".join(two)
        rest = r["head"].split(" · ", 1)[1]
        bare = re.sub(r" \(?\+\d+\)?$", "", rest)                      # the kind and the deadline, no count
        assert n.tg_len(f"{emoji} {two} · {bare}") > n.HEADING_ROOM, (r["head"], two)


@pytest.mark.parametrize("subject, more, head", [
    # the run number goes first: the subject keeps every word
    ("Red Snake", 0, "🎬 Red Snake · review · run 86 · closes {d} 15:29"),
    ("Red Snake", 2, "🎬 Red Snake · review · closes {d} 15:29 (+2)"),
    # then subject words from the end, never to one word while the count can give way: shortened, then left out
    ("Hypogeum of Hal Saflieni", 2, "🎬 Hypogeum of Hal · review · closes {d} 15:29 +2"),
    ("Underground City of Derinkuyu", 2, "🎬 Underground City · review · closes {d} 15:29 +2"),
    ("Roman Self-Healing Concrete", 2, "🎬 Roman Self-Healing · review · closes {d} 15:29"),
    ("Claw of Archimedes", 2, "🎬 Claw of Archimedes · review · closes {d} 15:29"),
    ("Operation Acoustic Kitty", 2, "🎬 Operation Acoustic · review · closes {d} 15:29"),
    # one word only when its second cannot fit whatever goes; the count is then whole again
    ("Antikythera Mechanism", 2, "🎬 Antikythera · review · closes {d} 15:29 (+2)"),
])
def test_what_gives_way_in_order(subject, more, head):
    due = DUE["tomorrow 15:29"]
    got = _head(subject, "", "review", "86", due, more)
    assert got == head.format(d=local(due).strftime("%a")) and n.tg_len(got) <= n.HEADING_ROOM


def test_the_review_s_worst_cases_keep_two_words_with_the_count(grid):
    """The review's list (tip, with "(+2)"): "Roman", "Claw", "Hypogeum", "Operation", "Zhang Heng's"."""
    worst = {"Roman Self-Healing Concrete": "Roman Self-Healing", "Claw of Archimedes": "Claw of Archimedes",
             "Hypogeum of Hal Saflieni": "Hypogeum of Hal", "Operation Acoustic Kitty": "Operation Acoustic",
             "Zhang Heng's Earthquake Detector": "Zhang Heng's"}
    rows = {r["subject"]: r["head"] for r in grid
            if (r["kind"], r["run"], r["due"], r["more"]) == ("review", "86", "tomorrow 15:29", 2)}
    present = {s: kept for s, kept in worst.items() if s in rows}
    assert len(present) >= 4                                          # the bank still holds the review's subjects
    assert {s: _shown(rows[s]) for s in present} == present


def test_the_body_still_says_the_full_time_with_its_zone():
    due = DUE["tomorrow 15:29"]
    assert n.due_text(due, NOW, zone=True, day=True).endswith(f"15:29 {ZONE}")
