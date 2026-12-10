"""Freeze cycle 8, captype round 7 (lander ruling F5): every font site in a module that draws on a canvas carries
its type role, tagged by hand. A site is a call to the font loader (typography.get_font) or to a fitter that makes
fonts for its caller (fit_text, fit_font, fit_line, probe_text and the surfaces' own fitters below); it is TAGGED when
it passes `role=` (a card element's text: `type_role=`), or it is typography.role_font (the role is its argument).
A raw PIL font (ImageFont.truetype, FreeTypeFont, load_default, load, load_path) has no role and is never checked at
draw, so it is always listed (round 11b, ruling R7).

The modules are derived, not listed (R7): every src module that imports PIL's ImageDraw or ImageFont, or calls a
draw helper (font_engine.draw_run, typography._draw_tracked). Modules and functions that never draw a published
surface are in OUT_OF_SCOPE / OUT_OF_SCOPE_FUNCS with the reason.

    python tests/font_role_sites.py [tree]

Lists every untagged site and every literal role that is not in the vocabulary; the pass mark is two empty lists
(tests/test_captype_c8_r7_font_roles.py)."""
from __future__ import annotations

import ast
import sys
from collections import Counter
from pathlib import Path

# a module draws on a canvas when it imports one of these from PIL, or calls one of the draw helpers
PIL_DRAW = ("ImageDraw", "ImageFont")
DRAW_HELPERS = ("draw_run", "_draw_tracked")
# PIL's font makers: a font made by one has no role and no token check at draw
RAW = ("truetype", "FreeTypeFont", "load_default", "load", "load_path")
LOADERS = {"get_font": "role", "fit_text": "role", "fit_font": "role", "fit_line": "role", "probe_text": "role",
           "_fit_text": "role", "_probe_tracked": "role", "fit_tracked": "role", "_design_wrap": "role"}
CARD_TEXT = "type_role"    # design_cards._Card.text: `role` there is the card's element role
OUT_OF_SCOPE = {
    "audience_chart": "operator analytics image (no published surface)",
    "picture_qa": "operator QA sheet of the master's own frames (no published surface)",
    "visual_critic": "the critic measures renders (its faces shape words to score them), never draws a surface",
}
OUT_OF_SCOPE_FUNCS = {
    ("credits", "write_contact_sheet"): "operator contact sheet of the run's photos (no published surface)",
    ("parallax", "chosen_box"): "Q-01's lettered crop windows shown to the vision model (and kept beside the clip for "
                                "the run's audit), never published",
    ("typography", "get_font"): "the loader itself",
    ("font_engine", "_instance"): "the fallback face's axis probe at _PROBE_PX, never drawn",
    ("font_engine", "_plain_face"): "plain_face: the caller's own (tagged) font re-made for libass measures and the "
                                    "operator contact sheet",
    ("font_engine", "_glyph_font"): "draw_run's raster of the caller's own (tagged, checked) font for glyphs with no "
                                    "code point",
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
# the vocabulary of a literal tag: a TYPE role, a map role (MAP_ROLES), a declared exception (DECLARED_SIZES
# "role.rule"), or a libass font role (brand.LIBASS_ROLES: the caption, wide caption and badge faces libass draws;
# their sites only measure)
LIBASS = ("caption", "caption_wide", "badge")


def _vocabulary(tree: Path) -> set[str]:
    sys.path.insert(0, str(tree))
    try:
        from src import brand_system
        # maptokens c8: the map roles (brand_system.MAP_ROLES, their ladders the token table's map_sizes)
        return (set(brand_system.TYPE["tall"]) | set(brand_system.DECLARED_SIZES) | set(LIBASS)
                | set(getattr(brand_system, "MAP_ROLES", ())))
    finally:
        sys.path.pop(0)


def _draws(src: ast.Module) -> bool:
    """The module draws on a canvas: it imports PIL's ImageDraw or ImageFont, or calls a draw helper."""
    for n in ast.walk(src):
        if isinstance(n, ast.ImportFrom) and n.module in ("PIL", "PIL.ImageDraw", "PIL.ImageFont"):
            if n.module != "PIL" or any(a.name in PIL_DRAW for a in n.names):
                return True
        elif isinstance(n, ast.Import) and any(a.name in ("PIL.ImageDraw", "PIL.ImageFont") for a in n.names):
            return True
        elif isinstance(n, ast.Call) and _callee(n) in DRAW_HELPERS:
            return True
    return False


def _callee(n: ast.Call) -> str:
    return n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")


def _raw(n: ast.Call, from_font: set[str]) -> bool:
    """A PIL font maker: ImageFont.<maker>(...), or a maker imported by name from PIL.ImageFont."""
    if isinstance(n.func, ast.Attribute):
        base = n.func.value
        return n.func.attr in RAW and (getattr(base, "id", None) == "ImageFont" or getattr(base, "attr", None) == "ImageFont")
    return getattr(n.func, "id", "") in from_font


def canvas_modules(tree: Path) -> list[str]:
    """Every src module that draws on a canvas (R7: derived, so a new surface module is scanned without a list)."""
    return [p.stem for p in sorted((tree / "src").glob("*.py"))
            if _draws(ast.parse(p.read_text(encoding="utf-8")))]


def scan(tree: Path) -> tuple[list[tuple[str, int, str, str]], list[tuple[str, int, str]]]:
    """(untagged sites [(module, line, function, callee)], bad literal tags [(module, line, tag)])."""
    vocab = _vocabulary(tree)
    untagged, bad = [], []
    for mod in canvas_modules(tree):
        if mod in OUT_OF_SCOPE:
            continue
        src = ast.parse((tree / "src" / f"{mod}.py").read_text(encoding="utf-8"))
        from_font = {a.asname or a.name for n in ast.walk(src) if isinstance(n, ast.ImportFrom)
                     and n.module == "PIL.ImageFont" for a in n.names if a.name in RAW}
        funcs: dict[int, list[str]] = {}
        for fn in ast.walk(src):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for n in ast.walk(fn):
                    funcs.setdefault(id(n), []).append(fn.name)   # outer first (ast.walk visits outer functions first)
        for n in ast.walk(src):
            if not isinstance(n, ast.Call):
                continue
            name = _callee(n)
            raw = _raw(n, from_font)
            kw = LOADERS.get(name)
            if mod == "design_cards" and name == "text" and isinstance(n.func, ast.Attribute) and len(n.args) >= 9:
                kw = CARD_TEXT
            if kw is None and not raw:
                continue
            chain = funcs.get(id(n), ["<module>"])
            fn = chain[-1]
            if any((mod, f) in OUT_OF_SCOPE_FUNCS for f in chain):
                continue
            got = None if raw else next((k for k in n.keywords if k.arg == kw), None)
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
