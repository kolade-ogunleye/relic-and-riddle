"""Render the scale graphic's last frame for real facts at 9:16, 16:9 and the carousel drawing (no encode).
usage: python render_facts.py <repo> <outdir> [refs_override.json]"""
import json
import sys
from pathlib import Path
repo, outdir = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(repo))
import os
os.chdir(repo)
from src import graphics, reference_facts  # noqa: E402
from src.refusal import collecting  # noqa: E402
FACTS = {
    "colossi_60ft": {"value": 60.0, "unit": "ft", "dimension": "height", "subject": "Colossi of Memnon", "approximate": False},
    "kailasa_107ft": {"value": 107.0, "unit": "ft", "dimension": "height", "subject": "Kailasa Temple", "approximate": False},
    "obelisk_138ft": {"value": 138.0, "unit": "ft", "dimension": "length", "subject": "Unfinished obelisk", "approximate": False},
    "golgumbaz_178ft": {"value": 178.0, "unit": "ft", "dimension": "height", "subject": "Mausoleum of Mohammed Adil Shah", "approximate": False},
    "derinkuyu_280ft": {"value": 280.0, "unit": "ft", "dimension": "depth", "subject": "Derinkuyu underground city", "approximate": True},
    "pharos_330ft": {"value": 330, "unit": "ft", "dimension": "height", "subject": "Lighthouse of Alexandria (Pharos)", "approximate": True},
}
if len(sys.argv) > 3:
    spec = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8"))
    FACTS = spec["facts"]
    refs = spec["references"]
    reference_facts.references = lambda: refs
    reference_facts.INACTIVE = frozenset(spec.get("inactive", []))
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
outdir.mkdir(parents=True, exist_ok=True)
log = {}
for key, fact in FACTS.items():
    for fmt, args in (("916", (1080, 1920)), ("169", (1920, 1080)), ("carousel", (1296, 1100))):
        state.clear()
        kw = {"drawing_floor": graphics.diagram_label_floor(1440)} if fmt == "carousel" else {}
        out = outdir / f"{key}_{fmt}.mp4"
        try:
            with collecting() as omitted:
                r = graphics.render_scale(dict(fact), out, *args, **kw)
            if "frame" in state:
                state["frame"].save(outdir / f"{key}_{fmt}.png")
            ref = reference_facts.selected_reference(fact)
            log[f"{key}_{fmt}"] = {"rendered": bool(r), "reference": ref and ref["id"], "omitted": [str(o) for o in omitted]}
        except Exception as e:  # noqa: BLE001
            log[f"{key}_{fmt}"] = {"rendered": False, "error": f"{type(e).__name__}: {e}"[:400]}
        print(key, fmt, log[f"{key}_{fmt}"].get("reference"), log[f"{key}_{fmt}"].get("error", "")[:160])
(outdir / "render_log.json").write_text(json.dumps(log, indent=1), encoding="utf-8")
