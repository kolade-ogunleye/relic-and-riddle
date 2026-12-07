"""
src/card_ledger.py
==================
Every operator-facing card a run sends is kept with the run (cards.jsonl in its folder), and when the
run ends each card is checked against the run's own records. The mismatches the operator found by eye
on 2026-10-24 (Approve offered on a release-blocked version, "(by -)" in a stamp, a reason cut mid-word,
a time estimate of 79 min for a 20-min run) were all visible by comparing a card with the record; this
makes that comparison every time and files what it finds in the improvement ledger (src/improve.py),
where a recurring finding becomes a proposal.
"""

import html
import json
import logging
import re
from datetime import UTC, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import config

log = logging.getLogger(__name__)

LEDGER = "cards.jsonl"
PLACEHOLDER_NAME = re.compile(r"\bby (?:-|None|unknown|\d{6,})(?!\w)")  # "(by -)", "by 8728071488"
ROOM_FOR_MORE = 3000   # a card shorter than this had room for the words a "…" cut off (Telegram allows 4096)
SESSION_GAP_SECONDS = 1800  # uncovered time this long between stages: a later session of the same run (a re-render)
# QF-208: the rules audit() applies and their version; a stored assessment names the version that made it, so a count
# is never read against rules that changed since. Raise the version whenever a rule is added, removed or changed.
RULES = ("approve_on_blocked", "placeholder_name", "cut_short", "repeated_line", "estimate", "progress_stale")
RULES_VERSION = "cards-1"
# What an assessment says about a run's cards: checked (each rule ran or was skipped with a reason), no card evidence
# (no ledger, or nothing readable in it), or unavailable (the ledger or a record could not be read, or a rule failed).
CHECKED, NO_CARDS, UNAVAILABLE = "checked", "no_cards", "unavailable"


def _callbacks(buttons: Any) -> List[str]:
    """Every callback_data in a keyboard, however it is nested."""
    found: List[str] = []
    if isinstance(buttons, dict):
        if buttons.get("callback_data"):
            found.append(str(buttons["callback_data"]))
        for v in buttons.values():
            if isinstance(v, (list, dict)):
                found += _callbacks(v)
    elif isinstance(buttons, list):
        for b in buttons:
            found += _callbacks(b)
    return found


def record(run_id: Optional[str], kind: str, text: str, buttons: Any = None, message_id: Optional[int] = None) -> None:
    """Appends one card to the run's ledger. Never raises: a ledger must not break a run."""
    if not run_id or not text:
        return
    try:
        path = config.OUTPUT_DIR / run_id / LEDGER
        path.parent.mkdir(parents=True, exist_ok=True)
        line = {"at": datetime.now(timezone.utc).isoformat(), "kind": kind, "text": text,
                "buttons": _callbacks(buttons), "message_id": message_id}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except (OSError, TypeError, ValueError) as e:
        log.debug("Card not recorded for %s: %s", run_id, e)


def cards(run_dir: Path) -> List[Dict[str, Any]]:
    path = Path(run_dir) / LEDGER
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, ValueError):
        return None


def run_timing(timings: object) -> tuple[float | None, bool]:
    """Seconds measured in the latest review session and whether any timing data was unreadable (the rows as
    stage_timer.stage_rows reads them for every reader; a row with no time cannot place its session)."""
    from .stage_timer import stage_rows
    rows, damaged = stage_rows(timings)
    session: list[tuple[float, float, str]] = []
    for row in rows:
        if "at" not in row:
            damaged += 1
            continue
        when = datetime.fromisoformat(row["at"])
        stamp = (when if when.tzinfo else when.replace(tzinfo=UTC)).timestamp()
        if session and stamp - row["seconds"] - session[-1][0] > SESSION_GAP_SECONDS:
            session.clear()
        session.append((stamp, row["seconds"], row["stage"]))
    if not any(stage == "review_proxy" for _, _, stage in session):
        return None, bool(damaged)
    stamps = [stamp for stamp, _, _ in session]
    return max(stamps) - min(stamps) + session[0][1], bool(damaged)


def run_seconds(timings: object) -> Optional[float]:
    return run_timing(timings)[0]


def estimate_minutes(text: str) -> Optional[float]:
    """The minutes a progress card promised ("Time left: ~19 min", "about a minute"), None if it did not."""
    plain = re.sub(r"<[^>]+>", "", text)
    m = re.search(r"Time left:\s*~?(\d+)\s*min", plain)
    if m:
        return float(m.group(1))
    if re.search(r"Time left:\s*(?:about|under) a minute", plain):
        return 1.0
    return None


def audit(run_dir: Path) -> List[Tuple[str, str]]:
    """(klass, detail) for every card that did not match the run's records."""
    run_dir = Path(run_dir)
    sent = cards(run_dir)
    if not sent:
        return []
    return _apply_rules(run_dir, sent, {})


def assess(run_dir: Path | None) -> dict[str, Any]:
    """QF-208: the whole assessment of a run's cards, to be stored with its attempt: {"status": checked | no_cards |
    unavailable, "rule_version", "cards" (records read), "unreadable" (lines that were not), "rules" {rule: checked |
    "skipped: <why>"}, "findings" [(klass, detail)], "error"}. Missing evidence and a failed check are said as such,
    never as a clean result. Never raises."""
    out: dict[str, Any] = {"status": NO_CARDS, "rule_version": RULES_VERSION, "cards": 0, "unreadable": 0,
                           "rules": {}, "findings": [], "error": ""}
    if run_dir is None:
        out["error"] = "no run folder"
        return out
    path = Path(run_dir) / LEDGER
    try:
        if not path.is_file():
            out["error"] = "no card ledger"
            return out
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except (OSError, UnicodeDecodeError) as e:
        out.update(status=UNAVAILABLE, error=f"card ledger unreadable: {e}"[:300])
        return out
    sent = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        if isinstance(row, dict):
            sent.append(row)
        else:
            out["unreadable"] += 1
    out["cards"] = len(sent)
    if not sent:
        out["error"] = "no readable card in the ledger"
        if out["unreadable"]:
            out["status"] = UNAVAILABLE
        return out
    try:
        out["findings"] = _apply_rules(Path(run_dir), sent, out["rules"])
        out["status"] = CHECKED
    except Exception as e:  # noqa: BLE001 - a rule that fails makes the assessment unavailable, never clean
        out.update(status=UNAVAILABLE, findings=[], error=f"{type(e).__name__}: {e}"[:300])
    return out


def _apply_rules(run_dir: Path, sent: list[dict[str, Any]], coverage: dict[str, str]) -> list[tuple[str, str]]:
    """The rules over the run's cards; `coverage` gets each rule's "checked" or "skipped: <why>"."""
    findings: list[tuple[str, str]] = []
    report = _read_json(run_dir / "release_report.json")
    actual = run_seconds(_read_json(run_dir / "timings.json"))
    for rule in ("placeholder_name", "cut_short", "repeated_line"):
        coverage[rule] = "checked"
    coverage["approve_on_blocked"] = "checked" if report else "skipped: no release report"
    for rule in ("estimate", "progress_stale"):
        coverage[rule] = "checked" if actual else "skipped: the run's length is not known (it did not reach review)"

    # 1. Approve offered while the release gate blocked that version.
    if report:
        from .release import blocking_checks
        blocked = blocking_checks(report, dry_run=bool(report.get("dry_run")))
        for c in sent:
            if c.get("kind") == "review" and any(b.startswith("approve:") for b in c.get("buttons", [])) and blocked:
                findings.append(("ui.approve_on_blocked",
                                 "The review card offered Approve while the release gate blocked this version: "
                                 + "; ".join(x["name"] for x in blocked)))
                break

    # 2. A placeholder where a name should be.
    for c in sent:
        hit = PLACEHOLDER_NAME.search(re.sub(r"<[^>]+>", "", c.get("text", "")))
        if hit:
            findings.append(("ui.placeholder_name", f"A {c.get('kind')} card says '{hit.group(0)}' where a name should be"))
            break

    # 3. Words cut off with room to spare.
    for c in sent:
        text = c.get("text", "")
        if "…" in text and len(text) < ROOM_FOR_MORE:
            cut = re.search(r"(\S+)…", text)
            findings.append(("ui.cut_short", f"A {c.get('kind')} card cut its text at '{cut.group(1) if cut else '…'}' "
                                             f"with room for {ROOM_FOR_MORE - len(text)} more characters"))
            break

    # 3b. A line said twice on one card (the cancelled card printed the run's label as its title and
    #     again in a code line, 2026-10-24).
    for c in sent:
        raw = c.get("text", "")
        plain = html.unescape(re.sub(r"<[^>]+>", "", raw))
        spans = [html.unescape(s).strip(" []·") for s in re.findall(r"<(?:b|i|code)>(.*?)</(?:b|i|code)>", raw)]
        twice = next((s for s in spans if len(s) >= 20 and plain.count(s) >= 2), None)
        if twice:
            findings.append(("ui.repeated_line", f"A {c.get('kind')} card says '{twice[:60]}' twice"))
            break

    # 4. The first estimate against the run's real length (only once the run finished).
    if actual:
        first = next((c for c in sent if c.get("kind") == "progress" and estimate_minutes(c.get("text", ""))), None)
        if first:
            promised, took = estimate_minutes(first["text"]), actual / 60
            if promised > took * 2 + 5 or promised < took / 2 - 5:
                findings.append(("ui.estimate", f"The first progress card promised ~{promised:.0f} min; the run took {took:.0f} min"))

    # 5. A progress card still on an early step when the run reached its review.
    if actual:
        last = next((c for c in reversed(sent) if c.get("kind") == "progress"), None)
        if last:
            m = re.search(r"🔄 <b>Step (\d+)/(\d+)", last.get("text", ""))
            if m and int(m.group(1)) < int(m.group(2)) - 1:
                findings.append(("ui.progress_stale", f"The last progress card showed step {m.group(1)} of {m.group(2)} "
                                                      "although the run reached its review package"))
    return findings
