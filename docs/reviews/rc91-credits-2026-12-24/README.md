# rc91: short captions with one credit line, and a public credits page

Owner's decision, 2026-12-24. How it works and how to connect the host: `docs/credits-page.md`. Off by default.

## Design in short

The stored copy of a post keeps its full credits, so every existing check of it (release gate, music rights, envelope,
carousel) runs unchanged and stays the fallback. The review card records a second form beside it, `short_copy`, and
Approve covers both. The second form is chosen at the slot, only when the credits page has just been read over HTTPS and
shows every credit of that version whole. So the release gate, `src/audio_provenance.py` and `src/multi_format.py`
needed no second rule for the short line; `credits.credit_carried` got the one new way for a text to carry a credit: its
exact line together with the page it names.

## Caption lengths, 20 real runs

The newest run of each topic, development and the production sample, newest first (`measure.py`; counts in
`measured.json`, the texts are not in the repository). Characters are the larger of code points and UTF-16 units. These
captions were written by the old, longer prompt and are cut by whole sentences only; the shorter prompt has not been run
(no paid calls), so its effect is not measured.

| Text | Limit | Median before | Median after | Worst before | Worst after | Within the limit | Within 400 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Facebook Reel | 400 | 1,940 | 335 | 2,101 | 453 | 19 of 20 | 19 of 20 |
| Instagram Reel | 480, aim 400 | 1,938 | 408 | 2,098 | 529 | 19 of 20 | 8 of 20 |
| YouTube Short | 480, aim 400 | 1,982 | 449 | 2,150 | 529 | 19 of 20 | 7 of 20 |

Facebook's short text reads as Instagram's: hook, sentences, question last, and no title line. A post without a credit
line has one hashtag fewer on Facebook, so that the two are not the same text.

A caption that does not name everyone carries the page's address itself, on Facebook too, and the gate refuses one that
does not. One sample credits "6 photos" without a name because the records of all six name no author.

The one over the limit has four photographers on 2.0 and 3.0 whose recorded names include their home towns, and a music
credit: the required names win and the card says by how much it is over. Two more runs were passed over because no short
line may be written for them (a photo whose author is not named, or not credited completely); they keep the full credits.

## Checks

| Point | How it was shown |
| --- | --- |
| Off: nothing changes | The review-card record (every posted string) of 94 real runs and the writer's prompts have the same SHA-256 on the base (7d6bc67a) and here |
| Earlier approvals post as approved | `test_a_card_from_an_earlier_release_posts_exactly_as_approved`, with the page on and live |
| Rollback | rc89's own code, given a database this code wrote with an approved short form, built the envelope with the full credits and found no approval problem (run by hand, outside the suite) |
| Fail safe | 404, a page that lost a credit, a changed address, the setting emptied after approval: full credits each time |
| The page's content is checked | Nine kinds of wrong page, each refused; a perfect line over a poor page is refused |
| Never without a credit | A line with a name, a licence or the address missing is not posted |
| Push | Against a local bare repository: only this channel's section changes, neutral author, an overtaken push is redone, never forced |

The new tests are in `tests/test_rc91_credits_page.py`; they cannot pass on the base, which has neither module.

Run on Windows: 91 test files around posting, review, settings and prompts (3,405 tests), then four files in
UTC. Three tests named faults of this change, all fixed here: two notices without buttons, a scheduler interval another
test tells jobs apart by, and a function name the voice gate's scan reads as an upload. The whole suite was started and
stopped at 8 % for its length; CI has to run it.

## Known limits

- Nothing was sent to GitHub, Upload-Post or Meta. Two readings rest on Upload-Post's documentation alone: that
  `facebook_first_comment` replaces `first_comment` on Facebook for a Reel, and that `first_comment_posted` and
  `warnings` say what became of it. The first live post should be looked at.
- A photo on a licence older than 4.0 whose record names no author keeps its whole post on the full credits.
- The carousel's card shows the length with the credit line of every photo its slides may use; the line itself is written
  at the slot for the photos on its slides.
