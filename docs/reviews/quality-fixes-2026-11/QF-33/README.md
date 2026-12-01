# QF-33: music safe from Content ID claims

Finding (project review 2026-11-05, "Monetization and policy"): the CC BY music from Freesound and Jamendo had no
Content ID clearance field. The review marked the specific tracks' registration [UNVERIFIED], but the risk class is
real.

Measured with `python docs/reviews/quality-fixes-2026-11/QF-33/measure.py <repo root>`:
- `measurements_base.json` is the base at 8fa4a28b;
- `measurements.json` is this commit.

`real_data.py <repo root> <sample root>` runs the check on the production sample's recorded beds, read only, and
writes counts only (`real_data.json`).

## What changed

- **`data/music/content_id.json` (new, tracked, no host writes it, like `rotation.json`).**
  - Every one of the 24 library tracks has a record:
    - licence, licence URL, source and source URL;
    - `registered` (yes / no / unknown) with `registration_basis`;
    - `content_id_safe` and `basis`;
    - `would_settle` and `scope`.
  - The 12 rotating tracks (QF-84's set) were audited on 2026-11-30 from public pages; the table is below.
  - The 12 others are out of rotation (9 retired, 3 unreviewed). They are recorded as unknown, not audited.
  - `library.json` is byte-identical to the base, for QF-84's deployer reason.
- **`music.content_id_status(track)`.**
  - A track is safe only when all of these hold:
    - its record says `content_id_safe: true`;
    - it is `registered: "no"`, with recorded evidence;
    - its licence allows commercial use.
  - Not safe:
    - a record that claims safety with an unknown registration;
    - a track the register does not list;
    - a generated score;
    - a missing register.
  - Unknown counts as not safe.
  - The /music approval card now says "Content ID: not cleared" for a track that is not cleared.
- **Release gate: a `music_content_id` check on every video** (`release.music_content_id_check`).
  - **Platforms checked.** It applies to the monetised platforms a post reaches. These are in
    `config.MONETISED_PLATFORMS`, a new setting whose default is `facebook,instagram,youtube`, so it fails closed.
    It is documented in `.env.example`.
    - A Reel reaches Facebook and Instagram, plus YouTube while `YOUTUBE_SHORTS` is on.
    - A documentary reaches YouTube.
  - **When it fails.**
    - Any bed source that is not safe fails the check, which names the track and the reason.
    - So does a missing bed rights record, or a bed with no recorded source.
  - **When it passes.**
    - The locally synthesized drone passes.
    - So does a post that reaches no monetised platform.
  - **On the review card.** The reason appears through `plain_block_reasons` as, for example: "Music Content ID: Not
    cleared for Content ID on monetised facebook, instagram, youtube: Mysterious Ambient: Content ID registration
    unknown (unknown counts as not safe)".
- **CC BY credit line.**
  - **Carried everywhere: already closed by QF-126 (11b5e81).**
    - `credits.required_credits` asks for each CC BY track's complete line.
    - The gate's `licence_credits` check holds a post whose line is missing from any platform's text: the
      caption, the YouTube description, or the documentary.
  - **Same text rules as the photo credits: fixed here.**
    - `music.credit_line` now prints the title through `credits.credit_title`, sanitised and capped at 60, and the
      author through `sanitise_credit_text`, as `asset_attribution` does for photos (QF-42).
    - Before this, an uploader's link, handle or hashtag in a track title was posted as it was, because
      `credit_line_problems` reads only 📷 lines.
  - **Lines changed.**
    - Library: 1 of 24, the retired "Sad heaven piano #3", which becomes "3".
    - Production sample: 0 of the 10 tracks in recorded beds.
    - Rotating CC BY lines: none changed (9 of 9 still complete).

## Measurements (base -> fix)

| Measure | Base | Fix |
|---|---|---|
| Tracks with a Content ID record | 0/24 | 24/24 |
| Rotating tracks recorded safe | 0/12 | 0/12 (none can be shown safe: see the audit) |
| Reels held, one per rotating track, at the shipped default | 0/12 | 12/12, with the reason on the card |
| Drone-only Reel held | no | no |
| Credit with a link and a handle in the title keeps them | yes | no |
| Rotating CC BY lines complete (title, track link, licence, licence link) | 9/9 | 9/9 |
| Production sample (real_data.py): beds held by the music check | (no check) | 34 of 34 beds (10 tracks; all use library music) |

**Operator impact.** At the shipped default, every Reel with library music is held at the release gate until one of
these happens:
- a track is cleared and recorded;
- `MONETISED_PLATFORMS` is narrowed;
- the music changes.

This includes runs waiting for review when it deploys. The drone is unaffected. See the hand-back for the decision.

## Audit of the rotating set (2026-11-30, public pages only, read-only)

Policy context:
- **YouTube.** The Content ID eligibility page (support.google.com/youtube/answer/2605065) makes these ineligible:
  - Creative Commons, public-domain and non-exclusively licensed material;
  - sound beds.
- **Meta.** Rights Manager reference files need exclusive rights. This is from the search-indexed text of
  facebook.com/business/help/389834765475043, which did not render when fetched.
- **Freesound.** Its FAQ says Freesound sounds do get claimed through Content ID.
- **Jamendo.** It registers its artists' tracks with Content ID itself (support-artist.jamendo.com/youtube-content-id)
  and marks them with an ID icon.

Wrongful registrations happen: track 3 below has a documented one. So the rules alone do not make a track safe.
Public pages cannot show whether a fingerprint exists today.

| # | Track (file) | Creator | Licence (page now) | Source | Registered | Basis | content_id_safe |
|---|---|---|---|---|---|---|---|
| 1 | mysterious/mysterious_ambient | dlolbful | CC0 1.0 (matches) | Freesound 494319 | unknown | no mention of YouTube or claims; no evidence of distribution found | false |
| 2 | mysterious/mystery_ambient_documentaries_mysterious | UNIVERSFIELD | **page deleted, profile 404: licence no longer verifiable** | Freesound 697084 | unknown | commercial catalogue (Pixabay ambassador, Patreon licensing); Pixabay says some contributors register Content ID | false |
| 3 | mysterious/soundscape1_freesound_wav | Thoribass | CC BY 4.0 (matches) | Freesound 320839 | **yes (historic)** | a derivative ("Cotton") was registered with Audiam, and YouTube claimed uses of this sound; the claim was later released, current state unknown | false |
| 4 | epic/epic_orchestra | edtijo | CC0 1.0 (matches) | Freesound 218744 | unknown | nothing on the page or profile; comment pages 1-2 of 11 show no claims | false |
| 5 | epic/epic_heroic_orchestral_dramatic | SoundFlakes | CC BY 4.0 (matches) | Freesound 423499 | unknown | "completely royalty free"; has a YouTube channel; no evidence of registration | false |
| 6 | epic/dramatic_increasing | tyops | CC BY 4.0 (matches) | Freesound 415123 | unknown | the creator's YouTube songs are usable with credit; no evidence of registration | false |
| 7 | melancholic/melancholic_piano | Alexander Blu | **not rendered (CC BY 3.0 unconfirmed)** | Jamendo 1476516 | unknown | Jamendo's ID icon unreadable; no other distribution found | false |
| 8 | melancholic/disabled_emotions_suite_part_5 | zero-project | **not rendered (CC BY 3.0 unconfirmed)** | Jamendo 202935 | unknown | composer commercially distributed (Apple Music 2015-2026); ID icon unreadable | false |
| 9 | melancholic/4_moments_reprise | Keffy Kay | **not rendered (CC BY 3.0 unconfirmed)** | Jamendo 710706 | unknown | ID icon unreadable; no other distribution found | false |
| 10 | tense/thriller_documentary_pack_1 | dekstromoramid | CC0 1.0 (matches) | Freesound 435370 | unknown | publishes their sounds on a YouTube channel; no evidence of registration | false |
| 11 | tense/scaryscape_voxuffering_wav | suonho | CC BY 4.0 (matches) | Freesound 58963 | unknown | creator commercially distributed (Spotify, Beatport, Apple Music); nothing links these sounds | false |
| 12 | tense/scaryscape_thrillfeedcussions_wav | suonho | CC BY 4.0 (matches) | Freesound 58960 | unknown | as 11; comments report trailer and Vimeo uses without claims | false |

**What would settle each track.** Run a private, unpublished test upload of the track:
- on YouTube, then check Studio, Copyright, for Content ID matches;
- on Facebook, then check for a Rights Manager match on an unpublished post.

Record the date and the result as `registered: "no"` with that evidence. This is an operator action using the
operator's accounts, so it was not done here.

For the Jamendo tracks, the current licence badge and the ID icon also need a browser view. For track 2, an
archived copy of the deleted page is needed as proof of its licence.

## Tests

`tests/test_qf33_content_id_music.py` has 20 tests. With src/ and .env.example reverted to the base and the new
register kept, 17 fail (12 failed, 5 errors). Those 17 are:
- the safe-only-on-evidence rule (6);
- the unlisted track and the missing register;
- the /music card line;
- the gate on unknown, registered, generated and missing music, with the review-card reason;
- monetised targets and the default;
- the gate wiring;
- the sanitised credit.

The 3 that pass at base are guards on data or behaviour this row keeps:
- the register's completeness and audit scope, which fail without the new data file;
- the rotating CC BY lines staying complete (QF-126).
