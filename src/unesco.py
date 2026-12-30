"""
src/unesco.py
=============
Automated ingestion and querying of the official UNESCO World Heritage Open Dataset.
Dataset source: https://whc.unesco.org/en/list/xml/ (1,199 inscribed sites).

Provides:
1. Local-first caching of the UNESCO World Heritage registry.
2. Fuzzy and geo-distance matching of topics to official UNESCO site records.
3. Official Tier 1 evidentiary quotes for fact_sheet.py.
4. Autonomous discovery filtering for Criterion (i) and (iv) engineering masterpieces.
"""

import difflib
import logging
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from pydantic import BaseModel

from . import config


log = logging.getLogger(__name__)

UNESCO_XML_URL = "https://whc.unesco.org/en/list/xml/"
CACHE_DIR = config.BASE_DIR / "cache" / "unesco"
CACHE_FILE = CACHE_DIR / "sites.xml"
CACHE_TTL_DAYS = 30
DOWNLOAD_RETRY_SECONDS = 600   # after a failed download, the next is tried no sooner (in memory only)
_failed_downloads: Dict[str, float] = {}   # cache path -> when its download last failed


def _rows(content: bytes) -> int:
    """How many sites (rows with a numeric id_number) an XML dataset lists; 0 when it does not parse."""
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        return 0
    return sum(1 for row in root.iter("row")
               if (row.findtext("id_number") or "").strip().isdigit())


def has_dataset(path: Optional[Path] = None) -> bool:
    """Whether `path` (the cache by default) holds a real UNESCO dataset: it parses and lists at least one site."""
    path = path or CACHE_FILE
    try:
        return path.is_file() and _rows(path.read_bytes()) > 0
    except OSError:
        return False
# Topic country names as UNESCO's registry spells them (it uses official UN names).
COUNTRY_ALIASES = {
    "turkey": "turkiye", "usa": "united states of america", "us": "united states of america",
    "united states": "united states of america", "uk": "united kingdom", "england": "united kingdom",
    "scotland": "united kingdom", "wales": "united kingdom", "britain": "united kingdom",
    "russia": "russian federation", "iran": "iran", "syria": "syrian arab republic",
    "czech republic": "czechia", "south korea": "republic of korea", "vietnam": "viet nam",
    "netherlands": "netherlands", "bolivia": "bolivia", "tanzania": "united republic of tanzania",
}
# Words that name a kind of place rather than a particular one; they never identify a site.
GENERIC_WORDS = {
    "ancient", "historic", "historical", "centre", "center", "city", "cities", "old", "town", "temple", "temples",
    "palace", "palaces", "church", "churches", "cathedral", "monument", "monuments", "national", "park", "site",
    "sites", "area", "areas", "great", "wall", "walls", "royal", "rock", "rocks", "cave", "caves", "island",
    "islands", "lines", "sea", "bay", "desert", "mountain", "mountains", "library", "museum", "underground",
    "related", "property", "properties", "complex", "group", "groups", "remains", "ruins", "archaeological",
    "cultural", "landscape", "region", "province", "valley", "river", "lake", "structure", "mystery", "secret",
    "paradox", "anomaly", "event", "miracle", "incident", "heist", "self", "healing", "concrete", "steel",
    "monolith", "manuscript", "mechanism", "headquarters", "peninsula", "shipwreck", "plain", "plateau", "sanctuary",
}


def _fold(text: str) -> str:
    import unicodedata
    text = unicodedata.normalize("NFKD", text.replace("ı", "i").replace("Ħ", "H").replace("ħ", "h"))
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def _distinctive(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", _fold(text)) if len(w) > 3 and w not in GENERIC_WORDS}


def _country_key(states: str) -> str:
    folded = _fold(states).strip()
    return COUNTRY_ALIASES.get(folded, folded)


_HEAD = re.compile(r"\s*(?::|\(|\s[-\u2013\u2014]\s)")   # where a title's name ends and what it tells of it begins


# Words that join a name's words and name nothing themselves. "st" and "saint" are not among them, nor is any number:
# "St Louis" is not Saint-Louis, and "Apollo 11" is no temple of Apollo.
SMALL_WORDS = frozenset({
    "the", "a", "an", "of", "and", "in", "at", "on", "to", "de", "du", "des", "la", "le", "les", "el", "al", "di",
    "del", "della", "da", "do", "dos", "das", "von", "van", "der", "den", "y",
})


def _tokens(text: str) -> set:
    """Every word and number of a name, however short, but the small joining words."""
    return set(re.findall(r"[a-z0-9]+", _fold(text))) - SMALL_WORDS


def _words(text: str) -> set:
    """Every longer word of a name, the kinds of place among them: those a name can be known by."""
    return {w for w in _tokens(text) if len(w) > 3}


def _phrase(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", _fold(text)))


def _named(name: str, site: "UNESCOSite", whole: bool = False) -> set:
    """The distinctive words by which `name` names `site`; none when it does not. A name names a site when every word
    and number of it, the small joining words aside, is a word of the site's own name ("Apollo 11" says "11", "London
    Eye" says "eye", "St Louis" says "st": none of them is the site), and one of them is distinctive. It does not
    when it says only the site's country while the site is called more than that ("Cuba" names no landscape in Cuba,
    "Great Zimbabwe" is Great Zimbabwe).

    A name that says more than the site's name still names it when it holds every word of the site's name and the
    List's own description of the site says the name word for word: a part of the site that the List itself calls
    so ("Angkor Wat" of Angkor; no "Angkor Beer", and no "Warsaw Uprising" of the Historic Centre of Warsaw).

    `whole`: the name is where a topic is, not what it is called. Then it must say every word of the site's name:
    a city or a region inside a longer name ("London" in "Tower of London", "Warsaw" in "Historic Centre of Warsaw",
    "Western Australia" in "Shark Bay, Western Australia") is where the site is, and the topic is only in the same
    place."""
    said, own = _tokens(name), _tokens(site.site)
    words, known = _words(name), {w for w in own if len(w) > 3} - GENERIC_WORDS
    hits = words - GENERIC_WORDS
    if not hits:
        return set()
    if not said <= own:
        part = not whole and known and own <= said and f" {_phrase(name)} " in f" {_phrase(site.short_description)} "
        return known if part else set()
    if whole and not own <= said:
        return set()
    if own - said:
        # An omitted place type can change the subject ("Saint Louis" is not "Island of Saint-Louis").
        # Use a complete main name or an endpoint explicitly named by a route. Only remove formal
        # designations that leave a name in its own right, never the generic place words as a group.
        main = _HEAD.split(site.site, maxsplit=1)[0].split(",", 1)[0]
        main = re.split(r"\s+at\s+", main, maxsplit=1, flags=re.I)[0]
        route = re.search(r"\bfrom\s+(.+?)\s+to\s+(.+)$", main, re.I)
        short = re.sub(r"^(?:historic sanctuary|palace and park) of | national (?:monument|park)$",
                       "", _phrase(main))
        names = [main, short, *(route.groups() if route else ())]
        if not any(_tokens(part) == said for part in names):
            return set()
    if hits <= _words(site.states) and not known <= words:
        return set()
    return hits


def listed_id(url: str) -> int | None:
    """The site a World Heritage List page is about (https://whc.unesco.org/en/list/956), or None for any other
    page."""
    from urllib.parse import urlparse
    try:
        page = urlparse(url.strip())
    except ValueError:
        return None
    found = re.fullmatch(r"/(?:[a-z]{2}/)?list/(\d{1,5})/?", page.path or "")
    return int(found[1]) if found and (page.hostname or "").lower() == "whc.unesco.org" else None


class UNESCOSite(BaseModel):
    id_number: int
    site: str
    states: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    criteria_txt: str = ""
    category: str = ""
    date_inscribed: Optional[int] = None
    short_description: str = ""
    justification: str = ""
    url: str = ""


def _point(row: ET.Element) -> tuple[float | None, float | None]:
    """A direct position or the only distinct position in the List's collection of components."""
    def pair(element: ET.Element) -> tuple[float, float] | None:
        try:
            lat = float(element.findtext("latitude") or "")
            lon = float(element.findtext("longitude") or "")
        except ValueError:
            return None
        if -90 <= lat <= 90 and -180 <= lon <= 180 and (lat or lon):
            return lat, lon
        return None

    if direct := pair(row):
        return direct
    # A serial property may span countries. Neither the first point nor an
    # average identifies the component that a given story is about.
    points = {point for poi in row.findall("geolocations/poi") if (point := pair(poi))}
    return points.pop() if len(points) == 1 else (None, None)


def _read(path: Path) -> dict[int, "UNESCOSite"]:
    """The sites a list file names, by their number; none when it does not parse."""
    sites: dict[int, UNESCOSite] = {}
    try:
        tree = ET.parse(str(path))
        root = tree.getroot()
        for row in root.findall(".//row"):
            id_elem = row.find("id_number")
            if id_elem is None or not id_elem.text or not id_elem.text.strip().isdigit():
                continue
            site_id = int(id_elem.text.strip())

            def _text(elem_name: str) -> str:
                el = row.find(elem_name)
                if el is not None and el.text:
                    # Clean html tags if present
                    txt = re.sub(r"<[^>]+>", "", el.text).strip()
                    return txt
                return ""

            def _int(elem_name: str) -> Optional[int]:
                t = _text(elem_name)
                try:
                    return int(t) if t else None
                except ValueError:
                    return None

            latitude, longitude = _point(row)
            site = UNESCOSite(
                id_number=site_id,
                site=_text("site"),
                states=_text("states"),
                latitude=latitude,
                longitude=longitude,
                criteria_txt=_text("criteria_txt"),
                category=_text("category"),
                date_inscribed=_int("date_inscribed"),
                short_description=_text("short_description"),
                justification=_text("justification"),
                url=f"https://whc.unesco.org/en/list/{site_id}",
            )
            sites[site_id] = site
    except Exception as e:
        log.warning("Failed parsing UNESCO XML cache (%s).", e)

    return sites


def held_sites(path: Path | None = None) -> dict[int, "UNESCOSite"] | None:
    """The sites of the list this computer holds now (the cache by default), read once and without asking the
    network; None when it holds none. For a check over many records: has_dataset and an engine each read the
    whole file again."""
    path = path or CACHE_FILE
    try:
        return (_read(path) or None) if path.is_file() else None
    except OSError:
        return None


class UNESCOEngine:
    def __init__(self, cache_file: Optional[Path] = None, sites: dict[int, UNESCOSite] | None = None):
        """`sites`: a list read already (held_sites); the engine then reads no file and asks no network."""
        self.cache_file = cache_file or CACHE_FILE   # read at call time: the tests point it at a scratch folder
        self._sites: Optional[Dict[int, UNESCOSite]] = sites

    def _ensure_cache(self) -> Optional[Path]:
        """The cached UNESCO dataset, downloaded when missing, invalid or older than CACHE_TTL_DAYS; a stale one when the
        download fails; None when there is no valid dataset at all. Only a dataset that parses and lists at least one
        site is ever written or trusted: an empty stub written on a failed download was treated as fresh for 30 days
        (discovery saw no sites), and the next download is tried again after DOWNLOAD_RETRY_SECONDS, not 30 days."""
        path = self.cache_file
        valid = has_dataset(path)
        if valid and (time.time() - path.stat().st_mtime) <= CACHE_TTL_DAYS * 86400:
            return path
        failed = _failed_downloads.get(str(path))
        if failed is not None and time.time() - failed < DOWNLOAD_RETRY_SECONDS:
            return path if valid else None
        try:
            log.info("Downloading official UNESCO World Heritage dataset from %s...", UNESCO_XML_URL)
            resp = requests.get(
                UNESCO_XML_URL,
                timeout=30,
                headers={"User-Agent": "RelicAndRiddlePipeline/2.0 (Historical Research Project)"},
            )
            resp.raise_for_status()
            if not _rows(resp.content):
                raise ValueError("the download lists no sites")
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_name(path.name + ".partial")
            partial.write_bytes(resp.content)
            partial.replace(path)
            _failed_downloads.pop(str(path), None)
            log.info("Saved UNESCO dataset (%d bytes) to %s.", len(resp.content), path)
            return path
        except Exception as e:
            _failed_downloads[str(path)] = time.time()
            log.warning("Could not download UNESCO dataset (%s); %s.", e,
                        "using the cached one" if valid else "no sites until a download succeeds")
            return path if valid else None

    def load_sites(self) -> Dict[int, UNESCOSite]:
        """Loads and parses the UNESCO dataset into memory (empty, and tried again on the next call, when there is
        none)."""
        if self._sites is not None:
            return self._sites

        path = self._ensure_cache()
        if path is None:
            return {}
        sites = _read(path)
        self._sites = sites
        return sites

    def get_site_by_id(self, site_id: int) -> Optional[UNESCOSite]:
        return self.load_sites().get(site_id)

    def find_site(
        self,
        name: str,
        country: Optional[str] = None,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
    ) -> Optional[UNESCOSite]:
        """The inscribed site a free-text name refers to (same rules as match_topic)."""
        location = {"name": name, "country": country, "latitude": lat, "longitude": lon}
        return self.match_topic({"title": name, "location": location})

    def match_topic(self, topic: Dict[str, Any]) -> Optional[UNESCOSite]:
        """The inscribed site a topic is actually about, or None. Evidence from the wrong site is worse than none, so
        the topic has to NAME the site (_named): its title, or the title's head before a colon or a dash, must be made
        of the site's own words alone, every short word and number counted, one of them distinctive. One shared word
        is no evidence (rc104: "Spirit of St. Louis", the aircraft, took the Island of Saint-Louis in Senegal for
        "Louis", and "The U-2 Photographs of Cuba, 1962" a coffee landscape for "Cuba"): a title that says more than
        the site's name is about something at, from or named after the place.

        Where the topic is names a site too, with real coordinates only (a location name without them can be a whole
        province): its location name, or a part of it between commas, when that says the site's whole name ("Kailasa
        Temple, Ellora Caves"). A city or a region never does: "London" is where the Great Stink was, not the Tower.
        A topic whose title tells a story about a site pins the answer with location.unesco_id (a number, or null for
        "none"), as every topic added in Telegram does at its add."""
        loc = topic.get("location") or {}
        if "unesco_id" in loc:
            return self.get_site_by_id(int(loc["unesco_id"])) if loc["unesco_id"] is not None else None
        country = _country_key(loc.get("country") or "")
        lat, lon = loc.get("latitude", loc.get("lat")), loc.get("longitude", loc.get("lon"))
        located = lat is not None and lon is not None and (abs(float(lat)) > 1e-6 or abs(float(lon)) > 1e-6)
        title = topic.get("title", "")
        head = _HEAD.split(title, maxsplit=1)[0]
        # A single-word title prefix can simply set the scene for an event
        # ("Warsaw: The Uprising"). Only a complete site name suffices then.
        names = [(title, False), (head, head != title and len(_tokens(head)) == 1)]
        if located:
            names += [(part, True) for part in (loc.get("name") or "", *(loc.get("name") or "").split(","))]
        given = [(name, whole) for name, whole in names if _words(name) - GENERIC_WORDS]
        if not given:
            return None
        best, best_key = None, None
        for site in self.load_sites().values():
            if country and country not in _country_key(site.states):
                continue
            # Exact words only: a one-letter difference can be a transliteration (Nazca/Nasca)
            # or a different place (Zhang/Chang'an); such topics pin location.unesco_id instead.
            hits = max((_named(name, site, whole) for name, whole in given), key=len)
            if not hits:
                continue
            key = (len(hits), difflib.SequenceMatcher(None, _fold(title), _fold(site.site)).ratio())
            if best_key is None or key > best_key:
                best, best_key = site, key
        return best

    def as_evidence(self, site: UNESCOSite) -> List[Dict[str, Any]]:
        """
        Formats official UNESCO registry data as Tier 1 quotes for fact_sheet.py.
        """
        quotes: List[Dict[str, Any]] = []
        if site.short_description:
            quotes.append({
                "url": site.url,
                "tier": 1,
                "quote": f"UNESCO World Heritage Site #{site.id_number} ({site.site}): {site.short_description}",
            })
        if site.justification:
            quotes.append({
                "url": site.url,
                "tier": 1,
                "quote": f"UNESCO Inscription Criteria ({site.criteria_txt}): {site.justification}",
            })
        if site.date_inscribed:
            quotes.append({
                "url": site.url,
                "tier": 1,
                "quote": f"Inscribed on the UNESCO World Heritage List in {site.date_inscribed} under criteria {site.criteria_txt}.",
            })
        return quotes
