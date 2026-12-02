"""Provider watchdogs for unattended production (QF-77).

- `upload_post_probe`: the live pre-flight's check that Upload-Post answers for the configured profile
  (GET /uploadposts/users/{profile}, the read accounts.py already makes; nothing is uploaded or billed).
- `model_findings` / `notify_models`: the weekly check that each configured Gemini model id is still served
  (GET /v1beta/models/{id}, metadata only). A retired or unknown id is said once as a Needs-you notice, through the
  same notices and dedupe pattern as graph_watch; a check with no answer (network, server error) says nothing.
- `voice_provider_change`: the narrator provider compared with the latest real publication's. A publication whose
  payload predates the record (no `voice_provider`) is no evidence of a change and is never flagged.

Nothing here changes a setting, a model or a post. Provider bodies and exception text are never repeated: either can
echo a secret.
"""
from __future__ import annotations

import html
import json
import logging
from typing import Any
from urllib.parse import quote

import requests

from . import config

log = logging.getLogger(__name__)

TIMEOUT = 15
REACHABLE, AUTH_FAILED, UNREACHABLE = "reachable", "auth-failed", "unreachable"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/"
MODEL_NOTICE_KEY = "model_watch_notices"   # settings row: the signatures already said
MODEL_SETTINGS = ("FREE_WRITER_MODEL", "FREE_CHECKER_MODEL", "FREE_LIGHT_MODEL", "GEMINI_MODEL")


def upload_post_probe(http: Any = requests) -> tuple[str, str] | None:
    """(status, message) for the configured Upload-Post profile; None when Upload-Post is not configured.
    status: REACHABLE, AUTH_FAILED (the key is refused, or it holds no such profile) or UNREACHABLE (no answer, a
    server error, or an answer that is not a profile)."""
    if not (config.is_configured(config.UPLOAD_POST_API_KEY) and config.is_configured(config.UPLOAD_POST_USER)):
        return None
    user = config.UPLOAD_POST_USER
    url = f"{config.UPLOAD_POST_BASE_URL.rstrip('/')}/uploadposts/users/{quote(user, safe='')}"
    try:
        r = http.get(url, headers={"Authorization": f"Apikey {config.UPLOAD_POST_API_KEY}"}, timeout=TIMEOUT,
                     allow_redirects=False)
    except requests.RequestException as e:
        return UNREACHABLE, f"Upload-Post unreachable ({type(e).__name__})"
    if r.status_code in (401, 403):
        return AUTH_FAILED, f"Upload-Post rejected the API key (HTTP {r.status_code})"
    if r.status_code == 404:
        return AUTH_FAILED, f"Upload-Post has no profile {user} for this API key (HTTP 404)"
    if r.status_code != 200:
        return UNREACHABLE, f"Upload-Post did not answer (HTTP {r.status_code})"
    try:
        body = r.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or body.get("success") is False or not isinstance(body.get("profile"), dict):
        return UNREACHABLE, "Upload-Post gave an answer that is not a profile"
    return REACHABLE, f"Upload-Post profile {user} OK"


def _model_groups() -> list[tuple[str, list[str]]]:
    """(key setting, model ids) as the code uses them: the free path's models on the free key, the paid model on
    the paid key; a model whose key is not configured is not checked."""
    free = [getattr(config, s, "") for s in MODEL_SETTINGS[:3]]
    groups = [("GEMINI_FREE_API_KEY", free), ("GEMINI_API_KEY", [config.GEMINI_MODEL])]
    return [(k, sorted({m.strip().removeprefix("models/") for m in ids if m and m.strip()}))
            for k, ids in groups if config.is_configured(getattr(config, k, ""))]


def model_findings(http: Any = requests) -> list[dict[str, str]]:
    """One finding per configured (key, model): state "ok", "missing" (404: retired or unknown to Google),
    "refused" (the key itself was refused: said, since every model on it is then unusable) or "no-answer"
    (nothing learnt)."""
    found = []
    for setting, models in _model_groups():
        key = getattr(config, setting)
        for model in models:
            try:
                r = http.get(GEMINI + quote(model, safe="-._"), headers={"x-goog-api-key": key}, timeout=TIMEOUT,
                             allow_redirects=False)
                code = r.status_code
            except requests.RequestException:
                code = None
            state = ("ok" if code == 200 else "missing" if code in (400, 404) else
                     "refused" if code in (401, 403) else "no-answer")
            found.append({"setting": setting, "model": model, "state": state, "code": str(code or "")})
    return found


def _model_line(f: dict[str, str]) -> str:
    if f["state"] == "missing":
        return f"{f['model']} ({f['setting']}): not served by Gemini, retired or unknown (HTTP {f['code']})"
    return f"{f['setting']} was refused when checking {f['model']} (HTTP {f['code']})"


def notify_models(db, bot, http: Any = requests) -> list[str]:
    """Sends one Needs-you notice with each configured model newly found retired or unknown (or its key refused)
    and returns the lines said. A problem already said is not said again while it lasts; one found fine again is
    forgotten, so a later return is said. A check that got no answer keeps what was said. Never raises."""
    try:
        found = model_findings(http)
        try:
            said = set(json.loads(db.get_setting(MODEL_NOTICE_KEY) or "[]"))
        except (TypeError, ValueError):
            said = set()
        bad = {f"{f['setting']}|{f['model']}|{f['state']}": f for f in found if f["state"] in ("missing", "refused")}
        unread = {f"{f['setting']}|{f['model']}|" for f in found if f["state"] == "no-answer"}
        keep = {s for s in said if any(s.startswith(p) for p in unread)} | set(bad)
        new = [f for sig, f in bad.items() if sig not in said]
        if new:
            text = ("🤖 <b>Gemini model check needs attention</b>\n"
                    + "\n".join("• " + html.escape(_model_line(f)) for f in new)
                    + "\nSet the model to a current id (docs/runbooks/gemini-models.md). Nothing was changed.")
            from . import notifications
            if not notifications.say(bot.notify, text, group="needs", key="gemini-models"):
                return []   # not delivered: said again at the next check
        if keep != said:
            db.set_setting(MODEL_NOTICE_KEY, json.dumps(sorted(keep)))
        return [_model_line(f) for f in new]
    except Exception as exc:  # noqa: BLE001 - a watch must never break the scheduler it runs in
        log.warning("Gemini model check failed: %s", type(exc).__name__)
        return []


def voice_provider_change(db, run_id: str, provider: str) -> dict[str, str] | None:
    """{"previous", "current"} when this run's narrator provider differs from the one recorded on the latest real
    publication (another run's); None otherwise. A publication recorded before `voice_provider` existed, or one
    whose payload cannot be read, says nothing about its provider: no flag (QF-77 review 2, blocking 3: the first
    production run after this landed would otherwise be held as "unknown -> provider")."""
    if not provider or provider == "unknown":
        return None
    with db._conn() as conn:
        row = conn.execute("""SELECT r.script_payload_json FROM publications p JOIN runs r ON r.run_id = p.run_id
                              WHERE p.status = 'published' AND p.run_id != ? ORDER BY p.id DESC LIMIT 1""",
                           (run_id,)).fetchone()
    if not row:
        return None
    try:
        previous = (json.loads(row[0] or "{}") or {}).get("voice_provider")
    except (TypeError, ValueError, AttributeError):
        return None
    if not isinstance(previous, str) or not previous or previous == "unknown" or previous == provider:
        return None
    return {"previous": previous, "current": provider}
