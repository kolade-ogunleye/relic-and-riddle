"""rc104 (row 51): the paid motion provider refused every request from 29 October on for want of balance. It is now
asked once a day, Status says since when, one message says it for each day it refused, and each review card has its
line.

Every request is a stand-in: nothing here reaches a network."""
from datetime import UTC, datetime, timedelta

import pytest
from PIL import Image

from src import config, media_budget, motion, notice_conditions, notifications, provider_status


class _Kling:
    def __init__(self, status, data):
        self.status_code, self._data, self.content, self.text = status, data, b"{}", str(data)

    def json(self):
        return self._data


NO_BALANCE = {"words": _Kling(200, {"code": 1102, "message": "Account balance not enough"}),
              "status": _Kling(402, {"message": "Payment Required"})}


@pytest.fixture
def clips(monkeypatch, tmp_path):
    """Motion clips switched on with money to spend, and an opening photo that may take one."""
    monkeypatch.setattr(config, "KLING_API_KEY", "k" * 30)
    monkeypatch.setattr(config, "MOTION_MAX_CLIPS", 1)
    monkeypatch.setattr(config, "MEDIA_MONTHLY_BUDGET_USD", 5.0)
    monkeypatch.setattr(motion, "animatable", lambda photo: True)
    monkeypatch.setattr(motion, "can_move", lambda photo: None)
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (1600, 1200), (120, 100, 80)).save(photo)
    return photo


def _quiet_items(db):
    return [i for i in notifications.open_items(db) if i["dedupe_key"] == "cond:providers-quiet"]


@pytest.mark.parametrize("answer", ["words", "status"])
def test_three_runs_refused_for_balance_are_one_request_one_status_line_one_message_three_card_lines(
        db, clips, monkeypatch, tmp_path, answer):
    asked, cards, messages = [], [], []
    monkeypatch.setattr(motion.requests, "post", lambda *a, **k: asked.append(a[0]) or NO_BALANCE[answer])
    for run in range(3):
        scenes, used = motion.apply(db, [clips], tmp_path / f"run{run}" / "motion")
        assert (scenes, used) == ([clips], [])
        cards.append(motion.fallback_note(used, tried_paid=True))
        notice_conditions.sync(db)
        messages += [i["id"] for i in _quiet_items(db)]
    assert len(asked) == 1                                       # no request a run: asked once a day
    assert cards == ["🎞 Motion: Kling has no balance; stills used"] * 3
    today = provider_status._day({"at": datetime.now(UTC).isoformat()}, "at")
    assert provider_status.quiet_lines() == [
        f"💤 Kling is out of credit or at its limit since {today}: the opening picture moves without it"]
    assert provider_status.dashboard_lines() == []               # an extra: it never rings (rc93)
    assert len(set(messages)) == 1 and len(_quiet_items(db)) == 1
    assert f"since {today}" in _quiet_items(db)[0]["body"] and _quiet_items(db)[0]["section"] == notifications.INFO
    assert media_budget.spent(db) == 0


def test_the_next_day_it_is_asked_once_more_and_said_once_more_since_the_first_day(db, clips, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(motion.requests, "post", lambda *a, **k: asked.append(a[0]) or NO_BALANCE["words"])
    clock = {"now": datetime(2026, 10, 29, 18, 0, tzinfo=UTC)}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"]
    monkeypatch.setattr(provider_status, "datetime", Clock)
    motion.apply(db, [clips], tmp_path / "a" / "motion")
    notice_conditions.sync(db)
    first = _quiet_items(db)[0]
    notifications.close_key(db, "cond:providers-quiet", notifications.DISMISSED)   # you dismissed it
    motion.apply(db, [clips], tmp_path / "b" / "motion")
    notice_conditions.sync(db)
    assert len(asked) == 1 and _quiet_items(db) == []           # the same day: not asked, not said again
    clock["now"] += timedelta(days=1)
    for folder in ("c", "d"):
        motion.apply(db, [clips], tmp_path / folder / "motion")
        notice_conditions.sync(db)
    assert len(asked) == 2
    [again] = _quiet_items(db)
    assert again["id"] != first["id"] and "since 29 Oct" in again["body"] and "last refused on 30 Oct" in again["body"]
    assert "since 29 Oct" in provider_status.quiet_lines()[0]
    # a request the provider takes again ends all of it
    monkeypatch.setattr(motion.requests, "post", lambda *a, **k: _Kling(200, {"code": 0, "data": {}}))
    clock["now"] += timedelta(days=1)
    motion.apply(db, [clips], tmp_path / "e" / "motion")        # no task id: no clip, but the account answered
    notice_conditions.sync(db)
    assert provider_status.capped() == {} and provider_status.quiet_lines() == [] and _quiet_items(db) == []
    assert motion.fallback_note([], tried_paid=True) == ""


def test_a_cap_that_ends_by_itself_is_a_status_line_and_no_message(db, clips):
    provider_status.note_capped("kling", "the monthly cap is spent", until=provider_status.next_month())
    notice_conditions.sync(db)
    assert len(provider_status.quiet_lines()) == 1 and provider_status.quiet_notice() == ("", [])
    assert _quiet_items(db) == []


@pytest.mark.parametrize("case", ["plain", "message", "task", "poll"])
def test_payment_refusals_at_either_step_stop_the_days_requests(db, clips, monkeypatch, tmp_path, case):
    class Plain:
        status_code, content, text = 402, b"Payment Required", "Payment Required"

        def json(self):
            raise ValueError("plain text")

    first = {"plain": Plain(), "message": _Kling(200, {"code": 1102, "message": "Payment required"})}
    start = first.get(case, _Kling(200, {"code": 0, "data": {"id": "x"}}))
    poll = Plain() if case == "poll" else _Kling(200, {"data": [
        {"status": "failed", "message": "Account balance not enough"}]})
    sent, polled = [], []
    monkeypatch.setattr(motion, "POLL_SECONDS", 0)
    monkeypatch.setattr(motion.requests, "post", lambda *a, **kw: sent.append(1) or start)
    monkeypatch.setattr(motion.requests, "get", lambda *a, **kw: polled.append(1) or poll)
    for i in range(3):
        scenes, used = motion.apply(db, [clips], tmp_path / str(i) / "motion")
        assert (scenes, used) == ([clips], [])
        notice_conditions.sync(db)
    assert (len(sent), len(polled)) == (1, int(case in ("task", "poll")))
    assert len(_quiet_items(db)) == 1 and len(provider_status.quiet_lines()) == 1
    assert "Kling has no balance" in motion.fallback_note([], True) and media_budget.spent(db) == 0


def test_a_bad_photo_does_not_silence_motion_for_the_day(db, clips, monkeypatch, tmp_path):
    rejected = _Kling(400, {"message": "Insufficient image resolution"})
    monkeypatch.setattr(motion.requests, "post", lambda *a, **kw: rejected)
    motion.apply(db, [clips], tmp_path / "motion")
    assert "kling" not in provider_status.capped()
    assert not motion.fallback_note([], True)


@pytest.mark.parametrize("code", [1100, 1101, 1102, 1103])
def test_only_the_two_payment_codes_mute_motion_without_explanatory_text(db, clips, monkeypatch, tmp_path, code):
    reply = _Kling(403 if code == 1103 else 429, {"code": code})
    monkeypatch.setattr(motion.requests, "post", lambda *a, **kw: reply)
    assert motion.apply(db, [clips], tmp_path / "motion") == ([clips], [])
    assert provider_status.asked_today("kling") == (code in (1101, 1102))


def test_keep_the_first_known_day_even_across_the_upgrade_and_new_year(db, clips, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 10, 29, 18, 0, tzinfo=UTC)

    monkeypatch.setattr(provider_status, "datetime", Clock)
    # rc103 stored at but no since. It was the same day of the month, a year ago.
    then = "2025-10-29T18:00:00+00:00"
    provider_status._save({"kling": {"message": "No balance", "at": then}})
    assert not provider_status.asked_today("kling")
    provider_status.note_capped("kling", "No balance")
    assert provider_status.capped()["kling"]["since"] == then
    assert provider_status.asked_today("kling")


def test_home_names_the_motion_fallback_once_and_ignores_disabled_motion(db, clips, monkeypatch, tmp_path):
    from src import home_page
    provider_status.note_capped("kling", "No balance")
    line, = provider_status.quiet_lines()
    assert "since" in line
    home, _ = home_page.home(db, tmp_path)
    assert home.splitlines().count(line) == 1
    monkeypatch.setattr(config, "MOTION_MAX_CLIPS", 0)
    assert "Kling" not in home_page.home(db, tmp_path)[0]


def test_clean_status_names_the_credit_problem_only_once(db, clips, monkeypatch):
    from src import status_page
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    provider_status.note_capped("kling", "Account balance not enough")
    notice_conditions.sync(db)
    assert len(_quiet_items(db)) == 1
    status = status_page.text(db, voice=[])
    assert status.count("out of credit") == 1
    assert provider_status.quiet_lines()[0] in status


def test_same_date_next_year_can_report_a_fresh_refusal(db, clips, monkeypatch):
    class Clock(datetime):
        year_now = 2026

        @classmethod
        def now(cls, tz=None):
            return cls(cls.year_now, 10, 29, 18, 0, tzinfo=UTC)

    monkeypatch.setattr(provider_status, "datetime", Clock)
    provider_status.note_capped("kling", "Insufficient balance")
    notice_conditions.sync(db)
    notifications.close_key(db, "cond:providers-quiet", notifications.DISMISSED)
    Clock.year_now += 1
    provider_status.note_capped("kling", "Insufficient balance")
    notice_conditions.sync(db)
    assert len(_quiet_items(db)) == 1


@pytest.mark.parametrize("step,body", [
    ("submit", {"error": {"message": "Insufficient balance"}}),
    ("submit", {"code": "insufficient_balance"}),
    ("submit", {"code": 1102, "message": "Insufficient available balance"}),
    ("submit", {"code": 0, "message": "Insufficient balance", "data": "failed"}),
    ("poll", {"message": "Payment required"}),
    ("poll", {"message": "Account balance not enough", "data": [{"status": "failed"}]}),
    ("poll", {"data": {"status": "failed", "message": "Insufficient balance"}}),
    ("poll", {"data": [{"status": "failed", "task_status_msg": "Payment required"}]}),
])
def test_payment_reason_on_envelope_or_task_is_final(db, clips, monkeypatch, tmp_path, step, body):
    from types import SimpleNamespace
    sent, polled = [], []
    # Bound a regression that would otherwise poll for several minutes.
    ticks = iter(range(10_000))
    monkeypatch.setattr(motion, "time", SimpleNamespace(monotonic=lambda: next(ticks), sleep=lambda _: None))
    monkeypatch.setattr(motion, "TIMEOUT_SECONDS", 3)
    first = _Kling(200, body if step == "submit" else {"data": {"id": "x"}})
    monkeypatch.setattr(motion.requests, "post", lambda *a, **kw: sent.append(1) or first)
    monkeypatch.setattr(motion.requests, "get", lambda *a, **kw: polled.append(1) or _Kling(200, body))
    for number in range(2):
        assert motion.apply(db, [clips], tmp_path / str(number) / "motion") == ([clips], [])
    assert provider_status.asked_today("kling")
    assert len(sent) == 1 and len(polled) == int(step == "poll")
    assert media_budget.spent(db) == 0


@pytest.mark.parametrize("step", ["submit", "poll"])
def test_payment_reason_inside_an_error_envelope_is_kept(db, clips, monkeypatch, tmp_path, step):
    refused = _Kling(400, {"code": 400, "data": {"message": "Payment required"}})
    task = _Kling(200, {"data": {"id": "x"}})
    poll = _Kling(200, {"code": 400, "data": [{"status": "failed", "message": "Insufficient balance"}]})
    sent = []
    monkeypatch.setattr(motion, "POLL_SECONDS", 0)
    first = refused if step == "submit" else task
    monkeypatch.setattr(motion.requests, "post", lambda *a, **kw: sent.append(1) or first)
    monkeypatch.setattr(motion.requests, "get", lambda *a, **kw: poll)
    for number in range(2):
        assert motion.apply(db, [clips], tmp_path / str(number) / "motion") == ([clips], [])
    assert provider_status.asked_today("kling") and len(sent) == 1 and media_budget.spent(db) == 0


@pytest.mark.parametrize("first", [{"code": 0, "data": []}, {"code": 0, "data": None}, {"code": 0}])
def test_accepted_task_survives_an_empty_poll_and_bills_once(db, clips, monkeypatch, tmp_path, first):
    sent, asked = [], []
    answers = iter([first, {"data": [{"status": "processing"}]},
                    {"data": [{"status": "succeeded", "outputs": [{"type": "video", "url": "fixture"}]}]}])

    def poll(*args, **kwargs):
        asked.append(kwargs["params"]["task_ids"])
        return _Kling(200, next(answers))

    monkeypatch.setattr(motion, "POLL_SECONDS", 0)
    monkeypatch.setattr(motion.requests, "post", lambda *a, **kw: sent.append(1) or _Kling(200, {"data": {"id": "x"}}))
    monkeypatch.setattr(motion.requests, "get", poll)
    monkeypatch.setattr(motion, "download", lambda url, provider, dest: dest)
    monkeypatch.setattr(motion, "_finish", lambda raw, out, **kw: out)
    target = tmp_path / "clip.mp4"
    assert motion.animate(db, clips, target) == (target, "kling-3.0")
    assert len(sent) == 1 and asked == ["x"] * 3 and not provider_status.asked_today("kling")
    assert media_budget.spent(db) == pytest.approx(6 * motion.KLING_EST_PRICE_PER_SEC)
