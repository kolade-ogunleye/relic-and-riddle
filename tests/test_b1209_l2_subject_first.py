"""Batch 2026-12-09, lane L2: research, sheets and scripts stay on the topic's subject.

Dev run #62 (Roman dodecahedra) researched its location, the museum that holds one: the sheet held twelve facts about
the museum and the script was titled after its award. Dev run #43 (the First Emperor's tomb) wrote "Mount Li" and
"Xi'an" from the location record into draft 1, and failed on draft 3 on one closing sentence the trim could not take
out. The fixtures are those runs' own records (tests/fixtures/b1209_l2: the host's cached sheets, #43's last draft,
#62's script, the five last approved dev runs' scripts); the article bodies the mocked Wikipedia serves are the
sheets' own quotes, with a few stand-in sentences of the subject's article where no cached quote exists. No model,
network or repository write.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import main
from src import fact_sheet, free_evidence, free_llm, scene_planner, script_engine, topic_subject
from src.models import DraftFact, FactSheetDraft, ScriptPackage

FIX = Path(__file__).parent / "fixtures" / "b1209_l2"
REPO = Path(__file__).resolve().parents[1]


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _topic(topic_id: str) -> dict:
    for bank in (FIX / "topics.json", REPO / "data" / "topics" / "topic_bank.json"):
        for t in _json(bank)["topics"]:
            if t["id"] == topic_id:
                return t
    raise KeyError(topic_id)


def _sheet(name: str) -> dict:
    p = FIX / "sheets" / f"{name}.json"
    return _json(p if p.exists() else REPO / "data" / "fact_sheets" / f"{name}.json")


DODECA, TOMB = _topic("roman_dodecahedra"), _topic("toxic_rivers_first_emperor")
APPROVED = sorted((FIX / "approved").glob("*.json"))


# ---------------------------------------------------------------- A: research reads the subject first

def _quotes(sheet: dict, url_part: str) -> list:
    return sorted({e["quote"] for f in sheet["facts"] for e in f["evidence"] if url_part in e["url"]})


# The subject's article: stand-in sentences (no cached quote of it exists; #62 never read it, #43 read UNESCO's).
SUBJECT_BODY = {
    "Roman dodecahedron": ("A Roman dodecahedron is a small hollow object made of copper alloy. Each of its twelve "
                           "flat faces has a circular hole. More than 100 dodecahedra have been found from Wales to "
                           "Hungary. Their purpose is unknown, and no Roman text mentions them. The dodecahedra date "
                           "from the 2nd to the 4th century AD. Knobs sit at each corner of a dodecahedron. The holes "
                           "of one dodecahedron differ in size. Some dodecahedra were found in coin hoards. Most "
                           "dodecahedra come from the north-western provinces of the empire."),
    "Mausoleum of the First Qin Emperor": (
        "The Mausoleum of the First Qin Emperor was built for Qin Shi Huang, who died in 210 BC. The mausoleum's "
        "construction took 38 years. The tomb mound has not been opened. Ancient texts say rivers of mercury flowed "
        "in the tomb. Soil samples from the mound show high levels of mercury."),
}


@pytest.fixture
def wiki(monkeypatch):
    """A Wikipedia whose place articles are the stale sheets' own museum and tumulus pages."""
    place_body = {"Gallo-Roman Museum, Tongeren": " ".join(_quotes(_sheet("roman_dodecahedra"), "Gallo-Roman_Museum")),
                  "Tumulus": " ".join(_quotes(_sheet("toxic_rivers_first_emperor"), "wiki/Tumulus")
                                      + ["Tumuli are also known as barrows.", "Long barrows were raised in 3500 BC."])}
    bodies = {**SUBJECT_BODY, **place_body}
    found = {"Gallo-Roman Museum of Tongeren": "Gallo-Roman Museum, Tongeren", "Mount Li Tumulus": "Tumulus"}
    monkeypatch.setattr(free_evidence, "find_article", lambda q: found.get(q))
    monkeypatch.setattr(free_evidence, "article", lambda t: (f"https://en.wikipedia.org/wiki/{t.replace(' ', '_')}",
                                                             bodies[t], []))
    monkeypatch.setattr(free_evidence, "fetch_openalex_scholarly_evidence", lambda q, max_works=3: ([], []))
    return place_body


@pytest.mark.parametrize("topic", [DODECA, TOMB], ids=["#62", "#43"])
def test_a_research_is_at_least_80_percent_about_the_subject(wiki, topic):
    terms = topic_subject.subject_terms(topic)
    quotes, sources = free_evidence.quotes_for(topic, terms)
    own = topic_subject.distinctive_terms(topic)
    place = [q for q in quotes if "Museum" in q["title"] or "Tumulus" in q["title"]]
    on = [q for q in quotes if q not in place or topic_subject.mentioned(q["quote"], own)]
    assert quotes and len(on) / len(quotes) >= 0.8
    assert not place                       # neither place article says the subject: nothing quoted from it, no source
    assert [s["title"] for s in sources] == [f"Wikipedia: {t}" for t in SUBJECT_BODY if t in sources[0]["title"]]
    # before L2 the place article was read in full: every museum sentence with a number was a quote (#62: 9 of 12)
    assert sum(any(c.isdigit() for c in s) for s in wiki["Gallo-Roman Museum, Tongeren"].split(". ")) >= 9


def test_a_the_sheet_built_from_it_is_on_its_subject(wiki, monkeypatch, tmp_path):
    monkeypatch.setattr(fact_sheet, "SHEETS_DIR", tmp_path)
    monkeypatch.setattr(free_llm, "enabled", lambda: True)
    monkeypatch.setattr(fact_sheet, "_unesco_evidence", lambda topic: ([], None))

    def writer(system, prompt, schema, **kw):   # one fact per quote, worded as the quote
        listing = [ln.split("] ", 1)[1] for ln in prompt.splitlines() if ln.startswith("Q") and "] " in ln]
        return FactSheetDraft(facts=[DraftFact(id=f"F{i}", statement=q, kind="other", quote_ids=[i], disputed=False,
                                               hedge="") for i, q in enumerate(listing, 1)])
    monkeypatch.setattr(free_llm, "call", writer)
    sheet = fact_sheet.build(dict(DODECA, sources=DODECA["sources"]))
    rel = topic_subject.sheet_relevance(sheet, DODECA)
    assert len(rel["on_subject"]) / len(sheet["facts"]) >= 0.8 and not rel["off_subject"]
    assert not topic_subject.off_subject(sheet, DODECA, fact_sheet.MIN_VERIFIED_FACTS)
    assert not any("Tongeren" in f["statement"] for f in sheet["facts"])


# ---------------------------------------------------------------- B: the sheet-relevance gate

def test_b_the_62_and_43_stale_sheets_fail_the_gate():
    why = topic_subject.off_subject(_sheet("roman_dodecahedra"), DODECA, fact_sheet.MIN_VERIFIED_FACTS)
    assert why.startswith("12 of 12 facts come from pages about something else") and "tongeren" in why
    rel = topic_subject.sheet_relevance(_sheet("toxic_rivers_first_emperor"), TOMB)
    assert rel["off_subject"] == ["f8"]          # "A tumulus is a mound of earth ...": the Tumulus article's
    assert topic_subject.off_subject(_sheet("toxic_rivers_first_emperor"), TOMB, fact_sheet.MIN_VERIFIED_FACTS)


def test_b_no_false_failures_on_the_shipped_and_approved_sheets():
    """Every shipped sheet with a topic and the host's approved ones pass, but Odessa's: four facts about Soviet
    partisan directives in general (a true drift: none names the catacombs or the city)."""
    failed = {}
    host = [FIX / "sheets" / "ancient_persian_yakhchals.json", FIX / "sheets" / "derinkuyu_underground_city.json"]
    for p in sorted((REPO / "data" / "fact_sheets").glob("*.json")) + host:
        sheet = _json(p)
        try:
            topic = _topic(sheet.get("topic_id") or p.stem)
        except KeyError:
            continue
        if topic_subject.off_subject(sheet, topic, fact_sheet.MIN_VERIFIED_FACTS):
            failed[p.stem] = topic_subject.sheet_relevance(sheet, topic)["off_subject"]
    assert failed == {"odessa_catacombs": ["fact_8", "fact_9", "fact_10", "fact_11"]}


# ---------------------------------------------------------------- C: stale sheets are researched again

@pytest.fixture
def rebuilt(monkeypatch, tmp_path):
    monkeypatch.setattr(fact_sheet, "SHEETS_DIR", tmp_path)
    built = []
    monkeypatch.setattr(fact_sheet, "build", lambda topic: built.append(topic["id"]) or {"facts": [], "new": True})
    return tmp_path, built


def test_c_a_sheet_off_its_subject_is_researched_again_and_the_card_says_so(rebuilt, monkeypatch):
    tmp_path, built = rebuilt
    monkeypatch.setattr(fact_sheet, "load", lambda tid, max_age_days=0: _sheet("roman_dodecahedra"))
    said = []
    assert fact_sheet.ensure(DODECA, report=said.append) == {"facts": [], "new": True}
    assert built == ["roman_dodecahedra"] and said == [
        "Researching the facts again, subject first (the saved sheet is about something else)"]


def test_c_a_sheet_of_older_rules_is_researched_again(rebuilt):
    tmp_path, built = rebuilt
    old = dict(_sheet("ancient_persian_yakhchals"), rules_version=fact_sheet.RULES_VERSION - 1)
    (tmp_path / "ancient_persian_yakhchals.json").write_text(json.dumps(old), encoding="utf-8")
    fact_sheet.ensure(_topic("ancient_persian_yakhchals"))
    assert built == ["ancient_persian_yakhchals"]


def test_c_a_good_sheet_is_kept(rebuilt, monkeypatch):
    _, built = rebuilt
    monkeypatch.setattr(fact_sheet, "load", lambda tid, max_age_days=0: _sheet("ancient_persian_yakhchals"))
    monkeypatch.setattr(fact_sheet, "_rechecked_cards", lambda tid: None)
    assert fact_sheet.ensure(_topic("ancient_persian_yakhchals"))["facts"] and built == []


@pytest.mark.parametrize("fresh_from", [None, "script"], ids=["regenerate", "fresh-script"])
def test_c_regenerate_and_fresh_script_research_a_stale_sheet_again(rebuilt, monkeypatch, fresh_from):
    """Regenerate is a new run (regenerate_from -> run_cycle) and "fresh script" starts afresh from the script: both
    write through ScriptEngine._sheet, which reports the research on the run's progress card."""
    from src import script_library
    _, built = rebuilt
    monkeypatch.setattr(fact_sheet, "load", lambda tid, max_age_days=0: _sheet("roman_dodecahedra"))
    monkeypatch.setattr(script_engine, "_ready", lambda: True)
    script_library.set_fresh_from(fresh_from)
    try:
        engine = script_engine.ScriptEngine()
        shown = []
        engine.progress = shown.append
        assert engine._sheet(DODECA) == {"facts": [], "new": True}
    finally:
        script_library.set_fresh_from(None)
    assert built == ["roman_dodecahedra"] and shown and "subject first" in shown[0]


def test_c_a_library_script_on_a_stale_sheet_is_not_used(monkeypatch):
    from src import script_library
    monkeypatch.setattr(script_library, "kept_script", lambda tid, path: _json(FIX / "run62_script.json"))
    monkeypatch.setattr(fact_sheet, "load", lambda tid, max_age_days=0: _sheet("roman_dodecahedra"))
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    assert c._script_from_library(DODECA) is None


# ---------------------------------------------------------------- D: the place only from a sourced fact

def test_d_the_writer_is_asked_to_place_the_site_only_with_names_the_sheet_states():
    # #43: its facts state none of Mount Li, Xi'an or Shaanxi (China is the title's own): the writer names no other
    fields = script_engine.verified_place_fields(TOMB, _sheet("toxic_rivers_first_emperor"))
    assert fields["location"] == "not stated by any verified fact" and "name no other place" in fields["place_rule"]
    assert "Xi'an" not in json.dumps(fields) and "Shaanxi" not in json.dumps(fields)
    assert fields["hook_place"] == "" and fields["caption_place"] == ""
    assert script_engine.place_problems("Qin died in 210 BC. His tomb is vast.", TOMB,
                                        _sheet("toxic_rivers_first_emperor")) == []
    # a sheet that states the place: the writer places the site with exactly those names
    placed = {"facts": [{"statement": "The mausoleum lies near Xi'an in Shaanxi Province.", "hedge": ""}]}
    fields = script_engine.verified_place_fields(TOMB, placed)
    assert fields["location"] == "Shaanxi Province, Xi'an" and "within the first" in fields["place_rule"]
    assert script_engine.place_problems("Qin died in 210 BC. His tomb is vast.", TOMB, placed)


def test_d_downstream_the_map_follows_the_narration(tmp_path):
    """The locator map goes on the beat that names its place; with no place named (no sourced place fact) it is
    not placed (scene_planner.map_beat: None), never forced onto an unrelated line."""
    from PIL import Image

    from src.lineage import record_graphic
    code, g = tmp_path / "draw.py", tmp_path / "graphic_map.mp4"
    code.write_bytes(b"drawing code")
    g.write_bytes(b"graphic")
    Image.new("RGB", (32, 32), (0, 0, 120)).save(g.with_suffix(".jpg"))
    record_graphic(g, code, {"builder": "map", "payload": {}, "place": {
        "label": "Mount Li Tumulus", "country": "China", "region": "Shaanxi Province"}})
    draft3 = _json(FIX / "run43_draft3.json")["narration_script"]
    beats = [{"text": s} for s in script_engine._split_sentences(draft3)]
    assert scene_planner.map_beat(beats, g) == 1                 # "The first unifier of China ..." is the hook
    unplaced = [{"text": "Emperor Qin died in 210 B.C."}, {"text": "Thousands of statues remain to be unearthed."}]
    assert scene_planner.map_beat(unplaced, g) is None


# ---------------------------------------------------------------- E: names off the sheet, before the checkers

DRAFT1_43 = ("At the Mount Li tumulus in Xi'an, China, Emperor Qin died in 210 B.C. Thousands of statues still remain "
             "to be unearthed at the imperial complex.")
CAPTION1_43 = ("When archaeologists discovered the burial complex near Xi'an in 1974, they revealed individually "
               "distinct masterpieces designed to mirror the ancient capital.\n\n#AncientChina")


def test_e_the_43_draft_1_names_are_caught_before_the_checkers():
    pkg = SimpleNamespace(narration_script=DRAFT1_43, caption=CAPTION1_43)
    found = script_engine.off_sheet_problems(pkg, _sheet("toxic_rivers_first_emperor"), TOMB)
    assert len(found) == 2 and all(p.startswith(script_engine.OFF_SHEET_PROBLEM) for p in found)
    assert "'Mount Li'" in found[0] and "\"Xi'an\"" in found[0] and "\"Xi'an\"" in found[1]
    assert script_engine.blocking_problems(found) == found                       # sent to the one short edit
    assert "NAMES STAY ON THE SHEET" in script_engine.FACTS_ONLY_RULES and "OFF SHEET" in script_engine.REVISE_SYSTEM


@pytest.mark.parametrize("path", APPROVED, ids=lambda p: p.stem)
def test_e_no_name_finding_on_the_approved_runs(path):
    from src.credits import hold_attribution
    run, _ = hold_attribution(_json(path))   # as the drafts are checked: the photo credits come after
    topic = _topic(run["topic_id"])
    pkg = SimpleNamespace(narration_script=run["narration_script"], caption=run["caption"])
    assert script_engine.off_sheet_problems(pkg, _sheet(run["topic_id"]), topic) == []


# ---------------------------------------------------------------- F: the final targeted repair

BLOCKED = "Over the emperor's grave, terracotta warriors still stand watch."
NOTES_43 = ("REJECTED by second fact checker: [evidence re-check (gemini-3.7-flash)] 1 blocking claim(s): "
            f"'{BLOCKED}' ([narration]; unsupported: Quote 1 says the emperor is surrounded by terracotta warriors at "
            "the centre of a complex, but does not state they stand watch directly over his grave.)")
REPAIRED = "Around the emperor's burial, terracotta warriors still surround him."


def _coordinator(db, repaired_passes, repair=True):
    draft3 = {k: v for k, v in _json(FIX / "run43_draft3.json").items()}
    seen, asked = [], []

    class FakeEngine:
        progress = None

        def generate_script(self, topic, revision_notes="", previous=None):
            return dict(draft3)

        def repair_blocked(self, topic, payload, notes):
            asked.append(notes)
            if not repair:
                return None
            return dict(payload, narration_script=payload["narration_script"].replace(BLOCKED, REPAIRED),
                        closing_sentence=REPAIRED)

        def verify_claims(self, payload, topic=None, allow_unreviewed_curated=False):
            seen.append(payload["narration_script"])
            if BLOCKED in payload["narration_script"]:
                return False, payload, NOTES_43
            return (repaired_passes, payload,
                    "PASSED" if repaired_passes else "REJECTED by fact checker: 1 untraceable claim(s): 'x y z w v u'")

        def _load_curated(self, topic_id):
            return None
    db.create_run("run_x", db.list_all_topics()[0]["id"])
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db, c.script_engine, c._check_cancel = db, FakeEngine(), (lambda run_id: None)
    c.telegram_bot = SimpleNamespace(update_progress_card=lambda *a, **k: None)
    return c, seen, asked


def test_f_the_43_draft_3_rejection_passes_after_one_repair(db, tmp_path):
    # the trim cannot take it out: it is the closing sentence
    assert script_engine.without_blocked_sentences(_json(FIX / "run43_draft3.json"), NOTES_43) is None
    assert main.findings_count(NOTES_43) == 1 and main.blocked_claims(NOTES_43) == [BLOCKED]
    c, seen, asked = _coordinator(db, True)
    payload = c._write_and_check_script(TOMB, "run_x", tmp_path, dry_run=True)
    assert payload["guardrail_passed"] and BLOCKED not in payload["narration_script"]
    assert payload["repaired_claims"] == [BLOCKED] and len(asked) == 1 and BLOCKED in asked[0]
    assert len(seen) == main.MAX_FACT_REVISIONS + 2                   # three drafts and the repaired one, checked again


@pytest.mark.parametrize("repair", [True, False], ids=["repair-rejected", "no-clean-repair"])
def test_f_a_repair_that_fails_still_fails_the_run(db, tmp_path, repair):
    c, seen, asked = _coordinator(db, False, repair=repair)
    with pytest.raises(RuntimeError, match="rejected by guardrail"):
        c._write_and_check_script(TOMB, "run_x", tmp_path, dry_run=True)
    assert len(asked) == 1 and len(seen) == main.MAX_FACT_REVISIONS + 1 + repair


def test_f_the_repair_is_one_surgical_edit_held_to_the_draft_checks(monkeypatch):
    engine = script_engine.ScriptEngine()
    sheet = _sheet("toxic_rivers_first_emperor")
    engine._sheets[TOMB["id"]] = sheet
    shown, edits = [], []
    engine.progress = shown.append
    draft3 = _json(FIX / "run43_draft3.json")
    monkeypatch.setattr(script_engine, "_ready", lambda: True)
    fixed = ScriptPackage.model_validate({k: draft3[k] for k in ScriptPackage.model_fields if k in draft3}
                                         | {"narration_script": draft3["narration_script"].replace(BLOCKED, REPAIRED),
                                            "closing_sentence": REPAIRED})

    def revise(previous, findings, sheet_):
        edits.append(findings)
        return fixed
    monkeypatch.setattr(engine, "_revise_surgically", revise)
    monkeypatch.setattr(engine, "_finalize", lambda pkg, topic, origin, fact_sheet_used=False: pkg.model_dump())
    monkeypatch.setattr(script_engine, "draft_problems", lambda pkg: [])
    out = engine.repair_blocked(TOMB, draft3, NOTES_43)
    assert out["closing_sentence"] == REPAIRED and len(edits) == 1 and edits[0].startswith("FINAL REPAIR")
    assert shown == ["Repairing the blocked sentence(s) of the last draft (one short edit)"]
    # a repair that fails the draft checks (here its length) is no repair: the rejection stands
    monkeypatch.setattr(script_engine, "draft_problems", lambda pkg: ["Structure: the narration has no hook."])
    assert engine.repair_blocked(TOMB, draft3, NOTES_43) is None and len(edits) == 2


def test_f_the_review_card_says_what_was_rewritten():
    from src.telegram_bot import TelegramApprovalBot
    card = TelegramApprovalBot.format_card_text({"title": "T", "narration_script": "x", "caption": "c",
                                                 "repaired_claims": [BLOCKED]}, "run_x")
    assert "Rewritten after the fact check blocked them" in card and BLOCKED.replace("'", "&#x27;") in card \
        or BLOCKED in card


# ---------------------------------------------------------------- G: the review card's subject warning

def test_g_the_62_script_is_flagged_on_the_card():
    note = topic_subject.script_subject_note(_json(FIX / "run62_script.json"), DODECA)
    assert note.startswith("⚠️ Off subject")
    from src.telegram_bot import TelegramApprovalBot
    card = TelegramApprovalBot.format_card_text({"title": "T", "narration_script": "x", "caption": "c",
                                                 "subject_note": note}, "run_x")
    assert "Off subject" in card


@pytest.mark.parametrize("path", APPROVED, ids=lambda p: p.stem)
def test_g_the_last_five_approved_runs_are_not_flagged(path):
    run = _json(path)
    assert topic_subject.script_subject_note(run, _topic(run["topic_id"])) == ""
