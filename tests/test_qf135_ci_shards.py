"""QF-135: CI runs the full suite as parallel shards with the same coverage. Every shard collects the whole suite and
runs the units a deterministic, duration-balanced plan assigns it (whole files, and the test ids of files too heavy
to keep whole; scripts/ci_shards.py, committed timings in .github/ci_shard_timings.json); the `test` job fails when any shard fails, when the shards' results are not exactly
the full collection (a test missing, run twice or unknown), when the shards collected different suites, or when a
file or shard skipped more tests than its committed baseline."""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "tests.yml"
SCRIPT = ROOT / "scripts" / "ci_shards.py"
TIMINGS = ROOT / ".github" / "ci_shard_timings.json"


def _cs():
    # Import at the assertion so the base commit (no script) fails each test by assertion.
    assert SCRIPT.is_file(), "scripts/ci_shards.py is missing"
    from scripts import ci_shards
    return ci_shards


def _job(name):
    """The text of one job of the workflow (no YAML library is in the lock: the jobs are read as text)."""
    text = WORKFLOW.read_text(encoding="utf-8")
    m = re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", text, re.MULTILINE | re.DOTALL)
    assert m, f"no job {name!r} in the workflow"
    return m.group(1)


def _steps(job_text):
    """Each step's text, split on its "      - " line."""
    body = job_text.split("    steps:\n", 1)[1]
    return [s for s in re.split(r"^(?=      - )", body, flags=re.MULTILINE) if s.strip()]


def _if(step):
    m = re.search(r"^        if: (.+)$", step, re.MULTILINE) or re.search(r"^      - if: (.+)$", step, re.MULTILINE)
    return m.group(1).strip() if m else None


def test_geodata_producer_publishes_only_verified_inputs_even_on_cache_hit():
    job = _job("geodata")
    steps = _steps(job)
    restore, = [s for s in steps if "actions/cache/restore@" in s]
    assert "lookup-only: true" not in restore
    verify, = [s for s in steps if "sha256sum --check --strict" in s]
    upload, = [s for s in steps if "actions/upload-artifact@" in s]
    assert _if(verify) is None and _if(upload) is None
    assert steps.index(restore) < steps.index(verify) < steps.index(upload)
    assert "bundle: geodata-${{ github.run_attempt }}" in job
    assert "name: geodata-${{ github.run_attempt }}" in upload
    assert "if-no-files-found: error" in upload and "retention-days: 1" in upload
    lines = (ROOT / ".github/geodata.sha256").read_text(encoding="utf-8").splitlines()
    files = {line.split()[1] for line in lines if line and not line.startswith("#")}
    assert set(re.findall(r"^            (\S+)$", upload, re.MULTILINE)) == files


@pytest.mark.parametrize("name", ["shard", "windows"])
def test_geodata_eviction_uses_same_run_copy_before_mandatory_check(name):
    steps = _steps(_job(name))
    restore, = [s for s in steps if "actions/cache/restore@" in s and "tools/geo/" in s]
    assert "id: maps" in restore and "fail-on-cache-miss: true" not in restore
    download, = [s for s in steps if "actions/download-artifact@" in s and "needs.geodata.outputs.bundle" in s]
    assert _if(download) == "steps.maps.outputs.cache-hit != 'true'"
    assert "path: tools/geo" in download
    verify, = [s for s in steps if ".github/geodata.sha256" in s and "sha256sum --check --strict" in s]
    assert _if(verify) is None and "continue-on-error" not in verify
    assert steps.index(restore) < steps.index(download) < steps.index(verify)


def test_the_suite_runs_as_a_matrix_of_shards_and_one_aggregate_test_check():
    text = WORKFLOW.read_text(encoding="utf-8")
    m = re.search(r"^env:\n(?:  .*\n)*?  SHARDS: (\d+)$", text, re.MULTILINE)
    assert m, "the workflow sets no SHARDS count"
    shards = int(m.group(1))
    assert shards >= 2
    shard = _job("shard")
    assert re.search(r"^        shard: \[(.*)\]$", shard, re.MULTILINE).group(1) == ", ".join(
        str(i) for i in range(1, shards + 1))
    assert re.search(r"^      fail-fast: false$", shard, re.MULTILINE)   # one failure does not hide another's
    test = _job("test")                             # the check name the lander and the operator read
    assert re.search(r"^    needs: \[shard, lint, windows\]$", test, re.MULTILINE) and re.search(r"^    if: always\(\)$", test, re.MULTILINE)
    assert 'test "${{ needs.shard.result }}" = "success"' in test
    verify = [s for s in _steps(test) if "python scripts/ci_shards.py verify" in s]
    assert verify and '--shards "$SHARDS"' in verify[0] and _if(verify[0]) == "always()"


def test_a_re_push_cancels_only_its_own_refs_run():
    """ci1 merge (RULINGS-wave1, step 4): one run fills the 20 free job slots, so a re-push to a ref cancels that
    ref's run in progress; the group is per ref (and event), so no other ref's run is ever cancelled."""
    text = WORKFLOW.read_text(encoding="utf-8")
    m = re.search(r"^concurrency:\n  group: (.+)\n  cancel-in-progress: true$", text, re.MULTILINE)
    assert m, "the workflow has no top-level concurrency group that cancels in progress"
    assert "${{ github.ref }}" in m.group(1) and "${{ github.event_name }}" in m.group(1)
    assert "github.sha" not in m.group(1) and "github.run_id" not in m.group(1)   # a constant group would queue



def test_every_shard_has_the_full_environment_and_runs_only_its_planned_units():
    steps = _steps(_job("shard"))
    text = "\n".join(steps)
    for needed in ("libfribidi0", "sha256sum --check --strict", "python scripts/check_ffmpeg.py", "pip install uv==",
                   "uv lock --check", "pip install --require-hashes -r", "python -m pytest --collect-only -q",
                   "python scripts/ci_shards.py plan", "python -m pytest -q -n 4 --dist worksteal --junitxml=",
                   '"@$RUNNER_TEMP/shard/files.txt"'):
        assert needed in text, needed
    # The environment, collection and test steps run on every shard; only the shard-independent repository checks
    # run once, on shard 1.
    for step in steps:
        if any(k in step for k in ("check_ffmpeg", "pip install", "uv lock --check", "pytest", "sha256sum")):
            assert _if(step) is None, step
    once = ("python scripts/check_lock.py", "python -m pip_audit --strict",   # ruff: the lint job (QF-27)
            "python scripts/lint_topic_bank.py", "python -m unittest discover -s tests")
    for check in once:
        holding = [s for s in steps if check in s]
        assert len(holding) == 1 and _if(holding[0]) == "matrix.shard == 1", check
    upload = [s for s in steps if "actions/upload-artifact" in s]
    assert len(upload) == 1 and _if(upload[0]) == "always()" and "name: shard-${{ matrix.shard }}" in upload[0]
    # The installed-lock cache is keyed by the lock and by this workflow (a step installing something else is a new key).
    cache = [s for s in steps if "Installed-lock cache" in s]
    assert len(cache) == 1 and "hashFiles('uv.lock', '.github/workflows/tests.yml')" in cache[0]


def test_the_full_suite_runs_on_windows_shards_under_productions_conditions():
    """r3: production is Windows, and failures reached it that CI never saw. The windows job is a matrix of
    WINDOWS_SHARDS jobs that each collect the whole suite and run the units the same plan assigns them (Windows' own
    timings and skip baselines), under production's conditions (docs/deployment.md, "Windows CI"); the `test` job
    proves the Windows shards ran the full collection exactly once, as it does for the Linux shards."""
    text = WORKFLOW.read_text(encoding="utf-8")
    count = int(re.search(r"^env:\n(?:  .*\n)*?  WINDOWS_SHARDS: (\d+)$", text, re.MULTILINE).group(1))
    assert count >= 2
    windows = _job("windows")
    assert re.search(r"^    runs-on: windows-latest$", windows, re.MULTILINE)
    assert re.search(r"^    needs: geodata$", windows, re.MULTILINE)
    assert re.search(r"^        shard: \[(.*)\]$", windows, re.MULTILINE).group(1) == ", ".join(
        str(i) for i in range(1, count + 1))
    assert re.search(r"^      fail-fast: false$", windows, re.MULTILINE)
    steps = _steps(windows)
    body = "\n".join(steps)
    for condition in (
            'python-version: "3.11.9"',                                   # production's interpreter
            "python -m venv (Join-Path $env:RR_WORK '.venv')",
            "RR_PYTHON: 'C:\\Users\\rrci.LAB\\relic-and-riddle\\.venv\\Scripts\\python.exe'",   # the VM's profile name
            "path: ${{ env.RR_WORK }}\\.venv",
            "python .github/windows-ci/production_crlf.py $env:LF_BASE",   # production's CRLF files
            "LF_BASE: 1bc8d1bce12ef3e43740ffd35efa0436aed2e8ce",            # the parent of the eol=lf commit
            "robocopy $env:GITHUB_WORKSPACE $env:RR_WORK /E",             # a real folder, as the VM's (review M1)
            "c.BASE_DIR", "|$env:RR_WORK|$env:RR_WORK\"",                     # the application's own folder
            "Set-TimeZone -Id 'UTC'", "LongPathsEnabled -Value 0",        # the VM's, read there on 2026-12-19
            "chcp 1252", "|cp1252|cp1252|",                               # UTF-8 mode off, the ANSI code page
            "'None', 'Deny')", "RemoveAccessRuleAll($deny)", 'PYTHONDONTWRITEBYTECODE: "1"',   # read-only tree
            "--collect-only -q", "scripts/ci_shards.py plan", "--timings .github/ci_shard_timings_windows.json",
            "--reserve $env:WINDOWS_RESERVE --worksteal-order",           # review L5
            "-- $env:RR_PYTHON -m pytest -p no:cacheprovider -q -p rr_redirection_guard -n 4 --dist worksteal",
            "FRIBIDI_DLL_SHA256",
            "& $env:RR_PYTHON scripts/check_ffmpeg.py", "enableCrossOsArchive: true",
            "-- $env:RR_PYTHON .github/windows-ci/redirection_probe.py",  # production's Redirection Guard
            "(Join-Path $site 'rr_redirection_guard.pth') -Value 'import rr_redirection_guard'",
            "& $env:RR_PYTHON -I -c \"import rr_redirection_guard as g",      # in every interpreter, -I too (L1)
            "'S-1-5-32-544\\s+Group used for deny only'",                 # as an account that is no administrator
            "-Name AllowDevelopmentWithoutDevLicense -Value 0"):           # which cannot make a symbolic link
        assert condition in body or condition in windows, condition
    test_step = next(s for s in steps if "Test suite, this Windows shard's units" in s)
    collect = test_step.index("-m pytest -p no:cacheprovider -p rr_redirection_guard --collect-only")
    assert test_step.index("RR_REDIRECTION_GUARD = '1'") < collect
    assert "$env:PYTHONPATH" not in windows                    # the guard does not hang on a replaceable variable
    for run in ("--collect-only", "-n 4 --dist worksteal"):    # the collection and the suite run as the Basic User
        line = next(x for x in test_step.splitlines() if run in x)
        assert line.strip().startswith("& $env:RR_PYTHON .github/windows-ci/as_basic_user.py "), line
    basic_user = (ROOT / ".github" / "windows-ci" / "as_basic_user.py").read_text(encoding="utf-8")
    assert '"runas", "/trustlevel:0x20000"' in basic_user
    guard = (ROOT / ".github" / "windows-ci" / "rr_redirection_guard.py").read_text(encoding="utf-8")
    assert "_POLICY = 16" in guard and "os._exit(3)" in guard   # enforced, or the process stops
    assert "GetProcessMitigationPolicy" in guard and "def pytest_sessionstart" in guard   # read back in each worker
    assert "    if not wanted():\n        pytest.exit(" in guard            # the plugin without the variable stops
    assert "GetEncoding(1252)" not in windows                            # pytest's stdout is UTF-8 (src.config)
    assert '"RR_REDIRECTION_GUARD")' in (ROOT / "scripts" / "goldens.py").read_text(encoding="utf-8")
    # The link cases the Basic User skips run as the administrator on shard 1, each required to run (review M2).
    links = next(s for s in steps if "Link cases as an administrator" in s)
    assert _if(links) == "${{ !cancelled() && matrix.shard == 1 }}" and "require_ran.py $junit @cases" in links
    assert "admin-links" in links and "as_basic_user" not in links and "-rs" in links
    for case in ("test_a_path_is_recognised_however_it_is_spelled",
                 "test_s1_a_run_folder_that_is_a_link_is_never_cleaned_through[symlink]"):
        assert case in links
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "\npermissions:\n  contents: read\n" in text and '\n  WINDOWS_RESERVE: "1:420"\n' in text
    assert text.count("persist-credentials: false") == text.count("actions/checkout@v4") == 5   # review L6
    assert "DEFAULT_TIMEZONE: America/Edmonton" in windows and 'PYTHONUTF8: "0"' in windows
    assert "--deselect" not in windows and "--ignore" not in windows and " -k " not in windows   # nothing left out
    assert "git config --global" not in windows
    for step in steps:   # the environment and the suite run on every Windows shard
        if step is links:
            continue
        if any(k in step for k in ("pytest", "pip install", "sha256sum", "Set-TimeZone", "production_crlf")):
            assert _if(step) is None, step
    once = [s for s in steps if "Invoke-Pester" in s or "unittest discover" in s]   # administrator steps (L2)
    assert len(once) == 3 and all(_if(s) == "matrix.shard == 1" for s in once)
    assert any("shell: powershell" in s for s in once)                # Windows PowerShell 5.1, production's shell
    upload = [s for s in steps if "actions/upload-artifact" in s]
    assert len(upload) == 1 and _if(upload[0]) == "always()" and "name: windows-shard-${{ matrix.shard }}" in upload[0]
    test = _job("test")
    assert 'test "${{ needs.windows.result }}" = "success"' in test
    verify = [s for s in _steps(test) if "--timings .github/ci_shard_timings_windows.json" in s]
    assert verify and '--shards "$WINDOWS_SHARDS"' in verify[0] and _if(verify[0]) == "always()"
    assert '--reserve "$WINDOWS_RESERVE"' in verify[0]             # re-planned as the shards planned
    assert "python scripts/ci_shards.py verify" in verify[0]
    timings = json.loads((ROOT / ".github" / "ci_shard_timings_windows.json").read_text(encoding="utf-8"))
    assert "skipped" in timings["suite"] and timings["files"]


def _ids(files):
    return [f"{f}::test_{n}" for f, count in files.items() for n in range(count)]


def _timings(files, tests=None, skipped_tests=None):
    return {"files": files, "tests": tests or {}, "skipped_tests": skipped_tests or []}


def test_the_plan_puts_every_test_in_exactly_one_shard_balanced_and_deterministic():
    cs = _cs()
    files = {f"tests/test_{c}.py": 3 for c in "abcdefghij"}
    ids = _ids(files)
    timings = _timings({f"tests/test_{c}.py": {"seconds": s, "skipped": 0}
                        for c, s in zip("abcdefghi", (100, 90, 80, 70, 60, 50, 40, 30, 20))})   # test_j: no row
    plan = cs.plan(ids, 4, timings)
    own = cs.owners(ids, plan)
    assert all(1 <= own[i] <= 4 for i in ids)
    flat = [u for shard in plan for u in shard]
    assert len(flat) == len(set(flat))
    assert plan == cs.plan(list(reversed(ids)), 4, timings) == cs.plan(ids, 4, json.loads(json.dumps(timings)))
    loads = cs.shard_loads(ids, 4, timings)
    assert abs(sum(loads) - (540 + 3 * 540 / 27)) < 1e-6   # the unknown file: 3 tests x the known 20 s per test
    assert max(loads) / (sum(loads) / 4) <= 1.1
    assert cs.plan(ids, 1, timings) == [sorted(files)]


def test_a_file_heavier_than_part_of_a_shard_is_split_by_test_id():
    """No shard is bounded by one file: a file holding most of the suite's time is spread over every shard."""
    cs = _cs()
    ids = _ids({"tests/test_big.py": 40, "tests/test_s1.py": 2, "tests/test_s2.py": 2})
    tests = {f"tests/test_big.py::test_{n}": 50.0 for n in range(10)}            # ten long tests with own rows
    timings = _timings({"tests/test_big.py": {"seconds": 800.0, "skipped": 0},     # the other 30 share 300 s
                        "tests/test_s1.py": {"seconds": 4.0, "skipped": 0},
                        "tests/test_s2.py": {"seconds": 4.0, "skipped": 0}}, tests)
    w = cs.weights_per_test(ids, timings)
    assert w["tests/test_big.py::test_0"] == 50.0 and w["tests/test_big.py::test_39"] == 10.0
    plan = cs.plan(ids, 4, timings)
    assert "tests/test_big.py" not in [u for us in plan for u in us]           # split into its ids
    assert {"tests/test_s1.py", "tests/test_s2.py"} <= {u for us in plan for u in us}   # small files stay whole
    own = cs.owners(ids, plan)
    assert {own[i] for i in ids if cs.file_of(i) == "tests/test_big.py"} == {1, 2, 3, 4}
    loads = cs.shard_loads(ids, 4, timings)
    assert max(loads) / (sum(loads) / 4) <= 1.02
    # As a whole file the same suite could not balance: one shard would carry 800 of 808 s.
    whole = cs.plan(ids, 4, timings, split_fraction=10.0)
    assert "tests/test_big.py" in [u for us in whole for u in us]


def test_a_shard_is_costed_by_its_wall_time_so_a_long_unit_takes_no_more_than_the_remainder():
    """r3 review L5: with -n 4 a shard's wall time is max(load / 4, its longest unit), not its load. A test longer than
    a quarter of a shard's share keeps its shard to itself until the others reach it, and a shard whose job runs other
    work after the suite (the Windows shard 1's Pester steps) is planned with those seconds already on it."""
    cs = _cs()
    files = [f"tests/test_f{n:02d}.py" for n in range(25)]
    ids = _ids({"tests/test_long.py": 1} | {f: 2 for f in files})
    timings = _timings({"tests/test_long.py": {"seconds": 200.0, "skipped": 0}}
                       | {f: {"seconds": 40.0, "skipped": 0} for f in files})
    long_test = "tests/test_long.py::test_0"
    plan = cs.plan(ids, 4, timings)
    own = cs.owners(ids, plan)
    assert plan[own[long_test] - 1] == [long_test]                  # 200 s of wall alone; the files share the rest
    assert all(len(us) >= 8 for k, us in enumerate(plan, 1) if k != own[long_test])
    # Costed by load alone (one worker), the long test's shard also took files up to the share (300 s).
    old = cs.plan(ids, 4, timings, workers=1)
    assert len(old[cs.owners(ids, old)[long_test] - 1]) > 1
    # Seconds reserved on shard 1 keep units off it.
    even = _ids({f"tests/test_e{n}.py": 1 for n in range(8)})
    flat = _timings({f"tests/test_e{n}.py": {"seconds": 100.0, "skipped": 0} for n in range(8)})
    assert [len(us) for us in cs.plan(even, 2, flat)] == [4, 4]
    assert [len(us) for us in cs.plan(even, 2, flat, reserved={1: 50.0})] == [3, 5]
    assert cs.shard_loads(even, 2, flat, reserved={1: 50.0}) == [300.0, 500.0]   # walls 150 and 125


def test_a_together_group_is_costed_by_its_longest_test_and_its_tests_open_the_workers_runs():
    """The together group's tests run beside each other: the group weighs its rows' sum as load and its longest row
    as wall time. Under --dist worksteal each worker takes one contiguous, equal-count run of the collected tests and
    steals only from a run's end, so the shard's heaviest single tests are placed to open different workers' runs
    (r3 review L5; run 50467970418 ran the group's two longest tests one after the other on one worker)."""
    cs = _cs()
    ids = _ids({"tests/test_big.py": 6, "tests/test_s1.py": 2, "tests/test_s2.py": 2})
    tests = {"tests/test_big.py::test_0": 300.0, "tests/test_big.py::test_1": 280.0, "tests/test_big.py::test_2": 9.0}
    timings = _timings({"tests/test_big.py": {"seconds": 600.0, "skipped": 0},
                        "tests/test_s1.py": {"seconds": 20.0, "skipped": 0},
                        "tests/test_s2.py": {"seconds": 30.0, "skipped": 0}}, tests)
    group = frozenset({"tests/test_big.py::test_0", "tests/test_big.py::test_1"})
    plan = cs.plan(ids, 2, timings, together=(group,))
    own = cs.owners(ids, plan)
    k = own["tests/test_big.py::test_0"]
    assert own["tests/test_big.py::test_1"] == k
    assert sorted(cs.worksteal_order(plan[k - 1], ids, timings)) == plan[k - 1]   # the same units, reordered

    shard = _ids({"tests/test_s1.py": 3, "tests/test_s2.py": 3, "tests/test_s3.py": 3, "tests/test_s4.py": 3})
    heavy = ["tests/test_big.py::test_0", "tests/test_big.py::test_1"]
    order = cs.worksteal_order(sorted(heavy + [f"tests/test_s{n}.py" for n in range(1, 5)]), heavy + shard, timings,
                               workers=2)
    items = [i for u in order for i in (heavy + shard) if i == u or cs.file_of(i) == u]
    assert len(items) == 14
    assert items[0] == heavy[0] and items[14 // 2] == heavy[1]    # each opens one worker's run of 7
    assert [u for u in order if u not in heavy] == sorted(u for u in order if u not in heavy)


def test_the_junit_key_is_pytests_own():
    cs = _cs()
    junitxml = pytest.importorskip("_pytest.junitxml")
    for nodeid in ("tests/test_a.py::test_x", "tests/test_a.py::TestK::test_y[a/b-1::2]", "tests/sub/test_b.py::t[x[y]]"):
        names = junitxml.mangle_test_address(nodeid)
        assert cs.junit_key(nodeid) == (".".join(names[:-1]), names[-1])


def _write_shards(tmp_path, cs, ids, shards, timings, results=None, collected=None, seconds=0.5):
    """Artifacts as the shard jobs upload them; results maps test id -> 'pass' | 'skip' | None (omitted)."""
    plan = cs.plan(ids, shards, timings)
    own = cs.owners(ids, plan)
    results = results or {}
    for i in range(1, shards + 1):
        d = tmp_path / f"shard-{i}"
        d.mkdir(parents=True)
        mine = (collected or {}).get(i, ids)
        (d / "collected.txt").write_text("\n".join(mine) + f"\n\n{len(mine)} tests collected in 1.00s\n", "utf-8")
        (d / "files.txt").write_text("\n".join(plan[i - 1]) + "\n", "utf-8")
        cases = []
        for t in ids:
            if own[t] != i:
                continue
            outcome = results.get(t, "pass")
            if outcome is None:
                continue
            classname, name = cs.junit_key(t)
            body = '<skipped type="pytest.skip" message="no map data">x</skipped>' if outcome == "skip" else ""
            s = seconds(t) if callable(seconds) else seconds
            cases.append(f'<testcase classname="{classname}" name="{name}" time="{s}">{body}</testcase>')
        (d / "junit.xml").write_text('<?xml version="1.0"?><testsuites><testsuite name="pytest">'
                                     + "".join(cases) + "</testsuite></testsuites>", "utf-8")
    return tmp_path


def test_verify_passes_when_every_collected_test_ran_once(tmp_path):
    cs = _cs()
    ids = _ids({f"tests/test_{c}.py": 4 for c in "abcdefg"})
    timings = _timings({"tests/test_a.py": {"seconds": 9, "skipped": 1}}, skipped_tests=["tests/test_a.py::test_0"])
    art = _write_shards(tmp_path, cs, ids, 3, timings, results={"tests/test_a.py::test_0": "skip"})
    assert cs.verify(art, 3, timings) == [] and cs.verify(art, 3, timings, suite_baseline=1) == []
    committed = tmp_path / "timings.json"
    committed.write_text(json.dumps(dict(timings, suite={"skipped": 1})), "utf-8")
    assert cs.main(["verify", "--artifacts", str(art), "--shards", "3", "--timings", str(committed)]) == 0
    # Without a committed suite skip baseline the check cannot pass.
    assert cs.main(["verify", "--artifacts", str(art), "--shards", "3", "--timings", str(tmp_path / "none.json")]) == 1


def test_verify_holds_with_files_split_by_test_id(tmp_path):
    """The exactly-once proof and the skip baselines work when a file's tests run in several shards."""
    cs = _cs()
    ids = _ids({"tests/test_big.py": 40, "tests/test_s1.py": 2})
    skipped = ["tests/test_big.py::test_3", "tests/test_big.py::test_17"]
    timings = _timings({"tests/test_big.py": {"seconds": 400.0, "skipped": 2},
                        "tests/test_s1.py": {"seconds": 2.0, "skipped": 0}}, skipped_tests=skipped)
    plan = cs.plan(ids, 4, timings)
    assert "tests/test_big.py" not in [u for us in plan for u in us]
    results = {t: "skip" for t in skipped}
    art = _write_shards(tmp_path / "ok", cs, ids, 4, timings, results=results)
    assert cs.verify(art, 4, timings, suite_baseline=2) == []
    # The same skip count in the file, but on a test of another shard: the per-shard baseline catches the move.
    own = cs.owners(ids, plan)
    other = next(t for t in ids if cs.file_of(t) == "tests/test_big.py" and own[t] != own[skipped[0]]
                 and own[t] != own[skipped[1]])
    moved = {skipped[0]: "pass", skipped[1]: "skip", other: "skip"}
    problems = cs.verify(_write_shards(tmp_path / "moved", cs, ids, 4, timings, results=moved), 4, timings, 2)
    assert any(re.match(rf"shard {own[other]} skipped 1 tests, its baseline is 0", p) for p in problems), problems
    assert not any("tests/test_big.py skipped" in p for p in problems)
    # A split test run by a shard that does not own it is caught, as is the shard's unit list differing from the plan.
    owner = own["tests/test_big.py::test_0"]
    thief = owner % 4 + 1
    jt = tmp_path / "ok" / f"shard-{thief}" / "junit.xml"
    jo = tmp_path / "ok" / f"shard-{owner}" / "junit.xml"
    case = '<testcase classname="tests.test_big" name="test_0" time="0.5"></testcase>'
    jo.write_text(jo.read_text("utf-8").replace(case, ""), "utf-8")
    jt.write_text(jt.read_text("utf-8").replace("</testsuite>", case + "</testsuite>"), "utf-8")
    problems = cs.verify(tmp_path / "ok", 4, timings, 2)
    assert any(f"shard {thief} ran tests/test_big.py::test_0, which the plan gives shard {owner}" in p for p in problems)


@pytest.mark.parametrize("fault, needle", [
    ("missing", "ran in no shard"),
    ("twice", "ran more than once"),
    ("unknown", "match no collected test"),
    ("collection", "collected a different suite"),
    ("skip", "the suite skipped 1 tests, its baseline is 0"),
    ("artifact", "did not finish"),
    ("files", "but the plan assigns"),
])
def test_verify_fails_on_any_coverage_or_skip_breach(tmp_path, fault, needle):
    cs = _cs()
    ids = _ids({f"tests/test_{c}.py": 4 for c in "abcdefg"})
    timings = {}
    results, collected = {}, None
    if fault == "missing":
        results = {ids[5]: None}
    elif fault == "skip":
        results = {ids[2]: "skip"}
    elif fault == "collection":
        collected = {2: ids[:-1]}
    art = _write_shards(tmp_path, cs, ids, 3, timings, results=results, collected=collected)
    plan = cs.plan(ids, 3, timings)
    own = cs.owners(ids, plan)
    if fault == "twice":   # a test planned for shard 1 also ran in shard 2
        j2 = art / "shard-2" / "junit.xml"
        classname, name = cs.junit_key(next(t for t in ids if own[t] == 1))
        j2.write_text(j2.read_text("utf-8").replace(
            "</testsuite>", f'<testcase classname="{classname}" name="{name}" time="0.1"/></testsuite>'), "utf-8")
    elif fault == "unknown":
        j1 = art / "shard-1" / "junit.xml"
        j1.write_text(j1.read_text("utf-8").replace(
            "</testsuite>", '<testcase classname="tests.test_zz" name="test_new" time="0.1"/></testsuite>'), "utf-8")
    elif fault == "artifact":
        (art / "shard-3" / "junit.xml").unlink()
    elif fault == "files":
        (art / "shard-2" / "files.txt").write_text("\n".join(plan[1][:-1]) + "\n", "utf-8")
    problems = cs.verify(art, 3, timings, suite_baseline=0)
    assert any(needle in p for p in problems), problems


def test_before_per_file_timings_exist_the_suite_total_is_the_skip_check(tmp_path):
    cs = _cs()
    ids = _ids({f"tests/test_{c}.py": 4 for c in "abcd"})
    art = _write_shards(tmp_path, cs, ids, 2, {}, results={"tests/test_b.py::test_0": "skip",
                                                           "tests/test_c.py::test_1": "skip"})
    assert cs.verify(art, 2, {}, suite_baseline=2) == []
    problems = cs.verify(art, 2, {}, suite_baseline=1)
    assert problems == ["the suite skipped 2 tests, its baseline is 1 (most: tests/test_b.py 1, tests/test_c.py 1)"]


def test_a_shard_over_its_skip_baseline_fails_even_when_the_suite_total_is_unchanged(tmp_path):
    """Skips moving from one file to another keep the total but break the per-file and per-shard baselines."""
    cs = _cs()
    ids = _ids({f"tests/test_{c}.py": 4 for c in "abcd"})
    for skipped_tests in (["tests/test_a.py::test_0"], []):   # measured skipped ids, or file rows only
        timings = _timings({f"tests/test_{c}.py": {"seconds": 10, "skipped": 1 if c == "a" else 0} for c in "abcd"},
                           skipped_tests=skipped_tests)
        own = cs.owners(ids, cs.plan(ids, 4, timings))
        moved = next(t for t in ids if cs.file_of(t) == "tests/test_b.py" and own[t] != own["tests/test_a.py::test_0"])
        art = _write_shards(tmp_path / str(len(skipped_tests)), cs, ids, 4, timings, results={moved: "skip"})
        problems = cs.verify(art, 4, timings, suite_baseline=1)
        assert not any(p.startswith("the suite skipped") for p in problems)
        assert any("tests/test_b.py skipped 1" in p for p in problems)
        if skipped_tests:   # file rows alone cannot apportion a split file's baseline; the per-file check holds
            assert any(re.match(r"shard \d skipped 1 tests, its baseline is 0", p) for p in problems)


def test_refresh_averages_runs_per_test_and_keeps_long_tests_and_skips(tmp_path, monkeypatch):
    cs = _cs()
    ids = _ids({"tests/test_a.py": 2, "tests/test_b.py": 3})
    slow = {"tests/test_b.py::test_2": 9.0}
    run1 = _write_shards(tmp_path / "1", cs, ids, 2, {}, results={"tests/test_b.py::test_1": "skip"},
                         seconds=lambda t: slow.get(t, 0.5))
    run2 = _write_shards(tmp_path / "2", cs, ids, 2, {}, results={"tests/test_b.py::test_1": "skip"},
                         seconds=lambda t: 2 * slow.get(t, 0.5))
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    got = cs.refresh([run1, run2], ["r1", "r2"])
    assert got == {"suite": {"skipped": 1, "runs": ["r1", "r2"]},
                   "files": {"tests/test_a.py": {"seconds": 1.5, "skipped": 0},
                             "tests/test_b.py": {"seconds": 15.0, "skipped": 1}},
                   "tests": {"tests/test_b.py::test_2": 13.5},
                   "skipped_tests": ["tests/test_b.py::test_1"]}
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    assert cs.refresh([run1])["suite"] == {"skipped": 1, "runs": ["123"]}


def test_the_committed_timings_cover_the_suite_and_its_skip_baseline():
    cs = _cs()
    assert TIMINGS.is_file()
    data = cs.load_timings(TIMINGS)
    # The suite's skip count, measured on the sharded runs 45334404878 and 45357943761 (freeze int 3). It was 387 on
    # the single-job run 43731546225; the 18 added skips are all environmental (Natural Earth not fetched on CI, no
    # dev runs or photos), so they are expected on CI and counted here.
    # Freeze c7 maps (2026-11-29, the lander's instruction): +3, the real-data proofs of M1 (Nazca, both formats) and
    # M5 (Rome) in tests/test_freeze_c7_maps.py, needs_geo like the project's other Natural Earth tests (CI has no
    # tools/geo); their rules run in CI on the synthetic world in the same file. Round 3 (2026-11-30): +1, the Odessa
    # proof of ruling B3 (BLACK SEA drawn or recorded), needs_geo the same way.
    # Freeze c8 maps16 (2026-12-02, lander ruling on round 6b-2): +1, N5 restated as a seeded test on the real Odessa
    # 9:16 map (tests/test_maps16_round6b2_2026_12_02.py), needs Natural Earth like the tests above.
    # Layout c8 r8 (2026-12-01, lander ruling on round 7): -16, the skipped real-run ids of the retired then-and-now
    # place search (tests/test_freeze_thennow_2026_11_04.py 15, test_r4_callouts_2026_11_02.py 1), deleted with it.
    # maps16 merge with int6 (2026-12-03): 409 + 1 - 16 = 394; the per-file rows and skipped ids of both sides add up
    # to it. Recomputed from CI at the merge (RULINGS-maps16-c8.md R8). Then -1 (2026-12-03, merge review S3-1): the
    # skipped id of tests/test_freeze_board_c3.py::test_wide_end_screen_ground_says_what_it_is, deleted in layout LF1,
    # so 393 = what CI 47162090152 skipped.
    # ci1 merge (QF-75, 2026-12-03, RULINGS-wave1 step 5): CI fetches the Natural Earth data (map data job), so the
    # map tests run instead of skipping. 393 - 360 int6 skips whose reason is missing map data (marine polygons,
    # Natural Earth, country outlines, map subunits, relief, ice shelves) - 2 placeholder ids of
    # test_round15_review_2026_11_05.py's home sweep ([NOTSET-16x9], [NOTSET-9x16]: without the data the sweep has
    # no cases; with it, they are real ids that run) = 31, which is also ci1 run 46871294970's 48 skips less the 17
    # of tests deleted on int6 (layout r8: then-and-now place search 16; LF1: test_freeze_board_c3 1). What is left
    # needs dev runs, photos, UNESCO downloads or the depth model. Re-measured on the merge's own CI run 47213321393
    # (2026-12-03, 14,012 ids, map data present): 31 skips (real run inputs 12, UNESCO 8, dev photo 3, dev social
    # or runs 3, run photo 2, depth model 1, capsule 1, verified script 1), none over baseline in verify; the
    # timings below are that run's ci-shard-timings artifact.
    # rc91 (2026-12-24): 31 - 2 skips of tests/test_privacy_blur_2026_10_28.py, deleted with the face blur = 29.
    assert cs.load_suite_baseline(TIMINGS) == 29
    files = data["files"]
    assert len(files) >= 380 and all(f.startswith("tests/") and f.endswith(".py") for f in files)
    # Measured on CI (the mean of this row's runs): the per-file baselines and the skipped ids add up to the
    # suite's, so the per-file and per-shard skip checks are on.
    assert len(data["suite"]["runs"]) >= 1
    assert sum(row["skipped"] for row in files.values()) == 29 == len(data["skipped_tests"])
    assert all(row["seconds"] >= 0 and row["skipped"] >= 0 for row in files.values())
    assert all(cs.file_of(t) in files for t in list(data["tests"]) + data["skipped_tests"])
    on_disk = {p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").glob("test_*.py")}
    assert set(files) <= on_disk     # no row for a removed file


def test_a_together_group_of_a_split_file_runs_in_one_shard():
    """ci1 round 4: tests sharing one session-scoped render are one unit, so the render is paid once, in one shard;
    the rest of their (split) file still spreads over every shard."""
    cs = _cs()
    ids = _ids({"tests/test_big.py": 40, "tests/test_s1.py": 2})
    tests = {f"tests/test_big.py::test_{n}": 50.0 for n in range(10)}
    timings = _timings({"tests/test_big.py": {"seconds": 800.0, "skipped": 0},
                        "tests/test_s1.py": {"seconds": 4.0, "skipped": 0}}, tests)
    group = frozenset(f"tests/test_big.py::test_{n}" for n in (0, 3, 7))
    plan = cs.plan(ids, 4, timings, together=(group,))
    own = cs.owners(ids, plan)
    assert len({own[i] for i in group}) == 1                                    # one shard holds the whole group
    assert {own[i] for i in ids if cs.file_of(i) == "tests/test_big.py"} == {1, 2, 3, 4}
    flat = [u for us in plan for u in us]
    assert len(flat) == len(set(flat)) and all(own[i] for i in ids)            # every test once, in some shard
    assert not any(u.startswith("together") for u in flat)                     # pytest gets the ids, not the key
    assert plan == cs.plan(list(reversed(ids)), 4, timings, together=(group,))
    # The committed groups name real tests of their file.
    for g in cs.TOGETHER:
        for i in g:
            path, name = i.split("::")
            assert f"def {name}(" in (ROOT / path).read_text(encoding="utf-8"), i
