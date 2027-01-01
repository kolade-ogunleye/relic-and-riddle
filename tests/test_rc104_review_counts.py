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
