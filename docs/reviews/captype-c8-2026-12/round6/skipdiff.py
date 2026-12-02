"""skipdiff.py <base dir> <tip dir>: skipped test names (classname::name) from every shard-*/junit.xml, base vs tip."""
import sys, glob, os, xml.etree.ElementTree as ET
def read(d):
    skip, total = set(), 0
    for f in glob.glob(os.path.join(d, "shard-*", "junit.xml")):
        for tc in ET.parse(f).getroot().iter("testcase"):
            total += 1
            if tc.find("skipped") is not None:
                skip.add(tc.get("classname", "") + "::" + tc.get("name", ""))
    return skip, total
b, bt = read(sys.argv[1]); t, tt = read(sys.argv[2])
print(f"base: {len(b)} skipped of {bt}; tip: {len(t)} skipped of {tt}")
print("new skips:", len(t - b)); [print("  +", x) for x in sorted(t - b)]
print("skips gone:", len(b - t)); [print("  -", x) for x in sorted(b - t)]
