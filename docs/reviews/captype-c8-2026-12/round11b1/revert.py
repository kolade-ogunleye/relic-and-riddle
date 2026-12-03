"""revert.py <tree> <python>: revert R8 and R10 one at a time in the tree's files (bytes kept and restored), run the
round's tests, and print which fail. R7's revert (the lister at HEAD~2) is run the same way."""
import subprocess
import sys
from pathlib import Path

tree, py = Path(sys.argv[1]), sys.argv[2]
REVERTS = {
    "R8 (configure check removed)": ("src/brand.py", [
        ('''                           ("caption_dim", caption_dim_problems),                            # c6 cgate: unspoken words
                           ("accent_bar", accent_bar_problems)):                             # R8: accent on its grounds''',
         '''                           ("caption_dim", caption_dim_problems)):                           # c6 cgate: unspoken words'''),
    ]),
    "R10 (pointer lead back to 96 px)": ("src/multi_format.py", [
        ("            y += round(STORY_POINTER_LEAD * font_p.size)\n", "            y += 96\n"),
    ]),
}
TESTS = ["tests/test_captype_c8_r11b.py"]
for name, (rel, subs) in REVERTS.items():
    p = tree / rel
    orig = p.read_bytes()
    s = orig.decode()
    for old, new in subs:
        assert s.count(old) == 1, (name, old)
        s = s.replace(old, new)
    p.write_bytes(s.encode())
    try:
        r = subprocess.run([py, "-m", "pytest", "-q", "-p", "no:cacheprovider", *TESTS], cwd=tree,
                           capture_output=True, text=True)
    finally:
        p.write_bytes(orig)
    fails = [ln for ln in r.stdout.splitlines() if ln.startswith("FAILED")]
    print(f"{name}: {r.stdout.strip().splitlines()[-1]}")
    for f in fails:
        print("   ", f[:160])
