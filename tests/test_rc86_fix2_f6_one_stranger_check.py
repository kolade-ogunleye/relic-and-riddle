"""rc86 bot fixes 1, fix round 2, F6: the stranger checks the gate made unreachable are gone.

Fix round 1 (R3) put one gate, `_refuse_stranger`, first in `poll_once` and in `_process_update`: past it a tap is
the operator's and a message is the operator's or Telegram's own service line. The checks behind it could no longer
be met: five "Not authorized." answers, fourteen `_authorized(` calls, `is_auth` and its uses, and a second caller of
`_audit_stranger` (the second review reached none of them with 26 stranger cases). They are deleted, so the gate is
the one place that decides; the guards in `_handle_callback`, `_busy` and `_leave_unanswered` stay (those are entered
directly too). Also the review's optional 2: which panel a tap was on is read inside the guard that keeps the tap."""
import ast
import inspect
import textwrap

import pytest

from src.telegram_bot import TelegramApprovalBot
from tests.test_rc86_a19_authorise_first import _rig, _rows


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    from src import config
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def _past_the_gate(method) -> str:
    source = inspect.getsource(method)
    return source[source.index("_refuse_stranger("):]


@pytest.mark.parametrize("name", ["poll_once", "_process_update"])
def test_nothing_past_the_gate_checks_the_sender_again(name):
    """The acceptance, counted in the source (the tip: 5 "Not authorized.", 14 `_authorized(`, 11 `is_auth`)."""
    rest = _past_the_gate(getattr(TelegramApprovalBot, name))
    assert rest.count("Not authorized.") == 0
    assert rest.count("_authorized(") == 0
    assert rest.count("is_auth") == 0
    assert rest.count("_audit_stranger(") == 0


def test_the_gate_is_the_only_caller_of_the_stranger_audit_and_the_direct_entries_keep_their_guards():
    tree = ast.parse(textwrap.dedent(inspect.getsource(TelegramApprovalBot)))
    calls = {}
    for function in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        for node in ast.walk(function):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                calls.setdefault(node.func.attr, set()).add(function.name)
    assert calls["_audit_stranger"] == {"_refuse_stranger"}           # the tip: and _process_update
    assert {"_handle_callback", "_busy", "_leave_unanswered", "_refuse_stranger", "_audit_tap"} <= calls["_authorized"]
    assert {"poll_once", "_process_update"} <= calls["_refuse_stranger"]


def test_a_tap_is_dispatched_when_the_dashboard_s_record_cannot_be_read(db, monkeypatch, caplog):
    """Fix round 1 (R5) guarded the notice's draw; `_is_dashboard`, its argument, was still read outside the guard:
    a failed read lost the tap (not dispatched, no audit row)."""
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    reviewed = []
    monkeypatch.setattr(bot.review, "tap", lambda cq, handler: reviewed.append(cq["data"]))
    say(text="/issue")
    assert bot._awaiting and bot._awaiting[0] == "issue"

    def unreadable(message_id):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(bot, "_is_dashboard", unreadable)
    rows = len(_rows(db))
    tap("v2.ok:1:0.s.x", mid=4242)                                      # Approve & post, on the review panel
    assert reviewed == ["v2.ok:1:0.s.x"]                                # dispatched 1 of 1 (the tip: 0)
    assert _rows(db)[rows:] == [("callback_query", "v2.ok:1:0.s.x", "allowed")]
    assert bot._awaiting is None                                      # the wait still ended
    assert any("stopped waiting for text" in r.getMessage() and r.levelname == "WARNING" for r in caplog.records)


def test_an_update_that_holds_neither_a_tap_nor_a_message_does_nothing(db, monkeypatch):
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    rows, sent = len(_rows(db)), len(fake.calls)
    bot._process_update({"update_id": 4321}, lambda action, args: handled.append((action, args)))
    assert len(_rows(db)) == rows and len(fake.calls) == sent and handled == [] and answers == []


def test_the_operator_s_taps_and_commands_are_written_and_run_as_before(db, monkeypatch):
    bot, fake, dash, tap, say, answers, handled = _rig(db, monkeypatch)
    rows = len(_rows(db))
    tap(None)                                                         # a button with no data: ignored, nothing run
    tap("   ")
    say(text="/status")
    written = _rows(db)[rows:]
    assert [status for _, _, status in written] == ["ignored", "ignored", "allowed"]
    assert written[-1][:2] == ("command", "/status") and ("status", "") in handled
    assert "Not authorized." not in answers
