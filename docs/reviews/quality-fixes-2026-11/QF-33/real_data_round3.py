"""QF-33 round 3 real data (review R2-1, R2-2): each recorded run of a sample chosen again as a real run, with a stubbed
paid ElevenLabs key. Usage: python real_data_round3.py <repo root> <sample root> [<out.json>].

For each run folder with a music_selection.json (its recorded mood) and an ambient_bed.wav (its length), the tree's
music_for chooses the music as a real run (not a dry run) under the shipped MONETISED_PLATFORMS default, with
ElevenLabs configured on a paid plan and generate_elevenlabs stubbed (a silent file: no call, no spend). The choice is
recorded by the tree's record_bed on a scratch bed, and the tree's music rights check (inspect_audio_rights, as
write_release_report's ambient_bed_rights) and Content ID check (music_content_id_check) read it. Two credit states:
"ample" (a Creator-size pool, 275,000 left) and "low" (5,000 left, under a score plus the voice's reserve); and a dry run with no key (R2-3). The sample
is read only (bed lengths and moods); everything written goes to a temporary folder. Counts only (no run names)."""
import json
import os
import subprocess
import sys
from pathlib import Path

PROBE = r'''
import json, sys, tempfile
from collections import Counter
from pathlib import Path
import numpy as np
import soundfile as sf
sys.path.insert(0, ".")
from src import config, music, release
from src.audio_provenance import inspect_audio_rights, record_bed
config.MONETISED_PLATFORMS = frozenset({"facebook", "instagram", "youtube"})   # the shipped default
config.YOUTUBE_SHORTS = True
config.BOT_RUNS_DRY = False          # production's process setting (round 2 keyed its guard on it)
music.ELEVENLABS_API_KEY = "k" * 30  # stubbed paid key: generate_elevenlabs below makes no call
music.load_library = (lambda real: (lambda available_only=True: real(available_only=False)))(music.load_library)
asked = []

def stub(mood, seconds, out):
    asked.append(seconds)
    sf.write(str(out), np.zeros((4800, 2), np.float32), 48000, format="WAV")
    return out

music.generate_elevenlabs = stub
end_tail = None
try:
    from src import end_card
    end_tail = end_card.bed_tail(True)
except Exception:
    pass
runs = []
for sel in sorted(Path(sys.argv[1]).rglob("music_selection.json")):
    bed = sel.parent / "ambient_bed.wav"
    try:
        mood = json.loads(sel.read_text(encoding="utf-8")).get("mood")
        seconds = sf.info(str(bed)).duration
        meta = json.loads((sel.parent / "script_metadata.json").read_text(encoding="utf-8"))
    except Exception:
        continue
    if mood:
        runs.append((mood, seconds, (meta.get("delivery_profile") or "reel_9x16") == "deep_dive_16x9"))
quotas = {"ample": {"tier": "creator", "status": "active", "limit": 275_000, "used": 0},
          "low": {"tier": "creator", "status": "active", "limit": 275_000, "used": 270_000}}
out = {"runs": len(runs), "documentaries": sum(d for _, _, d in runs),
       "bed_seconds": {"min": round(min(s for _, s, _ in runs), 1), "max": round(max(s for _, s, _ in runs), 1)}}
for name, quota in quotas.items():
    tmp = Path(tempfile.mkdtemp())
    chosen_by, held_rights, held_cid, credits = Counter(), 0, 0, []
    asked.clear()
    for i, (mood, seconds, doc) in enumerate(runs):
        work = tmp / f"r{i}"
        work.mkdir()
        try:
            chosen = music.music_for({"topic_id": f"r{i}"}, seconds, work, quota, is_documentary=doc,
                                     mood_record={"mood": mood, "reason": ""}, dry_run=False)
        except TypeError:   # a tree before round 3 has no dry_run (its guard reads BOT_RUNS_DRY)
            chosen = music.music_for({"topic_id": f"r{i}"}, seconds, work, quota, is_documentary=doc,
                                     mood_record={"mood": mood, "reason": ""})
        chosen_by[chosen["source"]] += 1
        scratch = work / "ambient_bed.wav"
        scratch.write_bytes(b"a mixed bed")
        record_bed(scratch, chosen)
        caption = chosen.get("credit") or ""
        if not inspect_audio_rights(scratch, "music", caption)[0]:
            held_rights += 1
        if release.music_content_id_check({"ambient_bed": {"path": str(scratch)}}, work, deep_dive=doc)["status"] != "pass":
            held_cid += 1
        if chosen["source"] == "elevenlabs":
            est = getattr(music, "music_credit_estimate", None)
            credits.append(est(seconds + 1) if est else None)
    out[name] = {"chosen": dict(sorted(chosen_by.items())), "elevenlabs_calls": len(asked),
                 "held_at_music_rights": held_rights, "held_at_content_id": held_cid,
                 "credits_per_reel": {"min": min(credits), "max": max(credits)} if credits and None not in credits else None}
# A dry run (development, R2-3): no ElevenLabs key, the process setting dry; the run's own flag where the tree has one.
config.BOT_RUNS_DRY = True
music.ELEVENLABS_API_KEY = ""
dry, tmp = Counter(), Path(tempfile.mkdtemp())
for i, (mood, seconds, doc) in enumerate(runs):
    try:
        chosen = music.music_for({"topic_id": f"r{i}"}, seconds, tmp, None, is_documentary=doc,
                                 mood_record={"mood": mood, "reason": ""}, dry_run=True)
    except TypeError:
        chosen = music.music_for({"topic_id": f"r{i}"}, seconds, tmp, None, is_documentary=doc,
                                 mood_record={"mood": mood, "reason": ""})
    dry[chosen["source"] + (" (marked not cleared)" if chosen.get("not_cleared") else "")] += 1
out["dry_run_no_key"] = dict(sorted(dry.items()))
est = getattr(music, "music_credit_estimate", None)
if est:
    # a documentary scores vo_dur + 0.5 and asks for one second more (main.produce_deep_dive; profile 180-360 s)
    out["credits_per_documentary"] = {"voice_180_s": est(180 + 0.5 + 1), "voice_360_s": est(360 + 0.5 + 1)}
    out["voice_reserve_credits"] = config.ELEVENLABS_VOICE_RESERVE_CREDITS
print(json.dumps(out))
'''


def main() -> None:
    root, sample = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-c", PROBE, str(sample)], cwd=root, capture_output=True, text=True,
                       env=env, timeout=900, check=False, encoding="utf-8")
    if r.returncode:
        raise SystemExit(r.stderr[-3000:])
    text = json.dumps(json.loads(r.stdout.strip().splitlines()[-1]), indent=2, ensure_ascii=False)
    print(text)
    if len(sys.argv) > 3:
        Path(sys.argv[3]).write_text(text + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
