"""One-time consent for YouTube's audience-retention reports (src/youtube_analytics.py).

Run on your own machine (it opens your browser), signed in as the YouTube channel's owner:

    python scripts/youtube_analytics_auth.py --client-id <id>

The client is an OAuth client of type "Desktop app" in a Google Cloud project with the YouTube Analytics API
enabled (console.cloud.google.com: APIs & Services). It asks for one scope, yt-analytics.readonly, which reads
reports and cannot change anything.

The client secret is asked for without showing it as you type (or read from the environment variable
YOUTUBE_ANALYTICS_CLIENT_SECRET): never a command-line argument, which would stay in the shell's history and stand
in the process list while this runs. The three lines for production's .env are written to a file only you can read
(--out, by default youtube_analytics_auth.env in your home folder) and are not shown: copy them into the .env, then
delete the file.
"""
from __future__ import annotations

import argparse
import getpass
import http.server
import os
import secrets
import sys
import threading
import urllib.parse
import webbrowser
from collections.abc import Callable, Mapping
from pathlib import Path

import requests

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"
SECRET_NAME = "YOUTUBE_ANALYTICS_CLIENT_SECRET"
OUT_NAME = "youtube_analytics_auth.env"


def client_secret(environ: Mapping[str, str], ask: Callable[[str], str]) -> str:
    """The client secret from the environment, else typed at a prompt that does not show it."""
    return (environ.get(SECRET_NAME) or "").strip() or ask("Client secret (not shown as you type): ").strip()


def save(path: Path, values: Mapping[str, str]) -> None:
    """The lines for the .env, in a new file that only its owner may read and write. A file that is already there
    is never written over or added to (FileExistsError): it may hold an earlier sign-in's values."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
        out.write("".join(f"{name}={value}\n" for name, value in values.items()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--client-id", required=True)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--out", type=Path, default=Path.home() / OUT_NAME,
                        help="the new file the three lines are written to (never shown, never written over)")
    args = parser.parse_args(argv)
    if not (1024 <= args.port <= 65535):
        parser.error("--port must be between 1024 and 65535")
    if args.out.exists():   # before the browser opens: a consent whose token could not be kept is wasted
        print(f"{args.out} is already there. Move or delete it, or name another file with --out.", file=sys.stderr)
        return 1
    secret = client_secret(os.environ, getpass.getpass)
    if not secret:
        print("No client secret was given.", file=sys.stderr)
        return 1

    redirect = f"http://127.0.0.1:{args.port}/"
    state = secrets.token_urlsafe(24)
    got: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # the stdlib's handler name
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if query.get("state", [""])[0] == state and query.get("code"):
                got["code"] = query["code"][0]
                message = "Done. You can close this tab and return to the terminal."
            else:
                got["error"] = query.get("error", ["no code or a mismatched state"])[0]
                message = f"Consent not completed: {got['error']}"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(message.encode())

        def log_message(self, *a):  # quiet
            pass

    server = http.server.HTTPServer(("127.0.0.1", args.port), Handler)
    thread = threading.Thread(target=server.handle_request, daemon=True)
    thread.start()
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": args.client_id, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state})
    print("Opening your browser for Google's consent page. If it does not open, visit:\n" + url + "\n")
    webbrowser.open(url)
    thread.join(timeout=300)
    server.server_close()
    if "code" not in got:
        print(f"No consent received: {got.get('error', 'timed out after 5 minutes')}", file=sys.stderr)
        return 1
    r = requests.post(TOKEN_URL, data={"code": got["code"], "client_id": args.client_id,
                                       "client_secret": secret, "redirect_uri": redirect,
                                       "grant_type": "authorization_code"}, timeout=30)
    try:
        answer = r.json()
    except ValueError:
        answer = {}
    if r.status_code >= 400 or not isinstance(answer, dict) or "refresh_token" not in answer:
        # Google's own words for the refusal, never the answer's text: a partial answer may hold a token
        why = str(answer.get("error") or "") if isinstance(answer, dict) else ""
        print(f"Google did not issue a refresh token (HTTP {r.status_code}{': ' + why[:80] if why else ''}).",
              file=sys.stderr)
        return 1
    try:
        save(args.out, {"YOUTUBE_ANALYTICS_CLIENT_ID": args.client_id, SECRET_NAME: secret,
                        "YOUTUBE_ANALYTICS_REFRESH_TOKEN": str(answer["refresh_token"])})
    except OSError as e:
        print(f"The three lines could not be written to {args.out} ({type(e).__name__}). Nothing was shown; run this "
              "again with another --out.", file=sys.stderr)
        return 1
    print(f"Done. The three lines for production's .env are in:\n  {args.out}\nCopy them into the .env (they are "
          "not shown here), then delete that file.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
