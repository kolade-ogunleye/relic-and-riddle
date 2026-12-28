"""rc102: scripts/compare_claude_first.py writes six topics' scripts by both routes and hides which is which. Nothing is
asked of any provider here."""
import csv
from types import SimpleNamespace

import pytest

from scripts import compare_claude_first as compare
from src import claude_first, config
from src.bot_identity import DEVELOPMENT_BOT_ID, PRODUCTION_BOT_ID
from src.db import PipelineDatabase


def test_the_comparison_is_for_development_only_and_asks_before_it_pays(monkeypatch, capsys):
    monkeypatch.setattr(claude_first, "missing", lambda: "")
    monkeypatch.setattr(compare, "run", lambda *a: pytest.fail("it ran"))
    for environment, bot in (("production", PRODUCTION_BOT_ID), ("development", PRODUCTION_BOT_ID)):
        monkeypatch.setattr(config, "RELIC_ENVIRONMENT", environment)
        monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", f"{bot}:x")
        assert compare.main(["run", "--yes"]) == 2 and "development only" in capsys.readouterr().out
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", f"{DEVELOPMENT_BOT_ID}:x")
    assert compare.main(["run"]) == 2 and "add --yes" in capsys.readouterr().out


def test_the_comparison_runs_both_ways_and_hides_which_is_which(monkeypatch, tmp_path):
    monkeypatch.setattr(compare, "OUT", tmp_path)
    db, ways = PipelineDatabase(), []

    def step_one(topic, run_id, run_dir, dry_run):
        ways.append((claude_first.on(), dry_run))
        db.record_llm_usage("claude-opus-5-5" if claude_first.on() else "gemini-3.8-flash (free tier)", 9, 9, 0,
                            0.5 if claude_first.on() else 0.0, task="script_writing")
        return {"narration_script": f"About {topic['id']}.", "origin": "gemini-free"}
    coordinator = SimpleNamespace(db=db, _write_and_check_script=step_one)
    rows = [compare.write_one(coordinator, {"id": t}, route, "s") for t in ("a", "b") for route in compare.ROUTES]
    assert ways == [(False, True), (True, True)] * 2
    assert [r["claude_usd"] > 0 for r in rows] == [False, True] * 2   # each script's own price, by its own run
    folder = compare.finish("s", rows)
    sheet = (folder / "sheet.md").read_text(encoding="utf-8")
    assert "About a" in sheet and not any(word in sheet for word in ("claude", "gemini", "$"))
    with (folder / "scores.csv").open(encoding="utf-8", newline="") as f:
        first, *blank = csv.reader(f)
    with (folder / "scores.csv").open("w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows([first, *([*row[:2], 8, 8, 8, 8] for row in blank)])
    table = compare.reveal(compare.latest())
    assert table.count("8.00") == 8 and "passed its checks" in table
