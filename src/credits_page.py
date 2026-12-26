"""
src/credits_page.py
===================
The public credits page of each episode, which lets its captions carry one short credit line (rc91, owner's decision
2026-12-24; src/short_caption.py writes the line).

A small static site that several channels share: this channel's section (CREDITS_PAGE_CHANNEL_SLUG) holds one
folder per episode (`<slug>/index.html`, plain HTML made from `<slug>/credits.json` beside it) and the section's own
index. Only that section is ever written; another channel's files and the root index are not ours. No script, no
tracker, nothing loaded from elsewhere. GitHub Pages serves it from a branch, which is read and written through GitHub's
API with one token (src/github_branch.py): no git, no key file.

  record_of      one version of an episode as the page states it, from the run's provenance ledger: every photo with its
                 title, author, notice, source, licence and what was changed; the music; the share-alike licence
  update         writes that version into the site. A slug belongs to one episode for good; another version of the
                 episode joins its page, and an older version stays while it is posted or may still be
  publish_pages  update, then one commit on the branch (never forced)
  live           what the page at an address says NOW, read over HTTPS by its content, or why it cannot be relied on
  Page.carries   whether it holds a required credit whole, in the section of this very run

Fail safe: nothing here makes a post wait or go without a credit. While the page is not set up, not live or not
complete, the post carries its full credits (publishable.short_copy_now returns None).
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import os
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import requests

from . import config
from .atomic_files import write_json
from .github_branch import FILE, Branch, PageProblem, There, TryAgain, Unanswered, blob_sha, within

log = logging.getLogger(__name__)

DATA = "credits.json"
SCHEMA = 1
SLUG_MAX = 24                               # a caption shows the address, and it counts toward the limits
PUSHES = 4                                  # tries, each on top of what other channels pushed meanwhile
PUBLISH_SECONDS = 180                       # the whole of one publishing, all its tries together
TOKEN_WARN_DAYS = 14                        # the token's end is said this long before
VIDEO_CHANGES = "Cropped, with motion and text added in the video; cropped, with text added in picture posts."
DRAWN_CHANGES = "Used as a reference for a drawn illustration, which was then cropped, with motion and text added."
PICTURE_CHANGES = "Cropped, with text added in picture posts."
SHARE_ALIKE = ("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/")
# What we offer when a share-alike picture is used, whole (rc92): our edit of the pictures, never the sound, which our
# voice and music providers' terms do not let us pass on. The licence's name is the link.
SHARE_ALIKE_WORDS = (
    "Our edit of the pictures in this video (crops, movement, layout, maps and text) is licensed CC BY-SA 4.0. The "
    "slides of its picture posts are licensed the same way. Each photo and clip keeps its own licence, listed below. "
    "The voice, music and sound effects are not covered by this licence and keep their own terms. Our name and logo "
    "are not covered either.")
OWN_PHOTO = "Our own photograph"
FRESH_SECONDS, FAILED_SECONDS = 120, 30     # how long one reading of a live page is relied on
MAX_BYTES = 4 * 1024 * 1024
READ_SECONDS = 20                           # the whole reading of a page, however slowly it comes
_CACHE: dict[str, tuple[float, Any]] = {}


# ---------------------------------------------------------------- the settings
def setup_problem() -> str:
    """Why short captions are off ("" when they are on): the site's address and this channel's section and
    name are all needed."""
    base = config.CREDITS_PAGE_BASE_URL
    if not base:
        return "no credits page is set up (CREDITS_PAGE_BASE_URL is empty)"
    try:
        parts = urlsplit(base)
        plain = (parts.scheme == "https" and "." in (parts.hostname or "") and not parts.query and not parts.fragment
                 and not parts.username and parts.port in (None, 443) and not re.search(r"\s", base))
    except ValueError:
        plain = False
    if not plain:
        return "CREDITS_PAGE_BASE_URL is not a plain https address"
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?", config.CREDITS_PAGE_CHANNEL_SLUG):
        return "CREDITS_PAGE_CHANNEL_SLUG is not a section name (small letters, digits, hyphens)"
    if not config.CREDITS_PAGE_CHANNEL_NAME:
        return "CREDITS_PAGE_CHANNEL_NAME is empty"
    if config.CREDITS_PAGE_GIT_BRANCH in ("main", "master"):
        return "CREDITS_PAGE_GIT_BRANCH is main or master: the pages have a publishing branch of their own"
    return ""


def enabled() -> bool:
    return not setup_problem()


def section_dir(site: Path | None = None) -> Path:
    """This channel's folder in the site: everything written goes in here."""
    return Path(site or config.CREDITS_SITE_DIR) / (config.CREDITS_PAGE_CHANNEL_SLUG or "channel")


def address_of(slug: str) -> str:
    return f"{config.CREDITS_PAGE_BASE_URL}/{config.CREDITS_PAGE_CHANNEL_SLUG}/{slug}"


def printed(address: str) -> str:
    """The address as a caption shows it: without its scheme (a caption's address is read, not clicked)."""
    return address.removeprefix("https://")


# ---------------------------------------------------------------- one episode's record
def _key(value: str) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()[:12]


def version_id(run_id: str) -> str:
    """A run on the public page: a digest, never its internal name."""
    return "v" + _key(run_id)


def _short(name: str, most: int) -> str:
    """A page name of at most `most` characters: whole words of it while one fits. One that is cut ends in four
    characters of the whole name's digest, so that two long names that begin alike differ from the first card on."""
    if len(name) > most:
        return f"{_begin(name, most - 5)}-{hashlib.sha256(name.encode('utf-8')).hexdigest()[:4]}"
    return name


def _begin(name: str, most: int) -> str:
    cut = name[:most + 1].rsplit("-", 1)[0] if len(name) > most else name
    return re.sub(r"(?:-(?:the|of|and|a|an|in|at|to|for))+$", "", (cut if len(cut) <= most else name[:most]).strip("-"))


def slug_for(topic_id: str, section: Path | None = None) -> str:
    """The episode's folder in this channel's section: from its topic's id, at most SLUG_MAX characters, the same each
    time; a number is added only where the section already gives that name to another episode."""
    site = Path(section or section_dir())
    base = re.sub(r"[^a-z0-9]+", "-", str(topic_id or "").lower()).strip("-") or "episode"
    for n in range(1, 1000):
        slug = _short(base, SLUG_MAX) if n == 1 else f"{_short(base, SLUG_MAX - 1 - len(str(n)))}-{n}"
        if not (site / slug).exists():
            return slug
        try:
            owner = json.loads((site / slug / DATA).read_text(encoding="utf-8")).get("episode")
        except (OSError, ValueError, AttributeError):
            continue                       # not one of ours, or unreadable: never taken over
        if owner == _key(topic_id):
            return slug
    raise PageProblem(f"no free page name for {base}")


# Marks that change the order text is shown in: one in an uploader's title could make a page read otherwise than it is
_DIRECTION = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def _plain(value: Any) -> str:
    """A record's free text for the page: no markup, one line, no e-mail address."""
    from .credits import _EMAIL
    text = html.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))
    return " ".join(_EMAIL.sub("", text).split())


def photo_entry(record: dict[str, Any], changes: str = VIDEO_CHANGES) -> dict[str, str]:
    """A photo as the page credits it. Its title is whole (a caption's credit caps it); its notice is the artist field
    where that says more than the name (parties and notices the licensor supplied)."""
    from .credits import AUTHOR_AT_SOURCE, _credit_url, _licence_link, named_author, sanitise_credit_text
    author, stated = named_author(record), _plain(record.get("artist"))
    licence = sanitise_credit_text(record.get("license")) or "Unknown"
    source = _credit_url(record.get("source_url"))
    own = bool(record.get("own_work")) or str(record.get("source_url") or "").strip().lower().startswith("own work")
    title = re.sub(r"^File:\s*", "", sanitise_credit_text(record.get("title")))
    link = _licence_link(licence, source, record.get("license_url"))
    return {"title": title or "Untitled", "author": author or AUTHOR_AT_SOURCE,
            "notice": stated if stated and stated.casefold() != author.casefold() else "",
            "source": "" if own and source == "Unknown" else source, "licence": licence,
            "licence_url": "" if link == "Unknown" and own else link, "changes": changes}


def music_entry(record: dict[str, Any]) -> dict[str, str]:
    from .credits import AUTHOR_AT_SOURCE, _credit_url, sanitise_credit_text
    from .music import MUSIC_EDITED, attribution_licence
    return {"title": sanitise_credit_text(record.get("title")) or "Untitled",
            "author": sanitise_credit_text(record.get("creator")) or AUTHOR_AT_SOURCE,
            "notice": "", "source": _credit_url(record.get("source_url")),
            "licence": attribution_licence(record) or sanitise_credit_text(record.get("license")) or "Unknown",
            "licence_url": _credit_url(record.get("license_url")),
            "changes": MUSIC_EDITED[:1].upper() + MUSIC_EDITED[1:] + "."}


def _same_photo(entry: dict[str, str]) -> tuple[str, ...]:
    return tuple(entry[k] for k in ("title", "author", "notice", "source", "licence", "licence_url"))


def picture_records(run_dir: Path) -> list[dict[str, Any]]:
    """The credit records of the photos the run's carousel and Facebook gallery show, or may be drawn from while they
    are not drawn yet (carousel_lazy's plan)."""
    from .carousel_lazy import PLAN
    from .multi_format import photo_credit, slide_photos
    run_dir = Path(run_dir)
    photos = [p for folder in ("carousel", "carousel_fb") for s in sorted((run_dir / folder).glob("*_slide_*.jpg"))
              for p in slide_photos(s)]
    if not photos:
        try:
            stills = json.loads((run_dir / PLAN).read_text(encoding="utf-8")).get("stills") or []
            photos = [Path(str(s["path"])) for s in stills if isinstance(s, dict) and s.get("path")]
        except (OSError, ValueError, AttributeError):
            photos = []
    return [r for p in dict.fromkeys(photos) for r in [photo_credit(p)] if r]


def record_of(run_id: str, run_dir: Path) -> dict[str, Any]:
    """The page's section for one run. Raises PageProblem when its ledger cannot be read or a credit the licences ask
    for is incomplete: a page never states half a credit."""
    from .credits import (
        COVER_ASSETS,
        _bed_record,
        _reference_records,
        incomplete_credit,
        is_share_alike,
        required_credits,
    )
    try:
        data = json.loads((Path(run_dir) / "provenance.json").read_text(encoding="utf-8"))
        required = required_credits(data, Path(run_dir))
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as e:
        raise PageProblem(f"the episode's provenance record could not be read ({type(e).__name__})") from e
    for item in required:
        lacking = incomplete_credit(item)
        if lacking:
            raise PageProblem(f"a credit lacks {lacking}")
    photos: dict[tuple[str, ...], dict[str, str]] = {}
    cover = {"assets": data.get(COVER_ASSETS) or []}
    groups = ((data.get("assets") or [], VIDEO_CHANGES), (_reference_records(data), DRAWN_CHANGES),
              (cover["assets"], PICTURE_CHANGES), (_reference_records(cover), DRAWN_CHANGES),
              (picture_records(run_dir), PICTURE_CHANGES))
    for records, changes in groups:
        for record in records:
            if isinstance(record, dict) and record.get("license"):
                entry = photo_entry(record, record.get("changes") or changes)   # a film clip states its own
                photos.setdefault(_same_photo(entry), entry)
    music = [music_entry(t) for t in _bed_record(data, Path(run_dir)).get("sources") or []
             if isinstance(t, dict) and t.get("title")]
    return {"id": version_id(run_id), "date": str(data.get("generated_at") or "")[:10],
            "photos": list(photos.values()), "music": music,
            "share_alike": any(is_share_alike(p["licence"]) for p in photos.values())}


# ---------------------------------------------------------------- the pages
_CSS = ("body{font:17px/1.55 system-ui,sans-serif;max-width:44rem;margin:0 auto;padding:1.25rem;color:#1b1b1b;"
        "background:#fff}h1{font-size:1.55rem;line-height:1.25}h2{font-size:1.2rem;margin-top:2.2rem}"
        "h3{font-size:1.05rem}h4{font-size:1rem;margin:0 0 .3rem;overflow-wrap:anywhere}"
        "ul.credits{list-style:none;padding:0}ul.credits>li{border-top:1px solid #767676;padding:.9rem 0}"
        "dl{margin:0}dl div{margin:.15rem 0}dt{display:inline;font-weight:600}dt::after{content:': '}"
        "dd{display:inline;margin:0;overflow-wrap:anywhere}a{color:#0b4f8a}"
        "footer{border-top:2px solid #767676;margin-top:2rem;padding-top:.8rem;overflow-wrap:anywhere}"
        "@media(prefers-color-scheme:dark){body{color:#eee;background:#161616}a{color:#8cc4ff}}")


def _e(text: Any) -> str:
    return html.escape(_DIRECTION.sub("", str(text or "")), quote=True)


def _link(url: str, text: str = "") -> str:
    return f'<a href="{_e(url)}">{_e(text or url)}</a>' if re.match(r"https?://", url or "") else _e(text or url)


def _document(title: str, main: str) -> str:
    title = f"{title} | {config.CREDITS_PAGE_CHANNEL_NAME}".rstrip(" |")
    # The owner's address exactly as configured, a "+tag" included ("+" is %2B in the link, or a mail program may read a
    # space). None configured: no line, and never another address in its place.
    contact = config.CREDITS_CONTACT
    how = (f'<a href="mailto:{quote(contact, safe="@")}">{_e(contact)}</a>'
           if re.fullmatch(r"[^\s@/]+@[^\s@/]+", contact) else _link(contact))
    footer = (f"<footer><p>How to ask for a correction: write to {how} and name the photo or the track.</p></footer>\n"
              if contact else "")
    return ('<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">\n'
            f'<meta name="referrer" content="no-referrer">\n<title>{_e(title)}</title>\n<style>{_CSS}</style>\n'
            f"</head>\n<body>\n<main>\n{main}</main>\n{footer}</body>\n</html>\n")


def _credit_html(entry: dict[str, str]) -> str:
    rows = [("Author", _e(entry["author"])), ("Notice", _e(entry["notice"])),
            ("Source", _link(entry["source"]) if entry["source"] else OWN_PHOTO),
            ("Licence", _link(entry["licence_url"], entry["licence"])), ("Changes", _e(entry["changes"]))]
    return (f"<li>\n<h4>{_e(entry['title'])}</h4>\n<dl>\n"
            + "".join(f"<div><dt>{name}</dt> <dd>{value}</dd></div>\n" for name, value in rows if value)
            + "</dl>\n</li>\n")


def page_html(episode: dict[str, Any]) -> str:
    """An episode's page from its record: a section for each version, newest first, each one complete."""
    channel = _e(config.CREDITS_PAGE_CHANNEL_NAME)
    main = [f'<h1>{channel}: {_e(episode["title"])}</h1>\n'   # first: a caption's short address names neither
            "<p>Credits: the photos and music of this episode's posts, with their authors and licences.</p>\n"
            f'<p><a href="../">{channel}: all episodes</a></p>\n']
    for version in episode["versions"]:
        main.append(f'<section id="{_e(version["id"])}">\n<h2>Version of {_e(version["date"] or "an unrecorded date")}'
                    "</h2>\n")
        if version["share_alike"]:
            before, after = SHARE_ALIKE_WORDS.split(SHARE_ALIKE[0], 1)
            main.append(f"<p>{_e(before)}{_link(SHARE_ALIKE[1], SHARE_ALIKE[0])}{_e(after)}</p>\n")
        clips = any("sound removed" in p["changes"] for p in version["photos"])   # footage.CLIP_CHANGES
        for kind, name in (("photos", "Photos and film clips" if clips else "Photos"), ("music", "Music")):
            if version[kind]:
                main.append(f'<h3>{name}</h3>\n<ul class="credits {kind}">\n'
                            + "".join(_credit_html(e) for e in version[kind]) + "</ul>\n")
        if not version["photos"] and not version["music"]:
            main.append("<p>No photo or music of another author.</p>\n")
        main.append("</section>\n")
    return _document(f"Credits: {episode['title']}", "".join(main))


def index_html(episodes: list[tuple[str, dict[str, Any]]]) -> str:
    rows = "".join(f'<li><a href="{_e(slug)}/">{_e(episode["title"])}</a></li>\n'
                   for slug, episode in sorted(episodes, key=lambda e: e[1]["title"].casefold()))
    channel = _e(config.CREDITS_PAGE_CHANNEL_NAME)
    return _document("Photo and music credits", '<p><a href="../">All channels</a></p>\n'
                     f"<h1>{channel}: photo and music credits</h1>\n<p>Every episode has its own page.</p>\n"
                     f"<ul>\n{rows}</ul>\n")


# ---------------------------------------------------------------- reading a page back
def _squash(text: str) -> str:
    return " ".join(_DIRECTION.sub("", text or "").split())


class _Reader(HTMLParser):
    """The credits a page shows, by its visible text and links: {section id: {"photos", "music", "links"}}."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.sections: dict[str, dict[str, list[Any]]] = {}
        self._section: dict[str, list[Any]] | None = None
        self._kind = ""
        self._item: dict[str, str] | None = None
        self._into = ""
        self._label = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        said = {k: v or "" for k, v in attrs}
        if tag == "section":
            self._section = self.sections.setdefault(said.get("id", ""), {"photos": [], "music": [], "links": [],
                                                                           "words": []})
        elif self._section is None:
            return
        elif tag == "ul":
            self._kind = next((k for k in ("photos", "music") if k in said.get("class", "").split()), "")
        elif tag == "li" and self._kind:
            self._item = {}
        elif tag == "h4" and self._item is not None:
            self._into = "title"
        elif tag == "dt" and self._item is not None:
            self._label, self._into = "", "label"
        elif tag == "dd" and self._item is not None:
            self._into = _squash(self._label).lower()
        elif tag == "a":
            if self._item is None:
                self._section["links"].append(said.get("href", ""))
            elif self._into:
                self._item[self._into + "_href"] = said.get("href", "")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("h4", "dt", "dd"):
            self._into = ""
        elif tag == "li" and self._item is not None and self._section is not None:
            self._section[self._kind].append({k: _squash(v) for k, v in self._item.items()})
            self._item = None
        elif tag == "ul":
            self._kind = ""
        elif tag == "section":
            self._section = None

    def handle_data(self, data: str) -> None:
        if self._into == "label":
            self._label += data
        elif self._into and self._item is not None:
            self._item[self._into] = self._item.get(self._into, "") + data
        elif self._section is not None and self._item is None:
            self._section["words"].append(data)


def _holds(shown: dict[str, str], entry: dict[str, str]) -> bool:
    """Whether a credit as a page shows it is this one whole: every field, both links, and what was changed."""
    return (shown.get("title") == _squash(entry["title"]) and shown.get("author") == _squash(entry["author"])
            and shown.get("notice", "") == _squash(entry["notice"])
            and shown.get("licence") == _squash(entry["licence"]) and bool(shown.get("changes"))
            and shown.get("source_href", "") == entry["source"] and bool(shown.get("source"))
            and shown.get("licence_href", "") == entry["licence_url"])


@dataclass
class Page:
    """What the page at `address` says of one run's version, read from its HTML."""

    address: str
    section: dict[str, list[Any]] | None = field(default=None)

    @classmethod
    def read(cls, address: str, text: str, run_id: str) -> Page:
        reader = _Reader()
        reader.feed(text)
        reader.close()
        return cls(address, reader.sections.get(version_id(run_id)))

    def carries(self, item: dict[str, Any]) -> bool:
        """Whether the page holds a required credit (credits.required_credits' item) whole."""
        if self.section is None:
            return False
        record = item.get("record") or {}
        if item["kind"] == "image":
            changes = record.get("changes")   # a film clip's own, stated as it is
            return any(_holds(shown, photo_entry(record)) and changes in (None, shown["changes"])
                       for shown in self.section["photos"])
        if item["kind"] == "music":
            return any(_holds(shown, music_entry(record)) for shown in self.section["music"])
        if item["kind"] == "share_alike":
            words = _squash("".join(self.section.get("words") or []))
            return SHARE_ALIKE[1] in self.section["links"] and SHARE_ALIKE_WORDS in words
        return item["kind"] in ("adapted", "clips_adapted") and all(p.get("changes") for p in self.section["photos"])

    def missing(self, required: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [item for item in required if not self.carries(item)]


# ---------------------------------------------------------------- the live page
def _fetch(address: str) -> str:
    """The page's HTML as the public gets it, or PageProblem, within READ_SECONDS whatever the server does."""
    until = time.monotonic() + READ_SECONDS
    return within(READ_SECONDS, lambda opened: _read(address, until, opened),
                  PageProblem("the credits page came too slowly"))


def _read(address: str, until: float, opened: list[Any]) -> str:
    """_fetch's reading. Every hop is https on the address's own host. `opened`: the answer, once its body is read."""
    from .url_guard import RefusedURL, follow
    host = urlsplit(address).hostname

    def ours(url: str) -> bool:
        parts = urlsplit(url)
        return parts.scheme == "https" and parts.hostname == host and parts.port in (None, 443)
    try:
        answer: Any = follow(address, requests.get, ours, 3, timeout=(5, 15), stream=True,
                             headers={"User-Agent": "Mozilla/5.0 (credits page check)", "Cache-Control": "no-cache"})
        opened.append(answer)
        try:
            if answer.status_code != 200:
                raise PageProblem(f"the credits page answered HTTP {answer.status_code}")
            body = b""
            for chunk in answer.iter_content(65536):
                body += chunk
                if time.monotonic() > until:
                    raise PageProblem("the credits page came too slowly")
                if len(body) > MAX_BYTES:
                    raise PageProblem("the credits page is larger than expected")
        finally:
            answer.close()
    except RefusedURL as e:
        raise PageProblem("the credits page leads to an address that is not https on its own host") from e
    except requests.RequestException as e:
        raise PageProblem(f"the credits page could not be read ({type(e).__name__})") from e
    return body.decode("utf-8", "replace")


def live(address: str, run_id: str) -> Page:
    """The live page's section for `run_id`; one reading serves for FRESH_SECONDS. Raises PageProblem."""
    at, held = _CACHE.get(address, (0.0, None))
    if held is None or time.monotonic() - at > (FAILED_SECONDS if isinstance(held, PageProblem) else FRESH_SECONDS):
        try:
            held = _fetch(address)
        except PageProblem as e:
            held = e
        _CACHE[address] = (time.monotonic(), held)
    if isinstance(held, PageProblem):
        raise PageProblem(str(held))
    try:
        return Page.read(address, held, run_id)
    except Exception as e:  # noqa: BLE001 - html.parser raises what it likes on a broken page (an AssertionError, say)
        raise PageProblem(f"the credits page could not be understood ({type(e).__name__})") from e


def forget(address: str) -> None:
    _CACHE.pop(address, None)


# ---------------------------------------------------------------- the site's files
def _write(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    held = path.with_name(path.name + ".new")
    held.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))   # line ends stay LF
    os.replace(held, path)


def _episodes(section: Path) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for file in sorted(Path(section).glob(f"*/{DATA}")):
        try:
            out.append((file.parent.name, json.loads(file.read_text(encoding="utf-8"))))
        except (OSError, ValueError) as e:
            raise PageProblem(f"the site's record {file.parent.name}/{DATA} cannot be read") from e
    return out


def render(section: Path) -> None:
    """Every page of the section and the section's index, written again from the records beside them."""
    episodes = _episodes(section)
    for slug, episode in episodes:
        _write(Path(section) / slug / "index.html", page_html(episode))
    _write(Path(section) / "index.html", index_html(episodes))


def _everything_stands(_id: str) -> bool:
    return True


def update(section: Path, topic_id: str, title: str, version: dict[str, Any],
           stands: Callable[[str], bool] = _everything_stands) -> str:
    """Puts one version on its episode's page; returns the slug. An older version stays while `stands(its id)` says a
    post of it is up or may still come."""
    slug = slug_for(topic_id, section)
    file = Path(section) / slug / DATA
    episode = json.loads(file.read_text(encoding="utf-8")) if file.is_file() else {"versions": []}
    older = [v for v in episode["versions"] if v["id"] != version["id"] and stands(v["id"])]
    versions = sorted([version, *older], key=lambda v: v["date"], reverse=True)
    file.parent.mkdir(parents=True, exist_ok=True)
    write_json(file, {"schema": SCHEMA, "episode": _key(topic_id), "title": _plain(title) or slug,
                      "versions": versions})
    return slug


# ---------------------------------------------------------------- the branch the site is served from
def _branch(until: float) -> Branch:
    return Branch(config.CREDITS_PAGE_GIT_REMOTE, config.CREDITS_PAGE_GIT_BRANCH, config.CREDITS_PAGE_TOKEN, until)


def _refresh(section: Path, branch: Branch, there: There) -> None:
    """This channel's folder as the branch has it now: what differs is fetched, what the branch does not have goes (a
    publishing that failed left it)."""
    for name in there.folders:   # one that holds only files of another kind too: its name is taken (slug_for)
        (section / name).mkdir(parents=True, exist_ok=True)
    whole = section.resolve()
    for at, folders, files in os.walk(section, topdown=False):
        if Path(at).resolve() != whole / Path(at).relative_to(section):   # a link: nothing behind it is ours to delete
            raise PageProblem("this host's copy of the credits pages holds a link to another folder")
        for file in (Path(at) / name for name in files):
            if file.relative_to(section).as_posix() not in there.files:
                file.unlink()
        for folder in (Path(at) / name for name in folders):
            if folder.relative_to(section).as_posix() not in there.folders:
                folder.rmdir()
    for path, sha in there.files.items():
        file = section / path
        if not file.is_file() or blob_sha(file.read_bytes()) != sha:
            _write(file, branch.blob(sha))


def token_ends(write: bool = False) -> datetime | None:
    """Reads the publishing branch with the token (`write`: and proves that it may write, leaving nothing on a branch),
    and says when GitHub ends the token (None: it gave no date). Raises PageProblem when it may not."""
    branch = _branch(time.monotonic() + 2 * READ_SECONDS)
    branch.head()
    if write:
        branch.may_write()
    return branch.token_ends


def token_report() -> str:
    """`credits-pages status`: whether the pages can be published, and when the token ends."""
    try:
        ends = token_ends(write=True)
    except PageProblem as e:
        return f"The pages cannot be published: {e}."
    left = (ends.date() - datetime.now(UTC).date()).days if ends else None
    return (f"The token can read the branch {config.CREDITS_PAGE_GIT_BRANCH} and may write to the repository. "
            + ("GitHub gave no date on which it ends." if ends is None or left is None else
                               f"It ends on {ends.date().isoformat()}, in {left} days."
                               + (" Make a new one now." if left <= TOKEN_WARN_DAYS else "")))


TOKEN_NOTICE = "credits_page_token_notice"


def notify_token(db: Any, bot: Any, today: date | None = None) -> str:
    """The daemon's look at the token: one notice TOKEN_WARN_DAYS before it ends, and one when it does not work. An
    answer that does not come says nothing. Returns what was said, "" for nothing; never raises."""
    from . import notifications
    if not enabled() or not config.CREDITS_PAGE_GIT_REMOTE or not config.CREDITS_PAGE_TOKEN:   # not connected yet
        return ""
    try:
        said, text, matter = db.get_setting(TOKEN_NOTICE) or "", "", ""
        try:
            ends = token_ends()
            left = (ends.date() - (today or datetime.now(UTC).date())).days if ends else TOKEN_WARN_DAYS + 1
            if ends and left <= TOKEN_WARN_DAYS:
                matter = f"ends {ends.date().isoformat()}"
                text = (f"⚠️ <b>The credits pages' token ends on {ends.date().isoformat()}</b>\nMake a new one before "
                        "then (docs/credits-page.md, \"Connecting production\").")
        except Unanswered:
            return ""
        except PageProblem as e:
            matter = "refused"
            text = f"⚠️ <b>The credits pages cannot be published</b>\n{html.escape(str(e))}."
        if matter == said:
            return ""
        if not matter:
            notifications.resolve(db, "credits-token")
        elif not notifications.say(bot.notify, text + "\nNo post is held: posts whose page is not up carry their "
                                   "full credits.", group="needs", key="credits-token", matter=matter):
            return ""
        db.set_setting(TOKEN_NOTICE, matter)
        return text
    except Exception as e:  # noqa: BLE001 - a look at the token never stops the scheduler it runs in
        log.warning("The credits pages' token could not be looked at (%s).", type(e).__name__)
        return ""


Update = tuple[str, str, dict[str, Any], Callable[[str], bool]]   # (topic id, title, version, stands): see update


def publish_pages(updates: Iterable[Update], site: Path | None = None) -> list[str]:
    """Puts each update on the site and publishes it; returns their slugs. Without a remote the files are written and
    nothing is published. One writer here at a time; other channels write to the same branch, so where one of them came
    first ours is made again on top of what is there now (PUSHES tries), never forced. Raises PageProblem."""
    from .publication_lock import publication_lock
    site, updates = Path(site or config.CREDITS_SITE_DIR), list(updates)
    try:
        site.mkdir(parents=True, exist_ok=True)
        with publication_lock(site.parent / "credits-site", "credits-page", wait=60):
            until = time.monotonic() + PUBLISH_SECONDS
            for left in range(PUSHES - 1, -1, -1):
                try:
                    return _publish(site, updates, until)
                except TryAgain as e:
                    if not left or time.monotonic() > until:
                        raise
                    log.info("Credits page: tried again on what the branch has now (%s).", e)
                    time.sleep(PUSHES - left)
    except (OSError, ValueError, KeyError, TypeError) as e:   # the lock held elsewhere, a file, a damaged record
        raise PageProblem(f"the credits page could not be written ({type(e).__name__})") from e
    return []


def _publish(site: Path, updates: list[Update], until: float) -> list[str]:
    section, branch, there = section_dir(site), None, None
    if config.CREDITS_PAGE_GIT_REMOTE:
        why = setup_problem()   # a section name that is not one, or main, is never written to
        if why:
            raise PageProblem(why)
        branch = _branch(until)
        there = branch.read(section.name)
        _refresh(section, branch, there)
    section.mkdir(parents=True, exist_ok=True)
    slugs = [update(section, *one) for one in updates]
    render(section)
    if branch and there:
        files = {path: file.read_bytes() for file in section.rglob("*") if file.is_file()
                 for path in [file.relative_to(section).as_posix()] if FILE.fullmatch(path)}
        branch.put(there, files, f"{section.name}: " + ", ".join(slugs)[:200],
                   config.CREDITS_PAGE_COMMIT_NAME, config.CREDITS_PAGE_COMMIT_EMAIL)
    for slug in slugs:
        forget(address_of(slug))
    return slugs


# ---------------------------------------------------------------- the runs behind it
_STANDS = ("approved", "scheduled", "publishing", "published", "publish_unknown")


def standing(db: Any, topic_id: str) -> Callable[[str], bool]:
    """Whether a version of the episode (by its public id) is posted, booked or may be up. A version whose run this
    database does not know stays: only a run known not to have gone out is taken off."""
    with db._conn() as conn:
        rows = conn.execute("SELECT run_id, status, EXISTS (SELECT 1 FROM publications p WHERE p.run_id = runs.run_id "
                            "AND p.status IN ('published', 'unknown')) AS up FROM runs WHERE topic_id = ?",
                            (topic_id,)).fetchall()
    known = {version_id(r["run_id"]): bool(r["up"]) or r["status"] in _STANDS for r in rows}
    return lambda version: known.get(version, True)


def update_for(db: Any, run: dict[str, Any]) -> Update:
    """publish_pages' update for one run. Raises PageProblem."""
    run_id, topic_id = run["run_id"], run["topic_id"]
    topic = (db.get_topic_by_id(topic_id) if hasattr(db, "get_topic_by_id") else None) or {}
    title = topic.get("title") or (run.get("script_payload") or {}).get("title") or topic_id
    return (topic_id, title, record_of(run_id, Path(run["master_video_path"]).parent), standing(db, topic_id))


def past_updates(db: Any, run_ids: list[str] | None = None) -> tuple[list[Update], list[str]]:
    """The backfill: (an update for each past run, what was left out and why). Without `run_ids`, every run that has
    posted, oldest first."""
    if not run_ids:
        with db._conn() as conn:
            run_ids = [r["run_id"] for r in conn.execute(
                "SELECT run_id, MIN(id) AS first FROM publications WHERE status = 'published' AND run_id IS NOT NULL "
                "GROUP BY run_id ORDER BY first")]
    made, left = [], []
    for run_id in run_ids:
        run = db.get_run(run_id)
        if not run or not run.get("master_video_path"):
            left.append(f"{run_id}: no rendered video is recorded")
            continue
        try:
            made.append(update_for(db, run))
        except PageProblem as e:
            left.append(f"{run_id}: {e}")
    return made, left


def write_files(site: Path, updates: list[Update]) -> list[str]:
    """The backfill's files, written into `site`; nothing is pushed. Returns the slugs."""
    section = section_dir(site)
    section.mkdir(parents=True, exist_ok=True)
    slugs = [update(section, *one) for one in updates]
    render(section)
    return list(dict.fromkeys(slugs))
