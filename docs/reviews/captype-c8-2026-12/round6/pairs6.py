"""pairs6.py <out dir> <the stream's scratch folder (it holds r5/ and r6/)>: slide 02 (IG | FB), round 5 | round 6, per palette, half size JPEG (q88)."""
import sys
from pathlib import Path
from PIL import Image
S = Path(sys.argv[2]); out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
N = "social__gol_gumbaz_whispering_gallery_1793278143__{}_slide_02.png"
for b in ("default", "second", "second-colours"):
    for cp, key in (("ig", "carousel_carousel"), ("fb", "fb_carousel")):
        ims = [Image.open(S / d / "png" / N.format(key)).convert("RGB") for d in (f"r5/final_r5_{b}", f"r6/probe_r6_{b}")]
        w, h = ims[0].size; c = Image.new("RGB", (w * 2 + 16, h), (128, 128, 128))
        for i, im in enumerate(ims): c.paste(im, (i * (w + 16), 0))
        c.resize((c.width // 2, c.height // 2), Image.Resampling.LANCZOS).save(out / f"gol_slide02_{cp}_{b}_r5_r6.jpg", quality=88)
print("ok")
