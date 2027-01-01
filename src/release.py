"""Measured, evidence-backed release checks shared by production and publishing."""

import json
import math
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import hold_advice, story_retired
from .credits import (SHARE_ALIKE_NOTICE, SHARE_ALIKE_NOTICES, asset_attribution, cover_rights_problem,
                      credit_line_problems,
                      credit_present, credit_reach_problems,
                      is_share_alike, required_credits, sha256_file)
from .fact_evidence import fact_review_problem, fact_review_shown, human_review_shown, human_review_text
from .delivery_profiles import get_delivery_profile
from .video_qa import is_intermediate, measure_program_loudness, provenance_problems, verify_provenance_integrity


def write_release_report(run, dry_run=False):
    payload = run.get("script_payload") or {}
    master = Path(run["master_video_path"])
    profile = get_delivery_profile(payload.get("delivery_profile") or
                                   ("deep_dive" if run.get("content_format") == "deep_dive" else "reel"))
    checks = []

    def add(name, passed, detail, review=False):
        checks.append({"name": name, "status": "pass" if passed else "needs_review" if review else "fail",
                       "detail": detail})

    add("caption_length", len(payload.get("caption", "")) <= 2200,
        "Caption and attribution must fit the supported Instagram publication limit.")
    # the review stamp must also carry a valid FACT_RECORD_KEY signature (operator decision A, 2026-11-03): an
    # unsigned, edited or other-key record fails here, and so does every record when the key is unset
    # ... and carry the automated checkers' own signed record of their passing runs on this copy (operator decision
    # 2026-11-04). A person's review of a curated script is shown beside it and never decides it.
    facts_problem = fact_review_problem(payload)
    shown = facts_problem or fact_review_shown(payload)
    if facts_problem:
        facts_problem, shown = _rechecked_facts(run, payload, facts_problem)
    human = human_review_shown(payload)
    add("facts", not facts_problem, " ".join(t for t in (shown, human_review_text(human)) if t))
    if human:
        checks[-1]["human_review"] = human
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format",
                                 "-of", "json", str(master)], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace",
                                check=True, timeout=30)
        media = json.loads(result.stdout)
        video = next(s for s in media["streams"] if s["codec_type"] == "video")
        audio = next(s for s in media["streams"] if s["codec_type"] == "audio")
        duration = float(media["format"]["duration"])
        add("dimensions", (video["width"], video["height"]) == (profile.width, profile.height),
            f"Measured {video['width']}x{video['height']}; expected {profile.width}x{profile.height}.")
        add("duration", math.isfinite(duration) and profile.duration_min <= duration <= profile.duration_max,
            f"Measured {duration:.3f}s; expected {profile.duration_min}-{profile.duration_max}s.")
        add("channels", audio.get("channels") == profile.audio_channels, f"Measured {audio.get('channels')} channels.")
        add("sample_rate", int(audio["sample_rate"]) == profile.audio_sample_rate, f"Measured {audio['sample_rate']} Hz.")
        measured = measure_program_loudness(master)
        add("loudness", abs(measured["integrated_lufs"] - profile.target_lufs) <= 1.0, measured)
        add("true_peak", measured["true_peak_dbtp"] <= profile.target_true_peak, measured)
        v_dur = float(video.get("duration", duration))
        a_dur = float(audio.get("duration", duration))
        sync_drift_ms = round(abs(v_dur - a_dur) * 1000, 1)
        add("sync_drift", sync_drift_ms <= 80.0,
            f"Measured {sync_drift_ms:.1f}ms audio/video duration drift (must be <= 80ms for sync).")
    except (OSError, ValueError, KeyError, StopIteration, subprocess.SubprocessError) as exc:
        add("media_measurement", False, str(exc))

    # The picture itself, every frame decoded (QF-10): black, frozen, barred or out-of-range pictures and wrong colour
    # tags fail. A master measured before keeps its result (the review card re-runs this gate each time it is shown).
    from . import picture_qa
    deep_dive = profile.name == "deep_dive_16x9"
    report_path = master.parent / "release_report.json"
    eligible = None   # the sha256 this master is "gated before QF-10" for, decided before any measurement (QF-10b)
    try:
        from . import picture_checks
        composition_record = _bound_composition(master)
        match = picture_checks.release(master.parent, payload, composition_record)
        if match is not None:
            checks.append(match)
        eligible = _gated_before_qf10(composition_record, report_path)
        exempt = (composition_record or {}).get("full_image_spans") or []
        picture = (picture_qa.recorded(report_path, master, deep_dive=deep_dive, exempt_bars=exempt)
                   or picture_qa.measure(master, deep_dive=deep_dive, exempt_bars=exempt))
        _grandfather_colour(picture, eligible)
        _flash_hold(picture, master)
        checks.extend(picture["checks"])
        checks.append({"name": "picture_measurement", "status": "pass",
                       "detail": f"Decoded all {picture['decoded_frames']} frames ({picture['duration']:.1f} s).",
                       "measurement": {k: v for k, v in picture.items() if k != "checks"}})
    except Exception as exc:  # noqa: BLE001 - any failure to measure is recorded as a failed check, never a pass
        add("picture_measurement", False, f"The picture could not be checked: {exc}")
    if eligible:
        # Kept on every outcome, a failed measurement included: the next check that does measure still finds the
        # master gated before QF-10 (a timeout used to remove the operator's note for good).
        next(c for c in checks if c["name"] == "picture_measurement")["gated_before_qf10"] = eligible
    bound = _bound_composition(master)
    checks.extend(_reading_rate_checks(bound))
    checks.extend(_colour_vision_checks(master.parent, bound))
    checks.extend(_ingest_notes(master.parent))

    # The sound, every sample decoded once (QF-11): a dropout to silence blocks; a phone-speaker loss is a note. A
    # master measured before keeps its result. A master gated before QF-11 has no exemption: no real master fails
    # these checks (dev 0 of 30, production sample 0 of 33), so nothing grandfathered under QF-10 changes status.
    from . import audio_qa
    try:
        sound = (audio_qa.recorded(report_path, master, deep_dive=deep_dive)
                 or audio_qa.measure(master, deep_dive=deep_dive))
        checks.extend(sound["checks"])
        checks.append({"name": "audio_measurement", "status": "pass",
                       "detail": (f"Decoded all {sound['decoded_samples_per_channel']:,} samples per channel "
                                  f"({sound['duration']:.1f} s): loudness range {sound['loudness_range_lu']} LU, "
                                  f"loudest 3 s {sound['max_short_term_lufs']} LUFS."),
                       "measurement": {k: v for k, v in sound.items() if k != "checks"}})
    except Exception as exc:  # noqa: BLE001 - any failure to measure is recorded as a failed check, never a pass
        add("audio_measurement", False, f"The sound could not be checked: {exc}")

    ledger = master.parent / "provenance.json"
    # QF-110: the approved master is the unit of trust; a scene clip freed after it was made is counted, not refused
    # (the strict check passes only where this one does; it is asked second so a measure that stubs it still can)
    provenance = provenance_problems(ledger)
    integrity = not provenance["problems"] or verify_provenance_integrity(ledger)
    kept_out = provenance["missing_intermediates"]
    add("provenance", integrity, (None if integrity else provenance["problems"]) or (
        "All recorded files must exist and match their checksums." + (
            f" {kept_out} intermediate scene clip file(s) are no longer kept; the master and every source and "
            "rights record verify." if kept_out else "")))
    if integrity:
        data = json.loads(ledger.read_text(encoding="utf-8"))
        unresolved = [a["path"] for a in data["assets"] if a.get("rights_status") != "verified"]
        if cover := cover_rights_problem(data):   # rc97: the short captions credit what the record holds
            unresolved.append(cover)
        add("asset_rights", not unresolved, unresolved, review=True)
        # A line written before QF-42 that rewrites to the asset's line counts (credit_present): a run waiting for
        # approval at deploy keeps Approve; credit_lines below still fails one with a link, address or handle.
        missing_credits = [asset_attribution(a) for a in data["assets"]
                           if not credit_present(a, payload.get("caption", ""))
                           and not credit_present(a, payload.get("description", ""))]
        add("image_attribution", not missing_credits, missing_credits)
        # The credit lines are checked as public text (QF-42): the fact and phrase checks skip them as the pipeline's
        # own, so a link, address, handle or hashtag in one (an edit, a line written before the sanitising) fails
        # here, and a banned phrase in a quoted file title is the operator's call.
        problems = [p for line in dict.fromkeys(ln.strip() for f in ("caption", "description", "carousel_caption",
                                                                    "first_comment")
                                                for ln in str(payload.get(f) or "").splitlines())
                    for p in credit_line_problems(line)]
        unsafe = [p for p in problems if not p.startswith("banned phrase")]
        add("credit_lines", not unsafe, (unsafe + [hold_advice.CREDIT_LINES]
                                         if unsafe else "No link, address, handle or hashtag in the image credits."))
        if len(unsafe) < len(problems):
            add("credit_phrases", False, [p for p in problems if p.startswith("banned phrase")], review=True)
        if any(is_share_alike(a.get("license", "")) for a in data["assets"]):
            # ShareAlike: our edit of the pictures must be offered under CC BY-SA 4.0, in the post itself. The sentence
            # before rc92 offered the whole video, sound included: only a post approved with it may still state it.
            accepted = SHARE_ALIKE_NOTICES if approved_before_posting(run) else (SHARE_ALIKE_NOTICE,)
            stated = [payload.get("caption", "")] + (
                [payload.get("description", "")] if profile.requires_youtube_thumbnail else [])
            told = all(any(notice in text for notice in accepted) for text in stated)
            earlier = not told and all(any(n in text for n in SHARE_ALIKE_NOTICES) for text in stated)
            why = "A CC BY-SA image is used, so the post must state: " + SHARE_ALIKE_NOTICE
            if earlier:
                why += f" It has the earlier sentence, which promised the sound too. {hold_advice.FIT_WRITE}"
            add("share_alike_licence", told, why)
        if profile.requires_youtube_thumbnail:
            missing_description = [asset_attribution(a) for a in data["assets"]
                if not credit_present(a, payload.get("description", ""))]
            add("description_attribution", not missing_description, missing_description)
        # QF-126: every credit a licence asks for, complete, in the text each platform receives, within its limit.
        # image_attribution above passes a credit found in the caption OR the description, and a Reel posts no
        # description; nothing checked the music credit's links, or that a 5,000-character cut kept the credits.
        from .publishable import envelope_credit_texts, payload_credit_texts
        required = required_credits(data, master.parent)
        texts, limits = payload_credit_texts(payload, youtube=profile.name == "deep_dive_16x9")
        unmet = credit_reach_problems(texts, required, limits)
        if not unmet:
            # ... and in the text as it is posted: the same copy after the posting clean-up, through the publisher's
            # own chain. The slot checks that text (build_envelope), so a credit the clean-up lost passed here and
            # was refused after Approve (production, 2026-12-18); it is held here, with the slot's reason.
            from .publishable import APPROVED_COPY, credit_texts, envelope_metadata
            approved = run.get(APPROVED_COPY)
            if isinstance(approved, dict):   # r5 review F4: an approved run posts its card's text (publishable)
                meta = envelope_metadata({"title": "", "caption": "", **payload}, None)
                posted, _ = credit_texts({**meta, APPROVED_COPY: approved}, youtube=profile.name == "deep_dive_16x9")
            else:
                posted, _ = envelope_credit_texts(payload, youtube=profile.name == "deep_dive_16x9")
            unmet = ["A licence credit is missing from the text to be posted: " + p
                     for p in credit_reach_problems(posted, required, limits, reviewed=texts)]
        add("licence_credits", not unmet, unmet or (
            f"All {len(required)} required credit(s) are complete and in {' and '.join(texts)}." if required
            else "No asset of this post asks for a credit."))
        from .publishable import short_copy_check
        shorter = short_copy_check(payload, master.parent, run)   # rc91: None while no credits page is set up
        if shorter is not None:
            checks.append(shorter)
        from .audio_provenance import inspect_audio_rights, rebind_rights
        for key, kind in (("voiceover", "voice"), ("ambient_bed", "music")):
            audio = data.get(key)
            if audio:  # a copy carried before rc66 still names its first run's folder: rebound when the bytes
                rebind_rights(Path(audio["path"]))  # match (production Amber Room, reopened 2026-10-28)
            ok, evidence = inspect_audio_rights(Path(audio["path"]), kind, payload.get("caption", ""),
                                                      script=payload.get("narration_script") if kind == "voice" else None) if audio else (
                False, "Required audio is absent from provenance")
            add(key + "_rights", ok, evidence, review=True)
        if not (approved_before_posting(run) and composed_before_rc92(master)):   # approved then: it posts as approved
            checks.extend(clip_licence_check(data))
        checks.append(music_content_id_check(data, master.parent, deep_dive=profile.name == "deep_dive_16x9"))
    try:
        composition = json.loads(master.with_suffix(".composition.json").read_text(encoding="utf-8"))
        valid_composition = composition["master_sha256"] == sha256_file(master)
        for category in ("scenes", "voiceover", "ambient_bed", "fonts", "captions"):
            files = composition[category]
            valid_composition = valid_composition and bool(files) and all(
                digest and (sha256_file(Path(path)) == digest or _freed_clip(category, Path(path), master.parent))
                for path, digest in files.items())
        from .checkpoints import fingerprint
        words = json.loads((master.parent / "words.json").read_text(encoding="utf-8"))
        if composition.get("opening_card") or composition.get("opening_offset_s"):
            from .card_composition import composed_words
            words = composed_words(composition, words)
        valid_composition = valid_composition and composition["words_fingerprint"] == fingerprint(words)
        from .font_evidence import font_rights
        font_results = [font_rights(Path(path)) for path in composition["fonts"]]
        add("font_rights", bool(font_results) and all(result[0] for result in font_results),
            [result[1] for result in font_results])
        # RC provenance (2026-12-07): the master's sources are compared with the ledger whenever one can be read, not
        # only when it verifies: a file the composition used that the ledger does not record (which the ledger names
        # as an issue, so the provenance check fails too) fails this check by name, never passes it by default
        recorded = data if integrity else _readable_ledger(ledger)
        if recorded is not None:
            recorded_manifest = recorded.get("composition_manifest") or {}
            valid_composition = valid_composition and recorded_manifest.get("sha256") == sha256_file(master.with_suffix(".composition.json"))
            expected_scenes = {a["path"]: a["sha256"] for a in recorded["assets"]}
            valid_composition = valid_composition and composition["scenes"] == expected_scenes
            for category in ("voiceover", "ambient_bed"):
                expected = recorded.get(category) or {}
                valid_composition = valid_composition and composition[category] == {expected.get("path"): expected.get("sha256")}
        add("composition_inputs", valid_composition, "The checked master must use these exact recorded sources.")
    except (OSError, ValueError, KeyError, TypeError):
        add("composition_inputs", False, "Complete composition evidence is missing or malformed.")
    quality = payload.get("self_healing") or {}
    audited_master = bool(quality.get("master_sha256")) and quality["master_sha256"] == sha256_file(master)
    issues = [i for i in (quality.get("issues") or []) if isinstance(i, dict) and not story_retired.about_story(i)]
    # The automated look at the frames (the card's "Automated video check") gates with the audit: a major
    # picture finding (a modern car under "ancient surveyors") sat beside "all checks pass" (Nazca, 2026-10-25).
    look = [{"type": "video_check", **i} for i in ((payload.get("video_check") or {}).get("issues") or []) if isinstance(i, dict)]
    # A finding the checker itself contradicts (its quoted expected and observed text are the same) is not a finding:
    # dropped and counted as the checker's false positive (freeze c6 capgate, audit item 14: "'DEDICATED' appears as
    # 'DEDICATED'" was carried into the block reason).
    look, false_positives = split_checker_false_positives(look)
    found = [i for i in issues + look if i.get("severity") != "info"]  # info: shown on the card, never a block
    # The verdict is the findings' severities, not the audit's "certified" flag: certified needs a score of
    # exactly 100, and every minor finding costs 5 points, so one minor timing finding (score 95) blocked the
    # release with MINOR_FINDINGS_BLOCK_RELEASE=false (audit of production and development, 2026-10-28).
    # Critical and major always block; minor blocks when the operator's setting says so; info never does.
    blocking = holding(found)
    if audited_master and found and not blocking:
        # Shown, not blocking (MINOR_FINDINGS_BLOCK_RELEASE=false): the reviewer sees them on the card.
        checks.append({"name": "visual_checks", "status": "pass", "detail": found, "minor": True})
    else:
        # The reasons are what blocks; a minor finding that does not block is kept apart as a note. Passing every
        # finding listed a minor turnstile-photo note among the blocked reasons (production, rc72, 2026-10-29).
        notes = [i for i in found if not any(i is b for b in blocking)]
        add("visual_checks", audited_master and not found,
            blocking or ("Visual audit of this master found no issues." if audited_master
                         else "No completed visual audit recorded."))  # a passed audit used to read as none recorded
        if notes:
            checks[-1]["notes"] = notes
    if false_positives:
        checks[-1]["checker_false_positives"] = {"count": len(false_positives), "dropped": false_positives}
    checks.extend(_caption_fade_notes(quality, audited_master))
    for key in ("thumbnail_cover_path", "thumbnail_grid_path"):
        add(key, bool(run.get(key)) and Path(run[key]).is_file(), run.get(key))
    if profile.requires_youtube_thumbnail:
        thumbnail = payload.get("thumbnail_youtube")
        add("youtube_thumbnail", bool(thumbnail) and Path(thumbnail).is_file(), thumbnail)
    # Cycle 0 round 8 (QF-147, structural): every drawn number on every recorded surface is a signed value of the
    # run with its unit and hedge (src/figure_gate.py); a mismatch fails closed and names surface, figure and value.
    from .figure_gate import release_check as _figure_gate
    fg_status, fg_detail = _figure_gate(master.parent, payload)
    checks.append({"name": "drawn_figures", "status": fg_status, "detail": fg_detail})
    # Operator ruling B (2026-11-18): signed values that state one quantity two ways hold the run for review, both
    # values named (figure_gate.contradictions)
    from .figure_gate import contradictions as _contradictions
    disagree = _contradictions(payload)
    checks.append({"name": "signed_figures_agree", "status": "needs_review" if disagree else "pass",
                   "detail": disagree or "No two signed values state one quantity two ways."})
    on_screen = ai_label_on_screen_check(master)
    if on_screen is not None:
        checks.append(on_screen)
    checks.extend(screen_label_check(master))
    checks.extend(clip_length_check(master))
    status ="fail" if any(c["status"] == "fail" for c in checks) else (
        "needs_review" if any(c["status"] == "needs_review" for c in checks) else "pass")
    # 1.1: the report carries the picture measurement (QF-10); a 1.0 report was written by the gate before it.
    report = {"schema_version": "1.1", "checked_at": datetime.now(timezone.utc).isoformat(),
              "profile": profile.model_dump(), "status": status, "dry_run": dry_run, "checks": checks}
    _save_report(master.parent / "release_report.json", report)
    return report


_APPROVED = ("approved", "scheduled", "publishing", "published", "publish_unknown")


def holding(found: list) -> list:
    """The findings (none of them info) that hold a release: critical and major always, a minor one when the
    operator's setting says so, and the video check's finding that a photograph is shown again whatever the judge
    rated it (rc104: "the photo repeats the frame used in beat 1", minor, passed)."""
    from . import config
    from .beat_images import shown_again
    return [i for i in found if i.get("severity") != "minor" or config.MINOR_FINDINGS_BLOCK_RELEASE
            or (i.get("type") == "video_check" and shown_again(str(i.get("issue") or "")))]


def approved_before_posting(run: dict) -> bool:
    """Whether the gate looks at a run that is approved: its post is what was approved, word for word."""
    from .publishable import APPROVED_COPY
    return isinstance(run.get(APPROVED_COPY), dict) or run.get("status") in _APPROVED


def monetised_targets(deep_dive: bool) -> list[str]:
    """The monetised platforms a post of this video can reach (music.monetised_targets)."""
    from .music import monetised_targets as targets
    return targets(deep_dive)


def music_content_id_check(data: dict, run_dir: Path, deep_dive: bool = False) -> dict:
    """QF-33: the bed's music must be recorded as safe from Content ID claims (music.content_id_status) when the
    video posts to a monetised platform; a track not safe, or unknown, holds it with the track and why. needs_review,
    as the music rights check (review F2): a real post is blocked by it (blocking_checks), a dry run shows the reason
    and keeps its simulate. The locally synthesized drone (no music source) is safe; nothing to check when no
    monetised platform is reached."""
    from .credits import _bed_record
    from .music import CONTENT_ID_UNSAFE, content_id_register, content_id_status
    targets = monetised_targets(deep_dive)
    if not targets:
        return {"name": "music_content_id", "status": "pass",
                "detail": "No monetised platform is reached (MONETISED_PLATFORMS), so Content ID is not checked."}
    record = _bed_record(data, run_dir)
    if not (data.get("ambient_bed") or {}).get("path"):
        return {"name": "music_content_id", "status": "pass", "detail": "No music bed in this video."}
    if not record:
        return {"name": "music_content_id", "status": "needs_review",
                "detail": f"Music {CONTENT_ID_UNSAFE}: the bed's rights record is missing, so its music is unknown."}
    sources = [s for s in record.get("sources") or [] if isinstance(s, dict)]
    if record.get("origin") == "none" and not sources:
        return {"name": "music_content_id", "status": "pass",
                "detail": "Synthesized drone only: no third-party music to claim."}
    if not sources:
        return {"name": "music_content_id", "status": "needs_review",
                "detail": f"Music {CONTENT_ID_UNSAFE}: the bed records no music source ({record.get('origin')})."}
    register = content_id_register()
    unsafe = [st["basis"] for st in (content_id_status(s, register) for s in sources) if not st["content_id_safe"]]
    where = ", ".join(targets)
    if unsafe:
        return {"name": "music_content_id", "status": "needs_review",
                "detail": [f"{CONTENT_ID_UNSAFE[:1].upper() + CONTENT_ID_UNSAFE[1:]} on monetised {where}: {b}" for b in unsafe]}
    return {"name": "music_content_id", "status": "pass",
            "detail": f"Every music source is recorded as safe from Content ID claims ({where})."}


def _badged_before_rc87(scene: object) -> bool:
    """Whether the composer before rc87 drew its AI badge over `scene`: an image_gen illustration (gap_gen_, gen_) by
    its name or a name on its lineage chain; never an AI motion clip."""
    from .ai_label import ILLUSTRATION_PREFIXES
    from .lineage import source_chain
    path = Path(str(scene))
    if path.stem.startswith(ILLUSTRATION_PREFIXES):
        return True
    try:
        return any(Path(str(s.get("path", ""))).stem.startswith(ILLUSTRATION_PREFIXES) for s in source_chain(path))
    except Exception:  # noqa: BLE001 - as that composer read it: an unreadable lineage was no illustration
        return False


# Why a scene cannot be traced, in the operator's words: what on_screen found (the scene's own record), then what
# the run's provenance ledger says (ai_label.scene_verdicts joins them with ", and provenance.json cannot verify it:").
# Each pattern is matched once the scene's own name is "it"; anything not listed is said as "its records cannot
# confirm it" (the Checks page's Photo rights and Source files lines carry the detail).
_OWN_PLAIN = ((r"its file is missing", "its file is gone"),
              (r"its records? cannot be (?:read|followed).*", "its record cannot be read"),
              (r"a (?:clip|picture) with no (?:record|credit or lineage record).*", "it has no record of its source"),
              (r"a cyclic media record.*", "its record loops back on itself"))
_LEDGER_PLAIN = ((r"the run has none", "the run kept no record of its files"),
                 (r"it cannot be read", "the run's records cannot be read"),
                 (r"(?:it records no checksum for the video's manifest|the video's manifest .* is not the one it "
                  r"recorded.*|it records another master video.*)", "the run's records are for another version"),
                 (r"no record of it", "the run's records do not list it"),
                 (r"it does not show what made it", "the run's records do not show what made it"),
                 (r"it records no photo for it", "the run's records name no photo for it"),
                 (r".* here is not the recorded photo.*", "its photo is not the one recorded"),
                 (r"(?:the file here is not the recorded file|it records other bytes for it).*",
                  "it is not the file recorded"),
                 (r"the records of .* cannot be followed", "its photo's record cannot be read"),
                 (r"none of the pictures it was made from is here to check", "none of its photos is here to check"))


def _plain(said: str, table: tuple[tuple[str, str], ...]) -> str:
    return next((plain for pattern, plain in table if re.fullmatch(pattern, said.strip())),
                "its records cannot confirm it")


def _untraced_why(scene: str, why: str) -> str:
    """Why a scene cannot be traced, in plain words and without naming the scene again, so scenes that share a reason
    share its words ("its file is gone and its photo is not the one recorded"): the developer's words (file names,
    provenance.json, checksums) stay in the records and the logs."""
    name = Path(scene).name
    said = str(why or "no reason")
    for words, plain in (("the records of {}", "its records"), ("the record of {}", "its record"),
                         ("the rights of {}", "its rights"), ("{} is missing", "its file is missing"),
                         ("{} here", "the file here"), ("{}", "it")):
        said = said.replace(words.format(name), plain)
    own, _, ledger = said.partition(", and provenance.json cannot verify it: ")
    own = _plain(own, _OWN_PLAIN)
    return f"{own} and {_plain(ledger, _LEDGER_PLAIN)}" if ledger else own


def _named(names: list[str], shown: int) -> str:
    """Scenes listed: the moving shots by their beats together ("the moving shots at beats 4, 7 and 10"), any other
    by its name; `shown` at most, then "and N more"."""
    beats = [re.fullmatch(r"beat (\d+)'s moving shot", n) for n in names]
    if len(names) > 1 and all(beats):
        items, lead = [m[1] for m in beats if m], "the moving shots at beats "
    else:
        items, lead = list(names), ""
    more = len(items) - shown
    items = items[:shown]
    listed = items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]
    if more > 0:
        listed = ", ".join(items) + f" and {more} more"
    return lead + listed


SHOWN_PER_REASON = 3   # scenes named for one reason before "and N more" (the card cuts a long finding)
REASONS_SHOWN = 2      # reasons said before "N more for other reasons"
REASON_CHARS = 110     # a reason's words at most (cut at a word): cards cut a long finding (review Summary, notices)


def _together(names: list[str], beats: list[int]) -> tuple[str, bool]:
    """Scenes named as one subject, (words, plural): AI motion clips by their beats ("the AI motion clips at beats 1
    and 4"; asset_names names motion_NN.mp4 by its own number, which is not its beat), any other by its own name."""
    from .asset_names import operator_text

    def listed(items: list[str]) -> str:
        return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]
    clip = [str(b) for n, b in zip(names, beats, strict=True) if operator_text(n).startswith("AI motion clip ")]
    other = [operator_text(n) for n in names if not operator_text(n).startswith("AI motion clip ")]
    parts = ([f"the AI motion clip{'s' if len(clip) > 1 else ''} at beat{'s' if len(clip) > 1 else ''} "
              + listed(clip)] if clip else []) + other
    return listed(parts), len(names) > 1


def _pre_rc87_label(master: Path, composition: dict) -> list[str]:
    """For a master composed before rc87 (its manifest has no "ai_label_untraced"): what went out without the
    on-screen label it needs now, [] when every scene is real or a labelled illustration. Decided from the manifest's
    own scene list (ai_label.scene_verdicts: on_screen, and for a scene whose file or record is gone, the run's
    provenance ledger, QF-65d; rc87 F1): an AI-made scene that composer did not label (an AI motion clip: it badged
    illustrations only), an illustration whose captions draw no badge, or a scene that neither proves. A scene the
    ledger shows made from a real photo, held only for its rights, is not AI-made: the rights checks (asset_rights,
    Photo rights) hold it, not this one (rc87 FU-A1). At most three findings (the card shows three), each subject
    first, its reason after: the unlabelled AI scenes together, the unlabelled illustrations together, the untraceable
    scenes grouped by their reason, SHOWN_PER_REASON named per reason, REASONS_SHOWN reasons; the advice (hold_advice,
    worded per surface) is the last sentence of the last finding. A scene is named by its beat, its place in the
    video."""
    from .ai_label import on_screen, scene_verdicts
    advice = hold_advice.AI_LABEL_RERENDER
    manifest = Path(master).with_suffix(".composition.json")
    found = scene_verdicts(Path(master).parent, manifest)
    if found is not None:
        rows = found[0]
    else:   # a list of scenes records no checksum, so no ledger can vouch for one
        scenes = composition.get("scenes")
        rows = [(str(s), *on_screen(s), False) for s in (scenes if isinstance(scenes, list) else [])]
    if not rows:
        return [f"the video's record lists no scenes, so its AI label cannot be checked. {advice}"]
    try:
        captions = (Path(master).parent / (Path(master).stem + "_captions.ass")).read_text(encoding="utf-8")
    except OSError:
        captions = ""
    badge_drawn = any(ln.startswith("Dialogue:") and ",ReconBadge," in ln for ln in captions.splitlines())
    unlabelled: list[tuple[str, int]] = []
    undrawn: list[int] = []
    untraced: list[tuple[str, int, str]] = []
    seen: set[str] = set()
    for beat, (scene, verdict, why, rights_held) in enumerate(rows, start=1):
        if scene in seen:
            continue
        seen.add(scene)
        if verdict == "unknown" and not rights_held:
            untraced.append((Path(scene).name, beat, _untraced_why(scene, why)))
        elif verdict == "ai" and not _badged_before_rc87(scene):
            unlabelled.append((Path(scene).name, beat))
        elif verdict == "ai" and not badge_drawn:
            undrawn.append(beat)
    before = "this video was made before the label existed"
    findings: list[str] = []
    if unlabelled:
        subject, many = _together([n for n, _ in unlabelled], [b for _, b in unlabelled])
        findings.append(f"{subject} {'are' if many else 'is'} AI-made but "
                        f"{'have' if many else 'has'} no AI-GENERATED label: {before}")
    if undrawn:
        many = len(undrawn) > 1
        findings.append(f"the AI illustration{'s' if many else ''} of beat{'s' if many else ''} "
                        f"{', '.join(str(b) for b in undrawn)} {'have' if many else 'has'} no AI-GENERATED label: "
                        f"{'their' if many else 'its'} captions draw none")
    if untraced:
        from .asset_names import operator_text
        def short(why: str) -> str:
            return why if len(why) <= REASON_CHARS else why[:REASON_CHARS].rsplit(" ", 1)[0].rstrip(",;:") + "…"
        by_why: dict[str, list[str]] = {}
        for n, _, why in untraced:   # scenes that share a reason (as the operator reads it), with it said once
            by_why.setdefault(short(operator_text(why)), []).append(operator_text(n))
        named = []
        for why, ns in by_why.items():
            named.append(f"{_named(ns, SHOWN_PER_REASON)} ({'each: ' if len(ns) > 1 else ''}{why})")
        if len(named) > REASONS_SHOWN:
            rest = sum(len(ns) for ns in list(by_why.values())[REASONS_SHOWN:])
            named = named[:REASONS_SHOWN] + [f"{rest} more for other reasons"]
        findings.append((", ".join(named[:-1]) + " and " if len(named) > 1 else "") + named[-1]
                        + " cannot be checked for AI" + ("" if findings else f": {before}"))
    return [*findings[:-1], f"{findings[-1]}. {advice}"] if findings else []


def ai_label_on_screen_check(master: Path) -> dict | None:
    """rc87: the on-screen AI label (AI-GENERATED) is drawn over every scene the AI label's rule calls AI-made
    (ai_label.on_screen); a scene the rule cannot trace was neither labelled nor passed, and the composer recorded it
    (composition manifest "ai_label_untraced"). Any such scene holds the video for review, as music whose rights
    cannot be traced does (music_content_id: needs_review, which a real post's gate blocks and a dry run shows).
    A master composed before rc87 (no record; the release report is written again at post time with the deployed
    code) is decided from its manifest's scenes (_pre_rc87_label): one that needs the label and went out without it
    is held, to be re-rendered; one with no AI scene passes (fix round 1, R2). None for a manifest that cannot be
    read (composition_inputs fails it)."""
    try:
        composition = json.loads(Path(master).with_suffix(".composition.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(composition, dict):
        return None
    untraced = composition.get("ai_label_untraced")
    if not isinstance(untraced, list):
        held = _pre_rc87_label(master, composition)
        if not held:
            return {"name": "ai_label_on_screen", "status": "pass",
                    "detail": "Composed before rc87: no scene needs the AI label it went out without."}
        return {"name": "ai_label_on_screen", "status": "needs_review", "detail": held}
    if not untraced:
        return {"name": "ai_label_on_screen", "status": "pass",
                "detail": "Every scene traces to AI-made media (labelled AI-GENERATED on screen) or to media "
                          "that is not."}
    return {"name": "ai_label_on_screen", "status": "needs_review",
            "detail": [f"{u.get('scene')}: not shown to be AI-made or real, so it is shown without the AI-GENERATED "
                       f"label ({_untraced_why(str(u.get('scene')), str(u.get('why')))})" if isinstance(u, dict) else
                       f"{u}: not shown to be AI-made or real, so it is shown without the AI-GENERATED label"
                       for u in untraced]}


def composed_before_rc92(master: Path) -> bool:
    """Whether the master's own record shows a release before rc92 made it: it has no "scene_frames". An unreadable
    record shows nothing."""
    try:
        record = json.loads(Path(master).with_suffix(".composition.json").read_text(encoding="utf-8"))
        return isinstance(record["scenes"], list) and "scene_frames" not in record
    except (OSError, ValueError, KeyError, TypeError):
        return False


def clip_licence_check(data: dict) -> list[dict]:
    """rc92: a video showing a film clip whose rights do not let it be used is held (footage.clip_licence_problem). []
    when it shows none."""
    from .footage import clip_licence_problem
    found = [(str(a.get("title") or "A clip"), why) for a in data.get("assets") or []
             if Path(str(a.get("path"))).stem.startswith("footage_") for why in [clip_licence_problem(a)] if why]
    return [{"name": "clip_licence", "status": "needs_review",
             "detail": [f"{t}: {why}." for t, why in found]}] if found else []


def screen_label_check(master: Path) -> list[dict]:
    """rc92: every picture that needs a word on screen (AI-GENERATED, RECONSTRUCTION) shows it on every frame it is on,
    the loop bridge's second included, read from the master's frames (label_frames). A master composed before rc92 (no
    "scene_frames") is held only for a film clip that is not shown to be real: it went out unlabelled; its AI pictures
    are ai_label_on_screen_check's. [] when nothing needs a word."""
    from . import label_frames
    try:
        composition = json.loads(Path(master).with_suffix(".composition.json").read_text(encoding="utf-8"))
        spans, scenes = composition.get("scene_frames"), [str(s) for s in composition.get("scenes") or []]
    except (OSError, ValueError, AttributeError, TypeError):
        return []   # composition_inputs fails it
    found = {"name": "screen_labels", "status": "needs_review"}
    if not isinstance(spans, list):
        bare = sorted({Path(s).name for s in scenes if Path(s).stem.startswith("footage_")
                       and label_frames.word_for(s) == "RECONSTRUCTION"})
        return [{**found, "detail": [f"{', '.join(bare)}: not recorded as real film, and shown without the word "
                                     "RECONSTRUCTION. " + hold_advice.AI_LABEL_RERENDER]}] if bare else []
    need = [[Path(s).name, a, z, w] for s, a, z in spans for w in [label_frames.word_for(s)] if w]
    if not need:
        return []
    digest = sha256_file(master)
    missing = label_frames.reused(Path(master).parent / "release_report.json", digest, need)
    try:
        missing = label_frames.unlabelled(master, spans) if missing is None else missing
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return [{**found, "detail": [f"The words on screen could not be checked: {e}"]}]
    return [{**found, "status": "needs_review" if missing else "pass",
             "measurement": {"master_sha256": digest, "need": need, "unlabelled": missing},
             "detail": [f"{m['scene']}: shown without the word {m['word']} on {m['count']} frame(s), from "
                        f"{m['frames'][0] / 30:.2f} s to {m['frames'][1] / 30:.2f} s. {hold_advice.AI_LABEL_RERENDER}"
                        for m in missing] or "Every AI-made picture and every reconstruction carries its word on "
                                             "every frame it is on."}]


def clip_length_check(master: Path) -> list[dict]:
    """rc92: a film clip held past its end stands still on its last frame (the composer records it). [] when none."""
    try:
        record = json.loads(Path(master).with_suffix(".composition.json").read_text(encoding="utf-8"))
        frozen = record.get("clips_frozen")
    except (OSError, ValueError, AttributeError):
        return []
    return [{"name": "clip_length", "status": "needs_review",
             "detail": [f"{', '.join(map(str, frozen))}: shorter than its time on screen, so its last frame stands "
                        "still."]}] if frozen else []


def _readable_ledger(ledger: Path) -> dict | None:
    """The provenance ledger's record when it can be read and lists its assets (verified or not), else None."""
    try:
        data = json.loads(Path(ledger).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("assets"), list) else None


def _freed_clip(category: str, path: Path, run_dir: Path) -> bool:
    """A scene clip that is gone from an intermediate folder (QF-110): its recorded sha256 is still compared with the
    provenance record's below, and the master's own sha256 binds the rest."""
    return category == "scenes" and not path.exists() and is_intermediate(path, run_dir)


def _approved_now(run) -> str:
    """The run's review fingerprint as it is now (telegram_state.review_fingerprint over its payload and files), or
    "" when it cannot be computed (a file missing)."""
    from .telegram_state import review_fingerprint

    class _One:
        @staticmethod
        def get_run(_run_id):
            return run
    try:
        return review_fingerprint(_One(), run.get("run_id"))
    except (OSError, ValueError, TypeError, KeyError):
        return ""


def _rechecked_facts(run, payload, problem: str):
    """(problem, detail) for the facts check when its stamp is not current (QF-110). A stamp that is stale only
    because a code update changed the checkers' rules or the copy fingerprint passes on a signed, passing re-check of
    this very copy under the current rules (fact_evidence.RECHECK_FILE beside the master), made for the content the
    operator approved and still matching it now; any other problem is kept as it is."""
    from . import fact_evidence as fe
    payload = {**payload, "topic_id": payload.get("topic_id") or run.get("topic_id")}   # a documentary's has none
    if not fe.drift_only(payload):
        return problem, problem
    try:
        rec = json.loads((Path(run["master_video_path"]).parent / fe.RECHECK_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError):
        rec = None
    why = fe.recheck_problem(payload, rec, _approved_now(run))
    if why:
        text = f"The fact check was made under earlier rules (a code update since); {why}."
        return text, text
    models = (rec.get("check") or {})
    return "", (f"Checked again under the current rules on {rec.get('checked_at')} (the fact check was made before a "
                f"code update): trace check ({(models.get('trace') or {}).get('model')}) and evidence check "
                f"({(models.get('evidence') or {}).get('model')}) passed on this copy, which is the one you approved.")


class ReleaseBlocked(ValueError):
    """The release checks refused this version (QF-110): no retry can change it, only a new version or putting its
    cause right. A ValueError, so every caller that refuses a blocked release still does; post_due tells it apart from
    a state that may pass (an upload in progress, an outcome unknown, a lock held)."""


class ReleaseReportLocked(ValueError):
    """The release report could not be replaced because another program holds it open. A ValueError, so every
    caller that refuses a blocked release ("Not posted", "Refusing") refuses this one in the same words."""


REPORT_REPLACE_TRIES = 7        # 6 waits doubling from 20 ms: 1.26 s in all before giving up
REPORT_REPLACE_FIRST_WAIT_S = 0.02


def _save_report(path: Path, report: dict) -> None:
    """Write the report atomically (a check never reads half of one, which would lose the old-master mark). On
    Windows the final rename fails while another handle has the file open without delete sharing (an editor, a
    reader, a virus scanner); that is retried for about 1.3 s, then refused in plain words, never a raw OSError."""
    import time

    from .atomic_files import write_json
    from .rehearsal import place
    path, wait = place(path), REPORT_REPLACE_FIRST_WAIT_S
    for attempt in range(REPORT_REPLACE_TRIES):
        try:
            write_json(path, report)
            return
        except PermissionError:
            if attempt == REPORT_REPLACE_TRIES - 1:
                break
            time.sleep(wait)
            wait *= 2
    raise ReleaseReportLocked(f"the release report ({Path(path).name}) is open in another program, so this check "
                              "could not be saved, and nothing was approved or posted. Close it, then try again.")


def locked_report(exc: Exception) -> dict:
    """A report that holds the release when its file could not be saved (for callers that go on to the card)."""
    return {"schema_version": "1.1", "status": "fail", "dry_run": False,
            "checks": [{"name": "release_report", "status": "fail", "detail": str(exc)}]}


def _bound_composition(master: Path) -> dict | None:
    """The master's composition record when it is bound to these exact bytes, else None."""
    try:
        record = json.loads(Path(master).with_suffix(".composition.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) and record.get("master_sha256") == sha256_file(master) else None


GRANDFATHERED_COLOUR = ("Made before the colour fix: the video's colour tags are incomplete (its picture is BT.709). "
                        + hold_advice.COLOUR_GRANDFATHERED)


def _gated_before_qf10(composition: dict | None, report_path: Path) -> str | None:
    """The master's sha256 when it was gated before QF-10, else None. Read from stored records, never guessed: its
    own composition record (bound to its sha256) was written before QF-10, which always adds `full_image_spans`;
    and the run's release report was written by the earlier gate (no picture measurement), or by this gate, which
    recorded the same finding for these same bytes (`gated_before_qf10` on its picture_measurement, kept whether the
    measurement passed or failed; or a round-5 report's `grandfathered` measurement)."""
    if composition is None or "full_image_spans" in composition or not composition.get("master_sha256"):
        return None
    sha = composition["master_sha256"]
    try:
        previous = json.loads(Path(report_path).read_text(encoding="utf-8"))
        earlier = {c.get("name"): c for c in previous.get("checks", [])}
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    if "picture_measurement" not in earlier:
        return sha
    found = earlier["picture_measurement"] or {}
    measured = found.get("measurement") or {}
    round5 = measured.get("grandfathered") and measured.get("master_sha256") == sha
    return sha if found.get("gated_before_qf10") == sha or round5 else None


def _grandfather_colour(picture: dict, eligible: str | None) -> None:
    """Operator ruling (2026-11-10, "Grandfather old masters", decisions QF-10-ssim): a master gated before QF-10
    (`eligible`: _gated_before_qf10) whose colour tags are exactly the pre-QF-01 set gets a note, not a block. Every
    other picture check still blocks, and a new render gets no exemption."""
    from .picture_qa import PRE_QF01_TAGS
    colour = next((c for c in picture["checks"] if c["name"] == "picture_colour"), None)
    if colour is None or colour["status"] != "fail" or colour.get("tags") != PRE_QF01_TAGS:
        return
    if not eligible or eligible != picture.get("master_sha256"):
        return
    colour.update(status="pass", minor=True, grandfathered=True, detail=GRANDFATHERED_COLOUR)
    picture["grandfathered"] = True


FLASH_REVIEW = "flash_review.json"     # the operator's clearance of a held flash stretch, beside the master


def _flash_hold(picture: dict, master: Path) -> None:
    """QF-88, operator decision A after round 5: a picture_flash count only a motion test could confirm is held
    ("needs_review"), never passed silently and never rejected as a hazard. The report carries a contact sheet of
    each held stretch from the master's own frames; the hold blocks every live post until the operator clears it for
    these exact bytes and stretches (`review clear-flash`, clear_flash_hold), and then reads as a note.

    Only a pure hold: a check with any failing interval is a fail and stays one (round 7). A recorded report that
    holds a fail with a held stretch beside it (as round 6 measured) is put back to the fail it is, and an earlier
    clearance is never applied to it."""
    from . import picture_qa
    flash = next((c for c in picture.get("checks", []) if c.get("name") == "picture_flash"), None)
    if flash and flash.get("intervals"):
        if flash.get("hold") or flash.get("held") or flash.get("cleared"):
            for key in ("hold", "held", "cleared", "contact_sheets", "minor", "note"):
                flash.pop(key, None)
            flash["status"] = "fail"
            if flash.get("held_detail"):
                flash["detail"] = flash.pop("held_detail")
        return
    if not flash or not flash.get("hold") or not flash.get("held"):
        return
    # A reused report may hold the cleared form: the hold is always judged again from the record on disk.
    flash.update(status="needs_review", minor=False, note=False)
    flash.pop("cleared", None)
    if flash.get("held_detail"):
        flash["detail"] = flash["held_detail"]
    flash["held_detail"] = flash["detail"]
    sheets, missing = [], []
    for k, span in enumerate(flash["held"][:4]):
        out = Path(master).with_name(f"{Path(master).stem}.flash_hold_{k + 1}.jpg")
        known = next((s for s in flash.get("contact_sheets") or [] if s.get("path") == out.name
                      and s.get("start") == span["start"] and s.get("end") == span["end"]), None)
        try:
            if known and out.is_file() and known.get("master_sha256") == picture.get("master_sha256"):
                sheets.append(known)
                continue
            sheets.append({**picture_qa.hold_sheet(master, span["start"], span["end"], out),
                           "master_sha256": picture.get("master_sha256")})
        except Exception as exc:  # noqa: BLE001 - a missing sheet never lifts the hold; it is said instead
            missing.append(f"{_clock(span['start'])}-{_clock(span['end'])} ({exc})")
    flash["contact_sheets"] = sheets
    if sheets:
        flash["detail"] += " Contact sheet: " + ", ".join(s["path"] for s in sheets) + " (beside the master)."
    if missing:
        flash["detail"] += " The contact sheet could not be made for " + "; ".join(missing) + "."
    try:
        cleared = json.loads((Path(master).parent / FLASH_REVIEW).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if (isinstance(cleared, dict) and cleared.get("master_sha256") == picture.get("master_sha256")
            and cleared.get("held") == flash["held"] and cleared.get("cleared_at")):
        flash.update(status="pass", minor=True, note=True, cleared=cleared,
                     detail=f"Possible flash at {', '.join(_clock(s['start']) + '-' + _clock(s['end']) for s in flash['held'])}: "
                            f"you looked at it and cleared it ({str(cleared['cleared_at'])[:10]}).")


def held_flash(report) -> list:
    """The held picture_flash stretches of a report ([] when none is held, and always when the check has a failing
    interval: a fail is never a hold)."""
    flash = next((c for c in (report or {}).get("checks", []) if c.get("name") == "picture_flash"), None)
    return (list(flash.get("held") or []) if flash and flash.get("status") == "needs_review"
            and not flash.get("intervals") else [])


def flash_failure(report) -> str | None:
    """Why a report's picture_flash check fails (its sentence), or None when it has no failing interval."""
    flash = next((c for c in (report or {}).get("checks", []) if c.get("name") == "picture_flash"), None)
    return flash.get("detail") if flash and (flash.get("intervals") or flash.get("status") == "fail") else None


def clear_flash_hold(run_dir: Path, report: dict, by: str) -> dict:
    """The operator's clearance of a held flash stretch for these exact bytes and stretches, written beside the
    master; a re-render or a different hold needs a new look. Raises when the report holds nothing, and when the
    flash check fails anywhere: a failing flash is a hazard, never the operator's to clear (QF-88 round 7)."""
    flash = next((c for c in (report or {}).get("checks", []) if c.get("name") == "picture_flash"), None)
    if flash and (flash.get("intervals") or flash.get("status") == "fail"):
        raise ValueError("The flash check fails on this master (it flashes more than 3 times in a second somewhere), "
                         "so it cannot be cleared: re-render it without that flashing.")
    held = held_flash(report)
    measured = next((c for c in report.get("checks", []) if c.get("name") == "picture_measurement"), {})
    sha = (measured.get("measurement") or {}).get("master_sha256")
    if not flash or not held or not sha:
        raise ValueError("The release report holds no flash stretch for this master.")
    from datetime import UTC
    record = {"master_sha256": sha, "held": held, "cleared_at": datetime.now(UTC).isoformat(), "by": by,
              "contact_sheets": [s.get("path") for s in flash.get("contact_sheets") or []]}
    from .atomic_files import write_json
    write_json(Path(run_dir) / FLASH_REVIEW, record)
    return record


def _clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def _reading_rate_checks(composition: dict | None) -> list:
    """QF-88, CPS (operator decision, option B): the captions' reading rate the composer recorded for these bytes.
    A timing defect (a burst shown faster than 17 cps and than its words are spoken) fails; the narration's own
    pace over 17 cps is a note, never a block. A master rendered before QF-88 has no record: nothing is claimed."""
    rate = (composition or {}).get("reading_rate")
    if not isinstance(rate, dict):
        return []
    limit = rate.get("max_cps", 17.0)
    from .config import CAPTION_SPOKEN_CEILING_CPS as ceiling
    worst = rate.get("worst") or {}
    broken = rate.get("broken_timing") or [w for w in [worst] if (w.get("spoken_cps") or 0) > ceiling]
    if broken:   # no voice speaks this fast: the word timings are wrong, not the narration's pace (rc-wordtiming)
        b = broken[0]
        return [{"name": "caption_rate", "status": "fail", "detail":
                 f"The voiceover's word timings are broken at {_clock(b['at'])}: \"{b['text']}\" is timed as spoken at "
                 f"{b['spoken_cps']} characters a second (no voice is faster than {ceiling:g}). "
                 + hold_advice.REVOICE}]
    defects = rate.get("timing_defects") or []
    if defects:
        shown = "; ".join(f"{_clock(d['at'])} \"{d['text']}\" at {d['shown_cps']} cps (spoken at {d['spoken_cps']})"
                          for d in defects[:3])
        return [{"name": "caption_rate", "status": "fail", "detail":
                 f"Captions shown faster than {limit:g} characters a second and faster than they are spoken: "
                 f"{shown}. " + hold_advice.CAPTION_RATE}]
    if rate.get("over_max"):
        pace, short = rate.get("over_max_pace"), rate.get("over_max_held_short")
        reasons = []
        if pace:
            reasons.append(f"{pace} also exceed the limit in the narration." if pace != 1
                           else "1 also exceeds the limit in the narration.")
        if short:
            reasons.append(f"{short} had less time on screen than in the narration.")
        detail = (f"{rate['over_max']} of {rate['bursts']} caption groups above {limit:g} characters a second. "
                  f"Fastest at {_clock(worst.get('at') or 0)}, “{worst.get('text')}” ({worst.get('shown_cps')} cps).")
        return [{"name": "caption_rate", "status": "pass", "minor": True, "note": True, "rate": rate,
                 "detail": " ".join([detail, *reasons])}]
    return [{"name": "caption_rate", "status": "pass", "rate": rate,
             "detail": f"Every caption burst reads at {limit:g} characters a second or slower."}]


# "the text 'X' appears as 'Y'": the quoted text a finding says was expected, and what it says was seen
_QUOTE_OPEN, _QUOTE_CLOSE = "'\"\u2018\u201c", "'\"\u2019\u201d"
_SEEN_AS = re.compile(f"[{_QUOTE_OPEN}](?P<a>[^{_QUOTE_OPEN}{_QUOTE_CLOSE}]+)[{_QUOTE_CLOSE}]\\s+"
                      r"(?:appears|is shown|is displayed|is drawn|is rendered|reads|is spelled|is written)\s+as\s+"
                      f"[{_QUOTE_OPEN}](?P<b>[^{_QUOTE_OPEN}{_QUOTE_CLOSE}]+)[{_QUOTE_CLOSE}]")
_QUOTED = re.compile(f"[{_QUOTE_OPEN}]([^{_QUOTE_OPEN}{_QUOTE_CLOSE}]+)[{_QUOTE_CLOSE}]")
# A statement of a problem (review round B2): any of these in a clause of the finding is a claim the finding makes.
_PROBLEM = re.compile(r"\b(?:misspel\w*|typo\w*|cut\s*off|cut\b|cropp\w*|clipp\w*|truncat\w*|overlap\w*|obscur\w*|"
                      r"hidden|hides?|cover(?:s|ed|ing)?|illegible|unreadable|hard to read|blurr?\w*|wrong\w*|"
                      r"incorrect\w*|missing|absent|omit\w*|mismatch\w*|differ\w*|not match\w*|doesn't match|"
                      r"does not match|garbled|broken|off[- ]?screen|outside|low contrast|too (?:small|fast|faint|"
                      r"dark|light|long|short)|duplicat\w*|repeat\w*|error\w*|fault\w*|defect\w*|problem\w*|issue\w*|"
                      r"glitch\w*|flicker\w*|artifact\w*|artefact\w*|misalign\w*|out of sync|desync\w*|late|early)\b",
                      re.IGNORECASE)
def _same(a: str, b: str) -> bool:
    return " ".join(a.split()) == " ".join(b.split())


def _consistent(quotes: list) -> bool:
    """True when every quoted text names the same words (case and spacing aside): each is part of the others."""
    norm = [" ".join(q.casefold().split()) for q in quotes if q.strip()]
    return all(a in b or b in a for i, a in enumerate(norm) for b in norm[i + 1:])


def checker_false_positive(issue) -> bool:
    """True when a visual-check finding contradicts itself and claims nothing else (freeze c6 capgate, audit item 14;
    narrowed in the review round, lander rulings B2 and 2026-11-28 final): every "'X' appears as 'Y'" it quotes has X
    and Y the same text (whitespace aside), and with those pairs taken out NOTHING else is claimed: every other quoted
    text names the same words (no other pair that differs) and no statement of a problem (_PROBLEM) remains, about
    anything, the narration and its sync included (that mismatch is what the checker is for). Anything else is kept
    at its severity; when in doubt it is kept."""
    if not isinstance(issue, dict):
        return False
    text = str(issue.get("issue") or "")
    pairs = list(_SEEN_AS.finditer(text))
    if not pairs or not all(_same(m.group("a"), m.group("b")) for m in pairs):
        return False
    rest, last = [], 0
    for m in pairs:
        rest.append(text[last:m.start()])
        last = m.end()
    rest.append(text[last:])
    rest_text = " ".join(rest)
    quotes = [m.group("a") for m in pairs] + _QUOTED.findall(rest_text)
    if not _consistent(quotes):
        return False
    return not _PROBLEM.search(_QUOTED.sub(" ", rest_text))


def split_checker_false_positives(look: list) -> tuple[list, list]:
    """(the findings kept, the findings dropped as checker_false_positive)."""
    kept, dropped = [], []
    for i in look:
        (dropped if checker_false_positive(i) else kept).append(i)
    return kept, dropped


def _caption_fade_notes(quality: dict, audited_master: bool) -> list:
    """The caption gate's dips (video_qa.caption_verdict: a reading under the bar for no longer than a caption fade,
    inside one) and its fade frames with no reading ("unread"), SUMMARISED (lander ruling, review round final): how
    many, the lowest with its time, the longest in frames; the full list stays in the per-frame record
    (audit/caption_contrast/caption_frames.json). A note, never a block (freeze c6 capgate, ruling 2). Only from the
    audit of this master."""
    caps = (((quality or {}).get("atomic_breakdown") or {}).get("text_contrast") or {}).get("captions") or {}
    dips = caps.get("dips") or []
    unread = caps.get("unread") or []
    if not audited_master or not (dips or unread):
        return []
    detail, summary = [], {}
    if dips:
        low = min(dips, key=lambda d: d["contrast"])
        longest = max(d["frames"] for d in dips)
        summary["dips"] = {"count": len(dips), "lowest": round(low["contrast"], 2), "lowest_at": low["t"],
                           "longest_frames": longest}
        detail.append(f"{len(dips)} caption moment(s) read under the bar only while a word fades in or a burst fades "
                      f"out, for no longer than the fade ({caps.get('allowance_frames')} frames): the lowest "
                      f"{low['contrast']:.2f}:1 at {low['t']:.2f}s, the longest {longest} frame"
                      f"{'s' if longest > 1 else ''}.")
    if unread:
        first = unread[0]
        longest = max(u["frames"] for u in unread)
        summary["unread"] = {"count": len(unread), "first_at": first["t"], "first_why": first.get("why"),
                             "longest_frames": longest}
        detail.append(f"{len(unread)} fade moment(s) had no reading (a word too faint to read yet, or already gone), "
                      f"the first at {first['t']:.2f}s ({first.get('why')}), the longest {longest} frame"
                      f"{'s' if longest > 1 else ''}.")
    detail.append(f"Every burst fully shown reads at {caps.get('min', 0) or 0:.2f}:1 or better. Every frame's reading "
                  "is in audit/caption_contrast/caption_frames.json.")
    return [{"name": "caption_fades", "status": "pass", "minor": True, "note": True, "summary": summary,
             "detail": " ".join(detail)}]


def _ingest_notes(run_dir: Path) -> list:
    """QF-88: footage and AI clips the ingest check could not measure (their records say "not measured"). A note,
    not a block: the master's own picture check, which fails closed, measured every frame they are in."""
    unmeasured = []
    for record in sorted([*Path(run_dir).glob("footage/footage_*.json"), *Path(run_dir).glob("motion/*.qa.json")]):
        try:
            state = str(json.loads(record.read_text(encoding="utf-8")).get("picture_check") or "")
        except (OSError, ValueError, AttributeError):
            continue
        if state.startswith("not measured"):
            unmeasured.append(f"{record.name.split('.')[0]} ({state})")
    if not unmeasured:
        return []
    return [{"name": "ingest_picture", "status": "pass", "minor": True, "note": True, "detail":
             f"Not picture-checked when taken in: {'; '.join(unmeasured[:4])}. The master's own check (black, "
             "freeze, flashing) measured every frame they appear in."}]


def _colour_vision_checks(run_dir: Path, composition: dict | None = None) -> list:
    """QF-88, CVD (operator decision, option C): every rendered graphic's meaning colours stay apart for
    protanopia, deuteranopia and tritanopia (colour_vision.check, Machado 2009); a pair under 10 dE00 fails. WCAG
    1.4.11 non-text contrast is measured and noted, never a block. A run without graphics gets no check."""
    from . import colour_vision
    try:
        palette = json.loads((Path(run_dir) / "palette.json").read_text(encoding="utf-8"))
        accent = palette.get("accent")
    except (OSError, ValueError, AttributeError):
        accent = None
    try:
        results = colour_vision.run_check(run_dir, accent)
    except Exception as exc:  # noqa: BLE001 - an unmeasured graphic is a failed check, never a pass
        return [{"name": "graphic_colour_vision", "status": "fail",
                 "detail": f"The graphics' colours could not be checked for colour-blind viewers: {exc}"}]
    if not results:
        return []
    names = {"gold": "the gold figures", "accent": "the accent lines", "teal": "the teal series",
             "coral": "the coral series", "home_fill": "the highlighted country", "land": "its neighbours"}

    def drawing(result):
        from .graphic_repair import graphic_location

        place = graphic_location(run_dir, result["clip"], composition) if result.get("clip") else "placement unverified"
        return f"{result['graphic']} ({place})"

    bad = [(r, p) for r in results for p in r["pairs"] if not p["pass"]]
    if bad:
        shown = "; ".join(f"{drawing(g)}: {names[p['pair'][0]]} and {names[p['pair'][1]]} are "
                          f"{p['de00'][p['worst_vision']]} dE00 apart under {p['worst_vision']}" for g, p in bad[:3])
        return [{"name": "graphic_colour_vision", "status": "fail", "graphics": results, "detail":
                 f"A colour-blind viewer would see two meaning colours as one ({shown}; at least "
                 f"{colour_vision.MIN_DE00:g} is needed)" + hold_advice.GRAPHIC_COLOURS}]
    skipped = "" if accent is not None else (
        " The run has no palette record (made before the art direction), so its accent is unknown and the gold "
        "against accent pair was not judged.")
    out = [{"name": "graphic_colour_vision", "status": "pass", "graphics": results, "detail":
            f"Every graphic's meaning colours stay apart for colour-blind viewers ({len(results)} checked; at least "
            f"{colour_vision.MIN_DE00:g} dE00 under protanopia, deuteranopia and tritanopia).{skipped}"}]
    short = [(r, n) for r in results for n in r["nontext"] if not n["meets"]]
    if short:
        shown = "; ".join(f"{drawing(g)}: {names[n['mark']]} {n['contrast'][n['worst_vision']]}:1"
                          + ("" if n["worst_vision"] == "normal" else f" under {n['worst_vision']}")
                          for g, n in short[:3])
        out.append({"name": "graphic_contrast", "status": "pass", "minor": True, "note": True, "detail":
                    f"Marks under the 3:1 contrast WCAG 1.4.11 asks against their ground: {shown}. A design "
                    "criterion for the freeze loop, not a block."})
    return out


def blocking_checks(report, dry_run=False):
    blocking_statuses = ("fail",) if dry_run else ("fail", "needs_review")
    return [c for c in (report or {}).get("checks", []) if c.get("status") in blocking_statuses
            and c.get("name") not in story_retired.CHECKS]   # a report an earlier release saved


def plain_finding(issue) -> str:
    """An audit finding as the operator reads it. The graphic check's own sentence ("Scene 1: Graphic
    'graphic_scale.mp4' missing narration keywords ['280', '85', 'city', 'depth']") counted scenes from 0
    and read as code on the review card (production, rc72, 2026-10-29); beats count from 1 there."""
    if not isinstance(issue, dict):
        return str(issue or "")
    text = str(issue.get("issue") or issue.get("detail") or "")
    # A record written before 2026-12-08 (rc-decom1) holds the check's own sentence; later ones are worded at source.
    if (issue.get("type") == "semantic_desync" and "missing narration keywords" in text
            and isinstance(issue.get("scene_index"), int) and issue["scene_index"] >= 0):
        from .graphic_match import kind_of
        kind = kind_of(Path(str(issue.get("asset") or ""))) or "original"
        shown = re.search(r"\[([^\]]*)\]", text)
        words = ", ".join(w.strip(" '\"") for w in shown.group(1).split(",") if w.strip(" '\"")) if shown else ""
        return (f"Beat {issue['scene_index'] + 1}: the {kind} graphic appears without the words it shows nearby"
                + (f" ({words})" if words else ""))
    return text


def check_problems(check, key: str = "detail", surface: str = "") -> list:
    """A check's findings in words: an audit issue's own sentence, not the dict it is stored as. `key`: "notes"
    for the minor findings kept beside a blocked check. `surface`: where they are read (hold_advice.REVIEW, BOOKED,
    FAILED), whose actions their advice names (UI-01h); "" keeps the words the checks wrote."""
    detail = check.get(key)
    if key != "detail" and not detail:
        return []
    items = detail if isinstance(detail, list) else [detail]
    # A video-check finding says where it is and how serious ("beat 6, 0:21-0:26 (minor): ...").
    found = [(f"{i['where']}" + (f" ({i['severity']})" if i.get("severity") else "") + ": " if isinstance(i, dict) and i.get("where") else "")
             + plain_finding(i) for i in items]
    # A file is named, not its whole path (asset_rights lists the files still awaiting review), and as the operator
    # knows it: a photo by its /photos sheet number, a slide or frame by its name, never a host path (r5 item 6)
    from .asset_names import operator_text
    if check.get("name") in ("graphic_contrast", "graphic_colour_vision"):
        # Only a measured redraw named by drawing() above. Keep URLs and the release record intact.
        redraw = r"(?<![^\s(])(graphic_[a-z][\w-]*)\.(?:beat\d+|x\d+(?:\.\d+)?)(?=\.jpg \()"
        found = [re.sub(redraw, r"\1", f) for f in found]
    found = [operator_text(Path(f).name if " " not in f and ("/" in f or "\\" in f) and Path(f).suffix else f)
             for f in found]
    return [hold_advice.for_surface(f, surface) for f in found if f] or ["no detail recorded"]


def release_problems(report, dry_run=False, surface: str = "") -> list:
    """One line per blocking finding, "check: what was found" (the operator saw only "visual_checks"); `surface` as
    check_problems."""
    return [f"{c['name']}: {p}" for c in blocking_checks(report, dry_run) for p in check_problems(c, surface=surface)]


# What a blocking check is about, as the operator reads it on a blocked booking (QF-110); others by their name.
PLAIN_CHECKS = {"facts": "Fact check", "provenance": "Source files", "composition_inputs": "Recorded sources",
                "asset_rights": "Photo rights", "voiceover_rights": "Voice rights", "ambient_bed_rights": "Music rights",
                "font_rights": "Font rights", "image_attribution": "Photo credits", "description_attribution": "Photo credits",
                "credit_lines": "Credit lines", "credit_phrases": "Credit lines", "share_alike_licence": "Licence notice",
                "licence_credits": "Licence credits", "music_content_id": "Music Content ID",
                "ai_label_on_screen": "On-screen AI label", "screen_labels": "Labels on screen",
                "clip_length": "Clip length", "clip_licence": "Clip licence",
                "visual_checks": "Video check",
                "drawn_figures": "Drawn figures", "signed_figures_agree": "Signed-figures check",
                "media_measurement": "Video file", "picture_measurement": "Picture", "audio_measurement": "Sound",
                "release_report": "Release report", "youtube_thumbnail": "YouTube thumbnail",
                "caption_length": "Caption length", "sync_drift": "Sound sync", "true_peak": "Loudest peak",
                "loudness": "Loudness", "sample_rate": "Sound format", "channels": "Sound channels",
                "dimensions": "Picture size", "duration": "Length", "thumbnail_cover_path": "Cover picture",
                "thumbnail_grid_path": "Grid picture",
                # r5: each is listed under "✅ Passed" too, so it names what was checked, never what a fault would be
                # ("Picture black", "Audio dropout" read as faults found on a passed list); and on the blocked list and
                # the hold line, so it never states a result either ("Signed figures agree" named a held run's
                # disagreeing values as agreeing: signed_figures_agree is "Signed-figures check", r5 review F3)
                "picture_black": "Black-frame check", "picture_freeze": "Frozen-picture check",
                "picture_bars": "Bars check", "picture_range": "Picture levels", "picture_flash": "Flash check",
                "picture_sentences": "Pictures and narration",
                "picture_colour": "Colour tags", "audio_dropout": "Sound dropout check",
                "audio_phone": "Phone speaker sound", "ingest_picture": "Photo intake",
                "graphic_colour_vision": "Colour vision"}


def plain_check(name) -> str:
    """A check as the operator reads it (QF-110, D-12): its PLAIN_CHECKS name, else its key in words; never the key."""
    return PLAIN_CHECKS.get(name, str(name or "check").replace("_", " ").capitalize())


_MORE_LINE = re.compile(r"and (\d+) more\b")   # a list's own count of what it left out


def plain_block_reasons(report, limit: int = 4, surface: str = "") -> list:
    """The release report's blocking checks in plain words, one line each ("Source files: its narration
    (voiceover.mp3) is missing"), at most `limit` (the rest counted); `surface` as check_problems."""
    lines = []
    for c in blocking_checks(report):
        what = plain_check(c.get("name"))
        found = check_problems(c, surface=surface)
        # A check that counts its own rest ("and 2 more open issue(s)…", the source record's) adds it to the count
        # of the lines not shown: "(and N more)" is the real number of findings left out (cand15 #5)
        counted = _MORE_LINE.match(found[-1]) if len(found) > 1 else None
        if counted:
            found = found[:-1]
        hidden = max(0, len(found) - 3) + (int(counted.group(1)) if counted else 0)
        lines.append(f"{what}: " + "; ".join(found[:3]) + (f" (and {hidden} more)" if hidden else ""))
    if len(lines) > limit:
        lines = lines[:limit] + [f"and {len(lines) - limit} more check(s)"]
    return lines


def require_release(run, dry_run=False):
    report = write_release_report(run, dry_run=dry_run)
    problems = release_problems(report, dry_run)
    if problems:
        raise ReleaseBlocked("Release blocked: " + "; ".join(problems))
    return report


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Inspect a finished master without publishing it")
    parser.add_argument("master", type=Path)
    parser.add_argument("--metadata", type=Path)
    parser.add_argument("--cover", type=Path)
    parser.add_argument("--grid", type=Path)
    parser.add_argument("--profile", help="Explicit delivery profile for legacy metadata")
    args = parser.parse_args()
    root = args.master.parent
    metadata = args.metadata or root / "script_metadata.json"
    try:
        payload = json.loads(metadata.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        parser.error(f"Cannot read package metadata: {exc}")
    if args.profile:
        try:
            payload["delivery_profile"] = get_delivery_profile(args.profile).name
        except KeyError as exc:
            parser.error(str(exc))
    report = write_release_report({"master_video_path": str(args.master), "script_payload": payload,
        "thumbnail_cover_path": str(args.cover or root / "thumbnail_cover.jpg"),
        "thumbnail_grid_path": str(args.grid or root / "thumbnail_profile_grid.jpg")})
    print(f"Release: {report['status']} ({report['profile']['name']})")
    for check in report["checks"]:
        print(f"  {check['status']}: {check['name']}")
    print(f"Evidence: {root / 'release_report.json'}")
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
