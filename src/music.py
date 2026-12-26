"""
src/music.py
============
Background music for each Reel, best source first:

  1. ElevenLabs Music: an instrumental score generated to the Reel's mood and exact
     length. Used only on a paid ElevenLabs plan (the free tier lists no commercial use).
  2. Free library: CC0 / CC BY tracks found via Openverse (scripts/fetch_music.py). They
     start unreviewed and are used only after a person approves them (/music in Telegram).
     CC BY tracks are credited in the caption.
  3. None: the audio engine falls back to its synthesized drone.

The mood comes from the sound plan (src/sound_plan.py dominant_mood: the mood covering most of the narration),
chosen before the music. There is no default: without a mood the library is held, the review card says why and the
drone plays (QF-84: a failed classifier used to mean "mysterious", so 360 picks fell on five tracks).

Rotation counts PUBLISHED uses only (PipelineDatabase.music_published_uses: Reels whose publication is confirmed),
never a pick, a render or a dry run. The library's `uses` field is the old render-pick count, kept as history and no
longer written. Which approved tracks rotate is data/music/rotation.json ({"retired": {file: reason}}), a tracked file
no host writes: library.json was rewritten on every host (approvals, and until QF-84 the pick counts), so a release
that changed it would be refused by the deployer wherever production's copy differs. A track rotation.json does not
list rotates (a host's own approvals included). Since QF-111 a host's approvals, downloads and removals go to its
own copy of the library (src/host_state.py, data/host/data/music/library.json), never the tracked file.
"""

import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from uuid import uuid4

import requests
from pydantic import BaseModel

from .config import DATA_DIR, ELEVENLABS_API_KEY, LIGHT_TASK_MODELS, MUSIC_PREFER, is_configured
from .llm import LLMError, task as llm_task
from .publication_lock import publication_lock

log = logging.getLogger(__name__)

MUSIC_DIR = DATA_DIR / "music"
LIBRARY = MUSIC_DIR / "library.json"
REMOVE_UNDO_MINUTES = 10
MOODS = ("mysterious", "epic", "melancholic", "tense")

MOOD_PROMPTS = {
    "mysterious": "slow, mysterious ambient documentary score, low strings and soft pads, subtle pulse, no vocals",
    "epic": "cinematic documentary score building sense of awe and scale, warm strings, gentle percussion, no vocals",
    "melancholic": "melancholic, reflective documentary score, solo piano and soft strings, no vocals",
    "tense": "tense, suspenseful documentary underscore, low drones, ticking percussion, no vocals",
}


class MoodChoice(BaseModel):
    mood: Literal["mysterious", "epic", "melancholic", "tense"]


@llm_task("music_mood")
def choose_mood(payload: dict[str, Any]) -> str | None:
    """A classification of the script alone (scripts, and callers that have no sound plan). None when it cannot be
    made: never a default mood."""
    from . import free_llm
    if not free_llm.ready():
        log.warning("Mood classification unavailable (no model); no mood.")
        return None
    try:
        choice = free_llm.call(
            "Pick the background-music mood that best fits this short history documentary narration.",
            f"Title: {payload.get('title', '')}\nNarration: {payload.get('narration_script', '')}\n"
            f"Moods: {', '.join(MOODS)}.", MoodChoice, task_class="light", effort="low", max_tokens=1000,
            models=LIGHT_TASK_MODELS)
        return choice.mood
    except LLMError as e:
        log.warning("Mood classification failed (%s); no mood.", e)
        return None


# ------------------------------------------------------------------ library
def load_library(available_only: bool = True) -> List[Dict[str, Any]]:
    """Tracks whose audio is on this machine (for picking). Anything that rewrites the library must
    pass available_only=False: a record is never dropped just because its file is missing here (a
    fresh machine before the audio is copied would otherwise lose the whole library)."""
    from . import host_state
    if not host_state.exists(LIBRARY):
        return []
    tracks = host_state.read_json(LIBRARY)   # this host's library (QF-111), else the shipped one
    return [t for t in tracks if (MUSIC_DIR / t["file"]).exists()] if available_only else tracks


GENERATED_FILE = "music_elevenlabs.mp3"   # the per-run score's file name (music_for)


def generated_music(track: dict[str, Any]) -> bool:
    """Whether a library record is a generated score rather than a licensed download: its source or provider is
    ElevenLabs, or its file is a run's generated score."""
    named = " ".join(str(track.get(k) or "") for k in ("source", "provider", "source_url", "creator")).lower()
    return "elevenlabs" in named or Path(str(track.get("file") or "")).name == GENERATED_FILE


def rotation_path() -> Path:
    return LIBRARY.parent / "rotation.json"


def retired_tracks() -> dict[str, str]:
    """{library file: the reason it is out of rotation}, from rotation.json (absent or unreadable: none retired there)
    and the music register's rights retirements."""
    try:
        data = json.loads(rotation_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    retired = data.get("retired") if isinstance(data, dict) else None
    out = {str(k): str(v) for k, v in retired.items()} if isinstance(retired, dict) else {}
    # A track retired for its rights (QF-33): recorded in the music register, not in rotation.json, which stays the
    # measured set QF-84's music_set.py reproduces.
    for file, record in content_id_register().items():
        if record.get("retired"):
            out.setdefault(file, str(record["retired"]))
    return out


def in_rotation(track: dict[str, Any], retired: dict[str, str] | None = None) -> bool:
    """Approved and not retired by rotation.json."""
    retired = retired_tracks() if retired is None else retired
    return bool(track.get("reviewed")) and track.get("file") not in retired and not generated_music(track)


# ------------------------------------------------------------------ Content ID (QF-33)
# A claim by YouTube Content ID or Meta Rights Manager takes a monetised post's revenue, mutes it or blocks it, and a
# CC BY or CC0 licence does not prevent one: the platforms exclude such music from their reference files, but
# wrongful registrations happen (one library track has a documented claim). data/music/content_id.json records each
# track's basis: licence, source, and whether the track or its composer is registered with a fingerprint service.
# Like rotation.json it is a tracked file no host writes (library.json is rewritten on every host).
CONTENT_ID_UNSAFE = "not cleared for Content ID"
_SAFE_LICENCES = ("cc0", "cc by ", "pdm", "public domain")


def plan_proof(voice_quota: Optional[dict]) -> dict[str, Any]:
    """The ElevenLabs plan as read when a score is generated, kept in the bed's rights record (lander ruling
    2026-12-01): its tier and status, whether it is a paid plan (elevenlabs_paid) and whether the plan table grants
    commercial use (voice_licence.elevenlabs_licence)."""
    from datetime import UTC, datetime

    from .voice_licence import elevenlabs_licence
    quota = voice_quota if isinstance(voice_quota, dict) else {}
    licensed, basis = elevenlabs_licence(quota)
    return {"provider": "elevenlabs", "tier": str(quota.get("tier") or ""), "status": str(quota.get("status") or ""),
            "elevenlabs_paid": elevenlabs_paid(quota), "licensed": bool(licensed), "basis": basis,
            "read_at": datetime.now(UTC).isoformat(timespec="seconds")}


def paid_plan_proof(proof: Any) -> bool:
    """Whether a score's plan proof (plan_proof) shows a paid plan whose terms grant commercial use: the rule both the
    Content ID check (generated_status) and the bed's rights record (audio_provenance.record_bed) read."""
    return isinstance(proof, dict) and proof.get("elevenlabs_paid") is True and proof.get("licensed") is True


def generated_status(track: dict[str, Any], name: str = "a generated score") -> dict[str, Any]:
    """A generated score's Content ID status (lander ruling 2026-12-01, ElevenLabs Music terms Exhibit A): Eleven
    Music made on a paid plan is licensed for online commercial use without attribution, each score is new, and
    neither ElevenLabs nor this project registers it with Content ID, so it is safe; free-plan output (non-commercial,
    terms 1(c)), an unknown plan or a missing plan proof is not."""
    proof = track.get("plan_proof") if isinstance(track.get("plan_proof"), dict) else None
    if paid_plan_proof(proof):
        return {"content_id_safe": True, "registered": "no",
                "basis": f"{name}: Eleven Music on the paid {proof.get('tier')} plan, generated for this video, "
                         "registered nowhere"}
    if not proof:
        why = "no plan proof recorded"
    else:
        why = f"plan {proof.get('tier') or 'unknown'} is not a paid commercial plan ({proof.get('basis') or 'no basis'})"
    return {"content_id_safe": False, "registered": "unknown",
            "basis": f"{name}: generated score, {why} (unknown counts as not safe)"}


def monetised_targets(documentary: bool) -> list[str]:
    """The monetised platforms (config.MONETISED_PLATFORMS) a post of this video can reach: a documentary goes to
    YouTube; a Reel to Facebook and Instagram, and to YouTube as a Short while YOUTUBE_SHORTS is on."""
    from . import config
    reach = ["youtube"] if documentary else ["facebook", "instagram"] + (["youtube"] if config.YOUTUBE_SHORTS else [])
    return [x for x in reach if config.platform_monetised(x)]


def monetised_setting_notice(bot) -> str:
    """Says once (per start) that MONETISED_PLATFORMS holds a name this pipeline does not post to: a log warning and
    an ops notice. Every platform then counts as monetised (config.platform_monetised, fail closed). "" when every
    name is known; never raises."""
    from . import config
    unknown = config.unknown_monetised_platforms()
    if not unknown:
        db = getattr(bot, "db", None)
        if db is not None:   # P-03: the setting names only known platforms now (read at this start)
            from . import notifications
            notifications.resolve(db, "monetised-platforms")
        return ""
    text = (f"MONETISED_PLATFORMS names {', '.join(unknown)}, which is not facebook, instagram or youtube: every "
            "platform counts as monetised until it is corrected in .env (a restart reads it).")
    log.warning(text)
    try:
        from . import notifications
        notifications.say(bot.notify, "⚠️ <b>A platform name in the settings is wrong</b>\n\n"
                          f"MONETISED_PLATFORMS names {', '.join(unknown)}. Until it is put right, every platform "
                          "counts as one that earns money. Correct it, then restart the bot.", group="needs",
                          key="monetised-platforms", matter=", ".join(unknown))
    except Exception as e:  # noqa: BLE001 - a settings notice never stops the daemon
        log.warning("MONETISED_PLATFORMS notice not sent: %s", type(e).__name__)
    return text


def real_run_track(track: dict[str, Any]) -> bool:
    """Whether a real run of this host's Reel can play the library track: any track when no post of a Reel is
    monetised, else only one cleared for Content ID (content_id_status), as select_music picks for a real run. The
    shipped CC BY tracks no register clears are development's only (r4 fixes C: host_state.worth_saying)."""
    return not monetised_targets(False) or content_id_status(track)["content_id_safe"]


def unsafe_library_files(register: dict[str, dict[str, Any]] | None = None) -> list[str]:
    """Library files not recorded as safe from Content ID claims (content_id_status)."""
    register = content_id_register() if register is None else register
    return [t["file"] for t in load_library(available_only=False)
            if not content_id_status(t, register)["content_id_safe"]]


def content_id_path() -> Path:
    return LIBRARY.parent / "content_id.json"


def content_id_register() -> dict[str, dict[str, Any]]:
    """{library file: its Content ID record}; {} when the file is absent or unreadable (then nothing is safe)."""
    try:
        data = json.loads(content_id_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    tracks = data.get("tracks") if isinstance(data, dict) else None
    return {str(k): v for k, v in tracks.items() if isinstance(v, dict)} if isinstance(tracks, dict) else {}


def content_id_status(track: dict[str, Any], register: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """{"content_id_safe": bool, "basis": str, "registered": "yes"|"no"|"unknown"} for a library track (or a bed's
    source record, which carries the track's `file`). Safe only when its record says so AND states, on recorded
    evidence, that it is not registered AND its licence allows commercial use: a record that claims safety with an
    unknown registration is not safe, and a track the register does not list, a generated score and a record
    missing its evidence are unknown, which counts as not safe."""
    register = content_id_register() if register is None else register
    track = track if isinstance(track, dict) else {}
    name = str(track.get("title") or track.get("file") or track.get("provider") or "a music source")
    if generated_music(track) or (track.get("provider") and not track.get("file")):
        return generated_status(track, name)
    record = register.get(str(track.get("file") or ""))
    if not record:
        what = "a track"
        return {"content_id_safe": False, "registered": "unknown",
                "basis": f"{name}: {what} with no Content ID record (unknown counts as not safe)"}
    registered = str(record.get("registered") or "unknown").strip().lower()
    licence = " ".join(str(record.get("licence") or "").split()).lower() + " "
    evidence = str(record.get("registration_basis") or "").strip()
    safe = (record.get("content_id_safe") is True and registered == "no" and bool(evidence)
            and licence.startswith(_SAFE_LICENCES))
    if safe:
        basis = f"{name}: {record.get('licence')}, not registered ({evidence})"
    elif registered == "yes":
        basis = f"{name}: registered with a Content ID or fingerprint service ({evidence or 'no detail recorded'})"
    else:
        basis = f"{name}: Content ID registration {registered} (unknown counts as not safe)"
    return {"content_id_safe": safe, "registered": registered, "basis": basis}


def save_library(tracks: List[Dict[str, Any]]) -> None:
    """This host's library (approvals, downloads, removals): data/host/'s copy, never the tracked data/music/
    library.json (QF-111: production's rewritten copy made the deployer refuse any release that changed it). The
    staged file sits beside the copy it replaces, so the rename never crosses filesystems (CI, 2026-11-02: EXDEV)."""
    from . import host_state
    MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    host_state.write_json(LIBRARY, tracks)


def register_download(track, content):
    """Merge a download without replacing intervening operator decisions."""
    from .source_policy import refuse_blocked
    refuse_blocked(track)   # an excluded source (BBC Sound Effects/RemArc, ...) never enters the library (QF-126)
    if generated_music(track):
        # ElevenLabs Music terms forbid building a music library from generated tracks (catalogue audit 2026-11-14,
        # R4): a score is made for one video, in that run's folder (music_for), and is never kept for reuse.
        raise ValueError("Not accepted: generated music is made per video and is never stored as a library track.")
    with publication_lock(LIBRARY, "music-library"):
        tracks = load_library(available_only=False)
        # Reserve a removed track's place until its Undo expires.
        removed = (json.loads(r.read_text(encoding="utf-8"))["track"] for r in _removals())
        if any(_same_track(t, track) for t in tracks) or any(_same_track(t, track) for t in removed):
            return False
        path = _track_path(track)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            try:
                stream.write(content)
            except BaseException:
                stream.close()
                path.unlink(missing_ok=True)
                raise
        tracks.append(dict(track, review_key=uuid4().hex[:24]))
        try:
            save_library(tracks)
        except BaseException:
            # The audio and its row are admitted together: the file this call created goes, so a retry of the same
            # download is admitted (TG-G3 review: a failed library write left the file, and every retry failed).
            path.unlink(missing_ok=True)
            raise
        return True


def rotation_key(published: dict[str, int], tie: str = ""):
    """Least-published first; equal counts in a stable order that differs from topic to topic (a hash of `tie` and
    the file), so unpublished tracks are not always taken in file-name order."""
    import hashlib
    return lambda t: (int(published.get(t["file"], 0)), hashlib.sha256(f"{tie}|{t['file']}".encode()).hexdigest())


def pick_library_track(mood: str, min_seconds: float = 0, exclude: list[str] | None = None,
                       published: dict[str, int] | None = None, strict: bool = False,
                       tie: str = "") -> dict[str, Any] | None:
    """An approved track in rotation (in_rotation) in the mood, long enough if min_seconds > 0. `strict`: that mood only (the
    pipeline: a track of another mood never fills a set); otherwise any approved track as a fallback. `published`:
    rotate by published uses (rotation_key); without it, by the old `uses` pick count."""
    exclude = set(exclude or [])
    retired = retired_tracks()
    tracks = [t for t in load_library() if in_rotation(t, retired) and t["file"] not in exclude]
    if not tracks:
        return None
    in_mood = [t for t in tracks if t["mood"] == mood]
    pool = in_mood if (in_mood or strict) else tracks
    if not pool:
        return None
    long_enough = [t for t in pool if t["duration_ms"] >= min_seconds * 1000]
    if min_seconds > 0:
        if not long_enough:
            return None
        candidate_pool = long_enough
    else:
        candidate_pool = pool
    if published is not None:
        return min(candidate_pool, key=rotation_key(published, tie))
    return min(candidate_pool, key=lambda t: t.get("uses", 0))  # rotate: least-used first


def pick_documentary_movements(primary_mood: str, num_movements: int = 3, exclude: list[str] | None = None,
                               published: dict[str, int] | None = None, tie: str = "") -> list[dict[str, Any]]:
    """Selects 2-3 distinct complementary movements across documentary acts (e.g. Mysterious -> Epic -> Tense)."""
    exclude = set(exclude or [])
    retired = retired_tracks()
    tracks = [t for t in load_library() if in_rotation(t, retired) and t["file"] not in exclude]
    if not tracks:
        return []
    arc_order = [primary_mood]
    complementary = ["epic", "mysterious", "tense", "melancholic"]
    for c in complementary:
        if c != primary_mood and c not in arc_order:
            arc_order.append(c)

    chosen: List[Dict[str, Any]] = []
    used_files = set(exclude)
    for m in arc_order:
        # each movement in its own mood (strict): a mood without tracks is skipped, never filled by another
        tr = pick_library_track(m, min_seconds=0, exclude=list(used_files), published=published, strict=True, tie=tie)
        if tr:
            chosen.append(tr)
            used_files.add(tr["file"])
        if len(chosen) >= num_movements:
            break
    return chosen


def music_note(music: dict[str, Any]) -> str:
    """The review card's music line: the source and the sound plan's mood, or why the music was held (QF-84: a
    missing mood is shown, never filled in)."""
    record = music.get("mood_record") or {}
    share = record.get("share")
    mood = music.get("mood")
    why = f"{mood}, the sound plan's mood for {round(share * 100)}% of the narration" if mood and share else (mood or "")
    if music.get("source") == "elevenlabs":
        # the score's credit estimate (QF-33 round 3): the card has no cost line, so the music line carries it
        if music.get("reused_from"):
            spent = "; reused from the run it regenerates, no new credits"
        elif isinstance(music.get("credits_estimate"), int):
            spent = f"; about {music['credits_estimate']:,} ElevenLabs credits"
        else:
            spent = ""
        return f"🎵 Music: ElevenLabs score ({why}{spent})"
    skipped = f"; {music['skipped']}" if music.get("skipped") else ""
    if music.get("source") == "library" and music.get("not_cleared"):
        return f"🎵 Music: library music, not cleared for posting ({why}{skipped})"
    if music.get("source") == "library":
        return f"🎵 Music: free library track ({why}{skipped})"
    if music.get("held"):
        return f"🎵 Music held: {music['held']}; synthesized drone used"
    return "🎵 Music: none available; synthesized drone used"


def music_selection_rows(music: dict[str, Any]) -> list[dict[str, Any]]:
    """The library tracks a bed was made from, bound to their bytes, for PipelineDatabase.record_music_selection.
    A generated score or the drone: none (they are not library tracks)."""
    from .credits import sha256_file
    if music.get("source") != "library":
        return []
    rows = []
    for track in music.get("tracks") or []:
        path = Path(track.get("path") or MUSIC_DIR / track["file"])
        rows.append({"file": track["file"], "mood": track.get("mood"),
                     "sha256": sha256_file(path) if path.is_file() else None})
    return rows


def license_name(track: Dict[str, Any]) -> str:
    """Openverse reports e.g. "by" / "4.0"; the proper attribution form is "CC BY 4.0"."""
    lic = track.get("license", "").strip().upper()
    if lic and not lic.startswith("CC") and lic not in ("PDM",):
        lic = "CC " + lic
    return f"{lic} {track.get('license_version', '')}".strip()


# CC BY 4.0 s.3(a)(1)(B): say that the material was modified. Every bed is cut to the narration's length, looped with
# a crossfade and mixed under the voice (audio_engine._loop_with_crossfade, stem_composer), so every music credit
# says so (QF-126; catalogue audit 2026-11-14, R3).
MUSIC_EDITED = "edited: cut, looped and mixed"
_NO_ATTRIBUTION = ("cc0", "pdm", "pd", "public domain", "publicdomain")   # nothing to credit, and never called CC BY


def attribution_licence(track: dict[str, Any]) -> str:
    """The licence a track's credit names ("CC BY 4.0"), "" when it asks for no credit (CC0, public domain). The
    library stores Openverse's form ("by" / "4.0"); a bed's rights record stores the name whole ("CC BY 4.0")."""
    raw = " ".join(str(track.get("license") or "").split())
    low = raw.lower()
    if not low or low.startswith(_NO_ATTRIBUTION):
        return ""
    name = license_name(track)
    version = str(track.get("license_version") or "").strip()
    return raw.upper() if version and low.endswith(version.lower()) else name


def credit_line(track: Dict[str, Any]) -> str:
    """The credit a post carries for a library track whose licence asks for one, complete as CC BY 4.0 s.3(a)(1)
    asks (QF-126): title, author, licence name, the source page, the licence's address, and that it was edited.
    "" for CC0 and public-domain tracks. A missing address prints "Unknown", which the release gate holds
    (credits.credit_reach_problems): a credit is never shortened to fit."""
    licence = attribution_licence(track)
    if not licence:
        return ""
    from .credits import AUTHOR_AT_SOURCE, _credit_url, credit_title, sanitise_credit_text

    # Title and author as the photo credits print theirs (QF-33, as QF-42 for asset_attribution): one line, no "|",
    # no link, address, handle or hashtag of an uploader's, the title capped; the source and licence keep their URL
    # slots. A music line is not read by credit_line_problems, so an uploader's link in a title was posted as it was.
    creator = sanitise_credit_text(track.get("creator")) or AUTHOR_AT_SOURCE
    return " | ".join([f"🎵 Music: “{credit_title(track)}” by {creator}",
                       licence,
                       _credit_url(track.get("source_url")), _credit_url(track.get("license_url")), MUSIC_EDITED])


# ------------------------------------------------------------------ ElevenLabs
def elevenlabs_paid(voice_quota: Optional[dict]) -> bool:
    return bool(voice_quota) and str(voice_quota.get("tier", "free")).lower() not in ("free", "")


# Eleven Music's price in ElevenLabs credits per second of score. ElevenLabs' public API pricing
# (https://elevenlabs.io/pricing/api, read 2026-12-01) prices Eleven Music at $0.15 a minute and v4 text to speech at
# $0.08 per 1,000 characters, and each self-serve plan includes music minutes in that ratio (Starter 40 minutes against
# 75,000 v4 characters, Creator 147 against 275,000): a minute of score costs about 1,875 credits, the characters of
# 1,875 narrated (1 credit per character).
MUSIC_CREDITS_PER_SECOND = 1875 / 60


def score_seconds(seconds: float) -> float:
    """The length a score is asked for (ElevenLabs Music takes 10 s to 10 min)."""
    return min(600.0, max(10.0, float(seconds)))


def music_credit_estimate(seconds: float) -> int:
    """The credits a score asked for `seconds` costs (MUSIC_CREDITS_PER_SECOND), rounded up."""
    import math
    return math.ceil(score_seconds(seconds) * MUSIC_CREDITS_PER_SECOND)


def score_headroom(voice_quota: Optional[dict], seconds: float) -> tuple[bool, str]:
    """(True, "") when the plan's remaining credits cover a score of `seconds` plus the voice's reserve
    (config.ELEVENLABS_VOICE_RESERVE_CREDITS, QF-33 round 3), so music never starves a later run's narration; else
    (False, why, in words for the review card). Remaining credits that cannot be read count as too few."""
    from . import config
    quota = voice_quota if isinstance(voice_quota, dict) else {}
    need, reserve = music_credit_estimate(seconds), config.ELEVENLABS_VOICE_RESERVE_CREDITS
    try:
        left = int(quota["limit"]) - int(quota.get("used") or 0)
    except (KeyError, TypeError, ValueError):
        return False, "no ElevenLabs score: the plan's remaining credits could not be read"
    if left >= need + reserve:
        return True, ""
    return False, (f"no ElevenLabs score: {max(0, left):,} credits left, a score needs about {need:,} "
                   f"and {reserve:,} are kept for the voice")


def _record_music_usage(item: str, credits_est: int) -> None:
    """Record ElevenLabs Music credits and cost into media_usage (outside the media monthly cap)."""
    try:
        from .db import PipelineDatabase
        from .run_cost import music_cost_usd

        PipelineDatabase().record_media_usage(
            "elevenlabs-music",
            item,
            music_cost_usd(credits_est),
            stage="media",
            units=int(credits_est),
        )
    except Exception as e:
        log.warning("Could not record music usage: %s", e)


def generate_elevenlabs(mood: str, seconds: float, out_path: Path) -> Path:
    resp = requests.post(
        "https://api.elevenlabs.io/v1/music",
        params={"output_format": "mp3_44100_192"},
        headers={"xi-api-key": ELEVENLABS_API_KEY, "Content-Type": "application/json"},
        json={"prompt": MOOD_PROMPTS[mood], "music_length_ms": int(score_seconds(seconds) * 1000),
              "force_instrumental": True},
        timeout=300,
    )
    resp.raise_for_status()
    out_path.write_bytes(resp.content)
    return out_path


def music_for(payload: Dict[str, Any], seconds: float, work_dir: Path, voice_quota: Optional[dict],
              is_documentary: bool = False, exclude: list[str] | None = None,
              mood_record: dict[str, Any] | None = None,
              published: dict[str, int] | None = None, dry_run: bool = False,
              previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Returns {"path": Path|None, "paths": list[Path]|None, "source": "elevenlabs"|"library"|"none", "mood": str|None,
    "mood_record": dict, "credit": str, "file": str, "held": str (why there is no music; absent when there is)}; a
    score adds "plan_proof" and "credits_estimate" (0 when reused), a dry run's library pick for a monetised target
    "not_cleared" when a track is not cleared for Content ID, and "skipped" says why no score was made.
    `exclude`: library files not to use (a Regenerate for "Music / sound" must not get the same track).
    `mood_record`: the sound plan's mood (sound_plan.dominant_mood); the pipeline always passes it. A record without a
    mood holds the music: no library track or score, the drone, and `held` says why (for the review card). Without a
    record (scripts) the script is classified (choose_mood), with no default either.
    `published`: published uses per library file (PipelineDatabase.music_published_uses), the rotation's count. Nothing
    here counts a use.
    `dry_run`: the run's own dry flag (QF-33 round 3). A dry run keeps the selection it had before the Content ID rule
    (representative music for development and freeze renders; the gate there is needs_review), marked on the card; a
    real run reaching a monetised platform never gets a track not cleared.
    `previous`: given for a regeneration that is not about the sound ({} when unreadable): the music selection of the
    run it replaces. Its Eleven Music score is reused (same mood, paid plan proof) and no new score is bought; only
    Regenerate > Music / sound (previous None) may spend again.
    """
    if mood_record is None:
        mood = choose_mood(payload)
        mood_record = {"mood": mood, "reason": "" if mood else "the script could not be classified",
                       "source": "classifier"}
    mood = mood_record.get("mood")
    if mood not in MOODS:
        reason = mood_record.get("reason") or f"the mood {mood!r} has no music set"
        log.warning("Music held: no mood (%s); using the synthesized drone.", reason)
        return {"path": None, "paths": None, "source": "none", "mood": None, "mood_record": mood_record, "credit": "",
                "file": "", "held": f"no mood ({reason})"}
    published = published or {}
    tie = str(payload.get("topic_id") or payload.get("title") or "")
    # QF-33 (lander rulings 2026-12-01): a real run whose video reaches a monetised platform gets only music recorded
    # as safe from Content ID claims: Eleven Music on a paid plan, then a library track cleared in the music register,
    # then the synthesized drone, said in one line on the review card. A track not cleared is never picked for it.
    targets = monetised_targets(is_documentary)
    safe_only = bool(targets) and not dry_run
    unsafe = set(unsafe_library_files()) if targets else set()
    exclude = list(exclude or []) + (sorted(unsafe) if safe_only else [])
    skipped: list[str] = []

    def eleven_allowed() -> bool:
        if not (is_configured(ELEVENLABS_API_KEY) and elevenlabs_paid(voice_quota)):
            return False
        if previous is not None:
            skipped.append("no new ElevenLabs score: this regeneration is not about the sound "
                           "(New version > Music / sound makes one)")
            return False
        ok, why = score_headroom(voice_quota, seconds + 1)
        if not ok:
            skipped.append(why)
        return ok

    can_eleven = eleven_allowed()

    def library():
        if is_documentary and not can_eleven:
            movements = pick_documentary_movements(mood, num_movements=3, exclude=exclude, published=published, tie=tie)
            if movements:
                paths = [MUSIC_DIR / t["file"] for t in movements]
                credits = [credit_line(t) for t in movements if credit_line(t)]
                log.info("Music: documentary multi-movement suite (%d tracks: %s).",
                         len(movements), ", ".join(t["mood"] for t in movements))
                return {"path": paths[0], "paths": paths, "source": "library", "mood": mood, "mood_record": mood_record,
                        "credit": " \n".join(credits), "file": movements[0]["file"],
                        "tracks": [{**t, "path": str(MUSIC_DIR / t["file"])} for t in movements]}
        track = pick_library_track(mood, seconds, exclude=exclude, published=published, strict=True, tie=tie)
        if not track and not can_eleven:
            track = pick_library_track(mood, 0, exclude=exclude, published=published, strict=True, tie=tie)
        if track:
            log.info("Music: library track '%s' (%s, %d published use(s)).", track["title"], track["mood"],
                     published.get(track["file"], 0))
            return {"path": MUSIC_DIR / track["file"], "paths": [MUSIC_DIR / track["file"]], "source": "library",
                    "mood": mood, "mood_record": mood_record,
                    "credit": credit_line(track), "file": track["file"],
                    "tracks": [{**track, "path": str(MUSIC_DIR / track["file"])}]}
        return None

    def reused():
        prev = previous if isinstance(previous, dict) else {}
        made = Path(str(prev.get("path") or ""))
        if not (prev.get("source") == "elevenlabs" and prev.get("mood") == mood and prev.get("path")
                and paid_plan_proof(prev.get("plan_proof")) and made.is_file()):
            return None
        out = work_dir / GENERATED_FILE
        try:
            if made.resolve() != out.resolve():
                import shutil
                shutil.copy2(made, out)
        except OSError as e:
            log.warning("The previous ElevenLabs score could not be reused (%s).", e)
            return None
        log.info("Music: ElevenLabs score reused from the run this regenerates (%s).", mood)
        return {"path": out, "paths": [out], "source": "elevenlabs", "mood": mood, "mood_record": mood_record,
                "credit": "", "file": "", "plan_proof": prev["plan_proof"], "credits_estimate": 0,
                "reused_from": str(made)}

    def elevenlabs():
        if not can_eleven:
            return None
        try:
            path = generate_elevenlabs(mood, seconds + 1, work_dir / GENERATED_FILE)
            log.info("Music: ElevenLabs score (%s).", mood)
            credits_est = music_credit_estimate(seconds + 1)
            _record_music_usage(Path(path).name, credits_est)
            return {"path": path, "paths": [path], "source": "elevenlabs", "mood": mood, "mood_record": mood_record,
                    "credit": "", "file": "", "plan_proof": plan_proof(voice_quota),
                    "credits_estimate": credits_est}
        except (requests.RequestException, OSError) as e:
            log.warning("ElevenLabs Music failed (%s).", e)
            return None

    # Eleven Music first when preferred, or for a real run reaching a monetised platform (the ruled order).
    order = (elevenlabs, library) if (MUSIC_PREFER == "elevenlabs" or safe_only) else (library, elevenlabs)
    for option in (reused, *order):
        result = option()
        if result:
            if skipped and result["source"] != "elevenlabs":
                result["skipped"] = skipped[0]
            if result["source"] == "library" and any(t.get("file") in unsafe for t in result.get("tracks") or []):
                result["not_cleared"] = True     # a dry run only: a real one excludes these tracks
            return result
    if targets:
        held = f"no {mood} music cleared for Content ID on monetised {', '.join(targets)}"
    else:
        held = f"no approved {mood} track"
    if skipped:
        held = f"{skipped[0]}; {held}"
    log.info("Music: %s; using the synthesized drone.", held)
    return {"path": None, "paths": None, "source": "none", "mood": mood, "mood_record": mood_record, "credit": "",
            "file": "", "held": held}


# ------------------------------------------------------------------ review
def track_key(track: Dict[str, Any]) -> str:
    """A review key belongs to one admission to the library. Old rows have path-derived keys."""
    import hashlib
    return track.get("review_key") or hashlib.sha256(track["file"].encode("utf-8")).hexdigest()[:24]


def pending_tracks() -> List[Dict[str, Any]]:
    return [t for t in load_library() if not t.get("reviewed")]


def review_queue() -> list[dict[str, Any]]:
    """The tracks waiting for review, each with its own persisted review key: a row from before review keys gets
    one here, under the library lock, before its card is shown (TG-G3 review: two rows with the same file had one
    path-derived key, and Keep on the second card approved the first)."""
    if not any(not t.get("reviewed") and not t.get("review_key") for t in load_library()):
        return pending_tracks()
    with publication_lock(LIBRARY, "music-library", wait=3):
        tracks = load_library(available_only=False)
        for track in tracks:
            if not track.get("reviewed") and not track.get("review_key"):
                track["review_key"] = uuid4().hex[:24]
        save_library(tracks)
    return pending_tracks()


def card_digest(track: dict[str, Any]) -> str:
    """What a review card shows and plays: the audio's bytes and the rights and facts on the card. A decision names
    it, and is refused when the track differs now (TG-G3 review: Keep approved a different file put at the same
    path, and a file that was gone)."""
    import hashlib
    from .credits import sha256_file
    audio = sha256_file(_track_path(track))
    if not audio:
        return ""
    shown = [audio, track.get("title"), track.get("creator"), license_name(track), track.get("source_url"),
             track.get("mood"), track.get("duration_ms"), content_id_status(track)["content_id_safe"]]
    return hashlib.sha256(json.dumps(shown, sort_keys=True, default=str).encode()).hexdigest()[:12]


def decision_key(track: dict[str, Any]) -> str:
    """The Keep and Remove buttons' key: the admission's review key and the card's digest (under 64 bytes)."""
    return f"{track_key(track)}.{card_digest(track)}"


def _track_path(track: dict) -> Path:
    path = MUSIC_DIR / track["file"]
    if MUSIC_DIR.resolve() not in path.resolve().parents:
        raise ValueError("Invalid music destination")
    return path


def _same_track(left: dict, right: dict) -> bool:
    return ((MUSIC_DIR / left["file"]).resolve() == (MUSIC_DIR / right["file"]).resolve() or
            bool(right.get("source_url") and left.get("source_url") == right["source_url"]))


def _removals() -> list[Path]:
    """Live Undo receipts, newest first. Call under the library lock to prune expired audio."""
    live = []
    for receipt in (MUSIC_DIR / ".removed").glob("*.json"):
        deadline, _, _ = receipt.stem.partition("-")
        if not deadline.isdecimal():
            continue
        if int(deadline) <= time.time() * 1000:
            receipt.with_suffix(".audio").unlink(missing_ok=True)
            receipt.unlink(missing_ok=True)
        else:
            live.append(receipt)
    return sorted(live, key=lambda r: r.stat().st_mtime_ns, reverse=True)


def latest_track_removal() -> tuple[str, str] | None:
    if (MUSIC_DIR / ".removed").is_dir():
        with publication_lock(LIBRARY, "music-library", wait=3):
            receipts = _removals()
            if receipts:
                receipt = receipts[0]
                return receipt.stem, json.loads(receipt.read_text(encoding="utf-8"))["track"]["title"]
    return None


def review_track(key: str, *, keep: bool) -> tuple[str, str | None]:
    """Apply a decision only to a pending row under the same lock as downloads and Undo, and only to the track its
    card showed and played: `key` is decision_key() (review key, then the card's digest)."""
    from .atomic_files import write_json
    from .credits import sha256_file
    key, _, shown = key.partition(".")
    with publication_lock(LIBRARY, "music-library", wait=3):
        tracks = load_library(available_only=False)
        matches = [t for t in tracks if track_key(t) == key]
        if not matches:
            return "That track is no longer waiting for review.", None
        if len(matches) > 1:
            return ("Two library entries share this card; nothing was decided. "
                    "Each has its own card now: decide it below."), None
        track = matches[0]
        if track.get("reviewed"):
            return f"Already kept “{track['title']}”.", None
        current = card_digest(track)
        if not current:
            return f"The audio of “{track['title']}” is unavailable; nothing was decided.", None
        if not shown or shown != current:
            return (f"“{track['title']}” changed since its card was shown; nothing was decided. "
                    "Its current card is below."), None
        if keep:
            track["reviewed"] = True
            save_library(tracks)
            return f"Kept “{track['title']}” ({track['mood']}).", None

        if any(t is not track and _same_track(t, track) for t in tracks):
            return "Two library entries share this track. Its audio was kept.", None
        _removals()
        source = _track_path(track)
        digest = sha256_file(source)
        if not digest:
            return "This track’s audio is unavailable.", None
        token = f"{round((time.time() + REMOVE_UNDO_MINUTES * 60) * 1000)}-{uuid4().hex[:16]}"
        receipt = MUSIC_DIR / ".removed" / f"{token}.json"
        index = tracks.index(track)
        write_json(receipt, {"track": track, "index": index, "sha256": digest})
        try:
            save_library(tracks[:index] + tracks[index + 1:])
        except Exception:
            receipt.unlink()
            raise
        try:
            source.rename(receipt.with_suffix(".audio"))
        except OSError:
            save_library(tracks)
            receipt.unlink()
            raise
        return f"Removed “{track['title']}”.", token


def approve_track(key: str) -> str:
    return review_track(key, keep=True)[0]


def remove_track(key: str) -> str:
    return review_track(key, keep=False)[0]


def undo_track_removal(token: str) -> str:
    from .credits import sha256_file
    with publication_lock(LIBRARY, "music-library", wait=3):
        receipt = next((r for r in _removals() if r.stem == token), None)
        if receipt is None:
            return "This Undo is no longer available."
        saved = json.loads(receipt.read_text(encoding="utf-8"))
        track = saved["track"]
        path = _track_path(track)
        tracks = load_library(available_only=False)
        if any(_same_track(t, track) for t in tracks):
            return "A track already occupies this place in the library."
        audio = receipt.with_suffix(".audio")
        archived = audio.is_file()
        # A restart between moving the audio and writing the library can leave it at the restore path.
        if sha256_file(audio if archived else path) != saved["sha256"]:
            return "The saved audio changed or is unavailable."
        if archived:
            if path.exists():
                return "A different file occupies this track’s place."
            path.parent.mkdir(parents=True, exist_ok=True)
            audio.rename(path)
        tracks.insert(saved["index"], dict(track, review_key=uuid4().hex[:24]))
        try:
            save_library(tracks)
        except Exception:
            if archived:
                path.rename(audio)
            raise
        receipt.unlink()
        return f"Restored “{track['title']}” to review."


def review_caption(track: Dict[str, Any], remaining: int) -> str:
    import html
    lic = license_name(track)
    import re
    title = re.sub(r"\.(mp3|wav|ogg|flac|m4a)$", "", track["title"], flags=re.I).replace("_", " ")
    return (f"🎵 <b>{html.escape(title)}</b> by {html.escape(track['creator'])}\n"
            f"Mood: {html.escape(track['mood'])} · {track['duration_ms'] // 1000}s · {html.escape(lic)}\n"
            f"{html.escape(track.get('source_url', ''))}\n"
            f"{'✅ Content ID: cleared in the music register' if content_id_status(track)['content_id_safe'] else '⚠️ Content ID: no clearance recorded in the music register'}\n\n"
            f"{remaining} {'track' if remaining == 1 else 'tracks'} left to review. Keep it if it would sit well under a documentary voice.")
