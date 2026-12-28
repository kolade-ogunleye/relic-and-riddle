"""rc86, carousel part 2: carousel days per platform (FACEBOOK_CAROUSEL_DAYS).

Production runs carousels on all seven days, so the Facebook text posts and photo cards, which keep off every
carousel day, have no day left. With FACEBOOK_CAROUSEL_DAYS a carousel whose slot is on a carousel day that is not
a Facebook carousel day goes to Instagram only, and the text posts and photo cards keep off the Facebook carousel
days alone. One helper answers "which platforms on this day" (post_schedule.carousel_platforms); it is read at the
slot, and every screen before the slot reads the same.

The fixture is part 1's: the carousel bookings of 2026-12-20 14:00 ABT (docs/reviews/rc86-carousel-2026-12-20/
measure.py), here with production's seven carousel days. The uploads go through the real slot loop, the real
_post_photos, MetaPublisher and Upload-Post client; only the HTTP call is a stand-in, and it counts."""
import itertools
import json
import logging
import os
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
import test_rc86_carousel_order as order

from src import config, control, fb_photo_card, fb_text_post as ft, post_schedule, posting_view as pv, publisher
from src import posting_page
from src.telegram_ui import long_labels

M = order.M
bench = order.bench
ROOT = Path(__file__).resolve().parent.parent
WEEK = list(post_schedule.WEEKDAYS)
MIDWEEK = ["tue", "wed", "thu"]
CAPTION = "Swipe the rooms.\n#StoneCity"
ONLY = "Instagram only"


def _days(monkeypatch, carousel, facebook):
    """CAROUSEL_DAYS and FACEBOOK_CAROUSEL_DAYS as src/config.py holds them (None: unset). The photo cards are on: the
    setting keeps days free for them and counts for nothing without them (rc99)."""
    monkeypatch.setattr(config, "FB_PHOTO_CARDS", True)
    monkeypatch.setattr(config, "CAROUSEL_DAYS", list(carousel))
    monkeypatch.setattr(config, "FACEBOOK_CAROUSEL_DAYS", facebook, raising=False)


# ------------------------------------------------------------------ R1. the setting

@pytest.mark.parametrize("raw, carousel, days, says", [
    (None, WEEK, None, ""),                                   # unset: every carousel day
    ("", WEEK, None, ""), (" , ", WEEK, None, ""),            # empty: the same
    ("tue,wed,thu", WEEK, MIDWEEK, ""),
    (" Tuesday , THU,tue ", WEEK, ["tue", "thu"], ""),        # read as CAROUSEL_DAYS is: three letters, any case
    ("tue,someday", WEEK, None, "someday"[:3]),               # not a weekday: the whole value is set aside
    ("mon,tue,sun", MIDWEEK, ["tue"], "mon, sun"),            # outside CAROUSEL_DAYS: ignored, named
    ("mon", MIDWEEK, [], "mon"),                              # no carousel day named: none goes to Facebook
])
def test_the_setting_is_read_as_a_subset_of_the_carousel_days(raw, carousel, days, says):
    got, note = config.facebook_carousel_days(raw, carousel)
    assert got == days and (says in note if says else note == "")
    assert note.count("\n") == 0                              # one line for the log


def _import_config(**env):
    """src.config imported by a fresh process with these settings: (FACEBOOK_CAROUSEL_DAYS, the lines it logged
    while it was read, the line it keeps for the daemon's start)."""
    code = ("import json, logging, sys; logging.basicConfig(stream=sys.stderr, format='LOG %(message)s'); "
            "from src import config; "
            "print(json.dumps([config.FACEBOOK_CAROUSEL_DAYS, config.facebook_carousel_days_note]))")
    clean = {k: v for k, v in os.environ.items() if k not in ("CAROUSEL_DAYS", "FACEBOOK_CAROUSEL_DAYS")}
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env={**clean, **env}, capture_output=True,
                          text=True, timeout=120, check=True)
    days, note = json.loads(done.stdout.strip().splitlines()[-1])
    return days, [line for line in done.stderr.splitlines()
                  if line.startswith("LOG ") and "FACEBOOK_CAROUSEL_DAYS" in line], note


def test_at_start_an_unset_setting_changes_nothing_and_a_day_outside_is_said_once():
    """Nothing is logged while the settings are read (the log's file does not exist yet): what was set aside is
    kept, one line, and the daemon says it once logging is set up (tests/test_rc86_carousel_fix2.py)."""
    assert _import_config() == (None, [], "")                 # the default: an install changes nothing
    days, said, note = _import_config(CAROUSEL_DAYS="tue,wed,thu", FACEBOOK_CAROUSEL_DAYS="mon,tue,thu")
    assert days == ["tue", "thu"] and said == [] and "names mon, which CAROUSEL_DAYS does not" in note
    days, said, note = _import_config(CAROUSEL_DAYS="tue,wed,thu", FACEBOOK_CAROUSEL_DAYS="tue,thx")
    assert days is None and said == [] and "not a weekday" in note and note.count("\n") == 0


@pytest.mark.parametrize("carousel, facebook, both, alone", [
    (WEEK, None, WEEK, []), (MIDWEEK, None, MIDWEEK, []),     # unset: as before on every weekday
    (WEEK, MIDWEEK, MIDWEEK, ["mon", "fri", "sat", "sun"]),   # production's days with the recommended value
    (MIDWEEK, ["tue", "mon"], ["tue"], ["wed", "thu"]),       # a day patched in outside CAROUSEL_DAYS still has no slot
    (WEEK, [], [], WEEK),
])
def test_one_helper_says_which_platforms_a_days_carousel_goes_to(monkeypatch, carousel, facebook, both, alone):
    _days(monkeypatch, carousel, facebook)
    monday = date(2026, 12, 21)
    for n, name in enumerate(WEEK):
        want = (("instagram", "facebook") if name in both else ("instagram",) if name in alone else ())
        day = monday + timedelta(days=n)
        noon = datetime(day.year, day.month, day.day, 12, tzinfo=post_schedule.tz())
        assert post_schedule.carousel_platforms(name) == want, name
        assert post_schedule.carousel_platforms(day) == post_schedule.carousel_platforms(noon) == want, name
        assert bool(post_schedule.carousel_time(day)) == bool(want)   # CAROUSEL_DAYS alone decides the slot


# ------------------------------------------------------------------ R4. text posts and photo cards

def _feed(monkeypatch, text="mon:F1,fri:F2", photo="sat,sun", text_on=True):
    monkeypatch.setattr(config, "FB_TEXT_POSTS", text_on)
    monkeypatch.setattr(config, "FB_PHOTO_CARDS", True)
    monkeypatch.setattr(config, "FB_TEXT_POST_DAYS", [d for d in text.split(",") if d])
    monkeypatch.setattr(config, "FB_PHOTO_CARD_DAYS", [d for d in photo.split(",") if d])
    monkeypatch.setattr(config, "FB_TEXT_POST_TIME", "09:00")


def test_text_posts_and_photo_cards_keep_off_the_facebook_carousel_days_only(monkeypatch):
    """Production: carousels on all seven days. Unset, the text posts and photo cards have no day (as before); with
    FACEBOOK_CAROUSEL_DAYS=tue,wed,thu they have the days they are set for."""
    _feed(monkeypatch)
    _days(monkeypatch, WEEK, None)
    assert ft.slot_days() == {} and fb_photo_card.slot_days() == []
    _days(monkeypatch, WEEK, MIDWEEK)
    assert ft.slot_days() == {"mon": "F1", "fri": "F2"} and fb_photo_card.slot_days() == ["sat", "sun"]
    _feed(monkeypatch, text="mon:F1,wed:F2,fri:F2", photo="thu,fri,sat")   # midweek both may go out (rc100)
    assert ft.slot_days() == {"mon": "F1", "wed": "F2", "fri": "F2"} and fb_photo_card.slot_days() == ["sat"]


@pytest.mark.parametrize("carousel", [MIDWEEK, WEEK, ["mon", "sat"], []])
def test_unset_the_feed_post_days_are_the_configured_days_minus_the_carousel_days(monkeypatch, carousel):
    """With the setting unset the result is the earlier rule's on every weekday: configured minus CAROUSEL_DAYS."""
    _feed(monkeypatch, text=",".join(f"{d}:F1" for d in WEEK), photo=",".join(WEEK), text_on=False)
    _days(monkeypatch, carousel, None)
    free = [d for d in WEEK if d not in carousel]
    assert list(ft.slot_days()) == [d for d in WEEK if d in free or d in ft.GRID_DAYS]
    assert fb_photo_card.slot_days() == free
    monkeypatch.setattr(config, "FB_TEXT_POSTS", True)        # the text posts then take those days first
    assert fb_photo_card.slot_days() == []


# ------------------------------------------------------------------ R5. one non-Reel Facebook feed post a day

FEEDS = [  # (FB_TEXT_POSTS, its days, the photo cards' days): each lane at its most, alone and together
    (True, WEEK, WEEK), (True, ["mon", "fri"], WEEK), (False, [], WEEK)]


def test_facebook_never_has_two_feed_posts_on_a_day_whatever_the_two_day_sets(monkeypatch, request):
    """Every CAROUSEL_DAYS set (2^7) with every FACEBOOK_CAROUSEL_DAYS value (2^7: each set of weekdays as the
    setting's text, the empty one being unset), read through the setting's own parser, over four weeks with every
    slot booked: a carousel in every carousel slot, a text post and a photo card in every slot of theirs. On no
    local day does Facebook get more than one of the three; and each lane has exactly the days the design gives it
    (so "none at all" would not pass)."""
    before = logging.root.manager.disable
    logging.disable(logging.WARNING)                          # the lanes log every day they leave out
    # logging.disable, not the attribute, restores it: it also clears the loggers' cached answers, which would
    # otherwise keep later tests' DEBUG and INFO lines out (the run-log tests failed on a shared CI worker)
    request.addfinalizer(lambda: logging.disable(before))
    start = date(2026, 12, 21)                                # a Monday
    days = [start + timedelta(days=n) for n in range(28)]
    names = [WEEK[d.weekday()] for d in days]
    _feed(monkeypatch)
    _days(monkeypatch, WEEK, None)
    sets = [[d for i, d in enumerate(WEEK) if mask >> i & 1] for mask in range(128)]
    checked = worst = 0
    for carousel, named in itertools.product(sets, sets):
        config.CAROUSEL_DAYS = carousel
        config.FACEBOOK_CAROUSEL_DAYS, _ = config.facebook_carousel_days(",".join(named), carousel)
        facebook = set(carousel) & set(named) if named else set(carousel)     # the design, stated apart
        for text_on, text_days, photo_days in FEEDS:
            config.FB_TEXT_POSTS = text_on
            config.FB_TEXT_POST_DAYS = [f"{d}:F1" for d in text_days]
            config.FB_PHOTO_CARD_DAYS = photo_days
            for day, name in zip(days, names, strict=True):
                platforms = post_schedule.carousel_platforms(day)
                assert bool(post_schedule.carousel_time(day)) == bool(platforms) == (name in carousel)
                on_facebook = "facebook" in platforms
                text = text_on and ft.slot_on(day) is not None
                photo = fb_photo_card.slot_on(day) is not None
                # from Tuesday to Thursday a text post may share the day with the grid, hours apart (rc100)
                both = 2 if text and name in ft.GRID_DAYS else 1
                assert on_facebook + text + photo <= both, (carousel, named, text_days, day)
                assert on_facebook == (name in facebook)
                assert text == (text_on and name in text_days and (name not in facebook or name in ft.GRID_DAYS))
                assert photo == (name not in facebook and not text)
                worst = max(worst, on_facebook + text + photo)
            checked += 1
    assert checked == 128 * 128 * len(FEEDS) and worst == 2


# ------------------------------------------------------------------ the real slot loop and upload

def _slides(run_dir):
    """Three drawn slides with their records, Instagram's copy and Facebook's (as tests/test_publisher.py's)."""
    photos = run_dir / "photos"
    photos.mkdir()
    (photos / "p.jpg").write_bytes(b"photo")
    (photos / "credits.json").write_text(json.dumps({"images": [{"file": "p.jpg", "license": "CC0"}]}),
                                         encoding="utf-8")
    for folder, content in (("carousel", b"IG"), ("carousel_fb", b"FB")):
        (run_dir / folder).mkdir()
        names = [f"carousel_slide_{n:02d}.jpg" for n in (1, 2, 3)]
        for name in names:
            (run_dir / folder / name).write_bytes(content)
        (run_dir / folder / "still_layout.json").write_text(
            json.dumps({name: {"recipe": {"photo": str(photos / "p.jpg")}} for name in names}), encoding="utf-8")
    return [str(run_dir / "carousel" / f"carousel_slide_{n:02d}.jpg") for n in (1, 2, 3)]


def _live(bench, db, ids, monkeypatch):
    """The coordinator with its real upload path: the slot loop's own call of _post_photos, the booking's claim,
    MetaPublisher.publish_photos and the Upload-Post client. Stand-ins: the HTTP call (every request is kept in
    coord.sent and answered as posted), the approval's binding and the caption's credits (their own tests:
    test_qf43, test_r5). coord.asked keeps what the loop passed to _post_photos for each booking."""
    for one in ids.values():
        files = _slides(Path(db.get_run(one["run_id"])["master_video_path"]).parent)
        db.update_scheduled_post(one["car"], "waiting", files=files)
    coord = bench.coordinator(db)
    del coord._post_photos                                    # the bench's stand-in: the real one from here on
    coord.publisher = publisher.MetaPublisher(db=db, publishers=[
        publisher.UploadPostPublisher(api_key="k" * 20, user="u", base_url="https://upload.invalid/api")])
    coord._binding_problem = lambda run_id, **kw: None
    coord._carousel_request = lambda run_id, payload, slides: (CAPTION, "")
    coord._carousel_repeat = lambda post, run: None
    coord.sent, coord.asked, real = [], {}, coord._post_photos

    def post_photos(post, run, kind, **kw):
        coord.asked[post["id"]] = kw
        coord.posted_at[post["id"]] = bench.ps.carousel_time(bench.clock.at.astimezone(bench.ps.tz()).date())
        return real(post, run, kind, **kw)
    coord._post_photos = post_photos

    def fake_post(url, headers, data, files, timeout):
        platforms = [v for k, v in data if k == "platform[]"]
        coord.sent.append({"at": bench.clock.at, "key": headers["Idempotency-Key"], "platforms": platforms,
                           "caption": dict(data)["title"], "photos": [f[1][1].read() for f in files],
                           "url": url})
        return SimpleNamespace(status_code=200, text="", json=lambda: {"success": True, "results": {
            p: {"success": True, "url": f"https://{p}.example/{headers['Idempotency-Key']}"} for p in platforms}})
    monkeypatch.setattr(requests, "post", fake_post)
    return coord


def _requests(coord, one):
    """(idempotency key, platforms, caption, photos) of each request made for this run, in order."""
    return [(s["key"], s["platforms"], s["caption"], s["photos"]) for s in coord.sent
            if s["key"].startswith(one["run_id"] + "-")]


def _both(one):
    """The two requests a carousel has always made, in their order, with their keys, captions and copies."""
    return [(f"{one['run_id']}-carousel-1", ["instagram"],
             publisher._batch_caption("carousel", CAPTION, ["instagram"]), [b"IG"] * 3),
            (f"{one['run_id']}-carousel-facebook-1", ["facebook"],
             publisher._batch_caption("carousel", CAPTION, ["facebook"]), [b"FB"] * 3)]


def _rows(db):
    """Every booking as stored (nothing is booked again or moved: this does not change)."""
    return sorted((p["id"], p["run_id"], p["kind"], p["status"], p["due_at"],
                   json.dumps(p.get("detail") or {}, sort_keys=True), json.dumps(p.get("files") or []))
                  for p in db.list_scheduled_posts(M.EVERY))


def _carousel_receipts(db, one):
    return [(p["status"], json.loads(p["response_payload_json"] or "{}")) for p in db.list_publications(one["run_id"])
            if p["channel"] == "upload-post:carousel"]


PLAN = {"richat": "Tue 22 Dec 18:00", "voynich": "Thu 24 Dec 18:00",      # production's four bookings on
        "gol_gumbaz": "Fri 25 Dec 11:00", "colossi": "Sat 26 Dec 18:00"}    # seven carousel days (the review's P1)
END = M.at("2026-12-27 12:00")


@pytest.fixture
def four(bench, monkeypatch):
    """Production's four bookings of 20 Dec, booked while FACEBOOK_CAROUSEL_DAYS was unset; then the setting is
    set to tue,wed,thu (a restart: settings are read at start)."""
    _days(monkeypatch, WEEK, None)
    db, ids = bench.build("four", M.TODAY, M.TODAY_NOW)
    coord = _live(bench, db, ids, monkeypatch)
    before = {"rows": _rows(db), "plan": bench.plan(db, ids, M.TODAY_NOW)[0],
              "posting": posting_page.panel(db)[0], "receipts": {
                  n: bench.receipt(coord, db, one, M.TODAY_NOW) for n, one in ids.items()}}
    _days(monkeypatch, WEEK, MIDWEEK)
    return bench, db, ids, coord, before


def test_bookings_made_before_the_setting_keep_their_days_and_nothing_is_booked_again(four):
    """R8, and the review's real-data check: the four keep their slots (Richat Tue, Voynich Thu, Gol Gumbaz Fri,
    Colossi Sat); no booking row changes when the setting does, nor on the first pass after it, and no notice is
    sent; while unset nothing read Instagram only."""
    bench, db, ids, coord, before = four
    assert {n: M.abt(s) for n, s in before["plan"].items()} == PLAN
    assert ONLY not in before["posting"] + "".join(before["receipts"].values())
    assert bench.plan(db, ids, M.TODAY_NOW)[0] == before["plan"] and _rows(db) == before["rows"]
    coord._post_carousel_if_due(M.TODAY_NOW)
    assert _rows(db) == before["rows"] and coord.said == [] and coord.sent == []


def test_before_its_slot_every_screen_says_instagram_only_for_the_two_and_not_for_the_others(four):
    """R7 and R8: Posting, the episode's page, Slots, Status and the booking receipt, read before the slot, give the
    answer the slot loop reads at it. No screen offers a retry, and every label fits a phone."""
    bench, db, ids, coord, _ = four
    posting, rows = posting_page.panel(db)
    slots = "\n".join(pv.slots_screen(db, week, M.TODAY_NOW)[0] for week in (0, 1))
    buttons = list(rows)
    for name, one in ids.items():
        short = pv.html.escape(db.run_name_within(one["run_id"], 20))
        carousel = next(line for line in posting.splitlines() if f" · {short} · Carousel" in line)
        episode, more = pv.posting_episode(db, one["run_id"])
        buttons += more
        receipt = bench.receipt(coord, db, one, M.TODAY_NOW)
        name_ = pv.html.escape(db.run_name_within(one["run_id"], 26))
        slot_row = next(line for line in slots.splitlines() if "🖼 Carousel" in line and name_ in line)
        only = name in ("gol_gumbaz", "colossi")
        said = [carousel, episode, receipt, slot_row]
        assert [ONLY in text for text in said] == [only] * 4, (name, said)
        if only:
            assert carousel.endswith(" · " + ONLY) and receipt.endswith(", " + ONLY)
            day = {"gol_gumbaz": "Friday", "colossi": "Saturday"}[name]
            assert f"  {ONLY}: {day} is not a Facebook carousel day (FACEBOOK_CAROUSEL_DAYS)." in episode.splitlines()
        assert "Retry" not in episode and "Facebook" not in carousel
    assert long_labels(buttons) == [] and not any("Retry" in b["text"] for row in buttons for b in row)
    # Status lists the next six posts: asked with one episode booked, its carousel's line says it too
    alone, one = bench.build("status", [e for e in M.TODAY if e["run"] == "colossi"], M.TODAY_NOW)
    line = next(x for x in control.status_text(alone, None).splitlines() if "Carousel" in x)
    assert M.abt(bench.plan(alone, one, M.TODAY_NOW)[0]["colossi"]) == "Sat 26 Dec 18:00"
    assert "Carousel Sat 26 Dec 18:00 ABT" in line and f", {ONLY} — " in line
    free = [line for line in slots.splitlines() if "🖼 Carousel" in line and "<b>free</b>" in line]
    assert free and {ONLY in line for line in free} == {True, False}   # a free slot says it too, on its days only


def test_at_its_slot_each_carousel_goes_where_the_days_say_and_the_requests_are_counted(four):
    """R2, R3, R6, R8 on the review's real-data check. Richat (Tue) and Voynich (Thu): the two requests a carousel
    has always made, same order, keys, captions and copies. Gol Gumbaz (Fri) and Colossi (Sat): exactly one
    request, Instagram's, under the key Instagram's request always had; nothing for Facebook anywhere: no request,
    no receipt, no failed platform, no retry, no held platform. Each posts in the slot it was booked for."""
    bench, db, ids, coord, before = four
    posted = bench.daemon(coord, ids, M.TODAY, M.TODAY_NOW, END)
    assert {n: M.abt(s) for n, s in posted.items()} == PLAN
    assert len(coord.sent) == 2 + 2 + 1 + 1
    assert all(s["url"] == "https://upload.invalid/api/upload_photos" for s in coord.sent)
    for name in ("richat", "voynich"):
        one = ids[name]
        assert _requests(coord, one) == _both(one) and coord.asked[one["car"]] == {}
        booking = bench.carousel(db, one)
        assert booking["status"] == "published" and pv.SENT_TO not in booking["detail"]
        assert [(s, r["platforms"]) for s, r in _carousel_receipts(db, one)] == [
            ("published", ["instagram"]), ("published", ["facebook"])]
        assert pv.carousel_reach(db, booking) == ""
    for name in ("gol_gumbaz", "colossi"):
        one = ids[name]
        assert _requests(coord, one) == _both(one)[:1], name                 # 1 request: Instagram's, unchanged
        assert coord.asked[one["car"]] == {"platforms": ["instagram"]}
        booking = bench.carousel(db, one)
        detail = booking["detail"]
        assert booking["status"] == "published" and detail[pv.SENT_TO] == ["instagram"]
        assert not detail.get("failed") and "held_platforms" not in detail and "retries" not in detail
        assert "facebook" not in json.dumps(detail).lower()
        receipts = _carousel_receipts(db, one)
        assert [(s, r["platforms"]) for s, r in receipts] == [("published", ["instagram"])]
        assert "facebook" not in json.dumps([r for _, r in receipts]).lower()
        # R6: the Facebook copy is neither posted nor failed nor pending, and nothing can send it later
        assert pv.photo_failed_platforms(detail) == {} and pv.carousel_feed_refusal(db, booking) is None
        assert pv._ask_consequence(db, "retrypost", str(one["car"]))[2] == "Nothing to retry for that booking."
        assert "Nothing to retry" in coord.retry_post(one["car"])
        episode, buttons = pv.posting_episode(db, one["run_id"])
        assert "🖼 <b>Carousel</b> · posted" in episode and "Retry" not in episode + json.dumps(buttons)
        assert f"  {ONLY}: Facebook was left out for its day. Its Facebook gallery is below." in episode.splitlines()
    assert len(coord.sent) == 6                               # the refused retries sent nothing
    # the episode is all posted either way: the same statuses for a both-platform episode and an Instagram-only one
    states = {n: sorted((p["kind"], p["status"]) for p in db.list_scheduled_posts(M.EVERY, run_id=one["run_id"]))
              for n, one in ids.items()}
    assert states["richat"] == [("carousel", "published"), ("reel", "published")]
    assert states["gol_gumbaz"] == [("carousel", "published"), ("fb_gallery", "pending"), ("reel", "published")]
    # what was said: one Info notice a carousel; the two say Instagram only, the others read as they always did
    done = {n: [t for _, t, _, g in coord.said if "Carousel posted" in t and pv.html.escape(
        db.run_label(one["run_id"])) in t] for n, one in ids.items()}
    assert all(len(v) == 1 for v in done.values())
    for name in ("richat", "voynich"):
        assert done[name][0] == f"✅ Carousel posted for {pv.html.escape(db.run_label(ids[name]['run_id']))}"
    for name in ("gol_gumbaz", "colossi"):
        assert (f". {ONLY}: today is not a Facebook carousel day (FACEBOOK_CAROUSEL_DAYS). Its gallery goes to "
                "Facebook ") in done[name][0]
    assert not [t for _, t, _, g in coord.said if g == "needs"]              # nothing failed, nothing is asked
    # nothing was booked again or moved: every Reel row is where it was
    assert bench.due_rows(db) == sorted((i, k, d) for i, _, k, _, d, _, _ in before["rows"] if k == "reel")


def test_unset_every_carousel_makes_the_two_requests_it_always_made(bench, monkeypatch):
    """R3's guard (it passes on the base too, by design: nothing changes while the setting is unset). All seven
    days, unset: every carousel makes both requests, with the call, record and notice as before."""
    _days(monkeypatch, WEEK, None)
    db, ids = bench.build("unset", M.TODAY, M.TODAY_NOW)
    coord = _live(bench, db, ids, monkeypatch)
    bench.daemon(coord, ids, M.TODAY, M.TODAY_NOW, END)
    assert len(coord.sent) == 8
    for one in ids.values():
        assert _requests(coord, one) == _both(one) and coord.asked[one["car"]] == {}
        detail = bench.carousel(db, one)["detail"]
        assert "carousel_platforms" not in detail and detail["status"] == "published"
    assert sorted(t for _, t, _, _ in coord.said) == sorted(
        f"✅ Carousel posted for {pv.html.escape(db.run_label(one['run_id']))}" for one in ids.values())


def test_a_facebook_retry_waits_for_a_facebook_carousel_day(four):
    """R6: what was approved for Facebook goes to Facebook only on a Facebook carousel day, by a retry as at a
    slot. Richat's carousel reached Instagram and not Facebook on Tuesday (its booking records the failed platform,
    as a partial publish does): its Retry is refused on Friday, with the reason and no request, and goes out on
    Wednesday, to Facebook alone under a retry key."""
    bench, db, ids, coord, _ = four
    one = ids["richat"]
    db.update_scheduled_post(one["car"], "unknown", detail={
        "status": "unknown", "error": "Partial publish", "failed": {"facebook": "refused"}, "posted_parts": 1})
    richat = bench.carousel(db, one)
    bench.clock.at = M.at("2026-12-25 09:00")                 # Friday: carousels go to Instagram only
    why = pv.carousel_feed_refusal(db, richat)
    assert why and why.startswith("Friday is not a Facebook carousel day (FACEBOOK_CAROUSEL_DAYS)")
    assert pv._ask_consequence(db, "retrypost", str(richat["id"]))[2] == why
    assert "Not retried" in coord.retry_post(richat["id"]) and coord.sent == []
    bench.clock.at = M.at("2026-12-23 09:00")                 # Wednesday: a Facebook carousel day
    assert pv.carousel_feed_refusal(db, richat) is None
    assert "posted" in coord.retry_post(richat["id"])
    assert [(s["platforms"], s["key"]) for s in coord.sent] == [
        (["facebook"], f"{one['run_id']}-carousel-1-retry1-facebook")]


def test_a_carousel_sent_to_instagram_only_is_never_retried_on_facebook(four):
    """R6 and R7: whatever its record says failed, a carousel that was for Instagram only has no Facebook retry: the
    one reader of a failed platform leaves Facebook out, so the retry, its question and its refusal never name it;
    an upload that never answered is checked on Instagram."""
    bench, db, ids, coord, _ = four
    one = ids["gol_gumbaz"]
    db.update_scheduled_post(one["car"], "unknown", detail={
        pv.SENT_TO: ["instagram"], "status": "unknown",
        "error": "Partial publish: ok=[] failed=['facebook', 'instagram']",
        "failed": {"instagram": "timed out", "facebook": "never sent"}})
    booking = bench.carousel(db, one)
    assert set(pv.photo_failed_platforms(booking["detail"])) == {"instagram"}
    bench.clock.at = M.at("2026-12-23 09:00")                 # a Facebook carousel day: still no Facebook retry
    assert pv.carousel_feed_refusal(db, booking) is None
    what = pv._ask_consequence(db, "retrypost", str(one["car"]))[1]
    assert "to Instagram only" in what and "Facebook" not in what
    assert pv.unknown_answer(booking)[0] == "Instagram (it was sent to Instagram only)"
    assert pv.unknown_answer(bench.carousel(db, ids["richat"]))[0].startswith("Facebook and Instagram,")
    assert "posted" in coord.retry_post(one["car"])
    assert [s["platforms"] for s in coord.sent] == [["instagram"]]
    assert bench.carousel(db, one)["detail"][pv.SENT_TO] == ["instagram"]


# ------------------------------------------------------------------ R5 on bookings: four weeks through the plan

def test_four_weeks_of_bookings_keep_every_carousel_slot_and_one_facebook_feed_post_a_day(bench, monkeypatch):
    """Production's days with the recommended value, a Reel a day for four weeks, and a text post (Mon, Fri) and a
    photo card (Sat, Sun) booked in every slot of theirs: the real slot loop posts every carousel in its window
    (the feed posts take no carousel slot away), those on Mon, Fri, Sat and Sun to Instagram only, and on no local
    day does Facebook get two of carousel, text post and photo card."""
    _feed(monkeypatch)
    _days(monkeypatch, WEEK, MIDWEEK)
    start = M.at("2026-12-21 10:00")
    reels = [{"run": f"ep{n:02d}", "title": f"Episode {n:02d}", "made": "2026-12-20T20:00:00+00:00",
              "reel": ("booked", start.replace(hour=11) + timedelta(days=n))} for n in range(28)]
    db, ids = bench.build("weeks", reels, start)
    feed = {}
    for n in range(35):
        day = (start + timedelta(days=n)).astimezone(post_schedule.tz()).date()
        for kind, slot_on in (("fb_text", ft.slot_on), ("fb_photo", fb_photo_card.slot_on)):
            slot = slot_on(day)
            if slot:
                db.add_scheduled_post(ids["ep00"]["run_id"], kind, slot.astimezone(UTC).isoformat(), [])
                feed[day] = feed.get(day, 0) + 1
    assert sorted(feed.values()) == [1] * 20                  # 10 text posts and 10 photo cards, never two a day
    coord = bench.coordinator(db)
    sent_to = {}

    def post_photos(post, run, kind, platforms=None):
        slot = bench.ps.carousel_time(bench.clock.at.astimezone(bench.ps.tz()).date())
        coord.posted_at[post["id"]] = slot
        sent_to[slot.astimezone(post_schedule.tz()).date()] = platforms or ["instagram", "facebook"]
        db.update_scheduled_post(post["id"], "published")
        return "published"
    coord._post_photos = post_photos
    posted = bench.daemon(coord, ids, reels, start, start + timedelta(days=37))
    assert all(posted.values()) and len(set(posted.values())) == 28          # every carousel, each in its own slot
    for day, platforms in sent_to.items():
        name = WEEK[day.weekday()]
        assert platforms == (["instagram", "facebook"] if name in MIDWEEK else ["instagram"]), day
        assert ("facebook" in platforms) + feed.get(day, 0) <= 1, day
    assert sum(1 for day in sent_to if feed.get(day)) >= 10   # carousels did post on text post and photo card days


# ------------------------------------------------------------------ R9. the documents

def test_the_documents_name_the_setting_and_the_restart_recipe_uses_the_existing_blocks_commands():
    # rc87 (operator, 21 Dec): an active line, the setting after CAROUSEL_DAYS, so the settings check mirrors it:
    # written in where it changes nothing, offered under "Yours to decide" where it narrows Facebook
    # (tests/test_rc87_settings_template.py)
    from src import env_sync
    order = list(env_sync.template_entries(ROOT / ".env.example"))
    assert order[order.index("CAROUSEL_DAYS") + 1] == "FACEBOOK_CAROUSEL_DAYS"
    assert env_sync.names_and_values(ROOT / ".env.example")["FACEBOOK_CAROUSEL_DAYS"] == "tue,wed,thu"
    doc = (ROOT / "docs" / "deployment.md").read_text(encoding="utf-8")
    assert "FACEBOOK_CAROUSEL_DAYS=tue,wed,thu" in doc and "approved host administration" in doc
    blocks = doc.split("```powershell\n")
    recipe = next(b.split("```")[0] for b in blocks if "# restart only" in b.splitlines()[0])
    install = next(b.split("```")[0] for b in blocks if "Install-ContentReleaseDeployer.ps1 -Repository $repo" in b
                   and "$stoppedBefore" in b)
    theirs = {line.strip() for line in install.splitlines()}
    mine = [line.strip() for line in recipe.splitlines()[1:] if line.strip()]
    # every command is the existing block's, word for word; the one line whose trailing comment names the installer
    # is that line without the comment (nothing is installed here), and no other line differs
    note = "# never hides the installer's own error"
    bare = [line.removesuffix(note).rstrip() for line in theirs if line.endswith(note)]
    assert len(bare) == 1 and bare[0] not in theirs
    assert [line for line in mine if line not in theirs] == bare
    for needed in ("Pipeline.hold", "RelicAndRiddle-ReleaseDeployer-Unattended",
                   "RelicAndRiddle-ProductionBackup-Unattended", "Test-ContentReleaseGate",
                   "New-Item -ItemType File -Path $stop", "Remove-Item -LiteralPath $stop",
                   "Start-ScheduledTask -TaskName $task"):
        assert needed in recipe, needed
    assert "Install-ContentReleaseDeployer" not in recipe and "Copy-Item" not in recipe
