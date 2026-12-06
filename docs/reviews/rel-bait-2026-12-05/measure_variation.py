"""Identical-caption platform pairs per dev run (read-only): before (one caption to IG, FB and the Short; the
carousel's IG/FB pair through the old clean-up only) and after (platform_copy through the publishers' builders)."""
import json, sys, glob, os
sys.path.insert(0, sys.argv[2])
from src import publishable
from src.publisher import reel_fields, youtube_short_fields, tiktok_fields, _cleaned, _first_comments
from src.platform_copy import identical_pairs
from src.script_engine import facebook_photo_caption, neutral_cues
runs = 0
tot = {"reel_before": 0, "reel_after": 0, "car_before": 0, "car_after": 0, "held": 0, "fc_before": 0, "fc_after": 0}
rows = []
for d in sorted(glob.glob(os.path.join(sys.argv[1], "run_*"))):
    p = os.path.join(d, "verified_script.json")
    if not os.path.isfile(p):
        continue
    s = json.load(open(p, encoding="utf-8"))
    if not s.get("caption") or not s.get("title"):
        continue
    runs += 1
    topic = {"id": s.get("topic_id"), "hashtags": s.get("hashtags") or []}
    meta = publishable.envelope_metadata(s, topic, ai_label={"on": True})
    tags = " ".join(meta.get("hashtags") or [])
    old_short = meta["caption"] + ("\n\n" + tags if tags and tags not in meta["caption"] else "")
    before = {"instagram": meta["caption"], "facebook": meta["caption"], "youtube_short": old_short}
    if len(sys.argv) > 3: before["tiktok"] = meta["caption"]
    r = reel_fields(meta)
    after = {"instagram": r["caption"], "facebook": r["facebook_caption"],
             "youtube_short": youtube_short_fields(meta)["description"], "tiktok": tiktok_fields(meta)["caption"]}
    final = meta["hashtags"]
    base = publishable.carousel_base(s, final)
    cb = {"instagram": _cleaned(base, neutral_cues), "facebook": _cleaned(base, facebook_photo_caption)}
    ca = {k.split(".")[1]: v for k, v in publishable.carousel_captions(base).items()}
    fc = _first_comments(meta)
    # first comment: Instagram and Facebook are one Upload-Post request (one first_comment), the Short its own field
    fcb = {"instagram": meta["first_comment"], "youtube_short": meta["first_comment"]}
    fca = {"instagram": fc["instagram"], "youtube_short": fc["youtube_short"]}
    if len(sys.argv) > 3:
        fcb["tiktok"], fca["tiktok"] = meta["first_comment"], fc["tiktok"]
    tot["fc_before"] += len(identical_pairs(fcb)); tot["fc_after"] += len(identical_pairs(fca))
    pb, pa, cpb, cpa = identical_pairs(before), identical_pairs(after), identical_pairs(cb), identical_pairs(ca)
    copy = publishable.card_copy(meta)
    copy.update(publishable.carousel_captions(base))
    held = publishable.post_problems(copy, meta)
    tot["reel_before"] += len(pb); tot["reel_after"] += len(pa); tot["car_before"] += len(cpb); tot["car_after"] += len(cpa)
    tot["held"] += bool(held)
    rows.append((os.path.basename(d)[:44], len(pb), len(pa), len(cpb), len(cpa), held))
print(f"runs {runs}; Reel identical pairs (IG/FB/Short/TikTok) before {tot['reel_before']} after {tot['reel_after']}; "
      f"carousel IG/FB identical before {tot['car_before']} after {tot['car_after']}; first-comment identical sends "
      f"before {tot['fc_before']} after {tot['fc_after']}; runs held by post_problems {tot['held']}")
for row in rows:
    print(" ", *row)
