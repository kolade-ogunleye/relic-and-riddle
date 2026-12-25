"""Caption lengths before and after, on real runs (read only). Prints counts; the texts go to --texts, outside the
repository. Usage: python measure.py --texts FILE OUTPUT_DIR [OUTPUT_DIR ...]"""
import argparse
import json
import os
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
os.environ["RELIC_IGNORE_ENV_FILE"] = str(ROOT / ".env")
sys.path.insert(0, str(ROOT))

from src import config, publishable, short_caption  # noqa: E402

config.CREDITS_PAGE_BASE_URL = "https://getbestcontent.github.io"
config.CREDITS_PAGE_CHANNEL_SLUG, config.CREDITS_PAGE_CHANNEL_NAME = "relic-and-riddle", "Relic & Riddle"
config.CREDITS_CONTACT = "https://example.org/contact"


TOPICS = {t["id"]: t for file in sorted((ROOT / "data" / "topics").glob("*.json"))
          for data in [json.loads(file.read_text(encoding="utf-8"))]
          for t in (data.get("topics", []) if isinstance(data, dict) else data) if isinstance(t, dict) and t.get("id")}


def runs(folders):
    """The newest run of each topic that has a Reel's payload and a ledger with an attribution licence."""
    newest = {}
    for folder in folders:
        for run in sorted(Path(folder).glob("run_*")):
            try:
                payload = json.loads((run / "script_metadata.json").read_text(encoding="utf-8"))
                data = json.loads((run / "provenance.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if payload.get("delivery_profile") == "deep_dive_16x9" or not payload.get("caption"):
                continue
            newest[(folder, data.get("topic_id"))] = (run, payload, data)
    return sorted(newest.values(), key=lambda r: r[0].name.rsplit("_", 1)[-1], reverse=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--texts", type=Path, required=True)
    ap.add_argument("--count", type=int, default=20)
    ap.add_argument("folders", nargs="+")
    args = ap.parse_args()
    rows, texts, refused = [], [], []
    for run, payload, data in runs(args.folders):
        if len(rows) == args.count:
            break
        topic = {"id": data["topic_id"], "title": data.get("topic_title") or "", "hashtags": payload.get("hashtags")}
        payload = {"title": "", **payload}
        meta = publishable.envelope_metadata(payload, topic)
        copy = publishable.card_copy(meta)
        short = publishable.short_copy(payload, meta, run, run.name, data["topic_id"], copy,
                                       TOPICS.get(data["topic_id"]))
        if "copy" not in short:
            refused.append(short.get("problem"))
            continue
        new = short["copy"]
        rows.append({k: (short_caption.count(copy[k]), short_caption.count(new[k])) for k in
                     ("reel.caption", "reel.facebook_caption", "short.description")})
        rows[-1]["over"] = short["over"]
        kept = [x for x in short_caption.body_of(meta["caption"]).middle if x in new["reel.facebook_caption"].replace(
            "\n", " ")]
        rows[-1]["sentences"] = len(kept)
        texts.append(f"===== {run.name}\n--- before, Facebook {short_caption.count(copy['reel.facebook_caption'])}\n"
                     f"{copy['reel.facebook_caption']}\n--- after, Facebook "
                     f"{short_caption.count(new['reel.facebook_caption'])}\n{new['reel.facebook_caption']}\n--- after, "
                     f"Instagram {short_caption.count(new['reel.caption'])}\n{new['reel.caption']}\n")
    args.texts.write_text("\n".join(texts), encoding="utf-8", newline="\n")
    out = {"captions": len(rows), "keep_a_sentence": sum(r["sentences"] > 0 for r in rows), "refused": refused}
    for label in ("reel.facebook_caption", "reel.caption", "short.description"):
        before, after = [r[label][0] for r in rows], [r[label][1] for r in rows]
        most = short_caption.limit_of(label)
        out[label] = {"before": {"median": statistics.median(before), "worst": max(before),
                                 "within_400": sum(n <= 400 for n in before)},
                      "after": {"median": statistics.median(after), "worst": max(after),
                                "within_400": sum(n <= 400 for n in after), "limit": most,
                                "within_limit": sum(n <= most for n in after)}}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
