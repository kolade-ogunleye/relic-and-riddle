# QF-76: the deployer installs a hashed dependency set, with no network fallback

Finding (project review 2026-11-05, ops resilience): a signed release tag installed an unhashed dependency set.
- The automatic deployer ran `pip install -r requirements.txt` (`deployment/windows/lib/ContentReleaseDeployer.ps1:151`
  at base 1a29f7ac). It installed the 29 direct pins and let pip resolve and download everything else, with no hash.
- The elevated procedure (`deployment/windows/Update-ContentReleaseTree.ps1:51-55`) tried the staged wheels, then
  fell back to PyPI unhashed (`Offline install incomplete; installing from PyPI.`).

## Fix

- **`requirements.lock`** (new, 111 packages, every one with sha256 hashes): uv's export of the hashed `uv.lock`,
  production set only (no dev group):
  `uv export --locked --no-default-groups --no-emit-project --no-header --format requirements-txt -o requirements.lock`
  (uv 0.13.8, the version `pyproject.toml` requires). It holds the whole transitive set, so `--no-deps` is safe.
- **Automatic deployer.** `Get-ContentRequirementsInstall` (lib) returns
  `pip install --require-hashes --no-deps --only-binary=:all: -r requirements.lock`.
  - `--require-hashes`: a file whose sha256 is not in the lock is refused.
  - `--no-deps`: nothing outside the lock is resolved.
  - `--only-binary=:all:`: no package build script runs. Every Windows package in the lock has a cp311/win_amd64 or
    `py3-none-any` wheel (checked against `uv.lock`; only `onnxruntime`, which is non-Windows, has none).
  - A change to `requirements.lock` alone (new hashes, same versions) now triggers the install. Both diff sites
    (`Update-ContentTree`, and the precheck decision in `Invoke-ContentReleaseDeployer.ps1`) include it.
  - A new release (`-RequireHashedLock`, the forward call only) without the lock is refused before pip runs. The
    deployer's restore call is unchanged: restoring a release from before this commit reinstalls its
    `requirements.txt` as it was installed; restoring one with the lock uses the hashed install.
- **Elevated procedure.** The install is `--require-hashes --no-deps --only-binary=:all: --no-index --find-links
  <stage>\wheels -r requirements.lock`. A missing or mismatched wheel stops the update and the procedure's own
  rollback runs. There is no PyPI fallback. The staging command is in the script's help and `docs/deployment.md`.
  The rollback install uses the hashed lock when the previous release has it.
- **CI.** Shard 1 regenerates the export from `uv.lock` and runs `diff -u` against the committed file. Any
  difference fails. `scripts/check_lock.py` also checks offline that:
  - every entry is an exact pin with sha256 hashes;
  - each is locked by `uv.lock` at that version, with those hashes;
  - every `requirements.txt` pin is in the lock at the same version.

Not changed: the signer list, the idle gate, the deployer's rollback flow, and the elevated promotion procedure's
steps. The installed deployer copy changes only through the elevated install (AGENTS.md; `docs/deployment.md`,
"Automatic release deployment"), so this takes effect on production when the operator next installs the deployer.

## Measurements

`python docs/reviews/quality-fixes-2026-11/QF-76/measure.py <repo root>` reads the tree only; it makes no pip or
network call. `measurements_base.json` is base 1a29f7ac and `measurements.json` is this commit.

| Metric | Base | This commit |
| --- | --- | --- |
| `requirements.lock` present / entries / entries without hash | no / - / - | yes / 111 / 0 |
| Deployer pip: `--require-hashes`, `--no-deps`, `--only-binary=:all:` | false, false, false | true, true, true |
| Deployer installs | `requirements.txt` | `requirements.lock` |
| New release without the lock refused | false | true |
| Elevated procedure PyPI fallback | true | false |
| CI fails when the lock differs from the `uv.lock` export | false | true |

The hashed lock is installable on Windows. A `pip install --dry-run --require-hashes --no-deps --only-binary=:all:
-r requirements.lock` against the dev venv resolved all 111 entries with hashes checked, and nothing was installed.

## Tests (each fails with the fix reverted)

- Pester `deployment/windows/tests/ContentReleaseDeployer.Tests.ps1`: 18 passed. With the fix reverted, 13 pass and
  the 5 new ones fail. The new tests cover:
  - the recorded pip arguments contain `--require-hashes`, `--no-deps`, `--only-binary=:all:` and
    `-r requirements.lock`;
  - a change to the lock alone triggers the install;
  - a release without the lock is refused, while the restore path still installs an older release;
  - the forward and restore call sites;
  - the elevated procedure has no PyPI fallback.
- `tests/test_qf76_hashed_deploy_install.py`: 10 passed. With the fix reverted, all 10 fail. These checks keep the
  same wiring in CI, which has no Windows or Pester job yet (QF-75).

## Round 2 (2026-12-01, review O1 and O2)

- **Rollback restored (O1).** The review found that a release from before the lock could no longer be reached by
  either documented rollback. Now only a forward release must carry the lock:
  - the deployer passes `-RequireHashedLock` only when the target is not an ancestor of the running HEAD
    (`Test-ContentEarlierRelease`, `git merge-base --is-ancestor`; a git error throws, never counts as a rollback);
  - the elevated `Update-ContentReleaseTree.ps1` takes `-Rollback`, which must name an earlier commit. A target with
    the lock still installs hashed and offline. A target from before the lock installs its `requirements.txt` as it
    shipped (staged wheels, then PyPI). Without `-Rollback`, or for a commit that is not earlier, a release without
    the lock is refused.
  - Pester: 45 -> 51. The new cases cover a signed rollback tag to a pre-lock release (installs
    `-r requirements.txt`), a rollback to a locked release (hashed), a forward release dropping the lock (refused),
    a side commit (refused) and an unreadable history (throws), plus wiring for both scripts. With 0803d6f1's
    `deployment/windows` the 6 new cases and 2 updated wiring cases fail. The review's reproduction, run through
    the deployer's own decision, passes here and fails on 0803d6f1's library with "unhashed dependency install is
    refused".
- **Removed entry caught offline (O2).** `check_lock.py` requires the lock to be exactly the uv.lock closure of the
  project's dependencies (111 = 111). Removing `aiosignal` now fails; so does an entry production does not need.
