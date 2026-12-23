"""QF-68: per-run cost tracking across all stages, additive migration, Telegram surfaces and reconciliation."""

from __future__ import annotations

import ast
import base64
import concurrent.futures
import inspect
import json
import sqlite3
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image
from pydantic import BaseModel

from src import (
    audio_engine,
    config,
    control,
    free_llm,
    gemini,
    image_gen,
    llm,
    media_budget,
    motion,
    music,
    privacy,
    run_cost,
    telegram_ui,
)
from src.audio_engine import AudioEngine
from src.db import PipelineDatabase
from src.review_evidence import ReviewEvidence
from src.review_panel import ReviewPanel
from src.telegram_bot import PublishReceipt, TelegramApprovalBot


class _TinySchema(BaseModel):
    answer: str


def _run_coro_sync(coro):
    """Execute a stubbed coroutine synchronously without spawning an OS socketpair loop."""
    try:
        coro.send(None)
    except StopIteration as stop:
        return stop.value
    finally:
        coro.close()


@pytest.fixture
def db(tmp_path: Path) -> PipelineDatabase:
    """Isolated scratch PipelineDatabase with at least one topic present."""
    database = PipelineDatabase(tmp_path / "pipeline.db")
    if not database.list_all_topics():
        with database._conn() as conn:
            conn.execute(
                "INSERT INTO topics "
                "(id, title, sub_theme, hook, location_json, key_facts_json, hashtags_json, status, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?)",
                (
                    "antikythera_mechanism",
                    "The Antikythera Mechanism",
                    "archaeology",
                    "Bronze gears mapped the skies.",
                    json.dumps({"name": "Antikythera", "country": "Greece"}),
                    json.dumps(["Recovered in 1901"]),
                    json.dumps(["#history"]),
                    datetime.now(UTC).isoformat(),
                ),
            )
    return database


def _make_legacy_db(db_path: Path, month: str, *, with_task_col: bool = True) -> None:
    """Create a pre-QF-68 SQLite database matching production's prior schema without run_id/stage/units."""
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE topics (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                sub_theme TEXT,
                hook TEXT,
                location_json TEXT,
                key_facts_json TEXT,
                hashtags_json TEXT,
                meta_categories_json TEXT,
                status TEXT DEFAULT 'queued',
                times_published INTEGER DEFAULT 0,
                last_run_id TEXT,
                updated_at TEXT
            );
            CREATE TABLE runs (
                run_id TEXT PRIMARY KEY,
                topic_id TEXT NOT NULL,
                status TEXT NOT NULL,
                script_payload_json TEXT,
                master_video_path TEXT,
                thumbnail_cover_path TEXT,
                thumbnail_grid_path TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE approvals (
                run_id TEXT PRIMARY KEY,
                topic_id TEXT NOT NULL,
                telegram_message_id INTEGER,
                decision TEXT DEFAULT 'pending',
                decision_timestamp TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE publications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topic_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                status TEXT NOT NULL,
                response_payload_json TEXT,
                created_at TEXT NOT NULL
            );
            """
        )
        task_col = ", task TEXT" if with_task_col else ""
        conn.execute(
            f"""
            CREATE TABLE llm_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                model TEXT NOT NULL,
                input_tokens INTEGER,
                output_tokens INTEGER,
                web_searches INTEGER,
                cost_usd REAL NOT NULL,
                created_at TEXT NOT NULL
                {task_col}
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE media_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                item TEXT,
                cost_usd REAL NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        if with_task_col:
            conn.execute(
                "INSERT INTO llm_usage "
                "(model, input_tokens, output_tokens, web_searches, cost_usd, created_at, task) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("claude-sonnet-4-6", 1200, 400, 1, 0.055, f"{month}-01T10:00:00+00:00", "script_writing"),
            )
        else:
            conn.execute(
                "INSERT INTO llm_usage (model, input_tokens, output_tokens, web_searches, cost_usd, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ("claude-sonnet-4-6", 1200, 400, 1, 0.055, f"{month}-01T10:00:00+00:00"),
            )
        conn.execute(
            "INSERT INTO media_usage (provider, item, cost_usd, created_at) VALUES (?, ?, ?, ?)",
            ("kling-3.0", "legacy_motion.mp4", 0.30, f"{month}-01T10:05:00+00:00"),
        )
        conn.commit()
    finally:
        conn.close()


def test_old_schema_migration_preserves_rows_and_is_idempotent(tmp_path):
    """Startup adds nullable run_id/stage/units additively, keeps old rows NULL, and is idempotent."""
    db_path = tmp_path / "legacy.db"
    month = datetime.now(UTC).strftime("%Y-%m")
    _make_legacy_db(db_path, month, with_task_col=True)

    db1 = PipelineDatabase(db_path)
    with db1._conn() as conn:
        llm_cols = {r["name"]: r for r in conn.execute("PRAGMA table_info(llm_usage)").fetchall()}
        media_cols = {r["name"]: r for r in conn.execute("PRAGMA table_info(media_usage)").fetchall()}
        assert {"run_id", "stage"} <= set(llm_cols)
        assert llm_cols["run_id"]["notnull"] == 0
        assert llm_cols["stage"]["notnull"] == 0
        assert {"run_id", "stage", "units"} <= set(media_cols)
        assert media_cols["run_id"]["notnull"] == 0
        assert media_cols["stage"]["notnull"] == 0
        assert media_cols["units"]["notnull"] == 0

        old_llm = conn.execute("SELECT model, cost_usd, task, run_id, stage FROM llm_usage").fetchall()
        old_media = conn.execute(
            "SELECT provider, item, cost_usd, run_id, stage, units FROM media_usage"
        ).fetchall()
        assert len(old_llm) == 1
        assert dict(old_llm[0]) == {
            "model": "claude-sonnet-4-6",
            "cost_usd": pytest.approx(0.055),
            "task": "script_writing",
            "run_id": None,
            "stage": None,
        }
        assert len(old_media) == 1
        assert dict(old_media[0]) == {
            "provider": "kling-3.0",
            "item": "legacy_motion.mp4",
            "cost_usd": pytest.approx(0.30),
            "run_id": None,
            "stage": None,
            "units": None,
        }

    # Re-opening on second startup is an exact no-op and loses no data.
    db2 = PipelineDatabase(db_path)
    with run_cost.run_context("run_after_migration"):
        with llm.task("fact_check"):
            db2.record_llm_usage("claude-haiku-4-5", 100, 50, 0, 0.012, task="fact_check")
        db2.record_media_usage("ai-images", "imagen-4", 0.04)

    with db2._conn() as conn:
        rows_llm = [
            dict(r) for r in conn.execute("SELECT cost_usd, task, run_id, stage FROM llm_usage ORDER BY id")
        ]
        rows_media = [
            dict(r) for r in conn.execute("SELECT provider, cost_usd, run_id, stage FROM media_usage ORDER BY id")
        ]
    assert rows_llm[0]["run_id"] is None and rows_llm[0]["stage"] is None
    assert rows_llm[1] == {
        "cost_usd": pytest.approx(0.012),
        "task": "fact_check",
        "run_id": "run_after_migration",
        "stage": "checks",
    }
    assert rows_media[0]["run_id"] is None and rows_media[0]["stage"] is None
    assert rows_media[1] == {
        "provider": "ai-images",
        "cost_usd": pytest.approx(0.04),
        "run_id": "run_after_migration",
        "stage": "media",
    }

    # Even older databases without llm_usage.task also migrate cleanly without data loss.
    older_path = tmp_path / "very_old.db"
    _make_legacy_db(older_path, month, with_task_col=False)
    older_db = PipelineDatabase(older_path)
    with older_db._conn() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(llm_usage)").fetchall()}
        assert {"task", "run_id", "stage"} <= cols
        legacy_row = dict(conn.execute("SELECT cost_usd, task, run_id, stage FROM llm_usage").fetchone())
        assert legacy_row == {"cost_usd": pytest.approx(0.055), "task": None, "run_id": None, "stage": None}


def test_run_context_and_thread_pool_propagation(tmp_path, monkeypatch):
    """run_id and stage propagate across main.run_cycle, _produce_and_publish and worker threads."""
    import main

    db = PipelineDatabase(tmp_path / "pipeline.db")
    monkeypatch.setattr("src.db.PipelineDatabase", lambda *a, **k: db)
    if not db.list_all_topics():
        with db._conn() as conn:
            conn.execute(
                "INSERT INTO topics (id, title, status, updated_at) VALUES (?, ?, 'queued', ?)",
                ("antikythera_mechanism", "Antikythera Mechanism", datetime.now(UTC).isoformat()),
            )
    topic_id = db.list_all_topics()[0]["id"]

    seen_contexts: list[tuple[str | None, str | None]] = []

    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.db = db
    coord.health_checker = SimpleNamespace(run_all=lambda **k: {"all_passed": True, "details": {}})
    coord.lifecycle_manager = SimpleNamespace(purge_intermediate_assets=lambda: None)
    coord.topic_engine = SimpleNamespace(
        db=db,
        get_topic_by_id=lambda tid: {"id": tid, "title": "Antikythera Mechanism"},
        record_status=lambda *a, **k: None,
    )
    coord.telegram_bot = SimpleNamespace(finish_progress_card=lambda *a, **k: False)
    coord._finish_progress = lambda *a, **k: None
    coord._collect_findings = lambda *a, **k: None
    coord.progress_msg_id = None
    coord._run_started = False
    monkeypatch.setattr(main, "warn_missing_geo_files", lambda: None)
    monkeypatch.setattr(main, "warn_missing_raqm", lambda: None)
    monkeypatch.setattr(main, "warn_shipped_changes", lambda *a: None)
    monkeypatch.setattr(main, "claim_run", lambda *a, **k: True)
    monkeypatch.setattr(main, "release_run", lambda *a, **k: None)
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path / "out")

    real_produce = coord._produce_and_publish

    def fake_produce(topic, run_id, run_dir, auto_approve, dry_run, previous_status):
        seen_contexts.append((run_cost.current_run_id(), run_cost.current_stage()))
        with run_cost.stage_context("media"):
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                def worker():
                    seen_contexts.append((run_cost.current_run_id(), run_cost.current_stage()))
                    with llm.task("still_vision"):
                        db.record_llm_usage(
                            "gemini-2.5-flash", 500, 100, 0, 0.015, task="paid-fallback:light"
                        )
                    db.record_media_usage("ai-images", "still_1", 0.04)

                run_cost.submit_with_context(pool, worker).result()
        return {"status": "pending_approval", "run_id": run_id}

    monkeypatch.setattr(coord, "_produce_and_publish", fake_produce)
    out = coord.run_cycle(topic_id=topic_id, dry_run=True, run_id="run_ctx_1")

    assert out["status"] == "pending_approval"
    assert run_cost.current_run_id() is None
    assert run_cost.current_stage() is None
    assert seen_contexts == [("run_ctx_1", None), ("run_ctx_1", "media")]

    with db._conn() as conn:
        llm_row = dict(conn.execute("SELECT run_id, task, stage FROM llm_usage").fetchone())
        media_row = dict(conn.execute("SELECT run_id, provider, stage FROM media_usage").fetchone())
    # Task stays "paid-fallback:light" for monthly fallback caps, while stage captures "checks".
    assert llm_row == {"run_id": "run_ctx_1", "task": "paid-fallback:light", "stage": "checks"}
    assert media_row == {"run_id": "run_ctx_1", "provider": "ai-images", "stage": "media"}

    # Calling _produce_and_publish directly also binds run_context cleanly without run_cycle.
    direct_seen: list[str | None] = []

    class _StopDirect(RuntimeError):
        pass

    def stop_on_cancel(_run_id: str) -> None:
        direct_seen.append(run_cost.current_run_id())
        raise _StopDirect

    monkeypatch.setattr(coord, "_produce_and_publish", real_produce)
    monkeypatch.setattr(coord, "_check_cancel", stop_on_cancel)
    with pytest.raises(_StopDirect):
        coord._produce_and_publish(
            {"id": topic_id, "title": "Direct"}, "run_ctx_direct", tmp_path / "out", False, True, "queued"
        )
    assert direct_seen == ["run_ctx_direct"]
    assert run_cost.current_run_id() is None


def test_all_usage_paths_write_run_id_stage_and_tts_characters_offline(tmp_path, monkeypatch):
    """Stubbed LLM, paid fallback, image_gen, motion, music and TTS write run_id without network."""
    db = PipelineDatabase(tmp_path / "pipeline.db")
    monkeypatch.setattr("src.db.PipelineDatabase", lambda *a, **k: db)
    monkeypatch.setattr(config, "GEMINI_API_KEY", "test-gemini-billed", raising=False)
    monkeypatch.setattr(config, "GEMINI_FREE_API_KEY", "", raising=False)
    monkeypatch.setattr(config, "GROQ_LIGHT_FALLBACK", False, raising=False)
    monkeypatch.setattr(config, "ELEVENLABS_API_KEY", "test-eleven", raising=False)
    monkeypatch.setattr(config, "GENERATIVE_GAP_FILLING", True, raising=False)
    monkeypatch.setattr(config, "IMAGE_GEN_MODEL", "gemini-3-pro-image", raising=False)
    monkeypatch.setattr(config, "IMAGE_GEN_API", "auto", raising=False)
    monkeypatch.setattr(config, "IMAGE_GEN_COST_USD", 0.14, raising=False)
    monkeypatch.setattr(config, "MEDIA_MONTHLY_BUDGET_USD", 10.0, raising=False)
    monkeypatch.setattr(config, "PAID_FALLBACK_LIGHT_MONTHLY_USD", 10.0, raising=False)
    monkeypatch.setattr(config, "PAID_FALLBACK_HEAVY_MONTHLY_USD", 10.0, raising=False)
    monkeypatch.setattr(image_gen, "is_configured", lambda v: bool(v))
    monkeypatch.setattr(image_gen, "list_models", lambda timeout=15.0: ["gemini-3-pro-image"])
    image_gen._STATUS.clear()

    # Stub Anthropic structured call + ledger hook for llm.py
    fake_resp = SimpleNamespace(
        model="claude-sonnet-4-6",
        stop_reason="end_turn",
        _request_id="req_stub",
        parsed_output=_TinySchema(answer="ok"),
        usage=SimpleNamespace(
            input_tokens=1000,
            output_tokens=500,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=0,
            server_tool_use=None,
        ),
    )
    fake_client = SimpleNamespace(
        beta=SimpleNamespace(messages=SimpleNamespace(parse=lambda **kw: fake_resp))
    )
    monkeypatch.setattr(llm, "claude_available", lambda: True)
    monkeypatch.setattr(llm, "_client", lambda: fake_client)
    monkeypatch.setattr(llm, "_record_usage", db.record_llm_usage)
    monkeypatch.setattr(llm, "_month_spend", db.llm_spend)
    monkeypatch.setattr(llm, "call_cost", lambda *a, **k: 0.12)

    # Stub paid fallback path via free_llm + gemini
    monkeypatch.setattr(gemini, "structured", lambda *a, **k: _TinySchema(answer="ok"))
    monkeypatch.setattr(gemini, "last_usage", lambda: (10000, 10000))
    monkeypatch.setattr(free_llm, "PAID_PRICES", {"gemini-3.8-flash": (1.0, 2.0)}, raising=False)
    expected_fallback_cost = round(10000 / 1e6 * 1.0 + 10000 / 1e6 * 2.0, 6)

    # Stub image_gen HTTP 200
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
    monkeypatch.setattr(
        image_gen.requests,
        "post",
        lambda *a, **k: SimpleNamespace(status_code=200, text="{}", json=lambda: img_body),
    )

    # Stub AudioEngine ElevenLabs (paid creator plan)
    engine = AudioEngine(eleven_key="test-eleven", eleven_voice="voice1", azure_key="", azure_region="")
    monkeypatch.setattr(
        engine,
        "voice_quota",
        lambda: {"tier": "creator", "status": "active", "limit": 5_000_000, "used": 0},
    )
    monkeypatch.setattr(
        engine,
        "_generate_elevenlabs",
        lambda t, p: [{"word": w, "start": i * 0.4, "dur": 0.4}   # one timed word per word said
                      for i, w in enumerate("Ancient gears tracked the lunar cycle.".split())],
    )
    vo_out = tmp_path / "voice.wav"

    # Stub ElevenLabs Music HTTP 200
    def fake_gen_music(mood, secs, out_path):
        out_path.write_bytes(b"mp3")
        return out_path

    monkeypatch.setattr(music, "generate_elevenlabs", fake_gen_music)
    monkeypatch.setattr(music, "ELEVENLABS_API_KEY", "test-eleven")
    monkeypatch.setattr(music, "is_configured", lambda v: bool(v))
    # The score is bought because the library has no track to give: said here, not left to the checkout (round 10:
    # with a host's audio under data/music/ a real library track was picked and no music cost was recorded).
    monkeypatch.setattr(music, "MUSIC_DIR", tmp_path / "no_library_audio")
    assert music.load_library() == []

    # Stub AI motion provider
    img_in = tmp_path / "anchor.png"
    Image.new("RGB", (64, 64), (20, 20, 20)).save(img_in)
    clip_out = tmp_path / "clip.mp4"

    def fake_provider_run(img, out, on_billed=None):
        if on_billed:
            on_billed()
        out.write_bytes(b"mp4")
        return out

    monkeypatch.setattr(
        motion,
        "providers",
        lambda *a, **k: [("kling-3.0", lambda: True, fake_provider_run, 0.24)],
    )

    narration_text = "Ancient gears tracked the lunar cycle."
    with run_cost.run_context("run_e2e_1"):
        with llm.task("script_writing"):
            llm.structured_call("sys", "usr", _TinySchema)
        with llm.task("trace_check"):
            free_llm.structured("sys", "usr", _TinySchema, role="checker", task_class="light")
        db.record_llm_usage("claude-haiku-4-5", 10, 5, 0, 0.004, task=privacy.AMBIGUOUS_TASK)
        engine.generate_narration(narration_text, vo_out, licensed_only=True, allow_paid=True)
        image_gen.generate_image("archival bronze gear")
        music.music_for(
            {"topic_id": "t1", "title": "T"},
            29.0,
            tmp_path,
            voice_quota={"tier": "creator", "status": "active", "limit": 5_000_000, "used": 0},
            mood_record={"mood": "mysterious", "reason": "", "sections": []},
        )
        motion.animate(db, img_in, clip_out)

    image_gen._STATUS.clear()
    summary = run_cost.summarize_run_cost(db, "run_e2e_1")
    expected_music_cost = run_cost.music_cost_usd(music.music_credit_estimate(30.0))
    assert summary["tts_characters"] >= len(narration_text)
    assert summary["by_stage"]["writer"] == pytest.approx(0.12)
    assert summary["by_stage"]["checks"] == pytest.approx(expected_fallback_cost + 0.004)
    assert summary["by_stage"]["voice"] > 0.0
    assert summary["by_stage"]["media"] == pytest.approx(0.14 + expected_music_cost)
    assert summary["by_stage"]["motion"] == pytest.approx(0.24)
    assert summary["total_usd"] == pytest.approx(sum(summary["by_stage"].values()))
    assert summary["list_estimated_stages"] == ["voice", "media"]
    e2e_cost_line = run_cost.format_run_cost_line(summary)
    assert "voice $" in e2e_cost_line and " list est." in e2e_cost_line
    assert "media $" in e2e_cost_line

    # Voice and ElevenLabs music MUST NOT consume MEDIA_MONTHLY_BUDGET_USD or inflate AI motion spend.
    assert media_budget.spent(db) == pytest.approx(0.14 + 0.24)
    spend_text = "\n".join(control.spend_lines(db))
    assert "AI motion this month: $0.24" in spend_text
    assert "AI images this month: $0.14" in spend_text


def test_azure_and_edge_tts_record_voice_characters_and_tier_cost(tmp_path, monkeypatch):
    """Azure S0 bills Paid TTS per character while edge-tts records characters at $0.00."""
    db = PipelineDatabase(tmp_path / "pipeline.db")
    monkeypatch.setattr("src.db.PipelineDatabase", lambda *a, **k: db)

    azure_engine = AudioEngine(eleven_key="", azure_key="az-key", azure_region="eastus", azure_tier="S0")
    monkeypatch.setattr(
        azure_engine,
        "_generate_azure",
        lambda t, p: [{"word": "Stone", "start": 0.0, "dur": 0.3}, {"word": "arch", "start": 0.3, "dur": 0.3}],
    )
    with run_cost.run_context("run_azure_1"):
        azure_engine.generate_narration("Stone arch.", tmp_path / "az.wav", licensed_only=True, allow_paid=True)

    az_summary = run_cost.summarize_run_cost(db, "run_azure_1")
    assert az_summary["tts_characters"] == len("Stone arch.")
    expected_az_cost = run_cost.voice_cost_usd("azure", len("Stone arch."), "s0")
    assert az_summary["by_stage"]["voice"] == pytest.approx(expected_az_cost)

    edge_engine = AudioEngine(eleven_key="", azure_key="", azure_region="")

    async def fake_edge(text, out_path):
        return [{"word": "Test", "start": 0.0, "dur": 0.3}, {"word": "line", "start": 0.3, "dur": 0.3}]

    monkeypatch.setattr(edge_engine, "_generate_edge_tts", fake_edge)
    monkeypatch.setattr(audio_engine.asyncio, "run", _run_coro_sync)
    with run_cost.run_context("run_edge_1"):
        edge_engine.generate_narration("Test line.", tmp_path / "edge.wav", licensed_only=False, allow_paid=False)

    edge_summary = run_cost.summarize_run_cost(db, "run_edge_1")
    assert edge_summary["tts_characters"] == len("Test line.")
    assert edge_summary["by_stage"]["voice"] == 0.0
    line = run_cost.format_run_cost_line(edge_summary)
    assert line == "💳 <b>This run:</b> $0.00 (free tiers)"
    assert not telegram_ui.too_packed(line)


def test_stage_map_and_single_summary_function(tmp_path):
    """STAGE_MAP covers every usage kind and summarize_run_cost sums across all five stages cleanly."""
    assert set(run_cost.STAGE_MAP.values()) <= set(run_cost.STAGES)
    db = PipelineDatabase(tmp_path / "pipeline.db")
    with db._conn() as conn:
        now = datetime.now(UTC).isoformat()
        llm_sql = (
            "INSERT INTO llm_usage "
            "(model, input_tokens, output_tokens, web_searches, cost_usd, created_at, task, run_id, stage) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
        )
        media_sql = (
            "INSERT INTO media_usage (provider, item, cost_usd, created_at, run_id, stage, units) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)"
        )
        # Write rows with stage=NULL to test fallback mapping through STAGE_MAP as well as explicit rows.
        conn.execute(llm_sql, ("m", 10, 10, 0, 0.18, now, "script_writing", "r_sum", None))
        conn.execute(llm_sql, ("m", 10, 10, 0, 0.05, now, "trace_check", "r_sum", None))
        conn.execute(media_sql, ("elevenlabs", "narration.wav", 0.08, now, "r_sum", None, 1000))
        conn.execute(media_sql, ("ai-images", "img1.png", 0.14, now, "r_sum", None, None))
        conn.execute(media_sql, ("kling-3.0", "clip1.mp4", 0.11, now, "r_sum", None, None))
        # Unrelated run row must not bleed into r_sum.
        conn.execute(llm_sql, ("m", 10, 10, 0, 9.99, now, "script_writing", "r_other", "writer"))

    summary = run_cost.summarize_run_cost(db, "r_sum")
    assert summary["by_stage"] == {
        "writer": pytest.approx(0.18),
        "checks": pytest.approx(0.05),
        "voice": pytest.approx(0.08),
        "media": pytest.approx(0.14),
        "motion": pytest.approx(0.11),
        "preview": 0.0,   # D-08: the review-time carousel preview's own stage
    }
    assert summary["total_usd"] == pytest.approx(0.56)
    assert summary["tts_characters"] == 1000


def test_telegram_review_card_v2_panel_receipt_and_history_show_cost_line(db, tmp_path, monkeypatch):
    """Stubbed run renders its cost line on review card, V2 card, clean-chat panel, receipt and History."""
    topics = db.list_all_topics()
    topic_id = topics[0]["id"]
    run_id = "run_ui_cost_1"
    run_dir = tmp_path / "output" / run_id
    run_dir.mkdir(parents=True)
    monkeypatch.setattr("src.config.OUTPUT_DIR", tmp_path / "output", raising=False)
    master = run_dir / "master.mp4"
    cover = run_dir / "thumbnail_cover.jpg"
    master.write_bytes(b"mp4")
    Image.new("RGB", (180, 320), (30, 30, 30)).save(cover)

    release = {
        "dry_run": True,
        "checks": [{"name": "duration", "status": "pass", "detail": "Measured 45.0s"}],
    }
    (run_dir / "release_report.json").write_text(json.dumps(release), encoding="utf-8")
    (run_dir / "voice.json").write_text(
        json.dumps({"provider": "elevenlabs", "tier": "creator", "licensed": True}),
        encoding="utf-8",
    )
    payload = {
        "topic_id": topic_id,
        "title": "The Antikythera Mechanism",
        "hook_sentence": "Bronze gears mapped the skies two millennia ago.",
        "narration_script": "Bronze gears mapped the skies. Divers pulled them from a wreck.",
        "word_count": 11,
        "origin": "claude",
        "caption": "Bronze gears from an ancient wreck.",
        "first_comment": "Which detail stood out most?",
        "hashtags": ["#history"],
        "fact_audits": [{"claim": "Recovered in 1901", "verdict": "verified"}],
        "consensus_confidence": 95,
    }
    db.create_run(run_id, topic_id)
    db.update_run(
        run_id,
        "published",
        master_video_path=str(master),
        thumbnail_cover_path=str(cover),
        script_payload=payload,
    )
    with run_cost.run_context(run_id):
        db.record_llm_usage("claude-sonnet-4-6", 1000, 400, 0, 0.18, task="script_writing")
        db.record_llm_usage("claude-haiku-4-5", 300, 100, 0, 0.05, task="trace_check")
        db.record_media_usage("elevenlabs", "narration.wav", 0.08, stage="voice", units=1000)
        db.record_media_usage("kling-3.0", "motion_00.mp4", 0.11, stage="motion")

    expected_cost = run_cost.format_run_cost_line(db, run_id)
    expected_plain = "$0.42 (writer $0.18, checks $0.05, voice $0.08 list est., motion $0.11)"
    assert expected_cost == f"💳 <b>This run:</b> {expected_plain}"
    assert not telegram_ui.too_packed(expected_cost)
    screens_before = set(telegram_ui.SCREENS)

    # 1. Live Review Card (no test-only db= parameter on format_card_text; send_review_card injects cost line)
    assert "db" not in inspect.signature(TelegramApprovalBot.format_card_text).parameters
    live_card = TelegramApprovalBot.format_card_text(
        {**payload, "_run_cost_line": expected_cost}, run_id, release=release
    )
    assert expected_cost in live_card
    assert len(live_card) <= 4096

    from src.telegram_state import put as put_tg_state
    from src.telegram_state import review_fingerprint

    bot = TelegramApprovalBot(db=db, bot_token="123:abc", chat_id="100", approver_ids={"7"})
    sent_live_cards: list[str] = []

    def fake_api(method, **kwargs):
        if method == "sendMessage":
            sent_live_cards.append(str((kwargs.get("data") or {}).get("text") or ""))
        return {"message_id": 41}

    monkeypatch.setattr(bot, "_api", fake_api)
    put_tg_state(db, "review-media", run_id, review_fingerprint(db, run_id))
    assert bot.send_review_card(run_id, payload, release=release) == 41
    assert sent_live_cards and expected_cost in sent_live_cards[0]

    # 2. V2 Rich Review Card (shown once in Run details "Cost" row, not duplicated in body)
    monkeypatch.setattr(bot, "_api", lambda *a, **k: {"message_id": 1})
    blocks = bot._build_review_rich_blocks(
        run_id,
        payload,
        release,
        blocked=False,
        posted={
            "copy": {"reel.caption": payload["caption"], "reel.first_comment": payload["first_comment"]},
            "hashtags": ["#history"],
            "posting": "dry_run",
            "shorts": False,
            "ai_label": False,
            "ai_label_reason": "no AI visual",
        },
        run_dir=run_dir,
    )
    v2_json = json.dumps(blocks, ensure_ascii=False)
    assert v2_json.count(expected_plain) == 1
    assert "💳 This run:" not in v2_json
    details_table = next(b for b in blocks if b.get("summary") == "Run details")["blocks"][0]["cells"]
    details_map = {r[0]["text"]["text"]: r[1]["text"] for r in details_table}
    assert details_map["Cost"] == expected_plain
    for b in blocks:
        if b.get("type") == "buttons":
            for btn in b["buttons"]:
                assert len(btn["text"]) <= telegram_ui.BUTTON_LIMIT

    # 3. Clean-chat Review Panel
    panel = ReviewPanel(bot)
    panel_text, panel_rows, _ = panel._summary(
        {"run": run_id, "tab": "sum"},
        1,
        1,
        db.run_key(run_id),
        "The Antikythera Mechanism",
        payload,
        ReviewEvidence(release, {}, []),   # TG G1: the panel takes the review's evidence (report, posted, blockers)
        {},
        [],
        "",
    )
    assert expected_cost in panel_text
    assert len(panel_text) <= 1024
    for row in panel_rows:
        for btn in row:
            assert len(btn["text"]) <= telegram_ui.BUTTON_LIMIT

    # 4. Publish Receipt (V1/V2 edited receipt card + Clean-chat posted receipt + fallback stamp)
    receipt_edits: list[str] = []
    notify_texts: list[tuple[str, str | None]] = []
    stub_bot = SimpleNamespace(
        db=db,
        notify=lambda text, **k: notify_texts.append((text, k.get("key"))) or 55,
        edit_message_text=lambda mid, text, **k: receipt_edits.append(text),
    )
    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False, raising=False)
    receipt = PublishReceipt(
        stub_bot,
        run_id,
        "The Antikythera Mechanism",
        platforms=["instagram", "facebook"],
        initial={"instagram": {"status": "live"}, "facebook": {"status": "live"}},
    )
    receipt.finalize()
    assert expected_cost in receipt_edits[-1]

    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", True, raising=False)
    clean_receipt = PublishReceipt(
        stub_bot,
        run_id,
        "The Antikythera Mechanism",
        platforms=["instagram", "facebook"],
        initial={"instagram": {"status": "live"}, "facebook": {"status": "live"}},
    )
    clean_receipt.finalize()
    clean_posted = [t for t, key in notify_texts if key == f"posted:{run_id}"]
    assert clean_posted and expected_cost in clean_posted[-1]

    monkeypatch.setattr(config, "TELEGRAM_CLEAN_CHAT", False, raising=False)
    edited_stamps: list[str] = []
    monkeypatch.setattr(bot, "show_dashboard", lambda **k: False)
    monkeypatch.setattr(bot, "edit_message_text", lambda mid, text, **k: edited_stamps.append(text) or True)
    db.record_approval(run_id, topic_id, 999)
    assert bot.stamp_review_outcome(run_id, "✅ Posted to Instagram")
    assert expected_cost in edited_stamps[-1]

    # 5. History list + History details
    hist_text, hist_buttons = control.review_history(db)
    assert expected_cost in hist_text
    for line in hist_text.splitlines():
        assert not telegram_ui.too_packed(line), line
    for row in hist_buttons:
        for btn in row:
            assert len(btn["text"]) <= telegram_ui.BUTTON_LIMIT

    detail_text, detail_buttons = control.history_details(db, db.run_key(run_id))
    assert expected_cost in detail_text
    for row in detail_buttons:
        for btn in row:
            assert len(btn["text"]) <= telegram_ui.BUTTON_LIMIT

    # House rule: no new screens introduced
    assert set(telegram_ui.SCREENS) == screens_before


def test_reconciliation_match_mismatch_and_null_run_ids_separate(tmp_path):
    """reconcile_month splits NULL run_ids into in-run leaks vs outside-run spend and bases ok on leaks."""
    db = PipelineDatabase(tmp_path / "pipeline.db")
    topics = db.list_all_topics()
    if not topics:
        with db._conn() as conn:
            conn.execute(
                "INSERT INTO topics (id, title, status, updated_at) VALUES (?, ?, 'queued', ?)",
                ("recon_topic", "Recon Topic", "2026-12-01T00:00:00+00:00"),
            )
        topics = db.list_all_topics()
    topic_id = topics[0]["id"]
    month = "2026-12"
    llm_sql = (
        "INSERT INTO llm_usage "
        "(model, input_tokens, output_tokens, web_searches, cost_usd, created_at, task, run_id, stage) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
    )
    media_sql = (
        "INSERT INTO media_usage (provider, item, cost_usd, created_at, run_id, stage, units) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)"
    )

    with db._conn() as conn:
        run_sql = "INSERT INTO runs (run_id, topic_id, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?)"
        conn.execute(
            run_sql,
            ("run_a", topic_id, "published", f"{month}-03T10:00:00+00:00", f"{month}-03T10:05:00+00:00"),
        )
        conn.execute(
            run_sql,
            ("run_b", topic_id, "published", f"{month}-04T10:00:00+00:00", f"{month}-04T10:05:00+00:00"),
        )
        # Case 1: clean attributed runs ($0.31 + $0.19 = $0.50)
        conn.execute(
            llm_sql,
            ("m", 10, 10, 0, 0.21, f"{month}-03T10:00:30+00:00", "script_writing", "run_a", "writer"),
        )
        conn.execute(
            media_sql,
            ("elevenlabs", "vo.wav", 0.10, f"{month}-03T10:01:00+00:00", "run_a", "voice", 1250),
        )
        conn.execute(
            llm_sql,
            ("m", 10, 10, 0, 0.05, f"{month}-04T10:00:30+00:00", "fact_check", "run_b", "checks"),
        )
        conn.execute(
            media_sql,
            ("ai-images", "img.png", 0.14, f"{month}-04T10:02:00+00:00", "run_b", "media", None),
        )
        # Other month rows must not affect December reconciliation.
        conn.execute(
            llm_sql,
            ("m", 10, 10, 0, 4.00, "2026-11-28T10:00:00+00:00", "script_writing", "run_nov", "writer"),
        )

    clean = run_cost.reconcile_month(db, month)
    assert clean["runs_total_usd"] == pytest.approx(0.50)
    assert clean["ledger_total_usd"] == pytest.approx(0.50)
    assert clean["leak_usd"] == 0.0
    assert clean["leak_rows"] == 0
    assert clean["outside_run_usd"] == 0.0
    assert clean["outside_run_rows"] == 0
    assert clean["unattributed_usd"] == 0.0
    assert clean["diff_pct"] == 0.0
    assert clean["leak_over_1pct"] is False
    assert clean["mismatch_over_1pct"] is False
    assert clean["attributed_mismatch_over_1pct"] is False
    assert clean["ok"] is True

    # Case 2a: NULL run_id rows outside any run window (interactive / pre-migration) are reported separately;
    # they must not fail ok.
    with db._conn() as conn:
        conn.execute(llm_sql, ("m", 10, 10, 0, 0.15, f"{month}-01T08:00:00+00:00", "ask", None, None))
        conn.execute(media_sql, ("kling-3.0", "old.mp4", 0.10, f"{month}-01T08:05:00+00:00", None, None, None))

    outside_only = run_cost.reconcile_month(db, month)
    assert outside_only["runs_total_usd"] == pytest.approx(0.50)
    assert outside_only["ledger_total_usd"] == pytest.approx(0.75)
    assert outside_only["outside_run_usd"] == pytest.approx(0.25)
    assert outside_only["outside_run_rows"] == 2
    assert outside_only["leak_usd"] == 0.0
    assert outside_only["leak_rows"] == 0
    assert outside_only["unattributed_usd"] == pytest.approx(0.25)
    assert outside_only["unattributed_rows"] == 2
    assert outside_only["leak_over_1pct"] is False
    assert outside_only["mismatch_over_1pct"] is False
    assert outside_only["ok"] is True

    # Case 2b: NULL run_id row written INSIDE an attributed run window is flagged as a leak and fails ok (>1%).
    with db._conn() as conn:
        conn.execute(
            media_sql,
            ("ai-images", "leak.png", 0.04, f"{month}-03T10:00:45+00:00", None, None, None),
        )

    with_leak = run_cost.reconcile_month(db, month)
    assert with_leak["runs_total_usd"] == pytest.approx(0.50)
    assert with_leak["ledger_total_usd"] == pytest.approx(0.79)
    assert with_leak["outside_run_usd"] == pytest.approx(0.25)
    assert with_leak["outside_run_rows"] == 2
    assert with_leak["leak_usd"] == pytest.approx(0.04)
    assert with_leak["leak_rows"] == 1
    assert with_leak["leak_pct"] == pytest.approx(8.0)
    assert with_leak["leak_over_1pct"] is True
    assert with_leak["mismatch_over_1pct"] is True
    assert with_leak["ok"] is False

    # Case 3: discrepancy over 1% flags mismatch cleanly even with zero leaks.
    db_corrupt = PipelineDatabase(tmp_path / "corrupt.db")
    with db_corrupt._conn() as conn:
        conn.execute(
            llm_sql,
            ("m", 10, 10, 0, 1.00, f"{month}-05T10:00:00+00:00", "script_writing", "r_corr", "writer"),
        )
    orig_llm_spend = db_corrupt.llm_spend
    db_corrupt.llm_spend = lambda m: orig_llm_spend(m) + 0.20
    try:
        corrupt = run_cost.reconcile_month(db_corrupt, month)
    finally:
        db_corrupt.llm_spend = orig_llm_spend
    assert corrupt["mismatch_over_1pct"] is True
    assert corrupt["attributed_mismatch_over_1pct"] is True
    assert corrupt["ok"] is False

    # Case 4: discrepancy <= 1% (0.5%) does not flag a >1% mismatch.
    db2 = PipelineDatabase(tmp_path / "tol.db")
    with db2._conn() as conn:
        conn.execute(
            llm_sql,
            ("m", 10, 10, 0, 1.00, f"{month}-10T10:00:00+00:00", "script_writing", "r_tol", "writer"),
        )
    db2.llm_spend = lambda m: 1.005
    within = run_cost.reconcile_month(db2, month)
    assert within["diff_pct"] <= 1.0
    assert within["mismatch_over_1pct"] is False
    assert within["ok"] is True


def _seed_recon_topic(db: PipelineDatabase) -> str:
    topics = db.list_all_topics()
    if not topics:
        with db._conn() as conn:
            conn.execute(
                "INSERT INTO topics (id, title, status, updated_at) VALUES (?, ?, 'queued', ?)",
                ("recon_topic", "Recon Topic", "2026-12-01T00:00:00+00:00"),
            )
        topics = db.list_all_topics()
    return str(topics[0]["id"])


def test_reconciliation_old_run_without_attributed_rows_keeps_null_rows_outside_run(tmp_path):
    """(a) A NULL-run_id row inside an old run that has no attributed rows is outside-run and ok stays True."""
    db = PipelineDatabase(tmp_path / "legacy_runs.db")
    topic_id = _seed_recon_topic(db)
    month = "2026-12"
    llm_sql = (
        "INSERT INTO llm_usage "
        "(model, input_tokens, output_tokens, web_searches, cost_usd, created_at, task, run_id, stage) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
    )
    media_sql = (
        "INSERT INTO media_usage (provider, item, cost_usd, created_at, run_id, stage, units) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)"
    )

    with db._conn() as conn:
        conn.execute(
            "INSERT INTO runs (run_id, topic_id, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("run_old", topic_id, "published", f"{month}-01T08:00:00+00:00", f"{month}-01T09:00:00+00:00"),
        )
        # Pre-migration usage rows inside run_old's time span, all with run_id IS NULL.
        conn.execute(
            llm_sql, ("m", 10, 10, 0, 0.20, f"{month}-01T08:10:00+00:00", "script_writing", None, None)
        )
        conn.execute(
            media_sql, ("kling-3.0", "old.mp4", 0.15, f"{month}-01T08:20:00+00:00", None, None, None)
        )

    pre_only = run_cost.reconcile_month(db, month)
    assert pre_only["runs_total_usd"] == 0.0
    assert pre_only["outside_run_rows"] == 2
    assert pre_only["outside_run_usd"] == pytest.approx(0.35)
    assert pre_only["leak_rows"] == 0
    assert pre_only["leak_usd"] == 0.0
    assert pre_only["leak_pct"] == 0.0
    assert pre_only["ok"] is True

    # Adding a post-deploy attributed run later in the same deploy month still leaves run_old rows outside-run.
    with db._conn() as conn:
        conn.execute(
            "INSERT INTO runs (run_id, topic_id, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("run_new", topic_id, "published", f"{month}-02T10:00:00+00:00", f"{month}-02T10:05:00+00:00"),
        )
        conn.execute(
            llm_sql, ("m", 10, 10, 0, 0.50, f"{month}-02T10:02:00+00:00", "script_writing", "run_new", "writer")
        )

    mixed = run_cost.reconcile_month(db, month)
    assert mixed["runs_total_usd"] == pytest.approx(0.50)
    assert mixed["outside_run_rows"] == 2
    assert mixed["outside_run_usd"] == pytest.approx(0.35)
    assert mixed["leak_rows"] == 0
    assert mixed["leak_usd"] == 0.0
    assert mixed["ok"] is True


def test_reconciliation_null_row_between_run_start_and_last_attributed_row_is_leak(tmp_path):
    """(b) A NULL-run_id row between an attributed run's created_at and its last attributed row is a leak."""
    db = PipelineDatabase(tmp_path / "leak_window.db")
    topic_id = _seed_recon_topic(db)
    month = "2026-12"
    llm_sql = (
        "INSERT INTO llm_usage "
        "(model, input_tokens, output_tokens, web_searches, cost_usd, created_at, task, run_id, stage) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
    )
    media_sql = (
        "INSERT INTO media_usage (provider, item, cost_usd, created_at, run_id, stage, units) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)"
    )

    with db._conn() as conn:
        conn.execute(
            "INSERT INTO runs (run_id, topic_id, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("run_attr", topic_id, "published", f"{month}-03T10:00:00+00:00", f"{month}-03T20:00:00+00:00"),
        )
        conn.execute(
            llm_sql, ("m", 10, 10, 0, 0.25, f"{month}-03T10:01:00+00:00", "script_writing", "run_attr", "writer")
        )
        conn.execute(
            media_sql, ("ai-images", "hero.png", 0.25, f"{month}-03T10:04:00+00:00", "run_attr", "media", None)
        )
        # Leaks: one between runs.created_at and first attributed row, one between first and last attributed rows.
        conn.execute(
            llm_sql,
            ("m", 10, 10, 0, 0.02, f"{month}-03T10:00:30+00:00", "privacy:ambiguous-face", None, None),
        )
        conn.execute(
            media_sql, ("ai-images", "leak_mid.png", 0.03, f"{month}-03T10:02:30+00:00", None, None, None)
        )

    res = run_cost.reconcile_month(db, month)
    assert res["runs_total_usd"] == pytest.approx(0.50)
    assert res["leak_rows"] == 2
    assert res["leak_usd"] == pytest.approx(0.05)
    assert res["leak_pct"] == pytest.approx(10.0)
    assert res["outside_run_rows"] == 0
    assert res["outside_run_usd"] == 0.0
    assert res["leak_over_1pct"] is True
    assert res["ok"] is False


def test_reconciliation_null_row_after_last_attributed_row_review_wait_is_outside_run(tmp_path):
    """(c) A NULL-run_id row during the review wait after a run's last attributed row counts as outside-run."""
    db = PipelineDatabase(tmp_path / "review_wait.db")
    topic_id = _seed_recon_topic(db)
    month = "2026-12"
    llm_sql = (
        "INSERT INTO llm_usage "
        "(model, input_tokens, output_tokens, web_searches, cost_usd, created_at, task, run_id, stage) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
    )
    media_sql = (
        "INSERT INTO media_usage (provider, item, cost_usd, created_at, run_id, stage, units) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)"
    )

    with db._conn() as conn:
        # Review wait keeps runs.updated_at 32h past creation, long after the final attributed row at 10:05.
        conn.execute(
            "INSERT INTO runs (run_id, topic_id, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            ("run_wait", topic_id, "published", f"{month}-04T10:00:00+00:00", f"{month}-05T18:00:00+00:00"),
        )
        conn.execute(
            llm_sql, ("m", 10, 10, 0, 0.20, f"{month}-04T10:00:30+00:00", "script_writing", "run_wait", "writer")
        )
        conn.execute(
            media_sql, ("kling-3.0", "clip.mp4", 0.30, f"{month}-04T10:05:00+00:00", "run_wait", "motion", None)
        )
        # Non-run background calls during the review wait (after 10:05, before updated_at 2026-12-05T18:00).
        conn.execute(llm_sql, ("m", 10, 10, 0, 0.05, f"{month}-04T14:00:00+00:00", "ask", None, None))
        conn.execute(llm_sql, ("m", 10, 10, 0, 0.10, f"{month}-05T09:00:00+00:00", "policy_watch", None, None))

    res = run_cost.reconcile_month(db, month)
    assert res["runs_total_usd"] == pytest.approx(0.50)
    assert res["outside_run_rows"] == 2
    assert res["outside_run_usd"] == pytest.approx(0.15)
    assert res["leak_rows"] == 0
    assert res["leak_usd"] == 0.0
    assert res["leak_pct"] == 0.0
    assert res["leak_over_1pct"] is False
    assert res["mismatch_over_1pct"] is False
    assert res["ok"] is True


def test_anonymize_all_propagates_run_id_across_worker_pool(db, tmp_path, monkeypatch):
    """privacy.anonymize_all carries active run_id and stage='checks' into its ThreadPoolExecutor workers."""
    monkeypatch.setattr("src.db.PipelineDatabase", lambda *a, **k: db)
    monkeypatch.setattr(privacy, "FACE_PRIVACY_ENABLED", True)
    monkeypatch.setattr(privacy, "MAX_PARALLEL_IMAGES", 3)
    monkeypatch.setattr(privacy, "is_artwork", lambda p: False)
    monkeypatch.setattr(privacy, "looks_like_art", lambda p: True)
    monkeypatch.setattr(privacy, "cloud_verify", lambda: False)
    monkeypatch.setattr(privacy, "ambiguous_cloud", lambda: True)
    monkeypatch.setattr(privacy, "_cache_path", lambda p: tmp_path / "cache" / f"{Path(p).stem}_blur.png")
    monkeypatch.setattr(
        privacy,
        "_get_yunet",
        lambda w, h: SimpleNamespace(detect=lambda img: (1, [[30.0, 30.0, 50.0, 60.0, 0.91]])),
    )
    monkeypatch.setattr(privacy, "_face_geometry", lambda box, w, h: box)
    monkeypatch.setattr(privacy, "_local_verdict", lambda img, box, score: True)
    monkeypatch.setattr(privacy, "_further_faces", lambda img, known, first: ([], True))
    monkeypatch.setattr(config, "GEMINI_API_KEY", "test-gemini-billed", raising=False)
    monkeypatch.setattr(config, "GEMINI_MODEL", "gemini-3.8-flash", raising=False)

    seen_worker_ctxs: list[tuple[str | None, str | None]] = []

    def fake_post_vision(url, body, timeout=15, key=""):
        seen_worker_ctxs.append((run_cost.current_run_id(), run_cost.current_stage()))
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "usageMetadata": {"promptTokenCount": 400, "candidatesTokenCount": 20},
                "candidates": [{"content": {"parts": [{"text": '{"is_living_human": false}'}]}}],
            },
        )

    monkeypatch.setattr(privacy, "_post_vision", fake_post_vision)

    paths = []
    for idx in range(3):
        p = tmp_path / f"scene_{idx}.jpg"
        Image.new("RGB", (240, 180), (40 + idx * 30, 90, 140)).save(p)
        paths.append(p)

    with run_cost.run_context("run_priv_pool"):
        out = privacy.anonymize_all(paths)

    assert len(out) == 3
    assert len(seen_worker_ctxs) == 3
    assert set(seen_worker_ctxs) == {("run_priv_pool", "checks")}

    with db._conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT task, run_id, stage, cost_usd FROM llm_usage").fetchall()]
    assert len(rows) == 3
    assert all(r["task"] == privacy.AMBIGUOUS_TASK for r in rows)
    assert all(r["run_id"] == "run_priv_pool" for r in rows)
    assert all(r["stage"] == "checks" for r in rows)
    assert all(r["cost_usd"] > 0.0 for r in rows)


def test_submit_with_context_does_not_leak_unrelated_contextvars():
    """submit_with_context forwards only run_id and stage into workers, never unrelated ContextVars."""
    unrelated: ContextVar[str] = ContextVar("qf68_unrelated_ctx", default="clean")
    token = unrelated.set("caller-only-palette")
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            with run_cost.run_context("run_iso_1"), run_cost.stage_context("media"):
                fut = run_cost.submit_with_context(
                    pool,
                    lambda: (run_cost.current_run_id(), run_cost.current_stage(), unrelated.get()),
                )
                assert fut.result() == ("run_iso_1", "media", "clean")
            fut_outer = run_cost.submit_with_context(
                pool,
                lambda: (run_cost.current_run_id(), run_cost.current_stage(), unrelated.get()),
            )
            assert fut_outer.result() == (None, None, "clean")
    finally:
        unrelated.reset(token)


def _collect_llm_task_decorators(tree: ast.AST) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                if not isinstance(dec, ast.Call):
                    continue
                func = dec.func
                is_llm_task = (
                    (isinstance(func, ast.Name) and func.id == "llm_task")
                    or (isinstance(func, ast.Attribute) and func.attr == "llm_task")
                )
                if not is_llm_task:
                    continue
                if dec.args and isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, str):
                    found.append((dec.lineno, dec.args[0].value))
                else:
                    for kw in dec.keywords:
                        if (
                            kw.arg in {"task", "name", "label"}
                            and isinstance(kw.value, ast.Constant)
                            and isinstance(kw.value.value, str)
                        ):
                            found.append((dec.lineno, kw.value.value))
    return found


def test_every_llm_task_literal_in_src_is_in_stage_map():
    """Every @llm_task label declared under src/ maps cleanly in run_cost.STAGE_MAP."""
    sample = ast.parse('@llm_task("unmapped_sentinel")\ndef _probe():\n    return None\n')
    assert _collect_llm_task_decorators(sample) == [(1, "unmapped_sentinel")]

    src_dir = Path(__file__).resolve().parent.parent / "src"
    discovered: list[tuple[str, int, str]] = []
    for py_file in sorted(src_dir.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for lineno, label in _collect_llm_task_decorators(tree):
            discovered.append((py_file.name, lineno, label))

    assert discovered
    labels = {label for _, _, label in discovered}
    for needed in ("then_now_check", "then_now_viewpoint", "photo_callout_verify"):
        assert needed in labels
        assert run_cost.STAGE_MAP[needed] == "checks"

    unmapped = [(fname, ln, lbl) for fname, ln, lbl in discovered if lbl not in run_cost.STAGE_MAP]
    assert not unmapped, f"Unmapped @llm_task label(s): {unmapped}"
    assert all(run_cost.STAGE_MAP[lbl] in run_cost.STAGES for lbl in labels)


def test_carousel_draws_bind_run_id(db, tmp_path, monkeypatch):
    """Run-owned carousel draws (review, preview, redraw and due slot) bind run_context and stage='media'."""
    import main
    from src import carousel_lazy

    topic_id = db.list_all_topics()[0]["id"]
    run_dir = tmp_path / "out" / "r_car"
    run_dir.mkdir(parents=True)
    master = run_dir / "master.mp4"
    master.write_bytes(b"mp4")
    slide = run_dir / "slide_0.jpg"
    slide.write_bytes(b"jpg")

    for rid, status in (("r_car", "pending_approval"), ("r_car_redraw", "scheduled"), ("r_car_slot", "published")):
        db.create_run(rid, topic_id)
        db.update_run(
            rid,
            status,
            master_video_path=str(master),
            script_payload={"title": f"Episode {rid}", "topic_id": topic_id},
        )

    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.db = db
    coord.multiformat_gen = SimpleNamespace()
    monkeypatch.setattr(main, "QualityAuditor", lambda: SimpleNamespace())

    seen: list[tuple[str, str | None, str | None]] = []

    def _record_call(action: str, ret: Any):
        def _fn(*args, **kwargs):
            seen.append((action, run_cost.current_run_id(), run_cost.current_stage()))
            db.record_media_usage("ai-images", f"carousel_{action}", 0.02)
            return ret

        return _fn

    monkeypatch.setattr(carousel_lazy, "draw_for_review", _record_call("draw_for_review", {"slides": []}))
    monkeypatch.setattr(carousel_lazy, "planned", lambda d: True)
    monkeypatch.setattr(carousel_lazy, "draw", _record_call("draw", {"slides": []}))
    monkeypatch.setattr(carousel_lazy, "plan_problem", lambda d: None)
    monkeypatch.setattr(carousel_lazy, "discard", _record_call("discard", True))
    monkeypatch.setattr(carousel_lazy, "render", _record_call("render", [str(slide)]))

    coord._draw_carousel_for_review("r_car", run_dir, {"title": "Episode r_car"})
    coord.preview_carousel("r_car")

    now = datetime.now(UTC)
    with db._conn() as conn:
        failed_post_id = conn.execute(
            "INSERT INTO scheduled_posts "
            "(run_id, kind, due_at, status, files_json, detail_json, created_at, updated_at) "
            "VALUES (?, 'carousel', NULL, 'failed', '[]', ?, ?, ?)",
            ("r_car_redraw", json.dumps({"held": True, "error": "layout"}), now.isoformat(), now.isoformat()),
        ).lastrowid
        slot_post_id = conn.execute(
            "INSERT INTO scheduled_posts "
            "(run_id, kind, due_at, status, files_json, detail_json, created_at, updated_at) "
            "VALUES (?, 'carousel', NULL, 'waiting', '[]', '{}', ?, ?)",
            ("r_car_slot", now.isoformat(), now.isoformat()),
        ).lastrowid

    coord._approval_broken = lambda rid: None
    coord._may_post = lambda rid: True
    coord._watch_carousel_spacing = lambda _now: None
    coord._expire_held_carousels = lambda _now: None
    coord._spacing_holds = lambda post, run, slot: False
    coord._post_photos = lambda post, run, kind: "ok"
    monkeypatch.setattr(main.post_schedule, "carousel_reel", lambda d_, p: (None, now - timedelta(hours=50)))
    monkeypatch.setattr(main.post_schedule, "first_carousel_slot", lambda reel_at, now=None: now)
    monkeypatch.setattr(main.post_schedule, "carousel_time", lambda _d: now)
    monkeypatch.setattr(main.post_schedule, "carousel_expired", lambda _s, _r: False)
    monkeypatch.setattr(main.post_schedule, "fmt", lambda dt: "today")

    monkeypatch.setattr(
        "src.posting_view.carousel_outlook",
        lambda *a, **k: {"plan": {failed_post_id: now}, "refused": {}},
    )
    outcome = coord.redraw_carousel(failed_post_id)
    assert outcome.done is True

    monkeypatch.setattr(
        "src.posting_view.carousel_outlook",
        lambda *a, **k: {"plan": {slot_post_id: now}, "refused": {}},
    )
    coord._post_carousel_if_due(now)

    assert seen == [
        ("draw_for_review", "r_car", "media"),
        ("draw", "r_car", "preview"),   # D-08: the review's preview is its own stage
        ("discard", "r_car_redraw", "media"),
        ("render", "r_car_slot", "media"),
    ]
    assert run_cost.current_run_id() is None
    assert run_cost.current_stage() is None

    with db._conn() as conn:
        car_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT run_id, item, stage FROM media_usage WHERE item LIKE 'carousel_%' ORDER BY id"
            ).fetchall()
        ]
    assert car_rows == [
        {"run_id": "r_car", "item": "carousel_draw_for_review", "stage": "media"},
        {"run_id": "r_car", "item": "carousel_draw", "stage": "preview"},   # D-08: the review's preview
        {"run_id": "r_car_redraw", "item": "carousel_discard", "stage": "media"},
        {"run_id": "r_car_slot", "item": "carousel_render", "stage": "media"},
    ]
