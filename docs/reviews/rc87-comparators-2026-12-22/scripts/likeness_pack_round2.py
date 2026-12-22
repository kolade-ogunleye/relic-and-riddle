"""Blind likeness pack (rc87 fix 5): unlabelled crops of the Statue of Liberty cut-out as the scale graphic renders it
(the render's own last frame, kept only inside the landmark's outline so no word, bar or figure shows), at every
format and its smallest 9:16 size, shuffled with decoys. The key stays in <out>/key/ (never shown to the namer).
usage: python likeness_pack.py <repo> <out> <decoy photos...>"""
import json
import os
import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

repo, out = Path(sys.argv[1]), Path(sys.argv[2])
decoy_photos = [Path(p) for p in sys.argv[3:]]
sys.path.insert(0, str(repo))
os.chdir(repo)
from src import brand, graphics, reference_facts  # noqa: E402
from src.refusal import collecting  # noqa: E402

graphics.VIDEO_FPS = 1
graphics.graded_frame = lambda frame, work, vignette=False: None
state = {}


def _encode(frames, path, n, width=1080, height=1920):
    last = None
    for last in frames:
        pass
    state["frame"] = last.convert("RGB")
    return path


graphics._encode = _encode
real = graphics._paste_photo


def spy(d, photo, cx, base_y, h, colour):
    if tuple(colour) == tuple(brand.STONE_LT):
        state["paste"] = (cx, base_y, h)
    return real(d, photo, cx, base_y, h, colour)


graphics._paste_photo = spy
LIB = next(r for r in reference_facts.references() if r["id"] == "R_LIBERTY")
CASES = [   # (name, fact, size, kwargs): production's facts, and the smallest the statue is now drawn (PHOTO_MAX_RATIO 2:
            # 610 ft, pyramid excluded)
    ("kailasa_916", 107, "height", (1080, 1920), {}, []),
    ("kailasa_169", 107, "height", (1920, 1080), {}, []),
    ("kailasa_carousel", 107, "height", (1296, 1100), {"carousel": True}, []),
    ("derinkuyu_916", 280, "depth", (1080, 1920), {}, []),
    ("smallest_916", 610, "height", (1080, 1920), {}, ["R_PYRAMID"]),
    ("smallest_169", 610, "height", (1920, 1080), {}, ["R_PYRAMID"]),
    ("smallest_carousel", 610, "height", (1296, 1100), {"carousel": True}, ["R_PYRAMID"]),
    ("mid_169", 500, "height", (1920, 1080), {}, ["R_PYRAMID"]),
    ("mid_916", 500, "height", (1080, 1920), {}, ["R_PYRAMID"]),
]
crops = []
for name, v, dim, size, kw, gone in CASES:
    state.clear()
    fact = {"value": float(v), "unit": "ft", "dimension": dim, "subject": "Test subject", "approximate": False,
            reference_facts.EXCLUDED: gone}
    assert reference_facts.selected_reference(fact)["id"] == "R_LIBERTY", name
    extra = {"drawing_floor": graphics.diagram_label_floor(1440)} if kw.get("carousel") else {}
    with collecting():
        graphics.render_scale(fact, Path(os.environ.get("TEMP", ".")) / "lk.mp4", *size, **extra)
    frame, (cx, base_y, h) = state["frame"], state["paste"]
    mask = graphics.landmark_mask(frame.size, LIB["label"], cx, base_y, h, pad=2)
    ys, xs = np.nonzero(mask)
    box = (xs.min() - 6, ys.min() - 6, xs.max() + 7, ys.max() + 7)
    ink = Image.new("RGB", frame.size, brand.INK)
    ink.paste(frame, (0, 0), Image.fromarray((mask * 255).astype(np.uint8)))
    crops.append({"truth": "Statue of Liberty (render)", "case": name, "drawn_px": round(h), "im": ink.crop(box)})
    print(name, round(h), box, flush=True)


def drawn(label, h):
    w = int(h * graphics._silhouette_width(label)) + 24
    im = Image.new("RGB", (w, int(h) + 24), brand.INK)
    graphics._silhouette(ImageDraw.Draw(im, "RGBA"), label, w / 2, h + 12, h, brand.STONE_LT)
    return im


labels = {r["id"]: r["label"] for r in reference_facts.references()}
for h in (900, 300):
    crops.append({"truth": "decoy: Great Pyramid drawing", "drawn_px": h, "im": drawn(labels["R_PYRAMID"], h * 0.5)})
    crops.append({"truth": "decoy: person drawing", "drawn_px": h, "im": drawn(labels["R_US_HEIGHT"], h * 0.4)})
    crops.append({"truth": "decoy: Mount Rushmore head cut-out (inactive)", "drawn_px": h,
                  "im": drawn(labels["R_RUSHMORE_HEAD"], h * 0.6)})
for p in decoy_photos:
    with Image.open(p) as im:
        im = im.convert("RGB")
        im.thumbnail((500, 700))
        crops.append({"truth": f"decoy: production photo {p.parent.parent.name}/{p.name}", "drawn_px": im.height,
                      "im": im})
random.Random(51923).shuffle(crops)
(out / "pack").mkdir(parents=True, exist_ok=True)
(out / "key").mkdir(parents=True, exist_ok=True)
key = {}
for k, c in enumerate(crops, 1):
    name = f"crop_{k:02d}.png"
    c["im"].save(out / "pack" / name)
    key[name] = {kk: vv for kk, vv in c.items() if kk != "im"}
(out / "key" / "KEY.json").write_text(json.dumps(key, indent=1), encoding="utf-8")
print(len(crops), "crops")
