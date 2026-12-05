"""QF-65e measurement: the ledger's rights_status decided in one place (item 3), the anchor-frame guard (item 2), and
a credit withdrawn after render caught at posting (item 4).

    python docs/reviews/quality-fixes-2026-11/QF-65e/measure.py <repo root> [--code TREE]

<repo root> is the checkout whose development runs (output/run_*) are read, read only. The code measured is the tree
this script is in, or --code TREE (another checkout, e.g. the parent commit, to measure "before"). The synthetic
cases are built by tests/qf65e_cases.py of this script's tree, the same builder the tests use, with the measured
tree's own writers; they go to a temporary folder that is removed. No network: sockets are refused and every
request is recorded. Prints JSON.

- "item3_synthetic": the 11 cases of the lander's ruling, each as a Story and as a carousel through
  MetaPublisher.publish_photos. A case matches when both kinds do what the ruling asks (pass: sent to Facebook;
  hold: kept off it, with the reason) and the clip's rights decision is recorded with its reason.
- "item2_synthetic": the guard case (a gone parallax clip made from a motion anchor frame): held as AI.
- "item4_synthetic": a carousel photo's credit as recorded today, through the posting gate's check
  (credits.withdrawn_credit): kept, removed from credits.json, licence changed, source excluded, unreadable file.
- "real_runs": every photo post of every development run (Story frame sets, carousels, Facebook's carousel copy):
  sent to Facebook or held (with the reason), Instagram flagged, each rights decision recorded, every ledger entry
  that is not "verified" with the decision it got (or why none was needed), and the posting gate's withdrawn-credit
  check on the photos the stills show.
"""

import argparse
import importlib.util
import json
import socket
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve()
OWN_TREE = HERE.parents[4]


def _refuse(*_a, **_k):
    raise RuntimeError("measure.py makes no network call")


def _cases():
    spec = importlib.util.spec_from_file_location("qf65e_cases", OWN_TREE / "tests" / "qf65e_cases.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def synthetic(cases_module, names) -> dict:
    out, matched = {}, 0
    for case in names:
        kinds = {}
        for kind in ("story", "carousel"):
            with tempfile.TemporaryDirectory() as d:
                r = cases_module.run_case(Path(d), case, kind)
            kinds[kind] = {k: r[k] for k in ("facebook", "instagram_flagged", "decision", "reason", "held_reason",
                                             "recorded", "matches")}
        ok = all(v["matches"] for v in kinds.values())
        matched += ok
        out[case] = {"expect": cases_module.spec_of(case)["expect"], "matches": ok, **kinds}
    return {"total": len(names), "matched": matched,
            "decisions_recorded": sum(bool(v[k]["decision"]) and v[k]["recorded"] for v in out.values()
                                      for k in ("story", "carousel")),
            "cases": out}


def withdrawn(cases_module) -> dict:
    """The gate's check on one pool photo whose credits.json is changed after render."""
    try:
        from src.credits import withdrawn_credit
    except ImportError:
        return {"present": False}
    variants = {
        "kept": lambda imgs: imgs,
        "entry_removed": lambda imgs: [],
        "licence_changed": lambda imgs: [{**imgs[0], "license": "CC BY-NC 4.0"}],
        "source_excluded": lambda imgs: [{**imgs[0], "source_url": "https://www.davidrumsey.com/luna/x"}],
        "licence_removed": lambda imgs: [{**imgs[0], "license": ""}],
    }
    out = {}
    for name, change in variants.items():
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            cases_module.build_run(work, "verified_complete_control")
            pool = work / "assets" / "topic"
            data = json.loads((pool / "credits.json").read_text(encoding="utf-8"))
            (pool / "credits.json").write_text(json.dumps({"images": change(data["images"])}), encoding="utf-8")
            out[name] = withdrawn_credit(pool / "01_commons.jpg")
    with tempfile.TemporaryDirectory() as d:
        work = Path(d)
        cases_module.build_run(work, "verified_complete_control")
        (work / "assets" / "topic" / "credits.json").write_text("{not json", encoding="utf-8")
        out["unreadable_file"] = withdrawn_credit(work / "assets" / "topic" / "01_commons.jpg")
    caught = sum(bool(v) for k, v in out.items() if k not in ("kept", "unreadable_file"))
    return {"present": True, "withdrawals_caught": f"{caught} of {len(variants) - 1}",
            "kept_passes": out["kept"] == "", "unreadable_left_to_the_ledger": out["unreadable_file"] == "",
            "reasons": out}


def real_runs(output: Path) -> dict:
    from src import ai_label
    from src.publishable import photo_posts
    try:
        from src.credits import withdrawn_credit
    except ImportError:
        withdrawn_credit = None
    from src.multi_format import slide_photos
    posts, c = [], Counter()
    decided: dict[tuple, dict] = {}
    gate = Counter()
    gate_flags = []
    runs = sorted(p for p in output.glob("run_*") if p.is_dir())
    for run in runs:
        stills = photo_posts(run)
        for folder in ("stories", "carousel", "carousel_fb"):
            group = [p for p in stills if p.parent.name == folder]
            if not group:
                continue
            label = ai_label.assess_photos(group)
            held = bool(label.get("facebook_hold", label["ai_media"]))
            reason = (label.get("facebook_reasons") or [""])[0]
            decisions = label.get("rights_decisions") or []
            for dec in decisions:
                decided[(run.name, dec.get("file"))] = dec
            c["total"] += 1
            c["facebook_held" if held else "facebook_posted"] += 1
            c["instagram_flagged"] += bool(label["on"])
            c["held_without_reason"] += held and not reason
            posts.append({"run": run.name, "kind": folder, "facebook": "held" if held else "posted",
                          "bare": any(ai_label.still_sources(p) is None for p in group),
                          **({"reason": reason} if held else {}),
                          "rights_decisions": [f"{d.get('file')}: {d.get('decision')}" for d in decisions]})
            if withdrawn_credit is not None:
                shown = list(dict.fromkeys(p for s in group for p in slide_photos(Path(s))))
                flags = [f"{Path(p).name}: {why}" for p in shown for why in [withdrawn_credit(p)] if why]
                gate["posts_checked"] += 1
                gate["posts_with_shown_photos"] += bool(shown)
                gate["posts_flagged_withdrawn"] += bool(flags)
                if flags:
                    gate_flags.append({"run": run.name, "kind": folder, "flags": flags})
    entries, by_decision = [], Counter()
    bare_runs = {p["run"] for p in posts if p["bare"]}
    for run in runs:
        try:
            assets = json.loads((run / "provenance.json").read_text(encoding="utf-8")).get("assets") or []
        except (OSError, ValueError, AttributeError):
            continue
        for a in assets:
            if not isinstance(a, dict) or a.get("rights_status") == "verified":
                continue
            dec = decided.get((run.name, a.get("file")))
            parts = str(a.get("path") or "").replace(chr(92), "/").split("/")
            on_disk = len(parts) > 1 and (run / parts[-2] / parts[-1]).is_file()
            decision = (dec["decision"] if dec else
                        "not consulted: no photo post of the run has a still without a record"
                        if run.name not in bare_runs else
                        "not consulted: the file is on disk, judged by its own record" if on_disk else
                        "not consulted: the run's video is judged without the ledger (no video record, or AI first)")
            by_decision[decision] += 1
            entries.append({"run": run.name, "file": a.get("file"), "rights_status": a.get("rights_status"),
                            "license": a.get("license"), "source_url": a.get("source_url"), "decision": decision,
                            **({"reason": dec.get("reason")} if dec else {})})
    no_fb_copy = [p for p in posts if p["kind"] != "carousel_fb"]   # the count without Facebook's carousel copy
    return {"run_folders": len(runs), "photo_posts": dict(c),
            "photo_posts_without_carousel_fb": {"total": len(no_fb_copy),
                                                "facebook_posted": sum(p["facebook"] == "posted" for p in no_fb_copy),
                                                "facebook_held": sum(p["facebook"] == "held" for p in no_fb_copy)},
            "posts": posts,
            "decisions_recorded": len(decided),
            "decisions_by_kind": dict(Counter(d["decision"] for d in decided.values())),
            "not_verified_ledger_entries": {"total": len(entries), "by_decision": dict(by_decision),
                                            "entries": entries},
            "posting_gate_withdrawn": ({**dict(gate), "flagged": gate_flags} if withdrawn_credit else "n/a (base)")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--code", default=str(OWN_TREE))
    args = ap.parse_args()
    sys.path.insert(0, str(Path(args.code).resolve()))
    socket.socket.connect = _refuse
    import logging
    logging.disable(logging.CRITICAL)
    cases = _cases()
    result = {"item3_synthetic": synthetic(cases, list(cases.CASES)),
              "item2_synthetic": synthetic(cases, list(cases.GUARD_CASES)),
              "item4_synthetic": withdrawn(cases)}
    output = Path(args.root).resolve() / "output"
    result["real_runs"] = real_runs(output) if output.is_dir() else {"present": False}
    print(json.dumps(result, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
