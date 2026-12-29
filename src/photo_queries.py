"""Structured shot searches anchored to an explicitly selected Wikidata item."""

import json
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

import requests

from . import commons

SHOT_TYPES = {"wide", "interior", "detail", "people-scale", "archival"}
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
log = logging.getLogger(__name__)


def quoted(value: str) -> str:
    return '"' + " ".join(str(value).replace('"', " ").replace("\\", " ").split())[:200] + '"'


def structured_spec(spec: dict, wikipedia_title: str = "") -> dict:
    """Give newly proposed topics a shot plan too. Their searches, keywords and exclusions are kept as supplied:
    the shot plan is a separate field, so nothing that reads `queries` (the anchor-category search) changes.
    `wikipedia_title` (an English Wikipedia page title) becomes the topic's exact sitelink when it has no curated
    QID, so a fetch can verify its subject (require_identity) without a first-search-hit guess."""
    title = " ".join(str(wikipedia_title or "").split())[:200]
    if title and not spec.get("qid") and not spec.get("wikidata_title"):
        spec = {**spec, "wikidata_title": title}
    if spec.get("shot_queries"):
        return spec
    queries = list(dict.fromkeys(q.strip() for q in spec.get("queries", []) if q.strip()))
    if not queries:
        raise ValueError("A photo search plan needs a named subject")
    subject = queries[0]
    shots = [{"query": f"{subject} {suffix}", "shot_type": kind} for suffix, kind in (
        ("overview", "wide"), ("interior", "interior"), ("detail", "detail"),
        ("visitors", "people-scale"), ("historical photograph", "archival"), ("close up", "detail"))]
    return {**spec, "shot_queries": shots}


def curated_queries(spec: dict) -> list[str]:
    """The hand-written searches: the topic's own and its shot plan (the museums are asked these)."""
    return list(dict.fromkeys([*spec.get("queries", []), *[shot["query"] for shot in spec.get("shot_queries", [])]]))


def with_categories(spec: dict, topic: dict) -> dict:
    """`spec` with the Commons categories its topic carries (`commons_categories`: a host's own topic gets them from the
    release's assessments, topic_store) after its own."""
    named = [*(spec.get("commons_categories") or []), *(topic.get("commons_categories") or [])]
    return {**spec, "commons_categories": list(dict.fromkeys(named))} if named else spec


def can_list(topic: dict, spec: dict | None) -> bool:
    """Whether the topic's pictures can be looked for without the search engine: it has a photo plan, and categories
    of its own or a subject whose Wikidata item may name one."""
    return bool(spec) and any((with_categories(spec, topic).get("commons_categories"), spec.get("qid"),
                               spec.get("wikidata_title")))


def _languages(spec: dict) -> list[str]:
    languages = list(dict.fromkeys(["en", *spec.get("languages", [])]))[:5]
    if any(not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]+)?", language) for language in languages):
        raise ValueError("Invalid photo subject language")
    return languages


def entity_request(spec: dict) -> dict:
    """The wbgetentities parameters for a curated QID or exact Wikipedia sitelink ({} without either). A title is
    asked with normalize=1: Wikidata normalises it against English Wikipedia, so a redirect resolves to its target's
    item (batch 12-09, L5: "Mausoleum of the First Qin Emperor" redirects to "Mausoleum of Qin Shi Huang", Q910180,
    and was refused as no exact page title). A title with no page still answers "missing", and a disambiguation page
    is still refused (anchor_from_entities)."""
    qid = str(spec.get("qid") or "")
    title = str(spec.get("wikidata_title") or "").strip()
    if not qid and not title:
        return {}
    if qid and not re.fullmatch(r"Q[1-9][0-9]*", qid):
        raise ValueError("Invalid photo subject QID")
    return {"action": "wbgetentities", "format": "json", "props": "labels|aliases|claims",
            "languages": "|".join(_languages(spec)), "maxlag": commons.MAXLAG,
            **({"ids": qid} if qid else dict(sites="enwiki", titles=title, normalize="1"))}


DISAMBIGUATION = "Q4167410"


def _one_entity(entities: dict) -> dict:
    """The one item a wbgetentities answer names: exactly one entity that is not a disambiguation page, else {}
    (never a first hit)."""
    found = [entity for entity in (entities or {}).values()
             if "missing" not in entity and re.fullmatch(r"Q[1-9][0-9]*", str(entity.get("id", "")))]
    if len(found) != 1:
        return {}
    entity = found[0]
    # A title that lands on a disambiguation page names no subject (P31 Q4167410: Wikimedia disambiguation page).
    kinds = [claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
             for claim in entity.get("claims", {}).get("P31", [])]
    if any(isinstance(kind, dict) and kind.get("id") == DISAMBIGUATION for kind in kinds):
        return {}
    return entity


def anchor_from_entities(entities: dict, spec: dict) -> dict:
    """The anchor in a wbgetentities answer: exactly one entity, else none (never a first hit). Live answers and
    the recorded snapshot (data/topics/wikidata_snapshot.json) both go through here."""
    entity = _one_entity(entities)
    if not entity:
        return {}

    def label(language: str) -> str:
        value = (entity.get("labels", {}).get(language) or {}).get("value")
        return value.strip() if isinstance(value, str) and 1 < len(value.strip()) <= 200 else ""

    # The local-language search is the item's label in the topic's own language, when it differs from English.
    english = commons.normalize(label("en"))
    local = next((label(language) for language in _languages(spec)[1:]
                  if label(language) and commons.normalize(label(language)) != english), "")
    categories = [claim.get("mainsnak", {}).get("datavalue", {}).get("value")
                  for claim in entity.get("claims", {}).get("P373", []) if claim.get("rank") != "deprecated"]
    category = next((value for value in categories if isinstance(value, str) and value.strip()), "")
    return {"qid": entity["id"], "category": category, "local_label": local}


SNAPSHOT_FILE = "wikidata_snapshot.json"  # in config.TOPICS_DIR, beside image_queries.json


def recorded_anchor(spec: dict) -> dict | None:
    """The anchor from the committed answer for this exact request (data/topics/wikidata_snapshot.json), or None
    when it was not recorded. A curated item is then the same on every run, with or without Wikidata reachable."""
    params = entity_request(spec)
    if not params.get("ids"):
        return None
    from . import config
    try:
        topics = json.loads((Path(config.TOPICS_DIR) / SNAPSHOT_FILE).read_text(encoding="utf-8"))["topics"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    for recorded in topics.values():
        if recorded.get("request") == {"ids": params["ids"], "languages": params["languages"]}:
            return anchor_from_entities(recorded.get("entities") or {}, spec)
    return None


def entity_anchor(spec: dict) -> dict:
    """Resolve only a curated QID or exact Wikipedia sitelink, never a first search hit: the recorded answer when
    there is one, otherwise Wikidata, asked live."""
    params = entity_request(spec)
    if not params:
        return {}
    recorded = recorded_anchor(spec)
    if recorded is not None:
        return recorded
    try:
        response = commons._get(WIKIDATA_API, params=params, timeout=30, max_wait=30)
        entities = response.json().get("entities", {})
    except (requests.RequestException, ValueError):
        return {}  # existing curated searches still work during a metadata outage
    return anchor_from_entities(entities, spec)


def query_plan(spec: dict, anchor: dict | None = None) -> tuple[list[str], list[str], dict]:
    """Six or more curated shot queries, plus exact identity and local-language searches. The title keywords are
    the topic's curated keywords, unchanged: these searches find more files, they do not admit more. `anchor`
    replays a recorded entity (anchor_from_entities); without it the curated item is asked live."""
    shots = spec.get("shot_queries")
    if not shots:
        return list(spec["queries"]), list(spec["keywords"]), {}
    if (len({shot.get("query", "").strip() for shot in shots}) < 6
            or len({shot.get("shot_type") for shot in shots} & SHOT_TYPES) < 4
            or any(not shot.get("query", "").strip() or shot.get("shot_type") not in SHOT_TYPES for shot in shots)):
        raise ValueError("Photo search specs need six distinct queries across four shot types")
    anchor = entity_anchor(spec) if anchor is None else anchor
    anchored = []
    if anchor.get("qid"):
        anchored.append(f"haswbstatement:P180={anchor['qid']}")
    # `commons_categories`: Commons categories curated for the topic (the riddle's own pictures, which its subject
    # page's category need not hold). They add searches only; the keywords and exclusions still admit a file.
    categories = [c.strip() for c in spec.get("commons_categories") or [] if isinstance(c, str) and c.strip()]
    for category in dict.fromkeys([*([anchor["category"]] if anchor.get("category") else []), *categories]):
        anchored.append(f"incategory:{quoted(category)}")
    if anchor.get("local_label"):
        anchored.append(quoted(anchor["local_label"]))
    # The topic's own searches keep their place first; the new ones follow.
    queries = list(dict.fromkeys([*spec["queries"], *anchored, *curated_queries(spec)]))
    return queries, list(spec["keywords"]), anchor


def require_identity(spec: dict, anchor: dict) -> None:
    """Do not start a new fetch with neither namesake rules nor an exact subject."""
    qid = str(spec.get("qid") or anchor.get("qid") or "")
    exclusions = spec.get("exclude") or []
    if not isinstance(exclusions, list) or any(not isinstance(term, str) or not term.strip() for term in exclusions):
        raise ValueError("Photo namesake exclusions must be a list of nonempty phrases")
    if not re.fullmatch(r"Q[1-9][0-9]*", qid) and not any(
            isinstance(term, str) and term.strip() for term in exclusions):
        title = str(spec.get("wikidata_title") or "").strip()
        named = (f'"{title}" is not an exact English Wikipedia page title (nor a redirect to one), or names a '
                 "disambiguation page, or Wikidata did not answer" if title
                 else "it has no Wikidata item or Wikipedia page title")
        raise ValueError(f"Photo search needs a verified subject identity or explicit namesake exclusions: {named}. "
                         "Set its page with /photos N subject followed by the page title, or use /photos N upload to "
                         "supply photos")


# ------------------------------------------------------------------------- a new topic's names and title keywords
# Batch 12-09 (L5): a proposed topic's searches were narrow ("Roman dodecahedron Tongeren ...", which missed the
# subject) and its title keywords generic ("roman", "bronze": any Roman buckle or spur in the Met's open access
# answered). A keyword admits every file whose title (a museum's: title or description) contains it
# (commons.candidates, museum_sources.search_all), so it must name the subject, never its kind. Round 2 (review of
# 2dc561f1, measured on the 23 approved photo sets): a specific proposed keyword stays even when it is no word of
# the subject's name (icehouse, pozzolana, dromon), a name keeps the words of its own place (Antikythera mechanism),
# and a keyword is never one common English word (mechanism, steel, concrete).
KEYWORD_RULE = ("a title keyword names the subject: the cores of the subject's own names (its Wikidata English label, "
                "its English Wikipedia page title, its native and official names; generic words trimmed from their "
                "ends, a single-word core also by its stem) and every proposed keyword that is specific; specific: it "
                "carries a word that is neither generic (GENERIC_WORDS) nor a word of the subject's setting (city, "
                "region, country), of four letters or more unless the keyword is a phrase (two or more characters in "
                "a script written without spaces), and it is not one common English word (common_word) unless that "
                "word is a proper name of the subject (capitalised in its names)")
# Words that say what kind of thing a subject is, not which one: alone, a title keyword of these admits every file of
# that kind. Closed and topic-agnostic: articles and prepositions, descriptors, cultures and periods, materials, kinds
# of object, building, place and person, and photo words.
GENERIC_WORDS = frozenset("""
the a an of in on at and or to for with from by near not its his her their de la le del des du di da van von
ancient old great grand first last lost secret mysterious mystery famous sacred holy royal imperial early late new
upper lower north south east west northern southern eastern western central greater little big small giant
roman romans greek greeks egyptian chinese persian mayan aztec inca celtic viking norse medieval byzantine
ottoman islamic christian buddhist hindu neolithic paleolithic prehistoric classical hellenistic etruscan
phoenician minoan mycenaean assyrian babylonian sumerian japanese korean indian african european asian
bronze iron gold golden silver stone stones marble wood wooden clay copper jade glass ivory bone terracotta
ceramic pottery brick bricks
temple temples tomb tombs mausoleum pyramid pyramids palace castle fort fortress church cathedral monastery mosque
shrine city town village site sites ruins ruin park garden gardens museum statue statues sculpture figure figurine
object objects artifact artifacts artefact artefacts relic relics coin coins mask helmet sword vase pot jar bowl
tablet inscription manuscript map wall walls gate tower bridge road canal aqueduct theatre theater amphitheatre
cave caves mound tumulus necropolis cemetery burial grave chamber hall house villa bath baths harbour harbor port
island lake river mountain valley desert monument memorial complex structure building architecture army warriors
warrior soldier soldiers emperor king queen pharaoh empress dynasty empire kingdom
photo photos image images view detail interior exterior overview aerial panorama
""".split())
NAMES_MAX = 4   # the subject's names searched first (its label, its page title, its native and official names)
PARTS_MAX = 8   # the subject's parts whose names are title keywords (the first PARTS_SEARCHED of them also searched)
PARTS_SEARCHED = 2
# Suffixes a single-word core is stemmed by, longest first ("dodecahedron" -> "dodecahedr" admits "dodecahedra",
# "trepanning" -> "trepan" admits "trepanned skull"); a stem keeps STEM_MIN letters and is no common word.
STEM_SUFFIXES = ("ations", "ation", "ings", "ing", "ons", "on", "ed", "es", "a", "s")
STEM_MIN = 6
_WORD = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)*")   # "xi'an" one word (review R2-5): never "xi" + "an"


@lru_cache(maxsize=1)
def common_words() -> frozenset:
    """Common English words: the lowercase alphabetic strings of the committed English model's string store
    (data/nlp/en_core_web_sm/vocab/strings.json: the words of its training text, hash-checked against
    data/nlp/manifest.json). "steel", "mechanism", "lines" are in it; "dodecahedron", "yakhchal", "trepanning" are
    not. Proper names are in it too, lowercased ("damascus"): a word capitalised in the subject's own names is its
    name, never a common word (subject_keywords)."""
    import hashlib

    from . import config
    directory = Path(config.PAYOFF_NLP_DIR)
    path = directory / "vocab" / "strings.json"
    raw = path.read_bytes()
    manifest = json.loads((directory.parent / "manifest.json").read_text(encoding="utf-8"))
    expected = manifest["files"]["vocab/strings.json"]
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("English word list hash mismatch")
    return frozenset(w for w in json.loads(raw.decode("utf-8")) if w.isalpha() and w.islower() and w.isascii())


def _norm(text: str) -> str:
    """A name or keyword as titles are matched: commons.normalize (hyphens and apostrophes kept, so "Mont-Saint-Michel"
    and "Xi'an" stay as the titles write them), spaces collapsed."""
    return " ".join(commons.normalize(text or "").split())


def _spans(text: str) -> list[tuple[str, int, int]]:
    return [(m.group(0), m.start(), m.end()) for m in _WORD.finditer(text)]


def _words(text: str) -> list[str]:
    return [w for w, _a, _b in _spans(_norm(text))]


def _unspaced(word: str) -> bool:
    """A word of a script written without spaces (CJK, kana, hangul): one word is a whole name."""
    return any(ord(ch) >= 0x2E80 for ch in word)


_NAME_WORD = re.compile(r"[^\W\d_]+(?:['\u2019][^\W\d_]+)*")


def kind_words(names: list[str]) -> frozenset:
    """The common English words (common_words) of a subject's names of two or more words: each says what kind of
    thing it is or of what, never alone which one, however capitalised (rc87, production 2026-12-21: "tunnel",
    capitalised in "Tunnel of Eupalinos", passed as a proper name and admitted six Met photos of other tunnels;
    "Cup" of "Lycurgus Cup", "Amber" and "Room" of "Amber Room", "Zimbabwe" of "Great Zimbabwe"). Such a name names
    its subject only whole (keyword_core). In a name "X of Y" they are X's words: Y is a name of its own ("Delhi" of
    "Iron pillar of Delhi", the subject's own town). Each part of a name is read alone ("Kailasa Temple, Ellora"),
    and a one-word name is its own name ("Pantheon")."""
    found = set()
    for name in names:
        for part in re.split(r"[,()]", name or ""):
            words = [_norm(w) for w in _NAME_WORD.findall(part)]
            if len(words) > 1:
                found.update(w for w in (words[:words.index("of")] if "of" in words[1:] else words)
                             if w in common_words())
    return frozenset(found)


def proper_words(names: list[str], queries: list[str] = ()) -> frozenset:
    """The words capitalised in the subject's own names (Antikythera, Damascus) and in its proposed `queries`: its
    names, never common words. A query's first word is capitalised as every sentence's is (review R2-1: "Steel blade
    Damascus pattern" names no "steel"): it counts only when the word after it is capitalised too, a run of names
    ("Pantheon Rome dome interior", "Caesarea Maritima harbour"), or when it is capitalised elsewhere. A word of the
    subject's kind in its names (kind_words: "Tunnel" of "Tunnel of Eupalinos") is never one, however written."""
    words = [w for n in names for w in _NAME_WORD.findall(n or "") if w[:1].isupper()]
    for query in queries:
        found = _NAME_WORD.findall(query or "")
        words += [w for i, w in enumerate(found) if w[:1].isupper()
                  and (i > 0 or (len(found) > 1 and found[1][:1].isupper()))]
    return frozenset(_norm(w) for w in words) - kind_words(names)


def naming_keywords(spec: dict) -> list[str]:
    """The title keywords of a topic's spec that name its subject (KEYWORD_RULE without a setting): a keyword of its
    kind alone ("tunnel" for the Tunnel of Eupalinos), of generic words alone ("baths of") or one common word that
    is no proper name of it, is left out. A museum's search answers any object whose text has a word of the search
    (rc87: Met photos of the Sutro Tunnel and a railway tunnel at Vienne, for the Tunnel of Eupalinos), so only these
    admit a museum's objects; a spec written before this rule keeps its keywords for Commons, whose searches are
    the subject's own. Its names: its exact page title; its proper names also from its searches. A proper name of
    generic words, every word capitalised in them ("Terracotta Army", a part's name: keyword_core), names it too."""
    names = [str(spec.get("wikidata_title") or "")]
    proper = proper_words(names, [str(q) for q in spec.get("queries") or []])

    def names_it(keyword: str) -> bool:
        words = _words(keyword)
        return specific_keyword(keyword, proper=proper) or (len(words) > 1 and all(w in proper for w in words))
    return [k for k in spec.get("keywords") or [] if isinstance(k, str) and names_it(k)]


def common_word(keyword: str, proper: frozenset = frozenset()) -> bool:
    """Whether `keyword` is one common English word (common_words) that is no proper name of the subject."""
    words = _words(keyword)
    return len(words) == 1 and words[0] in common_words() and words[0] not in proper


def specific_keyword(keyword: str, setting: frozenset = frozenset(), proper: frozenset = frozenset()) -> bool:
    """Whether `keyword` names one subject (KEYWORD_RULE)."""
    words, generic = _words(keyword), GENERIC_WORDS | setting
    if common_word(keyword, proper):
        return False
    return any((len(w) >= 2) if _unspaced(w) else (w not in generic and (len(w) >= 4 or len(words) > 1))
               for w in words)


def keyword_core(name: str, setting: frozenset = frozenset(), proper: frozenset = frozenset()) -> str:
    """A name without the generic words at its ends, as far as it still names one subject: "Mausoleum of Qin Shi
    Huang" -> "qin shi huang", "Roman dodecahedron" -> "dodecahedron"; "Roman concrete" stays whole (never one common
    word), "Antikythera mechanism" stays whole (a word of its own place stays in its name); "Great Wall of China" in
    China stays whole (never its setting alone); a proper name of generic words, every word capitalised ("Terracotta
    Army": Wikidata and Wikipedia write a common noun in lower case), stays whole. The core is a slice of the name as
    titles are matched (_norm), its hyphens and apostrophes kept. "" when no form names one subject."""
    text = _norm(name)
    spans = _spans(text)
    lead = next((i for i, (w, _a, _b) in enumerate(spans) if w not in GENERIC_WORDS), len(spans))
    tail = next((i for i in range(len(spans), 0, -1) if spans[i - 1][0] not in GENERIC_WORDS), 0)
    for a, b in ((lead, tail), (lead, len(spans)), (0, tail), (0, len(spans))):
        if a < b:
            core = text[spans[a][1]:spans[b - 1][2]]
            if specific_keyword(core, setting, proper):
                return core
    titled = (name or "").split()
    if len(titled) > 1 and all(w[:1].isupper() for w in titled if w.lower() not in ("of", "the", "and")) \
            and not all(w in setting for w in _words(name)):
        return text
    return ""


def stem(core: str) -> str:
    """A single-word core's stem (STEM_SUFFIXES, a doubled last letter undone: "trepanning" -> "trepan"), or ""."""
    if len(_words(core)) != 1 or _unspaced(core) or not core.isalpha():
        return ""
    for suffix in STEM_SUFFIXES:
        if core.endswith(suffix) and len(core) - len(suffix) >= STEM_MIN:
            base = core[:-len(suffix)]
            if len(base) > STEM_MIN and base[-1] == base[-2] and base[-1] not in "aeiou":
                base = base[:-1]
            return base if base not in common_words() else ""
    return ""


def subject_keywords(proposed: list[str], names: list[str], setting: frozenset = frozenset(),
                     queries: list[str] = (), town: frozenset = frozenset()) -> list[str]:
    """The title keywords of a subject called `names` (its names, then its parts' names), standing in `setting`
    (setting_words), by KEYWORD_RULE: each name's core (and a single-word core's stem), and each `proposed` keyword
    that is specific: never generic, setting or common words alone (lander ruling, round 2: "shaanxi", "xi an"
    admit every file of their region; a place word of the subject's own name names it, "antikythera" for
    the Antikythera mechanism). The words of the subject's own town (`town`, town_words) are allowed (lander ruling,
    round 3: "meybod" for the Meybod yakhchal, whose photos are titled by the town alone): a town bounds the files
    it admits, and the vision review screens them. A word capitalised in the names or in the proposed `queries` is
    a proper name, not a common word ("pantheon" where the searches write "Pantheon Rome"). A keyword that contains
    another adds nothing (the title test is a substring test) and is dropped. When no name has a core: the first
    name, whole."""
    names = [n for n in names if _words(n)]
    proper = proper_words(names, queries)
    named = frozenset(w for n in names for w in _words(n))   # a place word of its own name names it
    cores = [keyword_core(n, setting, proper) for n in names]
    found = [k for c in cores for k in (c, stem(c))] + [
        _norm(k) for k in proposed or [] if specific_keyword(k, setting - named - town, proper)
        and not truncation(k, names)]
    found = [k for k in dict.fromkeys(found) if k]
    if not found and names:
        found = [_norm(names[0])]
    return [k for k in found if not any(o != k and o in k for o in found)]


def truncation(text: str, names: list[str]) -> bool:
    """Whether `text` is one word that begins a longer word of the subject's `names` and is shorter than a stem may be
    (STEM_MIN): it is no name of the subject alone. A title keyword is a substring test, and such a word, searched
    bare or kept as a keyword, answers every file whose title begins the same way (rc88, production 2026-12-22:
    Wikidata's label "Baia" for the page "Baiae" was searched first and, as the shorter keyword, replaced "baiae";
    Commons answered Baia Mare, Baia Sprie, Santa Baia and the footballer Vitor Baia)."""
    words = _words(text)
    if len(words) != 1 or _unspaced(words[0]) or len(words[0]) >= STEM_MIN:
        return False
    return any(w != words[0] and w.startswith(words[0]) for name in names for w in _words(name))


def setting_words(*places: str) -> frozenset:
    """The words of the places a subject stands in (its city, region, country): a keyword of these (and generic
    words) alone names every other file of the place ("china" for the Great Wall of China). A setting word inside
    the subject's own name stays in it ("Antikythera mechanism")."""
    words = [w for place in places for w in _words(place)]
    return frozenset([*words, *(f for w in words if "'" in w or "\u2019" in w
                                for f in (re.sub("['\u2019]", "", w), *re.split("['\u2019]", w)))])


def town_words(city: str, places: tuple = ()) -> frozenset:
    """The words of a subject's own town (its location's city) that name no wider place of it: never a region's or
    a country's word, nor a "city" that is its region too ("Karnataka", "Karnataka"). `places` are all its places,
    the city among them."""
    others = list(places)
    if city in others:
        others.remove(city)
    return setting_words(city) - setting_words(*others)


NAMES_WAIT = 60   # seconds a refusal of Wikidata's (HTTP 429 or 503, maxlag) is waited out for one subject's names
_names_wait: ContextVar[int] = ContextVar("names_wait", default=NAMES_WAIT)


@contextmanager
def no_waiting() -> Iterator[None]:
    """While it holds, subject_names asks once and waits out nothing: a refusal is its answer at once ("unchecked"),
    and a 429 holds the host as ever (commons._get). For a batch, which then stops asking (topic_updates)."""
    token = _names_wait.set(0)
    try:
        yield
    finally:
        _names_wait.reset(token)


def subject_names(title: str) -> dict:
    """The subject an English Wikipedia page is about, from Wikidata: {"qid", "label": its English label, "native":
    [(name, language)] from its native label (P1705) and official name (P1448), "parts": the English labels of its
    parts (P527)}; {} when the page names no one item
    (missing, a disambiguation page); {"unchecked": reason} when Wikidata did not answer (logged: the topic can be
    re-specced; a rate limit is waited out first, commons._get honouring HTTP 429 Retry-After up to a minute). A
    redirect resolves (entity_request: normalize=1). English aliases are not names here: an alias can be a
    description ("Ancient computer")."""
    params = entity_request({"wikidata_title": title})
    if not params:
        return {}
    try:
        answer = commons._get(WIKIDATA_API, params=params, timeout=30, max_wait=_names_wait.get()).json()
        entities = answer.get("entities", {})
    except Exception as exc:   # noqa: BLE001 - a name lookup never blocks adding a topic: its page title still names it
        reason = f"Wikidata did not answer for {title!r} ({type(exc).__name__}: {str(exc)[:160]})"
        log.warning("Photo search names not checked: %s; the page title alone names the subject", reason)
        return {"unchecked": reason}
    entity = _one_entity(entities)
    if not entity:
        return {}
    label = (entity.get("labels", {}).get("en") or {}).get("value") or ""
    native = []
    for prop in ("P1705", "P1448"):
        for claim in entity.get("claims", {}).get(prop, []):
            value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
            if claim.get("rank") == "deprecated" or not isinstance(value, dict):
                continue
            text, language = " ".join(str(value.get("text") or "").split()), str(value.get("language") or "")
            if 1 < len(text) <= 200 and re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]+)?", language):
                native.append((text, language))
    out = {"qid": entity["id"], "label": label.strip(), "native": list(dict.fromkeys(native)), "parts": []}
    # The page as Wikipedia writes it, when Wikidata normalised the title asked (its case, a redirect's target)
    normalized = [n.get("to") for n in ((answer.get("normalized") or {}) if isinstance(answer, dict) else {}).values()
                  if isinstance(n, dict) and n.get("from") == title and isinstance(n.get("to"), str)]
    if normalized and _title(normalized[0]):
        out["page"] = _title(normalized[0])
    # The subject's parts (P527 "has part": the Terracotta Army of the First Emperor's mausoleum, the figures of the
    # Nazca lines) are named in its photos' titles: their English labels, one more request
    parts = [claim.get("mainsnak", {}).get("datavalue", {}).get("value", {}) for claim in
             entity.get("claims", {}).get("P527", []) if claim.get("rank") != "deprecated"]
    ids = [p["id"] for p in parts if isinstance(p, dict) and re.fullmatch(r"Q[1-9][0-9]*", str(p.get("id", "")))]
    if ids:
        try:
            answer = commons._get(WIKIDATA_API, params={
                "action": "wbgetentities", "format": "json", "props": "labels", "languages": "en",
                "maxlag": commons.MAXLAG, "ids": "|".join(ids[:PARTS_MAX])}, timeout=30,
                max_wait=_names_wait.get()).json()
        except Exception as exc:   # noqa: BLE001 - the subject's own names stand without its parts
            log.warning("Photo search part names not checked for %r (%s: %s)", title, type(exc).__name__,
                        str(exc)[:160])
            out["unchecked"] = f"Wikidata did not answer for the parts of {title!r} ({type(exc).__name__})"
            return out
        out["parts"] = [v for e in (answer.get("entities") or {}).values()
                        if (v := " ".join(str((e.get("labels", {}).get("en") or {}).get("value") or "").split()))]
    return out


def naming_part(part: str, setting: frozenset = frozenset()) -> bool:
    """Whether a part of the subject (Wikidata P527) names one thing of its own (review R2-4): its core is specific
    and is not made of common words alone unless they are a name ("Terracotta Army", "Nazca hummingbird" yes;
    "steel", "wrought iron", "gold leaf": materials, never)."""
    proper = frozenset(_norm(w) for w in _NAME_WORD.findall(part or "") if w[:1].isupper())   # its name, whole
    core = keyword_core(part, setting, proper)
    return bool(core) and not all(w in common_words() and w not in proper for w in _words(core))


def _title(text) -> str:
    return " ".join(str(text or "").split())[:200]


SUBJECT_PAGES_MAX = 4   # candidate page titles asked for a new topic's subject (one Wikidata request each)


def subject_page(candidates) -> tuple[str, dict]:
    """The subject's exact English Wikipedia page among `candidates` (titles, in order): (title, its subject_names
    answer) for the first that names one item, never a missing or disambiguation page; ("", {"unchecked": reason,
    "title": the title asked}) when Wikidata did not answer (none is asked after it); ("", {"tried": [titles]}) when
    none names one. At most SUBJECT_PAGES_MAX are asked."""
    tried: list[str] = []
    for candidate in candidates:
        title = _title(candidate)
        if not title or title.casefold() in {t.casefold() for t in tried}:
            continue
        if len(tried) >= SUBJECT_PAGES_MAX:
            break
        tried.append(title)
        found = subject_names(title)
        if found.get("qid"):
            return title, found
        if found.get("unchecked"):
            return "", {**found, "title": title}
    return "", {"tried": tried}


def _page_names(page: str, found: dict, places: tuple) -> tuple[list[str], list[str], list[str]]:
    """(the names, the naming parts and the non-English languages) the subject `page` gives its spec (`found`: its
    subject_names answer). A Wikidata name that is a short start of another of its names (truncation: the label
    "Baia" of the page "Baiae") is none of them: the page itself always is."""
    native = found.get("native") or []
    every = [n for n in [found.get("label", ""), page, *[t for t, _ in native]] if n]
    names = list(dict.fromkeys(n for n in every if n == page or not truncation(n, every)))[:NAMES_MAX]
    parts = [p for p in found.get("parts") or [] if naming_part(p, setting_words(*places))][:PARTS_MAX]
    return names, parts, [lang for lang in dict.fromkeys(lang for _, lang in native) if lang != "en"]


def _page_derivation(page: str, found: dict, places: tuple, queries: list, languages: list) -> dict:
    """What a subject page put into a spec, so a page named later can take it out again (with_subject_page): its
    names and parts (searches), their keyword cores and stems (subject_keywords), and the languages it added."""
    names, parts, page_languages = _page_names(page, found, places)
    named = [*names, *parts]
    setting, proper = setting_words(*places), proper_words(named, queries)
    cores = [keyword_core(n, setting, proper) for n in named]
    keywords = [k for c in cores for k in (c, stem(c)) if k] + [_norm(n) for n in named[:1]]
    return {"names": named, "keywords": list(dict.fromkeys(keywords)),
            "languages": [lang for lang in page_languages if lang not in languages]}


def _named_spec(spec: dict, page: str, found: dict, places: tuple, city: str) -> dict:
    """`spec` with the searches and title keywords of the subject `page` names (`found`: its subject_names answer).
    What the page put in is recorded ("subject_derived": _page_derivation)."""
    names, parts, languages = _page_names(page, found, places)
    queries: dict[str, str] = {}
    for q in [*names, *parts[:PARTS_SEARCHED], *spec.get("queries", [])]:
        q = " ".join(str(q or "").split())
        # never searched bare; a page's own name is never one (Ur, whose native name is "Urim")
        if q and (q.casefold() == str(page or "").casefold() or not truncation(q, names)):
            queries.setdefault(q.casefold(), q)
    # Without a page, the subject's bare name (the first search) names it for its keywords, never a display title
    named = [*names, *parts] or list(queries.values())[:1]
    out = {**spec, "queries": list(queries.values()),
           "keywords": subject_keywords(spec.get("keywords") or [], named, setting_words(*places),
                                        queries=list(spec.get("queries") or []), town=town_words(city, places))}
    for stale in ("names_unchecked", "subject_unresolved", "subject_derived"):
        out.pop(stale, None)
    if found.get("unchecked"):
        out["names_unchecked"] = found["unchecked"]
    if page:
        out["subject_derived"] = _page_derivation(page, found, places, list(spec.get("queries") or []),
                                                  list(spec.get("languages") or []))
    if languages:
        out["languages"] = list(dict.fromkeys([*spec.get("languages", []), *languages]))[:4]
    return structured_spec(out, wikipedia_title=page)


def new_topic_spec(spec: dict, wikipedia_title: str = "", places: tuple = (), city: str = "",
                   candidates=(), unasked: str = "") -> dict:
    """A new topic's photo search spec (an approved proposal, a topic added by title): its searches start with the
    subject's bare name and its native and official names (subject_names), then the searches proposed; its title
    keywords are subject_keywords of those names in its `places` (city, region, country), its own town `city`
    allowed (town_words); its languages are the native names' (query_plan then searches the item's label in them
    too). When Wikidata did not answer, the spec says so ("names_unchecked": the reason), so the topic can be
    re-specced. Then structured_spec: the shot plan, from the bare name, and the page title.

    `wikipedia_title` is a page the subject is known by (a topic added by its title). Otherwise the page is the
    first of `candidates` that is an exact page (subject_page; an approved proposal's cited pages and its own
    searches, rc87). When none is, nothing is taken for the page: the spec says so ("subject_unresolved") and the
    fetch is held until the operator names the page (/photos N subject). When Wikidata did not answer, the candidate
    asked is the page, verified when the photos are fetched (require_identity).

    `unasked`: why Wikidata is not asked at all (a batch that stopped asking after a refusal, or ran out of time). The
    spec is then the one an unanswered lookup gives: the page, or the first candidate, with "names_unchecked"."""
    page = _title(wikipedia_title)
    if unasked and (first := page or next((t for c in candidates if (t := _title(c))), "")):
        return _named_spec(spec, first, {"unchecked": unasked}, places, city)
    if page:
        return _named_spec(spec, page, subject_names(page), places, city)
    page, found = subject_page(candidates)
    if not page and found.get("unchecked"):
        page = found["title"]
    out = _named_spec(spec, page, found, places, city)
    if not page:
        tried = "; ".join(found.get("tried") or []) or "none given"
        out["subject_unresolved"] = f"no exact English Wikipedia page among: {tried}"
    return out


def with_subject_page(spec: dict, page: str, found: dict, places: tuple = (), city: str = "",
                      previous: dict | None = None) -> dict:
    """`spec` with the subject page the operator named (/photos N subject, rc87): `found` is that page's
    subject_names answer, and must name one item; the page is stored as Wikipedia writes it when Wikidata normalised
    it. Everything the earlier page put in leaves the spec (review R1: a wrong page that was a real item kept its
    native name searched, as a keyword and its language): its names and parts leave the searches, their keyword cores
    and stems the keywords, the languages it added the languages. They are the spec's record ("subject_derived");
    a spec written before the record is read from `previous`, the earlier page's subject_names answer (asked before
    the topic store is locked), else its title alone. The title keywords are derived again (subject_keywords keeps
    only those that name the subject); a shot plan drawn from the earlier first search is drawn again from the new
    one; a curated QID gives way to the page."""
    if not found.get("qid"):
        raise ValueError("The page names no Wikidata item")
    old_page, old_first = _title(spec.get("wikidata_title")), _title((spec.get("queries") or [""])[0])
    derived = spec.get("subject_derived")
    if not isinstance(derived, dict):
        derived = _page_derivation(old_page, previous if (previous or {}).get("qid") else {}, places,
                                   list(spec.get("queries") or []), []) if old_page else {}
    names = {_title(n).casefold() for n in [old_page, *(derived.get("names") or [])] if _title(n)}
    keys = {_norm(k) for k in derived.get("keywords") or []}
    languages = set(derived.get("languages") or [])
    stale = ("wikidata_title", "qid", "subject_unresolved", "names_unchecked", "subject_derived", "languages")
    base = {k: v for k, v in spec.items() if k not in stale}
    base["queries"] = [q for q in spec.get("queries") or [] if _title(q).casefold() not in names]
    base["keywords"] = [k for k in spec.get("keywords") or [] if _norm(k) not in keys]
    kept = [lang for lang in spec.get("languages") or [] if lang not in languages]
    if kept:
        base["languages"] = kept
    shots = spec.get("shot_queries") or []
    if shots and old_first and all(str(s.get("query", "")).startswith(old_first + " ") for s in shots):
        base.pop("shot_queries")
    return _named_spec(base, _title(found.get("page") or page), found, places, city)
