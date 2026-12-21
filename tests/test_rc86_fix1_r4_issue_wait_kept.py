"""rc86 bot fixes 1, fix round 1, R4: A20 narrowed. An explicit "/issue <text>" does not end a bare /issue's wait.

A20 ended a bare /issue's wait for text on any other command. An explicit "/issue <text>" sent while the prompt is
open is a report of its own, and the prompt stays open for its answer: TG G1 round 3, F1 pins that
(tests/test_tg_g1_round3_2026_12_05.py::test_f1_an_explicit_issue_never_takes_the_remembered_source, red on the
reviewed tip, unchanged here). Every other command, and any button, still ends the wait."""
import pytest

from tests.test_rc86_a20_typed_wait_ends import _reports, _rig


@pytest.fixture(autouse=True)
def clean_chat(monkeypatch):
    from src import config
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)


def test_an_explicit_issue_leaves_the_bare_issue_prompt_open(db, monkeypatch, tmp_path):
    bot, fake, dash, say, handler, asked = _rig(db, monkeypatch, tmp_path)
    say("/issue")
    say("/issue the dashboard takes long to load")                    # a report of its own
    assert bot._awaiting and bot._awaiting[0] == "issue"              # the tip: the wait ended here
    say("the map label covers the pin")                               # the prompt's answer
    assert bot._awaiting is None
    assert _reports(db, asked) == (2, [("issue", "the dashboard takes long to load"),
                                       ("issue", "the map label covers the pin")])


@pytest.mark.parametrize("other", ["/status", "/ask how long is the next film", "/pause"])
def test_any_other_command_still_ends_the_bare_issue_wait(db, monkeypatch, tmp_path, other):
    bot, fake, dash, say, handler, asked = _rig(db, monkeypatch, tmp_path)
    say("/issue")
    say(other)
    assert bot._awaiting is None
    say("a line typed for something else")
    assert _reports(db, asked) == (0, [])


def test_an_explicit_issue_still_ends_a_bare_ask_wait(db, monkeypatch, tmp_path):
    """Only a bare /issue's own prompt is kept by an explicit /issue: for a waiting /ask it is another command."""
    bot, fake, dash, say, handler, asked = _rig(db, monkeypatch, tmp_path)
    say("/ask")
    say("/issue the dashboard takes long to load")
    assert bot._awaiting is None
    say("how long is the next film")
    assert [a for a in asked if a[0] == "ask" and a[1].strip()] == []
