"""QF-68 measurement script: additive migration, per-run stage costs and reconciliation.

    python docs/reviews/quality-fixes-2026-11/QF-68/measure.py <repo root>

Copies <repo root>/data/pipeline.db read-only into a temporary directory (or initializes a fresh scratch DB when
absent), blocks network sockets, drives one offline stubbed run across all five cost stages (writer, checks, voice,
media, motion), and prints JSON reporting:
  - additive migration preservation of pre-existing NULL run_id rows
  - rows carrying run_id after the run (llm_usage, media_usage, TTS characters)
  - per-stage sums across the 5 stages and rendered house-style cost line
  - monthly ledger reconciliation on both the dev DB copy and a clean attributed DB
Writes nothing inside <repo root>.
"""

from __future__ import annotations

import base64
import json
import shutil
import socket
import sqlite3
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image
from pydantic import BaseModel


class _StubOut(BaseModel):
    answer: str


def _copy_dev_db(src: Path, dst: Path) -> None:
    """Copy a SQLite DB cleanly into a scratch path without mutating the source directory."""
    try:
        src_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        dst_conn = sqlite3.connect(dst)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
    except sqlite3.Error:
        shutil.copy2(src, dst)
        for suffix in ("-wal", "-shm"):
            side = Path(str(src) + suffix)
            if side.exists():
                shutil.copy2(side, Path(str(dst) + suffix))


def measure(root: Path) -> dict:
    sys.path.insert(0, str(root))
    from src import (
        audio_engine,
        config,
        free_llm,
        gemini,
        image_gen,
        llm,
        motion,
        music,
    )
    from src.audio_engine import AudioEngine
    from src.db import PipelineDatabase

    try:
        from src import run_cost
    except ImportError as exc:
        return {"error": f"src.run_cost missing on target checkout: {exc}"}

    def no_network(*_args, **_kwargs):
        raise OSError("measure.py: network disabled")

    month = datetime.now(UTC).strftime("%Y-%m")
    dev_db_src = root / "data" / "pipeline.db"

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        tmp_db = tmp / "pipeline.db"
        dev_db_present = dev_db_src.is_file()
        if dev_db_present:
            _copy_dev_db(dev_db_src, tmp_db)

        raw = sqlite3.connect(tmp_db)
        try:
            tables = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            pre_llm_rows = (
                raw.execute("SELECT COUNT(*) FROM llm_usage").fetchone()[0] if "llm_usage" in tables else 0
            )
            pre_media_rows = (
                raw.execute("SELECT COUNT(*) FROM media_usage").fetchone()[0] if "media_usage" in tables else 0
            )
        finally:
            raw.close()

        db = PipelineDatabase(tmp_db)
        with db._conn() as conn:
            llm_cols = {r["name"] for r in conn.execute("PRAGMA table_info(llm_usage)").fetchall()}
            media_cols = {r["name"] for r in conn.execute("PRAGMA table_info(media_usage)").fetchall()}
            null_llm_after = conn.execute(
                "SELECT COUNT(*) FROM llm_usage WHERE run_id IS NULL"
            ).fetchone()[0]
            null_media_after = conn.execute(
                "SELECT COUNT(*) FROM media_usage WHERE run_id IS NULL"
            ).fetchone()[0]

        run_id = f"run_qf68_measure_{int(time.time())}"
        img_body = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "inlineData": {
                                    "mimeType": "image/png",
                                    "data": base64.b64encode(b"img").decode(),
                                }
                            }
                        ]
                    }
                }
            ]
        }
        fake_resp = SimpleNamespace(
            model="claude-sonnet-4-6",
            stop_reason="end_turn",
            _request_id="req_measure",
            parsed_output=_StubOut(answer="ok"),
            usage=SimpleNamespace(
                input_tokens=1000,
                output_tokens=400,
                cache_creation_input_tokens=0,
                cache_read_input_tokens=0,
                server_tool_use=None,
            ),
        )
        fake_client = SimpleNamespace(
            beta=SimpleNamespace(messages=SimpleNamespace(parse=lambda **kw: fake_resp))
        )

        engine = AudioEngine(
            eleven_key="measure-eleven",
            eleven_voice="voice-measure",
            azure_key="",
            azure_region="",
        )
        anchor = tmp / "anchor.png"
        Image.new("RGB", (64, 64), (20, 20, 20)).save(anchor)

        def fake_gen_music(_mood, _secs, out_path):
            out_path.write_bytes(b"mp3")
            return out_path

        def fake_motion(_img, out, on_billed=None):
            if on_billed:
                on_billed()
            out.write_bytes(b"mp4")
            return out

        patches = [
            mock.patch.object(socket.socket, "connect", no_network),
            mock.patch.object(socket, "create_connection", no_network),
            mock.patch("src.db.PipelineDatabase", lambda *a, **k: db),
            mock.patch.object(config, "GEMINI_API_KEY", "measure-gemini-billed", create=True),
            mock.patch.object(config, "GEMINI_FREE_API_KEY", "", create=True),
            mock.patch.object(config, "GROQ_LIGHT_FALLBACK", False, create=True),
            mock.patch.object(config, "ELEVENLABS_API_KEY", "measure-eleven", create=True),
            mock.patch.object(config, "GENERATIVE_GAP_FILLING", True, create=True),
            mock.patch.object(config, "IMAGE_GEN_MODEL", "gemini-3-pro-image", create=True),
            mock.patch.object(config, "IMAGE_GEN_API", "auto", create=True),
            mock.patch.object(config, "IMAGE_GEN_COST_USD", 0.14, create=True),
            mock.patch.object(config, "MEDIA_MONTHLY_BUDGET_USD", 1_000_000.0, create=True),
            mock.patch.object(config, "PAID_FALLBACK_LIGHT_MONTHLY_USD", 1_000_000.0, create=True),
            mock.patch.object(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 1_000_000.0, create=True),
            mock.patch.object(audio_engine, "VOICE_PREFER", "elevenlabs"),
            mock.patch.object(llm, "claude_available", lambda: True),
            mock.patch.object(llm, "_client", lambda: fake_client),
            mock.patch.object(llm, "_record_usage", db.record_llm_usage),
            mock.patch.object(llm, "_month_spend", db.llm_spend),
            mock.patch.object(llm, "call_cost", lambda *a, **k: 0.12),
            mock.patch.object(gemini, "structured", lambda *a, **k: _StubOut(answer="ok")),
            mock.patch.object(gemini, "last_usage", lambda: (10000, 10000)),
            mock.patch.object(free_llm, "PAID_PRICES", {"gemini-3.8-flash": (1.0, 2.0)}),
            mock.patch.object(image_gen, "is_configured", lambda v: bool(v)),
            mock.patch.object(image_gen, "list_models", lambda timeout=15.0: ["gemini-3-pro-image"]),
            mock.patch.object(
                image_gen.requests,
                "post",
                lambda *a, **k: SimpleNamespace(status_code=200, text="{}", json=lambda: img_body),
            ),
            mock.patch.object(engine, "voice_quota", lambda: {
                "tier": "creator", "status": "active", "limit": 5_000_000, "used": 0,
            }),
            mock.patch.object(engine, "_generate_elevenlabs", lambda t, p: [
                {"word": "Ancient", "start": 0.0, "dur": 0.4},
            ]),
            mock.patch.object(music, "ELEVENLABS_API_KEY", "measure-eleven"),
            mock.patch.object(music, "is_configured", lambda v: bool(v)),
            mock.patch.object(music, "generate_elevenlabs", fake_gen_music),
            mock.patch.object(motion, "providers", lambda *a, **k: [
                ("kling-3.0", lambda: True, fake_motion, 0.24),
            ]),
        ]
        for p in patches:
            p.start()
        try:
            image_gen._STATUS.clear()
            with run_cost.run_context(run_id):
                with llm.task("script_writing"):
                    llm.structured_call("sys", "usr", _StubOut)
                with llm.task("trace_check"):
                    free_llm.structured("sys", "usr", _StubOut, role="checker", task_class="light")
                engine.generate_narration(
                    "Ancient gears tracked the lunar cycle.",
                    tmp / "voice.wav",
                    licensed_only=True,
                    allow_paid=True,
                )
                image_gen.generate_image("archival bronze gear")
                music.music_for(
                    {"topic_id": "measure_t1", "title": "Measure"},
                    29.0,
                    tmp,
                    voice_quota={"tier": "creator", "status": "active", "limit": 5_000_000, "used": 0},
                    mood_record={"mood": "mysterious", "reason": "", "sections": []},
                )
                motion.animate(db, anchor, tmp / "clip.mp4")
        finally:
            image_gen._STATUS.clear()
            for p in reversed(patches):
                p.stop()

        summary = run_cost.summarize_run_cost(db, run_id)
        dev_reconcile = run_cost.reconcile_month(db, month)

        clean_db = PipelineDatabase(tmp / "clean.db")
        with run_cost.run_context("run_clean_1"):
            clean_db.record_llm_usage("claude-sonnet-4-6", 500, 200, 0, 0.18, task="script_writing")
            clean_db.record_llm_usage("claude-haiku-4-5", 100, 50, 0, 0.05, task="fact_check")
            clean_db.record_media_usage("elevenlabs", "vo.wav", 0.08, stage="voice", units=1000)
            clean_db.record_media_usage("ai-images", "img.png", 0.14, stage="media")
            clean_db.record_media_usage("kling-3.0", "clip.mp4", 0.11, stage="motion")
        clean_reconcile = run_cost.reconcile_month(clean_db, month)

        return {
            "dev_db_present": dev_db_present,
            "migration": {
                "llm_columns_present": sorted({"run_id", "stage"} & llm_cols),
                "media_columns_present": sorted({"run_id", "stage", "units"} & media_cols),
                "pre_existing_llm_rows": pre_llm_rows,
                "pre_existing_media_rows": pre_media_rows,
                "pre_existing_null_run_id_preserved": null_llm_after + null_media_after,
            },
            "rows_with_run_id_after_run": {
                "run_id": run_id,
                "llm_rows": summary["llm_rows"],
                "media_rows": summary["media_rows"],
                "total_rows": summary["row_count"],
                "tts_characters": summary["tts_characters"],
            },
            "per_stage_sums": summary["by_stage"],
            "run_total_usd": summary["total_usd"],
            "rendered_cost_line": run_cost.format_run_cost_line(summary),
            "reconciliation_dev_copy": dev_reconcile,
            "reconciliation_clean_attributed": clean_reconcile,
        }


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python measure.py <repo root>", file=sys.stderr)
        return 2
    result = measure(Path(sys.argv[1]).resolve())
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
