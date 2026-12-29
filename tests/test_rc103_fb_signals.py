"""rc103: the likes, comments and shares of Facebook's Reels, and their credit line read back once. Every answer here is
a stand-in made from Meta's documented schema (graph-api/reference/video and .../video_insights); nothing is asked."""
import json
from datetime import UTC, datetime, timedelta

import pytest
import requests

from src import audience, config, control, cover_selector, engagement_learning as el, fb_caption_check as cc
from src import meta_token, policy_watch, publisher

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
FULL = {"fb_reels_total_plays": 358, "post_video_avg_time_watched": 9000,
        "post_video_retention_graph": {"0": 1.0, "40": 0.3},
        "post_video_likes_by_reaction_type": {"REACTION_LIKE": 3, "REACTION_LOVE": 1, "REACTION_ANGER": 1},
        "post_video_social_actions": {"COMMENT": 2, "SHARE": 1}}
LINE = "📷 A. Painter, B. Carver (CC BY, cropped). Credits: credits.example/rr/amber/"
SENT = f"Amber Room: it vanished in 1945.\n\nWhere would you look?\n\n#History\n{LINE}"


class Meta:
    """Graph and Upload-Post. `gone`: the metrics Meta takes no more; `text`: a video's description (None: left out)."""

    def __init__(self):
        self.insights, self.gone, self.text, self.asked = dict(FULL), set(), SENT, []
        self.upload_post, self.refuses = None, None

    def __call__(self, url, params=None, headers=None, timeout=None):
        params = params or {}
        self.asked.append(url + ("?facebook" if params.get("platform") == "facebook" else ""))
        if "post-analytics" in url:
            return self.say({"platforms": {"facebook": {"post_metrics": self.upload_post}}} if self.upload_post
                            else {"message": "no such post"}, 200 if self.upload_post else 404)
        if self.refuses:
            return self.say({"error": {"code": self.refuses, "message": "no"}}, 400)
        if url.endswith("/video_insights"):
            asked = params["metric"].split(",")
            if self.gone & set(asked):
                return self.say({"error": {"code": 100, "message": "(#100) The value must be a valid insights metric"}},
                                400)
            return self.say({"data": [{"name": m, "period": "lifetime", "values": [{"value": self.insights[m]}]}
                                      for m in asked if m in self.insights]})
        assert params["fields"] == "description"
        return self.say({"id": "77", **({} if self.text is None else {"description": self.text})})

    @staticmethod
    def say(body, status=200):
        r = requests.Response()
        r.status_code, r._content = status, json.dumps(body).encode()
        return r


@pytest.fixture
def meta(monkeypatch):
    meta_token.forget()
    m = Meta()
    monkeypatch.setattr(requests, "get", m)
    for name, value in (("META_ACCESS_TOKEN", ""), ("META_PAGE_ACCESS_TOKEN", "EAAstand-in-page-token"),
                        ("META_PAGE_ID", "48200"), ("META_IG_ACCOUNT_ID", ""),
                        ("UPLOAD_POST_API_KEY", "stand-in-key")):
        monkeypatch.setattr(config, name, value)
    yield m
    meta_token.forget()


def post(db, run_id, age, sent=SENT, metrics=None, snapshot="7d", title="The Amber Room"):
    db.create_run(run_id, "01_topic", content_format="reel")
    db.update_run(run_id, "published", script_payload={"title": title})
    db.record_publication("01_topic", run_id, "upload-post", "published", {
        "request_id": run_id, "post_urls": {"facebook": "https://www.facebook.com/reel/77"},
        **({"facebook_text": sent} if sent else {})})
    audience.ensure_schema(db)
    with db._conn() as conn:
        conn.execute("UPDATE publications SET created_at = ? WHERE run_id = ?", ((NOW - age).isoformat(), run_id))
        if metrics:
            conn.execute("INSERT INTO audience_metrics VALUES (?, 'facebook', ?, ?, ?, ?)", (
                run_id, snapshot, metrics.get("source"), json.dumps(metrics), (NOW - timedelta(hours=1)).isoformat()))


def row(db, run_id, snapshot="7d"):
    with db._conn() as conn:
        return json.loads(conn.execute("SELECT metrics_json FROM audience_metrics WHERE run_id = ? AND platform = "
                                       "'facebook' AND snapshot = ?", (run_id, snapshot)).fetchone()[0])


# ------------------------------------------------------------------ 1. what is read

def test_likes_by_kind_comments_and_shares_are_kept_beside_the_views(meta):
    out = audience.facebook_insights("77")
    assert (out["likes"], out["angry"], out["comments"], out["shares"]) == (5, 1, 2, 1)
    assert out["reactions"] == {"like": 3, "love": 1, "anger": 1} and len(meta.asked) == 1
    m = audience.derived(out, 40.0)
    assert m["like_rate"] == 0.014 and m["reach"] is None and m["share_rate"] is None     # per view, never per account


@pytest.mark.parametrize("gone", [audience.FB_REACTIONS, audience.FB_ACTIONS, "post_video_followers"])
def test_a_metric_meta_removed_takes_no_other_down(meta, gone):
    meta.gone = {gone}
    out = audience.facebook_insights("77")
    assert out["fb_reels_total_plays"] == 358 and out["post_video_avg_time_watched"] == 9000
    assert ("likes" in out) == (gone != audience.FB_REACTIONS) and ("shares" in out) == (gone != audience.FB_ACTIONS)


NONE = {"likes": 0, "reactions": {}, "comments": 0, "shares": 0}


@pytest.mark.parametrize("reactions, actions, out", [
    ({}, {}, NONE),                                                     # answered, and nobody did anything
    ({"REACTION_LIKE": 2}, {"COMMENT": 1}, {"likes": 2, "reactions": {"like": 2}, "comments": 1, "shares": 0}),
    ({"like": 2, "love": 1}, {"shares": 4},
     {"likes": 3, "reactions": {"like": 2, "love": 1}, "comments": 0, "shares": 4}),
    (None, {"SHARE": 2}, {"comments": 0, "shares": 2}), ({}, None, {"likes": 0, "reactions": {}}), (None, None, {}),
    (7, 9, {"likes": 7}), ({"REACTION_LIKE": None}, {"COMMENT": None}, {"shares": 0}),   # no number: not known
    ({}, {"SOMETHING_NEW": 3}, {"likes": 0, "reactions": {}})])         # names we cannot read are no zeros
def test_a_kind_left_out_is_zero_and_a_metric_left_out_is_a_gap(reactions, actions, out):
    assert audience.facebook_signals(reactions, actions) == out


def _collected(meta, db, **insights):
    meta.insights.update(insights)
    post(db, "r1", timedelta(days=1, hours=1))
    audience.collect(db, NOW)
    return row(db, "r1", "1d")


def test_an_empty_answer_is_stored_as_zeros_and_nothing_else_is_asked(meta, db):
    kept = _collected(meta, db, **{audience.FB_REACTIONS: {}, audience.FB_ACTIONS: {}})
    assert {k: kept[k] for k in NONE} == NONE and not any(u.endswith("?facebook") for u in meta.asked)
    text, _ = control.analytics_platform(db, "fb", now=NOW)
    assert "Answers: 0 likes (0 per 100 views), 0 comments, 0 shares\n" in text
    m = audience.derived(kept, None)
    assert m["like_rate"] == 0 and el.share_reward({"platform": "facebook", **m}) == 0.0


def test_a_missing_kind_is_stored_as_zero(meta, db):
    kept = _collected(meta, db, **{audience.FB_ACTIONS: {"COMMENT": 1}})
    assert (kept["comments"], kept["shares"]) == (1, 0)


def test_a_refused_metric_stays_not_reported(meta, db):
    meta.gone = {audience.FB_ACTIONS}
    kept = _collected(meta, db)
    assert kept["likes"] == 5 and "comments" not in kept and "shares" not in kept
    assert "(comments and shares not reported)" in control.analytics_platform(db, "fb", now=NOW)[0]


def test_metas_first_answer_is_logged_once_as_it_came_without_a_token(meta, db, caplog):
    caplog.set_level("INFO", "src.audience")
    for n in range(2):
        post(db, f"r{n}", timedelta(days=1, hours=1 + n))
    audience.collect(db, NOW)
    said = [r.getMessage() for r in caplog.records if "as it came" in r.getMessage()]
    assert len(said) == 1 and '"REACTION_ANGER": 1' in said[0] and '"SHARE": 1' in said[0] and "EAA" not in said[0]
    assert db.get_setting(audience.RAW_SIGNALS) in said[0]


def test_what_the_graph_leaves_out_is_taken_from_upload_post(meta, db):
    post(db, "r1", timedelta(days=1, hours=1))
    del meta.insights[audience.FB_REACTIONS]
    meta.insights[audience.FB_ACTIONS] = {"SHARE": 2}
    meta.upload_post = {"views": 350, "likes": 6, "comments": 9}
    audience.collect(db, NOW)
    kept = row(db, "r1", "1d")
    assert (kept["likes"], kept["comments"], kept["shares"]) == (6, 0, 2)
    assert kept["source"] == "facebook-graph" and kept["fb_reels_total_plays"] == 358 and "views" not in kept


def test_a_silent_upload_post_costs_the_graphs_figures_nothing(meta, db):
    post(db, "r1", timedelta(days=1, hours=1))
    del meta.insights[audience.FB_REACTIONS]
    audience._add_missing_signals({}, "r1")
    data = {"comments": 2, "shares": 1}
    assert audience._add_missing_signals(data, "r1") == "" and data == {"comments": 2, "shares": 1}


# ------------------------------------------------------------------ 2. the Reels that are out already

def test_reels_of_the_last_28_days_get_their_likes_with_the_views_of_the_same_moment(meta, db):
    old = {"source": "facebook-graph", "fb_reels_total_plays": 200, "post_video_retention_graph": {"0": 1.0}}
    post(db, "young", timedelta(days=9), metrics=old)
    post(db, "older", timedelta(days=40), metrics=old)
    assert audience.fill_retention(db, NOW, lambda s: None) == 1
    kept = row(db, "young")
    assert kept["likes"] == 5 and kept["fb_reels_total_plays"] == 200 and kept["signals_views"] == 358
    assert kept["post_video_retention_graph"] == {"0": 1.0} and "retention_at" not in kept    # what was measured stays
    assert audience.derived(kept, None)["like_rate"] == 0.014 and "likes" not in row(db, "older")
    asked = len(meta.asked)
    assert audience.fill_retention(db, NOW + timedelta(days=1), lambda s: None) == 0 and len(meta.asked) == asked


def test_the_pass_mark_a_like_rate_for_every_reel_of_the_last_28_days(meta, db):
    for n in range(12):
        post(db, f"r{n}", timedelta(days=3 + 2 * n), metrics={"source": "facebook-graph", "fb_reels_total_plays": 90})
    for hour in range(3):
        audience.fill_retention(db, NOW + timedelta(hours=hour), lambda s: None)
    rates = [r["like_rate"] for r in audience.table(db)]
    assert len(rates) == 12 and sum(x is not None for x in rates) / 12 >= 0.95


# ------------------------------------------------------------------ 3. what learns from them

def test_no_question_is_scored_from_a_count_that_holds_our_own_comment():
    fb = {"platform": "facebook", "comments": 1.0, "rate_views": 100.0, "views": 100.0, "reach": None}
    assert el.question_reward(fb) is None and el.question_reward({**fb, "reach": 100.0}) is None
    assert el.question_reward({**fb, "platform": "instagram", "reach": 1000.0}) == 0.1
    rows = [{**fb, "run_id": f, "question_form": f, "share_form": s, "view_share_rate": r}
            for f, s, r in (("open", "identity", 0.002), ("opinion", "interest", 0.01))]
    line, = audience.asks_comparison(rows)
    assert "Share asks" in line and "(per view, best first): interest (1): 1.00%" in line


def test_angry_reactions_are_shown_and_never_scored():
    liked = {"platform": "facebook", "likes": 25.0, "views": 1000.0, "view_share_rate": 0.015}
    for score in (cover_selector.reward, el.share_reward):
        assert score(liked) == score({**liked, "angry": 25.0}) == 0.5


# ------------------------------------------------------------------ 4. the pages

def test_the_page_shows_the_answers_and_names_what_facebook_did_not_give(meta, db):
    post(db, "full", timedelta(days=8), metrics={"source": "facebook-graph", **audience.facebook_insights("77")})
    post(db, "gap", timedelta(days=9), title="Gol Gumbaz",
         metrics={"source": "facebook-graph", "fb_reels_total_plays": 90, "comments": 0})
    post(db, "bare", timedelta(days=10), title="Nazca",
         metrics={"source": "facebook-graph", "fb_reels_total_plays": 80})
    text, rows = control.analytics_platform(db, "fb", now=NOW)
    print(text)
    assert ("7d: 358 views\nAnswers: 5 likes (1.4 per 100 views), 2 comments (our own first one "
            "included, if it was sent), 1 share, 1 of the likes angry") in text
    assert "Answers: 0 comments (likes and shares not reported)" in text
    assert "Answers: likes, comments and shares not reported\n" in text
    assert not any("nswer" in b["text"] for r in rows for b in r)
    assert "likes and shares not reported" in control.analytics_video(db, "gap", NOW)[0]


# ------------------------------------------------------------------ 5. the credit line, read back once

@pytest.mark.parametrize("shown, found", [
    (SENT, "ok"), (SENT.replace("\n", "  ").replace("📷", ""), "ok"), (SENT.replace(LINE, ""), "missing"),
    (SENT.replace("Credits: credits.example/rr/amber/", ""), "cut"), (SENT[:-6] + "…", "cut")])
def test_the_line_is_whole_cut_or_missing(shown, found):
    assert cc.judge(SENT, shown) == found


@pytest.mark.parametrize("begins", ["https://", "http://", "https://www.", "www.", "HTTPS://WWW."])
def test_an_address_written_with_or_without_its_beginning_is_the_same(begins):
    other = SENT.replace("Credits: ", "Credits: " + begins)
    assert cc.judge(SENT, other) == cc.judge(other, SENT) == "ok"
    assert cc.judge(SENT, other.replace("/rr/amber/", "")) == "cut"


def test_a_text_without_a_credit_is_never_a_finding():
    assert cc.judge("Only words.\n\n#History", "") == "ok"


def test_ten_reels_that_stand_as_sent_say_nothing_and_are_read_once(meta, db):
    for n in range(10):
        post(db, f"r{n}", timedelta(hours=2 + n))
    said = []
    for hour in range(4):
        cc.check(db, lambda text, **k: said.append(text), NOW + timedelta(hours=hour))
    assert said == [] and len(meta.asked) == 10


def test_a_missing_line_is_said_once_and_quietly(meta, db, monkeypatch):
    from src import message_table
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True)
    post(db, "r1", timedelta(hours=2))
    post(db, "just-out", timedelta(minutes=5))
    post(db, "before-rc103", timedelta(hours=3), sent="")
    meta.text, said = "Amber Room: it vanished in 1945.", []
    for hour in range(0, 60, 1):
        cc.check(db, lambda text, section=None, group=None, key=None, **k: said.append((text, section, group, key)),
                 NOW + timedelta(minutes=hour))
    (text, section, group, key), = [s for s in said if s[3] == "caption-credit:r1"]
    assert "is missing" in text and (section, group) == ("info", "info")
    kind, = [k for k in message_table.TABLE if key.startswith(k.key)]
    assert kind.where == message_table.WAITS
    assert not [s for s in said if s[3] == "caption-credit:before-rc103"]


def test_an_answer_without_a_text_is_no_finding_and_is_asked_three_times(meta, db):
    post(db, "r1", timedelta(hours=2))
    meta.text, said = None, []
    for hour in range(48):
        cc.check(db, lambda text, **k: said.append(text), NOW + timedelta(hours=hour))
    assert said == [] and len(meta.asked) == cc.TRIES


def test_a_missing_permission_ends_the_pass_and_uses_up_no_try(meta, db):
    for n in range(3):
        post(db, f"r{n}", timedelta(hours=2 + n))
    meta.refuses = 200
    assert cc.check(db, lambda *a, **k: None, NOW) == 0 and len(meta.asked) == 1
    meta.refuses = None
    assert cc.check(db, lambda *a, **k: None, NOW) == 3


def test_the_receipt_keeps_the_text_facebook_was_sent(db, monkeypatch):
    class Stand:
        name, platforms = "upload-post", ("facebook", "instagram")

        def publish(self, envelope):
            return {"status": "published"}
    pub = publisher.MetaPublisher(db, publishers=[Stand()])
    monkeypatch.setattr(publisher, "_assert_recovery_unlocked", lambda: None)
    monkeypatch.setattr(pub, "voice_gate", lambda *a: {"blocked": False})
    monkeypatch.setattr(pub, "voice_posted", lambda *a, **k: "")
    db.create_run("r1", "01_topic", content_format="reel")
    meta = {"title": "T", "caption": "c", "approved_copy": {"reel.facebook_caption": SENT}}
    from src.publishable import APPROVED_COPY
    meta[APPROVED_COPY] = meta.pop("approved_copy")
    pub.publish_reel({"topic_id": "01_topic", "run_id": "r1", "platforms": ["facebook", "instagram"], "metadata": meta})
    kept = json.loads(db.list_publications("r1")[0]["response_payload_json"])
    assert kept["facebook_text"] == SENT


# ------------------------------------------------------------------ 6. the weekly search

def test_the_two_new_areas_look_back_a_year_once(db, monkeypatch):
    from src.models import PolicyDigest
    prompts = []
    monkeypatch.setattr(policy_watch, "claude_available", lambda: True)
    monkeypatch.setattr(policy_watch.claude_first, "on", lambda: False)
    monkeypatch.setattr(policy_watch, "research", lambda s, prompt, **k: prompts.append(prompt) or ("n", []))
    monkeypatch.setattr(policy_watch, "structured_call", lambda *a, **k: PolicyDigest(changes=[]))
    db.set_setting(policy_watch.LAST_CHECK_KEY, "2026-12-23T12:00:00+00:00")       # production: checked last week
    policy_watch.check(db, NOW)
    policy_watch.check(db, NOW + timedelta(days=7))
    first = [ln for ln in prompts[0].splitlines() if "first time" in ln]
    assert len(first) == 2 and "demotes" in first[0] and "links" in first[1] and "2025-12-28 to 2026-12-28" in first[1]
    assert "first time" not in prompts[1] and "limit on links" in prompts[1] and "2026-12-28 to" in prompts[1]
