"""Recorded image-rights bases; a generic PD label is not geographic clearance."""

import functools
import re
import threading
from datetime import UTC, datetime

CACHE_SIZE = 512   # lookups kept per cached function (as the lru_cache it replaces)


class LookupFailed(Exception):
    """A Wikimedia lookup that did not answer (a maxlag refusal, a timeout, a 5xx, an unreadable answer): unknown,
    which is never the same as "nothing recorded" (review RC-SOURCES R2-1)."""


def _cached_on_success(on_failure):
    """Cache a lookup's answers, never its failures: the decorated function raises LookupFailed on a failure, which
    the wrapper returns as `on_failure` uncached (so the next call asks again; a daemon never keeps a transient
    refusal until restart). `wrapper.strict` raises instead, for a caller that must tell the two apart; both share
    the cache, which `wrapper.cache_clear()` empties. Thread-safe like lru_cache (the daemon's command workers judge
    photos concurrently): a lock guards the check, the eviction and the insert, never the lookup itself, so two
    threads may ask the same key at once (as with lru_cache) and the cache never exceeds CACHE_SIZE."""
    def decorate(fn):
        cache: dict = {}
        lock = threading.Lock()
        missing = object()

        @functools.wraps(fn)
        def strict(*args, **kwargs):
            key = (args, tuple(sorted(kwargs.items())))
            with lock:
                value = cache.get(key, missing)
            if value is not missing:
                return value
            value = fn(*args, **kwargs)   # LookupFailed propagates and is never cached
            with lock:
                if key not in cache:
                    while len(cache) >= CACHE_SIZE:
                        cache.pop(next(iter(cache)))
                    cache[key] = value
            return value

        def cache_clear() -> None:
            with lock:
                cache.clear()

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return strict(*args, **kwargs)
            except LookupFailed:
                return on_failure
        wrapper.strict = strict            # type: ignore[attr-defined]
        wrapper.cache_clear = cache_clear  # type: ignore[attr-defined]
        wrapper.cache_len = lambda: len(cache)  # type: ignore[attr-defined]
        return wrapper
    return decorate


def public_domain(licence: str) -> bool:
    return bool(re.match(r"^(?:public domain|pd(?:\b|-))", licence.strip(), re.IGNORECASE))


def basis(kind: str, evidence: str, **details) -> dict:
    return {"kind": kind, "evidence": evidence, "checked_at": datetime.now(UTC).isoformat(), **details}


QID = re.compile(r"Q[1-9][0-9]*")


def p170_creators(claims) -> tuple[str, ...]:
    """Every creator in P170 statements, in order; "" for one that is unknown (a somevalue or novalue snak, or a
    value that is no item), which fails the life-term rule closed. Deprecated statements are left out."""
    out = []
    for claim in claims or []:
        if not isinstance(claim, dict) or claim.get("rank") == "deprecated":
            continue
        val = (claim.get("mainsnak") or {}).get("datavalue", {}).get("value")
        qid = str(val.get("id") or "") if isinstance(val, dict) else ""
        out.append(qid if QID.fullmatch(qid) else "")
    return tuple(out)


@_cached_on_success(on_failure=None)
def creator_qids_from_sdc(pageid: int | str, max_wait: int = 30) -> tuple[str, ...]:
    """Every creator in a Commons file's MediaInfo SDC (P170), as p170_creators; () when it records none; None when
    the lookup failed (never cached: the next call asks again)."""
    import requests

    from . import commons
    mid = f"M{pageid}" if not str(pageid).startswith("M") else str(pageid)
    params = {"action": "wbgetentities", "format": "json", "props": "claims",
              "ids": mid}   # maxlag: added by commons._get
    try:
        resp = commons._get(commons.API, params=params, timeout=30, max_wait=max_wait)
        entity = (resp.json() if hasattr(resp, "json") else resp).get("entities", {}).get(mid, {})
    except (requests.RequestException, ValueError, KeyError, AttributeError, OSError) as e:
        raise LookupFailed(f"Commons SDC lookup for {mid} failed ({e})") from e
    # Commons MediaInfo entities answer with "statements" (Wikidata items with "claims").
    return p170_creators((entity.get("statements") or entity.get("claims") or {}).get("P170", []))


def author_qids_from_meta(meta: dict, page: dict, strict: bool = False) -> tuple[str, ...]:
    """The file's authors' Wikidata QIDs ("" for an unknown one): a recorded QID, else every P170 creator (the page's
    preloaded statements, else its SDC), else every Wikidata link in the Artist field. Never the Credit field: it
    names a collection, a collector or a depicted person as often as the author (review RC-SOURCES S-1). An SDC
    lookup that failed is ("",): the file fails closed, never judged on its Artist links instead (R2-1); with
    `strict` it raises LookupFailed instead, for a caller that reports "could not check" (scripts/recheck_pd_bases)."""
    if not isinstance(meta, dict):
        meta = {}
    if not isinstance(page, dict):
        page = {}
    for key in ("author_qid", "creator_qid", "artist_qid"):
        val = str(meta.get(key) or page.get(key) or "").strip()
        if QID.fullmatch(val):
            return (val,)
    preloaded = p170_creators((page.get("statements") or {}).get("P170", []))
    if preloaded:
        return preloaded
    pageid = page.get("pageid")
    if pageid:
        lookup = creator_qids_from_sdc.strict if strict else creator_qids_from_sdc  # type: ignore[attr-defined]
        sdc = lookup(pageid)
        if sdc is None:
            return ("",)
        if sdc:
            return sdc
    artist = meta.get("Artist")
    artist_val = str(artist.get("value", "")) if isinstance(artist, dict) else ""
    links = re.findall(r"wikidata\.org/(?:wiki|entity)/(Q[1-9][0-9]*)", artist_val)
    links += re.findall(r"data-wikidata(?:-entity-id)?=[\"'](Q[1-9][0-9]*)[\"']", artist_val)
    return tuple(dict.fromkeys(links))


@_cached_on_success(on_failure=None)
def wikidata_author_death(author_qid: str, max_wait: int = 30) -> int | None:
    """Query Wikidata P570 (date of death) for an author item: the death year (negative for BCE), or None when it
    records none. A failed lookup is None too, uncached; `wikidata_author_death.strict` raises LookupFailed instead."""
    import requests

    from . import commons
    if not author_qid or not re.fullmatch(r"Q[1-9][0-9]*", author_qid):
        return None
    params = {"action": "wbgetentities", "format": "json", "props": "claims",
              "ids": author_qid}   # maxlag: added by commons._get
    try:
        resp = commons._get(commons.WIKIDATA_API, params=params, timeout=30, max_wait=max_wait)
        entity = (resp.json() if hasattr(resp, "json") else resp).get("entities", {}).get(author_qid, {})
    except (requests.RequestException, ValueError, KeyError, AttributeError, OSError) as e:
        raise LookupFailed(f"Wikidata lookup for {author_qid} failed ({e})") from e
    try:
        claims = [c for c in entity.get("claims", {}).get("P570", []) if c.get("rank") != "deprecated"]
        preferred = [c for c in claims if c.get("rank") == "preferred"]
        years = []
        for claim in preferred or claims:  # the preferred dates when there are any, else the normal ones
            value = claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})
            time_val = value.get("time")
            if not time_val or int(value.get("precision") or 0) < 9:
                continue  # a decade or century is no year of death (precision 9 = year)
            m = re.match(r"^([+-]?\d+)", str(time_val))
            if m:
                years.append(int(m.group(1)))
    except (ValueError, KeyError, AttributeError):
        return None   # an answer read as recording no usable year: refused, as before
    return max(years) if years else None  # disputed dates: the latest, so the work is protected longest


def judge_authors(author_qids) -> tuple[str, str, str]:
    """(verdict, life term, reason) for a file's authors under life+70 (review RC-SOURCES S-1, R2-1):
    "ok" with `wikidata-p570:<QID>:<year>` naming the author who died last; "refused" when an author is unknown, has
    no year of death, or died too recently; "unchecked" when a lookup failed (a caller fails closed). Every author
    must pass. Protected until 1 Jan of death_year + 71, so death_year + 70 < this year."""
    qids = tuple(author_qids or ())
    if not qids:
        return "refused", "", "no author QID (recorded, P170 creator, or Artist link)"
    latest = None
    for qid in qids:
        if not qid:
            return "refused", "", "an author is unknown (P170 somevalue/novalue, or a value that is no item)"
        try:
            year = wikidata_author_death.strict(qid)   # type: ignore[attr-defined]
        except LookupFailed as e:
            return "unchecked", "", str(e)
        if year is None:
            return "refused", "", f"{qid} has no year of death on Wikidata"
        if year + 70 >= datetime.now(UTC).year:
            return "refused", "", f"{qid} died in {year}: protected until {year + 71}"
        if latest is None or year > latest[0]:
            latest = (year, qid)
    assert latest is not None
    return "ok", f"wikidata-p570:{latest[1]}:{latest[0]}", f"every author died {latest[0]} or earlier"


def commons_basis(page: dict, meta: dict, source: str) -> dict | None:
    licence = str(meta.get("LicenseShortName", {}).get("value", ""))
    if licence.strip().lower().startswith("cc0"):
        return basis("cc0", source)
    if not public_domain(licence):
        return None
    names = [str(item.get("title", "")) for item in page.get("templates", []) + page.get("categories", [])]
    names += str(meta.get("Categories", {}).get("value", "")).split("|")
    names += [licence]
    text_raw = "|".join(names).lower()
    text_norm = re.sub(r"[\s_]+", "-", text_raw)
    # The same rules as basis_from_record (stored records), so a file passes or fails alike at fetch and at release.
    if re.search(r"\bcc-zero\b", text_norm):
        return basis("cc0", source, scope="CC0 waiver recorded as the file's Commons category")

    # 1. Author dedications (worldwide waiver / CC0 equivalent)
    if re.search(r"\bpd-(?:self|user|author(?:-flickrpdm)?)\b", text_norm):
        return basis("commons-pd-user", source, scope="worldwide author dedication / waiver")

    # 2. US federal works (17 U.S.C. 105), read as the stored-record path reads them (basis_from_record)
    # NASA first: its usual template is PD-USGov-NASA, and a NASA tag needs the third-party check.
    if re.search(r"\bpd-(?:usgov-)?nasa\b", text_norm):
        credit = " ".join(str((meta.get(k) or {}).get("value", "")) for k in ("Artist", "Credit", "ImageDescription")
                          if isinstance(meta.get(k), dict))
        if _THIRD_PARTY.search(credit):
            return None  # a NASA tag over an ESA/JAXA/courtesy credit is no NASA own work
        return basis("nasa-own-work", source, third_party=False, scope="NASA own work")
    if re.search(r"\bpd-(?:usgov|usgs|cia)\b", text_norm):
        credit = " ".join(str((meta.get(k) or {}).get("value", "")) for k in ("Artist", "Credit", "ImageDescription")
                          if isinstance(meta.get(k), dict))
        if _THIRD_PARTY.search(credit):
            return None  # the ruling's federal works are those without third-party claims
        return basis("commons-pd-usgov", source, scope="US federal work, 17 U.S.C. 105")

    # 3. Life-term + US basis (both required; check US basis first to avoid redundant Wikidata lookups)
    us = re.search(r"\bpd-us-expired\b|\bpd-old-(?:70|80|90|100|auto)-expired\b", text_norm)
    if not us:
        return None

    old = re.search(r"\bpd-old-(?:70|80|90|100|auto)(?:-expired)?\b(?!:-no-death-date)", text_norm) or re.search(
        r"author-died-more-than-(?:70|80|90|100)-years-ago", text_norm)
    source_life_term = old.group() if old else None
    if not source_life_term:
        # Every author must pass (judge_authors): one unknown, without a death year, dead too recently, or whose
        # lookup failed fails the file closed. The basis names the author who died last.
        verdict, term, _reason = judge_authors(author_qids_from_meta(meta, page))
        if verdict == "ok":
            source_life_term = term
    if not (source_life_term and source):
        return None
    kind = "commons-pd-art" if "pd-art" in text_norm else "commons-pd-old"
    return basis(kind, source, source_life_term=source_life_term, us_basis=us.group(),
                 scope="documented source/life-term and US bases; jurisdiction-specific exceptions require review")


def recorded_basis_ok(record: dict) -> bool:
    value = record.get("worldwide_basis")
    if not isinstance(value, dict) or not value.get("evidence") or not value.get("checked_at"):
        return False
    kind = value.get("kind")
    if kind in ("commons-pd-old", "commons-pd-art"):
        return bool(value.get("source_life_term") and value.get("us_basis"))
    if kind in ("commons-pd-self", "commons-pd-user", "commons-pd-usgov"):
        return True
    # a US federal work from the agency's own archive, no third-party claim (NASA's; rc87: an NPS photo from
    # NPGallery, the scale graphic's comparators in data/comparators/)
    if kind in ("nasa-own-work", "us-federal-work"):
        return value.get("third_party") is False
    if kind == "loc-no-known-restrictions":
        return bool(value.get("statement")) and value.get("us_only") is False
    if kind == "archive-film-operator-approved":
        return bool(value.get("check_note") or value.get("evidence"))
    return kind == "cc0"



_THIRD_PARTY = re.compile(r"\b(?:esa|cnes|jaxa|csa|third[- ]party|courtesy)\b", re.IGNORECASE)


def _source_text(record: dict) -> str:
    names = [str(c) for c in record.get("categories") or []] + [str(record.get("license") or "")]
    return re.sub(r"[\s_]+", "-", "|".join(names).lower())


def basis_from_record(record: dict) -> dict | None:
    """The worldwide basis a stored record's own evidence supports (operator ruling decisions/QF-57.md, Option A),
    else None. Read from what the record already carries (its Commons categories and licence, or the operator's
    recorded approval of an archive film), so dev and production records pass the same way with no migration."""
    licence = str(record.get("license") or "")
    if not public_domain(licence):
        return None
    source = str(record.get("source_url") or "")
    text = _source_text(record)
    if re.search(r"\bcc-zero\b", text):  # Commons' CC0 category: a worldwide waiver, as a CC0 licence is
        return basis("cc0", source or "commons", scope="CC0 waiver recorded as the file's Commons category")
    if re.search(r"\bpd-(?:self|user|author(?:-flickrpdm)?)\b", text):
        return basis("commons-pd-user", source or "commons", scope="worldwide author dedication / waiver")
    if re.search(r"\bpd-(?:usgov-)?nasa\b", text):  # before PD-USGov (see above); a NASA tag, not a NASA category
        credit = f"{record.get('artist') or ''} {record.get('description') or ''}"
        if _THIRD_PARTY.search(credit):
            return None
        return basis("nasa-own-work", source or "commons", third_party=False, scope="NASA own work")
    if re.search(r"\bpd-(?:usgov|usgs|cia)\b", text):
        if _THIRD_PARTY.search(f"{record.get('artist') or ''} {record.get('description') or ''}"):
            return None  # the ruling's federal works are those without third-party claims
        return basis("commons-pd-usgov", source or "commons", scope="US federal work, 17 U.S.C. 105")
    old = (re.search(r"\bpd-old-(?:70|80|90|100|auto)(?:-expired)?\b(?!:-no-death-date)", text)
           or re.search(r"author-died-more-than-(?:70|80|90|100)-years-ago", text))
    us = re.search(r"\bpd-us-expired\b|\bpd-old-(?:70|80|90|100|auto)-expired\b", text)
    if old and us and source:
        kind = "commons-pd-art" if "pd-art" in text else "commons-pd-old"
        return basis(kind, source, source_life_term=old.group(), us_basis=us.group(),
                     scope="recorded source categories; jurisdiction-specific exceptions require review")
    if record.get("provider") == "archive.org" and "approved by the operator" in str(record.get("check_note") or ""):
        return basis("archive-film-operator-approved", source or str(record.get("id") or ""),
                     check_note=record["check_note"])
    return None


def effective_basis(record: dict) -> dict | None:
    """A stored, valid worldwide basis, else the one the record's own evidence supports."""
    return record.get("worldwide_basis") if recorded_basis_ok(record) else basis_from_record(record)


def rights_held(record: dict) -> bool:
    """A public-domain record with no worldwide basis: it may not be used or released (fails closed)."""
    return public_domain(str(record.get("license") or "")) and effective_basis(record) is None
