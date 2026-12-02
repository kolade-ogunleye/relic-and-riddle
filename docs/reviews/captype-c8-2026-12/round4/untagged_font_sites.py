"""Round 4 (lander ruling F5 on captype c8 round 3): every font loader call in a module that draws a panel surface
(cover, carousel, Story, end card, YouTube thumbnail, maps, captions, graphics) must carry a type role. A call is
TAGGED when it is typography.role_font (the role is its argument) or a get_font call with a `role=` keyword. This
lists every untagged site; the pass mark is an empty list.

    python docs/reviews/captype-c8-2026-12/round4/untagged_font_sites.py [tree]

Out of scope (no panel surface): the Telegram cards and debug images, listed under OUT_OF_SCOPE with the reason."""
from __future__ import annotations

import ast
import sys
from collections import Counter
from pathlib import Path

PANEL_MODULES = ("multi_format", "cover_design", "end_card", "youtube_thumbnail", "graphics", "video_composer",
                 "design_cards", "then_now", "callouts", "timeline_dense", "masthead", "art_direction", "credits",
                 "brand_system", "typography")
OUT_OF_SCOPE = {"telegram_cards": "Telegram operator cards (no published surface)",
                "audience_chart": "operator analytics image (no published surface)"}
OUT_OF_SCOPE_FUNCS = {("credits", "write_contact_sheet"): "operator contact sheet of the run's photos (no published surface)"}
LOADERS = ("get_font",)


def untagged(tree: Path) -> list[tuple[str, int, str]]:
    out = []
    for mod in PANEL_MODULES:
        path = tree / "src" / f"{mod}.py"
        if not path.is_file():
            continue
        src = ast.parse(path.read_text(encoding="utf-8"))
        funcs = {}
        for fn in ast.walk(src):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for n in ast.walk(fn):
                    funcs.setdefault(id(n), fn.name)
        for n in ast.walk(src):
            if not isinstance(n, ast.Call):
                continue
            name = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
            if name in LOADERS and not any(k.arg == "role" for k in n.keywords):
                if mod == "typography" and funcs.get(id(n)) in ("_role_font", "get_font"):
                    continue   # the loader itself and the role font's maker
                if (mod, funcs.get(id(n))) in OUT_OF_SCOPE_FUNCS:
                    continue
                out.append((mod, n.lineno, funcs.get(id(n), "<module>")))
    return out


if __name__ == "__main__":
    tree = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    rows = untagged(tree)
    for mod, line, fn in rows:
        print(f"src/{mod}.py:{line} {fn}")
    print("untagged:", len(rows), dict(Counter(m for m, *_ in rows)))
    print("out of scope:", OUT_OF_SCOPE, OUT_OF_SCOPE_FUNCS)
