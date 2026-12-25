"""A made-up GitHub for tests: the Git Data API's repository, branch, commit, tree and blob questions over objects kept
in memory, with git's own digests. It stands in for requests' Session.send, so the real library makes every request (its
headers, its sign-in, a .netrc) and nothing leaves the machine. `seen` holds each request; `before` and `answer` let a
test act just before a question, or answer it otherwise."""
import base64
import hashlib
import io
import json
import re

import requests

TOKEN = "github_pat_" + "11MADEUP0" * 6
REPOSITORY = "example-org/example-org.github.io"
HOST = "https://api.github.com"


def blob_sha(content: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(content) + content).hexdigest()


class GitHub:
    def __init__(self, monkeypatch, files, branch="pages"):
        self.trees, self.blobs, self.commits, self.seen = {}, {}, {}, []
        self.branches, self.branch, self.token = {}, branch, TOKEN
        self.may_write, self.protected, self.ends = True, False, "2027-12-24 06:00:00 UTC"
        self.limit = {}
        self.before = self.answer = None
        self.push(files, "seed")
        monkeypatch.setattr(requests.sessions.Session, "send", lambda session, request, **kw: self._send(request, kw))

    # ---- the repository's own side
    def push(self, files, message="by hand", keep=False):
        """Another writer's commit: `files` ({path: text}) as the whole branch, or (keep) on top of it."""
        held = {**(self.files() if keep else {}), **{p: t.encode("utf-8") for p, t in files.items()}}
        parents = [self.branches[self.branch]] if self.branch in self.branches else []
        self.branches[self.branch] = self._commit(self._tree(held), parents, message, {"name": "Hand"})

    def files(self, commit=None):
        tree = self.trees[self.commits[commit or self.branches[self.branch]]["tree"]]
        return {path: self.blobs[sha] for path, sha in tree.items()}

    def text(self, path):
        return self.files()[path].decode("utf-8")

    @property
    def log(self):
        out, at = [], self.branches[self.branch]
        while at:
            out.append(self.commits[at])
            at = (self.commits[at]["parents"] or [None])[0]
        return out

    def _tree(self, held):
        for content in held.values():
            self.blobs[blob_sha(content)] = content
        listed = {path: blob_sha(content) for path, content in sorted(held.items())}
        sha = hashlib.sha1(json.dumps(listed).encode()).hexdigest()
        self.trees[sha] = listed
        return sha

    def _commit(self, tree, parents, message, who):
        said = {"tree": tree, "parents": parents, "message": message, "author": who}
        sha = hashlib.sha1((json.dumps(said) + str(len(self.commits))).encode()).hexdigest()
        self.commits[sha] = said
        return sha

    def _level(self, sha, whole):
        """A tree's rows, as GitHub lists them; the trees below it can be asked for by their digest."""
        rows, below = [], {}
        for path, blob in self.trees[sha].items():
            head, _, rest = path.partition("/")
            if rest:
                below.setdefault(head, {})[rest] = blob
            if whole or not rest:
                rows.append({"path": path, "mode": "100644", "type": "blob", "sha": blob})
        for name, listed in below.items():
            under = self._tree({p: self.blobs[s] for p, s in listed.items()})
            rows.append({"path": name, "mode": "040000", "type": "tree", "sha": under})
        return {"sha": sha, "tree": rows, "truncated": False}

    # ---- the answers
    def _send(self, request, kw):
        assert request.url.startswith(HOST + "/"), request.url
        assert kw["verify"] is not False and kw["timeout"] and not kw["allow_redirects"]
        body = json.loads(request.body) if request.body else None
        path = request.url.removeprefix(f"{HOST}/repos/{REPOSITORY}")
        self.seen.append((request.method, path, body, dict(request.headers)))
        if self.before:
            self.before(request.method, path, body)
        said = self.answer(request.method, path, body) if self.answer else None
        status, answer, headers = said or self._say(request.method, path, body, request.headers.get("Authorization"))
        out = requests.Response()
        out.status_code, out.url, out.request = status, request.url, request
        out.headers.update(headers)
        out.raw = io.BytesIO(answer if isinstance(answer, bytes) else json.dumps(answer).encode())
        return out

    def _say(self, method, path, body, signed):
        headers = {"github-authentication-token-expiration": self.ends} if self.ends else {}

        def no(status, message):
            return status, {"message": message}, headers
        if self.limit:
            return 403, {"message": "API rate limit exceeded"}, self.limit
        if signed != f"Bearer {self.token}":
            return 401, {"message": "Bad credentials"}, {}
        if path.startswith("https"):
            return no(404, "Not Found")
        if method != "GET" and not self.may_write:
            return no(403, "Resource not accessible by personal access token")
        if path == "":
            return 200, {"full_name": REPOSITORY}, headers
        if method == "GET":
            found = re.fullmatch(r"/git/ref/heads/(.+)", path)
            if found:
                sha = self.branches.get(found[1])
                return ((200, {"ref": f"refs/heads/{found[1]}", "object": {"type": "commit", "sha": sha}}, headers)
                        if sha else no(404, "Not Found"))
            kind, sha = re.fullmatch(r"/git/(commits|trees|blobs)/([0-9a-f]{40})(?:\?recursive=1)?", path).groups()
            if sha not in getattr(self, kind):
                return no(404, "Not Found")
            if kind == "commits":
                return 200, {"sha": sha, "tree": {"sha": self.commits[sha]["tree"]}}, headers
            if kind == "trees":
                return 200, self._level(sha, path.endswith("recursive=1")), headers
            return 200, {"sha": sha, "encoding": "base64",
                         "content": base64.encodebytes(self.blobs[sha]).decode()}, headers
        if path == "/git/blobs":
            assert body["encoding"] == "utf-8"
            sha = blob_sha(body["content"].encode("utf-8"))
            self.blobs[sha] = body["content"].encode("utf-8")
            return 201, {"sha": sha}, headers
        if path == "/git/trees":
            held = {p: self.blobs[s] for p, s in self.trees[body["base_tree"]].items()}
            held.update({row["path"]: row["content"].encode("utf-8") for row in body["tree"]})
            return 201, self._level(self._tree(held), False), headers
        if path == "/git/commits":
            sha = self._commit(body["tree"], body["parents"], body["message"], body["author"])
            return 201, {"sha": sha, "tree": {"sha": body["tree"]},
                         "parents": [{"sha": p} for p in body["parents"]]}, headers
        assert (method, path) == ("PATCH", f"/git/refs/heads/{self.branch}") and body["force"] is False
        if self.protected:
            return no(422, "Repository rule violations found")
        if self.commits[body["sha"]]["parents"] != [self.branches[self.branch]]:
            return no(422, "Update is not a fast forward")
        self.branches[self.branch] = body["sha"]
        return 200, {"ref": f"refs/heads/{self.branch}", "object": {"type": "commit", "sha": body["sha"]}}, headers
