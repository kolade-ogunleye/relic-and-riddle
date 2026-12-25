"""
src/short_caption.py
====================
A post's caption at the length the platforms recommend, with one credit line (rc91, owner's decision 2026-12-24).

Credits were 63 % of all caption text. The licences ask for a credit "in any reasonable manner", and 4.0 names a linked
page, so the caption now carries ONE line, and the complete credits stand on a public page of the episode
(src/credits_page.py). A link alone is untested in court for the 2.0, 2.5 and 3.0 licences, so the line also names the
photographers and the licences; every photographer with a photo on one of those is always named.

  Credit   the line, from the credits the post must carry (credits.required_credits): the names, the licences, that the
           photos were cropped, a music credit its licence asks for, and the page's address where a platform shows it
  fit      a reviewed caption cut to fit: whole sentences of it only, in their order, never a word of our own

Facebook's own quality checklist asks for a caption of 10 to 400 characters (the owner's phone, 2026-12-24): a hard
limit there, the credit line and hashtags included. Instagram and the Short take the same words with the address added:
400 is the aim, 480 the limit. What gives way, in order: hashtags (3, 2, 1), the body down to one sentence, then the
names whose photos are all on 4.0 ("and N more": the page names them), then the sentence (hook and question alone).
Nothing is ever cut in the middle; when whole sentences and the names the licences need do not fit, they win over the
limit and the review card says so.

A caption that does not name every photographer who needs a credit carries the page's address itself, on Facebook too
(lander, 2026-12-24): a credit never rests on a first comment, which can fail or be hidden.

Each platform's text (`reel_texts`, `carousel_texts`) is the hook line, then the sentences, then the hashtags and the
credit line, one blank line between the three. Instagram and Facebook read the same way, the question last (lander,
2026-12-24; platform_copy's Facebook order is the full captions' only), and no text has the title as a line of its own.
No two are the same text all the same: Facebook's credit line has no address, and where the two lines are the same it
has one hashtag fewer.

Topic-agnostic: the rules read the caption's structure and the licence records, never the subject's words.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .platform_copy import _EMOJI, _HASHTAG_ONLY

FACEBOOK_MAX, FACEBOOK_MIN = 400, 10     # Facebook's quality checklist, counted as `count` does
ADDRESS_AIM, ADDRESS_MAX = 400, 480      # Instagram, the Short, TikTok: the same words and the page's address
HASHTAGS = 3
SENTENCES = 2

_CC = re.compile(r"^cc[ -]by(-sa)?(?=[\s-]|$)", re.IGNORECASE)
_VERSION = re.compile(r"\b(\d+(?:\.\d+)?)\b")


def count(text: str) -> int:
    """A text's length as the strictest reader counts it: the larger of its code points and its UTF-16 units."""
    text = text or ""
    return max(len(text), len(text.encode("utf-16-le", "surrogatepass")) // 2)


# ---------------------------------------------------------------- the credit line
def names_needed(licence: str) -> bool:
    """Whether a photo's photographer must stand in the line itself: every licence but a Creative Commons one of
    version 4.0 or later, whose text names a linked page as a reasonable manner. An unstated version counts as old."""
    version = _VERSION.search(licence or "")
    return not (_CC.match((licence or "").strip()) and version and float(version.group(1)) >= 4)


def licence_family(licence: str) -> str:
    """A licence as the line names it: "CC BY", "CC BY-SA" (the page gives each photo's version), else its own name."""
    found = _CC.match((licence or "").strip())
    return ("CC BY-SA" if found.group(1) else "CC BY") if found else (licence or "").strip()


@dataclass
class Credit:
    """What a post's credit line says. `problem`: why no line can be written (the full credits are posted then)."""

    people: list[tuple[str, bool]] = field(default_factory=list)   # (name, must stand in the line), in photo order
    unnamed: int = 0                                               # photos on 4.0 whose record names no one
    licences: list[str] = field(default_factory=list)
    music: list[str] = field(default_factory=list)
    problem: str = ""

    def __bool__(self) -> bool:
        return bool(self.people or self.unnamed or self.music)

    @property
    def optional(self) -> int:
        return sum(1 for _, needed in self.people if not needed)

    def line(self, extra: int | None = None, address: str = "") -> str:
        """The line, with `extra` of the names that may stand on the page alone (None: all of them): the shortest of
        them, so that as many as fit are named; every name in the order of the photos."""
        if not self:
            return ""
        may_go = sorted((name for name, needed in self.people if not needed), key=count)
        chosen = may_go if extra is None else may_go[:extra]
        said = [name for name, needed in self.people if needed or name in chosen]
        left = self.unnamed + len(self.people) - len(said)
        parts = []
        if self.people or self.unnamed:
            who = ("; " if any("," in name for name in said) else ", ").join(said)
            what = "photographer" if self.people else "photo"   # records that name no one: photos are what was counted
            more = (f" and {left} more" if who else f"{left} {what}{'s' if left != 1 else ''}") if left else ""
            licences = " / ".join(self.licences)
            if self.licences[:2] == ["CC BY", "CC BY-SA"]:
                licences = " / ".join(["CC BY / BY-SA", *self.licences[2:]])
            parts.append(f"📷 {who}{more} ({licences}, cropped)")
        parts += [f"🎵 {said_music}" for said_music in self.music]
        return ". ".join(parts + ([f"Full credits: {address}"] if address else []))

    def names_all(self, extra: int | None = None) -> bool:
        """Whether that line names every photographer who needs a credit."""
        return not self.unnamed and (extra is None or extra >= self.optional)

    def facebook_line(self, extra: int | None, address: str) -> str:
        """Facebook's line: without the address, which its first comment has, only while it names everyone."""
        return self.line(extra, "" if self.names_all(extra) else address)

    def is_line(self, line: str, address: str = "") -> bool:
        """Whether `line` is this credit whole: exactly one of the forms `line` writes, never a near miss. Without an
        address only the form that names everyone is one."""
        return bool(self) and not self.problem and any(
            line.strip() == self.line(extra, address) for extra in range(self.optional + 1)
            if address or self.names_all(extra))


def credit_of(required: list[dict[str, Any]]) -> Credit:
    """The line's facts from the credits a post must carry (credits.required_credits' items). Public-domain and CC0
    photos are credited on the page, not here."""
    from .credits import _PUBLIC_DOMAIN, credit_title, incomplete_credit, named_author, sanitise_credit_text
    out = Credit()
    people: dict[str, tuple[str, bool]] = {}
    licences: set[str] = set()
    for item in required:
        record = item.get("record") or {}
        if item["kind"] not in ("image", "music"):
            continue
        lacking = incomplete_credit(item)
        if lacking:
            out.problem = out.problem or f"a credit lacks {lacking}"
        if item["kind"] == "music":
            from .music import attribution_licence
            creator = sanitise_credit_text(record.get("creator"))
            if not creator:
                out.problem = out.problem or "a music track's record names no creator"
            out.music.append(f"“{credit_title(record)}” by {creator} ({attribution_licence(record)}, edited)")
            continue
        licence = sanitise_credit_text(record.get("license"))
        if _PUBLIC_DOMAIN.match(licence):
            continue
        licences.add(licence_family(licence))
        name, needed = named_author(record), names_needed(licence)
        if name:
            key = name.casefold()
            people[key] = (people.get(key, (name, False))[0], needed or people.get(key, (name, False))[1])
        elif needed:
            out.problem = out.problem or (f"the record of a photo on {licence} names no author, and the short line "
                                          "must name everyone whose photo is on a licence older than 4.0")
        else:
            out.unnamed += 1
    out.people = list(people.values())
    out.licences = sorted(licences, key=lambda n: (not n.startswith("CC BY"), n))
    return out


@dataclass
class OnPage:
    """Where a short caption's credits stand, for the check that every post passes (credits.credit_reach_problems):
    the page as it was just read (credits_page.live), the line, and Facebook's text with its first comment, which may
    hold the address only where the line names every photographer who needs a credit."""

    page: Any                      # credits_page.Page
    credit: Credit
    address: str                   # https, as the page is served
    facebook: dict[str, str] = field(default_factory=dict)   # {Facebook's text: its first comment}

    def carries(self, item: dict[str, Any], text: str) -> bool:
        """Whether `text` credits `item`: its credit line is whole, and the page it names holds the credit whole."""
        return self.has_line(text) and self.page.carries(item)

    def has_line(self, text: str) -> bool:
        if not self.credit:        # nothing for a line to say: public-domain photos alone, credited on the page
            return not self.credit.problem
        from .credits_page import printed
        lines = (text or "").splitlines()
        if any(self.credit.is_line(line, printed(self.address)) for line in lines):
            return True
        return self.address in self.facebook.get(text, "").split() and any(self.credit.is_line(ln) for ln in lines)


# ---------------------------------------------------------------- the body
_ABBREVIATION = re.compile(r"(?:^|[\s(])(?:[A-Za-z]|St|Mt|Ft|Pt|Dr|Mr|Mrs|Ms|Rev|Prof|Sr|Jr|No|Nos|vs|ca|cf|approx|est|"
                           r"Inc|Ltd|Co|Fig|Gen|Col|Capt|Lt|Sgt|ft|in|mi|sq|lb|lbs|oz|dept|ed|vol|pp|(?:[A-Za-z]\.)+"
                           r"[A-Za-z])\.$")
_STOP = re.compile(r"[.!?…]+[\"'”’)\]]*(?:\s*" + _EMOJI.pattern + r")*(?=\s+[\"“'‘(\[]?[^\W_a-z])")


def sentences(text: str) -> list[str]:
    """The text's sentences, each with its closing marks and emoji. Never split after an abbreviation or an initial,
    nor before a small letter: two sentences read as one stay whole, one sentence is never read as two."""
    text, out, start = " ".join((text or "").split()), [], 0
    for stop in _STOP.finditer(text):
        if stop.group(0).startswith(".") and _ABBREVIATION.search(text[start:stop.start() + 1]):
            continue
        out.append(text[start:stop.end()].strip())
        start = stop.end()
    return [s for s in [*out, text[start:].strip()] if s]


# A sentence that takes back or limits what stands before it: the caption never ends just before one it leaves out.
_LIMITS = re.compile(
    r"^\W*(?:but|however|yet|still|though|although|even so|nevertheless|nonetheless|that said|in reality|actually|"
    r"instead|or|critics|skeptics|sceptics|some|others|not (?:all|every(?:one)?))\b|"
    r"\b(?:disput|debat|contested|uncertain|unproven|unconfirmed|disprov|exaggerat)|\bno (?:\w+ )?evidence\b|"
    r"\b(?:is|was|were|are) (?:only |probably |likely )?an? (?:legend|myth)|"
    r"\b(?:this|that|these|those) (?:figure|date|number|estimate|claim|theor|idea|stor|account|reading)", re.IGNORECASE)
# A question that needs the sentences before it. "These" is not one: it can name what the hook shows.
_POINTS_BACK = re.compile(r"\b(?:both|the two|the other|the former|the latter)\b", re.IGNORECASE)


@dataclass
class Body:
    hook: str
    middle: list[str]
    question: str

    def may_keep(self, kept: int) -> bool:
        """Whether the first `kept` sentences stand on their own without the rest: what limits them is not among
        those left out, and the question does not point back at one."""
        if kept >= len(self.middle):
            return True
        return not _LIMITS.search(self.middle[kept]) and not (self.question and _POINTS_BACK.search(self.question))


def body_of(caption: str) -> Body:
    """A caption's first line, the sentences after it, and its closing question; hashtags, credits and the AI
    disclosure are not body. What follows the question is left out (a share line of an old caption)."""
    from .credits import is_attribution_line
    from .publisher import ILLUSTRATION_DISCLOSURE
    lines = [ln.strip() for ln in (caption or "").splitlines()]
    lines = [ln for ln in lines if ln and not _HASHTAG_ONLY.match(ln) and not is_attribution_line(ln)
             and ln != ILLUSTRATION_DISCLOSURE]
    if not lines:
        return Body("", [], "")
    first = sentences(lines[0])
    rest = [s for ln in lines[1:] for s in sentences(ln)]
    if not rest or len(lines[0]) > 125:      # one paragraph, or a first line longer than is shown before "more"
        hook, rest = first[0], first[1:] + rest
    else:
        hook = lines[0]
    asked = [n for n, s in enumerate(rest) if "?" in _EMOJI.sub("", s)[-4:]]
    if not asked:
        return Body(hook, rest, "")
    return Body(hook, rest[:asked[-1]], rest[asked[-1]])


# ---------------------------------------------------------------- each platform's text
@dataclass
class Form:
    """One way to write the caption: what is kept of it."""

    hook: str
    middle: str
    question: str
    hashtags: str
    disclosure: str
    line: str                      # the credit line with the page's address
    facebook_line: str             # ... and Facebook's (Credit.facebook_line)

    def text(self, *said: str, facebook: bool = False, fewer: int = 0) -> str:
        """The three blocks. `fewer`: how many of the hashtags to leave out."""
        tags = self.hashtags.split()
        blocks = ("\n".join(s for s in said if s), " ".join(tags[:max(0, len(tags) - fewer)]), self.disclosure,
                  self.facebook_line if facebook else self.line)
        return "\n\n".join(b for b in blocks if b)


def _facebook(form: Form) -> str:
    """Instagram's order with Facebook's credit line; where that is Instagram's line too, a hashtag fewer, so that the
    two texts differ."""
    return form.text(form.hook, " ".join(s for s in (form.middle, form.question) if s), facebook=True,
                     fewer=int(form.line == form.facebook_line))


def reel_texts(title: str, tiktok: bool = False) -> Callable[[Form], dict[str, str]]:
    label = " ".join(_EMOJI.sub("", title or "").split()).strip().rstrip(":")

    def make(form: Form) -> dict[str, str]:
        rest = " ".join(s for s in (form.middle, form.question) if s)
        led = (f"{label}: {form.hook}" if label and not form.hook.casefold().startswith(label.casefold())
               else form.hook)
        out = {"reel.caption": form.text(form.hook, rest), "reel.facebook_caption": _facebook(form)}
        # the Short opens on the title; where that passes the limit, on the hook with the question after it, else on
        # the question
        shorts = [form.text(led, rest), form.text(form.hook, form.question, form.middle),
                  form.text(form.question, form.hook, form.middle)]
        shorts = [t for t in shorts if " ".join(t.split()) != " ".join(out["reel.caption"].split())] or shorts[:1]
        out["short.description"] = next((t for t in shorts if count(t) <= ADDRESS_MAX), min(shorts, key=count))
        if tiktok:
            asked = [form.text(form.question, form.hook, form.middle, fewer=n) for n in range(HASHTAGS)]
            out["tiktok.caption"] = next((t for t in asked if t not in out.values()), asked[0])
        return out
    return make


def carousel_texts(form: Form) -> dict[str, str]:
    from .publisher import _cleaned
    from .script_engine import facebook_photo_caption, neutral_cues
    text = form.text(form.hook, " ".join(s for s in (form.middle, form.question) if s))
    return {"carousel.instagram": _cleaned(text, neutral_cues),
            "carousel.facebook": _cleaned(_facebook(form), facebook_photo_caption)}


# ---------------------------------------------------------------- the fit
@dataclass
class Fitted:
    texts: dict[str, str]          # {label: the exact text}
    hashtags: list[str]
    extra: int                     # how many of the names that may stand on the page alone the line has
    over: list[str]                # the labels whose text passes its limit

    def lengths(self) -> dict[str, int]:
        return {label: count(text) for label, text in self.texts.items()}


def limit_of(label: str) -> int:
    return FACEBOOK_MAX if "facebook" in label else ADDRESS_MAX


def fit(caption: str, hashtags: list[str], credit: Credit, address: str,
        make: Callable[[Form], dict[str, str]], disclosure: str = "") -> Fitted:
    """The longest of the reviewed caption's own forms that keeps every limit, in the order things give way (module
    docstring). `make` writes each platform's text (reel_texts, carousel_texts). When none keeps the
    limits, the shortest whole form, its `over` naming each text that is too long."""
    body = body_of(caption)
    n = len(body.middle)

    def form(extra: int, kept: int, tags: int) -> Fitted:
        texts = make(Form(body.hook, " ".join(body.middle[:kept]), body.question, " ".join(hashtags[:tags]), disclosure,
                          credit.line(extra, address), credit.facebook_line(extra, address)))
        return Fitted(texts, hashtags[:tags], extra, [k for k, t in texts.items() if count(t) > limit_of(k)])

    def tags_for(extra: int) -> list[int]:
        """The hashtag counts to try: Facebook keeps one where it has a hashtag fewer (_facebook)."""
        same = credit.line(extra, address) == credit.facebook_line(extra, address)
        return tag_counts[:-1] if same and len(tag_counts) > 1 else tag_counts

    tag_counts = list(range(min(HASHTAGS, len(hashtags)), 0, -1)) or [0]
    whole = [k for k in range(min(SENTENCES, n), -1, -1) if body.may_keep(k)]
    usual = [k for k in whole if k or not n]                       # one sentence at least, while there is one
    longer = [] if whole else [next(k for k in range(SENTENCES, n + 1) if body.may_keep(k))]
    extras = range(credit.optional, -1, -1)
    for kept_forms in (usual or longer, [k for k in whole if k not in usual]):
        for extra in extras:
            for kept in kept_forms:
                fits = [f for f in (form(extra, kept, t) for t in tags_for(extra)) if not f.over]
                if fits:   # fewer hashtags only when that brings the texts with the address to their aim
                    aimed = (f for f in fits if all(c <= ADDRESS_AIM for c in f.lengths().values()))
                    return next(aimed, fits[0])
    least = [form(extra, min(whole or longer), tags_for(extra)[-1]) for extra in extras]
    return min(least, key=lambda f: max(n - limit_of(label) for label, n in f.lengths().items()))
