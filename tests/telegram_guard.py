"""No test may reach the real Telegram Bot API (TG-G10 review F2: a test's bot threads, left running past the test,
sent 17 real requests to api.telegram.org once that test's stubs were undone).

`install()` wraps `requests.Session.request` for the whole session, never undone by a test's monkeypatch: a request
to the Bot API's host is refused and recorded with the test that made it. A thread is credited to the test that
started it (Thread.start is wrapped), so a worker that fires after its test ended is still traced to that test.
tests/conftest.py fails the test (at its teardown) whose code tried it, and fails the session for a request a test's
leftover thread made after that test ended.

Its refusal speaks as conftest's per-test socket block does ("Tests may not open real network connections"), then
adds the Telegram advice: both guards stay (the socket block for the test's own code, this one for threads that
outlive it).

`@pytest.mark.network_block_probe` marks a test whose purpose is to prove the block (tests/test_isolation.py): its
request is refused as any other, but the test is not failed for having tried it. Only such proofs carry the marker;
never a test that happens to reach the network."""
from __future__ import annotations

import threading
from urllib.parse import urlsplit

HOST = "api.telegram.org"
_current = {"test": None}
_lock = threading.Lock()
records: list[dict] = []     # every refused request: {"test", "phase", "thread", "url"}
_installed = False


def current() -> str | None:
    return _current["test"]


def begin(nodeid: str) -> None:
    _current["test"] = nodeid


def end() -> None:
    _current["test"] = None


def made_by(nodeid: str) -> list[dict]:
    with _lock:
        return [r for r in records if r["test"] == nodeid]


def unreported_late() -> list[dict]:
    """Requests a test's leftover thread tried after that test ended, not yet reported (each is reported once)."""
    with _lock:
        late = [r for r in records if r["running"] != r["test"] and not r.get("reported")]
        for r in late:
            r["reported"] = True
        return late


def install() -> None:
    """Wraps requests.Session.request and threading.Thread.start, once a process."""
    global _installed
    if _installed:
        return
    _installed = True
    import requests

    real_start = threading.Thread.start

    def start(self, *args, **kwargs):
        if not hasattr(self, "_telegram_guard_test"):
            parent = getattr(threading.current_thread(), "_telegram_guard_test", None)
            self._telegram_guard_test = parent or _current["test"]
        return real_start(self, *args, **kwargs)
    threading.Thread.start = start

    real_request = requests.Session.request

    def request(self, method, url, *args, **kwargs):
        if (urlsplit(str(url)).hostname or "").lower() == HOST:
            thread = threading.current_thread()
            origin = getattr(thread, "_telegram_guard_test", None) or _current["test"]
            with _lock:
                records.append({"test": origin, "running": _current["test"], "thread": thread.name,
                                "url": f"{method} {HOST}/…/{str(url).rpartition('/')[2]}"})
            raise RuntimeError("Tests may not open real network connections: a real Telegram Bot API request "
                               f"({method} …/"
                               f"{str(url).rpartition('/')[2]} from thread {thread.name}); fake telegram_bot._post "
                               "or the bot's _api, and stop the bot's threads before the test ends.")
        return real_request(self, method, url, *args, **kwargs)
    requests.Session.request = request
