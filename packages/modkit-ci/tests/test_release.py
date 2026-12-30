# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The asset legs of a release run: unfinished releases, dispatch."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from modkit_ci import bundle, cli, registry, release
from modkit_ci.registry import Registry


def _reg(root: Path) -> Registry:
    return registry.load(root)


def _leg(module: str, tag: str, **needs: bool) -> dict[str, object]:
    return {"module": module, "tag": tag, "make": False, "gl": False} | needs


def _complete(reg: Registry) -> release.ListAssets:
    def assets_of(tag: str) -> list[str]:
        module = next(mod for mod in reg.modules if bundle.tag(mod) == tag)
        return [bundle.docs_name(module), "x.whl", "mhfu_framework-0.1.0.zip"]

    return assets_of


def test_unfinished_release_is_planned(registry_root: Path) -> None:
    reg = _reg(registry_root)

    def assets_of(tag: str) -> list[str] | None:
        return {"alpha-v0.1.0": ["modkit-docs-alpha-v0.1.0.zip"], "beta-v0.1.0": None}.get(
            tag, _complete(reg)(tag)
        )

    assert release.unfinished(reg, assets_of) == [_leg("alpha", "alpha-v0.1.0")]


def test_new_releases_are_unfinished(registry_root: Path) -> None:
    reg = _reg(registry_root)
    legs = release.unfinished(reg, lambda tag: [])
    assert [(leg["module"], leg["tag"]) for leg in legs] == [
        (module.name, bundle.tag(module)) for module in reg.modules
    ]


def test_finished_releases_are_not_planned(registry_root: Path) -> None:
    reg = _reg(registry_root)
    assert release.unfinished(reg, _complete(reg)) == []


def test_cli_push(registry_root: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    out = tmp_path / "out"
    monkeypatch.setenv(bundle.ENV_OUTPUT, str(out))
    monkeypatch.chdir(registry_root)
    monkeypatch.setattr(release, "gh_assets", lambda tag: [] if tag == "alpha-v0.1.0" else None)
    assert cli.main(["release-plan"]) == 0
    assert out.read_text() == (
        'modules=[{"module":"alpha","tag":"alpha-v0.1.0","make":false,"gl":false}]\n'
    )


def test_dispatch_uses_manifest_tag_or_given(registry_root: Path) -> None:
    reg = _reg(registry_root)
    assert release.dispatched(reg, "alpha", None) == [_leg("alpha", "alpha-v0.1.0")]
    assert release.dispatched(reg, "packages/alpha", "alpha-v0.0.9")[0]["tag"] == "alpha-v0.0.9"
    with pytest.raises(release.ReleaseError):
        release.dispatched(reg, "alpha", "beta-v0.1.0")


def test_cli_dispatch_writes_modules(
    registry_root: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    monkeypatch.setenv(bundle.ENV_OUTPUT, str(out))
    monkeypatch.chdir(registry_root)
    assert cli.main(["release-plan", "--module", "alpha"]) == 0
    assert out.read_text() == (
        'modules=[{"module":"alpha","tag":"alpha-v0.1.0","make":false,"gl":false}]\n'
    )


def test_cli_unknown_module(registry_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(registry_root)
    assert cli.main(["release-plan", "--module", "nope"]) == 1


def test_blender_needs_libraries(registry_root: Path) -> None:
    reg = _reg(registry_root)
    assert bundle.needs(reg, reg.get("framework")) == {"make": True, "gl": False}
    assert bundle.needs(reg, reg.get("alpha")) == {"make": False, "gl": False}


def test_carried_module_leg_needs_make(tmp_path: Path) -> None:
    root = tmp_path / "family"
    shutil.copytree(Path(__file__).parent / "fixtures" / "family", root)
    reg = _reg(root)
    assert release.dispatched(reg, "mod-a", "mod-a-v0.1.1") == [
        _leg("mod-a", "mod-a-v0.1.1", make=True)
    ]
    assert bundle.needs(reg, reg.get("mod-b")) == {"make": True, "gl": False}
    assert release.dispatched(reg, "mod-b", None) == [_leg("mod-b", "mod-b-v0.3.0", make=True)]
