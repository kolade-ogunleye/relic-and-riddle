"""The cut-out before | after: rc85 and the shipped cut-out on a dark and a light ground (half size), and the crown and
torch at full size. usage: python cutout_sheets.py <rc85.png> <now.png> <out_dir>"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

old, new, out = Image.open(sys.argv[1]).convert("RGBA"), Image.open(sys.argv[2]).convert("RGBA"), Path(sys.argv[3])
DARK, LIGHT = (11, 13, 16, 255), (232, 228, 220, 255)


def on(im, ground):
    bg = Image.new("RGBA", im.size, ground)
    bg.alpha_composite(im)
    return bg.convert("RGB")


cells = [("rc85, dark", on(old, DARK)), ("rc85, light", on(old, LIGHT)), ("now, dark", on(new, DARK)),
         ("now, light", on(new, LIGHT))]
w, h = old.width // 2, old.height // 2
sheet = Image.new("RGB", (4 * (w + 10) + 10, h + 40), (30, 30, 30))
d = ImageDraw.Draw(sheet)
for i, (label, im) in enumerate(cells):
    x = 10 + i * (w + 10)
    sheet.paste(im.resize((w, h), Image.LANCZOS), (x, 30))
    d.text((x, 8), label, fill=(230, 230, 230))
sheet.save(out / "cutout_before_after.jpg", quality=88)
box = (150, 0, 420, 330)
crown = [on(old.crop(box), DARK), on(new.crop(box), DARK), on(new.crop(box), LIGHT)]
cw, ch = crown[0].size
sheet = Image.new("RGB", (3 * (cw + 10) + 10, ch + 40), (30, 30, 30))
d = ImageDraw.Draw(sheet)
for i, (label, im) in enumerate(zip(("rc85, dark", "now, dark", "now, light"), crown, strict=True)):
    sheet.paste(im, (10 + i * (cw + 10), 30))
    d.text((10 + i * (cw + 10), 8), label, fill=(230, 230, 230))
sheet.save(out / "cutout_crown_full_size.jpg", quality=90)
base = (0, 1300, old.width, old.height)
rows = [on(old.crop(base), DARK), on(new.crop(base), DARK)]
sheet = Image.new("RGB", (2 * (old.width + 10) + 10, base[3] - base[1] + 40), (30, 30, 30))
d = ImageDraw.Draw(sheet)
for i, (label, im) in enumerate(zip(("rc85 base, dark", "now (faded at the crop's sides), dark"), rows, strict=True)):
    sheet.paste(im, (10 + i * (old.width + 10), 30))
    d.text((10 + i * (old.width + 10), 8), label, fill=(230, 230, 230))
sheet.save(out / "cutout_base_full_size.jpg", quality=90)
