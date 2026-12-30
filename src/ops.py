"""
src/ops.py
==========
Operations & maintenance suite for the Autonomous Meta Content Pipeline.
1. Logging with secret masking applied to every record (tokens never reach logs).
2. Asset Lifecycle Manager: prunes intermediate scratch (> 7 days) while preserving masters,
   narration, beds, thumbnails, captions and metadata.
3. Pre-Flight Health Checker: FFmpeg/ffprobe, disk space, fonts, connectivity, credentials.
"""

import contextvars
import json
import logging
import re
import shutil
import socket
import subprocess
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, Optional, Tuple

import requests

from . import config
from .config import BASE_DIR, OUTPUT_DIR, FONTS_DIR, is_configured
from .token_mask import meta_tokens

# Telegram bot tokens appear inside request URLs (".../bot<id>:<secret>/sendPhoto").
_TELEGRAM_TOKEN_RE = re.compile(r"bot\d+:[A-Za-z0-9_-]{20,}")
# Google API keys (Gemini) can appear in library-built URLs even though our own calls send a header.
_GOOGLE_KEY_RE = re.compile(r"AIza[0-9A-Za-z_-]{20,}")
# GitHub's tokens by their published prefixes, so one is masked even where no setting names it (a mistyped setting)
_GITHUB_TOKEN_RE = re.compile(r"(?:github_pat_|gh[pousr]_)[0-9A-Za-z_]{16,}")
# Google OAuth credentials by their known prefixes (QF-34): an access token ("ya29."), a refresh token ("1//") and
# a client secret ("GOCSPX-"), so a YouTube credential is masked even where no setting names it (the live access
# token src/youtube_analytics.py exchanges the refresh token for, a value pasted into an error).
_GOOGLE_OAUTH_RES = ((re.compile(r"ya29\.[0-9A-Za-z_.-]{10,}"), "ya29.***"),
                     (re.compile(r"(?<![0-9A-Za-z_./\-])1//[0-9A-Za-z_-]{20,}"), "1//***"),
                     (re.compile(r"GOCSPX-[0-9A-Za-z_-]{10,}"), "GOCSPX-***"))


class SecretMasker:
    """Sanitizes every configured credential out of strings."""

    SECRET_NAMES = (
        "ANTHROPIC_API_KEY",
        "ELEVENLABS_API_KEY",
        "UPLOAD_POST_API_KEY",
        "META_ACCESS_TOKEN",
        "TELEGRAM_BOT_TOKEN",
        "AZURE_SPEECH_KEY",
        "GEMINI_API_KEY",
        "META_PAGE_ACCESS_TOKEN",
        "GEMINI_FREE_API_KEY",
        "KLING_API_KEY",
        "HEALTHCHECK_PING_URL",  # the ping URL itself is the credential
        "SMITHSONIAN_API_KEY",
        "EUROPEANA_API_KEY",
        "FLICKR_API_KEY",
        "GEMINI_FREE_API_KEY_SPARE",  # were missing: an error carrying either was shown unmasked
        "GROQ_API_KEY",
        "OPENAI_API_KEY",  # the last model tier (src/openai_llm.py, rc-openai)
        "YOUTUBE_ANALYTICS_CLIENT_ID",  # the three YouTube Analytics credentials (src/youtube_analytics.py)
        "YOUTUBE_ANALYTICS_CLIENT_SECRET",
        "YOUTUBE_ANALYTICS_REFRESH_TOKEN",
        "CREDITS_PAGE_TOKEN",  # writes the public credits pages (src/github_branch.py): never shown, even in part
        "FACT_RECORD_KEY",  # signs fact-check records (src/record_signing.py): never shown, even in part
    )

    @property
    def sensitive_tokens(self):
        # Read at each use, not once at start: a credential set while the process runs is masked from then on
        tokens = [v for v in (getattr(config, n, "") for n in self.SECRET_NAMES) if is_configured(v) and len(v) > 4]
        # the record key is masked whatever it holds (review 2026-11-03, round 4: a short or "your_" key was shown):
        # such a key is never used to sign (record_signing.MIN_KEY_BYTES), but it is still not printed
        key = str(getattr(config, "FACT_RECORD_KEY", "") or "").strip()
        if len(key) >= 4 and key not in tokens:
            tokens.append(key)
        # The live YouTube Analytics access token (QF-34): held in memory only, never a setting, so SECRET_NAMES could
        # not list it. Read where the module is loaded; nothing is imported to mask a line.
        import sys
        youtube = sys.modules.get(f"{__package__}.youtube_analytics")
        live = str(((getattr(youtube, "_token", None) or {}).get("value")) or "") if youtube else ""
        if len(live) > 4 and live not in tokens:
            tokens.append(live)
        meta = sys.modules.get(f"{__package__}.meta_token")   # the Page's token, derived and in memory only (rc99)
        tokens += [t for t in (meta.secrets() if meta else []) if t not in tokens]
        return sorted(tokens, key=len, reverse=True)   # a longer secret is masked before one it contains

    def mask(self, text: str) -> str:
        if not text:
            return text
        sanitized = meta_tokens(str(text))     # by its form first: a broken one equals no setting (src/token_mask.py)
        whole = {str(getattr(config, n, "") or "") for n in ("FACT_RECORD_KEY", "CREDITS_PAGE_TOKEN")}
        import sys
        meta = sys.modules.get(f"{__package__}.meta_token")
        whole.update(meta.secrets() if meta else [])
        for token in self.sensitive_tokens:
            replacement = token[:3] + "..." + token[-3:] if len(token) > 12 and token not in whole else "***"
            sanitized = sanitized.replace(token, replacement)
        sanitized = _GOOGLE_KEY_RE.sub("AIza***", sanitized)
        sanitized = _GITHUB_TOKEN_RE.sub("***", sanitized)
        for pattern, shown in _GOOGLE_OAUTH_RES:
            sanitized = pattern.sub(shown, sanitized)
        return _TELEGRAM_TOKEN_RE.sub("bot***", sanitized)


class _MaskingFilter(logging.Filter):
    def __init__(self, masker: SecretMasker):
        super().__init__()
        self.masker = masker

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self.masker.mask(record.getMessage())
        record.args = None
        if record.exc_info and record.exc_info[1] is not None:
            record.exc_text = self.masker.mask(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        return True


def setup_logging(level: int = logging.INFO) -> None:
    """Configures root logging once; every handler masks secrets."""
    root = logging.getLogger()
    if getattr(root, "_pipeline_configured", False):
        return
    masking = _MaskingFilter(SecretMasker())
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S"))
    handler.addFilter(masking)
    root.addHandler(handler)
    # A persistent, rotating copy so a daemon or bot failure can be diagnosed after the console is gone.
    try:
        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(config.LOG_DIR / "pipeline.log", maxBytes=5_000_000,
                                           backupCount=5, encoding="utf-8")
        file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
        file_handler.addFilter(masking)
        root.addHandler(file_handler)
    except OSError as e:
        root.warning("File logging unavailable (%s); console only.", e)
    root.setLevel(level)
    # Library debug output can include full request URLs; keep it quiet.
    for noisy in ("urllib3", "httpx", "httpx2", "apscheduler.executors"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._pipeline_configured = True


log = logging.getLogger(__name__)


class AssetLifecycleManager:
    """Maintains storage hygiene by freeing the intermediate scratch of FINISHED runs older than retention_days
    (src/retention.py, QF-110): a run with a live booking or an open review, or one still being made, is never
    touched. Narration, bed, master and every record are kept for every run."""

    # Freed by an explicit allowlist (src/retention.py): the "*temp*" pattern this class used deleted the master of
    # every topic named "...temple...". Narration and bed are kept: a run's release check and rights evidence need
    # them (a run can wait weeks for approval or a slot, and published runs may need them in a dispute).

    def __init__(self, output_dir: Path = OUTPUT_DIR, retention_days: int = 7, db=None):
        self.output_dir = output_dir
        self.retention_days = retention_days
        self.db = db   # the pipeline's records, which say which runs are pending (None: none is known to be)

    def purge_intermediate_assets(self) -> Dict[str, Any]:
        from .retention import free_run_intermediates
        result = free_run_intermediates(self.output_dir, self.db, self.retention_days)
        return {"purged_count": result["purged_count"], "mb_reclaimed": result["mb_reclaimed"],
                "runs": result["runs"], "protected": result["protected"]}


class PreFlightHealthChecker:
    """Pre-run checks so a cycle fails before spending money, not halfway through."""

    # P-01: the fallback voice's fault the last live probe let pass (ElevenLabs voices the run), "" when there was
    # none, None when no live probe ran
    voice_fallback: str | None = None

    def __init__(self, min_disk_gb: float = 5.0):
        self.min_disk_gb = min_disk_gb

    def _check_binary(self, name: str) -> Tuple[bool, str]:
        try:
            res = subprocess.run([name, "-version"], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", check=True, timeout=20)
            return True, res.stdout.splitlines()[0]
        except Exception as e:
            return False, f"{name} not found or failed: {e}"

    def check_ffmpeg(self) -> Tuple[bool, str]:
        return self._check_binary("ffmpeg")

    def check_ffprobe(self) -> Tuple[bool, str]:
        return self._check_binary("ffprobe")

    def check_disk_space(self) -> Tuple[bool, str]:
        try:
            free_gb = shutil.disk_usage(str(BASE_DIR)).free / (1024 ** 3)
            if free_gb < self.min_disk_gb:
                return False, f"Insufficient disk space: {free_gb:.2f} GB free (Required: {self.min_disk_gb} GB)"
            return True, f"{free_gb:.2f} GB free disk space available"
        except Exception as e:
            return False, f"Could not check disk space: {e}"

    def check_fonts(self) -> Tuple[bool, str]:
        for name in ("Anton-Regular.ttf", "Montserrat-Variable.ttf"):
            if not (FONTS_DIR / name).exists():
                return False, f"Missing required font: {FONTS_DIR / name}"
        return True, "All required typography fonts verified on disk"

    def check_network(self) -> Tuple[bool, str]:
        try:
            with socket.create_connection(("1.1.1.1", 53), timeout=3):
                return True, "Internet connectivity verified"
        except OSError:
            return False, "No active internet connection detected"

    def check_live_credentials(self, dry_run: bool = False) -> Tuple[bool, str]:
        """Everything an unattended production cycle needs. The voice: a real run needs one recorded as commercially
        licensed (QF-127); a dry run (`dry_run`) is voiced by any configured voice, as it always was."""
        missing = self.offline_missing()
        # QF-127: a configured Azure key is not a licence. For a real run Azure counts only on a paid tier the
        # operator declared; a dry run takes the key as its test voice.
        from . import voice_licence
        azure = (is_configured(config.AZURE_SPEECH_KEY) and is_configured(config.AZURE_SPEECH_REGION)
                 and (dry_run or voice_licence.licensed("azure", voice_licence.azure_tier())))
        if not azure:
            from .audio_engine import AudioEngine  # only when needed: asks ElevenLabs for the plan
            if not (is_configured(config.ELEVENLABS_API_KEY) and self._eleven_usable(AudioEngine().voice_quota(), dry_run)):
                missing.append("a voice (AZURE_SPEECH_KEY+AZURE_SPEECH_REGION, or ElevenLabs on a paid plan)" if dry_run else
                               "a commercially licensed voice (ElevenLabs on a paid plan, or Azure Speech on a paid "
                               "tier declared with AZURE_SPEECH_TIER); ElevenLabs Free, Azure F0 and edge-tts are "
                               "for test runs only")
        if not dry_run and is_configured(config.ELEVENLABS_API_KEY):
            missing.extend(self.narrator_problems())
        if missing:
            return False, "Missing: " + "; ".join(missing)
        return True, "Script, approval and publishing credentials configured"

    @staticmethod
    def offline_missing() -> list[str]:
        """The settings check_live_credentials requires that are read from the settings alone (no request): the script
        engine's key, Telegram and its approvers, a publisher. scripts/release_check.py refuses an install on the same
        list, so the two cannot drift. Names only, never a value."""
        missing = []
        if config.SCRIPT_ENGINE == "claude" and not is_configured(config.ANTHROPIC_API_KEY):
            missing.append("ANTHROPIC_API_KEY (script writing + fact checking)")
        if config.SCRIPT_ENGINE != "claude" and not is_configured(config.GEMINI_FREE_API_KEY):
            missing.append("GEMINI_FREE_API_KEY (free script writing + fact checking)")
        if not (is_configured(config.TELEGRAM_BOT_TOKEN) and is_configured(config.TELEGRAM_CHAT_ID)):
            missing.append("TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID (human approval)")
        elif config.TELEGRAM_CHAT_ID.strip() == config.TELEGRAM_BOT_TOKEN.split(":")[0]:
            missing.append("a correct TELEGRAM_CHAT_ID: it is set to the bot's own ID; use your personal "
                           "numeric user ID (from @userinfobot) and send /start to the bot")
        if not config.TELEGRAM_APPROVER_IDS:
            missing.append("TELEGRAM_APPROVER_IDS (at least one person's numeric Telegram user ID, not the bot's ID)")
        upload_post = is_configured(config.UPLOAD_POST_API_KEY) and is_configured(config.UPLOAD_POST_USER)
        graph = (config.META_DIRECT_FALLBACK and is_configured(config.META_ACCESS_TOKEN)
                 and is_configured(config.META_IG_ACCOUNT_ID))
        if not (upload_post or graph):
            missing.append("a publisher (UPLOAD_POST_API_KEY+UPLOAD_POST_USER, or META_ACCESS_TOKEN+META_IG_ACCOUNT_ID "
                           "with META_DIRECT_FALLBACK=true)")
        return missing

    @staticmethod
    def narrator_problems() -> list[str]:
        """QF-78: the ElevenLabs voice a real run would use is the narrator of data/voice/voices.json, and the
        committed listening record (data/voice/listening/) still backs that narrator. Data only, no request."""
        from .narrator_manifest import identity_problem, listening_problem
        return [f"the reviewed narrator: {p}" for p in (identity_problem(config.ELEVENLABS_VOICE_ID),
                                                       listening_problem()) if p]

    @staticmethod
    def probe_eleven_voice(voice_id: str) -> tuple[bool | None, str]:
        """QF-77/QF-78: whether ElevenLabs holds the configured voice (GET /v1/voices/{id}: metadata, not billed).
        (True, note) when it does; (False, why) when the id is unknown to the account (a run would be voiced by the
        fallback); (None, note) when the answer says nothing about the voice (a key without voice read access,
        a server error, no connection)."""
        if not voice_id:
            return False, "no ElevenLabs voice id is configured or in the voice manifest"
        try:
            r = requests.get(f"https://api.elevenlabs.io/v1/voices/{voice_id}",
                             headers={"xi-api-key": config.ELEVENLABS_API_KEY}, timeout=15)
        except requests.RequestException as e:
            return None, f"ElevenLabs voice check unreachable ({type(e).__name__})"
        if r.status_code == 200:
            try:
                name = (r.json() or {}).get("name") or ""
            except ValueError:
                name = ""
            return True, f"ElevenLabs voice {voice_id}{f' ({name})' if name else ''} found"
        if r.status_code in (400, 404):
            return False, f"ElevenLabs has no voice {voice_id} on this account (HTTP {r.status_code})"
        return None, f"ElevenLabs voice {voice_id} not verified (HTTP {r.status_code})"

    @staticmethod
    def _eleven_usable(quota: Any, dry_run: bool) -> bool:
        """Whether the ElevenLabs plan passes the pre-flight: for a real run, the licence table's answer for the
        plan and its status (QF-127); for a dry run, the rule from before the table (any plan but Free)."""
        from . import voice_licence
        if not dry_run:
            return voice_licence.elevenlabs_licence(quota)[0]
        tier = (quota or {}).get("tier")
        return bool(tier) and tier != "free"

    def voice_gate_note(self, dry_run: bool = False) -> tuple[bool, str] | None:
        """The pre-flight's note while VOICE_REQUIRE_LICENSED=false and the run is real (QF-127): shown, never a
        reason not to start. None with the gate on or for a dry run."""
        from . import voice_licence
        note = voice_licence.gate_off_note(dry=dry_run)
        return (False, note) if note else None

    NARRATION_CHARS = config.NARRATION_CREDITS_PER_RUN  # a 115-word script with its punctuation, rounded up

    def probe_live_services(self, dry_run: bool = False) -> Tuple[bool, str]:
        """Light real calls proving the credentials work (presence alone said "OK" while Azure
        returned 401). Nothing is generated or billed. A real run needs a working voice recorded as commercially
        licensed (QF-127); a dry run (`dry_run`) needs any working voice, as it always did."""
        problems, notes = [], []
        azure_ok = False
        azure_fault = ""   # P-01: a rejected or unreachable Azure key blocks only a run Azure would have to voice
        self.voice_fallback = ""
        if is_configured(config.AZURE_SPEECH_KEY) and is_configured(config.AZURE_SPEECH_REGION):
            try:
                r = requests.post(f"https://{config.AZURE_SPEECH_REGION}.api.cognitive.microsoft.com/sts/v1.0/issueToken",
                                  headers={"Ocp-Apim-Subscription-Key": config.AZURE_SPEECH_KEY}, timeout=15)
                azure_ok = r.status_code == 200
                if azure_ok:
                    notes.append("Azure Speech key OK")
                else:
                    azure_fault = f"Azure Speech rejected the key/region (HTTP {r.status_code})"
                from . import voice_licence
                if azure_ok and not voice_licence.licensed("azure", voice_licence.azure_tier()):
                    # QF-127: a working key on the free tier is a test voice, not a licensed one. It voices a dry run.
                    azure_ok = dry_run
                    notes.append(f"Azure Speech is on {voice_licence.azure_tier().upper()}: test runs only")
            except requests.RequestException as e:
                azure_fault = f"Azure Speech unreachable ({type(e).__name__})"
        eleven_ok = False
        if is_configured(config.ELEVENLABS_API_KEY):
            from .audio_engine import AudioEngine
            quota = AudioEngine().voice_quota() or {}
            left = quota.get("limit", 0) - quota.get("used", 0)
            paid = self._eleven_usable(quota, dry_run)
            eleven_ok = paid and left >= self.NARRATION_CHARS
            if eleven_ok:
                notes.append(f"ElevenLabs {quota['tier']} plan OK ({left} characters left)")
            else:
                # a paid-looking plan the table does not license (not one of ElevenLabs' paid plans, or its
                # subscription not active) is said with that reason (QF-127)
                from . import voice_licence
                licensed, basis = voice_licence.elevenlabs_licence(quota)
                why = "" if dry_run or licensed or (quota.get("tier") or "free") == "free" else f": {basis}"
                if not quota.get("tier") and not dry_run:
                    # the subscription could not be read: neither a plan nor a balance is known, so none is said
                    problems.append(f"ElevenLabs is not usable for a licensed voice: {basis}")
                else:
                    problems.append(f"ElevenLabs is not usable for a licensed voice ({quota.get('tier') or 'unknown'} "
                                    f"plan, {left} characters left){why}")
            if eleven_ok:   # the plan can voice it: is the voice itself on the account (QF-77/78)?
                voice_found, voice_note = self.probe_eleven_voice(config.ELEVENLABS_VOICE_ID)
                if voice_found is False:   # a run would be voiced by the fallback, with only a log line
                    eleven_ok = False      # a dry run voiced by Azure says it; one with no other voice fails on it
                    (notes if dry_run and azure_ok else problems).append(voice_note)
                else:
                    notes.append(voice_note)
        if azure_fault and eleven_ok:
            # ElevenLabs voices this run (licensed for a real run, any working plan for a dry run): the fallback's
            # fault is a note and an info item (main), never a reason not to start (P-01: production's F0 key, which
            # QF-127 never counts as licensed there, stopped the daily run)
            notes.append(f"{azure_fault}: fallback voice only, the run uses ElevenLabs")
            self.voice_fallback = azure_fault
        elif azure_fault:
            problems.insert(0, azure_fault)   # Azure would have to voice it: blocking, as before (and where it was)
        if not (azure_ok or eleven_ok):
            problems.insert(0, "No working voice" if dry_run else "No working commercially licensed voice")
        if is_configured(config.GEMINI_API_KEY) and config.GEMINI_API_KEY == config.GEMINI_FREE_API_KEY:
            problems.append("GEMINI_API_KEY and GEMINI_FREE_API_KEY are the same key: the free path could be billed, "
                            "or paid features run on free-tier limits")
        for name in ("GEMINI_FREE_API_KEY", "GEMINI_API_KEY"):
            key = getattr(config, name)
            if not is_configured(key):
                continue
            try:
                r = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"pageSize": 1},
                                 headers={"x-goog-api-key": key}, timeout=15)
                if r.status_code != 200:
                    problems.append(f"{name} rejected (HTTP {r.status_code})")
                else:
                    notes.append(f"{name} OK")
            except requests.RequestException as e:
                problems.append(f"{name} unreachable ({type(e).__name__})")
        from .provider_watch import REACHABLE, UNREACHABLE, upload_post_probe
        upload = upload_post_probe()   # QF-77: a refused key or an unreachable publisher is said before a run
        if upload:   # a dry run publishes nothing: an unreachable publisher is a note there; a refused key is not
            ok = upload[0] == REACHABLE or (dry_run and upload[0] == UNREACHABLE)
            (notes if ok else problems).append(upload[1])
        if problems:
            return False, "; ".join(problems)
        return True, "; ".join(notes) or "Live services answered"

    def run_all(self, require_live: bool = False, dry_run: bool = False) -> Dict[str, Any]:
        """`dry_run`: the run this pre-flight is for is a dry run, so the voice it needs is any configured one; a
        real run (and `health --live`) needs a commercially licensed voice (QF-127)."""
        self.voice_fallback = None   # S-4: only this pre-flight's live probe says the fallback voice's state
        results = {
            "ffmpeg": self.check_ffmpeg(),
            "ffprobe": self.check_ffprobe(),
            "disk": self.check_disk_space(),
            "fonts": self.check_fonts(),
            "network": self.check_network(),
            "credentials": self.check_live_credentials(dry_run=dry_run),
        }
        gate_note = self.voice_gate_note(dry_run)
        if gate_note:   # VOICE_REQUIRE_LICENSED=false on a real run: said with the checks, never required
            results["voice gate"] = gate_note
        if config.BACKUP_ENABLED and config.BACKUP_TRANSPORT == "onedrive-api":
            from .backup_runtime import check_readiness
            results["backup"] = check_readiness() if require_live else (
                True, "API backup configured; use health --live to verify cloud and restore evidence")
        if require_live:  # prove the credentials work before a live run spends anything
            results["services"] = self.probe_live_services(dry_run=dry_run)
        required = [k for k in results if k != "voice gate" and (k != "credentials" or require_live)]
        return {
            "all_passed": all(results[k][0] for k in required),
            "details": {
                k: {"passed": ok, "msg": msg, "required": k in required}
                for k, (ok, msg) in results.items()
            },
        }


# ------------------------------------------------------------------ per-run evidence
# A run's own log at DEBUG (output/<run>/run.log) and a record of every model call it made
# (output/<run>/llm_calls.jsonl: task, model, seconds, tokens, outcome). pipeline.log keeps INFO for every
# process at once; following one run from start to end through it meant guessing where the minutes went
# (2026-10-24: the script stage's rounds could be timed only from gaps between unrelated lines).
_run_dir_for_evidence: Optional[Path] = None
NOISY_AT_DEBUG = ("PIL", "matplotlib", "numba", "onnxruntime", "charset_normalizer", "asyncio", "fontTools", "h5py",
                  "urllib3", "httpx", "httpcore", "requests", "apscheduler", "telegram", "edge_tts", "google",
                  # the Anthropic SDK and its vendored HTTP stack dump every request, prompt included (2026-10-24:
                  # 270 of 300 lines in a Claude script stage's run.log)
                  "anthropic", "httpx2", "httpcore2")


class RunLog:
    """Attaches a masked DEBUG file handler for one run's folder; the other handlers keep their level."""

    def __init__(self, run_dir: Path):
        self.run_dir = Path(run_dir)
        self.handler: Optional[logging.Handler] = None
        self._restore: list = []

    def start(self) -> "RunLog":
        global _run_dir_for_evidence
        root = logging.getLogger()
        try:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            handler = logging.FileHandler(self.run_dir / "run.log", encoding="utf-8")
        except OSError as e:
            log.debug("Run log unavailable (%s).", e)
            return self
        handler.setLevel(logging.DEBUG)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
        handler.addFilter(_MaskingFilter(SecretMasker()))
        for h in root.handlers:  # they go on showing INFO and up, whatever the root level becomes
            self._restore.append((h, h.level))
            if h.level < logging.INFO:
                h.setLevel(logging.INFO)
        self._restore.append((root, root.level))
        if root.level > logging.DEBUG:
            root.setLevel(logging.DEBUG)
        for name in NOISY_AT_DEBUG:  # a library's tag dumps are not the run's story (PIL filled the first run.log)
            noisy = logging.getLogger(name)
            self._restore.append((noisy, noisy.level))
            if noisy.level < logging.INFO:
                noisy.setLevel(logging.INFO)
        root.addHandler(handler)
        self.handler = handler
        _run_dir_for_evidence = self.run_dir
        from .font_engine import LEDGER_NAME, set_glyph_ledger
        set_glyph_ledger(self.run_dir / LEDGER_NAME)   # fallback faces and refused fields, for the review card (QF-94)
        return self

    def stop(self) -> None:
        global _run_dir_for_evidence
        if self.handler is None:
            return
        root = logging.getLogger()
        root.removeHandler(self.handler)
        self.handler.close()
        for target, level in self._restore:
            target.setLevel(level)
        self.handler, self._restore = None, []
        if _run_dir_for_evidence == self.run_dir:
            _run_dir_for_evidence = None
            from .font_engine import set_glyph_ledger
            set_glyph_ledger(None)


_meters: contextvars.ContextVar[tuple] = contextvars.ContextVar("llm_meters", default=())


@contextmanager
def on_llm_call(count, *, charge=None):
    """Listen to logical calls. A budget with a charge callback instead takes individual request costs.

    For such a budget, Gemini reports each attempt's tokens to count (including its free equivalents).
    Claude and OpenAI report priced usage or an estimate to charge, including a fallback's own rate.
    """
    token = _meters.set((*_meters.get(), (count, charge)))
    try:
        yield
    finally:
        _meters.reset(token)


def incomplete_usage(inputs: object, outputs: object, *extra: object) -> bool:
    """Only request-level meters need to distinguish a missing price from a real zero.

    A successfully answered request must have both counts and some tokens. Separate cache
    or thinking counts are optional. Refusals before a provider answers are handled separately.
    """
    if not any(charge is not None for _, charge in _meters.get()):
        return False
    counts = [inputs, outputs, *(n for n in extra if n is not None)]
    return any(type(n) is not int or n < 0 for n in counts) or not (inputs or outputs)


def record_llm_attempt(model: str, tokens_in: int, tokens_out: int) -> None:
    """A retried request can consume tokens even when it returns no usable text."""
    for count, charge in _meters.get():
        if charge is not None and (tokens_in or tokens_out):
            count(model, tokens_in, tokens_out)


def record_llm_charge(usd: float | None) -> None:
    """The same price as the provider ledger, or None when a sent request has no price or estimate."""
    for _, charge in _meters.get():
        if charge is not None:
            charge(usd)


def record_llm_call(task: str, model: str, seconds: float, tokens_in: int = 0, tokens_out: int = 0,
                    outcome: str = "ok", role: str = "", searches: int = 0, attempts: list | None = None,
                    metered_attempts: bool = False) -> None:
    """One line per model call in the current run's llm_calls.jsonl. Never raises. `attempts`: each request of
    a free-model call in order ({"key", "status", "seconds"}, and "waited": the backoff slept before it)."""
    for count, charge in _meters.get():
        if not (charge is not None and metered_attempts):
            count(model, int(tokens_in or 0), int(tokens_out or 0))
    run_dir = _run_dir_for_evidence
    if run_dir is None:
        return
    try:
        line = {"at": datetime.now(timezone.utc).isoformat(), "task": task, "role": role, "model": model,
                "seconds": round(seconds, 2), "tokens_in": tokens_in, "tokens_out": tokens_out, "outcome": outcome}
        if searches:
            line["searches"] = searches
        if attempts:
            line["attempts"] = attempts
        with (run_dir / "llm_calls.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
    except (OSError, TypeError, ValueError) as e:
        log.debug("Model call not recorded: %s", e)
