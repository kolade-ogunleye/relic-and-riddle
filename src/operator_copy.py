"""
src/operator_copy.py
====================
What the operator corrected with ✏️ Edit text stays corrected in a new version (rc93; production, 25 December 2026:
Regenerate for the pictures brought back a caption the operator had put right). A new version that keeps the script is
made from the script stage's own copy, written before the review, so the corrections are recorded beside the run
(`operator-copy:<run>`) and put into it. A script written again may lose them: the review card then says so.
"""
from __future__ import annotations

import json
from typing import Any

from .credits import keep_attribution, without_credit_lines

KEY = "operator-copy:"      # setting: {"kept": {field: the operator's words}, "lost": {field: why}}
REWRITTEN = "the text was written again"
REFUSED = "the fact check refused it beside the kept script"


def _record(db: Any, run_id: str) -> dict[str, dict[str, str]]:
    return json.loads(db.get_setting(KEY + run_id) or '{"kept": {}, "lost": {}}')


def _save(db: Any, run_id: str, record: dict[str, dict[str, str]]) -> None:
    db.set_setting(KEY + run_id, json.dumps(record))


def edited(db: Any, run_id: str, changes: dict[str, str]) -> None:
    """Records an Edit text that was accepted: {field: its new text}. Credit lines are the pipeline's, not theirs."""
    record = _record(db, run_id)
    for field, text in changes.items():
        record["kept"][field] = without_credit_lines(text)
        record["lost"].pop(field, None)
    _save(db, run_id, record)


def carry(db: Any, from_run: str | None, run_id: str) -> None:
    """The corrections of the run a new version replaces are the new version's too, once."""
    if from_run and db.get_setting(KEY + run_id) is None and (kept := _record(db, from_run)["kept"]):
        _save(db, run_id, {"kept": kept, "lost": {}})


def _stands(words: str, text: Any) -> bool:
    """Whether the whole field is the operator's, credit lines aside: words they took out are a correction too."""
    return without_credit_lines(words).split() == without_credit_lines(str(text or "")).split()


def put_in(db: Any, run_id: str, script: dict[str, Any]) -> dict[str, Any]:
    """`script` with the operator's words in place of its own; the same object when it has them all."""
    new = {f: keep_attribution(script.get(f) or "", words)
           for f, words in _record(db, run_id)["kept"].items() if not _stands(words, script.get(f))}
    return {**script, **new} if new else script


def lose(db: Any, run_id: str, script: dict[str, Any], why: str = REWRITTEN) -> str:
    """The review card's line about the corrections `script` does not have ("" when it has them all). They are not
    carried on to a later version either: they belong to words that are gone."""
    record = _record(db, run_id)
    for field in [f for f, words in record["kept"].items() if not _stands(words, script.get(f))]:
        record["lost"][field] = why
        del record["kept"][field]
        _save(db, run_id, record)
    return " ".join(f"✏️ Your corrected {field.replace('_', ' ')} was not kept: {reason}. Please check it."
                    for field, reason in record["lost"].items())
