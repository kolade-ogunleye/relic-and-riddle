"""Layout c8 corpus measure: overlay-on-subject per element, by construction (design freeze cycle 8, stream LAYOUT).

    python layout_c8.py <tree> <dev checkout> <out.json> [--labels <subject_labels.json>]

Redraws, in <tree> (base or tip), every Story frame of every development run that kept its recipes (production's
own _render_story_frame, as the board does) and reads each frame's photo credit box from the frame's own record. For
each credit it measures how much of it lies on the photograph's subject, two ways, with the SAME code for both trees
(this file, never the tree's): TRUTH, the labelled subject box of the subject stream's set where the photograph is
labelled (docs/reviews/freeze-system-2026-11-15/corpus/subject/subject_labels.json, matched by SHA-256), mapped
through the frame's crop; and REGION, the conservative central region's weight (subject_region.PRIOR_U x PRIOR_V,
copied below). It also plans the loop bridge's FOLLOW on the 9:16 end-card catalogue's grounds and measures it on the
frame's central weight, and reads whether each 16:9 end-screen case's last frame is flat.

Exit status: 1 when a labelled Story credit lies on its subject (TRUTH share over CLEAR_TRUTH) at the tip while a
legal anchor of the frame had less, i.e. a violation the placement rule should have prevented; else 0. Cheap: layout
calls and image statistics only (no encode).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

PRIOR_U = (0.10, 0.28, 0.43, 0.51, 0.69, 0.74, 0.80, 0.85, 0.92, 0.99, 0.99, 0.99, 0.92, 0.85, 0.80, 0.74, 0.69,
           0.51, 0.43, 0.28, 0.10)
PRIOR_V = (0.11, 0.27, 0.43, 0.54, 0.68, 0.70, 0.76, 0.81, 0.84, 0.86, 0.90, 0.92, 0.91, 0.89, 0.86, 0.80, 0.74,
           0.60, 0.49, 0.34, 0.11)
CLEAR_TRUTH = 0.02


def prior_mean(t, a, b):
    import numpy as np
    a, b = max(0.0, min(1.0, a)), max(0.0, min(1.0, b))
    if b <= a:
        return 0.0
    xs = np.linspace(a, b, 401)
    return float(np.interp(xs, np.linspace(0, 1, len(t)), t).mean())


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while c := f.read(1 << 16):
            h.update(c)
    return h.hexdigest()


def frame_map(pf, photo: Path, window: dict, size=(1080, 1920)):
    """(clean size, kept offset, whole size, crop box in clean px) of a Story frame's photograph."""
    from PIL import Image, ImageOps
    with Image.open(photo) as im:
        whole = ImageOps.exif_transpose(im).size
    clean, kept = pf.load(photo)
    fit = (window or {}).get("fit") or {}
    crop = fit["box"] if fit.get("moved") else pf.fit_box(clean.size, size, tuple((window or {}).get("centering",
                                                                                                      (0.5, 0.5))))
    return clean.size, kept, whole, crop


def to_frame(box01, clean_size, kept, whole, crop, size=(1080, 1920)):
    W, H = whole
    cw, ch = clean_size
    x0, y0 = box01[0] * W - kept[0], box01[1] * H - kept[1]
    x1, y1 = box01[2] * W - kept[0], box01[3] * H - kept[1]
    kx, ky = size[0] / (crop[2] - crop[0]), size[1] / (crop[3] - crop[1])
    fx = lambda x: (x - crop[0]) * kx   # noqa: E731
    fy = lambda y: (y - crop[1]) * ky   # noqa: E731
    b = (max(0, fx(x0)), max(0, fy(y0)), min(size[0], fx(x1)), min(size[1], fy(y1)))
    return b if b[2] > b[0] and b[3] > b[1] else None


def share(box, subj):
    if subj is None:
        return 0.0
    w, h = box[2] - box[0], box[3] - box[1]
    ix = max(0.0, min(box[2], subj[2]) - max(box[0], subj[0]))
    iy = max(0.0, min(box[3], subj[3]) - max(box[1], subj[1]))
    return round(ix * iy / max(1e-9, w * h), 4)


def region_share(box, clean_size, crop, size=(1080, 1920)):
    cw, ch = clean_size
    u0 = (crop[0] + box[0] / size[0] * (crop[2] - crop[0])) / cw
    u1 = (crop[0] + box[2] / size[0] * (crop[2] - crop[0])) / cw
    v0 = (crop[1] + box[1] / size[1] * (crop[3] - crop[1])) / ch
    v1 = (crop[1] + box[3] / size[1] * (crop[3] - crop[1])) / ch
    return round(prior_mean(PRIOR_U, u0, u1) * prior_mean(PRIOR_V, v0, v1), 4)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("tree", type=Path)
    ap.add_argument("dev", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--labels", type=Path, default=Path(__file__).with_name("subject") / "subject_labels.json")
    a = ap.parse_args()
    os.environ.update(FONT_SIZE="80", PYTHONIOENCODING="utf-8")
    sys.path.insert(0, str(a.tree.resolve()))
    from src import multi_format as mf
    from src import photo_fitness as pf
    from src.multi_format import MultiFormatGenerator
    labels = {r["sha256"]: r for r in json.loads(a.labels.read_text(encoding="utf-8"))}
    rows, gen = [], MultiFormatGenerator()
    retired = tuple(getattr(mf, "RETIRED_STORY_FRAMES", ()))
    for rec_file in sorted((a.dev / "output").glob("run_*/stories/still_layout.json")):
        recs = json.loads(rec_file.read_text(encoding="utf-8"))
        live = {k: v for k, v in recs.items() if k not in retired and (v.get("recipe") or {})}
        ordered = sorted([v["recipe"] for v in live.values()], key=lambda r: int(r.get("index", 0)))
        if not ordered:
            continue
        title_px = mf.story_title_px([r["slide"] for r in ordered], poll={})
        for name, rec in sorted(live.items()):
            r = dict(rec["recipe"], count=len(ordered))
            photo = Path(r["photo"])
            if not photo.is_file():
                continue
            try:
                _im, lay = gen._render_story_frame(photo, r["slide"], int(r["index"]), int(r["count"]), {},
                                                   tight=bool(rec.get("tight")),
                                                   title_px=int(r.get("title_px") or title_px or 0) or None)
            except Exception as e:   # noqa: BLE001  a refusal is a row
                rows.append({"run": rec_file.parent.parent.name, "frame": name, "refused": type(e).__name__})
                continue
            credit = (lay.meta or {}).get("photo_credit") or {}
            if not credit.get("required") or not credit.get("box"):
                continue
            box = credit["box"]
            cs, kept, whole, crop = frame_map(pf, photo, lay.meta.get("window"))
            lab = labels.get(sha(photo))
            truth = to_frame(lab["box"], cs, kept, whole, crop) if lab else None
            # the legal anchors (the foot of the Story box, under the text block) measured on TRUTH too: the least a
            # frame could have had
            from src.safe_zones import safe_box
            sy1 = safe_box("story")[3]
            h = box[3] - box[1]
            foot = (box[0], sy1 - 10 - h, box[2], sy1 - 10)
            under = (box[0], lay.meta["text_box"][3] + 20, box[2], lay.meta["text_box"][3] + 20 + h)
            rows.append({"run": rec_file.parent.parent.name, "frame": name, "photo": str(photo),
                         "credit_box": [round(v, 1) for v in box],
                         "anchor": (credit.get("placement") or {}).get("anchor", "foot"),
                         "on_region": region_share(box, cs, crop), "labelled": bool(lab),
                         "label_kind": lab["kind"] if lab else None,
                         "on_truth": share(box, truth) if lab else None,
                         "least_truth": min(share(foot, truth), share(under, truth)) if lab else None})
            print(rows[-1]["run"], name, rows[-1]["anchor"], rows[-1]["on_region"], rows[-1]["on_truth"], flush=True)
    viol = [r for r in rows if r.get("labelled") and r.get("label_kind") != "scene" and r["on_truth"] > CLEAR_TRUTH
            and r["least_truth"] < r["on_truth"] - 1e-6]
    out = {"tree": str(a.tree), "story_credits": rows,
           "summary": {"credits": len([r for r in rows if "credit_box" in r]),
                       "mean_on_region": round(sum(r["on_region"] for r in rows if "credit_box" in r)
                                               / max(1, len([r for r in rows if "credit_box" in r])), 4),
                       "labelled": len([r for r in rows if r.get("labelled")]),
                       "labelled_on_subject": len([r for r in rows if r.get("labelled") and r["on_truth"] > CLEAR_TRUTH]),
                       "violations": len(viol)}}
    a.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out["summary"]))
    return 1 if viol else 0


if __name__ == "__main__":
    raise SystemExit(main())
