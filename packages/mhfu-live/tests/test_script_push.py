# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Pushing an assembled AI script into a (fake) running game."""

import asyncio
import struct
import threading
import time
from dataclasses import replace

import mhfu_ai_script as script
import pytest
from mhfu import addresses
from mhfu.memory import Image, Space
from mhfu.views import layout
from mhfu.writes import Refused, apply
from mhfu_ai_script import asm, lift
from mhfu_ai_script import container as container_module
from mhfu_ai_script.container import HEAD, IMAGE_OFF, Container, Kind, container
from mhfu_ai_script.testing import (
    ENTITY_BASE,
    FAKE_BASE,
    FAKE_SIZE,
    HEADER_OFFSET,
    LOAD_ADDRESS,
    NATIVE_BASE,
    NATIVE_REGION,
    PUSH_ADDRESS,
    ROW,
    edited_program,
    pack_words,
    poke_bytes,
    sample_program,
)
from mhfu_live import Session, script_push
from mhfu_live import script as live_script
from mhfu_live.script import ScriptState
from ppsspp_debug.testing import FakePPSSPP

STICK = container(*sample_program(), 0, origin=False)
FULL = container(*sample_program(), LOAD_ADDRESS)


def test_names_cover_the_entity_words():
    assert set(script_push._words(state())) == set(script_push._NAMES)
    first = int(addresses.ENTITY.SCRIPT_HEADER)
    assert sorted(script_push._NAMES) == list(range(first, first + 4 * len(script_push._NAMES), 4))


# ---- a game to push into


def ent(entity_index):
    return ENTITY_BASE + 0x1000 * entity_index


def state(entity_index=0, **over):
    script_state = ScriptState(
        ent(entity_index),
        ROW,
        NATIVE_BASE + 0x38,
        (NATIVE_BASE + 4, NATIVE_BASE + 8, NATIVE_BASE + 0x16, NATIVE_BASE + 0x1C),
        0x20,
        0x02,
        1,
        3,
        {0x08: NATIVE_BASE + 0x10, 0x02: 0, 0x04: 0},
        NATIVE_BASE + 0x16,
        0,
        NATIVE_BASE + 0x24,
        0,
        NATIVE_BASE + 0x12,
        1,
    )
    return replace(script_state, **over)


def entity_image(script_state):
    raw = bytearray(0x800)

    def put(field, *values):
        layout(field.type).pack_into(raw, field, *values)

    put(addresses.ENTITY.SPECIES, script_state.species)
    put(addresses.ENTITY.SCRIPT_WAKE, script_state.wake)
    put(addresses.ENTITY.SCRIPT_PENDING, script_state.pending)
    put(addresses.ENTITY.SCRIPT_CONTEXT, script_state.context)
    put(addresses.ENTITY.SCRIPT_HEADER, script_state.header)
    put(addresses.ENTITY.SCRIPT_PCS, *script_state.pcs)
    put(addresses.ENTITY.SCRIPT_INT_08, script_state.interrupts[0x08])
    put(addresses.ENTITY.SCRIPT_INT_02, script_state.interrupts[0x02])
    put(addresses.ENTITY.SCRIPT_INT_04, script_state.interrupts[0x04])
    put(addresses.ENTITY.SCRIPT_CALL_RETURN, script_state.call_return)
    put(addresses.ENTITY.SCRIPT_RET_RETURN, script_state.ret_return)
    put(addresses.ENTITY.SCRIPT_ROUTE, script_state.route)
    put(addresses.ENTITY.SCRIPT_DEEP_RETURN, script_state.deep_return)
    put(addresses.ENTITY.SCRIPT_LOOP_RETURN, script_state.loop_return)
    put(addresses.ENTITY.SCRIPT_BASE, script_state.base)
    put(addresses.ENTITY.SCRIPT_WAIT, script_state.wait)
    put(addresses.ENTITY.SCRIPT_SPOT_RETURN, script_state.spot_return)
    return bytes(raw)


def row_at():
    return script_push._row_at(ROW)


def parts(states=(), *, words=None):
    """Address and bytes of the synthetic game: the native region, the row, the registry, the
    entities."""
    slots = [script_state.entity for script_state in states]
    registry = pack_words(0, *slots, *[0] * (20 - len(slots)))
    return [
        (NATIVE_BASE, NATIVE_REGION),
        (row_at(), pack_words(*(words or [NATIVE_BASE + 0x38] * 17))),
        (int(addresses.ENTITY_REGISTRY), registry),
        *((script_state.entity, entity_image(script_state)) for script_state in states),
    ]


def world(states=(), **kwargs):
    images = [Image(data, address) for address, data in parts(states, **kwargs)]
    return Space([*images, Image(bytes(script_push.PUSH_SIZE), PUSH_ADDRESS)])


def make_plan(mem, ir_program, img):
    snap = script_push._snapshot(mem, ROW)
    return script_push.plan(ir_program, img, snap.live, snap.row_words, snap.home)


def row_words_at(mem, address):
    return list(struct.unpack("<17I", mem.read(address, 68)))


def row_words(mem):
    return row_words_at(mem, row_at())


def pushed_world(*states, **kwargs):
    mem = world(list(states), **kwargs)
    apply(mem, make_plan(mem, *sample_program()))
    return mem


def pushed_address(addr):
    """Where the unedited program has the native address in the pushed image."""
    return LOAD_ADDRESS + addr - NATIVE_BASE


# ---- the plan


def test_plan_fresh_push():
    mem = world([state(0), state(1, context=0x00)])
    ir_program, img = sample_program()
    plan = make_plan(mem, ir_program, img)
    assert [write.what for write in plan.writes[:2]] == ["container", f"row {ROW} headers"]
    assert plan.writes[0].address == PUSH_ADDRESS and plan.writes[0].data == FULL
    assert plan.notes == tuple(
        f"entity 0x{ent(entity_index):08X} rebased" for entity_index in (0, 1)
    )
    pushed = apply(mem, plan)
    assert pushed.mismatched == []
    assert mem.read(PUSH_ADDRESS, len(FULL)) == FULL
    assert row_words(mem) == [LOAD_ADDRESS + HEADER_OFFSET] * 17
    assert live_script.read(mem, ent(0)) == state(
        0,
        header=LOAD_ADDRESS + HEADER_OFFSET,
        pcs=(LOAD_ADDRESS + 4, LOAD_ADDRESS + 8, LOAD_ADDRESS + 0x16, LOAD_ADDRESS + 0x1C),
        interrupts={0x08: LOAD_ADDRESS + 0x10, 0x02: 0, 0x04: 0},
        call_return=LOAD_ADDRESS + 0x16,
        route=LOAD_ADDRESS + 0x24,
        loop_return=LOAD_ADDRESS + 0x12,
    )


def test_plan_writes_what_changes_in_runs():
    mem = world([state(0)])
    ir_program, img = sample_program()
    plan = make_plan(mem, ir_program, img)
    first, *rest = plan.writes[2:]
    assert first.address == ent(0) + int(addresses.ENTITY.SCRIPT_HEADER)
    labels = [label for write in (first, *rest) for _, label in write.pieces]
    assert (
        labels[0]
        == f"SCRIPT_HEADER 0x{NATIVE_BASE + 0x38:08X} -> 0x{LOAD_ADDRESS + HEADER_OFFSET:08X}"
    )
    assert [len(write.pieces) for write in (first, *rest)] == [
        6,
        1,
        1,
        1,
    ]  # runs of the words that moved
    assert len(labels) == 9  # the header, four PCs, an interrupt start, two returns, the route
    assert len(first.guards) == 2  # every word and the base, then the context byte
    assert all(not write.guards for write in rest)


def test_plan_restarts_what_cannot_map():
    script_state = state(
        0,
        pcs=(NATIVE_BASE + 4, NATIVE_BASE + 8, NATIVE_BASE + 0x0C, NATIVE_BASE + 0x1C),
        pending=0x12,
        base=2,
    )
    mem = world([script_state])
    ir_program, img = sample_program()
    plan = make_plan(mem, ir_program, img)
    assert plan.notes == (
        f"entity 0x{ent(0):08X} restarted: SCRIPT_PCS[2] 0x{NATIVE_BASE + 0x0C:08X} "
        "has no place in the new script",
    )
    apply(mem, plan)
    got = live_script.read(mem, ent(0))
    assert got.header == LOAD_ADDRESS + HEADER_OFFSET and got.pcs == (LOAD_ADDRESS,) * 4
    assert (got.context, got.base, got.pending) == (0, 0, 0x12)
    assert got.call_return == LOAD_ADDRESS + 0x16 and got.interrupts[0x08] == LOAD_ADDRESS + 0x10


def test_plan_counts_the_stuck_words():
    script_state = state(
        0, pcs=(NATIVE_BASE + 4, NATIVE_BASE + 0x0C, NATIVE_BASE + 0x0D, NATIVE_BASE + 0x1C)
    )
    plan = make_plan(world([script_state]), *sample_program())
    assert "SCRIPT_PCS[1] 0x" in plan.notes[0] and "and 1 more" in plan.notes[0]


def test_plan_leaves_other_headers_alone():
    other = state(1, header=NATIVE_BASE + 0x44)
    mem = world([state(0), other])
    plan = make_plan(mem, *sample_program())
    assert plan.notes == (f"entity 0x{ent(0):08X} rebased",)
    apply(mem, plan)
    assert live_script.read(mem, ent(1)) == other


def test_pushed_reads_the_container_at_script_push():
    mem = pushed_world(state(0))
    box = script_push.pushed(mem)
    assert box is not None and box.row == ROW and box.head.addresses.start == LOAD_ADDRESS
    assert box.native(box.headers[NATIVE_BASE + 0x38]) == NATIVE_BASE + 0x38


def test_pushed_keeps_a_known_container_with_the_same_header():
    mem = pushed_world(state(0))
    box = script_push.pushed(mem)
    assert script_push.pushed(mem, box) is box
    other, other_img = edited_program()
    mem.write(PUSH_ADDRESS, container(other, other_img, LOAD_ADDRESS))
    again = script_push.pushed(mem, box)
    assert again is not None and again is not box and again.head.id != box.head.id


@pytest.mark.parametrize("junk", [bytes(HEAD), b"MHAI" + bytes(60), bytes(range(64))])
def test_pushed_is_none_without_a_container(junk):
    mem = world()
    mem.write(PUSH_ADDRESS, junk)
    assert script_push.pushed(mem) is None


def test_pushed_is_none_outside_the_emulators_memory():
    assert script_push.pushed(Space([Image(bytes(64), FAKE_BASE)])) is None


# ---- around


AT = FAKE_BASE + 0x80000  # where a stick container is staged
SPAN = 0x10000


class Reads(Space):
    """A space that records its reads."""

    def __init__(self, *images):
        super().__init__(images)
        self.reads = []

    def read(self, address, size):
        self.reads.append((address, size))
        return super().read(address, size)


def staged(address=AT, raw=STICK, span=SPAN):
    """Zeros around `raw` placed at `address`, its image relocated as the framework stages it."""
    mem = Image(bytes(span), address - span // 2)
    mem.write(address, Container.read(raw).place(address + IMAGE_OFF))
    return mem


def header_in(address=AT, offset=HEADER_OFFSET):
    return address + IMAGE_OFF + offset


def test_around_finds_a_stick_container():
    box = script_push.around(staged(), header_in())
    assert box is not None and (box.row, box.load) == (ROW, AT + IMAGE_OFF)
    assert box.headers == {NATIVE_BASE + 0x38: header_in()} and box.origin == ()
    assert box.image == Container.read(STICK).place(box.load)[IMAGE_OFF:][: len(box.image)]


@pytest.mark.parametrize("skew", [4, 8, 0x30, 0xFFC])
def test_around_takes_any_word_aligned_base(skew):
    box = script_push.around(staged(AT + skew), header_in(AT + skew))
    assert box is not None and box.load == AT + skew + IMAGE_OFF


def test_around_finds_the_pushed_container():
    mem = pushed_world(state(0))
    box = script_push.around(mem, LOAD_ADDRESS + HEADER_OFFSET)
    assert box is not None and box == script_push.pushed(mem)
    assert box.head.addresses.start == LOAD_ADDRESS and box.origin


def test_around_is_none_for_the_games_own_header():
    mem = world([state(0)])
    assert script_push.around(mem, NATIVE_BASE + 0x38) is None
    assert script_push.around(mem, 0x1234) is None


def test_around_is_none_past_the_image():
    mem = staged()
    box = script_push.around(mem, header_in())
    assert box is not None
    assert script_push.around(mem, box.head.addresses.stop) is None
    assert script_push.around(mem, box.load - 4) is None


def test_around_stops_at_the_scan_limit():
    size = 0x12000
    image = bytes(size)
    load = AT + IMAGE_OFF
    raw = container_module._pack(ROW, container_module._id(image), load, image, (), (), (), ())
    mem = Image(bytes(0x30000), AT - 0x8000)
    mem.write(AT, raw)
    assert script_push.around(mem, load + 0xF000) is not None
    assert script_push.around(mem, load + 0x11000) is None


def test_around_skips_a_magic_that_is_no_container():
    fake = bytearray(0x400)
    fake[0x100:0x104] = b"MHAI"  # no version
    fake[0x200 : 0x200 + HEAD] = STICK[:HEAD]  # a head that does not hold the header
    load = AT + IMAGE_OFF
    raw = container_module._pack(
        ROW, container_module._id(bytes(fake)), load, bytes(fake), (), (), (), ()
    )
    mem = Image(bytes(SPAN), AT - SPAN // 2)
    mem.write(AT, raw)
    box = script_push.around(mem, load + 0x300)
    assert box is not None and box.load == load


def test_around_keeps_the_known_container_with_one_read():
    box = script_push.around(staged(), header_in())
    mem = Reads(staged())
    assert script_push.around(mem, header_in(), box) is box
    assert mem.reads == [(AT, HEAD)]


def test_around_places_the_known_layout_elsewhere():
    box = script_push.around(staged(), header_in())
    mem = Reads(staged(AT + 0x2000))
    moved = script_push.around(mem, header_in(AT + 0x2000), box)
    assert moved is not None and moved is not box and moved.load == AT + 0x2000 + IMAGE_OFF
    assert moved.head.id == box.head.id
    assert mem.reads == [(AT + 0x2000, HEAD), (AT + 0x2000, len(STICK))]


def test_around_scans_for_another_layout():
    box = script_push.around(staged(), header_in())
    image = bytes(0x100)
    raw = container_module._pack(
        ROW, container_module._id(image), 0, image, (), [(NATIVE_BASE + 0x38, 0x80)], (), ()
    )
    mem = Reads(staged(raw=raw))
    found = script_push.around(mem, header_in(offset=0x80), box)
    assert found is not None and found.head.id == container_module._id(image) != box.head.id
    assert len(mem.reads) > 2


def test_around_reads_few_requests():
    mem = Reads(staged())
    script_push.around(mem, header_in())
    assert len(mem.reads) <= 3
    far = Reads(Image(bytes(SPAN * 2), AT - SPAN))
    assert script_push.around(far, AT) is None
    assert len(far.reads) <= SPAN // 0x1000 + 1


def stick_world(*states):
    images = [Image(data, address) for address, data in parts(states)]
    return Space([*images, Image(bytes(script_push.PUSH_SIZE), PUSH_ADDRESS), staged()])


def test_status_names_a_stick_container():
    mem = stick_world(state(0), state(1, header=header_in()))
    asked = []

    def find(header):
        asked.append(header)
        return script_push.around(mem, header)

    now = script_push.status(mem, find)
    box = script_push.around(mem, header_in())
    assert [(monster.pushed, monster.container) for monster in now.monsters] == [
        (False, None),
        (False, box.head),
    ]
    assert asked == [NATIVE_BASE + 0x38, header_in()]
    assert (
        now.container is None
        and [monster.container for monster in script_push.status(mem).monsters] == [None] * 2
    )


def test_plan_without_a_monster_notes_it():
    mem = world([state(0, header=NATIVE_BASE + 0x44)])
    plan = make_plan(mem, *sample_program())
    assert plan.notes == (f"no live monster runs row {ROW}'s script",)
    assert len(plan.writes) == 2


def test_plan_moves_the_header_words_it_knows():
    words = [NATIVE_BASE + 0x38] * 16 + [0x1234]
    mem = world(words=words)
    apply(mem, make_plan(mem, *sample_program()))
    assert row_words(mem) == [LOAD_ADDRESS + HEADER_OFFSET] * 16 + [0x1234]


def test_plan_maps_the_spot_return():
    mem = world(
        [state(0, spot_return=NATIVE_BASE + 0x1C), state(1, spot_return=NATIVE_BASE + 0x0C)]
    )
    plan = make_plan(mem, *sample_program())
    assert plan.notes[0].endswith("rebased") and "restarted: SCRIPT_SPOT_RETURN 0x" in plan.notes[1]
    apply(mem, plan)
    assert mem.u32(ent(0) + int(addresses.ENTITY.SCRIPT_SPOT_RETURN)) == LOAD_ADDRESS + 0x1C


def test_plan_repushes_over_the_old_container():
    mem = pushed_world(state(0), state(1), state(2))
    mem.write_u32(
        ent(1) + int(addresses.ENTITY.SCRIPT_PCS), LOAD_ADDRESS + 0x0C
    )  # a place only the old image has
    ir_program, img = edited_program()
    plan = make_plan(mem, ir_program, img)
    assert plan.writes[0].guards == ((PUSH_ADDRESS, FULL[: script_push.GUARD]),)
    assert [note.rpartition(" ")[2] for note in plan.notes] == ["rebased", "script", "rebased"]
    assert "restarted: SCRIPT_PCS[0] 0x" in plan.notes[1]
    apply(mem, plan)
    assert Container.read(mem.read(PUSH_ADDRESS, len(plan.writes[0].data))).image == img.placed_at(
        LOAD_ADDRESS
    )
    got = live_script.read(mem, ent(0))
    assert got.header == LOAD_ADDRESS + HEADER_OFFSET
    assert got.pcs == (
        LOAD_ADDRESS + 8,
        LOAD_ADDRESS + 12,
        LOAD_ADDRESS + 0x16,
        LOAD_ADDRESS + 0x1C,
    )  # NATIVE_BASE + 4, NATIVE_BASE + 8 moved on
    assert live_script.read(mem, ent(1)).pcs == (LOAD_ADDRESS,) * 4  # restarted at the new base_0
    assert live_script.read(mem, ent(2)).pcs == got.pcs
    assert row_words(mem) == [LOAD_ADDRESS + HEADER_OFFSET] * 17


def test_plan_repush_of_the_same_script_changes_no_entity():
    mem = world([state(0)])
    apply(mem, make_plan(mem, *sample_program()))
    before = live_script.read(mem, ent(0))
    plan = make_plan(mem, *sample_program())
    assert plan.notes == (f"entity 0x{ent(0):08X} unchanged",) and len(plan.writes) == 2
    apply(mem, plan)
    assert live_script.read(mem, ent(0)) == before


def test_plan_takes_a_stick_container():
    mem = world([state(0)])
    ir_program, img = sample_program()
    snap = script_push._snapshot(mem, ROW)
    plan = script_push.plan(ir_program, Container.read(STICK), snap.live, snap.row_words, snap.home)
    assert plan.writes[0].data == container(ir_program, img, LOAD_ADDRESS, origin=False)
    assert plan.notes[0].startswith(f"entity 0x{ent(0):08X} restarted: SCRIPT_PCS[0]")
    assert "and 7 more" in plan.notes[0]
    apply(mem, plan)  # no maps: every monster restarts, at the base routine
    got = live_script.read(mem, ent(0))
    assert got.header == LOAD_ADDRESS + HEADER_OFFSET and got.pcs == (LOAD_ADDRESS,) * 4
    assert row_words(mem) == [LOAD_ADDRESS + HEADER_OFFSET] * 17


def test_plan_takes_over_a_staged_container():
    staged_load = AT + IMAGE_OFF  # the stick image, every word of the monster in it
    script_state = state(
        0,
        header=header_in(),
        pcs=(staged_load + 4, staged_load + 8, staged_load + 0x16, staged_load + 0x1C),
        interrupts={0x08: staged_load + 0x10, 0x02: 0, 0x04: 0},
        call_return=staged_load + 0x16,
        route=staged_load + 0x24,
        loop_return=staged_load + 0x12,
    )
    images = [
        Image(data, address) for address, data in parts([script_state], words=[header_in()] * 17)
    ]
    mem = Space([*images, Image(bytes(script_push.PUSH_SIZE), PUSH_ADDRESS), staged()])
    ir_program, img = edited_program()
    snap = script_push._snapshot(mem, ROW)
    found = script_push._staged(mem, ir_program, snap)
    assert [(box.row, box.load) for box in found] == [(ROW, staged_load)]
    with pytest.raises(Refused, match="none of row"):  # what a push did before it looked around
        script_push.plan(ir_program, img, snap.live, snap.row_words, snap.home)
    plan = script_push.plan(ir_program, img, snap.live, snap.row_words, snap.home, found)
    assert plan.notes[0].startswith(f"entity 0x{ent(0):08X} restarted: SCRIPT_PCS[0]")
    apply(mem, plan)  # a stick container has no maps: its monsters restart at the base routine
    got = live_script.read(mem, ent(0))
    assert got.header == LOAD_ADDRESS + HEADER_OFFSET and got.pcs == (LOAD_ADDRESS,) * 4
    assert row_words(mem) == [LOAD_ADDRESS + HEADER_OFFSET] * 17


# ---- the guards and refusals


def test_guards_cover_the_row_the_entities_and_the_home():
    ir_program, img = sample_program()

    def dump(mem):
        return mem.read(PUSH_ADDRESS, len(FULL)), mem.read(row_at(), 68), mem.read(ent(0), 0x800)

    def stale(change):
        mem = world([state(0)])
        plan = make_plan(mem, ir_program, img)
        change(mem)
        held = dump(mem)
        with pytest.raises(Refused, match="does not hold what this plan was built against"):
            apply(mem, plan)
        assert dump(mem) == held  # nothing was written

    stale(lambda mem: mem.write_u32(row_at() + 8, 0x1234))
    stale(lambda mem: mem.write_u32(ent(0) + int(addresses.ENTITY.SCRIPT_PCS), 0x1234))
    stale(lambda mem: mem.write_u32(ent(0) + int(addresses.ENTITY.SCRIPT_SPOT_RETURN), 0x1234))
    stale(lambda mem: mem.write_u8(ent(0) + int(addresses.ENTITY.SCRIPT_CONTEXT), 0x10))
    stale(lambda mem: mem.write_u16(ent(0) + int(addresses.ENTITY.SCRIPT_BASE), 7))
    stale(lambda mem: mem.write_u8(PUSH_ADDRESS + 5, 1))


def test_foreign_block_refuses():
    ir_program, img = sample_program()
    words = [NATIVE_BASE + 0x38] * 17
    with pytest.raises(Refused, match="no script container"):
        script_push.plan(ir_program, img, [], words, b"\x7fELF" + bytes(60))
    with pytest.raises(Refused, match="no script container"):
        script_push.plan(ir_program, img, [], words, bytes(15) + b"\x01" + bytes(48))


def test_other_rows_container_refuses():
    ir_program, img = sample_program()
    other = container(replace(ir_program, row=ROW + 1), img, LOAD_ADDRESS)
    with pytest.raises(Refused, match=f"row {ROW + 1}'s script, not row {ROW}'s"):
        script_push.plan(ir_program, img, [], [NATIVE_BASE + 0x38] * 17, other)


def test_a_cut_container_refuses():
    ir_program, img = sample_program()
    with pytest.raises(Refused, match="does not read"):
        script_push.plan(ir_program, img, [], [NATIVE_BASE + 0x38] * 17, FULL[:100])
    with pytest.raises(Refused, match="version 2"):
        script_push.plan(ir_program, img, [], [NATIVE_BASE + 0x38] * 17, poke_bytes(FULL, 4, 2, 2))


def test_too_big_refuses(monkeypatch):
    ir_program, img = sample_program()
    monkeypatch.setattr(script_push, "PUSH_SIZE", len(FULL) - 1)
    with pytest.raises(Refused, match=f"holds {len(FULL) - 1}"):
        script_push.plan(ir_program, img, [], [NATIVE_BASE + 0x38] * 17, bytes(16))
    monkeypatch.setattr(script_push, "PUSH_SIZE", len(FULL))
    script_push.plan(ir_program, img, [], [NATIVE_BASE + 0x38] * 17, bytes(16))


@pytest.mark.parametrize("words", [[0] * 17, [0x1234] * 17, [NATIVE_BASE + 0x44] * 17])
def test_no_header_word_of_the_row_refuses(words):
    ir_program, img = sample_program()
    with pytest.raises(Refused, match=f"none of row {ROW}'s header words"):
        script_push.plan(ir_program, img, [], words, bytes(16))


def test_a_row_is_17_words():
    ir_program, img = sample_program()
    with pytest.raises(ValueError, match="17 header words"):
        script_push.plan(ir_program, img, [], [NATIVE_BASE + 0x38] * 16, bytes(16))


# ---- restoring


def native_first(mem):
    return lambda header: mem.u32(mem.u32(header)) or None


def restore_plan(mem):
    snap = script_push._snapshot(mem, ROW)
    entry = native_first(mem)
    return script_push.plan_restore(ROW, snap.live, snap.row_words, snap.home, entry)


def test_restore_puts_the_native_words_back():
    mem = pushed_world(state(0), state(1, context=0x00))
    plan = restore_plan(mem)
    assert plan.writes[0].what == f"row {ROW} headers" and plan.writes[-1].what == "container"
    apply(mem, plan)
    assert row_words(mem) == [NATIVE_BASE + 0x38] * 17
    assert live_script.read(mem, ent(0)) == state(0)
    assert live_script.read(mem, ent(1)) == state(1, context=0x00)
    assert mem.read(PUSH_ADDRESS, len(FULL)) == bytes(len(FULL))


def test_restore_restarts_what_has_no_native_place():
    mem = world([state(0)])
    apply(mem, make_plan(mem, *edited_program()))
    mem.write_u32(
        ent(0) + int(addresses.ENTITY.SCRIPT_PCS), LOAD_ADDRESS
    )  # the new enter, which the game has not
    plan = restore_plan(mem)
    assert "restarted: SCRIPT_PCS[0]" in plan.notes[0]
    apply(mem, plan)
    got = live_script.read(mem, ent(0))
    assert (
        got.header == NATIVE_BASE + 0x38
        and got.pcs == (NATIVE_BASE,) * 4
        and (got.context, got.base) == (0, 0)
    )


def test_restore_without_a_container_refuses():
    mem = world([state(0)])
    snap = script_push._snapshot(mem, ROW)
    with pytest.raises(Refused, match="nothing is pushed"):
        script_push.plan_restore(ROW, snap.live, snap.row_words, snap.home, lambda _: None)


def test_restore_clears_a_container_nothing_points_at():
    mem = pushed_world()
    mem.write(
        row_at(), pack_words(*[NATIVE_BASE + 0x38] * 17)
    )  # a quest load put the game's words back
    plan = restore_plan(mem)
    assert plan.notes == (f"no header word of row {ROW} pointed into the container",)
    apply(mem, plan)
    assert mem.read(PUSH_ADDRESS, len(FULL)) == bytes(len(FULL))


def test_restore_restart_needs_a_base_routine():
    mem = pushed_world(state(0))
    mem.write_u32(ent(0) + int(addresses.ENTITY.SCRIPT_PCS), LOAD_ADDRESS + 0x0C)
    snap = script_push._snapshot(mem, ROW)
    with pytest.raises(Refused, match="no base routine"):
        script_push.plan_restore(ROW, snap.live, snap.row_words, snap.home, lambda _: None)


def test_restore_refuses_the_other_rows_container():
    mem = pushed_world(state(0))
    snap = script_push._snapshot(mem, ROW)
    with pytest.raises(Refused, match="restore row 5 first"):
        script_push.plan_restore(ROW + 1, snap.live, snap.row_words, snap.home, lambda _: None)


# ---- the fake PPSSPP


class Emu:
    """A FakePPSSPP over FAKE_BASE up, on its own loop thread, for the blocking client."""

    def __init__(self, size=FAKE_SIZE):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.fake = FakePPSSPP(base=FAKE_BASE, size=size)
        self.run(self.fake.__aenter__())
        self.conditions = []

    def run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result()

    def put(self, address, data):
        self.fake.memory[address - FAKE_BASE : address - FAKE_BASE + len(data)] = data

    def get(self, address, size):
        return bytes(self.fake.memory[address - FAKE_BASE : address - FAKE_BASE + size])

    def tick(self):
        """Trip SCRIPT_TICK as soon as the code arms it."""

        def trip():
            until = time.monotonic() + 5
            while time.monotonic() < until:
                if (armed := self.fake.breakpoints.get(addresses.SCRIPT_TICK)) is not None:
                    self.conditions.append(armed["condition"])
                    self.run(self.fake.execute(addresses.SCRIPT_TICK))
                    return
                time.sleep(0.005)

        thread = threading.Thread(target=trip, daemon=True)
        thread.start()
        return thread

    def events(self):
        return [message["event"] for message in self.fake.received]

    def close(self):
        self.run(self.fake.__aexit__(None, None, None))
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join()
        self.loop.close()


@pytest.fixture
def emu():
    emulator = Emu()
    yield emulator
    emulator.close()


def play(emu, states=(), **kwargs):
    for address, data in parts(states, **kwargs):
        emu.put(address, data)
    return Session.attach(emu.fake.port, timeout=5)


def test_push_status_restore(emu):
    states = [
        state(0),
        state(1, pcs=(NATIVE_BASE + 4, NATIVE_BASE + 8, NATIVE_BASE + 0x0C, NATIVE_BASE + 0x1C)),
        state(2, species=ROW + 1, header=NATIVE_BASE + 0x44),
    ]
    ir_program, img = sample_program()
    with play(emu, states) as push_session:
        before = script_push.status(push_session.mem)
        assert before.mapped and before.container is None and not before.foreign
        assert before.rows == {} and [monster.pushed for monster in before.monsters] == [False] * 3

        ticking = emu.tick()
        pushed = script_push.push(push_session, ir_program, img)
        ticking.join()
        assert pushed.mismatched == [] and "stopped at SCRIPT_TICK" in pushed.where
        assert emu.conditions == [f"a0 == {ent(0):#x} || a0 == {ent(1):#x}"]
        assert not emu.fake.breakpoints and not emu.fake.stepping
        assert emu.get(PUSH_ADDRESS, len(FULL)) == FULL
        assert live_script.read(push_session.mem, ent(0)).header == LOAD_ADDRESS + HEADER_OFFSET
        assert live_script.read(push_session.mem, ent(1)).pcs == (LOAD_ADDRESS,) * 4
        assert emu.get(ent(2), 0x800) == entity_image(states[2])

        now = script_push.status(push_session.mem)
        assert now.container is not None and now.container.row == ROW and now.mapped
        assert (now.container.load, now.container.extent) == (LOAD_ADDRESS, len(FULL))
        assert now.rows == {ROW: tuple(range(17))}
        assert [(monster.slot, monster.species, monster.pushed) for monster in now.monsters] == [
            (1, ROW, True),
            (2, ROW, True),
            (3, ROW + 1, False),
        ]
        assert now.monsters[0].pc == LOAD_ADDRESS + 8  # context 0x20 resumes at pcs[1]

        ticking = emu.tick()
        done = script_push.restore(push_session, ROW)
        ticking.join()
        assert done.mismatched == [] and not emu.fake.stepping and not emu.fake.breakpoints
        assert live_script.read(push_session.mem, ent(0)) == state(0)
        got = live_script.read(push_session.mem, ent(1))
        assert got.header == NATIVE_BASE + 0x38 and got.pcs == (NATIVE_BASE,) * 4
        assert emu.get(row_at(), 68) == pack_words(*[NATIVE_BASE + 0x38] * 17)
        assert emu.get(PUSH_ADDRESS, script_push.GUARD) == bytes(script_push.GUARD)
        after = script_push.status(push_session.mem)
        assert after.container is None and after.rows == {}
        assert not any(monster.pushed for monster in after.monsters)


def test_push_pauses_when_no_monster_ticks(emu):
    ir_program, img = sample_program()
    with play(emu, [state(0)]) as push_session:
        pushed = script_push.push(push_session, ir_program, img, timeout=0.2)
    assert pushed.where == "the game, paused" and pushed.mismatched == []
    assert "cpu.breakpoint.add" in emu.events() and not emu.fake.stepping
    assert emu.get(PUSH_ADDRESS, len(FULL)) == FULL
    assert emu.get(ent(0) + int(addresses.ENTITY.SCRIPT_HEADER), 4) == pack_words(
        LOAD_ADDRESS + HEADER_OFFSET
    )


def test_status_does_not_look_around_a_pushed_container(emu):
    ir_program, img = sample_program()
    with play(emu, [state(0)]) as push_session:
        script_push.push(push_session, ir_program, img, timeout=0.2)
        now = script_push.status(push_session.mem, lambda header: pytest.fail("asked"))
    assert now.container is not None
    assert [(monster.pushed, monster.container) for monster in now.monsters] == [
        (True, now.container)
    ]


def test_push_without_a_monster_stops_nowhere(emu):
    ir_program, img = sample_program()
    with play(emu) as push_session:
        pushed = script_push.push(push_session, ir_program, img)
    assert pushed.where == "the game, paused" and not emu.fake.stepping
    assert "cpu.breakpoint.add" not in emu.events()
    assert pushed.plan.notes == (f"no live monster runs row {ROW}'s script",)
    assert emu.get(row_at(), 68) == pack_words(*[LOAD_ADDRESS + HEADER_OFFSET] * 17)


def test_push_refuses_outside_a_quest(emu):
    ir_program, img = sample_program()
    with play(emu, [state(0)], words=[0] * 17) as push_session:
        ticking = emu.tick()
        with pytest.raises(Refused, match="none of row 5's header words"):
            script_push.push(push_session, ir_program, img, timeout=0.5)
        ticking.join()
    assert not emu.fake.stepping and not emu.fake.breakpoints
    assert emu.get(PUSH_ADDRESS, 64) == bytes(64)
    assert emu.get(ent(0), 0x800) == entity_image(state(0))


def test_push_refuses_a_stale_plan(emu, monkeypatch):
    ir_program, img = sample_program()
    with play(emu, [state(0)]) as push_session:
        real = script_push.plan

        def stale(*args, **kwargs):
            built = real(*args, **kwargs)
            emu.put(row_at(), pack_words(*[0x1234] * 17))  # the game moves on after the read
            return built

        monkeypatch.setattr(script_push, "plan", stale)
        ticking = emu.tick()
        with pytest.raises(Refused, match="row 5 headers"):
            script_push.push(push_session, ir_program, img)
        ticking.join()
    assert not emu.fake.stepping and emu.get(PUSH_ADDRESS, 64) == bytes(64)


def test_push_needs_the_64_mb_mode():
    short = Emu(size=PUSH_ADDRESS - FAKE_BASE)
    try:
        ir_program, img = sample_program()
        with play(short, [state(0)]) as push_session:
            with pytest.raises(Refused, match="64 MB"):
                script_push.push(push_session, ir_program, img)
            with pytest.raises(Refused, match="64 MB"):
                script_push.restore(push_session, ROW)
            now = script_push.status(push_session.mem)
            assert not now.mapped and now.container is None and len(now.monsters) == 1
        assert not short.fake.stepping and "cpu.breakpoint.add" not in short.events()
    finally:
        short.close()


def test_status_sees_a_foreign_block(emu):
    with play(emu) as push_session:
        emu.put(PUSH_ADDRESS, b"\x7fELF" + bytes(60))
        now = script_push.status(push_session.mem)
        assert now.foreign and now.container is None
        emu.put(PUSH_ADDRESS, poke_bytes(FULL, 4, 2, 2)[:64])
        assert script_push.status(push_session.mem).foreign


# ---- the game's own scripts


@pytest.fixture(scope="module", params=[75, 1], ids=["em75", "em01"])
def lifted(game, request):
    """em75 (one header) and em01 (seven, and floats between them), lifted and assembled."""
    scripts = script.Scripts(game, request.param)
    prog = lift.lift(scripts, request.param)
    return scripts, prog, asm.assemble(prog)


FIELDS = {
    "header": addresses.ENTITY.SCRIPT_HEADER,
    "pcs": addresses.ENTITY.SCRIPT_PCS,
    "int_08": addresses.ENTITY.SCRIPT_INT_08,
    "call_return": addresses.ENTITY.SCRIPT_CALL_RETURN,
    "loop_return": addresses.ENTITY.SCRIPT_LOOP_RETURN,
}


def planned(plan):
    """Address and value of every word a plan writes."""
    out = {}
    for write in plan.writes:
        address = write.address
        for data, _ in write.pieces:
            if len(data) == 4:
                out[address] = struct.unpack("<I", data)[0]
            address += len(data)
    return out


def test_game_container_maps(lifted):
    _, prog, img = lifted
    read_container = Container.read(container(prog, img, LOAD_ADDRESS))
    assert read_container.headers == {
        address: LOAD_ADDRESS + off for address, off in img.headers.items()
    }
    assert all(
        read_container.native(read_container.rebase(native_address)) == native_address
        for native_address, _ in read_container.origin
    )
    assert all(read_container.entry(header) for header in read_container.headers.values())
    for item in read_container.items:
        if item.kind in (Kind.TABLE, Kind.DATA):
            last = item.size - 1
            assert read_container.rebase(item.native) == LOAD_ADDRESS + item.offset
            assert read_container.native(LOAD_ADDRESS + item.offset + last) == item.native + last
    stick = Container.read(container(prog, img, 0, origin=False))
    assert stick.image == img.placed_at(0) and stick.place(LOAD_ADDRESS) == container(
        prog, img, LOAD_ADDRESS, False
    )


def test_game_around_finds_every_header(lifted):
    _, prog, img = lifted
    raw = container(prog, img, 0, origin=False)
    mem = Reads(staged(raw=raw, span=0x20000))
    boxes = [script_push.around(mem, header_in(offset=off)) for off in img.headers.values()]
    assert all(box is not None and box.head.id == Container.read(raw).head.id for box in boxes)
    offsets = img.headers.values()
    assert all(
        script_push.around(mem, header_in(offset=offset), boxes[0]) is boxes[0]
        for offset in offsets
    )
    assert len(img.data) < script_push.SCAN


def test_game_every_planned_word_is_an_instruction_start(lifted):
    scripts, prog, img = lifted
    words = [scripts.header_at(row_index, prog.row) for row_index in range(17)]
    native, states = {}, []
    for header in prog.headers():
        native[header.address] = {
            item.pc: item
            for routine in scripts.listing(header.address).routines.values()
            for item in routine.insns
        }
        pcs = sorted(native[header.address])
        for row_index in range(0, len(pcs) - 3, 4):
            chunk = tuple(pcs[row_index : row_index + 4])
            states.append(
                replace(
                    state(),
                    entity=ENTITY_BASE + 0x800 * len(states),
                    species=prog.row,
                    header=header.address,
                    pcs=chunk,
                    context=0,
                    interrupts={0x08: chunk[0], 0x02: 0, 0x04: 0},
                    call_return=chunk[1],
                    route=0,
                    loop_return=chunk[2],
                )
            )
    assert len(states) > 400
    plan = script_push.plan(prog, img, states, words, bytes(16))
    assert plan.notes == tuple(
        f"entity 0x{script_state.entity:08X} rebased" for script_state in states
    )

    put = planned(plan)
    moved_header = {address: LOAD_ADDRESS + off for address, off in img.headers.items()}
    at_row = script_push._row_at(prog.row)
    assert [put[at_row + 4 * row_index] for row_index in range(17)] == [
        moved_header[header_word] for header_word in words
    ]
    space = Space([Image(img.placed_at(LOAD_ADDRESS), LOAD_ADDRESS), scripts.ovl])
    window = range(scripts.ovl.text.stop, LOAD_ADDRESS + len(img.data))
    moved = {}
    for address, moved_address in moved_header.items():
        decoded = script.Header.read(
            space, moved_address, window, range(LOAD_ADDRESS, LOAD_ADDRESS + len(img.data))
        )
        moved[address] = {
            insn.pc: insn
            for routine in script.disassemble(space.u8, decoded).routines.values()
            for insn in routine.insns
        }
        assert len(moved[address]) == len(native[address])
    for before in states:
        word = {name: before.entity + int(field) for name, field in FIELDS.items()}
        assert put[word["header"]] == moved_header[before.header]
        old = [*before.pcs, before.interrupts[0x08], before.call_return, before.loop_return]
        offsets = [word["pcs"] + 4 * row_index for row_index in range(4)]
        offsets += [word["int_08"], word["call_return"], word["loop_return"]]
        for was, moved_address in zip(old, offsets, strict=True):
            assert put[moved_address] in moved[before.header], hex(put[moved_address])
            assert moved[before.header][put[moved_address]].raw == native[before.header][was].raw
