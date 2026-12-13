"""TG G10: card delivery and text (QF-216, QF-219, QF-175, QF-206).

Every test drives the real bot (its `_api` and Telegram formatter, `_process_update` or the panel's taps) over a fake
HTTP transport that parses HTML as Telegram does: an unbalanced or unknown tag, a broken entity, or a text over 4,096
(a caption over 1,024) displayed UTF-16 units is refused with Telegram's 400. Nothing calls Telegram."""
import html
import json
import re
from types import SimpleNamespace

import pytest
from PIL import Image

from src import config, telegram_bot
from tests.test_ui01e_review_panel import FakeTelegram, a_review, deliver, typed
from tests.test_ui01e_review_panel import make_bot as ui01e_bot
from tests.test_ui01e_review_panel import clean_chat as clean_chat

_SUPPORTED = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "a", "code", "pre", "blockquote",
              "tg-spoiler", "span", "tg-emoji", "tg-time"}


def telegram_parse(text):
    """(displayed text, links) as Telegram's HTML parse mode reads `text`; ValueError as its "can't parse entities"."""
    stack, shown, links, href = [], [], [], None
    for token in re.split(r"(<[^>]*>|&[^;\s<]*;)", str(text)):
        if not token:
            continue
        if token.startswith("<"):
            inner = token[1:-1].strip()
            name = (inner.lstrip("/").split() or [""])[0].lower()
            if name not in _SUPPORTED:
                raise ValueError(f"unsupported start tag {name!r}")
            if inner.startswith("/"):
                if not stack or stack.pop() != name:
                    raise ValueError(f"unmatched end tag {name!r}")
                if name == "a":
                    links.append(href)
            else:
                stack.append(name)
                if name == "a":
                    href = html.unescape((re.search(r"href=[\"']([^\"']*)", inner) or [None, ""])[1])
        elif token.startswith("&"):
            if not re.fullmatch(r"&(#\d+|#x[0-9a-fA-F]+|lt|gt|amp|quot);", token):
                raise ValueError(f"unsupported entity {token!r}")
            shown.append(html.unescape(token))
        else:
            if "<" in token:
                raise ValueError("unclosed start tag")
            shown.append(token)
    if stack:
        raise ValueError(f"can't find end tag corresponding to start tag {stack[-1]!r}")
    return "".join(shown), links


def units(text):
    return len(text.encode("utf-16-le")) // 2


class Wire:
    """The HTTP transport under the real `_api`: Telegram's parse and length rules, then the fake chat."""

    def __init__(self, bot, chat):
        self.bot, self.chat, self.refused, self.delivered, self.inbox = bot, chat, [], [], []

    def check(self, method, data):
        fields = []
        if data.get("parse_mode") == "HTML":
            fields += [("text", data["text"], 4096)] if "text" in data else []
            fields += [("caption", data["caption"], 1024)] if "caption" in data else []
        if isinstance(data.get("media"), str):
            for media in (lambda v: v if isinstance(v, list) else [v])(json.loads(data["media"])):
                if media.get("parse_mode") == "HTML" and "caption" in media:
                    fields.append(("caption", media["caption"], 1024))
        for name, value, limit in fields:
            shown, _ = telegram_parse(value)
            if units(shown) > limit:
                raise ValueError(f"{'message' if name == 'text' else 'caption'} is too long")
        markup = data.get("reply_markup")
        for row in (json.loads(markup) if isinstance(markup, str) else markup or {}).get("inline_keyboard", []):
            for button in row:   # review F3: Telegram's button limits
                if len(str(button.get("callback_data", "")).encode()) > 64:
                    raise ValueError(f"BUTTON_DATA_INVALID: callback_data over 64 bytes: {button['callback_data']!r}")
                if units(str((button.get("copy_text") or {}).get("text", ""))) > 256:
                    raise ValueError("copy_text over 256 UTF-16 units")

    def post(self, url, **kwargs):
        method = url.rpartition("/")[2]
        data = dict(kwargs.get("data") or {})
        if method == "getUpdates":
            batch = self.inbox.pop(0) if self.inbox else []
            return SimpleNamespace(ok=True, status_code=200, headers={"content-type": "application/json"},
                                   json=lambda: {"ok": True, "result": batch})
        try:
            self.check(method, data)
        except ValueError as e:
            self.refused.append((method, str(e)))
            body, status = {"ok": False, "description": f"Bad Request: can't parse entities: {e}"}, 400
        else:
            try:
                body, status = {"ok": True, "result": self.chat(method, **kwargs)}, 200
                self.delivered.append((method, data))
            except RuntimeError as e:
                body, status = {"ok": False, "description": str(e).partition("HTTP 400 ")[2] or str(e)}, 400
        return SimpleNamespace(ok=status == 200, status_code=status, headers={"content-type": "application/json"},
                               json=lambda: body)


def wired(bot, fake, monkeypatch):
    wire = Wire(bot, fake)
    monkeypatch.setattr(telegram_bot, "_post", wire.post)
    monkeypatch.setattr(bot, "_api", telegram_bot.TelegramApprovalBot._api.__get__(bot))
    return wire


@pytest.fixture(autouse=True)
def stopped_bots(monkeypatch):
    """Every bot a test here makes is stopped before the test's patches are undone (review F2: a bot's layout loop
    and cleanup pools, left running, deleted the next test's messages and reached the real Bot API): its layout
    loop halted, then its pools drained. It wraps __init__ itself, after conftest's drained_bots (which needs it
    first), so both see each bot."""
    from src.telegram_bot import TelegramApprovalBot
    made = []
    real_init = TelegramApprovalBot.__init__

    def tracked(self, *args, **kwargs):
        real_init(self, *args, **kwargs)
        made.append(self)
    monkeypatch.setattr(TelegramApprovalBot, "__init__", tracked)
    yield made
    for bot in made:
        layout = bot.__dict__.get("_layout")
        if layout is not None:
            layout.halt()
        settle(bot)
        bot.drain()


def make_bot(db, monkeypatch):
    """UI-01e's clean-chat bot, with no renderer loop to outlive the test (review F2)."""
    bot, fake = ui01e_bot(db, monkeypatch)
    monkeypatch.setattr(bot.layout, "start", lambda: None)
    return bot, fake


@pytest.fixture
def plain_bot(db, monkeypatch):
    """A bot of the earlier chat (no clean chat), its real _api over the wire. Its layout never starts a loop, a
    timer or a background delete (as make_bot's): what it sends is sent within the test."""
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False, raising=False)
    from src.telegram_bot import TelegramApprovalBot
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    monkeypatch.setattr(bot.layout, "start", lambda: None)
    monkeypatch.setattr(bot, "_delete_soon", bot.delete_message)
    bot.layout.timer = lambda *a, **k: type("T", (), {"start": lambda self: None, "daemon": True})()
    fake = FakeTelegram()
    return bot, fake, wired(bot, fake, monkeypatch)


# ------------------------------------------------------------------------------------------------ QF-216
def marked_caption():
    """A 1,088-character marked-up caption Telegram shows in 1,000 units or fewer: italic spans, links, an emoji
    pair (two UTF-16 units each) and escaped entities, its ending last."""
    parts = ["🏛 <b>Göbekli Tepe</b> &amp; its pillars"]
    k = 0
    while True:
        k += 1
        piece = f'\n<i>Line {k}: carved T-pillars &amp; foxes 🦊</i>'
        if len("".join(parts)) + len(piece) + 80 > 1088:
            break
        parts.append(piece)
    text = "".join(parts)
    ending = "\n<i>THE ENDING &amp; credit</i>"
    text += "\n" + "x" * (1088 - len(text) - len(ending) - 1) + ending
    assert len(text) == 1088
    return text


def test_a_1088_character_marked_up_caption_is_sent_whole_with_valid_entities(plain_bot, tmp_path):
    bot, fake, wire = plain_bot
    caption = marked_caption()
    assert units(telegram_parse(caption)[0]) <= 1024
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (8, 8), "red").save(photo)
    assert bot.send_photo(photo, caption)
    assert not wire.refused
    method, data = wire.delivered[-1]
    shown, _ = telegram_parse(data["caption"])
    assert method == "sendPhoto" and shown.endswith("THE ENDING & credit")   # nothing was cut


def test_a_caption_over_the_limit_is_cut_on_displayed_text_with_its_tags_closed(plain_bot, tmp_path):
    bot, fake, wire = plain_bot
    caption = "<b>Head</b>\n<i>" + "🦊 a &amp; b " * 200 + "</i>"       # 2,400+ displayed units, emoji at every cut
    photo = tmp_path / "p.jpg"
    Image.new("RGB", (8, 8), "red").save(photo)
    assert bot.send_photo(photo, caption)
    assert not wire.refused
    shown, _ = telegram_parse(wire.delivered[-1][1]["caption"])
    assert 1000 <= units(shown) <= 1024 and shown.endswith("…")
    assert "�" not in shown and not re.search("[\ud800-\udfff]", shown)   # no emoji split in two


def test_an_album_caption_is_never_sliced_raw(plain_bot, tmp_path):
    bot, fake, wire = plain_bot
    caption = marked_caption()
    paths = []
    for n in range(2):
        paths.append(tmp_path / f"{n}.jpg")
        Image.new("RGB", (8, 8), "red").save(paths[-1])
    bot._album([{"type": "photo", "path": str(p), "caption": caption} for p in paths])
    assert not wire.refused
    method, data = wire.delivered[-1]
    assert method == "sendMediaGroup"
    assert telegram_parse(json.loads(data["media"])[0]["caption"])[0].endswith("THE ENDING & credit")


def six_receipts():
    url = "https://www.facebook.com/relic/posts/" + "9" * 1100
    return "📮 <b>Posted</b> · Sigiriya\n" + "\n".join(
        f'• <a href="{url}{k}">Receipt {k}: Facebook Reel</a>' for k in range(6))


def test_six_receipt_links_stay_links_on_one_page(plain_bot):
    bot, fake, wire = plain_bot
    text = six_receipts()
    assert len(text) > 6000 and units(telegram_parse(text)[0]) < 600
    mid = bot._api("sendMessage", data={"chat_id": "100", "text": "x"})["message_id"]
    bot.show_navigation_panel(mid, text)
    method, data = wire.delivered[-1]
    shown, links = telegram_parse(data["text"])
    assert "Page 1 of" not in shown
    assert len(links) == 6 and all(link.endswith(str(k)) for k, link in enumerate(links))


def test_a_long_text_pages_on_displayed_length_and_keeps_every_link_across_pages(plain_bot, db):
    bot, fake, wire = plain_bot
    url = "https://example.org/receipt/"
    text = "<b>Receipts</b>\n" + "\n".join(f'<i>Post {k}</i> · <a href="{url}{k}">open receipt {k}</a> ' + "w" * 60
                                           for k in range(120))
    mid = bot._api("sendMessage", data={"chat_id": "100", "text": "x"})["message_id"]
    bot.show_navigation_panel(mid, text)
    first = wire.delivered[-1][1]
    shown, links = telegram_parse(first["text"])
    pages = int(re.search(r"Page 1 of (\d+)", shown)[1])
    every = list(links)
    key = next(b["callback_data"] for row in json.loads(first["reply_markup"])["inline_keyboard"] for b in row
               if b["callback_data"].startswith("page:")).split(":")[1]
    from src.telegram_pages import render
    for n in range(1, pages):
        page_text, _ = render(db, key, n)
        assert units(telegram_parse(page_text)[0]) <= 4096
        every += telegram_parse(page_text)[1]
    assert every == [f"{url}{k}" for k in range(120)]   # each link whole, once, in order: none sliced or lost


# ---- the notifications panel: the real tap path (_process_update) over the wire
_ids = iter(range(5000, 900000))


def note_tap(bot, data, mid):
    """A tap through the real intake: getUpdates hands it to poll_once, which admits and dispatches it."""
    from src.telegram_layout import NOTIFICATIONS, slot_message
    mid = slot_message(bot.db, NOTIFICATIONS) or mid   # the panel as it is now (a tap may re-post it in order)
    n = next(_ids)
    telegram_bot._post.__self__.inbox.append([{"update_id": n, "callback_query": {
        "id": f"cq{n}", "data": data, "from": {"id": 7, "first_name": "Op"},
        "message": {"message_id": mid, "chat": {"id": 100}}}}])
    bot.poll_once(lambda c, a: "", timeout=0)


@pytest.fixture
def clean_bot(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    wire = wired(bot, fake, monkeypatch)
    return bot, fake, wire


def panel_text(bot, fake):
    from src.telegram_layout import NOTIFICATIONS, slot_message
    mid = slot_message(bot.db, NOTIFICATIONS)
    return mid, fake.messages[mid]["text"], json.loads(fake.messages[mid]["reply_markup"])["inline_keyboard"]


def test_a_notice_keeps_its_stored_link_on_its_page(clean_bot, db):
    bot, fake, wire = clean_bot
    body = ("The Reel was booked for Facebook and Instagram, and its receipt is kept below. " * 21).strip()
    bot.notify("📮 <b>Posted</b> · Sigiriya\n" + body,
               buttons=[[{"text": "Open the Facebook post", "url": "https://www.facebook.com/relic/posts/1727"}]])
    from src import notifications
    item = notifications.open_items(db)[0]
    assert 1700 <= len(item["body"]) and "<a href=" in item["body"]
    bot.layout.tick(force=True)
    mid, _, _ = panel_text(bot, fake)
    note_tap(bot, f"n:{item['id']}", mid)
    _, text, _ = panel_text(bot, fake)
    shown, links = telegram_parse(text)
    assert links == ["https://www.facebook.com/relic/posts/1727"] and "Open the Facebook post" in shown
    assert not wire.refused


def test_a_5118_character_notice_keeps_its_reason_reachable_on_the_list_and_its_pages(clean_bot, db):
    bot, fake, wire = clean_bot
    evidence = "\n".join(f"step {k}: render log line with ffmpeg output and timings" for k in range(95))
    reason = "REASON: the release gate refused the master because loudness was -9 LUFS."
    text = f"❌ <b>Publish failed</b>\n{evidence}\n{reason}"
    from src import notifications
    notifications.post(db, notifications.NEEDS, "fail:x", "Publish failed", notifications.parse(text)[3],
                       emoji="❌", subject="Sigiriya " + "very long subject " * 40)
    assert len(text) >= 5118
    bot.layout.tick(force=True)
    mid, listed, _ = panel_text(bot, fake)
    assert units(telegram_parse(listed)[0]) <= 4096 and "Publish failed" in listed
    assert "very long subject " * 5 not in html.unescape(listed)     # the list caps a subject
    item = notifications.open_items(db)[0]
    note_tap(bot, f"n:{item['id']}", mid)
    seen, parts = [], None
    for _ in range(20):
        _, text, keyboard = panel_text(bot, fake)
        shown, _ = telegram_parse(text)
        assert units(shown) <= 4096
        seen.append(shown)
        parts = parts or int(re.search(r"Part 1 of (\d+)", shown)[1])
        step = [b["callback_data"] for row in keyboard for b in row if b["text"].startswith("Part ")]
        if not step:
            break
        note_tap(bot, step[0], mid)
    assert len(seen) == parts >= 2
    whole = " ".join(seen)
    assert reason in whole and all(f"step {k}:" in whole for k in range(95))   # the whole saved evidence
    assert not wire.refused


def test_the_reason_an_action_was_not_done_comes_first_on_a_long_item(clean_bot, db):
    bot, fake, wire = clean_bot
    from src import notifications
    body = "\n".join(f"line {k} of a long failure report" for k in range(200))
    made = notifications.post(db, notifications.NEEDS, "fail:y", "Run failed", body, emoji="❌",
                              actions=[{"text": "Re-render", "callback_data": "rerender:1"}])
    notifications.note(db, made["id"], "the worker is busy with another run")
    bot.layout.tick(force=True)
    mid, _, _ = panel_text(bot, fake)
    note_tap(bot, f"n:{made['id']}", mid)
    _, text, _ = panel_text(bot, fake)
    shown, _ = telegram_parse(text)
    assert shown.index("Not done: the worker is busy") < shown.index("line 0 of")


def rtap(bot, fake, data, mid):
    """A tap on the review panel's delivered keyboard (its cut and prompt as drawn), through the panel's tap."""
    from tests.test_ui01e_review_panel import rows
    data = next((b["callback_data"] for row in rows(fake, mid) for b in row
                 if b.get("callback_data", "").rpartition(":")[0] == data), data)
    return bot.review.tap({"id": f"q{next(_ids)}", "data": data, "from": {"id": 7, "first_name": "Op"},
                           "message": {"message_id": mid, "chat": {"id": 100}}}, None)


# ------------------------------------------------------------------------------------------------ QF-219
def test_the_summarys_omitted_notes_are_each_in_checks_and_their_count_is_true(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    wire = wired(bot, fake, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "notes")
    # The oracle is the payload and the Summary as drawn, never the code under test (review N3). voice_note is left
    # out: the fixture's voice flag stands in for it.
    keys = ("scene_plan_note", "topic_origin_note", "fact_sheet_note", "hook_signal_note", "payoff_note",
            "picture_lines_note", "music_note", "motion_note", "graphics_note", "footage_note")
    notes = {k: f"{k.replace('_', ' ')}: " + f"detail of the {k} that the operator has to read " * 3 for k in keys}
    payload.update(notes)
    db.update_run("notes", "pending_approval", script_payload=payload)
    mid = deliver(bot, db, root, payload, "notes")
    summary = telegram_parse(fake.messages[mid]["caption"])[0]
    total = int(re.search(r"Notes to check · (\d+)", summary)[1])
    shown = len(re.findall(r"^• ", summary, re.M))
    more = int(re.search(r"…and (\d+) more: Checks lists them all", summary)[1])
    assert more == total - shown and total >= len(notes)  # the count is the notes the Summary left off
    flat = " ".join(summary.split())
    omitted = [n for n in notes.values() if " ".join(n.split()) not in flat]
    assert len(omitted) >= 2
    key = db.run_key("notes")
    rtap(bot, fake, f"rvt:{key}:chk", mid)
    checks = [telegram_parse(fake.messages[mid]["caption"])[0]]
    pages = re.search(r"Checks (\d+)/(\d+)", checks[0])
    for n in range(2, int(pages[2]) + 1 if pages else 1):
        rtap(bot, fake, f"rvi:{key}:{n}", mid)
        checks.append(telegram_parse(fake.messages[mid]["caption"])[0])
    whole = " ".join(" ".join(c.split()) for c in checks)
    for note in omitted:
        assert " ".join(note.split()) in whole           # every note left off the Summary is in Checks
    assert not wire.refused


# ------------------------------------------------------------------------------------------------ QF-175
def test_edit_text_offers_the_whole_caption_and_a_long_caption_round_trips_without_loss(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    wire = wired(bot, fake, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "cap")
    long = ("Under the dome of Gol Gumbaz a whisper crosses 38 metres of air & arrives whole on the far side. "
            "Ordinary text the editor must keep, sentence after sentence, " * 5
            + "With thanks to the Archaeological Survey of India for access. "
            + "Photo: Jane Doe, CC BY 4.0 <https://creativecommons.org/licenses/by/4.0/>")
    assert len(long) > 565
    payload["caption"] = long
    db.update_run("cap", "pending_approval", script_payload=payload)
    mid = deliver(bot, db, root, payload, "cap")
    key = db.run_key("cap")
    rtap(bot, fake, f"rve:{key}", mid)
    keyboard = json.loads(fake.messages[mid]["reply_markup"])["inline_keyboard"]
    copies = [b["copy_text"]["text"] for row in keyboard for b in row if "copy_text" in b]
    assert copies == []                                 # a copy button would hold 256 of its characters
    full = next(b["callback_data"] for row in keyboard for b in row if b.get("text") == "📄 Full caption")
    sent = len(wire.delivered)
    rtap(bot, fake, full.rpartition(":")[0], mid)
    message = [d for m, d in wire.delivered[sent:] if m == "sendMessage"]
    assert len(message) == 1
    from src.review_panel import ReviewEvidence
    current = ReviewEvidence.load(db, "cap", db.get_run("cap")).posted["copy"]["reel.caption"]
    assert len(current) > 565 and "With thanks to the Archaeological Survey" in current and "CC BY 4.0" in current
    pre = re.search(r"<pre>(.*)</pre>", message[0]["text"], re.S)[1]
    assert html.unescape(pre) == current                # the whole value, every character
    from src.telegram_layout import ALERTS_KEY
    kept = json.loads(db.get_setting(ALERTS_KEY))
    shown_id = max(k for k, v in fake.messages.items() if "<pre>" in str(v.get("text", "")))
    assert any(a["id"] == shown_id for a in kept)       # kept from the sweep, and leaves with the prompt
    rtap(bot, fake, full.rpartition(":")[0], mid)               # a replay sends nothing again
    assert len([m for m, _ in wire.delivered[sent:] if m == "sendMessage"]) == 1
    seen = []
    typed(bot, html.unescape(pre), 903, lambda c, a: seen.append((c, a)) or "✅ Caption updated")
    assert seen and seen[0][0] == "edittext" and seen[0][1].split(" ", 1)[1] == current
    from src import control
    got = {}
    handler = control.make_command_handler(db, lambda: None, lambda: "",
                                           run_actions={"edit": lambda run, field, text="", **kw: got.update(
                                               {"run": run, "field": field, "text": text}) or "ok"})
    handler(*seen[0])
    changed = got["field"] if isinstance(got["field"], dict) else {got["field"]: got["text"]}
    assert changed == {"caption": current}              # the ending, thanks and credit all reach edit_copy
    assert not wire.refused



# ------------------------------------------------------------------------------------------------ QF-206
def test_two_edits_of_one_message_at_once_never_show_the_older_last(plain_bot, monkeypatch):
    import threading
    import time as clock
    bot, fake, wire = plain_bot
    mid = bot._api("sendMessage", data={"chat_id": "100", "text": "start"})["message_id"]
    entered, release = threading.Event(), threading.Event()
    post = wire.post

    def slow(url, **kwargs):   # the first edit's request is in flight while the second is asked for
        if url.endswith("/editMessageText") and "Older" in kwargs["data"]["text"]:
            entered.set()
            release.wait(60)
        return post(url, **kwargs)
    monkeypatch.setattr(telegram_bot, "_post", slow)
    older = threading.Thread(target=bot.edit_message_text, args=(mid, "Older"))
    older.start()
    assert entered.wait(60)
    newer = threading.Thread(target=bot.edit_message_text, args=(mid, "Newer"))
    newer.start()
    clock.sleep(0.3)           # without serialization the newer edit lands now, and the older one after it
    release.set()
    older.join(60)
    newer.join(60)
    edits = [telegram_parse(d["text"])[0] for m, d in wire.delivered if m == "editMessageText"]
    assert telegram_parse(fake.messages[mid]["text"])[0] == "Newer" and edits[-1] == "Newer"
    assert bot._content[mid][0] == "Newer"   # a re-post sends what is shown


def test_a_deleted_text_dashboard_is_replaced_once_and_the_next_screen_is_drawn_in_the_new_one(db, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    wire = wired(bot, fake, monkeypatch)
    bot.show_dashboard()
    old = int(db.get_setting("telegram_dashboard_id"))
    fake.deleted.add(old)                                     # the operator deleted it
    from src.telegram_pages import panel
    _, first = panel(db, "<b>Long list</b>\n" + "\n".join(f"entry {k} " + "w" * 70 for k in range(150)), None)
    key = next(b["callback_data"] for row in first for b in row if b["callback_data"].startswith("page:")).split(":")[1]

    def tap(data):
        n = next(_ids)
        wire.inbox.append([{"update_id": n, "callback_query": {
            "id": f"cq{n}", "data": data, "from": {"id": 7, "first_name": "Op"},
            "message": {"message_id": int(db.get_setting("telegram_dashboard_id")), "chat": {"id": 100}}}}])
        bot.poll_once(lambda c, a: "", timeout=0)
        settle(bot)
    tap(f"page:{key}:1")
    new = int(db.get_setting("telegram_dashboard_id"))
    assert new != old and new not in fake.deleted           # replaced once
    assert "Page 2 of" in telegram_parse(fake.messages[new]["text"])[0]
    sent = len(wire.delivered)
    tap(f"page:{key}:2")                                      # the next screen: drawn in the new dashboard
    assert [int(d["message_id"]) for m, d in wire.delivered[sent:] if m == "editMessageText"][-1] == new
    assert "Page 3 of" in telegram_parse(fake.messages[new]["text"])[0]
    assert int(db.get_setting("telegram_dashboard_id")) == new


def settle(bot):
    """Waits for the work a tap handed to the bot's command workers."""
    for name in ("_navigation_pool", "_workers", "_cleanup"):
        pool = getattr(bot, name, None)
        if pool is not None:
            pool.shutdown(wait=True)
            setattr(bot, name, None)


def covers_run(db, tmp_path, monkeypatch, bot):
    root, payload = a_review(db, tmp_path, monkeypatch, "cov")
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    for name in ("a_blueprint", "b_intrigue", "c_minimal"):
        Image.new("RGB", (9, 16), "green").save(root / f"thumbnail_variant_{name}.jpg")
    deliver(bot, db, root, payload, "cov")
    return db.run_key("cov")


def test_choosing_the_cover_already_shown_keeps_lock_and_back(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    wire = wired(bot, fake, monkeypatch)
    key = covers_run(db, tmp_path, monkeypatch, bot)
    keyboard = [[{"text": "👁 A: Blueprint", "callback_data": f"cov:{key}:a"}],
                [{"text": "🔒 Lock A", "callback_data": f"covlock:{key}:a"}],
                [{"text": "🏠", "callback_data": "cdash:"}]]
    mid = fake("sendPhoto", data={"chat_id": "100", "caption": "Cover Studio",
                                  "reply_markup": json.dumps({"inline_keyboard": keyboard})})["message_id"]
    post = wire.post

    def same(url, **kwargs):   # Telegram: the very cover, caption and buttons shown already
        if url.endswith("/editMessageMedia"):
            body = {"ok": False, "description": "Bad Request: message is not modified: specified new message "
                                                "content and reply markup are exactly the same"}
            return SimpleNamespace(ok=False, status_code=400, headers={"content-type": "application/json"},
                                   json=lambda: body)
        return post(url, **kwargs)
    monkeypatch.setattr(telegram_bot, "_post", same)
    from src import control
    handler = control.make_command_handler(db, lambda: None, lambda: "", send_photo=bot.send_photo)
    sent = len(wire.delivered)
    bot._process_update({"update_id": next(_ids), "callback_query": {
        "id": "cq-cov", "data": f"cov:{key}:a", "from": {"id": 7, "first_name": "Op"},
        "message": {"message_id": mid, "chat": {"id": 100}, "photo": [{"file_id": "x"}],
                    "reply_markup": {"inline_keyboard": keyboard}}}}, handler)
    settle(bot)
    labels = [b["text"] for row in json.loads(fake.messages[mid]["reply_markup"])["inline_keyboard"] for b in row]
    assert "🔒 Lock A" in labels and "🏠" in labels
    assert not [m for m, _ in wire.delivered[sent:] if m in ("editMessageCaption", "editMessageText")]


def test_a_refused_covers_screen_ends_working_with_try_again(db, tmp_path, monkeypatch):
    bot, fake = make_bot(db, monkeypatch)
    wire = wired(bot, fake, monkeypatch)
    key = covers_run(db, tmp_path, monkeypatch, bot)
    bot.show_dashboard()
    post = wire.post

    def refuse(url, **kwargs):
        if url.endswith("/editMessageMedia"):
            body = {"ok": False, "description": "Bad Request: wrong type of the web page content"}
            return SimpleNamespace(ok=False, status_code=400, headers={"content-type": "application/json"},
                                   json=lambda: body)
        return post(url, **kwargs)
    monkeypatch.setattr(telegram_bot, "_post", refuse)
    from src import control
    handler = control.make_command_handler(db, lambda: None, lambda: "", send_photo=bot.send_photo)
    review = bot.review.message()
    bot._process_update({"update_id": next(_ids), "callback_query": {
        "id": "cq-ccov", "data": f"ccov:{key}", "from": {"id": 7, "first_name": "Op"},
        "message": {"message_id": review, "chat": {"id": 100}}}}, handler)
    settle(bot)
    dash = int(db.get_setting("telegram_dashboard_id"))
    shown = telegram_parse(fake.messages[dash]["text"])[0]
    assert "Working" not in shown and "Could not open Covers. Try again." in shown
    buttons = [b for row in json.loads(fake.messages[dash]["reply_markup"])["inline_keyboard"] for b in row]
    assert {"text": "Try again", "callback_data": f"ccov:{key}"} in buttons
    assert any(b.get("callback_data") == "cdash:" for b in buttons)



def test_a_deleted_dashboard_of_the_earlier_chat_is_replaced_once_not_left_dead(plain_bot, db):
    """The earlier chat (no clean chat): the first page tap on a deleted dashboard sent nothing, and every later one
    made no request at all (its id was only remembered as missing)."""
    bot, fake, wire = plain_bot
    bot.show_dashboard()
    old = int(db.get_setting("telegram_dashboard_id"))
    fake.deleted.add(old)
    from src.telegram_pages import panel
    _, first = panel(db, "<b>Long list</b>\n" + "\n".join(f"entry {k} " + "w" * 70 for k in range(150)), None)
    key = next(b["callback_data"] for row in first for b in row if b["callback_data"].startswith("page:")).split(":")[1]
    for k in (1, 2):
        n = next(_ids)
        wire.inbox.append([{"update_id": n, "callback_query": {
            "id": f"cq{n}", "data": f"page:{key}:{k}", "from": {"id": 7, "first_name": "Op"},
            "message": {"message_id": int(db.get_setting("telegram_dashboard_id")), "chat": {"id": 100}}}}])
        sent = len(wire.delivered)
        bot.poll_once(lambda c, a: "", timeout=0)
        settle(bot)
        new = int(db.get_setting("telegram_dashboard_id"))
        shown = [d for m, d in wire.delivered[sent:] if m in ("sendMessage", "editMessageText")]
        assert new != old and f"Page {k + 1} of" in telegram_parse(shown[-1]["text"])[0]
        assert [m for m, _ in wire.delivered[sent:] if m == "sendMessage"] == (["sendMessage"] if k == 1 else [])


# ------------------------------------------------------------------------------------------------ review round 2
def test_a_carousel_slide_caption_with_escaped_alt_texts_is_fitted_never_sliced_raw(plain_bot, db, tmp_path):
    """Review F1: the carousel preview sliced its HTML caption at 1,024 raw characters, losing the Facebook alt text
    that Telegram would have shown and able to cut inside an entity."""
    bot, fake, wire = plain_bot
    from src import control
    topic = db.list_all_topics()[0]["id"]
    db.create_run("car", topic)
    stage = tmp_path / "carousel_draw" / "carousel"
    stage.mkdir(parents=True)
    Image.new("RGB", (8, 10), "blue").save(stage / "s1.jpg")
    ig = ('The "Whispering Gallery" of Gol Gumbaz & its dome, seen from the gallery rail: ' * 6).strip()
    fb = ('Facebook copy: the dome\'s "echo" & the gallery, in grid order. ' * 5) + "FB ALT ENDS HERE"
    record = {"run_dir": str(tmp_path), "slides": {"carousel": [{"name": "s1.jpg"}]},
              "alts": {"carousel": [ig], "carousel_fb": [fb]}}
    reply = control.carousel_preview_screen(db, f"{db.run_key('car')}:1", lambda run: record, bot.send_photo)
    assert reply == ""                                     # drawn as a photo
    method, data = wire.delivered[-1]
    caption = data["caption"]
    assert method == "sendPhoto" and len(caption) > 1024 and not wire.refused
    shown, _ = telegram_parse(caption)
    assert units(shown) <= 1024 and shown.endswith("FB ALT ENDS HERE")   # both alt texts, whole


def test_the_copy_button_is_counted_in_utf16_units(db, tmp_path, monkeypatch):
    """Review F3: a caption of 256 code points with emoji is over Telegram's 256 UTF-16 units: no copy button for it
    (the Wire refuses a copy_text over 256 units, as Telegram would), Full caption instead."""
    bot, fake = make_bot(db, monkeypatch)
    wire = wired(bot, fake, monkeypatch)
    root, payload = a_review(db, tmp_path, monkeypatch, "emo")
    from src.review_panel import ReviewEvidence

    def current(caption):   # the Reel caption the edit face offers, as delivered
        payload["caption"] = caption
        db.update_run("emo", "pending_approval", script_payload=payload)
        mid = deliver(bot, db, root, payload, "emo")
        posted = ReviewEvidence.load(db, "emo", db.get_run("emo")).posted
        return mid, (posted.get("copy") or {}).get("reel.caption") or caption
    _, base = current("A short caption.")
    mid, text = current("🦊" * (256 - len(base)) + "A short caption.")
    assert len(text) <= 256 < units(text)                  # fits by code points, not by Telegram's count
    rtap(bot, fake, f"rve:{db.run_key('emo')}", mid)
    keyboard = json.loads(fake.messages[mid]["reply_markup"])["inline_keyboard"]
    assert [b["text"] for row in keyboard for b in row] == ["📄 Full caption", "Cancel"]
    assert not wire.refused and "Edit the post text" in telegram_parse(fake.messages[mid]["caption"])[0]


# ------------------------------------------------------------------------------------------------ review round 3
def test_drain_cancels_a_pending_nudge_and_layout_timers_so_nothing_reaches_telegram_after_it(db, monkeypatch):
    """Round 3: a nudge's deletion timer (NUDGE_SECONDS) and the layout's debounced draw outlived the bot's drain
    (a test's teardown, a shutdown) and reached Telegram after it. drain cancels them; a cancelled timer does
    nothing."""
    import time as clock
    from src.telegram_bot import TelegramApprovalBot
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    monkeypatch.setattr(bot.layout, "start", lambda: None)
    fake = FakeTelegram()
    wire = wired(bot, fake, monkeypatch)
    monkeypatch.setattr(bot, "NUDGE_SECONDS", 0.3)
    assert bot.nudge("Your review is ready")
    from src import notifications as notes
    notes.post(db, notes.INFO, "k", "Info item")
    bot.layout._last_edit = bot.layout.clock()            # within the edit gap: the draw is debounced on a timer
    bot.layout.kick()
    assert bot.layout._later is not None
    sent = len(wire.delivered)
    bot.drain()
    clock.sleep(3.5)                                      # past the nudge's time and the layout's edit gap
    after = [m for m, _ in wire.delivered[sent:]]
    assert "deleteMessage" not in after and "editMessageText" not in after and "sendMessage" not in after
    assert not bot.__dict__.get("_nudge_timers") and not bot.layout._timers


# ------------------------------------------------------------------------- a timer's work in flight at the drain
class _InFlight:
    """The bot's requests made off the main thread (a timer's callback) take SLOW seconds, as on a loaded machine:
    `entered` once one began, `open` those begun and not finished, `made` the timers the layout started."""
    SLOW = 0.6

    def __init__(self, bot, monkeypatch):
        import threading
        self.entered, self.open, self.made = threading.Event(), 0, []
        lock, real, timer = threading.Lock(), bot._api, bot.layout.timer

        def api(method, *args, **kwargs):
            if threading.current_thread() is threading.main_thread():
                return real(method, *args, **kwargs)
            with lock:
                self.open += 1
            self.entered.set()
            try:
                threading.Event().wait(self.SLOW)
                return real(method, *args, **kwargs)
            finally:
                with lock:
                    self.open -= 1

        def started(*args, **kwargs):
            self.made.append(timer(*args, **kwargs))
            return self.made[-1]
        monkeypatch.setattr(bot, "_api", api)
        monkeypatch.setattr(bot.layout, "timer", started)


def _plain_bot(db, monkeypatch):
    from src.telegram_bot import TelegramApprovalBot
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    monkeypatch.setattr(bot.layout, "start", lambda: None)
    wire = wired(bot, FakeTelegram(), monkeypatch)
    return bot, wire


def test_drain_waits_for_a_debounced_draw_already_in_flight_and_stops_the_timer_it_starts(db, monkeypatch):
    """First release (a full run's one error): the layout's debounced draw fired inside its test, was still drawing
    when the test ended, and sent editMessageText once the test's fake Bot API was undone. cancel() does nothing to
    a timer whose callback began, so drain cancelled nothing and returned with the draw in flight. drain now waits
    for it, and cancels the alert timer that draw started meanwhile."""
    from src import notifications as notes
    from src.telegram_layout import EDIT_GAP_SECONDS
    bot, wire = _plain_bot(db, monkeypatch)
    flight = _InFlight(bot, monkeypatch)
    notes.post(db, notes.NEEDS, "k", "Needs item")                     # the draw rings it: an alert timer starts
    bot.layout._last_edit = bot.layout.clock() - EDIT_GAP_SECONDS + 0.05   # inside the edit gap: drawn on a timer
    bot.layout.kick()
    draw = flight.made[0]          # not layout._later: the timer clears that as soon as it fires
    assert flight.entered.wait(30)                # the timer's draw is inside a request
    bot.drain()
    assert not draw.is_alive() and flight.open == 0                    # the draw ended with the drain, not after it
    assert len(flight.made) >= 2 and all(t.finished.is_set() for t in flight.made)   # the alert's timer: cancelled
    assert not bot.layout._timers and bot.layout._later is None
    sent = len(wire.delivered)
    for timer in flight.made:
        timer.join(30)
    assert len(wire.delivered) == sent                                 # and nothing reaches Telegram after the drain


def test_drain_waits_for_a_nudge_deletion_already_in_flight(db, monkeypatch):
    bot, wire = _plain_bot(db, monkeypatch)
    flight = _InFlight(bot, monkeypatch)
    monkeypatch.setattr(bot, "NUDGE_SECONDS", 0.05)
    assert bot.nudge("Your review is ready")
    (timer,) = tuple(bot._nudge_timers)
    assert flight.entered.wait(30)                                     # its deleteMessage is on its way
    bot.drain()
    assert not timer.is_alive() and flight.open == 0 and not bot._nudge_timers
    assert [m for m, _ in wire.delivered].count("deleteMessage") == 1


def test_drain_waits_for_an_alert_deletion_already_in_flight(db, monkeypatch):
    from src import notifications as notes
    bot, wire = _plain_bot(db, monkeypatch)
    flight = _InFlight(bot, monkeypatch)
    monkeypatch.setattr(config, "PUSH_ALERT_SECONDS", 0.05, raising=False)
    notes.post(db, notes.NEEDS, "k", "Needs item")
    bot.layout.tick(force=True)                                        # rings: the alert's deletion timer starts
    (timer,) = flight.made
    assert flight.entered.wait(30)
    bot.drain()
    assert not timer.is_alive() and flight.open == 0 and not bot.layout._timers
    sent = len(wire.delivered)
    timer.join(30)
    assert len(wire.delivered) == sent


def test_the_layouts_stand_in_timers_of_other_tests_are_left_alone_by_the_drain(db, monkeypatch):
    """The UI-01 files give the layout a timer that never starts (no cancel, no thread): the drain passes it by."""
    bot, _wire = _plain_bot(db, monkeypatch)
    bot.layout.timer = lambda *a, **k: type("T", (), {"start": lambda self: None, "daemon": True})()
    bot.layout._last_edit = bot.layout.clock()
    bot.layout.kick()
    assert bot.layout._later is not None
    bot.drain()
    assert not bot.layout._timers and bot.layout._later is None
