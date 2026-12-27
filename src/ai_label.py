"""
src/ai_label.py
===============
Whether a post carries the platforms' AI label, derived from the media it actually publishes (QF-65a).

The label was a setting (config.META_IS_AI_GENERATED, set for the synthetic narration) that no picture could change:
an AI illustration or an AI motion clip on screen did not force it, and the carousels sent none at all.
Now every post's flag is derived from the records of the files it shows, and the setting can only add to it:

  trace           one file: "ai" (an image_gen illustration, a motion clip, anything a record calls AI-generated),
                  "real" (a credited photo, footage whose record says it is real, our own graphic, or a copy derived
                  from one), "reconstruction" (footage whose record does not: not AI media, never called real), or
                  "unknown" (missing file, unreadable record, a clip or picture with no record of where it came from)
  assess_video    a Reel, Short or documentary: the master's scenes (its composition manifest), the picture check's
                  illustrated beats and the cover; on = the setting, or any AI or unknown media (fails closed)
  assess_photos   carousel slides or a photo card: the photos each still's record says it shows; facebook_hold
                  when they show AI media, or when a still has no record and its run's video is not wholly real
                  (QF-65b, fail closed); a scene whose file or record is gone is verified against the run's
                  provenance.json, bound by sha256 (QF-65d), its rights decided by ledger_rights and recorded
                  (rights_decisions, QF-65e)
  card_line       the review card's line: whether the label is on, and why
  on_screen       the on-screen label (rc87): trace's verdict on a composed scene; the composer draws AI-GENERATED
                  over "ai", and an "unknown" scene holds the release for review (untraced_scenes)

What each platform takes (cited in docs/reviews/quality-fixes-2026-11/QF-65a/README.md): Instagram's is_ai_generated
(Reels, photos, carousels), Facebook's facebook_is_ai_generated (Reels only), YouTube's containsSyntheticMedia;
Facebook photo posts have no AI-label field, so a Facebook photo post showing AI media is not sent
(MetaPublisher.publish_photos). Topic-agnostic: only file records are read.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Any

IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp")
VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv", ".webm", ".m4v")
MEDIA_SUFFIXES = IMAGE_SUFFIXES + VIDEO_SUFFIXES
SETTING_REASON = "synthetic narration (setting)"
ILLUSTRATION_PREFIXES = ("gap_gen_", "gen_")   # as video_composer and video_qa name image_gen files
REASONS_SHOWN = 3
# The on-screen labels, one style (video_composer's corner badge): what trace found -> the word drawn. A
# reconstruction in a clip is not AI-made, and its label does not say so (rc92).
LABELS = {"ai": "AI-GENERATED", "reconstruction": "RECONSTRUCTION"}


def _credited(photo: Path) -> bool:
    """Whether the photo's folder credits it (credits.json, a list or {"images": [...]}): a sourced photo's record."""
    from .credits import pool_images
    return any(e.get("file") == photo.name for e in pool_images(photo.parent / "credits.json"))


def trace(path: Any, credits_needed: bool = True, _seen: frozenset = frozenset()) -> tuple[str, str]:
    """("ai" | "real" | "reconstruction" | "unknown", why) for one published or composited file, through its lineage
    records
    (src/lineage.py) down to the sources. `credits_needed`: a picture without a lineage record must be a credited
    photo (False under our own graphic, whose inputs are declared in its own record)."""
    from .lineage import sidecar
    try:
        path = Path(str(path))
    except TypeError:
        return "unknown", "a media path that cannot be read"
    name = path.name
    if path.stem.startswith(ILLUSTRATION_PREFIXES):   # the image_gen tier's files (video_composer, video_qa)
        return "ai", f"AI illustration ({name})"
    if path in _seen:
        return "unknown", f"a cyclic media record ({name})"
    if not path.is_file():
        return "unknown", f"{name} is missing"
    record_path = sidecar(path)
    if record_path.is_file():
        try:
            rec = json.loads(record_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "unknown", f"the record of {name} cannot be read"
        if not isinstance(rec, dict):
            return "unknown", f"the record of {name} cannot be read"
        settings = rec.get("settings") if isinstance(rec.get("settings"), dict) else {}
        inputs = settings.get("inputs") if isinstance(settings.get("inputs"), dict) else {}
        if rec.get("operation") == "ai_motion" or settings.get("ai_generated") is True:
            provider = str(settings.get("provider") or "").strip()
            return "ai", f"AI motion clip ({name}{', ' + provider if provider else ''})"
        if inputs.get("origin") == "ai_illustration":
            return "ai", f"AI illustration ({name})"
        sources = rec.get("sources")
        if not isinstance(sources, list) or not sources:
            return "unknown", f"the record of {name} names no source"
        graphic = rec.get("operation") == "procedural_graphic"
        unknown = rebuilt = ""
        for source in sources:
            src = Path(str((source or {}).get("path") or "")) if isinstance(source, dict) else None
            if src is None or not str(src) or src.suffix.lower() not in MEDIA_SUFFIXES:
                continue   # a graphic's generator code, map data, a font: not a picture
            verdict, why = trace(src, credits_needed=credits_needed and not graphic, _seen=_seen | {path})
            if verdict == "ai":
                return verdict, why
            if verdict == "unknown" and not unknown:
                unknown = why
            if verdict == "reconstruction" and not rebuilt:
                rebuilt = why
        if unknown:
            return "unknown", unknown
        return ("reconstruction", rebuilt) if rebuilt else ("real", "")
    if path.stem.startswith("footage_") and path.with_suffix(".json").is_file():   # a clip or its still, by its own
        from .footage import REAL, clip_record, shows                              # record (src/footage.py)
        clip = clip_record(path)
        if not clip:
            return "unknown", f"the record of {name} cannot be read"
        if clip.get("ai_generated") is True:
            return "ai", f"AI-made clip ({name}, by its record)"
        if shows(clip) == REAL:
            return "real", ""
        return "reconstruction", f"a reconstruction ({name}): its record does not say it is real"
    if path.suffix.lower() in VIDEO_SUFFIXES:
        return "unknown", f"a clip with no record of where it came from ({name})"
    if credits_needed and path.suffix.lower() in IMAGE_SUFFIXES and not _credited(path):
        return "unknown", f"a picture with no credit or lineage record ({name})"
    return "real", ""


def is_ai_picture(path: Any) -> bool:
    """Whether a still is AI-made by its name or its records (trace's "ai"): an image_gen illustration (gap_gen_,
    gen_), a copy whose lineage reaches one, an AI motion clip or anything a record calls AI-generated. Such a still
    is never a carousel slide or a strong shot (QF-65c). A still that cannot be traced is not one
    here (the label's own fail-closed rule covers it); a trace that raises, or a lineage record on its chain that
    cannot be read (a corrupt copy record: review 1), counts as AI (fails closed)."""
    try:
        verdict, why = trace(path, credits_needed=False)
    except Exception:  # noqa: BLE001 - an unreadable record never lets a picture through as real
        return True
    return verdict == "ai" or (verdict == "unknown" and why.startswith("the record of ")
                               and why.endswith(" cannot be read"))


def disclosure(path: Any) -> str:
    """The word a still drawn from `path` carries (LABELS): a cover's or thumbnail's hero; "" for a real picture."""
    if is_ai_picture(path):
        return LABELS["ai"]
    return LABELS["reconstruction"] if on_screen(path)[0] == "reconstruction" else ""


def on_screen(path: Any) -> tuple[str, str]:
    """The on-screen AI label's verdict on one composed scene (rc87, operator ruling 2026-12-21: one label,
    AI-GENERATED, for every AI-made picture or clip): trace's, the rule the platforms' label applies to the same
    scene (assess_video), so the picture and the post never disagree. "ai" (an image_gen illustration, an AI motion
    clip, a copy of either, anything a record calls AI-generated): labelled while it is on screen. "real" (a credited
    photo, its upscale or parallax move, film its record calls real, our own graphic): not labelled.
    "reconstruction" (a clip whose record does not say it is real): labelled RECONSTRUCTION (rc92). "unknown": neither
    labelled
    nor passed: the composer records it (untraced_scenes, in the composition manifest) and the release gate holds the
    video for review (release check ai_label_on_screen). A trace that raises is "unknown"."""
    try:
        return trace(path)
    except Exception as exc:  # noqa: BLE001 - a record that cannot be followed is never passed as real
        return "unknown", f"the records of {Path(str(path)).name} cannot be followed ({type(exc).__name__})"


def untraced_scenes(paths: Iterable[Any]) -> list[dict[str, str]]:
    """Each composed scene whose on-screen label cannot be decided (on_screen "unknown"), once, in order:
    {"scene": its file name, "why": the reason}. [] when every scene traces to AI or real media."""
    out: dict[str, dict[str, str]] = {}
    for p in paths or []:
        verdict, why = on_screen(p)
        if verdict == "unknown":
            out.setdefault(str(p), {"scene": Path(str(p)).name, "why": why})
    return list(out.values())


def real_stills(paths: Iterable[Any]) -> tuple[list[Any], list[Any]]:
    """(the stills that show the real thing, the AI-made ones and the frames of a reconstruction left out), each in
    the order given: a slide has no label, so neither is ever one (disclosure)."""
    kept: list[Any] = []
    left: list[Any] = []
    for p in paths or []:
        (left if disclosure(p) else kept).append(p)
    return kept, left


def ai_source(path: Any, _seen: frozenset = frozenset()) -> Path | None:
    """The AI-made picture `path` is, or was made from through its lineage records (where trace's "ai" stops: an
    image_gen illustration, an AI motion clip, a record calling itself AI-generated), or None."""
    from .lineage import sidecar
    try:
        path = Path(str(path))
        if path.stem.startswith(ILLUSTRATION_PREFIXES):
            return path
        if path in _seen or not path.is_file():
            return None
        rec = json.loads(sidecar(path).read_text(encoding="utf-8"))
    except (TypeError, OSError, ValueError):
        return None
    if not isinstance(rec, dict):
        return None
    settings = rec.get("settings") if isinstance(rec.get("settings"), dict) else {}
    inputs = settings.get("inputs") if isinstance(settings.get("inputs"), dict) else {}
    if (rec.get("operation") == "ai_motion" or settings.get("ai_generated") is True
            or inputs.get("origin") == "ai_illustration"):
        return path
    for source in rec.get("sources") if isinstance(rec.get("sources"), list) else []:
        src = Path(str(source.get("path") or "")) if isinstance(source, dict) else None
        if src is not None and str(src) and src.suffix.lower() in MEDIA_SUFFIXES:
            found = ai_source(src, _seen | {path})
            if found is not None:
                return found
    return None


def distinct_ai_pictures(paths: Iterable[Any]) -> list[Path]:
    """Each AI-made picture among `paths` once, in order: a copy (a prepared hero, an upscaled still) and the
    illustration it was made from count as one, named by that illustration (ai_source); otherwise by its path."""
    out: dict[str, Path] = {}
    for p in paths or []:
        try:
            src = ai_source(p) or Path(str(p))
        except Exception:  # noqa: BLE001 - a path that cannot be followed is counted as itself
            src = Path(str(p))
        out.setdefault(os.path.normcase(os.path.abspath(str(src))), src)
    return list(out.values())


def no_real_photo_reason(left_out: list[Any], what: str) -> str:
    """The plain reason a carousel is not made: every picture it could use is AI-made (QF-65c). Each
    AI picture is counted and named once (distinct_ai_pictures: a hero that is also a scene still, or a copy of
    one, is the same picture)."""
    pictures = distinct_ai_pictures(left_out)
    if not pictures:
        return f"no photo to draw the {what} on"
    made = [p for p in pictures if disclosure(p) != LABELS["reconstruction"]]
    if not made:   # nothing AI-made to speak of
        return (f"no real photo to draw the {what} on: {len(pictures)} reconstruction frame(s) left out "
                f"({', '.join(p.name for p in pictures[:2])}); a reconstruction is never a carousel slide")
    pictures = made
    names = ", ".join(p.name for p in pictures[:2]) + (f" and {len(pictures) - 2} more"
                                                       if len(pictures) > 2 else "")
    return (f"no real photo to draw the {what} on: {len(pictures)} AI-made picture(s) left out ({names}); "
            "an AI picture is never a carousel slide")


def _result(ai: list[str], unknown: list[str], setting: bool) -> dict[str, Any]:
    ai, unknown = list(dict.fromkeys(ai)), list(dict.fromkeys(unknown))
    reasons = ai + ([SETTING_REASON] if setting else []) + unknown   # the decisive reasons first
    return {"on": bool(setting or ai or unknown), "ai_media": bool(ai), "unknown": bool(unknown),
            "setting": bool(setting), "reasons": reasons, "ai_reasons": ai, "unknown_reasons": unknown}


def _collect(verdicts: Iterable[tuple[str, str]], ai: list[str], unknown: list[str]) -> None:
    for verdict, why in verdicts:
        if verdict == "ai":
            ai.append(why)
        elif verdict == "unknown":
            unknown.append(why)


def still_sources(still: Any) -> list[Path] | None:
    """The pictures a drawn still shows, from its record (still_layout.json beside it): a carousel
    slide's photo (and a comparison's second one), a cover's hero. None when the still has no record."""
    from . import still_layout
    try:
        entry = still_layout.load(Path(str(still)))
    except (OSError, TypeError, ValueError):
        entry = None
    recipe = (entry or {}).get("recipe") if isinstance(entry, dict) else None
    if not isinstance(recipe, dict):
        return None
    found = [recipe.get(k) for k in ("photo", "hero")]
    if recipe.get("archetype") == "comparison":
        found.append(recipe.get("photo_next"))
    paths = [Path(str(p)) for p in found if p]
    return paths if paths or recipe.get("archetype") == "diagram" else None


def _still_verdicts(still: Any, what: str) -> list[tuple[str, str]]:
    sources = still_sources(still)
    if sources is None:
        name = Path(str(still)).name if still else what
        return [("unknown", f"the {what}'s record is missing ({name})")]
    return [trace(p) for p in sources]


def assess_video(master: Any, payload: dict[str, Any] | None, cover: Any = None,
                 setting: bool | None = None) -> dict[str, Any]:
    """The AI label of a Reel, its Short or a documentary: {"on", "ai_media", "unknown", "setting", "reasons"}.
    On when the setting is, when the picture check illustrated a beat, when any scene of the master (its
    composition manifest) or the cover traces to AI media, and when any of them cannot be traced (fails closed)."""
    from . import config
    setting = bool(config.META_IS_AI_GENERATED if setting is None else setting)
    ai: list[str] = []
    unknown: list[str] = []
    fit = (payload or {}).get("picture_fit") if isinstance(payload, dict) else None
    for g in (fit.get("generated") if isinstance(fit, dict) else None) or []:
        ai.append(f"AI illustration (beat {g.get('beat', '?')})" if isinstance(g, dict) else "AI illustration")
    scenes: Any = None
    if master:
        manifest = Path(str(master)).with_suffix(".composition.json")
        try:
            scenes = json.loads(manifest.read_text(encoding="utf-8")).get("scenes")
        except (OSError, ValueError, AttributeError):
            scenes = None
    if not isinstance(scenes, (dict, list)) or not scenes:
        unknown.append("no readable media record for the video")
    else:
        _collect((trace(p) for p in scenes), ai, unknown)
    if cover:
        _collect(_still_verdicts(cover, "cover"), ai, unknown)
    return _result(ai, unknown, setting)


def assess_photos(photos: Iterable[Any]) -> dict[str, Any]:
    """The AI label of a carousel or a photo card: on when any still shows AI media or cannot be traced. The
    narration setting does not apply (a photo post has no narration)."""
    ai: list[str] = []
    unknown: list[str] = []
    photos = list(photos or [])
    for still in photos:
        _collect(_still_verdicts(still, "slide"), ai, unknown)
    decisions: list[dict[str, str]] = []
    held = _record_less_hold([s for s in photos if s and still_sources(s) is None], decisions)
    return {**_result(ai, unknown, False), "facebook_hold": bool(ai or held),
            "facebook_reasons": list(dict.fromkeys(ai)) + held,
            **({"rights_decisions": decisions} if decisions else {})}


def _record_less_hold(stills: list[Any], decisions: list[dict[str, str]] | None = None) -> list[str]:
    """Why stills with no record (a run made before still records) are kept off Facebook, which has no AI label for
    photo posts (QF-65b; operator decision 2026-11-12: fail closed). Such a still is judged by its run's video (the
    run folder holding its carousel/ folder): the master's scenes, from its composition manifest, and
    the picture check's illustrated beats. It goes to Facebook only when every one of them traces to real media;
    AI media, media that cannot be traced, or no readable video record keep it off. A scene whose own file or
    record is gone (an older run's parallax/ clips) is verified against the run's provenance.json instead
    (_ledger_scene, QF-65d), never by a lookup elsewhere; each rights decision that verification makes
    (ledger_rights, QF-65e) is added to `decisions`. [] when none is held."""
    from .carousel_lazy import run_folder
    reasons: list[str] = []
    by_run: dict[Path, str] = {}
    for still in stills:
        by_run.setdefault(run_folder(str(still)), Path(str(still)).name)
    for run, name in by_run.items():
        try:
            payload = json.loads((run / "script_metadata.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = None
        manifests = sorted(run.glob("*.composition.json")) if run.is_dir() else []
        if not manifests:
            reasons.append(f"a still with no record ({name}) and no video record to judge it by"
                           + _ledger_ai_note(run))
            continue
        for manifest in manifests:
            master = manifest.with_name(manifest.name[:-len(".composition.json")] + ".mp4")
            label = assess_video(master, payload if isinstance(payload, dict) else None, setting=False)
            if label["unknown"] and not label["ai_media"]:
                label = _ledger_video(run, manifest, label)
                if decisions is not None:
                    decisions += label.get("rights_decisions") or []
            if label["ai_media"] or label["unknown"]:
                reasons.append(f"a still with no record ({name}) from a video "
                               + ("showing AI media" if label["ai_media"] else "not wholly traceable")
                               + f": {label['reasons'][0]}")
                break
    return reasons


LEDGER_NOTE = "provenance.json"
PHOTO_CLIP = ("parallax", "scene_")     # src/parallax.py: a camera move over one still, never a generated picture
OWN_GRAPHIC = ("graphics", "graphic_")  # src/graphics.py: our own drawing (a map, a timeline, a number card)
MOTION_DIR, MOTION_PREFIX = "motion", "motion_"   # src/motion.py: AI motion clips and their anchor frames
ANCHOR_SUFFIX = "_anchor"   # src/motion.py: the frame a clip is made from is <name>_anchor.png (QF-65e item 2)
RIGHTS_VERIFIED, RIGHTS_UNVERIFIED = "verified", "unverified"   # credits.py's rights_status, as the ledger records it


def _parts(path: Any) -> list[str]:
    """A recorded path's parts, whichever machine's separators it was written with."""
    return [p for p in str(path or "").replace(chr(92), "/").split("/") if p]


def _key(path: Any) -> str:
    return "/".join(_parts(path)).lower()


def _motion(path: Any) -> bool:
    """Whether a recorded path is AI motion media by where src/motion.py writes it: a clip in motion/ named
    motion_NN, or a frame a clip is made from (<name>_anchor, wherever it lies: QF-65e item 2, so a clip whose path
    no longer says motion/ is still known by what it was made from)."""
    parts = [p.lower() for p in _parts(path)]
    return bool(parts) and (parts[-1].startswith(MOTION_PREFIX) or parts[-2:-1] == [MOTION_DIR]
                            or Path(parts[-1]).stem.endswith(ANCHOR_SUFFIX))


def ledger_rights(entry: dict[str, Any], name: str, pictured: bool = True) -> dict[str, str]:
    """Whether the run's ledger clears the rights of one clip it verifies (QF-65e; lander ruling on "unverified"). The
    one place the ledger's rights_status is decided for posting: _ledger_scene calls it, and its decision is
    recorded with the reason ({"file", "decision", "rights_status", "license", "source_url", "reason"}).

    - "verified": the ledger's rights_status is "verified" (credits.py found the licence's evidence at render time)
      and, for a clip made from a photo, its licence record is complete as below.
    - "passed_with_licence_record": rights_status "unverified" (the rights were not confirmed at render time), but
      the run's licence record for that source (the ledger entry, written from the photo's credit at render time)
      carries a licence on the posting gate's accepted list (credits.license_allowed, share-alike included) and the
      photo's source URL, from a source that is not excluded (source_policy.blocked_source), with the author and
      the title when the licence asks for credit.
    - "held": anything else, which fails closed. That is a missing or unknown rights_status, or a licence record
      that is missing, not accepted, excluded, without its source URL, or without the credit its licence asks for.
      The clip then stays untraceable: kept off Facebook, Instagram flagged.
    `pictured`: whether the clip was made from a photo (our own graphic with no picture has no photo licence: it
    passes only on its own "verified")."""
    from .credits import _credit_url, license_allowed, needs_attribution
    from .source_policy import blocked_source
    entry = entry if isinstance(entry, dict) else {}
    status = entry.get("rights_status")
    licence = str(entry.get("license") or "").strip()
    source = str(entry.get("source_url") or "").strip()
    out = {"file": name, "rights_status": str(status) if status is not None else "", "license": licence,
           "source_url": source}

    def held(why: str) -> dict[str, str]:
        return {**out, "decision": "held", "reason": f"the rights of {name} are not verified: {why}"}
    if status not in (RIGHTS_VERIFIED, RIGHTS_UNVERIFIED):
        return held("its record has no rights status" if status is None else f"its rights status is {status!r}")
    if not pictured:
        return ({**out, "decision": "verified", "reason": f"{name}: rights verified at render time (our own graphic)"}
                if status == RIGHTS_VERIFIED else held("rights unverified, and it has no photo licence to pass on"))
    own_work = source.lower().startswith("own work")   # the operator's own photo records its source so, never a flag
    artist = str(entry.get("artist") or "").strip()
    excluded = blocked_source(entry)
    lacking = ("no licence" if not licence
               else f"its licence ({licence}) is not on the accepted list" if not license_allowed(
                   licence, allow_share_alike=True)
               else f"its source is excluded ({excluded})" if excluded
               else "no source URL" if not (own_work or _credit_url(source) == source)
               else "no author or title, which its licence asks to credit" if needs_attribution(entry) and not (
                   entry.get("title") and artist and artist.lower() != "unknown")
               else "")
    if lacking:
        return held(f"rights {status}, and the licence record of its photo has {lacking}")
    if status == RIGHTS_VERIFIED:
        return {**out, "decision": "verified", "reason": f"{name}: rights verified at render time ({licence})"}
    return {**out, "decision": "passed_with_licence_record",
            "reason": f"{name}: rights unverified at render time; passed on its licence record ({licence}, {source})"}


def scene_verdicts(run: Path, manifest: Path
                   ) -> tuple[list[tuple[str, str, str, bool]], list[dict[str, str]]] | None:
    """Each scene the composition manifest lists, in its order, as (scene, verdict, why, rights_held), and the rights
    decisions made on the way; None when the manifest lists no checksummed scenes (a list records no checksum: nothing
    binds it to the ledger). `rights_held`: "unknown" only because the ledger, having shown the scene made from a
    real photo and nothing AI, holds its rights (ledger_rights): not AI-made, so no matter for the on-screen label.
    The verdict is on_screen's; a scene it cannot decide (its file or record gone: an older run's freed clips) is
    verified against the run's provenance ledger (QF-65d, _ledger_scene). The ledger records each composited file
    with its sha256, the pictures it was made from with theirs, and the photo's licence record; the composition
    manifest's own checksum, recorded there, binds the scenes' checksums to it. A scene the ledger verifies is real;
    one it shows to be AI is AI; any other stays untraceable, with the reason the ledger gives."""
    try:
        scenes = json.loads(manifest.read_text(encoding="utf-8")).get("scenes")
    except (OSError, ValueError, AttributeError):
        scenes = None
    if not isinstance(scenes, dict) or not scenes:
        return None
    ledger: dict[str, Any] | None = None
    rows: list[tuple[str, str, str, bool]] = []
    for scene, recorded in scenes.items():
        verdict, why = on_screen(scene)
        rights_held = False
        if verdict == "unknown":
            ledger = ledger or _ledger(run, manifest)
            decided = len(ledger["decisions"])
            found, because = _ledger_scene(run, scene, str(recorded or ""), ledger)
            rights_held = found == "unknown" and any(d.get("decision") == "held"
                                                     for d in ledger["decisions"][decided:])
            if found == "ai":
                verdict, why = found, because
            elif found == "unknown":
                why = f"{why}, and {LEDGER_NOTE} cannot verify it: {because}"
            else:
                verdict, why = found, ""
        rows.append((str(scene), verdict, why, rights_held))
    return rows, list(ledger["decisions"]) if ledger else []


def _ledger_video(run: Path, manifest: Path, label: dict[str, Any]) -> dict[str, Any]:
    """`label` (assess_video's, with media that cannot be traced and no AI media) after its untraced scenes are
    verified against the run's provenance ledger (scene_verdicts)."""
    found = scene_verdicts(run, manifest)
    if found is None:
        return label
    rows, decisions = found
    ai: list[str] = []
    unknown: list[str] = []
    _collect(((verdict, why) for _, verdict, why, _held in rows), ai, unknown)
    return {**_result(ai, unknown, False), "rights_decisions": decisions}


def _ledger_ai_note(run: Path) -> str:
    """For a run with no video record: the AI media its provenance.json lists, said to the operator (the hold does
    not depend on it; with no manifest nothing binds the ledger to the video). "" when it lists none or is gone."""
    try:
        assets = json.loads((run / LEDGER_NOTE).read_text(encoding="utf-8")).get("assets")
    except (OSError, ValueError, AttributeError):
        return ""
    named = []
    for asset in assets if isinstance(assets, list) else []:
        parts = [p.lower() for p in _parts(asset.get("path") if isinstance(asset, dict) else "")]
        if parts and _motion(asset["path"]):
            named.append(f"AI motion clip ({_parts(asset['path'])[-1]})")
        elif parts and (Path(parts[-1]).stem.startswith(ILLUSTRATION_PREFIXES)
                        or asset.get("origin") == "archaeological_reconstruction" or asset.get("illustration")):
            named.append(f"AI illustration ({_parts(asset['path'])[-1]})")
    return f"; its {LEDGER_NOTE} lists {', '.join(dict.fromkeys(named))}" if named else ""


def _ledger(run: Path, manifest: Path) -> dict[str, Any]:
    """The run's provenance ledger for this video: {"data", "root" (the app tree's path parts as the ledger
    recorded them), "problem" ("" or why it cannot verify the video: missing, unreadable, or recorded for other bytes
    of the composition manifest or the master), "hashes" (a cache)}."""
    from .credits import sha256_file
    out: dict[str, Any] = {"data": {}, "root": None, "problem": "", "hashes": {}, "decisions": []}
    try:
        data = json.loads((run / LEDGER_NOTE).read_text(encoding="utf-8"))
    except OSError:
        return {**out, "problem": "the run has none"}
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return {**out, "problem": "it cannot be read"}
    recorded = data.get("composition_manifest") if isinstance(data.get("composition_manifest"), dict) else {}
    if not recorded.get("sha256"):
        return {**out, "problem": "it records no checksum for the video's manifest"}
    if recorded["sha256"] != sha256_file(manifest):
        return {**out, "problem": f"the video's manifest ({manifest.name}) is not the one it recorded (checksum mismatch)"}
    try:
        master_sum = json.loads(manifest.read_text(encoding="utf-8")).get("master_sha256")
    except (OSError, ValueError, AttributeError):
        master_sum = None
    master = data.get("master_video") if isinstance(data.get("master_video"), dict) else {}
    if master_sum and master.get("sha256") and master_sum != master["sha256"]:
        return {**out, "problem": "it records another master video (checksum mismatch)"}
    parts = _parts(recorded.get("path"))
    names = [p.lower() for p in parts]
    root = next((parts[:i] for i in range(len(names) - 1) if names[i:i + 2] == ["output", run.name.lower()]), None)
    return {**out, "data": data, "root": root}


def _here(run: Path, ledger: dict[str, Any], recorded: Any) -> Path | None:
    """The file a ledger path names, on this machine: as recorded, else at the same place under this app tree (a
    ledger written on another machine, or before the folder moved, records that tree's root). None when neither is
    a file. Only a checksum then decides that it is the recorded file."""
    path = Path(str(recorded))
    if path.is_file():
        return path
    root, parts = ledger.get("root"), _parts(recorded)
    if not root or [p.lower() for p in parts[:len(root)]] != [p.lower() for p in root] or len(parts) <= len(root):
        return None
    local = run.parent.parent.joinpath(*parts[len(root):])
    return local if local.is_file() else None


RETIMED = "retimed"   # src/graphics.py: a graphic drawn again faster is written to graphics/retimed/graphic_*


def _retimed_graphic(run: Path, scene: Any, entry: dict[str, Any], ledger: dict[str, Any]) -> bool:
    """Whether a scene at graphics/retimed/graphic_* is our own graphic drawn again faster, by its derivation record
    (RC provenance round 2, N2), never by its name: the ledger's entry records it as a "retimed_draw" of one of this
    run's graphics/graphic_* clips, and binds both that original and the derivation record by sha256 among its
    sources; the record, when it is still here, has those bytes and names that original with that checksum."""
    from .credits import sha256_file
    parts = [p.lower() for p in _parts(scene)]
    if not (len(parts) > 3 and parts[-4] == run.name.lower() and parts[-3:-1] == [OWN_GRAPHIC[0], RETIMED]
            and parts[-1].startswith(OWN_GRAPHIC[1])):
        return False
    origin = entry.get("derived_from")
    if not isinstance(origin, dict) or origin.get("operation") != "retimed_draw" or not origin.get("sha256"):
        return False
    original = [p.lower() for p in _parts(origin.get("path"))]
    if not (len(original) > 2 and original[-3] == run.name.lower() and original[-2] == OWN_GRAPHIC[0]
            and original[-1].startswith(OWN_GRAPHIC[1])):
        return False
    sums = {_key(d.get("path")): str(d.get("sha256") or "")
            for d in ledger["data"].get("derived_sources") or [] if isinstance(d, dict)}
    record_key = _key(str(scene) + ".derivation.json")
    if sums.get(_key(origin["path"])) != origin["sha256"] or not sums.get(record_key):
        return False
    record = _here(run, ledger, str(scene) + ".derivation.json")
    if record is None:
        return True   # gone with its clip: the ledger's binding stands
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (sha256_file(record) == sums[record_key] and isinstance(data, dict)
            and (data.get("original") or {}).get("sha256") == origin["sha256"]
            and _key(Path(str((data.get("original") or {}).get("path") or "")).name) == _key(original[-1]))


def _ledger_scene(run: Path, scene: Any, recorded: str, ledger: dict[str, Any]) -> tuple[str, str]:
    """("ai" | "real" | "unknown", why) for one scene of the video whose file or record is gone, from the ledger
    (QF-65d). AI when the scene is an AI motion clip (src/motion.py writes them to motion/ as motion_NN, made from a
    <name>_anchor frame: _motion) or the ledger records an AI illustration in it. Real only when every link is bound by sha256 and nothing in it is AI:
    - the ledger's entry for the scene has the checksum the manifest records (and the file, if still here, has it);
    - the scene is one of this run's parallax clips (a camera move over one still) or our own graphics;
    - every picture it was made from has a recorded checksum, none is an AI illustration, each one still here has
      the recorded bytes and is not AI by its own record, and at least one is here to check (the anchor);
    - its rights clear (ledger_rights, QF-65e: its rights_status, or for "unverified" its licence record), a
      decision added to ledger["decisions"] with its reason."""
    from .credits import sha256_file
    hashes = ledger["hashes"]

    def digest(path: Path) -> str:
        if str(path) not in hashes:
            hashes[str(path)] = sha256_file(path)
        return hashes[str(path)]

    parts = [p.lower() for p in _parts(scene)]
    name = _parts(scene)[-1] if parts else str(scene)
    if _motion(scene):   # AI whatever else is recorded: its own record, which says so, is the file that is gone
        # Its path in the video's manifest says so; the ledger is named only when it holds the clip (QF-65e item 1,
        # folded into UI-01h: a run with no provenance.json was told the clip was "in provenance.json")
        if ledger["problem"]:
            return "ai", f"AI motion clip ({name}, by the video's manifest; {LEDGER_NOTE}: {ledger['problem']})"
        if not any(isinstance(a, dict) and _key(a.get("path")) == _key(scene) for a in ledger["data"].get("assets") or []):
            return "ai", f"AI motion clip ({name}, by the video's manifest; {LEDGER_NOTE} has no record of it)"
        return "ai", f"AI motion clip ({name}, in {LEDGER_NOTE})"
    if ledger["problem"]:
        return "unknown", ledger["problem"]
    if not recorded:
        return "unknown", f"the manifest records no checksum for {name}"
    entry = next((a for a in ledger["data"].get("assets") or []
                  if isinstance(a, dict) and _key(a.get("path")) == _key(scene)), None)
    if entry is None:
        return "unknown", f"no record of {name}"
    sources = [str(s) for s in entry.get("source_paths") or [] if _parts(s)]
    pictures = [s for s in sources if Path(_parts(s)[-1]).suffix.lower() in IMAGE_SUFFIXES]
    if any(_motion(s) for s in sources):
        return "ai", f"AI motion clip ({name}, made from {_parts(next(s for s in sources if _motion(s)))[-1]})"
    drawn = [s for s in pictures if Path(_parts(s)[-1]).stem.startswith(ILLUSTRATION_PREFIXES)]
    if drawn or entry.get("origin") == "archaeological_reconstruction" or entry.get("illustration") \
            or Path(name).stem.startswith(ILLUSTRATION_PREFIXES):
        return "ai", f"AI illustration ({_parts(drawn[0])[-1] if drawn else name}, in {LEDGER_NOTE})"
    if str(entry.get("sha256") or "") != recorded:
        return "unknown", f"it records other bytes for {name} (checksum mismatch)"
    present = _here(run, ledger, scene)
    if present is not None and digest(present) != recorded:
        return "unknown", f"{name} here is not the recorded file (checksum mismatch)"
    in_run = len(parts) > 2 and parts[-3] == run.name.lower()
    photo_clip = in_run and parts[-2] == PHOTO_CLIP[0] and parts[-1].startswith(PHOTO_CLIP[1])
    graphic = in_run and parts[-2] == OWN_GRAPHIC[0] and parts[-1].startswith(OWN_GRAPHIC[1])
    graphic = graphic or _retimed_graphic(run, scene, entry, ledger)
    if not (photo_clip or graphic):
        return "unknown", f"it does not show what made {name}"
    if photo_clip and not pictures:
        return "unknown", f"it records no photo for {name}"
    sums = {_key(d.get("path")): str(d.get("sha256") or "")
            for d in ledger["data"].get("derived_sources") or [] if isinstance(d, dict)}
    anchored = False
    for source in pictures:
        source_name = _parts(source)[-1]
        recorded_sum = sums.get(_key(source)) or ""
        if not recorded_sum:
            return "unknown", f"it records no checksum for {source_name}"
        local = _here(run, ledger, source)
        if local is None:
            continue   # an intermediate copy (cache/) that is gone; its checksum stays recorded
        if digest(local) != recorded_sum:
            return "unknown", f"{source_name} here is not the recorded photo (checksum mismatch)"
        try:
            own = trace(local, credits_needed=False)[0]
        except Exception:  # noqa: BLE001 - a record that cannot be followed is never passed (rc87 FU-2)
            return "unknown", f"the records of {source_name} cannot be followed"
        if own == "ai":
            return "ai", f"AI media ({source_name}, by its own record)"
        anchored = True
    if pictures and not anchored:
        return "unknown", f"none of the pictures {name} was made from is here to check"
    decision = ledger_rights(entry, name, pictured=bool(pictures))
    ledger["decisions"].append(decision)
    return ("unknown", decision["reason"]) if decision["decision"] == "held" else ("real", "")


def _why(label: dict[str, Any]) -> str:
    """The reasons in a few words for the card: the AI items by name (at most REASONS_SHOWN),
    then the setting, then the untraceable ones counted with the first named. The record keeps every reason."""
    ai = list(label.get("ai_reasons") or [])
    unknown = list(label.get("unknown_reasons") or [])
    if not ai and not unknown and not label.get("setting"):   # an older record: its reasons as they are
        ai = list(label.get("reasons") or [])
    parts = ai[:REASONS_SHOWN] + ([f"and {len(ai) - REASONS_SHOWN} more AI item(s)"] if len(ai) > REASONS_SHOWN else [])
    if label.get("setting"):   # the decisive reasons first: AI media, then the setting, then what cannot be traced
        parts.append(SETTING_REASON)
    if unknown:
        parts.append(f"{len(unknown)} items not traceable ({unknown[0]})" if len(unknown) > 1 else unknown[0])
    return "; ".join(parts)


BRIEF_REASON_MAX = 60


def card_line(label: dict[str, Any] | None, documentary: bool = False,
              photos: dict[str, Any] | None = None, brief: bool = False) -> str:
    """The review card's AI-transparency text (plain; the card escapes it), or "" without an assessment. `brief`: the
    form a full card has room for (whether the label is on, and its first reason); the reply under the card then
    carries the whole line (telegram_bot._with_publish_lines). `photos`: the drawn carousel's assessment (one drawn at
    its slot, QF-81, is labelled from its slides there)."""
    if not isinstance(label, dict):
        return ""
    if brief:
        if not label.get("on"):
            text = "no AI label (no AI media; setting off)"
        else:
            # The decisive reason first: AI media, then the setting, then what cannot be traced (review of
            # QF-65a round 1: 28 of 35 real cards named a missing cover record although the setting decided)
            first = (list(label.get("ai_reasons") or []) + ([SETTING_REASON] if label.get("setting") else [])
                     + list(label.get("unknown_reasons") or []) + list(label.get("reasons") or []))[:1]
            reason = first[0] if first else "AI media"
            if len(reason) > BRIEF_REASON_MAX:
                reason = reason[:BRIEF_REASON_MAX - 1].rstrip() + "…"
            more = len(label.get("reasons") or []) > 1
            text = f"AI label on: {reason}" + ("; more in the reply" if more else "")
        if isinstance(photos, dict) and (photos.get("ai_media") or photos.get("facebook_hold")):
            text += "; carousel kept off Facebook"
        return text
    where = "YouTube" if documentary else "Instagram, Facebook, YouTube"
    if label.get("on"):
        text = f"AI label on ({where}): {_why(label)}"
    else:
        text = "no AI label: no AI picture or clip in this video, and the AI-content setting is off"
    if isinstance(photos, dict) and photos.get("ai_media"):
        text += (". Carousel: AI label on Instagram; not posted to Facebook, which has no AI label for "
                 f"photos ({_why(dict(photos, unknown_reasons=[]))})")
    elif isinstance(photos, dict) and photos.get("facebook_hold"):   # stills with no record (QF-65b)
        text += (". Carousel: AI label on Instagram; not posted to Facebook, which has no AI label for "
                 f"photos ({(photos.get('facebook_reasons') or ['a still that cannot be traced'])[0]})")
    elif isinstance(photos, dict) and photos.get("on"):
        text += ". Carousel: AI label on Instagram (a still cannot be traced)"
    return text
