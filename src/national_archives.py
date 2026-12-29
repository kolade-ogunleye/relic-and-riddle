"""
src/national_archives.py
========================
The US National Archives catalogue (catalog.archives.gov) as a picture source beside The Met: photographs of federal
records the catalogue itself marks free to use, as candidates in the shape of museum_sources' (so the keyword filter,
ranking, the look at the pixels, the size floors and the credits are shared). Off unless NATIONAL_ARCHIVES_ENABLED is
true; museum_sources registers it as the source "nara" only then.

One request a search: the catalogue's public search answers whole records, so no record is asked for on its own.
  GET /proxy/records/search?q=<words>&levelOfDescription=item&typeOfMaterials=Photographs and other Graphic Materials
      &availableOnline=true&limit=20   (no key; the answer is {"body": {"hits": {"hits": [...]}}, "statusCode": 200})

What is taken (refusal, with its reason, is the rule; every test below must pass):
  - use restriction exactly {"status": "Unrestricted"}: a note or a specific restriction beside it, "Restricted -
    Fully / Partly / Possibly", "Undetermined" and a record with no statement are all refused;
  - access restriction "Unrestricted";
  - an item (one description, one picture), of the type "Photographs and other Graphic Materials";
  - from a federal record group (FEDERAL_LEVELS). A donated or presidential-library "collection" is refused even when
    marked unrestricted: the catalogue does not say there who made the picture, and a US federal work (17 U.S.C. 105)
    is the only basis this source records;
  - no sign of somebody else's claim in its own text (THIRD_PARTY: "courtesy of", "copyright", a news agency), and no
    copyright date;
  - a JPEG, else a TIFF, at https://catalog.archives.gov/ (footage.ALLOWED_HOSTS["nara"]), not declared larger than
    the download cap. A GIF (the catalogue's old small scans) or a PDF is no picture for a video.

A 429 stops the source at once: nothing is waited out or asked again (commons.STOP_AT_429 holds the host for this
process, downloads included, for its Retry-After or commons.RATE_LIMIT_HOLD), and the hold's end is kept in HOLD_FILE
so the next process's search asks nothing either. No contact is sent: the client's name and purpose only
(commons.PLAIN_HEADERS; the contact goes only where a policy asks for it).
"""

import json
import logging
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import commons, config
from .image_rights import basis
from .museum_sources import _candidate, _note

log = logging.getLogger(__name__)

HOST = "catalog.archives.gov"
SEARCH = f"https://{HOST}/proxy/records/search"
RECORD_PAGE = f"https://{HOST}/id/"        # + the National Archives identifier: the record's public page
PROVIDER = "nara"
LICENCE = "PD-USGov"                       # credits.license_allowed and image_rights.public_domain read it as PD
PHOTOGRAPHS = "Photographs and other Graphic Materials"
UNRESTRICTED = "unrestricted"
FEDERAL_LEVELS = ("recordGroup",)          # the ancestor that makes a record a federal agency's own
RESULTS = 20                               # records asked for in one search: the answer carries each one whole
PAUSE = 2.0                                # seconds between two searches (commons._get adds its own second)
TIMEOUT = 30
# The largest answer read. An item search for photographs answered 0.2 MB at the median and 3.6 MB at most in the
# saved answers; a search that also takes file units answered up to 37 MB, which is why only items are asked for.
ANSWER_MAX_BYTES = 8 * 1024 * 1024
OBJECT_TYPES = ("Image (JPG)", "Image (TIFF)")   # in order of preference
HOLD_FILE = config.BASE_DIR / "cache" / "national_archives_hold.json"

# Somebody else's claim, stated in the record's own words: such a picture is not taken on the catalogue's status
# alone (image_rights reads "courtesy" the same way for a Commons PD-USGov file).
THIRD_PARTY = re.compile(
    r"\b(?:courtesy|copyright(?:ed)?|all rights reserved|(?:by|with) permission|obtained from|donated by|gift of|"
    r"loaned by|on loan from|associated press|united press|wide world photos|acme newspictures|"
    r"international news photos)\b|©", re.IGNORECASE)

_last_search = 0.0
_pace = threading.Lock()


def _held_until() -> datetime | None:
    """When a 429 another process met stops ending (HOLD_FILE), or None when nothing holds the catalogue now."""
    try:
        ends = datetime.fromisoformat(str(json.loads(Path(HOLD_FILE).read_text(encoding="utf-8"))["until"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if ends.tzinfo is None:
        return None
    return ends if ends > datetime.now(UTC) else None


def _keep_hold(seconds: int) -> None:
    """Keeps a hold's end where the next process reads it. A file that cannot be written holds this process alone."""
    from .atomic_files import write_json
    try:
        write_json(Path(HOLD_FILE), {"until": (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()})
    except (OSError, ValueError, TypeError) as e:
        log.warning("The National Archives hold could not be kept for other processes: %s", e)


def _answer(params: dict) -> dict | None:
    """The catalogue's answer to one search, or None when it could not be read (told once, and noted for the asking
    fetch). A request that fails raises requests.RequestException; a 429 raises commons.RateLimited, kept in
    HOLD_FILE, and is never asked again here."""
    global _last_search
    held = _held_until()
    if held is not None:
        raise commons.RateLimited(f"{HOST} asked us to slow down (HTTP 429); nothing more is asked of it until "
                                  f"{held:%Y-%m-%d %H:%M} UTC")
    with _pace:   # one search at a time, PAUSE apart
        wait = PAUSE - (time.monotonic() - _last_search)
        if wait > 0:
            time.sleep(wait)
        try:
            # max_wait=0: no refusal is waited out (a 429 or a 503 ends the search); stream: the body is read capped
            resp = commons._get(SEARCH, params=params, timeout=TIMEOUT, max_wait=0, stream=True)
        except commons.RateLimited as e:
            response = getattr(e, "response", None)
            if response is not None:   # met now (not a hold already kept): the next process is told too
                _keep_hold(commons.hold_seconds(response.headers.get("Retry-After", ""), HOST))
            raise
        finally:
            _last_search = time.monotonic()
        try:
            answer = json.loads(commons._capped_body(resp, ANSWER_MAX_BYTES))
        except ValueError as e:   # too large, or not JSON
            log.info("%s: the answer could not be read (%s); skipping.", HOST, e)
            _note(True)
            return None
    if not isinstance(answer, dict) or answer.get("statusCode") not in (None, 200):
        log.info("%s answered status %s inside its answer; skipping.", HOST,
                 answer.get("statusCode") if isinstance(answer, dict) else "none")
        _note(True)
        return None
    _note(False)
    return answer


def _records(answer: dict | None) -> list[dict]:
    """Every record of an answer, as a dict (anything else in their place is left out)."""
    try:
        hits = answer["body"]["hits"]["hits"]   # type: ignore[index]
    except (KeyError, TypeError):
        return []
    out = []
    for hit in hits if isinstance(hits, list) else []:
        record = ((hit.get("_source") or {}).get("record") if isinstance(hit, dict) else None)
        if isinstance(record, dict):
            out.append(record)
    return out


def _dicts(value) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _status(restriction) -> str:
    return str(restriction.get("status") or "").strip().lower() if isinstance(restriction, dict) else ""


def _record_group(record: dict) -> dict | None:
    """The federal record group the record belongs to, or None (a collection, or no ancestor that says)."""
    ancestors = _dicts(record.get("ancestors"))
    if any(a.get("levelOfDescription") == "collection" for a in ancestors):
        return None
    return next((a for a in ancestors if a.get("levelOfDescription") in FEDERAL_LEVELS), None)


def _own_text(record: dict) -> str:
    """The record's own words about the picture: its titles, notes and the names of who contributed."""
    parts = [record.get("title"), record.get("subtitle"), record.get("scopeAndContentNote"),
             record.get("custodialHistoryNote"), record.get("dateNote")]
    notes = record.get("generalNotes")
    for note in notes if isinstance(notes, list) else []:
        parts.append(note.get("note") if isinstance(note, dict) else note)
    parts += [c.get("heading") for c in _dicts(record.get("contributors"))]
    return " ".join(str(part) for part in parts if part)


def _picture(record: dict) -> dict | None:
    """The record's picture file: its first JPEG, else its first TIFF, on the catalogue's own host over https and not
    declared larger than the download cap; None when it has none."""
    from .footage import url_allowed
    cap = config.COMMONS_DOWNLOAD_MAX_MB * 1024 * 1024
    objects = _dicts(record.get("digitalObjects"))
    for kind in OBJECT_TYPES:
        for obj in objects:
            url, size = str(obj.get("objectUrl") or ""), obj.get("objectFileSize")
            if obj.get("objectType") != kind or not url_allowed(url, PROVIDER):
                continue
            if isinstance(size, int) and size > cap:
                continue
            return obj
    return None


def refusal(record: dict) -> str:
    """Why a catalogue record is not taken, in plain words; "" when it is. Fails closed: whatever the record does
    not state is a refusal."""
    use = record.get("useRestriction")
    if not isinstance(use, dict) or not _status(use):
        return "no statement on its use"
    if _status(use) != UNRESTRICTED:
        return f"its use is marked {str(use.get('status'))[:40]!r}"
    if set(use) - {"status"}:   # every unrestricted record in the saved answers states the status and nothing else
        return "its use is marked unrestricted with a condition beside it"
    if _status(record.get("accessRestriction")) != UNRESTRICTED:
        return "access to it is restricted or not stated"
    if record.get("levelOfDescription") != "item":
        return "not a single item"
    types = record.get("generalRecordsTypes")
    if not isinstance(types, list) or PHOTOGRAPHS not in types:
        return "not a photograph"
    if not str(record.get("naId") or "").isdigit():
        return "no National Archives identifier"
    if _record_group(record) is None:
        return "not from a federal record group"
    if record.get("copyrightDates") or THIRD_PARTY.search(_own_text(record)):
        return "its own text names somebody else's claim"
    if _picture(record) is None:
        return "no picture file we can use"
    return ""


def _heading(named: dict) -> str:
    """A catalogue name as a credit prints it: the person "Rowe, Abbie, 1905-1967" is "Abbie Rowe"; an agency keeps
    its name, without the dates it existed or its last full stop."""
    name = re.sub(r"\s*\([^()]*\d{4}[^()]*\)\s*$", "", " ".join(str(named.get("heading") or "").split()))
    name = re.sub(r",\s*(?:ca\.\s*)?\d{4}\??\s*-\s*(?:\d{4}\??)?\s*$", "", name).strip(" ,")
    last, comma, first = name.partition(", ")
    if named.get("authorityType") == "person":
        return f"{first} {last}" if comma and "," not in first else name
    return name.rstrip(".")


def creator(record: dict) -> str:
    """Who made the picture, as the catalogue names them: its photographer, else the agency whose series it is (the
    most recent one), else the National Archives."""
    for person in _dicts(record.get("contributors")):
        if person.get("contributorType") == "Photographer" and _heading(person):
            return _heading(person)
    for ancestor in sorted(_dicts(record.get("ancestors")), key=lambda a: a.get("distance") or 0):
        creators = _dicts(ancestor.get("creators"))
        for made_by in sorted(creators, key=lambda c: c.get("creatorType") != "Most Recent"):
            if _heading(made_by):
                return _heading(made_by)
    return "U.S. National Archives and Records Administration"


def candidate(record: dict) -> dict | None:
    """A record the rules take (refusal) as a picture candidate, with what the credits page prints: the record's
    public page, its National Archives identifier (in the title, and as `naid`), who made it and the licence, and
    the worldwide basis the rights check reads (image_rights.recorded_basis_ok: a US federal work, no third party).
    None for a record that is refused."""
    if refusal(record):
        return None
    naid = str(record["naId"])
    page = RECORD_PAGE + naid
    obj = _picture(record) or {}
    group = _record_group(record) or {}
    dates = _dicts(record.get("productionDates"))
    year = dates[0].get("year") if dates else None
    note = " ".join(str(record.get("scopeAndContentNote") or "").split())
    return _candidate(
        title=f"{' '.join(str(record.get('title') or 'Photograph').split())} (National Archives {naid})",
        download_url=str(obj.get("objectUrl")), source_url=page, artist=creator(record),
        license=LICENCE, license_url="", description=note[:600], categories=[],
        year=year if isinstance(year, int) and not isinstance(year, bool) else None,
        provider=PROVIDER, naid=naid, local_identifier=str(record.get("localIdentifier") or ""),
        worldwide_basis=basis(
            "us-federal-work", page, third_party=False, statement="Unrestricted",
            record_group=group.get("recordGroupNumber"),
            scope="US federal work, 17 U.S.C. 105: a photograph in a federal record group whose use the National "
                  "Archives catalogue marks \"Unrestricted\", with no other claim in its record"))


def search(query: str, limit: int = 12) -> list[dict]:
    """At most `limit` candidates for `query`, in the catalogue's own order, one for each record its rules take.
    One request. Raises requests.RequestException when the request fails (museum_sources._ask rests the source for
    its fetch); a 429 is one of those, and holds the catalogue (see the module's head)."""
    query = " ".join(str(query or "").split())
    if not query:
        return []
    answer = _answer({"q": query, "levelOfDescription": "item", "typeOfMaterials": PHOTOGRAPHS,
                      "availableOnline": "true", "limit": RESULTS})
    out: list[dict] = []
    seen = set()
    refused: dict[str, int] = {}
    records = _records(answer)
    for record in records:
        why = refusal(record)
        if why:
            refused[why] = refused.get(why, 0) + 1
            continue
        found = candidate(record)
        if found is None or found["naid"] in seen:
            continue
        seen.add(found["naid"])
        out.append(found)
    if refused:
        log.debug("%s search for %r: %d record(s), %d taken; refused: %s.", HOST, query[:60], len(records), len(out),
                  "; ".join(f"{count} {why}" for why, count in sorted(refused.items())))
    return out[:max(0, int(limit))]
