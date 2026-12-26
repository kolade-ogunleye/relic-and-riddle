"""rc86: at a carousel slot the waiting carousel whose deadline is earliest goes first (the newest went first, so a
newer carousel that still had a later slot took an older one's last slot and the later slot stayed free), a carousel
the plan leaves without a slot is said while its Reel is only booked, the three replies that named a slot take it
from the plan, an expiry is said once with its true reason, and Posting and Slots show the load.

The fixture is the carousel bookings of 2026-12-20 14:00 ABT (docs/reviews/rc86-carousel-2026-12-20/measure.py, the
lane's own bench; the README beside it says which command each of its numbers comes from)."""
import html
import importlib.util
from datetime import UTC, timedelta
from pathlib import Path

import pytest
import test_qf73_topic_bank as qf73

from src import posting_page

sensitive_db = qf73.sensitive_db     # QF-73's fixtures, for the clean chat's item (its fake Bot API)
carousel_week = qf73.carousel_week
frozen = qf73.frozen

ROOT = Path(__file__).resolve().parent.parent
MEASURE = ROOT / "docs" / "reviews" / "rc86-carousel-2026-12-20" / "measure.py"


def _measure():
    spec = importlib.util.spec_from_file_location("rc86_measure", MEASURE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


M = _measure()


@pytest.fixture
def bench(tmp_path, monkeypatch):
    made = M.Bench(tmp_path, monkeypatch.setattr)
    yield made
    made.close()


def _label(db, one):
    return db.run_label(one["run_id"])


# ------------------------------------------------------------------ 1. the order

def test_todays_four_carousels_each_get_a_slot_and_post_there(bench):
    """Acceptance 1, 2 and 8: 4 of 4 at or before their deadlines (3 of 4 newest first: the first carousel had no
    slot while Wed 30 Dec stayed free), no wait, no notice, also on the first pass after the release (a carousel
    that moved to a later slot inside its window rings nothing); the slot loop posts each at its planned slot, one
    a day, and no Reel time changes."""
    got = M.part_today(bench)
    assert got["plan"] == {"richat": "Tue 22 Dec 18:00", "voynich": "Thu 24 Dec 18:00",
                           "gol_gumbaz": "Tue 29 Dec 11:00", "colossi": "Wed 30 Dec 18:00"}
    assert (got["planned"], got["waits"], got["notices_on_first_pass"], got["notices_to_2_jan"]) == (4, 0, 0, 0)
    assert got["posted"] == got["plan"] and got["posted_by_deadline"] == 4
    assert got["one_carousel_a_day"] and got["due_rows"] == 4 and got["due_rows_unchanged"]


def test_the_order_is_priority_then_deadline_then_reel_then_booking(bench):
    from src.posting_view import _rank
    reel = M.at("2026-12-22 11:00")
    deadline = reel + timedelta(days=7)

    def plain(pid, deadline=deadline, reel=reel):
        return _rank({"id": pid, "detail": {}}, deadline, reel)
    assert plain(9, deadline - timedelta(hours=1)) > plain(1)                     # the earlier deadline
    assert plain(9, reel=reel - timedelta(hours=1)) > plain(1)                    # then the earlier Reel
    assert plain(1) > plain(9)                                                    # then the lower booking id
    chosen = {"id": 9, "detail": {"priority": True, "priority_at": "2026-12-20T20:00:00+00:00"}}
    later = {"id": 1, "detail": {"priority": True, "priority_at": "2026-12-20T21:00:00+00:00"}}
    far = deadline + timedelta(days=30)
    assert _rank(chosen, far, reel) > _rank(later, far, reel) > plain(1, deadline - timedelta(days=3))


def test_every_consumer_names_the_plans_slot_for_each_carousel(bench):
    """Acceptance 3: the plan, the Posting line, the episode screen, Slots, Status, the approval receipt, Post
    now's reply, Redraw's reply and the slot the loop posts at agree for all four carousels."""
    got = M.part_consumers(bench)
    assert got["all_agree"], {n: r for n, r in got["rows"].items() if not r["agree"]}
    assert got["rows"]["gol_gumbaz"]["names"]["Approval receipt"] == ["Tue 29 Dec 11:00"]
    assert got["rows"]["gol_gumbaz"]["names"]["Post now reply"] == [got["rows"]["gol_gumbaz"]["plan_after_post_now"]]
    assert got["rows"]["richat"]["names"]["Redraw reply"] == ["Tue 22 Dec 18:00"]


def test_a_slot_exactly_at_the_deadline_is_planned_and_taken(bench):
    """Acceptance 10: the inclusive deadline. A Reel that posts exactly on its Tuesday slot has the carousel slot
    one week later exactly at its deadline; the plan names it and the slot loop posts there."""
    got = M.part_deadline(bench)
    assert got["slot_is_exactly_the_deadline"] and got["planned"] == got["posted"] == "Tue 29 Dec 11:00"
    assert got["forecast_equals_action"] and got["all_four_posted_as_planned"]


def test_no_weekly_pattern_of_up_to_three_reels_loses_a_carousel(bench):
    """Acceptance 5: the capacity model on the real order. Up to 3 Reels a week no carousel lapses in any of the 63
    patterns; from 4 a week the slot count binds: 3/k post, never fewer than newest first."""
    got = M.part_capacity(bench)
    assert sum(got[f"{k}_a_week"]["patterns"] for k in (1, 2, 3)) == 63
    assert [got[f"{k}_a_week"]["lapses"] for k in (1, 2, 3)] == [0, 0, 0]
    for k in (4, 5, 6, 7):
        row = got[f"{k}_a_week"]
        assert row["share_min"] == row["share_max"] == round(3 / k, 4) and row["below_newest"] == 0
    assert all(got[f"{k}_a_week"]["below_newest"] == 0 for k in (1, 2, 3))


def test_the_replays_post_what_the_windows_allow(bench):
    """Acceptance 6: Oct/Nov 4 of 5, the 18 Dec state 3 of 4, today's bookings with the remake that was let expire
    5 of 5; the model is the slot loop (the same slots on the fixture)."""
    got = M.part_replay(bench)
    assert [(got[n]["posted"], got[n]["of"]) for n in ("oct_nov", "dec18", "today_plus_the_remake")] == [
        (4, 5), (3, 4), (5, 5)]
    assert got["model_equals_the_slot_loop_on_the_fixture"]


def test_a_record_of_a_slot_lost_before_rc86_still_reads_true(bench):
    """A booking that expired newest first keeps its record ("newer"): it is read without claiming a deadline."""
    from src.posting_view import why_words
    old = {"kind": "slot", "slot": "2026-12-24T19:00:00-05:00", "to": '"The Medieval Book"', "newer": True}
    assert why_words(old, past=True).startswith('the carousel of "The Medieval Book", which goes first, took its')
    new = {**old, "sooner": True}
    assert why_words(new).startswith('the carousel of "The Medieval Book", whose deadline is earlier, takes its')
    assert "newer" not in why_words(old) + why_words(new)


# ------------------------------------------------------------------ 2. told at booking

@pytest.fixture
def six(bench):
    """Today's four and two more episodes approved that afternoon: the sixth's three slots all go to carousels
    whose deadlines are earlier. One pass of the posting loop has run."""
    db, ids = bench.build("six", M.MORE, M.TODAY_NOW)
    coord = bench.coordinator(db)
    coord._post_carousel_if_due(M.TODAY_NOW)
    return bench, db, ids, coord


def test_a_carousel_without_a_slot_is_said_within_one_pass_of_its_booking(bench):
    """Acceptance 9: one more episode than slots. The Needs-you notice is there after one pass, while its Reel is
    only booked (it came once the Reel had posted, days later); it is written once more, with its actions, when its
    Reel has posted (in the clean chat the one item of its booking's key); its expiry leaves exactly one Info notice
    and stores the true reason; and the plan stays what the loop does."""
    got = M.part_booking(bench)
    six = got["six_carousels"]
    assert six["without_a_slot"] == six["expired"] == ["ep6"] and six["notices_after_one_pass"] == {"ep6": 1}
    assert six["notices_per_carousel"] == {"gol_gumbaz": 0, "richat": 0, "voynich": 0, "colossi": 0, "ep5": 0,
                                           "ep6": 2}
    assert six["of_which_with_actions"]["ep6"] == 1
    assert six["expiry_notices_per_expired"] == {"ep6": 1}
    assert six["stored_reason"] == {"ep6": "no carousel slot before its deadline"}
    assert (six["posted"], six["plan_vs_action_mismatches"]) == (5, 0) and six["slots_checked"] >= 6
    dec18 = got["dec18_four_carousels_three_slots"]
    assert dec18["without_a_slot"] == dec18["expired"] == ["voynich"]
    assert dec18["notices_after_one_pass"] == {"voynich": 1}
    assert dec18["expiry_notices_per_expired"] == {"voynich": 1} and dec18["posted"] == 3
    assert max(dec18["of_which_with_actions"].values()) == 1
    assert (got["receipts_equal_plan"], got["receipts_of"]) == (4, 4)


POSTED = M.at("2026-12-25 19:00")   # an hour after the sixth Reel's slot: it has posted


def _to_its_reel(six):
    bench, db, ids, coord = six
    bench.daemon(coord, ids, M.MORE, M.TODAY_NOW + timedelta(minutes=1), POSTED)
    return bench, db, ids, coord


def _plain(text):
    for word in ("allocation", "eligible", "rank"):
        assert word not in text.lower()


def test_while_its_reel_is_booked_the_notice_names_who_holds_the_slot_and_offers_no_action(six):
    """Said at booking, the loss is a forecast: the item says so, names the carousel that holds the slot and where
    the episode can still be moved, and offers neither Post anyway nor Let it expire (a Post anyway chosen on a
    forecast named a slot that did not hold once its Reel's booking moved: docs/reviews/rc86-carousel-2026-12-20/
    README.md, "Post anyway")."""
    bench, db, ids, coord = six
    (when, text, buttons, group), = bench.needs(coord)
    holder, loser = html.escape(_label(db, ids["gol_gumbaz"])), html.escape(_label(db, ids["ep6"]))
    assert group == "needs" and "<b>Carousel without a slot</b>" in text and f"<b>{loser}</b>" in text
    assert ("Its carousel has no slot before its deadline, Fri 01 Jan 18:00 ABT (19:00 EST audience): the carousel "
            f"of {holder}, whose deadline is earlier, takes its carousel slot, Tue 29 Dec 11:00 ABT" in text)
    assert "Its Reel has not posted yet: this is the plan as booked, and it changes if the bookings do." in text
    assert "Post anyway and Let it expire are offered here once its Reel has posted." in text
    assert not buttons   # the earlier chat; the clean chat's item opens its Posting page (the test below)
    _plain(text)
    coord._post_carousel_if_due(M.TODAY_NOW + timedelta(minutes=30))   # said once
    assert len(bench.needs(coord)) == 1


def test_once_its_reel_has_posted_the_notice_says_what_each_button_does(six):
    bench, db, ids, coord = _to_its_reel(six)
    first, (when, text, buttons, group) = bench.needs(coord, ids["ep6"])
    holder = html.escape(_label(db, ids["gol_gumbaz"]))
    assert when > M.at("2026-12-25 18:00") and "Its Reel has not posted yet" not in text
    assert ("\u25b6\ufe0f Post anyway: it posts at Tue 29 Dec 11:00 ABT (12:00 EST audience), after the checks every "
            f"carousel passes; the carousel of {holder} then has no slot before its deadline, Tue 29 Dec 11:01 ABT "
            "(12:01 EST audience), and expires then unless a slot comes free." in text)
    assert "\u23f9 Let it expire: it expires now and is not posted; this can't be undone." in text
    assert "it posts if a carousel slot comes free before its deadline" in text
    assert [b["text"] for row in buttons for b in row] == ["\u25b6\ufe0f Post anyway", "\u23f9 Let it expire"]
    assert all(len(b["text"]) <= 28 for row in buttons for b in row)
    _plain(text)
    assert len(bench.needs(coord)) == 2   # no other carousel was said anything


def test_the_screens_say_it_as_the_notice_does(six):
    """Posting warns, the episode screen says the plan is as booked and offers no action until its Reel has posted,
    and the load line counts it (fix round 1: six carousels, five with a slot)."""
    bench, db, ids, coord = six
    pv = bench.pv
    panel = posting_page.panel(db)[0]
    assert "no free time yet · " in panel
    assert "🖼 6 carousels waiting, 5 with a slot; 1 has none before its deadline" in panel.splitlines()
    text, buttons = pv.posting_episode(db, ids["ep6"]["run_id"])
    assert "Won't post: its carousel has no carousel slot before its deadline" in text
    assert ("this is the plan as booked, and it changes if the bookings do" in text
            and "whose deadline is earlier" in text)
    assert "Waiting: no carousel slot before its deadline" in text
    assert "Post anyway and Let it expire are offered once it has posted." in text
    assert not {"\u25b6\ufe0f Post anyway", "\u23f9 Let it expire"} & {b["text"] for row in buttons for b in row}
    bench, db, ids, coord = _to_its_reel(six)
    text, buttons = pv.posting_episode(db, ids["ep6"]["run_id"])
    assert "Post anyway posts it at Tue 29 Dec 11:00 ABT" in text and "post it anyway, or it expires then" in text
    assert {"\u25b6\ufe0f Post anyway", "\u23f9 Let it expire"} <= {b["text"] for row in buttons for b in row}
    for name in ("gol_gumbaz", "ep5"):   # a carousel with a slot shows it, and no action
        assert "Let it expire" not in str(pv.posting_episode(db, ids[name]["run_id"])[1])


def test_post_anyway_waits_for_the_reel_then_names_the_slot_and_the_other_carousel_is_told(six):
    """While its Reel is only booked Post anyway changes nothing (it is not offered; an old button gets this). Once
    it has posted the reply names the plan's slot; the carousel that gives the slot up gets its own notice on the
    next pass, as the reply says, and one Info notice when it expires; one carousel a day throughout."""
    bench, db, ids, coord = six
    early = coord.post_carousel_anyway(ids["ep6"]["car"])
    assert not early.done and "which has not posted yet" in early and "Nothing was changed." in early
    assert "priority" not in bench.carousel(db, ids["ep6"])["detail"]
    _to_its_reel(six)
    reply = coord.post_carousel_anyway(ids["ep6"]["car"])
    assert reply.done and "posts at its next carousel slot, Tue 29 Dec 11:00 ABT" in reply
    assert "It goes ahead of the other waiting carousels." in reply and "newer" not in reply
    assert f"The carousel of {html.escape(_label(db, ids['gol_gumbaz']))} gives up that slot" in reply
    coord._post_carousel_if_due(POSTED + timedelta(minutes=30))
    assert len(bench.needs(coord, ids["gol_gumbaz"])) == 1
    posted = bench.daemon(coord, ids, M.MORE, POSTED + timedelta(hours=1), M.at("2027-01-09 23:00"), every=120)
    assert M.abt(posted["ep6"]) == "Tue 29 Dec 11:00" and posted["gol_gumbaz"] is None
    days = [s.date() for s in posted.values() if s]
    assert len(days) == len(set(days)) == 5
    assert len(bench.expiry_notes(coord, db, ids["gol_gumbaz"])) == 1


def test_let_it_expire_stores_the_true_reason(six):
    bench, db, ids, coord = _to_its_reel(six)
    reply = coord.expire_spaced_carousel(ids["ep6"]["car"])
    post = bench.carousel(db, ids["ep6"])
    assert reply.done and "you let it expire (no carousel slot before its deadline)" in reply
    assert post["status"] == "expired" and post["detail"]["reason"] == "no carousel slot before its deadline"
    assert post["detail"]["by"] == "operator"
    assert bench.pv.status_words(db, post) == "expired: you let it expire (no carousel slot before its deadline)"
    assert "sensitive-topic spacing" not in reply + bench.pv.posting_episode(db, ids["ep6"]["run_id"])[0]


def test_a_slot_that_comes_free_withdraws_the_loss_said_at_booking(six):
    """The loss said at booking is a forecast. When the plan gives the carousel a slot again (here the carousel
    that held it is cancelled), its booking drops the record, so no later expiry could store that loss as its
    reason and nothing acts on it."""
    bench, db, ids, coord = six
    assert len(bench.needs(coord, ids["ep6"])) == 1
    assert bench.carousel(db, ids["ep6"])["detail"]["spacing_why"]["kind"] == "slot"
    db.update_scheduled_post(ids["gol_gumbaz"]["car"], "cancelled")
    coord._post_carousel_if_due(M.TODAY_NOW + timedelta(minutes=30))
    detail = bench.carousel(db, ids["ep6"])["detail"]
    assert "spacing_why" not in detail and "deadline" not in detail
    reply = coord.expire_spaced_carousel(ids["ep6"]["car"])
    assert not reply.done and bench.carousel(db, ids["ep6"])["status"] == "waiting"
    plan, _ = bench.plan(db, ids, M.TODAY_NOW + timedelta(minutes=31))
    assert M.abt(plan["ep6"]) == "Thu 31 Dec 11:00"
    assert len(bench.needs(coord)) == 1


def test_in_the_clean_chat_it_is_one_item_from_its_booking_to_the_slot_that_comes_free(carousel_week, monkeypatch,
                                                                                      frozen, tmp_path):
    """One open item per carousel, under its booking's key. Plain r2 (Reel posted Monday) and a plain episode whose
    Reel is booked half an hour later share their only carousel slot, Thursday; r2's deadline is the earlier. The
    item is raised while that Reel is only booked (its one action opens the episode on Posting), written again with
    Post anyway and Let it expire once the Reel has posted, and closed by itself when the plan gives the carousel
    a slot (r2's booking is cancelled); the booking then keeps nothing of the notice."""
    db, monday, _bot, _fake = qf73._clean_desk(carousel_week, monkeypatch)
    db.update_scheduled_post(qf73._carousel(db, "r0")["id"], "cancelled")
    reel_at = monday + timedelta(minutes=30)
    reel = qf73._another(db, tmp_path, "r5", "2", reel_at, posted=False)
    key = f"post-failed:{qf73._carousel(db, 'r5')['id']}"

    def items():
        return [i for i in qf73._carousel_items(db) if i["dedupe_key"] == key]
    qf73._passes(carousel_week, frozen, monday, 2)
    (item,) = items()
    assert item["section"] == "needs" and item["title"].startswith("Carousel without a slot")
    assert [a["callback_data"] for a in item["actions"]] == [f"cpost:{db.run_key('r5')}"]
    qf73._reel_posted(db, "r5", reel, reel_at)
    qf73._passes(carousel_week, frozen, monday + timedelta(hours=2), 2)
    (item,) = items()
    assert [a["text"] for a in item["actions"]] == ["\u25b6\ufe0f Post anyway", "\u23f9 Let it expire"]
    assert qf73._carousel_items(db) == [item]
    db.update_scheduled_post(qf73._carousel(db, "r2")["id"], "cancelled")
    qf73._passes(carousel_week, frozen, monday + timedelta(hours=4), 2)
    assert items() == []
    detail = qf73._carousel(db, "r5")["detail"]
    assert not {"plan_alert", "slot_alert", "notice_offer", "spacing_why"} & set(detail)
    qf73._passes(carousel_week, frozen, monday + timedelta(hours=6), 9 * 24, every=60)
    assert carousel_week.posted == [("r5", "Thu")]


# ------------------------------------------------------------------ 3. true receipts

def _book(bench, db, coord, name, title, reel_at):
    """One more episode approved now, through the real follower booking (its drawn carousel on disk)."""
    ps = bench.ps
    run_id = "run_" + name
    run_dir = bench.work / "booked" / run_id
    (run_dir / "carousel").mkdir(parents=True)
    (run_dir / "carousel" / "carousel_slide_01.jpg").write_bytes(b"x")
    with db._conn() as conn:
        topic = conn.execute("SELECT id FROM topics LIMIT 1").fetchone()["id"]
    db.create_run(run_id, topic)
    db.update_run(run_id, "approved", master_video_path=run_dir / "m.mp4", script_payload={"title": title})
    slot = ps.reel_time(reel_at.astimezone(ps.tz()).date())
    db.add_scheduled_post(run_id, "reel", slot.astimezone(UTC).isoformat(), [])
    return [x for x in coord._book_followers(run_id, run_dir, slot) if x.startswith("🖼")]


def test_the_approval_receipt_names_the_plans_slot_or_says_there_is_none(bench):
    """The fifth episode's window opens on Tue 29 Dec, which the plan gives to a carousel with an earlier deadline:
    its receipt names Thu 31 Dec (it named Tue 29 Dec, its first carousel slot 48 h after the Reel). The sixth has
    no slot: its receipt says so and why, and when its choice comes (it named Tue 29 Dec as well)."""
    db, ids = bench.build("receipts", M.TODAY, M.TODAY_NOW)
    coord = bench.coordinator(db)
    fifth = _book(bench, db, coord, "ep5", "Episode five", M.at("2026-12-24 11:00"))
    assert fifth == ["🖼 Carousel: Thu 31 Dec 11:00 ABT (12:00 EST audience) (the first carousel slot free for it)"]
    sixth = _book(bench, db, coord, "ep6", "Episode six", M.at("2026-12-25 18:00"))
    holder = _label(db, ids["gol_gumbaz"])
    assert sixth == ["🖼 Carousel waiting: no carousel slot before its deadline, Fri 01 Jan 18:00 ABT (19:00 EST "
                     f"audience): the carousel of {holder}, whose deadline is earlier, takes its carousel slot, Tue "
                     "29 Dec 11:00 ABT (12:00 EST audience); Post anyway and Let it expire are offered once its "
                     "Reel has posted"]
    said = len(bench.needs(coord))
    coord._post_carousel_if_due(M.TODAY_NOW)
    assert len(bench.needs(coord)) == said + 1     # its notice comes all the same, on the next pass
    first = _book(bench, db, coord, "ep7", "Episode seven", M.at("2026-12-26 11:00"))
    assert first == ["🖼 Carousel waiting: no carousel slot before its deadline, Sat 02 Jan 11:00 ABT (12:00 EST "
                     f"audience): the carousel of {holder}, whose deadline is earlier, takes its carousel slot, Tue "
                     "29 Dec 11:00 ABT (12:00 EST audience); Post anyway and Let it expire are offered once its "
                     "Reel has posted"]


def test_post_nows_reply_names_the_slot_the_plan_gives_once_the_reel_has_posted(bench):
    """Post now on the first carousel's Reel: its window now opens on Tue 22 Dec, which the plan gives to the
    carousel whose deadline is earlier; the reply names Wed 23 Dec, the slot it posts at (it named Tue 22 Dec)."""
    db, ids = bench.build("postnow", M.TODAY, M.TODAY_NOW)
    coord = bench.coordinator(db)
    reply = coord.post_now(ids["gol_gumbaz"]["run_id"])
    assert "the carousel Wed 23 Dec 11:00 ABT (12:00 EST audience)." in reply and "Tue 22 Dec" not in reply
    posted = bench.daemon(coord, ids, [e for e in M.TODAY if e["run"] != "gol_gumbaz"], M.TODAY_NOW,
                          M.at("2027-01-02 23:00"))
    assert M.abt(posted["gol_gumbaz"]) == "Wed 23 Dec 11:00" and all(posted.values())


def test_redraws_reply_says_so_when_an_earlier_choice_holds_its_only_slot(bench):
    """Two carousels share their only slot. Post anyway was chosen for one; the other, held and then redrawn, gets
    no slot: the reply says it waits and why (it said it posts in that slot), and the notice it promises comes."""
    episodes = [
        {"run": "a", "title": "Episode A", "made": "2026-12-18T19:00:00+00:00",
         "reel": ("posted", M.at("2026-12-21 18:01"))},
        {"run": "b", "title": "Episode B", "made": "2026-12-18T20:00:00+00:00",
         "reel": ("posted", M.at("2026-12-21 18:02"))},
    ]
    now = M.at("2026-12-22 08:00")
    db, ids = bench.build("redraw", episodes, now)
    coord = bench.coordinator(db)
    coord._post_carousel_if_due(now)
    assert len(bench.needs(coord, ids["b"])) == 1                      # b's deadline is the later: it has no slot
    assert coord.post_carousel_anyway(ids["b"]["car"]).done            # the operator chooses b for Thu 24 Dec
    db.update_scheduled_post(ids["a"]["car"], "failed", detail={"held": True, "error": "held at its slot: x"})
    bench.clock.at = now + timedelta(hours=1)
    reply = coord.redraw_carousel(ids["a"]["car"])
    assert reply.done and "is drawn again and is waiting: no carousel slot before its deadline" in reply
    assert f"the carousel of {html.escape(_label(db, ids['b']))}, which you chose to post anyway," in reply
    assert "a notice says what you can do" in reply and "posts Thu" not in reply
    coord._post_carousel_if_due(now + timedelta(hours=1))
    assert len(bench.needs(coord, ids["a"])) == 1


# ------------------------------------------------------------------ 4. the expiry is said

def test_a_carousel_whose_reel_never_posted_expires_with_one_notice_saying_so(bench):
    """An expiry the plan did not cause (its Reel stayed booked and never posted) is said once too, as what it is."""
    db, ids = bench.build("late", M.TODAY, M.TODAY_NOW)
    coord = bench.coordinator(db)
    others = [e for e in M.TODAY if e["run"] != "colossi"]          # the fourth Reel never posts
    bench.daemon(coord, ids, others, M.TODAY_NOW, M.at("2027-01-07 23:00"))
    post = bench.carousel(db, ids["colossi"])
    notes = bench.expiry_notes(coord, db, ids["colossi"])
    assert post["status"] == "expired" and len(notes) == 1
    assert ("it waited past its deadline, Wed 30 Dec 18:00 ABT (19:00 EST audience), and its Reel had not posted"
            in notes[0][1])
    assert "reason" not in (post["detail"] or {})
    assert [n for n in coord.said if n[3] == "needs"] == []


# ------------------------------------------------------------------ 5. the load

def test_posting_and_slots_show_the_load_only_when_a_waiting_carousel_has_no_slot(bench):
    line = "🖼 4 carousels waiting, 3 with a slot; 1 has none before its deadline"
    db, ids = bench.build("dec18", M.DEC18, M.DEC18_NOW)
    assert line in posting_page.panel(db)[0].splitlines()
    assert line in bench.pv.slots_screen(db, 0, M.DEC18_NOW)[0].splitlines()
    db, ids = bench.build("today", M.TODAY, M.TODAY_NOW)
    assert "carousels waiting" not in posting_page.panel(db)[0] + bench.pv.slots_screen(db, 0, M.TODAY_NOW)[0]
    assert bench.pv.carousel_outlook(db, M.TODAY_NOW)["load"] == (4, 4)   # four wait, the plan places four
