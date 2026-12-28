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

import contextlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from src import env_sync

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = (ROOT / ".env.example").read_text(encoding="utf-8")
ALL_DAYS = "mon,tue,wed,thu,fri,sat,sun"
# The settings rc87 made active template lines (each at the code's default but FACEBOOK_CAROUSEL_DAYS, a decided value)
ACTIVATED = [
    "FACEBOOK_CAROUSEL_DAYS", "OPENAI_MODEL", "CALLOUTS_ENABLED", "BACKUP_ENABLED", "BACKUP_TRANSPORT",
    "ONEDRIVE_SCOPE",
    "ONEDRIVE_BACKUP_PATH", "BACKUP_SYNC_FOLDER_FALLBACK", "BACKUP_DATABASE_KEEP", "BACKUP_SNAPSHOT_KEEP",
    "RENDER_ENCODING_SLOTS", "PICTURE_CASCADE", "DETAIL_CROP_MIN_WIDTH",
    "IMAGE_GEN_MODEL", "IMAGE_GEN_API",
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
    assert "NOPE is not a missing setting of the template: nothing taken for it." in out
    assert "Restart to apply MODEL: settings are read when the pipeline starts." in out


# ------------------------------------------------------------------ review R1: .env keeps its own access rules

# Each test checks the branch of the platform it runs on (tests/test_qf75_windows_paths.py's convention): Windows
# keeps .env's DACL (kernel32 ReplaceFileW, a temporary file given .env's DACL), POSIX its mode bits (a temporary file
# and a backup chmod-ed to .env's mode, then os.replace), so the Linux shards and the windows-latest job each prove
# their own branch, and nothing skips. On POSIX, writing .env is the folder's write bit (a rename), as deleting is.

def _icacls(*args: str) -> str:
    return subprocess.run(["icacls", *args], capture_output=True, text=True, check=True).stdout


def _ordinary_account() -> None:
    """Mode bits refuse an ordinary account only: root writes through a read-only folder. CI's Linux runner and
    production's accounts are ordinary; a run as root fails here instead of proving nothing."""
    assert os.geteuid() != 0, "run the suite as an ordinary account: mode bits do not refuse root"


@contextlib.contextmanager
def _read_only(folder: Path):
    """POSIX: `folder` this account may read but not write (r-x), as production's pipeline account reads the app
    folder: no file can be made, renamed or deleted in it. Its mode restored after."""
    _ordinary_account()
    os.chmod(folder, 0o500)
    try:
        yield
    finally:
        os.chmod(folder, 0o700)


def test_a_deny_entry_on_env_survives_apply_and_the_backup_carries_it(tmp_path):
    """Production's .env denies the release deployer read (play 54). os.replace of a new file dropped that entry and
    the backup, a new file, never had it (review R1). Guests stand in for the deployer's account; made-up files.
    POSIX: the same refusal is .env's mode (others may not read it, its group may); the new .env and the backup carry
    it."""
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes(b"A=1\r\n")
    example.write_bytes(b"A=1\nB=2\n")
    if sys.platform == "win32":
        _icacls(str(env), "/deny", "*S-1-5-32-546:(R)")
    else:
        os.chmod(env, 0o640)
    backup = env_sync.apply(env, [("B", "2")], (), example)
    assert env.read_bytes() == b"A=1\r\nB=2\r\n"
    assert backup.read_bytes() == b"A=1\r\n"
    for path in (env, backup):
        if sys.platform == "win32":
            assert "Guests:(DENY)(R)" in _icacls(str(path)), path.name
        else:
            assert path.stat().st_mode & 0o777 == 0o640, path.name
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([".env", ".env.example", backup.name])


def test_an_env_this_account_may_not_write_is_left_as_it_was_with_no_file_beside_it(tmp_path):
    """.env refuses this account writing while the folder lets it create files: the start says nothing was changed,
    and nothing was (no backup, no temporary file left, at this start or the next).
    POSIX: .env is read-only (0o400) in a folder this account may not write (production's ReadAndExecute), the only
    way POSIX refuses replacing it."""
    import getpass
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    example.write_bytes(TEMPLATE.encode("utf-8"))
    before = b"SCRIPT_ENGINE=free\r\nCAROUSEL_DAYS=mon,tue,wed,thu,fri,sat,sun\r\n"
    env.write_bytes(before)
    user = getpass.getuser()
    if sys.platform == "win32":
        _icacls(str(env), "/deny", f"{user}:(WD,AD,DE)")
        refused = contextlib.nullcontext()
    else:
        os.chmod(env, 0o400)
        refused = _read_only(tmp_path)
    try:
        with refused:
            with pytest.raises(PermissionError):
                env_sync.apply(env, [("FONT_NAME", "Anton")], (), example)
            assert sorted(p.name for p in tmp_path.iterdir()) == [".env", ".env.example"]
            for _ in range(2):
                note = env_sync.sync_on_start(env, example)
                assert "This account cannot write .env, so nothing was changed" in note
                assert sorted(p.name for p in tmp_path.iterdir()) == [".env", ".env.example"]
    finally:
        if sys.platform == "win32":
            subprocess.run(["icacls", str(env), "/remove:d", user], capture_output=True, check=False)
    assert env.read_bytes() == before


def _removed_modes(monkeypatch) -> list[tuple[str, int]]:
    """POSIX: each file deleted beside .env, with its mode at that moment."""
    seen, real = [], os.remove

    def watched(path, *a, **k):
        p = Path(path)
        if p.name.startswith(".env.") and p.exists():
            seen.append((p.name, p.stat().st_mode & 0o777))
        return real(path, *a, **k)
    monkeypatch.setattr(os, "remove", watched)
    return seen


def test_a_refused_env_leaves_no_file_where_the_folder_grants_no_delete_child(tmp_path, monkeypatch):
    """CI on the rc87 integration (Windows runner only): the folder granted this account Modify, as the runner's
    temporary folder does (no FILE_DELETE_CHILD), so a temporary file given .env's DACL (this account denied DELETE)
    could be deleted by no one but its creator's own open handle, and was left beside .env. The temporary file is
    created holding DELETE, and deleted through that handle whatever DACL it was given.
    POSIX: the temporary file and the backup take .env's mode (0o400: this account may not write them), and the
    replace is refused (os.replace, as a full disk or a lost mount refuses it): both are deleted all the same, the
    start says nothing was changed, and nothing was."""
    import getpass
    user = getpass.getuser()
    folder = tmp_path / "app"
    folder.mkdir()
    env, example = folder / ".env", folder / ".env.example"
    example.write_bytes(TEMPLATE.encode("utf-8"))
    before = b"SCRIPT_ENGINE=free\r\n"
    env.write_bytes(before)
    if sys.platform == "win32":
        _icacls(str(folder), "/inheritance:r", "/grant:r", f"{user}:(OI)(CI)M")   # the runner's grant: no DC
        _icacls(str(env), "/deny", f"{user}:(WD,AD,DE)")
    else:
        os.chmod(env, 0o400)

        def refuse(*_args):
            raise PermissionError(13, "refused")
        monkeypatch.setattr(env_sync.os, "replace", refuse)
        removed = _removed_modes(monkeypatch)
    try:
        with pytest.raises(PermissionError) as raised:
            env_sync.apply(env, [("FONT_NAME", "Anton")], (), example)
        assert getattr(raised.value, "left", []) == []
        assert sorted(p.name for p in folder.iterdir()) == [".env", ".env.example"]
        if sys.platform != "win32":
            assert sorted(mode for _, mode in removed) == [0o400, 0o400]          # the backup and the temporary file
            assert ".env.reconcile-tmp" in [name for name, _ in removed]
        note = env_sync.sync_on_start(env, example)
        assert "This account cannot write .env, so nothing was changed" in note
        assert sorted(p.name for p in folder.iterdir()) == [".env", ".env.example"]
    finally:
        if sys.platform == "win32":
            for p in folder.iterdir():   # this account owns them: its deny entries lifted so the folder can be removed
                subprocess.run(["icacls", str(p), "/remove:d", user], capture_output=True, check=False)
            subprocess.run(["icacls", str(folder), "/reset", "/T"], capture_output=True, check=False)
    assert env.read_bytes() == before


def _aces(path: Path) -> list[str]:
    """Windows: the access entries icacls lists for `path` (account:(rights)), the path itself left out."""
    lines = [ln.strip() for ln in _icacls(str(path)).splitlines() if ln.strip()][:-1]   # less "Successfully ..."
    return [lines[0][len(str(path)):].strip(), *lines[1:]]


def test_env_and_its_backup_keep_the_files_mode(tmp_path):
    """.env readable and writable by its owner alone (0o600) stays so, and so is its backup. Windows: the same
    owner-only rule is a DACL with no inherited entries and one entry, this account's; the new .env and the backup
    carry exactly that."""
    import getpass
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes(b"A=1\n")
    example.write_bytes(b"A=1\nB=2\n")
    if sys.platform == "win32":
        _icacls(str(env), "/inheritance:r", "/grant:r", f"{getpass.getuser()}:(F)")
        owner_only = _aces(env)
        assert len(owner_only) == 1 and owner_only[0].endswith(f"{getpass.getuser()}:(F)"), owner_only
    else:
        os.chmod(env, 0o600)
    backup = env_sync.apply(env, [("B", "2")], (), example)
    assert env.read_bytes() == b"A=1\nB=2\n"
    if sys.platform == "win32":
        assert (_aces(env), _aces(backup)) == (owner_only, owner_only)
    else:
        assert (env.stat().st_mode & 0o777, backup.stat().st_mode & 0o777) == (0o600, 0o600)


def test_a_failing_replace_leaves_env_as_it_was_and_no_file_beside_it(tmp_path, monkeypatch):
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes(b"A=1\n")
    example.write_bytes(b"A=1\nB=2\n")

    def refuse(*_args):
        raise PermissionError(13, "refused")
    if os.name == "nt":
        def half(path, tmp, data, backup):   # the temporary file is written, then the replace is refused
            tmp.write_bytes(data)
            refuse()
        monkeypatch.setattr(env_sync, "_windows_replace", half)
    else:
        monkeypatch.setattr(env_sync.os, "replace", refuse)
    with pytest.raises(PermissionError):
        env_sync.apply(env, [("B", "2")], (), example)
    assert env.read_bytes() == b"A=1\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == [".env", ".env.example"]


# ------------------------------------------------------------------ review R2: a DACL is never widened

def _cleanup_watch(monkeypatch) -> list[tuple[str, bytes, str]]:
    """Each attempt to delete a file beside .env, as the module made it: (name, content, its access rules)."""
    seen, real = [], os.remove

    def watched(path, *a, **k):
        p = Path(path)
        if p.name.startswith(".env.") and p.exists():
            try:
                content = p.read_bytes()
            except OSError:
                content = b"<unreadable>"
            seen.append((p.name, content, _icacls(str(p))))
        return real(path, *a, **k)
    monkeypatch.setattr(os, "remove", watched)
    return seen


def _no_wide_dacl(folder: Path, seen) -> None:
    for name, _, acl in seen:
        assert "No permissions are set" not in acl and "Everyone:(F)" not in acl, name
    for f in folder.iterdir():
        acl = _icacls(str(f))
        assert "No permissions are set" not in acl and "Everyone:(F)" not in acl, f.name


def test_a_file_this_account_may_write_but_not_delete_never_receives_the_data(tmp_path, monkeypatch):
    """R2, reviewer case 1: .env lets this account read and write but not delete, and the folder denies it
    delete-child. Round 1 wrote the whole new .env into the temporary file, then, refused its delete, gave it a NULL
    DACL (every account full control). Now delete access is proved on the empty file first: nothing is written, and
    (rc87 integration) the file is deleted, empty and with .env's own rules, through the handle that created it.
    POSIX: .env is writable (0o600) but the folder is not (deleting, like making, a file is the folder's write bit):
    no file is made, so none receives a byte, and nothing is left."""
    import getpass
    user = getpass.getuser()
    folder = tmp_path / "f"
    folder.mkdir()
    env, example = folder / ".env", folder / ".env.example"
    env.write_bytes(b"MADE_UP_SECRET_KEY=not-a-real-secret\r\nA=1\r\n")
    example.write_bytes(b"A=1\nB=2\n")
    if sys.platform != "win32":
        os.chmod(env, 0o600)
        made = []
        real_open = os.open
        monkeypatch.setattr(os, "open", lambda path, flags, *a: made.append((Path(path).name, flags)) or
                            real_open(path, flags, *a))
        with _read_only(folder):
            with pytest.raises(PermissionError) as raised:
                env_sync.apply(env, [("B", "2")], (), example)
            assert raised.value.left == []
            assert sorted(p.name for p in folder.iterdir()) == [".env", ".env.example"]
        assert [name for name, flags in made if flags & os.O_CREAT] == [made[0][0]]   # one attempt, refused
        assert made[0][0].startswith(".env.reconcile-")
        assert env.read_bytes() == b"MADE_UP_SECRET_KEY=not-a-real-secret\r\nA=1\r\n"
        return
    _icacls(str(env), "/inheritance:r", "/grant:r", f"{user}:(R,W)")
    _icacls(str(folder), "/deny", f"{user}:(DC)")
    seen = _cleanup_watch(monkeypatch)
    deleted = _handle_deletes(monkeypatch)
    try:
        with pytest.raises(PermissionError) as raised:
            env_sync.apply(env, [("B", "2")], (), example)
        assert all(content == b"" for _, content, _ in seen), seen
        _no_wide_dacl(folder, seen)
        assert [(name, size) for name, size, _ in deleted] == [(".env.reconcile-tmp", 0)]
        assert f"{user}:(R,W)" in deleted[0][2] and "No permissions are set" not in deleted[0][2]
        assert raised.value.left == []
        assert sorted(p.name for p in folder.iterdir()) == [".env", ".env.example"]
        assert env.read_bytes() == b"MADE_UP_SECRET_KEY=not-a-real-secret\r\nA=1\r\n"
    finally:
        subprocess.run(["icacls", str(folder), "/remove:d", user], capture_output=True, check=False)
        for f in folder.iterdir():
            subprocess.run(["icacls", str(f), "/grant", f"{user}:F"], capture_output=True, check=False)


def _handle_deletes(monkeypatch) -> list[tuple[str, int, str]]:
    """Each file deleted through a handle (SetFileInformationByHandle, FileDispositionInfo) as it was at that moment:
    (name, size, its access rules)."""
    real, seen = env_sync._win32, []

    def patched():
        ctypes, wintypes, kernel32, advapi32 = real()

        class Kernel32:
            def __getattr__(self, name):
                return getattr(kernel32, name)

            def SetFileInformationByHandle(self, handle, cls, info, size):
                name = ctypes.create_unicode_buffer(1024)
                kernel32.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD,
                                                               wintypes.DWORD]
                kernel32.GetFinalPathNameByHandleW(handle, name, 1024, 0)
                path = Path(name.value.removeprefix("\\\\?\\"))
                seen.append((path.name, path.stat().st_size, _icacls(str(path))))
                return kernel32.SetFileInformationByHandle(handle, cls, info, size)
        return ctypes, wintypes, Kernel32(), advapi32
    monkeypatch.setattr(env_sync, "_win32", patched)
    return seen


def _scanner(monkeypatch, times: int) -> list:
    """Another program (a virus scanner, the indexer) opens the new file as ReplaceFileW is called, `times` times;
    its handles stay open until the test closes them."""
    real, handles = env_sync._win32, []

    def patched():
        ctypes, wintypes, kernel32, advapi32 = real()

        class Kernel32:
            def __getattr__(self, name):
                return getattr(kernel32, name)

            def ReplaceFileW(self, replaced, replacement, backup, *rest):
                if len(handles) < times:
                    handles.append(open(replacement, "rb"))
                elif handles and not handles[-1].closed:
                    for h in handles:
                        h.close()
                return kernel32.ReplaceFileW(replaced, replacement, backup, *rest)
        return ctypes, wintypes, Kernel32(), advapi32
    monkeypatch.setattr(env_sync, "_win32", patched)
    monkeypatch.setattr(env_sync, "REPLACE_WAITS", (0.01, 0.02, 0.05, 0.1), raising=False)
    return handles


def _posix_reader(monkeypatch) -> list:
    """POSIX: another program (a scanner, an editor) opens the new file as os.replace is called; its handles stay
    open until the test closes them. POSIX has no sharing violation: the rename goes through under the reader."""
    real, handles = os.replace, []

    def replace(src, dst, *a, **k):
        if Path(src).name == ".env.reconcile-tmp":
            handles.append(open(src, "rb"))
        return real(src, dst, *a, **k)
    monkeypatch.setattr(env_sync.os, "replace", replace)
    return handles


def test_a_file_another_program_holds_is_emptied_kept_with_envs_rules_and_said_as_held(tmp_path, monkeypatch):
    """R2, reviewer case 2: a reader holding the new file made ReplaceFileW and the delete fail with a sharing
    violation; round 1 then gave it a NULL DACL and left it, the whole .env in it, readable by any account; the bot
    said "cannot write .env". Now: tried again, then emptied, kept with .env's rules, named; the bot says held.
    POSIX: a reader holding the new file does not stop the rename, so the start writes it and says so (never held,
    never refused), the file the reader holds is .env itself with .env's mode, and nothing is left beside it."""
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    before = b"MADE_UP_SECRET_KEY=not-a-real-secret\r\nA=1\r\n"
    env.write_bytes(before)
    example.write_bytes(b"A=1\nB=2\n")
    monkeypatch.setattr(env_sync.plan, "__defaults__", (lambda name: {"A": "1", "B": "2"}.get(name),))
    if sys.platform != "win32":
        os.chmod(env, 0o640)
        handles = _posix_reader(monkeypatch)
        try:
            note = env_sync.sync_on_start(env, example)
            assert "<b>Added to .env</b> (1)" in note
            assert "Another program held the file" not in note and "cannot write .env" not in note
            assert "Left beside .env" not in note
            assert env.read_bytes() == before + b"B=2\r\n"
            assert len(handles) == 1 and handles[0].read() == env.read_bytes()   # the reader holds .env itself
            assert env.stat().st_mode & 0o777 == 0o640
            names = sorted(p.name for p in tmp_path.iterdir())
            assert names[:2] == [".env", ".env.example"] and len(names) == 3 and names[2].endswith(".bak")
            assert (tmp_path / names[2]).read_bytes() == before
        finally:
            for h in handles:
                h.close()
        return
    _icacls(str(env), "/deny", "*S-1-5-32-546:(R)")
    seen = _cleanup_watch(monkeypatch)
    handles = _scanner(monkeypatch, times=99)
    try:
        with pytest.raises(OSError) as raised:
            env_sync.apply(env, [("B", "2")], (), example)
        assert all(content == b"" for _, content, _ in seen), seen
        _no_wide_dacl(tmp_path, seen)
        assert (tmp_path / ".env.reconcile-tmp").read_bytes() == b""
        assert "Guests:(DENY)(R)" in _icacls(str(tmp_path / ".env.reconcile-tmp"))
        assert raised.value.winerror == 32 and env_sync.sharing_violation(raised.value)
        assert raised.value.left == [".env.reconcile-tmp"]
        assert len(handles) > 1   # tried again
        note = env_sync.sync_on_start(env, example)
        assert "Another program held the file, so nothing was changed; try again" in note
        assert "cannot write .env" not in note
        assert "<code>.env.reconcile-tmp</code>" in note
    finally:
        for h in handles:
            h.close()
    assert env.read_bytes() == before


def test_a_file_held_for_a_moment_is_written_at_a_later_try(tmp_path, monkeypatch):
    """Windows: a scanner holding the new file for two tries; the third writes it. POSIX: a reader holding it does
    not delay the rename, which is the first and only try."""
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes(b"A=1\r\n")
    example.write_bytes(b"A=1\nB=2\n")
    handles = _scanner(monkeypatch, times=2) if sys.platform == "win32" else _posix_reader(monkeypatch)
    backup = env_sync.apply(env, [("B", "2")], (), example)
    assert env.read_bytes() == b"A=1\r\nB=2\r\n" and backup.read_bytes() == b"A=1\r\n"
    if sys.platform == "win32":
        assert len(handles) == 2 and all(h.closed for h in handles)
    else:
        assert len(handles) == 1 and handles[0].read() == b"A=1\r\nB=2\r\n"
        handles[0].close()
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([".env", ".env.example", backup.name])


def test_the_command_says_a_held_file_is_to_be_tried_again(tmp_path, monkeypatch, capsys):
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes(b"A=1\n")
    example.write_bytes(b"A=1\nB=2\n")
    monkeypatch.setattr(env_sync.plan, "__defaults__", (lambda name: {"A": "1", "B": "2"}.get(name),))

    def held(*_args):
        e = PermissionError(13, "The process cannot access the file")
        e.winerror, e.left = 32, []
        raise e
    monkeypatch.setattr(env_sync, "replace_keeping_access", held)
    assert env_sync.main(["--apply", "--env", str(env), "--example", str(example)]) == 1
    out = capsys.readouterr().out
    assert "Another program held the file; try again. .env was not changed." in out
    assert "cannot write" not in out


def test_a_temporary_file_already_beside_env_is_emptied_and_deleted_never_written_into(tmp_path, monkeypatch):
    """Re-review (2): a `.env.reconcile-tmp` already there (left by a crash, or made first by another account, which
    keeps owner rights over its DACL) was opened and written into. Now it is emptied and deleted through the
    clean-up, and a new file is created exclusively for the data."""
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes(b"A=1\r\n")
    example.write_bytes(b"A=1\nB=2\n")
    stale = tmp_path / ".env.reconcile-tmp"
    stale.write_bytes(b"PLANTED=made-up\n")
    held = tmp_path.parent / f"{tmp_path.name}-held"
    os.link(stale, held)   # its number stays taken: Linux gave it to the new file otherwise (CI, 28 December 2026)
    planted = os.stat(stale).st_ino
    seen = []
    real = env_sync._discard
    monkeypatch.setattr(env_sync, "_discard", lambda p: seen.append(p.name) or real(p))
    backup = env_sync.apply(env, [("B", "2")], (), example)
    assert env.read_bytes() == b"A=1\r\nB=2\r\n" and backup.read_bytes() == b"A=1\r\n"
    assert os.stat(env).st_ino != planted          # the data went into a file of its own making
    assert b"B=2" not in held.read_bytes()
    held.unlink()
    assert seen == [".env.reconcile-tmp"]
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([".env", ".env.example", backup.name])


def test_a_temporary_file_beside_env_that_cannot_be_deleted_stops_the_write_before_any_data(tmp_path):
    """A `.env.reconcile-tmp` already there that this account cannot delete: nothing is written, it is named.
    Windows: it denies this account writing and deleting, the folder delete-child. POSIX: the folder is read-only (a
    file in it cannot be deleted); the stale file, writable, is emptied of what it held."""
    import getpass
    user = getpass.getuser()
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_bytes(b"A=1\r\n")
    example.write_bytes(b"A=1\nB=2\n")
    stale = tmp_path / ".env.reconcile-tmp"
    if sys.platform != "win32":
        stale.write_bytes(b"PLANTED=made-up\n")
        os.chmod(stale, 0o600)
        with _read_only(tmp_path):
            with pytest.raises(OSError) as raised:
                env_sync.apply(env, [("B", "2")], (), example)
        assert raised.value.left == [".env.reconcile-tmp"]
        assert stale.read_bytes() == b"" and env.read_bytes() == b"A=1\r\n"
        assert sorted(p.name for p in tmp_path.iterdir()) == [".env", ".env.example", ".env.reconcile-tmp"]
        return
    stale.write_bytes(b"")
    _icacls(str(stale), "/deny", f"{user}:(WD,AD,DE)")
    _icacls(str(tmp_path), "/deny", f"{user}:(DC)")
    try:
        with pytest.raises(OSError) as raised:
            env_sync.apply(env, [("B", "2")], (), example)
        assert raised.value.left == [".env.reconcile-tmp"]
        assert stale.read_bytes() == b"" and env.read_bytes() == b"A=1\r\n"
    finally:
        subprocess.run(["icacls", str(tmp_path), "/remove:d", user], capture_output=True, check=False)
        subprocess.run(["icacls", str(stale), "/remove:d", user], capture_output=True, check=False)


# ------------------------------------------------------------------ review advisories

def test_a_setting_that_followed_another_says_it_no_longer_does_once_written(tmp_path, monkeypatch):
    """A1: on development FACEBOOK_CAROUSEL_DAYS=tue,wed,thu changes nothing today, but written down it no longer
    follows CAROUSEL_DAYS: the message says so."""
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_text("CAROUSEL_DAYS=tue,wed,thu\n", encoding="utf-8")
    example.write_text("CAROUSEL_DAYS=tue,wed,thu\nFACEBOOK_CAROUSEL_DAYS=tue,wed,thu\n", encoding="utf-8")
    monkeypatch.setattr(env_sync.plan, "__defaults__", (lambda name: ["tue", "wed", "thu"],))
    note = env_sync.sync_on_start(env, example)
    assert ("FACEBOOK_CAROUSEL_DAYS now has a value of its own: it no longer follows CAROUSEL_DAYS, so change it too "
            "when you change CAROUSEL_DAYS.") in note


def test_a_message_over_the_bots_limit_is_shortened_not_cut(tmp_path, monkeypatch):
    """A4: the bot cuts a message at 4,000 characters; the settings message lists long groups by name, then the
    first names, so its end (Yours to decide, the commands) is never lost."""
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_text("A=1\n", encoding="utf-8")
    example.write_text("A=1\n" + "".join(f"MADE_UP_SETTING_NUMBER_{i}=value-{i}\n" for i in range(300))
                       + "CAP=10\n", encoding="utf-8")
    monkeypatch.setattr(env_sync.plan, "__defaults__",
                        (lambda name: 0.0 if name == "CAP" else f"value-{name.rsplit('_', 1)[-1]}",))
    note = env_sync.sync_on_start(env, example)
    assert len(note) <= env_sync.MESSAGE_LIMIT
    assert "<b>Added to .env</b> (300)" in note and "and 280 more" in note
    assert note.endswith("(docs/deployment.md, \"Changing a setting\").")
    assert "MADE_UP_SETTING_NUMBER_299=value-299" in env.read_text(encoding="utf-8")   # all of them written


def test_a_named_setting_that_already_matches_is_said_to_be_written(tmp_path, monkeypatch, capsys):
    """A3: --include-changes NAME for a setting that matches what runs now: --apply writes it in anyway."""
    env, example = tmp_path / ".env", tmp_path / ".env.example"
    env.write_text("A=1\n", encoding="utf-8")
    example.write_text("A=1\nSAME=1\n", encoding="utf-8")
    monkeypatch.setattr(env_sync.plan, "__defaults__", (lambda name: 1,))
    env_sync.main(["--env", str(env), "--example", str(example), "--apply", "--include-changes", "SAME"])
    assert "SAME already matches what runs now: --apply writes it in with the others." in capsys.readouterr().out
    assert env.read_text(encoding="utf-8") == "A=1\nSAME=1\n"


def _heading(line: str) -> bool:
    """A group's title rather than an explanation: two or more words, each capitalised, no closing punctuation."""
    words = line.lstrip("# ").split()
    return (len(words) >= 2 and not re.search(r"[.:;,)]$", line)
            and all(w[0].isupper() or not w[0].isalpha() for w in words))


def test_a_groups_heading_is_never_written_as_part_of_a_settings_comment():
    """A6: "# Visual Design & Typography" above FONT_NAME was copied as FONT_NAME's comment. The template marks
    group headings "# --- ... ---", which end a comment block."""
    found = [(k, c) for k, (_, comments) in env_sync.template_entries(ROOT / ".env.example").items()
             for c in comments if _heading(c) or env_sync.RULE.match(c)]
    assert not found, found
    assert env_sync.template_entries(ROOT / ".env.example")["FONT_NAME"][1] == []
