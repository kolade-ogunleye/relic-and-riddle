"""rc85 cuts at line start: on real narrations, how many cuts land after the first word of the line they open once a
graphic beat too short to read has been fitted (scene_planner.fit_graphic_beats), before (rc84, acc59587) and after.

Usage: python measure.py <repo root> <words.json> [<words.json> ...]. Prints JSON and writes measurements.json here.

Each words.json is a run's word timeline (the production Borobudur run 58's, and every development run's). Its beats
are made as the pipeline makes them (segment_beats); each beat in turn is a graphic short by each of SHORTS seconds
(graphic_timing.short_by stubbed), the shots around it photos; late_cuts (scene_planner, rc85) counts the cuts after
their line's first word. "before" runs rc84's fit_graphic_beats, loaded from git (acc59587:src/scene_planner.py)."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHORTS = (0.1, 0.27, 0.5, 1.0, 1.5)   # 0.27 s: the Borobudur map's shortfall on its 2.64 s beat (dev record)


def main(root: Path, files: list[Path]) -> dict:
    sys.path.insert(0, str(root))
    from src import graphic_timing, scene_planner
    old_text = subprocess.run(["git", "-C", str(root), "show", "acc59587:src/scene_planner.py"], check=True,
                              capture_output=True, text=True, encoding="utf-8").stdout
    spec = importlib.util.spec_from_loader("src._rc84_scene_planner", loader=None)
    old = importlib.util.module_from_spec(spec)
    old.__package__ = "src"
    exec(compile(old_text, "rc84 scene_planner", "exec"), old.__dict__)
    out = {"narrations": 0, "graphic_placements": 0}
    tally = {"before": {"late_cuts": 0, "placements_with_a_late_cut": 0, "max_late_s": 0.0},
             "after": {"late_cuts": 0, "placements_with_a_late_cut": 0, "max_late_s": 0.0}}
    borobudur = {}
    for f in files:
        words = json.loads(Path(f).read_text(encoding="utf-8"))
        if not words:
            continue
        out["narrations"] += 1
        total = float(words[-1]["start"]) + float(words[-1].get("dur", 0.0)) + 0.3
        beats = scene_planner.segment_beats(words, total)
        for k in range(len(beats)):
            scenes = [Path(f"graphic_{j}.mp4" if j == k else f"photo_{j}.jpg") for j in range(len(beats))]
            durations = [b["end"] - b["start"] for b in beats]
            for short in SHORTS:
                out["graphic_placements"] += 1
                graphic_timing.short_by = lambda clip, seconds, d=durations[k], s=short: max(0.0, d + s - seconds)
                for name, mod in (("before", old), ("after", scene_planner)):
                    nb, nd, _moves = mod.fit_graphic_beats(beats, scenes, durations, words)
                    late = scene_planner.late_cuts(nb, nd, words)
                    t = tally[name]
                    t["late_cuts"] += len(late)
                    t["placements_with_a_late_cut"] += bool(late)
                    t["max_late_s"] = max([t["max_late_s"], *(r["late_s"] for r in late)])
                    for m in _moves:
                        t.setdefault("moves", {}).setdefault(m["cut"], 0)
                        t["moves"][m["cut"]] += 1
                    left = sum(m["short_s"] for m in _moves if m["cut"] == "kept")
                    t["placements_still_short"] = t.get("placements_still_short", 0) + (left > 1e-6)
                    t["shortfall_left_s"] = round(t.get("shortfall_left_s", 0.0) + left, 3)
                    t["shortfall_asked_s"] = round(t.get("shortfall_asked_s", 0.0) + short, 3)
                    if "borobudur58" in Path(f).name and k == 1 and short == 0.27:
                        borobudur[name] = {"cuts": [round(sum(nd[:j + 1]), 3) for j in range(3)], "late": late}
    out.update(tally)
    out["borobudur58_map_beat_short_0.27"] = borobudur
    return out


if __name__ == "__main__":
    result = main(Path(sys.argv[1]).resolve(), [Path(a) for a in sys.argv[2:]])
    text = json.dumps(result, indent=1)
    print(text)
    (HERE / "measurements.json").write_bytes((text + "\n").encode("utf-8"))
