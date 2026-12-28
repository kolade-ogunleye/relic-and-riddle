"""Batch 2026-12-09, lane L2: research, sheets and scripts stay on the topic's subject.

Dev run #62 (Roman dodecahedra) researched its location, the museum that holds one: the sheet held twelve facts about
the museum and the script was titled after its award. Dev run #43 (the First Emperor's tomb) wrote "Mount Li" and
"Xi'an" from the location record into draft 1, and failed on draft 3 on one closing sentence the trim could not take
out. The fixtures are those runs' own records (tests/fixtures/b1209_l2: the host's cached sheets, #43's last draft,
#62's script, the 11 approved dev runs' scripts and a
Kailasa dev script); the article bodies the mocked Wikipedia serves are the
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
from tests.telegram_stand_in import card_text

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
    monkeypatch.setattr(free_evidence, "page_text", lambda url: None)   # its own declared pages do not answer (rc92)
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

def _topic_of(sheet: dict, stem: str):
    import re
    for tid in (sheet.get("topic_id") or stem, re.sub(r"^\d+_", "", sheet.get("topic_id") or stem)):
        try:
            return _topic(tid)
        except KeyError:
            pass
    return None


def test_b_a_cached_sheet_is_judged_as_a_new_one_is():
    """Its facts resting only on pages about something else are left out; the sheet fails only when what remains is
    not about the subject (fact_sheet.build's rule): #62 keeps none, #43 loses f8 ("A tumulus is a mound of earth")."""
    assert topic_subject.trimmed(_sheet("roman_dodecahedra"), DODECA, fact_sheet.MIN_VERIFIED_FACTS) is None
    why = topic_subject.off_subject(_sheet("roman_dodecahedra"), DODECA, fact_sheet.MIN_VERIFIED_FACTS)
    assert why.startswith("12 of 12 facts come from pages about something else") and "tongeren" in why
    tomb = topic_subject.trimmed(_sheet("toxic_rivers_first_emperor"), TOMB, fact_sheet.MIN_VERIFIED_FACTS)
    assert [f["id"] for f in _sheet("toxic_rivers_first_emperor")["facts"] if f not in tomb["facts"]] == ["f8"]
    assert tomb["dropped"][-1] == {"id": "f8", "reason": topic_subject.OFF_SUBJECT_REASON}


def test_b_no_false_failures_on_the_shipped_and_approved_sheets():
    """Every shipped sheet and the host's approved ones pass. Odessa's loses its four general partisan facts (none
    names the catacombs or the city) and keeps seven about the catacombs."""
    failed, left_out = [], {}
    host = [FIX / "sheets" / "ancient_persian_yakhchals.json", FIX / "sheets" / "derinkuyu_underground_city.json"]
    for p in sorted((REPO / "data" / "fact_sheets").glob("*.json")) + host:
        sheet = _json(p)
        topic = _topic_of(sheet, p.stem)
        if topic is None:
            continue
        kept = topic_subject.trimmed(sheet, topic, fact_sheet.MIN_VERIFIED_FACTS)
        if kept is None:
            failed.append(p.stem)
        elif len(kept["facts"]) < len(sheet["facts"]):
            left_out[p.stem] = [f["id"] for f in sheet["facts"] if f not in kept["facts"]]
    assert failed == [] and left_out == {"odessa_catacombs": ["fact_8", "fact_9", "fact_10", "fact_11"]}


def test_b_a_topic_with_no_subject_words_keeps_its_sheet_whole():
    """As off_subject never judges it: a title like "T" leaves nothing to drop by (its card fields stay bound)."""
    sheet = _sheet("odessa_catacombs")
    assert topic_subject.trimmed(sheet, {"id": "t", "title": "T"}, fact_sheet.MIN_VERIFIED_FACTS) is sheet


def test_b_facts_must_name_the_subject_itself_not_a_generic_title_word():
    """Should-fix 1: seven "Roman Empire" sentences name the title's "Roman", never the dodecahedra: not about them."""
    roman = {"sources": [{"title": "Wikipedia: Roman Empire", "url": "https://en.wikipedia.org/wiki/Roman_Empire"}],
             "facts": [{"id": f"r{i}", "statement": f"The Roman Empire built road number {i}.", "hedge": "",
                        "evidence": [{"url": "https://en.wikipedia.org/wiki/Roman_Empire",
                                      "quote": f"The Roman Empire built road number {i}."}]} for i in range(7)]}
    assert topic_subject.head_terms(DODECA)[:1] == ["dodecahedra"]
    assert topic_subject.trimmed(roman, DODECA, fact_sheet.MIN_VERIFIED_FACTS) is None
    assert "name the subject" in topic_subject.off_subject(roman, DODECA, fact_sheet.MIN_VERIFIED_FACTS)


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


def test_c_a_sheet_that_passes_once_trimmed_is_kept_trimmed_not_researched(rebuilt, monkeypatch):
    """Must-fix 3: Odessa's shipped sheet is used without its four partisan facts; nothing is paid for again."""
    _, built = rebuilt
    odessa = _sheet("odessa_catacombs")
    monkeypatch.setattr(fact_sheet, "load", lambda tid, max_age_days=0: odessa)
    monkeypatch.setattr(fact_sheet, "_rechecked_cards", lambda tid: None)
    said = []
    out = fact_sheet.ensure(_topic("odessa_catacombs"), report=said.append)
    assert built == [] and said == [] and len(out["facts"]) == 7 and len(odessa["facts"]) == 11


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


def test_c_fresh_script_researches_a_stale_sheet_again(rebuilt, monkeypatch):
    """"Fresh script" (--fresh-from script) still reuses the research, so the gate judges it: researched again."""
    from src import script_library
    _, built = rebuilt
    monkeypatch.setattr(fact_sheet, "load", lambda tid, max_age_days=0: _sheet("roman_dodecahedra"))
    monkeypatch.setattr(script_engine, "_ready", lambda: True)
    script_library.set_fresh_from("script")
    try:
        engine = script_engine.ScriptEngine()
        shown = []
        engine.progress = shown.append
        assert engine._sheet(DODECA) == {"facts": [], "new": True}
    finally:
        script_library.set_fresh_from(None)
    assert built == ["roman_dodecahedra"] and shown and "subject first" in shown[0]


def test_c_regenerate_researches_a_stale_sheet_and_stops_on_research_still_off_its_subject(db, monkeypatch,
                                                                                          tmp_path):
    """Regenerate's own path (regenerate_from -> run_cycle -> the script stage): the stale sheet is researched
    again, reported on the progress card; research still about something else stops the run with the gate's plain
    reason, set aside as fact-starved, never written from research notes instead (should-fix 2, the paid path)."""
    from src import script_library
    topic = dict(DODECA, id="01_topic", times_published=0)
    monkeypatch.setattr(fact_sheet, "SHEETS_DIR", tmp_path / "sheets")
    monkeypatch.setattr(fact_sheet, "load", lambda tid, max_age_days=0: _sheet("roman_dodecahedra"))

    def build(t):
        raise fact_sheet.OffSubjectSheetError("The research for 'X' is not about its subject: 12 of 12 facts ...")
    monkeypatch.setattr(fact_sheet, "build", build)
    monkeypatch.setattr(script_engine, "_ready", lambda: True)
    monkeypatch.setattr(script_engine.free_llm, "enabled", lambda: False)
    monkeypatch.setattr(script_library, "FRESH_FROM", None)
    engine = script_engine.ScriptEngine()
    monkeypatch.setattr(engine, "_load_curated", lambda tid: None)
    written, shown, notices, statuses = [], [], [], []
    monkeypatch.setattr(engine, "_generate_with_claude", lambda t, feedback: written.append(t) or None)
    engine.progress = shown.append
    coord = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    coord.db, coord.script_engine, coord._alert = db, engine, notices.append
    db.create_run("r_old", "01_topic")
    db.update_run("r_old", "rejected")
    monkeypatch.setattr(main, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(main.config, "effective_format", lambda f: f)
    for name in ("warn_missing_geo_files", "warn_missing_raqm", "warn_shipped_changes", "say_voice_fallback"):
        monkeypatch.setattr(main, name, lambda *a, **k: None)
    coord.health_checker = SimpleNamespace(run_all=lambda **k: {"all_passed": True, "details": {}})
    coord.lifecycle_manager = SimpleNamespace(purge_intermediate_assets=lambda: None)

    def next_topic():
        raise main.QueueEmpty("none")
    coord.topic_engine = SimpleNamespace(get_topic_by_id=lambda t: dict(topic), get_next_topic=next_topic,
                                         record_status=lambda tid, status, **k: statuses.append(status))
    monkeypatch.setattr(coord, "_await_reason", lambda run_id, **k: {"reason": "words", "text": "Off topic."})
    monkeypatch.setattr(coord, "_produce_and_publish",
                        lambda t, run_id, run_dir, auto, dry, previous: coord.script_engine.generate_script(t))
    monkeypatch.setattr(coord, "_finish_progress", lambda *a, **k: None)
    monkeypatch.setattr(coord, "_collect_findings", lambda *a, **k: None)
    out = coord.regenerate_from("r_old", dry_run=True)
    assert out == {"status": "skipped", "reason": "fact_starved", "topic_id": "01_topic"}
    assert written == [] and statuses[-1] == "fact_starved"                # nothing written, from notes or else
    assert any("subject first" in s for s in shown)
    assert any("Research off its subject" in str(n) for n in notices)
    assert fact_sheet.rebuild_refused_recently("01_topic")                 # the nightly prebuild leaves it be


def test_c_the_nightly_prebuild_retries_a_still_failing_topic_once_per_age(monkeypatch, tmp_path):
    """Should-fix 3: a rebuild refused as off its subject is recorded; until FACT_SHEET_MAX_AGE_DAYS pass it is the
    operator's call, not a paid research every night."""
    monkeypatch.setattr(fact_sheet, "SHEETS_DIR", tmp_path)
    assert not fact_sheet.rebuild_refused_recently("roman_dodecahedra")
    fact_sheet.note_rebuild_refused("roman_dodecahedra", "12 of 12 facts ...")
    assert fact_sheet.rebuild_refused_recently("roman_dodecahedra")
    assert not fact_sheet.rebuild_refused_recently("roman_dodecahedra", max_age_days=-1)


def test_c_a_library_script_on_a_stale_sheet_is_not_used(monkeypatch):
    from src import script_library
    monkeypatch.setattr(script_library, "kept_script", lambda tid, path: _json(FIX / "run62_script.json"))
    monkeypatch.setattr(fact_sheet, "load", lambda tid, max_age_days=0: _sheet("roman_dodecahedra"))
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    assert c._script_from_library(DODECA) is None


def test_c_odessa_library_script_is_kept_its_claims_on_left_out_facts_edited():
    """Must-fix 3: the shipped Odessa library script is kept. The three claims its fact check traced only to the
    facts left out (two caption sentences and the carousel caption's, all on the partisan directives) go to the
    library script's one revision, fact-checked again; the narration rests on facts that remain."""
    saved = _json(REPO / "data" / "script_library" / "odessa_catacombs" / "verified_script.json")
    sheet = _sheet("odessa_catacombs")
    judged = fact_sheet.on_subject(sheet, _topic("odessa_catacombs"))
    notes = main.library_off_subject_findings(saved, sheet, judged)
    assert notes.startswith("OFF SUBJECT: 3 claim(s)") and "[narration]" not in notes
    assert "July 29, 1941" in notes and "May 30, 1942" in notes and "July 3, 1941" in notes
    assert main.library_off_subject_findings(saved, sheet, sheet) == ""


# ---------------------------------------------------------------- D: the place only from a sourced fact

def test_d_the_writer_is_asked_to_place_the_site_only_with_names_the_sheet_states():
    # #43: its facts and quotes state none of Mount Li, Xi'an or Shaanxi (China is the title's own)
    fields = script_engine.verified_place_fields(TOMB, _sheet("toxic_rivers_first_emperor"))
    assert fields["location"] == "not stated by any verified fact" and "name no other place" in fields["place_rule"]
    assert "Xi'an" not in json.dumps(fields) and "Shaanxi" not in json.dumps(fields)
    assert fields["hook_place"] == "" and fields["caption_place"] == ""
    assert script_engine.place_problems("Qin died in 210 BC. His tomb is vast.", TOMB,
                                        _sheet("toxic_rivers_first_emperor")) == []
    placed = {"facts": [{"statement": "The mausoleum lies near Xi'an in Shaanxi Province.", "hedge": ""}]}
    fields = script_engine.verified_place_fields(TOMB, placed)
    assert fields["location"] == "Shaanxi Province, Xi'an" and "within the first" in fields["place_rule"]
    assert script_engine.place_problems("Qin died in 210 BC. His tomb is vast.", TOMB, placed)


def test_d_places_its_quotes_or_a_people_name_state_are_kept():
    """Must-fix 4: the place rule reads the facts and their quotes as the name check does (SheetWords): Kailasa's
    quotes state Maharashtra, Aurangabad and India; the yakhchal sheet says "Iranian"."""
    assert script_engine.sheet_place_names(_topic("kailasa_temple_monolith"), _sheet("kailasa_temple_monolith")) == [
        "Maharashtra", "Aurangabad", "India"]
    assert "Iran" in script_engine.sheet_place_names(_topic("ancient_persian_yakhchals"),
                                                     _sheet("ancient_persian_yakhchals"))


def _map(tmp_path, place: dict) -> Path:
    from PIL import Image

    from src.lineage import record_graphic
    code, g = tmp_path / "draw.py", tmp_path / f"graphic_map_{len(list(tmp_path.glob('*.mp4')))}.mp4"
    code.write_bytes(b"drawing code")
    g.write_bytes(b"graphic")
    Image.new("RGB", (32, 32), (0, 0, 120)).save(g.with_suffix(".jpg"))
    record_graphic(g, code, {"builder": "map", "payload": {}, "place": place})
    return g


@pytest.mark.parametrize("run, place", [
    (FIX / "approved" / "run_ancient_persian_yakhchals_1796847696.json",
     {"label": "Meybod Yakhchal", "country": "Iran", "region": "Yazd"}),
    (FIX / "run_kailasa_dev.json", {"label": "Kailasa Temple, Ellora Caves", "country": "India",
                                    "region": "Maharashtra"}),
], ids=["yakhchals", "kailasa"])
def test_d_downstream_the_map_keeps_its_beat(tmp_path, run, place):
    beats = [{"text": s} for s in script_engine._split_sentences(_json(run)["narration_script"])]
    assert scene_planner.map_beat(beats, _map(tmp_path, place)) is not None


def test_d_downstream_the_map_follows_the_narration(tmp_path):
    """The locator map goes on the beat that names its place; with no place named (no sourced place fact) it is
    not placed (scene_planner.map_beat: None), never forced onto an unrelated line."""
    g = _map(tmp_path, {"label": "Mount Li Tumulus", "country": "China", "region": "Shaanxi Province"})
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


def test_e_a_country_a_people_a_plural_and_a_common_noun_are_no_finding():
    """Must-fix 2's cases, on a sheet that says them only in another form, or not at all where English capitalises a
    common noun: the location's country, "Greek" for Greece, "World War I and World War II" for "World Wars",
    "Earth", a month."""
    sheet = {"facts": [{"statement": "Sponge divers found it off the Greek island in World War I and World War II "
                                     "times.", "hedge": "", "evidence": []}]}
    topic = {"title": "The Mechanism", "location": {"name": "Wreck", "country": "Italy"}}
    text = "Divers off Greece found it. Italy studied it after the World Wars. It sat on Earth in May."
    assert script_engine.off_sheet_names(text, sheet, topic) == []
    assert script_engine.off_sheet_names("It came from Antioch.", sheet, topic) == ["Antioch"]


@pytest.mark.parametrize("path", APPROVED, ids=lambda p: p.stem)
def test_e_no_name_finding_on_the_accepted_dev_runs(path):
    """The 11 approved dev scripts against their whole sheets: no finding. Odessa's two name the partisan
    directives' "Central Headquarters" and "Stavka" from the facts the gate leaves out, which is the library
    script's one edit (test_c_odessa_library_script_...), never a rewrite."""
    from src.credits import hold_attribution
    run, _ = hold_attribution(_json(path))   # as the drafts are checked: the photo credits come after
    topic = _topic(run["topic_id"])
    pkg = SimpleNamespace(narration_script=run["narration_script"], caption=run["caption"])
    sheet = _sheet(run["topic_id"])
    assert script_engine.off_sheet_problems(pkg, sheet, topic) == []
    trimmed = script_engine.off_sheet_problems(pkg, fact_sheet.on_subject(sheet, topic), topic)
    assert trimmed == [] or (run["topic_id"] == "odessa_catacombs" and "Stavka" in trimmed[0])


# ---------------------------------------------------------------- F: the final targeted repair

BLOCKED = "Over the emperor's grave, terracotta warriors still stand watch."
NOTES_43 = ("REJECTED by second fact checker: [evidence re-check (gemini-3.7-flash)] 1 blocking claim(s): "
            f"'{BLOCKED}' ([narration]; unsupported: Quote 1 says the emperor is surrounded by terracotta warriors at "
            "the centre of a complex, but does not state they stand watch directly over his grave.)")
REPAIRED = "Today, his terracotta army still stands around that tomb."


def _coordinator(db, repaired_passes, repair=True):
    draft3 = {k: v for k, v in _json(FIX / "run43_draft3.json").items()}
    seen, asked = [], []

    class FakeEngine:
        progress = None

        def generate_script(self, topic, revision_notes="", previous=None):
            return dict(draft3)

        def repair_blocked(self, topic, payload, notes, earlier=()):
            asked.append((notes, list(earlier)))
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
    assert payload["repaired_claims"] == [BLOCKED] and len(asked) == 1
    notes, earlier = asked[0]
    assert notes == NOTES_43 and len(earlier) == main.MAX_FACT_REVISIONS   # this draft's edits; the rest apart
    assert len(seen) == main.MAX_FACT_REVISIONS + 2                   # three drafts and the repaired one, checked again


@pytest.mark.parametrize("repair", [True, False], ids=["repair-rejected", "no-clean-repair"])
def test_f_a_repair_that_fails_still_fails_the_run(db, tmp_path, repair):
    c, seen, asked = _coordinator(db, False, repair=repair)
    with pytest.raises(RuntimeError, match="rejected by guardrail"):
        c._write_and_check_script(TOMB, "run_x", tmp_path, dry_run=True)
    assert len(asked) == 1 and len(seen) == main.MAX_FACT_REVISIONS + 1 + repair


@pytest.fixture
def repairer(monkeypatch):
    """A writer whose surgical reviser is stubbed; every draft check is the real one, on #43's own sheet."""
    engine = script_engine.ScriptEngine()
    engine._sheets[TOMB["id"]] = _sheet("toxic_rivers_first_emperor")
    shown, edits = [], []
    engine.progress = shown.append
    monkeypatch.setattr(script_engine, "_ready", lambda: True)
    monkeypatch.setattr(script_engine, "spoken_length_problems", lambda pkg: [])   # the voice is not measured here
    monkeypatch.setattr(engine, "_finalize", lambda pkg, topic, origin, fact_sheet_used=False: pkg.model_dump())
    draft3 = _json(FIX / "run43_draft3.json")

    def revise_to(sentence):
        def revise(previous, findings, sheet_):
            edits.append(findings)
            return ScriptPackage.model_validate(
                {k: draft3[k] for k in ScriptPackage.model_fields if k in draft3}
                | {"narration_script": draft3["narration_script"].replace(BLOCKED, sentence),
                   "closing_sentence": sentence})
        monkeypatch.setattr(engine, "_revise_surgically", revise)
    return engine, draft3, shown, edits, revise_to


def test_f_the_repair_is_one_surgical_edit_held_to_the_real_draft_checks(repairer):
    engine, draft3, shown, edits, revise_to = repairer
    revise_to(REPAIRED)
    out = engine.repair_blocked(TOMB, draft3, NOTES_43, ["REJECTED: 'An earlier claim' (narration)"])
    assert out["closing_sentence"] == REPAIRED and len(edits) == 1 and edits[0].startswith("FINAL REPAIR")
    assert edits[0].index(BLOCKED) < edits[0].index("NOT EDITS") < edits[0].index("An earlier claim")
    assert shown == ["Repairing the blocked sentence(s) of the last draft (one short edit)"]


def test_f_a_repair_that_fails_the_draft_checks_is_no_repair(repairer):
    engine, draft3, _, edits, revise_to = repairer
    revise_to("Near Mount Li, terracotta warriors still surround him.")   # a name no verified fact states
    assert engine.repair_blocked(TOMB, draft3, NOTES_43) is None
    assert edits[0].startswith("FINAL REPAIR") and any(e.startswith("OFF SHEET") for e in edits[1:])


def test_f_the_review_card_says_what_was_rewritten():
    card = card_text({"title": "T", "narration_script": "x", "caption": "c",
                                                 "repaired_claims": [BLOCKED]}, "run_x")
    assert "Rewritten after the fact check blocked it" in card


# ---------------------------------------------------------------- MF1: a name off the sheet keeps the length edit

def test_a_long_draft_with_a_name_off_the_sheet_gets_the_length_edit_and_the_name_edit(monkeypatch, curated_payload):
    """Must-fix 1, with the real routing (_generate_script, _narrow_edits, _fit_length_by_editing; only the model
    calls stubbed): a draft too long that names one word no fact states is written once, edited to its length once
    and its name taken out once, never rewritten."""
    from tests.test_copy_edit_2026_10_29 import LENGTH, _draft
    long_ = _draft(curated_payload, 120)
    fitted, clean = _draft(curated_payload, 108), _draft(curated_payload, 108)

    def with_name(pkg):
        return pkg.model_copy(update={"narration_script": pkg.narration_script.replace("Workers built",
                                                                                       "Workers in Italy built")})
    sheet = {"topic_id": "t1", "sources": [], "facts": [{"id": "f1", "statement": clean.narration_script + " "
                                                         + clean.caption, "hedge": "", "disputed": False,
                                                         "evidence": []}]}
    engine = script_engine.ScriptEngine()
    engine._sheets["t1"] = sheet
    monkeypatch.setattr(script_engine, "_ready", lambda: True)
    monkeypatch.setattr(script_engine.free_llm, "enabled", lambda: False)
    monkeypatch.setattr(engine, "_sheet_context", lambda s: ("notes", []))
    monkeypatch.setattr(engine, "_with_graphics", lambda core, notes, retrieved, feedback: core)
    monkeypatch.setattr(engine, "_finalize", lambda pkg, topic, **k: dict(pkg.model_dump(), **k))
    monkeypatch.setattr(script_engine, "hook_problems", lambda narration: [])
    monkeypatch.setattr(script_engine.improve, "note_problems", lambda problems, source: None)
    monkeypatch.setattr(script_engine.improve, "note", lambda *a, **k: None)
    for copy_check in ("cover_problems", "drawn_figure_problems"):   # the copy edit's, not under test here
        monkeypatch.setattr(script_engine, copy_check, lambda pkg, *a, **k: [])
    monkeypatch.setattr(script_engine, "spoken_length_problems", lambda pkg: [] if 105 <= len(
        pkg.narration_script.split()) <= 110 else [LENGTH.format(n=len(pkg.narration_script.split()))])
    calls = {"write": 0, "length": 0, "names": 0}

    def write(topic, feedback):
        calls["write"] += 1
        return with_name(long_)

    def revise(previous, findings, s):
        if findings.startswith("LENGTH:"):
            calls["length"] += 1
            assert "Off the sheet" not in findings and "OFF SHEET" not in findings
            return with_name(fitted)
        assert "OFF SHEET" in findings and "'Italy'" in findings
        calls["names"] += 1
        return clean
    monkeypatch.setattr(engine, "_generate_with_claude", write)
    monkeypatch.setattr(engine, "_revise_surgically", revise)
    token = script_engine._draft_sheet.set(sheet)
    try:
        problems = script_engine.blocking_problems(script_engine.draft_problems(with_name(long_)))
    finally:
        script_engine._draft_sheet.reset(token)
    assert {p.split(":")[0] for p in problems} >= {"Off the sheet"} and any("when spoken" in p for p in problems)
    out = engine.generate_script({"id": "t1", "title": "T"})
    assert calls == {"write": 1, "length": 1, "names": 1}
    assert "Italy" not in out["narration_script"] and len(out["narration_script"].split()) == 108


# ---------------------------------------------------------------- G: the review card's subject warning

def test_g_the_62_script_is_flagged_on_the_card():
    note = topic_subject.script_subject_note(_json(FIX / "run62_script.json"), DODECA)
    assert note.startswith("⚠️ Off subject: its narration names the place")
    card = card_text({"title": "T", "narration_script": "x", "caption": "c",
                                                 "subject_note": note}, "run_x")
    assert "Off subject" in card


@pytest.mark.parametrize("path", APPROVED, ids=lambda p: p.stem)
def test_g_the_accepted_dev_runs_are_not_flagged(path):
    """Must-fix 5: a title is no sign ("The Secret Labyrinth Beneath Odesa"; the topic's own source spells it
    "Odesa", and its location's "Odesa Oblast" no longer takes that spelling from the subject)."""
    run = _json(path)
    assert topic_subject.script_subject_note(run, _topic(run["topic_id"])) == ""


def test_g_a_spelling_of_the_title_word_stays_the_subjects():
    assert "odesa" in topic_subject.subject_terms(_topic("odessa_catacombs"))


def test_g_an_ordinary_word_of_the_place_name_is_no_sign():
    """Should-fix 7: dev obelisk run 1792993374 says "granite quarry" of "Aswan Granite Quarries", where the obelisk
    was cut: the material is the subject's too. #62's "Tongeren" and "Gallo-Roman" still count (test above)."""
    run = _json(FIX / "run_obelisk_dev.json")
    assert topic_subject.script_subject_note(run, _topic("unfinished_obelisk_aswan")) == ""


# ---------------------------------------------------------------- round 3: one on-subject sheet for every reader

# Two nameless claims (E cannot catch them): one traces only to fact_9, which the gate leaves out (a Soviet directive
# in general, not the catacombs), one to fact_5, which stays. The stand-in checkers trace a claim to its fact when
# that fact is on the sheet they are given, as the real ones would: what is under test is which sheet that is.
OFF_CLAIM = "That summer, official directives ordered partisan detachments formed in occupied territory."
KEPT_CLAIM = "Its tunnels sheltered resistance fighters through the war."
TRACES = {OFF_CLAIM: "fact_9", KEPT_CLAIM: "fact_5"}


def _untraced(payload, sheet):
    ids = {f["id"] for f in sheet["facts"]}
    return [c for c, fid in TRACES.items() if c in payload["caption"] and fid not in ids]


@pytest.fixture
def checkers(monkeypatch):
    from src import trace_check
    seen = []

    def check(payload, sheet):
        seen.append(("trace", len(sheet["facts"])))
        missing = _untraced(payload, sheet)
        return not missing, 0.9, [], ("untraceable: " + "; ".join(missing)) if missing else "all traced"

    def evidence_check(payload, sheet):
        seen.append(("evidence", len(sheet["facts"])))
        missing = _untraced(payload, sheet)
        return ("fail" if missing else "pass"), 0.9, [], ("no quote: " + "; ".join(missing)) if missing else "ok"
    monkeypatch.setattr(trace_check, "check", check)
    monkeypatch.setattr(trace_check, "evidence_check", evidence_check)
    monkeypatch.setattr(trace_check, "gemini_checker_available", lambda: True)
    monkeypatch.setattr(fact_sheet, "load", lambda tid, max_age_days=0: _sheet("odessa_catacombs"))
    return seen


def _odessa_with(claim):
    saved = _json(REPO / "data" / "script_library" / "odessa_catacombs" / "verified_script.json")
    return dict(saved, caption=saved["caption"].split("\n\n")[0] + " " + claim + "\n\n#Odesa")


@pytest.mark.parametrize("claim, passes", [(OFF_CLAIM, False), (KEPT_CLAIM, True)], ids=["left-out", "kept"])
def test_r3_both_checks_verify_against_the_sheet_the_writer_was_given(monkeypatch, checkers, claim, passes):
    """Review round 2, must-fix: a claim tracing only to a left-out fact is rejected; one on a kept fact passes."""
    for rule in ("spoken_length_problems", "hook_problems", "payoff_problems"):   # the 2026-11 library script
        monkeypatch.setattr(script_engine, rule, lambda *a, **k: [])          # predates them; not under test
    monkeypatch.setattr(script_engine.free_llm, "enabled", lambda: False)
    ok, payload, notes = script_engine.ScriptEngine().verify_claims(_odessa_with(claim),
                                                                    topic=_topic("odessa_catacombs"))
    assert ok is passes, notes
    assert checkers[0] == ("trace", 7)
    if passes:
        assert checkers[1] == ("evidence", 7)
        assert "7 facts" in payload["fact_sheet_note"]                       # should-fix 3: the card's count
    else:
        assert "untraceable" in notes and OFF_CLAIM in notes


def test_r3_the_second_check_alone_rejects_a_claim_on_a_left_out_fact(monkeypatch, checkers):
    from src import trace_check
    for rule in ("spoken_length_problems", "hook_problems", "payoff_problems"):   # the 2026-11 library script
        monkeypatch.setattr(script_engine, rule, lambda *a, **k: [])          # predates them; not under test
    monkeypatch.setattr(script_engine.free_llm, "enabled", lambda: False)
    monkeypatch.setattr(trace_check, "check", lambda payload, sheet: (True, 0.9, [], "all traced"))
    ok, _, notes = script_engine.ScriptEngine().verify_claims(_odessa_with(OFF_CLAIM),
                                                              topic=_topic("odessa_catacombs"))
    assert not ok and notes.startswith("REJECTED by second fact checker") and checkers == [("evidence", 7)]


@pytest.mark.parametrize("claim, passes", [(OFF_CLAIM, False), (KEPT_CLAIM, True)], ids=["left-out", "kept"])
def test_r3_the_final_copy_check_reads_the_same_sheet(monkeypatch, tmp_path, checkers, claim, passes):
    from src import fact_evidence, record_signing
    path = tmp_path / "odessa_catacombs.json"
    path.write_text(json.dumps(_sheet("odessa_catacombs")), encoding="utf-8")
    monkeypatch.setattr(main, "fact_sheet_path", lambda tid: path)
    monkeypatch.setattr(fact_evidence, "current_fact_review", lambda payload: None)
    monkeypatch.setattr(fact_evidence, "require_signing_key", lambda: None)
    monkeypatch.setattr(record_signing, "key_problem", lambda: "no key in this test")
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    payload = _odessa_with(claim)
    if passes:
        c._verify_final_copy(payload, _topic("odessa_catacombs"))
        assert payload["guardrail_passed"] and checkers == [("trace", 7), ("evidence", 7)]
    else:
        with pytest.raises(ValueError, match="failed fact verification"):
            c._verify_final_copy(payload, _topic("odessa_catacombs"))
        assert checkers == [("trace", 7)]


def test_r3_the_facebook_posts_and_the_ledger_read_the_on_subject_sheet(monkeypatch):
    """Should-fix 1: the Facebook text post, its photo card and the content ledger state no left-out fact."""
    import inspect

    from src import content_ledger, fb_photo_card, fb_text_post, fb_text_supply
    for module in (fb_text_post, fb_text_supply, content_ledger, fb_photo_card):   # the posts' come from the supply
        source = inspect.getsource(module)
        assert "fact_sheet.load(" not in source
        assert "sheet_of(" in source if module in (fb_text_post, fb_photo_card) else "fact_sheet.used_sheet(" in source
    monkeypatch.setattr(fact_sheet, "load", lambda tid, max_age_days=0: _sheet("odessa_catacombs"))
    assert [f["id"] for f in fact_sheet.used_sheet("odessa_catacombs")["facts"]] == [
        f"fact_{i}" for i in range(1, 8)]
    assert fact_sheet.used_sheet("no_such_topic_anywhere") == _sheet("odessa_catacombs")   # no topic: kept whole


def test_r3_a_hook_before_the_colon_does_not_name_the_subject():
    """Should-fix 2: "The Red Snake: The Great Wall of Gorgan" is researched and judged as the wall."""
    gorgan = _topic("great_wall_of_gorgan")
    assert topic_subject.subject_query(gorgan) == "The Great Wall of Gorgan"
    assert topic_subject.head_terms(gorgan) == ["wall", "gorgan"]
    assert topic_subject.subject_query(DODECA) == "The Roman Dodecahedra"      # a head that names the subject stays


# ---------------------------------------------------------------- round 4: the cover, illustrations, design cards

def _odessa_1942():
    """The shipped Odessa sheet with fact_11 (left out: the Partisan Movement's headquarters, not the catacombs)
    worded as a year event, the reviewer's case: its id and sources unchanged."""
    sheet = _sheet("odessa_catacombs")
    for f in sheet["facts"]:
        if f["id"] == "fact_11":
            f["statement"] = ("The Central Headquarters of the Partisan Movement was established in 1942 under "
                              "Stavka to coordinate guerrilla warfare operations.")
    return sheet


@pytest.mark.parametrize("branch", ["fact_review", "topic_sheet"])
def test_r4_a_year_cover_takes_no_event_word_from_a_left_out_fact(monkeypatch, tmp_path, branch):
    """Review round 3, must-fix: the cover's figure check reads the on-subject sheet in both branches."""
    from src import cover_design, visual_engine
    sheet = _odessa_1942()
    assert cover_design.year_event("1942", sheet) == ("ESTABLISHED", "fact_11")     # the whole file would give it
    if branch == "fact_review":
        path = tmp_path / "odessa_catacombs.json"
        path.write_text(json.dumps(sheet), encoding="utf-8")
        payload = {"topic_id": "odessa_catacombs", "fact_review": {"sheet_path": str(path)}}
    else:
        monkeypatch.setattr(fact_sheet, "load", lambda tid, max_age_days=0: sheet)
        payload = {"topic_id": "odessa_catacombs", "fact_sheet": True}
    used = visual_engine.fact_sheet_for(payload)
    assert len(used["facts"]) == 7 and cover_design.year_event("1942", used) == ("", "")


def test_r4_illustrations_read_the_on_subject_sheet(monkeypatch):
    monkeypatch.setattr(fact_sheet, "load", lambda tid, max_age_days=0: _sheet("odessa_catacombs"))
    used = scene_planner._fact_sheet_for(_topic("odessa_catacombs"), {})
    assert [f["id"] for f in used["facts"]] == [f"fact_{i}" for i in range(1, 8)]


def test_r4_a_card_on_a_left_out_fact_is_not_offered_and_a_kept_one_still_verifies():
    """Should-fix 2: a sheet from before the gate can hold card fields on facts it now leaves out. Those are not
    offered; the kept card's signed check still verifies, on the file's own facts it binds."""
    import inspect

    from src import card_composition, card_fields
    from tests.test_signed_records_2026_11_03 import statement
    sheet = _sheet("odessa_catacombs")
    statement(sheet, "Soviet resistance partisans hid in the catacombs during World War II", "fact_5", sid="S5")
    statement(sheet, "Soviet directives ordered partisan detachments formed in 1941", "fact_9", sid="S9")
    for sid in ("S5", "S9"):                                             # both verify on the whole file
        assert card_fields.verify_field(sheet, "statements", sid)
    offered = fact_sheet.offered_cards("odessa_catacombs", sheet)
    assert offered["facts"] == sheet["facts"] and [c["id"] for c in offered["cards"]["statements"]] == ["S5"]
    assert card_fields.verify_field(offered, "statements", "S5")["fact_id"] == "fact_5"
    with pytest.raises(card_fields.FieldRefused) as refused:
        card_fields.verify_field(offered, "statements", "S9")
    assert refused.value.code == "no_field"
    used = fact_sheet.used_sheet("odessa_catacombs", sheet=sheet)
    assert [c["id"] for c in used["cards"]["statements"]] == ["S5"] and len(sheet["cards"]["statements"]) == 2
    assert "fact_sheet.offered_cards(" in inspect.getsource(card_composition)
