"""Decommission 2026-12-08 (row 3): still_vision looked at every Story frame, slide and cover again on every repair
pass (3-4 calls a pass) though the stills had not changed. It looks once per still set, by content: a repair pass
over unchanged stills reuses the findings, a changed still is looked at again, and the findings stay information."""
from PIL import Image

from src import config, still_vision


def _frames(tmp_path, n=3):
    paths = []
    for i in range(n):
        p = tmp_path / f"story_0{i + 1}.jpg"
        Image.new("RGB", (108, 192), (40 + 30 * i, 50, 60)).save(p)
        paths.append(p)
    return paths


def _model(monkeypatch, fail_first=False):
    calls = []

    def structured(system, content, schema, **kw):
        calls.append(content[0]["text"])
        if fail_first and len(calls) == 1:
            raise RuntimeError("quota")
        return schema(problems=["text_over_subject"], reason="The title sits across the dome.")
    monkeypatch.setattr(config, "STILL_VISION_CHECK", True)
    monkeypatch.setattr("src.free_llm.claude_engine", lambda: False)
    monkeypatch.setattr("src.free_llm.structured", structured)
    return calls


def test_a_repair_pass_over_unchanged_stills_reuses_the_findings(tmp_path, monkeypatch):
    calls = _model(monkeypatch)
    frames = _frames(tmp_path)
    copies = ["one", "two", "three"]
    first = still_vision.findings(frames, "Story frame", copies, "story_frame_look", "card")
    assert len(calls) == 3
    again = still_vision.findings(frames, "Story frame", copies, "story_frame_look", "card")
    assert len(calls) == 3 and again == first
    assert [i["severity"] for i in again] == ["info"] * 3          # information, as before


def test_a_changed_still_or_other_words_are_looked_at_again(tmp_path, monkeypatch):
    calls = _model(monkeypatch)
    frames = _frames(tmp_path)
    still_vision.findings(frames, "Story frame", ["one", "two", "three"], "story_frame_look", "card")
    Image.new("RGB", (108, 192), (200, 10, 10)).save(frames[1])     # redrawn: new bytes
    still_vision.findings(frames, "Story frame", ["one", "two", "three"], "story_frame_look", "card")
    assert len(calls) == 4
    still_vision.findings(frames[:1], "Story frame", ["new words"], "story_frame_look", "card")
    assert len(calls) == 5


def test_a_look_that_could_not_run_is_tried_again(tmp_path, monkeypatch):
    calls = _model(monkeypatch, fail_first=True)
    frame = _frames(tmp_path, 1)[0]
    assert still_vision.look(frame, "Story frame", "x") == ([], "check unavailable")
    assert still_vision.look(frame, "Story frame", "x") == (["text_over_subject"], "The title sits across the dome.")
    assert still_vision.look(frame, "Story frame", "x") == (["text_over_subject"], "The title sits across the dome.")
    assert len(calls) == 2


def test_another_engine_looks_again(tmp_path, monkeypatch):
    """Review of rc-decom1 (F6): a switch between Claude and the free engine inside a long-running process reused the
    other engine's verdict for an unchanged still."""
    calls = _model(monkeypatch)
    claude_calls = []

    def claude_call(system, content, schema, **kw):
        claude_calls.append(content[0]["text"])
        return schema(problems=["none"], reason="")
    monkeypatch.setattr(still_vision, "structured_call", claude_call)
    frame = _frames(tmp_path, 1)[0]
    assert still_vision.look(frame, "Story frame", "x")[0] == ["text_over_subject"]   # the free engine
    monkeypatch.setattr("src.free_llm.claude_engine", lambda: True)
    assert still_vision.look(frame, "Story frame", "x") == ([], "")                 # Claude looks for itself
    assert still_vision.look(frame, "Story frame", "x") == ([], "")
    assert len(calls) == 1 and len(claude_calls) == 1
