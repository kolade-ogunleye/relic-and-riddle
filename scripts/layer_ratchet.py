"""The layer gate's ratchet: CI fails when one more import points upward, never on the code as it stands.

docs/architecture-layers.md names five layers, lowest first, and eight subsystems; .github/architecture_layers.json
gives every module of the application (each .py under src/, and main.py) its subsystem and its layer. A module may
import its own layer and the layers below it. An import of a HIGHER layer is an upward import: the lower module can
then no longer be read, tested or moved without the higher one. The tree has many of them, nearly all inside
functions, so the gate counts them and holds the count: .github/layer_baseline.json records how many upward imports
each module makes of each other module, and `check` fails when the tree's total is above the baseline's. It also
fails when a module has no row in the mapping, or the mapping names a module that is gone, so a new file is placed
when it is added and not later.

The mapping is held too, or the count could be lowered by lifting a module a layer instead of removing an import:
the baseline records every module's subsystem and layer and the order of the layers ("placement", "layers"), and
`check` fails when the mapping differs from that record in any way: a module placed, removed, moved to another layer
or subsystem, or the layers reordered. `update` writes the record again and prints each difference; a module that
changes layer, and a changed order of layers, need `--allow-move` and the reason, which is kept under "moves".
`since` compares the committed baseline with an earlier commit's, so a baseline that was raised, re-placed, deleted
and written again or edited by hand without its recorded reason fails in CI.

What is counted: every `import` and `from ... import` of an application module, at module level and inside functions
alike (an import inside a function is still a dependency; it only hides it from the load order). One statement that
names two upward modules counts twice. Imports under `if TYPE_CHECKING:` are not counted (nothing is loaded), nor
are imports of anything outside the application. A module loaded by a name written out in the call
(`importlib.import_module("src.config")`, `__import__("src.typography", ...)`) is counted like an import statement;
a name built at run time cannot be read from the source and is not counted.

Sub-commands (standard library only, read-only apart from `update`, no network):
  check [--exact]                     exit 1 when the total rose, or the mapping and the tree's modules differ; prints
                                      the modules that reach up most and the modules reached for most. --exact also
                                      fails when the tree is BELOW the baseline (a removal not yet written down)
  update [--allow-growth REASON] [--allow-move REASON]
                                      write the tree's counts and the mapping's placement as the baseline and print
                                      what changed; refuses a higher total, and a module in another layer, without
                                      the reason, which is kept in the baseline for the reviewer
  since --base REV                    exit 1 when the baseline rose or a module changed layer since REV's baseline
                                      and the baseline holds no new reason for it (CI: REV is the merge base)
  show [SUBSYSTEM]                    the mapping as a table: module, subsystem, layer
"""
from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAPPING = ROOT / ".github" / "architecture_layers.json"
BASELINE = ROOT / ".github" / "layer_baseline.json"
PACKAGE = "src"          # the application's package; its modules are named without it ("graphics", not "src.graphics")
ENTRY = "main"           # main.py at the root, the coordinator
TOP = 10                 # how many offenders `check` prints

Edges = dict[str, dict[str, int]]


def tracked(root: Path = ROOT) -> set[str] | None:
    """The .py files git tracks under `root`, by their path from it; None when git cannot say (no git, no
    repository)."""
    try:
        done = subprocess.run(["git", "ls-files", "-z", "--", "*.py"], cwd=root, capture_output=True, text=True,
                              encoding="utf-8")
    except OSError:
        return None
    return {p for p in done.stdout.split("\0") if p} if done.returncode == 0 else None


def modules(root: Path = ROOT, tracked_only: bool = False) -> dict[str, Path]:
    """Every application module by its name: main.py as "main", src/a.py as "a", src/p/b.py as "p.b".
    `tracked_only` leaves out a file git does not track (a stray file on a machine that only runs the code is not
    the repository's module); it changes nothing where git cannot say."""
    found: dict[str, Path] = {}
    src = root / PACKAGE
    known = tracked(root) if tracked_only else None
    for path in sorted(src.rglob("*.py")) if src.is_dir() else []:
        if known is not None and path.relative_to(root).as_posix() not in known:
            continue
        parts = path.relative_to(src).with_suffix("").parts
        if "__pycache__" in parts:
            continue
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if parts:
            found[".".join(parts)] = path
    if (root / f"{ENTRY}.py").is_file() and (known is None or f"{ENTRY}.py" in known):
        found[ENTRY] = root / f"{ENTRY}.py"
    return found


def _known(dotted: str, names: set[str]) -> str | None:
    """The application module a dotted name is, or is inside: "graphics.render" is the module "graphics"."""
    parts = dotted.split(".")
    for end in range(len(parts), 0, -1):
        if ".".join(parts[:end]) in names:
            return ".".join(parts[:end])
    return None


def _targets(node: ast.Import | ast.ImportFrom, names: set[str], package: tuple[str, ...] | None) -> list[str]:
    """The application modules one import statement names. `package` is the importing module's own package inside
    src (() for a module directly in src), or None for a file outside it, where a relative import is not ours."""
    out: list[str] = []
    if isinstance(node, ast.Import):
        for alias in node.names:
            if alias.name == ENTRY or alias.name.startswith(ENTRY + "."):
                out.append(ENTRY if ENTRY in names else "")
            elif alias.name.startswith(PACKAGE + "."):
                out.append(_known(alias.name[len(PACKAGE) + 1:], names) or "")
        return [t for t in out if t]
    module = node.module or ""
    if node.level:
        if package is None or node.level - 1 > len(package):
            return []
        base = ".".join(package[:len(package) - (node.level - 1)])
    elif module == PACKAGE or module.startswith(PACKAGE + "."):
        base, module = "", module[len(PACKAGE) + 1:]
    elif module == ENTRY or module.startswith(ENTRY + "."):
        return [ENTRY] if ENTRY in names else []
    else:
        return []
    prefix = ".".join(p for p in (base, module) if p)
    if prefix in names and not _is_package(prefix, names):
        return [prefix]                                  # from src.graphics import render: one module, graphics
    for alias in node.names:                             # from src import a, b / from .p import c: each name on its own
        target = _known(".".join(p for p in (prefix, alias.name) if p), names)
        if target:
            out.append(target)
    return out


def _is_package(name: str, names: set[str]) -> bool:
    return any(other.startswith(name + ".") for other in names)


def _runtime_guard(test: ast.expr) -> bool | None:
    """Which branch runs with TYPE_CHECKING false, or None if either can run."""
    if (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING"
            or isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"):
        return False
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        value = _runtime_guard(test.operand)
        return None if value is None else not value
    if isinstance(test, ast.BoolOp):
        decisive = isinstance(test.op, ast.Or)
        values = [_runtime_guard(value) for value in test.values]
        if decisive in values:
            return decisive
        if None not in values:
            return not decisive
    return None


_BLOCKS = ("body", "orelse", "finalbody", "handlers", "cases")   # where a statement holds other statements
ImportNode = ast.Import | ast.ImportFrom


def import_statements(tree: ast.AST) -> list[tuple[ImportNode, bool, bool]]:
    """Every import statement of a parsed file: (statement, inside a function, under `if TYPE_CHECKING:`). An import
    is a statement, so only statements are visited, never the expressions inside them: one cheap pass a file."""
    found: list[tuple[ImportNode, bool, bool]] = []

    def walk(statements: list, in_function: bool, type_only: bool) -> None:
        for node in statements:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                found.append((node, in_function, type_only))
                continue
            inside = in_function or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            if isinstance(node, ast.If):
                guard = _runtime_guard(node.test)
                walk(node.body, inside, type_only or guard is False)
                walk(node.orelse, inside, type_only or guard is True)
                continue
            for block in _BLOCKS:
                children = getattr(node, block, None)
                if isinstance(children, list):
                    walk(children, inside, type_only)

    walk(getattr(tree, "body", []), False, False)
    return found


DYNAMIC = ("import_module", "__import__")   # the calls that load a module by name


def may_load_by_name(source: str) -> bool:
    """Whether a file's text can hold a load by name at all; only then are its expressions read."""
    return any(word in source for word in DYNAMIC)


def _dynamic_target(call: ast.Call, names: set[str], package: tuple[str, ...] | None) -> str | None:
    """The application module a call loads by a name written out in it, or None: not such a call, not ours, or the
    name is built at run time."""
    func = call.func
    called = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
    if called not in DYNAMIC or not call.args:
        return None
    first = call.args[0]
    if not isinstance(first, ast.Constant) or not isinstance(first.value, str):
        return None
    name = first.value
    if name == ENTRY or name.startswith(ENTRY + "."):
        return ENTRY if ENTRY in names else None
    if name.startswith("."):                             # import_module(".x", __package__): from the file's package
        level = len(name) - len(name.lstrip("."))
        if called != "import_module" or package is None or level - 1 > len(package):
            return None
        name = ".".join([*package[:len(package) - (level - 1)], name[level:]])
    elif name == PACKAGE or name.startswith(PACKAGE + "."):
        name = name[len(PACKAGE) + 1:]
    else:
        return None
    return _known(name, names) if name else None


def _dynamic(tree: ast.AST, names: set[str], package: tuple[str, ...] | None) -> list[tuple[str, int, bool]]:
    found: list[tuple[str, int, bool]] = []

    def walk(node: ast.AST, in_function: bool) -> None:
        if isinstance(node, ast.If) and (guard := _runtime_guard(node.test)) is not None:
            children = [node.test, *(node.body if guard else node.orelse)]
        else:
            children = ast.iter_child_nodes(node)
        for child in children:
            if isinstance(child, ast.Call):
                target = _dynamic_target(child, names, package)
                if target:
                    found.append((target, child.lineno, in_function))
            walk(child, in_function or isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)))

    walk(tree, False)
    return found


def imports(source: str | ast.AST, names: set[str], package: tuple[str, ...] | None = None, *,
            statements: list[tuple[ImportNode, bool, bool]] | None = None,
            dynamic: bool | None = None) -> list[tuple[str, int, bool]]:
    """Every import of an application module in one file's source (or its parsed tree): (module, line, inside a
    function), in the file's order. `statements` is `import_statements` of the same tree when the caller has it
    already; `dynamic` says whether to look for loads by name (default: when the text can hold one; always for a
    tree given without its text)."""
    tree = ast.parse(source) if isinstance(source, str) else source
    if dynamic is None:
        dynamic = may_load_by_name(source) if isinstance(source, str) else True
    found = [(t, node.lineno, in_function)
             for node, in_function, type_only in (import_statements(tree) if statements is None else statements)
             if not type_only for t in _targets(node, names, package)]
    if dynamic:
        found = sorted(found + _dynamic(tree, names, package), key=lambda row: row[1])
    return found


def graph(root: Path = ROOT) -> Edges:
    """How often each application module imports each other one, function-level imports included."""
    mods = modules(root)
    names = set(mods)
    edges: Edges = {}
    for name, path in mods.items():
        inside = path.parent.relative_to(root / PACKAGE).parts if name != ENTRY else None
        count = Counter(t for t, _line, _lazy in imports(path.read_text(encoding="utf-8"), names, inside) if t != name)
        if count:
            edges[name] = dict(sorted(count.items()))
    return edges


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def write(path: Path, data: dict) -> None:
    path.write_bytes((json.dumps(data, indent=1, sort_keys=True) + "\n").encode("utf-8"))


def ranks(mapping: dict) -> dict[str, int]:
    """Each layer's height by name; the mapping lists the layers lowest first."""
    return {layer["name"]: height for height, layer in enumerate(mapping.get("layers", []), start=1)}


def mapping_problems(mapping: dict, names: set[str]) -> list[str]:
    """What stops the count from meaning anything: a module without a row, a row without a module, an unknown
    subsystem or layer."""
    rows = mapping.get("modules", {})
    layers, subsystems = ranks(mapping), mapping.get("subsystems", {})
    problems = [f"{name}: not in the mapping (give it a subsystem and a layer in .github/architecture_layers.json)"
                for name in sorted(names - set(rows))]
    problems += [f"{name}: in the mapping, but there is no such module (remove its row)"
                 for name in sorted(set(rows) - names)]
    for name, row in sorted(rows.items()):
        if row.get("layer") not in layers:
            problems.append(f"{name}: unknown layer {row.get('layer')!r}")
        if row.get("subsystem") not in subsystems:
            problems.append(f"{name}: unknown subsystem {row.get('subsystem')!r}")
    return problems


def upward(edges: Edges, mapping: dict) -> Edges:
    """The imports that point from a lower layer to a higher one. Modules the mapping does not place are left out
    (`mapping_problems` reports them)."""
    height = {name: ranks(mapping).get(row.get("layer"), 0) for name, row in mapping.get("modules", {}).items()}
    out: Edges = {}
    for importer, targets in edges.items():
        low = height.get(importer, 0)
        up = {t: n for t, n in targets.items() if low and low < height.get(t, 0)}
        if up:
            out[importer] = up
    return out


def total(edges: Edges) -> int:
    return sum(n for targets in edges.values() for n in targets.values())


def risen(current: Edges, baseline: Edges) -> list[tuple[str, str, int, int]]:
    """(importer, imported, now, baseline) for every pair with more upward imports than its baseline."""
    return [(a, b, n, baseline.get(a, {}).get(b, 0)) for a, targets in sorted(current.items())
            for b, n in sorted(targets.items()) if n > baseline.get(a, {}).get(b, 0)]


def offenders(edges: Edges, top: int = TOP) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    """The modules that reach up most, and the modules reached for most, largest first."""
    reaching = Counter({a: sum(targets.values()) for a, targets in edges.items()})
    reached: Counter = Counter()
    for targets in edges.values():
        reached.update(targets)

    def order(count: Counter) -> list[tuple[str, int]]:
        return sorted(count.items(), key=lambda kv: (-kv[1], kv[0]))[:top]

    return order(reaching), order(reached)


def check(edges: Edges, mapping: dict, baseline: dict, names: set[str], exact: bool = False) -> list[str]:
    problems = mapping_problems(mapping, names)
    now = upward(edges, mapping)
    was = baseline.get("upward", {})
    if total(now) > total(was):
        problems.append(f"{total(now)} upward imports, the baseline holds {total(was)}. New or more often:")
        problems += [f"  {a} imports {b} ({_layers(mapping, a, b)}): {n}, baseline {old}"
                     for a, b, n, old in risen(now, was)]
        problems.append("Import a module of the same or a lower layer, or pass what is needed in as an argument.")
    elif exact and total(now) < total(was):
        problems.append(f"{total(now)} upward imports, the baseline still holds {total(was)}: "
                        "run `python scripts/layer_ratchet.py update` and commit it")
    return problems


def placement(mapping: dict) -> dict[str, str]:
    """Where the mapping puts each module, as the baseline records it: "subsystem/layer"."""
    return {name: f"{row.get('subsystem')}/{row.get('layer')}"
            for name, row in sorted(mapping.get("modules", {}).items())}


def layer_order(mapping: dict) -> list[str]:
    return [layer["name"] for layer in mapping.get("layers", [])]


def _layer(place: str) -> str:
    return place.rsplit("/", 1)[-1]


def placement_changes(mapping: dict, baseline: dict) -> dict[str, list]:
    """How the mapping differs from the placement the baseline records. "placed" and "removed" are (module, place),
    "moved" (another layer) and "regrouped" (another subsystem only) are (module, recorded, now), and "layers" is
    [(recorded order, order now)] when the order of the layers differs. A baseline with no record yet has every
    module as "placed"."""
    was, now = baseline.get("placement", {}), placement(mapping)
    changed = [(name, was[name], now[name]) for name in sorted(set(was) & set(now)) if was[name] != now[name]]
    old_order, order = baseline.get("layers"), layer_order(mapping)
    return {"placed": [(name, now[name]) for name in sorted(set(now) - set(was))],
            "removed": [(name, was[name]) for name in sorted(set(was) - set(now))],
            "moved": [c for c in changed if _layer(c[1]) != _layer(c[2])],
            "regrouped": [c for c in changed if _layer(c[1]) == _layer(c[2])],
            "layers": [(old_order, order)] if old_order is not None and old_order != order else []}


UPDATE = "python scripts/layer_ratchet.py update"


def placement_problems(mapping: dict, baseline: dict) -> list[str]:
    """Why `check` fails on the mapping itself: it must be the placement the baseline records, so that moving a
    module (which changes what counts as upward) goes through `update` and is seen."""
    if "placement" not in baseline or "layers" not in baseline:
        return [f"the baseline does not record where the modules are placed: run `{UPDATE}` and commit it"]
    changes = placement_changes(mapping, baseline)
    problems = [f"{name}: placed in the mapping ({place}), not yet in the baseline: run `{UPDATE}` and commit it"
                for name, place in changes["placed"]]
    problems += [f"{name}: gone from the mapping, the baseline still records it ({place}): run `{UPDATE}` and "
                 "commit it" for name, place in changes["removed"]]
    problems += [f"{name}: the mapping says {now}, the baseline records {was}: a module changes layer only through "
                 f"`{UPDATE} --allow-move \"<reason>\"`" for name, was, now in changes["moved"]]
    problems += [f"{name}: the mapping says {now}, the baseline records {was}: run `{UPDATE}` and commit it"
                 for name, was, now in changes["regrouped"]]
    problems += [f"the layers are {', '.join(now)}; the baseline records {', '.join(was)}: their order changes only "
                 f"through `{UPDATE} --allow-move \"<reason>\"`" for was, now in changes["layers"]]
    return problems


def with_placement(data: dict, mapping: dict, baseline: dict, reason: str = "") -> tuple[dict, list[str]]:
    """`data` (a baseline from `updated`) with the mapping's placement recorded, and one line for each difference
    from the earlier record. Raises ValueError when a module changed layer, or the layers changed order, and no
    reason is given; with one, each such change is kept under "moves"."""
    changes = placement_changes(mapping, baseline)
    first = "placement" not in baseline
    lines = [f"moved: {name} {was} -> {now}" for name, was, now in changes["moved"]]
    lines += [f"layers: {', '.join(was)} -> {', '.join(now)}" for was, now in changes["layers"]]
    if lines and not reason.strip():
        raise ValueError("a module's layer and the order of the layers decide what counts as upward: they are not "
                         "changed without --allow-move and the reason:\n" + "\n".join("  " + line for line in lines))
    moves = list(baseline.get("moves", []))
    moves += [{"module": name, "from": was, "to": now, "reason": reason.strip()} for name, was, now in changes["moved"]]
    moves += [{"layers": now, "from": was, "reason": reason.strip()} for was, now in changes["layers"]]
    if first:
        lines.append(f"placement recorded for the first time: {len(placement(mapping))} modules")
    else:
        lines += [f"placed: {name} ({place})" for name, place in changes["placed"]]
        lines += [f"removed: {name} ({place})" for name, place in changes["removed"]]
        lines += [f"regrouped: {name} {was} -> {now}" for name, was, now in changes["regrouped"]]
    out = {**data, "layers": layer_order(mapping), "placement": placement(mapping)}
    if moves:
        out["moves"] = moves
    return out, lines


def count_changes(now: Edges, was: Edges) -> list[str]:
    """One line for each pair of modules whose number of upward imports differs between two baselines."""
    pairs = sorted({(a, b) for edges in (now, was) for a, targets in edges.items() for b in targets})
    return [f"{a} imports {b}: {was.get(a, {}).get(b, 0)} -> {now.get(a, {}).get(b, 0)}" for a, b in pairs
            if was.get(a, {}).get(b, 0) != now.get(a, {}).get(b, 0)]


def since(old: dict | None, new: dict) -> list[str]:
    """What rose or moved between an earlier commit's baseline (None: it had none, the gate starts here) and this
    one without a reason recorded since. `update` cannot be talked out of a reason by deleting the baseline first,
    nor the file edited by hand: the earlier commit still holds what was recorded."""
    if old is None:
        return []
    if not new:
        return ["the layer baseline is gone or empty; the earlier commit has one"]
    problems = []
    was, now = total(old.get("upward", {})), total(new.get("upward", {}))
    fresh = [g for g in new.get("growth", []) if g not in old.get("growth", [])
             and isinstance(g.get("reason"), str) and g["reason"].strip()]
    if now > was and not any(g.get("to", 0) >= now for g in fresh):
        problems.append(f"the baseline's total rose from {was} to {now} with no reason recorded since: only "
                        f"`{UPDATE} --allow-growth \"<reason>\"` raises it")
    if "placement" in old:
        if "placement" not in new or "layers" not in new:
            return problems + ["the baseline no longer records where the modules are placed; the earlier commit's did"]
        moves = [m for m in new.get("moves", []) if m not in old.get("moves", [])
                 and isinstance(m.get("reason"), str) and m["reason"].strip()]
        for name in sorted(set(old["placement"]) & set(new["placement"])):
            before, after = old["placement"][name], new["placement"][name]
            if _layer(before) != _layer(after) and not any(
                    m.get("module") == name and m.get("to") == after for m in moves):
                problems.append(f"{name} moved from {before} to {after} with no reason recorded since: only "
                                f"`{UPDATE} --allow-move \"<reason>\"` moves it")
        if old.get("layers") != new.get("layers") and not any(m.get("layers") == new.get("layers") for m in moves):
            problems.append(f"the layers changed from {old.get('layers')} to {new.get('layers')} with no reason "
                            "recorded since")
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


def _layers(mapping: dict, importer: str, imported: str) -> str:
    rows = mapping.get("modules", {})
    return f"{rows.get(importer, {}).get('layer')} -> {rows.get(imported, {}).get('layer')}"


def updated(edges: Edges, mapping: dict, baseline: dict, reason: str = "") -> dict:
    """The baseline for this tree. Raises ValueError when the total would rise and no reason is given."""
    now = upward(edges, mapping)
    was = total(baseline.get("upward", {}))
    growth = list(baseline.get("growth", []))
    if baseline and total(now) > was:
        if not reason.strip():
            raise ValueError(f"the tree has {total(now)} upward imports, the baseline {was}: the baseline is not "
                             "raised without --allow-growth and the reason")
        growth.append({"from": was, "to": total(now), "reason": reason.strip()})
    data: dict = {"total": total(now), "upward": now}
    if growth:
        data["growth"] = growth
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "update", "show", "since"):
        p = sub.add_parser(name)
        p.add_argument("--root", type=Path, default=ROOT)
        p.add_argument("--mapping", type=Path, default=MAPPING)
        p.add_argument("--baseline", type=Path, default=BASELINE)
        if name == "check":
            p.add_argument("--exact", action="store_true", help="also fail when the tree is below the baseline")
        if name == "update":
            p.add_argument("--allow-growth", metavar="REASON", default="", help="why the total may rise this once")
            p.add_argument("--allow-move", metavar="REASON", default="",
                           help="why a module changes layer, or the layers their order, this once")
        if name == "since":
            p.add_argument("--base", required=True, help="the commit whose baseline this one is compared with")
        if name == "show":
            p.add_argument("subsystem", nargs="?")
    args = parser.parse_args(argv)
    mapping = load(args.mapping)
    if args.command == "show":
        for name, row in sorted(mapping.get("modules", {}).items()):
            if args.subsystem in (None, row.get("subsystem")):
                print(f"{name:28} {row.get('subsystem', ''):12} {row.get('layer', '')}")
        return 0
    if args.command == "since":
        try:
            problems = since(committed(args.base, args.baseline, args.root), load(args.baseline))
        except ValueError as exc:
            problems = [str(exc)]
        for line in problems:
            print(line, file=sys.stderr)
        print(f"layer baseline since {args.base}: " + ("FAILED" if problems else "nothing rose or moved unrecorded"))
        return 1 if problems else 0
    edges = graph(args.root)
    if args.command == "update":
        baseline = load(args.baseline)
        unplaced = mapping_problems(mapping, set(modules(args.root)))
        if unplaced:
            print("the baseline is not written while the mapping and the tree differ:", file=sys.stderr)
            for line in unplaced:
                print("  " + line, file=sys.stderr)
            return 1
        try:
            data = updated(edges, mapping, baseline, args.allow_growth)
            data, lines = with_placement(data, mapping, baseline, args.allow_move)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        write(args.baseline, data)
        was = total(baseline.get("upward", {}))
        print(f"layer baseline: {data['total']} upward imports in {len(data['upward'])} modules"
              + (f" (was {was})" if baseline and was != data["total"] else ""))
        for line in count_changes(data["upward"], baseline.get("upward", {})) if baseline else []:
            print("  " + line)
        for line in lines:
            print("  " + line)
        if baseline and data == baseline:
            print("  nothing changed")
        return 0
    baseline = load(args.baseline)
    now = upward(edges, mapping)
    reaching, reached = offenders(now)
    print(f"upward imports: {total(now)} (baseline {total(baseline.get('upward', {}))}) in {len(now)} of "
          f"{len(modules(args.root))} modules")
    print("reach up most:   " + ", ".join(f"{name} {n}" for name, n in reaching))
    print("reached for most: " + ", ".join(f"{name} {n}" for name, n in reached))
    problems = check(edges, mapping, baseline, set(modules(args.root)), args.exact)
    problems += placement_problems(mapping, baseline)
    for line in problems:
        print(line, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
