"""fit.py <tree> <dev> <out.json>: the number card's plan (scale step, figure px, rows) for every run whose stat-card
unit form changes, both ratios, without encoding the clip."""
import json, sys
from pathlib import Path
tree, dev, out = sys.argv[1:4]
sys.dont_write_bytecode = True; sys.path.insert(0, tree)
from src import graphics as g, figures  # noqa
RUNS = ["run_amber_room_heist_1792790550", "run_amber_room_heist_1792801257", "run_amber_room_heist_1792805842",
        "run_gol_gumbaz_whispering_gallery_1793278143", "run_nazca_lines_runway_paradox_1792961797",
        "run_richat_structure_sahara_eye_1792737039_short", "run_richat_structure_sahara_eye_1792778206",
        "run_tunguska_event_1908_1792930600", "run_unfinished_obelisk_aswan_1792993374",
        "run_unfinished_obelisk_aswan_1793056896"]
got = {}
def cap(cards, plans, bg, o, n, w, h):
    got["plans"] = [{"value": c["value"], "figure_px": p["figure_px"], "width": p["width"], "height": p["height"],
                     "rows": [r["text"] for r in p["rows"]]} for c, p in zip(cards, plans)]
    return o
g._stat_clip = cap
res = {}
for r in RUNS:
    p = json.loads((Path(dev) / "output" / r / "verified_script.json").read_text(encoding="utf-8"))
    for fmt, (w, h) in (("916", (1080, 1920)), ("169", (1920, 1080))):
        got.clear()
        try:
            g.render_stat_cards(p.get("stat_cards") or [], Path("x.mp4"), None, w, h,
                                narration=str(p.get("narration_script") or ""), lead=figures.deck_lead(p))
            res[f"{r} {fmt}"] = got.get("plans")
        except Exception as e:
            res[f"{r} {fmt}"] = f"ERROR {type(e).__name__}: {e}"[:200]
        print(r, fmt, json.dumps(res[f"{r} {fmt}"])[:400], flush=True)
Path(out).write_text(json.dumps(res, indent=1), encoding="utf-8", newline="\n")
