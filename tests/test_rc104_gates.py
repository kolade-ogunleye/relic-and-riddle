"""rc104: the size and layer ratchets and the per-subsystem test selection (docs/architecture-layers.md).

Each gate holds a number the tree already has and fails only when it rises. The cases are small made-up trees; the
real tree's numbers are CI's to check (the lint job), apart from the mapping, which must name every module."""
import ast
import json
import re
import subprocess

import pytest

from scripts import layer_ratchet, size_ratchet, tests_for


def long_function(name: str, lines: int, indent: str = "") -> str:
    return f"{indent}def {name}():\n" + "".join(f"{indent}    x = {i}\n" for i in range(lines - 1))


# ---- size ratchet -------------------------------------------------------------------------------------------------

def test_only_units_over_the_threshold_are_measured_and_methods_count_under_their_class():
    source = ("class Bot:\n" + long_function("handle", 12, "    ") + long_function("small", 3, "    ")
              + long_function("outer", 5) + "    def inner():\n" + "".join("        y = 1\n" for _ in range(11)))
    assert size_ratchet.functions(source) == {"Bot.handle": 12, "Bot.small": 3, "outer": 17, "outer.inner": 12}
    sizes = size_ratchet.measure({"src/a.py": source, "src/b.py": "x = 1\n"}, file_lines=30, function_lines=10)
    assert sizes == {"files": {"src/a.py": 33},
                     "functions": {"src/a.py": {"Bot.handle": 12, "outer": 17, "outer.inner": 12}}}


def test_the_scope_is_source_not_tests():
    assert size_ratchet.in_scope("main.py") and size_ratchet.in_scope("src/graphics.py")
    assert size_ratchet.in_scope("scripts/ci_shards.py") and size_ratchet.in_scope("deployment/windows/runtime/x.py")
    for path in ("tests/test_a.py", "deployment/windows/runtime/tests/test_content_runtime.py", "docs/reviews/x.py",
                 "src/notes.md", "mainframe.py", "scripts/conftest.py"):
        assert not size_ratchet.in_scope(path), path


def test_growth_and_a_new_oversize_unit_fail_and_shrinking_does_not():
    baseline = {"files": {"src/a.py": 2000}, "functions": {"src/a.py": {"render": 400}}}
    same = {"files": {"src/a.py": 2000}, "functions": {"src/a.py": {"render": 400}}}
    assert size_ratchet.check(same, baseline) == []
    smaller = {"files": {"src/a.py": 1900}, "functions": {}}                     # the function fell under the threshold
    assert size_ratchet.check(smaller, baseline) == []
    grew = {"files": {"src/a.py": 2001}, "functions": {"src/a.py": {"render": 401}}}
    problems = size_ratchet.check(grew, baseline)
    assert problems[0] == "src/a.py: 2001 lines, recorded 2000"
    assert problems[1] == "src/a.py::render: 401 lines, recorded 400"
    new = {"files": {"src/a.py": 2000, "src/new.py": 1501}, "functions": {"src/a.py": {"render": 400, "added": 151}}}
    problems = size_ratchet.check(new, baseline)
    assert "src/a.py::added: 151 lines, a new function over 150" in problems
    assert "src/new.py: 1501 lines, a new file over 1500" in problems
    assert "may not grow" in problems[-1]                                         # and it says what to do instead


def test_exact_also_fails_on_a_shrink_that_is_not_written_down():
    baseline = {"files": {"src/a.py": 2000}, "functions": {"src/a.py": {"render": 400}}}
    smaller = {"files": {"src/a.py": 1900}, "functions": {}}
    problems = size_ratchet.check(smaller, baseline, exact=True)
    assert len(problems) == 2 and all("size_ratchet.py update" in p for p in problems)
    assert "under the threshold" in problems[1]


def test_update_lowers_freely_and_raises_only_with_a_reason_that_is_kept():
    baseline = {"files": {"src/a.py": 2000, "src/gone.py": 1600}, "functions": {"src/a.py": {"render": 400}}}
    lower = {"files": {"src/a.py": 1800}, "functions": {"src/a.py": {"render": 390}}}
    data = size_ratchet.updated(lower, baseline)
    assert data["files"] == {"src/a.py": 1800} and data["functions"] == {"src/a.py": {"render": 390}}
    assert data["thresholds"] == {"file": 1500, "function": 150} and "growth" not in data
    higher = {"files": {"src/a.py": 2010}, "functions": {"src/a.py": {"render": 400, "moved_in": 200}}}
    with pytest.raises(ValueError) as refused:
        size_ratchet.updated(higher, baseline)
    assert "src/a.py: 2010 lines, recorded 2000" in str(refused.value) and "--allow-growth" in str(refused.value)
    with pytest.raises(ValueError):
        size_ratchet.updated(higher, baseline, reason="   ")                      # blank is no reason
    data = size_ratchet.updated(higher, baseline, reason="render_map moved in whole from b.py")
    assert data["files"] == {"src/a.py": 2010}
    assert data["growth"] == [
        {"path": "src/a.py", "from": 2000, "to": 2010, "reason": "render_map moved in whole from b.py"},
        {"path": "src/a.py", "from": 0, "to": 200, "reason": "render_map moved in whole from b.py",
         "function": "moved_in"}]
    later = {"files": {}, "functions": {"src/a.py": {"moved_in": 180}}}           # the file fell under the threshold:
    assert [g["to"] for g in size_ratchet.updated(later, data)["growth"]] == [200]  # its growth note goes with it


def test_the_first_baseline_needs_no_reason():
    current = {"files": {"src/a.py": 2000}, "functions": {}}
    assert size_ratchet.updated(current, {})["files"] == {"src/a.py": 2000}


# ---- layer ratchet ------------------------------------------------------------------------------------------------

MAPPING = {
    "layers": [{"name": "foundation"}, {"name": "content"}, {"name": "control"}],
    "subsystems": {"platform": "Platform", "research": "Research", "operator": "Operator"},
    "modules": {"config": {"subsystem": "platform", "layer": "foundation"},
                "db": {"subsystem": "platform", "layer": "foundation"},
                "facts": {"subsystem": "research", "layer": "content"},
                "bot": {"subsystem": "operator", "layer": "control"},
                "main": {"subsystem": "platform", "layer": "control"}},
}


def tree(tmp_path, files: dict[str, str]):
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    return tmp_path


def test_every_import_form_is_seen_function_level_included_and_type_checking_is_not():
    names = {"config", "db", "facts", "bot", "main", "pack", "pack.deep"}
    source = (
        "import os\nimport json as config\n"                       # not ours, whatever it is called
        "from src import config, db\n"
        "from src.facts import check\n"
        "import src.bot\n"
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n    from src import bot\n"
        "else:\n    from src import db\n"
        "def f():\n    from . import facts\n    from .bot import send\n    import main\n    from main import _notice\n"
        "class C:\n    def g(self):\n        from .pack.deep import x\n        from .pack import deep, other\n")
    found = layer_ratchet.imports(source, names, package=())
    assert [(t, lazy) for t, _line, lazy in found] == [
        ("config", False), ("db", False), ("facts", False), ("bot", False), ("db", False),
        ("facts", True), ("bot", True), ("main", True), ("main", True),
        ("pack.deep", True), ("pack.deep", True), ("pack", True)]
    outside = layer_ratchet.imports("from . import facts\nfrom src import db\n", names)   # a test file: no package
    assert outside == [("db", 2, False)]


def test_upward_imports_are_counted_per_statement_and_same_layer_or_downward_are_not(tmp_path):
    root = tree(tmp_path, {
        "main.py": "from src import bot, config\n",
        "src/config.py": "def late():\n    from . import facts\n    from .bot import send\n",
        "src/db.py": "from . import config\ndef a():\n    from .bot import send\ndef b():\n    from .bot import ask\n",
        "src/facts.py": "from . import config, db\nfrom src.bot import send\n",
        "src/bot.py": "from . import facts\ndef run():\n    import main\n",
        "src/__pycache__/junk.py": "from src import bot\n",
    })
    assert set(layer_ratchet.modules(root)) == {"main", "config", "db", "facts", "bot"}
    up = layer_ratchet.upward(layer_ratchet.graph(root), MAPPING)
    assert up == {"config": {"bot": 1, "facts": 1}, "db": {"bot": 2}, "facts": {"bot": 1}}
    assert layer_ratchet.total(up) == 5
    reaching, reached = layer_ratchet.offenders(up)
    assert reaching == [("config", 2), ("db", 2), ("facts", 1)] and reached == [("bot", 4), ("facts", 1)]


def test_the_check_fails_only_when_the_total_rises_and_names_what_rose():
    names = set(MAPPING["modules"])
    edges = {"db": {"bot": 2}, "facts": {"bot": 1, "config": 3}}
    baseline = {"total": 3, "upward": {"db": {"bot": 2}, "facts": {"bot": 1}}}
    assert layer_ratchet.check(edges, MAPPING, baseline, names) == []
    moved = {"db": {"bot": 1}, "config": {"bot": 2}}                               # one moved, the total is the same
    assert layer_ratchet.check(moved, MAPPING, baseline, names) == []
    fewer = {"db": {"bot": 1}}
    assert layer_ratchet.check(fewer, MAPPING, baseline, names) == []
    assert "layer_ratchet.py update" in layer_ratchet.check(fewer, MAPPING, baseline, names, exact=True)[0]
    more = {"db": {"bot": 2, "facts": 1}, "facts": {"bot": 1}}
    problems = layer_ratchet.check(more, MAPPING, baseline, names)
    assert problems[0].startswith("4 upward imports, the baseline holds 3")
    assert problems[1] == "  db imports facts (foundation -> content): 1, baseline 0"


def test_an_unmapped_module_a_stale_row_and_an_unknown_layer_fail():
    names = set(MAPPING["modules"]) - {"db"} | {"new_module"}
    mapping = json.loads(json.dumps(MAPPING))
    mapping["modules"]["facts"]["layer"] = "middle"
    mapping["modules"]["bot"]["subsystem"] = "robots"
    problems = layer_ratchet.check({}, mapping, {"total": 0, "upward": {}}, names)
    assert problems[0].startswith("new_module: not in the mapping")
    assert problems[1].startswith("db: in the mapping, but there is no such module")
    assert "bot: unknown subsystem 'robots'" in problems and "facts: unknown layer 'middle'" in problems


def test_the_layer_baseline_rises_only_with_a_reason_that_is_kept():
    baseline = layer_ratchet.updated({"db": {"bot": 2}}, MAPPING, {})
    assert baseline == {"total": 2, "upward": {"db": {"bot": 2}}}
    assert layer_ratchet.updated({"db": {"bot": 1}}, MAPPING, baseline) == {"total": 1, "upward": {"db": {"bot": 1}}}
    with pytest.raises(ValueError) as refused:
        layer_ratchet.updated({"db": {"bot": 3}}, MAPPING, baseline)
    assert "--allow-growth" in str(refused.value)
    data = layer_ratchet.updated({"db": {"bot": 3}}, MAPPING, baseline, reason="db moved up a layer next release")
    assert data["total"] == 3
    assert data["growth"] == [{"from": 2, "to": 3, "reason": "db moved up a layer next release"}]


def test_the_command_line_checks_updates_and_refuses(tmp_path, capsys):
    root = tree(tmp_path, {"main.py": "from src import bot\n", "src/config.py": "", "src/db.py": "",
                           "src/facts.py": "def f():\n    from . import bot\n", "src/bot.py": ""})
    mapping, baseline = tmp_path / "layers.json", tmp_path / "baseline.json"
    mapping.write_bytes(json.dumps(MAPPING).encode("utf-8"))
    common = ["--root", str(root), "--mapping", str(mapping), "--baseline", str(baseline)]
    assert layer_ratchet.main(["update", *common]) == 0
    assert baseline.read_bytes().endswith(b"}\n") and b"\r" not in baseline.read_bytes()
    assert layer_ratchet.main(["check", *common]) == 0
    assert "upward imports: 1 (baseline 1) in 1 of 5 modules" in capsys.readouterr().out
    (root / "src" / "db.py").write_bytes(b"def g():\n    from .facts import f\n")
    assert layer_ratchet.main(["check", *common]) == 1
    assert "db imports facts (foundation -> content): 1, baseline 0" in capsys.readouterr().err
    assert layer_ratchet.main(["update", *common]) == 1                            # no reason, no rise
    assert layer_ratchet.main(["update", *common, "--allow-growth", "a test"]) == 0
    assert json.loads(baseline.read_text(encoding="utf-8"))["growth"][0]["reason"] == "a test"
    (root / "src" / "extra.py").write_bytes(b"")
    assert layer_ratchet.main(["check", *common]) == 1
    assert "extra: not in the mapping" in capsys.readouterr().err


def test_the_committed_mapping_names_every_module_of_this_tree_and_no_other():
    mapping = layer_ratchet.load(layer_ratchet.MAPPING)
    # the repository's modules, not whatever lies in the folder: the suite also runs where the code is only installed
    assert layer_ratchet.mapping_problems(mapping, set(layer_ratchet.modules(tracked_only=True))) == []
    assert layer_ratchet.placement_problems(mapping, layer_ratchet.load(layer_ratchet.BASELINE)) == []
    assert len(mapping["layers"]) == 5 and 6 <= len(mapping["subsystems"]) <= 8
    used = {row["subsystem"] for row in mapping["modules"].values()}
    assert used == set(mapping["subsystems"])                                      # no empty subsystem
    doc = (layer_ratchet.ROOT / "docs" / "architecture-layers.md").read_text(encoding="utf-8")
    for name in [layer["name"] for layer in mapping["layers"]] + list(mapping["subsystems"]):
        assert f"`{name}`" in doc, name                                            # the document defines each one
    baseline = layer_ratchet.load(layer_ratchet.BASELINE)
    assert baseline["total"] == layer_ratchet.total(baseline["upward"])
    assert set(baseline["upward"]) <= set(mapping["modules"])


# ---- subsystem test selection -------------------------------------------------------------------------------------

def test_a_test_file_belongs_to_the_subsystems_it_imports_its_helpers_included():
    names = set(MAPPING["modules"])
    sources = {
        "tests/test_facts.py": "from src import facts, config\n",
        "tests/test_bot.py": "def test_x():\n    from src.bot import send\n    import main\n",
        "tests/test_through_rig.py": "from tests.test_bot import rig\nfrom tests import support\n",
        "tests/test_bare.py": "from test_facts import helper\n",
        "tests/support.py": "from src import db\n",
        "tests/test_tool.py": "from scripts import ci_shards\n",
        "tests/test_text.py": "import re\n",
    }
    found = tests_for.file_modules(sources, names)
    assert found["tests/test_through_rig.py"] == ({"bot", "main", "db"}, False)
    assert found["tests/test_bare.py"] == ({"facts", "config"}, False)
    table = {path: tests_for.subsystems(*found[path], MAPPING) for path in sources if tests_for.is_test(path)}
    assert table == {
        "tests/test_facts.py": {"platform": 1, "research": 1},
        "tests/test_bot.py": {"operator": 1, "platform": 1},
        "tests/test_through_rig.py": {"operator": 1, "platform": 2},
        "tests/test_bare.py": {"platform": 1, "research": 1},
        "tests/test_tool.py": {"tooling": 1},
        "tests/test_text.py": {"unassigned": 1},
    }
    assert tests_for.select(table, "research") == ["tests/test_facts.py", "tests/test_bare.py"]
    assert tests_for.select(table, "platform", only_primary=True) == [
        "tests/test_facts.py", "tests/test_bot.py", "tests/test_through_rig.py", "tests/test_bare.py"]
    assert tests_for.select(table, "operator", only_primary=True) == ["tests/test_bot.py"]
    assert tests_for.select(table, None) == list(table)


def test_the_fast_tier_is_the_measured_files_under_the_limit():
    measured = tests_for.seconds({"files": {"tests/a.py": {"seconds": 0.4, "skipped": 0},
                                            "tests/b.py": {"seconds": 3.0}, "tests/c.py": {"skipped": 1}}})
    assert measured == {"tests/a.py": 0.4, "tests/b.py": 3.0}
    quick, unknown = tests_for.fast(["tests/a.py", "tests/b.py", "tests/c.py", "tests/new.py"], measured, 3.0)
    assert quick == ["tests/a.py"] and unknown == ["tests/c.py", "tests/new.py"]    # no row: its time is not known


def test_the_command_line_prints_one_subsystems_files_for_pytest(tmp_path, capsys):
    root = tree(tmp_path, {
        "main.py": "", "src/config.py": "", "src/db.py": "", "src/facts.py": "", "src/bot.py": "",
        "tests/conftest.py": "from src import config\n",
        "tests/test_facts.py": "from src import facts\n",
        "tests/test_slow_facts.py": "from src.facts import f\nfrom src import bot, db\n",
        "tests/test_bot.py": "from src import bot\n",
    })
    mapping, timings = tmp_path / "layers.json", tmp_path / "timings.json"
    mapping.write_bytes(json.dumps(MAPPING).encode("utf-8"))
    timings.write_bytes(json.dumps({"files": {"tests/test_facts.py": {"seconds": 0.2},
                                              "tests/test_slow_facts.py": {"seconds": 40.0}}}).encode("utf-8"))
    common = ["--root", str(root), "--mapping", str(mapping), "--timings", str(timings)]
    assert tests_for.main(["research", *common]) == 0
    assert capsys.readouterr().out.split() == ["tests/test_facts.py", "tests/test_slow_facts.py"]
    assert tests_for.main(["research", "--fast", *common]) == 0
    assert capsys.readouterr().out.split() == ["tests/test_facts.py"]
    assert tests_for.main(["fast", *common]) == 0
    out = capsys.readouterr()
    assert out.out.split() == ["tests/test_facts.py"] and "1 files have no measured time" in out.err
    assert tests_for.main(["research", "--primary", *common]) == 0
    assert capsys.readouterr().out.split() == ["tests/test_facts.py", "tests/test_slow_facts.py"]   # a three-way tie
    assert tests_for.main(["map", *common]) == 0
    assert json.loads(capsys.readouterr().out)["tests/test_bot.py"] == {"operator": 1}
    assert tests_for.main(["graphics", *common]) == 2
    assert "is no subsystem" in capsys.readouterr().err


# ---- review round 2: the mapping is held, the baselines are compared with an earlier commit, and the rest ------------

def git(repo, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def commit(repo, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def recorded(mapping: dict = MAPPING, **more) -> dict:
    """A baseline that records `mapping`'s placement."""
    return {"total": 0, "upward": {}, "layers": layer_ratchet.layer_order(mapping),
            "placement": layer_ratchet.placement(mapping), **more}


def changed(**rows) -> dict:
    mapping = json.loads(json.dumps(MAPPING))
    for name, row in rows.items():
        if row is None:
            del mapping["modules"][name]
        else:
            mapping["modules"][name] = {**mapping["modules"].get(name, {}), **row}
    return mapping


def test_lifting_every_module_to_the_top_layer_no_longer_passes_the_gate():
    """S1: with every module in `control` nothing points upward, and the count alone would pass."""
    lifted = changed(**{name: {"layer": "control"} for name in MAPPING["modules"]})
    edges = {"db": {"bot": 2}, "facts": {"bot": 1}}
    baseline = recorded(total=3, upward=edges)
    assert layer_ratchet.check(edges, lifted, baseline, set(MAPPING["modules"])) == []      # the count: 0 of 3
    problems = layer_ratchet.placement_problems(lifted, baseline)
    assert len(problems) == 3                                                               # config, db and facts
    assert problems[0].startswith("config: the mapping says platform/control, the baseline records "
                                  "platform/foundation") and "--allow-move" in problems[0]
    assert layer_ratchet.placement_problems(MAPPING, baseline) == []


def test_every_difference_between_the_mapping_and_the_recorded_placement_fails_the_check():
    baseline = recorded()
    new = layer_ratchet.placement_problems(changed(extra={"subsystem": "research", "layer": "content"}), baseline)
    assert new == ["extra: placed in the mapping (research/content), not yet in the baseline: run "
                   "`python scripts/layer_ratchet.py update` and commit it"]
    gone = layer_ratchet.placement_problems(changed(db=None), baseline)
    assert len(gone) == 1 and gone[0].startswith("db: gone from the mapping, the baseline still records it")
    regrouped = layer_ratchet.placement_problems(changed(db={"subsystem": "research"}), baseline)
    assert len(regrouped) == 1 and "research/foundation" in regrouped[0] and "--allow-move" not in regrouped[0]
    reordered = json.loads(json.dumps(MAPPING))
    reordered["layers"].reverse()                                 # the same rows, and everything upward is now downward
    order = layer_ratchet.placement_problems(reordered, baseline)
    assert len(order) == 1 and order[0].startswith("the layers are control, content, foundation; the baseline records")
    for unrecorded in ({"total": 0, "upward": {}}, {"total": 0, "upward": {}, "placement": {}}, {}):
        assert "does not record where the modules are placed" in layer_ratchet.placement_problems(
            MAPPING, unrecorded)[0]                               # the record cannot be dropped to pass either


def test_update_moves_a_module_only_with_a_reason_and_says_everything_that_changed():
    baseline = recorded()
    data, lines = layer_ratchet.with_placement({"total": 0, "upward": {}}, MAPPING, {})
    assert data == baseline and lines == ["placement recorded for the first time: 5 modules"]
    assert layer_ratchet.with_placement({"total": 0, "upward": {}}, MAPPING, baseline) == (baseline, [])
    mapping = changed(db={"layer": "control"}, config={"subsystem": "research"}, facts=None,
                      extra={"subsystem": "research", "layer": "content"})
    with pytest.raises(ValueError) as refused:
        layer_ratchet.with_placement({"total": 0, "upward": {}}, mapping, baseline)
    assert "--allow-move" in str(refused.value)
    assert "moved: db platform/foundation -> platform/control" in str(refused.value)
    with pytest.raises(ValueError):
        layer_ratchet.with_placement({"total": 0, "upward": {}}, mapping, baseline, reason="  ")
    data, lines = layer_ratchet.with_placement({"total": 0, "upward": {}}, mapping, baseline, reason="db starts jobs")
    assert lines == ["moved: db platform/foundation -> platform/control", "placed: extra (research/content)",
                     "removed: facts (research/content)",
                     "regrouped: config platform/foundation -> research/foundation"]
    assert data["moves"] == [{"module": "db", "from": "platform/foundation", "to": "platform/control",
                              "reason": "db starts jobs"}]
    assert data["placement"] == layer_ratchet.placement(mapping)
    assert layer_ratchet.placement_problems(mapping, data) == []
    reordered = json.loads(json.dumps(MAPPING))
    reordered["layers"].reverse()
    with pytest.raises(ValueError):
        layer_ratchet.with_placement({"total": 0, "upward": {}}, reordered, baseline)
    data, lines = layer_ratchet.with_placement({"total": 0, "upward": {}}, reordered, baseline, reason="upside down")
    assert lines == ["layers: foundation, content, control -> control, content, foundation"]
    assert data["moves"] == [{"layers": ["control", "content", "foundation"],
                              "from": ["foundation", "content", "control"], "reason": "upside down"}]
    assert layer_ratchet.count_changes({"db": {"bot": 3}, "facts": {"bot": 1}}, {"db": {"bot": 2, "facts": 1}}) == [
        "db imports bot: 2 -> 3", "db imports facts: 1 -> 0", "facts imports bot: 0 -> 1"]


def test_the_command_line_holds_the_mapping_and_update_prints_what_changed(tmp_path, capsys):
    root = tree(tmp_path, {"main.py": "", "src/config.py": "", "src/db.py": "def g():\n    from .facts import f\n",
                           "src/facts.py": "def f():\n    from . import bot\n", "src/bot.py": ""})
    mapping, baseline = tmp_path / "layers.json", tmp_path / "baseline.json"
    mapping.write_bytes(json.dumps(MAPPING).encode("utf-8"))
    common = ["--root", str(root), "--mapping", str(mapping), "--baseline", str(baseline)]
    assert layer_ratchet.main(["update", *common]) == 0
    assert "placement recorded for the first time: 5 modules" in capsys.readouterr().out
    assert json.loads(baseline.read_text(encoding="utf-8"))["placement"]["db"] == "platform/foundation"
    assert layer_ratchet.main(["update", *common]) == 0 and "nothing changed" in capsys.readouterr().out
    # a new upward import (config -> bot) hidden by lifting the importer: the count stays at 2
    (root / "src" / "config.py").write_bytes(b"from . import bot\n")
    mapping.write_bytes(json.dumps(changed(config={"layer": "control"}, db={"layer": "content"})).encode("utf-8"))
    assert layer_ratchet.main(["check", *common]) == 1
    out = capsys.readouterr()
    assert "upward imports: 1 (baseline 2)" in out.out                             # the count alone would pass
    assert "config: the mapping says platform/control, the baseline records platform/foundation" in out.err
    assert layer_ratchet.main(["update", *common]) == 1                            # no reason, no move
    assert "moved: config platform/foundation -> platform/control" in capsys.readouterr().err
    assert json.loads(baseline.read_text(encoding="utf-8"))["placement"]["config"] == "platform/foundation"
    assert layer_ratchet.main(["update", *common, "--allow-move", "config starts the daemon"]) == 0
    out = capsys.readouterr().out
    assert "1 upward imports in 1 modules (was 2)" in out and "db imports facts: 1 -> 0" in out
    assert "moved: config platform/foundation -> platform/control" in out
    assert "moved: db platform/foundation -> platform/content" in out
    assert [m["module"] for m in json.loads(baseline.read_text(encoding="utf-8"))["moves"]] == ["config", "db"]
    assert layer_ratchet.main(["check", *common]) == 0
    capsys.readouterr()
    # a new module: unmapped it fails and `update` refuses; mapped it still fails until `update` records it
    (root / "src" / "extra.py").write_bytes(b"")
    assert layer_ratchet.main(["update", *common]) == 1
    assert "extra: not in the mapping" in capsys.readouterr().err
    placed = json.loads(mapping.read_text(encoding="utf-8"))
    placed["modules"]["extra"] = {"subsystem": "research", "layer": "content"}
    mapping.write_bytes(json.dumps(placed).encode("utf-8"))
    assert layer_ratchet.main(["check", *common]) == 1
    assert "extra: placed in the mapping (research/content), not yet in the baseline" in capsys.readouterr().err
    assert layer_ratchet.main(["update", *common]) == 0
    assert "placed: extra (research/content)" in capsys.readouterr().out
    assert layer_ratchet.main(["check", *common]) == 0


def test_a_layer_baseline_that_rose_or_moved_since_an_earlier_commit_needs_a_reason_recorded_since():
    """S4: `update` asks no reason of an empty baseline, so the comparison with the earlier commit's must."""
    old = recorded(total=2, upward={"db": {"bot": 2}}, growth=[{"from": 1, "to": 2, "reason": "earlier"}])
    assert layer_ratchet.since(None, {"total": 9, "upward": {"db": {"bot": 9}}}) == []        # the gate starts here
    assert layer_ratchet.since(old, old) == []
    assert layer_ratchet.since(old, recorded(total=1, upward={"db": {"bot": 1}}, growth=old["growth"])) == []
    assert layer_ratchet.since(old, {}) == ["the layer baseline is gone or empty; the earlier commit has one"]
    rewritten = recorded(total=3, upward={"db": {"bot": 3}})                       # deleted, then a plain `update`
    assert "rose from 2 to 3 with no reason recorded since" in layer_ratchet.since(old, rewritten)[0]
    kept = recorded(total=3, upward={"db": {"bot": 3}}, growth=old["growth"])      # the old reason is not a new one
    assert len(layer_ratchet.since(old, kept)) == 1
    blank = recorded(total=3, upward={"db": {"bot": 3}}, growth=[*old["growth"], {"from": 2, "to": 3, "reason": " "}])
    assert len(layer_ratchet.since(old, blank)) == 1
    reasoned = recorded(total=3, upward={"db": {"bot": 3}},
                        growth=[*old["growth"], {"from": 2, "to": 3, "reason": "a lane's"}])
    assert layer_ratchet.since(old, reasoned) == []
    moved = recorded(changed(db={"layer": "control"}), total=0, upward={})
    assert layer_ratchet.since(old, moved) == [
        "db moved from platform/foundation to platform/control with no reason recorded since: only "
        '`python scripts/layer_ratchet.py update --allow-move "<reason>"` moves it']
    moved["moves"] = [{"module": "db", "from": "platform/foundation", "to": "platform/control", "reason": "it starts"}]
    assert layer_ratchet.since(old, moved) == []
    dropped = {"total": 2, "upward": {"db": {"bot": 2}}, "growth": old["growth"]}
    assert "no longer records where the modules are placed" in layer_ratchet.since(old, dropped)[0]
    reordered = json.loads(json.dumps(MAPPING))
    reordered["layers"].reverse()
    assert "the layers changed" in layer_ratchet.since(old, recorded(reordered))[0]
    regrouped = recorded(changed(db={"subsystem": "research"}, extra={"subsystem": "research", "layer": "content"}))
    assert layer_ratchet.since(old, regrouped) == []              # a subsystem, a new module: no count depends on them


def test_a_size_baseline_that_rose_since_an_earlier_commit_needs_a_reason_recorded_since():
    old = {"thresholds": {"file": 1500, "function": 150}, "files": {"src/a.py": 2000},
           "functions": {"src/a.py": {"render": 400}},
           "growth": [{"path": "src/a.py", "from": 1900, "to": 2000, "reason": "earlier"}]}
    assert size_ratchet.since(None, old) == [] and size_ratchet.since(old, old) == []
    assert size_ratchet.since(old, {}) == ["the size baseline is gone or empty; the earlier commit has one"]
    lower = {**old, "files": {"src/a.py": 1900}, "functions": {}}
    assert size_ratchet.since(old, lower) == []
    rewritten = {"thresholds": old["thresholds"], "files": {"src/a.py": 2010, "src/new.py": 1600},
                 "functions": {"src/a.py": {"render": 400, "added": 200}}}          # deleted, then `update`
    problems = size_ratchet.since(old, rewritten)
    assert [p.split(":")[0] for p in problems] == ["src/a.py", "src/a.py", "src/new.py"]
    assert "src/a.py: the baseline rose from 2000 to 2010 with no reason recorded since" in problems[0]
    assert "src/a.py::added: the baseline rose from nothing to 200" in problems[1]
    assert len(size_ratchet.since(old, {**rewritten, "growth": old["growth"]})) == 3   # the old reason is not a new one
    reasoned = size_ratchet.updated(rewritten, old, reason="a lane's")
    assert size_ratchet.since(old, reasoned) == []
    raised = {**old, "thresholds": {"file": 3000, "function": 150}, "files": {}}
    assert size_ratchet.since(old, raised) == ["the file threshold rose from 1500 to 3000: fewer units are held"]


def test_the_command_line_compares_both_baselines_with_an_earlier_commit(tmp_path, capsys):
    repo = tree(tmp_path / "repo", {"main.py": "", "src/config.py": "", "src/db.py": "",
                                    "src/facts.py": "def f():\n    from . import bot\n",
                                    "src/bot.py": long_function("render", 160),
                                    ".github/layers.json": json.dumps(MAPPING)})
    git(repo, "init", "-q", "-b", "landing")
    before = commit(repo, "before the gates")
    layers = ["--root", str(repo), "--mapping", str(repo / ".github" / "layers.json"),
              "--baseline", str(repo / ".github" / "layer_baseline.json")]
    sizes = ["--root", str(repo), "--baseline", str(repo / ".github" / "size_baseline.json")]
    assert layer_ratchet.main(["update", *layers]) == 0 and size_ratchet.main(["update", *sizes]) == 0
    base = commit(repo, "the baselines")
    for rev in (before, base):                                    # no baseline there yet; and nothing changed since
        assert layer_ratchet.main(["since", "--base", rev, *layers]) == 0
        assert size_ratchet.main(["since", "--base", rev, *sizes]) == 0
    assert layer_ratchet.main(["since", "--base", "no-such-rev", *layers]) == 1
    assert size_ratchet.main(["since", "--base", "no-such-rev", *sizes]) == 1
    assert capsys.readouterr().err.count("is no commit here") == 2
    # one more upward import and a longer function; each baseline deleted and written again, which asks no reason
    (repo / "src" / "db.py").write_bytes(b"def g():\n    from .facts import f\n")
    (repo / "src" / "bot.py").write_bytes(long_function("render", 170).encode("utf-8"))
    commit(repo, "growth")                                        # the size gate measures tracked files
    (repo / ".github" / "layer_baseline.json").unlink()
    (repo / ".github" / "size_baseline.json").unlink()
    assert layer_ratchet.main(["update", *layers]) == 0 and size_ratchet.main(["update", *sizes]) == 0
    assert layer_ratchet.main(["check", *layers]) == 0 and size_ratchet.main(["check", *sizes]) == 0
    capsys.readouterr()
    assert layer_ratchet.main(["since", "--base", base, *layers]) == 1
    assert "rose from 1 to 2 with no reason recorded since" in capsys.readouterr().err
    assert size_ratchet.main(["since", "--base", base, *sizes]) == 1
    assert "src/bot.py::render: the baseline rose from 160 to 170" in capsys.readouterr().err
    git(repo, "checkout", "-q", base, "--", ".github")            # the honest way: the old baseline, and a reason
    assert layer_ratchet.main(["update", *layers, "--allow-growth", "db reads a fact"]) == 0
    assert size_ratchet.main(["update", *sizes, "--allow-growth", "render draws one more thing"]) == 0
    out = capsys.readouterr().out
    assert "db imports facts: 0 -> 1" in out and "src/bot.py::render: 160 -> 170" in out   # and says what changed
    assert layer_ratchet.main(["since", "--base", base, *layers]) == 0
    assert size_ratchet.main(["since", "--base", base, *sizes]) == 0


def test_ci_compares_both_baselines_with_the_merge_base():
    workflow = (layer_ratchet.ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    lint = workflow[workflow.index("\n  lint:\n"):workflow.index("\n  windows:\n")]
    assert "python scripts/layer_ratchet.py check\n" in lint and "python scripts/size_ratchet.py check\n" in lint
    assert 'python scripts/size_ratchet.py since --base "$base"' in lint
    assert 'python scripts/layer_ratchet.py since --base "$base"' in lint
    assert 'base=$(python scripts/lint_ratchet.py base --landing "origin/$LANDING_BRANCH"' in lint


def test_a_renamed_or_split_oversize_function_is_new_and_the_gate_says_what_to_do():
    """S3: a unit is known by file and qualified name only."""
    baseline = {"files": {}, "functions": {"src/a.py": {"render": 400}}}
    split = {"files": {}, "functions": {"src/a.py": {"render_top": 210, "render_bottom": 190}}}
    problems = size_ratchet.check(split, baseline)
    assert problems[0] == "src/a.py::render_bottom: 190 lines, a new function over 150"
    assert "renamed or moved unit" in problems[2] and '--allow-growth "<reason>"' in problems[2]
    assert "may not grow" in problems[-1]
    grew = size_ratchet.check({"files": {}, "functions": {"src/a.py": {"render": 401}}}, baseline)
    assert len(grew) == 2 and "renamed" not in " ".join(grew)     # plain growth: the hint would mislead
    under = {"files": {}, "functions": {"src/a.py": {"render": 260}}}               # the part split off is under 150
    assert size_ratchet.check(under, baseline) == []
    doc = (size_ratchet.ROOT / "docs" / "architecture-layers.md").read_text(encoding="utf-8")
    assert "renamed" in doc and "split" in doc.split("## The size gate")[1]


def test_only_the_repositorys_own_modules_are_asked_for_when_git_can_say(tmp_path):
    """S5: the suite also runs where the code is installed, and a stray file there is not a module to place."""
    root = tree(tmp_path / "repo", {"main.py": "", "src/config.py": "", "src/pack/deep.py": "", "src/stray.py": "",
                                    "other.py": ""})
    assert set(layer_ratchet.modules(root, tracked_only=True)) == {"main", "config", "pack.deep", "stray"}  # no git
    git(root, "init", "-q")
    git(root, "add", "src/config.py", "src/pack/deep.py", "main.py")
    assert layer_ratchet.tracked(root) == {"main.py", "src/config.py", "src/pack/deep.py"}
    assert set(layer_ratchet.modules(root, tracked_only=True)) == {"main", "config", "pack.deep"}
    assert set(layer_ratchet.modules(root)) == {"main", "config", "pack.deep", "stray"}      # the gate itself: all


def test_a_module_loaded_by_a_name_written_out_is_counted_like_an_import():
    """S6: importlib.import_module("src.x") and __import__("src.x") are dependencies too."""
    names = {"config", "db", "facts", "bot", "main", "pack", "pack.deep"}
    source = (
        "import importlib\nfrom importlib import import_module\n"
        "settings = importlib.import_module('src.config')\n"
        "try:\n    pass\nexcept __import__('src.facts', fromlist=['x']).FactError:\n    pass\n"
        "def late(name):\n"
        "    import_module('.bot', __package__)\n"
        "    import_module('..db', __package__)\n"                                  # above the package: not ours
        "    importlib.import_module('src.pack.deep.inner')\n"
        "    importlib.import_module('main')\n"
        "    importlib.import_module(name)\n    importlib.import_module('src.' + name)\n"   # built at run time
        "    __import__('re').compile('x')\n    __import__('.bot')\n    other.load('src.db')\n")
    found = layer_ratchet.imports(source, names, package=())
    assert [(t, lazy) for t, _line, lazy in found] == [
        ("config", False), ("facts", False), ("bot", True), ("pack.deep", True), ("main", True)]
    assert [line for _t, line, _lazy in found] == [3, 6, 9, 11, 12]
    assert layer_ratchet.imports(ast.parse(source), names, package=()) == found     # a tree without its text
    assert layer_ratchet.imports(source, names, package=(), dynamic=False) == []
    assert layer_ratchet.imports("from . import facts\nx = import_module('.bot', __package__)\n", names) == []
    mixed = layer_ratchet.imports("x = __import__('src.db')\nfrom src import bot\n", names)
    assert mixed == [("db", 1, False), ("bot", 2, False)]         # in the file's order
    doc = layer_ratchet.__doc__ or ""
    assert "a name built at run time" in doc


def test_one_test_file_is_parsed_and_read_once_however_many_questions_are_asked(monkeypatch):
    """S6: the selection took over half a minute, three walks of every node of 880 files; imports are statements."""
    names = set(MAPPING["modules"])
    sources = {"tests/test_bot.py": "def test_x():\n    from src.bot import send\n    y = [i for i in range(3)]\n",
               "tests/test_rig.py": "from tests.test_bot import rig\nfrom scripts import ci_shards\n"
                                    "if True:\n    try:\n        from src import db\n    except ImportError:\n"
                                    "        from src import facts\n    finally:\n        import main\n"
                                    "with open('x') as f:\n    for _ in f:\n        while True:\n"
                                    "            from src import config\n",
               "tests/test_typed.py": "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n"
                                      "    from tests.test_bot import rig\n    from src import db\n"
                                      "    from scripts import ci_shards\n"}
    parsed, walked = [], []
    real_parse, real_walk = ast.parse, ast.walk
    with monkeypatch.context() as patched:                        # undone before anything is asserted or reported
        patched.setattr(ast, "parse", lambda source, *a, **k: parsed.append(1) or real_parse(source, *a, **k))
        patched.setattr(ast, "walk", lambda node: walked.append(type(node).__name__) or real_walk(node))
        found = tests_for.file_modules(sources, names)
    assert len(parsed) == len(sources)
    assert "Module" not in walked, "every node of a test file was walked"   # an `if` line's own test may be
    assert found["tests/test_bot.py"] == ({"bot"}, False)
    assert found["tests/test_rig.py"] == ({"bot", "db", "facts", "main", "config"}, True)
    assert found["tests/test_typed.py"] == ({"bot"}, True)        # typing-only: no module of ours, its helper still


def test_the_fast_tier_says_how_many_files_it_could_not_judge(tmp_path, capsys):
    """S2: the timings have rows for part of the suite; the fast tier is a share of those, and says so."""
    root = tree(tmp_path, {
        "main.py": "", "src/config.py": "", "src/db.py": "", "src/facts.py": "", "src/bot.py": "",
        "tests/test_facts.py": "from src import facts\n", "tests/test_slow_facts.py": "from src.facts import f\n",
        "tests/test_new_facts.py": "from src.facts import f\n", "tests/test_bot.py": "from src import bot\n"})
    mapping, timings = tmp_path / "layers.json", tmp_path / "timings.json"
    mapping.write_bytes(json.dumps(MAPPING).encode("utf-8"))
    timings.write_bytes(json.dumps({"files": {"tests/test_facts.py": {"seconds": 0.2},
                                              "tests/test_slow_facts.py": {"seconds": 40.0}}}).encode("utf-8"))
    common = ["--root", str(root), "--mapping", str(mapping), "--timings", str(timings)]
    assert tests_for.main(["fast", *common]) == 0
    assert "2 files have no measured time and are left out of the fast tier: 1 fast of the 2 measured, 4 files in " \
           "all" in capsys.readouterr().err
    assert tests_for.main(["summary", *common]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].split() == ["subsystem", "files", "primary", "fast", "no", "time", "CI", "seconds"]
    table = {line.split()[0]: line.split()[1:] for line in out[1:-1]}
    assert table["research"] == ["3", "3", "1", "1", "40"] and table["operator"] == ["1", "1", "0", "1", "0"]
    assert table["ALL"] == ["4", "4", "1", "2", "40"]
    doc = (tests_for.ROOT / "docs" / "architecture-layers.md").read_text(encoding="utf-8")
    assert re.search(r"\d+ of the \d+ measured", doc.split("## Running one subsystem's tests")[1]), \
        "the document gives the fast tier as a share of the measured files, not of the suite"
    assert "no time" in doc


def test_the_document_counts_the_imports_of_main_as_the_baseline_does():
    """S6: it said four imports; there are five, in four modules, four of them upward. Checked while the page
    describes this baseline (its snapshot is dated, and a later tree need not rewrite it)."""
    doc = (layer_ratchet.ROOT / "docs" / "architecture-layers.md").read_text(encoding="utf-8")
    baseline = layer_ratchet.load(layer_ratchet.BASELINE)
    stated = re.search(r"^(\d+) upward imports, as", doc, re.MULTILINE)
    assert stated, "the page says where the tree stands"
    if int(stated.group(1)) != baseline["total"]:
        pytest.skip("the page's snapshot is of an earlier baseline")
    every = {name: sum(1 for t, _line, _lazy in layer_ratchet.imports(text, {"main"}) if t == "main")
             for name, path in layer_ratchet.modules(tracked_only=True).items() if name != "main"
             for text in [path.read_text(encoding="utf-8")] if "main" in text}
    every = {name: n for name, n in every.items() if n}
    upward = sum(targets["main"] for targets in baseline["upward"].values() if "main" in targets)
    words = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine"}
    said = (f"the {words[sum(every.values())]} imports of `main` from `src/`, in {words[len(every)]} modules, all "
            f"fetch one helper; {words[upward]} of them point upward")
    assert said in doc.lower().replace("\n", " "), said


@pytest.mark.parametrize("condition, expected", [
    ("TYPE_CHECKING", ["db"]),
    ("not TYPE_CHECKING", ["bot"]),
    ("typing.TYPE_CHECKING or enabled", ["bot", "db"]),
    ("enabled and TYPE_CHECKING", ["db"]),
    ("not (enabled and TYPE_CHECKING)", ["bot"]),
    ("enabled or not typing.TYPE_CHECKING", ["bot"]),
])
@pytest.mark.parametrize("statement", ["from src import bot", "import_module('src.bot')", "__import__('src.bot')"])
def test_only_the_unreachable_side_of_a_typing_guard_is_excluded(condition, expected, statement):
    text = f"if {condition}:\n    {statement}\nelse:\n    from src import db\n"
    assert [name for name, _, _ in layer_ratchet.imports(text, {"bot", "db"})] == expected


@pytest.mark.parametrize("empty", [None, False, [], {}, 0])
def test_growth_and_moves_must_have_an_actual_text_reason(empty):
    growth = [{"path": "src/a.py", "from": 1600, "to": 1601, "reason": empty}]
    size = {"files": {"src/a.py": 1600}, "functions": {}}
    assert size_ratchet.since(size, {**size, "files": {"src/a.py": 1601}, "growth": growth})
    old = recorded(total=1600, upward={"db": {"bot": 1600}})
    new = recorded(total=1601, upward={"db": {"bot": 1601}}, growth=growth)
    assert layer_ratchet.since(old, new)
    moved = recorded(changed(db={"layer": "content"}))
    moved["moves"] = [{"module": "db", "to": moved["placement"]["db"], "reason": empty}]
    assert layer_ratchet.since(old, moved)
