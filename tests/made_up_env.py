"""Writes a MADE-UP .env beside a checkout: every setting named in .env.example (commented or not), each with a wild
but type-valid value that is not the template's, so a test run beside it shows whether any test still takes a
setting from the checkout's .env (first release, round 6: tests/conftest.py makes src/config.py not read it).

    python tests/made_up_env.py <checkout>                  every name
    python tests/made_up_env.py <checkout> --importable     FONT_NAME keeps its one importable value
    python tests/made_up_env.py <checkout> NAME [NAME ...]  only these names
    python tests/made_up_env.py <checkout> --remove         deletes the file this script wrote

No value here comes from any real .env, and the script never replaces or deletes a .env it did not write (its
first line is the mark). CI writes one before the suite (.github/workflows/tests.yml): a checkout there has no .env
of its own, so without it a passing run says nothing about a tree that has one.

Without --importable the file is as hostile as a type-valid .env can be: a FONT_NAME other than the approved face
stops src/video_composer.py importing, so a process that does read the file fails at once and by name.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

MARK = "# MADE-UP settings for a test run (tests/made_up_env.py); nothing here is real"
NAME = re.compile(r"^#?\s*([A-Z][A-Z0-9_]*)=(.*)$")
# Names the code still reads that the template no longer lists (src/env_sync.ALIASES).
EXTRA = {"BEAT_IMAGES_ALLOW_SHARE_ALIKE": "false"}
# Settings whose value is one of a few words, a format or a pair that src/config.py checks at import: another
# valid choice of each. Everything else is derived from the template's own value (wild, below).
KNOWN = {
    "SCRIPT_ENGINE": "claude", "VOICE_PREFER": "azure", "MUSIC_PREFER": "elevenlabs",
    "YOUTUBE_PRIVACY": "unlisted", "YOUTUBE_SHORTS_PRIVACY": "private", "VIDEO_FORMATS": "reel,youtube",
    "MONETISED_PLATFORMS": "facebook", "AZURE_SPEECH_REGION": "westeurope", "AZURE_SPEECH_TIER": "S0",
    "NARRATOR_VOICE": "en-GB-RyanNeural", "NARRATOR_RATE": "+7%", "NARRATOR_PITCH": "+3Hz",
    "ELEVENLABS_OUTPUT_FORMAT": "mp3_44100_128", "ELEVENLABS_FALLBACK_FORMAT": "mp3_22050_32",
    "ELEVENLABS_BASIC_FALLBACK_FORMAT": "mp3_22050_32", "ELEVENLABS_FALLBACK_FORMAT_TIERS": "pro,scale",
    "FONT_NAME": "Oswald", "FONT_SIZE": "64", "DEFAULT_TIMEZONE": "Asia/Kolkata",
    "POST_TIMEZONE": "Pacific/Auckland", "CAROUSEL_DAYS": "mon,sat", "FACEBOOK_CAROUSEL_DAYS": "sat",
    "FB_TEXT_POST_DAYS": "tue:F2,thu:F1",
    "FB_PHOTO_CARD_DAYS": "wed", "REEL_POST_TIMES": "03:15,21:45", "TIKTOK_OFFSET_MINUTES": "45",
    "TIKTOK_PRIVACY_LEVEL": "PUBLIC_TO_EVERYONE", "ENGAGEMENT_ASK_PLATFORMS": "facebook,instagram",
    "RELIC_ENVIRONMENT": "production", "BACKUP_TRANSPORT": "sync-folder", "ONEDRIVE_SCOPE": "files",
    "IMAGE_GEN_API": "imagen", "IMAGE_GEN_IMAGE_SIZE": "1K", "ONNX_DML_DEVICE": "3", "RR_PLATE_FORM": "base",
    "RR_CAPTION_REEL_MEASURE": "safe_box", "RR_CAPTION_WORD_ALONE": "row",
    "TELEGRAM_BOT_TOKEN": "5550001111:MADE-UP-not-a-token", "TELEGRAM_CHAT_ID": "424242",
    "TELEGRAM_APPROVER_IDS": "424242,434343", "META_GRAPH_VERSION": "v99.0",
    "UPLOAD_POST_BASE_URL": "https://made-up.invalid/api", "HEALTHCHECK_PING_URL": "https://made-up.invalid/ping",
    "COMMONS_CONTACT": "made-up@example.invalid", "BRAND_CONTACT": "made-up@example.invalid",
    "REALESRGAN_BIN": "tools/made-up/realesrgan.exe", "BACKUP_STATUS_FILE": "data/made-up-backup-status.json",
    "BACKUP_ONEDRIVE_DIR": "made-up/onedrive", "BACKUP_SPOOL_DIR": "made-up/spool",
    "BACKUP_KEY_FILE": "made-up/backup.key", "ONEDRIVE_TOKEN_CACHE": "made-up/token.cache",
    "ONEDRIVE_BACKUP_PATH": "Made Up/Backups",
    **{f"TELEGRAM_TOPIC_{topic}": str(7001 + i)
       for i, topic in enumerate(("STUDIO", "NEEDS", "REVIEWS", "RUNS", "INFO"))},
}
IMPORTABLE = {"FONT_NAME": "Anton"}


def template(root: Path) -> dict[str, str]:
    """Every setting .env.example names, with the template's value (the first line of a name wins)."""
    names: dict[str, str] = {}
    for line in (Path(root) / ".env.example").read_text(encoding="utf-8").splitlines():
        m = NAME.match(line)
        if m:
            names.setdefault(m.group(1), m.group(2).split(" #", 1)[0].strip())
    for name, value in EXTRA.items():
        names.setdefault(name, value)
    return names


def wild(name: str, value: str, importable: bool = False) -> str:
    if importable and name in IMPORTABLE:
        return IMPORTABLE[name]
    if name in KNOWN:
        return KNOWN[name]
    if value.lower() in ("true", "false"):
        return "false" if value.lower() == "true" else "true"
    if re.fullmatch(r"-?\d+", value):
        return str(int(value) * 3 + 7)
    if re.fullmatch(r"-?\d+\.\d+", value):
        return f"{float(value) * 1.37 + 0.11:.2f}"
    if re.fullmatch(r"\d\d:\d\d", value):
        return "04:17"
    if "MODEL" in name:
        return "made-up-model-9" + (",made-up-model-8" if "," in value or name.endswith("MODELS") else "")
    return f"made-up-{name.lower()}"


def made_up(root: Path, importable: bool = False, only: frozenset[str] | set[str] = frozenset()) -> dict[str, str]:
    return {name: wild(name, value, importable) for name, value in template(root).items() if not only or name in only}


def ours(path: Path) -> bool:
    try:
        with open(path, encoding="utf-8") as f:
            return f.readline().rstrip("\r\n") == MARK
    except (OSError, UnicodeDecodeError):
        return False


def write(root: Path, importable: bool = False, only: frozenset[str] | set[str] = frozenset()) -> int:
    path = Path(root) / ".env"
    if path.exists() and not ours(path):
        raise SystemExit(f"{path} exists and was not written by this script: left as it is")
    values = made_up(root, importable, only)
    path.write_bytes((MARK + "\n" + "".join(f"{k}={v}\n" for k, v in values.items())).encode("utf-8"))
    return len(values)


def remove(root: Path) -> bool:
    path = Path(root) / ".env"
    if not path.exists():
        return False
    if not ours(path):
        raise SystemExit(f"{path} was not written by this script: left as it is")
    path.unlink()
    return True


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    root, flags = Path(argv[0]), {a for a in argv[1:] if a.startswith("--")}
    if "--remove" in flags:
        print("removed" if remove(root) else "no .env there")
        return 0
    count = write(root, "--importable" in flags, {a for a in argv[1:] if not a.startswith("--")})
    print(f"{count} made-up settings written to {root / '.env'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
