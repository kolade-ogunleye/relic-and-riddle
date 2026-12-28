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
    assert bool(pv.facebook_days_line(None)) == on                                   # Status follows the same answer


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
    assert [x["run_id"] for x in fg.owed(db, NOW)] == ["run_a11", "run_a10", "run_a5", "run_a3", "run_a1"]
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


def test_from_tuesday_to_thursday_it_shares_the_day_with_a_text_post_four_hours_apart(world, monkeypatch):
    """Operator, 27 December 2026. 29 December is a Tuesday, 1 January a Friday; never two grids on one day."""
    db, ids, _ = world({"colossi": 1, "obelisk": 1})
    _flags(monkeypatch, text=True)
    monkeypatch.setattr(config, "FACEBOOK_CAROUSEL_DAYS", ["tue", "fri"])
    tuesday, friday = M.at("2026-12-29 09:00"), M.at("2027-01-01 09:00")
    run, other = ids["colossi"]["run_id"], ids["obelisk"]["run_id"]
    for at in (tuesday, friday):
        db.add_scheduled_post(other, "fb_text", at.astimezone(UTC).isoformat(), [])

    def why(at):
        return fg.Days(db, NOW).problem(run, at)
    assert why(tuesday + timedelta(hours=4)) == "" and why(tuesday + timedelta(hours=10)) == ""
    assert why(tuesday + timedelta(hours=3)) == "no"                  # too close
    assert why(friday + timedelta(hours=10)) == "no"                  # not midweek: one of them a day
    db.add_scheduled_post(other, fg.KIND, (tuesday + timedelta(hours=10)).astimezone(UTC).isoformat(), [],
                          status="published")
    assert why(tuesday + timedelta(hours=5)) == "no"                  # two grids never share a day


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
    del coord.__dict__["_galleries_refused"]            # a restart asks again, and says nothing twice
    _pass(coord, NOW + timedelta(days=2))
    told = [t for _, t, _, _ in coord.said]
    assert len(told) == (case == "ai") and all("Facebook gets no gallery" in t and "AI label" in t for t in told)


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
    assert [(p["id"], p["status"]) for p in _galleries(db)] == [(post["id"], "pending")]


# ------------------------------------------------------------------ 3. never twice

def test_two_processes_book_it_once(world):
    db, ids, coord = world({"colossi": 0})
    [item] = fg.owed(db, NOW)
    at = NOW + timedelta(days=1)
    assert fg._add(db, item, at) and fg._add(db, item, at) is None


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
    before = pv.posting_episode(db, one["run_id"])[0]
    assert "Instagram only: Facebook was left out for its day.\n" in before + "\n" and "gallery" not in before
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
    monkeypatch.setattr(fg, "arrange", lambda *a, **k: 1 / 0)
    _pass(coord, slot)
    assert coord.sent == [] and _galleries(db)[0]["status"] == "pending"


# ------------------------------------------------------------------ review of 27 December (rulings 1 to 7)

def _raw(db, post_id):
    with db._conn() as conn:
        return conn.execute("SELECT status FROM scheduled_posts WHERE id = ?", (post_id,)).fetchone()[0]


def _older(path, name):
    """`path` as the last release without galleries had it (v1.0.0-rc100), as a module."""
    import subprocess
    import types
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    got = subprocess.run(["git", "show", f"v1.0.0-rc100:{path}"], cwd=root, capture_output=True, check=False)
    if got.returncode:
        pytest.skip("the tag v1.0.0-rc100 is not in this checkout")
    module = types.ModuleType(name)
    exec(compile(got.stdout.decode("utf-8"), path, "exec"), module.__dict__)  # noqa: S102 - our own file of that tag
    return module


def test_after_a_rollback_a_booked_gallery_holds_no_install_and_is_not_posted(world):
    """1: rc100's release gate counts every "pending" booking that is due as busy and never posts this kind, so one row
    would have refused every later install."""
    from scripts import release_gate
    db, ids, coord = world({"colossi": 0})
    _pass(coord, NOW)
    [post] = _galleries(db)
    slot = _at(post)
    assert _raw(db, post["id"]) == "gallery" and post["status"] == "pending"
    old = _older("scripts/release_gate.py", "old_gate")
    for at in (slot - timedelta(minutes=30), slot + timedelta(minutes=5), slot + timedelta(days=30)):
        assert old.check(str(db.db_path), at) == []
    assert "Facebook gallery" in release_gate.check(str(db.db_path), slot - timedelta(minutes=30))[0]
    assert release_gate.check(str(db.db_path), slot + timedelta(days=30)) == []
    with db._conn() as conn:
        listed = conn.execute("SELECT id FROM scheduled_posts WHERE status IN ('pending', 'waiting', 'blocked', "
                              "'posting', 'unknown')").fetchall()       # what rc100's db.list_scheduled_posts reads
    assert post["id"] not in [r[0] for r in listed]
    old_main = _older("main.py", "old_main_source").__dict__["PipelineCoordinator"]
    asked = []
    stand_in = SimpleNamespace(_may_post=lambda run: True, db=db, _post_tiktok=lambda *a: asked.append(a),
                               _publish_booking=lambda *a, **k: asked.append(a))
    old_main._post_one_due(stand_in, post, slot)       # and even handed the row, it does nothing with it
    assert asked == [] and _raw(db, post["id"]) == "gallery"
    _pass(coord, slot + timedelta(days=30))            # the next release with galleries: it is over, said once
    assert _galleries(db)[0]["status"] == "expired" and coord.sent == [] and _needs(coord) == []
    assert "14 days are over" in coord.said[-1][1]


def _reel_of(db, one, at, status="pending"):
    with db._conn() as conn:
        conn.execute("INSERT INTO scheduled_posts (run_id, kind, due_at, status, files_json, created_at, updated_at) "
                     "VALUES (?, 'reel', ?, ?, '[]', 'x', 'x')",
                     (one["run_id"], at.astimezone(UTC).isoformat(), status))


@pytest.mark.parametrize("what", ["promised", "held", "booked"])
def test_a_gallery_never_costs_a_reel_its_slot(world, monkeypatch, what):
    """2: also not one that an approval has named while its Undo still runs, or that is held."""
    from src import publishable
    db, ids, coord = world({"colossi": 0, "other": 40})
    with db._conn() as conn:
        conn.execute("UPDATE topics SET editorial_json = ?", (json.dumps({"sensitivity": ["a burial"]}),))
    _pass(coord, NOW)
    slot = _at(_galleries(db)[0])
    if what == "promised":
        monkeypatch.setattr(publishable, "promised", lambda d, run_id="": [
            {"kind": "reel", "due_at": (slot + timedelta(hours=2)).isoformat(), "run_id": ids["other"]["run_id"],
             "status": "approved"}])
    else:
        _reel_of(db, ids["other"], slot + timedelta(hours=2), "blocked" if what == "held" else "pending")
    _pass(coord, slot)
    assert coord.sent == []
    moved = _at(_galleries(db)[0])
    assert (fg._day(moved) - fg._day(slot)).days > config.SENSITIVE_TOPIC_GAP_DAYS
    assert f"goes to Facebook {post_schedule.fmt(moved)}" in coord.said[-1][1]       # 4: its notice names the new time


@pytest.mark.parametrize("what", ["a day later", "a text post", "a promise"])
def test_its_day_is_asked_again_inside_the_claim(world, monkeypatch, what):
    """2: a Reel's long upload in the same pass, a pause or an approval lies between the plan and the upload."""
    from src import publishable
    db, ids, coord = world({"colossi": 0, "other": 40})
    with db._conn() as conn:
        conn.execute("UPDATE topics SET editorial_json = ?", (json.dumps({"sensitivity": ["a burial"]}),))
    _pass(coord, NOW)
    slot = _at(_galleries(db)[0])

    def request(run_id, payload, slides):       # the last thing before the claim: meanwhile...
        if what == "a day later":
            coord.bench.clock.at = slot + timedelta(hours=7)
        elif what == "a text post":
            db.add_scheduled_post(ids["other"]["run_id"], "fb_text", slot.astimezone(UTC).isoformat(), [],
                                  status="published")
        else:
            monkeypatch.setattr(publishable, "promised", lambda d, run_id="": [
                {"kind": "reel", "due_at": slot.isoformat(), "run_id": ids["other"]["run_id"], "status": "approved"}])
        return plat.CAPTION, ""
    coord._carousel_request = request
    _pass(coord, slot)
    [post] = _galleries(db)
    assert coord.sent == [] and post["status"] == "pending" and "claim" not in post["detail"]
    coord._carousel_request = lambda *a: (plat.CAPTION, "")
    _pass(coord, max(slot, coord.bench.clock.at) + timedelta(minutes=1))
    assert _at(_galleries(db)[0]) > slot and coord.sent == [] and _needs(coord) == []


def test_all_of_them_are_planned_together_by_deadline(world, monkeypatch):
    """3: with 11, 10, 5, 3 and 1 days left, the one with a day left has the first day; when that day is taken, or a
    later one is, every one still goes out within its time."""
    ages = {f"g{left}": 14 - left for left in (11, 10, 5, 3, 1)}
    db, ids, coord = world({**ages, "text": 40})
    _pass(coord, NOW - timedelta(hours=6))
    order = ["run_g1", "run_g3", "run_g5", "run_g10", "run_g11"]

    def got():
        posts = _galleries(db)
        assert {p["status"] for p in posts} == {"pending"} and len(posts) == 5
        assert all(_at(p) <= post_schedule._parse(p["detail"]["until"]) for p in posts)
        assert len({fg._day(_at(p)) for p in posts}) == 5
        return [p["run_id"] for p in sorted(posts, key=_at)]
    assert got() == order
    second = sorted(_at(p) for p in _galleries(db))[1]
    db.add_scheduled_post(ids["text"]["run_id"], "fb_text", second.astimezone(UTC).isoformat(), [], status="pending")
    _pass(coord, NOW - timedelta(hours=5))
    assert got() == order and fg._day(second) not in {fg._day(_at(p)) for p in _galleries(db)}
    was = [p["due_at"] for p in _galleries(db)]
    _pass(coord, NOW - timedelta(hours=4))
    assert [p["due_at"] for p in _galleries(db)] == was         # and nothing moves without a reason


def test_an_unconfirmed_sensitive_post_makes_it_wait_and_says_nothing(world):
    """4: which day is safe is not known until that post is; that is no "no free day"."""
    db, ids, coord = world({"colossi": 0, "other": 40})
    with db._conn() as conn:
        conn.execute("UPDATE topics SET editorial_json = ?", (json.dumps({"sensitivity": ["a burial"]}),))
    _pass(coord, NOW)
    [post] = _galleries(db)
    said = len(coord.said)
    db.update_run(ids["other"]["run_id"], "publish_unknown")
    for hours in (0, 1, 30):
        _pass(coord, _at(post) + timedelta(hours=hours))
    [post] = _galleries(db)
    assert post["status"] == "pending" and coord.sent == [] and len(coord.said) == said
    db.update_run(ids["other"]["run_id"], "failed")
    with db._conn() as conn:
        conn.execute("DELETE FROM publications WHERE run_id = ?", (ids["other"]["run_id"],))
    later = _at(post) + timedelta(hours=31)
    _pass(coord, later)
    assert _at(_galleries(db)[0]) > later


def test_nothing_is_promised_that_is_not_booked(world, monkeypatch):
    db, ids, coord = world({"colossi": 0})
    monkeypatch.setattr(config, "CAROUSEL_DAYS", ["sun"])
    monkeypatch.setattr(fg, "LIMIT", timedelta(days=2))
    [car] = [p for p in db.list_scheduled_posts(("published",)) if p["kind"] == "carousel"]
    assert coord._gallery_words(car) == "" and _galleries(db) == []


@pytest.mark.parametrize("kept", [True, False])
def test_one_reading_of_the_switches_serves_a_whole_plan(bench, monkeypatch, kept):
    """5: the one reader takes the database; a plan's slots keep its answer."""
    plat._days(monkeypatch, WEEK, MIDWEEK)
    _flags(monkeypatch)
    db, ids = bench.build("reader", M.TODAY, M.TODAY_NOW)
    asked = []
    monkeypatch.setattr(post_schedule, "feed_posts_on", lambda d=None: asked.append(d) or kept)
    plan = pv.carousel_outlook(db, M.TODAY_NOW)["plan"]
    assert asked == [db]
    for slot in plan.values():
        reach = post_schedule.carousel_platforms(slot)
        assert ("facebook" in reach) == (not kept or slot.strftime("%a").lower() in MIDWEEK)
    assert asked == [db] and plan
    fg.Days(db, M.TODAY_NOW)
    assert asked[1:] and all(d is db for d in asked)


@pytest.mark.parametrize("change", ["another picture", "gone"])
def test_only_the_pictures_it_was_booked_with_go_out(world, change):
    """6: Facebook's own copies, byte for byte; never Instagram's slides, whose text says "swipe"."""
    from pathlib import Path
    db, ids, coord = world({"colossi": 0})
    _pass(coord, NOW)
    [post] = _galleries(db)
    assert len(post["detail"]["pictures"]) == 3
    copy = Path(post["files"][0]).parent.parent / "carousel_fb" / Path(post["files"][0]).name
    copy.write_bytes(b"other") if change == "another picture" else copy.unlink()
    _pass(coord, _at(post))
    [post] = _galleries(db)
    assert coord.sent == [] and post["status"] == "expired" and _needs(coord) == []
    assert ("no longer those" if change == "another picture" else "no longer on disk") in post["detail"]["reason"]


def test_without_facebooks_copies_none_is_booked(world):
    import shutil
    from pathlib import Path
    db, ids, coord = world({"colossi": 0})
    [car] = [p for p in db.list_scheduled_posts(("published",)) if p["kind"] == "carousel"]
    shutil.rmtree(Path(car["files"][0]).parent.parent / "carousel_fb")
    _pass(coord, NOW)
    assert _galleries(db) == [] and coord.sent == []


def test_a_retried_one_keeps_its_count_and_key_when_it_is_booked_again(world, monkeypatch):
    """7: it had lost both with its new booking, and its first key would have named the upload that failed."""
    db, ids, coord = world({"colossi": 0})
    _pass(coord, NOW)
    [post] = _galleries(db)
    db.update_scheduled_post(post["id"], "failed", detail=fg.failed({**post["detail"], "retries": 0}, "refused"))
    assert "booked again" in coord.retry_post(post["id"])
    monkeypatch.setattr(config, "CAROUSEL_DAYS", [])
    _pass(coord, NOW + timedelta(minutes=5))
    assert _galleries(db)[0]["status"] == "expired"
    monkeypatch.setattr(config, "CAROUSEL_DAYS", WEEK)
    _pass(coord, NOW + timedelta(minutes=10))
    [post] = _galleries(db)
    assert post["status"] == "pending" and post["detail"]["retries"] == 1 and "reason" not in post["detail"]
    _pass(coord, _at(post))
    assert [s["key"] for s in coord.sent] == [f"{post['run_id']}-carousel-1-owed-retry1"]


@pytest.mark.parametrize("where", ["checks", "claim"])
def test_a_database_that_cannot_be_read_at_its_slot_is_not_final(world, monkeypatch, where):
    import sqlite3
    db, ids, coord = world({"colossi": 0})
    _pass(coord, NOW)
    slot = _at(_galleries(db)[0])

    def locked(*a, **k):
        raise sqlite3.OperationalError("database is locked")
    with monkeypatch.context() as m:
        if where == "checks":
            m.setattr(coord, "_binding_problem", locked)
        else:
            m.setattr(fg, "not_now", locked)
        _pass(coord, slot)
    assert _galleries(db)[0]["status"] == "pending" and coord.sent == [] and _needs(coord) == []
    _pass(coord, slot + timedelta(minutes=1))
    assert len(coord.sent) == 1 and _galleries(db)[0]["status"] == "published"


def test_a_gallerys_figures_say_nothing_of_a_carousels_time(world, monkeypatch):
    from src import audience
    db, ids, coord = world({f"e{i}": i for i in range(1, 9)})
    with db._conn() as conn:        # four at one time of day, four at another
        for i in range(5, 9):
            conn.execute("UPDATE publications SET created_at = ? WHERE run_id = ?", (
                (NOW - timedelta(days=i, hours=5)).astimezone(UTC).isoformat(), ids[f"e{i}"]["run_id"]))
    rows = [(ids[f"e{i}"]["run_id"], "facebook_carousel", {
        "measured": True, "views": 100 * i, "reach": 100 * i, "avg_s": None, "likes": 1, "comments": 0, "shares": 0,
        "saves": 0}) for i in range(1, 9)]
    monkeypatch.setattr(audience, "first_day", lambda d: rows)
    assert audience.star_slots(db)["carousel"] == {"measured": 4}
    for i in range(1, 5):
        run = ids[f"e{i}"]["run_id"]
        db.record_publication(f"e{i}", run, fg.CHANNEL, "published",
                              {"platforms": ["facebook"], "request_id": f"{run}-carousel-1-owed"})
    assert audience.star_slots(db)["carousel"] == {"measured": 0}


# ------------------------------------------------------------------ second review: what passes, and what is one's own

@pytest.mark.parametrize("where", ["checks", "claim", "planning"])
def test_a_picture_another_program_has_open_is_not_final(world, monkeypatch, where):
    from pathlib import Path
    db, ids, coord = world({"colossi": 0})
    if where != "planning":
        _pass(coord, NOW)
    real, reads = Path.read_bytes, []

    def locked(self):
        if self.parent.name == "carousel_fb":
            reads.append(self)
            if where != "claim" or len(reads) > 3:      # its three pictures are read for the checks, then once more
                raise PermissionError(13, "in use by another process")
        return real(self)
    slot = NOW if where == "planning" else _at(_galleries(db)[0])
    with monkeypatch.context() as m:
        m.setattr(Path, "read_bytes", locked)
        _pass(coord, slot)
    assert reads and coord.sent == [] and coord.said[1:] == [] and _needs(coord) == []
    assert [p["status"] for p in _galleries(db)] == ([] if where == "planning" else ["pending"])
    _pass(coord, slot + timedelta(minutes=1))
    assert [p["status"] for p in _galleries(db)] == ["pending" if where == "planning" else "published"]


@pytest.mark.parametrize("fault", ["records", "checks"])
def test_one_broken_episode_stops_no_other_and_is_said_once(world, monkeypatch, fault):
    db, ids, coord = world({"bad": 2, "good": 1})
    bad = ids["bad"]["run_id"]
    name, real = ("sent_at", fg.sent_at) if fault == "records" else ("refusal", fg.refusal)

    def broken(first, second, *a, **k):
        if bad in (second, second.get("run_id") if isinstance(second, dict) else ""):
            raise KeyError("a field that is missing")
        return real(first, second, *a, **k)
    monkeypatch.setattr(fg, name, broken)
    for minutes in range(3):
        _pass(coord, NOW + timedelta(minutes=minutes))
    del coord.__dict__["_galleries_refused"]
    _pass(coord, NOW + timedelta(minutes=9))
    assert [p["run_id"] for p in _galleries(db)] == [ids["good"]["run_id"]]
    told = [t for _, t, _, _ in coord.said if "Facebook gets no gallery" in t]
    assert len(told) == 1 and "could not be planned" in told[0] and _needs(coord) == []


def test_photos_that_repeat_another_post_are_said_once(world, monkeypatch):
    db, ids, coord = world({"colossi": 0})
    monkeypatch.setattr(fg, "_repeats", lambda c, run: "its photo of the hall was in another Facebook post")
    for minutes in range(3):
        _pass(coord, NOW + timedelta(minutes=minutes))
    [told] = [t for _, t, _, _ in coord.said]
    assert "Facebook gets no gallery: its photo of the hall" in told and _galleries(db) == []


def test_after_a_pause_an_overdue_reel_moved_in_the_same_pass_keeps_its_new_slot(world, monkeypatch):
    """Posting was paused over a sensitive Reel's slot and into the gallery's. The first pass afterwards plans the
    gallery while the Reel still stands on its old day, then moves that Reel to today, and comes to the gallery."""
    db, ids, coord = world({"colossi": 4, "other": 40})
    with db._conn() as conn:
        conn.execute("UPDATE topics SET editorial_json = ?", (json.dumps({"sensitivity": ["a burial"]}),))
    _pass(coord, NOW)
    slot = _at(_galleries(db)[0])
    gap = timedelta(days=config.SENSITIVE_TOPIC_GAP_DAYS + 1)
    run = ids["other"]["run_id"]
    db.update_run(run, "scheduled")
    _reel_of(db, ids["other"], slot - gap)
    with db._conn() as conn:       # nothing of it is out: it has not posted yet
        conn.execute("DELETE FROM scheduled_posts WHERE run_id = ? AND NOT (kind = 'reel' AND status = 'pending')",
                     (run,))
        conn.execute("DELETE FROM publications WHERE run_id = ?", (run,))
    new, seen = slot + timedelta(hours=1), []

    def moved(post, _run, now):
        seen.append(set(coord._galleries_ready))
        with db._conn() as conn:
            conn.execute("UPDATE scheduled_posts SET due_at = ? WHERE id = ?", (new.astimezone(UTC).isoformat(),
                                                                               post["id"]))
    monkeypatch.setattr(coord, "_reschedule", moved)
    _pass(coord, slot)
    [post] = _galleries(db)
    assert seen == [{post["id"]}]                        # it was planned for this pass before the Reel moved
    assert coord.sent == [] and post["status"] == "pending" and _at(post) == slot
    assert db.topic_problem(db.get_run(run)["topic_id"], new, run_id=run, spacing_only=True) == ""
    _pass(coord, slot + timedelta(minutes=1))
    assert (fg._day(_at(_galleries(db)[0])) - fg._day(new)).days > config.SENSITIVE_TOPIC_GAP_DAYS
