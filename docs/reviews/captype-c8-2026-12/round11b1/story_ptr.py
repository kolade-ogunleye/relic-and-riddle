"""story_ptr.py <tree> <dev> <out dir> [palette] [run filter]: every dev run's Story frame 01 (the pointer frame), saved,
with the pointer's geometry: the body's last baseline, the pointer's ink box and baseline, and the plate's box (the
INK block of the frame measured on the pixels: the dark run of rows under the pointer's ink)."""
import json
import os
import sys

tree, dev, out = sys.argv[1], sys.argv[2], sys.argv[3]
pal = sys.argv[4] if len(sys.argv) > 4 else "default"
filt = sys.argv[5] if len(sys.argv) > 5 else ""
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
sys.dont_write_bytecode = True
sys.path.insert(0, tree)
sys.path.insert(0, tree + "/docs/reviews/quality-fixes-2026-11/QF-35a")
from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from src import brand  # noqa: E402

if pal != "default":
    import render_surfaces as rs
    brand.configure(rs.second_brand(brand, "Montserrat" if pal == "second" else None), validate=False)
import src.multi_format as mf  # noqa: E402
from src.multi_format import MultiFormatGenerator  # noqa: E402

o = Path(out)
o.mkdir(parents=True, exist_ok=True)
rec = {}
for run in sorted((Path(dev) / "output").glob("run_*")):
    if filt and filt not in run.name:
        continue
    vs = run / "verified_script.json"
    if not vs.is_file():
        continue
    payload = json.loads(vs.read_text(encoding="utf-8"))
    stories = payload.get("story_slides") or []
    if not stories:
        continue
    beats = sorted(p for p in (run / "beat_images").glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    if not beats:
        continue
    try:
        tp = mf.story_title_px(stories, poll={})
    except Exception:
        tp = None
    try:
        im, lay = MultiFormatGenerator()._render_story_frame(beats[0], stories[0], 0, len(stories), {}, title_px=tp)
    except Exception as e:   # a refused frame: recorded
        rec[run.name] = {"error": repr(e)[:200]}
        continue
    im = im.convert("RGB")
    im.save(o / f"{run.name}__story01.png")
    p = lay.plates.get("reel_pointer", [None])[0]
    body = lay.plates.get("body", [])
    if p is None:
        rec[run.name] = {"pointer": None}
        continue
    x0, y0, x1, y1 = (int(v) for v in p.box)
    a = np.asarray(im, np.int16)
    ink = np.asarray(brand.INK, np.int16)
    col = a[:, x1 + 20, :]   # a column right of the pointer's ink, inside the plate
    dark = np.abs(col - ink).max(axis=1) <= 6
    yb = y1
    while yb + 1 < a.shape[0] and dark[yb + 1]:
        yb += 1
    rec[run.name] = {"pointer_px": p.font.size, "pointer_ink": [x0, y0, x1, y1], "baseline": int(p.xy[1]),
                     "body_last_baseline": int(body[-1].xy[1]) if body else None,
                     "body_last_ink_bottom": int(body[-1].box[3]) if body else None,
                     "plate_bottom": int(yb), "pad_below": int(yb - y1),
                     "gap_above": int(y0 - body[-1].box[3]) if body else None}
    print(run.name, rec[run.name], flush=True)
(o / "pointer.json").write_text(json.dumps(rec, indent=1), encoding="utf-8", newline="\n")
