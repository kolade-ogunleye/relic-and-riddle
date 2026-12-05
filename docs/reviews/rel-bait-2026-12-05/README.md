# Release additions: bait check and per-platform caption variation (2026-12-05)

Branch `claude/rel-bait` on int6 `ee923581`. Rules: Meta demotes posts that explicitly ask for comments, shares,
votes, tags or reactions, and clickbait (withheld information, "You won't believe", all caps or excessive
exclamation marks); a genuine question is allowed (FB-TEXT-POSTS-SPEC-2026-12-05, section 1). Duplicates are demoted
on every platform (POSTING-STRATEGY-2026-12-05, item 5). Lander ruling: carousel slide 7 keeps a genuine,
thought-provoking question with no explicit "comment" ask.

## What changed

### Feature 1: the bait check (`src/bait_check.py`)
- `bait_findings(text, shouting=True)`: one function for every text we post. Kinds:
  - `ask`: the existing `script_engine._BAIT_PATTERNS` (react, vote, share to N people, share if, tag, set replies)
    plus comment asks ("weigh in ... in the comments", "let us know in the comments", "share your thoughts in the
    comments", "comment below" once the direction word is gone, "leave a comment", "... and tag a friend").
  - `clickbait`: "you won't believe", "you'll never guess", "will shock you", "wait for the end", "the answer will
    surprise you", "find out why in the video", a sentence that stops on "this..." / "saw THIS", and similar.
  - `shouting`: three or more all-caps words in a row (Roman numerals and two-acronym pairs such as "NASA JPL" do not
    count), a shouted sensational word ("INSANE"), "!!" / "?!" / "???".
  - Credit lines and hashtag-only lines are never read. Display lines drawn in capitals by design (slide headings,
    Story kickers and title lines, cover lines) are read for asks and clickbait only.
- `strip_bait(text)`: deterministic removal where safe: a sentence that starts with the ask or the teaser is dropped
  whole; an ask that leads into a question keeps the question ("Tell us in the comments: who built it?" ->
  "Who built it?"); "!!!" -> "!". It never empties a field and never rewrites capitals; what remains goes to the
  one-edit path (the copy edit).
- Wiring:
  - prompts (`USER_PROMPT_TEMPLATE`, `VERIFIED_USER_PROMPT_TEMPLATE`): the bait rule names comment asks, clickbait and
    capitals; slide 7 is a "closing question slide" with "no ask to comment"; the first comment is a genuine question
    with no ask to comment. The copy edit's rules come from the same template (`_field_rules`).
  - `normalize_copy`: strips bait from caption, carousel caption, first comment, Story and carousel slide bodies.
  - `validate_structure`: every public text through `bait_findings`; problems keep the "Engagement bait in the
    <field>" prefix, so `copy_problem_fields` sends them to the copy edit (one edit, not a rewrite).
  - publish time (`publishable.envelope_metadata`, `carousel_base`): the same strip, so the card shows and Approve
    sends the same text (older runs, cached scripts and operator edits included); `post_problems` holds any bait
    left (`check_envelope`, `carousel_post_base` raise; the card's "Also posted" list says why first).
  - the companion manifest (`multi_format`, `companion_posting.json`): its Facebook text no longer appends
    "Weigh in with your thoughts in the comments."; it is the Facebook text the publisher derives.
  - curated script `data/scripts/derinkuyu_underground_city.json` slide 7: "Tell us in the comments and follow for
    more history." -> "Who do you think first dug these tunnels, and why?" (heading "YOUR THEORY?" kept).

### Feature 2: per-platform caption variation (`src/platform_copy.py`)
- `platform_captions(caption, title)`: deterministic; the same sentences, hashtags line, credit lines and AI
  disclosure on every platform, nothing written:
  - Instagram: the caption as written.
  - Facebook: a label line (the Reel title, emoji removed), then the caption (the peer pattern, spec section 2).
  - YouTube Short: the first body paragraph first (the place and context), then the curiosity line, then the rest.
  - TikTok (for QF-152's cross-post, `publisher.tiktok_fields`): the genuine question first.
  - fallbacks in each platform's order when a rule does not apply or repeats another platform's text (a caption
    written as one line: its first sentence is the curiosity line; a one-sentence caption: "<title>: <caption>" for
    the Short, the title as a closing line for TikTok); the caption limit (2,200) is kept. Only a one-sentence caption
    with no title is held.
- `publisher.reel_fields` gains `facebook_caption` (Upload-Post `facebook_description`, the direct Facebook
  publisher's `description`); `youtube_short_fields` uses the Short's order; the Facebook carousel grid gets its own
  order when its text would otherwise equal Instagram's (`facebook_grid_caption`).
- The card shows every string (`card_copy` label `reel.facebook_caption`, allowlisted under `caption`), the
  "Also posted" list says the Facebook and Short texts as their changes to the caption, and `credit_texts` checks the
  Facebook text's credits too.
- Gate: `identical_pairs` / `check_distinct`; `post_problems` fails a publish envelope (Reel: Instagram, Facebook,
  Short, TikTok; carousel: Instagram, Facebook) with identical text.

## Measurements (dev runs, read-only)
Inputs: every `output/run_*` with a `verified_script.json` in the development checkout (37 of 50 run folders; the
other 13 hold no script). Scripts in this folder, run as
`python measure_bait.py <output dir> <repo>` and `python measure_variation.py <output dir> <repo>`.

| Measure | before | after |
|---|---|---|
| Bait phrases in the script copy (title, captions, first comment, share line, poll, slides, Stories, cover) | 1 | 0 |
| Bait phrases in the companion manifests' platform texts | 33 | 0 |
| Bait left for the copy edit (could not be removed safely) | - | 0 |
| False positives on the 37 scripts' copy (read by hand: all 34 hits are explicit comment asks) | - | 0 |
| Identical-caption platform pairs per Reel (Instagram, Facebook, YouTube Short) | 111 (3 per run, 37 runs) | 0 |
| ... with the TikTok cross-post added | 222 | 0 |
| Identical Instagram/Facebook carousel captions | 0 (every carousel caption said "swipe") | 0 |
| Reels or carousels the new gate would hold | - | 0 |

- The one script hit: `run_richat_structure_sahara_eye_1796046522`, carousel slide 7: "What ancient landscape makes
  you feel smallest? Share your thoughts in the comments." -> "What ancient landscape makes you feel smallest?"
- The 33 manifest hits: "Weigh in with your thoughts in the comments." (and the older "... in the discussion
  below.") that `multi_format` appended to every Facebook companion caption.
- "After" for the manifests is the text the new code writes (the derived Facebook text of the stripped caption).

Example, `run_wieliczka_salt_mine_1792974672` (each platform's first line):
- Instagram: "Centuries of subterranean carving created a massive sanctuary hidden beneath Poland. ⛏️"
- Facebook: "Poland's Underground Salt Cathedral" (then the Instagram caption)
- YouTube Short: "The Wieliczka Salt Mine is located in the town of Wieliczka, near Kraków in southern Poland. ..."
- TikTok: "Would you descend hundreds of meters underground to explore these salt chambers? ✨"

## Tests
`tests/test_rel_bait_2026_12_05.py` (54 cases; every one fails on `ee923581`: the modules, `facebook_caption`,
`tiktok_fields`, the comment-ask and clickbait findings and the prompt wording do not exist there).

## Open
- The share line ("Send this to the caver you know, and follow for the next relic") is kept: the 2026-10-25
  operator decision treats a share to someone in particular as not bait. Meta's guideline names explicit share
  requests; the lander may want to rule on it.
- The first comment is still the same text on every platform (the brief scoped captions); the content ledger row
  covers repeats across posts and kinds.
- The Facebook label line repeats the Reel title that Upload-Post also sends as `facebook_title`.
