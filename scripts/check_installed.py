"""
scripts/check_installed.py
==========================
The packages installed in this Python against requirements.txt's pins, offline: a pin that applies here (its
environment marker is respected: onnxruntime-directml on Windows, onnxruntime elsewhere) must be installed at exactly
its version. A development environment that trails its pins hides what CI, which installs them, fails on (23 Dec 2026:
pytest, pydantic, fonttools and soundfile trailed, and a CI failure did not show locally).

    python scripts/check_installed.py [repo root]

Exit status 1 lists each difference and the command that puts it right. scripts/release_check.py prints the same
lines and never fails for them (its docstring says why).
"""
from __future__ import annotations

import importlib.metadata
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIX = "python -m pip install -r requirements.txt"


def differences(requirements: Path, version: Callable[[str], str] = importlib.metadata.version,
                environment: dict[str, str] | None = None) -> tuple[list[str], int]:
    """(each pin this Python does not meet, in words; how many pins apply here). `environment` overrides marker
    values (tests)."""
    if str(ROOT) not in sys.path:   # run by hand, only scripts/ is on it
        sys.path.insert(0, str(ROOT))
    from scripts.check_lock import requirements_pins
    pins, found = requirements_pins(requirements)
    checked = 0
    for pin in pins:
        if pin.marker is not None and not pin.marker.evaluate(environment):
            continue
        checked += 1
        try:
            installed = version(pin.name)
        except importlib.metadata.PackageNotFoundError:
            found.append(f"{pin.name}: not installed, the pin is {pin.specifier}")
            continue
        if not pin.specifier.contains(installed, prereleases=True):
            found.append(f"{pin.name}: {installed} installed, the pin is {pin.specifier}")
    return found, checked


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else ROOT
    found, checked = differences(root / "requirements.txt")
    for line in found:
        print(line)
    print(f"{checked} pinned packages installed as requirements.txt pins them" if not found
          else f"{len(found)} of {checked} pins not met: {FIX}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
