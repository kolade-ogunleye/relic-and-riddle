"""QF-91 acceptance metric: the docs say what the code does. Usage: python measure.py <repo root> [COLLECTED]
COLLECTED is `pytest --collect-only -q` output for that tree (without it the tree's suite is collected, ~4 min).
Prints JSON; writes measurements.json next to this script only when run on this tree's own root. Read-only.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

STALE = {"README.md": ["1,203 tests", "Reels at 12:00 and 19:00", "2.5D parallax", "Only clips the operator supplies"],
         "docs/implementation-status.md": ["it reports and repairs nothing."],
         "src/parallax.py": ['2.5D parallax ("3D photo") camera moves'],
         "tests/test_footage.py": ['"provider": "pexels"']}


def measure(root: Path, collected_file: str | None) -> dict:
    text = (Path(collected_file).read_text(encoding="utf-8") if collected_file else subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"], cwd=root,
        capture_output=True, text=True, encoding="utf-8", timeout=1800).stdout)
    collected = int(re.findall(r"^(\d+) tests? collected", text, re.MULTILINE)[-1])   # pytest's own last line
    readme = (root / "README.md").read_text(encoding="utf-8")
    marked = re.search(r"<!-- test-count -->([\d,]+)<!-- /test-count -->", readme)
    stated = re.search(r"([\d,]+) tests \(", readme)
    readme_count = int((marked or stated).group(1).replace(",", "")) if (marked or stated) else None
    project = root / "PROJECT.md"
    modules = {p.name for p in (root / "src").glob("*.py")}
    listed = set(re.findall(r"^\| `src/([\w]+\.py)` \|", project.read_text(encoding="utf-8"), re.MULTILINE)) \
        if project.is_file() else set()
    sources = (root / "docs/sources.md").read_text(encoding="utf-8")
    stale = {f"{path}: {s}" for path, items in STALE.items() for s in items
             if s in (root / path).read_text(encoding="utf-8")}
    if "## Pexels\n" in sources or "## Pixabay\n" in sources:
        stale.add("docs/sources.md: Pexels/Pixabay described as current")
    workflow = (root / ".github/workflows/tests.yml").read_text(encoding="utf-8")
    out = {"collected": collected, "readme_count": readme_count, "readme_count_equals_collected": readme_count == collected,
           "ci_checks_readme_count": "scripts/test_count.py --check" in workflow,
           "project_md_exists": project.is_file(), "src_modules": len(modules), "modules_indexed": len(modules & listed),
           "stale_lines": sorted(stale)}
    out["acceptance"] = bool(out["readme_count_equals_collected"] and out["ci_checks_readme_count"]
                             and out["project_md_exists"] and out["modules_indexed"] == len(modules) and not stale)
    return out


if __name__ == "__main__":
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    result = measure(root, sys.argv[2] if len(sys.argv) > 2 else None)
    print(json.dumps(result, indent=2))
    here = Path(__file__).resolve().parent
    if here.parents[3] == root:
        (here / "measurements.json").write_bytes((json.dumps(result, indent=2) + "\n").encode())
