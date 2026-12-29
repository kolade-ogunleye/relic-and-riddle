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
def transaction(bank):
    with _LOCK:
        if getattr(_LOCAL, "active", False):
            yield
            return
        with publication_lock(bank, "topic-store"):
            _LOCAL.active = True
            try:
                recover(bank)
                yield
            finally:
                _LOCAL.active = False


def _shipped(path) -> object:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _own(path) -> object:
    copy = host_state.host_copy(path)
    if copy == Path(path):
        return None
    try:
        return json.loads(copy.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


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


def _readable(entry: object) -> bool:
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
        held = json.loads(host_state.host_copy(Path(bank).with_name(UPDATES_FILE)).read_text(encoding="utf-8"))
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
    for topic_id in (skipped := [i for i, entry in held.items() if not _readable(entry)]):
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


def read_bank(bank, updated: bool = True) -> dict:
    """The topic bank this host uses: the shipped bank, then this host's own topics (ids it does not ship), each with
    the record a file changed on this host (`updated`)."""
    return _with(_merged(bank), updates(bank) if updated else {}, updated_topic)


def read_back(bank, original: dict, entries: dict) -> dict:
    """During a change, refuse the fallback to a partial bank that lets ordinary startup continue."""
    base = read_bank(bank, updated=False)
    if base != original:
        raise OSError("The topic bank changed or could not be read in full.")
    try:
        saved = stored_updates(bank, required=True)
    except UpdatesUnreadable as exc:
        raise OSError(str(exc)) from exc
    if saved != entries:
        raise OSError("The saved records differ from the confirmed changes.")
    return _with(base, readable_updates(bank, saved), updated_topic)


def _merged(bank) -> dict:
    shipped = _shipped(bank)
    if not isinstance(shipped, dict):
        shipped = _own(bank) if isinstance(_own(bank), dict) else None
        if shipped is None:
            raise FileNotFoundError(f"No topic bank at {bank}")
        return shipped
    own = _own(bank)
    assessed = (shipped.get("assessments") or {}).get("topics") or {}
    topics = list(shipped.get("topics") or [])
    ids = {t.get("id") for t in topics if isinstance(t, dict)}
    for topic in (own.get("topics") or []) if isinstance(own, dict) else []:
        if isinstance(topic, dict) and topic.get("id") not in ids:
            topics.append(_assessed(topic, assessed.get(topic.get("id"))))
            ids.add(topic.get("id"))
    merged = dict(shipped, topics=topics)
    if "total" in merged:
        merged["total"] = len(topics)
    return merged


def read_queries(queries) -> dict:
    """The photo searches this host uses: the shipped ones, then this host's own (topics the release does not list)."""
    shipped = _shipped(queries)
    own = _own(queries)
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
    shipped = _shipped(path)
    if kind == "bank":
        ids = {t.get("id") for t in ((shipped or {}).get("topics") or []) if isinstance(t, dict)} \
            if isinstance(shipped, dict) else set()
        topics = [t for t in value.get("topics") or [] if isinstance(t, dict) and t.get("id") not in ids]
        return dict(value, topics=topics, total=len(topics)) if "total" in value else dict(value, topics=topics)
    keys = set(shipped) if isinstance(shipped, dict) else set()
    return {k: v for k, v in value.items() if k not in keys}


def _journal(bank) -> Path:
    return host_state.host_copy(Path(bank).with_suffix(".transaction.json"))


def recover(bank):
    # A journal left beside the tracked bank by code before QF-111 is finished the same way (into this host's copies).
    for journal in dict.fromkeys((_journal(bank), Path(bank).with_suffix(".transaction.json"))):
        if journal.is_file():
            for entry in json.loads(journal.read_text(encoding="utf-8")):
                target = Path(entry["path"])
                if target.resolve().parent != Path(bank).resolve().parent:
                    raise ValueError("Invalid topic transaction destination")
                kind = "bank" if target.resolve() == Path(bank).resolve() else "queries"
                value = entry["value"]
                in_place = host_state.host_copy(target) == target   # outside the checkout: the file is the whole store
                host_state.write_json(target, value if in_place else _own_part(target, value, kind))
            journal.unlink()


def commit(bank, queries, bank_value, query_value):
    """Writes the bank and searches as read_bank/read_queries returned them plus the caller's change: this host's
    part of each (QF-111), through a journal in this host's copies so an interrupted commit finishes on recovery."""
    host_state.write_json(_journal(bank), [{"path": str(Path(queries).resolve()), "value": query_value},
                                           {"path": str(Path(bank).resolve()),
                                            "value": _with(bank_value, updates(bank), _as_in_bank)}])
    recover(bank)


@contextmanager
def all_or_none(bank, queries):
    """Inside a transaction: when the block fails, this host's bank, its searches and its changed records stand
    again byte for byte as they stood before it, and a journal the block left is taken away. rc104: a write that
    failed half way (the searches written, the bank refused; the bank written, the changed records refused) left a
    topic on disk that the answer called not added, or a journal whose recovery added it at the next start.

    A process that is stopped in the block (KeyboardInterrupt, SystemExit) is no failure of a write: nothing is put
    back, and the next start finishes what was begun, as after a power cut (recover; the database is synced from
    the files at every start)."""
    paths = [host_state.host_copy(Path(p)) for p in (bank, queries, Path(bank).with_name(UPDATES_FILE))]
    marks = [p.with_name(p.name + host_state.SHIPPED_SUFFIX) for p in paths]
    held = [p.read_bytes() if p.is_file() else None for p in paths]
    marked = [m.is_file() for m in marks]
    try:
        yield
    except Exception:
        try:   # first: a journal that stays would finish, at the next start, what was refused
            _journal(bank).unlink(missing_ok=True)
        except OSError as e:
            log.error("The journal of a refused topic change could not be taken away: %s", e)
        for path, mark, was, had_mark in zip(paths, marks, held, marked, strict=True):
            try:
                if was is None:
                    path.unlink(missing_ok=True)
                    if not had_mark:
                        mark.unlink(missing_ok=True)
                elif not path.is_file() or path.read_bytes() != was:
                    host_state.write_bytes(path, was)
            except OSError as e:
                log.error("%s could not be put back as it stood before a refused topic change: %s", path.name, e)
        raise


def serialized(function):
    @wraps(function)
    def call(*args, **kwargs):
        from .topic_proposer import BANK
        with transaction(BANK):
            return function(*args, **kwargs)
    return call
