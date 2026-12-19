"""CI only (r3): give the checkout production's line endings.

Production's tree was checked out with CRLF (core.autocrlf) before .gitattributes made every text file LF
(7573960b, 2026-10-24). git rewrites a file only when its content changes, so the text files no commit has changed
since then are still CRLF there, and every other text file is LF. This script turns exactly those files to CRLF in
this checkout: the ones in the tree before that commit (BASE, its parent) that BASE..HEAD leaves unchanged and that
git keeps as LF text. Binary, -text and already-CRLF files keep their bytes. git writes them itself (an eol=crlf
line each in this clone's .git/info/attributes, then a fresh checkout), so it still sees a clean tree.

    python production_crlf.py BASE      (BASE fetched, e.g. git fetch --depth=1 origin BASE)
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def git(*args: str) -> list[str]:
    out = subprocess.run(["git", *args], check=True, capture_output=True).stdout
    return [p.decode("utf-8") for p in out.split(b"\0") if p]


def production_crlf_files(base: str) -> list[str]:
    before = set(git("ls-tree", "-r", "--name-only", "-z", base))
    changed = set(git("diff", "--name-only", "--no-renames", "-z", base, "HEAD"))
    chosen = []
    for entry in git("ls-files", "--eol", "-z"):
        info, _, path = entry.partition("\t")
        index, work, attr = info.split()[:3]
        if path in before and path not in changed and index == "i/lf" and work == "w/lf" \
                and attr == "attr/text=auto":
            chosen.append(path)
    return sorted(chosen)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    files = production_crlf_files(argv[0])
    plain = [p for p in files if any(c in p for c in ' "\\[]*?!#')]
    if plain:
        print(f"a path an attributes line cannot name as it is: {plain[:5]}", file=sys.stderr)
        return 1
    info = Path(git("rev-parse", "--git-path", "info")[0].strip())
    info.mkdir(parents=True, exist_ok=True)
    (info / "attributes").write_bytes("".join(f"/{p} eol=crlf\n" for p in files).encode("utf-8"))
    git("rm", "-r", "-q", "--cached", ".")
    git("reset", "-q", "--hard")
    wrong = [p for p in files if b"\r\n" not in Path(p).read_bytes() and Path(p).stat().st_size]
    if wrong:
        print(f"not CRLF after the checkout: {wrong[:5]}", file=sys.stderr)
        return 1
    dirty = git("status", "--porcelain", "-z")
    if dirty:
        print(f"the tree is not clean after the conversion: {dirty[:10]}", file=sys.stderr)
        return 1
    print(f"{len(files)} text files unchanged since {argv[0][:8]} are CRLF, as in production's tree")
    return 0 if files else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
