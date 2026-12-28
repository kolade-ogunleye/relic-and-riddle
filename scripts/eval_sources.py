"""What `/sources check` (src/source_eval.py) would cost for a list of facts and sentences. It asks no model and needs
no key; the check itself runs in the development bot."""
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from src.source_eval import main
    raise SystemExit(main())
