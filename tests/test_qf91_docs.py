"""QF-91: the docs say what the code does. One check per corrected line, the README's test count equal to
`pytest --collect-only -q` (CI checks it on its own collection), and PROJECT.md indexing every module."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")


def _count():
    from scripts import test_count
    return test_count


def test_the_readme_count_is_marked_and_ci_checks_it_against_the_collection():
    tc = _count()
    assert tc.readme_count(README) > 1203
    assert "1,203 tests" not in README
    workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    steps = workflow.split("\n      - ")
    step = next(s for s in steps if "scripts/test_count.py --check" in s)
    assert "if: matrix.shard == 1" in step and '"$RUNNER_TEMP/shard/collected.txt"' in step
    collect = next(i for i, s in enumerate(steps) if "pytest --collect-only -q >" in s)
    assert steps.index(step) > collect                      # it reads the collection CI already made


ENFORCED = "(startsWith(github.ref_name, 'claude/qf-ci-int') || github.ref_name == 'remediation/baseline')"


def _steps():
    workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    return workflow.split("\n      - ")


def test_the_count_is_enforced_only_on_integration_and_baseline_refs():
    """Review O3: streams never touch the README line (no merge conflicts); what ships is checked exactly."""
    steps = _steps()
    check = next(s for s in steps if "scripts/test_count.py --check" in s)
    notice = next(s for s in steps if "scripts/test_count.py --notice" in s)
    assert f"if: matrix.shard == 1 && {ENFORCED}" in check
    assert f"if: matrix.shard == 1 && !{ENFORCED}" in notice
    assert '"$RUNNER_TEMP/shard/collected.txt"' in notice


def test_a_stream_ref_gets_a_notice_that_never_fails(tmp_path, monkeypatch, capsys):
    tc = _count()
    readme = tmp_path / "README.md"
    readme.write_text("x <!-- test-count -->1,203<!-- /test-count --> tests", encoding="utf-8")
    monkeypatch.setattr(tc, "README", readme)
    out = tmp_path / "collected.txt"
    out.write_text("5000 tests collected in 9.9s\n", encoding="utf-8")
    assert tc.main(["--notice", str(out)]) == 0
    printed = capsys.readouterr().out
    assert printed.startswith("::notice") and "collected 5,000; README says 1,203" in printed
    assert "1,203" in readme.read_text(encoding="utf-8")          # nothing written


def test_write_refuses_on_windows_without_a_collection_file(tmp_path, monkeypatch, capsys):
    tc = _count()
    readme = tmp_path / "README.md"
    readme.write_text("x <!-- test-count -->1,203<!-- /test-count --> tests", encoding="utf-8")
    monkeypatch.setattr(tc, "README", readme)
    monkeypatch.setattr(tc, "collect", lambda: pytest.fail("collected on the local machine"))
    monkeypatch.setattr(tc.sys, "platform", "win32")
    assert tc.main(["--write"]) == 2
    assert "shard-1/collected.txt" in capsys.readouterr().out
    assert "1,203" in readme.read_text(encoding="utf-8")
    out = tmp_path / "collected.txt"
    out.write_text("5000 tests collected in 9.9s\n", encoding="utf-8")
    assert tc.main(["--write", str(out)]) == 0                  # a CI collection file is accepted on Windows
    assert "5,000" in readme.read_text(encoding="utf-8")
    monkeypatch.setattr(tc.sys, "platform", "linux")
    monkeypatch.setattr(tc, "collect", lambda: "4242 tests collected in 1s\n")
    assert tc.main(["--write"]) == 0                            # CI's own platform may collect itself
    assert "4,242" in readme.read_text(encoding="utf-8")


def test_the_check_failure_names_the_ci_artifact(tmp_path, monkeypatch, capsys):
    tc = _count()
    readme = tmp_path / "README.md"
    readme.write_text("x <!-- test-count -->1,203<!-- /test-count --> tests", encoding="utf-8")
    monkeypatch.setattr(tc, "README", readme)
    out = tmp_path / "collected.txt"
    out.write_text("5000 tests collected in 9.9s\n", encoding="utf-8")
    assert tc.main(["--check", str(out)]) == 1
    assert "--write <collected.txt from this CI run's shard-1 artifact" in capsys.readouterr().out


@pytest.mark.parametrize("text, expected", [
    ("a.py::t\n\n4242 tests collected in 12.30s\n", 4242),
    ("1 test collected in 0.1s", 1),
    ("4000/4242 tests collected (242 deselected) in 3s", 4000),
])
def test_the_count_is_read_from_pytest_output(text, expected):
    assert _count().collected(text) == expected


def test_a_stale_count_fails_the_check(tmp_path, monkeypatch, capsys):
    tc = _count()
    readme = tmp_path / "README.md"
    readme.write_text("x <!-- test-count -->1,203<!-- /test-count --> tests", encoding="utf-8")
    monkeypatch.setattr(tc, "README", readme)
    out = tmp_path / "collected.txt"
    out.write_text("5000 tests collected in 9.9s\n", encoding="utf-8")
    assert tc.main(["--check", str(out)]) == 1
    assert "README.md says 1,203 tests; the suite collects 5,000" in capsys.readouterr().out
    assert tc.main(["--write", str(out)]) == 0
    assert tc.main(["--check", str(out)]) == 0
    assert "<!-- test-count -->5,000<!-- /test-count -->" in readme.read_text(encoding="utf-8")


def test_project_md_indexes_every_module():
    project = (ROOT / "PROJECT.md").read_text(encoding="utf-8")
    listed = set(re.findall(r"^\| `src/([\w]+\.py)` \|", project, re.MULTILINE))
    modules = {p.name for p in (ROOT / "src").glob("*.py")}
    assert modules - listed == set(), "add these modules to PROJECT.md's index"
    assert listed - modules == set(), "PROJECT.md lists modules that no longer exist"
    for section in ("## Stack", "## Build and run", "## Test targets", "## Architecture index"):
        assert section in project


@pytest.mark.parametrize("stale, current, path", [
    ("Reels at 12:00 and 19:00", "one Reel a day, alternating between 12:00 and 19:00", "README.md"),
    ("2.5D parallax", "pan-and-zoom", "README.md"),
    ("Only clips the operator supplies", "archive film from the Internet Archive and Europeana", "README.md"),
    ("it reports and repairs nothing.", "for up to two corrected\n> renders (three passes) before review",
     "docs/implementation-status.md"),
    ("for one corrected render", "for up to two corrected renders (three passes)", "README.md"),
    ("for one corrected render", "for up to two corrected renders (three passes)", "main.py"),
    ("2.5D parallax (\"3D photo\") camera moves", "a subpixel pan-and-zoom (Ken Burns)", "src/parallax.py"),
])
def test_each_corrected_line(stale, current, path):
    text = (ROOT / path).read_text(encoding="utf-8")
    assert stale not in text and current in text


def test_the_corrected_lines_match_the_code():
    from src import config
    from src import post_schedule
    assert config.REEL_POST_TIMES == ["12:00", "19:00"] or "REEL_POST_TIMES" in README
    assert "one a day, alternating" in post_schedule.__doc__
    parallax = (ROOT / "src" / "parallax.py").read_text(encoding="utf-8")
    assert '"mode": "subpixel_optical_ken_burns"' in parallax          # the clip is the flat move
    assert (ROOT / "src" / "archive_film.py").is_file()
    assert "Self-healing" in (ROOT / "main.py").read_text(encoding="utf-8")


def test_retired_footage_sources_are_marked_and_not_credited():
    sources = (ROOT / "docs" / "sources.md").read_text(encoding="utf-8")
    assert "## Pexels: retired, not used" in sources and "## Pixabay: retired, not used" in sources
    footage_tests = (ROOT / "tests" / "test_footage.py").read_text(encoding="utf-8")
    assert '"provider": "pexels"' not in footage_tests
    assert not re.search(r"pexels|pixabay", "\n".join(p.read_text(encoding="utf-8").lower()
                                                     for p in (ROOT / "src").glob("*.py")))


def test_the_self_healing_pass_count_matches_the_code():
    """Review O5: three passes, so up to two corrected renders."""
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "for attempt in (1, 2, 3):" in source and "if not feedback or attempt == 3:" in source


def test_no_project_md_row_is_cut_at_a_list():
    project = (ROOT / "PROJECT.md").read_text(encoding="utf-8")
    rows = [ln for ln in project.splitlines() if ln.startswith("| `src/")]
    assert rows and not [r for r in rows if re.search(r":\s*\d+\.\s*\|$", r)]
