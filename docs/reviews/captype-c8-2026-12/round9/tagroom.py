"""tagroom.py <tree> <tagcount json>: each drawn tagline's tracked width at 40 against its room (the nearest to a cut)."""
import json, sys
tree, src = sys.argv[1:3]
sys.dont_write_bytecode = True
sys.path.insert(0, tree)
from PIL import Image, ImageDraw
from src import brand, cover_design as cd
from src.typography import get_font
d = json.load(open(src, encoding="utf-8"))
m = ImageDraw.Draw(Image.new("RGB", (10, 10)))
rows = []
for run, v in d.items():
    for c in v["calls"]:
        f = get_font(brand.TEXT_FONT, 40, role="body")
        room = c["width"] - cd.TAGLINE_TRACK * max(0, len(c["text"]) - 1)
        rows.append((m.textlength(c["text"], font=f) / room, run, c["text"], c["width"]))
rows.sort(reverse=True)
for r in rows[:6]:
    print("%.3f" % r[0], r[1], repr(r[2]), r[3])
print("n", len(rows), "max fill %.3f" % rows[0][0])
