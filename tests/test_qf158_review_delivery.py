"""Exercise the clean review panel through the real Telegram formatter using a byte-aware HTTP transport."""
import hashlib
import html
import json
from types import SimpleNamespace

import pytest

from src import control, publishable, telegram_bot
from src.telegram_state import get, put
from tests.test_ui01e_review_panel import a_review, deliver, items, make_bot, rows
from tests.test_ui01e_review_panel import clean_chat as clean_chat


class ReviewWire:
    def __init__(self, bot, chat):
        self.bot, self.chat = bot, chat
        self.files = {}
        self.visible = {}
        self.refuse = {}
        self.sent = []

    def post(self, url, **kwargs):
        method = url.rpartition("/")[2]
        data, files = kwargs["data"], kwargs.get("files", {})
        self.sent.append((method, sorted(files)))
        status = self.refuse.get(method, 200)
        if status == 200:
            try:
                result = self.chat(method, **kwargs)
            except RuntimeError as error:  # the fake chat can simulate a deleted message
                status, body = 400, {"ok": False, "description": str(error)}
            else:
                body = {"ok": True, "result": result}
                if method in {"sendVideo", "sendPhoto", "editMessageMedia"}:
                    media = json.loads(data["media"]) if method == "editMessageMedia" else {}
                    kind = media.get("type") or method[4:].lower()
                    if kind in files:
                        content = files[kind].read()
                        file_id = kind + "-" + hashlib.sha256(content).hexdigest()
                        self.files[file_id] = content
                    else:
                        file_id = media.get("media") or data[kind]
                    self.visible[result["message_id"]] = self.files[file_id]
                    response_file = {"file_id": file_id}
                    result[kind] = [response_file] if kind == "photo" else {**result.get(kind, {}), **response_file}
        else:
            body = {"ok": False, "description": "Please try again"}
        return SimpleNamespace(ok=status == 200, status_code=status,
                               headers={"content-type": "application/json"}, json=lambda: body)

    def tap(self, data, mid):
        return self.bot._handle_callback({"id": str(len(self.sent)), "data": data, "from": {"id": 7},
                                          "message": {"message_id": mid, "chat": {"id": 100}}})

    def approve_button(self, mid):
        return next(b["callback_data"] for row in rows(self.chat, mid) for b in row
                    if b.get("callback_data", "").startswith("v2.ok:"))


@pytest.fixture
def wire(db, monkeypatch):
    bot, chat = make_bot(db, monkeypatch)
    wire = ReviewWire(bot, chat)
    monkeypatch.setattr(telegram_bot, "_post", wire.post)
    monkeypatch.setattr(bot, "_api", telegram_bot.TelegramApprovalBot._api.__get__(bot))
    return wire


def test_number_two_opens_its_own_video_and_decides_only_that_run(db, tmp_path, monkeypatch, wire):
    bot = wire.bot
    a_dir, a = a_review(db, tmp_path, monkeypatch, "first")
    b_dir, b = a_review(db, tmp_path, monkeypatch, "second")
    for run_id, payload in (("first", a), ("second", b)):
        payload["title"] = run_id.capitalize() + " review"
        db.update_run(run_id, "pending_approval", script_payload=payload)
    mid = deliver(bot, db, b_dir, b, "second")
    deliver(bot, db, a_dir, a, "first")
    wire.tap(f"rvp:{db.run_key('first')}", mid)
    assert wire.visible[mid] == (a_dir / "master.mp4").read_bytes()

    screen = control.make_command_handler(db, lambda: None, lambda: "")
    text, keyboard = screen("creviews", "")
    assert "2. " + db.run_label("second") in html.unescape(text)
    number = next(b["callback_data"] for row in keyboard for b in row if b["text"] == "2")
    wire.tap(number, 101)  # selection comes from the dashboard
    assert wire.visible[mid] == (b_dir / "master.mp4").read_bytes()
    assert "Second review" in wire.chat.messages[mid]["caption"]
    assert bot.review.view()["run"] == "second"
    assert db.get_approval("first")["telegram_message_id"] is None
    assert db.get_approval("second")["telegram_message_id"] == mid
    assert wire.tap(wire.approve_button(mid), mid) == "approved"
    assert db.get_approval("first")["decision"] == "pending"
    assert db.get_approval("second")["decision"] == "approved"


def test_cached_switch_and_refused_switch_keep_video_and_keyboard_together(db, tmp_path, monkeypatch, wire):
    bot = wire.bot
    a_dir, a = a_review(db, tmp_path, monkeypatch, "alpha")
    b_dir, b = a_review(db, tmp_path, monkeypatch, "beta")
    mid = deliver(bot, db, a_dir, a, "alpha")
    deliver(bot, db, b_dir, b, "beta")
    first = f"rvp:{db.run_key('alpha')}"
    wire.tap(f"rvp:{db.run_key('beta')}", mid)
    beta_action = wire.approve_button(mid)
    wire.refuse["editMessageMedia"] = 429
    wire.tap(first, mid)
    assert bot.review.view()["run"] == "beta"
    assert get(db, "message-run", f"{bot.chat_id}:{mid}") == "beta"
    assert wire.approve_button(mid) == beta_action and wire.visible[mid] == (b_dir / "master.mp4").read_bytes()
    wire.refuse.clear()
    wire.tap(first, mid)
    assert ("editMessageMedia", []) in wire.sent  # cached file ID went through the real HTTP formatter
    assert wire.visible[mid] == (a_dir / "master.mp4").read_bytes()
    assert wire.tap(wire.approve_button(mid), mid) == "approved"
    assert db.get_approval("alpha")["decision"] == "approved"
    assert db.get_approval("beta")["decision"] == "pending"


def test_first_send_refusal_keeps_resend_until_media_arrives(db, tmp_path, monkeypatch, wire):
    root, payload = a_review(db, tmp_path, monkeypatch, "first-send")
    wire.refuse["sendVideo"] = 429
    for _ in range(2):
        assert deliver(wire.bot, db, root, payload, "first-send") is None
        incident, = items(db, "undelivered:first-send")
        key = db.run_key("first-send")
        assert incident["actions"] == [{"text": "Resend for review", "callback_data": f"resend:{key}"}]
        assert db.get_approval("first-send")["telegram_message_id"] is None
    wire.refuse.clear()
    mid = deliver(wire.bot, db, root, payload, "first-send")
    assert db.get_approval("first-send")["telegram_message_id"] == mid
    assert wire.visible[mid] == (root / "master.mp4").read_bytes() and not items(db, "undelivered:first-send")


def test_resend_returns_and_activates_acknowledged_replacement(db, tmp_path, monkeypatch, wire):
    root, payload = a_review(db, tmp_path, monkeypatch, "replacement")
    old = deliver(wire.bot, db, root, payload, "replacement")
    assert old == 102
    wire.chat.deleted.add(old)
    new = deliver(wire.bot, db, root, payload, "replacement")
    assert new == 103 and wire.bot.review.message() == new
    assert db.get_approval("replacement")["telegram_message_id"] == new
    assert wire.visible[new] == (root / "master.mp4").read_bytes()
    assert wire.tap(wire.approve_button(new), new) == "approved"


def test_repost_activates_the_copy_without_overwriting_a_numeric_run(db, tmp_path, monkeypatch, wire):
    root, payload = a_review(db, tmp_path, monkeypatch, "103")
    bot = wire.bot
    assert deliver(bot, db, root, payload, "103") == 102
    before = publishable.load_record(db, "103")
    assert before["copy"]["reel.caption"]
    adopt = bot.adopt_copies

    def after_swap(sent, old):
        assert db.get_approval("103")["telegram_message_id"] == bot.review.message() == sent["review"]
        return adopt(sent, old)

    monkeypatch.setattr(bot, "adopt_copies", after_swap)
    assert bot.layout.repost.rebuild("review", urgent=True) == {"review": 103}
    assert publishable.load_record(db, "103") == before
    assert bot.review.message() == db.get_approval("103")["telegram_message_id"] == 103
    assert wire.visible[103] == (root / "master.mp4").read_bytes()
    assert wire.tap(wire.approve_button(103), 103) == "approved"


@pytest.mark.parametrize("sender", ["renderer", "worker", "replacement"])
def test_repost_cannot_adopt_a_cut_superseded_after_the_copy_was_sent(db, tmp_path, monkeypatch, wire, sender):
    bot = wire.bot
    root, payload = a_review(db, tmp_path, monkeypatch, "revised")
    old = deliver(bot, db, root, payload, "revised")
    sender_bot = bot
    if sender == "worker":
        sender_bot = telegram_bot.TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
        sender_bot.layout.owner = "worker"
        monkeypatch.setattr(sender_bot, "_api", lambda *a, **kw: pytest.fail("The worker sent a layout message"))
    staged = []
    repost = bot.layout.repost
    mark = repost._mark_next

    def redeliver(row, new):
        mark(row, new)
        staged.append(new)
        (root / "master.mp4").write_bytes(b"newer acknowledged review")
        if sender == "replacement":
            wire.chat.deleted.add(old)
        deliver(sender_bot, db, root, payload, "revised")

    monkeypatch.setattr(repost, "_mark_next", redeliver)
    assert repost.rebuild("review", urgent=True) is None
    rejected_copy, = staged
    active = bot.review.message()
    approval = db.get_approval("revised")
    assert active != rejected_copy and approval["telegram_message_id"] == active
    assert bot.review.view()["revision"] == approval["revision"]
    assert wire.visible[active] == (root / "master.mp4").read_bytes()
    assert any(method == "deleteMessages" and rejected_copy in json.loads(data["message_ids"])
               for method, data in wire.chat.calls)
    assert wire.tap(wire.approve_button(rejected_copy), rejected_copy) is None
    assert wire.tap(wire.approve_button(active), active) == "approved"


def test_preupgrade_panel_recovers_through_an_explicit_delivery(db, tmp_path, monkeypatch, wire):
    from src.review_panel import STATE
    root, payload = a_review(db, tmp_path, monkeypatch, "older")
    bot = wire.bot
    mid = deliver(bot, db, root, payload, "older")
    record = bot.review.record("older")
    old_record = {key: record[key] for key in ("video", "cover", "pictures", "video_id", "cover_id", "fingerprint")}
    put(db, STATE, "older", old_record)
    view = bot.review.view()
    view.pop("revision")
    bot.review._save(view, mid)
    key = db.run_key("older")
    bot.review.refresh()
    assert rows(wire.chat, mid) == [[{"text": "Resend for review", "callback_data": f"resend:{key}"}]]
    screen = control.make_command_handler(db, lambda: None, lambda: "")
    assert any(b.get("callback_data") == f"resend:{key}" for row in screen("creviews", "")[1] for b in row)
    assert wire.tap(f"v2.ok:{key}", mid) is None and db.get_approval("older")["decision"] == "pending"
    assert deliver(bot, db, root, payload, "older") == mid
    assert wire.tap(wire.approve_button(mid), mid) == "approved"


@pytest.mark.parametrize(("reply", "displayed"), [("unchanged", "second"), ("timeout", "first")])
def test_lost_media_edit_reply_cannot_leave_an_old_decision_live(db, tmp_path, monkeypatch, wire, reply, displayed):
    bot = wire.bot
    roots = {}
    for run_id in ["first", "second"]:
        root, payload = a_review(db, tmp_path, monkeypatch, run_id)
        roots[run_id] = root
        mid = deliver(bot, db, root, payload, run_id)
    old_action = wire.approve_button(mid)
    attempts = []

    def lose_reply(url, **kwargs):
        if url.endswith("/editMessageMedia"):
            if not attempts:
                wire.post(url, **kwargs)  # Telegram actually applied the edit before the connection broke
            elif reply == "unchanged":
                return SimpleNamespace(ok=False, status_code=400, headers={"content-type": "application/json"},
                                       json=lambda: {"ok": False, "description": "message is not modified"})
            attempts.append(url)
            raise telegram_bot.requests.Timeout()
        return wire.post(url, **kwargs)

    monkeypatch.setattr(telegram_bot, "_post", lose_reply)
    monkeypatch.setattr(telegram_bot.time, "sleep", lambda _: None)
    wire.tap(f"rvp:{db.run_key('second')}", mid)
    monkeypatch.setattr(telegram_bot, "_post", wire.post)
    new = bot.review.message()
    assert new != mid and bot.review.view()["run"] == displayed
    assert wire.visible[new] == (roots[displayed] / "master.mp4").read_bytes()
    assert wire.tap(old_action, mid) is None
    assert wire.tap(wire.approve_button(new), new) == "approved"
    other = ({"first", "second"} - {displayed}).pop()
    assert db.get_approval(other)["decision"] == "pending"
