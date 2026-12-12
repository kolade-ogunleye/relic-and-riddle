"""A builder's owned surfaces, drawn as the board draws them (stream perf P4, queue/RCA-evidence-2026-12-01 section 5).

    python owned_jobs.py <tree> <dev checkout> <out> --jobs <file> [--brand default|second|second-colours]
                         [--timings <a board's surfaces.json>] [--workers 2] [--factor 3]

Run directly, render_surfaces.py cannot import board_motion: the loop bridges are then not laddered, a different
picture from the board's. This entry point starts each job as board.py does (run_surfaces.py: the board's
tools on the path, the exact memo, the input record; the same arguments, environment and working directory), one
process per job, `workers` at a time, longest first, so a builder's evidence is the board's pictures.

Each job's expected time is its seconds in --timings (the last board's surfaces.json; else the per-kind default),
printed before it starts; a job that runs past `factor` x that is stopped (its process tree) and reported as timed
out, never a silent 20-minute "hang". No faulthandler watchdog (it crashed renders: RCA section 2, item 4).
Writes <out>/surfaces/ (the kept files), <out>/surfaces.json (merged as the board merges) and <out>/owned.json (each
job's expected, actual and outcome). Exit 0 when every job finished, 4 when any timed out or failed.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
MIN_TIMEOUT_S = 180.0   # a short job's floor (imports alone take ~25 s on a busy machine)
KILL_WAIT_S = 30.0      # each wait while a job past its limit is stopped


def kill_tree(p: subprocess.Popen) -> bool:
    """Stop a render and every process it started; whether the render is gone. On Windows taskkill ends the tree;
    should it fail, or not return (it asks WMI, which a loaded machine answers late), the render itself is killed."""
    if sys.platform == "win32":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=KILL_WAIT_S)
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            p.wait(timeout=KILL_WAIT_S)
        except subprocess.TimeoutExpired:
            pass
    if p.poll() is None:
        try:
            p.kill()
        except OSError:   # it ended between the check and the kill
            pass
    try:
        p.wait(timeout=KILL_WAIT_S)
    except subprocess.TimeoutExpired:
        pass
    return p.poll() is not None


def expected(names: list[str], timings: Path | None) -> dict[str, float]:
    import board
    prior = {}
    if timings and timings.is_file():
        prior = json.loads(timings.read_text(encoding="utf-8")).get("seconds") or {}
    return {k: float(prior.get(k) or board.JOB_SECONDS.get(k.split(" ")[0], 60)) for k in names}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("tree", type=Path)
    ap.add_argument("dev", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--jobs", type=Path, required=True, help="render_surfaces.py job names, one per line")
    ap.add_argument("--brand", default="default", choices=("default", "second", "second-colours"))
    ap.add_argument("--timings", type=Path, help="the last board's surfaces.json (each job's seconds)")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--factor", type=float, default=3.0, help="a job is stopped past this x its expected seconds")
    ap.add_argument("--per-kind", type=int, default=2)
    a = ap.parse_args()
    tree, dev, out = a.tree.resolve(), a.dev.resolve(), a.out.resolve()
    sys.path.insert(0, str(HERE))
    import board
    names = [n.strip() for n in a.jobs.read_text(encoding="utf-8").splitlines() if n.strip()]
    est = expected(names, a.timings.resolve() if a.timings else None)
    base, common = board.surfaces_cmd(HERE, tree, dev, a.per_kind, a.brand)
    (out / "surfaces").mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="owned-", dir=str(out)))
    env = dict(os.environ, FONT_SIZE="80", PYTHONIOENCODING="utf-8", RR_FIXTURE_REPO=str(dev), BOARD_DEPS="0")
    todo = sorted(names, key=lambda k: (-est[k], names.index(k)))
    total = sum(est.values())
    print(f"owned_jobs: {len(names)} jobs, expected {total:.0f} s of work ({total / max(1, min(a.workers, len(names))) / 60:.1f}"
          f" min at {a.workers} workers on a quiet machine), each stopped past {a.factor:g}x its expected time",
          flush=True)
    rec: dict[str, dict] = {}
    lock = threading.Lock()

    def run_one(name: str) -> None:
        k = names.index(name)
        limit = max(MIN_TIMEOUT_S, a.factor * est[name])
        (tmp / f"job{k}.jobs").write_text(f"{name}\n", encoding="utf-8", newline="\n")
        print(f"owned_jobs: start {name!r}: expected {est[name]:.0f} s, stopped at {limit:.0f} s", flush=True)
        t0 = time.perf_counter()
        with open(tmp / f"job{k}.log", "w", encoding="utf-8") as log:
            p = subprocess.Popen(base + [str(tmp / f"job{k}.json"), "--keep", str(out / "surfaces")] + common
                                 + ["--jobs", str(tmp / f"job{k}.jobs")], stdout=log, stderr=subprocess.STDOUT,
                                 env=env, cwd=str(tree))
            try:
                rc = p.wait(timeout=limit)
                outcome = "ok" if rc == 0 else f"failed ({rc})"
            except subprocess.TimeoutExpired:
                stopped = kill_tree(p)
                outcome = (f"timed out at {limit:.0f} s ({a.factor:g}x expected)"
                           + ("" if stopped else "; NOT stopped: its process is still running"))
        took = round(time.perf_counter() - t0, 1)
        with lock:
            rec[name] = {"expected_s": est[name], "seconds": took, "outcome": outcome, "log": str(tmp / f"job{k}.log")}
        print(f"owned_jobs: {outcome} {name!r}: {took:.0f} s (expected {est[name]:.0f} s)", flush=True)

    def worker() -> None:
        while True:
            with lock:
                if not todo:
                    return
                name = todo.pop(0)
            run_one(name)
    t_all = time.perf_counter()
    threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, min(a.workers, len(names))))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    parts = [json.loads((tmp / f"job{names.index(n)}.json").read_text(encoding="utf-8")) for n in names
             if rec.get(n, {}).get("outcome") == "ok" and (tmp / f"job{names.index(n)}.json").is_file()]
    merge_error = None
    if parts:
        try:   # the board's merge: a tree that changed under the run (src_sha256 differs) is refused, and said
            merged = board.merge_shards(parts)
            (out / "surfaces.json").write_text(json.dumps(merged, indent=1, sort_keys=True), encoding="utf-8",
                                               newline="\n")
        except RuntimeError as e:
            merge_error = f"{e} (each job's record stays in {tmp})"
            print(f"owned_jobs: NOT MERGED: {merge_error}", flush=True)
    bad = [n for n in names if rec.get(n, {}).get("outcome") != "ok"]
    summary = {"tree": str(tree), "brand": a.brand, "workers": a.workers, "factor": a.factor,
               "wall_s": round(time.perf_counter() - t_all, 1), "jobs": rec, "not_ok": bad,
               "merge_error": merge_error}
    (out / "owned.json").write_text(json.dumps(summary, indent=1), encoding="utf-8", newline="\n")
    print(f"owned_jobs: {len(names) - len(bad)} of {len(names)} jobs ok in {summary['wall_s']:.0f} s"
          + (f"; NOT OK: {bad}" if bad else ""), flush=True)
    return 4 if bad or merge_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
