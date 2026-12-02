# Runbook: narrator provider changed

**Symptom.** A review card shows its own line, right after the voice line, `⚠️ Listen before approving: the
narrator changed from <A> to <B>.` (for example, from Azure Speech to ElevenLabs). With the auto-approve flag set, a Needs-you notice, **Auto-approve refused**, says the same, and the run waits
for review.

**Why.** Each run records its narrator provider (`voice_provider` in the run's payload). The run is compared with
the latest real publication, not a dry run. A different provider means the channel's voice changes, usually because
ElevenLabs fell back to Azure or Edge (a 🔁 Voice fallback notice comes first) or because the voice settings
changed. A publication from before the record existed has no provider and is never treated as a change.

**Check.**

1. Listen to the voiceover on the review card, the whole take.
2. Look for a 🔁 **Voice fallback** notice for the same run, and at the run's `voice.json` (provider, tier,
   licence basis).
3. For ElevenLabs, run `python main.py health --live`. It checks the plan, the characters left and that the
   narrator voice is on the account.

**Fix.**

- The new voice is acceptable and intended: approve as usual. The next run compares with this publication.
- An unintended fallback (quota spent, voice missing, plan lapsed): reject or regenerate after fixing the cause. Top
  up or renew the plan, or restore the narrator voice (see `data/voice/voices.json`). Then run
  `python main.py health --live`.
- Never time-stretch a take to match the old voice. Rewrite or shorten the script instead.
