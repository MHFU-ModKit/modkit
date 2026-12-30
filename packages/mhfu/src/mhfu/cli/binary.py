# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu dis|xref|switch|reloc|own-species`: the game's code, from BOOT.BIN or an overlay."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

from .. import files, own_species, reloc
from ..eboot import Eboot
from ..mips import Code, instructions
from ..overlay import Overlay
from . import arguments

if TYPE_CHECKING:
    from . import Subparsers

__all__ = ["register"]

_NOT_DATA = {".text", ".sceStub.text", ".bss"}


def register(sub: Subparsers) -> None:
    source = argparse.ArgumentParser(add_help=False)
    source.add_argument("--data", type=Path, help="extracted game (default: $MHFU_DATA)")
    source.add_argument(
        "--overlay", metavar="OVL", help="a file id, game_task, game_sub, emNN or stageNNN"
    )

    parser = sub.add_parser("dis", parents=[source], help="disassemble BOOT.BIN or an overlay")
    parser.add_argument("address", type=arguments.address, metavar="ADDR")
    parser.add_argument("count", type=int, nargs="?", default=32, metavar="COUNT")
    parser.set_defaults(run=dis)

    parser = sub.add_parser(
        "xref", parents=[source], help="calls, lui/lo pairs and data words to ADDR"
    )
    parser.add_argument("address", type=arguments.address, metavar="ADDR")
    parser.set_defaults(run=xref)

    parser = sub.add_parser(
        "switch", parents=[source], help="the jump table a jr dispatches through"
    )
    parser.add_argument(
        "address", type=arguments.address, metavar="ADDR", help="the jr, or its table"
    )
    parser.set_defaults(run=switch)

    parser = sub.add_parser(
        "own-species", help="render the loads and tables a second species number needs"
    )
    parser.add_argument("--data", type=Path, help="extracted game (default: $MHFU_DATA)")
    parser.add_argument("-o", "--output", type=Path, help="write here instead of stdout")
    parser.set_defaults(run=sites)

    parser = sub.add_parser(
        "reloc",
        help="move an overlay by DELTA bytes (a multiple of 0x10000)",
        epilog="A negative DELTA goes after --: mhfu reloc em75 -o out.bin -- -0x60000",
    )
    parser.add_argument(
        "overlay", metavar="OVL", help="a file id, game_task, game_sub, emNN or stageNNN"
    )
    parser.add_argument("delta", type=lambda jump_table: int(jump_table, 0), metavar="DELTA")
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--data", type=Path, help="extracted game (default: $MHFU_DATA)")
    parser.set_defaults(run=move)


def sites(args: argparse.Namespace) -> int:
    text = own_species.render(own_species.analyse(files.Extracted.find(args.data)))
    if args.output is None:
        print(text, end="")
    else:
        args.output.write_text(text, encoding="utf-8")
    return 0


def _overlay_id(spec: str) -> int:
    fixed = {"game_task": files.GAME_TASK, "game_sub": files.GAME_SUB}
    if spec in fixed:
        return fixed[spec]
    for prefix, file_id, known in (
        ("em", files.em_overlay, files.EM_SPECIES),
        ("stage", files.stage_overlay, files.STAGES),
    ):
        number = spec.removeprefix(prefix)
        if number != spec and number.isdigit():
            if int(number) not in known:
                raise ValueError(f"no {prefix} overlay {number}")
            return file_id(int(number))
    return int(spec, 0)


def _image(args: argparse.Namespace) -> Eboot | Overlay:
    game = files.Extracted.find(args.data)
    return game.eboot() if args.overlay is None else game.overlay(_overlay_id(args.overlay))


def _data(image: Eboot | Overlay) -> list[range]:
    """The ranges holding data words."""
    if isinstance(image, Overlay):
        return [image.initialised]
    return [
        section_range
        for name, section_range in image.sections.items()
        if name not in _NOT_DATA
        and section_range
        and section_range.start in image
        and section_range.stop <= image.end
    ]


def _enclosing_function(code: Code, address: int) -> str:
    return f"  in 0x{code.function(address).start:08X}" if address in code.text else ""


def dis(args: argparse.Namespace) -> int:
    image = _image(args)
    if args.address not in image:
        raise ValueError(f"0x{args.address:08X} is outside {image!r}")
    stop = min(args.address + 4 * args.count, image.end)
    for ins in instructions(image, args.address, stop):
        print(f"0x{ins.vram:08X}  {ins.getRaw():08X}  {ins.disassemble()}")
    return 0


def xref(args: argparse.Namespace) -> int:
    image = _image(args)
    code, target = Code(image, image.text), args.address
    found = 0
    for ins in code:
        if ins.isJumpWithAddress() and ins.getInstrIndexAsVram() == target:
            found += 1
            print(
                f"{'call' if ins.doesLink() else 'jump'}   "
                f"0x{ins.vram:08X}{_enclosing_function(code, ins.vram)}"
            )
    for call in code.calls:
        if call.target == target and not code.instruction_at(call.site).isJumpWithAddress():
            found += 1
            print(
                f"call   0x{call.site:08X}{_enclosing_function(code, call.site)}  through a "
                "register"
            )
    for pair in code.pairs:
        if pair.value == target:
            found += 1
            print(
                f"hi/lo  0x{pair.lui_address:08X} 0x{pair.low_address:08X}"
                f"{_enclosing_function(code, pair.low_address)}"
            )
    for data_range in _data(image):
        for address in range(data_range.start, data_range.stop - 3, 4):
            if image.u32(address) == target:
                found += 1
                print(f"data   0x{address:08X}")
    if not found:
        print(f"no references to 0x{target:08X}")
    return 0


def switch(args: argparse.Namespace) -> int:
    image = _image(args)
    code = Code(image, image.text)
    jump_table = code.switch(args.address) or next(
        (jump_table for jump_table in code.switches.values() if jump_table.table == args.address),
        None,
    )
    if jump_table is None:
        raise ValueError(f"0x{args.address:08X} is neither a jump-table jr nor its table")
    operand = (
        ""
        if jump_table.operand is None
        else f", on {jump_table.operand.disassemble()} at 0x{jump_table.operand.vram:08X}"
    )
    print(
        f"jr 0x{jump_table.jump_address:08X}  table 0x{jump_table.table:08X}  "
        f"{len(jump_table.targets)} cases from {jump_table.first}{operand}"
    )
    for index, target in enumerate(jump_table.targets):
        print(f"  {jump_table.first + index:4d}  0x{target:08X}")
    return 0


def move(args: argparse.Namespace) -> int:
    ovl = files.Extracted.find(args.data).overlay(_overlay_id(args.overlay))
    where = reloc.sites(ovl)
    args.output.write_bytes(reloc.relocate(ovl, args.delta, where))
    print(
        f"{ovl.name} 0x{ovl.load:08X} -> 0x{ovl.load + args.delta:08X}: {len(where.jumps)} jumps, "
        f"{len(where.his)} luis, {len(where.words)} data words -> {args.output}"
    )
    return 0
