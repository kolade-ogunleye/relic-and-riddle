# Runbook: rotating a credential

**Symptom.** A key has to change: it was rotated, revoked or leaked, or a provider asked for it. Or the operator
changed a key in `.env` and wants to know when it takes effect.

**How changes are taken in.**

- A key set in the host's real environment always wins over `.env` and is never replaced.
- Every key is read once at start: a new or changed key needs a restart.
- On production, the daemon starts each run's worker with its own environment, so a worker never reads `.env`
  again: a changed key needs a restart there too. Only the development bot's workers
  (`python main.py bot`) read `.env` again each time they start.
- If `.env` sets a key twice, the first line counts, at start. Start-up's notice names the
  duplicate; delete the extra line.

**Check.**

1. Edit only the environment's own `.env`. Never copy one between development and production.
2. Plan a restart while production is idle: the progress card shows whether a run is in progress.

**Fix.**

- Restart through the managed task. On production, use the procedure in `docs/deployment.md`; never
  stop the other environment's bot.
- Revoke the old key at the provider only after the new one is in use. Then confirm with
  `python main.py health --live`.
