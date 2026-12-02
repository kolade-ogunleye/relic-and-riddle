"""pix8.py <tree> <dev> <out dir> [palette]: Story frames, Reel cover + grid, YouTube thumbnail for the round-8 runs."""
import sys, os, json, hashlib, tempfile
tree, dev, out = sys.argv[1], sys.argv[2], sys.argv[3]
pal = sys.argv[4] if len(sys.argv) > 4 else "default"
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
sys.dont_write_bytecode = True
sys.path.insert(0, tree); sys.path.insert(0, tree + "/docs/reviews/quality-fixes-2026-11/QF-35a")
from pathlib import Path
from PIL import Image
from src import brand
if pal != "default":
    import render_surfaces as rs
    brand.configure(rs.second_brand(brand, "Montserrat" if pal == "second" else None), validate=False)
from src.multi_format import MultiFormatGenerator
from src.visual_engine import VisualEngine
import src.multi_format as mf
RUNS = ["run_richat_structure_sahara_eye_1792737039_short", "run_tunguska_event_1908_1792930600",
        "run_unfinished_obelisk_aswan_1792993374", "run_amber_room_heist_1792805842",
        "run_gol_gumbaz_whispering_gallery_1793278143", "run_nazca_lines_runway_paradox_1792961797",
        "run_unfinished_obelisk_aswan_1793056896"]
o = Path(out); o.mkdir(parents=True, exist_ok=True)
rec = {}
for name in RUNS:
    run = Path(dev) / "output" / name
    payload = json.loads((run / "verified_script.json").read_text(encoding="utf-8"))
    beats = sorted(p for p in (run / "beat_images").glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    if beats:
        photo = beats[0]
    else:
        photo = o / "_flat.jpg"
        Image.new("RGB", (1440, 1800), (96, 92, 88)).save(photo, quality=95)
    gen = MultiFormatGenerator()
    stories = payload.get("story_slides") or []
    try:
        tp = mf.story_title_px(stories, poll={})
    except Exception:
        tp = None
    for i, sl in enumerate(stories[:1]):
        try:
            got = gen._render_story_frame(photo, sl, i, len(stories), {}, title_px=tp)
            im = got[0] if isinstance(got, tuple) else got
            im.convert("RGB").save(o / f"{name}__story01.png")
        except Exception as e:
            rec[f"{name}|story"] = repr(e)[:200]
    d = Path(tempfile.mkdtemp())
    try:
        a, b = VisualEngine().generate_thumbnails(photo, payload, d, variants=False, style="badge")
        Image.open(a).convert("RGB").save(o / f"{name}__reel.png")
    except Exception as e:
        rec[f"{name}|reel"] = repr(e)[:200]
    try:
        VisualEngine().generate_youtube_thumbnail(photo, payload, d / "yt.jpg")
        yt = d / "yt.jpg"
        Image.open(yt).convert("RGB").save(o / f"{name}__youtube.png")
    except Exception as e:
        rec[f"{name}|youtube"] = repr(e)[:200]
    print(name, flush=True)
for p in sorted(o.glob("*.png")):
    if p.name.startswith("_"): continue
    rec[p.name] = hashlib.sha256(Image.open(p).tobytes()).hexdigest()[:16]
(o / "hashes.json").write_text(json.dumps(rec, indent=1), encoding="utf-8", newline="\n")
