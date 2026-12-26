"""rc87 lane: Edit text checks only what changed; every refused claim is shown and kept; conflicting readings.

Production, 2026-12-21 (a review of a run about a hilltop city): Edit text replaced the Reel caption and re-ran the
fact check over the WHOLE caption, so the second edit was refused for three claims, the first the UNCHANGED opening
line that had passed at generation (A). The refusal was cut at 500 characters (the review panel's notice at 300), so
only its first claim was ever shown and none was kept (B). The run's fact sheet held two conflicting readings of one
set of carvings unmarked; the caption took one, the narration the other, and the checker refused the caption for
contradicting the other fact (C). No paid call is made here: every checker is a stub or the checker's own code over a
stubbed model reply."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import main
from src import edit_refusal, fact_evidence, fact_sheet, free_llm, trace_check
from tests.conftest import stamp_as_checked

OPENING = "High above the valley, workers levelled a whole mountaintop."
SECOND = "The carved slabs were set along the plaza."
SHEET = {"topic_id": "t", "facts": [
    {"id": "F1", "statement": "Workers levelled the mountaintop to build the city.", "kind": "event", "disputed": False,
     "hedge": "", "evidence": [{"url": "https://en.wikipedia.org/wiki/X", "quote": "The mountaintop was levelled."}]}]}


def _audit(claim, verdict="traced"):
    return {"claim": claim, "where": "caption", "fact_ids": ["F1"], "claim_type": "domain_fact", "verdict": verdict,
            "note": ""}


@pytest.fixture
def review(db, tmp_path, monkeypatch):
    """A review waiting whose copy carries a current, signed review of its own (as generation left it), and the
    coordinator's real edit_copy and _verify_final_copy; the checkers are the test's."""
    from tests.test_telegram_release_safety import ready_review
    run_dir = ready_review(db, tmp_path)
    sheet = tmp_path / "sheet.json"
    sheet.write_text(json.dumps(SHEET), encoding="utf-8", newline="\n")
    monkeypatch.setattr(main, "fact_sheet_path", lambda topic_id: sheet)
    monkeypatch.setattr(fact_sheet, "used_sheet", lambda topic_id, topic, data: data)
    payload = {"title": "The levelled mountain", "caption": f"{OPENING} {SECOND}\n\n#History", "guardrail_passed": True}
    stamp_as_checked(payload, sheet)
    assert fact_evidence.current_fact_review(payload)
    db.update_run("review", "pending_approval", script_payload=payload)
    monkeypatch.setattr("src.release.write_release_report", lambda run: {"checks": []})
    monkeypatch.setattr("src.telegram_state.proven_review_proxy", lambda run: Path(run["master_video_path"]))
    c = main.PipelineCoordinator.__new__(main.PipelineCoordinator)
    c.db = db
    c.topic_engine = SimpleNamespace(get_topic_by_id=db.get_topic_by_id)
    c.telegram_bot = SimpleNamespace(_strip_buttons=lambda mid: None, send_approval_request=lambda *a: None)
    c.run_dir, c.sheet = run_dir, sheet
    return c


def _strict_checkers(monkeypatch, judged):
    """Checkers stricter than at generation: each refuses the opening line whenever it is asked about it (as the
    production re-check did), and passes anything else. `judged` records what each was asked to judge."""
    def check(payload, sheet, *, only=None):
        asked = only if only is not None else trace_check.surfaces(payload)
        judged.append(("trace", asked))
        if any(OPENING in text for _, text in asked):
            return False, 50.0, [_audit(OPENING, "untraced")], trace_check.Findings(
                f"1 untraceable claim(s): '{OPENING}' (caption; untraced: no fact)",
                [{"claim": OPENING, "where": "caption", "why": "untraced: no fact"}])
        return True, 100.0, [_audit(t) for _, t in asked], "All claims trace."

    def evidence(payload, sheet, *, only=None):
        asked = only if only is not None else trace_check.surfaces(payload)
        judged.append(("evidence", asked))
        return "pass", 100.0, [dict(_audit(t), verdict="supported", quote_ids=[1]) for _, t in asked], "Supported."
    monkeypatch.setattr(trace_check, "check", check)
    monkeypatch.setattr(trace_check, "evidence_check", evidence)


# ------------------------------------------------------------------ A. only the changed sentences are judged
def test_an_edit_judges_only_the_sentence_it_changed_and_keeps_the_unchanged_opening_s_verdict(review, db, monkeypatch):
    """Fails before rc87: the whole caption went to the checker, which refused the unchanged opening line."""
    judged = []
    _strict_checkers(monkeypatch, judged)
    new = "The carved slabs line the south side of the plaza."
    reply = review.edit_copy("review", {"caption": f"{OPENING} {new}\n\n#History"})
    assert reply.startswith("✅"), reply
    assert [kind for kind, _ in judged] == ["trace", "evidence"]
    assert all(asked == [("caption", new)] for _, asked in judged)      # the opening was never asked about
    saved = db.get_run("review")["script_payload"]
    assert new in saved["caption"]
    # the new record is the release gate's: current, signed, and it carries the opening's verdict from its review
    assert fact_evidence.fact_review_problem(saved) == ""
    trace = saved["fact_review"]["check"]["trace"]
    assert "keeps its review" in trace["summary"]
    assert [a["claim"] for a in trace["audits"]] == [new, "mocked"]


def test_an_edit_that_only_removes_a_sentence_asks_no_checker(review, db, monkeypatch):
    judged = []
    _strict_checkers(monkeypatch, judged)
    reply = review.edit_copy("review", {"caption": f"{OPENING}\n\n#History"})
    assert reply.startswith("✅"), reply
    assert judged == []
    saved = db.get_run("review")["script_payload"]
    assert fact_evidence.fact_review_problem(saved) == ""
    trace = saved["fact_review"]["check"]["trace"]
    # no checker ran, and the record says so (review of rc87, D2: it named the earlier model as if it had run now)
    assert trace["model"] == f"{fact_evidence.NO_CHECKER} (the earlier review's: mock-trace)"
    assert "no checker ran" in fact_evidence.fact_review_shown(saved)


def test_a_copy_with_no_current_review_is_checked_whole(review, db, monkeypatch):
    """The unchanged copy keeps a verdict only when it has one: an unsigned or stale review is checked in full."""
    payload = db.get_run("review")["script_payload"]
    payload.pop("fact_review")
    db.update_run("review", "pending_approval", script_payload=payload)
    judged = []
    _strict_checkers(monkeypatch, judged)
    reply = review.edit_copy("review", {"caption": f"{OPENING} The slabs line the plaza.\n\n#History"})
    assert reply.startswith("❌ Not changed"), reply
    assert judged[0][0] == "trace" and any(OPENING in text for _, text in judged[0][1])


def test_edit_scope_is_by_sentence_on_the_same_surface_and_a_headline_is_one_unit():
    approved = {"title": "The levelled mountain", "caption": f"{OPENING} {SECOND}\n#History",
                "first_comment": "Which feat impresses you most?"}
    assert trace_check.edit_scope(approved, dict(approved)) == []
    spaced = dict(approved, caption=f"{OPENING}\n\n{SECOND}  \n#Ancient")     # re-spaced, a new hashtag
    assert trace_check.edit_scope(approved, spaced) == []
    moved = dict(approved, caption=f"{SECOND} {OPENING}\n#History")           # reordered: each has new context
    assert trace_check.edit_scope(approved, moved) == [("caption", SECOND), ("caption", OPENING)]
    title = dict(approved, title="The levelled mountain city")
    assert trace_check.edit_scope(approved, title) == [("title", "The levelled mountain city")]
    added = dict(approved, first_comment="Which feat impresses you most? It took centuries.")
    assert trace_check.edit_scope(approved, added) == [("comment", "It took centuries.")]
    # a surface Edit text cannot reach differs: nothing to reduce, the whole copy is checked
    assert trace_check.edit_scope(approved, dict(approved, narration_script="New narration.")) is None


def test_an_edit_scoped_check_judges_the_changed_sentences_with_the_copy_as_context(monkeypatch):
    seen = []

    def model(system, prompt, schema, **kw):
        seen.append(prompt)
        return trace_check.TraceReport(claims=[trace_check.TracedClaim(
            claim="The slabs line the plaza.", where="caption", fact_ids=["F1"], verdict="traced", note="")])
    monkeypatch.setattr(free_llm, "call", model)
    payload = {"title": "T", "caption": f"{OPENING} The slabs line the plaza. Which do you prefer?"}
    passed, _, audits, _ = trace_check.check(payload, SHEET, only=[("caption", "The slabs line the plaza.")])
    assert passed and len(seen) == 1
    package = seen[0].split("<package>")[1].split("</package>")[0]
    assert package.strip() == "[caption] The slabs line the plaza."
    assert OPENING in seen[0].split("<checked_copy>")[1] and trace_check.EDIT_NOTE in seen[0]


# ------------------------------------------------------------------ B. every refused claim shown and kept
LONG = ("The carved slabs record a dated victory over a named neighbouring city whose ruler is shown bound and "
        "kneeling before the city's own ruler, with a glyph naming the year of the battle and the number of "
        "captives taken, all of it read from the stones themselves")


def test_three_refused_claims_are_all_shown_whole_and_kept_with_the_run(review, db, monkeypatch, tmp_path):
    """Fails before rc87: the reply was the summary cut at 500 characters (only the first claim), nothing was kept,
    and the panel showed 300 characters of it."""
    payload = db.get_run("review")["script_payload"]
    payload.pop("fact_review")                     # checked whole, through the checker's own code
    db.update_run("review", "pending_approval", script_payload=payload)
    claims = [f"{LONG} ({n})." for n in ("one", "two", "three")]

    def model(system, prompt, schema, **kw):
        return trace_check.TraceReport(claims=[trace_check.TracedClaim(
            claim=c, where="caption", verdict="untraced", note="No fact on the sheet states this.") for c in claims])
    monkeypatch.setattr(free_llm, "call", model)
    reply = review.edit_copy("review", {"caption": " ".join(claims)})
    first, *listed = reply.split("\n")
    assert first == "❌ Not changed: the new caption failed the fact check (3 claims refused)."
    assert len(listed) == 3 and len(reply) <= 4096
    for n, line in zip(("one", "two", "three"), listed, strict=True):
        assert line.startswith("• “") and f"({n})" not in line          # each clipped short, and marked so
        assert "…”" in line and "no fact on the sheet says this: No fact on the sheet states this." in line
    kept = json.loads((review.run_dir / edit_refusal.EDIT_REFUSED_FILE).read_text(encoding="utf-8"))
    assert [c["claim"] for c in kept["claims"]] == claims                # kept whole
    assert kept["revision"] == db.get_approval("review")["revision"] and kept["fields"] == ["caption"]
    assert db.get_run("review")["script_payload"]["caption"] == payload["caption"]   # nothing changed

    # the review's card lists every one, for this revision only
    from tests.telegram_stand_in import card_text

    def shown():
        run = db.get_run("review")
        found = edit_refusal.load(run, db.get_approval("review")["revision"])
        return card_text(run["script_payload"], refused=edit_refusal.blocks(found) if found else [])
    assert "3 claims refused" in shown() and shown().count("• “") == 3
    db.commit_review_copy("review", kept["revision"], payload)          # a later edit: a new revision
    assert "claims refused" not in shown()


def test_a_long_list_is_counted_past_the_message_room_never_cut_mid_claim():
    found = [{"claim": f"{LONG} ({n}).", "where": "caption", "why": "untraced: no fact"} for n in range(40)]
    said = edit_refusal.reply("caption", found)
    lines = said.split("\n")
    assert len(said) <= 4096 and lines[0].endswith("(40 claims refused).")
    assert lines[-1].startswith("…and ") and "all 40 are kept with the run" in lines[-1]
    assert all(line.startswith("• “") and "untraced: no fact" in line for line in lines[1:-1])


def test_the_panel_notice_is_the_refusal_s_line_and_its_first_claim_not_its_list_cut_at_300(db, monkeypatch):
    from src.review_panel import ReviewPanel
    from tests.test_telegram_release_safety import offline_bot
    bot, _ = offline_bot(db, monkeypatch)
    panel = ReviewPanel(bot)
    view = {"run": "r", "revision": 0, "face": "got"}
    drawn = []
    monkeypatch.setattr(panel, "view", lambda: view)
    monkeypatch.setattr(panel, "message", lambda: 1)
    monkeypatch.setattr(panel, "draw", lambda view: drawn.append(dict(view)))
    found = [{"claim": LONG, "where": "caption", "why": "untraced"}] * 3
    ReviewPanel._edit_result.__wrapped__(panel, "r", 0, edit_refusal.reply("caption", found))
    # its first line whole, then (rc97) the first refused sentence and why, and where the others stand
    first, said, why, others = drawn[-1]["notice"].split("\n")
    assert first == "❌ Not changed: the new caption failed the fact check (3 claims refused)."
    assert said.startswith("“The carved slabs record") and said.endswith("…”")
    assert (why, others) == ("Why: untraced", "The others stand under Posts.")


# ------------------------------------------------------------------ C. conflicting readings
PRISONERS = "The carved slabs depict tortured and sacrificed war prisoners."
FOUNDERS = "The carved slabs depict founding participants and community chiefs."


def _conflicting_sheet():
    facts = [{"id": i, "statement": s, "kind": "other", "disputed": False, "hedge": "",
              "evidence": [{"url": "https://en.wikipedia.org/wiki/X", "quote": s}]}
             for i, s in (("F1", PRISONERS), ("F2", FOUNDERS), ("F3", "The city stands on a levelled ridge."))]
    return {"topic_id": "t", "facts": fact_sheet.mark_conflicts(facts, {"F1": ["F2"], "F3": []})}


def test_conflicting_readings_are_both_marked_disputed_with_a_note():
    f1, f2, f3 = _conflicting_sheet()["facts"]
    assert f1["disputed"] and f2["disputed"] and not f3["disputed"]
    assert f1["conflicts_with"] == ["F2"] and f2["conflicts_with"] == ["F1"] and "conflicts_with" not in f3
    assert "F2" in f1["dispute_note"] and "founding participants" in f1["dispute_note"]
    assert f1["hedge"].startswith("one reading holds that") and "interpretations differ" in f1["hedge"]
    shown = fact_sheet.as_prompt({"facts": [f1, f3]})
    assert "[CONFLICTS with F2: never state either reading as settled]" in shown
    assert shown.splitlines()[1] == "F3: The city stands on a levelled ridge."   # an undisputed fact as before


def test_a_reading_whose_other_side_was_not_kept_stands_as_it_is():
    plain = [{"id": "F1", "statement": PRISONERS, "kind": "other", "disputed": False, "hedge": "", "evidence": []}]
    assert fact_sheet.mark_conflicts(plain, {"F1": ["F2"], "F2": ["F1"]}) == plain


@pytest.mark.parametrize("sentence, refused", [
    ("In Oaxaca, the carved slabs depicted founding participants and community chiefs.", True),
    ("The slabs show sacrificed war prisoners.", True),
    ("The slabs are thought to show war prisoners; interpretations differ.", False),
    ("Carvings once thought to show dancers are now interpreted as tortured war prisoners.", False),
    ("Do the slabs show war prisoners or founding chiefs?", False),
    ("The city stands on a levelled ridge.", False),
])
def test_a_definite_reading_is_refused_and_a_hedged_one_accepted(sentence, refused, monkeypatch):
    sheet = _conflicting_sheet()

    def model(system, prompt, schema, **kw):   # the model traces everything: the refusal is the sheet's rule
        return trace_check.TraceReport(claims=[trace_check.TracedClaim(
            claim=sentence, where="caption", fact_ids=["F1"], verdict="traced", note="")])
    monkeypatch.setattr(free_llm, "call", model)
    passed, _, _, notes = trace_check.check({"title": "", "caption": sentence}, sheet)
    assert passed is (not refused), notes
    if refused:
        assert "disputed reading" in notes and notes.items[0]["claim"] == sentence


def test_a_sheet_with_no_conflict_refuses_nothing_new():
    assert trace_check.disputed_readings([("caption", "The slabs show war prisoners.")], SHEET) == []


def test_a_documentary_act_is_held_to_the_same_rule(monkeypatch):
    def model(system, prompt, schema, **kw):
        return trace_check.TraceReport(claims=[trace_check.TracedClaim(
            claim="x", where="narration", fact_ids=["F1"], verdict="traced", note="")])
    monkeypatch.setattr(free_llm, "call", model)
    passed, findings = trace_check.check_act("The slabs show sacrificed war prisoners.", _conflicting_sheet(), 2)
    assert not passed and "(Act 2; disputed reading" in findings[0]
    assert trace_check.check_act("The slabs may show war prisoners.", _conflicting_sheet(), 2) == (True, [])


# ------------------------------------------------------------------ review of rc87, fix round 1
# Each fails on 9f42cd63 (the lane before its review).
SLABS = "The Danzantes are carved slabs. Building J stands beside them. It shows conquered towns."


@pytest.mark.parametrize("before, after, judged", [
    # R1: a removal, an insertion or a reorder before an unchanged sentence gives it new context, so it is judged
    (SLABS, "The Danzantes are carved slabs. It shows conquered towns.", ["It shows conquered towns."]),
    (SLABS, "The Danzantes are carved slabs. Building J stands beside them. The South Platform is the tallest. "
            "It shows conquered towns.", ["The South Platform is the tallest.", "It shows conquered towns."]),
    ("Legend has it, and no record confirms it. A king lies buried beneath the plaza.",
     "A king lies buried beneath the plaza.", ["A king lies buried beneath the plaza."]),
    ("Building J is shaped like an arrowhead. The palace sits to its north. It was an observatory, some say.",
     "The palace sits to its north. Building J is shaped like an arrowhead. It was an observatory, some say.",
     ["The palace sits to its north.", "Building J is shaped like an arrowhead.", "It was an observatory, some say."]),
    # the production case: the second sentence edited; the unchanged opening is not judged again
    (f"{OPENING} {SECOND}", f"{OPENING} The slabs line the plaza.", ["The slabs line the plaza."]),
    # the last sentence removed: nothing new, nothing judged
    (SLABS, "The Danzantes are carved slabs. Building J stands beside them.", []),
])
def test_an_unchanged_sentence_given_new_context_is_judged_again(before, after, judged):
    scope = trace_check.edit_scope({"title": "T", "caption": before}, {"title": "T", "caption": after})
    assert scope == [("caption", s) for s in judged]


def test_an_edit_that_removes_a_hedge_sends_the_sentence_that_leaned_on_it_to_both_checkers(review, db, monkeypatch):
    payload = db.get_run("review")["script_payload"]
    legend = "Legend has it, and no record confirms it."
    payload["caption"] = f"{OPENING} {legend} A king lies buried beneath the plaza.\n\n#History"
    stamp_as_checked(payload, review.sheet)
    db.update_run("review", "pending_approval", script_payload=payload)
    judged = []
    _strict_checkers(monkeypatch, judged)
    assert review.edit_copy("review", {"caption": f"{OPENING} A king lies buried beneath the plaza.\n\n#History"}
                            ).startswith("✅")
    assert [asked for _, asked in judged] == [[("caption", "A king lies buried beneath the plaza.")]] * 2


def _reply(claims):
    return lambda system, prompt, schema, **kw: schema(claims=claims)


@pytest.mark.parametrize("sentence", ["The Danzantes show war prisoners, right?",
                                      "Why did the Zapotecs sacrifice their own kings on this hill?"])
def test_a_changed_question_goes_to_the_checker(sentence, monkeypatch):
    """R2: a changed sentence ending in "?" reached no checker, so ", right?" took a flat claim past both."""
    seen = []

    def model(system, prompt, schema, **kw):
        seen.append(prompt.split("<package>")[1].split("</package>")[0].strip())
        return schema(claims=[trace_check.TracedClaim(claim=sentence, where="caption", verdict="untraced",
                                                      claim_type="domain_fact", note="No fact states it.")])
    monkeypatch.setattr(free_llm, "call", model)
    passed, _, _, notes = trace_check.check({"title": "T", "caption": f"{OPENING} {sentence}"}, SHEET,
                                            only=[("caption", sentence)])
    assert seen == [f"[caption] {sentence}"] and not passed and notes.items[0]["claim"] == sentence


def test_a_checker_that_reviews_no_claim_passes_a_question_or_an_invitation_only(monkeypatch):
    """R2 and D3: an empty report passes when every judged sentence asks or invites the viewer ("Imagine the view
    from up here." was refused as "returned no reviewed claims"); a tag question or a statement does not."""
    monkeypatch.setattr(free_llm, "call", _reply([]))
    for said, passes in (("Imagine the view from up here.", True), ("Which carving would you climb to see?", True),
                         ("The slabs show war prisoners, right?", False), ("The slabs line the plaza.", False)):
        passed, _, audits, notes = trace_check.check({"title": "T", "caption": f"{OPENING} {said}"}, SHEET,
                                                     only=[("caption", said)])
        assert passed is passes and audits == [], said
        if not passes:
            assert notes.items == ({"claim": said, "where": "caption", "why": notes.items[0]["why"]},)
    # the whole copy always holds a claim: an empty report on it fails, as before
    assert trace_check.check({"title": "T", "caption": "Imagine the view."}, SHEET)[0] is False


def test_the_evidence_check_judges_a_changed_question_and_passes_an_invitation(monkeypatch):
    seen = []

    def model(system, prompt, schema, **kw):
        seen.append(prompt)
        return schema(claims=[])
    monkeypatch.setattr(free_llm, "call", model)
    monkeypatch.setattr(trace_check, "gemini_checker_available", lambda: False)
    monkeypatch.setattr(trace_check, "_independent_claude", lambda payload: ["independent"])
    payload = {"title": "T", "caption": f"{OPENING} Imagine the view from up here. Were the slabs trophies?"}
    status, _, _, _ = trace_check.evidence_check(payload, SHEET, only=[("caption", "Were the slabs trophies?")])
    assert status == "pass" and "Were the slabs trophies?" in seen[-1]
    status, _, _, notes = trace_check.evidence_check(payload, SHEET, only=[("caption", "The slabs were trophies.")])
    assert status == "fail" and notes.items[0]["claim"] == "The slabs were trophies."


def test_an_edit_the_checker_finds_no_claim_in_is_refused_with_every_sentence_shown(review, db, monkeypatch):
    """D3: the refusal said the old 500-character text; it is the edit refusal's own display, kept with the run."""
    monkeypatch.setattr(free_llm, "call", _reply([]))
    said = "The slabs line the plaza."
    reply = review.edit_copy("review", {"caption": f"{OPENING} {said}\n\n#History"})
    assert reply.split("\n") == ["❌ Not changed: the new caption failed the fact check (1 claim refused).",
                                 f"• “{said}” (caption): the checker reviewed no claim in it; say it so a fact can "
                                 "be checked, or leave it out."]
    kept = json.loads((review.run_dir / edit_refusal.EDIT_REFUSED_FILE).read_text(encoding="utf-8"))
    assert [c["claim"] for c in kept["claims"]] == [said]


def test_the_deterministic_layers_read_the_whole_copy_in_an_edit(monkeypatch):
    """D1: the number check ran only on the changed sentences, so an unsupported figure elsewhere was not read."""
    monkeypatch.setattr(free_llm, "call", _reply([trace_check.TracedClaim(
        claim="The slabs line the plaza.", where="caption", fact_ids=["F1"], verdict="traced", note="")]))
    payload = {"title": "T", "caption": "Workers levelled 9,999 tonnes of rock. The slabs line the plaza."}
    passed, _, _, notes = trace_check.check(payload, SHEET, only=[("caption", "The slabs line the plaza.")])
    assert not passed and "caption: 9999 is not in the fact sheet" in notes, notes


def test_an_edit_s_pass_says_on_the_release_gate_that_it_judged_the_edit(review, db, monkeypatch):
    """D2: the gate said "passed on this copy" for an edit whose unchanged sentences no checker read again."""
    _strict_checkers(monkeypatch, [])
    assert review.edit_copy("review", {"caption": f"{OPENING} The slabs line the plaza.\n\n#History"}).startswith("✅")
    shown = fact_evidence.fact_review_shown(db.get_run("review")["script_payload"])
    assert "this copy is an edit" in shown and "the rest keeps the review of the copy before it" in shown


@pytest.mark.parametrize("sentence, refused", [
    ("The city's founding chiefs levelled the mountaintop.", False),     # D5: not about the carvings
    ("Its first community chiefs ruled from the plaza.", False),
    ("The slabs show tortured war prisoners.", True),
    ("The slabs show tortured war prisoners, right?", True),             # R2: a tag question states it
    ("Do the carved slabs show tortured war prisoners, or founding chiefs?", False),   # a question asks
    ("SLABS OR CHIEFS Were the carved slabs of tortured war prisoners?", False),      # behind a heading
])
def test_a_reading_is_held_only_where_it_speaks_of_what_both_readings_read(sentence, refused):
    assert bool(trace_check.disputed_readings([("caption", sentence)], _conflicting_sheet())) is refused


def test_readings_of_the_topic_itself_are_held_where_the_copy_does_not_name_it():
    """D5 keeps the review's measured catch: readings sharing only the site's name hold every sentence."""
    facts = [{"id": i, "statement": s, "kind": "other", "disputed": False, "hedge": "", "evidence": []} for i, s in (
        ("R1", "Gobekli Tepe was a ritual sanctuary visited by nomadic hunter-gatherers, not a place where people "
               "lived."),
        ("R2", "Gobekli Tepe was a permanent settlement with domestic buildings and water management."))]
    sheet = {"topic_id": "x", "facts": fact_sheet.mark_conflicts(facts, {"R1": ["R2"]})}
    slide = ("ANCIENT SANCTUARY OLDEST MEGALITHS BUILT BY FORAGERS Hunter-gatherers erected monumental stone "
             "enclosures in south-eastern Anatolia between 9500 and 9000 BCE.")
    assert trace_check.disputed_readings([("story", slide)], sheet)


# ------------------------------------------------------------------ review of rc87, round 2 (each fails on fea75be1)
@pytest.mark.parametrize("said, passes", [
    ("Did you know the Zapotecs sacrificed their own kings on this hill?", False),   # introduces a claim
    ("The Zapotecs sacrificed their own kings on this hill?", False),                # a statement ending in "?"
    ("Think of it: the Zapotecs invented writing here.", False),                     # a clause after a colon
    ("Stand where the Zapotec kings were crowned.", False),                          # a name, a past clause
    ("Visit the tomb where the last king was buried.", False),                       # a past clause
    ("Meet the ruler who conquered forty towns.", False),                            # a number in words
    ("Imagine the king buried beneath your feet.", False),                           # a past participle
    ("Have you heard that the slabs were carved by captives?", False),
    ("Ever wondered why the slabs were carved by captives?", False),
    ("Imagine the view from up here.", True),
    ("Why did they build it here?", True),
    ("Which feat impresses you most?", True),
])
def test_only_a_question_that_asks_or_a_bare_invitation_passes_an_empty_report(said, passes, monkeypatch):
    """F1: "Did you know ...?", a statement ending in "?" and invitations that state what happened passed when both
    checkers reported no claim."""
    monkeypatch.setattr(free_llm, "call", _reply([]))
    passed = trace_check.check({"title": "T", "caption": f"{OPENING} {said}"}, SHEET, only=[("caption", said)])[0]
    assert passed is passes


@pytest.mark.parametrize("sentence", ["Did you know the carved slabs show tortured war prisoners?",
                                      "The carved slabs show tortured war prisoners?"])
def test_the_reading_gate_takes_a_statement_ending_in_a_question_mark_as_a_statement(sentence):
    """F2: the reading gate skipped anything ending in "?" that _asking accepted."""
    assert trace_check.disputed_readings([("caption", sentence)], _conflicting_sheet())


def test_an_evidence_check_that_could_not_run_is_said_as_an_outage_not_a_refused_claim(review, db, monkeypatch):
    """D3 (cosmetic): an unavailable evidence check was said as "failed the fact check (1 claim refused)"."""
    _strict_checkers(monkeypatch, [])
    monkeypatch.setattr(trace_check, "evidence_check",
                        lambda payload, sheet, **kw: ("unavailable", 0.0, [], "Evidence check unavailable: quota"))
    reply = review.edit_copy("review", {"caption": f"{OPENING} The slabs line the plaza.\n\n#History"})
    assert reply.startswith("❌ Not changed: the fact check could not run, so the new caption could not be "
                            "fact-checked. Try again later."), reply
    assert "claim refused" not in reply and not (review.run_dir / edit_refusal.EDIT_REFUSED_FILE).exists()
