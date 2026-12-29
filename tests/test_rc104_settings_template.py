"""rc104: .env.example is the mirror for development's .env and then production's (operator, 29 Dec: "everything
logically arranged there. Then we use it to mirror the .env in the development environment and eventually in the
production environment").

The template was complete (tests/test_settings_inventory.py keeps the code and the template naming the same
settings, both ways) but grown in the order the settings were added: spending caps among the models, posting
switches under the music, the dry-run switch under the voice. It is now one setting a line in sections an operator
can find, each with its own comment and a mark for how development and production relate, and src/env_sync.py
has a check of names alone (missing, unknown, written twice) that never reads a value.

No real .env is opened: every environment here is a made-up file under tmp_path.
"""
from __future__ import annotations

import ast
import logging
import re
from pathlib import Path

import pytest

from src import env_sync
from tests import test_settings_inventory as inventory

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = (ROOT / ".env.example").read_text(encoding="utf-8")
LINES = TEMPLATE.splitlines()
ACTIVE = re.compile(r"^([A-Z][A-Z0-9_]*)=")
OPTIONAL = re.compile(r"^# ([A-Z][A-Z0-9_]*)=")
SECTION = re.compile(r"^# SECTION (\d+): (.+)$")
MARK = re.compile(r"\[(same|own|differs)\]$")
# Explained by a group's heading instead of a comment: tests/test_rc87_settings_template.py (review A6) holds that the
# settings check writes FONT_NAME into .env with no comment, so its one line of explanation is a heading, which is
# never copied.
HEADED = {"FONT_NAME": "# --- The caption typeface [same] ---"}


def _settings() -> list[tuple[int, str, bool]]:
    """(line index, name, active) of every setting line of the template, in its order."""
    return [(i, m.group(1), m.re is ACTIVE) for i, line in enumerate(LINES)
            for m in [ACTIVE.match(line) or OPTIONAL.match(line)] if m]


def _section_of() -> dict[str, int]:
    """NAME -> the number of the section it stands in."""
    out, number = {}, 0
    for i, line in enumerate(LINES):
        if SECTION.match(line):
            number = int(SECTION.match(line).group(1))
        for at, name, _ in _settings():
            if at == i:
                out[name] = number
    return out


# ------------------------------------------------------------------ the template: once, in order, each explained

def test_every_setting_is_written_exactly_once():
    names = [name for _, name, _ in _settings()]
    assert sorted({n for n in names if names.count(n) > 1}) == []
    assert len(names) > 200                                         # the scan sees the template, not nothing


def test_the_template_is_plain_lf_text_within_the_line_length():
    assert b"\r" not in (ROOT / ".env.example").read_bytes()
    assert [i + 1 for i, line in enumerate(LINES) if len(line) > 120] == []
    assert [i + 1 for i, line in enumerate(LINES) if line != line.rstrip()] == []


def test_the_sections_are_numbered_in_order_and_the_providers_stand_in_the_asked_order():
    numbers = [int(m.group(1)) for line in LINES for m in [SECTION.match(line)] if m]
    assert numbers == list(range(1, len(numbers) + 1)) and len(numbers) == 13
    order = [name for _, name, _ in _settings()]
    keys = ["ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_FREE_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY"]
    assert keys == sorted(keys, key=order.index)


def test_a_setting_stands_in_the_section_of_its_subject():
    section = _section_of()
    assert section["RELIC_ENVIRONMENT"] == 1
    assert {section[n] for n in section if n.startswith("TELEGRAM_")} == {2}
    assert {section[n] for n in section if n.endswith(("_MODEL", "_MODELS")) and not n.startswith(
        ("IMAGE_GEN", "ELEVENLABS"))} == {3}
    caps = {n for n in section if n.endswith(("_BUDGET_USD", "_MONTHLY_USD")) or n.startswith(("AUTOPILOT_",
                                                                                               "DAY_WORKER_"))}
    assert len(caps) >= 11 and {section[n] for n in caps} == {4}
    assert {section[n] for n in section if n.startswith(("IMAGE_GEN_", "FOOTAGE_", "PICTURE_"))} == {5}
    assert {section[n] for n in section if n.startswith(("ELEVENLABS_", "AZURE_", "NARRATOR_", "SFX_"))} == {6}
    assert {section[n] for n in section if n.startswith(("META_", "UPLOAD_POST_", "FB_", "YOUTUBE_", "TIKTOK_",
                                                         "CREDITS_"))} == {7}
    assert {section[n] for n in section if n.startswith(("CAROUSEL_DAYS", "CAROUSEL_GAP", "CAROUSEL_MAX",
                                                         "REEL_POST", "RUN_DEADLINE"))} == {8}
    assert {section[n] for n in section if n.startswith(("BACKUP_", "ONEDRIVE_"))} == {11}


def test_every_setting_has_a_comment_of_its_own_that_ends_with_how_the_environments_relate():
    """The comment right above a setting is what the settings check writes into .env with it (env_sync
    template_entries), so each needs its own: a comment shared with the setting above would be mirrored without
    one. The five forum-topic ids are one group under one comment; HEADED says why one setting has a heading."""
    entries = env_sync.template_entries(ROOT / ".env.example")
    unmarked = []
    for at, name, active in _settings():
        above = LINES[at - 1]
        if name.startswith("TELEGRAM_TOPIC_") and OPTIONAL.match(above):
            continue
        if name in HEADED:
            assert above == HEADED[name] and entries[name][1] == []
            continue
        if active:
            assert entries[name][1], name
        if not (above.startswith("#") and not OPTIONAL.match(above) and MARK.search(above)):
            unmarked.append(name)
    assert unmarked == []


def test_a_credential_line_holds_a_placeholder_or_nothing():
    from src import config
    from src.ops import SecretMasker
    held = {k: v for k, v in env_sync.names_and_values(ROOT / ".env.example").items()
            if k in SecretMasker.SECRET_NAMES and config.is_configured(v)}
    assert held == {}


def test_the_template_checked_against_itself_has_nothing_to_say():
    found = env_sync.check_names(ROOT / ".env.example", ROOT / ".env.example")
    assert found == {"missing": [], "unknown": [], "duplicated": [], "unread": 0, "bom": False}


# ------------------------------------------------------------------ the code's reads, by syntax tree

READERS = {"getenv", "_env", "_positive_minutes"}


def _is_environ(node: ast.AST) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "environ") or (
        isinstance(node, ast.Name) and node.id == "environ")


def tree_reads(source: str) -> set[str]:
    """The names a source reads from the environment, from its syntax tree: os.getenv(X), os.environ.get(X),
    os.environ[X] (not an assignment), a reader helper called with X; X a literal or a module constant holding
    one. A second scan beside the inventory's regular expressions, which read text."""
    tree = ast.parse(source)
    constants = {t.id: node.value.value for node in tree.body if isinstance(node, ast.Assign)
                 and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
                 for t in node.targets if isinstance(t, ast.Name)}

    def named(arg: ast.AST) -> str | None:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
        return constants.get(arg.id) if isinstance(arg, ast.Name) else None

    found = set()
    for node in ast.walk(tree):
        arg = None
        if isinstance(node, ast.Call) and node.args:
            f = node.func
            called = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
            if called in READERS or (called == "get" and isinstance(f, ast.Attribute) and _is_environ(f.value)):
                arg = node.args[0]
        elif isinstance(node, ast.Subscript) and _is_environ(node.value) and isinstance(node.ctx, ast.Load):
            arg = node.slice
        name = named(arg) if arg is not None else None
        if name and re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
            found.add(name)
    return found


def test_the_tree_scan_sees_each_way_of_reading_and_not_an_assignment():
    source = ('import os\nfrom os import environ, getenv\nHELD = "D"\n'
              'a = os.getenv("A")\nb = os.environ.get("B", "")\nc = os.environ["C"]\nd = os.environ.get(HELD)\n'
              'e = getenv("E")\nf = environ.get("F")\nos.environ["SET"] = "1"\ng = {}.get("NOT_ENV")\n')
    assert tree_reads(source) == {"A", "B", "C", "D", "E", "F"}


def test_every_read_the_syntax_tree_finds_is_one_the_inventory_checks_and_the_template_names():
    """A read written in a way the inventory's regular expressions do not see (an imported getenv, a line break
    inside the call) would be checked by none of its tests: the two scans must agree on the application's code."""
    by_tree = set()
    for path in inventory._sources():
        by_tree |= tree_reads(path.read_text(encoding="utf-8"))
    by_text = set(inventory._reads())
    assert sorted(by_tree - by_text) == []
    assert len(by_tree) > 200
    unnamed = sorted(k for k in by_tree if not re.search(rf"\b{k}\b", TEMPLATE))
    assert unnamed == [], f"Read by the code, named nowhere in .env.example: {unnamed}"
    lines = {name for _, name, _ in _settings()}
    assert sorted(lines - by_tree) == [], "A line of .env.example for a setting the code never reads"


# ------------------------------------------------------------------ the check of names, on made-up files

SECRET_VALUE = "sk-made-up-0123456789-never-shown"
EXAMPLE = """# == SECTION ==
# about A [same]
A_KEY=your_a_key_here
# about B [same]
B_FLAG=false
# an optional path [own]
# C_DIR=
# about D [own]
D_CAP=0
"""


def _files(tmp_path: Path, env: bytes | None) -> tuple[Path, Path]:
    env_path, example = tmp_path / ".env", tmp_path / ".env.example"
    example.write_bytes(EXAMPLE.encode("utf-8"))
    if env is not None:
        env_path.write_bytes(env)
    return env_path, example


def test_missing_unknown_and_written_twice_are_told_by_name(tmp_path):
    env, example = _files(tmp_path, f"A_KEY={SECRET_VALUE}\nOLD_TOKEN={SECRET_VALUE}\nB_FLAG=true\n"
                                    f"B_FLAG=false\nexport C_DIR=/somewhere\n# D_CAP=5\n".encode())
    assert env_sync.check_names(env, example) == {"missing": ["D_CAP"],          # a commented line is not a setting
                                                  "unknown": ["OLD_TOKEN"],       # C_DIR is optional, so known
                                                  "duplicated": ["B_FLAG"], "unread": 0, "bom": False}


def test_an_env_that_mirrors_the_template_has_nothing_to_say_whatever_its_values_and_line_endings(tmp_path):
    env, example = _files(tmp_path, f"D_CAP=40\r\nA_KEY={SECRET_VALUE}\r\nB_FLAG=true\r\n".encode())
    found = env_sync.check_names(env, example)
    assert found == {"missing": [], "unknown": [], "duplicated": [], "unread": 0, "bom": False}
    assert env_sync.names_report(found) == ("Settings: .env has every setting of the template, each once, and "
                                            "nothing else.")


def test_an_env_that_is_not_there_counts_as_empty(tmp_path):
    env, example = _files(tmp_path, None)
    assert env_sync.check_names(env, example) == {"missing": ["A_KEY", "B_FLAG", "D_CAP"], "unknown": [],
                                                  "duplicated": [], "unread": 0, "bom": False}
    assert not env.exists()


def test_the_command_shows_names_only_changes_nothing_and_says_by_its_exit_code(tmp_path, capsys, caplog):
    text = f"A_KEY={SECRET_VALUE}\nOLD_TOKEN={SECRET_VALUE}\nB_FLAG=true\nB_FLAG=false\n".encode()
    env, example = _files(tmp_path, text)
    with caplog.at_level(logging.DEBUG):
        code = env_sync.main(["--names", "--env", str(env), "--example", str(example)])
    out = capsys.readouterr()
    assert code == 1
    assert out.out == ("In the template, not in .env (1):\n  D_CAP\n"
                       "In .env, not in the template (removed, misspelt, or not a setting of .env) (1):\n"
                       "  OLD_TOKEN\n"
                       "Written more than once in .env (the first line counts) (1):\n  B_FLAG\n")
    shown = out.out + out.err + caplog.text
    assert SECRET_VALUE not in shown and "true" not in shown and "your_a_key_here" not in shown
    assert env.read_bytes() == text and sorted(p.name for p in tmp_path.iterdir()) == [".env", ".env.example"]


def test_the_command_ends_with_zero_when_the_names_match(tmp_path, capsys):
    env, example = _files(tmp_path, b"A_KEY=\nB_FLAG=1\nD_CAP=2\n")
    assert env_sync.main(["--names", "--env", str(env), "--example", str(example)]) == 0
    assert capsys.readouterr().out.startswith("Settings: .env has every setting of the template")


def test_unknown_names_alone_are_listed_and_do_not_fail_the_command(tmp_path, capsys):
    """Review of rc104: an .env keeps the lines of removed settings until someone deletes them (production's
    does), and they change nothing that runs: listed, exit code 0. A missing name is still 1."""
    env, example = _files(tmp_path, f"A_KEY=\nB_FLAG=1\nD_CAP=2\nOLD_TOKEN={SECRET_VALUE}\n".encode())
    assert env_sync.main(["--names", "--env", str(env), "--example", str(example)]) == 0
    assert capsys.readouterr().out == ("In .env, not in the template (removed, misspelt, or not a setting of .env) "
                                       "(1):\n  OLD_TOKEN\n")
    env.write_bytes(b"A_KEY=\nB_FLAG=1\n")
    assert env_sync.main(["--names", "--env", str(env), "--example", str(example)]) == 1


def test_with_no_paths_given_it_checks_the_application_roots_own_files(tmp_path, monkeypatch):
    _files(tmp_path, b"A_KEY=\nB_FLAG=1\nZ_EXTRA=1\n")
    monkeypatch.setattr(env_sync, "ROOT", tmp_path)
    assert env_sync.check_names() == {"missing": ["D_CAP"], "unknown": ["Z_EXTRA"], "duplicated": [],
                                      "unread": 0, "bom": False}


@pytest.mark.parametrize("name", ["RELIC_APP_ROOT", "SMITHSONIAN_API_KEY"])
def test_a_launcher_set_name_or_a_removed_setting_written_in_env_is_unknown_under_the_real_template(tmp_path, name):
    """The template names both only in prose (never write these in .env; removed in rc92): neither is a setting line."""
    env = tmp_path / ".env"
    env.write_text(f"{name}=x\n", encoding="utf-8", newline="\n")
    assert env_sync.check_names(env, ROOT / ".env.example")["unknown"] == [name]
