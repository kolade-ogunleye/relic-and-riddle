"""unitforms_f1.py <tree> <dev> <out.json> <scale_runs.json>: per run, per unit, the forms (abbr / spelled) each surface
draws, the scale graphic's drawn texts (9:16, 16:9, the carousel slide drawing; scale_runs.py) included (captype F1)."""
import json, sys
from collections import defaultdict
from pathlib import Path
tree, dev, out, scale_json = sys.argv[1:5]
SCALE = json.loads(open(scale_json, encoding='utf-8').read())
sys.dont_write_bytecode = True
sys.path.insert(0, tree)
from src import typography as ty, figures  # noqa
from src.visual_engine import youtube_render_inputs  # noqa
ABBR = {u[3] for u in ty._UNITS.values()} | {"mi", "lbs"}
def form(tok):
    t = " ".join(tok.lower().split())
    return "abbr" if t in ABBR and t not in ("miles", "tonnes") else "spelled"
res = {}
for vj in sorted(Path(dev).glob("output/run_*/verified_script.json")):
    p = json.loads(vj.read_text(encoding="utf-8"))
    nar = str(p.get("narration_script") or "")
    lead = figures.deck_lead(p)
    still = lambda t: (ty.run_units(t, nar, lead, p) if hasattr(ty, "run_units") else ty.spoken_units(t, nar, lead))
    surf = defaultdict(list)
    try:
        from src.publishable import run_units
        txt = run_units(p)
    except ImportError:
        txt = lambda t: t
    surf["captions"].append(nar)
    for k in ("title",):
        surf["yt_title"].append(txt(str(p.get(k) or "")))
    for k in ("caption", "first_comment", "carousel_caption"):
        surf["post_text"].append(txt(str(p.get(k) or "")))
    for c in p.get("stat_cards") or []:
        if isinstance(c, dict):
            surf["number_card"] += [still(str(c.get("value") or "")), still(str(c.get("label") or ""))]
    for s in p.get("carousel_slides") or []:
        surf["carousel"] += [still(v) for v in (s or {}).values() if isinstance(v, str)]
    for s in p.get("story_slides") or []:
        surf["story"] += [still(v) for v in (s or {}).values() if isinstance(v, str)]
    if isinstance(p.get("thumbnail"), dict):
        surf["thumbnail"] += [still(v) for v in p["thumbnail"].values() if isinstance(v, str)]
    try:
        surf["cover_yt"] += [v for v in youtube_render_inputs(p)["copy"].values() if isinstance(v, str)]
    except Exception as e:
        surf["cover_yt_err"].append(str(e)[:80])
    for var, rec in (SCALE.get(vj.parent.name) or {}).items():
        # ruler tick marks and the depth ruler's floor mark are axis labels (lander ruling on F1: exempt, as the map scale bar)
        surf[f'scale_{var}'] += [t for n, t in rec.get('texts') or [] if not str(n).startswith(('ruler', 'floor_figure'))]
    units = defaultdict(lambda: defaultdict(set))
    for name, texts in surf.items():
        for t in texts:
            for m in ty._FIGURE.finditer(t or ""):
                info = ty._unit(m.group("unit"))
                if info and ty._figure_ok(m):
                    units[f"{info[0]}:{info[3]}"][name].add(f"{form(m.group('unit'))}:{m.group('unit')}")
    res[vj.parent.name] = {u: {s: sorted(f) for s, f in d.items()} for u, d in units.items()}
Path(out).write_text(json.dumps(res, indent=1), encoding="utf-8", newline="\n")
mixed = 0; total = 0
for run, us in res.items():
    for u, d in us.items():
        total += 1
        forms = {f.split(":")[0] for fs in d.values() for f in fs}
        forms_nc = {f.split(":")[0] for s, fs in d.items() if s != "captions" for f in fs}
        if len(forms) > 1:
            mixed += 1
            print(run, u, "|", "; ".join(f"{s}={','.join(fs)}" for s, fs in d.items()))
print("run-units", total, "mixed (all surfaces)", mixed)
