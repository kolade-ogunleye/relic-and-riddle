# Development and production deployment

The workstation checkout is development; the VM is production. Their private
configuration, Telegram identities, queues, approvals and usage ledgers are
independent. Never deploy dev's `.env` or database to production. Dev feature
flags remain unchanged; production retains its configured licensed providers and
existing caps. A dry run can still consume API credits.

Production runs only the formats in its `VIDEO_FORMATS` (default `reel`). The 16:9 documentary
stays out of it until `docs/documentary-rebuild.md`'s acceptance criteria are met and approved;
`YOUTUBE_SHORTS` is on unless an environment sets it to `false` (QF-83). A host whose `.env` does not set
`YOUTUBE_SHORTS` will post every approved Reel as a YouTube Short after a release that contains QF-83. The loop
bridge's FOLLOW is off (operator decision 2026-11-28, clean loop): `src/end_card.py` `LOOP_FOLLOW_ON` is `False`, so
a host `.env` that still says `LOOP_FOLLOW_OVERLAY=true` does not draw it (the setting can only turn it off). This
repository never edits production's `.env`: check these settings there with the operator before that release.

## Responsibility and runtime

The lab repository owns managed identities, host authorization/ACLs, OS/GPU
exposure, security telemetry and whole-VM recovery. Its operating procedure is
`docs/CONTENT_VM_TASK_IDENTITY.md`. Application changes do not modify those controls.
This repository owns application launchers, workload task definitions, deployment,
the CLI/API contract, backup format, provider behavior,
Telegram UX and content acceptance checks. See [reconciliation](deployment-reconciliation.md).

The lab's managed deployment passed no-login reboot acceptance on 2026-10-22 UTC.
Its pipeline task uses `LAB\rr-pipeline$`; backup uses `LAB\rr-backup$`. Both
have the `-Unattended` task suffix. The original interactive tasks remain disabled;
retirement uses approved host administration. Old production task/account installers have
been removed from the application release. `scripts/windows_runtime.ps1` manages
development only and refuses production actions. Its task runs headless (Windows
Script Host starts the launcher hidden), so Start opens no terminal window or tab;
output is in `logs/runtime-Development.*.log`.

A manual `python main.py bot` or `python main.py daemon` checks that the token is this environment's own bot
(`src/bot_identity.py`) and exits 2 before any Telegram request otherwise. On the production VM, set
`$env:RELIC_ENVIRONMENT='production'` in that shell first; the managed launchers already set it.

The external launcher supervises Windows process ownership, stop requests and
exit status. The [application service contract](runtime-contract.md) supplies
explicit-path pipeline and backup operations. The pipeline never receives backup
custody and does not schedule API cycles. The separate backup task owns those.
Current deployed adapters remain compatible until a lab-controlled promotion.

## Application release workflow

1. Reconcile code/tests against the published application branch. Keep content
   metadata changes separate from the release and preserve dirty operator work.
2. Run the offline suite and focused runtime-contract tests. Build a source
   artifact from a committed revision, including dependency pins, but excluding
   `.env`, private media, databases, caches, usage records and credentials.
3. Publish the reviewed branch and immutable artifact/checksum to origin. A
   branch push is not a production activation or a claim of a merged release.
4. Have lab deployment promote the approved artifact and manifest through its
   controlled idle-stop/start procedure. Preserve its identity/ACL/process
   supervision controls. Do not replace the running tree during generation,
   publication or backup transfer. Preserve production-only data modifications.
5. Install the pinned dependencies using the release's virtual environment. Keep
   FFmpeg 8.1 until the 9.0.2 encoded-audio compatibility problem is resolved.
6. Execute [focused application probes](production-probe-handoff.md) under the
   pipeline identity. Test backup API/cycle/restore under the backup identity.
   Ordinary-user SSH checks cannot substitute for managed-account acceptance.
7. After Telegram defects are addressed, run end-to-end content validation and
   human approval. Archive validation runs before explicit live activation,
   retaining paid usage, publication IDs, unknown outcomes and provenance.

Production posts live: the operator activated it on 2026-10-25, so the launcher runs
`daemon` with no dry-run flag and every run is a posting candidate (approval still
decides). Development's bot-started runs stay dry runs (`BOT_RUNS_DRY`). The Telegram
dashboard masthead names the mode the running process uses: 📡 LIVE posting or 🧪 dry run.
This runbook does not implement an automatic merge/deploy pipeline.

### Script library (step-1 work carried between environments)

`data/script_library/<topic>/` holds a fact sheet and, where one exists, a script that
passed the fact check against exactly that sheet (`source.json` names the run). It
ships with a release so production need not pay again for research and scripts
development already made (2026-10-27). Voice, music and clips are never carried:
production voices with ElevenLabs itself. Rules:

- A fact sheet is copied in only where the topic has none; an environment's own
  sheet is never overwritten. A sheet over 60 days old is researched again, as any is.
- A library script is used only when the topic comes up in that environment's own
  queue, its fact sheet is the same research, and it passes today's checks. Human
  review still decides. No approvals, runs or usage records are carried.
- Export: `python scripts/export_script_library.py TOPIC ...` (an existing entry is
  kept unless `--replace`). `tests/test_script_library.py` refuses a release whose
  entries no longer match their research or today's checks.
- Starting afresh: `main.py run|test --fresh-from facts|script|voice|music|clips`
  remakes that step and every later one; `--reuse-from RUN` reuses what an earlier
  run of the same topic made and passed. In Telegram: `/render fresh script`,
  `/render reuse 12`.

## Release notes

- **OpenAI, second in line behind Claude (rc104).** Installing it does not move OpenAI in the line. A host whose
  `.env` already has `OPENAI_FALLBACK=true` (rc-openai's last tier) keeps the last tier: OpenAI is asked only when
  Gemini and the Claude fallback both failed, `OPENAI_MODEL` answers every such call, and the day's brake and the
  rests after a failure do not count before it is switched on. On such a host these things differ from rc103, and
  nothing else:
  1. OpenAI no longer takes every call in the last position. A call with a picture in it, a task whose limits were
     set on Gemini's answers, a task that searches the web and any task that is not on its list of text tasks
     (`src/openai_tier.py`, `ALLOWED` and `LAST_TIER_ONLY`) end with the error of the tiers before it.
  2. Before sending each request, the pipeline reserves its maximum estimated cost against
     `OPENAI_MONTHLY_BUDGET_USD`. It counts requests already in progress. If the reservation does not fit or
     cannot be recorded, the request stops. The OpenAI page warns when the cap cannot cover a large request.
     A valid usage report replaces the reservation with the actual charge in one transaction. Missing or
     inconsistent usage leaves the full amount reserved. On expiry that amount counts as a charge against
     the same job. A comparison or evaluation also counts its own pending requests against its agreed limit.
     Changing the selected models or prices requires a new confirmation.
  3. An `OPENAI_MODEL` that `src/openai_llm.PRICES` has no price for is not asked; rc103 asked it and counted the
     dearest price.
  4. A job's own stop (a cancel, its limit of money or time) is asked before an OpenAI request, as before a Claude
     or Gemini one.
  5. A script that any OpenAI model wrote is not checked by OpenAI; rc103 looked at `OPENAI_MODEL` only.
  6. Without effect on a run: the last failure is kept for the OpenAI page, the page and its switch exist, and a
     measurement the operator starts on the development bot may ask OpenAI inside a limit of its own.

  It stands second (Claude, OpenAI,
  free Gemini, billed Gemini, for text tasks while Claude first is on and Claude is out) only after the operator
  confirmed the question on its page: `/claude openai on`, which shows the models, their list prices, the cap and
  the brake, then asks. That question is refused, with the reason on the page, until a writer comparison that
  passed is recorded on the same machine for the models that would write
  (`data/evals/openai_compare/<UTC>/pass_mark.json`, written by `/claude openai compare` on the development bot;
  `data/evals/` is not in the repository, so for production the comparison's folder is copied there by hand, read
  only: it is evidence, not a setting). `/claude openai off` stops every call of a run; `/claude openai last` goes
  back to the last tier only. The settings, each in that host's own `.env` and read at the next start:

  | Setting | Default | What it is |
  | --- | --- | --- |
  | `OPENAI_FALLBACK` | `false` | allows OpenAI at all; alone it gives the last tier only |
  | `OPENAI_API_KEY` | none | the key; never logged |
  | `OPENAI_MONTHLY_BUDGET_USD` | `0` | dollars a calendar month (UTC), counted at the list prices; 0 means never call |
  | `OPENAI_DAILY_BRAKE_USD` | `5` | dollars a day, counted only once OpenAI is switched on; the bot's own setting (`/claude openai brake N`, 2 to 50) goes before it |
  | `OPENAI_MODEL` | `gpt-6.2-astra` | writes and checks facts; the only model asked while OpenAI is not switched on |
  | `OPENAI_MID_MODEL` | `gpt-6.2-sol` | ideas and the post reader, once switched on |
  | `OPENAI_LIGHT_MODEL` | `gpt-6.1-terra` | small tasks, a script's copy edit and shortening, once switched on |

  An unpriced model keeps OpenAI off. The confirmation covers the three selected models,
  their rates, the deployment environment, the monthly cap and the daily brake. Only the
  latest question can be answered. It expires after five minutes. Dismissing the question
  or changing the switch invalidates it. Changing any of the three model names requires
  fresh confirmation for OpenAI to take second place. A later failed writer comparison
  returns it to last place until a new comparison passes. A comparison folder must name
  a valid UTC date and time, for example `20261229T000000Z`.

  Each reservation includes the highest applicable input rate, including cache writes,
  and the full output allowance. A completed response with missing or invalid usage
  retains its reservation. A damaged reservation blocks new requests and the page reports
  that remaining capacity is unknown. The measurements (`/claude openai compare`, `pictures`,
  `facts`, `checker`) run on the development bot only. The price of an OpenAI web search
  in `facts` is unverified, as stated on the confirmation page.
- **Telegram review safety (TG G1).** A post is now checked against the posting
  copy its review card showed, by a digest recorded with that copy. At the first
  start after the upgrade, a one-time migration stamps the digest on approvals
  recorded before it existed, but only where the record proves the copy is the
  one approved: the approved card still matches every file and the payload, and
  the copy recomputed from that payload is the stored copy word for word. Any
  other approved or booked run (and one whose Facebook carousel was never on its
  card's proof) is held at posting: "it was approved before this check existed".
  What works is said where it is shown: a held Reel booking, or a finished dry
  run not yet posted (it is no longer offered Post for real), offers ♻️ Make a
  new version, which comes back for review; once the Reel is live, its later
  steps (Facebook captions and cover, the Short and its thumbnail, the
  carousel) say they are not done here (do them on the platform, or leave
  them). The settings key `migration:review-copy-digest` records the runs
  stamped and held.
- Sending a review made before the upgrade again (Resend, Edit text, or the clean
  chat's first-start move of the waiting reviews) re-encodes its review video once
  (it has no proxy record yet). This runs in the background while the bot stays
  usable; a failure says so, with Open it again.

- **A YouTube Short's cover is set by itself (rc99).** A few minutes after a Short is out the bot gives it its episode's
  cover, with up to three more tries; a private copy gets it early. Only Shorts published after this version first
  started; the ▶️ YouTube thumbnail button on Posting is for the older ones, and for a Short whose link you gave
  yourself. A cover you set by hand in YouTube Studio before the bot's first success is replaced by the bot's; one set
  after it stays. "Not set yet" means that YouTube is still processing the video.
- **YouTube Shorts, private first (rc90; `SHORTS_PRIVATE_FIRST`, off by default).** YouTube limits how many videos
  Upload-Post's customers upload together each day. The limit resets at midnight Pacific Time (08:00 UTC in winter,
  07:00 UTC in summer) and is used up during the day, so a Short uploaded at its Reel's slot was refused. With the
  switch on, the Short of each Reel booked within 48 hours is uploaded as a private video from 15 minutes after the
  reset (for four hours), and that same video is made public once its Reel has posted (`src/short_upload.py`).
  - Turning it on is the operator's decision: set `SHORTS_PRIVATE_FIRST=true` in that environment's `.env` and
    restart. Watch the first Short: Posting says "private on YouTube" before its slot; after it, check on YouTube
    that it is public with its captions, and in YouTube Studio that its AI label ("Altered content") says Yes.
  - Nothing public is ever sent twice: every upload is private, only one copy of an episode can be made public, and
    only a read of our own channel says that it is. A spare private copy is named on the episode's Posting page;
    delete it in YouTube Studio if you like. The bot deletes no video.
  - Whose Short a Reel's is, is written when its slot is claimed. A Reel that posted with the switch off keeps the
    public way for its Short after the switch is turned on.
  - When YouTube does not show the private copy, nothing more is uploaded until you answered 🔎 Check YouTube Short.
  - A private upload that was refused is repeated by itself in the next window. A refusal that is not the daily limit
    is said at once with its reason: put the cause right (reconnect YouTube at Upload-Post, say), then tap Post Short
    now, or leave it to the next night. The rule of 2026-12-19 (a public
    Short is never re-sent on Upload-Post's word) still holds for every public upload and every earlier record.
  - Turned off again, or rolled back to an earlier release: Shorts go up in public at the slot as before, and private
    copies stay private. One already being made public is finished while this release runs. **Before a rollback**, let
    any Short that says "not public yet" or "YouTube has not confirmed it yet" finish, or look in YouTube Studio: an
    earlier release does not know that copy, and its Post Short now would upload another. Back on this release, a copy
    stops for good when an earlier release posted its own; if both are public you are told.
  - **Do not switch, roll back or upgrade while a Short is uploading.** `scripts/release_gate.py` sees a private
    upload, not a public one: with the switch off, wait until the slot's receipt names the Short.
  - **After changing the switch, restart straight away**, and post nothing from the command line until the restart is
    done: two programs that read the switch differently can each make a Short public.
  - **Before switching it off**, check in YouTube Studio that the copies still waiting are private. With the switch off,
    nothing is uploaded for an episode whose waiting copy does not read as private; if YouTube does not show it, 🔎 Check
    YouTube Short asks you first. A spare copy you deleted does not matter.
  - Known limits. A spare copy you made public by hand, while YouTube does not show it and the switch is off, is not
    noticed, and the Short goes up a second time.
  - An unusable Upload-Post address in the settings reads as a Short of unknown outcome, though nothing was sent.
  - `scripts/release_gate.py` counts a Short being uploaded or made public as busy (at most 6 hours), so an install,
    and the automatic rollback of one that fails, does not start in the middle of it.

## Recovery and rollback

Before promotion, preserve the prior app artifact and take a verified backup.
Reinstall the previous artifact through lab automation if code rollback is needed.
A code rollback does not require restoring an old database: doing that can erase
paid usage and replay publication. Reconcile uncertain uploads before any state
restoration. Keep only one production bot poller active.
After a rollback from rc89 to rc88, dismiss any open item that says a run or a new version waits for Wikimedia, and
requeue the topics Queue shows as "its last run is over": rc88 does not know a run that waited.

**Faces are no longer blurred (rc91).** Photos are shown as their source published them (`docs/privacy.md`).

- The settings `FACE_PRIVACY_ENABLED`, `FACE_PRIVACY_SKIN_THRESHOLD`, `FACE_VERIFY_CLOUD`,
  `FACE_VERIFY_CLOUD_AMBIGUOUS` and `FACE_THOROUGH_CHECK` are read by nothing. Lines left in `.env` do no harm.
- Leave `cache/privacy` where it is: runs and booked carousels made by rc90 or earlier show its copies.
  `python -m src.retention --caches` lists what nothing uses any more.
- A run made earlier and resumed or rendered again shows its photos unblurred, except in an AI motion clip already
  paid for, which is used again as it is.
  A paid AI illustration drawn from a blurred photo is bought again when such a run is resumed: up to about $1.12
  for one run (eight calls). Finish or close paid runs in progress before the install.
- Before a rollback to rc90 or rc89 keep `tools/yunet.onnx` on the host: their release check and blur need it. They
  blur faces again in what they make. Resuming there a run made by rc91 can buy its motion clip again (one clip).
  `FACE_PRIVACY_ENABLED=false` in `.env` avoids both; rc91 ignores it, so it can be set before the install.

**No share-alike photos in new videos (rc92).** The rule is in the code (`credits.retired_licence`).
`IMAGES_ALLOW_SHARE_ALIKE` is no longer read, so a line for it in production's `.env` does nothing and may stay. A
rollback to an older release reads it again.

**Share-alike posts and a rollback from rc92.** rc92 changed the sentence a post with a CC BY-SA picture carries: it offers
our edit of the pictures, no longer the whole video with its sound. rc91 and rc89 know only the earlier sentence. After a
rollback to either, a post approved on rc92 that uses such a picture is refused at its slot ("a licence credit is
missing"), and Posting offers a new version. Nothing wrong is posted. Posts without such a picture, and posts approved
before rc92, go out as before.

- Before the rollback, list what is booked and would be refused. It only reads:

  ```powershell
  .\.venv\Scripts\python.exe main.py credits-pages share-alike
  ```

- Then choose for each one: post it from Posting before the rollback, or cancel its booking and let the older release make
  a new version (**Make a new version**, a full run with its costs). Do not edit a caption back to the earlier sentence.
- Coming back to rc92 needs nothing: a booking that is still there and was not refused posts as approved. One that was
  refused stays blocked until **Book again** on Posting.

**Before a rollback from rc92 to rc91 or earlier (planned topics).** Drop the 44 topics rc92 added first: on Queue,
**Drop** each one that is still queued. They stay in the database, and an older release ignores their planned days and
does not have their photo searches: it would make the topic of 22 February on any day. A Drop can be undone after the
upgrade. An episode of one of them that is already booked keeps its day and posts there.

After a rollback from rc92 to rc91 or rc89, post rc92's episodes as they are and do not render them again there: the
covers' profile-grid file is 3:4 since rc92, and the older quality audit, which runs at a render, takes only a square one.

After a rollback from rc91 to rc89, Story images are back for the episodes rc89 or rc90 made. The Story bookings rc91
cancelled stay cancelled by themselves, but **Book again** or **Retry Reel** on such an episode books its Stories
again, 45 minutes after the Reel: cancel them on Posting (**Cancel Stories booking**) when they should not go out. An
episode rc91 made has no Story pictures and posts without them; its **Re-render** stops at the Story step on rc89, so
use **New version** there.

**A rollback from rc93 (own times).** An earlier release posts a Reel once, at the operator's own time. A carousel booked at
an own time posts once too, but at the carousel plan's slot: that release does not know own times. A carousel booked without
the free day between sensitive topics waits for that day again. Before the rollback, look at Posting for "your own time".

**Before a rollback from rc92 to rc91 or earlier (film clips).** Those releases call every film clip real film and draw no
word on it, so a clip that is not recorded as real is kept from them:

- A clip approved or uploaded on rc92 is left out there; its log says "its rights record is for different bytes". That is
  meant: do not repair the checksum. A clip recorded as real film is used.
- A hand-cut clip still waiting on a film sheet can only be dropped there. Leave it: it is offered again after the upgrade.
- A film the search found on rc92 and that nobody decided looks as it always did there. Decide it before the rollback, or
  leave its sheet alone.
- A finished Reel keeps its word: it is part of the video. Do not **Re-render** or order a **New version** of such an episode there: the
  new version is made without the clip.
- Clips approved before rc92 are used there as before, without a word. If one of them is a reconstruction, move its files
  out of `assets/<topic>/footage` first.

[Backup and restore](backup.md) documents encrypted snapshots, independent key
custody and isolated drills. The managed service uses the custom OneDrive API
folder, protected spool and separate encrypted cache. Desktop sync fallback is
disabled while signed out. Whole-VM recovery is a distinct lab responsibility.

## Evidence and remaining acceptance

The lab runbook records Session 0 NVENC/API checks, the no-login reboot, fresh
cloud snapshot `production-20261022T014910Z-5f996e76f628`, and isolated restoration
of 429 files with SQLite integrity confirmed. It also records independent host
watch/telemetry checks; those are infrastructure evidence, not app quality tests.

The earlier application snapshot `production-20261021T201035Z-7b9467ab94e1` also
passed downloaded SHA-256 and cloud restore. Reports remain under the isolated
recovery-drill directory, outside the active checkout. Independent recovery-key
custody is documented in the backup runbook; key values are never released.

The previous approved Kailasa VM dry run passed NVENC, DirectML inference,
quality audit and release checks under the old operator context. The managed
identity subsequently passed depth, native Speech and NVENC checks; Vulkan
upscaling failed. See [the acceptance record](runtime-acceptance.md). The
Derinkuyu image pool, actual configured-provider generation, Telegram defects and
human acceptance are separate gates. See the reconciliation register for status.

## Dependency audit exceptions

CI's dependency audit (`pip_audit --strict`, shard 1) fails on any advisory. An advisory with no fixed release that
this code cannot reach may be excepted in `.github/audit_exceptions.json`: one advisory id, one package at one exact
version, a reason and an end date. `scripts/audit_exceptions.py` applies it only while the lock pins that version and
the date has not passed; otherwise the audit step fails until the exception is reviewed or removed, and
`tests/test_rc87_audit_exceptions.py` fails once the lock moves past the excepted version.

- `GHSA-rr9w-vmjp-9cg9` (CVE-2026-137940), Pillow 13.0.0, until 2027-01-31, approved by the operator on 2026-12-22:
  an integer divide in Pillow's image-math module can crash a process on a crafted image. No Pillow release had the
  fix; nothing in this repository or its installed packages calls that module, and the test above fails if any code
  here names it. Remove the exception when a fixed Pillow is locked. Production's weekly maintenance audit may list
  the advisory until then.

## Windows CI (production's conditions)

The `windows` job of `.github/workflows/tests.yml` runs the full test collection
on `windows-latest` as `WINDOWS_SHARDS` parallel jobs. Each job collects the whole
suite and runs the units `scripts/ci_shards.py` plans for it, using Windows' own
timings and skip baselines in `.github/ci_shard_timings_windows.json`. The `test`
check then proves that the Windows shards ran every collected test exactly once
and skipped no more than that baseline, as it does for the Linux shards. The lint
gate lets both skip baselines shrink only. Shard 1 also runs the link cases as an
administrator (below), the launcher adapter's tests and the Pester suites under
pwsh and Windows PowerShell 5.1. The workflow's token can only read the
repository (`permissions: contents: read`), and no checkout keeps it
(`persist-credentials: false`).

This job runs the full suite under the in-window check's conditions, in a tree
with production's mix of line endings. Installs check less, and in other trees. From
rc80, an install runs `release_check`'s pinned tests (`scripts/release_check.py`,
`TESTS_STEP_DROPS`), not the full suite. The deployer's check beside production
runs in a fresh `git worktree add` tree
(`Invoke-ContentReleaseDeployer.ps1`, line 211), which is all LF, so the CRLF mix
applies to this check only.

Windows skips beyond Linux's: five `tests/test_real_state_guard.py` cases skip
because Redirection Guard refuses the junction they make ("this session cannot
follow a link it made"), as on the VM. The `[symlink]` case of
`test_s1_a_run_folder_that_is_a_link_is_never_cleaned_through` skips because an
account that is no administrator cannot make a symbolic link, as on the VM. The
rest are the same missing-data skips as on Linux. Shard 1 runs those six cases
again as the runner's administrator, with the guard on. The guard trusts an
administrator's junction, as it trusts one the operator makes in an elevated
session on the VM. Each of the six must run and pass. Any skip fails the step.
Their results are kept apart from the exactly-once proof. Until rc81's
`src/retention.py` fix lands, the job fails on the same retention junction cases
that stopped rc80's release check on the VM.

Planning: with `-n 4` a shard's wall time is about its load divided by four, but
never less than its longest unit, which one worker runs alone. `plan` places each
unit where that cost rises least. The `brand_system_r4` group's tests share one
session render, and each test's row holds the render or the wait for it, so the
group's longest row is its wall time. Windows shard 1 carries a fixed 420 seconds
(`WINDOWS_RESERVE`) for its link cases, launcher tests and Pester steps.
`--dist worksteal` gives each worker one run of the shard's tests in order and
steals only from a run's end, so the Windows plan (`--worksteal-order`) puts the
shard's four heaviest tests at the head of the four workers' runs. They start at
once on different workers. Before this (run 50467970418), the Linux shards took
16 to 30 minutes and the Windows shards 19 to 36 minutes. Shard 1 took 44
minutes, because its 910 and 861 second tests ran one after the other on one
worker. `--dist load` with the heaviest tests first was tried and was slower: the
Windows shards ran 1.2 to 2.5 times their load divided by four (run 50477689278).
With this plan the Windows shards took at most 34.5 minutes and the Linux shards
at most 32.1 (run 50486762476). `worksteal_order` copies xdist's split
arithmetic and relies on pytest keeping the order of its arguments. A change in
either only costs time, never coverage, because verify still checks every unit.
This fragility is accepted: re-measure the shards after an xdist or pytest
upgrade.

What the job reproduces from production. The VM's settings were read from the VM
on 2026-12-19 (daily user's session, read-only):

- Python 3.11.9, run from a `.venv`, so `sys.executable` is the venv launcher.
- Production's line endings. Its tree was checked out with CRLF before
  `.gitattributes` made every text file LF (7573960b, 2026-10-24), and git rewrites
  a file only when its content changes. So the text files unchanged since that
  commit's parent are still CRLF there (68 today, including six `src/` modules
  and three launcher libraries), and the rest are LF.
  `.github/windows-ci/production_crlf.py` names exactly those files and has git
  write them CRLF through the clone's own `.git/info/attributes`, so `git status`
  stays clean. A first run made every text file CRLF (run 50457059412). It found
  one CRLF-sensitive check, the font licence hash (fixed). Its other CRLF failures
  were tests that assert bytes git writes LF in production's tree too.
- The application in a real folder, `C:\Users\rrci.LAB\relic-and-riddle`, a copy
  of the checkout and not a link, so `src.config.BASE_DIR` is that path. The job
  checks this before the suite. The VM's profile is `C:\Users\<user>.LAB` (a dot,
  no space), and its `output\` and `cache\` are real folders. The CI folder
  matches that name rather than adding a space, because the job's own commands
  and `TEMP` name it. `TEMP` is under the same folder.
- An account that is no administrator, with Redirection Guard (WinError 448)
  enforced. The collection and the suite run as a Basic User
  (`.github/windows-ci/as_basic_user.py`: `runas /trustlevel:0x20000`, so
  `BUILTIN\Administrators` is deny-only in the token). A `.pth` file in the venv
  loads `.github/windows-ci/rr_redirection_guard.py` into every interpreter, also
  one started with `-I` or with its own `PYTHONPATH`. With `RR_REDIRECTION_GUARD=1`
  it turns on `ProcessRedirectionTrustPolicy`, reads it back and stops the process
  if it is off. As a pytest plugin it checks again in every xdist worker. A path
  through a junction that such an account made is then refused, as on the VM
  (rc80's release check). The job checks, before the suite, that the Basic User is
  deny-only, that an `-I` interpreter has the guard and that the guard refuses a
  junction. Developer Mode is off (the VM has no `AllowDevelopmentWithoutDevLicense`
  value), so the Basic User cannot make a symbolic link either. The runner's
  image allows it, and pytest's own `pytest-current` link then failed every shard
  at exit with WinError 448 (run 50463810401).
- The VM's system time zone, UTC, and `DEFAULT_TIMEZONE=America/Edmonton`, the
  operator's zone, which production takes from its settings alone. `TZ` stays
  unset, because the Windows C runtime cannot parse an IANA name. The suite never
  reads `.env`, so the job sets `DEFAULT_TIMEZONE` in the environment. Tests that
  assumed the operator shares the audience's zone now say so.
- UTF-8 mode off (`PYTHONUTF8` is not set on the VM), no `PYTHONIOENCODING` and
  code page 1252 (the VM's ANSI code page; its OEM code page is 437), so a
  redirected stdout starts as cp1252. A process that imports `src.config` (the
  bot, the daemon, the release check and every pytest session, through
  `tests/conftest.py`) then switches its stdout and stderr to UTF-8, on the VM
  as here.
- Long paths off (`LongPathsEnabled=0` on the VM).
- A code tree that is read-only to the test run. The job adds a deny-write ACE
  for the runner's account, sets `PYTHONDONTWRITEBYTECODE=1` and passes
  `-p no:cacheprovider`, as `Invoke-ContentReleaseVerification` does. The
  runtime's own folders (`cache/`, `output/`, `logs/`) stay writable, as they
  are to the pipeline account. The deny entry is set through .NET, because
  `icacls /deny` adds SYNCHRONIZE and then refuses every open.
- FFmpeg 8.1 (BtbN win64 GPL build from the Linux build's release), MSYS2
  FriBiDi 1.0.18 for raqm, the YuNet model and the map data, each pinned by
  SHA-256.

What it cannot reproduce:

- The gMSA identities (`LAB\rr-pipeline$`, `LAB\rr-backup$`, `LAB\rr-deploy$`),
  their ACLs and profiles, Session 0 and the scheduled-task launcher. The Basic
  User has the runner's own user SID, so git sees it as the checkout's owner, and
  it keeps that account's privileges that are not tied to the Administrators
  group. The deny ACE covers writes only.
- Redirection Guard outside Python. The guard is set per process, and the job
  sets it in Python processes only. The launcher adapter's tests and the Pester
  suites run as the runner's administrator without it. This is accepted (r3
  review L2).
- The domain, Wazuh and the lab's network policy.
- A CRLF file that production changed by hand. The mix is modelled from git
  history, not read from the VM.
- The VM's six logical processors, its GPU (NVENC, DirectML, Vulkan) and its disk
  space.
- A serial run. The job uses `-n 4` with xdist, while the launcher runs pytest
  serially.
- Production's `.env` (the job uses `tests/made_up_env.py`), its database and
  its usage records.

## Promoting a release (application-owned procedure)

With the lab handoff complete (lab PR #60), release promotion is the application's procedure.
`deployment/windows/Promote-ContentRelease.ps1` runs once, elevated, on the VM and performs the
idle stop/start: it refuses while a run is producing, stops the pipeline through its launcher's
stop file, waits for the operator's SSH session to update the tree (`ready <commit>` in the flag named by
`-HandoffFlag`, the SSH profile's
`<operator-home>\relic-promote.flag`), restarts the managed task, retires the disabled
legacy tasks after exporting their definitions (`-KeepLegacyTasks` leaves them registered and disabled
instead), and runs the focused probe under
`LAB\rr-pipeline$` (`-PaidVoice` adds one short licensed voice sample per provider). During
the wait the SSH session runs **the release's own** `Update-ContentReleaseTree.ps1 -Commit <tag>` (below, "Which copy
of the update script"):
it checks out the release, installs its hashed `requirements.lock` offline from the staged wheels
(`--require-hashes --no-deps --only-binary=:all: --no-index`; a missing or mismatched wheel stops the update, there is
no PyPI fallback, QF-76), places
`tools/models/realesrgan_x4plus.onnx` (verified SHA-256, see [upscaler](upscaler.md)), runs the
release check (below; not the whole suite) and writes `ready <commit>`; on any failure it returns to the previous
commit and signals that one. Stage beforehand in `<operator-home>\relic-stage`: the release git
bundle (fetched into `refs/remotes/stage/release`, which does not touch the running tree), the
model and the wheels the release adds or changes (on the workstation: `pip download --require-hashes --no-deps
--only-binary=:all: --platform win_amd64 --python-version 3.11 -d wheels -r requirements.lock`), so the stopped
window is short. Wheels a release adds, named here so its staging list carries them (a missing one stops the update
and rolls it back):

| Added by | Wheel | Notes |
| --- | --- | --- |
| rc-openai (the OpenAI model tier) | `openai-3.58.0-py3-none-any.whl` | pure Python; its dependencies were already locked. The tier stays off until `OPENAI_FALLBACK`, `OPENAI_API_KEY` and `OPENAI_MONTHLY_BUDGET_USD` are set in that host's own `.env` |

**Which copy of the update script.** Run the copy of `Update-ContentReleaseTree.ps1` from the commit being
installed, refreshed into `<operator-home>\relic-stage\scripts` before the window. Every older copy on the VM (the
running tree's `deployment\windows`, `<operator-home>\relic-release`, an earlier `relic-stage\scripts`) runs the whole
suite instead of the release check: about 7.5 hours with production stopped, past `Promote-ContentRelease.ps1`'s
wait, with the disk risk of 17 Dec. Checking the release out part-way through does not help: PowerShell keeps the
copy it started. Before production is stopped, with the release already fetched into the tree (the staged bundle):

```powershell
$commit = '<release commit or tag>'
New-Item -ItemType Directory -Force "$HOME\relic-stage\scripts" | Out-Null
git -C "$HOME\relic-and-riddle" show "${commit}:deployment/windows/Update-ContentReleaseTree.ps1" |
    Set-Content -Encoding ASCII "$HOME\relic-stage\scripts\Update-ContentReleaseTree.ps1"
Select-String -Quiet release_check "$HOME\relic-stage\scripts\Update-ContentReleaseTree.ps1"   # must print True
& "$HOME\relic-stage\scripts\Update-ContentReleaseTree.ps1" -Commit $commit -VerifyOnly       # must end "Ready: ..."
```

Do not stop production unless both say so. In the window run
`& "$HOME\relic-stage\scripts\Update-ContentReleaseTree.ps1" -Commit $commit`. The script makes the same check
itself: except with `-Rollback`, it refuses (changing nothing and signalling the previous commit) unless it is the
target commit's own copy and that commit has `scripts/release_check.py`. A copy from before this check cannot refuse:
that is why the two lines above come first.

Production data files
the release does not change (fact sheets, credits, music usage) keep their local changes. Since
QF-111 the application never writes a tracked file: a host's own photo reviews, music approvals, fact sheets,
geocoding lookups and added topics go to `data/host/` (gitignored, the same relative paths; `src/host_state.py`),
which it reads first. A tracked file production changed in place before QF-111 still stops a release that changes
it ("Production changed <file> differently from the release"): copy that file to `data/host/<file>` if no copy is
there yet, restore the release's copy (`git checkout -- <file>`) and deploy again. The
procedure never changes `.env`, identities, ACLs or the backup task, nor the posting mode:
production keeps posting live. Rollback: the same procedure with the previous tag and `-Rollback`
(`Update-ContentReleaseTree.ps1 -Commit <earlier tag> -Rollback`). The tag must be an ancestor of the running commit.
`-Rollback` writes `ready` only when the earlier commit's own check passes: its release check, or, for a release
from before the release check, its whole suite (hours, as when it shipped: plan the window and `-WaitMinutes` for
it). For `b85bf5e`, what production ran
before the first release, it cannot (seven tests of that commit fail today), so that rollback is done by hand until
the operator has decided how the script should treat it (`docs/reviews/first-release-2026-12/INSTALL.md`, section 8). A
release that has `requirements.lock` installs from it as above; a release from before the lock installs its
`requirements.txt` the way it shipped (staged wheels, then PyPI). Without `-Rollback`, or for a commit that is not
earlier, a release without the lock is refused (QF-76).

### The release check (what an install runs on production)

Installing a release no longer runs the whole test suite on production. On the VM (6 logical processors, 32 GB,
about 12 GB free) it took 7 h 27 min on 17 Dec 2026 with production stopped, and an earlier try failed after
2 h 50 min when the suite's temporary files and the growing page file filled the disk. The whole suite runs where it
belongs: CI (18 shards, lint, and a `windows-latest` job installing the hashed `requirements.lock`) and the
development test, both before the operator signs.

`scripts/release_check.py` runs instead, the one entry point of all three places an install is checked:
`Update-ContentReleaseTree.ps1` (the elevated procedure), the release deployer's check beside production
(`--beside-production`) and the launcher's check inside the deployer's window under `LAB\rr-pipeline$`. It stops
itself after 20 minutes. Measured on the production VM (20 Dec 2026, the machine quiet, beside production, git found
by the profile rule): native 11 s, imports 14 s, tests 225 s (420 passed, 13 skipped), the whole check 253 s. That
is with the tracked-files guard on and the check's own nested test runs, both new with v1.0.0-rc85. A first try
beside a production render takes longer, its time growing with the load, and can reach the 20-minute limit: that
is a retry once production is idle (exit 3), not a refusal. Exit status 1 is a verdict (a step failed: the release
is refused); 3 means it could not finish here (too little free disk, its time limit, or, beside production, no git
it can use), which the deployer retries later instead of refusing the tag. In order, the first failure ending it:

| Step | What | Production failure it covers |
| --- | --- | --- |
| disk | 5 GB free on the application's volume and the temporary folder's, before anything runs (the pipeline's own pre-flight minimum) | disk exhaustion |
| settings | `src/config.py` loaded as production loads it (the application root's `.env`, `RELIC_ENVIRONMENT=production`), every setting parsing, and the pre-flight's own offline list of settings the daemon cannot start without (`PreFlightHealthChecker.offline_missing`) plus a voice key; a failure names the setting and the code line, never a value | production's own settings |
| native | ffmpeg/ffprobe 8.1 with what `src/` uses (`scripts/check_ffmpeg.py`), Pillow's raqm layout with FriBiDi, every font of `fonts/license_evidence.json`, the SHA-256 of the upscaler model and of every file `tools/MANIFEST.json` marks required (none today). Before the imports, so a missing FriBiDi is named here. And git, for the pinned tests (below) | a missing native library or file |
| imports | every module under `src/` and `main.py` | a missing native library (FriBiDi: `src.video_composer` did not import), a setting that stops an import (`FONT_NAME`: named by the code line that refuses it) |
| tests | the pinned tests of `scripts/release_check_tests.txt` in one serial pytest process, its temporary folder removed afterwards, without the variables the launcher sets for the daemon (`RELIC_ENVIRONMENT`, `RELIC_APP_ROOT`, the deploy and receipt paths), as the suite runs on CI: settings isolation, the real-state guard (junctions, the real database and folders), Windows locks, ACLs and DXGI, the backup, the runtime contract, the release gate | settings, file-system and identity differences |

**pins.** Before the steps the check prints how the installed packages compare with the release's
`requirements.txt` (`scripts/check_installed.py`, offline, each pin's platform marker respected). It reports and
never fails: what is installed is the host's state, and a release that changes no requirement installs none, so a
package that already trailed would refuse every tag, the one that repairs it included. A difference that breaks
something fails the native, imports or tests step by name. By hand, `python scripts/check_installed.py` exits 1 on a
difference and names the command: run it in a development environment before relying on a local test result.

**git.** The pinned tests call `git` by name (the tracked-tree guard, `tests/tracked_writes.py`), and neither
`LAB\rr-deploy$` nor `LAB\rr-pipeline$` has one on PATH: the deployer calls its own by full path, and v1.0.0-rc84
was refused for it (20 Dec 2026: 2 failed). The check finds git itself, in this order: `git` on PATH; the
executable `RELIC_GIT` names; the `git` of the deployer's `deploy.json` (found from `<runtime>\bin` first on PATH or
the launcher's `RELIC_*` paths, where the account may read it); MinGit in the profile that holds the application
tree (the installer's own rule, `Find-ContentDeployerGit`). The native step prints `git <version> at <path>` and
tries it on the checkout, and the tests step puts its folder last on PATH. From the next elevated install the
deployer and the launcher also pass `RELIC_GIT` and that folder themselves. Every git call on the tree under check
(the native step's, the guard's, the tests') passes `-c safe.directory=<tree>` on the command line, the trust the
deployer's own git calls declare for this repository; no other test run passes it.

Which account has git is by design (least privilege): the deployer's has it (lab play 54), the pipeline account
has none and gets none.
- **Beside production** (`LAB\rr-deploy$`) git is required. With none, or one that cannot read the checkout, the
  native step says so in one line and the check exits 3, not 1: git is the check's tool, not the application's, so
  the tag waits (15, 30, 60 minutes; paused for the operator after the sixth try) and installs once the host is put
  right, with no new signed tag. This is where the tracked-files guard runs on production.
- **In the install window** (`LAB\rr-pipeline$`) the check goes on without it: the native step prints
  `git: not available to this account; the tracked-files guard runs in the check beside production`, and the tests
  step runs the pinned tests with the ones that need git skipped and listed under that reason (the two tracked-tree
  tests of `tests/test_qf111_runtime_never_writes_tracked.py` and the release check's own tests of a real git).
  Only the check in the window sets the marker they skip on, and it skips nothing while git is usable: where the
  window's account has git (the elevated procedure), everything runs as beside production. A release that changes
  requirements is not checked beside production (its check runs in the window, after the install), so for that
  release the guard has run on CI and in the development test only.

`--beside-production` leaves out the settings and the model, which are the production tree's own (the deployer's
account is denied `.env`); the launcher's check repeats them inside the window. What the check does not run is the
rest of the suite (about 16,000 tests of rendering, captions, maps, Telegram, review, scheduling and posting): that
is the code's behaviour, the same on every machine with the same locked packages, and CI and the development test
prove it before a release is signed. It calls no provider and no network: the launcher's canary checks the API and
NVENC as the pipeline starts, and the promotion's step 6 runs `scripts/runtime_probe.py`. A failure that only a
rendered episode on the VM would show (a GPU driver, a provider) is left to those and to the first run.

The window, by the elevated procedure: the stop (up to 5 minutes), the checkout, hashed install and model (10 to 20
minutes), the release check (at most 20) and the restart and probe (up to 15): under an hour, so
`Promote-ContentRelease.ps1`'s default `-WaitMinutes 60` covers the wait for `ready`.

Map data is not in the release either (`tools/` is gitignored). Fetch it once on the VM, from the app root:
`python scripts/fetch_geodata.py` (country outlines; without them no maps are made),
`python scripts/fetch_relief.py` (Natural Earth shaded relief SR_HR.tif; `--medium` for the smaller SR_50M.tif;
without either, maps render flat) and `python scripts/fetch_geodata.py --10m` (the 1:10m map subunits,
`tools/geo/ne_10m_admin_0_map_subunits.geojson`: every locator close-up is drawn from them, the home a map names
is the entity whose polygon holds the site, such as Gibraltar, Tokelau or Ascension, and a neighbour name a
route adds to its base map's is set only on that country's 1:10m ground; without them, or with a file that cannot
be read, a route sets no neighbour name of its own (it keeps the names its base map sets at their 1:50m label
points) and the close-up falls back to the 1:50m outlines, logged). These three are required map data: each run
logs a `Map data missing` WARNING naming any of them still absent (a 1:10m file on disk that cannot be read is
logged once, `cannot be read`, when a map first reads it; fetch it again). Fetch the 1:10m map subunits on the VM before
the first release that carries QF-24 is installed.
Two more files improve the maps and are fetched the same way: `python scripts/fetch_marine.py` (Natural Earth's
1:10m marine polygons and 1:50m Antarctic ice shelves; without them no sea is named and the ice shelves are drawn
as sea, logged). The marine files and the 1:10m map subunits download from naciscdn.org.

## Automatic release deployment

Once installed, production installs signed releases itself; promotion needs no administrator and
nothing connects to the VM. Signing the release tag with the operator's smartcard is the approval.

| Piece | Where | Runs as |
| --- | --- | --- |
| Release deployer `Invoke-ContentReleaseDeployer.ps1` (+ `lib/ContentReleaseDeployer.ps1`) | `ContentRuntime\tools\deploy` | `LAB\rr-deploy$`, task `RelicAndRiddle-ReleaseDeployer-Unattended`, every minute |
| Hold-aware launcher `runtime/Start-ContentVmWorkload.ps1` (+ `lib/ContentReleaseHold.ps1`) | `ContentRuntime\tools` | `LAB\rr-pipeline$` (the existing managed task) |
| Idle gate `scripts/release_gate.py` | the running release | the deployer, database read-only |
| Pinned signer `release/allowed_signers`, GitHub host keys `release/github_known_hosts` | `ContentRuntime\tools\deploy` | read-only to the deployer |

**Cycle.** The deployer checks GitHub every 2 minutes (or within a minute of `/deploy` in the
production bot) for a tag newer than the running one (`v1.2.3`, `v1.2.3-rcN`; a final release
follows its candidates). It installs it only when:
1. the annotated tag carries an SSH signature from the pinned signer (anything else is refused
   and never retried);
2. the release's release check (`scripts/release_check.py --beside-production`, at most 20 minutes, stopped
   at 25; see "The release check" above) passes in a worktree beside production; a check that could not finish
   (its limit, too little free disk, the backstop) is tried again later (see "Retries" below), and only a step
   that ran and failed refuses the tag (once per
   candidate commit: the pass is remembered in `logs\Deploy\precheck-<tag>.json`, so a release
   waiting for production to be idle is not checked again every time). A release from before the release check
   is refused here: its whole suite cannot finish within the deployer's limits;
3. production is idle: no run producing, approved or publishing, no review decision waiting to be
   acted on, no post due within an hour, no daemon job holding a busy lease, clear of the daily run
   (15 minutes before to 15 after), and no backup running. An open, undecided review alone is idle
   (QF-70): it is kept in the database, the production worker waiting on it is stopped with the
   rest and the daemon resumes the wait after the restart; a review whose window passed stays
   pending (stale) until it is resent or rejected.

It then writes `control\Pipeline.hold`. The launcher stops the daemon's worker tree while the
managed task keeps running, the deployer checks the release out (installing changed
requirements from the release's hashed `requirements.lock` with `--require-hashes --no-deps --only-binary=:all:`;
a forward release without that lock is refused, while a rollback to an earlier commit from before the lock installs
its `requirements.txt` as it did then, QF-76), and the launcher runs the release check again under `LAB\rr-pipeline$` with production's
own `.env` and model (stopped at 25 minutes; the deployer waits 30 for its verdict). The pipeline is held for about the
check's time plus the checkout, minutes rather than hours. On a pass the hold is cleared, the daemon restarts on the release and must still be
running 3 minutes later. Any failure returns the tree to the previous release and clears the hold. A check that
ran and failed (exit 1), a failed update, or a daemon that does not stay up records the tag as refused; a check
that could not finish leaves it to be tried again (see "Retries"). An interrupted deployment is rolled back on the
deployer's next start: interrupted while holding, updating or verifying (a restart or a power loss before the
release ran), it is tried again like a check that could not finish; interrupted while resuming, the release may be
why, so it is refused.

**Retries.** A check that could not finish is no verdict on the release. That is a stop the launcher records in
`Hold.json` as `"Stopped": "time"` (the check's 20-minute limit, exit 3, or the launcher's stop at 25 minutes) or
`"Stopped": "disk"` (too little free disk, exit 3), read from the check's last line (any other exit 3 is recorded
as `"time"` and worded as its time limit; the check's own last line in the log says which); no verdict within the
deployer's 30 minutes; the deployer's backstop beside production; or a deployment interrupted before the release
ran. The deployer reads the `Stopped` field first; a record from a launcher before it falls back to exit 3 and the
25-minute wording. The tag is not refused, and it is not tried again at once: each try costs up to 20 minutes of
the VM beside production, or holds production for up to 30. It is tried again after 15, 30, then 60 minutes,
measured from the try that could not finish, and only while production is idle: the idle gate already guards every
window, and a check beside production that could not finish runs again only when the gate and the backup say idle,
since its time grows with the load (L1 of the install-check review). Inside the window the tree still returns to
the previous release, as for a refusal.

The tries are counted in a row, per tag and commit, until they are cleared; time does not wipe them. The sixth try
in a row beside production that could not finish, or the second in the window (where production is held and load
cannot be why), pauses the tag: it is still not refused, and it waits for the operator (a `paused` receipt and
event 5011). `/deploy` tries a waiting or paused tag at once and starts its count afresh, and a newer signed
release replaces it. The tries are kept in `logs\Deploy\retry.json` (each try's time and place, when the next may
start, the time it was paused and the last reason). A tag's tries are cleared when it is refused (including a bad
signature) and when it is installed, only after its daemon is still up 3 minutes later; tags no newer than the
running release are removed. A next try more than 60 minutes ahead (a clock that stepped back) is brought back to
60 minutes, and tries dated in the future are not counted. A file or entry that cannot be read is no record: at
the start of a run it is set aside (`retry.json.bad`) or removed, and said once in `logs\Deploy\deployer.log`.
This is bookkeeping: if it cannot be read or written, that is logged and the verdict stands; it never turns a pass
or a retry into a refusal. A try in the window that cannot be recorded pauses the tag instead (fail-safe: without a
count, every idle window would hold production again): the receipt says `paused` and `unrecorded`, event 5011 says
so, and the pause is kept in `logs\Deploy\state.json` (`retry_unrecorded`), which the next run reads before any
hold. `/deploy`, a newer signed release and an install clear it, as for any pause. While a tag waits, `status.json` carries `NextAtUtc`, and `/deploy` shows that time in
UTC and in the operator's zone (`DEFAULT_TIMEZONE`; ABT for `America/Edmonton`).

**Reporting.** Each outcome goes to `control\release.json`, which the daemon announces in
Telegram once, and to the Application log: 5010 installed, 5011 refused, rolled back or paused (all
below the paging threshold; production is on a working release), 5001 if a failed release could
not be restored and the pipeline stays held (pages). `logs\Deploy\status.json` shows what the
deployer is doing; `/deploy` includes it in its reply.

| What happened | `control\release.json` | Telegram says | Event | Tried again |
| --- | --- | --- | --- | --- |
| Installed | `deployed` | "Release … is running" | 5010 | - |
| Unsigned or wrongly signed tag; check failed beside production | `rejected` | "was not installed … stays on …; the release won't be retried" | 5011 | never |
| Check failed in the window (exit 1), update failed, daemon did not stay up, deployer interrupted while resuming | `rolled_back` | "was not installed … is back on …; the release won't be retried" | 5011 | never |
| Check could not finish in the window, or deployer interrupted while holding, updating or verifying (first try in a row) | `rolled_back`, `retry: true`, `where: window`, `attempt`, `attempts_max` (2), `next_at` | one line, without clearing the chat: "↩️ Release … could not finish its check here and was rolled back to …; tried again after HH:MM ABT.", or, interrupted (`interrupted: <phase>`), "↩️ Release … was interrupted (a restart or a power loss) and rolled back to …; trying again after HH:MM ABT." | 5011 | after 15/30/60 min, once idle |
| Check could not finish beside production (tries 1 to 5 in a row) | none (only `status.json`: "Not refused: try n of 6 beside production …") | nothing | none | after 15/30/60 min, once idle |
| Sixth try in a row beside production, or second in the window, could not finish | `paused` beside production, or `rolled_back` with `paused: true` in the window | "… is paused (or was not installed), not refused: /deploy tries it again, and a newer signed release replaces it" | 5011 | after `/deploy` |

**Boundaries.** The deployer's account is denied `.env`, has no administrator membership, cannot
change its own installed copy, the signer list or the tasks, and never changes identities, ACLs,
the database or the backup. Production keeps running `daemon` live. A tree that is not at a release
tag (a manual change) pauses automatic deployment until a release is installed again.

**Releasing.** Tag a reviewed commit and sign it with the smartcard key:
`git -c gpg.format=ssh -c gpg.ssh.program=C:/Windows/System32/OpenSSH/ssh-keygen.exe -c user.signingkey="key::$(ssh-add -L)" tag -s v1.0.0-rcN -m "v1.0.0-rcN"`
(Windows OpenSSH reaches the card through its agent; Git's bundled `ssh-keygen` does not),
then push the tag. Only sign what passed the suite and the development test, and this run on the production VM, in
a git worktree of the exact commit to be signed: `python scripts/release_check.py --beside-production` with git
off PATH (every PATH folder that holds a `git.exe` removed, `RELIC_GIT` not set: what the deployer's account has).
It must pass, finding git by the rules of "The release check", or stop at the native step naming git; it must never
fail a pinned test. Where a tree has its own settings and model (the development checkout), the same run without
`--beside-production` shows the window: it must pass, with the git line and the named skips. To roll back, sign a
new tag on the previous good commit (an ancestor of the running release, so it may predate the hashed lock; it may
not predate the release check, which the deployer and the launcher require, and to install automatically it must be
v1.0.0-rc85 or later: an earlier release's check fails in the window, where the pipeline account has no git); for an
emergency, the elevated procedure above with `-Rollback` still works, with the one exception named there (a
target whose own suite no longer passes), and verifies a release from before the release check with its whole suite.

**Installation (once).**
1. Apply lab plays 50, 51 and 54. They provide `LAB\rr-deploy$` and its rights; play 54 also grants it git, the operator's MinGit winget package.
2. During a promotion, while `Promote-ContentRelease.ps1` waits for `ready <commit>` and the pipeline is stopped, open a second **elevated** window on the VM in the release checkout and run:
   ```powershell
   $repo = 'git@github.com:<owner>/relic-and-riddle.git'               # the release repository
   $git = '<operator-home>\AppData\Local\Microsoft\WinGet\Packages\Git.MinGit_Microsoft.Winget.Source_8wekyb3d8bbwe\cmd\git.exe'
   .\deployment\windows\Install-ContentReleaseDeployer.ps1 -Repository $repo -Git $git -WhatIf   # review what it would change
   .\deployment\windows\Install-ContentReleaseDeployer.ps1 -Repository $repo -Git $git
   ```
   `-Git` is the daily operator's MinGit (play 54). This window runs as another administrator, so its `$HOME` is not
   that profile; without `-Git` the installer takes the git of an existing `deploy.json`, then MinGit in the profile
   that holds the application tree, and stops before changing anything if neither exists.

The installer first checks every prerequisite and changes nothing if one fails:
- the identity, its batch logon right and its ACLs;
- the `.env` deny;
- the signer;
- that the pipeline and backup tasks are stopped.

It then does the following, and is safe to re-run because it only replaces what differs:
1. backs up whatever it replaces to `rollback\deployer-install-<UTC>`;
2. installs the hold-aware launcher into `tools`;
3. installs the deployer, the pinned signer list and GitHub's host keys into `tools\deploy`, which the deployer can read but not change;
4. writes `deploy.json`;
5. creates `secrets\Deploy\github_ed25519` and prints only its public half;
6. registers `RelicAndRiddle-ReleaseDeployer-Unattended` as `LAB\rr-deploy$`. A new task is registered enabled. A
   task that is already registered keeps its enabled state, whether its definition is replaced or not: a
   **disabled** task stays disabled, and the installer says so in a warning, under `-WhatIf` too ("registered but
   DISABLED: it will not install releases. Pass -Enable to arm it."). Re-running the installer never arms the
   deployer; add `-Enable` to both installer lines (the `-WhatIf` preview and the install) to do that.

It does not start the deployer or change the pipeline or backup tasks, identities or ACLs.

3. Add the printed key to GitHub as a read-only deploy key: repository Settings → Deploy keys, with "Allow write access" off. Then let the promotion finish.
4. The deployer's first runs report in `logs\Deploy\status.json` and through `/deploy`. It stays paused until the tree is at a release tag.

Until this is installed, releases use the elevated procedure above.

**To undo:** disable or unregister the deployer task (a re-run of the installer leaves a disabled task disabled;
`-Enable` arms it again). Restore the launcher from `rollback\deployer-install-<UTC>`, and remove the deploy key on GitHub.

**Updating the deployer or launcher.** A release that changes `Invoke-ContentReleaseDeployer.ps1`,
its library, the signer list or a launcher file installs the application tree as usual, but the
installed copies in `tools` and `tools\deploy` stay as they were: the deployer cannot change them.
Re-run the installer from the release checkout, elevated, with the pipeline stopped the way the
promotion stops it. Paste the **whole block, with nothing after it**: it is one statement, so the first refusal
ends all of it, and anything pasted after it would be read by its `Read-Host` as the answer to "Install these
changes?". It checks first, read-only, and stops nothing unless all of these hold: no release hold, the deployer
not running, the backup not running, and the release gate says idle. The gate is the deployer's own idle check
(`scripts/release_gate.py`: no run producing, approved or publishing, no post due within the hour, clear of the
daily run), asked the way the launcher asks it (`Test-ContentReleaseGate`: isolated Python, stopped after 60 s; a
gate that does not answer counts as busy). A render is never stopped by this block. The gate's answer and the stop
file are about a second apart, the same exposure as `Promote-ContentRelease.ps1`'s idle check. Then it writes the
stop file and waits for the pipeline task to end; the restart is in its `finally`, so a production that was running
starts again however the installer ends (a refused prerequisite, an error, an answer other than `y`, or Ctrl+C), and
one that was not running is left as it was. An installer that threw once left production stopped when these lines
were run one by one (2026-12-20). Re-running the installer does not change whether the deployer task is enabled; to
arm a disabled deployer, add `-Enable` to both installer lines.

```powershell
& {
    $ErrorActionPreference = 'Stop'
    $root = 'C:\ProgramData\HNSHL\ContentRuntime'
    $stop = "$root\control\Pipeline.stop"
    $task = 'RelicAndRiddle-Production-Unattended'
    $repo = 'git@github.com:<owner>/relic-and-riddle.git'                     # the release repository
    $git = '<operator-home>\AppData\Local\Microsoft\WinGet\Packages\Git.MinGit_Microsoft.Winget.Source_8wekyb3d8bbwe\cmd\git.exe'
    $app = [string](Get-Content -LiteralPath "$root\launch.json" -Raw | ConvertFrom-Json).app_root
    Set-Location -LiteralPath $app                                            # at the release tag
    # Read-only checks: nothing is stopped unless all of them pass.
    if (Test-Path -LiteralPath "$root\control\Pipeline.hold") { throw 'A release hold is in place: the deployer is installing. Nothing was stopped.' }
    if ((Get-ScheduledTask RelicAndRiddle-ReleaseDeployer-Unattended -ErrorAction SilentlyContinue).State -eq 'Running') { throw 'The deployer is running: try again after it. Nothing was stopped.' }
    if ((Get-ScheduledTask RelicAndRiddle-ProductionBackup-Unattended).State -eq 'Running') { throw 'The backup is running: try again after it. Nothing was stopped.' }
    . "$app\deployment\windows\runtime\lib\ContentReleaseHold.ps1"            # Test-ContentReleaseGate, as the launcher asks
    $gate = Test-ContentReleaseGate -Python "$app\.venv\Scripts\python.exe" -AppRoot $app -TimeoutSeconds 60
    if (-not $gate.Idle) { throw "Production is not idle ($($gate.Detail)). Nothing was stopped." }
    $stoppedBefore = Test-Path -LiteralPath $stop                             # someone else's stop is left alone
    $wasRunning = (Get-ScheduledTask $task).State -eq 'Running'              # only a running production is restarted
    New-Item -ItemType File -Path $stop -Force | Out-Null
    try {
        $deadline = (Get-Date).AddMinutes(5)
        while ((Get-ScheduledTask $task).State -eq 'Running') {
            if ((Get-Date) -gt $deadline) { throw 'The pipeline did not stop within 5 minutes.' }
            Start-Sleep 3
        }
        .\deployment\windows\Install-ContentReleaseDeployer.ps1 -Repository $repo -Git $git -WhatIf   # lists only what differs
        if ((Read-Host 'Install these changes? (y/N)') -eq 'y') {
            .\deployment\windows\Install-ContentReleaseDeployer.ps1 -Repository $repo -Git $git
        } else { Write-Host 'Not installed.' }
    } finally {
        if (-not $stoppedBefore) {
            Remove-Item -LiteralPath $stop -Force -ErrorAction SilentlyContinue
            if (Test-Path -LiteralPath $stop) {
                Write-Warning "The stop file is still there ($stop): production stays stopped. Remove it and start $task."
            } elseif (-not $wasRunning) {
                Write-Host "Production was not running before this block: it is left as it was (not started)."
            } else {
                try { Start-ScheduledTask -TaskName $task } catch { Write-Warning "Starting $task failed: $_" }   # never hides the installer's own error
                $state = 'unknown'
                foreach ($i in 1..10) { Start-Sleep 3; $state = (Get-ScheduledTask -TaskName $task).State; if ($state -eq 'Running') { break } }
                if ($state -eq 'Running') { Write-Host "Production: $state" }
                else { Write-Warning "Production's task is $state, not Running, 30 s after the start: check it." }
            }
        } else { Write-Host 'The stop file was there before: production stays stopped.' }
    }
}
```

The deploy key is kept, so nothing changes on GitHub. A stop file that was in place before the block
stays, and keeps the pipeline down.

### Changing a setting: restart only

Settings are read when the pipeline starts (`src/config.py`), so a change in production's `.env` takes effect at
the next start. This is the restart-only form of the block above: the same read-only checks first (no release
hold, the deployer not running, the backup not running, `Test-ContentReleaseGate` idle), then it writes
`control\Pipeline.stop`, waits for the task to end, removes that file and starts
`RelicAndRiddle-Production-Unattended`. No file is copied and nothing is installed. It needs approved host
administration: the operator runs it from an elevated PowerShell on the VM. Every line is a line of the block
above, without its installer lines (and without the one comment that names the installer); paste the whole block,
with nothing after it. Edit production's own `.env` first (each environment keeps its own; nothing is copied from
the workstation), then:

```powershell
# restart only
& {
    $ErrorActionPreference = 'Stop'
    $root = 'C:\ProgramData\HNSHL\ContentRuntime'
    $stop = "$root\control\Pipeline.stop"
    $task = 'RelicAndRiddle-Production-Unattended'
    $app = [string](Get-Content -LiteralPath "$root\launch.json" -Raw | ConvertFrom-Json).app_root
    # Read-only checks: nothing is stopped unless all of them pass.
    if (Test-Path -LiteralPath "$root\control\Pipeline.hold") { throw 'A release hold is in place: the deployer is installing. Nothing was stopped.' }
    if ((Get-ScheduledTask RelicAndRiddle-ReleaseDeployer-Unattended -ErrorAction SilentlyContinue).State -eq 'Running') { throw 'The deployer is running: try again after it. Nothing was stopped.' }
    if ((Get-ScheduledTask RelicAndRiddle-ProductionBackup-Unattended).State -eq 'Running') { throw 'The backup is running: try again after it. Nothing was stopped.' }
    . "$app\deployment\windows\runtime\lib\ContentReleaseHold.ps1"            # Test-ContentReleaseGate, as the launcher asks
    $gate = Test-ContentReleaseGate -Python "$app\.venv\Scripts\python.exe" -AppRoot $app -TimeoutSeconds 60
    if (-not $gate.Idle) { throw "Production is not idle ($($gate.Detail)). Nothing was stopped." }
    $stoppedBefore = Test-Path -LiteralPath $stop                             # someone else's stop is left alone
    $wasRunning = (Get-ScheduledTask $task).State -eq 'Running'              # only a running production is restarted
    New-Item -ItemType File -Path $stop -Force | Out-Null
    try {
        $deadline = (Get-Date).AddMinutes(5)
        while ((Get-ScheduledTask $task).State -eq 'Running') {
            if ((Get-Date) -gt $deadline) { throw 'The pipeline did not stop within 5 minutes.' }
            Start-Sleep 3
        }
    } finally {
        if (-not $stoppedBefore) {
            Remove-Item -LiteralPath $stop -Force -ErrorAction SilentlyContinue
            if (Test-Path -LiteralPath $stop) {
                Write-Warning "The stop file is still there ($stop): production stays stopped. Remove it and start $task."
            } elseif (-not $wasRunning) {
                Write-Host "Production was not running before this block: it is left as it was (not started)."
            } else {
                try { Start-ScheduledTask -TaskName $task } catch { Write-Warning "Starting $task failed: $_" }
                $state = 'unknown'
                foreach ($i in 1..10) { Start-Sleep 3; $state = (Get-ScheduledTask -TaskName $task).State; if ($state -eq 'Running') { break } }
                if ($state -eq 'Running') { Write-Host "Production: $state" }
                else { Write-Warning "Production's task is $state, not Running, 30 s after the start: check it." }
            }
        } else { Write-Host 'The stop file was there before: production stays stopped.' }
    }
}
```

Then confirm on the bot's Dashboard that it is the production bot (`@relicandriddle_bot`) and that it shows the
release it ran before the restart: a restart changes no version.

**A setting a release adds (rc87).** Every setting the code reads is an active line of `.env.example`, at the code's
own default unless the template says otherwise (credentials, launcher-set names, per-machine paths and the few
listed in `tests/test_settings_inventory.py` `NOT_ACTIVE`, each with its reason, are the exceptions). At each start
the daemon compares `.env` with the template (`src/env_sync.py`): a missing setting whose template value is what
the environment already runs with is written into `.env` where the template has it, with the template's comment
above it (after the nearest earlier template setting the file has, or right after a commented-out line of its own
name), keeping every existing line, the file's CRLF or LF and its own access rules (on Windows the new `.env` is put
in place with `ReplaceFileW`, so production's deny for the deployer's account stays, and the original, with the
same rules, becomes the backup `.env.reconcile-<UTC>.bak`; the new file must be writable and deletable under
`.env`'s rules before anything is written to it, and an access rule is never widened. A write that fails leaves
`.env` as it was; a file it made and could not delete is left empty, with `.env`'s rules, and the bot names it:
delete it. After a crash part way through the write, `.env.reconcile-tmp` can instead hold the new `.env`'s data,
under `.env`'s own rules, until the next write (at the next start, or `env_reconcile.py --apply`) empties and
deletes it, then creates the file anew); nothing runs differently, so no restart is needed. Where production's
pipeline account cannot write `.env`, the bot lists them as "Not in .env, already in effect" instead; where another program (a virus scanner,
the indexer) held the file through a few tries, it says so: they are written at the next start, or with
`python scripts/env_reconcile.py --apply`. A missing setting whose template value would change what runs is
never written on its own: the bot lists it under "Yours to decide" with both values and the command that takes
it, `python scripts/env_reconcile.py --apply --include-changes NAME` (name only the ones you want); edit nothing
else, then restart with the block above, since settings are read at start.

**One or two Reels a day (rc92).** There is no setting in `.env`: 🗓 Slots, 🎬 Reels a day in the bot allows one (as
installed) or up to two. With two allowed they start by themselves at 14 ready topics, counted each night, and end under 7. Both
`REEL_POST_TIMES` then hold a Reel, and the day's two carousels post between them, the first to Facebook too on its
days. Bookings are ordinary rows: installing the release moves none, and a rollback reads and posts them.

**`FACEBOOK_CAROUSEL_DAYS` (rc86).** Carousels post on `CAROUSEL_DAYS` to Instagram and Facebook; Facebook text
posts and photo cards keep off every day a carousel goes to Facebook, one non-Reel Facebook feed post a day. With
`FACEBOOK_CAROUSEL_DAYS` set, a carousel whose slot is on a carousel day outside it goes to Instagram only, and
the text posts and photo cards keep off the named days alone. Unset means every carousel day, so installing the
release changes nothing: production's booked carousels keep their days and both platforms. Production runs
carousels on all seven days, where the text posts and photo cards have no day left: **set
`FACEBOOK_CAROUSEL_DAYS=tue,wed,thu` in production's `.env`, and restart with the block above, before switching on
text posts or photo cards in the bot (Posting, The week).** From Tuesday to Thursday a text post and the carousel's
photo grid may go to Facebook the same day, at least four hours apart; on every other day Facebook gets one of them.
The bot refuses to switch on a kind that has no free day and says why. `FB_TEXT_POSTS`,
`FB_PHOTO_CARDS` and `FB_TEXT_POST_DAYS` in `.env` are only the starting values: what was chosen in the bot (on or
off; "Two a week" or "Every day") is stored in the database and wins (`src/feed_switch.py`). The
starting plan is two text posts a week (`mon:F1,fri:F2`); for one every weekday tap "Every day" on Facebook posts and
leave `.env` as it is.
Since rc87 the template carries the `FACEBOOK_CAROUSEL_DAYS` line: development (carousels on `tue,wed,thu`) has it written in at its next start, changing nothing; production is offered it under "Yours to
decide" (template `tue,wed,thu`, now every day), and `python scripts/env_reconcile.py --apply --include-changes
FACEBOOK_CAROUSEL_DAYS`, run as the account that may write production's `.env`, writes it in after
`CAROUSEL_DAYS`; then restart. The platforms are read at each carousel's slot, and Posting, Slots, Status
and the booking receipt read the same setting before it: after the restart a carousel already waiting whose slot
is on Mon, Fri, Sat or Sun reads "Instagram only" and posts so; no booking is made again or moved. Days go
between commas, each as three letters or its full English name (`tue` or `Tuesday`, any case). A day named there
that is not in `CAROUSEL_DAYS` is ignored; a value holding anything else (a typo, or another separator such as
`tue;wed;thu`) is not used at all, and carousels then go to Facebook on every carousel day. Either is said in one
line of `logs\pipeline.log` when the daemon starts (it names `FACEBOOK_CAROUSEL_DAYS` and what was set aside);
nothing is logged when the value is read whole. While the setting narrows Facebook, Status shows the days in use
in one line ("Carousels on Facebook: Tue, Wed, Thu"), so check Status after the restart. Write the days as
three-letter names separated by commas (`tue,wed,thu`): a value that could not be read is named on Status in one
line as written, with what happens instead (`FACEBOOK_CAROUSEL_DAYS "tue;wed;thu" not used: carousels go to
Facebook on every carousel day`). Setting or narrowing it moves no booking. Removing or widening
`FACEBOOK_CAROUSEL_DAYS` later moves no carousel: on a day that becomes a Facebook carousel day again, a text post or
photo card you had booked gives way and is not posted, with one notice.

**The daily Facebook posts (rc100).** Each Sunday from 08:00 (the audience's time) the bot writes the next week's text
posts and photo cards and offers them in one message, which rings once; nothing posts without an approval. Text posts
go out at `FB_TEXT_POST_TIME` (09:00), and at 08:00 on a day whose photo grid goes to Facebook at 12:00: no carousel
loses its slot. A daily post gives way to every Reel and carousel, waiting ones included. A draft you did not approve
before its slot expires, its facts are free again, and the next week's message names it. At the models' list prices the
feature may use $8 a week (`feed_budget.WEEKLY_USD`), free quota counted at its paid price; then nothing more is written
until Monday. A model that does not answer is asked again after 1 and 3 hours, three times a day at most. A fact found
wrong is set aside in `data/held_facts.json` until its sheet reads otherwise. Corrected facts and second sources are in
`data/feed_facts.json`, laid over the sheets for these posts alone: production's own sheets are never edited.

**The Meta token.** What `META_ACCESS_TOKEN`, `META_PAGE_ACCESS_TOKEN` and the two Meta ids are for, and how the one
new token is made and put in: [One Meta token](#one-meta-token), at the end of this page.

**When it counts, and the galleries it leaves owed (rc99).** `FACEBOOK_CAROUSEL_DAYS` keeps days free for the Facebook
text posts and photo cards, so it counts only while `FB_TEXT_POSTS` or `FB_PHOTO_CARDS` is on. With both off every
carousel goes to Instagram and Facebook, whatever the setting says; one already waiting follows at once, without being
booked again. A carousel that still goes to Instagram alone (a day kept free, or a day that has its one Facebook picture
or text post) is owed its Facebook gallery: a booking of its own (kind `fb_gallery`, src/fb_gallery.py) puts the same
approved pictures on Facebook alone, at a carousel slot of the next free Facebook day, one a day, within 14 days of the
Instagram post. It gives way to every carousel, text post and photo card, stands on Posting with its own Cancel, and is
sent once, and only with the Facebook copies it was booked with. At the first start with this release the carousels of
the last 14 days whose booking says `carousel_platforms: ["instagram"]` get theirs.

After a rollback nothing of it is posted, and nothing of it holds an install: a booked gallery is kept in the database
under the status `gallery`, which older releases (up to v1.0.0-rc100) neither list nor count in
`scripts/release_gate.py`. It is not on Posting there either, and the ⏹ Cancel gallery button of an earlier message
does nothing there. The next release with galleries finds it again: it gets a
new day while its 14 days run, or expires with one quiet notice.

**Corrected slides (rc102).** The words of an approved carousel that waits can be put right on its page on Posting
(Correct the slides, or `/slides N`; src/slide_fix.py). Nothing the review binds changes: the correction is a setting
`carousel-fix:<run>` with a plan and a drawing of its own in the run's folder (`carousel_fix_<n>/`). From the moment new
words are sent the carousel's booking is held (`failed`, its detail `held` and `correcting`), whatever comes of their
check, and takes no slot. It ends with the operator's tap on Use the corrected slides or Keep the old slides. Cancel
carousel takes it off the plan and keeps the correction: booked again, the carousel comes back held for it.

A corrected slide is drawn word for word (src/slide_evidence.py). A sentence both checkers supported signs its own
figures on its own slide; the correction keeps who checked it, on which facts, and their sources. A figure the slide
would still lose is refused before anything is saved ("Not saved: ..."), and a drawing whose words differ from the saved
ones is held.

**Before a rollback to rc101 or older**, open every carousel that is held for a correction (Posting names them) and tap
one of the three. After the rollback an undecided one is a dead end: that release shows it as held, posts nothing of it
and offers no button that takes it further, until it expires with its last slot (about 7 days after its Reel). Its Reel
and the other carousels are not affected.

A correction in use has its corrected slides in its booking, and an older release posts them, but it does not know a
corrected caption: the caption the review showed goes out with them. Where the caption was corrected too, cancel that
carousel before the rollback.

**Stop receipt (since the r3 fixes, December 2026).** On a stop file or a release hold the launcher ends the
worker tree with `taskkill /F`, so the bot cannot record a clean stop itself. After the worker is gone the
launcher writes `ContentRuntime\logs\<Workload>\managed-stop.json` (`{"at_unix", "action": "stop" | "release
hold"}`) and names it to the worker in `RELIC_STOP_RECEIPT`. The bot's next start reads it once, deletes it, and
says "Back online · Stopped by the operator (…)" instead of "stopped without a clean shutdown" when the receipt
is dated within minutes of the bot's last poll (`src/layout_repost.py` `managed_stop`). The write is best effort
(`lib/ContentWorkloadProcess.ps1` `Write-ContentStopReceipt`): a failure is a warning and never delays the hold
or stop record. The launcher lives in `ContentRuntime\tools`, which the release deployer does not update: the
receipt starts only after the elevated reinstall above (`Install-ContentReleaseDeployer.ps1`). Until then
production behaves as before. The worker deletes the receipt, so `LAB\rr-pipeline$` needs delete on
`logs\Pipeline` (a question for the lab owner, not an application change; a receipt left behind is ignored at
later starts once it no longer matches a stop). In development `scripts/windows_runtime.ps1 -Action Stop` writes
`logs\managed-stop.json` itself, for a worker that Stop actually ended.

## One Meta token

`META_ACCESS_TOKEN` holds the token of a system user of the business that has the channel's Page and its Instagram
account. The Page's own token, which Facebook's covers, captions and figures need, comes from it and stays in memory
(src/meta_token.py). `META_PAGE_ACCESS_TOKEN`, from the older app, makes up for whatever the one token may not do yet:
each kind of call remembers which of the two worked, and its receipt says so.

### The owner's steps

**The rule before anything else.** Open 📊 Status in the production bot (the one with 🔴 LIVE). Paste the new token
only if Status shows a line with the words “Meta token:” or “Meta: one token”. If neither is there, the running release
must not have it: it could post a Reel a second time on Facebook. This rule holds whatever the release is called. (The
last line of Status, in small letters, names the release that is running.)

1. **Look at Status** for that line. Not there: stop here, and install a newer release first.
2. **Open the settings file.** It is a plain text file named `.env` in the folder of the bot's program on the production
   computer (that folder is the one named after `app_root` in `C:\ProgramData\HNSHL\ContentRuntime\launch.json`). Open it
   with Notepad. Copy every line that begins with `META_` into a private note, and write on it: "Meta lines before the
   new token".
3. **Give the system user its things.** In Meta's Business settings, open System Users and click the system user. Click
   Assign assets and give it:
   - the app, with the permission "Manage app";
   - the Facebook Page, with the permissions named something like Content, Community activity (or Comments) and
     Insights;
   - the Instagram account that is linked to that Page, with the ones named something like Content, Community activity
     (or Comments) and Insights.
4. **Make the token.** Still on the system user, click Generate token. Select the app, choose the token expiration (the
   one named something like Never; if only 60 days is offered, note the date, because the token must be made again by
   then), and tick exactly these permissions: `instagram_basic`, `instagram_manage_insights`, `pages_show_list`,
   `pages_read_engagement`, `pages_read_user_content`, `pages_manage_posts`, `pages_manage_engagement`,
   `read_insights`, `business_management`. Do **not** tick `instagram_content_publish`, `instagram_manage_comments` or
   `ads_read`: nothing needs them, and without the first an older release cannot post on Instagram a second time. Click
   Generate token and copy it; Meta shows it once.
5. **Put it in.** In the settings file, change only these lines and save:
   - `META_ACCESS_TOKEN=` and then the token, on the same line, with no quotes and no spaces before, in or after it;
   - `META_IG_ACCOUNT_ID=` and the number of the Instagram account;
   - `META_PAGE_ID=` and the number of the Page: the same number as in `UPLOAD_POST_FACEBOOK_PAGE_ID=`.

   Leave `META_PAGE_ACCESS_TOKEN=` exactly as it is, and `META_DIRECT_FALLBACK=false`.
6. **Restart the bot** with the block in [Changing a setting: restart only](#changing-a-setting-restart-only). Paste the
   whole block, with nothing after it.
7. **Look at Status about five minutes later.** What the Meta line can say:
   - "It has not set a cover, added captions ... yet": all is well. It proves itself with the next Reel.
   - A ⚠️ Meta line under "Needs a look" without a message that rings: the older token still does what it names.
     Nothing is broken, posting goes on, and nothing is urgent. If it names a permission or an account, repeat step 3
     or 4 when you have time. Leave `META_PAGE_ACCESS_TOKEN` in.
   - A message that rings, "The Meta token lacks something": something does not work now. Do what it names.
   - "Meta does not accept it any more": the token was copied wrongly or withdrawn. Repeat steps 4 to 6.
8. **Wait** until Status says "Meta: one token for everything. META_PAGE_ACCESS_TOKEN can be emptied." The next Reel has
   to get its cover, its captions and, about a day later, its figures first.
9. **Empty the old one.** In the settings file leave `META_PAGE_ACCESS_TOKEN=` with nothing after it, save, and restart
   as in step 6. Status must still say "Meta: one token for everything".
10. **Only after some days without a Meta fault, and when no rollback to an older release is planned any more,** delete
    the older app at Meta. From then on its token is dead, also the one in your private note.

### Before any rollback

An older release posts a Reel directly on Facebook or Instagram with any Meta token it finds, when Upload-Post says that
it failed, although it may be up. So, **before** every rollback, unless you know that the release you go back to shows
the Meta line on Status:

1. In the settings file, put back the `META_` lines of your private note, and restart (step 6 above).
2. Then roll back.

After step 10 the old tokens in the note are dead. The new token must be taken out before a rollback all the same: leave
`META_ACCESS_TOKEN=` and `META_PAGE_ACCESS_TOKEN=` with nothing after them, and restart. What is lost on the older
release then: covers and captions are not added on Facebook, and Meta's own figures (among them the retention graphs)
are not read. Posting goes on through Upload-Post, and so do its counts. After the next newer release is in, begin again
with the rule at the top and put the new token back (steps 5 to 7).

### What the bot does with it

It asks what the token may do at each start, once a day and when it, an id or `META_DIRECT_FALLBACK` changed, and says
once when the channel lacks something that nothing makes up for. Another channel is another `META_PAGE_ID` and
`META_IG_ACCOUNT_ID`, with no new token. Adding the token changes no posting: Upload-Post posts, and Meta's own API is a
fallback only with `META_DIRECT_FALLBACK=true`, which also needs `instagram_content_publish` and
`instagram_manage_comments` (the check then names them). Until this release production's `META_PAGE_ACCESS_TOKEN` had made
it a fallback for Facebook; it is off now. Facebook's retention graphs of the posts already out are read by the hourly
audience pass, five posts at a time, each at most three times, a day apart, and anew with another token.

The names "Business settings", "System Users", "Assign assets", "Manage app", "Generate token" and "token expiration" are
those of Meta's guide to access tokens (developers.facebook.com/documentation/facebook-login/guides/access-tokens, read 28
December 2026). It does not name the Page's and the Instagram account's permissions, so those words may differ.
