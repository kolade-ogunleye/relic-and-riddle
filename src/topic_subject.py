"""
src/topic_subject.py
====================
What a topic is about, as words, and whether research and scripts stay on it (batch 2026-12-09, lane L2).

Dev run #62 (Roman dodecahedra) researched the place instead of the subject: the topic's location was the museum
that holds one, so the fact sheet held twelve facts about the museum and the script was titled after its award. Run
#43 (the First Emperor's tomb) cited "Tumulus" and "Jiajing Emperor". The subject is named by the topic's title and
the titles of the topic's own sources; the location is where the subject is, never what it is.

- subject_terms: the subject's own words. A word of the location that the title does not say (the museum, the town,
  the mound) is never one: it names the place, not the subject.
- sheet_relevance / off_subject: a fact sheet tested against the subject before anything is written from it. A
  source is about the subject when its title or its quotes on the sheet say a subject word; a source whose title
  names more of the place's own words than subject words (the place's article) is the place's. A fact stands when a
  source of it is about the subject or its own statement names the subject; other facts are dropped. A sheet that
  drops any, is left with too few facts, or names its subject in fewer than MIN_NAMING_FACTS facts is off its subject.
- script_subject_note: the review card's warning when a script's title names no subject word, or its narration names
  the place's own words more often than the subject's.
Topic-agnostic: every word comes from the topic record and the sheet, none is named here.
"""

import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import unquote, urlparse

# Words that name no subject: function words, a hook's framing, and the reference works' own names in a source title.
_STOP = {
    "the", "and", "with", "from", "that", "this", "into", "over", "were", "what", "when", "which", "their", "its",
    "for", "how", "why", "who", "whom", "whose", "can", "cannot", "could", "would", "nobody", "anyone", "everyone",
    "explain", "explained", "explains", "not", "was", "has", "had", "have", "are", "but", "one", "all", "our", "you",
    "your", "his", "her", "they", "them", "than", "then", "there", "here", "about", "after", "before", "under",
    "beneath", "inside", "behind", "beyond", "between", "still", "ever", "never", "real", "true", "truth", "story",
    "tale", "mystery", "mysteries", "mysterious", "secret", "secrets", "hidden", "lost", "unsolved", "enigma",
    "enigmatic", "riddle", "puzzle", "paradox", "strange", "legendary", "legend", "miracle", "marvel", "wonder",
    "ancient", "unknown", "forgotten", "great", "world", "worlds", "powered", "made", "built", "wikipedia", "unesco",
    "heritage", "centre", "center", "list", "site", "official", "research", "reference", "topic", "britannica",
    "encyclopedia", "journal", "article", "peer", "reviewed", "scholarly", "work",
}
_MIN_TERM = 3          # letters: "qin" names a subject; "of" never does
_STEM_FROM = 5         # letters: longer words match on a shared stem ("dodecahedra" ~ "dodecahedron")
MIN_NAMING_FACTS = 2   # facts whose statement names the subject: fewer and the sheet is about something else


def fold(text: str) -> str:
    from .unesco import _fold
    return _fold(str(text or ""))


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(text))


def _content(text: str) -> list[str]:
    return [w for w in words(text) if len(w) >= _MIN_TERM and not w.isdigit() and w not in _STOP]


def matches(token: str, term: str) -> bool:
    """Whether `token` says `term`: the same word, or (both long enough) the same stem ("rivers"/"river",
    "dodecahedra"/"dodecahedron", "persia"/"persian")."""
    if token == term:
        return True
    shorter = min(len(token), len(term))
    if shorter < _STEM_FROM:   # a short word by its whole self and a short ending ("iran" ~ "iranian")
        short, long_ = sorted((token, term), key=len)
        return len(short) >= 4 and long_.startswith(short) and len(long_) - len(short) <= 3
    n = max(_STEM_FROM, shorter - 2)
    return token[:n] == term[:n]


def mentioned(text: str, terms: Iterable[str]) -> set[str]:
    """The terms `text` says."""
    tokens = set(words(text))
    return {t for t in terms if any(matches(w, t) for w in tokens)}


def _own_source_titles(topic: dict[str, Any]) -> list[str]:
    """The titles of the topic's own sources ("Roman Dodecahedron - Wikipedia"), a Wikipedia link's article title
    when the record gives none."""
    out = []
    for s in topic.get("sources") or []:
        title = str((s or {}).get("title") or "")
        if not title or title.lower().startswith("topic research"):
            title = wikipedia_title(str((s or {}).get("url") or "")) or ""
        out.append(title)
    return [t for t in out if t]


def place_words(topic: dict[str, Any]) -> set[str]:
    """The words of the topic's location record: its name, city, region and country."""
    loc = topic.get("location") or {}
    return {w for k in ("name", "city", "region", "country") for w in _content(str(loc.get(k) or ""))}


def title_terms(topic: dict[str, Any]) -> list[str]:
    return list(dict.fromkeys(_content(topic.get("title", ""))))


def subject_terms(topic: dict[str, Any]) -> list[str]:
    """The subject's own words: the title's, then those of the topic's own source titles, less any word of the
    location the title does not say (the host museum, the town, the mound name the place, never the subject)."""
    title = title_terms(topic)
    foreign = {w for w in place_words(topic) if not any(matches(w, t) for t in title)}
    terms = title + [w for s in _own_source_titles(topic) for w in _content(s)]
    return [t for t in dict.fromkeys(terms) if not any(matches(t, p) for p in foreign)]


def distinctive_terms(topic: dict[str, Any]) -> list[str]:
    """The subject words no word of the location shares: what a sentence of the place's own page must say to be
    about the subject ("dodecahedra", not the "Roman" of "Gallo-Roman Museum")."""
    places = place_words(topic)
    return [t for t in subject_terms(topic) if not any(matches(t, p) for p in places)]


def subject_query(topic: dict[str, Any]) -> str:
    """The title as a search for the subject: its head before a colon ("The Roman Dodecahedra" of "The Roman
    Dodecahedra: The Imperial Gadget Nobody Can Explain"), the whole title when it has none."""
    title = str(topic.get("title") or "").strip()
    head = re.split(r"\s*[:|–—]\s+", title, maxsplit=1)[0].strip()
    return head if len(_content(head)) else title


def is_place_title(title: str, topic: dict[str, Any]) -> bool:
    """Whether a source title names the topic's place rather than its subject: it says more words of the location's
    name that the topic's title does not ("Gallo-Roman Museum, Tongeren" for the museum that holds the subject;
    "Tumulus" for its mound) than subject words ("Kailasa Temple, Ellora" is the subject's own article)."""
    foreign = _foreign_place_words(topic)
    place = {w for w in _content(title) if any(matches(w, p) for p in foreign)}
    return bool(place) and len(place) > len(mentioned(title, subject_terms(topic)))


def is_subject_title(title: str, topic: dict[str, Any]) -> bool:
    """Whether an article title (a search hit) is about the subject: it says a subject word and is not the place's."""
    return bool(mentioned(title, subject_terms(topic))) and not is_place_title(title, topic)


def wikipedia_title(url: str) -> str | None:
    parsed = urlparse(url or "")
    if not (parsed.hostname or "").endswith("wikipedia.org") or not parsed.path.startswith("/wiki/"):
        return None
    return unquote(parsed.path[len("/wiki/"):]).replace("_", " ") or None


def _key(url: str) -> str:
    return (url or "").rstrip("/").lower()


def sheet_relevance(sheet: dict[str, Any], topic: dict[str, Any]) -> dict[str, Any]:
    """Each source and fact of `sheet` against the topic's subject.

    Returns {"terms", "related", "place", "unrelated" (source urls), "on_subject", "off_subject" (fact ids),
    "naming" (ids of facts whose statement names the subject), "kept" (facts on the subject, in order)}."""
    terms = subject_terms(topic)
    titles = {_key(s.get("url", "")): str(s.get("title") or "") for s in sheet.get("sources") or []}
    quotes: dict[str, list[str]] = {}
    for f in sheet.get("facts") or []:
        for e in f.get("evidence") or []:
            quotes.setdefault(_key(e.get("url", "")), []).append(str(e.get("quote") or ""))
    kinds: dict[str, str] = {}
    for url, said in quotes.items():
        title = wikipedia_title(url) or titles.get(url, "")
        if title and is_place_title(title, topic):
            kinds[url] = "place"
        elif mentioned(" ".join([title, *said]), terms):
            kinds[url] = "related"
        else:
            kinds[url] = "unrelated"
    loc = topic.get("location") or {}
    land = {w for k in ("region", "country") for w in _content(str(loc.get(k) or ""))}
    own = distinctive_terms(topic)
    kept, off, naming = [], [], []
    for f in sheet.get("facts") or []:
        sources = {kinds.get(_key(e.get("url", "")), "unrelated") for e in f.get("evidence") or []}
        statement = f"{f.get('statement') or ''} {f.get('hedge') or ''}"
        names = bool(mentioned(statement, terms))
        # a fact that names the subject in its own words stands on any page (the place's own page places it: "The
        # monolithic complex belongs to ... rock-cut sanctuaries" from the Ellora Caves record; the "Roman" of
        # "Gallo-Roman Museum" is the museum's word, not the dodecahedra's); one of a page that names no subject word
        # may still be the subject's, said of its land ("Traditional Iranian passive cooling systems ..." for Persian
        # ice houses), but never one of the place's own page (#62: "the first Belgian museum to receive ...")
        if ("related" in sources or mentioned(statement, own)
                or ("place" not in sources and (names or mentioned(statement, land)))):
            kept.append(f)
            if names:
                naming.append(f["id"])
        else:
            off.append(f["id"])
    return {"terms": terms, "related": sorted(u for u, k in kinds.items() if k == "related"),
            "place": sorted(u for u, k in kinds.items() if k == "place"),
            "unrelated": sorted(u for u, k in kinds.items() if k == "unrelated"),
            "on_subject": [f["id"] for f in kept], "off_subject": off, "naming": naming, "kept": kept}


def off_subject(sheet: dict[str, Any], topic: dict[str, Any], min_facts: int) -> str:
    """Why `sheet` is not about the topic's subject, in plain words, or "" when it is: every fact rests on a source
    about the subject (or places it), at least `min_facts` remain, and at least MIN_NAMING_FACTS of them name it."""
    r = sheet_relevance(sheet, topic)
    if not r["terms"]:   # a title of no subject words ("T") gives nothing to judge by: never a false failure
        return ""
    total = len(sheet.get("facts") or [])
    subject = " / ".join(r["terms"][:4])
    if r["off_subject"]:
        hosts = sorted({(wikipedia_title(u) or urlparse(u).hostname or u) for u in r["place"] + r["unrelated"]})
        return (f"{len(r['off_subject'])} of {total} facts come from pages about something else "
                f"({'; '.join(hosts[:3])}), not the subject ({subject})")
    if len(r["kept"]) < min_facts:
        return f"only {len(r['kept'])} facts are about the subject ({subject}); {min_facts} are needed"
    if len(r["naming"]) < MIN_NAMING_FACTS:
        return (f"only {len(r['naming'])} of {total} facts name the subject ({subject}); "
                f"at least {MIN_NAMING_FACTS} must")
    return ""


def _foreign_place_words(topic: dict[str, Any]) -> set[str]:
    """The location name's words the title does not say: the place's own name ("tongeren", "museum")."""
    tt = title_terms(topic)
    return {w for w in _content(str((topic.get("location") or {}).get("name") or ""))
            if not any(matches(w, t) for t in tt)}


def _count(text: str, terms: Iterable[str]) -> int:
    tokens = words(text)
    return sum(1 for w in tokens if any(matches(w, t) for t in terms))


def script_subject_note(payload: dict[str, Any], topic: dict[str, Any] | None) -> str:
    """The review card's warning when the script is not about the topic's subject, or "": its title names none of the
    subject words, or its narration names the place's own words (the location's name, less the title's) at least twice
    and more often than the subject's (dev #62: titled "How Tongeren Won the European Museum of the Year Award" for
    the Roman dodecahedra; its narration says the museum's town and name eight times, "Roman" twice)."""
    topic = topic or {}
    terms = subject_terms(topic)
    if not terms:
        return ""
    why = []
    if not mentioned(str(payload.get("title") or ""), terms):
        why.append("its title names none of the topic's subject words")
    narration = str(payload.get("narration_script") or "")
    from .unesco import GENERIC_WORDS   # "desert" of "Nazca Desert" is no other place than the subject's
    own_name = _foreign_place_words(topic) - GENERIC_WORDS
    place, subject = _count(narration, own_name), _count(narration, terms)
    if place >= 2 and place > subject:
        why.append(f"its narration names the place ({(topic.get('location') or {}).get('name')}) {place} times and "
                   f"the subject {subject}")
    if not why:
        return ""
    return (f"⚠️ Off subject: {'; '.join(why)} (the subject: {', '.join(terms[:4])}). Check the script tells the "
            "topic, not its place.")
