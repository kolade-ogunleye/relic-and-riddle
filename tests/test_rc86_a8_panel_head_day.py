"""rc86 bot fixes 1, A8: the notifications panel's head names the day of a deadline that is not today.

The open item's heading said "closes 15:29" for a review closing tomorrow at 15:29, read at 15:56: within a day of
now, so no weekday, though the time shown had already passed today. Now a deadline on another day (in the operator's
zone) names its weekday, and its zone's label when the whole heading keeps its room; today's heading is as it was."""
from datetime import datetime, timedelta

import pytest

from src import notifications as n
from src.local_time import label, local


def _at(day_offset: int, hour: int, minute: int = 0) -> float:
    base = local(datetime(2026, 12, 20, 12, 0).timestamp())
    return (base + timedelta(days=day_offset)).replace(hour=hour, minute=minute, second=0, microsecond=0).timestamp()


def _item(subject="Lycurgus Cup", title="Reviews waiting", due=None):
    return {"id": 1, "emoji": "🎬", "title": title, "subject": subject, "run_id": None, "due_at": due,
            "section": n.NEEDS, "dedupe_key": "cond:reviews", "body": "", "actions": []}


NOW = _at(0, 15, 56)
ZONE = label(local(NOW))


def test_a_deadline_tomorrow_names_its_weekday_and_zone_in_the_head():
    due = _at(1, 15, 29)                                              # 23 h 33 min away: "within a day"
    weekday = local(due).strftime("%a")
    head = n.plain(n.open_heading(_item(due=due), None, NOW))
    assert head.endswith(f" · closes {weekday} 15:29 {ZONE}"), head   # base: "… · closes 15:29"
    assert n.tg_len(head) <= n.HEADING_ROOM


def test_a_deadline_today_keeps_its_head_with_no_weekday():
    due = _at(0, 23, 40)
    head = n.plain(n.open_heading(_item(due=due), None, NOW))
    assert head.endswith(" · closes 23:40") and n.tg_len(head) <= n.HEADING_ROOM
    assert n.due_text(_at(1, 15, 29), NOW) == "closes 15:29"          # a list line keeps its own budget (rc84 item 1)
    assert n.due_text(_at(1, 15, 29), NOW, day=True).startswith("closes ") and \
        n.due_text(_at(1, 15, 29), NOW, day=True) != "closes 15:29"   # base: no such form


@pytest.mark.parametrize("subject", ["The Underground City of Derinkuyu and its eighteen levels",
                                     "Egypt's Largest Obelisk Trapped in Bedrock at the Aswan quarries"])
def test_a_long_subject_is_cut_first_and_the_weekday_never(subject):
    due = _at(1, 3, 29)
    weekday = local(due).strftime("%a")
    head = n.plain(n.open_heading(_item(subject=subject, due=due), None, NOW, more=2))
    assert f"closes {weekday} 03:29" in head and head.endswith("(+2)"), head     # base: "closes 03:29"
    assert n.tg_len(head) <= n.HEADING_ROOM
