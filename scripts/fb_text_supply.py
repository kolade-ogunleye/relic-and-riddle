"""How many Facebook text posts and photo cards the published episodes give, and for how long: a simulation with the
bot's own selection (src/fb_text_supply.py, src/fb_photo_card.py) on the fact sheets in data/, in a database of its own.
No model is asked and nothing is written but the report: a post counts when its facts are found, before the writer and
the checks see it.

    python scripts/fb_text_supply.py --runs <folder of run_* folders> --topics a,b,c [--assets <folder>] [--start DATE]

--runs    the episodes' own scripts (run_<topic>_<n>/verified_script.json; the newest of a topic counts): what their
          Reel and carousel said is not told again. A topic without one counts as if its Reel had said nothing
--assets  the licensed photo pools (<topic>/credits.json): with it the weekend's photo cards are counted too
--dates   with the calendar of history dates (src/history_dates.py)

A topic whose sheet the bot would not use (none, or one of older rules, which it researches again first) gives nothing.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def scripts_of(folder: Path | None) -> dict[str, tuple[str, dict]]:
    """{topic: (run id, its script)} of the newest run of each topic under `folder`."""
    out: dict[str, tuple[str, dict]] = {}
    for path in sorted(folder.glob("run_*/verified_script.json"), key=lambda p: p.parent.name) if folder else []:
        topic = re.sub(r"^run_|_\d+$", "", path.parent.name)
        out[topic] = (path.parent.name, json.loads(path.read_text(encoding="utf-8")))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=Path)
    ap.add_argument("--topics", required=True)
    ap.add_argument("--assets", type=Path)
    ap.add_argument("--start", type=date.fromisoformat, default=date(2027, 1, 3), help="a Sunday")
    ap.add_argument("--weeks", type=int, default=12)
    ap.add_argument("--dates", action="store_true")
    args = ap.parse_args()
    topics = [t.strip() for t in args.topics.split(",") if t.strip()]
    from src import config, content_ledger, fact_sheet, history_dates, post_schedule
    from src import fb_photo_card as pc, fb_text_post as ft, fb_text_supply as supply
    from src.db import PipelineDatabase
    config.FB_TEXT_POST_DAYS = ["mon:f1", "tue:f5", "wed:f3", "thu:f4", "fri:f2"]
    config.CAROUSEL_DAYS, config.FACEBOOK_CAROUSEL_DAYS = [], None
    if args.assets:
        config.ASSETS_DIR, config.OUTPUT_DIR = args.assets, args.runs or config.OUTPUT_DIR
    if not args.dates:
        history_dates.FILE = Path(os.devnull) / "none"
    said = scripts_of(args.runs)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = PipelineDatabase(Path(tmp) / "supply.db")
        with db._conn() as conn:
            for t in topics:
                known = fact_sheet.topic_record(t) or {}
                conn.execute("INSERT OR REPLACE INTO topics (id, title, editorial_json, status) VALUES (?, ?, ?, "
                             "'published')", (t, known.get("title") or t.replace("_", " "), json.dumps(
                                 {k: known[k] for k in ("sensitivity", "hold") if k in known})))
        for n, t in enumerate(topics):
            run_id, script = said.get(t, (f"run_{t}_0", {}))
            db.create_run(run_id, t)
            db.update_run(run_id, "published", script_payload={**script, "topic_id": t})
            with db._conn() as conn:
                conn.execute("UPDATE runs SET created_at = ?, updated_at = ? WHERE run_id = ?",
                             (*[f"2026-12-{n + 1:02d}T00:00:00+00:00"] * 2, run_id))
        sheets = {t: supply.sheet_of(t) for t in topics}
        supply.sheet_of = lambda topic: sheets.get(topic) or {}
        refused = [t for t in topics if not sheets[t].get("facts")]
        print(f"{len(refused)} topics without a sheet the bot uses: {', '.join(refused) or 'none'}")
        total = sum(len(s.get("facts") or []) for s in sheets.values())
        spare = {t: len(sheets[t].get("facts") or []) - len(ft.run_used(
            db.get_run(said.get(t, (f"run_{t}_0",))[0]) or {}, sheets[t])) for t in topics}
        print(f"{len(topics)} topics, {total} facts, {sum(spare.values())} not said by their Reel or carousel")
        for t in topics:
            print(f"  {t}: {spare[t]} of {len(sheets[t].get('facts') or [])}")
        day = args.start + timedelta(days=1)
        for code in ("F1", "F2", "F3", "F4"):   # each format alone, one post a topic
            print(f"{ft.FORMATS[code].name}: {sum(_gives(db, ft, supply, t, sheets[t], code, day) for t in topics)} of "
                  f"{len(topics)} topics give one now")

        def book(slot: datetime, kind: str, sel: ft.Selection) -> None:
            detail = {"slot": slot.isoformat(), "format": sel.format.code, "run_id": sel.run_id,
                      "topic_id": sel.topic_id, "facts": sel.facts, "text": "", "sensitive": sel.sensitive,
                      "subject": (sel.entry or {}).get("subject")}
            pid = db.add_scheduled_post(sel.run_id, kind, slot.isoformat(), [], status="published", detail=detail)
            content_ledger.record(db, content_ledger.PostPlan(
                sel.topic_id, kind, ["facebook"], sel.run_id, [f["statement"] for f in sel.facts],
                post_key=f"p{pid}"), "published", at=slot)
        looked: dict[str, list] = {}   # a pool is read once; a photograph a card has shown is not shown again
        shown: set[str] = set()
        read = pc.fitting_photos

        def fitting(db_, run, topic: str) -> tuple[list, list]:
            if topic not in looked:
                looked[topic] = read(db_, run, topic)[0]
                print(f"  {topic}: {len(looked[topic])} photographs a card may show", flush=True)
            return [p for p in looked[topic] if p["path"] not in shown], []
        pc.fitting_photos = fitting
        counts: Counter = Counter()
        full = None
        for week in range(args.weeks):
            now = datetime.combine(args.start + timedelta(days=7 * week), datetime.min.time(), post_schedule.tz()
                                   ).replace(hour=9)
            end, line = now + timedelta(days=7, hours=14), {}
            if args.assets:   # first: a card needs a photograph of its fact, so it is the scarcest
                for slot, offer in pc.offers(db, now, end):
                    if offer:
                        shown.add(offer[0].photo["path"])
                        book(slot, pc.KIND, offer[0].sel)
                    line[slot] = "P1" if offer else "-"
            for slot, offer in ft.offers(db, now, end):
                if offer:
                    book(slot, ft.KIND, offer[0])
                line[slot] = offer[0].format.code if offer else "-"
            counts.update(v for v in line.values())
            filled = sum(v != "-" for v in line.values())
            print(f"week {week + 1} from {now:%d %b}: {filled} of 7 days: " + " ".join(
                f"{s:%a} {line[s]}" for s in sorted(line)))
            if full is None and "-" in line.values():
                full = week
            if set(line.values()) == {"-"}:
                break
        made = {c: n for c, n in counts.items() if c != "-"}
        print("in all:", ", ".join(f"{ft.ALL_FORMATS[c].name} {n}" for c, n in sorted(made.items())),
              f"= {sum(made.values())} posts;", "no empty day in", full if full is not None else args.weeks, "weeks")
    return 0


def _gives(db, ft, supply, topic: str, sheet: dict, code: str, day: date) -> bool:
    e = next(e for e in supply.episodes(db) if e.topic_id == topic)
    return bool(sheet.get("facts") and ft.select(db, e.run, sheet, ft.FORMATS[code],
                                                 used=supply.used_ids(db, e, sheet, [], day)))


if __name__ == "__main__":
    raise SystemExit(main())
