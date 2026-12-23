# rc88 lane "queued": four recurring ledger classes and the Short's reason (2026-12-22)

Base v1.0.0-rc87 (40d9081c), branch claude/rc88-queued. One commit per class, then this note; review round 1's fixes
follow it. Measured on
committed fixtures, the committed fact sheets and the read-only production sample (34 runs, 2026-10-24 to 11-06;
counts only, nothing from it is committed). No model, network or paid call was made.

## 1. ui.cut_short (3 times in 3 runs): a progress card cut its text with room to spare

Root cause. The rule (card_ledger, rule 3) flags any "…" on a card under 3,000 characters. The progress card's only
"…" source with a word in front is the regeneration note: main.py stored it as
`clip_words(feedback["text"], 160)`, so every card that showed it (progress card, review card, review panel) showed
it cut at 160 characters, whatever room the card had. The Monte Albán ledger line ("cut at 'inhabited' with room for
2,366 more") is a 634-character card: the operator's 185-character note cut at 160. The other two ('blur',
'YouTube') are the same shape (notes past 160 characters).

What changed
- main.py: `regeneration_note()` stores the reason and the whole note (whitespace folded); the 160 cap is gone.
- src/telegram_pages.py: `shorten_plain(text, room)`: whole when it fits, else cut at the last sentence end that
  keeps half the room, else at a word end, with "…", in Telegram's displayed units.
- src/telegram_bot.py: `progress_mode(run_id, over)` and `_with_mode()`: both progress-card paths (send, update) draw
  the note whole and shorten it only by what the card is past `PAGE_ABOVE` (4,000 displayed units). The legacy review
  card (`_card_with_note`) keeps the note whole unless it would cost the narration its place ("[shortened:"), then
  gives the note the most room that keeps it (binary search, only on that rare path). The V2 review panel already
  fits a long note (test_ui01g_panel_followups, a 2,700-character note).

Tests (tests/test_rc88_card_note.py, all fail at base: `regeneration_note`/`shorten_plain` did not exist and the
long-note card was 6,600+ units): the three notes' shapes stored and shown whole with no ledger finding; a 6,600-
character note shortened at a sentence end with "…" to within 200 units of the page; the legacy card keeps the
narration whole with a long note.

## 2. script.caption_break (5 times in 4 runs): captions forced to end on a word that cannot end one

Is it the breaker giving up, or the sentence? The sentence. The 9:16 breaker (caption_construct.construct, freeze
cycle 8) is one dynamic programme over every burst of the sentence (window 10 words, every ladder rung), so a kept
closed-word end means no construction ends that caption on a phrase boundary. For the three sentences whose words
the ledger quotes (nominal timing, the lint's own plan):

| Sentence (start) | Boundaries the breaker read (caption_construct.boundary_classes) | Kept break | Why no legal break |
|---|---|---|---|
| Across those centuries, Rapa Nui ... | Across GLUE (closed word), those GLUE, centuries, FREE (clause), Rapa HARD (name), Nui WEAK, society FREE ... | "Across those \|" | "ACROSS THOSE CENTURIES," is 778 / 724 / 643 px at 80 / 74 / 66 px against the 640 px line: too wide at every rung, and three words have no two-row form (each row two words or more; no row ends on a closed word). |
| Inside Catherine Palace near Saint Petersburg, ... | Inside HARD (bond), Catherine HARD (name), Palace FREE, near HARD, Saint HARD (name), Petersburg, FREE (clause) ... | "Inside Catherine Palace near \|" | The legal cut is after "Palace", but "INSIDE CATHERINE PALACE" (a bonded lead-in and name) is 642 px at 66 px: 2 px over. "NEAR SAINT PETERSBURG," would fit (610 px). |
| ... rock layers that cooled between 94 and 100 million years ago. | cooled FREE, between HARD (hedge figure), 94 SEAM (range), and HARD, 100 HARD (unit), million HARD (unit), years HARD | "that cooled between 94 and \|" | The range and its figure group "between 94 and 100 million years ago." must show whole (unit and range bonds) and fit neither one line (1,041 px at 66) nor two rows ("AND 100 MILLION YEARS AGO." 714 px). |

The two Borobudur shapes ("Across |", "Abandonment followed the |") are not in any data this lane may read (the
production sample ends 2026-11-06); reconstructed sentences of those words set without a fault, so they are not
claimed here.

Two of the three are 2-3 px over the line budget at the smallest rung. Widening the budget or allowing a closed word
alone on a row would set them, but both are design rulings (K1, cycle 8 rounds 3-11), not a search fault, so they are
not changed here. The fix is the writer side, as the brief allows when no legal break exists:

- src/script_engine.py: `caption_break_findings` adds "unset" to each burst finding: the phrases that set at no size
  in the two constructions that would end it legally (cut before the closed word, or carried on to the next phrase
  boundary), each with how many letters too wide it is for one line at the smallest size. `caption_break_problems`
  says it ("“Across those centuries,” (about 1 letter too wide) is a phrase the captions must show whole, and it fits
  neither one caption line nor two rows at the smallest size. Use shorter common words in that phrase, or move part of
  it to another clause."). The narrow edit's instruction (REVISE_SYSTEM, CAPTION finding) now names that remedy (never
  a shorter name). The QF-150 guards (same word count, figures, other sentences) are unchanged.
- Measured: "Over those centuries, ..." and "In Catherine Palace ..." (the shorter words the finding asks for, same
  word count) clear the lint. Over the 34 production-sample narrations the lint finds 8 such breaks (the sample
  predates QF-150); every one of them now names its phrase, 2 to 25 letters over (six of the eight 2-3 letters
  over, e.g. "on whether architectural", "In the Germuş mountains"). Tests: tests/test_rc88_caption_break.py (fail
  at base: no "unset", no phrase in the message).

## 3. video.text_mismatch (3 times in 2 runs): on-screen text ahead of its narration

Inventory of the cards that carry narration-linked text: myth cards are timed to their words already
(card_composition._myth_timing: the correction is fully in when its first word is spoken); chapter cards are headings
at their act; quote cards are held (QUOTE_CARDS_ENABLED false) and match only a beat that says the quotation; the hook
frame and the beat graphics had no such rule.

Root cause (Borobudur, 20 Dec). "THE COMPLEX ALIGNS STRAIGHT EAST TO WEST" is 40 characters and 7 words, over both
hook frame limits (30, 6), so it was never the hook: it was most plausibly a beat graphic (the production render is
not available). A graphic whose best beat another graphic held went to any other beat scoring 2 points with it
(scene_planner.lock_narrative_graphics), an earlier one included (a region name is 2 points).

What changed
- src/scene_planner.py: a graphic is placed no earlier than the beat that says it most (the earliest of equals); with
  that beat taken it may follow on a later beat that says it, never lead (or it is dropped). The map's chapter
  fallback likewise looks only after its own beat.
- Review round 1 (R4, lander ruling): the first build also required the hook frame's claim to be said by the opening
  sentence. The reviewer measured it removing the hook from 5 of 5 eligible dev runs, and the Borobudur card could
  not have been the hook, so that rule is withdrawn: card_composition and the three QF-25 fixtures are as at base.
  The hook is a designed pre-roll (QF-25); its claim leads the voice by design.
- Measured on the production sample: graphic placements before/after over 34 runs (words.json beats, the runs' own
  graphics): 67 -> 67, none moved (the reviewer: 121 placements over 67 dev runs, identical).
- The Colossi instance ("Mount Rushmore Head 60 FEET" over a moai-like drawing) is closed by rc87: the Rushmore head
  is in reference_facts.INACTIVE (never selected; its cut-out failed the likeness gate at 40-58 %), and
  graphic_repair excludes a landmark a finding says is misread. No change here.
- Tests: tests/test_rc88_text_timing.py (a Borobudur-shaped plan: before {1: alignment card, 3: timeline}, after
  {3: timeline}; fails at base).

## 4. review.facts (5 times in 3 runs): the operator's corrections recur

Why the check passed the first Monte Albán pair: the caption gets the same tracing as the narration (trace_check
surfaces), but each surface is traced on its own, so a caption reading the slabs one way and a narration reading them
another each trace to a different fact, and nothing compares them. rc87's disputed_readings catches it only when
the fact sheet marked the two readings as conflicting. "Inhabited by Olmecs" passed on a fact of Olmec influence: the
model checker judged it, with no deterministic rule for who lived at or built a site.

What changed (src/trace_check.py, deterministic, on the whole published copy). Review round 1 (R2, R3, lander
ruling): both checks are ADVISORY. They never refuse a draft or the final copy; `copy_check_note` quotes each
sentence they find, with where it is and why, as the "🔍 Copy check" note on the review card (the live card and the
V2 panel's notes, V2_NOTE_KEYS), set at generation (script_engine) and again on the final copy
(main._verify_final_copy). The first build put them in check()'s refusals; the reviewer measured 5 false findings
in 75 real payloads (34 production-sample runs plus dev runs), each a refused run.
- `unsupported_attributions`: a sentence saying a named people lived at, built or founded the place ("X settlers
  once inhabited", "inhabited/built by the X", "home to the X") with no fact naming that people with that relation
  (verbs; for living there also its capital/city/town; for building also commissioned/ordered/under). Passed over:
  questions and readings; a capitalised sentence start the facts never capitalise mid-sentence ("Today farmers live
  ..."); timeline entries ("Timeline: 1954 - Museum established"); "building" (a noun as often), "established",
  "occupied"; a name after a place word ("Builders in Paola, Malta carved ..."); another thing after the verb
  ("built a new facility", "built an ... museum"); another sense ("lived closer in time to ...").
- `surface_disagreements`: a surface other than the narration that says what a named thing depicts (shows,
  represents, portrays) in words sharing none with the narration's, each resting on a different fact naming it (none
  on a tie), where one of the two facts is a marked reading (disputed, "read as", "thought to", "interpreted as"):
  two true facts about one set (the Nazca Lines' hummingbird and monkey) are not two readings.
- Acceptance: tests/test_rc88_review_facts.py. The first Monte Albán pair's shape (narration "Olmec settlers once
  inhabited ...", "Its Danzantes slabs depict war prisoners"; caption "the Danzantes show dancers ...") is named in
  the note and on the card, both sentences quoted; `check()` and `check_act()` pass it with a model that passes every
  claim; the operator's corrected copy gives no note. The reviewer's five real false findings and four adversarial
  true sentences pass (REAL_PASSES), and the Nazca shape is silent. They fail on the first build's tip (64279f82).
- Real data: refusals from these checks are 0 by construction (check() no longer reads them). Notes over the 34
  production-sample runs with their committed fact sheets: 0 (3 attribution agents, 17 depiction sentences read). I
  did not re-read the dev checkout's runs (the lane's gates keep it out of bounds); the reviewer's 5 dev and sample
  sentences are fixtures instead.

Out of code's reach: the second note ("leave the Danzantes out entirely and use another fact") is an editorial
choice; "Facts or wording" with no text (Hal Saflieni) names nothing to check; whether a fact sheet's facts are
themselves right; and a claim worded with no named people or no depiction verb.

## 6. A failed YouTube Short said only "status completed" (coordinator's addition, production 22 Dec)

Root cause. Upload-Post's status answer for the Short was "completed", with the youtube result's success False and its
reason in error_code and error_message. publisher.upload_post_said read only message / error / detail, so it fell
through to the answer's status, and the bot said "Upload-Post says it failed: status completed", twice (the second
after "Not there, post it"). The reason said YouTube's daily upload limit for Upload-Post's project was reached and a
retry before midnight Pacific Time fails again, so the operator could not know a retry was pointless. The failed
upload's own error also dumped Upload-Post's whole record into the row (it names the account's e-mail address).

What changed
- src/publisher.py: `platform_words` (a record's error_message, message, error or detail, as its first two sentences,
    since the cause is often the second; no link or e-mail address and nothing a removed link leaves, "(see )") feeds
  upload_post_said (a failed platform's words first), _status_reason and a partial
  publish's reasons. `daily_limit_until`: for error_code youtube_project_daily_upload..., the UTC time its message
  names, else the first midnight Pacific Time after the refusal (its upload_timestamp when the answer carries one,
  else when it is read). A failed Short row keeps "said" and "retry_after" (publish_short, a failed retry and, since
  review round 1 (R1), the status re-check: upload_status re-raised the refusal without them, so a re-checked
  "unknown" Short offered Not there again); `short_retry_after` reads them; repost_short refuses before
  the reset (a stale confirmation sends nothing). "Upload-Post reported no successful platform" now carries its
  words, not its record.
- src/posting_view.py: the "YouTube Short not found" card says Upload-Post's last word and, before the reset, when it
  resets (operator time, e.g. "02:00 ABT on 23 Dec") and that a retry before then fails again; "Not there, post it"
  is not offered until then (said why), 🔎 Check again is. The "That is not YouTube refusing it" advice is left out
  for this case (YouTube's own limit).
- main.py: Post Short now, the approval's Short notice, the review stamp, the status re-check's notice ("Upload-Post
  says it failed: ...", no longer "reports the upload completed") and Not there's replies add the same reset line
  (`_short_limit`).
- Tests: tests/test_rc88_short_reason.py, with a status answer shaped like production's (its address replaced by a
  placeholder): the reason and reset on the reply, the next card and Post Short now; Not there withheld and refused
  before the reset, offered after it; no address, link or "status completed" anywhere; the status re-check path (the
  reviewer's probe: it failed on 64279f82); the reset counted from the refusal's own time. No label added (all <= 28).

## 5. The ledger classifier over the production sample (read-only)

The file-borne findings of the 34 sample runs, classified as improve.collect_run does: video.picture_relevance 42
(15 runs), release.visual_checks 17, script.rounds 16, video.other 15, release.voiceover_rights 6,
release.ambient_bed_rights 6, video.picture_quality 4, video.picture_text 3, release.asset_rights 2, video.timing 1,
script.repetition 1, release.facts 1, video.framing 1, video.captions 1. None of the four classes of this lane is
in it: the sample ends 2026-11-06, before card ledgers (ui.cut_short), the caption lint (QF-150), the hook frame and
the operator-reason classes reached production. The counts this lane should stop are the ledger's own:
ui.cut_short 3 (all three are the note cap), video.text_mismatch 2 of 3 (the Borobudur graphic-placement class; the
Colossi one was closed by rc87), review.facts 1 of 5 shown to the operator before approval, not stopped (advisory:
the first Monte Albán pair's two corrections; the rest are editorial or empty), script.caption_break 0 by
construction: the five stay findings, now naming the phrase to
shorten, so the one narrow edit is better aimed (its success needs a model run to measure).

## Open risks (after review round 1)

- The progress card's "estimating…" ETA (shown when no finished one-go run with a review_proxy stage is among the
  newest 20 output folders, or, for a regeneration, none that also reused its voice) is read by the card ledger's
  rule 3 as ui.cut_short. The reviewer's measure: 0 of 71 dev card ledgers contain it (all 8 dev regeneration ledgers
  had a typical time); its production rate is unknown (production ledgers are not in the sample). Not changed (lander
  ruling: not now).
- The copy checks are narrow by design (named peoples with lived/built verbs; depicts/shows sentences against marked
  readings), and advisory: they inform the operator, they cannot stop a wrong attribution.
- The daily-limit code prefix and message format come from the coordinator's description of production's answer; the
  real answer was not in any data this lane may read.
- Integration (reviewer): trace_check conflicts with the docadapt and planner lanes; copy_check_note reads the raw
  published surfaces and needs no move into docadapt's trace_act (check_act no longer reads the copy checks).

## Review round 2 (polish)

Four small items from the round-1 re-review (MERGE, findings N1 to N4):

1. The copy-check note quotes the first three findings and counts the rest ("; and N more"). Test: 13 unsupported
   findings give a note quoting 3 with "and 10 more"; the legacy review card keeps its narration whole (no
   "[shortened:") and stays within 4,400 displayed units, which the reviewer measured an uncapped 12-finding note at.
2. A disagreement names each fact by its own first words (cut at a word end with "…", or "the fact sheet" when a fact
   has no text), never by an id the operator does not see ("fact F2").
3. Link stripping: "Visit www.x.com/help. Retry." becomes "Retry." (a sentence that was only its link leaves no stray
   point); "Media failed. See https://a.b/c. Try later." becomes "Media failed. Try later.".
4. Where the bot says the daily limit's reset in operator time, Upload-Post's own reset/UTC sentence is left out of
   its quoted words (check card, post/repost/recheck replies and notices, approval notice, review stamp), so the reset
   is said once. The stored upload_post_said keeps Upload-Post's words whole.

Tests: the rc88 files plus every test file that uses the touched functions, 55 files, `-n 4 --dist loadfile`: 1850
passed, 0 failed locally and 1850 passed, 0 failed with TZ=UTC0 (one known DeprecationWarning, '\e', as in round 1).
Lint ratchet OK.

Test-run note: under the default xdist distribution the run stalled on
test_qf81_lazy_carousels.py::test_a_carousel_drawn_at_its_slot_by_the_real_renderer_never_shows_an_ai_made_photo
(its worker grew to about 12 GB). The test passes alone in about 100 s, and after test_covers, test_qf126 and
test_qf152 in one process on this lane (95 passed). The same sequence on the clean base gives 1 failed, 94 passed: an
order problem that predates this lane, not caused by it. With `--dist loadfile` the run completes.

Open risks (round 2):

- without_reset drops any sentence of Upload-Post's words that says "reset(s)", "UTC" or "Pacific Time", only when
  the bot shows its own reset line; if every sentence matches, the words are kept whole.
- A fact is named by its first 48 characters at a word end, so a long fact reads shortened with "…".
