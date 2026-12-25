"""rc92: the credits pages are published through GitHub's API with one token of the settings, since production's service
account has no git by design (scripts/release_check.py) and is to have no key file. One commit a publishing, on top of
whatever other channels published, never forced; only this channel's section; the token in no output of any kind. The
made-up GitHub is tests/fake_github.py: no request of these tests leaves the machine."""
import datetime
import json
import logging
import re
import subprocess
import traceback
from pathlib import Path

import pytest
import requests

from src import config, github_branch
from tests import test_rc91_credits_page as rc91
from tests.fake_github import REPOSITORY, TOKEN, GitHub, blob_sha
from tests.test_rc91_credits_page import _approved, _envelope, _publish

page_on, web, stone = rc91.page_on, rc91.web, rc91.stone   # its fixtures
ROOT = Path(__file__).resolve().parents[1]
SEED = {"index.html": "root, kept by hand", "README.md": "ours", "other/index.html": "theirs",
        "other/a/index.html": "their page", "st/index.html": "a first page by hand"}
NOW = datetime.date(2027, 6, 1)


@pytest.fixture
def github(page_on, monkeypatch):
    monkeypatch.setattr(config, "CREDITS_PAGE_GIT_REMOTE", f"git@github.com:{REPOSITORY}.git")
    monkeypatch.setattr(config, "CREDITS_PAGE_GIT_BRANCH", "pages")
    monkeypatch.setattr(config, "CREDITS_PAGE_TOKEN", TOKEN)
    monkeypatch.setitem(github_branch._LIMITED, "until", 0.0)
    monkeypatch.setattr(page_on.time, "sleep", lambda s: None)
    return GitHub(monkeypatch, SEED)


def _refused(page_on, db):
    """What a publishing that fails says; the token is in no part of it."""
    with pytest.raises(page_on.PageProblem) as said:
        _publish(page_on, db)
    assert TOKEN not in "".join(traceback.format_exception(said.value)) and TOKEN[:24] not in str(said.value)
    return str(said.value)


def _writes(github):
    return [(method, path) for method, path, *_ in github.seen if method != "GET"]


# ------------------------------------------------------------------------------------------------ one publishing
def test_one_commit_for_all_files_of_this_channels_section_only(github, page_on, stone):
    assert _publish(page_on, stone[0]) == ["stone-city"]
    assert _writes(github) == [("POST", "/git/trees"), ("POST", "/git/commits"), ("PATCH", "/git/refs/heads/pages")]
    files = github.files()
    assert {p for p, content in files.items() if SEED.get(p, "").encode() != content} == {
        "st/index.html", "st/stone-city/index.html", "st/stone-city/credits.json"}
    assert {p: files[p].decode() for p in SEED if p != "st/index.html"} == {
        p: t for p, t in SEED.items() if p != "st/index.html"}
    assert b"Ann Lee" in files["st/stone-city/index.html"]
    who = {"name": config.CREDITS_PAGE_COMMIT_NAME, "email": config.CREDITS_PAGE_COMMIT_EMAIL}
    sent = next(body for method, path, body, _ in github.seen if path == "/git/commits")
    assert sent["author"] == sent["committer"] == who and github.log[0]["author"] == who
    assert len(github.log) == 2 and github.log[0]["message"] == "st: stone-city"


def test_the_pages_are_this_hosts_files_byte_for_byte(github, page_on, stone):
    _publish(page_on, stone[0])
    section = page_on.section_dir()
    here = {f"st/{f.relative_to(section).as_posix()}": f.read_bytes() for f in section.rglob("*") if f.is_file()}
    assert here == {p: c for p, c in github.files().items() if p.startswith("st/")}
    assert not any(b"\r" in content for content in here.values())


def test_no_commit_when_nothing_changed(github, page_on, stone):
    _publish(page_on, stone[0])
    github.seen.clear()
    _publish(page_on, stone[0])
    assert len(github.log) == 2 and not _writes(github)
    assert not any("/git/blobs/" in path for _, path, *_ in github.seen)          # nor is a file fetched again


def test_this_hosts_copy_is_the_branchs_again_before_each_publishing(github, page_on, stone):
    """A new machine gets the earlier episodes; what a failed publishing left here goes; only our section comes."""
    _publish(page_on, stone[0])
    section = page_on.section_dir()
    github.push({"st/older/credits.json": json.dumps({"title": "Older", "versions": [], "episode": "x"}),
                 "st/art/logo.svg": "<svg/>"}, keep=True)
    (section / "left-over").mkdir()
    (section / "left-over" / "credits.json").write_text("{", encoding="utf-8")
    (section / "stone-city" / "index.html").unlink()
    _publish(page_on, stone[0])
    assert not (section / "left-over").exists() and (section / "stone-city" / "index.html").is_file()
    assert "Older" in github.text("st/index.html") and "older" in github.text("st/index.html")
    assert github.text("st/art/logo.svg") == "<svg/>"                                      # not ours to touch
    assert page_on.slug_for("art") == "art-2"                                              # and its name is taken
    assert sorted(p.name for p in Path(config.CREDITS_SITE_DIR).iterdir()) == ["st"]


def test_a_link_in_this_hosts_copy_is_never_deleted_through(github, page_on, stone, tmp_path):
    section, elsewhere = page_on.section_dir(), tmp_path / "elsewhere"
    section.mkdir(parents=True)
    elsewhere.mkdir()
    (elsewhere / "kept.txt").write_text("x", encoding="utf-8")
    try:
        import _winapi
        _winapi.CreateJunction(str(elsewhere), str(section / "gone"))
    except ImportError:
        (section / "gone").symlink_to(elsewhere, target_is_directory=True)
    try:
        _publish(page_on, stone[0])
    except (page_on.PageProblem, OSError):
        pass
    assert (elsewhere / "kept.txt").is_file()


# ------------------------------------------------------------------------------------------------ the attack list
def test_the_token_is_in_no_output_of_a_whole_publishing(github, page_on, stone, caplog, capsys):
    import main
    caplog.set_level(logging.DEBUG)
    _publish(page_on, stone[0])
    main.credits_pages_command(stone[0], "status", [], None, False)
    for _, path, body, headers in github.seen:
        assert headers["Authorization"] == f"Bearer {TOKEN}" and TOKEN not in path + json.dumps(body)
        assert {v for k, v in headers.items() if TOKEN in v} == {f"Bearer {TOKEN}"}
    written = [f.read_bytes() for f in Path(config.CREDITS_SITE_DIR).rglob("*") if f.is_file()]
    shown = capsys.readouterr()
    assert TOKEN not in caplog.text + shown.out + shown.err and not any(TOKEN.encode() in w for w in written)
    with stone[0]._conn() as conn:
        assert TOKEN not in "\n".join(conn.iterdump())


def test_the_token_is_masked_whole_in_every_log_line(monkeypatch):
    from src.env_sync import is_secret
    from src.ops import SecretMasker
    monkeypatch.setattr(config, "CREDITS_PAGE_TOKEN", TOKEN, raising=False)
    assert SecretMasker().mask(f"Bearer {TOKEN}, again {TOKEN}") == "Bearer ***, again ***"
    monkeypatch.setattr(config, "CREDITS_PAGE_TOKEN", "", raising=False)       # one no setting names is masked too
    assert SecretMasker().mask(f"x {TOKEN} ghp_{'a1' * 18}") == "x *** ***"
    assert is_secret("CREDITS_PAGE_TOKEN")


@pytest.mark.parametrize("bad, says", [
    ("", "missing"), ("ghp_" + "a" * 36, "fine-grained"), ("github_pat_short", "not a whole token"),
    (TOKEN + "\n" + "X: y", "not a whole token"), (TOKEN + "ñ", "not a whole token")])
def test_a_token_that_cannot_be_one_is_never_sent(github, page_on, stone, monkeypatch, bad, says):
    monkeypatch.setattr(config, "CREDITS_PAGE_TOKEN", bad)
    said = _refused(page_on, stone[0])
    assert says in said and not github.seen and (not bad or bad not in said)


def test_a_netrc_of_the_machine_does_not_replace_the_token(github, page_on, stone, monkeypatch, tmp_path):
    (tmp_path / "netrc").write_text("machine api.github.com login someone password else\n", encoding="utf-8")
    monkeypatch.setenv("NETRC", str(tmp_path / "netrc"))
    assert _publish(page_on, stone[0]) == ["stone-city"]


@pytest.mark.parametrize("remote", [
    f"git@github.com:{REPOSITORY}.git", f"git@github.com:{REPOSITORY}", f"ssh://git@github.com/{REPOSITORY}.git",
    f"ssh://git@ssh.github.com:443/{REPOSITORY}.git", f"https://github.com/{REPOSITORY}.git",
    f"https://github.com/{REPOSITORY}/"])
def test_the_remote_keeps_its_forms(remote):
    assert github_branch.repository(remote) == REPOSITORY


@pytest.mark.parametrize("remote", [
    "https://github.com.example.net/a/b.git", "git@example.net:a/b.git", "git@github.com:a/../b.git",
    "git@github.com:a/..",
    f"https://x:{TOKEN}@github.com/a/b.git", "https://github.com/a/b?c", "a/b", "git@github.com:a/b.git\nx"])
def test_a_remote_that_names_no_github_repository_is_refused_and_not_repeated(remote):
    with pytest.raises(github_branch.PageProblem) as said:
        github_branch.repository(remote)
    assert remote not in str(said.value) and TOKEN not in str(said.value)


@pytest.mark.parametrize("name, value", [
    ("CREDITS_PAGE_GIT_BRANCH", "main"), ("CREDITS_PAGE_GIT_BRANCH", "Master"),
    ("CREDITS_PAGE_GIT_BRANCH", "refs/heads/main"),
    ("CREDITS_PAGE_GIT_BRANCH", "heads/../main"), ("CREDITS_PAGE_GIT_BRANCH", ""),
    ("CREDITS_PAGE_CHANNEL_SLUG", "../other"),
    ("CREDITS_PAGE_CHANNEL_SLUG", "a/../other"), ("CREDITS_PAGE_CHANNEL_SLUG", "."), ("CREDITS_PAGE_CHANNEL_SLUG", "")])
def test_main_and_another_channels_section_are_never_written(github, page_on, stone, monkeypatch, name, value):
    monkeypatch.setattr(config, name, value)
    _refused(page_on, stone[0])
    assert not _writes(github) and len(github.log) == 1


@pytest.mark.parametrize("path", ["../other/index.html", "../index.html", "a/../../index.html", "/index.html",
                                  "a\\index.html",
                                  "a/b/index.html", "script.js", "A/index.html", "a/index.html\n"])
def test_a_file_outside_the_section_is_never_sent(github, path):
    branch = github_branch.Branch(config.CREDITS_PAGE_GIT_REMOTE, "pages", TOKEN, float("inf"))
    there = branch.read("st")
    with pytest.raises(github_branch.PageProblem, match="outside"):
        branch.put(there, {path: b"x"}, "m", "n", "e")
    assert not _writes(github)


@pytest.mark.parametrize("path", ["../../../escaped.html", "..\\..\\escaped.html", "C:/escaped.html", "/escaped.html",
                                  "../escaped/index.html"])
def test_a_name_on_the_branch_cannot_leave_this_hosts_folder(github, page_on, stone, tmp_path, path):
    github.push({f"st/{path}": "x"}, keep=True)
    before = {p for p in tmp_path.rglob("*") if "escaped" in p.name}
    _publish(page_on, stone[0])
    assert {p for p in tmp_path.rglob("*") if "escaped" in p.name} == before and github.text(f"st/{path}") == "x"


def _overtake(github, times):
    """Another channel publishes just before our push, `times` times."""
    came = []

    def before(method, path, body):
        if method == "PATCH" and len(came) < times:
            came.append(1)
            github.push({f"other/new{len(came)}.html": "theirs, just now"}, keep=True)
    github.before = before
    return came


def test_two_channels_at_once_both_stay(github, page_on, stone):
    came = _overtake(github, 2)
    assert _publish(page_on, stone[0]) == ["stone-city"]
    assert len(came) == 2 and github.text("other/new1.html") == github.text("other/new2.html") == "theirs, just now"
    assert "Ann Lee" in github.text("st/stone-city/index.html")
    assert [c["message"] for c in github.log] == ["st: stone-city", "by hand", "by hand", "seed"]


def test_a_race_lost_four_times_is_given_up_and_never_forced(github, page_on, stone):
    came = _overtake(github, 99)
    assert "another channel" in _refused(page_on, stone[0])
    assert len(came) == page_on.PUSHES == 4 and "st/stone-city/index.html" not in github.files()
    assert all(body["force"] is False for method, _, body, _ in github.seen if method == "PATCH")
    github.before = None
    assert _publish(page_on, stone[0]) == ["stone-city"]                                   # the next one goes through


def test_an_answer_lost_on_the_way_makes_no_second_commit(github, page_on, stone):
    """The branch moved and the answer never came: the next try finds the pages there."""
    lost = []

    def answer(method, path, body):
        if method == "PATCH" and not lost:
            lost.append(1)
            github._say(method, path, body, f"Bearer {TOKEN}")
            raise requests.ConnectionError("reset")
        return None
    github.answer = answer
    assert _publish(page_on, stone[0]) == ["stone-city"] and len(github.log) == 2


WRONG = [b"<html>hello</html>", b"[]", b"{}", b"null", b"\xff\xfe", b"[" * 200_000, b'{"sha": "../../x"}',
         {"ref": "refs/heads/main", "object": {"type": "commit", "sha": "a" * 40}},
         {"sha": "a" * 40, "tree": [], "truncated": True}, {"sha": "a" * 40, "tree": [{"path": 1}], "truncated": False},
         {"sha": "a" * 40, "tree": {"sha": "b" * 40}, "parents": []}, {"content": "eHg="}]


@pytest.mark.parametrize("where", ["GET /git/ref", "GET /git/commits", "GET /git/trees", "GET /git/blobs",
                                   "POST /git/trees", "POST /git/commits"])
@pytest.mark.parametrize("wrong", range(len(WRONG)))
def test_a_200_with_a_wrong_body_publishes_nothing(github, page_on, stone, where, wrong):
    method, start = where.split()
    github.answer = lambda m, path, body: (200, WRONG[wrong], {}) if m == method and path.startswith(start) else None
    _refused(page_on, stone[0])
    assert len(github.log) == 1 and not any(m == "PATCH" for m, *_ in github.seen)


@pytest.mark.parametrize("how", ["another channel's file", "the root index", "our page"])
def test_a_tree_that_is_not_the_one_sent_is_never_published(github, page_on, stone, how):
    def answer(method, path, body):
        if (method, path) != ("POST", "/git/trees"):
            return None
        held = {**github.files(), **{r["path"]: r["content"].encode() for r in body["tree"]}}
        held[{"another channel's file": "other/index.html", "the root index": "index.html",
              "our page": "st/stone-city/index.html"}[how]] = b"changed\r\n"
        return 201, github._level(github._tree(held), False), {}
    github.answer = answer
    assert "not store" in _refused(page_on, stone[0])
    assert len(github.log) == 1


def test_a_page_changed_by_hand(github, page_on, stone):
    """The page is made from its record: a hand's change to the page is put right, a damaged record stops us."""
    _publish(page_on, stone[0])
    good = github.text("st/stone-city/index.html")
    github.push({"st/stone-city/index.html": "<p>by hand</p>"}, keep=True)
    _publish(page_on, stone[0])
    assert github.text("st/stone-city/index.html") == good and len(github.log) == 4
    github.push({"st/stone-city/credits.json": "{ by hand"}, keep=True)
    commits = len(github.log)
    said = _refused(page_on, stone[0])
    assert said and len(github.log) == commits


def test_a_larger_answer_than_expected_is_not_read_on(github, page_on, stone, monkeypatch):
    monkeypatch.setattr(github_branch, "ANSWER_MAX", 1000)
    github.answer = lambda *a: (200, b" " * 200_000, {})
    assert "larger" in _refused(page_on, stone[0]) and len(github.seen) == 1


# ------------------------------------------------------------------------------------------------ redirects, time
def test_a_renamed_repository_is_followed_on_githubs_api_only(github, page_on, stone):
    old, at = "https://api.github.com/repositories/77", f"https://api.github.com/repos/{REPOSITORY}"

    def answer(method, path, body):
        if path.startswith(old):
            return github._say(method, path.removeprefix(old), body, f"Bearer {TOKEN}")
        return 307, b"", {"Location": old + path.removeprefix(at)}
    github.answer = answer
    assert _publish(page_on, stone[0]) == ["stone-city"]


@pytest.mark.parametrize("to", ["https://example.net/x", "http://api.github.com/x", "https://api.github.com:8443/x",
                                "https://api.github.com@example.net/x", "https://u:p@api.github.com/x", "https://[bad/x"])
def test_the_token_goes_to_no_other_address(github, page_on, stone, to):
    github.answer = lambda *a: (302, b"", {"Location": to})
    assert "another address" in _refused(page_on, stone[0]) and len(github.seen) == 1


def test_a_server_that_drips_is_given_up(github, page_on, stone, monkeypatch):
    import threading
    import time
    monkeypatch.setattr(github_branch, "READ_SECONDS", 0.3)
    monkeypatch.setattr(page_on, "PUSHES", 1)
    held = threading.Event()
    github.answer = lambda *a: held.wait(20) and None
    started = time.monotonic()
    assert "too slowly" in _refused(page_on, stone[0])
    held.set()
    assert time.monotonic() - started < 10


def test_all_the_tries_of_a_publishing_share_one_time(github, page_on, stone, monkeypatch):
    monkeypatch.setattr(page_on, "PUBLISH_SECONDS", -1)
    assert "too slowly" in _refused(page_on, stone[0]) and not github.seen


# ------------------------------------------------------------------------------------------------ plain words
def _set(name, value):
    return lambda github, monkeypatch: setattr(github, name, value)


@pytest.mark.parametrize("make, says", [
    (_set("token", "revoked"), "expired, was revoked"),
    (_set("may_write", False), "may not write"),
    (_set("branches", {}), "has no branch pages"),
    (_set("protected", True), "a rule of the repository"),
    (lambda g, m: m.setattr(config, "CREDITS_PAGE_GIT_REMOTE", "git@github.com:nobody/no.git"), "has no repository"),
    (_set("answer", lambda *a: (_ for _ in ()).throw(requests.ConnectionError(f"to {TOKEN}"))), "could not be reached"),
    (_set("answer", lambda *a: (_ for _ in ()).throw(requests.exceptions.SSLError("bad"))), "certificate"),
    (_set("answer", lambda *a: (503, b"", {})), "a fault of its own"),
    (_set("answer", lambda *a: (410, b"", {})), "needs an update"),
    (_set("answer", lambda *a: (418, b"", {})), "HTTP 418")])
def test_each_failure_has_plain_words(github, page_on, stone, monkeypatch, make, says):
    make(github, monkeypatch)
    assert says in _refused(page_on, stone[0])


def test_a_limit_says_until_when_and_is_kept(github, page_on, stone):
    import time

    from src.local_time import until_words
    until = int(time.time()) + 1800
    github.limit = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(until)}
    assert until_words(until) in _refused(page_on, stone[0]) and len(github.seen) == 1  # not tried again
    github.limit = {}
    _refused(page_on, stone[0])
    assert len(github.seen) == 1                                                       # nor asked before then
    github_branch._LIMITED["until"] = 0.0
    assert _publish(page_on, stone[0]) == ["stone-city"]


@pytest.mark.parametrize("headers, least, most", [
    ({"Retry-After": "120"}, 119, 121),
    ({"x-ratelimit-remaining": "0", "x-ratelimit-reset": "99999999999"}, 3599, 3601),
    ({"x-ratelimit-remaining": "0", "x-ratelimit-reset": "soon"}, 59, 61), ({}, 59, 61)])
def test_a_limit_is_kept_a_minute_to_an_hour(github, page_on, stone, headers, least, most):
    import time
    github.answer = lambda *a: (403, {"message": "You have exceeded a secondary rate limit"}, headers)
    _refused(page_on, stone[0])
    assert least <= github_branch._LIMITED["until"] - time.time() <= most


# ------------------------------------------------------------------------------------------------ what a post does then
@pytest.mark.parametrize("fault", ["token", "limit", "down"])
def test_a_failed_publishing_holds_no_post(github, page_on, stone, web, monkeypatch, fault):
    """As before rc92: the post goes out with its full credits. The notice says why, and it is tried again."""
    import main
    db, run_dir, payload, _ = _approved(stone, monkeypatch)
    if fault == "down":
        github.answer = lambda *a: (502, b"", {})
    elif fault == "limit":
        github.limit = {"Retry-After": "60"}
    else:
        github.token = "revoked"
    coordinator = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coordinator.db, notices = db, []
    monkeypatch.setattr(main, "_notice", lambda who, text, **kw: notices.append(text))
    monkeypatch.setattr(coordinator, "_posting_held", lambda: False, raising=False)
    assert coordinator._publish_credits_page("run_stone", wait=180) is False
    envelope = _envelope(db, run_dir, payload)
    assert envelope["credits"]["form"] == "full" and "Ann Lee" in envelope["metadata"]["caption"]
    db.add_scheduled_post("run_stone", "reel", "2030-01-01T00:00:00+00:00", [])
    now = datetime.datetime.now(datetime.UTC)
    for minutes in range(0, 300, 30):
        coordinator.follow_credits(now + datetime.timedelta(minutes=minutes))
    why = {"token": "does not accept the token", "limit": "limit is reached", "down": "a fault of its own"}[fault]
    assert len(notices) == 1 and why in notices[0] and "nothing is held" in notices[0] and TOKEN not in notices[0]


# ------------------------------------------------------------------------------------------------ status, the end
def _status(db, capsys):
    import main
    assert main.credits_pages_command(db, "status", [], None, False) == 0
    return capsys.readouterr().out


def test_status_says_whether_the_token_works_and_when_it_ends(github, page_on, stone, monkeypatch, capsys):
    ends = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=90)
    github.ends = ends.strftime("%Y-%m-%d %H:%M:%S UTC")
    shown = _status(stone[0], capsys)
    assert "may write" in shown and f"ends on {ends.date().isoformat()}, in 90 days." in shown
    github.ends = ""
    assert "no date on which it ends" in _status(stone[0], capsys)
    github.token = "revoked"
    assert "cannot be published: GitHub does not accept the token" in _status(stone[0], capsys)
    monkeypatch.setattr(config, "CREDITS_PAGE_TOKEN", "")
    assert "CREDITS_PAGE_TOKEN is empty" in _status(stone[0], capsys)
    monkeypatch.setattr(config, "CREDITS_PAGE_GIT_REMOTE", "")
    assert "nothing is published" in _status(stone[0], capsys)


def test_status_calls_no_token_good_that_cannot_write(github, stone, capsys):
    """Every token reads every public repository, so a read is no proof (review, 2)."""
    github.may_write = False
    shown = _status(stone[0], capsys)
    assert "cannot be published: the token may not write" in shown and "may write to" not in shown


def test_the_write_check_leaves_the_branch_as_it_was(github, stone, capsys):
    before = (dict(github.branches), len(github.commits), github.files())
    _status(stone[0], capsys)
    _status(stone[0], capsys)
    assert _writes(github) == [("POST", "/git/blobs")] * 2                       # one text, no tree, commit or branch
    assert len({body["content"] for *_, body, _ in github.seen if body}) == 1
    assert (dict(github.branches), len(github.commits), github.files()) == before


def test_a_missing_certificate_file_has_plain_words(github, stone, monkeypatch, tmp_path, capsys):
    """REQUESTS_CA_BUNDLE names a file that is gone: the library raises a bare OSError (review, 6)."""
    real = requests.adapters.HTTPAdapter()
    gone = str(tmp_path / "gone.pem")
    github.answer = lambda *a: real.cert_verify(None, "https://api.github.com", gone, None)
    assert "certificate file is missing" in _status(stone[0], capsys)


def test_the_settings_block_replaces_a_line_however_it_is_written():
    """The first line of a name counts, so an `export NAME=` left above a new line would win (review, 7)."""
    from src import env_sync
    block = (ROOT / "docs" / "credits-page.md").read_text(encoding="utf-8")
    pattern = re.search(r'\[regex\]"(.+)"', block)[1].replace("$name", "CREDITS_PAGE_TOKEN")
    for line in ("CREDITS_PAGE_TOKEN=old", "export CREDITS_PAGE_TOKEN=old", " \texport  CREDITS_PAGE_TOKEN = old"):
        assert env_sync.NAME.match(line) and re.sub(pattern, "new", f"A=1\r\n{line}\r\nB=2") == "A=1\r\nnew\r\nB=2"
    assert not re.search(pattern, "# CREDITS_PAGE_TOKEN=x\nMY_CREDITS_PAGE_TOKEN=y")


@pytest.mark.parametrize("said, utc", [("2027-06-14 23:00:00 UTC", "2027-06-14T23:00"),
                                       ("2027-06-14 23:00:00 -0700", "2027-06-15T06:00")])
def test_both_forms_of_the_end_are_read(github, page_on, said, utc):
    github.ends = said
    assert page_on.token_ends().astimezone(datetime.UTC).isoformat().startswith(utc)


class _Bot:
    def __init__(self, db):
        self.db, self.sent, self.reached = db, [], True

    def notify(self, text, **kw):
        self.sent.append((kw.get("key"), text))
        return self.reached


def test_the_end_is_said_once_and_again_only_for_a_new_matter(github, page_on, stone, monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    db, bot = stone[0], _Bot(stone[0])
    github.ends = "2027-06-16 12:00:00 UTC"

    def look(day):
        return page_on.notify_token(db, bot, NOW + datetime.timedelta(days=day))
    bot.reached = False
    assert look(0) == "" and look(1) == ""                                  # 15 days, then 14 but not delivered
    bot.sent, bot.reached = [], True
    assert "2027-06-16" in look(1) and look(1) == look(5) == look(14) == ""
    github.limit = {"Retry-After": "60"}
    assert look(14) == ""                                                   # no answer says nothing, forgets nothing
    github.limit, github_branch._LIMITED["until"] = {}, 0.0
    assert look(14) == ""
    github.token = "it ended"
    assert "does not accept the token" in look(16) and look(17) == ""
    github.token, github.ends = TOKEN, "2028-06-10 12:00:00 UTC"
    assert look(18) == "" and len(bot.sent) == 2 and {key for key, _ in bot.sent} == {"credits-token"}
    assert db.get_setting(page_on.TOKEN_NOTICE) == "" and not any(TOKEN in text for _, text in bot.sent)


@pytest.mark.parametrize("off", ["CREDITS_PAGE_BASE_URL", "CREDITS_PAGE_GIT_REMOTE", "CREDITS_PAGE_TOKEN"])
def test_nothing_is_asked_or_said_until_all_is_set(github, page_on, stone, monkeypatch, off):
    monkeypatch.setattr(config, off, "")
    bot = _Bot(stone[0])
    assert page_on.notify_token(stone[0], bot) == "" and not github.seen and not bot.sent


def test_backfill_writes_files_and_publishes_only_when_told(github, stone, tmp_path, capsys):
    import main
    db, out = stone[0], tmp_path / "written"
    db.record_publication("stone_city", "run_stone", "upload-post", "published", {})
    assert main.credits_pages_command(db, "backfill", [], None, False) == 1            # says where, or --push
    assert main.credits_pages_command(db, "backfill", [], out, False) == 0
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()) == [
        "st/index.html", "st/stone-city/credits.json", "st/stone-city/index.html"]
    assert not github.seen and "Written: 1 page(s)" in capsys.readouterr().out
    assert main.credits_pages_command(db, "backfill", ["run_stone"], None, True) == 0
    assert "Ann Lee" in github.text("st/stone-city/index.html")
    assert "Published: 1 page(s)" in capsys.readouterr().out
    github.token = "revoked"
    assert main.credits_pages_command(db, "backfill", ["run_stone"], None, True) == 1
    assert "Not done: GitHub does not accept the token" in capsys.readouterr().out


# ------------------------------------------------------------------------------------------------ git and ssh are gone
def test_a_publishing_starts_no_program(github, page_on, stone, monkeypatch):
    def no(*a, **kw):
        raise AssertionError(f"started {a}")
    monkeypatch.setattr(subprocess, "Popen", no)
    assert _publish(page_on, stone[0]) == ["stone-city"]
    for name in ("credits_page", "github_branch"):
        source = (ROOT / "src" / f"{name}.py").read_text(encoding="utf-8")
        assert not any(w in source for w in ("subprocess", "os.system", "Popen", "GIT_SSH", "DEPLOY_KEY"))


def test_the_settings_of_the_old_way_do_nothing(github, page_on, stone, monkeypatch):
    for name in ("CREDITS_PAGE_DEPLOY_KEY", "CREDITS_PAGE_KNOWN_HOSTS"):
        monkeypatch.setenv(name, "left in the settings")
        assert not hasattr(config, name) and name not in (ROOT / ".env.example").read_text(encoding="utf-8")
    assert _publish(page_on, stone[0]) == ["stone-city"]


def test_the_template_has_the_token_empty_and_the_digest_is_gits():
    assert "\nCREDITS_PAGE_TOKEN=\n" in (ROOT / ".env.example").read_text(encoding="utf-8")
    assert github_branch.blob_sha(b"") == blob_sha(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
