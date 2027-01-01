# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import base64
import io
import struct
import time

import pytest
from mhfu import addresses, hitbox, hitzone
from mhfu.cli import main
from mhfu.entries import ACTION_INPUT_BASE
from mhfu.testing import hit_block
from mhfu_live import Session, shell_anim
from mhfu_live import shell as shell_module
from mhfu_live.shell import Shell
from mhfu_live.shell_base import FREEZE_BITS

MON = addresses.RAM.start + 0x90_0000  # entities, hurtbox set and grids inside the fake's memory
MON2 = MON + 0x1_0000
SET = addresses.RAM.start + 0xA0_0000
GRIDS = addresses.RAM.start + 0xA1_0000
ACTIONS = addresses.RAM.start + 0xA2_0000
BLOCK = addresses.RAM.start + 0xB0_0000  # a port's hit block
E = addresses.ENTITY
BRIDGE = addresses.CLI_BRIDGE_BLOCK
B = addresses.CLI_BRIDGE


@pytest.fixture
def live_shell(live_session):
    return Shell(live_session, stdout=io.StringIO())


def run(shell: Shell, line: str) -> str:
    out = shell.stdout
    out.seek(0)
    out.truncate()
    shell.onecmd(line)
    return out.getvalue().rstrip("\n")


def until(done, seconds: float = 3.0) -> None:
    """Real time, for the shell's background threads."""
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.01)


def monster(fake, base=MON, slot=1, species=0x4B, health=900, vtable=addresses.TIGREX_VTABLE):
    fake.poke("I", addresses.ENTITY_REGISTRY + 4 * slot, base)
    fake.poke("I", base + E.VTABLE, vtable)
    fake.poke("B", base + E.SPECIES, species)
    fake.poke("H", base + E.HP, health)
    fake.poke("f", base + E.SIZE_SCALE, 1.0)
    fake.poke("3f", base + E.POSITION, 1.0, 2.0, 3.0)


def test_help(live_shell):
    assert "  anim play slot action  " in run(live_shell, "help")
    assert run(live_shell, "help get mon").startswith("usage: get mon slot [field]")
    assert "one of: get player hp, get player pos" in run(live_shell, "get player")
    assert "invalid integer value" in run(live_shell, "set player hp many")
    assert run(live_shell, "nonsense").startswith("! unknown command 'nonsense'")
    assert run(live_shell, "# a comment") == ""
    assert live_shell.onecmd("quit") and live_shell.onecmd("EOF")


def test_complete(live_shell):
    assert live_shell.completenames("an") == ["anim"]
    assert live_shell.completedefault("p", "anim p", 5, 6) == ["play"]
    assert live_shell.completedefault("", "get player ", 11, 11) == ["hp", "pos", "stamina"]


def test_player(live_shell, fake):
    assert run(live_shell, "get player hp").startswith("! no player entity")
    player_address = addresses.PLAYER_ENTITY
    fake.poke("I", player_address + E.VTABLE, addresses.PLAYER_ENTITY_VTABLE)
    fake.poke("H", player_address + E.HP, 55)
    fake.poke("H", player_address + E.HP_CAP, 100)
    fake.poke("H", player_address + E.MAX_HP, 150)
    assert run(live_shell, "get player hp") == "HP 55/150 (cap 100)"
    run(live_shell, "set player hp 0x64")
    assert run(live_shell, "get player hp") == "HP 100/150"
    run(live_shell, "set player pos 1 2.5 -3")
    assert fake.peek("3f", player_address + E.POSITION) == (1.0, 2.5, -3.0)
    assert run(live_shell, "get player pos") == "pos (1.0, 2.5, -3.0)"
    run(live_shell, "set player stamina 120")
    assert (
        fake.peek("H", addresses.PLAYER_STAMINA)
        == fake.peek("H", addresses.PLAYER_STAMINA_HEAP)
        == (120,)
    )
    assert run(live_shell, "get player stamina") == "stamina 120"


def test_timer_and_sys(live_shell, fake):
    run(live_shell, "set timer 90")
    timer_address = addresses.QUEST_SINGLETON + addresses.QUEST.TIMER
    assert fake.peek("I", timer_address) == fake.peek("I", addresses.QUEST_TIMER_MIRROR) == (2700,)
    assert run(live_shell, "get timer") == "quest timer 01:30 (2700 frames)"
    fake.poke("B", addresses.SCREEN_STATE, 17)
    fake.poke("I", addresses.SCENE_OBJECT, addresses.SCENE_QUEST)
    fake.poke("H", addresses.AREA_INDEX, 100)
    assert run(live_shell, "sys screen") == "screen 17 (IN_AREA), scene SCENE_QUEST"
    assert run(live_shell, "sys section") == "area 100, sub-area 0"
    monster(fake)
    assert run(live_shell, "sys status") == (
        "screen=17 (IN_AREA) area=100 timer=01:30 monsters=1 player_hp=n/a"
    )


def test_paint(live_shell, fake):
    assert run(live_shell, "paint on").startswith("map paint on")
    until(lambda: fake.peek("B", addresses.MAP_PAINT) == (0xFF,))
    run(live_shell, "paint off")
    assert fake.peek("B", addresses.MAP_PAINT) == (0,) and not live_shell.tasks


def test_monsters(live_shell, fake):
    assert run(live_shell, "ls mon") == "(no monsters loaded)"
    monster(fake)
    monster(fake, MON2, slot=3, species=0x46, health=100, vtable=addresses.POPO_VTABLE)
    rows = run(live_shell, "ls mon").splitlines()
    assert rows[0].split() == ["slot", "entity", "species", "name", "hp", "size", "pos"]
    assert rows[2].split()[2:5] == ["0x4B", "Tigrex", "900"]
    assert rows[3].split()[2:5] == ["0x46", "Popo", "100"]
    fake.poke(
        "I",
        addresses.QUEST_SINGLETON + addresses.QUEST.TARGETS + addresses.QUEST_TARGET.EM_ID,
        0x4B,
    )
    fake.poke(
        "H", addresses.QUEST_SINGLETON + addresses.QUEST.TARGETS + addresses.QUEST_TARGET.COUNT, 1
    )
    assert len(run(live_shell, "ls bigmon").splitlines()) == 3
    assert run(live_shell, "get mon 1 species") == "species = 0x4B Tigrex"
    assert "pos = (1.0, 2.0, 3.0)" in run(live_shell, "get mon 1")
    assert run(live_shell, "get mon 2").startswith("! no entity in slot 2")
    run(live_shell, "set mon 1 size 2")
    assert fake.peek("f", MON + E.SIZE_SCALE) == fake.peek("f", MON + E.SIZE_RADIUS) == (2.0,)
    assert fake.peek("3f", MON + E.RENDER_SCALE) == (2.0, 2.0, 2.0)
    run(live_shell, "set mon 1 hp 5")
    assert fake.peek("H", MON + E.HP) == (5,)
    run(live_shell, "set mon 1 pos 4 5 6")
    assert fake.peek("3f", MON + E.POSITION) == (4.0, 5.0, 6.0)
    assert run(live_shell, "set mon 1 pos 4") == "! pos takes 3 value(s)"


def test_aggro(live_shell, fake):
    monster(fake)
    sight = (
        addresses.SPECIES_TABLE + 0x4B * addresses.SPECIES.stride + addresses.SPECIES.SIGHT_RADIUS
    )
    fake.poke("f", sight, 1500.0)
    run(live_shell, "mon aggro 1 off")
    assert fake.peek("f", sight) == (1.0,) and fake.peek("f", MON + E.ENGAGE) == (0.0,)
    run(live_shell, "mon aggro 1 off")  # a second calm keeps the first radius
    run(live_shell, "mon aggro 1 on")
    assert fake.peek("f", sight) == (1500.0,) and fake.peek("f", MON + E.ENGAGE) == (1.0,)


def test_state(live_shell, monkeypatch):
    assert "no savestate commands" in run(live_shell, "state save /tmp/x.ppst")
    calls = []
    monkeypatch.setattr(live_shell.session.client, "load_state", calls.append)
    assert run(live_shell, "state load /tmp/x.ppst").startswith("loaded /tmp/x.ppst")
    assert calls == ["/tmp/x.ppst"]


def test_anim_ls_and_table(live_shell, fake):
    monster(fake)
    fake.poke("3H", MON + E.ANIM_INPUT, ACTION_INPUT_BASE + 5, 1205, 1405)
    fake.poke("I", MON + E.FREEZE_GATE, FREEZE_BITS)
    assert run(live_shell, "anim ls 1") == (
        "mon 1 Tigrex: action 5 (inputs 1005/1205/1405), move (0, 0), AI halted"
    )
    assert "not a pointer" in run(live_shell, "anim table 1")
    fake.poke("I", MON + E.ACTION_LIST, ACTIONS)
    for row in range(3):
        fake.poke("BB", ACTIONS + 8 * row, row, 0xFF)
    rows = run(live_shell, "anim table 1 --rows 3").splitlines()[-3:]
    assert [row.split()[2:4] for row in rows] == [["0", "0xFF"], ["1", "0xFF"], ["2", "0xFF"]]


def test_record(live_shell, fake):
    monster(fake)
    fake.poke("B", MON + E.MAIN_STATE, 3)
    assert "MAIN_STATE" in run(live_shell, "anim record 1 start --cell main_state")
    rec = live_shell.tasks["record 1"]
    until(lambda: rec.hits[3] >= 2)
    fake.poke("B", MON + E.MAIN_STATE, 7)
    until(lambda: rec.hits[7] >= 1)
    out = run(live_shell, "anim record 1 stop").splitlines()
    assert "2 distinct MAIN_STATE values" in out[0]
    assert [row.split()[0] for row in out[3:]] == ["3", "7"]
    assert run(live_shell, "anim record 1 stop") == "not recording mon 1"
    assert "not an integer ENTITY field" in run(live_shell, "anim record 1 start --cell position")


@pytest.fixture
def lua(fake):
    """Extra RAM for the bridge block, and cli_bridge.lua's side of it, run on each ACK read."""
    fake.memory.extend(bytes(BRIDGE + 0x40 - fake.base - len(fake.memory)))

    def tick(address):
        if address != BRIDGE + B.ACK:
            return
        magic, seq, cmd, _slot, arg = fake.peek("5I", BRIDGE)
        if magic == shell_anim.MAGIC and fake.peek("I", BRIDGE + B.ACK) != (seq,):
            fake.poke("I", BRIDGE + B.ACK, seq)
            if cmd == shell_anim.Opcode.FORCE_ACTION:
                fake.poke("I", BRIDGE + B.STATUS, arg)
                fake.poke("I", MON + E.CLIP, MON + 0x100 * (arg // 2))
                fake.poke("I", MON + E.ACTION_TABLE, MON)

    fake.on_read.append(tick)
    return fake


def test_bridge_unreachable(live_shell, fake):
    monster(fake)
    assert run(live_shell, "bridge status").startswith("bridge not reachable")
    assert run(live_shell, "anim play 1 5").startswith("! bridge not reachable")


def test_bridge(live_shell, lua):
    monster(lua)
    lua.poke("I", BRIDGE + B.SEQ, 41)
    out = run(live_shell, "anim play 1 7").splitlines()
    assert "[seq 42]" in out[0] and out[1] == "  acked and held on a live monster"
    assert lua.peek("5I", BRIDGE) == (shell_anim.MAGIC, 42, 1, 1, 7)
    [write] = [
        message
        for message in lua.received
        if message["event"] == "memory.write" and message["address"] == BRIDGE
    ]
    assert len(base64.b64decode(write["base64"])) == B.ACK  # the whole command in one write
    assert "in step" in run(live_shell, "bridge status")
    assert run(live_shell, "anim stop 1") == "released mon 1 [seq 43]"
    assert lua.peek("I", BRIDGE + B.STATUS) == (0,)
    lua.poke("I", MON + E.FREEZE_GATE, FREEZE_BITS | 1)
    run(live_shell, "ai freeze 1 off")
    assert lua.peek("I", MON + E.FREEZE_GATE) == (1,)


def test_bridge_stalled(live_shell, lua):
    monster(lua)
    lua.on_read.clear()
    assert "no ack" in run(live_shell, "anim play 1 7")
    assert "behind" in run(live_shell, "bridge status")
    assert run(live_shell, "anim stop 1").endswith(f"; no ack: {shell_anim.STALLED}")
    assert "no ack at action 0" in run(live_shell, "anim sweep 1 0 3")


def test_sweep(live_shell, lua, tmp_path):
    monster(lua)
    csv = tmp_path / "sweep.csv"
    out = run(live_shell, f"anim sweep 1 0 3 --dwell 0 --out {csv}").splitlines()
    assert "4 actions reach 2 clips" in out
    assert "0x000000  0,1" in out and "0x000100  2,3" in out
    assert csv.read_text().splitlines()[1:3] == ["0,0,0x0,1", "1,0,0x0,1"]
    assert lua.peek("I", BRIDGE + B.CMD) == (shell_anim.Opcode.CLEAR,)


def test_watch_and_py(live_shell, fake, monkeypatch):
    fake.poke("H", addresses.AREA_INDEX, 7)
    out = run(live_shell, "watch -n 2 -i 0 sys section").splitlines()
    assert out == [
        "watch [1/2] sys section",
        "area 7, sub-area 0",
        "watch [2/2] sys section",
        "area 7, sub-area 0",
    ]
    seen = {}
    monkeypatch.setattr(
        shell_module.code, "interact", lambda **kwargs: seen.update(kwargs["local"])
    )
    run(live_shell, "py")
    assert {"s", "game", "player", "monsters", "a", "run"} <= seen.keys()


def test_errors_keep_the_shell(live_shell, monkeypatch):
    monkeypatch.setattr(Shell, "monster", lambda self, slot: 1 / 0)
    assert run(live_shell, "anim ls 1") == "! ZeroDivisionError: division by zero"


def test_connect(live_shell, fake):
    assert run(live_shell, f"connect --port {fake.port}") == f"attached to port {fake.port}"
    live_shell.session.close()


# --- hitzone and hitbox ---


def hurtboxes(fake, species=0x4B):
    row = addresses.SPECIES_TABLE + species * addresses.SPECIES.stride
    fake.poke("I", row + addresses.SPECIES.HURTBOX_SET, SET)
    for index in range(3):
        address = SET + index * hitzone.STRIDE
        fake.poke("4H", address, index + 1, index % 2, index, index)
        fake.poke("f", address + addresses.HIT_VOLUME.RADIUS, 50.0)
    fake.poke("4H", SET + 3 * hitzone.STRIDE, *[hitzone.SENTINEL_BONE] * 4)
    grid = addresses.HITZONE_GRID.size
    table = GRIDS + 2 * grid
    fake.poke("I", row + addresses.SPECIES.HITZONE_STATES, table)
    fake.poke("2I", table, GRIDS, GRIDS + grid)
    fake.poke("B", GRIDS + grid + 3, 45)  # state 1, row 0, shot


def test_hitzone(live_shell, fake):
    monster(fake)
    hurtboxes(fake)
    fake.poke("b", MON + E.HITZONE_STATE, 1)
    out = run(live_shell, "hitzone show 1").splitlines()
    assert out[0] == f"mon 1 Tigrex: 3 hurtboxes at 0x{SET:08X}"
    assert out[3].split()[:3] == ["0", "1", "sphere"] and out[4].split()[2] == "capsule"
    assert out[-10] == f"hitzone state 1 at 0x{GRIDS + addresses.HITZONE_GRID.size:08X}, current:"
    assert out[-7].split()[:5] == ["0", "0", "0", "0", "45"]
    run(live_shell, "hitzone setvol 1 1 9 75.5")
    volume = hitzone.HitVolume(live_shell.mem, SET + hitzone.STRIDE)
    assert (volume.bone, volume.shape, volume.radius) == (9, 1, 75.5)
    assert "not 0..2" in run(live_shell, "hitzone setvol 1 3 9 1")
    run(live_shell, "hitzone setwk 1 0 6 ice 150")
    assert fake.peek("B", GRIDS + 6 * hitzone.GRID_COLS + 8) == (150,)
    run(live_shell, "hitzone setwk 1 1 2 0 10")
    assert fake.peek("B", GRIDS + addresses.HITZONE_GRID.size + 2 * hitzone.GRID_COLS) == (10,)
    assert "percent 0..255" in run(live_shell, "hitzone setwk 1 0 7 0 10")


def test_hitbox_needs_data(live_shell, fake, monkeypatch):
    monkeypatch.delenv("MHFU_DATA", raising=False)
    monster(fake)
    assert "no extracted game" in run(live_shell, "hitbox show 1")


def test_hitbox(live_shell, fake, game):
    ovl = game.species_overlay(75)
    fake.memory[ovl.base - fake.base : ovl.end - fake.base] = ovl.data
    live_shell.data = game.root
    monster(fake)
    [table] = [table for table in hitbox.tables(ovl) if len(table.attacks) > 100]
    out = run(live_shell, "hitbox show 1").splitlines()
    assert (
        out[0] == f"mon 1 Tigrex: {len(table.attacks)} attacks at 0x{table.records:08X} (em75.ovl)"
    )
    run(live_shell, "hitbox set 1 1 power 99")
    assert fake.peek("B", table.records + hitbox.RECORD + addresses.ATTACK_RECORD.POWER) == (99,)
    one = run(live_shell, "hitbox show 1 1").splitlines()
    assert "power 99" in one[0] and len(one) == 3 + len(table.volume_for(1).volumes)
    run(live_shell, "hitbox setvol 1 1 0 5 12.5")
    volume = hitzone.HitVolume(live_shell.mem, table.volume_for(1).address)
    assert (volume.bone, volume.radius) == (5, 12.5)
    monster(fake, MON2, slot=2, species=76)  # a subspecies em75.ovl serves
    assert run(live_shell, "hitbox show 2").splitlines()[0].endswith("(em75.ovl)")
    fake.poke("I", table.volume_table, 0)
    assert "relocated" in run(live_shell, "hitbox show 1")


def test_a_ports_hitbox_is_its_blocks(live_shell, fake, game):
    ovl = game.species_overlay(75)
    fake.memory[ovl.base - fake.base : ovl.end - fake.base] = ovl.data
    live_shell.data = game.root
    number, step = int(addresses.OWN_SPECIES), hitbox.RECORD
    monster(fake, species=number)
    front = BLOCK + addresses.HIT_BLOCK.step
    sets = front + addresses.HIT_FRONT.SET_TABLE
    records = sets + 4 * 57  # behind the game's 56 and the port's one
    volumes = records + 2 * step
    body = bytearray(volumes - front)
    struct.pack_into("<I", body, addresses.HIT_FRONT.RECORDS, records)
    struct.pack_into("<I", body, sets - front + 4 * 56, volumes)
    body[records - front + step + addresses.ATTACK_RECORD.POWER] = 42
    body[records - front + step + addresses.ATTACK_RECORD.VOLUME_SET] = 56
    body += hitzone.pack(7, hitzone.SPHERE, 0, 0, 0, 33.0, (0.0,) * 3, (0.0,) * 3)
    body += hitzone.SENTINEL
    for address, data in hit_block("zinogre", BLOCK, number, bytes(body), attacks=2, sets=1):
        fake.memory[address - fake.base : address - fake.base + len(data)] = data
    out = run(live_shell, "hitbox show 1").splitlines()
    assert out[0] == f"mon 1 zinogre: 2 attacks at 0x{records:08X} (the block of zinogre)"
    one = run(live_shell, "hitbox show 1 1").splitlines()
    assert "power 42" in one[0] and one[-1].split()[:2] == ["0", "7"]
    run(live_shell, "hitbox set 1 1 power 99")
    assert fake.peek("B", records + step + addresses.ATTACK_RECORD.POWER) == (99,)


# --- the command ---


def test_cli(fake, monkeypatch, tmp_path, capsys):
    attach = Session.attach
    monkeypatch.setattr(shell_module, "HISTORY", tmp_path / "history")
    monkeypatch.setattr(Session, "attach", lambda port, host: attach(fake.port, timeout=5))
    monkeypatch.setattr("sys.stdin", io.StringIO("sys section\nquit\n"))
    fake.poke("H", addresses.AREA_INDEX, 3)
    assert main(["shell"]) == 0
    assert "area 3, sub-area 0" in capsys.readouterr().out


def test_cli_fails_cleanly(monkeypatch, capsys):
    def attach(port, host):
        raise ConnectionError("no debugger")

    monkeypatch.setattr(Session, "attach", attach)
    assert main(["shell", "--port", "1"]) == 1
    assert "mhfu shell: no debugger" in capsys.readouterr().err
