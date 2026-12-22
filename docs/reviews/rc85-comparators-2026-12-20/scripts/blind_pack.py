"""Blind-test pack: one 60 ft subject (Colossi of Memnon, its real fact) drawn against each candidate landmark photo.
usage: python blind_pack.py <repo> <outdir> <work-dir-with-cutouts>"""
import json
import random
import sys
from pathlib import Path
repo, outdir, work = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
sys.path.insert(0, str(repo))
from src import graphics, reference_facts  # noqa: E402
from src.refusal import collecting  # noqa: E402
FACT = {"value": 60.0, "unit": "ft", "dimension": "height", "subject": "Colossi of Memnon", "approximate": False}
CANDIDATES = {
    "lincoln_statue": {"id": "R_LINCOLN_STATUE", "label": "Statue of Abraham Lincoln (seated)", "feet": 19.0,
                       "context": "The seated statue in the Lincoln Memorial, without its pedestal.",
                       "statement": "The National Park Service gives the Lincoln statue's height as 19 feet.",
                       "quote": "Height—19 feet; Width—19 feet", "photo": str(work / "lincoln_statue_cut.png"),
                       "source_url": "https://www.nps.gov/linc/learn/historyculture/lincoln-memorial-building-statistics.htm"},
    "lincoln_memorial": {"id": "R_LINCOLN_MEMORIAL", "label": "Lincoln Memorial (building)", "feet": 99.0,
                         "context": "Above grade at the foot of the terrace walls.",
                         "statement": "The National Park Service gives the Lincoln Memorial's height as 99 feet above grade at the foot of its terrace walls.",
                         "quote": "99 feet above grade at foot of terrace walls", "photo": str(work / "lincoln_memorial_cut.png"),
                         "source_url": "https://www.nps.gov/linc/learn/historyculture/lincoln-memorial-building-statistics.htm"},
}
RUSH = next(r for r in reference_facts.references() if r["id"] == "R_RUSHMORE_HEAD")
CANDIDATES["mount_rushmore"] = dict(RUSH, photo=str(repo / "data" / RUSH["photo"]))
graphics.VIDEO_FPS = 1
graphics.graded_frame = lambda frame, work, vignette=False: None
state = {}
def fake_encode(frames, path, n, width=1080, height=1920):
    last = None
    for last in frames:
        pass
    state["frame"] = last.convert("RGB")
    return path
graphics._encode = fake_encode
rng = random.Random(20261220)
names = list(CANDIDATES)
rng.shuffle(names)
letters = dict(zip("ABC", names))
outdir.mkdir(parents=True, exist_ok=True)
(outdir / "key").mkdir(exist_ok=True)
log = {}
for letter, name in letters.items():
    ref = CANDIDATES[name]
    reference_facts.references = lambda ref=ref: [ref]
    graphics._PHOTO_CACHE.clear()
    graphics.pick_reference = lambda feet, fact=None, ref=ref: (ref["label"], ref["feet"], ref["source_url"])
    for fmt, args in (("916", (1080, 1920)), ("169", (1920, 1080)), ("carousel", (1296, 1100))):
        state.clear()
        kw = {"drawing_floor": graphics.diagram_label_floor(1440)} if fmt == "carousel" else {}
        try:
            with collecting() as omitted:
                graphics.render_scale(dict(FACT), outdir / f"{letter}_{fmt}.mp4", *args, **kw)
            state["frame"].save(outdir / f"{letter}_{fmt}.png")
            log[f"{letter}_{fmt}"] = [str(o) for o in omitted]
        except Exception as e:  # noqa: BLE001
            log[f"{letter}_{fmt}"] = [f"ERROR {type(e).__name__}: {e}"]
        print(letter, fmt, len(log[f"{letter}_{fmt}"]))
(outdir / "key" / "KEY.json").write_text(json.dumps({"letters": letters, "omitted": log, "seed": 20261220,
    "note": "Mount Rushmore uses the repo's own cut-out (data/comparators/mount_rushmore_washington.png); the Lincoln cut-outs are scratch work, not wired"},
    indent=1), encoding="utf-8")
