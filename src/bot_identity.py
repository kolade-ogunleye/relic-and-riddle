"""The Telegram bot each environment runs as (AGENTS.md, "Environment boundaries"): development is the development
bot, production the production bot. A token's numeric bot ID is the part before its colon, so it is checked without
asking Telegram (QF-190: a manual development start reached polling with the production bot's token)."""
from __future__ import annotations

DEVELOPMENT_BOT_ID = "8701645452"
PRODUCTION_BOT_ID = "8837268021"
EXPECTED_BOT_IDS = {"development": DEVELOPMENT_BOT_ID, "production": PRODUCTION_BOT_ID}


def bot_id(token: str | None) -> str:
    return str(token or "").split(":", 1)[0].strip()


def identity_problem(token: str | None, environment: str | None) -> str | None:
    """Why this token must not run in this environment (RELIC_ENVIRONMENT), or None. A missing or placeholder
    token is not a mismatch: nothing is asked of Telegram without one."""
    from .config import is_configured
    if not is_configured(str(token or "")):
        return None
    environment = str(environment or "").strip().lower()
    expected = EXPECTED_BOT_IDS.get(environment)
    if expected is None:
        return (f"Bot identity unverified: RELIC_ENVIRONMENT is {environment!r}, not development or production. "
                "Nothing was started.")
    actual = bot_id(token)
    if actual != expected:
        return (f"Bot identity mismatch: {environment} runs bot {expected}, but the configured token is for bot "
                f"{actual or 'unknown'}. Nothing was started. Set RELIC_ENVIRONMENT to match the token, or use "
                "this environment's own token.")
    return None


# rc92: the first line of every card says which bot it is, from the token the bot asks Telegram with. A token of
# neither bot claims nothing: such a process is refused at its start (identity_problem).
TAGS = {PRODUCTION_BOT_ID: "🔴 LIVE", DEVELOPMENT_BOT_ID: "🧪 TEST"}


def tag(token: str | None) -> str:
    """"🔴 LIVE", "🧪 TEST", or "" while the identity is not proven."""
    return TAGS.get(bot_id(token), "")


def first_line(token: str | None, posts: bool) -> str:
    """A card's first line (HTML): "🔴 <b>LIVE BOT</b> · posts for real". `posts`: whether this bot's runs post by themselves; when they do not, one still goes out by Post for
    real, so the line says no more than that."""
    icon, _, name = tag(token).partition(" ")
    says = "posts for real" if posts else "runs aren't posted"
    return f"{icon} <b>{name} BOT</b> · {says}" if name else ""


def without_first_line(text: str) -> str:
    """A card's text as it was before first_line, read back from Telegram (plain text)."""
    head, _, rest = str(text or "").partition("\n")
    return rest.lstrip("\n") if head.startswith(tuple(f"{t} BOT · " for t in TAGS.values())) else text
