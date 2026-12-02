"""QF-27 / QF-75: the ratchets CI enforces. A new ruff finding fails, the lint baseline and the skip baselines only
shrink, and pyright checks exactly the modules added after the gate."""
from scripts import ci_shards, lint_ratchet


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
    # a rename carries its entry; a new file's entry that raises a rule's total does not pass
    assert lint_ratchet.grown({"src/a.py": {"E501": 2}, "src/b2.py": {"F401": 1}}, old) == []
    assert lint_ratchet.grown({"src/a.py": {"E501": 2}, "src/b.py": {"F401": 1}, "src/n.py": {"F401": 1}}, old) == [
        "rule F401 in total: 1 -> 2"]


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
    import json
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
    import json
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
    import os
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
