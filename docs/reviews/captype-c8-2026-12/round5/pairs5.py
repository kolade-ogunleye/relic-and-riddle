"""pairs5.py: half-size before/after JPEGs for round 5: the Nazca 1793247464 FB (and IG) cover, round 2 | round 4 | round 5
(default palette; base drew no Nazca deck in these renders), and the Gol Gumbaz slide 02, IG and FB, base | round 4 | round 5 in each palette."""
import os
import sys
from PIL import Image, ImageDraw
# python pairs5.py <the stream's scratch folder> (it holds r3/, r4/ and r5/); the pairs go to stills/ beside this file
S = sys.argv[1].rstrip("/\\") + "/"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stills") + os.sep; os.makedirs(OUT, exist_ok=True)
def pair(paths, labels, out):
    ims = [Image.open(p).convert("RGB") for p in paths]
    w, h = ims[0].size; hw, hh = w // 2, h // 2
    o = Image.new("RGB", (len(ims) * hw, hh + 30), "white"); d = ImageDraw.Draw(o)
    for i, (im, lab) in enumerate(zip(ims, labels)):
        o.paste(im.resize((hw, hh)), (i * hw, 30)); d.text((i * hw + 8, 8), lab, fill="black")
    o.save(OUT + out, quality=82)
L = ("base 1a29f7ac", "round 4 fe37eec0", "round 5")
n = "social__nazca_lines_runway_paradox_1793247464__"
for s, tag in (("fb_carousel_slide_01", "fb"), ("carousel_carousel_slide_01", "ig")):
    pair([S + f"{r}/png/{n}{s}.png" for r in ("r3/nazca_r2tip", "r4/final_r4_default", "r5/final_r5_default")],
         ("round 2 f8da1ea2", "round 4 fe37eec0", "round 5"), f"nazca_cover_{tag}_r2_r4_r5.jpg")
g = "social__gol_gumbaz_whispering_gallery_1793278143__"
for b in ("default", "second", "second-colours"):
    for s, tag in (("fb_carousel_slide_02", "fb"), ("carousel_carousel_slide_02", "ig")):
        pair([S + f"{r}_{b}/png/{g}{s}.png" for r in ("r3/final_base", "r4/final_r4", "r5/final_r5")],
             L, f"gol_stat_{tag}_{b}_base_r4_r5.jpg")
print("ok")
