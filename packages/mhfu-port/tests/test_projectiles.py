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


def _code(stub):
    words = struct.unpack(f"<{len(stub) // 4}I", stub)
    text = [rabbitizer.Instruction(word, 0x09000000).disassemble() for word in words]  # noaddr
    return [" ".join(line.split()) for line in text]


def test_a_burst_renames_the_node_and_goes_on():
    assert _code(projectiles._burst(34, 0x09B8012C)) == [  # noaddr
        "addiu $t0, $zero, 0x22",
        "sb $t0, 0xD($s1)",
        "j func_9B8012C",
        "nop",
    ]


def test_snow_ends_before_the_splinters(game):
    game_task = game.overlay(GAME_TASK)
    snow, none = (
        game_task.u32(addresses.PROJECTILE_IMPACT_CASES + 4 * projectiles.IMPACTS[name])
        for name in ("snow", "none")
    )
    code = [rabbitizer.Instruction(game_task.u32(at), at) for at in range(snow, none, 4)]
    text = [" ".join(one.disassemble().split()) for one in code]
    ours = text.index(f"addiu $v1, $zero, 0x{projectiles.IMPACTS['snow']:X}")
    assert code[ours + 1].getBranchVramGeneric() == none
    assert not any("func_9B73670" in line for line in text[:ours])  # noaddr: throws a splinter


def test_a_drawing_leaves_out_the_shadow_and_goes_on():
    assert _code(projectiles._draw(0x09B76BA4)) == [  # noaddr
        "lw $v0, 0x10($s3)",
        "sltu $v0, $zero, $v0",
        "sll $v0, $v0, 1",
        "j func_9B76BA4",
        "sw $v0, 0x10($s3)",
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
