"""Stability, regenerate (production 2026-12-18): "Make a new version" of an approved run failed with "Caption plus
image credits exceeds Instagram's 2,200 characters". The writer revises the previous run's payload, whose caption
carries the render's credit block (N per-photo lines and the adapted notice); the script stage handed those lines
back with the new copy (credits.restore_attribution) and then added its own credit line beside them, so a 2,016
character caption came back at 2,319. The caption's credits are the pipeline's own: one block, as a first draft has.
No model, no network: the writer and the fact checks are faked; the credit functions are the real ones."""

import json
from types import SimpleNamespace

import main
from src import credits

N = 7
LICENSE = {"license": "CC BY 3.0", "attribution_required": True,
           "license_url": "https://creativecommons.org/licenses/by/3.0/"}


def _images():
    return [{**LICENSE, "file": f"{i + 1:02d}_commons.jpg", "artist": f"Photographer Number {i + 1}",
             "title": f"File:A long descriptive archive title of photograph number {i + 1}.jpg",
             "source_url": f"https://commons.wikimedia.org/wiki/File:Archive_photograph_{i + 1}.jpg"}
            for i in range(N)]


def _rendered_caption(copy: str, images) -> str:
    """The caption as the previous run's render left it: the copy, then its credit block (credits.required_credits)."""
    block = [credits.asset_attribution(r) for r in images] + [credits.ADAPTED_NOTICE]
    return copy + "\n\n" + "\n".join(block)


def _coordinator(db, previous, tid):
    class Writer:
        """The real hold/restore of generate_script around a writer that keeps the copy it was given."""
        progress = None

        def generate_script(self, topic, revision_notes="", previous=None):
            held_payload, held = credits.hold_attribution(previous)
            assert not any(credits.is_attribution_line(x) for x in held_payload["caption"].splitlines())
            return credits.restore_attribution(dict(held_payload), held)

        def verify_claims(self, p, topic=None, allow_unreviewed_curated=False):
            return True, p, "PASSED"

        def _load_curated(self, topic_id):
            return None
    db.create_run("run_regen", tid)
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.script_engine = db, Writer()
    c._check_cancel = lambda run_id: None
    c.telegram_bot = SimpleNamespace(update_progress_card=lambda *a, **k: None)
    return c


def test_a_regenerated_caption_carries_one_credit_block(db, tmp_path, curated_payload, monkeypatch):
    tid = db.list_all_topics()[0]["id"]
    images = _images()
    (tmp_path / "assets" / tid).mkdir(parents=True)
    for r in images:
        (tmp_path / "assets" / tid / r["file"]).write_bytes(b"jpg")
    (tmp_path / "assets" / tid / "credits.json").write_text(json.dumps({"reviewed": True, "images": images}),
                                                            encoding="utf-8")
    monkeypatch.setattr(main, "ASSETS_DIR", tmp_path / "assets")
    copy = curated_payload["caption"].rstrip()
    while len(_rendered_caption(copy, images)) < 1950:   # production's original: 2,016 characters with its credits
        copy += " More verified caption copy."
    original = _rendered_caption(copy, images)
    assert len(original) <= 2200
    previous = {**curated_payload, "caption": original}
    c = _coordinator(db, previous, tid)

    out = c._write_and_check_script({"id": tid, "title": "T"}, "run_regen", tmp_path, dry_run=True,
                                    initial_payload=previous, initial_notes="The human reviewer sent it back.")

    lines = out["caption"].splitlines()
    held = [x for x in lines if credits.is_attribution_line(x)]
    assert out["guardrail_passed"] and len(out["caption"]) <= 2200
    assert held == [credits.caption_credit_line({"images": images})]    # the pipeline's one line, as a first draft
    # the render then writes the credit block the video needs: N photo lines and the notice, each once
    run = tmp_path / "run_regen"
    run.mkdir()
    ledger = run / "ledger.json"
    ledger.write_text(json.dumps({"assets": images}), encoding="utf-8")
    rendered = credits.add_provenance_attributions(dict(out), ledger)["caption"]
    block = [x for x in rendered.splitlines() if credits.is_attribution_line(x)]
    photo_lines = [credits.asset_attribution(r) for r in images]
    assert [x for x in block if x in photo_lines] == photo_lines                 # N lines, once each, in order
    assert block.count(credits.ADAPTED_NOTICE) == 1
    assert len(rendered) <= 2200 and abs(len(rendered) - len(original)) < 200    # the original's length class


def test_only_credit_shaped_lines_leave_the_caption(db, tmp_path, curated_payload, monkeypatch):
    """A writer's line that merely opens with a credit emoji is copy, kept; a credit line is the pipeline's."""
    tid = db.list_all_topics()[0]["id"]
    monkeypatch.setattr(main, "ASSETS_DIR", tmp_path / "assets")   # no credits.json: no credit line is added
    drums = "🎵 Sound on for the drums."
    credit = credits.asset_attribution(_images()[0])
    previous = {**curated_payload, "caption": curated_payload["caption"].rstrip() + f"\n\n{drums}\n\n{credit}"}
    out = _coordinator(db, previous, tid)._write_and_check_script(
        {"id": tid, "title": "T"}, "run_regen", tmp_path, dry_run=True, initial_payload=previous,
        initial_notes="The human reviewer sent it back.")
    assert drums in out["caption"].splitlines() and credit not in out["caption"]
    assert credits.is_credit_line(credit) and not credits.is_credit_line(drums)
