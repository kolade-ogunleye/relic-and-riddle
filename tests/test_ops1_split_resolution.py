"""REVIEW-ops0 Info a: scripts/check_lock.py keyed uv.lock's packages by name alone. When uv forks a resolution (one
package locked at two versions for different platforms), the closure kept only one of them and requirements.lock's
entries overwrote each other, so a lock missing one side of the split passed. Keyed by (name, version) now."""
import tomllib

import pytest

from scripts import check_lock

H = {k: "sha256:" + c * 64 for k, c in (("lib", "a"), ("num1", "b"), ("num2", "c"))}

UV_LOCK = f'''
version = 1
requires-python = ">=3.11"
resolution-markers = ["sys_platform == 'win32'", "sys_platform != 'win32'"]

[[package]]
name = "demo"
version = "0.1.0"
source = {{ virtual = "." }}
dependencies = [{{ name = "lib" }}]

[[package]]
name = "lib"
version = "1.0"
source = {{ registry = "https://pypi.org/simple" }}
dependencies = [
    {{ name = "num", version = "1.0", source = {{ registry = "https://pypi.org/simple" }}, marker = "sys_platform == 'win32'" }},
    {{ name = "num", version = "2.0", source = {{ registry = "https://pypi.org/simple" }}, marker = "sys_platform != 'win32'" }},
]
wheels = [{{ url = "https://example.invalid/lib-1.0-py3-none-any.whl", hash = "{H['lib']}" }}]

[[package]]
name = "num"
version = "1.0"
source = {{ registry = "https://pypi.org/simple" }}
resolution-markers = ["sys_platform == 'win32'"]
wheels = [{{ url = "https://example.invalid/num-1.0-py3-none-any.whl", hash = "{H['num1']}" }}]

[[package]]
name = "num"
version = "2.0"
source = {{ registry = "https://pypi.org/simple" }}
resolution-markers = ["sys_platform != 'win32'"]
wheels = [{{ url = "https://example.invalid/num-2.0-py3-none-any.whl", hash = "{H['num2']}" }}]
'''

LINES = {
    "lib": f"lib==1.0 \\\n    --hash={H['lib']}\n",
    "num1": f"num==1.0 ; sys_platform == 'win32' \\\n    --hash={H['num1']}\n",
    "num2": f"num==2.0 ; sys_platform != 'win32' \\\n    --hash={H['num2']}\n",
}


def _root(tmp_path, keep=("lib", "num1", "num2")):
    (tmp_path / "uv.lock").write_text(UV_LOCK, encoding="utf-8", newline="\n")
    (tmp_path / "requirements.txt").write_text("lib==1.0\n", encoding="utf-8", newline="\n")
    (tmp_path / "requirements.lock").write_text("".join(LINES[k] for k in keep), encoding="utf-8", newline="\n")
    return tmp_path


def test_a_split_resolution_keeps_both_versions(tmp_path):
    root = _root(tmp_path)
    assert check_lock.lock_problems(root) == []
    closure = check_lock.production_closure(tomllib.loads(UV_LOCK))
    assert {("num", "1.0"), ("num", "2.0"), ("lib", "1.0")} == set(closure)


@pytest.mark.parametrize("dropped, version", [("num1", "1.0"), ("num2", "2.0")])
def test_a_lock_missing_one_side_of_a_split_is_a_disagreement(tmp_path, dropped, version):
    root = _root(tmp_path, keep=tuple(k for k in LINES if k != dropped))
    problems = check_lock.lock_problems(root)
    assert any(f"num=={version}" in p and "does not hold it" in p for p in problems), problems


def test_a_dependency_naming_no_version_of_a_split_package_is_refused():
    lock = tomllib.loads(UV_LOCK.replace('{ name = "lib" }', '{ name = "num" }'))
    with pytest.raises(ValueError, match="names no version"):
        check_lock.production_closure(lock)
