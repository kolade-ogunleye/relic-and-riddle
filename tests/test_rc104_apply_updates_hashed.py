"""rc104, security: "Apply updates" installs the hashed lock, and only where the installation says it is development.

Audit of rc103 (second reviewer, missed 1): src/maintenance.py ran `pip install -r requirements.txt` (27 direct pins,
no hashes, indirect packages unpinned), and apply_allowed() refused only RELIC_ENVIRONMENT=production while
src/config.py reads an unset one as "development", so a production process started without its launcher would have
offered the button. No command here is run: `_run` is a recorder.
"""
from types import SimpleNamespace

import pytest

from src import config, maintenance
from src.maintenance import Update, UpdatePlan

PLAN = UpdatePlan([Update("pillow", "12.2.0", "12.3.0", "security", ["A"]),
                   Update("onnxruntime", "1.24.4", "1.24.5", "safe")])


@pytest.fixture
def ran(monkeypatch):
    """The commands apply() would run, in order; `fails`: the first words of the ones that fail."""
    commands, fails, writes = [], [], []

    def run(args, timeout=900):
        commands.append([str(a) for a in args])
        code = 1 if any(commands[-1][:len(f)] == f for f in fails) else 0
        return SimpleNamespace(returncode=code, stdout="main" if args[:2] == ["git", "rev-parse"] else "",
                               stderr="it failed")
    monkeypatch.setattr(maintenance, "_run", run)
    monkeypatch.setattr(maintenance, "_write_pins", lambda updates: writes.append([u.name for u in updates]))
    monkeypatch.setattr(maintenance.shutil, "which", lambda name: "uv-here" if name == "uv" else None)
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "development")
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT_SET", True)
    return SimpleNamespace(commands=commands, fails=fails, writes=writes)


def pip_installs(commands):
    return [c for c in commands if c[1:4] == ["-m", "pip", "install"]]


# ------------------------------------------------------------------ where it may run
@pytest.mark.parametrize("environment, said, allowed", [
    ("development", True, True),
    ("development", False, False),        # unset: src/config.py's default, which is no statement
    ("production", True, False),
    ("production", False, False),
    ("staging", True, False),
    ("", True, False),
    ("", False, False),
    ("Development ", True, True),         # read as config reads it
    ("prod", True, False),
    ("development-2", True, False),
])
def test_updates_are_allowed_only_where_the_environment_is_said_to_be_development(monkeypatch, environment, said,
                                                                                    allowed):
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", environment)
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT_SET", said)
    assert maintenance.apply_allowed() is allowed
    assert (maintenance.apply_buttons(PLAN) is not None) is allowed
    assert (maintenance.retry_buttons() is not None) is allowed
    assert ("Approve to apply" in maintenance.report_text(PLAN)) is allowed


def test_a_config_without_the_setting_at_all_is_refused(monkeypatch):
    monkeypatch.delattr(config, "RELIC_ENVIRONMENT_SET")
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "development")
    assert maintenance.apply_allowed() is False
    monkeypatch.delattr(config, "RELIC_ENVIRONMENT")
    assert maintenance.apply_allowed() is False


def test_config_tells_a_set_environment_from_its_default():
    import os
    assert config.RELIC_ENVIRONMENT_SET is bool((os.getenv("RELIC_ENVIRONMENT") or "").strip())
    source = (config.BASE_DIR / "src" / "config.py").read_text(encoding="utf-8")
    assert 'RELIC_ENVIRONMENT_SET = bool((os.getenv("RELIC_ENVIRONMENT") or "").strip())' in source


@pytest.mark.parametrize("environment, said, words", [
    ("production", True, maintenance.PRODUCTION_REFUSAL), ("development", False, maintenance.UNSAID_REFUSAL),
    ("staging", True, maintenance.UNSAID_REFUSAL),
])
def test_apply_raises_before_any_command_where_it_is_not_allowed_and_says_why(ran, monkeypatch, environment, said,
                                                                               words):
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", environment)
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT_SET", said)
    with pytest.raises(RuntimeError) as refused:
        maintenance.apply(PLAN)
    assert str(refused.value) == words == maintenance.refusal()
    assert ran.commands == [] and ran.writes == []
    assert "RELIC_ENVIRONMENT=development" in maintenance.UNSAID_REFUSAL


def test_the_apply_button_pressed_where_it_is_not_allowed_answers_with_the_reason(monkeypatch):
    import main
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT", "development")
    monkeypatch.setattr(config, "RELIC_ENVIRONMENT_SET", False)
    started = []
    outcome = main.apply_updates_reply(False, lambda: started.append(1))
    assert started == [] and outcome.done is False and "does not say that it is one" in outcome


# ------------------------------------------------------------------ what it installs
def test_apply_locks_again_and_installs_the_hashed_lock(ran):
    said = maintenance.apply(PLAN)
    assert said.startswith("✅ Updated pillow 12.2.0->12.3.0, onnxruntime 1.24.4->1.24.5")
    assert ran.writes == [["pillow", "onnxruntime"]]
    order = [" ".join(c[:2]) if c[0] in ("git", "uv-here") else " ".join(c[1:4]) for c in ran.commands]
    assert order == ["git status", "git rev-parse", "git checkout", "uv-here lock", "uv-here export",
                     "-m pip install", "-m pytest -q", "git commit", "git checkout", "git merge", "git branch"]
    export = next(c for c in ran.commands if c[:2] == ["uv-here", "export"])
    assert export[1:] == ["export", "--locked", "--no-default-groups", "--no-emit-project", "--no-header",
                          "--format", "requirements-txt", "-o", str(maintenance.LOCK)]      # as CI makes it
    (install,) = pip_installs(ran.commands)
    assert install[-2:] == ["-r", str(maintenance.LOCK)] and maintenance.LOCK.name == "requirements.lock"
    for flag in ("--require-hashes", "--no-deps", "--only-binary=:all:"):
        assert flag in install
    assert str(maintenance.REQUIREMENTS) not in install


def test_no_command_of_the_module_installs_from_the_unhashed_pins():
    source = (config.BASE_DIR / "src" / "maintenance.py").read_text(encoding="utf-8")
    assert '"-r", str(REQUIREMENTS)' not in source.replace('"pip_audit", "-r", str(REQUIREMENTS)', "")
    assert source.count("HASHED_INSTALL]") == 2 and "--require-hashes" in " ".join(maintenance.HASHED_INSTALL)


def test_the_lock_named_here_is_a_hashed_one():
    entries = [line for line in maintenance.LOCK.read_text(encoding="utf-8").splitlines() if "==" in line[:80]
               and not line.startswith((" ", "#"))]
    text = maintenance.LOCK.read_text(encoding="utf-8")
    assert len(entries) > 50 and text.count("--hash=sha256:") >= len(entries)


@pytest.mark.parametrize("fails, words", [
    (["uv-here", "lock"], "uv lock failed"), (["uv-here", "export"], "uv export failed"),
    (None, "pip install failed"), (["-", "-m", "pytest"], "tests failed"),
])
def test_a_failed_step_puts_all_four_files_back_and_installs_the_old_lock_with_hashes(ran, fails, words):
    import sys
    step = [sys.executable, "-m", "pip", "install"] if fails is None else fails
    ran.fails.append([sys.executable, *step[1:]] if step[0] == "-" else step)
    with pytest.raises(RuntimeError, match=words):
        maintenance.apply(PLAN)
    assert not any(c[:2] == ["git", "commit"] or c[:2] == ["git", "merge"] for c in ran.commands)
    back = next(c for c in ran.commands if c[:3] == ["git", "checkout", "--"])
    assert back[3:] == [str(p) for p in maintenance.PIN_FILES]
    assert ["git", "branch", "-D"] == next(c for c in ran.commands if c[:2] == ["git", "branch"])[:3]
    last = pip_installs(ran.commands)[-1]
    assert ran.commands[-1] == last and "--require-hashes" in last and last[-1] == str(maintenance.LOCK)


def test_without_uv_nothing_is_touched(ran, monkeypatch):
    monkeypatch.setattr(maintenance.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError) as refused:
        maintenance.apply(PLAN)
    assert str(refused.value) == maintenance.NO_UV and ran.commands == [] and ran.writes == []


def test_nothing_to_apply_needs_neither_uv_nor_git(ran, monkeypatch):
    monkeypatch.setattr(maintenance.shutil, "which", lambda name: None)
    assert maintenance.apply(UpdatePlan([Update("numpy", "2.4.6", "3.0.0", "major")])) == "Nothing to apply."
    assert ran.commands == []


# ------------------------------------------------------------------ the pins in both files
PROJECT = '''[project]
name = "stand-in"
dependencies = [
    "pillow==12.2.0",
    "onnxruntime-directml==1.24.4; sys_platform == 'win32'",
    "onnxruntime==1.24.4; sys_platform != 'win32'",
    "numpy==2.4.6",
]

[dependency-groups]
dev = [
    "pillow==12.2.0",   # a tool's own pin of the same name stays
]
'''


def test_the_new_versions_are_written_into_pyprojects_dependencies_and_nowhere_else(tmp_path):
    path = tmp_path / "pyproject.toml"
    path.write_bytes(PROJECT.encode("utf-8"))
    maintenance._write_project_pins(PLAN.updates, path)
    assert path.read_bytes().decode("utf-8") == PROJECT.replace(
        '    "pillow==12.2.0",\n    "onnx', '    "pillow==12.3.0",\n    "onnx').replace(
        "onnxruntime==1.24.4; sys_platform != 'win32'", "onnxruntime==1.24.5; sys_platform != 'win32'")
    assert b"\r" not in path.read_bytes()


def test_without_a_path_both_pin_files_are_written(tmp_path, monkeypatch):
    req, project = tmp_path / "requirements.txt", tmp_path / "pyproject.toml"
    req.write_text("pillow==12.2.0\nnumpy==2.4.6\n", encoding="utf-8")
    project.write_bytes(PROJECT.encode("utf-8"))
    monkeypatch.setattr(maintenance, "REQUIREMENTS", req)
    monkeypatch.setattr(maintenance, "PYPROJECT", project)
    monkeypatch.setattr(maintenance, "_write_project_pins",
                        lambda updates, path=None, was=maintenance._write_project_pins: was(updates, project))
    maintenance._write_pins(PLAN.updates[:1])
    assert maintenance.read_pins(req) == {"pillow": "12.3.0", "numpy": "2.4.6"}
    assert '"pillow==12.3.0",\n    "onnx' in project.read_text(encoding="utf-8")


def test_the_real_pyproject_holds_every_pin_of_requirements_in_the_form_that_is_rewritten(tmp_path):
    """A version written into requirements.txt alone would leave uv locking the old one."""
    copy = tmp_path / "pyproject.toml"
    copy.write_bytes(maintenance.PYPROJECT.read_bytes())
    pins = maintenance.read_pins()
    maintenance._write_project_pins([Update(name, version, "0.0.0.dev104", "safe") for name, version in pins.items()],
                                    copy)
    import tomllib
    after = tomllib.loads(copy.read_text(encoding="utf-8"))
    moved = [d for d in after["project"]["dependencies"] if "==0.0.0.dev104" in d]
    assert len(moved) == len(after["project"]["dependencies"]) >= len(pins)
    assert after["dependency-groups"] == tomllib.loads(maintenance.PYPROJECT.read_text(encoding="utf-8"))[
        "dependency-groups"]
