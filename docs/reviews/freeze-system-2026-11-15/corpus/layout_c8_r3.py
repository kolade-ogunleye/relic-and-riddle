"""Layout c8 round 3 corpus measure (lander ruling L2, judged on the labelled subject as R5 asks): every Story frame of
every development run that kept its recipes, redrawn in <tree> by production's own _render_story_frame, in a palette.

    python layout_c8_r3.py <tree> <dev checkout> <out.json> [default|second|second-colours]

Each frame's own layout record (lay.meta["layout_record"], ruling V1: text boxes, the photo-to-canvas window) and the
LABELLED subject (corpus/subject/subject_labels.json, matched by SHA-256), mapped through that window. This file's
code is the same for base and tip. Per frame:
- `text_on`: the frame's text block (every text box but the credit) over the labelled subject, as the panel measures
  it (V3: intersection over the subject box's area on the canvas) and `credit_on` the same for the photo credit;
  "on subject" is > 0.02;
- `visible`: the share of the labelled subject's area (on the whole picture) drawn in the frame's photo window and
  not under any text box;
- `safe`: every text box inside the Story safe box.
Network off. No encode.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import sys
from pathlib import Path

import numpy as np

tree, dev, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
palette = sys.argv[4] if len(sys.argv) > 4 else "default"
os.environ.update(FONT_SIZE="80", PYTHONIOENCODING="utf-8", RR_FIXTURE_REPO=str(dev))


def _offline(*a, **k):
    raise OSError("network blocked (corpus measure)")


socket.create_connection = _offline
socket.socket.connect = _offline
sys.path.insert(0, str(tree))
sys.path.insert(0, str(tree / "docs/reviews/quality-fixes-2026-11/QF-35a"))
sys.path.insert(0, str(tree / "docs/reviews/freeze-system-2026-11-15"))
sys.path.insert(0, str(tree / "docs/reviews/freeze-panel-2026-11-04/fixtures"))
from src import brand  # noqa: E402

if palette != "default":
    import render_surfaces as rs
    cfg = rs.second_brand(brand, "Montserrat" if palette == "second" else None)
    try:
        brand.configure(cfg, validate=False)
    except TypeError:
        brand.configure(cfg)
from PIL import Image, ImageOps  # noqa: E402

from src import multi_format as mf  # noqa: E402
from src import photo_fitness as pf  # noqa: E402
from src.multi_format import MultiFormatGenerator  # noqa: E402
from src.safe_zones import safe_box  # noqa: E402

HERE = Path(__file__).resolve().parent
LABELS = {l["sha256"]: l for l in json.loads((HERE / "subject" / "subject_labels.json").read_text(encoding="utf-8"))}
CLEAR = 0.02
G = 400   # the grid on the whole picture the visible share is counted on


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while c := f.read(1 << 16):
            h.update(c)
    return h.hexdigest()


def to_canvas(lab_box, whole, kept, clean_size, rec_photo):
    """The labelled box (0-1 of the whole picture) on the canvas through the record's window (crop: 0-1 of the clean
    picture, drawn into out_box)."""
    W, H = whole
    kx, ky = (kept[0], kept[1]) if kept else (0, 0)
    cw, ch = clean_size
    u0, v0 = (lab_box[0] * W - kx) / cw, (lab_box[1] * H - ky) / ch
    u1, v1 = (lab_box[2] * W - kx) / cw, (lab_box[3] * H - ky) / ch
    c0, c1, c2, c3 = rec_photo["crop"]
    o0, o1, o2, o3 = rec_photo["out_box"]

    def fx(u): return o0 + (u - c0) / max(1e-9, c2 - c0) * (o2 - o0)

    def fy(v): return o1 + (v - c1) / max(1e-9, c3 - c1) * (o3 - o1)
    return (fx(u0), fy(v0), fx(u1), fy(v1))


def inter(a, b):
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def area(b):
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def visible(truth_c, window, texts, canvas):
    """Share of the subject (its canvas box, unclipped) inside the drawn window and the canvas, clear of every text."""
    x0, y0, x1, y1 = truth_c
    if area(truth_c) <= 0:
        return 0.0
    xs = np.linspace(x0, x1, G, endpoint=False) + (x1 - x0) / (2 * G)
    ys = np.linspace(y0, y1, G, endpoint=False) + (y1 - y0) / (2 * G)
    X, Y = np.meshgrid(xs, ys)
    w = (np.maximum(window[0], 0), np.maximum(window[1], 0), min(window[2], canvas[0]), min(window[3], canvas[1]))
    m = (X >= w[0]) & (X < w[2]) & (Y >= w[1]) & (Y < w[3])
    for t in texts:
        m &= ~((X >= t[0]) & (X < t[2]) & (Y >= t[1]) & (Y < t[3]))
    return float(m.mean())


def main():
    rows, gen = [], MultiFormatGenerator()
    retired = tuple(getattr(mf, "RETIRED_STORY_FRAMES", ()))
    for rec_file in sorted((dev / "output").glob("run_*/stories/still_layout.json")):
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
            row = {"run": rec_file.parent.parent.name, "frame": name, "photo": photo.name}
            try:
                _im, lay = gen._render_story_frame(photo, r["slide"], int(r["index"]), int(r["count"]), {},
                                                   tight=bool(rec.get("tight")),
                                                   title_px=int(r.get("title_px") or title_px or 0) or None)
            except Exception as e:   # noqa: BLE001  a refusal is a row
                rows.append({**row, "refused": f"{type(e).__name__}: {e}"[:160]})
                continue
            meta = lay.meta or {}
            lr = meta.get("layout_record") or {}
            credit = meta.get("photo_credit") or {}
            cbox = credit.get("box") if credit.get("required") else None
            texts = [tuple(b) for b in lr.get("text_boxes") or []]
            body = [b for b in texts if not (cbox and all(abs(b[i] - cbox[i]) < 1.5 for i in range(4)))]
            sx0, sy0, sx1, sy1 = meta.get("safe_box") or safe_box("story", 1080, 1920)
            row.update(zones=(meta.get("zones") or {}).get("mode", "full_bleed"),
                       band_top=(meta.get("zones") or {}).get("band_top"),
                       fallback=(meta.get("zones") or {}).get("fallback"),
                       region=(lr.get("subject_source")),
                       credit=bool(cbox), texts=len(texts),
                       safe=all(b[0] >= sx0 - 0.5 and b[1] >= sy0 - 0.5 and b[2] <= sx1 + 0.5 and b[3] <= sy1 + 0.5
                                for b in texts))
            lab = LABELS.get(sha(photo))
            ph = lr.get("photo")
            if lab and isinstance(ph, dict):
                with Image.open(photo) as im:
                    whole = ImageOps.exif_transpose(im).size
                clean, kept = pf.load(photo)
                tc = to_canvas(lab["box"], whole, kept, clean.size, ph)
                canvas = lr.get("canvas") or [1080, 1920]
                window = ph["out_box"]
                clip = (max(tc[0], window[0], 0), max(tc[1], window[1], 0), min(tc[2], window[2], canvas[0]),
                        min(tc[3], window[3], canvas[1]))
                sa = area(clip)
                row.update(labelled=True, label_kind=lab["kind"],
                           text_on=round(max((inter(b, clip) / sa for b in body), default=0.0), 4) if sa else 0.0,
                           text_on_sum=round(sum(inter(b, clip) for b in body) / sa, 4) if sa else 0.0,
                           credit_on=round(inter(cbox, clip) / sa, 4) if (sa and cbox) else (0.0 if cbox else None),
                           visible=round(visible(tc, window, texts, canvas), 4))
            else:
                row.update(labelled=False)
            rows.append(row)
            print(row["run"][-28:], name, row.get("zones"), row.get("band_top"), row.get("text_on"),
                  row.get("credit_on"), row.get("visible"), flush=True)
    lab = [r for r in rows if r.get("labelled")]
    summary = {"palette": palette, "frames": len([r for r in rows if "refused" not in r]),
               "refused": len([r for r in rows if "refused" in r]),
               "zoned": len([r for r in rows if r.get("zones") == "zoned"]),
               "fallbacks": len([r for r in rows if r.get("fallback")]),
               "labelled": len(lab),
               "text_on_subject": len([r for r in lab if r["text_on_sum"] > CLEAR]),
               "credits_labelled": len([r for r in lab if r.get("credit_on") is not None]),
               "credit_on_subject": len([r for r in lab if (r.get("credit_on") or 0) > CLEAR]),
               "text_or_credit_on_subject": len([r for r in lab if r["text_on_sum"] > CLEAR or (r.get("credit_on") or 0) > CLEAR]),
               "mean_visible": round(sum(r["visible"] for r in lab) / max(1, len(lab)), 4),
               "safe_violations": len([r for r in rows if r.get("safe") is False])}
    out.write_text(json.dumps({"tree": str(tree), "summary": summary, "frames": rows}, indent=1), encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
