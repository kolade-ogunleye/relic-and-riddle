"""Edit text for the drawn Story frames (rc90).

A wrong line on a Story could only be fixed by a whole new version (voice, music, pictures), one of the two an episode
may have. The words of each Story frame that is drawn and posted are now fields of Edit text (FIELDS): the changed
frames meet the drawing rules here and are drawn again, each on its own photo, in a folder beside the live one (`draw`),
the edit's one fact check runs (main.edit_copy), and only then `commit` puts the new set in place with the new copy.
Nothing else of the run is drawn, voiced or counted as a version.

The swap is two renames and the database's own commit, under one lock per run (`editing`). A record written first
(JOURNAL) says what the new copy is, so `settle` finishes an edit that a stopped process left half way: the set the
database's copy names stays, the other goes.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# (the label the operator types after "story 1", the slide's field)
FIELDS = (("small heading", "kicker"), ("line 1", "line1"), ("line 2", "line2"), ("sentence", "body"))
LABEL = r"story[ \t]*[1-9][ \t]*(?:small[ \t]+heading|line[ \t]*[12]|sentence)"   # in a reply (control "edittext")
_KEY = re.compile(r"story_([1-9])_(kicker|line1|line2|body)")
# Lines that look like a Story label but are none (misread): "story one line 1 ...", "line 1: ..."
_NUMBER = r"(?:\d+|one|two|three)"
_STORY = rf"(?:story|stories|slide|frame)[ \t]*{_NUMBER}[ \t]*[,.-]?[ \t]*"
_FIELD = rf"(?:(?:small[ \t]*)?heading|lin(?:e|es)?[ \t]*{_NUMBER}|sentence)"
_LABELLED = re.compile(rf"^[ \t]*{_STORY}{_FIELD}[ \t]*[:=][^\n]{{0,30}}", re.IGNORECASE | re.MULTILINE)
_NEAR = re.compile(rf"^[ \t]*(?:{_STORY}(?:(?:{_FIELD}|title|body|text|kicker)\b|[:=])"
                   rf"|(?:(?:story|stories)[ \t]+)?{_FIELD}[ \t]*[:=])[^\n]{{0,30}}", re.IGNORECASE | re.MULTILINE)
HEADING_LIMIT = 80   # characters of a heading line; no Story layout holds as many, so it is said before drawing

STAGED, BEFORE = "stories_edit_new", "stories_edit_before"   # beside stories/, never where a poster or a card reads
JOURNAL = "stories_edit.json"
_BAIT = {"ask": "it asks viewers to react, comment or share", "clickbait": "it reads as clickbait",
         "shouting": "it shouts (capitals or !!)"}
UNFINISHED = "A Story edit was stopped half way and its pictures are not put back yet. Try again in a minute."
FAILED = "❌ Not changed: the edit could not be finished. Try other words, or send it again in a minute."
CHECKING = "⏳ Checking your Story text, about a minute. The other buttons keep working."
BUSY = "❌ Not changed: another edit of this episode is still being checked. Send yours again in a minute."
IN_USE = "❌ Not changed: the Story pictures are in use just now. Send the edit again in a minute."


class StoryRefused(ValueError):
    """The new words cannot go on the Story: `reasons` as edit_refusal keeps them, {"claim", "where", "why"}."""

    def __init__(self, reasons: list[dict[str, str]]):
        super().__init__("; ".join(f"{r['where']}: {r['why']}" for r in reasons))
        self.reasons = reasons


def _reason(where: str, claim: Any, why: str) -> dict[str, str]:
    return {"claim": str(claim or "").strip() or where, "where": where, "why": why}


# ------------------------------------------------------------------ the fields
def is_field(key: str) -> bool:
    return bool(_KEY.fullmatch(str(key)))


def _parts(key: str) -> tuple[int, str]:
    """A field key's Story number and slide field: "story_1_line2" -> (1, "line2")."""
    _, n, field = key.split("_")
    return int(n), field


def field_key(label: str) -> str:
    """The change's key for a typed LABEL: "Story 1 line 2" -> "story_1_line2"."""
    said = " ".join(re.sub(r"(\d)", r" \1 ", label.lower()).split())   # "story1 line2" reads as "story 1 line 2"
    _, n, name = said.split(" ", 2)
    return f"story_{n}_{dict(FIELDS)[name]}"


def field_name(key: str) -> str:
    """"story_1_line2" -> "Story 1 line 2", as every reply says it; another field's name with its spaces."""
    if not is_field(key):
        return key.replace("_", " ")
    n, field = _parts(key)
    return f"Story {n} {next(label for label, f in FIELDS if f == field)}"


def value(payload: dict[str, Any], key: str) -> str:
    """The Story words a field's key names, as the copy has them."""
    n, field = _parts(key)
    return str(payload["story_slides"][n - 1].get(field) or "")


def names_story(text: str) -> bool:
    """Whether a reply holds a Story field (its edit draws, so it takes about a minute)."""
    return bool(re.search(rf"(?:^|\n|;)[ \t]*{LABEL}[ \t]*:", text or "", re.IGNORECASE))


def misread(changes: dict[str, str], labelled: bool) -> str:
    """A line that is nearly a Story label ("story one line 1: ...", "line 1: ...") and so fell into another field, or
    would be taken whole as the caption (`labelled` False: the reply has no label at all); "" when there is none. In a
    title or caption sent under its own label only a whole label counts: words like "Story 2 of 5: the wall" stay."""
    for key, words in changes.items():
        if m := (_NEAR if is_field(key) or not labelled else _LABELLED).search(words):
            return m.group(0).strip()
    return ""


def editable(run: dict[str, Any] | None) -> list[tuple[int, dict[str, Any]]]:
    """(number, slide) of each Story frame the run posts (release.story_frames: the script's third slide is the
    poll's and is never drawn), or [] when they cannot all be drawn again: no frames, one of them missing, or frames
    with no record of their photo."""
    from . import still_layout
    from .multi_format import STORY_FRAMES
    from .release import story_frames
    slides = ((run or {}).get("script_payload") or {}).get("story_slides") or []
    if not run or not run.get("master_video_path") or not slides:
        return []
    frames = story_frames(Path(run["master_video_path"]).parent)
    if [p.name for p in frames] != list(STORY_FRAMES[:len(slides)]) or not all(
            ((still_layout.load(p) or {}).get("recipe") or {}).get("photo") for p in frames):
        return []
    return list(enumerate(slides[:len(frames)], 1))


def not_offered(run: dict[str, Any] | None, changes: dict[str, str]) -> str:
    """The refusal when a change names a Story that is not posted, or none can be drawn again; "" otherwise."""
    offered = [n for n, _ in editable(run)]
    if not offered:
        return ("Nothing was changed: this episode's Stories cannot be drawn again, so their text cannot be edited. "
                "Regenerate makes new ones.")
    if all(_parts(key)[0] in offered for key in changes):
        return ""
    return f"Nothing was changed: this episode posts only Story {' and '.join(map(str, offered))}."


def template(run: dict[str, Any] | None) -> str:
    """The Story fields as Edit text offers them, one field a line, a blank line between Stories ("" when none can
    be edited)."""
    return "\n\n".join("\n".join(f"story {n} {label}: {' '.join(str(slide.get(key) or '').split())}".rstrip()
                                 for label, key in FIELDS) for n, slide in editable(run))


def with_changes(payload: dict[str, Any], changes: dict[str, str]) -> None:
    """Puts the changed fields into `payload`'s Story slides (copies) and takes off the figure notes of those Stories,
    which the drawing makes again."""
    slides = [dict(s) for s in payload["story_slides"]]
    changed = set()
    for key, value in changes.items():
        n, field = _parts(key)
        slides[n - 1][field] = value
        changed.add(n)
    payload["story_slides"] = slides
    for ledger in ("layout_holds", "figure_hedges"):   # each Story figure withheld or hedged, noted as it is drawn
        if payload.get(ledger):
            payload[ledger] = [r for r in payload[ledger]
                               if not (isinstance(r, dict) and _frame_of(r) in changed)]


# ------------------------------------------------------------------ the rules
def rule_reasons(slide: dict[str, Any], n: int) -> list[dict[str, str]]:
    """Why a changed Story's words may not be drawn, by the script's own rules for a Story slide
    (script_engine.validate_structure), one reason each in plain words; [] when they may."""
    from .bait_check import bait_findings
    from .multi_format import STORY_BODY_LINES, story_body_lines
    from .script_engine import AI_PHRASES, find_banned_tropes, story_body_word_limit
    words = {f: " ".join(str(slide.get(f) or "").split()) for _, f in FIELDS}
    body, where = words["body"], f"Story {n} sentence"
    out = [_reason(f"Story {n} {label}", words[f],
                   f"it is {len(words[f])} characters; a Story heading holds at most {HEADING_LIMIT}")
           for label, f in FIELDS if f != "body" and len(words[f]) > HEADING_LIMIT]
    heading = f"{words['kicker']}. {words['line1']} {words['line2']}."   # drawn in capitals: never read as shouting
    for found in bait_findings(heading, shouting=False) + bait_findings(body):
        out.append(_reason(f"Story {n}", found.phrase, _BAIT[found.kind] + ", which Meta shows to fewer people"))
    text = f"{heading} {body}"
    out += [_reason(f"Story {n}", t, "a pseudo-archaeology phrase is never used") for t in find_banned_tropes(text)]
    out += [_reason(f"Story {n}", p, "it reads as machine-written; say it in plain words")
            for p in AI_PHRASES if re.search(r"\b" + re.escape(p) + r"\b", text, re.IGNORECASE)]
    lines = story_body_lines(body)
    if lines > STORY_BODY_LINES:
        count = len(body.split())
        fit = max(6, min(story_body_word_limit(), count * STORY_BODY_LINES // lines - 1))
        out.append(_reason(where, body, f"it takes {lines} lines and the picture holds {STORY_BODY_LINES}; about {fit} "
                                        f"words fit ({count} now)"))
    if body and not body.endswith((".", "!", "?", "’", '"')):   # as the frame's own audit reads it
        out.append(_reason(where, body, "it must be a whole sentence, ending with a full stop"))
    return out


def _frame_of(row: dict[str, Any]) -> int:
    """The Story a figure-gate row is about ("Story frame 2"), or 0."""
    m = re.match(r"Story frame (\d+)", str(row.get("surface") or ""))
    return int(m[1]) if m else 0


def _figure_reasons(rows: Any, changed: set[int]) -> list[dict[str, str]]:
    out = []
    for r in rows or []:
        n = _frame_of(r)
        why = ("the checked facts give this figure with a hedge (about, over, nearly) or as a range; say it as they do"
               if re.search(r"hedge|range|span", str(r.get("reason"))) else
               "the narration and the checked facts do not state this figure")
        if n not in changed:
            why = (f"you did not change Story {n}, but it must be drawn again with this edit, and {why}; change that "
                   "line too")
        out.append(_reason(f"Story {n}", r.get("drawn"), why))
    return out


def _heading_figures(payload: dict[str, Any], n: int, notes: list[str]) -> list[dict[str, str]]:
    """The figure gate on a changed small heading, exactly as on line 1 (visual_engine.gate_drawn; the drawing gates the
    lines and the sentence only): its refusals; a figure that lacks only its signed hedge is given it, and
    `notes` says so."""
    from .figures import deck_lead, names_from
    from .typography import spoken_units
    from .visual_engine import gate_drawn
    narration = str(payload.get("narration_script") or "")
    names_from(narration)
    slide = payload["story_slides"][n - 1]
    hedged: list[dict[str, Any]] = []
    said = spoken_units(str(slide.get("kicker") or ""), narration, deck_lead(payload))
    gated, rows = gate_drawn({"line1": said}, payload, f"Story frame {n}", ("line1",), hedged=hedged)
    if hedged and not rows:
        slide["kicker"] = gated["line1"]
        notes += [f"Story {n} shows “{h['hedged']}”: the facts give that figure with its hedge" for h in hedged]
    return _figure_reasons(rows, {n})


def _limits(payload: dict[str, Any], words: dict[str, Any], n: int) -> list[dict[str, str]]:
    """The headline figure rule (figure_gate.headline_figure_faults, a title's) on a changed Story's words as drawn: a
    limit the facts do not give ("over 12 metres" for 12), another kind of hedge, one value of a disputed range. The
    drawing's own gate asks only whether the figure is signed."""
    from .figure_gate import disputed_groups, headline_figure_faults
    from .figures import _canon, hedge_direction, parse
    from .visual_engine import _loaded_sheet, evidence_figures
    evidence = evidence_figures(payload)
    disputed = disputed_groups({**payload, "fact_sheet": _loaded_sheet(payload)})

    def below(f: Any) -> bool:   # "under 12 metres" for a fact of 12: the title's rule reads a false floor only
        same = [s for s in evidence if s.values == f.values and _canon(s.unit) == _canon(f.unit)]
        return hedge_direction(f.hedge) < 0 and bool(same) and not any(hedge_direction(s.hedge) < 0 for s in same)
    out = []
    for text in (words.get("kicker"), f"{words.get('line1') or ''} {words.get('line2') or ''}", words.get("body")):
        for f in parse(str(text or "")):
            if (f.unit or f.scale) and (below(f) or headline_figure_faults(f.drawn(), evidence, disputed)):
                out.append(_reason(f"Story {n}", f.drawn(), "the checked facts do not put this figure that way (over, "
                                   "under, about, or one end of a range); say it as they do"))
    return out


def _no_glyph(n: int, text: Any, missing: Any) -> dict[str, str]:
    shown = " ".join(c if c.isprintable() and not c.isspace() else f"U+{ord(c):04X}" for c in missing or "")
    return _reason(f"Story {n}", text, f"no font here draws {shown}; use other characters")


# ------------------------------------------------------------------ drawing
def draw(generator: Any, run_dir: Path, payload: dict[str, Any], edited: set[str]) -> list[str]:
    """Draws the Stories whose fields (`edited`) changed from `payload` into STAGED (generator.redraw_story_set: the
    same photos, credits, brand and layout rules; the other Story kept byte for byte where the new words fit at its
    size) and puts the set's measured audit on the payload. Returns what the owner is told of it. Raises StoryRefused
    when the changed words cannot be drawn whole and as they are, OSError when the files are in use."""
    from . import still_layout
    from .multi_format import StoryRecordMissing, story_credit_report
    from .refusal import LayoutError
    from .release import _plain_story_problem
    run_dir = Path(run_dir)
    if (run_dir / JOURNAL).is_file():
        raise BlockingIOError("an earlier Story edit is not settled yet")
    changed = {_parts(key)[0] for key in edited}
    reasons = [r for n in sorted(changed) for r in rule_reasons(payload["story_slides"][n - 1], n)]
    if reasons:
        raise StoryRefused(reasons)
    notes: list[str] = []
    for key in sorted(k for k in edited if k.endswith("_kicker")):
        reasons += _heading_figures(payload, _parts(key)[0], notes)
    if reasons:
        raise StoryRefused(reasons)
    staged = run_dir / STAGED
    try:
        frames, layout = generator.redraw_story_set(run_dir, payload, staged, changed)
    except StoryRecordMissing as e:
        raise StoryRefused([_reason(f"Story {e.frame}", "", (
            "its photo is no longer on this computer" if e.had_photo else "no record says which photo it was drawn on")
            + ", so it cannot be drawn again; Regenerate makes new Stories")]) from e
    except LayoutError as e:
        log.info("The edited Story cannot be drawn: %s", e)
        first = getattr(e, "first", None)   # the changed words' own trouble, before the other Story had to move
        raise StoryRefused([*(_undrawn(first, changed) if first else []), *(
            r for r in _undrawn(e, changed) if not first or r["where"] not in {f"Story {n}" for n in changed})]) from e
    entries = dict(enumerate(layout, 1))
    reasons = [_no_glyph(n, e.get("text"), e.get("chars")) for n, e in entries.items() if e.get("refused")]
    for n in sorted(changed):
        reasons += _figure_reasons((entries[n].get("figure_withheld") or {}).get("figures"), changed)
        drawn = ((still_layout.load(frames[n - 1]) or {}).get("recipe") or {}).get("slide") if not reasons else None
        reasons += _limits(payload, drawn, n) if drawn else []
    if reasons:
        raise StoryRefused(reasons)
    # a credit the new set loses; one the live set lacks too is the release gate's to hold, not the new words' doing
    held = story_credit_report([run_dir / "stories" / p.name for p in frames])["problems"]
    reasons = [_reason("Stories", "", _plain_story_problem(p)) for p in story_credit_report(frames)["problems"]
                if p not in held]
    if not reasons:
        reasons = _audited(payload, staged, {frames[n - 1].name: n for n in changed})
    if reasons:
        raise StoryRefused(reasons)
    notes += [f"Story {n} shows “{h['hedged']}”: the facts give that figure with its hedge" for n in sorted(changed)
              for h in (entries[n].get("figure_hedged") or {}).get("figures") or []]
    return notes + [f"Story {n} was drawn again too: the new words need another text size, and both Stories share one"
                    for n, frame in enumerate(frames, 1) if n not in changed
                    and frame.read_bytes() != (run_dir / "stories" / frame.name).read_bytes()]


def _undrawn(e: Any, changed: set[int]) -> list[dict[str, str]]:
    """Why a frame could not be drawn (a refusal.LayoutError), in plain words."""
    from .font_engine import GlyphRefused
    from .typography import TextFitError
    if rows := getattr(e, "rows", None):
        return _figure_reasons(rows, changed)
    n = getattr(e, "frame", None) or min(changed)
    if isinstance(e, GlyphRefused):
        return [_no_glyph(n, e.text, e.missing)]
    if isinstance(e, TextFitError):
        return [_reason(f"Story {n}", e.text, "it does not fit the picture; use fewer or shorter words (nothing is "
                                              "ever cut to fit)")]
    return [_reason(f"Story {n}", "", "these words do not sit well on the picture; try a longer or a shorter line")]


def _audited(payload: dict[str, Any], staged: Path, changed: dict[str, int]) -> list[dict[str, str]]:
    """The new set through the quality audit's own measured Story checks (video_qa.audit_story_cards, without its
    model look), in place of the old set's findings on the run's audit record; returns what blocks a changed frame."""
    from .video_qa import QualityAuditor
    audit = QualityAuditor().audit_story_cards(staged, payload, look=False)
    blocking = [i for i in audit["issues"] if i.get("severity") in ("critical", "major") and i.get("card") in changed]
    if blocking:
        return [_reason(f"Story {changed[i['card']]}", "", f"it fails its layout check ({i['issue']})")
                for i in blocking]
    quality = payload.get("self_healing")
    if not isinstance(quality, dict):   # no audit on record: the release gate says so as it did
        return []
    parts = dict(quality.get("atomic_breakdown") or {})
    old = (parts.get("stories") or {}).get("issues") or []

    def stale(issue: Any) -> bool:   # the old frames' findings, and their contrast (text_contrast_audit: "stories/…")
        return issue in old or (isinstance(issue, dict) and issue.get("type") == "text_contrast"
                                and str(issue.get("issue") or "").startswith("stories/"))
    parts["stories"] = audit
    if isinstance(parts.get("text_contrast"), dict):
        parts["text_contrast"] = {**parts["text_contrast"], "issues": [
            i for i in parts["text_contrast"].get("issues") or [] if not stale(i)]}
    payload["self_healing"] = {**quality, "atomic_breakdown": parts, "issues": [
        i for i in quality.get("issues") or [] if not stale(i)] + audit["issues"]}
    return []


# ------------------------------------------------------------------ the swap
def discard(run_dir: Path) -> None:
    shutil.rmtree(Path(run_dir) / STAGED, ignore_errors=True)


def discard_drawing(db: Any, run_id: str) -> None:
    """A drawing that was not put in place (refused, or stopped by an error) goes, unless a swap is unfinished."""
    run_dir = Path((db.get_run(run_id) or {}).get("master_video_path") or "").parent
    if (run_dir / STAGED).is_dir() and not (run_dir / JOURNAL).is_file():
        discard(run_dir)


def _rename(source: Path, target: Path) -> None:
    """Path.rename, tried for two seconds: Windows refuses it while a card's upload or a backup reads a frame."""
    for left in range(9, -1, -1):
        try:
            source.rename(target)
            return
        except PermissionError:
            if not left:
                raise
            time.sleep(0.2)


def _finish(run_dir: Path, keep_new: bool) -> None:
    """Leaves one whole set in stories/: the new one with the old deleted, or the old one put back. Safe to repeat."""
    live, staged, before = run_dir / "stories", run_dir / STAGED, run_dir / BEFORE
    if before.is_dir() and not keep_new:
        discard(run_dir)
        if live.is_dir():
            _rename(live, staged)
        _rename(before, live)
    shutil.rmtree(before, ignore_errors=True)
    discard(run_dir)
    if not before.exists():
        (run_dir / JOURNAL).unlink(missing_ok=True)


def commit(run_dir: Path, payload: dict[str, Any], save) -> bool:
    """Puts the STAGED set in place of the live one together with `save()`, which records the new copy (True) or
    refuses (False): refused, or stopped by an error, the old set is back. OSError when a frame is in use."""
    from .atomic_files import write_json
    run_dir = Path(run_dir)
    write_json(run_dir / JOURNAL, {"story_slides": payload["story_slides"]})
    saved = False
    try:
        _rename(run_dir / "stories", run_dir / BEFORE)
        _rename(run_dir / STAGED, run_dir / "stories")
        saved = bool(save())
    finally:
        _finish(run_dir, saved)
    return saved


@contextmanager
def editing(db: Any, run_id: str):
    """One Story edit of a run at a time, in every process: yields whether this caller has it."""
    from .publication_lock import exclusive
    with exclusive(db.db_path, "story-edit:" + run_id) as mine:
        yield mine


def whole(run: dict[str, Any]) -> bool:
    """Whether stories/ holds one whole set, the one the run's copy names: False in a swap, or after one that was
    stopped or could not be put back (telegram_state.review_fingerprint then binds nothing)."""
    run_dir = Path(run["master_video_path"]).parent
    if not (run_dir / BEFORE).is_dir():
        return True
    try:
        meant = json.loads((run_dir / JOURNAL).read_text(encoding="utf-8")).get("story_slides")
    except (OSError, ValueError, AttributeError):
        return False
    return (run_dir / "stories").is_dir() and (run.get("script_payload") or {}).get("story_slides") == meant


def settle(db: Any, run_id: str) -> None:
    """Finishes a swap a stopped process left half way (JOURNAL): while the review waits, the new set stays when the
    database holds its copy, else the old one is put back. Once it is approved only the put-back is done (the set
    that was approved); a review decided otherwise is left alone. Nothing to do, or an edit under way: nothing. Never
    raises; a set still not whole binds no review (whole)."""
    try:
        run = db.get_run(run_id) or {}
        run_dir = Path(run.get("master_video_path") or "").parent
        if not run.get("master_video_path") or not (run_dir / JOURNAL).is_file():
            return
        with editing(db, run_id) as mine:
            decision = (db.get_approval(run_id) or {}).get("decision")
            if mine and (decision == "pending" or decision == "approved" and not whole(db.get_run(run_id) or run)):
                _settle(db, run_id, run_dir)
    except (OSError, ValueError, AttributeError) as e:   # the review's own binding refuses a half-made set
        log.warning("An unfinished Story edit of %s could not be settled: %s", run_id, e)


def _settle(db: Any, run_id: str, run_dir: Path) -> None:
    if not (run_dir / JOURNAL).is_file():
        return
    meant = json.loads((run_dir / JOURNAL).read_text(encoding="utf-8")).get("story_slides")
    copy = ((db.get_run(run_id) or {}).get("script_payload") or {}).get("story_slides")
    keep = copy == meant and (run_dir / "stories").is_dir()
    log.warning("A Story edit of %s was stopped half way: %s.", run_id,
                "finished" if keep else "the old Stories are back")
    _finish(run_dir, keep)
