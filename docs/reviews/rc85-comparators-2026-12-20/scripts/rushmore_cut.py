"""Washington's carved head (Mount Rushmore) cut-out: the sky by colour, the head's outline against the rock as a
traced polygon (original-photo px), its foot level at the chin. usage: rushmore_cut.py photo out.png poly.json"""
import json
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFilter
photo, out, spec = sys.argv[1], sys.argv[2], json.load(open(sys.argv[3]))
im = Image.open(photo).convert("RGB")
a = np.asarray(im).astype(int)
r, g, b = a[..., 0], a[..., 1], a[..., 2]
sky = (b > r + 35) & (b > g + 8)
sky[spec.get("sky_floor", 10**6):, :] = False      # below the sky, a blue shadow is rock
poly = Image.new("L", im.size, 0)
ImageDraw.Draw(poly).polygon([tuple(p) for p in spec["polygon"]], fill=255)
poly = poly.filter(ImageFilter.GaussianBlur(spec.get("feather", 1.5)))
alpha = np.asarray(poly).astype(np.float32)
sky_soft = np.asarray(Image.fromarray((sky * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(3))
                      .filter(ImageFilter.GaussianBlur(1.0))).astype(np.float32) / 255
alpha *= 1 - sky_soft
chin = spec["chin_y"]
alpha[chin:, :] = 0
alpha[alpha < 24] = 0
ys, xs = np.nonzero(alpha > 127)
box = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, chin)
rgba = im.copy()
rgba.putalpha(Image.fromarray(alpha.clip(0, 255).astype(np.uint8)))
cut = rgba.crop(box)
cut.save(out, optimize=True)
print(json.dumps({"crop_box": box, "size": cut.size, "width_per_height": round(cut.size[0] / cut.size[1], 4)}))
