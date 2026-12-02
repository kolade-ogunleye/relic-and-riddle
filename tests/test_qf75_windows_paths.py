"""QF-75: the platform branches CI never ran: the msvcrt publication lock, icacls on a secret file and the DXGI
adapter list (ctypes). Each test checks the branch of the platform it runs on, so the Linux shards and the
windows-latest job each prove their own branch, and nothing skips (a skip would count against the baseline)."""
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from src import backup_crypto, onnx_session, publication_lock

ROOT = Path(__file__).resolve().parents[1]

HOLDER = textwrap.dedent("""
    import sys
    sys.path.insert(0, sys.argv[1])
    from src.publication_lock import publication_lock
    with publication_lock(sys.argv[2], sys.argv[3]):
        print("held", flush=True)
        sys.stdin.readline()
""")


def _holder(db: Path, name: str) -> subprocess.Popen:
    """Another process holding the lock `name` until its stdin closes."""
    child = subprocess.Popen([sys.executable, "-c", HOLDER, str(ROOT), str(db), name],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert child.stdout is not None
    assert child.stdout.readline().strip() == "held"
    return child


def test_a_lock_another_process_holds_is_refused_and_freed_when_it_exits(tmp_path):
    db = tmp_path / "pipeline.db"
    child = _holder(db, "run_1")
    try:
        with publication_lock.exclusive(db, "run_1") as mine:
            assert mine is False            # msvcrt.locking (nt) / fcntl.flock (posix) refused it
        with publication_lock.exclusive(db, "run_2") as other:
            assert other is True            # one run's lock never blocks another run
        with pytest.raises(ValueError, match="still holds the upload lock"):
            with publication_lock.publication_lock(db, "run_1", wait=0.6):
                pass
    finally:
        assert child.stdin is not None
        child.stdin.close()
        child.wait(timeout=30)
    with publication_lock.exclusive(db, "run_1") as mine:
        assert mine is True                 # the OS released it with the process, no timer


def test_the_lock_is_released_after_the_work_and_after_an_error(tmp_path):
    db = tmp_path / "pipeline.db"
    with pytest.raises(RuntimeError):
        with publication_lock.publication_lock(db, "run_1"):
            raise RuntimeError("work failed")
    with publication_lock.exclusive(db, "run_1") as mine:
        assert mine is True
    child = _holder(db, "run_1")             # and another process can take it once this one let go
    assert child.stdin is not None
    child.stdin.close()
    child.wait(timeout=30)


def _icacls_grants(path: Path) -> list[str]:
    out = subprocess.run(["icacls", str(path)], capture_output=True, text=True, check=True).stdout
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    lines[0] = lines[0][len(str(path)):].strip()   # the first line starts with the path
    return [line for line in lines if ":" in line and not line.startswith("Successfully")]


def test_a_secret_file_is_readable_by_its_owner_alone(tmp_path):
    secret = tmp_path / "key"
    backup_crypto.private_write(secret, b"secret\n")
    assert secret.read_bytes() == b"secret\n"
    assert not list(tmp_path.glob(".private-*"))      # the staged copy is gone
    if os.name == "nt":
        grants = _icacls_grants(secret)
        user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lower()
        # inheritance removed (no "(I)" entries); this user and SYSTEM hold full control; no ordinary principal
        # (Users, Everyone, Authenticated Users) is granted anything. `/grant:r` leaves an explicit ACE the new file
        # already carried: an elevated runner's Administrators ACE stays (recorded in HANDBACK-ci1.md).
        assert grants and all("(I)" not in g for g in grants), grants
        assert any("SYSTEM:(F)" in g for g in grants), grants
        assert any(g.lower().startswith(user + ":") and g.endswith("(F)") for g in grants), (user, grants)
        allowed = ("nt authority\\system:", "builtin\\administrators:", user + ":")
        assert all(g.lower().startswith(allowed) for g in grants), grants
    else:
        assert secret.stat().st_mode & 0o777 == 0o600


def test_an_exclusive_secret_is_never_replaced(tmp_path):
    secret = tmp_path / "recovery.key"
    backup_crypto.generate_key(secret)
    key = backup_crypto.load_key(secret)
    assert len(key) == 32
    with pytest.raises(backup_crypto.BackupError, match="already exists"):
        backup_crypto.generate_key(secret)
    assert backup_crypto.load_key(secret) == key


def test_the_adapter_list_keeps_the_dxgi_order():
    adapters = onnx_session.enumerate_adapters()
    if sys.platform != "win32":
        assert adapters == []
        return
    # a Windows host always has at least the Microsoft Basic Render Driver; indices are DXGI's, never re-sorted
    assert adapters, "DXGI listed no adapter"
    assert [a.index for a in adapters] == list(range(len(adapters)))
    assert all(a.name.strip() for a in adapters)
    chosen = onnx_session.choose_adapter(adapters, "auto")
    assert chosen is None or not chosen.software
