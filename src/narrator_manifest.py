"""The narrator's identity, read from the versioned voice manifest (QF-78). No provider request, no environment read.

data/voice/voices.json lists the designed ElevenLabs voices; exactly one has role "narrator". The operator's blind
listening (2026-11-07, data/voice/listening.md) chose candidate B, the existing narrator: the manifest's narrator
must be that choice. ELEVENLABS_VOICE_ID left empty takes the narrator from the manifest (config.py); a configured id
that is not the manifest's narrator fails a real run's pre-flight and `health --live` (src/ops.py).
"""
import hashlib
import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
VOICES_FILE = _ROOT / "data" / "voice" / "voices.json"
LISTENING_DIR = _ROOT / "data" / "voice" / "listening"
_MAX_BYTES = 65536


def voices(path=VOICES_FILE) -> list:
    """The manifest's voice rows; raises OSError/ValueError/TypeError on a missing, oversized or malformed file."""
    path = Path(path)
    if path.stat().st_size > _MAX_BYTES:
        raise ValueError("the voice manifest is too large")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or not isinstance(value.get("voices"), list):
        raise TypeError("the voice manifest needs a voices list")
    rows = [row for row in value["voices"] if isinstance(row, dict)]
    for row in rows:
        voice = row.get("voice_id")
        if not isinstance(voice, str) or not voice.strip() or voice != voice.strip():
            raise ValueError("the voice manifest has a voice without a valid voice_id")
    return rows


def narrator(path=VOICES_FILE) -> dict:
    """The one row with role "narrator"; none or several is an error, never a fallback to a stock voice."""
    selected = [row for row in voices(path) if row.get("role") == "narrator"]
    if len(selected) != 1:
        raise ValueError(f"the voice manifest must name exactly one narrator (it names {len(selected)})")
    return selected[0]


def default_voice_id(path=VOICES_FILE) -> str:
    """The narrator's id, or "" when the manifest cannot say: the pre-flight then explains why (no stock voice)."""
    try:
        return narrator(path)["voice_id"]
    except (OSError, ValueError, TypeError):
        return ""


def identity_problem(configured_id: str, path=VOICES_FILE) -> str:
    """Why the configured ElevenLabs voice is not the reviewed narrator, or "" when it is."""
    try:
        rows = voices(path)
        chosen = narrator(path)
    except (OSError, ValueError, TypeError) as e:
        return f"the voice manifest (data/voice/voices.json) cannot name the narrator: {e}"
    configured_id = (configured_id or "").strip()
    if configured_id == chosen["voice_id"]:
        return ""
    if not configured_id:
        return "ELEVENLABS_VOICE_ID is empty and the voice manifest names no narrator"
    row = next((r for r in rows if r["voice_id"] == configured_id), None)
    if row is None:
        return (f"ELEVENLABS_VOICE_ID {configured_id} is not in the voice manifest (data/voice/voices.json); the "
                f"narrator is {chosen['voice_id']} ({chosen.get('name', 'narrator')}). Clear the setting to use it")
    return (f"ELEVENLABS_VOICE_ID {configured_id} is the manifest's {row.get('role') or 'unassigned'} voice, not the "
            f"narrator {chosen['voice_id']} the listening record chose (data/voice/listening.md)")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def listening_problem(listening_dir=LISTENING_DIR, path=VOICES_FILE) -> str:
    """Whether the committed listening record still backs the manifest's narrator: the review and the approved sample
    match their recorded hashes, and the voice the operator chose is the narrator. "" when it does."""
    listening_dir = Path(listening_dir)
    try:
        validation = json.loads((listening_dir / "validation.json").read_text(encoding="utf-8"))
        review = json.loads((listening_dir / "review.json").read_text(encoding="utf-8"))
        if _sha256(listening_dir / "review.json") != validation.get("source_sha256"):
            return "the listening review does not match its recorded hash"
        if review.get("narrator_approved") is not True:
            return "the listening review does not approve a narrator"
        sample_file = listening_dir / "audio" / f"sample-{review.get('preferred_candidate')}.wav"
        if _sha256(sample_file) != review.get("approved_sample_sha256"):
            return "the approved listening sample does not match its recorded hash"
    except (OSError, ValueError, TypeError, AttributeError) as e:
        return f"the listening record (data/voice/listening/) cannot be read: {e}"
    chosen = default_voice_id(path)
    if validation.get("selected_voice_id") != chosen:
        return (f"the listening record chose {validation.get('selected_voice_id')}, the voice manifest's narrator is "
                f"{chosen or 'missing'}")
    return ""
