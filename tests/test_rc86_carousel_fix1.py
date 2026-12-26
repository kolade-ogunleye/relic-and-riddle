"""rc86 carousel order, fix round 1 (the review of 2026-12-20): what the independent review found missing on
24fd15d6, each as a test that fails there.

The fixtures are test_rc86_carousel_order's: the carousel bookings of 2026-12-20 14:00 ABT and the two episodes
approved that afternoon (docs/reviews/rc86-carousel-2026-12-20/measure.py)."""
import html
import re
from datetime import UTC, timedelta

import pytest
import test_qf73_topic_bank as qf73
import test_rc86_carousel_order as order

M = order.M
bench = order.bench
sensitive_db = qf73.sensitive_db     # QF-73's fixtures, for the clean chat's item (its fake Bot API)
carousel_week = qf73.carousel_week
frozen = qf73.frozen

EXPIRED = "Carousel expired"
NO_SLOT = "Carousel without a slot"


# ------------------------------------------------------------------ F1. a notice survives a failed send and a stop

class Stopped(Exception):
    """The process stopped while the notice was being sent."""


def _sender(bench, coord, about, fail=0, stop=0):
    """coord._alert as the bot's notify answers (False for a send that failed, True for one that was sent), for the
    notices whose text holds `about`: the first `fail` sends fail, the next `stop` stop the process. Every try is
    counted in coord.tried; coord.said holds what was sent."""
    coord.tried = []

    def alert(text, buttons=None, group=None):
        if about in text:
            coord.tried.append(text)
            if len(coord.tried) <= fail:
                return False
            if len(coord.tried) <= fail + stop:
                raise Stopped(text)
        coord.said.append((bench.clock.at, text, buttons, group))
        return True
    coord._alert = alert
    return coord


def _pass(bench, coord, now):
    bench.clock.at = now
    coord._post_carousel_if_due(now)


def _sent(coord, about):
    return [n for n in coord.said if about in n[1]]


@pytest.mark.parametrize("fail", [0, 1])
def test_the_no_slot_notice_is_sent_once_whether_or_not_its_first_send_fails(bench, fail):
    """The sixth carousel has no slot while its Reel is only booked. Its notice is sent on the first pass (1 try,
    1 sent: as before) or, when that send fails, on the second (2 tries, 1 sent), and never again in 30 passes. Its
    booking says it was said only once it was: it was written before the send, so a failed send was the last."""
    db, ids = bench.build("six", M.MORE, M.TODAY_NOW)
    coord = _sender(bench, bench.coordinator(db), NO_SLOT, fail=fail)
    _pass(bench, coord, M.TODAY_NOW)
    detail = bench.carousel(db, ids["ep6"])["detail"]
    assert detail["spacing_why"]["kind"] == "slot"          # why it has no slot is kept: the notice is owed
    assert ("plan_alert" in detail, len(_sent(coord, NO_SLOT))) == (not fail, 1 - fail)
    _pass(bench, coord, M.TODAY_NOW + timedelta(minutes=1))
    assert len(_sent(coord, NO_SLOT)) == 1 and len(coord.tried) == 1 + fail
    assert "plan_alert" in bench.carousel(db, ids["ep6"])["detail"]
    for minute in range(2, 32):
        _pass(bench, coord, M.TODAY_NOW + timedelta(minutes=minute))
    assert len(_sent(coord, NO_SLOT)) == 1 and len(coord.tried) == 1 + fail
    assert len(bench.needs(coord)) == 1                     # and no other carousel was said anything


def test_the_no_slot_notice_survives_a_stop_between_the_bookings_write_and_the_send(bench):
    """The process stops while the notice is sent (its booking already holds why it has no slot). The process that
    starts next sends it on its first pass, once."""
    db, ids = bench.build("six", M.MORE, M.TODAY_NOW)
    coord = _sender(bench, bench.coordinator(db), NO_SLOT, stop=1)
    with pytest.raises(Stopped):
        _pass(bench, coord, M.TODAY_NOW)
    detail = bench.carousel(db, ids["ep6"])["detail"]
    assert detail["spacing_why"]["kind"] == "slot" and "plan_alert" not in detail
    again = _sender(bench, bench.coordinator(db), NO_SLOT)   # after the restart
    _pass(bench, again, M.TODAY_NOW + timedelta(minutes=1))
    assert len(_sent(again, NO_SLOT)) == 1
    for minute in range(2, 122):
        _pass(bench, again, M.TODAY_NOW + timedelta(minutes=minute))
    assert len(_sent(again, NO_SLOT)) == 1 and len(again.tried) == 1


def test_the_notice_with_its_actions_is_sent_again_too_when_its_send_fails(bench):
    """Once its Reel has posted the notice is written again with Post anyway and Let it expire: the same send, the
    same rule (a failed send of it left a carousel that expired with its two choices never offered)."""
    db, ids = bench.build("six", M.MORE, M.TODAY_NOW)
    coord = bench.coordinator(db)
    _pass(bench, coord, M.TODAY_NOW)
    bench.daemon(coord, ids, M.MORE, M.TODAY_NOW + timedelta(minutes=1), M.at("2026-12-25 17:59"))
    _sender(bench, coord, "Let it expire", fail=1)
    bench.daemon(coord, ids, M.MORE, M.at("2026-12-25 18:00"), order.POSTED, every=1)   # its Reel posts at 18:01
    assert len(coord.tried) == 2 and len(bench.needs(coord, ids["ep6"], acts=True)) == 1
    assert "slot_alert" in bench.carousel(db, ids["ep6"])["detail"]


def _all_posted(bench, name="expiry"):
    """25 Dec 19:00 ABT: every Reel has posted, the first two carousels are out, the sixth has no slot and was told;
    then the other three post in their slots."""
    late = [{**e, "reel": ("posted", e["reel"][1] + (timedelta(minutes=1) if e["reel"][0] == "booked"
                                                     else timedelta()))} for e in M.MORE]
    db, ids = bench.build(name, late, order.POSTED)
    for done in ("richat", "voynich"):
        db.update_scheduled_post(ids[done]["car"], "published")
    coord = bench.coordinator(db)
    _pass(bench, coord, order.POSTED)
    assert len(bench.needs(coord, ids["ep6"], acts=True)) == 1
    for done in ("gol_gumbaz", "colossi", "ep5"):
        db.update_scheduled_post(ids[done]["car"], "published")
    return db, ids, coord


AFTER_DEADLINE = M.at("2027-01-01 18:10")   # nine minutes after the sixth carousel's deadline (its Reel: 25 Dec 18:01)


def _five_days(bench, coord, start):
    for half_hour in range(5 * 48):
        _pass(bench, coord, start + timedelta(minutes=30 * half_hour))


@pytest.mark.parametrize("fail", [0, 1])
def test_an_expiry_is_said_once_whether_or_not_its_first_send_fails(bench, fail):
    """The expiry writes that its Info notice is owed with the expiry itself, and "sent" only after the send. With
    the send failing once: exactly 1 Info within 2 passes and no second one in 5 days of passes; with the send
    succeeding first time: 1 try, 1 sent, as before. A carousel that expired before the release (its booking holds no
    such record) is never announced."""
    db, ids, coord = _all_posted(bench)
    old = db.add_scheduled_post(ids["richat"]["run_id"], "carousel", None, [], status="waiting")
    db.update_scheduled_post(old, "expired", detail={"reason": "no carousel slot before its deadline",
                                                     "expired_at": "2026-12-19T00:00:00+00:00"})
    _sender(bench, coord, EXPIRED, fail=fail)
    _pass(bench, coord, AFTER_DEADLINE)
    post = bench.carousel(db, ids["ep6"])
    assert (post["status"], post["detail"]["reason"]) == ("expired", "no carousel slot before its deadline")
    assert (post["detail"]["expiry_notice"], len(_sent(coord, EXPIRED))) == (("owed", 0) if fail else ("sent", 1))
    _pass(bench, coord, AFTER_DEADLINE + timedelta(minutes=1))
    assert len(bench.expiry_notes(coord, db, ids["ep6"])) == len(_sent(coord, EXPIRED)) == 1
    assert bench.carousel(db, ids["ep6"])["detail"]["expiry_notice"] == "sent"
    _five_days(bench, coord, AFTER_DEADLINE + timedelta(minutes=2))
    assert len(_sent(coord, EXPIRED)) == 1 and len(coord.tried) == 1 + fail


def test_an_expiry_is_said_after_a_stop_between_its_write_and_the_send(bench):
    """The booking is written expired and the process stops while the Info notice is sent: the process that starts
    next says it on its first pass, once in 5 days (0 Info before: the expiry was found on Posting)."""
    db, ids, coord = _all_posted(bench)
    _sender(bench, coord, EXPIRED, stop=1)
    with pytest.raises(Stopped):
        _pass(bench, coord, AFTER_DEADLINE)
    post = bench.carousel(db, ids["ep6"])
    assert (post["status"], post["detail"]["expiry_notice"]) == ("expired", "owed")
    again = _sender(bench, bench.coordinator(db), EXPIRED)
    _pass(bench, again, AFTER_DEADLINE + timedelta(minutes=1))
    assert len(bench.expiry_notes(again, db, ids["ep6"])) == 1
    _five_days(bench, again, AFTER_DEADLINE + timedelta(minutes=2))
    assert len(_sent(again, EXPIRED)) == 1 and len(again.tried) == 1


def test_an_expiry_found_at_a_slot_is_said_once_when_its_send_fails(bench):
    """The other expiry (the slot loop's: a carousel whose Reel never posted) owes its notice the same way."""
    db, ids = bench.build("late", M.TODAY, M.TODAY_NOW)
    coord = _sender(bench, bench.coordinator(db), EXPIRED, fail=1)
    others = [e for e in M.TODAY if e["run"] != "colossi"]          # the fourth Reel never posts
    bench.daemon(coord, ids, others, M.TODAY_NOW, M.at("2027-01-07 23:00"))
    post = bench.carousel(db, ids["colossi"])
    assert post["status"] == "expired" and post["detail"] == {"expiry_notice": "sent"}
    assert len(bench.expiry_notes(coord, db, ids["colossi"])) == 1 and len(coord.tried) == 2
    assert "and its Reel had not posted" in coord.said[-1][1]


def test_the_bots_own_answer_is_what_counts_as_sent(carousel_week, monkeypatch, frozen, tmp_path):
    """Through the coordinator's real _alert and the bot's notify (the clean chat over the fake Bot API): notify
    never raises and answers False when the item could not be recorded. The pass after records it, once, and only
    then does the booking say its notice was raised."""
    from src import notifications
    db, monday, _bot, _fake = qf73._clean_desk(carousel_week, monkeypatch)
    db.update_scheduled_post(qf73._carousel(db, "r0")["id"], "cancelled")
    qf73._another(db, tmp_path, "r5", "2", monday + timedelta(minutes=30), posted=False)
    key = f"post-failed:{qf73._carousel(db, 'r5')['id']}"
    real, calls = notifications.post, []

    def post(*a, **k):
        calls.append(a)
        if len(calls) == 1:
            raise OSError("the database is busy")
        return real(*a, **k)
    monkeypatch.setattr(notifications, "post", post)

    def items():
        return [i for i in qf73._carousel_items(db) if i["dedupe_key"] == key]
    qf73._passes(carousel_week, frozen, monday, 0.5)                    # one pass: the item is not recorded
    assert len(calls) == 1 and items() == [] and "plan_alert" not in qf73._carousel(db, "r5")["detail"]
    qf73._passes(carousel_week, frozen, monday + timedelta(minutes=30), 0.5)
    assert len(items()) == 1 and "plan_alert" in qf73._carousel(db, "r5")["detail"]
    qf73._passes(carousel_week, frozen, monday + timedelta(hours=1), 4)
    assert len(items()) == 1 and len(calls) == 2


# ------------------------------------------------------------------ F2. Post anyway says when the other one expires

def test_the_three_post_anyway_texts_say_when_the_displaced_carousel_expires(bench):
    """The notice, the question and the reply each named the carousel that gives its slot up, and none said until
    when it can still get another: its deadline (its Reel posted Tue 22 Dec 11:01 ABT), in the date style of the
    text around it. 3 of 3."""
    db, ids = bench.build("six", M.MORE, M.TODAY_NOW)
    coord = bench.coordinator(db)
    _pass(bench, coord, M.TODAY_NOW)
    bench.daemon(coord, ids, M.MORE, M.TODAY_NOW + timedelta(minutes=1), order.POSTED)
    until = "Tue 29 Dec 11:01 ABT (12:01 EST audience)"
    assert bench.ps.fmt(bench.ps.carousel_deadline(M.at("2026-12-22 11:01"))) == until
    holder = db.run_label(ids["gol_gumbaz"]["run_id"])
    notice = bench.needs(coord, ids["ep6"], acts=True)[-1][1]
    question = bench.pv._ask_consequence(db, "carspace", str(ids["ep6"]["car"]))[1]
    reply = coord.post_carousel_anyway(ids["ep6"]["car"])
    assert reply.done
    assert [until in text for text in (notice, question, reply)] == [True, True, True]
    assert (f"the carousel of {html.escape(holder)} then has no slot before its deadline, {until}, and expires then "
            "unless a slot comes free." in notice)
    said = (f"The carousel of {holder} gives up that slot and has none left before its deadline, {until}: it expires "
            "then unless a slot comes free")
    assert question.endswith(said + ".")
    assert reply.endswith(html.escape(said) + ", and you will get a notice for it.")


# ------------------------------------------------------------------ F3. the load line counts what the plan leaves out

def test_the_load_line_shows_on_both_screens_when_one_waiting_carousel_has_no_slot(bench):
    """Six bookings at 20 Dec 14:30 ABT: six carousels wait and the plan gives five a slot. Posting and Slots both
    say so, with the plan's own numbers (the line was absent: six carousels, six slots still to come). When every
    waiting carousel has a slot, no line."""
    db, ids = bench.build("six", M.MORE, M.TODAY_NOW)
    now = M.TODAY_NOW + timedelta(minutes=30)
    bench.clock.at = now
    out = bench.pv.carousel_outlook(db, now)
    assert out["load"] == (6, 5) == (len(ids), len(out["plan"]))
    line = "🖼 6 carousels waiting, 5 with a slot; 1 has none before its deadline"
    from src import posting_page
    screens = [posting_page.panel(db)[0], bench.pv.slots_screen(db, 0, now)[0]]
    assert [text.splitlines().count(line) for text in screens] == [1, 1]
    db.update_scheduled_post(ids["ep6"]["car"], "cancelled")          # five wait, five have a slot
    out = bench.pv.carousel_outlook(db, now)
    assert out["load"] == (5, 5) and bench.pv.load_line(out) == ""
    assert "waiting," not in posting_page.panel(db)[0] + bench.pv.slots_screen(db, 0, now)[0]


def test_the_load_line_counts_one_and_several(bench):
    assert bench.pv.load_line({"load": (1, 0)}) == "🖼 1 carousel waiting, 0 with a slot; 1 has none before its deadline"
    assert bench.pv.load_line({"load": (7, 4)}) == ("🖼 7 carousels waiting, 4 with a slot; 3 have none before their "
                                                    "deadlines")
    assert bench.pv.load_line({"load": (0, 0)}) == bench.pv.load_line({"load": (3, 3)}) == ""


# ------------------------------------------------------------------ F4. Let it expire waits for the Reel too

def test_let_it_expire_changes_nothing_while_the_reel_is_only_booked(bench):
    """Post anyway refused while the Reel was only booked; Let it expire, reached the same way (a button is offered
    for neither until the Reel has posted), expired the carousel there and then. Both refuse now, and nothing is
    written; once the Reel has posted it expires as before."""
    db, ids = bench.build("six", M.MORE, M.TODAY_NOW)
    coord = bench.coordinator(db)
    _pass(bench, coord, M.TODAY_NOW)
    before = bench.carousel(db, ids["ep6"])
    reply = coord.expire_spaced_carousel(ids["ep6"]["car"])
    assert not reply.done and "which has not posted yet: Let it expire is offered once it has." in reply
    assert "Nothing was changed." in reply
    after = bench.carousel(db, ids["ep6"])
    assert (after["status"], after["detail"]) == ("waiting", before["detail"])
    bench.daemon(coord, ids, M.MORE, M.TODAY_NOW + timedelta(minutes=1), order.POSTED)
    reply = coord.expire_spaced_carousel(ids["ep6"]["car"])
    assert reply.done and bench.carousel(db, ids["ep6"])["status"] == "expired"


# ------------------------------------------------------------------ F5. replies that say what is true

def test_a_stale_button_is_answered_with_what_is_true_of_that_carousel(bench):
    """The slot comes free (the carousel that held it is cancelled): an old button's reply names the slot the
    carousel now has. It said "not waiting for sensitive-topic spacing any more" of a carousel that never waited
    for spacing. One that has posted is said to have posted."""
    db, ids = bench.build("six", M.MORE, M.TODAY_NOW)
    coord = bench.coordinator(db)
    _pass(bench, coord, M.TODAY_NOW)
    db.update_scheduled_post(ids["gol_gumbaz"]["car"], "cancelled")
    _pass(bench, coord, M.TODAY_NOW + timedelta(minutes=30))
    label = html.escape(db.run_label(ids["ep6"]["run_id"]))
    for reply in (coord.expire_spaced_carousel(ids["ep6"]["car"]), coord.post_carousel_anyway(ids["ep6"]["car"])):
        assert not reply.done and "spacing" not in reply
        assert reply == (f"🖼 The carousel of {label} has a carousel slot now, Thu 31 Dec 11:00 ABT (12:00 EST "
                         "audience). Nothing was changed.")
    assert bench.carousel(db, ids["ep6"])["status"] == "waiting"
    db.update_scheduled_post(ids["ep6"]["car"], "published")
    reply = coord.post_carousel_anyway(ids["ep6"]["car"])
    assert not reply.done and reply == (f"🖼 The carousel of {label} is not waiting any more (posted). Nothing was "
                                        "changed.")
    assert coord.expire_spaced_carousel(10 ** 6) == "🖼 That carousel is not waiting any more: see Posting."


def test_the_receipt_says_when_the_choice_comes_and_promises_no_notice_while_paused(bench):
    """While its Reel is only booked the first notice offers no action: the receipt says when the choice comes, not
    "a notice says what you can do". Once the Reel has posted the notice does offer it, and the receipt says so,
    except while posting is paused, when the posting loop sends nothing: it names the screen that offers it."""
    db, ids = bench.build("six", M.MORE, M.TODAY_NOW)
    coord = bench.coordinator(db)
    booked = bench.receipt(coord, db, ids["ep6"], M.TODAY_NOW)
    assert booked.endswith("; Post anyway and Let it expire are offered once its Reel has posted")
    assert "notice" not in booked
    db.set_setting(bench.control.PAUSED_KEY, "true")
    assert bench.receipt(coord, db, ids["ep6"], M.TODAY_NOW) == booked      # true paused or not: no notice promised
    db.set_setting(bench.control.PAUSED_KEY, "false")
    _pass(bench, coord, M.TODAY_NOW)
    bench.daemon(coord, ids, M.MORE, M.TODAY_NOW + timedelta(minutes=1), order.POSTED)
    assert bench.receipt(coord, db, ids["ep6"], order.POSTED).endswith("; a notice says what you can do")
    assert len(bench.needs(coord, ids["ep6"], acts=True)) == 1               # and that notice offers the choice
    db.set_setting(bench.control.PAUSED_KEY, "true")
    paused = bench.receipt(coord, db, ids["ep6"], order.POSTED)
    assert paused.endswith("; its page on Posting says what you can do") and "notice" not in paused
    buttons = bench.pv.posting_episode(db, ids["ep6"]["run_id"])[1]
    assert {"\u25b6\ufe0f Post anyway", "\u23f9 Let it expire"} <= {b["text"] for row in buttons for b in row}


# ------------------------------------------------------------------ F6. one statement about the 48 hours

def test_the_three_places_that_explain_the_48_hour_gap_say_the_same():
    """.env.example, docs/sources.md and the comment beside CAROUSEL_GAP_HOURS give the same reason for the gap, and
    none carries the provider quote the review could not verify (a commit had changed two of the three, so they
    contradicted the third). The gap itself stays 48."""
    texts = {name: " ".join((order.ROOT / name).read_text(encoding="utf-8").replace("#", " ").split())
             for name in (".env.example", "docs/sources.md", "src/config.py")}
    for name, text in texts.items():
        assert re.search(r"flags (duplicate or )?similar content within 48 h", text), name
        for claim in ("never reject a post", "not a provider block", "our own spacing", "currently turned off"):
            assert claim not in text, (name, claim)
    assert "CAROUSEL_GAP_HOURS=48" in texts[".env.example"]
    assert 'os.getenv("CAROUSEL_GAP_HOURS", "48")' in texts["src/config.py"]


# ------------------------------------------------------------------ F7. why Post anyway waits for the Reel

def _chosen_on_the_forecast(bench, moved):
    """Six bookings; the sixth carousel's booking as a Post anyway chosen while its Reel is only booked would leave
    it (post_carousel_anyway refuses there, so the fields it writes are written here), then the real slot loop.
    `moved`: its Reel's booking is then moved two days later. Returns (the slot the choice named, the carousel it
    said gives its slot up, {run: the slot its carousel posted at})."""
    db, ids = bench.build("six", M.MORE, M.TODAY_NOW)
    coord = bench.coordinator(db)
    _pass(bench, coord, M.TODAY_NOW)
    post = bench.carousel(db, ids["ep6"])
    assert not coord.post_carousel_anyway(post["id"]).done                 # refused on the forecast
    outcome = bench.pv.post_anyway_outcome(db, post)
    gives_up = [name for name, one in ids.items() if one["car"] in outcome["displaced"]]
    db.update_scheduled_post(post["id"], "waiting", detail={
        **post["detail"], "post_anyway": True, "priority": True, "priority_at": M.TODAY_NOW.isoformat()})
    episodes = M.MORE
    if moved:
        reel = M.at("2026-12-27 18:00")
        slot = bench.ps.reel_time(reel.astimezone(bench.ps.tz()).date())
        db.update_scheduled_post(ids["ep6"]["reel"], "pending", due_at=slot.astimezone(UTC).isoformat())
        episodes = [{**e, "reel": ("booked", reel)} if e["run"] == "ep6" else e for e in M.MORE]
    posted = bench.daemon(coord, ids, episodes, M.TODAY_NOW + timedelta(minutes=1), M.at("2027-01-12 23:00"))
    return M.abt(outcome["slot"]), gives_up, {name: M.abt(slot) for name, slot in posted.items()}


def test_a_post_anyway_chosen_on_a_forecast_holds_only_while_the_reels_post_as_booked(bench):
    """The measurement the code cites (docs/reviews/rc86-carousel-2026-12-20/README.md, "Post anyway"), kept as a
    test: it describes the path the Reel-posted rule closes, and passes before and after this fix round. With every
    Reel posting at its slot the choice holds. With the sixth Reel's booking moved two days later it does not: the
    carousel posts at another slot than the one named, the carousel said to give its slot up posts there after all,
    and a third carousel, never named, is left without a slot."""
    named, gives_up, posted = _chosen_on_the_forecast(bench, moved=False)
    assert (named, gives_up) == ("Tue 29 Dec 11:00", ["gol_gumbaz"])
    assert posted["ep6"] == named and posted["gol_gumbaz"] is None
    assert [posted[n] for n in ("colossi", "ep5")] == ["Wed 30 Dec 18:00", "Thu 31 Dec 11:00"]
    named, gives_up, posted = _chosen_on_the_forecast(bench, moved=True)
    assert (named, gives_up) == ("Tue 29 Dec 11:00", ["gol_gumbaz"])
    assert posted["ep6"] == "Wed 30 Dec 18:00" != named                  # the slot named did not hold
    assert posted["gol_gumbaz"] == "Tue 29 Dec 11:00"                    # said to give its slot up: it posted there
    assert posted["colossi"] is None and posted["ep5"] == "Thu 31 Dec 11:00"   # never named: it lost its slot
