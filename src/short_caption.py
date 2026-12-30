"""
src/short_caption.py
====================
A post's caption at the length the platforms recommend, with one credit line (rc91, owner's decision 2026-12-24).

Credits were 63 % of all caption text. The licences ask for a credit "in any reasonable manner", and 4.0 names a linked
page, so the caption now carries ONE line, the same on every platform, and the complete credits stand on a public page
of the episode (src/credits_page.py) whose address ends the line. A credit never rests on a comment. A link alone is
untested in court for the 2.0, 2.5 and 3.0 licences, so the line also names the photographers and the licences; every
photographer with a photo on one of those is always named.

  Credit   the line, from the credits the post must carry (credits.required_credits): the names, the licences, that the
           photos were cropped, a music credit its licence asks for, and the page's address
  fit      a reviewed caption cut to fit: whole sentences of it only, in their order

Facebook's own quality checklist asks for a caption of 10 to 400 characters (the owner's phone, 2026-12-24): a hard
limit there, the credit line and hashtags included. Instagram and the Short take the same words: 400 is the aim, 480 the
limit. What gives way, in order (lander, 2026-12-24): the names whose photos are all on 4.0 ("and N more": the page
names them; one name stays while it can), the third and second hashtag, the second sentence, that last name, and only
then the sentence. Nothing is ever cut in the middle; when whole sentences and the names the licences need do not fit,
they win over the limit and the review card says so.

Each platform's text (`reel_texts`, `carousel_texts`) is the hook line, then the sentences with the question last, then
the hashtags and the credit line, one blank line between the three. Facebook has one hashtag fewer than Instagram, so
that no two platforms receive the same text. Where the kept words do not name the subject (Subject), its name opens the
hook line: "Gol Gumbaz: ...".

Topic-agnostic: the rules read the caption's structure, the licence records and the topic's own record.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import sentence_ends
from .platform_copy import _EMOJI, _HASHTAG_ONLY, without_lone_emoji

FACEBOOK_MAX, FACEBOOK_MIN = 400, 10     # Facebook's quality checklist, counted as `count` does
CAPTION_AIM, CAPTION_MAX = 400, 480      # Instagram, the Short, TikTok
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
    music: list[str] = field(default_factory=list)                 # each track's creator; the page has the titles
    music_licences: list[str] = field(default_factory=list)
    problem: str = ""
    our_edit: str = ""             # what we offer under the share-alike licence, when such a picture is used

    def __bool__(self) -> bool:
        return bool(self.people or self.unnamed or self.music)

    @property
    def optional(self) -> int:
        return sum(1 for _, needed in self.people if not needed)

    def line(self, extra: int | None = None, address: str = "") -> str:
        """The line: the names that must stand in it, then `extra` of the others (None: all of them), the shortest of
        them, so that as many as fit are named; each group in the order of the photos."""
        if not self:
            return ""
        may_go = sorted((name for name, needed in self.people if not needed), key=count)
        chosen = may_go if extra is None else may_go[:extra]
        said = [name for name, needed in self.people if needed]
        said += [name for name, needed in self.people if not needed and name in chosen]
        left = self.unnamed + len(self.people) - len(said)
        parts = []
        if self.people or self.unnamed:
            who = ("; " if any("," in name for name in said) else ", ").join(said)
            what = "photographer" if self.people else "photo"   # records that name no one: photos are what was counted
            more = (f" and {left} more" if who else f"{left} {what}{'s' if left != 1 else ''}") if left else ""
            licences = " / ".join(self.licences)
            if self.licences[:2] == ["CC BY", "CC BY-SA"]:
                licences = " / ".join(["CC BY / BY-SA", *self.licences[2:]])
            parts.append(f"📷 {who}{more} ({licences}, cropped{self.our_edit})")
        if self.music:
            parts.append(f"🎵 {', '.join(self.music)} ({' / '.join(self.music_licences)}, edited)")
        return ". ".join(parts + ([f"Credits: {address}"] if address else []))

    def is_line(self, line: str, address: str) -> bool:
        """Whether `line` is this credit whole, with the page's address: exactly one of the forms `line` writes, never a
        near miss. Without the address none is one."""
        return bool(self and address) and not self.problem and any(
            line.strip() == self.line(extra, address) for extra in range(self.optional + 1))


# The licence of our own edit, which the 2.0 and 3.0 share-alike licences want named with every copy (rc92). The page
# has the whole sentence (credits_page.SHARE_ALIKE_WORDS). "Picture" leaves the sound out in the fewest characters.
OUR_EDIT = "; picture edit BY-SA 4.0"


def credit_of(required: list[dict[str, Any]], our_edit: str = OUR_EDIT) -> Credit:
    """The line's facts from the credits a post must carry (credits.required_credits' items). A public-domain or CC0
    photo is among them only where its source asks for a credit, and is then named; the others stand on the page.
    `our_edit`: the words for our own edit when a share-alike picture is among them ("" for a card approved before the
    line had them)."""
    from .credits import incomplete_credit, named_author, sanitise_credit_text
    out = Credit()
    people: dict[str, tuple[str, bool]] = {}
    licences: set[str] = set()
    for item in required:
        record = item.get("record") or {}
        if item["kind"] == "share_alike":
            out.our_edit = our_edit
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
            if creator not in out.music:
                out.music.append(creator)
            family = licence_family(attribution_licence(record))
            if family not in out.music_licences:
                out.music_licences.append(family)
            continue
        licence = sanitise_credit_text(record.get("license"))
        licences.add(licence_family(licence))
        # a film clip's makers are always named (rc92: ZDF asks it of its CC BY 4.0 clips too)
        name, needed = named_author(record), names_needed(licence) or bool(record.get("changes"))
        if name:
            key = name.casefold()
            people[key] = (people.get(key, (name, False))[0], needed or people.get(key, (name, False))[1])
        elif needed:
            out.problem = out.problem or (f"the record of a photo on {licence} names no author, and the short line "
                                          "must name everyone whose photo is on a licence older than 4.0"
                                          if not record.get("changes") else
                                          f"the record of a film clip on {licence} names no maker")
        else:
            out.unnamed += 1
    out.people = list(people.values())
    out.licences = sorted(licences, key=lambda n: (not n.startswith("CC BY"), n))
    return out


@dataclass
class OnPage:
    """Where a short caption's credits stand, for the check that every post passes (credits.credit_reach_problems):
    the page as it was just read (credits_page.live), and the line, which names it on every platform."""

    page: Any                      # credits_page.Page
    credit: Credit
    address: str                   # https, as the page is served

    def carries(self, item: dict[str, Any], text: str) -> bool:
        """Whether `text` credits `item`: its credit line is whole, and the page it names holds the credit whole."""
        return self.has_line(text) and self.page.carries(item)

    def has_line(self, text: str) -> bool:
        from .credits_page import printed
        return any(self.credit.is_line(line, printed(self.address)) for line in (text or "").splitlines())


# ---------------------------------------------------------------- the subject's name
LEAD_MAX = 28                      # longer, the part of the title after its last "of" is the name


@dataclass
class Subject:
    """The episode's subject, for one check: the caption says it in its words, not only in a hashtag. The words come
    from the topic's own record (topic_subject)."""

    name: str = ""                 # as the title writes it, short: "Gol Gumbaz", "Nazca Lines"
    names: tuple[str, ...] = ()    # a word of the title that is no ordinary one: any of them names the subject
    terms: tuple[str, ...] = ()    # else the name's last word and another of it ("Roman ... concrete")

    def lead(self, text: str) -> str:
        """The name to open with, "" when `text` says it."""
        from .topic_subject import mentioned
        said = mentioned(text, self.terms)
        if not self.name or mentioned(text, self.names) or (
                self.terms and self.terms[-1] in said and len(said) >= min(2, len(self.terms))):
            return ""
        return self.name


def subject_of(topic: dict[str, Any] | None) -> Subject:
    from .photo_queries import common_words
    from .topic_subject import _content, subject_query, words
    title = re.sub(r"\s*\([^)]*\)", "", subject_query(topic or {})).split(" & ")[0].strip()
    title = re.sub(r"^The\s+(?:\S*\d\S*\s+)?", "", title)   # "The 1,500-Mile Odessa Catacombs"
    name = title.rsplit(" of ", 1)[-1] if len(title) > LEAD_MAX else title
    place = str(((topic or {}).get("location") or {}).get("name") or "").strip()
    if len(name) > LEAD_MAX and place and re.search(rf"\b{re.escape(place)}\b", name):
        name = place                                                                    # "Wieliczka"
    name = re.sub(r"^the\s+", "", name, flags=re.IGNORECASE)                            # "... of the Amber Room"
    if not name:
        return Subject()
    name = name[:1].upper() + name[1:]
    common = common_words()
    names = [w for w in _content(subject_query(topic or {})) if w not in common]
    return Subject(name, tuple(names), tuple(_content(name) or words(name)))


# ---------------------------------------------------------------- the body
# "300 B.C. The rest": sentence_ends reads an end there, a caption as before it never does (two sentences kept or
# dropped as one are still whole; a cut inside one is not)
_DOTTED = re.compile(r"(?:^|[\s(])(?:[A-Za-z]\.)+[A-Za-z]\.$")
_STOP = re.compile(r"[.!?…]+[\"'”’)\]]*(?:\s*" + _EMOJI.pattern + r")*(?=\s+[\"“'‘(\[]?[^\W_a-z])")


def sentences(text: str) -> list[str]:
    """The text's sentences, each with its closing marks and emoji. Never split after an abbreviation or an initial,
    nor before a small letter: two sentences read as one stay whole, one sentence is never read as two."""
    text, out, start = " ".join((text or "").split()), [], 0
    for stop in _STOP.finditer(text):
        if sentence_ends.is_inside(text, stop.end()) or (
                stop.group(0).startswith(".") and _DOTTED.search(text[start:stop.start() + 1])):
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

    def alone(self, n: int) -> bool:
        """Whether sentence `n` alone may stand for the rest: it neither leans on the one before it nor limits it, the
        next one does not limit it, and the hook's own limit is not among those left out."""
        from .script_engine import _BACK_REFERENCE
        said = self.middle[n]
        return self.may_keep(0) and not _BACK_REFERENCE.match(said) and not _LIMITS.search(said) and (
            n + 1 >= len(self.middle) or not _LIMITS.search(self.middle[n + 1]))

    def choices(self) -> tuple[list[tuple[int, ...]], list[tuple[int, ...]]]:
        """(the sentences to keep, best first: the first two, the first, another one alone; keeping none)."""
        n = len(self.middle)
        first = [tuple(range(k)) for k in range(min(SENTENCES, n), 0, -1) if self.may_keep(k)]
        first += [(k,) for k in range(1, n) if self.alone(k)]
        none = [()] if self.may_keep(0) else []
        if not first and not none:   # every shorter form would leave out what limits it
            first = [tuple(range(next(k for k in range(SENTENCES, n + 1) if self.may_keep(k))))]
        return first, none


def body_of(caption: str) -> Body:
    """A caption's first line, the sentences after it, and its closing question; hashtags, credits and the AI
    disclosure are not body. What follows the question is left out (a share line of an old caption)."""
    from .credits import is_attribution_line
    from .publisher import ILLUSTRATION_DISCLOSURE
    lines = [ln.strip() for ln in without_lone_emoji(caption or "").splitlines()]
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
    line: str                      # the credit line
    lead: str = ""                 # the subject's name, where the kept words do not say it (Subject)
    subject: Subject | None = None

    @property
    def opening(self) -> str:
        return f"{self.lead}: {self.hook}" if self.lead else self.hook

    def text(self, *said: str, fewer: int = 0) -> str:
        """The three blocks. `fewer`: how many of the hashtags to leave out."""
        tags = self.hashtags.split()
        blocks = ("\n".join(s for s in said if s), " ".join(tags[:max(0, len(tags) - fewer)]), self.disclosure,
                  self.line)
        return "\n\n".join(b for b in blocks if b)


def reel_texts(title: str, tiktok: bool = False) -> Callable[[Form], dict[str, str]]:
    label = " ".join(_EMOJI.sub("", title or "").split()).strip().rstrip(":")

    def make(form: Form) -> dict[str, str]:
        rest = " ".join(s for s in (form.middle, form.question) if s)
        out = {"reel.caption": form.text(form.opening, rest),
               "reel.facebook_caption": form.text(form.opening, rest, fewer=1)}
        # the Short opens on the title; where that passes the limit, on the hook with the question after it, else on
        # the question
        led = f"{label}: {form.hook}" if label and not form.hook.casefold().startswith(label.casefold()) else form.hook
        if form.lead and form.subject and form.subject.lead(led):   # the title does not name the subject either
            led = f"{form.lead}. {led}"
        shorts = [form.text(led, rest), form.text(form.opening, form.question, form.middle),
                  form.text(form.question, form.opening, form.middle)]
        shorts = [t for t in shorts if " ".join(t.split()) != " ".join(out["reel.caption"].split())] or shorts[:1]
        out["short.description"] = next((t for t in shorts if count(t) <= CAPTION_MAX), min(shorts, key=count))
        if tiktok:
            asked = [form.text(form.question, form.opening, form.middle, fewer=n) for n in range(HASHTAGS)]
            out["tiktok.caption"] = next((t for t in asked if t not in out.values()), asked[0])
        return out
    return make


def carousel_texts(form: Form) -> dict[str, str]:
    from .publisher import _cleaned
    from .script_engine import facebook_photo_caption, neutral_cues
    said = (form.opening, " ".join(s for s in (form.middle, form.question) if s))
    return {"carousel.instagram": _cleaned(form.text(*said), neutral_cues),
            "carousel.facebook": _cleaned(form.text(*said, fewer=1), facebook_photo_caption)}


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
    return FACEBOOK_MAX if "facebook" in label else CAPTION_MAX


def fit(caption: str, hashtags: list[str], credit: Credit, address: str,
        make: Callable[[Form], dict[str, str]], disclosure: str = "", subject: Subject | None = None) -> Fitted:
    """The longest of the reviewed caption's own forms that keeps every limit, in the order things give way (module
    docstring). `make` writes each platform's text (reel_texts, carousel_texts). When none keeps the limits, the
    shortest whole form, its `over` naming each text that is too long."""
    body, subject = body_of(caption), subject or Subject()

    def form(extra: int, kept: tuple[int, ...], tags: int) -> Fitted:
        middle = " ".join(body.middle[k] for k in kept)
        texts = make(Form(body.hook, middle, body.question, " ".join(hashtags[:tags]), disclosure,
                          credit.line(extra, address), subject.lead(" ".join([body.hook, middle, body.question])),
                          subject))
        return Fitted(texts, hashtags[:tags], extra, [k for k, t in texts.items() if count(t) > limit_of(k)])

    # Facebook has one hashtag fewer, so Instagram keeps two while there are two
    tag_counts = list(range(min(HASHTAGS, len(hashtags)), 1, -1)) or [len(hashtags)]
    said, none = body.choices()
    one_name = int(bool(credit.optional) and credit.optional == len(credit.people))   # no name has to be there
    named, fewest = range(credit.optional, one_name - 1, -1), range(credit.optional, -1, -1)
    for kept_forms, extras in ((said, named), ([k for k in said if len(k) == 1], fewest), (none, fewest)):
        for kept in kept_forms:
            for tags in tag_counts:
                for extra in extras:
                    found = form(extra, kept, tags)
                    if not found.over:
                        return found
    return form(0, (none or said[-1:])[0], tag_counts[-1])
