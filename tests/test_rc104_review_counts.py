"""Review notes, check summaries and held post text must mean the same on both cards."""

import pytest

from src import review_card, source_warn, video_qa


def _review(payload, *, open_check=False, held=False):
    check = {"name": "duration", "status": "needs_review" if open_check else "pass", "detail": "Check the length"}
    posted = {"copy_held": ["Check the wording of the Short"]} if held else {}
    evidence = review_card.ReviewEvidence({"checks": [check]}, posted, [])
    return review_card.Review("run_example", "1", "", "", payload, evidence, {}, None)


@pytest.mark.parametrize("count", [8, 14, 16])
def test_two_check_summaries_do_not_inflate_the_detail_count(monkeypatch, count):
    compared = f"{source_warn.CLEAN} 7 sentences compared with their sources: none says more than they do."
    monkeypatch.setattr(source_warn, "card_lines", lambda *args: [compared])
    summary = "🔎 Automated video check: 2 issue(s)"
    issues = [f"beat {i + 1}: text needs a look" for i in range(2)]
    other = [{"severity": "info", "issue": f"Caption {i + 1} is fast"} for i in range(count - 2)]
    r = _review({"qa_summary": "\n".join([summary, *issues]), "self_healing": {"issues": other}})
    decision = review_card.verdict(r, seen=True)
    detail = review_card.read(review_card.checks(r))
    assert decision.ok and decision.head.endswith(f"{count} notes")
    assert f"Notes · {count}\n" in detail and "Check summaries" in detail
    for line in [compared, summary, *issues]:
        assert detail.splitlines().count("• " + line) == 1


def test_a_skipped_video_check_is_a_note_even_with_a_magnifier():
    summary = video_qa.qa_summary_html(None)
    r = _review({"qa_summary": summary})
    assert review_card.verdict(r, seen=True).head.endswith("1 note")
    detail = review_card.read(review_card.checks(r))
    assert "Notes · 1" in detail and summary in detail and "Check summaries" not in detail


def test_checks_and_held_copy_have_their_own_counts():
    r = _review({"qa_summary": "⚠️ A quick caption"}, open_check=True, held=True)
    decision = review_card.verdict(r, seen=True)
    detail = review_card.read(review_card.checks(r))
    assert decision.ok and "1 open check" in decision.head and "1 held text" in decision.head
    assert decision.head.endswith("1 note") and "Notes · 1" in detail
    assert "Check the wording of the Short" in " ".join(decision.brief)
    assert "Check the length" in detail and "A quick caption" in detail


def test_a_passing_video_summary_stays_visible_without_creating_a_note():
    summary = "🔎 Automated video check: no issues found"
    r = _review({"qa_summary": summary})
    detail = review_card.read(review_card.checks(r))
    assert review_card.verdict(r, seen=True).head.endswith("nothing blocks it")
    assert "Check summaries" in detail and summary in detail and "Notes ·" not in detail


def _audited(count=15, disputed=0):
    audits = [{"claim": str(i), "verdict": "untraced" if i < disputed else "traced"} for i in range(count)]
    return _review({"fact_audits": audits, "consensus_confidence": 100.0})


@pytest.mark.parametrize("count,disputed", [(1, 0), (7, 0), (2, 1)])
def test_source_findings_visible_alongside_claim_score(monkeypatch, count, disputed):
    lines = [f"{review_card.UNSETTLED} “Claim {i}” (narration) may say more than its source." for i in range(count)]
    calls = []
    monkeypatch.setattr(source_warn, "card_lines", lambda *a: calls.append(a) or lines)
    r = _audited(disputed=disputed)
    detail = review_card.read(review_card.checks(r))
    assert len(calls) == 1
    assert "all in order" not in detail
    assert f"15 claims checked, {disputed} disputed or hedged (100.0%)" in detail
    suffix = "s" if count > 1 else ""
    assert f"Source check flagged {count} sentence{suffix}." in detail
    assert f"Notes · {count}\n" in detail
    assert all(detail.count(line) == 1 for line in lines)
    assert review_card.verdict(r, seen=True).ok


@pytest.mark.parametrize("message", [
    source_warn.NOT_COMPARED, source_warn.NOT_SHOWN, "2 of 10 sentences were not compared with their sources."
])
def test_source_comparison_gap_is_not_a_clean_bill_of_health(monkeypatch, message):
    monkeypatch.setattr(source_warn, "card_lines", lambda *a: ["⚠️ " + message])
    detail = review_card.read(review_card.checks(_audited()))
    assert "all in order" not in detail
    assert "Source check incomplete or unavailable." in detail
    assert detail.count(message) == 1 and "Notes · 1" in detail


def test_warning_and_incomplete_comparison_are_both_visible(monkeypatch):
    lines = [f"{review_card.UNSETTLED} “Pilgrims came for cooler air.”",
             "⚠️ 3 of 7 sentences were not compared with their sources."]
    monkeypatch.setattr(source_warn, "card_lines", lambda *a: lines)
    detail = review_card.read(review_card.checks(_audited()))
    assert "Source check flagged 1 sentence." in detail
    assert "Source check incomplete or unavailable." in detail
    assert "Notes · 2" in detail


@pytest.mark.parametrize("lines", [[], ["🔎 4 sentences compared with their sources: none says more than they do."]])
def test_clean_or_disabled_source_check_preserves_claim_count(monkeypatch, lines):
    monkeypatch.setattr(source_warn, "card_lines", lambda *a: lines)
    detail = review_card.read(review_card.checks(_audited()))
    assert "Facts: 15 claims checked, all in order (100.0%)" in detail
    assert "Source check flagged" not in detail and "Source check incomplete" not in detail
