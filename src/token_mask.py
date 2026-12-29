"""
src/token_mask.py
=================
Meta's answers may repeat a token, also a broken one ("Malformed access token EAA..."): a token that was pasted with one
character missing equals no setting, so masking the known ones leaves nearly all of it. Two rules, then:

- of a Meta refusal only its numbers are ever kept or said (`refusal`): the HTTP status, the code and the subcode;
- anything that looks like a Meta token is masked whole, by its form (`meta_tokens`), before a text is cut, logged,
  shown or stored: src/ops.py, src/audience.py, src/notifications.py and the settings and receipts of src/db.py.
"""
from __future__ import annotations

import re
from typing import Any

# Every Meta token begins with "EAA", also right after a percent-encoded sign ("%3DEAA...") or glued to a word. Glued it
# must be as long as a token is (well over 100 characters): Telegram's file ids hold "EAA" in their first letters
# ("AgACAgEAAxkBAA...") and are kept in this database. One inside base64 (a signature) is none.
META_TOKEN = re.compile(r"(?:(?<![A-Za-z0-9+/])|(?<=%[0-9A-Fa-f]{2}))EAA[0-9A-Za-z]{20,}|EAA[0-9A-Za-z]{80,}")

# What a refusal means, in words of ours
WORDS = {190: "Meta does not accept the token any more", 283: "a permission is missing", 10: "a permission is missing",
         100: "Meta cannot do that with this video or file", 368: "Meta has blocked this for now",
         **dict.fromkeys((1, 2), "Meta had a fault"),
         **dict.fromkeys((4, 17, 32, 341, 613), "too many requests for now"),
         **dict.fromkeys(range(200, 300), "a permission is missing")}


def meta_tokens(text: Any) -> str:
    """`text` with every Meta token masked. What is no string (an error, bytes, None) is read as its words first: the
    mask stands in log filters and error paths, where a raise of its own would lose the line it was to make safe."""
    if not isinstance(text, str):
        text = text.decode("utf-8", "replace") if isinstance(text, (bytes, bytearray)) else str(text)
    return META_TOKEN.sub("***", text) if "EAA" in text else text


def bearer(token: str) -> dict[str, str]:
    """The header a Graph request carries its token in. As a parameter (access_token=...) the token is part of the
    address, and an HTTP library repeats the whole address in its errors; a header it does not repeat. Only a token
    that is itself the thing asked about stays a parameter (debug_token's input_token: src/graph_watch.py,
    src/meta_token.py)."""
    return {"Authorization": f"Bearer {token}"}


def number(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def refusal(status: Any, error: Any) -> str:
    """"HTTP 400, code 190, subcode 463" of a Graph error object: never its message."""
    found = error if isinstance(error, dict) else {}
    code, sub = number(found.get("code")), number(found.get("error_subcode"))
    return f"HTTP {status}" + (f", code {code}" if code is not None else "") + (f", subcode {sub}" if sub else "")


def words(status: Any, code: Any, subcode: Any = None) -> str:
    """A refusal as you are told it: what it means, and its numbers."""
    code = number(code)
    why = ("Meta does not find this video, or the token may not see it" if code == 100 and number(subcode) == 33 else
           WORDS.get(code or 0, "Meta refused it"))
    return f"{why} ({refusal(status, {'code': code, 'error_subcode': subcode})})"
