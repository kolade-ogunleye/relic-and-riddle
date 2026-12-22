"""How large each photo landmark is drawn, against its source pixels (rc87 fix 7): the scale graphic's paste height
over the cut-out's rows, at every format and across the band where the landmark is drawn.
usage: python upscale.py <repo> <out.json>"""
import json
import os
import sys
from pathlib import Path

repo, out = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(repo))
os.chdir(repo)
from src import graphics, reference_facts  # noqa: E402
from src.refusal import collecting  # noqa: E402

graphics.VIDEO_FPS = 1
graphics.graded_frame = lambda frame, work, vignette=False: None


def _encode(frames, path, n, width=1080, height=1920):
    for _ in frames:
        pass
    return path


graphics._encode = _encode
seen = []
real = graphics._paste_photo


def spy(d, photo, cx, base_y, h, colour):
    if tuple(colour) == tuple(graphics.brand.STONE_LT):
        seen.append((h, photo.height))
    return real(d, photo, cx, base_y, h, colour)


graphics._paste_photo = spy
rows = {}
for v in (102, 107, 120, 150, 200, 250, 280, 305, 400, 600, 900):
    for dim in ("height", "depth"):
        fact = {"value": float(v), "unit": "ft", "dimension": dim, "subject": "Test subject", "approximate": False}
        ref = reference_facts.selected_reference(fact)
        if not ref or not ref.get("photo"):
            continue
        for fmt, args in (("916", (1080, 1920)), ("169", (1920, 1080)), ("carousel", (1296, 1100))):
            seen.clear()
            kw = {"drawing_floor": graphics.diagram_label_floor(1440)} if fmt == "carousel" else {}
            with collecting():
                graphics.render_scale(dict(fact), Path(os.environ.get("TEMP", ".")) / "u.mp4", *args, **kw)
            if seen:
                h, src = max(seen)
                rows[f"{v}ft_{dim}_{fmt}"] = {"ref": ref["id"], "drawn_px": round(h, 1), "source_px": src,
                                             "scale": round(h / src, 3)}
                print(f"{v}ft {dim} {fmt}", rows[f"{v}ft_{dim}_{fmt}"], flush=True)
worst = max(rows.values(), key=lambda r: r["scale"])
out.write_text(json.dumps({"rows": rows, "worst": worst}, indent=1), encoding="utf-8")
print("worst", worst)
