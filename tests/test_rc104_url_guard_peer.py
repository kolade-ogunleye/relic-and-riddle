"""rc104, security: an answer that came from an address that is not public is refused unread.

Audit of rc103 (security-6): src/url_guard.py checked a host name's addresses, and the HTTP library looked the name
up again when it connected; a name that changed its answer between the two was not caught. follow() now reads the
address the answer's connection really reached. No connection is opened here.
"""
import ipaddress
from types import SimpleNamespace

import pytest
import requests

from src import url_guard


def answer(peer=None, redirect="", proxy=None, tunnel=None, closed=None, where="connection"):
    """An answer of the HTTP library as far as the guard reads it. `peer`: the address its connection reached."""
    sock = None if peer is None else SimpleNamespace(getpeername=lambda: peer)
    raw = SimpleNamespace(**{where: SimpleNamespace(sock=sock, proxy=proxy, _tunnel_host=tunnel)})
    return SimpleNamespace(raw=raw, is_redirect=bool(redirect), headers={"Location": redirect} if redirect else {},
                           close=lambda: closed.append(1) if closed is not None else None, body="the page")


def any_host(url):
    return url.startswith("https://")


@pytest.mark.parametrize("peer", [("127.0.0.1", 443), ("10.0.0.7", 443), ("192.168.1.20", 443),
                                  ("169.254.169.254", 443), ("100.64.0.1", 443), ("::1", 443, 0, 0),
                                  ("fe80::1%eth0", 443, 0, 3),
                                  ("::ffff:10.0.0.7", 443, 0, 0), ("fd00::5", 443, 0, 0), ("0.0.0.0", 443)])
def test_an_answer_from_an_address_that_is_not_public_is_closed_and_refused(peer):
    closed = []
    with pytest.raises(url_guard.RefusedURL, match="it came from an address that is not public") as refused:
        url_guard.follow("https://pages.example.org/a?token=1", lambda u, **kw: answer(peer, closed=closed),
                         allowed=any_host)
    assert closed == [1]
    assert "pages.example.org" in str(refused.value) and "token" not in str(refused.value)
    assert peer[0] not in str(refused.value)      # what is inside is not said back


@pytest.mark.parametrize("peer", [("93.184.216.34", 443), ("2606:2800:220:1:248:1893:25c8:1946", 443, 0, 0)])
def test_an_answer_from_a_public_address_is_handed_on(peer):
    got = url_guard.follow("https://pages.example.org/a", lambda u, **kw: answer(peer), allowed=any_host)
    assert got.body == "the page"


def test_a_redirect_hop_that_reached_a_private_address_ends_the_chain():
    asked, closed = [], []

    def request(url, **kw):
        asked.append(url)
        return (answer(("93.184.216.34", 443), redirect="https://moved.example.org/b", closed=closed) if len(asked) == 1
                else answer(("10.0.0.7", 443), closed=closed))
    with pytest.raises(url_guard.RefusedURL, match="moved.example.org"):
        url_guard.follow("https://pages.example.org/a", request, allowed=any_host)
    assert asked == ["https://pages.example.org/a", "https://moved.example.org/b"] and closed == [1, 1]


def test_the_redirect_itself_is_not_read_when_it_came_from_a_private_address():
    asked = []

    def request(url, **kw):
        asked.append(url)
        return answer(("10.0.0.7", 443), redirect="https://next.example.org/")
    with pytest.raises(url_guard.RefusedURL):
        url_guard.follow("https://pages.example.org/a", request, allowed=any_host)
    assert asked == ["https://pages.example.org/a"]       # its Location was never followed


@pytest.mark.parametrize("resp", [
    answer(None),                                            # the connection was already let go
    answer(("10.0.0.7", 3128), proxy="http://10.0.0.7:3128"),      # a proxy: the peer is the proxy
    answer(("10.0.0.7", 3128), tunnel="pages.example.org"),
    answer("not a tuple"), answer(()), answer((5, 443)), answer(("not an address", 443)),
    SimpleNamespace(), SimpleNamespace(raw=None), object(), None, "text",
    SimpleNamespace(raw=SimpleNamespace(connection=SimpleNamespace(
        sock=SimpleNamespace(getpeername=lambda: (_ for _ in ()).throw(OSError("closed"))), proxy=None,
        _tunnel_host=None))),
])
def test_a_peer_that_cannot_be_known_is_none_and_never_an_error(resp):
    assert url_guard.peer_address(resp) is None
    if resp is not None and not isinstance(resp, str):
        assert url_guard.follow("https://pages.example.org/a", lambda u, **kw: resp, allowed=any_host) is resp


def test_the_peer_is_read_from_either_name_the_library_keeps_its_connection_under():
    for where in ("connection", "_connection"):
        assert url_guard.peer_address(answer(("10.0.0.7", 443), where=where)) == ipaddress.ip_address("10.0.0.7")


def test_the_installed_http_library_keeps_the_peer_where_the_guard_reads_it():
    """The library's own objects, as a streamed answer holds them; no connection is opened (the socket is a
    stand-in: the suite opens none, loopback included). A library that renames these would make the guard blind,
    and this test says so."""
    from urllib3.connection import HTTPConnection, HTTPSConnection
    from urllib3.response import HTTPResponse

    def held(kind, peer=None, proxy=None):
        """(a streamed answer as requests hands it on, its connection, what was closed)."""
        conn, closed = kind("pages.example.org"), []
        assert conn.sock is None and conn.proxy is None and not conn._tunnel_host      # the names the guard reads
        if peer:
            conn.sock = SimpleNamespace(getpeername=lambda: peer, close=lambda: closed.append(1))
        conn.proxy = proxy
        resp = requests.Response()
        resp.raw = HTTPResponse(body=b"", preload_content=False, connection=conn)
        assert resp.raw.connection is conn
        return resp, conn, closed

    for kind in (HTTPConnection, HTTPSConnection):
        resp, conn, closed = held(kind)
        assert url_guard.peer_address(resp) is None            # not connected: not known
        resp, conn, closed = held(kind, ("10.0.0.7", 443))
        assert url_guard.peer_address(resp) == ipaddress.ip_address("10.0.0.7")
        with pytest.raises(url_guard.RefusedURL, match="not public"):
            url_guard.follow("https://pages.example.org/a", lambda u, r=resp, **kw: r, allowed=any_host)
        assert closed == [1] and conn.sock is None             # the library's own close: the connection is gone
        resp, conn, closed = held(kind, ("93.184.216.34", 443))
        assert url_guard.follow("https://pages.example.org/a", lambda u, r=resp, **kw: r, allowed=any_host) is resp
        assert closed == []                                    # a public answer is handed on open, to be read
        resp, conn, closed = held(kind, ("10.0.0.7", 3128), proxy="http://10.0.0.7:3128")
        assert url_guard.peer_address(resp) is None            # behind a proxy the peer is the proxy


def test_a_refused_url_is_still_refused_before_anything_is_asked():
    asked = []
    with pytest.raises(url_guard.RefusedURL, match="refusing to request"):
        url_guard.follow("https://127.0.0.1/a", lambda u, **kw: asked.append(u))
    assert asked == []
