"""✏️ Correct the slides (rc102): the words of an approved carousel that waits, put right before it posts.

Production, 28 December 2026: a fact check found wrong facts on the slides of three waiting carousels (a trench's width
and length swapped), and an approved carousel could only be cancelled."""
import hashlib
import html
import json
import sqlite3
import threading
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src import carousel_lazy, operator_copy, own_time, slide_fix, slide_words
from src.control import make_command_handler
from src.telegram_bot import TelegramApprovalBot
from src.telegram_state import publication_problem, review_fingerprint
from src.telegram_ui import BUTTON_LIMIT
from tests import test_qf81_lazy_carousels as lazy
from tests.test_qf81_lazy_carousels import TUE, _carousels, _Frozen, _slot
from tests.test_qf81b_plan_fingerprint import _approve_on_card

coord = lazy.coord
CAPTION = "A new caption about the trench. It says how wide it is, and how long."
RIGHT = "The trench is 75 centimetres wide and runs along the whole side."
FIXTURES = Path(__file__).parent / "fixtures" / "rc101"


@pytest.fixture
def world(coord, monkeypatch):
    """Two approved episodes whose Reels are out: r1 (its carousel goes first) and r2. Each drawing shows the words it
    was given; no thread draws by itself."""
    c = coord
    c.shown, c.checked, c.refuse, c.started = [], [], "", []

    def draw(stills, payload, output_dir, facebook=False, graphics=None, strict_match=False):
        c.drawn.append((Path(output_dir).parent.name, facebook))
        c.shown.append(payload["carousel_slides"][3]["body"])
        if c.on_draw:
            c.on_draw(facebook)
        folder = Path(output_dir) / ("carousel_fb" if facebook else "carousel")
        folder.mkdir(parents=True, exist_ok=True)
        slides = []
        for n, card in enumerate(payload["carousel_slides"], 1):
            shade = hashlib.sha256(f"{card['heading']}|{card['body']}|{facebook}".encode()).digest()
            Image.new("RGB", (64, 80), tuple(shade[:3])).save(folder / f"carousel_slide_{n:02d}.jpg")
            slides.append(folder / f"carousel_slide_{n:02d}.jpg")
        return slides
    monkeypatch.setattr(c.multiformat_gen, "generate_carousel_sequence", draw)
    monkeypatch.setattr("src.multi_format.slide_alt_text", lambda s: f"alt of {Path(s).parent.name}/{Path(s).name}")

    def verify(payload, topic, approved=None):
        c.checked.append((payload["carousel_slides"][3]["body"], approved["carousel_slides"][3]["body"]))
        if c.refuse:
            from src.trace_check import FactCheckRefused
            raise FactCheckRefused("refused", [{"claim": "wrong", "where": "slide", "why": "untraced"}])
    monkeypatch.setattr(c, "_verify_final_copy", verify)
    monkeypatch.setattr(c, "_require_release", lambda *a, **k: {})
    c.captions = []

    def publish(run_id, tid, kind, files, caption="", **k):
        c.posted.append((run_id, kind, list(files)))
        c.captions.append(caption)
        return {"status": "published"}
    monkeypatch.setattr(c.publisher, "publish_photos", publish)
    monkeypatch.setattr(slide_fix, "start_drawing", lambda co, run_id: c.started.append(run_id))
    c.dirs = {}
    for n, run_id in enumerate(("r1", "r2")):
        c.dirs[run_id], _ = c.make(run_id, TUE - timedelta(days=4 - n))
        _approve_on_card(c, run_id)
    return c


def words(c, run_id="r1"):
    return c.db.get_run(run_id)["script_payload"]["carousel_slides"][3]["body"]


def carousel(c, run_id="r1"):
    return _carousels(c, run_id)[0]


def reel_side(c, run_id="r1"):
    """All the Reel is posted and checked with: its run, its bookings, its card, its files."""
    run, folder = c.db.get_run(run_id), c.dirs[run_id]
    return (run, [p for p in c.db.list_scheduled_posts(("pending", "published"), run_id=run_id) if p["kind"] == "reel"],
            review_fingerprint(c.db, run_id), publication_problem(c.db, run_id), c.db.get_approval(run_id),
            {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file() and p.name != "edit_refused.json"})


def rows(db):
    conn = sqlite3.connect(str(db.db_path))
    try:
        return [line for line in conn.iterdump() if "awaiting_reply" not in line]
    finally:
        conn.close()


def corrected(c, text=f"slide 4: {RIGHT}", run_id="r1"):
    said = slide_fix.correct(c, run_id, text)
    assert said.startswith("✅"), said
    slide_fix.draw_new(c, run_id)
    return slide_fix.new(c.db, c.db.get_run(run_id))


def slide(folder, n=4, copy="carousel"):
    return (Path(folder) / copy / f"carousel_slide_{n:02d}.jpg").read_bytes()


# ------------------------------------------------------------------ the whole way
def test_a_corrected_carousel_waits_for_your_tap_then_posts_the_new_slides_and_the_reel_is_untouched(world):
    before, old = reel_side(world), words(world)
    fix = corrected(world)
    post = carousel(world)
    assert post["status"] == "failed" and post["detail"]["held"] and slide_fix.is_held(post)
    assert world.checked == [(RIGHT, old)] and fix["status"] == "ready"
    assert "the corrected slides are ready" in world.alerts[-1]
    assert world.buttons[-1][0][0]["callback_data"] == "v2.slides:" + str(world.db.run_key("r1"))
    _slot(world, TUE)                                                # held: another ready one takes the slot
    assert [run for run, *_ in world.posted] == ["r2"]
    said = slide_fix.use(world, "r1", fix["seal"])
    assert said.startswith("✅ <b>The corrected slides are used.</b> It posts ")
    post = carousel(world)
    assert post["status"] == "waiting" and "held" not in post["detail"] and len(post["files"]) == 7
    world.drawn.clear()
    _slot(world, TUE + timedelta(days=1))
    assert [run for run, *_ in world.posted] == ["r2", "r1"] and world.drawn == []   # the very drawing you looked at
    home = world.dirs["r1"] / f"{carousel_lazy.CORRECTED}1" / carousel_lazy.STAGE
    for copy in carousel_lazy.COPIES:
        assert slide(world.dirs["r1"], copy=copy) == slide(home, copy=copy)
    assert reel_side(world) == before and words(world) == old


def test_the_reel_still_booked_keeps_its_booking_and_its_approval(world):
    db = world.db
    reel = next(p for p in db.list_scheduled_posts(("published",), run_id="r1") if p["kind"] == "reel")
    due = (TUE + timedelta(hours=9)).isoformat()
    db.update_scheduled_post(reel["id"], "pending", due_at=due)
    db.update_run("r1", "scheduled")
    before = reel_side(world)
    said = slide_fix.use(world, "r1", corrected(world)["seal"])
    assert said.startswith("✅") and reel_side(world) == before
    world._require_binding("r1")                                    # what its slot asks first: nothing is raised
    assert db.booking_open(reel["id"], due=due)
    _slot(world, TUE)
    assert [run for run, *_ in world.posted] == ["r2"]              # its carousel still waits for it


def test_the_old_slides_are_never_sent_while_the_correction_is_not_decided(world):
    corrected(world)
    for day in range(3):
        _slot(world, TUE + timedelta(days=day))
    assert [run for run, *_ in world.posted] == ["r2"]


def test_a_refused_fact_check_changes_nothing(world):
    world.refuse = True
    before, side = rows(world.db), reel_side(world)
    said = slide_fix.correct(world, "r1", f"slide 4: {RIGHT}")
    assert said.startswith("❌ Not changed: the new slide 4 failed the fact check") and world.started == []
    assert rows(world.db) == before and reel_side(world) == side
    assert not list(world.dirs["r1"].glob(carousel_lazy.CORRECTED + "*"))


@pytest.mark.parametrize(("text", "said"), [
    ("slide 9: Nine.", "there is no slide 9. This carousel has 7 slides."),
    ("slide 4: " + "Wide words WWWWWWWWWWWW " * 30, "up to 120 always fit"),
    ("slide 4:", "start each text with its label"),
    ("The trench is wide.", "start each text with its label"),
    ("title: Another", "Only the slides and the carousel caption"),
])
def test_what_cannot_be_used_is_said_and_changes_nothing(world, text, said):
    before = rows(world.db)
    answer = slide_fix.correct(world, "r1", text)
    assert answer.startswith("❌") and said in answer and world.checked == []
    assert rows(world.db) == before


def test_unchanged_and_blank_fields_are_ignored(world):
    same = slide_words.fields(world.db.get_run("r1")["script_payload"])
    template = "\n".join(f"{k}: {v}" for k, v in same)
    assert "is the text it has" in slide_fix.correct(world, "r1", template)
    fix = corrected(world, template.replace(words(world), RIGHT) + "\nslide 5:")
    cards, now = world.db.get_run("r1")["script_payload"]["carousel_slides"], fix["cards"]
    assert [n for n in range(7) if cards[n] != now[n]] == [3] and now[3]["heading"] == cards[3]["heading"]


# ------------------------------------------------------------------ the moment its slot begins
def test_a_slot_that_begins_during_the_fact_check_waits_for_its_answer(world, monkeypatch):
    """The slot's thread finds the lock held, and then a carousel that is held: nothing old goes out."""
    verify, threads = world._verify_final_copy, []

    def during(*a, **k):
        threads.append(threading.Thread(target=_slot, args=(world, TUE)))
        threads[0].start()
        threads[0].join(1.5)
        assert threads[0].is_alive() and world.posted == []         # it waits
        verify(*a, **k)
    monkeypatch.setattr(world, "_verify_final_copy", during)
    monkeypatch.setattr("src.posting_view.carousel_outlook", _first(world, "r1"))
    said = slide_fix.correct(world, "r1", f"slide 4: {RIGHT}")
    threads[0].join(20)
    assert said.startswith("✅") and world.posted == [] and world.drawn == []
    assert slide_fix.is_held(carousel(world))
    assert not world.db.get_setting("carousel_posted_on")           # the slot is left to another


def _first(c, run_id):
    """carousel_outlook with `run_id`'s carousel at the slot while it waits."""
    from src import posting_view
    real = posting_view.carousel_outlook

    def outlook(db, *a, **k):
        found = real(db, *a, **k)
        waiting = [p for p in db.list_scheduled_posts(("waiting",), run_id=run_id)]
        if waiting:
            found["plan"] = {waiting[0]["id"]: lazy.ps.carousel_time(TUE.date())}
        return found
    return outlook


def test_corrected_twice_while_the_slot_waits_the_slides_it_read_first_are_not_sent(world, monkeypatch):
    """Used between the slot's choice and its lock: the slot sends the corrected slides, never what it had read."""
    fix = corrected(world)
    slide_fix.keep_old(world, "r1")
    from src import publication_lock
    real, done = publication_lock.publication_lock, []

    def lock(db_path, name, wait=0):
        if name == "carousel:r1" and wait == 900 and not done:
            done.append(1)
            again = corrected(world)
            assert again["n"] == fix["n"] + 1 and slide_fix.use(world, "r1", again["seal"]).startswith("✅")
        return real(db_path, name, wait=wait)
    monkeypatch.setattr("src.posting_view.carousel_outlook", _first(world, "r1"))
    monkeypatch.setattr(publication_lock, "publication_lock", lock)
    _slot(world, TUE)
    assert done and [run for run, *_ in world.posted] == ["r1"]
    home = world.dirs["r1"] / f"{carousel_lazy.CORRECTED}2" / carousel_lazy.STAGE
    assert slide(world.dirs["r1"]) == slide(home)


@pytest.mark.parametrize("status", ["posting", "published", "unknown", "expired", "cancelled"])
def test_never_once_it_posts_or_may_have_posted(world, status):
    post = carousel(world)
    world.db.update_scheduled_post(post["id"], status)
    before = rows(world.db)
    assert slide_fix.GONE in slide_fix.correct(world, "r1", f"slide 4: {RIGHT}")
    assert rows(world.db) == before
    assert slide_fix.button(world.db, world.db.get_run("r1"), {**post, "status": status}) is None


def test_a_booking_cancelled_during_the_check_is_not_held(world, monkeypatch):
    monkeypatch.setattr(world, "_verify_final_copy",
                        lambda *a, **k: world.db.cancel_photo_booking(carousel(world)["id"]))
    assert slide_fix.GONE in slide_fix.correct(world, "r1", f"slide 4: {RIGHT}")
    assert carousel(world)["status"] == "cancelled" and slide_fix.state(world.db, "r1") == {}


# ------------------------------------------------------------------ the tap approves what was shown
def test_a_tap_on_an_older_drawing_uses_nothing(world):
    first = corrected(world)
    second = corrected(world, "slide 4: Another width.")
    assert second["seal"] != first["seal"]
    assert slide_fix.MOVED in slide_fix.use(world, "r1", first["seal"])
    assert slide_fix.is_held(carousel(world))
    assert slide_fix.use(world, "r1", second["seal"]).startswith("✅")
    assert slide_fix.GONE in slide_fix.use(world, "r1", second["seal"])   # the second half of a double tap


def test_a_drawing_changed_on_disk_after_it_was_shown_is_not_used(world):
    fix = corrected(world)
    home = world.dirs["r1"] / f"{carousel_lazy.CORRECTED}1" / carousel_lazy.STAGE
    (home / "carousel" / "carousel_slide_04.jpg").write_bytes(b"another picture")
    said = slide_fix.use(world, "r1", fix["seal"])
    assert said.startswith("✋ Not used") and slide_fix.is_held(carousel(world))


def test_slides_that_would_not_post_are_said_and_cannot_be_used(world):
    world.audit = {"issues": [{"severity": "major", "issue": "Slide 4: text cut off"}]}
    fix = corrected(world)
    assert fix["status"] == "held" and "Slide 4: text cut off" in world.alerts[-1]
    text, buttons = slide_fix.page(world, world.db, "r1")
    taps = [b["callback_data"].partition(":")[0] for row in buttons for b in row]
    assert taps == ["v2.slidedraw", "v2.slidetype", "v2.slidekeep"] and "would not post" in text
    assert slide_fix.MOVED in slide_fix.use(world, "r1", "")
    world.audit = {"issues": []}
    assert slide_fix.draw_again(world, "r1") == ""
    slide_fix.draw_new(world, "r1")
    assert slide_fix.new(world.db, world.db.get_run("r1"))["status"] == "ready"


def test_keeping_the_old_slides_puts_the_booking_back_as_it_was(world):
    before = carousel(world)
    corrected(world)
    assert slide_fix.keep_old(world, "r1").startswith("↩️ <b>The slides stay as they were.</b>")
    after = carousel(world)
    assert {k: v for k, v in after.items() if k != "updated_at"} == {k: v for k, v in before.items()
                                                                     if k != "updated_at"}
    world.shown.clear()
    _slot(world, TUE)
    _slot(world, TUE + timedelta(days=1))
    assert words(world) in world.shown and RIGHT not in world.shown and len(world.posted) == 2


def test_a_correction_of_a_correction_starts_from_it_and_can_be_dropped_alone(world):
    slide_fix.use(world, "r1", corrected(world)["seal"])
    second = corrected(world, "slide 5: The fifth slide.")
    assert second["cards"][3]["body"] == RIGHT
    slide_fix.keep_old(world, "r1")
    world.drawn.clear()
    _slot(world, TUE + timedelta(days=1))
    home = world.dirs["r1"] / f"{carousel_lazy.CORRECTED}1" / carousel_lazy.STAGE
    assert ("r1" in [run for run, *_ in world.posted]) and slide(world.dirs["r1"]) == slide(home)


# ------------------------------------------------------------------ a restart
def test_a_restart_during_the_drawing_draws_it_again(world):
    slide_fix.correct(world, "r1", f"slide 4: {RIGHT}")

    def stop(facebook):
        raise KeyboardInterrupt
    world.on_draw = stop
    with pytest.raises(KeyboardInterrupt):
        slide_fix.draw_new(world, "r1")
    world.on_draw = None
    assert slide_fix.new(world.db, world.db.get_run("r1"))["status"] == "drawing"
    world.started.clear()
    slide_fix.resume(world)
    assert world.started == ["r1"]
    slide_fix.draw_new(world, "r1")
    assert slide_fix.new(world.db, world.db.get_run("r1"))["status"] == "ready"
    world.started.clear()
    slide_fix.resume(world)
    assert world.started == []


def test_a_stop_before_the_hold_leaves_the_old_carousel_waiting(world, monkeypatch):
    def stop(*a, **k):
        raise KeyboardInterrupt
    before = rows(world.db)
    monkeypatch.setattr(slide_fix, "_hold", stop)
    with pytest.raises(KeyboardInterrupt):
        slide_fix.correct(world, "r1", f"slide 4: {RIGHT}")
    assert rows(world.db) == before
    monkeypatch.undo()


def test_words_changed_while_they_are_drawn_are_drawn_next(world):
    slide_fix.correct(world, "r1", f"slide 4: {RIGHT}")
    world.on_draw = lambda facebook: (setattr(world, "on_draw", None),
                                      slide_fix.correct(world, "r1", "slide 4: The second words."))
    slide_fix.draw_new(world, "r1")
    fix = slide_fix.new(world.db, world.db.get_run("r1"))
    assert (fix["n"], fix["status"], fix["cards"][3]["body"]) == (2, "ready", "The second words.")
    assert not (world.dirs["r1"] / f"{carousel_lazy.CORRECTED}1" / carousel_lazy.STAGE).exists()


# ------------------------------------------------------------------ its caption, its captions elsewhere, its records
def test_the_corrected_caption_goes_out_with_the_corrected_slides(world):
    fix = corrected(world, f"slide 4: {RIGHT}\ncarousel caption: {CAPTION}")
    slide_fix.use(world, "r1", fix["seal"])
    _slot(world, TUE)
    _slot(world, TUE + timedelta(days=1))
    sent = dict(zip([r for r, *_ in world.posted], world.captions, strict=True))
    assert str(sent["r1"]).startswith(CAPTION)
    assert all("A new caption about the trench." in t for t in sent["r1"].by_platform.values())
    run = world.db.get_run("r1")
    again, _ = world._carousel_request("r1", run["script_payload"], carousel(world)["files"])
    assert again.by_platform == sent["r1"].by_platform              # a retry, a later Facebook gallery
    lazy._photo(Path(carousel(world)["files"][3]), 7)               # other slides: never this caption
    old, _ = world._carousel_request("r1", run["script_payload"], carousel(world)["files"])
    assert "A new caption" not in str(old)


def test_a_caption_one_platform_would_get_twice_says_what_helps(world):
    said = slide_fix.correct(world, "r1", "carousel caption: One sentence.")
    assert said.endswith("Give it more than one sentence.") and "new version" not in said


def test_the_new_words_are_kept_for_a_new_version(world):
    slide_fix.use(world, "r1", corrected(world)["seal"])
    db, script = world.db, world.db.get_run("r1")["script_payload"]
    operator_copy.carry(db, "r1", "r3")
    kept = operator_copy.put_in(db, "r3", script)
    assert kept["carousel_slides"][3]["body"] == RIGHT and script["carousel_slides"][3]["body"] != RIGHT
    assert operator_copy.lose(db, "r3", kept) == ""
    assert "Your corrected slide 4 was not kept" in operator_copy.lose(db, "r3", script)
    record = json.loads(db.get_setting(operator_copy.KEY + "r1"))
    assert record["kept"] == {}                                     # an older release finds no field it does not know


def test_a_reel_cancelled_and_booked_again_brings_the_open_correction_back(world):
    corrected(world)
    db = world.db
    db.update_run("r1", "scheduled")
    reel = next(p for p in db.list_scheduled_posts(("published",), run_id="r1") if p["kind"] == "reel")
    db.update_scheduled_post(reel["id"], "pending")
    db.cancel_reel_bookings("r1")
    assert carousel(world)["status"] == "cancelled"
    lines = world._book_followers("r1", world.dirs["r1"], TUE)
    assert any("held until you use its corrected slides" in line for line in lines)
    assert [slide_fix.is_held(p) for p in _carousels(world, "r1")] == [False, True]


def test_an_undone_approval_ends_the_correction(world):
    slide_fix.use(world, "r1", corrected(world)["seal"])
    run = world.db.get_run("r1")
    assert slide_fix.used(world.db, run)
    with world.db._conn() as conn:
        conn.execute("UPDATE approvals SET revision = revision + 1 WHERE run_id = 'r1'")
    assert slide_fix.used(world.db, run) is None                    # what you approve then is what posts


def test_not_used_before_its_last_slot_it_expires_and_says_so(world, monkeypatch):
    monkeypatch.setattr("src.config.TELEGRAM_CLEAN_CHAT", True)
    corrected(world)
    _Frozen.now_value = TUE + timedelta(days=20)
    world._expire_held_carousels(_Frozen.now_value)
    assert carousel(world)["status"] == "expired" and "does not post" in world.alerts[-1]
    assert slide_fix.GONE in slide_fix.keep_old(world, "r1")


def test_the_preview_and_a_redraw_show_the_corrected_words(world, monkeypatch):
    monkeypatch.setattr("src.rehearsal.asked", lambda *a: {"carousel": None})
    fix = corrected(world)
    assert "waits for you" in world.redraw_carousel(carousel(world)["id"])
    slide_fix.use(world, "r1", fix["seal"])
    world.shown.clear()
    record = world.preview_carousel("r1")
    assert world.shown == [] and Path(record["run_dir"]).name == f"{carousel_lazy.CORRECTED}1"
    carousel_lazy.discard(record["run_dir"])
    world.preview_carousel("r1")
    assert set(world.shown) == {RIGHT}


# ------------------------------------------------------------------ the pages
def handler(c):
    return make_command_handler(c.db, lambda: None, lambda: "", run_actions={"slidefix": c.correct_slides},
                                send_photo=lambda path, text, rows: c.photos.append((path, text, rows)) or True)


def test_the_pages_tap_by_tap(world):
    world.photos = []
    tap, key = handler(world), world.db.run_key("r1")
    pages = [tap("cpost", str(key))]
    assert {"text": "✏️ Correct the slides", "callback_data": f"v2.slidetype:{key}"} in sum(pages[0][1], [])
    pages.append(tap("v2.slidetype", str(key)))
    assert f"slide 4: {words(world)}" in pages[-1][0].replace("&#x27;", "'")
    assert json.loads(world.db.get_setting("awaiting_reply"))[0::2] == [slide_fix.WAIT, str(key)]
    pages.append(tap("v2.slideset", f"{key}:slide 4: {RIGHT}"))
    assert pages[-1][0].startswith("✅ Fact-checked and saved: slide 4.") and "are being drawn" in pages[-1][0]
    slide_fix.draw_new(world, "r1")
    pages.append(tap("cpost", str(key)))
    assert "held: its corrected slides wait for you" in pages[-1][0]
    assert "rebookask" not in str(pages[-1][1])                     # never a second booking beside it
    assert "already booked" in world.rebook_followers("r1")
    pages.append(tap("posts", ""))
    assert "its corrected slides wait for you" in pages[-1][0]
    pages.append(tap("v2.slides", str(key)))
    assert f"Old: <s>{words(world)}</s>\nNew: {RIGHT}" in pages[-1][0]
    assert "v2.slideuse" not in str(pages[-1][1])                   # the slides are looked at first
    assert tap("v2.slidedeck", f"{key}") == "" and tap("v2.slidedeck", f"{key}:4") == ""
    path, text, buttons = world.photos[-1]
    assert Path(path).name == "carousel_slide_04.jpg" and "Corrected slide 4 of 7" in text
    use = next(b for row in buttons for b in row if b["text"] == "✅ Use the corrected slides")
    command, _, args = use["callback_data"].partition(":")
    pages.append(tap(command, args))
    assert pages[-1][0].startswith("✅ <b>The corrected slides are used.</b>")
    assert "waits for its slot" in pages[-1][0]
    for _text, rows_ in [*pages, *[(t, r) for _p, t, r in world.photos]]:
        for b in sum(rows_, []):
            assert len(b["text"]) <= BUTTON_LIMIT and len(b.get("callback_data", "").encode()) <= 64, b
        assert len(_text) < 4096 and sum(b["text"] == "🏠 Home" for b in sum(rows_, [])) <= 1


@pytest.mark.parametrize("typed", ["posts slides 1", "slides 1"])
def test_the_typed_command_opens_it(world, typed, monkeypatch):
    from src.telegram_commands import normalise_command
    monkeypatch.setattr("src.posting_view.episode_by_number", lambda db, n: "r1" if n == "1" else None)
    tap = handler(world)
    assert "Correct the slides" in tap(*normalise_command(*typed.split(" ", 1)))[0]


def test_words_longer_than_a_message_leave_the_caption_out(world):
    run = world.db.get_run("r1")
    world.db.update_run("r1", "published", script_payload={**run["script_payload"], "carousel_caption": "word " * 800})
    text, _ = slide_fix.ask(world.db, "r1", TUE)
    assert len(text) < 4096 and "too long to show here" in text and "slide 7:" in text


def test_the_chat_is_not_kept_waiting_for_a_busy_carousel(world, monkeypatch):
    """The taps answer on the chat's thread: they wait for the lock a moment only."""
    fix, asked = corrected(world), []

    def busy(db_path, name, wait=0):
        asked.append(wait)
        raise ValueError("Publication is in progress; its owner still holds the upload lock.")
    monkeypatch.setattr("src.publication_lock.publication_lock", busy)
    for act in (lambda: slide_fix.use(world, "r1", fix["seal"]), lambda: slide_fix.keep_old(world, "r1"),
                lambda: slide_fix.draw_again(world, "r1")):
        assert slide_fix.BUSY in act()
    assert max(asked) <= 2


def test_the_next_message_goes_to_the_page_that_asked_for_it(db):
    bot = TelegramApprovalBot(db=db, bot_token="123:offline", chat_id="555", approver_ids={"555"})
    for kind, command in ((slide_fix.WAIT, "v2.slideset"), (own_time.WAIT, "v2.timeat")):
        bot._awaiting = (kind, time.time() + 60, "7")
        assert bot._page_wait(None) == (command, "7") and bot._awaiting is None    # once
        bot._awaiting = (kind, time.time() - 1, "7")
        assert bot._page_wait(None) is None
    assert own_time.waits_for(slide_fix.WAIT) == "Correct the slides"


# ------------------------------------------------------------------ a rollback
@pytest.fixture
def rc101(world, monkeypatch):
    """The slot, its drawing, its caption and its Redraw as v1.0.0-rc101 has them (tests/fixtures/rc101)."""
    import sys
    import types

    import main
    import src

    def install():
        old = types.ModuleType("src.carousel_lazy")
        old.__dict__.update(__package__="src", __file__=carousel_lazy.__file__)
        monkeypatch.setitem(sys.modules, "src.carousel_lazy", old)
        exec(compile((FIXTURES / "carousel_lazy.py.txt").read_text(encoding="utf-8"), "rc101", "exec"), old.__dict__)
        monkeypatch.setattr(src, "carousel_lazy", old)
        scope: dict = {}
        exec(compile((FIXTURES / "main_carousel.py.txt").read_text(encoding="utf-8"), "rc101", "exec"),
             main.__dict__, scope)
        for name, method in scope.items():
            monkeypatch.setattr(world, name, types.MethodType(method, world))
        return old
    return SimpleNamespace(c=world, install=install)


def test_after_a_rollback_an_undecided_correction_is_held_and_never_posts_by_itself(rc101):
    c = rc101.c
    corrected(c)
    rc101.install()
    for day in range(2):
        _slot(c, TUE + timedelta(days=day))
    assert [run for run, *_ in c.posted] == ["r2"] and carousel(c)["status"] == "failed"
    c._expire_held_carousels(_Frozen.now_value)
    said = c.redraw_carousel(carousel(c)["id"])                     # its own Redraw: the text you approved
    assert "drawn again" in said
    again, _ = slide_fix.ask(c.db, "r1", TUE)                       # and back on this release, that text is its text
    assert html.escape(words(c)) in again and html.escape(RIGHT) not in again
    c.shown.clear()
    _slot(c, TUE + timedelta(days=2))
    assert [run for run, *_ in c.posted] == ["r2", "r1"] and set(c.shown) == {words(c)}


def test_after_a_rollback_a_correction_in_use_posts_the_slides_you_approved(rc101):
    c = rc101.c
    fix = corrected(c)
    slide_fix.use(c, "r1", fix["seal"])
    new = slide(c.dirs["r1"])
    rc101.install()
    c.drawn.clear()
    _slot(c, TUE)
    _slot(c, TUE + timedelta(days=1))
    assert sorted(run for run, *_ in c.posted) == ["r1", "r2"]
    assert "r1" not in [folder for folder, _ in c.drawn] and slide(c.dirs["r1"]) == new


def test_back_from_a_rollback_slides_drawn_there_from_the_old_text_are_drawn_again(world):
    slide_fix.use(world, "r1", corrected(world)["seal"])
    for f in carousel(world)["files"]:
        lazy._photo(Path(f), 3)                                     # as another release's redraw left them
    _slot(world, TUE)
    _slot(world, TUE + timedelta(days=1))
    home = world.dirs["r1"] / f"{carousel_lazy.CORRECTED}1" / carousel_lazy.STAGE
    assert "r1" in [run for run, *_ in world.posted] and slide(world.dirs["r1"]) == slide(home)
