"""rc92, steps 2 and 3 of the bot remodel: what the bot says by itself, how loud, and where a typed word is answered.

The table is src/message_table.py. The first two tests read the source: a message the code sends whose key is not in the
table fails, and so does a row nobody sends."""
import ast
import importlib
import json
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from src import config, message_table, notifications as notes, today
from src.bot_identity import DEVELOPMENT_BOT_ID, PRODUCTION_BOT_ID
from src.db import PipelineDatabase
from src.telegram_bot import TelegramApprovalBot

ROOT = Path(__file__).resolve().parent.parent
LIVE, TEST = f"{PRODUCTION_BOT_ID}:fixture", f"{DEVELOPMENT_BOT_ID}:fixture"

# ------------------------------------------------------------------ the source against the table
SENDERS = {"notify", "_alert", "say", "_notice", "_say", "_post_notice"}
# Calls that carry another sender's message on, whose key is their caller's (checked there), and those that answer a tap
# or a command on the spot: not messages the bot starts by itself
CARRIERS = {("src/telegram_bot.py", "notify"), ("src/telegram_bot.py", "_post_notice"), ("main.py", "_alert"),
            ("main.py", "_notice"), ("src/fb_text_post.py", "_say"), ("src/notifications.py", "say"),
            ("src/notice_conditions.py", "sync"), ("src/notice_conditions.py", "resolve_events"),
            ("src/review_panel.py", "_drop_undo"), ("src/worker_deadline.py", "missed_slot_notice"),
            ("src/telegram_bot.py", "_upload_reply")}
# Only sent with the clean chat off (the earlier chat): no item, so no kind
EARLIER_CHAT = {("src/telegram_bot.py", "finalize"), ("src/telegram_bot.py", "timeout_notice"),
                ("src/telegram_bot.py", "wait_for_decision"), ("src/telegram_bot.py", "_send_or_update"),
                ("main.py", "_report_interrupted"), ("main.py", "monitor_worker"), ("main.py", "proposal_notice")}


def _starts(node, module) -> set[str]:
    """The key a call gives: its fixed start(s), read from the source ("fail:" of f"fail:{run_id}")."""
    if isinstance(node, ast.Constant):
        return {node.value} if isinstance(node.value, str) else set()
    if isinstance(node, ast.JoinedStr):
        first = node.values[0]
        if isinstance(first, ast.Constant):
            return {first.value}
        rest = "".join(v.value for v in node.values if isinstance(v, ast.Constant))
        if ast.unparse(first.value) == "key":   # TelegramApprovalBot._review_undelivered's own two
            return {"undelivered:", "redraw-refused:"}
        lane = ast.unparse(first.value) == "lane.item"
        return {f"fbtext{rest}", f"fbphoto{rest}"} if lane else {"?" + ast.unparse(node)}
    if isinstance(node, ast.IfExp):
        return _starts(node.body, module) | _starts(node.orelse, module)
    if isinstance(node, ast.BinOp):
        return _starts(node.left, module)
    if isinstance(node, (ast.Name, ast.Attribute)):
        try:
            first, *rest = ast.unparse(node).split(".")   # `notes` is imported inside many a function
            value = notes if first in ("notes", "notifications") else getattr(module, first)
            for part in rest:
                value = getattr(value, part)
            return {value} if isinstance(value, str) else {"?" + ast.unparse(node)}
        except AttributeError:
            return {"?" + ast.unparse(node)}
    if isinstance(node, ast.Call) and ast.unparse(node.func) == "item_key":
        return {"fbtext:", "fbphoto:"}
    return {"?" + ast.unparse(node)}


def sent_keys() -> dict[str, list[str]]:
    """{key start: where it is sent}, and "" for a message with none, from every sender call of the source."""
    found: dict[str, list[str]] = {}
    for path in [ROOT / "main.py", *sorted((ROOT / "src").glob("*.py"))]:
        name = path.relative_to(ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        if not re.search(r"notif|_alert|_notice", text) or name == "src/graphics.py":
            continue
        module = importlib.import_module(name[:-3].replace("/", "."))
        tree = ast.parse(text)
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):   # a condition of notice_conditions: {"key": PREFIX + ..., "section": ...}
                keys = {k.value: v for k, v in zip(node.keys, node.values, strict=True) if isinstance(k, ast.Constant)}
                if name == "src/notice_conditions.py" and "section" in keys and "key" in keys:
                    for start in _starts(keys["key"], module) if not isinstance(keys["key"], ast.BinOp) else {
                            "cond:" + "".join(ast.literal_eval(p) if isinstance(p, ast.Constant) else
                                              notes.UNCONFIRMED_PREFIX if "UNCONFIRMED" in ast.unparse(p) else
                                              "booking-unknown:" if "UNKNOWN_BOOKING" in ast.unparse(p) else ""
                                              for p in _parts(keys["key"])[1:])}:
                        found.setdefault(start, []).append(f"{name}:{node.lineno}")
                continue
            if not isinstance(node, ast.Call):
                continue
            called = ast.unparse(node.func).split(".")
            given = {k.arg: k.value for k in node.keywords if k.arg}
            posts = called[-1] == "post" and called[0] in ("notes", "notifications")
            if not (posts or called[-1] in SENDERS):
                continue
            where, up = "", parents.get(node)
            while up is not None and not isinstance(up, ast.FunctionDef):
                up = parents.get(up)
            where = up.name if up is not None else ""
            if (name, where) in CARRIERS | EARLIER_CHAT and not (where == "notify" and name == "main.py"):
                continue
            if called[-1] == "say" and called[0] not in ("notifications", "notes") and not (
                    called == ["say"] and name == "src/cadence.py"):   # it imports notifications' own
                continue   # the review panel's own line
            group = given.get("group")
            if isinstance(group, ast.Constant) and group.value == "studio":
                continue   # a screen a command drew
            if name == "src/telegram_bot.py" and not posts and "key" not in given and (
                    "record_alert" in given or where in ("show_upload",)):
                continue   # the answer to a tap or a typed word
            key = node.args[2] if posts else given.get("key")
            starts = _starts(key, module) if key is not None else {""}
            for start in starts:
                found.setdefault(start, []).append(f"{name}:{node.lineno} in {where}")
    return found


def _parts(node) -> list:
    return _parts(node.left) + _parts(node.right) if isinstance(node, ast.BinOp) else [node]


def test_every_message_the_code_sends_is_in_the_table():
    sent = sent_keys()
    assert len(sent) > 60, sent   # the reader still finds the senders
    unread = {k: v for k, v in sent.items() if k.startswith("?")}
    # two senders build the key from what a record says; each value is a row of its own
    assert set(unread) <= {"?item"}, unread
    # "short" of f"short{'-' + what if … else ''}:{run}" is the start of rows
    missing = {k: v for k, v in sent.items() if k not in unread and message_table.find(k or None) is None
               and not (k and any(row.key.startswith(k) for row in message_table.TABLE))}
    assert not missing, ("Put each in src/message_table.py (how loud, which page shows it), or give the message a key "
                         f"that is there: {missing}")


def test_every_row_is_sent_by_somebody():
    sent = set(sent_keys())
    built = {"short-", "credits-page:"}   # short-<what>:<run> and the credits page's own item
    unused = [k.key for k in message_table.TABLE if not k.held and k.key not in built and k.key not in sent
              and not any(message_table.find(s) is k for s in sent if s)]
    assert not unused, f"Rows of src/message_table.py nobody sends: {unused}"


def test_a_message_that_does_not_ring_is_on_a_page():
    for kind in message_table.TABLE:
        if kind.where in (message_table.WAITS, message_table.NOTED):
            assert kind.page, f"{kind.key}: which page shows it?"
        if kind.where == message_table.RINGS:
            assert 1 <= kind.rule <= 12, kind
        if kind.where == message_table.WAITS:
            assert 13 <= kind.rule <= 19, kind
    keys = [k.key for k in message_table.TABLE]
    assert len(keys) == len(set(keys))


def test_nothing_else_sends_a_message_of_its_own():
    """Every request that puts a message in the chat, in whichever process, is one of message_table.CARDS."""
    senders = {}
    for path in [ROOT / "main.py", *sorted((ROOT / "src").glob("*.py"))]:
        text = path.read_text(encoding="utf-8")
        if "_api(" not in text and "_call(" not in text:
            continue
        for function in [n for n in ast.walk(ast.parse(text)) if isinstance(n, ast.FunctionDef)]:
            for node in ast.walk(function):
                if isinstance(node, ast.Call) and node.args and ast.unparse(node.func).endswith(("._api", "._call")):
                    method = ast.unparse(node.args[0])
                    if ("send" in method and "sendChatAction" not in method) or method == "method":
                        senders.setdefault(function.name, []).append(f"{path.name}:{node.lineno}")
    inner = {"send"}   # a function inside one of them
    found = set(senders) - inner
    assert found <= set(message_table.CARDS), {k: v for k, v in senders.items() if k not in message_table.CARDS}
    unused = set(message_table.CARDS) - found - {"_show_dashboard_locked"}   # that one sends through notify
    assert not unused, unused


def test_the_workers_own_progress_card_is_silent_and_says_which_bot(db, monkeypatch):
    """The run worker is a process of its own with a bot of its own: its card carries the first line, never rings, and
    how the run ended is a message of the table."""
    from src.control import RUNS_DRY_KEY
    db.set_setting(RUNS_DRY_KEY, "false")
    worker, telegram = _bot(db, monkeypatch, LIVE)
    monkeypatch.setattr(worker, "start_progress_ticker", lambda run_id: None)
    _run(db, "r1", "producing")
    mid = worker.send_progress_card("r1", "Gol Gumbaz")
    card = next(d for m, d in telegram.sent if m == "sendMessage")
    assert card["text"].startswith("🔴 <b>LIVE BOT</b> · posts for real\n\n") and card["disable_notification"] == "true"
    db.update_run("r1", "failed", error="no answer")
    worker.finish_progress_card(mid, "Gol Gumbaz", "r1", success=False, error="no answer")
    assert notes.open_item(db, "fail:r1")["pushed_at"] and message_table.find("fail:r1").where == message_table.RINGS


def test_the_other_lanes_have_their_places():
    held = {k.key: k.held for k in message_table.TABLE if k.held}
    assert held == {}   # nothing is reserved for a part that is not here


# ------------------------------------------------------------------ how loud
@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    bank = tmp_path / "bank.json"
    bank.write_text(json.dumps({"topics": [{"id": t, "title": "The Gol Gumbaz: A Dome", "hook": "h", "location": {
        "name": "Vijayapura", "country": "India"}} for t in ("gate", "t1", "t2")]}), encoding="utf-8")
    return PipelineDatabase(tmp_path / "messages.db", topic_bank_file=bank)


def _rows(db):
    with db._conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM notifications ORDER BY id")]


def test_the_table_decides_not_the_sender(db):
    assert notes.post(db, notes.INFO, "backups", "A backup is late")["push"]                  # rings, whatever it asked
    assert not notes.post(db, notes.NEEDS, "daily-skipped", "No video today")["push"]         # waits
    assert not notes.post(db, notes.NEEDS, "paused-skip", "Paused")["push"]                   # only noted
    panel = {i["dedupe_key"]: i["section"] for i in notes.open_items(db)}
    assert panel == {"backups": notes.NEEDS, "daily-skipped": notes.INFO}
    assert {r["dedupe_key"] for r in notes.recent(db)} == {"backups", "daily-skipped", "paused-skip"}


def test_a_kind_the_table_does_not_know_is_never_silenced(db, caplog):
    assert notes.post(db, notes.NEEDS, "something-new:1", "New")["push"]
    assert "message_table" in caplog.text


def test_a_silent_message_stays_90_days_in_what_happened(db):
    now = time.time()
    notes.post(db, notes.NEEDS, "settings-check", "Settings compared", now=now - 89 * 86400)
    assert [r["title"] for r in notes.recent(db)] == ["Settings compared"]
    notes.post(db, notes.INFO, "digest-ready", "Report", now=now + 2 * 86400)
    assert [r["dedupe_key"] for r in _rows(db)] == ["digest-ready"]   # past its 90 days


def test_the_same_silent_words_are_one_line(db):
    now = time.time()
    for k in range(3):
        notes.post(db, notes.INFO, "paused-skip", "Paused", "Nothing is made.", now=now + k)
    notes.post(db, notes.INFO, "paused-skip", "Paused", "Something else.", now=now + 9)
    assert [(r["count"], r["body"]) for r in _rows(db)] == [(3, "Nothing is made."), (1, "Something else.")]
    assert not notes.open_items(db)


def test_one_matter_rings_once_and_again_only_when_it_changes(db):
    t = 1_800_000_000.0
    actions = [{"text": "Status", "callback_data": "cstat:"}]
    first = notes.post(db, notes.NEEDS, "backups", "A backup is late", matter="snapshot", actions=actions, now=t)
    later = notes.post(db, notes.NEEDS, "backups", "A backup is late", "36 h", matter="snapshot", actions=actions,
                       now=t + 8 * 3600)
    more = notes.post(db, notes.NEEDS, "backups", "A backup is late", matter="snapshot, drill", actions=actions,
                      now=t + 9 * 3600)
    assert (first["push"], later["push"], more["push"]) == (True, False, True)
    assert first["id"] == later["id"] == more["id"]


def test_the_same_run_told_twice_rings_once(db):
    """Its progress card and then its own notice write one message (fail:<run>): the words change, not what to do."""
    actions = [{"text": "Re-render", "callback_data": "rerender:1"}]
    assert notes.post(db, notes.NEEDS, "fail:r1", "Run failed", "x", actions=actions, replace=True)["push"]
    notes.clear_pushes(db, [1])
    again = notes.post(db, notes.NEEDS, "fail:r1", "Held: no licensed voice", "y", actions=actions, replace=True)
    assert not again["push"]
    assert not notes.pending_pushes(db)


def test_a_day_without_a_video_rings_each_day(db, monkeypatch):
    import main
    from src.telegram_layout import Layout
    monkeypatch.setattr(Layout, "kick", lambda self: None)
    bot = TelegramApprovalBot(db=db, bot_token="", chat_id="", approver_ids=set())
    rang = []
    real = notes.post
    monkeypatch.setattr(notes, "post", lambda *a, **k: (lambda r: (rang.append(r["push"]), r)[1])(real(*a, **k)))
    start = datetime(2026, 12, 24, 15, 0, tzinfo=UTC).timestamp()
    for hours in (0, 7, 24):
        monkeypatch.setattr(time, "time", lambda h=hours: start + h * 3600)
        main.say_queue_empty(bot, {"detail": "every topic has been published"})
    assert rang == [True, False, True]


def test_what_an_earlier_release_left_open_takes_its_new_place(db):
    for key, section in (("photos-skipped", notes.NEEDS), ("shipped-changed", notes.NEEDS), ("backups", notes.NEEDS)):
        notes.post(db, section, key, key)
    with db._conn() as conn:   # as rc91 wrote them
        conn.execute("UPDATE notifications SET section = 'needs', push_pending = 1, matter = NULL, state = 'open', "
                     "closed_at = NULL")
    assert notes.apply_table(db) == 2
    opened = {i["dedupe_key"]: i["section"] for i in notes.open_items(db)}
    assert opened == {"photos-skipped": "info", "backups": "needs"}
    assert {r["dedupe_key"] for r in notes.recent(db)} == {"photos-skipped", "shipped-changed", "backups"}
    assert notes.apply_table(db) == 0
    # an item from before kinds had a matter does not ring for it alone
    assert not notes.post(db, notes.NEEDS, "backups", "A backup is late", matter="snapshot")["push"]


# ------------------------------------------------------------------ LIVE or TEST
class _Telegram:
    """Answers every request as Telegram does, and keeps what was sent."""

    def __init__(self):
        self.sent = []

    def __call__(self, url, timeout=30, **kwargs):
        data = kwargs.get("data") or {}
        self.sent.append((url.rsplit("/", 1)[1], data))
        n = len(self.sent)
        return SimpleNamespace(ok=True, status_code=200, headers={"content-type": "application/json"},
                               json=lambda: {"ok": True, "result": {"message_id": n}})


def _bot(db, monkeypatch, token):
    telegram = _Telegram()
    monkeypatch.setattr("src.telegram_bot._post", telegram)
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", token)
    return TelegramApprovalBot(db=db, bot_token=token, chat_id="7", approver_ids={"7"}), telegram


@pytest.mark.parametrize(("token", "dry", "line"), [
    (LIVE, "false", "🔴 <b>LIVE BOT</b> · posts for real"), (TEST, "true", "🧪 <b>TEST BOT</b> · runs aren't posted"),
    (LIVE, "true", "🔴 <b>LIVE BOT</b> · runs aren't posted"), (TEST, "false", "🧪 <b>TEST BOT</b> · posts for real")])
def test_every_card_starts_with_which_bot_it_is(db, monkeypatch, token, dry, line):
    db.set_setting("runs_dry", dry)
    from src.control import RUNS_DRY_KEY
    db.set_setting(RUNS_DRY_KEY, dry)
    bot, telegram = _bot(db, monkeypatch, token)
    bot._api("sendMessage", data={"chat_id": "7", "text": "📋 <b>Queue</b>\n\n1 topic", "parse_mode": "HTML"})
    bot._api("editMessageText", data={"chat_id": "7", "message_id": 1, "text": "📊 <b>S</b>", "parse_mode": "HTML"})
    bot._api("sendPhoto", data={"chat_id": "7", "caption": "🖼 <b>Set</b>", "parse_mode": "HTML"})
    bot._api("sendVideo", data={"chat_id": "7"})
    bot._api("editMessageCaption", data={"chat_id": "7", "message_id": 1, "caption": "🎬 Review", "parse_mode": "HTML"})
    bot._api("editMessageMedia", data={"chat_id": "7", "message_id": 1, "media": json.dumps(
        {"type": "video", "media": "x", "caption": "🎬 Review", "parse_mode": "HTML"})})
    for method, data in telegram.sent:
        shown = json.loads(data["media"]) if method == "editMessageMedia" else data
        text = shown.get("text", shown.get("caption"))
        assert text.startswith(line), (method, text)
        assert text.count("BOT</b>") == 1
    assert telegram.sent[0][1]["text"] == f"{line}\n\n📋 <b>Queue</b>\n\n1 topic"


def test_a_bot_of_neither_identity_claims_none(db, monkeypatch):
    bot, telegram = _bot(db, monkeypatch, "123:abc")
    bot._api("sendMessage", data={"chat_id": "7", "text": "📋 <b>Queue</b>", "parse_mode": "HTML"})
    assert telegram.sent[0][1]["text"] == "📋 <b>Queue</b>"
    from src.control import dashboard_text_and_buttons
    assert "IDENTITY UNVERIFIED" in dashboard_text_and_buttons(db)[0].splitlines()[0]


def test_the_first_line_never_pushes_a_text_past_telegrams_limit(db, monkeypatch):
    bot, telegram = _bot(db, monkeypatch, LIVE)
    bot._api("editMessageCaption", data={"chat_id": "7", "message_id": 1, "caption": "<b>a</b> " + "é" * 1020,
                                         "parse_mode": "HTML"})
    bot._api("sendMessage", data={"chat_id": "7", "text": "x" * 4000, "parse_mode": "HTML"})
    assert notes.tg_len(telegram.sent[0][1]["caption"]) <= 1024
    assert notes.tg_len(telegram.sent[1][1]["text"]) <= 4096 and telegram.sent[1][1]["text"].count("x") > 3990
    from src.bot_identity import first_line
    from src.review_panel import CAPTION_LIMIT
    longest = max(notes.tg_len(first_line(t, p)) for t in (LIVE, TEST) for p in (True, False))
    assert CAPTION_LIMIT + longest + 2 <= 1024   # a review's page is never cut for it


def test_a_plain_text_over_the_limit_goes_in_two(db, monkeypatch):
    """Review L4: 4,096 characters of plain text became 4,128 with the first line, and Telegram refused them."""
    bot, telegram = _bot(db, monkeypatch, LIVE)
    words = " ".join(f"word{i:04d}" for i in range(455))      # 4,094 characters
    bot._api("sendMessage", data={"chat_id": "7", "text": words, "reply_markup": "{}"})
    (_, first), (_, second) = telegram.sent
    assert all(notes.tg_len(d["text"]) <= 4096 for d in (first, second))
    assert "reply_markup" not in first and second["reply_markup"] == "{}"
    said = " ".join(d["text"].split("\n\n", 1)[1] for d in (first, second))
    assert said == words
    telegram.sent.clear()
    bot._api("editMessageText", data={"chat_id": "7", "message_id": 1, "text": "é" * 4096})
    ((_, edited),) = telegram.sent
    assert notes.tg_len(edited["text"]) == 4096 and edited["text"].endswith("…")


def test_a_card_that_comes_back_is_read_without_its_first_line(db, monkeypatch):
    bot, _ = _bot(db, monkeypatch, LIVE)
    update = {"callback_query": {"message": {"caption": "🔴 LIVE BOT · posts for real\n\n🎬 Review 1 of 1\nRun #2"}},
              "message": {"reply_to_message": {"text": "🧪 TEST BOT · runs aren't posted\n\n📝 Why reject? [run 4]"},
                          "text": "🔴 LIVE BOT · my own words\nstay"}}
    bot._without_first_lines(update)
    assert update["callback_query"]["message"]["caption"].startswith("🎬 Review 1 of 1")
    assert update["message"]["reply_to_message"]["text"].startswith("📝 Why reject?")
    assert update["message"]["text"].startswith("🔴")


def test_the_pinned_card_leads_with_the_bot_and_the_count(db):
    notes.set_checks(db, True)
    text, _ = notes.render(db, tag="🔴 LIVE")
    assert text.startswith("🔴 LIVE · <b>nothing needs you</b>\n\n")
    notes.post(db, notes.NEEDS, "backups", "A backup is late", "36 h.", emoji="🗄")
    text, _ = notes.render(db, tag="🔴 LIVE")
    assert text.splitlines()[0] == "🔴 LIVE · <b>1 needs you</b>"
    assert text.splitlines()[2].startswith("🗄 <b>A backup is late</b>")
    assert "🔔" not in text
    notes.post(db, notes.INFO, "daily-skipped", "No video today", "Another run was still going.", emoji="⚠️")
    text, rows = notes.render(db, tag="🧪 TEST")
    assert "ℹ️ 1 info" in text
    notes.close_key(db, "backups")
    text, rows = notes.render(db, tag="🧪 TEST")   # nothing else on the card: what can wait stands there by name
    assert "<b>Can wait</b>\n⚠️ No video today" in text
    assert any(b["callback_data"] == "np:i1" for row in rows for b in row)


def test_a_ring_says_which_bot_rings(db, monkeypatch):
    bot, telegram = _bot(db, monkeypatch, LIVE)
    notes.post(db, notes.NEEDS, "backups", "A backup is late")
    bot.layout.push(time.time())
    assert telegram.sent[-1][1]["text"] == "🔴 LIVE · 🔔 A backup is late"


# ------------------------------------------------------------------ today's video, and "all in order"
def _run(db, run_id, status, topic="gate", made=None):
    db.create_run(run_id, topic, content_format="reel")
    db.update_run(run_id, status)
    if made is not None:
        with db._conn() as conn:
            conn.execute("UPDATE runs SET created_at = ? WHERE run_id = ?",
                         (datetime.fromtimestamp(made, UTC).isoformat(), run_id))


NOON = datetime(2026, 12, 24, 19, 0, tzinfo=UTC).timestamp()   # 13:00 in Alberta


@pytest.fixture
def scheduled(db, monkeypatch):
    monkeypatch.setattr(config, "TIMEZONE", "America/Edmonton")
    db.set_setting(today.SCHEDULE_KEY, json.dumps({"time": "09:00", "timezone": "America/Edmonton"}))
    return db


@pytest.mark.parametrize(("status", "said"), [
    ("pending_approval", "✅ Today: Gol Gumbaz was made and waits for you"),
    ("published", "✅ Today: Gol Gumbaz went out"),
    ("producing", "⏳ Today: Gol Gumbaz is being made"),
    ("failed", "⛔ <b>No video today.</b> Gol Gumbaz stopped before it was finished."),
    ("cancelled", "⛔ <b>No video today.</b> Gol Gumbaz was cancelled.")])
def test_today_says_the_days_video_or_why_there_is_none(scheduled, status, said):
    _run(scheduled, "r1", status, made=NOON - 3600)
    assert today.line(scheduled, NOON) == said
    assert bool(today.not_in_order(scheduled, NOON)) == ("No video" in said)


def test_today_reads_the_reason_from_jobs(scheduled, monkeypatch):
    from src.operator_jobs import record_not_started
    assert today.line(scheduled, NOON) == "⛔ <b>No video today.</b> It was due at 09:00 ABT and did not start."
    assert today.line(scheduled, NOON - 5 * 3600) == "🗓 Today's video starts at 09:00 ABT"
    with scheduled._conn() as conn:
        conn.execute("SELECT 1")
    record_not_started(scheduled, "Render Nazca Lines", "its photo set is not ready")   # a named one is not the day's
    record_not_started(scheduled, "Daily run", "skipped: another run was still in progress when it was due.")
    now = time.time()
    scheduled.set_setting(today.SCHEDULE_KEY, json.dumps({"time": "00:00", "timezone": "America/Edmonton"}))
    assert today.video(scheduled, now).why in ("Another run was still in progress when it was due.",)


def test_yesterdays_video_is_not_todays(scheduled):
    _run(scheduled, "r1", "published", made=NOON - 86400)
    assert not today.video(scheduled, NOON).ok


def test_a_bot_with_no_daily_run_misses_none(db):
    assert today.video(db, NOON).ok and not today.not_in_order(db, NOON)


def test_nothing_says_all_in_order_while_paused_or_without_a_video(scheduled, monkeypatch):
    from src import control
    notes.set_checks(scheduled, True)
    monkeypatch.setattr(control, "quota_lines", lambda q: [])
    monkeypatch.setattr(time, "time", lambda: NOON)
    for paused in ("true", "false"):
        scheduled.set_setting(control.PAUSED_KEY, paused)
        status = control.status_text(scheduled, "Fri 09:00")
        home = control.dashboard_text_and_buttons(scheduled)[0]
        pin = notes.render(scheduled, NOON)[0]
        for text in (status, home, pin):
            assert "All in order" not in text and "All clear" not in text
            assert ("aused" if paused == "true" else "No video today") in text
        assert status.splitlines()[1] == "<b>1 thing needs a look</b>"   # it stands first
    _run(scheduled, "r1", "published", made=NOON - 60)
    status = control.status_text(scheduled, "Fri 09:00").splitlines()
    assert status[1:3] == ["✅ All in order", "✅ Today: Gol Gumbaz went out"]
    assert "All clear" in notes.render(scheduled, NOON)[0]


def test_status_puts_what_is_wrong_first(scheduled, monkeypatch):
    from src import control
    monkeypatch.setattr(control, "quota_lines", lambda q: [])
    notes.post(scheduled, notes.NEEDS, "graph-dates", "The Facebook sign-in ends soon", emoji="⛔")
    notes.post(scheduled, notes.NEEDS, "cond:reviews", "Review ready", emoji="🎬")   # a decision, not a fault
    lines = control.status_text(scheduled, "Fri 09:00").split("\n\n")[0]
    assert "⛔ <b>The Facebook sign-in ends soon</b>" in lines and "Review ready" not in lines


# ------------------------------------------------------------------ the bot was off
@pytest.fixture
def layout(scheduled, monkeypatch):
    bot, telegram = _bot(scheduled, monkeypatch, LIVE)
    monkeypatch.setattr("src.layout_repost.managed_stop", lambda since, now: None)
    from src.telegram_layout import Layout
    monkeypatch.setattr(Layout, "kick", lambda self: None)
    return bot.layout


def _back(layout, off, on):
    layout.clock = lambda: on
    layout.repost.back(off)
    return {i["dedupe_key"]: i for i in notes.open_items(layout.db)}


def test_off_over_the_daily_run_rings_no_video_today(layout, monkeypatch):
    nine = NOON - 4 * 3600
    monkeypatch.setattr(time, "time", lambda: nine + 80 * 60)
    items = _back(layout, nine - 600, nine + 80 * 60)
    assert items["no-video"]["section"] == notes.NEEDS and items["no-video"]["push_pending"]
    assert items["no-video"]["title"] == "No video today"
    assert "The bot was off from 08:50 ABT to 10:20 ABT" in items["no-video"]["body"]
    assert items["service-state"]["section"] == notes.INFO   # the reason is said once
    assert "The bot was off from 08:50 ABT to 10:20 ABT" in today.line(layout.db, nine + 80 * 60)


def test_off_without_missing_anything_does_not_ring(layout):
    items = _back(layout, NOON - 3600, NOON)
    assert set(items) == {"service-state"} and items["service-state"]["section"] == notes.INFO


def test_off_while_paused_or_with_a_run_begun_since_misses_nothing(layout):
    from src.control import PAUSED_KEY
    nine = NOON - 4 * 3600
    layout.db.set_setting(PAUSED_KEY, "true")
    assert "no-video" not in _back(layout, nine - 600, nine + 1800)
    layout.db.set_setting(PAUSED_KEY, "false")
    _run(layout.db, "r1", "producing", made=nine + 5)
    assert "no-video" not in _back(layout, nine - 600, nine + 1800)


@pytest.mark.parametrize("before", [5, 25 * 60, 70 * 60])
def test_power_lost_after_the_start_and_before_the_run_is_on_record_rings(layout, before):
    """Review B1: the daily run had begun to get ready; nothing of it was on record, so nothing was said."""
    nine = NOON - 4 * 3600
    items = _back(layout, nine + before, nine + before + 30)     # also when the bot was back within a minute
    assert items["no-video"]["push_pending"] and "while the video was being prepared" in items["no-video"]["body"]
    notes.close_key(layout.db, "no-video", notes.DISMISSED)
    with layout.db._conn() as conn:   # Jobs writes the real time; the bot's clock here is a made-up day's
        (key, value), = conn.execute("SELECT key, value FROM settings WHERE key LIKE 'operator_job:%'").fetchall()
    listed = datetime.fromtimestamp(nine + before + 30, UTC).isoformat()
    layout.db.set_setting(key, json.dumps({**json.loads(value), "updated_at": listed}))
    assert "no-video" not in _back(layout, nine + before + 60, nine + before + 1200)   # on record now: said once


def test_a_start_that_was_refused_is_not_said_again(layout, monkeypatch):
    from src.operator_jobs import record_not_started
    nine = time.time() - 1800
    at = datetime.fromtimestamp(nine, UTC).strftime("%H:%M")
    layout.db.set_setting(today.SCHEDULE_KEY, json.dumps({"time": at, "timezone": "UTC"}))
    record_not_started(layout.db, "Run", "no topic is ready")
    assert "no-video" not in _back(layout, nine + 600, nine + 1500)


@pytest.mark.parametrize("status", ["pending_approval", "scheduled", "failed"])
def test_a_video_made_earlier_that_day_is_the_days_video(layout, status):
    """Review M3: made at 06:00 and waiting for the review, while "No video today" rang."""
    nine = NOON - 4 * 3600
    _run(layout.db, "r1", status, made=nine - 3 * 3600)
    assert ("no-video" in _back(layout, nine - 600, nine + 1800)) == (status == "failed")


def test_a_lost_start_rings_also_beside_an_unanswered_outage(layout):
    nine = NOON - 4 * 3600
    notes.post(layout.db, notes.NEEDS, notes.SERVICE_KEY, "Back online", "Check Posting.")
    from src.layout_repost import STOPPED_KEY
    layout.db.set_setting(STOPPED_KEY, json.dumps({"at": nine - 600, "planned": True}))
    assert "no-video" in _back(layout, None, nine + 1800)


def test_a_bot_that_cannot_know_asks_for_a_look_as_before(layout):
    layout.db.set_setting(today.SCHEDULE_KEY, "")
    items = _back(layout, NOON - 3600, NOON)
    assert items["service-state"]["section"] == notes.NEEDS and items["service-state"]["push_pending"]


# ------------------------------------------------------------------ taps, reviews, agents
@pytest.mark.parametrize(("taps", "rings", "noted"), [
    (["cancelpost"], True, False), (["cstat", "np"], False, True), (["cposts", "movepost"], True, True),
    (["n"], True, False), (["ytshort"], True, False)])
def test_a_lost_tap_rings_only_when_it_was_an_act(db, monkeypatch, taps, rings, noted):
    bot, _ = _bot(db, monkeypatch, LIVE)
    monkeypatch.setattr("src.telegram_state.interrupted", lambda *a: list(taps))
    monkeypatch.setattr("src.telegram_layout.Layout.kick", lambda self: None)
    bot._say_interrupted_taps()
    assert bool(notes.pending_pushes(db)) == rings
    assert ("taps-opened" in {r["dedupe_key"] for r in _rows(db)}) == noted


def test_each_review_rings_once(db):
    from src import notice_conditions as nc

    def rings():   # the reviews' own; the empty queue says something too
        return len([i for i in notes.pending_pushes(db) if i["dedupe_key"] == "cond:reviews"])
    for k in (1, 2):
        _run(db, f"r{k}", "pending_approval", topic=f"t{k}")
    db.record_approval("r1", "tr1".replace("tr", "t"))
    nc.sync(db)
    assert rings() == 1
    notes.clear_pushes(db, [i["id"] for i in notes.open_items(db)])
    nc.sync(db)
    assert not rings()
    # the first is decided and another arrives in the same moment: the count is the same, the review is not
    db.update_approval_decision("r1", "approved", "test")
    db.record_approval("r2", "tr2".replace("tr", "t"))
    nc.sync(db)
    assert rings() == 1


def test_an_agents_taps_are_counted_apart(db, monkeypatch):
    from src import control
    from src.telegram_commands import normalise_command
    handle = control.make_command_handler(db, lambda: None, lambda *a, **k: "")
    db.record_audit_event(user_id="7", username="sam", payload="cstat:")
    reply = handle(*normalise_command("activity", "agent on 30"))
    assert "agent's session until" in reply[0]
    db.record_audit_event(user_id="7", username="sam", payload="cposts:")
    assert "🤖 An agent tests here until" in control.dashboard_text_and_buttons(db)[0]
    assert "🤖 agent" in handle("audit", "")
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 31 * 60)   # its end was never sent: it ends by itself
    db.record_audit_event(user_id="7", username="sam", payload="cimages:")
    monkeypatch.setattr(time, "time", lambda: now)
    handle("audit", "agent off")
    db.record_audit_event(user_id="7", username="sam", payload="cideas:")
    assert [r["username"] for r in reversed(db.list_audit_logs())] == ["sam", "agent", "sam", "sam"]


def test_the_three_warnings_the_first_plan_missed_ring(db, monkeypatch):
    from src import graph_watch, music, provider_watch
    monkeypatch.setattr("src.telegram_layout.Layout.kick", lambda self: None)
    bot, _ = _bot(db, monkeypatch, LIVE)
    day = datetime(2026, 12, 24, tzinfo=UTC).date()

    def ends(days):
        return lambda today=None: [{"group": "token", "item": "Facebook token (login)", "what": "expires",
                                    "when": day + timedelta(days=days), "days": days, "stage": 14 if days > 3 else 3,
                                    "unknown": ""}]
    rang = []

    def ring():
        waiting = notes.pending_pushes(db)
        rang.append([i["dedupe_key"] for i in waiting])
        notes.clear_pushes(db, [i["id"] for i in waiting])
    monkeypatch.setattr(graph_watch, "findings", ends(14))
    graph_watch.notify_due(db, bot)
    ring()
    monkeypatch.setattr(graph_watch, "findings", ends(3))   # the same item, another matter: it rings again
    graph_watch.notify_due(db, bot)
    ring()
    monkeypatch.setattr(provider_watch, "model_findings", lambda http: [
        {"setting": "GEMINI_API_KEY", "model": "gemini-x", "state": "missing", "code": "404"}])
    provider_watch.notify_models(db, bot)
    ring()
    monkeypatch.setattr(config, "unknown_monetised_platforms", lambda: ["insta"])
    music.monetised_setting_notice(bot)
    ring()
    assert rang == [["graph-dates"], ["graph-dates"], ["gemini-models"], ["monetised-platforms"]]


def test_a_review_card_telegram_refuses_to_redraw_says_what_to_do(db, monkeypatch):
    monkeypatch.setattr("src.telegram_layout.Layout.kick", lambda self: None)
    bot, _ = _bot(db, monkeypatch, LIVE)
    _run(db, "r1", "pending_approval")
    bot._review_undelivered("r1", "Telegram refuses to redraw the review card.", key="redraw-refused")
    [item] = notes.pending_pushes(db)
    assert item["title"] == "Your review card is out of date" and "Tap Resend for review" in item["body"]
    assert [a["text"] for a in item["actions"]] == ["Resend for review"]


def test_meta_rules_ring_only_when_they_ask_you_to_act(db, monkeypatch):
    import main
    monkeypatch.setattr("src.telegram_layout.Layout.kick", lambda self: None)
    bot, _ = _bot(db, monkeypatch, LIVE)

    def change(act):
        return SimpleNamespace(action_needed=act, area="Reels", date="2026-12-20", summary="New rule", impact="Some",
                               action="Label it", source_url="https://example.org")
    main.say_policy_watch(db, bot, lambda: [change(False)])
    assert not notes.open_items(db) and notes.recent(db)
    main.say_policy_watch(db, bot, lambda: [change(True), change(False)])
    assert [i["dedupe_key"] for i in notes.pending_pushes(db)] == ["policy:action"]

    def broken():
        raise RuntimeError("no answer")
    main.say_policy_watch(db, bot, broken)
    assert "policy:failed" not in {i["dedupe_key"] for i in notes.open_items(db)}
    main.say_policy_watch(db, bot, broken)
    failed = notes.open_item(db, "policy:failed")
    assert failed and failed["section"] == notes.INFO


def test_what_happened_lists_every_line_and_opens_it_whole(db):
    from src import control
    now = time.time()
    for k in range(23):
        notes.post(db, notes.INFO, "settings-check", f"Settings {k}", f"The whole text of {k}.", now=now - k * 60)
    text, rows = control.notices_screen(db)
    assert "🗒️ <b>What happened</b>" in text and "page 1 of 3" in text and "Settings 0" in text
    assert len(text) < 4096
    opened = next(b for row in rows for b in row if b["text"] == "1")
    whole, buttons = control.notices_screen(db, opened["callback_data"].partition(":")[2])
    assert "The whole text of 0." in whole
    assert not any("Restore" in b["text"] for row in buttons for b in row)   # it was never on the card
    assert "Settings 22" in control.notices_screen(db, "p3")[0]


def test_the_new_words_are_short():
    """A title at most 40 characters: the pinned card shows it whole (the messages marked for step 2)."""
    import main
    source = (Path(main.__file__)).read_text(encoding="utf-8")
    heads = re.findall(r'(?:notifications\.say\(bot\.notify|_notice\((?:self|owner)|bot\.notify)'
                       r'\(?,?\s*f?"[^<"]*<b>([^<{]+)</b>', source)
    assert len(heads) > 25
    long = [h for h in heads if len(h) > notes.TITLE_LIMIT and "keeps its own copy" not in h
            and "worker process ended" not in h]   # the earlier chat's
    assert not long, long
