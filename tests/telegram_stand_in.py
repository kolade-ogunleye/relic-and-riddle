"""One chat as Telegram keeps it, for the tests and for the pictures under docs/reviews: message numbers, deletions, the
media numbers that outlive their message, and what a test makes it refuse or lose. Nothing here reaches the network.

`Chat.post` stands where the bot's HTTP request goes (telegram_bot._post), so everything between the bot and Telegram
runs as it does in production. `Chat.__call__` stands for TelegramApprovalBot._api itself, for tests of what is above
it."""

import json
from types import SimpleNamespace

BLOCKS = {"paragraph", "heading", "blockquote", "photo", "slideshow", "collage", "details", "buttons"}


class Refused(Exception):
    """Telegram's no: (the HTTP code, its words)."""


class Chat:
    def __init__(self, first=100, owner=100):
        self.next_id, self.owner = first, owner
        self.calls, self.messages, self.deleted, self.uploads, self.files = [], {}, set(), [], {}
        self.says = {}  # method -> what the next requests of it get: (code, words), "lost" (done, but no answer), or
        #                   "down" (not done, no answer); a list is taken one by one, anything else stays

    # ---- the two ways in
    def post(self, url, timeout=30, **k):
        import requests

        method = url.rsplit("/", 1)[1]
        try:
            result, code, body = self._answer(method, k), 200, None
            body = {"ok": True, "result": result}
        except Refused as e:
            code, said = e.args
            body = {"ok": False, "description": said}
            if code == 429:
                body["parameters"] = {"retry_after": int(said.rsplit(" ", 1)[-1])}
        except ConnectionError as e:
            raise requests.ConnectionError(str(e)) from None
        return SimpleNamespace(
            ok=code == 200, status_code=code, headers={"content-type": "application/json"}, json=lambda: body
        )

    def __call__(self, method, timeout=30, **k):
        try:
            return self._answer(method, k, raw=True)  # above the bot's own encoding of long button codes
        except Refused as e:
            raise RuntimeError(f"Telegram {method} failed: HTTP {e.args[0]} {e.args[1]}") from None

    def _answer(self, method, k, raw=False):
        data, files = dict(k.get("data") or k.get("json") or {}), dict(k.get("files") or {})
        self.raw = raw
        self.calls.append((method, data))
        says = self.says.get(method)
        if isinstance(says, list):
            says = says.pop(0) if says else None
        if isinstance(says, tuple):
            raise Refused(*says)
        if says == "down":
            raise ConnectionError("no route")
        numbers = {}
        if files:
            self.uploads.append((method, sorted(files)))
        for name, f in files.items():
            number = f"{'vid' if name == 'video' else 'cov' if name == 'cover' else 'pic'}-{len(self.files) + 1}"
            self.files[number] = f.read() if hasattr(f, "read") else f
            numbers[name] = number
        result = self._do(method, data, numbers)
        if says == "lost":
            raise ConnectionError("the answer was lost")
        return result

    # ---- what each request does
    def _do(self, method, data, numbers):
        if method == "getUpdates":
            return []
        if method == "deleteMessage":
            mid = int(data["message_id"])
            if mid in self.deleted or mid not in self.messages:
                self.deleted.add(mid)
                raise Refused(400, "Bad Request: message to delete not found")
            self._gone(mid)
            return True
        if method == "deleteMessages":
            for mid in json.loads(data["message_ids"]):
                self._gone(int(mid))
            return True
        if method == "sendMediaGroup":
            return [
                self._keep(
                    method,
                    {
                        "photo": numbers.get(m["media"].removeprefix("attach://"), m["media"]),
                        "caption": m.get("caption", ""),
                    },
                )
                for m in json.loads(data["media"])
            ]
        if method.startswith("send") and method != "sendChatAction":
            self._check(method, data)
            return self._keep(method, {**data, **numbers})
        if method.startswith("editMessage"):
            mid = int(data["message_id"])
            if mid in self.deleted or mid not in self.messages:
                raise Refused(400, "Bad Request: message to edit not found")
            self._check(method, data)
            m = self.messages[mid]
            if method == "editMessageMedia":
                media = json.loads(data.pop("media"))
                kind = media["type"]
                m.update({kind: numbers.get(kind) or media["media"], "caption": media.get("caption", "")})
                if media.get("cover"):
                    m["cover"] = numbers.get("cover") or media["cover"]
            elif method == "editMessageText":
                m.pop("rich_message" if "text" in data else "text", None)
            m.pop("reply_markup", None)
            m.update({k: v for k, v in data.items() if k not in ("message_id", "chat_id")})
            return self._result(mid)
        return True

    def _check(self, method, data):
        """Telegram's own limits (Bot API 10.5): a request over them is refused, as there."""
        import html
        import re

        def units(text):
            return len(html.unescape(re.sub(r"<[^>]+>", "", str(text or ""))).encode("utf-16-le")) // 2

        if units(data.get("text")) > 4096 or units(data.get("caption")) > 1024:
            raise Refused(400, "Bad Request: message is too long")
        if data.get("rich_message"):
            chars, blocks, media = _size(json.loads(data["rich_message"])["blocks"])
            if chars > 32768 or blocks > 500 or media > 50:
                raise Refused(400, "Bad Request: rich message is too long")
        markup = None if self.raw else data.get("reply_markup")
        for row in (json.loads(markup) if isinstance(markup, str) else markup or {}).get("inline_keyboard", []):
            for b in row:
                if len(str(b.get("callback_data", "")).encode()) > 64:
                    raise Refused(400, "Bad Request: BUTTON_DATA_INVALID")

    def _gone(self, mid):
        self.deleted.add(mid)
        self.messages.pop(mid, None)

    def _keep(self, method, data):
        self.next_id += 1
        self.messages[self.next_id] = {**data, "kind": method}
        return self._result(self.next_id)

    def _result(self, mid):
        m, out = self.messages[mid], {"message_id": mid, "chat": {"id": self.owner}}
        if m.get("photo"):
            out["photo"] = [{"file_id": f"{m['photo']}-small"}, {"file_id": m["photo"]}]
        if m.get("video"):
            out["video"] = {"file_id": m["video"], **({"cover": [{"file_id": m["cover"]}]} if m.get("cover") else {})}
        return out

    # ---- what a test reads
    def rows(self, mid):
        return json.loads((self.messages.get(mid) or {}).get("reply_markup") or "{}").get("inline_keyboard") or []

    def answers(self):
        return [d.get("text") or "" for m, d in self.calls if m == "answerCallbackQuery"]


def _size(blocks):
    chars = count = media = 0
    for b in blocks:
        assert b["type"] in BLOCKS, b["type"]
        count += 1
        media += b["type"] == "photo"
        chars += sum(len(_words(b[k])) for k in ("text", "summary") if k in b)
        for x in b.get("buttons") or []:
            assert len(x.get("callback_data", "").encode()) <= 64 and len(x["text"]) <= 28, x
            chars += len(x["text"])
        if "blocks" in b:
            inner = _size(b["blocks"])
            chars, count, media = chars + inner[0], count + inner[1], media + inner[2]
    return chars, count, media


def _words(text):
    if isinstance(text, list):
        return "".join(_words(t) for t in text)
    return _words(text.get("text", "")) if isinstance(text, dict) else str(text)


def card_text(payload, run_id="r1", release=None, *_, run_dir=None, refused=(), record=None, **__):
    """The words of a review's card for this script payload (review_card), a line for each block: what tests of a run's
    own notes, checks and posts read. `_publish_copy`: what Approve posts, else the payload's own texts."""
    from src import review_card
    from src.release import blocking_checks
    from src.review_evidence import ReviewEvidence

    posted = payload.get("_publish_copy") or {
        "copy": {
            k: payload[v]
            for k, v in (
                ("reel.title", "title"),
                ("reel.caption", "caption"),
                ("reel.first_comment", "first_comment"),
                ("carousel.instagram", "carousel_caption"),
            )
            if payload.get(v)
        },
        "carousel_own": bool(payload.get("carousel_caption")),
    }
    stop = blocking_checks(release, dry_run=False) if release else []
    r = review_card.Review(
        run_id=run_id,
        key="1",
        name="Its name",
        title=str(payload.get("title") or ""),
        payload=payload,
        evidence=ReviewEvidence(release, posted, stop),
        record=record or {},
        refused=list(refused),
        run_dir=run_dir,
        short="Its name",
        note=str(payload.get("_regeneration_note") or ""),
        cost=str(payload.get("_run_cost_line") or ""),
    )
    return review_card.read(review_card.card(r, review_card.verdict(r, seen=True)))


def when_words(posted):
    """When and where this plan (publishable.schedule) goes out, as the review says it."""
    from src import review_card
    from src.review_evidence import ReviewEvidence

    r = review_card.Review("r1", "1", "Its name", "T", {}, ReviewEvidence(None, posted, []), {}, None)
    return review_card.when_line(r)


def record_review(db, monkeypatch, run_id, payload, coordinator=None):
    """This run's review as the bot records and opens it (what Approve may post is recorded with it); returns all its
    words. `coordinator`: whose posting plan it shows, as PipelineCoordinator wires its bot."""
    from pathlib import Path

    from src import config, telegram_bot

    chat = Chat(owner=555)
    monkeypatch.setattr(telegram_bot, "_post", chat.post)
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    monkeypatch.setattr(telegram_bot, "_video_dimensions", lambda path: {})
    bot = telegram_bot.TelegramApprovalBot(db=db, bot_token="123:offline", chat_id="555", approver_ids={"555"})
    bot.layout.kick = lambda: None
    if coordinator is not None:
        bot.approve_posting = coordinator._approve_posting
    db.update_run(run_id, "pending_approval", script_payload=payload)
    run = db.get_run(run_id)
    master = Path(run["master_video_path"])
    assert bot.send_approval_request(
        master, Path(run.get("thumbnail_cover_path") or master.parent / "thumbnail_cover.jpg"), payload, run_id
    )
    assert bot.review.open(run_id)
    return bot.review.words()
