"""LF1 revert table: each item's src change reverted alone in a copy of the tip tree (rv_tree), then the LF1 tests.
python revert.py <tip_tree> <rv_tree> <out.log>"""
import shutil
import subprocess
import sys
from pathlib import Path

tip, rv, log = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
PY = sys.executable
SRC = "src/multi_format.py"
REVERTS = {
    "item1a ZONE_GAP back to 24 (splits keep stepping)": [("    ZONE_GAP = 0 ", "    ZONE_GAP = 24 ")],
    "item1b body lift by its overflow": [("                lift = -(-over // pitch)\n                shift -= lift * pitch\n",
                                          "                lift = 0\n                shift -= over\n")],
    "item2a masthead box on FB interior": [("_render_state.masthead_box = (None if facebook and archetype != \"cover\" else",
                                            "_render_state.masthead_box = (None if False else")],
    "item2b no fade-in under the masthead": [("            if held is not None and p_top > 0:\n                import numpy",
                                              "            if False:\n                import numpy")],
    "item4 renderer records no row": [("        record_story_body_withheld(None, i + 1, lay)   # LF1",
                                       "        pass  # LF1")],
    "item4 sequence records no row": [("                record_story_body_withheld(script_payload, i + 1, lay)   # LF1",
                                       "                pass  # LF1")],
}
out = []
for name, edits in [("none", [])] + list(REVERTS.items()):
    shutil.copyfile(tip / SRC, rv / SRC)
    s = (tip / SRC).read_text(encoding="utf-8")
    for a, b in edits:
        assert s.count(a) == 1, (name, a[:50])
        s = s.replace(a, b)
    (rv / SRC).write_bytes(s.encode("utf-8"))
    r = subprocess.run([PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_layout_lf1.py"], cwd=rv,
                       capture_output=True, text=True, timeout=1500)
    tail = [l for l in r.stdout.splitlines() if l.startswith("FAILED") or " passed" in l or " failed" in l]
    out.append(f"## {name}\n" + "\n".join(tail))
    log.write_text("\n".join(out) + "\n", encoding="utf-8")
shutil.copyfile(tip / SRC, rv / SRC)
