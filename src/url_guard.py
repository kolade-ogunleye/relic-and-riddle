"""
src/url_guard.py
================
Server-side request forgery guard for URLs that come from untrusted data (QF-44): the pages a Wikipedia article
cites (src/free_evidence.page_text) and the image files museum and Commons searches name (commons.download_jpeg,
image_gen._download_reference, footage.download).

Every hop is checked before it is requested: HTTPS on the default port, a host that is neither a private, loopback,
link-local or otherwise non-public address nor a local name, and (per caller) one of the provider's hosts.
Redirects are never followed by the HTTP library; follow() takes each Location by hand and checks it the same way.
A host name is resolved and refused when any of its addresses is not public (an internal name, or a public name
pointed at 127.0.0.1). The library resolves again when it connects, so a name may change its answer between the
two lookups. follow() therefore looks at the answer's own connection (peer_address) before handing it on: an answer
whose peer is known and is not a public address is closed unread and refused.

What that does and does not close (audit of rc103, security-6):
- of an answer whose peer is known and not public, nothing is read or returned: not its status, its headers or
  its body;
- the request line itself has been sent by then (a GET or HEAD without a body, with the caller's headers). The
  connection is HTTPS with certificate checks, so it got that far only if the host at that address holds a valid
  certificate for the public name;
- the peer is read from the answer's connection while the library still holds it (an HTTP/1.1 answer that keeps
  its connection), and otherwise from the socket the answer's unread body still comes through (an answer with
  "Connection: close", an HTTP/1.0 answer: the library has let the connection go by then, the body's socket
  stays). Measured on loopback against the pinned requests and urllib3, plain and over TLS, in
  tests/test_rc104_url_guard_peer.py. That covers every answer that is handed on with a body to read, which is
  how every body is fetched here (a streamed GET: free_evidence.page_text, the image downloads, the credits page);
- NOT judged: a redirect's own answer (any 3xx) and an answer that was not streamed (the HEAD before a cited
  page). The library has read those to their end and let go of the socket before follow() sees them, so their
  peer cannot be known. Of a redirect only the Location is used, and only as the next hop: that hop is checked
  before it is asked, and its answer is judged like any other. The HEAD's Content-Type only decides whether the
  streamed GET is made, and that GET is judged;
- NOT judged: anything through a proxy (HTTP, CONNECT or SOCKS). The peer is the proxy there, so it says nothing;
- a peer that cannot be known is "not known" (None), never a refusal: the answer is handed on as before rc104.
Connecting to the checked address itself (an adapter that pins it and keeps the name for the certificate) would
also keep the request line back; it was left because it reaches into the HTTP library's connection pool for every
caller's own request function, and cannot be proven here without a live rebinding name.
"""

import ipaddress
import re
import socket
from collections.abc import Callable
from urllib.parse import urljoin, urlparse

MAX_HOPS = 5
# Names that only mean something on a local network (RFC 6761/6762/8375 and common internal suffixes).
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".intranet", ".corp", ".localdomain")
_NUMERIC_LABEL = re.compile(r"^(0x[0-9a-f]*|[0-9]+)$")


class RefusedURL(ValueError):
    """A URL (or a redirect hop) the guard will not request."""


def _address(text: str) -> ipaddress._BaseAddress | None:
    try:
        return ipaddress.ip_address(text.strip("[]").split("%")[0])
    except ValueError:
        return None


def _not_public(addr: ipaddress._BaseAddress) -> bool:
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        addr = mapped
    return not addr.is_global or addr.is_multicast or addr.is_reserved or addr.is_unspecified


def _addresses(host: str) -> list[str]:
    """Every address the host name resolves to; [] when it does not resolve (the request then fails on its own)."""
    try:
        return [info[4][0] for info in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)]
    except (OSError, UnicodeError):
        return []


def public_host(host: str, resolve: bool = True) -> bool:
    """Whether `host` is a public internet host: not empty, not a local name, not an address (in any spelling) in a
    private, loopback, link-local, shared, reserved or multicast range, and (with `resolve`) not a name that
    resolves to one."""
    host = (host or "").strip().rstrip(".").lower()
    if not host or host == "localhost" or host.endswith(_LOCAL_SUFFIXES):
        return False
    addr = _address(host)
    if addr is not None:
        return not _not_public(addr)
    labels = host.split(".")
    if len(labels) < 2 or all(_NUMERIC_LABEL.match(label) for label in labels):
        return False  # a bare intranet name, or an address in decimal, octal or hex ("2130706433", "0x7f.1")
    if resolve:
        return not any(_not_public(a) for a in (_address(x) for x in _addresses(host)) if a is not None)
    return True


def _body_socket(raw: object) -> object | None:
    """The socket an answer's unread body still comes through, by the names the HTTP library keeps it under
    (urllib3's answer, http.client's answer, its buffered reader, the reader's SocketIO, the socket). None when
    any of them is missing: the body was read to its end, or the library changed."""
    found = raw
    for name in ("_fp", "fp", "raw", "_sock"):
        found = getattr(found, name, None)
        if found is None:
            return None
    return found


def _socks(conn: object, pool: object) -> bool:
    kw = getattr(pool, "conn_kw", None)
    return bool(getattr(conn, "_socks_options", None) or (isinstance(kw, dict) and kw.get("_socks_options")))


def peer_address(resp: object) -> ipaddress._BaseAddress | None:
    """The address the answer's connection really reached; None when it cannot be known (the answer was read to its
    end and its socket let go, a proxy stands between, or this is no answer of the HTTP library). Never raises.

    Read from the connection the answer still holds; when the library has already let that go ("Connection: close",
    HTTP/1.0), from the socket its unread body comes through. The second way has no connection to ask about a
    proxy, so it is taken only when the answer's pool is there and says that it has none."""
    try:
        raw = getattr(resp, "raw", None)
        conn = getattr(raw, "connection", None) or getattr(raw, "_connection", None)
        pool = getattr(raw, "_pool", None)
        if (getattr(conn, "proxy", None) is not None or getattr(conn, "_tunnel_host", None)
                or getattr(pool, "proxy", None) is not None or _socks(conn, pool)):
            return None
        sock = getattr(conn, "sock", None)
        if sock is None and pool is not None:
            sock = _body_socket(raw)
        if sock is None:
            return None
        peer = sock.getpeername()
        return _address(peer[0]) if isinstance(peer, tuple) and peer and isinstance(peer[0], str) else None
    except Exception:  # noqa: BLE001 - an unknown peer is "not known", never a failed download
        return None


def checked(url: str, host_allowed: Callable[[str], bool], resolve: bool = True) -> bool:
    """HTTPS, default port, no credentials in the URL, a host `host_allowed` accepts and public_host() accepts."""
    try:
        parsed = urlparse(url or "")
        port = parsed.port
    except ValueError:
        return False
    host = parsed.hostname or ""
    return (parsed.scheme == "https" and port in (None, 443) and not parsed.username and not parsed.password
            and host_allowed(host) and public_host(host, resolve=resolve))


def follow(url: str, request: Callable[..., object], allowed: Callable[[str], bool] | None = None,
           max_hops: int = MAX_HOPS, **kwargs):
    """The response for `url`, following at most `max_hops` redirects by hand: each hop must pass `allowed` (default:
    checked() with any public host) before `request(hop, allow_redirects=False, **kwargs)` is made. Raises
    RefusedURL for a refused hop or too many redirects."""
    allowed = allowed or (lambda u: checked(u, lambda host: True))
    for _ in range(max_hops + 1):
        if not allowed(url):
            parsed = urlparse(url or "")
            raise RefusedURL(f"refusing to request {parsed.scheme}://{parsed.hostname}")
        resp = request(url, allow_redirects=False, **kwargs)
        close = getattr(resp, "close", None)
        peer = peer_address(resp)
        if peer is not None and _not_public(peer):   # the name answered differently when the library connected
            if callable(close):
                close()
            parsed = urlparse(url or "")
            raise RefusedURL(f"refusing the answer of {parsed.scheme}://{parsed.hostname}: it came from an address "
                             "that is not public")
        if not getattr(resp, "is_redirect", False):
            return resp
        location = (getattr(resp, "headers", None) or {}).get("Location", "")
        if callable(close):
            close()
        url = urljoin(url, location)
    raise RefusedURL("too many redirects")
