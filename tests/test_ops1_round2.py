"""ops1 round 2 (REVIEW-ops1 findings 1-6).

1. A typed /posts retry N took the first non-Reel booking that was failed, unknown or posting, in due order: while the
   Stories were being uploaded, a carousel of the same episode that really failed was never retried (RETRY_BUSY).
   Failed or unknown first; a booking being posted only when nothing else is.
2. The Posting header left a 'posting' booking out ("nothing waiting to post") while the dashboard counted it.
3. With CALLOUTS_ENABLED off, photo labels are neither checked nor drawn, yet a curated payload's or an inherited
   parent Reel's labels stayed in the payload, where figure_gate.signed_texts read them as signed copy. Off, they are
   dropped where payloads are made (ScriptEngine._finalize) and where a documentary inherits them.
4. The start-notice logs name the exception's type; test_count --write refuses a partial collection; check_lock holds
   a version locked from two sources per source (its marker and hashes).
"""
import json
import logging
import tomllib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

import main
from scripts import check_lock
from src import config, figure_gate
from src import script_engine as se
from src.control import dashboard_text_and_buttons, make_command_handler
from src.posting_view import episode_by_number, posting_panel

# 1-2. Retry routing and the Posting header ---------------------------------------------------------------------------

def _run(db, tmp_path, run_id="ops1r2"):
    db.create_run(run_id, db.list_all_topics()[0]["id"])
    db.update_run(run_id, "published", master_video_path=tmp_path / "m.mp4", script_payload={"title": "Kailasa"})
    return run_id


def _book(db, run_id, kind, status, minutes, tmp_path):
    frame = tmp_path / f"{run_id}_{kind}_01.jpg"
    frame.write_bytes(b"x")
    post = db.add_scheduled_post(run_id, kind, (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat(), [str(frame)])
    detail = ({"claim": {"at": "x", "retry": False}} if status == "posting"
              else {"platforms": {"instagram": "failed"}, "failed": {"instagram": "failed"}})
    db.update_scheduled_post(post, status, detail=detail if status != "pending" else {})
    return post


def _typed_retry(db, run_id):
    asked = []
    h = make_command_handler(db, lambda: None, lambda: "",
                             run_actions={"retrypost": lambda post_id: asked.append(post_id) or "retried"})
    number = next(str(n) for n in range(1, 10) if episode_by_number(db, str(n)) == run_id)
    text, buttons = h("postsdo", f"retry {number}")   # QF-167: it asks first, naming the booking it retries
    yes = next((b["callback_data"] for row in buttons for b in row
                if b["callback_data"].startswith("retrypost:")), None)
    if yes:
        h(*yes.split(":", 1))
    return asked, text


def test_a_typed_retry_takes_the_failed_carousel_not_the_stories_being_posted(db, tmp_path):
    run_id = _run(db, tmp_path)
    _book(db, run_id, "story", "posting", -5, tmp_path)               # due first, being uploaded
    carousel = _book(db, run_id, "carousel", "failed", 5, tmp_path)
    asked, _ = _typed_retry(db, run_id)
    assert asked == [carousel]


def test_a_typed_retry_with_only_a_booking_being_posted_still_reaches_it(db, tmp_path):
    """The fallback reaches that booking: its question says it is being posted, and offers nothing (QF-167)."""
    run_id = _run(db, tmp_path)
    _book(db, run_id, "carousel", "posting", -5, tmp_path)
    asked, text = _typed_retry(db, run_id)
    assert asked == [] and "Retry Carousel" in text and "being posted or retried now" in text


def test_the_posting_header_and_the_dashboard_agree_during_an_upload(db, tmp_path):
    run_id = _run(db, tmp_path)
    _book(db, run_id, "carousel", "posting", -5, tmp_path)
    dash, _ = dashboard_text_and_buttons(db, assets_dir=tmp_path)
    dash_line = next(ln for ln in dash.splitlines() if ln.startswith("🗓 Posting:"))
    header = posting_panel(db)[0].splitlines()[1]
    for line in (dash_line, header):
        assert "1 carousel" in line and "nothing waiting" not in line, line
    assert dash_line.split("still to post:", 1)[1] == header.split("still to post:", 1)[1]


# 3. Photo labels while callouts are off ------------------------------------------------------------------------------

LABELS = ["quartz lintel 9,000 ft", "basalt sill 40 tons"]   # figures no curated copy says


def _signed(payload):
    return " ".join(figure_gate.signed_texts(payload))


@pytest.mark.parametrize("enabled", [False, True])
def test_a_curated_payload_keeps_photo_labels_only_while_callouts_are_on(monkeypatch, curated_payload, enabled):
    monkeypatch.setattr(config, "CALLOUTS_ENABLED", enabled)
    assert "photo_labels" in figure_gate.SIGNED_COPY_KEYS
    pkg = se.ScriptPackage.model_validate({**curated_payload, "photo_labels": LABELS})
    payload = se.ScriptEngine._finalize(pkg, {"id": "ops1_topic", "location": {}}, origin="curated")
    assert payload["photo_labels"] == (LABELS if enabled else None)
    assert all((label in _signed(payload)) is enabled for label in LABELS)


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("source", ["parent", "curated"])
def test_a_documentary_inherits_photo_labels_only_while_callouts_are_on(db, tmp_path, monkeypatch, enabled, source):
    monkeypatch.setattr(config, "CALLOUTS_ENABLED", enabled)
    monkeypatch.setattr(main, "CURATED_SCRIPTS_DIR", tmp_path)
    graphics = {"photo_labels": LABELS, "scale_fact": {"value": 85, "unit": "m", "comparison": "a 25-storey tower"}}
    parent = None
    if source == "parent":
        parent = _run(db, tmp_path, "ops1parent")
        db.update_run(parent, "published", script_payload={"title": "Kailasa", **graphics})
    else:
        (tmp_path / "ops1_topic.json").write_text(json.dumps(graphics), encoding="utf-8")
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db = db
    payload = {"title": "A documentary"}
    c._inherit_graphics_data("ops1_topic", parent, payload)
    assert payload["scale_fact"] == graphics["scale_fact"]                 # the other graphics inherit as before
    assert ("photo_labels" in payload) is enabled
    assert all((label in _signed(payload)) is enabled for label in LABELS)


# 4. Small fixes ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("exc, kind", [(KeyError("key"), "KeyError"), (ValueError(), "ValueError")])
def test_the_start_notice_logs_name_the_exception_type(db, monkeypatch, caplog, exc, kind):
    def notify(*a, **k):
        raise exc
    monkeypatch.setattr(config, "VOICE_REQUIRE_LICENSED", False)
    monkeypatch.setattr(config, "ELEVENLABS_API_KEY", "sk_test_dummy")
    monkeypatch.setattr(config, "ELEVENLABS_VOICE_ID", "pNInz6obpgDQGcFmaJgB")
    with caplog.at_level(logging.WARNING):
        main.say_voice_gate(db, SimpleNamespace(notify=notify), False)
        main.say_narrator_identity(db, SimpleNamespace(notify=notify))
    lines = [r.getMessage() for r in caplog.records if "state was not said" in r.getMessage()]
    assert len(lines) == 2 and all(kind in ln for ln in lines), lines


@pytest.mark.parametrize("tail, refused", [("5 tests collected, 2 errors in 1.0s", True),
                                           ("1 test collected, 1 error in 0.5s", True),
                                           ("5 tests collected in 1.0s", False)])
def test_the_count_write_refuses_a_partial_collection(tmp_path, monkeypatch, capsys, tail, refused):
    from scripts import test_count as tc
    readme = tmp_path / "README.md"
    readme.write_text("x <!-- test-count -->1,203<!-- /test-count --> tests", encoding="utf-8")
    monkeypatch.setattr(tc, "README", readme)
    out = tmp_path / "collected.txt"
    out.write_text("tests/test_a.py::test_one\n\n" + tail + "\n", encoding="utf-8")
    assert tc.main(["--write", str(out)]) == (1 if refused else 0)
    assert ("1,203" in readme.read_text(encoding="utf-8")) is refused
    if refused:
        assert "partial" in capsys.readouterr().out


H = {k: "sha256:" + c * 64 for k, c in (("lib", "a"), ("cpu", "b"), ("pypi", "c"))}
CPU = "https://download.example.invalid/whl/cpu"
TWO_SOURCES = f'''
version = 1
requires-python = ">=3.11"

[[package]]
name = "demo"
version = "0.1.0"
source = {{ virtual = "." }}
dependencies = [
    {{ name = "num", version = "2.0", source = {{ registry = "{CPU}" }}, marker = "sys_platform == 'linux'" }},
    {{ name = "num", version = "2.0", source = {{ registry = "https://pypi.org/simple" }}, marker = "sys_platform != 'linux'" }},
    {{ name = "lib" }},
]

[[package]]
name = "lib"
version = "1.0"
source = {{ registry = "https://pypi.org/simple" }}
wheels = [{{ url = "https://example.invalid/lib-1.0-py3-none-any.whl", hash = "{H['lib']}" }}]

[[package]]
name = "num"
version = "2.0"
source = {{ registry = "{CPU}" }}
wheels = [{{ url = "{CPU}/num-2.0-cp311-linux.whl", hash = "{H['cpu']}" }}]

[[package]]
name = "num"
version = "2.0"
source = {{ registry = "https://pypi.org/simple" }}
wheels = [{{ url = "https://example.invalid/num-2.0-py3-none-any.whl", hash = "{H['pypi']}" }}]
'''
LOCK_LINES = {
    "lib": f"lib==1.0 \\\n    --hash={H['lib']}\n",
    "cpu": f"num==2.0 ; sys_platform == 'linux' \\\n    --hash={H['cpu']}\n",
    "pypi": f"num==2.0 ; sys_platform != 'linux' \\\n    --hash={H['pypi']}\n",
    "pypi_other_marker": f"num==2.0 ; sys_platform == 'darwin' \\\n    --hash={H['pypi']}\n",
}


def _lock_root(tmp_path, keep):
    (tmp_path / "uv.lock").write_text(TWO_SOURCES, encoding="utf-8", newline="\n")
    (tmp_path / "requirements.txt").write_text("lib==1.0\n", encoding="utf-8", newline="\n")
    (tmp_path / "requirements.lock").write_text("".join(LOCK_LINES[k] for k in keep), encoding="utf-8", newline="\n")
    return tmp_path


def test_a_version_from_two_sources_with_both_lines_passes(tmp_path):
    assert tomllib.loads(TWO_SOURCES)
    assert check_lock.lock_problems(_lock_root(tmp_path, ("lib", "cpu", "pypi"))) == []


@pytest.mark.parametrize("keep", [("lib", "cpu"), ("lib", "pypi"), ("lib", "cpu", "pypi_other_marker")])
def test_a_version_from_two_sources_missing_one_line_is_a_disagreement(tmp_path, keep):
    problems = check_lock.lock_problems(_lock_root(tmp_path, keep))
    assert any("num==2.0 from two sources" in p for p in problems), problems
