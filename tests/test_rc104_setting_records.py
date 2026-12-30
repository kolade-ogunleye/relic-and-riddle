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
