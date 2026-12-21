"""rc86 bot fixes 1, fix round 2, F5: the pin strip's test holds on every day, not only far from its deadline.

tests/test_r3_panel_phone_2026_12_19.py (test_p9) draws the pin at the real clock and compared it with
`due_text(DEADLINE, time.time())`, DEADLINE fixed at 2026-12-24 18:00. Since rc86 A8 the heading names the day of a
deadline that is not today, so within a day of DEADLINE on another day, before or after it, the test failed by the
clock (the second review: at 2026-12-24 02:00 and 2026-12-25 06:00 UTC). It now reads the same rule (`day=True`).
Here that test is run with the wall clock moved to the review's three instants, and to the deadline's own day."""
import calendar
import time

import pytest

from tests import test_r3_panel_phone_2026_12_19 as phone
from tests.test_r3_panel_phone_2026_12_19 import clean_chat as clean_chat   # that module's own settings

INSTANTS = [(2026, 12, 21, 4, 30), (2026, 12, 24, 2, 0), (2026, 12, 24, 15, 0), (2026, 12, 25, 6, 0)]


@pytest.mark.parametrize("instant", INSTANTS, ids=["21 Dec 04:30", "24 Dec 02:00", "24 Dec 15:00", "25 Dec 06:00"])
def test_the_pin_strip_test_passes_with_the_clock_at(db, monkeypatch, instant):
    real = time.time
    moved = calendar.timegm((*instant, 0, 0, 0, 0)) - real()
    monkeypatch.setattr(time, "time", lambda: real() + moved)
    assert abs(time.time() - calendar.timegm((*instant, 0, 0, 0, 0))) < 60
    phone.test_p9_the_pin_strip_leads_with_the_open_items_title(db, monkeypatch)
