"""What another program prints is read as UTF-8, and an unreadable byte costs one character, not the whole output.

On Windows `text=True` alone reads in the machine's code page (cp1252 on the workstation and on production): one byte
it has no letter for kills subprocess's reader thread, and stdout comes back None with exit code 0. The photo fetch
then counted no downloads and dropped its summary."""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from src import asset_pipeline
from src.commons import DOWNLOADS_LINE

ROOT = Path(__file__).resolve().parent.parent


def _unread(source: str) -> list[int]:
    """Lines that start a program and read its text without naming the encoding (whoami answers in the console's)."""
    lines = []
    for call in ast.walk(ast.parse(source)):
        if not isinstance(call, ast.Call) or ast.unparse(call.func).split(".")[-1] not in {
                "run", "Popen", "check_output"}:
            continue
        words = {k.arg: ast.unparse(k.value) for k in call.keywords}
        text = "True" in (words.get("text"), words.get("universal_newlines"))
        if text and not {"encoding", "errors"} <= words.keys() and "whoami" not in ast.unparse(call):
            lines.append(call.lineno)
    return lines


def test_every_program_read_as_text_names_its_encoding():
    files = [ROOT / "main.py", *sorted((ROOT / "src").rglob("*.py"))]
    found = {f.relative_to(ROOT).as_posix(): got for f in files if (got := _unread(f.read_text(encoding="utf-8")))}
    assert not found, f'add encoding="utf-8", errors="replace": {found}'


def test_the_check_sees_a_call_without_one():
    assert _unread("import subprocess\nsubprocess.run(['x'], text=True)") == [2]
    assert _unread("import subprocess\nsubprocess.run(['x'], text=True, encoding='utf-8', errors='replace')") == []


def test_the_photo_fetch_keeps_its_count_past_an_unreadable_letter(monkeypatch, tmp_path):
    real = subprocess.run
    child = ("import sys; sys.stdout.buffer.write('Ï 伏\\n'.encode('utf-8') + b'\\x8f\\n'"
             f" + b'{DOWNLOADS_LINE}7\\n')")
    seen = {}

    def fetch(cmd, **kwargs):
        seen.update(kwargs)
        return real([sys.executable, "-c", child], **kwargs)
    monkeypatch.setattr(asset_pipeline, "subprocess",
                        SimpleNamespace(run=fetch, TimeoutExpired=subprocess.TimeoutExpired))
    monkeypatch.setattr(asset_pipeline, "rate_limit_hold", lambda: None)
    assert asset_pipeline._fetch("a_topic", tmp_path) is True
    assert asset_pipeline._downloads_made == 7
    assert (seen["encoding"], seen["errors"]) == ("utf-8", "replace")
