"""rc99: one Meta token for everything (src/meta_token.py). No test reaches the network: Meta is a stand-in here."""
import json
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import requests

from src import accounts, audience, config, graph_watch, message_table, meta_token as mt, ops, publisher, status_page
from src.db import PipelineDatabase

ONE, OLD, PAGE, IG = "EAAone-token-1234567890", "EAAold-page-0987654321", "48200", "17840"
NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
SCOPES = [*mt.PAGE_SCOPES, *mt.IG_SCOPES, "business_management"]
ALL_TASKS = ["CREATE_CONTENT", "MODERATE", "ANALYZE"]


class Meta:
    """Meta's answers. `valid`: the Page tokens it takes; `made`: how many it has given."""

    def __init__(self):
        self.asked, self.valid, self.made = [], {OLD}, 0
        self.gives, self.pages, self.fault = True, [self.page()], None
        self.insights = {"post_video_retention_graph": {"0": 1.0, "40": 0.3}, "post_video_avg_time_watched": 9000}
        self.scopes, self.only = list(SCOPES), {}         # None: Meta will not say
        self.denies = {}        # {the start of a token: (status, code, subcode)}: refused on every Page call
        self.revoked = self.reads_ig = False
        self.answers_all = None

    @staticmethod
    def page(page=PAGE, tasks=ALL_TASKS, ig=IG):
        return {"id": page, "name": "Relic & Riddle", "tasks": list(tasks),
                **({"instagram_business_account": {"id": ig, "username": "relicandriddle"}} if ig else {})}

    @staticmethod
    def say(body, status=200):
        return SimpleNamespace(status_code=status, ok=status < 400, text="", content=b"{}", json=lambda: body)

    def refuse(self, status, code, words, sub=None):
        return self.say({"error": {"message": words, "code": code, **({"error_subcode": sub} if sub else {})}}, status)

    def __call__(self, method, url, **kw):
        path = url.split("/v", 1)[-1].partition("/")[2]
        given = {**(kw.get("params") or {}), **(kw.get("data") or {})}
        token = given.get("access_token") or str((kw.get("headers") or {}).get("Authorization", "")).partition(" ")[2]
        self.asked.append((method, path, token, given))
        if self.fault:
            raise self.fault
        if self.answers_all:
            return self.refuse(*self.answers_all, "not now")
        if self.revoked and token == ONE:
            return self.refuse(400, 190, "Error validating access token")
        if path == "debug_token":
            if self.scopes is None:
                return self.refuse(400, 100, "cannot inspect itself")
            return self.say({"data": {"is_valid": True, "scopes": self.scopes, "granular_scopes": [
                {"scope": k, "target_ids": v} for k, v in self.only.items()]}})
        if path == "me/permissions":
            return self.refuse(400, 100, "no such edge")
        if path == IG:
            return self.say({"id": IG}) if self.reads_ig else self.refuse(400, 100, "no", 33)
        if path == PAGE and given.get("fields") == "access_token":
            if not self.gives:
                return self.say({"id": PAGE})
            self.made += 1
            self.valid = {OLD, f"EAApage-number-{self.made}-secret"}
            return self.say({"access_token": f"EAApage-number-{self.made}-secret", "id": PAGE})
        if path == "me/accounts":
            return self.say({"data": self.pages})
        if token not in self.valid:
            return self.refuse(400, 190, "Error validating access token")
        for begins, (status, code, sub) in self.denies.items():
            if token.startswith(begins):
                return self.refuse(status, code, "refused", sub)
        if path.endswith("/video_insights"):
            wanted = given["metric"].split(",")
            return self.say({"data": [{"name": k, "values": [{"value": v}]} for k, v in self.insights.items()
                                      if k in wanted]})
        return self.say({"success": True, "id": "1"})


@pytest.fixture
def meta(monkeypatch):
    mt.forget()
    m = Meta()
    monkeypatch.setattr(mt, "_sleep", lambda s: None)
    monkeypatch.setattr(requests, "request", m)
    monkeypatch.setattr(requests, "get", lambda url, **kw: m("GET", url, **kw))
    for name, value in (("META_ACCESS_TOKEN", ONE), ("META_PAGE_ACCESS_TOKEN", ""), ("META_PAGE_ID", PAGE),
                        ("META_IG_ACCOUNT_ID", IG), ("UPLOAD_POST_FACEBOOK_PAGE_ID", PAGE),
                        ("META_DIRECT_FALLBACK", False), ("UPLOAD_POST_API_KEY", "")):
        monkeypatch.setattr(config, name, value)
    yield m
    mt.forget()


@pytest.fixture
def db(tmp_path):
    return PipelineDatabase(db_path=tmp_path / "s.db")


# ------------------------------------------------------------------ 1. the Page's token comes from the one token

def test_the_pages_token_is_derived_once_and_used_for_every_page_call(meta, tmp_path):
    srt, cover = tmp_path / "m.srt", tmp_path / "c.jpg"
    srt.write_text("1\n", encoding="utf-8")
    cover.write_bytes(b"jpg")
    page = publisher.FacebookPageReelsPublisher()
    assert page.configured() and meta.asked == []                              # asking nothing yet
    page.upload_captions("77", srt)
    page.set_cover("77", cover)
    audience.facebook_insights("77")
    assert [(p, t) for _, p, t, _ in meta.asked] == [
        (PAGE, ONE), *[(p, "EAApage-number-1-secret") for p in ("77/captions", "77/thumbnails", "77/video_insights")]]
    assert "access_token" not in {k for _, p, _, given in meta.asked if p == PAGE for k in given}   # in a header


@pytest.mark.parametrize("what", ["captions", "cover", "insights"])
def test_a_refused_page_token_is_renewed_once(meta, tmp_path, what):
    file = tmp_path / "f"
    file.write_bytes(b"x")
    page = publisher.FacebookPageReelsPublisher()
    call = {"captions": lambda: page.upload_captions("77", file), "cover": lambda: page.set_cover("77", file),
            "insights": lambda: audience.facebook_insights("77")}[what]
    call()
    meta.valid = {OLD}                                                         # Meta takes it no more
    call()
    assert meta.made == 2 and meta.asked[-1][2] == "EAApage-number-2-secret"
    meta.gives, meta.valid = False, {OLD}
    with pytest.raises((RuntimeError, publisher.PublishFailed)):
        call()
    asked = len(meta.asked)
    mt.page_token()
    assert len(meta.asked) == asked                                            # not asked again at once


def test_the_old_apps_token_is_used_when_none_can_be_derived(meta, monkeypatch):
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", OLD)
    assert mt.page_token() == "EAApage-number-1-secret"
    mt.forget()
    meta.gives = False
    assert mt.page_token() == OLD
    mt.forget()
    meta.gives, meta.fault = True, requests.ConnectionError("no network")
    assert mt.page_token() == OLD


def test_the_derived_token_is_never_written_logged_or_shown(meta, db, caplog, monkeypatch):
    from pathlib import Path
    caplog.set_level(logging.DEBUG)
    token = mt.page_token()
    assert mt.check(db, lambda text, **k: None, NOW)
    assert token not in caplog.text and ONE not in caplog.text
    assert token.encode() not in Path(db.db_path).read_bytes() and token not in json.dumps(
        {r: db.get_setting(r) for r in (mt.SETTING,)})
    masked = ops.SecretMasker().mask(f"it said {token}")
    assert token[:3] not in masked and token[-3:] not in masked                # not even in part
    assert token not in audience._redact(f"error at ?x={token}")
    assert token not in status_page.text(db)


# a token pasted with one character missing: Meta repeats it, and it equals no setting
PASTED = "EAAG" + "x7Qk2bLm9ZpRtVw4" * 6
BROKEN = PASTED[:50] + PASTED[51:]


def _pieces(text):
    return [BROKEN[i:i + 20] for i in range(len(BROKEN) - 19) if BROKEN[i:i + 20] in text]


@pytest.mark.parametrize("where", ["cover", "captions", "insights", "accounts", "daily check", "instagram"])
def test_a_broken_token_that_meta_repeats_is_kept_nowhere(meta, db, tmp_path, monkeypatch, caplog, where):
    from pathlib import Path

    import main
    from src import notifications
    caplog.set_level(logging.DEBUG)
    answer = SimpleNamespace(status_code=400, ok=False, text=f"Malformed access token {BROKEN}", content=b"{}",
                             json=lambda: {"error": {"message": f"Malformed access token {BROKEN}", "code": 190,
                                                     "type": "OAuthException"}})
    monkeypatch.setattr(requests, "request", lambda *a, **k: answer)
    monkeypatch.setattr(requests, "get", lambda *a, **k: answer)
    monkeypatch.setattr(config, "META_ACCESS_TOKEN", PASTED)
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", PASTED[::-1])
    said = []

    def tell(text, **k):
        said.append(text)
        notifications.post(db, notifications.NEEDS, k.get("key") or "k", "Meta", text)
        return True
    _measured(db, "r1", days=6)
    folder = tmp_path / "r1"
    folder.mkdir()
    for name in ("thumbnail_cover.jpg", "m.srt"):
        (folder / name).write_text("1\n", encoding="utf-8")
    db.update_run("r1", "published", master_video_path=folder / "m.mp4",
                  thumbnail_cover_path=folder / "thumbnail_cover.jpg")
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c._binding_problem = db, lambda *a, **k: None
    if where == "cover":
        said.append(c.set_facebook_cover("r1"))
    elif where == "captions":
        said.append(c.add_facebook_captions("r1"))
    elif where == "insights":
        audience.collect(db, NOW)
        audience.fill_retention(db, NOW, lambda s: None)
    elif where == "accounts":
        said += accounts.problems(accounts.check(db, force=True))
    elif where == "instagram":
        with pytest.raises(publisher.PublishFailed) as e:
            publisher.InstagramGraphPublisher()._call("GET", "https://graph.facebook.com/v26.0/1", params={})
        said.append(str(e.value))
    else:
        mt.check(db, _quiet, NOW)
    with db._conn() as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    stored = Path(db.db_path).read_bytes().decode("latin-1")
    assert not _pieces(stored) and not _pieces(caplog.text) and not _pieces(" ".join(map(str, said)))
    if where in ("cover", "captions"):
        assert "code 190" in said[-1]


def test_every_place_that_stores_or_shows_masks_a_meta_token_by_its_form(db):
    from src import notifications
    text = f"Malformed access token {BROKEN}"
    assert BROKEN[4:24] not in ops.SecretMasker().mask(text) + audience._redact(text)
    db.set_setting("x", text)
    db.record_publication("t", "r", "c", "failed", {"error": text})
    notifications.post(db, notifications.NEEDS, "k", "Meta", text, alert=text)
    with db._conn() as conn:
        rows = [tuple(r) for table in ("settings", "publications", "notifications")
                for r in conn.execute(f"SELECT * FROM {table}").fetchall()]
    assert not _pieces(json.dumps(rows, default=str))
    for glued in (f"next=x%3D{BROKEN}&y", f"token{BROKEN}", f"9{BROKEN}", f"/{BROKEN}/x"):
        assert not _pieces(ops.SecretMasker().mask(glued)), glued[:12]
    file_id = "AgACAgEAAxkBAAIBcGZ1abcdefghijklmnopqrstuvwxyz0123456789abcdef-x_yQ"   # Telegram's: sent again
    db.set_setting("photo", file_id)
    assert db.get_setting("photo") == file_id
    signature = "abc/EAA" + "q" * 40                                           # a signature is no token
    db.set_setting("sig", signature)
    assert db.get_setting("sig") == signature


def test_a_page_token_that_was_replaced_stays_masked(meta):
    first = mt.page_token()
    assert mt._derive(first) != first and first in mt.secrets()
    assert first not in ops.SecretMasker().mask(f"late answer: {first}")


def test_the_old_tokens_end_is_watched_until_nothing_needs_it(meta, monkeypatch):
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", OLD)
    monkeypatch.setattr(graph_watch, "_token_dates", lambda token: ({}, "Meta reports it is no longer valid"))
    assert "Facebook Page token" in [f["group"] for f in graph_watch.findings(NOW.date())]
    monkeypatch.setattr(mt, "old_idle", lambda db=None: True)
    assert "Facebook Page token" not in [f["group"] for f in graph_watch.findings(NOW.date())]


# ------------------------------------------------------------------ 1b. which token may make which call

DENIED = {"cover": (403, 200, "Permissions error"), "captions": (403, 10, "no permission"),
          "insights": (403, 283, "needs read_insights")}


def _calls(tmp_path):
    file = tmp_path / "f"
    file.write_bytes(b"x")
    page = publisher.FacebookPageReelsPublisher()
    return {"cover": lambda: page.set_cover("77", file), "captions": lambda: page.upload_captions("77", file),
            "insights": lambda: audience.facebook_insights("77")}


def _made(meta, since=0):
    """(what, whose token) of each Page call from `since` on."""
    return [(p.split("/")[-1], "old" if t == OLD else "one") for _, p, t, _ in meta.asked[since:]
            if p.startswith("77/")]


@pytest.mark.parametrize("kind", mt.KINDS)
@pytest.mark.parametrize("status, code, sub", [(403, 10, None), (403, 200, None), (403, 299, None), (403, 283, None),
                                               (400, 100, 33)])
def test_a_missing_permission_is_made_up_for_by_the_old_apps_token(meta, db, tmp_path, monkeypatch, kind, status, code,
                                                                   sub):
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", OLD)
    mt.keep_in(db)
    meta.denies = {"EAApage": (status, code, sub)}
    calls = _calls(tmp_path)
    res = calls[kind]()
    assert [w for _, w in _made(meta)] == ["one", "old"] and mt.used(kind) == "old"
    if kind != "insights":
        assert res["token"] == "old"                                           # on its receipt
    since = len(meta.asked)
    calls[kind]()
    assert [w for _, w in _made(meta, since)] == ["old"]                       # remembered, also after a restart
    mt.forget()
    mt.keep_in(db)
    since = len(meta.asked)
    calls[kind]()
    assert [w for _, w in _made(meta, since)] == ["old"]
    other = next(k for k in mt.KINDS if k != kind)
    meta.denies = {}
    since = len(meta.asked)
    calls[other]()
    assert [w for _, w in _made(meta, since)] == ["one"]                       # each kind of call by itself


def test_the_derived_token_is_asked_again_a_day_after_it_was_refused(meta, db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", OLD)
    mt.keep_in(db)
    meta.denies = {"EAApage": (403, 200, None)}
    call = _calls(tmp_path)["cover"]
    call()
    kept = json.loads(db.get_setting(mt.PROOF))
    kept["cover"]["asked"] = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    db.set_setting(mt.PROOF, json.dumps(kept))
    meta.denies, since = {}, len(meta.asked)
    assert call()["token"] == "one" and [w for _, w in _made(meta, since)] == ["one"]


@pytest.mark.parametrize("status, code", [(400, 4), (500, 2), (400, 100), (400, 368)])
def test_any_other_refusal_is_the_calls_own_and_is_made_once(meta, db, tmp_path, monkeypatch, status, code):
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", OLD)
    meta.denies = {"EAApage": (status, code, None)}
    with pytest.raises(publisher.PublishFailed):
        _calls(tmp_path)["cover"]()
    assert _made(meta) == [("thumbnails", "one")]


def test_refused_with_both_the_first_answer_is_the_one_that_is_said(meta, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", OLD)
    meta.denies = {"EAApage": (403, 200, None), OLD: (403, 10, None)}
    with pytest.raises(publisher.PublishFailed) as e:
        _calls(tmp_path)["cover"]()
    assert e.value.code == 200 and _made(meta) == [("thumbnails", "one"), ("thumbnails", "old")]


def test_the_one_token_itself_never_goes_into_a_pages_call(meta, tmp_path):
    meta.gives = False
    for call in _calls(tmp_path).values():
        with pytest.raises((publisher.PublishFailed, RuntimeError)):
            call()
    assert mt.page_token() == "" and _made(meta) == []


def test_a_database_that_cannot_be_written_never_costs_the_call(meta, tmp_path):
    import sqlite3

    def locked(*a):
        raise sqlite3.OperationalError("database is locked")
    mt.keep_in(SimpleNamespace(get_setting=locked, set_setting=locked))
    assert _calls(tmp_path)["cover"]()["status"] == "published"


def test_a_read_without_an_answer_is_tried_again_shortly(meta, monkeypatch):
    waits, faults = [], [requests.Timeout("slow"), requests.ConnectionError("reset")]
    monkeypatch.setattr(mt, "_sleep", waits.append)
    real = requests.get
    monkeypatch.setattr(requests, "get", lambda *a, **k: _raise(faults.pop(0)) if faults else real(*a, **k))
    assert mt.page_token() == "EAApage-number-1-secret" and waits == list(mt.PAUSES)


def _raise(e):
    raise e


@pytest.mark.parametrize("each", [0.1, 2.0, 9.0])
def test_asking_for_a_pages_token_never_takes_longer_than_twenty_seconds(meta, monkeypatch, each):
    now = [100.0]
    monkeypatch.setattr(mt, "_clock", lambda: now[0])
    monkeypatch.setattr(mt, "_sleep", lambda s: now.__setitem__(0, now[0] + s))

    def slow(url, timeout=None, **k):
        now[0] += min(each, sum(timeout))       # as long as each try may last: to connect, then to answer
        raise requests.Timeout("slow")
    monkeypatch.setattr(requests, "get", slow)
    assert mt.page_token() == "" and now[0] - 100 <= 20


# ------------------------------------------------------------------ 2. when the old app may go

def _quiet(*a, **k):
    return True


def _prove(tmp_path, *kinds):
    calls = _calls(tmp_path)
    for kind in kinds:
        calls[kind]()


def test_the_old_app_may_go_only_when_everything_was_read_and_has_worked(meta, db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", OLD)
    assert "not checked yet" in mt.line(db)
    mt.check(db, _quiet, NOW)
    assert "can be emptied" not in mt.line(db) and "has not set a cover, added captions, read" in mt.line(db)
    assert not mt.old_idle(db)
    _prove(tmp_path, "cover", "captions")
    assert "It has not read a Reel's figures yet. Leave META" in mt.line(db) and mt.line(db).startswith("▫️")
    _prove(tmp_path, "insights")
    assert mt.line(db) == "✅ Meta: one token for everything. META_PAGE_ACCESS_TOKEN can be emptied."
    assert mt.old_idle(db) and "All in order" in status_page.text(db)
    meta.scopes = [s for s in SCOPES if s != "read_insights"]
    mt.check(db, _quiet, NOW + timedelta(days=1))
    assert mt.line(db).startswith("⚠️") and "without read_insights" in mt.line(db) and mt.KEEP in mt.line(db)


def test_a_kind_that_only_the_old_token_does_keeps_the_old_app(meta, db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", OLD)
    mt.check(db, lambda *a, **k: None, NOW)
    _prove(tmp_path, "cover", "captions")
    meta.denies = {"EAApage": (403, 283, None)}
    _prove(tmp_path, "insights")
    assert mt.line(db).startswith("⚠️") and "read a Reel's figures. Leave META" in mt.line(db)
    text = status_page.text(db)
    assert "All in order" not in text and "Needs a look" in text               # a fault never stands under it


def test_scopes_that_cannot_be_read_never_say_that_the_old_app_can_go(meta, db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", OLD)
    meta.scopes = None
    assert mt.check(db, lambda *a, **k: None, NOW)["scopes"] is None
    _prove(tmp_path, *mt.KINDS)
    assert "Meta does not say what it may do. Leave META_PAGE" in mt.line(db) and not mt.old_idle(db)


@pytest.mark.parametrize("how", ["the check", "a call"])
def test_a_revoked_token_never_shows_a_green_tick(meta, db, tmp_path, how):
    mt.check(db, lambda *a, **k: None, NOW)
    _prove(tmp_path, *mt.KINDS)
    assert mt.line(db).startswith("✅")
    meta.revoked = True
    if how == "the check":
        mt.check(db, lambda *a, **k: None, NOW + timedelta(days=1))
    else:
        meta.valid = set()
        with pytest.raises(publisher.PublishFailed):
            _calls(tmp_path)["cover"]()
    assert mt.line(db).startswith("⚠️") and "does not accept it any more" in mt.line(db)
    meta.revoked = False
    mt.check(db, lambda *a, **k: None, NOW + timedelta(days=2))
    assert mt.line(db).startswith("✅")


def test_a_scope_that_is_given_for_another_page_alone_is_missing(meta, db):
    meta.only = {"pages_manage_engagement": ["999"], "read_insights": [PAGE, "999"], "instagram_basic": [IG]}
    assert mt.check(db, lambda *a, **k: True, NOW)["missing"] == ["scope:pages_manage_engagement"]


def test_an_answer_without_figures_proves_nothing(meta, db, tmp_path):
    mt.check(db, _quiet, NOW)
    _prove(tmp_path, "cover", "captions")
    meta.insights = {}
    with pytest.raises(RuntimeError, match="no video insights returned yet"):
        audience.facebook_insights("77")
    assert "It has not read a Reel's figures yet" in mt.line(db)


@pytest.mark.parametrize("one, old, state", [("", "", "none set yet"), ("", OLD, "META_PAGE_ACCESS_TOKEN does"),
                                             (ONE, "", "not checked yet"), (ONE, OLD, "lacks"), (ONE, OLD, "done")])
def test_status_always_has_the_line_that_is_looked_for_before_pasting(meta, db, tmp_path, monkeypatch, one, old, state):
    """The rule of the steps, whatever a release is called: a release that shows neither may not be given the token."""
    from pathlib import Path

    from src import control, notifications
    monkeypatch.setattr(config, "META_ACCESS_TOKEN", one)
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", old)
    if state in ("lacks", "done"):
        meta.pages = [] if state == "lacks" else meta.pages
        monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", "" if state == "lacks" else old)
        mt.check(db, lambda text, **k: notifications.post(db, notifications.NEEDS, mt.KEY, "The Meta token lacks", text)
                 and True, NOW)
        monkeypatch.setattr(control, "wrong_lines", lambda d: [f"⚠️ fault {n}" for n in range(9)])
        _prove(tmp_path, *mt.KINDS) if state == "done" else None
    text = status_page.text(db)
    assert "Meta token:" in text or "Meta: one token" in text
    assert "can be deleted" not in text and "old app" not in text              # that is in the owner's steps alone
    steps = (Path(mt.__file__).resolve().parents[1] / "docs" / "deployment.md").read_text(encoding="utf-8")
    steps = steps[steps.index("\n## One Meta token\n"):]
    assert "“Meta token:”" in steps and "“Meta: one token”" in steps


def test_the_fallbacks_scopes_are_asked_for_only_while_it_is_on(meta, db, monkeypatch):
    """The token is made without them: an older release then cannot post on Instagram a second time."""
    assert mt.check(db, _quiet, NOW)["missing"] == []
    monkeypatch.setattr(config, "META_DIRECT_FALLBACK", True)
    found = mt.check(db, _quiet, NOW + timedelta(minutes=1))                   # at once: a setting changed
    assert found["missing"] == ["scope:pages_manage_posts", "scope:instagram_content_publish",
                                "scope:instagram_manage_comments"]
    assert "without pages_manage_posts, instagram_content_publish" in mt.line(db)


# ------------------------------------------------------------------ 3. when it is asked

def test_it_is_asked_at_every_start_and_when_the_token_changed(meta, db, monkeypatch):
    assert mt.check(db, _quiet, NOW)
    assert mt.check(db, _quiet, NOW + timedelta(minutes=1)) is None
    assert mt.check(db, _quiet, NOW + timedelta(minutes=1), start=True)
    monkeypatch.setattr(config, "META_ACCESS_TOKEN", ONE + "x")
    assert "not checked yet" in mt.line(db)
    assert mt.check(db, _quiet, NOW + timedelta(minutes=2)) and mt.check(db, _quiet, NOW + timedelta(minutes=3)) is None


@pytest.mark.parametrize("key", ["", "k" * 40])
def test_the_fingerprint_tells_nothing_of_the_token(meta, db, tmp_path, monkeypatch, key):
    import hashlib
    from pathlib import Path
    monkeypatch.setattr(config, "FACT_RECORD_KEY", key)
    mt.check(db, lambda *a, **k: True, NOW)
    of = json.loads(db.get_setting(mt.SETTING))["print"]
    assert of == mt.fingerprint(db) and len(of) == 32 and ONE[:8] not in of
    for plain in (ONE, json.dumps([ONE, PAGE, IG])):
        assert of not in hashlib.sha256(plain.encode()).hexdigest()
    assert bool(db.get_setting(mt.SALT)) == (not key)
    stored = Path(db.db_path).read_bytes()
    assert ONE.encode() not in stored and ONE[:10].encode() not in stored
    elsewhere = PipelineDatabase(db_path=tmp_path / "other.db")
    assert (mt.fingerprint(elsewhere) == of) == bool(key)                      # each installation has a salt of its own


# ------------------------------------------------------------------ 2. adding the token changes no posting

def test_the_token_makes_no_fallback(meta, db, monkeypatch):
    """Upload-Post says "failed" of a post that is up: nothing else posts it."""
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", OLD)
    assert [p.name for p in publisher.MetaPublisher(db=db).publishers] == ["upload-post"]
    assert publisher.attempted_platforms() == []
    assert any(m.startswith("a publisher") for m in ops.PreFlightHealthChecker.offline_missing())
    only_meta = {"meta": {"configured": True, "valid": True}}
    assert "No publisher is configured; only dry runs are possible." in accounts.problems(only_meta)
    monkeypatch.setattr(config, "META_DIRECT_FALLBACK", True)
    assert [p.name for p in publisher.MetaPublisher(db=db).publishers] == [
        "upload-post", "instagram-graph", "facebook-page"]
    assert set(publisher.attempted_platforms()) == {"facebook", "instagram"}


def test_the_fallback_is_off_unless_it_is_written_down():
    import os
    import subprocess
    import sys
    from pathlib import Path
    root = Path(config.__file__).resolve().parents[1]
    for value, on in ((None, False), ("false", False), ("true", True)):
        env = {k: v for k, v in os.environ.items() if k != "META_DIRECT_FALLBACK"}
        env.update({"META_DIRECT_FALLBACK": value} if value else {})
        said = subprocess.run([sys.executable, "-c", "from src import config; print(config.META_DIRECT_FALLBACK)"],
                              cwd=root, env=env, capture_output=True, text=True, timeout=120).stdout
        assert said.strip().endswith(str(on)), value
    assert "\nMETA_DIRECT_FALLBACK=false\n" in (root / ".env.example").read_text(encoding="utf-8")


# ------------------------------------------------------------------ 3. the retention graphs of the posts already out

def _measured(db, run_id, days, metrics=None, post_id="5550"):
    topic = db.list_all_topics()[0]["id"]
    db.create_run(run_id, topic)
    db.update_run(run_id, "published")
    db.record_publication(topic, run_id, "upload-post", "published", {
        "request_id": run_id, "post_urls": {"facebook": f"https://www.facebook.com/reel/{post_id}{days}"}})
    audience.ensure_schema(db)
    with db._conn() as conn:
        conn.execute("UPDATE publications SET created_at = ? WHERE run_id = ?",
                     ((NOW - timedelta(days=days)).isoformat(), run_id))
        for n, snap in enumerate(("1d", "3d")):
            conn.execute("INSERT INTO audience_metrics VALUES (?, 'facebook', ?, 'upload-post', ?, ?)", (
                run_id, snap, json.dumps(metrics or {"source": "upload-post", "views": 100 + n}),
                (NOW - timedelta(days=days - 1 - n)).isoformat()))


def _row(db, run_id, snap="3d"):
    with db._conn() as conn:
        return json.loads(conn.execute("SELECT metrics_json FROM audience_metrics WHERE run_id = ? AND snapshot = ?",
                                       (run_id, snap)).fetchone()[0])


def test_the_graphs_of_posts_already_out_are_filled_a_few_at_a_time(meta, db):
    for n in range(8):
        _measured(db, f"r{n}", days=5 + n)
    _measured(db, "young", days=1)
    _measured(db, "has", days=30, metrics={"views": 5, "post_video_retention_graph": {"0": 1.0}})
    waited = []
    assert audience.fill_retention(db, NOW, waited.append) == audience.RETENTION_PASS == 5
    assert waited == [audience.RETENTION_PAUSE] * 4
    assert [p for _, p, _, _ in meta.asked if p.endswith("video_insights")] == [
        f"5550{5 + n}/video_insights" for n in range(5)]                       # the newest first
    row = _row(db, "r0")
    assert row["post_video_retention_graph"] == {"0": 1.0, "40": 0.3} and row["retention_at"] == NOW.isoformat()
    assert row["views"] == 101 and row["source"] == "upload-post"              # what was measured stays
    assert "post_video_retention_graph" not in _row(db, "r0", "1d")            # the newest snapshot alone
    assert audience.fill_retention(db, NOW, waited.append) == 3
    before = len(meta.asked)
    assert audience.fill_retention(db, NOW, waited.append) == 0 and len(meta.asked) == before
    assert audience.card_retention(row, 40.0, {"start_s": 35})["card_retention"] is not None


def test_a_post_without_a_graph_is_asked_three_times_a_day_apart_and_anew_with_another_token(meta, db, monkeypatch):
    _measured(db, "r1", days=6)
    meta.insights = {"post_video_avg_time_watched": 9000}

    def asked():
        return len([1 for _, p, _, _ in meta.asked if p.endswith("video_insights")])
    for hours in range(0, 24 * 7, 1):
        assert audience.fill_retention(db, NOW + timedelta(hours=hours), lambda s: None) == 0
    assert asked() == audience.RETENTION_TRIES
    monkeypatch.setattr(config, "META_ACCESS_TOKEN", ONE + "x")
    audience.fill_retention(db, NOW + timedelta(days=8), lambda s: None)
    assert asked() == audience.RETENTION_TRIES + 1


@pytest.mark.parametrize("status, code, sub", [(400, 100, 33), (500, None, None), (503, 2, None)])
def test_a_post_meta_has_nothing_of_uses_up_its_own_try_and_the_next_one_follows(meta, db, status, code, sub):
    """An older post without figures had ended every pass, so the ones behind it were never asked."""
    for n in range(3):
        _measured(db, f"r{n}", days=5 + n)
    real = audience.facebook_insights

    def one(video):
        if video == "55505":
            raise audience.ApiError(f"HTTP {status}", code=code, status=status, subcode=sub)
        return real(video)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(audience, "facebook_insights", one)
        assert audience.fill_retention(db, NOW, lambda s: None) == 2
    assert json.loads(db.get_setting("fb_retention:r0"))["n"] == 1


def test_no_insights_yet_uses_up_a_try_too(meta, db):
    for n in range(3):
        _measured(db, f"r{n}", days=5 + n)
    meta.insights = {}
    assert audience.fill_retention(db, NOW, lambda s: None) == 0
    assert [json.loads(db.get_setting(f"fb_retention:r{n}"))["n"] for n in range(3)] == [1, 1, 1]


@pytest.mark.parametrize("status, code", [(403, 200), (403, 10), (400, 4), (429, 32), (400, 613)])
def test_a_refusal_that_meets_every_post_ends_the_pass_and_uses_up_no_try(meta, db, status, code):
    for n in range(4):
        _measured(db, f"r{n}", days=5 + n)
    meta.denies = {"EAApage": (status, code, None)}
    assert audience.fill_retention(db, NOW, lambda s: None) == 0
    assert len([1 for _, p, _, _ in meta.asked if p.endswith("video_insights")]) == 1
    assert db.get_setting("fb_retention:r0") is None
    meta.denies = {}
    assert audience.fill_retention(db, NOW, lambda s: None) == 4


def test_its_own_fault_never_stops_what_stands_behind_it(meta, db, monkeypatch):
    _measured(db, "r1", days=6)
    monkeypatch.setattr(audience, "_graph_id", lambda *a: {}["nothing"])
    assert audience.fill_retention(db, NOW, lambda s: None) == 0


@pytest.mark.parametrize("graph, shares", [({"0": 1.0, "40": 0.3}, {"0": 1.0, "40": 0.3}),
                                           ({"0": 100, "40": 30}, {"0": 1.0, "40": 0.3}),
                                           ({"0": 1.6, "40": 0.9}, {"0": 1.6, "40": 0.9}),
                                           ({"0": 0, "40": 0}, {"0": 0, "40": 0})])
def test_a_graph_in_percent_is_read_as_shares(meta, graph, shares):
    meta.insights = {"post_video_retention_graph": graph}
    assert audience.facebook_insights("77")["post_video_retention_graph"] == shares


def test_the_hourly_pass_fills_them():
    from pathlib import Path

    import main
    source = Path(main.__file__).read_text(encoding="utf-8")
    job = source[source.index("def collect_audience():"):]
    assert "audience.fill_retention(coordinator.db)" in job[:job.index("def ", 10)] or (
        "audience.fill_retention(coordinator.db)" in job[:2000])


# ------------------------------------------------------------------ 4. the daily check

@pytest.fixture
def said():
    out = []
    return SimpleNamespace(out=out, tell=lambda text, **k: out.append(text) or True)


def test_a_channel_that_has_everything_is_not_mentioned(meta, db, said):
    found = mt.check(db, said.tell, NOW)
    assert found["pages"] == [{"id": PAGE, "name": "Relic & Riddle", "tasks": ["content", "community", "insights"],
                               "instagram": {"id": IG, "name": "relicandriddle"}}]
    assert found["missing"] == [] and said.out == []
    assert mt.check(db, said.tell, NOW + timedelta(hours=6)) is None           # once a day, also over restarts
    assert mt.check(db, said.tell, NOW + timedelta(hours=21))


@pytest.mark.parametrize("pages, says", [
    ([], ["does not reach the channel's Facebook Page", "does not reach the channel's Instagram account"]),
    ([Meta.page(tasks=["CREATE_CONTENT"])], ["may not do this on the channel's Facebook Page: community, insights"]),
    ([Meta.page(ig=None)], ["does not reach the channel's Instagram account"]),
    ([Meta.page(tasks=["PROFILE_PLUS_FULL_CONTROL"])], [])])
def test_what_the_channel_lacks_is_said_once(meta, db, said, pages, says):
    meta.pages = pages
    found = mt.check(db, said.tell, NOW)
    assert len(found["missing"]) == len(says) and all(any(s in m for m in mt.words(found["missing"])) for s in says)
    for day in (1, 2, 3):
        mt.check(db, said.tell, NOW + timedelta(days=day))
    assert len(said.out) == (1 if says else 0)
    if says:
        meta.pages = [Meta.page()]
        assert mt.check(db, said.tell, NOW + timedelta(days=4))["missing"] == []
        meta.pages = pages
        mt.check(db, said.tell, NOW + timedelta(days=5))
        assert len(said.out) == 2                                              # lost again: said again
    assert message_table.find(mt.KEY)


def test_another_page_that_lacks_something_is_only_noted(meta, db, said):
    meta.pages = [Meta.page(), Meta.page("999", tasks=[], ig=None)]
    found = mt.check(db, said.tell, NOW)
    assert [p["id"] for p in found["pages"]] == [PAGE, "999"] and said.out == []


def test_no_answer_says_nothing_and_keeps_what_was_known(meta, db, said):
    mt.check(db, said.tell, NOW)
    before = db.get_setting(mt.SETTING)
    meta.fault = requests.Timeout("slow")
    assert mt.check(db, said.tell, NOW + timedelta(days=1)) is None
    assert said.out == [] and db.get_setting(mt.SETTING) == before


def test_a_notice_that_did_not_go_out_is_said_the_next_day(meta, db):
    meta.pages, sent = [], []
    mt.check(db, lambda text, **k: False, NOW)
    mt.check(db, lambda text, **k: sent.append(text) or True, NOW + timedelta(days=1))
    assert len(sent) == 1


# ------------------------------------------------------------------ 6. what alarms, and what does not

@pytest.mark.parametrize("status, code", [(400, 1), (400, 2), (400, 4), (400, 17), (400, 32), (400, 341), (400, 613),
                                          (429, None), (500, None)])
def test_a_limit_or_a_fault_of_metas_is_no_answer(meta, db, said, status, code):
    mt.check(db, said.tell, NOW)
    before = db.get_setting(mt.SETTING)
    meta.answers_all = (status, code)
    assert mt.check(db, said.tell, NOW + timedelta(days=1)) is None
    assert said.out == [] and db.get_setting(mt.SETTING) == before


def test_other_words_for_the_same_lack_say_nothing_new(meta, db, said, monkeypatch):
    meta.pages = []
    mt.check(db, said.tell, NOW)
    monkeypatch.setitem(mt.WORDS, "page", "the Page is out of its reach")
    mt.check(db, said.tell, NOW + timedelta(days=1))
    assert len(said.out) == 1


def test_what_the_old_token_does_today_is_no_alarm(meta, db, said, monkeypatch):
    """Before the new token is pasted: META_ACCESS_TOKEN reads Instagram, the old app's does the Page."""
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", OLD)
    meta.pages, meta.gives, meta.reads_ig = [], False, True
    meta.scopes = list(mt.IG_SCOPES)
    found = mt.check(db, said.tell, NOW)
    assert "page" in found["missing"] and "ig" not in found["missing"] and said.out == []
    assert mt.KEEP in mt.line(db)
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", "")                  # without it the Page's calls stand still
    mt.check(db, said.tell, NOW + timedelta(days=1))
    assert len(said.out) == 1 and "Facebook Page" in said.out[0]


# ------------------------------------------------------------------ 8. the ids

def test_the_instagram_account_is_the_one_linked_to_the_page(meta, db, said):
    meta.pages, meta.reads_ig = [Meta.page(ig="555"), Meta.page("999", ig=IG)], True
    assert mt.check(db, said.tell, NOW)["missing"] == ["ig-link"]
    mt.check(db, said.tell, NOW + timedelta(days=1))
    assert len(said.out) == 1 and "not the Instagram account that is linked" in said.out[0]


def test_two_page_ids_that_differ_are_said_once_and_change_no_posting(meta, db, said, monkeypatch):
    monkeypatch.setattr(config, "UPLOAD_POST_FACEBOOK_PAGE_ID", "777")
    before = [p.name for p in publisher.own_publishers()]
    assert mt.check(db, said.tell, NOW)["missing"] == ["page-ids"]
    mt.check(db, said.tell, NOW + timedelta(days=1))
    assert len(said.out) == 1 and "two different Pages" in said.out[0]
    assert [p.name for p in publisher.own_publishers()] == before and config.UPLOAD_POST_FACEBOOK_PAGE_ID == "777"


# ------------------------------------------------------------------ 5. another channel is another id

def test_another_channel_is_another_id_and_no_new_token(meta, db, said, monkeypatch):
    mt.check(db, said.tell, NOW)
    first = mt.page_token()
    monkeypatch.setattr(config, "META_PAGE_ID", "5151")
    monkeypatch.setattr(config, "UPLOAD_POST_FACEBOOK_PAGE_ID", "5151")
    monkeypatch.setattr(config, "META_IG_ACCOUNT_ID", "6161")
    meta.pages = [Meta.page(), Meta.page("5151", ig="6161")]
    monkeypatch.setattr(mt, "_ask", lambda path, token, params: {"access_token": f"for-{path}"}
                        if params.get("fields") == "access_token" else {"data": {"scopes": SCOPES}}
                        if path == "debug_token" else {"data": meta.pages})
    assert mt.page_token() == "for-5151" != first
    assert mt.check(db, said.tell, NOW + timedelta(hours=1))["missing"] == [] and said.out == []   # asked at once
