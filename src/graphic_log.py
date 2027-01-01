"""One entry per graphic type on the kept cut. A resting poster is shown but was not redrawn for its beat."""
import json
from collections import Counter
from pathlib import Path

# Use the same names as the planner. Keep all names and explanations shown in chat under our control.
_LABELS = {"numbers": "Numbers", "cross-section": "Cross-section", "route": "Route", "map": "Map",
           "timeline": "Timeline", "scale": "Scale", "labels": "Photo labels", "thennow": "Then and now"}
_TOO_FEW_YEARS = "needs two distinct narrated years"
_REFUSALS = {"no supported figure", "layout check failed", "drawing failed", "no drawing returned", _TOO_FEW_YEARS}


def _dates(events, words):
    """Count distinct planned years recognized by the same matcher that times the drawing."""
    from .beat_cues import Beat, year_said_at
    years = set()
    for event in events or ():
        try:
            years.add(int(event["year"]))
        except (KeyError, TypeError, ValueError):
            continue
    if not years or not words:
        return None
    narration = Beat(0.0, tuple((str(w["word"]), float(w["start"])) for w in words))
    return sum(year_said_at(year, narration) is not None for year in years), len(years)


def timeline_omission(events, script, words):
    """Check a Reel plan before drawing its poster. The recorded narration wins on a reused script.
    Without a recording, only check the script text. A standalone design preview can have neither."""
    if not words and script:
        words = [{"word": word, "start": 0.0} for word in script.split()]
    dates = _dates(events, words)
    return _TOO_FEW_YEARS if dates and dates[0] < 2 else None


def record(payload, built, available, shots, refused, words=()):
    """Replace the whole account on each attempt, before best_pass saves the matching payload."""
    from .graphic_match import SPEC_KEYS
    from .graphics import GRAPHIC_STEMS

    kinds = {stem: name for name, stem in GRAPHIC_STEMS.items()}
    kinds.update(labels="labels", thennow="thennow")

    def kind(p):
        stem = Path(p).stem.split(".")[0]
        return kinds.get(stem.removeprefix("graphic_")) if stem.startswith("graphic_") else None

    made = {kind(p) for p in built}
    offered = {kind(p) for p in available}
    present = [kind(p) for p in shots]
    planned = {name for name, field in SPEC_KEYS.items() if payload.get(field)}
    if payload.get("photo_labels"):
        planned.add("labels")
    plans = planned | made | offered | set(present) | set(refused)
    timing = {r["beat"]: r for r in payload.get("graphics_on_beats") or [] if isinstance(r.get("beat"), int)}
    ledger, lines = {}, []
    for name, label in _LABELS.items():
        if name not in plans:
            continue
        placed = [i for i, shown in enumerate(present, 1) if shown == name]
        drawn, why = [], ""
        dates = _dates(payload.get("timeline"), words) if name == "timeline" else None
        detail = ""
        if dates:
            detail = f" · {dates[0]} of {dates[1]} planned years matched in narration"
        elif name == "timeline":
            detail = " · no word timings" if not words else " · no usable years"
        for i in placed:
            row = timing.get(i, {})
            how = ""
            if name in GRAPHIC_STEMS and row.get("clip") == Path(shots[i - 1]).name:
                if row.get("drawn"):
                    drawn.append(i)
                    if row.get("why"):
                        how = " (shown as designed)"
                else:
                    how = " (still picture)"
            lines.append(f"{label} on beat {i}{how}{detail}")
        if not placed:
            if name in made:
                why = "left out of the final plan" if name in offered else "withdrawn after review"
            else:
                reason = refused.get(name)
                why = reason if reason in _REFUSALS else "no drawing returned"
            lines.append(f"{label} omitted · {why}{detail}")
        ledger[name] = {"planned": True, "made": name in made or name in offered or bool(placed),
                        "placed": placed, "drawn": drawn, "why": why}
        if dates:
            ledger[name].update(dates_matched=dates[0], dates_planned=dates[1])

    # Keep the other original design cards in the review. They are scheduled separately from beat redraws.
    for i, p in enumerate(shots, 1):
        if not present[i - 1] and p in available:
            lines.append(f"{Path(p).stem.removeprefix('graphic_')} on beat {i}")
    payload["graphics_ledger"] = ledger
    payload["graphics_note"] = "\n".join(f"🗺 {line}" for line in lines)


def summary(db, since: str) -> str:
    """Count each graphic once in a run, even after repairs, redraws or appearances on several beats."""
    totals, shown = Counter(), Counter()
    with db._conn() as conn:
        rows = conn.execute("SELECT script_payload_json FROM runs WHERE created_at >= ? "
                            "AND instr(script_payload_json, '\"graphics_ledger\"') > 0", (since,))
        for (text,) in rows:
            try:
                payload = json.loads(text)
            except (TypeError, ValueError):
                continue
            ledger = payload.get("graphics_ledger") if isinstance(payload, dict) else None
            if not isinstance(ledger, dict):
                continue
            for name in _LABELS:
                row = ledger.get(name)
                if not isinstance(row, dict) or row.get("planned") is not True:
                    continue
                beats = row.get("placed")
                if isinstance(beats, list) and all(type(b) is int and b > 0 for b in beats):
                    totals[name] += 1
                    shown[name] += bool(beats)
    figures = [f"{label.lower()} {shown[k]}/{totals[k]}" for k, label in _LABELS.items() if totals[k]]
    return "Graphics shown / planned · " + ", ".join(figures) if figures else ""
