"""A stand-in for Telegram and the bot around it, for the pictures and the version tests of rc93. No network, no token.

It keeps the messages of one chat as Telegram would: numbers, deletions, media numbers that outlive their message, and the
answers to taps. `Bench` is the bot of one tree of the code on a copy of a database, with taps that carry the data of the
button on the screen."""
import json
import os
import pathlib
import socket
import sys
import time
from types import SimpleNamespace

OPERATOR = 7


def use(root):
    """The code of this tree; the settings file is not read and the network is closed."""
    root = pathlib.Path(root).resolve()
    sys.path[:0] = [str(root)]
    os.chdir(root)
    os.environ["RELIC_IGNORE_ENV_FILE"] = str(root / ".env")

    def closed(*a, **k):
        raise OSError("the network is closed in this harness")
    socket.socket.connect = socket.create_connection = closed


class Chat:
    def __init__(self, first=100):
        self.next, self.messages, self.files, self.calls, self.answers = first, {}, {}, [], []

    def _number(self, name, stream):
        data = stream.read() if hasattr(stream, "read") else stream
        key = f"{name}-{len(self.files) + 1}"
        self.files[key] = data
        return key

    def post(self, url, timeout=30, **k):
        method = url.rsplit("/", 1)[1]
        data, files = dict(k.get("data") or k.get("json") or {}), k.get("files") or {}
        self.calls.append((method, data))
        numbers = {name: self._number(name, f) for name, f in files.items()}
        code, body = 200, {"ok": True}
        try:
            body["result"] = self._do(method, data, numbers)
        except LookupError as e:
            code, body = 400, {"ok": False, "description": f"Bad Request: {e}"}
        return SimpleNamespace(ok=code == 200, status_code=code, headers={"content-type": "application/json"},
                               json=lambda: body)

    def _do(self, method, data, numbers):
        if method == "getUpdates":
            return []
        if method == "answerCallbackQuery":
            self.answers.append(data.get("text") or "")
            return True
        if method in ("deleteMessage", "deleteMessages"):
            for mid in json.loads(data["message_ids"]) if method.endswith("s") else [int(data["message_id"])]:
                if self.messages.pop(int(mid), None) is None and not method.endswith("s"):
                    raise LookupError("message to delete not found")
            return True
        if method == "sendMediaGroup":
            out = []
            for item in json.loads(data["media"]):
                out.append(self._keep({"photo": numbers[item["media"].removeprefix("attach://")]}))
            return out
        if method.startswith("send") and method != "sendChatAction":
            return self._keep({**data, **{n: v for n, v in numbers.items()}})
        if method.startswith("editMessage"):
            mid = int(data["message_id"])
            if mid not in self.messages:
                raise LookupError("message to edit not found")
            old = self.messages[mid]
            if method == "editMessageText":
                old.pop("rich_message" if "text" in data else "text", None)
            if method == "editMessageMedia":
                media = json.loads(data["media"])
                kind = media["type"]
                old.update({kind: numbers.get(kind) or media["media"], "caption": media.get("caption", ""),
                            **({"cover": media["cover"]} if media.get("cover") else {})})
                data = {k: v for k, v in data.items() if k != "media"}
            old.update(data)
            if "reply_markup" not in data:
                old.pop("reply_markup", None)
            return {"message_id": mid, "chat": {"id": OPERATOR}}
        return True

    def _keep(self, data):
        self.next += 1
        self.messages[self.next] = data
        out = {"message_id": self.next, "chat": {"id": OPERATOR}}
        if data.get("photo"):
            out["photo"] = [{"file_id": data["photo"]}]
        if data.get("video"):
            out["video"] = {"file_id": data["video"], **({"cover": [{"file_id": data["cover"]}]} if data.get("cover") else {})}
        return out

    def rows(self, mid):
        return json.loads(self.messages[mid].get("reply_markup") or "{}").get("inline_keyboard") or []


class Bench:
    """The bot of the code in use(), alone, on this database; `bot_id`: which bot it says it is."""

    def __init__(self, db_file, chat, bot_id, assets=None):
        from src import config, telegram_bot
        config.TELEGRAM_CLEAN_CHAT, config.TIMEZONE = True, "America/Edmonton"
        self.chat, self.taps = chat, 0
        telegram_bot._post = chat.post
        from src.db import PipelineDatabase
        self.db = PipelineDatabase(db_file)
        self.bot = telegram_bot.TelegramApprovalBot(db=self.db, bot_token=f"{bot_id}:made-up", chat_id=str(OPERATOR),
                                                    approver_ids={str(OPERATOR)})
        self.bot._queue_navigation = lambda work: work() or True
        self.bot._delete_soon = lambda mid: self.bot.delete_message(mid) if mid else None
        from src.control import make_command_handler
        self.handler = make_command_handler(self.db, lambda: None, lambda *a, **k: "", **({"assets_dir": assets} if assets
                                                                                         else {}))
        self.bot.command_handler = self.handler

    def update(self, **body):
        self.taps += 1
        self.bot._offset = None
        self.bot._heard_at = time.time()
        return {"update_id": int(time.time() * 10) % 10**9 + self.taps, **body}

    def give(self, update):
        """One update, through the bot's own poll."""
        real, bot = self.chat._do, self.bot
        self.chat._do = lambda m, d, n: [update] if m == "getUpdates" else real(m, d, n)
        try:
            bot.poll_once(self.handler, timeout=0, review_wait=True)
        finally:
            self.chat._do = real
        deadline = time.time() + 20
        while bot.jobs.active and time.time() < deadline:
            time.sleep(.05)

    def tap(self, data, mid):
        self.give(self.update(callback_query={"id": f"t{self.taps}-{time.time()}", "data": data,
                                              "from": {"id": OPERATOR, "first_name": "Op"},
                                              "message": {"message_id": mid, "chat": {"id": OPERATOR}}}))
        return self.chat.answers[-1] if self.chat.answers else ""

    def button(self, words):
        """(message, data) of the newest button whose label holds these words."""
        for mid in sorted(self.chat.messages, reverse=True):
            for row in self.chat.rows(mid):
                for b in row:
                    if words in b["text"]:
                        return mid, b.get("callback_data")
        raise LookupError(words)

    def press(self, words):
        mid, data = self.button(words)
        return self.tap(data, mid)

    def type(self, text):
        self.chat.next += 1
        mid = self.chat.next
        self.chat.messages[mid] = {"mine": True, "text": text}
        self.give(self.update(message={"message_id": mid, "date": int(time.time()), "text": text,
                                       "from": {"id": OPERATOR, "first_name": "Op"}, "chat": {"id": OPERATOR}}))
