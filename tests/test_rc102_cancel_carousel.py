"""⏹ Cancel carousel (rc102): a waiting carousel is cancelled from its episode's page or with /posts cancel N, and the
answer says whether it can be booked again. Production, 28 December 2026: the bot offered no way to."""
from datetime import timedelta

import pytest

from src import slide_fix
from src.control import make_command_handler
from src.posting_view import NOT_CANCELLED_PHOTOS, REBOOK_LABEL
from src.telegram_commands import normalise_command
from tests import test_rc102_slide_fix as fix
from tests.test_qf81_lazy_carousels import TUE, _Frozen, _slot
from tests.test_rc102_slide_fix import carousel, corrected, reel_side

coord, world = fix.coord, fix.world


@pytest.fixture
def tap(world, monkeypatch):
    _Frozen.now_value = TUE
    monkeypatch.setattr("src.posting_view.episode_by_number", lambda db, n: "r1" if n == "1" else None)
    return make_command_handler(world.db, lambda: None, lambda: "", run_actions={
        "cancelpost": world.cancel_post, "rebook": world.rebook_followers, "slidefix": world.correct_slides})


def taps(page):
    return {b["text"]: b.get("callback_data", "") for row in page[1] for b in row}


def press(tap, page, text):
    command, _, args = taps(page)[text].partition(":")
    return tap(command, args)


def typed(tap):
    return tap(*normalise_command("posts", "cancel 1"))


@pytest.mark.parametrize("way", ["button", "typed"])
def test_it_is_asked_then_cancelled_alone_and_can_be_booked_again(world, tap, way):
    before, key = reel_side(world), str(world.db.run_key("r1"))
    page = tap("cpost", key)
    assert list(taps(page)).index("⏹ Cancel carousel") == list(taps(page)).index("🕐 Change carousel time") + 1
    asked = press(tap, page, "⏹ Cancel carousel") if way == "button" else typed(tap)
    assert "Cancel this booking?" in asked[0] and "Its Reel is not touched. It can be booked again: " in asked[0]
    assert carousel(world)["status"] == "waiting"
    done = press(tap, asked, "✅ Yes, cancel it")
    assert "Carousel booking cancelled" in done[0] and "It can be booked again: " in done[0]
    assert carousel(world)["status"] == "cancelled" and reel_side(world) == before
    assert "⏹ Cancel carousel" not in taps(done)
    assert "Book carousel again?" in press(tap, done, REBOOK_LABEL)[0]
    _slot(world, TUE)
    assert [run for run, *_ in world.posted] == ["r2"]


def test_with_no_time_left_it_says_so_and_offers_nothing(world, tap):
    _Frozen.now_value = TUE + timedelta(days=20)
    key = str(world.db.run_key("r1"))
    done = press(tap, press(tap, tap("cpost", key), "⏹ Cancel carousel"), "✅ Yes, cancel it")
    assert "It can&#x27;t be booked again: no carousel time is left for it. The last one was " in done[0]
    assert REBOOK_LABEL not in taps(done) and REBOOK_LABEL not in done[0]
    assert "not offered" in tap("rebookask", key)[0]                      # an older page's button


def test_one_whose_reel_is_still_booked_is_offered_again_after_it(world, tap):
    db = world.db
    reel = next(p for p in db.list_scheduled_posts(("published",), run_id="r1") if p["kind"] == "reel")
    db.update_scheduled_post(reel["id"], "pending", due_at=(TUE + timedelta(hours=9)).isoformat())
    db.update_run("r1", "scheduled")
    assert f"cancelpost:{reel['id']}" in taps(typed(tap)).values()         # typed: the Reel, as before
    before = reel_side(world)
    done = press(tap, press(tap, tap("cpost", str(db.run_key("r1"))), "⏹ Cancel carousel"), "✅ Yes, cancel it")
    assert "Once its Reel has posted, its page offers to book the carousel again." in done[0]
    assert reel_side(world) == before and db.booking_open(reel["id"])


def test_one_being_posted_is_not_cancelled(world, tap):
    post = carousel(world)
    asked = taps(tap("cancelask", str(post["id"])))["✅ Yes, cancel it"]
    world.db.update_scheduled_post(post["id"], "posting")
    refused = NOT_CANCELLED_PHOTOS.format(name="carousel")
    assert refused in typed(tap)[0]
    assert refused in tap("cancelpost", asked.partition(":")[2])[0]        # a question left open
    assert "⏹ Cancel carousel" not in taps(tap("cpost", str(world.db.run_key("r1"))))
    assert [p["id"] for p in world.db.list_scheduled_posts(("posting",))] == [post["id"]]


@pytest.mark.parametrize("way", ["button", "typed"])
def test_a_held_correction_comes_back_with_the_carousel(world, tap, way):
    before = reel_side(world)
    open_fix = corrected(world)
    asked = typed(tap) if way == "typed" else press(tap, tap("cpost", str(world.db.run_key("r1"))), "⏹ Cancel carousel")
    comes_back = "It then comes back held, with the correction of its slides as it is now."
    assert comes_back in asked[0]
    done = press(tap, asked, "✅ Yes, cancel it")
    assert comes_back in done[0] and carousel(world)["status"] == "cancelled" and reel_side(world) == before
    assert slide_fix.GONE in slide_fix.use(world, "r1", open_fix["seal"])
    said = len(world.alerts)
    slide_fix.resume(world)
    assert len(world.alerts) == said                                       # nothing rings for what is cancelled
    world.rebook_followers("r1")
    assert slide_fix.is_held(fix._carousels(world, "r1")[-1])              # never the words you called wrong
    assert slide_fix.use(world, "r1", open_fix["seal"]).startswith("✅")


def test_a_failed_booking_that_no_correction_holds_is_still_nothing_to_cancel(world, tap):
    world.db.update_scheduled_post(carousel(world)["id"], "failed", detail={"held": True, "error": "held at its slot"})
    assert "no longer pending" in world.cancel_post(carousel(world)["id"]) and "Nothing to cancel" in typed(tap)[0]
