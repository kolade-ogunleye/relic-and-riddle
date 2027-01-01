"""
src/run_cost.py
===============
Per-run context propagation, stage cost accounting and monthly ledger reconciliation.

One run_id (and optional active stage) is bound via contextvars across a run's lifecycle and forwarded into worker
threads. Usage writers in ``src/db.py`` attach that context automatically, ``STAGE_MAP`` classifies every LLM task
and media/voice/motion provider into the pipeline stages (``writer``, ``checks``, ``voice``, ``media``,
``motion``) and the review-time ``preview`` (the carousel preview drawn on a tap), ``summarize_run_cost`` totals a
run by stage, ``format_run_cost_line`` renders the short Telegram house-style line, and ``reconcile_month`` compares
attributed run totals against the full monthly ledger while reporting ``NULL`` ``run_id`` rows separately.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import Executor, Future
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any, TypeVar

_T = TypeVar("_T")

STAGES: tuple[str, ...] = ("writer", "checks", "voice", "media", "motion", "preview", "ideas", "rehearsal",
                         "sources")
# A stage's name on the cost line where its key is not the words (D-08: the review's carousel preview is "carousel
# preview", never "writer").
STAGE_NAMES: dict[str, str] = {"preview": "carousel preview", "ideas": "checking ideas",
                               "rehearsal": "rehearsing posts", "sources": "comparing with sources"}
# Stages that own every call made under them: review-time work (the carousel preview, drawn on a tap long after the
# run) is that work's cost whatever its calls are labelled (its scene plan is a writer task when the run writes it).
# rc93: so is the checking of ideas, which has a monthly limit of its own and is no episode's cost.
# rc102: so is the source check before a review, whose limit is summed from the ledger, whoever answered.
OWNING_STAGES: frozenset[str] = frozenset({"preview", "ideas", "rehearsal", "sources"})

# Pricing estimates for usage channels that bill on character or credit meters rather than per-response API totals.
# ElevenLabs public API pricing (documented in docs/sources.md and src/music.py): $0.08 per 1,000 v4 TTS characters
# (1 credit per character) and $0.08 per 1,000 music credits ($0.15/min at 1,875 credits/min).
ELEVENLABS_TTS_USD_PER_CHAR: float = 0.08 / 1000.0
ELEVENLABS_MUSIC_USD_PER_CREDIT: float = 0.08 / 1000.0
# Azure Cognitive Services Speech Standard S0 Neural TTS ($16 per 1M characters); F0 and edge-tts are $0.00.
AZURE_S0_USD_PER_CHAR: float = 16.0 / 1_000_000.0

# Media channels whose spend must NOT consume the monthly AI motion + image budget cap (MEDIA_MONTHLY_BUDGET_USD).
MEDIA_CAP_EXCLUDED_STAGES: frozenset[str] = frozenset({"voice"})
MEDIA_CAP_EXCLUDED_PROVIDERS: frozenset[str] = frozenset({"elevenlabs", "azure", "edge-tts", "elevenlabs-music"})
_LIST_ESTIMATE_PROVIDERS: frozenset[str] = frozenset({"elevenlabs-music"})

# Generic fallback tags used by src/free_llm.py whose true stage comes from
# the caller's @llm_task or active stage_context.
_GENERIC_LLM_TASKS: frozenset[str] = frozenset({"paid-fallback:light", "paid-fallback:heavy",
                                               "openai-fallback:light", "openai-fallback:heavy",   # rc-openai
                                               "free:light", "free:heavy"})   # free calls' tokens, at no cost

# One table mapping every LLM task and media/voice/motion provider to one of the canonical stages.
STAGE_MAP: dict[str, str] = {
    # writer: script drafting, verified fact sheet, visual/audio planning
    "script_writing": "writer",
    "deep_dive": "writer",
    "fact_sheet": "writer",
    "topic_proposals": "writer",
    "idea_check": "checks",
    "scene_plan": "writer",
    "beat_queries": "writer",
    "beat_gap_queries": "writer",
    "photo_callouts": "writer",
    "music_mood": "writer",
    "sound_plan": "writer",
    "card_fields": "writer",
    "policy_watch": "writer",
    "issue_triage": "writer",
    "issue_digest": "writer",
    "ask": "writer",
    "probe": "writer",
    "paid-fallback:heavy": "writer",
    "openai-fallback:heavy": "writer",
    "free:heavy": "writer",
    "writer": "writer",
    # checks: verification, pre-voice matching, vision/video QA
    "fact_check": "checks",
    "second_check": "checks",
    "trace_check": "checks",
    "note_check": "checks",
    "trace_check_act": "checks",
    "evidence_check": "checks",
    "own_quotes": "sources",
    "verify_claims": "checks",
    "video_qa": "checks",
    "prevoice_check": "checks",
    "prevoice_lines": "checks",
    "image_review": "checks",
    "still_vision": "checks",
    "picture_check": "checks",
    "crop_choice": "checks",
    "photo_focus": "checks",
    "photo_views": "checks",
    "illustration_rubric": "checks",
    "illustration_reference": "checks",
    "vision_rubric": "checks",
    "reference_check": "checks",
    "then_now_check": "checks",
    "then_now_viewpoint": "checks",
    "photo_callout_verify": "checks",
    "paid-fallback:light": "checks",
    "openai-fallback:light": "checks",
    "free:light": "checks",
    "checks": "checks",
    # voice: narration synthesis
    "elevenlabs": "voice",
    "azure": "voice",
    "edge-tts": "voice",
    "voice": "voice",
    "tts": "voice",
    # media: generated stills and generated musical scores
    "ai-images": "media",
    "imagen": "media",
    "openai-images": "media",
    "image_gen": "media",
    "elevenlabs-music": "media",
    "music": "media",
    "media": "media",
    # motion: AI video clip animation
    "kling": "motion",
    "kling-3.0": "motion",
    "veo": "motion",
    "veo-3.1": "motion",
    "runway": "motion",
    "luma": "motion",
    "motion": "motion",
    # preview: work drawn at review time on the operator's tap (the carousel preview, UI-01g)
    "carousel_preview": "preview",
    "preview": "preview",
}

_RUN_ID: ContextVar[str | None] = ContextVar("rr_run_id", default=None)
_STAGE: ContextVar[str | None] = ContextVar("rr_run_stage", default=None)


def current_run_id() -> str | None:
    """Return the active run identifier bound by run_context, or None outside a run."""
    return _RUN_ID.get()


def current_stage() -> str | None:
    """Return the active cost stage bound by stage_context, or None if unset."""
    return _STAGE.get()


def normalize_stage(value: str | None) -> str | None:
    """Return a canonical stage name if value names one of STAGES, else None."""
    if not isinstance(value, str):
        return None
    key = value.strip().lower()
    return key if key in STAGES else None


@contextmanager
def run_context(run_id: str | None) -> Iterator[str | None]:
    """Bind run_id in contextvars for the duration of the with-block."""
    cleaned = run_id.strip() if isinstance(run_id, str) and run_id.strip() else None
    token = _RUN_ID.set(cleaned)
    try:
        yield cleaned
    finally:
        _RUN_ID.reset(token)


@contextmanager
def stage_context(stage: str | None) -> Iterator[str | None]:
    """Bind one of STAGES (or None) in contextvars for the duration of the with-block."""
    if stage is None or (isinstance(stage, str) and not stage.strip()):
        cleaned: str | None = None
    else:
        cleaned = normalize_stage(stage)
        if cleaned is None:
            raise ValueError(f"Unknown cost stage {stage!r}; expected one of {STAGES}")
    token = _STAGE.set(cleaned)
    try:
        yield cleaned
    finally:
        _STAGE.reset(token)


def submit_with_context(
    executor: Executor,
    fn: Callable[..., _T],
    *args: Any,
    **kwargs: Any,
) -> Future[_T]:
    """Submit fn to executor propagating only the caller's active run_id and stage."""
    run_id = current_run_id()
    stage = current_stage()

    def _run() -> _T:
        with run_context(run_id), stage_context(stage):
            return fn(*args, **kwargs)

    return executor.submit(_run)


def _lookup_stage(name: str | None) -> str | None:
    if not isinstance(name, str):
        return None
    key = name.strip().lower()
    return STAGE_MAP.get(key) if key else None


def resolve_write_stage(
    *,
    kind: str,
    name: str | None = None,
    explicit_stage: str | None = None,
    task_hint: str | None = None,
) -> str:
    """Resolve the stage stored on a newly recorded llm_usage or media_usage row."""
    direct = normalize_stage(explicit_stage)
    if direct is not None:
        return direct

    owner = current_stage()
    if owner in OWNING_STAGES:   # D-08: the carousel preview's scene plan was booked as "writer"
        return owner

    key = name.strip().lower() if isinstance(name, str) and name.strip() else ""
    if key and key not in _GENERIC_LLM_TASKS:
        mapped = STAGE_MAP.get(key)
        if mapped is not None:
            return mapped

    hinted = _lookup_stage(task_hint)
    if hinted is not None:
        return hinted

    ctx_stage = current_stage()
    if ctx_stage is not None:
        return ctx_stage

    fallback = _lookup_stage(key)
    if fallback is not None:
        return fallback

    return "writer" if kind == "llm" else "motion"


def stage_for_row(*, kind: str, name: str | None = None, stored_stage: str | None = None) -> str:
    """Resolve the canonical stage of an existing database row without consulting ambient context."""
    direct = normalize_stage(stored_stage)
    if direct is not None:
        return direct
    mapped = _lookup_stage(name)
    if mapped is not None:
        return mapped
    return "writer" if kind == "llm" else "motion"


def voice_cost_usd(provider: str, characters: int, tier: str | None = None) -> float:
    """Estimated USD cost for synthesising `characters` of TTS speech on `provider` / `tier`."""
    chars = max(0, int(characters or 0))
    if chars <= 0:
        return 0.0
    prov = (provider or "").strip().lower()
    norm_tier = (tier or "").strip().lower()
    if prov == "elevenlabs":
        if norm_tier == "free":
            return 0.0
        return round(chars * ELEVENLABS_TTS_USD_PER_CHAR, 6)
    if prov == "azure":
        if norm_tier == "s0":
            return round(chars * AZURE_S0_USD_PER_CHAR, 6)
        return 0.0
    return 0.0


def music_cost_usd(credits_estimate: int | float) -> float:
    """Estimated USD cost of an ElevenLabs Music score from its credit estimate."""
    credits = max(0.0, float(credits_estimate or 0.0))
    return round(credits * ELEVENLABS_MUSIC_USD_PER_CREDIT, 6)


def _empty_summary(run_id: str) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "total_usd": 0.0,
        "by_stage": {stage: 0.0 for stage in STAGES},
        "list_estimated_stages": [],
        "tts_characters": 0,
        "llm_rows": 0,
        "media_rows": 0,
        "row_count": 0,
    }


def _add_row(summary: dict[str, Any], *, kind: str, name: str | None, stored_stage: str | None,
             cost_usd: Any, units: Any = None) -> None:
    stage = stage_for_row(kind=kind, name=name, stored_stage=stored_stage)
    cost = float(cost_usd or 0.0)
    summary["by_stage"][stage] += cost
    if cost > 0.0 and (
        stage == "voice" or (isinstance(name, str) and name.strip().lower() in _LIST_ESTIMATE_PROVIDERS)
    ):
        est_stages = summary.setdefault("list_estimated_stages", [])
        if stage not in est_stages:
            est_stages.append(stage)
    if kind == "llm":
        summary["llm_rows"] += 1
    else:
        summary["media_rows"] += 1
        if stage == "voice" and units is not None:
            summary["tts_characters"] += max(0, int(units))
    summary["row_count"] += 1


def _finalize_summary(summary: dict[str, Any]) -> dict[str, Any]:
    by_stage = {stage: round(float(summary["by_stage"][stage]), 6) for stage in STAGES}
    summary["by_stage"] = by_stage
    summary["total_usd"] = round(sum(by_stage.values()), 6)
    summary["list_estimated_stages"] = sorted(
        summary.get("list_estimated_stages") or [],
        key=lambda s: STAGES.index(s) if s in STAGES else len(STAGES),
    )
    return summary


def summarize_runs_cost(db: Any, run_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Summarize cost by stage for each run_id in run_ids using two batched database queries."""
    ids = list(dict.fromkeys(str(rid) for rid in run_ids if rid))
    results = {rid: _empty_summary(rid) for rid in ids}
    if db is None or not ids or not hasattr(db, "_conn"):
        return results

    with db._conn() as conn:
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            marks = ",".join("?" * len(chunk))
            llm_rows = conn.execute(
                f"SELECT run_id, task, stage, cost_usd FROM llm_usage WHERE run_id IN ({marks})",
                tuple(chunk),
            ).fetchall()
            for r in llm_rows:
                _add_row(
                    results[r["run_id"]],
                    kind="llm",
                    name=r["task"],
                    stored_stage=r["stage"],
                    cost_usd=r["cost_usd"],
                )
            media_rows = conn.execute(
                f"SELECT run_id, provider, stage, units, cost_usd FROM media_usage WHERE run_id IN ({marks})",
                tuple(chunk),
            ).fetchall()
            for r in media_rows:
                _add_row(
                    results[r["run_id"]],
                    kind="media",
                    name=r["provider"],
                    stored_stage=r["stage"],
                    cost_usd=r["cost_usd"],
                    units=r["units"],
                )

    for summary in results.values():
        _finalize_summary(summary)
    return results


def summarize_run_cost(db: Any, run_id: str | None) -> dict[str, Any]:
    """Sum one run's recorded cost across its stages (writer, checks, voice, media, motion, preview)."""
    if not run_id:
        return _empty_summary("")
    return summarize_runs_cost(db, [run_id])[run_id]


def _fmt_usd(amount: float) -> str:
    if 0.0 < amount < 0.01:
        return f"${amount:.3f}"
    return f"${amount:.2f}"


def format_run_cost_line(
    source: Any,
    run_id: str | None = None,
    *,
    html_mode: bool = True,
    include_prefix: bool = True,
) -> str:
    """Format one house-style cost line for review cards, receipts and History.

    Returns ``""`` when no usage rows exist for the run so uninstrumented runs and legacy stubs keep their
    existing layout unchanged. Commas separate stage amounts inside parentheses so ``telegram_ui.too_packed`` never
    sees more than three ``·`` separators on a line.
    """
    if isinstance(source, dict) and "by_stage" in source:
        summary = source
    elif source is not None and run_id:
        summary = summarize_run_cost(source, run_id)
    else:
        return ""

    if int(summary.get("row_count") or 0) <= 0:
        return ""

    total = float(summary.get("total_usd") or 0.0)
    by_stage = summary.get("by_stage") or {}
    if "list_estimated_stages" in summary:
        estimated = set(summary.get("list_estimated_stages") or ())
    else:
        estimated = {"voice"} if float(by_stage.get("voice") or 0.0) > 0.0 else set()
    parts = []
    for stage in STAGES:
        amount = float(by_stage.get(stage) or 0.0)
        if amount > 0.0:
            suffix = " list est." if stage in estimated else ""
            parts.append(f"{STAGE_NAMES.get(stage, stage)} {_fmt_usd(amount)}{suffix}")
    breakdown = ", ".join(parts) if parts else "free tiers"
    body = f"{_fmt_usd(total)} ({breakdown})"
    if not include_prefix:
        return body
    if html_mode:
        return f"💳 <b>This run:</b> {body}"
    return f"💳 This run: {body}"


def _pct_diff(value: float, baseline: float) -> float:
    denom = abs(baseline) if baseline != 0.0 else abs(value)
    if denom == 0.0:
        return 0.0
    return round(abs(value - baseline) / denom * 100.0, 4)


def _parse_utc(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _load_run_windows(conn: Any) -> list[tuple[datetime, datetime]]:
    """Return merged UTC [runs.created_at, last attributed usage row] windows for runs with attributed usage."""
    try:
        last_attributed: dict[str, datetime] = {}
        attr_rows = conn.execute(
            "SELECT run_id, created_at FROM llm_usage WHERE run_id IS NOT NULL AND run_id != '' "
            "UNION ALL "
            "SELECT run_id, created_at FROM media_usage WHERE run_id IS NOT NULL AND run_id != ''"
        ).fetchall()
        for r in attr_rows:
            rid_raw = r["run_id"]
            rid = rid_raw.strip() if isinstance(rid_raw, str) else str(rid_raw)
            if not rid:
                continue
            ts = _parse_utc(r["created_at"])
            if ts is None:
                continue
            prev = last_attributed.get(rid)
            if prev is None or ts > prev:
                last_attributed[rid] = ts
        if not last_attributed:
            return []
        run_rows = conn.execute("SELECT run_id, created_at FROM runs").fetchall()
    except Exception:
        return []

    raw: list[tuple[datetime, datetime]] = []
    for r in run_rows:
        rid_raw = r["run_id"]
        if rid_raw is None:
            continue
        rid = rid_raw.strip() if isinstance(rid_raw, str) else str(rid_raw)
        end = last_attributed.get(rid)
        if end is None:
            continue
        start = _parse_utc(r["created_at"])
        if start is None:
            continue
        raw.append((start, end if end >= start else start))
    if not raw:
        return []
    raw.sort(key=lambda w: w[0])
    merged: list[tuple[datetime, datetime]] = [raw[0]]
    for start, end in raw[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            if end > prev_end:
                merged[-1] = (prev_start, end)
        else:
            merged.append((start, end))
    return merged


def _in_windows(created_at: Any, windows: list[tuple[datetime, datetime]]) -> bool:
    if not windows:
        return False
    ts = _parse_utc(created_at)
    if ts is None:
        return False
    return any(start <= ts <= end for start, end in windows)


def reconcile_month(db: Any, month: str | None = None) -> dict[str, Any]:
    """Compare monthly per-run cost sums against the monthly ledger and check for in-run NULL leaks.

    Rows with ``run_id IS NULL`` are split into **leaks** (written between ``runs.created_at`` and the last
    attributed usage row of a run that has attributed usage) and **outside-run** spend (pre-migration rows,
    review waits after a run's last attributed row, and non-run commands). Both are reported separately; ``ok``
    fails only on leaks (or attributed ledger discrepancy) over 1%.
    """
    target_month = (month or datetime.now(UTC).strftime("%Y-%m")).strip()[:7]

    ledger_llm_usd = round(float(db.llm_spend(target_month)), 6)
    ledger_media_usd = round(float(db.media_spend(target_month)), 6)
    ledger_total_usd = round(ledger_llm_usd + ledger_media_usd, 6)

    per_run_summaries: dict[str, dict[str, Any]] = {}
    leak_llm_usd = 0.0
    leak_media_usd = 0.0
    leak_llm_rows = 0
    leak_media_rows = 0
    outside_run_llm_usd = 0.0
    outside_run_media_usd = 0.0
    outside_run_llm_rows = 0
    outside_run_media_rows = 0
    month_stages: dict[str, float] = {stage: 0.0 for stage in STAGES}

    with db._conn() as conn:
        run_windows = _load_run_windows(conn)
        llm_rows = conn.execute(
            "SELECT run_id, task, stage, cost_usd, created_at FROM llm_usage WHERE substr(created_at, 1, 7) = ?",
            (target_month,),
        ).fetchall()
        for r in llm_rows:
            rid = r["run_id"]
            if rid is None or (isinstance(rid, str) and not rid.strip()):
                cost = float(r["cost_usd"] or 0.0)
                if _in_windows(r["created_at"], run_windows):
                    leak_llm_usd += cost
                    leak_llm_rows += 1
                else:
                    outside_run_llm_usd += cost
                    outside_run_llm_rows += 1
                continue
            rid_str = str(rid)
            summary = per_run_summaries.setdefault(rid_str, _empty_summary(rid_str))
            _add_row(summary, kind="llm", name=r["task"], stored_stage=r["stage"], cost_usd=r["cost_usd"])

        media_rows = conn.execute(
            "SELECT run_id, provider, stage, units, cost_usd, created_at "
            "FROM media_usage WHERE substr(created_at, 1, 7) = ?",
            (target_month,),
        ).fetchall()
        for r in media_rows:
            rid = r["run_id"]
            if rid is None or (isinstance(rid, str) and not rid.strip()):
                cost = float(r["cost_usd"] or 0.0)
                if _in_windows(r["created_at"], run_windows):
                    leak_media_usd += cost
                    leak_media_rows += 1
                else:
                    outside_run_media_usd += cost
                    outside_run_media_rows += 1
                continue
            rid_str = str(rid)
            summary = per_run_summaries.setdefault(rid_str, _empty_summary(rid_str))
            _add_row(
                summary,
                kind="media",
                name=r["provider"],
                stored_stage=r["stage"],
                cost_usd=r["cost_usd"],
                units=r["units"],
            )

    for summary in per_run_summaries.values():
        _finalize_summary(summary)
        for stage in STAGES:
            month_stages[stage] += float(summary["by_stage"][stage])

    month_stages = {stage: round(val, 6) for stage, val in month_stages.items()}
    runs_total_usd = round(sum(float(s["total_usd"]) for s in per_run_summaries.values()), 6)
    leak_llm_usd = round(leak_llm_usd, 6)
    leak_media_usd = round(leak_media_usd, 6)
    leak_usd = round(leak_llm_usd + leak_media_usd, 6)
    leak_rows = leak_llm_rows + leak_media_rows
    outside_run_llm_usd = round(outside_run_llm_usd, 6)
    outside_run_media_usd = round(outside_run_media_usd, 6)
    outside_run_usd = round(outside_run_llm_usd + outside_run_media_usd, 6)
    outside_run_rows = outside_run_llm_rows + outside_run_media_rows

    unattributed_llm_usd = round(leak_llm_usd + outside_run_llm_usd, 6)
    unattributed_media_usd = round(leak_media_usd + outside_run_media_usd, 6)
    unattributed_usd = round(leak_usd + outside_run_usd, 6)
    unattributed_llm_rows = leak_llm_rows + outside_run_llm_rows
    unattributed_media_rows = leak_media_rows + outside_run_media_rows
    unattributed_rows = leak_rows + outside_run_rows

    attributed_ledger_usd = round(ledger_total_usd - unattributed_usd, 6)
    if runs_total_usd > 0.0:
        leak_pct = round(leak_usd / runs_total_usd * 100.0, 4)
    else:
        leak_pct = 100.0 if leak_usd > 0.0 else 0.0
    leak_over_1pct = leak_pct > 1.0

    diff_usd = round(runs_total_usd - ledger_total_usd, 6)
    diff_pct = _pct_diff(runs_total_usd, ledger_total_usd)

    attributed_diff_usd = round(runs_total_usd - attributed_ledger_usd, 6)
    attributed_diff_pct = _pct_diff(runs_total_usd, attributed_ledger_usd)
    attributed_mismatch_over_1pct = attributed_diff_pct > 1.0

    mismatch_over_1pct = leak_over_1pct or attributed_mismatch_over_1pct
    ok = not leak_over_1pct and not attributed_mismatch_over_1pct

    return {
        "month": target_month,
        "run_count": len(per_run_summaries),
        "runs_total_usd": runs_total_usd,
        "by_stage": month_stages,
        "ledger_llm_usd": ledger_llm_usd,
        "ledger_media_usd": ledger_media_usd,
        "ledger_total_usd": ledger_total_usd,
        "leak_llm_usd": leak_llm_usd,
        "leak_media_usd": leak_media_usd,
        "leak_usd": leak_usd,
        "leak_llm_rows": leak_llm_rows,
        "leak_media_rows": leak_media_rows,
        "leak_rows": leak_rows,
        "leak_pct": leak_pct,
        "leak_over_1pct": leak_over_1pct,
        "outside_run_llm_usd": outside_run_llm_usd,
        "outside_run_media_usd": outside_run_media_usd,
        "outside_run_usd": outside_run_usd,
        "outside_run_llm_rows": outside_run_llm_rows,
        "outside_run_media_rows": outside_run_media_rows,
        "outside_run_rows": outside_run_rows,
        "unattributed_llm_usd": unattributed_llm_usd,
        "unattributed_media_usd": unattributed_media_usd,
        "unattributed_usd": unattributed_usd,
        "unattributed_llm_rows": unattributed_llm_rows,
        "unattributed_media_rows": unattributed_media_rows,
        "unattributed_rows": unattributed_rows,
        "attributed_ledger_usd": attributed_ledger_usd,
        "diff_usd": diff_usd,
        "diff_pct": diff_pct,
        "mismatch_over_1pct": mismatch_over_1pct,
        "attributed_diff_usd": attributed_diff_usd,
        "attributed_diff_pct": attributed_diff_pct,
        "attributed_mismatch_over_1pct": attributed_mismatch_over_1pct,
        "ok": ok,
    }
