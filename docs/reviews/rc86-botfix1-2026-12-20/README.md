# rc86 "bot fixes 1": ten correctness fixes from the bot audit

Branch `claude/rc86-botfix`, from `acc59587`. No layout change: no button moved, no screen added, no label renamed.
Posting, approval, booking and spend paths are not touched. This note is the builder's evidence; it is not a
review.

"Base" is `acc59587`. "Harness" is the audit's offline harness (the real `poll_once` and `control` handler around a
fake Bot API, network blocked), run against this branch with its seeded scratch application.

| Item | Commits | New tests (all fail on base, pass here) |
|---|---|---|
| A1 Regenerate at the limit | `7c668905`, follow-up `8bb5f2cc` | `tests/test_rc86_a1_regenerate_limit.py` (12) |
| A2 Pictures crash | `ebcb9e89` | `tests/test_rc86_a2_pictures_held.py` (7) |
| A5 Note and expiry at the reason step | `ccdd729d` | `tests/test_rc86_a5_reason_note.py` (12) |
| A4 Typed decisions audited | `4d90104f` | `tests/test_rc86_a4_typed_audit.py` (7) |
| A9 Raw errors and impossible retries | `b44fc7de` | `tests/test_rc86_a9_plain_errors.py` (30) |
| A10 Refused photo actions | `e48891ec`, follow-up `32330fac` | `tests/test_rc86_a10_refused_photo_actions.py` (6) |
| A11 Back from a panel-opened screen | `4a89376a`, follow-up `32330fac` | `tests/test_rc86_a11_back_from_panel_screens.py` (4) |
| A8 Panel head day | `9021704a`, tests follow-up `f3be238d` | `tests/test_rc86_a8_panel_head_day.py` (4) |
| A20 Awaited text ends on a command | `eeb3d428` | `tests/test_rc86_a20_typed_wait_ends.py` (6) |
| A19 Authorise first | `1116520b`, follow-up `61113848` | `tests/test_rc86_a19_authorise_first.py` (12) |
| Lint baseline | `7a137d74` | `scripts/lint_ratchet.py check`: OK |

Existing tests changed, each because the item changes the text it pinned (three files, ten expectations):
`tests/test_qf164_review_callbacks.py` (A5, one: an expired reason step now answers "That prompt timed out, so
nothing was done. Tap Reject again." in place of "This review changed since this card was drawn…");
`tests/test_control.py::test_command_errors_are_reported_not_raised` (A9, one: a crashed command's answer no longer
contains the word "failed" or the exception); `tests/test_r3_panel_phone_2026_12_19.py` (A8, eight: heads for a
deadline that is not today now carry the weekday, and the zone's label where it fits).

## A1 Regenerate at the limit

Reproduction on base (harness flow C5, regenerations set to the limit of 2): Regenerate opened the reason picker
("Pick what to change"); "Redo without a note" answered "New version started", decided the review `regenerate`,
and nothing was made. The worker's refusal was an Info line; the in-cycle path recorded the topic failed in silence.

After, on the review panel (flow C5 on the branch): toast "No more new versions"; the panel reads

    🔄 No more new versions
    This video has had 2, the most allowed.
    Approve it, edit its text, or reject it.
    [← Back to the review]

Acceptance at the limit (the 12 tests): approvals decided `regenerate` 0; jobs queued 0; "New version started"
texts 0; the review still pending. Under the limit Regenerate works as before (same test file, and the existing
regenerate and review-panel files). N comes from `control.MAX_REGENERATIONS` (one constant; `main.py` imports it).

Every regeneration path, where it is refused, and its test (all in `tests/test_rc86_a1_regenerate_limit.py`):

| Path | Refused at | Test |
|---|---|---|
| Review panel, Regenerate (`rvg:`) | `src/review_panel.py:2040` | `test_regenerate_at_the_limit_says_so_and_goes_back_to_the_review` |
| Reason step drawn before the limit: a chip (`rvs:`) | `src/review_panel.py:2061` | `test_a_reason_step_drawn_before_the_limit_decides_nothing[a-reason-chip]` |
| Reason step drawn before the limit: Redo without a note (`rvn:`) | `src/review_panel.py:2089` | `…[redo-without-a-note]` |
| "In my words", tapped then typed | `src/review_panel.py:1608` | `test_in_my_words_at_the_limit_decides_nothing_tapped_or_typed` |
| Legacy review card's Regenerate | `src/telegram_bot.py:4567` | `test_a_legacy_card_s_regenerate_at_the_limit_is_refused_and_keeps_its_buttons` |
| Command line `decide … regenerate` | `main.py:10903` | `test_the_command_line_refuses_a_regenerate_at_the_limit` |
| Worker started with `--regenerate-from` (defence in depth) | `main.py:9762` | `test_the_worker_s_refusal_is_a_needs_you_item_that_rings` (2 cases) |
| In-cycle regenerate (defence in depth) | `main.py:700-713` | `test_a_cycle_at_the_limit_tells_the_operator_that_its_topic_was_set_aside` |

The limit face restores the Summary by itself after 5 minutes, as a reason step does. The worker's and the cycle's
notice is now a Needs-you item (it rings): "🔁 Regeneration limit reached · <run>" / "This video has had 2 new
versions, the most allowed, so nothing new was made. Its topic is set aside: restore it from Queue › Restorable for
a fresh start." (or "Render the topic again from the queue for a fresh start."), with the existing "📋 Queue" button.
The follow-up commit adds that button: the design's rule that every Needs-you sender offers an action
(`tests/test_ui01a_notifications_panel.py::test_every_needs_you_sender_offers_its_actions`) failed on the A1 commit.

Consumers: `MAX_REGENERATIONS` `src/control.py:828`, read at `main.py:62, 700, 9302, 9762, 10905`;
`regeneration_limit_reached` `src/control.py:841`, read at `src/review_panel.py:1689`, `src/telegram_bot.py:4568`,
`main.py:10903`; `regeneration_limit_notice` `main.py:9293`, sent at `main.py:712, 9765`.

## A2 Pictures crash

Reproduction on base: a set short for rights listed before an approved, held topic raised
`AttributeError: 'str' object has no attribute 'append'` in `control.images_text` (its list `held` was rebound to
the rights sentence); with rights-short sets alone, the "Approved but held" block listed the characters of that
sentence. After: the inner name is `rights` (`src/control.py:456`).

Acceptance (7 tests): rights-short set before an approved held topic: the screen renders, the header counts are
right, the held block has 1 line (each of the hold kinds); rights-short only: no held block; held before
rights-short: 1 line. Consumers of `images_text`: `src/control.py:4644` (Pictures hub), `4719` (/photos).

## A5 Note and expiry at the reason step

Reproduction on base (harness flows K2a to K2d): text typed while the reason step was open was answered "Type a
command, or use the buttons" and lost; a reply to the panel became an /ask question; a reason tapped after the 5
minutes answered "This review changed since this card was drawn, so nothing was done." though nothing had changed.

After:
- Typed text at the reason step is kept and shown on the face: `📝 Note kept: “…”`; a second message is added to
  it; typing gives the step its 5 minutes again. A reply to the panel is the note too.
- A reason chip saves the note with the reason. "In my words" with a kept note decides at once with it. "Redo
  without a note" with a kept note keeps it under reason "other" and answers "New version started (your note is
  kept)". "Keep it" answers "Kept. Your note was dropped."
- On expiry the panel says "That prompt timed out. Tap Regenerate again: your note is kept." (with a note), and a
  late tap answers "That prompt timed out, so nothing was done. Tap Regenerate again." (+ " Your note is kept.").

Acceptance (12 tests): note typed before the reason, then a chip: 1 reason row with the note, 0 /ask jobs, 0
"Type a command" answers; reason tapped after 5 min: 0 decisions, the timed-out answer, 0 "This review changed".
Consumers: `review.reason_note` `src/review_panel.py:1666`, called at `src/telegram_bot.py:8124` (before the
reply-is-a-question branch); `_kept_note` read at `src/review_panel.py:1093, 1679, 1892, 1967, 2051`.

Not announced: a kept note is dropped without a word if the operator then approves, or the panel is replaced by a
new version (the note belongs to one run and revision).

## A4 Typed decisions audited

Reproduction on base: the five typed flows wrote 0 audit rows (the review panel takes the text before the audit
point). After, each writes exactly 1 row, with no typed words in it:

| Flow | Row (type, payload) |
|---|---|
| Reject "in my words" | `typed`, `rvtw:<run key>:rejected` |
| Regenerate "in my words" | `typed`, `rvtw:<run key>:regenerate` |
| Caption typed after Edit text | `typed`, `rvte:<run key>` |
| Note typed after a reason chip | `typed`, `rvtn:<run key>` |
| `/photos N upload` | `command`, the command as typed |

A sixth, new with A5 (a note kept at the reason step), writes `rvtn:<run key>` too. Activity names them "In my
words", "New post text", "Decision note" (`src/control.py:706`). Acceptance (7 tests): 1 new row per flow (base 0);
the typed words appear in 0 rows. Consumers: `_audit_typed` `src/telegram_bot.py:7238`, called at `7819, 7840,
8127`; rows read by Activity (`src/control.py:4284-4312`).

## A9 Raw errors and impossible retries

Reproduction on base: `/photos 9999 review` started a job that failed with "/images failed: Unknown topic number",
"Inspect /jobs before explicitly retrying." and a Try again; `filmlist:` with no argument showed "not enough values
to unpack"; a failed fetch showed `HTTPSConnectionPool(host=…)`; `/posts 9999` drew an empty page.

After (operator text):

| Case | Before | After |
|---|---|---|
| Typed unknown number (`/photos 9999 review`) | failed job card naming `/images`, Try again | "🤔 Unknown topic number" on the navigator, Home; no job |
| Button for something that is gone | "Could not open this screen. Please try again." + Try again | "🤔 That is no longer here." + the sentence, Home |
| A job its handler refuses | "⚠️ <title>: failed." + reason + "Inspect /jobs before explicitly retrying." + Jobs, Try again | "⚠️ <title>: not done." + the sentence; no Jobs, no Try again |
| A job that crashed | the exception's text | "Something went wrong inside the bot. Its log has the details." |
| A request that did not go through | the exception with its address | "A network request did not go through. Try again in a while." |
| `/posts 9999` | an empty page | "That page does not exist: Posting has N page(s). This is the last one." above the last page |

What counts as a sentence to show: a `ValueError` raised by this program's own `raise` (`operator_jobs.refusal_of`,
read from the traceback); anything else gets the plain words. The detail stays in the log and in the job's record
(`error_detail`, read by `src/probe.py:127, 140`, unchanged).

Acceptance: `tests/test_rc86_a9_plain_errors.py` (30): banned strings ("failed:", "Traceback", "object has no
attribute", "HTTPSConnectionPool", "not enough values", "Inspect /jobs", `/images`, `/image `, `/filmlist`,
`/filmundo`, `/restore`, `/review`, `/fetchimages`, "Could not open") in 0 replies; "Try again" buttons 0;
`/photos 9999 review` creates 0 job rows.

Harness, the audit's whole fuzz on the branch (at `7a137d74`) against its base records:

| | Base | Branch |
|---|---|---|
| Typed fuzz (seed 20261220): cases run in the time budget | 810 | 957 |
| replies with a banned string | 26 ("failed:" 24, "HTTPSConnectionPool" 2, "object has no attribute" 1) | 0 |
| replies naming an internal command | 23 | 0 |
| "Could not open" or "Inspect /jobs" | 37 | 0 |
| Try again buttons | 8 | 2 |
| Callback fuzz (seeds 20261221, 20261222): cases | 2 x 875 | 2 x 875 |
| replies with a banned string | 2 | 0 |
| "Could not open" or "Inspect /jobs" | 71 | 0 |
| Try again buttons | 45 | 8 |
| of them the audit's 28 navigation cases (filmlist 7, filmundo 6, restore 4, imagehelp 4, cimages 7) | 28 | 0 |

The Try again buttons left: 3 on a fetch the harness's network block stopped ("A network request did not go
through. Try again in a while."), where a retry can succeed; 7 on `ccar:`, where the harness's stand-in for the
carousel preview returns a record with no `run_dir`. The real preview raises a sentence for a run it does not know,
which the screen shows with Home (`src/control.py:3204-3208`), so those 7 are the stand-in's, not the bot's.

Consumers: `failure_words` / `refusal_of` / `said` `src/operator_jobs.py:26-56`, used at `src/operator_jobs.py:184-185`
(the job's record), `src/telegram_bot.py:168-176` (`refusal_screen`), `2456-2464` (job card), `2514` (Jobs list),
`7771-7800` (a tap's failure), `8041`, `8223`, `8403-8404` (typed commands), `src/review_panel.py:2166-2168`;
`UnknownReference` `src/telegram_images.py:37`, raised at `src/telegram_images.py:51, 74`, `src/control.py:291-313`;
`reference_refusal` `src/control.py:5702`, asked at `src/telegram_bot.py:7650` (buttons), `8234` (typed);
`posting_pages` `src/posting_view.py:473`, read at `src/control.py:4942`, `src/posting_view.py:482`.

Limits: the check before a job covers references to Photos, a fetch and the film search. Other refused jobs
(covers, add a topic, music fetch) still leave a job row, but read "not done". "Unknown command /x. Send /help." is
unchanged. Typed `/posts N` counts pages from 0 (as before), so the message does not repeat the number.

## A10 Refused photo actions

Reproduction on base (harness flow Y1): `imgok:`, `keep:`, `drop:` refused left the navigator as it was and filed
an Info item "That did not work" (1 notifications row and 1 alert each).

After (flow Y1 on the branch, 3 refused cases): the navigator reads "🤔 That is no longer here." + the sentence,
with "← Pictures" and Home; new notifications rows 0, new alerts 0. A refusal whose set still exists goes back to
the screen it was tapped from, never to the screen just refused (follow-up `32330fac`). Off the navigator the
refusal is sent as before. The same answer applies to any button its handler refuses, not only the photo ones.
Consumers: `PHOTO_SET_ACTIONS` `src/telegram_bot.py:106`, read at `7798`; the branch is `7786-7804`.

## A11 Back from a panel-opened screen

Root cause, against rc84 item 2 (`07ef7f0b`): that change sends "← Notification" back to the item and redraws the
navigator with "what it showed before", read from the navigator's path. A job's card or an action's answer is not a
step of the path (`fetchimages` is not in `telegram_ui.SCREENS`, so `step()` leaves the path alone). Under one, the
path still ended on an older screen, and that screen was redrawn. The audit's suggestion (Home only on
panel-opened screens) would have undone rc84 item 2; the intent is kept instead: the screen before is remembered
only when it is the one the navigator was showing (`src/telegram_bot.py`, `_dispatch_in_dashboard`, note field
`before`), else Back shows the Dashboard. rc84's tests pass unchanged (`tests/test_rc84_g1_details_back.py`,
`tests/test_rc84_g1_panel_audit.py`).

A consequence: when the navigator showed an action's answer drawn in place (a queue bump, say), Back from the
item's screen now shows the Dashboard, where base showed the screen under that answer.

Harness on the branch: flow Z8 (a topic's pictures, a fetch, then "Open digest" from the panel): "← Notification"
shows the item in the panel and the Dashboard on the navigator (base: the topic's pictures). Flow Z9 (navigator at
home): the Dashboard. Flow J1: Progress offers Home only (base: "← Progress").

Backs that lead to the screen they are on, harness crawl (base variant, 340 screens, at `32330fac`): 0. Base had 2
real ones ("← Covers" on Covers; "← Progress" on Progress, in the crawl's busy variant). The audit's analyzer
prints 3 for the branch, as it does for base: its rule compares callback prefixes, and "← Notification" (`n:<id>`,
which opens the item in the panel) shares the prefix `n` with the item button (`n:<id>:<ref>`) that opened Status,
Improvements and Reviews on the navigator. Those three are rc84 item 2 as intended, not a Back to the same screen.
The first crawl of the branch found one real one that A10 had introduced (Covers, refused, answered on the
navigator with "← Covers"); the follow-up `32330fac` removes it (the answer's Back skips the screen answered).
The busy variant of the crawl was not run again; Progress is covered by its test and by flow J1.

Consumers: `answered_from(trail, drawn)` `src/telegram_ui.py:194`, through `answer_back` `src/telegram_bot.py:8436`,
called at `7765` and `7799-7800` (each with the screen being drawn); `_back_from_item_screen`
`src/telegram_bot.py:5277`; the job card's parent `src/telegram_bot.py:2421-2427`.

## A8 Panel head day

Reproduction on base: a review closing tomorrow at 15:29, read today at 15:56, headed "… · closes 15:29" (the rule
was "within 24 hours").

After (`open_heading`, `src/notifications.py:1843`): not today in the operator's zone: "… · closes Mon 15:29 ABT";
when the subject would lose a word to the zone's label, the label goes first: "… · closes Mon 15:29"; the weekday
is never cut, and it may cost the subject a word (one of the phone tests' heads: "Underground City · review ·
closes 08:00 (+2)" is now "Underground · review · closes Sat 08:00 (+2)"); the zone's label never does. A deadline
more than a day away already had its weekday and now has the zone's label too where it fits ("… · no slot ·
closes Thu 19:00 EST" in the tests' zone). Today: "… · closes 23:40", as before. List lines are unchanged
(`due_text` without `day`, `src/notifications.py:1442, 1937`).

Acceptance (4 tests): deadline tomorrow: the head contains the weekday (and the zone label when it fits); today: no
weekday; head length within `HEADING_ROOM` (50) in every case, two long subjects included.

## A20 Awaited text ends on a command

Reproduction on base (harness flow I4): `/issue`, `/status`, then "is this taken as the issue?" answered
"✅ Report saved as …".

After: another command, or any button, ends the wait (`_end_typed_wait`, `src/telegram_bot.py:7175`, called at
`8071` for commands and `7332` for buttons). Flow I4 on the branch: the text is answered "🤔 Type a command, or use
the buttons. Help lists every command."; 0 reports saved. `/issue` then text: 1 saved (flow I2). A tap on another
panel leaves the prompt on the navigator, so the navigator then reads "⌨️ /issue is no longer waiting for your
text: you tapped a button instead. Send the command again to start over." with Home. The review panel's own typed
input is a different wait and is untouched.

Acceptance (6 tests): `/issue`, `/status`, text: 0 saved; `/issue`, text: 1 saved; `/ask`, `/queue`, text: 0
questions asked; a navigator button, then text: 0 saved; a button on another panel, then text: 0 saved.

## A19 Authorise first

Reproduction on base (harness update fuzz, 60 cases): a non-operator's `cov:` tap answered "Working" and wrote an
`operator_job` row before "Not authorized."; a callback with no data was written `allowed` and answered "Unknown
command /. Send /help."; `/pause@some_other_bot` paused the scheduler; a non-operator's plain text, photo and
sticker left no audit row.

After, the same 60 cases on the branch (at `61113848`):

| | Base | Branch |
|---|---|---|
| Non-operator cases (14) answered with anything but "Not authorized." | 1 | 0 |
| Non-operator cases that wrote a job or setting row | 1 | 0 |
| Non-operator cases with no audit row | 4 | 0 |
| Callback with no data | `allowed`, "Unknown command /" | `ignored`, "This button points to nothing that exists, so nothing was done. Send /start for the current screen." |
| `/pause@some_other_bot` | paused | no setting changed, no row, no answer |

The limit for strangers' messages: at most 10 audit rows in 10 minutes for all non-operators together
(`STRANGER_ROWS`, `STRANGER_WINDOW`, `src/telegram_bot.py`); the next row written says how many were left out
("sticker (+25 earlier not written)"). The row names the kind of message ("text", "photo", "sticker"), never its
content. A non-operator's reply to one of the bot's messages was written on base as a denied command row holding
their words ("/ask (reply) …"); it is now a `message` row like their other text, without the words. The follow-up
`61113848` covers a photo captioned with a command (the one case of the 60 still without a row after the first
commit). The bot's own name is asked of Telegram once (`getMe`), the first time a command carries a name; while it
is not known, a named command runs as before.

One setting is still written for any message in the operator's chat, from anyone, as on base:
`layout-newest-id` (the layout's record of the chat's newest message). It is not an answer, a job or an audit row.

Consumers: `_audit_tap(cq, ignored)` `src/telegram_bot.py:7154`, called at `7321, 7355, 7363, 7371, 7443`; audit
status read by Activity `src/control.py:4293` (anything but `allowed` shows 🔴).

## Downstream check

- Restart: no stored record changes shape. New keys are read with defaults: a job record's `said` / `refused`
  (a record written before reads its old text through `said()`), the navigator note's `before` (absent: the
  Dashboard), a review view's kept note. A wait armed before the restart ends on the next command as any other.
- Paths: no file or folder is added or moved.
- Screens: no new screen; the refusals and notices are drawn on the navigator with Home, as other answers are.
- Consumers: listed per item above.

## What was run

Interpreter: the Windows CI virtual environment, read-only. All on this worktree; no network, no bot started.

- The ten new test files on base (copied into a second worktree at `acc59587`): 99 of the first 99 tests failed;
  the two tests added by the follow-ups were then run on base in their files (all 12 of A19's and all 6 of A10's
  fail there). On the branch: 100 pass.
- Test files that touch what changed, clean tree, two workers: 78 files chosen by the changed functions and
  constants, at `32330fac`: 2342 passed, 8 failed, 2 skipped. The 8 were the A8 head expectations named at the top,
  changed in `f3be238d`; that file, the A8 and A10 tests and three more notification files then passed at
  `f3be238d` (222 passed).
- Not finished: a wider list by broad names (`poll_once`, `_process_update`, `telegram_ui` and wording such as
  "Try again"; 63 more files) was started at `f3be238d` and stopped before it reported. Two earlier starts of the
  whole 138-file list were stopped at 11 % with no failure, to land follow-ups. These 63 files are unproven.
- `python scripts/lint_ratchet.py check`: OK ("no new ruff findings"); the E501 baseline of `main.py` and
  `src/telegram_bot.py` is lowered by one each.
- Harness against the branch: flows C5, K2a to K2d, I2, I4, J1, N6, Y1, Y2, Z8, Z9 (at `7a137d74`); update fuzz
  (60 cases, at `61113848`); typed fuzz and both callback shards (at `7a137d74`, numbers under A9); crawl, base
  variant (at `32330fac`, numbers under A11).

## Fix round 1

The review of `891be155` asked for thirteen fixes. Each is one commit with a test that fails on `891be155` (run in
a second, clean worktree at that commit with only the new test files copied in) and passes here. "Base" in the
A8 table is the lane's base `acc59587`, as in the review's own measurement.

### Fix and test

| Fix | What changed | Test file (`tests/`) | On `891be155` | Here |
| --- | --- | --- | --- | --- |
| R1 | `prepare_new_version` refuses at the limit before it cancels a booking, records a decision or leaves anything to launch; the sentence says nothing was changed and what still works | `test_rc86_fix1_r1_new_version_limit.py` | 2 of 4 fail | 4 pass |
| R2 | `rerender_refusal` refuses a rejected or sent-back run at the limit, so Make again launches no worker and never says "is being made again" | `test_rc86_fix1_r2_make_again_limit.py` | 3 of 5 fail | 5 pass |
| R3 | One gate (`_refuse_stranger`) at the top of `poll_once` and of `_process_update`: a tap, a message or any other update from someone who is not the operator gets its row and, for a tap, "Not authorized." before the busy answer, the backlog path and the reply branches | `test_rc86_fix1_r3_strangers.py` | 6 of 7 fail | 7 pass |
| R5 | `_end_typed_wait` never lets a failed "stopped waiting" notice end the tap that followed | `test_rc86_fix1_r5_tap_survives_notice.py` | 1 of 2 fail | 2 pass |
| R4 | `/issue <text>` sent while `/issue` waits is the report: the wait is not ended first | `test_rc86_fix1_r4_issue_wait_kept.py` | 1 of 5 fail | 5 pass |
| R8 | The check before a job (`_reference_refusal`) never raises: a refusal it raises is shown as a returned one, anything else is logged and the job goes on | `test_rc86_fix1_r8_precheck_never_raises.py` | 7 of 7 fail | 7 pass |
| R6 | `refusal_of` does not take a sentence raised under `site-packages`, `dist-packages`, `.venv` or `venv` inside the checkout for the program's own | `test_rc86_fix1_r6_installed_packages.py` | 5 of 7 fail | 7 pass |
| R7 | A failed job writes one warning: its id and title, the error's type, the masked detail and where it was raised (file, line and function; no values) | `test_rc86_fix1_r7_failed_job_logged.py` | 3 of 4 fail | 4 pass |
| A9 | A `Refusal` type for operator sentences that were not `ValueError`; `refusal_of` shows any `Refusal` as written | `test_rc86_fix1_a9_refusal_type.py` | the file does not import (no `Refusal`): 13 of 13 | 13 pass |
| R9 | The limit face and the legacy card's answer name Approve only when Approve is offered | `test_rc86_fix1_r9_limit_face_buttons.py` | 3 of 5 fail | 5 pass |
| R10 | "← Notification" puts back the screen it left, an answer's own way back, or Jobs; the Dashboard only under a job's card | `test_rc86_fix1_r10_back_to_notification.py` | 6 of 9 fail | 9 pass |
| A8 | The heading has no zone label; past its room the run number goes, then subject words from the end, and never to one word while the count can be shortened or left out | `test_rc86_fix1_a8_heading_ruling.py` | 12 of 14 fail | 14 pass |
| 13 a-d | `regenerate_from` keeps the chain's count; "Can be restored" as the Queue screen says it; the limit item's kind word; `REGENERATIONS_PREFIX` in `main.py` | `test_rc86_fix1_small_items.py` | 5 of 6 fail | 6 pass |

The tests that pass on `891be155` are the controls in each file (the operator's own tap, a version below the limit,
a returned refusal and so on). `tests/test_tg_g1_round3_2026_12_05.py` is unchanged and passes 35 of 35 (its
`test_f1_an_explicit_issue_never_takes_the_remembered_source` failed on `891be155`: R4).

R3 in numbers, as the review counted them: 43 taps from a stranger (every kind of button) get 43 "Not authorized."
answers and 43 denied rows, with no job, no draw and no state written; 3 taps while every slot is busy and 3 from
the backlog after an outage get the same; 34 messages and other updates get 34 rows and no reply. One of the 34
is the operator's own edited message, an update the bot never asks for: its row says "ignored", not "denied",
because nothing was denied to a stranger (33 denied, 1 ignored).

R10 against the review's eight scenarios (on `891be155` six of them went to the Dashboard):

| The navigator showed | "← Notification" puts back |
| --- | --- |
| Jobs | Jobs |
| A queue bump's answer | the screen under it |
| A Pause's answer | the screen under it |
| A photo set's sheet | Photo sets |
| A keep on the sheet | Photo sets |
| A Post now's answer | the episode (not the question) |
| Posting | Posting |
| An episode | the episode |
| A job's card (A11's own test, unchanged) | the Dashboard |

### A8 measured again

The review's method (its `measure_a8.py`: the topic bank's subjects and the panel fixtures', 48 subjects, three
kinds of timed item, two run keys, six deadlines, alone and with "(+2)"; 3,462 headings; zone America/Edmonton),
run on this tree. "Tip" is `891be155`.

| One review, run 86, due tomorrow 15:29 | Base | Tip | Here |
| --- | --- | --- | --- |
| Alone: subjects of several words cut to one word | 1 of 48 | 4 of 48 | 4 of 48 |
| With "(+2)": subjects of several words cut to one word | 4 of 48 | 17 of 48 | 4 of 48 |
| Headings over 50 units | 0 | 0 | 0 |
| Headings without the weekday | 48 and 48 | 0 | 0 |
| Alone: headings that name the run | 24 | 4 | 10 |
| With "(+2)": count shortened to "+2" / left out | 0 / 0 | 0 / 0 | 6 / 7 |

| All 3,462 headings | Base | Tip | Here |
| --- | --- | --- | --- |
| Over 50 units | 0 | 0 | 0 |
| Not today, without the weekday (of 2,885) | 1,154 | 0 | 0 |
| Today, with a weekday | 0 | 0 | 0 |
| With the zone's label | 0 | 875 | 0 |
| Subjects of several words cut to one word | 510 | 698 | 242 |
| Headings that name the run | 447 | 142 | 304 |

The four subjects still cut to one word in the common case are the ones whose second word does not fit even with
the run and the count gone: "4th-Century Lycurgus Cup", "Antikythera Mechanism", "Disappearance of the Amber Room"
and "Wieliczka Underground Salt Cathedral". With "(+2)", four of the review's five worst cases now read "Roman
Self-Healing", "Claw of Archimedes", "Hypogeum of Hal" and "Operation Acoustic" (they read "Roman", "Claw",
"Hypogeum" and "Operation"); the fifth, "Zhang Heng's", is as it was: "Earthquake" does not fit beside the weekday
even alone. The cost: with "(+2)", 6 of the 48 headings shorten the count to "+2" and 7 leave it out, to keep the
second word; the items it counts are still listed under the heading.
The order holds for every timed heading, today's too: where a heading named the run and cut the subject to make
room, it now keeps the subject's words and leaves the run out ("Piri Reis Map of 1513 · review · closes 01:19";
it read "Piri Reis Map · review · run 1 · closes 01:19"). The run is still in the item's body and its alert line.
`test_rc86_fix1_a8_heading_ruling.py` asserts the acceptance on the same grid: at most 4 of 48 in both common
cases, 0 over 50, the weekday in every heading that is not today's, no zone label, and that a subject is down to
one word only where two do not fit with the run and the count gone.

### A9: the raise sites

A survey of the sentences raised as something other than `ValueError` on a path a command or a job reaches found
19 entries (23 raise lines). Converted to `Refusal` (three raise statements and one class that covers six more
raise lines):

- `src/control.py`: "Could not give the report an issue number; send it again."
- `src/topic_proposer.py`: "Neither ANTHROPIC_API_KEY nor GEMINI_API_KEY is configured." and "Gemini is not
  configured as fallback."
- `src/db.py`: `QueueEmpty` is now a `Refusal` (still a `RuntimeError`, so every `except` that named it or
  `RuntimeError` behaves as before): its five sentences in `next_ready_topic` and the one in `main.py`.

Left as they are, with the reason:

- `src/telegram_bot.py` "Could not update the media panel": a failure, and Try again is the right offer.
- `RecheckUnavailable` (`src/fact_evidence.py`): its text is a fragment its catchers put inside their own
  sentence; it is on the posting path, which this round does not touch. Where no catcher is in the way (Post for
  real on a run with no booking), the operator still gets the general failure line, not the sentence.
- `main.py` "updates are acting" (`UPDATES_ACTING`): caught where it is raised from and already shown as written.
- `src/maintenance.py` (two) and `src/review_panel.py` (one): caught by their callers and shown outside
  `refusal_of`.
- `_ApprovalHeld`, `PreflightRefused`, `PublishFailed`, `NotConfigured`: each is caught by its type and has its
  own wording; `src/improve.py`'s `OSError` names folders, so it stays a failure.

The survey did not read every line of the command handler nor follow every engine a job calls, so the list is
what was found, not a proof that no other site exists.

### The small items

- `regenerate_from` (a Regenerate on a resumed or re-rendered run's review) starts the next version of its chain
  (it started the first again), and at the limit makes nothing, sets the topic aside and says so in Needs you, as
  `run_cycle` does after its own review.
- "Queue › Restorable" is now "the queue's “Can be restored” list" in the limit's sentences and on the Reject
  face, the words the Queue screen and the other answers already use. The A1 section above quotes the old words.
- The limit item's list line reads "· no new version" (it read "· regeneration").
- `main.py` writes and reads the count under `control.REGENERATIONS_PREFIX`.

### Expectations changed in existing tests

- `tests/test_r3_panel_phone_2026_12_19.py`: the six lines that expected the zone's label in a heading
  (`zone=True`, added for A8 in `f3be238d`) expect none again; the dev-scenario heading is
  "🎬 Underground City · review · closes Sat 07:09 +2" (it was "🎬 Underground · review · … (+2)": the count is
  shortened so the subject keeps its second word).
- `tests/test_rc86_a8_panel_head_day.py`: tomorrow's heading ends with the weekday and time and holds no zone
  label; the two long subjects read "The Underground" and "Egypt's Largest" with "+2" (on `891be155` the first
  had no subject word left and the second read "Egypt's", both with "(+2)"; the old line asserted only the
  deadline and the "(+2)" ending, the new one the whole heading).
- `tests/test_rc_notehead_2026_12_08.py`: two lines read the deadline text with its day (they failed in the hour
  before midnight of the test zone since A8); the exact "Piri Reis Map · review · run N · …" heading is now "Piri
  Reis Map of 1513 · review · …" for a deadline today and "Piri Reis Map · review · …" beside a weekday.
- `tests/test_rc86_a1_regenerate_limit.py`: two lines quote the set-aside sentence with "the queue's “Can be
  restored” list" (item 13 b).

### What was run in this round

Interpreter: the Windows CI virtual environment, read-only. All on this worktree with nothing uncommitted and two
workers at most; no network, no bot started.

- The thirteen new test files on `891be155` (a second worktree at that commit, the files copied in): 54 tests
  fail and the A9 file does not import (13 tests), 21 controls pass. Per file: the table above.
- Here, at `5a44d851`, in one session: the ten rc86 files of the lane (100 tests), the thirteen new files (88),
  `tests/test_tg_g1_round3_2026_12_05.py` (35 of 35, the file unchanged), `tests/test_qf110_posting_survives_updates.py`
  (40), `tests/test_r3_panel_phone_2026_12_19.py` (107), `tests/test_tg_g3_fix.py` (60) and three rc84 files the
  new tests borrow from (20): 450 passed, 0 failed. The one later change (`bfd8b048`, a comment and a test's name)
  was run in its file: 9 passed.
- `python scripts/lint_ratchet.py check`: OK at `5a44d851` and again at `16529012` ("no new ruff findings"). It failed at `2be9fcef` with
  three findings of this round (one long line in `src/telegram_bot.py`, two long lines and an unused import in two
  new tests); `5a44d851` removes them.
- The 24 files the review could not complete, one session, two workers, at `5a44d851`: stopped by hand after 31
  minutes for the time box, at 1,304 of 1,978 tests, all passed, none failed, none hung (the slowest ran for more
  than a minute each while two other test sessions were using the machine). Complete: `test_carousel_window_2026_11_03`
  (1,017), `test_qf126c_story_tasl_credit` (13), `test_qf136_r2_fail_closed` (48), `test_qf83_shorts_follow` (13),
  `test_qf86_photo_grade` (53), `test_qf88_accessibility_gates` (79), `test_r3_callouts_2026_11_02` (26),
  `test_rc_provenance_2026_12_07` (14). Partial: `test_carousel_content_2026_10_28` (6 of 35),
  `test_freeze_cards_2026_11_04` (35 of 129). Not started: `test_brand_system`, `test_brand_system_r6`,
  `test_captype_c8_round2_2026_12_01`, `test_freeze_board_c5`, `test_freeze_lane_f`, `test_freeze_r7_plate`,
  `test_freeze_r8_rules2`, `test_integrity_gates`, `test_plate_form_c6`, `test_qf136_r3_sweep`,
  `test_qf151_p1_carousel_photo_guard`, `test_qf24_surfaces`, `test_qf65d_older_stills_provenance`,
  `test_text_surfaces_c5b`.
- Test files that use what changed, one session at `bfd8b048`, two workers: 73 files (26 that name a changed
  function and had not been run in this round, then 47 that use `poll_once` or `_process_update`; 71 of the 73 are
  in the review's list of touched tests): 2,210 passed, 8 failed, 5 skipped. The 8 are all in
  `tests/test_rc_notehead_2026_12_08.py` and were run between 04:00 and 05:00 UTC: a one-hour review then closes
  after midnight in the test zone, the heading names its day (A8), and the tests compared it with a deadline text
  that never does. The same 8 failed on `891be155` at the same time, and all 41 pass there after 05:00 UTC, so
  this came in with A8 itself. `16529012` makes the two expectations follow the day rule (run inside that hour: 8
  of the 8 passed), and changes the one exact heading in that file, which this round's order did change at any
  hour: "Piri Reis Map of 1513 · review · closes 01:19" (it read "Piri Reis Map · review · run 1 · closes 01:19").
  The file at `16529012`, after 05:00 UTC: 41 passed.
- An earlier run of the 58 files that use `poll_once` or `_process_update` started when only R1 to R3 were in the
  tree, and the tree changed under it, so it proves little: 1,661 passed, 2 failed. One was
  `test_f1_an_explicit_issue_never_takes_the_remembered_source` (red on `891be155`, fixed by R4, which was not in
  the tree when it ran). The other, `tests/test_tg_g3_fix.py::test_approve_never_approves_photos_a_fetch_added_while_the_tap_waited`,
  passed in its whole file on `891be155` and here afterwards; why it failed that once is not known.

### Unproven

- Nothing was tried on a phone or against Telegram: every screen and answer above is the test rig's.
- 16 of the 24 files are not finished (above), and the wider list of touched tests is the part named above, not
  the review's whole list of 325.
- Other tests may compare a heading with a deadline text that has no day, as the note heading tests did: only the
  files run in the hour before midnight of the test zone would have shown it. The second branch of the changed
  "Piri Reis" line (beside a weekday) passed in that hour in its earlier wording and was not run again after the
  last edit.
- A9: the raise-site list is what a survey found; no proof that it is complete.
- A8: measured in one zone (America/Edmonton); the test asserts the same grid in the test session's own zone.
  Whether "+2" in place of "(+2)", or no count, reads well on the pin strip is a design call nobody has looked at
  on a device.
- R3: the row for the operator's own edited message says "ignored"; whether Activity should show it at all was
  not asked. A stranger's taps and commands are not rate limited (one row each, as the review's numbers ask).
- 13 a: `regenerate_from` at the limit was tested with a stand-in coordinator, not through a real resume.
- R9: the legacy card's answer follows `ReviewEvidence.load(...).hold`; the test sets that reading itself.
- The one failure of `test_approve_never_approves_photos_a_fetch_added_while_the_tap_waited` is not explained.

## Fix round 2

The second review (of `afc1e92c`) asked for six fixes. Each is one commit with a test that fails on `afc1e92c`
(a clean export of that commit with only the new test files copied in) and passes here.

### Fix and test

| Fix | What changed | Test file (`tests/`) | On `afc1e92c` | Here |
| --- | --- | --- | --- | --- |
| F1 | The providers' and the checkers' sentences for the operator are `Refusal`s where they are raised; an error that carries the SDK's or the server's text is not | `test_rc86_fix2_f1_operator_sentences.py` | 17 of 18 fail | 18 pass |
| F2 | The limit's refusal for a run held before booking ends with the fresh start, not at "Nothing was changed." | `test_rc86_fix2_f2_limit_names_a_next_step.py` | 1 of 1 fails | 1 passes |
| F3 | `refusal_of` looks for an installed package's folder names below the checkout only | `test_rc86_fix2_f3_checkout_under_venv.py` | 5 of 11 fail | 11 pass |
| F4 | On every heading the count is shortened, then left out, before the subject's words go | `test_rc86_fix2_f4_subject_outranks_count.py` | 7 of 12 fail | 12 pass |
| F5 | `test_p9` names the day as the heading does; the note heading test pins both of its branches at a fixed clock | `test_rc86_fix2_f5_pin_test_by_the_clock.py` | 2 of 4 fail | 4 pass |
| F6 | In `poll_once` and `_process_update` nothing past the gate checks the sender again | `test_rc86_fix2_f6_one_stranger_check.py` | 4 of 6 fail | 6 pass |

### F1: the raise sites

One type is still the only one shown as written: `operator_jobs.Refusal`. `LLMError` and `GeminiError` are not
refusals (most of their raise lines carry the SDK's or the server's text). A provider class whose every message
is a sentence of the program's own is now also a `Refusal` (`LLMRefusal(LLMError, Refusal)`,
`GeminiRefusal(GeminiError, Refusal)`, `GroqQuota(GroqError, Refusal)`), so each `except LLMError`,
`except GeminiError` and `except GroqError` in the tree catches exactly what it caught: 41 such lines were
read, none names a class that changed its bases away from the one it catches.

Converted (line numbers at this round's tip):

- `src/llm.py`: no key (`_client`), a rejected key, `CreditExhausted` (credit too low; the usage limit),
  `BudgetExceeded`, `IndependentCheckUnavailable` (raised in `src/trace_check.py` and `src/fact_checker.py`). The
  usage limit's sentence no longer ends with "Details:" and the SDK's text: that text is logged, and the sentence
  says when access returns if the SDK said so. `src/openai_llm.py`'s `OpenAICreditExhausted` follows its base.
- `src/gemini.py`: no key (two lines), `QuotaExhausted` (two), `CreditExhausted`, overloaded (HTTP 503, two).
- `src/groq.py`: `GroqQuota`.
- `src/free_llm.py`: `FreeQuotaUnavailable` and `GeminiQuotaOutage` (four raise lines; each reason is written in
  `free_llm.py`).
- `src/fact_evidence.py`: no signing key; `RecheckUnavailable` is a `Refusal` under its own name (its four raise
  lines there and the three in `main.py`'s `_recheck_facts`). Nothing in the posting path changed: the same
  class is raised at the same lines, the one `except fe.RecheckUnavailable` and the one `isinstance` check catch
  as before, and a held booking's notice reads the same (`RecheckUnavailable: <reason>`).
- `src/improve.py`: no writable improvement queue (it was an `OSError`).

Left, as library or server text:

- `src/llm.py`: "Claude rejected the request: …", "All Claude models failed; last error: …", "… failed twice
  continuing its answer; last error: …", "Claude's structured answer did not parse twice: …".
- `src/gemini.py`: "Gemini error HTTP …: …", "Gemini request failed: …", "Gemini returned HTTP … with no JSON."
  and the reply-shape errors.
- `src/groq.py`: every `GroqError` but the limit.
- `src/free_llm.py`: "Free model … failed: …", `PaidFallbackFailed`, `PaidFallbackUnavailable`, and the two
  "… were unavailable …" sentences that end with each tier's own error; `src/trace_check.py`'s sentence of the
  same shape. For these `edit_copy` now answers as it does for a failed fact check: "❌ Not changed: Gemini and
  Claude were unavailable, so the new caption could not be fact-checked. Try again later." (what was unavailable
  comes from the error's `headline()`, never from its message).

Left, own words but a failure where Try again is the right offer (not in the review's list): "Claude declined the
request", "Claude hit max_tokens before finishing.", "Research returned no text." and the like.

### F4 measured

The review's grid (its `measure_a8.py`, 3,462 timed headings, zone America/Edmonton), "tip" is `afc1e92c`:

| | Tip | Here |
| --- | --- | --- |
| Headings with no subject word where the same item without the count shows one | 24 | 0 |
| Headings changed | | 24 of 3,462 |
| One review, run 86, due tomorrow 15:29, alone: cut to one word | 4 of 48 | 4 of 48 |
| The same with "(+2)": cut to one word | 4 of 48 | 4 of 48 |
| The same with "(+2)": shown as "(+2)", as "+2", without | 35, 6, 7 | 35, 6, 7 |
| Headings over 50 units | 0 | 0 |
| Headings with a zone label | 0 | 0 |
| Not-today headings without the weekday | 0 | 0 |

The untimed headings (a blocked item, a notice) took the count the same way, on the line the review named. A
grid of this round (48 subjects, seven titles, two run keys, alone and with 1, 2 and 12 more: 2,184 headings):
on the tip 374 show the count and no subject word where the item alone shows one; here 0, with 386 headings
changed (the count shortened to "+k" on 184, left out on 202), none over 50 and none of the headings without a
count changed.

### F6 counted

| In `poll_once` and `_process_update` | Tip | Here |
| --- | --- | --- |
| "Not authorized." | 5 | 0 |
| `_authorized(` past the gate | 14 | 0 |
| `is_auth` | 11 | 0 |
| Callers of `_audit_stranger` | `_refuse_stranger`, `_process_update` | `_refuse_stranger` |

An update that holds neither a tap nor a message (Telegram sends none) returns at once past the gate: the checks
that are gone were also what kept it from the message path. `_end_typed_wait` now reads which panel was tapped
inside the guard fix round 1 added, so a failed read does not lose the tap either (the review's optional 2).

### Expectations changed in existing tests

- `tests/test_r3_panel_phone_2026_12_19.py`, `test_p9_the_pin_strip_leads_with_the_open_items_title`: the
  expected heading reads the deadline with its day (`day=True`), the rule the heading has had since A8. It
  failed whenever the test's fixed deadline was not today in the test zone.
- `tests/test_rc_notehead_2026_12_08.py`: the "Piri Reis" heading is also asserted at a fixed clock, one hour and
  23 hours before a fixed deadline, so both wordings are checked on every run. The line that follows the real
  clock is kept.

No assertion was removed or weakened.

### What was run in this round

Interpreter: the Windows CI virtual environment, read-only. One session at a time, two workers; no network, no
bot started. The code of this round ends at `0fa40f87`; the commit after it adds this section only.

- Before anything was edited, on `afc1e92c`: `tests/test_carousel_content_2026_10_28.py` and
  `tests/test_freeze_cards_2026_11_04.py` in one session: 161 passed, 3 skipped, 0 failed (41 min 17 s). The five
  other slow files of the review's list (`test_plate_form_c6`, `test_freeze_board_c5`, `test_freeze_r8_rules2`,
  `test_freeze_lane_f`, `test_brand_system`) were not run: the first two took the time there was.
- The six new test files on a clean export of `afc1e92c` (only those files copied in), one session: 36 failed,
  16 passed. Per file: the table above. The 16 are the controls (a library's text stays the general line, an
  installed package stays hidden, the blocked-booking sentence, the operator's own taps, the two instants on
  which `test_p9` passed before).
- At `0fa40f87`, one session, 106 files: the thirteen test files of fix round 1, the six new ones, the four
  that round changed, `test_tg_g1_round3_2026_12_05`, `test_rc86_a20_typed_wait_ends`,
  `test_qf110_posting_survives_updates`, the 58 files that use `poll_once` or `_process_update`, and 26 more
  that name a function or a class this round changed: 2,470 passed, 1 skipped (the UNESCO site list is not in this worktree), 0 failed, exit code 0 (41 min 30 s).
  In it: the thirteen files of fix round 1, 88 of 88; the six new files, 52 of 52; `test_rc86_fix1_r3_strangers`
  7 of 7 and `test_rc86_a19_authorise_first` 12 of 12 with no test changed; `test_rc86_fix1_r6_installed_packages`
  7 of 7; `test_tg_g1_round3_2026_12_05` 35 of 35.
- With the review's clock plugin at `0fa40f87`: clock at 2026-12-24 02:00 UTC, six heading files (the four of
  round 1 and the F4 and F5 files): 182 passed; at 2026-12-25 06:00 UTC, the same six: 182 passed; at 2026-12-21
  04:30 UTC, the review's 19 files and the two new ones: 723 passed; at 06:30 UTC, the review's 10 and the two:
  411 passed. No failure, each session ended with exit code 0. `test_p9` passes at 04:30 on the 21st, at 02:00 on
  the 24th and at 06:00 on the 25th (3 of 3; on `afc1e92c` it failed at the last two).
- The review's own stranger cases (its experiment file, copied in for one session and taken out again): 55
  records as on `afc1e92c`. 53 are identical; one differs in a time stamp only; the one for an update that
  holds nothing but its id differs in one field, the list of sender checks asked (one in `_process_update`
  before, none now). Its 24 other tests pass, and its stranger test fails on that same one case as it did on
  `afc1e92c` (it asks for an audit row for an update nobody sent).
- The review's `prove.py` and `prove_edit.py`: every scenario that goes through a raise site of the tree shows
  its sentence. Two build the old type by hand and so still read the general line: `OSError("No writable
  improvement queue …")` (the tree now raises a `Refusal` there: the F1 test goes through `impok`) and a
  `ProviderUnavailable` passed to `failure_words` (the tree's `edit_copy` now words it: the F1 test goes through
  `edit_copy`).
- The review's `r6_probe.py`: own code under a folder named venv, .venv, VENV, site-packages or dist-packages,
  in `src/` and in `main.py`: 10 of 10 show their sentence (on `afc1e92c` the F3 test fails for all five names).
- `python scripts/lint_ratchet.py check` at `0fa40f87`: OK ("no new ruff findings (7831 known; the baseline equals
  the tree)"). The E501 baseline of `src/telegram_bot.py` went from 157 to 150 with F6.
- The two slow files were not run again before this section was written; nothing this round changed is
  named in them.

### Unproven

- Nothing was tried on a phone or against Telegram: every screen and answer above is the test rig's.
- The five other slow files were not run on `afc1e92c` or here; the two that were run on `afc1e92c` were not run again on this round's code before this section was
  written.
- F1: the converted sites are the review's list and what a read of the provider modules found; no proof that no
  other operator sentence is raised as another type. A refusal is offered no Try again (fix round 1): for the
  sentences that pass with time (a quota, "temporarily overloaded") the operator sends the command again; whether
  those should keep the button is a design call nobody made. The usage limit's "Access returns …" was tested with
  one wording of the SDK's text.
- F1, Post for real: the test tells the check that the run is the review approved (QF-114) that it holds; the
  re-check behind it is the real one. Edit text: the fact check is replaced by one that raises; the budget's
  error it raises comes from the budget's own raise site.
- F2: the sentence is compared with `_fresh_start_words` for a queued and a set-aside topic; whether "Render the
  topic again from the queue" works in every state such a run's topic can be in was not tried.
- F4: the untimed grid is this round's own, and nobody has looked at an untimed heading without its count on a
  device. Measured in one zone (America/Edmonton); the tests assert the same in the test session's zone.
- F5: the sweep of the other heading comparisons was by reading (each uses a fixed clock, or reads the real clock
  for both sides with the same day rule), and by the four clock sessions above; not every hour of every day.
- F6: an update with neither a tap nor a message now returns at once; Telegram sends none, and no row is written
  for it (as before).
- S1: the wrapper recorded exit code 1 for the session that printed "161 passed, 3 skipped" and nothing else; a
  process of that wrapper was stopped by hand while it ran, and why the code was 1 is not known.
