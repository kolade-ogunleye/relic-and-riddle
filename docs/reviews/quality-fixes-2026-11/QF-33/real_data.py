"""QF-33 real data: the music check on a sample's recorded beds. Usage: python real_data.py <repo root> <sample root>.
Reads every music bed rights record (*.rights.json with an "origin") under the sample, read only, and runs the
tree's release check (release.music_content_id_check) on it with the shipped default MONETISED_PLATFORMS; then
chooses each recorded run's music again for its recorded mood (music_selection.json) with this tree and checks
that choice (round 2). Counts only (no run names). Prints JSON; writes real_data.json next to this script when run on this tree's own root."""
import json
import os
import subprocess
import sys
from pathlib import Path

PROBE = r'''
import json, sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, ".")
from src import config, release
config.MONETISED_PLATFORMS = frozenset({"facebook", "instagram", "youtube"})
config.YOUTUBE_SHORTS = True
check = getattr(release, "music_content_id_check", None)
beds = with_music = held = 0
tracks = Counter()
for p in Path(sys.argv[1]).rglob("*.rights.json"):
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        continue
    if not isinstance(rec, dict) or "origin" not in rec:
        continue   # a voice or effect record
    beds += 1
    sources = [s for s in rec.get("sources") or [] if isinstance(s, dict)]
    if sources:
        with_music += 1
        tracks.update(str(s.get("file") or s.get("provider") or "?") for s in sources)
    data = {"ambient_bed": {"path": str(p)[:-len(".rights.json")]}}
    if check and check(data, p.parent)["status"] != "pass":
        held += 1
# Round 2 (lander ruling 2026-12-01): each recorded run's music chosen again by this tree for its recorded mood, with
# the shipped default MONETISED_PLATFORMS, no ElevenLabs key (no call is made) and the repository's own library and
# register; then the check on a bed made of that choice. A tree without safe-only selection picks as before.
from src import music
import tempfile
picked = Counter()
held_after = 0
tmp = Path(tempfile.mkdtemp())
music.ELEVENLABS_API_KEY = ""
music.load_library = (lambda real: (lambda available_only=True: real(available_only=False)))(music.load_library)
for sel in Path(sys.argv[1]).rglob("music_selection.json"):
    try:
        mood = json.loads(sel.read_text(encoding="utf-8")).get("mood")
    except (OSError, ValueError):
        continue
    if not mood:
        continue
    chosen = music.music_for({"topic_id": sel.parent.name}, 60, tmp, None, mood_record={"mood": mood, "reason": ""})
    safe = None
    if chosen["source"] == "library":
        srcs = [dict(t) for t in chosen.get("tracks") or []]
        safe = all(music.content_id_status(t)["content_id_safe"] for t in srcs)
    picked[chosen["source"] + ("" if safe is None else (" (cleared)" if safe else " (not cleared)"))] += 1
    if check and chosen["source"] == "library":
        bed = tmp / "bed.mp3"; bed.write_bytes(b"0")
        (tmp / "bed.mp3.rights.json").write_text(json.dumps({"origin": "library", "sources": srcs}), encoding="utf-8")
        if check({"ambient_bed": {"path": str(bed)}}, tmp)["status"] != "pass":
            held_after += 1
print(json.dumps({"bed_records": beds, "beds_with_library_or_provider_music": with_music,
                  "beds_held_by_the_music_check": held, "distinct_tracks": len(tracks),
                  "uses_per_track": dict(sorted(tracks.items())),
                  "runs_chosen_again": dict(sorted(picked.items())), "chosen_again_held": held_after}))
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
    here = Path(__file__).resolve().parent
    if here.is_relative_to(root):
        (here / "real_data.json").write_text(text + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
