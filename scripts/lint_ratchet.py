"""The lint gate's ratchet (QF-27): CI fails on a NEW ruff finding, never on the code as it stands.

ruff (configured in pyproject.toml) reports every finding of the tree; .github/ruff_baseline.json holds, per file and
rule, how many findings the tree had when the gate was added. A file whose count for a rule rises above its baseline
fails, and the findings of that file and rule are printed (the new one is among them). The baseline equals the tree:
a file and rule with FEWER findings than its baseline fails too, so a fix carries the lowered baseline in the same
commit (`update`) and leaves no slack for a later finding of the same rule in the same file. The baseline may only
shrink: `update` lowers it to what the tree now has and never raises it, and CI's `shrink-only` compares the committed
baseline with the one at the merge base with the landing branch (`base`), so growth in any commit of a push, or in
an earlier push, is seen.

Pyright "basic" runs on new modules only: every tracked .py under src/ and scripts/ (and main.py) that is not in
.github/pyright_legacy.txt, the modules that existed when the gate was added. That list may only shrink too (a legacy
module that passes pyright can leave it).

Sub-commands (standard library only; ruff is run as `python -m ruff`):
  check                              exit 1 when any file and rule has more findings than its baseline
  update [--rename OLD NEW ...]      lower the baseline to the tree's counts (a renamed file keeps its entry)
  shrink-only --old FILE [--old-legacy FILE]
                                     exit 1 when the committed baseline (or legacy list) grew against an older copy
  new-modules                        print the modules pyright checks, one per line
  since --base SHA                   exit 1 when a finding, the baseline or the legacy list grew since SHA
  base --landing REF [--pr-base SHA] [--before SHA]
                                     print the commit shrink-only compares with: HEAD's merge base with the landing
                                     branch (the pull request's base); exit 1 when there is none
Read-only apart from `update`, no network.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / ".github" / "ruff_baseline.json"
LEGACY = ROOT / ".github" / "pyright_legacy.txt"
PYRIGHT_SCOPE = ("src/", "scripts/")
PYRIGHT_FILES = ("main.py",)


def ruff_findings(root: Path = ROOT) -> list[dict]:
    """Every ruff finding of the tree (pyproject.toml's rules and excludes), as ruff's JSON records."""
    result = subprocess.run([sys.executable, "-m", "ruff", "check", "--output-format", "json", "--exit-zero",
                             "--no-cache", "."], cwd=root, capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        raise SystemExit(f"ruff failed ({result.returncode}): {result.stderr.strip()[:2000]}")
    return json.loads(result.stdout or "[]")


def ruff_version() -> str:
    result = subprocess.run([sys.executable, "-m", "ruff", "--version"], capture_output=True, text=True)
    return result.stdout.strip().removeprefix("ruff ")


def relpath(filename: str, root: Path = ROOT) -> str:
    path = Path(filename)
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def counts(findings: list[dict], root: Path = ROOT) -> dict[str, dict[str, int]]:
    """{file: {rule: n}}; a syntax error counts under "syntax"."""
    out: dict[str, Counter] = {}
    for f in findings:
        out.setdefault(relpath(f["filename"], root), Counter())[f.get("code") or "syntax"] += 1
    return {k: dict(sorted(v.items())) for k, v in sorted(out.items())}


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


Counts = dict[str, dict[str, int]]


def total(c: Counts) -> int:
    return sum(sum(r.values()) for r in c.values())


def new_findings(current: Counts, baseline: Counts) -> list[tuple[str, str, int, int]]:
    """(file, rule, found, allowed) for every file and rule over its baseline."""
    return [(f, rule, n, int(baseline.get(f, {}).get(rule, 0)))
            for f, rules in current.items() for rule, n in rules.items()
            if n > int(baseline.get(f, {}).get(rule, 0))]


def below_baseline(current: Counts, baseline: Counts) -> list[tuple[str, str, int, int]]:
    """(file, rule, found, allowed) for every baseline entry the tree has fewer findings than (a fix not yet
    recorded in the baseline)."""
    return [(f, rule, int(current.get(f, {}).get(rule, 0)), int(n))
            for f, rules in sorted(baseline.items()) for rule, n in sorted(rules.items())
            if int(current.get(f, {}).get(rule, 0)) < int(n)]


def lowered(current: dict[str, dict[str, int]], baseline: dict[str, dict[str, int]]) -> dict[str, dict[str, int]]:
    """The baseline lowered to the tree's counts, never raised: min(baseline, current) per file and rule."""
    out = {}
    for f, rules in baseline.items():
        kept = {r: min(int(n), current.get(f, {}).get(r, 0)) for r, n in rules.items()}
        kept = {r: n for r, n in kept.items() if n > 0}
        if kept:
            out[f] = dict(sorted(kept.items()))
    return dict(sorted(out.items()))


def grown(new: dict[str, dict[str, int]], old: dict[str, dict[str, int]]) -> list[str]:
    """How `new` grew against `old`: a file's count for a rule rose, or a rule's total rose (a renamed file may carry
    its entry to its new name, so a new file's entry is allowed while the rule's total does not rise)."""
    problems = []
    for f, rules in sorted(new.items()):
        if f not in old:
            continue
        for rule, n in sorted(rules.items()):
            if int(n) > int(old[f].get(rule, 0)):
                problems.append(f"{f} {rule}: {old[f].get(rule, 0)} -> {n}")
    total_new, total_old = Counter(), Counter()
    for rules in new.values():
        total_new.update({r: int(n) for r, n in rules.items()})
    for rules in old.values():
        total_old.update({r: int(n) for r, n in rules.items()})
    for rule in sorted(total_new):
        if total_new[rule] > total_old[rule]:
            problems.append(f"rule {rule} in total: {total_old[rule]} -> {total_new[rule]}")
    return problems


def tracked_python(root: Path = ROOT) -> list[str]:
    result = subprocess.run(["git", "ls-files", "-z", "--", "*.py"], cwd=root, capture_output=True, check=True)
    return sorted(p for p in result.stdout.decode("utf-8").split("\0") if p)


def legacy(path: Path = LEGACY) -> set[str]:
    if not path.is_file():
        return set()
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")}


def pyright_scope(files: list[str]) -> list[str]:
    return [f for f in files if f.startswith(PYRIGHT_SCOPE) or f in PYRIGHT_FILES]


def new_modules(files: list[str], old: set[str]) -> list[str]:
    return [f for f in pyright_scope(files) if f not in old]


def git(*args: str, cwd: Path = ROOT) -> str | None:
    """A git command's stripped output, or None when it fails."""
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


ZERO_SHA = "0" * 40


def compare_base(landing: str, pr_base: str = "", before: str = "", cwd: Path = ROOT) -> str | None:
    """The commit the baselines are compared with: HEAD's merge base with the pull request's base, else with the
    landing branch, so every commit since the branch left it is in the range (a push's earlier commits and earlier
    pushes included). On the landing branch itself (the merge base is HEAD) it is the push's previous tip when that
    is an ancestor, else HEAD's first parent. None when no base is found (the gate then fails)."""
    head = git("rev-parse", "HEAD", cwd=cwd)
    ref = pr_base or landing
    base = git("merge-base", "HEAD", ref, cwd=cwd) if head and ref else None
    if base is None or base != head:
        return base
    ancestor = git("merge-base", "--is-ancestor", before, "HEAD", cwd=cwd) is not None if before else False
    if before not in ("", ZERO_SHA, head) and ancestor:
        return before
    return git("rev-parse", "--verify", "--quiet", "HEAD^1", cwd=cwd)


def fingerprints(findings: list[dict], root: Path, renamed: dict[str, str] | None = None) -> Counter:
    """Each finding as (file, rule, message with its numbers replaced): a finding keeps its fingerprint when lines
    move or a long line changes length, and a swap (one unused import fixed, another added) changes it. `renamed`
    maps a file's old path to its new one."""
    renamed = renamed or {}
    out: Counter = Counter()
    for f in findings:
        path = relpath(f["filename"], root)
        out[(renamed.get(path, path), f.get("code") or "syntax", re.sub(r"\d+", "N", f.get("message") or ""))] += 1
    return out


def renames(base: str, cwd: Path = ROOT) -> dict[str, str]:
    """Old path -> new path for the files git sees renamed between `base` and HEAD's tree."""
    out = git("diff", "--name-status", "-M", "--diff-filter=R", base, "HEAD", cwd=cwd) or ""
    return {old: new for _, old, new in (line.split("\t") for line in out.splitlines() if line.count("\t") == 2)}


def since(base: str, root: Path = ROOT) -> list[str]:
    """What grew since `base`: findings of the tree that the base's tree did not have (both measured with this tree's
    ruff configuration), and the committed baseline and pyright legacy list against the base's (the base's own
    findings and modules when it has no baseline yet). Growth in any commit after the base is seen."""
    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="lint-base-") as tmp:
        tree = Path(tmp) / "base"
        if git("worktree", "add", "--detach", str(tree), base, cwd=root) is None:
            return [f"cannot check out the base {base}"]
        try:
            (tree / "pyproject.toml").write_bytes((root / "pyproject.toml").read_bytes())
            old_findings = ruff_findings(tree)
            old_counts = counts(old_findings, tree)
            old_prints = fingerprints(old_findings, tree, renames(base, root))
            old_baseline = tree / ".github" / BASELINE.name
            old_legacy_file = tree / ".github" / LEGACY.name
            old_legacy = legacy(old_legacy_file) if old_legacy_file.is_file() else \
                set(pyright_scope(tracked_python(tree)))
            old_files = load(old_baseline).get("files", {}) if old_baseline.is_file() else old_counts
        finally:
            git("worktree", "remove", "--force", str(tree), cwd=root)
    new_prints = fingerprints(ruff_findings(root), root)
    for key, n in sorted(new_prints.items()):
        if n > old_prints.get(key, 0):
            f, rule, message = key
            problems.append(f"new finding since the base: {f} {rule} {message} ({old_prints.get(key, 0)} -> {n})")
    new_files = load(root / ".github" / BASELINE.name).get("files", {})
    problems += [f"the lint baseline grew: {p}" for p in grown(new_files, old_files)]
    problems += [f"{LEGACY.name} gained {m}" for m in sorted(legacy(root / ".github" / LEGACY.name) - old_legacy)]
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check")
    c.add_argument("--baseline", type=Path, default=BASELINE)
    u = sub.add_parser("update")
    u.add_argument("--baseline", type=Path, default=BASELINE)
    u.add_argument("--rename", nargs=2, action="append", metavar=("OLD", "NEW"), default=[])
    u.add_argument("--init", action="store_true", help="write the tree's counts as the first baseline")
    s = sub.add_parser("shrink-only")
    s.add_argument("--old", type=Path, required=True, help="the baseline before this change")
    s.add_argument("--baseline", type=Path, default=BASELINE)
    s.add_argument("--old-legacy", type=Path, help="the pyright legacy list before this change")
    s.add_argument("--legacy", type=Path, default=LEGACY)
    sub.add_parser("new-modules")
    b = sub.add_parser("base")
    b.add_argument("--landing", required=True, help="the landing branch's ref, e.g. origin/claude/freeze-int6")
    b.add_argument("--pr-base", default="", help="a pull request's base commit (replaces --landing)")
    b.add_argument("--before", default="", help="the push's previous tip (used on the landing branch itself)")
    n = sub.add_parser("since")
    n.add_argument("--base", required=True, help="the commit to compare with (`base` prints it)")
    args = parser.parse_args(argv)

    if args.command == "since":
        problems = since(args.base)
        for p in problems:
            print(f"FAIL: {p}")
        if problems:
            print("Nothing may grow after the merge base with the landing branch: fix the finding or type the module.")
            return 1
        print(f"OK: nothing grew since {args.base} (findings, ruff baseline, pyright legacy list)")
        return 0
    if args.command == "base":
        base = compare_base(args.landing, args.pr_base, args.before)
        if base is None:
            print(f"FAIL: no merge base with {args.pr_base or args.landing}: the baselines cannot be compared "
                  "(fetch the landing branch, or set LANDING_BRANCH in the workflow)", file=sys.stderr)
            return 1
        print(base)
        return 0

    if args.command == "new-modules":
        print("\n".join(new_modules(tracked_python(), legacy())))
        return 0
    if args.command == "shrink-only":
        old = load(args.old).get("files") if args.old.is_file() else None
        problems = [] if old is None else grown(load(args.baseline).get("files", {}), old)
        if args.old_legacy is not None and args.old_legacy.is_file():
            added = sorted(legacy(args.legacy) - legacy(args.old_legacy))
            problems += [f"{args.legacy.name} gained {f}" for f in added]
        for p in problems:
            print(f"FAIL: the lint baseline grew: {p}")
        if problems:
            print("The baselines may only shrink: fix the finding (or type the module) instead.")
            return 1
        print("OK: the lint baselines did not grow" + ("" if old is not None else " (no earlier baseline)"))
        return 0

    data = load(args.baseline)
    current = counts(ruff_findings())
    version = ruff_version()
    if args.command == "update":
        if args.init or not data:
            files = current
        else:
            files = dict(data.get("files", {}))
            for old_name, new_name in args.rename:
                if old_name in files:
                    files[new_name] = files.pop(old_name)
            files = lowered(current, files)
        write(args.baseline, {"ruff": version, "files": files})
        print(f"{args.baseline.name}: {total(files)} findings in {len(files)} files")
        return 0

    if data.get("ruff") and data["ruff"] != version:
        print(f"WARNING: the baseline was measured with ruff {data['ruff']}, this is ruff {version}; "
              "install the lock's dev group (uv.lock) for a like-for-like count")
    baseline = data.get("files", {})
    over = new_findings(current, baseline)
    slack = below_baseline(current, baseline)
    if not over and not slack:
        print(f"OK: no new ruff findings ({total(current)} known; the baseline equals the tree)")
        return 0
    for f, rule, n, allowed in slack:
        print(f"FAIL: {f} has {n} {rule} findings, its baseline is {allowed}: lower it in this commit")
    if slack:
        print(f"{len(slack)} file/rule pairs under the baseline: run `python scripts/lint_ratchet.py update`, commit "
              ".github/ruff_baseline.json with the fix (slack would hide a later finding of the same rule).")
    if not over:
        return 1
    flagged = {(f, rule) for f, rule, _, _ in over}
    findings = ruff_findings()
    for f, rule, n, allowed in over:
        print(f"FAIL: {f} has {n} {rule} findings, its baseline is {allowed}:")
        for x in findings:
            if (relpath(x["filename"]), x.get("code") or "syntax") == (f, rule):
                loc = x.get("location") or {}
                print(f"  {f}:{loc.get('row')}:{loc.get('column')}: {rule} {x.get('message')}")
    print(f"{len(flagged)} file/rule pairs over the baseline. Fix the new finding (`ruff check <file>` shows each); "
          "the baseline only shrinks.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
