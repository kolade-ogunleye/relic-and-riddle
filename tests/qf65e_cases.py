"""QF-65e: the one fixture builder that tests/test_qf65e_compliance.py and
docs/reviews/quality-fixes-2026-11/QF-65e/measure.py share, so the two cannot build their cases differently.

An older run as the pipeline leaves it (as in QF-65d): a master whose scenes are a parallax clip of one pool photo and
our own map graphic, its composition manifest and provenance.json written by the real writers
(src/lineage.record_derived, src/credits.generate_provenance_ledger), then its parallax/ folder deleted, and Story
frames or carousel slides with no still record. Such a post goes to Facebook only when provenance.json verifies the
gone clip, so each case below reaches the ledger's rights decision (src/ai_label.ledger_rights).

The photo's credit decides the ledger's own rights_status (credits.rights_evidence_ok at render time): a public-domain
photo with no worldwide basis, or a CC BY photo with no licence link, is recorded "unverified". A case may then edit
the written ledger (a missing or unknown rights_status). Nothing here reads the network: requests are recorded.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64
BY4 = "https://creativecommons.org/licenses/by/4.0"


def _credit(**over: Any) -> dict[str, Any]:
    return {"file": "01_commons.jpg", "title": "File:Stone hall.jpg", "artist": "A. Photographer",
            "license": "CC BY 4.0", "license_url": BY4,
            "source_url": "https://commons.wikimedia.org/wiki/File:Stone_hall.jpg", "attribution_required": True,
            **over}


def _public_domain(title: str, artist: str, page: str) -> dict[str, Any]:
    # as the real NASA and Madrid Skylitzes records: public domain, a Commons page, no licence link, no worldwide basis
    return {"file": "01_commons.jpg", "title": title, "artist": artist, "license": "Public domain",
            "source_url": page, "attribution_required": False}


def _drop_status(asset: dict[str, Any]) -> None:
    asset.pop("rights_status", None)


def _unknown_status(asset: dict[str, Any]) -> None:
    asset["rights_status"] = "pending"


def _own_work_flag(source: str) -> Callable[[dict[str, Any]], None]:
    # an own_work flag with no source page: the flag never stands in for the source URL (review round 2, F1)
    def edit(asset: dict[str, Any]) -> None:
        asset.update(own_work=True, source_url=source)
    return edit


def _verified_without_source(asset: dict[str, Any]) -> None:
    # "verified" with no source URL: held, as QF-65d's base held a licence record without one
    asset.update(rights_status="verified", source_url="")


# case -> the photo's credit, an edit of the clip's ledger entry, what the post must do ("pass": sent to Facebook,
# "hold": kept off it) and the decision ledger_rights must record for the clip.
CASES: dict[str, dict[str, Any]] = {
    "nasa_pd_with_source_url": {
        "credit": _public_domain("File:ISS view of the structure.jpg", "NASA",
                                 "https://commons.wikimedia.org/wiki/File:ISS_view_of_the_structure.jpg"),
        "expect": "pass", "decision": "passed_with_licence_record"},
    "skylitzes_pd_with_source_url": {
        "credit": _public_domain("File:Greek fire, Madrid Skylitzes.jpg", "Unknown",
                                 "https://commons.wikimedia.org/wiki/File:Greekfire-madridskylitzes1.jpg"),
        "expect": "pass", "decision": "passed_with_licence_record"},
    "cc_by_complete_unverified": {   # no licence link: unverified at render, complete for the ruling
        "credit": _credit(license_url=None), "expect": "pass", "decision": "passed_with_licence_record"},
    "unverified_missing_license": {
        "credit": _credit(license="", license_url=None), "expect": "hold", "decision": "held"},
    "unverified_disallowed_license": {
        "credit": _credit(license="CC BY-NC 4.0", license_url="https://creativecommons.org/licenses/by-nc/4.0"),
        "expect": "hold", "decision": "held"},
    "unverified_missing_source_url": {
        "credit": _credit(source_url="", license_url=None), "expect": "hold", "decision": "held"},
    "unverified_blocked_source": {   # an excluded source (src/source_policy.BLOCKED_SOURCES), whatever its licence says
        "credit": _credit(source_url="https://www.davidrumsey.com/luna/servlet/detail/RUMSEY~8~1~1~1"),
        "expect": "hold", "decision": "held"},
    "unverified_cc_by_missing_artist": {
        "credit": _credit(artist="", license_url=None), "expect": "hold", "decision": "held"},
    "missing_rights_status": {
        "credit": _credit(), "edit": _drop_status, "expect": "hold", "decision": "held"},
    "unrecognised_rights_status": {
        "credit": _credit(), "edit": _unknown_status, "expect": "hold", "decision": "held"},
    "verified_complete_control": {
        "credit": _credit(), "expect": "pass", "decision": "verified"},
    "unverified_own_work_flag_without_source": {
        "credit": _credit(license_url=None), "edit": _own_work_flag(""), "expect": "hold", "decision": "held"},
    "unverified_own_work_flag_with_junk_source": {
        "credit": _credit(license_url=None), "edit": _own_work_flag("see note"), "expect": "hold", "decision": "held"},
    "verified_without_source_url": {
        "credit": _credit(), "edit": _verified_without_source, "expect": "hold", "decision": "held"},
}

# Item 2 (belt and braces): a gone clip recorded under parallax/ but made from a motion anchor frame (src/motion.py
# names it <name>_anchor.png) is an AI motion clip whatever its path says; no rights decision is reached.
GUARD_CASES: dict[str, dict[str, Any]] = {
    "anchor_frame_under_parallax": {"credit": _credit(), "anchor": True, "expect": "hold", "decision": "",
                                    "reason_has": "AI motion clip"},
}


def spec_of(case: str) -> dict[str, Any]:
    return CASES.get(case) or GUARD_CASES[case]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_run(work: Path, case: str, set_attr: Callable[[Any, str, Any], None] = setattr) -> Path:
    """The case's older run under `work` (output/run_x, its pool in assets/topic). `set_attr` points
    config.ASSETS_DIR at the pool (a test passes monkeypatch.setattr)."""
    from src import config
    from src.credits import generate_provenance_ledger
    from src.lineage import record_derived, record_graphic
    spec = spec_of(case)
    set_attr(config, "ASSETS_DIR", work / "assets")
    pool = work / "assets" / "topic"
    pool.mkdir(parents=True)
    photo = pool / "01_commons.jpg"
    photo.write_bytes(FAKE_JPEG + b"a stone hall")
    (pool / "credits.json").write_text(json.dumps({"images": [spec["credit"]]}), encoding="utf-8")
    run = (work / "output" / "run_x").resolve()
    (run / "parallax").mkdir(parents=True)
    (run / "graphics").mkdir()
    clip = run / "parallax" / "scene_01.mp4"
    clip.write_bytes(b"parallax clip of the hall")
    made_from = [photo]
    if spec.get("anchor"):   # the frame an AI motion clip is made from, kept outside motion/
        anchor = run / "frames" / "scene_01_anchor.png"
        anchor.parent.mkdir()
        anchor.write_bytes(FAKE_JPEG + b"anchor frame")
        record_derived(anchor, [photo], "motion_anchor_frame")
        made_from = [anchor]
    record_derived(clip, made_from, "parallax", {"preset": "push"})
    generator = work / "graphics_generator.py"
    generator.write_text("# our own map\n", encoding="utf-8")
    graphic = run / "graphics" / "graphic_map.mp4"
    graphic.write_bytes(b"our own map")
    record_graphic(graphic, generator, {"kind": "map"})
    master = run / "topic_master.mp4"
    master.write_bytes(b"the master video")
    master.with_suffix(".composition.json").write_text(json.dumps(
        {"master_sha256": _sha(master), "scenes": {str(s): _sha(s) for s in (clip, graphic)}}), encoding="utf-8")
    generate_provenance_ledger(run, {"id": "topic"}, {}, master, media_items=[clip, graphic])
    if spec.get("edit"):
        ledger = json.loads((run / "provenance.json").read_text(encoding="utf-8"))
        spec["edit"](next(a for a in ledger["assets"] if a.get("file") == "scene_01.mp4"))
        (run / "provenance.json").write_text(json.dumps(ledger), encoding="utf-8")
    shutil.rmtree(run / "parallax")   # an older run's intermediate clips, pruned (src/retention.py)
    return run


def stills(run: Path, kind: str) -> list[str]:
    """Two stills with no record (no still_layout.json), as a run made before still records has them."""
    folder = run / ("stories" if kind == "story" else "carousel")
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for i in (1, 2):
        p = folder / (f"story_{i:02d}.jpg" if kind == "story" else f"carousel_slide_{i:02d}.jpg")
        p.write_bytes(FAKE_JPEG + p.name.encode())
        out.append(str(p))
    return out


class _Resp:
    status_code = 200
    ok = True
    text = ""

    def __init__(self, data: dict[str, Any]):
        self._data = data

    def json(self) -> dict[str, Any]:
        return self._data


def publish(work: Path, run: Path, kind: str) -> dict[str, Any]:
    """The case's post through MetaPublisher.publish_photos (live, every request recorded, nothing sent):
    {"facebook": sent there, "instagram_flagged", "held_reason", "decisions": what the result and the publication
    record carry, "recorded": whether the database's publication record carries them too}."""
    import requests

    from src import publisher
    from src.db import PipelineDatabase
    bank = work / "topic_bank.json"
    bank.write_text(json.dumps({"topics": [{"id": "topic", "title": "T", "hook": "h",
                                            "location": {"name": "X", "country": "Y"}}]}), encoding="utf-8")
    db = PipelineDatabase(db_path=work / "m.db", topic_bank_file=bank)
    db.create_run("run_x", "topic")
    sent: list[list[tuple[str, str]]] = []

    def fake_post(url, headers=None, data=None, files=None, timeout=None):
        sent.append(list(data))
        names = [v for k, v in data if k == "platform[]"]
        return _Resp({"success": True, "results": {p: {"success": True} for p in names}})
    records: list[dict[str, Any]] = []
    original = db.record_publication

    def keep(topic_id, run_id, channel, status, data=None, *a, **k):
        records.append(dict(data or {}))
        return original(topic_id, run_id, channel, status, data, *a, **k)
    try:
        with patch.object(requests, "post", fake_post), patch.object(db, "record_publication", keep):
            up = publisher.UploadPostPublisher(api_key="k" * 20, user="u")
            res = publisher.MetaPublisher(db=db, publishers=[up]).publish_photos(
                "run_x", "topic", kind, stills(run, kind), caption="c", platforms=["instagram", "facebook"])
    finally:
        with contextlib.suppress(Exception):
            db._conn.close()
    ig = [x for x in sent if ("platform[]", "instagram") in x]
    decisions = res.get("rights_decisions") or []
    return {"facebook": any(("platform[]", "facebook") in x for x in sent),
            "instagram_flagged": bool(ig) and all(("is_ai_generated", "true") in x for x in ig),
            "held_reason": (res.get("held_platforms") or {}).get("facebook", ""),
            "decisions": decisions,
            "recorded": bool(records) and all(r.get("rights_decisions") == decisions for r in records)}


def run_case(work: Path, case: str, kind: str, set_attr: Callable[[Any, str, Any], None] = setattr) -> dict[str, Any]:
    """One case as a Story or a carousel, with whether it did what the ruling asks: a pass is sent to Facebook, a
    hold is not and says why; either way Instagram keeps its flag (the stills have no record) and the clip's
    decision is recorded with its reason, in the result and in the publication record."""
    spec = spec_of(case)
    out = publish(work, build_run(work, case, set_attr), kind)
    clip = [d for d in out["decisions"] if d.get("file") == "scene_01.mp4"]
    out["decision"] = clip[0]["decision"] if clip else ""
    out["reason"] = clip[0].get("reason", "") if clip else ""
    decided = (bool(out["reason"]) and out["recorded"]) if spec["decision"] else not clip
    out["matches"] = (out["facebook"] == (spec["expect"] == "pass") and out["instagram_flagged"]
                      and (spec["expect"] == "pass" or bool(out["held_reason"]))
                      and spec.get("reason_has", "") in out["held_reason"]
                      and out["decision"] == spec["decision"] and decided)
    return out
