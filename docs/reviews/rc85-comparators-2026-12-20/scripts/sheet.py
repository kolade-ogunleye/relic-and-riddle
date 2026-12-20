"""Before/after sheet, half size: one row per fact, columns 9:16 before|after, 16:9 before|after, carousel before|after."""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
before, after, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
keys = sys.argv[4].split(",")
fmts = sys.argv[5].split(",") if len(sys.argv) > 5 else ["916", "169", "carousel"]
H = {"916": 960, "169": 540, "carousel": 550}
font = ImageFont.load_default(size=28)
rows = []
for k in keys:
    tiles = []
    for f in fmts:
        for tag, d in (("before", before), ("after", after)):
            p = d / f"{k}_{f}.png"
            if p.exists():
                im = Image.open(p).convert("RGB"); im = im.resize((im.width // 2, im.height // 2), Image.LANCZOS)
            else:
                im = Image.new("RGB", (540 if f == "916" else 960 if f == "169" else 648, H[f]), (60, 60, 60))
                ImageDraw.Draw(im).text((20, 40), "declined (no graphic)", fill=(255, 200, 0), font=font)
            lab = Image.new("RGB", (im.width, 40), (0, 0, 0))
            ImageDraw.Draw(lab).text((8, 4), f"{k} {f} {tag}", fill=(255, 255, 0), font=font)
            t = Image.new("RGB", (im.width, im.height + 40)); t.paste(lab, (0, 0)); t.paste(im, (0, 40)); tiles.append(t)
    w = sum(t.width for t in tiles) + 10 * len(tiles); h = max(t.height for t in tiles)
    row = Image.new("RGB", (w, h), (30, 30, 30)); x = 0
    for t in tiles:
        row.paste(t, (x, 0)); x += t.width + 10
    rows.append(row)
W = max(r.width for r in rows); sheet = Image.new("RGB", (W, sum(r.height + 10 for r in rows)), (30, 30, 30)); y = 0
for r in rows:
    sheet.paste(r, (0, y)); y += r.height + 10
sheet.save(out, quality=88)
print(sheet.size)
