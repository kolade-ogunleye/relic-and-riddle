"""D-16 (dev run 2026-12-07, Nazca): a repair pass never re-renders a span it could not change.

The scene planner locks each of our own graphics to the beat that names what it shows
(scene_planner.lock_narrative_graphics), so a re-plan that "replaces the flawed map" with a photo still showed the map:
three repair passes (about 40 minutes) re-rendered the same span and the run ended blocked on the same finding.

Once the next plan is made, each flagged span is compared with what that plan puts there (same source file, same
bytes); where none changed and nothing else is being repaired, the loop stops and the review card says which finding
the repair could not change. A finding on one of our graphics goes to the re-plan like a photo's. A flagged span is
the video check's or the deterministic audit's (video_qa.audit_scene_findings): one rule for both (rc89, Las Medulas:
an audit finding kept apart switched this rule off, and the same map was rendered three times).

D-16b (lander ruling, 2026-12-08): an optional graphic never blocks a release on its own. When that stop would keep a
major finding about one of our graphics (about_graphic: the finding names the graphic, its kind or what it draws), the
graphic is withdrawn from the run (withdrawable, without) and the same pass is planned again, so the beat shows its
own photo or footage; that plan is the pass's render, never an extra pass. The plan is taken only when a real picture
covers the span (replaced) and the Reel's photo coverage gate passes on it (passes_gate); else nothing is withdrawn
and the loop stops as before; beside a finding the next plan does answer, the graphic goes in the same pass (rc89).
The withdrawal is the run folder's record (WITHDRAWALS_FILE), by the clip's bytes: a resume keeps it
(without_withdrawn), the card says it (withdrawal_note), and the run's other surfaces and checks leave that drawing
out (shown: the carousel's diagram slide, the colour-blind, text-contrast and figure checks). A drawing made again
with other bytes is offered again; a Regenerate is a new run with its own folder, so it starts afresh.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any



def is_own_graphic(path: Path | str) -> bool:
    """One of our own drawn graphics (graphic_<stem>.mp4, or a faster draw of one: graphic_<stem>.x1.82.mp4)."""
    return Path(path).stem.startswith("graphic_")


def graphic_name(path: Path | str) -> str | None:
    """make_all's name for a graphic clip ("map" for graphic_map.mp4 and graphic_map.x1.82.mp4), or None."""
    from .graphics import GRAPHIC_STEMS   # here, so the release, carousel and audit readers below stay light
    stem = Path(path).stem.removeprefix("graphic_").split(".")[0]
    return {s: name for name, s in GRAPHIC_STEMS.items()}.get(stem)


VIDEO_CHECK = "the video check"   # who found a flagged span when the finding does not say


@dataclass
class Flag:
    """A video-check finding on one beat of the rendered video: the beat (1-based), what it showed (the plan's
    source file), the finding, for one of our graphics its make_all name, its span on the video's clock, its
    bytes' digest, the finding's severity and who found it."""
    beat: int
    source: Path
    finding: str
    graphic: str | None = None
    start: float = 0.0
    end: float = 0.0
    digest: str = ""
    severity: str = ""
    by: str = VIDEO_CHECK   # who found it, as the card says it


def digest(path: Path | str) -> str:
    """The file's sha256 ("" when it cannot be read): a span is the same only when its bytes are."""
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def flags(findings: Iterable[Any], scenes: Sequence[Path], durations: Sequence[float]) -> list[Flag]:
    """The flagged spans: each finding (a QAIssue: .beat 1-based, .issue) on the scene the video showed for that beat,
    with its time span on the video's clock, its bytes' digest, and for one of our graphics its name.
    A finding on a beat the plan does not have is left out."""
    starts = [sum(durations[:i]) for i in range(len(durations))]
    out: list[Flag] = []
    for f in findings:
        beat = int(getattr(f, "beat", 0) or 0)
        if not (1 <= beat <= len(scenes)):
            continue
        src = Path(scenes[beat - 1])
        start = starts[beat - 1] if beat - 1 < len(starts) else 0.0
        end = start + (float(durations[beat - 1]) if beat - 1 < len(durations) else 0.0)
        text = str(getattr(f, "issue", "") or "")
        out.append(Flag(beat, src, text, graphic_name(src) if is_own_graphic(src) else None, start, end,
                        digest(src), str(getattr(f, "severity", "") or "").lower(),
                        str(getattr(f, "by", "") or VIDEO_CHECK)))
    return out


def unchanged(found: Sequence[Flag], scenes: Sequence[Path], durations: Sequence[float]) -> list[Flag]:
    """The flagged spans the next plan leaves as they were: every scene the new plan shows over the span's time is
    the flagged source with the same bytes. [] when any flagged span changes (the repair can do something)."""
    starts = [sum(durations[:i]) for i in range(len(durations))]
    same: list[Flag] = []
    for fl in found:
        over = [Path(scenes[i]) for i, s in enumerate(starts)
                if i < len(scenes) and s < fl.end - 1e-6 and s + float(durations[i]) > fl.start + 1e-6]
        if over and all(_same_source(p, fl) for p in over):
            same.append(fl)
    return same


def _same_source(p: Path, fl: Flag) -> bool:
    if Path(p) == fl.source or (is_own_graphic(p) and is_own_graphic(fl.source)
                                and graphic_name(p) == graphic_name(fl.source) and graphic_name(p) is not None):
        return digest(p) == fl.digest
    return False


def stop_note(same: Sequence[Flag]) -> str:
    """The review card's line for a repair stopped before an identical render."""
    return "\n".join(
        f"⚠️ Repair stopped: beat {fl.beat} ({fl.source.name}) was flagged by {fl.by}: "
        f"“{fl.finding.strip()}”. The repair could not change it (the next plan showed the same "
        f"{'graphic' if fl.graphic else 'picture'}), so the video was not rendered again." for fl in same)


def record(found: Sequence[Flag]) -> list[dict[str, Any]]:
    """The flags as the payload's self-healing record."""
    return [{"beat": fl.beat, "source": fl.source.name, "graphic": fl.graphic,
             "span": [round(fl.start, 2), round(fl.end, 2)], "finding": fl.finding} for fl in found]



# D-16b: withdrawing an optional graphic whose major finding a re-plan cannot change ------------------------------

WITHDRAWALS_FILE = "graphic_withdrawals.json"   # in the run folder: this run's withdrawn graphics
MAJOR = ("major", "critical")
# The review card's name and mark for each of our graphics (by its clip's stem); any other is "Graphic", unmarked
LABELS = {"map": ("Map", "🗺"), "route": ("Route map", "🧭"), "timeline": ("Timeline", "📅"),
          "numbers": ("Number card", "🔢"), "scale": ("Size comparison", "📏"), "section": ("Cross-section", ""),
          "labels": ("Photo labels", "🏷"), "thennow": ("Then-and-now", "")}
FINDING_ROOM = 140   # the quoted finding on the card, cut at a word (the card's Summary has ROOM for every note)
# Words that name a drawn graphic, any kind, or one kind of it: a finding about the graphic says one of them
GRAPHIC_WORDS = ("graphic", "graphics", "animation", "animated", "diagram", "chart", "infographic", "overlay",
                 "legend", "drawing", "illustration")
KIND_WORDS = {"map": ("map", "maps", "locator", "globe", "inset", "pin", "marker", "scale", "border", "borders",
                      "coastline"),
              "route": ("route", "map", "stops"),
              "timeline": ("timeline", "dates", "date", "chronology"),
              "numbers": ("number", "numbers", "stat", "stats", "statistic", "statistics", "figure", "figures",
                          "card", "counter"),
              "scale": ("comparison", "compares", "scale", "silhouette", "silhouettes", "landmark"),
              "section": ("cross-section", "section", "cutaway", "levels", "layers"),
              "labels": ("label", "labels", "callout", "callouts"),
              "thennow": ("then-and-now",)}
PHOTO_WORDS = ("photo", "photos", "photograph", "photographs", "photographic", "footage")


def _key(path: Path | str) -> str:
    """A graphic's clip whatever its draw speed: "graphic_map" for graphic_map.mp4 and graphic_map.x1.82.mp4."""
    return Path(path).stem.split(".")[0]


def _words(text: str) -> set[str]:
    import re
    return set(re.findall(r"[a-z][a-z-]*", str(text or "").lower()))


def about_graphic(fl: Flag) -> bool:
    """True when the finding is about the graphic: it names no photo or footage (PHOTO_WORDS), and it names a graphic
    or this one's kind (KIND_WORDS) or what the graphic draws (graphic_match: its declared figures and names). A
    finding that names a photograph is about the photograph, whatever beat it is on and whatever else it says ("The
    photograph does not convey the scale of the lines", review R1): it never withdraws a graphic."""
    words = _words(fl.finding)
    if words & set(PHOTO_WORDS):
        return False
    kind = _key(fl.source).removeprefix("graphic_")
    if words & set(GRAPHIC_WORDS) or words & set(KIND_WORDS.get(kind, ())):
        return True
    from . import graphic_match
    return graphic_match.score(fl.source, fl.finding) >= graphic_match.THRESHOLD


def real_picture(path: Path | str) -> bool:
    """A photo or a footage clip: anything but one of our own drawn graphics or design cards."""
    return not is_own_graphic(path)


def withdrawable(same: Sequence[Flag], candidates: Sequence[Path]) -> list[Flag]:
    """The unchanged flagged spans to withdraw: one of our own graphics (a design card is bound, never withdrawn) with
    a major or critical finding about it (about_graphic), while a real picture is still offered. [] when none may go."""
    from .card_composition import is_card
    if not any(real_picture(c) for c in candidates):
        return []
    return [fl for fl in same if is_own_graphic(fl.source) and not is_card(fl.source) and fl.severity in MAJOR
            and fl.digest and about_graphic(fl)]


def beyond_repair(found: Sequence[Flag], beats: set[int]) -> bool:
    """True when every finding (`beats`: the beats with one) is a small one on our own drawing, or on a design card:
    the narration keeps that drawing on its beat and it is never withdrawn for this, so another pass would show it
    again (rc97)."""
    from .card_composition import is_card
    return bool(found) and beats == {fl.beat for fl in found} and all(
        is_own_graphic(fl.source) and (fl.severity not in MAJOR or is_card(fl.source)) for fl in found)


def without(media: Sequence[Path], gone: Iterable[Flag | dict[str, Any]]) -> list[Path]:
    """`media` without the withdrawn graphics (each Flag, or a row of the run's record): the clips with those bytes.
    A drawing made again with other bytes stays."""
    digests = {g.digest if isinstance(g, Flag) else str(g.get("digest") or "") for g in gone} - {""}
    if not digests:
        return list(media)
    return [m for m in media if not (is_own_graphic(m) and digest(m) in digests)]


def replaced(gone: Sequence[Flag], scenes: Sequence[Path], durations: Sequence[float]) -> bool:
    """True when the new plan shows a real picture over every withdrawn graphic's span."""
    starts = [sum(durations[:i]) for i in range(len(durations))]
    for fl in gone:
        over = [Path(scenes[i]) for i, s in enumerate(starts)
                if i < len(scenes) and s < fl.end - 1e-6 and s + float(durations[i]) > fl.start + 1e-6]
        if not over or not all(real_picture(p) for p in over):
            return False
    return True


def passes_gate(beats: list[dict[str, Any]], scenes: list[Path], durations: list[float],
                words: list[dict[str, Any]], title: str = "", work_dir: Path | None = None,
                held: Any = ()) -> dict[str, Any]:
    """The Reel photo coverage gate (scene_planner.reel_photo_coverage: distinct photos, none repeated, every hold
    within REEL_PHOTO_HOLD_MAX) on the withdrawal's plan as the render loop will judge it: after the graphics' and
    the holds' cut moves. {"ok", "problems"}; a landscape master has no such gate."""
    from . import config, scene_planner
    beats, durations, _moves = scene_planner.fit_graphic_beats(beats, scenes, durations, words)
    if config.VIDEO_HEIGHT <= config.VIDEO_WIDTH:
        return {"ok": True, "problems": []}
    _beats, durations, _moves = scene_planner.fit_holds(beats, scenes, durations, words)
    return scene_planner.reel_photo_coverage(scenes, durations,
                                             scene_planner.crop_repeats(beats, scenes, title, work_dir, held))


def _label(clip: str) -> tuple[str, str]:
    return LABELS.get(clip.removeprefix("graphic_"), ("Graphic", ""))


def replan_note(gone: Sequence[Flag]) -> str:
    """The re-plan's feedback: the withdrawn graphics are no longer offered."""
    names = ", ".join(sorted({_label(_key(fl.source))[0].lower() for fl in gone}))
    return f"The {names} graphic(s) flagged above are withdrawn: show a photo or footage there instead."


def withdrawn(run_dir: Path | str) -> list[dict[str, Any]]:
    """The run's withdrawn graphics (rows of WITHDRAWALS_FILE with the clip's digest); [] when there are none or the
    record is unreadable."""
    try:
        rows = json.loads((Path(run_dir) / WITHDRAWALS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return ([r for r in rows if isinstance(r, dict) and r.get("clip") and r.get("digest")]
            if isinstance(rows, list) else [])


def withdrawal_rows(gone: Sequence[Flag], scenes: Sequence[Path], durations: Sequence[float],
                    attempt: int) -> list[dict[str, Any]]:
    """The record's rows for the withdrawn graphics on the plan that replaced them:
    {clip, digest, beat, span, finding, severity, by, attempt, shown: "photo" | "footage"}."""
    starts = [sum(durations[:i]) for i in range(len(durations))]
    rows = []
    for fl in gone:
        over = next((Path(scenes[i]) for i, s in enumerate(starts) if i < len(scenes)
                     and s < fl.end - 1e-6 and s + float(durations[i]) > fl.start + 1e-6), None)
        rows.append({"clip": _key(fl.source), "digest": fl.digest, "beat": fl.beat,
                     "span": [round(fl.start, 2), round(fl.end, 2)], "finding": fl.finding.strip(),
                     "severity": fl.severity, "by": fl.by, "attempt": attempt,
                     "shown": "footage" if over is not None and over.stem.startswith("footage_") else "photo"})
    return rows


def write_withdrawals(run_dir: Path | str, rows: Sequence[dict[str, Any]]) -> None:
    """Records the rows in the run folder, kept with any earlier ones: the loop writes them just before the render,
    once the plan has passed the caption re-plan and the Reel's coverage gate (review R2)."""
    path = Path(run_dir) / WITHDRAWALS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(withdrawn(run_dir) + list(rows), indent=1, ensure_ascii=False), encoding="utf-8",
                    newline="\n")


def without_withdrawn(run_dir: Path | str, media: Sequence[Path]) -> list[Path]:
    """`media` without the graphics this run withdrew (a resume plans without them)."""
    return without(media, withdrawn(run_dir))


def _clip_of(path: Path) -> Path:
    """The drawn clip a graphics file belongs to: its poster (graphic_map.jpg), a record beside it
    (graphic_map.mp4.contrast.json) or a faster draw of it (retimed/graphic_map.x1.82.mp4): graphics/graphic_map.mp4."""
    folder = path.parent.parent if path.parent.name == "retimed" else path.parent
    return folder / f"{_key(path)}.mp4"


def shown(run_dir: Path | str, paths: Iterable[Path]) -> list[Path]:
    """`paths` (the run's graphics files: clips, posters, their records) without those of a drawing this run withdrew
    (its clip still has the withdrawn bytes): a withdrawn graphic is in no post and blocks no check. Unchanged, and
    nothing read, when the run withdrew none."""
    paths = [Path(p) for p in paths]
    digests = {r["digest"] for r in withdrawn(run_dir)}
    if not digests:
        return paths
    memo: dict[Path, str] = {}

    def gone(p: Path) -> bool:
        clip = _clip_of(p)
        if clip not in memo:
            memo[clip] = digest(clip)
        return memo[clip] in digests
    return [p for p in paths if not (is_own_graphic(p) and gone(p))]


@lru_cache(maxsize=64)
def _bytes_of(path: str, _size: int, _mtime: int) -> str:
    return digest(path)


def _in_graphics(path: Path | str) -> str:
    """Where a file lies under a run's graphics folder ("retimed/graphic_map.beat2.mp4"), a clip's poster and records as
    the clip; "" outside it. Read from the name alone: a composition record may name another machine's folder."""
    parts = [p for p in re.split(r"[\\/]", str(path)) if p]
    at = next((i for i in range(len(parts) - 2, -1, -1) if parts[i] == "graphics"), None)
    if at is None:
        return ""
    name = parts[-1]
    if name in (".", ".."):
        return ""
    clip = name[:name.index(".mp4") + 4] if ".mp4" in name else str(Path(name).with_suffix(".mp4"))
    return "/".join([*parts[at + 1:-1], clip])


def graphic_location(run_dir: Path, clip: str, composition: dict | None) -> str:
    """Locate the measured drawing. A carousel choice is only a plan, and may use a different poster."""
    from .carousel_lazy import STAGE
    from .config import VIDEO_FPS
    from .multi_format import CAROUSEL_DIAGRAM

    places: list[str] = []
    spans = (composition or {}).get("scene_frames")
    scenes = (composition or {}).get("scenes")
    known = {s.replace("\\", "/") for s in scenes if isinstance(s, str)} if isinstance(scenes, (list, dict)) else set()
    # _in_graphics deliberately maps sidecars to clips for the gate. A location needs the media itself.
    suffix = "/graphics/" + clip
    poster = suffix.removesuffix(".mp4") + ".jpg"
    for row in spans if isinstance(spans, list) else []:
        if not isinstance(row, list) or len(row) != 3:
            continue
        path, first, past = row
        media = path.replace("\\", "/") if isinstance(path, str) else ""
        if media not in known or not ("/" + media).endswith((suffix, poster)):
            continue
        if type(first) is int and type(past) is int and 0 <= first < past <= 2**31 - 1:
            places.append(f"video {first / VIDEO_FPS:.2f}–{past / VIDEO_FPS:.2f} s")
    for folder in (run_dir, run_dir / STAGE):
        try:
            plan = json.loads((folder / CAROUSEL_DIAGRAM).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(plan, dict) or not isinstance(plan.get("poster"), str):
            continue
        index = plan.get("index")
        if type(index) is int and 0 < index < 2**31 and ("/" + plan["poster"].replace("\\", "/")).endswith(poster):
            places.append(f"carousel plan, slide {index + 1}")
    return ", ".join(dict.fromkeys(places)) or "placement unverified"


def used_clips(run_dir: Path | str) -> set[str] | None:
    """The drawings of this run that go out (rc100), as _in_graphics names them: every clip its video shows (the
    composition record beside the master, bound to the master's bytes) and the one its carousel may show. None when no
    such record says it: every drawing then counts as used."""
    run_dir = Path(run_dir)
    out: set[str] = set()
    records = sorted(run_dir.glob("*.composition.json"))
    for record in records:
        try:
            made = json.loads(record.read_text(encoding="utf-8"))
            master = record.with_name(record.name.removesuffix(".composition.json") + ".mp4")
            st = master.stat()
            if not made["scenes"] or made["master_sha256"] != _bytes_of(str(master), st.st_size, st.st_mtime_ns):
                return None
            opening = (made.get("opening_card") or {}).get("asset")
            files = [*made["scenes"], *(made.get("design_cards") or {}), *([opening] if opening else [])]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None
        out |= {_in_graphics(f) for f in files}
    if not records:
        return None
    from .carousel_lazy import PLAN, STAGE
    from .multi_format import CAROUSEL_DIAGRAM, diagram_poster
    if any((run_dir / name).exists() for name in (PLAN, STAGE, "carousel", "carousel_fb")):
        found = diagram_poster(run_dir)          # the one drawing a deck may show, whether it is drawn yet or not
        if found:
            out.add(_in_graphics(found[1]))
        for folder in (run_dir, run_dir / STAGE):
            try:
                kept = json.loads((folder / CAROUSEL_DIAGRAM).read_text(encoding="utf-8")).get("poster")
            except (OSError, ValueError, AttributeError):
                continue
            if kept:
                out.add(_in_graphics(kept))
    return out - {""}


def going_out(run_dir: Path | str, paths: Iterable[Path]) -> list[Path]:
    """`shown`, and of the run's graphics only those that go out (used_clips): a check judges what a viewer can see. A
    drawing the plan did not use, or one drawn again for its beat, is in no post and blocks none."""
    kept = shown(run_dir, paths)
    used = used_clips(run_dir) if any(_in_graphics(p) for p in kept) else None
    return kept if used is None else [p for p in kept if not _in_graphics(p) or _in_graphics(p) in used]


def judged(run_dir: Path | str, pattern: str) -> list[Path]:
    """The files of the run's own graphics a check judges, by `pattern`: those that go out, the drawings made again for
    their beat (retimed/) among them; every drawing of the graphics folder where nothing says what goes out."""
    folder = Path(run_dir) / "graphics"
    drawn = sorted(folder.glob(pattern))
    if used_clips(run_dir) is None:
        return shown(run_dir, drawn)
    return going_out(run_dir, [*drawn, *sorted((folder / "retimed").glob(pattern))])


def _quoted(finding: str) -> str:
    """The finding as the card quotes it: cut at a word within FINDING_ROOM, and a closing full stop only when the
    finding has none of its own."""
    text = " ".join(str(finding or "").split())
    if len(text) > FINDING_ROOM:
        text = text[:FINDING_ROOM].rsplit(" ", 1)[0]
        if text.count("(") > text.count(")"):   # never an aside left open: cut before it
            text = text[:text.rindex("(")]
        text = text.rstrip(" ,;:") + "…"
    return f"“{text}”" + ("" if text.endswith((".", "!", "?", "…")) else ".")


def withdrawal_note(run_dir: Path | str) -> str:
    """The review card's lines for the run's withdrawn graphics whose drawing is still the one withdrawn (its clip in
    the run's graphics has the recorded bytes; one drawn again differently is back in the plan: review R3); "" when
    none."""
    lines = []
    for r in withdrawn(run_dir):
        if digest(Path(run_dir) / "graphics" / f"{r['clip']}.mp4") != r["digest"]:
            continue
        name, mark = _label(r["clip"])
        lines.append(f"{mark + ' ' if mark else ''}{name} withdrawn at beat {r.get('beat', '?')}: "
                     f"{r.get('by') or VIDEO_CHECK} found {_quoted(r.get('finding') or '')} "
                     f"The beat shows its {r.get('shown') or 'photo'} instead; "
                     f"a new version offers the {name.lower()} again.")
    return "\n".join(lines)


# r4 fixes C: a misread landmark on the scale graphic is drawn no more ------------------------------------------------
# Production 2026-12-19 (run_singing_colossi_of_memnon_1797694835): the video check found beat 3's scale graphic
# "labels the comparison figure as 'Mount Rushmore Head 60 FEET' while displaying a stylized Moai head". The landmark
# is chosen from the height alone, so the re-plan drew the same head, the repair stopped ("the next plan showed the
# same graphic") and the run stayed blocked. A finding on the scale graphic that names the landmark it draws now
# excludes that landmark for the run (reference_facts.EXCLUDED in the payload's scale_fact, which every reader of the
# fact's reference honours) and the graphic is drawn again with the next landmark that fits, or the person.
LANDMARK_WORDS = {"liberty": ("statue of liberty", "liberty"),
                  "pyramid": ("great pyramid", "pyramid"), "rushmore": ("mount rushmore", "rushmore", "washington"),
                  "person": ("person", "man", "human", "adult", "figure of a")}
# Review F4: a finding acts only where it says the drawing reads as something else or carries the wrong label, never
# on a cut-off, a placement or a narration mismatch ("The graphic compares the mine's depth to the Great Pyramid's
# height, but the narration discusses ...", Wieliczka beat 6, dev run 1792974672)
# Review G4: only cues that say what the drawing reads as; weak words ("stylized", "generic", "incorrect", "rather
# than", "does not show") are not cues, and a "labelled as" counts only when a landmark's name follows it (LABEL_CUE)
MISREAD_CUES = re.compile(
    r"\b(looks? (?:more )?like|resembl\w*|reads? as|read as|instead of|mislabel\w*"
    r"|(?:does not|doesn't|do not|not) (?:look|read|resemble|depict|recogni[sz]e)\w*|not recogni[sz]able"
    r"|(?:while|but) (?:display|show|depict|draw)\w*|unrecogni[sz]able|not the landmark|moai|mannequin|idol)\b")
LABEL_CUE = re.compile(r"\b(labell?ed as|labels? (?:\w+ ){0,3}as)\b")
CUE_REACH = 60          # characters either side of a cue that its landmark (or the comparison drawing) is named in
SCALE_WORDS = re.compile(r"\b(comparison|reference|landmark|scale)\s+(figure|drawing|object|landmark|silhouette|head"
                         r"|illustration|image)s?\b")


def _spelled(word: str, token: str) -> bool:
    """`token` is `word`, its plural or possessive, or a near miss of a word of 6 letters or more (one letter added,
    dropped or changed: "Rushmoore")."""
    for end in ("'s", "es", "s"):
        if token.endswith(end) and token[: -len(end)] == word:
            return True
    if token == word:
        return True
    if len(word) < 6 or abs(len(word) - len(token)) > 1:
        return False
    if len(word) == len(token):
        return sum(a != b for a, b in zip(word, token, strict=True)) <= 1
    short, long_ = sorted((word, token), key=len)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def names_landmark(text: str, names: Sequence[str]) -> bool:
    """Whether `text` names one of `names` (each a word or a phrase, matched in order as words: "big ben"), allowing
    hyphenated forms ("Rushmore-style"), plurals, possessives and near-miss spellings."""
    tokens = re.findall(r"[a-z]+(?:'s)?", str(text or "").lower().replace("-", " "))
    for name in names:
        parts = name.split()
        for i in range(len(tokens) - len(parts) + 1):
            if all(_spelled(w, t) for w, t in zip(parts, tokens[i:i + len(parts)], strict=True)):
                return True
    return False


def misread_finding(finding: str, severity: str, names: Sequence[str]) -> bool:
    """A major or critical finding that says the scale graphic's comparison drawing reads as something other than its
    label: a cue (MISREAD_CUES; LABEL_CUE only when that landmark's name follows it) with that landmark named
    (names_landmark) or the comparison drawing itself (SCALE_WORDS) within CUE_REACH of it, in the same sentence or
    clause (review G4: a cue in one clause and the landmark in another is not a misread)."""
    if str(severity or "").lower() not in ("major", "critical"):
        return False
    for clause in re.split(r"[.;!?:]\s|[.;!?]$", str(finding or "").lower()):
        for cue in MISREAD_CUES.finditer(clause):
            near = clause[max(0, cue.start() - CUE_REACH):cue.end() + CUE_REACH]
            if names_landmark(near, names) or SCALE_WORDS.search(near):
                return True
        if any(names_landmark(clause[cue.end():cue.end() + CUE_REACH], names) for cue in LABEL_CUE.finditer(clause)):
            return True
    return False


def misread_landmarks(found: Sequence[Flag], scale_fact: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The flagged spans on the scale graphic whose finding says its landmark reads as something else
    (misread_finding): [{"beat", "id", "label", "finding"}], one per landmark; [] when none does or the fact draws no
    landmark."""
    from .graphics import _landmark_kind
    from .reference_facts import selected_reference
    ref = selected_reference(scale_fact) if scale_fact else None
    if not ref:
        return []
    names = LANDMARK_WORDS.get(_landmark_kind(ref["label"]), ())
    for fl in found:
        if fl.graphic == "scale" and misread_finding(fl.finding, fl.severity, names):
            return [{"beat": fl.beat, "id": ref["id"], "label": ref["label"], "finding": fl.finding.strip()}]
    return []


def exclude_misread_landmarks(found: Sequence[Flag], payload: dict[str, Any],
                              redraw: Any) -> list[dict[str, Any]]:
    """exclude_landmarks for the landmarks the findings `found` say are misread (misread_landmarks)."""
    fact = payload.get("scale_fact")
    return exclude_landmarks(misread_landmarks(found, fact if isinstance(fact, dict) else None), payload, redraw)


def exclude_landmarks(misses: Sequence[dict[str, Any]], payload: dict[str, Any],
                      redraw: Any) -> list[dict[str, Any]]:
    """Excludes, for this run, the landmark a finding says the scale graphic misdraws or mislabels (misread_landmarks)
    and draws the graphic again in place (`redraw()`: the drawn files, make_all(only={"scale"})), so the repair's next
    plan shows a changed span. Kept as it was, and said why, when no other landmark fits the subject (the D-16 stop
    and D-16b withdrawal then go on as before) or the new drawing fails. Returns the payload's self-healing rows:
    {"beat", "id", "label", "excluded", "finding", "drawn": the new landmark, or "kept": why not}."""
    from .reference_facts import EXCLUDED, excluded, selected_reference
    rows: list[dict[str, Any]] = []
    fact = payload.get("scale_fact")
    if not isinstance(fact, dict):
        return rows
    for miss in misses:
        before = sorted(excluded(fact))
        fact[EXCLUDED] = sorted(set(before) | {miss["id"]})
        row = {"beat": miss["beat"], "id": miss["id"], "label": miss["label"], "excluded": miss["label"],
               "finding": miss["finding"]}
        now = selected_reference(fact)
        made = redraw() if now else []
        if now and made:
            row["drawn"] = now["label"]
        else:
            if before:
                fact[EXCLUDED] = before
            else:
                fact.pop(EXCLUDED, None)
            row["kept"] = ("no other landmark fits the subject" if not now
                           else f"the drawing against {now['label']} failed")
        rows.append(row)
    return rows


# Review F3: the exclusion outlives the run's script (a Re-render resumes from verified_script.json, written before
# it; a Regenerate keeps the previous run's script): kept in the run folder, as D-16b keeps its withdrawals, and put
# back on the payload's scale fact by graphics.make_all (Re-render) and by a kept script (Regenerate)
EXCLUSIONS_FILE = "scale_exclusions.json"


def _fact_key(fact: Any) -> list[Any]:
    return [fact.get("value"), fact.get("unit")] if isinstance(fact, dict) else []


def recorded_exclusions(run_dir: Path | str) -> list[dict[str, Any]]:
    """The run's recorded landmark exclusions (rows of EXCLUSIONS_FILE); [] when none or unreadable."""
    try:
        rows = json.loads((Path(run_dir) / EXCLUSIONS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [r for r in rows if isinstance(r, dict) and r.get("id")] if isinstance(rows, list) else []


def record_exclusions(run_dir: Path | str, payload: dict[str, Any], rows: Sequence[dict[str, Any]]) -> None:
    """Keeps `rows` (exclude_landmarks' rows, with the excluded reference's id) in the run folder, with the scale
    fact they apply to, after any earlier ones."""
    fact = payload.get("scale_fact")
    new = [{**r, "fact": _fact_key(fact)} for r in rows if r.get("id")]
    if not new:
        return
    path = Path(run_dir) / EXCLUSIONS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(recorded_exclusions(run_dir) + new, indent=1, ensure_ascii=False), encoding="utf-8",
                    newline="\n")


def restore_exclusions(payload: dict[str, Any], run_dir: Path | str | None) -> list[str]:
    """Puts the landmarks the run folder's record excluded (a drawn swap, for this scale fact) back on the payload's
    scale fact; returns the ids now excluded that were not before."""
    from .reference_facts import EXCLUDED, excluded
    fact = payload.get("scale_fact")
    if run_dir is None or not isinstance(fact, dict):
        return []
    ids = {str(r["id"]) for r in recorded_exclusions(run_dir) if r.get("drawn") and r.get("fact") == _fact_key(fact)}
    added = sorted(ids - excluded(fact))
    if added:
        fact[EXCLUDED] = sorted(excluded(fact) | ids)
    return added


def exclusion_note(run_dir: Path | str) -> str:
    """The review card's line for each comparison the run changed or kept after the video check found it misread, in
    plain words (review F8): the landmark, what took its place or why it stayed, and what the check said."""
    lines = []
    for r in recorded_exclusions(run_dir):
        was = re.sub(r"\s*\([^)]*\)", "", str(r.get("label") or "the comparison")).strip()
        why = _quoted(r.get("finding") or "")
        if r.get("drawn"):
            now = re.sub(r"\s*\([^)]*\)", "", str(r["drawn"])).strip()
            lines.append(f"📏 Scale comparison changed: {now} replaces {was}, which the video check found did not "
                         f"read as itself: {why}")
        else:
            lines.append(f"📏 Scale comparison kept: the video check found {was} did not read as itself ({why}), "
                         f"but {r.get('kept') or 'no other comparison fits'}.")
    return "\n".join(lines)
