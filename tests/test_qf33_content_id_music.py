"""QF-33 (project review 2026-11-05, "Monetization and policy"): music safe from Content ID claims.

Every library track carries a Content ID record (data/music/content_id.json): its licence, source and whether it
or its composer is registered with a fingerprint service, with `content_id_safe` and its basis. Unknown counts as
not safe. The release gate fails a Reel or Short whose music is not safe when it posts to a monetised platform
(config.MONETISED_PLATFORMS) and says why on the review card. A CC BY music credit prints its title and author as
the photo credits do (sanitised, capped). No network: every record here is local."""
import json
from pathlib import Path

import pytest

from src import config, music, release

ROOT = Path(__file__).resolve().parents[1]
REGISTER = json.loads((ROOT / "data/music/content_id.json").read_text(encoding="utf-8"))
LIBRARY = json.loads((ROOT / "data/music/library.json").read_text(encoding="utf-8"))
RETIRED = json.loads((ROOT / "data/music/rotation.json").read_text(encoding="utf-8"))["retired"]


# ---------------------------------------------------------------- the register

def test_every_library_track_has_a_content_id_record_with_its_basis():
    tracks = REGISTER["tracks"]
    assert {t["file"] for t in LIBRARY} <= set(tracks)
    for file, record in tracks.items():
        for field in ("licence", "source", "source_url", "registered", "registration_basis", "content_id_safe", "basis"):
            assert record.get(field) not in (None, ""), (file, field)
        assert record["registered"] in ("yes", "no", "unknown"), file
        if record["registered"] != "no":
            assert record["content_id_safe"] is False, file   # unknown counts as not safe


def test_each_rotating_track_was_audited():
    rotating = [t["file"] for t in LIBRARY if t.get("reviewed") and t["file"] not in RETIRED]
    assert len(rotating) == 12
    assert all(REGISTER["tracks"][f]["scope"].startswith("rotation") for f in rotating)


def _register(monkeypatch, tmp_path, tracks):
    path = tmp_path / "content_id.json"
    path.write_text(json.dumps({"tracks": tracks}), encoding="utf-8")
    monkeypatch.setattr(music, "content_id_path", lambda: path)


SAFE = {"licence": "CC0 1.0", "source": "freesound", "source_url": "https://example.org/1", "registered": "no",
        "registration_basis": "no match on a private test upload, 2026-11-30", "content_id_safe": True, "basis": "x"}


@pytest.mark.parametrize("change,safe", [
    ({}, True),
    ({"registered": "unknown"}, False),            # the record claims safe, but the registration is unknown
    ({"registered": "yes"}, False),
    ({"registration_basis": ""}, False),           # no evidence recorded
    ({"content_id_safe": False}, False),
    ({"licence": "CC BY-NC 4.0"}, False),          # a licence without commercial use
])
def test_safe_only_when_not_registered_on_recorded_evidence(monkeypatch, tmp_path, change, safe):
    _register(monkeypatch, tmp_path, {"m/a.mp3": {**SAFE, **change}})
    assert music.content_id_status({"file": "m/a.mp3", "title": "A"})["content_id_safe"] is safe


def test_a_track_with_no_record_and_a_missing_register_are_not_safe(monkeypatch, tmp_path):
    _register(monkeypatch, tmp_path, {})
    status = music.content_id_status({"file": "m/new.mp3", "title": "New"})
    assert status["content_id_safe"] is False and "unknown counts as not safe" in status["basis"]
    monkeypatch.setattr(music, "content_id_path", lambda: tmp_path / "absent.json")
    assert music.content_id_status({"file": "m/new.mp3"})["content_id_safe"] is False


def test_the_music_review_says_a_track_is_not_cleared(monkeypatch, tmp_path):
    _register(monkeypatch, tmp_path, {})
    track = {"file": "m/new.mp3", "title": "New", "creator": "c", "mood": "tense", "duration_ms": 60000,
             "license": "by", "license_version": "4.0", "source_url": "https://example.org/2"}
    assert "Content ID: no clearance recorded" in music.review_caption(track, 1)


# ---------------------------------------------------------------- the release gate

def _bed(tmp_path, sources, origin="library"):
    bed = tmp_path / "bed.mp3"
    bed.write_bytes(b"0")
    (tmp_path / "bed.mp3.rights.json").write_text(json.dumps({"origin": origin, "sources": sources}), encoding="utf-8")
    return {"ambient_bed": {"path": str(bed)}}


TRACK = {"file": "m/a.mp3", "title": "A Track", "creator": "Someone", "license": "CC BY 4.0"}


@pytest.fixture
def monetised(monkeypatch):
    monkeypatch.setattr(config, "MONETISED_PLATFORMS", frozenset({"facebook", "instagram", "youtube"}))
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True)


def test_a_reel_whose_music_is_unknown_is_held_on_monetised_platforms(monkeypatch, tmp_path, monetised):
    _register(monkeypatch, tmp_path, {"m/a.mp3": {**SAFE, "registered": "unknown", "content_id_safe": False}})
    check = release.music_content_id_check(_bed(tmp_path, [TRACK]), tmp_path)
    assert check["status"] == "needs_review"
    assert "facebook, instagram, youtube" in check["detail"][0] and "A Track" in check["detail"][0]
    # the review card's reason, in plain words
    reasons = release.plain_block_reasons({"checks": [check]})
    assert reasons and reasons[0].startswith("Music Content ID: Not cleared for Content ID on monetised")


def test_a_reel_whose_music_is_registered_is_held(monkeypatch, tmp_path, monetised):
    _register(monkeypatch, tmp_path, {"m/a.mp3": {**SAFE, "registered": "yes", "content_id_safe": False,
                                                  "registration_basis": "claimed by a fingerprint"}})
    check = release.music_content_id_check(_bed(tmp_path, [TRACK]), tmp_path)
    assert check["status"] == "needs_review" and "registered" in check["detail"][0]


def test_safe_music_and_the_drone_pass(monkeypatch, tmp_path, monetised):
    _register(monkeypatch, tmp_path, {"m/a.mp3": SAFE})
    assert release.music_content_id_check(_bed(tmp_path, [TRACK]), tmp_path)["status"] == "pass"
    assert release.music_content_id_check(_bed(tmp_path, [], origin="none"), tmp_path)["status"] == "pass"


PAID = {"provider": "elevenlabs", "tier": "creator", "status": "active", "elevenlabs_paid": True, "licensed": True}


@pytest.mark.parametrize("proof,status", [
    (PAID, "pass"),                                                                  # paid plan, its proof recorded
    ({**PAID, "tier": "free", "elevenlabs_paid": False, "licensed": False}, "needs_review"),   # free: non-commercial
    ({**PAID, "tier": "", "elevenlabs_paid": True, "licensed": False}, "needs_review"),       # plan unknown
    (None, "needs_review"),                                                          # no plan proof recorded
])
def test_eleven_music_is_safe_only_on_a_paid_plan_with_its_proof(monkeypatch, tmp_path, monetised, proof, status):
    """Lander ruling 2026-12-01 (ElevenLabs Music terms, Exhibit A; terms of use 1(c))."""
    _register(monkeypatch, tmp_path, {})
    source = {"path": "x.mp3", "sha256": "0", "provider": "elevenlabs", **({"plan_proof": proof} if proof else {})}
    assert release.music_content_id_check(_bed(tmp_path, [source], origin="elevenlabs"), tmp_path)["status"] == status


def test_a_missing_bed_record_is_held(monkeypatch, tmp_path, monetised):
    _register(monkeypatch, tmp_path, {})
    gen = _bed(tmp_path, [{"path": "x.mp3", "sha256": "0", "provider": "elevenlabs", "plan_proof": PAID}],
               origin="elevenlabs")
    (tmp_path / "bed.mp3.rights.json").unlink()
    assert release.music_content_id_check(gen, tmp_path / "elsewhere")["status"] == "needs_review"


def test_the_bed_record_keeps_the_scores_plan_proof(tmp_path):
    from src.audio_provenance import record_bed
    score, bed = tmp_path / "score.mp3", tmp_path / "bed.mp3"
    score.write_bytes(b"s")
    bed.write_bytes(b"b")
    proof = music.plan_proof({"tier": "creator", "status": "active"})
    assert proof["elevenlabs_paid"] is True and proof["licensed"] is True
    record = record_bed(bed, {"source": "elevenlabs", "path": score, "plan_proof": proof})
    assert record["sources"][0]["plan_proof"] == proof
    assert record["rights_status"] == "verified"                    # review R2-1: the music rights check reads this
    assert music.content_id_status(record["sources"][0])["content_id_safe"] is True
    assert music.plan_proof({"tier": "free"})["licensed"] is False


def test_the_hold_blocks_a_real_post_but_not_a_dry_run(monkeypatch, tmp_path, monetised):
    """Review F2: a dry run (development) keeps its simulate; a real post is blocked."""
    _register(monkeypatch, tmp_path, {})
    report = {"checks": [release.music_content_id_check(_bed(tmp_path, [TRACK]), tmp_path)]}
    assert release.blocking_checks(report, dry_run=True) == []
    assert [c["name"] for c in release.blocking_checks(report, dry_run=False)] == ["music_content_id"]


def test_no_monetised_platform_reached_means_no_hold(monkeypatch, tmp_path):
    _register(monkeypatch, tmp_path, {})
    monkeypatch.setattr(config, "MONETISED_PLATFORMS", frozenset({"youtube"}))
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False)       # a Reel then reaches Facebook and Instagram only
    assert release.music_content_id_check(_bed(tmp_path, [TRACK]), tmp_path)["status"] == "pass"
    assert release.music_content_id_check(_bed(tmp_path, [TRACK]), tmp_path, deep_dive=True)["status"] == "needs_review"


def test_the_shipped_default_monetises_every_video_platform():
    source = (ROOT / "src/config.py").read_text(encoding="utf-8")
    assert 'os.getenv("MONETISED_PLATFORMS", "facebook,instagram,youtube")' in source
    assert "MONETISED_PLATFORMS=facebook,instagram,youtube" in (ROOT / ".env.example").read_text(encoding="utf-8")


def test_the_gate_runs_the_check_on_every_video():
    source = (ROOT / "src/release.py").read_text(encoding="utf-8")
    assert "checks.append(music_content_id_check(data, master.parent" in source


def test_each_rotating_track_is_held_today(monkeypatch, tmp_path, monetised):
    """The real register: every rotating track is unknown or registered, so a Reel with any of them is held."""
    rotating = [t for t in LIBRARY if t.get("reviewed") and t["file"] not in RETIRED]
    held = [release.music_content_id_check(_bed(tmp_path, [t]), tmp_path)["status"] for t in rotating]
    assert held == ["needs_review"] * len(rotating)


# ---------------------------------------------------------------- the CC BY credit line

def test_a_music_credit_prints_title_and_author_as_the_photo_credits_do():
    track = {"title": "Dark Bed #3 www.uploader.example.com @uploader", "creator": "Name https://x.example.org/me",
             "license": "by", "license_version": "4.0", "source_url": "https://freesound.org/s/1",
             "license_url": "https://creativecommons.org/licenses/by/4.0/"}
    line = music.credit_line(track)
    assert line == ("🎵 Music: “Dark Bed 3” by Name | CC BY 4.0 | https://freesound.org/s/1 | "
                    "https://creativecommons.org/licenses/by/4.0/ | " + music.MUSIC_EDITED)


def test_every_rotating_cc_by_track_keeps_its_credit_line():
    for t in LIBRARY:
        if t.get("reviewed") and t["file"] not in RETIRED and music.attribution_licence(t):
            line = music.credit_line(t)
            assert t["title"] in line and t["source_url"] in line and t["license_url"] in line, t["file"]


# ---------------------------------------------------------------- selection (lander ruling 2026-12-01)

@pytest.fixture
def lib(tmp_path, monkeypatch):
    """Two approved tracks per mood (silent audio), one cleared for Content ID in the music register."""
    import numpy as np
    import soundfile as sf
    monkeypatch.setattr(music, "MUSIC_DIR", tmp_path)
    monkeypatch.setattr(music, "LIBRARY", tmp_path / "library.json")
    tracks = []
    for mood in music.MOODS:
        (tmp_path / mood).mkdir()
        for i in range(2):
            name = f"{mood}/{mood}_{i}.wav"
            sf.write(str(tmp_path / name), np.zeros((4800, 2), np.float32), 48000)
            tracks.append({"file": name, "title": f"{mood} {i}", "creator": "A", "license": "cc0", "mood": mood,
                           "duration_ms": 120_000, "reviewed": True, "uses": 0})
    music.save_library(tracks)
    (tmp_path / "content_id.json").write_text(json.dumps({"tracks": {
        "tense/tense_1.wav": {**SAFE, "licence": "CC0 1.0"},
        "epic/epic_0.wav": {**SAFE, "registered": "unknown", "content_id_safe": False}}}), encoding="utf-8")
    return tmp_path


MOOD = {"mood": "tense", "reason": ""}


def test_selection_never_picks_an_unsafe_track_for_a_monetised_target(lib, monetised):
    picks = {music.music_for({"topic_id": f"t{i}"}, 45, lib, {"tier": "free"}, mood_record=MOOD)["file"]
             for i in range(30)}
    assert picks == {"tense/tense_1.wav"}                              # tense_0 is not cleared


def test_with_no_safe_track_the_drone_plays_and_the_card_says_why_in_one_line(lib, monetised):
    chosen = music.music_for({"topic_id": "t"}, 45, lib, {"tier": "free"}, mood_record={"mood": "epic", "reason": ""})
    assert chosen["source"] == "none" and chosen["path"] is None
    note = music.music_note(chosen)
    assert len(note.splitlines()) == 1 and note == ("🎵 Music held: no epic music cleared for Content ID on monetised facebook, "
                                         "instagram, youtube; synthesized drone used")


def test_without_a_monetised_target_the_rotation_is_unchanged(lib):
    picks = {music.music_for({"topic_id": f"t{i}"}, 45, lib, {"tier": "free"}, mood_record=MOOD)["file"]
             for i in range(30)}
    assert picks == {"tense/tense_0.wav", "tense/tense_1.wav"}


# A paid plan as voice_quota reads it, with room for a score and the voice's reserve (QF-33 round 3).
PAID_QUOTA = {"tier": "creator", "status": "active", "limit": 100_000, "used": 10_000}


def _eleven(monkeypatch, made=None):
    """ElevenLabs configured and stubbed: a "score" is a short silent file; no network."""
    import numpy as np
    import soundfile as sf
    monkeypatch.setattr(music, "ELEVENLABS_API_KEY", "k" * 30)
    made = [] if made is None else made

    def generate(mood, seconds, out):
        made.append(seconds)
        sf.write(str(out), np.zeros((4800, 2), np.float32), 48000, format="WAV")
        return out
    monkeypatch.setattr(music, "generate_elevenlabs", generate)
    return made


def test_paid_eleven_music_comes_first_for_a_monetised_target(lib, monetised, monkeypatch):
    made = _eleven(monkeypatch)
    chosen = music.music_for({"topic_id": "t"}, 45, lib, PAID_QUOTA, mood_record=MOOD)
    assert made and chosen["source"] == "elevenlabs" and chosen["plan_proof"]["licensed"] is True


# ---------------------------------------------------------------- round 3: R2-1 and R2-4 (the integration path)

def _shipped_default():
    """MONETISED_PLATFORMS as config.py reads it with no setting in .env (its os.getenv default)."""
    import re
    default = re.search(r'os\.getenv\("MONETISED_PLATFORMS", "([^"]*)"\)',
                        (ROOT / "src/config.py").read_text(encoding="utf-8")).group(1)
    return frozenset(x.strip().lower() for x in default.split(",") if x.strip())


def _release_run(run_dir, bed, caption="A caption."):
    """A run folder as a render leaves it, enough for the release report's rights checks: a provenance ledger naming
    the bed, a master file (not a video: the media checks fail on their own; the music checks are the ones read)."""
    from src.credits import sha256_file
    master = run_dir / "master.mp4"
    master.write_bytes(b"not a video")
    ledger = {"status": "recorded", "issues": [], "master_video": {"path": master.name, "sha256": sha256_file(master)},
              "assets_count": 0, "assets": [], "ambient_bed": {"path": str(bed), "sha256": sha256_file(bed)}}
    (run_dir / "provenance.json").write_text(json.dumps(ledger), encoding="utf-8")
    return {"run_id": run_dir.name, "topic_id": "t1", "master_video_path": str(master),
            "script_payload": {"caption": caption}}


def _music_checks(report):
    return {c["name"]: c["status"] for c in report["checks"] if c["name"] in ("ambient_bed_rights", "music_content_id")}


def test_a_paid_eleven_bed_passes_music_rights_and_content_id_under_the_shipped_default(lib, monkeypatch):
    """Review R2-1/R2-4: music_for -> record_bed -> write_release_report under the shipped MONETISED_PLATFORMS default,
    ElevenLabs stubbed. The score made on a paid plan passes the music rights check AND the Content ID check, so a real
    run is not held at "Music rights"."""
    from src.audio_provenance import inspect_audio_rights, record_bed
    from src.release import write_release_report
    monkeypatch.setattr(config, "MONETISED_PLATFORMS", _shipped_default())
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", True)
    _eleven(monkeypatch)
    run_dir = lib / "run_paid"
    run_dir.mkdir()
    chosen = music.music_for({"topic_id": "t"}, 45, run_dir, PAID_QUOTA, mood_record=MOOD)
    assert chosen["source"] == "elevenlabs"
    bed = run_dir / "ambient_bed.wav"
    bed.write_bytes(b"a mixed bed")
    record = record_bed(bed, chosen)
    assert record["rights_status"] == "verified" and record["sources"][0]["rights_status"] == "verified"
    assert inspect_audio_rights(bed, "music", "A caption.")[0] is True
    assert _music_checks(write_release_report(_release_run(run_dir, bed))) == {
        "ambient_bed_rights": "pass", "music_content_id": "pass"}


@pytest.mark.parametrize("proof", ["free", "unknown", None])
def test_a_score_without_a_paid_plan_proof_is_held_at_both_music_checks(lib, monkeypatch, proof):
    """Free-plan output (non-commercial), a plan the table does not license, or no plan proof: needs_review at the
    music rights check and at the Content ID check, so a real post is blocked."""
    from src.audio_provenance import inspect_audio_rights, record_bed
    from src.release import write_release_report
    monkeypatch.setattr(config, "MONETISED_PLATFORMS", _shipped_default())
    run_dir = lib / f"run_{proof}"
    run_dir.mkdir()
    score, bed = run_dir / music.GENERATED_FILE, run_dir / "ambient_bed.wav"
    score.write_bytes(b"score")
    bed.write_bytes(b"a mixed bed")
    quota = {"free": {"tier": "free", "status": "free"}, "unknown": {"tier": "", "status": ""}}.get(proof)
    chosen = {"source": "elevenlabs", "path": score, **({"plan_proof": music.plan_proof(quota)} if quota else {})}
    record = record_bed(bed, chosen)
    assert record["rights_status"] == "unverified"
    assert inspect_audio_rights(bed, "music", "A caption.")[0] is False
    assert _music_checks(write_release_report(_release_run(run_dir, bed))) == {
        "ambient_bed_rights": "needs_review", "music_content_id": "needs_review"}


def test_a_paid_proof_without_the_scores_hash_is_not_verified(tmp_path):
    from src.audio_provenance import record_bed
    bed = tmp_path / "bed.wav"
    bed.write_bytes(b"b")
    record = record_bed(bed, {"source": "elevenlabs", "path": tmp_path / "gone.mp3",
                              "plan_proof": music.plan_proof(PAID_QUOTA)})
    assert record["rights_status"] == "unverified"


# ---------------------------------------------------------------- round 3: R2-2 (credit headroom)

def test_the_music_estimate_is_eleven_musics_published_price_in_credits():
    source = (ROOT / "src/music.py").read_text(encoding="utf-8")
    assert "https://elevenlabs.io/pricing/api" in source
    assert music.MUSIC_CREDITS_PER_SECOND == 1875 / 60            # $0.15 a minute against $0.08 per 1,000 characters
    assert music.music_credit_estimate(46) == 1438                # ceil(46 s x 31.25)
    assert music.music_credit_estimate(2000) == 18750              # ElevenLabs makes at most 10 minutes


def test_the_voice_reserve_defaults_to_ten_runs_of_narration():
    from src.ops import PreFlightHealthChecker as PreFlight
    assert PreFlight.NARRATION_CHARS == config.NARRATION_CREDITS_PER_RUN == 900
    assert config.ELEVENLABS_VOICE_RESERVE_CREDITS == 10 * config.NARRATION_CREDITS_PER_RUN
    assert "ELEVENLABS_VOICE_RESERVE_CREDITS=9000" in (ROOT / ".env.example").read_text(encoding="utf-8")


def test_a_score_is_made_only_with_room_left_for_the_voice(lib, monetised, monkeypatch):
    made = _eleven(monkeypatch)
    need = music.music_credit_estimate(46)
    reserve = config.ELEVENLABS_VOICE_RESERVE_CREDITS
    at_edge = {**PAID_QUOTA, "limit": 50_000, "used": 50_000 - need - reserve}
    chosen = music.music_for({"topic_id": "t"}, 45, lib, at_edge, mood_record=MOOD)
    assert chosen["source"] == "elevenlabs" and chosen["credits_estimate"] == need and len(made) == 1
    note = music.music_note(chosen)
    assert len(note.splitlines()) == 1 and f"about {need:,} ElevenLabs credits" in note
    # one credit short: no score; the cleared library track instead, and the card says why in one line
    short = {**at_edge, "used": at_edge["used"] + 1}
    chosen = music.music_for({"topic_id": "t"}, 45, lib, short, mood_record=MOOD)
    assert len(made) == 1 and chosen["source"] == "library" and chosen["file"] == "tense/tense_1.wav"
    note = music.music_note(chosen)
    assert len(note.splitlines()) == 1 and "kept for the voice" in note and f"{reserve:,}" in note
    # no cleared track for the mood: the drone, with both reasons on its one line
    chosen = music.music_for({"topic_id": "t"}, 45, lib, short, mood_record={"mood": "epic", "reason": ""})
    note = music.music_note(chosen)
    assert len(made) == 1 and chosen["source"] == "none" and len(note.splitlines()) == 1
    assert "kept for the voice" in note and "no epic music cleared for Content ID" in note


def test_credits_that_cannot_be_read_make_no_score(lib, monetised, monkeypatch):
    made = _eleven(monkeypatch)
    chosen = music.music_for({"topic_id": "t"}, 45, lib, {"tier": "creator", "status": "active"}, mood_record=MOOD)
    assert made == [] and chosen["source"] == "library" and "could not be read" in chosen["skipped"]


def _previous(lib, mood="tense", proof=True):
    old = lib / "run_old"
    old.mkdir(exist_ok=True)
    (old / music.GENERATED_FILE).write_bytes(b"the old score")
    return {"source": "elevenlabs", "mood": mood, "path": str(old / music.GENERATED_FILE),
            **({"plan_proof": music.plan_proof(PAID_QUOTA)} if proof else {})}


def test_a_regeneration_not_about_the_sound_reuses_the_score_and_buys_none(lib, monetised, monkeypatch):
    made = _eleven(monkeypatch)
    run_dir = lib / "run_new"
    run_dir.mkdir()
    chosen = music.music_for({"topic_id": "t"}, 45, run_dir, PAID_QUOTA, mood_record=MOOD, previous=_previous(lib))
    assert made == [] and chosen["source"] == "elevenlabs" and chosen["credits_estimate"] == 0
    assert (run_dir / music.GENERATED_FILE).read_bytes() == b"the old score"
    assert "no new credits" in music.music_note(chosen)
    # another mood, no plan proof, or an unreadable selection: still no new score (cleared track or drone)
    for previous in (_previous(lib, mood="epic"), _previous(lib, proof=False), {}):
        chosen = music.music_for({"topic_id": "t"}, 45, run_dir, PAID_QUOTA, mood_record=MOOD, previous=previous)
        assert made == [] and chosen["source"] == "library" and "not about the sound" in chosen["skipped"]


def test_regenerate_music_and_sound_may_make_a_new_score(lib, monetised, monkeypatch):
    made = _eleven(monkeypatch)
    chosen = music.music_for({"topic_id": "t"}, 45, lib, PAID_QUOTA, mood_record=MOOD, previous=None)
    assert len(made) == 1 and chosen["source"] == "elevenlabs" and chosen["credits_estimate"] > 0


def test_main_passes_the_previous_music_only_for_a_regeneration_not_about_the_sound(tmp_path, monkeypatch):
    import main
    from types import SimpleNamespace
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    (tmp_path / "run_a").mkdir()
    (tmp_path / "run_a" / "music_selection.json").write_text(json.dumps({"source": "elevenlabs"}), encoding="utf-8")
    pick = main.PipelineCoordinator._previous_music
    me = SimpleNamespace()
    assert pick(me, {}) is None                                               # a new run
    assert pick(me, {"from_run": "run_a", "reason": "sound"}) is None         # Regenerate > Music / sound
    assert pick(me, {"from_run": "run_a", "reason": "pictures"}) == {"source": "elevenlabs"}
    assert pick(me, {"from_run": "run_gone", "reason": "pictures"}) == {}     # unreadable: still no new score
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert source.count("previous=self._previous_music(self._feedback())") == 2                # Reel and documentary
    # rc100: a Reel whose script had one line reworded is scored from its own music instead (test_rc100_line_rewording)
    assert source.count("previous=self._previous_music(self._feedback()) if own is None else own") == 1


# ---------------------------------------------------------------- round 3: R2-3 (the run's own dry flag)

def test_a_dry_run_keeps_representative_music_and_adds_no_elevenlabs_call(lib, monetised, monkeypatch):
    """Lander ruling R2-3: keyed on the run's dry flag, not BOT_RUNS_DRY. A dry run in a process whose setting says
    real still calls no ElevenLabs it would not have called before the rule, and picks library music that is not
    cleared (the gate there is needs_review), marked on the card."""
    monkeypatch.setattr(music, "MUSIC_PREFER", "library")
    monkeypatch.setattr(config, "BOT_RUNS_DRY", False)
    _eleven(monkeypatch)
    monkeypatch.setattr(music, "generate_elevenlabs", lambda *a: pytest.fail("a new ElevenLabs call in a dry run"))
    chosen = music.music_for({"topic_id": "t"}, 45, lib, PAID_QUOTA, mood_record={"mood": "epic", "reason": ""},
                             dry_run=True)
    assert chosen["source"] == "library" and chosen["file"].startswith("epic/") and chosen["not_cleared"] is True
    note = music.music_note(chosen)
    assert len(note.splitlines()) == 1 and note.startswith("🎵 Music: library music, not cleared for posting (")


def test_a_real_run_follows_its_own_flag_not_the_process_setting(lib, monetised, monkeypatch):
    monkeypatch.setattr(music, "MUSIC_PREFER", "library")
    monkeypatch.setattr(config, "BOT_RUNS_DRY", True)
    made = _eleven(monkeypatch)
    chosen = music.music_for({"topic_id": "t"}, 45, lib, PAID_QUOTA, mood_record={"mood": "epic", "reason": ""},
                             dry_run=False)
    assert made and chosen["source"] == "elevenlabs"
    # no ElevenLabs: never an uncleared track for a real run, the drone instead
    monkeypatch.setattr(music, "ELEVENLABS_API_KEY", "")
    chosen = music.music_for({"topic_id": "t"}, 45, lib, PAID_QUOTA, mood_record={"mood": "epic", "reason": ""})
    assert chosen["source"] == "none" and "not_cleared" not in chosen


def test_tracks_2_and_3_are_retired_for_their_rights(monkeypatch):
    monkeypatch.setattr(music, "LIBRARY", ROOT / "data/music/library.json")      # the repository's own data
    retired = music.retired_tracks()
    for file in ("mysterious/mystery_ambient_documentaries_mysterious_42c8b27a.mp3",
                 "mysterious/soundscape1_freesound_wav_79077a72.mp3"):
        assert REGISTER["tracks"][file]["retired"].startswith("QF-33: ") and file in retired
        track = next(t for t in LIBRARY if t["file"] == file)
        assert not music.in_rotation(track, retired)
    assert set(RETIRED) <= set(retired)                                         # QF-84's set stays retired too


def test_a_track_retired_in_the_register_never_rotates(lib):
    data = json.loads((lib / "content_id.json").read_text(encoding="utf-8"))
    data["tracks"]["tense/tense_0.wav"] = {**SAFE, "retired": "QF-33: test"}
    (lib / "content_id.json").write_text(json.dumps(data), encoding="utf-8")
    assert "tense/tense_0.wav" in music.retired_tracks()
    picks = {music.music_for({"topic_id": f"t{i}"}, 45, lib, {"tier": "free"}, mood_record=MOOD)["file"]
             for i in range(30)}
    assert picks == {"tense/tense_1.wav"}


# ---------------------------------------------------------------- review findings F4, F7

def test_an_unrecognised_monetised_name_fails_closed_and_is_said_once(monkeypatch):
    monkeypatch.setattr(config, "MONETISED_PLATFORMS", frozenset({"facebook", "insta"}))
    assert config.unknown_monetised_platforms() == ["insta"]
    assert all(config.platform_monetised(x) for x in ("facebook", "instagram", "youtube"))
    sent = []

    class Bot:
        def notify(self, text, group=None, key=None):
            sent.append((text, group))
            return True
    assert "insta" in music.monetised_setting_notice(Bot())
    assert len(sent) == 1 and sent[0][1] == "needs"
    monkeypatch.setattr(config, "MONETISED_PLATFORMS", frozenset({"facebook"}))
    assert music.monetised_setting_notice(Bot()) == "" and len(sent) == 1
    assert not config.platform_monetised("instagram")


def test_the_music_review_names_no_file_path(monkeypatch, tmp_path):
    _register(monkeypatch, tmp_path, {})
    track = {"file": "m/new.mp3", "title": "New", "creator": "c", "mood": "tense", "duration_ms": 60000,
             "license": "by", "license_version": "4.0", "source_url": "https://example.org/2"}
    caption = music.review_caption(track, 1)
    assert "no clearance recorded in the music register" in caption and ".json" not in caption
