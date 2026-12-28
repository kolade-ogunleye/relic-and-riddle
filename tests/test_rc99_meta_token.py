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
ALL_TASKS = ["CREATE_CONTENT", "MODERATE", "ANALYZE"]


class Meta:
    """Meta's answers. `valid`: the Page tokens it takes; `made`: how many it has given."""

    def __init__(self):
        self.asked, self.valid, self.made = [], {OLD}, 0
        self.gives, self.pages, self.fault = True, [self.page()], None
        self.insights = {"post_video_retention_graph": {"0": 1.0, "40": 0.3}, "post_video_avg_time_watched": 9000}
        self.no_insights = {OLD: (403, 200, "Requires read_insights permission")}

    @staticmethod
    def page(page=PAGE, tasks=ALL_TASKS, ig=IG):
        return {"id": page, "name": "Relic & Riddle", "tasks": list(tasks),
                **({"instagram_business_account": {"id": ig, "username": "relicandriddle"}} if ig else {})}

    @staticmethod
    def say(body, status=200):
        return SimpleNamespace(status_code=status, ok=status < 400, text="", content=b"{}", json=lambda: body)

    def refuse(self, status, code, words):
        return self.say({"error": {"message": words, "code": code}}, status)

    def __call__(self, method, url, **kw):
        path = url.split("/v", 1)[-1].partition("/")[2]
        given = {**(kw.get("params") or {}), **(kw.get("data") or {})}
        token = given.get("access_token") or str((kw.get("headers") or {}).get("Authorization", "")).partition(" ")[2]
        self.asked.append((method, path, token, given))
        if self.fault:
            raise self.fault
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
        if path.endswith("/video_insights"):
            if token in self.no_insights:
                return self.refuse(*self.no_insights[token])
            wanted = given["metric"].split(",")
            return self.say({"data": [{"name": k, "values": [{"value": v}]} for k, v in self.insights.items()
                                      if k in wanted]})
        return self.say({"success": True, "id": "1"})


@pytest.fixture
def meta(monkeypatch):
    mt.forget()
    m = Meta()
    monkeypatch.setattr(requests, "request", m)
    monkeypatch.setattr(requests, "get", lambda url, **kw: m("GET", url, **kw))
    for name, value in (("META_ACCESS_TOKEN", ONE), ("META_PAGE_ACCESS_TOKEN", ""), ("META_PAGE_ID", PAGE),
                        ("META_IG_ACCOUNT_ID", IG), ("META_DIRECT_FALLBACK", False), ("UPLOAD_POST_API_KEY", "")):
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


def test_the_old_apps_token_is_used_only_when_none_can_be_derived(meta, monkeypatch):
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", OLD)
    assert mt.page_token() == "EAApage-number-1-secret" and mt.source() == mt.ONE
    mt.forget()
    meta.gives = False
    assert mt.page_token() == OLD and mt.source() == mt.OLD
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
        mt.check(db, tell, NOW)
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
    signature = "abc/EAA" + "q" * 40                                           # a signature is no token
    db.set_setting("sig", signature)
    assert db.get_setting("sig") == signature


def test_a_page_token_that_was_replaced_stays_masked(meta):
    first = mt.page_token()
    assert mt.page_token(renew=first) != first and first in mt.secrets()
    assert first not in ops.SecretMasker().mask(f"late answer: {first}")


def test_the_old_tokens_end_is_not_watched_once_it_is_not_used(meta, monkeypatch):
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", OLD)
    monkeypatch.setattr(graph_watch, "_token_dates", lambda token: ({}, "Meta reports it is no longer valid"))
    assert "Facebook Page token" not in [f["group"] for f in graph_watch.findings(NOW.date())]
    mt.forget()
    meta.gives = False
    assert "Facebook Page token" in [f["group"] for f in graph_watch.findings(NOW.date())]


@pytest.mark.parametrize("gives, old, says", [
    (True, OLD, "The old app is not used any more and can be deleted"), (True, "", "one token for everything"),
    (False, OLD, "Keep the old app for now"), (False, "", "no token for the Facebook Page")])
def test_status_says_in_plain_words_which_token_is_in_use(meta, db, monkeypatch, gives, old, says):
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", old)
    meta.gives = gives
    assert "not checked yet" in mt.line(db)
    mt.check(db, lambda text, **k: None, NOW)
    assert says in status_page.text(db)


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


def test_a_post_without_a_graph_is_asked_three_times_at_most(meta, db):
    _measured(db, "r1", days=6)
    meta.insights = {"post_video_avg_time_watched": 9000}
    for _ in range(6):
        assert audience.fill_retention(db, NOW, lambda s: None) == 0
    assert len([1 for _, p, _, _ in meta.asked if p.endswith("video_insights")]) == audience.RETENTION_TRIES


@pytest.mark.parametrize("status, code", [(403, 200), (400, 4), (429, 32), (500, 1)])
def test_a_refusal_that_meets_every_post_ends_the_pass_and_counts_for_none(meta, db, status, code):
    for n in range(4):
        _measured(db, f"r{n}", days=5 + n)
    token = mt.page_token()
    meta.no_insights = {token: (status, code, "no")}
    assert audience.fill_retention(db, NOW, lambda s: None) == 0
    assert len([1 for _, p, _, _ in meta.asked if p.endswith("video_insights")]) == 1
    meta.no_insights = {}
    assert audience.fill_retention(db, NOW, lambda s: None) == 4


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
    assert len(found["missing"]) == len(says) and all(any(s in m for m in found["missing"]) for s in says)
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


# ------------------------------------------------------------------ 5. another channel is another id

def test_another_channel_is_another_id_and_no_new_token(meta, db, said, monkeypatch):
    mt.check(db, said.tell, NOW)
    first = mt.page_token()
    monkeypatch.setattr(config, "META_PAGE_ID", "5151")
    monkeypatch.setattr(config, "META_IG_ACCOUNT_ID", "6161")
    meta.pages = [Meta.page(), Meta.page("5151", ig="6161")]
    monkeypatch.setattr(mt, "_ask", lambda path, token, params: {"access_token": f"for-{path}"}
                        if params["fields"] == "access_token" else {"data": meta.pages})
    assert mt.page_token() == "for-5151" != first
    assert mt.check(db, said.tell, NOW + timedelta(hours=1))["missing"] == [] and said.out == []   # asked at once
