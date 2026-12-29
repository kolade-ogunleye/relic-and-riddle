"""
src/bait_check.py
=================
Engagement bait and clickbait in the copy we post (release addition, lander 2026-12-05).

Meta demotes posts that "explicitly request engagement" (comments, shares, votes, tags, reactions, likes) and
clickbait: withheld information, sensational phrasing ("You won't believe..."), all caps or excessive exclamation
marks (transparency.meta.com content distribution guidelines, engagement bait and clickbait; summarised in the
FB text posts spec of 2026-12-05). TikTok and YouTube do not recommend spam either. A genuine question is not bait
and is always allowed: "What would you have built?" stays; "Tell us in the comments" goes.

  bait_findings   every bait phrase in a text: kind "ask" (an explicit ask to comment, share to a number of people,
                  tag, vote, react or type a set reply; script_engine.engagement_bait's patterns plus the comment
                  asks below), "clickbait" (sensational or withheld-information phrasing) or "shouting" (all-caps
                  runs, excessive exclamation marks)
  strip_bait      the text with each bait sentence removed where that is safe (the sentence is the ask or the
                  teaser itself and something else remains), excessive marks collapsed; returns what is left for
                  the one-edit path (the copy edit) to rewrite
  bait_phrases    bait_findings as "phrase (kind)" strings, for problems and records

The pipeline's credit lines (credits.is_attribution_line) and hashtag-only lines are not read: a photo's title or
an agency's capitals in a credit is not ours to reword. Display lines drawn in capitals by design (cover lines,
slide headings) are read with `shouting=False`.

Topic-agnostic: phrasing patterns only, no topic words.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import sentence_ends

ASK, CLICKBAIT, SHOUTING = "ask", "clickbait", "shouting"

_EMOJI = "☀-➿\U0001F300-\U0001FAFF"
# A clause starts at the text's start, after sentence or clause punctuation, a dash or an emoji, optionally after a
# joining word ("and let us know ...", "so tell us ...").
_START = (r"(?:^|(?<=[.!?\n:;,()—–" + _EMOJI + r"])|(?<=\s[-—–])|(?<=[" + _EMOJI + r"]️))\s*"
          r"(?:(?i:and|then|so|now|just|please|go\s+ahead\s+and)\s+)*")
_COMMENTS = r"(?:in|into|to|on)\s+(?:the\s+)?(?:comments?|replies|comment\s+section|thread|discussion|conversation)\b"
_ASK_VERB = (r"(?:comment|reply|respond|weigh\s+in|sound\s+off|chime\s+in|let\s+(?:us|me)\s+know|tell\s+(?:us|me)"
             r"|share\s+(?:it|them|yours|your\s+\w+(?:\s+\w+)?)|drop\s+(?:it|yours|(?:a|an|your)\s+\w+(?:\s+\w+)?)"
             r"|leave\s+(?:a|an|your)\s+\w+(?:\s+\w+)?|post\s+(?:it|yours|your\s+\w+(?:\s+\w+)?)|write\s+(?:it|yours)"
             r"|debate(?:\s+it)?|discuss(?:\s+it)?|join\s+the\s+(?:debate|discussion|conversation)|vote|answer)")
_COMMENT_ASKS = [
    # "Weigh in with your thoughts in the comments", "Let us know what you think in the comments", "Share your
    # theory in the comments", "Debate it in the comments" (the ask names the comments within the clause)
    re.compile(_START + r"(?i:" + _ASK_VERB + r")\b[^.!?\n]{0,80}?\b(?i:" + _COMMENTS + r")"),
    # "Comment below" once the direction word is gone ("Comment."), "Comment your answer", "Leave a comment"
    re.compile(_START + r"(?i:(?:comment|reply)\s+(?:below|your|with\s+your|now|and\s+(?:tell|say|share))\b"
               r"|(?:comment|reply)(?=\s*[.!]|\s*$)"
               r"|(?:leave|drop|write|post)\s+(?:us\s+)?(?:a|an|your)\s+(?:comment|reply)\b)"),
    # a tag ask joined to another clause ("... below and tag a friend who loves Rome")
    re.compile(r"\b(?i:and|or)\s+(?i:tag)\s+(?i:a|an|the|your|some|any|every|friends?|someone|somebody|anyone"
               r"|everyone)\b"),
    # review REL-BAIT S3: "Smash that like button", "Don't forget to like and share", "Let us know below", "Let me
    # know your thoughts below 👇" (once neutral_cues took the arrow, "below" alone is the cue), "Sound off below!"
    re.compile(r"(?i:\bsmash\s+(?:that|the|this)\s+(?:like|follow|subscribe|share)\b)"),
    re.compile(_START + r"(?i:(?:(?:don[’']?t|do\s+not|dont)\s+forget\s+to|remember\s+to|make\s+sure\s+(?:you|to))\s+"
               r"(?:like|share|follow|subscribe|comment)\b)"),
    re.compile(_START + r"(?i:(?:let\s+(?:us|me)\s+know|sound\s+off|tell\s+(?:us|me)|chime\s+in|weigh\s+in"
               r"|drop\s+(?:it|yours|your\s+\w+))\b[^.!?\n]{0,40}?\bbelow\b)"),
    # lander, QF-151 round 3: a bare one-word engagement question asks for a comment and nothing else ("Thoughts?",
    # "Agree?", "Yes or no?"); a real question ("Do you agree with the survey?") is not one
    re.compile(_START + r"(?i:(?:any\s+|your\s+)?thoughts|(?:do\s+you\s+)?agree|yes\s+or\s+no|true\s+or\s+false"
               r"|agree\s+or\s+disagree|am\s+i\s+right)\s*\?+(?=\s|$|[" + _EMOJI + r"])"),
]
_CLICKBAIT = [
    re.compile(r"\byou\s*(?:won[’']?t|will\s+not|wouldn[’']?t|will\s+never|[’']ll\s+never|would\s+never)\s+"
               r"(?:believe|guess)\b", re.I),
    re.compile(r"\b(?:will|would|is\s+going\s+to|are\s+going\s+to|might)\s+(?:shock|stun|blow)\s+(?:you|your\s+mind)\b",
               re.I),
    re.compile(r"\bblow\s+your\s+mind\b", re.I),
    re.compile(r"\byou[’']?(?:ll|\s+will)\s+be\s+(?:shocked|stunned|speechless|amazed)\b", re.I),
    re.compile(r"\bthe\s+(?:answer|truth|reason|result|ending|twist)\s+(?:will|may|might|could)\s+"
               r"(?:surprise|shock|stun|amaze)\s+you\b", re.I),
    re.compile(r"\bwhat\s+(?:happen(?:s|ed)|came|comes)\s+next\s+(?:will|is\s+(?:shocking|insane|unbelievable))", re.I),
    re.compile(r"\b(?:wait|stay|stick\s+around|hold\s+on|watch)\s+(?:for|till|until|to)\s+the\s+(?:end|last\s+(?:second|slide))\b",
               re.I),
    re.compile(r"\b(?:they|nobody|no\s+one)\s+(?:don[’']?t|doesn[’']?t|didn[’']?t)\s+want\s+you\s+to\s+"
               r"(?:know|see)\b", re.I),
    re.compile(r"\byou\s+need\s+to\s+see\s+this\b", re.I),
    re.compile(r"\b(?:this|one)\s+(?:weird|simple|crazy)\s+(?:trick|secret)\b", re.I),
    re.compile(r"\bnumber\s+\d+\s+will\b", re.I),
    re.compile(_START + r"(?i:guess\s+what)\b"),
    # withheld information: the payoff kept for the video or the comments ("Find out why in the video", "The answer
    # is in the comments"), or a sentence that stops on a cliffhanger word ("...and then they found THIS...")
    re.compile(r"\b(?:find\s+out|discover|see|learn)\s+(?:what|why|how|who|which|where|when)\b[^.!?\n]{0,80}?"
               r"\b(?:in\s+the\s+(?:video|reel|clip|comments|last\s+slide)|by\s+watching|at\s+the\s+end)\b", re.I),
    re.compile(r"\bthe\s+(?:answer|truth|reason)\s+(?:is|lies)\s+in\s+the\s+(?:video|reel|clip|comments|last\s+slide)\b",
               re.I),
    re.compile(r"\b(?:this|what|why|how|who|then|until|next)\s*(?:\.\.\.|…)(?=\s*$|\s*[" + _EMOJI + r"\n])", re.I),
    re.compile(r"\b(?:saw|found|discovered|uncovered|revealed)\s+THIS\b"),
]
# Share and follow asks: bait on every platform not in config.ENGAGEMENT_ASK_PLATFORMS (operator ruling 2026-12-05:
# Facebook, Instagram and TikTok; YouTube may carry one plain subscribe ask). "Share this with ...", "Send this to
# ...", "Pass it on to ...", "Forward this ...", "follow for ...", "Follow us", "subscribe", "hit follow",
# "turn on notifications". A fact ("pilgrims follow the river", "Follow the river north to the gate") is not one.
_SHARE_ASK = re.compile(_START + r"(?i:(?:share|send|pass|forward)\s+(?:this|it)\b(?:\s+on)?(?:\s+(?:with|to)\b)?)")
_FOLLOW_ASK = re.compile(
    r"(?:" + _START + r"|\b(?i:and|to)\s+)"
    r"(?i:(?:follow|subscribe)(?:\s+(?:us|me|for|along|now|today|to\s+(?:us|the\s+channel"
    r"|our)|the\s+(?:page|channel|account))\b|(?=\s*[.!" + _EMOJI + r"]|\s*$))"
    r"|hit\s+(?:the\s+)?(?:follow|subscribe)\b|turn\s+on\s+(?:post\s+)?notifications\b)")
YOUTUBE = "youtube"


def ask_allowed(platform: str | None) -> bool:
    """Whether a plain share / follow / subscribe ask may stand on `platform` (config.ENGAGEMENT_ASK_PLATFORMS). None:
    a text posted to more than one platform, or one not known yet: the strictest rule, allowed only when every platform
    allows it (config.ENGAGEMENT_ASK_KNOWN)."""
    from . import config
    if not platform:
        return bool(config.ENGAGEMENT_ASK_KNOWN) and config.ENGAGEMENT_ASK_KNOWN <= config.ENGAGEMENT_ASK_PLATFORMS
    return str(platform).lower() in config.ENGAGEMENT_ASK_PLATFORMS


# A sensational word shouted on its own ("This is INSANE"); acronyms (UNESCO, NASA) are not in it.
_SHOUTED_WORD = re.compile(r"\b(?:INSANE|INCREDIBLE|SHOCKING|UNBELIEVABLE|AMAZING|HUGE|MASSIVE|NEVER|MUST|WOW|OMG"
                           r"|SECRET|TRUTH|BANNED|EXPOSED|CRAZY|EPIC|STUNNING|MIND-BLOWING|WAIT)\b")
# Three or more all-caps words in a row ("THE MOST INCREDIBLE TOMB"); Roman numerals and one-letter words do not count
# towards the run, so "WORLD WAR II" or "A.D." are not shouting, and two acronyms side by side ("NASA JPL") are not.
_CAPS_WORD = r"(?!(?:[IVXLCDM]+)\b)[A-Z][A-Z’'-]*[A-Z]\b"
_CAPS_RUN = re.compile(r"\b" + _CAPS_WORD + r"(?:[\s,:]+" + _CAPS_WORD + r"){2,}")
_EXCLAIM = re.compile(r"!{2,}|[!?]{3,}|\?!+|!\?+")
_HASHTAG_ONLY = re.compile(r"^(?:\s*#\w+)+\s*$")


@dataclass(frozen=True)
class Bait:
    kind: str     # ASK, CLICKBAIT or SHOUTING
    phrase: str   # as written, whitespace collapsed
    start: int    # in the text as given
    end: int


def _read_spans(text: str) -> list[tuple[int, int]]:
    """The (start, end) of each line the check reads: not a credit line, not a hashtag-only line."""
    from .credits import is_attribution_line
    spans, pos = [], 0
    for line in text.split("\n"):
        if line.strip() and not is_attribution_line(line.strip()) and not _HASHTAG_ONLY.match(line):
            spans.append((pos, pos + len(line)))
        pos += len(line) + 1
    return spans


def bait_findings(text: str, shouting: bool = True, platform: str | None = None) -> list[Bait]:
    """Every bait phrase in `text`, in order (see the module docstring). `shouting`: False for display lines drawn in
    capitals by design. `platform`: the one platform the text is posted to; a share or follow ask is bait unless that
    platform allows it (ask_allowed)."""
    from .script_engine import _BAIT_PATTERNS
    text = text or ""
    found: list[Bait] = []
    for a, b in _read_spans(text):
        line = text[a:b]
        hits: list[tuple[str, re.Match]] = []
        asks = _BAIT_PATTERNS + _COMMENT_ASKS + ([] if ask_allowed(platform) else [_SHARE_ASK, _FOLLOW_ASK])
        hits += [(ASK, m) for p in asks for m in p.finditer(line)]
        hits += [(CLICKBAIT, m) for p in _CLICKBAIT for m in p.finditer(line)]
        if shouting:
            hits += [(SHOUTING, m) for p in (_CAPS_RUN, _SHOUTED_WORD, _EXCLAIM) for m in p.finditer(line)]
        for kind, m in hits:
            phrase = " ".join(m.group(0).split()).strip(" ,;:")
            if not phrase:
                continue
            start = a + m.start() + (len(m.group(0)) - len(m.group(0).lstrip()))
            if any(f.start <= start < f.end or start <= f.start < a + m.end() for f in found if f.kind == kind):
                continue   # overlapping matches of one kind are one finding
            found.append(Bait(kind, phrase, start, a + m.end()))
    return sorted(found, key=lambda f: f.start)


def bait_phrases(text: str, shouting: bool = True, platform: str | None = None) -> list[str]:
    """bait_findings as "'phrase' (kind)" strings."""
    return [f"'{f.phrase}' ({f.kind})" for f in bait_findings(text, shouting, platform)]


# A sentence ends after . ! ? or an ellipsis, any closing quote or bracket and any emoji that decorates it, or at a
# line's end; a credit or hashtag line is never part of one (it is a line of its own). The emoji is one on the
# sentence's own line: the space before it is never a line break (as str.splitlines reads one, which is how the credit
# checks read lines), or the sentence took the opening 📷 or 🎬 of a credit line below it, and removing the sentence
# posted that credit without it (production, 2026-12-18: approved, then refused at its slot for a missing credit).
_INLINE_SPACE = r"[^\S\n\r\x0b\x0c\x1c-\x1e\x85\u2028\u2029]"
_SENTENCE = re.compile(r"[^\n]*?(?:[.!?…]+[\"'”’)]*(?:" + _INLINE_SPACE + r"*[" + _EMOJI
                       + r"][︎️‍\U0001F3FB-\U0001F3FF]*)*(?=\s|$)|$)", re.M)


def _sentences(text: str) -> list[tuple[int, int]]:
    out = []
    for m in _SENTENCE.finditer(text):
        if m.end() > m.start() and text[m.start():m.end()].strip():
            whole = out and "\n" not in text[out[-1][1]:m.start() + 1] and sentence_ends.is_inside(text, out[-1][1])
            out.append((out.pop()[0] if whole else m.start(), m.end()))
    return out


_LEAD = re.compile(r"^[\s\"“'‘(" + _EMOJI + r"️]*(?:(?:and|then|so|now|just|please)\s+)*", re.I)


def _starts_sentence(text: str, s: tuple[int, int], f: Bait) -> bool:
    lead = _LEAD.match(text[s[0]:s[1]])
    return f.start <= s[0] + (lead.end() if lead else 0)


def strip_bait(text: str, shouting: bool = True, platform: str | None = None) -> tuple[str, list[Bait]]:
    """(`text` with its bait removed where that is safe, the bait still in it). Safe: an ask or clickbait sentence
    that starts with the bait is dropped whole ("Tell us in the comments!", "You won't believe what they found.");
    one whose ask is a lead-in to a question keeps the question ("Tell us in the comments: who built it?" -> "Who
    built it?"); excessive marks are collapsed ("!!!" -> "!"). Never emptied: when nothing else would remain, the
    text is returned as it was, with its bait, for the one-edit path. Shouting in capitals is never rewritten here
    (the right case of a word is the writer's call); it is returned as remaining. A removal changes the line the
    sentence is on and no other (_cut_line): the lines around it are returned byte for byte."""
    if not text:
        return text, []
    original = text
    out = text
    if shouting:
        spans = _read_spans(text)
        out = "".join(_EXCLAIM.sub(lambda m: "?" if "?" in m.group(0) else "!", text[a:b])
                      + text[b:(spans[i + 1][0] if i + 1 < len(spans) else len(text))]
                      for i, (a, b) in enumerate(spans))
        out = text[:spans[0][0]] + out if spans else text
    for _ in range(8):   # one sentence per pass: positions move after each cut
        findings = [f for f in bait_findings(out, shouting, platform) if f.kind in (ASK, CLICKBAIT)]
        cut = None
        for f in findings:
            sentence = next((s for s in _sentences(out) if s[0] <= f.start < s[1]), None)
            if sentence is None or not _starts_sentence(out, sentence, f):
                continue
            body = out[sentence[0]:sentence[1]]
            colon = body.find(":", f.end - sentence[0])
            rest = body[colon + 1:].strip() if colon >= 0 else ""
            if rest and "?" in rest and not bait_findings(rest, False, platform):
                cut = (sentence, rest[0].upper() + rest[1:])
            else:
                cut = (sentence, "")
            break
        if cut is None:
            break
        (a, b), keep = cut
        candidate = _cut_line(out, a, b, keep)
        if not _has_words(candidate):
            break
        out = candidate
    if out == original:
        return original, bait_findings(original, shouting, platform)
    return out, bait_findings(out, shouting, platform)


def _has_words(text: str) -> bool:
    lines = [ln for ln in text.split("\n") if ln.strip()]
    from .credits import is_attribution_line
    return any(re.search(r"[^\W\d_]{2,}", ln) and not is_attribution_line(ln.strip()) and not _HASHTAG_ONLY.match(ln)
               for ln in lines)


def _cut_line(text: str, a: int, b: int, keep: str) -> str:
    """`text` with the sentence at [a, b) replaced by `keep`. Only the sentence's own line changes; every other line
    (a credit line, a licence notice, the hashtags) is returned byte for byte. The cut ends at the line's end; the
    line is left with no doubled or outer spaces; a line left holding only an emoji or punctuation goes, and with it
    one blank line beside it that would then be doubled or at an end of the text."""
    lines = text.split("\n")
    i = text.count("\n", 0, a)
    at = a - (text.rfind("\n", 0, a) + 1)
    end = "\r" if lines[i].endswith("\r") else ""   # a CRLF line keeps its CR: the text's line endings stay as written
    line = re.sub(r"[ \t]{2,}", " ", lines[i][:at] + keep + lines[i][at + b - a:]).strip()
    if re.search(r"[\w#]", line):
        lines[i] = line + end
    else:
        del lines[i]   # lines[i] is now the line that was below it
        if i < len(lines) and not lines[i].strip() and (i == 0 or not lines[i - 1].strip()):
            del lines[i]
        elif i == len(lines) and i and not lines[i - 1].strip():
            del lines[i - 1]
    return "\n".join(lines)


def removed_sentences(text: str, platform: str | None = None) -> list[dict[str, str]]:
    """[{"text": a sentence strip_bait removes from `text`, "why": what it was}] (review REL-BAIT S1: the card says
    what was removed before posting)."""
    out_text = strip_bait(text or "", platform=platform)[0]
    if out_text == (text or ""):
        return []
    gone = []
    for a, b in _sentences(text):
        sentence = text[a:b].strip()
        if not sentence or sentence in out_text:
            continue
        found = bait_findings(sentence, platform=platform)
        share = not ask_allowed(platform) and (_SHARE_ASK.search(sentence) or _FOLLOW_ASK.search(sentence))
        why = ("share/follow ask, operator ruling 2026-12-05" if share
               else "ask to comment, tag, vote or react" if any(f.kind == ASK for f in found)
               else "clickbait" if any(f.kind == CLICKBAIT for f in found) else "engagement bait")
        gone.append({"text": sentence, "why": why})
    return gone
