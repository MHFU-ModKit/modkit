# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Python API breaks and missing docstrings, via griffe."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import griffe

from modkit_ci.findings import Finding
from modkit_ci.registry import Module


def _unpacked(body: list[ast.stmt]) -> Iterator[tuple[str, ast.Assign]]:
    """(name, statement) for each name a tuple assignment in `body` binds."""
    for stmt in body:
        if not isinstance(stmt, ast.Assign):
            continue
        targets = [target for target in stmt.targets if isinstance(target, (ast.Tuple, ast.List))]
        for name in (node for target in targets for node in ast.walk(target)):
            if isinstance(name, ast.Name) and isinstance(name.ctx, ast.Store):
                yield name.id, stmt


def _bind_unpacked(node: ast.AST | griffe.ObjectNode, owner: griffe.Module | griffe.Class) -> None:
    if not isinstance(node, (ast.Module, ast.ClassDef)):
        return
    for name, stmt in _unpacked(node.body):
        if name not in owner.members:
            attribute = griffe.Attribute(name, lineno=stmt.lineno, endlineno=stmt.end_lineno)
            owner.set_member(name, attribute)


class _Unpacked(griffe.Extension):
    """Names a tuple assignment binds (`A, B = 1, 2`), which griffe leaves out, as attributes."""

    def on_module_members(
        self, *, node: ast.AST | griffe.ObjectNode, mod: griffe.Module, **kwargs: Any
    ) -> None:
        """Bind a module's unpacked names."""
        _bind_unpacked(node, mod)

    def on_class_members(
        self, *, node: ast.AST | griffe.ObjectNode, cls: griffe.Class, **kwargs: Any
    ) -> None:
        """Bind a class's unpacked names."""
        _bind_unpacked(node, cls)


def _load_package(package: str, src: Path) -> griffe.Module:
    """`package` from the `src` directory, read statically."""
    loaded = griffe.load(
        package,
        search_paths=[src],
        allow_inspection=False,
        extensions=griffe.load_extensions(_Unpacked()),
    )
    assert isinstance(loaded, griffe.Module)
    return loaded


def _load(root: Path, module: Module, package: str) -> griffe.Module:
    return _load_package(package, root / module.path / "src")


def _try_load(root: Path, module: Module, package: str) -> griffe.Module | None:
    if package not in module.packages(root):
        return None
    return _load(root, module, package)


def _public(obj: griffe.Object) -> Iterator[griffe.Object | griffe.Alias]:
    """Public members below `obj`, depth first, re-exports too; aliases and private containers
    are not entered."""
    for name, member in sorted(obj.members.items()):
        if (name.startswith("__") and name.endswith("__")) or not member.is_public:
            continue
        yield member
        if isinstance(member, griffe.Object):
            yield from _public(member)


def _walk(obj: griffe.Object) -> Iterator[griffe.Object]:
    """Public objects below `obj`, re-exports left out."""
    return (member for member in _public(obj) if isinstance(member, griffe.Object))


def _has_docstring(obj: griffe.Object) -> bool:
    return obj.docstring is not None and bool(obj.docstring.value.strip())


def _objects(top: griffe.Module) -> Iterator[tuple[str, griffe.Object, bool]]:
    """The doc rule's objects: public ones without attributes (the break check keeps those)."""
    for obj in (top, *_walk(top)):
        if obj.is_attribute:
            continue
        yield obj.path, obj, _has_docstring(obj)


def public_objects(root: Path, module: Module) -> Iterator[tuple[str, griffe.Object, bool]]:
    """Documentable public objects (no attributes) as (path, object, has_docstring)."""
    for package in module.packages(root):
        yield from _objects(_load(root, module, package))


def _file(obj: griffe.Object | griffe.Alias) -> Path | None:
    """The file that binds `obj`'s name; an alias's is its importer's."""
    owner = obj.parent if isinstance(obj, griffe.Alias) else obj
    path = owner.filepath if owner is not None else None
    return path if isinstance(path, Path) else None


def _where(obj: griffe.Object | griffe.Alias, head_root: Path) -> tuple[str | None, int | None]:
    """The name's place in the head tree; none for an object that only the base has."""
    path = _relative(obj, head_root)
    if path is None:
        return None, None
    return path, obj.alias_lineno if isinstance(obj, griffe.Alias) else obj.lineno


def _describe(breakage: griffe.Breakage) -> str:
    details = f" ({breakage.details})" if breakage.details else ""
    return f"{breakage.obj.path}: {breakage.kind.value}{details}"


def _turned_private(
    old: griffe.Module, new: griffe.Module
) -> Iterator[griffe.Object | griffe.Alias]:
    """Names `old` has public and `new` keeps private, the outermost of each (griffe reports
    only removals)."""
    before, after = (
        {member.path[len(top.path) + 1 :] for member in _public(top)} for top in (old, new)
    )
    gone = before - after
    for name in sorted(gone):
        if name.rpartition(".")[0] in gone:
            continue
        try:
            member = new[name]
        except KeyError:
            continue  # removed, which griffe reports
        if not (isinstance(member, griffe.Alias) and member.inherited):
            yield member


def _breaks(
    old: griffe.Module, new: griffe.Module
) -> Iterator[tuple[griffe.Object | griffe.Alias, str]]:
    """Each break as (the head object, its message)."""
    for breakage in griffe.find_breaking_changes(old, new):
        yield breakage.obj, _describe(breakage)
    for obj in _turned_private(old, new):
        yield obj, f"{obj.path}: Public object became private"


def _dotted(path: str) -> tuple[str, str] | None:
    """(`<owner path>/src`, dotted module name) of a `.py` file under a src directory."""
    src, found, rest = path.partition("/src/")
    if not found or not rest.endswith(".py"):
        return None
    parts = rest[: -len(".py")].split("/")
    if parts[-1] == "__init__":
        parts.pop()
    return (f"{src}/src", ".".join(parts)) if parts else None


def _modules(top: griffe.Module) -> Iterator[griffe.Module]:
    """`top` and the modules below it, private ones too."""
    yield top
    for _, member in sorted(top.members.items()):
        if not member.is_alias and member.is_module:
            assert isinstance(member, griffe.Module)
            yield from _modules(member)


def _relative(obj: griffe.Object | griffe.Alias, root: Path) -> str | None:
    path = _file(obj)
    if path is None or not path.resolve().is_relative_to(root.resolve()):
        return None
    return path.resolve().relative_to(root.resolve()).as_posix()


@dataclass(frozen=True)
class _Moved:
    """A head module and the base module its file was renamed from."""

    old: griffe.Module
    new: griffe.Module

    def contains(self, obj: griffe.Object | griffe.Alias) -> bool:
        """Whether `obj`'s name is bound in the moved file (on either side)."""
        return _file(obj) in (self.old.filepath, self.new.filepath)

    def before(self) -> dict[str, bool]:
        """The old file's objects by their new path, with their doc state."""
        return {
            self.new.path + obj_path[len(self.old.path) :]: documented
            for obj_path, obj, documented in _objects(self.old)
            if self.contains(obj)
        }


def _moved(
    top: griffe.Module, base_root: Path, head_root: Path, renames: dict[str, str]
) -> Iterator[_Moved]:
    """The modules of `top` whose file was renamed from a `.py` under some src directory."""
    loaded: dict[tuple[str, str], griffe.Module] = {}
    for new in _modules(top):
        rel = _relative(new, head_root)
        origin = _dotted(renames[rel]) if rel in renames else None
        if origin is None:
            continue
        src, dotted = origin
        package = dotted.split(".")[0]
        if (src, package) not in loaded:
            loaded[src, package] = _load_package(package, base_root / src)
        old = (
            loaded[src, package][dotted.removeprefix(package).lstrip(".")]
            if "." in dotted
            else loaded[src, package]
        )
        assert isinstance(old, griffe.Module)
        yield _Moved(old, new)


def check(
    module: Module, base_root: Path, head_root: Path, renames: dict[str, str] | None = None
) -> list[Finding]:
    """Breaks and doc findings of `module` between two trees.

    `renames` (head path -> base path) compares a moved file with its old self.
    """
    out: list[Finding] = []
    for package in sorted({*module.packages(base_root), *module.packages(head_root)}):
        old = _try_load(base_root, module, package)
        new = _try_load(head_root, module, package)
        if new is None:
            out.append(Finding(module.name, "break", f"package {package} was removed"))
            continue
        before = {obj_path: documented for obj_path, _, documented in _objects(old)} if old else {}
        breaks = list(_breaks(old, new)) if old else []
        for moved in _moved(new, base_root, head_root, renames or {}):
            before.update(moved.before())
            breaks += [pair for pair in _breaks(moved.old, moved.new) if moved.contains(pair[0])]
        for obj, message in breaks:
            path, line = _where(obj, head_root)
            out.append(Finding(module.name, "break", message, path, line))
        for obj_path, obj, documented in _objects(new):
            if documented:
                continue
            if obj_path not in before:
                msg = f"{obj_path}: new public object without a docstring"
            elif before[obj_path]:
                msg = f"{obj_path}: docstring removed"
            else:
                continue
            path, line = _where(obj, head_root)
            out.append(Finding(module.name, "doc", msg, path, line))
    return out
