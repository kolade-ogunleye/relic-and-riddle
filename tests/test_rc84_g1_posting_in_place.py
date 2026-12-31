"""rc84 Group 1, item 4: every posting-screen action answers in place, as the other screens do.

Post now, Post for real and Make a new version, confirmed on their question in the dashboard, answered with a message
of their own (its own 🏠) while the dashboard kept showing the question already used (reviewer A, D2/R2); the
carousel's Post anyway, Redraw and Let it expire did the same. Inventory of the posting screen's actions and how each
answers:

* screens (a tuple, drawn in place already): cpost, cposts, cslots, every "...ask" question, rpok, rpno, npqueue,
  shfind, shlive, shnot, shundo, ttok, ttno, cancelpost, movepost, retrypost (and retryreel, fbcaptions, fbcover,
  ytshort, rebook, ytthumb: EPISODE_ACTIONS, the episode's card redrawn under the result);
* plain replies that became a message: postnow, promote, newversion (run_actions) and carredraw, carspace, carexpire
  (booking actions): now on the episode's card too (control.on_episode);
* and any other plain reply to a tap on the dashboard (a refusal, "only works while the bot is running") is drawn
  in the dashboard with ← to the screen the question was asked from, never sent as a message."""
import json

import pytest

from test_ui01d_operator_messages_leave import make_bot

from src import config, control
from src.control import make_command_handler


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def _run(db):
    tid = db.list_all_topics()[0]["id"]
    db.create_run("run_p", tid)
    db.update_run("run_p", "scheduled")
    return db.run_key("run_p")


def _rows(markup):
    return [b for row in json.loads(markup)["inline_keyboard"] for b in row]


@pytest.mark.parametrize("command,answer", [("newversion", "♻️ Making a new version."),
                                            ("rebook", "📱 Carousel booked again.")])
def test_run_actions_answer_on_the_episode_card(db, monkeypatch, command, answer):
    key = _run(db)
    h = make_command_handler(db, lambda: None, lambda: "",
                             run_actions={command: lambda run_id, expected=None: answer})
    if command == "newversion":
        db.add_scheduled_post("run_p", "reel", None, [], status="blocked")
        _, rows = h("newversionask", key)
        reply = h(*rows[0][0]["callback_data"].split(":", 1))
    else:
        monkeypatch.setattr(control, "take_consent", lambda *a, **k: "")   # its question was answered Yes
        reply = h(command, f"{key}:tok" if command in control.ASKED_ACTIONS else key)
    assert isinstance(reply, tuple), reply
    text, buttons = reply
    assert text.startswith(answer + "\n\n") and buttons[-1] == [control.HOME]
    assert text.split("\n\n", 1)[1] == control.posting_episode(db, "run_p")[0]


@pytest.mark.parametrize("command", ["carexpire", "carredraw", "carspace"])   # control's booking actions
def test_booking_actions_answer_on_their_episode_card(db, monkeypatch, command):
    _run(db)
    monkeypatch.setattr(control, "take_consent", lambda *a, **k: "")   # an asked one: its question answered Yes
    post = db.add_scheduled_post("run_p", "carousel", None, [])
    post_id = post if isinstance(post, int) else post["id"]
    h = make_command_handler(db, lambda: None, lambda: "", run_actions={command: lambda pid: "Done with it."})
    text, buttons = h(command, f"{post_id}:tok" if command in control.ASKED_ACTIONS else str(post_id))
    assert text.startswith("Done with it.\n\n") and buttons[-1] == [control.HOME]


def test_an_item_s_outcome_survives_the_card(db):
    """An item's action (the carousel's Let it expire from its Needs-you item) is still judged by its Outcome."""
    from src.notifications import Outcome
    _run(db)
    post = db.add_scheduled_post("run_p", "carousel", None, [])
    post_id = post if isinstance(post, int) else post["id"]
    h = make_command_handler(db, lambda: None, lambda: "",
                             run_actions={"carexpire": lambda pid: Outcome("Not expired: it is posting.", done=False)})
    text, _ = h("carexpire", str(post_id))
    assert getattr(text, "done", None) is False


def test_a_plain_answer_to_a_dashboard_tap_is_drawn_in_place(db, monkeypatch):
    """The bot's side, for every action: a plain reply to a tap on the dashboard replaces the used question there,
    with ← to the episode it was asked from, and no message is sent."""
    bot, fake, dash = make_bot(db, monkeypatch)
    key = _run(db)
    mid = bot._current_panel(dash)
    bot._panel_trail[mid] = ["cdash:", "cposts:", f"cpost:{key}", f"newversionask:{key}"]
    before = len(fake.calls)
    update = {"update_id": 9, "callback_query": {"id": "q9", "data": f"newversion:{key}", "from": {"id": 7},
                                                 "message": {"message_id": dash, "chat": {"id": 100}}}}
    bot._process_update(update, lambda action, args: "⚠️ That button only works while the bot is running.")
    assert not [d for m, d in fake.calls[before:] if m == "sendMessage"]
    drawn = fake.messages[dash]
    assert drawn["text"].startswith("⚠️ That button only works while the bot is running.")
    assert [b["text"] for b in _rows(drawn["reply_markup"])] == ["← Episode", "🏠 Home"]
    assert _rows(drawn["reply_markup"])[0]["callback_data"] == f"cpost:{key}"


def test_the_answer_never_goes_back_to_the_question():
    from src.telegram_ui import answered_from
    assert answered_from(["cdash:", "cposts:", "cpost:7", "postnowask:7"]) == "cpost:7"
    assert answered_from(["cdash:", "cposts:", "carspaceask:3"]) == "cposts:"
    assert answered_from(["cdash:"]) is None and answered_from([]) is None
