"""pairs8.py <before dir> <after dir> <out dir>: half-size before|after JPEGs per surface, and 320-px YouTube strips."""
import sys
from pathlib import Path
from PIL import Image, ImageChops
a, b, o = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]); o.mkdir(parents=True, exist_ok=True)
rows = []
for p in sorted(a.glob("*.png")):
    if p.name.startswith("_"):
        continue
    x, y = Image.open(p).convert("RGB"), Image.open(b / p.name).convert("RGB")
    box = ImageChops.difference(x, y).getbbox()
    rows.append((p.name, box))
    w, h = x.width // 2, x.height // 2
    out = Image.new("RGB", (2 * w + 12, h), (255, 255, 255))
    out.paste(x.resize((w, h), Image.LANCZOS), (0, 0)); out.paste(y.resize((w, h), Image.LANCZOS), (w + 12, 0))
    out.save(o / (p.stem + "_before_after.jpg"), quality=85)
    if "youtube" in p.name:
        s = [im.resize((320, 180), Image.LANCZOS) for im in (x, y)]
        out = Image.new("RGB", (652, 180), (255, 255, 255)); out.paste(s[0], (0, 0)); out.paste(s[1], (332, 0))
        out.save(o / (p.stem + "_at320_before_after.png"))
for n, box in rows:
    print(n, "unchanged" if box is None else f"changed in {box}")
