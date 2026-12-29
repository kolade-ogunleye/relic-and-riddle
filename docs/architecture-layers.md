# Layers and subsystems

`src/` is one flat folder of 282 modules, with `main.py` beside it. Two things about each module were known only by
its name: what part of the product it belongs to, and what it is allowed to depend on. This page writes both down.
`.github/architecture_layers.json` gives every module its subsystem and its layer and is the single list; nothing
here moves a file or changes what the application does.

- A **subsystem** says what a module is for. It is how tests are selected (`scripts/tests_for.py`) and how the
  folder would be split into packages one day.
- A **layer** says what a module may import. A module may import its own layer and every layer below it. An import
  of a higher layer is an **upward import**.

The two are separate on purpose. Most modules of a subsystem sit in one layer, but a small part that everything
else needs sits lower: the model clients belong to research and are foundation.

## The five layers, lowest first

| Layer | Holds | Modules |
|---|---|---|
| `foundation` | Settings, the database, files, locks, time, cost and provider clients. Knows nothing of an episode. | 37 |
| `content` | What an episode says and shows: topics, facts, scripts, pictures and their rights. | 79 |
| `production` | What is drawn and assembled from the content: graphics, sound, video, carousels and other post formats. | 92 |
| `delivery` | What goes out, where and when: captions per platform, schedules, publishing, audience numbers. | 23 |
| `control` | Who decides and starts things: the operator's Telegram screens, the daemon's own work and the coordinator. | 52 |

Imports between two modules of the same layer are not judged. The layers are coarse so that the rule is simple; a
finer order inside a layer can follow when the count below is small.

## The eight subsystems

| Subsystem | What it is | Modules | Layer | Examples |
|---|---|---|---|---|
| `research` | Research and writing | 48 | content; the five model clients (`llm`, `free_llm`, `gemini`, `groq`, `openai_llm`) are foundation | `script_engine`, `fact_sheet`, `fact_checker`, `idea_pool`, `topic_intake` |
| `pictures` | Pictures and rights | 36 | content | `asset_pipeline`, `commons`, `credits`, `image_review`, `photo_focus` |
| `graphics` | Graphics and design | 45 | production; `safe_zones` is foundation | `graphics`, `design_cards`, `typography`, `brand_system`, `geo` |
| `assembly` | Audio and video assembly | 31 | production; `narrator_manifest` is foundation | `video_composer`, `scene_planner`, `audio_engine`, `video_qa`, `release` |
| `formats` | Other post formats | 18 | production | `multi_format`, `fb_text_post`, `fb_photo_card`, `slide_fix`, `youtube_thumbnail` |
| `publishing` | Publishing, scheduling and audience | 24 | delivery; `publication_lock` is foundation | `publisher`, `publishable`, `post_schedule`, `short_upload`, `audience` |
| `operator` | Operator interface | 39 | control | `telegram_bot`, `control`, `notifications`, `review_panel`, the `*_page` modules |
| `platform` | Platform, operations and the coordinator | 42 | foundation (29); control (13) for what starts and steers runs | `config`, `db`, `backup_*`; `main`, `autopilot`, `day_worker`, `cadence`, `ops` |

`python scripts/layer_ratchet.py show [subsystem]` prints the full table.

### How a module was placed

1. Its subsystem comes from what its docstring says it is for, starting from the audit's list of natural subsystems
   (2026-12-29, structure) and the import clusters.
2. Its layer is its subsystem's, unless it is a small part with no imports of its own that lower layers must read:
   `safe_zones` (read by `config`), `narrator_manifest` (read by `config`), `publication_lock` (an operating-system
   lock taken by the backup and the topic store) and the model clients.
3. A module was NOT moved down only because lower modules import it. `notifications`, `operator_jobs` and
   `hold_advice` are operator interface and stay in `control`; the lower modules that reach for them are counted.

A new module gets a row in the same commit that adds it (the check fails without one), and
`python scripts/layer_ratchet.py update` then records the row in the baseline (the check fails until it does). Put
it where its purpose says, not where its imports would look best.

## The gate

`scripts/layer_ratchet.py check` (CI's `lint` job) counts every upward import in the tree: at module level and
inside functions alike, each statement once for each upward module it names. Imports under `if TYPE_CHECKING:` are
not counted. A module loaded by a name written out in the call (`importlib.import_module("src.config")`,
`__import__("src.typography", ...)`) counts like an import statement; a name built at run time
(`import_module(lane.hooks)`) cannot be read from the source and is not counted. `.github/layer_baseline.json`
records the count per importing and imported module, and also where the mapping places every module and the order
of the layers. The check fails when

- the total is above the baseline's, or
- a module has no row in the mapping, or the mapping has a row for a module that is gone, or
- the mapping differs from the placement the baseline records: a module placed, removed, moved to another layer or
  subsystem, or the layers in another order.

The third rule is what makes the first one mean something. Without it the count could be lowered by lifting a
module a layer instead of removing an import: with every module in `control`, nothing points upward.

It never fails on the code as it stands, and one upward import may be swapped for another: only the total is held.
After removing upward imports, or adding, removing or re-placing a module, run
`python scripts/layer_ratchet.py update` and commit the baseline. It prints every difference from the baseline it
replaces: each pair of modules whose count changed, each module placed, removed, moved or regrouped. `update`
refuses

- a higher total unless `--allow-growth "<reason>"` is given, and
- a module in another layer, or the layers in another order, unless `--allow-move "<reason>"` is given.

Each reason is kept in the baseline (`growth`, `moves`) for the reviewer. A new module, a removed one and a module
that only changes subsystem need no reason: none of them can lower the count of the modules already there.

`update` asks no reason of a baseline that is not there, so the same CI job also compares the committed baseline
with the one at the merge base (`python scripts/layer_ratchet.py since --base <commit>`; the size gate has the same
command). A total that rose, or a module that changed layer, without a reason recorded since that commit fails
there. Deleting the baseline and writing it again, or editing the numbers by hand, is caught by this step and not by
`check`.

## Where the tree stands (v1.0.0-rc103)

376 upward imports, as 215 module-to-module links, made by 92 of the 283 modules. For comparison, the tree has 2,216
links in all, so about one in ten points upward; the audit's second reviewer found that no ordering of the modules
gets below roughly that share without moving code.

| From | To | Imports |
|---|---|---|
| content | production | 84 |
| content | control | 68 |
| production | delivery | 67 |
| production | control | 61 |
| delivery | control | 39 |
| foundation | content | 25 |
| foundation | control | 16 |
| content | delivery | 14 |
| foundation | production | 2 |

Reached for most from below: `notifications` 28, `operator_jobs` 24, `posting_view` 21, `ai_label` 20,
`content_ledger` 19, `telegram_state` 18, `ideas` 15, `cadence` 14, `control` 12, `post_schedule` 12.
Reaching up most: `script_engine` 33, `fb_text_post` 28, `idea_pool` 22, `db` 20, `own_time` 19, `fb_gallery` 16,
`slide_fix` 16, `fb_photo_card` 12.

What that says about the order of work:

- A few small services carry most of it. Lower modules call `notifications` to tell the operator something and
  `operator_jobs` to see whether a job was cancelled. Giving each a small foundation-level part (an outbox to write
  to, a cancel flag to read) removes about fifty at once.
- `ai_label` and `content_ledger` are rules about what a post holds, read by the renderers. They may belong lower
  than `delivery`; decide that when they are next changed.
- `db` imports topic rules (`topic_policy` 9 times). Those are the database reaching into content.
- The five imports of `main` from `src/`, in four modules, all fetch one helper; four of them point upward (the
  fifth is in `rehearsal`, which is `control` like `main`).

## Running one subsystem's tests

No test file was moved or marked. `scripts/tests_for.py` reads what each test file imports (inside tests too, and
through the shared rigs that live in other test files) and looks the modules up in the mapping.

```
python scripts/tests_for.py summary                  # files per subsystem, fast files, CI seconds
python scripts/tests_for.py graphics                 # every test file that imports a graphics module
python scripts/tests_for.py graphics --primary       # only the files chiefly about graphics
python scripts/tests_for.py fast                     # every file measured under 3 s in CI
python -m pytest $(python scripts/tests_for.py publishing --fast) -q
```

Nearly every test imports `config` or `db`, so `platform` by any import is most of the suite; `--primary` keeps a
file under the subsystem it imports the most modules of. A file that imports only `scripts/` or `deployment/` is
listed under `tooling`, one that imports nothing of ours under `unassigned`.

The fast tier comes from `.github/ci_shard_timings.json`, which has a row only for the test files that existed when
the timings were last refreshed. A file with no row is left out of the fast tier, because its time is not known. At
rc103 that is 332 of the 858 test files: the fast tier is 276 of the 526 measured files, not 276 of the suite, and
it says nothing about the newest tests, which are the ones without a row. `fast` prints the three numbers on
stderr and `summary` has a `no time` column per subsystem. Refreshing the timings from a CI run
(`scripts/ci_shards.py refresh`) is what widens the tier.

## The size gate

`scripts/size_ratchet.py check` (the same CI job) holds the largest units where they are while they are taken
apart. A source file over 1,500 lines and a function over 150 lines may not grow past the size recorded in
`.github/size_baseline.json`, and no new file or function may pass those thresholds. The tree at rc103 has 27 such
files and 80 such functions. Everything under the thresholds is free. Tests are not measured.

When a change must add to one of them, put the new code in its own function or module, or move something out in
the same change. `python scripts/size_ratchet.py update` lowers the baseline after a shrink; it raises or adds a
number only with `--allow-growth "<reason>"`, and keeps the reason, the old size and the new size in the baseline.
Moving a long function whole into a new file is such a case: the function is "new" there, and the reason says where
it came from. `python scripts/size_ratchet.py report` lists the largest files and functions.

A function is known to the gate by its file and qualified name, nothing else. So these also count as a new
oversize function and need `--allow-growth "<reason>"`, although no code was added:

- a function over 150 lines that is renamed, or whose class is renamed;
- a function split into parts where a part is itself still over 150 lines (a part under 150 needs nothing, and the
  shrunken original passes).

That is accepted: the alternative is guessing which new function an old one became, and a wrong guess would let
real growth through. The check's message says so when it meets a new unit. `update` prints each size it changed.

As for the layer gate, CI compares the committed baseline with the merge base's
(`python scripts/size_ratchet.py since --base <commit>`): a size that rose, a unit that was added or a raised
threshold without a reason recorded since that commit fails.
