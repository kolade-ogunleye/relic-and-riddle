"""rc86: the QF-73b measure with its taps working, and its Post anyway replies counted over more seeds.

    python docs/reviews/rc86-carousel-2026-12-20/qf73b_replies.py <repo root> <work folder> [seeds]

Runs docs/reviews/quality-fixes-2026-11/QF-73b/measure.py's `simulate` of <repo root> (this branch, or a clean
checkout of its base), unchanged, for seeds 0..n-1 (default 20; 4 gives that measure's own seeds) in its two tapping
modes, "taps" and "held" (`tapping_modes_all_seeds`), and its own twelve scenarios (seeds 0-3, three modes:
`twelve_scenarios`, the sums its `total` gives). Two things are set right here, at run time, on either tree:
  - that measure taps buttons whose data starts "carspace:"; since TG-G2 (QF-167) the notice's button is
    "carspaceask:" (it opens the question), so as it stands the measure taps nothing in either mode, on the base too
    (taps 0; posted 113 on the base, where its after.json says 118). Here the notice's button reads "carspace:" again;
  - it taps every offer of one pass at the same instant of its frozen clock; two choices recorded at one instant
    have no order (the earlier choice goes first), which the bot's own clock never gives. Here each tap comes one
    second after the one before.
With both the base gives that folder's after.json exactly (posted 118, taps 94, replies not kept 0).
A reply is counted when it says "posts at <slot>" and kept when the carousel posted at the slot it named (stricter
than the measure, which also keeps a reply that said spacing still applies when a spacing notice followed;
`measure_replies_not_kept` is the measure's own count). One that was not kept is listed, with whether it said
spacing still applies and whether a later Post anyway reply said that this carousel gives the slot up.
Same isolation as the measure: no network, no .env, fresh databases in the work folder.
"""
import html
import importlib.util
import json
import logging
import os
import shutil
import socket
import sys
from pathlib import Path


def main_cli():
    root, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    seeds = int(sys.argv[3]) if len(sys.argv) > 3 else 20
    sys.dont_write_bytecode = True
    os.environ["RELIC_IGNORE_ENV_FILE"] = str(root / ".env")
    sys.path.insert(0, str(root))
    os.chdir(root)

    def no_network(*args, **kwargs):
        raise OSError("rc86 measure: no network")
    socket.socket.connect = no_network
    socket.create_connection = no_network
    logging.disable(logging.CRITICAL)
    theirs = root / "docs" / "reviews" / "quality-fixes-2026-11" / "QF-73b" / "measure.py"
    spec = importlib.util.spec_from_file_location("qf73b_measure", theirs)
    measure = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(measure)
    from datetime import timedelta

    import main
    from src import post_schedule, posting_view
    from src.db import PipelineDatabase

    offered = posting_view.spacing_buttons

    def tappable(*args, **kwargs):   # the data the measure taps
        return [[{**b, "callback_data": b["callback_data"].replace("carspaceask:", "carspace:")} for b in row]
                for row in offered(*args, **kwargs)]
    posting_view.spacing_buttons = tappable

    taps, posted = [], {}
    anyway = main.PipelineCoordinator.post_carousel_anyway

    def recorded(self, post_id):
        run_id = next((p["run_id"] for p in self.db.list_scheduled_posts(("waiting",)) if p["id"] == int(post_id)), "")
        main.datetime.at += timedelta(seconds=1)   # the measure's frozen clock: no two taps at one instant
        reply = anyway(self, post_id)
        taps.append((int(post_id), str(reply), bool(getattr(reply, "done", False)),
                     html.escape(self.db.run_label(run_id)) if run_id else ""))
        return reply
    main.PipelineCoordinator.post_carousel_anyway = recorded
    update = PipelineDatabase.update_scheduled_post

    def noted(self, post_id, status, *args, **kwargs):
        if status == "published":   # the slot of the day it posted on (the measure's frozen clock)
            posted[post_id] = post_schedule.carousel_time(main.datetime.now(post_schedule.tz()).date())
        return update(self, post_id, status, *args, **kwargs)
    PipelineDatabase.update_scheduled_post = noted

    total = {"simulations": 0, "taps": 0, "posts_at": 0, "posts_at_not_kept": 0,
             "plan_vs_action": 0, "silent_expiries": 0, "same_reason_max": 0,
             "waiting_at_end": 0, "posted_against_spacing": 0, "posted": 0, "expired": 0, "measure_replies_not_kept": 0}
    # the measure's own twelve scenarios (its seeds, its three modes), summed as its `total` is
    twelve = dict.fromkeys(("scenarios", "posted", "slots", "plan_vs_action", "taps", "replies_done",
                            "replies_not_kept", "silent_expiries", "waiting_at_end", "posted_against_spacing"), 0)
    twelve["same_reason_max"] = 0
    broken = []
    for mode in measure.MODES:
        for seed in (measure.SEEDS if mode == "rolling" else range(seeds)):
            folder = work / f"{mode}-{seed}"
            shutil.rmtree(folder, ignore_errors=True)
            del taps[:]
            posted.clear()
            got = measure.simulate(seed, mode, folder)
            if seed in measure.SEEDS:
                twelve["scenarios"] += 1
                twelve["same_reason_max"] = max(twelve["same_reason_max"], got["same_reason_max"])
                for key in twelve:
                    twelve[key] += got[key] if key not in ("scenarios", "same_reason_max") else 0
            if mode == "rolling":
                continue
            total["simulations"] += 1
            for key in ("plan_vs_action", "silent_expiries", "waiting_at_end", "posted_against_spacing", "posted",
                        "expired"):
                total[key] += got[key]
            total["measure_replies_not_kept"] += got["replies_not_kept"]
            total["same_reason_max"] = max(total["same_reason_max"], got["same_reason_max"])
            total["taps"] += len(taps)
            for n, (pid, reply, done, label) in enumerate(taps):
                kind = "posts_at"
                if not done or "posts at" not in reply:
                    continue
                total[kind] += 1
                slot = posted.get(pid)
                if slot is not None and post_schedule.fmt(slot) in reply:
                    continue
                total[kind + "_not_kept"] += 1
                broken.append({
                    "mode": mode, "seed": seed, "carousel": pid, "kind": kind, "reply": reply,
                    "posted": post_schedule.fmt(slot) if slot else None,
                    "said_spacing_still_applies": "spacing still applies" in reply,
                    "a_later_reply_said_it_gives_the_slot_up": any(
                        d and p != pid and label and "gives up that slot" in r
                        and label in r.split("The carousel of")[-1] for p, r, d, _l in taps[n + 1:])})
    out = {"twelve_scenarios": twelve, "tapping_modes_all_seeds": total, "not_kept": broken}
    sys.stdout.buffer.write(json.dumps(out, indent=2, sort_keys=True).encode("utf-8") + b"\n")


if __name__ == "__main__":
    main_cli()
