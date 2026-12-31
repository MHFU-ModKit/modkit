# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu import addresses, inject
from mhfu.cli import main
from mhfu.entries import ACTION_INPUT_BASE, ACTION_INPUT_STEP, entry_clip
from mhfu_live import Launcher, Session, clips, rig
from mhfu_live.cli import clips as cli
from mhfu_live.shell_anim import MAGIC, Opcode
from ppsspp_debug import Lane

MON, PACK = (
    addresses.RAM.start + 0x90_0000,
    addresses.RAM.start + 0x91_0000,
)  # inside the fake's memory
E, B, CB, BR = (
    addresses.ENTITY,
    addresses.CLIP_BLOCK,
    addresses.CLI_BRIDGE,
    addresses.CLI_BRIDGE_BLOCK,
)
STREAMS, SLOTS = 6, 100
FILLED = {0: 58, 3: 164, 100: 202, 101: 228}
"""Entry -> frames, in every part."""


def clip_at(entry: int, part: int) -> int:
    """The fake pack's offset of the clip part `part` plays for `entry`."""
    return 0x1000 + 0x100 * (entry * 3 + part)


class Engine:
    """A Tigrex in registry slot 1 over a 3-part pack, cli_bridge.lua's side of the block, and
    an executor that dispatches a forced entry once, on a read of ANIM_INPUT, unless `parked`,
    and again whenever the action's phase cursor reads zero (a restart)."""

    def __init__(self, fake) -> None:
        self.fake = fake
        self.parked = False
        self.frames = dict(FILLED)
        fake.memory.extend(bytes(BR + 0x40 - fake.base - len(fake.memory)))
        fake.poke("I", addresses.ENTITY_REGISTRY + 4, MON)
        fake.poke("I", MON + E.VTABLE, addresses.TIGREX_VTABLE)
        fake.poke("B", MON + E.SPECIES, 0x4B)
        fake.poke("I", MON + E.ACTION_TABLE, PACK)
        fake.poke("3B", MON + E.PHASE, 4, 0, 0)
        table = 8 * (STREAMS + 1)
        for stream_index in range(STREAMS):
            fake.poke("2I", PACK + 8 * stream_index, SLOTS, table + 4 * SLOTS * stream_index)
            fake.poke(f"{SLOTS}I", PACK + table + 4 * SLOTS * stream_index, *[clips.EMPTY] * SLOTS)
        for entry in FILLED:
            for part in range(3):
                stream, slot = entry_clip(entry, part)
                fake.poke("I", PACK + table + 4 * (SLOTS * stream + slot), clip_at(entry, part))
        self.force: int | None = None
        self.pending = False
        self.forced: list[int] = []
        fake.on_read.append(self.tick)

    def block(self, part: int) -> int:
        return MON + E.CLIP_BLOCKS + part * (B.size or 0)

    def tick(self, address: int) -> None:
        fake = self.fake
        if address == BR + CB.ACK:
            magic, seq, cmd, _slot, arg = fake.peek("5I", BR)
            if magic == MAGIC and fake.peek("I", BR + CB.ACK) != (seq,):
                fake.poke("I", BR + CB.ACK, seq)
                self.force = arg if cmd == Opcode.FORCE_ACTION else None
                self.pending = True
                self.forced.append(arg if cmd == Opcode.FORCE_ACTION else -1)
        if address == MON + E.ANIM_INPUT and self.force is not None:
            if (self.pending and not self.parked) or fake.peek("B", MON + E.PHASE) == (0,):
                self.dispatch(self.force)
                self.pending = False
                fake.poke("B", MON + E.PHASE, 1)
        for part in range(3):
            if address == self.block(part) + B.PHASE:
                (phase,) = fake.peek("f", address)
                fake.poke("f", address, phase + 1)

    def dispatch(self, entry: int) -> None:
        """Entries 24 and 25 drive the head alone, as em75's do."""
        fake = self.fake
        parts = (1,) if entry in (24, 25) else range(3)
        for part in parts:
            fake.poke(
                "H",
                MON + E.ANIM_INPUT + 2 * part,
                entry + ACTION_INPUT_BASE + part * ACTION_INPUT_STEP,
            )
        if entry not in self.frames:
            return  # an empty entry keeps the clips
        for part in parts:
            address = self.block(part)
            fake.poke("2f", address + B.PHASE, 0.0, 2.0)
            fake.poke("f", address + B.END, float(self.frames[entry]))
            fake.poke("I", address + B.NODE, PACK + clip_at(entry, part))


@pytest.fixture
def engine(fake):
    return Engine(fake)


def test_pack_reads_the_slot_tables(live_session, engine):
    pack = clips.Pack.read(live_session.mem, PACK)
    assert pack.holding(PACK + clip_at(100, 2)) == ((5, 0),)
    assert pack.entries() == sorted(FILLED)
    with pytest.raises(ValueError):
        clips.Pack.read(live_session.mem, MON)


def test_play(live_session, engine):
    played = clips.play(live_session, 100)
    assert (played.dispatched, played.kicked) == (True, False)
    assert [part.held for part in played.parts] == [((1, 0),), ((3, 0),), ((5, 0),)]
    assert all(part.resolved and part.moved and part.end == 202 for part in played.parts)
    assert clips.verdict(played, clips.Expect((1, 3, 5), 202)) == []
    assert clips.verdict(played, clips.Expect((1, 3, 5), 200)) == [
        f"part {part} is 202 frames, the build 200" for part in range(3)
    ]
    assert engine.forced == [100]


def test_play_restarts_a_parked_action(live_session, engine):
    engine.parked = True
    played = clips.play(live_session, 3)
    assert (played.dispatched, played.kicked) == (True, True)
    assert played.parts[0].end == 164


def test_play_again_restarts_at_once(live_session, engine):
    clips.play(live_session, 3)
    engine.parked = True
    start = live_session.now()
    played = clips.play(live_session, 3)
    assert (played.dispatched, played.kicked) == (True, True) and played.parts[0].resolved
    assert live_session.now() - start < 1.0


def test_an_empty_entry_keeps_the_clip(live_session, engine):
    clips.play(live_session, 3)
    played = clips.play(live_session, 104)
    assert played.dispatched and [part.held for part in played.parts] == [
        ((0, 3),),
        ((2, 3),),
        ((4, 3),),
    ]
    assert clips.verdict(played, None) == [
        f"part {part} keeps stream {2 * part} slot 3: stream {2 * part + 1} slot 4 is empty"
        for part in range(3)
    ]


def test_a_head_only_entry(live_session, engine):
    clips.play(live_session, 3)
    played = clips.play(live_session, 25)
    assert played.dispatched and [part.taken for part in played.parts] == [False, True, False]
    assert clips.verdict(played, None) == [
        "part 0 was not dispatched",
        "part 1 keeps stream 2 slot 3: stream 2 slot 25 is empty",
        "part 2 was not dispatched",
    ]


def test_no_dispatch(live_session, engine):
    engine.parked = True
    engine.fake.on_read.insert(0, lambda _: engine.fake.poke("B", MON + E.PHASE, 4))
    played = clips.play(live_session, 3, timeout=1.0)
    assert not played.dispatched and "no dispatch" in clips.verdict(played, None)


def test_sweep_releases(live_session, engine):
    assert [played.entry for played in clips.sweep(live_session, [0, 101])] == [0, 101]
    assert engine.forced == [0, 101, -1]


def test_sweep_plays_a_head_only_dispatch_again(live_session, engine):
    played = list(clips.sweep(live_session, [3, 25]))
    assert engine.forced == [3, 25, -1, 25, -1, 25, -1]
    assert [
        (sweep_result.tries, all(part.taken for part in sweep_result.parts))
        for sweep_result in played
    ] == [(1, True), (3, False)]


def test_read_expect(tmp_path):
    path = tmp_path / "slots.csv"
    path.write_text(
        "slot,driven_by,pairs,host_streams,port_streams,host_frames,port_frames,shared,source,clip\n"
        "0,,0,,0 2 4,,58,1,same 211,\n"
        '100,"(1,13)",1,,1 3 5,,202,1,same 248,\n'
        '104,"(3,2)",1,,,,,,,\n'
    )
    assert clips.read_expect(path) == {
        0: clips.Expect((0, 2, 4), 58),
        100: clips.Expect((1, 3, 5), 202),
    }


def test_deploy(tmp_path):
    stick = tmp_path / "PSP"
    (stick / "PLUGINS/mhfu_framework/inject").mkdir(parents=True)
    with pytest.raises(FileNotFoundError, match="mhfu-port inject"):
        clips.deploy("zin", stick=stick)
    (stick / "PLUGINS/mhfu_framework/inject/zin.bin").write_bytes(b"pac")
    lib = stick / "PLUGINS/mhfu_framework/mods/lib"
    lib.mkdir(parents=True)
    (lib / "zin_clips.lua").write_text("return {}\n")
    with pytest.raises(FileNotFoundError, match="zin_hit.lua"):
        clips.deploy("zin", stick=stick)
    (lib / "zin_hit.lua").write_text("return {}\n")
    wrote = clips.deploy("zin", stick=stick)
    assert sorted(path.name for path in wrote) == ["cli_bridge.lua", "mhfu_port.lua", "zin.lua"]
    mods = stick / "PLUGINS/mhfu_framework/mods"
    rider = (mods / "zin.lua").read_text()
    assert rider == inject.port_mod("zin", "zin.bin", 75, [77], brain=False)
    assert "species = 75, replace = { 77 }" in rider
    assert 'pac = "zin.bin", moves = {}, rules = {}' in rider
    with pytest.raises(FileNotFoundError, match="zin_moves.lua"):
        clips.deploy("zin", stick=stick, brain=True)
    (lib / "zin_moves.lua").write_text("return {}\n")
    clips.deploy("zin", stick=stick, brain=True)
    assert "moves = {}" not in (mods / "zin.lua").read_text()
    inject.write_port_mod(mods, "old", "old.bin", 75, [77])
    (mods / "older_rig.lua").write_text(
        '-- older_rig.lua, GENERATED by mhfu.live.clips\nport.define{ name = "older" }\n'
    )
    (mods / "own.lua").write_text("-- not ours\n")
    (mods / "own_rig.lua").write_text('port.define{ name = "mine" }\n')
    said = []
    clips.deploy("zin", replace=[75], stick=stick, log=said.append)
    assert sorted(path.name for path in mods.glob("*.lua")) == [
        "cli_bridge.lua",
        "own.lua",
        "own_rig.lua",
        "zin.lua",
    ]
    assert said[0] == "zin: the ride replaces Tigrex, over the installed choice Giadrome"
    assert [line.split()[1] for line in said[1:]] == ["old.lua", "older_rig.lua"]
    (mods / "zin.lua").write_text("-- mine\n")
    with pytest.raises(ValueError, match="not a generated mod"):
        clips.deploy("zin", stick=stick)
    assert (mods / "zin.lua").read_text() == "-- mine\n"


def test_cli(fake, engine, clock, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(rig, "running", lambda launcher: True)
    monkeypatch.setattr(
        Session, "launch", lambda *addresses, **kwargs: Session.attach(fake.port, timeout=5)
    )
    expect, out = tmp_path / "slots.csv", tmp_path / "sweep.csv"
    rows = [
        f"{entry},{' '.join(map(str, range(entry // 100, 6, 2)))},{frames}"
        for entry, frames in FILLED.items()
    ]
    expect.write_text("\n".join(["slot,port_streams,port_frames", *rows]) + "\n")
    engine.frames[101] = 200
    argv = ["--lane", "3", "--expect", str(expect), "--out", str(out)]
    assert main(["clips", "sweep", *argv]) == 1
    text = capsys.readouterr().out.splitlines()
    assert text[-2].startswith(" 101  200/200/200") and "the build 228" in text[-2]
    assert text[-1] == "3/4 entries right on every part"
    assert out.read_text().splitlines()[0] == ",".join(cli.FIELDS)
    assert len(out.read_text().splitlines()) == 1 + 4 * 3
    assert main(["clips", "play", "100", "--lane", "3"]) == 0
    assert "part 1: stream 3 slot 0, 202 frames" in capsys.readouterr().out
    assert cli.entries(["3", "100-102"]) == [3, 100, 101, 102]


def test_ride_deploys_to_the_launchers_lane(monkeypatch):
    seen = []
    monkeypatch.setattr(clips, "deploy", lambda *args, **kwargs: seen.append(args))

    def no_boot(*args, **kwargs):
        raise RuntimeError("no boot here")

    monkeypatch.setattr(clips.Rig, "open", no_boot)
    with pytest.raises(RuntimeError):
        clips.ride("zin", launcher=Launcher(lane=3))
    assert seen == [("zin", None, clips.TIGREX, (clips.GIADROME,), Lane(3).stick, None)]
