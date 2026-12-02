"""Reviewer (layout c8): redraw every dev Story frame / carousel / FB carousel slide on a labelled photograph from
its recipe in <tree>, in mode real or marker. Marker mode paints the LABELLED subject box of `photo` pure magenta and of
`photo_next` pure cyan at load time (PIL.Image.open patched), so the drawn subject is read on the pixels, not from the
renderer's own layout record.

python mk_social.py <tree> <dev> <out> <mode real|marker> [palette]
"""
import hashlib
import json
import os
import socket
import sys
from pathlib import Path

tree, dev, out, mode = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
pal = sys.argv[5] if len(sys.argv) > 5 else "default"
os.environ.update(FONT_SIZE="80", PYTHONIOENCODING="utf-8", RR_FIXTURE_REPO=str(dev))


def _off(*a, **k):
    raise OSError("network blocked (review)")


socket.create_connection = _off
socket.socket.connect = _off
sys.path.insert(0, str(tree))
sys.path.insert(0, str(tree / "docs/reviews/quality-fixes-2026-11/QF-35a"))
sys.path.insert(0, str(tree / "docs/reviews/freeze-system-2026-11-15"))
sys.path.insert(0, str(tree / "docs/reviews/freeze-panel-2026-11-04/fixtures"))
LABELS = {l["sha256"]: l for l in json.loads(
    Path(r"C:/tmp/qf-w-layoutfix-c8/docs/reviews/freeze-system-2026-11-15/corpus/subject/subject_labels.json")
    .read_text(encoding="utf-8"))}
from src import brand  # noqa: E402
if pal != "default":
    import render_surfaces as rs  # noqa: E402
    cfg = rs.second_brand(brand, "Montserrat" if pal == "second" else None)
    try:
        brand.configure(cfg, validate=False)
    except TypeError:
        brand.configure(cfg)
from PIL import Image, ImageDraw, ImageOps  # noqa: E402

_SHA = {}


def sha(p):
    p = str(Path(p).resolve()).lower()
    if p not in _SHA:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            while c := f.read(1 << 16):
                h.update(c)
        _SHA[p] = h.hexdigest()
    return _SHA[p]


PAINT = {}   # resolved lower path -> colour
_open = Image.open


def _patched(fp, *a, **k):
    key = None
    if isinstance(fp, (str, os.PathLike)):
        key = str(Path(fp).resolve()).lower()
    if key and key in PAINT:
        with _open(fp, *a, **k) as im:
            whole = ImageOps.exif_transpose(im).convert("RGB")
        lab = LABELS[sha(fp)]
        W, H = whole.size
        b = lab["box"]
        ImageDraw.Draw(whole).rectangle((b[0] * W, b[1] * H, b[2] * W - 1, b[3] * H - 1), fill=PAINT[key])
        return whole
    return _open(fp, *a, **k)


if mode == "marker":
    Image.open = _patched
from src import multi_format as mf  # noqa: E402
from src.multi_format import MultiFormatGenerator  # noqa: E402

gen = MultiFormatGenerator()
out.mkdir(parents=True, exist_ok=True)
retired = tuple(getattr(mf, "RETIRED_STORY_FRAMES", ()))
KINDS = os.environ.get("KINDS", "story,carousel,fb").split(",")
for kind, sub in (("story", "stories"), ("carousel", "carousel"), ("fb", "carousel_fb")):
    if kind not in KINDS:
        continue
    for f in sorted((dev / "output").glob(f"run_*/{sub}/still_layout.json")):
        recs = json.loads(f.read_text(encoding="utf-8"))
        live = {k: v for k, v in recs.items() if (v.get("recipe") or {}) and not (kind == "story" and k in retired)}
        ordered = sorted([v["recipe"] for v in live.values()], key=lambda r: int(r.get("index", 0)))
        if not ordered:
            continue
        title_px = mf.story_title_px([r["slide"] for r in ordered], poll={}) if kind == "story" else None
        run = f.parent.parent.name
        if os.environ.get("ONLY") and os.environ["ONLY"] not in run:
            continue
        for name, rec in sorted(live.items()):
            r = rec["recipe"]
            ph = [Path(r["photo"])] + ([Path(r["photo_next"])] if kind != "story" and r.get("photo_next") else [])
            if not all(p.is_file() for p in ph):
                continue
            labs = [LABELS.get(sha(p)) for p in ph]
            if False:
                continue
            PAINT.clear()
            for p, lab, col in zip(ph, labs, ((255, 0, 255), (0, 255, 255))):
                if lab and str(p.resolve()).lower() not in PAINT:
                    PAINT[str(p.resolve()).lower()] = col
            stem = f"{run.split('_')[-1]}__{kind}__{Path(name).stem}"
            try:
                if kind == "story":
                    r2 = dict(r, count=len(ordered))
                    im, lay = gen._render_story_frame(ph[0], r2["slide"], int(r2["index"]), int(r2["count"]), {},
                                                      tight=bool(rec.get("tight")),
                                                      title_px=int(r2.get("title_px") or title_px or 0) or None)
                else:
                    im, lay = gen._render_carousel_slide(
                        r["archetype"], ph[0], Path(r["photo_next"]), r["card"], int(r["index"]),
                        int(r["total"]), r.get("poll") or {}, r.get("share") or "", bool(r.get("facebook")),
                        tight=bool(rec.get("tight")), subject=r.get("subject") or "",
                        heading_frame=int(r.get("heading_frame") or 2), lead=r.get("lead"),
                        window=int(r.get("window") or 0))
            except Exception as e:  # noqa: BLE001
                print("REFUSED", stem, type(e).__name__, str(e)[:120], flush=True)
                continue
            im.convert("RGB").save(out / f"{stem}.png")
            meta = getattr(lay, "meta", {}) or {}
            info = {"run": run, "kind": kind, "frame": name, "archetype": r.get("archetype"),
                    "photos": [str(p) for p in ph],
                    "labels": [({"box": l["box"], "kind": l["kind"], "id": l["id"]} if l else None) for l in labs],
                    "meta": meta,
                    "elements": [{"name": e.get("name"), "box": e.get("box")} for e in (getattr(lay, "elements", None) or [])]}
            if kind != "story":
                mp = ((getattr(lay, "plates", None) or {}).get("header_brand") or [None])[0]
                if mp is not None:
                    try:
                        v = mp.measure(mf.platform_encode(im.convert("RGB")))
                        info["masthead_platform_contrast"] = None if v is None else round(float(v), 2)
                    except Exception as e:  # noqa: BLE001
                        info["masthead_platform_contrast_err"] = str(e)[:80]
            (out / f"{stem}.json").write_text(json.dumps(info, default=str, indent=1), encoding="utf-8")
            print(stem, flush=True)
