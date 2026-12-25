"""
src/github_branch.py
====================
One channel's section of a site's publishing branch on GitHub, read and written through the REST API over https
(rc92; src/credits_page.py is its only caller). Production's service account has no git and no key file: one token
in the settings is all this needs. It is a fine-grained token of that one repository, with the permission "Contents:
Read and write".

  head       the branch's newest commit
  read       the section's files as the branch has them (There)
  blob       one file's content, checked against its digest
  put        every changed file in one commit on top of what `read` saw. The branch moves only forward: where another
             channel's commit came first GitHub refuses, Overtaken is raised, and the caller reads again

The tree GitHub made is read back before the branch moves: the files are ours byte for byte, and nothing outside the
section changed. The token goes out in one header, to https://api.github.com alone, and never into a message, a URL or
an exception. What GitHub answers is never repeated in a message either: each failure has plain words of its own.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any, TypeVar
from urllib.parse import urlsplit

import requests
from requests.auth import AuthBase

HOST = "api.github.com"
API_VERSION = "2026-03-10"                    # GitHub keeps a version for 24 months after the next one; then HTTP 410
FILE = re.compile(r"(?:[a-z0-9][a-z0-9-]{0,63}/)?(?:index\.html|credits\.json)")   # all this program keeps in a section
SECTION = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?")
_FOLDER = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_SHA = re.compile(r"[0-9a-f]{40}")
_REPOSITORY = re.compile(r"(?:git@github\.com:|ssh://git@github\.com/|ssh://git@ssh\.github\.com:443/|"
                         r"https://github\.com/)([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?")
READ_SECONDS, WRITE_SECONDS = 30, 60          # the whole of one question, however slowly its answer comes
ANSWER_MAX = 16 * 1024 * 1024                 # an answer larger than this is not read on
COMMIT_MAX = 16 * 1024 * 1024                 # all the changed files of one commit
WRITE_CHECK = "Credits pages: a check that the token may write.\n"
_LIMITED = {"until": 0.0}                     # GitHub asked for no more questions until then (epoch seconds)
T = TypeVar("T")

TOKEN_GUIDE = "docs/credits-page.md, \"Connecting production\""


class PageProblem(RuntimeError):
    """The page cannot be published or relied on; the message says why, in plain words."""


class Unanswered(PageProblem):
    """GitHub gave no answer that says anything about the settings: a limit, an outage, no network."""


class TryAgain(Unanswered):
    """The same, and another try may do."""


class Overtaken(TryAgain):
    """Another commit reached the branch first."""


def within(seconds: float, work: Callable[[list[Any]], T], late: PageProblem) -> T:
    """What `work` returns or raises, or `late` once `seconds` are over. The library limits each wait for the next bytes
    and never the whole (slow headers, a body that drips), so the reading runs in a thread of its own that is left
    behind when its time is over: what comes late is never used. `work` puts its open answer into the list it is given,
    so that it can be closed then."""
    until = time.monotonic() + seconds
    said: list[tuple[T | None, BaseException | None]] = []
    opened: list[Any] = []

    def run() -> None:
        try:
            said.append((work(opened), None))
        except BaseException as e:  # noqa: BLE001 - raised again by the caller, whose thread it belongs to
            said.append((None, e))
    reader = threading.Thread(target=run, name="credits-page", daemon=True)
    reader.start()
    reader.join(seconds)
    if reader.is_alive() or time.monotonic() > until:
        for answer in opened:   # its connection is closed, so that the thread ends too
            threading.Thread(target=answer.close, daemon=True).start()
        raise late
    value, error = said[0]
    if error is not None:
        raise error
    return value   # type: ignore[return-value]


def blob_sha(content: bytes) -> str:
    """The digest git names this content by."""
    return hashlib.sha1(b"blob %d\0" % len(content) + content, usedforsecurity=False).hexdigest()


def repository(remote: str) -> str:
    """"owner/name" of a GitHub repository's address (git@github.com:owner/name.git, ssh:// or https://)."""
    found = _REPOSITORY.fullmatch(remote or "")
    if not found or found[2] in (".", ".."):   # never repeated: a token may have been pasted into it
        raise PageProblem("CREDITS_PAGE_GIT_REMOTE does not name a repository on GitHub "
                          "(git@github.com:<organisation>/<repository>.git)")
    return f"{found[1]}/{found[2]}"


def _checked_token(token: str) -> str:
    if not token:
        raise PageProblem(f"CREDITS_PAGE_TOKEN is empty: the token is missing ({TOKEN_GUIDE})")
    if re.match(r"gh[pousr]_", token):
        raise PageProblem("CREDITS_PAGE_TOKEN is not a fine-grained token: a classic one reaches every repository of "
                          f"its owner and is not used. Make a fine-grained one ({TOKEN_GUIDE})")
    if not re.fullmatch(r"github_pat_[A-Za-z0-9_]{20,240}", token):   # also keeps it out of the library's own error
        raise PageProblem("CREDITS_PAGE_TOKEN is not a whole token as GitHub shows it (it begins with github_pat_)")
    return token


class _Bearer(AuthBase):
    """The token as the request's own sign-in: a header alone would give way to a .netrc of this machine."""

    def __init__(self, token: str) -> None:
        self._token = token

    def __call__(self, request: Any) -> Any:
        request.headers["Authorization"] = f"Bearer {self._token}"
        return request


@dataclass
class There:
    """A section as one commit of the branch has it."""

    section: str
    commit: str
    tree: str
    top: dict[str, tuple[str, str]]     # the branch's own top level: {name: (mode, digest)}, every channel's
    files: dict[str, str]               # {path in the section: digest}, of the kinds this program writes
    rest: dict[str, tuple[str, str]]    # {path in the section: (mode, digest)} of everything else there
    folders: set[str]                   # the section's folders, whatever they hold: each name is taken


class Branch:
    """The publishing branch, for one publishing that is over by `until` (time.monotonic())."""

    def __init__(self, remote: str, name: str, token: str, until: float) -> None:
        self.repository = repository(remote)
        if name.casefold() in ("main", "master"):
            raise PageProblem("CREDITS_PAGE_GIT_BRANCH is main or master: the pages have a publishing branch of their "
                              "own")
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9_-]|\.(?!\.)){0,99}", name) or name.endswith((".", ".lock")):
            raise PageProblem("CREDITS_PAGE_GIT_BRANCH is not a plain branch name")
        self.name, self.until = name, until
        self.token_ends: datetime | None = None
        self._auth = _Bearer(_checked_token(token))

    # ------------------------------------------------------------ one question
    def _ask(self, method: str, path: str, body: dict[str, Any] | None = None,
             others: tuple[int, ...] = ()) -> tuple[int, dict[str, Any]]:
        """(status, answer) of one question about the repository. Every status but success and `others` raises."""
        held = _LIMITED["until"]
        if time.time() < held:
            raise self._limited(held)
        seconds = min(READ_SECONDS if method == "GET" else WRITE_SECONDS, self.until - time.monotonic())
        slow = TryAgain("GitHub answered too slowly")
        if seconds <= 0:
            raise slow
        status, headers, content = within(seconds, partial(self._send, method, path, body), slow)
        ends = str(headers.get("github-authentication-token-expiration") or "").replace("UTC", "+0000")
        try:
            self.token_ends = datetime.strptime(ends.strip(), "%Y-%m-%d %H:%M:%S %z")
        except ValueError:
            pass   # a token without an end, or a date of another form: no date is said
        if status not in (200, 201, *others):
            raise self._refused(status, headers, content, method)
        try:
            answer = json.loads(content)
        except (ValueError, RecursionError):
            answer = None
        if not isinstance(answer, dict):
            raise TryAgain("GitHub's answer could not be understood")
        return status, answer

    def _send(self, method: str, path: str, body: dict[str, Any] | None,
              opened: list[Any]) -> tuple[int, Any, bytes]:
        """The bare request. A redirect (a renamed repository) is followed on GitHub's own API host only."""
        from .url_guard import RefusedURL, follow

        def ours(url: str) -> bool:
            parts = urlsplit(url)
            return (parts.scheme == "https" and parts.hostname == HOST and parts.port in (None, 443)
                    and not parts.username and not parts.password)
        try:
            answer: Any = follow(f"https://{HOST}/repos/{self.repository}{path}", partial(requests.request, method),
                                 ours, 3, json=body, auth=self._auth, timeout=(10, READ_SECONDS), stream=True,
                                 verify=True, headers={"Accept": "application/vnd.github+json",
                                                       "User-Agent": "credits-publisher",
                                                       "X-GitHub-Api-Version": API_VERSION})
            opened.append(answer)
            try:
                content = b""
                for chunk in answer.iter_content(65536):
                    content += chunk
                    if len(content) > ANSWER_MAX:
                        raise PageProblem("GitHub's answer is larger than expected")
                return answer.status_code, answer.headers, content
            finally:
                answer.close()
        except requests.exceptions.SSLError:
            raise PageProblem("GitHub's certificate could not be verified: nothing was sent") from None
        except requests.RequestException as e:   # its text may hold the request: only its kind is said
            raise TryAgain(f"GitHub could not be reached ({type(e).__name__})") from None
        except OSError as e:   # not the network: the library could not read its certificates (REQUESTS_CA_BUNDLE)
            raise PageProblem("this machine cannot open a checked connection to GitHub: its certificate file is "
                              f"missing or cannot be read ({type(e).__name__})") from None
        except (RefusedURL, ValueError):
            raise PageProblem("GitHub's API leads to another address, which is not followed") from None

    @staticmethod
    def _limited(until: float) -> Unanswered:
        from .local_time import until_words
        return Unanswered(f"GitHub's limit is reached: no more questions until {until_words(until)}")

    def _refused(self, status: int, headers: Any, content: bytes, method: str) -> PageProblem:
        """What a status that is no success means, in plain words; GitHub's own text is read and never repeated."""
        if status == 429 or status == 403 and (headers.get("x-ratelimit-remaining") == "0" or headers.get("Retry-After")
                                               or b"rate limit" in content[:20_000].lower()):
            now, until = time.time(), 0.0
            for name, start in (("Retry-After", now), ("x-ratelimit-reset", 0.0)):
                try:
                    until = max(until, start + float(headers.get(name)))
                except (TypeError, ValueError):
                    continue
                break
            _LIMITED["until"] = min(max(until, now + 60), now + 3600)   # GitHub's limits are by the hour
            return self._limited(_LIMITED["until"])
        if status == 401:
            return PageProblem("GitHub does not accept the token: it has expired, was revoked, or is not whole. Make a "
                               f"new one ({TOKEN_GUIDE})")
        if status == 403 or status == 404 and method != "GET":
            return PageProblem(f"the token may not {'read' if method == 'GET' else 'write'} {self.repository}: it "
                               "needs that repository selected and the permission Contents: Read and write, and an "
                               f"organisation may have to approve it first ({TOKEN_GUIDE})")
        if status == 404:
            return PageProblem(f"GitHub has no repository {self.repository}, or the token has no access to it")
        if status == 410:
            return PageProblem("GitHub no longer offers this version of its API: the program needs an update")
        if status >= 500:
            return TryAgain(f"GitHub has a fault of its own (HTTP {status})")
        return PageProblem(f"GitHub refused the request (HTTP {status})")

    # ------------------------------------------------------------ reading
    def head(self) -> str:
        status, answer = self._ask("GET", f"/git/ref/heads/{self.name}", others=(404, 409))
        if status != 200:   # 409: the repository is empty
            self._ask("GET", "")   # says so itself when the repository is what is missing
            raise PageProblem(f"the repository {self.repository} has no branch {self.name}")
        target = answer.get("object")
        if answer.get("ref") != f"refs/heads/{self.name}" or not isinstance(target, dict) \
                or target.get("type") != "commit":
            raise TryAgain("GitHub's answer could not be understood")
        return _sha(target)

    def _tree(self, sha: str, whole: bool = False) -> dict[str, tuple[str, str]]:
        """{path: (mode, digest)} of a tree: its own level, or (whole) every file below it, folders left out."""
        answer = self._ask("GET", f"/git/trees/{sha}" + ("?recursive=1" if whole else ""))[1]
        return {path: said for path, said in _entries(answer).items() if not whole or said[0] != "040000"}

    def read(self, section: str) -> There:
        if not SECTION.fullmatch(section):
            raise PageProblem("CREDITS_PAGE_CHANNEL_SLUG is not a section name (small letters, digits, hyphens)")
        commit = self.head()
        answer = self._ask("GET", f"/git/commits/{commit}")[1]
        if answer.get("sha") != commit:
            raise TryAgain("GitHub's answer could not be understood")
        tree = _sha(answer.get("tree"))
        top = self._tree(tree)
        if section in top and top[section][0] != "040000":
            raise PageProblem(f"the branch has a file where the section {section} belongs")
        inside = self._tree(top[section][1], whole=True) if section in top else {}
        files = {path: sha for path, (mode, sha) in inside.items() if FILE.fullmatch(path) and mode == "100644"}
        rest = {path: said for path, said in inside.items() if path not in files}
        folders = {path.split("/")[0] for path in inside if "/" in path}
        return There(section, commit, tree, top, files, rest, {f for f in folders if _FOLDER.fullmatch(f)})

    def blob(self, sha: str) -> bytes:
        answer = self._ask("GET", f"/git/blobs/{sha}")[1]
        try:
            content = base64.b64decode(str(answer.get("content") or ""))
        except ValueError:
            content = b""
        if blob_sha(content) != sha:
            raise TryAgain("a page came back from GitHub damaged")
        return content

    # ------------------------------------------------------------ writing
    def may_write(self) -> None:
        """Proves that the token may write, or raises: one stored text that no commit names, so no page, branch or
        history shows it. It is the same text each time, which GitHub keeps once. Reading proves nothing: every token
        reads every public repository."""
        sha = _sha(self._ask("POST", "/git/blobs", {"content": WRITE_CHECK, "encoding": "utf-8"})[1])
        if sha != blob_sha(WRITE_CHECK.encode("utf-8")):
            raise TryAgain("GitHub's answer could not be understood")

    def put(self, there: There, files: dict[str, bytes], message: str, name: str, email: str) -> str:
        """Commits what differs from `there` among `files` ({path in the section: content}) and moves the branch to it.
        Returns the commit, "" when nothing differs. Nothing is ever taken off the branch."""
        new = {path: blob_sha(content) for path, content in files.items() if there.files.get(path) != blob_sha(content)}
        if not new:
            return ""
        if not SECTION.fullmatch(there.section) or not all(FILE.fullmatch(path) for path in new):
            raise PageProblem("a file outside this channel's section is never written")
        if sum(len(files[path]) for path in new) > COMMIT_MAX:
            raise PageProblem("the changed pages are larger than one publishing may be")
        tree = _sha(self._ask("POST", "/git/trees", {"base_tree": there.tree, "tree": [
            {"path": f"{there.section}/{path}", "mode": "100644", "type": "blob",
             "content": files[path].decode("utf-8")}
            for path in sorted(new)]})[1])
        self._check(there, new, tree)
        who = {"name": name, "email": email}
        answer = self._ask("POST", "/git/commits", {"message": message, "tree": tree, "parents": [there.commit],
                                                    "author": who, "committer": who})[1]
        commit, parents = _sha(answer), answer.get("parents")
        if _sha(answer.get("tree")) != tree or not isinstance(parents, list) \
                or [_sha(p) for p in parents] != [there.commit]:
            raise TryAgain("GitHub's answer could not be understood")
        status, answer = self._ask("PATCH", f"/git/refs/heads/{self.name}", {"sha": commit, "force": False},
                                   others=(409, 422))
        if status in (200, 201):
            if _sha(answer.get("object")) != commit:
                raise TryAgain("GitHub's answer could not be understood")
            return commit
        if self.head() != there.commit or "fast forward" in str(answer.get("message")).lower().replace("-", " "):
            raise Overtaken("another channel published at the same moment")
        raise PageProblem(f"GitHub does not let the token change the branch {self.name}: a rule of the repository "
                          "protects it")

    def _check(self, there: There, new: dict[str, str], tree: str) -> None:
        """The tree GitHub made, read back: every other name of the branch as it was, and the section as it was but for
        `new`."""
        top = self._tree(tree)
        mode, sha = top.pop(there.section, ("", ""))
        others = {path: said for path, said in there.top.items() if path != there.section}
        inside = self._tree(sha, whole=True) if mode == "040000" and top == others else {}
        wanted = {**there.rest, **{path: ("100644", sha) for path, sha in {**there.files, **new}.items()}}
        if inside != wanted:
            raise TryAgain("GitHub did not store the pages as they were sent: nothing was published")


def _sha(said: Any) -> str:
    sha = said.get("sha") if isinstance(said, dict) else None
    if not isinstance(sha, str) or not _SHA.fullmatch(sha):
        raise TryAgain("GitHub's answer could not be understood")
    return sha


def _entries(answer: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """{path: (mode, digest)} of a tree's answer, which must be whole."""
    rows = answer.get("tree")
    if answer.get("truncated") is not False or not isinstance(rows, list):
        raise TryAgain("GitHub's answer could not be understood")
    out = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("path"), str) or not isinstance(row.get("mode"), str):
            raise TryAgain("GitHub's answer could not be understood")
        out[row["path"]] = (row["mode"], _sha(row))
    return out
