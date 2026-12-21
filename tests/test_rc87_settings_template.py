"""rc87: the settings check mirrors the template logically (operator, 21 Dec: "The procedure must add new parameters
logically in .env.example in dev and mirror it in .env for dev and prod").

Root cause: src/env_sync.py compared only ACTIVE template lines, so a setting the template showed commented out
(FACEBOOK_CAROUSEL_DAYS, and 52 others) was never mirrored nor offered; and what it wrote went to the END of .env
under a dated comment, away from the settings it belongs with. Now the template carries those settings as active
lines at the code's own defaults (tests/test_settings_inventory.py keeps it so), and each missing one is written
where the template has it, with the template's comment, keeping every existing line and the file's line endings.

The environment-shaped tests run the real template and src/config.py in a fresh interpreter whose application root
is a temporary folder holding a MADE-UP .env shaped like development's or production's: no real .env is read.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from src import env_sync

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = (ROOT / ".env.example").read_text(encoding="utf-8")
ALL_DAYS = "mon,tue,wed,thu,fri,sat,sun"
# The settings rc87 made active template lines (each at the code's default but FACEBOOK_CAROUSEL_DAYS, a decided value)
ACTIVATED = [
    "FACEBOOK_CAROUSEL_DAYS", "OPENAI_MODEL", "CALLOUTS_ENABLED", "FACE_PRIVACY_ENABLED", "FACE_PRIVACY_SKIN_THRESHOLD",
    "FACE_VERIFY_CLOUD", "FACE_VERIFY_CLOUD_AMBIGUOUS", "BACKUP_ENABLED", "BACKUP_TRANSPORT", "ONEDRIVE_SCOPE",
    "ONEDRIVE_BACKUP_PATH", "BACKUP_SYNC_FOLDER_FALLBACK", "BACKUP_DATABASE_KEEP", "BACKUP_SNAPSHOT_KEEP",
    "RENDER_ENCODING_SLOTS", "PICTURE_CASCADE", "DETAIL_CROP_MIN_WIDTH", "TOPIC_MIN_AUTHORITATIVE_IMAGES",
    "MUSEUM_OPENVERSE_ENABLED", "MUSEUM_LOC_ENABLED", "MUSEUM_ARTIC_ENABLED", "IMAGE_GEN_MODEL", "IMAGE_GEN_API",
    "IMAGE_GEN_CANDIDATES", "IMAGE_GEN_MAX_CALLS_PER_RUN", "IMAGE_GEN_MAX_RUNTIME_SHARE", "IMAGE_GEN_MAX_LONGFORM",
    "IMAGE_GEN_LONGFORM_SECONDS", "IMAGE_GEN_MIN_SHOT_SECONDS", "IMAGE_GEN_REQUIRE_OCR", "IMAGE_GEN_MIN_SHARPNESS",
    "IMAGE_GEN_REFERENCE_MAX", "IMAGE_GEN_REFERENCE_MIN_CONFIDENCE", "IMAGE_GEN_REMOTE_REFERENCES",
    "IMAGE_GEN_IMAGE_SIZE", "IMAGE_GEN_SHOW_MIN_SIDE", "IMAGE_GEN_TIMEOUT", "IMAGE_GEN_COST_USD",
]
# Active template values the code does not default to: on an environment without the line they are "Yours to decide"
# (a spending cap, a paid model), never written on their own.
TEMPLATE_DIFFERS_FROM_CODE = {"PAID_FALLBACK_LIGHT_MONTHLY_USD", "CLAUDE_BUDGET_MODEL"}


# ------------------------------------------------------------------ made-up environments

def _pre_rc87(text: str, carousel_days: str, keep_comments: bool) -> str:
    """A .env as an environment had it before rc87, made up from the template: the activated settings commented out
    as the old template had them (keep_comments) or absent from a bare file of KEY=value lines (not keep_comments),
    CAROUSEL_DAYS as the environment runs it. No value comes from a real .env."""
    out = []
    for line in text.splitlines():
        m = env_sync.NAME.match(line)
        active = m and not line.lstrip().startswith("#")
        name = m.group(1) if active else None
        if name == "CAROUSEL_DAYS":
            line = f"CAROUSEL_DAYS={carousel_days}"
        if name in ACTIVATED:
            if not keep_comments:
                continue
            line = "# " + line
        if keep_comments or active:
            out.append(line)
    return "\n".join(out) + "\n"


def _child(root: Path, code: str, *args: str) -> subprocess.CompletedProcess:
    """A fresh interpreter whose application root is `root` (so src/config reads root/.env), with no setting of the
    test's own environment."""
    drop = set(env_sync.names_and_values(ROOT / ".env.example")) | {"RELIC_IGNORE_ENV_FILE", "RELIC_ENVIRONMENT"}
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env.update(RELIC_APP_ROOT=str(root), PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    command = [sys.executable, "-c", code] if code else [sys.executable, *args]
    out = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(root),
                         timeout=300, check=False)
    assert out.returncode == 0, out.stderr[-1500:]
    return out


def _start(root: Path) -> str:
    """What the daemon's start says (src/env_sync.sync_on_start, as main.py calls it)."""
    out = _child(root, "import json; from src import env_sync; print(json.dumps(env_sync.sync_on_start()))")
    return json.loads(out.stdout.strip().splitlines()[-1])


def _environment(tmp_path: Path, env_text: str, crlf: bool) -> Path:
    root = tmp_path / "app"
    root.mkdir()
    (root / ".env.example").write_bytes(TEMPLATE.encode("utf-8"))
    (root / ".env").write_bytes(env_text.replace("\n", "\r\n" if crlf else "\n").encode("utf-8"))
    return root


def _active(text: str) -> list[str]:
    return [m.group(1) for line in text.splitlines()
            for m in [env_sync.NAME.match(line)] if m and not line.lstrip().startswith("#")]


def _kept_in_order(before: str, after: str) -> list[str]:
    """The lines `after` adds to `before`, asserting every line of `before` is still there, unchanged and in order."""
    old, new = before.splitlines(keepends=True), after.splitlines(keepends=True)
    added, i = [], 0
    for line in new:
        if i < len(old) and line == old[i]:
            i += 1
        else:
            added.append(line)
    assert i == len(old), f"an existing line was changed, moved or removed: {old[i]!r}"
    return added


def _in_template_order(text: str) -> None:
    order = list(env_sync.template_entries(ROOT / ".env.example"))
    names = [n for n in _active(text) if n in order]
    assert names == sorted(names, key=order.index)


# ------------------------------------------------------------------ 1. FACEBOOK_CAROUSEL_DAYS, dev and production

def test_development_writes_facebook_carousel_days_in_beside_carousel_days_and_every_activated_setting(tmp_path):
    """Development runs carousels on tue,wed,thu: the template's FACEBOOK_CAROUSEL_DAYS=tue,wed,thu changes nothing
    there, so the start writes it in, right after the line the old template commented it out on."""
    before = _pre_rc87(TEMPLATE, "tue,wed,thu", keep_comments=True)
    root = _environment(tmp_path, before, crlf=False)
    note = _start(root)
    assert f"<b>Added to .env</b> ({len(ACTIVATED)}), the values it already ran with:" in note
    assert "• <code>FACEBOOK_CAROUSEL_DAYS = tue,wed,thu</code>" in note
    assert "Yours to decide" not in note
    after = (root / ".env").read_bytes().decode("utf-8")
    assert "\r" not in after                                                         # LF as found
    added = _kept_in_order(before, after)
    assert sorted(_active("".join(added))) == sorted(ACTIVATED)                     # each once, nothing else
    lines = after.splitlines()
    i = lines.index("# FACEBOOK_CAROUSEL_DAYS=tue,wed,thu")
    assert lines[i + 1] == "FACEBOOK_CAROUSEL_DAYS=tue,wed,thu"                     # beside its own commented line
    _in_template_order(after)
    assert [p.read_bytes() for p in root.glob(".env.reconcile-*.bak")] == [before.encode("utf-8")]
    assert _start(root) == ""                                                        # nothing left to say
    read = _child(root, "from src import config; print(config.FACEBOOK_CAROUSEL_DAYS, config.CAROUSEL_DAYS)")
    assert read.stdout.strip().splitlines()[-1] == "['tue', 'wed', 'thu'] ['tue', 'wed', 'thu']"


def test_production_is_offered_facebook_carousel_days_with_one_command_and_the_restart(tmp_path):
    """Production runs carousels on all seven days: the template's value would take Facebook off four of them, so it
    is the operator's to decide (never written on its own), with the one command that takes it and the restart it
    needs. Every other activated setting is the code's default there too: written in. CRLF kept throughout."""
    before = _pre_rc87(TEMPLATE, ALL_DAYS, keep_comments=False)
    root = _environment(tmp_path, before, crlf=True)
    note = _start(root)
    assert f"<b>Added to .env</b> ({len(ACTIVATED) - 1})" in note
    assert ("<b>Yours to decide</b> (1): missing, and the template differs from what runs now:\n"
            f"• <code>FACEBOOK_CAROUSEL_DAYS: template tue,wed,thu · now {ALL_DAYS}</code>\n"
            "To take the template's, run <code>python scripts/env_reconcile.py --apply --include-changes "
            "FACEBOOK_CAROUSEL_DAYS</code> (leave out a name to keep what runs now), then restart: settings are read "
            "when the pipeline starts (docs/deployment.md, \"Changing a setting\").") in note
    after = (root / ".env").read_bytes().decode("utf-8")
    assert "FACEBOOK_CAROUSEL_DAYS" not in after                                     # not taken on its own
    assert after.count("\n") == after.count("\r\n")                                  # CRLF as found
    added = _kept_in_order(before.replace("\n", "\r\n"), after)
    assert sorted(_active("".join(added))) == sorted(set(ACTIVATED) - {"FACEBOOK_CAROUSEL_DAYS"})
    _in_template_order(after)
    entries = env_sync.template_entries(ROOT / ".env.example")
    lines = after.splitlines()
    for name in ("CALLOUTS_ENABLED", "IMAGE_GEN_COST_USD"):                         # with the template's comment
        line, comments = entries[name]
        i = lines.index(line)
        assert comments and lines[i - len(comments):i] == comments, name

    out = _child(root, "", str(ROOT / "scripts" / "env_reconcile.py"), "--apply", "--include-changes",
                 "FACEBOOK_CAROUSEL_DAYS")
    assert "Restart to apply FACEBOOK_CAROUSEL_DAYS: settings are read when the pipeline starts." in out.stdout
    accepted = (root / ".env").read_bytes().decode("utf-8")
    assert accepted.count("\n") == accepted.count("\r\n")
    added = _kept_in_order(after, accepted)
    line, comments = entries["FACEBOOK_CAROUSEL_DAYS"]
    assert [a.rstrip("\r\n") for a in added] == comments + [line]
    lines = accepted.splitlines()
    i = lines.index(f"CAROUSEL_DAYS={ALL_DAYS}")
    assert lines[i + 1:i + 2 + len(comments)] == comments + ["FACEBOOK_CAROUSEL_DAYS=tue,wed,thu"]   # just after
    read = _child(root, "from src import config; print(config.FACEBOOK_CAROUSEL_DAYS)")
    assert read.stdout.strip().splitlines()[-1] == "['tue', 'wed', 'thu']"   # after the restart: narrowed


# ------------------------------------------------------------------ 3. activating at the code's default changes nothing

def test_every_active_template_line_is_the_code_default_where_unset_but_the_declared_ones(tmp_path):
    """On an environment whose .env has none of them, every non-credential template setting compares equal to what
    the code runs with, so the start writes it in and nothing changes, except the declared ones the template sets
    to another value than the code's default. A setting the code keeps under another name resolves too
    (env_sync.RUNNING_AS): otherwise it would be "Yours to decide" on every environment."""
    root = tmp_path / "app"
    root.mkdir()
    (root / ".env").write_text("", encoding="utf-8")
    code = ("import json; from pathlib import Path; from src import env_sync\n"
            "safe, differ, secrets, extra = env_sync.plan(Path('.env'), Path(env_sync.__file__).parent.parent / "
            "'.env.example')\n"
            "print(json.dumps({'differ': [[k, v, str(n)] for k, v, n in differ], 'safe': [k for k, _ in safe]}))")
    plan = json.loads(_child(root, code).stdout.strip().splitlines()[-1])
    assert {k for k, _, _ in plan["differ"]} == TEMPLATE_DIFFERS_FROM_CODE, plan["differ"]
    assert set(ACTIVATED) <= set(plan["safe"])


# ------------------------------------------------------------------ 2. written in where the template has it

EXAMPLE = """# == SECTION ==
# about A
A=1
# about B, two lines
# of it
B=2
C=3

# --- group ---
# about D
D=4
"""


def _apply(tmp_path, env_text: bytes, missing, blanks=()):
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    example.write_text(EXAMPLE, encoding="utf-8")
    env.write_bytes(env_text)
    env_sync.apply(env, missing, blanks, example)
    return env.read_bytes()


def test_a_missing_setting_goes_after_the_nearest_earlier_template_setting_with_its_comment(tmp_path):
    out = _apply(tmp_path, b"A=9\nX=own\nD=8\n", [("B", "2"), ("C", "3")])
    assert out == b"A=9\n# about B, two lines\n# of it\nB=2\nC=3\nX=own\nD=8\n"      # chained, in template order


def test_the_comment_block_stops_at_a_heading_and_crlf_is_kept(tmp_path):
    out = _apply(tmp_path, b"A=9\r\nB=1\r\nC=0", [("D", "4")])                      # no line end at the end
    assert out == b"A=9\r\nB=1\r\nC=0\r\n# about D\r\nD=4\r\n"                       # not the "# --- group" heading


def test_a_commented_out_line_of_its_own_name_is_where_it_goes_without_a_second_comment(tmp_path):
    out = _apply(tmp_path, b"# about B\n# B=2\nA=9\n", [("B", "2")])
    assert out == b"# about B\n# B=2\nB=2\nA=9\n"


def test_with_no_earlier_template_setting_it_goes_to_the_end_under_the_dated_header(tmp_path):
    out = _apply(tmp_path, b"D=8\n", [("A", "1"), ("Z", "5")], blanks=["B"]).decode("utf-8")
    assert re.fullmatch(r"D=8\n# Added by scripts/env_reconcile\.py \d{8}T\d{6}Z from \.env\.example "
                        r"\(the template's values\)\nA=1\nZ=5\n"
                        r"# Credentials to fill in \(empty is the same as not set\):\nB=\n", out), out


def test_a_credential_is_written_empty_in_its_place_never_with_the_templates_placeholder(tmp_path):
    out = _apply(tmp_path, b"A=9\n", [], blanks=["B"])
    assert out == b"A=9\n# about B, two lines\n# of it\nB=\n"


def test_the_templates_line_is_written_as_it_is_with_its_inline_comment(tmp_path):
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    example.write_text("A=1\nSHARE=0.40     # at most 40%\n", encoding="utf-8")
    env.write_text("A=1\n", encoding="utf-8")
    assert env_sync.names_and_values(example)["SHARE"] == "0.40"                    # compared as the code reads it
    assert env_sync._same(0.4, "0.40")
    env_sync.apply(env, [("SHARE", "0.40")], (), example)
    assert env.read_text(encoding="utf-8") == "A=1\nSHARE=0.40     # at most 40%\n"


def test_a_set_or_a_lowercased_list_compares_as_the_code_reads_it():
    assert env_sync._same(frozenset({"facebook", "youtube", "instagram"}), "facebook,instagram,youtube")
    assert env_sync._same(["mon:f1", "fri:f2"], "mon:F1,fri:F2")
    assert not env_sync._same(["tue", "wed"], "tue,wed,thu")
    assert env_sync.shown(["mon", "tue"]) == "mon,tue" and env_sync.shown(30.0) == 30.0


def test_include_changes_takes_only_the_named_settings(tmp_path, monkeypatch, capsys):
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_text("A=1\n", encoding="utf-8")
    example.write_text("A=1\nCAP=10\nMODEL=big\n", encoding="utf-8")
    now = {"A": 1, "CAP": 0.0, "MODEL": "small"}
    monkeypatch.setattr(env_sync.plan, "__defaults__", (lambda name: now.get(name, env_sync.UNKNOWN),))
    monkeypatch.setattr(env_sync, "running_value", lambda name: now.get(name, env_sync.UNKNOWN))
    env_sync.main(["--env", str(env), "--example", str(example), "--apply", "--include-changes", "MODEL", "NOPE"])
    assert env.read_text(encoding="utf-8") == "A=1\nMODEL=big\n"                    # the cap is left as it runs
    out = capsys.readouterr().out
    assert "NOPE is not among the settings whose template value differs" in out
    assert "Restart to apply MODEL: settings are read when the pipeline starts." in out
