"""
src/gemini.py
=============
Minimal client for Google's Gemini Interactions API (v1beta/interactions), used as the
free, independent fallback for the second fact check.

  research()    Google Search grounding; returns (text, cited sources)
  structured()  JSON output constrained to a Pydantic schema

Docs: ai.google.dev/gemini-api/docs/google-search, .../structured-output, ai.google.dev/api/interactions-api
"""

import json
import logging
import threading
import time
from typing import Any, Dict, List, NamedTuple, Tuple, Type, TypeVar, Union

import requests
from pydantic import BaseModel

from .config import GEMINI_API_KEY, GEMINI_MODEL, is_configured
from .models import Source
from .operator_jobs import Refusal

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)
URL = "https://generativelanguage.googleapis.com/v1beta/interactions"


class GeminiError(RuntimeError):
    """`retry_after`: the seconds the server asked the caller to wait before asking again (its Retry-After header, or
    the RetryInfo delay in the error body), or None when it named none (free_llm honours a short one once, L-1)."""

    def __init__(self, *args, retry_after: float | None = None):
        super().__init__(*args)
        self.retry_after = retry_after


def retry_after(resp) -> float | None:
    """The wait a refused or overloaded reply asks for, in seconds: its Retry-After header (seconds), else a
    google.rpc.RetryInfo "retryDelay" ("17s") in the error body; None when it names none or cannot be read."""
    try:
        header = (getattr(resp, "headers", None) or {}).get("Retry-After")
        if header is not None and str(header).strip():
            return max(0.0, float(str(header).strip()))
    except (TypeError, ValueError, AttributeError):
        pass
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 - a reply with no JSON names no delay
        return None
    if isinstance(body, list):
        body = next((d for d in body if isinstance(d, dict)), {})
    details = ((body or {}).get("error") or {}).get("details") if isinstance(body, dict) else None
    for d in details or []:
        delay = d.get("retryDelay") if isinstance(d, dict) else None
        if isinstance(delay, str) and delay.endswith("s"):
            try:
                return max(0.0, float(delay[:-1]))
            except ValueError:
                return None
    return None


class GeminiRefusal(GeminiError, Refusal):
    """rc86 fix round 2, F1: a GeminiError whose message is a sentence written for the operator (no key, the quota,
    spent credit, overloaded for now), so a job or command it stops shows it (operator_jobs.refusal_of). Marked where
    it is raised: one that carries the server's or the library's text stays a plain GeminiError. Still a GeminiError,
    so every `except GeminiError` catches it as before."""


class ConnectionDropped(GeminiError):
    """The connection failed or closed before a response (not a timeout): sending again is safe."""


def available() -> bool:
    return is_configured(GEMINI_API_KEY)


class RequestTimedOut(GeminiError):
    """No answer within the request's time limit (the model may be slow or overloaded)."""


class CreditExhausted(GeminiRefusal):
    """HTTP 402: the key's prepaid credit is spent (2026-10-24, the billed key); nothing works until a top-up."""


class QuotaExhausted(GeminiRefusal):
    """The key's quota (free-tier daily limit) is used up: it resets, so asking again later can work (temporary)."""

    temporary = True


class GeminiOverloaded(GeminiRefusal):
    """HTTP 503: Gemini is overloaded for now; asking again later can work (temporary, rc86 fix round 3)."""

    temporary = True


class EmptyReply(GeminiError):
    """HTTP 200 with no answer in it (run audit 2026-10-29: the billed key's "did not match the schema: 'parts'"):
    the message says why, from the reply's finishReason or blockReason. Another sample may answer."""


def _no_output_reason(body: Dict[str, Any]) -> str:
    """Why a generateContent reply carries no text: its finish or block reason and what its tokens went on."""
    cand = ((body.get("candidates") or [{}])[0]) if isinstance(body, dict) else {}
    meta = (body.get("usageMetadata") or {}) if isinstance(body, dict) else {}
    said = [f"finishReason {cand.get('finishReason')}" if cand.get("finishReason") else "",
            f"blockReason {(body.get('promptFeedback') or {}).get('blockReason')}"
            if (body.get("promptFeedback") or {}).get("blockReason") else "",
            f"{meta.get('thoughtsTokenCount')} thinking tokens" if meta.get("thoughtsTokenCount") else "",
            "no candidates" if not body.get("candidates") else ""]
    return ", ".join(s for s in said if s) or "no reason given"


# ------------------------------------------------------------------ what a request used, as Google bills it
# (ai.google.dev/gemini-api/docs: /thinking, /billing "Am I charged for failed, blocked, or canceled requests?",
# /google-search "Counting billed search queries" and the Interactions reference's Usage, all read 2026-12-28)
_CHARS_A_TOKEN, _IMAGE_TOKENS = 4, 1_120
_FIRST_WORD_SECONDS, _TOKENS_A_SECOND = 5.0, 175   # measured on the answers whose thinking was booked, December 2026
MOST_OUTPUT_TOKENS = 65_536   # the output limit of the Flash models, their thinking included


class Used(NamedTuple):
    """What the requests of one call used. `tokens_out` includes the thinking, which is billed as output; `cached` is
    the part of `tokens_in` read from Google's cache. The last two are an estimate of the requests that were cut off
    without an answer (Google's pages do not say whether those are billed)."""

    tokens_in: int = 0
    tokens_out: int = 0
    cached: int = 0
    searches: int = 0
    unanswered_in: int = 0
    unanswered_out: int = 0


_usage = threading.local()


def used() -> Used:
    """What this thread's last call (structured or research) used, all its requests together."""
    return getattr(_usage, "value", Used())


def _set_usage(input_tokens: int, output_tokens: int) -> None:
    _usage.value = Used(int(input_tokens or 0), int(output_tokens or 0))


def _add_usage(more: Used) -> None:
    _usage.value = Used(*(a + b for a, b in zip(used(), more, strict=True)))


def last_usage() -> tuple:
    """(input tokens, output tokens with the thinking) of this thread's last call, for cost accounting."""
    return used()[:2]


def _n(value: Any) -> int:
    return int(value or 0)


def _with_thinking(prompt: int, answer: int, thinking: int, other: int, total: int) -> int:
    """The billed output: the answer and the thinking, which both interfaces report apart. Should a reply's total show
    that the answer's count already holds the thinking, it is not counted twice."""
    return answer if total and total == prompt + answer + other and thinking else answer + thinking


def _reported(usage: object = None, prompt: str = "total_input_tokens", output: str = "total_output_tokens",
              *extra: str) -> None:
    """Tell an active cost check before missing fields default to zero or malformed values raise."""
    from .ops import incomplete_usage, record_llm_charge
    fields = usage if isinstance(usage, dict) else {}
    if incomplete_usage(fields.get(prompt), fields.get(output), *(fields.get(k) for k in extra)):
        record_llm_charge(None)


def _interaction_used(data: dict[str, Any]) -> Used:
    """An Interactions reply's usage. What a search put into the prompt (total_tool_use_tokens) is not billed
    ("Search Grounding (retrieved tokens excluded)", /pricing); each search query is."""
    said = data.get("usage") or {}
    _reported(said, "total_input_tokens", "total_output_tokens", "total_thought_tokens",
              "total_cached_tokens", "total_tool_use_tokens", "total_tokens")
    prompt = _n(said.get("total_input_tokens"))
    counted = sum(_n(c.get("count")) for c in said.get("grounding_tool_count") or []
                  if isinstance(c, dict) and c.get("type") == "google_search")
    named = {q.strip() for step in data.get("steps") or [] if isinstance(step, dict)
             and step.get("type") == "google_search_call"
             for q in (step.get("arguments") or {}).get("queries") or [] if isinstance(q, str) and q.strip()}
    return Used(prompt, _with_thinking(prompt, _n(said.get("total_output_tokens")),
                                       _n(said.get("total_thought_tokens")), _n(said.get("total_tool_use_tokens")),
                                       _n(said.get("total_tokens"))),
                _n(said.get("total_cached_tokens")), max(counted, len(named)))


# The finish reasons whose answer is billed; SAFETY pays for the prompt only, every other one for nothing
_BILLED_ENDS = ("STOP", "MAX_TOKENS", "CONTINUATION", "FINISH_REASON_UNSPECIFIED", "")


def _content_used(body: dict[str, Any]) -> Used:
    """A generateContent reply's usage, as far as it is billed: a blocked prompt costs nothing, although the reply
    still counts its tokens."""
    said, candidates = body.get("usageMetadata") or {}, body.get("candidates") or []
    if not candidates and (body.get("promptFeedback") or {}).get("blockReason"):
        return Used()
    first = (candidates[0] if candidates else {}) or {}
    end = str(first.get("finishReason") or "")
    if end not in (*_BILLED_ENDS, "SAFETY"):
        return Used()
    if end == "SAFETY":  # only the prompt is billed
        _reported(said, "promptTokenCount", "promptTokenCount")
    else:
        _reported(said, "promptTokenCount", "candidatesTokenCount", "thoughtsTokenCount",
                  "cachedContentTokenCount", "toolUsePromptTokenCount", "totalTokenCount")
    prompt = _n(said.get("promptTokenCount"))
    out = 0 if end == "SAFETY" else _with_thinking(
        prompt, _n(said.get("candidatesTokenCount")), _n(said.get("thoughtsTokenCount")),
        _n(said.get("toolUsePromptTokenCount")), _n(said.get("totalTokenCount")))
    queries = {q.strip() for q in (first.get("groundingMetadata") or {}).get("webSearchQueries") or [] if q.strip()}
    return Used(prompt, out, _n(said.get("cachedContentTokenCount")), len(queries))


def _record_reply_usage(data: dict[str, Any], *, vision: bool = False) -> None:
    """A reply has arrived. Parsing a secondary field must not make its primary charge disappear."""
    try:
        _add_usage(_content_used(data) if vision else _interaction_used(data))
    except Exception:  # preserve the parsing error, mark the whole charge uncertain first
        from .ops import record_llm_charge
        record_llm_charge(None)
        raise


def _rough_tokens(part: Any) -> int:
    """About how many tokens a request's body is: four characters each, and a fixed number for a picture."""
    if isinstance(part, dict):
        return _IMAGE_TOKENS if "mime_type" in part and "data" in part else sum(map(_rough_tokens, part.values()))
    if isinstance(part, list):
        return sum(map(_rough_tokens, part))
    return len(part) // _CHARS_A_TOKEN if isinstance(part, str) else 0


def _note_unanswered(body: dict[str, Any], error: Exception, seconds: float, limit: float) -> None:
    """A request that was sent and cut off without an answer may be billed: its prompt, and what the model can have
    written in the time it had. One that never reached Google, or broke off at once, was not."""
    if isinstance(error, requests.ConnectTimeout):
        return
    had = max(seconds, limit) if isinstance(error, requests.Timeout) else seconds
    if had < _FIRST_WORD_SECONDS:
        return
    wrote = min(MOST_OUTPUT_TOKENS, int((had - _FIRST_WORD_SECONDS) * _TOKENS_A_SECOND))
    _add_usage(Used(unanswered_in=_rough_tokens(body), unanswered_out=wrote))


def _post(body: Dict[str, Any], timeout: float = 300, key: str = None) -> Dict[str, Any]:
    key = key if key is not None else GEMINI_API_KEY
    if not is_configured(key):
        raise GeminiRefusal("No Gemini API key is configured for this call.")
    started = time.perf_counter()
    try:
        resp = requests.post(URL, headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                             json=body, timeout=timeout)
    except requests.Timeout as e:  # the caller's own limit, not a dropped line
        _note_unanswered(body, e, time.perf_counter() - started, timeout)
        raise RequestTimedOut(f"Gemini request failed: {e}") from e
    except requests.ConnectionError as e:
        _note_unanswered(body, e, time.perf_counter() - started, timeout)
        raise ConnectionDropped(f"Gemini request failed: {e}") from e
    except requests.RequestException as e:
        raise GeminiError(f"Gemini request failed: {e}") from e
    if resp.status_code == 429:
        hint = (" Google Search grounding is not available on the Gemini free tier for Gemini 3 models; enable "
                "billing on the key's Google Cloud project (5,000 grounded searches/month are then free)."
                if body.get("tools") else "")
        raise QuotaExhausted("Gemini quota exceeded (HTTP 429)." + hint, retry_after=retry_after(resp))
    if resp.status_code == 402:  # prepaid billing: the key's credit is spent until the operator tops it up
        raise CreditExhausted("The Gemini key's prepaid credit is depleted (HTTP 402); top up the project's "
                              "billing in Google AI Studio.")
    if resp.status_code == 503:
        raise GeminiOverloaded("Gemini is temporarily overloaded (HTTP 503); try again later.",
                               retry_after=retry_after(resp))
    try:
        data = resp.json()
    except ValueError:
        if resp.status_code == 200:
            _reported()
        raise GeminiError(f"Gemini returned HTTP {resp.status_code} with no JSON.")
    if isinstance(data, list):  # some errors arrive as a one-element list, [{"error": {...}}] (2026-10-24: the
        data = next((d for d in data if isinstance(d, dict)), {"error": data})  # billed key's failure read as AttributeError)
    if not isinstance(data, dict):
        if resp.status_code == 200:
            _reported()
        raise GeminiError(f"Gemini error HTTP {resp.status_code}: {str(data)[:300]}")
    if not resp.ok or data.get("errors"):
        raise GeminiError(f"Gemini error HTTP {resp.status_code}: {data.get('errors') or data.get('error') or data}")
    if data.get("status") not in ("completed",):
        _record_reply_usage(data)   # cut off at its limit, say: what it used is billed all the same
        raise GeminiError(f"Gemini interaction ended with status '{data.get('status')}'.")
    return data


def _text_blocks(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [c for step in data.get("steps", []) if step.get("type") == "model_output"
            for c in step.get("content", []) if c.get("type") == "text"]


def research(system: str, prompt: str, model: str = "") -> Tuple[str, List[Source]]:
    """Search-grounded answer, by GEMINI_MODEL or the `model` named (a check by another one than the writer's);
    sources come from the response's url_citation annotations or grounded text.
    used() then holds the tokens and searches of every request it made, also when it fails."""
    model = model or GEMINI_MODEL
    _set_usage(0, 0)
    for attempt in (1, 2):  # a grounded answer occasionally comes back without citations: ask once more
        data = _post({"model": model, "system_instruction": system, "input": prompt,
                      "tools": [{"type": "google_search"}]})
        _record_reply_usage(data)
        blocks = _text_blocks(data)
        text = "".join(b.get("text", "") for b in blocks).strip()
        seen, sources = set(), []
        for b in blocks:
            for a in b.get("annotations") or []:
                if a.get("type") == "url_citation" and a.get("url"):
                    url = _resolve(a["url"])
                    if url not in seen:
                        seen.add(url)
                        sources.append(Source(title=a.get("title") or url, url=url))
        if not sources:
            for step in data.get("steps", []):
                for c in step.get("content", []):
                    for a in c.get("annotations") or []:
                        if a.get("url"):
                            url = _resolve(a["url"])
                            if url not in seen:
                                seen.add(url)
                                sources.append(Source(title=a.get("title") or url, url=url))
        # URLs the model wrote into its text are not sources: only citations the search
        # returned count (a claim's source must be a page the search actually found).
        if text and sources:
            break
    if not sources and is_configured(GEMINI_API_KEY):
        try:
            gc_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            gc_body = {
                "system_instruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "tools": [{"googleSearch": {}}]
            }
            started = time.perf_counter()
            try:
                gc_resp = requests.post(gc_url, headers={"x-goog-api-key": GEMINI_API_KEY}, json=gc_body, timeout=60)
            except (requests.Timeout, requests.ConnectionError) as e:
                _note_unanswered(gc_body, e, time.perf_counter() - started, 60)
                raise
            if gc_resp.ok:
                gc_data = gc_resp.json()
                _record_reply_usage(gc_data, vision=True)
                cands = gc_data.get("candidates", [])
                if cands:
                    cand = cands[0]
                    gc_text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", [])).strip()
                    if gc_text:
                        text = gc_text
                    gm = cand.get("groundingMetadata", {})
                    for chunk in gm.get("groundingChunks", []):
                        w = chunk.get("web", {})
                        u = w.get("uri")
                        if u:
                            r_u = _resolve(u)
                            if r_u not in seen:
                                seen.add(r_u)
                                sources.append(Source(title=w.get("title") or r_u, url=r_u))
        except Exception as e:
            log.debug("generateContent grounding fallback error: %s", e)
    if not text:
        raise GeminiError("Gemini research returned no text.")
    return text, sources


REDIRECT_HOST = "vertexaisearch.cloud.google.com"


def _resolve(url: str) -> str:
    """Grounding citations are Google redirect links; the real page address is in the redirect's
    Location header (read without following it, so the target page is not fetched)."""
    from urllib.parse import urlparse
    if urlparse(url).hostname != REDIRECT_HOST:
        return url
    try:
        resp = requests.head(url, allow_redirects=False, timeout=10)
        target = resp.headers.get("Location", "")
        return target if target.startswith("https://") or target.startswith("http://") else url
    except requests.RequestException:
        return url


def _inline_refs(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Gemini accepts a JSON Schema subset; inline $defs/$ref and drop unsupported keys."""
    defs = schema.get("$defs", {})

    def walk(node, field_names: bool = False):
        if isinstance(node, dict):
            if field_names:  # a "properties" map: its keys are field names (a field may be called "title")
                return {k: walk(v) for k, v in node.items()}
            if "$ref" in node:
                return walk(defs[node["$ref"].split("/")[-1]])
            return {k: walk(v, field_names=(k == "properties")) for k, v in node.items()
                    if k not in ("$defs", "title", "default")}
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(schema)


def vision_timeout(n_images: int) -> float:
    """Seconds allowed for a vision request: 60 plus 12 per picture, between 120 and 600."""
    return float(min(600, max(120, 60 + 12 * n_images)))


# A caller's effort -> the Gemini 3 thinking level, on the vision call (generateContent: generationConfig
# .thinkingConfig.thinkingLevel) and the text call (Interactions: generation_config.thinking_level) alike. "high" is
# the models' default and is not sent (QF-99: the text call sent no level, so a "low" edit thought at full length).
THINKING_LEVELS = {"low": "low", "medium": "medium"}


def structured(system: str, prompt: Union[str, list], schema: Type[T], model: str = None, key: str = None,
               timeout: float = None, thinking: str = None) -> T:
    """`thinking`: the caller's effort ("low"/"medium"); it becomes generationConfig.thinkingConfig.thinkingLevel on
    the vision call and generation_config.thinking_level on the text call (QF-99), since by default the model thinks
    at length (a 10-beat scene plan spent 20,000 output tokens and 2.5 minutes thinking, 2026-10-24). A model that
    rejects the field is called again without it. used() then holds what it used, also when it fails."""
    from .llm import check_dispatch
    _set_usage(0, 0)
    if isinstance(prompt, list):
        parts = []
        for b in prompt:
            if isinstance(b, dict):
                if b.get("type") == "text":
                    parts.append({"text": b.get("text", "")})
                elif b.get("type") == "image":
                    src = b.get("source", {})
                    parts.append({
                        "inline_data": {
                            "mime_type": src.get("media_type", "image/jpeg"),
                            "data": src.get("data", "")
                        }
                    })
            elif isinstance(b, str):
                parts.append({"text": b})
        target_key = key if key is not None else GEMINI_API_KEY
        if not is_configured(target_key):
            raise GeminiRefusal("No Gemini API key is configured for this call.")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model or GEMINI_MODEL}:generateContent"
        body = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "response_mime_type": "application/json",
                "response_schema": _inline_refs(schema.model_json_schema())
            }
        }
        level = THINKING_LEVELS.get((thinking or "").lower())
        if level:
            body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": level}
        # Images are the point of this call: if it fails, the caller learns it failed. A text-only
        # retry would answer questions about pictures it never saw.
        # The time allowed grows with the pictures sent: a 20-photo scene plan timed out at a flat 120 s.
        n_images = sum(1 for part in parts if "inline_data" in part)

        def post(payload):
            started, limit = time.perf_counter(), timeout or vision_timeout(n_images)
            check_dispatch()
            try:
                return requests.post(url, headers={"x-goog-api-key": target_key, "Content-Type": "application/json"},
                                     json=payload, timeout=limit)
            except requests.Timeout as e:
                _note_unanswered(payload, e, time.perf_counter() - started, limit)
                raise RequestTimedOut(f"Gemini vision request failed: {e}") from e
            except requests.ConnectionError as e:  # a dropped line, not a slow answer: safe to send again
                _note_unanswered(payload, e, time.perf_counter() - started, limit)
                raise ConnectionDropped(f"Gemini vision request failed: {e}") from e
            except requests.RequestException as e:
                raise GeminiError(f"Gemini vision request failed: {e}") from e
        resp = post(body)
        if resp.status_code == 400 and level and "thinking" in resp.text.lower():
            log.info("%s does not take thinkingLevel; sent again without it.", model or GEMINI_MODEL)
            del body["generationConfig"]["thinkingConfig"]
            resp = post(body)
        if resp.status_code == 429:
            raise QuotaExhausted("Gemini quota exceeded (HTTP 429).", retry_after=retry_after(resp))
        if resp.status_code == 503:
            raise GeminiOverloaded("Gemini is temporarily overloaded (HTTP 503); try again later.",
                                   retry_after=retry_after(resp))
        if resp.status_code != 200:
            raise GeminiError(f"Gemini vision call failed (HTTP {resp.status_code}): {resp.text[:200]}")
        try:
            body_json = resp.json()
            _record_reply_usage(body_json, vision=True)
        except (AttributeError, ValueError) as e:
            _reported()
            raise GeminiError(f"Gemini vision reply was not JSON: {e}") from e
        # The answer's text parts, a thought part aside; a reply with none says why (it was logged only as
        # "did not match the schema: 'parts'", run audit 2026-10-29).
        cands = body_json.get("candidates") or [{}]
        parts = ((cands[0] or {}).get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought")).strip()
        if not text:
            why = _no_output_reason(body_json)
            log.info("Gemini vision reply from %s had no output (%s).", model or GEMINI_MODEL, why)
            raise EmptyReply(f"Gemini vision reply had no output ({why}).")
        try:
            return schema.model_validate(json.loads(text))
        except ValueError as e:
            raise GeminiError(f"Gemini vision output did not match the schema: {e}") from e

    body = {
        "model": model or GEMINI_MODEL,
        "system_instruction": system,   # its own role, never one string with the quoted material (QF-41)
        "input": prompt,
        "response_format": {"type": "text", "mime_type": "application/json",
                            "schema": _inline_refs(schema.model_json_schema())},
    }
    level = THINKING_LEVELS.get((thinking or "").lower())
    if level:   # QF-99: the requested effort, as the Interactions API takes it
        body["generation_config"] = {"thinking_level": level}
    check_dispatch()
    try:
        data = _post(body, key=key, timeout=timeout or 300)
    except GeminiError as e:
        if not (level and "HTTP 400" in str(e) and "thinking" in str(e).lower()):
            raise
        # Some models take only some levels (Google's table: low/high only on some previews): said, then sent at the
        # model's default, so the call still answers (QF-99 review 1).
        log.warning("%s refused thinking_level %r (HTTP 400); sent again without it, at its default level.",
                    model or GEMINI_MODEL, level)
        del body["generation_config"]
        check_dispatch()
        data = _post(body, key=key, timeout=timeout or 300)
    _record_reply_usage(data)
    text = "".join(b.get("text", "") for b in _text_blocks(data)).strip()
    if not text:   # completed, but no text step: said as such, not as a schema mismatch
        steps = ", ".join(sorted({str(s.get("type")) for s in data.get("steps", []) if isinstance(s, dict)})) or "none"
        log.info("Gemini reply from %s had no output (steps: %s).", model or GEMINI_MODEL, steps)
        raise EmptyReply(f"Gemini reply had no output (steps: {steps}).")
    try:
        return schema.model_validate(json.loads(text))
    except (ValueError, json.JSONDecodeError) as e:
        raise GeminiError(f"Gemini structured output did not match the schema: {e}") from e
