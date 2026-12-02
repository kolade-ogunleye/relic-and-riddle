# Runbook: rotating a credential

**Symptom.** A key has to change: it was rotated, revoked or leaked, or a provider asked for it. Or the operator
changed a key in `.env` and wants to know when it takes effect.

**How changes are taken in.**

- Every two minutes the daemon reads `.env` for the keys the code reads at each use (`env_sync.LIVE_CREDENTIALS`,
  for example the photo-search keys).
- A key that was empty is used at once.
- A key that changed is used only at the next idle moment: no run in progress and no daemon job holding a lease
  (the production run, the nightly fact-sheet build, the improvement cycle, package updates). While a lease is
  held it waits, so a run never switches key part way.
- When the key is taken in, the **🔑 Now in use** info notice names it, never its value.
- A key set in the host's real environment always wins over `.env` and is never replaced.
- Every other key is read once at start: it needs a restart.
- On production, the daemon starts each run's worker with its own environment, so a worker never reads `.env`
  again: a changed key that is not live needs a restart there too. Only the development bot's workers
  (`python main.py bot`) read `.env` again each time they start.
- If `.env` sets a key twice, the first line counts, at start and every two minutes alike. Start-up's notice
  names the duplicate; delete the extra line.

**Check.**

1. Edit only the environment's own `.env`. Never copy one between development and production.
2. Is it a live key? See `LIVE_CREDENTIALS` in `src/env_sync.py`. If so, wait for the notice. The progress card shows
   whether a run is in progress.
3. Is it any other key? Plan a restart while production is idle.

**Fix.**

- Live key: no action after the edit. If no notice comes after a run ends, check `logs/pipeline.log` for
  `Credential(s) taken in`.
- Other keys: restart through the managed task. On production, use the procedure in `docs/deployment.md`; never
  stop the other environment's bot.
- Revoke the old key at the provider only after the new one is in use. Then confirm with
  `python main.py health --live`.
