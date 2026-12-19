"""False "shipped file changed" notices (2026-12-19): host_state.shipped_changed reported

- the runtime publication locks under data/host/assets/<topic>/publication_locks/ (no release ships them; an older
  build left a lock at the tracked path, so the host's lock's digest differed and every lock read as "changed"), and
- a photo pool's credits.json whose shipped record is empty (Camp Century: shipped 0 images, this host's copy 4): the
  release brings no photo to merge, so the notice asked the operator to merge nothing.

A shipped pool that lists a photo the host's copy lacks is still said, and so is an unreadable shipped record. Review
round 1 (M4): so is a release that rejects or drops a photo the host keeps (a rights takedown); only metadata-only
differences stay silent."""
import json
from pathlib import Path

import pytest


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    from src import config
    repo = tmp_path / "app"
    (repo / "data").mkdir(parents=True)
    monkeypatch.setattr(config, "BASE_DIR", repo)
    monkeypatch.setattr(config, "HOST_STATE_DIR", repo / "data" / "host", raising=False)
    return repo


def _write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value if isinstance(value, bytes) else json.dumps(value, indent=2).encode())


def _photo(n: int) -> dict:
    return {"file": f"{n:02d}_commons.jpg", "source_url": f"https://commons.example.org/File:{n}.jpg",
            "artist": "A", "license": "CC BY 4.0"}


def test_a_runtime_publication_lock_is_never_reported(checkout):
    from src import host_state
    tracked = checkout / "assets" / "t" / "publication_locks" / "a1b2.lock"
    host_state.write_bytes(tracked, b'{"run": "r1"}')        # the lock this host holds (its marker: nothing shipped)
    assert host_state.shipped_changed() == []
    _write(tracked, b'{"run": "old in-place lock"}')          # a lock an older build left at the tracked path
    assert host_state.shipped_changed() == []


def test_a_metadata_only_change_is_not_reported(checkout):
    """Camp Century: the shipped pool kept no photo when this host fetched its own 4; a release that changes only
    the pool's metadata brings nothing to merge."""
    from src import host_state
    shipped = checkout / "assets" / "camp_fixture" / "credits.json"
    _write(shipped, {"images": []})
    host_state.write_json(shipped, {"images": [_photo(n) for n in range(1, 5)]})   # this host fetched 4 photos
    assert host_state.shipped_changed() == []
    _write(shipped, {"images": [], "pool_fetched_at": "2026-12-01"})   # metadata only
    assert host_state.shipped_changed() == []


def test_a_credit_correction_of_a_photo_both_keep_is_not_reported(checkout):
    from src import host_state
    shipped = checkout / "assets" / "camp_fixture" / "credits.json"
    _write(shipped, {"images": [_photo(1), _photo(2)]})
    host_state.write_json(shipped, {"images": [_photo(1), _photo(2), _photo(3)]})
    _write(shipped, {"images": [dict(_photo(2), artist="Corrected"), _photo(1)], "pool_diversity": {"k": 1}})
    assert host_state.shipped_changed() == []                # its attribution reaches the reader anyway


@pytest.mark.parametrize("change", ["rejected", "dropped", "emptied"])
def test_a_release_that_withdraws_a_photo_this_host_keeps_is_reported(checkout, change):
    """A rights takedown (the release rejects it), a purge (the release drops it), a pool emptied: each photo this
    host still keeps from the release is said."""
    from src import host_state
    shipped = checkout / "assets" / "camp_fixture" / "credits.json"
    _write(shipped, {"images": [_photo(1), _photo(2)]})
    host_state.write_json(shipped, {"images": [_photo(1), _photo(2), _photo(3)]})   # photo 3 fetched here
    after = {"rejected": {"images": [_photo(1)], "rejected_by_review": [_photo(2)]},
             "dropped": {"images": [_photo(1)]},
             "emptied": {"images": []}}[change]
    _write(shipped, after)
    assert host_state.shipped_changed() == ["assets/camp_fixture/credits.json"]


def test_a_photo_the_release_rejects_that_this_host_rejected_too_is_not_reported(checkout):
    from src import host_state
    shipped = checkout / "assets" / "camp_fixture" / "credits.json"
    _write(shipped, {"images": [_photo(1), _photo(2)]})
    host_state.write_json(shipped, {"images": [_photo(1)], "rejected_by_review": [_photo(2)]})
    _write(shipped, {"images": [_photo(1)], "rejected_by_review": [_photo(2)]})
    assert host_state.shipped_changed() == []


def test_an_older_marker_without_its_photos_says_a_kept_photo_it_cannot_place(checkout):
    """A marker written before markers kept the shipped photos, outside a git checkout: a kept photo the release does
    not list may have been dropped, so it is said rather than hidden."""
    from src import host_state
    shipped = checkout / "assets" / "camp_fixture" / "credits.json"
    _write(shipped, {"images": [_photo(1)]})
    host_state.write_json(shipped, {"images": [_photo(1), _photo(2)]})
    marker = host_state._marker(host_state.host_copy(shipped))
    marker.write_bytes(json.dumps({"sha256": json.loads(marker.read_text(encoding="utf-8"))["sha256"]}).encode())
    _write(shipped, {"images": [_photo(1)], "pool_fetched_at": "x"})
    assert host_state.shipped_changed() == ["assets/camp_fixture/credits.json"]


def test_a_shipped_pool_offering_a_new_photo_is_still_reported(checkout):
    from src import host_state
    shipped = checkout / "assets" / "camp_fixture" / "credits.json"
    _write(shipped, {"images": []})
    host_state.write_json(shipped, {"images": [_photo(1)], "rejected": [_photo(3)]})
    _write(shipped, {"images": [_photo(1), _photo(2)]})       # photo 2 is new to this host
    assert host_state.shipped_changed() == ["assets/camp_fixture/credits.json"]
    _write(shipped, {"images": [_photo(1)], "rejected": [_photo(3)]})   # one this host rejected is known, not new
    assert host_state.shipped_changed() == []
    _write(shipped, b"{ not json")                            # unreadable: may hold anything, so it is said
    assert host_state.shipped_changed() == ["assets/camp_fixture/credits.json"]


def test_other_shipped_files_are_reported_as_before(checkout):
    from src import host_state
    library = checkout / "data" / "music" / "library.json"
    _write(library, [{"file": "a.mp3"}])
    host_state.write_json(library, [{"file": "a.mp3", "reviewed": True}])
    _write(library, [])                                       # an emptied whole copy is still a shipped change
    assert host_state.shipped_changed() == ["data/music/library.json"]


def _git(repo: Path, *args: str, when: int | None = None) -> None:
    import os
    import subprocess
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.org", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.org")
    if when is not None:
        env.update(GIT_AUTHOR_DATE=f"{when} +0000", GIT_COMMITTER_DATE=f"{when} +0000")
    subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)


def _old_marker(copy_of: Path, written: float) -> None:
    """A marker from before markers kept the photos (its digest alone), written at `written`."""
    import os
    from src import host_state
    marker = host_state._marker(host_state.host_copy(copy_of))
    marker.write_bytes(json.dumps({"sha256": "0" * 64}).encode())   # a copy of an uncommitted local file
    os.utime(marker, (written, written))


@pytest.mark.parametrize("dropped_after_the_copy", [False, True])
def test_the_git_fallback_reads_only_the_newest_version_shipped_when_the_copy_was_made(checkout,
                                                                                      dropped_after_the_copy):
    """Review round 2 (L-d), the claw_of_archimedes shape: a photo one early version kept for a few hours, dropped by
    the next, then fetched by this host from an uncommitted local file. It was not the release's when the copy was
    made, so a later metadata change is silent; a photo the release kept at the copy and dropped after is said. Only
    HEAD's history is read, never the union of every version."""
    from src import host_state
    shipped = checkout / "assets" / "claw_fixture" / "credits.json"
    _git(checkout, "init", "-q")
    t0 = 1_760_000_000
    _write(shipped, {"images": [_photo(1), _photo(9)]})
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-qm", "v1 keeps photo 9", when=t0)
    if not dropped_after_the_copy:
        _write(shipped, {"images": [_photo(1)]})
        _git(checkout, "commit", "-qam", "v2 drops photo 9", when=t0 + 3600)
    host_state.write_json(shipped, {"images": [_photo(1), _photo(9)]})   # this host keeps photo 9
    _old_marker(shipped, t0 + 7 * 86400)
    if dropped_after_the_copy:
        _write(shipped, {"images": [_photo(1)]})
        _git(checkout, "commit", "-qam", "v2 drops photo 9", when=t0 + 30 * 86400)
    else:
        _write(shipped, {"images": [_photo(1)], "pool_fetched_at": "later"})
        _git(checkout, "commit", "-qam", "v3 metadata only", when=t0 + 30 * 86400)
    said = host_state.shipped_changed()
    assert said == (["assets/claw_fixture/credits.json"] if dropped_after_the_copy else [])
