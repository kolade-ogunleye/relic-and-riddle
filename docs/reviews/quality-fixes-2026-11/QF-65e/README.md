# QF-65e: QF-65d follow-ups (compliance on live posting)

Source: the QF-65d review, non-blocking notes 1-4. Item 1 (a hold reason naming provenance.json when the run has none)
was folded into UI-01h (a2ed7fe1) and is not repeated here.

## Item 3: the ledger's rights_status, decided in one place (lander ruling)

`src/ai_label.ledger_rights(entry, name, pictured)` is the only place the ledger's `rights_status` is read for posting.
QF-65d's verification of a gone clip (`_ledger_scene`) calls it once every sha256 link holds and nothing in the clip is
AI. It no longer reads a licence field itself.

The rule:

- **verified**: `rights_status` is `"verified"`. A clip made from a photo also needs a complete licence record (below),
  as QF-65d already required.
- **passed with its licence record**: `rights_status` is `"unverified"` (the rights were not confirmed at render
  time), but the run's licence record for that source passes. That record is the ledger entry, written from the
  photo's credit at render time. It must have:
  - a licence on the posting gate's accepted list (`credits.license_allowed`, share-alike included);
  - the photo's source URL (one http(s) URL, or a source recorded as "Own work ...", as the operator's own upload
    records it; an `own_work` flag never stands in for it, review round 2 F1);
  - a source that is not excluded (`source_policy.blocked_source`);
  - the author and the title, when the licence asks for credit.
- **held**: anything else, so the rule fails closed. That covers a missing or unknown `rights_status`, and a licence
  record that is missing, not accepted, excluded, without its source URL, or without the credit its licence asks
  for. The clip stays untraceable, so the post is kept off Facebook and Instagram stays flagged. An unreadable
  ledger, a failed lookup or a checksum mismatch still holds before the rights are reached (QF-65d).
- Our own graphic with no photo in it passes only on its own `"verified"`. It has no photo licence to pass on.

Every decision is recorded with its reason:

- `assess_photos` returns it as `rights_decisions` (`file`, `decision`, `rights_status`, `license`, `source_url`,
  `reason`);
- `MetaPublisher.publish_photos` logs it and keeps it in the result and in each publication record (published,
  simulated, held).

A held clip's reason reaches the operator in the Facebook hold, for example:
"... scene_01.mp4 is missing, and provenance.json cannot verify it: the rights of scene_01.mp4 are not verified:
rights unverified, and the licence record of its photo has its licence (CC BY-NC 4.0) is not on the accepted list".

## Item 2: a gone clip's kind

- A guard test, `test_motion_apply_writes_ai_clips_only_as_motion_nn_with_their_anchor_frames`, checks three things:
  - `motion.apply` writes AI clips only as `motion/motion_NN.mp4`, each with its `motion_NN_anchor.png`;
  - main.py gives `apply` the run's `motion/` folder;
  - the verification takes every one of those paths for AI motion.
- Belt and braces: the verification also takes a clip made from a `<name>_anchor` frame for an AI motion clip,
  whatever folder its path names (`ai_label._motion`). Before, only `motion/` or `motion_` counted.
- A clip neither under the run's `parallax/` (`scene_NN`) nor our own `graphics/` (`graphic_`) was already
  untraceable ("it does not show what made ..."), and that is unchanged.

## Item 4: a credit withdrawn after render

QF-126's posting credit gate did **not** cover a withdrawn credit, so it is fixed and fails closed:

- When a carousel photo's credits.json entry was gone, the gate credited the photo from the ledger's render-time
  record and posted the carousel.
- A licence later changed to one not accepted, or an excluded source, was never checked at posting.
- A Story frame whose photo's entry was removed passed the frame credit check.

`credits.withdrawn_credit(photo)` reads the photo's credit as credits.json records it today, beside the photo or
along a derived copy's lineage. The entry is looked up in `images`, then in `rejected_by_review`. A review rejection
(the vision review's, or the operator's /drop) is about content fit, not rights (lander ruling, round 2), so it
withdraws nothing by itself. The credit counts as withdrawn when:

- the entry is in neither list of a readable credits.json;
- the entry now has no licence, or a licence not accepted;
- the source is now excluded.

Three places call it:

- `_carousel_request` for each photo a slide shows;
- `_ledger_credited_carousel` for slides without a record, on each photo of the episode the ledger names that is
  here;
- `story_credit_report` for each Story frame (the posting check in `_post_photos`, and the release report).

Two things withdraw nothing:

- A credits.json that cannot be read. The ledger then decides, as QF-126 round 2 ruled.
- A picture whose own lineage record names no source, such as an illustration.

## Measurements

Run: `python docs/reviews/quality-fixes-2026-11/QF-65e/measure.py <repo root> [--code TREE]`.

- `<repo root>` is the checkout whose `output/run_*` are read, read only. The lander runs it with the development
  checkout.
- The code measured is the tree holding the script, or `--code`.
- The synthetic cases need nothing gitignored. They are built by `tests/qf65e_cases.py`, the same builder the tests
  use.
- before.json is the parent (int6 1de47495) with this script; after.json is this row. Both are committed here.

### Synthetic (each case as a Story and as a carousel)

| | before | after |
|---|---|---|
| item 3: cases matching the ruling (of 14) | 0 | **14** |
| item 3: decisions recorded (of 28 posts) | 0 | **28** |
| item 3: fail-closed cases posted to Facebook | 8 of 20 posts | **0** |
| item 2: anchor-frame clip under parallax/ held as AI (of 1) | 0 (posted) | **1** |
| item 4: withdrawals caught by the posting gate (of 5) | n/a (no check) | **5** |
| item 4: credits that must still pass (of 3) | n/a | **3** |

- Before, item 3's fail-closed cases split two ways:
  - Posted to Facebook as verified: the excluded source, the missing status, the unknown status, and an `own_work`
    flag beside a source that is not a URL ("see note").
  - Held without a rights decision: the missing licence, the licence not accepted, the missing source URL, the
    missing author, an `own_work` flag with no source, and "verified" with no source URL. QF-65d's own licence check
    held them.
- Before, the three "unverified" passes and the verified control posted with no decision recorded.
- Item 4: the 5 withdrawals are entry removed, licence changed, licence removed, source excluded, and an entry in
  `rejected_by_review` whose licence is not accepted. The 3 that must pass are the credit kept, an entry in
  `rejected_by_review` with an accepted licence, and a credits.json that cannot be read (left to the ledger).

### Development runs (50 run folders, read only)

| | before | after |
|---|---|---|
| photo posts (Story sets, carousels, Facebook's carousel copy) | 90 | 90 |
| sent to Facebook | 84 | **84** |
| kept off Facebook | 6 | 6 |
| kept off without a reason | 0 | 0 |
| Instagram flagged | 66 | 66 |
| the same without Facebook's carousel copy: total / posted / held | 64 / 59 / 5 | 64 / 59 / 5 |
| rights decisions recorded | 0 | **69** (61 verified, 8 passed with their licence record) |
| item-4 gate, recorded slides: photos named / here to check / flagged | n/a | **94 / 94 / 0** |
| item-4 gate, carousels without slide records (ledger-credited): photos named / checkable / flagged | n/a | **342 / 342 / 0** |
| photo posts the item-4 gate flags as withdrawn | n/a | **0** |

- No real photo post changes. The 6 posts kept off Facebook keep their reasons:
  - Kailasa, 2 posts: no video record, and the ledger lists an AI motion clip.
  - Odessa catacombs, 1 post: no video record.
  - Roman concrete, 3 posts: no video record.
- 35 ledger entries are not "verified":
  - The 8 public-domain scenes the QF-65d review found are decided per the ruling. Each is **passed with its licence
    record** (Public domain and a Commons page), and the posts that show them stay posted:

    | run | clip | source |
    |---|---|---|
    | greek_fire_siphon_1792735284_short | scene_01 | File:Greekfire-madridskylitzes1.jpg (Madrid Skylitzes) |
    | greek_fire_siphon_1792735284_short | scene_06 | File:Greekfire-madridskylitzes1.jpg (Madrid Skylitzes) |
    | greek_fire_siphon_1792735284_short | scene_08 | File:MadridSkylitzesFol34v.jpg (Madrid Skylitzes) |
    | greek_fire_siphon_1792735284_short | scene_11 | File:Greekfire-madridskylitzes1.jpg (Madrid Skylitzes) |
    | richat_structure_sahara_eye_1792737039_short | scene_06 | ...Mauritania_(iss069e005536).jpg (NASA, ISS) |
    | richat_structure_sahara_eye_1792737039_short | scene_07 | ...Mauritania_(iss069e005471).jpg (NASA, ISS) |
    | richat_structure_sahara_eye_1792737039_short | scene_09 | File:ISS-59_Richat_Structure_(2).jpg (NASA, ISS) |
    | richat_structure_sahara_eye_1792737039_short | scene_10 | File:ISS-59_Eye_of_Sahara_with_the_Richat_Structure_in_Mauritania.jpg (NASA, ISS) |

  - 27 are never consulted, because no post depends on the ledger for them:
    - 14 are the long Richat run's source photos. No photo post of that run has a still without a record.
    - 12 are clips still on disk, judged by their own record: trepanation x11 and Colossi of Memnon x1.
    - 1 is Kailasa's motion_01. That run has no video record, and is held as AI.

## Known limits

- The ruling's licence record is the ledger entry, written from the photo's credit at render time. A credit
  withdrawn since then is item 4's job, at the posting gate.
- A credits.json that cannot be read withdraws nothing. The ledger's record then decides (QF-126 round 2).
- A photo whose entry was removed but whose file was deleted too is found as withdrawn only through a carousel's or
  frame's record. Slides without a record are checked on the episode's photos that are here.
- measure.py reads a recorded path as recorded, else under `<repo root>` by its last `assets/` or `output/` folder,
  so a sample copied from another machine is checked rather than skipped; the gate counts say how many were here to
  check. The live gate reads recorded paths as recorded (it runs on the machine that recorded them).
- A derived copy whose lineage record is gone, in a folder whose credits.json can be read but does not list it, was
  credited from the ledger before. Now it is held as withdrawn: nothing today says it is credited, so the gate fails
  closed. `test_an_unread_credit_entry_asks_what_the_ledger_records_for_that_photo` (QF-126) now expects this hold.
  No development photo post is affected: 0 photos flagged on either path.
