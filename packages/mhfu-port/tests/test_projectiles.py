# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct
from typing import get_args

import pytest
import rabbitizer
from mhfu import addresses
from mhfu.files import GAME_TASK
from mhfu_port import p3projectiles, projectiles
from mhfu_port.manifest import Impact, Look


def test_every_name_has_a_kind_of_the_game():
    assert set(projectiles.LOOKS) == {*get_args(Look)}
    assert set(projectiles.IMPACTS) == {*get_args(Impact)}


def test_the_stub_renames_the_node_and_goes_on():
    words = struct.unpack("<4I", projectiles._stub(34, 0x09B8012C))  # noaddr
    text = [rabbitizer.Instruction(word, 0x09000000).disassemble() for word in words]  # noaddr
    assert [" ".join(line.split()) for line in text] == [
        "addiu $t0, $zero, 0x22",
        "sb $t0, 0xD($s1)",
        "j func_9B8012C",
        "nop",
    ]


def test_the_places_are_apart_from_the_games_kinds(game):
    game_task = game.overlay(GAME_TASK)
    records = [
        struct.unpack("<h", game_task.read(addresses.PROJECTILE_KIND_RECORD + 2 * kind, 2))[0]
        for kind in range(addresses.PROJECTILE_KIND_SPEED.count)
    ]
    for place in projectiles.PLACES:
        assert records[place.kind] == place.record and records.count(place.record) == 1
        pointer = addresses.PROJECTILE_SETS + 4 * place.set
        assert game_task.u32(pointer) == 0
    assert not any(game_task.read(addresses.PROJECTILE_RECORDS, addresses.ATTACK_RECORD.size))


def test_a_donors_flights(p3rd):
    flights = p3projectiles.read(p3rd)
    ball = flights["5,49"]
    assert ball.leaves() == pytest.approx(12.53, abs=0.01)
    assert ball.gravity < 0 and ball.volumes[0].shape == "sphere"
    assert flights["5,50"].status and not ball.status
    assert all(each.record.length and each.volumes for each in flights.values())
