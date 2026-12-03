"""scale_runs.py <tree> <dev> <out> [--no-narration]: every dev run with a scale_fact: the scale graphic at 9:16, 16:9
and the carousel slide drawing (drawing_floor), poster only, under the refusal ledger; then figure_gate.check_run on
each variant's own run dir (its graphics sidecar) and the drawn texts with a unit (json)."""
import json
import sys
from pathlib import Path

tree, dev, out = sys.argv[1:4]
plain = "--no-narration" in sys.argv
sys.dont_write_bytecode = True
sys.path.insert(0, tree)
import logging  # noqa: E402
logging.disable(logging.WARNING)
from src import graphics, visual_engine, figure_gate, refusal  # noqa: E402
import inspect  # noqa: E402
takes = "narration" in inspect.signature(graphics.render_scale).parameters
res = {}
for vj in sorted(Path(dev).glob("output/run_*/verified_script.json")):
    p = json.loads(vj.read_text(encoding="utf-8"))
    fact = p.get("scale_fact")
    if not isinstance(fact, dict) or not fact.get("value"):
        continue
    run = vj.parent.name
    nar = "" if plain else str(p.get("narration_script") or "")
    ev = visual_engine.evidence_figures(p)
    res[run] = {}
    for var, (w, h, floor) in {"916": (1080, 1920, None), "169": (1920, 1080, None),
                               "slide": (920, 1000, graphics.diagram_label_floor(1080))}.items():
        d = Path(out) / run / var
        o = d / "graphics" / "graphic_scale.mp4"
        o.parent.mkdir(parents=True, exist_ok=True)
        kw = {"narration": nar} if takes else {}
        try:
            with refusal.collecting() as led, graphics.poster_only():
                graphics.render_scale(fact, o, width=w, height=h, drawing_floor=floor, evidence=ev, **kw)
        except Exception as e:  # noqa: BLE001
            res[run][var] = {"error": f"{type(e).__name__}: {e}"[:200]}
            continue
        side = Path(str(o) + ".contrast.json")
        els = json.loads(side.read_text(encoding="utf-8")).get("elements", []) if side.is_file() else []
        texts = [(e.get("name"), e.get("text")) for e in els if isinstance(e, dict) and e.get("text")]
        g = figure_gate.check_run(d, p)
        res[run][var] = {"omitted": [str(r.get("omitted")) + " :: " + str(r.get("reason"))[:160] for r in led], "texts": texts, "faults": g["faults"], "judged": g["judged"], "derived": g["derived"],
                         "unrecorded": g["unrecorded"][:5]}
        print(run, var, "faults", len(g["faults"]), "judged", g["judged"], "derived", g["derived"], flush=True)
        for f in g["faults"]:
            print("   ", f[:220])
Path(out, "scale_runs.json").write_text(json.dumps(res, indent=1), encoding="utf-8", newline="\n")
