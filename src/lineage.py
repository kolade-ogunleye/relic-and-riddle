"""Source identity for transformed assets; transformations do not create usage rights."""

import json
import hashlib
import os
import tempfile
import threading
from pathlib import Path

from .credits import sha256_file

_ARCHIVE_LOCK = threading.Lock()


def archive_generator(generator, directory):
    """Keep the exact code bytes used by an artifact despite later repository edits."""
    blob = Path(generator).read_bytes()
    digest = hashlib.sha256(blob).hexdigest()
    directory = Path(directory) / "source_versions"
    directory.mkdir(parents=True, exist_ok=True)
    archived = directory / f"generator-{digest}.py"
    with _ARCHIVE_LOCK:
        if sha256_file(archived) != digest:
            handle, temporary = tempfile.mkstemp(dir=directory)
            try:
                with os.fdopen(handle, "wb") as stream:
                    stream.write(blob)
                os.replace(temporary, archived)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
    return archived


def sidecar(path):
    return Path(str(path) + ".lineage.json")


def record_derived(output, sources, operation, settings=None):
    output = Path(output).resolve()
    sources = [Path(p).resolve() for p in sources]
    if output in sources:
        raise ValueError("Derived outputs must preserve their source files")
    records = [{"path": str(p), "sha256": sha256_file(p)} for p in sources]
    digest = sha256_file(output)
    if not digest or not records or not all(r["sha256"] for r in records):
        raise ValueError("Cannot record lineage for missing files")
    sidecar(output).write_text(json.dumps({"path": str(output), "sha256": digest,
        "operation": operation, "settings": settings or {}, "sources": records}, indent=2), encoding="utf-8")


def record_graphic(output, generator, inputs, media_sources=(), source_credits=(), dependencies=()):
    """Declare original drawing while retaining any incorporated third-party media."""
    generator = archive_generator(generator, Path(output).parent)
    record_derived(output, [generator, *media_sources, *dependencies], "procedural_graphic", {
        "inputs": inputs, "media_sources": [str(Path(p).resolve()) for p in media_sources],
        "original_drawing": True,
        "source_credits": list(source_credits),
    })


def source_chain(path, seen=None):
    """Return checked lineage records; fail on stale records, missing sources, or cycles."""
    path = Path(path).resolve()
    seen = set() if seen is None else seen
    if path in seen:
        raise ValueError(f"Cyclic asset lineage: {path}")
    seen = seen | {path}
    record_path = sidecar(path)
    if not record_path.is_file():
        return []
    data = json.loads(record_path.read_text(encoding="utf-8"))
    if Path(data["path"]).resolve() != path or data["sha256"] != sha256_file(path):
        raise ValueError(f"Stale derived asset: {path}")
    records = [{"path": str(record_path), "sha256": sha256_file(record_path), "kind": "lineage"}]
    for source in data["sources"]:
        source_path = Path(source["path"])
        if not source.get("sha256") or sha256_file(source_path) != source["sha256"]:
            raise ValueError(f"Changed or missing source: {source_path}")
        records.append(source)
        records.extend(source_chain(source_path, seen))
    return records


def source_key(path, *settings):
    """A prepared-image cache folder's name: the source's own identity (its resolved path and its bytes' sha256) and
    the settings it was prepared with. A byte-identical photo at another path (a run's own re-fetch) gets its own
    copy, whose lineage names it, so its credit matches (rc87, dev run 83: keyed by the bytes alone, a run reused
    a copy recorded from another run's file, and the release gate held its photo for review)."""
    path = Path(path).resolve()
    return hashlib.sha256("|".join((str(path), sha256_file(path), *settings)).encode()).hexdigest()[:16]


def legacy_key(path, *settings):
    """The cache folder name used before rc87: the source's bytes alone and the settings. Read through by
    cached_copy's callers so a copy made before the change keeps its path: a run made before it re-renders with the
    prepared paths its paid motion clips, callout answers and stage caches were recorded against (rc87 review F1).
    Delete, with its callers' fallback, once `retention --caches` has aged out the folders made before rc87."""
    return hashlib.sha256("|".join((sha256_file(path), *settings)).encode()).hexdigest()[:16]


def cached_copy(source, *candidates):
    """The first of `candidates` (cached copies of `source`, newest key first) whose lineage names `source` itself
    (made_from), or None: a copy recorded from any other file, byte-identical or not, is never reused."""
    return next((Path(c) for c in candidates if Path(c).is_file() and made_from(c, source)), None)


def made_from(output, source):
    """Whether `output`'s checked lineage (source_chain) names `source` itself as its direct source: this path and
    its current bytes. A prepared copy is reused from a cache only then: one recorded from a byte-identical file
    elsewhere (another run's folder) would credit that file, not this run's, and its rights could not be matched
    (rc87, dev run 83)."""
    source = Path(source).resolve()
    try:
        if not source_chain(output):
            return False
        data = json.loads(sidecar(Path(output).resolve()).read_text(encoding="utf-8"))
        digest = sha256_file(source)
        return bool(digest) and any(Path(s["path"]).resolve() == source and s.get("sha256") == digest
                                    for s in data["sources"])
    except (ValueError, KeyError, TypeError, OSError):
        return False


def derivation_record(path):
    return Path(str(path) + ".derivation.json")


def record_derivation(output, original, operation, settings=None):
    """Declare that `output` stands in for `original` in a picture the plan chose: a graphic drawn again at a faster
    speed (graphics.retime_for_beats) is its own file, shown in the original's place. The provenance ledger reads it
    to record the file the master used as its own asset, linked to the original, whose rights and authorship carry
    over (credits.generate_provenance_ledger)."""
    output, original = Path(output).resolve(), Path(original).resolve()
    if output == original:
        raise ValueError("A derived picture must be its own file")
    digest, source = sha256_file(output), sha256_file(original)
    if not digest or not source:
        raise ValueError("Cannot record a derivation for missing files")
    text = json.dumps({"path": str(output), "sha256": digest, "operation": operation, "settings": settings or {},
                       "original": {"path": str(original), "sha256": source}}, indent=2)
    target = derivation_record(output)
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=target.name + ".", suffix=".tmp")
    try:   # whole or not at all: a torn record is never read (a temporary file, then os.replace)
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def derived_original(path):
    """The original `path` was derived from ({path, sha256, operation, settings}) by its derivation record, or None
    when it has none. Raises ValueError when the record does not bind these exact bytes, or the original changed."""
    path = Path(path).resolve()
    record_path = derivation_record(path)
    if not record_path.is_file():
        return None
    data = json.loads(record_path.read_text(encoding="utf-8"))
    if Path(data["path"]).resolve() != path or data["sha256"] != sha256_file(path):
        raise ValueError(f"Stale derivation record: {path}")
    original = data["original"]
    if not original.get("sha256") or sha256_file(Path(original["path"])) != original["sha256"]:
        raise ValueError(f"Changed or missing original of {path.name}: {original['path']}")
    return {"path": str(Path(original["path"]).resolve()), "sha256": original["sha256"],
            "operation": data.get("operation"), "settings": data.get("settings") or {},
            "record": {"path": str(record_path), "sha256": sha256_file(record_path), "kind": "derivation"}}
