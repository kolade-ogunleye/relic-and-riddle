"""rc102: the daily posts name the models that wrote a draft to its second check, and an outage keeps their names."""
import pytest
from pydantic import BaseModel

from src import fb_text_post as ft
from src import llm
from src.feed_budget import Unfinished


class Draft(BaseModel):
    words: str


def _served(name):
    def ask(problems):
        llm._served.get().append(name)
        return Draft(words="w")
    return ask


def test_the_writer_reaches_the_check_and_an_outage_keeps_it(monkeypatch):
    readers = []
    monkeypatch.setattr(ft, "second_read", lambda body, trace, sel, wrote: readers.append(list(wrote)) or ([], {}))
    wrote, seen = [], []

    def down(draft, done):
        seen.append(list(wrote))
        raise ft.CheckUnavailable("nobody answered")
    with pytest.raises(Unfinished) as failed:
        ft.written(None, _served("claude-opus-5-6"), down, Draft, None, wrote)
    held = failed.value.state
    assert seen == [["claude-opus-5-6"]] and held["writers"] == ["claude-opus-5-6"]
    wrote = []

    def fine(draft, done):
        seen.append(list(wrote))
        return [], "body", []
    ft.written(None, _served("must not be asked"), fine, Draft, held, wrote)
    assert seen[-1] == ["claude-opus-5-6"] and readers == [["claude-opus-5-6"]]     # the second reader is told too


def test_the_second_check_is_told_who_wrote_it(monkeypatch):
    from src import trace_check
    got = {}
    monkeypatch.setattr(trace_check, "check", lambda payload, sheet: (True, "", "", ""))
    monkeypatch.setattr(trace_check, "evidence_check",
                        lambda payload, sheet: got.update(payload) or ("pass", "", "", ""))
    assert ft.fact_check("body", [{"sentence": "s"}], {}, writers=["claude-opus-5-6", "claude-opus-5-6"]) == []
    assert got["llm_models"] == {"writer": ["claude-opus-5-6"]}
