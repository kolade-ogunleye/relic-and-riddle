"""Layout c8 round 3, rulings L1 and R1d: build data/subject_agreement.json from CACHED outputs (no model or API call)
and measure every named agreement rule (src.subject_region.AGREEMENT_RULES) on the labelled set.

  python docs/reviews/layout-c8-2026-12/l1_agreement.py <gemini answers.json> <gdino dets.json> <claude state.json> [--write]

gemini answers: the R1 measurement's answers (scratch r1v/answers.json, keyed by label id); gdino dets: cycle-6
Grounding DINO tiny outputs (keyed by sha256, detections sorted by score); claude state: the R1c evaluation's answers
(scratch claude-subject/state.json, "medium", keyed "<id>:<kind>"; a scene answer is the whole picture, as there).
Sources: "vision" (Gemini, unpadded), "dino" (union of the boxes scoring >= 0.3, as the R1c evaluation), "dino_top" (the
top box), "claude". contains = cover(label, box) >= 0.85, wrong = cover < 0.5 (R1's test); a trusted box covering
FRAME_COVER_MAX of the picture or more is not trusted (R1d). Coverage is over the 93 labelled objects.
These rules were all chosen on this set: none is adopted until the R1d holdout confirms one.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from src import subject_region as sr  # noqa: E402

LABELS = ROOT / "docs/reviews/freeze-system-2026-11-15/corpus/subject/subject_labels.json"
HOLD = Path("C:/tmp/qf-scratch-c8/claude-subject/holdout")


def area(b): return max(0, b[2] - b[0]) * max(0, b[3] - b[1])
def inter(a, b): return area([max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])])
def cover(gt, p): return inter(gt, p) / max(1e-9, area(gt))
def clip(b): return [round(min(1.0, max(0.0, float(x))), 4) for x in b]   # DINO can overshoot the edge by ~1e-3


def union(bs): return [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)]


def main(ans_path, det_path, claude_path, write):
    labels = json.load(open(LABELS))
    ans = json.load(open(ans_path))["answers"]
    dets = json.load(open(det_path))
    cl = json.load(open(claude_path))["answers"].get("medium", {})
    photos = {}
    for l in labels:
        boxes = {}
        a = ans.get(l["id"])
        if a:
            v = sr.vision_answer_box(SimpleNamespace(**a), 0.0)
            if v:
                boxes["vision"] = v
        d = (dets.get(l["sha256"]) or {}).get("dets")
        if d:
            boxes["dino_top"] = clip(d[0]["box"])
            boxes["dino"] = clip(union([x["box"] for x in d if x["score"] >= 0.3] or [d[0]["box"]]))
        c = cl.get(f"{l['id']}:{l['kind']}")
        if c and c.get("box_norm") is not None:
            boxes["claude"] = [0.0, 0.0, 1.0, 1.0] if c.get("is_scene") else clip(c["box_norm"])
        boxes = {k: b for k, b in boxes.items() if sr._valid(b)}
        if boxes:
            photos[l["sha256"]] = {"boxes": boxes, "name": l["name"]}
    # the holdout's cached outputs (Claude medium, DINO): the photographs only, never their labels (they stay the
    # holdout's, in queue/EVAL-claude-subject and the holdout folder)
    if HOLD.is_dir():
        hp = json.load(open(HOLD / "photos_holdout.json", encoding="utf-8"))
        hc = json.load(open(HOLD / "state.json"))["answers"].get("medium", {})
        hd = json.load(open(HOLD / "raw/gdino/dets.json"))
        for i, o in enumerate(hp):
            boxes = {}
            c = hc.get(f"H{i:02d}:object") or hc.get(f"H{i:02d}:scene")
            if c and c.get("box_norm") is not None:
                boxes["claude"] = [0.0, 0.0, 1.0, 1.0] if c.get("is_scene") else clip(c["box_norm"])
            d = (hd.get(o["sha256"]) or {}).get("dets")
            if d:
                boxes["dino_top"] = clip(d[0]["box"])
                boxes["dino"] = clip(union([x["box"] for x in d if x["score"] >= 0.3] or [d[0]["box"]]))
            boxes = {k: b for k, b in boxes.items() if sr._valid(b)}
            if boxes and o["sha256"] not in photos:
                photos[o["sha256"]] = {"boxes": boxes, "name": "holdout/" + Path(o["path"]).name}
    objs = [l for l in labels if l["kind"] == "object"]
    scenes = [l for l in labels if l["kind"] == "scene"]
    out = {"note": "rules measured on the 93-object set; the holdout ruling adopted claude_dino_union_pad0 "
                   "(holdout: 100 % contained, 0 wrong, 69 % coverage; queue/EVAL-claude-subject)",
           "adopted": sr.AGREEMENT_DEFAULT, "rules": {}}
    for name, rule in sr.AGREEMENT_RULES.items():
        rows, cut, sc = [], 0, 0
        for l in objs + scenes:
            p = photos.get(l["sha256"])
            got = sr.agreement(p["boxes"], rule) if p else None
            if got is None:
                continue
            if area(got["box"]) >= sr.FRAME_COVER_MAX:
                cut += l["kind"] == "object"
                continue
            if l["kind"] == "scene":
                sc += 1
                continue
            rows.append({"id": l["id"], "name": l["name"], "cover": round(cover(l["box"], got["box"]), 3),
                         "area": round(area(got["box"]), 3)})
        n = len(rows)
        out["rules"][name] = {
            "rule": rule, "objects": len(objs), "trusted": n, "coverage_%": round(100 * n / len(objs), 1),
            "contained": sum(r["cover"] >= 0.85 for r in rows),
            "contained_%": round(100 * sum(r["cover"] >= 0.85 for r in rows) / max(1, n), 1),
            "wrong": sum(r["cover"] < 0.5 for r in rows), "objects_zoned_by_frame_cover": cut,
            "scenes_trusted_under_frame_cover": sc,
            "misses": [r for r in rows if r["cover"] < 0.85]}
        r_ = out["rules"][name]
        print(f"{name:32s} trusted {n:2d} ({r_['coverage_%']:5.1f} %) contained {r_['contained_%']:5.1f} % "
              f"wrong {r_['wrong']} zoned>=0.9 {cut} scenes<0.9 {sc}")
    if write:
        store = {"version": 2, "description": "Cached subject boxes by photograph sha256 and source (vision = Gemini, "
                 "dino = Grounding DINO union of boxes >= 0.3, dino_top, claude); src.subject_region applies the "
                 "configured agreement rule (rulings L1, R1d; none by default).",
                 "photos": dict(sorted(photos.items()))}
        with open(ROOT / sr.AGREEMENT_FILE, "w", encoding="utf-8", newline="\n") as f:
            json.dump(store, f, indent=1)
            f.write("\n")
        with open(Path(__file__).with_name("l1_agreement.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(out, f, indent=1)
            f.write("\n")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3], "--write" in sys.argv)
