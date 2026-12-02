# Runbook: Gemini model retired or unknown

**Symptom.** A Needs-you notice, **Gemini model check needs attention**, lists one of:

- `<model> (<KEY>): not served by Gemini, retired or unknown (HTTP 404)`: a configured model id
  (`FREE_WRITER_MODEL`, `FREE_CHECKER_MODEL`, `FREE_LIGHT_MODEL` or `GEMINI_MODEL`) is no longer offered on that key.
- `<KEY> was refused when checking <model> (HTTP 400/401/403)`: the key itself is refused. Gemini answers an
  invalid or deleted key with HTTP 400 (`API_KEY_INVALID`), so a 400 is the key, not the model id.

The check runs weekly (Thursday, at the heartbeat time), and once at start when the last answered check is more
than 7 days old (the daemon was down at the slot). It reads model metadata only. A notice is sent when a new
problem appears; it lists every problem that still lasts, the new ones marked 🆕. A problem already said is
not said again on its own. Nothing is changed automatically. A script stage that uses a
retired model fails or falls back, so act before the next run.

**Check.**

1. Read Google's current model list and deprecation table for the Gemini API (ai.google.dev, "Models" and
   "Deprecations"). Find the named id and its replacement.
2. Confirm which environment's `.env` sets the id. If the setting is not there, the default in `src/config.py` is
   in use.
3. For a refused key, check the key in Google AI Studio: it may be deleted, restricted, or have its project billing
   changed. A free-tier key (`GEMINI_FREE_API_KEY`) must stay a separate key from the paid one.

**Fix.**

- Retired id: set the replacement id in that environment's `.env`, or change the default in `src/config.py` through
  a reviewed release. Keep the writer and the checker as different models. Restart through the managed task.
- Refused key: create a new key in the same project, put it in `.env`, and restart.
- `python main.py health --live` proves the key only: it lists models, not the configured id. The id is confirmed
  by the next run's script stage, or by the next weekly check (or the check at the next start, if a week has
  passed), which stays silent once every id is served.
