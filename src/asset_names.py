"""Assets named as the operator knows them, never by file or path (r5, 2026-12-19).

Checks said "a detail of one of the topic's photos is shown instead (26_commons.png)": 26_commons is a file, and the
operator knows the photo by its number on the /photos sheet ("photo 3, <title>": photo_orientation.sheet_name; a
file's number is not its sheet number, and naming it sent the operator to the wrong photo, 2026-10-27). The run's
records keep their files (they trace what was used); every operator surface names them here, when it is drawn:
- a photo of the topic's set (NN_commons.jpg, and a copy of it: its detail crop NN_commons.png, a cached
  NN_commons_<digest>.jpg) is its sheet name, or "one of the topic's photos" where the topic is not known;
- a file the run made is its plain name (carousel slide 3, the Reel cover, the map graphic); a
  parenthesis that only gave the file beside its own name ("Carousel slide 1 (carousel_slide_01.jpg)") is dropped;
- an absolute path never shows (it carries the host's folders and user name): only what it names."""
from __future__ import annotations

import functools
import inspect
import re
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any
from collections.abc import Callable, Iterator

IMAGE = r"(?:jpe?g|png|webp|tiff?)"
# A photo of the topic's set and the copies made from it (scripts/fetch_commons_images.py names them NN_commons)
# (a cached copy carries one digest or more: 02_commons_7f635014d80374ae_9688ec3252a7e114.jpg, production sample)
PHOTO_FILE = re.compile(rf"(?<![\w.-])(\d{{1,3}})_commons(?:_[0-9a-f]{{6,}})*\.{IMAGE}\b", re.I)
# A host's absolute path: a drive (C:\..., C:/...), a UNC share or a POSIX home/temp folder. Cut at whitespace,
# quotes and brackets (a path with spaces leaves its last words, which name no folder).
ABSOLUTE_PATH = re.compile(r"(?:(?<![\w/])[A-Za-z]:[\\/]|(?<![\w:/\\])\\\\[\w.$-]+\\|(?<![\w:/.])"
                           r"/(?:home|Users|tmp|var|opt|root|mnt|srv|private|data)/)[^\s\"'<>()\[\]]*")
# The files a run makes, by their plain names (the card's own words for them)
_RUN_FILES: list[tuple[re.Pattern[str], Callable[[re.Match[str]], str]]] = [
    (re.compile(rf"carousel_slide_0*(\d+)\.{IMAGE}", re.I), lambda m: f"carousel slide {m[1]}"),
    # a Story picture of an earlier release (until 2026-12-24), in a finding kept with its episode
    (re.compile(rf"story_0*(\d+)(?:_[a-z]+)*\.{IMAGE}", re.I), lambda m: f"Story frame {m[1]}"),
    (re.compile(rf"thumbnail_cover\.{IMAGE}", re.I), lambda m: "the Reel cover"),
    (re.compile(rf"thumbnail_variant_([a-z])(?:_[a-z]+)*\.{IMAGE}", re.I), lambda m: f"cover variant {m[1].upper()}"),
    (re.compile(rf"thumbnail_profile_grid\.{IMAGE}", re.I), lambda m: "the profile-grid cover"),
    (re.compile(rf"graphic_([a-z]+)(?:_[a-z0-9]+)*\.(?:mp4|mov|{IMAGE})", re.I),
     lambda m: f"the {m[1].lower()} graphic"),
    # A beat's picture as beat_images fetches it (beatNN_N; gapNN_N and lineNN_N, its searches again), and its cached
    # copies (one digest or more, r5 review F4: "shown instead (beat05_2_d375732b7b74337a.jpg)" on a real Pictures note)
    (re.compile(rf"(?:beat|gap|line)0*(\d+)_\d+(?:_[0-9a-f]{{6,}})*\.{IMAGE}", re.I),
     lambda m: f"beat {m[1]}'s picture"),
    # A beat's moving shot (parallax.render_scenes' scene_NN.mp4, one per beat): by its beat, as the checks name it,
    # never "photo N" (a scene's number is not its photo's /photos number; real Photo rights finding, r5 review F4)
    (re.compile(r"scene_0*(\d+)\.mp4", re.I), lambda m: f"beat {m[1]}'s moving shot"),
    # An AI motion clip (src/motion.py's motion/motion_NN.mp4): its own number, which is not its beat's (rc87 F2)
    (re.compile(r"motion_0*(\d+)\.mp4", re.I), lambda m: f"AI motion clip {m[1]}"),
    (re.compile(r"[a-z0-9_]+_master\.mp4", re.I), lambda m: "the video"),
]
_SEP = r"(?:[\w.-]+[\\/])*"   # a relative folder before the file (carousel/carousel_slide_03.jpg)
UNKNOWN_PHOTO = "one of the topic's photos"
# The topic whose surface is being drawn (a review card, the review panel, a run's notice): its photos are named by
# their sheet numbers wherever the words come from (a release check's finding is written without its topic)
_TOPIC: ContextVar[Path | None] = ContextVar("asset_names_topic", default=None)


def topic_dir_of(topic_id: Any, assets_dir: Path | None = None) -> Path | None:
    """The topic's photo set folder, when the id names one (never a path out of the assets folder)."""
    tid = str(topic_id or "").strip()
    if not tid or tid in (".", "..") or any(c in tid for c in "/\\:"):
        return None
    if assets_dir is None:
        from . import config
        assets_dir = Path(config.ASSETS_DIR)
    folder = Path(assets_dir) / tid
    return folder if folder.is_dir() else None


@contextmanager
def naming_for(topic_dir: Path | None) -> Iterator[None]:
    """Within it, operator_text names the photos of `topic_dir`'s set by their sheet numbers."""
    token = _TOPIC.set(Path(topic_dir) if topic_dir is not None else None)
    try:
        yield
    finally:
        _TOPIC.reset(token)


def names_topic_of(argument: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """A surface drawn from a run's payload (its `argument`, with its "topic_id") names that topic's photos."""
    def wrap(draw: Callable[..., Any]) -> Callable[..., Any]:
        signature = inspect.signature(draw)

        @functools.wraps(draw)
        def drawn(*args: Any, **kwargs: Any) -> Any:
            payload = signature.bind_partial(*args, **kwargs).arguments.get(argument)
            topic = payload.get("topic_id") if isinstance(payload, dict) else None
            with naming_for(topic_dir_of(topic) or _TOPIC.get()):
                return draw(*args, **kwargs)
        return drawn
    return wrap


def photo_namer(topic_dir: Path | None) -> Callable[[str], str]:
    """file name -> how /photos names the photo ("photo 3, <title>"). A copy (NN_commons.png, a digest-named cache)
    is named as the photo it was made from; a photo no longer in the set, or no set, is "one of the topic's photos"."""
    items: dict[str, dict[str, Any]] = {}
    if topic_dir is not None:
        from .photo_orientation import _items
        for item in _items(Path(topic_dir)):
            items.setdefault(Path(str(item["file"])).stem.lower(), item)
    cache: dict[str, str] = {}

    def name(file_name: str) -> str:
        found = PHOTO_FILE.search(file_name)
        stem = f"{int(found[1]):02d}_commons" if found else Path(file_name).stem.lower()
        if stem not in cache:
            item = items.get(stem) or items.get(stem.lstrip("0"))
            if item is None or topic_dir is None:
                cache[stem] = UNKNOWN_PHOTO
            else:
                from .photo_orientation import sheet_name
                said = sheet_name(Path(topic_dir), item)
                cache[stem] = UNKNOWN_PHOTO if said == "a photo" else said
        return cache[stem]
    return name


def _run_file_name(file_name: str) -> str | None:
    for pattern, said in _RUN_FILES:
        found = pattern.fullmatch(file_name)
        if found:
            return said(found)
    return None


def _path_tail(m: re.Match[str]) -> str:
    """An absolute path as the file (or folder) it ends with, and any punctuation after it."""
    core = m[0].rstrip("\\/.,;:")
    return re.split(r"[\\/]", core)[-1] + m[0][len(core):]


GIVEN_BACK = "You sent:"   # before a command given back as it was typed (TelegramApprovalBot._given_back)
TYPED_BACK = re.compile(rf"({GIVEN_BACK}(?:\s*<code>[^<]*</code>)+)")   # ... to be copied, so to the letter


def operator_text(text: Any, topic_dir: Path | None = None) -> str:
    """`text` with every asset named as the operator knows it (the module's rules); HTML in it is untouched.
    `topic_dir`: whose set the photos are of; by default the surface's (naming_for), else none is known."""
    said = str(text or "")
    if not said:
        return said
    if GIVEN_BACK in said and len(parts := TYPED_BACK.split(said)) > 1:
        return "".join(p if n % 2 else operator_text(p, topic_dir) for n, p in enumerate(parts))
    topic_dir = topic_dir if topic_dir is not None else _TOPIC.get()
    # A path: only the file (or folder) it ends with; the rules below then name the file
    said = ABSOLUTE_PATH.sub(_path_tail, said)
    # The release record keeps the exact redraw filename. Its actual screen time comes from the master.
    said = re.sub(rf"\b(graphic_[a-z][\w-]*)\.(?:beat\d+|x\d+(?:\.\d+)?)(?=\.(?:mp4|{IMAGE})\b)", r"\1", said)
    namer = photo_namer(topic_dir) if PHOTO_FILE.search(said) else None

    # "Carousel slide 1 (carousel_slide_01.jpg)": the words before it already name the file, so it goes. A graphic's
    # name says which one ("(graphic_scale.mp4)" after "the graphic" is "(the scale graphic)"), so it stays.
    def drop_repeat(m: re.Match[str]) -> str:
        plain = _run_file_name(Path(m[1].replace("\\", "/")).name)
        if not plain or plain.endswith("graphic"):
            return m[0]
        before = said[max(0, m.start() - 40):m.start()].lower()
        named = [w for w in re.findall(r"[a-z-]{4,}", plain.lower()) if w != "the"]
        return "" if any(w in before for w in named) else m[0]
    said = re.sub(rf"\s*\(({_SEP}[\w-]+\.(?:mp4|mov|{IMAGE}))\)", drop_repeat, said)
    # "the graphic graphic_map.mp4 is on screen": the map graphic, said once
    said = re.sub(rf"\b(?:[Tt]he |[Aa] )?graphic ({_SEP}graphic_[a-z]+[\w-]*\.(?:mp4|mov|{IMAGE}))\b",
                  lambda m: _run_file_name(Path(m[1].replace("\\", "/")).name) or m[0], said)

    def run_file(m: re.Match[str]) -> str:
        name = Path(m[0].replace("\\", "/")).name
        plain = _run_file_name(name)
        return plain if plain else name if PHOTO_FILE.fullmatch(name) else m[0]
    said = re.sub(rf"(?<![\w.:/-]){_SEP}[\w-]+\.(?:mp4|mov|{IMAGE})\b", run_file, said)
    if namer is not None:
        # A photo the set no longer has, in brackets after words that already say "a photo": the brackets go
        said = re.sub(rf"(\s*)\(({PHOTO_FILE.pattern})\)",
                      lambda m: "" if namer(m[2]) == UNKNOWN_PHOTO else f"{m[1]}({namer(m[2])})", said, flags=re.I)
        said = PHOTO_FILE.sub(lambda m: namer(m[0]), said)
    return said


def leaks(text: Any) -> list[str]:
    """What in `text` names an asset by its file or a host path (the tests' and reviewers' scan)."""
    said = str(text or "")
    return [m[0] for m in PHOTO_FILE.finditer(said)] + [m[0] for m in ABSOLUTE_PATH.finditer(said)]
