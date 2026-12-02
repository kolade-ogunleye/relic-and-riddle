"""
scripts/check_lock.py
=====================
requirements.txt (the production install source) must agree with the committed, hashed uv.lock: every line an
exact pin, the same pins and markers as pyproject.toml's dependencies (what uv locks), each locked at that version,
and every locked package carrying hashes. CI runs it after ``uv lock --check`` (the lock is current for
pyproject.toml). Exit status 1 lists each disagreement.

requirements.lock is what production installs (QF-76: the deployer runs ``pip install --require-hashes --no-deps
--only-binary=:all: -r requirements.lock``). It is uv's hashed export of uv.lock:

    uv export --locked --no-default-groups --no-emit-project --no-header --format requirements-txt -o requirements.lock

CI regenerates it and fails on any difference. Offline, this check holds the same set: every entry an exact pin
with hashes, each locked by uv.lock at that version with those hashes, every requirements.txt pin in it, and exactly
the packages uv.lock reaches from the project's dependencies (no dependency groups; every platform, as uv exports),
so an entry removed from the lock, or one production does not need, is a disagreement. A version uv.lock locks from
two sources (say a CPU index and PyPI) is held per source: a line for each, carrying one of the markers its
dependencies name and that source's hashes. It does not prove the lock's text is byte-for-byte uv's export (ordering,
comments, markers); the CI export diff does.

    python scripts/check_lock.py [repo root]
"""

import re
import sys
import tomllib
from pathlib import Path

from packaging.markers import Marker
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def _key(req: Requirement) -> tuple[str, str, str]:
    return canonicalize_name(req.name), str(req.specifier), str(req.marker or "")


def requirements_pins(path: Path) -> tuple[list[Requirement], list[str]]:
    reqs, problems = [], []
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = re.sub(r"\s+#.*$", "", raw).strip()
        if not line or line.startswith("#"):
            continue
        req = Requirement(line)
        spec = list(req.specifier)
        if len(spec) != 1 or spec[0].operator != "==" or "*" in spec[0].version:
            problems.append(f"requirements.txt:{n}: {line!r} is not an exact pin (name==version)")
        reqs.append(req)
    return reqs, problems


def check(root: Path) -> list[str]:
    reqs, problems = requirements_pins(root / "requirements.txt")
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    declared = {_key(Requirement(d)) for d in project.get("dependencies", [])}
    pinned = {_key(r) for r in reqs}
    for name, spec, marker in sorted(pinned - declared):
        problems.append(f"requirements.txt has {name}{spec}{'; ' + marker if marker else ''}, pyproject.toml does not")
    for name, spec, marker in sorted(declared - pinned):
        problems.append(f"pyproject.toml has {name}{spec}{'; ' + marker if marker else ''}, requirements.txt does not")

    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    locked: dict[str, set[str]] = {}
    for pkg in lock.get("package", []):
        source = pkg.get("source", {})
        if "virtual" in source or "editable" in source:   # the project itself
            continue
        name = canonicalize_name(pkg["name"])
        locked.setdefault(name, set()).add(pkg["version"])
        artifacts = ([pkg["sdist"]] if "sdist" in pkg else []) + pkg.get("wheels", [])
        if not artifacts or not all(str(a.get("hash", "")).startswith("sha256:") for a in artifacts):
            problems.append(f"uv.lock: {name} {pkg['version']} has an artifact without a sha256 hash")
    for req in reqs:
        name, version = canonicalize_name(req.name), next(iter(req.specifier)).version
        if version not in locked.get(name, set()):
            problems.append(f"uv.lock locks {name} at {sorted(locked.get(name, set())) or 'nothing'}, "
                            f"requirements.txt pins {version}")
    return problems


def hashed_lock(path: Path) -> tuple[dict[tuple[str, str], set[str]], list[str]]:
    """{(name, version): hashes} of a pip hashed requirements file, and the lines that are not a hashed exact pin.
    Keyed by name and version: a split resolution (one package locked at two versions for different platforms,
    each line with its own marker) keeps both entries."""
    marked, problems = marked_lock(path)
    return {key: set().union(*lines.values()) for key, lines in marked.items()}, problems


def marked_lock(path: Path) -> tuple[dict[tuple[str, str], dict[str, set[str]]], list[str]]:
    """{(name, version): {marker: hashes}} of a pip hashed requirements file (marker "" for a line without one), and
    the lines that are not a hashed exact pin."""
    entries: dict[tuple[str, str], dict[str, set[str]]] = {}
    problems: list[str] = []
    text = re.sub(r"\\\n", " ", path.read_text(encoding="utf-8"))      # join pip's continuation lines
    for raw in text.splitlines():
        line = re.sub(r"(^|\s)#.*$", "", raw).strip()
        if not line:
            continue
        hashes = set(re.findall(r"--hash=(sha256:[0-9a-f]{64})", line))
        spec = re.sub(r"\s*--hash=\S+", "", line).strip()
        try:
            req = Requirement(spec)
        except ValueError:
            problems.append(f"requirements.lock: {spec!r} is not a requirement")
            continue
        pins = list(req.specifier)
        if len(pins) != 1 or pins[0].operator != "==" or req.url:
            problems.append(f"requirements.lock: {spec!r} is not an exact pin")
            continue
        if not hashes or "--hash=" in re.sub(r"--hash=sha256:[0-9a-f]{64}", "", line):
            problems.append(f"requirements.lock: {req.name}=={pins[0].version} has no sha256 hash, or a hash of "
                            f"another kind")
        entries.setdefault((canonicalize_name(req.name), pins[0].version), {}).setdefault(
            str(req.marker or ""), set()).update(hashes)
    return entries, problems


def _source(pkg: dict) -> str:
    return repr(sorted((pkg.get("source") or {}).items()))


def _marker(text: str | None) -> str:
    return str(Marker(text)) if text else ""


def production_closure(lock: dict, edges: dict | None = None) -> set[tuple[str, str]]:
    """{(name, version)} of every uv.lock package the project's own dependencies reach (with requested extras), on
    any platform: the set ``uv export --no-default-groups`` writes to requirements.lock. Dependency groups (dev)
    are not followed. A split resolution (one name locked at two versions, each with its resolution markers) is
    followed by the version each dependency names, as uv writes it whenever a name is locked more than once.
    ``edges``, when given, is filled with {(name, version): {source: markers}}: the markers of the dependencies that
    reach each locked source of a version."""
    packages: dict[str, list[dict]] = {}
    for p in lock.get("package", []):
        packages.setdefault(canonicalize_name(p["name"]), []).append(p)
    projects = [p for ps in packages.values() for p in ps if {"virtual", "editable"} & set(p.get("source", {}))]
    if len(projects) != 1:
        raise ValueError(f"uv.lock holds {len(projects)} project entries, expected 1")
    seen: set[tuple[str, str, tuple[str, ...]]] = set()
    stack = list(projects[0].get("dependencies", []))
    while stack:
        dep = stack.pop()
        name = canonicalize_name(dep["name"])
        candidates = [p for p in packages.get(name, []) if dep.get("version") in (None, p["version"])]
        if dep.get("source") and len(candidates) > 1:
            candidates = [p for p in candidates if p.get("source") == dep["source"]]
        if not candidates:
            raise ValueError(f"uv.lock: a dependency on {name}{' ' + dep['version'] if dep.get('version') else ''} "
                             f"that it does not lock")
        if len(candidates) > 1:
            raise ValueError(f"uv.lock: a dependency on {name} names no version, and it locks "
                             f"{sorted(p['version'] for p in candidates)}")
        pkg = candidates[0]
        if edges is not None:
            edges.setdefault((name, pkg["version"]), {}).setdefault(_source(pkg), set()).add(_marker(dep.get("marker")))
        key = (name, pkg["version"], tuple(sorted(dep.get("extra", []))), _source(pkg))
        if key in seen:
            continue
        seen.add(key)
        stack.extend(pkg.get("dependencies", []))
        for extra in dep.get("extra", []):
            stack.extend(pkg.get("optional-dependencies", {}).get(extra, []))
    return {(name, version) for name, version, _, _ in seen}


def lock_problems(root: Path) -> list[str]:
    """requirements.lock (production's hashed install source, QF-76) against uv.lock and requirements.txt."""
    path = root / "requirements.lock"
    if not path.is_file():
        return ["requirements.lock is missing: production installs only from the hashed lock (QF-76)"]
    marked, problems = marked_lock(path)
    entries = {key: set().union(*lines.values()) for key, lines in marked.items()}
    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    locked: dict[tuple[str, str], set[str]] = {}
    for pkg in lock.get("package", []):
        artifacts = ([pkg["sdist"]] if "sdist" in pkg else []) + pkg.get("wheels", [])
        locked.setdefault((canonicalize_name(pkg["name"]), pkg["version"]), set()).update(
            str(a.get("hash", "")) for a in artifacts)
    for (name, version), hashes in sorted(entries.items()):
        known = locked.get((name, version))
        if known is None:
            problems.append(f"requirements.lock pins {name}=={version}, uv.lock does not lock it")
        elif not hashes <= known:
            problems.append(f"requirements.lock: {name}=={version} lists a hash uv.lock does not hold")
    edges: dict[tuple[str, str], dict[str, set[str]]] = {}
    try:
        needed = production_closure(lock, edges)
    except ValueError as exc:
        problems.append(str(exc))
        needed = set()
    for name, version in sorted(needed - set(entries)):
        problems.append(f"uv.lock locks {name}=={version} for production, requirements.lock does not hold it "
                        f"(--no-deps would install without it)")
    for name, version in sorted(set(entries) - needed):
        if needed:
            problems.append(f"requirements.lock holds {name}=={version}, which the project's dependencies do not "
                            f"reach in uv.lock")
    problems += _two_source_problems(lock, marked, edges)
    reqs, _ = requirements_pins(root / "requirements.txt")
    for req in reqs:
        name, version = canonicalize_name(req.name), next(iter(req.specifier)).version
        held = sorted(v for n, v in entries if n == name)
        if version not in held:
            problems.append(f"requirements.txt pins {name}=={version}, requirements.lock "
                            f"{'has ' + ', '.join(held) if held else 'does not hold it'}")
    return problems


def _two_source_problems(lock: dict, marked: dict, edges: dict) -> list[str]:
    """A version locked from two sources, held per source: (name, version) alone cannot tell a lock that dropped one
    source's line from one that holds both. Each source needs a requirements.lock line with one of the markers its
    dependencies name and only that source's hashes; a line no source's markers name is a disagreement."""
    problems: list[str] = []
    hashes: dict[tuple[str, str, str], set[str]] = {}
    for pkg in lock.get("package", []):
        artifacts = ([pkg["sdist"]] if "sdist" in pkg else []) + pkg.get("wheels", [])
        hashes.setdefault((canonicalize_name(pkg["name"]), pkg["version"], _source(pkg)), set()).update(
            str(a.get("hash", "")) for a in artifacts)
    for (name, version), sources in sorted(edges.items()):
        if len(sources) < 2 or (name, version) not in marked:
            continue
        lines = {_marker(m): h for m, h in marked[(name, version)].items()}
        for source, markers in sorted(sources.items()):
            if not any(m in markers and h and h <= hashes[(name, version, source)] for m, h in lines.items()):
                problems.append(f"uv.lock locks {name}=={version} from two sources; requirements.lock has no line for "
                                f"{source} (markers {sorted(markers)} with its hashes)")
        named = set().union(*sources.values())
        for m in sorted(set(lines) - named):
            problems.append(f"requirements.lock: {name}=={version} ; {m or '(no marker)'} is a marker no dependency "
                            f"of either source names")
    return problems


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parent.parent
    problems = check(root) + lock_problems(root)
    for p in problems:
        print(p)
    print("requirements.txt and requirements.lock agree with uv.lock" if not problems
          else f"{len(problems)} disagreement(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
