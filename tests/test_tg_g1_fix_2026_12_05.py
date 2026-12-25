"""TG group 1 fix round (independent review of a574dd31, 2026-12-04): every S1 driven through the real Telegram path.

The bot's own `_api` runs (its retries, its formatting, its callback encoding) over an offline wire that keeps what
Telegram would show: each message's caption, keyboard and the digest of the bytes it carries. Taps go through the
bot's callback dispatch, typed replies through `_process_update`, posts through the coordinator up to the publisher
call. Each test asserts what is persisted (the approval, the stored proof, the publisher calls), not a helper."""
import hashlib
import json
import time
from types import SimpleNamespace

import pytest
import requests

from src import config, control, publishable, telegram_bot
from src import telegram_state as ts
from tests.test_ui01e_review_panel import a_review, make_bot


def _digest(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _reply(ok=True, result=True, status=200, desc=None):
    body = {"ok": ok, "result": result, **({"description": desc} if desc else {})}
    return SimpleNamespace(ok=ok, status_code=status, headers={"content-type": "application/json"}, json=lambda: body)


class Wire:
    """Telegram, offline: messages with their caption, keyboard and the digest of the media they show; a file uploaded
    gets a handle named after its bytes; `intercept` can answer (or interrupt) a call first."""

    def __init__(self):
        self.msgs, self.next, self.intercept, self.answers, self.deleted = {}, 100, None, [], set()

    def _handle(self, ref, files, kind):
        if ref and str(ref).startswith("attach://"):
            ref = ref[9:]
        f = files.get(ref) or files.get(kind)
        if f is None:
            return ref                                   # a cached handle: shows whatever it names
        f = f[1] if isinstance(f, tuple) else f
        data = f.read() if hasattr(f, "read") else f
        return "h-" + _digest(data)

    def __call__(self, url, **kw):
        method = url.rpartition("/")[2]
        data, files = dict(kw.get("data") or kw.get("json") or {}), kw.get("files") or {}
        if self.intercept is not None:
            answer = self.intercept(method, data, files)
            if answer is not None:
                return answer
        return self.respond(method, data, files)

    def respond(self, m, d, f):
        if m == "answerCallbackQuery":
            self.answers.append(d.get("text", ""))
            return _reply()
        if m == "sendMediaGroup":
            out = []
            for item in json.loads(d["media"]):
                self.next += 1
                h = self._handle(item.get("media"), f, item["type"])
                self.msgs[self.next] = {**item, "method": m, "file": h}
                out.append({"message_id": self.next, item["type"]: [{"file_id": h}] if item["type"] == "photo"
                            else {"file_id": h}})
            return _reply(result=out)
        if m in ("sendVideo", "sendPhoto", "sendMessage", "sendRichMessage"):
            self.next += 1
            mid = self.next
            self.msgs[mid] = {**d, "method": m}
            res = {"message_id": mid}
            if m in ("sendVideo", "sendPhoto"):
                k = m[4:].lower()
                h = self._handle(d.get(k) or k, f, k)
                self.msgs[mid]["file"] = h
                res[k] = [{"file_id": h}] if k == "photo" else {"file_id": h}
                if k == "video" and "cover" in f:
                    res[k]["cover"] = [{"file_id": self._handle("cover", f, "cover")}]
            return _reply(result=res)
        if m.startswith("editMessage"):
            mid = int(d["message_id"])
            msg = self.msgs.setdefault(mid, {"message_id": mid})
            res = {"message_id": mid}
            if m == "editMessageMedia":
                media = json.loads(d["media"])
                k = media["type"]
                h = self._handle(media.get("media"), f, k)
                msg.update(caption=media.get("caption", ""), file=h)
                res[k] = [{"file_id": h}] if k == "photo" else {"file_id": h}
            for field in ("caption", "text", "reply_markup"):
                if field in d:
                    msg[field] = d[field]
            return _reply(result=res)
        if m in ("deleteMessage", "deleteMessages"):
            self.deleted.update(json.loads(d["message_ids"]) if "message_ids" in d else [int(d["message_id"])])
            return _reply()
        return _reply()

    def shows(self, mid) -> str | None:
        return str(self.msgs.get(mid, {}).get("file") or "").removeprefix("h-") or None

    def button(self, db, mid, action):
        markup = self.msgs[mid].get("reply_markup")
        rows = (json.loads(markup) if isinstance(markup, str) else markup or {}).get("inline_keyboard", [])
        for row in rows:
            for b in row:
                data = ts.decode(db, b.get("callback_data", ""))
                if data.partition(":")[0] == action:
                    return data
        raise AssertionError(f"no {action} button on {mid}: {rows}")


@pytest.fixture
def chat(db, tmp_path, monkeypatch):
    """The clean chat's review panel, its bot on the real _api over the offline wire."""
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", False, raising=False)
    monkeypatch.setattr(config, "REVIEW_UNDO_MINUTES", 10.0, raising=False)
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False, raising=False)
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path, raising=False)
    monkeypatch.setattr(telegram_bot, "_video_dimensions", lambda path: {"width": 720, "height": 1280})
    monkeypatch.setattr(telegram_bot.time, "sleep", lambda s: None)
    bot, _ = make_bot(db, monkeypatch)
    wire = Wire()
    monkeypatch.setattr(bot, "_api", telegram_bot.TelegramApprovalBot._api.__get__(bot))
    monkeypatch.setattr(telegram_bot, "_post", wire)
    queries = iter(range(1, 10_000))

    def review(run_id, **kw):
        root, payload = a_review(db, tmp_path, monkeypatch, run_id, **kw)
        return root, payload

    def send(run_id, video="master.mp4"):
        root = tmp_path / run_id
        run = db.get_run(run_id)
        return bot.send_approval_request(root / video, root / "thumbnail_cover.jpg", run["script_payload"], run_id)

    def tap(data, mid):
        cq = {"id": f"q{next(queries)}", "data": data, "from": {"id": 7, "first_name": "Op"},
              "message": {"message_id": mid, "chat": {"id": 100}}}
        return bot._handle_callback(cq)

    return SimpleNamespace(db=db, bot=bot, wire=wire, review=review, send=send, tap=tap, root=tmp_path,
                           decision=lambda r: (db.get_approval(r) or {}).get("decision"))


def _coordinator(chat):
    import main
    from src.publisher import MetaPublisher
    co = object.__new__(main.PipelineCoordinator)
    co.db, co.telegram_bot = chat.db, chat.bot
    co.publisher = object.__new__(MetaPublisher)
    co.publisher.db = chat.db
    co.schedule_posts = False
    return co


def _switch_interrupted(chat, *, crash: bool):
    """Reviews A and B; A shown; the switch to B reaches Telegram, then its answer is lost (a timeout, then a
    429 on the retry) or the process stops before it acknowledges it."""
    for run in ("rev_a", "rev_b"):
        chat.review(run)
        chat.send(run)
    mid = chat.bot.review.message()
    chat.tap("rvp:" + chat.db.run_key("rev_a"), mid)
    old_approve = chat.wire.button(chat.db, mid, "v2.ok")
    seen = []

    def interrupt(method, data, files):
        if method != "editMessageMedia":
            return None
        if not seen:
            chat.wire.respond(method, data, files)      # Telegram applied it: B is on screen
            seen.append("applied")
            if crash:
                raise SystemExit("stopped before the acknowledgement")
            raise requests.Timeout()
        return _reply(False, False, 429, "Too Many Requests")
    chat.wire.intercept = interrupt
    try:
        chat.tap("rvp:" + chat.db.run_key("rev_b"), mid)
    except SystemExit:
        pass
    chat.wire.intercept = None
    assert chat.wire.shows(mid) == _digest((chat.root / "rev_b" / "master.mp4").read_bytes())
    return mid, old_approve


@pytest.mark.parametrize("crash", [False, True], ids=["lost-answer-then-429", "restart-before-ack"])
def test_s1_1_a_saved_approve_cannot_decide_after_an_interrupted_switch(chat, crash):
    mid, old_approve = _switch_interrupted(chat, crash=crash)
    renderer = chat.bot
    if crash:   # the restarted process: a fresh bot over the same database and chat takes the tap
        bot = telegram_bot.TelegramApprovalBot(db=chat.db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
        bot._queue_navigation = lambda work: work() or True
        chat.bot = bot
    chat.tap(old_approve, mid)
    assert chat.decision("rev_a") == "pending" and chat.decision("rev_b") == "pending"
    # The renderer's next round recovers the panel by a fresh, acknowledged delivery of the page it shows
    chat.bot = renderer
    chat.bot.review.tick()
    current = chat.bot.review.message()
    shown = chat.bot.review.view()["run"]
    assert chat.wire.shows(current) == _digest((chat.root / shown / "master.mp4").read_bytes())


def test_s1_1_a_lost_regenerate_prompt_suspends_the_old_approve(chat):
    chat.review("rev_a")
    mid = chat.send("rev_a")
    old_approve = chat.wire.button(chat.db, mid, "v2.ok")
    seen = []

    def interrupt(method, data, files):
        if method != "editMessageCaption":
            return None
        if not seen:
            chat.wire.respond(method, data, files)      # the Regenerate question is on screen
            seen.append("applied")
            raise requests.Timeout()
        return _reply(False, False, 429, "Too Many Requests")
    chat.wire.intercept = interrupt
    chat.tap(chat.wire.button(chat.db, mid, "rvg"), mid)
    chat.wire.intercept = None
    chat.tap(old_approve, mid)
    assert chat.decision("rev_a") == "pending"


def test_s1_11_a_swapped_cached_handle_uploads_the_verified_video_again(chat):
    for run in ("rev_a", "rev_b"):
        chat.review(run)
        chat.send(run)
    mid = chat.bot.review.message()
    chat.tap("rvp:" + chat.db.run_key("rev_a"), mid)
    chat.tap("rvp:" + chat.db.run_key("rev_b"), mid)
    from src.review_panel import STATE
    a, b = chat.bot.review.record("rev_a"), chat.bot.review.record("rev_b")
    assert a["video_id"] and b["video_id"] and a["video_id"] != b["video_id"]
    ts.put(chat.db, STATE, "rev_a", {**a, "video_id": b["video_id"]})     # the damaged handle names B's video
    chat.tap("rvp:" + chat.db.run_key("rev_a"), mid)
    mid = chat.bot.review.message()
    assert chat.wire.shows(mid) == _digest((chat.root / "rev_a" / "master.mp4").read_bytes())
    chat.tap(chat.wire.button(chat.db, mid, "v2.ok"), mid)
    assert chat.decision("rev_a") == "approved"


def test_s1_2_a_proxy_of_another_master_is_never_the_review_video(chat, monkeypatch):
    root, _ = chat.review("rev_a")
    other = b"offline review video of another cut"
    (root / "review_proxy.mp4").write_bytes(other)
    from src.video_composer import VideoComposer

    def no_encoder(master, proxy):
        raise OSError("no encoder offline")
    monkeypatch.setattr(VideoComposer, "make_review_proxy", staticmethod(no_encoder))
    chat.bot.redeliver_review(chat.db.get_run("rev_a"))   # an unproven proxy: sent from its review-video thread
    import threading
    for t in threading.enumerate():
        if t.name == "review-video":
            t.join(10)
    mid = chat.bot.review.message()
    assert mid and chat.wire.shows(mid) != _digest(other)
    assert chat.wire.shows(mid) == _digest((root / "master.mp4").read_bytes())
    # A proxy whose recorded pair names this master is used, as before
    ts.record_proxy(root / "master.mp4", root / "review_proxy.mp4")
    assert ts.review_video(chat.db.get_run("rev_a")) == root / "review_proxy.mp4"


def _approved(chat, run="rev_a", **kw):
    root, _ = chat.review(run, **kw)
    (root / "master.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nFirst words.\n", encoding="utf-8")
    mid = chat.send(run)
    chat.tap(chat.wire.button(chat.db, mid, "v2.ok"), mid)
    assert chat.decision(run) == "approved"
    return root, mid


@pytest.mark.parametrize("damage", ["lost", "partial"])
def test_s1_3_a_lost_sidecar_record_holds_the_facebook_captions(chat, monkeypatch, damage):
    from src.publisher import FacebookPageReelsPublisher
    root, mid = _approved(chat)
    (root / "master.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nChanged words.\n", encoding="utf-8")
    key = f"rev_a:{mid}"
    if damage == "lost":
        with chat.db._conn() as conn:
            conn.execute("DELETE FROM telegram_transport WHERE namespace='review-files' AND key=?", (key,))
    else:
        files = ts.get(chat.db, "review-files", key)
        files.pop("captions")
        ts.put(chat.db, "review-files", key, files)
    chat.db.record_publication(chat.db.get_run("rev_a")["topic_id"], "rev_a", "facebook", "published",
                               {"post_urls": {"facebook": "https://example.invalid/reel/123"}})
    uploads = []
    monkeypatch.setattr(FacebookPageReelsPublisher, "upload_captions",
                        lambda self, video, path: uploads.append(path) or {"locale": "en_US"})
    reply = _coordinator(chat).add_facebook_captions("rev_a")
    assert uploads == [] and "not added" in reply


def test_s1_3_a_lost_posting_copy_is_never_read_as_no_card(chat):
    root, _ = _approved(chat)
    with chat.db._conn() as conn:
        conn.execute("DELETE FROM telegram_transport WHERE namespace=? AND key=?", (publishable.REVIEW_COPY, "rev_a"))
    co = _coordinator(chat)
    assert co._binding_problem("rev_a") == ts.COPY_GONE
    run = chat.db.get_run("rev_a")
    with pytest.raises(ValueError, match="no longer recorded"):
        co.publisher.build_envelope("rev_a", root / "master.mp4", root / "thumbnail_cover.jpg",
                                    root / "thumbnail_cover.jpg", run["script_payload"])


def test_s1_3_review_records_outlive_the_90_day_cleanup(chat, monkeypatch):
    _approved(chat)
    later = time.time() + 120 * 86400
    monkeypatch.setattr(ts.time, "time", lambda: later)
    ts.put(chat.db, "callback", "unrelated", "x")                       # any write runs the cleanup
    assert publishable.load_record(chat.db, "rev_a") is not None
    assert _coordinator(chat)._binding_problem("rev_a") is None


def test_s1_4_the_facebook_carousel_is_in_the_reviewed_fingerprint(chat):
    from PIL import Image
    root, _ = chat.review("rev_a")
    for folder, colour in (("carousel", "green"), ("carousel_fb", "green")):
        (root / folder).mkdir(exist_ok=True)
        Image.new("RGB", (10, 10), colour).save(root / folder / "carousel_slide_01.jpg")
    mid = chat.send("rev_a")
    Image.new("RGB", (10, 10), "black").save(root / "carousel_fb" / "carousel_slide_01.jpg")   # FB's slide only
    chat.tap(chat.wire.button(chat.db, mid, "v2.ok"), mid)
    assert chat.decision("rev_a") == "pending"


def test_s1_5_a_manual_short_needs_an_approved_review(chat, monkeypatch):
    chat.review("rev_a")
    chat.send("rev_a")                                   # delivered, never approved
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True, raising=False)
    co = _coordinator(chat)
    calls = []
    monkeypatch.setattr(co.publisher, "publish_short", lambda envelope, dry_run: calls.append(dry_run) or {})
    handler = control.make_command_handler(chat.db, lambda: None, lambda: "",
                                           run_actions={"ytshort": co.post_youtube_short})
    reply = handler("ytshort", chat.db.run_key("rev_a"))   # a bare tap asks first (QF-159), offering nothing
    assert calls == [] and "Short not offered" in str(reply) and "not approved" in str(reply)


def test_s1_5_cli_approve_checks_the_current_telegram_delivery(chat, monkeypatch):
    import main
    root, _ = chat.review("rev_a")
    chat.send("rev_a")
    (root / "master.mp4").write_bytes(b"another cut entirely")
    monkeypatch.setattr(main, "PipelineDatabase", lambda: chat.db)
    monkeypatch.setattr(main, "setup_logging", lambda: None)
    assert main.main(["review", "approve", "rev_a"]) == 1
    assert chat.decision("rev_a") == "pending"


def test_s1_6_a_post_for_real_confirmation_is_one_use_and_bound(chat, monkeypatch):
    monkeypatch.setattr("src.publisher.UploadPostPublisher.configured", lambda self: True)   # QF-162: an account
    import main
    root, _ = _approved(chat)
    chat.db.update_run("rev_a", "simulated")
    co = _coordinator(chat)
    posted = []
    monkeypatch.setattr(main.PipelineCoordinator, "promote_run",
                        lambda self, run_id, now=False: posted.append(run_id) or "ok")
    handler = control.make_command_handler(chat.db, lambda: None, lambda: "", run_actions={"promote": co.promote_run})
    text, rows = handler("postreal", chat.db.run_key("rev_a"))
    promote = next(b["callback_data"] for row in rows for b in row if b["callback_data"].startswith("promote:"))
    # The replacement: a new cut is approved after the confirmation was shown
    chat.db.reset_approval("rev_a")
    chat.db.update_run("rev_a", "pending_approval")
    (root / "master.mp4").write_bytes(b"the replacement cut")
    mid = chat.send("rev_a")
    chat.tap(chat.wire.button(chat.db, mid, "v2.ok"), mid)
    chat.db.update_run("rev_a", "simulated")
    handler(*promote.split(":", 1))
    assert posted == []
    # A fresh confirmation works once, and only once
    text, rows = handler("postreal", chat.db.run_key("rev_a"))
    promote = next(b["callback_data"] for row in rows for b in row if b["callback_data"].startswith("promote:"))
    handler(*promote.split(":", 1))
    handler(*promote.split(":", 1))
    assert posted == ["rev_a"]


def test_s1_6_an_expired_confirmation_posts_nothing(chat, monkeypatch):
    monkeypatch.setattr("src.publisher.UploadPostPublisher.configured", lambda self: True)   # QF-162: an account
    import main
    _approved(chat)
    chat.db.update_run("rev_a", "simulated")
    posted = []
    monkeypatch.setattr(main.PipelineCoordinator, "promote_run", lambda self, run_id, now=False: posted.append(run_id))
    co = _coordinator(chat)
    handler = control.make_command_handler(chat.db, lambda: None, lambda: "", run_actions={"promote": co.promote_run})
    _, rows = handler("postreal", chat.db.run_key("rev_a"))
    promote = next(b["callback_data"] for row in rows for b in row if b["callback_data"].startswith("promote:"))
    later = time.time() + control.PROMOTE_CONSENT_SECONDS + 1
    monkeypatch.setattr(control.clock, "time", lambda: later)
    handler(*promote.split(":", 1))
    assert posted == []


@pytest.mark.parametrize("damage", ["missing_report", "missing_master", "malformed", "dry_needs_review"])
def test_s2_post_for_real_is_offered_only_on_the_live_reading(chat, damage):
    root, _ = _approved(chat)
    chat.db.update_run("rev_a", "simulated")
    report = root / "release_report.json"
    if damage == "missing_report":
        report.unlink()
    elif damage == "missing_master":
        (root / "master.mp4").unlink()
    elif damage == "malformed":
        report.write_text('[{"bad": true}]', encoding="utf-8")
    else:
        data = json.loads(report.read_text(encoding="utf-8"))
        data.update(status="needs_review", dry_run=True)
        data["checks"][0]["status"] = "needs_review"
        report.write_text(json.dumps(data), encoding="utf-8")
    handler = control.make_command_handler(chat.db, lambda: None, lambda: "")
    text, rows = handler("postreal", chat.db.run_key("rev_a"))
    assert not any(b["callback_data"].startswith(("promote:", "postnow:")) for row in rows for b in row)
    # History's pages stay readable whatever the report holds (a malformed one crashed them)
    control.history_details(chat.db, chat.db.run_key("rev_a"))


@pytest.mark.parametrize("damage", ["json", "shape"])
def test_s2_a_damaged_panel_record_is_replaced_by_a_fresh_delivery(chat, damage):
    from src.review_panel import STATE
    chat.review("rev_a")
    chat.send("rev_a")
    if damage == "json":
        with chat.db._conn() as conn:
            conn.execute("UPDATE telegram_transport SET value='{' WHERE namespace=? AND key=?", (STATE, "rev_a"))
    else:
        ts.put(chat.db, STATE, "rev_a", ["invalid"])
    handler = control.make_command_handler(chat.db, lambda: None, lambda: "")
    text, rows = handler("creviews", "")
    assert "Reviews waiting" in text
    assert chat.send("rev_a")


def test_s2_a_damaged_posting_copy_does_not_stop_the_undo_clock(chat):
    _approved(chat)
    with chat.db._conn() as conn:
        conn.execute("UPDATE telegram_transport SET value='{' WHERE namespace=? AND key=?",
                     (publishable.REVIEW_COPY, "rev_a"))
    chat.bot.review.undo_until("rev_a")
    chat.bot.review.tick()


def test_s1_9_an_old_v2_edit_button_does_not_open_the_replacement_form(db, monkeypatch):
    from src import telegram_bot as tg
    keyboard = tg._v2_review_keyboard("47", False, 3)
    edit = next(b["callback_data"] for row in keyboard["inline_keyboard"] for b in row
                if b["text"].startswith("✏️"))
    assert edit == "edit:47:3"
    reply = control.make_command_handler(db, lambda: None, lambda: "")("edit", "47@2 7")
    assert "changed" in str(reply)



def _quoted(chat, mid, keyboard=True):
    """The replied message as Telegram hands it back: its plain caption as shown, with or without its keyboard."""
    from src.notifications import plain
    msg = chat.wire.msgs[mid]
    out = {"message_id": mid, "chat": {"id": 100}, "caption": plain(msg.get("caption") or "")}
    if keyboard:
        markup = msg.get("reply_markup")
        out["reply_markup"] = json.loads(markup) if isinstance(markup, str) else markup
    return out


def _typed(chat, text, reply=None, quote=None, handler=None):
    msg = {"message_id": 900 + len(chat.wire.msgs), "from": {"id": 7}, "chat": {"id": 100}, "text": text,
           "date": int(time.time())}
    if reply:
        msg["reply_to_message"] = reply
    if quote:
        msg["quote"] = {"text": quote, "is_manual": True, "position": 0}
    chat.bot.start_operator_job = lambda title, work, **kw: work()
    chat.bot.show_dashboard = lambda *a, **kw: True
    chat.bot._run_command = lambda h, cmd, args, target=None: h(cmd, args)
    chat.bot._process_update({"message": msg}, handler or control.make_command_handler(chat.db, lambda: None,
                                                                                         lambda: ""))


def _issues(chat):
    return [i["run_id"] for i in chat.db.list_open_issues()]


@pytest.fixture
def two_reviews(chat, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ISSUES_DIR", tmp_path / "issues", raising=False)
    for run in ("rev_a", "rev_b"):
        chat.review(run)
        chat.send(run)
    mid = chat.bot.review.message()
    chat.tap("rvp:" + chat.db.run_key("rev_a"), mid)
    return mid


def test_s1_7_a_keyboardless_reply_files_against_the_run_it_showed(chat, two_reviews):
    mid = two_reviews
    _typed(chat, "/issue The crop cuts the dome", reply=_quoted(chat, mid, keyboard=False))
    assert _issues(chat) == ["rev_a"]


def test_s1_7_a_selected_quote_of_an_edited_message_is_not_filed_on_the_run_shown_now(chat, two_reviews):
    from src.notifications import plain
    mid = two_reviews
    original = plain(chat.wire.msgs[mid]["caption"])
    line = next(x for x in original.splitlines() if x.startswith("Run #"))
    chat.tap("rvp:" + chat.db.run_key("rev_b"), mid)
    _typed(chat, "/issue The quoted run", reply=_quoted(chat, chat.bot.review.message()), quote=line)
    assert "rev_b" not in _issues(chat)


def test_s1_7_a_bare_issue_keeps_the_run_it_was_sent_about(chat, two_reviews):
    mid = two_reviews
    _typed(chat, "/issue", reply=_quoted(chat, mid, keyboard=False))
    chat.tap("rvp:" + chat.db.run_key("rev_b"), mid)
    _typed(chat, "Check this crop")
    assert _issues(chat) == ["rev_a"]


# ------------------------------------------------------------------------------------------------ round 2
@pytest.fixture
def cards(chat, monkeypatch):
    """The earlier layouts (no review panel): V2 pairs when `v2`, else the legacy card."""
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False, raising=False)
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", True, raising=False)
    return chat


def _tap_on(chat, data, mid, **message):
    cq = {"id": f"q{mid}{len(chat.wire.answers)}", "data": data, "from": {"id": 7, "first_name": "Op"},
          "message": {"message_id": mid, "chat": {"id": 100}, **message}}
    return chat.bot._handle_callback(cq)


@pytest.mark.parametrize("damage", ["missing-id", "no-list", "wrong-type"])
def test_s1_8_an_unreadable_v2_pair_never_rejects_at_once(cards, damage):
    chat = cards
    chat.review("rev_a")
    chat.send("rev_a")
    mid = chat.db.get_approval("rev_a")["telegram_message_id"]
    assert ts.get(chat.db, "review-kind", f"rev_a:{mid}") == "pair"
    saved = ts.get(chat.db, "review-messages", "rev_a")
    chat.db.delete_telegram_card("review:rev_a")
    ts.put(chat.db, "review-messages", "rev_a", {"missing-id": saved[:1], "no-list": None, "wrong-type": "x"}[damage])
    _tap_on(chat, "reject:" + chat.db.run_key("rev_a"), mid, video={"file_id": "v"})   # a pre-revision saved tap
    assert chat.decision("rev_a") == "pending"


def test_s1_10_a_cover_lock_retires_the_legacy_cards_old_decisions(cards, monkeypatch):
    chat = cards
    monkeypatch.setattr(config, "TELEGRAM_CARDS_V2", False, raising=False)
    root, _ = chat.review("rev_a")
    mid = chat.send("rev_a")
    old = chat.wire.button(chat.db, mid, "approve")
    from PIL import Image
    Image.new("RGB", (20, 20), "yellow").save(root / "thumbnail_variant_b_intrigue.jpg")
    handler = control.make_command_handler(chat.db, lambda: None, lambda: "",
                                           run_actions={"cover": chat.bot.refresh_review_cover})
    handler("covlock", "rev_a:b")
    assert chat.db.get_approval("rev_a")["revision"] == 1
    card = chat.db.get_approval("rev_a")["telegram_message_id"]
    _tap_on(chat, old, card)
    assert chat.decision("rev_a") == "pending"
    _tap_on(chat, chat.wire.button(chat.db, card, "approve"), card)
    assert chat.decision("rev_a") == "approved"


def test_s2_a_pair_interrupted_before_it_was_recorded_is_withdrawn_and_alerted_at_startup(cards, monkeypatch):
    import main
    chat = cards
    chat.review("rev_a")

    def stop(*a, **k):
        raise SystemExit("restart after both acknowledgements, before the record")
    monkeypatch.setattr(chat.db, "bind_review_message", stop)
    with pytest.raises(SystemExit):
        chat.send("rev_a")
    monkeypatch.setattr(chat.db, "bind_review_message", type(chat.db).bind_review_message.__get__(chat.db))
    sent = {m for m, d in chat.wire.msgs.items() if d.get("method") in ("sendVideo", "sendRichMessage")}
    assert len(sent) == 2
    bot = telegram_bot.TelegramApprovalBot(db=chat.db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    bot._queue_navigation = lambda work: work() or True
    co = SimpleNamespace(db=chat.db, telegram_bot=bot)
    main.resume_reviews(co, lambda run_id, resend: None)
    assert sent <= chat.wire.deleted
    alerts = [d for d in chat.wire.msgs.values() if "Review not delivered" in str(d.get("text"))]
    assert alerts and "resend:" in str(alerts[-1].get("reply_markup"))


def test_s2_a_damaged_neighbouring_card_does_not_stop_the_alert_retry(cards):
    chat = cards
    for run in ("rev_a", "rev_b"):
        chat.review(run)
    chat.wire.intercept = lambda m, d, f: (_reply(False, False, 503, "unavailable") if m == "sendMessage"
                                           and d.get("message_thread_id") == config.TELEGRAM_TOPICS["needs"] else None)
    chat.send("rev_a")
    chat.wire.intercept = None
    pending = chat.db.get_approval("rev_a")["telegram_message_id"]
    assert ts.get(chat.db, "review-need-notice", "rev_a") == {"pending": pending}
    chat.db.put_telegram_card("review:rev_b", config.TELEGRAM_TOPICS["reviews"], 999, "review_pair",
                              {"run_id": "rev_b", "status": "waiting"})
    with chat.db._conn() as conn:
        conn.execute("UPDATE telegram_cards SET payload='{' WHERE card_id='review:rev_b'")
    chat.bot.reap_decided_reviews()
    assert isinstance(ts.get(chat.db, "review-need-notice", "rev_a"), int)


class _Stop(BaseException):
    """Ends a wait the test's updates have run out for (never caught by the bot's own handlers)."""


def test_s2_the_standalone_waiter_reads_the_words_its_panel_asks_for(chat):
    chat.review("rev_a")
    mid = chat.send("rev_a")
    step = iter(range(1, 20))
    seen = []

    def updates(method, data, files):
        if method != "getUpdates":
            return None
        i = next(step)
        kinds = json.loads(data["allowed_updates"])
        seen.append(kinds)
        if i == 1:
            cb = chat.wire.button(chat.db, mid, "rvg")
        elif i == 2:
            cb = next(ts.decode(chat.db, b["callback_data"]) for row in json.loads(chat.wire.msgs[mid]["reply_markup"])[
                "inline_keyboard"] for b in row if ts.decode(chat.db, b["callback_data"]).startswith("rvs:")
                and ":other:" in ts.decode(chat.db, b["callback_data"]))
        elif i == 3:
            msg = {"message_id": 800, "from": {"id": 7}, "chat": {"id": 100}, "text": "Use the other crop",
                   "date": int(time.time())}
            return _reply(result=[{"update_id": 300 + i, "message": msg}] if "message" in kinds else [])
        else:
            raise _Stop("the waiter kept polling")
        cq = {"id": f"w{i}", "data": cb, "from": {"id": 7, "first_name": "Op"},
              "message": {"message_id": mid, "chat": {"id": 100}}}
        return _reply(result=[{"update_id": 300 + i, "callback_query": cq}])
    chat.wire.intercept = updates
    try:
        outcome = chat.bot.wait_for_decision("rev_a", timeout_seconds=60, poll_interval=0)
    except _Stop:
        outcome = "kept polling without the typed words"
    assert outcome == "regenerate"
    assert "message" in seen[2]


def test_s2_every_actionable_v2_review_screen_has_one_home():
    """The V2 cards (topic Reviews) carry the one 🏠; the clean chat's review panel sits under the dashboard and has
    none by design (D1, src/telegram_ui.py and tests/test_ui01e_review_panel.py)."""
    from src.telegram_ui import HOME_CB
    keyboard = telegram_bot._v2_review_keyboard("47", False, 0)["inline_keyboard"]
    assert sum(b.get("callback_data") == HOME_CB for row in keyboard for b in row) == 1
    undo = telegram_bot._v2_undo_keyboard("47", 0, "approved", time.time() + 60)["inline_keyboard"]
    assert sum(b.get("callback_data") == HOME_CB for row in undo for b in row) == 1
