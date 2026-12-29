"""The command list as the operator decided it on 2026-12-28: a menu whose words are true, Help that names every form
that works and nothing else, the retired commands, numbers that open what they name, and reports that can be closed."""
import ast
import inspect
import json
import re
import time
from pathlib import Path

import pytest

from src import config, improve
from src import control as c
from src import telegram_commands as tc
from src import telegram_ui as ui
from tests.test_tg_g4_fix import SyncPool
from tests.test_ui01d_operator_messages_leave import make_bot, message

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ISSUES_DIR", tmp_path / "issues")
    monkeypatch.setattr(improve, "PATCHES_FILE", tmp_path / "prompt_patches.json")
    monkeypatch.setattr("src.free_llm.ready", lambda: False)


def _handler(db, **kw):
    return c.make_command_handler(db, lambda: None, lambda: "started", **kw)


def _rig(db, monkeypatch):
    """The bot with a chat of its own: say(text, ...) sends a message; the page shown; what the handler was asked."""
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    bot, fake, dash = make_bot(db, monkeypatch)
    monkeypatch.setattr(bot, "_background", lambda: SyncPool())
    monkeypatch.setattr(bot, "_pages", lambda: SyncPool())
    asked, mids = [], iter(range(5000, 6000))

    def handler(command, args):
        asked.append((command, args))
        return "✅ Done"
    return (bot, lambda text, **more: bot._process_update(message(next(mids), text=text, **more), handler),
            lambda: fake.messages[bot._current_panel(dash)]["text"], asked)


def _said(reply):
    return reply[0] if isinstance(reply, tuple) else str(reply or "")


# ------------------------------------------------------------------ the menu and Help
def test_the_menu_has_23_commands_and_each_description_fits():
    shown = tc.menu()
    assert len(shown) == 23 and all(len(m["description"]) <= 60 and "·" not in m["description"] for m in shown)
    assert len({m["command"] for m in shown}) == 23
    for group in tc.GROUPS.values():
        for _, description in group:
            assert len(description.split(" · ")[0]) <= 60


def test_what_is_only_typed_is_public_and_not_in_the_menu():
    typed = {name for name, _ in tc.GROUPS[tc.TYPED_ONLY]}
    assert typed == {"progress", "activity", "music", "footage", "figures", "storage", "autopilot"}
    assert not typed & {m["command"] for m in tc.menu()} and typed <= tc.public()
    assert "These are not in the menu" in tc.help_text(tc.TYPED_ONLY)
    assert not set(tc.RETIRED) & tc.public()


@pytest.mark.parametrize(("typed", "group"), [
    ("topics", "Topics"), ("results", "Results and money"), ("trouble", "Trouble"), ("typed", "Typed only"),
    ("pictures", "Everyday"), ("diagnostics", "Trouble"), ("Pictures and media", "Everyday")])
def test_help_opens_the_group_a_word_names(db, typed, group):
    text, _ = _handler(db)("chelp", typed)
    assert text.startswith(f"❓ <b>Help</b> · {group}")


def _forms():
    """Every form Help shows as text to copy: (command, arguments)."""
    text = tc.help_text()
    return [(f.partition(" ")[0], f.partition(" ")[2]) for f in re.findall(r"<code>/([^<]+)</code>", text)]


def _names(function) -> set[str]:
    """The names a function compares its `command` with."""
    found = set()
    for node in ast.walk(ast.parse(inspect.getsource(function).lstrip())):
        if isinstance(node, ast.Compare) and ast.unparse(node.left) == "command":
            for side in node.comparators:
                found |= {n.value for n in ast.walk(side) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    return found


def _handled() -> set[str]:
    bot = (ROOT / "src/telegram_bot.py").read_text(encoding="utf-8")
    return _names(c.make_command_handler) | set(re.findall(r"command == '([a-z]+)'", bot)) | {
        "upload"}   # taken before the commands: the picture upload's own start (_process_asked)


def test_every_form_in_help_reaches_a_handler():
    known = _handled()
    for command, args in [*_forms(), *((n, "") for g in tc.GROUPS.values() for n, _ in g)]:
        name, rest = tc.normalise_command(command, args)
        assert name in known or name in {"v2.storage", "v2.self", "v2.week", "v2.feed"}, (command, args, name)
        first = (args.split() or [""])[0]
        words = tc.WORDS.get(command, ())
        if args and command not in ("add", "help"):   # a word that nobody reads would be a form that does nothing
            taken = "N" in words if first.isdecimal() else first in words
            assert taken, (command, args)
        if args and command in ("queue", "posts", "footage", "ideas", "reviews") and args not in ("all",) and not (
                command == "reviews" and first.isdecimal()):
            assert name != command, f"/{command} {args} would only open the plain page ({rest})"


def test_every_word_a_command_takes_is_in_help_or_named_as_silent():
    text = re.sub(r"<[^>]+>", "", tc.help_text())
    lines = text.splitlines()
    for command, words in tc.WORDS.items():
        at = next(i for i, line in enumerate(lines) if line.startswith(f"/{command} — "))
        block = " ".join([lines[at], *(line for line in lines[at + 1:at + 12] if line.startswith("    "))])
        for word in words:
            form = r"\d" if word == "N" else rf"(\d+ )?{word}\b|\b{word} N"
            named = re.search(rf"/{command} {form}", block)
            assert bool(named) != ((command, word) in tc.SILENT) or word in (
                "add", "drop", "compare", "check"), (command, word)
            assert named or (command, word) in tc.SILENT, f"/{command} {word} works and stands nowhere"
    assert all(tc.SILENT.values()) and len(tc.SILENT) <= 17
    for name in tc.ALIASES:   # the pages' other names stand in one line of Typed only
        assert name == "start" or f"/{name}" in text, name


def test_no_word_is_read_beside_the_tables():
    """A new form added to normalise_command as a bare word would be in no list: every word comes from a table."""
    tree = ast.parse(inspect.getsource(tc.normalise_command))
    loose = [ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.Compare) and ast.unparse(n.left) == "first"
             and any(isinstance(s, (ast.Tuple, ast.Set)) for s in n.comparators)]
    assert loose == []
    read = {**{w: "x" for w in c.ANALYTICS_WORDS}}
    assert {"ig", "fb", "yt", "ytlong", "carousels"} <= set(read)


def test_a_claude_limit_is_never_text_to_copy(monkeypatch):
    shown = {f"{command} {args}" for command, args in _forms() if command == "claude"}
    assert not [f for f in shown if re.search(r"cap|day|brake", f)]
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "production")
    assert [args for command, args in _forms() if command == "claude"] == ["off", "openai"]   # rc104: OpenAI's page


# ------------------------------------------------------------------ the retired commands
@pytest.mark.parametrize("typed", sorted(tc.RETIRED))
def test_a_retired_command_says_in_one_line_where_it_went(db, monkeypatch, typed):
    bot, say, shown, asked = _rig(db, monkeypatch)
    say(f"/{typed} something")
    said = tc.retired(typed)
    assert said.startswith(f"/{typed} is gone. ") and "\n" not in said
    assert shown() == said and asked == [] and bot._awaiting is None


def test_a_reply_to_a_card_is_no_question_any_more(db, monkeypatch):
    bot, say, shown, asked = _rig(db, monkeypatch)
    say("why is this so dark?", reply_to_message={"message_id": 4711, "text": "🎬 A review"})
    assert asked == [] and shown().endswith(f"{bot.UNANSWERED}\n{bot.REPLY_FOR_ISSUE}")


def test_a_reply_answers_a_waiting_issue(db, monkeypatch):
    bot, say, _, asked = _rig(db, monkeypatch)
    say("/issue")
    say("the label covers the pin", reply_to_message={"message_id": 4711, "text": "Some card"})
    assert asked[-1] == ("issue", "the label covers the pin\n\n[Replied card]: Some card") and bot._awaiting is None
    say("/issue")
    own = int(db.get_setting("telegram_dashboard_id"))   # answered on the page that asked: its text is no evidence
    say("the music is too loud", reply_to_message={"message_id": own, "text": "Report a problem"})
    assert asked[-1] == ("issue", "the music is too loud")


def test_a_question_that_waited_at_the_update_waits_no_more(db, monkeypatch):
    bot, say, shown, asked = _rig(db, monkeypatch)
    db.set_setting("awaiting_reply", json.dumps(["ask", time.time() + 500]))
    say("how long is it?")
    assert asked == [] and shown().endswith(bot.UNANSWERED)


# ------------------------------------------------------------------ numbers
def test_posts_5_and_queue_4_open_what_the_number_names(db, monkeypatch):
    first = db.list_all_topics()[0]
    command, args = c.typed_number(db, *tc.normalise_command("queue", "1"))
    assert command == "v2.topic" and first["title"] in _said(_handler(db)("queue", "1"))
    assert ui.typed_callback(command, args) == f"v2.topic:{args}" and not args.isdecimal()
    assert "There is no topic 9999" in _said(_handler(db)("queue", "9999"))
    db.create_run("run_five", first["id"])
    monkeypatch.setattr("src.posting_view.episode_by_number", lambda _db, n: "run_five" if n == "5" else None)
    assert c.typed_number(db, *tc.normalise_command("posts", "5")) == ("cpost", db.run_key("run_five"))
    assert "There is no episode 7 on Posting" in _said(_handler(db)("posts", "7"))
    # a page's own arrows keep their page number
    assert tc.normalise_command("cposts", "1") == ("cposts", "1")
    assert tc.normalise_command("qrefresh", "2") == ("qrefresh", "2")


# ------------------------------------------------------------------ Activity
def test_activity_names_what_was_done_and_never_a_code(db):
    for payload in ("cdash:", "v2.timeat:3:tomorrow 18:00", "/edittext title: Petra", "/queue 4", "zz9.old:4"):
        db.record_audit_event(user_id="1", username="op", chat_id="1", event_type="command", payload=payload,
                              status="allowed")
    text = _said(_handler(db)("activity", ""))
    assert "New post text: title: Petra" in text and "/queue 4" in text and "An old button" in text and "Home" in text
    assert not re.search(r"cdash|v2\.|edittext|zz9", text)


def test_every_button_has_a_name_for_activity():
    unnamed = sorted(code for code in ui.BUTTONS if not c.audit_action_name(f"{code}:1"))
    assert unnamed == []


# ------------------------------------------------------------------ the digest
def _report(db, n, words):
    db.record_issue(f"iss_{n}", words)
    improve.record(db, "issue.bot", words, f"issue:iss_{n}")


def test_a_report_is_closed_with_done_and_comes_back_with_undo(db):
    _report(db, 1, "the map label covers the pin")
    _report(db, 2, "the music is too loud\n\n[Replied card]: Review 3")
    h = _handler(db)
    text, rows = h("digest", "")
    labels = [b["text"] for row in rows for b in row]
    assert "Your reports</b> · 2 open" in text and "[Replied card]" not in text
    assert labels[:2] == ["✔ 1 done", "✔ 2 done"]
    text, rows = h("v2.done", "iss_1")
    assert text.startswith("✔ The report is closed.") and "covers the pin" not in text
    assert {r["klass"]: r["count"] for r in improve.recurring(db, min_count=1)} == {"issue.bot": 1}
    assert rows[0] == [{"text": "↩️ Undo", "callback_data": "v2.undone:iss_1"}]
    assert "already closed" in h("v2.done", "iss_1")[0]
    text, _ = h("v2.undone", "iss_1")
    assert "open again" in text and "covers the pin" in text
    assert improve.recurring(db, min_count=1)[0]["count"] == 2
    db.resolve_issue("iss_1", "fixed in a version")   # not by you: Undo of an old message does not open it
    assert "Nothing was done" in h("v2.undone", "iss_1")[0]


def test_your_own_notes_and_the_same_words_twice_are_no_faults(db):
    for run in ("r1", "r2"):
        db.create_run(run, "01_topic")
        improve.record(db, "review.hook", "open with the riddle", "decision:regenerate", run_id=run)
        improve.record(db, "video.other", "dark", "qa", run_id=run)
    with db._conn() as conn:   # filed twice, as before observations had a key
        conn.execute("INSERT INTO findings (run_id, source, klass, detail, created_at) "
                     "VALUES ('r1','qa','video.other','dark',?)",
                     (improve._now(),))
    assert [(r["klass"], r["count"], r["runs"]) for r in improve.recurring(db, min_count=1)] == [("video.other", 2, 2)]


def _suggestion(db, pid, tier, status, klass="release.visual_checks", decided=None):
    improve.ensure_schema(db)
    change = '{"rule": "Never open on a label."}' if tier == "prompt" else "null"
    with db._conn() as conn:
        conn.execute("INSERT INTO proposals (id, klass, tier, title, evidence_json, change_json, status, created_at, "
                     "decided_at) VALUES (?,?,?,'Recurring','{}',?,?,?,?)",
                     (pid, klass, tier, change, status, improve._now(), decided))


def test_the_old_suggestions_are_closed_once_with_a_record(db):
    _suggestion(db, "a", "code", "ready")
    _suggestion(db, "b", "code", "queued", "script.hook", "2999-01-01T00:00:00+00:00")
    _suggestion(db, "won", "prompt", "ready", "script.poll")
    assert improve.end_suggestions(db) == 2 and improve.end_suggestions(db) == 0
    assert {p["id"]: p["status"] for p in improve.proposals(db)} == {"a": "retired", "b": "retired", "won": "ready"}
    record = json.loads(db.get_setting(improve.SUGGESTIONS_ENDED))
    assert {(r["id"], r["status"]) for r in record["closed"]} == {("a", "ready"), ("b", "queued")}
    for n in range(3):   # what the queued one was about counts again
        db.create_run(f"q{n}", "01_topic")
        improve.record(db, "script.hook", f"weak {n}", "structure", run_id=f"q{n}")
    assert [r["klass"] for r in improve.recurring(db, after_decisions=True)] == ["script.hook"]


def test_only_a_rule_that_won_asks_and_an_old_button_does_nothing(db):
    from src import notice_conditions
    _suggestion(db, "old", "code", "queued")
    _suggestion(db, "trying", "prompt", "testing", "script.hook")
    assert notice_conditions._proposals(db) == []
    h = _handler(db)
    for button in ("impok", "impno"):
        assert "Nothing was done" in h(button, "old") and "Nothing was done" in h(button, "trying")
    assert "has ended" in h("impinfo", "old")[0] and h("cimprove", "")[0] == h("digest", "")[0]
    _suggestion(db, "won", "prompt", "ready", "script.poll")
    (item,) = notice_conditions._proposals(db)
    assert item["title"] == "A new writing rule won its test" and item["actions"][0]["callback_data"] == "impinfo:won"
    text, rows = h("impinfo", "won")
    assert "Never open on a label." in text and [b["callback_data"] for b in rows[0]] == ["impok:won", "impno:won"]
    assert "Adopted" in h("impok", "won") and "Never open on a label." in improve.learned_rules()
    assert ["imprev:won"] in [[b["callback_data"] for b in row] for row in h("digest", "")[1]]
    assert notice_conditions._proposals(db) == []


def test_a_problem_that_is_no_script_never_becomes_a_suggestion(db, monkeypatch):
    monkeypatch.setattr(improve, "_draft_rule", lambda k, ex: None)
    for n in range(4):
        db.create_run(f"s{n}", "01_topic")
        improve.record(db, "release.asset_rights", f"clip {n}", "release", run_id=f"s{n}")
        improve.record(db, "script.poll", f"poll {n}", "structure", run_id=f"s{n}")
    assert improve.make_proposals(db) == [] and improve.proposals(db) == []


def test_the_new_labels_fit(db):
    for n in range(8):
        _report(db, n, f"report {n}")
    _, rows = _handler(db)("digest", "")
    assert ui.long_labels(rows) == [] and sum(b["callback_data"].startswith("v2.done:") for r in rows for b in r) == 6
