"""The layer gate's ratchet: CI fails when one more import points upward, never on the code as it stands.

docs/architecture-layers.md names five layers, lowest first, and eight subsystems; .github/architecture_layers.json
gives every module of the application (each .py under src/, and main.py) its subsystem and its layer. A module may
import its own layer and the layers below it. An import of a HIGHER layer is an upward import: the lower module can
then no longer be read, tested or moved without the higher one. The tree has many of them, nearly all inside
functions, so the gate counts them and holds the count: .github/layer_baseline.json records how many upward imports
each module makes of each other module, and `check` fails when the tree's total is above the baseline's. It also
fails when a module has no row in the mapping, or the mapping names a module that is gone, so a new file is placed
when it is added and not later.

What is counted: every `import` and `from ... import` of an application module, at module level and inside functions
alike (an import inside a function is still a dependency; it only hides it from the load order). One statement that
names two upward modules counts twice. Imports under `if TYPE_CHECKING:` are not counted (nothing is loaded), nor
are modules loaded by name through importlib.

Sub-commands (standard library only, read-only apart from `update`, no network):
  check [--exact]                     exit 1 when the total rose, or the mapping and the tree's modules differ; prints
                                      the modules that reach up most and the modules reached for most. --exact also
                                      fails when the tree is BELOW the baseline (a removal not yet written down)
  update [--allow-growth REASON]      write the tree's counts as the baseline; refuses a higher total without a reason,
                                      which is kept in the baseline for the reviewer
  show [SUBSYSTEM]                    the mapping as a table: module, subsystem, layer
"""
from __future__ import annotations

import argparse
import ast
import json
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


def modules(root: Path = ROOT) -> dict[str, Path]:
    """Every application module by its name: main.py as "main", src/a.py as "a", src/p/b.py as "p.b"."""
    found: dict[str, Path] = {}
    src = root / PACKAGE
    for path in sorted(src.rglob("*.py")) if src.is_dir() else []:
        parts = path.relative_to(src).with_suffix("").parts
        if "__pycache__" in parts:
            continue
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if parts:
            found[".".join(parts)] = path
    if (root / f"{ENTRY}.py").is_file():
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


def _type_checking(test: ast.expr) -> bool:
    return any(isinstance(n, ast.Name) and n.id == "TYPE_CHECKING"
               or isinstance(n, ast.Attribute) and n.attr == "TYPE_CHECKING" for n in ast.walk(test))


def imports(source: str | ast.AST, names: set[str],
            package: tuple[str, ...] | None = None) -> list[tuple[str, int, bool]]:
    """Every import of an application module in one file's source (or its parsed tree): (module, line, inside a
    function)."""
    found: list[tuple[str, int, bool]] = []

    def walk(node: ast.AST, in_function: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                found.extend((t, child.lineno, in_function) for t in _targets(child, names, package))
            elif isinstance(child, ast.If) and _type_checking(child.test):
                # the body loads nothing at run time; an else branch does
                walk(ast.Module(body=child.orelse, type_ignores=[]), in_function)
            else:
                walk(child, in_function or isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)))

    walk(ast.parse(source) if isinstance(source, str) else source, False)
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
    for name in ("check", "update", "show"):
        p = sub.add_parser(name)
        p.add_argument("--root", type=Path, default=ROOT)
        p.add_argument("--mapping", type=Path, default=MAPPING)
        p.add_argument("--baseline", type=Path, default=BASELINE)
        if name == "check":
            p.add_argument("--exact", action="store_true", help="also fail when the tree is below the baseline")
        if name == "update":
            p.add_argument("--allow-growth", metavar="REASON", default="", help="why the total may rise this once")
        if name == "show":
            p.add_argument("subsystem", nargs="?")
    args = parser.parse_args(argv)
    mapping = load(args.mapping)
    if args.command == "show":
        for name, row in sorted(mapping.get("modules", {}).items()):
            if args.subsystem in (None, row.get("subsystem")):
                print(f"{name:28} {row.get('subsystem', ''):12} {row.get('layer', '')}")
        return 0
    edges = graph(args.root)
    if args.command == "update":
        try:
            data = updated(edges, mapping, load(args.baseline), args.allow_growth)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        write(args.baseline, data)
        print(f"layer baseline: {data['total']} upward imports in {len(data['upward'])} modules")
        return 0
    baseline = load(args.baseline)
    now = upward(edges, mapping)
    reaching, reached = offenders(now)
    print(f"upward imports: {total(now)} (baseline {total(baseline.get('upward', {}))}) in {len(now)} of "
          f"{len(modules(args.root))} modules")
    print("reach up most:   " + ", ".join(f"{name} {n}" for name, n in reaching))
    print("reached for most: " + ", ".join(f"{name} {n}" for name, n in reached))
    problems = check(edges, mapping, baseline, set(modules(args.root)), args.exact)
    for line in problems:
        print(line, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
