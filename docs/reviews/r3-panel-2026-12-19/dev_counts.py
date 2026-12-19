"""Count the panel's Needs you, Info and Later on a copy of a database, opened read-only, with the code of one tree.

usage: python dev_counts.py <code root> <db copy> [now epoch]

The copy is given its schema on a work copy first (as the bot would on start), then every read goes through a
`mode=ro` URI, so nothing in it can be written. `now` defaults to the copy's last condition check plus one minute.
Prints the counts, the items a newer run replaced (own run → newer run), and the items the rule leaves in Needs you
although a newer run of their topic is in play (a deadline, a booked slot, a publication outcome, the reviews).
No path is printed.
"""
import contextlib
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

root, source = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(root))
from src import notifications as n  # noqa: E402
from src.db import PipelineDatabase  # noqa: E402

work = Path(tempfile.mkdtemp()) / "work.db"
shutil.copyfile(source, work)
db = PipelineDatabase(db_path=work)
n.ensure(db)


@contextlib.contextmanager
def read_only():
    conn = sqlite3.connect(f"file:{work.as_posix()}?mode=ro", uri=True, timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


db._conn = read_only   # every read from here on is read-only
with db._conn() as c:
    last = c.execute("SELECT MAX(COALESCE(checked_at, updated_at)) FROM notifications "
                     "WHERE state = 'open'").fetchone()[0]
now = float(sys.argv[3]) if len(sys.argv) > 3 else float(last) + 60
items = n.shown_items(db)
needs_open = [i for i in items if i["section"] == n.NEEDS]
snap = n.snapshot(db)
st = n.panel_items(db, now, snap=snap)
replaced = [i for i in st["info"] if i.get("replaced_by")]
print(f"now {now:.0f}  open Needs-you items {len(needs_open)}  needs_count {n.needs_count(db, now, snap=snap)}  "
      f"panel Needs you {len(st['needs'])}  Info {len(st['info'])} ({len(st['info']) - len(replaced)} info + "
      f"{len(replaced)} replaced)  Later {len(st['later'])}  entries {len(st['entries'])}  "
      f"push alerts waiting {len(n.pending_pushes(db, snap))}")
print("replaced (item, title, subject, own run -> newer run):")
for i in replaced:
    print(f"  {i['id']} {i['title']} · {i.get('subject') or ''} · {i['replaced_run']} -> {i['replaced_by']}")
print("kept in Needs you although a newer run of the topic is in play (M1):")
for i in needs_open:
    newer = snap["gone"].get(str(i.get("run_id") or ""))
    if newer and not n.replaced_by(i, snap):
        key = str(i.get("dedupe_key") or "")
        why = ("a deadline" if i.get("due_at") else "a booked slot" if n.blocked_slot(i, snap["slots"])
               else "the reviews waiting" if key == n.REVIEWS_KEY else "a publication outcome")
        print(f"  {i['id']} {i['title']} · {i.get('subject') or ''} · run {n._run_number(db, i['run_id'])} "
              f"(newer {n._run_number(db, newer)}): {why}")
print("Needs you entries:")
for e in st["entries"]:
    print(f"  {len(e)} x {e[0]['title']} · {e[0].get('subject') or ''}")
