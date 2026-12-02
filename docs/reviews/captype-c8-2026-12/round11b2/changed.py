"""changed.py <tree> <dev>: every still/post text whose drawn form changes base -> tip (base = variant-only house_units)."""
import json, sys
from pathlib import Path
tree, dev = sys.argv[1:3]
sys.dont_write_bytecode = True; sys.path.insert(0, tree)
from src import typography as ty, figures
n = 0
for vj in sorted(Path(dev).glob("output/run_*/verified_script.json")):
    p = json.loads(vj.read_text(encoding="utf-8")); nar = str(p.get("narration_script") or ""); lead = figures.deck_lead(p)
    items = []
    for i, c in enumerate(p.get("stat_cards") or []):
        items += [(f"stat_cards[{i}].{k}", str(c.get(k) or "")) for k in ("value", "label")]
    for key in ("carousel_slides", "story_slides"):
        for i, s in enumerate(p.get(key) or []):
            items += [(f"{key}[{i}].{k}", v) for k, v in (s or {}).items() if isinstance(v, str)]
    for k, v in (p.get("thumbnail") or {}).items():
        if isinstance(v, str): items.append((f"thumbnail.{k}", v))
    for k in ("title", "caption", "first_comment", "carousel_caption"):
        items.append((k, str(p.get(k) or "")))
    for name, t in items:
        b = ty.house_units(ty._spoken_units(t, nar, lead)); a = ty.spoken_units(t, nar, lead)
        if a != b:
            n += 1; print(vj.parent.name, name, "|", [x for x in b.split() if x not in a.split()], "->", [x for x in a.split() if x not in b.split()])
print("changed texts", n)
