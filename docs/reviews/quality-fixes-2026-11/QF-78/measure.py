"""QF-78 acceptance metric: the narrator from voices.json, its live check and the listening record.
Usage: python measure.py <repo root>. Prints JSON; writes measurements.json next to this script only when run on this
tree's own root.

A fresh interpreter imports the tree given (so the same script measures the base and the fix) over an empty temporary
application root: no .env is read, no credential is real, and every request is a stand-in (no network, no spend).
1. The ElevenLabs voice with ELEVENLABS_VOICE_ID unset: is it the manifest's narrator?
2. health --live's credential check with the stock id (not in voices.json) and with the narrator.
3. health --live's service probe when ElevenLabs answers 404 for the configured voice.
4. The listening record: present; review, nine takes and the approved sample match their recorded hashes; the
   chosen voice is the manifest's narrator.
5. A take's voice.json records the voice it was made with.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PROBE = r'''
import json, sys
from types import SimpleNamespace
sys.path.insert(0, ".")
import requests
from src import config
out = {"default_voice_id": config.ELEVENLABS_VOICE_ID}
narrator = next(v["voice_id"] for v in json.load(open("data/voice/voices.json", encoding="utf-8"))["voices"]
                if v.get("role") == "narrator")
out["manifest_narrator"] = narrator
out["default_is_manifest_narrator"] = config.ELEVENLABS_VOICE_ID == narrator
for name, value in (("SCRIPT_ENGINE", "gemini"), ("GEMINI_FREE_API_KEY", "g-free"), ("GEMINI_API_KEY", ""),
                    ("TELEGRAM_BOT_TOKEN", "123:abc"), ("TELEGRAM_CHAT_ID", "456"), ("TELEGRAM_APPROVER_IDS", [456]),
                    ("UPLOAD_POST_API_KEY", "up"), ("UPLOAD_POST_USER", "u"), ("AZURE_SPEECH_KEY", ""),
                    ("AZURE_SPEECH_REGION", ""), ("ELEVENLABS_API_KEY", "el-key")):
    setattr(config, name, value)
from src import audio_engine
audio_engine.AudioEngine.voice_quota = lambda self: {"tier": "creator", "status": "active", "used": 0, "limit": 100000}
voice_status = {"code": 200}
def get(url, **kw):
    if "/v1/voices/" in url:
        return SimpleNamespace(status_code=voice_status["code"], json=lambda: {"name": "narrator"})
    return SimpleNamespace(status_code=200, json=lambda: {})
requests.get = get
from src.ops import PreFlightHealthChecker
for label, voice in (("stock_id_not_in_manifest", "pNInz6obpgDQGcFmaJgB"), ("narrator", narrator)):
    config.ELEVENLABS_VOICE_ID = voice
    ok, msg = PreFlightHealthChecker().check_live_credentials()
    out[f"health_live_credentials_{label}"] = {"passed": ok, "message": msg}
config.ELEVENLABS_VOICE_ID = narrator
voice_status["code"] = 404
ok, msg = PreFlightHealthChecker().probe_live_services()
out["health_live_services_voice_404"] = {"passed": ok, "message": msg}
# main.py imports the whole pipeline (data under the application root): its helper is read with ast and run alone,
# and the voice.json write is checked to use it.
import ast
source = open("main.py", encoding="utf-8").read()
helper = next((n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == "voice_identity"), None)
eng = SimpleNamespace(last_provider="elevenlabs", eleven_voice=narrator, voice="en-US-BrianMultilingualNeural")
scope = {}
if helper is not None:
    exec(compile(ast.Module([helper], []), "main.py", "exec"), scope)
write = source[source.index('voice_path.write_text(json.dumps({"provider"'):][:300]
out["voice_json_records_voice_id"] = bool(helper and scope["voice_identity"](eng) == {"voice_id": narrator}
                                          and "voice_identity(self.audio_engine)" in write)
print(json.dumps(out))
'''


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def listening(root: Path) -> dict:
    folder = root / "data" / "voice" / "listening"
    if not (folder / "review.json").is_file():
        return {"present": False}
    review = json.loads((folder / "review.json").read_text("utf-8"))
    validation = json.loads((folder / "validation.json").read_text("utf-8"))
    clips = review["clips"]
    means = {c: {d: round(sum(x["scores"][d] for x in clips if x["candidate"] == c) / 3, 4)
                 for d in ("warmth", "pace", "pronunciation")} for c in sorted({x["candidate"] for x in clips})}
    return {"present": True,
            "review_sha256_matches": sha(folder / "review.json") == validation["source_sha256"],
            "takes": len(clips), "scores": sum(len(x["scores"]) for x in clips),
            "takes_matching_hash": sum(sha(folder / x["file"]) == x["audio_sha256"] for x in clips),
            "approved_sample_matches": sha(folder / "audio" / f"sample-{review['preferred_candidate']}.wav")
            == review["approved_sample_sha256"],
            "chosen_candidate": review["preferred_candidate"], "chosen_voice_id": validation["selected_voice_id"],
            "narrator_approved": review["narrator_approved"], "mean_scores": means}


def measure(root: Path) -> dict:
    with tempfile.TemporaryDirectory() as app_root:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ELEVENLABS", "AZURE", "GEMINI", "TELEGRAM"))}
        env.update(RELIC_APP_ROOT=app_root, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
        r = subprocess.run([sys.executable, "-c", PROBE], cwd=root, env=env, capture_output=True, text=True,
                           encoding="utf-8", timeout=600)
    if r.returncode:
        raise SystemExit(r.stderr[-3000:])
    out = json.loads(r.stdout.strip().splitlines()[-1])
    out["listening_record"] = listening(root)
    rec = out["listening_record"]
    out["acceptance"] = bool(out["default_is_manifest_narrator"]
                             and not out["health_live_credentials_stock_id_not_in_manifest"]["passed"]
                             and out["health_live_credentials_narrator"]["passed"]
                             and not out["health_live_services_voice_404"]["passed"]
                             and rec.get("present") and rec["review_sha256_matches"] and rec["takes_matching_hash"] == 9
                             and rec["approved_sample_matches"] and rec["chosen_voice_id"] == out["manifest_narrator"]
                             and out["voice_json_records_voice_id"])
    return out


if __name__ == "__main__":
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    result = measure(root)
    print(json.dumps(result, indent=2))
    here = Path(__file__).resolve().parent
    if here.parents[3] == root:
        (here / "measurements.json").write_bytes((json.dumps(result, indent=2) + "\n").encode())
