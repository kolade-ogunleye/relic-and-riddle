"""maptokens c8 (PANEL10-PREP "fix the judge's frame record"): the registry is collected per registered surface
("registry|<key>", each with its own omission ledger and the registry's own setup), so every draw is judged on the
frame its surface declares (the key's canvas: tall 1080x1920, wide 1920x1080, carousel 1440x1800), never on a guessed
layer. Round 8 collected the whole registry under one key and judged a layer at least FRAME_MIN on its short side as
its own frame: a scratch layer (a plate, an ink box) was judged as a canvas it is not (ink_box as a carousel canvas)
and every line on a smaller layer went unjudged (43,764 draws). `--registry-one` keeps round 8's single-key collection
for a like-for-like before count.

Round 8 (round 7's tool, lander rulings on round 7: the measure-only site exempt and the Story frame fixed).
Round 7 (lander ruling F5): every text line the panel surfaces draw, recorded at the draw (font_engine.draw_records:
its role, size, canvas, colour and site), counted against the token table.

    python offtoken.py collect <tree> <dev checkout> <out.json> [--runs a,b,...] [--registry] [--no-runs] [--ig-only]
                               [--fb-only] [--parts deck,story,cover,youtube]   (round 8; cover includes youtube)
    python offtoken.py judge <tree> <out.json> [<more.json> ...]

collect: per dev run with a verified script (read-only), the run's carousel deck (Instagram and Facebook copies, every
slide, production's slide renderer on the run's own copy over its first beat image), its Story frames (production's
Story renderer, the deck's one title size), its Reel cover and grid tile (VisualEngine.generate_thumbnails) and its
YouTube thumbnail; with --registry also every registered surface variant of tests/surface_registry.py (the observed-
size fixture's renders: maps, timelines, scales, cards, end card, then/now, callouts, on synthetic inputs). A refusal
is recorded as such. Nothing is posted, nothing is written outside a temporary folder and <out.json>.

judge: each recorded draw against brand_system.token_problem on the canvas it lands on (canvas_of(w, h), width w; a
role_font's own canvas and width where it carries one), its colour where the draw passed an RGB, and a data label's
figure-to-unit word space (at most 0.5 cap). An off-token draw is RULED when its role's DEVIATIONS entry names the
drawing module (the declared exception, with its ruling), else open. MT2 records ruled measures separately and checks
the size of a relief-base name at the recorded camera scale. Unique lines use (surface, full recorded text, px) across
all sites, including the individual glyph records of tracked names. Untagged draws are counted apart."""
from __future__ import annotations

import json
import sys
import tempfile
import traceback
from collections import Counter, defaultdict
from pathlib import Path

# Round 8 (lander ruling on round 7): a site that rasterises type only to measure it, never composited, is exempt
# and recorded (not counted off-token).
MEASURE_ONLY = {
    "masthead:group_width": "measures the group's ink width on a scratch mask",
    "graphics:ink_box": "measures glyph bounds on a scratch mask",
    "design_cards:_ink": "measures card text on a scratch mask",
    "masthead:_light_full_lift": "derives the palette's light ink on the validation frame",
}
MASTHEAD_VALIDATION = {"masthead:mk", "masthead:<listcomp>"}


def measure_only(row: dict, frame) -> str | None:
    site = row.get("site")
    if site == "graphics:ink_box" and row.get("role") == "map_data" and row["px"] != 24:
        from src import brand_system as bs
        if not frame or bs.token_problem("map_data", bs.canvas_of(*frame), row["px"], frame[0]):
            return None  # normal map_data tokens and the ruled 24 px measure only
    if site in MASTHEAD_VALIDATION and row.get("masthead_validation"):
        return "plans type for the palette validation frame"
    return MEASURE_ONLY.get(site)


def relief_name_issue(row: dict, width: int, height: int) -> str:
    """Compare the base font's pixels with the close-up token at the recorded camera scale."""
    from src.graphics import map_name_px

    view = row.get("relief_view_width")
    if view is None:
        return "relief-base draw missing its close-up geometry"
    expected = round(map_name_px(width, height) * view / width)
    return "" if row["px"] == expected else f"relief-base name at {row['px']} px, expected {expected} at this zoom"
# Round 8 (lander ruling on round 7, "fix the counter"): a run surface's frame is its format's canvas. A Story frame
# refused before its full canvas was drawn (Nazca frame 03) left a 1080-wide landscape graphic layer as the largest
# image, and its tall credit (22, the tall credit fallback) was judged on that layer as a wide canvas.
KNOWN_FRAMES = {"story": (1080, 1920), "youtube": (1920, 1080)}
# maptokens c8: a registry surface's frame is its key's canvas (tests/surface_registry.py "<kind>[<branch>]:<canvas>")
REGISTRY_FRAMES = {"tall": (1080, 1920), "wide": (1920, 1080), "carousel": (1440, 1800)}
FRAME_MIN = 480       # px: a drawn image this large on its short side is a frame, not a scratch layer
WORD_SPACE_MAX = 0.5   # the data-label word space, cap heights (rulers and scale bars, ruling on round 3)


def collect(tree: Path, dev: Path, out: Path, runs: list[str] | None, registry: bool, do_runs: bool,
            copies: str = "both", parts: tuple = ("deck", "story", "cover")) -> None:
    import os
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(tree))
    sys.path.insert(0, str(tree / "tests"))
    from PIL import Image

    from src import font_engine
    from src.multi_format import MultiFormatGenerator
    from src.visual_engine import VisualEngine
    import src.multi_format as mf

    work = Path(tempfile.mkdtemp(prefix="r7_offtoken_"))
    flat = work / "flat.jpg"
    Image.new("RGB", (1440, 1800), (96, 92, 88)).save(flat, quality=95)
    res: dict = {"surfaces": {}, "refused": {}, "errors": {}}

    def surface(key: str, fn) -> None:
        with font_engine.draw_records() as rows:
            try:
                fn()
            except Exception as e:  # noqa: BLE001  a refusal (LayoutError) or an error, recorded
                kind = "refused" if "Refused" in type(e).__name__ or "LayoutError" in type(e).__mro__.__repr__() else "errors"
                res[kind][key] = f"{type(e).__name__}: {e}"[:300] if kind == "refused" else traceback.format_exc()[-900:]
            res["surfaces"][key] = [dict(r, token_role=list(r["token_role"]) if r.get("token_role") else None)
                                    for r in rows]
        print(key, len(res["surfaces"][key]), flush=True)

    if do_runs:
        for run in sorted(dev.glob("output/run_*")):
            if runs and run.name not in runs:
                continue
            vs = run / "verified_script.json"
            if not vs.is_file():
                continue
            payload = json.loads(vs.read_text(encoding="utf-8"))
            beats = sorted(p for p in (run / "beat_images").glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png")) \
                if (run / "beat_images").is_dir() else []
            photo = beats[0] if beats else flat
            cards = payload.get("carousel_slides") or []
            gen = MultiFormatGenerator()
            if cards and "deck" in parts:
                arch = [x if x != "diagram" else "immersive" for x in MultiFormatGenerator.sequence_archetypes(cards)]
                share = "Send this to a friend who loves a mystery, and follow for more."
                for fb in {"both": (False, True), "ig": (False,), "fb": (True,)}[copies]:
                    for i, (a, card) in enumerate(zip(arch, cards)):
                        surface(f"{run.name}|{'fb' if fb else 'ig'}|slide_{i + 1:02d}|{a}",
                                lambda a=a, card=card, i=i, fb=fb: gen._render_carousel_slide(
                                    a, photo, photo, card, i, len(cards), {}, share, fb))
            stories = payload.get("story_slides") or []
            if stories and "story" in parts:
                title_px = None
                try:
                    title_px = mf.story_title_px(stories, poll={})
                except Exception:  # noqa: BLE001  the frame then refuses or picks its own, recorded
                    pass
                for i, slide in enumerate(stories):
                    surface(f"{run.name}|story|frame_{i + 1:02d}",
                            lambda slide=slide, i=i: gen._render_story_frame(photo, slide, i, len(stories), {},
                                                                             title_px=title_px))
            d = work / run.name
            d.mkdir(parents=True, exist_ok=True)
            if "cover" in parts:
                surface(f"{run.name}|cover|reel+grid",
                        lambda: VisualEngine().generate_thumbnails(photo, payload, d, variants=False, style="badge"))
            if "cover" in parts or "youtube" in parts:
                surface(f"{run.name}|cover|youtube",
                        lambda: VisualEngine().generate_youtube_thumbnail(photo, payload, d / "yt.jpg"))
            out.write_text(json.dumps(res, indent=0, ensure_ascii=False), encoding="utf-8", newline=chr(10))   # per run
    if registry == "one":
        import surface_registry
        surface("registry|render_all", lambda: res.setdefault("registry_keys",
                                                               surface_registry.render_all(work / "registry")))
    elif registry:
        import surface_registry
        surface_registry.render_all(work / "registry", each=lambda key, go: surface(f"registry|{key}", go))
        res["registry_keys"] = [k[len("registry|"):] for k in res["surfaces"] if k.startswith("registry|")]
    out.write_text(json.dumps(res, indent=0, ensure_ascii=False), encoding="utf-8", newline="\n")


def judge(tree: Path, files: list[Path]) -> dict:
    sys.path.insert(0, str(tree))
    from src import brand_system as bs

    LIBASS = ("caption", "caption_wide", "badge")
    counts: Counter = Counter()
    off_open: dict = defaultdict(list)
    off_ruled: dict = defaultdict(list)
    colour_off: dict = defaultdict(list)
    untagged: dict = defaultdict(list)
    exempt: dict = defaultdict(list)
    space_off: list = []
    per_role: Counter = Counter()
    refused = {}
    merged: dict = {}
    for f in files:   # a surface collected by two shards is counted once
        data = json.loads(Path(f).read_text(encoding="utf-8"))
        refused.update(data.get("refused") or {})
        merged.update(data["surfaces"])
    if True:
        for key, rows in merged.items():
            group = key.split("|")[1] if "|" in key else key
            # the surface's canvas: its largest drawn image (the frame); a line drawn on a scratch layer or mask
            # (a plate, a measure) is judged on the frame it is drawn for. The registry renders many surfaces under
            # one key: there a layer at least FRAME_MIN on its short side is its own frame, else it is not judged
            frames = [tuple(r["canvas"]) for r in rows if r.get("canvas")]
            frame = max(frames, key=lambda c: c[0] * c[1]) if frames and not key.startswith("registry") else None
            parts = key.split("|")
            known = KNOWN_FRAMES.get(parts[1] if parts[1] in KNOWN_FRAMES else parts[-1]) if len(parts) > 2 else None
            if key.startswith("registry|") and key != "registry|render_all":
                known = REGISTRY_FRAMES[key.rsplit(":", 1)[1]]
            if known:
                frame = known
            for r in rows:
                if r.get("canvas") and not frame and min(r["canvas"]) >= FRAME_MIN:
                    r = dict(r, layer=r["canvas"])
                elif frame:
                    r = dict(r, layer=r.get("canvas"), canvas=list(frame))
                else:
                    r = dict(r, layer=r.get("canvas"), canvas=None)
                counts["draws"] += 1
                role, site = r.get("role"), r.get("site") or "?"
                if not role:
                    untagged[site].append((key, r["text"], r["px"], r.get("canvas")))
                    continue
                base = role.split(".", 1)[0]
                per_role[base] += 1
                reason = measure_only(r, r.get("canvas"))
                if reason:
                    exempt[(site, reason)].append((key, r["text"], r["px"]))
                    continue
                tr = r.get("token_role")
                if tr:
                    canvas, width = tr[1], tr[2]
                elif r.get("canvas"):
                    w, h = r["canvas"]
                    canvas, width = bs.canvas_of(w, h), w
                else:
                    canvas, width = None, None
                declared = (tr[3] if tr and len(tr) > 3 else None) or (role if role in bs.DECLARED_SIZES else None)
                if base in LIBASS:
                    why = f"{base} is a libass role with no TYPE token, drawn here by Pillow"
                elif canvas is None:
                    counts["unjudged_layer"] += 1   # a registry line on a scratch layer: its frame is not known
                    continue
                else:
                    why = bs.token_problem(base, canvas, r["px"], width, None, declared)
                base_name = site == "graphics:_place_name" and role == "map_label" and r.get("canvas")
                if base_name:
                    from src.graphics import map_name_px
                    width, height = r["canvas"]
                    why = relief_name_issue(r, width, height)
                on = "frame" if not r.get("layer") or tuple(r["layer"]) == tuple(r["canvas"] or ()) else "layer"
                row = {"on": on, "surface": key, "group": group, "site": site, "role": role, "px": r["px"], "canvas": r.get("canvas"),
                       "class": canvas, "text": r["text"], "why": why}
                if base_name and not why and bs.token_problem(base, canvas, r["px"], width):
                    row["ruling"] = "camera-scaled relief-base name at the close-up token"
                    off_ruled[(site, role)].append(row)
                elif why and base in bs.MAP_ROLES:
                    # A role font can pass its own token check at the wrong size for the camera.
                    off_open[(site, role)].append(row)
                elif why and tr:
                    # a role_font's font: check_type passed it at this very draw (getmask2 refuses otherwise), so its
                    # size is a tier or the declared exception it was asked under (DECLARED_SIZES; records made
                    # before round 7 carry no declared name)
                    row["ruling"] = "role_font, checked at the draw (DECLARED_SIZES " + str(tr[3] if len(tr) > 3 else "?") + ")"
                    off_ruled[(site, role)].append(row)
                elif why:
                    mod = site.split(":")[0]
                    dev = next((name for name, (drole, where, _sizes, _o) in bs.DEVIATIONS.items()
                                if drole == base and mod in str(where)), None)
                    if dev:
                        row["ruling"] = f"DEVIATIONS[{dev!r}]: {bs.DEVIATIONS[dev][1]}"[:200]
                        off_ruled[(site, role)].append(row)
                    else:
                        off_open[(site, role)].append(row)
                fill = r.get("fill")
                if (not why and canvas and isinstance(fill, list) and len(fill) >= 3 and base not in LIBASS):
                    cpx = map_name_px(width, height) if base_name else r["px"]
                    cwhy = bs.token_problem(base, canvas, cpx, width, tuple(fill[:3]), declared)
                    if cwhy:
                        colour_off[(site, role)].append(dict(row, why=cwhy, fill=fill))
                lab = r.get("data_label")
                if lab and lab.get("word_space_cap") is not None and lab["word_space_cap"] > WORD_SPACE_MAX:
                    space_off.append(dict(row, word_space_cap=lab["word_space_cap"]))
    def summary(d):
        return [{"site": s, "role": ro, "n": len(v), "lines": len({(x["surface"], x["text"], x["px"]) for x in v}),
                 "surfaces": len({x["surface"] for x in v}), "on": dict(Counter(x["on"] for x in v)), "px": sorted({x["px"] for x in v})[:8],
                 "classes": sorted({str(x["class"]) for x in v}), "why": v[0]["why"], "ruling": v[0].get("ruling"),
                 "example": v[0]["surface"] + " " + repr(v[0]["text"][:48])} for (s, ro), v in sorted(d.items(), key=lambda kv: -len(kv[1]))]
    def unique_lines(d):
        return len({(r["surface"], r["text"], r["px"]) for rows in d.values() for r in rows})
    map_colours = Counter((r["surface"], r["site"], r["role"], tuple(r["fill"][:3]))
                          for (_, role), rows in colour_off.items() if role in ("map_label", "map_data") for r in rows)
    return {"draws": counts["draws"],
            "unique_lines": len({(key, r["text"], r["px"]) for key, rows in merged.items() for r in rows}),
            "unjudged_layer": counts["unjudged_layer"], "per_role": dict(per_role),
            "off_token_open": sum(len(v) for v in off_open.values()), "off_token_ruled": sum(len(v) for v in off_ruled.values()),
            "off_token_open_lines": unique_lines(off_open), "off_token_ruled_lines": unique_lines(off_ruled),
            "colour_off": sum(len(v) for v in colour_off.values()), "untagged_draws": sum(len(v) for v in untagged.values()),
            "colour_off_lines": unique_lines(colour_off),
            "map_colours": [{"surface": key, "site": site, "role": role, "rgb": rgb, "n": n}
                            for (key, site, role, rgb), n in sorted(map_colours.items())],
            "untagged_lines": len({r[:3] for rows in untagged.values() for r in rows}),
            "word_space_over": len(space_off), "refused_surfaces": len(refused),
            "measure_only_draws": sum(len(v) for v in exempt.values()),
            "measure_only_lines": len({line for rows in exempt.values() for line in rows}),
            "exempt_measure_only": {s: {"n": len(v), "lines": len(set(v)), "why": reason} for (s, reason), v in exempt.items()},
            "open": summary(off_open), "ruled": summary(off_ruled), "colour": summary(colour_off),
            "untagged": [{"site": s, "n": len(v), "example": v[0]} for s, v in sorted(untagged.items(), key=lambda kv: -len(kv[1]))],
            "word_space": space_off[:20]}


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "collect":
        a = sys.argv[2:]
        runs = a[a.index("--runs") + 1].split(",") if "--runs" in a else None
        collect(Path(a[0]), Path(a[1]), Path(a[2]), runs,
                "one" if "--registry-one" in a else "--registry" in a, "--no-runs" not in a,
                "ig" if "--ig-only" in a else "fb" if "--fb-only" in a else "both",
                tuple(a[a.index("--parts") + 1].split(",")) if "--parts" in a else ("deck", "story", "cover"))
    else:
        print(json.dumps(judge(Path(sys.argv[2]), [Path(p) for p in sys.argv[3:]]), indent=1, ensure_ascii=False))
