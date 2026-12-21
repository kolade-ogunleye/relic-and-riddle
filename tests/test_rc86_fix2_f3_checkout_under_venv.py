"""rc86 bot fixes 1, fix round 2, F3: a checkout kept under a folder named like an installed-package folder.

Fix round 1 (R6) stopped taking a package installed inside the checkout for the program's own code, and looked for
the folder names (`.venv`, `venv`, `site-packages`, `dist-packages`) in every part of the absolute path, the folders
above the checkout included. With the checkout itself under such a folder every refusal of the program's own became
"": each "Unknown topic number" would have read "Something went wrong inside the bot" (the second review's probe, 5
of 5 names). The names are looked for below the checkout only."""
import pytest

from src import operator_jobs
from tests.test_rc86_fix1_r6_installed_packages import LIBRARY, OWN, _load, _raised

NAMES = ["venv", ".venv", "VENV", "site-packages", "dist-packages"]


@pytest.fixture
def under(tmp_path, monkeypatch):
    """operator_jobs believes its checkout is <tmp>/<name>/checkout."""
    def place(name):
        root = tmp_path / name / "checkout"
        (root / "src").mkdir(parents=True)
        monkeypatch.setattr(operator_jobs, "__file__", str(root / "src" / "operator_jobs.py"))
        return root
    return place


@pytest.mark.parametrize("name", NAMES)
def test_own_code_keeps_its_sentence_whatever_the_folders_above_the_checkout_are_called(under, name):
    root = under(name)
    tag = "rc86fix2_" + "".join(c for c in name.lower() if c.isalnum())
    own = _load(root / "src" / f"{tag}_own.py", f"{tag}_own", OWN)
    assert operator_jobs.refusal_of(_raised(own.refuse)) == "Unknown topic number"     # the tip: ""
    entry = _load(root / "main.py", f"{tag}_main", OWN)
    assert operator_jobs.refusal_of(_raised(entry.refuse)) == "Unknown topic number"   # the tip: ""
    assert operator_jobs.failure_words(_raised(own.refuse)) == "Unknown topic number"


@pytest.mark.parametrize("name", NAMES)
def test_a_package_installed_inside_such_a_checkout_is_still_not_its_own_code(under, name):
    root = under(name)
    tag = "rc86fix2_" + "".join(c for c in name.lower() if c.isalnum())
    library = _load(root / ".venv" / "Lib" / "site-packages" / f"{tag}_lib.py", f"{tag}_lib", LIBRARY)
    error = _raised(library.get, "api.example.org/bot123:SECRET/getFile")
    assert operator_jobs.refusal_of(error) == "" and operator_jobs.failure_words(error) == operator_jobs.NOT_SAID


def test_code_outside_the_checkout_is_never_its_own(under, tmp_path):
    under("work")
    other = _load(tmp_path / "elsewhere" / "src" / "rc86fix2_other.py", "rc86fix2_other", OWN)
    assert operator_jobs.refusal_of(_raised(other.refuse)) == ""
