"""How many of the rings counted on the live bot remain (counts only: section | kind | items | rang | ...).

    python rings.py <the counts file>     run from the root of the code

A kind is looked up in src/message_table.py. Three kinds are a range, because the counts do not say which of their
messages they were: "cond:late" (a rejected video rings no more, a run that stopped does), "service-state" (rings only
when a video was missed) and "cond:empty-queue" (one message with "No video today")."""
import pathlib
import sys

sys.path.insert(0, ".")
from src import message_table  # noqa: E402

RANGE = ("cond:late", "service-state", "cond:empty-queue")
least = most = before = 0
for line in pathlib.Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    cells = [c.strip() for c in line.split("|")]
    if len(cells) < 8 or cells[0] != "needs":
        continue
    kind, rang = cells[1], int(cells[3])
    found = message_table.find(kind) or message_table.find(kind + ":")
    rings = found is None or found.where in (message_table.RINGS, message_table.AS_TODAY)
    before += rang
    least += rang if rings and kind not in RANGE else 0
    most += rang if rings or kind in RANGE else 0
    print(f"{kind:20} {rang:3}  {found.where if found else 'NOT IN THE TABLE'}{' (a range)' if kind in RANGE else ''}")
print(f"rang {before}, now {least} to {most}")
