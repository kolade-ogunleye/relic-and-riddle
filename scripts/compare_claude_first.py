"""
Do scripts get better with Claude first (src/claude_first.py), and what does it cost? Run before it is switched on.

  python scripts/compare_claude_first.py run --topics a,b,c,d,e,f --yes [--max-usd 15]
  python scripts/compare_claude_first.py judge --yes
  python scripts/compare_claude_first.py reveal

Development only (the environment and the bot's identity are both checked), and it makes paid calls: nothing starts
without --yes. `run` writes each topic's script twice through the bot's own step 1 (PipelineCoordinator.
_write_and_check_script: the drafts, both fact checks, the revisions), once with Gemini and once with Claude first, from
the same saved fact sheet, so nothing is fetched and the order of the two is drawn for each topic. No voice, no video,
no message. It stops before a script that would pass --max-usd.

What is scored is blind: evals/claude_first/<stamp>/sheet.md shows each pair as A and B in a drawn order, the key is in
key.json. `judge` has one model of each company read every pair, so neither judges alone. Score the sheet yourself in
scores.csv (topic, text, facts, first_line, end, pull) before `reveal` opens the key: it puts the scores, the checks'
result, the price and the time side by side.
"""

import argparse
import csv
import json
import logging
import random
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

log = logging.getLogger("compare_claude_first")
OUT = ROOT / "evals" / "claude_first"
ROUTES = {"gemini": False, "claude-first": True}
TOPICS = 6
SCORES = ("facts", "first_line", "end", "pull")
JUDGE = """You compare two scripts for the same short history video, A and B, both written from the same verified facts.
Judge each on its own, from 1 (poor) to 10 (excellent):
- facts: everything it says is in the facts, with their hedges; nothing is stretched or left misleading.
- first_line: the first sentence makes a passer-by stop, with something concrete, and is true.
- end: the last sentences pay off what the opening asked, and land.
- pull: each sentence makes you want the next one; spoken, plain, no filler.
Different scripts get different scores where they differ. Do not guess who or what wrote them."""


class Score(BaseModel):
    facts: int = Field(ge=1, le=10)
    first_line: int = Field(ge=1, le=10)
    end: int = Field(ge=1, le=10)
    pull: int = Field(ge=1, le=10)
    why: str = Field(max_length=400)


class Pair(BaseModel):
    a: Score
    b: Score


def refusal() -> str:
    """Why this process may not run the comparison, or ""."""
    from src import config
    from src.bot_identity import DEVELOPMENT_BOT_ID, bot_id
    if config.RELIC_ENVIRONMENT != "development" or bot_id(config.TELEGRAM_BOT_TOKEN) != DEVELOPMENT_BOT_ID:
        return "This runs in development only, with the development bot's settings."
    from src import claude_first
    return claude_first.missing()


def _cost(db: Any, run_id: str) -> tuple[float, float]:
    """(every provider's cost, Claude's part of it) of one script."""
    with db._conn() as conn:
        row = conn.execute("SELECT COALESCE(SUM(cost_usd), 0), COALESCE(SUM(CASE WHEN model LIKE 'claude%' "
                           "THEN cost_usd END), 0) FROM llm_usage WHERE run_id = ?", (run_id,)).fetchone()
    return float(row[0]), float(row[1])


def write_one(coordinator: Any, topic: dict[str, Any], route: str, stamp: str) -> dict[str, Any]:
    """One script by one route, and what it took."""
    from src import claude_first
    from src.run_cost import run_context
    run_id = f"compare_{stamp}_{route}_{topic['id']}"[:120]
    run_dir = OUT / stamp / "runs" / run_id
    run_dir.mkdir(parents=True)
    began, payload, failed = time.perf_counter(), {}, ""
    with claude_first.forced(ROUTES[route]), run_context(run_id):
        try:
            payload = coordinator._write_and_check_script(topic, run_id, run_dir, True)
        except Exception as e:  # noqa: BLE001 - a script that failed its checks is a result too
            failed = f"{type(e).__name__}: {e}"[:400]
    if payload.get("origin") == "curated":   # neither wrote it: the hand-made script stood in after the drafts failed
        payload, failed = {}, "its drafts failed; the hand-made script stood in"
    usd, claude = _cost(coordinator.db, run_id)
    return {"topic": topic["id"], "route": route, "seconds": round(time.perf_counter() - began), "usd": round(usd, 4),
            "claude_usd": round(claude, 4), "failed": failed, "models": payload.get("llm_models"),
            "narration": payload.get("narration_script", ""), "caption": payload.get("caption", "")}


def run(ids: list[str], max_usd: float) -> Path:
    from main import PipelineCoordinator
    from src import fact_sheet
    from src.db import PipelineDatabase
    db = PipelineDatabase()
    topics = [db.get_topic_by_id(i) for i in ids]
    wrong = [i for i, t in zip(ids, topics, strict=True) if not t or not fact_sheet.load(i)]
    if wrong or len(ids) != TOPICS:
        raise SystemExit(f"Name {TOPICS} topics that have a saved fact sheet. Without one: "
                         f"{', '.join(wrong) or 'none'}.")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    coordinator, rows, spent = PipelineCoordinator(db=db), [], 0.0
    for topic in topics:
        for route in random.sample(sorted(ROUTES), len(ROUTES)):
            dearest = max((r["usd"] for r in rows), default=1.0)
            if spent + dearest > max_usd:
                log.warning("Stopped at $%.2f: one more script could pass $%.2f.", spent, max_usd)
                return finish(stamp, rows)
            rows.append(write_one(coordinator, topic, route, stamp))
            spent += rows[-1]["usd"]
            log.info("%s by %s: $%.2f, %d s%s", topic["id"], route, rows[-1]["usd"], rows[-1]["seconds"],
                     f", {rows[-1]['failed']}" if rows[-1]["failed"] else "")
    return finish(stamp, rows)


def finish(stamp: str, rows: list[dict[str, Any]]) -> Path:
    """The blind sheet, the empty score list and the key, for the topics that have both texts."""
    folder, key, sheet, blank = OUT / stamp, {}, ["# Which is better? Score A and B in scores.csv, then reveal.\n"], []
    for tid in dict.fromkeys(r["topic"] for r in rows):
        pair = [r for r in rows if r["topic"] == tid and r["narration"]]
        if len(pair) != len(ROUTES):
            continue
        random.shuffle(pair)
        key[tid] = {"A": pair[0]["route"], "B": pair[1]["route"]}
        sheet += [f"## {tid}\n", *(f"**{name}**\n\n{r['narration']}\n" for name, r in zip("AB", pair, strict=True))]
        blank += [[tid, name, *([""] * len(SCORES))] for name in "AB"]
    for name, value in (("rows.json", rows), ("key.json", key)):
        (folder / name).write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    (folder / "sheet.md").write_text("\n".join(sheet), encoding="utf-8", newline="\n")
    with (folder / "scores.csv").open("w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows([["topic", "text", *SCORES], *blank])
    return folder


def latest() -> Path:
    found = sorted(p for p in OUT.glob("*") if (p / "key.json").is_file())
    if not found:
        raise SystemExit("Nothing was run yet.")
    return found[-1]


def judge(folder: Path) -> Path:
    """Both companies' judges on every pair, as A and B: they are told nothing of the key."""
    from src import claude_first, fact_sheet, free_llm
    rows = {(r["topic"], r["route"]): r for r in json.loads((folder / "rows.json").read_text(encoding="utf-8"))}
    said = []
    for tid, key in json.loads((folder / "key.json").read_text(encoding="utf-8")).items():
        prompt = (f"<facts>\n{fact_sheet.as_prompt(fact_sheet.load(tid) or {'facts': []})}\n</facts>\n\n"
                  + "\n\n".join(f"<script_{n}>\n{rows[tid, key[n]]['narration']}\n</script_{n}>" for n in "AB"))
        with claude_first.forced(True):
            by_claude = claude_first.ask(JUDGE, prompt, Pair, effort="medium", max_tokens=2_000)
        with claude_first.forced(False):
            by_gemini = free_llm.structured(JUDGE, prompt, Pair, role="checker", thinking="medium")
        for name, got in (("claude", by_claude), ("gemini", by_gemini)):
            if got is not None:
                said.append({"topic": tid, "judge": name, "A": got.a.model_dump(), "B": got.b.model_dump()})
    path = folder / "judged.json"
    path.write_text(json.dumps(said, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    return path


def _mean(values: list[float]) -> str:
    return f"{sum(values) / len(values):.2f}" if values else "-"


def reveal(folder: Path) -> str:
    """The table: each route's scores by each judge (you: scores.csv), its checks, price and time."""
    key = json.loads((folder / "key.json").read_text(encoding="utf-8"))
    rows = json.loads((folder / "rows.json").read_text(encoding="utf-8"))
    judged = folder / "judged.json"
    scores = [(s["judge"], key[s["topic"]][n], s[n]) for s in (
        json.loads(judged.read_text(encoding="utf-8")) if judged.is_file() else []) for n in "AB"]
    with (folder / "scores.csv").open(encoding="utf-8", newline="") as f:
        scores += [("you", key[r["topic"]][r["text"]], {k: float(r[k]) for k in SCORES})
                   for r in csv.DictReader(f) if all((r[k] or "").strip() for k in SCORES)]
    lines = [f"{'':24}" + "".join(f"{r:>15}" for r in ROUTES)]
    for who in ("you", "claude", "gemini"):
        lines += [f"{who + ': ' + k:24}" + "".join(
            f"{_mean([float(s[k]) for w, route, s in scores if (w, route) == (who, r)]):>15}" for r in ROUTES)
            for k in SCORES if any(w == who for w, _, _ in scores)]

    def of(route: str, what: str) -> list[float]:
        return [float(r[what]) for r in rows if r["route"] == route]
    lines += [f"{'passed its checks':24}" + "".join(
        f"{sum(r['route'] == route and not r['failed'] for r in rows):>13}/{len(of(route, 'usd'))}"
        for route in ROUTES),
        *(f"{words:24}" + "".join(f"{_mean(of(route, what)):>15}" for route in ROUTES)
          for words, what in (("dollars a script", "usd"), ("seconds a script", "seconds")))]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Claude first against Gemini, on the same six topics.")
    parser.add_argument("what", choices=("run", "judge", "reveal"))
    parser.add_argument("--topics", default="", help=f"{TOPICS} topic ids, comma-separated")
    parser.add_argument("--max-usd", type=float, default=15.0)
    parser.add_argument("--yes", action="store_true", help="paid calls may be made")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.what == "reveal":
        print(reveal(latest()))
        return 0
    if why := refusal() or ("" if args.yes else "This makes paid calls: add --yes."):
        print(why)
        return 2
    print(run([t.strip() for t in args.topics.split(",") if t.strip()], args.max_usd) if args.what == "run"
          else judge(latest()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
