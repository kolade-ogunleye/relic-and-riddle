"""python typecmp.py <base board> <tip board> <label>: every carousel slide (FB and IG): text boxes (layout record) in
y order, each box's largest ink-line run in the PNG (the type's drawn size). A slide is SMALLER when any box's
largest line run is more than 2 px under base's (same box order), MISMATCH when the box count differs."""
import json, sys
from pathlib import Path
import numpy as np
from PIL import Image
def runs(mask, minlen=3, gap=4):
    r, y, n = [], 0, len(mask)
    while y < n:
        if mask[y]:
            a = y
            while y < n and mask[y]: y += 1
            r.append([a, y])
        else: y += 1
    m = []
    for a, b in r:
        if m and a - m[-1][1] <= gap: m[-1][1] = b
        else: m.append([a, b])
    return [x for x in m if x[1] - x[0] >= minlen]
def measure(B):
    B = Path(B); L = json.loads((B / "surfaces.json").read_text(encoding="utf-8"))["layout_records"]; out = {}
    for k, v in sorted(L.items()):
        if not k.startswith("social__") or "story" in k or "carousel_slide" not in k: continue
        png = next((p for p in (B / "surfaces" / f"{k}.png", B / "cases" / f"{k}.png") if p.is_file()), None)
        if not png: continue
        a = np.asarray(Image.open(png).convert("RGB"), np.float32); bx = []
        for b in sorted(v.get("text_boxes", []), key=lambda b: (b[1], b[0])):
            x0, y0, x1, y1 = [int(round(t)) for t in b]
            if y1 - y0 < 10 or x1 - x0 < 10: continue
            Y0, Y1, X0, X1 = max(0, y0 - 6), min(a.shape[0], y1 + 6), max(0, x0 - 6), min(a.shape[1], x1 + 6)
            c = a[Y0:Y1, X0:X1]
            bg = np.median(np.concatenate([c[:3].reshape(-1, 3), c[-3:].reshape(-1, 3)]), axis=0)
            rr = runs((np.abs(c - bg).max(axis=2) > 60).mean(axis=1) > 0.004)
            bx.append({"y": y0, "w": x1 - x0, "run": max([q - p for p, q in rr] or [0]), "lines": len(rr)})
        out[k.replace("social__", "")] = {"boxes": bx, "edge": ((v.get("photo") or {}).get("out_box") or [None] * 4)[3]}
    return out
b, t = measure(sys.argv[1]), measure(sys.argv[2])
tot = {"fb": [0, 0, 0], "ig": [0, 0, 0]}; rows = []
for k in sorted(set(b) & set(t)):
    cp = "fb" if "fb_carousel" in k else "ig"; tot[cp][0] += 1
    bb, tb = b[k]["boxes"], t[k]["boxes"]
    if len(bb) != len(tb):
        tot[cp][2] += 1; rows.append(f"MISMATCH {k} {[x['run'] for x in bb]} -> {[x['run'] for x in tb]}"); continue
    sm = [(i, x["run"], y["run"]) for i, (x, y) in enumerate(zip(bb, tb)) if y["run"] < x["run"] - 2]
    ch = any(abs(x["run"] - y["run"]) > 2 or x["w"] != y["w"] or x["lines"] != y["lines"] for x, y in zip(bb, tb)) \
        or b[k]["edge"] != t[k]["edge"]
    if sm: tot[cp][1] += 1
    if sm or ch:
        rows.append(f"{'SMALLER ' if sm else 'changed '}{k}: edge {b[k]['edge']}->{t[k]['edge']} "
                    + " | ".join(f"run {x['run']}->{y['run']} w {x['w']}->{y['w']} ln {x['lines']}->{y['lines']}"
                                 for x, y in zip(bb, tb)))
print(f"## {sys.argv[3]}")
for r in rows: print(r)
for cp, (n, s, m) in tot.items(): print(f"{cp}: slides {n}, smaller {s}, box-count mismatch {m}")
