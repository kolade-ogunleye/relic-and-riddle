"""LF1 measures on one render dir (mk.py output): python an.py <dir> <out.json>
Per carousel / FB slide:
  band_edge   the photo zone's foot as drawn (zones.band_top; None when the slide is full bleed or draws no photo)
  stack_top   the stack's highest ink (text elements: kicker / heading / stat / body; masthead and credit excluded)
  band_top    the text band's top as the reader meets it: the band edge when the stack starts within GAP_OK px under
              it (the ruled pair), else the stack top (an empty ink band between photo foot and type is a free value)
  hard_edge   rows y in 40..900 where the luma step |row(y+1) - row(y)| > 30 across >= 80 % of the width, marker
              colours excluded (a photo window top drawn as a hard full-width edge)
  ink_band    the top rows' mean luma <= INK+6 over 0..y with a photo below (an empty ink band above a photo), the
              band's height when no masthead / text element lies in it
Story frames: zones.band_top and the copy budget record.
"""
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

d, out = Path(sys.argv[1]), Path(sys.argv[2])
TEXT = {"kicker", "heading", "body", "stat", "figure", "unit", "poll", "share", "question"}
GAP_OK = 64     # canvas px (48 design px at 1440): the ruled kicker sits 9 px under its band edge; debate 45, cover 56
res = {}
for j in sorted(d.glob("*.json")):
    info = json.loads(j.read_text(encoding="utf-8"))
    meta = info.get("meta") or {}
    stem = j.stem
    kind = info["kind"]
    row = {"kind": kind, "archetype": info.get("archetype"), "run": info["run"].split("_")[-1]}
    if kind == "story":
        z = meta.get("zones") or {}
        row.update(mode=z.get("mode"), band_edge=z.get("band_top"), copy_budget=(meta.get("copy_budget") or {}).get("body"))
        res[stem] = row
        continue
    z = meta.get("zones") or {}
    els = [e for e in info.get("elements") or [] if e.get("box") and e.get("name") not in ("header_brand", "photo_credit")]
    tops = [e["box"][1] for e in els if e["box"][1] > 300]
    stack_top = round(min(tops)) if tops else None
    edge = z.get("band_top") if z.get("mode") in ("zoned", "split") else None
    if edge is None and info.get("archetype") == "diagram":
        dg = meta.get("diagram") or {}
        edge = None
    band_top = edge if (edge is not None and stack_top is not None and 0 <= stack_top - edge <= GAP_OK) else stack_top
    a = np.asarray(Image.open(j.with_suffix(".png")).convert("RGB")).astype(np.int16)
    H, W = a.shape[:2]
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    marker = ((np.minimum(r, b) - g > 60) & (np.abs(r - b) < 60)) | ((np.minimum(g, b) - r > 60) & (np.abs(g - b) < 60))
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    step = np.abs(np.diff(luma, axis=0)) > 30
    ok = ~(marker[:-1] | marker[1:])
    frac = (step & ok).sum(axis=1) / np.maximum(1, ok.sum(axis=1))
    hard = [int(y) for y in range(40, min(900, H - 1)) if frac[y] >= 0.8]
    # empty ink band: rows from the top whose mean luma stays at the ink ground, then a photo (row mean far above)
    rowm = luma.mean(axis=1)
    ink = float(np.median(luma[-20:, :]))
    yb = 0
    while yb < H // 2 and abs(rowm[yb] - ink) < 6:
        yb += 1
    has_mast = (meta.get("masthead") or {}).get("shown")
    ink_band = yb if (yb >= 40 and not has_mast and edge is not None) else 0
    row.update(mode=z.get("mode"), band_edge=edge, stack_top=stack_top, band_top=band_top, hard_edge=hard,
               ink_band=ink_band, fallback=z.get("fallback"), baselines=meta.get("baselines"),
               band_record=meta.get("band"))
    res[stem] = row
out.write_text(json.dumps(res, indent=1), encoding="utf-8")
# summary: per deck (run, kind) the distinct band tops (clustered within 12 px)
decks = {}
for k, v in res.items():
    if v["kind"] == "story":
        continue
    decks.setdefault((v["run"], v["kind"]), []).append((k.split("__")[-1][-2:], v["archetype"], v["band_top"], v["band_edge"], v["stack_top"]))


def clusters(vals):
    vals = sorted(x for x in vals if x is not None)
    out_ = []
    for x in vals:
        if not out_ or x - out_[-1][-1] > 12:
            out_.append([x])
        else:
            out_[-1].append(x)
    return [c[0] for c in out_]


for (run, kind), rows in sorted(decks.items()):
    print(run, kind, "band tops", clusters([r[2] for r in rows]), " ".join(f"{s}:{a[:4]}:{bt}/{be}/{st}" for s, a, bt, be, st in sorted(rows)))
print("hard edges:", sum(1 for v in res.values() if v.get("hard_edge")), [k for k, v in res.items() if v.get("hard_edge")][:20])
print("ink bands:", sum(1 for v in res.values() if v.get("ink_band")), [(k, v["ink_band"]) for k, v in res.items() if v.get("ink_band")][:20])
