"""rc104, security: a Meta token is sent in the Authorization header, never in a request's address.

Audit of rc103 (security-4): accounts, audience, the caption check and the two Graph publishers passed access_token as
a query parameter, and an HTTP library repeats the whole address in its errors, so every log line depended on the
redaction catching it. A read now carries the token as src/token_mask.py bearer() gives it. All HTTP here is faked.
"""
import ast
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from src import accounts, audience, config, fb_caption_check, meta_token, publisher
from src.token_mask import bearer

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "EAAG" + "x7Qk2bLm9ZpRtVw4" * 8
PAGE_TOKEN = "EAAP" + "m3Nq8sTu1VwXy5Za" * 8


def answer(body, status=200):
    return SimpleNamespace(status_code=status, ok=status < 400, headers={}, text="", json=lambda: body)


@pytest.fixture
def asked(monkeypatch):
    """Every requests call of the test, as (method, url, params, headers, data)."""
    calls, bodies = [], {}

    def request(method, url, params=None, headers=None, data=None, timeout=None, **kw):
        calls.append((method, url, dict(params or {}), dict(headers or {}), data))
        for part, body in bodies.items():
            if part in url:
                return body if isinstance(body, SimpleNamespace) else answer(body)
        return answer({})
    monkeypatch.setattr(requests, "request", request)
    monkeypatch.setattr(requests, "get", lambda url, **kw: request("GET", url, **kw))
    for name, value in (("META_ACCESS_TOKEN", TOKEN), ("META_IG_ACCOUNT_ID", "17840"), ("META_PAGE_ID", "48200"),
                        ("META_GRAPH_VERSION", "v26.0")):
        monkeypatch.setattr(config, name, value)
    return SimpleNamespace(calls=calls, answers=bodies)


def only_in_the_header(call, token):
    _method, url, params, headers, data = call
    assert headers.get("Authorization") == f"Bearer {token}"
    assert "access_token" not in params and token not in url and token not in str(params)
    prepared = requests.Request("GET", url, params=params, headers=headers).prepare()
    assert token not in prepared.url              # the address requests would put in an error of its own


def test_the_account_check_sends_its_token_in_the_header(asked):
    asked.answers["/17840"] = {"username": "stand-in"}
    assert accounts._meta() == {"configured": True, "valid": True}
    (call,) = asked.calls
    assert call[1] == "https://graph.facebook.com/v26.0/17840" and call[2] == {"fields": "username"}
    only_in_the_header(call, TOKEN)


def test_the_account_check_still_reads_a_refusal_by_its_numbers(asked):
    asked.answers["/17840"] = answer({"error": {"message": f"Malformed access token {TOKEN}", "code": 190}}, 400)
    assert accounts._meta() == {"configured": True, "valid": False, "error": "HTTP 400, code 190"}


def test_the_recent_media_are_asked_with_the_token_in_the_header(asked):
    asked.answers["/17840/media"] = {"data": []}
    found, how = audience.instagram_media_id({"response": {}})
    assert found is None and "no media item matched" in how
    (call,) = asked.calls
    assert call[2] == {"fields": "id,permalink,timestamp,media_product_type,media_type", "limit": 50}
    only_in_the_header(call, TOKEN)


def test_insights_are_asked_with_the_token_in_the_header_also_one_metric_at_a_time(asked):
    asked.answers["/insights"] = answer({"error": {"message": "(#100) metric is not valid", "code": 100}}, 400)
    base = "https://graph.facebook.com/v26.0/999/insights"
    values, errors = audience._insights(base, ("reach", "saved"), TOKEN, "IG")
    assert values == {} and len(errors) == 3      # the batch, then each metric on its own
    assert [c[2] for c in asked.calls] == [{"metric": "reach,saved"}, {"metric": "reach"}, {"metric": "saved"}]
    for call in asked.calls:
        only_in_the_header(call, TOKEN)


def test_the_pages_reels_and_a_videos_text_are_read_with_the_page_token_in_the_header(asked, monkeypatch):
    monkeypatch.setattr(meta_token, "with_page_token", lambda call, kind="": call(PAGE_TOKEN))
    monkeypatch.setattr(meta_token, "available", lambda: True)
    asked.answers["/video_reels"] = {"data": []}
    asked.answers["/77"] = {"id": "77", "description": "the text Facebook shows"}
    assert audience.facebook_video_id_for({"response": {}}) == (None, "no Page reel matched")
    assert fb_caption_check._read("77") == "the text Facebook shows"
    reels, text = asked.calls
    assert reels[2] == {"fields": "id,created_time,permalink_url", "limit": 25} and text[2] == {"fields": "description"}
    for call in (reels, text):
        only_in_the_header(call, PAGE_TOKEN)


def test_a_network_error_of_a_read_holds_no_token_any_more(asked, monkeypatch):
    def get(url, params=None, headers=None, timeout=None):
        prepared = requests.Request("GET", url, params=params, headers=headers).prepare()
        raise requests.ConnectionError(f"HTTPSConnectionPool: Max retries exceeded with url: {prepared.url}")
    monkeypatch.setattr(requests, "get", get)
    with pytest.raises(requests.RequestException) as caught:
        audience._get("https://graph.facebook.com/v26.0/1/insights", {"metric": "reach"}, bearer(TOKEN))
    assert TOKEN not in str(caught.value) and "metric=reach" in str(caught.value)


@pytest.mark.parametrize("make, body, fields", [
    (lambda: publisher.InstagramGraphPublisher(token=TOKEN, ig_user_id="17840", poll_interval=0),
     {"status_code": "FINISHED"}, "status_code,status"),
    (lambda: publisher.FacebookPageReelsPublisher(token=PAGE_TOKEN, page_id="48200", poll_interval=0),
     {"status": {"video_status": "ready"}}, "status"),
])
def test_a_publisher_waits_for_its_video_with_the_token_in_the_header(asked, make, body, fields):
    asked.answers["/555"] = body
    target = make()
    target._wait_until_ready("555")
    (call,) = asked.calls
    assert call[0] == "GET" and call[1].endswith("/555") and call[2] == {"fields": fields}
    only_in_the_header(call, target.token)


def _token_in_an_address(tree):
    """Calls that put a dict with an "access_token" key where a request's query goes: the keyword `params`, or any
    place but the keywords of a body (`data`, `json`, `files`)."""
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        places = [*node.args, *(k.value for k in node.keywords if k.arg not in ("data", "json", "files"))]
        for place in places:
            for d in (n for n in ast.walk(place) if isinstance(n, ast.Dict)):
                if any(isinstance(k, ast.Constant) and k.value == "access_token" for k in d.keys):
                    found.append(node.lineno)
    return found


def test_no_module_puts_an_access_token_into_a_requests_address():
    """The gate for the next call site: a token as a query parameter fails here. input_token (debug_token's subject,
    src/graph_watch.py and src/meta_token.py) is a different parameter and must stay one."""
    offenders = {}
    for path in [ROOT / "main.py", *sorted((ROOT / "src").glob("*.py")), *sorted((ROOT / "scripts").glob("*.py"))]:
        text = path.read_text(encoding="utf-8")
        if "access_token" not in text:
            continue
        lines = _token_in_an_address(ast.parse(text))
        if lines or re.search(r"""access_token=(\{|%s|["']\s*\+)""", text):     # written into an address by hand
            offenders[path.name] = lines or "a written-out access_token= address"
    assert offenders == {}


def test_the_gate_itself_sees_a_token_in_an_address_and_allows_one_in_a_body():
    bad = ast.parse('requests.get(url, params={"fields": "id", "access_token": t})\n'
                    '_get(url, {"metric": m, "access_token": t})\n')
    good = ast.parse('self._call("POST", url, data={"access_token": t})\n'
                     '_ask("debug_token", t, {"input_token": t})\n')
    assert _token_in_an_address(bad) == [1, 2] and _token_in_an_address(good) == []
