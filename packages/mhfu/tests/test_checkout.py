# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu import checkout


@pytest.fixture
def fake_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder with the marker, and a copy of the module below it."""
    (tmp_path / checkout.MARKER).write_text("{}")
    module = tmp_path / "packages" / "mhfu" / "src" / "mhfu" / "checkout.py"
    module.parent.mkdir(parents=True)
    module.write_text("")
    monkeypatch.setattr(checkout, "__file__", str(module))
    return tmp_path


def test_root_is_the_first_parent_with_the_marker(fake_checkout: Path):
    assert checkout.root() == fake_checkout.resolve()


def test_paths_follow_the_root(fake_checkout: Path):
    top = fake_checkout.resolve()
    assert checkout.port_runtime() == top / "framework/modules/port-runtime/lib/mhfu_port.lua"
    assert checkout.cli_bridge() == top / "framework/lua/tools/cli_bridge.lua"
    assert checkout.framework_prx() == top / "framework/build/mhfu_framework.prx"
    assert (checkout.ports(), checkout.brains()) == (top / "ports", top / "brains")


def test_an_install_has_no_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    module = tmp_path / "site" / "mhfu" / "checkout.py"
    module.parent.mkdir(parents=True)
    module.write_text("")
    monkeypatch.setattr(checkout, "__file__", str(module))
    monkeypatch.setattr(checkout.Path, "is_file", lambda self: False)
    assert checkout.root() is None
    with pytest.raises(FileNotFoundError, match="install"):
        checkout.framework_prx()
