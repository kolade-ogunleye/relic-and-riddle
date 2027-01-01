"""
src/credits.py
==============
Licence and review tracking for fetched scene images.

assets/<topic_id>/credits.json:
  {"reviewed": false, "images": [{"file", "title", "artist", "license", "license_url",
                                   "source_url", "attribution_required"}, ...]}

Fetched sets start unreviewed; the pipeline refuses them until a person has checked the
contact sheet and run `python main.py assets approve <topic_id>`. Attribution-required
licences (CC BY) are credited in the post caption.
"""

import datetime
import hashlib
import json
import logging
import re
import time
import unicodedata
import zipfile
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import hold_advice, sentence_ends

CREDITS_FILE = "credits.json"
CONTACT_SHEET = "contact_sheet.jpg"
PROVENANCE_FILE = "provenance.json"


def sha256_file(path: Optional[Path]) -> str:
    """Computes hex SHA-256 checksum of a file."""
    if not path or not Path(path).exists() or not Path(path).is_file():
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def text_sha256s(path) -> set:
    """A text file's SHA-256 as it is, with its Windows line endings made Unix ones, and the other way round (empty
    when it cannot be read). For a recorded hash of a tracked TEXT file: production's tree keeps files checked out
    with CRLF before the repository kept LF (2026-10-24), so a raw hash recorded on an LF checkout differs there
    (rc57 and rc58 rolled back, 2026-10-27; r3 Windows CI: the font licence notices). Never for binaries."""
    try:
        raw = Path(path).read_bytes()
    except (OSError, TypeError):
        return set()
    lf = raw.replace(b"\r\n", b"\n")
    return {hashlib.sha256(v).hexdigest() for v in (raw, lf, lf.replace(b"\n", b"\r\n"))}


def needs_attribution(record) -> bool:
    """A CC BY / BY-SA licence always requires attribution, whatever the source recorded (Openverse entries leave
    attribution_required unset; the rc68 review found a BY-SA carousel posted with no author line, 2026-10-28)."""
    return bool(record.get("attribution_required")) or str(record.get("license", "")).strip().lower().startswith("cc by")


# The author's name in a free-text artist field. Commons' Artist holds whatever the uploader wrote, and
# credits.json keeps it as fetched: Derinkuyu photo 18's is "This Photo was taken by Wolfgang Moroder. Feel free to
# use my photos, but please mention me as the author ..." (nine sentences), which every credit printed whole; others
# read "Nevit Dilmen (talk)", "User:Kleuske", a user-page URL, or "Unknown artistUnknown artist" (development
# assets, design review 2026-10-29). Only a name the text states is taken; when none is clear, the uploader the
# entry records, else no one (AUTHOR_AT_SOURCE is printed). Nothing is guessed.
_NAME = r"(?P<name>(?:[^\W\d_]\.\s*)*[^.,;:!?()\[\]|<>\n]+)"   # "J. R. Smith": initials, then up to a stop
_TAKEN_BY = re.compile(r"\b(?:taken|shot|made|created|photographed|captured|drawn|painted)\s+by\s+(?:the\s+)?"
                       r"(?:(?:user|photographer|artist)\s+)?" + _NAME, re.I)
_LEAD_BY = re.compile(r"^(?:(?:photo(?:graph)?|picture|image|credit|author|photographer)s?\s*(?:by\b|:)|by\b)\s*"
                      + _NAME, re.I)
_COPYRIGHT = re.compile(r"(?:©|\(c\)|(?:^|(?<=[.!?] ))copyright\b)\s*(?:\d{4}(?:\s*[-–]\s*\d{4})?\s*,?\s*)?(?:by\s+)?"
                        + _NAME, re.I)
_USER_PAGE = re.compile(r"^(?:(?:https?:)?//[^/\s]*wiki[mp]edia\.org/wiki/)?User:(?P<name>[^/#?\s|]+)$", re.I)
_USER_HREF = re.compile(r"""href=["'][^"']*?(?:\bUser:|Special:EmailUser/)([^"'/#?&]+)["']""", re.I)
_USER_CATEGORY = re.compile(r"^(?:Category:)?User:([^/]+)/", re.I)
_TALK = re.compile(r"\s*\((?:talk|contribs?|talk\s*[·|]\s*contribs?)\)", re.I)
_DOUBLED = re.compile(r"^([A-ZÀ-ɏ].{3,}?)\s?\1$")       # two spans run together: "Unknown artistUnknown artist"
_NOT_A_NAME = re.compile(r"^(?:me|myself|the author|author|the uploader|uploader|this user|i|we|us|you|unknown)$", re.I)
# Where a sentence of the artist field ends: a stop after a word, then space. Not after an abbreviation that stands
# before a name ("from St. Petersburg", "Mt. Athos", "Dr. Jane Doe"): its full stop cut "Andrey Korchagin from St.
# Petersburg, Russia" in two and the credit printed "Unknown" (review of QF-126, 2026-11-14).
_SENTENCE_END = re.compile(r"(?<=\w\w[.!?])(?<!\b(?:St|Mt|Ft|Pt|Dr|Mr|Ms)\.)(?<!\b(?:Mrs|Rev)\.)(?<!\bProf\.)\s+")
AUTHOR_MAX = 80  # longer than a name and its place ("Warren LeMay from Cullowhee, NC, United States" is 46)


def _stated_name(text: str) -> str:
    """A name a pattern found, tidied, or "" when it is not one (a pronoun, a placeholder, a sentence)."""
    name = re.sub(r"^[\s:;,.\-–—|]+|[\s:;,\-–—|]+$", "", text or "")
    name = re.sub(r"(?<=[^\W\d_]{2})\.$", "", re.sub(r"[\s,]+(?:19|20)\d\d$", "", name))  # "Jane Doe 2010"
    if not name or len(name) > AUTHOR_MAX or len(name.split()) > 6 or _NOT_A_NAME.match(name):
        return ""
    return name if re.search(r"[^\W\d_]", name) else ""


# What a credit prints for the author of a record that names no one: the source page its line links to, never
# "Unknown" (production 2026-12-17: the Instagram caption credited "📷 Unknown | File:Lycurgus Cup red BM ..."). The
# licences ask for the creator "if supplied" (CC BY 4.0 s.3(a)(1)(A)(i), 2.5 s.4(b)) and accept a link to a page that
# names it (4.0 s.3(a)(2)); a CC BY photo naming no one is still held by rights_gap, which reads the same name.
AUTHOR_AT_SOURCE = "author on source page"


def named_author(record) -> str:
    """The author a record names: _stated_author, sanitised (QF-42: an artist field that is an e-mail address or
    carries a link, handle or hashtag publishes none of it); "" when it names no one."""
    return sanitise_credit_text(_stated_author(record))


def author_name(record) -> str:
    """The author a credit prints: named_author, else AUTHOR_AT_SOURCE."""
    return named_author(record) or AUTHOR_AT_SOURCE


def _stated_author(record) -> str:
    """Who to credit for a photo, from its credits entry: the name the artist field states ("taken by X",
    "Photo by X", "© X", a Commons user page), else the field as it is when it is a plain name (so existing credit
    lines do not change), else the one short phrase left once its notices to re-users are dropped, else the
    uploader its HTML links to or the entry records, else "" (no one)."""
    import html as _html
    from urllib.parse import unquote
    raw = str((record or {}).get("artist") or "")
    plain = " ".join(raw.split())
    text = " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", raw)).split())
    text = _TALK.sub("", _DOUBLED.sub(r"\1", text)).strip()
    if not text:
        return ""
    page = _USER_PAGE.match(text)
    if page:
        return unquote(page.group("name")).replace("_", " ")
    stated = False                              # "taken by the author": a credit phrase naming no one
    for pattern in (_TAKEN_BY, _LEAD_BY, _COPYRIGHT):
        found = pattern.search(text)
        name = _stated_name(found.group("name")) if found else ""
        if name:
            return name
        stated = stated or bool(found)
    from .commons import _NOT_AUTHOR, _NOTICE   # one list of re-user notices and placeholders (Commons fetch)
    kept = [s for s in sentence_ends.split(text, _SENTENCE_END) if s.strip() and not _NOTICE.match(s.strip())]
    if not stated and kept == [text] and text == plain and len(text) <= AUTHOR_MAX and not _NOT_AUTHOR.match(text):
        return text                             # a plain name: printed exactly as before
    if len(kept) == 1 and not stated and not _NOT_AUTHOR.match(kept[0]):
        name = _stated_name(kept[0])            # one short phrase left once the notices are dropped
        if name:
            return name
    users = [unquote(u).replace("_", " ") for u in _USER_HREF.findall(raw)]
    uploader = str((record or {}).get("uploaded_by") or "").strip()
    if uploader and not uploader.isdigit():     # a Telegram upload records the sender's numeric id: not a name
        users.append(uploader)
    # A self-published Commons file sits in its uploader's own categories ("User:Moroder/Taken with Nikon D800");
    # used only when they name one account.
    accounts = {m.group(1).replace("_", " ") for c in (record or {}).get("categories") or []
                for m in [_USER_CATEGORY.match(str(c))] if m}
    if len(accounts) == 1:
        users.append(accounts.pop())
    for user in users:
        name = _stated_name(user)
        if name:
            return name
    return ""


# What a credit's text fields may not carry into a post (QF-42, project review 2026-11-05): the Commons Artist and
# file title are whatever the uploader wrote, and they were published verbatim, so a title "File:x t.ly/y #tag"
# put a link and a hashtag in the caption and an artist field that is an e-mail address published it. Removed
# from the author, title and licence fields; the source page and licence URL keep their own slots.
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.IGNORECASE)
_WEB = re.compile(r"(?:\b[a-z][a-z0-9+.-]*:)?//\S+|\bwww\.\S+|"                     # scheme or www
                  r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}/\S*|"                                # host/path: "t.ly/y"
                  r"\b(?:[a-z0-9-]+\.)+(?:com|org|net|info|biz|io|ly|co|me|tv|app|dev|link|site|online|"
                  r"xyz|gl|gg|to|cc|us|uk|de|fr|ru|it|nl|es|pl|tr|eu|in|jp|cn|br|au|ca)\b(?![\w-])", re.IGNORECASE)
_HANDLE = re.compile(r"(?<!\w)[@#]+(?!\d+\b)[\w.-]*")                                   # @user, #tag, a lone # or @
_NUMBER_SIGN = re.compile(r"(?<!\w)#+(?=\d+\b)")                                    # "Room #3": the number stays
TITLE_MAX = 60  # a credit names the file, it does not reprint an uploader's sentence (QF-42)


def sanitise_credit_text(text) -> str:
    """`text` for a credit's author, title or licence field: one line, without e-mail addresses, links,
    @handles, hashtags or a "|" (the credit's field separator), "" when nothing is left."""
    text = " ".join(str(text or "").split())
    for pattern in (_EMAIL, _WEB, _HANDLE):
        text = pattern.sub(" ", text)
    text = _NUMBER_SIGN.sub("", text)
    text = " ".join(text.replace("|", "/").split())
    return re.sub(r"^[\s:;,.\-–—/]+|[\s:;,\-–—/(]+$", "", text)


def credit_title(record) -> str:
    """The file's title as a credit prints it: sanitised, at most TITLE_MAX characters (cut at a word, with
    "…"), "Unknown" when nothing is left."""
    title = sanitise_credit_text((record or {}).get("title"))
    if len(title) > TITLE_MAX:
        cut = title[:TITLE_MAX - 1]
        title = (cut.rsplit(" ", 1)[0] if " " in cut.strip() else cut).rstrip(" ,;:-–—/(") + "…"
    return title or "Unknown"


def _credit_url(value) -> str:
    """A source page or licence URL as the credit prints it: one http(s) URL, else "Unknown"."""
    url = str(value or "").strip()
    return url if re.fullmatch(r"https?://[^\s|<>\"]+", url, re.IGNORECASE) else "Unknown"


def credit_line_problems(line: str) -> list:
    """Why a published image credit line is unsafe, [] when it is not: a link, address, handle or hashtag in its
    author, title or licence, a source or licence slot that is not one http(s) URL, or a banned phrase."""
    if not line.startswith("📷"):
        return []
    fields = [f.strip() for f in line.removeprefix("📷").split(" | ")]
    text, urls = (fields[:3], fields[3:]) if len(fields) == 5 else (fields, [])
    works = compact_credit_works(line)
    if works:   # QF-126b: one line for a licence's photos; its links are each in a slot the line's shape checks
        text = list(dict.fromkeys([works[0][2]] + [part for author, title, *_ in works for part in (author, title)]))
        urls = []
    problems = [f"{what} in the credit text: {m.group(0)!r}" for what, pattern in
                (("an e-mail address", _EMAIL), ("a link", _WEB), ("a handle or hashtag", _HANDLE))
                for f in text for m in [pattern.search(f)] if m]
    problems += [f"not a source or licence URL: {u!r}" for u in urls if u != "Unknown" and _credit_url(u) != u]
    # rc87 review R2: a published line never prints "Unknown" for its author, title, licence or licence link (an NPS
    # photo's public-domain line printed "| Unknown" in its licence slot). The source slot keeps it for the operator's
    # own photograph, which has no public page (incomplete_credit).
    if len(fields) == 5 and not works:
        problems += [f"\"Unknown\" printed as the credit's {slot}" for slot, value in
                     zip(("author", "title", "licence", "source link", "licence link"), fields, strict=True)
                     if value == "Unknown" and slot != "source link"]
    from .script_engine import find_banned_tropes
    problems += [f"banned phrase in the credit: {t!r}" for t in find_banned_tropes(" ".join(text))]
    return problems


def _credit_fields(line: str) -> list:
    """The five fields of a 📷 credit line in asset_attribution's shape, [] for any other line."""
    line = (line or "").strip()
    if not line.startswith("📷") or compact_credit_works(line):   # a compact line (QF-126b) is read by its own shape
        return []
    fields = [f.strip() for f in line.removeprefix("📷").split(" | ")]
    return fields if len(fields) == 5 else []


def rewrite_credit_line(line: str) -> str:
    """A 📷 credit line as asset_attribution writes it now, built from the line's own fields: a line written before
    QF-42 (a raw artist, an uncapped title, a link or hashtag in the title) comes back sanitised and capped, the same
    line asset_attribution prints for its record. Any other line is returned as it is."""
    fields = _credit_fields(line)
    if not fields:
        return line
    author, title, licence, source, licence_url = fields
    author = sanitise_credit_text(author)
    if author.lower() in ("", "unknown"):   # a line printed before AUTHOR_AT_SOURCE said "Unknown"
        author = AUTHOR_AT_SOURCE
    licence = sanitise_credit_text(licence) or "Unknown"
    return "📷 " + " | ".join([author, credit_title({"title": title}), licence, _credit_url(source),
                               _licence_link(licence, _credit_url(source), licence_url)])


def rewrite_credit_lines(text: str) -> str:
    """`text` with every 📷 credit line rewritten (rewrite_credit_line) and a credit line that then repeats an
    earlier one dropped: a run written before QF-42 carries its old lines, and a regeneration put them back next to
    the new ones (review of QF-42, 2026-11-05). Lines that are not credits are kept as they are."""
    out, seen = [], set()
    for line in (text or "").splitlines():
        if _credit_fields(line):
            line = rewrite_credit_line(line)
            if line in seen:
                continue
            seen.add(line)
        out.append(line)
    return "\n".join(out) + ("\n" if (text or "").endswith("\n") else "")


CREDITED_TEXT_FIELDS = ("caption", "description", "carousel_caption", "first_comment")


def rewrite_payload_credits(payload: dict[str, Any]) -> dict[str, Any]:
    """`payload` with the credit lines of its public text fields rewritten in place (rewrite_credit_lines)."""
    for field in CREDITED_TEXT_FIELDS:
        if isinstance(payload.get(field), str):
            payload[field] = rewrite_credit_lines(payload[field])
    return payload


def credit_present(record, text: str) -> bool:
    """Whether `text` credits `record`: its credit line as asset_attribution prints it, or a line written before
    QF-42 that rewrites to it (the release gate's old safe form: a run waiting for approval when this change is
    deployed keeps Approve; credit_line_problems still fails such a line when it carries a link, address, handle
    or hashtag)."""
    line = asset_attribution(record)
    if not line or line in (text or ""):
        return True
    if any(rewrite_credit_line(old) == line for old in (text or "").splitlines() if _credit_fields(old)):
        return True
    # ... or a compact line that credits this very photo with the same five parts (QF-126b)
    fields = _credit_fields(line)
    if len(fields) != 5:
        return False
    author, title, licence, source, licence_url = fields
    links = {source, short_source_url(record)} - {"Unknown"}
    return licence_url != "Unknown" and any(
        work[:3] == (author, title, licence) and work[3] in links
        and licence_link_key(work[4]) == licence_link_key(licence_url)
        for old in (text or "").splitlines() for work in compact_credit_works(old))


def asset_attribution(record):
    if not needs_attribution(record):
        return ""
    # One line whatever the source: a newline in a field put the rest of the credit in the caption without
    # the 📷 prefix, where it counted as public prose and failed the facts check (development, 2026-10-26; audit 2026-10-28)
    # The author is the name the artist field states, not the whole field (author_name; design review 2026-10-29).
    # Author, title and licence are sanitised and the title capped (QF-42): no link, address, handle or hashtag
    # of an uploader's reaches the post; the source page and licence keep their URL slots.
    licence = sanitise_credit_text(record.get("license")) or "Unknown"
    source = _credit_url(record.get("source_url"))
    return "📷 " + " | ".join([author_name(record), credit_title(record), licence, source,
                               _licence_link(licence, source, record.get("license_url"))])


def _licence_link(licence: str, source: str, licence_url) -> str:
    """A credit's licence slot: the licence's own URL; for public domain, which has no licence to link to, the source
    page that states it when none is recorded (rc87 review R2: an NPS photo's line printed "Unknown" there, and a
    published line never prints "Unknown": credit_line_problems)."""
    link = _credit_url(licence_url)
    return source if link == "Unknown" and _PUBLIC_DOMAIN.match(licence) else link


def _reference_records(data) -> list[dict[str, Any]]:
    """The reference images the run's illustrations were drawn from, as credit records (an attribution licence's
    terms reach the drawing made from it)."""
    return [{"artist": r.get("artist") or "Unknown", "title": r.get("title"), "license": r.get("licence"),
             "source_url": r.get("url"), "license_url": r.get("license_url")}
            for record in data.get("assets", []) for r in (record.get("illustration") or {}).get("references") or []
            if isinstance(r, dict)]


# ---------------------------------------------------------------- the credits a post must carry (QF-126)
# CC BY 4.0 s.3(a)(1): the creator, the title (as supplied), a link to the material, the licence and its link, and
# an indication that the material was modified. The catalogue audit (2026-11-14, R3) found the music line without
# its two links or "edited", no modification notice beside the per-photo lines, and nothing that checked the
# credits against the text each platform receives: a Reel's credits were looked for in its caption OR its
# description, and a Reel posts no description, so a photo credit that did not fit the caption was posted nowhere.
# Licence compliance comes before a short caption: a credit is never shortened or left out to fit; a post whose
# credits do not fit is held, with the reason.
CAPTION_MAX = 2200            # Instagram's caption limit (the Reel's caption is Facebook's and the Short's text too)
YOUTUBE_DESCRIPTION_MAX = 5000
# Its own line, matched whole (as the share-alike notice is): it is not a photo's credit line, so it does not start
# with 📷 (the lines that do are one per photo, and are counted and rewritten as such).
ADAPTED_NOTICE = "🎬 Photos adapted for this video: cropped, with motion and text added."
CLIPS_ADAPTED_NOTICE = "🎬 Film clips adapted for this video: shortened, cropped, sound removed."   # rc92, whole too


# ---------------------------------------------------------------- credits that fit (QF-126b)
# QF-126 holds a post whose credits do not fit its text, and one line a photo (about 230 characters: the licence's
# address and the file page's full address on every line) left half of the real Reels held: 14 of 28 development runs
# and 14 of 32 in the production sample. Nothing a licence asks for is given up to fit. What repeated is written
# once: one line for each licence, naming the licence and its address once, then each author once with each of that
# author's photos, title and link to its page:
#   📷 CC BY 4.0 https://creativecommons.org/licenses/by/4.0 | Ann Lee: “File:Vault.jpg” https://… |
#   “File:Door.jpg” https://… | Sam Roe: “File:Stair.jpg” https://…
# Every photo keeps its five parts (author, title, licence name, link to the photo's page, link to the licence), as
# CC BY 4.0 s.3(a)(1) lists them and s.3(a)(2) allows ("any reasonable manner based on the medium, means, and
# context"); a field ends at " | ", which no author, title or licence can contain (sanitise_credit_text), a title is
# in quotation marks and each link follows its title, so the line reads back into the same five parts per photo
# (compact_credit_works) and the release gate checks them photo by photo (credit_present). The link to a Wikimedia
# Commons file page may be the page's own address by its page id (https://commons.wikimedia.org/?curid=<id>):
# MediaWiki's documented `curid` parameter ("The ID of the wiki page; overrides the value of title",
# mediawiki.org Manual:Parameters_to_index.php), on Commons' own host, which serves the file page; the id is kept
# when the file is renamed (Manual:Page_table), where the address by title depends on a redirect being left. It is
# used only for a page id the Commons API returned for that very page (commons.file_page_ids), kept beside the
# run's ledger (SOURCE_LINKS_FILE); never a third party's shortener. The one-line-a-photo form is still written
# wherever it fits, and is still what the description and the documentary carry; a carousel's caption takes the
# compact form, too, when its one-photo lines do not fit (with_compact_photo_lines; page ids as recorded, no lookup).
COMMONS_HOST = "commons.wikimedia.org"
SOURCE_LINKS_FILE = "source_links.json"   # in the run's folder: {"page_ids": {source link: Commons page id}}
_COMPACT_HEAD = re.compile(r"^(?P<licence>[^|“”]+?) (?P<url>https?://[^\s|<>\"]+)$")
_COMPACT_WORK = re.compile(r"^(?:(?P<author>[^|“]+?): )?“(?P<title>[^|]*)” (?P<url>https?://[^\s|<>\"]+)$")


def commons_file_title(source_url) -> str:
    """The Wikimedia Commons file page a source link names ("File:Vault.jpg"), "" for any other link."""
    from urllib.parse import unquote, urlsplit
    try:
        parts = urlsplit(str(source_url or "").strip())
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or parts.netloc.lower() != COMMONS_HOST or parts.query or parts.fragment:
        return ""
    title = unquote(parts.path.removeprefix("/wiki/")).replace("_", " ").strip() if parts.path.startswith("/wiki/") else ""
    return title if title.startswith("File:") and len(title) > len("File:") else ""


def short_source_url(record) -> str:
    """The link to a photo's page as a compact credit prints it: a Commons file page whose page id is known
    (record["pageid"], from the Commons API) by that id, any other source by its link as recorded."""
    url = _credit_url((record or {}).get("source_url"))
    page = (record or {}).get("pageid")
    if isinstance(page, int) and not isinstance(page, bool) and page > 0 and commons_file_title(url):
        return f"https://{COMMONS_HOST}/?curid={page}"
    return url


def source_page_ids(run_dir: Path | None) -> dict[str, int]:
    """{source link: Commons page id} recorded for a run (SOURCE_LINKS_FILE in its folder), {} when there is none."""
    if not run_dir:
        return {}
    try:
        found = json.loads((Path(run_dir) / SOURCE_LINKS_FILE).read_text(encoding="utf-8")).get("page_ids") or {}
    except (OSError, ValueError, AttributeError):
        return {}
    return {str(url): page for url, page in found.items()
            if isinstance(page, int) and not isinstance(page, bool) and page > 0} if isinstance(found, dict) else {}


def with_page_ids(records: list, run_dir: Path | None) -> list:
    """`records` with the Commons page id the run's folder records for a photo's source link (source_page_ids) on
    each record that has none: its one-photo line is the same, and a compact line may name its page by that id."""
    pages = source_page_ids(run_dir)
    return [{**r, "pageid": pages[str(r.get("source_url"))]}
            if isinstance(r, dict) and not r.get("pageid") and str(r.get("source_url")) in pages else r
            for r in records]


def with_compact_photo_lines(lines: list[str], records: list) -> list[str]:
    """`lines` (credit lines in the order they are written: notices and one line a photo) with the one-photo lines
    of `records` that compact_photo_credits can carry replaced by its compact lines, at the place of the first of
    them; every other line (a notice, a photo the compact form cannot carry) as it is. A carousel's caption takes
    this form when its one-photo lines do not fit (QF-126b): the same photos, each with its five parts."""
    wanted = [r for r in records if isinstance(r, dict) and asset_attribution(r) in lines]
    compact, covered = compact_photo_credits(wanted)
    if not compact:
        return list(lines)
    out: list[str] = []
    for line in lines:
        if line in covered:
            out, compact = out + compact, []
        else:
            out.append(line)
    return out


def find_source_links(ledger: Path, lookup) -> int:
    """Looks up the Commons page id of every photo the run must credit whose id is not yet known, with `lookup`
    ({source link} -> {source link: page id}; commons.file_page_ids), and records them beside the ledger. Returns how
    many were found. A lookup that fails finds none: the credits then keep the links they have."""
    data = json.loads(Path(ledger).read_text(encoding="utf-8"))
    return find_page_ids(Path(ledger).parent, list(data.get("assets", [])) + _reference_records(data), lookup)


def find_page_ids(run_dir: Path, records: list, lookup) -> int:
    """find_source_links for any credit records (the photos of a run that has no ledger yet, QF-126c): the Commons
    page id of each Commons photo among `records` whose licence asks for a credit and whose id is not yet known,
    recorded in the run's folder (SOURCE_LINKS_FILE). Returns how many were found; a failed lookup finds none."""
    run_dir = Path(run_dir)
    known = source_page_ids(run_dir)
    wanted = sorted({str(r.get("source_url")) for r in records
                     if isinstance(r, dict) and needs_attribution(r) and commons_file_title(r.get("source_url"))
                     and not r.get("pageid") and str(r.get("source_url")) not in known})
    if not wanted:
        return 0
    try:
        found = {url: page for url, page in (lookup(wanted) or {}).items()
                 if url in wanted and isinstance(page, int) and not isinstance(page, bool) and page > 0}
    except (OSError, ValueError, RuntimeError, LookupError, TypeError, AttributeError) as exc:
        # a shorter link is a saving, never a new way for a run to fail (requests' errors are OSErrors)
        logging.getLogger(__name__).warning("Credits: the photos' page ids could not be looked up (%s); the credits "
                                            "keep their full links.", exc)
        return 0
    if found:
        from .atomic_files import write_json
        try:
            write_json(run_dir / SOURCE_LINKS_FILE, {"page_ids": {**known, **found}})
        except OSError:
            return 0
    return len(found)


def short_link_lookup():
    """The lookup add_provenance_attributions may use for shorter links to the photos' pages (the Commons API), or
    None when CREDIT_SHORT_SOURCE_LINKS is off."""
    from . import config
    if not getattr(config, "CREDIT_SHORT_SOURCE_LINKS", True):
        return None
    from .commons import file_page_ids
    return file_page_ids


def compact_credit_works(line: str) -> list[tuple[str, str, str, str, str]]:
    """The photos a compact credit line credits, each as (author, title, licence name, link to the photo's page, link
    to the licence): the same five parts as a one-photo line. [] for any other line, and for a compact line any field
    of which does not read back whole (a line cut short credits nothing)."""
    line = (line or "").strip()
    if not line.startswith("📷") or "“" not in line:
        return []
    fields = [f.strip() for f in line.removeprefix("📷").split(" | ")]
    head = _COMPACT_HEAD.match(fields[0])
    if not head or len(fields) < 2:
        return []
    works, author = [], ""
    for field in fields[1:]:
        work = _COMPACT_WORK.match(field)
        author = (work.group("author") or author) if work else ""
        if not work or not author:
            return []
        works.append((author, work.group("title"), head.group("licence"), work.group("url"), head.group("url")))
    return works


def compact_photo_credits(records: list) -> tuple[list[str], list[str]]:
    """(the compact credit lines for `records`, the one-photo lines they stand for). One line for each licence, in
    the order the licences first appear; in it each author once, in the order they first appear, with each of that
    author's photos. A photo is written this way only when its line reads back to exactly its own five parts: one
    without a source or licence link (held by the gate as incomplete), the operator's own photograph, a public-domain
    photo a source asks a credit for, or a name with a quotation mark keeps its one-photo line."""
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    seen = set()
    for record in records:
        long = asset_attribution(record)
        if not long or long in seen:
            continue
        seen.add(long)
        author, title, licence, source, licence_url = _credit_fields(long) or [""] * 5
        link = short_source_url(record)
        if "Unknown" in (link, licence_url, source) or not (author and licence) or _PUBLIC_DOMAIN.match(licence):
            continue
        group = groups.setdefault((licence, licence_link_key(licence_url)),
                                  {"licence": licence, "link": licence_url, "authors": {}, "stands_for": []})
        group["authors"].setdefault(author, []).append((title, link))
        group["stands_for"].append((long, (author, title, licence, link, group["link"])))
    lines, covered = [], []
    for group in groups.values():
        fields = [f"{group['licence']} {group['link']}"]
        for author, works in group["authors"].items():
            fields += [(f"{author}: " if n == 0 else "") + f"“{title}” {link}" for n, (title, link) in enumerate(works)]
        line = "📷 " + " | ".join(fields)
        if sorted(compact_credit_works(line)) != sorted(parts for _, parts in group["stands_for"]):
            continue   # it would not read back as written: these photos keep their own lines
        lines.append(line)
        covered += [long for long, _ in group["stands_for"]]
    return lines, covered


def licence_link_key(url: str) -> str:
    """What makes two licence links the same link: creativecommons.org serves one deed at its address over http or
    https, with or without the final "/" (records hold both), so a licence is named once with the first link
    recorded for it. Any other address is itself."""
    deed = re.fullmatch(r"https?://(?:www\.)?creativecommons\.org(/[^?#\s]*?)/?", str(url or "").strip(), re.IGNORECASE)
    return "creativecommons.org" + deed.group(1).lower() if deed else str(url or "").strip()


def _bed_record(data: dict, run_dir: Path | None) -> dict:
    """The music bed's rights record (audio_provenance.record_bed) of a ledger: by the bed's file name in `run_dir`
    (the ledger's own folder; a run folder read on another machine too), else beside the bed where the ledger says
    it is. {} when there is none."""
    from pathlib import PureWindowsPath
    bed = (data.get("ambient_bed") or {}).get("path")
    if not bed:
        return {}
    name = PureWindowsPath(str(bed)).name + ".rights.json"
    for candidate in ([Path(run_dir) / name] if run_dir else []) + [Path(str(bed) + ".rights.json")]:
        try:
            record = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        return record if isinstance(record, dict) else {}
    return {}


# rc97: the ledger's records of the photo the covers are drawn from, which the video itself need not show. A ledger
# without the key (made before rc97) does not say what its cover shows; nothing of its post is written otherwise.
COVER_ASSETS = "cover_assets"
# True where the cover's photo has no credit record, or its rights are not verified (its COVER_ASSETS record then says
# what is known): the release check holds the run as it holds one for a scene (cover_rights_problem). No ledger made
# before rc97 has it, so nothing approved before is held for it. COVER_PHOTO: the photo's path, to name it.
COVER_UNTRACED, COVER_PHOTO = "cover_untraced", "cover_photo"


def cover_rights_problem(data: dict[str, Any]) -> str:
    """Why a run is held for its cover's photo, in plain words with what mends it; "" when it is not."""
    if data.get(COVER_UNTRACED) is not True:
        return ""
    why = ("its rights are not confirmed" if data.get(COVER_ASSETS)
           else "we cannot tell whose it is, so its credit may be missing")
    name = Path(str(data.get(COVER_PHOTO) or "unknown")).name
    return (f"The cover's photo ({name}): {why}. {hold_advice.RERENDER} If it comes back, "
            "switch that photo off in Pictures first, so the cover takes another.")


def _cover_by_origin(photo: Path, entries: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The ledger record of a cover's photo that its own lineage check did not settle (a copy changed or made again
    since, two records of one photo): the credit record, rights verified, of the photo itself or of a picture it was
    drawn from, by path or by checksum. The credits found must agree: two different ones settle nothing."""
    paths, sums = _photo_identity(photo)
    found: dict[str, dict[str, Any]] = {}
    for entry in entries:
        files = [Path(str(entry[k])) for k in ("file", "path", "upscaled") if entry.get(k)]
        if rights_gap(entry) or not any(_file_keys(f) & paths or (sha256_file(f) or None) in sums for f in files):
            continue
        source = files[0]
        found.setdefault(asset_attribution(entry), {
            "path": str(source), "sha256": sha256_file(source), "file": source.name, "origin": "source_media",
            "source_paths": [], **{k: entry.get(k) for k in ("title", "artist", "license", "license_url", "source_url",
                                                             "license_verified_at", "attribution_required")},
            **({"pageid": entry["pageid"]} if isinstance(entry.get("pageid"), int) else {}),
            "worldwide_basis": _effective_basis(entry), "rights_status": "verified"})
    return next(iter(found.values())) if len(found) == 1 else None


def required_credits(data: dict, run_dir: Path | None = None) -> list[dict[str, Any]]:
    """Every credit a post of the run's video must carry, from its provenance ledger (`data`), in the order they
    are written: the share-alike notice, one line for each photo (and each illustration's reference photo) whose
    licence asks for a credit, the notice that the photos were adapted, and one line for each music track whose
    licence asks for one (rebuilt from the bed's rights record, so a run rendered before QF-126 is asked for the
    complete line too). Each is {"kind", "line", "record"}. Public-domain and CC0 assets ask for none. A photo's
    record carries its Commons page id when the run's folder records one (source_page_ids, QF-126b): its line is the
    same, and a compact line may then name its page by that id."""
    cover = {"assets": [r for r in data.get(COVER_ASSETS) or [] if isinstance(r, dict)]}   # rc97: its photo too
    records = with_page_ids([*data.get("assets", []), *cover["assets"], *_reference_records(data),
                             *_reference_records(cover)], run_dir)
    out: list[dict[str, Any]] = []
    if any(is_share_alike(r.get("license") or "") for r in records):
        out.append({"kind": "share_alike", "line": SHARE_ALIKE_NOTICE, "record": None})
    seen, clips = set(), 0
    for record in records:
        line = asset_attribution(record)
        if line and line not in seen:
            seen.add(line)
            clips += bool(record.get("changes"))   # a film clip states its own changes (footage.CLIP_CHANGES)
            out.append({"kind": "image", "line": line, "record": record})
    if len(seen) > clips:
        out.append({"kind": "adapted", "line": ADAPTED_NOTICE, "record": None})
    if clips:
        out.append({"kind": "clips_adapted", "line": CLIPS_ADAPTED_NOTICE, "record": None})
    from .music import credit_line
    for track in _bed_record(data, run_dir).get("sources") or []:
        line = credit_line(track) if isinstance(track, dict) and track.get("title") else ""
        if line and line not in seen:
            seen.add(line)
            out.append({"kind": "music", "line": line, "record": track})
    return out


def _file_key(path) -> str:
    """A recorded file path as it is compared: its separators and letter case made one."""
    return str(path or "").strip().replace(chr(92), "/").rstrip("/").lower()


def _file_keys(path) -> set[str]:
    """A file's path as recorded and as it resolves here (a ledger records resolved paths)."""
    try:
        return {_file_key(path), _file_key(Path(path).resolve())} - {""}
    except (OSError, ValueError, TypeError):
        return {_file_key(path)} - {""}


def _photo_identity(photo: Path) -> tuple[set[str], set[str]]:
    """(paths, checksums) of a photo and of the files it was made from, as its lineage records them (a crop, blur or
    upscale keeps a lineage file beside it), up to four steps back. A file that is gone keeps its recorded path, and
    a source its recorded checksum."""
    from .lineage import sidecar
    paths: set[str] = set()
    sums: set[str] = set()
    todo = [(Path(photo), "")]
    for _ in range(4):
        following = []
        for path, recorded in todo:
            if _file_key(path) in paths:
                continue
            paths |= _file_keys(path)
            digest = recorded or sha256_file(path)
            if digest:
                sums.add(digest)
            try:
                sources = json.loads(sidecar(path).read_text(encoding="utf-8"))["sources"]
                following += [(Path(str(s["path"])), str(s.get("sha256") or "")) for s in sources
                              if isinstance(s, dict) and s.get("path")]
            except (OSError, ValueError, KeyError, TypeError):
                continue
        todo = following
    return paths, sums


def withdrawn_credit(photo: Path) -> str:
    """Why a photo a post shows may no longer be shown by its credit as credits.json records it today ("" when it
    may). A post's credit lines are read from the record as it was at render time where today's cannot be read (the
    run's ledger, QF-126 round 2), so a credit withdrawn after render is caught here, at posting (QF-65e item 4; fails
    closed). The photo's entry is found as photo_credit finds it: beside it, else along a derived copy's lineage.
    The entry is looked up in "images", then in "rejected_by_review": a review rejection is about how a photo fits
    the content, not its rights (lander ruling, QF-65e round 2), so it withdraws nothing by itself. Withdrawn: the
    entry is in neither list of a credits.json that can be read, or it now has no licence, a licence not on the
    accepted list (license_allowed, share-alike included), or an excluded source (source_policy.blocked_source).
    A picture whose lineage record names no source (our own drawing, an illustration) has no entry to withdraw; a
    credits.json that cannot be read withdraws nothing (the ledger then decides, as before)."""
    from .lineage import sidecar
    from .source_policy import blocked_source
    photo = Path(photo)
    for _ in range(4):
        try:
            data = pool_record(photo.parent / CREDITS_FILE)
        except (OSError, ValueError):
            data = None
        images = data if isinstance(data, list) else data.get("images") if isinstance(data, dict) else None
        reviewed_out = (data.get("rejected_by_review") if isinstance(data, dict) else None) or []
        entry = next((e for e in [*(images or []), *(reviewed_out if isinstance(reviewed_out, list) else [])]
                      if isinstance(e, dict) and e.get("file") == photo.name), None)
        if entry:
            licence = str(entry.get("license") or "").strip()
            excluded = blocked_source(entry)
            if not licence:
                return f"{photo.name}: its credit record in {CREDITS_FILE} now has no licence"
            if not license_allowed(licence, allow_share_alike=True):
                return f"{photo.name}: its credit record in {CREDITS_FILE} now has a licence not accepted ({licence})"
            if excluded:
                return f"{photo.name}: its source is now excluded ({excluded})"
            return ""
        try:
            record = json.loads(sidecar(photo).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            record = None
        if record is None:   # an original photo: its own folder's record is the only one that credits it
            if not isinstance(images, list):
                return ""
            # an original's entry removed, or a derived copy whose lineage record is gone: nothing credits it today
            return f"{photo.name}: {CREDITS_FILE} beside it no longer has its credit record"
        try:
            photo = Path(record["sources"][0]["path"])
        except (KeyError, IndexError, TypeError):
            return ""
    return ""


def recorded_photos(record: Any) -> list[Path]:
    """The pictures a ledger asset record names (the asset and what it was made from) that are files here."""
    record = record if isinstance(record, dict) else {}
    names = [record.get("path"), *(record.get("source_paths") or [])]
    return [Path(str(p)) for p in dict.fromkeys(names)
            if p and Path(str(p)).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp") and Path(str(p)).is_file()]


def _drawn_from_free_sources(asset: dict[str, Any]) -> bool:
    """Whether a ledger asset without a licence of its own is our drawing from sources that ask for no credit: its
    rights are verified and every source it embeds is recorded as public domain or CC0 with no attribution asked. A
    map is recorded so (its coast lines and relief are Natural Earth's); its carousel slide was held as a photo of
    nobody (production, 2026-12-26)."""
    sources = asset.get("embedded_source_credits")
    return (asset.get("rights_status") == "verified" and not asset.get("license") and isinstance(sources, list)
            and bool(sources) and all(
                isinstance(s, dict) and s.get("attribution_required") is False
                and _PUBLIC_DOMAIN.match(str(s.get("license") or "").strip()) for s in sources))


def ledger_photo_credits(data: dict, photo: Path) -> list[dict[str, Any]] | None:
    """The credit records a run's provenance ledger (`data`) asks for one photo, found by the photo's recorded path
    or checksum, through its lineage: the ledger asset that is the photo, that the photo was made from, or that was
    made from the photo. [] when the ledger's record asks for none (public domain or CC0; the run's own drawing or
    illustration, whose reference photos' credits are returned when a licence asks for them). None when the ledger
    does not hold the photo, or holds it without saying what its licence is: nothing then decides, and the caller
    must credit every photo of the run or hold the post (review of QF-126, round 2: a carousel photo whose
    credits.json entry cannot be read)."""
    paths, sums = _photo_identity(photo)
    own = _file_keys(photo)
    own_sum = sha256_file(Path(photo))
    recorded = {_file_key(s.get("path")): str(s.get("sha256") or "")
                for s in data.get("derived_sources") or [] if isinstance(s, dict)}
    out: list[dict[str, Any]] = []
    found = False
    for asset in data.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        made_from = {_file_key(p) for p in asset.get("source_paths") or []}
        # the asset is the photo, one the photo was made from, or one standing in for such a file (a graphic drawn
        # again at a faster speed: its derived_from; a carousel's redrawn diagram names the run's own clip, rc87 R6)
        is_or_from_asset = bool((_file_keys(asset.get("path")) | _file_keys((asset.get("derived_from") or {}).get(
            "path"))) & paths) or (asset.get("sha256") or None) in sums
        asset_from_photo = bool(own & made_from) or bool(own_sum and own_sum in {recorded.get(p) for p in made_from})
        if not (is_or_from_asset or asset_from_photo):
            continue
        found = True
        if needs_attribution(asset):
            out.append(asset)
        elif asset.get("illustration") or asset.get("origin") in ("archaeological_reconstruction", "original_drawing"):
            out += [r for r in _reference_records({"assets": [asset]}) if needs_attribution(r)]
        elif not _PUBLIC_DOMAIN.match(str(asset.get("license") or "").strip()) and not _drawn_from_free_sources(asset):
            return None   # in the ledger, but its licence is not recorded: nothing says no credit is asked
    return out if found else None


def credit_carried(item: dict[str, Any], text: str, on_page: Any = None) -> bool:
    """Whether `text` carries the required credit `item` whole: a photo's line (or a line written before QF-42 that
    rewrites to it, credit_present), the adapted notice (or the summary line's own "adapted" clause), any other line
    as one of the text's lines. `on_page` (short_caption.OnPage): the live credits page a short caption's one line
    names, read just now; the text then also carries what that line and that page say together."""
    text = text or ""
    if on_page is not None and on_page.carries(item, text):
        return True
    if item["kind"] == "image":
        return credit_present(item["record"], text)
    if item["kind"] == "adapted":
        return any(line.strip() == ADAPTED_NOTICE or (line.startswith("📷") and line.rstrip().endswith(CREDIT_ADAPTED))
                   for line in text.splitlines())
    lines = {line.strip() for line in text.splitlines()}
    if item["kind"] == "share_alike":   # a post approved before rc92 posts as approved, with the earlier sentence
        return any(notice in lines for notice in SHARE_ALIKE_NOTICES)
    return item["line"].strip() in lines


def incomplete_credit(item: dict[str, Any], regenerate: bool = True) -> str:
    """What a required credit lacks ("" when it is complete): a photo or music line needs its source page and its
    licence's address as http(s) URLs (asset_attribution and music.credit_line print "Unknown" for a missing one),
    A public-domain or CC0 item a source asks a credit for has no licence to link to, and the operator's own
    photograph no source page. An author the source does not name stays the operator's call (asset_rights sends a
    CC BY photo without one for review): the licence asks for the creator "if supplied". A photo line that names no
    author (AUTHOR_AT_SOURCE) while the record's artist field says something else is held for a person to check.
    `regenerate`: whether a new version without the photo can still be made (not for a carousel, whose Reel is
    already posted)."""
    if item["kind"] not in ("image", "music"):
        return ""
    fields = [f.strip() for f in item["line"].split(" | ")]
    if len(fields) != 5:
        return "its fields (author, title, licence, source link, licence link)"
    licence, source, licence_url = (fields[2:5]) if item["kind"] == "image" else (fields[1:4])
    record = item.get("record") or {}
    # The operator's own photograph has no public page: its source is recorded as "Own work ..." (image_upload).
    own = bool(record.get("own_work")) or str(record.get("source_url") or "").strip().lower().startswith("own work")
    # a public-domain line has no licence to link to (asset_attribution prints its source page there), but one that
    # prints "Unknown" in the slot is incomplete (rc87 review R2)
    wanted = ([] if own else [("its source link", source)]) + (
        [] if _PUBLIC_DOMAIN.match(licence) and licence_url != "Unknown" else [("its licence link", licence_url)])
    lacking = [what for what, value in wanted if value == "Unknown" or _credit_url(value) != value]
    if item["kind"] == "image" and _omitted_author(fields[0], record):
        lacking.insert(0, "its author (the source names one: check the credit"
                          + (f"{hold_advice.AUTHOR_REGENERATE})" if regenerate else ")"))
    return " and ".join(lacking)


def _omitted_author(field: str, record: dict[str, Any]) -> bool:
    return field.removeprefix("📷").strip() == AUTHOR_AT_SOURCE and _names_someone(record)


def missing_credit_author(record: dict[str, Any]) -> bool:
    """The actual formatted photo line would omit an author the source appears to name (N22)."""
    line = asset_attribution(record)
    return bool(line) and _omitted_author(line.partition(" | ")[0], record)


def _names_someone(record: dict[str, Any]) -> bool:
    """Whether a record's artist field says something other than that the author is unknown: the credit then prints
    AUTHOR_AT_SOURCE for an author the source may name, and a person must look (the licence asks for the name if
    supplied)."""
    import html as _html
    text = " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", str((record or {}).get("artist") or ""))).split())
    text = _DOUBLED.sub(r"\1", text).strip(" .").lower()
    return bool(text) and not text.startswith(("unknown", "anonymous", "not known", "n/a", "none"))


def credit_reach_problems(texts: dict[str, str], required: list[dict[str, Any]],
                          limits: dict[str, int] | None = None, reviewed: dict[str, str] | None = None,
                          on_page: Any = None) -> list[str]:
    """Why a post must be held for its credits, [] when every platform's text carries every required credit whole.
    `texts`: {what the platform receives, by name: the exact string sent}; `limits`: {name: its character limit}. A
    text longer than its limit is refused or cut by the platform, and a text as long as its limit was cut to it by
    its builder (publisher.youtube_fields): the credits are the text's last lines, so they are what is lost.
    `reviewed`: the same texts as the review approved them, before the posting clean-up (publishable.envelope_metadata):
    a credit they carry and the posted text lacks was lost to that clean-up, and the reason says so. `on_page`: see
    credit_carried."""
    from . import config
    from .publishable import YOUTUBE_DESCRIPTION
    problems = []
    subjects = _credit_subjects(required)   # no two read alike (UI-01h)
    for item in required:
        lacking = incomplete_credit(item)
        if lacking:
            problems.append(f"The credit for {subjects[id(item)]} lacks {lacking}, which its licence asks for.")
    # One reason for the texts that lack the same credits (a Short's description is its Reel's caption): the first
    # text's, with its room.
    found: dict[tuple, tuple[str, list[str]]] = {}
    for name, text in texts.items():
        text = text or ""
        limit = (limits or {}).get(name)
        if limit and len(text) > limit:
            problems.append(f"{name}: {len(text):,} characters with its credits; the platform takes {limit:,}. "
                            + hold_advice.SHORTEN_LIMIT)
            text = text[:limit]
        missing = [item for item in required if not credit_carried(item, text, on_page)]
        if missing:
            which = (f"{'; '.join(subjects[id(m)] for m in missing[:3])}"
                     f"{' and more' if len(missing) > 3 else ''}")
            cut = bool(limit) and len(text) >= limit
            # the documentary's description keeps one line a photo; every other text is written from the caption
            compact = name != YOUTUBE_DESCRIPTION
            over = _credits_over(text, required, limit, compact=compact) if limit and not cut else 0
            # a photo whose page id is not recorded yet (a copy written before QF-126b, a lookup that failed) gets one
            # when the credits are written again: measured with the longest id, it is not told "over" when a re-send
            # or an Edit would fit it (no lookup here, none at posting); when it is over, the figure it is told is
            # this one too, an upper bound that is never below what the Edit (which writes those links) must cut
            shortened = False
            if over > 0 and compact and getattr(config, "CREDIT_SHORT_SOURCE_LINKS", True):
                over = _credits_over(text, _with_page_id_bound(required), limit)
                shortened = over <= 0
            if shortened:
                reason = (f"{len(missing)} of {len(required)} required credit(s) are not in it yet: {which}. They "
                          "fit, and nothing needs to be cut: the photos' page links are shortened when the credits "
                          f"are written again{hold_advice.FIT_LINKS}. {hold_advice.FIT_WRITE}")
            elif not cut and over <= 0 and name in (reviewed or {}) and all(
                    credit_carried(m, reviewed[name]) for m in missing):
                # The reviewed copy carries them; the clean-up before posting changed their lines (production
                # 2026-12-18: a removed share line took the first credit's 📷 with it, and the notice blamed the copy)
                reason = (f"{len(missing)} of {len(required)} required credit(s) are in the reviewed copy but not in "
                          f"the text to be posted: {which}. The clean-up before posting changed their lines; they fit, "
                          "and nothing needs to be cut. " + hold_advice.FIT_WRITE)
            elif not cut and over <= 0:
                # Nothing is too long: writing its credits again is all it needs (a copy written before these credits
                # were asked for, a run waiting or booked when QF-126 was deployed, is one such copy; not the only one)
                reason = (f"{len(missing)} of {len(required)} required credit(s) are not in it yet: {which}. They "
                          "fit, and nothing needs to be cut. " + hold_advice.FIT_WRITE)
            else:
                room = (f" (the text is cut at the platform's {limit:,} characters)" if cut
                        else f" (with them it is {over:,} characters over the platform's {limit:,})")
                reason = (f"{len(missing)} of {len(required)} required credit(s) are not in it{room}: {which}. "
                          + hold_advice.SHORTEN)
            found.setdefault(tuple(item["line"] for item in missing), (reason, []))[1].append(name)
    return problems + [f"{' and '.join(names)}: {reason}" for reason, names in found.values()]


def _credits_over(text: str, required: list[dict[str, Any]], limit: int, compact: bool = True) -> int:
    """By how many characters `text` with every required credit it lacks passes `limit` (0 or less: they fit), as
    add_provenance_attributions would write them: each on its own paragraph, the summary credit line giving way
    when that is what makes room, and (`compact`, a caption's text) the photos' credits in the compact form when that
    is shorter (QF-126b, with the page ids the `required` records carry; credit_reach_problems measures again with
    the longest id for a photo without one, _with_page_id_bound, so a hold does not say "over" when writing the
    credits again would fit them)."""
    def length(body: str) -> int:
        return len(body.rstrip()) + sum(len(item["line"]) + 2 for item in required if not credit_carried(item, body))

    from .beat_images import CREDIT_PREFIXES
    # as it writes them: lines written before QF-42 rewritten first, the complete music line replacing the short one
    text = _drop_superseded_music(rewrite_credit_lines(text), required)
    without = "\n".join(line for line in text.splitlines() if not line.startswith(CREDIT_PREFIXES)).strip()
    forms = [length(text), length(without)]
    if compact:   # a caption's credits (add_provenance_attributions); not the documentary's description
        forms += [len(_with_compact_credits(_without_compact_lines(body), required).rstrip()) for body in (text, without)]
    return min(forms) - limit


# The longest page-id link a Commons file page is measured with when its id is not recorded yet: Commons page ids have
# at most nine digits (the highest of the real runs' ids is 198,099,384), so "?curid=" and nine 9s is an upper bound
# for the link a lookup gives while ids stay below a billion.
_PAGE_ID_BOUND = 999_999_999


def _with_page_id_bound(required: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`required` with each Commons photo whose page id is not recorded given the longest one (_PAGE_ID_BOUND), for
    measuring only: its compact line is then as long as a lookup could make it, never shorter. Its line (the one-photo
    form) is unchanged."""
    return [{**item, "record": {**item["record"], "pageid": _PAGE_ID_BOUND}}
            if item["kind"] == "image" and isinstance(item.get("record"), dict) and not item["record"].get("pageid")
            and commons_file_title(item["record"].get("source_url")) else item
            for item in required]


def ledger_credit_problems(ledger: Path, texts: dict[str, str], limits: dict[str, int] | None = None,
                           reviewed: dict[str, str] | None = None, on_page: Any = None) -> list[str]:
    """credit_reach_problems for the run whose provenance ledger is `ledger` (its bed's rights record is read from
    the ledger's folder). An unreadable ledger is a problem: what the post must credit is then unknown."""
    try:
        data = json.loads(Path(ledger).read_text(encoding="utf-8"))
        required = required_credits(data, Path(ledger).parent)
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        return [f"The run's provenance record could not be read ({type(exc).__name__}), so its credits cannot be checked."]
    return credit_reach_problems(texts, required, limits, reviewed, on_page)


def _sheet_number(record: dict[str, Any], cache: dict | None = None) -> int | None:
    """The number of the photo a credit record is for on its topic's /photos contact sheet (sheet_order), or None
    when it is not one of a topic's photos here (a beat image, a run made on another machine for a topic not here,
    a photo dropped since). The record names the photo by its path, or a path it was made from, under
    assets/<topic>/ (the ledger records its own machine's paths: only the topic and the file name are used)."""
    from .config import ASSETS_DIR
    cache = {} if cache is None else cache
    paths = [record.get("path"), *(record.get("source_paths") or [])] if isinstance(record, dict) else []
    for path in paths:
        parts = [p for p in str(path or "").replace(chr(92), "/").split("/") if p]
        found = [i for i, p in enumerate(parts) if p.lower() == "assets" and i == len(parts) - 3]
        if not found:
            continue
        topic, name = parts[-2], parts[-1]
        if topic not in cache:
            topic_dir = Path(ASSETS_DIR) / topic
            try:
                shown = set_rows(topic_dir, load_credits(topic_dir)) if topic_dir.is_dir() else []
                cache[topic] = [str(i.get("file")) for i in shown if (topic_dir / str(i.get("file"))).is_file()]
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                cache[topic] = []
        if name in cache[topic]:
            return cache[topic].index(name) + 1
    return None


def _distinct_title(title: str, others: list[str]) -> str:
    """`title` cut so that it reads unlike each of `others` (the whole titles of other photos whose cut titles read
    alike): its beginning, cut at a word, then "…" and the fewest last words no other title ends with (a bracket
    opened in them is kept whole). The whole title when it is short enough."""
    words = title.split(" ")
    k = 1
    while k < len(words) and any(o.split(" ")[-k:] == words[-k:] for o in others):
        k += 1
    while k < len(words) and " ".join(words[-k:]).count(")") > " ".join(words[-k:]).count("("):
        k += 1
    tail = " ".join(words[-k:])
    if len(title) <= TITLE_MAX + len(tail) // 2 or k >= len(words) - 1:
        return title
    room = max(16, TITLE_MAX - len(tail) - 2)
    head = []
    for w in words[:len(words) - k]:
        if len(" ".join(head + [w])) > room:
            break
        head.append(w)
    head_text = " ".join(head).rstrip(" ,;:-–—/(") or words[0][:room]
    return f"{head_text}… {tail}"


def _credit_subjects(items: list[dict[str, Any]]) -> dict[int, str]:
    """Each required credit named for the operator (by id(item)), so that no two read alike in one hold reason
    (UI-01h: two photos "Interior of Catacombs - Partisan Resistance Base…" by the same author): a photo on its
    topic's /photos sheet is named by its number there and its title ("photo 3, “title” by author", the
    photos-by-sheet-number convention); a title cut alike as another's keeps the words that tell them apart
    (_distinct_title); two photos with the same whole title and author and no sheet number are counted."""
    cache: dict = {}
    images = [i for i in items if i["kind"] == "image"]
    names = {id(i): (credit_title(i.get("record") or {}), author_name(i.get("record") or {})) for i in images}
    numbers = {id(i): _sheet_number(i.get("record") or {}, cache) for i in images}
    titles = {key: title for key, (title, _) in names.items()}
    for item in images:
        alike = [o for o in images if o is not item and names[id(o)] == names[id(item)]]
        if not alike:
            continue
        whole = sanitise_credit_text((item.get("record") or {}).get("title")) or titles[id(item)]
        others = [sanitise_credit_text((o.get("record") or {}).get("title")) for o in alike]
        others = [o for o in others if o != whole]
        if others:
            titles[id(item)] = _distinct_title(whole, others)
    out = {}
    for item in items:
        if item["kind"] != "image":
            out[id(item)] = _credit_subject(item)
            continue
        number = numbers[id(item)]
        same = [o for o in images if (titles[id(o)], names[id(o)][1], numbers[id(o)])
                == (titles[id(item)], names[id(item)][1], number)]
        count = f" (file {same.index(item) + 1} of {len(same)} so named)" if len(same) > 1 else ""
        out[id(item)] = (f"photo {f'{number}, ' if number else ''}“{titles[id(item)]}”{count} "
                         f"by {names[id(item)][1]}")
    return out


def _credit_subject(item: dict[str, Any]) -> str:
    """A required credit named for the operator: "photo “title” by author", "music “title” by creator", or what
    the notice is."""
    record = item.get("record") or {}
    if item["kind"] == "image":
        return f"photo “{credit_title(record)}” by {author_name(record)}"
    if item["kind"] == "music":
        return f"music “{record.get('title') or 'Unknown'}” by {record.get('creator') or AUTHOR_AT_SOURCE}"
    return {"share_alike": "the share-alike licence notice",
            "clips_adapted": "the notice that the film clips were adapted"}.get(
                item["kind"], "the notice that the photos were adapted")


def _append_credits(text: str, lines: list[str]) -> str:
    for line in lines:
        text = (text or "").rstrip() + "\n\n" + line
    return text or ""


def _drop_superseded_music(text: str, required: list[dict[str, Any]]) -> str:
    """`text` without a music credit written before QF-126 ("🎵 Music: “title” by creator (CC BY 4.0)") for a track
    whose complete line is required: the complete line replaces it, it does not join it."""
    tracks = [(item["line"], item["line"].split(" | ")[0]) for item in required if item["kind"] == "music"]
    lines = (text or "").splitlines()
    kept = [line for line in lines
            if not any(line.strip() != whole and line.strip().startswith(head + " (") for whole, head in tracks)]
    return (text or "") if len(kept) == len(lines) else "\n".join(kept)


def rewrite_share_alike(text: str, used: bool = True) -> str:
    """`text` with the earlier share-alike sentence replaced by today's, in its place (rc92): whenever the credits of a
    copy that is not approved yet are written. A copy that has both keeps today's. Without a share-alike picture in the
    video (`used` False) neither sentence stays: nothing asks us to offer our edit."""
    lines = (text or "").splitlines()
    if not used:
        kept = [line for line in lines if line.strip() not in SHARE_ALIKE_NOTICES]
        return (text or "") if len(kept) == len(lines) else re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip("\n")
    if not any(line.strip() == EARLIER_SHARE_ALIKE_NOTICE for line in lines):
        return text or ""
    has = any(line.strip() == SHARE_ALIKE_NOTICE for line in lines)
    out = []
    for line in lines:
        if line.strip() == EARLIER_SHARE_ALIKE_NOTICE:
            if has:
                continue
            line, has = SHARE_ALIKE_NOTICE, True
        out.append(line)
    return "\n".join(out)


def _without_compact_lines(text: str) -> str:
    """`text` without its compact photo credit lines: they are the pipeline's own writing of the ledger's credits,
    written again, in the form that fits, each time the credits are."""
    lines = (text or "").splitlines()
    kept = [line for line in lines if not compact_credit_works(line)]
    return (text or "") if len(kept) == len(lines) else re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).rstrip()


def _with_compact_credits(caption: str, required: list[dict[str, Any]]) -> str:
    """`caption` with every required credit, the photos' in the compact form (compact_photo_credits). The caption's
    one-photo lines are taken out first, with or without their 📷 (they are the pipeline's own: the photos the
    ledger asks a credit for are all written again below, and a line left by an earlier render for a photo this
    video does not show is not one of its credits), and the compact lines take the photos' place in the order of
    the credits (the share-alike notice, the photos, the adapted notice, the music). A photo the compact form
    cannot carry keeps its one-photo line."""
    lines, covered = compact_photo_credits([item["record"] for item in required if item["kind"] == "image"])
    if not lines:
        return _append_credits(caption, [item["line"] for item in required if not credit_carried(item, caption)])
    own = {item["line"].strip() for item in required}   # written again below, in their order (no drift on a rewrite)
    kept = [line for line in caption.splitlines()
            if not (_credit_fields(line) or _CREDIT_SHAPE.match(line.strip()) or line.strip() in own)]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).rstrip()
    out: list[str] = []
    for item in required:
        if item["kind"] == "image" and item["line"] in covered:
            out, lines = out + lines, []
        elif not credit_carried(item, text):
            out.append(item["line"])
    return _append_credits(text, out)


def _only_shown(text: str, required: list[dict[str, Any]], summary: str) -> str:
    """`text` without a photo's credit line, or an "adapted" notice, that is not among the `required` credits (an
    earlier render's, for a photo this one does not show), and its summary credit line, where it has one,
    as `summary`."""
    from .beat_images import CREDIT_PREFIXES
    kinds = {item["kind"] for item in required}
    lines, out = (text or "").splitlines(), []
    for line in lines:
        if line.startswith(CREDIT_PREFIXES):
            if summary and summary not in out:
                out.append(summary)
        elif not (_credit_fields(line) and not any(
                item["kind"] == "image" and credit_present(item["record"], line) for item in required)
                or line.strip() == ADAPTED_NOTICE and "adapted" not in kinds
                or line.strip() == CLIPS_ADAPTED_NOTICE and "clips_adapted" not in kinds):
            out.append(line)
    return (text or "") if out == lines else re.sub(r"\n{3,}", "\n\n", "\n".join(out)).rstrip()


def add_provenance_attributions(payload, ledger, lookup=None):
    """`payload` with every credit its video must carry (required_credits) in its description and its caption. The
    description takes them all. The caption takes them all when they fit Instagram's 2,200 characters, the summary
    credit line ("📷 Images via ...") giving way first (the per-photo lines and the adapted notice say what it
    said); when the one-photo lines still do not fit, the photos' credits are written in the compact form (QF-126b:
    one line a licence, every photo with its five parts), with the page-id links `lookup` finds when it is given and
    they are needed (find_source_links); when they still do not fit, the ones that fit are added in order and the
    release gate holds the post (release "licence_credits"): a credit is never shortened, and the post never goes out
    without one. The length is the caption's as it is posted (with the illustration disclosure when the run has
    one). Where the ledger says what the cover shows too (COVER_ASSETS), no photo it does not hold keeps a credit in
    them (_only_shown); an earlier ledger's copy is left as it is."""
    data = json.loads(Path(ledger).read_text(encoding="utf-8"))
    # Credit lines already in the copy (a regeneration's held lines, a run written before QF-42) are rewritten
    # first, so the line added below is not a second copy of an old one.
    rewrite_payload_credits(payload)
    required = required_credits(data, Path(ledger).parent)
    used = any(item["kind"] == "share_alike" for item in required)
    for field in CREDITED_TEXT_FIELDS:
        if isinstance(payload.get(field), str):
            payload[field] = rewrite_share_alike(payload[field], used)
    if isinstance(data.get(COVER_ASSETS), list):
        # a film clip has its own line (footage.with_credits)
        summary = caption_credit_line({"images": [{**item["record"], "attribution_required": True} for item in required
                                                  if item["kind"] == "image" and not item["record"].get("changes")]})
        for field in ("caption", "description"):
            if isinstance(payload.get(field), str):
                payload[field] = _only_shown(payload[field], required, summary)
    if not required:
        return payload

    def missing(text):
        return [item["line"] for item in required if not credit_carried(item, text)]

    def fits(text):
        from .publisher import with_disclosure
        return len(with_disclosure(text, payload)) <= CAPTION_MAX

    from .beat_images import CREDIT_PREFIXES
    description = _drop_superseded_music(payload.get("description", ""), required)
    payload["description"] = _append_credits(description, missing(description))
    caption = _without_compact_lines(_drop_superseded_music(payload.get("caption", ""), required))
    whole = _append_credits(caption, missing(caption))
    if not fits(whole) and any(line.startswith(CREDIT_PREFIXES) for line in caption.splitlines()):
        caption = "\n".join(line for line in caption.splitlines() if not line.startswith(CREDIT_PREFIXES)).strip()
        whole = _append_credits(caption, missing(caption))
    if not fits(whole):   # QF-126b: the same credits, each licence and each author written once
        compact = _with_compact_credits(caption, required)
        if not fits(compact) and lookup is not None and find_source_links(Path(ledger), lookup):
            required = required_credits(data, Path(ledger).parent)   # with the page ids just found
            compact = _with_compact_credits(caption, required)
        if fits(compact):
            payload["caption"] = compact
            return payload
    if not fits(whole):   # held by the gate; what fits is still written, in order
        whole = caption
        for line in missing(caption):
            if fits(_append_credits(whole, [line])):
                whole = _append_credits(whole, [line])
    payload["caption"] = whole
    return payload


def resolve_asset_path(item: Path, roots: List[Path]) -> Path:
    """Resolve an exact relative path; never guess by basename."""
    item = Path(item)
    candidates = [item] if item.is_absolute() else [root / item for root in roots]
    matches = {p.resolve() for p in candidates if p.is_file()}
    if len(matches) != 1:
        reason = "missing" if not matches else "ambiguous"
        raise ValueError(f"{reason} asset path: {item}")
    return matches.pop()


# The derivations the provenance ledger accepts (RC provenance round 2, S2): a graphic drawn again at a faster speed
# (graphics.retime_for_beats). Another kind is refused until it is added here deliberately.
DERIVATIONS = frozenset({"retimed_draw"})


def _outside_run(path: Path, run_dir: Path) -> str:
    """Why a derived file (or its derivation record) is not this run's own: "" when both resolve, links and ".."
    followed, inside `run_dir`."""
    from .lineage import derivation_record
    root = Path(run_dir).resolve()
    for p in (Path(path), derivation_record(path)):
        try:
            Path(p).resolve().relative_to(root)   # links and ".." followed
        except (ValueError, OSError):
            return f"The master used {Path(path).name}, which (or whose derivation record) is outside the run folder"
    return ""


# The source record's issues as the review card says them (D-12): what the video uses that its record cannot vouch for,
# and what to do. Matched on the sentences generate_provenance_ledger writes; any other issue is shown as written, its
# absolute paths cut to file names (scrub_paths).
_LEDGER_PLAIN = (
    (re.compile(r"(?P<x>.+?) is recorded as drawn from (?P<y>.+?) but "),
     "the faster version of a graphic ({x}) was not drawn the same way as the graphic it replaces ({y}), so it "
     "can't use that graphic's photo rights."),
    (re.compile(r"The master used (?P<x>.+?), which is neither a planned picture nor recorded as drawn from one"),
     "the video uses {x}, which has no record of where it came from."),
    (re.compile(r"The master used (?P<x>.+?), which \(or whose derivation record\) is outside the run folder"),
     "the video uses {x}, which comes from outside this video's folder."),
    (re.compile(r"(?P<x>.+?) is recorded as derived by .+?, which the ledger does not accept"),
     "the video uses {x}, made in a way its source record does not accept."),
    (re.compile(r"Planned picture (?P<x>.+?) is not in the master"),
     "the planned picture {x} is not in the video."),
    # lineage.derived_original's two errors name whole paths; the card names the file only
    (re.compile(r"Stale derivation record: (?P<x>.+)", re.S),
     "the record of how {x} was made no longer matches the file, so its source can't be confirmed."),
    (re.compile(r"Changed or missing original of (?P<x>.+?): (?P<y>.+)", re.S),
     "the original that {x} was drawn from ({y}) has changed or is missing."),
)

# An absolute path's folders, up to the file's name: a review card never shows them. A Windows or UNC path's folders
# may hold spaces (it starts with its drive or \\); a POSIX path's never do, and it starts at a "/" that no word, dot,
# tilde or slash precedes and a folder name follows (" / " in prose is not a path). A file's name follows.
_PATH_FOLDERS = re.compile(r"(?:(?:\b[A-Za-z]:[\\/]|\\\\)(?:[^\\/\n:;,'\"()<>|?*]+[\\/])+"
                           r"|(?<![\w.~/\\])/(?:[^\s\\/:;,'\"()<>|?*]+/)+)(?=[^\s\\/])")


def _file_name(text: str) -> str:
    """A path as its file's name (both separators: a Windows path read on any host)."""
    return re.split(r"[\\/]", str(text).strip().rstrip("\\/"))[-1]


def scrub_paths(text: str) -> str:
    """`text` with every absolute path cut to its file's name (a last resort for an issue no pattern matches)."""
    return _PATH_FOLDERS.sub("", str(text or ""))


def plain_ledger_issue(issue: str, advice: bool = True) -> str:
    """One provenance-ledger issue in the operator's words, with what to do (hold_advice.RERENDER, phrased per
    surface) unless `advice` is False (a list says it once: ledger_advice); an issue of another kind as it was
    written, its paths cut to file names."""
    text = str(issue or "")
    for pattern, words in _LEDGER_PLAIN:
        found = pattern.match(text)
        if found:
            said = words.format(**{k: _file_name(v) for k, v in found.groupdict().items()})
            return said + (" " + hold_advice.RERENDER if advice else "")
    return scrub_paths(text)


def ledger_advice(issues) -> bool:
    """Whether any of the ledger's issues is one plain_ledger_issue advises a new render for."""
    return any(pattern.match(str(i or "")) for i in issues or [] for pattern, _ in _LEDGER_PLAIN)


def _declaration_mismatch(derived: Path, original: Path) -> str:
    """"" when the derived file's own lineage declaration matches its original's: the same operation, builder, media
    sources and source credits; else what differs, in words."""
    from .lineage import sidecar

    def declaration(path: Path) -> dict | None:
        try:
            data = json.loads(sidecar(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None
    mine, theirs = declaration(derived), declaration(original)
    if mine is None or theirs is None:
        return "one of them has no lineage declaration to compare"
    if mine.get("operation") != theirs.get("operation"):
        return f"was made by {mine.get('operation')!r}, not {theirs.get('operation')!r}"
    a, b = mine.get("settings") or {}, theirs.get("settings") or {}

    def builder(settings: dict) -> Any:
        inputs = settings.get("inputs")
        return inputs.get("builder") if isinstance(inputs, dict) else None

    def media(settings: dict) -> list[str]:
        return sorted(str(Path(m).resolve()) for m in settings.get("media_sources") or [])

    def credits(settings: dict) -> list[str]:
        return sorted(json.dumps(c, sort_keys=True) for c in settings.get("source_credits") or [])
    if not builder(a) or not builder(b):   # rc-provenance R2-N1: no builder named is never "drawn the same way"
        return "one of them names no builder to compare"
    if builder(a) != builder(b):
        return f"was drawn by the {builder(a)!r} builder, not {builder(b)!r}"
    if media(a) != media(b):
        return "was made from other media sources"
    if credits(a) != credits(b):
        return "declares other source credits"
    return ""


def _composed_scenes(master_mp4: Path, issues: list[str]) -> list[str] | None:
    """The scene files the master's composition record lists (its inputs, as the composer recorded them), or None
    when the master has no composition record. An unreadable record is an issue (and None)."""
    path = Path(master_mp4).with_suffix(".composition.json")
    if not path.is_file():
        return None
    try:
        scenes = json.loads(path.read_text(encoding="utf-8"))["scenes"]
        if not isinstance(scenes, dict):
            raise TypeError("its scenes are not a record of files")
        return [str(k) for k in scenes]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        issues.append(f"Unreadable composition record: {path.name}: {exc}")
        return None


def generate_provenance_ledger(
    run_dir: Path, topic: Dict[str, Any], payload: Dict[str, Any],
    master_mp4: Path, vo_path: Optional[Path] = None,
    bed_path: Optional[Path] = None, media_items: Optional[List[Path]] = None,
    self_healing: Optional[Dict[str, Any]] = None, cover_photo: Path | None = None,
) -> Path:
    """Record file identity and available rights evidence without assuming clearance. The assets are the scenes the
    master's composition record lists (what it used); `media_items` are the pictures the plan chose, each scene one of
    them or recorded as drawn from one (lineage.record_derivation). Without a composition record, `media_items`.
    `cover_photo`: the photo the covers are drawn from, recorded apart (COVER_ASSETS): it is no scene of the master, and
    its licence asks for its credit all the same. One that cannot be traced, or whose rights are not verified, is
    marked (COVER_UNTRACED)."""
    from .config import ASSETS_DIR
    run_dir = Path(run_dir).resolve()
    roots = [Path.cwd(), run_dir, run_dir / "graphics", ASSETS_DIR / topic.get("id", "")]
    issues, assets, seen, credit_entries = [], [], set(), []
    set_aside: list[dict[str, Any]] = []   # a review rejection is about the content, not the rights (withdrawn_credit)
    if not media_items:
        issues.append("No composition assets were supplied; coverage cannot be verified")
    lineage_records = {}
    from . import host_state
    for credits_file in {run_dir / CREDITS_FILE, ASSETS_DIR / topic.get("id", "") / CREDITS_FILE}:
        if host_state.current(credits_file).is_file():   # the pool's: this host's copy (QF-111); files beside it
            try:
                data = pool_record(credits_file)
                for entry in (data if isinstance(data, list) else data.get("images", [])):
                    credit_path = Path(entry.get("file", ""))
                    if not credit_path.is_absolute():
                        credit_path = credits_file.parent / credit_path
                    credit_entries.append({**entry, "file": str(credit_path.resolve()),
                                           "_resolved_path": str(credit_path.resolve())})
                set_aside += [{**e, "file": str((credits_file.parent / str(e["file"])).resolve())}
                              for e in (data.get("rejected_by_review") or [] if isinstance(data, dict) else [])
                              if isinstance(e, dict) and e.get("file")]
            except (ValueError, OSError) as exc:
                issues.append(f"Unreadable credits: {credits_file}: {exc}")
    for key in ("beat_image_credits", "footage_credits", "asset_credits"):
        credit_entries.extend(payload.get(key, []))

    def file_record(item):
        try:
            resolved = resolve_asset_path(Path(item), roots)
            return {"path": str(resolved), "sha256": sha256_file(resolved)}
        except ValueError as exc:
            issues.append(str(exc))
            return {"path": str(item), "sha256": "", "status": "failed"}

    def describe(item, record):
        """`record` ({path, sha256} of planned picture `item`) with its lineage, credit and rights evidence."""
        path = Path(record["path"])
        from .lineage import source_chain
        try:
            chain = source_chain(path)
            for source in chain:
                lineage_records[source["path"]] = source
        except (ValueError, KeyError, OSError) as exc:
            issues.append(str(exc))
            chain = []
        source_paths = [Path(source["path"]) for source in chain if source.get("kind") != "lineage"]
        matches = [c for c in credit_entries if any(
            str(c.get(k, "")) == str(item) or str(c.get(k, "")) == str(path)
            for k in ("file", "path", "upscaled", "_resolved_path"))]
        if not matches:
            matches = [c for c in credit_entries if any(
                c.get("_resolved_path", c.get("file")) == str(source)
                for source in source_paths)]
        matches = [c for c in matches if not c.get("_resolved_path") or
                   c["_resolved_path"] in {str(path), *(str(p) for p in source_paths)}]
        if not matches and chain:
            # rc87: a graphic made from a photo that no credits.json lists (the scale graphic's landmark cut-out) is
            # credited by the credit its own lineage record declares for that photo, where the source asks one
            # printed (a map's Natural Earth data asks none: its record stays the drawing's, verified as embedded)
            from .lineage import sidecar as _sidecar
            declared = json.loads(_sidecar(path).read_text(encoding="utf-8")).get("settings") or {}
            matches = [c for c in declared.get("source_credits") or [] if isinstance(c, dict)
                       and c.get("path") in {str(p) for p in source_paths} and c.get("attribution_required")]
        # Identical credit records may occur in both run-local and topic credits.
        matches = list({json.dumps(c, sort_keys=True): c for c in matches}.values())
        rec = matches[0] if len(matches) == 1 else {}
        rights_known = not rights_gap(rec)   # the rule photo readiness counts by (image_review.usable_photos)
        requires_attribution = rec.get("attribution_required")
        if str(rec.get("license", "")).strip().lower().startswith("cc by"):
            requires_attribution = True
        original_drawing = False
        embedded_rights_verified = False
        from .lineage import sidecar
        if chain:
            declaration = json.loads(sidecar(path).read_text(encoding="utf-8"))
            original_drawing = (declaration.get("operation") == "procedural_graphic" and
                                declaration.get("settings", {}).get("original_drawing") is True and
                                not declaration.get("settings", {}).get("media_sources"))
            settings = declaration.get("settings", {})
            declared_sources = settings.get("media_sources", [])
            declared_credits = settings.get("source_credits", [])
            if declaration.get("operation") == "procedural_graphic" and declared_sources:
                embedded_rights_verified = all(any(
                    c.get("path") == source and license_allowed(c.get("license", "")) and
                    c.get("source_url") and c.get("license_url") and c.get("attribution_required") is False
                    for c in declared_credits) for source in declared_sources)
                record["embedded_source_credits"] = declared_credits
        in_house_gap_art = path.name.startswith("gap_gen_")
        illustration_credit = ""
        if in_house_gap_art:
            original_drawing = True
            # A generated illustration says so (2026-11-02, illustration panel): its model and what it was drawn
            # from. The "origin" value stays (tests/test_gap_engine.py locks it); "illustration" carries the detail.
            try:
                inputs = (json.loads(sidecar(path).read_text(encoding="utf-8")).get("settings") or {}).get("inputs") or {}
            except (OSError, ValueError, AttributeError):
                inputs = {}
            model = str(inputs.get("model") or "an image model")
            based_on = ", ".join(str(d) for d in inputs.get("descriptors") or [])
            # The reference images it was drawn from (reliable depiction, 2026-11-02), so a reviewer can trace it:
            # "based on: <reference title>, <licence>".
            refs = [r for r in inputs.get("references") or [] if isinstance(r, dict)]
            if refs:
                based_on = "; ".join(f"{r.get('title') or Path(str(r.get('path') or '')).name}, "
                                     f"{r.get('licence') or 'licence unknown'}" for r in refs)
            record["illustration"] = {"origin": "ai_illustration", "model": model,
                                      "based_on": f"based on: {based_on}" if based_on else "",
                                      "fact_ids": list(inputs.get("fact_ids") or [])}
            if refs:
                record["illustration"]["references"] = [
                    {k: r.get(k) for k in ("title", "licence", "license_url", "url", "source", "artist", "path", "sha256")}
                    for r in refs]
            illustration_credit = f"AI illustration ({model})" + (f", based on: {based_on}" if based_on else "")
        record["origin"] = "archaeological_reconstruction" if in_house_gap_art else ("original_drawing" if original_drawing else "source_media")
        record["source_paths"] = [str(source) for source in source_paths]
        record.update({"file": path.name, "title": rec.get("title", path.stem),
                       "artist": rec.get("artist") or (illustration_credit if in_house_gap_art else None),
                       "license": rec.get("license") or ("AI-generated illustration, not a photograph" if in_house_gap_art else None),
                       "license_url": rec.get("license_url"), "source_url": rec.get("source_url"),
                       **({"pageid": rec["pageid"]} if isinstance(rec.get("pageid"), int) else {}),   # QF-126b
                       # rc92: what a film clip shows, which part of the original it is, and what was changed
                       **{k: rec[k] for k in ("shows", "segment", "window", "changes") if rec.get(k)},
                       "worldwide_basis": _effective_basis(rec),
                       "license_verified_at": rec.get("license_verified_at"),
                       "attribution_required": False if in_house_gap_art else requires_attribution,
                       "rights_status": "verified" if rights_known or original_drawing or embedded_rights_verified or in_house_gap_art else "unverified"})
        return record

    planned = {}
    for item in media_items or []:
        record = file_record(item)
        if record["sha256"] and record["path"] not in planned:
            planned[record["path"]] = (item, record)
    composed = _composed_scenes(Path(master_mp4), issues)
    if composed is None:   # no composition record: the pictures the caller planned
        assets.extend(describe(item, record) for item, record in planned.values())
    else:
        # RC provenance (2026-12-07): the master's own record of its inputs is the source of truth. A planned picture
        # is recorded as it was; a file drawn from one (a graphic drawn again faster: lineage.record_derivation) is
        # recorded as its own asset, linked to its original, whose rights and authorship carry over; any other file
        # is not recorded and is named as an issue, so the release gate's composition_inputs check fails on it.
        from .lineage import derived_original
        used = set()
        for scene in composed:
            key = str(Path(scene).resolve())
            if key in seen:
                continue
            seen.add(key)
            if key in planned:
                used.add(key)
                assets.append(describe(*planned[key]))
                continue
            outside = _outside_run(Path(key), run_dir)   # S1: a derived file is this run's own, record and all
            if outside:
                issues.append(outside)
                continue
            try:
                origin = derived_original(key)
            except (ValueError, KeyError, TypeError, OSError) as exc:
                issues.append(str(exc))
                continue
            if origin is None or origin["path"] not in planned:
                issues.append(f"The master used {Path(key).name}, which is neither a planned picture nor recorded "
                              "as drawn from one")
                continue
            if origin["operation"] not in DERIVATIONS:   # S2: a new kind of derivation is added deliberately
                issues.append(f"{Path(key).name} is recorded as derived by {origin['operation']!r}, which the ledger "
                              f"does not accept (only {', '.join(sorted(DERIVATIONS))})")
                continue
            item, original_record = planned[origin["path"]]
            original = describe(item, dict(original_record))
            record = file_record(Path(key))
            if not record["sha256"]:
                continue
            derived = describe(Path(key), record)
            # M1: the original's rights carry over only when the derived file's own lineage declaration says it was
            # made the same way from the same media and credits; otherwise it is recorded by its own evidence,
            # unverified, and named (a record naming the wrong original never lends it another picture's rights)
            mismatch = _declaration_mismatch(Path(key), Path(origin["path"]))
            if mismatch:
                issues.append(f"{Path(key).name} is recorded as drawn from {Path(origin['path']).name} but {mismatch}")
                derived["rights_status"] = "unverified"
                assets.append(derived)
                continue
            used.add(origin["path"])
            own_attribution = derived.get("attribution_required")
            derived.update({k: v for k, v in original.items() if k not in ("path", "sha256", "file", "source_paths")})
            if own_attribution is True:   # the stricter of the two requirements
                derived["attribution_required"] = True
            derived["source_paths"] = [*derived["source_paths"], origin["path"]]
            derived["derived_from"] = {"path": origin["path"], "sha256": origin["sha256"],
                                       "file": Path(origin["path"]).name, "operation": origin["operation"],
                                       "settings": origin["settings"]}
            lineage_records[origin["path"]] = {"path": origin["path"], "sha256": origin["sha256"]}
            lineage_records[origin["record"]["path"]] = origin["record"]
            assets.append(derived)
        for key in sorted(planned.keys() - used):
            issues.append(f"Planned picture {Path(key).name} is not in the master")
    cover: dict[str, Any] = {}
    if cover_photo is not None:
        so_far = len(issues)
        record = file_record(cover_photo)
        found = describe(cover_photo, record) if record["sha256"] else None
        if found and (len(issues) > so_far or not (found["license"] or found["origin"] != "source_media")):
            found = None   # what it asks for is not known
        if found is None or found["rights_status"] != "verified":
            found = _cover_by_origin(Path(record["path"]), credit_entries + set_aside) or found
        if found:
            cover[COVER_ASSETS] = [found]
        if found is None or found["rights_status"] != "verified":
            cover |= {COVER_UNTRACED: True, COVER_PHOTO: record["path"]}
            logging.getLogger(__name__).warning("The cover's photo has no verified credit record: %s",
                                                Path(cover_photo).name)
        del issues[so_far:]   # the video's record stands on its own scenes
    master = file_record(master_mp4)
    voice = file_record(vo_path) if vo_path else None
    bed = file_record(bed_path) if bed_path else None
    evidence_files = [file_record(p) for p in (run_dir / CREDITS_FILE,
                      host_state.current(ASSETS_DIR / topic.get("id", "") / CREDITS_FILE)) if p.is_file()]
    for audio_path in (vo_path, bed_path):
        if audio_path:
            audio_path = Path(audio_path)
            rights_file = audio_path.with_suffix(audio_path.suffix + ".rights.json")
            if rights_file.is_file():
                evidence_files.append(file_record(rights_file))
                try:
                    rights = json.loads(rights_file.read_text(encoding="utf-8"))
                    for source in rights.get("sources", []):
                        lineage_records[source["path"]] = {"path": source["path"], "sha256": source["sha256"]}
                except (ValueError, KeyError, TypeError) as exc:
                    issues.append(f"Invalid audio source evidence: {exc}")
    review = payload.get("fact_review") or {}
    factual_evidence = [file_record(review[k]) for k in ("sheet_path", "reference_path") if review.get(k)]
    composition_path = Path(master_mp4).with_suffix(".composition.json")
    composition_record = file_record(composition_path) if composition_path.is_file() else None
    resource_paths = set()
    if composition_record:
        try:
            composition = json.loads(composition_path.read_text(encoding="utf-8"))
            for font_path in composition.get("fonts", {}):
                font_path = Path(font_path)
                resource_paths.add(font_path)
                evidence = font_path.parent / "license_evidence.json"
                if evidence.is_file():
                    resource_paths.add(evidence)
                    font_records = json.loads(evidence.read_text(encoding="utf-8"))["fonts"]
                    for font_record in font_records:
                        if font_record["file"] == font_path.name:
                            resource_paths.add(font_path.parent / font_record["license_file"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            issues.append(f"Invalid composition resource evidence: {exc}")
    resource_evidence = [file_record(p) for p in sorted(resource_paths)]
    provenance = {
        "schema_version": "2.0.0", "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "run_id": run_dir.name, "topic_id": topic.get("id", ""), "topic_title": topic.get("title", ""),
        "master_video": master, "voiceover": voice, "ambient_bed": bed,
        "privacy_and_security": {"exif_stripped": "unverified"},
        "self_healing": self_healing or {"status": "not_run", "certified": False},
        "status": "failed" if issues else "recorded", "issues": issues,
        "assets_count": len(assets), "assets": assets, "license_evidence": evidence_files,
        "derived_sources": list(lineage_records.values()), "factual_evidence": factual_evidence,
        "composition_manifest": composition_record, "resource_evidence": resource_evidence,
        **cover,
    }
    prov_path = run_dir / PROVENANCE_FILE
    prov_path.write_text(json.dumps(provenance, indent=2, ensure_ascii=False), encoding="utf-8")
    return prov_path

_ALLOWED = re.compile(r"^(public domain|pd\b|pd-|cc0|cc by \d)", re.IGNORECASE)
# BY-SA 2.0 and later let an adaptation use a later version, so our videos use 4.0; 1.0 does not.
_SHARE_ALIKE = re.compile(r"^cc by-sa [2-4]", re.IGNORECASE)
# What we offer under CC BY-SA 4.0 when a video uses a share-alike picture: our edit of the pictures, never the sound
# (our providers' terms let us use the voice, music and effects, not pass them on under a wider licence) nor the
# other photos, which keep their own licences (rc92, 2026-12-25). The sentence before it promised the whole video:
# it is still recognised everywhere, and carries the credit of a post approved with it, but is never written again.
SHARE_ALIKE_NOTICE = ("🎬 Our edit of the pictures: CC BY-SA 4.0, sound not included: "
                      "https://creativecommons.org/licenses/by-sa/4.0/")
EARLIER_SHARE_ALIKE_NOTICE = "🎬 This video is licensed CC BY-SA 4.0: https://creativecommons.org/licenses/by-sa/4.0/"
SHARE_ALIKE_REFUSED = "We no longer use CC BY-SA (share-alike) photos. A photo needs to be public domain, CC0 or CC BY."
SHARE_ALIKE_GAP = "share-alike"   # rights_gap's reason for one; image_review.rights_held_text says it in full
SHARE_ALIKE_NOTICES = (SHARE_ALIKE_NOTICE, EARLIER_SHARE_ALIKE_NOTICE)


# A photo credit as asset_attribution writes it ("artist | title | licence | source URL | licence URL"), recognised
# by that shape even without its 📷: a copy edit told the caption had too many emoji removed the credits' emoji, and
# their photo titles and Commons ids were then checked as figures (production, Derinkuyu 2026-10-29).
_CREDIT_SHAPE = re.compile(r"^[^|\n]*\|[^|\n]*\|\s*(?:public domain|pd\b|pd-|cc0|cc by)[^|\n]*\|\s*https?://", re.IGNORECASE)
# ... and a compact line (QF-126b: "licence licence-URL | author: “title” URL | ...") the same way.
_COMPACT_SHAPE = re.compile(r"^(?:public domain|pd\b|pd-|cc0|cc by)[^|\n“]*\shttps?://\S+\s*\|[^|\n]*“[^|\n]*”\s+https?://",
                            re.IGNORECASE)


def is_attribution_line(line: str) -> bool:
    """A credit line the pipeline adds to public copy (image, footage, music, the share-alike notice).
    The notice is matched exactly, not by its emoji, so model-written text starting with 🎬 is not one."""
    return (line.startswith(("📷", "🎥", "🎵"))
            or line.strip() in (*SHARE_ALIKE_NOTICES, ADAPTED_NOTICE, CLIPS_ADAPTED_NOTICE)
            or bool(_CREDIT_SHAPE.match(line.strip())) or bool(_COMPACT_SHAPE.match(line.strip())))


# rc91: a short caption's one credit line ("📷 A, B (CC BY / BY-SA, cropped). 🎵 C (CC BY, edited).
# Credits: <address>"). The page it names holds the credits (src/short_caption.py); in a payload it is the
# pipeline's own writing, never a credit by itself.
_SHORT_LINE = re.compile(r"^(?:📷 .+ \(.+, cropped(?:; picture edit BY-SA 4\.0)?\)"
                         r"(?:\. 🎵 .+ \(.+, edited\))?|🎵 .+ \(.+, edited\))"
                         r"(?:\. Credits: \S+)?$")


def is_short_credit_line(line: str) -> bool:
    return " | " not in line and bool(_SHORT_LINE.match(line.strip()))


def without_short_lines(text: str) -> str:
    """`text` without a short caption's credit line, also one changed by hand (a name taken out): an edit sent back with
    one is stored with its full credits, from which the line is written again."""
    from .beat_images import CREDIT_PREFIXES
    lines = (text or "").splitlines()
    kept = [line for line in lines if not (is_short_credit_line(line) or (
        " | " not in line and not line.startswith(CREDIT_PREFIXES)
        and re.match(r"📷.*(?:\(CC BY|[Cc]redits:)", line.strip())))]
    return (text or "") if len(kept) == len(lines) else re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).rstrip()


def is_credit_line(line: str) -> bool:
    """A credit line by its shape, never by its emoji alone (a writer's "🎵 Sound on for the drums." is copy): a
    per-item credit (asset_attribution's pipes, or the compact form), the caption's summary credit line, a footage or
    music credit, or the adapted / share-alike notice."""
    from .beat_images import CREDIT_PREFIXES
    from .footage import CLIP_PREFIX, CREDIT_PREFIX
    s = line.strip()
    return (s in (*SHARE_ALIKE_NOTICES, ADAPTED_NOTICE, CLIPS_ADAPTED_NOTICE) or is_short_credit_line(s)
            or s.startswith((*CREDIT_PREFIXES, CREDIT_PREFIX, CLIP_PREFIX, "🎵 Music:"))
            or bool(_CREDIT_SHAPE.match(s)) or bool(_COMPACT_SHAPE.match(s)))


def without_credit_lines(text: str) -> str:
    """`text` without its credit lines (is_credit_line), blank runs closed up; unchanged when it has none."""
    lines = (text or "").splitlines()
    if not any(is_credit_line(x) for x in lines):
        return text or ""
    return re.sub(r"\n{3,}", "\n\n", "\n".join(x for x in lines if not is_credit_line(x))).rstrip()


def split_attribution(text: str) -> tuple:
    """(the text without the pipeline's credit lines, those lines in order). The writer, the copy edit and the
    caption's length and emoji checks see only the copy someone wrote: the credits are the pipeline's, and their
    📷 and 🎬 counted as the caption's emoji (production, Derinkuyu 2026-10-29)."""
    lines = (text or "").splitlines()
    held = [line for line in lines if is_attribution_line(line)]
    if not held:
        return text or "", []
    kept = "\n".join(line for line in lines if not is_attribution_line(line))
    return re.sub(r"\n{3,}", "\n\n", kept).rstrip(), held


ATTRIBUTED_FIELDS = ("caption", "carousel_caption", "first_comment")


def hold_attribution(payload: Dict[str, Any]) -> tuple:
    """(a copy of `payload` with the credit lines taken out of its copy fields, {field: those lines}): a
    regenerated run starts from a payload that already carries the last render's credits."""
    out, held = dict(payload), {}
    for field in ATTRIBUTED_FIELDS:
        if isinstance(out.get(field), str):
            out[field], lines = split_attribution(out[field])
            if lines:
                held[field] = lines
    return out, held


def restore_attribution(payload: Dict[str, Any], held: Dict[str, List[str]]) -> Dict[str, Any]:
    """`payload` with the credit lines hold_attribution took out appended again, in their order, where missing."""
    for field, lines in (held or {}).items():
        if isinstance(payload.get(field), str):  # the render rewrites them (add_provenance_attributions, QF-42)
            payload[field] = keep_attribution("\n".join(lines), payload[field])
    return payload


def is_hashtag_line(line: str) -> bool:
    return line.strip().startswith("#")


def keep_hashtags(old: str, new: str) -> str:
    """`new` copy keeps `old`'s hashtag lines unless it brings its own: the edit template leaves them
    out (operator, 2026-10-23), so a caption sent back without any keeps the ones it had."""
    if any(is_hashtag_line(line) for line in new.splitlines()):
        return new
    tags = [line for line in old.splitlines() if is_hashtag_line(line)]
    return new.rstrip() + ("\n\n" + "\n".join(tags) if tags else "")


def keep_attribution(old: str, new: str) -> str:
    """`new` copy with the credit lines `old` carried that `new` lacks, appended in their order: an
    edited caption must keep the attribution its licences require (the release gate checks it)."""
    have = {line.strip() for line in new.splitlines()}
    missing = [line for line in old.splitlines() if is_attribution_line(line) and line.strip() not in have]
    return new.rstrip() + ("\n\n" + "\n".join(missing) if missing else "")


def names_share_alike(text: str) -> bool:
    """Whether a typed licence is a share-alike one, whatever its spelling or version: for the words of a refusal."""
    return bool(re.search(r"\bby[ -]?(?:nc[ -]?)?sa\b|share[ -]?alike", text or "", re.IGNORECASE))


def is_share_alike(short_name: str) -> bool:
    return bool(_SHARE_ALIKE.match((short_name or "").strip()))


_PUBLIC_DOMAIN = re.compile(r"^(public domain|pd\b|pd-|cc0)", re.IGNORECASE)


def _effective_basis(rec: dict[str, Any]) -> dict[str, Any] | None:
    from .image_rights import effective_basis
    return effective_basis(rec) or rec.get("worldwide_basis")


def rights_evidence_ok(rec: Dict[str, Any]) -> bool:
    """An allowed licence with its evidence: the source page, and the licence's URL. Public domain and CC0
    have no licence to link to, so their source page (where the status is documented) is the evidence;
    three public-domain Commons images were held for review for lacking a URL (production, 2026-10-23)."""
    return not _evidence_gap(rec)


def unconfirmed_at_source(rec: Any) -> bool:
    """An Openverse photo whose licence was never confirmed at its own source page. One predicate for the hold
    (_evidence_gap) and for the photos whose source is asked again (museum_sources.unconfirmed)."""
    return isinstance(rec, dict) and rec.get("provider") == "openverse" and not rec.get("license_verified_at")


def _evidence_gap(rec: dict[str, Any], share_alike: bool = False) -> str:
    """Why rights_evidence_ok refuses `rec`, in the operator's words ("" when it accepts it). `share_alike`: as it was
    while share-alike photos were used."""
    licence = str(rec.get("license", "") or "")
    if not share_alike and retired_licence(rec):
        return SHARE_ALIKE_GAP
    if not license_allowed(licence, allow_share_alike=True):
        return "licence not accepted"
    if not rec.get("source_url"):
        return "no source page"
    from .source_policy import blocked_source
    if blocked_source(rec):   # an excluded source (QF-126), whatever licence the record states
        return "excluded source"
    from .image_rights import rights_held
    if rights_held(rec):  # public domain needs a worldwide basis: stored, or read from the record's own evidence
        return "public domain not shown worldwide"
    if unconfirmed_at_source(rec):
        return "licence not confirmed at source"
    if rec.get("license_url") or _PUBLIC_DOMAIN.match(licence.strip()):
        return ""
    return "no licence link"


def rights_gap(rec: dict[str, Any], share_alike: bool = False) -> str:
    """Why this photo's rights will not verify at render ("" when they will): the one rule the render's
    rights_status (describe in generate_provenance_ledger) and photo readiness share, so a set counted ready can
    pass the release's rights check (production 2026-12-18: 13 CC BY photos by "Unknown" made a video that could
    never be approved). The licence's evidence (rights_evidence_ok), and for a CC BY licence the title and a named
    author it must credit. `share_alike`: _evidence_gap's."""
    gap = _evidence_gap(rec, share_alike)
    if gap or not str(rec.get("license", "")).strip().lower().startswith("cc by"):
        return gap
    # the name its credit prints (author_name): never "Unknown". A source that names someone the artist field's
    # parser cannot read (dev Corbridge photo: "Corbridge Roman Town Museum: ... by Michael Garlick") is not unknown:
    # its licence is unchanged. selection_gap sets it aside before use and incomplete_credit still checks it.
    if not named_author(rec) and not _names_someone(rec):
        return "author unknown"
    return "" if rec.get("title") else "no title"


def selection_gap(rec: dict[str, Any], share_alike: bool = False) -> str:
    """A photo can have rights evidence and still need a credit correction before automatic use."""
    gap = rights_gap(rec, share_alike=True) if share_alike else rights_gap(rec)
    return gap or ("author missing from credit" if missing_credit_author(rec) else "")


def license_allowed(short_name: str, allow_share_alike: Optional[bool] = None) -> bool:
    """PD / CC0 / CC BY. CC BY-SA no longer (the owner's decision of 2026-12-25: a video with one has to offer our edit
    under it), except in a run that already has such a picture (share_alike_kept), or where the caller asks about a
    post that is made (`allow_share_alike`)."""
    name = (short_name or "").strip()
    if _ALLOWED.match(name):
        return True
    if not _SHARE_ALIKE.match(name):
        return False
    return share_alike_kept() if allow_share_alike is None else allow_share_alike


def share_alike_kept() -> bool:
    """Whether the run already has a CC BY-SA picture with its rights verified (its provenance.json): its Re-render
    then has the same photos to choose from. No other run places one: a new version (Regenerate) is a new run. The
    rule is code, not a setting, so no .env line brings them back. The run is the one in progress
    (run_cost.run_context)."""
    from . import config
    from .run_cost import current_run_id
    run_id = current_run_id()
    if not run_id:
        return False
    try:
        data = json.loads((Path(config.OUTPUT_DIR) / run_id / "provenance.json").read_text(encoding="utf-8"))
        return any(is_share_alike(str(a.get("license") or "")) and a.get("rights_status") == "verified"
                   for a in data.get("assets") or [])
    except (OSError, ValueError, AttributeError, TypeError):   # no ledger yet, or not readable: a new episode's rule
        return False


def retired_licence(record: dict[str, Any]) -> bool:
    """Whether a photo has a licence we no longer use for new videos (CC BY-SA), whoever added it: not in a run that
    already has such a picture."""
    return is_share_alike(str(record.get("license") or "")) and not share_alike_kept()


def normalize(text: str) -> str:
    """Lowercase, accent-free, underscores as spaces: for keyword matching on file titles."""
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in text if not unicodedata.combining(ch)).replace("_", " ").lower()


_JOINERS = re.compile(r"[-'’]")   # hyphens and apostrophes: "Xi'an", "Xi’an", "Xi an", "Xian" one name


def _folds(text: str) -> tuple[str, str, str]:
    """`text` as written, with its hyphens and apostrophes as spaces, and without them (spaces collapsed)."""
    return text, " ".join(_JOINERS.sub(" ", text).split()), " ".join(_JOINERS.sub("", text).split())


def names_any(text: str, keywords: list[str]) -> bool:
    """Whether `text` contains a keyword, both normalized: as written, or with hyphens and apostrophes folded the
    same way on both sides (review R2-2: a keyword "xi an" names "Xi'an City Wall", a keyword "xi'an city wall"
    names "Xian city wall"). Folding only ever adds a match of the same words."""
    title = _folds(text)
    return any(k in title[0] or ((f := _folds(k))[2] and (f[1] in title[1] or f[2] in title[2])) for k in keywords)


def _present_images(topic_dir, images):
    return [row for row in images if row.get("file") and (topic_dir / row["file"]).is_file()]


def load_credits(topic_dir: Path, *, include_missing: bool = False) -> Dict[str, Any]:
    """The host's photo credits. Editors retain temporarily missing rows when writing the ledger back."""
    from . import host_state
    path = topic_dir / CREDITS_FILE
    if not host_state.exists(path):
        return {"reviewed": False, "images": []}
    data = pool_record(path)   # this host's copy of a pool's record (QF-111), else the shipped one
    if isinstance(data, list):  # legacy format
        data = {"reviewed": False, "images": data}
    problem = record_problem(data)
    if problem:
        raise ValueError(problem)
    data.setdefault("reviewed", False)
    if not include_missing:
        data["images"] = _present_images(topic_dir, data["images"])
    return data


_SHOWS_TOPIC = ("yes", "partly", "no")
# A set's record that cannot be read: the file (OSError), its JSON or its fields (ValueError, record_problem), or
# nesting too deep to parse. A rendering bug (TypeError, KeyError...) is not damaged data and is not hidden as one.
PHOTO_RECORD_ERRORS = (OSError, ValueError, RecursionError)


def record_problem(data: Any) -> str:
    """Why a pool's record (credits.json, a dict or the legacy list) cannot decide which photos a video may use, ""
    when it can. Every field a decision reads is checked by type, so a damaged value ("false" for false) is never read
    as its truthiness (TG-G4 review S1-2). Supported legacy shapes stay readable: the bare list, a missing "reviewed",
    a verdict with no "shows_topic" (unchecked), a verdict without "usable" or "safe" (weak)."""
    if isinstance(data, list):
        data = {"images": data}
    if not isinstance(data, dict) or not isinstance(data.get("images"), list):
        return "Photo credits must contain a list of images"
    if not isinstance(data.get("reviewed", False), bool):
        return "Photo credits have an unreadable review state"
    for key, what in (("rejected_by_review", "rejection history"), ("diversity_reserve", "reserve list")):
        rows = data.get(key, [])   # a refill and the drop history read these: a list of records, or absent (N3b)
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            return f"Photo credits have an unreadable {what}"
    for c in data["images"]:
        if not isinstance(c, dict) or not isinstance(c.get("file"), str) or not c["file"]:
            return "Each photo credit needs a file name"
        if Path(c["file"]).name != c["file"] or c["file"] in (".", ".."):
            return "A photo credit names a file outside its set"
        if c.get("operator_keep") is not None and not isinstance(c["operator_keep"], bool):
            return "Photo credits have an unreadable keep mark"
        verdict = c.get("vision_review")
        if verdict is None:
            continue
        if not isinstance(verdict, dict):
            return "Photo credits have an unreadable vision review"
        if "shows_topic" in verdict and verdict["shows_topic"] not in _SHOWS_TOPIC:
            return "Photo credits have an unreadable vision review"
        if any(verdict.get(k) is not None and not isinstance(verdict[k], bool) for k in ("usable", "safe", "kept")):
            return "Photo credits have an unreadable vision review"
        duplicate = verdict.get("duplicate_of")
        if duplicate is not None and (isinstance(duplicate, bool) or not isinstance(duplicate, int)):
            return "Photo credits have an unreadable vision review"
    return ""


# A photo's rights and attribution: the shipped record's for the SAME photo (QF-111 review 1 B2, review 2 B4), so a
# release's credit-line correction (e.g. QF-42's sanitised artist) reaches a host that keeps its own review copy.
# The same photo is the same source (source_url), never the same file name: pool photos are named by position
# (NN_commons.jpg), and in the production sample 21 of 196 same-name photos are a different photo. source_url itself
# is the key and is never taken from the shipped record.
ATTRIBUTION_FIELDS = ("title", "artist", "author", "creator", "credit", "attribution", "license", "license_url",
                      "source", "attribution_required", "provider", "own_work")
HASH_FIELDS = ("sha256", "source_sha256")
# What this host read from a photo's own source page when it confirmed the licence there (license_verified_at:
# museum_sources.reconfirm_openverse, rc87). A confirmation whose statement differs from the record keeps two things
# beside it, written once (museum_sources._record_confirmation) and read only by _confirmation_stands: these fields
# as the record read right after the confirmation (STATED_AT_SOURCE), and what the record stated before in the fields
# the source's statement replaced (REPLACED_AT_SOURCE: the shipped entry's, as this host read it then). No save and
# no release writes either: they are not attribution fields, so the merge below never takes them.
SOURCE_STATED_FIELDS = ("artist", "license", "license_url")
STATED_AT_SOURCE = "license_verification_stated"
REPLACED_AT_SOURCE = "license_verification_replaced"


def _same_photo(entry: dict[str, Any], shipped: dict[str, Any], folder: Path | None) -> bool:
    """Whether a shipped record entry describes the same photo as this host's entry: the same source_url (both
    set), every content hash both entries record equal, and, when both entries' files are on disk, the same bytes."""
    url = str(entry.get("source_url") or "").strip()
    if not url or url != str(shipped.get("source_url") or "").strip():
        return False
    if any(entry.get(k) and shipped.get(k) and entry[k] != shipped[k] for k in HASH_FIELDS):
        return False
    if folder is not None and entry.get("file") != shipped.get("file"):
        mine, theirs = folder / str(entry.get("file") or ""), folder / str(shipped.get("file") or "")
        if mine.is_file() and theirs.is_file() and sha256_file(mine) != sha256_file(theirs):
            return False
    return True


def _confirmation_stands(entry: dict[str, Any], shipped: dict[str, Any]) -> bool:
    """Whether a photo this host confirmed at its source reads the author, licence and licence link kept at the
    confirmation (STATED_AT_SOURCE) over the shipped entry of the same photo. The rule (rc87 review, F2): they stand
    only while the shipped entry, not itself confirmed at the source, still states an accepted licence and exactly
    what it stated when the photo was confirmed: REPLACED_AT_SOURCE in the fields the source's statement replaced,
    STATED_AT_SOURCE in the others (the record's own wording, which the confirmation left as stored). Any shipped
    entry changed since reads as it did before this host could confirm a photo: the release's attribution, whole. A
    key the entry had then and has no more is a change; a key it never had, and still has not, is none. So a
    release's withdrawal (no licence, a refused one, all rights reserved) and its corrections reach a confirmed
    photo, and a confirmation that replaced nothing changes nothing here. This host's attribution fields are never
    read for this: every save writes them as the record read under the release installed then (second review:
    after a release that changed the entry, a save, and a release that changed it back, they are the middle
    release's). A record that keeps no statement reads as the release states."""
    replaced, stated = entry.get(REPLACED_AT_SOURCE), entry.get(STATED_AT_SOURCE)
    if not (entry.get("license_verified_at") and isinstance(replaced, dict) and replaced
            and isinstance(stated, dict) and stated) or shipped.get("license_verified_at"):
        return False
    if not license_allowed(str(shipped.get("license") or ""), allow_share_alike=True):
        return False   # withdrawn (withdrawn_credit's rule), whatever the record stated then
    return all(shipped.get(k) == replaced.get(k, stated.get(k)) for k in SOURCE_STATED_FIELDS)


def with_shipped_attribution(data: dict[str, Any], shipped_path: Path) -> dict[str, Any]:
    """`data` (this host's copy of a pool's record) with the attribution fields of every photo the shipped record
    also lists (the same photo: _same_photo) taken from the shipped record; its source_url, file and review fields
    (reviewed, verdicts, keeps) stay this host's. Rejected photos are corrected the same way. A photo the shipped
    record does not list, an unreadable shipped record: unchanged. A photo whose licence this host confirmed at its
    source reads what the source stated (STATED_AT_SOURCE) only while _confirmation_stands."""
    try:
        shipped = json.loads(Path(shipped_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return data
    if isinstance(shipped, list):
        shipped = {"images": shipped}
    if not isinstance(shipped, dict):
        return data
    folder = Path(shipped_path).parent
    out = dict(data)
    for key in ("images", "rejected_by_review"):
        by_url: dict[str, list] = {}
        for e in shipped.get(key) or []:
            if isinstance(e, dict) and str(e.get("source_url") or "").strip():
                by_url.setdefault(str(e["source_url"]).strip(), []).append(e)
        if not by_url or not isinstance(data.get(key), list):
            continue
        merged = []
        for entry in data[key]:
            if isinstance(entry, dict):
                candidates = by_url.get(str(entry.get("source_url") or "").strip(), [])
                source = next((c for c in candidates if _same_photo(entry, c, folder)), None)
                if source:
                    stated = entry[STATED_AT_SOURCE] if _confirmation_stands(entry, source) else {}
                    entry = {**{k: v for k, v in entry.items() if k not in ATTRIBUTION_FIELDS},
                             **{k: source[k] for k in ATTRIBUTION_FIELDS if k in source},
                             **{k: stated[k] for k in SOURCE_STATED_FIELDS if k in stated}}
            merged.append(entry)
        out[key] = merged
    return out


def pool_record(path) -> Any:
    """A folder's credits.json as this host reads it (QF-111): its own copy when it has one, with the shipped
    record's attribution of the same photos (with_shipped_attribution); else the shipped record. Every reader of a
    pool's record goes through here."""
    from . import host_state
    path = Path(path)
    data = host_state.read_json(path)
    if host_state.current(path) == path or not path.is_file():
        return data
    if isinstance(data, list):
        return with_shipped_attribution({"images": data}, path)["images"]
    return with_shipped_attribution(data, path) if isinstance(data, dict) else data


# What a refused edit says (TG-G3 review R4): what is happening, that nothing changed and what to do next. A copied
# Drop or Keep is stale once the fetch adds photos, so it never says "try again".
POOL_BUSY = ("A photo fetch or check for this topic is running (it can take a few minutes). Nothing was changed. "
             "When it finishes, its numbers may be others: open its pictures again first.")
POOL_BUSY_APPROVE = ("A photo fetch or check for this topic is running (it can take a few minutes). Nothing was "
                     "approved. When it finishes, open the set again: it may hold new photos to look at first.")
KEPT_UNDO_HOURS = 24   # a kept Undo (photo, film, clip) is honoured up to its window plus this, then expires
UNDO_KEPT_EXPIRED = "This kept Undo expired: it could not run within a day after its window ended. The drop stands."
UNDO_ALREADY_KEPT = "Already queued; you'll be told here when it runs."
UNDO_QUEUED = ("A photo fetch or check for this topic is running. Your Undo is kept and runs as soon as it finishes; "
               "you are told here when it is done.")
STALE_APPROVAL = "Images changed since this review. Open its photo set again (/photos N review); nothing was approved."


class PoolBusy(ValueError):
    """Another writer (a fetch, a screening) holds the photo pool: said to the operator as it is."""


# The photo fetcher's exit code when another writer held the pool, so no search was made (EX_TEMPFAIL). Only this
# exit leaves pool_fetched_at unrecorded; a short, held, failed or timed-out search is recorded (TG-G3 review K2).
POOL_BUSY_EXIT = 75


def pool_images(path) -> list[dict[str, Any]]:
    """The photo rows of a pool's record at `path` (its credits.json), in either shape a record has: the current
    {"images": [...]} or the legacy bare list. Every reader of a pool's rows goes through here (TG-G3 review:
    privacy, video QA and the scene planner read only the current shape, and a legacy list made a credited photo
    look uncredited). An unreadable or missing record has no rows."""
    try:
        data = pool_record(path)
    except (OSError, ValueError):
        return []
    rows = data if isinstance(data, list) else data.get("images") if isinstance(data, dict) else None
    return [row for row in rows or [] if isinstance(row, dict)]


@contextmanager
def pool_lock(topic_dir: Path, wait: float = 5):
    """One writer of a photo pool's record at a time, across processes: the operator's Drop, Undo, Keep and Approve,
    and the background screening and review, which call a vision model between reading and writing the record and
    apply their verdicts under this lock to the photos still in the set (TG-G3 review: a screening that loaded the
    set before a Drop saved the dropped row back, and the Drop's Undo was lost). The lock file sits beside this
    host's copy of the record (gitignored publication_locks/). A fetch holds it for its whole pass
    (scripts/fetch_commons_images.py); an edit that cannot get it within `wait` seconds raises PoolBusy."""
    from . import host_state
    from .publication_lock import publication_lock
    with ExitStack() as held:
        try:
            held.enter_context(publication_lock(host_state.host_copy(Path(topic_dir) / CREDITS_FILE), "photo-pool",
                                                wait=wait))
        except ValueError:   # only the lock's own refusal: errors from the caller's work propagate
            raise PoolBusy(POOL_BUSY) from None
        yield


def photo_identity(topic_dir: Path, rows: list[dict[str, Any]]) -> list:
    """The photos a reader saw: each row's file, the bytes it held and its keep mark, in order. A writer that read
    the set before a slow step compares this under pool_lock before it applies anything."""
    return [(row.get("file"), sha256_file(Path(topic_dir) / str(row.get("file") or "")), bool(row.get("operator_keep")))
            for row in rows]


def save_credits(topic_dir: Path, data: Dict[str, Any]) -> None:
    """A pool's record (fetches, the operator's review, drops) goes to this host's copy, never the tracked
    assets/<topic>/credits.json (QF-111: production's rewritten copies made the deployer refuse releases). A folder
    outside the checkout (a run's, a test's) is written in place."""
    from . import host_state
    host_state.write_json(topic_dir / CREDITS_FILE, _with_offline_rows(Path(topic_dir), data))


def _with_offline_rows(topic_dir: Path, data: Any) -> Any:
    """`data` with every row of the record as saved whose photo is not on this host and that `data` does not name at
    all (as a pool photo, a rejection or a reserve), back in its place. Most writers read only the photos present
    here, and wrote the record back without the others: approving, uploading or fetching on a host missing one file
    dropped that photo's credit for good (TG-G3 review). A photo is removed from the record only with its file."""
    from . import host_state
    if not isinstance(data, dict) or not host_state.exists(topic_dir / CREDITS_FILE):
        return data
    try:
        saved = load_credits(topic_dir, include_missing=True)["images"]
    except (OSError, ValueError, TypeError, AttributeError):
        return data
    named = {row.get("file") for key in ("images", "rejected_by_review", "diversity_reserve")
             for row in data.get(key) or [] if isinstance(row, dict)}
    images = list(data.get("images") or [])
    for index, row in enumerate(saved):
        name = row.get("file") if isinstance(row, dict) else None
        if name and name not in named and not (topic_dir / name).is_file():
            images.insert(min(index, len(images)), row)
            named.add(name)
    return data if len(images) == len(data.get("images") or []) else {**data, "images": images}


CREDIT_ADAPTED = " · adapted: cropped, with motion and text added"


def caption_credit_line(credits: Dict[str, Any]) -> str:
    """One compact attribution line for images whose licence requires it."""
    seen, parts = set(), []
    for c in credits.get("images", []):
        if not c.get("attribution_required", True):
            continue
        key = (author_name(c), c.get("license") or "")  # the name, not the whole artist field (2026-10-29)
        if key not in seen:
            seen.add(key)
            parts.append(f"{key[0]} ({key[1]})")
    # CC BY 4.0 s3(a)(1)(B): the video crops, moves and captions each photo, and says so (rc68 review 2)
    # The prefix stays as it is (beat_images.CREDIT_PREFIX finds and replaces this line); the notice goes at its end
    from .beat_images import CREDIT_PREFIX
    return (CREDIT_PREFIX + " " + "; ".join(parts) + CREDIT_ADAPTED) if parts else ""


# ---------------------------------------------------------------- review helpers
TIER_ORDER = ("topic", "kept", "context", "unchecked", "weak")


def sheet_order(topic_dir: Path, images: List[Dict[str, Any]],
                storyboards: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """The order photos are numbered on the contact sheet: those that show the topic first (most relevant
    first), then those you kept, context, unchecked and weak (src/image_review.py tiers). /photos N drop and keep use
    the same order, so "drop 5" removes the photo labelled 5 on the sheet. (A pre-script storyboard led the
    sheet with keyword picks and one repeated caption: operator, 2026-10-25.) `storyboards` is not used."""
    from .image_review import _relevance, tier
    present = [dict(c) for c in images if c.get("file") and (topic_dir / c["file"]).exists()]
    for c in present:
        c["_tier"] = tier(c)

    def place(c):   # as the check sees it: a picture you keep stays where it stood
        return TIER_ORDER.index(tier({k: v for k, v in c.items() if k != "operator_keep"})), -_relevance(c)
    return sorted(present, key=place) or images


def set_rows(topic_dir: Path, data: dict[str, Any], ordered: bool = True) -> list[dict[str, Any]]:
    """The set's pictures and those switched off, each in its place: what the numbers of a topic's page, of /photos N
    and of a check's words ("photo 3, …") all count (picture_set). `ordered` False: as they
    are stored, not by number."""
    rows = list(_present_images(topic_dir, data.get("images") or []))
    inside = {r["file"] for r in rows}
    off = [r for r in data.get("rejected_by_review") or [] if isinstance(r, dict) and r.get("operator_off") is True
           and r.get("file") not in inside]
    for row in sorted(_present_images(topic_dir, off), key=lambda r: r.get("operator_place") or 0):
        rows.insert(min(int(row.get("operator_place") or 0), len(rows)), row)
    return sheet_order(topic_dir, rows) if ordered else rows


def write_contact_sheet(
    topic_dir: Path,
    images: List[Dict[str, Any]],
    storyboards: Optional[List[Dict[str, Any]]] = None,
    *, path: Path | None = None,
) -> Path:
    """Grid of the set's images with tile numbers and optional storyboard beat context. With `path`, the photos as
    given, numbered in that order, drawn there (the review-dropped photos' sheet: never the set's own sheet)."""
    from PIL import Image, ImageDraw

    from .font_engine import choose_face, plain_face
    from .image_review import tier
    from .typography import get_font

    ordered_items = sheet_order(topic_dir, images, storyboards) if path is None else [
        dict(c, _tier=tier(c)) for c in images]

    cell_w, cell_h, cols = 360, 270, 4
    rows = max(1, (len(ordered_items) + cols - 1) // cols)
    sheet = Image.new("RGB", (cols * cell_w, rows * cell_h), "white")
    draw = ImageDraw.Draw(sheet)
    font_num = get_font("Anton", 40)
    font_badge = get_font("Montserrat", 16)
    font_text = get_font("Montserrat", 13)

    for i, c in enumerate(ordered_items):
        x, y = (i % cols) * cell_w, (i // cols) * cell_h
        try:
            with Image.open(topic_dir / c["file"]) as im:
                im.thumbnail((cell_w - 8, cell_h - 8))
                sheet.paste(im, (x + 4, y + 4))
        except (OSError, ValueError, Image.DecompressionBombError):
            # One unreadable file never costs the whole sheet (TG-G3 review): its tile keeps its number and names
            # the file, so it can be dropped while the other photos are reviewed.
            draw.rectangle([x + 4, y + 4, x + cell_w - 4, y + cell_h - 4], fill=(64, 64, 64))
            draw.text((x + cell_w // 2, y + cell_h // 2 - 14), "UNREADABLE FILE", font=font_badge,
                      fill=(252, 165, 165), anchor="mm")
            name = str(c["file"]) if len(str(c["file"])) <= 40 else str(c["file"])[:39] + "…"
            draw.text((x + cell_w // 2, y + cell_h // 2 + 12), name, font=font_text, fill=(241, 245, 249), anchor="mm")
            c = {**c, "vision_review": {"reason": f"Cannot be opened: {c['file']}. Drop it or replace the file."}}

        # Top-left tile number badge (corresponds 1:1 to Beat number)
        draw.rounded_rectangle([x + 10, y + 10, x + 70, y + 66], radius=8, fill=(0, 0, 0))
        draw.text((x + 40, y + 38), str(i + 1), font=font_num, fill=(255, 215, 0), anchor="mm")

        # Top-right: what the vision check made of it, which decides whether a video may use it.
        from .image_review import TIER_LABELS
        t = c.get("_tier", "")
        if t:
            colours = {"topic": ((20, 83, 45), (134, 239, 172)), "kept": ((30, 58, 138), (147, 197, 253)),
                       "context": ((120, 53, 15), (253, 186, 116)), "unchecked": ((51, 65, 85), (203, 213, 225)),
                       "weak": ((127, 29, 29), (252, 165, 165))}
            bg_color, text_color = colours[t]
            label = TIER_LABELS[t].upper()
            badge_w = int(draw.textlength(label, font=font_badge)) + 20
            draw.rounded_rectangle([x + cell_w - badge_w - 12, y + 10, x + cell_w - 12, y + 38], radius=6, fill=bg_color)
            draw.text((x + cell_w - (badge_w // 2) - 12, y + 24), label, font=font_badge, fill=text_color, anchor="mm")

        # Bottom: the check's one-line reason (or the archive title), so a weak pick is visible at a glance.
        why = (c.get("vision_review") or {}).get("reason") or str(c.get("title", "")).removeprefix("File:")
        if why:
            banner_h = 42
            draw.rectangle([x + 4, y + cell_h - banner_h - 4, x + cell_w - 4, y + cell_h - 4], fill=(0, 0, 0))
            snippet = why if len(why) <= 52 else why[:49].rsplit(" ", 1)[0] + "…"
            # QF-94: an archive title no bundled face draws (a CJK or Arabic file name) on this operator sheet is
            # drawn as before, its missing letters as visible .notdef boxes, in the face itself (plain_face): never a
            # failed sheet, and never a refusal recorded on the run's review card (QF-94b), since it is drawn
            face = font_text if choose_face(snippet, font_text) is not None else plain_face(font_text)
            draw.text((x + 12, y + cell_h - banner_h // 2 - 4), snippet, font=face, fill=(241, 245, 249), anchor="lm")

    path = path or topic_dir / CONTACT_SHEET
    sheet.save(path, quality=85)
    return path


def approve_set(topic_dir: Path, min_images: int, digest: str | None = None) -> str:
    """Marks a fetched set reviewed. Raises ValueError if it can't be. With `digest` (the reviewed sheet's
    review_digest) it approves only that set, compared under the pool lock: a fetch that finished while the tap
    waited for the lock added photos the operator never saw (TG-G3 review R2). Raises StalePhotoSelection then."""
    with pool_lock(topic_dir):
        if digest is not None:
            from .telegram_images import review_digest
            if review_digest(topic_dir) != digest:
                raise StalePhotoSelection(STALE_APPROVAL)
        return _approve_set(topic_dir, min_images)


def _approve_set(topic_dir: Path, min_images: int) -> str:
    from . import host_state
    if not host_state.exists(topic_dir / CREDITS_FILE):
        raise ValueError(f"No fetched images for {topic_dir.name}.")
    credits = load_credits(topic_dir)
    if len(credits["images"]) < min_images:
        raise ValueError(f"Only {len(credits['images'])} images; it needs at least {min_images} usable "
                         "pictures. Re-run the fetcher to refill.")
    from . import photo_pool
    photo_pool.refresh(topic_dir, credits["images"])
    diversity = photo_pool.assess(credits["images"])
    credits["pool_diversity"] = diversity
    credits["reviewed"] = True
    credits["reviewed_by"] = "operator"  # a human decision: automatic review never overrides it
    save_credits(topic_dir, credits)
    # Your approval stands, but say when the video could not use the set as it is (it counts Topic + Kept +
    # at most a couple of Context photos: production 2026-10-28 runs failed at start on approved sets).
    from .image_review import readiness, readiness_text
    r = readiness(credits["images"], need=min_images)
    note = "" if r["ready"] else (
        f" Photos not yet checked are looked at before a run; for now {readiness_text(credits['images'], min_images)}."
        if r["pending"] else
        f" A video cannot use it yet: {readiness_text(credits['images'], min_images)}. Keep a photo with "
        f"/photos N keep or add photos that show the topic itself.")
    if not diversity["ok"]:
        note += " Diversity notice: " + "; ".join(diversity["problems"]) + "."
    return f"Approved {len(credits['images'])} images for {topic_dir.name}." + note


PHOTO_UNDO_MINUTES = 10
STALE_PHOTOS = "These photos changed. Open the current set."
PHOTO_SIDECARS = (".source", ".quality.json", ".presentation.json", ".lineage.json")


class StalePhotoSelection(ValueError):
    pass


def _photo_path(topic_dir: Path, name: str) -> Path:
    path = topic_dir / name
    if (path.name != name or path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}
            or path.is_symlink() or path.resolve().parent != topic_dir.resolve()
            or name.lower() in {CONTACT_SHEET, "contact_sheet.png"}):
        raise ValueError("Invalid photo file in this set.")
    return path


def _photo_files(topic_dir, name):
    """The pool image, its preserved source, and its quality, presentation and lineage records."""
    photo = _photo_path(topic_dir, name)
    yield photo
    for suffix in PHOTO_SIDECARS:
        path = photo.with_name(name + suffix)
        if path.is_symlink():
            raise ValueError("Invalid photo sidecar in this set.")
        yield path


def _photo_selection(topic_dir: Path, numbers: list[int], revision: str):
    from .telegram_images import review_digest
    credits = load_credits(topic_dir, include_missing=True)
    shown = set_rows(topic_dir, credits)
    if not revision or revision != review_digest(topic_dir, shown):
        raise StalePhotoSelection(STALE_PHOTOS)
    if not numbers or any(not 1 <= n <= len(shown) for n in numbers):
        raise ValueError(f"Numbers must be between 1 and {len(shown)}.")
    files = [_photo_path(topic_dir, row["file"]) for row in shown]
    if len(set(files)) != len(files):
        raise ValueError("Two tiles refer to the same file. Check the photo set before editing.")
    chosen, inside = {files[n - 1].name for n in numbers}, {row.get("file") for row in credits["images"]}
    if off := [n for n in sorted(set(numbers)) if files[n - 1].name not in inside]:
        raise ValueError(f"Not in use: {', '.join(map(str, off))}. Switch it on on the page of the topic's pictures.")
    return credits, chosen


def _pool_fingerprint(topic_dir, credits):
    """Restore approval on Undo only when the surviving photos and their review are still the same."""
    records = [(row, [(p.name, sha256_file(p)) for p in _photo_files(topic_dir, row["file"]) if p.is_file()])
               for row in _present_images(topic_dir, credits["images"])]
    return hashlib.sha256(json.dumps([credits.get("reviewed"), records], sort_keys=True).encode()).hexdigest()


def _read_receipt(topic_dir: Path, revision: str) -> dict | None:
    if not re.fullmatch(r"[0-9a-f]{32}", revision or ""):
        return None
    try:
        with zipfile.ZipFile(Path(topic_dir) / f".photo-drop-{revision}.zip") as saved:
            return json.loads(saved.read("receipt.json"))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None


def _honoured_until(topic_dir: Path, revision: str, receipt: dict) -> float:
    """When a Drop's Undo lapses: its window, or for an Undo kept inside the window, that window plus
    KEPT_UNDO_HOURS (TG-G3 review K1: a kept Undo was otherwise honoured for ever)."""
    until = float(receipt.get("until", 0))
    return until + KEPT_UNDO_HOURS * 3600 if _undo_requested(topic_dir, revision) else until


def _drop_receipt(topic_dir: Path, revision: str) -> dict | None:
    """A Drop's recovery receipt: its archive (the files and the original credit rows), while its Undo lasts.
    The archive alone is the receipt, never the replaceable rejection list (TG-G3 review)."""
    receipt = _read_receipt(topic_dir, revision)
    return receipt if receipt is not None and time.time() < _honoured_until(topic_dir, revision, receipt) else None


def _undo_marker(topic_dir: Path, revision: str) -> Path:
    return Path(topic_dir) / f".photo-drop-{revision}.undo"


def _undo_requested(topic_dir: Path, revision: str) -> bool:
    """Whether this Drop's Undo was asked for inside its window while the set was busy: it is honoured late."""
    return _undo_marker(topic_dir, revision).is_file()


def request_photo_undo(topic_dir: Path, revision: str) -> bool:
    """Record an Undo tapped inside its window while another writer held the set (TG-G3 review R4: the Undo lapsed
    behind a long fetch). The drop's archive is then kept past its window until the Undo runs, at most
    KEPT_UNDO_HOURS. False when the window had already ended."""
    if not _drop_receipt(topic_dir, revision):
        return False
    _undo_marker(topic_dir, revision).write_text(str(time.time()), encoding="utf-8")
    return True


def kept_photo_undos(topic_dir: Path) -> list[str]:
    """The revisions of this set's kept Undos still owed a run or an expiry message (bot start, TG-G3 review K1).
    A marker whose archive is gone owes nothing and is removed."""
    owed = []
    for marker in Path(topic_dir).glob(".photo-drop-*.undo"):
        revision = marker.name[len(".photo-drop-"):-len(".undo")]
        if re.fullmatch(r"[0-9a-f]{32}", revision) and marker.with_suffix(".zip").is_file():
            owed.append(revision)
        else:
            marker.unlink(missing_ok=True)
    return sorted(owed)


def kept_photo_undo_deadline(topic_dir: Path, revision: str) -> float:
    """The last moment a kept Undo of this Drop may run (0 when its receipt cannot be read)."""
    receipt = _read_receipt(topic_dir, revision)
    return float(receipt.get("until", 0)) + KEPT_UNDO_HOURS * 3600 if receipt else 0.0


def _settle_kept_undo(topic_dir: Path, revision: str, until: float) -> bool:
    """A kept Undo that is refused for good or has expired is no longer owed: its marker goes, so the receipt
    lapses with its normal window, and past that window its archive goes too (TG-G3 review K3: both stayed for
    ever behind a dead Undo button). Call under the pool lock. Returns whether the archive was removed."""
    _undo_marker(topic_dir, revision).unlink(missing_ok=True)
    if time.time() < until:
        return False
    (Path(topic_dir) / f".photo-drop-{revision}.zip").unlink(missing_ok=True)
    return True


def available_photo_drops(topic_dir: Path) -> list[str]:
    """The revisions of this set's Drops that can still be undone, newest first."""
    archives = sorted(Path(topic_dir).glob(".photo-drop-*.zip"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    names = [p.name[len(".photo-drop-"):-len(".zip")] for p in archives]
    return [rev for rev in names if _drop_receipt(topic_dir, rev)]


def _refresh_photo_sheet(topic_dir, images):
    """Keep the local review sheet current. A drawing failure still leaves a receipt and its Undo."""
    try:
        write_contact_sheet(topic_dir, images)
    except Exception as exc:
        logging.getLogger(__name__).warning("Could not refresh the contact sheet in %s: %s", topic_dir, exc)
        return " Reopen the set to rebuild its contact sheet."
    return ""


def drop_images(topic_dir: Path, numbers: list[int], revision: str) -> str:
    """Retain the selected files and their original credit entries before committing the removal."""
    with pool_lock(topic_dir):
        return _drop_images(topic_dir, numbers, revision)


def _drop_images(topic_dir: Path, numbers: list[int], revision: str) -> str:
    from .image_review import readiness, readiness_text
    credits, chosen = _photo_selection(topic_dir, numbers, revision)   # record_problem checked its history (S1-3)
    original = list(credits["images"])
    removed = [(i, row) for i, row in enumerate(credits["images"]) if row.get("file") in chosen]
    was_reviewed = bool(credits.get("reviewed"))
    credits["images"] = [row for row in credits["images"] if row.get("file") not in chosen]
    images = _present_images(topic_dir, credits["images"])
    r = readiness(images, was_reviewed)
    credits["reviewed"] = r["ready"] or r["pending"]
    now = time.time()
    until = now + PHOTO_UNDO_MINUTES * 60
    credits.setdefault("rejected_by_review", []).extend(
        {**row, "operator_drop": revision, "undo_until": until,
         "vision_review": {"reason": "dropped by the operator", "kept": False}}
        for _, row in removed)

    for old in topic_dir.glob(".photo-drop-*.zip"):
        if (re.fullmatch(r"\.photo-drop-[0-9a-f]{32}\.zip", old.name)
                and old.stat().st_mtime <= now - PHOTO_UNDO_MINUTES * 60
                and not _drop_receipt(topic_dir, old.stem[len(".photo-drop-"):])):   # a kept Undo is still owed
            old.unlink()
            old.with_suffix(".undo").unlink(missing_ok=True)
    archive = topic_dir / f".photo-drop-{revision}.zip"
    staged = archive.with_suffix(".tmp")
    files = [p for name in chosen for p in _photo_files(topic_dir, name) if p.name == name or p.is_file()]
    try:
        with zipfile.ZipFile(staged, "w", strict_timestamps=False) as saved:
            for path in files:
                saved.write(path, path.name)
            saved.writestr("receipt.json", json.dumps({
                "until": until, "removed": removed, "reviewed": was_reviewed,
                "order": [row.get("file") for row in original],   # the set before the drop: Undo's neighbours
                "remaining": _pool_fingerprint(topic_dir, credits),
            }))
        staged.replace(archive)
    finally:
        staged.unlink(missing_ok=True)
    save_credits(topic_dir, credits)
    try:
        for path in files:
            path.unlink(missing_ok=True)
    except OSError:
        _undo_photo_drop(topic_dir, revision)
        raise
    count = len(chosen)
    result = f"Removed {count} photo{'s' if count != 1 else ''}. {len(images)} remain."
    if credits["reviewed"]:
        result += " The set stays approved."
    elif images:
        result += " " + readiness_text(images) + "."
    return result + _refresh_photo_sheet(topic_dir, images)


def _restored_place(images: list, order: list | None, row: dict, index: int) -> int:
    """Where an undone photo goes back: right after the nearest photo that preceded it when it was dropped and is in
    the set now (TG-G3 review: undoing two drops oldest first swapped two surviving photos). A receipt from before
    the order was recorded uses its index."""
    if not order or row.get("file") not in order:
        return min(index, len(images))
    files = [r.get("file") for r in images]
    for before in reversed(order[:order.index(row.get("file"))]):
        if before in files:
            return files.index(before) + 1
    return 0


def undo_photo_drop(topic_dir: Path, revision: str, wait: float = 5) -> str:
    with pool_lock(topic_dir, wait=wait):
        return _undo_photo_drop(topic_dir, revision)


def _undo_photo_drop(topic_dir: Path, revision: str) -> str:
    credits = load_credits(topic_dir, include_missing=True)
    rejected = credits.get("rejected_by_review", [])
    archive = topic_dir / f".photo-drop-{revision}.zip"
    if not re.fullmatch(r"[0-9a-f]{32}", revision) or not archive.is_file():
        # The archive is the receipt (removed once undone or expired); the rejection list is only its record.
        return "This drop has already been undone or is unavailable."
    refusal = ""
    with zipfile.ZipFile(archive) as saved, ExitStack() as rollback:
        receipt = json.loads(saved.read("receipt.json"))
        kept = _undo_requested(topic_dir, revision)
        if time.time() >= receipt["until"] and not kept:
            return "The Undo window for this drop has ended."
        still_reviewed = receipt["reviewed"] and _pool_fingerprint(topic_dir, credits) == receipt["remaining"]
        active = {topic_dir / row["file"] for row in credits["images"] if row.get("file")}
        files = [p for _, row in receipt["removed"] for p in _photo_files(topic_dir, row["file"])]
        archived = set(saved.namelist())
        if time.time() >= _honoured_until(topic_dir, revision, receipt):
            refusal = UNDO_KEPT_EXPIRED
        elif any(path in active or (path.exists() and
                                    (path.name not in archived or path.read_bytes() != saved.read(path.name)))
                 for path in files):
            refusal = "A new photo uses the same filename."
        else:
            for path in files:
                if path.name in archived and not path.exists():
                    # If an interrupted Undo already put a file back, the check above verifies its bytes.
                    staged = archive.with_suffix(".restore.tmp")
                    try:
                        staged.write_bytes(saved.read(path.name))
                        staged.replace(path)
                        rollback.callback(path.unlink, missing_ok=True)
                    finally:
                        staged.unlink(missing_ok=True)
            for index, row in receipt["removed"]:
                credits["images"].insert(_restored_place(credits["images"], receipt.get("order"), row, index), row)
            credits["rejected_by_review"] = [row for row in rejected if row.get("operator_drop") != revision]
            credits["reviewed"] = bool(still_reviewed)
            credits["photo_edit"] = revision  # restoring the same bytes never re-arms the original copied Drop
            save_credits(topic_dir, credits)
            rollback.pop_all()
    if refusal == UNDO_KEPT_EXPIRED:
        _settle_kept_undo(topic_dir, revision, receipt["until"])
        return refusal
    if refusal:   # refused for good: a kept Undo is no longer owed (K3); the photo stays only while its window lasts
        if kept and _settle_kept_undo(topic_dir, revision, receipt["until"]):
            return refusal + " The Undo cannot run, so the drop stands; the current set is unchanged."
        return refusal + " The current set and the dropped photo are preserved."
    archive.unlink()
    _undo_marker(topic_dir, revision).unlink(missing_ok=True)
    count = len(receipt["removed"])
    return (f"Restored {count} photo{'s' if count != 1 else ''} to the set."
            + _refresh_photo_sheet(topic_dir, _present_images(topic_dir, credits["images"])))


def keep_images(topic_dir: Path, numbers: list[int], revision: str, keep: bool = True) -> str:
    """Change the keep mark of the selected assets from one numbered sheet."""
    with pool_lock(topic_dir):
        return _keep_images(topic_dir, numbers, revision, keep)


def _keep_images(topic_dir: Path, numbers: list[int], revision: str, keep: bool) -> str:
    credits, chosen = _photo_selection(topic_dir, numbers, revision)
    images = credits["images"]
    for im in images:
        if im.get("file") in chosen:
            if keep:
                im["operator_keep"] = True
            else:
                im.pop("operator_keep", None)
    credits["photo_edit"] = revision
    save_credits(topic_dir, credits)
    count = len(chosen)
    return (f"{'Kept' if keep else 'Cleared the keep mark on'} {count} photo{'s' if count != 1 else ''}."
            + _refresh_photo_sheet(topic_dir, _present_images(topic_dir, images)))


# ---------------------------------------------------------------- restore what the automatic review dropped
# Stability release, row A3 (2026-12-18): a photo the vision review dropped was never fetched again and had no way
# back. They stand at the end of the topic's page, where one tap switches one on (picture_set).
def review_dropped(topic_dir: Path) -> list[dict[str, Any]]:
    """The rows the automatic review dropped (not an operator Drop) whose file is on this host and not in the set,
    in stored order, each once: the numbering of the dropped photos' sheet."""
    credits = load_credits(topic_dir, include_missing=True)
    taken = {row.get("file") for row in credits["images"]}
    out = []
    for row in credits.get("rejected_by_review") or []:
        name = row.get("file") if isinstance(row, dict) else None
        if not name or row.get("operator_drop") or name in taken:
            continue
        try:
            if not _photo_path(topic_dir, name).is_file():
                continue
        except ValueError:
            continue
        taken.add(name)
        out.append(row)
    return out


def dropped_name(number: int, row: dict[str, Any]) -> str:
    """A photo on the dropped photos' sheet as the operator knows it: "photo 2, <title>", never its file name."""
    title = str(row.get("title") or "").removeprefix("File:").rsplit(".", 1)[0]
    return f"photo {number}, {title}" if title else f"photo {number}"
