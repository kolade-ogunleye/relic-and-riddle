"""CI only (r3, the Windows shards of .github/workflows/tests.yml put this folder on PYTHONPATH): every Python
process the suite starts enforces Windows' Redirection Guard, as production's VM does. There, a path through a
junction an ordinary account made raises WinError 448 ("The path cannot be traversed because it contains an
untrusted mount point") from stat(), is_dir() and rglob(); lstat() still answers (rc80's release check, 2026-12-19).
windows-latest does not enforce it by default, so CI passed where production failed.

RR_REDIRECTION_GUARD=1 turns it on (ProcessRedirectionTrustPolicy, EnforceRedirectionTrust). It refuses only a
junction made by an account that is no administrator, so the suite runs as a Basic User (as_basic_user.py). A
process where it cannot be set exits (status 3): an error in sitecustomize alone would only be printed.
"""
import os
import sys

if sys.platform == "win32" and os.environ.get("RR_REDIRECTION_GUARD") == "1":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.SetProcessMitigationPolicy.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t]
    try:
        _flags = wintypes.DWORD(1)   # PROCESS_MITIGATION_REDIRECTION_TRUST_POLICY.EnforceRedirectionTrust
        if not _kernel32.SetProcessMitigationPolicy(16, ctypes.byref(_flags), ctypes.sizeof(_flags)):
            raise OSError(ctypes.get_last_error(), "ProcessRedirectionTrustPolicy could not be enforced")
    except Exception as exc:   # noqa: BLE001
        print(f"Redirection Guard: {exc!r}", file=sys.stderr)
        os._exit(3)
