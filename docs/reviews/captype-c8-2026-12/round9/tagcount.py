"""tagcount.py <tree> <dev> <runs file> <out json>: every Reel-cover tagline drawn on the dev runs' covers
(VisualEngine.generate_thumbnails, style badge, as the offtoken collector renders them), its original and drawn text,
size and whether fit_text shortened it; with the cover's own shortened record."""
import json, sys, tempfile
from pathlib import Path
tree, dev, runs_file, out = sys.argv[1:5]
sys.dont_write_bytecode = True
sys.path.insert(0, tree)
import logging; logging.disable(logging.WARNING)
from PIL import Image
from src import cover_design as cd
from src.visual_engine import VisualEngine
runs = open(runs_file).read().strip().split(",")
real = cd._tagline_lines
calls = []


def spy(measure, text, width, size, minimum=cd.TAGLINE_MIN):
    lines, font, short = real(measure, text, width, size, minimum)
    calls.append({"text": text, "drawn": list(lines), "size": getattr(font, "size", None), "short": bool(short),
                  "width": width})
    return lines, font, short


cd._tagline_lines = spy
flat = Path(tempfile.mkdtemp()) / "_flat.jpg"
Image.new("RGB", (1440, 1800), (96, 92, 88)).save(flat, quality=95)
res = {}
for name in runs:
    run = Path(dev) / "output" / name
    payload = json.loads((run / "verified_script.json").read_text(encoding="utf-8"))
    beats = sorted(p for p in (run / "beat_images").glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png")) \
        if (run / "beat_images").is_dir() else []
    photo = beats[0] if beats else flat
    calls.clear()
    d = Path(tempfile.mkdtemp())
    err = None
    try:
        VisualEngine().generate_thumbnails(photo, payload, d, variants=False, style="badge")
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {str(e)[:200]}"
    tag = None
    for k in ("thumbnail", "cover", "reel_cover"):
        if isinstance(payload.get(k), dict) and payload[k].get("tagline"):
            tag = payload[k]["tagline"]
    res[name] = {"tagline_in_copy": tag, "calls": list(calls), "error": err}
    print(name, [(c["text"], c["drawn"], c["size"], c["short"]) for c in calls], err, flush=True)
json.dump(res, open(out, "w", encoding="utf-8", newline="\n"), indent=1, ensure_ascii=False)
