"""Times shown to the operator, in DEFAULT_TIMEZONE. Stored times stay UTC; posting slots keep the
audience's POST_TIMEZONE (see post_schedule).

A time in DEFAULT_TIMEZONE is labelled with TIMEZONE_LABEL when it is set (operator ruling 2026-12-19: card times
show "ABT"; tzdata labels America/Edmonton "CST"), else with the zone's own abbreviation. Every card and screen string
formats its times through strftime/show here, so "%Z" means that label wherever a time is shown."""
import logging
from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import config

log = logging.getLogger(__name__)


def zone() -> ZoneInfo:
    return ZoneInfo(config.TIMEZONE)


def local(value=None) -> datetime:
    """Now, or a stored time (ISO text, epoch seconds or datetime; naive means UTC), in the operator's zone."""
    if value is None:
        return datetime.now(zone())
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, zone())
    if isinstance(value, str):
        value = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(zone())


def label(when: datetime) -> str:
    """The zone's short code for `when`: TIMEZONE_LABEL for a time in DEFAULT_TIMEZONE when it is set, else the
    zone's own abbreviation (what "%Z" gives)."""
    own = when.strftime("%Z")
    custom = str(getattr(config, "TIMEZONE_LABEL", "") or "").strip()
    return custom if custom and getattr(when.tzinfo, "key", None) == config.TIMEZONE else own


def zone_label() -> str:
    """The operator's zone label now (label of the current time in DEFAULT_TIMEZONE)."""
    return label(local())


def strftime(when: datetime, fmt: str) -> str:
    """`when` formatted with `fmt`, its "%Z" the zone label (label)."""
    if "%Z" in fmt:
        fmt = fmt.replace("%Z", label(when).replace("%", "%%"))
    return when.strftime(fmt)


def show(value=None, fmt: str = "%d %b %H:%M %Z") -> str:
    """Formatted for Telegram; an unreadable stored value is shown as it is rather than hidden."""
    try:
        return strftime(local(value), fmt)
    except (TypeError, ValueError, OverflowError):
        return str(value or "")


def zone_report(now: datetime | None = None) -> str:
    """One start-up line naming the effective zone (not secret), its label and whether its UTC offset changes in the
    next 12 months (summer time), so an install can be checked against the zone it should run in."""
    now = now or datetime.now(UTC)
    try:
        tz = zone()
    except Exception as e:  # noqa: BLE001 - an unknown zone name is said as it is
        return f"Operator time zone: {config.TIMEZONE} (unreadable: {e})"
    first = now.astimezone(tz)
    offsets = {(now + timedelta(days=d)).astimezone(tz).utcoffset() for d in range(0, 366)}
    change = ("no summer time in the next 12 months" if len(offsets) == 1 else
              "its UTC offset changes in the next 12 months (summer time)")
    return (f"Operator time zone: {config.TIMEZONE}, shown as {label(first)} (UTC{first.strftime('%z')}); {change}"
            + (f"; POST_TIMEZONE is {config.POST_TIMEZONE}" if config.POST_TIMEZONE != config.TIMEZONE else ""))


def log_zone() -> str:
    """Logs zone_report once (each process start: the daemon and the bot) and returns it."""
    line = zone_report()
    log.info(line)
    return line
