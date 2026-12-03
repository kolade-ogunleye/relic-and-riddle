import json, sys, numpy as np
from PIL import Image
h=json.load(open("ptr_all_head/pointer.json")); t=json.load(open("ptr_all_tip/pointer.json"))
rows=[]; out=[]
for k in sorted(h):
    a,b=h[k],t.get(k,{})
    if "error" in a or "error" in b or "pointer" in a:
        out.append(f"skip {k} {a} {b}"); continue
    rows.append((k[4:40],a["gap_above"],a["pad_below"],b["gap_above"],b["pad_below"],a["baseline"]-a["body_last_baseline"],b["baseline"]-b["body_last_baseline"],a["plate_bottom"]-b["plate_bottom"]))
    ia=np.asarray(Image.open(f"ptr_all_head/{k}__story01.png"),np.int16); ib=np.asarray(Image.open(f"ptr_all_tip/{k}__story01.png"),np.int16)
    d=np.abs(ia-ib).max(axis=2)>0; ys=np.where(d.any(axis=1))[0]
    out.append(f"{k}: changed rows {(int(ys.min()),int(ys.max())) if len(ys) else None}; body last ink bottom {a['body_last_ink_bottom']}")
print("| run | gap above head | pad below head | gap above tip | pad below tip | lead head | lead tip | plate up px |")
print("|---|---|---|---|---|---|---|---|")
for r in rows: print("| "+" | ".join(map(str,r))+" |")
print(len(rows), "frames; gap above head", min(r[1] for r in rows), "-", max(r[1] for r in rows), "tip", min(r[3] for r in rows), "-", max(r[3] for r in rows))
for x in out: print(x)
