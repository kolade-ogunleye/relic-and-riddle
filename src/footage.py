"""
src/footage.py
==============
Real footage as supporting cuts, from clips an operator supplies (Telegram: send the video file
with the caption "/footage <topic>"). They live in assets/<topic>/footage/ and the operator vouches
for their rights. Automated stock/YouTube scrapers were retired: they could not prove a licence
for what they fetched, and downloading from YouTube conflicts with its Terms of Service.

Also the shared, guarded downloader and ffprobe used for AI motion results (src/motion.py).

Rules that keep footage within Meta's originality guidelines and honest:
- Footage is evidence for our narration, never the video: the scene planner caps it at
  FOOTAGE_MAX_SHARE of the runtime, one segment per source video, original audio removed.
- Security: downloads are HTTPS from each provider's media hosts only, streamed with a
  size cap; ffmpeg reads local files only (-protocol_whitelist file) and every clip is
  re-encoded.
"""

import json
import logging
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

from . import commons, config, sentence_ends, url_guard
from .encoding import BT709_FLAGS, X264_THREADS, to_bt709

log = logging.getLogger(__name__)

SEGMENT_SECONDS = 6.0          # longest beat plus transitions (matches graphics.CLIP_SECONDS)
MAX_BYTES = config.FOOTAGE_MAX_MB * 1_000_000  # originals are deleted once the segment is cut
ALLOWED_HOSTS = {
    # Commons serves originals from upload.wikimedia.org and, since late 2026, its API's thumburl renditions from
    # thumb.wikimedia.org (source health audit, 2026-12-07: every thumbnail was refused before this).
    "commons": {"upload.wikimedia.org", "thumb.wikimedia.org"},
    # AI motion results (src/motion.py). A leading dot allows that domain's subdomains.
    "kling": {".klingai.com"},
    # Archive film (src/archive_film.py): archive.org/download redirects to its ia*.us.archive.org servers.
    "archive": {"archive.org", ".archive.org"},
    # Still images. Only The Met is searched beside Commons (src/museum_sources.py); Openverse, NASA and the
    # Smithsonian are no longer (rc92), but a photo a set holds from one of them can be fetched again from its own host
    # (src/photo_orientation.py). Openverse's files are on Flickr's or Wikimedia's servers.
    "openverse": {".staticflickr.com", "upload.wikimedia.org", "thumb.wikimedia.org"},
    # The Met's API names images.metmuseum.org, which since December 2026 redirects every picture to images2
    # (checked 2026-12-25: 302, then the JPEG). Until this every Met picture was refused.
    "met": {"images.metmuseum.org", "images2.metmuseum.org"},
    "nasa": {"images-assets.nasa.gov"},
    # ids.si.edu's download links redirect to the Smithsonian's own Open Access bucket (AWS Registry of Open Data,
    # "smithsonian-open-access", managed by the Smithsonian; 2026-12-21): that one bucket, no other S3 host.
    "smithsonian": {"ids.si.edu", "smithsonian-open-access.s3-us-west-2.amazonaws.com"},
}
# Still-image providers: a picture whose provider is not recorded (a Commons search result, a credits.json entry)
# may come from any of their hosts.
IMAGE_PROVIDERS = ("commons", "openverse", "met", "nasa", "smithsonian")
CREDIT_PREFIX, CLIP_PREFIX = "🎥 Footage:", "🎥 Film clip:"   # real film; one that is not recorded as real
VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv", ".webm")   # the files a footage folder offers as clips


def _host_allowed(host: str, provider: str) -> bool:
    return bool(host) and any(host == h or (h.startswith(".") and host.endswith(h)) for h in ALLOWED_HOSTS[provider])


def url_allowed(url: str, provider: str | None) -> bool:
    """An https URL on the provider's hosts (any image provider's hosts when `provider` is None) whose host is
    public (src/url_guard: no private, loopback or link-local address, no local name). Every provider's hosts are
    fixed names (QF-44)."""
    if provider is None:
        return url_guard.checked(url, lambda h: any(_host_allowed(h, p) for p in IMAGE_PROVIDERS), resolve=False)
    if provider not in ALLOWED_HOSTS:
        return False
    return url_guard.checked(url, lambda h: _host_allowed(h, provider), resolve=False)


# ----------------------------------------------------------- download & clip
def download(url: str, provider: str, dest: Path, extra_headers: Optional[dict] = None, max_bytes: Optional[int] = None) -> Path:
    """HTTPS from the provider's media hosts only, streamed with a size cap (archive film has its own, larger one)."""
    cap = max_bytes or MAX_BYTES
    parsed = urlparse(url)
    if not url_allowed(url, provider):
        raise ValueError(f"refusing to download from {parsed.scheme}://{parsed.hostname}")
    headers = commons.headers_for(url)   # the contact only for a Wikimedia host
    headers = {**headers, **(extra_headers or {})}
    # a Wikimedia host only through the shared 429 hold (rc89: commons.get)
    with commons.get(url, stream=True, timeout=(15, 120), headers=headers, allow_redirects=False) as resp:
        if resp.is_redirect:
            location = urljoin(url, resp.headers.get("Location", ""))
            if not url_allowed(location, provider):
                raise ValueError(f"refusing redirect to {urlparse(location).hostname}")
            return download(location, provider, dest, max_bytes=cap)  # credentials are not forwarded
        resp.raise_for_status()
        declared = int(resp.headers.get("Content-Length") or 0)
        if declared > cap:  # don't start a download that would only hit the cap
            raise ValueError(f"download exceeds the size cap ({declared / 1e6:.0f} MB)")
        ctype = resp.headers.get("Content-Type", "")
        if not (ctype.startswith("video/") or ctype in ("application/ogg", "application/octet-stream", "binary/octet-stream")):
            raise ValueError(f"unexpected content type {ctype!r}")
        size = 0
        with open(dest, "wb") as f:
            for chunk in resp.iter_content(1 << 20):
                size += len(chunk)
                if size > cap:
                    raise ValueError("download exceeds the size cap")
                f.write(chunk)
    return dest


def probe(path: Path) -> Dict[str, Any]:
    """Local-only ffprobe of the first video stream."""
    out = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-select_streams", "v:0",
                          "-show_entries",
                          "stream=width,height,color_space,sample_aspect_ratio:stream_side_data=rotation:"
                          "format=duration,format_name", "-of", "json", str(path)],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if out.returncode != 0:
        raise ValueError(f"not a readable video: {out.stderr[-200:]}")
    data = json.loads(out.stdout)
    fmt = data.get("format", {}).get("format_name", "")
    if any(bad in fmt for bad in ("hls", "concat", "playlist", "m3u", "dash")):
        raise ValueError(f"refusing container format {fmt}")
    s = (data.get("streams") or [{}])[0]
    return {"width": int(s.get("width") or 0), "height": int(s.get("height") or 0),
            "duration": float(data.get("format", {}).get("duration") or 0),
            "color_space": s.get("color_space") or "", "pixels": s.get("sample_aspect_ratio") or "",
            "rotation": next((int(d["rotation"]) for d in s.get("side_data_list") or [] if d.get("rotation")), 0)}


FILL = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30"
# rc92: how much a hand-picked clip's window may be enlarged to the frame's width (operator ruling, 2026-12-25: the
# picture takes the frame, with the ground only as a margin; a wide window left two thirds of it black).
ENLARGE_MAX = 1.35
WINDOW_AIR = 40             # px of picture kept under the lowest caption line, the covers' gap to their type
CLIP_CHANGES = "Shortened, cropped, sound removed."
WHOLE_CHANGES = "Shortened, sound removed."

# What a clip shows, as its own record states it (rc92): real film, or a reconstruction (by computer or staged).
REAL, RECONSTRUCTION = "real", "reconstruction"


def shows(record: Any) -> str:
    """REAL only where the clip's record says so ("shows": "real"); a record that does not say counts as a
    RECONSTRUCTION, and is labelled as one while it is on screen."""
    return REAL if isinstance(record, dict) and record.get("shows") == REAL else RECONSTRUCTION


# rc92 review M4: until rc91 every film clip was called "real archive film" and shown without a word. A checksum with this
# mark reads there as other bytes, so an earlier release leaves the clip out (and a hand-cut clip still waiting has a
# "clip_id" where it looks for an "id", so its sheet can only drop it: src/clips.py, archive_film._pending).
GUARD = "rc92:"


def guarded(record: Any, digest: str) -> str:
    """The checksum a clip's record keeps: its bytes' own, behind GUARD unless the clip is recorded as real."""
    return digest if shows(record) == REAL else GUARD + digest


def recorded_digest(record: dict[str, Any]) -> str:
    return str(record.get("sha256") or "").removeprefix(GUARD)


def windowed(info: dict[str, Any]) -> bool:
    """Whether a clip is drawn whole on the ground: a hand-picked one (its record states its "segment") whenever its
    window is not the frame's own shape; any other when it is wider than 4:5, which a fill would crop most of away."""
    w, h = info.get("width") or 0, info.get("height") or 0
    return bool(w and h and w / h > (0.57 if info.get("segment") else 0.8))


def window_top(height: int) -> int:
    """The first row of a picture `height` px tall at the frame's width: in the middle of the frame when it reaches the
    corner label that way; else up toward the label, as far as its foot still carries the captions; one that fits
    whole between the label and the captions stands there."""
    from .safe_zones import caption_band_top, safe_box
    _, label, _, foot = safe_box("reel")
    middle = (1920 - height) // 2
    if middle <= label:
        return max(0, middle)
    band, under = caption_band_top(), label + 53   # the label's plate ends 53 px under the box's top
    if height <= band - under:
        return (under + band - height) // 2
    return max(label, min(middle, foot + WINDOW_AIR - height))


def frame_filter(info: dict[str, Any]) -> list[str]:
    """ffmpeg's filter arguments for a 1080x1920 frame: an upright source fills it. Any other is shown whole at the
    frame's width (filling cropped a 270 px strip of a 640x480 film and blew it up four times, 2026-10-28), its edges
    clean on the brand's plain INK, as the upright covers set a photograph (window_top)."""
    if not windowed(info):
        return ["-vf", FILL]
    from . import brand
    height = min(1920, round(1080 * info["height"] / info["width"] / 2) * 2)
    ink = "0x{:02X}{:02X}{:02X}".format(*brand.INK)
    return ["-vf", f"scale=1080:{height}:flags=lanczos,pad=1080:1920:0:{window_top(height)}:color={ink},fps=30"]


def frame_filter_bt709(info: dict[str, Any]) -> list[str]:
    """frame_filter, then BT.709 limited range, tagged, read with the source's own matrix (QF-01)."""
    kind, graph = frame_filter(info)
    return [kind, f"{graph},{to_bt709(info.get('color_space'), info.get('height') or 0)}"]


def make_segment(src: Path, info: Dict[str, Any], out: Path) -> Path:
    """A muted 1080x1920 H.264 segment of the video, plus a poster frame. A hand-picked clip (info["segment"], its
    record's: src/clips.py) is the segment already: all of it. A record without one gives SEGMENT_SECONDS from the
    core b-roll part."""
    dur, seconds = info["duration"], SEGMENT_SECONDS
    if info.get("segment"):
        start, seconds = 0.0, min(dur, float(info["segment"]["seconds"]))
    elif dur < SEGMENT_SECONDS:
        raise ValueError(f"too short ({dur:.1f}s)")
    # Target 35% into video to capture core documentary b-roll (skipping intros and outros)
    elif dur * 0.7 >= SEGMENT_SECONDS:
        start = dur * 0.35
    elif dur * 0.8 >= SEGMENT_SECONDS:
        start = dur * 0.15
    else:
        start = max(0.0, (dur - SEGMENT_SECONDS) / 2)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-protocol_whitelist", "file", "-ss", f"{start:.2f}",
                    "-t", f"{seconds:.2f}", "-i", str(src), "-an", *frame_filter_bt709(info),
                    "-c:v", "libx264", "-preset", "medium", "-crf", "17", *X264_THREADS, *BT709_FLAGS, "-pix_fmt", "yuv420p", str(out)],
                   check=True, timeout=600, capture_output=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-protocol_whitelist", "file", "-ss", f"{seconds / 2:.2f}", "-i",
                    str(out), "-frames:v", "1", str(out.with_suffix(".jpg"))], check=True, timeout=60, capture_output=True)
    return out


# ------------------------------------------------------------------ the operator's clip (/footage upload)
UPLOAD_MOVIE, UPLOAD_RIGHTS = "curated_footage.mp4", "curated_footage.json"
UPLOADS = ".uploads"            # staging and the replaced pair, never read as footage (get_curated_footage: files only)
UPLOAD_UNDO_MINUTES = 10


def _upload_receipts(folder: Path) -> list[Path]:
    """Live Undo receipts of uploads, newest first; expired ones and their saved pair are removed. A receipt whose
    Undo was kept lives KEPT_UNDO_HOURS past its window (archive_film.undo_deadline)."""
    from .archive_film import undo_lapsed
    live = []
    for receipt in (folder / UPLOADS).glob("*.receipt.json") if (folder / UPLOADS).is_dir() else []:
        deadline = receipt.name.partition("-")[0]
        if not deadline.isdecimal():
            continue
        token = receipt.name.partition(".")[0]
        if undo_lapsed(token, (receipt.parent / f"{token}.requested").is_file()):
            for path in receipt.parent.glob(token + ".*"):
                path.unlink(missing_ok=True)
        else:
            live.append(receipt)
    return sorted(live, key=lambda r: r.name, reverse=True)


def _put_back(folder: Path, token: str, prior: dict) -> None:
    """The movie and rights record as they were before upload `token`: the saved copies, or neither."""
    import os
    import shutil
    saved = folder / UPLOADS
    for name, kept in ((UPLOAD_MOVIE, f"{token}.prior.mp4"), (UPLOAD_RIGHTS, f"{token}.prior.json")):
        if prior.get(name):
            staged = saved / f"{token}.restore.tmp"
            shutil.copyfile(saved / kept, staged)
            os.replace(staged, folder / name)
        else:
            (folder / name).unlink(missing_ok=True)


def save_upload(folder: Path, staged: Path, record: dict[str, Any]) -> tuple[str, str]:
    """Publish an uploaded clip and its rights record as one pair under the footage writer lock (TG-G3 review: a
    failed rights write left the new clip under the previous clip's licence). The record carries the clip's digest,
    so a record never vouches for other bytes (get_curated_footage). The pair it replaces is kept for an Undo of
    UPLOAD_UNDO_MINUTES; any failure puts that pair back. The same clip with the same rights sent again changes
    nothing. Returns (status, token): status "saved", "replaced" or "unchanged"; the token names the Undo."""
    import os
    import shutil
    from uuid import uuid4

    from .atomic_files import write_json
    from .credits import sha256_file
    from .publication_lock import publication_lock
    movie, rights = folder / UPLOAD_MOVIE, folder / UPLOAD_RIGHTS
    digest = sha256_file(staged)
    record = {**record, "sha256": guarded(record, digest)}
    with publication_lock(rights, "curated-footage", wait=10):
        try:
            current = json.loads(rights.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            current = None
        if sha256_file(movie) == digest and isinstance(current, dict) and current == record:
            return "unchanged", ""
        _upload_receipts(folder)
        saved = folder / UPLOADS
        saved.mkdir(parents=True, exist_ok=True)
        token = f"{round((time.time() + UPLOAD_UNDO_MINUTES * 60) * 1000)}-{uuid4().hex[:12]}"
        prior = {UPLOAD_MOVIE: movie.is_file(), UPLOAD_RIGHTS: rights.is_file()}
        if prior[UPLOAD_MOVIE]:
            shutil.copyfile(movie, saved / f"{token}.prior.mp4")
        if prior[UPLOAD_RIGHTS]:
            shutil.copyfile(rights, saved / f"{token}.prior.json")
        write_json(saved / f"{token}.receipt.json", {"prior": prior, "sha256": digest, "record": record})
        try:
            os.replace(staged, movie)
            write_json(rights, record)
        except BaseException:
            _put_back(folder, token, prior)
            for path in saved.glob(token + ".*"):
                path.unlink(missing_ok=True)
            raise
        return ("replaced" if prior[UPLOAD_MOVIE] else "saved"), token


def request_undo(folder: Path, token: str) -> bool:
    """Keep an upload's Undo asked for inside its window that cannot run now (a video of the topic is being made):
    its receipt and the replaced pair outlive the window until it runs (TG-G3 review R4)."""
    from .publication_lock import publication_lock
    with publication_lock(folder / UPLOAD_RIGHTS, "curated-footage", wait=10):
        if not any(r.name == f"{token}.receipt.json" for r in _upload_receipts(folder)):
            return False
        (folder / UPLOADS / f"{token}.requested").write_text(str(time.time()), encoding="utf-8")
        return True


def kept_undos(folder: Path) -> list[str]:
    """The tokens of this folder's kept upload Undos, still owed a run or an expiry message (bot start)."""
    saved = folder / UPLOADS
    found = [m.name.partition(".")[0] for m in saved.glob("*.requested")] if saved.is_dir() else []
    return sorted(t for t in found if re.fullmatch(r"[0-9]{13}-[0-9a-f]{12}", t))


def settle_kept_undo(folder: Path, token: str) -> None:
    """A kept Undo that expired or was refused for good is no longer owed: its request goes, so the receipt lapses
    with its normal window, and one already past that window goes at once (TG-G3 review K3)."""
    from .publication_lock import publication_lock
    with publication_lock(folder / UPLOAD_RIGHTS, "curated-footage", wait=10):
        _settle(folder, token)


def _settle(folder: Path, token: str) -> None:
    (folder / UPLOADS / f"{token}.requested").unlink(missing_ok=True)
    _upload_receipts(folder)


def undo_upload(folder: Path, token: str) -> str:
    """Put back the clip and rights record that upload `token` replaced (or remove a first clip), while its Undo
    lasts and the clip is still the one uploaded."""
    from .credits import sha256_file
    from .publication_lock import publication_lock
    with publication_lock(folder / UPLOAD_RIGHTS, "curated-footage", wait=10):
        receipt = next((r for r in _upload_receipts(folder) if r.name == f"{token}.receipt.json"), None)
        if receipt is None:
            return "This Undo is no longer available."
        saved = json.loads(receipt.read_text(encoding="utf-8"))
        if sha256_file(folder / UPLOAD_MOVIE) != saved["sha256"]:
            _settle(folder, token)   # refused for good: a kept Undo is no longer owed (K3)
            return "The clip changed after this upload; nothing was undone."
        _put_back(folder, token, saved["prior"])
        for path in receipt.parent.glob(token + ".*"):
            path.unlink(missing_ok=True)
        return ("Put back the clip this upload replaced." if saved["prior"].get(UPLOAD_MOVIE)
                else "Removed the uploaded clip.")


LEFT_OUT = "left_out.json"


def left_out_note(work_dir: Path) -> str:
    """The review card's line for the clips the last ingest left out, and why ("" when none)."""
    try:
        left = json.loads((Path(work_dir) / LEFT_OUT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return "🎥 Clip(s) left out: " + "; ".join(f"{r['title']}: {r['why']}" for r in left) if left else ""


# "CC BY 4.0", "CC BY 3.0 DE": versions before 4.0 have national ones, and NC, ND and SA are never a country here
_CC_BY = re.compile(r"CC BY (4\.0|[1-3]\.\d(?: (?!NC|ND|SA)[A-Z]{2,3})?)", re.IGNORECASE)
_FREE = re.compile(r"CC0(?: 1\.0)?|Public domain(?: mark)?(?: 1\.0)?", re.IGNORECASE)
_BY_ADDRESS = re.compile(r"https?://(?:www\.)?creativecommons\.org/licenses/by/(\d\.\d)(?:/.*)?", re.IGNORECASE)
NOT_A_MAKER = ("", "unknown", "curated archive", "internet archive", "wikimedia commons", "author on source page")
SHARE_ALIKE_WHY = ("a video made with it must itself be published under CC BY-SA 4.0, and our voice, music and sound "
                   "effects cannot be")


def clip_licence_problem(record: Any) -> str:
    """Why a film clip's rights do not let it be used, "" when they do: the one rule of the cut, the film sheet, the
    loader, the planner and the release. The whole licence name must be CC BY with its version (a country code may
    follow), CC0 or public domain, the last two without another licence's address (/licenses/...); a CC BY clip also
    needs that licence's own address and its maker's name."""
    from .credits import _names_someone, named_author
    record = record if isinstance(record, dict) else {}
    licence, address = (" ".join(str(record.get(k) or "").split()) for k in ("license", "license_url"))
    if _FREE.fullmatch(licence) and "/licenses/" not in address.casefold():
        return ""
    said = _CC_BY.fullmatch(licence)
    alike = any(re.search(r"by[\W_]*sa\b|share[\W_]*alike", x, re.IGNORECASE) for x in (licence, address))
    if not said or alike:
        why = f": {SHARE_ALIKE_WHY}" if alike else ""
        named = f" ({address})" if address and (said or _FREE.fullmatch(licence)) else ""
        return (f"its licence is {licence or 'not recorded'}{named}{why}. "
                "A CC BY 4.0, CC0 or public-domain clip can be used")
    linked = _BY_ADDRESS.fullmatch(address)
    if not linked or linked.group(1) != said.group(1)[:3]:
        return f"its licence address is not the {licence} one ({address or 'none recorded'})"
    maker = " ".join(str(record.get("artist") or "").split())
    if maker.casefold() in NOT_A_MAKER or not (named_author(record) or _names_someone(record)):
        return f"its record names no maker, and {licence} asks for the name"
    return ""


def segment_problem(record: dict[str, Any], info: dict[str, Any]) -> str:
    """Why a file is not the segment and window its record states ("" when it is): the uncut original in its place
    would show the source's logos and title."""
    try:
        seconds, window = float(record["segment"]["seconds"]), record["window"]
        same = abs(info["duration"] - seconds) <= 0.2 and (info["width"], info["height"]) == (window["w"], window["h"])
    except (KeyError, TypeError, ValueError):
        return "its record states no whole segment and window"
    return "" if same else "the file is not the segment and window its record states"


def placement_problem(record: dict[str, Any], line: str, seconds: float) -> str:
    """Why a clip may not stand under `line` for `seconds` ("" when it may): its rights (clip_licence_problem), it would
    freeze on its last frame, or it is a context clip ("match": "context") and the line names neither
    its place nor its time ("line_names"). A
    hand-picked clip whose record does not say it shows the subject ("strong") counts as context."""
    from .credits import normalize
    refused = clip_licence_problem(record)
    if refused:
        return refused
    held = float(record.get("seconds") or SEGMENT_SECONDS)
    if seconds > held + 1 / 30 + 1e-6:
        return f"it runs {held:g} s, shorter than its line ({seconds:.2f} s)"
    context = record.get("match") == "context" or (record.get("segment") and record.get("match") != "strong")
    names = [normalize(str(n)) for n in record.get("line_names") or [] if str(n).strip()]
    if context and not any(re.search(rf"\b{re.escape(n)}\b", normalize(line)) for n in names):
        return "a context clip stands only under a line that names its place or time"
    return ""


def clip_record(path: Any) -> dict[str, Any]:
    """The record beside a prepared clip (footage_NN.json), {} when there is none to read."""
    try:
        data = json.loads(Path(path).with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def render_facts(scenes: list[Any]) -> list[dict[str, Any]]:
    """What a render depends on of its film clips' records, beside their bytes: whether each is real (its word on
    screen), its licence and its maker. A changed record is then a new render, never an earlier master taken again."""
    return [{"clip": Path(p).name, "shows": shows(record),
             **{k: record.get(k) for k in ("license", "license_url", "artist")}}
            for p in scenes if Path(p).stem.startswith("footage_") for record in [clip_record(p)]]


def get_curated_footage(topic_id: str, work_dir: Path) -> Tuple[List[Path], List[Dict[str, Any]]]:
    """Ingests human-curated video clips dropped into assets/<topic_id>/footage/."""
    if not topic_id:
        return [], []
    curated_dir = config.ASSETS_DIR / topic_id / "footage"
    if not curated_dir.exists():
        return [], []
    video_files = sorted(p for p in curated_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_SUFFIXES)
    if not video_files:
        return [], []

    work_dir.mkdir(parents=True, exist_ok=True)
    clips, credits = [], []
    left: list[dict[str, str]] = []   # each clip left out, and why, for the review card (left_out_note)
    from .image_rights import effective_basis, rights_held
    for idx, p in enumerate(video_files):
        meta_file = p.with_suffix(".json")
        if meta_file.exists():
            try:
                cand = json.loads(meta_file.read_text(encoding="utf-8"))
            except Exception:
                cand = {}
        else:
            cand = {}
        if not isinstance(cand, dict):
            log.warning("Curated footage %s skipped: its rights record is malformed.", p.name)
            continue
        # A record that names its clip's bytes vouches only for them (an uploaded clip's, an approved archive
        # film's): other bytes at that path carry no rights and are not used (TG-G3 review).
        from .credits import sha256_file
        if cand.get("sha256") and sha256_file(p) != recorded_digest(cand):
            log.warning("Curated footage %s skipped: its rights record is for different bytes.", p.name)
            continue
        # QF-57: a public-domain film with no worldwide basis may not be released, so it is not used either (no
        # render that the release gate would then block). The basis is read from the asset record (its stored basis,
        # or the operator's recorded approval) before the run-time note below replaces that record's check_note.
        if rights_held(cand):
            log.warning("Curated footage %s skipped: public domain without a worldwide basis.", p.name)
            continue
        cand["artist"] = cand.get("artist") or cand.get("uploader") or cand.get("channel") or ""
        why = clip_licence_problem(cand)
        if why:
            log.warning("Curated footage %s skipped: %s", p.name, why)
            left.append({"title": str(cand.get("title") or p.stem), "why": why})
            continue
        derived = effective_basis(cand)
        if derived:
            cand["worldwide_basis"] = derived
        n = len(clips) + 1
        final_clip = work_dir / f"footage_{n:02d}.mp4"
        try:
            info = probe(p)
            if cand.get("segment"):
                wrong = segment_problem(cand, info)
                if wrong:
                    raise ValueError(wrong)
                info["segment"] = cand["segment"]
            make_segment(p, info, final_clip)
        except Exception as e:
            log.warning("Failed to prepare curated footage %s: %s", p.name, e)
            left.append({"title": str(cand.get("title") or p.stem), "why": f"it could not be prepared ({e})"})
            continue
        # QF-88: the segment is checked as it is taken in (black, freeze, WCAG 2.3.1 flashing); a clip that fails
        # is not used. One that cannot be measured here is used and logged: the release gate decodes the master it
        # goes into, and that check fails closed.
        from .picture_qa import ingest_problems
        picture_check = "passed"
        try:
            problems = ingest_problems(final_clip)
        except Exception as e:  # noqa: BLE001 - recorded; the master's own picture check is the authority
            log.warning("Curated footage %s not picture-checked at ingest (%s); the release gate checks the master.",
                        p.name, e)
            problems, picture_check = [], f"not measured ({str(e)[:160]})"
        if problems:
            log.warning("Curated footage %s not used: %s", p.name, "; ".join(problems))
            left.append({"title": str(cand.get("title") or p.stem), "why": "; ".join(problems)})
            final_clip.unlink(missing_ok=True)
            final_clip.with_suffix(".jpg").unlink(missing_ok=True)
            continue

        cand.setdefault("provider", "curated")
        cand.setdefault("title", p.stem.replace("_", " ").title())
        cand.setdefault("source_url", cand.get("source_url") or f"assets/{topic_id}/footage/{p.name}")
        cand.setdefault("attribution_required", cand.get("attribution_required", True))
        # Lander ruling (follow-up of freeze c6 opfb, 2026-11-28): "of the actual site" is the clip's own record's
        # field, set by the operator; a record without it is archival footage related to the topic (generic). Every
        # curated clip was forced to place_specific=True, so the planner was told a 1950 Pompeii film was footage of
        # the Pantheon. The asset records themselves are never edited here.
        cand["place_specific"] = cand.get("place_specific") is True
        cand.update(
            file=str(final_clip),
            check_note="Human curated and approved footage",
            shows=shows(cand),
            framing="window" if windowed(info) else "full",
            seconds=round(min(info.get("duration") or SEGMENT_SECONDS,
                              float((cand.get("segment") or {}).get("seconds") or SEGMENT_SECONDS)), 3),
            # what was changed, for the licence's notice: a clip shown whole was not cropped
            changes=CLIP_CHANGES if cand.get("segment") or not windowed(info) else WHOLE_CHANGES,
            picture_check=picture_check,   # QF-88: read by the release gate's ingest note
            downloaded_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        cand.pop("text", None)
        final_clip.with_suffix(".json").write_text(json.dumps(cand, indent=1, ensure_ascii=False), encoding="utf-8")
        clips.append(final_clip)
        credits.append(cand)

    (work_dir / LEFT_OUT).write_text(json.dumps(left, indent=1, ensure_ascii=False), encoding="utf-8")
    if credits:
        (work_dir / "credits.json").write_text(json.dumps(credits, indent=1, ensure_ascii=False), encoding="utf-8")
        log.info("Curated Footage: %d clip(s) loaded from assets/%s/footage/.", len(clips), topic_id)
    return clips, credits


def approved_seconds(topic_id: str) -> list[float]:
    """The seconds each approved clip of the topic can give a video, for a documentary's length plan (doc-adaptive):
    the one segment get_curated_footage takes from each source (its record's length, else SEGMENT_SECONDS). Only clips it
    would take are counted:
    files in assets/<topic>/footage/ (never pending/: not approved), whose rights record is for their bytes and gives a
    public-domain film its worldwide basis, readable and at least a segment long. Its ingest picture check (black,
    freeze, flashing) runs on the cut segment, so a clip it later refuses is counted here. Footage off: none."""
    return [seconds for _, seconds in approved_clips(topic_id)]


def approved_clips(topic_id: str) -> list[tuple[dict[str, Any], float]]:
    """Record and usable seconds of each local candidate, before cutting and checking the rendered segment."""
    if not config.FOOTAGE_ENABLED or not topic_id:
        return []
    folder = config.ASSETS_DIR / topic_id / "footage"
    if not folder.is_dir():
        return []
    from .credits import sha256_file
    from .image_rights import rights_held
    out = []
    for p in sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_SUFFIXES):
        rights = p.with_suffix(".json")
        try:
            record = json.loads(rights.read_text(encoding="utf-8")) if rights.exists() else {}
        except (OSError, ValueError):
            record = {}
        record = record if isinstance(record, dict) else {}
        try:
            if ((record.get("sha256") and sha256_file(p) != recorded_digest(record)) or rights_held(record)
                    or clip_licence_problem({**record, "artist": record.get("artist") or record.get("uploader")
                                             or record.get("channel")})):
                continue
            info = probe(p)
            duration = info["duration"]
            if not (duration > 0 and info["width"] > 0 and info["height"] > 0):
                continue
            if record.get("segment"):
                if segment_problem(record, info):
                    continue
                seconds = round(min(duration, float(record["segment"]["seconds"])), 3)
                if seconds > 0:
                    out.append((record, seconds))
            elif duration >= SEGMENT_SECONDS:
                out.append((record, SEGMENT_SECONDS))
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
            log.info("Footage %s not counted: %s", p.name, e)
            continue
    return out


def source(beats: List[Dict[str, Any]], topic: Dict[str, Any], work_dir: Path, plan=None) -> Tuple[List[Path], List[Dict[str, Any]]]:
    """Returns (clip paths, their credit records) for the topic's operator-supplied footage.
    Never raises: footage is optional. `beats` and `plan` are accepted for the caller's interface."""
    if not config.FOOTAGE_ENABLED:
        return [], []
    return get_curated_footage(topic.get("id", ""), work_dir)


FOOTAGE_GENERIC = "archival footage related to the topic"   # a clip whose record does not say it shows the site
FOOTAGE_SITE = "footage of the actual site"
FOOTAGE_RECONSTRUCTION = "a reconstruction, labelled RECONSTRUCTION on screen"


def footage_kind(record: Dict[str, Any]) -> str:
    """What a curated clip is, in words: footage only when its own record says it shows the real thing (shows), and
    FOOTAGE_SITE only when it also says place_specific true."""
    if shows(record or {}) != REAL:
        return FOOTAGE_RECONSTRUCTION
    return FOOTAGE_SITE if (record or {}).get("place_specific") is True else FOOTAGE_GENERIC


def names_clip(sentence: str, clip_id: str, title: str, image: int | None) -> bool:
    """Whether a planner's sentence names THIS clip: its id, its title, or the exact image number the planner saw it
    by ("Image 4", never "Image 40"); a generic word (video, clip, film, footage) names no clip (review follow-up)."""
    low = " ".join(str(sentence).split()).lower()
    if any(x and x.lower() in low for x in (str(clip_id or ""), str(title or ""))):
        return True
    return image is not None and re.search(rf"\bimage\s+{int(image)}\b", low) is not None


_BREAK = re.compile(sentence_ends.after_stop(".;!?") + r"\s+")


def _sentences(text: str) -> List[str]:
    return [x.strip() for x in sentence_ends.split(" ".join(str(text or "").split()), _BREAK) if x.strip()]


def unused_records(credits: List[Dict[str, Any]], scenes: List[Path], beats: List[Dict[str, Any]],
                   trace: Optional[Dict[str, Any]], attempt: int = 1) -> List[Dict[str, Any]]:
    """Freeze c6 opfb (F3): every curated clip the run loaded and did not place, and why, from what the run already
    has (never a new model call): what was offered (id, title, durations, place_specific), the planner's own words
    about it when a sentence of its notes names the clip (names_clip: its id, its title or its exact image number),
    else the
    mechanical reason this code can tell: the planner did not run, it placed the clip and a later rule replaced it
    (scene_planner.last_footage_trace), it placed it and a later stage replaced it, or it returned no placement,
    with whether any beat's line shares a word with the clip's own record and how the clip's length compares with
    the beats."""
    from . import graphic_match
    on_screen = {str(Path(p)) for p in scenes}
    trace = trace or {}
    out: List[Dict[str, Any]] = []
    for c in credits:
        f = str(Path(str(c.get("file") or "")))
        if not f or f in on_screen:
            continue
        try:
            seg = probe(Path(f))
        except (OSError, ValueError, subprocess.SubprocessError):
            seg = {}
        rec: Dict[str, Any] = {"id": c.get("id") or Path(f).stem, "title": c.get("title") or Path(f).stem,
                               "file": Path(f).name, "source_duration_s": c.get("duration"),
                               "clip_s": round(float(seg.get("duration") or 0.0), 2) or None,
                               "place_specific": bool(c.get("place_specific")), "attempt": attempt}
        offered = f in (trace.get("offered") or [])
        rec["offered"] = offered
        n = (trace.get("image") or {}).get(f)
        rec["kind"] = footage_kind(c)
        said = [x for x in _sentences(trace.get("notes") or "")
                if names_clip(x, str(rec["id"]), str(rec["title"]), n)]
        if said:
            rec["planner_said"] = said[:3]
        picked = (trace.get("picked") or {}).get(f) or []
        replaced = [r for r in trace.get("replaced") or [] if r.get("file") == f]
        words = graphic_match.tokens(" ".join(str(c.get(k) or "") for k in ("title", "description", "keywords")))
        words -= graphic_match.tokens("the a an of and in on to for with from by at its this that is are was")
        shared = {k + 1: sorted(words & graphic_match.tokens(b.get("text", ""))) for k, b in enumerate(beats)}
        shared = {k: v for k, v in shared.items() if v}
        rec["beats_sharing_words"] = shared
        longest = max((float(b["end"]) - float(b["start"]) for b in beats), default=0.0)
        if not offered:
            why = "it was not among the pictures this plan was made from"
        elif not trace.get("planned"):
            why = f"the picture planner did not run ({trace.get('notes')}): a plan without it takes photos only"
        elif replaced:
            why = ("the planner placed it on beat " + ", ".join(str(r["beat"]) for r in replaced) + "; a later rule "
                   "replaced it there: " + "; ".join(sorted({r["step"] for r in replaced})))
        elif picked:
            why = ("the planner placed it on beat " + ", ".join(map(str, picked)) + "; a later stage (the picture "
                   "check before the render, a held shot or a re-plan) replaced it")
        else:
            why = "the planner returned no placement for it"
            if not shared:
                why += "; no beat's line shares a word with its own record (title, description)"
            else:
                why += "; beats sharing words with its record: " + ", ".join(
                    f"{k} ({', '.join(v[:4])})" for k, v in list(shared.items())[:4])
            if rec["clip_s"] and longest and rec["clip_s"] < longest:
                why += f"; the clip runs {rec['clip_s']} s, shorter than the longest beat ({round(longest, 2)} s)"
        rec["reason"] = ("the planner's notes: " + " ".join(said[:2]) + " | " + why) if said else why
        out.append(rec)
    return out


def unused_note(records: List[Dict[str, Any]]) -> str:
    """The review card's line (footage_note) for curated clips not placed: each clip and why."""
    if not records:
        return ""
    return "🎥 Curated clip(s) not used: " + "; ".join(
        f"{r['title']} ({r['id']}{', ' + str(r['clip_s']) + ' s' if r.get('clip_s') else ''}): {r['reason']}"
        for r in records)


def credit_line(used: List[Dict[str, Any]]) -> str:
    """A caption line naming each used clip's creator and source, as the licences/API terms ask: one for real film, one
    for the clips not recorded as real, which are never called footage."""
    real = [c for c in used if shows(c) == REAL]
    lines = [_credit_line(real, CREDIT_PREFIX), _credit_line([c for c in used if c not in real], CLIP_PREFIX)]
    return "\n".join(line for line in lines if line)


def _credit_line(used: list[dict[str, Any]], prefix: str) -> str:
    from .credits import author_name
    parts, seen = [], set()
    for c in used:
        # The author's name, not a free-text artist field printed whole (a 778-character notice, 2026-10-29)
        c = dict(c, artist=author_name(c)) if c.get("artist") else c
        if c["provider"] == "commons":
            text = f"{c['artist']} ({c['license']}) via Wikimedia Commons"
        elif c["provider"] == "nasa":
            text = "NASA"
        elif c["provider"] == "youtube":
            text = f"{c['artist']} via YouTube (CC-BY)"
        elif c["provider"] == "archive.org":
            text = f"{c['artist']} ({c['license']}) via the Internet Archive"
        elif c["provider"] == "europeana":
            text = f"{c['artist']} ({c['license']}) via Europeana"
        elif c["provider"] == "curated":
            text = f"{c['artist']} ({c.get('license', 'Documentary Footage')})"
        else:
            text = f"{c['artist']} / {c['provider'].capitalize()}"
        if text not in seen:
            seen.add(text)
            parts.append(text)
    return f"{prefix} " + "; ".join(parts) if parts else ""


def with_credits(caption: str, used: List[Dict[str, Any]]) -> str:
    """Replaces any earlier footage line (idempotent on resume) with one for the clips used."""
    kept = [ln for ln in caption.split("\n") if not ln.startswith((CREDIT_PREFIX, CLIP_PREFIX))]
    body = "\n".join(kept).rstrip()
    line = credit_line(used)
    return f"{body}\n{line}" if line else body
