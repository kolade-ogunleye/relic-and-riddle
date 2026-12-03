"""Corpus proof, freeze cycle 8 stream CAPTYPE item 3 (copy and system fixes), over every dev run, cheap (no render).

    python captype_copy.py --dev <checkout holding output/run_*> [--tree <tree>] [--json <out.json>] [--quiet]

Imports <tree> (default: this tree) and counts, per run and in total:

- unnamed: every drawn LENGTH figure that does not say what it measures. Surfaces: the carousel stat slide (each
  colossal_stat slide of the run's kept carousel recipes, and each verified carousel slide whose body states a figure:
  figures.stat_figure, its own tail word or figures.stat_referent) and the cover / YouTube hero figure
  (visual_engine.youtube_render_inputs: the copy, badge included, and its figure check's "dimension"). FAIL: an unnamed length the tree neither
  names nor records (the stat slide records `referent_missing`; the hero's figure_check gives its reason).
- units: the unit forms every still surface's figure text draws for one unit in one run, after the still copy path
  (typography.spoken_units): stat cards, carousel slides, Story slides, the thumbnail badge. A run drawing two
  abbreviations of one unit (LBS and LB) FAILS; a spelled form beside an abbreviation (POUNDS / LB) is reported.
  Captions draw the narration's own words (truth) and are out of scope (UNIT_FORM_RULE).
- badge: the AI badge's forms (line counts) per format over both corners (video_composer.recon_badge_geometry).
  FAIL: more than one form in a format.
- wordmark: the wordmark forms a hook surface type may draw. Tip: masthead.surface_form per type (one each); base
  (no surface_form): every form hook_form can return there ("line", "stacked"). FAIL: more than one per type.
- motion: the BC-MT1 names (end_card BELL_AT, LANDSCAPE_PUSH, LOOP_DIM; design_cards HOOK_SECONDS, CAPTION_CLEAR,
  REVEAL) bound as module constants (not served from a motion.* token). FAIL: any.

Exits 1 on a FAIL.
"""
from __future__ import annotations

import argparse
import ast
import inspect
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
MOTION_NAMES = {"end_card": ("BELL_AT", "LANDSCAPE_PUSH", "LOOP_DIM"),
                "design_cards": ("HOOK_SECONDS", "CAPTION_CLEAR", "REVEAL")}


def module_constants(tree: Path) -> list[str]:
    """The BC-MT1 names bound at module level by an assignment in their module's source (AST)."""
    out = []
    for mod, names in MOTION_NAMES.items():
        src = ast.parse((tree / "src" / f"{mod}.py").read_text(encoding="utf-8"))
        for node in src.body:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(
                node, ast.AnnAssign) else []
            for t in targets:
                for n in ([t] if isinstance(t, ast.Name) else list(getattr(t, "elts", []))):
                    if isinstance(n, ast.Name) and n.id in names:
                        out.append(f"{mod}.{n.id}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", required=True)
    ap.add_argument("--tree", default=str(ROOT))
    ap.add_argument("--json")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    tree, dev = Path(a.tree).resolve(), Path(a.dev).resolve()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(tree))
    from src import figures, masthead, typography
    from src import video_composer as vc
    from src.visual_engine import youtube_render_inputs
    stat_referent = getattr(figures, "stat_referent", None)
    rows, fails = [], []
    unit_forms_runs = {}
    unnamed = {"stat": 0, "stat_recorded": 0, "hero": 0, "hero_recorded": 0, "named": 0, "lengths": 0}
    for vj in sorted(dev.glob("output/run_*/verified_script.json")):
        run = vj.parent.name
        p = json.loads(vj.read_text(encoding="utf-8"))
        narration = str(p.get("narration_script") or "")
        signed = "\n".join(str(p.get(k) or "") for k in ("narration_script", "caption"))   # round 3 (F6)
        lead = figures.deck_lead(p)
        # --- unnamed figures: the stat slide (every slide whose body states a figure: the colossal_stat candidate)
        for k, s in enumerate(p.get("carousel_slides") or []):
            body = str((s or {}).get("body") or "")
            fig = figures.stat_figure(body, lead)
            if fig is None or not fig.measured or not typography._unit(fig.unit.lower()) or \
                    typography._unit(fig.unit.lower())[0] != "length":
                continue
            unnamed["lengths"] += 1
            # round 3 (F6): a tree whose stat_referent reads the signed narration is given it, as the deck gives it
            takes = stat_referent and "narration" in inspect.signature(stat_referent).parameters
            ref = fig.tail or ((stat_referent(fig, body, signed) if takes else stat_referent(fig, body))
                               if stat_referent else "")
            if ref:
                unnamed["named"] += 1
            else:
                unnamed["stat"] += 1
                if stat_referent:
                    unnamed["stat_recorded"] += 1   # the tip records referent_missing on the slide
                rows.append((run, f"stat slide {k + 1}", fig.drawn(), "unnamed"))
        # --- the hero figure (cover / YouTube)
        try:
            got = youtube_render_inputs(p)   # the copy and figure check the YouTube render draws (badge included)
            copy, fc = got["copy"], got["figure"]
        except Exception as e:  # noqa: BLE001 - reported
            fc, copy = None, {}
            rows.append((run, "hero", f"error {type(e).__name__}: {e}"[:120], "skip"))
        if fc and fc.get("unit") and typography._unit(str(fc["unit"]).lower()) and \
                typography._unit(str(fc["unit"]).lower())[0] == "length":
            unnamed["lengths"] += 1
            if fc.get("dimension"):
                unnamed["named"] += 1
            else:
                unnamed["hero"] += 1
                unnamed["hero_recorded"] += bool(fc.get("reason"))
                rows.append((run, "hero", f"{fc.get('number')} {fc.get('unit')}", "unnamed: " + str(fc.get("reason"))))
        # --- unit forms on the still surfaces
        texts = [str(c.get("value") or "") for c in p.get("stat_cards") or [] if isinstance(c, dict)]
        texts += [str(v) for s in p.get("carousel_slides") or [] for v in (s or {}).values() if isinstance(v, str)]
        texts += [str(v) for s in p.get("story_slides") or [] for v in (s or {}).values() if isinstance(v, str)]
        texts += [str(v) for v in (p.get("thumbnail") or {}).values() if isinstance(v, str)] if isinstance(
            p.get("thumbnail"), dict) else []
        texts += [str(v) for v in copy.values() if isinstance(v, str)]
        forms = defaultdict(set)
        for t in texts:
            drawn = typography.spoken_units(t, narration, lead)
            for m in typography._FIGURE.finditer(drawn):
                info = typography._unit(m.group("unit"))
                if info:
                    forms[(info[0], info[1], info[3])].add(m.group("unit").lower())
        for key, fs in forms.items():
            abbrs = {f for f in fs if typography._unit(f)[2] == typography._unit(f)[3]}
            spelled = fs - abbrs
            if len(fs) > 1:
                unit_forms_runs[f"{run} {key[2]}"] = sorted(fs)
                verdict = "FAIL" if len(abbrs) > 1 else "spelled+abbr (reported)"
                rows.append((run, "units", "/".join(sorted(fs)), verdict))
                if len(abbrs) > 1:
                    fails.append(f"{run}: {key[2]} drawn as {sorted(abbrs)}")
    # --- badge forms per format
    badge = {}
    for fmt, (w, h) in (("916", (1080, 1920)), ("169", (1920, 1080))):
        badge[fmt] = sorted({len(vc.recon_badge_geometry(w, h, c)["lines"]) for c in vc.RECON_BADGE_CORNERS})
        if len(badge[fmt]) > 1:
            fails.append(f"badge {fmt}: {badge[fmt]} line forms")
    # --- wordmark forms per hook surface type
    wordmark = {}
    for surface in masthead.HOOK_SURFACES:
        if hasattr(masthead, "surface_form"):
            wordmark[surface] = [masthead.surface_form(surface)]
        else:
            wordmark[surface] = sorted({masthead.hook_form(64.0, row) for row in (10.0, 2000.0)})
        if len(wordmark[surface]) > 1:
            fails.append(f"wordmark {surface}: {wordmark[surface]}")
    # --- motion constants
    consts = module_constants(tree)
    if consts:
        fails.append(f"motion constants outside tokens: {consts}")
    unrecorded = (unnamed["stat"] - unnamed["stat_recorded"]) + (unnamed["hero"] - unnamed["hero_recorded"])
    if unrecorded:
        fails.append(f"{unrecorded} unnamed length figures neither named nor recorded")
    summary = {"tree": str(tree), "unnamed": unnamed, "unit_mixed_runs": unit_forms_runs, "badge_forms": badge,
               "wordmark_forms": wordmark, "motion_constants": consts, "fails": fails}
    if not a.quiet:
        for r in rows:
            print(" | ".join(map(str, r)))
    print(json.dumps(summary, indent=1))
    if a.json:
        Path(a.json).write_text(json.dumps({"summary": summary, "rows": rows}, indent=1), encoding="utf-8",
                                newline="\n")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
