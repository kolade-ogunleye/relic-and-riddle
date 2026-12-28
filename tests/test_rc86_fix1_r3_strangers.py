"""rc86 bot fixes 1, fix round 1, R3: anyone but the operator is refused before anything else reads their update.

The review's cases, through the bot's own poll loop: 43 taps, 3 taps while every slot is busy, 3 taps from the
backlog after an outage and 34 messages and other updates. On the reviewed tip a stranger's `/issue` sent as a reply
with a quote naming two runs made the bot write to the operator's chat and an `alerts` row (that branch ran before the
audit and the authorisation check); unusable button data, the backlog and the busy path were answered in their own
words with no audit row (busy also wrote `notifications-rev`); a command naming another bot and a message older than
the stale limit left no row.

The acceptance, asserted per case: the answers are a subset of {"Not authorized."} (a tap gets it, a message gets
nothing), 0 Bot API calls, 0 rows outside audit_log / telegram_transport / the chat's layout-newest-id, and 1 audit
row, denied. One case is the operator's own (an edited message, a kind of update the bot does not ask Telegram for):
it is acted on for no one, and its one row says ignored, never denied."""
import time

import pytest

from tests.test_ui01d_operator_messages_leave import make_bot

STRANGER, OPERATOR, CHAT = 999, 7, 100
DENIED = "Not authorized."


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    from src import config
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


class Rig:
    def __init__(self, db, monkeypatch):
        self.db = db
        self.bot, self.fake, self.dash = make_bot(db, monkeypatch)
        self.updates, self.answers, self.handled, self.asked = [], [], [], []
        self.ids = iter(range(5000, 9000))
        wire = self.bot._api

        def api(method, **kw):
            if method == "getUpdates":
                return list(self.updates)
            if method == "getMe":   # a Bot API call too: a stranger's "/x@y" made the bot ask for its own name
                self.asked.append(method)
                return {"id": 123, "is_bot": True, "username": "this_bot"}
            return wire(method, **kw)
        monkeypatch.setattr(self.bot, "_api", api)
        monkeypatch.setattr(self.bot, "_dispatch_tap", lambda cq, settled, work: work() and False)
        monkeypatch.setattr(self.bot, "_answer_callback", lambda qid, text="", **kw: self.answers.append(text))
        # the poll's own timestamp (telegram_last_poll, once a minute whoever sends) is no part of what is measured
        monkeypatch.setattr(self.bot, "_offline_gap", lambda: False)
        # nor is the number a starting bot gives Approve (rc92), whoever's tap its first poll brings
        self.bot._heard_at = time.time()

    def handler(self, action, args):
        self.handled.append((action, args))
        return f"<b>{action}</b>"

    def send(self, update):
        self.updates[:] = [{"update_id": next(self.ids), **update}]
        self.bot.poll_once(self.handler, review_wait=True)
        self.bot.drain()
        self.updates.clear()

    def tap(self, data, sender=STRANGER, chat=CHAT):
        self.send({"callback_query": {"id": "q", "from": {"id": sender, "username": "someone"}, "data": data,
                                      "message": {"message_id": self.dash, "chat": {"id": chat},
                                                  "date": int(time.time()), "text": "x"}}})

    def audit(self):
        return [(r["action"], r["payload"], r["status"]) for r in reversed(self.db.list_audit_logs(limit=500))]

    def state(self):
        with self.db._conn() as conn:
            settings = dict(conn.execute("SELECT key, value FROM settings").fetchall())
            tables = {name: conn.execute(f"SELECT COUNT(*) FROM [{name}]").fetchone()[0] for (name,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()}
        return settings, tables

    def observe(self, act):
        """What one update did: (answers, audit rows added, settings keys changed, tables changed, Bot API calls,
        commands handled)."""
        (s0, t0), a0, c0, r0, h0, g0 = self.state(), len(self.answers), len(self.fake.calls), len(self.audit()), \
            len(self.handled), len(self.asked)
        self.bot.__dict__.pop("_stranger_rows", None)   # each case alone: the flood limit has its own test (A19)
        act()
        s1, t1 = self.state()
        return {"answers": self.answers[a0:], "audit": self.audit()[r0:],
                "settings": sorted(k for k in set(s0) | set(s1) if s0.get(k) != s1.get(k)),
                "tables": sorted(k for k in t1 if t0.get(k) != t1[k]),
                "api": [m for m, _ in self.fake.calls[c0:]] + self.asked[g0:], "handled": self.handled[h0:]}


def _wrong(seen, answers, status="denied"):
    """Why a case misses the acceptance; empty when it meets it."""
    out = []
    if seen["answers"] != answers:
        out.append(f"answers {seen['answers']}")
    if len(seen["audit"]) != 1 or seen["audit"][0][2] != status:
        out.append(f"audit rows {seen['audit']}")
    if [k for k in seen["settings"] if not k.startswith("layout-newest-id:")]:
        out.append(f"settings written {seen['settings']}")
    if set(seen["tables"]) - {"audit_log", "telegram_transport", "settings"}:
        out.append(f"tables written {seen['tables']}")
    if seen["api"]:
        out.append(f"Bot API calls {seen['api']}")
    if seen["handled"]:
        out.append(f"handled {seen['handled']}")
    return out


# The reviewer's 43: every family of button, three with data nothing can use (a reference whose record is gone, a
# number longer than any id, a digit that is not 0-9)
TAPS = ["cdash:", "cq:", "render:1", "approve:1", "regen:1", "reject:1", "cancel:1", "v2.ok:1:0.s.x", "rvg:1", "rvr:1",
        "n:1", "n:1:x", "np:1", "nall:", "pstop:1", "pstopok:1", "cprog:", "jobcancel:1", "jobs:", "cov:46:a",
        "covlock:46:a", "pause:", "resume:", "postnow:1", "promote:1", "newversion:1", "rerender:1", "requeue:1",
        "imgok:1", "keep:1:2", "drop:1:2", "fetchimages:1", "uadd:x", "tadd:x", "impok:1", "done:", "ref:deadbeef",
        "cq:99999999999999999999999", "cposts:٣", "upd:", "qbump:1", "produce:3", "rsn:1:hook"]


def test_a_strangers_tap_of_every_kind_gets_only_not_authorized_and_one_denied_row(db, monkeypatch):
    assert len(TAPS) == 43
    rig = Rig(db, monkeypatch)
    wrong = {}
    for data in TAPS:
        seen = rig.observe(lambda d=data: rig.tap(d))
        if (bad := _wrong(seen, [DENIED])) or seen["audit"][0][:2] != ("callback_query", data):
            wrong[data] = bad or seen["audit"]
    assert wrong == {}


def test_a_strangers_tap_while_every_slot_is_busy(db, monkeypatch):
    rig = Rig(db, monkeypatch)
    monkeypatch.setattr(rig.bot, "_slot_free", lambda *a: False)
    wrong = {d: bad for d in ["cq:", "render:1", "cdash:"]
             if (bad := _wrong(rig.observe(lambda d=d: rig.tap(d)), [DENIED]))}
    assert wrong == {}                                    # the tip: "The bot is busy...", 0 rows, notifications-rev


def test_a_strangers_tap_from_the_backlog_after_an_outage(db, monkeypatch):
    rig = Rig(db, monkeypatch)
    monkeypatch.setattr(rig.bot, "_offline_gap", lambda: True)
    wrong = {d: bad for d in ["render:1", "produce:3", "postnow:1"]
             if (bad := _wrong(rig.observe(lambda d=d: rig.tap(d)), [DENIED]))}
    assert wrong == {}                                    # the tip: "This tap came in with the backlog...", 0 rows


def _messages(rig):
    """The reviewer's 34 messages and other updates: name -> (update, the audit row's kind and status)."""
    now = int(time.time())

    def msg(sender, chat, **content):
        n = next(rig.ids)
        return {"message": {"message_id": n, "chat": {"id": chat, "type": "group" if chat == CHAT else "private"},
                            "from": {"id": sender, "username": "someone"}, "date": now, **content}}
    two_runs = {"text": "/issue broken", "quote": {"text": "Run #5 · y"},
                "reply_to_message": {"message_id": 5, "caption": "🎬 Review 1 of 1\nRun #9 · x"}}
    command, message = ("command", "denied"), ("message", "denied")
    return {
        "stranger, operator's chat: text": (msg(STRANGER, CHAT, text="hello"), message),
        "stranger, operator's chat: /pause": (msg(STRANGER, CHAT, text="/pause"), command),
        "stranger, operator's chat: /start": (msg(STRANGER, CHAT, text="/start"), command),
        "stranger, operator's chat: /clear all": (msg(STRANGER, CHAT, text="/clear all"), command),
        "stranger, operator's chat: /jobs": (msg(STRANGER, CHAT, text="/jobs"), command),
        "stranger, operator's chat: /dashboard": (msg(STRANGER, CHAT, text="/dashboard"), command),
        "stranger, operator's chat: /run": (msg(STRANGER, CHAT, text="/run"), command),
        "stranger, operator's chat: /photos 1 upload": (msg(STRANGER, CHAT, text="/photos 1 upload"), command),
        "stranger, operator's chat: /issue x": (msg(STRANGER, CHAT, text="/issue the bot is broken"), command),
        "stranger, operator's chat: reply to the bot": (msg(STRANGER, CHAT, text="why", reply_to_message={
            "message_id": rig.dash, "text": "x [run 1] Why reject?"}), message),
        "stranger, operator's chat: reply to a reason card": (msg(STRANGER, CHAT, text="because", reply_to_message={
            "message_id": 5, "text": "📝 [run 1] Why regenerate?"}), message),
        "stranger, operator's chat: forwarded": (msg(STRANGER, CHAT, text="/pause", forward_origin={"type": "user"}),
                                                 command),
        "stranger, operator's chat: photo, caption /issue": (msg(STRANGER, CHAT, photo=[{"file_id": "p"}],
                                                                 caption="/issue x"), message),
        "stranger, operator's chat: video with a caption": (msg(STRANGER, CHAT, video={
            "file_id": "v", "mime_type": "video/mp4"}, caption="1 footage"), message),
        "stranger, operator's chat: document": (msg(STRANGER, CHAT, document={"file_id": "d", "file_name": "a.jpg"}),
                                                message),
        "stranger, own chat: /issue, a quote and a reply naming two runs": (msg(STRANGER, STRANGER, **two_runs),
                                                                             command),
        "stranger, operator's chat: /issue, a quote and a reply naming two runs": (msg(STRANGER, CHAT, **two_runs),
                                                                                   command),
        "stranger, operator's chat: /pause@this_bot": (msg(STRANGER, CHAT, text="/pause@this_bot"), command),
        "stranger, operator's chat: /pause@other_bot": (msg(STRANGER, CHAT, text="/pause@other_bot"), command),
        "stranger, own chat: /pause@other_bot": (msg(STRANGER, STRANGER, text="/pause@other_bot"), command),
        "stranger, own chat: a stale /pause": ({"message": {
            "message_id": 1, "chat": {"id": STRANGER}, "from": {"id": STRANGER}, "date": now - 86400,
            "text": "/pause"}}, command),
        "stranger, own chat: a stale text": ({"message": {
            "message_id": 1, "chat": {"id": STRANGER}, "from": {"id": STRANGER}, "date": now - 86400,
            "text": "hello"}}, message),
        "operator's id, another chat: /pause": (msg(OPERATOR, 555, text="/pause"), command),
        "operator's id, another chat: text": (msg(OPERATOR, 555, text="hello"), message),
        "operator's id, another chat: photo, caption /issue": (msg(OPERATOR, 555, photo=[{"file_id": "p"}],
                                                                   caption="/issue x"), message),
        "no sender, operator's chat: text": ({"message": {"message_id": next(rig.ids), "chat": {"id": CHAT},
                                                          "date": now, "text": "hello"}}, message),
        "no sender, operator's chat: /pause": ({"message": {"message_id": next(rig.ids), "chat": {"id": CHAT},
                                                            "date": now, "text": "/pause"}}, command),
        "an edited message from a stranger": ({"edited_message": {
            "message_id": 3, "chat": {"id": CHAT}, "from": {"id": STRANGER}, "date": now, "text": "/pause"}}, message),
        # the operator's own, and no kind of update the bot asks for: not acted on, and never written as denied
        "an edited /pause from the operator": ({"edited_message": {
            "message_id": 3, "chat": {"id": CHAT}, "from": {"id": OPERATOR}, "date": now, "text": "/pause"}},
            ("message", "ignored")),
        "a channel post": ({"channel_post": {"message_id": 3, "chat": {"id": -100123, "type": "channel"}, "date": now,
                                             "text": "/pause"}}, message),
        "an inline query": ({"inline_query": {"id": "1", "from": {"id": STRANGER}, "query": "pause", "offset": ""}},
                            message),
        "a change of chat member": ({"my_chat_member": {"chat": {"id": STRANGER}, "from": {"id": STRANGER},
                                                        "date": now}}, message),
        "a tap with no message (inline)": ({"callback_query": {
            "id": "q", "from": {"id": STRANGER}, "inline_message_id": "x", "data": "pause:"}},
            ("callback_query", "denied")),
        "a tap with the operator's id on a message in another chat": ({"callback_query": {
            "id": "q", "from": {"id": OPERATOR}, "message": {"message_id": 9, "chat": {"id": 555}, "date": now},
            "data": "pause:"}}, ("callback_query", "denied")),
    }


def test_a_strangers_message_or_other_update_of_every_kind(db, monkeypatch):
    from src.control import is_paused
    rig = Rig(db, monkeypatch)
    cases = _messages(rig)
    assert len(cases) == 34
    wrong, statuses = {}, []
    for name, (update, (kind, status)) in cases.items():
        seen = rig.observe(lambda u=update: rig.send(u))
        answers = [DENIED] if "callback_query" in update else []          # a message is never answered
        if (bad := _wrong(seen, answers, status)) or seen["audit"][0][0] != kind:
            wrong[name] = bad or seen["audit"]
        statuses += [row[2] for row in seen["audit"]]
        assert not is_paused(db), name
    assert wrong == {}
    assert statuses.count("denied") == 33 and statuses.count("ignored") == 1   # one row each; the operator's: ignored
    assert rig.asked == []                                 # nobody's "/x@other_bot" made the bot ask for its name
    with db._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'operator_job:%'").fetchone()[0] == 0


def test_a_row_never_carries_a_strangers_words_and_names_a_kept_button(db, monkeypatch):
    """What the rows say: a message's kind, never its text; a command as typed (as before); a button by what it
    stood for when its reference is still kept, and as it came when it is not."""
    from src.telegram_state import encode
    rig = Rig(db, monkeypatch)
    rig.send({"message": {"message_id": 1, "chat": {"id": CHAT}, "from": {"id": STRANGER}, "date": int(time.time()),
                          "text": "hello there"}})
    long = "v2.ok:" + "x" * 80
    ref = encode(db, long)
    assert ref.startswith("ref:")
    rig.tap(ref)
    rig.tap("ref:deadbeef")
    assert rig.audit() == [("message", "text", "denied"), ("callback_query", long, "denied"),
                           ("callback_query", "ref:deadbeef", "denied")]


def test_the_issue_reply_branch_is_never_reached_by_a_stranger_whoever_calls(db, monkeypatch):
    """The branch that ran before the authorisation check (an `/issue <text>` sent as a reply with a quote naming
    another run), entered directly as a queued update is: nothing is said in the operator's chat."""
    rig = Rig(db, monkeypatch)
    said = []
    monkeypatch.setattr(rig.bot, "notify", lambda *a, **k: said.append((a, k)))
    update = {"update_id": 1, "message": {
        "message_id": 77, "chat": {"id": CHAT}, "from": {"id": STRANGER}, "date": int(time.time()),
        "text": "/issue broken", "quote": {"text": "Run #5 · y"},
        "reply_to_message": {"message_id": 5, "caption": "🎬 Review 1 of 1\nRun #9 · x"}}}
    seen = rig.observe(lambda: rig.bot._process_update(update, rig.handler))
    assert said == [] and _wrong(seen, []) == []           # the tip: 1 message sent, 1 alerts row, 0 audit rows
    assert seen["audit"] == [("command", "/issue broken", "denied")]


def test_the_operator_is_still_answered_in_those_branches(db, monkeypatch):
    """The controls: the same updates from the operator keep their own answers (nothing is refused for them)."""
    from src.telegram_bot import OFFLINE_TAP, OLD_BUTTON
    rig = Rig(db, monkeypatch)
    rig.tap("ref:deadbeef", sender=OPERATOR)
    rig.tap("cq:99999999999999999999999", sender=OPERATOR)
    assert rig.answers == [OLD_BUTTON, OLD_BUTTON]
    monkeypatch.setattr(rig.bot, "_offline_gap", lambda: True)
    rig.tap("qrender:1", sender=OPERATOR)
    assert rig.answers[-1] == OFFLINE_TAP
    monkeypatch.setattr(rig.bot, "_offline_gap", lambda: False)
    monkeypatch.setattr(rig.bot, "_slot_free", lambda *a: False)
    rig.tap("cstat:", sender=OPERATOR)
    assert rig.answers[-1] == rig.bot.BUSY_TAP
    monkeypatch.setattr(rig.bot, "_slot_free", lambda *a: True)
    rig.send({"message": {"message_id": 9, "chat": {"id": CHAT}, "from": {"id": OPERATOR}, "date": int(time.time()),
                          "text": "/pause"}})
    assert rig.handled[-1] == ("pause", "") and rig.audit()[-1] == ("command", "/pause", "allowed")
