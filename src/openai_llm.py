"""
src/openai_llm.py
=================
OpenAI, the last model tier (rc-openai, operator 2026-12-08): free Gemini, billed Gemini and Claude are tried first
(src/free_llm.call), and a call they all failed on a timeout, an outage or a reached cap comes here, so one
provider's outage never stops a run. Off unless OPENAI_FALLBACK is true, OPENAI_API_KEY is set and
OPENAI_MONTHLY_BUDGET_USD is above zero and not yet spent this month (ready()).

The official SDK (`openai`, pinned in requirements.txt) and its Responses API: one request per call
(max_retries=0: the tier answers or the call fails at once, as rc-failover moves every tier on after its first
timeout or unavailability), the answer held to the caller's Pydantic class by a strict JSON-schema text format
(developers.openai.com/api/docs/guides/structured-outputs, read 2026-12-08) and validated here. The schema is the
SDK's own strict conversion (openai.lib._pydantic.to_strict_json_schema, what responses.parse sends) without
"default" keywords: strict mode makes every field required anyway, and the supported-schema list does not include
"default". Images (llm.image_block's base64 blocks) go as input_image data URLs.

Every call is a line in the run's llm_calls.jsonl (src/ops.record_llm_call: task, model, seconds, tokens, outcome)
and, when OpenAI billed it, a row in llm_usage with its estimated cost (task "openai-fallback:<light|heavy>"), which
counts against OPENAI_MONTHLY_BUDGET_USD only (db.claude_cap_spend leaves it out of Claude's cap). The key is
never logged: it is in src/ops.SecretMasker's list, and a rejected key's error is not chained into the traceback.
Web-search research stays on Gemini and Claude: its evidence is each citation's quoted source passage, which the
Responses web-search tool's url_citation annotations (an index into the answer) do not carry.
"""

import logging
import time
from datetime import UTC, datetime
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from . import config
from .llm import CreditExhausted, LLMError, ProviderUnavailable, current_task, note_served

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

TASK_PREFIX = "openai-fallback"   # llm_usage task "openai-fallback:light" / ":heavy"
# Standard-tier prices, USD per million tokens: (input, cached input, output, 30-minute cache write), short context
# (at most LONG_CONTEXT_TOKENS input tokens) and long context. From developers.openai.com/api/docs/pricing, the
# "Standard pricing data" table, read 2026-12-08. Reasoning tokens are billed as output tokens
# (developers.openai.com/api/docs/guides/reasoning). A model not listed is priced as the dearest one listed, so an
# estimate never runs under the cap's real spend.
PRICES = {
    "gpt-6.2-astra": ((8.00, 0.40, 40.00, 10.00), (16.00, 0.80, 60.00, 20.00)),
    "gpt-6.2-sol": ((2.00, 0.10, 10.00, 2.50), (4.00, 0.20, 15.00, 5.00)),
    "gpt-6.1-terra": ((1.00, 0.05, 5.00, 1.25), (2.00, 0.10, 7.50, 2.50)),
    "gpt-6-luna": ((0.10, 0.01, 0.50, 0.125), (0.20, 0.02, 0.75, 0.25)),
}
LONG_CONTEXT_TOKENS = 272_000
# max_output_tokens counts reasoning tokens too; the reasoning guide asks to reserve at least 25,000 for reasoning
# and output, so a caller's max_tokens (sized for Claude's visible answer) gets this much on top. Only tokens used
# are billed.
REASONING_RESERVE_TOKENS = 25_000
REQUEST_TIMEOUT_SECONDS = 300.0   # as a Gemini request's own default (gemini._post)
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")   # "none" is refused by GPT-6.2 Astra


class OpenAIUnavailable(ProviderUnavailable):
    """OpenAI rate-limited the call (429), was overloaded or failing on its side (5xx), timed out or unreachable."""

    def __init__(self, *args, providers=("OpenAI",)):
        super().__init__(*args, providers=providers)


class OpenAICreditExhausted(CreditExhausted):
    """The OpenAI account's quota or prepaid credit is used up (429 insufficient_quota): a cap, not an outage."""


def available() -> bool:
    return config.is_configured(config.OPENAI_API_KEY)


def _month() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def _db():
    from .db import PipelineDatabase
    return PipelineDatabase()


def month_spend(month: str | None = None) -> float:
    """This month's (or `month`'s, "YYYY-MM") estimated OpenAI spend in USD, from llm_usage."""
    with _db()._conn() as conn:
        row = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage WHERE task LIKE ? "
                           "AND substr(created_at, 1, 7) = ?", (f"{TASK_PREFIX}:%", month or _month())).fetchone()
    return float(row[0])


def ready() -> bool:
    """OpenAI may take a call: OPENAI_FALLBACK on, a key, a model, a monthly cap above zero and this month's spend
    under it. A spent cap is said on the dashboard (provider_status) until next month. Never raises."""
    cap = config.OPENAI_MONTHLY_BUDGET_USD
    if not (config.OPENAI_FALLBACK and cap > 0 and config.OPENAI_MODEL and available()):
        return False
    import importlib.util
    if importlib.util.find_spec("openai") is None:   # a host that has not installed requirements.lock yet
        log.warning("OPENAI_FALLBACK is on but the openai package is not installed; the OpenAI tier stays off.")
        return False
    try:
        spent = month_spend()
    except Exception as e:  # noqa: BLE001 - an unreadable ledger keeps the paid tier shut
        log.warning("OpenAI spend could not be read (%s); the OpenAI tier stays off.", type(e).__name__)
        return False
    if spent >= cap:
        from . import provider_status
        provider_status.note_capped("openai", f"the ${cap:.2f} monthly cap is spent (${spent:.2f})",
                                    until=provider_status.next_month())
        return False
    return True


def call_cost(model: str, usage) -> float:
    """The estimated USD cost of one response's `usage` on `model` (PRICES)."""
    tokens_in = int(getattr(usage, "input_tokens", 0) or 0)
    tokens_out = int(getattr(usage, "output_tokens", 0) or 0)
    details = getattr(usage, "input_tokens_details", None)
    cached = int(getattr(details, "cached_tokens", 0) or 0)
    written = int(getattr(details, "cache_write_tokens", 0) or 0)
    tiers = PRICES.get(model) or max(PRICES.values(), key=lambda t: t[0][2])
    price_in, price_cached, price_out, price_write = tiers[1] if tokens_in > LONG_CONTEXT_TOKENS else tiers[0]
    plain = max(0, tokens_in - cached - written)
    return (plain * price_in + cached * price_cached + written * price_write + tokens_out * price_out) / 1e6


def _client():
    """The SDK client: no SDK retries (the tier moves on after its first failure) and the key from config only."""
    import openai
    return openai.OpenAI(api_key=config.OPENAI_API_KEY, max_retries=0, timeout=REQUEST_TIMEOUT_SECONDS)


def _strip_defaults(node):
    """`node` (a JSON schema) without "default" keywords; a property that happens to be named "default" stays."""
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            if key == "default":
                continue
            if key in ("properties", "$defs", "definitions") and isinstance(value, dict):
                out[key] = {name: _strip_defaults(sub) for name, sub in value.items()}
            else:
                out[key] = _strip_defaults(value)
        return out
    if isinstance(node, list):
        return [_strip_defaults(x) for x in node]
    return node


def text_format(schema: type[BaseModel]) -> dict:
    """The Responses API text format holding the answer to `schema` (strict JSON schema)."""
    from openai.lib._pydantic import to_strict_json_schema
    return {"format": {"type": "json_schema", "name": schema.__name__[:64], "strict": True,
                       "schema": _strip_defaults(to_strict_json_schema(schema))}}


def _content(prompt) -> list:
    """`prompt` (a string, or content blocks as for llm.structured_call) as Responses input content."""
    if isinstance(prompt, str):
        return [{"type": "input_text", "text": prompt}]
    out = []
    for block in prompt:
        if isinstance(block, str):
            out.append({"type": "input_text", "text": block})
        elif isinstance(block, dict) and block.get("type") == "text":
            out.append({"type": "input_text", "text": block.get("text", "")})
        elif (isinstance(block, dict) and block.get("type") == "image"
              and (block.get("source") or {}).get("type") == "base64"):
            src = block["source"]
            out.append({"type": "input_image", "detail": "auto",
                        "image_url": f"data:{src.get('media_type', 'image/jpeg')};base64,{src.get('data', '')}"})
        else:
            kind = block.get("type") if isinstance(block, dict) else type(block).__name__
            raise LLMError(f"OpenAI cannot be sent a {kind!r} content block.")
    return out


def _status(e: Exception) -> str:
    """A failed request's status as llm_calls.jsonl records it (free_llm._status's words)."""
    import openai
    if isinstance(e, openai.APITimeoutError):
        return "timeout"
    if isinstance(e, openai.APIConnectionError):
        return "dropped"
    code = getattr(e, "status_code", None)
    if isinstance(e, OpenAICreditExhausted):
        return "429-quota"
    return str(code) if code else type(e).__name__


def _translate(e: Exception, model: str) -> Exception:
    """The SDK's error as this pipeline's: an outage (OpenAIUnavailable), spent credit (OpenAICreditExhausted) or a
    plain LLMError (a rejected key, an unknown model, a refused request: settings or content, never an outage)."""
    import openai
    if isinstance(e, openai.APITimeoutError):
        return OpenAIUnavailable(f"OpenAI ({model}) did not answer in time.")
    if isinstance(e, openai.APIConnectionError):
        return OpenAIUnavailable(f"OpenAI ({model}) could not be reached: {type(e).__name__}.")
    if isinstance(e, openai.RateLimitError):
        if getattr(e, "code", None) == "insufficient_quota":
            from . import provider_status
            provider_status.note_capped("openai", "the account's quota or credit is used up; add credit or raise "
                                        "the limit in the OpenAI dashboard")
            return OpenAICreditExhausted("The OpenAI account's quota or credit is used up "
                                         "(HTTP 429 insufficient_quota).")
        return OpenAIUnavailable(f"OpenAI ({model}) refused the call for now (HTTP 429): {e}")
    if isinstance(e, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return LLMError(f"OPENAI_API_KEY was rejected (HTTP {getattr(e, 'status_code', '?')}).")
    if isinstance(e, openai.InternalServerError) or (isinstance(e, openai.APIStatusError) and e.status_code >= 500):
        return OpenAIUnavailable(f"OpenAI ({model}) is overloaded or failing (HTTP {e.status_code}): {e}")
    if isinstance(e, openai.NotFoundError):
        return LLMError(f"OpenAI has no model {model!r} for this key (OPENAI_MODEL): {e}")
    if isinstance(e, openai.APIStatusError):
        return LLMError(f"OpenAI rejected the request (HTTP {e.status_code}): {e}")
    return LLMError(f"OpenAI call failed: {type(e).__name__}: {e}")


def _answer(response, schema: type[T]) -> T:
    """The response's answer validated against `schema`, or an LLMError saying why there is none."""
    if getattr(response, "error", None):
        raise LLMError(f"OpenAI returned an error: {response.error}")
    if getattr(response, "status", None) == "incomplete":
        reason = getattr(getattr(response, "incomplete_details", None), "reason", None)
        raise LLMError(f"OpenAI's answer was cut off ({reason}).")
    for item in getattr(response, "output", None) or []:
        for part in getattr(item, "content", None) or []:
            if getattr(part, "type", None) == "refusal":
                raise LLMError(f"OpenAI declined the request: {getattr(part, 'refusal', '')}")
    text = (getattr(response, "output_text", "") or "").strip()
    if not text:
        raise LLMError("OpenAI returned no answer.")
    try:
        return schema.model_validate_json(text)
    except ValidationError as e:
        raise LLMError(f"OpenAI's structured answer did not validate: {str(e)[:200]}") from e


def _record_spend(model: str, usage, task_class: str) -> None:
    if usage is None:
        return
    try:
        _db().record_llm_usage(f"{model} (OpenAI fallback)", int(getattr(usage, "input_tokens", 0) or 0),
                               int(getattr(usage, "output_tokens", 0) or 0), 0, round(call_cost(model, usage), 6),
                               task=f"{TASK_PREFIX}:{task_class}")
    except Exception as e:  # noqa: BLE001 - accounting never breaks a run
        log.warning("Could not record OpenAI usage: %s", type(e).__name__)


def structured(system: str, prompt, schema: type[T], *, role: str = "writer", task_class: str = "heavy",
               effort: str | None = "high", max_tokens: int = 16000, request_timeout: float | None = None) -> T:
    """One request on OPENAI_MODEL whose answer must validate against `schema`. Raises OpenAIUnavailable (an
    outage: 429, 5xx, timeout, unreachable), OpenAICreditExhausted, or LLMError. The caller checks ready() first."""
    from .ops import record_llm_call
    model = config.OPENAI_MODEL
    kwargs = {"model": model, "instructions": system, "input": [{"role": "user", "content": _content(prompt)}],
              "text": text_format(schema), "max_output_tokens": int(max_tokens) + REASONING_RESERVE_TOKENS,
              "timeout": request_timeout or REQUEST_TIMEOUT_SECONDS}
    if effort in EFFORTS:
        kwargs["reasoning"] = {"effort": effort}
    started = time.perf_counter()
    response, status = None, "ok"
    try:
        try:
            response = _client().responses.create(**kwargs)
        except Exception as e:  # noqa: BLE001 - the SDK's errors become the pipeline's (_translate)
            status = _status(e)
            translated = _translate(e, model)
            if isinstance(translated, ProviderUnavailable | CreditExhausted):
                raise translated from e
            raise translated from None   # a rejected key's message is not chained into the traceback
        usage = getattr(response, "usage", None)
        _record_spend(model, usage, task_class)
        result = _answer(response, schema)
    except Exception as e:
        status = status if status != "ok" else type(e).__name__
        usage = getattr(response, "usage", None)
        record_llm_call(current_task(), model, time.perf_counter() - started, outcome=type(e).__name__, role=role,
                        tokens_in=int(getattr(usage, "input_tokens", 0) or 0),
                        tokens_out=int(getattr(usage, "output_tokens", 0) or 0),
                        attempts=[{"key": "openai", "status": status,
                                   "seconds": round(time.perf_counter() - started, 2)}])
        raise
    usage = getattr(response, "usage", None)
    record_llm_call(current_task(), model, time.perf_counter() - started, role=role,
                    tokens_in=int(getattr(usage, "input_tokens", 0) or 0),
                    tokens_out=int(getattr(usage, "output_tokens", 0) or 0),
                    attempts=[{"key": "openai", "status": "ok", "seconds": round(time.perf_counter() - started, 2)}])
    from . import provider_status
    provider_status.clear("openai")
    note_served(model)
    return result
