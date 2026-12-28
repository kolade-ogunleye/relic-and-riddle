"""Facebook video insights survive a metric Meta retired (rc84).

Production, 2026-12-20: the Page video insights request still asked for post_impressions_unique, which Graph API
v25.0's changelog removes from Video Insights. One metric Meta does not take fails the whole request, so no Facebook
Reel was measured from the Graph. The fake Graph below answers in Meta's recorded shapes (a #100 invalid-metric
error for the whole batch; lifetime values per metric). No test touches a real API.
"""
import pytest

from src import audience, config

PAGE_TOKEN = "PAGETOKEN-qrstuvwxyz-SECRET"
VIDEO = "1234567890123456"
# What the Graph still serves for a Reel (the video_insights reference, lifetime period); anything else is refused.
SERVED = {"blue_reels_play_count": 1520, "fb_reels_total_plays": 1710, "post_video_avg_time_watched": 9100,
          "post_video_followers": 3, "post_video_retention_graph": {"0": 1.0, "15": 0.42},
          "post_video_likes_by_reaction_type": {"REACTION_LIKE": 4, "REACTION_ANGER": 1},
          "post_video_social_actions": {"COMMENT": 3, "SHARE": 2}}
KEPT = {**{k: v for k, v in SERVED.items() if k not in (audience.FB_REACTIONS, audience.FB_ACTIONS)},   # as stored
        "likes": 5, "reactions": {"like": 4, "anger": 1}, "angry": 1, "comments": 3, "shares": 2, "video_id": VIDEO}
INVALID = {"error": {"message": "(#100) The value must be a valid insights metric", "type": "OAuthException",
                     "code": 100, "fbtrace_id": "AbCdEfGhIjK"}}


class Resp:
    def __init__(self, body, status=200):
        self._body, self.status_code, self.ok = body, status, status < 400

    def json(self):
        return self._body


@pytest.fixture
def graph(monkeypatch):
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", PAGE_TOKEN)
    monkeypatch.setattr(config, "META_GRAPH_VERSION", "v26.0")
    calls = []

    def get(url, params=None, headers=None, timeout=None):
        assert url.endswith(f"/v26.0/{VIDEO}/video_insights"), url
        asked = params["metric"].split(",")
        calls.append(asked)
        if any(m not in SERVED for m in asked):
            return Resp(INVALID, 400)
        return Resp({"data": [{"name": m, "period": "lifetime", "values": [{"value": SERVED[m]}],
                               "id": f"{VIDEO}/video_insights/{m}/lifetime"} for m in asked]})

    monkeypatch.setattr(audience.requests, "get", get)
    return calls


def test_the_retired_metric_is_not_requested_and_the_reel_is_measured_in_one_call(graph):
    assert "post_impressions_unique" not in audience.FB_METRICS
    out = audience.facebook_insights(VIDEO)
    assert len(graph) == 1
    assert out == KEPT


def test_a_metric_meta_refuses_does_not_sink_the_others(graph, monkeypatch):
    # The next metric Meta retires: the batch fails with #100, then each metric is asked alone.
    monkeypatch.setattr(audience, "FB_METRICS", audience.FB_METRICS + ("post_retired_next",))
    out = audience.facebook_insights(VIDEO)
    assert out == KEPT
    assert graph[0] == list(audience.FB_METRICS)
    assert graph[1:] == [[m] for m in audience.FB_METRICS]


def test_when_every_metric_is_refused_metas_code_is_raised(graph, monkeypatch):
    monkeypatch.setattr(audience, "FB_METRICS", ("post_impressions_unique",))
    with pytest.raises(RuntimeError, match=r"^HTTP 400, code 100$"):       # its words may repeat a token: never kept
        audience.facebook_insights(VIDEO)


def test_stored_rows_with_the_retired_metric_still_give_a_reach():
    assert audience.derived({"post_impressions_unique": 9}, None)["reach"] == 9.0


# Review fix round: only a batch refused for its metrics is asked again metric by metric; any other refusal (an
# expired token, a rate limit, a permission, an object that does not exist, a server error) fails as one request.
EXPIRED = {"error": {"message": "Error validating access token: Session has expired on Sunday, 20-Dec-26.",
                     "type": "OAuthException", "code": 190, "error_subcode": 463, "fbtrace_id": "AbCdEfGhIjK"}}
OTHER_REFUSALS = [
    (EXPIRED, 400),
    ({"error": {"message": "(#4) Application request limit reached", "type": "OAuthException", "code": 4}}, 400),
    ({"error": {"message": "(#10) Not enough viewers for the media to show insights", "type": "OAuthException",
                "code": 10}}, 400),
    ({"error": {"message": "Unsupported get request. Object with ID '1234567890123456' does not exist, cannot be "
                           "loaded due to missing permissions, or does not support this operation",
                "type": "GraphMethodException", "code": 100, "error_subcode": 33}}, 400),
    ({"error": {"message": "An unexpected error has occurred. Please retry your request later.",
                "type": "OAuthException", "code": 2}}, 500),
]


@pytest.fixture
def refusing(monkeypatch):
    """requests.get answering every call with one refusal; returns (calls, set_answer)."""
    monkeypatch.setattr(config, "META_PAGE_ACCESS_TOKEN", PAGE_TOKEN)
    monkeypatch.setattr(config, "META_ACCESS_TOKEN", "IGTOKEN-abcdefghijklmnop-SECRET")
    monkeypatch.setattr(config, "META_GRAPH_VERSION", "v26.0")
    calls, answer = [], {}

    def get(url, params=None, headers=None, timeout=None):
        calls.append(params["metric"].split(","))
        return answer["resp"](params["metric"].split(","))

    monkeypatch.setattr(audience.requests, "get", get)
    return calls, answer


@pytest.mark.parametrize("body,status", OTHER_REFUSALS)
@pytest.mark.parametrize("platform", ["facebook", "instagram"])
def test_any_other_refusal_fails_as_one_request(refusing, body, status, platform):
    calls, answer = refusing
    answer["resp"] = lambda asked: Resp(body, status)
    with pytest.raises(RuntimeError) as raised:
        if platform == "facebook":
            audience.facebook_insights(VIDEO)
        else:
            audience.instagram_insights("17900000000000001")
    # never metric by metric; a refusal for want of a permission once more with the other token (src/meta_token.py)
    both = platform == "facebook" and (body["error"]["code"] in (10, 190) or body["error"].get("error_subcode") == 33)
    assert [len(asked) > 1 for asked in calls] == [True] * (1 + both)
    assert str(raised.value).startswith(f"HTTP {status}, code {body['error']['code']}")
    assert body["error"]["message"] not in str(raised.value)


def test_instagram_asks_metric_by_metric_only_when_the_batch_is_refused_for_a_metric(refusing):
    calls, answer = refusing
    refused = {"error": {"message": "(#100) The Media Insights API does not support the reels_skip_rate metric for "
                                    "this media product type.", "type": "OAuthException", "code": 100}}
    answer["resp"] = lambda asked: (Resp(refused, 400) if "reels_skip_rate" in asked else
                                    Resp({"data": [{"name": m, "values": [{"value": 7}]} for m in asked]}))
    out = audience.instagram_insights("17900000000000001")
    assert calls[0] == list(audience.IG_METRICS) and calls[1:] == [[m] for m in audience.IG_METRICS]
    assert "reels_skip_rate" not in out and out["views"] == 7 and out["media_id"] == "17900000000000001"
