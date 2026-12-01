# QF-34: compliance fixes

Finding (project review 2026-11-05, "Monetization and policy"):
- the AI flag was not passed on `publish_photos`;
- the Graph token expiry and the API-version sunset were not watched;
- YouTube secrets were missing from the global log masker (`src/ops.py:37-53`);
- the blocked-voice message blamed Meta's CMP when the restriction is the TTS vendor's licence
  (`src/publisher.py:709-711`).

Measured with `python docs/reviews/quality-fixes-2026-11/QF-34/measure.py <repo root>`:
- `measurements_base.json` is the base at 8fa4a28b;
- `measurements.json` is this commit.

## Sub-items

1. **AI flag on photo posts: already closed by QF-65a (ba47f99), with QF-65b and QF-65c.**
   - `MetaPublisher.publish_photos` (`src/publisher.py`, the block after "The AI label (QF-65a)") reads each
     request's stills through `ai_label.assess_photos`.
     - That is the same trace as the Reel's `assess_video` (`src/ai_label.py`: `trace`, `_still_verdicts`), and it
       fails closed on AI or unknown media.
     - It sends `ai_generated=True` to `UploadPostPublisher.publish_photos`, which sends `is_ai_generated=true`.
     - Facebook has no photo AI label, so the Facebook request is held instead.
   - The narration setting is left out on purpose (a photo post has no narration; QF-65a ruling).
   - Base measure: an AI-flagged carousel sent the flag (`photo_ai_flag_sent: true`, base and fix).
   - Tests: `tests/test_qf65a_ai_label.py`, `tests/test_qf65b_ai_label_follow_up.py`. Nothing was changed here.
2. **Graph token expiry and version sunset watch: fixed** (new `src/graph_watch.py`, scheduled in `main.py` every
   6 h from start).
   - **Token dates.** For META_ACCESS_TOKEN and META_PAGE_ACCESS_TOKEN (each only when configured), it reads
     `expires_at` and `data_access_expires_at` from Graph's `debug_token`. A value of 0 means no date.
   - **Version date.** It reads the configured `META_GRAPH_VERSION` against Meta's published version table
     (graph-api/changelog/versions, read 2026-11-30).
     - v26.0 (the default) is "TBD": no date yet, so no warning.
     - A version not in the table is said once as unknown.
   - **Notices.** One Needs-you notice through `notifications.say` when a date is 14 days away or less, and one more
     at 3 days or less.
     - An unreadable token date (refused, invalid, network) is said once as unknown.
     - A failed delivery is retried at the next check. Nothing is said twice.
   - **Never blocks.** It never raises, and no publishing module imports it.
   - Measure: 25 simulated days with a token and v20.0 expiring on 2026-09-24.
     - Base: 0 notices.
     - Fix: 2 notices, on day 6 (14 days) and day 17 (3 days). Publishing modules reading the watch: 0.
3. **YouTube secrets in the global masker: partly closed by QF-51 (7f6f6d3), rest fixed.**
   - QF-51 put the three `YOUTUBE_ANALYTICS_*` settings in `SecretMasker.SECRET_NAMES`.
   - Still unmasked at base: the live access token that `src/youtube_analytics.py` exchanges the refresh token for.
     It is held in memory (`_token`), not in a setting, so a log line showing it was printed unmasked. Only
     `src/audience.py` masked it, in its own messages.
   - Also unmasked: a Google credential that no setting names.
   - `SecretMasker` now adds the live token, when the module is loaded, and masks Google OAuth credentials by
     prefix: `ya29.` access tokens, `1//` refresh tokens and `GOCSPX-` client secrets.
   - Measure: 7 YouTube values in one log line. Shown after masking: 4 at base, 0 with the fix.
4. **Blocked-voice message: fixed.**
   - `publisher.voice_gate` and main.py's "Blocked: unlicensed voice" notice now say "The voice vendor's licence
     does not allow a commercial post", followed by the vendor's term from `voice_licence.vendor_reason`:
     - ElevenLabs paid plans only;
     - Azure Speech paid tier only;
     - edge-tts is a test voice.
   - Meta is no longer named. Measure: names Meta 3/3 -> 0/3, names the vendor's licence 0/3 -> 3/3. main.py's
     notice naming Meta's programme: yes -> no.

## Tests

`tests/test_qf34_compliance.py` has 19 tests. With src/ and main.py reverted to the base, and `src/graph_watch.py`
kept so the file still imports, 9 fail:
- the live-token mask;
- the 3 prefix masks;
- the 3 vendor messages;
- main.py's notice;
- the schedule.

The 10 Graph-watch behaviour tests fail at import without `src/graph_watch.py`, which is new.
`test_every_youtube_setting_is_in_the_masker` is a guard for the part QF-51 closed. It passes at base.

## Round 2 (review 2026-12-01, FIX FIRST; lander rulings)

Measured with the same `measure.py`. "Before" is round 1 (a9acd3cc, `measurements_round1.json`); "after" is this
commit (`measurements.json`).

- **F1: repeated notices after a failed read.**
  - What changed:
    - What was said about an item that could not be read this round is kept.
    - A check that got no answer (network, timeout, HTTP 5xx) is no information: nothing is said, and nothing is
      dropped.
    - A refusal from Meta (HTTP 4xx, invalid) is still said once as unknown.
  - Measure: 25 days, every check followed by one with a network failure. Notices 39 -> 2 (designed 2).
- **F5: the `1//` mask hit paths.**
  - The pattern is anchored: no letter, digit, `_`, `.`, `/` or `-` before it.
  - Paths with a doubled slash altered: 2 -> 0. Real `1//0g…` tokens are still masked.
- **F6: the token in the query, and the refusal wording.**
  - `debug_token` sends the caller's token in `Authorization: Bearer`, which Graph accepts on graph.facebook.com.
    `input_token` stays a parameter, as documented.
  - The refusal now names both causes: an expired or revoked token, or Graph not letting the token inspect itself
    (an app token is needed).
  - Measure: request parameters `access_token,input_token` -> `input_token` plus the header. Refusal names the
    permission case: no -> yes.
- **F8: wording for an unknown provider.**
  - `voice_licence.vendor_sentence`: for an unknown or missing provider, the licence is "unconfirmed", not refused.
  - Measure: unknown provider read as refused, yes -> no.
- **F9: "Meta CMP" on the card.**
  - The card's AI line now reads "AI label sent with the post (each platform's AI-content label)".
  - Measure: "CMP" in src/telegram_bot.py 1 -> 0.

Tests added to `tests/test_qf34_compliance.py`:
- alternating good and failed reads;
- a server error;
- the header;
- 3 path cases;
- the unknown provider;
- no CMP.

Updated for the new wording or signature: the refusal wording, the main.py notice, and the stub that now takes
`headers`. All of them fail on round 1: 9 of the QF-34 tests, listed in the hand-back.
