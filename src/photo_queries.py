"""Structured shot searches anchored to an explicitly selected Wikidata item."""

import json
import re
from pathlib import Path

import requests

from . import commons

SHOT_TYPES = {"wide", "interior", "detail", "people-scale", "archival"}
WIKIDATA_API = "https://www.wikidata.org/w/api.php"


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
            **({"ids": qid} if qid else {"sites": "enwiki", "titles": title, "normalize": "1"})}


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
    if anchor.get("category"):
        anchored.append(f"incategory:{quoted(anchor['category'])}")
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
                         "Use /photos N upload to supply photos")


# ------------------------------------------------------------------------- a new topic's names and title keywords
# Batch 12-09 (L5): a proposed topic's searches were narrow ("Roman dodecahedron Tongeren ...", which missed the
# subject) and its title keywords generic ("roman", "bronze": any Roman buckle or spur in the Met's open access
# answered). A keyword admits every file whose title (a museum's: title or description) contains it
# (commons.candidates, museum_sources.search_all), so it must name the subject, never its kind.
KEYWORD_RULE = ("a title keyword names the subject: it is words of the subject's own names (its Wikidata English "
                "label, its English Wikipedia page title, its native and official names) and carries at least one "
                "word that is not generic (GENERIC_WORDS) and has four letters or more (two or more characters in a "
                "script written without spaces); a word of its kind, culture, period, material or setting alone "
                "admits other subjects' files")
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


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", commons.normalize(text or ""))


def _unspaced(word: str) -> bool:
    """A word of a script written without spaces (CJK, kana, hangul): one word is a whole name."""
    return any(ord(ch) >= 0x2E80 for ch in word)


def setting_words(*places: str) -> frozenset:
    """The words of the places a subject stands in (its city, region, country): generic for that subject, since
    they name every other file of the place ("Great Wall of China" is not "china")."""
    return frozenset(w for place in places for w in _words(place))


def specific_keyword(keyword: str, setting: frozenset = frozenset()) -> bool:
    """Whether `keyword` names one subject (KEYWORD_RULE): it carries a word that is neither generic nor a word of
    the subject's `setting`, of four letters or more unless the keyword is a phrase ("qin emperor"; "qin" alone is
    in too many other titles), or two or more characters of a script written without spaces."""
    words, generic = _words(keyword), GENERIC_WORDS | setting
    return any((len(w) >= 2) if _unspaced(w) else (w not in generic and (len(w) >= 4 or len(words) > 1))
               for w in words)


def keyword_core(name: str, setting: frozenset = frozenset()) -> str:
    """A name without the generic and setting words at its ends, as far as it still names one subject ("Mausoleum
    of Qin Shi Huang" -> "qin shi huang", "Mausoleum of the First Qin Emperor" -> "qin emperor"), else the whole name
    when it names one ("Great Wall of China" in China; "Pompeii" in Pompeii); "" when nothing does."""
    words, generic = _words(name), GENERIC_WORDS | setting
    lead = next((i for i, w in enumerate(words) if w not in generic), len(words))
    tail = next((i for i in range(len(words), 0, -1) if words[i - 1] not in generic), 0)
    for a, b in ((lead, tail), (lead, len(words)), (0, tail)):
        core = " ".join(words[a:b])
        if core and specific_keyword(core, setting):
            return core
    return " ".join(words) if specific_keyword(name) else ""


def _within(phrase: str, text: str) -> bool:
    a, b = _words(phrase), _words(text)
    return bool(a) and any(b[i:i + len(a)] == a for i in range(len(b) - len(a) + 1))


def subject_keywords(proposed: list[str], names: list[str], setting: frozenset = frozenset()) -> list[str]:
    """The title keywords of a subject called `names`, standing in `setting` (setting_words), by KEYWORD_RULE: each
    name's core, and each `proposed` keyword that is words of a name and specific (or a whole name); a keyword that
    contains another adds nothing (the title test is a substring test) and is dropped. When every name is generic
    words ("Terracotta Army"): the first name, whole."""
    names = [n for n in names if _words(n)]
    whole = {" ".join(_words(n)) for n in names}
    found = [keyword_core(n, setting) for n in names] + [
        " ".join(_words(k)) for k in proposed or [] if any(_within(k, n) for n in names)
        and (specific_keyword(k, setting) or " ".join(_words(k)) in whole)]
    found = [k for k in dict.fromkeys(found) if k]
    if not found and names:
        found = [" ".join(_words(names[0]))]
    return [k for k in found if not any(o != k and o in k for o in found)]


def subject_names(title: str) -> dict:
    """The subject an English Wikipedia page is about, from Wikidata: {"qid", "label": its English label, "native":
    [(name, language)] from its native label (P1705) and official name (P1448)}; {} when the page names no one item
    (missing, a disambiguation page) or Wikidata did not answer. A redirect resolves (entity_request: normalize=1).
    English aliases are not names here: an alias can be a description ("Ancient computer")."""
    params = entity_request({"wikidata_title": title})
    if not params:
        return {}
    try:
        entity = _one_entity(commons._get(WIKIDATA_API, params=params, timeout=30, max_wait=30)
                             .json().get("entities", {}))
    except Exception:   # noqa: BLE001 - a name lookup never blocks adding a topic: its page title still names it
        return {}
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
    return {"qid": entity["id"], "label": label.strip(), "native": list(dict.fromkeys(native))}


def new_topic_spec(spec: dict, wikipedia_title: str = "", places: tuple = ()) -> dict:
    """A new topic's photo search spec (an approved proposal, a topic added by title): its searches start with the
    subject's bare name and its native and official names (subject_names), then the searches proposed; its title
    keywords are subject_keywords of those names in its `places` (city, region, country); its languages are the
    native names' (query_plan then searches the item's label in them too). Then structured_spec: the shot plan,
    from the bare name, and the page title."""
    page = " ".join(str(wikipedia_title or "").split())[:200]
    found = subject_names(page) if page else {}
    native = found.get("native") or []
    names = list(dict.fromkeys(n for n in [found.get("label", ""), page, *[t for t, _ in native]] if n))[:NAMES_MAX]
    queries: dict[str, str] = {}
    for q in [*names, *spec.get("queries", [])]:
        q = " ".join(str(q or "").split())
        if q:
            queries.setdefault(q.casefold(), q)
    out = {**spec, "queries": list(queries.values()),
           "keywords": subject_keywords(spec.get("keywords") or [], names, setting_words(*places))}
    languages = [lang for lang in dict.fromkeys(lang for _, lang in native) if lang != "en"]
    if languages:
        out["languages"] = list(dict.fromkeys([*spec.get("languages", []), *languages]))[:4]
    return structured_spec(out, wikipedia_title=page)
