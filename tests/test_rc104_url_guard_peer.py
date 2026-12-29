"""rc104, security: an answer that came from an address that is not public is refused unread.

Audit of rc103 (security-6): src/url_guard.py checked a host name's addresses, and the HTTP library looked the name
up again when it connected; a name that changed its answer between the two was not caught. follow() now reads the
address the answer's connection really reached.

The second half asks the installed HTTP library itself, over loopback (127.0.0.1 only, a server of this file's own,
plain and with a certificate made here): the first review found the guard blind for every answer with
"Connection: close", every HTTP/1.0 answer and every redirect, which hand-built stand-ins of the library's objects
could not show.
"""
import _socket
import datetime
import http.server
import ipaddress
import socket
import ssl
import threading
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
    """The library's own objects, as a streamed answer holds them, with a stand-in socket (the answers of a real
    connection are in the loopback tests below)."""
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


# ------------------------------------------------------------------ the installed library, over loopback
LOOPBACK = ipaddress.ip_address("127.0.0.1")


def everywhere(url):
    return True


@pytest.fixture
def loopback(monkeypatch):
    """The suite refuses every connection (conftest.no_real_services); these tests may reach 127.0.0.1, and nothing
    else."""
    def connect(self, address):
        if not (isinstance(address, tuple) and address and address[0] == "127.0.0.1"):
            raise RuntimeError("Tests may not open real network connections; this one may reach loopback only.")
        return _socket.socket.connect(self, address)
    monkeypatch.setattr(socket.socket, "connect", connect)


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    """(certificate file, key file) of a self-signed certificate for 127.0.0.1, made here and valid for a day."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(hours=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(LOOPBACK)]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    folder = tmp_path_factory.mktemp("loopback_tls")
    cert_file, key_file = folder / "cert.pem", folder / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return cert_file, key_file


@pytest.fixture
def served(loopback, certificate):
    """served(protocol, close, tls=False, moved=0) -> (address, session, the paths that were asked): a server on a
    free loopback port that answers every path with 200 and a body it has not been asked to finish, the first
    `moved` requests with a 302 to /next instead."""
    servers, sessions = [], []

    def start(protocol="HTTP/1.1", close=False, tls=False, moved=0, size=100_000):
        asked = []

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = protocol

            def answer(self):
                asked.append(self.path)
                redirect = len(asked) <= moved
                self.send_response(302 if redirect else 200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", "0" if redirect else str(size))
                if redirect:
                    self.send_header("Location", "/next")
                if close:
                    self.send_header("Connection", "close")
                self.end_headers()
                if not redirect and self.command == "GET":
                    try:
                        self.wfile.write(b"x" * size)
                    except OSError:
                        pass                     # the guard hung up on it unread: what the test is about

            do_GET = do_HEAD = answer

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        server.handle_error = lambda *args: None
        if tls:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(str(certificate[0]), str(certificate[1]))
            server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        session = requests.Session()
        session.trust_env = False                # no proxy of the machine's own, no certificate bundle of its own
        session.verify = str(certificate[0]) if tls else True
        sessions.append(session)
        return f"http{'s' if tls else ''}://127.0.0.1:{server.server_port}", session, asked

    yield start
    for session in sessions:
        session.close()
    for server in servers:
        server.shutdown()
        server.server_close()


ANSWERS = [("HTTP/1.1", False), ("HTTP/1.1", True), ("HTTP/1.0", False), ("HTTP/1.0", True)]
ANSWER_IDS = ["1.1 keep-alive", "1.1 Connection: close", "1.0", "1.0 Connection: close"]


@pytest.mark.parametrize("tls", [False, True], ids=["plain", "tls"])
@pytest.mark.parametrize("protocol, close", ANSWERS, ids=ANSWER_IDS)
def test_a_streamed_answers_peer_is_known_however_the_server_ends_its_connection(served, protocol, close, tls):
    base, session, asked = served(protocol, close, tls)
    with session.get(base + "/page", stream=True, allow_redirects=False, timeout=10) as resp:
        assert resp.status_code == 200
        assert url_guard.peer_address(resp) == LOOPBACK
    assert asked == ["/page"]


@pytest.mark.parametrize("tls", [False, True], ids=["plain", "tls"])
@pytest.mark.parametrize("protocol, close", ANSWERS, ids=ANSWER_IDS)
def test_a_streamed_answer_from_loopback_is_closed_unread_and_refused(served, protocol, close, tls):
    base, session, asked = served(protocol, close, tls)
    handed = []

    def request(url, **kw):
        handed.append(session.get(url, stream=True, timeout=10, **kw))
        return handed[-1]
    with pytest.raises(url_guard.RefusedURL, match="it came from an address that is not public"):
        url_guard.follow(base + "/page", request, allowed=everywhere)
    assert asked == ["/page"] and len(handed) == 1
    assert handed[0].raw.closed and not handed[0]._content_consumed      # hung up on, its body never read


@pytest.mark.parametrize("tls", [False, True], ids=["plain", "tls"])
@pytest.mark.parametrize("protocol, close", ANSWERS, ids=ANSWER_IDS)
def test_a_redirects_own_answer_is_not_judged_and_the_hop_it_names_is(served, protocol, close, tls):
    """What the module says of a 3xx, measured: the library has read it and let go, so its peer is not known; the
    hop it names is asked (it passed `allowed`), and that answer is judged."""
    base, session, asked = served(protocol, close, tls, moved=1)
    with session.get(base + "/first", stream=True, allow_redirects=False, timeout=10) as moved:
        assert moved.status_code == 302 and url_guard.peer_address(moved) is None
    base, session, asked = served(protocol, close, tls, moved=1)
    handed = []

    def request(url, **kw):
        handed.append(session.get(url, stream=True, timeout=10, **kw))
        return handed[-1]
    with pytest.raises(url_guard.RefusedURL, match="it came from an address that is not public"):
        url_guard.follow(base + "/first", request, allowed=everywhere)
    assert asked == ["/first", "/next"] and [r.status_code for r in handed] == [302, 200]
    assert handed[1].raw.closed and not handed[1]._content_consumed


def test_a_redirect_to_a_hop_that_is_not_allowed_is_refused_before_it_is_asked(served):
    base, session, asked = served(moved=1)
    with pytest.raises(url_guard.RefusedURL, match="refusing to request"):
        url_guard.follow(base + "/first", lambda u, **kw: session.get(u, stream=True, timeout=10, **kw),
                         allowed=lambda u: u.endswith("/first"))
    assert asked == ["/first"]


@pytest.mark.parametrize("tls", [False, True], ids=["plain", "tls"])
def test_an_answer_that_was_not_streamed_is_not_judged_and_is_handed_on(served, tls):
    """The HEAD before a cited page (free_evidence): read to its end by the library, its peer not known."""
    base, session, asked = served(tls=tls)
    head = url_guard.follow(base + "/page", lambda u, **kw: session.head(u, timeout=10, **kw), allowed=everywhere)
    assert head.status_code == 200 and url_guard.peer_address(head) is None
    assert head.headers["Content-Type"] == "text/html" and asked == ["/page"]


@pytest.mark.parametrize("protocol, close", ANSWERS, ids=ANSWER_IDS)
def test_through_a_proxy_nothing_is_judged_however_the_proxy_ends_its_connection(served, protocol, close):
    """The peer is the proxy (here on loopback, as a proxy inside a network is on a private address): judging it
    would refuse every download behind one."""
    proxy, session, asked = served(protocol, close)
    session.proxies = {"http": proxy}
    resp = url_guard.follow("http://pages.example.org/page",
                            lambda u, **kw: session.get(u, stream=True, timeout=10, **kw), allowed=everywhere)
    assert resp.status_code == 200 and url_guard.peer_address(resp) is None
    assert asked == ["http://pages.example.org/page"]             # the proxy was asked, for the page's whole address
    assert len(resp.content) == 100_000
    resp.close()


def test_the_body_socket_is_not_asked_without_a_pool_that_says_it_has_no_proxy():
    """Hand-built, for the ways no server shows: the connection is gone and so is the pool (a proxy cannot be ruled
    out), the pool names a proxy, or it is a SOCKS pool."""
    def left(pool):
        sock = SimpleNamespace(getpeername=lambda: ("10.0.0.7", 443))
        fp = SimpleNamespace(fp=SimpleNamespace(raw=SimpleNamespace(_sock=sock)))
        return SimpleNamespace(raw=SimpleNamespace(connection=None, _connection=None, _fp=fp, _pool=pool))
    assert url_guard.peer_address(left(SimpleNamespace(proxy=None, conn_kw={}))) == ipaddress.ip_address("10.0.0.7")
    assert url_guard.peer_address(left(None)) is None
    assert url_guard.peer_address(left(SimpleNamespace(proxy="http://10.0.0.7:3128", conn_kw={}))) is None
    assert url_guard.peer_address(left(SimpleNamespace(proxy=None, conn_kw={"_socks_options": {"x": 1}}))) is None


def test_the_loopback_tests_can_reach_nothing_else(loopback):
    with pytest.raises(RuntimeError, match="loopback only"):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.connect(("192.0.2.1", 443))
