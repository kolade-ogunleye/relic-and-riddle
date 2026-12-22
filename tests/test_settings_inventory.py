"""Every setting lives in one place: read once in src/config.py, documented in .env.example.

COMMONS_CONTACT was read in commons.py before .env was loaded and came out empty (2026-10-23), and three
of today's settings were missing from .env.example. This keeps both from drifting again.

The scan once matched only a literal os.getenv("X") / os.environ.get("X"), so a helper (_env("X") in
src/youtube_analytics.py) and a name held in a constant (os.environ.get(DEPLOY_REQUEST_ENV)) went unseen
(project review 2026-11-05, QF-51). It now also reads _env(...) and os.environ[...], resolves a module
constant to the name it holds, and refuses a read it cannot name.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_ARG = r'''\s*(?:"([A-Z0-9_]+)"|'([A-Z0-9_]+)'|([A-Za-z_][A-Za-z0-9_.]*))'''
# _positive_minutes("X", ...): src/config.py's reader of a minutes setting (RUN_DEADLINE_*), as scripts/release_check.py
READ = re.compile(r"(?:\bos\.getenv|\bos\.environ\.get|(?<![\w.])_env|\b_positive_minutes)\(" + _ARG)
# A subscript read; an assignment (os.environ["X"] = ...) sets the variable and is not a read.
SUBSCRIPT = re.compile(r"\bos\.environ\[" + _ARG + r"\s*\](?!\s*=(?!=))")
CONSTANT = re.compile(r'''^\s*([A-Z_][A-Z0-9_]*)\s*=\s*["']([A-Z0-9_]+)["']''', re.MULTILINE)
# Set by the production launcher in the process environment, never in .env: read where they are used,
# documented in .env.example's launcher block.
LAUNCHER_SET = {"RELIC_APP_ROOT", "RELIC_DEPLOY_REQUEST", "RELIC_DEPLOY_STATUS", "RELIC_RELEASE_RECEIPT",
                "RELIC_STOP_RECEIPT"}


def reads_in(text: str) -> tuple[set, set]:
    """(names this source reads from the environment, reads whose name it cannot tell)."""
    constants = dict(CONSTANT.findall(text))
    names, unresolved = set(), set()
    for match in [*READ.finditer(text), *SUBSCRIPT.finditer(text)]:
        double, single, ident = match.groups()
        if double or single:
            names.add(double or single)
        elif ident in constants:
            names.add(constants[ident])
        else:
            unresolved.add(match.group(0))
    return names, unresolved


def _sources() -> list[Path]:
    return sorted(p for p in (ROOT / "src").rglob("*.py") if "__pycache__" not in p.parts) + [ROOT / "main.py"]


def _reads():
    found = {}
    for f in _sources():
        for key in reads_in(f.read_text(encoding="utf-8"))[0]:
            found.setdefault(key, set()).add(f.name)
    return found


def test_settings_are_read_only_in_config():
    outside = {k: sorted(v - {"config.py"}) for k, v in _reads().items()
               if v - {"config.py"} and k not in LAUNCHER_SET}
    assert not outside, f"Read these in src/config.py instead: {outside}"


def test_every_environment_read_names_its_setting():
    dynamic = {f.name: sorted(u) for f in _sources() if f.name != "config.py"
               for u in [reads_in(f.read_text(encoding="utf-8"))[1]] if u}
    assert not dynamic, f"Read a named setting in src/config.py instead: {dynamic}"


def test_every_setting_is_documented_in_the_env_example():
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    missing = sorted(k for k in set(_reads()) if not re.search(rf"\b{k}\b", example))
    assert not missing, f"Document these in .env.example: {missing}"


def test_launcher_set_names_are_read_and_set_by_a_launcher():
    reads = _reads()
    assert LAUNCHER_SET <= set(reads), f"No longer read, drop from LAUNCHER_SET: {sorted(LAUNCHER_SET - set(reads))}"
    launchers = ((ROOT / "deployment/windows/runtime/Start-ContentVmWorkload.ps1").read_text(encoding="utf-8")
                 + (ROOT / "src/service_runtime.py").read_text(encoding="utf-8"))
    unset = sorted(k for k in LAUNCHER_SET if not re.search(rf"(\$env:{k}\s*=|os\.environ\[\"{k}\"\]\s*=)", launchers))
    assert not unset, f"Not set by a launcher, so a real setting: {unset}"


# rc87 (operator, 21 Dec: "add new parameters logically in .env.example ... and mirror it in .env for dev and prod"):
# the settings check (src/env_sync.py) mirrors only ACTIVE template lines, so a setting the template showed only
# commented out (FACEBOOK_CAROUSEL_DAYS and 52 other settings before rc87, besides two credentials) was never
# mirrored nor offered. Every setting the code reads is now an active line of the template, a credential (the log
# masker's list: never filled from the template), or one of these, each with the reason it has no line an
# environment could take as is.
NOT_ACTIVE = {
    **{name: "set by a launcher in the process environment, never in .env" for name in LAUNCHER_SET},
    "RELIC_WORKER_ATTEMPT": "set by the run supervisor in its worker's environment, never in .env",
    "RELIC_IGNORE_ENV_FILE": "set only by a test session; a line for it in .env is never taken",
    "RELIC_ENVIRONMENT": "production's launcher sets production (src/service_runtime.py) and development runs "
                         "without it: no one line is right for both, and a wrong one changes the signing and "
                         "backup rules",
    "ONEDRIVE_CLIENT_ID": "the OneDrive app registration's id, set only where the API transport is enrolled "
                          "(docs/backup.md); it has no default to write",
    "BEAT_IMAGES_ALLOW_SHARE_ALIKE": "the old name of IMAGES_ALLOW_SHARE_ALIKE, read only when that is unset "
                                     "(src/env_sync.ALIASES)",
    **{name: "a path whose default is this machine's own (the app root or the profile), so no one line is the "
             "default everywhere" for name in ("REALESRGAN_BIN", "BACKUP_ONEDRIVE_DIR", "BACKUP_SPOOL_DIR",
                                               "BACKUP_KEY_FILE", "ONEDRIVE_TOKEN_CACHE", "BACKUP_STATUS_FILE")},
    **{f"TELEGRAM_TOPIC_{topic}": "the forum topic id in one Telegram group; the code's defaults are one group's, "
                                  "and each environment's bot has its own"
       for topic in ("STUDIO", "NEEDS", "REVIEWS", "RUNS", "INFO")},
    **{name: "a measurement switch the review board's and builders' evidence processes set; a running environment "
             "leaves it unset" for name in ("RR_PLATE_FORM", "RR_CAPTION_REEL_MEASURE", "PHOTO_LOAD_MEMO_MB")},
}
COMMENTED = re.compile(r"^#\s*([A-Z][A-Z0-9_]*)=", re.MULTILINE)


def _template():
    from src import env_sync
    return env_sync, env_sync.names_and_values(ROOT / ".env.example")


def _credentials() -> set:
    """The credentials by their explicit list (the log masker's), not by a name's ending: a setting called *_URL
    or *_ID that is not a credential must not pass the guard for its name (rc87 review A5)."""
    from src.ops import SecretMasker
    return set(SecretMasker.SECRET_NAMES)


def _only_commented(reads, active) -> list:
    return sorted(k for k in reads if k not in active and k not in _credentials() and k not in NOT_ACTIVE)


def test_a_setting_named_like_a_credential_is_not_exempt_for_its_name():
    assert _only_commented({"MADE_UP_STATUS_URL", "MADE_UP_GROUP_ID", "FLICKR_API_KEY"}, {}) == [
        "MADE_UP_GROUP_ID", "MADE_UP_STATUS_URL"]


def test_every_setting_the_code_reads_is_an_active_template_line_a_credential_or_listed_with_its_reason():
    _, active = _template()
    only_commented = _only_commented(_reads(), active)
    assert not only_commented, (f"Write these as active lines of .env.example, at the code's default (the settings "
                                f"check then mirrors them), or list them in NOT_ACTIVE with the reason: "
                                f"{only_commented}")
    listed_but_active = sorted(set(NOT_ACTIVE) & set(active))
    assert not listed_but_active, f"Active in the template now: drop from NOT_ACTIVE: {listed_but_active}"
    stale = sorted(set(NOT_ACTIVE) - set(_reads()))
    assert not stale, f"No longer read by the code: drop from NOT_ACTIVE: {stale}"


def test_every_setting_the_template_names_is_one_the_code_reads():
    """The other way round: a template line, active or commented out, for a setting the code no longer reads
    (RR_CAPTION_WORD_ALONE stayed after captype c8 removed it) tells an operator to set something that does nothing."""
    _, active = _template()
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    named = set(active) | set(COMMENTED.findall(example))
    unread = sorted(named - set(_reads()))
    assert not unread, f"The code does not read these: delete their lines from .env.example: {unread}"
