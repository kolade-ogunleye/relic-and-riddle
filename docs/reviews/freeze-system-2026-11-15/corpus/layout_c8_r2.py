"""Layout c8 round 2 corpus measure (lander rulings R2 and R5): the carousel's full-bleed archetypes (cover, immersive,
debate) on every development run that kept per-slide recipes, base (the stack over the full-bleed photograph) against
tip (separated zones unless the photograph's subject region is trusted and clear of the stack).

Cheap: no render. Each slide's recorded stack (its heading / body / kicker / share boxes in still_layout.json) and its
photograph's centred cover crop (the deck window's k = 0 position; a moved window is not in these older records, so
the crop is an approximation, the same for base and tip). Per slide:
- `base_truth` / `tip_truth`: the share of the stack's box on the LABELLED subject (subject_labels.json, matched by the
  photograph's SHA-256), the truth R5 judges by; `base_proxy`: the same on the central region's weight;
- `base_vis` / `tip_vis`: the share of the labelled subject box visible clear of the type (base: above the stack's top;
  tip: inside the photo zone's view, 0 .. band top, of the zone's own crop).
A tip slide that draws type over a labelled subject, or a labelled subject less visible at tip than at base, is a
violation (exit 1) unless the slide is recorded below as known.

    python layout_c8_r2.py <tree> <dev checkout> [out.json]
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

tree, dev = Path(sys.argv[1]), Path(sys.argv[2])
out = Path(sys.argv[3]) if len(sys.argv) > 3 else None
sys.path.insert(0, str(tree))
from PIL import Image, ImageOps  # noqa: E402

from src import subject_region as sr  # noqa: E402
from src.multi_format import MultiFormatGenerator as G  # noqa: E402

HERE = Path(__file__).resolve().parent
LABELS = {l["sha256"]: l for l in json.loads((HERE / "subject" / "subject_labels.json").read_text(encoding="utf-8"))}
FULL = ("cover", "immersive", "debate")
TEXT = ("heading", "body", "kicker", "share", "stat")
_sha: dict = {}


def sha(p: Path) -> str:
    if p not in _sha:
        _sha[p] = hashlib.sha256(p.read_bytes()).hexdigest()
    return _sha[p]


def crop_of(size, out):
    """ImageOps.fit's centred crop of a `size` picture for an `out` frame (picture px)."""
    sw, sh = size
    ow, oh = out
    if sw / sh > ow / oh:
        w = sh * ow / oh
        return ((sw - w) / 2, 0, (sw + w) / 2, sh)
    h = sw * oh / ow
    return (0, (sh - h) / 2, sw, (sh + h) / 2)


def mapped(box01, size, out_wh, out_box):
    return sr.to_output(box01, size, crop_of(size, out_wh), out_box)


def visible(box01, size, out_wh, out_box, view_y1):
    """The share of the labelled box (0-1 of the picture) drawn inside out_box above view_y1."""
    b = mapped(box01, size, out_wh, out_box)
    full = (box01[2] - box01[0]) * size[0] * (box01[3] - box01[1]) * size[1]
    if b is None or full <= 0:
        return 0.0
    crop = crop_of(size, out_wh)
    k = (out_box[2] - out_box[0]) / (crop[2] - crop[0])
    y1 = min(b[3], view_y1)
    return max(0.0, (b[2] - b[0]) * max(0.0, y1 - b[1])) / (k * k) / full


rows = []
cw, chh = G.CAROUSEL_SIZE
px = G._px(cw)
for run in sorted((dev / "output").glob("run_*")):
    for folder, fb in (("carousel", False), ("carousel_fb", True)):
        rec_f = run / folder / "still_layout.json"
        if not rec_f.is_file():
            continue
        for name, rec in sorted(json.loads(rec_f.read_text(encoding="utf-8")).items()):
            r = rec.get("recipe") or {}
            if r.get("archetype") not in FULL or not r.get("photo"):
                continue
            photo = Path(r["photo"])
            if not photo.is_file():
                continue
            boxes = [e["box"] for e in rec.get("elements") or [] if e.get("name") in TEXT and e.get("box")]
            if not boxes:
                continue
            stack = (0, min(b[1] for b in boxes), cw, max(b[3] for b in boxes))
            with Image.open(photo) as im:
                size = ImageOps.exif_transpose(im).size
            lab = LABELS.get(sha(photo))
            reg = sr.region(photo)
            ph = px(G.band_first(r.get("archetype"), fb))   # LF1 review S1-1: FB ZONE_LADDER keeps 560
            top = stack[1]
            if top - px(G.ZONE_GAP) >= ph + px(G.ZONE_STEP):
                ph += px(G.ZONE_STEP)
            elif top - px(G.ZONE_GAP) < ph:
                ph = max(px(G.ZONE_MIN), top - px(G.ZONE_GAP))
            subj_full = sr.Subject(reg, (0, 0, cw, chh), crop=[v / s for v, s in zip(crop_of(size, (cw, chh)),
                                                                                      (*size, *size))])
            on_proxy = sr.share_of(subj_full, stack)
            full_bleed = sr.trusted(reg) and on_proxy <= sr.CLEAR_MAX
            row = {"run": run.name, "slide": f"{folder}/{name}", "archetype": r["archetype"], "photo": photo.name,
                   "labelled": bool(lab), "tip_mode": "full_bleed" if full_bleed else "zoned", "band_top": ph,
                   "base_proxy": round(on_proxy, 4)}
            if lab:
                b = lab["box"]
                lb = mapped(b, size, (cw, chh), (0, 0, cw, chh))
                row["base_truth"] = round(sr.on_region(stack, lb), 4)
                row["base_vis"] = round(visible(b, size, (cw, chh), (0, 0, cw, chh), stack[1]), 4)
                if full_bleed:
                    row["tip_truth"], row["tip_vis"] = row["base_truth"], row["base_vis"]
                else:
                    zone = (cw, ph + px(150))
                    row["tip_truth"] = 0.0       # the stack stands on INK below the photo zone (by construction)
                    row["tip_vis"] = round(visible(b, size, zone, (0, 0, cw, zone[1]), ph), 4)
            rows.append(row)

lab_rows = [r for r in rows if r["labelled"]]
viol = [r for r in lab_rows if r["tip_truth"] > sr.CLEAR_MAX or r["tip_vis"] < r["base_vis"] - 0.005]
print(f"{'run':52s} {'slide':34s} {'arch':9s} mode   truth b->t   vis b->t")
for r in rows:
    t = (f"{r['base_truth']:.3f}->{r['tip_truth']:.3f}  {r['base_vis']:.3f}->{r['tip_vis']:.3f}" if r["labelled"]
         else f"proxy {r['base_proxy']:.3f} (unlabelled)")
    print(f"{r['run'][:52]:52s} {r['slide'][:34]:34s} {r['archetype']:9s} {r['tip_mode'][:6]} {t}"
          + ("  VIOLATION" if r in viol else ""))
summary = {"slides": len(rows), "labelled": len(lab_rows), "zoned": sum(r["tip_mode"] == "zoned" for r in rows),
           "type_on_labelled_subject_base": sum(r["base_truth"] > sr.CLEAR_MAX for r in lab_rows),
           "type_on_labelled_subject_tip": sum(r["tip_truth"] > sr.CLEAR_MAX for r in lab_rows),
           "mean_truth_base": round(sum(r["base_truth"] for r in lab_rows) / max(1, len(lab_rows)), 4),
           "mean_vis_base": round(sum(r["base_vis"] for r in lab_rows) / max(1, len(lab_rows)), 4),
           "mean_vis_tip": round(sum(r["tip_vis"] for r in lab_rows) / max(1, len(lab_rows)), 4),
           "vis_lower_at_tip": len([r for r in lab_rows if r["tip_vis"] < r["base_vis"] - 0.005]),
           "violations": len(viol)}
print(json.dumps(summary))
if out:
    out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=1), encoding="utf-8", newline="\n")
sys.exit(1 if viol else 0)
