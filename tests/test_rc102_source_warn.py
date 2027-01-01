"""rc102: the source check before a review (src/source_warn.py). It names sentences that may say more than their sources
on the review card and changes nothing. The model is a stand-in; the sentences are those of two development runs."""

import copy
import json
import re
import sqlite3
import time
from datetime import date
from types import SimpleNamespace

import pytest

from src import (
    check_call,
    claude_first,
    config,
    control,
    free_llm,
    llm,
    review_card,
    source_warn,
    status_page,
    telegram_ui,
)
from src.db import PipelineDatabase
from src.own_quotes import Change, Judged
from src.telegram_bot import TelegramApprovalBot

QUAKES = "Monumental buildings were constructed with high solidity and volume to withstand common regional earthquakes."
SHORT_QUAKES = "Massive volume and solid stone construction protected the buildings from severe quakes."
PAYLOAD = {
    "topic_id": "monte_alban",
    "title": "Carving a Mountain City",
    "fact_sheet": True,
    "narration_script": "Across Oaxaca in southern Mexico, Monte Alb\u00e1n was inhabited over 1,500 years by Olmecs, "
    "Zapotecs, "
    f"and Mixtecs. Its civic ceremonial center crowns an artificially leveled mountain ridge. {QUAKES}",
    "caption": "In Oaxaca, builders leveled an entire ridge to construct Monte Alb\u00e1n.\n#history",
    "first_comment": "What would you ask its builders?",
    "thumbnail": {},
    "carousel_slides": [{"heading": "Earthquake Defense", "body": SHORT_QUAKES}],
    "llm_models": {"writer": ["claude-opus-5-6"]},
}
SHEET = {
    "facts": [
        {
            "id": "fact_7",
            "statement": "The site was inhabited over 1,500 years.",
            "disputed": False,
            "hedge": "",
            "evidence": [
                {
                    "url": "https://whc.unesco.org/en/list/415",
                    "tier": 1,
                    "quote": "The nearby city of Oaxaca is built on a grid pattern. The solidity and volume of the "
                    "city's buildings show that they were adapted to the earthquake-prone region.",
                }
            ],
        }
    ]
}
FAULTS = {
    QUAKES: dict(
        verdict="drop",
        fault="subject",
        why="The source says this of the nearby city of Oaxaca, not of Monte Alb\u00e1n.",
    ),
    SHORT_QUAKES: dict(
        verdict="reword",
        fault="subject",
        why="The source speaks of the city of Oaxaca",
        changes=[Change(find="the buildings", put="the nearby city's buildings")],
    ),
}


class Model:
    def __init__(self, faults, by="claude-opus-5-5", dies_at=99, cost=0.0):
        self.faults, self.by, self.dies_at, self.cost, self.prompts, self.kw = faults, by, dies_at, cost, [], []

    def __call__(self, system, prompt, schema, **kw):
        self.prompts.append(prompt)
        self.kw.append(kw)
        if len(self.prompts) >= self.dies_at:
            raise llm.LLMError("down")
        llm.note_served(self.by)
        PipelineDatabase().record_llm_usage(self.by, 1, 1, 0, self.cost, task="own_quotes")
        rows = []
        for m in re.finditer(r"^(\d+) \[[^\]]+\]: (.*)$", prompt, re.MULTILINE):
            rows.append(
                Judged(
                    id=m[1], quote_ids=[1], passage="the city's buildings", **self.faults.get(m[2], {"verdict": "fits"})
                )
            )
        return schema(claims=rows)

    def asked(self):
        return [t for p in self.prompts for t in re.findall(r"^\d+ \[[^\]]+\]: (.*)$", p, re.MULTILINE)]


@pytest.fixture
def desk(monkeypatch, tmp_path):
    db = PipelineDatabase()
    db.set_setting(source_warn.SWITCH, "on")
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "free")
    monkeypatch.setattr(source_warn, "_sheet", lambda payload: SHEET)
    d = SimpleNamespace(db=db, dir=tmp_path, payload=copy.deepcopy(PAYLOAD))

    def use(*a, **k):
        d.model = Model(*a, **k)
        monkeypatch.setattr(free_llm, "call", d.model)
        return d.model

    def card(payload=None):
        return source_warn.card_lines(payload or d.payload, tmp_path, source_warn.shown(db))

    d.use, d.card = use, card
    d.look = lambda payload=None: source_warn.look(db, payload or d.payload, "run_x", tmp_path)
    use(FAULTS)
    return d


def test_the_card_names_each_sentence_with_its_reason_and_a_better_wording(desk):
    before = copy.deepcopy(desk.payload)
    desk.look()
    assert desk.card() == [
        f"\u26a0\ufe0f Not settled: \u201c{QUAKES}\u201d (narration) may say more than its source "
        "(The source says this of the "
        "nearby city of Oaxaca, not of Monte Alb\u00e1n).",
        f"\u26a0\ufe0f Not settled: \u201c{SHORT_QUAKES}\u201d (slide 1) may say more than its source "
        "(The source speaks of the "
        "city of Oaxaca). Better: \u201cMassive volume and solid stone construction protected the nearby city's "
        "buildings from "
        "severe quakes.\u201d",
    ]
    assert desk.payload == before  # it only warns
    assert [p.name for p in desk.dir.iterdir()] == [source_warn.FILE]
    assert "What would you ask" not in " ".join(desk.model.asked())  # a question claims nothing
    with desk.db._conn() as conn:
        usage = conn.execute("SELECT DISTINCT run_id, stage FROM llm_usage").fetchall()
    assert [tuple(r) for r in usage] == [("run_x", "sources")]


def test_the_lines_stand_on_the_review_card(desk, monkeypatch):
    monkeypatch.setattr(review_card, "blocked", lambda evidence, key: None)     # nothing else stops this review
    desk.look()
    review = review_card.Review(
        run_id="run_x",
        key="1",
        name="",
        title="",
        payload=desk.payload,
        evidence=review_card.ReviewEvidence(None, {}, []),
        record={},
        run_dir=desk.dir,
        sources=True,
    )
    lines = desk.card()
    assert [n for n in review_card.notes(review) if n.startswith(review_card.UNSETTLED)] == lines
    assert all(n.startswith(review_card.UNSETTLED) for n in lines)
    beside = review_card.verdict(review, seen=True).brief  # and shortened beside Approve
    assert sum(b.startswith(review_card.UNSETTLED) for b in beside) == 2


def test_off_nothing_is_read_asked_or_written(desk, monkeypatch):
    desk.db.set_setting(source_warn.SWITCH, "off")
    monkeypatch.setattr(source_warn, "units", None)
    desk.look()
    assert desk.model.prompts == [] and list(desk.dir.iterdir()) == [] and desk.card() == []
    assert not source_warn.on(None)


def test_a_fault_is_named_though_its_second_look_never_came(desk):
    desk.use(FAULTS, dies_at=2)
    desk.look()
    lines = desk.card()
    assert QUAKES in lines[0] and "nearby city of Oaxaca" in lines[0] and SHORT_QUAKES in lines[1]
    assert "Better" not in " ".join(lines) and not any("not compared" in x for x in lines)


def test_groups_are_finished_one_after_the_other_the_narration_first(desk, monkeypatch):
    # This two-group scenario uses the pre-January cost estimate and its original episode cap.
    monkeypatch.setattr(free_llm, "_today", lambda: date(2026, 12, 31))
    monkeypatch.setattr(source_warn, "GROUP", 3)
    monkeypatch.setattr(source_warn, "LIMIT_USD", 0.50)
    desk.use(FAULTS, cost=0.24)
    desk.look()
    first = desk.model.prompts[0]
    assert "[narration;" in first and "[slide" not in first
    lines = desk.card()
    assert QUAKES in lines[0]  # found in the first group, named although the money then ended
    assert re.search(r"\d of \d sentences were not compared with their sources", " ".join(lines))
    assert sum(1 for _ in desk.model.prompts) == 2 and json.loads(
        (desk.dir / source_warn.FILE).read_text(encoding="utf-8")
    )["usd"] == pytest.approx(0.48)
    desk.look()  # the limit is the episode's, not one look's
    assert len(desk.model.prompts) == 2


def test_it_ends_with_its_time(desk, monkeypatch):
    monkeypatch.setattr(source_warn, "LIMIT_SECONDS", 7.0)

    def slow(*a, **k):
        time.sleep(30)

    monkeypatch.setattr(free_llm, "call", slow)
    monkeypatch.setattr(check_call, "CALL_SECONDS", 1.0)
    monkeypatch.setattr(check_call.Purse.run, "__defaults__", (1.0,))
    began = time.monotonic()
    desk.look()
    assert time.monotonic() - began < 8 and desk.card() == [f"\u26a0\ufe0f {source_warn.NOT_COMPARED}"]


@pytest.mark.parametrize("broken", ["model", "ledger", "sheet", "copy"])
def test_whatever_fails_the_review_opens_and_the_card_says_so(desk, monkeypatch, broken):
    look = desk.look
    if broken == "model":
        desk.use(FAULTS, dies_at=1)
    elif broken == "ledger":

        def locked(self, *a, **k):
            raise sqlite3.OperationalError("database is locked")

        def look():
            with monkeypatch.context() as m:
                m.setattr("src.db.PipelineDatabase._conn", locked)
                m.setattr(source_warn, "on", lambda db: True)
                source_warn.look(desk.db, desk.payload, "run_x", desk.dir)
    elif broken == "sheet":
        monkeypatch.setattr(source_warn, "_sheet", lambda payload: {})
    else:
        monkeypatch.setattr(source_warn, "_ask", lambda *a: 1 / 0)
    look()
    assert desk.card() == ["\u26a0\ufe0f The facts of this episode were not compared with their sources."]


def test_a_switch_that_cannot_be_read_counts_as_off():
    def locked(key):
        raise sqlite3.OperationalError("database is locked")

    assert source_warn.on(SimpleNamespace(get_setting=locked)) is False


def test_after_an_edit_only_the_new_words_are_asked_and_old_warnings_go(desk):
    desk.look()
    known = len(desk.model.prompts)
    desk.payload["narration_script"] = desk.payload["narration_script"].replace(
        QUAKES, "The buildings stood on a ridge."
    )
    desk.payload["carousel_slides"][0]["body"] = "Earthquakes hit the site hard in 2017."
    assert not any(QUAKES in x or SHORT_QUAKES in x for x in desk.card())  # gone before anything is asked
    assert "2 of" in desk.card()[0]
    desk.look()
    assert sorted(set(desk.model.asked()[-2:])) == [
        "Earthquakes hit the site hard in 2017.",
        "The buildings stood on a ridge.",
    ]
    assert len(desk.model.prompts) == known + 1
    assert desk.card() == ["\U0001f50e 7 sentences compared with their sources: none says more than they do."]
    desk.look()
    assert len(desk.model.prompts) == known + 1  # a review sent again asks nothing


def test_another_checker_than_the_measured_one_is_named(desk):
    desk.use({}, by="gemini-3.7-flash")
    desk.look()
    assert desk.card()[-1] == (
        "\u2139\ufe0f Compared by gemini-3.7-flash, not by Claude Opus 5.5, with which this check was measured."
    )
    desk.use({}, by="claude-opus-5-5-20261001")
    (desk.dir / source_warn.FILE).unlink()
    desk.look()
    assert len(desk.card()) == 1


def test_the_writer_never_checks_its_own_words(desk):
    desk.payload["llm_models"] = {"writer": ["claude-opus-5-5"]}
    desk.look()  # the stand-in answers as Opus 5.5
    assert desk.card() == [f"\u26a0\ufe0f {source_warn.NOT_COMPARED}"]
    assert "claude-opus-5-5" not in desk.model.kw[0]["models"]


def test_an_unknown_writer_is_every_model_that_may_have_written(desk, monkeypatch):
    monkeypatch.setattr(claude_first, "on", lambda db=None: True)
    assert "claude-opus-5-5" in check_call.writers({}) and "claude-opus-5-6" in check_call.writers({})
    seen = []
    monkeypatch.setattr(claude_first, "gemini", lambda: seen.append(1) or __import__("contextlib").nullcontext())
    monkeypatch.setattr(config, "SOURCE_CHECK_MODELS", ["claude-opus-5-5"])
    desk.use({}, by="gemini-3.7-flash")
    desk.payload.pop("llm_models")
    desk.look()
    assert seen and desk.model.kw[0]["models"] is None and "gemini-3.7-flash" in desk.card()[-1]


def test_the_thinking_claude_first_adds_is_held_against_the_limit(monkeypatch):
    monkeypatch.setattr(config, "SCRIPT_ENGINE", "free")
    held = []
    monkeypatch.setattr(
        check_call.Purse, "run", lambda self, call, most, what, seconds=1: held.append(most) or (None, [])
    )
    purse = check_call.Purse(1, 60)
    for first in (False, True):
        monkeypatch.setattr(claude_first, "on", lambda db=None, first=first: first)
        check_call.ask("s", "p", dict, purse=purse, wrote=["claude-opus-5-6"], what="x")
    out = llm.MODEL_PRICES["claude-opus-5-5"][1] / 1e6  # of the model asked first, not of the dearest behind it
    route = claude_first.ROUTES["own_quotes"]
    assert held[1] == pytest.approx((check_call.VISIBLE_TOKENS + route.thinking) * out, rel=0.05)
    assert check_call.VISIBLE_TOKENS + route.thinking == 12_000  # as it was measured
    assert route.claude and route.to_the_end is False  # the last of the cap is for writing and the fact checks


# ------------------------------------------------------------------ the switch and the bot
def test_it_is_switched_in_the_bot_and_off_at_first():
    db = PipelineDatabase()
    handle = control.make_command_handler(db, lambda: None, lambda: "")
    text, rows = handle("sources", "")
    assert "\u23f9 Off" in text and "At most $1.00 and 5 minutes" in text and telegram_ui.long_labels(rows) == []
    assert "Source check: off" in status_page.text(db, voice=[])
    code, _, args = rows[0][0]["callback_data"].partition(":")
    assert code in telegram_ui.NOT_REPLAYABLE
    assert "\u2705 On" in handle(code, args)[0] and source_warn.on(db)
    assert "Source check: on" in status_page.text(db, voice=[])
    assert "\u23f9 Off" in handle("sources", "off")[0] and not source_warn.on(db)
    assert "Not understood" in handle("v2.srcset", "maybe")[0]
    assert any(b["callback_data"] == "v2.sources:" for row in status_page.buttons(db, None) for b in row)


def test_it_looks_when_a_waiting_review_is_sent_anew_and_only_when_it_is_on(monkeypatch, tmp_path):
    db = PipelineDatabase()
    looked, approval = [], {"decision": "pending"}
    monkeypatch.setattr(source_warn, "look", lambda *a: looked.append(a))
    bot = TelegramApprovalBot.__new__(TelegramApprovalBot)
    bot.db = SimpleNamespace(
        get_setting=db.get_setting,
        get_run=lambda run_id: {"master_video_path": str(tmp_path / "m.mp4")},
        get_approval=lambda run_id: approval,
        record_approval=lambda *a, **k: None,
    )
    monkeypatch.setattr(TelegramApprovalBot, "_review_window", lambda self: {})
    bot.send_approval_request(tmp_path, tmp_path, {"title": "x"}, "run_x")
    assert looked == []
    db.set_setting(source_warn.SWITCH, "on")
    bot.send_approval_request(tmp_path, tmp_path, {"title": "x"}, "run_x")
    assert [a[1:] for a in looked] == [({"title": "x"}, "run_x", tmp_path)]
    for now in (None, {"decision": "approved"}):  # not on record yet, or decided
        approval = now
        bot.send_approval_request(tmp_path, tmp_path, {"title": "x"}, "run_x")
    assert len(looked) == 1


def test_the_youtube_description_is_read_a_documentary_s_caption_being_its_copy(desk):
    said = "Its builders cut the ridge flat with bronze saws."
    text = f"{said}\nA city above three valleys.\n\n0:00 Carving The Ridge\n2:15 The Shaken City\n#history"
    payload = {**desk.payload, "description": text, "caption": f"{desk.payload['title']}\n\n{text}"}
    read = [(u.where, u.text) for u in source_warn.units(payload)]
    assert [t for w, t in read if w == "YouTube description"] == [
        said, "A city above three valleys.", "Carving The Ridge", "The Shaken City"]
    assert not [t for w, t in read if w == "caption"]
    desk.use({**FAULTS, said: dict(verdict="drop", fault="not_in_quotes", why="The source names no bronze saws.")})
    desk.look(payload)
    assert any(f"\u201c{said}\u201d (YouTube description) may say more" in x for x in desk.card(payload))
