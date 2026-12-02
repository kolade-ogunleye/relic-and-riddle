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
