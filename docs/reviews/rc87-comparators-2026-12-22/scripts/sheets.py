"""Before | after sheets per surface (half size JPEG): rows are runs, columns before and after.
usage: python sheets.py <before_dir> <after_dir> <out_dir>"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

before, after, out = (Path(p) for p in sys.argv[1:4])
out.mkdir(parents=True, exist_ok=True)
RUNS = [("kailasa_107ft", "Kailasa Temple 107 ft"), ("derinkuyu_280ft", "Derinkuyu about 280 ft deep"),
        ("colossi_60ft", "Colossi of Memnon 60 ft (worst case)"), ("sweep_20ft", "20 ft sweep (subject name)")]
try:
    font = ImageFont.truetype("arial.ttf", 22)
except OSError:
    font = ImageFont.load_default()
for fmt in ("916", "169", "carousel"):
    cells = []
    for key, title in RUNS:
        row = []
        for side, d in (("before", before), ("after", after)):
            p = d / f"{key}_{fmt}.png"
            im = Image.open(p).convert("RGB") if p.is_file() else None
            row.append((f"{title}: {side}" + ("" if im else " (declined: no scale graphic)"), im))
        cells.append(row)
    w = max(im.width for row in cells for _, im in row if im) // 2
    h = max(im.height for row in cells for _, im in row if im) // 2
    sheet = Image.new("RGB", (2 * w + 30, len(cells) * (h + 40) + 10), (30, 30, 30))
    d = ImageDraw.Draw(sheet)
    for r, row in enumerate(cells):
        for c, (label, im) in enumerate(row):
            x, y = 10 + c * (w + 10), 10 + r * (h + 40)
            d.text((x, y), label, fill=(230, 230, 230), font=font)
            if im:
                sheet.paste(im.resize((im.width // 2, im.height // 2)), (x, y + 30))
    sheet.save(out / f"sheet_{fmt}.jpg", quality=82)
    print(out / f"sheet_{fmt}.jpg", sheet.size)
