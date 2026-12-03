"""probe6.py <tree> <outdir> <brand> <dev checkout> (round 6: the 0-23 px sweep on every plate drawn in the accent, every slide, IG and FB) : production's deck entry for Gol (jobs_social) with every slide's delivered and
platform contrast per plate dumped (element, text, box, fill, delivered, platform)."""
import json, runpy, sys
from pathlib import Path
tree, out, brand = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
out.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(tree))
from PIL import Image
import src.multi_format as mf
orig = mf._delivered_contrast
DUMP = []
import io
def _chain(im, sub, jpeg=True, w2=960):
    w, h = im.size
    s = im.resize((w2, round(h * w2 / w)), Image.Resampling.LANCZOS)
    if jpeg:
        b = io.BytesIO(); s.save(b, "JPEG", quality=70, subsampling=sub); b.seek(0); s = Image.open(b).convert("RGB")
    return s.resize((w, h), Image.Resampling.BICUBIC)
def steps(im):
    return {"down": _chain(im, 0, False), "down_q70_444": _chain(im, 0), "down_q70_420": _chain(im, 2),
            "full_q70_420": _chain(im, 2, True, im.size[0])}
def probe(lay, path):
    orig(lay, path)
    p = Path(path)
    try:
        with Image.open(p) as im:
            im = im.convert("RGB"); plat = mf.platform_encode(im)
    except OSError:
        return
    plates = getattr(lay, "plates", None) or {}
    rec = {"path": str(p), "els": []}
    for e in getattr(lay, "elements", []):
        for q in plates.get(e["name"], []):
            if q.empty: continue
            r = {"el": e["name"], "text": q.text, "box": list(q.box), "fill": list(q.fill),
                 "delivered": q.measure(im), "platform": q.measure(plat), "px": round(float(q.font.size), 1)}
            if "slide_02" in p.name:
                r["steps"] = {k: q.measure(v) for k, v in steps(im).items()}
            if tuple(int(v) for v in q.fill[:3]) == tuple(int(v) for v in __import__("src.brand", fromlist=["x"]).GOLD[:3]):
                # the same pixels moved down k px (k = 0..23, one 4:2:0 block at 960 is 24 px here): the plate read at
                # its moved place after the platform re-encode (phase of the 2/3 resample and the chroma grid)
                sweep = []
                for k in range(24):
                    sh = Image.new("RGB", im.size); sh.paste(im, (0, k)); sh.paste(im.crop((0, 0, im.width, 1)).resize((im.width, max(1, k))), (0, 0)) if k else None
                    o, parts, xy = q.origin, q._parts, q.xy
                    q.origin = (o[0], o[1] + k); q.xy = (xy[0], xy[1] + k); q._parts = None
                    try:
                        sweep.append(round(q.measure(mf.platform_encode(sh)) or 0, 2))
                    finally:
                        q.origin, q._parts, q.xy = o, parts, xy
                r["sweep"] = sweep
            rec["els"].append(r)
    DUMP.append(rec)
    if "slide_02" in p.name:
        plat.save(out / (p.parent.name + "_" + p.stem + "_platform.png"))
    (out / "probe.json").write_text(json.dumps(DUMP, indent=1), encoding="utf-8", newline="\n")
mf._delivered_contrast = probe
jobs = out / "jobs_social.txt"   # the one job: the Gol Gumbaz deck
jobs.write_text("social run_gol_gumbaz_whispering_gallery_1793278143\n", encoding="utf-8", newline="\n")
sys.argv = ["render_surfaces.py", str(tree), sys.argv[4], str(out / "surfaces.json"),
            "--keep", str(out / "png"), "--jobs", str(jobs), "--brand", brand]
runpy.run_path(str(tree / "docs/reviews/quality-fixes-2026-11/QF-35a/render_surfaces.py"), run_name="__main__")
