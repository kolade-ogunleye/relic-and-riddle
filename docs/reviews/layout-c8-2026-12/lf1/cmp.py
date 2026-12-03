"""No-regression summary from analyze2.py output: python cmp.py <an2.json>"""
import json
import sys
rows = json.load(open(sys.argv[1], encoding="utf-8"))
vis_b = vis_t = 0
down, up_cover, ovl_b, ovl_t, worse = [], [], 0.0, 0.0, []
cov = {"base": 0, "tip": 0}
n = 0
for k, r in rows.items():
    if "base" not in r or "tip" not in r:
        continue
    for side in ("base", "tip"):
        if r["archetype"] == "cover" and (r.get(side + "_zones") or {}).get("mode") == "full_bleed":
            cov[side] += 1
    for key in ("m", "c"):
        b, t = r["base"].get(key), r["tip"].get(key)
        if not b or not t:
            continue
        n += 1
        vis_b += b["vis"]; vis_t += t["vis"]
        if t["vis"] < b["vis"] * 0.995:
            down.append((k, key, b["vis"], t["vis"]))
        gb, gt = b.get("glyph_share", 0.0), t.get("glyph_share", 0.0)
        ovl_b += gb; ovl_t += gt
        if gt > gb + 0.001:
            worse.append((k, key, gb, gt))
print(f"photos measured {n}; subject visible px base {vis_b} tip {vis_t} ({(vis_t - vis_b) / max(1, vis_b):+.2%})")
print(f"frames with subject visible down >0.5%: {len(down)}", down[:12])
print(f"overlay-on-subject (glyph share) sum base {ovl_b:.4f} tip {ovl_t:.4f}; frames worse by >0.001: {len(worse)}", worse[:12])
print("cover full-bleed count", cov)
