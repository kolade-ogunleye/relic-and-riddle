# rc87 rights lane: lineage on prepared-image cache hits (2026-12-21)

## Defect

Dev run 83: the release gate held a correct photo (scene_06) as `asset_rights needs_review`.

## Root cause (evidence)

`src/colour_balance.balanced` keyed its copy by the source's bytes alone (`sha256(source) | VERSION`). Run 83
re-fetched a photo (`beat02_1.jpg`) into its own run folder, byte-identical to an earlier run's. The cache returned
the PNG made from the earlier run's file. Its lineage sidecar (`lineage.record_derived`) names that earlier path,
and the cache-hit test (`source_chain(out)` non-empty) accepted any intact chain, whichever file it named.
`credits.generate_provenance_ledger` matches a credit to an asset by path (the asset itself, or a source path from
its lineage). The run's `credits.json` names the run's own `beat02_1.jpg`, so nothing matched, `rights_status` was
`unverified`, and `release` turned that into `asset_rights: needs_review`. The check failed safe, so nothing was
wrongly published. It would still hold real production episodes, and it happens whenever a byte-identical photo is
fetched again into another folder.

`src/beat_images.crop_text_band` (cache/text_crop) had the same content-only key and the same hit test.

Reproduced at the base commit, 0c5bb150 (scratch harness; the same shape is in the new tests):

| cache | second run reuses first run's copy | second run's `rights_status` | second run's caption credits kept |
|---|---|---|---|
| colour_balance, before | yes | unverified (needs_review) | 0 of 1 |
| colour_balance, after | no | **verified** | 1 of 1 |
| text_crop, before | yes | unverified (needs_review) | 0 of 1 |
| text_crop, after | no | **verified** | 1 of 1 |
| different photo, stale lineage (both caches), before and after | n/a | unverified | n/a |

The table shows a second consumer with the same defect: `beat_images.used_credits` selects caption credits by the
lineage's source paths, so before the fix the reused copy silently dropped the photo's credit from the caption.

## Inventory

### Caches between a credited source photo and the rendered asset

| cache | key | lineage on a hit | status |
|---|---|---|---|
| `cache/colour_balance` (`colour_balance.balanced`) | source bytes + VERSION | names whichever file made it first | **affected: fixed** |
| `cache/text_crop` (`beat_images.crop_text_band`: text, edge-object and caption-strip crops) | source bytes + cut | names whichever file made it first | **affected: fixed** |
| `cache/upscaled` (`upscale._cache_path`) | `checkpoints.file_inputs`: resolved path + sha256, tool, model | names this path | safe (already path-keyed) |
| `cache/privacy` (`privacy._cache_path`) | resolved path + size + mtime + verifier | rewritten on every call (`anonymize_media`) | safe (already path-keyed) |
| `<run>/details/<n>/` (`picture_coverage.detail_crop`, `_save_crop`) | run folder, numbered | per run | safe (run-local) |
| `<run>/parallax`, `<run>/motion` (`parallax`, `motion`) | run folder | per run | safe (run-local) |
| `card_composition` preroll, `image_presentation` reviewed enlargement | beside their source / run | per source | safe (not content-keyed) |
| `image_gen` reference images (`REFERENCE_DIR`, by URL) | run folder | none (references, not media) | not a credited-photo cache |
| in-memory or JSON caches (`picture_fit.json`, `crop_choice.json`, `callout_locate.json`, `.picture_text.json`, `photo_signatures.json`) | verdicts and boxes, no files | none | no derived file, so no lineage |

### Where lineage is recorded and later matched

- Recorded by `lineage.record_derived` (colour_balance, text_crop, upscale, face_blur, parallax, motion, detail
  crops, card preroll, reviewed enlargement, procedural graphics), and by `lineage.record_derivation` (retimed graphics).
- Matched to credits: `credits.generate_provenance_ledger` (`describe`: by path, then by lineage source paths), read
  by `release` (`asset_rights`, `image_attribution`); `beat_images.used_credits` (caption credits).
- Other readers of lineage source paths, all of which also read the wrong (other run's) file before the fix:
  `content_ledger.root_photo`, `beat_images.intrusion_noted` (reads the screen verdict beside the source),
  `image_presentation.full_image` / `policy_inputs`, `video_composer._is_reconstruction_scene` / `is_photo_clip` /
  `is_photo_still`, `visual_engine._topic_folder`, `scene_planner._photo_names`, `prevoice_lines.pool_descriptions`,
  `motion._clip_records`, `card_composition.load_contract`, `art_direction.grade_bias`.

## Choice: lineage names this run's source (not a sha-based rights match)

The brief offered two fixes. One was to make a cache hit's lineage name this run's source. The other was to match
rights by a stable identity (sha256, pageid) instead of a path. The first was chosen, for these reasons:

- About a dozen consumers read lineage source **paths** (the list above), not only the rights ledger. A sha match in
  the ledger alone would have left `used_credits` dropping the caption credit, `intrusion_noted` reading the other
  run's screen verdict, and `content_ledger.root_photo` naming the other run's photo. Fixing lineage at its source
  corrects all of them at once and leaves the rights check exactly as strict as it was.
- One shared copy cannot carry two runs' lineage. Rewriting its sidecar on each hit would only move the defect to
  the earlier run, whose ledger, re-render or resume would then name the later run's file.
- The two unaffected caches (upscaled, privacy) already key by the source's path. This brings the last two in line
  with them.

## What changed

- `src/lineage.py`: two new functions. `source_key(path, *settings)` names a cache folder from the source's resolved
  path, its sha256 and the settings. `made_from(output, source)` is true only when the output's checked lineage names
  this very path with its current bytes as a direct source. A missing, stale or unreadable record is false.
- `src/colour_balance.py`: the cache folder is `source_key(path, "v<VERSION>")`. A hit requires
  `made_from(out, path)`, otherwise the copy is made again and its lineage rewritten. The unused `hashlib` import is
  removed and the module docstring updated.
- `src/beat_images.py` (`crop_text_band`): the cache folder is `source_key(path, edge, k, operation)`, and a hit
  requires `made_from`. The old local `hashlib`/`sha256_file` imports and the old `source_chain` hit test are removed.
- `tests/test_rc87_cache_lineage.py` (new, 6 tests):
  - the run-83 shape for both caches (fails before, passes after): the second run's lineage names its own file, its
    ledger asset is `verified` with no issues, its caption credit is kept, and the first run still verifies;
  - a cached copy whose intact lineage names a different photo is never reused (both caches; fails before);
  - no false pass: an asset whose lineage names a different photo (other bytes) stays `unverified` (passes before and
    after, as it should);
  - `made_from` unit checks: identical bytes at another path, no record, a changed source, an unreadable record.

## Measurements

- Production sample (34 runs, 2026-10-24 to 11-06, read-only): of the ledger assets whose lineage passes through a
  prepared-image cache, colour_balance 18 (5 sourced from the run's own folder), text_crop 10 (3 from the run's
  folder). None named another run's folder. Pool photos have stable paths, and cross-run re-fetches into run folders
  came later. Every run-folder source in these caches is exposed to this defect from its second identical fetch on.
- The cost of making a copy again for a re-fetched photo: `balanced` on 258 production-sample pool photos balanced
  17 (6.6%), median 3.6 s, p90 5.8 s, max 6.3 s each (CPU, this workstation). Only those photos pay it, once per
  source path.

## Tests and lint

- Every test file that imports `beat_images`, `colour_balance` or `lineage` (58 files, the new one included):
  1419 passed, 1 skipped (local time zone); 1419 passed, 1 skipped (`TZ=UTC0`).
- The new tests against the base cache code (0c5bb150's `colour_balance.py` and `beat_images.py`): 4 failed (the
  run-83 shape and the stale-copy reuse, both caches), 2 passed (no false pass, `made_from`).
- `scripts/lint_ratchet.py check`: OK, no new findings. No new modules.

## Deviations

- None from the brief's acceptance. Before: needs_review (unverified) on the reproduced cases. After: verified.
  0 false passes on the different-photo cases.

## Open risks

- The key change makes every existing colour_balance and text_crop entry miss once after deploy, so each prepared
  photo is made again on its next use. Old entries are freed by `retention --caches` once unreferenced and older
  than `CACHE_RETENTION_DAYS`.
- A text crop in a new folder has no cached second-look verdict (`.picture_text.json` sits beside the crop). The
  first crop of a re-fetched photo, or of a pool photo after deploy, costs one more light-model look.
- Downstream of a balanced copy, the privacy cache is keyed by that copy's path, so a re-fetched balanced photo now
  gets its own face check, as unbalanced and upscaled photos already did. Cloud verification runs only where
  `FACE_VERIFY_CLOUD` or the ambiguous-face option is on.
- The upscale cache hit (`out.exists()`) does not check its lineage. It is path-keyed, so lineage names the right
  file, but a copy whose sidecar was lost would be reused without lineage. That holds the photo (fails safe); it is
  out of this lane's scope and not seen in the sample.
