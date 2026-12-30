"""
src/free_evidence.py
====================
Evidence for fact sheets at no cost: the topic's Wikipedia article (free MediaWiki API, plain-text
extract) plus a few of the external pages that article cites, fetched directly. Quotes are the
article's and the pages' own sentences that carry numbers, dates or the topic's key words.

Wikipedia counts as a tier-2 source. A page the article cites is evidence a quote can rest on, but it
inherits tier 3 and never corroborates (QF-40): whoever edits the article chooses its links, so the article
and a page it cites are one source. Each quote records its fetch path (fact_sheet.FETCH_*).
Security: pages are untrusted data. HTTPS only, size-capped, text extracted (no scripts run), and the
text is only ever quoted as evidence, never followed as instructions.
"""

import html
import logging
import re
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, List, NamedTuple, Optional, Tuple
from urllib.parse import quote, urlparse

import requests

from . import commons, config, sentence_ends, url_guard
from .commons import PLAIN_HEADERS

log = logging.getLogger(__name__)

# Fetch paths, as the fact sheet records them (fact_sheet.FETCH_*; repeated here so this module stays light).
FETCH_WIKIPEDIA = "wikipedia"
FETCH_WIKIPEDIA_CITED = "wikipedia_cited"
FETCH_OPENALEX = "openalex"
FETCH_DECLARED = "declared"

WIKI_API = "https://en.wikipedia.org/w/api.php"
MAX_PAGE_BYTES = 2_000_000
MAX_REFERENCES = 6
# doc-S2: the documentary's deep sheet reads further: more cited pages, more sentences of each (fact_sheet.build,
# deep=True). The Reel's research keeps the limits above.
DEEP_MAX_REFERENCES = 12
DEEP_PER_ARTICLE = 120
DEEP_PER_PAGE = 12
SKIP_HOSTS = ("wikipedia.org", "wikimedia.org", "archive.org", "worldcat.org",
              "google.com", "books.google", "youtube.com", "facebook.com", "twitter.com", "x.com",
              "toolforge.org", "bnf.fr", "idref.fr", "viaf.org", "loc.gov/authorities", "d-nb.info", "openstreetmap.org",
              "geonames.org", "isni.org", "catalogue.", "id.loc.gov", "kb.nl", "nla.gov.au/anbd")  # catalogues, maps, IDs


def _get(url: str, params: Optional[dict] = None, timeout: float = 20) -> requests.Response:
    """A Wikipedia API call through the shared Wikimedia client (src/commons._get): the contact User-Agent, maxlag,
    Retry-After and the query-service-lag re-ask, one request at a time."""
    return commons._get(url, params=params, timeout=timeout, max_wait=30)


class SearchUnanswered(RuntimeError):
    """Wikipedia's search did not answer for the subject's own article (too busy, no network): whether there is one is
    not known, which is never "nothing found". fact_sheet.ensure and the nightly pass leave the topic for later."""


WIKIPEDIA = "en.wikipedia.org"
_waited_at: float | None = None   # time.monotonic() of this process's last wait for that search
WAIT_AGAIN_SECONDS = 6 * 3600   # so one run, or one night, waits once, however many topics it asks about


def subject_article(query: str) -> str | None:
    """find_article for the subject itself. While the search is too busy its rest (commons.SEARCH_BUSY_REST, 10 minutes)
    is waited out once, and it is asked again; still no answer raises SearchUnanswered."""
    global _waited_at
    try:
        return find_article(query, required=True)
    except SearchUnanswered:
        rest = commons.search_rest_seconds(WIKIPEDIA)
        if not rest or (_waited_at is not None and time.monotonic() - _waited_at < WAIT_AGAIN_SECONDS):
            raise
        _waited_at = time.monotonic()
        log.info("Wikipedia's search is too busy; asked again for %r in %d s.", query, rest)
        time.sleep(rest + 1)
        return find_article(query, required=True)


def find_article(query: str, required: bool = False) -> Optional[str]:
    """The first article Wikipedia's search finds, or None: also when the search does not answer (it was too busy on 25
    December 2026), so research goes on without that article; `required`: then SearchUnanswered. A 429 always goes
    through: the topic waits (rc89)."""
    try:
        data = _get(WIKI_API, {"action": "query", "list": "search", "srsearch": query, "srlimit": 3,
                               "format": "json"}).json()
    except commons.RateLimited:
        raise
    except requests.RequestException as e:
        if required:
            raise SearchUnanswered(f"Wikipedia's search did not answer for {query!r}: {e}") from e
        log.warning("Wikipedia's search did not answer for %r (%s); going on without an article for it.", query, e)
        return None
    hits = data.get("query", {}).get("search", [])
    return hits[0]["title"] if hits else None


def article(title: str) -> Tuple[str, str, List[str]]:
    """(url, plain text, external reference URLs) for a Wikipedia article."""
    data = _get(WIKI_API, {"action": "query", "prop": "extracts|extlinks", "explaintext": 1, "titles": title,
                           "ellimit": 100, "format": "json", "redirects": 1}).json()
    page = next(iter(data.get("query", {}).get("pages", {}).values()), {})
    url = f"https://en.wikipedia.org/wiki/{page.get('title', title).replace(' ', '_')}"
    links = [l.get("*") or l.get("url") for l in page.get("extlinks", []) if (l.get("*") or l.get("url"))]
    return url, page.get("extract", ""), links


def _html(ctype: str) -> bool:
    return "html" in (ctype or "").lower()


PAGE_SECONDS = 60   # one page in all: a server that sends a byte now and then passes every single read's timeout


def page_text(url: str) -> str | None:
    """_page_text, given up after PAGE_SECONDS in all (None, as a page that cannot be fetched). The read left behind
    ends itself at its next piece of the page."""
    got: list[str | None] = []
    until = time.monotonic() + PAGE_SECONDS
    reader = threading.Thread(target=lambda: got.append(_page_text(url, until)), name="cited-page", daemon=True)
    reader.start()
    reader.join(PAGE_SECONDS)
    if reader.is_alive():
        log.info("Cited page not used: it took longer than %d s.", PAGE_SECONDS)
        return None
    return got[0] if got else None


def _page_text(url: str, until: float) -> Optional[str]:
    """Visible text of a page (HTTPS only, size-capped). None if it can't be fetched as HTML.

    The URL comes from an article's external links, i.e. from whoever edited it (QF-44): redirects are followed by
    hand and every hop must be HTTPS to a public host (src/url_guard: no private, loopback or link-local address, no
    local name). A HEAD first turns away what says it is not a page before its body is asked for."""
    headers = dict(PLAIN_HEADERS)   # a cited page: no contact

    def head_of(link: str, **kw):   # a Wikimedia host only through the shared 429 hold (rc89): a GET, left unread
        request = commons.get if commons.is_wikimedia(urlparse(link).hostname or "") else requests.head
        # Keep the connection until follow has checked the peer, including for a bodyless HEAD.
        return request(link, stream=True, **kw)
    try:
        head = url_guard.follow(url, head_of, headers=headers, timeout=20)
        kind = head.headers.get("Content-Type") if head.status_code == 200 else ""
        head.close()   # a Wikimedia one is a GET whose body is left unread
        if kind and not _html(kind):
            return None
        with url_guard.follow(url, commons.get, headers=headers, timeout=20, stream=True) as r:
            if r.status_code != 200 or not _html(r.headers.get("Content-Type", "")):
                return None
            body = b""
            for chunk in r.iter_content(65536):
                body += chunk
                if len(body) > MAX_PAGE_BYTES or time.monotonic() > until:
                    break
    except url_guard.RefusedURL as e:
        log.info("Cited page not fetched: %s", e)
        return None
    except requests.RequestException:
        return None
    text = body.decode("utf-8", errors="replace")
    text = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


_BREAK = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])")


def sentences(text: str) -> List[str]:
    text = re.sub(r"=+ [^=]+ =+", " ", text)  # Wikipedia section headings
    return [s.strip() for s in sentence_ends.split(text, _BREAK) if 30 <= len(s.strip()) <= 500]


STOPWORDS = {"the", "and", "with", "from", "that", "this", "into", "over", "were", "what", "when", "which", "their"}


def _topic_words(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 3 and w not in STOPWORDS}


# Words of a topic's points that every page says: they ask for nothing (review: "more" with "than" took a good
# sentence's place).
EVERYDAY = frozenset(
    "about above across after again against almost along already also although always among another anyone anything "
    "around away back because been before began behind being below best better between both came cannot come could "
    "does doing done down during each early either else enough even ever every find first found gave gone good "
    "great half have having here hers highly himself however instead itself just kept known large largest last late "
    "later least left less like little long made main make many might more most much must near nearly never next "
    "none nothing often once only other others ours part people perhaps place probably quite rather really said "
    "same second seen several shall show shown shows since small some something still such take taken than their "
    "them then there these they thing things third this those though three through time today together told took "
    "toward under until upon used uses very want well went whether while whole whose will within without work would "
    "year years your".split())
# A sentence that answers the one before it: "This story is false." belongs to the myth it follows.
_ANSWERS = re.compile(r"(?:This|That|These|Those|It|However|But|Yet|In fact|Actually)\b")


def _asked(topic: dict, terms: list[str]) -> set[str]:
    """What the topic asks: the words, names and years of its title, opening question and points to check, without the
    subject's own (every sentence of its article says those). The points may be wrong: they only say where to look."""
    said = " ".join(str(x) for x in (topic.get("title"), topic.get("hook"), *(topic.get("key_facts") or [])) if x)
    own = {w for t in terms for w in _asked_words(t)}
    return _asked_words(said) - own


def _asked_words(text: str) -> set[str]:
    folded = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().casefold()
    return {w[:6] for w in re.findall(r"[a-z]{4,}|\b\d{3,4}\b", folded) if w not in STOPWORDS and w not in EVERYDAY}


class KeyFact(NamedTuple):
    """What a sentence must say to bear on one of the topic's key facts."""
    words: frozenset[str]     # its words, names and years, without the words of the topic's title
    names: frozenset[str]     # those of them that are a name or a year
    subject: frozenset[str]   # the words of the topic's title
    loaded: str = ""          # a file's actual claim, for a stricter check than finding related sentences


# What a key fact says that names nothing: the end of "20,000", and "century", which any page on the past says.
_NO_KEY_WORDS = frozenset({"000", "centur"})


def key_facts(topic: dict) -> list[KeyFact]:
    """The topic's key facts, the reason it is told, as words to look for (rc98). The record's own text is never
    evidence: it only says where to look, and a key fact no source states stays out of the sheet."""
    from .topic_store import LOADED
    from .topic_subject import title_terms
    subject = frozenset(w for t in title_terms(topic) for w in _asked_words(t))
    out = []
    for fact in topic.get("key_facts") or []:
        said = _asked_words(str(fact)) - subject - _NO_KEY_WORDS
        named = " ".join([w for w in str(fact).split()[1:] if any(c.isupper() for c in w)]
                         + re.findall(r"\b\d{3,4}\b", str(fact)))
        out.append(KeyFact(frozenset(said), frozenset(_asked_words(named) & said), subject,
                           str(fact) if topic.get(LOADED) else ""))
    return out


def bears_on(sentence: str, fact: KeyFact) -> set[str]:
    """The words of `fact` that `sentence` says, when they are enough to look at it for that fact: a name or a year of
    it with another word of it or of the subject, or three words in all. Empty otherwise: two ordinary words shared are
    chance (a guide's line on a chapel). Only a reason to read the sentence, never a proof."""
    said = _asked_words(sentence)
    found = said & fact.words
    n = len(found) + bool(said & fact.subject)
    return found if found and n >= 2 and (found & fact.names or n >= 3) else set()


_DENIES = re.compile(r"\b(?:not(?!\s+only\b)|never|no|nobody|neither|nor|none|without|cannot)\b|n['\u2019]t\b",
                     re.IGNORECASE)


def _denials(sentence: str) -> int:
    """0 when the sentence denies nothing, 1 when it denies, 2 when it does so more than once (not read)."""
    return min(2, len(_DENIES.findall(sentence)))


def _states_loaded(claim: str, statement: str, quotes: Sequence[str]) -> bool:
    """A match for a file must carry the claim itself, including its figures and qualifications. Require a single
    supporting passage in the evidence kept on the sheet. Two related sentences cannot supply each other's proof."""
    from . import claim_words, figures
    from .fact_sheet import numbers_in

    def backed(text: str, by: str) -> bool:
        return (_denials(text) == _denials(by) < 2 and claim_words.same_assertion(text, by)
                and not claim_words.adds(text, [by]) and not figures.truth_faults(text, [by]))

    return (numbers_in(claim) == numbers_in(statement) and backed(claim, statement)
            and any(backed(statement, q[:600]) for q in quotes))


def states(statement: str, quotes: Sequence[str], fact: KeyFact) -> bool:
    """Whether a statement may be named as this key fact: it bears on it, a quote it cites does too, and every word it
    shares with it is in those quotes. The record's own sentence, copied beside a quote about something else, is not it
    (review: such a copy became one of the story's best facts). Words alone take "the king never decreed it" for "the
    king decreed it": one of those quotes must deny when the statement does and only then; a double denial is not it."""
    if fact.loaded:
        return _states_loaded(fact.loaded, statement, quotes)
    shared = _asked_words(statement) & fact.words
    denials = _denials(statement)
    return (bool(bears_on(statement, fact)) and denials < 2
            and any(bears_on(q, fact) and _denials(q) == denials for q in quotes)
            and shared <= {w for q in quotes for w in _asked_words(q)})


KEY_FACT_QUOTES = 4   # quotes kept for one key fact when the evidence is cut, and named to the sheet's writer


def key_fact_sentences(said: Sequence[str], facts: Sequence[KeyFact], most: int,
                       pages: Sequence[str] | None = None) -> list[list[int]]:
    """For each key fact, where in `said` the sentences are that bear on it: at most `most`, the one that says most of
    it first (a word few sentences say counts most). `pages`: the page of each, and every page's best comes before any
    page's second, so that a second source is not passed over."""
    out = []
    for fact in facts:
        found = {i: words for i, s in enumerate(said) if (words := bears_on(s, fact))}
        often = Counter(w for words in found.values() for w in words)
        order = sorted(found, key=lambda i: (-sum(1 / often[w] ** 0.5 for w in found[i]), i))
        if pages is not None:
            seen: Counter[str] = Counter()
            turn = {}
            for i in order:
                turn[i] = seen[pages[i]]
                seen[pages[i]] += 1
            order.sort(key=lambda i: turn[i])
        out.append(order[:most])
    return out


def _in_turn(places: list[list[int]]) -> list[int]:
    """The first of every key fact, then the second of every one, and so on, each place once."""
    longest = max(map(len, places), default=0)
    return list(dict.fromkeys(i for turn in range(longest) for at in places for i in at[turn:turn + 1]))


def within(quotes: list[dict[str, Any]], limit: int, facts: Sequence[KeyFact]) -> list[dict[str, Any]]:
    """At most `limit` quotes, in their order: those that bear on a key fact first, then the first others. Cut from the
    end alone, the pages read last lost their quotes, whatever they said."""
    if len(quotes) <= limit:
        return quotes
    best = key_fact_sentences([q["quote"] for q in quotes], facts, KEY_FACT_QUOTES, [q["url"] for q in quotes])
    first = _in_turn(best)
    kept = list(dict.fromkeys([*first, *range(len(quotes))]))[:limit]
    return [quotes[i] for i in sorted(kept)]


def choose(said: list[str], usual: Callable[[str], bool], asked: set[str], limit: int,
           facts: Sequence[KeyFact] = ()) -> list[str]:
    """At most `limit` sentences of a page, in its own order. First the two that say most of each key fact (`facts`,
    rc98: the words of all of them together let one fact take every place). Then up to half are those that say most of
    what the topic asks, each with the answer that follows it, the rest its first ones. There only `usual` sentences (a
    figure, a word of the subject) are asked for: a cited guide's line about a chapel is no fact of the sphinx beside
    it. Read from the top only, the article on the Great Sphinx was used up before its section on the nose, and an
    episode on who broke the nose never met the two best known witnesses (production, 2026-12-26). A word most of the
    page says counts little, one it says once counts most."""
    words = [_asked_words(s) & asked for s in said]
    often = Counter(w for found in words for w in found)
    worth = [sum(1 / often[w] ** 0.5 for w in found) if len(found) > 1 and usual(s) else 0.0
             for s, found in zip(said, words, strict=True)]
    kept: set[int] = set()
    for i in _in_turn(key_fact_sentences(said, facts, 2)):
        answer = {i + 1} if i + 1 < len(said) and _ANSWERS.match(said[i + 1]) else set()
        if len(kept | {i} | answer) <= limit:
            kept |= {i} | answer
    for i in sorted((i for i, w in enumerate(worth) if w), key=lambda i: (-worth[i], i)):
        answer = {i + 1} if i + 1 < len(said) and _ANSWERS.match(said[i + 1]) else set()
        if len(kept | {i} | answer) <= limit // 2:
            kept |= {i} | answer
    for i, sentence in enumerate(said):
        if len(kept) >= limit:
            break
        if usual(sentence):
            kept.add(i)
    return [said[i] for i in sorted(kept)]


OPENALEX_WORKS = "https://api.openalex.org/works"
OPENALEX_MAX_WAIT = 90   # seconds a process waits out a refusal, once in its life
_openalex_held_until: datetime | None = None   # when this process's own hold on OpenAlex ends
_openalex_waited = False   # this process has waited out its one refusal
# One hold for every process of the host, as Wikimedia's is (commons.share_holds): asset_pipeline.register_holds gives
# a store and a reader of the hold's end.
_openalex_store: Callable[[datetime], None] | None = None
_openalex_reader: Callable[[], datetime | None] | None = None


def share_openalex_hold(store: Callable[[datetime], None], reader: Callable[[], datetime | None]) -> None:
    global _openalex_store, _openalex_reader
    _openalex_store, _openalex_reader = store, reader


def openalex_held() -> datetime | None:
    """When the hold on OpenAlex ends, this process's or one another process met; None when there is none."""
    ends = [_openalex_held_until]
    if _openalex_reader is not None:
        try:
            ends.append(_openalex_reader())
        except Exception as e:  # noqa: BLE001 - this process's own hold still applies
            log.warning("The shared OpenAlex hold could not be read: %s", e)
    return max((end for end in ends if end is not None and end > datetime.now(UTC)), default=None)


def _hold_openalex(seconds: int) -> None:
    """OpenAlex is asked nothing for `seconds`, by any process of this host."""
    global _openalex_held_until
    _openalex_held_until = datetime.now(UTC) + timedelta(seconds=seconds)
    if _openalex_store is not None:
        try:
            _openalex_store(_openalex_held_until)
        except Exception as e:  # noqa: BLE001 - this process still holds it
            log.warning("The OpenAlex hold could not be shared: %s", e)


def _openalex_wait(r: requests.Response) -> int | None:
    """The wait a refusal asks for, in seconds: its Retry-After, or the `retryAfter` its answer carries (24 December
    2026: HTTP 429, "Anonymous search is temporarily rate-limited ... Please retry in 34s"); None when it names none."""
    asked: object = r.headers.get("Retry-After", "")
    if not str(asked).strip().isdigit():
        try:
            answer = r.json()
            asked = answer.get("retryAfter") if isinstance(answer, dict) else None
        except ValueError:
            asked = None
    text = str(asked if asked is not None else "").strip()
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 9 else None


def openalex_works(url: str) -> list[dict]:
    """The works OpenAlex lists at `url` (OPENALEX_WORKS with a search or a filter); [] when it does not answer, which
    is logged. Every question to OpenAlex goes through here.

    A refusal for load (429, 503) holds OpenAlex for every process of this host (share_openalex_hold): for the wait it
    names, when that is at most OPENALEX_MAX_WAIT and this process has not waited before, and it is then asked once
    more; otherwise, or refused again, for commons.hold_seconds (its wait, at least 10 minutes, at most 24 hours).
    Bound: a process waits once in its life, so OpenAlex can add at most 107 seconds to it in all (two answers of 8
    seconds and a wait of 91), however many questions it has; any later refusal costs one answer and no wait."""
    global _openalex_waited
    if held := openalex_held():
        log.info("OpenAlex not asked: it asked us to slow down, until %s UTC.", held.strftime("%d %b %H:%M:%S"))
        return []
    headers = dict(PLAIN_HEADERS)   # no contact: OpenAlex does not require one
    r = requests.get(url, headers=headers, timeout=8)
    if r.status_code in (429, 503):
        wait = _openalex_wait(r)
        if wait is not None and wait <= OPENALEX_MAX_WAIT and not _openalex_waited:
            _openalex_waited = True
            log.info("OpenAlex refused a search (HTTP %d); asked once more after the %d s it named.", r.status_code,
                     wait)
            _hold_openalex(wait)
            time.sleep(wait + 1)
            if openalex_held():   # another process met a longer one meanwhile
                return []
            r = requests.get(url, headers=headers, timeout=8)
    if r.status_code in (429, 503):
        hold = commons.hold_seconds(_openalex_wait(r) or "", "OpenAlex")
        _hold_openalex(hold)
        log.warning("OpenAlex refused a search (HTTP %d): no scholarly evidence from it, and nothing more is asked of "
                    "it for %d s.", r.status_code, hold)
        return []
    if r.status_code != 200:
        log.warning("OpenAlex answered HTTP %d: no scholarly evidence from it.", r.status_code)
        return []
    return r.json().get("results", [])


def fetch_openalex_scholarly_evidence(query: str, max_works: int = 3) -> Tuple[List[dict], List[dict]]:
    """Abstract sentences from scholarly works about the topic (open OpenAlex API).

    A work counts as tier-1 evidence only when OpenAlex lists it as an article or review in a
    journal; other venues (trade magazines, repositories, preprints) are tier 3 and never
    labelled peer-reviewed. Works that share no meaningful word with the topic are skipped:
    search relevance alone returns unrelated papers."""
    return _openalex_quotes(f"{OPENALEX_WORKS}?search={quote(query)}&per-page={max_works}", _topic_words(query), 3)


def _openalex_quotes(url: str, wanted: set, per_work: int) -> tuple[list[dict], list[dict]]:
    """(quotes, sources) from the works OpenAlex lists at `url` (openalex_works), their abstracts' first `per_work`
    sentences."""
    quotes, sources = [], []
    try:
        for w in openalex_works(url):
            title = w.get("title") or ""
            doi = w.get("doi") or ""
            abstract_inverted = w.get("abstract_inverted_index") or {}
            word_pos = sorted((p, word) for word, positions in abstract_inverted.items() for p in positions)
            abstract_text = " ".join(word for _, word in word_pos)
            if not doi or not abstract_text or not (wanted & _topic_words(title + " " + abstract_text)):
                continue
            venue = ((w.get("primary_location") or {}).get("source") or {})
            journal = w.get("type") in ("article", "review") and venue.get("type") == "journal"
            label = (f"Peer-reviewed journal article ({venue.get('display_name')}): {title}" if journal
                     else f"Scholarly work: {title}")
            sents = [s.strip() for s in sentence_ends.split(abstract_text) if len(s.strip()) >= 30]
            for s in sents[:per_work]:
                quotes.append({"url": doi, "title": label, "quote": s, "tier": 1 if journal else 3,
                               "fetch": FETCH_OPENALEX})
            sources.append({"title": label, "url": doi})
    except Exception as e:
        log.warning("OpenAlex scholarly evidence lookup failed: %s", e)
    return quotes, sources


def _stored_page(topic: dict) -> str:
    """The Wikipedia page the topic's photo search names as its subject (`wikidata_title`), "" without one or when it
    has no text (a page renamed or gone). A page that could not be read raises SearchUnanswered, as an unanswered search
    does: the topic waits, it is not set aside. A 429 goes through."""
    from .topic_store import read_queries
    spec = read_queries(config.TOPICS_DIR / "image_queries.json").get(topic.get("id"))
    page = str(spec.get("wikidata_title") or "").strip() if isinstance(spec, dict) else ""
    if not page:
        return ""
    try:
        return page if article(page)[1].strip() else ""
    except commons.RateLimited:
        raise
    except requests.RequestException as e:
        raise SearchUnanswered(f"Wikipedia did not answer for the page {page!r}: {e}") from e


def _subject_articles(topic: dict) -> list[str]:
    """The subject's Wikipedia articles: those the topic's own sources link, else the page stored with its photo
    search (rc92: the words "The Iron Maiden" find the band), else the search for its title's subject
    (topic_subject.subject_query) when the hit is about the subject. Never the place's article: dev #62 searched the
    location ("Gallo-Roman Museum of Tongeren") and wrote about the museum."""
    from . import topic_subject
    own = [t for t in (topic_subject.wikipedia_title(str((s or {}).get("url") or ""))
                       for s in topic.get("sources") or []) if t]
    if own:
        return list(dict.fromkeys(own))
    if page := _stored_page(topic):
        return [page]
    hit = subject_article(topic_subject.subject_query(topic))
    return [hit] if hit and topic_subject.is_subject_title(hit, topic) else []


def declared_quotes(topic: dict, terms: list[str], per_page: int = 12) -> tuple[list[dict], list[dict]]:
    """rc92: (quotes, sources) from the pages the topic itself names as its sources. The bank requires one, and the
    research never opened it unless it was a Wikipedia article. A page counts at its own site's tier (it was chosen
    for the topic, not by a Wikipedia article's editor) and gives only its sentences that name the subject
    (topic_subject.naming_test) or bear on one of the topic's key facts (rc98, the two best for each: the page was
    declared for them, and a topic on a map's error was refused the page with the decree that ended it, which does not
    say "map"). A guide to a district also counts its other sights and its parking price, and those became tier 1 facts
    "about" the subject. A DOI is asked of OpenAlex, which knows its journal and has the abstract
    (publishers' own pages refuse readers). Wikipedia articles and UNESCO list records are read elsewhere
    (_subject_articles, fact_sheet._unesco_evidence). One page at a time through page_text and its address guard."""
    from .topic_subject import naming_test, wikipedia_title
    names = naming_test(topic)
    asked = _asked(topic, terms)
    facts = key_facts(topic)
    picked: list[dict] = []
    sources: list[dict] = []

    def on_topic(said: list[str]) -> list[str]:
        best = {i for fact, places in zip(facts, key_fact_sentences(said, facts, 2), strict=True) for i in places
                if len(bears_on(said[i], fact)) > 1}   # without the subject's name, two words of the fact itself
        return [s for i, s in enumerate(said) if i in best or names(s)]
    for source in topic.get("sources") or []:
        url = str((source or {}).get("url") or "")
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or wikipedia_title(url) or (
                host == "whc.unesco.org" and re.search(r"/list/\d+", parsed.path)):
            continue
        if host in ("doi.org", "dx.doi.org"):
            work = f"{OPENALEX_WORKS}?filter=doi:{quote(parsed.path.strip('/'), safe='/.')}&per-page=1"
            found, works = _openalex_quotes(work, set(terms), per_page)
            told = set(on_topic([q["quote"] for q in found]))
            found = [q for q in found if q["quote"] in told]
            picked += found
            sources += works if found else []
            continue
        body = page_text(url)
        said = on_topic(sentences(body or ""))
        if not said:
            log.info("Declared source of %s not used: %s.", topic.get("id"),
                     "no sentence of it names the subject or bears on a key fact" if body
                     else "it could not be read as a page")
            continue
        title = str(source.get("title") or host)
        picked += [{"url": url, "title": title, "quote": s, "fetch": FETCH_DECLARED}
                   for s in choose(said, lambda _s: True, asked, per_page, facts)]
        sources.append({"title": title, "url": url})
    return picked, sources


def quotes_for(topic: dict, terms: list[str], max_quotes: int = 90, max_references: int = MAX_REFERENCES,
               per_article: int = 45, per_page: int = 8) -> tuple[list[dict], list[dict]]:
    """([{"url", "title", "quote"}], [{"title", "url"}]): evidence sentences and the sources they came from.

    Subject first (batch 2026-12-09 L2): the subject's articles (_subject_articles) give every sentence with a number
    or a subject word (`terms`: topic_subject.subject_terms), and the pages they cite are fetched. The place's article
    (the location's name) is read only for where the subject is: a sentence of it is quoted only when it says a
    subject word, and its links are never followed. At most `per_article` sentences of each article, `per_page` of
    each of `max_references` cited pages (the deep sheet passes the DEEP_* limits)."""
    loc = topic.get("location", {})
    titles = _subject_articles(topic)
    subject_count = len(titles)
    place = find_article(loc["name"]) if loc.get("name") else None
    if place and place not in titles:
        titles.append(place)
    declared, declared_sources = declared_quotes(topic, terms)
    facts = key_facts(topic)
    if not titles:
        return within(declared, max_quotes, facts), declared_sources
    from .topic_subject import distinctive_terms, mentioned
    asked = _asked(topic, terms)
    own = distinctive_terms(topic)   # what the place's page must say: never the "Roman" of "Gallo-Roman Museum"

    def says_subject(sentence: str, place_page: bool = False) -> bool:
        return bool(mentioned(sentence, own if place_page else terms))
    picked: List[dict] = list(declared)   # first: the topic's own sources are never cut off by max_quotes
    sources: List[dict] = list(declared_sources)
    links: List[str] = []

    def take(src_url: str, src_title: str, body: str, limit: int) -> int:
        chosen = choose(sentences(body), lambda s: bool(re.search(r"\d", s)) or says_subject(s), asked, limit, facts)
        for s in chosen:   # reached through the article's links: tier 3 whatever its host, never a second site
            picked.append({"url": src_url, "title": src_title, "quote": s, "tier": 3, "fetch": FETCH_WIKIPEDIA_CITED})
        return len(chosen)

    # Ingest peer-reviewed scholarly evidence from OpenAlex
    from .topic_subject import subject_query
    scholarly_quotes, scholarly_sources = fetch_openalex_scholarly_evidence(subject_query(topic), max_works=3)
    if scholarly_quotes:
        picked.extend(scholarly_quotes)
        sources.extend(scholarly_sources)

    for idx, title in enumerate(titles):
        url, text, refs = article(title)
        subject = idx < subject_count   # the place's article: only its sentences that say a subject word
        if subject:
            chosen = choose(sentences(text), lambda s: says_subject(s) or bool(re.search(r"\d", s)), asked, per_article,
                            facts)
        else:
            chosen = [s for s in sentences(text) if says_subject(s, place_page=True)][:per_article]
        picked += [{"url": url, "title": f"Wikipedia: {title}", "quote": s, "fetch": FETCH_WIKIPEDIA} for s in chosen]
        if chosen or subject:
            sources.append({"title": f"Wikipedia: {title}", "url": url})
        if subject:
            links += refs
    fetched = 0
    for link in links:
        host = (urlparse(link).hostname or "").lower()
        if fetched >= max_references or any(h in host for h in SKIP_HOSTS):
            continue
        body = page_text(link)
        if not body:
            continue
        if take(link, host, body, per_page):
            sources.append({"title": host, "url": link})
            fetched += 1
    log.info("Free evidence for %s: %d quotes (including %d scholarly) from Wikipedia + %d cited pages.",
             topic.get("id"), len(picked), len(scholarly_quotes), fetched)
    return within(picked, max_quotes, facts), sources
