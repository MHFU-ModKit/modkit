# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from modkit_ci import api_python, git
from modkit_ci.findings import Finding
from modkit_ci.registry import Module

if TYPE_CHECKING:
    from conftest import GitRepo  # the fixture's type; tests are not importable by name

MODULE = Module("m", "pkg", "python", "0.1.0", ("pkg",), (), ("python",), (), (), False)


def tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        target = root / "pkg" / "src" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def run(tmp_path: Path, base: dict[str, str], head: dict[str, str]) -> list[Finding]:
    base_root = tree(tmp_path / "base", base)
    head_root = tree(tmp_path / "head", head)
    return api_python.check(MODULE, base_root, head_root)


def kinds(found: list[Finding]) -> list[tuple[str, str]]:
    return sorted((finding.kind, finding.message.split(":")[0]) for finding in found)


def pkg(body: str) -> dict[str, str]:
    return {"p/__init__.py": body}


def test_same(tmp_path: Path) -> None:
    src = pkg('def f(a):\n    """Doc."""\n')
    assert run(tmp_path, src, src) == []


def test_removed_function(tmp_path: Path) -> None:
    found = run(tmp_path, pkg('def f():\n    """D."""\n'), pkg(""))
    assert kinds(found) == [("break", "p.f")]
    assert found[0].path is None


def test_changed_signature(tmp_path: Path) -> None:
    old = pkg('def f(a):\n    """D."""\n')
    new = pkg('def f(a, b):\n    """D."""\n')
    assert kinds(run(tmp_path, old, new)) == [("break", "p.f")]


def test_optional_param_added(tmp_path: Path) -> None:
    old = pkg('def f(a):\n    """D."""\n')
    new = pkg('def f(a, b=1):\n    """D."""\n')
    assert run(tmp_path, old, new) == []


def test_new_undocumented(tmp_path: Path) -> None:
    found = run(tmp_path, pkg(""), pkg("def g():\n    pass\n"))
    assert kinds(found) == [("doc", "p.g")]
    assert found[0].path == "pkg/src/p/__init__.py"
    assert found[0].line == 1


def test_new_documented(tmp_path: Path) -> None:
    assert run(tmp_path, pkg(""), pkg('def g():\n    """D."""\n')) == []


def test_docstring_removed(tmp_path: Path) -> None:
    found = run(tmp_path, pkg('def f():\n    """D."""\n'), pkg("def f():\n    pass\n"))
    assert kinds(found) == [("doc", "p.f")]
    assert "removed" in found[0].message


def test_old_undocumented_stays(tmp_path: Path) -> None:
    src = pkg("def f():\n    pass\n")
    assert run(tmp_path, src, src) == []


def test_private_ignored(tmp_path: Path) -> None:
    new = pkg("class _C:\n    def m(self):\n        pass\n\ndef _g():\n    pass\n")
    assert run(tmp_path, pkg(""), new) == []


def test_dunder_ignored(tmp_path: Path) -> None:
    new = pkg('class C:\n    """D."""\n\n    def __repr__(self):\n        return ""\n')
    assert run(tmp_path, pkg(""), new) == []


def test_all_hides(tmp_path: Path) -> None:
    new = pkg('__all__ = ["f"]\n\ndef f():\n    """D."""\n\ndef g():\n    pass\n')
    assert run(tmp_path, pkg(""), new) == []


def test_all_exposes(tmp_path: Path) -> None:
    new = pkg('__all__ = ["_g"]\n\ndef _g():\n    pass\n')
    assert kinds(run(tmp_path, pkg(""), new)) == [("doc", "p._g")]


def test_method_needs_doc(tmp_path: Path) -> None:
    new = pkg('class C:\n    """D."""\n\n    def m(self):\n        pass\n')
    old = pkg('class C:\n    """D."""\n')
    assert kinds(run(tmp_path, old, new)) == [("doc", "p.C.m")]


def test_attributes_need_no_doc(tmp_path: Path) -> None:
    new = pkg(
        "from dataclasses import dataclass\n\nLIMIT = 3\n\n@dataclass\nclass P:\n"
        '    """D."""\n\n    x: int\n    y: int = 0\n\n    z = 1\n'
    )
    assert run(tmp_path, pkg(""), new) == []


def test_attribute_removal_breaks(tmp_path: Path) -> None:
    found = run(tmp_path, pkg("LIMIT = 3\n"), pkg(""))
    assert kinds(found) == [("break", "p.LIMIT")]


def test_class_attribute_removal_breaks(tmp_path: Path) -> None:
    old = pkg('class C:\n    """D."""\n\n    x: int = 1\n')
    new = pkg('class C:\n    """D."""\n')
    assert kinds(run(tmp_path, old, new)) == [("break", "p.C.x")]


def test_new_package(tmp_path: Path) -> None:
    head = {**pkg(""), "q/__init__.py": '"""Q."""\n', "q/mod.py": "def f():\n    pass\n"}
    assert kinds(run(tmp_path, pkg(""), head)) == [("doc", "q.mod"), ("doc", "q.mod.f")]


def test_package_removed(tmp_path: Path) -> None:
    found = run(tmp_path, {**pkg(""), "q/__init__.py": ""}, pkg(""))
    assert [(finding.kind, "q" in finding.message) for finding in found] == [("break", True)]


def test_alias_not_public(tmp_path: Path) -> None:
    base = {**pkg('"""P."""\n'), "p/m.py": '"""M."""\n\ndef f():\n    """D."""\n'}
    head = {**base, "p/__init__.py": '"""P."""\n\nfrom p.m import f\n'}
    assert run(tmp_path, base, head) == []


TWO = 'def f():\n    """D."""\n\n\nclass C:\n    """D."""\n\n    def m(self):\n        """D."""\n'


def test_left_all_breaks(tmp_path: Path) -> None:
    found = run(tmp_path, pkg(TWO), pkg('__all__ = ["f"]\n\n' + TWO))
    assert kinds(found) == [("break", "p.C")]  # its method is not named again
    assert "private" in found[0].message
    assert (found[0].path, found[0].line) == ("pkg/src/p/__init__.py", 7)


def test_moved_to_a_base_class(tmp_path: Path) -> None:
    base = '"""P."""\n\n\nclass B:\n    """D."""\n\n    def m(self):\n        """D."""\n'
    head = base + '\n\nclass C(B):\n    """D."""\n'
    assert run(tmp_path, pkg(base + base[8:].replace("B", "C")), pkg(head)) == []


def test_reexport_left_all(tmp_path: Path) -> None:
    sub = {"p/m.py": '"""M."""\n\ndef f():\n    """D."""\n'}
    base = {**pkg('"""P."""\n\n__all__ = ["f"]\n\nfrom p.m import f\n'), **sub}
    head = {**pkg('"""P."""\n\n__all__ = ["K"]\n\nfrom p.m import f\n\nK = 1\n'), **sub}
    found = run(tmp_path, base, head)
    assert kinds(found) == [("break", "p.f")]
    assert (found[0].path, found[0].line) == ("pkg/src/p/__init__.py", 5)


def test_unpacked_removal_breaks(tmp_path: Path) -> None:
    assert kinds(run(tmp_path, pkg("A, B = 1, 2\n"), pkg("A = 1\n"))) == [("break", "p.B")]


def test_unpacked_left_all(tmp_path: Path) -> None:
    found = run(tmp_path, pkg("A, B = 1, 2\n"), pkg('__all__ = ["A"]\n\nA, B = 1, 2\n'))
    assert kinds(found) == [("break", "p.B")]
    assert found[0].line == 3


def test_unpacked_class(tmp_path: Path) -> None:
    old = pkg('class C:\n    """D."""\n\n    x, y = 1, 2\n')
    new = pkg('class C:\n    """D."""\n\n    x = 1\n')
    assert kinds(run(tmp_path, old, new)) == [("break", "p.C.y")]


def test_unpacked_names_only(tmp_path: Path) -> None:
    old = pkg('D = {}\nD["k"], (E, *F) = 1, (2, 3)\n')
    assert kinds(run(tmp_path, old, pkg("D = {}\n"))) == [("break", "p.E"), ("break", "p.F")]


def test_public_objects(tmp_path: Path) -> None:
    body = (
        '"""P."""\n\nK = 1\n\ndef f():\n    """D."""\n\ndef g():\n    pass\n\ndef _h():\n    pass\n'
    )
    root = tree(tmp_path / "r", pkg(body))
    got = {path: documented for path, _, documented in api_python.public_objects(root, MODULE)}
    assert got == {"p": True, "p.f": True, "p.g": False}


NEW_MODULE = Module("n", "new", "python", "0.1.0", ("new",), (), ("python",), (), (), False)
OLD_SRC = "old/src/oldpkg"
NEW_SRC = "new/src/newpkg"
MOVED_BODY = '"""M."""\n\n\ndef f(a):\n    """D."""\n' + "    return a\n" * 12


def moved(repo: GitRepo, head_body: str) -> list[Finding]:
    """Move oldpkg/mod.py (a module with no `api` key) to newpkg/mod.py and check both owners."""
    base = repo.commit(
        {f"{OLD_SRC}/__init__.py": '"""O."""\n', f"{OLD_SRC}/mod.py": MOVED_BODY},
        "feat(repo): base",
    )
    repo.commit(
        {
            f"{OLD_SRC}/mod.py": None,
            f"{NEW_SRC}/__init__.py": '"""N."""\n',
            f"{NEW_SRC}/mod.py": head_body,
        },
        "refactor(repo): move",
    )
    renames = git.renames(base)
    assert renames[f"{NEW_SRC}/mod.py"] == f"{OLD_SRC}/mod.py"
    base_root = git.materialize(base, repo.path.parent / "base")
    return api_python.check(NEW_MODULE, base_root, repo.path, renames)


def test_moved_clean(git_repo: GitRepo) -> None:
    assert moved(git_repo, MOVED_BODY) == []


def test_moved_old_owner_breaks(git_repo: GitRepo) -> None:
    moved(git_repo, MOVED_BODY)
    old_module = Module("o", "old", "python", "0.1.0", ("old",), (), ("python",), (), (), False)
    base_root = git.materialize(git_repo.git("rev-parse", "HEAD~1"), git_repo.path.parent / "b2")
    found = api_python.check(old_module, base_root, git_repo.path, git.renames("HEAD~1"))
    assert kinds(found) == [("break", "oldpkg.mod")]


def test_moved_signature_break(git_repo: GitRepo) -> None:
    found = moved(git_repo, MOVED_BODY.replace("def f(a)", "def f(a, b)"))
    assert [(finding.kind, finding.module) for finding in found] == [("break", "n")]
    assert "f" in found[0].message


def test_moved_new_undocumented(git_repo: GitRepo) -> None:
    found = moved(git_repo, MOVED_BODY + "\n\ndef g():\n    pass\n")
    assert kinds(found) == [("doc", "newpkg.mod.g")]
    assert found[0].path == f"{NEW_SRC}/mod.py"


def test_moved_left_all(git_repo: GitRepo) -> None:
    head = MOVED_BODY.replace('"""M."""\n', '"""M."""\n\n__all__ = ["g"]\n')
    found = moved(git_repo, head + '\n\ndef g():\n    """D."""\n')
    assert kinds(found) == [("break", "newpkg.mod.f")]
