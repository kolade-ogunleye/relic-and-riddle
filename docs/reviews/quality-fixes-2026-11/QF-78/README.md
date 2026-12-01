# QF-78: the narrator comes from voices.json, backed by the listening record

Finding (project review 2026-11-05; triage 2026-12-01, KEEP-RESCOPED):
- `ELEVENLABS_VOICE_ID` defaulted to the stock "Adam" voice (`src/config.py:272`, `.env.example:128`).
- `data/voice/voices.json` had no reader.
- No live check compared the configured voice with the designed narrator. A voice id the account lacks shipped the
  next Reel in the fallback voice, with only a log line (QF-77's probe, moved here).
- No run recorded which voice made its take, so narrator continuity could not be audited.
- The operator's paid blind listening (2026-11-07) existed only in the stale build `C:\tmp\qf-build-narrator`
  (bb94ffc8, review 2: NOT OK 4).

## Fix

- **Listening record, copied byte for byte, not re-made.** No voice audio was generated or bought for this row.
  - The record: `data/voice/listening.md`, `data/voice/listening-plan.json`, and `data/voice/listening/` (review,
    validation, manifest, blind key, receipts, profile, the nine takes and the approved 30 s sample).
  - The hashes match `queue\JOB-QF-78-listening.result.md`:
    - review `2264cc49…4fea`;
    - sample-B.wav `e2495a5f…698f`;
    - plan `dc35c322…728e`.
  - `.gitattributes` marks the receipts `-text`. Several were written with CRLF, and other receipts bind them by
    sha256 (profile, metadata receipt), so normalising their line endings would break the bindings.
  - `.gitignore` admits these takes only (the generated-audio patterns still apply everywhere else).
  - The audio is 11.8 MB in all.
- **Reader:** `src/narrator_manifest.py`.
  - The single `role: narrator` row of `voices.json` is the narrator. None, several, or a malformed id means no
    narrator; there is never a stock fallback.
  - `identity_problem` names the case: not in the manifest, an alternate, or empty.
  - `listening_problem` checks that the record still backs the narrator: the review and the approved sample match
    their recorded hashes, the review approves a narrator, and the chosen voice is the manifest's narrator.
- **Default:** `config.ELEVENLABS_VOICE_ID` is the set value, or, when it is unset or empty, the manifest's narrator.
  `.env.example` now leaves it empty.
- **`health --live` and a real run's pre-flight** (`check_live_credentials`, only when ElevenLabs is configured and
  the run is not a dry run) fail when:
  - the configured id is not in `voices.json`;
  - it is an alternate;
  - the record no longer backs the narrator.
- **Voice probe (QF-77's part):** `probe_live_services` asks `GET /v1/voices/{id}` (metadata, not billed) once the
  plan check passes.
  - 400/404 fails a real run's check and `health --live`. A dry run with no other voice fails too; a dry run that
    Azure would voice only notes it.
  - 401/403, a server error or no connection is a note ("not verified"), so a key without voice read access does not
    block production.
- **Per-run record:** `voice.json` gains `voice_id` through `main.voice_identity`: the ElevenLabs id, or the
  Azure/Edge voice name.

Production's voice is ElevenLabs only. The listening record says production's configured voice is the chosen narrator,
so it passes. Neither environment's `.env` was read or changed. Before relying on this, the operator should run
`python main.py health --live` once on dev and on production. A dev `.env` that sets another ElevenLabs id would now
fail `health --live` and real runs, though not dry runs.

## Measurements

`python docs/reviews/quality-fixes-2026-11/QF-78/measure.py <repo root>` runs in a fresh interpreter over an empty
application root, with stand-in requests: no `.env`, no network, no spend. `measurements_base.json` is base 1a29f7ac and
`measurements.json` is this commit.

| Metric | Base | This commit |
| --- | --- | --- |
| Default voice with the setting unset | `pNInz6obpgDQGcFmaJgB` (stock, not in voices.json) | `Lw3t0NVPjUgkx9YLkoH0` (manifest narrator) |
| `health --live` credentials with an id not in voices.json | passes | fails, names the manifest and the narrator |
| `health --live` credentials with the narrator | passes | passes |
| `health --live` services when ElevenLabs answers 404 for the voice | passes | fails ("no voice ... on this account (HTTP 404)") |
| Listening record: takes / scores / takes matching hash / sample matches / chosen voice | absent | 9 / 27 / 9 / yes / B = `Lw3t0NVPjUgkx9YLkoH0` |
| Mean warmth, pace, pronunciation (A / B / C) | - | 3.67, 4.33, 4.33 / **4.67, 4.67, 4.67** / 4.33, 4.33, 4.33 |
| A take's `voice.json` records its voice | no | yes |

Real-data check. No run record has carried a voice id until now:
- in the production sample (34 runs, read-only, hash-verified, pulled 2026-11-08), `voice.json` shows 33 elevenlabs and
  1 azure, with 0 voice ids;
- in the dev `output/` (34 `voice.json`), it shows 30 azure and 4 elevenlabs, with 0 voice ids.

Continuity is therefore auditable only from runs made after this commit. The listening record is the evidence that the
production narrator is the reviewed choice.

## Tests (each fails with the fix reverted)

`tests/test_qf78_narrator_identity.py`: 21 passed.
- With the whole fix reverted, the file cannot import `src.narrator_manifest`, so all 21 fail.
- With only the reader kept (config, ops, main and the listening record reverted), 13 fail. The 8 that pass are the
  reader's own cases, plus the dry-run case, which holds on the base by design.

The tests cover:
- the default comes from the role, not the file order, and is the manifest narrator for an unset, empty or blank
  setting;
- `health --live` fails on an id not in `voices.json` and on an alternate;
- the narrator passes and its voice is verified on the account;
- a 404 voice fails;
- a 401 is a note only;
- a dry run's pre-flight is unchanged;
- the listening record's hashes, nine takes, 27 scores and means hold;
- a changed review or narrator breaks the record and fails the pre-flight;
- `voice_identity` and its use in the `voice.json` write.

## Round 2 (2026-12-01, review O4 and Info)

- **Line endings (O4).** `-text` now covers only the four receipts that another receipt binds by sha256:
  `listening-plan.json`, `listening/review.json`, `listening/profile.json` and `listening/metadata-receipt.json`,
  plus the audio. `blind-key.json`, `capture-receipt.json`, `manifest.json` and `validation.json` are LF, and none of
  their hashes is recorded anywhere. Every bound file's sha256 and its binding receipts are unchanged, and
  `git check-attr` confirms the scope. `listening.md` was already LF in the committed blob, so no change was needed.
- **A start says it (Info).** The bot and the daemon each file one Needs-you item, "Narrator is not the reviewed
  voice" (key `narrator-identity`, replaced and never stacked), when ElevenLabs is configured and its voice is not
  the voices.json narrator. This covers dry runs too, because a dry run never checks the narrator. The item
  resolves when the setting is right again.
