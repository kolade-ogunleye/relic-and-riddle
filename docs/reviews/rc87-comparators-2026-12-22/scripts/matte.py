"""Re-matte a comparator cut-out from its own pixels: the PNG keeps the photo's colour under every transparent pixel
(the rc85 cut-out was the photo with an alpha put on it), so the sky behind the object is known row by row.

usage: python matte.py in.png out.png --sky-rows <last row with sky beside the object> --base-top <row> [--report r.json]

1. The sky's colour per row: the median of the transparent pixels in that row, smoothed down the rows.
2. A colour key: a pixel's distance from its row's sky, as an opacity between KEY_LO (sky) and KEY_HI (object).
3. Near the old outline (EDGE_BAND px either side) the opacity is the key's, where the old mask kept the pixel or the
   pixel is joined to the object (the crown's rays the mask lost); inside it the old opacity is kept, except enclosed
   sky (a key-sky region of SKY_HOLE_MIN px or more: the sky between the raised arm and the head).
4. The colour of every part-opaque pixel is unmixed from its row's sky: F = (C - (1 - a) B) / a.
5. Below `base_top` (the foundation's lower step and the fort's wall, cut level at the crop's sides) the outline is a
   battered plinth: its half-width grows from the step's at base_top to the full crop at the ground, antialiased.
6. Solid islands under SPECK_MAX px (lit grains of sky the key grew) are removed with their faint rim.
"""
import argparse
import json

import numpy as np
from PIL import Image
from scipy import ndimage

KEY_LO, KEY_HI = 16.0, 42.0
EDGE_BAND = 5
SKY_HOLE_MIN = 25
SKY_TINT, SKY_TINT_SIGMA = 15, 8
SPECK_MAX = 12

ap = argparse.ArgumentParser()
ap.add_argument("src"); ap.add_argument("out")
ap.add_argument("--sky-rows", type=int, required=True)
ap.add_argument("--base-top", type=int, required=True)
ap.add_argument("--report")
a = ap.parse_args()

im = np.asarray(Image.open(a.src).convert("RGBA")).astype(np.float64)
rgb, alpha = im[..., :3], im[..., 3] / 255.0
h, w = alpha.shape

# 1. the sky per row
sky = np.full((h, 3), np.nan)
for y in range(min(h, a.sky_rows)):
    clear = alpha[y] == 0
    if clear.sum() >= 12:
        sky[y] = np.median(rgb[y][clear], axis=0)
rows = np.arange(h)
for c in range(3):
    known = ~np.isnan(sky[:, c])
    sky[:, c] = np.interp(rows, rows[known], sky[known, c])
    sky[:, c] = ndimage.uniform_filter1d(sky[:, c], 31, mode="nearest")
B = sky[:, None, :]

# 2. the key
dist = np.linalg.norm(rgb - B, axis=2)
key = np.clip((dist - KEY_LO) / (KEY_HI - KEY_LO), 0, 1)

old = alpha > 0.5
inside = ndimage.distance_transform_edt(old)
outside = ndimage.distance_transform_edt(~old)
band = (inside <= EDGE_BAND) & (outside <= EDGE_BAND)
sky_rows = rows[:, None] < a.sky_rows

# the object grown by the key: pixels the key calls object, joined to the old mask, within the band beyond it
grown = ndimage.binary_propagation(old & (key > 0.5), mask=(key > 0.5) & (old | (outside <= 3 * EDGE_BAND)))
# enclosed sky: key-sky regions inside the old mask big enough to be sky, not a bluish fold of the copper
holes, n = ndimage.label(old & (key < 0.25) & sky_rows)
sizes = ndimage.sum(np.ones_like(key), holes, range(1, n + 1))
hole = np.isin(holes, 1 + np.nonzero(sizes >= SKY_HOLE_MIN)[0])
hole = ndimage.binary_dilation(hole, iterations=2) & (key < 0.6)

# the object's own colour near each edge pixel: the mean of solid object pixels around it (3 px and more inside)
solid = old & (inside >= 3) & (key > 0.9)
wsum = ndimage.gaussian_filter(solid.astype(float), 3)
Fl = np.dstack([ndimage.gaussian_filter(rgb[..., c] * solid, 3) for c in range(3)]) / np.maximum(wsum, 1e-6)[..., None]
# an edge pixel's opacity: where its colour sits between its row's sky and the object's colour beside it
FB = Fl - B
span = np.einsum("ijk,ijk->ij", FB, FB)
mix = np.clip(np.einsum("ijk,ijk->ij", rgb - B, FB) / np.maximum(span, 1e-6), 0, 1)
mix = np.where((span >= 20 ** 2) & (wsum > 0.02), mix, key)

new = alpha.copy()
edge = sky_rows & (band | (grown & ~old) | hole)
new[edge] = np.where(grown[edge] | old[edge], mix[edge], 0.0)
new[sky_rows & ~old & ~grown] = 0.0
new[hole] = np.minimum(new[hole], key[hole])

# 5. the base: a battered plinth from base_top to the ground
y0 = a.base_top
cols = np.nonzero(alpha[y0 - 4] > 0.5)[0]
half0, half1, cx = (cols.max() - cols.min() + 1) / 2, w / 2, w / 2
for y in range(y0, h):
    t = (y - y0) / max(1, h - 1 - y0)
    half = half0 + (half1 - half0) * t
    xs = np.arange(w) + 0.5
    cover = np.clip(half - np.abs(xs - cx) + 0.5, 0, 1)
    new[y] = np.minimum(np.maximum(new[y], cover * (alpha[y] > 0.5)), cover)

new[new < 8 / 255] = 0.0

# 6. specks: a solid island under SPECK_MAX px that the key grew from a lit grain of sky is no part of the object
#    (a 5 px one beside the flame widened the torch's measured reach and moved its figure); its faint rim goes with
#    it, except where that rim also touches the object. Thin rays stay (their solid islands are 70 px and more).
solid_now = new > 0.5
islands, n = ndimage.label(solid_now, structure=np.ones((3, 3)))
counts = np.bincount(islands.ravel())
speck = np.isin(islands, 1 + np.nonzero(counts[1:] < SPECK_MAX)[0])
body = ndimage.binary_dilation(solid_now & ~speck, structure=np.ones((3, 3)))
new[speck | (ndimage.binary_dilation(speck, structure=np.ones((3, 3))) & ~body & (new <= 0.5))] = 0.0

# 4. unmix the sky from part-opaque pixels, weighted toward the object's colour beside it as the opacity falls (the
#    sum is unstable there); an edge pixel still sky-coloured after that (a thin ray lit by the sky, too thin for a
#    solid core) takes the object's colour from wider round it (SKY_TINT_SIGMA), at its own brightness
Bw = B.repeat(w, axis=1)
part = (new > 0) & (new < 1) & sky_rows
F = rgb.copy()
na = new[part, None]
F[part] = na * (rgb[part] - (1 - na) * Bw[part]) / np.maximum(na, 1e-6) + (1 - na) * Fl[part]
F = np.clip(F, 0, 255)
wide_w = ndimage.gaussian_filter(solid.astype(float), SKY_TINT_SIGMA)
wide = np.dstack([ndimage.gaussian_filter(rgb[..., c] * solid, SKY_TINT_SIGMA) for c in range(3)]) / np.maximum(
    wide_w, 1e-6)[..., None]
tinted = (F[..., 2] - np.maximum(F[..., 0], F[..., 1]) > SKY_TINT) & (new > 0) & sky_rows & (inside <= EDGE_BAND + 4)
lum = F[tinted].mean(axis=1, keepdims=True) / np.maximum(wide[tinted].mean(axis=1, keepdims=True), 1)
F[tinted] = np.clip(wide[tinted] * lum, 0, 255)
# keep the photo's own colour under transparent pixels (the next re-matte reads its sky there)
out = np.dstack([np.where(new[..., None] > 0, F, rgb), new * 255]).round().astype(np.uint8)
Image.fromarray(out, "RGBA").save(a.out, optimize=True)
if a.report:
    json.dump({"key": [KEY_LO, KEY_HI], "edge_band": EDGE_BAND, "sky_hole_min": SKY_HOLE_MIN,
               "sky_rows": a.sky_rows, "base_top": a.base_top, "base_half_width": [half0, half1],
               "grown_px": int((grown & ~old).sum()), "hole_px": int(hole.sum()), "speck_px": int(speck.sum())},
              open(a.report, "w", encoding="utf-8", newline="\n"), indent=1)
