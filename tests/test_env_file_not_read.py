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


@pytest.mark.parametrize("value", [".env", "./.env", ".\\.env", "C:.env", "sub/../.env"])
def test_a_relative_value_does_nothing_even_in_the_folder_that_holds_the_file(value, tmp_path, monkeypatch):
    """Round 7 (F4): only an absolute path can name the file. With the application root as the working folder a
    relative ".env" resolved to the very file, and the test above passed only because its working folder was
    elsewhere."""
    env = tmp_path / ".env"
    env.write_text("MUSIC_FETCH_PER_MOOD=7\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(SWITCH, value)
    assert not os.path.isabs(value)
    assert os.path.samefile(os.path.realpath(".env"), env)   # relative, it would have been this file
    assert not config.env_file_ignored(env) and not config.env_file_ignored(Path(".env"))
    assert config.read_env_file(env) == {"MUSIC_FETCH_PER_MOOD": "7"}
    monkeypatch.setenv(SWITCH, str(env))   # the absolute path still names it, however the file itself is given
    assert config.env_file_ignored(env) and config.env_file_ignored(Path(".env"))


def test_a_child_started_in_its_root_with_a_relative_value_reads_its_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text("MUSIC_FETCH_PER_MOOD=7\n", encoding="utf-8")
    assert _child(tmp_path, ".env")["value"] == 7   # _child's working folder is the root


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


# Round 7 (F3): a process that skipped its own .env says so, and the application's entry points refuse by name.

def _flag(root: Path, switch: str | None) -> bool:
    env = {k: v for k, v in os.environ.items() if k != SWITCH}
    env.update(RELIC_APP_ROOT=str(root), PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
    if switch is not None:
        env[SWITCH] = switch
    out = subprocess.run([sys.executable, "-c", "from src import config; print(config.ENV_FILE_IGNORED)"],
                         capture_output=True, text=True, env=env, cwd=str(root), timeout=300, check=False)
    assert out.returncode == 0, out.stderr[-800:]
    return {"True": True, "False": False}[out.stdout.strip().splitlines()[-1]]


def test_a_process_that_skipped_its_own_env_file_keeps_the_fact(tmp_path):
    (tmp_path / ".env").write_text("MUSIC_FETCH_PER_MOOD=7\n", encoding="utf-8")
    assert _flag(tmp_path, str(tmp_path / ".env")) is True
    assert _flag(tmp_path, None) is False
    assert _flag(tmp_path, "1") is False and _flag(tmp_path, ".env") is False
    assert _flag(tmp_path, os.environ[SWITCH]) is False   # the session's value names the checkout's, not this one
    (tmp_path / ".env").unlink()
    assert _flag(tmp_path, str(tmp_path / ".env")) is True   # named and absent: still told not to read it


def test_the_session_itself_skipped_its_file_and_each_test_runs_with_the_fact_put_down():
    assert config.env_file_ignored(config.BASE_DIR / ".env")   # what src.config found at import (conftest checks it)
    assert config.ENV_FILE_IGNORED is False                    # conftest's entry_points_start_in_a_test
    assert SWITCH in config.ENV_FILE_IGNORED_REFUSAL and "nothing was started" in config.ENV_FILE_IGNORED_REFUSAL


@pytest.mark.parametrize("command", [["bot"], ["daemon"], ["daemon", "--time", "07:00", "--dry-run"]])
def test_bot_and_daemon_refuse_by_name_before_anything_else(command, monkeypatch, capsys, caplog):
    import main
    from src import bot_identity

    def never(*a, **k):
        raise AssertionError("reached past the refusal")
    monkeypatch.setattr(config, "ENV_FILE_IGNORED", True)
    monkeypatch.setattr(bot_identity, "identity_problem", never)   # not reported as an identity mismatch
    monkeypatch.setattr(main, "PipelineDatabase", never)
    monkeypatch.setattr(main, "PipelineCoordinator", never)
    with caplog.at_level("ERROR"):
        assert main.main(command) == 2
    err = capsys.readouterr().err
    assert SWITCH in err and "nothing was started" in err and "mismatch" not in err.lower()
    assert SWITCH in caplog.text


def _manifest(tmp_path: Path, root: Path, bot_id: str) -> Path:
    runtime = tmp_path / "runtime"
    path = tmp_path / "launch.json"
    path.write_text(json.dumps({
        "app_root": str(root), "maintenance_root": str(tmp_path / "maintenance"), "runtime_root": str(runtime),
        "backup_key_file": str(tmp_path / "custody" / "key"),
        "source_token_cache": str(tmp_path / "custody" / "source.enc"),
        "token_cache": str(runtime / "secrets" / "tokens.enc"), "legacy_archive": str(tmp_path / "archive"),
        "client_id": "11111111-1111-4111-8111-111111111111", "expected_bot_id": bot_id}), encoding="utf-8")
    return path


def test_the_service_entry_point_refuses_by_name_in_process(tmp_path, monkeypatch):
    from src.service_runtime import RelicIgnoreEnvFileSet, ServiceSettings
    token = config.TELEGRAM_BOT_TOKEN.split(":", 1)[0]
    settings = ServiceSettings.load(_manifest(tmp_path, config.BASE_DIR, token or "1"))
    monkeypatch.setenv("RELIC_APP_ROOT", str(config.BASE_DIR))   # configure() sets both: put back after the test
    monkeypatch.setenv("RELIC_ENVIRONMENT", os.environ.get("RELIC_ENVIRONMENT", ""))
    backup_dir = config.BACKUP_ONEDRIVE_DIR
    monkeypatch.setattr(config, "ENV_FILE_IGNORED", True)
    with pytest.raises(RelicIgnoreEnvFileSet, match=f"{SWITCH} names this application's .env"):
        settings.configure()
    assert config.BACKUP_ONEDRIVE_DIR == backup_dir   # refused before anything was configured


def test_the_service_launcher_reports_the_switch_and_not_an_identity_mismatch(tmp_path):
    """The launcher prints a failure's type only. A root whose .env holds the expected bot's (made-up) token: with
    the switch naming that file the type is the switch's own; without it, and with another bot expected, it is the
    identity mismatch's plain ValueError. backup-check: configure() runs first, and neither case gets past it."""
    root = tmp_path / "root"
    root.mkdir()
    (root / ".env").write_text("TELEGRAM_BOT_TOKEN=4242:made-up-for-this-test\n", encoding="utf-8")

    def launch(bot_id: str, switch: str | None) -> tuple[int, dict]:
        env = {k: v for k, v in os.environ.items()
               if k not in (SWITCH, "RELIC_APP_ROOT", "RELIC_ENVIRONMENT", "TELEGRAM_BOT_TOKEN")}
        env.update(PYTHONDONTWRITEBYTECODE="1")
        if switch is not None:
            env[SWITCH] = switch
        out = subprocess.run([sys.executable, str(ROOT / "scripts" / "service_runtime.py"), "backup-check",
                              "--settings", str(_manifest(tmp_path, root, bot_id))], capture_output=True, text=True,
                             env=env, cwd=str(tmp_path), timeout=300, check=False)
        return out.returncode, json.loads(out.stderr.strip().splitlines()[-1])
    code, said = launch("4242", str(root / ".env"))
    assert code == 2 and said["state"] == "failed" and said["error_type"] == "RelicIgnoreEnvFileSet"
    code, said = launch("999", None)
    assert code == 2 and said["error_type"] == "ValueError"   # the mismatch, as before
    code, said = launch("999", ".env")                        # a relative value: inert, the file is read
    assert code == 2 and said["error_type"] == "ValueError"


def test_every_refusal_stands_before_its_identity_check():
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert source.index("if config.ENV_FILE_IGNORED:") < source.index("identity_problem(config.TELEGRAM_BOT_TOKEN")
    runtime = (ROOT / "src" / "service_runtime.py").read_text(encoding="utf-8")
    assert runtime.index("if config.ENV_FILE_IGNORED:") < runtime.index('"Production bot identity mismatch"')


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
    windows = workflow.split("- name: Test suite, this Windows shard's units", 1)[1]
    windows = windows.split("\n      - name:", 1)[0]
    assert windows.index("& $env:RR_PYTHON tests/made_up_env.py .") < windows.index("-m pytest -p no:cacheprovider -q")
    assert windows.index("-m pytest -p no:cacheprovider -q") < windows.index("tests/made_up_env.py . --remove")


IMPORTS_THE_CONFTEST_IN_ITS_BODY = """\
import sys


def test_the_first_import_by_the_package_name_is_made_inside_a_test():
    from src import config
    assert "conftest" in sys.modules and "tests.conftest" not in sys.modules   # as pytest loads tests/conftest.py
    assert config.ENV_FILE_IGNORED is False                                    # entry_points_start_in_a_test
    from tests.conftest import ENV_FILE                                        # executes the file a second time
    assert "tests.conftest" in sys.modules and config.env_file_ignored(ENV_FILE)
    assert config.ENV_FILE_IGNORED is False and not config.ENV_FILE_KEYS
"""


def test_a_test_that_imports_the_conftest_by_its_package_name_is_not_stopped(tmp_path):
    """Round 8. pytest loads tests/conftest.py as `conftest`; a test that writes `from tests.conftest import ...`
    in its body executes the file again under that name, inside a test, where the fixture has put
    config.ENV_FILE_IGNORED down. Round 7's stop stood at the file's top level and read that flag, so it stopped
    every such test (44 in CI) wherever no file of the same process had made the import at collection. The stop is
    now made once a process, from pytest_configure. A new process, so that this file's own top-level import of
    tests.conftest does not hide it. --confcutdir: without it the child looks at every entry of every folder above
    tmp_path, the system's temporary folder among them, and failed whenever another worker removed one meanwhile
    (the conftest is loaded by -p, not found by that walk)."""
    inner = tmp_path / "test_imports_the_conftest_in_its_body.py"
    inner.write_text(IMPORTS_THE_CONFTEST_IN_ITS_BODY, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "tests"), str(ROOT)])
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "conftest",
                             "--rootdir", str(tmp_path), "--confcutdir", str(tmp_path), "-c", os.devnull,
                             str(inner)],
                            check=False, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=600)
    assert result.returncode == 0 and "1 passed" in result.stdout, result.stdout[-4000:] + result.stderr[-2000:]


def test_the_stop_is_made_once_a_process_and_not_where_a_second_import_would_run_it():
    source = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    top_level = [line for line in source.splitlines() if line[:1] not in ("", " ", "#")]
    assert not [line for line in top_level if "ENV_FILE_IGNORED" in line or "ENV_FILE_KEYS" in line or "raise" in line]
    configure = source[source.index("def pytest_configure(config):"):]
    assert "_stop_unless_the_env_file_was_skipped()" in configure.split("\n\n\n", 1)[0]

