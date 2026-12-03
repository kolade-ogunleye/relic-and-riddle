# Layout c8 round 10 (2026-12-02): whole-fit cap reverted, credits gate, masthead wrap

Lander ruling on the blind A/B/C (queue\ABC-RESULT-layout-c8.md): A ships (round 8's cover-scale fit).
No API call, no spend, no production write, no .env read.

## 1. Revert of the whole-fit cap
- Code: 07e4d362. It reverts only the cap from f0874a97 (src hunks: held_window's cap, whole_in, drawn_size,
  held_box, held_subject's whole box, the Story held inset and its `held`/`whole_fit`/`subject_drawn` records) and all
  of cb8cbb18 (the whole-fit guards). The held_window test is back to its round-8 form.
- f0874a97 also carried lean-code deletions: the switches and the agreement path. Those stay deleted, as in bb49dd96.
  `git diff c28f3d3a -- src` now holds only the lean code: the switches, the agreement path and subject_boxes.py.
- `git grep -nE "ZONED|STORY_COPY_BUDGET" -- src tests` gives 0 hits.
- **Identity:** the reverted tree was exported to scratch and rendered with the re-reviewer's harness
  (rereview-layout\mk_social.py). It was compared with the re-reviewer's c28f3d3a renders
  (rereview-layout\r\tip_*):

| set | PNGs pixel-identical | record (JSON) fields differing |
|---|---|---|
| marker default | 88 / 88 (same_mdef.txt) | 0 |
| marker second | 88 / 88 (same_msec.txt) | 0 |
| real default | 88 / 88 (same_real.txt) | 0 |

  This covers carousel, FB and Story. The marks follow from it and equal round 8's: type on the subject 0; band tops
  IG 900/1080, FB 747/927, Story 812/970; masthead after re-encode min 6.97. hero_photo.py is unchanged. The
  visual_engine.py diff is comments only, and placement_focus returns subject_focus. So cover picks are unchanged
  (0 differ).
- **Motion guards** (tests\test_layout_c8_r9.py): 6 pass on HEAD, and each revert fails (revert_motion_guards.log):
  - then_marker_leaves: 4 failed;
  - now_before_landing: 2 failed;
  - then_lead_and_short_fade: 2 failed.
- **Restatements** (dated 2026-12-02, r10):
  - test_layout_c8_r6: the credited frame withholds even "Stone doors." (ink foot 819 > budget 788, measured), so
    the drawn case uses the same frame on a photograph that asks no credit (foot 677).
  - test_no_cut_text: no poll frame is drawn (QF-80), and LONG is withheld whole on every frame. The test now uses
    a short body that the budget draws.
  - test_still_layout Antikythera: the signed slide-2 body is withheld whole by the budget. The test asserts the
    body is drawn whole, or withheld whole with its record.
  - The other round-9 CI failures (r3 untrusted Story full-bleed, r3 masthead header band, r7 plate no lid) were
    caused by the inset. They pass after the revert, with no restatement.
- The CRLF evidence files (r9: an_f_def/an_f_sec/summary_*; also r4/r8 cmp_*, hero_r4.json) were LF in the index
  and CRLF only in the working tree. They are re-saved as LF, so `git ls-files --eol` shows 0 w/crlf under
  layout-c8-2026-12.

## 2. Credits gate: the Story 02 reveals of 1793272675 and 1793474843
- **Root cause:** both reveals draw richat_structure_sahara_eye\19_commons.jpg. That is NASA ISS030-E-12516:
  "Public domain", Commons category "PD NASA", attribution_required false.
- **The credits rule** asks no credit of it:
  - `credits.needs_attribution` requires one only for CC BY / BY-SA, or where attribution is required;
  - `multi_format.story_credit` says public-domain and CC0 photos need none;
  - QF-57 (operator ruling, Option A) accepts PD-NASA as a worldwide basis.
- The frame records `required: false, reason "licence asks for no attribution"`.
- The post carries no credit for this photo anywhere, and that is consistent across the post:
  - the carousel/FB slides 03-04 (272675) and 01-02 (474843) that draw it carry none;
  - the run's description credits only its CC BY photos (credits.asset_attribution).
- Every other Story frame on the corpus (10 of the 12) asks a credit and draws it.
- So this is not a drawing defect. The credit is legitimately absent under the rule.
- Courtesy credit for PD (NASA's media guidelines ask acknowledgement, not as a licence term) would be a change to
  the credits policy. That is the operator's call, and it is not built here.
- **Test:** tests\test_layout_c8_r10.py, on the shipped zoned path, covering the hook and the reveal. A CC BY frame
  must draw its credit, in its record and as glyphs in its box on the ink (the ink reads 24, the glyphs 177). A PD
  frame must record the rule. The release gate must hold a reveal that lost its credit.
- **Mutations** (mut.log), each of which fails the file:
  - credit_not_drawn: 2 failed;
  - pd_rule_for_all: 3 failed;
  - gate_trusts_record: 1 failed.

## 3. Masthead wrap on the 1793272675 carousel
- The two-line "RELIC & / RIDDLE" is the ruled STACKED form. This is cycle 6 M1, kept by captype F7
  (HANDBACK-captype-c8 item 5): a carousel cover stacks where the one-line form breaks masthead.hook_ratio_max.
  Here the one-line ratio is 0.971 over the 0.78 token, and the stacked ratio is 0.53.
- The ruled form is one form per post, with a whole-post fallback to the one-line form when any slide's stacked mark
  fails masthead.stack_check. The Instagram cover's stacked mark fails: it reads 6.97 after the re-encode, against
  the one-line form's 7.2.
- Drawn by production's own entry (board_decks.production_deck -> generate_carousel_sequence; deck_mast.py), every
  slide of both copies draws the ONE-LINE form (deck_272675_masthead.txt).
- The blind test's frames came from the per-slide replay (_render_carousel_slide), which never makes the deck's form
  decision. That replay shows the cover's own stacked choice next to one-line interiors.
- No fix: this is a ruled form, and the shipped deck draws one line.
