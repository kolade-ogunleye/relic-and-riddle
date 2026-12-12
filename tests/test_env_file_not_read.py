"""First release, round 6: a test session's settings are the code's defaults, never the checkout's .env.

The suite also runs in the production tree during an install (deployment/windows/Update-ContentReleaseTree.ps1),
beside production's .env, and a failure rolls the install back. A rehearsal beside a copy of that file failed 85
tests that pass without it: src/config.py read the file at import (FONT_SIZE alone moved the caption ladder), the
values went into os.environ, and every child process inherited them. tests/conftest.py now names the checkout's
.env in config.ENV_FILE_SWITCH before src is imported, and the real-state guard refuses to open it.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from src import config
from tests import made_up_env, real_state
from tests.conftest import _REAL_STATE_GUARD, ENV_FILE, ROOT

SWITCH = "RELIC_IGNORE_ENV_FILE"


def test_this_session_named_its_own_env_file_and_took_nothing_from_it():
    assert config.ENV_FILE_SWITCH == SWITCH
    assert os.environ[SWITCH] == str(ENV_FILE) and ENV_FILE == config.BASE_DIR / ".env"
    assert config.env_file_ignored(config.BASE_DIR / ".env")
    assert config.ENV_FILE_KEYS == set()
    assert config.read_env_file(config.BASE_DIR / ".env") == {}
    # A run's worker gets this process's environment, with nothing read again from the file
    assert config.worker_environment() == dict(os.environ)


def test_the_switch_is_set_before_src_is_first_imported():
    head = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert head.index(f'os.environ["{SWITCH}"] = ') < head.index("from src import")
    assert "import src" not in head[:head.index(f'os.environ["{SWITCH}"]')]


@pytest.mark.parametrize("value", ["", " ", "1", "true", "yes", "*", ".env"])
def test_a_value_that_does_not_name_the_file_does_nothing(value, tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("MUSIC_FETCH_PER_MOOD=7\n", encoding="utf-8")
    monkeypatch.setenv(SWITCH, value)
    assert not config.env_file_ignored(env)
    assert config.read_env_file(env) == {"MUSIC_FETCH_PER_MOOD": "7"}


def test_it_names_one_file_and_every_other_env_file_is_still_read(tmp_path, monkeypatch):
    named, other = tmp_path / "a" / ".env", tmp_path / "b" / ".env"
    for path in (named, other):
        path.parent.mkdir()
        path.write_text("MUSIC_FETCH_PER_MOOD=7\n", encoding="utf-8")
    monkeypatch.setenv(SWITCH, str(named))
    assert config.read_env_file(named) == {} and config.env_file_ignored(named)
    assert config.read_env_file(other) == {"MUSIC_FETCH_PER_MOOD": "7"}
    # The same file by another spelling of its path is the same file
    assert config.read_env_file(tmp_path / "b" / ".." / "a" / ".env") == {}
    if sys.platform == "win32":
        assert config.read_env_file(Path(str(named).upper())) == {}
    assert config.worker_environment(named).get("MUSIC_FETCH_PER_MOOD") == os.environ.get("MUSIC_FETCH_PER_MOOD")


def test_a_line_for_the_switch_in_an_env_file_is_never_taken(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"{SWITCH}={env}\nexport {SWITCH}={env}\nMUSIC_FETCH_PER_MOOD=7\n", encoding="utf-8")
    assert config.read_env_file(env) == {"MUSIC_FETCH_PER_MOOD": "7"}


def _child(root: Path, switch: str | None) -> dict:
    """What a fresh interpreter whose application root is `root` takes from that root's .env."""
    env = {k: v for k, v in os.environ.items() if k not in (SWITCH, "MUSIC_FETCH_PER_MOOD")}
    env.update(RELIC_APP_ROOT=str(root), PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
    if switch is not None:
        env[SWITCH] = switch
    code = ("import json, os; from src import config; print(json.dumps({'value': config.MUSIC_FETCH_PER_MOOD, "
            "'keys': sorted(config.ENV_FILE_KEYS), 'switch': os.environ.get(config.ENV_FILE_SWITCH), "
            "'worker': config.worker_environment().get('MUSIC_FETCH_PER_MOOD'), "
            "'worker_switch': config.worker_environment().get(config.ENV_FILE_SWITCH)}))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=str(root),
                         timeout=300, check=False)
    assert out.returncode == 0, out.stderr[-800:]
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_at_import_the_named_file_is_not_read_and_any_other_value_changes_nothing(tmp_path):
    env = tmp_path / ".env"
    env.write_text("MUSIC_FETCH_PER_MOOD=7\n", encoding="utf-8")
    read = {"value": 7, "keys": ["MUSIC_FETCH_PER_MOOD"], "worker": "7", "worker_switch": None}
    assert _child(tmp_path, None) == {**read, "switch": None}                      # unset: as ever
    assert _child(tmp_path, "1") == {**read, "switch": "1", "worker_switch": "1"}   # not a path: inert
    # This session's own value names another file (the checkout's): a child with a root of its own reads its own
    assert _child(tmp_path, os.environ[SWITCH])["value"] == 7
    ignored = _child(tmp_path, str(env))
    assert ignored == {"value": 3, "keys": [], "switch": str(env), "worker": None, "worker_switch": str(env)}


def test_the_file_cannot_switch_itself_off_nor_pass_the_switch_to_a_worker(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"{SWITCH}={env}\nMUSIC_FETCH_PER_MOOD=7\n", encoding="utf-8")
    assert _child(tmp_path, None) == {"value": 7, "keys": ["MUSIC_FETCH_PER_MOOD"], "switch": None, "worker": "7",
                                      "worker_switch": None}


# The real-state guard: the checkout's .env is not opened at all, to read it either.

def _refused(act) -> list[str]:
    _REAL_STATE_GUARD.take()
    with pytest.raises(real_state.RealStateRefused):
        act()
    found = _REAL_STATE_GUARD.take()
    assert len(found) == 1, found
    return found


@pytest.mark.parametrize("name", [".env", ".env.reconcile-20261212t000000z.bak", ".env.before-install"])
def test_reading_the_checkouts_env_file_is_refused_whether_or_not_there_is_one(name):
    found = _refused(lambda: open(ROOT / name, encoding="utf-8"))   # noqa: SIM115
    assert found[0].startswith(f"open {name}") and "test_env_file_not_read.py" in found[0]
    _refused(lambda: (ROOT / name).read_bytes())
    _refused(lambda: os.open(ROOT / name, os.O_RDONLY))


def test_the_template_and_an_env_file_elsewhere_are_still_read(tmp_path):
    assert (ROOT / ".env.example").read_text(encoding="utf-8")
    (tmp_path / ".env").write_text("A=1\n", encoding="utf-8")
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "A=1\n"
    (ROOT / "tests").joinpath("conftest.py").read_bytes()
    assert not _REAL_STATE_GUARD.found


# The made-up .env (tests/made_up_env.py): what CI and a local proof put beside the checkout.

def test_the_made_up_env_sets_every_name_of_the_template_to_another_value():
    names = made_up_env.template(ROOT)
    values = made_up_env.made_up(ROOT)
    assert set(values) == set(names) and len(values) > 200
    assert "FONT_SIZE" in values and "BEAT_IMAGES_ALLOW_SHARE_ALIKE" in values
    template_is_not_the_default = {"RELIC_ENVIRONMENT"}   # the template's line shows production's value
    same = sorted(k for k, v in values.items() if v == names[k] and k not in template_is_not_the_default)
    assert not same, same
    assert all(v.strip() for v in values.values())
    assert made_up_env.made_up(ROOT, importable=True)["FONT_NAME"] == config.FONT_NAME


def test_the_made_up_env_is_one_the_code_starts_with_and_this_switch_keeps_out(tmp_path):
    """Type-valid: src/config.py, which checks settings at import, takes the importable file whole.
    The same child with the switch naming that file takes nothing from it."""
    (tmp_path / ".env.example").write_bytes((ROOT / ".env.example").read_bytes())
    count = made_up_env.write(tmp_path, importable=True)
    code = ("import json; from src import config; "
            "print(json.dumps([len(config.ENV_FILE_KEYS), config.FONT_SIZE]))")

    def child(**extra):
        env = {k: v for k, v in os.environ.items() if k != SWITCH and k not in made_up_env.template(ROOT)}
        env.update(RELIC_APP_ROOT=str(tmp_path), PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", **extra)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                             cwd=str(tmp_path), timeout=300, check=False)
        assert out.returncode == 0, out.stderr[-800:]
        return json.loads(out.stdout.strip().splitlines()[-1])
    assert child() == [count, 64]
    assert child(**{SWITCH: str(tmp_path / ".env")}) == [0, 80]


def test_the_made_up_env_never_replaces_or_removes_a_file_it_did_not_write(tmp_path):
    (tmp_path / ".env.example").write_text("A=1\n", encoding="utf-8")
    (tmp_path / ".env").write_text("A=kept\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        made_up_env.write(tmp_path)
    with pytest.raises(SystemExit):
        made_up_env.remove(tmp_path)
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "A=kept\n"
    (tmp_path / ".env").unlink()
    assert made_up_env.write(tmp_path) == 2 and made_up_env.write(tmp_path, only={"A"}) == 1   # its own: rewritten
    assert (tmp_path / ".env").read_bytes() == (made_up_env.MARK + "\nA=10\n").encode()
    assert made_up_env.remove(tmp_path) and not (tmp_path / ".env").exists() and not made_up_env.remove(tmp_path)


def test_ci_runs_the_suite_beside_the_made_up_env():
    """A CI checkout has no .env, so a passing run there said nothing about a tree that has one."""
    workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    shard = workflow.split("- name: Test suite, this shard's units", 1)[1].split("\n      - name:", 1)[0]
    assert shard.index("python tests/made_up_env.py .") < shard.index("python -m pytest -q -n 4 --dist worksteal")
    windows = workflow.split("- name: Windows paths and the suites that run through them", 1)[1]
    windows = windows.split("\n      - name:", 1)[0]
    assert windows.index("python tests/made_up_env.py .") < windows.index("python -m pytest -q -n 4")
