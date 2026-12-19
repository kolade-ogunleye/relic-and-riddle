"""CI only (r3, the Windows shards of .github/workflows/tests.yml put this folder on PYTHONPATH): every Python
process the suite starts enforces Windows' Redirection Guard, as production's VM does. There, a path through a
junction an ordinary account made raises WinError 448 ("The path cannot be traversed because it contains an
untrusted mount point") from stat(), is_dir() and rglob(); lstat() still answers (rc80's release check, 2026-12-19).
windows-latest does not enforce it by default, so CI passed where production failed.

RR_REDIRECTION_GUARD=1 turns it on (ProcessRedirectionTrustPolicy, EnforceRedirectionTrust). With
RR_REDIRECTION_GUARD_OWNER=user, objects this process creates are owned by its user rather than the Administrators
group, so a junction a test makes is one an ordinary account made. A process where either cannot be set exits
(status 3): an error in sitecustomize alone would only be printed.
"""
import os
import sys

if sys.platform == "win32" and os.environ.get("RR_REDIRECTION_GUARD") == "1":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    _advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                              ctypes.POINTER(wintypes.DWORD)]
    _advapi32.SetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.SetProcessMitigationPolicy.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t]

    try:
        if os.environ.get("RR_REDIRECTION_GUARD_OWNER") == "user":
            TOKEN_QUERY, TOKEN_ADJUST_DEFAULT, TOKEN_USER, TOKEN_OWNER = 0x0008, 0x0080, 1, 4
            token = wintypes.HANDLE()
            if not _advapi32.OpenProcessToken(_kernel32.GetCurrentProcess(), TOKEN_QUERY | TOKEN_ADJUST_DEFAULT,
                                              ctypes.byref(token)):
                raise OSError(ctypes.get_last_error(), "OpenProcessToken failed (Redirection Guard owner)")
            size = wintypes.DWORD()
            _advapi32.GetTokenInformation(token, TOKEN_USER, None, 0, ctypes.byref(size))
            buffer = ctypes.create_string_buffer(size.value)
            if not _advapi32.GetTokenInformation(token, TOKEN_USER, buffer, size, ctypes.byref(size)):
                raise OSError(ctypes.get_last_error(), "GetTokenInformation failed (Redirection Guard owner)")
            user_sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]   # TOKEN_USER.User.Sid
            owner = ctypes.c_void_p(user_sid)                                      # TOKEN_OWNER.Owner
            if not _advapi32.SetTokenInformation(token, TOKEN_OWNER, ctypes.byref(owner), ctypes.sizeof(owner)):
                raise OSError(ctypes.get_last_error(), "SetTokenInformation(TokenOwner) failed")
            _kernel32.CloseHandle(token)

        _flags = wintypes.DWORD(1)   # PROCESS_MITIGATION_REDIRECTION_TRUST_POLICY.EnforceRedirectionTrust
        if not _kernel32.SetProcessMitigationPolicy(16, ctypes.byref(_flags), ctypes.sizeof(_flags)):
            raise OSError(ctypes.get_last_error(), "ProcessRedirectionTrustPolicy could not be enforced")
    except Exception as exc:   # noqa: BLE001
        print(f"Redirection Guard: {exc!r}", file=sys.stderr)
        os._exit(3)
