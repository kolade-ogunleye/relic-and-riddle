"""summary.py <an.json> [label]: round-9 marks from an analyze2.py json (base = 1a29f7ac, tip = round 9).
cut exceptions (tip < 0.75 x base, drawn footprint not whole), type on subject (glyph_share > 0.003), lost subjects
(base vis >= 50, tip 0), band tops per ratio and fallbacks, masthead after re-encode (min, count < 4.5), Story copy
inside the safe box (safe_vis is the SUBJECT's; the copy is checked from the record) and subject clear of the bars."""
import json
import sys
from collections import defaultdict

d = json.load(open(sys.argv[1], encoding="utf-8"))
TOL, G = 0.06, 0.003
exc = defaultdict(lambda: [0, 0])
glyph, lost, cut_rows = [], [], []
bands, fb = defaultdict(set), []
mast, bars, sizes = [], [], defaultdict(list)
for k, v in sorted(d.items()):
    b, t = v.get("base") or {}, v.get("tip") or {}
    if not t:
        continue
    tz = v.get("tip_zones") or {}
    kind = v["kind"]
    if tz.get("band_top") is not None:
        bands[{"fb": "FB", "carousel": "IG", "story": "Story"}[kind]].add(tz["band_top"])
    if tz.get("fallback"):
        fb.append((k, tz["fallback"]))
    if v.get("tip_mast") is not None:
        mast.append(v["tip_mast"])
    for key, rt in t.items():
        rb = b.get(key) or {}
        if rt.get("glyph_share", 0) > G:
            glyph.append((k, key, rt["glyph_share"]))
        if kind == "story" and rt.get("bars_clear") is not None:
            bars.append((rt["bars_clear"], k))
        if rb.get("vis", 0) < 50:
            continue
        if rt.get("vis", 0) == 0:
            lost.append((k, key))
            continue
        a = rt.get("aspect_ratio")
        whole = a is not None and abs(a - 1) <= TOL and not rt.get("edge")
        bb = rt["bbox"]
        sizes[kind].append(rt["vis"] / rb["vis"])
        if rt["vis"] / rb["vis"] < 0.75:
            g = "story" if kind == "story" else "carousel/fb"
            exc[g][0] += 1
            if not whole:
                exc[g][1] += 1
                cut_rows.append((k, key, a, rt.get("edge"), [bb[2] - bb[0], bb[3] - bb[1]]))
print(sys.argv[2] if len(sys.argv) > 2 else sys.argv[1])
print(" exceptions (<0.75x base) / cut among them:", {g: tuple(x) for g, x in exc.items()})
for r in cut_rows:
    print("   CUT", r)
print(" type/credit on the labelled subject (glyph_share > 0.003):", len(glyph), glyph[:6])
print(" lost subjects:", lost)
print(" band tops:", {k: sorted(x) for k, x in bands.items()}, " fallbacks:", fb)
print(" masthead after re-encode: min", min(mast) if mast else None, " under 4.5:", sum(m < 4.5 for m in mast), "of", len(mast))
print(" Story subject clear of the bars: min", min(bars) if bars else None, " under 0.90:", sum(x < 0.9 for x, _ in bars))
for kind, r in sizes.items():
    r = sorted(r)
    print(f" drawn size vs base, {kind}: n {len(r)}, min {r[0]:.3f}, median {r[len(r) // 2]:.3f}")
