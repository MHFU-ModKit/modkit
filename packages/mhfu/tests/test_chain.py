# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from mhfu import files
from mhfu.cli import main
from mhfu.em.chain import Chain, Edge, simplify
from mhfu.em.moveset import Moveset


def test_simplify():
    guards = ("phase!=3", "phase!=2", "phase==1", "+0x280==0", "phase==1")
    assert simplify(guards) == ("phase==1", "+0x280==0")


def test_edge():
    assert Edge(0, "enter", 0, None, 0, (), (), (), (), computed=True).computed


def test_game(game):
    for species in files.EM_SPECIES:
        chain = Chain(Moveset(game.species_overlay(species)))
        assert chain.enter.function is not None and chain.pairs
        assert not chain.walker.truncated
    chain = Chain(Moveset(game.species_overlay(75)))
    succ = {target for edge in chain.pairs[1, 4].next for target in edge.targets}
    assert succ == {(0, 3), (0, 6), (2, 2)}
    collided = next(edge for edge in chain.pairs[1, 4].next if edge.targets == ((0, 6),))
    assert collided.guards == ("phase==3", "collided")
    assert chain.enter.resolve(1, 0) == ((1, 0), (1, 1))
    assert (1, 4) in chain.predecessors()[0, 6]


def test_cli(game, capsys):
    assert main(["chain", "75", "1", "4", "--data", str(game.root)]) == 0
    assert "collided" in capsys.readouterr().out
