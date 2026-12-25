"""
src/unesco.py
=============
Automated ingestion and querying of the official UNESCO World Heritage Open Dataset.
Dataset source: UNESCO's open data service, dataset whc001 (https://data.unesco.org/explore/dataset/whc001/, CC BY-SA
4.0). Until rc92 it was the list's own XML address, https://whc.unesco.org/en/list/xml/, which answered HTTP 403 to a
plain client on 24 December 2026. The copy kept on disk is still that XML (id_number, site, states...), so every
release reads it.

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


def _clean_title(title: str) -> str:
    """Accent-free, punctuation-free, single-spaced lowercase, for matching site names."""
    import unicodedata
    folded = "".join(ch for ch in unicodedata.normalize("NFKD", title or "") if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", folded.lower()).split())

log = logging.getLogger(__name__)

OPEN_DATA_URL = "https://data.unesco.org/api/explore/v2.1/catalog/datasets/whc001/records"
# The dataset's fields read here -> the kept copy's names, as the service answered on 24 December 2026
OPEN_DATA_FIELDS = {"id_no": "id_number", "name_en": "site", "states_names": "states", "criteria_txt": "criteria_txt",
                    "date_inscribed": "date_inscribed", "short_description_en": "short_description"}
OPEN_DATA_PAGE = 100   # records in one answer: the service's most
CARRIED = ("category", "justification")   # not read from the service: kept from the copy on disk, site by site
SMALLEST_SHARE = 0.9   # a new list with fewer sites than this share of the copy on disk is not taken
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


def _site_row(record: dict) -> ET.Element:
    """One record of the open data service as a row of the kept copy. A site with one point gets its coordinates; one
    with several parts gets none, as no part stands for the whole."""
    row = ET.Element("row")
    for field, name in OPEN_DATA_FIELDS.items():
        value = record.get(field)
        ET.SubElement(row, name).text = ",".join(map(str, value)) if isinstance(value, list) else str(value or "")
    points = (((record.get("coordinates") or {}).get("geometry") or {}).get("coordinates")) or []
    if len(points) == 1 and len(points[0]) == 2:   # GeoJSON: longitude first
        ET.SubElement(row, "longitude").text, ET.SubElement(row, "latitude").text = map(str, points[0])
    return row


def _download(old: bytes = b"") -> bytes:
    """The whole list from the open data service, as the kept copy's XML, with CARRIED taken from the copy on disk
    (`old`). Raises on any failed request and on a list that is not whole: a page missing, a site twice, or far fewer
    sites than `old` holds."""
    rows: dict[str, ET.Element] = {}
    offset, total = 0, 1
    while offset < total:
        resp = requests.get(OPEN_DATA_URL, timeout=30, params={
            "select": ",".join([*OPEN_DATA_FIELDS, "coordinates"]), "order_by": "id_no", "limit": OPEN_DATA_PAGE,
            "offset": offset}, headers={"User-Agent": "RelicAndRiddlePipeline/2.0 (Historical Research Project)"})
        resp.raise_for_status()
        answer = resp.json()
        total, records = int(answer["total_count"]), answer["results"]
        if not records:
            break
        rows.update((str(record["id_no"]), _site_row(record)) for record in records)
        offset += len(records)
    if not rows or len(rows) != total:
        raise ValueError(f"the download lists {len(rows)} of {total} sites")
    if len(rows) < _rows(old) * SMALLEST_SHARE:
        raise ValueError(f"the download lists {len(rows)} sites, the copy on disk {_rows(old)}")
    for kept in ET.fromstring(old).iter("row") if _rows(old) else ():
        row = rows.get((kept.findtext("id_number") or "").strip())
        if row is None:
            continue
        for name in CARRIED:
            ET.SubElement(row, name).text = kept.findtext(name) or ""
    root = ET.Element("query")
    root.extend(rows.values())
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def has_dataset(path: Optional[Path] = None) -> bool:
    """Whether `path` (the cache by default) holds a real UNESCO dataset: it parses and lists at least one site."""
    path = path or CACHE_FILE
    try:
        return path.is_file() and _rows(path.read_bytes()) > 0
    except OSError:
        return False
# The engineering themes the Ideas panel offers (Ideas → UNESCO marvels), each with the words that place a site in it.
THEME_KEYWORDS = {
    "subterranean": ["subterranean", "underground", "cave", "hypogeum", "catacomb", "salt", "mine", "tunnel", "quarry"],
    "hydraulic": ["aqueduct", "canal", "hydraulic", "qanat", "cistern", "dam", "reservoir", "water"],
    "megalithic": ["megalith", "monolith", "obelisk", "pyramid", "temple", "acropolis", "basalt", "stone"],
    "metallurgy": ["kiln", "metallurgy", "iron", "bronze", "copper", "forge", "smelt"],
}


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
    "monolith", "manuscript", "mechanism", "headquarters", "peninsula", "shipwreck", "plain", "plateau",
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


class UNESCOEngine:
    def __init__(self, cache_file: Optional[Path] = None):
        self.cache_file = cache_file or CACHE_FILE   # read at call time: the tests point it at a scratch folder
        self._sites: Optional[Dict[int, UNESCOSite]] = None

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
            log.info("Downloading official UNESCO World Heritage dataset from %s...", OPEN_DATA_URL)
            content = _download(path.read_bytes() if valid else b"")
            if not _rows(content):   # as it will be read back: a character XML does not allow is found here
                raise ValueError("the download lists no sites")
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_name(path.name + ".partial")
            partial.write_bytes(content)
            partial.replace(path)
            _failed_downloads.pop(str(path), None)
            log.info("Saved UNESCO dataset (%d bytes) to %s.", len(content), path)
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
        sites: Dict[int, UNESCOSite] = {}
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

                def _float(elem_name: str) -> Optional[float]:
                    t = _text(elem_name)
                    try:
                        return float(t) if t else None
                    except ValueError:
                        return None

                def _int(elem_name: str) -> Optional[int]:
                    t = _text(elem_name)
                    try:
                        return int(t) if t else None
                    except ValueError:
                        return None

                site = UNESCOSite(
                    id_number=site_id,
                    site=_text("site"),
                    states=_text("states"),
                    latitude=_float("latitude"),
                    longitude=_float("longitude"),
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
        """The inscribed site a topic is actually about, or None. Evidence from the wrong site is
        worse than none, so a match needs the site's own name to share a distinctive word with the
        topic's title, or with its location name when the topic has real coordinates (a location
        name without them can be a whole province). Cities and regions never match on their own:
        they find the site's surroundings, not the site. A topic can pin the answer with
        location.unesco_id (a number, or null for "none")."""
        loc = topic.get("location") or {}
        if "unesco_id" in loc:
            return self.get_site_by_id(int(loc["unesco_id"])) if loc["unesco_id"] is not None else None
        country = _country_key(loc.get("country") or "")
        lat, lon = loc.get("latitude", loc.get("lat")), loc.get("longitude", loc.get("lon"))
        located = lat is not None and lon is not None and (abs(float(lat)) > 1e-6 or abs(float(lon)) > 1e-6)
        wanted = _distinctive(topic.get("title", ""))
        if located:
            wanted |= _distinctive(loc.get("name") or "")
        if not wanted:
            return None
        best, best_key = None, None
        for site in self.load_sites().values():
            if country and country not in _country_key(site.states):
                continue
            # Exact words only: a one-letter difference can be a transliteration (Nazca/Nasca)
            # or a different place (Zhang/Chang'an); such topics pin location.unesco_id instead.
            hits = _distinctive(site.site) & wanted
            if not hits:
                continue
            key = (len(hits), difflib.SequenceMatcher(None, _fold(topic.get("title", "")), _fold(site.site)).ratio())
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

    def discover_engineering_wonders(
        self,
        limit: int = 5,
        offset: int = 0,
        sub_theme: Optional[str] = None,
        exclude_titles: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Autonomously discovers unqueued ancient engineering wonders from official
        UNESCO Criterion (i) and (iv) inscriptions.
        """
        sites = self.load_sites().values()
        candidates: List[Dict[str, Any]] = []
        # Both sides normalised the same way: an accented or hyphenated name ("Pyrénées - Mont Perdu")
        # never matched its own exclusion, so an added or skipped marvel kept coming back.
        exclude = {c for c in (_clean_title(t) for t in (exclude_titles or [])) if c}

        target_keywords = THEME_KEYWORDS.get(sub_theme.lower()) if sub_theme and sub_theme.lower() in THEME_KEYWORDS else [
            kw for kws in THEME_KEYWORDS.values() for kw in kws
        ]

        matched_index = 0
        for s in sites:
            crit = s.criteria_txt or ""
            if "(i)" not in crit and "(iv)" not in crit:
                continue

            clean_title = _clean_title(s.site)
            if any(ex in clean_title or clean_title in ex for ex in exclude):
                continue

            text = (s.site + " " + s.short_description + " " + s.justification).lower()
            matched = [k for k in target_keywords if k in text]
            if not matched:
                continue

            if matched_index < offset:
                matched_index += 1
                continue

            matched_index += 1
            candidates.append({
                "id_number": s.id_number,
                "title": s.site,
                "country": s.states,
                "latitude": s.latitude,
                "longitude": s.longitude,
                "criteria": s.criteria_txt,
                "short_description": s.short_description,
                "matched_keywords": matched,
                "url": s.url or f"https://whc.unesco.org/en/list/{s.id_number}",
            })
            if len(candidates) >= limit:
                break

        return candidates
