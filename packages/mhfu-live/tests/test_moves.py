# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The move player's host side: the MOVE bytes and the report."""

import struct
from dataclasses import replace
from types import SimpleNamespace

import pytest
from mhfu import addresses, steering
from mhfu.cli import main
from mhfu_live import clips, hits, moves
from mhfu_live.cli import moves as cli


def test_pack_follows_the_table() -> None:
    atk = (moves.Attack(6, 56, 80), moves.Attack(31, 90))
    raw = moves.Move(46, atk, back=(0, 2, 1), skip=True, part=1).pack()
    assert addresses.MOVE.size and len(raw) == addresses.MOVE.size
    assert struct.unpack_from("<HH", raw, addresses.MOVE.ENTRY) == (46, 0)
    assert raw[addresses.MOVE.CARRIER_MAIN : addresses.MOVE.ATTACK_COUNT + 1] == bytes(
        [0, 2, 0, 2, 1, 1, 1, 2]
    )
    assert struct.unpack_from("<8H", raw, addresses.MOVE.ATTACKS) == (56, 6, 80, 0, 90, 31, 0, 0)


def test_no_back_pair_is_ff() -> None:
    raw = moves.Move(46).pack()
    assert raw[addresses.MOVE.BACK_MAIN] == moves.NO_PAIR and raw[addresses.MOVE.HOST_ATTACKS] == 0
    assert moves.Move(46, host_attacks=True).pack()[addresses.MOVE.HOST_ATTACKS] == 1
    raw = moves.Move(46, force=True).pack()
    assert raw[addresses.MOVE.FORCE] == 1 and moves.Move.unpack(raw).force


def test_start_and_stop_round_trip() -> None:
    move = moves.Move(53, (moves.Attack(36, 56, 66),), start=24, stop=86, length=9)
    raw = move.pack()
    assert struct.unpack_from("<HH", raw, addresses.MOVE.START) == (24, 86)
    assert moves.Move.unpack(raw) == move
    assert moves.Move(53).pack()[addresses.MOVE.START : addresses.MOVE.LEAD] == bytes(4)


def test_projectiles_and_flames_round_trip() -> None:
    launches = (
        moves.Attack(6, 56, 80),
        moves.Projectile(11, 26, 34, 2, pitch=45, yaw=-90),
        moves.Flame(2, 30, 36),
    )
    raw = moves.Move(46, launches).pack()
    assert struct.unpack_from("<3HBb", raw, addresses.MOVE.ATTACKS + 8) == (
        26,
        11 | 2 << 8,
        0x2000,
        34,
        -64,
    )
    assert moves.Move.unpack(raw).attacks == launches


@pytest.mark.parametrize(("blend", "held"), [(None, 0), (0, 1), (3, 6), (-3, 0xFA)])
def test_blend_round_trips(blend: int | None, held: int) -> None:
    """MOVE.BLEND is the executor's a2: twice the AI frames, 1 a cut, 0 the row's own."""
    raw = moves.Move(53, blend=blend).pack()
    assert raw[addresses.MOVE.BLEND] == held and moves.Move.unpack(raw).blend == blend


@pytest.mark.parametrize("lead", [None, (0.0, 0.0), (-7.25, 40.5)])
def test_lead_round_trips(lead: tuple[float, float] | None) -> None:
    """None is the engine's own root motion, not a lead of nothing."""
    raw = moves.Move(53, blend=3, lead=lead).pack()
    assert raw[addresses.MOVE.LEADS] == (lead is not None) and moves.Move.unpack(raw).lead == lead


@pytest.mark.parametrize(
    "near",
    [
        None,
        steering.Near((40,), 1000),
        steering.Near((92,), 1200, ends=True),
        steering.Near((114, 126, 146), 800, once=True, past=True, lets_pass=2),
    ],
)
def test_near_round_trips(near: steering.Near | None) -> None:
    assert moves.Move.unpack(moves.Move(53, near=near).pack()).near == near


def test_turns_speeds_and_along_round_trip() -> None:
    steer = moves.Steer(
        turn="hunter",
        window=(4, 10),
        hold="stands",
        extras=(moves.Turn("away", 200, window=(12, 20)), moves.Turn("fixed", total=-90.0)),
        speeds=((0, 50), (10, 150)),
        along="target_z",
    )
    assert moves.Steer.unpack(steer.pack()) == steer
    with pytest.raises(ValueError, match="extra turns"):
        moves.Steer(extras=(moves.Turn("hunter"),) * 9).pack()


def test_attack_word() -> None:
    assert cli._attack("6@56") == moves.Attack(6, 56)
    assert cli._attack("6@56-90") == moves.Attack(6, 56, 90)


def test_report_times_the_hit_against_the_spawn() -> None:
    hit = moves.HpWrite(1.0, 0x1000, 0x2000, 150, 58.0, (0, 1), 29)
    played = moves.Played(
        moves.Move(46, (moves.Attack(6, 56, 90),)),
        1,
        (0, 1),
        114,
        0,
        (moves.Part(0, (0, 46), ((0, 46),), 228.0, 228.0),),
        (moves.Spawn(6, 56, 28, 56.0, 0x09C12000, 90, 45, 2),),  # noaddr
        (hit,),
        ((0.0, (1, 3)), (0.1, (0, 1))),
        3.9,
        141,
        0,
    )
    text = "\n".join(cli.report(played))
    assert "played to its end" in text and "6@56-90" in text and "AI frame 45: ended" in text
    assert "hunter -9 HP" in text and "+1 from the spawn" in text


def test_steer_packs_as_the_spec():
    steer = moves.Steer(
        (0, 0x2000, 0xFFFF), "fixed", 64, -90.0, 30, True, 90.0, (0, 6, 1), (10, 40)
    )
    packed = steer.pack()
    assert len(packed) == addresses.STEER_SPEC.size
    turn, walls, rate, total, frames, dir_ = struct.unpack_from(
        "<BBHiHH", packed, addresses.STEER_SPEC.STEER
    )
    assert (turn, walls, rate, total, frames, dir_) == (3, 1, 64, -0x4000, 30, 0x4000)
    assert struct.unpack_from(
        "<HH", packed, addresses.STEER_SPEC.STEER + addresses.STEER_PARAMS.WIN_FROM
    ) == (
        10,
        40,
    )
    assert struct.unpack_from("<HBBB", packed, addresses.STEER_SPEC.KEY_COUNT) == (3, 0, 6, 1)
    assert struct.unpack_from("<3H", packed, addresses.STEER_SPEC.KEYS) == (0, 0x2000, 0xFFFF)


def test_travel_and_lunge_pack_as_the_spec():
    lunge = steering.Lunge((0, 32), 400.0, 1800.0, -700.0, 1800.0)
    packed = moves.Steer(travel=((0, 0), (-2.5, 40.25), (3, 100)), lunge=lunge).pack()
    assert len(packed) == addresses.STEER_SPEC.size
    assert struct.unpack_from("<H", packed, addresses.STEER_SPEC.SAMPLE_COUNT) == (3,)
    assert struct.unpack_from("<6h", packed, addresses.STEER_SPEC.SAMPLES) == (
        0,
        0,
        -10,
        161,
        12,
        400,
    )
    assert (
        packed[addresses.STEER_SPEC.SAMPLES + 12 :].count(0)
        == len(packed) - addresses.STEER_SPEC.SAMPLES - 12
    )
    assert struct.unpack_from(
        "<HH", packed, addresses.STEER_SPEC.LUNGE + addresses.STEER_LUNGE.LO
    ) == (0, 32)
    assert struct.unpack_from(
        "<ffff", packed, addresses.STEER_SPEC.LUNGE + addresses.STEER_LUNGE.NEAR
    ) == (
        400.0,
        1800.0,
        -700.0,
        1800.0,
    )
    plain = moves.Steer().pack()
    assert struct.unpack_from("<H", plain, addresses.STEER_SPEC.SAMPLE_COUNT) == (0,)
    assert plain[addresses.STEER_SPEC.SAMPLE_COUNT :] == bytes(
        len(plain) - addresses.STEER_SPEC.SAMPLE_COUNT
    )


def test_code_turn_packs_as_the_spec():
    steer = moves.Steer(turn="aim", code_turn=(0, 3000, -2, 32767, -32768))
    packed = steer.pack()
    assert (
        len(packed) == addresses.STEER_SPEC.size
        and moves.TURNS[packed[addresses.STEER_SPEC.STEER + addresses.STEER_PARAMS.TURN]] == "aim"
    )
    assert struct.unpack_from("<H", packed, addresses.STEER_SPEC.TURN_COUNT) == (5,)
    assert struct.unpack_from("<5h", packed, addresses.STEER_SPEC.TURNS) == (
        0,
        3000,
        -2,
        32767,
        -32768,
    )
    rest = addresses.STEER_SPEC.TURNS + 10
    assert packed[rest:] == bytes(len(packed) - rest)
    assert struct.unpack_from("<H", moves.Steer().pack(), addresses.STEER_SPEC.TURN_COUNT) == (0,)


def test_code_turn_the_game_cannot_hold_is_refused():
    with pytest.raises(ValueError, match="a move holds"):
        moves.Steer(code_turn=(0,) * (steering.MOST_TURNS + 1)).pack()
    with pytest.raises(ValueError, match="a code-turn value holds"):
        moves.Steer(code_turn=(40000,)).pack()


def test_steer_unpacks_what_it_packs():
    steer = moves.Steer(
        (0, 0x2000, 0xFFFF),
        "fixed",
        64,
        -90.0,
        30,
        True,
        90.0,
        (0, 6, 1),
        (10, 40),
        ((0, 0), (-2.5, 40.25), (3, 100)),
        steering.Lunge((0, 32), 400.0, 1800.0, -700.0, 1800.0, "kept", 6),
        (0, 300, -900, 32767),
    )
    assert moves.Steer.unpack(steer.pack()) == steer
    assert moves.Steer.unpack(replace(steer, turn="aim").pack()).turn == "aim"
    assert moves.Steer.unpack(moves.Steer().pack()) == moves.Steer()


def test_travel_the_game_cannot_hold_is_refused():
    most = addresses.STEER_SAMPLES
    with pytest.raises(ValueError, match="a move holds"):
        moves.Steer(travel=((0, 0),) * (most + 1)).pack()
    with pytest.raises(ValueError, match="a travel sample holds"):
        moves.Steer(travel=((0, 9000.0),)).pack()


def test_turns_of_a_turns_module():
    text = 'return {\n  [46] = "00001000ffff",\n}\n'
    assert moves.turns_of(text) == {46: (0, 0x1000, 0xFFFF)}


def test_unpack_reads_back_pack() -> None:
    move = moves.Move(46, (moves.Attack(6, 56, 80), moves.Attack(31, 90)), (0, 1), (0, 3, 1), 9)
    assert moves.Move.unpack(move.pack()) == move


def test_hp_line_takes_the_timing_part() -> None:
    line = "1000 8804000 8805000 42600000 42640000 42680000 96 0201 1c"
    parsed_hit = moves._parse(line, 0x1000 - 2_000_000, part=1)
    assert parsed_hit is not None and (
        parsed_hit.phase,
        parsed_hit.health,
        parsed_hit.pair,
        parsed_hit.frame,
    ) == (57.0, 150, (1, 2), 28)
    assert parsed_hit.time == 2.0 and moves._parse("junk", 0) is None


def test_play_wants_an_entry_or_own(capsys) -> None:
    assert main(["move", "play", "46", "--own", "stamp"]) == 1
    assert main(["move", "play"]) == 1
    assert "an entry or --own" in capsys.readouterr().err


def test_an_attack_names_the_species_spawner(monkeypatch) -> None:
    """A native host's `--attack` spawns through its own constructor, not the framework's em75's."""
    played = []
    monkeypatch.setattr(clips, "monster", lambda *_: (0, SimpleNamespace(vtable=7)))
    monkeypatch.setattr(hits, "target", lambda vtable, game: hits.Target(0x40 + vtable))
    monkeypatch.setattr(moves, "play", lambda session, move, **_: played.append(move))
    args = SimpleNamespace(own=None, slot=None, after=0.0, data=None)
    for attacks in ((moves.Attack(6, 56),), ()):
        cli._start(args, None, moves.Move(46, attacks), moves.NO_STEER)
    assert [move.spawner for move in played] == [0x47, 0]
