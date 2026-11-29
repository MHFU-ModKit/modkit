# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import argparse
from importlib import import_module
from importlib.metadata import entry_points

import pytest
from mhfu import cli
from mhfu.cli import main


def test_addresses(capsys):
    assert main(["addresses", "lua"]) == 0
    assert "SCREEN_STATE" in capsys.readouterr().out


def test_help_lists_every_declared_command(capsys):
    expected: set[str] = set()
    for point in entry_points(group="mhfu.commands"):
        sub = argparse.ArgumentParser().add_subparsers()
        import_module(point.value).register(sub)
        expected |= set(sub.choices)
    assert expected
    with pytest.raises(SystemExit):
        main(["--help"])
    listed = capsys.readouterr().out.split()
    assert expected <= set(listed)


def test_duplicate_command_name_raises(monkeypatch):
    point = next(iter(entry_points(group="mhfu.commands")))
    monkeypatch.setattr(cli, "entry_points", lambda group: [point, point])
    with pytest.raises(ValueError, match="declared twice"):
        cli.parser()
