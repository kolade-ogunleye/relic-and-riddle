"""rc81, 19 Dec 2026 (production install refused): the clean-up asked "is it a folder?" before "is it a link?".

rc80's release check failed on the production VM with WinError 448 "The path cannot be traversed because it contains
an untrusted mount point" in two link tests (tests/test_stab_retention_unposted.py). Windows' Redirection Guard there
refuses to follow a junction the process does not trust, and Path.is_dir()/is_file()/stat()/rglob() raise instead of
answering; the workstation and the windows-latest runner answer, so CI passed. Reproduced on the VM with the release's
own Python: lstat() reads the junction and reports a reparse point, is_dir() raises 448.

Here every follow through a link raises that error, on any platform, so these cases fail on the code before the fix
wherever they run."""
import os
import time
from pathlib import Path

import pytest

from src import retention
from src.retention import SCRATCH_DIRS, free_caches, free_run_intermediates
from tests import test_stab_retention_unposted as base
from tests.test_stab_retention_unposted import LINK_KINDS, SCRATCH, _ended, _folder, _left, _link, _make


@pytest.fixture
def db(tmp_path):
    """The same database as the stability retention tests (its topic bank has the topics these runs are of)."""
    return base.db.__wrapped__(tmp_path)


def _guarded(path: Path) -> bool:
    """True when following `path` passes through a link or junction: the entry itself or any parent folder."""
    import stat
    for part in [Path(path), *Path(path).parents]:
        try:
            st = os.lstat(part)
        except OSError:
            continue                                     # not there: nothing to traverse
        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return True
    return False


@pytest.fixture
def redirection_guard(monkeypatch):
    """Path.stat() (and so is_dir/is_file/exists) and Path.iterdir() raise WinError 448 through any link."""
    real_stat, real_iterdir = Path.stat, Path.iterdir

    def stat(self, *, follow_symlinks=True):
        if follow_symlinks and _guarded(self):
            raise OSError(22, "The path cannot be traversed because it contains an untrusted mount point", str(self),
                          448)
        return real_stat(self, follow_symlinks=follow_symlinks)

    def iterdir(self):
        if _guarded(self):
            raise OSError(22, "The path cannot be traversed because it contains an untrusted mount point", str(self),
                          448)
        return real_iterdir(self)

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(Path, "iterdir", iterdir)


def _linkable(kind, link, target):
    try:
        _link(kind, link, target)
    except OSError as e:
        pytest.skip(f"cannot create a {kind} here: {e}")


@pytest.mark.parametrize("kind", LINK_KINDS)
def test_a_run_folder_that_is_an_untrusted_link_is_skipped_not_fatal(db, tmp_path, kind, redirection_guard):
    out = tmp_path / "output"
    out.mkdir()
    elsewhere = _folder(tmp_path / "elsewhere", "run_x")
    _linkable(kind, out / "run_x", elsewhere)
    db.create_run("run_x", "t1")
    db.update_run("run_x", "published")
    _ended(db, "run_x")
    result = free_run_intermediates(out, db, 7)
    assert result["runs"] == [] and _left(elsewhere) == sorted(SCRATCH)


@pytest.mark.parametrize("kind", LINK_KINDS)
def test_an_intermediate_that_is_an_untrusted_link_is_skipped_and_the_rest_is_freed(db, tmp_path, kind,
                                                                                      redirection_guard):
    out = tmp_path / "output"
    run = _make(db, out, "run_j", "t1", "published")
    target = tmp_path / "shared_cache"
    target.mkdir()
    (target / "keep.mp4").write_bytes(b"x")
    import shutil
    shutil.rmtree(run / "stage_cache")
    _linkable(kind, run / "stage_cache", target)
    result = free_run_intermediates(out, db, 7)
    assert (target / "keep.mp4").is_file()
    freed = {name.rstrip("/") for r in result["runs"] for name in r["removed"]}
    assert freed == set(SCRATCH) - {"stage_cache"}          # everything else in the run is still freed


@pytest.mark.parametrize("kind", LINK_KINDS)
def test_a_link_inside_an_intermediate_is_neither_followed_nor_fatal(db, tmp_path, kind, redirection_guard):
    """_size walks what it frees: a link inside a scratch folder is counted as nothing and its target kept."""
    out = tmp_path / "output"
    run = _make(db, out, "run_k", "t1", "published")
    target = tmp_path / "elsewhere_clips"
    target.mkdir()
    (target / "keep.mp4").write_bytes(b"x")
    holder = sorted(SCRATCH_DIRS)[0]
    _linkable(kind, run / holder / "linked", target)
    result = free_run_intermediates(out, db, 7)
    assert (target / "keep.mp4").is_file()
    freed = {name.rstrip("/") for r in result["runs"] for name in r["removed"]}
    assert holder in freed and not (run / holder).exists()   # the folder holding the link is freed, not skipped


@pytest.mark.parametrize("kind", LINK_KINDS)
def test_the_cache_clean_up_never_walks_into_an_untrusted_link(tmp_path, kind, redirection_guard):
    cache, out = tmp_path / "cache", tmp_path / "output"
    out.mkdir()
    folder = cache / retention.CACHE_DIRS[0]
    folder.mkdir(parents=True)
    old = folder / "old.png"
    old.write_bytes(b"x")
    then = time.time() - 30 * 86400
    os.utime(old, (then, then))
    target = tmp_path / "shared"
    target.mkdir()
    (target / "keep.png").write_bytes(b"x")
    os.utime(target / "keep.png", (then, then))
    _linkable(kind, folder / "linked", target)
    result = free_caches(cache, out, 7)
    assert (target / "keep.png").is_file() and not old.exists()
    assert result["folders"][retention.CACHE_DIRS[0]]["freed"] == 1


@pytest.mark.parametrize("status", ["failed", "timed_out"])
@pytest.mark.parametrize("kind", LINK_KINDS)
def test_a_linked_run_that_could_be_made_again_does_not_stop_the_clean_up(db, tmp_path, kind, status,
                                                                          redirection_guard):
    """Review M1: remake_reuses asked worth_resuming (which follows the folder) about the topic's latest run; through
    a junction that raised 448 and stopped the whole clean-up, and with it every run start (main.py's pre-run purge)."""
    out = tmp_path / "output"
    out.mkdir()
    elsewhere = _folder(tmp_path / "elsewhere", "run_x")
    _linkable(kind, out / "run_x", elsewhere)
    db.create_run("run_x", "t1")
    db.update_run("run_x", status)
    _ended(db, "run_x")
    other = _make(db, out, "run_y", "t2", "published")
    free_run_intermediates(out, db, 7)
    assert _left(elsewhere) == sorted(SCRATCH) and _left(other) == []


@pytest.mark.parametrize("kind", LINK_KINDS)
def test_the_cache_is_left_whole_when_a_run_folder_is_a_link(tmp_path, kind, redirection_guard, caplog):
    """Review M2: what a linked run folder references cannot be read without following it, so no cache entry can be
    called unused: nothing is freed (fail-safe) and the log says why."""
    cache, out = tmp_path / "cache", tmp_path / "output"
    out.mkdir()
    folder = cache / retention.CACHE_DIRS[0]
    folder.mkdir(parents=True)
    old = folder / "old.png"
    old.write_bytes(b"x")
    then = time.time() - 30 * 86400
    os.utime(old, (then, then))
    _linkable(kind, out / "run_x", _folder(tmp_path / "elsewhere", "run_x"))
    with caplog.at_level("WARNING"):
        result = free_caches(cache, out, 7)
    assert old.exists() and result["folders"] == {}
    assert "Cache not cleaned" in caplog.text


def test_a_missing_cache_folder_is_not_reported_as_a_link(tmp_path, caplog):
    """Review R2-2: _linked is True for an entry it cannot read, so a cache/ without its folders logged four false
    "is a link or junction" warnings on every pass."""
    (tmp_path / "output").mkdir()
    with caplog.at_level("WARNING"):
        free_caches(tmp_path / "cache", tmp_path / "output", 7)
    assert "link or junction" not in caplog.text
