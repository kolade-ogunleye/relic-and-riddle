"""A map-data server that is briefly down is asked again (24 Dec 2026: one HTTP 503 stopped the whole CI run)."""
import pytest
import requests

from scripts import fetch_geodata as fg


class _Answer:
    def __init__(self, status):
        self.status_code = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)

    def iter_content(self, _size):
        yield b"map"


def _server(monkeypatch, *answers):
    left, waits = list(answers), []

    def get(*_a, **_k):
        got = left.pop(0)
        if isinstance(got, Exception):
            raise got
        return _Answer(got)
    monkeypatch.setattr(fg.requests, "get", get)
    monkeypatch.setattr(fg.time, "sleep", waits.append)
    return left, waits


def test_a_server_that_is_briefly_down_is_asked_again(monkeypatch):
    left, waits = _server(monkeypatch, 503, requests.ConnectionError("cut"), 200)
    assert fg.download("https://example.org/x") == b"map"
    assert waits == [10, 30] and not left


def test_a_server_that_stays_down_fails_in_the_end(monkeypatch):
    left, waits = _server(monkeypatch, *[503] * (len(fg.WAITS) + 1))
    with pytest.raises(requests.HTTPError):
        fg.download("https://example.org/x")
    assert waits == list(fg.WAITS) and not left


@pytest.mark.parametrize("status", [404, 429])
def test_any_other_answer_is_final(monkeypatch, status):
    _left, waits = _server(monkeypatch, status, 200)
    with pytest.raises(requests.HTTPError):
        fg.download("https://example.org/x")
    assert waits == []
