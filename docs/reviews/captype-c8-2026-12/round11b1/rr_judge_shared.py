"""Re-reviewer judge: reads only the delivered ASS + the composer's record + words.json. Own word lists, except the
row-end measure (captype round 11b-1, lander ruling on round 11a: one list, one measure): row_end_closed reads the
shared closed-word list (video_composer.caption_closed_end of the tree in RR_TREE), the ruled hedge rows
(row_end_closed_hedge) and the ruled lead rows (row_end_closed_lead, guard 3) counted apart. The judge's own-list
count is kept as row_end_closed_ownlist for comparison with earlier rounds.
RR_TREE=<tree> python rr_judge_shared.py <assdir> <dev> <fmt> [--list]"""
import json, re, sys
from pathlib import Path
assdir, dev, fmt = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
LIST = "--list" in sys.argv
import os, logging
sys.dont_write_bytecode = True; sys.path.insert(0, os.environ["RR_TREE"]); logging.disable(logging.WARNING)
from src import video_composer as vc
LEAD_GUARD = 3
CLOSED = set("""a an the and or but nor so yet if as at by for from in into of on onto to with without within than
that which who whom whose when where while whether because although though since until upon over under between among
across through during before after about against toward towards via per its their his her our your my this these those
is are was were be been being has have had do does did will would could should may might must can shall not no very
more most less least each every some any both either neither such it they we he she i you nearly roughly almost
approximately around up near along behind beyond past am whereas""".split())
UNITS = set("""m metre metres meter meters ft foot feet km kilometre kilometres kilometer kilometers mi mile miles cm
centimetres centimeters mm in inch inches tonnes tonne tons ton lb lbs pound pounds kg kilograms kilogram grams g
years year degrees °c °f percent % hours hour days day minutes minute seconds acres acre hectares litres liters
centuries century metric square cubic""".split())
MULT = set("hundred thousand million billion trillion".split())
NUMW = set("one two three four five six seven eight nine ten eleven twelve twenty thirty forty fifty sixty hundred thousand million billion dozen dozens".split())
EV = re.compile(r"^Dialogue: (\d),([^,]+),([^,]+),(CapText|CapBox),[^,]*,\d+,\d+,\d+,[^,]*,(.*)$")
POS = re.compile(r"\\pos\((-?\d+),(-?\d+)\)")
SEG = re.compile(r"\{([^}]*)\}([^{]*)")
def t(s):
    h, m, x = s.split(":"); return int(h) * 3600 + int(m) * 60 + float(x)
def norm(w): return re.sub(r"[^\w%°'.,-]", "", w.lower()).strip(".,;:!?\"'")
def isnum(w):
    n = norm(w); return bool(re.fullmatch(r"[~$]?\d[\d,.]*(?:-\w+)?", n)) or n in NUMW
def words_of(text):
    chars, flags = [], []
    for tag, txt in SEG.findall(text):
        rev = "\\t(" in tag
        for ch in txt: chars.append(ch); flags.append(rev)
    out, cur, cf = [], "", False
    for ch, f in zip(chars, flags):
        if ch.isspace():
            if cur: out.append((cur, cf)); cur, cf = "", False
        else: cur += ch; cf = cf or f
    if cur: out.append((cur, cf))
    return out
def parse(p):
    boxes, texts = [], []
    for line in p.read_text(encoding="utf-8").splitlines():
        m = EV.match(line)
        if not m: continue
        a, b = t(m.group(2)), t(m.group(3))
        if m.group(4) == "CapBox": boxes.append((a, b))
        else:
            y = int(POS.search(m.group(5)).group(2)); texts.append((a, b, y, words_of(m.group(5))))
    bursts = []
    for a, b in boxes:
        ev = [x for x in texts if x[0] >= a - 1e-6 and x[1] <= b + 1e-6]
        first = min(x[0] for x in ev)
        rows = [[w for w, _ in x[3]] for x in sorted([x for x in ev if x[0] == first], key=lambda x: x[2])]
        lit = {}
        steps = sorted({x[0] for x in ev})
        for s in steps:
            k = 0
            for x in sorted([x for x in ev if x[0] == s], key=lambda x: x[2]):
                for w, f in x[3]:
                    if f and k not in lit: lit[k] = s
                    k += 1
        bursts.append({"a": a, "b": b, "rows": rows, "lit": lit})
    return bursts
c = {k: 0 for k in "runs bursts short figunit burst_end_closed row_end_closed row_end_closed_hedge row_end_closed_lead row_end_closed_ownlist row_end_closed_ownlist_hedge one_row one_burst one_burst_short one_burst_closed line_defect late unseen reveals words mismatch".split()}
L = {k: [] for k in c}
for p in sorted(assdir.glob(f"*.{fmt}.ass")):
    run = p.name.split(".")[0]; c["runs"] += 1
    rec = json.loads((assdir / f"{run}.{fmt}.record.json").read_text(encoding="utf-8"))
    ld = rec.get("line_defect") or []
    c["line_defect"] += len(ld); L["line_defect"] += [(run, str(ld)[:200])] if ld else []
    bursts = parse(p)
    spoken = json.loads((dev / "output" / run / "words.json").read_text(encoding="utf-8"))
    flat = [w for bu in bursts for r in bu["rows"] for w in r]
    if [norm(w) for w in flat] != [norm(x["word"]) for x in spoken]:
        c["mismatch"] += 1; L["mismatch"].append((run, len(flat), len(spoken)))
    gi = 0
    for i, bu in enumerate(bursts):
        c["bursts"] += 1; d = bu["b"] - bu["a"]; ws = [w for r in bu["rows"] for w in r]
        txt = " / ".join(" ".join(r) for r in bu["rows"]); tag = (run, round(bu["a"], 2), round(d, 2), txt)
        if d < 0.795: c["short"] += 1; L["short"].append(tag)
        last = ws[-1]; nxt = bursts[i + 1]["rows"][0][0] if i + 1 < len(bursts) else None
        midsent = not re.search(r"[.!?…,;:—-]['\"]?$", last)
        if midsent and nxt and norm(last) in CLOSED: c["burst_end_closed"] += 1; L["burst_end_closed"].append(tag)
        # figure/unit split: at row ends and the burst end
        seq = [(r[-1], (bu["rows"][j + 1][0] if j + 1 < len(bu["rows"]) else nxt), "row" if j + 1 < len(bu["rows"]) else "burst") for j, r in enumerate(bu["rows"])]
        for w, n, where in seq:
            if n and isnum(w) and not re.search(r"[,.;:!?]$", w) and (norm(n) in UNITS or norm(n) in MULT):
                c["figunit"] += 1; L["figunit"].append(tag + (where, w, n))
        at = -1
        for j, r in enumerate(bu["rows"][:-1]):
            at += len(r)
            nr = bu["rows"][j + 1]
            hedge = norm(r[-1]) in ("than", "nearly", "roughly", "about", "around", "almost", "approximately", "over") and isnum(nr[0])
            if norm(r[-1]) in CLOSED:
                k = "row_end_closed_ownlist_hedge" if hedge else "row_end_closed_ownlist"; c[k] += 1; L[k].append(tag)
            if vc.caption_closed_end(ws, at):   # the shared list
                if hedge or vc.hedge_above_quantity(ws, at + 1):
                    k = "row_end_closed_hedge"
                elif j == 0 and len(bu["rows"]) == 2 and vc.lead_in_row_legal(ws, len(r)):
                    k = "row_end_closed_lead"
                else:
                    k = "row_end_closed"
                c[k] += 1; L[k].append(tag)
        if len(ws) == 1:
            c["one_burst"] += 1; L["one_burst"].append(tag)
            if d < 0.795: c["one_burst_short"] += 1
            if norm(ws[0]) in CLOSED: c["one_burst_closed"] += 1; L["one_burst_closed"].append(tag)
        elif len(bu["rows"]) > 1:
            for r in bu["rows"]:
                if len(r) == 1: c["one_row"] += 1; L["one_row"].append(tag)
        # sync
        for k, w in enumerate(ws):
            if gi + k >= len(spoken): break
            st = spoken[gi + k]["start"]; c["words"] += 1
            if k in bu["lit"]:
                c["reveals"] += 1
                if bu["lit"][k] > st + 0.011: c["late"] += 1; L["late"].append(tag + (w, bu["lit"][k], st))
            if not (bu["a"] <= st + 0.011 and st < bu["b"]):
                c["unseen"] += 1; L["unseen"].append(tag + (w, st))
        gi += len(ws)
c["words_alone"] = c["one_row"] + c["one_burst"]
c["lead_guard_ok"] = c["row_end_closed_lead"] <= LEAD_GUARD
print(fmt, json.dumps(c))
if LIST:
    for k, v in L.items():
        for x in v: print(k, x)
