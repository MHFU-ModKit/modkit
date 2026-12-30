# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Every output of every port against `golden.toml`, which changes only with an intended change."""

import hashlib
import tomllib
from pathlib import Path

import pytest
from mhfu import checkout
from mhfu_port import manifest
from mhfu_port.cli import main

PORTS = checkout.ports()
MANIFESTS = {
    path.relative_to(PORTS).with_suffix("").as_posix(): path for path in PORTS.rglob("*.toml")
}
GOLDEN = tomllib.loads(Path(__file__).with_name("golden.toml").read_text(encoding="utf-8"))
BRAIN = "brain.toml"
"""The key of the brain file: `inject --brain`, or `splice -o` for a Frontier donor."""


def test_table_lists_the_ports():
    assert sorted(GOLDEN) == sorted(MANIFESTS)


def commands(
    request: pytest.FixtureRequest, mhfu_data: Path, path: Path, out: Path
) -> list[list[str]]:
    """What a user runs to get the port `path`, everything written into `out`."""
    port = manifest.load(path)
    host = ["--data", str(mhfu_data)]
    if port.source.game != manifest.FRONTIER:
        games = [*host, "--p3rd-data", str(request.getfixturevalue("mhp3rd_data"))]
        places = ["--dir", str(out), "--lib", str(out), "--brain", str(out / BRAIN)]
        return [["inject", str(path), *places, *games]]
    client = str(request.getfixturevalue("mhfz_data"))
    unpacked = request.getfixturevalue("mhfz_unpacked")
    folder = unpacked / f"em{port.source.model:03d}.pac.decd.unpacked"
    donor = ["--client", client, "--enemies", str(unpacked / "mhfemd.bin.decd.bin")]
    return [
        [
            "frontier",
            str(folder),
            "--port",
            str(path),
            "-o",
            str(out / port.port.pac),
            *donor,
            *host,
        ],
        ["splice", str(path), "-o", str(out / BRAIN), "--frontier-data", client, *host],
    ]


@pytest.mark.parametrize("name", sorted(MANIFESTS))
def test_port(request, mhfu_data, tmp_path, name):  # named here: game data has the longer timeout
    for command in commands(request, mhfu_data, MANIFESTS[name], tmp_path):
        assert main(command) == 0
    original = manifest.load(MANIFESTS[name]).port.orig  # the host's own file, beside the port's
    hashes = {
        file.name: hashlib.sha256(file.read_bytes()).hexdigest()
        for file in tmp_path.iterdir()
        if file.name != original
    }
    rows = "".join(f'\n"{file}" = "{digest}"' for file, digest in sorted(hashes.items()))
    assert hashes == GOLDEN[name], f'["{name}"]{rows}'
