"""rc86 bot fixes 1, fix round 2, F4 (the ruling stands): a subject's words outrank the count on every heading.

The open item's heading was first tried whole in the room the "(+k)" count left. In that room `_heading` gave the
event alone, the whole form then fitted with the deadline and the count, and the subject went to zero words while the
count stayed: "⏳ Carousel without a slot · closes Tue 00:40 (+1)" where the same item with no count reads
"⏳ Antikythera · no slot · closes Tue 00:40" (the second review: 24 of the grid's 3,462 headings). An item with no
deadline lost its subject to the count the same way ("⛔ Blocked at the release gate (+2)"). The whole form is now
taken only while it names the subject; else the compact form, or a shorter count, keeps the subject's words.

Measured as the reviews measured it: fix round 1's grid (tests/test_rc86_fix1_a8_heading_ruling.py)."""
import pytest

from src import notifications as n
from src.local_time import local
from tests.test_rc86_fix1_a8_heading_ruling import DUE, KINDS, NOW, _head, _subjects

UNTIMED = [("🎬", "Review waiting"), ("⏳", "Carousel without a slot"), ("⛔", "Blocked at the release gate"),
           ("🔁", "Regeneration limit reached"), ("⚠️", "Run failed"), ("🖼", "Photo sets not ready"),
           ("❌", "Rejected, can be made again")]
COUNTS = (1, 2, 12)


def _names(head: str, subject: str, title: str) -> bool:
    """Whether a heading shows a word of the subject (one its event's title does not hold)."""
    return bool((set(subject.split()) - set(title.split())) & set(head.split()))


def _untimed(subject, place, emoji, title, run, more) -> str:
    item = {"id": 1, "emoji": emoji, "title": title, "subject": subject, "place": place, "run_id": "run_x",
            "section": n.NEEDS, "dedupe_key": "k", "body": "", "actions": []}
    return n.plain(n.open_heading(item, lambda r: run, NOW, more))


def test_a_timed_heading_never_loses_its_subject_to_the_count():
    """The grid's acceptance: 0 headings without a subject word where the same item without the count shows one
    (the tip: 24 of 3,462, and more with "(+1)" and "(+12)"); none over its room."""
    lost, over, seen = [], [], 0
    for subject, place in _subjects():
        for kind, (_, title) in KINDS.items():
            for run in ("86", "127"):
                for due in DUE.values():
                    alone = _head(subject, place, kind, run, due, 0)
                    for more in COUNTS:
                        head = _head(subject, place, kind, run, due, more)
                        seen += 1
                        if n.tg_len(head) > n.HEADING_ROOM:
                            over.append(head)
                        if _names(alone, subject, title) and not _names(head, subject, title):
                            lost.append((head, alone))
    assert seen >= 48 * 3 * 2 * 6 * 3
    assert lost == [] and over == []


def test_an_untimed_heading_never_loses_its_subject_to_the_count():
    lost, over = [], []
    for subject, place in _subjects():
        for emoji, title in UNTIMED:
            for run in ("86", "127"):
                alone = _untimed(subject, place, emoji, title, run, 0)
                for more in COUNTS:
                    head = _untimed(subject, place, emoji, title, run, more)
                    if n.tg_len(head) > n.HEADING_ROOM:
                        over.append(head)
                    if _names(alone, subject, title) and not _names(head, subject, title):
                        lost.append((head, alone))
    assert lost == [] and over == []


@pytest.mark.parametrize("subject, more, head", [
    # the review's two subjects, kind "no slot": one word and the count, where the tip showed the event alone
    ("Antikythera Mechanism", 0, "⏳ Antikythera · no slot · closes {d} 15:29"),
    ("Antikythera Mechanism", 1, "⏳ Antikythera · no slot · closes {d} 15:29 (+1)"),
    ("Antikythera Mechanism", 2, "⏳ Antikythera · no slot · closes {d} 15:29 (+2)"),
    ("Unfinished Obelisk of Aswan", 0, "⏳ Unfinished Obelisk · no slot · closes {d} 15:29"),
    ("Unfinished Obelisk of Aswan", 2, "⏳ Unfinished Obelisk · no slot · closes {d} 15:29"),
    # unchanged: a subject the whole form names keeps its heading and its count
    ("Red Snake", 2, "⏳ Red Snake · no slot · closes {d} 15:29 (+2)"),
])
def test_the_review_s_headings(subject, more, head):
    due = DUE["tomorrow 15:29"]
    got = _head(subject, "", "no slot", "86", due, more)
    assert got == head.format(d=local(due).strftime("%a")) and n.tg_len(got) <= n.HEADING_ROOM


@pytest.mark.parametrize("title, subject, more, head", [
    # as before: the subject fits beside the whole count
    ("Blocked at the release gate", "Nazca Lines", 2, "⛔ Blocked at the release gate · Nazca Lines (+2)"),
    ("Photo sets not ready", "Claw of Archimedes", 1, "⛔ Photo sets not ready · Claw of Archimedes (+1)"),
    # the count is shortened, then left out, before the subject goes (the tip: "⛔ Blocked at the release gate (+2)")
    ("Blocked at the release gate", "Claw of Archimedes", 2, "⛔ Blocked at the release gate · Claw of Archimedes"),
    ("Blocked at the release gate", "Stone Spheres", 12, "⛔ Blocked at the release gate · Stone Spheres +12"),
])
def test_an_untimed_heading_shortens_or_drops_the_count_first(title, subject, more, head):
    assert _untimed(subject, "", "⛔", title, "86", more) == head and n.tg_len(head) <= n.HEADING_ROOM
