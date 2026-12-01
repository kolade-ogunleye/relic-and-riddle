# QF-91: docs corrections, a generated test count, PROJECT.md

Finding (project review 2026-11-05, docs; triage 2026-12-01 adds QF-39's docs part). The docs contradicted the code:
- README "1,203 tests";
- "Reels at 12:00 and 19:00";
- "2.5D parallax" twice;
- the Footage row ("only clips the operator supplies");
- `docs/implementation-status.md` "repairs nothing";
- `docs/sources.md` describing Pexels and Pixabay as current;
- `tests/test_footage.py` asserting a Pexels credit;
- the `src/parallax.py` docstring;
- no `PROJECT.md`.

## Fix (each line checked against the code first)

| Line | Was | Now | Code that decides it |
| --- | --- | --- | --- |
| README test count | "1,203 tests (1,197 in the deployer's ...)" | a marked count equal to `pytest --collect-only -q`, checked in CI | `scripts/test_count.py` |
| README posting slots | "Reels at 12:00 and 19:00" | "one Reel a day, alternating between 12:00 and 19:00 (`REEL_POST_TIMES`)" | `src/post_schedule.py:6`, `src/config.py` `REEL_POST_TIMES` |
| README pictures and Motion row | "2.5D parallax (with Depth Anything V2)" | a pan-and-zoom on the still; the depth map is computed but no longer warps the photo | `src/parallax.py` `render_clip` (affine remap, lineage mode `subpixel_optical_ken_burns`) |
| README Footage row | "Only clips the operator supplies" | operator clips, plus archive film from the Internet Archive and Europeana held for approval | `src/archive_film.py`, `src/footage.py` `credit_line` |
| `docs/implementation-status.md` | "it reports and repairs nothing." | the audit reports and repairs nothing itself; the pipeline sends repairable defects back for one corrected render | `main.py` "Self-healing" block after `QualityAuditor().certify` |
| `docs/sources.md` | Pexels and Pixabay sections read as current | marked "retired, not used" since eb23e470 (2026-10-19), as Veo already was | no Pexels or Pixabay code in `src/` |
| `tests/test_footage.py` | asserted a Pexels credit | asserts an Internet Archive credit, a provider the code has | `credit_line`'s archive.org branch |
| `src/parallax.py` docstring | "2.5D parallax ... each frame warps the photo" | a subpixel pan-and-zoom; depth still estimated, not used | same |

Items already true at base and left alone: `src/privacy.py:1-13` names YuNet as the primary detector (fixed by an
earlier row), and `docs/sources.md` already marks Veo retired.

**Generated test count.**
- `scripts/test_count.py` reads pytest's own "N tests collected" line. `--check` fails when the README's marked
  number differs; `--write` rewrites it.
- CI shard 1 runs `--check` on the `collected.txt` it already makes for its shard plan, so it adds no collection
  time. It runs after the shard's tests.
- Trade-off for the lander: every row that adds or removes tests must run `python scripts/test_count.py --write`, or
  shard 1 fails with that instruction. At an integration merge the line conflicts trivially; rerun the script.

**PROJECT.md** gives the stack, build and run, test targets, and an architecture index of all 183 `src/` modules,
each with the first sentence of its own docstring. A test fails when a module is added without a row, or a row
outlives its module.

## Measurements

`python docs/reviews/quality-fixes-2026-11/QF-91/measure.py <repo root> <collected.txt>` is read-only.
- The README holds CI's Linux collection, 12,980. The first CI run failed the new check while the README held
  13,014, the Windows count, which shows the check works.
- The Windows collection of this commit is 13,014, with no errors.
- The base count is 12,958: 13,014 less the 56 tests these four rows add (10 + 21 + 12 + 13). The scratch base
  extract leaves out `docs/reviews`, so its own collection errored on 12 files and is not used.

| Metric | Base 1a29f7ac | This commit |
| --- | --- | --- |
| README count / `pytest --collect-only -q` on CI (Linux) | 1,203 / - | 12,980 / 12,980 (CI run 46680541327's collection) |
| `pytest --collect-only -q` on the Windows workstation | 12,958 | 13,014 (34 Windows-only tests more) |
| CI checks the README count | no | yes |
| `PROJECT.md` / modules indexed | absent / 0 of 182 | present / 183 of 183 (QF-78 added `narrator_manifest.py`) |
| Stale lines found (the table above) | 8 | 0 |

## Tests (each fails with the fix reverted)

`tests/test_qf91_docs.py`: 13 passed. With the fix reverted, 12 fail and 1 passes:
`test_the_corrected_lines_match_the_code`, which checks the code facts the new lines rest on and holds on the base
by design. The existing `tests/test_footage.py` passes with its corrected credit.

## Round 2 (2026-12-01, review O3, O5 and Info)

- **The count is enforced only where the README ships (O3).** CI's `--check` runs on `claude/qf-ci-int*` and
  `remediation/baseline`. A stream ref gets `::notice::collected N; README says M` and never fails, so streams leave
  the line alone and cannot conflict on it. The lander writes the number in each integration merge commit from that
  integration run's shard-1 artifact: `python scripts/test_count.py --write shard-1/collected.txt`. `--write`
  refuses on Windows without a collection file (exit 2), and the failure message names the artifact. This
  replaces the round-1 trade-off above.
- **Self-healing wording (O5).** "Up to two corrected renders (three passes)" in the README, `implementation-status`
  and the `main.py` comment, matching `for attempt in (1, 2, 3)`.
- **PROJECT.md.** Four rows were cut at a numbered list (video_composer, plus multi_format, music and script_engine,
  found by the new guard test); each now summarises its module.
