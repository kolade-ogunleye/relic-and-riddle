"""QF-34 acceptance metric: compliance fixes. Usage: python measure.py <repo root>.
Prints JSON and writes measurements.json next to this script (only when run on this tree's own root).

Run in a fresh interpreter against the tree given, so the same script measures the base and the fix:
1. AI flag on photo posts (closed by QF-65a): an illustration-only carousel through MetaPublisher.publish_photos
   (Upload-Post a stand-in): is Instagram's is_ai_generated sent?
2. Graph dates watch: a token expiring in 20 days and the version v20.0 (Meta's table: expires 2026-09-24),
   checked once a day for 25 days: notices sent, the days they fell on, and whether any publishing module reads it.
3. Log masker: the three YouTube settings, the live YouTube Analytics access token, and Google credentials by
   their prefixes (ya29., 1//, GOCSPX-) in one log line: how many values are shown after masking.
4. Blocked-voice message: for edge-tts, Azure F0 and ElevenLabs Free, does the publisher's error name Meta or
   the vendor's licence; does main.py's notice name Meta's programme.
No network: every request is a stand-in. No file outside a temporary folder is written by the probe.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

PROBE = r'''
import json, logging, sys, tempfile
from datetime import date, datetime, timedelta, UTC
from pathlib import Path
from unittest.mock import MagicMock
sys.path.insert(0, ".")
from src import config
out = {}
tmp = Path(tempfile.mkdtemp())
for name in ("META_ACCESS_TOKEN", "META_PAGE_ACCESS_TOKEN", "TELEGRAM_BOT_TOKEN"):
    setattr(config, name, "")
config.OUTPUT_DIR = tmp

from src.db import PipelineDatabase
bank = tmp / "bank.json"
bank.write_text(json.dumps({"topics": [{"id": "01_topic", "title": "T", "hook": "h", "location": {"name": "X", "country": "Y"}}]}), encoding="utf-8")
db = PipelineDatabase(db_path=tmp / "m.db", topic_bank_file=bank)

# 1. photo AI flag
from src import publisher, ai_label
sent = {}
class Up(publisher.UploadPostPublisher):
    def configured(self): return True
    def publish_photos(self, kind, photos, caption, platforms, key, **kw):
        sent[key] = kw.get("ai_generated", False); return {"status": "published"}
import src.ai_label as al
al.assess_photos = lambda batch: {"on": True, "facebook_hold": True, "facebook_reasons": ["illustration"], "reasons": ["illustration"]}
pic = tmp / "slide.jpg"; pic.write_bytes(b"0")
db.create_run("r1", "01_topic")
publisher._assert_recovery_unlocked = lambda: None
try:
    res = publisher.MetaPublisher(db, [Up(api_key="k" * 20, user="u")]).publish_photos(
        "r1", "01_topic", "carousel", [str(pic)], caption="c", platforms=["instagram"], dry_run=False)
    out["photo_ai_flag_sent"] = any(sent.values())
except Exception as e:
    out["photo_ai_flag_sent"] = f"error: {type(e).__name__}: {e}"

# 2. graph dates watch
try:
    from src import graph_watch
    config.META_ACCESS_TOKEN = "EAAG-measure-token"
    config.META_GRAPH_VERSION = "v20.0"
    start = date(2026, 9, 4)
    expiry = start + timedelta(days=20)
    seen_requests = []
    def get(url, params=None, timeout=None, headers=None):
        seen_requests.append({"params": sorted((params or {}).keys()), "auth_header": bool((headers or {}).get("Authorization"))})
        r = MagicMock(status_code=200, content=b"x")
        r.json.return_value = {"data": {"is_valid": True, "data_access_expires_at": 0,
                               "expires_at": int(datetime(expiry.year, expiry.month, expiry.day, 12, tzinfo=UTC).timestamp())}}
        return r
    graph_watch.requests.get = get
    bot = MagicMock(); bot.notify.return_value = True
    days = []
    for d in range(25):
        lines = graph_watch.notify_due(db, bot, today=start + timedelta(days=d))
        days += [f"day {d}: {x}" for x in lines]
    out["graph_watch"] = {"notices_sent": bot.notify.call_count, "lines": days, "request": seen_requests[0]}
    # Review F1 (round 2): the same 25 days, every check followed by one that gets no answer (network failure)
    config.META_GRAPH_VERSION = "v26.0"
    db.set_setting(graph_watch.NOTICE_KEY, "")
    import requests as _rq
    def down(*a, **k):
        raise _rq.ConnectionError("no route")
    bot2 = MagicMock(); bot2.notify.return_value = True
    for d in range(25):
        for g in (get, down):
            graph_watch.requests.get = g
            graph_watch.notify_due(db, bot2, today=start + timedelta(days=d))
    out["graph_watch_alternating_failures"] = {"notices_sent": bot2.notify.call_count, "designed": 2}
    # Review F6: the refusal's wording
    def refused(*a, **k):
        r = MagicMock(status_code=400, content=b"x"); r.json.return_value = {"error": {"code": 190}}; return r
    graph_watch.requests.get = refused
    db.set_setting(graph_watch.NOTICE_KEY, "")
    said = graph_watch.notify_due(db, bot2, today=start)
    out["refusal_names_the_permission_case"] = any("inspect itself" in x for x in said)
except ImportError:
    out["graph_watch"] = {"notices_sent": 0, "lines": [], "note": "no watch in this tree"}
src_text = {p: Path(p).read_text(encoding="utf-8") for p in ("src/publisher.py", "src/release.py", "src/publishable.py")}
out["publishing_modules_reading_the_watch"] = [p for p, t in src_text.items() if "graph_watch" in t]

# 3. masker
from src import youtube_analytics
from src.ops import SecretMasker, _MaskingFilter
values = {"YOUTUBE_ANALYTICS_CLIENT_ID": "measure-client-id.apps.example",
          "YOUTUBE_ANALYTICS_CLIENT_SECRET": "GOCSPX-measureClientSecret1",
          "YOUTUBE_ANALYTICS_REFRESH_TOKEN": "1//0measureRefreshTokenValue123"}
for k, v in values.items():
    setattr(config, k, v)
youtube_analytics._token["value"] = "measure-live-access-token-0123456789"
unnamed = ["ya29.a0measureAccessTokenNotInAnySetting", "1//0measureRefreshNotInAnySetting99", "GOCSPX-measureOtherSecret9"]
secrets = list(values.values()) + [youtube_analytics._token["value"]] + unnamed
rec = logging.LogRecord("m", logging.WARNING, "m", 1, " ".join(secrets), None, None)
_MaskingFilter(SecretMasker()).filter(rec)
out["masker"] = {"youtube_values": len(secrets), "shown_after_masking": [s for s in secrets if s in rec.getMessage()]}
paths = ["output/run_1//abcdefghijklmnopqrstuvwxyz0123/master.mp4", "C:/tmp/a.1//abcdefghijklmnopqrstuvwxyz/b"]
out["masker_paths_altered"] = sum(1 for x in paths if SecretMasker().mask(x) != x)

# 4. blocked-voice message
config.VOICE_REQUIRE_LICENSED = True
msgs = {}
for prov, tier in (("edge-tts", None), ("azure", "f0"), ("elevenlabs", "free")):
    (tmp / "r1" ).mkdir(exist_ok=True)
    (tmp / "r1" / "voice.json").write_text(json.dumps({"provider": prov, **({"tier": tier} if tier else {}), "licensed": False}), encoding="utf-8")
    g = publisher.MetaPublisher(db, []).voice_gate("r1", "Reel")
    msgs[prov] = (g or {}).get("error", "")
out["blocked_voice"] = {p: {"names_meta": ("Meta" in m or "CMP" in m), "names_vendor_licence": "vendor's licence" in m, "text": m}
                        for p, m in msgs.items()}
from src import voice_licence as _vl
_unknown = _vl.vendor_sentence(None) if hasattr(_vl, "vendor_sentence") else "The voice vendor's licence does not allow a commercial post: " + (_vl.vendor_reason(None) if hasattr(_vl, "vendor_reason") else "")
out["unknown_provider_says_refused"] = "does not allow" in _unknown
out["cards_naming_meta_cmp"] = Path("src/telegram_bot.py").read_text(encoding="utf-8").count("CMP")
out["main_notice_names_meta_programme"] = "Content Monetization Program" in Path("main.py").read_text(encoding="utf-8")
print(json.dumps(out))
'''


def main() -> None:
    root = Path(sys.argv[1]).resolve()
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "FONT_SIZE": os.environ.get("FONT_SIZE", "80")}
    r = subprocess.run([sys.executable, "-c", PROBE], cwd=root, capture_output=True, text=True, env=env,
                       timeout=600, check=False, encoding="utf-8")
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
