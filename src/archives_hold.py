"""A National Archives catalogue hold covers both searches and picture downloads across processes."""

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import config

log = logging.getLogger(__name__)
HOST = "catalog.archives.gov"
HOLD_FILE = config.BASE_DIR / "cache" / "national_archives_hold.json"


def held_until() -> datetime | None:
    """When a 429 another process met stops ending (HOLD_FILE), or None when nothing holds the catalogue now."""
    try:
        ends = datetime.fromisoformat(str(json.loads(Path(HOLD_FILE).read_text(encoding="utf-8"))["until"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if ends.tzinfo is None:
        return None
    return ends if ends > datetime.now(UTC) else None


def keep(seconds: int) -> None:
    """Keeps a hold's end where the next process reads it. A file that cannot be written holds this process alone."""
    from .atomic_files import write_json
    from .publication_lock import publication_lock

    ends = datetime.now(UTC) + timedelta(seconds=seconds)
    try:
        # Lock only this cache entry. Separate downloads may finish in the opposite order to their requests.
        with publication_lock(HOLD_FILE, "national-archives-hold", wait=5):
            current = held_until()
            if current is None or ends > current:
                write_json(Path(HOLD_FILE), {"until": ends.isoformat()})
    except (OSError, ValueError, TypeError) as e:
        log.warning("The National Archives hold could not be kept for other processes: %s", e)
