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
          "post_video_followers": 3, "post_video_retention_graph": {"0": 1.0, "15": 0.42}}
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
    assert out == {**SERVED, "video_id": VIDEO}


def test_a_metric_meta_refuses_does_not_sink_the_others(graph, monkeypatch):
    # The next metric Meta retires: the batch fails with #100, then each metric is asked alone.
    monkeypatch.setattr(audience, "FB_METRICS", audience.FB_METRICS + ("post_retired_next",))
    out = audience.facebook_insights(VIDEO)
    assert out == {**SERVED, "video_id": VIDEO}
    assert graph[0] == list(audience.FB_METRICS)
    assert graph[1:] == [[m] for m in audience.FB_METRICS]


def test_when_every_metric_is_refused_meta_s_own_message_is_raised(graph, monkeypatch):
    monkeypatch.setattr(audience, "FB_METRICS", ("post_impressions_unique",))
    refused = r"HTTP 400: \(#100\) The value must be a valid insights metric \(code 100\)"
    with pytest.raises(RuntimeError, match=refused):
        audience.facebook_insights(VIDEO)


def test_stored_rows_with_the_retired_metric_still_give_a_reach():
    assert audience.derived({"post_impressions_unique": 9}, None)["reach"] == 9.0
