# QF-68: Cost per Reel (and per run, by stage)

Row: `docs/reviews/project-quality-review-2026-11-05.md` (`QF-68`), raised bar in `QF-AUDIT-2026-12-04.md`.

## What changed

- `src/run_cost.py` (indexed in `PROJECT.md`):
  - `run_context`, `current_run_id`, `stage_context`, `current_stage` (`contextvars`, shared cleanly for future
    log correlation) and `submit_with_context` to propagate active run/stage context into `ThreadPoolExecutor` workers.
  - Single stage lookup table `STAGE_MAP` mapping all LLM tasks (including paid fallback tasks, vision/pre-voice checks,
    privacy checks, deep-dive script generation, sound planning) and media/voice/motion providers to the five stages:
    `writer`, `checks`, `voice`, `media`, `motion`.
  - `voice_cost_usd` and `music_cost_usd` pricing helpers grounded in documented ElevenLabs / Azure rates.
  - `summarize_run_cost` / `summarize_runs_cost`: single summation path across `llm_usage` and `media_usage` returning
    per-stage USD totals, overall run total, row counts and `tts_characters`.
  - `format_run_cost_line`: one short Telegram house-style line (`💳 <b>This run:</b> ...`, comma-separated stages so
    `telegram_ui.too_packed` stays within limit; omitted when zero usage rows exist).
  - `reconcile_month`: compares monthly attributed per-run totals (`run_id IS NOT NULL`) against full monthly ledger
    (`llm_spend(month) + media_spend(month)`), flags discrepancies over 1%, and reports `run_id IS NULL` rows
    separately without silently folding or hiding them.
- `src/db.py`:
  - Additive, idempotent schema extensions on `PipelineDatabase` init via `_add_column`: nullable `run_id` and `stage`
    on `llm_usage`; nullable `run_id`, `stage`, and `units` on `media_usage`; plus indexes `idx_llm_usage_run` and
    `idx_media_usage_run`. Existing pre-migration rows stay intact with `NULL` values.
  - `record_llm_usage` and `record_media_usage` automatically resolve `run_id` and `stage` from contextvars and `STAGE_MAP`
    while keeping all legacy positional calls compatible.
  - `media_spend` gains optional `exclude_providers` / `exclude_stages` filters so `media_budget.spent` and
    `control.spend_lines` (`AI motion this month`) continue to count only AI motion + AI images against
    `MEDIA_MONTHLY_BUDGET_USD`, while un-filtered `db.media_spend(month)` still returns the full ledger total for
    reconciliation.
- `src/audio_engine.py`, `src/music.py`:
  - `AudioEngine.generate_narration` records TTS character count (`units`) and tier cost in existing `media_usage` under
    `stage="voice"` for ElevenLabs, Azure Speech, and `edge-tts`.
  - `music.music_for` records generated ElevenLabs Music scores (`elevenlabs-music`) in `media_usage` under
    `stage="media"`.
- `src/image_review.py`, `src/still_vision.py`, `src/prevoice_lines.py`, `src/sound_plan.py`,
  `src/image_quarantine.py`, `src/script_engine.py`: `@llm_task` annotations ensure paid-fallback calls preserve true
  semantic stage attribution (`checks` vs `writer`) while retaining `paid-fallback:light` / `paid-fallback:heavy` task
  labels for monthly cap tracking.
- `main.py`: binds `run_context(run_id)` across `run_cycle`, `produce_deep_dive`, `resume_run`, and `_produce_and_publish`,
  adds `stage_context` around voice, media, motion, and QA boundaries, and routes worker pool submissions through
  `submit_with_context`.
- Telegram surfaces:
  - `src/telegram_bot.py`: live review card (`_card_text`, `format_card_text`, `send_review_card`, `_render_decision`),
    V2 rich card (`_build_review_rich_blocks` paragraph + `"Cost"` row in `Run details`), `PublishReceipt._render_text`,
    and `stamp_review_outcome`.
  - `src/review_panel.py`: clean-chat `ReviewPanel._summary` (caption-limit safe).
  - `src/control.py`: `review_history` and `history_details`.

## Measurement & offline verification

Run on the dev database copy (never mutates `<repo root>`):

```bash
python docs/reviews/quality-fixes-2026-11/QF-68/measure.py <repo root>
```

Tests (offline, no network, no API keys): `tests/test_qf68_run_cost.py`.
