"""Track the picture actually selected for each full spoken sentence and its bounded check."""

from pathlib import Path
from typing import Any

from . import beat_images, config, foreground, picture_coverage as pc
from .credits import sha256_file
from .picture_sentence import identify

Row = dict[str, Any]


def lines_for(run_dir: Path | None, beats: list[Row], plan: list[Row | None]) -> list[str]:
    """Use a standalone line only outside a recorded run. A failed placement is never a shorter question."""
    from .prevoice_lines import RECORD_FILE
    recorded = run_dir is not None and any((Path(run_dir) / name).exists() for name in (
        RECORD_FILE, "verified_script.json", "words.json"))
    return [str((v or {}).get("sentence") or ("" if recorded else b.get("text") or "")).strip()
            for b, v in zip(beats, plan, strict=True)]


def still_kind(path: Path) -> str:
    from .scene_planner import _shot_kind
    return _shot_kind(Path(path)) or ""


def _answer(crop: Row | None) -> Row | None:
    if not crop or crop.get("failed"):
        return None
    return {**crop, "line": crop.get("line") or crop["look"]["line"].lower().strip()}


def known(cache: Row, path: Path, line: str, subject: str, folder: Path | None,
          digest: str | None = None, context: str | None = None) -> Row | None:
    """A missing record or a different frame, topic, sentence, caption or crop is not an answer."""
    if not line or not path.is_file():
        return None
    if pc.is_detail_crop(path):
        if folder is None:
            return None
        return _answer(pc.crop_look(path, subject, cache, folder, known_only=True, line=line, context=context))
    if context is None:
        context = identify(folder, line)
    return beat_images.cached_fit(cache, path, digest or sha256_file(path), line, subject, context)


class Checks:
    """The original per-plan allowances shared by the opening, swaps and last changes of frame."""

    def __init__(self, report: Row, cache: Row, lines: list[str], subject: str, folder: Path | None,
                 max_calls: int, cancel=None, *, plan: list[Row | None] | None = None):
        self.report, self.cache, self.lines = report, cache, lines
        self.subject, self.folder = subject, folder
        self.max_calls, self.cancel = max_calls, cancel
        self.contexts = [(v or {}).get("identification") for v in plan] if plan is not None else [None] * len(lines)
        from .operator_photos import indices
        self.operator = indices(report)

    def cached(self, k: int, path: Path) -> Row | None:
        return known(self.cache, Path(path), self.lines[k], self.subject, self.folder, context=self.contexts[k])

    def look(self, k: int, path: Path, *, known_only: bool = False, count: bool = True) -> Row | None:
        if k in self.operator:
            return None
        line, report = self.lines[k], self.report
        if not line or not path.is_file() or not still_kind(path):
            return None
        hit = self.cached(k, path)
        if hit:
            if count:
                report["cached"] = report.get("cached", 0) + 1
            return hit
        if known_only or report.get("stopped"):
            return None
        if pc.is_detail_crop(path):
            from .scene_planner import _crop_looks_for
            ask = _crop_looks_for(k, self.subject, self.cache, self.folder, report, self.cancel, line=line,
                                  context=self.contexts[k])
            return _answer(ask(path))
        if report.get("judged", 0) >= self.max_calls:
            report["stopped"] = f"call budget ({self.max_calls}) reached"
            return None
        if self.cancel is not None:
            self.cancel()
        context = self.contexts[k]
        if context is None:
            context = identify(self.folder, line)
        answer = beat_images.line_fit(path, line, self.subject, self.cache, context=context)
        if answer is None:
            report["stopped"] = "the picture check could not run"
            return None
        report["judged"] = report.get("judged", 0) + 1
        return answer

    def finish(self, scenes: list[Path]) -> None:
        """Rebuild the proof from the final files, even for kept, swapped, pinned and held shots."""
        keys: list[str] = []
        fits: list[int] = []
        for k, path in enumerate(scenes):
            v = self.look(k, Path(path), count=False) if k < len(self.lines) else None
            keys.append(str((v or {}).get("key") or ""))
            if v and v["fits"]:
                fits.append(k + 1)
        self.report.update(match_keys=keys, fits=fits)


def final_check(folder: Path, beats: list[Row], scenes: list[Path], report: Row, subject: str, cancel=None) -> None:
    """Holds and last repairs may have moved a cut or chosen another frame. Use only the remaining allowance."""
    if not config.PICTURE_VISION_CHECK or not getattr(config, "PRE_RENDER_PICTURE_FIT", True):
        report.update(match_keys=[], fits=[], stopped="off")
        return
    plan = pc.beat_verdicts(folder, beats, subject)
    lines = [str((v or {}).get("sentence") or "") for v in plan]
    cache = beat_images.load_fit_cache()
    limit = int(getattr(config, "PICTURE_FIT_MAX_CALLS", 30))
    checks = Checks(report, cache, lines, subject, folder, limit, cancel, plan=plan)
    before = (report.get("judged", 0), report.get("crop_looks", 0))
    try:
        checks.finish(scenes)
    finally:
        if before != (report.get("judged", 0), report.get("crop_looks", 0)):
            beat_images.save_fit_cache(cache)


def record(folder: Path, beats: list[Row], scenes: list[Path], report: Row, subject: str, rows: list[Row]) -> None:
    """Reproduce each saved verdict from the current file and cache. This never asks for another look."""
    from .prevoice_lines import plan_visual
    plan = pc.beat_verdicts(folder, beats, subject)
    cache = beat_images.load_fit_cache()
    keys = report.get("match_keys") or []
    for k, (row, scene) in enumerate(zip(rows, scenes, strict=True)):
        kind = still_kind(scene)
        if not kind:
            continue
        current = plan[k] or {}
        line = str(current.get("sentence") or "")
        visual = plan_visual(str(current.get("kind") or ""), current.get("visual"))
        if row["tier"] == pc.OPERATOR:
            from .operator_photos import annotate
            row.update(match=pc.UNJUDGED)
            if kind == "photo":
                annotate(row, report, scene, line, visual)
            continue
        hit = known(cache, Path(scene), line, subject, folder, context=current.get("identification"))
        if not hit or k >= len(keys) or not keys[k] or keys[k] != hit.get("key"):
            hit = {}
        match = hit.get("line", pc.UNJUDGED)
        if hit and not foreground.clear(hit.get("foreground")):
            match = "obstructed"
        elif match == "fits" and not hit.get("fits"):
            match = "against"
        row.update(sentence=line, planned_visual=visual, image=kind, foreground=hit.get("foreground"),
                   sha256=sha256_file(Path(scene)) if hit else "", match_key=hit.get("key", ""),
                   match=match, topic=hit.get("topic", False), match_reason=hit.get("reason", ""))
        if kind == "detail":
            row["tier"] = pc.DETAIL_CROP
        elif match == "fits" and row["tier"] == pc.UNJUDGED:
            row.update(tier=pc.EXACT, cascade=False)
        elif match != "fits" and row["tier"] in (pc.EXACT, pc.UNJUDGED):
            row.update(tier=pc.STAND_IN if context(row) else pc.UNJUDGED, cascade=False)
    comparing = bool(view_key(rows))
    for row, scene in zip(rows, scenes, strict=True):
        if row.get("image") and (comparing or row["image"] == "detail"):
            row["projection"] = foreground.projection(Path(scene), row["image"] == "detail")


def context(row: Row) -> bool:
    return (row.get("match") == "neutral" and row.get("topic") is True
            and row.get("planned_visual") == pc.ABSTRACT and row.get("image") == "photo")


def view_key(rows: list[Row]) -> str:
    """Bind the final comparison to both pictures and the decisions that placed their windows."""
    from .checkpoints import fingerprint

    if not (any(r.get("image") == "photo" for r in rows) and any(r.get("image") == "detail" for r in rows)
            and any(isinstance(f := r.get("foreground"), dict) and f.get("pixels") for r in rows)):
        return ""
    fields = ("projection", "picture", "sha256", "sentence", "match_key", "foreground", "image")
    return fingerprint([[r.get(k) for k in fields] for r in rows])


def _check_views(folder: Path, beats: list[Row], scenes: list[Path], subject: str,
                 report: Row, record: Row, gate: Row) -> Row:
    """The crop comparison uses the very same files, sentence and move that will reach the composer."""
    from .scene_planner import crop_repeats

    rows = record["beats"]
    key = view_key(rows)
    if not key and "crop_repeats" not in gate:
        return gate
    lines = [{**beat, "text": row.get("sentence") or beat.get("text") or ""}
             for beat, row in zip(beats, rows, strict=True)]
    try:
        views = foreground.render_frames(folder, scenes, record) if key else scenes
        same = crop_repeats(lines, views, subject, folder, report.get("macro_drifts") or ())
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        return {**gate, "ok": False, "problems": [*gate.get("problems", []),
                "the final picture windows could not be compared"]}
    if same:
        reason = "a photo shown again in its own crop: " + ", ".join(
            f"beat {r['beat']} looks like beat {r['first']}" for r in same)
        return {**gate, "ok": False, "crop_repeats": same, "problems": [*gate.get("problems", []), reason]}
    if key:
        report["checked_views"] = key
    return gate


def check_plan(folder: Path, beats: list[Row], scenes: list[Path], report: Row, subject: str,
               gate: Row, cancel=None) -> Row:
    """Check the last revision of the plan before motion or a render. Preserve independent hold failures."""
    if not beats or len(beats) != len(scenes):
        return {**gate, "ok": False, "problems": [*gate.get("problems", []), "the shots and narration disagree"],
                "picture_lines": [], "missing_plan": True}
    report.pop("checked_views", None)
    final_check(folder, beats, scenes, report, subject, cancel)
    record = pc.assessed(folder, beats, scenes, report, subject)
    failed = pc.sentence_problems(record, before_windows=True)
    if not failed:
        return _check_views(folder, beats, scenes, subject, report, record, gate)
    rows = [record["beats"][i - 1] for i in failed]
    reasons = {"neutral": "shows only the topic", "against": "does not show the named detail or event",
               "obstructed": "a foreground obstruction cannot be removed safely"}
    problems = [*gate.get("problems", [])]
    for row in rows:
        reason = reasons.get(row["match"], "has no confirmed match to the full sentence")
        if "projection" in row and not row["projection"]:
            reason = "its source picture or crop coordinates could not be verified"
        problems.append(f"beat {row['beat']}, {row['picture']}: {reason}")
    return {**gate, "ok": False, "problems": problems, "picture_lines": rows}


def proof(record: Row) -> Row:
    """Save the same decision digest in the episode and in the master's composition record."""
    from .checkpoints import fingerprint
    return {"version": record["match_version"], "count": len(record["beats"]), "digest": fingerprint(record)}


def release(folder: Path, payload: Row, composition: Row | None) -> Row | None:
    """Keep earlier booked masters under their original rules. Recheck the evidence of newly composed Reels."""
    report = payload.get("beat_coverage")
    report = report if isinstance(report, dict) else {}
    bound = composition or {}
    key = "picture_sentences"
    if key not in report and key not in bound:
        return None
    row = {"name": "picture_sentences", "status": "fail",
           "detail": "The pictures do not have their full-sentence check for this cut. Re-render the episode."}
    saved = pc.load(folder)
    beats = saved.get("beats")
    if not (isinstance(beats, list) and beats and saved.get("match_version") == beat_images.FIT_VERSION
            and bound.get(key) == report.get(key) == proof(saved)):
        return row
    bad = pc.sentence_problems(saved)
    if bad:
        row["detail"] = "A picture does not match the full sentence at beat " + ", ".join(map(str, bad)) + "."
        return row
    from .operator_photos import reviewed
    if not reviewed(saved, payload, bound):
        row["detail"] = "A photo you chose still needs the on-screen check on this exact video."
        return row
    row.update(status="pass", detail="The final stills and details were checked against their complete sentences.")
    return row
