"""
src/platform_copy.py
====================
Each platform's own caption for one post (release addition, lander 2026-12-05).

Originality is rewarded and duplicates are demoted on every platform we post to (POSTING-STRATEGY-2026-12-05,
item 5): the Reel went out with one caption, word for word, as Instagram's caption, Facebook's text and the YouTube
Short's description. Each platform now receives its own text, derived deterministically from the one reviewed
caption: the same sentences (facts, hedges, the genuine question, the share line), the same hashtags line, the same
credit lines and the same AI disclosure, in an order and with an opening line of the platform's own. Nothing is
written here: no sentence is added that the writer, the fact check or the operator did not already pass, so no fact
can be invented.

  Instagram       the caption as written: its curiosity line first, shown before "more"
  Facebook        the curiosity line first, as on Instagram, then the genuine question, then the rest; no title line
                  (Upload-Post sends the title as facebook_title; lander, round 2). It opened on the body paragraph,
                  the second sentence, until the next release (production 2026-12-17: the Facebook Reel did not open
                  on the hook line Instagram's did)
  YouTube Short   the title leading the curiosity line ("<title>: <curiosity line>"), as YouTube descriptions do
  TikTok          the genuine question first, then the curiosity line and the rest (the future cross-post, QF-152)

The first comment varies the same way (platform_first_comments): the same genuine questions the reviewed copy
already asks, a different one per platform where the copy has one, else the title leading the question.

When a rule does not apply (no title, a one-paragraph caption, no question) or would repeat a text another platform
already receives, the next rule in that platform's order is used; the caption's limit (credits.CAPTION_MAX) is
kept. `identical_pairs` and `check_distinct` are the gate on a set of texts: a publish envelope whose platforms
would receive identical text is not sent.

Topic-agnostic: the rules read the caption's structure (lines, paragraphs, a question mark), never its words.
"""

from __future__ import annotations

import re

from . import sentence_ends

INSTAGRAM, FACEBOOK, YOUTUBE_SHORT, TIKTOK = "instagram", "facebook", "youtube_short", "tiktok"
PLATFORMS = (INSTAGRAM, FACEBOOK, YOUTUBE_SHORT, TIKTOK)
NAMES = {INSTAGRAM: "Instagram", FACEBOOK: "Facebook", YOUTUBE_SHORT: "YouTube Short", TIKTOK: "TikTok"}

_HASHTAG_ONLY = re.compile(r"^(?:\s*#\w+)+\s*$")
_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿][︎️‍\U0001F3FB-\U0001F3FF]*")


def _tail_line(line: str) -> bool:
    """A line that closes every platform's text as it is: hashtags only, a credit line, the AI disclosure."""
    from .credits import is_attribution_line
    from .publisher import ILLUSTRATION_DISCLOSURE
    s = line.strip()
    return bool(_HASHTAG_ONLY.match(s)) or is_attribution_line(s) or s == ILLUSTRATION_DISCLOSURE


def split_caption(caption: str) -> tuple[list[str], str]:
    """([the body's lines, blank lines kept as ""], the tail: the hashtags, credit and disclosure lines that close
    the caption, as written). The tail starts at the first tail line after which only tail or blank lines follow."""
    lines = (caption or "").strip("\n").split("\n")
    cut = len(lines)
    for i in range(len(lines) - 1, -1, -1):
        if not lines[i].strip() or _tail_line(lines[i]):
            cut = i
            continue
        break
    while cut < len(lines) and not lines[cut].strip():
        cut += 1
    body = lines[:cut]
    while body and not body[-1].strip():
        body.pop()
    return body, "\n".join(lines[cut:])


# Any emoji, flags and older symbols included, with what is joined to it.
_ANY_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2190-\u2bff][\ufe0e\ufe0f\u200d\u20e3\U0001F3FB-\U0001F3FF]*")
_FIRST_LINE = 125   # characters shown before "more" (script_engine.CAPTION_FIRST_LINE_MAX)


def only_emoji(text: str) -> bool:
    """Whether a line or a piece of one holds an emoji and no word."""
    return bool(_ANY_EMOJI.search(text or "")) and not re.search(r"[^\W_]", text)


def without_lone_emoji(text: str) -> str:
    """`text` with no line of only an emoji (rc97: a caption opened on one after its first sentence was taken out, and
    the short text read "<name>: <emoji>"). The emoji closes the sentence right above it; with none there, the first
    sentence below it; where that has its own emoji, or the caption's first line would pass what is shown before
    "more", it goes. Every other line is returned as it is, and so is a text with no words to put it with."""
    lines = (text or "").split("\n")
    if not any(only_emoji(ln) for ln in lines):
        return text

    def takes(i: int) -> bool:
        return 0 <= i < len(lines) and bool(lines[i].strip()) and not only_emoji(lines[i]) and not _tail_line(lines[i])

    def close(i: int, mark: str) -> None:
        from .short_caption import sentences
        line = lines[i].rstrip()
        said = sentences(line)[0]
        at = len(said) if line.startswith(said) else len(line)
        room = len(line) > _FIRST_LINE or len(line) + 1 + len(mark) <= _FIRST_LINE or any(map(takes, range(i)))
        if room and not _ANY_EMOJI.search(re.split(r"\w", line[:at])[-1]):   # no emoji of its own
            lines[i] = f"{line[:at]} {mark}{line[at:]}"

    if not any(map(takes, range(len(lines)))):
        return text
    i = 0
    while i < len(lines):
        if not only_emoji(lines[i]):
            i += 1
            continue
        mark = lines[i].strip()
        below = next((n for n in range(i + 1, len(lines)) if takes(n)), None)
        above = next((n for n in range(i - 1, -1, -1) if takes(n)), None)
        target = i - 1 if takes(i - 1) else below if below is not None else above
        if target is not None:
            close(target, mark)
        del lines[i]
        if i < len(lines) and not lines[i].strip() and (i == 0 or not lines[i - 1].strip()):
            del lines[i]   # the blank line beside it, now doubled or at the start
        elif i == len(lines) and i and not lines[i - 1].strip():
            del lines[i - 1]
    return "\n".join(lines)


def _join(body: list[str], tail: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(body).strip("\n"))
    return (text + ("\n\n" + tail if tail else "")).strip("\n")


def _paragraphs(body: list[str]) -> list[list[str]]:
    out: list[list[str]] = [[]]
    for line in body:
        if line.strip():
            out[-1].append(line)
        elif out[-1]:
            out.append([])
    return [p for p in out if p]


def _flatten(paragraphs: list[list[str]]) -> list[str]:
    body: list[str] = []
    for p in paragraphs:
        body += ([""] if body else []) + p
    return body


def _hook_split(body: list[str]) -> tuple[str, list[list[str]]] | None:
    """(the curiosity line, the paragraphs after it), or None when the caption has nothing after it. A caption written
    as one line of several sentences: its first sentence is the curiosity line, the others the paragraph after it."""
    paragraphs = _paragraphs(body)
    if not paragraphs:
        return None
    hook, first_rest = paragraphs[0][0], paragraphs[0][1:]
    rest = ([first_rest] if first_rest else []) + paragraphs[1:]
    if not rest:
        cut = next(iter(sentence_ends.breaks(hook, _SENTENCE_BREAK)), None)
        if cut is None:
            return None
        # The match includes any closing quotes and emoji. Only its trailing spaces separate the sentences.
        hook, rest = hook[:cut.end()].strip(), [[hook[cut.end():].strip()]]
    return hook, rest


# The first sentence of a line that has more after it: ends after . ! ? (a closing quote and decorating emoji kept)
# Never backtrack into the emoji at the end of a question and take it for a following sentence.
_DECORATION = r"""["'”’)\]]*(?:\s*""" + _EMOJI.pattern + r")*+"
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])" + _DECORATION + r"\s+(?=\S)")


def _body_first(body: list[str], tail: str, title: str) -> str | None:
    split = _hook_split(body)
    if split is None:
        return None
    hook, rest = split
    return _join(_flatten(rest[:1] + [[hook]] + rest[1:]), tail)


_QUESTION_END = re.compile(r"\?" + _DECORATION + r"$")


def _question_at(paragraphs: list[list[str]]) -> tuple[int, int, int, int] | None:
    """(paragraph, line, start, end) of the caption's genuine question: its last sentence that ends on a question
    mark (an emoji may follow it), never the curiosity line itself."""
    found = None
    for i, p in enumerate(paragraphs):
        for j, line in enumerate(p):
            if (i, j) == (0, 0):
                continue
            start = 0
            stops = [m.end() for m in sentence_ends.breaks(line, _SENTENCE_BREAK)]
            for stop in [*stops, len(line)]:
                part = line[start:stop].rstrip()
                if _QUESTION_END.search(part):
                    found = (i, j, start, start + len(part))
                start = stop
    return found


def _question_first(body: list[str], tail: str, title: str) -> str | None:
    paragraphs = _paragraphs(body)
    at = _question_at(paragraphs)
    if at is None:
        return None
    i, j, a, b = at
    line = paragraphs[i][j]
    question = line[a:b].strip()
    left = " ".join((line[:a] + " " + line[b:]).split())
    rest = [[(left if (n, k) == (i, j) else ln) for k, ln in enumerate(p) if (n, k) != (i, j) or left]
            for n, p in enumerate(paragraphs)]
    return _join(_flatten([[question]] + [p for p in rest if p]), tail)


def _question_next(body: list[str], tail: str, title: str) -> str | None:
    """The curiosity line first, then the genuine question as a paragraph of its own, then the rest: Facebook's order.
    None when the caption has no question, or when its question already follows the curiosity line."""
    paragraphs = _paragraphs(body)
    at = _question_at(paragraphs)
    if at is None:
        return None
    i, j, a, b = at
    line = paragraphs[i][j]
    left = " ".join((line[:a] + " " + line[b:]).split())
    rest = [[(left if (n, k) == (i, j) else ln) for k, ln in enumerate(p) if (n, k) != (i, j) or left]
            for n, p in enumerate(paragraphs)]
    rest = [p for p in rest if p]
    head, after = rest[0][:1], ([rest[0][1:]] if rest[0][1:] else []) + rest[1:]
    ordered = [head, [line[a:b].strip()]] + after
    return None if ordered == paragraphs else _join(_flatten(ordered), tail)


def _hook_last(body: list[str], tail: str, title: str) -> str | None:
    """The curiosity line moved to close the body, before its last paragraph (the share line or the question)."""
    split = _hook_split(body)
    if split is None:
        return None
    hook, rest = split
    return _join(_flatten(rest[:-1] + [[hook]] + rest[-1:]), tail) if len(rest) > 1 else None


def _title_lead(body: list[str], tail: str, title: str) -> str | None:
    """The title leading the first line ("<title>: <curiosity line>"), TikTok's last resort before the label line."""
    label = " ".join(_EMOJI.sub("", title or "").split()).strip().rstrip(":")
    first = next((n for n, ln in enumerate(body) if ln.strip()), None)
    if not label or first is None or body[first].strip().casefold().startswith(label.casefold()):
        return None
    return _join(body[:first] + [f"{label}: {body[first].strip()}"] + body[first + 1:], tail)


def _label_last(body: list[str], tail: str, title: str) -> str | None:
    """The title as a closing line of the body, before the hashtags and credits: the last resort of a one-sentence
    caption."""
    label = " ".join(_EMOJI.sub("", title or "").split()).strip()
    if not label or not any(ln.strip() for ln in body):
        return None
    return _join(body + ["", label], tail)


# Round 2 (lander): Facebook opens on the body, never a title line (Upload-Post also sends facebook_title)
def _label_first(body: list[str], tail: str, title: str) -> str | None:
    """The title as a line of its own above the body: TikTok's last resort (never Facebook's: Upload-Post sends
    Facebook the title as facebook_title)."""
    label = " ".join(_EMOJI.sub("", title or "").split()).strip()
    if not label or not any(ln.strip() for ln in body):
        return None
    return _join([label, ""] + body, tail)


_RULES = {
    FACEBOOK: (_question_next, _label_last),   # the curiosity line stays first (item (18))
    YOUTUBE_SHORT: (_title_lead, _hook_last, _question_first, _body_first, _label_last),
    TIKTOK: (_question_first, _hook_last, _label_last, _body_first, _title_lead, _label_first),
}


def platform_captions(caption: str, title: str = "") -> dict[str, str]:
    """{platform: the text it receives} for one post (PLATFORMS), deterministic. Instagram's is the caption as
    written; each other platform takes the first of its rules (_RULES) that applies, keeps the caption's limit and
    gives a text no platform before it receives. When none does, it takes the caption as written, and
    check_distinct refuses the set."""
    from .credits import CAPTION_MAX
    caption = caption or ""
    body, tail = split_caption(caption)
    out = {INSTAGRAM: caption}
    for platform, rules in _RULES.items():
        chosen = caption
        for rule in rules:
            text = rule(body, tail, title)
            if text and text not in out.values() and (len(text) <= CAPTION_MAX or len(text) <= len(caption)):
                chosen = text
                break
        out[platform] = chosen
    return out


def facebook_grid_caption(text: str) -> str:
    """A carousel caption in Facebook's own order, for a grid post whose text would otherwise be Instagram's word for
    word: its curiosity line first with the question next (as the Reel's Facebook text), else the body first, else the
    question first, else the curiosity line last; `text` itself when no rule applies (check_distinct then refuses the
    set)."""
    body, tail = split_caption(text)
    for rule in (_question_next, _body_first, _question_first, _hook_last):
        out = rule(body, tail, "")
        if out and out.strip() != (text or "").strip():
            return out
    return text


def platform_first_comments(first_comment: str, caption: str, title: str = "") -> dict[str, str]:
    """{platform: its first comment} for one post, deterministic, nothing written: Instagram and Facebook take the
    first comment as written (Upload-Post sends one first_comment for both: they are one request); the YouTube Short
    and the TikTok cross-post take, in order, the caption's own genuine question, "<title>: <first comment>" or
    "<first comment> (<title>)", the first not already given. Bait is removed first (bait_check.strip_bait). An
    empty first comment stays empty."""
    from .bait_check import strip_bait
    first = strip_bait(first_comment or "")[0].strip()
    if not first:
        return {p: "" for p in PLATFORMS}
    paragraphs = _paragraphs(split_caption(caption or "")[0])
    at = _question_at(paragraphs)
    asked = strip_bait(paragraphs[at[0]][at[1]][at[2]:at[3]].strip())[0] if at else ""
    label = " ".join(_EMOJI.sub("", title or "").split()).strip().rstrip(":")
    led = f"{label}: {first}" if label else ""   # the question's own capital kept (a name may start it)
    trailed = f"{first} ({label})" if label else ""
    out = {INSTAGRAM: first, FACEBOOK: first}
    for platform in (YOUTUBE_SHORT, TIKTOK):
        # the caption's question must be one; the title forms need not (a first comment may be a fact; review F2)
        out[platform] = next((c for c in (asked, led, trailed) if c and c not in out.values()), first)
    return out


def identical_pairs(texts: dict[str, str]) -> list[tuple[str, str]]:
    """Each pair of platforms whose texts are identical (after outer whitespace), in PLATFORMS order; empty texts
    (a platform not posted) are not compared."""
    keys = [k for k in texts if (texts[k] or "").strip()]
    return [(a, b) for n, a in enumerate(keys) for b in keys[n + 1:] if texts[a].strip() == texts[b].strip()]


def check_distinct(texts: dict[str, str], what: str = "post") -> None:
    """Raises ValueError when two platforms would receive identical text for one post (duplicates are demoted on
    every platform)."""
    pairs = identical_pairs(texts)
    if pairs:
        said = ", ".join(f"{NAMES.get(a, a)} and {NAMES.get(b, b)}" for a, b in pairs)
        raise ValueError(f"Not posted: {said} would receive identical text for this {what}; each platform gets its "
                         "own caption. Edit the caption so it has a title or more than one paragraph.")
