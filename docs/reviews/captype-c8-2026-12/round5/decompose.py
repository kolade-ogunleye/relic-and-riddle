"""decompose.py <tree> <probe dir>...: the FB slide 02 accent elements measured through each step of the platform
re-encode (downscale only; + JPEG q70 4:4:4; + 4:2:0 = platform_encode), glyph mask from the delivered pixels."""
import io, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import numpy as np
from PIL import Image
from src.typography import text_contrast
from src.multi_format import platform_encode
def chain(im, sub, jpeg=True):
    w, h = im.size
    s = im.resize((960, round(h * 960 / w)), Image.Resampling.LANCZOS)
    if jpeg:
        b = io.BytesIO(); s.save(b, "JPEG", quality=70, subsampling=sub); b.seek(0); s = Image.open(b).convert("RGB")
    return s.resize((w, h), Image.Resampling.BICUBIC)
for d in sys.argv[2:]:
    d = Path(d)
    rec = [r for r in json.load(open(d / "probe.json")) if "carousel_fb" in r["path"] and "slide_02" in r["path"]][0]
    png = next((d / "png").glob("*fb_carousel_slide_02.png"))
    im = Image.open(png).convert("RGB")
    steps = {"delivered": im, "down": chain(im, 0, False), "down+q70 444": chain(im, 0), "down+q70 420": chain(im, 2),
             "platform_encode": platform_encode(im)}
    arr = np.asarray(im).astype(int)
    print(d.name, png.name)
    for e in rec["els"]:
        if tuple(e["fill"]) != (48, 182, 242):
            continue
        x0, y0, x1, y1 = e["box"]
        sub = arr[y0:y1, x0:x1]
        mask = ((np.abs(sub - np.array(e["fill"])).sum(axis=2) < 90) * 255).astype(np.uint8)
        vals = {k: round(text_contrast(np.asarray(v), mask, (x0, y0), tuple(e["fill"])) or 0, 2) for k, v in steps.items()}
        # stroke: median horizontal run of the mask
        runs = []
        for row in (mask > 0):
            r = np.diff(np.concatenate([[0], row.astype(int), [0]])); s, t = np.where(r == 1)[0], np.where(r == -1)[0]
            runs += list(t - s)
        print(f"  {e['el']:7} {e['text'][:22]!r:26} h={y1-y0:4} stroke~{int(np.median(runs)) if runs else 0:3}px"
              f" probe platform={e['platform']:.2f}  " + "  ".join(f"{k}={v}" for k, v in vals.items()))
