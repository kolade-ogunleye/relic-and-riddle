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
        _assert_owner_and_system_alone(secret)
    else:
        assert secret.stat().st_mode & 0o777 == 0o600


def _assert_owner_and_system_alone(path: Path) -> None:
    """Exactly two entries, both explicit (no "(I)"): this user and SYSTEM with full control. No Administrators:
    protect_file sets the whole DACL, so nothing the file carried survives, and Windows adds no entry to an explicit
    protected DACL (the owner's implicit READ_CONTROL/WRITE_DAC is not an ACE; icacls does not list it). The
    elevated GitHub runner is where the old icacls edit kept an explicit BUILTIN\\Administrators:(F) (ci1 review F7)."""
    grants = sorted(g.lower() for g in _icacls_grants(path))
    user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lower()
    assert grants == sorted([f"{user}:(f)", "nt authority\\system:(f)"]), grants


def test_protect_file_drops_every_entry_the_file_already_carried(tmp_path):
    """By construction, not by the runner: an explicit grant to Users (and the inherited entries) present before
    protect_file are all gone after it (elsewhere: group and other bits set before are cleared)."""
    secret = tmp_path / "carried"
    secret.write_bytes(b"x")
    if os.name != "nt":
        secret.chmod(0o666)
        backup_crypto.protect_file(secret)
        assert secret.stat().st_mode & 0o777 == 0o600
        return
    subprocess.run(["icacls", str(secret), "/grant", "*S-1-5-32-545:(R)", "*S-1-5-32-544:(F)"],
                   capture_output=True, check=True)
    assert any("builtin\\users:" in g.lower() for g in _icacls_grants(secret))
    backup_crypto.protect_file(secret)
    _assert_owner_and_system_alone(secret)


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
