"""Times shown to the operator, in DEFAULT_TIMEZONE. Stored times stay UTC; posting slots keep the
audience's POST_TIMEZONE (see post_schedule).

A time is labelled (operator ruling 2026-12-19: card times say "ABT"), in this order: TIMEZONE_LABEL for a time in
DEFAULT_TIMEZONE when it is set; else the zone's name in law where tzdata's abbreviation is another zone's
(BUILT_IN_LABELS: Alberta's year-round UTC-06:00 since 1 Nov 2026 is "ABT", tzdata says "CST"); else the zone's own
abbreviation. Every card and screen string formats its times through strftime/show here, so "%Z" means that label
wherever a time is shown."""
import logging
from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import config

log = logging.getLogger(__name__)

# (zone, standard-time UTC offset) -> the label its law gives it, where tzdata's abbreviation names another zone.
# Alberta Time: Alberta's year-round standard time from 1 Nov 2026 (UTC-06:00, no summer time); tzdata 2026e+
# abbreviates it "CST". Its earlier MST (UTC-07:00) and MDT (UTC-06:00, summer time) keep tzdata's labels.
BUILT_IN_LABELS = {("America/Edmonton", timedelta(hours=-6)): "ABT"}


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
    """The zone's short code for `when`: TIMEZONE_LABEL for a time in DEFAULT_TIMEZONE when it is set; else the
    built-in label of its zone at its offset (BUILT_IN_LABELS); else the zone's own abbreviation (what "%Z" gives)."""
    key = getattr(when.tzinfo, "key", None)
    custom = str(getattr(config, "TIMEZONE_LABEL", "") or "").strip()
    if custom and key == config.TIMEZONE:
        return custom
    built_in = BUILT_IN_LABELS.get((key, when.utcoffset())) if not when.dst() else None
    return built_in or when.strftime("%Z")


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


def show_labelled(value=None, fmt: str = "%H:%M") -> str:
    """A stored time in the operator's zone followed by its zone label (label: TIMEZONE_LABEL, else the built-in
    label such as Alberta Time's "ABT", else tzdata's abbreviation), e.g. "08:35 ABT"."""
    try:
        moment = local(value)
    except (TypeError, ValueError, OverflowError):
        return str(value or "")
    return f"{moment.strftime(fmt)} {label(moment)}"


def until_words(ends, now=None) -> str:
    """When a wait ends, as the operator reads it: "15:00 ABT" today, with its day when it ends on another one
    ("Thu 24 Dec 09:10 ABT"), in their zone."""
    return show_labelled(ends, "%H:%M" if local(ends).date() == local(now).date() else "%a %d %b %H:%M")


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
