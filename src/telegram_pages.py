"""Persistent pages for long text panels; evidence is never silently truncated.

Telegram counts a message's 4,096 (a caption's 1,024) characters after its HTML is parsed: tags cost nothing, an
entity (&amp;) is one character, and the count is in UTF-16 units. Every budget here is that displayed length, and
a text is only ever cut between tokens, with the tags open at the cut closed there and opened again on the next
page, so a link, a bold run or a quote survives a page break (QF-216: six receipt links of 559 displayed units but
7,185 raw characters became "Page 1 of 1" and six inert names)."""
import hashlib
import html
import re

from . import sentence_ends
from .telegram_state import get, put

_TOKEN = re.compile(r"(<[^>]*>|&#?[a-zA-Z0-9]+;)")
_BREAK = re.compile(r"<br\s*/?>", re.I)


def _units(text):
    """Displayed UTF-16 units of a piece of plain (already unescaped) text."""
    return len(text.encode("utf-16-le")) // 2


def _tokens(text):
    """(kind, token, displayed units): "open" (with its tag name), "close", "void" or "text" (one character, or
    one entity) in document order."""
    for token in _TOKEN.split(_BREAK.sub("\n", str(text or ""))):
        if not token:
            continue
        if token.startswith("<") and token.endswith(">"):
            inner = token[1:-1].strip()
            name = (inner.lstrip("/").split() or [""])[0].rstrip("/").lower()
            kind = "close" if inner.startswith("/") else "void" if inner.endswith("/") or not name else "open"
            yield kind, token, name, 0
        elif token.startswith("&") and token.endswith(";"):
            yield "text", token, "", _units(html.unescape(token))
        else:
            for char in token:
                yield "text", char, "", _units(char)


def shown_len(text):
    """A text's length as Telegram counts it (after its entities are parsed, in UTF-16 units)."""
    return sum(units for _, _, _, units in _tokens(text))


def _close(stack):
    return "".join(f"</{name}>" for name, _ in reversed(stack))


def _reopen(stack):
    return "".join(token for _, token in stack)


def split(text, room):
    """`text` (HTML) in pages of at most `room` displayed units each, nothing lost: each page cut at its last line
    break past half the page, else its last space, else where the page is full; the tags open at a cut are closed
    on that page and opened again on the next."""
    room = max(1, int(room))
    pages, out, stack, cost = [], [], [], 0
    line = space = None   # (index in out, open tags there, cost there) of the last break of each kind
    for kind, token, name, units in _tokens(text):
        if kind == "open":
            stack.append((name, token))
        elif kind == "close":
            for k in range(len(stack) - 1, -1, -1):
                if stack[k][0] == name:
                    del stack[k:]
                    break
        if kind == "text" and cost and cost + units > room:
            at = line if line and line[2] * 2 >= room else space or line
            if at is None:
                at = (len(out), list(stack), cost)
            index, open_then, cost_then = at
            pages.append("".join(out[:index]).rstrip(" \n") + _close(open_then))
            rest = out[index:]
            while rest and rest[0] in (" ", "\n"):
                rest.pop(0)
                cost_then += 1
            out, cost = [_reopen(open_then)] + rest, cost - cost_then
            line = space = None
        out.append(token)
        cost += units
        if kind == "text" and token in ("\n", " "):
            mark = (len(out), list(stack), cost)
            if token == "\n":
                line = mark
            else:
                space = mark
    last = "".join(out)
    if last.strip() or not pages:
        pages.append(last)
    return pages


def truncate(text, room):
    """`text` (HTML) cut to at most `room` displayed units, with an ellipsis where it was cut and its open tags
    closed; a text that fits is returned as it is."""
    text = str(text or "")
    if shown_len(text) <= room:
        return text
    out, stack, cost = [], [], 0
    for kind, token, name, units in _tokens(text):
        if kind == "text" and cost + units > room - 1:
            break
        if kind == "open":
            stack.append((name, token))
        elif kind == "close":
            for k in range(len(stack) - 1, -1, -1):
                if stack[k][0] == name:
                    del stack[k:]
                    break
        out.append(token)
        cost += units
    return "".join(out) + "…" + _close(stack)


_SENTENCE_END = re.compile(r"[.!?][)\"'’”]*(?=\s)")


def sentence_stops(text: str) -> list[int]:
    """End offsets for complete sentences in a message, including their closing marks."""
    return [m.end() for m in sentence_ends.breaks(text + " ", _SENTENCE_END)]


def shorten_plain(text, room):
    """Plain `text` in at most `room` displayed units: whole when it fits, else cut at its last sentence end that
    keeps at least half the room, else at its last word end, with "…" where it was cut (rc88: the progress card cut
    the operator's note at 160 characters with 2,366 to spare; a card shortens only past its limit)."""
    text = " ".join(str(text or "").split())
    if _units(text) <= room:
        return text
    if room < 2:
        return "…" if room == 1 else ""
    head, used = [], 0
    for char in text:   # the longest start that leaves a unit for the marker
        used += _units(char)
        if used > room - 2:
            break
        head.append(char)
    head = "".join(head)
    beyond = text[len(head):][:40]
    ends = [end for end in sentence_stops(head + beyond) if end <= len(head)]
    if ends and ends[-1] * 2 >= len(head):
        return head[:ends[-1]] + " …"
    whole_word = text[len(head):len(head) + 1] == " "
    cut = head if whole_word or " " not in head else head.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:·(—-") + "…"


PAGE_ABOVE = 4000  # displayed UTF-16 units; Telegram's 4,096 counts the text after its tags are parsed
PAGE_ROOM = 3100   # displayed units a page holds under its "Page n of m" line


LAST_PAGE = ("v2.weekask:",)   # a button that acts on all of a text stands on its last page only: read, then act


def panel(db, text, buttons):
    if shown_len(text) <= PAGE_ABOVE:
        return text, buttons
    pages = split(text, PAGE_ROOM)
    key = hashlib.sha256((text + repr(buttons)).encode()).hexdigest()[:32]
    put(db, "pages", key, {"pages": pages, "buttons": buttons})
    return render(db, key, 0)


def render(db, key, number):
    value = get(db, "pages", key)
    if not value or not 0 <= number < len(value["pages"]):
        from .telegram_ui import HOME
        return "This page has expired. Reopen the command.", [[HOME]]
    pages = value["pages"]
    from .control import pager
    from .telegram_bot import format_responsive_keyboard
    rows = value.get("buttons") or []
    if number < len(pages) - 1:
        rows = [kept for row in rows if (kept := [b for b in row if not str(b.get("callback_data") or "").startswith(
            LAST_PAGE)])]
    return (f"<b>Page {number+1} of {len(pages)}</b>\n\n" + pages[number],
            pager(f"page:{key}:", number, len(pages)) + format_responsive_keyboard(rows))
