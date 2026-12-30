"""Exercise the name-only report with made-up text and an in-memory record."""
import json

import pytest

from src import config, env_sync


class Stored:
    def __init__(self, initial=None):
        self.contents = json.dumps(initial)

    def set_setting(self, key, value):
        assert key == env_sync.NAMES_KEY
        self.contents = value

    def get_setting(self, key):
        assert key == env_sync.NAMES_KEY
        return self.contents


def documents(tmp_path, content, expected="ALPHA_BETA=1\nEND_FLAG=0\n"):
    local, rules = tmp_path / "input.txt", tmp_path / "expected.txt"
    local.write_bytes(content.encode())
    rules.write_bytes(expected.encode())
    return local, rules


@pytest.mark.parametrize("quotes", ['"', "'"])
@pytest.mark.parametrize("newline", ["\n", "\r", "\r\n"])
def test_a_quoted_continuation_never_becomes_an_unknown_setting(tmp_path, capsys, quotes, newline):
    fragment = "FOLDED_PIECE"
    content = newline.join([f"ALPHA_BETA={quotes}start", fragment + "=", fragment + "=" + quotes,
                            "OLD_NAME=1", "END_FLAG=0"])
    local, rules = documents(tmp_path, content)
    observed = env_sync.check_names(local, rules)
    assert observed == {"missing": [], "unknown": ["OLD_NAME"], "duplicated": [], "unread": 2, "bom": False}
    assert env_sync.main(["--names", "--env", str(local), "--example", str(rules)]) == 1
    db = Stored()
    env_sync.record_names(db, local, rules)
    reported = [capsys.readouterr().out, env_sync.repeated(local), env_sync.setting_lines(local),
                env_sync.names_in(local), env_sync.plan(local, rules, running=lambda _: env_sync.UNKNOWN),
                db.contents, env_sync.names_line(db), env_sync.names_lines(db)]
    assert fragment not in repr(reported) and "OLD_NAME" in reported[0]
    assert local.read_bytes() == content.encode()


def test_known_names_still_agree_with_the_loader_on_mixed_whitespace_and_unclosed_quotes(tmp_path):
    local, rules = documents(tmp_path, "export \tALPHA_BETA = 'closed'\nOLD_FIRST=0\nUNKNOWN_NAME=\"start\n"
                                       "FOLDED_ITEM=\"\nEND_FLAG=0\nOLD_LAST=1\n")
    result = env_sync.check_names(local, rules)
    assert set(config.read_env_file(local)) >= {"ALPHA_BETA", "END_FLAG"}
    assert result["missing"] == []
    assert result["unknown"] == ["OLD_FIRST", "OLD_LAST", "UNKNOWN_NAME"]
    assert result["unread"] == 1


def test_a_known_name_that_looks_like_a_wrapped_value_cannot_turn_into_a_green_status(tmp_path):
    local, rules = documents(tmp_path, "ALPHA_BETA=1\n", "ALPHA_BETA=1\nWIDTH=800\n")
    db = Stored()
    env_sync.record_names(db, local, rules)
    assert json.loads(db.contents)["missing"] == ["WIDTH"]
    assert "incomplete" in env_sync.names_line(db)
    assert "incomplete" in " ".join(env_sync.names_lines(db))
    assert "WIDTH" not in " ".join(env_sync.names_lines(db))


@pytest.mark.parametrize("bad", [{}, {"missing": "bad"}, {"unknown": 1, "duplicated": []},
                                 {"bom": "bad", "unread": True}, {"fault": 42},
                                 {"missing": [{}], "unread": -5}])
def test_broken_saved_checks_never_show_a_clean_comparison(bad):
    db = Stored(bad)
    assert "incomplete" in env_sync.names_line(db)
    assert "incomplete" in " ".join(env_sync.names_lines(db))
    assert "every template" not in env_sync.names_line(db)
    assert "Every template" not in " ".join(env_sync.names_lines(db))


def test_intact_records_and_optional_names_still_work(tmp_path):
    local, rules = documents(tmp_path, "ALPHA_BETA='x'\nOPTIONAL_NAME=1\nEND_FLAG=0\n",
                             "ALPHA_BETA=1\n# OPTIONAL_NAME=\nEND_FLAG=0\n")
    db = Stored()
    env_sync.record_names(db, local, rules)
    assert "has every template name" in env_sync.names_line(db)
    assert "Every template name" in " ".join(env_sync.names_lines(db))
    assert env_sync.names_exit_code(json.loads(db.contents)) == 0


def test_readable_part_of_a_damaged_check_is_retained_and_marked_incomplete():
    db = Stored({"missing": ["AB_TEST", "not a name"], "unknown": [], "duplicated": [], "unread": 0, "bom": False})
    body = " ".join(env_sync.names_lines(db))
    assert "incomplete" in env_sync.names_line(db) and "incomplete" in body
    assert "1 template name" in env_sync.names_line(db)
    assert "<code>AB_TEST</code>" in body and "not a name" not in body


@pytest.mark.parametrize("quote", ['"', "'"])
@pytest.mark.parametrize("newline", ["\n", "\r", "\r\n"])
@pytest.mark.parametrize("style", ["next", "slash", "comment", "internal", "prefix", "loose", "escape", "nested"])
def test_parts_of_wrapped_values_stay_out_of_all_reports(tmp_path, quote, newline, style):
    mark = "WRAPPED_PIECE"
    head = f"ALPHA_BETA={quote}first"
    tail = f"{mark}={quote}"
    variants = {
        "next": ["ALPHA_BETA=", quote + "first", tail],
        "slash": ["ALPHA_BETA=first\\", mark + "=\\", mark + "="],
        "comment": [head, "# last" + quote, "END_FLAG=" + quote + "next", tail],
        "internal": [head, f"it{quote}{quote}s inside", tail],
        "prefix": [f"ALPHA_BETA=prefix={quote}first", tail],
        "loose": ["ALPHA_BETA=done", quote + "start", tail],
        "escape": [head, "escaped\\" + quote, tail],
        "nested": [head, f"END_FLAG={quote}next", tail],
    }
    rows = variants[style]
    local, rules = documents(tmp_path, newline.join([*rows, "OLD_NAME=1", "END_FLAG=0"]))
    found = env_sync.check_names(local, rules)
    assert found["unknown"] == ["OLD_NAME"]
    assert not found["missing"]
    db = Stored()
    env_sync.record_names(db, local, rules)
    results = [db.contents, env_sync.names_report(found), env_sync.names_lines(db), env_sync.names_line(db),
               env_sync.repeated(local), env_sync.plan(local, rules, running=lambda _: env_sync.UNKNOWN)]
    assert mark not in repr(results)
    assert set(config.read_env_file(local)) >= {"ALPHA_BETA", "END_FLAG"}


@pytest.mark.parametrize("prefix", ["alpha_beta", "aLPha_BETA", "export alpha_beta", "export  \tAlpha_beta"])
def test_windows_aliases_cannot_supply_values_for_a_setting_described_as_missing(tmp_path, prefix, monkeypatch):
    local, rules = documents(tmp_path, f"{prefix}=sensitive\nEND_FLAG=0\n")
    monkeypatch.setattr(env_sync, "CASE_INSENSITIVE", True, raising=False)
    queried = []
    report = env_sync.plan(local, rules, running=lambda k: queried.append(k) or "sensitive")
    assert "sensitive" not in repr(report) and not queried
    assert report == ([], [], [], [])
    assert env_sync.check_names(local, rules)["unread"] == 1
    monkeypatch.setattr(env_sync, "CASE_INSENSITIVE", False)
    assert env_sync.plan(local, rules, running=lambda _: env_sync.UNKNOWN)[1][0][0] == "ALPHA_BETA"


def test_status_cannot_claim_success_after_failed_refresh(tmp_path, monkeypatch):
    local, rules = documents(tmp_path, "ALPHA_BETA=1\nEND_FLAG=0\n")
    db = Stored()
    env_sync.record_names(db, local, rules)
    assert "has every template name" in env_sync.names_line(db)

    def failed(*args):
        raise OSError("simulated")

    with monkeypatch.context() as patch:
        patch.setattr(db, "set_setting", failed)
        local.write_text("END_FLAG=0\n")
        env_sync.record_names(db, local, rules)
    assert "⚠️" in env_sync.names_line(db)
    assert "⚠️" in repr(env_sync.names_lines(db))
    env_sync.record_names(db, local, rules)
    assert "lacks 1 template name" in env_sync.names_line(db)


def test_repeated_saved_fields_cannot_overwrite_a_problem(tmp_path):
    db = Stored()
    db.contents = ('{"missing":["LOST_NAME"],"missing":[],"duplicated":[],'
                   '"unknown":[],"bom":false,"unread":0}')
    assert "incomplete" in env_sync.names_line(db)
    assert "incomplete" in repr(env_sync.names_lines(db))


@pytest.mark.parametrize("bad", ["", "broken", "# comment only", "\ufeffALPHA_BETA=1\nEND_FLAG=0",
                                 "ALPHA_BETA=1\nALPHA_BETA=0", None])
def test_failed_input_is_never_a_successful_comparison(tmp_path, bad, capsys):
    local, rules = documents(tmp_path, "END_FLAG=0\n", "END_FLAG=0\n" if bad is None else bad)
    if bad is None:
        local.unlink()
    assert env_sync.main(["--names", "--env", str(local), "--example", str(rules)]) == 2
    assert "every setting" not in capsys.readouterr().out
    db = Stored()
    env_sync.record_names(db, local, rules)
    assert "⚠️" in env_sync.names_line(db)
    assert "⚠️" in repr(env_sync.names_lines(db))


@pytest.mark.parametrize("saved,ok", [({"fault": "not_text"}, False), ({}, False),
                                       ({"missing": ["A_FLAG"]}, False), ({"unread": 1}, False),
                                       ({"duplicated": ["A_FLAG"]}, False), ({"unknown": ["OLD_NAME"]}, True)])
def test_settings_warnings_change_the_summary_on_the_real_status_screen(db, monkeypatch, saved, ok):
    from src import backup_health, control, home_page, meta_token, provider_status, status_page as status, storage
    monkeypatch.setattr(control, "wrong_lines", lambda _: [])
    monkeypatch.setattr(provider_status, "quiet_lines", lambda: [])
    for module, key in [(storage, "warning"), (backup_health, "quiet_line"), (meta_token, "line"),
                        (status.today, "not_in_order"), (status.today, "line"), (status.source_warn, "line"),
                        (home_page, "making"), (control, "agent_line")]:
        monkeypatch.setattr(module, key, lambda *args: "")
    for key in ("_accounts", "_disk", "_week", "_by_itself", "_version", "_writing_fault"):
        monkeypatch.setattr(status, key, lambda *args: "")
    content = dict(missing=[], duplicated=[], unknown=[], unread=0, bom=False) if saved else {}
    db.set_setting(env_sync.NAMES_KEY, json.dumps({**content, **saved}))
    screen = status.text(db, voice=[])
    assert ("All in order" in screen) is ok
    assert ("Needs a look" in screen) is not ok
    assert screen.count("Settings:") == 1


@pytest.mark.parametrize("prior", [
    '{"enabled":true}', '["a","b"]', '("north","south")', 'ref="one"&a=yes',
    '["an \\"escape\\""] # trailing comment', """'["a","b"]'""", "today's",
    '["a # literal hash","b"]', 'tag="one" path="two" # "open', "['red','blue']",
])
@pytest.mark.parametrize("quote", ['"', "'"])
def test_balanced_values_cannot_hide_a_name_or_expose_the_next_quoted_value(tmp_path, capsys, prior, quote):
    mark = "WRAPPED_MARKER"
    head = "ALPHA_BETA=" + prior + "\n"
    local, rules = documents(tmp_path, head + "OLD_NAME=2\nEND_FLAG=0\n")
    assert env_sync.check_names(local, rules)["unknown"] == ["OLD_NAME"]
    rows = head + "END_FLAG=" + quote + "\n" + mark + "=" + quote + "\n"
    local, rules = documents(tmp_path, rows * 2 + "OLD_NAME=2\n")
    before = local.read_bytes()
    db = Stored()
    env_sync.record_names(db, local, rules)
    assert env_sync.main(["--names", "--env", str(local), "--example", str(rules)]) == 1
    report = env_sync.check_names(local, rules)
    assert report["unread"] == 2 and report["unknown"] == ["OLD_NAME"]
    reported = [db.contents, env_sync.names_lines(db), env_sync.setting_lines(local), capsys.readouterr().out,
                env_sync.names_in(local), env_sync.repeated(local), env_sync.names_report(report),
                env_sync.sync_on_start(local, rules),
                env_sync.plan(local, rules, running=lambda _: env_sync.UNKNOWN)]
    assert mark not in repr(reported)
    assert local.read_bytes() == before


@pytest.mark.parametrize("quote", ['"', "'"])
@pytest.mark.parametrize("middle", ["", "WRAPPED_PART=\n", "# continued\n"])
def test_another_opening_in_an_unclosed_value_keeps_the_continuation_private(tmp_path, quote, middle):
    marker = "WRAPPED_MARKER"
    content = f"ALPHA_BETA={quote}first\nEND_FLAG={quote}\n{middle}{marker}={quote}\nOLD_NAME=2\n"
    local, rules = documents(tmp_path, content)
    assert env_sync.check_names(local, rules)["unknown"] == ["OLD_NAME"]
    names = env_sync.names_in(local)
    assert "OLD_NAME" in names and not any("WRAPPED" in name for name in names)


@pytest.mark.parametrize("quote", ['"', "'"])
@pytest.mark.parametrize("copies", [1, 2, 3])
@pytest.mark.parametrize("suffix", [" yes", " and another", ", continued", " )", " here # context", ""])
def test_quotes_inside_a_wrapped_value_do_not_end_it(tmp_path, quote, copies, suffix):
    middle = f"it {quote * copies}reads{quote * copies}{suffix}"
    marker = "WRAPPED_MARKER"
    content = f"ALPHA_BETA={quote}first\n{middle}\n{marker}={quote}\nOLD_NAME=2\nEND_FLAG=0\n"
    local, rules = documents(tmp_path, content)
    db = Stored()
    env_sync.record_names(db, local, rules)
    assert env_sync.check_names(local, rules)["unknown"] == ["OLD_NAME"]
    assert marker not in repr([env_sync.names_in(local), db.contents, env_sync.names_lines(db),
                               env_sync.plan(local, rules, running=lambda _: env_sync.UNKNOWN)])
