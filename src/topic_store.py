"""Serialize topic-bank mutations and recover interrupted metadata commits.

QF-111: the runtime never writes the tracked data/topics/topic_bank.json or image_queries.json. A host's own topics
(added in Telegram: /add, an approved proposal) and their photo searches are kept in this host's copies
(src/host_state.py, data/host/); every reader takes the shipped bank with this host's additions after it
(read_bank, read_queries), so a release can still ship bank edits and new topics. A topic the release ships under
the same id as one this host added is the release's.
"""
from contextlib import contextmanager
from functools import wraps
import hashlib
import json
import logging
from pathlib import Path
import threading

from . import host_state
from .publication_lock import publication_lock

log = logging.getLogger(__name__)

UPDATES_FILE = "topic_updates.json"   # beside the bank: records a file sent to the bot changed (topic_updates.py)
STAMP = "record_stamp"                # which version of its record a changed topic has (fact_sheet.outdated)
LOADED = "loaded_key_facts"           # the effective facts themselves came from a file
# The fields its fact sheet is built from. location: it holds the World Heritage site whose record is quoted as
# evidence (unesco.match_topic), so a corrected place or site is researched again (rc104).
RESEARCHED = ("title", "hook", "key_facts", "sources", "traps", "location")

_LOCK = threading.RLock()
_LOCAL = threading.local()


@contextmanager
def transaction(bank, *, starting=False):
    with _LOCK:
        if getattr(_LOCAL, "active", False):
            yield
            return
        with publication_lock(bank, "topic-store"):
            _LOCAL.active = True
            try:
                pending = recover(bank, syncing=starting)
                yield pending
                if pending:
                    finish_change(bank)
            finally:
                _LOCAL.active = False


def _distinct(pairs):
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError("duplicate key")
    return result


def _shipped(path, check=None) -> object:
    """A reader may continue with a partial store. A writer must know what it will replace."""
    try:
        text = Path(path).read_text(encoding="utf-8")
        if not check:
            return json.loads(text)
        data = json.loads(text, object_pairs_hook=_distinct)
        if not isinstance(data, dict):
            raise ValueError("expected a mapping")
        if check == "bank":
            records = data.get("topics")
            if not isinstance(records, list):
                raise ValueError("expected a list of topics")
            ids = {t["id"] for t in records if isinstance(t, dict) and isinstance(t.get("id"), str)
                   and t["id"].strip() and isinstance(t.get("title"), str)}
            if len(ids) != len(records):
                raise ValueError("incomplete or duplicate topic")
        return data
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as exc:
        if check:
            raise OSError(f"Could not read all of {Path(path).name}.") from exc
        return None


def _own(path, check=None) -> object:
    copy = host_state.host_copy(path)
    return None if copy == Path(path) else _shipped(copy, check)


def _assessed(topic: dict, by: dict | None) -> dict:
    """A host's own topic with the release's assessment of it (the bank's "assessments"), for what nobody assessed on
    this host only: a region or a sensitivity set here stays."""
    from .topic_policy import UNASSESSED, UNCLASSIFIED
    if not isinstance(by, dict):
        return topic
    take = {}
    if topic.get("region_group") in (None, "", UNCLASSIFIED):
        take["region_group"] = by["region_group"]
    if topic.get("sensitivity") in (None, [UNASSESSED]):   # a reason set beside the mark is yours
        take["sensitivity"] = list(by["sensitivity"])
    take.update({key: by[key] for key in ("commons_categories", "free_photos") if key in by and key not in topic})
    return {**topic, **take}


class UpdatesUnreadable(ValueError):
    """The changed records cannot be read, so none is written over them."""


_TEXTS = ("title", "hook", "region_group", "sub_theme")
_LISTS = ("key_facts", "traps", "sensitivity", "sources", "hashtags")
_SAID: set[tuple[str, str]] = set()   # what was logged already: the bank is read many times an hour


def readable_entry(entry: object) -> bool:
    """Whether an entry has the shape this version writes; a later version's, or a damaged one, has not."""
    if not isinstance(entry, dict) or not all(isinstance(entry.get(k), dict) for k in ("old", "new")):
        return False
    return isinstance(entry.get("stamp"), str) and all(
        isinstance(v, str) if f in _TEXTS else isinstance(v, dict) if f == "location" else
        f in _LISTS and isinstance(v, list) and all(isinstance(x, dict if f == "sources" else str) for x in v)
        for f, v in entry["new"].items())


def _say_once(path: Path, what: str) -> None:
    if (str(path), what) not in _SAID:
        _SAID.add((str(path), what))
        log.error("%s: %s; the bank's own record is used.", path.name, what)


def stored_updates(bank, *, required: bool = False) -> dict:
    """What the file of changed records holds, readable to this version or not: what a change writes back.
    UpdatesUnreadable when the file as a whole cannot be read, so nothing is written over it."""
    try:
        path = host_state.host_copy(Path(bank).with_name(UPDATES_FILE))
        held = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_distinct)
    except FileNotFoundError:
        if required:
            raise
        return {}
    except (OSError, ValueError, RecursionError) as e:
        raise UpdatesUnreadable("the changed records on this computer cannot be read") from e
    if not isinstance(held, dict):
        raise UpdatesUnreadable("the changed records on this computer cannot be read")
    return held


def updates(bank) -> dict:
    """The topics' records changed on this host: {topic id: {"old", "new", "stamp"}}. The bot starts whatever the file
    holds: an entry this version cannot read is left out and logged, the others hold."""
    try:
        held = stored_updates(bank)
    except UpdatesUnreadable as e:
        _say_once(host_state.host_copy(Path(bank).with_name(UPDATES_FILE)), str(e))
        return {}
    return readable_updates(bank, held)


def readable_updates(bank, held: dict) -> dict:
    """Use the same snapshot for checking and applying edits. Keep unknown entries intact on disk."""
    path = host_state.host_copy(Path(bank).with_name(UPDATES_FILE))
    for topic_id in (skipped := [i for i, entry in held.items() if not readable_entry(entry)]):
        _say_once(path, f"the changed record of {topic_id[:80]!r} cannot be read")
    return {i: entry for i, entry in held.items() if i not in skipped}


def write_updates(bank, entries: dict) -> None:
    host_state.write_json(Path(bank).with_name(UPDATES_FILE), entries)


def research_digest(topic: dict) -> str:
    """The effective research fields, including any for which a later release now wins."""
    said = json.dumps([topic.get(f) or None for f in RESEARCHED], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(said.encode("utf-8")).hexdigest()[:16]


def record_stamp(topic: dict) -> str:
    """The prefix distinguishes full-record stamps from rc103's stamps of the changed fields alone."""
    return "v2-" + research_digest(topic)


def updated_topic(topic: dict, entry: dict | None) -> dict:
    """`topic` with its changed record. A field that no longer has the value the change was made to was changed by a
    release since: the release's stands."""
    if not entry:
        return topic
    new = {f: v for f, v in entry["new"].items() if topic.get(f) == entry["old"].get(f)}
    merged = {**topic, **new}
    if set(new) & set(RESEARCHED):
        stamp = entry["stamp"]
        replaced = any(f in entry["new"] and f not in new for f in RESEARCHED)
        merged[STAMP] = record_stamp(merged) if replaced or stamp.startswith("v2-") else stamp
    if "key_facts" in new:
        merged[LOADED] = True
    return merged


def _as_in_bank(topic: dict, entry: dict | None) -> dict:
    """What was read over the bank is never written into this host's own topics."""
    if not entry:
        return topic
    changed = {f for f, v in entry["new"].items() if topic.get(f) == v}
    return {**{f: v for f, v in topic.items() if f not in changed and f not in (STAMP, LOADED)},
            **{f: entry["old"][f] for f in changed if f in entry["old"]}}


def _with(value: dict, entries: dict, change) -> dict:
    return dict(value, topics=[change(t, entries.get(t.get("id"))) if isinstance(t, dict) else t
                               for t in value.get("topics") or []]) if entries else value


def read_bank(bank, updated: bool = True, *, strict=False) -> dict:
    """The topic bank this host uses: the shipped bank, then this host's own topics (ids it does not ship), each with
    the record a file changed on this host (`updated`)."""
    base = _merged(bank, "bank" if strict else None)
    if not updated:
        return base
    if strict:
        try:
            return _with(base, readable_updates(bank, stored_updates(bank)), updated_topic)
        except UpdatesUnreadable as exc:
            raise OSError(str(exc)) from exc
    return _with(base, updates(bank), updated_topic)


def read_back(bank, original: dict, entries: dict) -> dict:
    """During a change, refuse the fallback to a partial bank that lets ordinary startup continue."""
    base = read_bank(bank, updated=False, strict=True)
    if base != original:
        raise OSError("The topic bank changed or could not be read in full.")
    try:
        saved = stored_updates(bank, required=True)
    except UpdatesUnreadable as exc:
        raise OSError(str(exc)) from exc
    if saved != entries:
        raise OSError("The saved records differ from the confirmed changes.")
    return _with(base, readable_updates(bank, saved), updated_topic)


def _merged(bank, check=None) -> dict:
    shipped = _shipped(bank, check)
    own = _own(bank, check)
    if not isinstance(shipped, dict):
        if not isinstance(own, dict):
            raise FileNotFoundError(f"No topic bank at {bank}")
        return own
    assessed = (shipped.get("assessments") or {}).get("topics") or {}
    topics = list(shipped.get("topics") or [])
    ids = {t.get("id") for t in topics if isinstance(t, dict)}
    for topic in (own.get("topics") or []) if isinstance(own, dict) else []:
        if isinstance(topic, dict) and topic.get("id") not in ids:
            topics.append(_assessed(topic, assessed.get(topic.get("id"))))
            ids.add(topic.get("id"))
    merged: dict = dict(shipped, topics=topics)
    if "total" in merged:
        merged["total"] = len(topics)
    return merged


def read_queries(queries, *, strict=False) -> dict:
    """The photo searches this host uses: the shipped ones, then this host's own (topics the release does not list)."""
    check = "queries" if strict else None
    shipped = _shipped(queries, check)
    own = _own(queries, check)
    merged = dict(own) if isinstance(own, dict) else {}
    merged.update(shipped if isinstance(shipped, dict) else {})
    return merged


def shipped_ids(queries) -> set:
    """The topics whose photo searches ship with the release (read_queries takes these, never this host's copy). A
    file outside the checkout is this host's whole store: none."""
    if host_state.host_copy(queries) == Path(queries):
        return set()
    shipped = _shipped(queries)
    return set(shipped) if isinstance(shipped, dict) else set()


def _own_part(path, value, kind):
    """What this host keeps of `value`: the topics (or search entries) the shipped file does not hold."""
    shipped = _shipped(path, kind)
    if kind == "bank":
        ids = {t.get("id") for t in ((shipped or {}).get("topics") or []) if isinstance(t, dict)} \
            if isinstance(shipped, dict) else set()
        topics = [t for t in value.get("topics") or [] if isinstance(t, dict) and t.get("id") not in ids]
        return dict(value, topics=topics, total=len(topics)) if "total" in value else dict(value, topics=topics)
    keys = set(shipped) if isinstance(shipped, dict) else set()
    return {k: v for k, v in value.items() if k not in keys}


def _journal(bank) -> Path:
    return host_state.host_copy(Path(bank).with_suffix(".transaction.json"))


def _rollback_journal(bank) -> Path:
    return _journal(bank).with_suffix(".rollback.json")


def restoring(bank) -> bool:
    return _rollback_journal(bank).is_file()


def interrupted(bank) -> bool:
    return restoring(bank) or _journal(bank).is_file() or Path(bank).with_suffix(".transaction.json").is_file()


def finish_change(bank) -> None:
    """The database has committed both the topic changes and the button state."""
    try:
        _journal(bank).unlink(missing_ok=True)
        _rollback_journal(bank).unlink(missing_ok=True)
    except OSError as exc:
        log.warning("Could not retire the completed topic change. Startup will check it again: %s", exc)


def _destinations(bank, changes):
    """Check all destinations before replaying even the first write, including old two-file journals."""
    folder = Path(bank).resolve().parent
    if not isinstance(changes, list) or len(changes) not in (1, 2, 3):
        raise ValueError("Invalid topic transaction destinations")
    allowed = ({folder / "image_queries.json", folder / "queries.json"},
               {Path(bank).resolve()}, {folder / UPDATES_FILE})
    slots = allowed[-1:] if len(changes) == 1 else allowed[:len(changes)]
    for entry, targets in zip(changes, slots, strict=True):
        if (not isinstance(entry, dict) or not isinstance(entry.get("path"), str)
                or Path(entry["path"]).resolve() not in targets or not isinstance(entry.get("value"), dict)):
            raise ValueError("Invalid topic transaction destination")


def _save_journal(bank, changes, *, rollback=False):
    # A location check alone cannot tell whether valid JSON lost part of the confirmed import.
    body = {"changes": changes, "rollback": rollback}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    host_state.write_json(_journal(bank), {**body, "digest": digest})


def _read_journal(bank, path):
    held = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_distinct)
    if isinstance(held, list):   # pre-rc104, searches and bank only
        _destinations(bank, held)
        if len(held) != 2:
            raise ValueError("Incomplete topic journal")
        return {"changes": held, "rollback": False}
    if not isinstance(held, dict):
        raise ValueError("Unreadable topic journal")
    digest = held.pop("digest", None)
    if digest != hashlib.sha256(json.dumps(held, sort_keys=True).encode()).hexdigest():
        raise ValueError("The topic journal changed. Nothing was replayed.")
    _destinations(bank, held.get("changes"))
    return held


def _release(bank, changes):
    """Only the shipped rows this confirmed change concerns. Other rows can change in a later release."""
    button = changes[-1].get("button")
    if not button or host_state.host_copy(bank) == Path(bank):
        return None
    before, after = button.get("undo") or {}, button.get("after") or {}
    touched = set(before) ^ set(after)
    shipped = _shipped(bank, "bank") or {}
    topics = ({t["id"]: t for t in shipped.get("topics", []) if t["id"] in touched}
              if isinstance(shipped, dict) else {})
    searches = {}
    if len(changes) == 3:
        queries = Path(changes[0]["path"])
        if host_state.host_copy(queries) != queries:
            given = _shipped(queries, "queries") or {}
            if isinstance(given, dict):
                searches = {k: given[k] for k in touched if k in given}
    return hashlib.sha256(json.dumps([topics, searches], sort_keys=True).encode()).hexdigest()


def release_conflict(bank, changes) -> bool:
    final = changes[-1]
    return "release" in final and final["release"] != _release(bank, changes)


def _keep_local(bank, changes):
    # Save the exact host files, not a merged copy of a release which may be different at startup.
    if (version := _release(bank, changes)) is not None:
        changes[-1]["release"] = version
    if len(changes) < 2:
        return
    for entry, kind in zip(changes[:2], ("queries", "bank"), strict=True):
        target = Path(entry["path"])
        if host_state.host_copy(target) != target:
            entry["value"] = _own_part(target, entry["value"], kind)
            entry["local"] = True


def _write(bank, changes):
    for entry in changes:
        target = Path(entry["path"])
        if target.name == UPDATES_FILE:
            write_updates(bank, entry["value"])
            continue
        kind = "bank" if target.resolve() == Path(bank).resolve() else "queries"
        in_place = host_state.host_copy(target) == target
        value = entry["value"]
        if entry.get("local") and in_place:
            raise OSError("The location of the host topic store changed.")
        host_state.write_json(target, value if in_place or entry.get("local") else _own_part(target, value, kind))


def recover(bank, *, syncing=False) -> dict:
    # A journal left beside the tracked bank by code before QF-111 also goes to this host's copies.
    reverse = _rollback_journal(bank)
    if reverse.is_file() and _journal(bank).is_file():
        raise ValueError("Two topic journals need attention. Neither was replayed.")
    for journal in dict.fromkeys((reverse, _journal(bank), Path(bank).with_suffix(".transaction.json"))):
        if not journal.is_file():
            continue
        held = _read_journal(bank, journal)
        if journal == reverse:
            held["rollback"] = True
        changes = held["changes"]
        if changes[-1].get("button") or changes[-1].get("removed") or held["rollback"]:
            if not syncing or journal not in (reverse, _journal(bank)):
                raise ValueError("A topic change needs the database to finish first.")
            # The database must rule out intervening decisions before any file changes.
            return {"replay": held}
        _write(bank, changes)
        journal.unlink()
    return {}


def _remember(entry):
    target = host_state.host_copy(Path(entry["path"]))
    marker = target.with_name(target.name + host_state.SHIPPED_SUFFIX)
    entry["marked"] = marker.is_file()
    try:
        entry["before"] = target.read_bytes().decode("utf-8")
    except FileNotFoundError:
        entry["before"] = None


def _restore(bank, changes):
    for entry in changes:
        target = host_state.host_copy(Path(entry["path"]))
        was = entry["before"]
        if was is None:
            target.unlink(missing_ok=True)
            if not entry["marked"]:
                target.with_name(target.name + host_state.SHIPPED_SUFFIX).unlink(missing_ok=True)
        elif not target.is_file() or target.read_bytes() != was.encode("utf-8"):
            host_state.write_bytes(target, was.encode("utf-8"))


class DirectionUnknown(OSError):
    """Even the change of recovery direction failed. The next startup may complete the original write."""


def _reverse(bank) -> Path:
    # The journal already holds the originals. A second full write can itself fail on a full disk.
    try:
        return _journal(bank).replace(_rollback_journal(bank))
    except OSError as exc:
        raise DirectionUnknown("Could not mark this topic change for rollback.") from exc


def rollback(bank, *, stored=None):
    """Journal the direction before restoring. A second interruption finishes the same rollback."""
    if not _journal(bank).is_file():
        return
    path = _reverse(bank)
    changes = _read_journal(bank, path)["changes"]
    if stored is not None:
        write_updates(bank, stored)
    _restore(bank, changes)
    path.unlink()


def replay_files(bank, held, *, conflict=False, completed=False):
    """Replay with SQLite locked. Verify files before accepting the changes or retiring the journal."""
    changes = held["changes"]
    if held["rollback"] or conflict:
        if not held["rollback"]:
            _reverse(bank)
        _restore(bank, changes)
        return read_bank(bank, strict=True)
    if not completed:
        _write(bank, changes)
    if len(changes) == 3:
        for entry, kind in zip(changes[:2], ("queries", "bank"), strict=True):
            target = Path(entry["path"])
            if entry.get("local"):
                saved = _own(target, kind)
            else:   # an in-place file or an older journal of the merged bank
                saved = (read_queries(target, strict=True) if kind == "queries"
                         else read_bank(bank, updated=False, strict=True))
            if saved != entry["value"]:
                raise OSError(f"Could not verify the recovered {kind}.")
    expected = read_bank(bank, updated=False, strict=True)
    return read_back(bank, expected, changes[-1]["value"])


def commit(bank, queries, bank_value, query_value, *, entries=None, removed=None, button=None):
    """Write searches, local topics, and edits together. A Telegram change keeps its journal until SQL commits."""
    if entries is not None and not button:
        raise ValueError("A topic edit needs its confirmation record.")
    if entries is None:
        held = readable_updates(bank, stored_updates(bank))
        if held:
            raw = read_bank(bank, updated=False, strict=True)
            originals = {t["id"] for t in raw["topics"] if t.get(LOADED)}
            bank_value = _with(bank_value, held, _as_in_bank)
            for topic in bank_value["topics"]:
                if topic["id"] in originals:
                    topic[LOADED] = True
    changes = [] if bank_value is None else [
        {"path": str(Path(queries).resolve()), "value": query_value},
        {"path": str(Path(bank).resolve()), "value": bank_value}]
    if entries is not None:
        changes.append({"path": str(Path(bank).with_name(UPDATES_FILE).resolve()), "value": entries,
                        "removed": removed or {}, "button": button})
    _destinations(bank, changes)
    _keep_local(bank, changes)
    for entry in changes:
        _remember(entry)
    _save_journal(bank, changes)
    _write(bank, changes)
    if not button and not removed:
        _journal(bank).unlink()


@contextmanager
def all_or_none(bank, queries):
    """An ordinary error rolls back before releasing the SQLite writer. A crash leaves a restart journal."""
    try:
        yield
    except Exception:
        rollback(bank)
        raise


def serialized(function):
    @wraps(function)
    def call(*args, **kwargs):
        from .topic_proposer import BANK
        with transaction(BANK):
            return function(*args, **kwargs)
    return call
