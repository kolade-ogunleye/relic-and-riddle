"""Corpus proof, freeze cycle 8 stream captype item 1 (panel 9 class 3): the caption breaker by construction, over every
dev run, on the caption files production builds (both formats).

    python captype_captions.py --dev <checkout holding output/run_*> [--tree <tree>] [--data <collected.json>]
                               [--save <collected.json>] [--quiet]

`--collect <tree> <dev> <out.json>` is the collector: it imports <tree> (nothing of this tree) and builds every run's
caption file as production builds it (9:16 as compose_video calls build_subtitles, first_frame_whole and the picture
cuts from the run's own clips where they exist; 16:9 at 1920 x 1080), from the run's words.json and the verified
script's emphasis words. Per burst it keeps the drawn rows, the drawn size and the on-screen time read back from the
ASS file; per run the composer's record.

The judge reads the rows through THIS tree's vocabulary (one judge for base and tip). Per format and in total:

- one_word_rows: a row of one word in a burst of more than one word. FAIL where the record does not name it
  (clip_size.construct.lone_row_for_dwell: built only where every other construction leaves a burst under the dwell).
- row_end_closed: a row (not the burst's last) ending on a closed word (never_end_end), the ruled hedge row aside
  (MORE THAN / 590 SQUARE FEET). FAIL on any.
- composer_line_defect: the composer's own record (reading_rates "line_defect"). FAIL on any.
- short: a burst on screen under CAPTION_SPLIT_MIN_S (0.8 s). FAIL where the record does not name it (construct.short,
  or the delivered-timing record recut "kept_short").
- burst_end_closed: a burst ending mid-sentence on a closed word; phrase_cut: a burst cut inside a noun phrase
  (noun_phrase_cut, a pre-modifier or attributive end). Reported, and FAIL where the record does not name the cut
  (construct.parted).
- clip_px and bursts drawn at another size than the clip's (reported; steps are recorded in construct.steps).

Exits 1 on a FAIL. At the base (the cycle 1-7 builder) the construction records do not exist, so its counts are the
"before" and its FAILs are expected.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
EV = re.compile(r"^Dialogue: 1,([^,]+),([^,]+),CapText,[^,]*,\d+,\d+,\d+,[^,]*,(.*)$")
POS = re.compile(r"\\pos\((-?\d+),(-?\d+)\)")
FS = re.compile(r"\\fs(\d+(?:\.\d+)?)")
STYLE = re.compile(r"^Style: CapText,[^,]*,(\d+(?:\.\d+)?),")
TAGS = re.compile(r"\{[^}]*\}")


def _t(s: str) -> float:
    h, m, x = s.split(":")
    return round(int(h) * 3600 + int(m) * 60 + float(x), 2)


def bursts_of(ass: str) -> list[dict]:
    """The bursts of a caption file: events of one (start, end) are one word step's rows (ordered by y); consecutive
    steps drawing the same rows are one burst."""
    style_fs, steps, order = None, {}, []
    for line in ass.splitlines():
        sm = STYLE.match(line)
        if sm:
            style_fs = sm.group(1)
        m = EV.match(line)
        if not m:
            continue
        key = (_t(m.group(1)), _t(m.group(2)))
        if key not in steps:
            steps[key] = []
            order.append(key)
        p = POS.search(m.group(3))
        fs = FS.findall(m.group(3))
        steps[key].append((int(p.group(2)) if p else 0, TAGS.sub("", m.group(3)).replace("\\h", " ").split(),
                           fs[-1] if fs else style_fs))
    out, prev = [], None
    for key in order:
        rows = sorted(steps[key], key=lambda r: r[0])
        sig = tuple(tuple(r[1]) for r in rows)
        if prev is not None and sig == prev["sig"] and abs(key[0] - prev["end"]) < 0.02:
            prev["end"] = key[1]
            continue
        prev = {"sig": sig, "start": key[0], "end": key[1], "size": rows[0][2]}
        out.append(prev)
    return [{"start": b["start"], "end": b["end"], "rows": [list(r) for r in b["sig"]], "size": b["size"]} for b in out]


def collect(tree: str, dev: str, out: str) -> None:
    sys.dont_write_bytecode = True
    sys.path.insert(0, tree)
    from src import video_composer as vc  # noqa: E402 - the tree under test
    data = {}
    for run in sorted(Path(dev).glob("output/run_*")):
        if not (run / "words.json").is_file():
            continue
        words = json.loads((run / "words.json").read_text(encoding="utf-8"))
        vj = run / "verified_script.json"
        emph = (json.loads(vj.read_text(encoding="utf-8")).get("emphasis_words") or None) if vj.is_file() else None
        scenes, durs = [], []
        comp = sorted(run.glob("*.composition.json"))
        if comp:
            c = json.loads(comp[0].read_text(encoding="utf-8"))
            for name in c.get("scenes") or {}:
                p = Path(name)
                p = p if p.is_file() else run / p.parent.name / p.name
                scenes.append(p)
            ld = (c.get("loop_seam") or {}).get("scene_durations")
            if not all(p.is_file() for p in scenes) or not ld or len(ld) != len(scenes):
                scenes = []
            else:
                durs = [float(d) for d in ld]
        row = {}
        for fmt, (w, h) in (("916", (1080, 1920)), ("169", (1920, 1080))):
            kw = {"width": w, "height": h}
            if scenes:
                rec = vc.reconstruction_badge_intervals(scenes, durs, sum(durs))
                rec, _ = vc.clear_badge_intervals(rec, scenes, durs, w, h)
                kw.update(reconstruction_intervals=rec, graphic_intervals=vc.caption_graphic_intervals(scenes, durs))
                if h > w:
                    kw["cuts"] = vc.caption_cut_times(durs)
            if h > w:
                kw["first_frame_whole"] = vc.CAPTION_FIRST_FRAME_WHOLE_S
            with tempfile.TemporaryDirectory() as tmp:
                ass = Path(tmp) / "c.ass"
                composer = vc.VideoComposer()
                composer.build_subtitles([dict(x) for x in words], ass, emphasis=emph, **kw)
                row[fmt] = {"bursts": bursts_of(ass.read_text(encoding="utf-8")),
                            "record": json.loads(json.dumps(composer.last_reading_rate or {}, default=str))}
        data[run.name] = {"words": [str(x.get("word", "")) for x in words], **row}
        print(run.name, flush=True)
    Path(out).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8", newline="\n")


def judge(data: dict, quiet: bool = False) -> int:
    sys.path.insert(0, str(ROOT))
    from src import video_composer as vc  # noqa: E402 - this tree's vocabulary judges both trees

    def bare(w: str) -> str:
        return re.sub(r"[^\w]", "", w).lower()
    fails = 0
    total = {}
    for fmt in ("916", "169"):
        c = dict(runs=0, bursts=0, two_row=0, one_word_rows=0, row_end_closed=0, composer_line_defect=0, short=0,
                 burst_end_closed=0, phrase_cut=0, off_clip_size=0, clip_px={})
        for run, d in sorted(data.items()):
            if fmt not in d:
                continue
            c["runs"] += 1
            rec = d[fmt]["record"]
            cons = (rec.get("clip_size") or {}).get("construct") or {}
            lone_rec = {x["text"] for x in cons.get("lone_row_for_dwell", [])}
            short_rec = {x["text"] for x in cons.get("short", [])} | {x.get("kept_short") for x in rec.get("recut", [])}
            parted = {x["text"] for x in cons.get("parted", [])}
            px = (rec.get("clip_size") or {}).get("px")
            c["clip_px"][str(px)] = c["clip_px"].get(str(px), 0) + 1
            c["composer_line_defect"] += len(rec.get("line_defect") or [])
            fails += len(rec.get("line_defect") or [])
            words = d["words"]
            bursts = d[fmt]["bursts"]
            pos = 0
            for bi, b in enumerate(bursts):
                n = sum(len(r) for r in b["rows"])
                raw = words[pos:pos + n]
                pos += n
                text = " / ".join(" ".join(raw[a:a + len(r)]) for a, r in zip(
                    [sum(len(x) for x in b["rows"][:q]) for q in range(len(b["rows"]))], b["rows"]))
                c["bursts"] += 1
                if fmt == "916" and px and b["size"] and abs(float(b["size"]) - (
                        vc.FONT_SIZE_ASS if px >= vc.FONT_SIZE else round(px / 0.5625))) > 0.6:
                    c["off_clip_size"] += 1
                bad = []
                if len(b["rows"]) > 1:
                    c["two_row"] += 1
                    k = len(b["rows"][0])
                    if any(len(r) == 1 for r in b["rows"]):
                        c["one_word_rows"] += sum(len(r) == 1 for r in b["rows"])
                        if text not in lone_rec:
                            bad.append("one_word_row")
                    if vc.never_end_end(raw[k - 1]) and not vc._hedge_line_legal(vc._phrase_words(raw), k):
                        c["row_end_closed"] += 1
                        bad.append("row_end_closed")
                if b["end"] - b["start"] < vc.CAPTION_SPLIT_MIN_S - 1e-6:
                    c["short"] += 1
                    if text not in short_rec and text.replace(" / ", " ") not in {
                            (s or "").replace(" / ", " ") for s in short_rec}:
                        bad.append("short")
                if bi + 1 < len(bursts) and raw and not vc.TERMINAL_PUNCT.search(raw[-1]):
                    k = pos - 1
                    end_closed = vc.never_end_end(raw[-1])
                    cut = vc.noun_phrase_cut(words, k) is not None or vc._dangles(raw[-1]) or vc._attributive_end(words, k)
                    c["burst_end_closed"] += end_closed
                    c["phrase_cut"] += (cut and not end_closed)
                    if (end_closed or cut) and text not in parted:
                        bad.append("burst_end_closed" if end_closed else "phrase_cut")
                if bad and fmt == "916" or (fmt == "169" and "short" in bad):
                    fails += 1
                    if not quiet:
                        print(f"FAIL {fmt} {run} {b['start']:.2f} {text!r} {bad}")
        total[fmt] = c
    for fmt, c in total.items():
        print(fmt, json.dumps(c))
    print("FAIL" if fails else "PASS", fails)
    return 1 if fails else 0


def main(argv: list[str]) -> int:
    if argv and argv[0] == "--collect":
        collect(argv[1], argv[2], argv[3])
        return 0
    args = dict(zip(argv[::2], argv[1::2])) if "--quiet" not in argv else dict(
        zip([a for a in argv if a != "--quiet"][::2], [a for a in argv if a != "--quiet"][1::2]))
    if "--data" in args:
        data = json.loads(Path(args["--data"]).read_text(encoding="utf-8"))
    else:
        out = args.get("--save") or str(Path(tempfile.mkdtemp()) / "captype.json")
        subprocess.run([sys.executable, __file__, "--collect", args.get("--tree", str(ROOT)), args["--dev"], out],
                       check=True)
        data = json.loads(Path(out).read_text(encoding="utf-8"))
    return judge(data, quiet="--quiet" in argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
