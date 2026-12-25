"""The order the queue would be made and posted in after the install, at one and at up to two Reels a day: the real
selection, planned days, booking, sensitive spacing and second-episode choice (rc92-cadence's Sim) on a frozen clock,
from the shipped bank and the topics production had queued as development last saw them. Stand-ins: whether a topic's
pictures and facts are found (FOUND of them, drawn by seed), the making, your decision an hour later, every upload.
Nothing is sent.

    python docs/reviews/rc92-topics-2026-12-25/order.py [days]
"""
from __future__ import annotations

import importlib
import json
import logging
import random
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "docs/reviews/rc92-cadence-2026-12-25")]
sim_module = importlib.import_module("simulate")   # the four weeks of rc92-cadence

NEW_AT = "2026-12-25"
FOUND = 0.8   # of the topics looked for, how many reach nine usable pictures and six proven facts (an assumption)
# Queued on production, as development's records of 21 to 24 December show: shipped topics, then the host's own (their
# region and sensitivity were never assessed there, so they count as sensitive).
SHIPPED = ["angkor", "lalibela", "nan_madol", "odessa_catacombs", "palenque", "unfinished_obelisk_aswan",
           "amber_room_heist"]
HOST = {"nebra_sky_disc_star_map": "The Nebra Sky Disc", "caligula_lake_nemi_ships": "Caligula's Lake Nemi Mega-Ships",
        "chand_baori_inverted_stepwell": "Chand Baori", "gate_of_pluto_hierapolis": "The Gate of Pluto at Hierapolis",
        "rust_proof_iron_pillar_of_delhi": "The Iron Pillar of Delhi", "baiae_sunken_roman_resort": "Baiae",
        "tunnel_of_eupalinos": "The Tunnel of Eupalinos", "monte_testaccio": "Monte Testaccio",
        "longyou_caves": "The Longyou Caves", "sanxingdui_bronzes": "The Sanxingdui Bronzes"}


def queue(assessed=False):
    bank = json.loads((ROOT / "data/topics/topic_bank.json").read_text(encoding="utf-8"))["topics"]
    new = [t for t in bank if (t.get("added") or {}).get("at") == NEW_AT]
    old = [t for t in bank if t["id"] in SHIPPED]
    host = [{"id": i, "title": title, "sub_theme": f"Host theme {n}", "hook": "Why was it built?", "location": {},
             "key_facts": ["a", "b", "c", "d", "e"], "sources": [{"url": "https://source.example/record"}],
             "region_group": "unclassified",
             "sensitivity": [] if assessed else ["Editorial sensitivity assessment pending"]}
            for n, (i, title) in enumerate(HOST.items())]
    return old + new + host   # the host's own topics come after the shipped ones, as read_bank gives them


class Order(sim_module.Sim):
    """Sim with this queue, prepared by the night's own shares and order. `assessed`: the host's own topics judged
    not sensitive."""

    def __init__(self, work, seed=1, assessed=False, **kw):
        topics = queue(assessed)
        sim_module.topics = lambda n, sensitive: topics
        super().__init__(work, ready=0, **kw)
        from src import anniversaries, topic_intake as ti
        self.an, self.ti = anniversaries, ti
        anniversaries.datetime = sim_module.Clock
        rng = random.Random(seed)
        self.found = {t["id"]: rng.random() < FOUND for t in topics}
        self.pictures, self.looked = set(), set()

        def state(t, *a, **k):
            tid = t["id"]
            if tid in self.pool:
                return ti.Intake(ti.DATED if anniversaries.kept_for(t) else ti.IN)
            return ti.Intake(ti.FACTS if tid in self.pictures else ti.SHORT if tid in self.looked else ti.UNMEASURED)
        ti.state, ti.states = state, lambda ts, *a: {t["id"]: state(t) for t in ts}
        self.nights = []
        cadence = self.cadence

        class Counted:   # the nightly pass prepares, then counts (main._prebuild_fact_sheets); the run is given no
            def __getattr__(_self, name):   # topic kept for its day (topic_intake.for_today)
                return getattr(cadence, name)

            def check(_self, db, notify):
                self.night()
                cadence.check(db, notify)
        self.cadence = Counted()
        ranked = self.db.ranked_topics
        self.db.ranked_topics = lambda *a, **k: ti.for_today(ranked(*a, **k))

    def night(self):
        """The searches and sheets of one night, in topic_intake's and main's order."""
        ti, an = self.ti, self.an
        waiting = [t for t in self.db.list_all_topics() if t["status"] == "queued" and t["id"] not in self.pool]
        ready = sum(ti.state(t).ready for t in self.db.list_all_topics() if t["status"] == "queued")
        fill = ti.filling(ready)
        day = an.today()

        def order(t):
            soon = an.near(t, day, ti.ANNIVERSARY_DAYS)
            return (99 if soon is None else soon, an.kept_for(t, day) is not None and soon is None)
        for t in sorted((t for t in waiting if t["id"] not in self.looked), key=order)[
                :ti.FILL_SEARCHES if fill else ti.SEARCHES_PER_NIGHT]:
            self.looked.add(t["id"])
            if self.found[t["id"]]:
                self.pictures.add(t["id"])
        sheets = min(ti.FILL_SHEETS, ti.FILL_UNTIL - ready) if fill else ti.SHEETS_PER_NIGHT
        for t in sorted((t for t in waiting if t["id"] in self.pictures), key=order)[:sheets]:
            self.pool.add(t["id"])
        self.nights.append((day, ready))


def main(days=60):
    logging.disable(logging.WARNING)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
        for name, kw in (("One Reel a day", {"one": True}), ("Up to two Reels a day", {}),
                         ("Up to two a day, the host's ten topics assessed as not sensitive", {"assessed": True})):
            sim_module.START = datetime(2026, 12, 28, 0, 0, tzinfo=sim_module.ABT)
            sim = Order(Path(work) / "s", days=days, **kw).run()
            info = {t["id"]: t for t in sim.db.list_all_topics()}
            made = {r["run"]: r for r in sim.runs}
            print(f"\n### {name}\n\n| Posts (ET) | Topic | Region | Sensitive | Made | Planned day |\n"
                  "|---|---|---|---|---|---|")
            for run, at in sorted(sim.reels.items(), key=lambda r: r[1]):
                t, et = info[made[run]["topic"]], at.astimezone(sim_module.ET)
                new = "**" if (t.get("added") or {}).get("at") == NEW_AT else ""
                planned = (t.get("season") or {}).get("why", "")
                print(f"| {et:%a %d %b %H:%M} | {new}{t['title']}{new} | {t['region_group']} | "
                      f"{'yes' if t['sensitivity'] else ''} | {made[run]['from']:%d %b} | {planned} |")
            print("\nReady topics each night: " + ", ".join(f"{d:%d %b} {n}" for d, n in sim.nights[:14]))
            print("Said: " + ("; ".join(sim.numbers()["changes"]) or "nothing")
                  + ". Wrong: " + ("; ".join(sim.problems()) or "nothing") + ".")
            sim.close()


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 60)
