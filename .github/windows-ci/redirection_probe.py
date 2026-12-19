"""CI only (r3): is Windows' Redirection Guard enforced in this process (.github/windows-ci/sitecustomize.py)?

Makes a junction in TEMP and reads through it: production refuses that with WinError 448 for a junction an ordinary
account made. Also reads the checkout through the folder it is run from (the job's own junction, made by the
runner's administrator account), which must still work. Prints the findings; exit 1 when the guard is not enforced
or the checkout cannot be read.
"""
import os
import sys
import tempfile

import _winapi

base = tempfile.mkdtemp(prefix="redirection-probe-")
target, link = os.path.join(base, "target"), os.path.join(base, "link")
os.mkdir(target)
with open(os.path.join(target, "f.txt"), "w", encoding="ascii") as stream:
    stream.write("x")
_winapi.CreateJunction(target, link)
try:
    os.lstat(link)
    try:
        os.stat(os.path.join(link, "f.txt"))
        refused = None
    except OSError as exc:
        refused = exc
finally:
    os.rmdir(link)
enforced = isinstance(refused, OSError) and getattr(refused, "winerror", None) == 448
print(f"a junction this process made: {'refused, WinError 448 (enforced)' if enforced else f'followed ({refused!r})'}")
checkout = os.path.join(os.getcwd(), "src", "config.py")
try:
    os.stat(checkout)
    readable = True
except OSError as exc:
    readable = False
    print(f"the checkout through {os.getcwd()} cannot be read: {exc!r}")
print(f"the checkout through {os.getcwd()}: {'readable' if readable else 'REFUSED'}")
sys.exit(0 if enforced and readable else 1)
