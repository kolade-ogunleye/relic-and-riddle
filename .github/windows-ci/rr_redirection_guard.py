"""CI only (r3): Windows' Redirection Guard in every Python process of the Windows shards, as on production's VM.

There, a path through a junction an ordinary account made raises WinError 448 ("The path cannot be traversed
because it contains an untrusted mount point") from stat(), is_dir() and rglob(); lstat() still answers (rc80's
release check, 2026-12-19). windows-latest does not enforce it by default.

The Windows job copies this module into the venv's site-packages with a .pth file that imports it, so every
interpreter of the venv loads it at start-up: also one started with -I or with its own PYTHONPATH. With
RR_REDIRECTION_GUARD=1 in the environment it turns on ProcessRedirectionTrustPolicy (EnforceRedirectionTrust), reads
the policy back and stops the process (status 3) unless it holds. The guard refuses only a junction made by an
account that is no administrator, so the suite runs as a Basic User (as_basic_user.py).

As a pytest plugin (-p rr_redirection_guard) it checks the policy again at each session's start, in every xdist
worker too, and stops the run if the guard is off.
"""
import os
import sys

_POLICY = 16             # ProcessRedirectionTrustPolicy
_ENFORCE = 1             # PROCESS_MITIGATION_REDIRECTION_TRUST_POLICY.EnforceRedirectionTrust


def wanted() -> bool:
    return sys.platform == "win32" and os.environ.get("RR_REDIRECTION_GUARD") == "1"


def enforced() -> bool:
    """Whether this process enforces Redirection Guard (read back from Windows)."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetProcessMitigationPolicy.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t]
    flags = wintypes.DWORD(0)
    if not kernel32.GetProcessMitigationPolicy(kernel32.GetCurrentProcess(), _POLICY, ctypes.byref(flags),
                                               ctypes.sizeof(flags)):
        raise OSError(ctypes.get_last_error(), "GetProcessMitigationPolicy(ProcessRedirectionTrustPolicy) failed")
    return bool(flags.value & _ENFORCE)


def enforce() -> None:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.SetProcessMitigationPolicy.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t]
    flags = wintypes.DWORD(_ENFORCE)
    if not kernel32.SetProcessMitigationPolicy(_POLICY, ctypes.byref(flags), ctypes.sizeof(flags)):
        raise OSError(ctypes.get_last_error(), "ProcessRedirectionTrustPolicy could not be enforced")
    if not enforced():
        raise OSError("ProcessRedirectionTrustPolicy reads back as not enforced")


def pytest_sessionstart(session):
    if wanted() and not enforced():
        import pytest
        pytest.exit("Redirection Guard is off in this process (RR_REDIRECTION_GUARD=1)", returncode=3)


if wanted():
    try:
        enforce()
    except Exception as exc:   # noqa: BLE001  (an error at start-up would only be printed)
        print(f"Redirection Guard: {exc!r}", file=sys.stderr)
        os._exit(3)
