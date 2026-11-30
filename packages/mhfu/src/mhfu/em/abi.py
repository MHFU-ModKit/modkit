# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The interface the engine calls a big-monster overlay through. Every em overlay loads at the same
address and has no constructors: BOOT.BIN holds one entity vtable per species whose slots point
into that species' overlay, and the engine only ever calls a species through it.

A vptr points at an (offset-to-top, typeinfo) pair, both zero here, so virtual function k sits
at vptr + 8 + 4k. Slots are numbered k; `offset(k)` is what the `lw` off the vptr reads.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property

from rabbitizer import InstrId

from .. import addresses
from ..eboot import Eboot
from ..files import EM_SPECIES, GAME_SUB, GAME_TASK, Extracted, em_label
from ..memory import Unmapped
from ..mips import Code, is_prologue
from ..overlay import Overlay

__all__ = ["ENTITY_SLOTS", "Engine", "offset"]

ENTITY_SLOTS = 61
"""Virtual functions of the big-monster entity class."""
MIN_SLOTS = 8
"""A shorter run of code pointers after a zero pair is not taken for a vtable."""
_PAIR = 8


def offset(slot: int) -> int:
    return _PAIR + 4 * slot


@dataclass(frozen=True)
class Vtable:
    address: int
    slots: tuple[int, ...]


@dataclass(frozen=True)
class Owner:
    """The species whose overlay a vtable points into, and how sure: the share of its overlay
    pointers that land on a function start there, for the best and the runner-up species."""

    vtable: Vtable
    species: int
    score: float
    second: float
    pointers: int


@dataclass(frozen=True)
class Slot:
    index: int
    impl: Mapping[int, int]
    """Species -> the function the slot holds."""
    overrides: tuple[int, ...]
    """Species whose slot points into their own overlay."""

    @property
    def inherited(self) -> tuple[int, ...]:
        """The base-class functions the other species keep."""
        return tuple(
            sorted(
                {address for species, address in self.impl.items() if species not in self.overrides}
            )
        )

    @property
    def kind(self) -> str:
        """`mandatory` (all species override it), `optional` or `base` (none does)."""
        if len(self.overrides) == len(self.impl):
            return "mandatory"
        return "optional" if self.overrides else "base"


class Engine:
    """BOOT.BIN, game_task, game_sub and the em overlays, and which code each pointer reaches."""

    def __init__(
        self, eboot: Eboot, game_task: Overlay, game_sub: Overlay, ems: Mapping[int, Overlay]
    ) -> None:
        self.eboot, self.game_task, self.game_sub = eboot, game_task, game_sub
        self.ems = dict(ems)
        em_range = range(
            min(overlay.text.start for overlay in ems.values()),
            max(overlay.text.stop for overlay in ems.values()),
        )
        self.zones = {
            "em": em_range,
            "game_sub": game_sub.text,
            "game_task": game_task.text,
            "eboot": eboot.text,
        }

    @classmethod
    def load(cls, game: Extracted) -> Engine:
        ems = {species: game.species_overlay(species) for species in EM_SPECIES}
        return cls(game.eboot(), game.overlay(GAME_TASK), game.overlay(GAME_SUB), ems)

    def zone(self, address: int) -> str | None:
        """Where a code pointer lands; `em` is any species overlay's text."""
        return next(
            (name for name, zone_range in self.zones.items() if address in zone_range), None
        )

    def in_em(self, address: int) -> bool:
        return address in self.zones["em"]

    @cached_property
    def codes(self) -> dict[int, Code]:
        return {species: Code(overlay, overlay.text) for species, overlay in self.ems.items()}

    @cached_property
    def task_code(self) -> Code:
        return Code(self.game_task, self.game_task.text)

    @cached_property
    def _starts(self) -> dict[int, frozenset[int]]:
        return {species: frozenset(code.entries) for species, code in self.codes.items()}

    def is_start(self, species: int, address: int) -> bool:
        """Whether `address` looks like a function start in that species' overlay."""
        code = self.codes[species]
        if address not in code.text:
            return False
        if address in self._starts[species] or is_prologue(code.instruction_at(address)):
            return True
        return address - 8 in code.text and code.instruction_at(address - 8).isReturn()

    # --- vtables ---

    def vtable(self, address: int) -> Vtable:
        """The run of code pointers after the pair at `address`."""
        slots: list[int] = []
        while True:
            try:
                word = self.eboot.u32(address + offset(len(slots)))
            except Unmapped:
                break
            if self.zone(word) is None:
                break
            slots.append(word)
        return Vtable(address, tuple(slots))

    @cached_property
    def vtables(self) -> tuple[Vtable, ...]:
        """Every zero pair in BOOT.BIN's data followed by at least MIN_SLOTS code pointers."""
        data = self.eboot.sections[".data"]
        out, address = [], data.start
        while address + _PAIR < data.stop:
            if self.eboot.u32(address) == 0 and self.eboot.u32(address + 4) == 0:
                vtable = self.vtable(address)
                if len(vtable.slots) >= MIN_SLOTS:
                    out.append(vtable)
                    address += offset(len(vtable.slots))
                    continue
            address += 4
        return tuple(out)

    @cached_property
    def owners(self) -> dict[int, Owner]:
        """Species -> its entity vtable, by where the vtable's overlay pointers land."""
        out = {}
        for vtable in self.vtables:
            overlay_slots = [slot for slot in vtable.slots if self.in_em(slot)]
            if len(vtable.slots) != ENTITY_SLOTS or not overlay_slots:
                continue
            scores = sorted(
                (
                    (
                        sum(self.is_start(species, slot) for slot in overlay_slots)
                        / len(overlay_slots),
                        species,
                    )
                    for species in self.ems
                ),
                reverse=True,
            )
            (best, species), (second, _) = scores[0], scores[1]
            if species in out:
                raise ValueError(f"{em_label(species)} owns two entity vtables")
            out[species] = Owner(vtable, species, best, second, len(overlay_slots))
        return dict(sorted(out.items()))

    def interface(self) -> list[Slot]:
        """Each entity-vtable slot across the species."""
        out = []
        for slot in range(ENTITY_SLOTS):
            impl = {species: overlay.vtable.slots[slot] for species, overlay in self.owners.items()}
            overrides = tuple(species for species, address in impl.items() if self.in_em(address))
            out.append(Slot(slot, impl, overrides))
        return out

    # --- who installs which vtable ---

    def factory(self) -> dict[int, int]:
        """emId -> species overlay, from the cases of EM_FACTORY that install an entity vtable.

        A case runs until the next case starts."""
        code = self.task_code
        function_range = code.function(addresses.EM_FACTORY)
        switch = next(
            jump_table
            for jump_address, jump_table in code.switches.items()
            if jump_address in function_range
        )
        vt_species = {overlay.vtable.address: species for species, overlay in self.owners.items()}
        starts = sorted(set(switch.targets))
        out = {}
        for case_number, case in enumerate(switch.targets):
            stop = next((start for start in starts if start > case), function_range.stop)
            for address, _ in _vptr_stores(code, range(case, stop)):
                if address in vt_species:
                    out[case_number + switch.first] = vt_species[address]
                    break
        return out

    def classes(self, species: int) -> dict[int, list[int]]:
        """BOOT.BIN vtables the species' overlay installs itself -> the constructor sites."""
        code = self.codes[species]
        out: dict[int, list[int]] = {}
        for address, site in _vptr_stores(code, code.text):
            if address in self.eboot:
                out.setdefault(address, []).append(site)
        return dict(sorted(out.items()))

    def dispatches(self, slot: int) -> list[int]:
        """game_task's virtual calls through `slot`. Other classes share the offset, so a site
        need not call a monster."""
        return [call.site for call in self.task_code.calls if call.slot == offset(slot)]


def _vptr_stores(code: Code, where: range) -> list[tuple[int, int]]:
    """(literal, site) of each `sw R, 0(obj)` that stores a literal address."""
    out = []
    for ins in code.span(where):
        if ins.uniqueId == InstrId.cpu_sw and ins.getProcessedImmediate() == 0:
            value = code.constant(ins.vram, ins.rt)
            if value is not None:
                out.append((value, ins.vram))
    return out
