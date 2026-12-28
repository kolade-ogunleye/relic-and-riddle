"""A post at the operator's own day and time (rc93, src/own_time.py): the words that are read, what a time does to the
plan, that it is booked and posted once under every path, that its Undo restores every row, and that a booking that
moves another episode's carousel says so."""
import json
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import test_post_schedule as slots
import test_qf73_topic_bank as qf73
import test_rc92_replies as replies

import main
from src import audience, cadence, config, control, fb_text_post, message_table, own_time, post_schedule, posting_view

coord = slots.coord                  # one approved run (r1), nothing booked
rig = replies.rig                    # the bot with a review open
sensitive_db = qf73.sensitive_db     # sensitive topics 0 (r0) and 1 (r1), a plain one, 2 (r2)
carousel_week = qf73.carousel_week   # r0's and r2's Reels posted Monday 19:00, both carousels wait
ALBERTA = ZoneInfo("America/Edmonton")
et = slots.et
NOW = datetime(2026, 12, 25, 19, 10, tzinfo=UTC)   # Friday 13:10 in Alberta


@pytest.fixture(autouse=True)
def alberta(monkeypatch):
    for name, value in (("TIMEZONE", "America/Edmonton"), ("POST_TIMEZONE", "America/New_York"),
                        ("REEL_POST_TIMES", ["12:00", "19:00"]), ("YOUTUBE_SHORTS", False), ("TIKTOK_POSTS", False)):
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr("src.publisher.attempted_platforms", lambda documentary=False: ["facebook", "instagram"])


# ------------------------------------------------------------------ reading a time
@pytest.mark.parametrize("words, day, clock", [
    ("tomorrow 15:30", 26, "15:30"), ("Sat 9 am", 26, "09:00"), ("26 Dec 18:00", 26, "18:00"),
    ("18:00 on 26 december", 26, "18:00"), ("Dec 27th at 6 PM", 27, "18:00"), ("today 23:15", 25, "23:15"),
    ("21:00", 25, "21:00"),
    ("Friday 14:00", 25, "14:00"), ("fri 9:00", 32, "09:00"), ("2026-12-28 07:05", 28, "07:05"),
    ("Mon 28 Dec 12 am", 28, "00:00"),
    ("sunday noon", 27, "12:00"),
    ("midnight", 26, "00:00"), ("Sat midnight", 27, "00:00"), ("31 Dec midnight", 32, "00:00"),
    ("26 Dec 18:00 ABT", 26, "18:00"),
    ("in 1 hour", 25, "14:10"), ("in 90 min", 25, "14:40"), ("in 2 days", 27, "13:10"), ("2 Jan 18:00", 33, "18:00")])
def test_plain_words_are_read_in_alberta_time(words, day, clock):
    at = own_time.read(words, NOW)
    assert at.tzinfo is not None and at.utcoffset() == timedelta(hours=-6)
    assert (at.date(), f"{at:%H:%M}") == (date(2026, 12, 1) + timedelta(days=day - 1), clock)


@pytest.mark.parametrize("words", ["", "soon", "tomorrow", "9", "Sat", "25:00", "13 pm", "26 Dec 18:00 or 19:00",
                                   "next Sat 9 am", "3/1 18:00", "31 Feb 10:00", "Dec 18:00", "26 Dec", "0 am",
                                   "tomorrow 15:30 maybe"])
def test_words_that_are_not_clear_are_refused(words):
    with pytest.raises(ValueError, match="can't read that"):
        own_time.read(words, NOW)


def test_a_weekday_that_is_not_that_date_is_refused():
    with pytest.raises(ValueError, match="26 December is a Saturday, not a Sunday"):
        own_time.read("Sunday 26 Dec 18:00", NOW)


def test_alberta_has_one_offset_all_year():
    for month in (1, 7):
        at = own_time.read(f"2027-{month:02d}-10 18:00", NOW)
        assert at.astimezone(UTC).hour == 0   # 18:00 is 00:00 UTC in January and in July


# ------------------------------------------------------------------ the page and its times
def _booked(coord, now, run="r1"):
    coord.schedule_run(run, now=now)
    return next(p for p in coord.db.list_scheduled_posts(run_id=run) if p["kind"] == "reel")


def _page(db, ref, now, command="v2.time", rest="", actions=None):
    return own_time.answer(db, command, ref + (f":{rest}" if rest else ""), actions or {}, now)


def _data(buttons, words):
    return next(b["callback_data"] for row in buttons for b in row if words in b["text"])


def _confirm(db, ref, words, now, actions=None):
    """Types `words`, taps Yes. (the question, the answer, the Yes button's data)"""
    text, buttons = _page(db, ref, now, "v2.timeat", words)
    data = _data(buttons, "✅ Yes")
    said, _ = _page(db, ref, now, *data.split(f":{ref}:")[:1], data.split(f":{ref}:")[1], actions)
    return text, said, data


def _due(db, post):
    posts = db.list_scheduled_posts(("pending", "waiting", "published"))
    return next(p["due_at"] for p in posts if p["id"] == post["id"])


TUESDAY = et(2026, 12, 29, 8)   # 06:00 in Alberta; the day's Reel time is 12:00 or 19:00 Eastern


def test_the_card_offers_instantly_and_the_next_four_free_times(coord):
    post = _booked(coord, TUESDAY)
    text, buttons = _page(coord.db, f"b{post['id']}", TUESDAY)
    labels = [b["text"] for row in buttons for b in row]
    assert labels[0] == "⚡ Instantly" and labels[-2:] == ["Later times ▶", "← Back"] and len(buttons) == 7
    assert buttons[0][0]["callback_data"].startswith("postnowask:")   # the existing confirmation
    booked = datetime.fromisoformat(post["due_at"])
    for label, row in zip(labels[1:5], buttons[1:5], strict=True):
        at = datetime.fromtimestamp(int(row[0]["callback_data"].rpartition(":")[2]) * 60, UTC)
        assert at == post_schedule.reel_time(at.astimezone(post_schedule.tz()).date()) and at != booked
        assert label == f"{at.astimezone(ALBERTA):%a %d · %H:%M}" and len(label) <= 28
    first = datetime.fromtimestamp(int(buttons[1][0]["callback_data"].rpartition(":")[2]) * 60, UTC)
    there, here = first.astimezone(post_schedule.tz()), first.astimezone(ALBERTA)
    assert f"{there:%H:%M} in New York is {here:%H:%M} ABT" in text
    assert "⭐" not in " ".join(labels) and "No star yet: 0 of 5 posts measured." in text
    _, later = _page(coord.db, f"b{post['id']}", TUESDAY, rest="1")
    labels = [b["text"] for row in later for b in row]
    assert labels[4:] == ["⌨️ Own time", "◀ Earlier times", "Later times ▶", "← Back"]

    def times(rows):
        return [int(b["callback_data"].rpartition(":")[2]) for row in rows for b in row if ":" in b["text"]]
    assert len(times(later)) == 4 and min(times(later)) > max(times(buttons))
    _, last = _page(coord.db, f"b{post['id']}", TUESDAY, rest="999")   # past the end: the last page
    assert "Later times" not in str(last) and "Earlier times" in str(last)
    assert max(times(last)) * 60 < (TUESDAY + own_time.FARTHEST + timedelta(days=2)).timestamp()


def _measured(db, n, hour, reach, kind="reel", **more):
    """A post of `kind` on day n at `hour` Eastern, with its figures of one day later."""
    run = f"{kind}{hour}_{n}"
    db.create_run(run, "01_topic")
    db.record_publication("01_topic", run, "upload-post" + (":carousel" if kind == "carousel" else ""), "published", {})
    label = "instagram" + ("_carousel" if kind == "carousel" else "")
    with db._conn() as conn:
        conn.execute("UPDATE publications SET created_at = ? WHERE run_id = ?",
                     ((et(2026, 11, 1, hour, 3) + timedelta(days=n)).astimezone(UTC).isoformat(), run))
        conn.execute("INSERT INTO audience_metrics (run_id, platform, snapshot, source, fetched_at, metrics_json) "
                     "VALUES (?, ?, '1d', 'graph', '2026-12-01', ?)",
                     (run, label, json.dumps({"reach": reach, "views": 1000, **more})))


def test_a_star_needs_five_posts_on_both_sides_and_a_lead_no_single_post_makes(db):
    audience.ensure_schema(db)
    for n in range(4):
        _measured(db, n, 12, 100)
        _measured(db, n, 19, 140)
    assert audience.star_slots(db)["reel"] == {"measured": 4}
    _measured(db, 4, 12, 100)
    _measured(db, 4, 19, 140)
    star = audience.star_slots(db)["reel"]
    assert (star["clock"], star["day"], star["posts"], round(star["reach"], 2)) == ("19:00", "", 5, 1.4)
    assert audience.star_slots(db)["carousel"] == {"measured": 0}      # Reels say nothing about carousels
    starred, line = own_time._star(db, "reel")
    assert starred(et(2026, 12, 26, 19)) and not starred(et(2026, 12, 26, 12))
    assert line == ("⭐ Evening posts did better so far: they reached 1.4x as many people, 5 posts. "
                    "The topic matters too.")
    assert own_time._star(db, "carousel")[1] == "No star yet: 0 of 5 posts measured."


@pytest.mark.parametrize("evening", [[110] * 5, [100, 100, 100, 9000, 9000], [100, 100, 130, 130, 9000]])
def test_no_star_for_a_small_lead_or_one_that_rests_on_the_best_post(db, evening):
    audience.ensure_schema(db)
    for n, reach in enumerate(evening):
        _measured(db, n, 12, 100)
        _measured(db, n, 19, reach)
    assert audience.star_slots(db)["reel"] == {"measured": 5}
    assert own_time._star(db, "reel")[1] == "No star: no time did clearly better so far."


def test_figures_that_are_not_there_yet_earn_no_star(db):
    audience.ensure_schema(db)
    for n in range(6):   # three of the morning's posts have only zeros: not measured yet
        _measured(db, n, 8, 0 if n < 3 else 100, "carousel", **({"views": 0, "likes": 0} if n < 3 else {}))
    for n in range(5):
        _measured(db, n, 15, 100, "carousel")
    assert audience.star_slots(db)["carousel"] == {"measured": 3}
    for n in range(6, 8):   # nobody saw it, and the platform reported other figures: that is a measurement
        _measured(db, n, 8, None, "carousel", views=0, likes=2)
    assert audience.star_slots(db)["carousel"].get("measured", 5) == 5


def test_reach_alone_is_not_the_score(db):
    audience.ensure_schema(db)
    for n in range(5):   # twice the reach, but fewer sent or kept and less watched
        _measured(db, n, 12, 100, shares=20, saves=10, ig_reels_avg_watch_time=9000)
        _measured(db, n, 19, 200, shares=10, saves=5, ig_reels_avg_watch_time=8000)
    assert audience.star_slots(db)["reel"].get("clock") != "19:00"


def test_a_weekday_is_starred_only_where_the_time_alone_shows_nothing(db):
    audience.ensure_schema(db)
    for n in range(35):   # November 2026 begins on a Sunday
        _measured(db, n, 19, 200 if n % 7 == 6 else 100)
        _measured(db, n, 12, 100)
    star = audience.star_slots(db)["reel"]
    assert (star["clock"], star["day"], star["posts"]) == ("19:00", "sat", 5)
    assert own_time._star(db, "reel")[1].startswith("⭐ Saturday evening posts did better so far")


def test_the_star_stands_on_the_button_and_its_line_above(coord):
    db, post = coord.db, _booked(coord, TUESDAY)
    db.set_setting(audience.STARS, json.dumps({"reel": {"clock": "19:00", "day": "", "reach": 1.4, "posts": 9}}))
    text, buttons = _page(db, f"b{post['id']}", TUESDAY)
    labels = [b["text"] for row in buttons for b in row]
    assert "Evening posts did better so far" in text and "best" not in text
    assert [x.startswith("⭐ ") for x in labels[1:5]] == [x.endswith("18:00") for x in labels[1:5]]
    assert any(x.startswith("⭐ ") for x in labels) and max(map(len, labels)) <= 28


def test_a_past_near_or_far_time_is_refused_and_nothing_changes(coord):
    post = _booked(coord, TUESDAY)
    for words, why in (("today 5:00", "in the past"), ("in 5 min", "less than 10 minutes away"),
                       ("2027-06-01 10:00", "more than 60 days away"), ("whenever", "read that as a day")):
        text, buttons = _page(coord.db, f"b{post['id']}", TUESDAY, "v2.timeat", words)
        assert why.replace("'", "&#x27;") in text and "Nothing was changed" in text
        assert not any("timeok" in b["callback_data"] for row in buttons for b in row)
        waiting = json.loads(coord.db.get_setting("awaiting_reply"))
        assert waiting[0] == own_time.WAIT and waiting[2] == f"b{post['id']}"   # it can be typed again at once
    assert _due(coord.db, post) == post["due_at"]


def test_the_question_says_the_day_and_what_it_changes_and_yes_books_it_once(coord):
    db = coord.db
    post = _booked(coord, TUESDAY)
    ref = f"b{post['id']}"
    text, said, yes = _confirm(db, ref, "Thu 31 Dec 5:00", TUESDAY)
    assert "Thursday 31 December, 05:00 ABT" in text
    assert "It leaves today" in text and "The next episode can take" in text
    assert "It is extra" in text and "Its carousel goes out" in text
    assert "Booked: it goes out <b>Thursday 31 December, 05:00 ABT</b>" in said and "your own time" in said
    at = datetime(2026, 12, 31, 5, tzinfo=ALBERTA).astimezone(UTC).isoformat()
    assert _due(db, post) == at
    again, _ = _page(db, ref, TUESDAY, "v2.timeok", yes.split(f":{ref}:")[1])   # a second tap, a second device
    assert "Your first tap was taken" in again and "Not booked" not in again and _due(db, post) == at


def test_a_yes_for_a_booking_that_changed_meanwhile_does_nothing(coord):
    db, post = coord.db, _booked(coord, TUESDAY)
    ref = f"b{post['id']}"
    _, buttons = _page(db, ref, TUESDAY, "v2.timeat", "Thu 31 Dec 5:00")
    yes = _data(buttons, "✅ Yes").split(f":{ref}:")[1]
    moved = (datetime.fromisoformat(post["due_at"]) + timedelta(days=3)).isoformat()
    db.update_scheduled_post(post["id"], "pending", due_at=moved)
    said, _ = _page(db, ref, TUESDAY, "v2.timeok", yes)
    assert "Not booked" in said and "changed since you confirmed" in said and _due(db, post) == moved


def _other_reel(db, at, topic="02_topic", run="r9"):
    db.create_run(run, topic)
    return db.add_scheduled_post(run, "reel", at.astimezone(UTC).isoformat(), [])


def test_a_free_time_taken_meanwhile_is_refused_at_the_tap_and_at_the_yes(coord):
    db, post = coord.db, _booked(coord, TUESDAY)
    ref = f"b{post['id']}"
    _, buttons = _page(db, ref, TUESDAY)
    data = buttons[1][0]["callback_data"]
    slot = datetime.fromtimestamp(int(data.rpartition(":")[2]) * 60, UTC)
    _, asked = _page(db, ref, TUESDAY, "v2.timeat", data.rpartition(":")[2])
    _other_reel(db, slot)
    text, again = _page(db, ref, TUESDAY, "v2.timeat", data.rpartition(":")[2])
    assert "taken meanwhile" in text and data not in [b["callback_data"] for row in again for b in row]
    text, again = _page(db, ref, TUESDAY, "v2.timeok", _data(asked, "✅ Yes").split(f":{ref}:")[1])
    assert "Not booked" in text and "⚡ Instantly" in str(again) and _due(db, post) == post["due_at"]
    with pytest.raises(ValueError, match="taken meanwhile"):   # and under the lock itself
        own_time.move(db, own_time._target(db, ref), slot)


# ------------------------------------------------------------------ the plan beside it
def test_an_own_time_is_extra_unless_it_is_beside_the_days_time(coord):
    db, day = coord.db, date(2026, 12, 30)
    plan = post_schedule.reel_time(day)

    def taken(at):
        due = at.astimezone(UTC).isoformat()
        return post_schedule.booked_reel_days([{"kind": "reel", "due_at": due, "detail": {"own_time": due}}])
    assert taken(plan - timedelta(hours=5)) == set()
    assert taken(plan - timedelta(minutes=90)) == {day}
    moved = {"kind": "reel", "due_at": (plan - timedelta(hours=5)).isoformat(), "detail": {"own_time": "2026-12-01"}}
    assert post_schedule.booked_reel_days([moved]) == {day}         # moved since by anything else: an ordinary one
    due = (plan - timedelta(hours=5)).astimezone(UTC).isoformat()
    _other_reel(db, plan - timedelta(hours=5))
    with db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET detail_json = ?", (json.dumps({"own_time": due}),))
    res = coord.schedule_run("r1", now=plan - timedelta(hours=6))   # the day's own Reel is still booked that day
    assert datetime.fromisoformat(res["scheduled_for"]) == plan
    from src.topic_policy import selection_problem
    seen = []
    real = cadence.taken
    try:
        cadence.taken = lambda c, posts, topic="": seen.append(posts) or real(c, posts, topic)
        with db._conn() as conn:
            selection_problem(conn, db.get_topic_by_id("03_topic"), plan - timedelta(hours=6))
    finally:
        cadence.taken = real
    assert any((p["detail"] or {}).get("own_time") for p in seen[0])


def test_two_a_day_an_own_time_between_them_leaves_both(coord, monkeypatch):
    db, day = coord.db, date(2026, 12, 30)
    monkeypatch.setattr(cadence, "two", lambda source: True)
    first, last = post_schedule.day_slots(day)
    post = _booked(coord, TUESDAY)
    own_time.move(db, own_time._target(db, f"b{post['id']}"), first + timedelta(hours=3))
    now = first - timedelta(hours=1)
    held = cadence.taken(db, db.list_scheduled_posts(("pending",)))
    assert post_schedule.free_slot(day, now, held) == first
    assert post_schedule.free_slot(day, first, held) == last
    target = own_time._target(db, f"b{post['id']}")
    own_time.move(db, target, last)                                 # exactly at a time of the plan: an ordinary Reel
    kept = next(p for p in db.list_scheduled_posts(("pending",)) if p["id"] == post["id"])
    assert post_schedule.own_at(kept) is None
    assert "It counts as one of that day's Reels." in own_time._effects(db, target, last, now)


def test_a_reel_near_another_one_says_how_near(coord):
    db, post = coord.db, _booked(coord, TUESDAY)
    at = datetime(2026, 12, 31, 9, tzinfo=ALBERTA)
    _other_reel(db, at + timedelta(minutes=40))
    text, _ = _page(db, f"b{post['id']}", TUESDAY, "v2.timeat", "Thu 31 Dec 9:00")
    assert "Only 40 min from the Topic 2 Reel, Thu 31 Dec 09:40" in text


# ------------------------------------------------------------------ never twice
@pytest.mark.parametrize("status", ["publishing", "published", "publish_unknown"])
def test_a_reel_going_out_is_never_moved(coord, status):
    db, post = coord.db, _booked(coord, TUESDAY)
    target = own_time._target(db, f"b{post['id']}")
    db.update_run("r1", status)
    assert own_time.move(db, target, TUESDAY + timedelta(days=2)) is False      # the write itself
    assert "Nothing was changed" in _page(db, f"b{post['id']}", TUESDAY)[0]     # and its old button
    assert _due(db, post) == post["due_at"]


def test_a_reel_moved_while_its_slot_runs_its_checks_is_posted_at_its_new_time_only(coord, monkeypatch):
    """The pass read the booking due; the operator moves it during the release checks. The claim asks for the time
    the pass read, so nothing is uploaded, and the booking is left as it was moved."""
    db, post = coord.db, _booked(coord, TUESDAY)
    due, new = datetime.fromisoformat(post["due_at"]), datetime(2026, 12, 31, 5, tzinfo=ALBERTA)
    uploads = []
    monkeypatch.setattr(coord.publisher, "build_envelope", lambda *a, **k: {"metadata": {}})
    monkeypatch.setattr(coord.publisher, "publish_reel", lambda *a, **k: uploads.append(1) or {"status": "published"})
    monkeypatch.setattr(coord, "_require_release",
                        lambda *a, **k: own_time.move(db, own_time._target(db, f"b{post['id']}"), new))
    coord.post_due(now=due + timedelta(minutes=1))
    kept = next(p for p in db.list_scheduled_posts(("pending",)) if p["id"] == post["id"])
    assert uploads == [] and kept["due_at"] == new.astimezone(UTC).isoformat() and post_schedule.own_at(kept)
    assert db.get_run("r1")["status"] == "scheduled" and not any("not posted yet" in str(a) for a in coord.alerts)


def test_a_carousel_moved_while_it_is_prepared_is_not_claimed(carousel_week):
    db, monday = carousel_week.db, carousel_week.monday
    read = qf73._carousel(db, "r0")                                  # as the slot's pass read it
    own_time.move(db, own_time._target(db, f"b{read['id']}"), _at(monday, 4, 7))
    with carousel_week._photo_claim(read) as claimed:
        assert not claimed
    assert qf73._carousel(db, "r0")["status"] == "waiting" and post_schedule.own_at(qf73._carousel(db, "r0"))


def test_an_own_time_posts_once_after_a_restart_and_says_it_was_extra(coord, monkeypatch):
    db, post = coord.db, _booked(coord, TUESDAY)
    at = datetime(2026, 12, 31, 5, tzinfo=ALBERTA)
    own_time.move(db, own_time._target(db, f"b{post['id']}"), at)
    again = main.PipelineCoordinator(db, schedule_posts=True)       # the bot started again
    again._alert = lambda *a, **k: None
    posted = []

    def publish_run(run_id, dry_run=False, previous_status="queued"):
        posted.append(run_id)
        db.update_run(run_id, "published")
        return {"status": "published"}
    monkeypatch.setattr(again, "publish_run", publish_run)
    again.post_due(now=datetime.fromisoformat(post["due_at"]) + timedelta(minutes=1))
    assert posted == []                                             # not at the time it left
    for minutes in (1, 2):
        again.post_due(now=at + timedelta(minutes=minutes))
    assert posted == ["r1"]
    done = next(p for p in db.list_scheduled_posts(("published",)) if p["id"] == post["id"])
    assert post_schedule.booked_reel_days([done]) == set()          # the day's own time still reads free


# ------------------------------------------------------------------ undo
def test_undo_restores_every_row_and_goes_away_when_anything_else_moved_it(coord):
    db, post = coord.db, _booked(coord, TUESDAY)
    reel = datetime.fromisoformat(post["due_at"])
    db.add_scheduled_post("r1", "tiktok", post_schedule.tiktok_time(reel).isoformat(), [])
    db.update_scheduled_post(post["id"], "pending", detail={"held": "x"})

    def rows():
        with db._conn() as conn:
            return [tuple(r) for r in conn.execute("SELECT id, status, due_at, detail_json, files_json "
                                                   "FROM scheduled_posts ORDER BY id")]
    before, ref = rows(), f"b{post['id']}"
    at = datetime(2026, 12, 31, 5, tzinfo=ALBERTA)
    _confirm(db, ref, "Thu 31 Dec 5:00", TUESDAY)
    assert own_time._said(datetime(2026, 12, 27, tzinfo=ALBERTA)).endswith("00:00 ABT (the night after Saturday)")
    tiktok = next(p for p in db.list_scheduled_posts(("pending",)) if p["kind"] == "tiktok")
    assert datetime.fromisoformat(tiktok["due_at"]) == post_schedule.tiktok_time(at)
    _, buttons = posting_view.posting_episode(db, "r1")
    undo = _data(buttons, "↩️ Undo")
    said, buttons = _page(db, ref, TUESDAY, "v2.timeundo", undo.rpartition(":")[2])
    assert "Undone: it goes out" in said and rows() == before and "timeundo" not in str(buttons)
    said, _ = _page(db, ref, TUESDAY, "v2.timeundo", undo.rpartition(":")[2])   # tapped twice
    assert "Nothing was changed" in said and rows() == before


def test_undo_is_refused_once_another_reel_has_the_earlier_time_or_it_passed(coord):
    db, post = coord.db, _booked(coord, TUESDAY)
    ref, slot = f"b{post['id']}", datetime.fromisoformat(post["due_at"])
    _, buttons = _confirm(db, ref, "Thu 31 Dec 5:00", TUESDAY)[1:]
    target = own_time._target(db, ref)
    assert "has passed" in own_time.undo(db, target, None, slot)
    _other_reel(db, slot)
    assert "another Reel has its earlier time" in own_time.undo(db, target, None, TUESDAY)
    assert _due(db, post) == datetime(2026, 12, 31, 5, tzinfo=ALBERTA).astimezone(UTC).isoformat()


def test_a_finished_run_is_booked_at_an_own_time_and_undo_unbooks_it(coord, monkeypatch):
    db = coord.db
    db.update_run("r1", "simulated")
    monkeypatch.setattr("src.control._promotion_problem", lambda run, db=None: None)
    ref = f"e{db.run_key('r1')}"
    _, page = posting_view.posting_episode(db, "r1")
    assert _data(page, "🕐 Post at another time") == f"v2.time:{ref}"
    actions = {"promote": coord.promote_run, "cancelpost": coord.cancel_post}
    text, said, yes = _confirm(db, ref, "Thu 31 Dec 5:00", TUESDAY, actions)
    assert "It is extra" in text and "Its carousel goes out" in text and "Booked: it goes out" in said
    posts = {p["kind"]: p for p in db.list_scheduled_posts(run_id="r1")}
    assert set(posts) == {"reel", "carousel"} and post_schedule.own_at(posts["reel"])
    again, _ = _page(db, ref, TUESDAY, "v2.timeok", yes.split(f":{ref}:")[1], actions)
    assert "Nothing was changed" in again and len(db.list_scheduled_posts(run_id="r1")) == 2
    _, page = posting_view.posting_episode(db, "r1")
    undo = _data(page, "↩️ Undo")
    _page(db, f"b{posts['reel']['id']}", TUESDAY, "v2.timeundo", undo.rpartition(":")[2], actions)
    assert db.list_scheduled_posts(run_id="r1") == [] and db.get_run("r1")["status"] == "simulated"
    assert not db.get_setting(main.PROMOTED_PREFIX + "r1")


# ------------------------------------------------------------------ the carousel, and the clear-day rule
def _files(db, tmp_path):
    for run in ("r0", "r2"):
        (tmp_path / run / "m.mp4").write_bytes(b"0")


def _at(monday, days, hour, minute=0):
    return (monday + timedelta(days=days)).replace(hour=hour, minute=minute, second=0)


def _run_passes(week, start, hours):
    for n in range(int(hours * 6)):
        week.slot_now = start + timedelta(minutes=10 * n)
        week._post_carousel_if_due(week.slot_now)


def test_a_carousel_posts_at_its_own_time_and_leaves_the_days_slot_to_the_next(carousel_week, tmp_path):
    db, monday = carousel_week.db, carousel_week.monday
    _files(db, tmp_path)
    r0, own = qf73._carousel(db, "r0"), _at(monday, 3, 7)            # Thursday 07:00, the day's slot is at 12:00
    now, words = monday + timedelta(hours=1), f"{own.astimezone(ALBERTA):%d %b %Y %H:%M}"
    text, said, _ = _confirm(db, f"b{r0['id']}", words, now)
    assert "Booked" in said and "Subject 2 carousel gets a slot, Thu 09 May" in text   # r2's comes forward: said
    plan = posting_view.carousel_outlook(db, now)["plan"]
    slot = post_schedule.carousel_time(own.date())
    assert plan[r0["id"]] == own and plan[qf73._carousel(db, "r2")["id"]] == slot
    post, sent = carousel_week._post_photos, {}

    def post_photos(booking, run, kind, platforms=("instagram", "facebook")):
        sent[booking["run_id"]] = list(platforms)
        return post(booking, run, kind)
    carousel_week._post_photos = post_photos
    _run_passes(carousel_week, own - timedelta(minutes=30), 14)
    assert sent == {"r0": ["instagram", "facebook"], "r2": ["instagram"]}   # one Facebook picture post a day
    assert [run for run, _ in carousel_week.posted] == ["r0", "r2"]
    assert carousel_week.db.get_setting("carousel_posted_on") == own.date().isoformat()   # r2's slot's own mark


def test_facebook_gets_one_picture_post_a_day_whichever_carousel_is_first(carousel_week, tmp_path):
    db, monday = carousel_week.db, carousel_week.monday
    r0, r2 = (qf73._carousel(db, r)["id"] for r in ("r0", "r2"))
    slot = post_schedule.carousel_time((monday + timedelta(days=3)).date())
    for own, first in ((slot - timedelta(hours=3), r0), (slot + timedelta(hours=3), r2)):
        own_time.move(db, own_time._target(db, f"b{r0}"), own)
        plan = posting_view.carousel_outlook(db, monday + timedelta(hours=1))["plan"]
        for pid in (r0, r2):
            sent = post_schedule.carousel_platforms(plan[pid])
            assert ("facebook" in sent) == (pid == first), (own, pid)


def test_a_carousel_whose_own_time_passed_is_in_the_plan_again(carousel_week):
    db, monday = carousel_week.db, carousel_week.monday
    r0 = qf73._carousel(db, "r0")
    own_time.move(db, own_time._target(db, f"b{r0['id']}"), _at(monday, 3, 1))
    late = _at(monday, 3, 5)                                         # the bot was off from 01:00 to 05:00
    slot = post_schedule.carousel_time(late.date())
    assert posting_view.carousel_outlook(db, late)["plan"][r0["id"]] == slot
    carousel_week.slot_now = slot + timedelta(minutes=1)
    carousel_week._post_carousel_if_due(carousel_week.slot_now)
    assert [run for run, _ in carousel_week.posted] == ["r0"]


def test_a_carousel_never_goes_before_its_reel(coord):
    db, post = coord.db, _booked(coord, TUESDAY)
    car = next(p for p in db.list_scheduled_posts(("waiting",)))
    reel = datetime.fromisoformat(post["due_at"])
    before = (reel - timedelta(hours=1)).astimezone(ALBERTA)
    text, _ = _page(db, f"b{car['id']}", TUESDAY, "v2.timeat", f"{before:%d %b %H:%M}")
    assert "Its Reel goes out" in text and "The carousel can follow it from" in text
    own_time.move(db, own_time._target(db, f"b{car['id']}"), reel + timedelta(hours=3))
    db.update_scheduled_post(post["id"], "pending", due_at=(reel + timedelta(days=1)).isoformat())   # its Reel moved on
    at = posting_view.carousel_outlook(db, TUESDAY)["plan"][car["id"]]
    assert at >= reel + timedelta(days=1) + post_schedule.carousel_gap()


@pytest.mark.parametrize("late, slot", [(25, 55), (300, None)])
def test_a_late_reel_keeps_its_carousel_waiting_and_a_very_late_one_says_where_it_went(
        carousel_week, tmp_path, monkeypatch, late, slot):
    """The Reel goes out `late` minutes after its time; its carousel's own time was 40 minutes after that time."""
    db, base = carousel_week.db, carousel_week.monday - timedelta(minutes=1)
    said = []
    monkeypatch.setattr(main, "_notice", lambda owner, text, **item: said.append((item["key"], text)) or True)
    db.update_scheduled_post(qf73._carousel(db, "r2")["id"], "cancelled")
    reel = next(p for p in db.list_scheduled_posts(("published",), run_id="r0") if p["kind"] == "reel")
    with db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET status = 'pending', detail_json = NULL WHERE id = ?", (reel["id"],))
        conn.execute("DELETE FROM publications WHERE run_id = 'r0'")
    db.update_run("r0", "scheduled")
    car = qf73._carousel(db, "r0")
    ref = f"b{car['id']}"
    near, _ = _page(db, ref, base - timedelta(hours=5), "v2.timeat",
                    f"{(base + timedelta(minutes=20)).astimezone(ALBERTA):%d %b %Y %H:%M}")
    assert "The carousel can follow it from" in near                  # too near to its Reel: refused at the choice
    own_time.move(db, own_time._target(db, ref), base + timedelta(minutes=40))
    posted_at = []
    for minutes in range(0, 480, 5):
        now = carousel_week.slot_now = base + timedelta(minutes=minutes)
        if minutes == late:
            db.update_run("r0", "published")
            db.update_scheduled_post(reel["id"], "published", detail={"posted_at": now.astimezone(UTC).isoformat()})
        carousel_week._post_carousel_if_due(now)
        posted_at += [minutes] if len(carousel_week.posted) > len(posted_at) else []
    news = [text for key, text in said if key.startswith("carousel-moved:")]
    if slot:
        assert posted_at == [slot] and news == []
    else:
        planned = posting_view.carousel_outlook(db, now)["plan"][car["id"]]
        assert posted_at == [] and len(news) == 1 and "Subject 0 carousel moved from" in news[0]
        assert f"to {own_time._short(planned, now)}: its Reel was not out in time" in news[0]


def _not_out_yet(db, run="r0", due=None):
    """The run's Reel is booked again (at `due`), nothing of it posted. Returns its booking."""
    reel = next(p for p in db.list_scheduled_posts(("published",), run_id=run) if p["kind"] == "reel")
    with db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET status = 'pending', detail_json = NULL, due_at = COALESCE(?, due_at) "
                     "WHERE id = ?", (due and due.astimezone(UTC).isoformat(), reel["id"]))
        conn.execute("DELETE FROM publications WHERE run_id = ?", (run,))
    db.update_run(run, "scheduled")
    return reel


@pytest.mark.parametrize("kind", ["carousel", "reel"])
def test_a_yes_stands_while_a_late_reel_moves_its_words_each_minute(carousel_week, tmp_path, kind):
    db, base = carousel_week.db, carousel_week.monday - timedelta(minutes=1)
    _files(db, tmp_path)
    reel, car = _not_out_yet(db), qf73._carousel(db, "r0")
    own_time.move(db, own_time._target(db, f"b{car['id']}"), base + timedelta(minutes=40))
    now, ref = base + timedelta(minutes=30, seconds=40), f"b{(car if kind == 'carousel' else reel)['id']}"
    new = base + timedelta(days=2, hours=3)
    _, buttons = _page(db, ref, now, "v2.timeat", f"{new.astimezone(ALBERTA):%d %b %Y %H:%M}")
    yes = _data(buttons, "✅ Yes").split(f":{ref}:")[1]
    said, _ = _page(db, ref, now + timedelta(seconds=40), "v2.timeok", yes)
    assert "Booked: it goes out" in said and _due(db, {"id": int(ref[1:])}) == new.astimezone(UTC).isoformat()


@pytest.mark.parametrize("two", [False, True])
def test_no_carousel_follows_minutes_after_one_that_went_out_late(carousel_week, tmp_path, monkeypatch, two):
    """Its own time was 16:50, its late Reel let it out at 19:10: the 19:00 slot, still open, is used."""
    week, db = carousel_week, carousel_week.db
    _files(db, tmp_path)
    monkeypatch.setattr(config, "CAROUSEL_DAYS", list(config.WEEKDAYS))
    monkeypatch.setattr(cadence, "two", lambda source: two)
    slot = cadence.carousel_slots(db)((week.monday + timedelta(days=3)).date())[-1]
    late, reel = slot - timedelta(minutes=20), _not_out_yet(db, due=slot - timedelta(hours=3))
    ready = next(p for p in db.list_scheduled_posts(("published",), run_id="r2") if p["kind"] == "reel")
    db.update_scheduled_post(ready["id"], "published",
                             detail={"posted_at": (slot - timedelta(hours=49)).astimezone(UTC).isoformat()})
    own_time.move(db, own_time._target(db, f"b{qf73._carousel(db, 'r0')['id']}"), slot - timedelta(hours=2, minutes=10))
    post, out = week._post_photos, []
    week._post_photos = lambda booking, run, kind, platforms=None: (
        out.append((booking["run_id"], week.slot_now)), post(booking, run, kind))[1]
    for minutes in range(-200, 24 * 60, 10):
        week.slot_now = slot + timedelta(minutes=minutes)
        if week.slot_now == late:
            db.update_run("r0", "published")
            db.update_scheduled_post(reel["id"], "published", detail={"posted_at": late.astimezone(UTC).isoformat()})
        week._post_carousel_if_due(week.slot_now)
    assert out[0] == ("r0", slot + timedelta(minutes=10))
    assert [run for run, _ in out] == ["r0", "r2"] and out[1][1] - out[0][1] >= post_schedule.APART, out


def test_a_carousel_whose_upload_was_cut_off_counts_when_it_was_tried(carousel_week, tmp_path, monkeypatch):
    """The bot stopped in the middle of its upload: it may be out, so the next one keeps its distance."""
    week, db = carousel_week, carousel_week.db
    _files(db, tmp_path)
    monkeypatch.setattr(config, "CAROUSEL_DAYS", list(config.WEEKDAYS))
    monkeypatch.setattr(main, "_notice", lambda *a, **k: True)
    slot = post_schedule.carousel_time((week.monday + timedelta(days=4)).date())
    ready = next(p for p in db.list_scheduled_posts(("published",), run_id="r2") if p["kind"] == "reel")
    db.update_scheduled_post(ready["id"], "published",
                             detail={"posted_at": (slot - timedelta(hours=49)).astimezone(UTC).isoformat()})
    car, tried = qf73._carousel(db, "r0"), slot - timedelta(minutes=30)
    own_time.move(db, own_time._target(db, f"b{car['id']}"), slot - timedelta(hours=3))   # its Reel let it out later
    with db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET status = 'posting', detail_json = ? WHERE id = ?",
                     (json.dumps({"claim": {"at": tried.astimezone(UTC).isoformat()}}), car["id"]))
    week._recover_photo_claims()
    assert [p["id"] for p in db.list_scheduled_posts(("unknown",))] == [car["id"]]
    plan = posting_view.carousel_outlook(db, slot + timedelta(minutes=1))["plan"]
    assert plan[qf73._carousel(db, "r2")["id"]].date() > slot.date()


def test_a_yes_is_refused_when_the_time_came_to_need_a_free_day_meanwhile(carousel_week, tmp_path):
    """A sensitive run went out at once, never booked, between the question and the Yes."""
    db, monday = carousel_week.db, carousel_week.monday
    _files(db, tmp_path)
    car, now = qf73._carousel(db, "r0"), monday + timedelta(days=2)
    ref = f"b{car['id']}"
    text, buttons = _page(db, ref, now, "v2.timeat", f"{_at(monday, 3, 7).astimezone(ALBERTA):%d %b %Y %H:%M}")
    assert "Sensitive topics need" not in text
    qf73._shown(db, "r1", "reel", now)
    db.update_run("r1", "published")
    said, _ = _page(db, ref, now, "v2.timeok", _data(buttons, "✅ Yes").split(f":{ref}:")[1])
    assert "Not booked" in said and not qf73._carousel(db, "r0")["due_at"]


def test_an_old_button_of_a_held_reel_says_why_and_what_can_be_done(coord):
    db, post = coord.db, _booked(coord, TUESDAY)
    db.update_scheduled_post(post["id"], "blocked", detail={"reasons": ["x"]})
    handle = control.make_command_handler(db, lambda: None, lambda: "", run_actions={"movepost": coord.move_post})
    for command, args in (("v2.time", f"b{post['id']}"), ("postsdo", "move 1")):
        text, _ = handle(command, args)
        assert "The checks hold this Reel" in text and "Book again" in text and "cancelled" not in text.split("\n")[0]
    text, buttons = handle("movepost", f"{post['id']}:0123456789")
    assert "from an older page" in text and "Already moved" not in text and "Book again" in str(buttons)


def test_an_instagram_only_carousel_leaves_the_days_facebook_post_to_the_text(carousel_week):
    """A booked text post gives way to the carousel at your own time; one that went out has the day's Facebook post."""
    db, monday = carousel_week.db, carousel_week.monday
    r0, text_at = qf73._carousel(db, "r0"), _at(monday, 4, 14)
    text = db.add_scheduled_post("r2", "fb_text", text_at.astimezone(UTC).isoformat(), [])
    own_time.move(db, own_time._target(db, f"b{r0['id']}"), _at(monday, 4, 9))
    taken, now = fb_text_post.feed_day_taken, monday + timedelta(hours=1)
    assert "carousel" in taken(db, text_at.date(), exclude_id=text, at=text_at, now=now)
    db.update_scheduled_post(text, "published")
    outlook = posting_view.carousel_outlook(db, monday + timedelta(hours=1))
    assert post_schedule.carousel_platforms(outlook["plan"][r0["id"]]) == ("instagram",)
    db.update_scheduled_post(r0["id"], "published", detail={posting_view.SENT_TO: ["instagram"]})
    assert taken(db, text_at.date(), exclude_id=text) is None
    db.update_scheduled_post(r0["id"], "published", detail={})        # one that went to Facebook too is that post
    assert "has a carousel" in taken(db, text_at.date(), exclude_id=text)


def test_a_carousel_that_keeps_its_time_but_loses_facebook_is_named(carousel_week, monkeypatch, tmp_path):
    db, monday = carousel_week.db, carousel_week.monday
    monkeypatch.setattr(config, "CAROUSEL_DAYS", list(config.WEEKDAYS))
    _files(db, tmp_path)
    reel = next(p for p in db.list_scheduled_posts(("published",), run_id="r2") if p["kind"] == "reel")
    db.update_scheduled_post(reel["id"], "published",   # a day after r0's: each carousel has a day of its own
                             detail={"posted_at": (monday + timedelta(days=1)).astimezone(UTC).isoformat()})
    now, r2 = monday + timedelta(days=1, hours=2), qf73._carousel(db, "r2")["id"]
    slot = posting_view.carousel_outlook(db, now)["plan"][r2]
    target = own_time._target(db, f"b{qf73._carousel(db, 'r0')['id']}")
    lines = own_time._effects(db, target, slot - timedelta(hours=4), now)
    assert any("Subject 2 carousel keeps" in line and "goes to Instagram only" in line for line in lines), lines


def test_the_operators_own_change_is_no_news(carousel_week, tmp_path, monkeypatch):
    db, monday = carousel_week.db, carousel_week.monday
    _files(db, tmp_path)
    said, now = [], monday + timedelta(hours=1)
    monkeypatch.setattr(main, "_notice", lambda owner, text, **item: said.append(item["key"]) or True)
    carousel_week._post_carousel_if_due(now)
    ref = f"b{qf73._carousel(db, 'r0')['id']}"
    _confirm(db, ref, f"{_at(monday, 3, 7).astimezone(ALBERTA):%d %b %Y %H:%M}", now)
    carousel_week._post_carousel_if_due(now)
    from src.posting_view import booking_revision
    _page(db, ref, now, "v2.timeundo", booking_revision(qf73._carousel(db, "r0")["due_at"]))
    carousel_week._post_carousel_if_due(now)
    assert not [key for key in said if key.startswith("carousel-moved:")]


def _near_sensitive(db, monday):
    """Sensitive r1's Reel on Thursday: r0's carousel (sensitive) has no time beside it. The production case."""
    return db.add_scheduled_post("r1", "reel", qf73._evening(monday, 3), [])


def test_a_carousel_held_by_the_clear_day_rule_can_be_booked_against_it(carousel_week, tmp_path):
    db, monday = carousel_week.db, carousel_week.monday
    _files(db, tmp_path)
    r0, now = qf73._carousel(db, "r0"), monday + timedelta(days=1)
    _near_sensitive(db, monday)
    text, buttons = _page(db, f"b{r0['id']}", now)
    assert "needs a free day between sensitive topics" in text and buttons[0][0]["text"] == "⚡ Instantly"
    marked = [b for row in buttons for b in row if b["text"].startswith("⚠️ ")]
    assert marked and all(len(b["text"]) <= 28 for b in marked)
    minutes = marked[0]["callback_data"].rpartition(":")[2]
    slot = datetime.fromtimestamp(int(minutes) * 60, UTC)
    text, said, _ = _confirm(db, f"b{r0['id']}", minutes, now)
    assert "Sensitive topics need a free day between them, and here is none" in text and "Booked" in said
    assert "The Subject 1 Reel, " in text and "is then held for the same rule" in text   # what it costs, said first
    carousel_week.slot_now = slot + timedelta(minutes=1)
    carousel_week._post_carousel_if_due(carousel_week.slot_now)
    assert [run for run, _ in carousel_week.posted] == ["r0"]


def test_an_own_time_the_rule_later_forbids_waits_unless_it_was_chosen_against_it(carousel_week):
    db, monday = carousel_week.db, carousel_week.monday
    r0, own = qf73._carousel(db, "r0"), _at(monday, 3, 7)
    own_time.move(db, own_time._target(db, f"b{r0['id']}"), own)     # fine when it was chosen
    _near_sensitive(db, monday)
    assert posting_view.carousel_outlook(db, monday + timedelta(hours=1))["plan"].get(r0["id"]) != own
    carousel_week.slot_now = own + timedelta(minutes=1)
    carousel_week._post_carousel_if_due(carousel_week.slot_now)
    assert carousel_week.posted == []


def test_a_carousels_instantly_goes_through_the_posting_loop(carousel_week, tmp_path, monkeypatch):
    db, monday = carousel_week.db, carousel_week.monday
    _files(db, tmp_path)
    r0, now = qf73._carousel(db, "r0"), monday + timedelta(hours=5, seconds=20)
    broken = []
    monkeypatch.setattr(carousel_week, "_approval_broken", lambda run_id: broken.append(run_id))   # a final check
    text, said, yes = _confirm(db, f"b{r0['id']}", "now", now)
    assert "Post it now?" in text and "within a minute" in said and "✅ Yes, post it now" not in said
    carousel_week.slot_now = now + timedelta(minutes=1)
    for _ in range(2):
        carousel_week._post_carousel_if_due(carousel_week.slot_now)
    assert [run for run, _ in carousel_week.posted] == ["r0"] and broken == ["r0"]
    db.set_setting(control.PAUSED_KEY, "true")
    r2 = qf73._carousel(db, "r2")
    assert "paused" in _page(db, f"b{r2['id']}", now, "v2.timeat", "now")[0]


def test_a_reel_is_never_booked_against_the_clear_day_rule(carousel_week, tmp_path, monkeypatch):
    db, monday = carousel_week.db, carousel_week.monday
    db.update_scheduled_post(qf73._carousel(db, "r0")["id"], "cancelled")
    reel = _near_sensitive(db, monday)
    text, _ = _page(db, f"b{reel}", monday, "v2.timeat", f"{_at(monday, 1, 9).astimezone(ALBERTA):%d %b %Y %H:%M}")
    assert "Choose another day. Nothing was changed." in text


# ------------------------------------------------------------------ what it does to others
def test_the_review_is_told_what_approving_does_to_another_carousel(carousel_week, tmp_path, monkeypatch):
    """Production, 26 December 2026: a sensitive Reel's approval moved a sensitive carousel, and nobody was told."""
    db, monday = carousel_week.db, carousel_week.monday
    db.update_scheduled_post(qf73._carousel(db, "r2")["id"], "cancelled")
    monkeypatch.setattr(config, "CAROUSEL_DAYS", list(config.WEEKDAYS))
    monkeypatch.setattr(config, "POST_SCHEDULING", True)
    folder = tmp_path / "r1"
    folder.mkdir()
    db.update_run("r1", "pending_approval", master_video_path=folder / "m.mp4")
    now = _at(monday, 2, 21)                                         # the Reel would take Thursday
    before = [dict(p) for p in db.list_scheduled_posts(("pending", "waiting"))]
    line = own_time.approve_effect(db, "r1", now)
    assert line.startswith("Subject 0 carousel moves from ") and " to " in line and "\n" not in line
    assert [dict(p) for p in db.list_scheduled_posts(("pending", "waiting"))] == before    # only asked
    monkeypatch.setattr(config, "CAROUSEL_DAYS", ["thu"])
    assert "Subject 0 carousel would lose its last slot, Thu 09 May" in own_time.approve_effect(db, "r1", now)
    db.update_run("r2", "pending_approval")                          # a plain topic moves nobody
    assert own_time.approve_effect(db, "r2", now) == ""


def test_a_carousel_that_moves_by_itself_leaves_one_quiet_line(carousel_week, monkeypatch):
    db, monday = carousel_week.db, carousel_week.monday
    said = []
    monkeypatch.setattr(main, "_notice", lambda owner, text, **item: said.append((item["key"], text)) or True)
    db.update_scheduled_post(qf73._carousel(db, "r2")["id"], "cancelled")
    monkeypatch.setattr(config, "CAROUSEL_DAYS", ["thu", "sun"])
    r0, now = qf73._carousel(db, "r0"), _at(monday, 1, 9)
    carousel_week._post_carousel_if_due(now)
    assert said == []
    _near_sensitive(db, monday)
    for _ in range(3):
        carousel_week._post_carousel_if_due(now)
    moved = [text for key, text in said if key == f"carousel-moved:{r0['id']}"]
    assert len(moved) == 1 and "Subject 0 carousel moved from Thu 09 May" in moved[0]
    assert "clear audience-calendar day" in moved[0]
    assert message_table.find(f"carousel-moved:{r0['id']}").where == message_table.NOTED
    # without a slot left it is the ringing notice's to say, not this line's
    monkeypatch.setattr(config, "CAROUSEL_DAYS", ["thu"])
    said.clear()
    carousel_week._post_carousel_if_due(now + timedelta(minutes=1))
    assert [key for key, _ in said] == [f"post-failed:{r0['id']}"]


# ------------------------------------------------------------------ in the bot
def test_a_typed_time_reaches_the_page_that_asked_and_a_command_does_not(rig):
    db = rig.db
    db.create_run("r5", "02_topic")
    db.update_run("r5", "scheduled")
    post = db.add_scheduled_post("r5", "reel", (datetime.now(UTC) + timedelta(days=2)).isoformat(), [])
    replies.tap(rig.bot, f"rve:{rig.key}", rig.review)               # the review waits for words: one input at a time
    text, _ = own_time.answer(db, "v2.timetype", f"b{post}", {})
    assert "Finish it first" in text and rig.bot.review.waiting_input("7")
    db.set_setting("awaiting_reply", "")
    own_time.answer(db, "v2.timetype", f"b{post}", {})
    rig.say("/queue")
    assert "Own time was waiting for your words" in replies._navigator(rig)[1]
    own_time.answer(db, "v2.timetype", f"b{post}", {})
    rig.say("tomorrow 15:30")
    assert rig.ran[-1] == ("v2.timeat", f"b{post}:tomorrow 15:30")
    assert rig.bot._awaiting is None
    own_time.answer(db, "v2.timetype", f"b{post}", {})
    rig.say("whenever you like")                                     # refused: asked again
    assert "can't read that as a day" in replies._navigator(rig)[1].replace("&#x27;", "'")
    assert rig.bot._awaiting[0] == own_time.WAIT
