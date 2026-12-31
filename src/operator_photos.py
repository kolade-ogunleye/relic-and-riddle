"""Carry an explicit photo request through edits to the shot list and the final on-screen check."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import lineage, photo_directions, picture_sentence
from .checkpoints import fingerprint
from .credits import sha256_file
from .picture_coverage import OPERATOR as TIER
from .visual_engine import MissingAssetsError

Row = dict[str, Any]
UNCERTAIN = ("I could not place your photo on one clear shot. Check the complete sentence "
             "and its timing, then try again.")
MOVED = "The shot no longer shows the photo you selected. Check Pictures before trying again."
PREP = ("upscale", "colour_balance", "reviewed_full_image_enlargement")


def requests(topic_id: str, narration: str, feedback: Row) -> dict[str, Path]:
    from .prevoice_lines import sentences

    try:
        return photo_directions.selected(topic_id, sentences(narration), feedback or {})
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise MissingAssetsError(photo_directions.STALE) from exc


def _descends(path: Path, original: Path, operations: tuple[str, ...]) -> bool:
    """A named source, with one checked parent per allowed operation. A lookalike filename is insufficient."""
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file() or not original.is_file():
        return False
    try:
        current = path.resolve()
        target = original.resolve()
        if current == target:
            return True
        lineage.source_chain(current)
        seen = set()
        cropped = False
        while current != target:
            if current in seen:
                return False
            seen.add(current)
            data = json.loads(lineage.sidecar(current).read_text(encoding="utf-8"))
            if len(data["sources"]) != 1:
                return False
            parent = Path(data["sources"][0]["path"]).resolve()
            if data["operation"] not in operations:
                from .beat_images import verified_caption_band
                if operations != PREP or cropped or not verified_caption_band(parent, current, data):
                    return False
                cropped = True
            current = parent
        return True
    except (OSError, ValueError, KeyError, IndexError, TypeError, RecursionError):
        return False


@dataclass(frozen=True)
class Choice:
    line: str
    original: Path
    source_hash: str
    photo: Path
    photo_hash: str


def prepare(orders: dict[str, Path], media: list[Path]) -> list[Choice]:
    """Allow the screened original, including a checked copy with a caption removed at one edge."""
    from .picture_checks import still_kind

    result = []
    for line, source in orders.items():
        matches = {Path(p) for p in media if still_kind(Path(p)) == "photo"
                   and _descends(Path(p), source, PREP)}
        if len(matches) != 1:
            raise MissingAssetsError(photo_directions.STALE)
        photo = matches.pop()
        result.append(Choice(line, source, sha256_file(source), photo, sha256_file(photo)))
    return result


def _requests(choices: list[Choice], folder: Path, beats: list[Row]
              ) -> tuple[dict[int, Choice], list[tuple[int, ...]]]:
    rows, _ = picture_sentence.read_plan(folder)
    lines = [" ".join(row["sentence"].split()) for row in rows]
    voice = picture_sentence._voice_words(folder) or []
    spans = picture_sentence.word_owners(lines, voice, beats, for_picture=True)
    if not voice or not spans or not all(spans):
        raise MissingAssetsError(UNCERTAIN)
    targets: dict[int, Choice] = {}
    for choice in choices:
        if lines.count(choice.line) != 1 or lines.index(choice.line) in targets:
            raise MissingAssetsError(photo_directions.STALE)
        targets[lines.index(choice.line)] = choice
    return targets, spans


def place(choices: list[Choice], folder: Path, beats: list[Row]) -> dict[int, Choice]:
    """Keep requests in spoken order with the most requested words and fewest unrelated words.

    A sentence may span multiple shots. Keep the best assignment ending at each shot, preferring
    earlier shots on equal coverage. Never place a picture outside its verified words.
    """
    if not choices:
        return {}
    targets, spans = _requests(choices, folder, beats)
    # (words from requested lines, negative other words, negative shot indices) in priority order.
    paths: dict[int, tuple[int, int, tuple[int, ...]]] = {-1: (0, 0, ())}
    for target in sorted(targets):
        next_paths = {}
        for k, part in enumerate(spans):
            count = part.count(target)
            previous = [score for last, score in paths.items() if last < k]
            if count and previous:
                own, other, assigned = max(previous)
                next_paths[k] = (own + count, other + count - len(part), (*assigned, -k))
        if not next_paths:
            raise MissingAssetsError(UNCERTAIN)
        paths = next_paths
    return {-k: targets[i] for i, k in zip(sorted(targets), max(paths.values())[2], strict=True)}


def locked(choices: dict[int, Choice]) -> dict[int, Path]:
    return {k: c.photo for k, c in choices.items()}


def _window(beat: Row, photo: Path) -> str:
    return fingerprint([beat.get("word_span"), beat.get("text"), photo.name])


def initial(report: Row, shots: list[Path], pins: dict[int, Path], pool: list[Path],
            beats: list[Row] | None = None) -> None:
    """Keep this separate from machine matches. No match cache entry or crop evidence is invented."""
    from .picture_checks import still_kind

    for k, photo in pins.items():
        if not (0 <= k < len(shots) and photo in pool and photo.is_file() and still_kind(photo) == "photo"):
            raise MissingAssetsError(MOVED)
        shots[k] = photo
        report["tiers"].append({"beat": k + 1, "tier": TIER, "to": photo.name, "cascade": False})
    if beats is not None:
        report["operator_windows"] = [_window(beats[k], pins[k]) for k in sorted(pins)]


def indices(report: Row) -> set[int]:
    return {r["beat"] - 1 for r in report.get("tiers") or []
            if isinstance(r, dict) and r.get("tier") == TIER and type(r.get("beat")) is int}


def certify(choices: list[Choice], folder: Path, beats: list[Row], scenes: list[Path], report: Row
            ) -> dict[int, Choice]:
    """Check the actual selected windows. Edits elsewhere can change the ranking of other shots."""
    if not choices:
        return {}
    if len(beats) != len(scenes):
        raise MissingAssetsError(MOVED)
    if "operator_windows" in report:
        targets, spans = _requests(choices, folder, beats)
        placed = sorted(indices(report))
        if len(placed) != len(targets) or any(not 0 <= k < len(beats) for k in placed):
            raise MissingAssetsError(MOVED)
        pins = {}
        for target, k in zip(sorted(targets), placed, strict=True):
            if target not in spans[k]:
                raise MissingAssetsError(MOVED)
            pins[k] = targets[target]
        if report["operator_windows"] != [_window(beats[k], pins[k].photo) for k in placed]:
            raise MissingAssetsError(MOVED)
    else:
        pins = place(choices, folder, beats)
    receipts = []
    for k, c in pins.items():
        if (scenes[k] != c.photo or not c.source_hash or not c.photo_hash
                or sha256_file(c.original) != c.source_hash or sha256_file(c.photo) != c.photo_hash
                or not _descends(c.photo, c.original, PREP)):
            raise MissingAssetsError(MOVED)
        receipts.append({"beat": k + 1, "request": c.line, "source": c.source_hash, "image": c.photo_hash})
    report["operators"] = receipts
    report["tiers"] = [r for r in report.get("tiers") or [] if r.get("tier") != TIER and r["beat"] - 1 not in pins]
    for k, c in pins.items():
        report["tiers"].append({"beat": k + 1, "tier": TIER, "to": c.photo.name, "cascade": False})
    return pins


def annotate(row: Row, report: Row, path: Path, line: str, visual: str) -> None:
    """Bind the selection to the full spoken context and the prepared file for this cut."""
    ticket = next((r for r in report.get("operators") or [] if r.get("beat") == row["beat"]), None)
    if not ticket or ticket["image"] != sha256_file(path):
        return
    row.update(sentence=line, planned_visual=visual, image="photo", sha256=ticket["image"],
               operator=ticket, match=TIER, match_key=fingerprint([ticket, line, row["picture"], visual]))


def valid(row: Row, number: int) -> bool:
    ticket = row.get("operator")
    if not isinstance(ticket, dict) or row.get("tier") != TIER:
        return False
    line = row.get("sentence")
    return bool(number == row.get("beat") == ticket.get("beat") and row.get("image") == "photo"
                and row.get("match") == TIER and row.get("cascade") is False and not row.get("foreground")
                and isinstance(line, str) and line and isinstance(ticket.get("request"), str)
                and ticket["request"] and f" {ticket['request']} " in f" {line} "
                and ticket.get("image") == row.get("sha256")
                and all(isinstance(ticket.get(k), str) and len(ticket[k]) == 64 for k in ("image", "source"))
                and row.get("match_key") == fingerprint([ticket, line, row.get("picture"), row.get("planned_visual")]))


def check_media(pins: dict[int, Choice], output: list[Path]) -> None:
    for k, c in pins.items():
        if (k >= len(output) or not _descends(output[k], c.photo, ("parallax",))
                or sha256_file(c.photo) != c.photo_hash or sha256_file(c.original) != c.source_hash):
            raise MissingAssetsError(MOVED)


def note(report: Row) -> str:
    numbers = sorted(indices(report))
    if not numbers:
        return ""
    shots = ", ".join(str(k + 1) for k in numbers)
    return (f"Your photo choice on shot {shots} skipped the automatic sentence match. "
            "Check it in the video. The final video check still applies.")


def bind_review(master: Path, payload: Row) -> None:
    check = payload["video_check"]
    evidence = payload["beat_coverage"]
    if check.get("run") and (evidence.get("summary") or {}).get(TIER):
        check["operator_photos"] = fingerprint([sha256_file(master), evidence.get("picture_sentences"),
                                                check["issues"]])


def reviewed(record: Row, payload: Row, composition: Row) -> bool:
    count = sum(r.get("tier") == TIER for r in record["beats"])
    if not count:
        return True
    check = payload.get("video_check") or {}
    master = composition.get("master_sha256")
    return bool(isinstance(check, dict) and check.get("run") is True and isinstance(check.get("issues"), list)
                and isinstance(master, str) and len(master) == 64
                and check.get("operator_photos") == fingerprint([master, composition["picture_sentences"],
                                                                check["issues"]]))
