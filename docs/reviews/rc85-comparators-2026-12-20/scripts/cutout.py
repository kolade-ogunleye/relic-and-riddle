"""Comparator cut-out: a photo and a salient-object mask (BiRefNet lite, local ONNX) -> RGBA cut-out, cropped to the
object, its foot cut level at `ground_y`; optional: the band below `band_top` kept only within [band_x0, band_x1]."""
import argparse
import json
import numpy as np
from PIL import Image, ImageFilter
ap = argparse.ArgumentParser()
ap.add_argument("photo"); ap.add_argument("mask"); ap.add_argument("out")
ap.add_argument("--ground-y", type=int, required=True)
ap.add_argument("--top-y", type=int, default=0)
ap.add_argument("--band-top", type=int); ap.add_argument("--band-x0", type=int); ap.add_argument("--band-x1", type=int)
ap.add_argument("--x0", type=int, default=0); ap.add_argument("--x1", type=int, default=10**9)
ap.add_argument("--erode", type=int, default=1)
a = ap.parse_args()
im = Image.open(a.photo).convert("RGB")
m = Image.open(a.mask).convert("L").resize(im.size, Image.BILINEAR)
if a.erode:
    m = m.filter(ImageFilter.MinFilter(2 * a.erode + 1))     # one px in from the edge: no sky fringe
al = np.asarray(m).astype(np.float32)
al[al < 24] = 0
al[a.ground_y:, :] = 0
al[:a.top_y, :] = 0
al[:, :a.x0] = 0
al[:, min(a.x1, al.shape[1]):] = 0
if a.band_top is not None:
    al[a.band_top:, :a.band_x0] = 0
    al[a.band_top:, a.band_x1:] = 0
ys, xs = np.nonzero(al > 127)
box = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, a.ground_y)
rgba = im.copy()
rgba.putalpha(Image.fromarray(al.clip(0, 255).astype(np.uint8)))
cut = rgba.crop(box)
cut.save(a.out, optimize=True)
print(json.dumps({"crop_box": box, "size": cut.size, "width_per_height": round(cut.size[0] / cut.size[1], 4)}))
