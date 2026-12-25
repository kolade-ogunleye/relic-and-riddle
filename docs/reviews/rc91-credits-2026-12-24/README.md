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
| Facebook Reel | 400 | 1,940 | 376 | 2,101 | 487 | 17 of 20 | 17 of 20 |
| Instagram Reel | 480, aim 400 | 1,938 | 391 | 2,098 | 500 | 19 of 20 | 12 of 20 |
| YouTube Short | 480, aim 400 | 1,982 | 431 | 2,150 | 500 | 19 of 20 | 5 of 20 |

Two of the 20 keep a sentence between the hook and the question; the others keep hook and question. Over all 89 Reel runs
that get a short form, 7 keep a sentence and 76 are within Facebook's 400. The reason is arithmetic: the credit line with
the address has a median of 154 characters (at most 291), a hook of these runs about 90 and a question about 80, and
their sentences are long. The new prompt asks for at most 245 characters with the hashtags, which leaves that line its
room.

The three over the limit are Roman concrete (487), Unfinished Obelisk (424) and Derinkuyu (405): the names their licences
need and whole sentences win, and the card says by how much. Two more runs were passed over because no short line may be
written for them (a photo on 2.5 whose author is not named, and one not credited completely); they keep the full credits.

Facebook reads as Instagram does: hook, sentences, question last, with one hashtag fewer so that the two are not the same
text. "6 photos" stands where the records of all six name no author.

## Checks

| Point | How it was shown |
| --- | --- |
| Off: nothing changes | On 94 real runs the review-card records and 14 whole Upload-Post requests a run (Reel, documentary, Short, gallery, TikTok, first comments included; as built and as approved) have the same SHA-256 on the base (7d6bc67a) and here, and so have the writer's prompts |
| Earlier approvals post as approved | `test_a_card_from_an_earlier_release_posts_exactly_as_approved`, with the page on and live |
| Rollback | rc89's own code, given a database this code wrote with an approved short form, built the envelope with the full credits and found no approval problem (run by hand, outside the suite) |
| Fail safe | 404, a page that lost a credit, a changed address, the setting emptied after approval: full credits each time |
| The page's content is checked | Nine kinds of wrong page, each refused; a perfect line over a poor page is refused |
| Never without a credit | A line with a name, a licence or the address missing is not posted, on any platform |
| The independent review | F1 to F9 are fixed, each with a test in the same file; F3 went with the credits comment it was about |
| Push | Against a local bare repository: only this channel's section changes, neutral author, an overtaken push is redone, never forced |

The new tests are in `tests/test_rc91_credits_page.py`; they cannot pass on the base, which has neither module.

The posting, review and settings test files run with this change; the whole suite has to run in CI.

## Known limits

- Nothing was sent to GitHub, Upload-Post or Meta: the first page and the first post should be looked at.
- A photo on a licence older than 4.0 whose record names no author keeps its whole post on the full credits.
- The carousel's card shows the length with the credit line of every photo its slides may use; the line itself is written
  at the slot for the photos on its slides.
