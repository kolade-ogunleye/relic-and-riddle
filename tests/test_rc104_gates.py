"""rc104: the size and layer ratchets and the per-subsystem test selection (docs/architecture-layers.md).

Each gate holds a number the tree already has and fails only when it rises. The cases are small made-up trees; the
real tree's numbers are CI's to check (the lint job), apart from the mapping, which must name every module."""
import json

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
    assert layer_ratchet.mapping_problems(mapping, set(layer_ratchet.modules())) == []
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
