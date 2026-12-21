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
