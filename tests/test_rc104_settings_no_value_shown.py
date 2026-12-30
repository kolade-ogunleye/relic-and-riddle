"""rc104 review: the settings check never shows a value of .env, nor a piece of one, whatever the file looks like.

The first names check took a name from any line that began with a word and "=": a secret wrapped onto a second
line ("QWxhZGRp...==") was printed whole as an "unknown name", and the older report did the same for "Set here but
not in the template"; a setting written twice was told with the value of its first line. Now a name is taken from
an .env in one place (env_sync.setting_lines): the line must be NAME=value and the whole name [A-Z][A-Z0-9_]*.
Every other line is counted, and nothing of it is shown.

Each file below is hostile in one way. Every surface the module and its callers have is collected (the two
commands' output, the message for the bot, the record for Status and both Status texts, each function's result
as repr, every exception's text and traceback, the log), and no four characters in a row of any value may stand
in it. No real .env is opened: every file is made under tmp_path.
"""
from __future__ import annotations

import json
import logging
import random
import traceback
from pathlib import Path

import pytest

from src import config, env_sync

EXAMPLE = """# about A [same]
A_KEY=your_a_key_here
# about B [same]
B_FLAG=false
# an optional path [own]
# C_DIR=
# about D [own]
D_CAP=0
"""
KNOWN = {"A_KEY", "B_FLAG", "C_DIR", "D_CAP"}


def _value(seed: int, length: int = 24, alphabet: str = "qzjxvkwQZJXVKW") -> str:
    """A made-up value of letters no message here is written with four of in a row."""
    made = random.Random(seed)
    return "".join(made.choice(alphabet) for _ in range(length))


V = [_value(i) for i in range(8)]
BASE64 = "QWxhZGRpbjpvcGVuU2VzYW1l"          # a wrapped token's second line, with its padding
BASE32 = ["JBSWY3DPEHPK3PXP", "KVKFKRCPNZQUYMLX"]   # capitals and digits: each reads as a name by its letters alone
LONG = _value(50, 5000)
LONG_CAPITALS = "Q" + _value(51, 5000, "QZJXVKW_")   # capitals and underscores: a name by its letters, far too long
PIECES = ["ZJXVQ_KWQZJ", "XVKWZ_QZJXK"]       # behind a form feed and a line separator inside one value


class Case:
    def __init__(self, env: bytes, values: list[str], found: dict | None, lines: int = 0):
        self.env, self.values, self.found, self.lines = env, values, found, lines


def _found(missing=(), unknown=(), duplicated=(), unread=0, bom=False) -> dict:
    return {"missing": list(missing), "unknown": list(unknown), "duplicated": list(duplicated), "unread": unread,
            "bom": bom}


CASES = {
    # the review's own file: a quoted token wrapped onto a second line
    "a wrapped secret on a continuation line": Case(
        f'A_KEY="{V[0]}\n{BASE64}=="\nB_FLAG=false\nD_CAP=1\n'.encode(), [V[0], BASE64], _found(unread=1)),
    "a wrapped secret of capitals with padding": Case(
        f"A_KEY={V[0]}\n{BASE32[0]}====\n{BASE32[1]}=\nB_FLAG=1\nD_CAP=1\n{BASE32[0]}====\n".encode(),
        [V[0], *BASE32], _found(unread=3)),
    "a line with only a value": Case(
        f"A_KEY=\n{V[1]}\nB_FLAG=1\nD_CAP=1\n   {V[2]}   \n".encode(), [V[1], V[2]], _found(unread=2)),
    "export": Case(
        f"export A_KEY={V[0]}\nexport  B_FLAG={V[1]}\nexport\tD_CAP={V[2]}\nexport {V[3]}\n".encode(),
        V[:4], _found(missing=["D_CAP"], unread=2)),
    "quotes": Case(
        f"A_KEY=\"{V[0]}\"\nB_FLAG='{V[1]}'\n\"D_CAP\"={V[2]}\n'{V[3]}'={V[4]}\n\"{V[5]}\n".encode(),
        V[:6], _found(missing=["D_CAP"], unread=3)),
    "a value containing =": Case(
        f"A_KEY={V[0]}={V[1]}==\nB_FLAG=={V[2]}\nD_CAP=1\nOLD_NAME={V[3]}={V[4]}\nOLD_PAD=={V[5]}\n".encode(),
        V[:6], _found(unknown=["OLD_NAME"], unread=1)),
    "CRLF": Case(
        f"A_KEY={V[0]}\r\n{BASE64}==\r\nB_FLAG={V[1]}\r\nB_FLAG={V[2]}\r\nD_CAP=1\r\nOLD_TOKEN={V[3]}\r\n".encode(),
        [*V[:4], BASE64], _found(unknown=["OLD_TOKEN"], duplicated=["B_FLAG"], unread=1)),
    "lone CR line ends": Case(
        f"A_KEY={V[0]}\r{V[1]}\rB_FLAG={V[2]}\rD_CAP=1\r".encode(), V[:3], _found(unread=1)),
    "a BOM": Case(
        b"\xef\xbb\xbf" + f"A_KEY={V[0]}\nB_FLAG={V[1]}\nD_CAP=1\n".encode(), V[:2],
        _found(missing=["A_KEY"], unread=1, bom=True)),
    "a BOM before a comment": Case(
        b"\xef\xbb\xbf" + f"# {V[3]}\nA_KEY={V[0]}\nB_FLAG={V[1]}\nD_CAP=1\n".encode(), [V[0], V[1], V[3]],
        _found(bom=True)),
    "non-UTF-8 bytes": Case(
        f"A_KEY={V[0]}\nB_FLAG=caf".encode() + b"\xe9" + f"{V[1]}\nD_CAP=1\nOLD_TOKEN={V[2]}\n".encode(),
        V[:3], None),
    "UTF-16": Case(f"A_KEY={V[0]}\nOLD_TOKEN={V[1]}\n".encode("utf-16"), V[:2], None),
    "a name in lower case": Case(
        f"a_key={V[0]}\nOld_Token={V[1]}\nb_flag={V[2]}\nB_FLAG=1\nD_CAP=1\n_UNDER={V[3]}\n9LIVES={V[4]}\n".encode(),
        V[:5], _found(missing=["A_KEY"], unread=5)),
    "a 5,000-character line": Case(
        f"A_KEY={LONG}\n{LONG}\n{LONG_CAPITALS}={V[0]}\nB_FLAG=1\nD_CAP=1\nOLD_TOKEN={LONG[::-1]}\n".encode(),
        [LONG, LONG_CAPITALS, V[0], LONG[::-1]], _found(unknown=["OLD_TOKEN"], unread=2)),
    "a form feed and a line separator inside a value": Case(
        f"A_KEY={V[0]}\x0c{PIECES[0]}={V[1]} {PIECES[1]}={V[2]}\x0b{V[3]}\x1c{V[4]}\x85{V[5]}\nB_FLAG=1\nD_CAP=1\n"
        .encode(), [*V[:6], *PIECES], _found()),
    "a setting written twice": Case(
        f"B_FLAG={V[0]}\nA_KEY={V[1]}\nB_FLAG={V[2]}\nD_CAP=1\nOLD_FLAG={V[3]}\nOLD_FLAG={V[4]}\n".encode(),
        V[:5], _found(unknown=["OLD_FLAG"], duplicated=["B_FLAG", "OLD_FLAG"])),
    "spaces, tabs and a comment after the value": Case(
        f"  A_KEY  =  {V[0]}  # {V[1]}\n\tB_FLAG\t=\t{V[2]}\nD_CAP=1\n  # OLD_ONE={V[3]}\nA KEY={V[4]}\n".encode(),
        V[:5], _found(unread=1)),
    "NUL bytes and an empty name": Case(
        f"A_KEY={V[0]}\x00{V[1]}\n={V[2]}\n\x00B_FLAG={V[3]}\nD_CAP=1\n".encode(), V[:4],
        _found(missing=["B_FLAG"], unread=2)),
    "nothing but values": Case(f"{V[0]}\n{V[1]}={V[2]}\n{BASE64}==\n".encode(), [*V[:3], BASE64],
                               _found(missing=["A_KEY", "B_FLAG", "D_CAP"], unread=3)),
}


class _Settings:
    """The database's two calls the names record uses."""

    def __init__(self):
        self.kept: dict[str, str] = {}

    def get_setting(self, key, default=None):
        return self.kept.get(key, default)

    def set_setting(self, key, value):
        self.kept[key] = value


def _surfaces(tmp_path: Path, env_bytes: bytes, capsys, caplog) -> str:
    """Everything the module and its callers can show for this .env, as one text. Each call works on its own copy
    of the folder: two of them write into .env."""
    shown: list[str] = []

    def folder(name: str) -> tuple[Path, Path]:
        root = tmp_path / name
        root.mkdir()
        (root / ".env").write_bytes(env_bytes)
        (root / ".env.example").write_bytes(EXAMPLE.encode("utf-8"))
        return root / ".env", root / ".env.example"

    def call(name: str, f) -> None:
        env, example = folder(name)
        try:
            shown.append(repr(f(env, example)))
        except BaseException as e:  # noqa: BLE001 - what a caller would print or log of it is a surface too
            shown.extend([repr(e), str(e), traceback.format_exc()])
        shown.extend(p.name for p in env.parent.iterdir())

    db = _Settings()
    with caplog.at_level(logging.DEBUG):
        call("names", lambda env, example: env_sync.main(["--names", "--env", str(env), "--example", str(example)]))
        call("report", lambda env, example: env_sync.main(["--env", str(env), "--example", str(example)]))
        call("apply", lambda env, example: env_sync.main(["--env", str(env), "--example", str(example), "--apply",
                                                          "--include-changes"]))
        call("start", env_sync.sync_on_start)
        call("check", env_sync.check_names)
        call("words", lambda env, example: env_sync.names_report(env_sync.check_names(env, example)))
        call("plan", env_sync.plan)
        call("twice", lambda env, example: env_sync.repeated(env))
        call("twice-known", lambda env, example: env_sync.repeated(env, KNOWN))
        call("lines", lambda env, example: env_sync.setting_lines(env))
        call("lines-known", lambda env, example: env_sync.setting_lines(env, KNOWN))
        call("in", lambda env, example: env_sync.names_in(env))
        call("status", lambda env, example: env_sync.record_names(db, env, example))
        shown.extend([json.dumps(db.kept), env_sync.names_line(db), *env_sync.names_lines(db)])
    out = capsys.readouterr()
    return "\n".join([*shown, out.out, out.err, caplog.text])


def _pieces(value: str) -> set[str]:
    return {value[i:i + 4] for i in range(len(value) - 3)}


@pytest.mark.parametrize("name", list(CASES))
def test_no_four_characters_of_a_value_are_shown_anywhere(name, tmp_path, capsys, caplog, monkeypatch):
    case = CASES[name]
    monkeypatch.setattr(env_sync.plan, "__defaults__", (lambda setting: env_sync.UNKNOWN,))   # the code's side: none
    shown = _surfaces(tmp_path, case.env, capsys, caplog)
    assert ".env" in shown and ("A_KEY" in shown or case.found is None)  # the surfaces were collected, not nothing
    for value in case.values:
        leaked = sorted(piece for piece in _pieces(value) if piece in shown)
        assert leaked == [], f"{len(leaked)} piece(s) of a value are shown"
        if len(value) >= 1000:
            assert str(len(value)) not in shown                          # nor how long it is


@pytest.mark.parametrize("name", list(CASES))
def test_the_names_check_says_what_it_can_by_name_and_counts_the_rest(name, tmp_path):
    case = CASES[name]
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes(case.env)
    example.write_bytes(EXAMPLE.encode("utf-8"))
    if case.found is None:
        with pytest.raises(env_sync.NotText) as raised:
            env_sync.check_names(env, example)
        assert str(raised.value).startswith(".env is not UTF-8 text") and raised.value.__cause__ is None
        assert raised.value.__suppress_context__                         # the decoding error names a byte: not chained
        return
    assert env_sync.check_names(env, example) == case.found


@pytest.mark.parametrize("name", [n for n in CASES if CASES[n].found is not None])
def test_a_template_name_counts_as_set_exactly_when_the_code_reads_it(name, tmp_path):
    """The strict reading must not call a setting missing that the code did read from .env: the report would then
    give "what runs now" for it, which would be that line's value."""
    env = tmp_path / ".env"
    env.write_bytes(CASES[name].env)
    read_by_code = set(config.read_env_file(env)) & KNOWN
    assert set(env_sync.names_in(env, KNOWN)) & KNOWN == read_by_code


def test_a_file_that_is_not_utf8_is_told_in_plain_words_with_its_own_exit_code(tmp_path, capsys):
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes(CASES["non-UTF-8 bytes"].env)
    example.write_bytes(EXAMPLE.encode("utf-8"))
    for arguments in (["--names"], [], ["--apply"]):
        assert env_sync.main([*arguments, "--env", str(env), "--example", str(example)]) == 2
        said = capsys.readouterr()
        assert said.out == ("Settings check did not run: .env is not UTF-8 text, so the pipeline cannot read it "
                            "either (it stops at start): save it as UTF-8. Nothing was compared or changed.\n")
        assert said.err == ""                                            # no traceback
    assert env.read_bytes() == CASES["non-UTF-8 bytes"].env
    note = env_sync.sync_on_start(env, example)
    assert note.startswith("⚙️ Settings check did not run: .env is not UTF-8 text") and "0xe9" not in note
    assert "position" not in note and "codec" not in note


def test_a_template_that_is_not_there_ends_the_command_with_two_and_no_path(tmp_path, capsys):
    env = tmp_path / ".env"
    env.write_bytes(b"A_KEY=1\n")
    assert env_sync.main(["--names", "--env", str(env), "--example", str(tmp_path / "none.example")]) == 2
    said = capsys.readouterr().out
    assert said.startswith("Settings check did not run: FileNotFoundError") and str(tmp_path) not in said


def test_a_bom_is_told_in_plain_words_and_its_first_line_is_counted_not_shown(tmp_path, capsys):
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes(CASES["a BOM"].env)
    example.write_bytes(EXAMPLE.encode("utf-8"))
    assert env_sync.main(["--names", "--env", str(env), "--example", str(example)]) == 1
    assert capsys.readouterr().out == (
        "In the template, not in .env (1):\n  A_KEY\n"
        "1 line of .env could not be read as a setting (not shown): a setting is NAME=value on one line, the name "
        "in capitals, written as the template's are.\n"
        ".env starts with a byte-order mark (BOM), so the pipeline does not read its first line as a setting: save "
        "the file as UTF-8 without one.\n")
    assert "A_KEY" not in config.read_env_file(env)                      # as the code reads it: the report is true


def test_the_review_file_lists_no_unknown_name_and_counts_one_line(tmp_path, capsys):
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes(CASES["a wrapped secret on a continuation line"].env)
    example.write_bytes(EXAMPLE.encode("utf-8"))
    assert env_sync.main(["--names", "--env", str(env), "--example", str(example)]) == 1
    assert capsys.readouterr().out == ("1 line of .env could not be read as a setting (not shown): a setting is "
                                       "NAME=value on one line, the name in capitals, written as the template's "
                                       "are.\n")
    assert env_sync.main(["--env", str(env), "--example", str(example)]) == 0
    assert ("Set here but not in the template (0), kept as they are:\n1 line of .env could not be read as a "
            "setting (not shown)") in capsys.readouterr().out


def test_a_setting_written_twice_is_told_by_its_lines_whatever_its_name_looks_like(tmp_path):
    env = tmp_path / ".env"
    env.write_bytes(f"B_FLAG={V[0]}\nGEMINI_FREE_API_KEY_SPARE={V[1]}\nB_FLAG={V[2]}\n"
                    f"GEMINI_FREE_API_KEY_SPARE={V[3]}\n".encode())
    assert env_sync.repeated(env) == ["B_FLAG is on lines 1, 3: the first one counts (line 1)",
                                      "GEMINI_FREE_API_KEY_SPARE is on lines 2, 4: the first one counts (line 2)"]


def test_every_name_the_log_masker_treats_as_a_credential_is_one_for_the_settings_check():
    """GEMINI_FREE_API_KEY_SPARE ended in SPARE, so the check took it for an ordinary setting: one whose running
    value may be shown beside the template's."""
    from src.ops import SecretMasker
    template = env_sync.names_and_values(Path(__file__).resolve().parent.parent / ".env.example")
    assert [k for k in SecretMasker.SECRET_NAMES if k in template and not env_sync.is_secret(k)] == []
    assert env_sync.is_secret("GEMINI_FREE_API_KEY_SPARE") and not env_sync.is_secret("GEMINI_SPARE_KEY_PERMITTED")


def test_a_value_with_a_separator_in_it_is_never_split_when_a_setting_is_written_in(tmp_path):
    """placed() cut .env's text at a form feed too, so a setting could be written into the middle of a line."""
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    text = f"A_KEY={V[0]}\x0cB_FLAG={V[1]} x\n".encode()
    env.write_bytes(text)
    example.write_bytes(EXAMPLE.encode("utf-8"))
    env_sync.apply(env, [("B_FLAG", "false"), ("D_CAP", "0")], (), example)
    assert env.read_bytes() == text + b"# about B [same]\nB_FLAG=false\n# about D [own]\nD_CAP=0\n"


# ------------------------------------------------------------------ at start, for Status

def test_the_start_records_names_and_counts_and_status_says_them(tmp_path):
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes(f"A_KEY={V[0]}\nOLD_TOKEN={V[1]}\nOLD_FLAG=1\nB_FLAG=1\nB_FLAG=0\n{BASE64}==\n".encode())
    example.write_bytes(EXAMPLE.encode("utf-8"))
    db = _Settings()
    assert env_sync.names_line(db) == "" and env_sync.names_lines(db) == []      # before a start has looked
    env_sync.record_names(db, env, example)
    assert json.loads(db.kept[env_sync.NAMES_KEY]) == {"missing": ["D_CAP"], "unknown": ["OLD_FLAG", "OLD_TOKEN"],
                                                       "duplicated": ["B_FLAG"], "unread": 1, "bom": False}
    assert env_sync.names_line(db) == ("⚙️ Settings: .env lacks 1 template name · 2 unknown names · 1 written twice "
                                       "· 1 line not readable")
    assert env_sync.names_lines(db) == [
        "", "<b>Settings</b> (.env beside the template, as read at start)",
        "• Template names not in .env (1): <code>D_CAP</code>",
        "• Names the template does not have (2): <code>OLD_FLAG</code>, <code>OLD_TOKEN</code>",
        "• Written twice (1): <code>B_FLAG</code>",
        "• 1 line could not be read as a setting (not shown)"]


def test_status_says_a_mirror_and_a_file_it_could_not_compare(tmp_path):
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes(b"A_KEY=1\nB_FLAG=1\nD_CAP=1\n")
    example.write_bytes(EXAMPLE.encode("utf-8"))
    db = _Settings()
    env_sync.record_names(db, env, example)
    assert env_sync.names_line(db) == "⚙️ Settings: .env has every template name, none unknown"
    assert env_sync.names_lines(db)[-1] == "• Every template name is there once, none unknown"
    env.write_bytes(CASES["non-UTF-8 bytes"].env)
    env_sync.record_names(db, env, example)
    assert db.kept[env_sync.NAMES_KEY] == '{"fault": "not_text"}'
    assert env_sync.names_line(db) == "⚠️ Settings: .env could not be compared with the template (it is not UTF-8 text)"
    assert env_sync.names_lines(db)[-1] == "• ⚠️ Not compared: .env is not UTF-8 text"
    env_sync.record_names(db, env, tmp_path / "none.example")
    assert db.kept[env_sync.NAMES_KEY] == '{"fault": "FileNotFoundError"}'
    assert env_sync.names_line(db) == "⚠️ Settings: .env could not be compared with the template"


def test_a_long_list_is_cut_on_all_figures_and_names_the_command(tmp_path):
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes("".join(f"OLD_{i:02d}=1\n" for i in range(13)).encode())
    example.write_bytes(EXAMPLE.encode("utf-8"))
    db = _Settings()
    env_sync.record_names(db, env, example)
    lines = env_sync.names_lines(db)
    assert lines[3].startswith("• Names the template does not have (13): <code>OLD_00</code>")
    assert lines[3].endswith("<code>OLD_09</code> and 3 more") and "OLD_10" not in "\n".join(lines)
    assert lines[-1] == "<i>All of them: <code>python scripts/env_reconcile.py --names</code></i>"
    assert env_sync.names_line(db) == "⚙️ Settings: .env lacks 3 template names · 13 unknown names"


def test_what_status_reads_back_is_shown_only_when_it_is_a_name_or_a_number():
    """The record is read as untrusted: whatever stands in the database, Status passes on names written as the
    template's are, whole numbers and one word for a fault."""
    db = _Settings()
    db.kept[env_sync.NAMES_KEY] = json.dumps({
        "missing": ["D_CAP", V[0], f"A_KEY={V[1]}", "lower_case", 7, None, "Q_" * 33, f"<b>{V[2]}</b>", BASE32[0]],
        "unknown": f"OLD={V[3]}", "duplicated": [[V[4]], {"B_FLAG": V[5]}], "unread": V[6], "bom": V[7],
        "fault": f"{V[0]} {V[1]}"})
    said = "\n".join([env_sync.names_line(db), *env_sync.names_lines(db)])
    assert env_sync.names_line(db) == "⚠️ Settings: saved check incomplete · .env lacks 1 template name"
    assert "<code>D_CAP</code>" in said
    for value in V:
        assert [piece for piece in _pieces(value) if piece in said] == []
    for kept in ("not json", "[1, 2]", '"text"'):
        db.kept[env_sync.NAMES_KEY] = kept
        assert "incomplete" in env_sync.names_line(db) and "incomplete" in " ".join(env_sync.names_lines(db))
    db.kept[env_sync.NAMES_KEY] = ""
    assert env_sync.names_line(db) == "" and env_sync.names_lines(db) == []


def test_recording_never_raises():
    class Broken:
        def set_setting(self, key, value):
            raise RuntimeError(V[0])

    env_sync.record_names(Broken(), Path("none") / ".env", Path("none") / ".env.example")


def test_status_and_all_figures_carry_the_lines(db, tmp_path):
    from src import control, status_page
    assert "⚙️ Settings" not in status_page.text(db, voice=[])
    assert "<b>Settings</b>" not in control.status_text(db, None)
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes(f"A_KEY={V[0]}\nOLD_TOKEN={V[1]}\n{BASE64}==\n".encode())
    example.write_bytes(EXAMPLE.encode("utf-8"))
    env_sync.record_names(db, env, example)
    status, figures = status_page.text(db, voice=[]), control.status_text(db, None)
    assert "⚙️ Settings: .env lacks 2 template names · 1 unknown name · 1 line not readable" in status.splitlines()
    assert "• Template names not in .env (2): <code>B_FLAG</code>, <code>D_CAP</code>" in figures.splitlines()
    assert "• Names the template does not have (1): <code>OLD_TOKEN</code>" in figures.splitlines()
    for value in (V[0], V[1], BASE64):
        assert [piece for piece in _pieces(value) if piece in status + figures] == []


def test_the_bot_and_the_daemon_both_record_the_names_at_start():
    import main
    source = Path(main.__file__).read_text(encoding="utf-8")
    daemon = source.split('if args.command == "daemon":')[1].split("bot.register_commands()")[0]
    bot = source.split('if args.command == "bot":')[1].split("bot.register_commands()")[0]
    assert "record_names(coordinator.db)" in daemon and daemon.index("sync_on_start()") < daemon.index("record_names(")
    assert "record_names(db)" in bot
