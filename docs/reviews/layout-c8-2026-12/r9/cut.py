"""r9 counter (re-reviewer's whole-versus-cut): an analyze2.py json -> exceptions (tip vis < 0.75 x base) and,
for each, whether the drawn footprint is WHOLE (drawn/label aspect within TOL, not touching the canvas edge)."""
import json, sys
TOL = float(sys.argv[2]) if len(sys.argv) > 2 else 0.06
d = json.load(open(sys.argv[1], encoding="utf-8"))
exc, cut_all = [], []
for k, v in sorted(d.items()):
    b, t = v.get("base") or {}, v.get("tip") or {}
    for key in sorted(set(b) | set(t)):
        if not t:
            continue
        rb, rt = b.get(key) or {}, t.get(key) or {}
        if rb.get("vis", 0) < 50:
            continue
        ratio = rt.get("vis", 0) / rb["vis"]
        a = rt.get("aspect_ratio")
        whole = a is not None and abs(a - 1) <= TOL and not rt.get("edge")
        bb = rt.get("bbox")
        size = None if not bb else [bb[2] - bb[0], bb[3] - bb[1]]
        row = (k, key, rb["vis"], rt.get("vis", 0), round(ratio, 3), a, rb.get("aspect_ratio"), size, "WHOLE" if whole else "CUT")
        if ratio < 0.75:
            exc.append(row)
        if not whole:
            cut_all.append(row)
print("exceptions (<0.75x):", len(exc), " cut among them:", sum(r[-1] == "CUT" for r in exc))
for r in exc: print("  ", r)
print("all cut at tip:", len(cut_all))
for r in cut_all: print("  ", r)
