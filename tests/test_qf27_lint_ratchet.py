"""QF-27 / QF-75: the ratchets CI enforces. A new ruff finding fails, the lint baseline and the skip baselines only
shrink, and pyright checks exactly the modules added after the gate."""
import importlib.util
import json
import os

import pytest

from scripts import ci_shards, lint_ratchet

HERE = "tests/test_qf27_lint_ratchet.py"


def ruff_skip(installed: bool, environ) -> bool:
    """Whether the tests that run ruff itself skip: only where ruff is not installed and this is not CI."""
    return not installed and not environ.get("CI")


# ruff is a development tool: pyproject.toml's dev group, which CI installs (`uv export --all-groups`) and the
# production install (requirements.lock, exported with --no-default-groups) leaves out. The release's suite runs on
# production in the install window, where any failure rolls the install back, so there the tests that run ruff skip
# and say why. CI never skips them: with CI set they run and fail without ruff, and this file's skip baseline in
# .github/ci_shard_timings.json is 0, which the `test` job enforces (QF-75) and the gate only lets shrink.
needs_ruff = pytest.mark.skipif(
    ruff_skip(importlib.util.find_spec("ruff") is not None, os.environ),
    reason="ruff is not installed: it is a development tool (pyproject.toml's dev group; CI installs it), "
           "not one of production's packages (requirements.lock)")


def test_ci_fails_instead_of_skipping_when_ruff_is_missing():
    assert ruff_skip(False, {}) and not ruff_skip(True, {})         # outside CI: skip only without ruff
    assert not ruff_skip(False, {"CI": "true"})                     # in CI the tests run, and fail without ruff
    timings = json.loads((lint_ratchet.ROOT / ".github" / "ci_shard_timings.json").read_text(encoding="utf-8"))
    assert timings["files"][HERE]["skipped"] == 0                   # and a skip here is over the file's baseline
    assert not [t for t in timings["skipped_tests"] if t.startswith(HERE + "::")]
    workflow = (lint_ratchet.ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    shard = workflow[workflow.index("\n  shard:\n"):workflow.index("\n  lint:\n")]
    assert "uv export --locked --all-groups" in shard               # the shards install the dev group
    dev = lint_ratchet.ROOT.joinpath("pyproject.toml").read_text(encoding="utf-8").split("[dependency-groups]")[1]
    assert dev.split("]")[0].count('"ruff==') == 1
    lock = lint_ratchet.ROOT.joinpath("requirements.lock").read_text(encoding="utf-8")
    assert not [line for line in lock.splitlines() if line.startswith("ruff==")]   # production does not install it


def test_a_new_finding_is_over_its_baseline_and_an_old_one_is_not():
    baseline = {"src/a.py": {"E501": 2}, "src/b.py": {"F401": 1}}
    assert lint_ratchet.new_findings({"src/a.py": {"E501": 2}, "src/b.py": {"F401": 1}}, baseline) == []
    assert lint_ratchet.new_findings({"src/a.py": {"E501": 1}}, baseline) == []                   # fixed: fine
    assert lint_ratchet.new_findings({"src/a.py": {"E501": 3}}, baseline) == [("src/a.py", "E501", 3, 2)]
    assert lint_ratchet.new_findings({"src/a.py": {"B905": 1}}, baseline) == [("src/a.py", "B905", 1, 0)]
    assert lint_ratchet.new_findings({"src/new.py": {"F821": 1}}, baseline) == [("src/new.py", "F821", 1, 0)]


def test_update_lowers_the_baseline_and_never_raises_it():
    baseline = {"src/a.py": {"E501": 2, "F401": 1}, "src/b.py": {"B905": 1}}
    current = {"src/a.py": {"E501": 5}, "src/c.py": {"E501": 4}}
    assert lint_ratchet.lowered(current, baseline) == {"src/a.py": {"E501": 2}}


def test_the_committed_baseline_may_only_shrink():
    old = {"src/a.py": {"E501": 2}, "src/b.py": {"F401": 1}}
    assert lint_ratchet.grown({"src/a.py": {"E501": 1}}, old) == []
    assert lint_ratchet.grown({"src/a.py": {"E501": 3}, "src/b.py": {"F401": 1}}, old) == [
        "src/a.py E501: 2 -> 3", "rule E501 in total: 2 -> 3"]
    # a git rename carries its entry (review F3: only a rename does); a new file's entry is growth
    assert lint_ratchet.grown({"src/a.py": {"E501": 2}, "src/b2.py": {"F401": 1}}, old, {"src/b.py": "src/b2.py"}) == []
    assert lint_ratchet.grown({"src/a.py": {"E501": 2}, "src/b.py": {"F401": 1}, "src/n.py": {"F401": 1}}, old) == [
        "src/n.py F401: 0 -> 1 (a new entry: only a git rename carries one)", "rule F401 in total: 1 -> 2"]


def test_pyright_checks_the_modules_added_after_the_gate():
    files = ["main.py", "scripts/old.py", "scripts/new.py", "src/old.py", "src/new.py", "tests/test_x.py"]
    assert lint_ratchet.new_modules(files, {"main.py", "scripts/old.py", "src/old.py"}) == [
        "scripts/new.py", "src/new.py"]


def test_the_committed_legacy_list_names_only_tracked_modules():
    legacy = lint_ratchet.legacy()
    assert legacy and legacy <= set(lint_ratchet.pyright_scope(lint_ratchet.tracked_python())) | legacy
    assert "scripts/lint_ratchet.py" not in legacy          # the gate's own module is checked by pyright


def test_a_skip_baseline_may_only_ratchet_down():
    old = {"suite": {"skipped": 5}, "files": {"tests/test_a.py": {"skipped": 3}, "tests/test_b.py": {"skipped": 2}}}
    down = {"suite": {"skipped": 4}, "files": {"tests/test_a.py": {"skipped": 2}, "tests/test_b.py": {"skipped": 2}}}
    assert ci_shards.skip_growth(down, old) == []
    up = {"suite": {"skipped": 6}, "files": {"tests/test_a.py": {"skipped": 4}, "tests/test_b.py": {"skipped": 2}}}
    assert ci_shards.skip_growth(up, old) == ["tests/test_a.py: 3 -> 4", "the suite: 5 -> 6"]
    moved = {"suite": {"skipped": 5}, "files": {"tests/test_a.py": {"skipped": 3}, "tests/test_c.py": {"skipped": 2}}}
    assert ci_shards.skip_growth(moved, old) == []         # a renamed file keeps its baseline
    assert ci_shards.skip_growth({"files": {}}, old) == ["the suite: 5 -> None"]


def test_the_ratchet_commands_exit_non_zero_on_growth(tmp_path, capsys):
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    old.write_text(json.dumps({"files": {"src/a.py": {"E501": 1}}}), encoding="utf-8")
    new.write_text(json.dumps({"files": {"src/a.py": {"E501": 2}}}), encoding="utf-8")
    assert lint_ratchet.main(["shrink-only", "--old", str(old), "--baseline", str(new)]) == 1
    assert lint_ratchet.main(["shrink-only", "--old", str(new), "--baseline", str(old)]) == 0
    assert lint_ratchet.main(["shrink-only", "--old", str(tmp_path / "none.json"), "--baseline", str(new)]) == 0
    old.write_text(json.dumps({"suite": {"skipped": 1}, "files": {}}), encoding="utf-8")
    new.write_text(json.dumps({"suite": {"skipped": 2}, "files": {}}), encoding="utf-8")
    assert ci_shards.main(["ratchet", "--old", str(old), "--timings", str(new)]) == 1
    assert ci_shards.main(["ratchet", "--old", str(new), "--timings", str(old)]) == 0
    assert "a skip baseline grew" in capsys.readouterr().out


def test_check_fails_while_a_fixed_finding_is_left_in_the_baseline():
    baseline = {"src/a.py": {"F401": 3, "E501": 1}}
    assert lint_ratchet.below_baseline({"src/a.py": {"F401": 3, "E501": 1}}, baseline) == []
    assert lint_ratchet.below_baseline({"src/a.py": {"F401": 2, "E501": 1}}, baseline) == [("src/a.py", "F401", 2, 3)]
    assert lint_ratchet.below_baseline({}, baseline) == [("src/a.py", "E501", 0, 1), ("src/a.py", "F401", 0, 3)]


def _git(repo, *args):
    import subprocess
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


def _commit(repo, files, message):
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8", newline="\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _repo(tmp_path, with_baseline=True):
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "landing")
    files = {"pyproject.toml": '[tool.ruff.lint]\nselect = ["F"]\n', "main.py": "import os\nimport sys\n"}
    if with_baseline:
        files[".github/ruff_baseline.json"] = {"files": {"main.py": {"F401": 2}}}
    base = _commit(repo, files, "landing")
    _git(repo, "checkout", "-q", "-b", "stream")
    return repo, base


@needs_ruff
def test_a_baseline_grown_in_an_earlier_commit_of_the_push_fails(tmp_path):
    """Review F1: the growth sits in HEAD~1 and HEAD changes only a README; the gate compares with the merge base."""
    for with_baseline in (True, False):     # the base's baseline, or (before the gate) the base's own findings
        repo, base = _repo(tmp_path / str(with_baseline), with_baseline)
        _commit(repo, {"main.py": "import os\nimport sys\nimport json\n",
                       ".github/ruff_baseline.json": {"files": {"main.py": {"F401": 3}}}}, "grow")
        _commit(repo, {"README.md": "docs\n"}, "docs")
        assert lint_ratchet.compare_base("landing", cwd=repo) == base
        problems = lint_ratchet.since(base, repo)
        assert any("main.py F401" in p and "json" in p for p in problems), problems
        assert any("baseline grew: main.py F401: 2 -> 3" in p for p in problems), problems


@needs_ruff
def test_fixing_one_finding_and_adding_another_of_the_same_rule_fails(tmp_path):
    """Review F2: the counts stay equal, the new finding is still new."""
    repo, base = _repo(tmp_path)
    _commit(repo, {"main.py": "import os\nimport json\n"}, "swap")
    problems = lint_ratchet.since(base, repo)
    assert len(problems) == 1 and "`json` imported but unused" in problems[0], problems
    _commit(repo, {"main.py": "import os\n\nimport sys\n",
                   ".github/ruff_baseline.json": {"files": {"main.py": {"F401": 2}}}}, "moved, not new")
    assert lint_ratchet.since(base, repo) == []


def test_no_merge_base_fails_the_gate(tmp_path, capsys):
    repo, _ = _repo(tmp_path)
    assert lint_ratchet.compare_base("origin/no-such-branch", cwd=repo) is None
    here = os.getcwd()
    try:
        os.chdir(repo)
        assert lint_ratchet.main(["base", "--landing", "origin/no-such-branch"]) == 1
    finally:
        os.chdir(here)
    assert "no merge base" in capsys.readouterr().err


def test_on_the_landing_branch_itself_the_push_is_compared_with_its_previous_tip(tmp_path):
    repo, base = _repo(tmp_path)
    _git(repo, "checkout", "-q", "landing")
    one = _commit(repo, {"a.txt": "1"}, "one")
    _commit(repo, {"b.txt": "2"}, "two")
    assert lint_ratchet.compare_base("landing", before=base, cwd=repo) == base       # the whole push
    assert lint_ratchet.compare_base("landing", before="0" * 40, cwd=repo) == one    # else the first parent


@needs_ruff
def test_a_new_noqa_is_a_new_finding(tmp_path):
    """Review F3: a file-level `# ruff: noqa` or a per-line `# noqa` hides nothing from the gate."""
    for name, text in (("file-level", "# ruff: noqa\nimport os\nimport sys\nimport json\n"),
                       ("per-line", "import os\nimport sys\nimport json  # noqa: F401\n")):
        repo, base = _repo(tmp_path / name)
        _commit(repo, {"main.py": text}, name)
        problems = lint_ratchet.since(base, repo)
        assert len(problems) == 1 and "`json` imported but unused" in problems[0], (name, problems)
        assert lint_ratchet.counts(lint_ratchet.ruff_findings(repo), repo) == {"main.py": {"F401": 3}}


@needs_ruff
def test_a_narrowed_ruff_configuration_fails(tmp_path):
    """Review F3: a narrowed select, a new per-file ignore or exclude, or a ruff.toml in a subfolder hides a finding
    the base's configuration reports."""
    narrowed = {
        "select": '[tool.ruff.lint]\nselect = ["E"]\n',
        "per-file-ignores": '[tool.ruff.lint]\nselect = ["F"]\n'
                            '[tool.ruff.lint.per-file-ignores]\n"main.py" = ["F401"]\n',
        "exclude": '[tool.ruff]\nextend-exclude = ["main.py"]\n[tool.ruff.lint]\nselect = ["F"]\n',
    }
    for name, config in narrowed.items():
        repo, base = _repo(tmp_path / name)
        _commit(repo, {"pyproject.toml": config, ".github/ruff_baseline.json": {"files": {}}}, name)
        problems = lint_ratchet.since(base, repo)
        assert problems and all("hides a finding the base's reports: main.py F401" in p for p in problems), \
            (name, problems)
    repo, base = _repo(tmp_path / "widened")     # a wider rule set hides nothing
    _commit(repo, {"pyproject.toml": '[tool.ruff.lint]\nselect = ["F", "E"]\n'}, "widened")
    assert lint_ratchet.since(base, repo) == []
    repo, base = _repo(tmp_path / "nested")      # a subfolder's ruff.toml is not read
    _commit(repo, {"pkg/ruff.toml": '[lint]\nselect = ["E"]\n', "pkg/mod.py": "import re\n"}, "nested")
    problems = lint_ratchet.since(base, repo)
    assert len(problems) == 1 and "pkg/mod.py F401 `re` imported" in problems[0], problems


def _module(extra=0):
    body = "".join(f"value_{i} = {i} * 2  # a line of the module\n" for i in range(12))
    return "import os\nimport sys\n" + body + "".join(f"added_{i} = {i}\n" for i in range(extra))


@needs_ruff
def test_only_a_true_rename_carries_findings_and_the_baseline_entry(tmp_path):
    """Review F3: a deleted file's entry cannot move onto an unrelated new file, and a "rename" under 90 % similarity
    is a new file."""
    assert lint_ratchet.grown({"b.py": {"F401": 2}}, {"a.py": {"F401": 2}}) == \
        ["b.py F401: 0 -> 2 (a new entry: only a git rename carries one)"]
    assert lint_ratchet.grown({"b.py": {"F401": 2}}, {"a.py": {"F401": 2}}, {"a.py": "b.py"}) == []
    assert lint_ratchet.grown({"a.py": {"F401": 2}, "b.py": {"F401": 2}}, {"a.py": {"F401": 2}}, {"a.py": "b.py"})
    for extra, expect_new in ((0, False), (6, True)):    # identical (100 %) and about 70 % similar
        repo = tmp_path / f"r{extra}"
        repo.mkdir()
        _git(repo, "init", "-q", "-b", "landing")
        base = _commit(repo, {"pyproject.toml": '[tool.ruff.lint]\nselect = ["F"]\n', "main.py": _module(),
                              ".github/ruff_baseline.json": {"files": {"main.py": {"F401": 2}}}}, "landing")
        _git(repo, "checkout", "-q", "-b", "stream")
        (repo / "main.py").unlink()
        _commit(repo, {"app.py": _module(extra), ".github/ruff_baseline.json": {"files": {"app.py": {"F401": 2}}}},
                "rename")
        problems = lint_ratchet.since(base, repo)
        if expect_new:
            assert any("new finding since the base: app.py F401 `os`" in p for p in problems), problems
            assert any("baseline grew: app.py F401: 0 -> 2" in p for p in problems), problems
        else:
            assert problems == [], problems


def test_legacy_update_regenerates_the_pyright_legacy_list(tmp_path, monkeypatch, capsys):
    """Review F5: the list keeps its tracked entries, drops deleted modules and, with --base, takes in every module
    of that commit (the landing tip at a merge); the stream's own new modules stay checked."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "landing")
    landing = _commit(repo, {"src/old.py": "x = 1\n", "src/landed.py": "y = 2\n",
                             ".github/pyright_legacy.txt": "# header\nsrc/old.py\nsrc/gone.py\n"}, "landing")
    _commit(repo, {"src/mine.py": "z = 3\n"}, "stream")
    assert lint_ratchet.regenerated_legacy(repo) == ["src/old.py"]
    assert lint_ratchet.regenerated_legacy(repo, landing) == ["src/landed.py", "src/old.py"]
    monkeypatch.setattr(lint_ratchet, "ROOT", repo)
    monkeypatch.setattr(lint_ratchet, "LEGACY", repo / ".github" / "pyright_legacy.txt")
    assert lint_ratchet.main(["legacy-update", "--base", landing]) == 0
    assert lint_ratchet.LEGACY.read_text(encoding="utf-8").splitlines()[-2:] == ["src/landed.py", "src/old.py"]
    capsys.readouterr()
    assert lint_ratchet.main(["new-modules"]) == 0
    assert capsys.readouterr().out.split() == ["src/mine.py"]


def test_pre_commit_runs_the_lint_jobs_commands():
    """Review F4: pre-commit runs the same check, gate and pyright commands as the lint job, on every commit."""
    import re
    root = lint_ratchet.ROOT
    workflow = (root / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    lint = workflow[workflow.index("\n  lint:\n"):workflow.index("\n  windows:\n")]
    assert re.findall(r"run: python scripts/lint_ratchet\.py (\w+)", lint) == ["check", "gate", "pyright"]
    config = (root / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    local = config[config.index("- repo: local"):]
    assert re.findall(r"entry: python scripts/lint_ratchet\.py (\w+)", local) == ["check", "gate", "pyright"]
    hooks = local.split("      - id: ")[1:]
    assert len(hooks) == 3 and all("always_run: true" in h and "pass_filenames: false" in h and "types:" not in h
                                   for h in hooks)
    assert lint_ratchet.workflow_env("LANDING_BRANCH") and lint_ratchet.workflow_env("PYRIGHT_VERSION")


@needs_ruff
def test_the_gate_without_a_landing_branch(tmp_path, capsys):
    """CI (--strict) fails without a base; pre-commit in a clone without the landing branch compares with HEAD."""
    repo, _ = _repo(tmp_path)
    _commit(repo, {"README.md": "x\n"}, "head")
    assert lint_ratchet.gate("origin/none", strict=True, root=repo)[0].startswith("no merge base")
    assert lint_ratchet.gate("origin/none", root=repo) == []
    (repo / "main.py").write_text("import os\nimport sys\nimport re\n", encoding="utf-8", newline="\n")
    problems = lint_ratchet.gate("origin/none", root=repo)
    assert len(problems) == 1 and "`re` imported but unused" in problems[0], problems
    assert "comparing the working tree with HEAD" in capsys.readouterr().out


@needs_ruff
def test_the_gate_ratchets_the_windows_shards_skip_baselines_too(tmp_path, capsys):
    """r3: the Windows shards' skip baselines (.github/ci_shard_timings_windows.json) only shrink, like the Linux
    shards'; a growth in either file fails the gate and names the file; removing a file is a growth too."""
    assert lint_ratchet.TIMINGS_FILES == ("ci_shard_timings.json", "ci_shard_timings_windows.json")
    repo, _ = _repo(tmp_path)
    _git(repo, "checkout", "-q", "landing")
    script = (lint_ratchet.ROOT / "scripts" / "ci_shards.py").read_text(encoding="utf-8")
    timings = {"suite": {"skipped": 1}, "files": {"tests/test_a.py": {"seconds": 1.0, "skipped": 1}}}
    _commit(repo, {"scripts/ci_shards.py": script, ".github/ci_shard_timings.json": timings,
                   ".github/ci_shard_timings_windows.json": timings}, "both baselines")
    _git(repo, "checkout", "-q", "-B", "stream")
    assert lint_ratchet.gate("landing", root=repo) == []
    grown = {"suite": {"skipped": 2}, "files": {"tests/test_a.py": {"seconds": 1.0, "skipped": 2}}}
    _commit(repo, {".github/ci_shard_timings_windows.json": grown}, "a Windows skip more")
    problems = lint_ratchet.gate("landing", root=repo)
    assert problems == ["a skip baseline grew in .github/ci_shard_timings_windows.json (scripts/ci_shards.py "
                        "ratchet, above)"], problems
    assert "tests/test_a.py: 1 -> 2" in capsys.readouterr().out
    _git(repo, "rm", "-q", ".github/ci_shard_timings_windows.json")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "no Windows baselines")
    problems = lint_ratchet.gate("landing", root=repo)
    assert problems == ["a skip baseline grew in .github/ci_shard_timings_windows.json (scripts/ci_shards.py "
                        "ratchet, above)"], problems
