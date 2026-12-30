"""The size gate's ratchet: a file or function that is already too long may not grow, and no new one may become so.

A source file of more than FILE_LINES lines and a function of more than FUNCTION_LINES lines are over the threshold.
.github/size_baseline.json records the size of each one the tree had when the gate was added. `check` fails when

- a file or function over the threshold is longer than its recorded size, or
- a file or function over the threshold has no recorded size (a new one, or one that grew across the threshold).

Everything under the threshold is free to change, and a recorded one is free to shrink: the gate stops the largest
units from growing while they are taken apart, it asks nobody to shorten anything today. The baseline may only
shrink: `update` lowers the recorded sizes to the tree's and drops what fell under the threshold; it raises or adds a
number only with `--allow-growth` and the reason, which is kept in the baseline beside the old and new size, so the
reviewer of that commit sees what grew and why.

What is measured: the tracked .py files under SCOPE that are not tests (the suite has its own gates). A file's size
is its number of lines. A function's size is from its `def` line to its last line, as its AST node gives it
(decorators not counted); methods and nested functions count on their own, under their qualified name
("PipelineCoordinator.run", "make_command_handler.handle"). Two functions of the same qualified name in one file
share one row: the longer.

A function is known by its file and qualified name only. One that is renamed, moved to another file, or split into
parts that are each still over the threshold is therefore a NEW oversize function to the gate, although no code was
added: say where it came from with `update --allow-growth`. A part that ends up under the threshold needs nothing.

`since` compares the committed baseline with an earlier commit's: a number that rose, a unit that was added or a
raised threshold must have its reason recorded since that commit, so a baseline that was deleted and written again,
or edited by hand, fails in CI.

Sub-commands (standard library only, read-only apart from `update`, no network):
  check [--exact]                     exit 1 on growth or a new oversize unit. --exact also fails when the baseline
                                      holds more than the tree (a shrink not yet written down)
  update [--allow-growth REASON]      lower the baseline to the tree; with a reason, also raise and add
  since --base REV                    exit 1 when the baseline holds a larger or a new unit than REV's baseline
                                      and no reason recorded since (CI: REV is the merge base)
  report [--top N]                    the largest files and functions, with no judgement
"""
from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / ".github" / "size_baseline.json"
FILE_LINES = 1500
FUNCTION_LINES = 150
SCOPE = ("main.py", "src/", "scripts/", "deployment/")

UPDATE = "python scripts/size_ratchet.py update"

Sizes = dict[str, dict]   # {"files": {path: lines}, "functions": {path: {qualified name: lines}}}


def in_scope(path: str) -> bool:
    """A source file the gate measures: under SCOPE, Python, and not a test."""
    name = path.rsplit("/", 1)[-1]
    return (path.endswith(".py") and any(path == s or path.startswith(s) for s in SCOPE)
            and "/tests/" not in f"/{path}" and not name.startswith("test_") and name != "conftest.py")


def tracked(root: Path = ROOT) -> list[str]:
    done = subprocess.run(["git", "ls-files", "-z", "--", "*.py"], cwd=root, capture_output=True, text=True,
                          encoding="utf-8", check=True)
    return sorted(p for p in done.stdout.split("\0") if p and in_scope(p))


def functions(source: str) -> dict[str, int]:
    """Every function of one file's source by its qualified name, with its length in lines."""
    found: dict[str, int] = {}

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = prefix + child.name
                found[name] = max(found.get(name, 0), (child.end_lineno or child.lineno) - child.lineno + 1)
                walk(child, name + ".")
            elif isinstance(child, ast.ClassDef):
                walk(child, prefix + child.name + ".")
            else:
                walk(child, prefix)

    walk(ast.parse(source), "")
    return found


def measure(sources: dict[str, str], file_lines: int = FILE_LINES, function_lines: int = FUNCTION_LINES) -> Sizes:
    """What is over the threshold in these files (path -> source text)."""
    files: dict[str, int] = {}
    funcs: dict[str, dict[str, int]] = {}
    for path, source in sorted(sources.items()):
        lines = source.count("\n") + (1 if source and not source.endswith("\n") else 0)
        if lines > file_lines:
            files[path] = lines
        long = {name: n for name, n in sorted(functions(source).items()) if n > function_lines}
        if long:
            funcs[path] = long
    return {"files": files, "functions": funcs}


def tree_sizes(root: Path = ROOT) -> Sizes:
    return measure({p: (root / p).read_text(encoding="utf-8") for p in tracked(root)})


def rows(sizes: dict) -> dict[tuple[str, str], int]:
    """One flat row per measured unit: (path, "") for a file, (path, qualified name) for a function."""
    flat = {(path, ""): n for path, n in sizes.get("files", {}).items()}
    flat.update({(path, name): n for path, names in sizes.get("functions", {}).items() for name, n in names.items()})
    return flat


def label(key: tuple[str, str]) -> str:
    return f"{key[0]}::{key[1]}" if key[1] else key[0]


def grown(current: Sizes, baseline: dict) -> list[tuple[tuple[str, str], int, int]]:
    """(unit, now, recorded) for every oversize unit above its recorded size; recorded is 0 for a new one."""
    old = rows(baseline)
    return [(key, n, old.get(key, 0)) for key, n in sorted(rows(current).items()) if n > old.get(key, 0)]


def slack(current: Sizes, baseline: dict) -> list[tuple[tuple[str, str], int, int]]:
    """(unit, now, recorded) for every recorded unit the tree has smaller (now is 0 once under the threshold)."""
    now = rows(current)
    return [(key, now.get(key, 0), n) for key, n in sorted(rows(baseline).items()) if now.get(key, 0) < n]


def check(current: Sizes, baseline: dict, exact: bool = False) -> list[str]:
    problems = []
    for key, n, old in grown(current, baseline):
        limit = FUNCTION_LINES if key[1] else FILE_LINES
        what = "function" if key[1] else "file"
        problems.append(f"{label(key)}: {n} lines, recorded {old}" if old else
                        f"{label(key)}: {n} lines, a new {what} over {limit}")
    if any(not old for _key, _n, old in grown(current, baseline)):
        problems.append("A renamed or moved unit, and a part split off that is itself over the threshold, count as "
                        f"new: record where it came from with `{UPDATE} --allow-growth \"<reason>\"`.")
    if problems:
        problems.append(f"A file over {FILE_LINES} lines or a function over {FUNCTION_LINES} may not grow: put the "
                        "new code in its own function or module, or move something out in the same change.")
    if exact:
        problems += [f"{label(key)}: {n or 'under the threshold'}, the baseline still holds {old}: run "
                     "`python scripts/size_ratchet.py update` and commit it"
                     for key, n, old in slack(current, baseline)]
    return problems


def updated(current: Sizes, baseline: dict, reason: str = "") -> dict:
    """The baseline for this tree: every recorded size lowered to the tree's. Raises ValueError when a size would
    rise or a new oversize unit would be added and no reason is given; with one, each such change is kept under
    "growth" until its unit is gone from the baseline."""
    rises = grown(current, baseline) if baseline else []
    if rises and not reason.strip():
        raise ValueError("the baseline is not raised without --allow-growth and the reason:\n" + "\n".join(
            f"  {label(key)}: {n} lines, recorded {old}" for key, n, old in rises))
    kept = rows(current)
    growth = [g for g in baseline.get("growth", []) if (g["path"], g.get("function", "")) in kept]
    for key, n, old in rises:
        entry = {"path": key[0], "from": old, "to": n, "reason": reason.strip()}
        if key[1]:
            entry["function"] = key[1]
        growth.append(entry)
    data: dict = {"thresholds": {"file": FILE_LINES, "function": FUNCTION_LINES},
                   "files": current["files"], "functions": current["functions"]}
    if growth:
        data["growth"] = growth
    return data


def since(old: dict | None, new: dict) -> list[str]:
    """What the baseline holds above an earlier commit's baseline (None: it had none, the gate starts here) with no
    reason recorded since. `update` cannot be talked out of a reason by deleting the baseline first, nor the file
    edited by hand: the earlier commit still holds what was recorded."""
    if old is None:
        return []
    if not new:
        return ["the size baseline is gone or empty; the earlier commit has one"]
    limits, earlier = new.get("thresholds", {}), old.get("thresholds", {})
    problems = [f"the {what} threshold rose from {earlier[what]} to {limits[what]}: fewer units are held"
                for what in ("file", "function") if what in earlier and limits.get(what, 0) > earlier[what]]
    fresh = [g for g in new.get("growth", []) if g not in old.get("growth", [])
             and isinstance(g.get("reason"), str) and g["reason"].strip()]
    for key, n, was in grown(new, old):
        if not any((g.get("path"), g.get("function", "")) == key and g.get("to", 0) >= n for g in fresh):
            problems.append(f"{label(key)}: the baseline rose from {was or 'nothing'} to {n} with no reason recorded "
                            f"since: only `{UPDATE} --allow-growth \"<reason>\"` raises it")
    return problems


def committed(rev: str, path: Path, root: Path = ROOT) -> dict | None:
    """A JSON file as commit `rev` holds it; None when that commit has no such file. Raises ValueError when the
    commit itself cannot be read (no base is no comparison, and that fails)."""
    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8")

    if git("rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}").returncode:
        raise ValueError(f"{rev!r} is no commit here: the baselines cannot be compared")
    top = git("rev-parse", "--show-toplevel").stdout.strip()
    shown = git("show", f"{rev}:{path.resolve().relative_to(Path(top).resolve()).as_posix()}")
    return json.loads(shown.stdout) if shown.returncode == 0 else None


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def write(path: Path, data: dict) -> None:
    path.write_bytes((json.dumps(data, indent=1, sort_keys=True) + "\n").encode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "update", "report", "since"):
        p = sub.add_parser(name)
        p.add_argument("--root", type=Path, default=ROOT)
        p.add_argument("--baseline", type=Path, default=BASELINE)
        if name == "check":
            p.add_argument("--exact", action="store_true", help="also fail when the baseline holds more than the tree")
        if name == "update":
            p.add_argument("--allow-growth", metavar="REASON", default="", help="why a size may rise this once")
        if name == "report":
            p.add_argument("--top", type=int, default=15)
        if name == "since":
            p.add_argument("--base", required=True, help="the commit whose baseline this one is compared with")
    args = parser.parse_args(argv)
    if args.command == "since":
        try:
            problems = since(committed(args.base, args.baseline, args.root), load(args.baseline))
        except ValueError as exc:
            problems = [str(exc)]
        for line in problems:
            print(line, file=sys.stderr)
        print(f"size baseline since {args.base}: " + ("FAILED" if problems else "nothing rose unrecorded"))
        return 1 if problems else 0
    current = tree_sizes(args.root)
    count = f"{len(current['files'])} files over {FILE_LINES} lines, " \
            f"{sum(len(v) for v in current['functions'].values())} functions over {FUNCTION_LINES}"
    if args.command == "report":
        print(count)
        for title, wanted in (("files", False), ("functions", True)):
            units = sorted(((n, key) for key, n in rows(current).items() if bool(key[1]) == wanted), reverse=True)
            print(f"largest {title}:")
            for n, key in units[:args.top]:
                print(f"  {n:6}  {label(key)}")
        return 0
    baseline = load(args.baseline)
    if args.command == "update":
        try:
            data = updated(current, baseline, args.allow_growth)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        write(args.baseline, data)
        print(f"size baseline: {count}")
        was, now = rows(baseline), rows(data)
        for key in sorted(set(was) | set(now)) if baseline else []:
            if was.get(key) != now.get(key):
                print(f"  {label(key)}: {was.get(key, 'new')} -> {now.get(key, 'under the threshold or gone')}")
        if baseline and data == baseline:
            print("  nothing changed")
        return 0
    problems = check(current, baseline, args.exact)
    for line in problems:
        print(line, file=sys.stderr)
    print(f"size ratchet: {count}; " + ("FAILED" if problems else "nothing grew"))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
