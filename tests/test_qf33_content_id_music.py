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


def test_paid_eleven_music_comes_first_for_a_monetised_target(lib, monetised, monkeypatch):
    monkeypatch.setattr(music, "ELEVENLABS_API_KEY", "k" * 30)
    monkeypatch.setattr(config, "BOT_RUNS_DRY", False)
    made = []
    monkeypatch.setattr(music, "generate_elevenlabs", lambda mood, s, out: made.append(out) or out.write_bytes(b"x") or out)
    chosen = music.music_for({"topic_id": "t"}, 45, lib, {"tier": "creator", "status": "active"}, mood_record=MOOD)
    assert made and chosen["source"] == "elevenlabs" and chosen["plan_proof"]["licensed"] is True


def test_a_dry_run_process_adds_no_elevenlabs_call(lib, monetised, monkeypatch):
    """Development keeps its spend (lander ruling): with the library preferred and an approved track for the mood,
    a dry-run process does not call ElevenLabs because that track is not cleared; the drone plays."""
    monkeypatch.setattr(music, "ELEVENLABS_API_KEY", "k" * 30)
    monkeypatch.setattr(music, "MUSIC_PREFER", "library")
    monkeypatch.setattr(config, "BOT_RUNS_DRY", True)
    monkeypatch.setattr(music, "generate_elevenlabs", lambda *a: pytest.fail("a new ElevenLabs call on a dry-run process"))
    chosen = music.music_for({"topic_id": "t"}, 45, lib, {"tier": "creator", "status": "active"},
                             mood_record={"mood": "epic", "reason": ""})
    assert chosen["source"] == "none"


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
