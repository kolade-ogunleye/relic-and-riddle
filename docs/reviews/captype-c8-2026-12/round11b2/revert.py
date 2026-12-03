"""revert.py <tree>: each R11 piece reverted in turn (file restored byte for byte after), its guard test run."""
import subprocess, sys
from pathlib import Path
tree = Path(sys.argv[1]); py = sys.executable
CASES = [
    ("still path: spoken_units no longer reads run_unit_forms", "src/typography.py",
     "    return house_units(_spoken_units(text, narration, lead), run_unit_forms(narration))",
     "    return house_units(_spoken_units(text, narration, lead))"),
    ("posted text: run_units no longer reads run_unit_forms", "src/publishable.py",
     "    forms = run_unit_forms(str(payload.get(\"narration_script\") or \"\"))", "    forms = None"),
    ("16:9 number card called without the narration", "src/graphics.py",
     "width, height, narration=narration, lead=lead)", "width, height, lead=lead)"),
]
for name, f, old, new in CASES:
    p = tree / f; orig = p.read_bytes(); s = orig.decode("utf-8")
    assert s.count(old) == 1, name
    p.write_bytes(s.replace(old, new).encode("utf-8"))
    try:
        r = subprocess.run([py, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_captype_c8_r11b2.py"],
                           cwd=tree, capture_output=True, text=True, encoding="utf-8", errors="replace")
        failed = [l.split(" - ")[0] for l in r.stdout.splitlines() if l.startswith("FAILED")]
        print(f"{name} | {f} | exit {r.returncode} | {failed}")
    finally:
        p.write_bytes(orig)
    assert p.read_bytes() == orig
