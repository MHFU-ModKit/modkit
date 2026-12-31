# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Every output of every port against `golden.toml`, which changes only with an intended change."""

import hashlib
import struct
import tomllib
from pathlib import Path

import pytest
from lupa.lua54 import LuaRuntime
from mhfu import addresses, checkout, hitzone
from mhfu.em import intel
from mhfu.files import GAME_TASK, Extracted
from mhfu.hitbox import CODE_SETS, own_ids
from mhfu.memory import Image, Memory, Space
from mhfu_ai_script import brainfile
from mhfu_ai_script import build as script_build
from mhfu_port import layout, manifest
from mhfu_port.cli import main

PORTS = checkout.ports()
MANIFESTS = {
    path.relative_to(PORTS).with_suffix("").as_posix(): path for path in PORTS.rglob("*.toml")
}
GOLDEN = tomllib.loads(Path(__file__).with_name("golden.toml").read_text(encoding="utf-8"))
BRAIN = "brain.toml"
"""The key of the brain file: `inject --brain`, or `splice -o` for a Frontier donor."""
VIEW = "view"
"""The key of what the port's monster fights with, resolved through its tables (`resolved`): first
taken from the plan that wrote them over the host's, so a block has to answer the same."""
BLOCK_AT = int(addresses.RAM.start) + 0x400000


class Disc:
    """The host species' tables as the extracted game has them."""

    def __init__(self, game: Extracted, species: int) -> None:
        found = intel.SpeciesIntel(intel.hits(intel.Game(game), species))
        table = found.attacks.primary
        row = addresses.SPECIES_TABLE + species * addresses.SPECIES.stride
        self.species = species
        self.images = [game.overlay(GAME_TASK), game.species_overlay(species)]
        memory = Space(self.images)
        self.hurtboxes = memory.u32(row + addresses.SPECIES.HURTBOX_SET)
        self.grids = memory.u32(row + addresses.SPECIES.HITZONE_STATES)
        self.states = len(found.parts.states)
        self.grid = sum(len(line) for line in found.parts.states[0].rows)
        self.handle = table.handle_va
        self.records = memory.u32(table.handle_va)
        self.record_count = len(table.attacks)
        self.originals = [unnumbered(record.raw)[1] for record in table.attacks]
        self.sets = table.volume_table_va
        self.set_count = len(table.sets)
        self.actions = memory.u32(addresses.ACTION_LISTS + 4 * species)
        self.action_count = layout.ENTRIES.get(species, 0)


def walk(memory: Memory, address: int) -> bytes:
    """The volumes from `address` to the sentinel."""
    out = b""
    while memory.u16(address) != hitzone.SENTINEL_BONE:
        out += memory.read(address, addresses.HIT_VOLUME.step)
        address += addresses.HIT_VOLUME.step
    return out


def unnumbered(record: bytes) -> tuple[int, bytes]:
    """An attack record's set number, and the record without it."""
    at = addresses.ATTACK_RECORD.VOLUME_SET
    return record[at], record[:at] + b"\0" + record[at + 1 :]


def resolved(memory: Memory, disc: Disc, roots: dict[str, int]) -> str:
    """A digest over what the roots lead to: hurtboxes, grids, every attack record (its set's
    number aside), the volumes of the set of each the species or the port plays and of the sets the
    host's code names, the action rows. The host's other records walk spare places."""
    parts = [walk(memory, roots["hurtboxes"])]
    for state in range(roots["states"]):
        parts.append(memory.read(memory.u32(roots["hitzones"] + 4 * state), disc.grid))
    played = set(own_ids(disc.species, disc.record_count))
    numbers = []
    for index in range(roots["records"]):
        number, record = unnumbered(memory.read(roots["attacks"] + index * 24, 24))
        parts.append(record)
        if index in played or index >= disc.record_count or record != disc.originals[index]:
            numbers.append(number)
    for number in (*numbers, *sorted(CODE_SETS.get(disc.species, ()))):
        parts.append(walk(memory, memory.u32(roots["sets"] + 4 * number)))
    if disc.action_count:
        parts.append(memory.read(roots["actions"], 8 * roots["rows"]))
    framed = b"".join(struct.pack("<I", len(part)) + part for part in parts)
    return hashlib.sha256(framed).hexdigest()


def disc_roots(disc: Disc) -> dict[str, int]:
    return {
        "hurtboxes": disc.hurtboxes,
        "hitzones": disc.grids,
        "states": disc.states,
        "attacks": disc.records,
        "records": disc.record_count,
        "sets": disc.sets,
        "actions": disc.actions,
        "rows": disc.action_count,
    }


def linked_roots(memory: Memory, disc: Disc) -> dict[str, int]:
    """`disc_roots` as the host's own words lead to them now."""
    row = addresses.SPECIES_TABLE + disc.species * addresses.SPECIES.stride
    return disc_roots(disc) | {
        "hurtboxes": memory.u32(row + addresses.SPECIES.HURTBOX_SET),
        "hitzones": memory.u32(row + addresses.SPECIES.HITZONE_STATES),
        "attacks": memory.u32(disc.handle),
        "actions": memory.u32(addresses.ACTION_LISTS + 4 * disc.species),
    }


def segment(block, offset: int) -> bytes:
    """The bytes of the module's segment at `offset`."""
    held = next(one for one in block["data"].values() if one["at"] == offset)
    return bytes.fromhex("".join(held[row] for row in range(1, len(held) + 1)))


def counts(block) -> dict[str, int]:
    """The attack records and action rows a block holds, where it has any."""
    tables, out = block["tables"], {}
    if tables["attacks"] is not None:
        records = struct.unpack_from("<I", segment(block, tables["attacks"]))[0]
        out["records"] = len(segment(block, records)) // 24
    if tables["actions"] is not None:
        out["rows"] = len(segment(block, tables["actions"])) // 8
    return out


def view(game: Extracted, species: int, module: str) -> str:
    """`resolved` of a hit module's block, laid out as `mhfu_port.lua` and the framework do."""
    disc = Disc(game, species)
    loaded = LuaRuntime(encoding="latin-1").execute(module)
    block, links = loaded["block"], loaded["links"]
    data = bytearray(block["size"])
    relocated = set(block["base"].values())
    for segment in block["data"].values():
        held = bytearray.fromhex("".join(segment[row] for row in range(1, len(segment) + 1)))
        for offset in range(0, len(held), 4):
            if segment["at"] + offset in relocated:
                value = struct.unpack_from("<I", held, offset)[0] + BLOCK_AT
                struct.pack_into("<I", held, offset, value)
        data[segment["at"] : segment["at"] + len(held)] = held
    tables = dict(block["tables"].items())
    memory = Space([*disc.images, Image(data, BLOCK_AT)])
    if links is not None:  # the host's words, then what they lead to
        for link in links.values():
            assert memory.read(link["at"], 4) == bytes.fromhex(link["holds"]), link["what"]
        for link in links.values():
            memory.write_u32(link["at"], BLOCK_AT + link["to"])
        roots = linked_roots(memory, disc)
    else:
        roots = disc_roots(disc)
        for name, offset in tables.items():
            roots[name] = BLOCK_AT + offset
        if "attacks" in tables:
            roots["attacks"] = memory.u32(BLOCK_AT + tables["attacks"])
            games = Space(disc.images).read(disc.sets, 4 * disc.set_count)
            memory.write(BLOCK_AT + tables["sets"], games)
    return resolved(memory, disc, roots | counts(block))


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
        places = ["--dir", str(out / "inject"), "--lib", str(out), "--brain", str(out / BRAIN)]
        return [["inject", str(path), *places, "--no-mod", *games]]
    client = str(request.getfixturevalue("mhfz_data"))
    unpacked = request.getfixturevalue("mhfz_unpacked")
    folder = unpacked / f"em{port.source.model:03d}.pac.decd.unpacked"
    donor = ["--client", client, "--enemies", str(unpacked / "mhfemd.bin.decd.bin")]
    return [
        [
            "frontier",
            "--no-mod",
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
    files = {  # the library is the checkout's, not the port's
        file.name: file
        for file in tmp_path.rglob("*")
        if file.is_file() and file.name != "mhfu_port.lua"
    }
    hashes = {name: hashlib.sha256(file.read_bytes()).hexdigest() for name, file in files.items()}
    port = manifest.load(MANIFESTS[name])
    game = Extracted(mhfu_data.parent)
    hit = files[f"{port.port.name}_hit.lua"].read_text(encoding="utf-8")
    hashes[VIEW] = view(game, port.port.host_species, hit)
    if port.brain is not None:
        made = brainfile.load(tmp_path / BRAIN)
        container = script_build.compile(made, game, made.overlay).container
        assert files[f"{port.port.name}.mhai"].read_bytes() == container, "as deployed by hand"
    rows = "".join(f'\n"{file}" = "{digest}"' for file, digest in sorted(hashes.items()))
    assert hashes == GOLDEN[name], f'["{name}"]{rows}'
