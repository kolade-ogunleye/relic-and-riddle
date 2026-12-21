"""rc86 bot fixes 1, fix round 1, R6: an installed package's error is never taken for the program's own sentence.

`refusal_of` shows the operator the message of a ValueError raised by this program's own code, and took "own" to
mean "under the checkout". Development and production keep their `.venv` inside the checkout, so a library's
ValueError (requests' MissingSchema and InvalidURL, PIL's) was shown as the operator's sentence, address and all
(review experiment E4). The tests' interpreter lives outside the tree, so no test saw it. Here a module is placed
under a temporary checkout's `.venv/Lib/site-packages` (never in the real tree) and the checkout is pointed there."""
import importlib.util
import sys

import pytest

from src import operator_jobs

LIBRARY = ("def get(url):\n"
           "    raise ValueError(f\"Invalid URL {url!r}: No scheme supplied. Perhaps you meant https://{url}?\")\n")
OWN = "def refuse():\n    raise ValueError(\"Unknown topic number\")\n"


def _load(path, name, source):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8", newline="\n")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _raised(call, *args):
    try:
        call(*args)
    except ValueError as error:
        return error
    raise AssertionError("it did not raise")


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A temporary checkout: operator_jobs believes it lives in <tmp>/checkout/src."""
    root = tmp_path / "checkout"
    (root / "src").mkdir(parents=True)
    monkeypatch.setattr(operator_jobs, "__file__", str(root / "src" / "operator_jobs.py"))
    yield root
    for name in [n for n in sys.modules if n.startswith("rc86fix1_")]:
        sys.modules.pop(name, None)


@pytest.mark.parametrize("folder", [".venv/Lib/site-packages", ".venv/lib/python3.11/site-packages", ".venv/tools",
                                    "vendor/site-packages", "venv/Lib/site-packages"])
def test_a_package_installed_inside_the_checkout_is_not_the_program_s_own_code(checkout, folder):
    library = _load(checkout.joinpath(*folder.split("/")) / "rc86fix1_lib.py", "rc86fix1_lib", LIBRARY)
    error = _raised(library.get, "api.example.org/bot123:SECRET/getFile")
    assert operator_jobs.refusal_of(error) == ""                      # the tip: the library's text, with the address
    shown = operator_jobs.failure_words(error)
    assert shown == operator_jobs.NOT_SAID and "SECRET" not in shown and "Invalid URL" not in shown


def test_the_same_checkout_s_own_module_still_refuses_in_its_own_words(checkout):
    """The control: the temporary checkout is taken for the program's own, so the exclusion is what is measured."""
    own = _load(checkout / "src" / "rc86fix1_own.py", "rc86fix1_own", OWN)
    assert operator_jobs.refusal_of(_raised(own.refuse)) == "Unknown topic number"
    scripts = _load(checkout / "scripts" / "rc86fix1_script.py", "rc86fix1_script", OWN)
    assert operator_jobs.refusal_of(_raised(scripts.refuse)) == "Unknown topic number"


def test_the_real_tree_s_own_refusals_are_unchanged():
    from src import control
    from pathlib import Path
    error = _raised(control._topic_asset_dir, Path("x"), "a/b")
    assert operator_jobs.refusal_of(error) == "Use a topic number or ID from /photos"
