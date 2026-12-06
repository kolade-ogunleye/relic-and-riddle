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
from tests.test_ui01e_review_panel import FakeTelegram, make_bot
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


@pytest.fixture
def plain_bot(db, monkeypatch):
    """A bot of the earlier chat (no clean chat), its real _api over the wire."""
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False, raising=False)
    from src.telegram_bot import TelegramApprovalBot
    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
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

