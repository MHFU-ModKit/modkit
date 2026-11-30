# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Shell commands on a monster's animation and AI: observers over the debugger, and holds
through the framework bridge.

The bridge is the CLI_BRIDGE block the framework's cli_bridge.lua polls every game tick: the
shell writes a command under a new SEQ, the script applies it and copies SEQ to ACK. The block
is in extra RAM, so it needs the plugin's memory=64, cli_bridge.lua loaded, and a cold boot.
"""

from __future__ import annotations

import argparse
import csv
import struct
from collections import defaultdict
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path
from typing import TYPE_CHECKING

from mhfu import addresses
from mhfu.addresses import Field
from mhfu.memory import Memory
from mhfu.views import View, u32
from ppsspp_debug import DebuggerError

from mhfu_live.shell_base import FREEZE_BITS, CommandError, Monster, Poller, integer, table

if TYPE_CHECKING:
    from mhfu_live.session import Session
    from mhfu_live.shell import Shell

__all__ = ["Bridge", "MAGIC", "Opcode", "STALLED", "register"]

MAGIC = 0x4D484252
"""CLI_BRIDGE.MAGIC once a command is written ("MHBR")."""
PROBE_MARK = 0xC0FFEE01
ACK_TIMEOUT = 10.0
"""cli_bridge.lua acks on its next tick, 2 Hz under mhfu_port, and seconds late while the emulator
retranslates after a breakpoint was set (3.3 s measured); no ack in this long means it is not
running."""
RECORD_PERIOD = 0.1
STALLED = "the game is paused or cli_bridge.lua is not loaded"
ROW = struct.Struct("<BB")
"""The start of a big monster's ACTION_LIST row: action id, category (0xFF for most)."""


class Opcode(IntEnum):
    """CLI_BRIDGE.CMD values."""

    FORCE_ACTION = 1
    FREEZE = 2
    CLEAR = 3
    MOVE = 4
    """Play CLI_BRIDGE.MOVE (`mhfu_live.moves`)."""


class BridgeBlock(View):
    struct = addresses.CLI_BRIDGE

    magic = u32(addresses.CLI_BRIDGE.MAGIC)
    seq = u32(addresses.CLI_BRIDGE.SEQ)
    cmd = u32(addresses.CLI_BRIDGE.CMD)
    slot = u32(addresses.CLI_BRIDGE.SLOT)
    arg = u32(addresses.CLI_BRIDGE.ARG)
    ack = u32(addresses.CLI_BRIDGE.ACK)
    status = u32(addresses.CLI_BRIDGE.STATUS)
    probe = u32(addresses.CLI_BRIDGE.PROBE)


_WORD = struct.Struct("<I")


class Bridge:
    """The command block at CLI_BRIDGE_BLOCK."""

    def __init__(self, mem: Memory) -> None:
        self.block = BridgeBlock(mem, addresses.CLI_BRIDGE_BLOCK)

    def reachable(self) -> bool:
        """The block is backed by memory: extra RAM is mapped."""
        try:
            self.block.probe = PROBE_MARK
            return self.block.probe == PROBE_MARK
        except DebuggerError:
            return False

    def send(self, opcode: Opcode, slot: int, arg: int = 0, arg2: int = 0) -> int:
        """Write a command in one write, so the script never sees half of it; returns its SEQ.

        SEQ continues from the block's, so it differs from ACK, which is what makes it new.
        Clearing also zeroes STATUS, which the script stops writing but never resets.
        """
        block, cli_bridge = self.block, addresses.CLI_BRIDGE
        seq = (block.seq + 1) & 0xFFFF_FFFF
        command = {
            cli_bridge.MAGIC: MAGIC,
            cli_bridge.SEQ: seq,
            cli_bridge.CMD: opcode,
            cli_bridge.SLOT: slot,
            cli_bridge.ARG: arg,
            cli_bridge.ARG2: arg2,
        }
        words = bytearray(cli_bridge.ACK)  # the command words are the ones before ACK
        for address, value in command.items():
            _WORD.pack_into(words, address, value & 0xFFFF_FFFF)
        block.mem.write(block.base, bytes(words))
        if opcode == Opcode.CLEAR:
            block.status = 0
        return seq

    def request(
        self,
        session: Session,
        opcode: Opcode,
        slot: int,
        arg: int = 0,
        arg2: int = 0,
        timeout: float = ACK_TIMEOUT,
    ) -> tuple[int, bool]:
        """`send`, then wait for the ack: the script sees only the newest SEQ, so a command sent
        before the last one was acked would replace it unseen. Returns (SEQ, acked)."""
        seq = self.send(opcode, slot, arg, arg2)
        try:
            return seq, session.wait(lambda: self.block.ack == seq, timeout, "ack")
        except TimeoutError:
            return seq, False


def _bridge(shell: Shell) -> Bridge:
    bridge = Bridge(shell.mem)
    if not bridge.reachable():
        raise CommandError(
            "bridge not reachable: extra RAM is unmapped; it needs the plugin's memory=64 and "
            "cli_bridge.lua, from a cold boot"
        )
    return bridge


def _send(
    shell: Shell, bridge: Bridge, opcode: Opcode, slot: int, arg: int = 0
) -> tuple[int, bool]:
    return bridge.request(shell.session, opcode, slot, arg)


def _unacked(acked: bool) -> str:
    return "" if acked else f"; no ack: {STALLED}"


def register(shell: Shell) -> None:
    parser = shell.command("anim ls", "the action a monster is animating", anim_ls)
    parser.add_argument("slot", type=integer)
    parser = shell.command("anim record", "collect the values a monster's field takes", anim_record)
    parser.add_argument("slot", type=integer)
    parser.add_argument("action", choices=("start", "stop"))
    parser.add_argument("--cell", default="ANIM_INPUT", help="ENTITY field (default ANIM_INPUT)")
    parser = shell.command(
        "anim table", "a monster's action pointers and descriptor rows", anim_table
    )
    parser.add_argument("slot", type=integer)
    parser.add_argument("--addr", type=integer, help="rows at this address (default ACTION_LIST)")
    parser.add_argument("--stride", type=integer, default=8)
    parser.add_argument("--rows", type=integer, default=48)
    parser = shell.command(
        "anim sweep", "force each action in turn and log the clip it plays", sweep
    )
    parser.add_argument("slot", type=integer)
    parser.add_argument("lo", type=integer, nargs="?", default=0)
    parser.add_argument("hi", type=integer, nargs="?", default=63)
    parser.add_argument("--dwell", type=float, default=2.0, help="seconds per action")
    parser.add_argument("--out", type=Path, help="write the rows to this CSV")
    parser = shell.command("anim play", "force and hold an action (bridge)", anim_play)
    parser.add_argument("slot", type=integer)
    parser.add_argument("action", type=integer)
    parser = shell.command("anim stop", "release a forced action (bridge)", anim_stop)
    parser.add_argument("slot", type=integer)
    parser = shell.command("ai freeze", "halt or resume a monster's AI tick (bridge)", ai_freeze)
    parser.add_argument("slot", type=integer)
    parser.add_argument("on", choices=("on", "off"))
    shell.command("bridge status", "whether the bridge is up and in step", bridge_status)


def _state(monster: Monster) -> str:
    inputs = "/".join(map(str, monster.anim_input))
    ai_state = "halted" if monster.frozen else "live"
    return (
        f"action {monster.action} (inputs {inputs}), move ({monster.main_state}, "
        f"{monster.sub_state}), AI {ai_state}"
    )


def anim_ls(shell: Shell, args: argparse.Namespace) -> str:
    monster = shell.monster(args.slot)
    return f"mon {args.slot} {monster.name}: {_state(monster)}"


# --- record ---


def _cell(name: str) -> tuple[Field, struct.Struct]:
    """An integer ENTITY field, or an array's first element, and how to read it."""
    entity_field = addresses.ENTITY.fields.get(name.upper())
    base = entity_field.type.split("[")[0] if entity_field else ""
    formats = {"u8": "B", "u16": "H", "u32": "I", "s8": "b", "s16": "h", "s32": "i", "ptr": "I"}
    if entity_field is None or base not in formats:
        raise CommandError(f"{name} is not an integer ENTITY field")
    return entity_field, struct.Struct("<" + formats[base])


@dataclass
class Recording:
    """How often each value of `cell` was seen, and when first."""

    cell: Field
    started: float
    hits: dict[int, int] = field(default_factory=lambda: defaultdict(int))
    first: dict[int, float] = field(default_factory=dict)
    poller: Poller | None = None

    def stop(self) -> None:
        if self.poller is not None:
            self.poller.stop()


def anim_record(shell: Shell, args: argparse.Namespace) -> str:
    name = f"record {args.slot}"
    if args.action == "stop":
        rec = shell.tasks.get(name)
        if not isinstance(rec, Recording):
            return f"not recording mon {args.slot}"
        shell.stop(name)
        took = shell.session.now() - rec.started
        rows = [
            [value, f"0x{value:X}", rec.hits[value], f"{rec.first[value]:.1f}s"]
            for value in sorted(rec.hits)
        ]
        head = f"mon {args.slot}: {len(rows)} distinct {rec.cell.name} values over {took:.1f}s"
        return head + ("\n" + table(["value", "hex", "hits", "first"], rows) if rows else "")
    monster = shell.monster(args.slot)
    cell, fmt = _cell(args.cell)
    rec = Recording(cell, shell.session.now())
    address = monster.base + cell

    def tick() -> None:
        (value,) = shell.mem.unpack(fmt, address)
        rec.hits[value] += 1
        rec.first.setdefault(value, shell.session.now() - rec.started)

    rec.poller = Poller(tick, RECORD_PERIOD)
    shell.start(name, rec)
    rate = 1 / RECORD_PERIOD
    return (
        f"recording mon {args.slot} {cell.name} at {rate:g} Hz until `anim record {args.slot} stop`"
    )


# --- table ---


def anim_table(shell: Shell, args: argparse.Namespace) -> str:
    monster = shell.monster(args.slot)
    address = args.addr if args.addr is not None else monster.action_list
    if address not in addresses.RAM:
        raise CommandError(f"ACTION_LIST is 0x{address:08X}, not a pointer; pass --addr")
    stride = max(args.stride, ROW.size)
    data = shell.mem.read(address, stride * args.rows)
    rows = []
    for row_index in range(args.rows):
        row = data[row_index * stride : (row_index + 1) * stride]
        action, kind = ROW.unpack_from(row)
        rows.append(
            [
                row_index,
                f"0x{address + row_index * stride:08X}",
                action,
                f"0x{kind:02X}",
                row.hex(" "),
            ]
        )
    return "\n".join(
        [
            f"mon {args.slot} {monster.name} at 0x{monster.base:08X}: {_state(monster)}",
            f"  ACTION_TABLE 0x{monster.action_table:08X}  CLIP 0x{monster.clip:08X}"
            f"  ACTION_LIST 0x{monster.action_list:08X}",
            f"rows at 0x{address:08X}, stride {stride}; id and kind read as a big monster's row:",
            table(["row", "address", "id", "kind", "bytes"], rows),
        ]
    )


# --- sweep ---


@dataclass
class Step:
    action: int
    input: int
    clip: int
    """CLIP relative to ACTION_TABLE, stable across runs; absolute where that is 0."""
    held: bool


def sweep(shell: Shell, args: argparse.Namespace) -> str:
    monster = shell.monster(args.slot)
    bridge = _bridge(shell)
    if args.hi < args.lo:
        raise CommandError("hi < lo")
    shell.say(
        f"forcing actions {args.lo}..{args.hi} on mon {args.slot}, {args.dwell:g} s each; "
        "watch the screen, Ctrl-C stops"
    )
    shell.say("action  input  clip      held")
    steps: list[Step] = []
    try:
        for action in range(args.lo, args.hi + 1):
            if not _send(shell, bridge, Opcode.FORCE_ACTION, args.slot, action)[1]:
                raise CommandError(f"no ack at action {action}: {STALLED}")
            shell.session.sleep(args.dwell)
            base, clip = monster.action_table, monster.clip
            rel = clip - base if base and clip >= base else clip
            step = Step(action, monster.anim_input[0], rel, bridge.block.status == action)
            steps.append(step)
            shell.say(f"{action:<6}  {step.input:<5}  0x{rel:06X}  {'yes' if step.held else 'no'}")
    except KeyboardInterrupt:
        shell.say("interrupted")
    finally:
        _send(shell, bridge, Opcode.CLEAR, args.slot)
    by_clip: dict[int, list[int]] = defaultdict(list)
    for trial in steps:
        by_clip[trial.clip].append(trial.action)
    rows = [
        [f"0x{clip_address:06X}", ",".join(map(str, acts))]
        for clip_address, acts in sorted(by_clip.items())
    ]
    out = [f"{len(steps)} actions reach {len(by_clip)} clips", table(["clip", "actions"], rows)]
    if args.out:
        with args.out.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["action", "input", "clip", "held"])
            writer.writerows(
                [trial.action, trial.input, f"0x{trial.clip:X}", int(trial.held)] for trial in steps
            )
        out.append(f"wrote {len(steps)} rows to {args.out}")
    return "\n".join(out)


# --- bridge holds ---


def anim_play(shell: Shell, args: argparse.Namespace) -> str:
    monster = shell.monster(args.slot)
    bridge = _bridge(shell)
    seq, acked = _send(shell, bridge, Opcode.FORCE_ACTION, args.slot, args.action)
    lines = [f"forcing action {args.action} on mon {args.slot} [seq {seq}] until `anim stop`"]
    if not acked:
        lines.append(f"  no ack: {STALLED}")
    elif bridge.block.status == args.action:
        lines.append("  acked and held on a live monster")
    else:
        lines.append(f"  acked but not held: the game sees no entity in slot {args.slot}")
    lines.append(f"  now: {_state(monster)}")
    return "\n".join(lines)


def anim_stop(shell: Shell, args: argparse.Namespace) -> str:
    shell.monster(args.slot)
    seq, acked = _send(shell, _bridge(shell), Opcode.CLEAR, args.slot)
    return f"released mon {args.slot} [seq {seq}]{_unacked(acked)}"


def ai_freeze(shell: Shell, args: argparse.Namespace) -> str:
    monster = shell.monster(args.slot)
    enabled = args.on == "on"
    seq, acked = _send(shell, _bridge(shell), Opcode.FREEZE, args.slot, int(enabled))
    if not enabled:
        # the script stops setting the bits but leaves them set, so clear them once here
        monster.freeze_gate &= ~FREEZE_BITS
    return f"ai freeze mon {args.slot} {args.on} [seq {seq}]{_unacked(acked)}"


def bridge_status(shell: Shell, args: argparse.Namespace) -> str:
    bridge = Bridge(shell.mem)
    if not bridge.reachable():
        return "bridge not reachable: extra RAM is unmapped (plugin memory=64, cold boot)"
    block = bridge.block
    magic = "a command was written" if block.magic == MAGIC else "no command this boot"
    step = "in step" if block.seq == block.ack else f"behind: {STALLED}"
    return "\n".join(
        [
            f"bridge at 0x{block.base:08X} reachable",
            f"  magic   0x{block.magic:08X} ({magic})",
            f"  seq/ack {block.seq}/{block.ack} ({step})",
            f"  command {block.cmd}, slot {block.slot}",
            f"  held    {block.status} (0 = none)",
        ]
    )
