"""rc99: a carousel that Facebook was left out of for its day gets its Facebook gallery on a later free day.

Production, 27 December 2026: CAROUSEL_DAYS holds all seven days and FACEBOOK_CAROUSEL_DAYS three, to keep days free for
Facebook text posts and photo cards that were never switched on. So four carousels a week went to Instagram alone for
nothing (post 52, Singing Colossi, that day), and the bot said that nothing was owed.

The bench, its real upload path and its HTTP stand-in are tests/test_rc86_carousel_platforms.py's."""
import json
from datetime import UTC, timedelta
from types import SimpleNamespace

import pytest
import requests
import test_rc86_carousel_platforms as plat

from src import ai_label, config, control, fb_gallery as fg, message_table, notice_conditions, post_schedule
from src import posting_page, posting_view as pv, rehearsal
from src.telegram_ui import long_labels

M, bench = plat.M, plat.bench
WEEK, MIDWEEK = plat.WEEK, plat.MIDWEEK
NOW = M.at("2026-12-27 12:00")


def _flags(monkeypatch, text=False, cards=False):
    monkeypatch.setattr(config, "FB_TEXT_POSTS", text)
    monkeypatch.setattr(config, "FB_PHOTO_CARDS", cards)


def _episodes(ages):
    """Episodes whose Reel is out, `ages` their carousels' age in days ({name: days})."""
    return [{"run": name, "title": name.replace("_", " ").title(), "made": "2026-12-01T20:00:00+00:00",
             "reel": ("posted", NOW - timedelta(days=days + 3))} for name, days in ages.items()]


def _out(db, one, when, platforms=("instagram",), detail=None):
    """Its carousel went out at `when`, as main._post_photos records it."""
    db.update_scheduled_post(one["car"], "published", detail={
        "status": "published", **({pv.SENT_TO: list(platforms)} if platforms == ("instagram",) else {}),
        **(detail or {})})
    db.record_publication(db.get_run(one["run_id"])["topic_id"], one["run_id"], fg.CHANNEL, "published",
                          {"platforms": list(platforms), "request_id": f"{one['run_id']}-carousel-1"})
    with db._conn() as conn:
        at = when.astimezone(UTC).isoformat()
        conn.execute("UPDATE publications SET created_at = ? WHERE id = (SELECT MAX(id) FROM publications)", (at,))
        conn.execute("UPDATE scheduled_posts SET updated_at = ? WHERE id = ?", (at, one["car"]))


@pytest.fixture
def world(bench, monkeypatch):
    """make({name: days since its Instagram post}) -> (db, ids, coordinator), on production's days, the flags off."""
    plat._days(monkeypatch, WEEK, MIDWEEK)
    _flags(monkeypatch)
    bench.clock.at = NOW
    monkeypatch.setattr("src.db._now", lambda: bench.clock.at.astimezone(UTC).isoformat())
    for module in (fg, posting_page):      # as the bench does for the others: never the day the test runs on
        monkeypatch.setattr(module, "datetime", bench.clock)

    def make(ages, posted=True):
        db, ids = bench.build("gallery", _episodes(ages), NOW)
        coord = plat._live(bench, db, ids, monkeypatch)
        for name, days in ages.items():
            if posted:
                _out(db, ids[name], NOW - timedelta(days=days))
        coord.bench = bench
        return db, ids, coord
    return make


def _pass(coord, at):
    coord.bench.clock.at = at
    coord._post_due(at)


def _galleries(db):
    return sorted((p for p in db.list_scheduled_posts(M.EVERY) if p["kind"] == fg.KIND), key=lambda p: p["id"])


def _at(post):
    return post_schedule.booking_time(post["due_at"])


def _needs(coord):
    return [text for _, text, _, group in coord.said if group == "needs"]


# ------------------------------------------------------------------ 1. the narrowing counts only for what it is for

@pytest.mark.parametrize("text,cards", [(False, False), (True, False), (False, True)])
def test_the_facebook_days_narrow_only_while_text_posts_or_cards_are_on(world, monkeypatch, text, cards):
    world({"colossi": 1})
    _flags(monkeypatch, text, cards)
    on = text or cards
    for day in WEEK:
        both = not on or day in MIDWEEK
        assert ("facebook" in post_schedule.carousel_platforms(day)) == both, day
    assert bool(pv.facebook_days_line()) == on                                   # Status follows the same answer


def test_a_waiting_carousel_follows_without_being_booked_again(bench, monkeypatch):
    plat._days(monkeypatch, WEEK, MIDWEEK)
    _flags(monkeypatch, cards=True)
    db, ids = bench.build("follow", M.TODAY, M.TODAY_NOW)
    coord = plat._live(bench, db, ids, monkeypatch)
    rows = plat._rows(db)
    friday = next(line for line in posting_page.panel(db)[0].splitlines() if "Gol Gumbaz" in line and "Fri" in line)
    assert friday.endswith("Instagram only")
    _flags(monkeypatch)
    assert "Instagram only" not in posting_page.panel(db)[0] and plat._rows(db) == rows
    bench.daemon(coord, ids, M.TODAY, M.TODAY_NOW, plat.END)
    assert all(plat._requests(coord, one) == plat._both(one) for one in ids.values())
    assert fg.owed(db, plat.END) == [] and _galleries(db) == []


# ------------------------------------------------------------------ 2. the gallery

def test_post_52_gets_its_gallery_once_and_facebook_alone(world):
    """The first case, found from its stored result. Its carousel went out today: Facebook has a free day tomorrow."""
    db, ids, coord = world({"colossi": 0})
    one = ids["colossi"]
    _pass(coord, NOW)
    [post] = _galleries(db)
    assert post["status"] == "pending" and M.abt(_at(post)) == "Mon 28 Dec 18:00" and coord.sent == []
    for minutes in (1, 2, 60):
        _pass(coord, NOW + timedelta(minutes=minutes))
    assert len(_galleries(db)) == 1 and _needs(coord) == []
    [said] = [t for _, t, _, _ in coord.said]
    assert "its gallery goes to Facebook Mon 28 Dec 18:00" in said
    _pass(coord, _at(post))
    [sent] = coord.sent
    assert sent["platforms"] == ["facebook"] and sent["photos"] == [b"FB"] * 3
    assert sent["key"] == f"{one['run_id']}-carousel-1-owed"
    assert _galleries(db)[0]["status"] == "published"
    receipts = [r for s, r in plat._carousel_receipts(db, one)]
    assert [r["platforms"] for r in receipts] == [["instagram"], ["facebook"]]
    for hours in (1, 24, 48, 24 * 13):
        _pass(coord, _at(post) + timedelta(hours=hours))
    assert len(coord.sent) == 1 and len(_galleries(db)) == 1
    assert "facebook.example" in control._post_links(db, one["run_id"], fg.KIND)
    assert "facebook.example" not in control._post_links(db, one["run_id"], "carousel")


def test_the_older_ones_go_out_one_a_day_and_only_those_of_two_weeks(world):
    """A copy-like fixture: eight carousels went to Instagram alone in the last 30 days; the rule finds the five of
    the last 14, books them on five days, the oldest first, and none beside a planned carousel."""
    ages = {"a1": 1, "a3": 3, "a5": 5, "a10": 10, "a11": 11, "a15": 15, "a20": 20, "a30": 30}
    db, ids, coord = world(ages)
    coming = NOW + timedelta(days=2)
    assert [p["run_id"] for p, _ in fg.owed(db, NOW)] == ["run_a11", "run_a10", "run_a5", "run_a3", "run_a1"]
    for _ in range(3):
        _pass(coord, NOW)
    got = {p["run_id"]: _at(p) for p in _galleries(db)}
    # a11 has three days left, a10 four: the oldest gets the first day
    assert list(got) == ["run_a11", "run_a10", "run_a5", "run_a3", "run_a1"]
    days = [at.astimezone(post_schedule.tz()).date() for at in got.values()]
    assert days == sorted(set(days)) and len(days) == 5 and coming.date() in days
    for hours in range(0, 24 * 9, 3):
        _pass(coord, NOW + timedelta(hours=hours, minutes=1))
    assert len(coord.sent) == 5 and {s["at"].astimezone(post_schedule.tz()).date() for s in coord.sent} == set(days)
    assert all(s["platforms"] == ["facebook"] for s in coord.sent)


@pytest.mark.parametrize("taker", ["carousel", "text post", "own gallery day"])
def test_it_gives_its_day_to_whatever_needs_it(world, bench, monkeypatch, taker):
    db, ids, coord = world({"colossi": 0, "later": 40})
    _pass(coord, NOW)
    [post] = _galleries(db)
    day = _at(post)
    if taker == "carousel":     # another episode's carousel is planned for that slot
        db.update_scheduled_post(ids["later"]["car"], "waiting", detail={})
        with db._conn() as conn:
            conn.execute("UPDATE scheduled_posts SET detail_json = ? WHERE id = ?", (json.dumps(
                {"posted_at": (NOW - timedelta(days=3)).astimezone(UTC).isoformat()}), ids["later"]["reel"]))
        assert pv.carousel_outlook(db, NOW)["plan"][ids["later"]["car"]] == day
    elif taker == "text post":
        db.add_scheduled_post(ids["later"]["run_id"], "fb_text", day.astimezone(UTC).isoformat(), [], status="pending")
    else:
        monkeypatch.setattr(config, "CAROUSEL_DAYS", [d for d in WEEK if d != "mon"])
    _pass(coord, NOW + timedelta(minutes=1))
    moved = _at(_galleries(db)[0])
    assert (fg._day(moved) - fg._day(day)).days == 1 and len(_galleries(db)) == 1 and coord.sent == []


def test_a_slot_missed_while_the_bot_was_off_moves_on(world):
    db, ids, coord = world({"colossi": 0})
    _pass(coord, NOW)
    was = _at(_galleries(db)[0])
    _pass(coord, was + timedelta(hours=4))
    assert coord.sent == [] and _at(_galleries(db)[0]) > was + timedelta(hours=4)


def test_a_sensitive_topic_keeps_its_distance(world, monkeypatch):
    db, ids, coord = world({"colossi": 0, "other": 40})
    with db._conn() as conn:
        conn.execute("UPDATE topics SET editorial_json = ?", (json.dumps({"sensitivity": ["a burial"]}),))
    reel = NOW + timedelta(days=2, hours=2)
    with db._conn() as conn:
        conn.execute("INSERT INTO scheduled_posts (run_id, kind, due_at, status, files_json, created_at, updated_at) "
                     "VALUES (?, 'reel', ?, 'pending', '[]', ?, ?)",
                     (ids["other"]["run_id"], reel.astimezone(UTC).isoformat(), "x", "x"))
    _pass(coord, NOW)
    [post] = _galleries(db)
    gap = abs((_at(post).astimezone(post_schedule.tz()).date() - reel.astimezone(post_schedule.tz()).date()).days)
    assert gap > config.SENSITIVE_TOPIC_GAP_DAYS


# ------------------------------------------------------------------ what is not owed

@pytest.mark.parametrize("case", ["both", "facebook failed", "cancelled", "ai", "not approved", "slides gone",
                                  "on facebook", "too old", "not this bot's"])
def test_what_is_not_owed_gets_no_gallery(world, monkeypatch, case):
    db, ids, coord = world({"colossi": 0}, posted=False)
    one = ids["colossi"]
    if case == "cancelled":
        db.update_scheduled_post(one["car"], "cancelled", detail={"reason": "cancelled by the operator"})
    elif case == "both":
        _out(db, one, NOW, platforms=("instagram", "facebook"))
    elif case == "facebook failed":     # the operator's Retry sends it: no record of a day
        db.update_scheduled_post(one["car"], "unknown", detail={"failed": {"facebook": "refused"}})
    else:
        _out(db, one, NOW - timedelta(days=15 if case == "too old" else 0))
    if case == "ai":
        monkeypatch.setattr(ai_label, "assess_photos", lambda photos: {
            "on": True, "facebook_hold": True, "facebook_reasons": ["a drawn scene"]})
    if case == "not approved":
        coord._binding_problem = lambda run_id, **kw: "the review was undone"
    if case == "slides gone":
        db.update_scheduled_post(one["car"], "published", files=["gone.jpg"])
    if case == "on facebook":
        db.record_publication("colossi", one["run_id"], fg.CHANNEL, "unknown", {"platforms": ["facebook"]})
    if case == "not this bot's":
        coord._may_post = lambda run_id: False
    _pass(coord, NOW)
    _pass(coord, NOW + timedelta(days=1))
    assert _galleries(db) == [] and coord.sent == [] and _needs(coord) == []


def test_a_cancelled_gallery_never_comes_back(world):
    db, ids, coord = world({"colossi": 0})
    _pass(coord, NOW)
    [post] = _galleries(db)
    assert "Facebook gallery booking cancelled" in coord.cancel_post(post["id"])
    for days in (0, 1, 5):
        _pass(coord, NOW + timedelta(days=days, minutes=5))
    assert [p["status"] for p in _galleries(db)] == ["cancelled"] and coord.sent == []


def test_without_a_free_day_it_expires_quietly_and_comes_back_with_one(world, monkeypatch):
    db, ids, coord = world({"colossi": 13})
    _pass(coord, NOW - timedelta(hours=6))
    [post] = _galleries(db)
    monkeypatch.setattr(config, "CAROUSEL_DAYS", ["wed"])
    _pass(coord, NOW - timedelta(hours=5))
    [post] = _galleries(db)
    assert post["status"] == "expired" and "no free Facebook day" in pv.status_words(db, post)
    assert _needs(coord) == []
    monkeypatch.setattr(config, "CAROUSEL_DAYS", WEEK)
    _pass(coord, NOW - timedelta(hours=4))
    assert [p["status"] for p in _galleries(db)] == ["expired", "pending"]


# ------------------------------------------------------------------ 3. never twice

def test_two_processes_book_it_once(world):
    db, ids, coord = world({"colossi": 0})
    run = ids["colossi"]["run_id"]
    at = NOW + timedelta(days=1)
    assert fg._add(db, run, at, ["x"], at) and fg._add(db, run, at, ["x"], at) is None


class _Killed(BaseException):
    pass


@pytest.mark.parametrize("how", ["killed", "timeout"])
def test_an_upload_without_an_answer_is_asked_about_and_never_sent_again(world, monkeypatch, how):
    db, ids, coord = world({"colossi": 0})
    one = ids["colossi"]
    _pass(coord, NOW)
    slot, calls = _at(_galleries(db)[0]), []

    def post(url, **k):
        calls.append(k["headers"]["Idempotency-Key"])
        raise _Killed() if how == "killed" else requests.Timeout("no answer")
    monkeypatch.setattr(requests, "post", post)
    if how == "killed":
        with pytest.raises(_Killed):
            _pass(coord, slot)
        assert _galleries(db)[0]["status"] == "posting"
    for minutes in (1, 2, 60, 60 * 24, 60 * 48):
        _pass(coord, slot + timedelta(minutes=minutes))
    [post_] = _galleries(db)
    assert calls == [f"{one['run_id']}-carousel-1-owed"] and post_["status"] == "unknown"     # one request, for good
    assert len(_needs(coord)) == 1 and "say whether it posted" in _needs(coord)[0]
    [item] = notice_conditions.unanswered_bookings(db)
    assert item["title"] == "Gallery: did it post?"
    assert "ttno" in json.dumps(pv.posting_episode(db, one["run_id"])[1])
    assert "Nothing to retry" in coord.retry_post(post_["id"])

    # you say it did not post: a Retry is offered, books the next free day, and sends under a key of its own
    text, _ = pv.tiktok_settle(db, post_["id"], posted=False)
    assert "did not post" in text and "Nothing changed" in pv.tiktok_settle(db, post_["id"], posted=True)[0]
    assert "on Facebook alone" in pv._ask_consequence(db, "retrypost", str(post_["id"]))[1]
    sent = []
    monkeypatch.setattr(requests, "post", lambda url, **k: sent.append(k) or SimpleNamespace(
        status_code=200, text="", json=lambda: {"success": True, "results": {"facebook": {"success": True}}}))
    assert "booked again" in coord.retry_post(post_["id"]) and sent == []
    _pass(coord, _at(_galleries(db)[0]))
    assert [k["headers"]["Idempotency-Key"] for k in sent] == [f"{one['run_id']}-carousel-1-owed-retry1"]
    assert [v for k, v in sent[0]["data"] if k == "platform[]"] == ["facebook"]
    assert _galleries(db)[0]["status"] == "published"


def test_your_answer_that_it_posted_ends_it(world, monkeypatch):
    db, ids, coord = world({"colossi": 0})
    _pass(coord, NOW)
    [post] = _galleries(db)
    db.update_scheduled_post(post["id"], "unknown", detail=post["detail"])
    assert "is on Facebook" in pv.tiktok_settle(db, post["id"], posted=True)[0]
    _pass(coord, NOW + timedelta(days=3))
    assert coord.sent == [] and [p["status"] for p in _galleries(db)] == ["published"]


def test_a_copy_that_reached_facebook_meanwhile_stops_it_at_its_slot(world):
    db, ids, coord = world({"colossi": 0})
    _pass(coord, NOW)
    slot = _at(_galleries(db)[0])
    db.record_publication("colossi", ids["colossi"]["run_id"], fg.CHANNEL, "published", {"platforms": ["facebook"]})
    with db._conn() as conn:    # another day's, so the day is still free
        conn.execute("UPDATE publications SET created_at = ? WHERE id = (SELECT MAX(id) FROM publications)",
                     ((NOW - timedelta(days=2)).astimezone(UTC).isoformat(),))
    _pass(coord, slot)
    assert coord.sent == [] and "on Facebook already" in pv.status_words(db, _galleries(db)[0])
    assert _needs(coord) == []


def test_a_copy_that_reaches_facebook_during_its_checks_is_seen_under_the_claim(world):
    db, ids, coord = world({"colossi": 0})
    _pass(coord, NOW)
    run = ids["colossi"]["run_id"]

    def request(run_id, payload, slides):
        db.record_publication("colossi", run, fg.CHANNEL, "published", {"platforms": ["facebook"]})
        return plat.CAPTION, ""
    coord._carousel_request = request
    _pass(coord, _at(_galleries(db)[0]))
    assert coord.sent == [] and [p["status"] for p in _galleries(db)] == ["expired"]


def test_a_refusal_by_facebook_offers_a_retry(world, monkeypatch):
    db, ids, coord = world({"colossi": 0})
    _pass(coord, NOW)
    monkeypatch.setattr(requests, "post", lambda url, **k: SimpleNamespace(
        status_code=200, text="", json=lambda: {"success": True, "results": {
            "facebook": {"success": False, "error_message": "Page is busy"}}}))
    _pass(coord, _at(_galleries(db)[0]))
    [post] = _galleries(db)
    assert post["status"] == "failed" and "Retry" in json.dumps(pv.posting_episode(db, post["run_id"])[1])
    assert len(_needs(coord)) == 1
    page = posting_page.panel(db)[0]
    assert "❌ Facebook gallery: " in page and "Page is busy" in page and "the others" not in page
    db.update_scheduled_post(post["id"], "failed", detail={**post["detail"], "retries": 2})
    assert "twice" in coord.retry_post(post["id"])


# ------------------------------------------------------------------ what is said and shown

def test_a_kept_free_day_says_where_the_gallery_goes_and_books_it_at_once(world, bench, monkeypatch):
    """With the photo cards on, a Friday carousel still goes to Instagram alone; its notice names the gallery's time, on
    a Facebook day (Tuesday to Thursday)."""
    plat._days(monkeypatch, WEEK, MIDWEEK)
    _flags(monkeypatch, cards=True)
    db, ids = bench.build("cards", M.TODAY, M.TODAY_NOW)
    coord = plat._live(bench, db, ids, monkeypatch)
    bench.daemon(coord, ids, M.TODAY, M.TODAY_NOW, plat.END)
    got = {p["run_id"]: _at(p).astimezone(post_schedule.tz()) for p in _galleries(db)}
    assert set(got) == {ids["gol_gumbaz"]["run_id"], ids["colossi"]["run_id"]}
    assert {at.strftime("%a").lower() for at in got.values()} <= set(MIDWEEK) and len(set(got.values())) == 2
    for name in ("gol_gumbaz", "colossi"):
        [said] = [t for _, t, _, _ in coord.said if "Carousel posted" in t and plat.pv.html.escape(
            db.run_label(ids[name]["run_id"])) in t]
        assert "Instagram only: today is not a Facebook carousel day" in said and "Its gallery goes to Facebook" in said


def test_posting_shows_it_with_its_own_line_and_a_cancel(world):
    db, ids, coord = world({"colossi": 0})
    one = ids["colossi"]
    assert "no gallery is booked there" in pv.posting_episode(db, one["run_id"])[0]
    _pass(coord, NOW)
    [post] = _galleries(db)
    page, _ = posting_page.panel(db)
    assert "Next out" in page and "Facebook gallery" in page and "Mon 28 Dec 18:00" in page
    text, rows = pv.posting_episode(db, one["run_id"])
    assert "🖼 <b>Facebook gallery</b> · booked" in text and "Its Facebook gallery is below." in text
    assert "owed" not in text
    assert {"text": "⏹ Cancel gallery", "callback_data": f"cancelask:{post['id']}"} in [b for r in rows for b in r]
    assert long_labels(rows) == []
    assert "Only this Facebook gallery booking is cancelled" in pv.confirm_cancel(db, post["id"])[0]
    assert "Facebook gallery" in pv.slots_screen(db, 0, NOW)[0] and "Facebook gallery" in control.status_text(db, None)
    kind = next(k for k in message_table.TABLE if k.key == "gallery-booked:")
    assert kind.where == message_table.WAITS


def test_it_is_rehearsed_with_its_slots_own_code(world, monkeypatch):
    db, ids, coord = world({"colossi": 0})
    _pass(coord, NOW)
    monkeypatch.setattr(type(coord), "_carousel_request", lambda *a: (plat.CAPTION, ""))   # the stand-in's too
    db.__dict__.pop("_conn").close()       # the bench's one connection: a rehearsal works on a copy of the file
    [(post, at)] = [x for x in rehearsal.booked(coord, NOW) if x[0]["kind"] == fg.KIND]
    found = rehearsal.rehearse(coord, post, at)
    assert (found.problem, coord.sent) == ("", []) and _galleries(db)[0]["status"] == "pending"
    monkeypatch.setattr(ai_label, "assess_photos", lambda photos: {
        "on": True, "facebook_hold": True, "facebook_reasons": ["a drawn scene"]})
    found = rehearsal.rehearse(coord, post, at)
    assert found.sure and "no AI label" in found.problem
    coord.said.clear()
    assert rehearsal._file(coord, post, at, found) and _needs(coord) == [] and len(coord.said) == 1
    _pass(coord, at)       # and its slot does as it was told
    assert coord.sent == [] and _galleries(db)[0]["status"] == "expired" and _needs(coord) == []


def test_an_error_in_the_planning_never_stops_the_other_posts_nor_sends_a_gallery(world, monkeypatch):
    db, ids, coord = world({"colossi": 0})
    _pass(coord, NOW)
    slot = _at(_galleries(db)[0])
    monkeypatch.setattr(fg, "replan", lambda *a: 1 / 0)
    _pass(coord, slot)
    assert coord.sent == [] and _galleries(db)[0]["status"] == "pending"
