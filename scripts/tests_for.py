"""Which test files belong to a subsystem, so one subsystem's tests can be run alone, and a fast tier of them.

The tests live in one flat folder named by release and fix. Nothing is moved or marked: this reads what each test
file imports and looks the modules up in .github/architecture_layers.json (docs/architecture-layers.md), so the
answer follows the code. A test file belongs to every subsystem it imports a module of, at module level or inside a
test, directly or through another file under tests/ it imports (the shared rigs live in test files). A file that
imports only scripts/ or deployment/ belongs to "tooling"; one that imports nothing of ours (it reads source text or
documents) to "unassigned".

Nearly every file imports the settings or the database, so `platform` by any import is most of the suite. `--primary`
keeps a file only under the subsystem it imports the most modules of (every one of them on a tie): the files that are
chiefly about that subsystem.

The fast tier is the files whose measured CI time in .github/ci_shard_timings.json is under `--max-seconds` (the
file's summed test time on one Linux runner). A file with no measured row is left out of the fast tier: its time is
not known. The timings hold a row only for the files that existed when they were last refreshed, so the fast tier is
a share of the MEASURED files, not of the suite: stderr says how many of the selected files have no time, and
`summary` has a column for them.

Usage (standard library only, read-only, no network; prints one path per line, ready for pytest):
  python scripts/tests_for.py graphics                    every test file that imports a graphics module
  python scripts/tests_for.py graphics --primary          only the files that are chiefly about graphics
  python scripts/tests_for.py publishing --fast           the subsystem's fast tier
  python scripts/tests_for.py fast [--max-seconds 3]      the whole suite's fast tier
  python scripts/tests_for.py summary                     per subsystem: files, primary files, fast files, seconds
  python scripts/tests_for.py map                         the whole mapping as JSON: file -> {subsystem: modules}
  python -m pytest $(python scripts/tests_for.py publishing --fast) -q
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

try:
    from scripts import layer_ratchet
except ModuleNotFoundError:   # run by hand: only scripts/ is on the path, so the root is added
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from scripts import layer_ratchet

ROOT = Path(__file__).resolve().parent.parent
TIMINGS = ROOT / ".github" / "ci_shard_timings.json"
TESTS = "tests"
FAST_SECONDS = 3.0
TOOLING = "tooling"          # a test of scripts/ or deployment/, which no subsystem owns
UNASSIGNED = "unassigned"    # a test that imports nothing of ours
TOOL_PACKAGES = ("scripts", "deployment")


def files_under_tests(root: Path = ROOT) -> dict[str, Path]:
    """Every Python file under tests/ by its path from the root, with forward slashes. Helpers are included (a test
    reaches its subsystems through them); `is_test` tells the files pytest collects."""
    folder = root / TESTS
    return {p.relative_to(root).as_posix(): p for p in sorted(folder.rglob("*.py")) if "__pycache__" not in p.parts}


def is_test(path: str) -> bool:
    return path.rsplit("/", 1)[-1].startswith("test_")


def _helper_imports(statements: list, path: str, files: set[str]) -> set[str]:
    """The other files under tests/ this one imports (`from tests.test_x import rig`, `from .support import y`),
    from the file's import statements."""
    package = path.split("/")[:-1]
    found: set[str] = set()

    def add(dotted: list[str]) -> None:
        for end in range(len(dotted), 0, -1):
            for candidate in ("/".join(dotted[:end]) + ".py", "/".join(dotted[:end]) + "/__init__.py"):
                if candidate in files and candidate != path:
                    found.add(candidate)
                    return

    for node in statements:
        if isinstance(node, ast.Import):
            for alias in node.names:
                add(alias.name.split(".") if alias.name.startswith(TESTS + ".") else [TESTS, *alias.name.split(".")])
        elif isinstance(node, ast.ImportFrom):
            module = (node.module or "").split(".") if node.module else []
            if node.level:
                base = package[:len(package) - (node.level - 1)] if node.level - 1 <= len(package) else None
            elif module[:1] == [TESTS]:
                base = []
            else:
                base = [TESTS]                           # `from test_x import rig`: tests/ itself is on the path
            if base is None:
                continue
            for alias in node.names:
                add(base + module + [alias.name])
    return found


def _tooling(statements: list) -> bool:
    for node in statements:
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
            [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else []
        if any(n.split(".")[0] in TOOL_PACKAGES for n in names):
            return True
    return False


def file_modules(sources: dict[str, str], names: set[str]) -> dict[str, tuple[set[str], bool]]:
    """For every file under tests/ (path -> source): the application modules it imports, its helpers' included, and
    whether it imports scripts/ or deployment/."""
    direct: dict[str, set[str]] = {}
    helpers: dict[str, set[str]] = {}
    tooling: dict[str, bool] = {}
    paths = set(sources)
    for path, source in sources.items():
        tree = ast.parse(source)                         # parsed once, and its statements read once, for all three
        found = layer_ratchet.import_statements(tree)
        statements = [node for node, _in_function, _type_only in found]
        direct[path] = {t for t, _line, _lazy in layer_ratchet.imports(
            tree, names, statements=found, dynamic=layer_ratchet.may_load_by_name(source))}
        helpers[path] = _helper_imports(statements, path, paths)
        tooling[path] = _tooling(statements)

    def reach(path: str, seen: set[str]) -> None:
        if path not in seen:
            seen.add(path)
            for other in helpers[path]:
                reach(other, seen)

    out = {}
    for path in sources:
        seen: set[str] = set()
        reach(path, seen)
        out[path] = ({m for p in seen for m in direct[p]}, any(tooling[p] for p in seen))
    return out


def subsystems(imported: set[str], tooling: bool, mapping: dict) -> dict[str, int]:
    """How many modules of each subsystem a test file imports; tooling or unassigned when it imports none."""
    rows = mapping.get("modules", {})
    count: dict[str, int] = {}
    for module in imported:
        sub = rows.get(module, {}).get("subsystem")
        if sub:
            count[sub] = count.get(sub, 0) + 1
    if not count:
        return {TOOLING if tooling else UNASSIGNED: 1}
    return dict(sorted(count.items()))


def build(root: Path = ROOT, mapping: dict | None = None) -> dict[str, dict[str, int]]:
    """The mapping: every collected test file -> {subsystem: how many of its modules the file imports}."""
    mapping = layer_ratchet.load(layer_ratchet.MAPPING) if mapping is None else mapping
    files = files_under_tests(root)
    sources = {path: p.read_text(encoding="utf-8") for path, p in files.items()}
    found = file_modules(sources, set(layer_ratchet.modules(root)))
    return {path: subsystems(*found[path], mapping) for path in sorted(files) if is_test(path)}


def primary(count: dict[str, int]) -> set[str]:
    """The subsystem(s) a file imports the most modules of."""
    return {sub for sub, n in count.items() if n == max(count.values())}


def select(table: dict[str, dict[str, int]], subsystem: str | None, only_primary: bool = False) -> list[str]:
    """The test files of one subsystem (None: every file)."""
    return [path for path, count in table.items()
            if subsystem is None or subsystem in (primary(count) if only_primary else count)]


def seconds(timings: dict) -> dict[str, float]:
    return {path: float(row["seconds"]) for path, row in timings.get("files", {}).items() if "seconds" in row}


def fast(paths: list[str], measured: dict[str, float], limit: float = FAST_SECONDS) -> tuple[list[str], list[str]]:
    """(the files measured under the limit, the files with no measured time)."""
    return [p for p in paths if p in measured and measured[p] < limit], [p for p in paths if p not in measured]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("what", help="a subsystem's name, or: fast, summary, map")
    parser.add_argument("--fast", action="store_true", help="only the files measured under --max-seconds")
    parser.add_argument("--primary", action="store_true", help="only the files chiefly about the subsystem")
    parser.add_argument("--max-seconds", type=float, default=FAST_SECONDS)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--mapping", type=Path, default=layer_ratchet.MAPPING)
    parser.add_argument("--timings", type=Path, default=TIMINGS)
    args = parser.parse_args(argv)
    mapping = layer_ratchet.load(args.mapping)
    table = build(args.root, mapping)
    measured = seconds(layer_ratchet.load(args.timings))
    known = [*mapping.get("subsystems", {}), TOOLING, UNASSIGNED]
    if args.what == "map":
        print(json.dumps(table, indent=1, sort_keys=True))
        return 0
    if args.what == "summary":
        print(f"{'subsystem':12} {'files':>6} {'primary':>8} {'fast':>6} {'no time':>8} {'CI seconds':>11}")
        for sub in [*known, None]:
            paths = select(table, sub)
            quick, unknown = fast(paths, measured, args.max_seconds)
            print(f"{sub or 'ALL':12} {len(paths):6} {len(select(table, sub, True)) if sub else len(paths):8} "
                  f"{len(quick):6} {len(unknown):8} {sum(measured.get(p, 0.0) for p in paths):11.0f}")
        print("fast: measured under the limit; no time: no row in the timings, so not in the fast tier and not in "
              "the seconds")
        return 0
    if args.what != "fast" and args.what not in known:
        print(f"{args.what!r} is no subsystem. Known: {', '.join(known)}; or fast, summary, map.", file=sys.stderr)
        return 2
    paths = select(table, None if args.what == "fast" else args.what, args.primary)
    if args.fast or args.what == "fast":
        selected = len(paths)
        paths, unknown = fast(paths, measured, args.max_seconds)
        if unknown:
            print(f"{len(unknown)} files have no measured time and are left out of the fast tier: {len(paths)} fast "
                  f"of the {selected - len(unknown)} measured, {selected} files in all", file=sys.stderr)
    print("\n".join(paths))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
