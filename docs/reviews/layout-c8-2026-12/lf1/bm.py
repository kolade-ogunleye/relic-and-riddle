"""LF1 on the board (production's entry): python bm.py <board dir>  (base: the panel-10 early-read board A)"""
import json, sys
from pathlib import Path
import numpy as np
from PIL import Image
B = Path(sys.argv[1]); s = json.loads((B / "surfaces.json").read_text(encoding="utf-8"))
L = s["layout_records"]; om = s.get("surface_omissions") or {}
rows = {}
for k, v in sorted(L.items()):
    if not k.startswith("social__") or "story" in k:
        continue
    tb = [b for b in v.get("text_boxes", []) if b[1] > 250]
    ob = (v.get("photo") or {}).get("out_box")
    top = round(min(b[1] for b in tb)) if tb else None
    png = next((p for p in (B / "surfaces" / f"{k}.png", B / "cases" / f"{k}.png") if p.is_file()), None)
    hard = ink = None
    if png:
        a = np.asarray(Image.open(png).convert("L"), np.float32)
        fr = (np.abs(np.diff(a, axis=0)) > 30).mean(axis=1)
        hard = [y for y in range(40, 300) if fr[y] >= 0.8]
        rm = a.mean(axis=1); inkv = float(np.median(a[-20:])); y = 0
        while y < 900 and abs(rm[y] - inkv) < 6: y += 1
        ink = y
    rows[k] = {"edge": ob and round(ob[3]), "photo_top": ob and round(ob[1]), "top": top, "hard": hard, "ink_rows": ink}
    print(k.replace("social__", "")[:72], rows[k])
pairs = []
for k, v in rows.items():
    if "__carousel_carousel_slide_" in k:
        f = k.replace("__carousel_carousel_slide_", "__fb_carousel_slide_")
        if f in rows and v["edge"] and rows[f]["edge"] and v["top"] and rows[f]["top"]:
            pairs.append((k[-2:], k.split("__")[1][-10:], v["top"] - v["edge"], rows[f]["top"] - rows[f]["edge"]))
print("IG vs FB offset (type top - band edge):")
for p in pairs:
    print(" ", p, "diff", p[3] - p[2])
print("hard edges at window top (y<300):", sum(1 for v in rows.values() if v["hard"]))
for k, v in om.items():
    if "story" in k:
        print("STORY OMISSIONS", k, [r.get("rule", "")[:60] + " | " + r.get("omitted", "")[:50] for r in v])
