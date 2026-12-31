"""
src/openai_llm.py
=================
OpenAI's requests (rc-openai, operator 2026-12-08; second in line since rc104, operator 2026-12-29). With Claude first
on, a text call Claude could not take comes here before Gemini; otherwise free Gemini, billed Gemini and Claude are
tried first and a call they all failed on a timeout, an outage or a reached cap comes here (src/free_llm.call). So one
provider's outage never stops a run. Off unless OPENAI_FALLBACK is true, OPENAI_API_KEY is set and
OPENAI_MONTHLY_BUDGET_USD is above zero and not yet spent this month (ready()). Which task may come, which model
answers it, the cap, the day's brake and the rest after a failure are src/openai_tier.py's; every request here is sent
inside a hold of the most it may cost.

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
Responses web-search tool's url_citation annotations (an index into the answer) do not carry. `searched` asks with
that tool all the same, for a measurement only (src/openai_eval.py): whether its answers hold is what gets measured.
"""

import logging
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from . import config
from .llm import CreditExhausted, LLMError, LLMRefusal, ProviderUnavailable, current_task, note_served

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

TASK_PREFIX = "openai-fallback"   # llm_usage task "openai-fallback:light" / ":heavy"
# Standard-tier prices, USD per million tokens: (input, cached input, output, 30-minute cache write, 12-hour cache
# write), short context (at most LONG_CONTEXT_TOKENS input tokens) and long context. From
# developers.openai.com/api/docs/pricing, the "Standard pricing data" table, read 2026-12-08. Reasoning tokens are
# billed as output tokens (developers.openai.com/api/docs/guides/reasoning). A model not listed has no price: it is
# never asked (UnknownModel), since a guessed price would let the cap count wrongly without anybody noticing. A row is
# added only with the page it was read on and the day, as each one here has.
PRICES = {
    # each row: developers.openai.com/api/docs/pricing, "Standard pricing data", read 2026-12-08
    "gpt-6.2-astra": ((8.00, 0.40, 40.00, 10.00, 20.00), (16.00, 0.80, 60.00, 20.00, 40.00)),   # read 2026-12-08
    "gpt-6.2-sol": ((2.00, 0.10, 10.00, 2.50, 5.00), (4.00, 0.20, 15.00, 5.00, 10.00)),         # read 2026-12-08
    "gpt-6.1-terra": ((1.00, 0.05, 5.00, 1.25, 2.50), (2.00, 0.10, 7.50, 2.50, 5.00)),          # read 2026-12-08
    "gpt-6-luna": ((0.10, 0.01, 0.50, 0.125, 0.25), (0.20, 0.02, 0.75, 0.25, 0.50)),            # read 2026-12-08
}
# The names the model list gives them (developers.openai.com/api/docs/models, 2026-12-08), for the approval card
DISPLAY_NAMES = {"gpt-6.2-astra": "GPT-6.2 Astra", "gpt-6.2-sol": "GPT-6.2 Sol", "gpt-6.1-terra": "GPT-6.1 Terra",
                 "gpt-6-luna": "GPT-6 Luna"}
# UNVERIFIED, all three: no official page was read for them. What one web search call is booked at beside the tokens
# of what it brought, and what a request with the search tool is held at before it is sent (that many searches, that
# many input tokens each). Only a measurement of the development bot uses them (`searched`, src/openai_eval.py's
# facts), and its question says so. They must be read from the pricing page and renamed before any task of the
# pipeline searches through OpenAI.
UNVERIFIED_WEB_SEARCH_PRICE = 0.01
UNVERIFIED_SEARCHES_HELD, UNVERIFIED_SEARCH_TOKENS_HELD = 5, 15_000
# The billing, spend and quota codes of a 429 (developers.openai.com/api/docs/guides/error-codes, read 2026-12-08:
# "For billing-related errors, inspect error.code ... The broader error.type can still be insufficient_quota", and
# "Retrying billing, spend, or quota errors won't restore API access"). Not an outage: a cap the operator lifts.
CREDIT_CODES = frozenset({"insufficient_quota", "credit_balance_exhausted"})
LIMIT_CODES = frozenset({"organization_spend_limit_exceeded", "project_spend_limit_exceeded",
                         "api_key_spend_limit_exceeded", "organization_usage_limit_exceeded"})
# A timed-out request is recorded against the cap as its input at the input rate (lander ruling, rc-openai round 2):
# no official page says whether one is billed. The input is estimated at CHARS_PER_TOKEN characters a token (fewer
# than the usual ~4, so the estimate is high) and IMAGE_TOKENS for each image.
CHARS_PER_TOKEN = 3
IMAGE_TOKENS = 1_500
LONG_CONTEXT_TOKENS = 272_000
# max_output_tokens counts reasoning tokens too; the reasoning guide asks to reserve at least 25,000 for reasoning
# and output, so a caller's max_tokens (sized for Claude's visible answer) gets this much on top. Only tokens used
# are billed.
REASONING_RESERVE_TOKENS = 25_000
REQUEST_TIMEOUT_SECONDS = 300.0   # as a Gemini request's own default (gemini._post)
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")   # "none" is refused by GPT-6.2 Astra
STOPPED_BY_THE_JOB = "stopped by the job"   # a request's status when the job's own limit refused it (before_request)


class OpenAIUnavailable(ProviderUnavailable):
    """OpenAI rate-limited the call (429), was overloaded or failing on its side (5xx), timed out or unreachable."""

    def __init__(self, *args, providers=("OpenAI",)):
        super().__init__(*args, providers=providers)


class UnknownModel(LLMError):
    """A model the price table does not know: it is not asked, since what it costs could not be counted."""

    def __init__(self, *args, model: str = ""):
        super().__init__(*args)
        self.model = model


class NoSuchModel(LLMError):
    """OpenAI has no model of this name for the key (HTTP 404): a setting to put right. That one model is not asked
    for a while (openai_tier.note_failure); the others go on."""

    def __init__(self, *args, model: str = ""):
        super().__init__(*args)
        self.model = model


def settings_naming(model: str) -> str:
    """The settings whose value is `model`, as a message names them: "OPENAI_LIGHT_MODEL", "OPENAI_MODEL and
    OPENAI_MID_MODEL"; all three when none of them holds it (a model a caller named itself)."""
    names = [name for name in ("OPENAI_MODEL", "OPENAI_MID_MODEL", "OPENAI_LIGHT_MODEL")
             if model and getattr(config, name, "") == model]
    return " and ".join(names) or "OPENAI_MODEL, OPENAI_MID_MODEL, OPENAI_LIGHT_MODEL"


class OpenAICreditExhausted(CreditExhausted):
    """The OpenAI account's credit is used up, or a spend or usage limit set in its dashboard is reached (a billing 429,
    CREDIT_CODES and LIMIT_CODES): a cap, not an outage."""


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


_said_why: set[str] = set()   # a reason the tier stays shut is a warning once in a process, then a debug line


def ready(kind: str = "heavy") -> bool:
    """OpenAI may take a call of this kind: OPENAI_FALLBACK on (or a measurement under way), a key, a model, a monthly
    cap above zero, and nothing that keeps it shut now (openai_tier.not_now: the bot's switch, a model without a price,
    the cap, the day's brake, a rest after a failure). A spent cap is said on the dashboard (provider_status) until
    next month. Never raises."""
    from . import openai_tier
    cap = config.OPENAI_MONTHLY_BUDGET_USD
    if not ((config.OPENAI_FALLBACK or openai_tier.measured_now()) and cap > 0 and config.OPENAI_MODEL
            and available()):
        return False
    import importlib.util
    if importlib.util.find_spec("openai") is None:   # a host that has not installed requirements.lock yet
        log.warning("OPENAI_FALLBACK is on but the openai package is not installed; the OpenAI tier stays off.")
        return False
    if why := openai_tier.not_now(kind):
        log.log(logging.DEBUG if why in _said_why else logging.WARNING, "OpenAI is not asked: %s.", why)
        _said_why.add(why)
        return False
    return True


def is_openai_model(model) -> bool:
    """`model` (a served-model name, llm.note_served) is an OpenAI model this tier uses."""
    return str(model) in DISPLAY_NAMES or (bool(model) and str(model) in (
        config.OPENAI_MODEL, config.OPENAI_MID_MODEL, config.OPENAI_LIGHT_MODEL))


def wrote(models) -> bool:
    """Whether any of `models` (a script's writers) is OpenAI's: then no OpenAI model checks it, whichever one the
    task's row names. A name that starts with "gpt" is OpenAI's whatever the settings name today, as
    claude_first.provider reads it: a script written before a model setting changed is still OpenAI's."""
    return any(is_openai_model(m) or str(m).strip().lower().startswith("gpt") for m in models or [])


def label(model) -> str:
    """How the approval card names an OpenAI model: "OpenAI (GPT-6.2 Astra)", or "OpenAI (<model id>)"."""
    return f"OpenAI ({DISPLAY_NAMES.get(str(model), str(model))})"


def _prices(model: str, tokens_in: int) -> tuple:
    tiers = PRICES.get(model)
    if tiers is None:
        raise UnknownModel(f"No price is known for the OpenAI model {model!r}, so it is not asked. Known: "
                           f"{', '.join(PRICES)}. Name one of them (OPENAI_MODEL, OPENAI_MID_MODEL, "
                           "OPENAI_LIGHT_MODEL) or add its price to src/openai_llm.PRICES.", model=model)
    return tiers[1] if tokens_in > LONG_CONTEXT_TOKENS else tiers[0]


def _field(record: Any, name: str) -> Any:
    """SDK responses may contain mapping-valued details, even under a typed usage object."""
    return record.get(name) if isinstance(record, Mapping) else getattr(record, name, None)


def _details(record: Any, *names: str) -> bool:
    return record is None or isinstance(record, Mapping) or any(hasattr(record, name) for name in names)


def _counts(usage: Any, *, allow_empty: bool = False) -> tuple[int, int] | None:
    """An incomplete reply cannot settle an outstanding reservation at zero."""
    sent, received = _field(usage, "input_tokens"), _field(usage, "output_tokens")
    if type(sent) is not int or type(received) is not int or sent < 0 or received < 0:
        return None
    total = _field(usage, "total_tokens")
    details = _field(usage, "output_tokens_details")
    if not _details(details, "reasoning_tokens"):
        return None
    reasoning = _field(details, "reasoning_tokens")
    if total is not None and (type(total) is not int or total != sent + received):
        return None
    if reasoning is not None and (type(reasoning) is not int or not 0 <= reasoning <= received):
        return None
    if not allow_empty and (not sent or not received):
        return None
    return sent, received


def _cache_count(data: Any, name: str) -> int:
    value = _field(data, name)
    if value is None:
        return 0
    if type(value) is not int or value < 0:
        raise ValueError("Invalid cache usage.")
    return value


def call_cost(model: str, usage) -> float:
    """The estimated USD cost of one response's `usage` on `model` (PRICES). Cache writes the reply splits by
    retention are priced at their own rate; any it does not split, at the dearer 12-hour rate."""
    counts = _counts(usage, allow_empty=True)
    if counts is None:
        raise ValueError("Missing or invalid OpenAI token counts.")
    tokens_in, tokens_out = counts
    details = _field(usage, "input_tokens_details")
    if not _details(details, "cached_tokens", "cache_write_tokens", "cache_write_tokens_details"):
        raise ValueError("Invalid input details.")
    cached = _cache_count(details, "cached_tokens")
    written = _cache_count(details, "cache_write_tokens")
    split = _field(details, "cache_write_tokens_details")
    if not _details(split, "ttl_30m_tokens", "ttl_12h_tokens"):
        raise ValueError("Invalid cache write details.")
    written_30m = _cache_count(split, "ttl_30m_tokens")
    if (cached + written > tokens_in
            or written_30m + _cache_count(split, "ttl_12h_tokens") > written):
        raise ValueError("Cache counts exceed the reported tokens.")
    written_12h = written - written_30m
    price_in, price_cached, price_out, price_30m, price_12h = _prices(model, tokens_in)
    plain = max(0, tokens_in - cached - written)
    return (plain * price_in + cached * price_cached + written_30m * price_30m + written_12h * price_12h
            + tokens_out * price_out) / 1e6


def estimated_input_tokens(system: str, prompt) -> int:
    """A high estimate of a request's input tokens, for a request that returned no usage (a timeout)."""
    blocks = [prompt] if isinstance(prompt, str) else list(prompt or [])
    chars, images = len(system or ""), 0
    for block in blocks:
        if isinstance(block, str):
            chars += len(block)
        elif isinstance(block, dict) and block.get("type") == "image":
            images += 1
        elif isinstance(block, dict):
            chars += len(str(block.get("text", "")))
    return -(-chars // CHARS_PER_TOKEN) + images * IMAGE_TOKENS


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


def _billing(e: Exception) -> str:
    """The billing refusal the SDK error `e` is: "credit" (a 429 for spent credit) or "limit" (a reached spend or
    usage limit), by its error.code or an error.type of insufficient_quota; "" for any other error."""
    import openai
    if not isinstance(e, openai.RateLimitError):
        return ""
    code, kind = str(getattr(e, "code", None) or ""), str(getattr(e, "type", None) or "")
    if code in LIMIT_CODES or code.endswith(("_spend_limit_exceeded", "_usage_limit_exceeded")):
        return "limit"
    if code in CREDIT_CODES or kind == "insufficient_quota":
        return "credit"
    return ""


def _status(e: Exception) -> str:
    """A failed request's status as llm_calls.jsonl records it (free_llm._status's words); a billing 429 is
    "429-billing", told from a rate limit's "429"."""
    import openai
    if isinstance(e, openai.APITimeoutError):
        return "timeout"
    if isinstance(e, openai.APIConnectionError):
        return "dropped"
    if _billing(e):
        return "429-billing"
    code = getattr(e, "status_code", None)
    return str(code) if code else type(e).__name__


def _translate(e: Exception, model: str) -> Exception:
    """The SDK's error as this pipeline's: an outage (OpenAIUnavailable), spent credit (OpenAICreditExhausted) or a
    plain LLMError (an unknown model, a refused request: settings or content, never an outage); a rejected key is an
    LLMRefusal, its sentence written for the operator."""
    import openai
    if isinstance(e, openai.APITimeoutError):
        return OpenAIUnavailable(f"OpenAI ({model}) did not answer in time.")
    if isinstance(e, openai.APIConnectionError):
        return OpenAIUnavailable(f"OpenAI ({model}) could not be reached: {type(e).__name__}.")
    if isinstance(e, openai.RateLimitError):
        billing = _billing(e)
        if billing:
            from . import provider_status
            code = getattr(e, "code", None) or getattr(e, "type", None)
            notice = ("the account's credit is used up; add credit in the OpenAI dashboard (Billing)"
                      if billing == "credit" else
                      "a spend or usage limit set in the OpenAI dashboard is reached; raise it (Limits) or wait")
            provider_status.note_capped("openai", notice)
            return OpenAICreditExhausted(f"OpenAI refused the call: {notice} (HTTP 429 {code}).")
        return OpenAIUnavailable(f"OpenAI ({model}) refused the call for now (HTTP 429): {e}")
    if isinstance(e, (openai.AuthenticationError, openai.PermissionDeniedError)):
        # a sentence for the operator, as its Anthropic twin (rc86 fix round 3, O4): a refusal, not temporary
        return LLMRefusal(f"OPENAI_API_KEY was rejected (HTTP {getattr(e, 'status_code', '?')}).")
    if isinstance(e, openai.InternalServerError) or (isinstance(e, openai.APIStatusError) and e.status_code >= 500):
        return OpenAIUnavailable(f"OpenAI ({model}) is overloaded or failing (HTTP {e.status_code}): {e}")
    if isinstance(e, openai.NotFoundError):
        return NoSuchModel(f"OpenAI has no model {model!r} for this key ({settings_naming(model)}): {e}", model=model)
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


def _record_spend(model: str, usage, task_class: str, searches: int | None, held: str) -> None:
    """Record the response and remove its reservation in one transaction, or keep the whole reservation."""
    counts = _counts(usage)
    if counts is None or searches is None:
        log.warning("The OpenAI answer lacks valid usage. Its full reservation stays in the ledger.")
        return
    try:
        cost = call_cost(model, usage) + searches * UNVERIFIED_WEB_SEARCH_PRICE
        _db().record_llm_usages([(f"{model} (OpenAI fallback)", *counts, searches, round(cost, 6))],
                                task=f"{TASK_PREFIX}:{task_class}", ends=held)
    except Exception as e:  # noqa: BLE001 - accounting never breaks a run
        log.warning("Could not record OpenAI usage (%s): its hold stays until it runs out, and is then booked at the "
                    "most the request may have cost.", type(e).__name__)


def _record_estimate(model: str, tokens_in: int, task_class: str, held: str) -> None:
    """A timed-out request's input at the input rate. Its hold stays if the estimate cannot be written."""
    try:
        cost = tokens_in * _prices(model, tokens_in)[0] / 1e6
        row = (f"{model} (OpenAI fallback, timed out: estimate)", tokens_in, 0, 0, round(cost, 6))
        _db().record_llm_usages([row], task=f"{TASK_PREFIX}:{task_class}", ends=held)
    except Exception as e:  # noqa: BLE001 - accounting never breaks a run
        log.warning("Could not record OpenAI usage (%s): its hold stays until it runs out, and is then booked at the "
                    "most the request may have cost.", type(e).__name__)


def _searches(response: Any, *, requested: bool) -> int | None:
    output = _field(response, "output")
    if requested and (not isinstance(output, list) or not output
                      or any(not isinstance(_field(item, "type"), str) or not _field(item, "type") for item in output)):
        return None
    return sum(_field(item, "type") == "web_search_call" for item in output or [])


def _request(kwargs: dict, read, *, system: str, prompt, role: str, task_class: str, kind: str | None = None,
             searches: int = 0):
    """One request and what stands around it: the most it may cost is held against the cap and the day's brake before
    it is sent (openai_tier.hold; a job with a limit of its own is asked first, llm.before_request), its real cost takes
    the hold's place, and a failure is noted so that the next calls do not wait for OpenAI (openai_tier.note_failure).
    When the cost of a request that may have been billed cannot be written, its hold is left: it counts until it runs
    out and is then booked at the most the request may have cost (openai_tier._held), as Claude's ledger does
    (claude_first.settle).
    Returns `read(response)`. Raises OpenAIUnavailable (an outage: 429, 5xx, timeout, unreachable),
    OpenAICreditExhausted, openai_tier.OpenAIBudgetExceeded, openai_tier.NotAsked (nothing was sent for a reason on
    this side: a ledger that cannot be written, a hold that cannot be read) or another LLMError."""
    import sqlite3

    from . import openai_tier
    from .llm import before_request
    from .ops import record_llm_call
    model, room = kwargs["model"], int(kwargs["max_output_tokens"])
    kind = kind or (openai_tier.LIGHT if task_class == "light" else openai_tier.HEAVY)
    started, sent_at = time.perf_counter(), time.time()
    response, status, held, chargeable = None, "ok", "", False

    def recorded(outcome: str = "ok") -> None:
        usage = getattr(response, "usage", None)
        sent, received = _counts(usage) or (0, 0)
        record_llm_call(current_task(), model, time.perf_counter() - started, role=role,
                        outcome=outcome,
                        tokens_in=sent, tokens_out=received,
                        attempts=[{"key": "openai", "status": status,
                                   "seconds": round(time.perf_counter() - started, 2)}])
    try:
        try:
            if openai_tier.limited() and openai_tier.resting_model(model):   # a rest: only once switched on
                raise openai_tier.NotAsked(f"OpenAI ({model}) is not asked: it said it has no model of that name "
                                           f"({settings_naming(model)}).")
            tokens_in = estimated_input_tokens(system, prompt) + searches * UNVERIFIED_SEARCH_TOKENS_HELD
            cost = openai_tier.most(model, tokens_in, room, searches)   # UnknownModel: nothing is sent
            if (before := before_request.get()) is not None:
                status = STOPPED_BY_THE_JOB   # whatever it raises is the job's own stop, never OpenAI's failure
                before(cost)
                status = "ok"
            held = openai_tier.hold(cost)
        except sqlite3.Error as e:   # OpenAI's own side, as a hold that cannot be read: the tiers before it stand
            status = "not sent"
            raise openai_tier.NotAsked(
                f"OpenAI is not asked: its ledger cannot be written ({type(e).__name__}).") from e
        except LLMError:
            status = status if status == STOPPED_BY_THE_JOB else "not sent"
            raise
        try:
            response = _client().responses.create(**kwargs)
        except Exception as e:  # noqa: BLE001 - the SDK's errors become the pipeline's (_translate)
            status = _status(e)
            if status == "timeout":   # possibly billed: its input counted against the cap (lander ruling)
                chargeable = True
                _record_estimate(model, estimated_input_tokens(system, prompt), task_class, held)
            translated = _translate(e, model)
            if isinstance(translated, ProviderUnavailable | CreditExhausted):
                raise translated from e
            raise translated from None   # a rejected key's message is not chained into the traceback
        chargeable = True
        _record_spend(model, _field(response, "usage"), task_class,
                      _searches(response, requested=bool(searches)), held)
        result = read(response)
    except LLMError as e:
        status = status if status != "ok" else type(e).__name__
        recorded(type(e).__name__)
        # an answer that came and could not be read is this request's own matter, never a sign that OpenAI is out
        if (response is None and status != STOPPED_BY_THE_JOB
                and not isinstance(e, openai_tier.DoesNotFit | openai_tier.NotAsked)):
            openai_tier.note_failure(e, kind)
        raise
    finally:
        if held and not chargeable:   # Only a rejected request may drop its hold separately.
            openai_tier.release(held)
    recorded()
    openai_tier.note_success(sent_at, kind)
    from . import provider_status
    provider_status.clear("openai")
    note_served(model)
    return result


def structured(system: str, prompt, schema: type[T], *, role: str = "writer", task_class: str = "heavy",
               effort: str | None = "high", max_tokens: int = 16000, request_timeout: float | None = None,
               model: str | None = None, kind: str | None = None) -> T:
    """One request whose answer must validate against `schema`, on `model` or the one that answers the task now
    (openai_tier.model_now: its row's once OpenAI is switched on, else OPENAI_MODEL). `kind`: whose rest a failure
    starts (openai_tier.LIGHT, HEAVY, WAITED_FOR); as the task class when not said. A picture in `prompt` is refused
    outside a measurement, whoever calls: no picture task was measured on OpenAI yet (openai_tier.PICTURES_MEASURED).
    Raises as _request. The caller checks ready() first."""
    from . import openai_tier
    from .claude_first import has_pictures
    if (has_pictures(prompt) and not openai_tier.measured_now()
            and current_task() not in openai_tier.PICTURES_MEASURED):
        raise openai_tier.NotAsked("OpenAI is not sent a picture outside a measurement: pictures stay with Gemini "
                                   "until both were measured.")
    model = model or openai_tier.model_now(current_task(), task_class)
    kwargs = {"model": model, "instructions": system, "input": [{"role": "user", "content": _content(prompt)}],
              "text": text_format(schema), "max_output_tokens": int(max_tokens) + REASONING_RESERVE_TOKENS,
              "timeout": request_timeout or REQUEST_TIMEOUT_SECONDS,
              "store": False}   # not kept on OpenAI's side (the default keeps a response at least 30 days)
    if effort in EFFORTS:
        kwargs["reasoning"] = {"effort": effort}
    return _request(kwargs, lambda response: _answer(response, schema), system=system, prompt=prompt, role=role,
                    task_class=task_class, kind=kind)


def _cited(response) -> tuple[str, list[str]]:
    """(the answer's words, the pages it cites) of a response made with the web search tool."""
    if getattr(response, "error", None):
        raise LLMError(f"OpenAI returned an error: {response.error}")
    urls: list[str] = []
    for item in getattr(response, "output", None) or []:
        for part in getattr(item, "content", None) or []:
            for note in getattr(part, "annotations", None) or []:
                if getattr(note, "type", None) == "url_citation" and getattr(note, "url", None):
                    urls.append(str(note.url))
    text = (getattr(response, "output_text", "") or "").strip()
    if not text:
        raise LLMError("OpenAI returned no answer.")
    return text, list(dict.fromkeys(urls))


def searched(system: str, prompt: str, *, model: str | None = None, effort: str | None = "medium",
             max_tokens: int = 2000, request_timeout: float | None = None) -> tuple[str, list[str]]:
    """One request that may search the web (the Responses web search tool): (the answer, the pages it cites). For a
    measurement only (openai_tier.measuring): no task of the pipeline searches through OpenAI. Each search is booked at
    UNVERIFIED_WEB_SEARCH_PRICE beside the tokens: a price no official page was read for."""
    from . import openai_tier
    if not openai_tier.measured_now():
        raise LLMError("OpenAI's web search is asked in a measurement only.")
    model = model or config.OPENAI_MODEL
    kwargs = {"model": model, "instructions": system, "input": [{"role": "user", "content": _content(prompt)}],
              "tools": [{"type": "web_search"}], "include": ["web_search_call.action.sources"],
              "max_tool_calls": UNVERIFIED_SEARCHES_HELD,   # no more searches than the hold counted
              "max_output_tokens": int(max_tokens) + REASONING_RESERVE_TOKENS,
              "timeout": request_timeout or REQUEST_TIMEOUT_SECONDS, "store": False}
    if effort in EFFORTS:
        kwargs["reasoning"] = {"effort": effort}
    return _request(kwargs, _cited, system=system, prompt=prompt, role="checker", task_class="light",
                    searches=UNVERIFIED_SEARCHES_HELD)
