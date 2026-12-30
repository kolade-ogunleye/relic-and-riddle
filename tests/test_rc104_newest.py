"""rc104, improvement rows 59 and 16: one label stood for three targets.

Row 59 (production /reviews, 29 Dec): under the list of waiting reviews a button "Newest video" opened an approved run
of a week before whose booking had been cancelled, and whose only action is "Post for real". The pointer stays on the
two Reviews pages that list no review (QF-154), named by its episode and its date; the page of waiting reviews has no
button that leads to a "Post for real" page.

Row 16 (production, 28 Dec): "Open the newest review" named nothing, and opened another review than number 1 where
that one was not yours. The button names the review it opens, on Home and on the pinned card, and one line says so
when a newer one cannot be approved, or when the one it opens cannot be approved yet."""
import json
from datetime import UTC, datetime, timedelta

import pytest

from src import config, home_page, notice_conditions, review_order, telegram_ui
from src.control import HISTORY_BUTTON, HOME, make_command_handler
from src.db import PipelineDatabase
from src.review_state import State

PASS = {"status": "pass", "dry_run": True, "checks": [{"name": "visual_checks", "status": "pass"}]}
LONG = "The Forty Character Episode Title Of It"   # as long as a title gets
YET = State("checks", "its checks are of an earlier day", "Run its checks again.")
NEVER = State("new", "its file is gone", "Make a new version.")


@pytest.fixture
def db(tmp_path, monkeypatch):
    bank = tmp_path / "bank.json"
    bank.write_text(json.dumps({"topics": [
        {"id": f"{n:02d}_topic", "title": f"{LONG} {n}", "hook": "h", "location": {"name": "X", "country": "Y"}}
        for n in range(1, 16)]}), encoding="utf-8")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    return PipelineDatabase(db_path=tmp_path / "test.db", topic_bank_file=bank)


def _run(db, tmp_path, run_id, status, hours, n):
    db.create_run(run_id, db.list_all_topics()[n]["id"])
    (tmp_path / run_id).mkdir(exist_ok=True)
    (tmp_path / run_id / "m.mp4").write_bytes(b"master")
    (tmp_path / run_id / "release_report.json").write_text(json.dumps(PASS), encoding="utf-8")
    db.update_run(run_id, status, master_video_path=str(tmp_path / run_id / "m.mp4"))
    stamp = (datetime.now(UTC) - timedelta(hours=hours)).isoformat()
    with db._conn() as conn:
        conn.execute("UPDATE runs SET created_at = ?, updated_at = ? WHERE run_id = ?", (stamp, stamp, run_id))
    return run_id


def _unbooked(db, tmp_path, run_id="run_old", hours=170, n=0):
    """An approved run of a week ago whose Reel's booking was cancelled: "simulated" again, and no dry run."""
    _run(db, tmp_path, run_id, "scheduled", hours, n)
    post = db.add_scheduled_post(run_id, "reel", (datetime.now(UTC) + timedelta(days=2)).isoformat(), [])
    with db._conn() as conn:
        conn.execute("UPDATE scheduled_posts SET status = 'cancelled' WHERE id = ?", (post,))
        conn.execute("UPDATE runs SET status = 'simulated' WHERE run_id = ?", (run_id,))
    assert db.cancelled_booking(run_id)
    return run_id


def _review(db, tmp_path, run_id, n, hours=1):
    _run(db, tmp_path, run_id, "pending_approval", hours, n)
    db.record_approval(run_id, db.get_run(run_id)["topic_id"], 1)
    return run_id


def _stand(monkeypatch, **found):
    """Where each waiting review stands (review_state.state), by run; any other can be approved."""
    monkeypatch.setattr("src.review_state.state", lambda db, run_id: found.get(run_id, State()))


@pytest.fixture
def world(db, tmp_path, monkeypatch):
    """Two waiting reviews, the newer one not approvable yet, and one old approved run whose booking was cancelled."""
    _unbooked(db, tmp_path)
    _review(db, tmp_path, "run_older", 1, hours=30)
    _review(db, tmp_path, "run_newer", 2)
    _stand(monkeypatch, run_newer=YET)
    assert [w.run_id for w in review_order.reviews(db)] == ["run_newer", "run_older"]
    return db


def _flat(buttons):
    return [b for row in buttons for b in row]


def _posts_for_real(screen):
    return [b for b in _flat(screen[1]) if b["callback_data"].startswith(("postreal:", "promote:"))
            or "Post for real" in b["text"]]


# ------------------------------------------------------------------------------------------------ row 59
def test_no_button_of_the_waiting_reviews_page_leads_to_a_post_for_real_page(world):
    h = make_command_handler(world, lambda: None, lambda: "")
    old = world.run_key("run_old")
    assert _posts_for_real(h("chist", old))          # the old run's own page does offer it: what must not be reached
    text, buttons = h("creviews", "")
    assert text.startswith("🎬 <b>Reviews waiting</b> · 2")
    opens = {f"rvshow:{world.run_key(r)}" for r in ("run_newer", "run_older")}
    leading = []
    for b in _flat(buttons):
        command, _, args = b["callback_data"].partition(":")
        if b == HOME or b["callback_data"] in opens:   # a waiting review: Approve, never Post for real
            continue
        if _posts_for_real(h(command, args)):
            leading.append(b)
    assert leading == []
    assert not [b for b in _flat(buttons) if b["callback_data"] == f"chist:{old}"]
    assert not _posts_for_real((text, buttons))
    # not a dead end, and nothing hidden: the run is named, and History, which keeps it, is one tap away (QF-154)
    assert "1 finished video, not booked · in 📚 History" in text.split("\n")
    assert [HISTORY_BUTTON] in buttons and buttons[-1] == [HOME]
    assert buttons[0][0]["callback_data"] == f"rvshow:{world.run_key('run_newer')}"   # number 1 is the newest


def test_a_run_that_stopped_is_still_pointed_to_under_the_waiting_reviews(world, tmp_path):
    """Its page says why it stopped and offers nothing to post: QF-154's other pointer is untouched."""
    _run(world, tmp_path, "run_crash", "failed", 1, 3)
    world.update_run("run_crash", "failed", error="encoder crashed")
    h = make_command_handler(world, lambda: None, lambda: "")
    _, buttons = h("creviews", "")
    assert {"text": "⛔ Newest stopped run", "callback_data": f"chist:{world.run_key('run_crash')}"} in _flat(buttons)
    assert not _posts_for_real(h("chist", world.run_key("run_crash")))


@pytest.mark.parametrize("candidate", [False, True])
def test_where_no_review_waits_the_pointer_is_named_by_its_episode_and_its_date(db, tmp_path, candidate):
    """QF-154: the page of no reviews, and the page of post candidates, still open the newest run History keeps."""
    from src.local_time import local
    _unbooked(db, tmp_path)
    if candidate:
        _run(db, tmp_path, "run_fresh", "simulated", 3, 1)
    text, buttons = make_command_handler(db, lambda: None, lambda: "")("creviews", "")
    assert ("Post candidates" in text) == candidate
    [pointer] = [b for b in _flat(buttons) if b["callback_data"] == f"chist:{db.run_key('run_old')}"]
    day = local(db.get_run("run_old")["created_at"]).strftime("%d %b")
    assert pointer["text"] == f"🚀 {db.run_name_within('run_old', 17)} · {day}"
    assert "Newest" not in pointer["text"] and "Forty" in pointer["text"]
    assert telegram_ui.long_labels(buttons) == [] and len(pointer["text"]) <= 28


# ------------------------------------------------------------------------------------------------ row 16
def test_the_button_opens_the_newest_review_and_names_it(world, tmp_path):
    """The newer of two, which cannot be approved yet: it is opened, named, and said to have a step before it."""
    newer = f"rvshow:{world.run_key('run_newer')}"
    name = world.run_name_within("run_newer", 17)
    text, buttons = home_page.home(world, tmp_path)
    [button] = [b for b in _flat(buttons) if b["callback_data"].startswith("rvshow:")]
    assert button["callback_data"] == newer and button["text"] == f"🎬 Open 1 · {name}"
    said = f"1 · {world.run_name_within('run_newer', 24)} cannot be approved yet: run its checks again"
    assert text.split("\n").count(said) == 1
    assert "newest review" not in " ".join(b["text"] for b in _flat(buttons))
    # the pinned card's item: the same button
    [item] = [i for i in notice_conditions.current(world) if i["key"] == notice_conditions.PREFIX + "reviews"]
    assert item["actions"] == [{"text": f"🎬 Open 1 · {name}", "callback_data": newer}]
    assert "run its checks again" in item["body"]


def test_a_newer_review_that_is_not_yours_is_named_in_one_line(world, tmp_path, monkeypatch):
    """Row 16 as it happened: the button opens number 2, says so, and says which newer one it passed over."""
    _stand(monkeypatch, run_newer=NEVER)
    older = f"rvshow:{world.run_key('run_older')}"
    label = f"🎬 Open 2 · {world.run_name_within('run_older', 17)}"
    said = f"🚫 Newer: 1 · {world.run_name_within('run_newer', 24)} cannot be approved: needs a new version"
    text, buttons = home_page.home(world, tmp_path)
    assert [b for b in _flat(buttons) if b["callback_data"].startswith("rvshow:")] == [
        {"text": label, "callback_data": older, "style": "primary"}]
    assert text.split("\n").count(said) == 1
    [item] = [i for i in notice_conditions.current(world) if i["key"] == notice_conditions.PREFIX + "reviews"]
    assert item["actions"] == [{"text": label, "callback_data": older}]
    assert item["body"].split("\n").count(said) == 1
    # each one's own item opens that one, under its own name
    [passed] = [i for i in notice_conditions.current(world) if i["key"].endswith("review-not-approvable:run_newer")]
    assert passed["actions"] == [{"text": f"🎬 Open 1 · {world.run_name_within('run_newer', 17)}",
                                  "callback_data": f"rvshow:{world.run_key('run_newer')}"}]


def test_nothing_is_said_where_the_newest_can_be_approved(world, tmp_path, monkeypatch):
    _stand(monkeypatch)
    text, buttons = home_page.home(world, tmp_path)
    assert "cannot be approved" not in text
    assert [b["text"] for b in _flat(buttons) if b["callback_data"].startswith("rvshow:")] == [
        f"🎬 Open 1 · {world.run_name_within('run_newer', 17)}"]


@pytest.mark.parametrize("newer", [YET, NEVER])
def test_the_review_note_escapes_the_title_once_but_buttons_are_plain(world, tmp_path, monkeypatch, newer):
    _stand(monkeypatch, run_newer=newer)
    name = world.run_name_within
    monkeypatch.setattr(world, "run_name_within", lambda r, n: "Silt & <Stone>" if r == "run_newer" else name(r, n))
    text, _ = home_page.home(world, tmp_path)
    [line] = [s for s in text.splitlines() if "cannot be approved" in s]
    assert "Silt &amp; &lt;Stone&gt;" in line
    items = notice_conditions._reviews(world)
    [button] = [b for i in items for b in i["actions"] if b["callback_data"] == f"rvshow:{world.run_key('run_newer')}"]
    assert button["text"] == "🎬 Open 1 · Silt & <Stone>"
    [item] = [i for i in items if i["key"] == notice_conditions.PREFIX + "reviews"]
    assert "Silt &amp; &lt;Stone&gt;" in item["body"]


def test_a_card_that_is_renewed_by_itself_asks_no_step_of_you(world, tmp_path, monkeypatch):
    """As the Reviews list and the pinned card say it: a card an earlier release wrote is no step of yours."""
    assert "cannot be approved yet" in home_page.home(world, tmp_path)[0]
    monkeypatch.setattr("src.review_evidence.made_before_release", lambda db, run_id: True)
    assert "cannot be approved" not in home_page.home(world, tmp_path)[0]


def test_one_waiting_review_keeps_its_plain_button(db, tmp_path, monkeypatch):
    _review(db, tmp_path, "run_only", 0)
    _stand(monkeypatch)
    want = {"text": "🎬 Open the review", "callback_data": f"rvshow:{db.run_key('run_only')}"}
    assert review_order.open_button(db, "run_only") == want
    assert want | {"style": "primary"} in _flat(home_page.home(db, tmp_path)[1])
    [item] = [i for i in notice_conditions.current(db) if i["key"] == notice_conditions.PREFIX + "reviews"]
    assert item["actions"] == [want]


def test_every_label_fits_with_the_longest_titles_and_two_digit_numbers(db, tmp_path, monkeypatch):
    for n in range(12):
        _review(db, tmp_path, f"run_{n}", n + 1, hours=20 - n)
    _unbooked(db, tmp_path)
    _stand(monkeypatch, **{f"run_{n}": NEVER for n in range(3, 12)})   # numbers 1 to 9 are not yours
    waiting = review_order.reviews(db)
    assert [w.number for w in waiting] == list(range(1, 13))
    labels = [review_order.open_button(db, w.run_id, waiting)["text"] for w in waiting]
    assert all(len(text) <= telegram_ui.BUTTON_LIMIT for text in labels) and len(set(labels)) == 12
    assert labels[9].startswith("🎬 Open 10 · ") and labels[11].startswith("🎬 Open 12 · ")
    text, buttons = home_page.home(db, tmp_path)
    assert telegram_ui.long_labels(buttons) == []
    assert [b["text"] for b in _flat(buttons) if b["callback_data"].startswith("rvshow:")] == [labels[9]]
    said = [ln for ln in text.split("\n") if "cannot be approved" in ln]
    assert said == [f"🚫 9 newer cannot be approved; the newest: 1 · {db.run_name_within('run_11', 24)}"]
    assert telegram_ui.too_packed(text) == []
    for page in ("", "1", "2"):
        assert telegram_ui.long_labels(make_command_handler(db, lambda: None, lambda: "")("creviews", page)[1]) == []
