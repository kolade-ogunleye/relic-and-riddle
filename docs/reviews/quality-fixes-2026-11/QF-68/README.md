# QF-68: Cost per Reel (and per run, by stage)

Row: `docs/reviews/project-quality-review-2026-11-05.md` (`QF-68`), raised bar in `QF-AUDIT-2026-12-04.md`.

## What changed

- `src/run_cost.py` (indexed in `PROJECT.md`):
  - `run_context`, `current_run_id`, `stage_context`, `current_stage` (`contextvars`, shared cleanly for future
    log correlation) and `submit_with_context` to propagate only active `run_id` and `stage` into
    `ThreadPoolExecutor` workers (never copying unrelated context variables).
  - Single stage lookup table `STAGE_MAP` mapping all LLM tasks (including paid fallback tasks, vision/pre-voice checks,
    privacy checks, then/now viewpoint & continuity checks, callout verification, deep-dive script generation, sound
    planning) and media/voice/motion providers to the five stages: `writer`, `checks`, `voice`, `media`, `motion`.
  - `voice_cost_usd` and `music_cost_usd` pricing helpers using **list-price estimates** ($0.08/1k chars or credits for
    ElevenLabs voice/music, $16/1M chars for Azure S0; `list est.` shown on surfaces for estimated stages).
  - `summarize_run_cost` / `summarize_runs_cost`: single summation path across `llm_usage` and `media_usage` returning
    per-stage USD totals, overall run total, row counts, `tts_characters`, and `list_estimated_stages`.
  - `format_run_cost_line`: one short Telegram house-style line (`💳 <b>This run:</b> ...`, comma-separated stages with
    `list est.` where voice/music list prices apply so `telegram_ui.too_packed` stays within limit; omitted when zero
    usage rows exist).
  - `reconcile_month`: compares monthly attributed per-run totals (`run_id IS NOT NULL`) against full monthly ledger
    (`llm_spend(month) + media_spend(month)`), and splits `run_id IS NULL` rows into in-run **leaks** (`created_at`
    between `runs.created_at` and the last attributed usage row of a run that has at least one attributed row) vs
    **outside-run** spend (pre-migration historical rows whose runs have no attributed rows, review waits after a run's
    last attributed row, and non-run commands such as `/ask`, `policy_watch`, and topic proposals). `ok` fails only on
    leaks or attributed discrepancies over 1%.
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
- `src/privacy.py`: `anonymize_all` carries run context and `stage="checks"` into its worker pool via
  `submit_with_context`.
- `main.py`: binds `run_context(run_id)` across `run_cycle`, `produce_deep_dive`, `resume_run`, `_produce_and_publish`,
  and run-owned carousel draws (`redraw_carousel`, `preview_carousel`, `_draw_carousel_for_review`, and slot
  `carousel_lazy.render`); adds `stage_context` around voice, media, motion, and QA boundaries; and routes worker pool
  submissions through `submit_with_context`.
- Telegram surfaces:
  - `src/telegram_bot.py`: live review card (`_card_text`, `format_card_text`, `send_review_card`, `_render_decision`),
    V2 rich card (single `"Cost"` row inside `Run details`), `PublishReceipt._render_text`, and `stamp_review_outcome`
    (which populates the dashboard `"🧾 Last review"` cost line rendered by `control.last_review_outcome`).
  - `src/review_panel.py`: clean-chat `ReviewPanel._summary` (caption-limit safe).
  - `src/control.py`: `review_history`, `history_details`, and dashboard `last_review_outcome`.

## Measurement & offline verification

Run on the dev database copy (never mutates `<repo root>`):

```bash
python docs/reviews/quality-fixes-2026-11/QF-68/measure.py <repo root>
```

Tests (offline, no network, no API keys): `tests/test_qf68_run_cost.py` (plus source-compatibility checks
`tests/test_prevoice_lines_2026_10_28.py` and `tests/test_qf33_content_id_music.py`).
