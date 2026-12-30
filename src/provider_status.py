"""
src/provider_status.py
======================
Which paid providers are shut right now (an account usage limit, a monthly cap), from the error that said
so, kept in data/provider_status.json so the dashboard can say it. Production ran for a day with every
Claude call failing ("You will regain access on 2026-11-01") and the log the only place that knew
(2026-10-24); the pipeline fell back to Gemini silently.
"""

import json
import logging
import re
from datetime import UTC, datetime, timedelta, timezone
from typing import Dict, List, Optional

from . import config
from .local_time import local

log = logging.getLogger(__name__)

NAMES = {"claude": "Claude", "gemini-billed": "the billed Gemini key", "kling": "Kling", "openai": "OpenAI"}
FALLBACKS = {"claude": "Gemini does its work", "gemini-billed": "large tasks wait for the free quota",
             "kling": "the opening picture moves without it",
             "openai": "nothing stands behind Gemini and Claude"}


def _file():
    return config.DATA_DIR / "provider_status.json"


def _load() -> Dict[str, dict]:
    try:
        return json.loads(_file().read_text(encoding="utf-8")) if _file().is_file() else {}
    except (OSError, ValueError):
        return {}


def _save(data: Dict[str, dict]) -> None:
    try:
        from .atomic_files import write_json
        write_json(_file(), data)
    except (OSError, ValueError) as e:
        log.debug("Provider status not saved: %s", e)


def until_from(message: str) -> Optional[str]:
    """The date an error names ("regain access on 2026-11-01 at 00:00 UTC"), ISO, else None."""
    m = re.search(r"(\d{4}-\d{2}-\d{2})(?: at (\d{2}:\d{2}))?\s*UTC", message)
    if not m:
        return None
    return f"{m.group(1)}T{m.group(2) or '00:00'}:00+00:00"


def next_month() -> str:
    now = datetime.now(timezone.utc)
    first = (now.replace(day=1) + timedelta(days=32)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return first.isoformat()


def note_capped(provider: str, message: str, until: Optional[str] = None) -> None:
    """Records that a provider refused for want of credit or quota: "at" is this refusal, "since" the first one of
    the row of them (rc104: Kling refused every run from 29 October on and each refusal looked like the first).
    Never raises."""
    data, now = capped(), datetime.now(timezone.utc).isoformat()
    prior = data.get(provider) or {}   # before rc104 only the most recent known refusal was recorded
    data[provider] = {"message": message[:300], "until": until or until_from(message), "at": now,
                      "since": prior.get("since") or prior.get("at") or now}
    _save(data)


def _day(entry: dict, key: str, *, year: bool = False) -> str:
    """The operator's day an entry's time fell on ("29 Oct"), "" when it has none."""
    at = entry.get(key) or (entry.get("at") if key == "since" else None)
    try:
        return local(at).strftime("%d %b %Y" if year else "%d %b").lstrip("0") if at else ""
    except (TypeError, ValueError, OverflowError):
        return ""


def asked_today(provider: str) -> bool:
    """Whether this shut provider already refused a request today: it is asked once a day, not once a run, and that
    one request is what finds the balance back."""
    entry = capped().get(provider) or {}
    try:
        return bool(entry.get("at")) and local(entry["at"]).date() == local(datetime.now(UTC)).date()
    except (TypeError, ValueError, OverflowError):
        return False


def clear(provider: str) -> None:
    data = _load()
    if provider in data:
        del data[provider]
        _save(data)


def capped() -> Dict[str, dict]:
    """Providers still shut: an entry past its date is dropped; one without a date stays until cleared."""
    data, now, live = _load(), datetime.now(timezone.utc).isoformat(), {}
    for provider, entry in data.items():
        if entry.get("until") and entry["until"] <= now:
            continue
        live[provider] = entry
    if live != data:
        _save(live)
    return live


def used(provider: str) -> bool:
    """Whether the settings let anything ask this provider now."""
    if provider == "kling":   # clips are off, have no key or no money: nobody asks it
        return (config.MOTION_MAX_CLIPS > 0 and config.is_configured(config.KLING_API_KEY)
                and config.MEDIA_MONTHLY_BUDGET_USD > 0)
    if provider == "gemini-billed":
        return (config.is_configured(config.GEMINI_API_KEY) and config.GEMINI_API_KEY != config.GEMINI_FREE_API_KEY
                and max(config.PAID_FALLBACK_LIGHT_MONTHLY_USD, config.PAID_FALLBACK_HEAVY_MONTHLY_USD) > 0)
    if provider == "claude":
        from . import claude_first
        return config.is_configured(config.ANTHROPIC_API_KEY) and (_writes() or claude_first.on() or (
            config.CLAUDE_FALLBACK and config.CLAUDE_MONTHLY_BUDGET_USD > 0))
    if provider == "openai":
        return (config.OPENAI_FALLBACK and config.is_configured(config.OPENAI_API_KEY)
                and config.OPENAI_MONTHLY_BUDGET_USD > 0)
    return True   # one this list does not know is told


def _writes() -> bool:
    from . import claude_first
    return config.SCRIPT_ENGINE == "claude" and not claude_first.on()   # with it on, Gemini stands in by itself


def matters(provider: str, shut: dict[str, dict]) -> bool:
    """Whether a shut provider needs you (rc93: a card rang for motion clips that were switched off). Not one nobody
    asks, nor one another service stands in for; the one that writes the scripts always does."""
    if not used(provider) or provider == "kling":   # a clip is an extra: the picture moves without it
        return False
    from . import claude_first
    if provider == "claude" and claude_first.on():   # Gemini takes over by itself, and says so once
        return False
    if provider == "claude" and _writes():
        return True
    return not any(used(p) and p not in shut for p in ("gemini-billed", "claude", "openai") if p != provider)


def _quiet_line(provider: str, entry: dict) -> str:
    day = _day(entry, "since")
    name = NAMES[provider]
    return (f"💤 {name[:1].upper() + name[1:]} is out of credit or at its limit"
            f"{' since ' + day if day else ''}: {FALLBACKS[provider]}")


def motion_line() -> str:
    """A single Home line while enabled motion is waiting for credit."""
    entry = capped().get("kling") if used("kling") else None
    return _quiet_line("kling", entry) if entry and not entry.get("until") else ""


def quiet_lines() -> list[str]:
    """One quiet line on Status for each provider that is shut, in use, and needs nothing of you (HTML)."""
    shut = capped()
    return [_quiet_line(p, shut[p]) for p in shut if p in NAMES and used(p) and not matters(p, shut)]


def quiet_notice() -> tuple[str, list[str]]:
    """(the words, what they are about) of the one message for those of quiet_lines that stay shut until somebody
    adds credit (no date ends them; a monthly cap ends by itself): said once for each day one of them refused, not
    once a run. ("", []) when there is none."""
    shut = capped()
    quiet = [p for p in shut if p in NAMES and used(p) and not matters(p, shut) and not shut[p].get("until")]
    lines = [f"{NAMES[p][:1].upper() + NAMES[p][1:]} is out of credit"
             f"{' since ' + day if (day := _day(shut[p], 'since')) else ''}; it last refused on "
             f"{_day(shut[p], 'at', year=True) or 'a day not recorded'}. Meanwhile {FALLBACKS[p]}." for p in quiet]
    return "\n".join(lines), [f"{p} {_day(shut[p], 'at', year=True)}" for p in quiet]


def dashboard_lines() -> List[str]:
    """What needs you about a shut provider that matters (HTML)."""
    import html
    lines, shut = [], capped()
    for provider, entry in shut.items():
        if not matters(provider, shut):
            continue
        name = NAMES.get(provider, provider)
        when = ""
        if entry.get("until"):
            try:
                when = " until " + datetime.fromisoformat(entry["until"]).strftime("%d %b").lstrip("0")
            except ValueError:
                when = ""
        name = name[0].upper() + name[1:]
        lines.append(f"⛔ <b>{html.escape(name)} is unavailable</b>{when}: {html.escape(entry.get('message', '')[:140])}"
                     f" · {FALLBACKS.get(provider, 'other providers stand in')}")
    return lines
