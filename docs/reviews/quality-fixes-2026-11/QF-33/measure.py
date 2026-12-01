"""QF-33 acceptance metric: music safe from Content ID claims. Usage: python measure.py <repo root>.
Prints JSON and writes measurements.json next to this script (only when run on this tree's own root).

Run in a fresh interpreter against the tree given, so the same script measures the base and the fix:
1. The register: library tracks with a Content ID record and a basis; rotating tracks recorded as safe.
2. The release gate's music check on a Reel posting to Facebook, Instagram and YouTube (the shipped default
   MONETISED_PLATFORMS), one bed per rotating track and one drone-only bed: held, and the review card's reason.
3. CC BY music credit lines: library lines whose text the photo-credit sanitising changes; a title carrying a link
   and a handle: still in the line.
(The production sample's beds are counted by real_data.py, which takes the sample's root as a second argument.)
No network. Nothing is written outside a temporary folder.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

PROBE = r'''
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, ".")
from src import config, music, release
out = {}
config.MONETISED_PLATFORMS = frozenset({"facebook", "instagram", "youtube"})
config.YOUTUBE_SHORTS = True
lib = json.loads(Path("data/music/library.json").read_text(encoding="utf-8"))
retired = music.retired_tracks()
rotating = [t for t in lib if t.get("reviewed") and t["file"] not in retired]
status = getattr(music, "content_id_status", None)
out["library_tracks"] = len(lib)
out["tracks_with_a_content_id_record"] = len(music.content_id_register()) if hasattr(music, "content_id_register") else 0
out["rotating_tracks"] = len(rotating)
out["rotating_recorded_safe"] = sum(1 for t in rotating if status and status(t)["content_id_safe"])
tmp = Path(tempfile.mkdtemp())
def bed(sources, origin="library"):
    b = tmp / "bed.mp3"; b.write_bytes(b"0")
    (tmp / "bed.mp3.rights.json").write_text(json.dumps({"origin": origin, "sources": sources}), encoding="utf-8")
    return {"ambient_bed": {"path": str(b)}}
check = getattr(release, "music_content_id_check", None)
held, reasons = 0, []
for t in rotating:
    c = check(bed([t]), tmp) if check else {"status": "pass"}
    if c["status"] != "pass":
        held += 1
        reasons += release.plain_block_reasons({"checks": [c]})[:1]
out["reels_held_one_per_rotating_track"] = held
out["review_card_reason_example"] = reasons[:2]
drone = check(bed([], origin="none"), tmp) if check else {"status": "pass"}
out["drone_reel_held"] = drone["status"] != "pass"
out["held_status"] = sorted({check(bed([t]), tmp)["status"] for t in rotating}) if check else []
out["blocks_a_dry_run"] = bool(check) and bool(release.blocking_checks({"checks": [check(bed([rotating[0]]), tmp)]}, dry_run=True))
out["blocks_a_real_post"] = bool(check) and bool(release.blocking_checks({"checks": [check(bed([rotating[0]]), tmp)]}, dry_run=False))
# Round 2: selection for a monetised Reel, every mood x 10 topics, the repository's library and register, no
# ElevenLabs key; and the two tracks the lander retired
music.ELEVENLABS_API_KEY = ""
real_load = music.load_library
music.load_library = lambda available_only=True: real_load(available_only=False)   # the audio is not in a checkout
picks = {}
for mood in music.MOODS:
    for i in range(10):
        c = music.music_for({"topic_id": f"t{i}"}, 60, tmp, None, mood_record={"mood": mood, "reason": ""})
        key = c["source"] if c["source"] != "library" else ("library (cleared)" if all(
            status and status(t)["content_id_safe"] for t in c.get("tracks") or []) else "library (not cleared)")
        picks[key] = picks.get(key, 0) + 1
out["monetised_reel_music_40_picks"] = dict(sorted(picks.items()))
retired_now = music.retired_tracks()
out["tracks_2_and_3_in_rotation"] = sum(1 for f in ("mysterious/mystery_ambient_documentaries_mysterious_42c8b27a.mp3",
                                                    "mysterious/soundscape1_freesound_wav_79077a72.mp3")
                                        if f not in retired_now)
out["music_review_shows_a_file_path"] = ".json" in music.review_caption({**rotating[0], "license": "by", "license_version": "4.0"}, 1)
cc_by = [t for t in lib if music.attribution_licence(t)]
out["cc_by_tracks"] = len(cc_by)
out["cc_by_rotating_with_a_complete_credit_line"] = sum(
    1 for t in cc_by if t in rotating and all(x in music.credit_line(t) for x in (t["source_url"], t["license_url"], "CC BY")))
probe = {"title": "Bed www.uploader.example.com @uploader", "creator": "Name", "license": "by", "license_version": "4.0",
         "source_url": "https://example.org/s/1", "license_url": "https://creativecommons.org/licenses/by/4.0/"}
line = music.credit_line(probe)
out["credit_with_a_link_and_handle_in_the_title_keeps_them"] = "www.uploader" in line or "@uploader" in line
print(json.dumps(out))
'''


def main() -> None:
    root = Path(sys.argv[1]).resolve()
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "FONT_SIZE": os.environ.get("FONT_SIZE", "80")}
    r = subprocess.run([sys.executable, "-c", PROBE], cwd=root, capture_output=True, text=True, env=env,
                       timeout=900, check=False, encoding="utf-8")
    if r.returncode:
        raise SystemExit(r.stderr[-3000:])
    result = json.loads(r.stdout.strip().splitlines()[-1])
    text = json.dumps(result, indent=2, ensure_ascii=False)
    print(text)
    here = Path(__file__).resolve().parent
    if here.is_relative_to(root):
        (here / "measurements.json").write_text(text + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
