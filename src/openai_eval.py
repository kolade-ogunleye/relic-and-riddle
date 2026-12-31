"""
src/openai_eval.py
==================
The measurements that decide what OpenAI may take (rc104, operator 2026-12-29): nothing of it goes live before one of
these has passed. Jobs of the development bot, one command each, typed after /claude openai:

- compare    the blind writer comparison with OpenAI's top and middle model beside Claude and Gemini (the job is
             src/claude_compare.py's, with openai_arms and its PASS_MARK).
- pictures   short hard picture questions on OpenAI and on Gemini, against answers a person fixed beforehand. The
             pictures come from the folders of real past runs named in the command; the cases and their answers stand
             in SET (a file a person writes; `pictures draft FOLDER` lists a folder's pictures as empty cases).
- facts      fact questions with known answers and sources (QUESTIONS), through OpenAI's and Gemini's search: correct,
             wrong, unsupported. Only questions a person has checked against the opened source are asked.
- checker    OpenAI as a third fact checker, dry: on stored scripts it gives the evidence check beside the checker in
             use and the differences are listed. Nothing is stored in a run and no verdict changes.

Each asks first, with what it costs at most, and stops before that limit (claude_compare.Purse, asked before every
request). The price shown is what the requests are held at (`request_hold`: openai_tier.most with the reasoning
reserve, as openai_llm counts each before it is sent), so the purse and the question speak of the same money; a limit
that cannot pay for the first request is refused before anything is spent. The pass mark of each is a constant here,
written into the result's folder before the first request (pass_mark.md, for the pictures with the sha256 of the set
of fixed answers) and again into result.md. They run while OpenAI is not switched on (openai_tier.measuring), inside
its monthly cap. Results: data/evals/openai_<kind>/<UTC>/ with result.md, rows.json and summary.html.
"""
from __future__ import annotations

import contextvars
import hashlib
import html
import json
import logging
import math
import re
import secrets
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from . import claude_compare, config, openai_tier
from .operator_jobs import JobCancelled, Refusal

log = logging.getLogger(__name__)

RESOURCE = claude_compare.RESOURCE   # one measurement at a time, the comparison included
CONFIRM = "v2.openaigo"
ASKED = "openai-eval"                # telegram_state: the measurements a confirmation stands for
CONSENT_SECONDS = 300
KINDS = ("compare", "pictures", "facts", "checker", "result")
TITLES = {"compare": "Comparing scripts", "pictures": "Measuring picture answers",
          "facts": "Measuring search answers", "checker": "OpenAI as a third checker"}
IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".webp")
MIN_CASES = 10                       # of a task or a question set: with fewer, nothing is decided
PASS_SHARE = 0.90
MOST_GEMINI_GAPS = 1                 # cases Gemini gave no answer to (an error): with more, nothing is decided

PICTURES_MARK = (
    f"A picture task passes for an OpenAI model when, on at least {MIN_CASES} cases with a fixed answer that Gemini "
    "answered too, the model agrees with the fixed answers at least as often as Gemini does on the same cases, and in "
    f"at least {PASS_SHARE:.0%} of them. A case an OpenAI model gave no answer to counts against that model. A case "
    "Gemini gave no answer to (a failed request, not a wrong answer) counts against nobody: it is left out for both, "
    f"and with more than {MOST_GEMINI_GAPS} such case the outcome is 'not decided'. With fewer than {MIN_CASES} "
    "cases left the outcome is 'not decided', never a pass. A pass is per task: it moves no other task.")
FACTS_MARK = (
    f"OpenAI's search passes when, on at least {MIN_CASES} checked questions that Gemini's search answered too, it "
    f"has at least as many correct answers as Gemini's search, no more wrong answers than Gemini's, and at least "
    f"{PASS_SHARE:.0%} correct. Correct: its ANSWER line holds the known answer and no other number, and it cites at "
    "least one page. Unsupported: the same, citing nothing. Wrong: anything else: no ANSWER line, a second number "
    "beside the known one (two candidates are no answer), or no answer from an OpenAI model. A question Gemini's "
    "search gave no answer to (a failed request, not a wrong answer) counts against nobody: it is left out for both, "
    f"and with more than {MOST_GEMINI_GAPS} such question, or fewer than {MIN_CASES} left, the outcome is 'not "
    "decided'.")
CHECKER_MARK = (
    "This decides nothing by itself: it lists where OpenAI's evidence check and the checker in use differ on the "
    "same scripts and the same quotes. What to look for: a script the checker in use fails and OpenAI passes "
    "(a miss), and one OpenAI fails and the checker in use passes (to be read by a person: a real catch or a false "
    "alarm).")

# ------------------------------------------------------------------ the picture questions
# label and viewpoint are asked in the pipeline's own words and answered in its own classes (fb_photo_card's subject
# check, then_now's viewpoint check); describe and sheet have their words here, since the pipeline asks them inside
# larger requests (image_review's pool, the contact sheets).
DESCRIBE_SYSTEM = ("You look at one picture for a fact-checked history documentary and say what it shows. Say only "
                   "what is visible; do not guess a name the picture does not show.")
SHEET_SYSTEM = ("You judge a contact sheet of numbered candidate pictures for a fact-checked history documentary. "
                "Answer with the numbers printed on the sheet, and only those the question is true for.")


class Described(BaseModel):
    shows: str = Field(description="one sentence: what the picture shows")
    kind: Literal["photograph", "drawing or painting", "map or plan", "text or document", "other"]


class Picked(BaseModel):
    picks: list[int] = Field(description="the numbers on the sheet the question is true for; [] for none")
    reason: str


PICTURE_TASKS = {"label": "does this picture show its label", "describe": "what does it show",
                 "viewpoint": "is this the same viewpoint", "sheet": "contact-sheet judging"}
# What one OpenAI request of each measurement asks for: the visible answer it may use (the reasoning reserve comes on
# top, openai_llm), and a high guess at its input. request_hold prices them as the request itself is held.
PICTURE_ROOM, PICTURE_TOKENS_IN = 800, 4_000     # two pictures (a viewpoint pair) and the question
FACT_ROOM, QUESTION_TOKENS = 2_000, 500          # the searches' pages come on top, as the hold counts them
CHECK_ROOM, CHECK_TOKENS_IN = 8_000, 14_000      # an evidence check; its prompt in the development runs
GEMINI_SEARCH_USD = 0.03
MOST_SCRIPTS, SCRIPTS = 12, 5
FACT_SYSTEM = ("You answer one factual question about history. Search the web, then answer. The first line is "
               "'ANSWER: ' and the answer in a few words (a year as digits, a number as digits with its unit). Give "
               "one value only: no second figure, no conversion into another unit, and a range only when the "
               "question asks for a span. Then one sentence naming the page it comes from. If the pages you found do "
               "not settle it, the first line is 'ANSWER: unknown'.")
SEARCH_PRICE_NOTE = (
    "⚠️ The price of an OpenAI web search is UNVERIFIED: no official page was read for it. Each search is booked at "
    "${price:.2f} and a request is held as {searches} searches of {tokens:,} tokens each, so the money shown here "
    "and counted against the cap may be wrong for this measurement. Compare it with OpenAI's own bill afterwards.")


def folder(kind: str) -> Path:
    return config.DATA_DIR / "evals" / f"openai_{kind}"


SET = "set.json"                     # in folder("pictures"): the cases and the answers a person fixed


def questions_file() -> Path:
    return config.DATA_DIR / "openai_fact_questions.json"


def _write(path: Path, value: Any) -> None:
    text = value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


# ------------------------------------------------------------------ may it run, and what it costs
def asked_for(args: str) -> bool:
    """Whether what was typed after /claude openai names a measurement."""
    return (args.split() or [""])[0].lower() in KINDS


def _dev_bot() -> None:
    """Refuses anywhere but the development bot: the environment says development and the token is that bot's own.
    Every part of a measurement asks it, also one that asks no model (the draft of the picture set)."""
    from .bot_identity import DEVELOPMENT_BOT_ID, bot_id
    if config.RELIC_ENVIRONMENT != "development" or bot_id(config.TELEGRAM_BOT_TOKEN) != DEVELOPMENT_BOT_ID:
        raise Refusal("The measurements run in the development bot only")


def _dev_only() -> None:
    from .openai_llm import available
    _dev_bot()
    if not (available() and config.OPENAI_MONTHLY_BUDGET_USD > 0):
        raise Refusal("OpenAI needs OPENAI_API_KEY and OPENAI_MONTHLY_BUDGET_USD above 0 in the settings")
    with openai_tier.measuring():
        if why := openai_tier.not_now():
            raise Refusal(f"OpenAI cannot be asked: {why}")


def _room(db: Any, usd: float) -> None:
    left = openai_tier.remaining(db)
    if left < usd:
        raise Refusal(f"OpenAI's cap leaves ${max(0.0, left):.2f} this month, less than the ${usd:.2f} this may "
                      "take. Name fewer, set a lower max, or raise OPENAI_MONTHLY_BUDGET_USD")


def models() -> list[str]:
    """The OpenAI models a picture or search measurement asks: the top one and the one for small tasks."""
    return list(dict.fromkeys(m for m in (config.OPENAI_MODEL, config.OPENAI_LIGHT_MODEL) if m))


def _limit(args: str) -> tuple[str, float | None]:
    """(the arguments without it, the limit in dollars or None): `max N` at the end of what was typed."""
    if found := re.search(r"(?:^|\s)max\s+\$?(\d+(?:\.\d+)?)\s*$", args, re.IGNORECASE):
        return args[:found.start()].strip(), float(found[1])
    return args.strip(), None


def request_hold(kind: str, model: str) -> float:
    """What one OpenAI request of this measurement is held at before it is sent, and so what its purse is asked for:
    its input, all the output it may use with the reasoning reserve, and for a search the searches held
    (openai_tier.most, as openai_llm._request counts it)."""
    from .openai_llm import REASONING_RESERVE_TOKENS as reserve
    from .openai_llm import UNVERIFIED_SEARCH_TOKENS_HELD, UNVERIFIED_SEARCHES_HELD
    if kind == "pictures":
        return openai_tier.most(model, PICTURE_TOKENS_IN, PICTURE_ROOM + reserve)
    if kind == "facts":
        return openai_tier.most(model, QUESTION_TOKENS + UNVERIFIED_SEARCHES_HELD * UNVERIFIED_SEARCH_TOKENS_HELD,
                                FACT_ROOM + reserve, UNVERIFIED_SEARCHES_HELD)
    return openai_tier.most(model, CHECK_TOKENS_IN, CHECK_ROOM + reserve)


def first_request(kind: str, asked_models: list[str]) -> float:
    """The most that must be free before the dearest first OpenAI request of this measurement can be sent: its hold,
    and for a search question Gemini's search, which is asked before it."""
    return max(request_hold(kind, m) for m in asked_models) + (GEMINI_SEARCH_USD if kind == "facts" else 0.0)


def estimate(kind: str, cases: int, asked_models: list[str]) -> float:
    """What the measurement costs when every request uses all it is held at: the purse counts in the same holds, so
    it cannot stop a measurement that stays inside this."""
    each = sum(request_hold(kind, m) for m in asked_models) + (GEMINI_SEARCH_USD if kind == "facts" else 0.0)
    return cases * each


def limit_for(kind: str, typed: float | None, usd: float, asked_models: list[str]) -> float:
    """The limit of money: what was typed, else the estimate with one request's hold on top (the purse refuses a
    request whose hold would reach the limit, so with less its last request could be refused). A typed limit that
    cannot pay for the first request is refused here: with it the job would spend on Gemini and then stop."""
    if typed is None:
        return math.ceil((usd + first_request(kind, asked_models)) * 100) / 100
    _affords_first(kind, typed, asked_models)
    return typed


def _affords_first(kind: str, limit: float, asked_models: list[str]) -> None:
    if not math.isfinite(limit) or limit <= 0:
        raise Refusal("A measurement needs a positive, finite limit.")
    first = first_request(kind, asked_models)
    if limit <= first:
        raise Refusal(f"A limit of ${limit:.2f} cannot pay for the first request: one is held at up to ${first:.2f} "
                      "before it is sent (its input, all the output it may use and the reasoning reserve; what it "
                      f"then uses is billed). Type a higher one: max {math.ceil(first + 0.01)}")


# ------------------------------------------------------------------ pictures: the set
def _words(text: str) -> list[str]:
    """What was typed, word by word, with a part in double quotes as one word: a folder whose path has a space."""
    return [quoted or bare for quoted, bare in re.findall(r'"([^"]*)"|(\S+)', text)]


def _folders(text: str) -> list[Path]:
    """The folders typed. One path with spaces and no quotes is understood too, when it is a folder as a whole."""
    found = [Path(w) for w in _words(text)]
    if missing := [str(p) for p in found if not p.is_dir()]:
        if text.strip() and Path(text.strip()).is_dir():
            return [Path(text.strip())]
        raise Refusal("No such folder: " + ", ".join(missing) + '. A path with a space in it goes in "double quotes"')
    return found


READ_SET = "_set"   # in a job's `asked`: (cases, left out, sha256) of the one reading of the set (`read_set`)


def _resolve(name: str, folders: list[Path]) -> Path | None:
    """The picture a case names as "<folder's name>/<path inside it>", in the folders given."""
    head, _, rest = name.replace("\\", "/").partition("/")
    for root in folders:
        if root.name == head and rest and (root / rest).is_file():
            return root / rest
    return None


def load_set(folders: list[Path], path: Path | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """(the cases that can be asked, why each other one is left out): `read_set` without its sha256."""
    good, left, _ = read_set(folders, path)
    return good, left


def read_set(folders: list[Path], path: Path | None = None) -> tuple[list[dict[str, Any]], list[str], str]:
    """(the cases that can be asked, why each other one is left out, the file's sha256). The file is read once and
    the sha256 is of the bytes the cases were read from: it goes into the pass-mark record, so a result can be held
    against the very answers it was measured on, also when the file changes while a job runs."""
    """(the cases that can be asked, why each other one is left out). A case needs a task, its pictures in the folders
    given, and the answer a person fixed: none is ever filled in here."""
    path = path or folder("pictures") / SET
    if not path.is_file():
        raise Refusal(f"There is no set of picture cases yet ({path.name} in data/evals/openai_pictures). "
                      "/claude openai pictures draft FOLDER lists a run's pictures as empty cases to fill in")
    try:
        raw = path.read_bytes()   # once: the sha256 is of the very bytes the cases are read from
        cases = json.loads(raw.decode("utf-8"))["cases"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Refusal(f"{path.name} cannot be read: {e}") from e
    good, left = [], []
    for n, case in enumerate(cases, 1):
        name = str(case.get("id") or n)
        task, expected = case.get("task"), case.get("expected")
        found = [_resolve(str(p), folders) for p in case.get("pictures") or []]
        need = 2 if task == "viewpoint" else 1
        if task not in PICTURE_TASKS:
            left.append(f"{name}: no such task ({task})")
        elif len(found) != need or not all(found):
            left.append(f"{name}: its picture is in none of the folders given")
        elif expected is None or expected == "" or (task == "describe" and not expected):
            left.append(f"{name}: no fixed answer")
        elif not _well_formed(task, expected):
            left.append(f"{name}: its answer is not one this task can give")
        else:
            good.append({**case, "id": name, "paths": found})
    return good, left, hashlib.sha256(raw).hexdigest()


def _well_formed(task: str, expected: Any) -> bool:
    if task == "label":
        return expected in ("yes", "no", "uncertain")
    if task == "viewpoint":
        return isinstance(expected, bool)
    if task == "sheet":
        return isinstance(expected, list) and all(isinstance(n, int) for n in expected)
    return isinstance(expected, list) and all(isinstance(w, str) and w.strip() for w in expected)


def draft(folders: list[Path], most: int = 40) -> Path:
    """A file of empty cases, one for each picture in the folders (at most `most` of each folder): a person chooses
    the task, writes what it needs and fixes the answer, then saves it as SET. No model is asked."""
    cases = []
    for root in folders:
        pictures = sorted(p for p in root.rglob("*") if p.suffix.lower() in IMAGE_TYPES)[:most]
        cases += [{"id": f"{root.name}-{n}", "task": "label", "label": "", "caption": "", "expected": None,
                   "pictures": [f"{root.name}/{p.relative_to(root).as_posix()}"]} for n, p in enumerate(pictures, 1)]
    where = folder("pictures")
    where.mkdir(parents=True, exist_ok=True)
    _write(where / "set.draft.json", {
        "how": {"label": "label: what the picture is said to show (a fact's subject), caption: the archive's line; "
                         "expected: yes, no or uncertain",
                "describe": "expected: a list of words, one of which a true description must hold",
                "viewpoint": "pictures: the old one, then the recent one; place: its name; expected: true or false",
                "sheet": "pictures: one contact sheet; question: what to pick; expected: the numbers, e.g. [2, 5]"},
        "cases": cases})
    return where / "set.draft.json"


# ------------------------------------------------------------------ pictures: the questions
def _pictures(cases: list[dict[str, Any]]) -> str:
    """Hash which cases resolved and the specific files that will be shown to both providers."""
    from .credits import sha256_file

    seen: dict[Path, str] = {}
    for case in cases:
        for path in case["paths"]:
            if path not in seen:
                seen[path] = sha256_file(path)
                if not seen[path]:
                    raise Refusal("A picture changed. Review the measurement again.")
        case["_sources"] = [seen[p] for p in case["paths"]]
    return _digest([[c["id"], [str(p) for p in c["paths"]], c["_sources"]] for c in cases])


def _picture_bytes(case: dict[str, Any]) -> list[Any]:
    """Bind the bytes the image reader actually gets, even when the job waited for a video."""
    import io

    if "_sources" not in case:
        return case["paths"]
    pictures = []
    for path, expected in zip(case["paths"], case["_sources"], strict=True):
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise Refusal("A picture changed. Review the measurement again.")
        pictures.append(io.BytesIO(raw))
    return pictures


def picture_request(case: dict[str, Any]) -> tuple[str, list[Any], type[BaseModel]]:
    """(system, content, the answer's class) of one case, the same for every model."""
    from . import prompt_fence
    from .llm import image_block
    task, paths = case["task"], _picture_bytes(case)
    if task == "label":
        from .fb_photo_card import SUBJECT_SYSTEM, SubjectVerdict
        mark = prompt_fence.new_token()
        caption = prompt_fence.safe_caption(str(case.get("caption") or ""))
        return SUBJECT_SYSTEM, [
            {"type": "text", "text": f"Fact: {case.get('label', '')}\n\n{prompt_fence.fence_note(mark)}\n\n"
                                     f'Photo: <caption fence="{mark}">{caption}</caption fence="{mark}">'},
            image_block(paths[0], 768),
            {"type": "text", "text": "Return one verdict: does this photograph visibly show the subject of the fact?"},
        ], SubjectVerdict
    if task == "viewpoint":
        from .then_now import ViewpointCheck
        return "You verify 'then and now' photo pairs for a history documentary.", [
            {"type": "text", "text": "OLD photo:"}, image_block(paths[0], 768),
            {"type": "text", "text": "RECENT photo:"}, image_block(paths[1], 768),
            {"type": "text", "text": (
                f"Named place: {case.get('place', '')}. Do both photos show the same structure (the same building, "
                "room or feature, not just the same site)? Were they taken from a similar camera position, looking "
                "the same way, so a wipe from one to the other shows the same thing in the same place? Be strict.")},
        ], ViewpointCheck
    if task == "sheet":
        return SHEET_SYSTEM, [image_block(paths[0], 1024),
                              {"type": "text", "text": str(case.get("question") or "")}], Picked
    return DESCRIBE_SYSTEM, [image_block(paths[0], 768), {"type": "text", "text": "What does this picture show?"}], \
        Described


def agrees(case: dict[str, Any], answer: Any) -> bool:
    """Whether a model's answer is the one a person fixed, read as the pipeline reads it."""
    task, expected = case["task"], case["expected"]
    if answer is None:
        return False
    if task == "label":
        return answer.shows == expected
    if task == "viewpoint":   # then_now.shares_viewpoint's own rule
        return (answer.same_structure and answer.similar_camera_position and answer.confidence == "high") is expected
    if task == "sheet":
        return sorted(set(answer.picks)) == sorted(set(expected))
    return any(re.search(rf"\b{re.escape(w.strip().lower())}", answer.shows.lower()) for w in expected)


def _ask_gemini(system: str, content: Any, schema: type[BaseModel]) -> Any:
    from . import claude_first, free_llm
    with claude_first.forced(False):   # Gemini's own answer, whatever is switched on
        return free_llm.structured(system, content, schema, role="checker", task_class="light", thinking="medium")


def _ask_openai(model: str, system: str, content: Any, schema: type[BaseModel],
                max_tokens: int = PICTURE_ROOM) -> Any:
    from . import openai_llm
    with openai_tier.measuring():
        return openai_llm.structured(system, content, schema, role="checker", task_class="light", effort="medium",
                                     max_tokens=max_tokens, model=model)


def decide(agreed: int, cases: int, gemini_agreed: int, gemini_gaps: int = 0) -> str:
    """PICTURES_MARK for one task and one model. `cases`: those Gemini answered; `gemini_gaps`: those it did not."""
    if cases < MIN_CASES or gemini_gaps > MOST_GEMINI_GAPS:
        return "not decided"
    return "pass" if agreed >= gemini_agreed and agreed / cases >= PASS_SHARE else "fail"


def _gemini_gap(row: dict[str, Any]) -> bool:
    """Whether Gemini gave no answer in this row (a failed request): the row then counts against nobody."""
    return "gemini" in (row.get("no_answer") or [])


def picture_outcome(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """{task: {"cases" (those Gemini answered), "gemini", "gemini_no_answer", and for each OpenAI model its agreement
    and verdict}} from the rows of a run."""
    out: dict[str, dict[str, Any]] = {}
    for task in PICTURE_TASKS:
        every = [r for r in rows if r["task"] == task]
        if not every:
            continue
        mine = [r for r in every if not _gemini_gap(r)]
        gaps, gemini = len(every) - len(mine), sum(r["agree"].get("gemini", False) for r in mine)
        out[task] = {"cases": len(mine), "gemini": gemini, "gemini_no_answer": gaps, "models": {
            m: {"agreed": (n := sum(r["agree"].get(m, False) for r in mine)),
                "verdict": decide(n, len(mine), gemini, gaps)}
            for m in dict.fromkeys(m for r in every for m in r["agree"] if m != "gemini")}}
    return out


def run_pictures(db: Any, asked: dict[str, Any], purse: claude_compare.Purse, where: Path) -> str:
    from .llm import LLMError
    folders = [Path(p) for p in asked["folders"]]
    # the answers this run is held against, read once with their sha256: by _job, which refused a set that changed
    # since the question, or here when a caller brings none
    cases, left, digest = asked.get(READ_SET) or read_set(folders)
    rows: list[dict[str, Any]] = []
    stopped = ""
    try:
        for case in cases:
            purse.between()
            system, content, schema = picture_request(case)
            row = {"id": case["id"], "task": case["task"], "expected": case["expected"], "answers": {}, "agree": {},
                   "no_answer": []}
            for who in ("gemini", *asked["models"]):
                try:
                    got = (_ask_gemini(system, content, schema) if who == "gemini"
                           else _ask_openai(who, system, content, schema))
                except LLMError as e:
                    log.warning("%s gave no answer on picture case %s (%s).", who, case["id"], e)
                    got, row["answers"][who] = None, f"no answer: {str(e)[:160]}"
                    row["no_answer"].append(who)
                else:
                    row["answers"][who] = got.model_dump()
                row["agree"][who] = agrees(case, got)
            rows.append(row)
            _write(where / "rows.json", rows)
    except claude_compare.Spent as e:
        stopped = str(e)
    outcome = picture_outcome(rows)
    lines = ["🖼 <b>Picture answers: OpenAI and Gemini against the fixed answers</b>"]
    for task, got in outcome.items():
        lines += ["", f"<b>{PICTURE_TASKS[task]}</b> · {got['cases']} cases",
                  f"Gemini agrees in {got['gemini']}" + (
                      f" · it gave no answer on {got['gemini_no_answer']} more, left out for both"
                      if got["gemini_no_answer"] else ""),
                  *(f"{html.escape(m)} agrees in {v['agreed']}: <b>{v['verdict'].upper()}</b>"
                    for m, v in got["models"].items())]
    if not outcome:
        lines += ["", "No case was asked."]
    if left:
        lines += ["", f"Left out, {len(left)}: " + html.escape("; ".join(left[:6])) + (" …" if len(left) > 6 else "")]
    return _finish(where, lines, PICTURES_MARK, rows, {"outcome": outcome, "left_out": left, "set": SET,
                                                       "set_sha256": digest}, stopped)


# ------------------------------------------------------------------ facts: search-backed answers
def load_questions(path: Path | None = None) -> tuple[list[dict[str, Any]], int]:
    """(the questions a person checked against the opened source, how many wait for that)."""
    path = path or questions_file()
    try:
        every = json.loads(path.read_text(encoding="utf-8"))["questions"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Refusal(f"The fact questions cannot be read ({path.name}): {e}") from e
    checked = [q for q in every if str(q.get("checked_by") or "").strip() and q.get("accept") and q.get("source")]
    return checked, len(every) - len(checked)


NO_ANSWER = "no answer"              # a row's grade for a provider whose request failed


def grade(question: dict[str, Any], text: str | None, cited: list[str]) -> str:
    """correct, unsupported or wrong (FACTS_MARK), from the answer's first ANSWER line. Without one it is wrong: the
    known answer somewhere in a paragraph is no answer. So is an ANSWER line with another number beside the known
    one: of two candidates one is always right. The number is looked for outside what the accepted pattern matched,
    so an answer that is a span (1404 to 1438) is one answer when its pattern holds both ends."""
    said = next((line.partition(":")[2] for line in (text or "").splitlines()
                 if line.strip().upper().startswith("ANSWER")), None)
    if said is None:
        return "wrong"
    found = next((m for pattern in question["accept"] if (m := re.search(pattern, said, re.IGNORECASE))), None)
    if found is None or re.search(r"\d", said[:found.start()] + " " + said[found.end():]):
        return "wrong"
    return "correct" if cited else "unsupported"


def fact_outcome(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """{who: counts over the questions Gemini answered and, for an OpenAI model, its verdict against FACTS_MARK}.
    Gemini's own counts say how many it gave no answer to ("no_answer"), when any."""
    asked = [r for r in rows if not _gemini_gap(r)]
    gaps = len(rows) - len(asked)
    counts: dict[str, dict[str, Any]] = {
        who: {g: sum(r["grade"].get(who) == g for r in asked) for g in ("correct", "wrong", "unsupported")}
        for who in dict.fromkeys(w for r in rows for w in r["grade"])}
    base = counts.get("gemini", {"correct": 0, "wrong": 0})
    for who, got in counts.items():
        if who == "gemini":
            if gaps:
                got["no_answer"] = gaps
            continue
        if len(asked) < MIN_CASES or gaps > MOST_GEMINI_GAPS:
            got["verdict"] = "not decided"
        else:
            got["verdict"] = "pass" if (got["correct"] >= base["correct"] and got["wrong"] <= base["wrong"]
                                        and got["correct"] / len(asked) >= PASS_SHARE) else "fail"
    return counts


def run_facts(db: Any, asked: dict[str, Any], purse: claude_compare.Purse, where: Path) -> str:
    from . import free_llm, gemini, openai_llm
    from .llm import LLMError
    questions, waiting = load_questions()
    if "questions" in asked and _digest(questions) != asked["questions"]:
        raise Refusal("The checked questions changed. Review the measurement again.")
    rows: list[dict[str, Any]] = []
    stopped = ""

    def by_gemini(q: str) -> tuple[str, list[str]]:
        text, sources = free_llm.billed(lambda: gemini.research(FACT_SYSTEM, q), "the fact questions", "light")
        return text, [s.url for s in sources]

    def by_openai(q: str, model: str) -> tuple[str, list[str]]:
        with openai_tier.measuring():
            return openai_llm.searched(FACT_SYSTEM, q, model=model, max_tokens=FACT_ROOM)
    try:
        for question in questions:
            purse.between()
            row = {"id": question["id"], "question": question["question"], "source": question["source"],
                   "answers": {}, "cited": {}, "grade": {}, "no_answer": []}
            for who in ("gemini", *asked["models"]):
                try:
                    text, cited = (by_gemini(question["question"]) if who == "gemini" else
                                   by_openai(question["question"], who))
                except (LLMError, gemini.GeminiError) as e:
                    log.warning("%s gave no answer to fact question %s (%s).", who, question["id"], e)
                    text, cited = None, []
                    row["answers"][who] = f"no answer: {str(e)[:160]}"
                    row["no_answer"].append(who)
                else:
                    row["answers"][who] = text[:600]
                row["cited"][who] = cited[:8]   # Gemini's failed request is no wrong answer of Gemini's
                row["grade"][who] = NO_ANSWER if who == "gemini" and text is None else grade(question, text, cited)
            rows.append(row)
            _write(where / "rows.json", rows)
    except claude_compare.Spent as e:
        stopped = str(e)
    outcome = fact_outcome(rows)
    lines = [f"🔎 <b>Search answers: {len(rows)} questions with known answers</b>"]
    for who, got in outcome.items():
        lines += ["", f"<b>{html.escape('Gemini (Google Search)' if who == 'gemini' else who)}</b>: "
                      f"{got['correct']} correct, {got['wrong']} wrong, {got['unsupported']} unsupported"
                      + (f", and no answer to {got['no_answer']} more, left out for both" if got.get("no_answer")
                         else "") + (f": <b>{got['verdict'].upper()}</b>" if "verdict" in got else "")]
    if waiting:
        lines += ["", f"{waiting} question{'s' * (waiting != 1)} not asked: no person has checked "
                      f"{'them' if waiting != 1 else 'it'} against the source yet (checked_by)."]
    lines += ["", _search_price_note()]
    return _finish(where, lines, FACTS_MARK, rows, {"outcome": outcome, "not_checked": waiting,
                                                    "search_price": "unverified"}, stopped)


# ------------------------------------------------------------------ checker: a third look, dry
def _search_price_note() -> str:
    from .openai_llm import UNVERIFIED_SEARCH_TOKENS_HELD, UNVERIFIED_SEARCHES_HELD, UNVERIFIED_WEB_SEARCH_PRICE
    return SEARCH_PRICE_NOTE.format(price=UNVERIFIED_WEB_SEARCH_PRICE, searches=UNVERIFIED_SEARCHES_HELD,
                                    tokens=UNVERIFIED_SEARCH_TOKENS_HELD)


def stored_scripts(named: str, most: int) -> list[Path]:
    """The run folders whose script is checked: those named, else the newest in the output folder."""
    if named.strip():
        found = _folders(named)
    else:
        found = sorted((p for p in config.OUTPUT_DIR.glob("run_*") if p.is_dir()), reverse=True)
    return [p for p in found if (p / "script_metadata.json").is_file()][:most]


def _blocking(audits: list[dict[str, Any]]) -> list[str]:
    return [f"{a.get('claim')} ({a.get('verdict')}: {a.get('note')})" for a in audits
            if a.get("verdict") in ("contradicted", "unsupported")]


def _checker_inputs(runs: list[Path]) -> list[tuple[dict[str, Any], dict[str, Any] | None]]:
    from . import fact_sheet

    results = []
    for run in runs:
        try:
            payload = json.loads((run / "script_metadata.json").read_text(encoding="utf-8"))
            topic_id = str(payload.get("topic_id") or "")
            if topic_id and not re.fullmatch(r"[\w.-]+", topic_id):
                raise Refusal("A stored script has an invalid topic identifier.")
            results.append((payload, fact_sheet.load(topic_id) if topic_id else None))
        except (OSError, ValueError, AttributeError) as exc:
            raise Refusal("The script or its fact sheet cannot be read. Check the selected runs.") from exc
    return results


def run_checker(db: Any, asked: dict[str, Any], purse: claude_compare.Purse, where: Path) -> str:
    from . import openai_llm, trace_check
    from .llm import LLMError
    model = asked["models"][0]
    rows: list[dict[str, Any]] = []
    stopped = ""

    def by_openai(prompt: str) -> tuple[Any, str]:
        with openai_tier.measuring():
            return openai_llm.structured(trace_check.EVIDENCE_SYSTEM, prompt, trace_check.EvidenceReport,
                                         role="checker", effort="medium", max_tokens=CHECK_ROOM, model=model), model
    runs = [Path(p) for p in asked["runs"]]
    inputs = _checker_inputs(runs)
    if "scripts" in asked and _digest(inputs) != asked["scripts"]:
        raise Refusal("A selected script or its fact sheet changed. Review the measurement again.")
    try:
        for run, (payload, sheet) in zip(runs, inputs, strict=True):
            purse.between()
            row: dict[str, Any] = {"run": run.name, "topic": payload.get("topic_id")}
            if not sheet:
                rows.append({**row, "left_out": "its fact sheet is not here any more"})
                continue
            for who in ("in use", model):
                try:   # the same function, the same quotes, the same reading of the answer: only who answers differs
                    if who == "in use":
                        status, _, audits, summary = trace_check.evidence_check(payload, sheet)
                    else:
                        with trace_check.checked_by(by_openai):
                            status, _, audits, summary = trace_check.evidence_check(payload, sheet)
                except LLMError as e:
                    log.warning("The evidence check (%s) gave no verdict on %s (%s).", who, run.name, e)
                    row[who] = {"status": "no verdict", "why": str(e)[:200], "blocking": []}
                else:
                    row[who] = {"status": status, "by": str(summary)[:80].partition("]")[0].lstrip("["),
                                "blocking": _blocking(audits), "claims": len(audits)}
            row["same"] = row["in use"]["status"] == row[model]["status"]
            rows.append(row)
            _write(where / "rows.json", rows)
    except claude_compare.Spent as e:
        stopped = str(e)
    read = [r for r in rows if "same" in r]
    differ = [r for r in read if not r["same"]]
    missed = [r for r in differ if r["in use"]["status"] == "fail" and r[model]["status"] == "pass"]
    extra = [r for r in differ if r["in use"]["status"] == "pass" and r[model]["status"] == "fail"]
    lines = [f"🧪 <b>{html.escape(model)} as a third checker, dry</b>", "",
             f"{len(read)} stored script{'s' * (len(read) != 1)}: the same verdict on {len(read) - len(differ)}, "
             f"a different one on {len(differ)}.",
             f"Failed by the checker in use and passed by OpenAI: {len(missed)}",
             f"Passed by the checker in use and failed by OpenAI: {len(extra)}"]
    for r in differ[:8]:
        lines += ["", f"<b>{html.escape(r['run'])}</b>: in use {r['in use']['status']}, OpenAI {r[model]['status']}",
                  *(f"• {html.escape(c[:200])}" for c in (r[model]["blocking"] or r["in use"]["blocking"])[:3])]
    lines += ["", "No verdict of any run was changed: this only reads."]
    return _finish(where, lines, CHECKER_MARK, rows, {"differ": [r["run"] for r in differ]}, stopped)


# ------------------------------------------------------------------ the folder
def _finish(where: Path, lines: list[str], mark: str, rows: list[dict[str, Any]], more: dict[str, Any],
            stopped: str) -> str:
    lines = [*lines, "", "<b>The pass mark, fixed before the run</b>", html.escape(mark, quote=False)]
    if stopped:
        lines.append(f"⏹ It stopped early: {html.escape(stopped)}. This is what was finished.")
    said = "\n".join(lines)
    _write(where / "rows.json", rows)
    _write(where / "outcome.json", {"rule": mark, **more})
    _write(where / "summary.html", said)
    _write(where / "result.md", html.unescape(re.sub(r"</?b>", "**", said)) + "\n")
    return said


def latest(kind: str) -> str:
    if kind == "compare":
        with claude_compare.with_arms(claude_compare.openai_arms()):
            return claude_compare.latest()
    found = sorted(p for p in folder(kind).glob("*") if (p / "summary.html").is_file())
    if not found:
        return f"No such measurement was finished here yet. <code>/claude openai {kind}</code> starts one."
    return f"{(found[-1] / 'summary.html').read_text(encoding='utf-8')}\n\n<i>{found[-1].name}</i>"


# ------------------------------------------------------------------ the question, and the job
def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _agreement(db: Any, kind: str, work: dict[str, Any], limit: float) -> dict[str, Any]:
    """Bind the queue entry to the work, prices and ceiling shown before it started."""
    if kind == "compare":
        terms = claude_compare.comparison_terms(db)
        selection = {"ids": [t["id"] for t in work["topics"]]}
    else:
        selection = {k: v for k, v in work.items() if k != "confirmed"}
        marks = {"pictures": PICTURES_MARK, "facts": FACTS_MARK, "checker": CHECKER_MARK}
        terms = {"tier": openai_tier._terms(db), "rule": marks[kind],
                 "search": _search_price_note() if kind == "facts" else "",
                 "first": first_request(kind, work["models"])}
    return {"kind": kind, "work": _digest(selection), "terms": terms, "limit": limit}


def _question(db: Any, kind: str, asked: dict[str, Any], limit: float, what: str, mark: str, usd: float
              ) -> tuple[str, list[list[dict[str, str]]]]:
    from .telegram_state import initialize, put
    _room(db, min(limit, usd))
    token = secrets.token_urlsafe(6)
    initialize(db)
    put(db, ASKED, token, {"kind": kind, "asked": asked, "limit": limit, "until": time.time() + CONSENT_SECONDS,
                           "terms": _agreement(db, kind, asked, limit)})
    first = first_request(kind, asked["models"])
    return (f"⚖️ <b>{TITLES[kind]}?</b>\n\n{what}\n\nAt most <b>${usd:.2f}</b>: that is every request at what it is "
            f"held at before it is sent (up to ${first:.2f} each: its input, all the output it may use and the "
            "reasoning reserve). What a request then uses is billed, which is less. It stops before "
            f"${limit:.2f}, and OpenAI's monthly cap holds every request."
            + (f"\n\n{_search_price_note()}" if kind == "facts" else "")
            + "\n\n<b>The pass mark, fixed now:</b> "
            f"{html.escape(mark, quote=False)}\n\nNothing is switched on by it, and no run, topic or verdict changes. "
            "You can cancel it in Jobs.",
            [[{"text": f"✅ Start, at most ${limit:.2f}", "callback_data": f"{CONFIRM}:{kind}.{token}"}],
             [{"text": "✖ Not now", "callback_data": f"v2.openai:cancel {kind}.{token}"}]])


def screen(db: Any, args: str) -> tuple[str, list[list[dict[str, str]]]]:
    """What a measurement would ask and cost. No model is asked before its button."""
    kind, _, rest = args.strip().partition(" ")
    kind = kind.lower()
    if kind == "result":
        return latest(rest.strip().lower() or "compare"), []
    if kind == "compare":
        with claude_compare.with_arms(claude_compare.openai_arms()):
            return claude_compare.screen(db, rest)
    if kind == "pictures" and rest.strip().lower().startswith("draft"):
        _dev_bot()
        made = draft(_folders(rest.strip()[len("draft"):]))
        cases = len(json.loads(made.read_text(encoding="utf-8"))["cases"])
        return (f"📝 {cases} empty cases are in data/evals/openai_pictures/{made.name}. Choose each one's task, fix "
                f"its answer, and save the file as {SET}. No model was asked."), []
    _dev_only()
    if kind == "pictures":
        rest, typed = _limit(rest)
        folders = _folders(rest)
        if not folders:
            raise Refusal("Name the folders of the runs the pictures are from: /claude openai pictures FOLDER FOLDER")
        cases, left, digest = read_set(folders)
        if not cases:
            raise Refusal("No case can be asked: " + "; ".join(left[:4]))
        usd = estimate(kind, len(cases), models())
        limit = limit_for(kind, typed, usd, models())
        by_task = ", ".join(f"{sum(c['task'] == t for c in cases)} × {words}" for t, words in PICTURE_TASKS.items()
                            if any(c["task"] == t for c in cases))
        what = (f"{len(cases)} picture cases with a fixed answer ({by_task}), each asked of Gemini and of "
                f"{' and '.join(models())}." + (f" {len(left)} left out." if left else "")
                + f"\n\nThe fixed answers: {SET}, sha256 <code>{digest}</code>.")
        return _question(db, kind, {"folders": [str(p) for p in folders], "models": models(),
                                    "set_sha256": digest, "resolved": _pictures(cases)},
                         limit, what, PICTURES_MARK, usd)
    if kind == "facts":
        questions, waiting = load_questions()
        if not questions:
            raise Refusal(f"None of the {waiting} fact questions was checked against its source by a person yet: "
                          "open each source, correct the answer if needed, and write your name in checked_by "
                          f"({questions_file().name})")
        usd = estimate(kind, len(questions), models())
        limit = limit_for(kind, _limit(rest)[1], usd, models())
        what = (f"{len(questions)} fact questions with known answers, each through Gemini's Google Search and "
                f"through the web search of {' and '.join(models())}."
                + (f" {waiting} not checked yet." * bool(waiting)))
        return _question(db, kind, {"models": models(), "questions": _digest(questions)},
                         limit, what, FACTS_MARK, usd)
    if kind == "checker":
        rest, typed = _limit(rest)
        number, _, named = rest.partition(" ")
        count, named = (int(number), named) if number.isdecimal() else (SCRIPTS, rest)
        runs = stored_scripts(named, min(max(count, 1), MOST_SCRIPTS))
        if not runs:
            raise Refusal("No stored script was found (a run folder with script_metadata.json)")
        usd = estimate(kind, len(runs), [config.OPENAI_MODEL])
        limit = limit_for(kind, typed, usd, [config.OPENAI_MODEL])
        what = (f"The evidence check of {len(runs)} stored script{'s' * (len(runs) != 1)}, given once by the checker "
                f"in use and once by {config.OPENAI_MODEL}: " + ", ".join(p.name for p in runs[:6])
                + (" …" if len(runs) > 6 else ""))
        return _question(db, kind, {"runs": [str(p) for p in runs], "models": [config.OPENAI_MODEL],
                                    "scripts": _digest(_checker_inputs(runs))}, limit, what, CHECKER_MARK, usd)
    raise Refusal("Not understood. After /claude openai: compare, pictures, facts, checker or result")


def dismiss(db: Any, action: str) -> None:
    """Consume only the specific comparison or measurement the operator declined."""
    from .telegram_state import initialize, drop
    initialize(db)
    kind, dot, token = action.partition(".")
    drop(db, ASKED if dot else claude_compare.ASKED, token if dot else kind)


def answer(db: Any, command: str, args: str, start: Callable[..., Any] | None
           ) -> tuple[str, list[list[dict[str, str]]]] | None:
    """/claude openai <measurement>, its confirmation and its result. None: the job draws its own screen."""
    from .telegram_state import initialize, take
    if command != CONFIRM:
        return screen(db, args)
    if start is None:
        raise Refusal("The measurements run in the development bot only")
    kind, dot, token = args.strip().partition(".")
    if not dot:   # the comparison's own confirmation (claude_compare.screen)
        with claude_compare.with_arms(claude_compare.openai_arms()):
            topics, limit = claude_compare.confirmed(db, args.strip())
            terms = _agreement(db, "compare", {"topics": topics}, limit)
        start("compare", {"topics": topics, "confirmed": terms}, limit)
        return None
    _dev_only()
    initialize(db)
    asked = take(db, ASKED, token) if token else None
    now = time.time()
    if (not isinstance(asked, dict) or kind not in {"facts", "pictures", "checker"} or asked.get("kind") != kind
            or type(asked.get("until")) not in (float, int) or not now < asked["until"] <= now + CONSENT_SECONDS
            or not isinstance(asked.get("asked"), dict) or type(asked.get("limit")) not in (int, float)
            or asked.get("terms") != _agreement(db, kind, asked["asked"], asked["limit"])):
        raise Refusal(f"This confirmation was used or ran out; send /claude openai {kind} again")
    _affords_first(kind, float(asked["limit"]), asked["asked"]["models"])
    _room(db, first_request(kind, asked["asked"]["models"]))   # the cap must still leave its first request
    start(kind, {**asked["asked"], "confirmed": asked["terms"]}, float(asked["limit"]))
    return None


def job(coordinator: Any, db: Any, kind: str, asked: dict[str, Any], limit: float
        ) -> tuple[str, list[list[dict[str, str]]]]:
    """A measurement, on the job's own thread and in a context of its own."""
    if kind == "compare":
        chosen = claude_compare.openai_arms()
        with claude_compare.with_arms(chosen):
            claude_compare._allowed()
            topics = asked.get("topics")
            if (not isinstance(topics, claude_compare.ConfirmedTopics)
                    or asked.get("confirmed") != _agreement(db, kind, asked, limit)):
                raise Refusal("The comparison changed. Review its models and cost again.")
            topics = topics.recheck(db, limit)
        return claude_compare.job(coordinator, topics, limit, chosen)
    _dev_only()
    if not asked.get("confirmed") or asked["confirmed"] != _agreement(db, kind, asked, limit):
        raise Refusal("The measurement changed. Review its models and cost again.")
    return contextvars.copy_context().run(_job, db, kind, asked, limit)


class _Purse(claude_compare.Purse):
    """What one measurement has spent: the rows of its own run."""

    def __init__(self, db: Any, stamp: str, limit: float, first: float = 0.0):
        super().__init__(db, stamp, limit)
        self.like = f"eval_{stamp}_%"
        self.first = first

    def between(self) -> None:
        super().between()
        # The render that just went first may have consumed the remaining monthly balance.
        # Avoid paying the other provider for a comparison we cannot finish.
        self.before(self.first)
        if self.first and openai_tier.remaining(self.db) < self.first:
            raise claude_compare.Spent("OpenAI has too little left this month for another comparison.")


def _job(db: Any, kind: str, asked: dict[str, Any], limit: float) -> tuple[str, list[list[dict[str, str]]]]:
    from .run_cost import run_context
    _affords_first(kind, limit, asked["models"])   # before anything is asked or spent, Gemini included
    _room(db, first_request(kind, asked["models"]))
    if kind == "pictures":   # read once for the whole job: what is compared, recorded and asked is one reading
        cases, left, digest = read_set([Path(p) for p in asked["folders"]])
        if asked.get("set_sha256") not in (None, digest):
            raise Refusal(f"{SET} changed since you were asked: its fixed answers are not the ones the question "
                          "showed. Send /claude openai pictures again")
        resolved = _pictures(cases)
        if asked.get("resolved") != resolved:
            raise Refusal("The selected pictures changed. Review the measurement again.")
        asked = {**asked, READ_SET: (cases, left, digest)}
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    where = folder(kind) / stamp
    where.mkdir(parents=True)
    mark = {"pictures": PICTURES_MARK, "facts": FACTS_MARK, "checker": CHECKER_MARK}[kind]
    more = (f"The fixed answers: {SET}, sha256 {asked[READ_SET][2]}\n" if kind == "pictures" else
            f"{_search_price_note()}\n" if kind == "facts" else "")
    _write(where / "pass_mark.md", f"# The pass mark, fixed before the run ({stamp})\n\n{mark}\n\n"
           f"Models: {', '.join(asked.get('models') or [])}\n{more}")   # before the first request
    purse = _Purse(db, stamp, limit, first_request(kind, asked["models"]))
    run = {"pictures": run_pictures, "facts": run_facts, "checker": run_checker}[kind]
    try:
        # only OpenAI's own requests are a measurement's (openai_tier.measuring, where each is asked): the checker
        # in use and Gemini answer as they do in a run
        with run_context(f"eval_{stamp}_{kind}"), purse.watched():
            return run(db, asked, purse, where), []
    except JobCancelled:
        (where / "cancelled.txt").write_text("cancelled by the operator\n", encoding="utf-8", newline="\n")
        raise
