"""Render the scale graphic's last frame (no encode) at 9:16, 16:9 and the carousel drawing for real facts and a
sweep across every comparator band. usage: python render_sweep.py <repo> <outdir> [keys,comma,separated]"""
import json
import os
import sys
from pathlib import Path

repo, outdir = Path(sys.argv[1]), Path(sys.argv[2])
only = set(sys.argv[3].split(",")) if len(sys.argv) > 3 else None
sys.path.insert(0, str(repo))
os.chdir(repo)
from src import graphics, reference_facts  # noqa: E402
from src.refusal import collecting  # noqa: E402

REAL = {   # facts from the fact sheets / production runs (rc85 render_facts.py)
    "colossi_60ft": {"value": 60.0, "unit": "ft", "dimension": "height", "subject": "Colossi of Memnon", "approximate": False},
    "kailasa_107ft": {"value": 107.0, "unit": "ft", "dimension": "height", "subject": "Kailasa Temple", "approximate": False},
    "obelisk_138ft": {"value": 138.0, "unit": "ft", "dimension": "length", "subject": "Unfinished obelisk", "approximate": False},
    "golgumbaz_178ft": {"value": 178.0, "unit": "ft", "dimension": "height", "subject": "Mausoleum of Mohammed Adil Shah", "approximate": False},
    "derinkuyu_280ft": {"value": 280.0, "unit": "ft", "dimension": "depth", "subject": "Derinkuyu underground city", "approximate": True},
    "pharos_330ft": {"value": 330, "unit": "ft", "dimension": "height", "subject": "Lighthouse of Alexandria (Pharos)", "approximate": True},
    "wieliczka_327m": {"value": 327.0, "unit": "m", "dimension": "depth", "subject": "Wieliczka Salt Mine", "approximate": False},
}
SWEEP = {f"sweep_{v}ft": {"value": float(v), "unit": "ft", "dimension": "height", "subject": "Test subject", "approximate": False}
         for v in (8, 15, 20, 23, 30, 40, 102, 150, 250, 450, 700, 900, 1200, 1440)}
FACTS = {**REAL, **SWEEP}
if only:
    FACTS = {k: v for k, v in FACTS.items() if k in only}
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
    ref = reference_facts.selected_reference(fact)
    for fmt, args in (("916", (1080, 1920)), ("169", (1920, 1080)), ("carousel", (1296, 1100))):
        state.clear()
        kw = {"drawing_floor": graphics.diagram_label_floor(1440)} if fmt == "carousel" else {}
        out = outdir / f"{key}_{fmt}.mp4"
        try:
            with collecting() as omitted:
                r = graphics.render_scale(dict(fact), out, *args, **kw)
            if "frame" in state:
                state["frame"].save(outdir / f"{key}_{fmt}.png")
            log[f"{key}_{fmt}"] = {"rendered": bool(r), "reference": ref and ref["id"],
                                   "omitted": [o.get("omitted") if isinstance(o, dict) else str(o) for o in omitted]}
        except Exception as e:  # noqa: BLE001
            log[f"{key}_{fmt}"] = {"rendered": False, "reference": ref and ref["id"], "error": f"{type(e).__name__}: {e}"[:400]}
        e = log[f"{key}_{fmt}"]
        print(key, fmt, e.get("reference"), e.get("rendered"), e.get("omitted"), e.get("error", "")[:160], flush=True)
(outdir / "render_log.json").write_text(json.dumps(log, indent=1), encoding="utf-8")
