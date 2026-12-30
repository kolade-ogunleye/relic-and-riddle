"""rc104, security: the one-time YouTube sign-in takes no secret on the command line and shows no token.

Audit of rc103 (security-5): scripts/youtube_analytics_auth.py took --client-secret as an argument (shell history,
the process list) and printed the secret and the new refresh token. Google and the browser are stand-ins here.
"""
import importlib.util
import io
import os
import stat
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
SECRET, REFRESH = "GOCSPX-stand-in-client-secret", "1//stand-in-refresh-token"


@pytest.fixture
def auth(monkeypatch):
    spec = importlib.util.spec_from_file_location("youtube_analytics_auth",
                                                  ROOT / "scripts" / "youtube_analytics_auth.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.delenv(module.SECRET_NAME, raising=False)
    return module


class Request:
    """One GET as the listener's handler reads it, without a socket (the suite opens no connection, loopback
    included)."""

    def __init__(self, path: str):
        self.sent = b""
        self._asked = f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode()

    def makefile(self, mode, bufsize=None):
        return io.BytesIO(self._asked)

    def sendall(self, data):
        self.sent += bytes(data)


def consent(auth, monkeypatch, token_answer, status=200):
    """The browser gives its consent at once: the script's own handler is given the request Google would send it.
    Google's token answer is `token_answer`. Returns what was sent."""
    posted, servers = {}, []

    class Server:
        def __init__(self, address, handler):
            assert address[0] == "127.0.0.1"          # never listening on another interface
            self.handler = handler
            servers.append(self)

        def handle_request(self):
            pass

        def server_close(self):
            pass

    def open_browser(url):
        asked = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        posted["consent_url"] = url
        back = "/?" + urllib.parse.urlencode({"state": asked["state"][0], "code": "the-code"})
        request = Request(back)
        servers[0].handler(request, ("127.0.0.1", 50000), servers[0])
        posted["page"] = request.sent.decode()

    def post(url, data, timeout):
        posted["data"] = dict(data)
        return SimpleNamespace(status_code=status, json=lambda: token_answer, text=str(token_answer))
    monkeypatch.setattr(auth.http.server, "HTTPServer", Server)
    monkeypatch.setattr(auth.webbrowser, "open", open_browser)
    monkeypatch.setattr(auth.requests, "post", post)
    return posted


def run(auth, argv):
    return auth.main(argv)


def test_the_secret_is_no_command_line_argument(auth, capsys):
    with pytest.raises(SystemExit):
        auth.main(["--client-id", "an-id", "--client-secret", SECRET])
    assert "unrecognized arguments" in capsys.readouterr().err
    source = (ROOT / "scripts" / "youtube_analytics_auth.py").read_text(encoding="utf-8")
    assert "add_argument(\"--client-secret\"" not in source and "getpass" in source


def test_the_secret_comes_from_the_environment_or_a_prompt_that_does_not_show_it(auth):
    asked = []

    def ask(words):
        asked.append(words)
        return f"  {SECRET}\n"
    assert auth.client_secret({auth.SECRET_NAME: f" {SECRET} "}, ask) == SECRET and asked == []
    assert auth.client_secret({}, ask) == SECRET and asked == ["Client secret (not shown as you type): "]
    assert auth.client_secret({auth.SECRET_NAME: "  "}, lambda words: "") == ""
    assert auth.getpass.getpass is __import__("getpass").getpass


def test_the_three_lines_go_to_a_private_file_and_nothing_secret_is_shown(auth, monkeypatch, tmp_path, capsys):
    posted = consent(auth, monkeypatch, {"refresh_token": REFRESH, "access_token": "ya29.stand-in"})
    monkeypatch.setattr(auth.getpass, "getpass", lambda words: SECRET)
    out = tmp_path / "kept.env"
    assert run(auth, ["--client-id", "an-id", "--out", str(out)]) == 0
    assert posted["data"]["client_secret"] == SECRET and posted["data"]["code"] == "the-code"
    assert "Done. You can close this tab" in posted["page"] and SECRET not in posted["page"]
    assert SECRET not in posted["consent_url"]
    assert out.read_bytes().decode("utf-8") == (
        f"YOUTUBE_ANALYTICS_CLIENT_ID=an-id\nYOUTUBE_ANALYTICS_CLIENT_SECRET={SECRET}\n"
        f"YOUTUBE_ANALYTICS_REFRESH_TOKEN={REFRESH}\n")
    shown = capsys.readouterr()
    for secret in (SECRET, REFRESH, "ya29.stand-in"):
        assert secret not in shown.out and secret not in shown.err
    assert str(out) in shown.out and "delete that file" in shown.out


def test_the_file_is_for_its_owner_alone(auth, tmp_path):
    out = tmp_path / "kept.env"
    auth.save(out, {"A": "1"})
    assert out.read_bytes() == b"A=1\n"
    if os.name == "posix":                         # Windows keeps no such bits: the home folder's own rights hold there
        assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_a_file_that_is_there_is_never_written_over(auth, monkeypatch, tmp_path, capsys):
    out = tmp_path / "kept.env"
    out.write_bytes(b"EARLIER=1\n")
    with pytest.raises(FileExistsError):
        auth.save(out, {"A": "1"})
    opened = []
    monkeypatch.setattr(auth.webbrowser, "open", opened.append)
    monkeypatch.setattr(auth.getpass, "getpass", lambda words: opened.append("asked") or SECRET)
    assert auth.main(["--client-id", "an-id", "--out", str(out)]) == 1
    assert opened == [] and out.read_bytes() == b"EARLIER=1\n"      # before the secret is asked and the browser opens
    assert "is already there" in capsys.readouterr().err


def test_no_secret_given_ends_before_the_browser_opens(auth, monkeypatch, tmp_path, capsys):
    opened = []
    monkeypatch.setattr(auth.webbrowser, "open", opened.append)
    monkeypatch.setattr(auth.getpass, "getpass", lambda words: "  ")
    assert auth.main(["--client-id", "an-id", "--out", str(tmp_path / "kept.env")]) == 1
    assert opened == [] and "No client secret was given." in capsys.readouterr().err


@pytest.mark.parametrize("answer, status, says", [
    ({"error": "invalid_grant", "error_description": f"bad {SECRET}"}, 400, "HTTP 400: invalid_grant"),
    ({"access_token": "ya29.stand-in"}, 200, "HTTP 200"),
    (["not", "an", "object"], 200, "HTTP 200"),
])
def test_a_refusal_of_googles_is_said_by_its_code_and_writes_nothing(auth, monkeypatch, tmp_path, capsys, answer,
                                                                    status, says):
    consent(auth, monkeypatch, answer, status)
    monkeypatch.setattr(auth.getpass, "getpass", lambda words: SECRET)
    out = tmp_path / "kept.env"
    assert run(auth, ["--client-id", "an-id", "--out", str(out)]) == 1
    shown = capsys.readouterr()
    assert says in shown.err and SECRET not in shown.err + shown.out and "ya29" not in shown.err + shown.out
    assert not out.exists()


def test_the_default_file_is_in_the_home_folder_not_in_the_checkout(auth):
    source = (ROOT / "scripts" / "youtube_analytics_auth.py").read_text(encoding="utf-8")
    assert "default=Path.home() / OUT_NAME" in source and auth.OUT_NAME == "youtube_analytics_auth.env"
    assert "print(f\"YOUTUBE_ANALYTICS" not in source


def test_the_script_inventory_says_what_the_script_does_now():
    """Review of rc104: the inventory's last column still said the refresh token is printed and nothing written."""
    readme = (ROOT / "scripts" / "README.md").read_text(encoding="utf-8")
    (row,) = [line for line in readme.splitlines() if line.startswith("| `youtube_analytics_auth.py`")]
    assert "prints a refresh token" not in row and "writes nothing" not in row and "printed values" not in row
    assert "shows no secret and no token" in row and "youtube_analytics_auth.env" in row
