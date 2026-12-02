"""Freeze cycle 8, captype round 7 (lander ruling F5): every font site in a module that draws a panel surface carries
its type role, tagged by hand. A site is a call to the font loader (typography.get_font) or to a fitter that makes
fonts for its caller (fit_text, fit_font, fit_line, probe_text and the surfaces' own fitters below); it is TAGGED when
it passes `role=` (a card element's text: `type_role=`), or it is typography.role_font (the role is its argument).

    python tests/font_role_sites.py [tree]

Lists every untagged site and every literal role that is not in the vocabulary; the pass mark is two empty lists
(tests/test_captype_c8_r7_font_roles.py). Sites outside panel surfaces are listed in OUT_OF_SCOPE with the reason."""
from __future__ import annotations

import ast
import sys
from collections import Counter
from pathlib import Path

# the panel surfaces: carousel and Story (multi_format), covers, end card, YouTube thumbnail, maps and graphics,
# captions (video_composer), then/now, timelines, callouts, masthead, cards (design_cards); and the shared type code
PANEL_MODULES = ("multi_format", "cover_design", "end_card", "youtube_thumbnail", "graphics", "video_composer",
                 "design_cards", "then_now", "callouts", "timeline_dense", "masthead", "art_direction", "credits",
                 "brand_system", "typography")
LOADERS = {"get_font": "role", "fit_text": "role", "fit_font": "role", "fit_line": "role", "probe_text": "role",
           "_fit_text": "role", "_probe_tracked": "role", "fit_tracked": "role", "_design_wrap": "role"}
CARD_TEXT = "type_role"    # design_cards._Card.text: `role` there is the card's element role
OUT_OF_SCOPE = {
    "telegram_cards": "Telegram operator cards (no published surface)",
    "audience_chart": "operator analytics image (no published surface)",
}
OUT_OF_SCOPE_FUNCS = {
    ("credits", "write_contact_sheet"): "operator contact sheet of the run's photos (no published surface)",
    ("typography", "get_font"): "the loader itself",
    ("typography", "_role_font"): "role_font's maker (the role is role_font's argument)",
    ("typography", "drawable"): "glyph-coverage probe of a family name at 40 px (QF-94), never drawn",
    ("typography", "field_font"): "glyph-coverage probe of a family name at 40 px (QF-94), never drawn",
    ("typography", "probe_text"): "passes its caller's arguments (role included) to fit_text",
    ("typography", "fit_line"): "passes its role to fit_text",
    ("design_cards", "_glyphs_ok"): "glyph-coverage probe at 40 px (QF-94), never drawn",
    ("brand_system", "_face_metrics"): "the token system's face measure at 1000 px, never drawn",
    ("brand_system", "px_for_cap"): "the token system's cap search (8-1000 px), never drawn",
    ("brand_system", "_validate"): "the token system's display-face fit check, never drawn",
}
# the vocabulary of a literal tag: a TYPE role, a declared exception (DECLARED_SIZES "role.rule"), or a libass font
# role (brand.LIBASS_ROLES: the caption, wide caption and badge faces libass draws; their sites only measure)
LIBASS = ("caption", "caption_wide", "badge")


def _vocabulary(tree: Path) -> set[str]:
    sys.path.insert(0, str(tree))
    try:
        from src import brand_system
        return set(brand_system.TYPE["tall"]) | set(brand_system.DECLARED_SIZES) | set(LIBASS)
    finally:
        sys.path.pop(0)


def scan(tree: Path) -> tuple[list[tuple[str, int, str, str]], list[tuple[str, int, str]]]:
    """(untagged sites [(module, line, function, callee)], bad literal tags [(module, line, tag)])."""
    vocab = _vocabulary(tree)
    untagged, bad = [], []
    for mod in PANEL_MODULES:
        path = tree / "src" / f"{mod}.py"
        if not path.is_file() or mod in OUT_OF_SCOPE:
            continue
        src = ast.parse(path.read_text(encoding="utf-8"))
        funcs: dict[int, list[str]] = {}
        for fn in ast.walk(src):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for n in ast.walk(fn):
                    funcs.setdefault(id(n), []).append(fn.name)   # outer first (ast.walk visits outer functions first)
        for n in ast.walk(src):
            if not isinstance(n, ast.Call):
                continue
            name = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
            kw = LOADERS.get(name)
            if mod == "design_cards" and name == "text" and isinstance(n.func, ast.Attribute) and len(n.args) >= 9:
                kw = CARD_TEXT
            if kw is None:
                continue
            chain = funcs.get(id(n), ["<module>"])
            fn = chain[-1]
            if any((mod, f) in OUT_OF_SCOPE_FUNCS for f in chain):
                continue
            got = next((k for k in n.keywords if k.arg == kw), None)
            if got is None:
                untagged.append((mod, n.lineno, fn, name))
                continue
            values = [got.value.body, got.value.orelse] if isinstance(got.value, ast.IfExp) else [got.value]
            for c in values:   # a literal tag, or each branch of a conditional one
                if isinstance(c, ast.Constant) and c.value not in vocab:
                    bad.append((mod, n.lineno, c.value))
    return untagged, bad


if __name__ == "__main__":
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    rows, wrong = scan(root)
    for mod, line, fn, callee in rows:
        print(f"src/{mod}.py:{line} {fn} ({callee})")
    for mod, line, tag in wrong:
        print(f"src/{mod}.py:{line} role {tag!r} is not in the vocabulary")
    print("untagged:", len(rows), dict(Counter(m for m, *_ in rows)), "bad tags:", len(wrong))
    print("out of scope:", OUT_OF_SCOPE, {f"{m}:{f}": why for (m, f), why in OUT_OF_SCOPE_FUNCS.items()})
