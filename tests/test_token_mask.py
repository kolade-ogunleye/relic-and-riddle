"""src/token_mask.py, tested directly (audit of rc103: the rule that keeps Meta tokens out of logs, messages and the
database had no test of its own; it was met only through its callers)."""
import json
import traceback

import pytest

from src import token_mask
from src.token_mask import bearer, meta_tokens, number, refusal, words

TOKEN = "EAAG" + "x7Qk2bLm9ZpRtVw4" * 8          # the form of a real one: "EAA", then well over 100 letters and digits
SHORT = "EAAB" + "a1B2c3D4e5" * 3                 # a cut one still counts when it stands on its own


@pytest.mark.parametrize("text", [
    "{t}",
    "Malformed access token {t}",
    "https://graph.facebook.com/v26.0/17840/media?fields=id&access_token={t}",
    "https://graph.facebook.com/v26.0/17840/media?access_token={t}&limit=50",
    "next=https%3A%2F%2Fgraph.facebook.com%2Fme%3Faccess_token%3D{t}%26limit%3D5",
    "Authorization: Bearer {t}",
    "HTTPSConnectionPool(host='graph.facebook.com', port=443): Max retries exceeded with url: /v26.0/me"
    "?access_token={t} (Caused by NewConnectionError('...'))",
    "token='{t}'",
    "word{t}",                                    # glued to a word: masked for its length
    "first {t}\nsecond {t}",
])
def test_a_token_is_masked_whole_wherever_it_stands(text):
    for token in (TOKEN, SHORT) if "word" not in text else (TOKEN,):
        masked = meta_tokens(text.format(t=token))
        assert token not in masked and token[:12] not in masked and "***" in masked
        assert masked == text.format(t="***")     # and nothing else of the line is touched


def test_a_token_inside_json_is_masked_and_the_json_still_reads():
    stored = json.dumps({"error": {"message": f"Invalid OAuth access token - {TOKEN}", "code": 190},
                         "paging": {"next": f"https://graph.facebook.com/v26.0/1/media?access_token={TOKEN}&after=x"},
                         "tokens": [TOKEN, SHORT]})
    masked = meta_tokens(stored)
    assert TOKEN not in masked and SHORT not in masked
    read = json.loads(masked)
    assert read["error"] == {"message": "Invalid OAuth access token - ***", "code": 190}
    assert read["paging"]["next"] == "https://graph.facebook.com/v26.0/1/media?access_token=***&after=x"
    assert read["tokens"] == ["***", "***"]


def test_a_token_inside_a_traceback_is_masked():
    def ask():
        raise ConnectionError(f"Max retries exceeded with url: /v26.0/me?access_token={TOKEN}")
    try:
        try:
            ask()
        except ConnectionError as e:
            raise RuntimeError(f"Graph GET failed: {e}") from e
    except RuntimeError:
        text = traceback.format_exc()
    assert text.count(TOKEN) == 2                 # the error and the one it came from
    masked = meta_tokens(text)
    assert TOKEN not in masked and masked.count("access_token=***") == 2
    assert "Traceback (most recent call last)" in masked and "RuntimeError: Graph GET failed" in masked


@pytest.mark.parametrize("kept", [
    "AgACAgEAAxkBAAIBcGZ1abcdefghijklmnopqrstuvwxyz0123456789abcdef-x_yQ",   # a Telegram file id: sent again later
    "abc/EAA" + "q" * 40,                                                    # inside base64 (a signature)
    "EAA",                                                                   # the letters alone
    "EAAshort",                                                              # too short to be one
    "SEAAN" + "b" * 30,                                                      # glued and far too short
    "",
    "nothing of the kind",
])
def test_what_is_no_token_is_left_as_it_is(kept):
    assert meta_tokens(kept) == kept


@pytest.mark.parametrize("odd", [
    None, 0, 3.5, b"bytes with " + TOKEN.encode(), bytearray(b"EAA\xff\xfe"), ["a list", TOKEN], {"k": TOKEN},
    ValueError(f"bad {TOKEN}"), object(), "\ud800 a lone surrogate " + TOKEN, "\x00" + TOKEN, "EAA" * 50_000,
    TOKEN * 2_000, "%" * 10_000 + "EAA", "%3" + TOKEN, "é" + TOKEN + "é",
])
def test_masking_never_raises_and_always_answers_a_string_without_the_token(odd):
    masked = meta_tokens(odd)
    assert isinstance(masked, str) and TOKEN not in masked


def test_a_string_without_the_letters_is_the_same_object():
    line = "an ordinary log line"
    assert meta_tokens(line) is line              # the cheap path every log line takes


def test_the_header_carries_the_token_and_nothing_else():
    assert bearer(TOKEN) == {"Authorization": f"Bearer {TOKEN}"}
    assert meta_tokens(str(bearer(TOKEN))) == "{'Authorization': 'Bearer ***'}"


@pytest.mark.parametrize("value, read", [(190, 190), ("190", 190), (" 7 ", 7), (None, None), ("", None), ("x", None),
                                         ([], None), (2.9, 2)])
def test_number_reads_a_number_or_none(value, read):
    assert number(value) == read


def test_a_refusal_is_its_numbers_never_metas_words():
    error = {"message": f"Malformed access token {TOKEN}", "type": "OAuthException", "code": 190, "error_subcode": 463,
             "fbtrace_id": "A1b2"}
    assert refusal(400, error) == "HTTP 400, code 190, subcode 463"
    assert refusal(400, {"code": "190"}) == "HTTP 400, code 190"
    assert refusal(400, {"code": 100, "error_subcode": 0}) == "HTTP 400, code 100"
    for no_object in (None, "a string " + TOKEN, [error], 5):
        assert refusal(502, no_object) == "HTTP 502"
    assert refusal(400, {"code": TOKEN, "error_subcode": TOKEN}) == "HTTP 400"     # no number: nothing of it


@pytest.mark.parametrize("code, sub, begins", [
    (190, None, "Meta does not accept the token any more"), (10, None, "a permission is missing"),
    (200, None, "a permission is missing"), (299, None, "a permission is missing"),
    (283, None, "a permission is missing"), (100, None, "Meta cannot do that with this video or file"),
    (100, 33, "Meta does not find this video, or the token may not see it"), (368, None, "Meta has blocked this"),
    (1, None, "Meta had a fault"), (2, None, "Meta had a fault"), (4, None, "too many requests for now"),
    (613, None, "too many requests for now"), (99999, None, "Meta refused it"), (None, None, "Meta refused it"),
    ("190", "463", "Meta does not accept the token any more"),
])
def test_the_words_say_what_a_refusal_means_with_its_numbers(code, sub, begins):
    said = words(400, code, sub)
    assert said.startswith(begins) and said.endswith(")") and "(HTTP 400" in said
    if token_mask.number(sub):
        assert f"subcode {token_mask.number(sub)}" in said
