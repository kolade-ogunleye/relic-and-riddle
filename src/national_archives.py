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
  - an item (one description, one picture), of the type "Photographs and other Graphic Materials" and no other;
  - from a federal record group (FEDERAL_LEVELS). A donated or presidential-library "collection" is refused even when
    marked unrestricted: the catalogue does not say there who made the picture, and a US federal work (17 U.S.C. 105)
    is the only basis this source records;
  - in a series of AGENCY_SERIES. A record group is where a picture is kept, not who made it: agencies filed
    newspaper cartoons, studio prints, a committee's or an ally's photographs and their own posters there. Only the
    series read as an agency's own photography are taken; every other series is refused, known or not;
  - its file inside that series names no other origin (OTHER_ORIGIN);
  - everyone the record names as a contributor is its photographer (CONTRIBUTOR_TYPES), and a photographer that is an
    organisation is a federal department (FEDERAL_BODIES);
  - a photograph on photographic or digital stock (PHOTO_MEDIA: a poster is a "Photomechanical Print", a cartoon
    "Paper", a painting "Artwork") whose title does not call it a drawn or printed work (DRAWN);
  - not dated long before its series begins (OLDER_THAN_SERIES: a copy of an earlier picture);
  - no sign of somebody else's claim in its own text (THIRD_PARTY: "courtesy of", "copyright", a news agency, a
    captured or another country's photograph), no copyright date, and no statement that its photographer is unknown;
  - a JPEG at https://catalog.archives.gov/ (footage.ALLOWED_HOSTS["nara"]). A record with a TIFF alone is refused
    for now (no catalogue TIFF has been decoded here), and a GIF (the catalogue's old small scans) or a PDF is no
    picture for a video. The size a record declares is not trusted to take a file (a third of the saved records
    declare the placeholder 1234 or nothing): it can only refuse one early, and the cap that holds is the shared
    download's (commons.download_jpeg reads no more than COMMONS_DOWNLOAD_MAX_MB, whatever was declared).

The credit never names an author the catalogue does not: the photographer(s) the record names, else "U.S. National
Archives" with the record group it is held in.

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
from typing import TypeGuard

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
FEDERAL_LEVELS = ("recordGroup",)          # the ancestor that says a federal agency's records hold it
ARCHIVES = "U.S. National Archives"        # the credit when the record names no photographer: who holds it
RESULTS = 20                               # records asked for in one search: the answer carries each one whole
PAUSE = 2.0                                # seconds between two searches (commons._get adds its own second)
TIMEOUT = 30
# The largest answer read. An item search for photographs answered 0.2 MB at the median and 3.6 MB at most in the
# saved answers; a search that also takes file units answered up to 37 MB, which is why only items are asked for.
ANSWER_MAX_BYTES = 8 * 1024 * 1024
OBJECT_TYPES = ("Image (JPG)",)            # a TIFF is not taken for now: none has been decoded here
TIFF = "Image (TIFF)"
HOLD_FILE = config.BASE_DIR / "cache" / "national_archives_hold.json"

# Somebody else's claim, stated in the record's own words: such a picture is not taken on the catalogue's status
# alone (image_rights reads "courtesy" the same way for a Commons PD-USGov file).
THIRD_PARTY = re.compile(
    r"\b(?:courtesy|copyright(?:ed)?|all rights reserved|(?:by|with) permission|obtained from|donated by|gift of|"
    r"loaned by|on loan from|associated press|united press|wide world photos|acme newspictures|"
    r"international news photos|unofficial|captured|copied from|from the collection|"
    r"(?:british|german|japanese|french|italian|soviet|russian|enemy|foreign) (?:official |army |navy |government )?"
    r"(?:photo(?:graph)?s?|pictures?|films?|newsreels?)|press (?:photo(?:graph)?s?|illustrating|association)|"
    r"news ?(?:photos?|pictures?|service)|newspapers?|foto|studios?|"
    r"(?:company|corporation|corp|inc|co)\.? (?:photo(?:graph)?s?|pictures?)|"
    r"(?:possible |possibly a )?photo(?:graph)?s? by (?:the )?[a-z]+ (?:examiner|chronicle|times|tribune|herald|post))"
    r"\b|©", re.IGNORECASE)
# The record's own words that nobody knows who took it: not taken, whatever file it is in (23 of the saved records
# of the military services' digital file say "Scene Camera Operator: Unknown", old copied pictures among them).
UNKNOWN_MAKER = re.compile(r"\b(?:camera operator|photographer)(?: name)?:? (?:is )?unknown\b", re.IGNORECASE)
# A picture dated this many years before its series begins is a copy of an earlier one, not the agency's own: the
# military digital file (1982-2007) holds three of the San Francisco earthquake of 1906, one by a newspaper. The
# widest gap among the agency's own in the saved records is 15 years (a King Survey print of 1867 in a file begun
# in 1882).
OLDER_THAN_SERIES = 20

# What a contributor may be: the photographer. Counted over the 7,078 records saved on 2026-12-28 (619 contributors):
# Photographer 574 (518 people, 56 organisations), Author 13, Artist 9, Publisher 8, Signer 4, Correspondent 4,
# Producer 3, Distributor 2, Honoree 1, Inventor 1. An artist and a newspaper are a cartoon's makers; any type that
# is not listed here, one the catalogue adds later too, refuses the record.
CONTRIBUTOR_TYPES = frozenset({"Photographer"})
# A photographer that is an organisation is taken when the first part of its catalogue name is one of these (the
# saved records name the National Park Service 45 times, the Truman Library 5, the Navy once; and the Associated
# Press, the New York Times, Newsweek and Brady's gallery, which are not federal).
FEDERAL_BODIES = frozenset({
    "Department of Agriculture", "Department of Commerce", "Department of Defense", "Department of Energy",
    "Department of Homeland Security", "Department of State", "Department of Transportation",
    "Department of the Interior", "Department of the Navy", "Department of the Treasury", "War Department",
    "National Aeronautics and Space Administration", "National Archives and Records Administration"})

# The series taken: each one an agency's own photography of its own work, by its title, the unit that made it and
# what its saved records say (a staff photographer, a camera operator with a rank, the agency's own caption), with no
# saved record in it that names an outside maker. Read from the records saved on 2026-12-28; the catalogue's own
# description of each series was not opened (docs/reviews/rc104-national-archives-2026-12-29). Series left out on
# purpose are named there with the record that decided it: among them the Signal Corps' main file (111-SC: holds
# copied, press and allied pictures), the Forest Service's (Smokey Bear campaign art), DOCUMERICA and FEMA (hired
# photographers), the Manhattan Project files (contractors' pictures) and every "historical", "general",
# "reference" or "collected" file. A new series is added here only after such a reading.
AGENCY_SERIES = {
    512841: '18-AA "Airscapes" of American and Foreign Areas (Army Air Forces)',
    513164: "26-G Photographs of Activities, Facilities, and Personalities (Coast Guard)",
    2679097: "48-DPA the Secretary's Activities, Agency Officials, Events (Interior)",
    7682706: "48-DPA the Secretary's Trips, Speeches and Other Functions (Interior)",
    517717: "57-KS Photographic Prints of the Geological Exploration of the Fortieth Parallel",
    517734: "57-PS Photographs taken by John K. Hillers during the Powell Survey",
    6171529: "59-CF Agency Officials and Headquarters Special Events (State)",
    178931322: "64-CFDA Photographs of Events, Officials, Facilities, and Operations (National Archives)",
    48397286: "64-CFD Digital Photographs Related to Events, Facilities, and Personnel (National Archives)",
    518163: "64-JR National Archives Program Activities, Ceremonies, and Observances",
    873734: "64-NAE Photographs Documenting Events and Facilities (National Archives)",
    18524352: "64-PR Public Relations Photographs (National Archives)",
    518261: "69-N WPA Information Division Photographic Index",
    519442: "77-KN Photographs of the Geological Exploration of the Fortieth Parallel (King Survey)",
    519540: "77-KS Geological Exploration of the Fortieth Parallel, the King Survey",
    519722: "77-WA Geographical Explorations and Surveys West of the 100th Meridian",
    520209: "79-ZB Photographs of the Zion and Bryce Canyon National Parks, 1929 (National Park Service)",
    520587: "80-G General Photographic Files (Navy)",
    521048: "83-G Photographs Relating to Programs and Activities (Bureau of Agricultural Economics)",
    531473: "111-SC U.S. Army Signal Corps Photographs of Military Activity, World War II and Korea",
    532388: "127-GVB Photographs of Marine Corps Activities in Vietnam",
    279687: "142 Construction Progress Negatives (Tennessee Valley Authority)",
    279689: "142 Kodak Negative File (Tennessee Valley Authority)",
    535444: "185-G Photographs of the Construction of the Panama Canal",
    536000: "210-G Central Photographic File of the War Relocation Authority",
    540230: "245-MS Photographs of the Medical Survey of the Bituminous Coal Industry",
    12005631: "255-GRC Agency Activities, Facilities and Personnel (NASA Glenn)",
    12562338: "255-STS Mission Photographs Taken During the Space Shuttle Program (NASA)",
    5956182: "255-GS Agency Activities, Facilities and Personnel (NASA Goddard)",
    541784: "304-OC Photographs of Operation Cue (Federal Civil Defense Administration)",
    824935: "304 Civil Defense Photographs (Federal Civil Defense Administration)",
    6274097: "330-CFD Combined Military Service Digital Photographic Files",
    542351: "342-FH Photographs of Activities, Facilities and Personnel (Air Force)",
    542421: "374-ANT Photographs of Atmospheric Nuclear Testing",
    558525: "428-N General Black-and-White Photographic File of the Department of Navy",
}

# Another origin, in the title of the file a record sits in inside its series (a series is taken by name above; its
# files are too many to list). In the saved records these words mark: the "American Unofficial Collection", "British
# Photographs", "World War II Foreign Posters", the Berryman "Cartoon Collection", "Committee Papers", "National
# Child Labor Committee", "Photos from the Library of Congress", "The Dupont Company", "Enemy Activities",
# "Scrapbooks", "Exhibits and Other Evidence"; the rest are their near kin (captured, seized, donated, gift).
OTHER_ORIGIN = re.compile(
    r"\b(?:unofficial|collect(?:ions?|ed)|cartoons?|posters?|artworks?|british|german|japanese|french|italian|"
    r"soviet|russian|foreign (?:posters?|photographs?|pictures?|records?)|enemy|captured|seized|confiscated|"
    r"committee|donat(?:ed|ions?)|gifts?|loan(?:s|ed)?|papers|scrapbooks?|evidence|compan(?:y|ies)|studios?|"
    r"newspapers?|magazines?|library of congress)\b", re.IGNORECASE)

# The stock a photograph is on, as each of the record's media says (physicalOccurrences > mediaOccurrences >
# specificMediaType): prints, negatives, slides and transparencies, and the disks and tapes of a digital photograph.
# Every poster among the saved records is a "Photomechanical Print" (28), the cartoons and printed sheets "Paper",
# the poster painting "Artwork", the police card "Cards": none of those is taken, federal or not. A record that
# names no stock is refused.
PHOTO_MEDIA = frozenset({
    "Photographic Print", "Negative", "Slide", "Transparency", "Magnetic Disk", "Magnetic Disk: Hard Drive",
    "Magnetic Tape Cartridge", "Optical Disk: Compact Disk", "Optical Disk: Digital Versatile Disk"})
# A title that calls the picture a drawn or printed work, whatever stock its copy is on (a digital "flow chart", a
# photograph of a poster).
DRAWN = re.compile(
    r"\b(?:posters?|cartoons?|maps?|charts?|diagrams?|drawings?|paintings?|artworks?|engravings?|lithographs?|"
    r"sketch(?:es)?|illustrations?|blueprints?|press releases?|facsimiles?|scrapbooks?|brochures?|booklets?)\b",
    re.IGNORECASE)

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


def _check_hold() -> None:
    held = _held_until()
    if held is not None:
        raise commons.RateLimited(f"{HOST} asked us to slow down (HTTP 429); nothing more is asked of it until "
                                  f"{held:%Y-%m-%d %H:%M} UTC")


def _answer(params: dict) -> dict | None:
    """The catalogue's answer to one search, or None when it could not be read (told once, and noted for the asking
    fetch). A request that fails raises requests.RequestException; a 429 raises commons.RateLimited, kept in
    HOLD_FILE, and is never asked again here."""
    global _last_search
    _check_hold()
    with _pace:   # one search at a time, PAUSE apart
        wait = PAUSE - (time.monotonic() - _last_search)
        if wait > 0:
            time.sleep(wait)
        _check_hold()  # a different process may have met a 429 while this search was waiting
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
        source = hit.get("_source") if isinstance(hit, dict) else None
        record = source.get("record") if isinstance(source, dict) else None
        if isinstance(record, dict):
            out.append(record)
    return out


def _dicts(value) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _catalogue_id(value: object) -> int | None:
    """Reject non-ASCII digit lookalikes and numbers too large to parse."""
    text = str(value or "")
    if not text.isascii() or not text.isdecimal():
        return None
    try:
        return int(text) or None
    except ValueError:
        return None


def _entries(value: object) -> TypeGuard[list[dict]]:
    return isinstance(value, list) and all(isinstance(item, dict) for item in value)


def _status(restriction) -> str:
    return str(restriction.get("status") or "").strip().lower() if isinstance(restriction, dict) else ""


def _record_group(record: dict) -> dict | None:
    """The federal record group the record belongs to, or None (a collection, or no ancestor that says)."""
    if not _entries(record.get("ancestors")):
        return None
    ancestors = record["ancestors"]
    if any(not a.get("levelOfDescription") or a["levelOfDescription"] == "collection" for a in ancestors):
        return None
    groups = [a for a in ancestors if a["levelOfDescription"] in FEDERAL_LEVELS]
    return groups[0] if len(groups) == 1 else None


def _series(record: dict) -> dict | None:
    """The series the record belongs to, or None."""
    series = [a for a in _dicts(record.get("ancestors")) if a.get("levelOfDescription") == "series"]
    return series[0] if len(series) == 1 else None


def _agency_series(record: dict) -> bool:
    """Whether the record's series is one of AGENCY_SERIES, by its National Archives identifier."""
    naid = _catalogue_id((_series(record) or {}).get("naId"))
    return naid is not None and naid in AGENCY_SERIES


def _other_origin(record: dict) -> bool:
    """Whether the title of the record's series, or of a file it sits in there, names another origin."""
    return any(OTHER_ORIGIN.search(str(a.get("title") or "")) for a in _dicts(record.get("ancestors"))
               if a.get("levelOfDescription") not in FEDERAL_LEVELS)


def _year(dated) -> int | None:
    year = dated.get("year") if isinstance(dated, dict) else None
    return year if isinstance(year, int) and not isinstance(year, bool) else None


def _older_than_series(record: dict) -> bool:
    """Whether the record states a year more than OLDER_THAN_SERIES before its series begins."""
    made = [y for y in map(_year, _dicts(record.get("productionDates"))) if y is not None]
    begun = _year((_series(record) or {}).get("inclusiveStartDate"))
    return bool(made) and begun is not None and min(made) < begun - OLDER_THAN_SERIES


def _federal_body(named: dict) -> bool:
    """Whether an organisation's catalogue name begins with a federal department's (FEDERAL_BODIES)."""
    name = " ".join(str(named.get("heading") or "").split())
    return any(name == body or name.startswith(body + ".") or name.startswith(body + " (") for body in FEDERAL_BODIES)


def _contributors(record: dict) -> str:
    """Why the record's contributors refuse it, or "": each one must be its photographer (CONTRIBUTOR_TYPES), a
    person or a federal body. A record that names nobody is not refused here: most name nobody, and its series
    is what says whose photograph it is."""
    named = record.get("contributors")
    if named in (None, []):
        return ""
    if not isinstance(named, list) or len(_dicts(named)) != len(named):
        return "its contributors cannot be read"
    for who in named:
        if not isinstance(who.get("contributorType"), str) or who["contributorType"] not in CONTRIBUTOR_TYPES:
            return "it names a contributor who is not its photographer"
        if who.get("authorityType") != "person" and not _federal_body(who):
            return "its photographer is an organisation that is not a federal department"
    return ""


def _media(record: dict) -> list[str]:
    """The stock each of the record's media is on (specificMediaType), as the catalogue words it."""
    held = record.get("physicalOccurrences")
    if not _entries(held) or any(not h.get("mediaOccurrences") or not _entries(h["mediaOccurrences"]) for h in held):
        return []
    return [str(media.get("specificMediaType") or "") for h in held for media in h["mediaOccurrences"]]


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
    """The record's picture file: its first JPEG on the catalogue's own host over https; None when it has none.
    The size it declares can only refuse it (larger than the download cap): a declared size is often a placeholder,
    so it is never what lets a file through. commons.download_jpeg stops reading at the cap whatever was declared."""
    from .footage import url_allowed
    cap = config.COMMONS_DOWNLOAD_MAX_MB * 1024 * 1024
    if not _entries(record.get("digitalObjects")):
        return None
    objects = record["digitalObjects"]
    for kind in OBJECT_TYPES:
        for obj in objects:
            url, size = str(obj.get("objectUrl") or ""), obj.get("objectFileSize")
            if obj.get("objectType") != kind or not url_allowed(url, PROVIDER):
                continue
            if isinstance(size, int) and not isinstance(size, bool) and size > cap:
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
    access = record.get("accessRestriction")
    if _status(access) != UNRESTRICTED or not isinstance(access, dict) or set(access) != {"status"}:
        return "access to it is restricted or not stated"
    if record.get("levelOfDescription") != "item":
        return "not a single item"
    if record.get("generalRecordsTypes") != [PHOTOGRAPHS]:   # with "Textual Records" beside it: a report, a booklet
        return "not a photograph"
    if not _catalogue_id(record.get("naId")):
        return "no National Archives identifier"
    if _record_group(record) is None:
        return "not from a federal record group"
    if not _agency_series(record):
        return "its series is not one read as an agency's own photographs"
    if _other_origin(record):
        return "its series or file names another origin"
    dates = record.get("productionDates")
    if dates is not None and (not _entries(dates) or any(_year(d) is None for d in dates)):
        return "its production dates cannot be read"
    if _older_than_series(record):
        return "older than its series: a copy of an earlier picture"
    named = _contributors(record)
    if named:
        return named
    media = _media(record)
    if not media or not set(media) <= PHOTO_MEDIA or DRAWN.search(str(record.get("title") or "")):
        return "a drawn or printed work, or its stock is not a photograph's"
    notes = record.get("generalNotes")
    if notes is not None and (not isinstance(notes, list) or any(
            not (isinstance(n, str) or isinstance(n, dict) and isinstance(n.get("note"), str)) for n in notes)):
        return "its notes cannot be read"
    if record.get("copyrightDates") or THIRD_PARTY.search(_own_text(record)):
        return "its own text names somebody else's claim"
    if UNKNOWN_MAKER.search(_own_text(record)):
        return "its own text says who took it is unknown"
    if _picture(record) is None:
        if any(obj.get("objectType") == TIFF for obj in _dicts(record.get("digitalObjects"))):
            return "its only picture file is a TIFF"
        return "no picture file we can use"
    return ""


def _heading(named: dict) -> str:
    """A catalogue name as a credit prints it: the person "Rowe, Abbie, 1905-1967" is "Abbie Rowe" and "Beaman,
    E. O. (Elias Olcott), 1837-1876" is "E. O. Beaman"; an agency keeps its name, without the dates it existed or
    its last full stop."""
    name = re.sub(r"\s*\([^()]*\d{4}[^()]*\)\s*$", "", " ".join(str(named.get("heading") or "").split()))
    name = re.sub(r",\s*(?:ca\.\s*)?\d{4}\??\s*-\s*(?:\d{4}\??)?\s*$", "", name).strip(" ,")
    if named.get("authorityType") == "person":
        name = " ".join(re.sub(r"\([^()]*\)", " ", name).split()).strip(" ,")
        last, comma, first = name.partition(", ")
        return f"{first} {last}" if comma and "," not in first else name
    return name.rstrip(".")


def creator(record: dict) -> str:
    """Who the credit names, and never an author the catalogue does not state: every photographer the record names
    (some name the two or three of one expedition), else the National Archives, which holds it. The agency whose
    series a picture is filed in is not printed as its author."""
    names: list[str] = []
    for who in _dicts(record.get("contributors")):
        name = _heading(who) if who.get("contributorType") in CONTRIBUTOR_TYPES else ""
        if name and name not in names:
            names.append(name)
    return ", ".join(names) or ARCHIVES


def holder(record: dict) -> str:
    """Where the National Archives holds the picture, in the catalogue's words: "Record Group 64: Records of the
    National Archives and Records Administration". "" when the record names no record group."""
    group = _record_group(record) or {}
    number, title = group.get("recordGroupNumber"), " ".join(str(group.get("title") or "").split())
    if not isinstance(number, int) or isinstance(number, bool):
        return ""
    return f"Record Group {number}: {title}" if title else f"Record Group {number}"


def candidate(record: dict) -> dict | None:
    """A record the rules take (refusal) as a picture candidate, with what the credits page prints: the record's
    public page, its National Archives identifier and record group (in the title; `naid`, `holder`), its
    photographer or the Archives (creator) and the licence, and the worldwide basis the rights check reads
    (image_rights.recorded_basis_ok: a US federal work, no third party). None for a record that is refused."""
    if refusal(record):
        return None
    naid = str(record["naId"])
    page = RECORD_PAGE + naid
    obj = _picture(record) or {}
    group, series = _record_group(record) or {}, _series(record) or {}
    held = holder(record)
    dates = _dicts(record.get("productionDates"))
    year = _year(dates[0]) if dates else None
    note = " ".join(str(record.get("scopeAndContentNote") or "").split())
    where = f"National Archives {naid}" + (f", {held.partition(':')[0]}" if held else "")
    return _candidate(
        title=f"{' '.join(str(record.get('title') or 'Photograph').split())} ({where})",
        download_url=str(obj.get("objectUrl")), source_url=page, artist=creator(record),
        license=LICENCE, license_url="", description=note[:600], categories=[],
        year=year, provider=PROVIDER, naid=naid, local_identifier=str(record.get("localIdentifier") or ""),
        holder=held,
        worldwide_basis=basis(
            "us-federal-work", page, third_party=False, statement="Unrestricted",
            record_group=group.get("recordGroupNumber"), series=series.get("naId"),
            scope="US federal work, 17 U.S.C. 105: a photograph in a series read as a federal agency's own "
                  f"photography ({AGENCY_SERIES[int(series['naId'])]}), whose use the National Archives catalogue "
                  "marks \"Unrestricted\", with no other maker or claim named in its record"))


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
