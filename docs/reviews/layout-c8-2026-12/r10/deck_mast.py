"""deck_mast.py <tree> <dev> <run_suffix> <work>: both copies of the run's deck drawn by production's own entry
(board_decks.production_deck -> generate_carousel_sequence); prints the post's masthead form and each slide's."""
import json, os, socket, sys
from pathlib import Path
tree, dev, suf, work = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4])
os.environ.update(FONT_SIZE="80", PYTHONIOENCODING="utf-8", RR_FIXTURE_REPO=str(dev))
def _off(*a, **k): raise OSError("network blocked (review)")
socket.create_connection = _off; socket.socket.connect = _off
sys.path.insert(0, str(tree)); sys.path.insert(0, str(tree / "docs/reviews/freeze-system-2026-11-15"))
import board_decks as bd
run = next((dev / "output").glob(f"run_*_{suf}"))
payload = json.loads((run / "script_metadata.json").read_text(encoding="utf-8"))
with bd.no_vision():
    got = bd.production_deck(run, payload, work)
print("held:", got.get("held"))
for kind, c in (got.get("copies") or {}).items():
    print(kind, "held:", c.get("held"))
    for s in c.get("slides") or []:
        m = s.get("masthead") or {}
        print(" ", s.get("stem"), s.get("archetype"), m.get("form") if isinstance(m, dict) else m,
              (m.get("form_fallback") if isinstance(m, dict) else None))
for f in sorted(work.rglob("still_layout.json")):
    d = json.loads(f.read_text(encoding="utf-8"))
    for k, v in sorted(d.items()):
        r = v.get("recipe") or {}
        print(f.parent.name, k, "recipe masthead_form:", r.get("masthead_form"), "| note:", (v.get("masthead_form_note") or r.get("masthead_form_note") or "")[:200])
