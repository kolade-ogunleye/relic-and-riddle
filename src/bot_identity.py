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
