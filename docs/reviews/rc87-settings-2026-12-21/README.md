# rc87 lane: the settings check mirrors the template logically (2026-12-21)

Operator, 21 Dec: "The procedure must add new parameters logically in .env.example in dev and mirror it in .env for
dev and prod." Branch `claude/rc87-settings`, base v1.0.0-rc86 (`0c5bb150`).

## Root cause (evidence)

`src/env_sync.py` (run by the daemon at every start, and by `scripts/env_reconcile.py`) had three faults:

1. **It saw only active template lines.** `names_and_values()` skips comment lines, so a setting the template showed
   commented out was never mirrored nor offered. Measured on `0c5bb150` (every `os.getenv` / `os.environ` /
   `_positive_minutes` read in `src/` and `main.py`, by the scanner of `tests/test_settings_inventory.py`): **55
   settings the code reads were only commented out** in `.env.example` (53 settings and 2 credentials),
   `FACEBOOK_CAROUSEL_DAYS` (`.env.example` line 405) among them. The guard that should have caught it,
   `test_every_setting_is_documented_in_the_env_example`, accepted the name anywhere in the file, a comment included.
2. **It appended at the end.** `apply()` wrote every missing setting under a dated comment at the end of `.env`,
   away from the settings it belongs with and without its explanation.
3. **It compared some values wrongly**, so a setting that changes nothing would have been "Yours to decide":
   at the code's defaults (empty `.env`), the plan listed 9 differing settings where only 2 really differ:
   `FOOTAGE_MAX_SHARE` (the template value kept its ` # Max 40%...` inline comment), `MONETISED_PLATFORMS`,
   `ENGAGEMENT_ASK_PLATFORMS`, `ELEVENLABS_FALLBACK_FORMAT_TIERS` (a set compared as an ordered list),
   `FB_TEXT_POST_DAYS` (the code lowercases `F1`), and `DEFAULT_TIMEZONE`, `SCHEDULE_DAILY_RUN_TIME` ("not exposed by
   the code under this name": `config.TIMEZONE`, `config.DAILY_RUN_TIME`).

A fourth, the other way round: `.env.example` still told the operator about `RR_CAPTION_WORD_ALONE`, which the code
has not read since captype c8 (`6580b40d` removed `config.CAPTION_WORD_ALONE`).

## What changed (file: what)

- `.env.example`: 38 settings active at the code's own default (each listed below), `FACEBOOK_CAROUSEL_DAYS=tue,wed,thu`
  active directly after `CAROUSEL_DAYS` with its comment rewritten (no longer "Unset (as here)"; says the settings
  check offers it where it narrows Facebook); the "uncomment to change them" header rewritten; the stale
  `RR_CAPTION_WORD_ALONE` block deleted; the hook-rule prose line no longer reads as a commented setting
  (`# HOOK_MAX_WORDS=12 ...`).
- `src/env_sync.py`: `template_entries()` (each setting's line and the comment block right above it); `placed()`
  writes a missing setting after the nearest earlier template setting the file has (or right after a commented-out
  line of its own name, without a second comment), in the template's order; only with neither does it go to the end
  under the dated header. Existing lines are kept byte for byte, the file's CRLF/LF is kept, the backup is kept.
  Values are compared as the code reads them (`config.env_value`), sets as sets, lists case-insensitively;
  `RUNNING_AS` resolves the settings the code keeps under another name or whose unset value means another setting's
  (`FACEBOOK_CAROUSEL_DAYS` unset = every `CAROUSEL_DAYS` day). `--include-changes [NAME ...]` takes only the named
  differing settings (all when none is named). "Yours to decide" now names the command with the settings and says
  "then restart: settings are read when the pipeline starts". Typing annotations modernised (ruff UP006/UP035 to 0).
- `src/config.py`: `env_value()` taken out of `read_env_file()` (same behaviour), so the check reads the template as
  start-up reads `.env`.
- `tests/test_settings_inventory.py`: every setting the code reads is an active template line, a credential, or in
  `NOT_ACTIVE` with its reason; every setting the template names (active or `# NAME=`) is one the code reads; the
  scanner now also sees `_positive_minutes("X", ...)`.
- `tests/test_rc87_settings_template.py` (new): development- and production-shaped made-up environments run through
  the real template and `src/config.py` in a fresh interpreter; placement, comment blocks, CRLF, fallback, credential
  blanks, inline comments, value comparison, `--include-changes NAME`.
- `tests/test_env_reconcile.py`: the apply test now pins the in-place result; `tests/test_rc86_carousel_platforms.py`
  R9 pins the active line after `CAROUSEL_DAYS`; `tests/made_up_env.py`: the stale name dropped.
- `docs/deployment.md` ("Changing a setting": a setting a release adds; the `FACEBOOK_CAROUSEL_DAYS` paragraph),
  `scripts/README.md` (`env_reconcile.py` row); `.github/ruff_baseline.json` lowered (3 rules of `src/env_sync.py`).

## The 55 settings that were only commented, and what was done with each

Activated with the code's default (37), so an environment without the line has it written in and runs the same:
`OPENAI_MODEL`, `CALLOUTS_ENABLED`, `FACE_PRIVACY_ENABLED`, `FACE_PRIVACY_SKIN_THRESHOLD`, `FACE_VERIFY_CLOUD`,
`FACE_VERIFY_CLOUD_AMBIGUOUS`, `BACKUP_ENABLED`, `BACKUP_TRANSPORT` (`sync-folder`, the default; the old comment showed
`onedrive-api` as an example), `ONEDRIVE_SCOPE`, `ONEDRIVE_BACKUP_PATH` (empty, the default), `BACKUP_SYNC_FOLDER_FALLBACK`,
`BACKUP_DATABASE_KEEP`, `BACKUP_SNAPSHOT_KEEP`, `RENDER_ENCODING_SLOTS`, `PICTURE_CASCADE`, `DETAIL_CROP_MIN_WIDTH`,
`TOPIC_MIN_AUTHORITATIVE_IMAGES`, `MUSEUM_OPENVERSE_ENABLED`, `MUSEUM_LOC_ENABLED`, `MUSEUM_ARTIC_ENABLED`, and the 17
`IMAGE_GEN_*` settings (`MODEL`, `API`, `CANDIDATES`, `MAX_CALLS_PER_RUN`, `MAX_RUNTIME_SHARE`, `MAX_LONGFORM`,
`LONGFORM_SECONDS`, `MIN_SHOT_SECONDS`, `REQUIRE_OCR`, `MIN_SHARPNESS`, `REFERENCE_MAX`, `REFERENCE_MIN_CONFIDENCE`,
`REMOTE_REFERENCES`, `IMAGE_SIZE`, `SHOW_MIN_SIDE`, `TIMEOUT`, `COST_USD`).

Activated with a decided value (1): `FACEBOOK_CAROUSEL_DAYS=tue,wed,thu` (the brief's step 1).

Credentials (2), left commented: `FLICKR_API_KEY`, `ONEDRIVE_CLIENT_ID` (a credential is never filled from the template).

Allow-listed in `tests/test_settings_inventory.py` `NOT_ACTIVE`, commented line kept (15):
- `RELIC_ENVIRONMENT`: production's launcher sets it, development runs without it; no one line fits both.
- `REALESRGAN_BIN`, `BACKUP_ONEDRIVE_DIR`, `BACKUP_SPOOL_DIR`, `BACKUP_KEY_FILE`, `ONEDRIVE_TOKEN_CACHE`,
  `BACKUP_STATUS_FILE`: a path whose default is the machine's own (app root or profile).
- `TELEGRAM_TOPIC_STUDIO`, `_NEEDS`, `_REVIEWS`, `_RUNS`, `_INFO`: forum topic ids of one Telegram group; each
  environment's bot has its own.
- `RR_PLATE_FORM`, `RR_CAPTION_REEL_MEASURE`, `PHOTO_LOAD_MEMO_MB`: measurement switches for evidence processes.

Also read but never written as a template line (allow-listed, 8): the launcher/supervisor/test-set `RELIC_APP_ROOT`,
`RELIC_DEPLOY_REQUEST`, `RELIC_DEPLOY_STATUS`, `RELIC_RELEASE_RECEIPT`, `RELIC_STOP_RECEIPT`, `RELIC_WORKER_ATTEMPT`,
`RELIC_IGNORE_ENV_FILE`, and the old name `BEAT_IMAGES_ALLOW_SHARE_ALIKE`.

## Measurements

- At the code's defaults (empty `.env`), the plan's "differ" list: before 9 names (5 compared wrongly, 2 not
  resolved, 2 real), after exactly `PAID_FALLBACK_LIGHT_MONTHLY_USD` (template 5, code 0) and `CLAUDE_BUDGET_MODEL`
  (template `claude-haiku-5-5`, code empty): spending settings the template recommends, declared in the test.
- Development-shaped made-up `.env` (the pre-rc87 template, `CAROUSEL_DAYS=tue,wed,thu`, LF): the start writes in all
  38 activated settings, each right after its old commented line; "Yours to decide" is empty; a second start says
  nothing; the fresh config reads `FACEBOOK_CAROUSEL_DAYS = ['tue', 'wed', 'thu']`.
- Production-shaped made-up `.env` (bare `KEY=value` lines, `CAROUSEL_DAYS` all seven, CRLF): 37 written in with
  their template comments, CRLF kept; "Yours to decide (1)": `FACEBOOK_CAROUSEL_DAYS: template tue,wed,thu · now
  mon,tue,wed,thu,fri,sat,sun` with `--apply --include-changes FACEBOOK_CAROUSEL_DAYS` and the restart; running that
  command writes it, with its comment, right after `CAROUSEL_DAYS`, and the next start reads `['tue', 'wed', 'thu']`.
- Fails before, passes after: the 14 new or changed tests were run against the `0c5bb150` tree (code and template as
  then) and all 14 failed; 16 others in those files passed there and here.

## Tests

Every touched test file and every test file that reads the template, `src/env_sync.py`, `read_env_file`,
`worker_environment` or the inventory (23 files), one file at a time with `-n 4`:
- local time zone: 824 passed, 0 failed (`test_env_file_not_read.py` and `test_operator_batch_2026_11_03.py` each
  failed once on an assertion of the old template, `BACKUP_TRANSPORT`'s made-up value and `# MUSEUM_LOC_ENABLED=true`;
  both fixed and re-run: 61 passed);
- `TZ=UTC0`: 824 passed, 0 failed (`test_qf73_topic_bank.py`, 99, run on its own after the per-file run's
  20-minute limit stopped it under load).
`src/config.py` is imported by the whole suite; its change is `env_value()` taken out of `read_env_file()` with the
same behaviour, which `tests/test_env_file_not_read.py` (37) covers. Lint: `python scripts/lint_ratchet.py check` OK
(baseline lowered for `src/env_sync.py`: E501 10 to 9, UP006 12 to 0, UP035 3 to 0).

## Deviations

- Beyond the brief: a missing setting whose own commented-out line is in `.env` goes right after that line without a
  second copy of the comment (environments copied from the old template have those lines), and
  `--include-changes` accepts names, so the bot's one command takes only the settings listed.
- Beyond the brief: the value comparison fixes (root cause 3) and the deleted stale `RR_CAPTION_WORD_ALONE` lines with
  a reverse guard; both are the same class (the template and the code disagreeing about a setting).

## Open risks

- A value written into `.env` at today's default stays there: if a later release changes that default, the
  environment keeps the old value until the operator changes it (the same as every active template line before).
- Real dev/prod `.env` files were not read (gates): the placement is proved on made-up files of both shapes, not on
  the real ones. A file with a UTF-8 byte-order mark would hide its first setting from the check (and from start-up,
  which reads it the same way); unchanged here.
- On production the first start after the install lists the 37 settings once ("Not in .env, already in effect" when
  the pipeline account cannot write `.env`); measured on the made-up files the message is 1,766 characters
  (development) and 2,156 (production), under Telegram's 4,096.

## Fix round 1 (review MERGE-AFTER-FIXES)

- **R1, `.env`'s access rules.** `apply()` wrote the backup as a new file and put the new `.env` in place with
  `os.replace` of a new temporary file: both had only the folder's inherited entries, so an explicit deny on `.env`
  (production's deny of read for the release deployer's account, play 54) was dropped, and a full copy of `.env`
  was left readable beside it. With `.env` write-denied in a writable folder, the backup and the temporary file
  were left at every start while the bot said nothing was changed. Now (`src/env_sync.replace_keeping_access`):
  on Windows the temporary file gets `.env`'s DACL before anything is written to it (a write `.env`'s DACL refuses
  fails there, before any secret is copied), then kernel32 `ReplaceFileW` puts it in place, keeping `.env`'s
  security, and renames the original, its DACL included, to the backup; elsewhere both take `.env`'s mode bits.
  Any failure deletes the temporary file and any backup this call made (opening a refused DACL first, as owner),
  and `.env` is as it was. Measured with the reviewer's scripts on made-up files:
  - `acl_check.py`: before the fix the deny entry was gone from `.env` and absent from the backup; after,
    `BUILTIN\Guests:(DENY)(R)` is on both `.env` and `.env.reconcile-<UTC>.bak`.
  - `ro_check.py` (`.env` read-only): before, `.env.reconcile-<UTC>.bak` and `.env.reconcile-tmp` were left;
    after, only `.env` and `.env.example`, `.env` unchanged, "This account cannot write .env, so nothing was
    changed".
  - `ro_folder_check.py` (folder and `.env` deny this account): files unchanged, as before.
- **A1.** A setting written in that used to follow another while unset (`FACEBOOK_CAROUSEL_DAYS` follows
  `CAROUSEL_DAYS`, `YOUTUBE_SHORTS_PRIVACY` follows `YOUTUBE_PRIVACY`: `env_sync.FOLLOWS`) is named in the "Added"
  message and the command's output: it no longer follows, change it too when you change the other.
- **A3.** `--include-changes NAME` for a setting that already matches says `--apply` writes it in with the others;
  a name that is no missing setting says nothing is taken.
- **A4.** A settings message over 4,000 characters (where the bot cuts) lists the long groups by name only, then the
  first 20 names and "and N more"; "Yours to decide" and its command are never cut.
- **A5.** The guard's credential exemption is the log masker's explicit list (`ops.SecretMasker.SECRET_NAMES`),
  not a name's ending; `ONEDRIVE_CLIENT_ID` (not a secret) is in `NOT_ACTIVE` with its reason.
- **A6.** The template's seven group headings are written `# --- ... ---`, which end a comment block; a test keeps
  any title-like line out of every setting's comment block.
- Fails before, passes after (the round-0 tip with the new tests): 8 failed (R1 deny and write-denied cases, the
  failing replace, A1, A3 twice, A4, A6).
- Tests after round 1, the reviewer's 24 files (the 23 above and `test_captype_c8_round2_2026_12_01.py`), one file
  at a time with `-n 4`: local 844 passed, 1 skipped, 0 failed; `TZ=UTC0` 844 passed, 1 skipped, 0 failed (the
  skip is the POSIX mode-bits test, which runs on CI's Linux runner). Lint: `lint_ratchet.py check` OK (baseline
  for `src/env_sync.py` E501 lowered to 6).

## Fix round 2 (re-review MERGE-AFTER-FIXES)

- **R2, the clean-up could expose `.env`.** Round 1 wrote the whole new `.env` into `.env.reconcile-tmp` before
  `ReplaceFileW`. When the replace failed and the delete was refused, the clean-up gave that file a NULL DACL
  (every account full control) and deleted it; when the delete still failed (another program holding the file),
  the file stayed with the secrets in it, readable by any account that can list the folder. The bot also called a
  sharing violation "cannot write .env". Now (`src/env_sync.py`):
  - the NULL DACL function is deleted; no code path changes a DACL except to copy `.env`'s onto the new, empty file;
  - after copying the DACL, the still-empty file is opened with `GENERIC_WRITE|DELETE` (`CreateFileW`, no sharing)
    and the data is written through that handle: a DACL that refuses delete fails there, before any byte;
  - `ReplaceFileW` is tried again after 0.1, 0.25, 0.5 and 1 s on a sharing or lock violation (32, 33);
  - on any failure each file the call made (the temporary file; the backup only while `.env` is in place) is
    truncated to zero bytes, then deleted (tried again for about a second); one that cannot be deleted stays empty
    with the rules it had (`.env`'s) and is named on the error (`left`), in the bot's message and in the command's;
  - a sharing violation is said as "Another program held the file, so nothing was changed; try again" (bot) and
    "Another program held the file; try again." (command, exit 1), not "cannot write .env";
  - a `ReplaceFileW` 1177 whose restore fails says `.env` is missing and its original is kept under the backup's
    name (reviewer advisory).
- Measured with the reviewer's scripts on made-up files (`null_dacl_check.py` needed a copy that watches the new
  clean-up, since the NULL DACL function it spied on no longer exists):

  | Scenario | Before (a362664b) | After |
  |---|---|---|
  | `null_dacl_check` (write, no delete) | data written; NULL DACL ("No permissions are set. All users have full control.") while it held `MADE_UP_SECRET_KEY=...B=2`; then deleted | refused at the delete check (WinError 5), nothing written; `.env.reconcile-tmp` left empty with `.env`'s `(R,W)` entry, named |
  | `null_dacl_check hold` | `.env.reconcile-tmp` left with the full content and a NULL DACL | left empty with `.env`'s `(R,W)` entry |
  | `null_dacl_sharing` (reader holds it) | WinError 32; `.env.reconcile-tmp` left with the full content and a NULL DACL | WinError 32 after four tries; left empty with `.env`'s `Guests:(DENY)(R)`; the bot says held |

- Tests: `test_a_file_this_account_may_write_but_not_delete_never_receives_the_data`,
  `test_a_file_another_program_holds_is_emptied_kept_with_envs_rules_and_said_as_held` (each watches every delete
  the module attempts: content empty, no NULL or Everyone-full DACL by `icacls`, on those files and on every file
  left), `test_a_file_held_for_a_moment_is_written_at_a_later_try`,
  `test_the_command_says_a_held_file_is_to_be_tried_again`. On a362664b all four fail: the first two on the
  watched file holding the data under "No permissions are set".
- Tests after round 2, the same 24 files one at a time with `-n 4`: local 848 passed, 1 skipped, 0 failed;
  `TZ=UTC0` 848 passed, 1 skipped, 0 failed. Lint: `lint_ratchet.py check` OK.

## Re-review advisories (fix round 2, MERGE)

- `docs/deployment.md` now says what a crash part way through the write leaves: `.env.reconcile-tmp` holding the
  new `.env`'s data under `.env`'s own rules, until the next write empties and deletes it.
- The temporary file is created exclusively (`O_CREAT|O_EXCL`, `_create_new`). One already there (a crash, or a
  file another account made first and so keeps owner rights over, its DACL included) is emptied and deleted
  through the clean-up (`_discard`) first; if it cannot be deleted, the write stops before any data, the file is
  named (`left`) and `.env` is unchanged. Tests:
  `test_a_temporary_file_already_beside_env_is_emptied_and_deleted_never_written_into` (fails on 596475b4: the
  planted file, by its file ID, became the new `.env`) and
  `test_a_temporary_file_beside_env_that_cannot_be_deleted_stops_the_write_before_any_data`.
  A leftover another program still holds is said as held (the bot's "try again"), not as an unknown error.
- Tests: `test_rc87_settings_template.py` and `test_env_reconcile.py`, `-n 4`: local 37 passed, 1 skipped;
  `TZ=UTC0` 37 passed, 1 skipped. Lint OK. The reviewer's sharing and hold scripts give the same result as
  above (the file left empty, with `.env`'s rules).

## Backlog (review A2)

A value written at today's default stays in `.env` when a later release changes that default. It matters most for
`IMAGE_GEN_COST_USD` (an unverified estimate: a corrected price would not reach either environment's budget
guard), `IMAGE_GEN_MODEL` and `OPENAI_MODEL`. Follow-up: the settings check flags a `.env` value that equals an
earlier template default the code has since changed.
