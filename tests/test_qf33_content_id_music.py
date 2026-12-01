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
    assert "Content ID: not cleared" in music.review_caption(track, 1)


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


def test_a_reel_whose_music_is_unknown_fails_on_monetised_platforms(monkeypatch, tmp_path, monetised):
    _register(monkeypatch, tmp_path, {"m/a.mp3": {**SAFE, "registered": "unknown", "content_id_safe": False}})
    check = release.music_content_id_check(_bed(tmp_path, [TRACK]), tmp_path)
    assert check["status"] == "fail"
    assert "facebook, instagram, youtube" in check["detail"][0] and "A Track" in check["detail"][0]
    # the review card's reason, in plain words
    reasons = release.plain_block_reasons({"checks": [check]})
    assert reasons and reasons[0].startswith("Music Content ID: Not cleared for Content ID on monetised")


def test_a_reel_whose_music_is_registered_fails(monkeypatch, tmp_path, monetised):
    _register(monkeypatch, tmp_path, {"m/a.mp3": {**SAFE, "registered": "yes", "content_id_safe": False,
                                                  "registration_basis": "claimed by a fingerprint"}})
    check = release.music_content_id_check(_bed(tmp_path, [TRACK]), tmp_path)
    assert check["status"] == "fail" and "registered" in check["detail"][0]


def test_safe_music_and_the_drone_pass(monkeypatch, tmp_path, monetised):
    _register(monkeypatch, tmp_path, {"m/a.mp3": SAFE})
    assert release.music_content_id_check(_bed(tmp_path, [TRACK]), tmp_path)["status"] == "pass"
    assert release.music_content_id_check(_bed(tmp_path, [], origin="none"), tmp_path)["status"] == "pass"


def test_a_generated_score_or_a_missing_record_is_not_safe(monkeypatch, tmp_path, monetised):
    _register(monkeypatch, tmp_path, {})
    gen = _bed(tmp_path, [{"path": "x.mp3", "sha256": "0", "provider": "elevenlabs"}], origin="elevenlabs")
    assert release.music_content_id_check(gen, tmp_path)["status"] == "fail"
    (tmp_path / "bed.mp3.rights.json").unlink()
    assert release.music_content_id_check(gen, tmp_path / "elsewhere")["status"] == "fail"


def test_no_monetised_platform_reached_means_no_hold(monkeypatch, tmp_path):
    _register(monkeypatch, tmp_path, {})
    monkeypatch.setattr(config, "MONETISED_PLATFORMS", frozenset({"youtube"}))
    monkeypatch.setattr(config, "YOUTUBE_SHORTS", False)       # a Reel then reaches Facebook and Instagram only
    assert release.music_content_id_check(_bed(tmp_path, [TRACK]), tmp_path)["status"] == "pass"
    assert release.music_content_id_check(_bed(tmp_path, [TRACK]), tmp_path, deep_dive=True)["status"] == "fail"


def test_the_shipped_default_monetises_every_video_platform():
    assert release.monetised_targets(False) == ["facebook", "instagram"] + (["youtube"] if config.YOUTUBE_SHORTS else [])
    assert "MONETISED_PLATFORMS=facebook,instagram,youtube" in (ROOT / ".env.example").read_text(encoding="utf-8")


def test_the_gate_runs_the_check_on_every_video():
    source = (ROOT / "src/release.py").read_text(encoding="utf-8")
    assert "checks.append(music_content_id_check(data, master.parent" in source


def test_each_rotating_track_is_held_today(monkeypatch, tmp_path, monetised):
    """The real register: every rotating track is unknown or registered, so a Reel with any of them is held."""
    rotating = [t for t in LIBRARY if t.get("reviewed") and t["file"] not in RETIRED]
    held = [release.music_content_id_check(_bed(tmp_path, [t]), tmp_path)["status"] for t in rotating]
    assert held == ["fail"] * len(rotating)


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
