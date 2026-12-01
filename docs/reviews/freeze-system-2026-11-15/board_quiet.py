"""The quiet-machine gate before a board (stream perf P3, queue/RCA-evidence-2026-12-01 section 4 C).

A board's time follows the machine's: one 16:9 end-card ground cost 0.34 s on a quiet machine and 1.56 s while three
design streams ran (4.6x; the board took more than 2x as long). Before a board starts, this times a fixed background
build (the end card's 16:9 ground: two Lanczos camera pushes of a seeded 1920x1080 picture and the whole-frame float
blend, src.end_card's own _pushed) and refuses when it takes more than FACTOR x the quiet baseline.

    python board_quiet.py <tree> [--json out.json] [--baseline S] [--factor F]

Exit 0: quiet enough (go); 3: refused (too slow: the machine is busy or down-clocked); the line printed says which and
by how much. run_palette.sh runs it first; BOARD_QUIET=skip there starts the board anyway and says so in the log.

BASELINE_S and FACTOR are measured (docs/reviews/freeze-system-2026-11-15/quiet_baseline.json): the median of
BUILDS builds after one warm-up, on this workstation with no other render running.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

BASELINE_S = 0.0   # replaced by the measured quiet median (quiet_baseline.json)
FACTOR = 2.0       # lander ruling 2026-12-01: refuse above 2x the quiet baseline
BUILDS = 5
SIZE = (1920, 1080)


def fixture():
    """The fixed picture: seeded noise under a smooth gradient (a photo's texture and range), 1920x1080, and its
    softened copy, as end_card.frames builds them."""
    import numpy as np
    from PIL import Image, ImageFilter
    rng = np.random.default_rng(20261201)
    h, w = SIZE[1], SIZE[0]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    grad = np.stack([xx / w * 200, yy / h * 180, (xx + yy) / (w + h) * 160], axis=-1)
    arr = (grad + rng.normal(0, 28, (h, w, 3))).clip(0, 255).astype(np.uint8)
    base = Image.fromarray(arr)
    return base, base.filter(ImageFilter.GaussianBlur(14))


def build_once(base, soft, t: float):
    """One end-card ground at time t (end_card.frames' ground, on fixed weights)."""
    import numpy as np
    from PIL import Image

    from src import end_card
    w, h = SIZE
    z = end_card.landscape_zoom_at(t)
    im = end_card._pushed(base, z, w, h)
    sw = np.full((h, w, 1), 0.4, np.float32)
    im = im * (1 - sw) + end_card._pushed(soft, z, w, h) * sw
    dark = np.full((h, w, 1), 0.5, np.float32)
    ink = np.array((20, 18, 16), np.float32)
    return Image.fromarray((im * (1 - dark) + ink * dark).clip(0, 255).astype(np.uint8))


def measure(builds: int = BUILDS) -> dict:
    """The median of `builds` timed ground builds after one warm-up, and each build's seconds."""
    base, soft = fixture()
    build_once(base, soft, 0.0)
    took = []
    for k in range(builds):
        t0 = time.perf_counter()
        build_once(base, soft, 1.0 + k / 30)
        took.append(time.perf_counter() - t0)
    return {"median_s": round(statistics.median(took), 4), "builds_s": [round(x, 4) for x in took]}


def verdict(median_s: float, baseline_s: float, factor: float) -> tuple[bool, str]:
    """(go, the line to print): refused when the build takes more than factor x the quiet baseline."""
    if baseline_s <= 0:
        return False, "board_quiet: no measured quiet baseline: refused"
    ratio = median_s / baseline_s
    line = (f"board_quiet: one ground {median_s:.3f} s, quiet baseline {baseline_s:.3f} s: {ratio:.2f}x "
            f"(refuse above {factor:.1f}x)")
    return ratio <= factor, line + (": go" if ratio <= factor else ": REFUSED, the machine is busy or down-clocked")


def stored_baseline() -> tuple[float, float]:
    """(baseline_s, factor) from quiet_baseline.json beside this file, else the module's constants."""
    p = Path(__file__).resolve().parent / "quiet_baseline.json"
    if p.is_file():
        rec = json.loads(p.read_text(encoding="utf-8"))
        return float(rec["baseline_s"]), float(rec.get("factor", FACTOR))
    return BASELINE_S, FACTOR


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("tree", type=Path)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--baseline", type=float)
    ap.add_argument("--factor", type=float)
    ap.add_argument("--builds", type=int, default=BUILDS)
    ap.add_argument("--record", action="store_true", help="on a quiet machine (no other render, no design stream): "
                    "store this measurement as the baseline (quiet_baseline.json)")
    a = ap.parse_args()
    sys.path.insert(0, str(a.tree.resolve()))
    base_s, factor = stored_baseline()
    base_s = a.baseline if a.baseline is not None else base_s
    factor = a.factor if a.factor is not None else factor
    rec = measure(a.builds)
    if a.record:
        p = Path(__file__).resolve().parent / "quiet_baseline.json"
        p.write_text(json.dumps({"baseline_s": rec["median_s"], "factor": factor, "builds_s": rec["builds_s"],
                                 "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "how": "board_quiet.py --record"},
                                indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"board_quiet: baseline recorded: {rec['median_s']:.3f} s", flush=True)
        return 0
    go, line = verdict(rec["median_s"], base_s, factor)
    print(line, flush=True)
    if a.json:
        a.json.write_text(json.dumps({**rec, "baseline_s": base_s, "factor": factor, "go": go,
                                      "at": time.strftime("%Y-%m-%dT%H:%M:%S")}, indent=1),
                          encoding="utf-8", newline="\n")
    return 0 if go else 3


if __name__ == "__main__":
    raise SystemExit(main())
