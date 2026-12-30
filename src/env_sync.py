"""Keeps an environment's .env up to date with .env.example, without showing a secret (operator, 2026-10-27).

The daemon runs sync_on_start() each time it starts (so after every release install); the command line is
scripts/env_reconcile.py.

Run it on the machine whose .env it checks (each environment keeps its own .env; dev's is never copied):

    python scripts/env_reconcile.py            # report only: what is missing, by name
    python scripts/env_reconcile.py --apply    # add the missing non-secret settings, after a backup
    python scripts/env_reconcile.py --apply --include-changes NAME   # also take the template's value of NAME
    python scripts/env_reconcile.py --names    # names only: missing, unknown, written twice (changes nothing)

What it does:
  - compares the setting NAMES in .env with those in .env.example (the release's template);
  - never prints a value from .env, nor a part of one, its length or a line of the file: only names, counts,
    line numbers and the template's own (public) values. A name is taken from .env only by setting_lines(): a line
    of the form NAME=value whose name is all of [A-Z][A-Z0-9_]*. Every other line is counted and never shown;
  - --apply backs .env up (.env.reconcile-<UTC>.bak beside it), then writes in each missing non-secret setting
    whose template value is what this environment already runs with (the code's default, since it is not set):
    nothing changes behaviour. Each goes where the template has it, with the template's comment above it: after
    the nearest setting before it in the template that .env already has (or right after a commented-out line of
    its own name), and only when .env has none of those, at the end under a dated comment. It never changes,
    moves or removes an existing line, and keeps the file's line endings (CRLF or LF) as found;
  - a missing setting whose template value differs from what runs now (a spending cap, a model, a posting time)
    is listed with both values for you to decide; it is never added on its own (each environment keeps its own
    providers and caps: AGENTS.md). `--apply --include-changes NAME ...` takes the template's value for the
    named ones (all of them when none is named); a restart applies it, as settings are read at start;
  - a missing credential (a key, token, secret, password, chat or account id) is never invented: it is listed
    by name, for you to set;
  - --names ends with exit code 0 when every setting of the template is in .env once (unknown names are listed
    and do not fail it), 1 when a name is missing or written twice or a line could not be read as a setting, 2
    when a file could not be read (not UTF-8 text, or not there). Nothing that starts the pipeline reads it;
  - the bot and the daemon run the names check once at each start (record_names) for 📊 Status: counts on
    Status, the names on All figures.
"""

import argparse
import json
import logging
import os
import re
import stat
import sys
from collections.abc import Collection
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

from .config import BASE_DIR as ROOT  # the app root (RELIC_APP_ROOT under the production launcher)
from .config import env_value

log = logging.getLogger(__name__)
# Credentials and personal details: never filled from the template (a placeholder is not a value)
# (KEY_SPARE: rc104, GEMINI_FREE_API_KEY_SPARE read as an ordinary setting, whose running value may be shown)
SECRET = re.compile(r"(KEY|KEY_SPARE|TOKEN|SECRET|PASSWORD|PASS|CREDENTIAL|_ID|_IDS|WEBHOOK|USER|EMAIL|PHONE|COOKIE|DSN|URL"
                    r"|CONTACT)$")
# The template's own lines (and where a line is written into .env: placed()). Never what a report takes a name from
# an .env by: that is setting_lines(), which is strict.
NAME = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
# A setting's line as src/config.read_env_file reads it, the name strict: capitals, digits and underscores, nothing
# else before the "=" but "export " (which config takes off). Matched against the whole stripped line.
SETTING = re.compile(r"(?:export \s*)?([A-Z][A-Z0-9_]*)\s*=(.*)", re.DOTALL)
# A name the template does not have is shown only when it is built as every name of the template is: words joined
# by underscores, no longer than NAME_LENGTH (the template's longest is 34). A run of capitals and digits without
# one ("MZXW6YTBOI======", the end of a wrapped base32 secret) is a value's piece by every sign there is.
LIKE_A_NAME = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")
NAME_LENGTH = 64
BOM = "\ufeff"
# A commented-out setting ("# NAME=value"), and a line that heads a group rather than explaining the setting below
# it ("# ====", "# ----", "# --- Gemini ---"): either ends the comment block a setting is written in with.
COMMENTED = re.compile(r"^\s*#\s*([A-Z][A-Z0-9_]*)\s*=")
RULE = re.compile(r"^\s*#\s*[=\-]{3}")


class InvalidTemplate(ValueError):
    """The list of required assignments could not be established."""


class NotText(ValueError):
    """A settings file that is not UTF-8 text. Its message names the file and nothing of what is in it: no byte,
    no position (a decoding error's own message carries both)."""


def _text(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise NotText(f"{path.name} is not UTF-8 text, so the pipeline cannot read it either (it stops at start): "
                      "save it as UTF-8. Nothing was compared or changed.") from None


class Lines(NamedTuple):
    """What setting_lines() found: (line number, name) of each setting line, how many other lines there were that
    are neither blank nor a comment, and whether the file starts with a byte-order mark. No value is in it."""
    settings: list[tuple[int, str]]
    unread: int
    bom: bool


CASE_INSENSITIVE = os.name == "nt"


def _wrap(line: str, quote: str) -> tuple[str, bool]:
    """Whether text on the next physical line can still belong to this value."""
    # Mask escapes in pairs. Only an odd final slash continues the value.
    clean = re.sub(r"\\.", "_", line)
    if not quote:
        if line.startswith("#"):
            return "", False
        if not clean.startswith(("'", '"')):
            clean = clean.partition("=")[2].lstrip()
        if clean.startswith(("'", '"')):
            quote, clean = clean[0], clean[1:]
    # For an enclosing quote only an unescaped terminal delimiter closes the
    # value. Quoted words inside prose are not the outer pair.
    if quote:
        end = re.search(quote + r"(?:\s+#.*)?$", clean)
        closed = end is not None and clean[:end.start()].count(quote) % 2 == 0
        return ("" if closed else quote), bool(not closed and clean.endswith("\\"))
    # Pairs inside arrays, objects and query parameters close before the end of the
    # assignment. Otherwise a later opening quote can be mistaken for their close.
    for i, char in enumerate(clean):
        if quote:
            if char == quote and (i + 1 == len(clean) or clean[i + 1] in ",:)]}&" or clean[i + 1].isspace()):
                quote = ""
        elif char == "#" and (i == 0 or clean[i - 1].isspace()):
            return "", False
        elif char in "'\"" and (i == 0 or clean[i - 1] in "=:,([{" or clean[i - 1].isspace()):
            quote = char
    return quote, clean.endswith("\\")


def _windows_alias(line: str, known: Collection[str]) -> str:
    """Mirror the loader's optional export prefix and Windows environment key casing."""
    name, sep, _ = line.partition("=")
    key = name.strip().removeprefix("export ").strip().upper()
    return key if sep and key in known else ""


def _parsed(path: Path, known: Collection[str] | None, *, aliases: bool = False
            ) -> tuple[list[tuple[int, str, str]], int, bool]:
    """Keep raw values only when reading a template. Count every unread physical assignment."""
    text = _text(path)
    bom = text.startswith(BOM)
    settings, unread = [], 0
    quote, slash, ambiguous = "", False, ""
    for number, raw in enumerate(re.split(r"\r\n|\r|\n", text), 1):
        line = raw.strip()
        behind_bom = bom and number == 1
        if behind_bom:
            line = line[len(BOM):].strip()
        continuation = bool(quote or slash)
        if known is not None:
            # A lone quote can close the preceding line or start another wrapped value.
            # Keep adjacent fragments private until a separate assignment starts.
            rest = line.partition("=")[2].strip()
            if ambiguous and line and not line.startswith("#"):
                if not rest or rest.endswith(ambiguous):
                    continuation, quote = True, ambiguous
                ambiguous = ""
            before = quote
            quote, slash = _wrap(line, quote)
            if before and not quote and rest == before:
                ambiguous = before
        if not line or line.startswith("#"):
            continue
        m = SETTING.fullmatch(line)
        # The loader reads every physical assignment. Never disclose an unknown name in
        # a continuation, even when the text is also valid assignment syntax.
        if behind_bom:
            unread += 1
        elif aliases and known and (alias := _windows_alias(line, known)):
            settings.append((number, alias, ""))
        elif not m or known is not None and m.group(1) not in known and (
                continuation or len(m.group(1)) > NAME_LENGTH or not LIKE_A_NAME.fullmatch(m.group(1))
                or m.group(2).startswith("=")):
            unread += 1
        else:
            settings.append((number, m.group(1), m.group(2) if known is None else ""))
    return settings, unread, bom


def setting_lines(path: Path, known: Collection[str] | None = ()) -> Lines:
    """The one place a name is taken from a settings file. A line is a setting when, as src/config.read_env_file
    splits and strips it, it is NAME=value (or "export NAME=value") and NAME is all of [A-Z][A-Z0-9_]*; a blank
    line or a comment is skipped; every other line is counted in `unread` and nothing of it is kept: a value
    wrapped onto a second line, a line with no "=", a name in lower case, a line behind a byte-order mark (config
    does not read that one as its setting either).
    A name outside `known` (the template's names: none by default) must also not look like the piece of a
    value: built as the template's names are (LIKE_A_NAME), no longer than NAME_LENGTH, and not followed by a
    second "=" (the padding of base32 or base64). Such a line is counted too. A known name is taken either way,
    as config takes it. What is left: a piece of a value that is itself written like a setting (WORD_WORD=...).
    `known=None` is for the template itself, whose every line is a name's: no such test.
    Lines end where config's reading ends them (\n, \r\n, \r), never at a form feed or another separator inside
    a value. NotText when the file is not UTF-8."""
    settings, unread, bom = _parsed(path, known)
    return Lines([(number, name) for number, name, _ in settings], unread, bom)


def names_and_values(path: Path) -> dict[str, str]:
    """KEY -> value for each setting line (as setting_lines reads one), as the code reads it (quotes and a
    trailing " # comment" taken off: config.env_value; the last assignment wins). For the template, whose values
    are public: nothing here reads an .env's values with it."""
    return {name: env_value(rest) for _, name, rest in _parsed(path, None)[0]}


def names_in(path: Path, known: Collection[str] | None = ()) -> list[str]:
    """The setting names of a file in its order, a repeated one each time."""
    return [name for _, name in setting_lines(path, known).settings]


def template_entries(path: Path) -> dict[str, tuple[str, list[str]]]:
    """NAME -> (its line, the comment lines directly above it) for each setting of the template, in its order.
    The comment block is the run of comment lines right above the line, up to a blank line, another setting, a
    commented-out setting or a group's heading."""
    lines = path.read_text(encoding="utf-8").splitlines()
    out: dict[str, tuple[str, list[str]]] = {}
    for i, line in enumerate(lines):
        m = NAME.match(line)
        if not m or line.lstrip().startswith("#"):
            continue
        start = i
        while start > 0:
            above = lines[start - 1]
            if not above.lstrip().startswith("#") or COMMENTED.match(above) or RULE.match(above):
                break
            start -= 1
        out[m.group(1)] = (line.rstrip(), lines[start:i])
    return out


def repeated(path: Path, known: Collection[str] = ()) -> list[str]:
    """Settings written more than once, in plain words: the operator turned on one of two
    lines of a setting and the other stayed in effect (prod, 2026-10-28).
    The first line is the one start-up reads. Names and line numbers only: no value is shown, a secret's or not
    (rc104: the first line's value used to follow for a name that did not look like a credential's, and a wrapped
    value can look like any name). `known`: the template's names; a name outside them that looks like a value's
    piece is not listed (setting_lines)."""
    seen: dict[str, list[int]] = {}
    for number, name in setting_lines(path, known).settings:
        seen.setdefault(name, []).append(number)
    return [f"{name} is on lines {', '.join(str(n) for n in numbers)}: the first one counts (line {numbers[0]})"
            for name, numbers in seen.items() if len(numbers) > 1]


def is_secret(name: str) -> bool:
    return bool(SECRET.search(name))


def check_names(env_path: Path | None = None, example_path: Path | None = None) -> dict:
    """The setting NAMES of an environment's .env against the template's, and nothing but names (rc104: the
    template is the mirror for development's .env and then production's):
      missing     the template has it as a setting and .env does not (in the template's order);
      unknown     .env has it and the template names it nowhere, not even as an optional "# NAME=" line: a
                  removed setting, a typing mistake, or one a launcher sets and .env must not;
      duplicated  .env has it on more than one line (the first one counts at start);
      unread      how many lines of .env are neither a setting, a comment nor blank (a number: setting_lines);
      bom         whether .env starts with a byte-order mark (its first line is then one of `unread`).
    Every name in the result passed setting_lines(), so nothing here can show a value or a piece of one. An .env
    that is not there counts as empty. NotText when a file is not UTF-8. It changes nothing; plan() and apply()
    decide what may be written in."""
    env_path = env_path or ROOT / ".env"
    example_path = example_path or ROOT / ".env.example"
    reference = setting_lines(example_path, None)
    wanted = [name for _, name in reference.settings]
    if reference.bom or reference.unread or not wanted or len(wanted) != len(set(wanted)):
        raise InvalidTemplate("The settings template is incomplete or ambiguous. Check its assignments.")
    optional = {m.group(1) for line in _text(example_path).splitlines() for m in [COMMENTED.match(line)] if m}
    read = setting_lines(env_path, set(wanted) | optional) if env_path.is_file() else Lines([], 0, False)
    have = [name for _, name in read.settings]
    return {"missing": [k for k in wanted if k not in set(have)],
            "unknown": sorted(set(have) - set(wanted) - optional),
            "duplicated": sorted({k for k in have if have.count(k) > 1}),
            "unread": read.unread, "bom": read.bom}


NAMES_HEADINGS = (("missing", "In the template, not in .env"),
                  ("unknown", "In .env, not in the template (removed, misspelt, or not a setting of .env)"),
                  ("duplicated", "Written more than once in .env (the first line counts)"))
BOM_NOTE = (".env starts with a byte-order mark (BOM), so the pipeline does not read its first line as a setting: "
            "save the file as UTF-8 without one.")


def unread_note(count: int) -> str:
    """The lines that are not a setting, as a number: nothing of them is ever shown."""
    return (f"{count} line{'s' if count != 1 else ''} of .env could not be read as a setting (not shown): a "
            "setting is NAME=value on one line, the name in capitals, written as the template's are.") if count else ""


def names_report(found: dict) -> str:
    """check_names() in plain words: names and counts only."""
    notes = [x for x in (unread_note(found.get("unread", 0)), BOM_NOTE if found.get("bom") else "") if x]
    if not notes and not any(found[key] for key, _ in NAMES_HEADINGS):
        return "Settings: .env has every setting of the template, each once, and nothing else."
    return "\n".join([f"{heading} ({len(found[key])}):" + "".join(f"\n  {name}" for name in found[key])
                      for key, heading in NAMES_HEADINGS if found[key]] + notes)


def names_exit_code(found: dict) -> int:
    """--names: 0 when .env has every setting of the template once and each of its lines reads as a setting, 1
    when a name is missing or written twice or a line could not be read. Unknown names alone are 0: an .env keeps
    lines of settings since removed until someone deletes them (production's does), and they change nothing that
    runs. (2 is main()'s, for a file that could not be read at all.)"""
    return 1 if found["missing"] or found["duplicated"] or found.get("unread") else 0


def _same(running, template: str) -> bool:
    """Whether the template's text means the value the code runs with now."""
    t = template.strip().strip('"').strip("'")
    if isinstance(running, bool):
        return running == (t.lower() in ("true", "1", "yes"))
    if isinstance(running, (int, float)):
        try:
            return float(running) == float(t)
        except ValueError:
            return False
    items = [x.strip().lower() for x in t.split(",") if x.strip()]
    if isinstance(running, (set, frozenset)):   # a set of names: the order the template writes them in is no matter
        return {str(x).strip().lower() for x in running} == set(items)
    if isinstance(running, (list, tuple)):
        return [str(x).strip().lower() for x in running] == items
    return str(running).strip().lower() == t.lower()


def shown(value) -> str:
    """A running value as a setting is written: a list or set comma-separated, anything else as it is."""
    if isinstance(value, (set, frozenset)):
        return ",".join(sorted(str(x) for x in value))
    if isinstance(value, (list, tuple)):
        return ",".join(str(x) for x in value)
    return value


# Settings src/config keeps under another name, or whose unset value means another setting's: what runs now. Every
# active template setting resolves to a running value, this table or an attribute of its own name
# (tests/test_rc87_settings_template.py), or it would always be "Yours to decide".
RUNNING_AS = {
    "DEFAULT_TIMEZONE": lambda c: c.TIMEZONE,
    "SCHEDULE_DAILY_RUN_TIME": lambda c: c.DAILY_RUN_TIME,
    # unset: every carousel day goes to Facebook
    "FACEBOOK_CAROUSEL_DAYS": lambda c: c.CAROUSEL_DAYS if c.FACEBOOK_CAROUSEL_DAYS is None else c.FACEBOOK_CAROUSEL_DAYS,
}


def running_value(name: str):
    """What this environment runs with for `name` now (src/config's attribute of that name, or RUNNING_AS), or a
    marker when the code does not expose it."""
    try:
        sys.path.insert(0, str(ROOT))
        from src import config
    except Exception:
        return UNKNOWN
    if name in RUNNING_AS:
        return RUNNING_AS[name](config)
    return getattr(config, name, UNKNOWN)


UNKNOWN = object()


def plan(env_path: Path, example_path: Path, running=running_value):
    """(missing settings safe to add: same as what runs now, missing settings that would change behaviour with
    (name, template value, value now), missing credentials by name, names .env has that the template does not).
    No value of .env is kept: its names come from setting_lines(), so a line that is not NAME=value is never among
    the last list (main() and the bot print it)."""
    template = names_and_values(example_path)
    # Windows may use a local mixed-case assignment even when it fails the strict names check.
    # Never print that effective value or append another assignment for the same setting.
    have = set()
    if env_path.exists():
        have = {k for _, k, _ in _parsed(env_path, set(template), aliases=CASE_INSENSITIVE)[0]}
    safe, differ = [], []
    for k, v in template.items():
        if k in have or is_secret(k):
            continue
        now = running(k)
        if now is not UNKNOWN and _same(now, v):
            safe.append((k, v))
        else:
            differ.append((k, v, "not exposed by the code under this name" if now is UNKNOWN else now))
    secrets = [k for k in template if k not in have and is_secret(k)]
    extra = sorted(k for k in have if k not in template)
    return safe, differ, secrets, extra


def blank_credentials(secrets: list[str], running=None) -> list[str]:
    """The missing credentials that may be written as an empty line for the operator to fill in: those the code
    runs with empty now, so a blank one means the same as none (operator, 2026-10-28: "reconcile the file", not
    one by one). A credential with a built-in default (ELEVENLABS_VOICE_ID) is never blanked: empty would override it."""
    running = running or running_value
    return [k for k in secrets if running(k) == ""]


def placed(text: str, entries: dict[str, tuple[str, list[str]]], adding: list[str], tail: list[str]) -> str:
    """`text` (an .env) with the lines `entries` gives for `adding` written in where the template has them: each
    with its template comment block, after the nearest setting before it in the template's order that the file has
    (or that was just written in), or with no comment right after a commented-out line of its own name, which
    already explains it. A name with neither goes to `tail`, in order, for the caller to append. Existing lines
    are kept byte for byte, in their order; the inserted lines take the file's own line ending."""
    lines = re.findall(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+", text)   # as config ends a line: never inside a value
    newline = "\r\n" if "\r\n" in text else "\n"
    at: dict[str, int] = {}          # a setting the file has (or will have): the index of the line it follows
    commented: dict[str, int] = {}
    for i, line in enumerate(lines):
        m, c = NAME.match(line), COMMENTED.match(line)
        if m and not line.lstrip().startswith("#"):
            at.setdefault(m.group(1), i)
        elif c:
            commented.setdefault(c.group(1), i)
    after: dict[int, list[str]] = {}
    order = list(entries)
    for position, name in enumerate(order):
        if name not in adding:
            continue
        line, comments = entries[name]
        if name in commented:
            index, block = commented[name], [line]
        else:
            before = [n for n in order[:position] if n in at]
            if not before:
                tail.append(name)
                continue
            index, block = at[before[-1]], comments + [line]
        after.setdefault(index, []).extend(block)
        at[name] = index
    out = []
    for i, line in enumerate(lines):
        if i in after and not line.endswith(("\n", "\r")):
            line += newline          # the last line had no line end: it needs one before a line follows it
        out.append(line)
        out += [x + newline for x in after.get(i, [])]
    return "".join(out)


def apply(env_path: Path, missing: list[tuple[str, str]], blanks: Collection[str] = (),
          example_path: Path | None = None) -> Path:
    """Backs .env up, then writes the missing settings in where the template has them (placed()), or appends them
    under a dated comment when there is no template or no setting of the template before them; a credential in
    `blanks` is written empty. Returns the backup's path."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    original = env_path.read_bytes() if env_path.exists() else b""
    backup = env_path.with_name(f".env.reconcile-{stamp}.bak")
    text = original.decode("utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    entries = template_entries(example_path) if example_path is not None and example_path.is_file() else {}
    lines = {k: f"{k}={v}" for k, v in missing}
    lines.update({k: f"{k}=" for k in blanks})   # empty, as the code runs now: the value is the operator's to paste
    for k in [k for k in lines if k in entries]:
        line, comments = entries[k]
        # the template's own line (its inline comment too) when it holds this value; never a credential's placeholder
        same = k not in blanks and env_value(line.split("=", 1)[1]) == env_value(lines[k].split("=", 1)[1])
        entries[k] = (line if same else lines[k], comments)
    tail: list[str] = []
    text = placed(text, entries, [k for k in entries if k in lines], tail)
    tail += [k for k in lines if k not in entries]
    settings = [k for k in tail if k not in blanks]
    credentials = [k for k in tail if k in blanks]
    block = []
    if settings:
        block += [f"# Added by scripts/env_reconcile.py {stamp} from .env.example (the template's values)"]
        block += [lines[k] for k in settings]
    if credentials:
        block += ["# Credentials to fill in (empty is the same as not set):"] + [lines[k] for k in credentials]
    if block:
        text += ("" if not text or text.endswith(("\n", "\r\n")) else newline) + newline.join(block) + newline
    replace_keeping_access(env_path, text.encode("utf-8"), backup)
    return backup


def replace_keeping_access(path: Path, data: bytes, backup: Path) -> None:
    """Writes `data` as `path`, whole or not at all, and keeps the file it replaces as `backup`, both with `path`'s
    own access rules: on production .env denies the release deployer's account read (play 54), and a replacement
    made as a new file would have had only the folder's inherited rules, as would a backup written anew (rc87
    review R1). On Windows the new content goes into a temporary file given .env's DACL while it is empty, and
    opened for writing AND deleting before any byte is written (so a file this account could not delete never
    receives the data); refused, it is deleted through the handle that created it, which holds DELETE whatever DACL
    the file was given (rc87 integration); kernel32 ReplaceFileW then puts it in place, keeping the replaced file's
    security, and renames the original (its DACL included) to `backup`. Elsewhere both take .env's mode bits.
    A DACL is never widened (rc87 review R2). On any failure `path` is as it was and each file this call made is
    emptied, then deleted; one that cannot be deleted stays empty with .env's own rules, and its name is on the
    raised error's `left` (a list). The error is raised: PermissionError where access was refused, an OSError
    whose winerror is 32 or 33 where another program held a file (sharing_violation())."""
    tmp = path.with_name(path.name + ".reconcile-tmp")
    had_backup = backup.exists()
    stuck = _discard(tmp)   # one a crash or another account left: emptied and deleted, never written into
    if stuck:
        message = f"{tmp.name} is beside {path.name} and cannot be deleted; delete it and try again"
        e = (OSError(stuck.errno, message, None, getattr(stuck, "winerror", None)) if sharing_violation(stuck)
             else FileExistsError(17, message))
        vars(e)["left"] = [tmp.name]
        raise e
    try:
        if not path.exists():  # nothing to protect yet: a new file, and an empty backup as before
            _create_new(tmp)
            tmp.write_bytes(data)
            backup.write_bytes(b"")
            os.replace(tmp, path)
        elif os.name == "nt":
            _windows_replace(path, tmp, data, backup)
        else:
            mode = stat.S_IMODE(path.stat().st_mode)
            for target, content in ((backup, path.read_bytes()), (tmp, data)):
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | (os.O_EXCL if target == tmp else os.O_TRUNC), 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(content)
                os.chmod(target, mode)
            os.replace(tmp, path)
    except BaseException as e:
        made = [tmp] + ([backup] if not had_backup and path.exists() else [])   # never the original's only copy
        left = [f.name for f in made if _discard(f)]
        if isinstance(e, OSError):
            vars(e)["left"] = left
        raise


def _create_new(path: Path) -> None:
    """Creates `path` empty, as a file of this account's: failing if one is there, so a file another account made
    first (and keeps owner rights over, its DACL included) never receives .env's data (rc87 re-review)."""
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600))


def sharing_violation(e: BaseException) -> bool:
    """Whether another program held the file (Windows ERROR_SHARING_VIOLATION or ERROR_LOCK_VIOLATION): Python
    raises it as a PermissionError, but this account may write; trying again later is the remedy."""
    return getattr(e, "winerror", None) in (32, 33)


def _discard(path: Path) -> OSError | None:
    """Empties a file this module made, then deletes it (a held file is tried again for about a second). None when
    it is gone; the delete's last error when it is left, empty, with the access rules it had. Never raises, never
    widens a DACL."""
    import time
    if not os.path.lexists(path):
        return None
    error = None
    try:
        with open(path, "r+b") as f:
            f.truncate(0)
            f.flush()
            os.fsync(f.fileno())
    except OSError:
        pass
    for wait in (0, 0.1, 0.3, 0.6):
        time.sleep(wait)
        try:
            os.remove(path)
            return None
        except FileNotFoundError:
            return None
        except OSError as e:
            error = e
    return error


def _win32():
    if sys.platform != "win32":
        raise OSError("Windows file permissions require Windows.")
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32.ReplaceFileW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                      wintypes.LPVOID, wintypes.LPVOID]
    kernel32.ReplaceFileW.restype = wintypes.BOOL
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    advapi32.GetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                          ctypes.POINTER(wintypes.DWORD)]
    advapi32.GetFileSecurityW.restype = wintypes.BOOL
    advapi32.SetKernelObjectSecurity.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID]
    advapi32.SetKernelObjectSecurity.restype = wintypes.BOOL
    kernel32.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel32.SetFileInformationByHandle.restype = wintypes.BOOL
    return ctypes, wintypes, kernel32, advapi32


DACL_SECURITY_INFORMATION = 0x4
GENERIC_WRITE, DELETE, WRITE_DAC, CREATE_NEW, OPEN_EXISTING = 0x40000000, 0x00010000, 0x00040000, 1, 3
FILE_SHARE_READ_WRITE_DELETE, FILE_SHARE_DELETE, FILE_ATTRIBUTE_NORMAL = 0x7, 0x4, 0x80
FILE_DISPOSITION_INFO_CLASS = 4             # FileDispositionInfo: SetFileInformationByHandle deletes at close
ERROR_UNABLE_TO_MOVE_REPLACEMENT_2 = 1177   # ReplaceFileW: the original is already renamed to the backup's name
REPLACE_WAITS = (0.1, 0.25, 0.5, 1.0)       # a scanner or indexer holding the new file: tried again after these


def _windows_replace(path: Path, tmp: Path, data: bytes, backup: Path) -> None:
    if sys.platform != "win32":
        raise OSError("Windows file replacement requires Windows.")
    import msvcrt
    import time
    ctypes, wintypes, kernel32, advapi32 = _win32()
    need = wintypes.DWORD(0)
    advapi32.GetFileSecurityW(str(path), DACL_SECURITY_INFORMATION, None, 0, ctypes.byref(need))
    sd = ctypes.create_string_buffer(max(need.value, 1))
    if not advapi32.GetFileSecurityW(str(path), DACL_SECURITY_INFORMATION, sd, need.value, ctypes.byref(need)):
        raise ctypes.WinError(ctypes.get_last_error())
    invalid = (None, ctypes.c_void_p(-1).value)
    # Made new and empty by a handle that holds DELETE (a file another account made first is never used; one this
    # account may not delete is never made): access is checked when a handle opens, so this one deletes the file
    # whatever DACL it is then given. .env's DACL can deny this account DELETE, and where the folder grants no
    # FILE_DELETE_CHILD (CI's Windows runner: Modify) nothing else could remove the file (rc87 integration).
    keeper = kernel32.CreateFileW(str(tmp), DELETE | WRITE_DAC, FILE_SHARE_READ_WRITE_DELETE, None, CREATE_NEW,
                                  FILE_ATTRIBUTE_NORMAL, None)
    if keeper in invalid:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not advapi32.SetKernelObjectSecurity(keeper, DACL_SECURITY_INFORMATION, sd):   # .env's own DACL
            raise ctypes.WinError(ctypes.get_last_error())
        # Write and delete access proved on the still-empty file, under .env's DACL: refused here, no byte was written
        handle = kernel32.CreateFileW(str(tmp), GENERIC_WRITE | DELETE, FILE_SHARE_DELETE, None, OPEN_EXISTING,
                                      FILE_ATTRIBUTE_NORMAL, None)
        if handle in invalid:
            raise ctypes.WinError(ctypes.get_last_error())
    except BaseException:
        gone = ctypes.c_ubyte(1)                                 # FILE_DISPOSITION_INFO.DeleteFile: gone at close
        kernel32.SetFileInformationByHandle(keeper, FILE_DISPOSITION_INFO_CLASS, ctypes.byref(gone), 1)
        kernel32.CloseHandle(keeper)
        raise
    kernel32.CloseHandle(keeper)   # the open above proved DELETE by name under .env's DACL: _discard can delete it
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_WRONLY)
    except OSError:
        kernel32.CloseHandle(handle)
        raise
    with os.fdopen(fd, "wb") as f:                               # closes the handle
        f.write(data)
    for wait in REPLACE_WAITS + (None,):
        if kernel32.ReplaceFileW(str(path), str(tmp), str(backup), 0, None, None):
            return
        code = ctypes.get_last_error()
        if code == ERROR_UNABLE_TO_MOVE_REPLACEMENT_2 and backup.exists() and not path.exists():
            try:
                os.replace(backup, path)                         # the original back under its name, DACL and all
            except OSError as e:
                raise OSError(e.errno, f"{path.name} is missing: the original is kept as {backup.name}; rename it "
                                       f"back to {path.name}", None, getattr(e, "winerror", None)) from e
        if code not in (32, 33) or wait is None:
            raise ctypes.WinError(code)
        time.sleep(wait)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "Check setting names.").splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="Add the missing settings that change nothing (after a backup)")
    parser.add_argument("--include-changes", nargs="*", metavar="NAME", default=None,
                        help="With --apply: also add the named missing settings whose template value differs from "
                             "what runs now (every one of them when none is named)")
    parser.add_argument("--names", action="store_true",
                        help="Only compare the setting names of .env with the template's: missing, unknown, written "
                             "twice. No value is shown and nothing is changed. Exit code 0: every setting of the "
                             "template is there once (unknown names are listed and do not fail it); 1: a name is "
                             "missing or written twice, or a line could not be read as a setting; 2: a file could "
                             "not be read (not UTF-8 text, or not there)")
    parser.add_argument("--env", type=Path, default=ROOT / ".env")
    parser.add_argument("--example", type=Path, default=ROOT / ".env.example")
    args = parser.parse_args(argv)
    try:
        if args.names:
            if not args.env.is_file():
                raise FileNotFoundError
            found = check_names(args.env, args.example)
            print(names_report(found))
            return names_exit_code(found)
        missing, differ, secrets, extra = plan(args.env, args.example)
        read = setting_lines(args.env, set(names_in(args.example, None))) if args.env.is_file() else Lines([], 0, False)
    except (NotText, InvalidTemplate, OSError) as e:
        print(f"Settings check did not run: {why(e)}")
        return 2
    print(f"Missing settings that match what runs now ({len(missing)}); --apply writes them in, changing nothing:")
    for k, v in missing:
        print(f"  {k}={v}")
    print(f"Missing settings whose template value differs from what runs now ({len(differ)}); added only with "
          "--apply --include-changes NAME:")
    for k, v, now in differ:
        print(f"  {k}: template {v!r}, runs now with {shown(now)!r}")
    print(f"Missing credentials ({len(secrets)}), to set yourself if this environment uses them:")
    for k in secrets:
        print(f"  {k}")
    print(f"Set here but not in the template ({len(extra)}), kept as they are:")
    for k in extra:
        print(f"  {k}")
    for note in (unread_note(read.unread), BOM_NOTE if read.bom else ""):
        if note:
            print(note)
    named = args.include_changes
    changes = [] if named is None else [(k, v) for k, v, _ in differ if not named or k in named]
    for k in [k for k in named or () if k not in {d[0] for d in differ}]:
        print(f"{k} already matches what runs now: --apply writes it in with the others." if k in dict(missing)
              else f"{k} is not a missing setting of the template: nothing taken for it.")
    adding = missing + changes
    running = (plan.__defaults__ or (running_value,))[0]   # the plan's own view of what runs now
    blanks = blank_credentials(secrets, running) if args.apply else []
    if args.apply and (adding or blanks):
        try:
            backup = apply(args.env, adding, blanks, args.example)
        except OSError as e:
            left = getattr(e, "left", [])
            print(("Another program held the file; try again. " if sharing_violation(e)
                   else "This account cannot write .env. " if isinstance(e, PermissionError)
                   else f"{type(e).__name__}: {e}. ")
                  + (f"{args.env.name} was not changed." if args.env.exists() else "")
                  + (f" Left beside it, empty (it could not be deleted): {', '.join(left)}. Delete it." if left
                     else ""))
            return 1
        print(f"Added {len(adding)} setting(s)" + (f" and {len(blanks)} empty credential line(s) to fill in: "
              + ", ".join(blanks) if blanks else "") + f"; the previous file is kept as {backup.name}. "
              + (f"Restart to apply {', '.join(k for k, _ in changes)}: settings are read when the pipeline starts."
                 if changes else "Nothing runs differently: the values added are the ones it runs with.")
              + "".join(f" {n}" for n in [followed_note([k for k, _ in adding])] if n))
    elif args.apply:
        print("Nothing to add.")
    return 0


def sync_on_start(env_path: Path | None = None, example_path: Path | None = None) -> str:
    """At each daemon start (so after every release install): writes in the missing settings that change nothing,
    and returns what the operator should hear (empty when there is nothing new): what was added, by name; what
    would change behaviour, with both values; which credentials are missing, by name. Never raises. A message over
    MESSAGE_LIMIT (the bot cuts a longer one) lists the long groups by name only, then the first names of each."""
    import html
    env_path = env_path or ROOT / ".env"
    example_path = example_path or ROOT / ".env.example"
    try:
        safe, differ, secrets, _ = plan(env_path, example_path)
    except Exception as e:
        return f"⚙️ Settings check did not run: {html.escape(why(e))}"
    written, left = None, []
    if safe:
        try:
            apply(env_path, safe, (), example_path)
            written = "added"
        except OSError as e:   # production's pipeline account may not write .env; a scanner may hold it: said
            left = getattr(e, "left", [])
            written = ("held" if sharing_violation(e) else "refused" if isinstance(e, PermissionError)
                       else type(e).__name__)
    try:
        twice = repeated(env_path, set(names_in(example_path, None))) if env_path.is_file() else []
    except (OSError, ValueError):
        twice = []

    # One setting a line, in plain words: the first message ran them together with a raw error and a timestamped
    # path, which also made it differ at every start and so repeat after every restart (operator, 2026-10-27).
    def render(level: int) -> str:
        def bullets(items):
            return [f"• <code>{html.escape(x)}</code>" for x in items]

        def listing(pairs):   # (name, line) pairs: a line each, or (shorter) the names only, or the first of them
            if level == 0:
                return bullets(line for _, line in pairs)
            names = [k for k, _ in pairs]
            shown_names = names if level == 1 else names[:LIST_WHEN_SHORT]
            more = len(names) - len(shown_names)
            return [", ".join(f"<code>{html.escape(k)}</code>" for k in shown_names)
                    + (f" and {more} more (<code>python scripts/env_reconcile.py</code> lists them all)" if more else "")]
        sections = []
        pairs = [(k, f"{k} = {v}") for k, v in safe]
        if written == "added":
            sections.append([f"<b>Added to .env</b> ({len(safe)}), the values it already ran with:"] + listing(pairs)
                            + [f for f in [followed_note([k for k, _ in safe])] if f])
        elif written == "refused":
            # The outcome first, and that nothing is needed: "Missing from .env" above the list read as "added"
            # (operator, 2026-10-28)
            sections.append([f"<b>Not in .env, already in effect</b> ({len(safe)}): the code runs with these values "
                             "without them, so nothing needs doing:"] + listing(pairs)
                            + ["This account cannot write .env, so nothing was changed. Optional, to list them in "
                               "the file (a backup is kept): <code>python scripts/env_reconcile.py --apply</code>"])
        elif written == "held":
            sections.append([f"<b>Not in .env yet, already in effect</b> ({len(safe)}): the code runs with these "
                             "values without them:"] + listing(pairs)
                            + ["Another program held the file, so nothing was changed; try again: they are written "
                               "at the next start, or now with <code>python scripts/env_reconcile.py --apply</code>"])
        elif written:
            sections.append([f"<b>Missing from .env</b> ({len(safe)}), not written in ({html.escape(written)}):"]
                            + listing(pairs))
        if left:
            sections[-1].append("Left beside .env, empty (it could not be deleted): "
                                + ", ".join(f"<code>{html.escape(n)}</code>" for n in left) + ". Delete it.")
        if differ:
            sections.append([f"<b>Yours to decide</b> ({len(differ)}): missing, and the template differs from what "
                             "runs now:"]
                            + bullets(f"{k}: template {v} · now {shown(now)}" for k, v, now in differ)
                            + ["To take the template's, run <code>python scripts/env_reconcile.py --apply "
                               "--include-changes " + html.escape(" ".join(k for k, _, _ in differ)) + "</code> "
                               "(leave out a name to keep what runs now), then restart: settings are read when the "
                               "pipeline starts (docs/deployment.md, \"Changing a setting\")."])
        if twice:
            sections.append([f"<b>Written twice in .env</b> ({len(twice)}): delete the extra line so the file says "
                             "one thing:"] + bullets(twice))
        if secrets:
            sections.append([f"<b>Credentials not set</b> ({len(secrets)}), only if this environment uses them. "
                             "Add the line to .env yourself:"] + listing([(k, k) for k in secrets])
                            + ["They take effect at the next restart."])
        lines = ["\n".join(section) for section in sections]
        return ("⚙️ <b>Settings</b>\n\n" + "\n\n".join(lines)) if lines else ""
    message = render(0)
    for level in (1, 2):
        if len(message) <= MESSAGE_LIMIT:
            break
        message = render(level)
    return message


def why(e: BaseException) -> str:
    """Why a check did not run, with nothing of a file's content in it: NotText's own sentence, an operating
    system error by its kind and the system's words (no path), anything else by its kind alone. An exception's
    own text is never passed on: a decoding error's names a byte and where it stands."""
    if isinstance(e, (NotText, InvalidTemplate)):
        return str(e)
    if isinstance(e, OSError) and e.strerror:
        return f"{type(e).__name__} ({e.strerror})"
    return type(e).__name__


# ---------------------------------------------------------------- the names check at start, for 📊 Status

NAMES_KEY = "env_names_check"   # the database setting the start writes and Status reads
NAMES_SHOWN = 10                # names of a group listed on All figures; the command lists them all
NAMES_COMMAND = "python scripts/env_reconcile.py --names"


def record_names(db, env_path: Path | None = None, example_path: Path | None = None) -> None:
    """Once at each start of the bot or the daemon (after sync_on_start has written in what it may): what
    check_names() finds, kept for Status. Names and counts only. Never raises."""
    try:
        try:
            if not (env_path or ROOT / ".env").is_file():
                raise FileNotFoundError
            found = check_names(env_path, example_path)
        except NotText:
            found = {"fault": "not_text"}
        except Exception as e:  # noqa: BLE001 - Status says the check did not run; the start goes on
            found = {"fault": type(e).__name__}
        db.set_setting(NAMES_KEY, json.dumps(found))
    except Exception as e:  # noqa: BLE001
        log.warning("The setting names were not recorded: %s", type(e).__name__)
        # The same database handle serves this start's Status requests. A write failure
        # leaves the previous record on disk, so mark it unusable here until a fresh write.
        getattr(db, "__dict__", {})["_names_write_failed"] = True
    else:
        getattr(db, "__dict__", {}).pop("_names_write_failed", None)


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    fields = dict(pairs)
    return fields if len(fields) == len(pairs) else {}


def _recorded(db) -> dict | None:
    """What record_names() kept, or None. Read as untrusted: a name is passed on only when all of it is written
    as the template's names are (LIKE_A_NAME) within NAME_LENGTH, a count only as a whole number, the fault only
    as a word."""
    try:
        if getattr(db, "_names_write_failed", False) is True:
            kept = {"fault": "WriteFailed"}
        elif (stored := db.get_setting(NAMES_KEY)) in (None, ""):
            return None
        else:
            kept = json.loads(stored, object_pairs_hook=_unique_fields)
    except (ValueError, TypeError, RecursionError):
        kept = {}
    except Exception:  # noqa: BLE001
        kept = {"fault": "ReadFailed"}
    if not isinstance(kept, dict):
        kept = {}
    out: dict = {}
    for key, _ in NAMES_HEADINGS:
        names = kept.get(key)
        out[key] = list(dict.fromkeys(x for x in (names if isinstance(names, list) else [])
                                     if isinstance(x, str) and len(x) <= NAME_LENGTH and LIKE_A_NAME.fullmatch(x)))
    unread = kept.get("unread")
    out["unread"] = unread if isinstance(unread, int) and not isinstance(unread, bool) and unread > 0 else 0
    out["bom"] = kept.get("bom") is True
    fault = kept.get("fault")
    out["fault"] = fault if isinstance(fault, str) and re.fullmatch(r"[A-Za-z_]{1,40}", fault) else ""
    # Missing, damaged or filtered fields must never turn into a successful comparison.
    complete = (set(kept) == set(out) - {"fault"} and type(unread) is int and unread >= 0
                and type(kept.get("bom")) is bool)
    for key, _ in NAMES_HEADINGS:
        complete = complete and kept.get(key) == out[key]
    out["incomplete"] = not complete
    return out


def _count(n: int, one: str) -> str:
    return f"{n} {one}{'' if n == 1 else 's'}"


def names_status(db) -> tuple[str, bool]:
    """Use the same snapshot for the headline and its counts. Unknown names alone are informational."""
    found = _recorded(db)
    if found is None:
        return "", False
    attention = bool(found["fault"] or found["incomplete"] or names_exit_code(found) or found["bom"])
    return _counts_line(found), attention


def names_line(db) -> str:
    """One line for Status, blank before the first comparison."""
    return names_status(db)[0]


def _counts_line(found: dict) -> str:
    if found["fault"]:
        return "⚠️ Settings: .env could not be compared with the template" + (
            " (it is not UTF-8 text)" if found["fault"] == "not_text" else "")
    parts = [f"lacks {_count(len(found['missing']), 'template name')}" if found["missing"] else "",
             f"{_count(len(found['unknown']), 'unknown name')}" if found["unknown"] else "",
             f"{len(found['duplicated'])} written twice" if found["duplicated"] else "",
             f"{_count(found['unread'], 'line')} not readable" if found["unread"] else "",
             "byte-order mark" if found["bom"] else ""]
    said = " · ".join(x for x in parts if x)
    if found["incomplete"]:
        return "⚠️ Settings: saved check incomplete" + (f" · .env {said}" if said else "")
    return f"⚙️ Settings: .env {said}" if said else "⚙️ Settings: .env has every template name, none unknown"


def names_lines(db) -> list[str]:
    """📄 All figures: the same check with the names (HTML), at most NAMES_SHOWN of a group. [] before a start has
    recorded it."""
    import html
    found = _recorded(db)
    if found is None:
        return []
    out = ["", "<b>Settings</b> (.env beside the template, as read at start)"]
    if found["fault"]:
        return out + ["• ⚠️ Not compared" + (": .env is not UTF-8 text" if found["fault"] == "not_text" else "")]
    if found["incomplete"]:
        out.append("• ⚠️ The saved settings check is incomplete.")
    cut = False
    for key, heading in (("missing", "Template names not in .env"), ("unknown", "Names the template does not have"),
                         ("duplicated", "Written twice")):
        names = found[key]
        if names:
            more = len(names) - NAMES_SHOWN
            cut = cut or more > 0
            out.append(f"• {heading} ({len(names)}): "
                       + ", ".join(f"<code>{html.escape(k)}</code>" for k in names[:NAMES_SHOWN])
                       + (f" and {more} more" if more > 0 else ""))
    if found["unread"]:
        out.append(f"• {_count(found['unread'], 'line')} could not be read as a setting (not shown)")
    if found["bom"]:
        out.append("• The file starts with a byte-order mark: its first line is not read")
    if len(out) == 2:
        out.append("• Every template name is there once, none unknown")
    if cut:
        out.append(f"<i>All of them: <code>{NAMES_COMMAND}</code></i>")
    return out


# The bot cuts a message at 4,000 characters (telegram_bot.safe_html_truncate); a longer one is shortened here instead
MESSAGE_LIMIT = 4000
LIST_WHEN_SHORT = 20
# A setting whose value, while unset, follows another one: once written into .env it stays as written.
FOLLOWS = {"FACEBOOK_CAROUSEL_DAYS": "CAROUSEL_DAYS", "YOUTUBE_SHORTS_PRIVACY": "YOUTUBE_PRIVACY"}


def followed_note(names: list[str]) -> str:
    """What changes about the settings just written that used to follow another one (rc87 review A1): nothing runs
    differently now, but a later change of the one they followed no longer carries them along."""
    pairs = [(k, FOLLOWS[k]) for k in names if k in FOLLOWS]
    return " ".join(f"{k} now has a value of its own: it no longer follows {other}, so change it too when you "
                    f"change {other}." for k, other in pairs)

if __name__ == "__main__":
    sys.exit(main())
