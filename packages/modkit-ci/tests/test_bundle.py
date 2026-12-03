# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Release tags, bundle layouts, wheel commands, the Blender pin and release titles."""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import tarfile
import zipfile
from collections.abc import Sequence
from pathlib import Path

import pytest
from modkit_ci import bundle, cli, commits, docs, licences, registry
from modkit_ci.registry import CONFIG, MANIFEST, Module, Registry

FAMILY = Path(__file__).parent / "fixtures" / "family"

LAYOUT = [
    "LICENSES/BSD-3-Clause.txt",
    "LICENSES/MIT.txt",
    "PSP/PLUGINS/mhfu_framework/mhfu_boot.prx",
    "PSP/PLUGINS/mhfu_framework/mhfu_framework.prx",
    "PSP/PLUGINS/mhfu_framework/plugin.ini",
    "PSP/PLUGINS/mhfu_framework/mods/lib/mhfu_port.lua",
    "sdk/examples/a.lua",
    "sdk/examples/b.lua",
    "sdk/meta/addresses.gen.lua",
    "sdk/meta/mhfu.d.lua",
    "sdk/modules.json",
    "THIRD_PARTY_NOTICES.txt",
]


NOTICES = """
[[component]]
name = "Lib"
source = "https://example.org"
spdx = "BSD-3-Clause"
text = true
libs = ["lib"]
copyright = ["Copyright (c) 2000 Someone"]
"""


def _load(root: Path) -> Registry:
    return registry.load(root)


def _fake_framework(root: Path) -> Path:
    config = json.loads((root / CONFIG).read_text(encoding="utf-8"))
    config["packages"]["framework"]["x-modkit"]["lua"] = ["framework/lua/meta", "framework/lua/lib"]
    (root / CONFIG).write_text(json.dumps(config), encoding="utf-8")
    (root / "framework" / "plugin.ini").write_text("[games]\n", encoding="utf-8")
    lua = root / "framework" / "lua"
    for rel in ("lib/_prelude.lua", "lib/mhfu_port.lua", "meta/mhfu.d.lua", "meta/notes.txt"):
        (lua / rel).parent.mkdir(parents=True, exist_ok=True)
        (lua / rel).write_text(rel, encoding="utf-8")
    for name in ("a", "b"):
        (lua / "examples").mkdir(exist_ok=True)
        (lua / "examples" / f"{name}.lua").write_text(name, encoding="utf-8")
    return _fake_build(root)


def _fake_build(root: Path) -> Path:
    (root / "LICENSES").mkdir()
    for spdx in ("MIT", "BSD-3-Clause", "GPL-3.0-or-later"):
        (root / "LICENSES" / f"{spdx}.txt").write_text(spdx, encoding="utf-8")
    notices = root / licences.NOTICES
    notices.parent.mkdir(parents=True)
    notices.write_text(NOTICES, encoding="utf-8")
    build = root / "framework" / "build"
    (build / "gen").mkdir(parents=True)
    (root / ".luarc.json").write_text(
        json.dumps({"workspace.library": ["framework/build/gen/addresses.gen.lua"]}),
        encoding="utf-8",
    )
    (build / "gen" / "addresses.gen.lua").write_text("-- generated\n", encoding="utf-8")
    for prx in bundle.PRXS:
        (build / prx).write_bytes(b"\x7fPRX " + prx.encode())
    return build


@pytest.fixture
def family_root(tmp_path: Path) -> Path:
    """The framework and two carried modules, each with declarations and libraries."""
    root = tmp_path / "family"
    shutil.copytree(FAMILY, root)
    return root


def test_tag_from_manifest(registry_root: Path) -> None:
    manifest = json.loads((registry_root / MANIFEST).read_text())
    manifest.update({"packages/alpha": "1.2.3", "framework": "0.4.0"})
    (registry_root / MANIFEST).write_text(json.dumps(manifest))
    reg = _load(registry_root)
    assert bundle.tag(reg.get("alpha")) == "alpha-v1.2.3"
    assert bundle.tag(reg.get("framework")) == "framework-v0.4.0"
    assert bundle.tag(reg.get("sub")) == "sub-v0.1.0"


def test_resolve_name_or_path(registry_root: Path) -> None:
    reg = _load(registry_root)
    assert bundle.resolve(reg, "beta").path == "apps/beta"
    assert bundle.resolve(reg, "apps/beta").name == "beta"
    with pytest.raises(bundle.BundleError):
        bundle.resolve(reg, "nope")


def test_framework_layout(registry_root: Path, tmp_path: Path) -> None:
    build = _fake_framework(registry_root)
    module = _load(registry_root).get("framework")
    archive = bundle.framework_zip(registry_root, build, module, tmp_path / "out")
    assert archive.name == "mhfu_framework-0.1.0.zip"
    with zipfile.ZipFile(archive) as archive_zip:
        assert sorted(archive_zip.namelist()) == sorted(LAYOUT)
        assert b"Copyright (c) 2000 Someone" in archive_zip.read("THIRD_PARTY_NOTICES.txt")
        assert archive_zip.read("LICENSES/MIT.txt") == b"MIT"
        assert archive_zip.read("sdk/meta/addresses.gen.lua") == b"-- generated\n"
        assert archive_zip.read("sdk/examples/a.lua") == b"a"


def test_family_layout(family_root: Path, tmp_path: Path) -> None:
    build = _fake_build(family_root)
    module = _load(family_root).get("framework")
    archive = bundle.framework_zip(family_root, build, module, tmp_path / "out")
    assert archive.name == "mhfu_framework-0.2.0.zip"
    with zipfile.ZipFile(archive) as archive_zip:
        names = set(archive_zip.namelist())
        assert {
            "sdk/meta/core.d.lua",
            "sdk/meta/a.d.lua",
            "sdk/meta/b.d.lua",
            f"{bundle.PLUGIN_DIR}/mods/lib/core.lua",
            f"{bundle.PLUGIN_DIR}/mods/lib/a_lib.lua",
            f"{bundle.PLUGIN_DIR}/mods/lib/b_lib.lua",
        } <= names
        assert not [name for name in names if "/_" in name]  # a leading underscore is private
        assert json.loads(archive_zip.read("sdk/modules.json")) == [
            {"id": "framework", "version": "0.2.0"},
            {"id": "mod-a", "version": "0.1.1"},
            {"id": "mod-b", "version": "0.3.0"},
        ]


def test_carried_module_zip_has_the_same_content(family_root: Path, tmp_path: Path) -> None:
    build = _fake_build(family_root)
    reg = _load(family_root)
    first = bundle.framework_zip(family_root, build, reg.get("framework"), tmp_path / "x")
    second = bundle.framework_zip(family_root, build, reg.get("mod-a"), tmp_path / "y")
    assert second.name == "mhfu_framework-mod-a-0.1.1.zip"
    with zipfile.ZipFile(first) as one, zipfile.ZipFile(second) as two:
        assert one.namelist() == two.namelist()
        assert [one.read(name) for name in one.namelist()] == [
            two.read(name) for name in two.namelist()
        ]


def test_carried_module_assets_and_completeness(family_root: Path, tmp_path: Path) -> None:
    build = _fake_build(family_root)
    reg = _load(family_root)
    mod_a = reg.get("mod-a")
    (made,) = bundle.assets(family_root, mod_a, tmp_path, build=build)
    assert made.name == "mhfu_framework-mod-a-0.1.1.zip"
    assert bundle.needs(reg, mod_a) == {"make": True, "gl": False}
    docs_name = bundle.docs_name(mod_a)
    assert bundle.complete(reg, mod_a, [docs_name, made.name])
    assert not bundle.complete(reg, mod_a, [docs_name, "mhfu_framework-0.1.1.zip"])


def test_family_duplicate_library_name_fails(family_root: Path, tmp_path: Path) -> None:
    build = _fake_build(family_root)
    shutil.copy(
        family_root / "framework/lua/lib/core.lua",
        family_root / "framework/modules/mod-a/lua/lib/core.lua",
    )
    module = _load(family_root).get("framework")
    with pytest.raises(bundle.BundleError, match="core.lua"):
        bundle.framework_zip(family_root, build, module, tmp_path)


def test_framework_zip_is_reproducible(registry_root: Path, tmp_path: Path) -> None:
    build = _fake_framework(registry_root)
    module = _load(registry_root).get("framework")
    first = bundle.framework_zip(registry_root, build, module, tmp_path / "x")
    second = bundle.framework_zip(registry_root, build, module, tmp_path / "y")
    assert first.read_bytes() == second.read_bytes()


def test_framework_missing_prx(registry_root: Path, tmp_path: Path) -> None:
    build = _fake_framework(registry_root)
    (build / "mhfu_boot.prx").unlink()
    module = _load(registry_root).get("framework")
    with pytest.raises(bundle.BundleError, match="make -C framework"):
        bundle.framework_zip(registry_root, build, module, tmp_path)


def test_framework_missing_addresses(registry_root: Path, tmp_path: Path) -> None:
    build = _fake_framework(registry_root)
    (build / "gen" / "addresses.gen.lua").unlink()
    module = _load(registry_root).get("framework")
    with pytest.raises(bundle.BundleError, match="addresses.gen.lua"):
        bundle.framework_zip(registry_root, build, module, tmp_path)


def test_framework_missing_licence_text(registry_root: Path, tmp_path: Path) -> None:
    build = _fake_framework(registry_root)
    (registry_root / "LICENSES" / "BSD-3-Clause.txt").unlink()
    module = _load(registry_root).get("framework")
    with pytest.raises(bundle.BundleError, match="BSD-3-Clause"):
        bundle.framework_zip(registry_root, build, module, tmp_path)


def test_wheel_command(registry_root: Path, tmp_path: Path) -> None:
    (registry_root / "packages/alpha/pyproject.toml").write_text('[project]\nname = "pkg-alpha"\n')
    reg = _load(registry_root)
    cmd = bundle.wheel_command(registry_root, reg.get("alpha"), tmp_path)
    assert cmd == ["uv", "build", "--package", "pkg-alpha", "--wheel", "--out-dir", str(tmp_path)]


def test_assets_by_kind(registry_root: Path, tmp_path: Path) -> None:
    (registry_root / "apps/beta/pyproject.toml").write_text('[project]\nname = "pkg-beta"\n')
    reg = _load(registry_root)
    calls: list[list[str]] = []

    def run(cmd: Sequence[str], cwd: Path) -> None:
        calls.append(list(cmd))
        (tmp_path / "pkg_beta-0.1.0-py3-none-any.whl").write_bytes(b"w")

    made = bundle.assets(registry_root, reg.get("beta"), tmp_path, run=run)
    assert [path.name for path in made] == ["pkg_beta-0.1.0-py3-none-any.whl"]
    assert calls[0][:4] == ["uv", "build", "--package", "pkg-beta"]


def test_notes_only_module_has_no_assets(registry_root: Path, tmp_path: Path) -> None:
    ppsspp = {"ppsspp": {"component": "ppsspp", "release-type": "simple"}}
    config = json.loads((registry_root / registry.CONFIG).read_text())
    config["packages"].update(ppsspp)
    (registry_root / registry.CONFIG).write_text(json.dumps(config))
    manifest = json.loads((registry_root / MANIFEST).read_text()) | {"ppsspp": "0.1.0"}
    (registry_root / MANIFEST).write_text(json.dumps(manifest))
    (registry_root / "ppsspp").mkdir()
    assert bundle.assets(registry_root, _load(registry_root).get("ppsspp"), tmp_path) == []


def test_blender_pin_format() -> None:
    pin = bundle.BLENDER_PIN
    assert re.fullmatch(r"4\.2\.\d+", pin.version)
    assert re.fullmatch(r"[0-9a-f]{64}", pin.sha256)
    assert pin.url == (
        f"https://download.blender.org/release/Blender4.2/blender-{pin.version}-linux-x64.tar.xz"
    )


def _tarball(stem: str) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:xz") as tar:
        body = b"#!/bin/sh\n"
        info = tarfile.TarInfo(f"{stem}/blender")
        info.size, info.mode = len(body), 0o755
        tar.addfile(info, io.BytesIO(body))
    return buffer.getvalue()


@pytest.fixture
def _linux(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(bundle.ENV_BLENDER, raising=False)
    monkeypatch.setattr(bundle.sys, "platform", "linux")
    monkeypatch.setattr(bundle.os, "uname", lambda: type("U", (), {"machine": "x86_64"})())


@pytest.mark.usefixtures("_linux")
def test_blender_download_verified(tmp_path: Path) -> None:
    data = _tarball("blender-4.2.0-linux-x64")
    pin = bundle.Pin("4.2.0", hashlib.sha256(data).hexdigest())
    urls: list[str] = []

    def fetch(url: str, dest: Path) -> None:
        urls.append(url)
        dest.write_bytes(data)

    binary = bundle.blender_binary(pin, tmp_path, fetch)
    assert binary == tmp_path / "4.2.0" / "blender-4.2.0-linux-x64" / "blender"
    assert binary.is_file()
    assert urls == [pin.url]
    bundle.blender_binary(pin, tmp_path, fetch)  # cached
    assert len(urls) == 1


@pytest.mark.usefixtures("_linux")
def test_blender_hash_mismatch(tmp_path: Path) -> None:
    pin = bundle.Pin("4.2.0", "0" * 64)
    with pytest.raises(bundle.BundleError, match="sha256"):
        bundle.blender_binary(pin, tmp_path, lambda url, dest: dest.write_bytes(b"x"))
    assert not (tmp_path / "4.2.0").exists()


@pytest.mark.usefixtures("_linux")
def test_blender_pin_rejects_other_bytes(tmp_path: Path) -> None:
    fake = _tarball(bundle.BLENDER_PIN.stem)
    with pytest.raises(bundle.BundleError, match=bundle.BLENDER_PIN.sha256):
        bundle.blender_binary(cache=tmp_path, fetch=lambda url, dest: dest.write_bytes(fake))
    assert not (tmp_path / bundle.BLENDER_PIN.version).exists()


def test_blender_env_wins(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(bundle.ENV_BLENDER, "/opt/blender")
    assert bundle.blender_binary(cache=tmp_path) == Path("/opt/blender")


def test_blender_zip(registry_root: Path, tmp_path: Path) -> None:
    reg = _load(registry_root)
    module = reg.get("beta")
    calls: list[list[str]] = []

    def run(cmd: Sequence[str], cwd: Path) -> None:
        calls.append(list(cmd))
        dist = registry_root / module.path / "dist"
        dist.mkdir()
        (dist / "ext-0.1.0.zip").write_bytes(b"z")

    out = tmp_path / "out"
    made = bundle.blender_zip(registry_root, module, out, run, Path("/x/blender"))
    assert made == out / "ext-0.1.0.zip"
    assert calls[0][1:] == [
        str(registry_root / "apps/beta/build.py"),
        "build",
        "--blender",
        "/x/blender",
    ]


def test_docs_zip_builds_in_process(
    registry_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load(registry_root).get("alpha")
    seen: list[tuple[Path, Path]] = []

    def build(root: Path, out: Path, zip_path: Path | None = None) -> int:
        assert zip_path is not None
        seen.append((root, zip_path))
        zip_path.write_bytes(b"z")
        return 0

    monkeypatch.setattr(docs, "build", build)
    made = bundle.docs_zip(registry_root, module, tmp_path)
    assert made.name == "modkit-docs-alpha-v0.1.0.zip"
    assert seen == [(registry_root, made)]


def test_docs_zip_failure(
    registry_root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _load(registry_root).get("alpha")
    monkeypatch.setattr(docs, "build", lambda root, out, zip_path=None: 1)
    with pytest.raises(bundle.BundleError, match="docs build failed"):
        bundle.docs_zip(registry_root, module, tmp_path)


def test_complete_by_kind(registry_root: Path) -> None:
    reg = _load(registry_root)
    alpha, framework, beta = reg.get("alpha"), reg.get("framework"), reg.get("beta")
    docs_alpha = bundle.docs_name(alpha)
    assert not bundle.complete(reg, alpha, [docs_alpha])
    assert bundle.complete(reg, alpha, [docs_alpha, "alpha-0.1.0-py3-none-any.whl"])
    assert not bundle.complete(reg, alpha, ["alpha-0.1.0-py3-none-any.whl"])
    assert not bundle.complete(reg, framework, [bundle.docs_name(framework)])
    assert bundle.complete(
        reg, framework, [bundle.docs_name(framework), "mhfu_framework-0.1.0.zip"]
    )
    assert not bundle.complete(
        reg, framework, [bundle.docs_name(framework), "mhfu_framework-0.0.9.zip"]
    )
    assert bundle.complete(reg, beta, [bundle.docs_name(beta), "x.whl"])


def test_cli_unknown_module(
    registry_root: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(registry_root)
    monkeypatch.delenv(bundle.ENV_OUTPUT, raising=False)
    assert cli.main(["bundle", "nope", "--out", str(tmp_path)]) == 1


def _title(config: dict[str, object], module: Module) -> str:
    """The title release-please renders: pattern with component (space first) and version."""
    pattern = str(config["pull-request-title-pattern"])
    return pattern.replace("${component}", f" {module.name}").replace("${version}", "0.2.0")


def test_release_titles_pass_the_commit_check() -> None:
    root = registry.find_root(Path(__file__))
    reg = registry.load(root)
    config = json.loads((root / registry.CONFIG).read_text())
    assert config["separate-pull-requests"] is True
    for module in reg.modules:
        title = _title(config, module)
        assert title == f"chore(repo): release {module.name} 0.2.0"
        assert commits.check(title, reg.scopes(), in_ci=True, registry=reg) == []
