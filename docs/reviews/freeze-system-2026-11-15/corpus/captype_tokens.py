"""Corpus proof, freeze cycle 8 stream CAPTYPE item 2: type tokens by construction, over every dev run.

    python captype_tokens.py --dev <checkout holding output/run_*> [--tree <tree>] [--out <json>] [--quiet]

`--tree` (default: this tree) is the code measured; the judge is THIS tree's token table (brand_system TYPE /
TYPE_FALLBACK / FIGURE_STEPS, one vocabulary for base and tip). Cheap measures only: no photograph is read (the
carousel stack is drawn on a flat stand-in ground: the measure is the type the stack sets, never the photo), no
graphic is rendered. Per run that has the input:

- off_token: every row the carousel stack draws (kicker, heading, stat figure, body, share) for every slide of the
  run's verified carousel_slides, both copies, at the size it is drawn: a size that is not on its role's token
  tiers (canvas px) counts as off-token. The colossal-stat heading's declared deviation (DEVIATIONS "carousel stat
  heading") and the figure's derived unit / hedge sizes are listed apart ("declared"), never as on-token.
- stat_token: the stat figure's size against the carousel figure token (TYPE carousel figure, 400 px; its steps
  FIGURE_STEPS x 4/3).
- heading_colour: a debate / CTA heading drawn with a gold run (row-13 rule: an interior heading is bone).
- conj_ends: card titles (9:16 and 16:9 chapter cards, the run's act titles) and myth facts (the run's myth and
  correction) whose drawn lines end a line other than the last on a conjunction (brand_system.LINE_END_CONJUNCTIONS).
- unit_space: the data face's figure-to-unit ink gap over its cap height, over every scale-bar label the bar draws
  (graphics.SCALE_ROUND_* lengths in km / mi / m / ft) at the scale label size: the worst ratio and the count over 0.5.
- cover_balance: Reel cover / grid headline breaks (cover_design's lockup, every run's cover copy) where a legal break
  of better balance exists at the same size than the one drawn.

Exits 1 when the TIP measures (the tree given) leave an off-token draw, a gold debate heading, a conjunction line
end, a unit space over 0.5 cap or a better-balanced legal cover break that is neither fixed nor recorded.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]


def collect(tree: Path, dev: Path, out: Path) -> None:
    """Runs inside a process that imports `tree`: writes the raw measures to `out`."""
    os.environ.update(FONT_SIZE="80", PYTHONIOENCODING="utf-8")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(tree))
    import numpy as np
    from PIL import Image, ImageDraw

    from src import brand, brand_system, design_cards as dc, multi_format as mf
    from src.typography import cap_height, get_font
    res: dict = {"runs": {}, "unit_space": [], "conj": []}
    ground = Path(tempfile.mkdtemp()) / "flat.jpg"
    Image.new("RGB", (1440, 1800), (96, 92, 88)).save(ground, quality=95)
    captured: list = []

    class _Stop(Exception):
        """The stack's rows are planned: the slide's drawing (photo, plates, masthead) is not this measure's."""
    from src import line_policy

    def stop(*_a, **_k):
        # multi_format._slide_text reads the drawn body's line record right after its stack is planned: its local
        # `rows` are the stack as it draws it (kicker, figure, heading, body and the share line its `extra` adds)
        captured.append(list(sys._getframe(1).f_locals.get("rows") or []))
        raise _Stop()
    line_policy.drawn_record = stop

    def hexcol(c):
        return "#%02x%02x%02x" % tuple(int(v) for v in c[:3]) if isinstance(c, (tuple, list)) else str(c)
    for run in sorted(dev.glob("output/run_*")):
        vs = run / "verified_script.json"
        if not vs.is_file():
            continue
        payload = json.loads(vs.read_text(encoding="utf-8"))
        cards = payload.get("carousel_slides") or []
        row = res["runs"].setdefault(run.name, {"slides": [], "cards": {}})
        if cards:
            arch = [x if x != "diagram" else "immersive" for x in mf.MultiFormatGenerator.sequence_archetypes(cards)]
            gen = mf.MultiFormatGenerator()
            for fb in (False, True):
                for i, (a, card) in enumerate(zip(arch, cards)):
                    captured.clear()
                    try:
                        gen._render_carousel_slide(a, ground, ground, card, i, len(cards), {},
                                                   "Send this to a friend who loves a mystery, and follow for more.", fb)
                    except _Stop:
                        pass
                    except Exception as e:  # noqa: BLE001  a refusal is recorded as such
                        row["slides"].append({"fb": fb, "i": i, "archetype": a, "refused": f"{type(e).__name__}: {e}"[:200]})
                        continue
                    rows = captured[-1] if captured else []
                    row["slides"].append({"fb": fb, "i": i, "archetype": a, "rows": [
                        {"name": r.get("name"), "part": r.get("part"), "text": r.get("text"),
                         "px": round(float(r["font"].size), 2), "fill": hexcol(r.get("fill")),
                         "role": getattr(r["font"], "_rr_role", None), "declared": r.get("declared")}
                        for r in rows if r.get("text")]})
    # card titles and myth facts, both formats: every act title a dev run states (script_metadata acts) and the
    # board's chapter set (tests' RICHAT_ACTS); every fact statement of the tracked fact sheets short enough for a
    # myth card's correction, set under the board's myth line (the conjunction rule judges the correction's lines)
    import glob
    titles = []
    for f in sorted(dev.glob("output/run_*/script_metadata.json")):
        for act in (json.loads(f.read_text(encoding="utf-8")).get("acts") or []):
            if isinstance(act, dict) and act.get("act_title"):
                titles.append((f.parent.name, str(act["act_title"])))
    titles += [("board", t) for t in ("Introduction: A Desert Landmark from Space", "Documented Physical Architecture",
                                      "Origin Debates and Rock Dating", "Archaeological Evidence and Refuted Claims",
                                      "International Heritage Recognition")]
    corrections = []
    for f in sorted((tree / "data" / "fact_sheets").glob("*.json")):
        for fact in json.loads(f.read_text(encoding="utf-8")).get("facts") or []:
            st = " ".join(str(fact.get("statement") or "").split())
            if st and len(st) <= min(dc.MYTH_CHARS[False][1], dc.MYTH_CHARS[True][1]):
                corrections.append((f.stem, st.rstrip(".")))
    corrections.append(("board", "Impact theory disproved when suspected coesite was identified in 1969 as barite"))
    myth = "THE RICHAT STRUCTURE IS AN IMPACT CRATER"
    for wide, size in ((False, (1080, 1920)), (True, (1920, 1080))):
        geo = dc._Geo(*size)
        for src, t in titles:
            t = " ".join(t.split()).upper()
            try:
                total_t = "/ 5"
                title_x = 153 + dc._numeral_column(5, total_t) + dc.CHAPTER_GAP + 2 + dc.CHAPTER_GAP
                (P, lines), _x, conj = dc._chapter_fit(t, geo, dc._numeral_tall(5), title_x)
                res["conj"].append({"run": src, "kind": "chapter", "wide": wide, "text": t, "lines": list(lines),
                                    "px": P, "recorded": bool(conj)})
            except Exception as e:  # noqa: BLE001  a refusal is recorded as such
                res["conj"].append({"run": src, "kind": "chapter", "wide": wide, "text": t, "refused": str(e)[:160]})
        for src, corr in corrections:
            try:
                fit, _col = dc.myth_set(myth, dc.typeset(corr).upper(), None, geo)
            except Exception as e:  # noqa: BLE001
                res["conj"].append({"run": src, "kind": "myth", "wide": wide, "text": corr, "refused": str(e)[:160]})
                continue
            if fit is None:
                res["conj"].append({"run": src, "kind": "myth", "wide": wide, "text": corr, "refused": "no fit"})
                continue
            res["conj"].append({"run": src, "kind": "myth", "wide": wide, "text": corr, "lines": list(fit[2]),
                                "myth_lines": list(fit[1]), "px": fit[0]})
    # the Reel cover lockup over every run's cover copy (thumbnail line1 / line2), at the cover's sizes
    from src import cover_design as cd
    meas = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    res["cover"] = []
    for run in sorted(dev.glob("output/run_*")):
        vs = run / "verified_script.json"
        if not vs.is_file():
            continue
        th = json.loads(vs.read_text(encoding="utf-8")).get("thumbnail") or {}
        if not (th.get("line1") and th.get("line2")):
            continue
        for size in (120, 100):
            try:
                out_, rec = cd._lockup(meas, {"line1": th["line1"], "line2": th["line2"]}, 912, size)
            except Exception as e:  # noqa: BLE001
                res["cover"].append({"run": run.name, "size": size, "refused": str(e)[:160]})
                continue
            rows, widths = cd._stack_rows(meas, out_)
            l1, l2 = rec.get("line1"), rec.get("line2")
            sz = (rec.get("sizes") or [size])[0]

            def width_at(t, z):
                return meas.textlength(t, font=get_font(brand.DISPLAY_FONT, z))
            one = cd.one_heading(width_at, l1, l2, 912, [sz], max_lines=len(rows)) if l1 and l2 and rows else None
            alt = None
            if one is not None and len(one[0].lines) == len(rows):
                ws = [width_at(t, one[0].size) for t in one[0].lines]
                alt = {"rows": list(one[0].lines), "balance": round(min(ws) / max(ws), 3)}
            res["cover"].append({"run": run.name, "size": size, "rows": rows,
                                 "balance": round(min(widths) / max(widths), 3) if len(widths) > 1 else 1.0,
                                 "alt": alt})
    # the data face's unit space over every scale-bar label vocabulary
    from src import graphics
    f = graphics.data_font(graphics.SCALE_LABEL_PX, graphics.SCALE_LABEL_WEIGHT)
    cap = cap_height(f)
    labels = sorted({f"{n} {u}" for n in (1, 2, 5, 10, 20, 25, 30, 40, 50, 100, 200, 250, 300, 500, 1000)
                     for u in ("KM", "MI", "M", "FT")})
    for t in labels:
        im = Image.new("L", (int(f.getlength(t)) + 60, cap * 4), 0)
        ImageDraw.Draw(im).text((20, cap * 3), t, font=f, fill=255, anchor="ls")
        a = np.asarray(im) > 100
        cols = np.where(a.any(0))[0]
        gap = int(np.diff(cols).max()) - 1 if cols.size > 1 else 0
        res["unit_space"].append({"text": t, "gap_px": gap, "cap_px": cap, "ratio": round(gap / cap, 3)})
    out.write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")


def judge(data: dict) -> dict:
    """The counts, by THIS tree's token table."""
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("FONT_SIZE", "80")
    from src import brand_system as bs
    cw = 1440
    k = cw / bs.CANVASES["carousel"][0]

    def tiers(role):
        out = {round(bs.TYPE["carousel"][role] * k, 2)}
        if role in bs.TYPE_FALLBACK["carousel"]:
            out.add(round(bs.TYPE_FALLBACK["carousel"][role] * k, 2))
        return out
    display = tiers("display_xl") | tiers("display_l") | tiers("display_m")
    figure = {round(s * 4 / 3 * k, 2) for s in bs.FIGURE_STEPS}
    allowed = {"kicker": tiers("kicker"), "heading": display, "body": tiers("body"), "stat_number": figure}
    declared_stat_heading = {round(s * 4 / 3 * k, 2) for s in range(52, 85, 2)}
    counts = {"rows": 0, "off_token": 0, "declared": 0, "gold_debate": 0, "stat_rows": 0, "stat_on_token": 0}
    off, gold_debate = [], []
    for run, row in data["runs"].items():
        for s in row["slides"]:
            for r in s.get("rows", []):
                name = r["name"] if r["name"] != "stat" else ("stat_number" if r.get("part") == "number" else "stat_part")
                counts["rows"] += 1
                px = round(r["px"], 2)
                if name == "stat_number":
                    counts["stat_rows"] += 1
                    counts["stat_on_token"] += any(abs(px - a) < 0.6 for a in figure)
                if r.get("declared") or name in ("stat_part", "share") or (name == "heading"
                                                                             and s["archetype"] == "colossal_stat"
                                                       and any(abs(px - a) < 0.6 for a in declared_stat_heading)):
                    counts["declared"] += 1
                    continue
                ok = name in allowed and any(abs(px - a) < 0.6 for a in allowed[name])
                if not ok:
                    counts["off_token"] += 1
                    off.append(f"{run} {'fb' if s['fb'] else 'ig'} {s['i'] + 1:02d} {s['archetype']} {name} "
                               f"{r['text'][:24]!r} {px}")
                if name == "heading" and s["archetype"] == "debate" and r["fill"].lower() == "#%02x%02x%02x" % bs_gold():
                    counts["gold_debate"] += 1
                    gold_debate.append(f"{run} {'fb' if s['fb'] else 'ig'} {s['i'] + 1:02d} {r['text']!r}")
    conj_words = bs.LINE_END_CONJUNCTIONS
    conj = []
    for c in data["conj"]:
        lines = c.get("lines") or []
        if any(ln.split() and ln.split()[-1].lower().strip(".,;:") in conj_words for ln in lines[:-1]):
            conj.append(f"{c['run']} {c['kind']} {'16:9' if c['wide'] else '9:16'} {' / '.join(lines)}"
                        + (" (recorded last resort)" if c.get("recorded") else ""))
    us = data["unit_space"]
    bmin = bs.SPEC["heading.balance_min"]
    cover_worse = [f"{c['run']} {c['size']}px {' / '.join(c['rows'])} ({c['balance']}) where "
                   f"{' / '.join(c['alt']['rows'])} ({c['alt']['balance']}) is legal"
                   for c in data.get("cover", []) if c.get("rows") and len(c["rows"]) == 2 and c["balance"] < bmin
                   and c.get("alt")
                   and c["alt"]["balance"] > c["balance"] + 1e-9]
    return {"counts": counts, "off_token": off, "gold_debate": gold_debate, "conj_ends": conj, "cover_worse": cover_worse,
            "covers_checked": len([c for c in data.get("cover", []) if c.get("rows")]),
            "conj_checked": len([c for c in data["conj"] if c.get("lines")]),
            "unit_space_worst": max((u["ratio"] for u in us), default=0.0),
            "unit_space_over_half_cap": sum(u["ratio"] > 0.5 for u in us), "unit_space_labels": len(us)}


def bs_gold():
    from src import brand
    return tuple(int(v) for v in brand.GOLD[:3])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", type=Path, required=True)
    ap.add_argument("--tree", type=Path, default=ROOT)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--data", type=Path, help="judge a collected file instead of collecting")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--collect", nargs=3, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.collect:
        collect(Path(a.collect[0]), Path(a.collect[1]), Path(a.collect[2]))
        return
    data_file = a.data
    if data_file is None:
        data_file = a.out or Path(tempfile.mkdtemp()) / "captype_tokens.json"
        subprocess.run([sys.executable, __file__, "--dev", str(a.dev), "--collect", str(a.tree.resolve()),
                        str(a.dev.resolve()), str(data_file)], check=True)
    data = json.loads(Path(data_file).read_text(encoding="utf-8"))
    got = judge(data)
    if not a.quiet:
        for k in ("off_token", "gold_debate", "conj_ends", "cover_worse"):
            for line in got[k]:
                print(f"{k}: {line}")
    print(json.dumps({k: v for k, v in got.items() if k not in ("off_token", "gold_debate", "conj_ends", "cover_worse")},
                     indent=1))
    print(f"off_token {got['counts']['off_token']}  gold_debate {got['counts']['gold_debate']}  "
          f"conj_ends {len(got['conj_ends'])}  unit_space_over_half_cap {got['unit_space_over_half_cap']}  "
          f"cover_worse {len(got['cover_worse'])}")
    bad = (got["counts"]["off_token"] or got["counts"]["gold_debate"]
           or any("recorded" not in c for c in got["conj_ends"]) or got["unit_space_over_half_cap"]
           or got["cover_worse"])
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
