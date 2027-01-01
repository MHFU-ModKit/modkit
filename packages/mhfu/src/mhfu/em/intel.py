# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Everything the overlay and the log say about a species' behaviour pairs, joined into one
document per species (schema `mhfu.species_intel/2`), and its typed reader (`SpeciesIntel`).

Each pair field says where it comes from: `static` (read from the overlay's code, the same in
every run), `measured` (a census sample) or `absent`. A census is attached only to the species
it was taken from; without one every pair's `measured` is null, which means unknown, not zero.

Effects and attacks join a pair through its handler: a spawn site is credited to the pair when
its function is the handler or one it reaches by calls within EFFECT_CALL_DEPTH. Sites no
handler reaches (em75's species-byte switch) are listed once, as `unattributed_effects`.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

from .. import addresses, files, hitbox, hitzone
from ..entries import ACTION_INPUT_BASE
from ..files import Extracted
from ..memory import Space
from ..mips import Code
from ..overlay import Overlay
from . import abi, events, phases
from . import attacks as atk
from . import census as em_census
from . import chain as em_chain
from . import effects as em_effects
from . import moveset as em_moveset

__all__ = [
    "ABSENT",
    "AttackIntel",
    "AttackRecord",
    "AttackSet",
    "BIND_NEVER_ENTERED",
    "BIND_NO_HANDLER",
    "BIND_OK",
    "BIND_SHORT_DWELL",
    "BIND_UNKNOWN_PAIR",
    "BIND_UNMEASURED",
    "Credit",
    "Game",
    "GridState",
    "Handoff",
    "HitSphere",
    "HostSummary",
    "MEASURED",
    "MIN_DWELL_TICKS",
    "Measured",
    "PairIntel",
    "PartIntel",
    "SCHEMA",
    "STATIC",
    "SpeciesIntel",
    "attacks",
    "build",
    "call_graph",
    "census",
    "describe_guard",
    "hex32",
    "hits",
    "parts",
    "reachable",
    "summarise",
]

SCHEMA = "mhfu.species_intel/2"
EFFECT_CALL_DEPTH = 2
"""Calls followed from a handler when crediting spawn sites; most handlers are thin."""
STATIC, MEASURED, ABSENT = "static", "measured", "absent"
DIGITS = 4
"""Decimals kept of a float read from the ISO."""

Doc = dict[str, Any]


def hex32(address: int | None) -> str | None:
    return None if address is None else f"0x{address:08X}"


# --- crediting spawn sites to handlers ---


def call_graph(code: Code) -> dict[int, set[int]]:
    """Function -> the overlay functions it calls or tail-calls."""
    out: dict[int, set[int]] = defaultdict(set)
    for call in code.calls:
        if call.target is not None and call.target in code.text:
            out[code.function(call.site).start].add(call.target)
    return out


def reachable(graph: dict[int, set[int]], function_start: int, depth: int) -> set[int]:
    seen, frontier = {function_start}, [function_start]
    for _ in range(depth):
        frontier = [
            callee for caller in frontier for callee in graph.get(caller, ()) if callee not in seen
        ]
        seen.update(frontier)
    return seen


def effect(spawn: em_effects.Spawn, include_function: bool = True) -> Doc:
    out: Doc = {
        "id": spawn.id,
        "bone": spawn.bone,
        "frame": spawn.frame,
        "site": hex32(spawn.site),
        "via": spawn.via,
    }
    if include_function:
        out["fn"] = hex32(spawn.function)
    return out


@dataclass
class Credit:
    """An overlay's effect and attack spawn sites, credited to handlers as they are asked for."""

    code: Code
    effects: list[em_effects.Spawn]
    attacks: list[atk.Site]
    credited: set[int] = field(default_factory=set)
    """Effect sites some handler reaches."""
    attacks_credited: set[int] = field(default_factory=set)

    @classmethod
    def from_code(cls, code: Code) -> Credit:
        """The spawn sites of `code`."""
        spawn_info = atk.spawner(code)
        return cls(code, em_effects.spawns(code), [] if spawn_info is None else spawn_info.sites)

    @cached_property
    def graph(self) -> dict[int, set[int]]:
        return call_graph(self.code)

    def _reach(self, handler: int) -> set[int]:
        return reachable(self.graph, handler, EFFECT_CALL_DEPTH)

    def effects_of(self, handler: int) -> list[Doc]:
        """The literal effects the handler can spawn, by id, bone and frame."""
        fns = self._reach(handler)
        out = []
        for site in self.effects:
            if site.function in fns and site.id is not None:
                self.credited.add(site.site)
                out.append(effect(site))
        return sorted(
            out, key=lambda record: (record["id"], _key(record["bone"]), _key(record["frame"]))
        )

    def attacks_of(self, handler: int) -> tuple[list[int], int, int]:
        """(literal attack ids, sites, sites with a computed id) the handler can reach."""
        fns = self._reach(handler)
        ids, sites, computed = set(), 0, 0
        for site in self.attacks:
            if site.function in fns:
                sites += 1
                self.attacks_credited.add(site.site)
                if site.id is None:
                    computed += 1
                else:
                    ids.add(site.id)
        return sorted(ids), sites, computed

    def unattributed(self) -> list[Doc]:
        """Literal effect sites no handler asked for so far, by function."""
        by_fn: dict[int, list[em_effects.Spawn]] = defaultdict(list)
        for site in self.effects:
            if site.id is not None and site.site not in self.credited:
                by_fn[site.function].append(site)
        return [
            {
                "fn": hex32(function_start),
                "sites": [effect(site, include_function=False) for site in sites],
            }
            for function_start, sites in sorted(by_fn.items())
        ]


def _key(value: int | None) -> int:
    return -1 if value is None else value


# --- where he can be hit ---


def _round(values: tuple[float, ...]) -> list[float]:
    return [round(value, DIGITS) for value in values]


def _volume(volume: hitzone.HitVolume, hurtbox: bool) -> Doc:
    """A hurtbox record, or an attack volume's (whose row and part only matter to a round
    trip, and whose bone may be a marker)."""
    out: Doc = {"bone": volume.bone, "shape": "capsule" if volume.capsule else "sphere"}
    if hurtbox:
        out |= {"hitzone_row": volume.row, "part": volume.part & hitzone.PART_MASK}
    out |= {"radius": round(volume.radius, DIGITS), "a": _round(volume.offset)}
    if volume.capsule:
        out["b"] = _round(volume.far)
    if volume.flags:
        out["flags"] = f"0x{volume.flags:X}"
    if not hurtbox and (volume.row or volume.part):
        out["row_part"] = [volume.row, volume.part]
    return out


def parts(game_task: Overlay, ovl: Overlay, species: int, task_file: str) -> Doc:
    """The overlay's hit-volume sets and the species' hitzone grid, static; a grid write changes
    the damage in game, a hit-volume edit is unverified in game."""
    mem = Space([game_task, ovl])
    sets = hitzone.find_sets(ovl)
    own = hitzone.own_set(mem, ovl, species)
    if own is not None and own.address not in {volume_set.address for volume_set in sets}:
        sets.append(own)  # the row names it; the shape search can miss it
    owners = hitzone.species_sets(mem, ovl)
    out: Doc = {
        "present": True,
        "source": "mhfu.hitzone",
        "note": "static: bytes in the ISO. A grid write changes the damage in game; a "
        "hit-volume edit is unverified in game.",
        "sets": [
            {
                "va": hex32(volume_set.address),
                "kind": volume_set.kind,
                "count": len(volume_set.volumes),
                "bones": volume_set.bones,
                "parts": volume_set.parts,
                "rows": volume_set.rows,
                "species": [
                    species
                    for address, species in sorted(owners.items())
                    if address == volume_set.address
                ],
                "spheres": [_volume(volume, hurtbox=True) for volume in volume_set.volumes],
            }
            for volume_set in sorted(sets, key=lambda volume_set: volume_set.address)
            if volume_set.kind != hitzone.UNKNOWN
        ],
        "unclassified_runs": sum(volume_set.kind == hitzone.UNKNOWN for volume_set in sets),
        "active_set": None if own is None else hex32(own.address),
        "active_capacity": None if own is None else len(own.volumes),
        "sphere_table_field": hex32(
            addresses.SPECIES_TABLE
            + species * addresses.SPECIES.stride
            + addresses.SPECIES.HURTBOX_SET
        ),
    }
    grid = hitzone.species_hitzones(mem, species)
    if grid is None:
        out["grid"] = {
            "present": False,
            "reason": f"species {species} has no hitzone state table at "
            f"row+0x{addresses.SPECIES.HITZONE_STATES:X}",
        }
        return out
    out["grid"] = {
        "present": True,
        "file": task_file,
        "species_row": hex32(grid.row),
        "state_table": hex32(grid.states_va),
        "columns": list(hitzone.COLUMNS),
        "column_provenance": dict(hitzone.COLUMN_PROVENANCE),
        "element_bits": {name: f"0x{bits:X}" for name, bits in hitzone.ELEMENT_BITS.items()},
        "states": [
            {"va": hex32(state.base), "rows": [list(row) for row in state.rows]}
            for state in grid.states
        ],
        "note": "the grid is SHARED: it lives in species data, so a port riding this host "
        "inherits it and editing it changes the native monster too.",
    }
    return out


# --- where he hits you ---

RECORD_FIELDS = {
    "power": addresses.ATTACK_RECORD.POWER,
    "volume": addresses.ATTACK_RECORD.VOLUME_SET,
    "element": addresses.ATTACK_RECORD.ELEMENT,
    "status": addresses.ATTACK_RECORD.STATUS,
    "amount": addresses.ATTACK_RECORD.AMOUNT,
    "active": addresses.ATTACK_RECORD.ACTIVE,
    "kind": addresses.ATTACK_RECORD.KIND,
    "flags": addresses.ATTACK_RECORD.FAMILY,
    "angle": addresses.ATTACK_RECORD.ANGLE,
    "tag": addresses.ATTACK_RECORD.TAG,
    "stun": addresses.ATTACK_RECORD.STUN,
}
"""The attack record's JSON keys and the fields they hold; a field's doc says how it is known."""


def _record(record: hitbox.Attack) -> Doc:
    return {
        "id": record.index,
        "va": hex32(record.base),
        "power": record.power,
        "element": f"0x{record.element:02X}",
        "volume": record.volume_set,
        "kind": record.kind,
        "flags": f"0x{record.family:02X}",
        "angle": record.angle,
        "tag": f"0x{record.tag:02X}",
        "status": record.status,
        "amount": record.amount,
        "active": record.active,
        "stun": record.stun,
        "raw": record.raw.hex(),
    }


def _table(table: hitbox.AttackTable, primary: bool) -> Doc:
    return {
        "handle": hex32(table.handle),
        "records": hex32(table.records),
        "n_records": len(table.attacks),
        "volume_table": hex32(table.volume_table),
        "n_sets": len(table.volumes),
        "primary": primary,
        "rigged": table.rigged,
        "sets": [
            {
                "index": index,
                "va": hex32(volume.address),
                "count": len(volume.volumes),
                "bones": [bone for bone in volume.bones if bone not in hitzone.MARKER_BONES],
                "rigged": volume.rigged,
                "spheres": [_volume(x, hurtbox=False) for x in volume.volumes],
            }
            for index, volume in enumerate(table.volumes)
        ],
        "attacks": [_record(record) for record in table.attacks],
    }


def attacks(tables: list[hitbox.AttackTable], code: Code, species: int, credit: Credit) -> Doc:
    """The species' attack `tables` and the spawner its handlers call. The em75 join was walked
    live; the others are the spawner's ids fitting the biggest table (`attacks.fit`)."""
    primary = hitbox.primary_table(tables)
    spawn_info = atk.spawner(code)
    join = atk.fit(spawn_info, primary)
    if not tables:
        return {
            "present": False,
            "reason": "neither the overlay nor its spawner's node class passes a table to the "
            f"setter 0x{addresses.ATTACK_TABLE_SETTER:08X}",
            "spawner": None if spawn_info is None else hex32(spawn_info.function),
        }
    return {
        "present": True,
        "source": "mhfu.hitbox + mhfu.em.attacks",
        "note": "static: bytes in the ISO. Overwriting a set in place works on a native "
        "Tigrex; writing it from the generated Lua module is unverified in game.",
        "setter": hex32(addresses.ATTACK_TABLE_SETTER),
        "spawner": None if spawn_info is None else hex32(spawn_info.function),
        "spawner_sites": 0 if spawn_info is None else len(spawn_info.sites),
        "spawner_literal_sites": 0 if spawn_info is None else spawn_info.literal,
        "join": join,
        "join_provenance": (
            "measured: traced in the running game from the handler to the HP write"
            if join == "measured"
            else "inferred: the overlay's own game_task node constructor, its literal ids "
            "against the biggest table; see mhfu.em.attacks.fit"
        ),
        "extra_spawners": [
            {"fn": hex32(x.function), "sites": len(x.sites), "ids": x.ids}
            for x in atk.extras(code, spawn_info)
        ],
        "id_offsets": {
            str(species_id): offset
            for species_id, offset in sorted(hitbox.ID_OFFSETS.get(species, {species: 0}).items())
        },
        "field_provenance": {
            name: record_field.doc for name, record_field in RECORD_FIELDS.items()
        },
        "attack_sites": len(credit.attacks),
        "attack_sites_uncredited": sum(
            site.site not in credit.attacks_credited for site in credit.attacks
        ),
        "tables": [_table(table, table is primary) for table in tables],
    }


# --- what the log measured ---


@dataclass(frozen=True)
class Measured:
    """A census and the log it came from."""

    census: em_census.Census
    log: Path
    since: int = 0


def census(measured: Measured | None, reason: str) -> Doc:
    out: Doc = {
        "present": measured is not None,
        "source": "mhfu.em.census",
        "note": "the ONLY source that knows whether a pair is usable: 411 of 411 forced moves "
        "into never-entered pairs survived exactly one tick.",
    }
    if measured is None:
        return out | {
            "reason": reason or "no census supplied",
            "how": "deploy the observe-only probe, cold-boot into a quest with this species, "
            "then re-run with --log <framework.log>",
            "consequence": "every pair's `measured` block is null and `entered` is UNKNOWN — "
            "not zero. A consumer must not treat an absent measurement as a never-entered pair.",
        }
    tally, stat = measured.census, measured.log.stat()
    return out | {
        "log": str(measured.log),
        "since": measured.since,
        "log_bytes": stat.st_size,
        "log_mtime": int(stat.st_mtime),
        "transitions": tally.transitions,
        "forced_skipped": tally.forced,
        "observed_pairs": len(tally.dwell),
        "attributed_by": "--census-species (the log does not record which species it watched)",
    }


# --- the behaviour pairs ---


def _main(main_state: em_moveset.Main) -> Doc:
    out: Doc = {"main": main_state.main, "dispatcher": hex32(main_state.dispatcher)}
    if main_state.switch is None:
        return out | {
            "sub_states": None,
            "enumerated": False,
            "note": "no sub_state jump table — this main state's actions are not enumerable "
            "offline",
        }
    return out | {
        "sub_states": len(main_state.switch.targets),
        "enumerated": True,
        "first_sub": main_state.switch.first,
        "note": "",
    }


def handled(
    moveset: em_moveset.Moveset, pair: em_moveset.Pair, handler: int, credit: Credit
) -> Doc:
    """What the code says about a pair whose case calls handler `handler`."""
    anim = moveset.animations(pair)
    gates = phases.gates(moveset.code, handler)
    ends = gates.ends_on
    seeds = list(phases.budget_seeds(moveset.code, handler)) if ends == "budget" else []
    ids, sites, computed = credit.attacks_of(handler)
    return {
        "main": pair.main,
        "sub": pair.sub,
        "handler": hex32(handler),
        "a1": list(anim.ids),
        "a1_computed": anim.computed,
        "ends_on": ends,
        "event_frames": list(gates.reached),
        "windows": len(gates.crosses),
        "window_frames": list(gates.crosses),
        "clip_done_reads": gates.clip_done,
        "budget_reads": gates.budget,
        "budget": {
            "gated": ends == "budget",
            "phase0_seeds": seeds,
            "post_hook_owns": (not seeds) if ends == "budget" else None,
        },
        "effects": credit.effects_of(handler),
        "attack_ids": ids,
        "attack_sites": sites,
        "attack_sites_computed": computed,
    }


def edge(chain_edge: em_chain.Edge) -> Doc:
    return {
        "site": hex32(chain_edge.site),
        "kind": chain_edge.kind,
        "main": chain_edge.main,
        "id": chain_edge.id,
        "mode": chain_edge.mode,
        "via": [hex32(via_address) for via_address in chain_edge.via],
        "guards": list(chain_edge.guards),
        "to": [list(pair) for pair in chain_edge.targets],
        "computed": chain_edge.computed,
        "alts": [list(x) for x in chain_edge.alts],
    }


def hubs(chain: em_chain.Chain, least: int = 8) -> list[list[int]]:
    """The pairs at least `least` handlers can hand off to, most first: where the brain thinks
    again. Counted per handler, since one handler can serve many subs."""
    targets: dict[int, set[em_chain.Pair]] = defaultdict(set)
    for link in chain.pairs.values():
        for chain_edge in link.next:
            targets[link.handler].update(chain_edge.targets)
    count: Counter[em_chain.Pair] = Counter()
    for found in targets.values():
        count.update(found)
    return [
        list(pair)
        for pair, edge_count in sorted(count.items(), key=lambda entry: (-entry[1], entry[0]))
        if edge_count >= least
    ]


def _chain(chain: em_chain.Chain) -> Doc:
    return {
        "source": "mhfu.em.chain",
        "enter_action": hex32(chain.enter.function),
        "species_byte": chain.species,
        "note": "a handler ends an action by calling enter-action (vt+0x88) with a literal "
        "(main, id); the per-main translator turns the id into the pair AND provisions the "
        "handler (the charge's run budget +0x76C is set there, not by act_set). `next` is "
        "that call, read statically, with the guards on the path; `prev` is its inverse. "
        "Pairs with no `next` never end themselves.",
        "hubs": hubs(chain),
        "brain": {
            hex32(function_start): [edge(chain_edge) for chain_edge in chain_edges]
            for function_start, chain_edges in chain.brain.items()
        },
        "translators": {
            str(main_action): {
                str(attack_id): None if landing is None else [list(pair) for pair in landing]
                for attack_id, landing in ids.items()
            }
            for main_action, ids in chain.enter.table().items()
        },
    }


# --- the document ---


@dataclass
class Game:
    """What every species' document reads besides its own overlay."""

    game: Extracted

    @cached_property
    def task(self) -> Overlay:
        return self.game.overlay(files.GAME_TASK)

    @cached_property
    def bias(self) -> dict[int, int]:
        return em_effects.bias(Code(self.task, self.task.text))

    @cached_property
    def engine(self) -> abi.Engine:
        return abi.Engine.load(self.game)


def hits(game: Game, species: int) -> Doc:
    """The parts and attacks of `build`'s document alone, in a fraction of its time: what a port's
    hit tables are planned from."""
    ovl = game.game.species_overlay(species)
    code = Code(ovl, ovl.text)
    return _hits(game, ovl, code, species, Credit.from_code(code))


def _hits(game: Game, ovl: Overlay, code: Code, species: int, credit: Credit) -> Doc:
    task_file = game.game.path(files.GAME_TASK).name
    return {
        "schema": SCHEMA,
        "host_species": species,
        "parts": parts(game.task, ovl, species, task_file),
        "attacks": attacks(atk.tables(game.game, species), code, species, credit),
    }


def build(game: Game, species: int, measured: Measured | None = None, reason: str = "") -> Doc:
    """The species' document; `measured` must come from a log of this species."""
    ovl = game.game.species_overlay(species)
    moveset = em_moveset.Moveset(ovl)
    code = moveset.code
    owner = game.engine.owners.get(species)
    events_fn = None if owner is None else owner.vtable.slots[events.SLOT]
    credit = Credit.from_code(code)
    chain = em_chain.Chain(moveset)
    prev = chain.predecessors()

    static = {
        pair_key: handled(moveset, pair, pair.handler, credit)
        for pair_key, pair in sorted(moveset.pairs.items())
        if pair.handler is not None
    }
    keys = set(moveset.pairs) | (set(measured.census.dwell) if measured else set())
    pairs = []
    for key in sorted(keys):
        main, sub = key
        rec: Doc
        prov: dict[str, str] = {}
        if key in static:
            rec = dict(static[key])
            prov = dict.fromkeys(
                ("handler", "a1", "ends_on", "event_frames", "window_frames", "effects", "budget"),
                STATIC,
            )
            rec["next"] = [edge(chain_edge) for chain_edge in chain.pairs[key].next]
            rec["prev"] = [list(pair) for pair in prev.get(key, [])]
            prov |= {"next": STATIC, "prev": STATIC}
        elif key in moveset.pairs:
            rec = {"main": main, "sub": sub, "handler": None}
            rec["note"] = (
                "the dispatcher's case for this pair runs inline and calls no handler — "
                "nothing offline can say what it does"
            )
            prov["handler"] = STATIC
        else:
            rec = {"main": main, "sub": sub, "handler": None}
            rec["note"] = (
                "not in the overlay's (main,sub) jump tables — the engine reached it by a "
                "path this extractor cannot see"
            )
        fields = ("entered", "dwell_ticks", "move_per_tick")
        if measured is None:
            rec["measured"] = None
            prov |= dict.fromkeys(fields, ABSENT)
        else:
            rec["measured"] = em_census.measured(measured.census, key)
            prov |= dict.fromkeys(fields, MEASURED)
            if rec["measured"]["a1"]:
                prov["measured_a1"] = MEASURED
        rec["provenance"] = prov
        pairs.append(rec)

    return {
        **_hits(game, ovl, code, species, credit),
        "generated_by": "mhfu intel",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "overlay": {
            "name": ovl.name,
            "file": game.game.path(files.em_overlay(species)).name,
            "sha1": hashlib.sha1(ovl.file).hexdigest(),
            "load": hex32(ovl.load),
            "text": [hex32(ovl.text.start), hex32(ovl.text.stop)],
            "region": f"MHFU {addresses.REGION.upper()} ({addresses.GAME_ID})",
            "effect_id_bias": game.bias.get(species, 0),
        },
        "action_tick": hex32(moveset.tick_entry),
        "main_states": [_main(main_state) for _, main_state in sorted(moveset.mains.items())],
        "static": {
            "present": True,
            "source": "overlay disassembly",
            "tools": ["mhfu.em.moveset", "mhfu.em.phases", "mhfu.em.effects"],
            "note": "a property of the ISO: the same for every run and every player. Never a "
            "measurement.",
            "effect_call_depth": EFFECT_CALL_DEPTH,
            "effect_sites": len(credit.effects),
            "effect_sites_computed": sum(site.id is None for site in credit.effects),
        },
        "census": census(measured, reason),
        "pairs": pairs,
        "chain": _chain(chain),
        "unattributed_effects": credit.unattributed(),
        "events": events.document(events.table(code, events_fn, species), events_fn),
    }


def summarise(doc: Doc) -> str:
    pairs = doc["pairs"]
    handled = [pair for pair in pairs if pair.get("handler")]
    budget = [pair for pair in handled if pair["budget"]["gated"]]
    owned = [pair for pair in budget if pair["budget"]["post_hook_owns"]]
    ends = Counter(pair["ends_on"] for pair in handled)
    chained = [pair for pair in handled if pair["next"]]
    resolved = [pair for pair in chained if any(link["to"] for link in pair["next"])]
    unattributed = doc["unattributed_effects"]
    hub_list = (
        " ".join(
            f"({main_action},{sub_action})" for main_action, sub_action in doc["chain"]["hubs"]
        )
        or "-"
    )
    out = [
        f"{doc['overlay']['name']}  species {doc['host_species']}  {len(pairs)} pair(s), "
        f"{len(handled)} with a handler",
        "  ends on: " + ", ".join(f"{ending}={count}" for ending, count in sorted(ends.items())),
        f"  hands off: {len(chained)} pair(s), {len(resolved)} to a resolved pair; hubs {hub_list}",
        f"  {sum(bool(pair['effects']) for pair in handled)} pair(s) carry effects "
        f"({sum(len(group['sites']) for group in unattributed)} site(s) unattributed in "
        f"{len(unattributed)} function(s))",
        f"  {len(budget)} budget-gated, {len(owned)} of them ownable by a slot-32 post-hook",
    ]
    parts = doc["parts"]
    hurt = [hit_set for hit_set in parts["sets"] if hit_set["kind"] == hitzone.HURTBOX]
    grid = parts["grid"]
    states = f"{len(grid['states'])} state(s)" if grid["present"] else f"ABSENT ({grid['reason']})"
    out.append(
        f"  parts: {len(hurt)} hurtbox set(s), {sum(hit_set['count'] for hit_set in hurt)} "
        "sphere(s); "
        f"grid {states}"
    )
    attack_info = doc["attacks"]
    if attack_info["present"]:
        prim = next((table for table in attack_info["tables"] if table["primary"]), None)
        out.append(
            f"  attacks: {len(attack_info['tables'])} table(s); moveset "
            f"{'-' if prim is None else prim['n_records']} records / "
            f"{'-' if prim is None else prim['n_sets']} set(s); spawner "
            f"{attack_info['spawner'] or '-'} "
            f"({attack_info['join']}), {sum(bool(pair.get('attack_ids')) for pair in pairs)} "
            "pair(s) name "
            "an attack"
        )
    else:
        out.append(f"  attacks: ABSENT ({attack_info['reason']})")
    entries = events.read(doc.get("events"))
    if entries:
        spawning = [entry for entry in entries.values() if entry.attacks]
        out.append(
            f"  animation events: {len(entries)} entry(ies), {len(spawning)} spawning "
            f"{sum(len(entry.attacks) for entry in spawning)} attack(s), keyed by the playing entry"
        )
    tally = doc["census"]
    out.append(
        f"  census: {tally['transitions']} transitions ({tally['forced_skipped']} forced, "
        "skipped), "
        f"{tally['observed_pairs']} pair(s) observed"
        if tally["present"]
        else f"  census: ABSENT ({tally['reason']})"
    )
    return "\n".join(out)


# --- reading a document ---

MIN_DWELL_TICKS = 3.0
"""2 Hz ticks a pair must hold, when the engine picks it, before it is worth scripting."""

BIND_OK = "OK"
BIND_NO_HANDLER = "NO_HANDLER"
BIND_NEVER_ENTERED = "NEVER_ENTERED"
BIND_SHORT_DWELL = "SHORT_DWELL"
BIND_UNMEASURED = "UNMEASURED"
BIND_UNKNOWN_PAIR = "UNKNOWN_PAIR"

Pair = em_chain.Pair


def _address(value: Any) -> int | None:
    """An address or hex field as written ("0x1C", or an int); None for null or ""."""
    if value is None or value == "":
        return None
    return int(value, 0) if isinstance(value, str) else int(value)


def _opt_int(value: Any) -> int | None:
    return None if value is None else int(value)


def _frames(values: Iterable[Any]) -> tuple[float | None, ...]:
    return tuple(None if frame is None else float(frame) for frame in values)


@dataclass(frozen=True)
class EffectRecipe:
    """One literal effect spawn: the host's `bone`, and `frame` only for the framed primitive."""

    id: int
    bone: int | None = None
    frame: int | None = None
    site: int | None = None
    via: str = ""
    function: int | None = None

    def __str__(self) -> str:
        text = f"{self.id}@b{'?' if self.bone is None else self.bone}"
        return text if self.frame is None else f"{text}@f{self.frame}"

    @classmethod
    def read(cls, doc: Doc) -> EffectRecipe:
        return cls(
            int(doc["id"]),
            _opt_int(doc.get("bone")),
            _opt_int(doc.get("frame")),
            _address(doc.get("site")),
            str(doc.get("via", "")),
            _address(doc.get("fn")),
        )


@dataclass(frozen=True)
class Budget:
    """The ACTION_BUDGET frame countdown a handler may end on."""

    gated: bool = False
    phase0_seeds: tuple[int, ...] = ()
    """Literals the handler's phase-0 block re-seeds it with."""
    post_hook_owns: bool | None = None
    """True when a slot-32 post-hook can own it (phase 0 only consumes it)."""

    @classmethod
    def read(cls, doc: Doc | None) -> Budget:
        doc = doc or {}
        return cls(
            bool(doc.get("gated")),
            tuple(int(x) for x in doc.get("phase0_seeds", [])),
            doc.get("post_hook_owns"),
        )


_CELLS = {
    0x280: "reaction pending",
    addresses.ENTITY.ACTION_BUDGET: "frame budget",
    0x637: "run budget armed",
    addresses.ENTITY.SECTION: "section",
    addresses.ENTITY.PHASE + 2: "phase3",
    addresses.ENTITY.SPECIES: "species",
    0xBE: "clip busy",
    addresses.ENTITY.CLIP_FLAGS: "clip playing",
}
"""Entity cells a guard tests, named where pinned; the rest stay `+0xNNN`."""
_FLAG_OFF = {
    "reaction pending": "no reaction pending",
    "run budget armed": "run budget unarmed",
    "clip busy": "clip done",
    "clip playing": "clip ended",
}
_GUARD = re.compile(r"^(!?)\+0x([0-9A-Fa-f]+)(==|!=|<=|>=|<|>)(-?\d+)$")


def describe_guard(guard: str) -> str:
    """A guard as a person reads it: `+0x280!=0` is `reaction pending`; unpinned cells come
    back unchanged. `budget spent` is the run budget, not the frame budget."""
    if guard in ("budget spent", "!budget spent"):
        return "run budget spent" if guard[0] != "!" else "run budget left"
    match = _GUARD.match(guard)
    if not match:
        return guard
    off, operator, value = int(match[2], 16), match[3], int(match[4])
    if (
        off == addresses.ENTITY.ANIM_INPUT
        and operator in ("==", "!=")
        and 0 <= value - ACTION_INPUT_BASE < 200
    ):
        return f"{'not ' if operator == '!=' else ''}playing a1 {value - ACTION_INPUT_BASE}"
    if off == addresses.ENTITY.ACTION_BUDGET and value == 0 and operator in ("<=", ">"):
        return "frame budget spent" if operator == "<=" else "frame budget left"
    name = _CELLS.get(off)
    if name is None:
        return guard
    if name in _FLAG_OFF:
        if (operator, value) in (("==", 0), ("!=", 1)):
            return _FLAG_OFF[name]
        if (operator, value) in (("!=", 0), ("==", 1)):
            return name
    return f"{name}{operator}{value}"


@dataclass(frozen=True)
class Handoff:
    """One way a handler ends its action: the pair(s) it enters and the guards on the path.

    `targets` holds two pairs where the translator remaps the id under a flag; `mode` is act_set's
    fourth argument; `alts` are the other guard sets that reach the same call."""

    targets: tuple[Pair, ...]
    guards: tuple[str, ...] = ()
    mode: int | None = None
    site: int | None = None
    via: tuple[int, ...] = ()
    alts: tuple[tuple[str, ...], ...] = ()

    @property
    def reason(self) -> str:
        """The guards other than the phase, pinned cells named."""
        return " & ".join(
            describe_guard(guard) for guard in self.guards if not guard.startswith("phase")
        )

    @property
    def raw_reason(self) -> str:
        return " & ".join(guard for guard in self.guards if not guard.startswith("phase"))

    def describe(self) -> str:
        return " & ".join(describe_guard(guard) for guard in self.guards)

    @property
    def phase(self) -> int | None:
        for guard in self.guards:
            if guard.startswith("phase=="):
                try:
                    return int(guard[7:])
                except ValueError:
                    return None
        return None

    def __str__(self) -> str:
        target = (
            "/".join(f"({main_action},{sub_action})" for main_action, sub_action in self.targets)
            or "(computed)"
        )
        return target + (f"  [{self.describe()}]" if self.guards else "")

    @classmethod
    def read(cls, doc: Doc) -> Handoff:
        return cls(
            tuple(
                (int(main_action), int(sub_action)) for main_action, sub_action in doc.get("to", [])
            ),
            tuple(str(guard) for guard in doc.get("guards", [])),
            _opt_int(doc.get("mode")),
            _address(doc.get("site")),
            tuple(
                address
                for address in (_address(x) for x in doc.get("via", []))
                if address is not None
            ),
            tuple(tuple(str(guard) for guard in alt) for alt in doc.get("alts", [])),
        )


@dataclass(frozen=True)
class PairIntel:
    """One (main, sub) pair. `entered` None means unmeasured, 0 measured never entered: only
    the second may refuse a bind. `a1` is the census's when it saw any, else the static one."""

    main: int
    sub: int
    entered: int | None = None
    dwell_ticks: float = 0.0
    a1: tuple[int, ...] = ()
    note: str = ""
    """What the census said, else the static note."""
    handler: int | None = None
    """None: the dispatcher's case runs inline."""
    a1_static: tuple[int, ...] = ()
    a1_computed: bool = False
    ends_on: str = ""
    event_frames: tuple[float | None, ...] = ()
    """Cursor frames the handler tests; None where the literal came from data."""
    window_frames: tuple[float | None, ...] = ()
    """The windowed test's literals, one edge per site; negative ones are kept."""
    windows: int = 0
    budget: Budget = Budget()
    effects: tuple[EffectRecipe, ...] = ()
    attack_ids: tuple[int, ...] = ()
    """Attack ids the handler passes the spawner, before any species id offset."""
    attack_sites: int = 0
    attack_sites_computed: int = 0
    next: tuple[Handoff, ...] | None = None
    """None: the document predates the chain join; empty: the handler never ends itself."""
    prev: tuple[Pair, ...] = ()
    static_note: str = ""
    a1_measured: tuple[int, ...] = ()
    move_per_tick: float | None = None
    move_samples: int = 0
    provenance: Mapping[str, str] = field(default_factory=dict)

    @property
    def successors(self) -> list[Pair]:
        """Every pair this one hands to, first seen first."""
        out: list[Pair] = []
        for handoff in self.next or ():
            out += [target for target in handoff.targets if target not in out]
        return out

    @property
    def ends_itself(self) -> bool | None:
        return None if self.next is None else bool(self.next)

    @property
    def measured(self) -> bool:
        return self.entered is not None

    @property
    def never_entered(self) -> bool:
        return self.entered == 0

    @property
    def a1_provenance(self) -> str:
        """Where `a1` came from (not `provenance["a1"]`, which is always the static list)."""
        if self.a1_measured:
            return MEASURED
        return STATIC if self.a1_static else ABSENT

    @property
    def ends_on_clip(self) -> bool:
        return self.ends_on in ("clip", "clip+cursor")

    @property
    def fixed_event_frames(self) -> list[float]:
        return [frame for frame in self.event_frames if frame is not None]

    @property
    def fixed_window_frames(self) -> list[float]:
        return sorted({frame for frame in self.window_frames if frame is not None})

    @property
    def tested_frames(self) -> list[float]:
        """Every clip frame the handler names, of either kind."""
        return sorted(set(self.fixed_event_frames) | set(self.fixed_window_frames))

    def __str__(self) -> str:
        bits = [f"({self.main},{self.sub})", f"0x{self.handler:08X}" if self.handler else "inline"]
        if self.a1:
            bits.append("a1=" + ",".join(map(str, self.a1)))
        if self.ends_on:
            bits.append("ends:" + self.ends_on)
        if self.tested_frames:
            bits.append("f@" + ",".join(f"{frame:g}" for frame in self.tested_frames))
        if self.effects:
            bits.append("fx " + " ".join(map(str, self.effects)))
        bits.append(f"entered={'?' if self.entered is None else self.entered}")
        return "  ".join(bits)

    @classmethod
    def read(cls, doc: Doc) -> PairIntel:
        meas = doc.get("measured") or {}
        a1_static = tuple(int(x) for x in doc.get("a1", []))
        a1_meas = tuple(int(x) for x in meas.get("a1", []))
        nxt = doc.get("next")
        return cls(
            main=int(doc["main"]),
            sub=int(doc["sub"]),
            entered=int(meas.get("entered", 0)) if meas else None,
            dwell_ticks=float(meas.get("dwell_ticks", 0.0)),
            a1=a1_meas or a1_static,
            note=str(meas.get("note", "") or doc.get("note", "")),
            handler=_address(doc.get("handler")),
            a1_static=a1_static,
            a1_computed=bool(doc.get("a1_computed")),
            ends_on=str(doc.get("ends_on", "")),
            event_frames=_frames(doc.get("event_frames", [])),
            window_frames=_frames(doc.get("window_frames", [])),
            windows=int(doc.get("windows", 0)),
            budget=Budget.read(doc.get("budget")),
            effects=tuple(EffectRecipe.read(effect) for effect in doc.get("effects", [])),
            attack_ids=tuple(int(x) for x in doc.get("attack_ids", [])),
            attack_sites=int(doc.get("attack_sites", 0)),
            attack_sites_computed=int(doc.get("attack_sites_computed", 0)),
            next=None if nxt is None else tuple(Handoff.read(handoff) for handoff in nxt),
            prev=tuple(
                (int(main_action), int(sub_action))
                for main_action, sub_action in doc.get("prev", [])
            ),
            static_note=str(doc.get("note", "")),
            a1_measured=a1_meas,
            move_per_tick=meas.get("move_per_tick"),
            move_samples=int(meas.get("move_samples", 0)),
            provenance=dict(doc.get("provenance", {})),
        )


@dataclass(frozen=True)
class Bind:
    """May a move be bound to a pair; `unverified` when that rests on absent evidence."""

    ok: bool
    code: str
    reason: str
    overridden: bool = False
    unverified: bool = False

    def __bool__(self) -> bool:
        return self.ok


Vec = tuple[float, float, float]


def _vec(values: Iterable[Any]) -> Vec:
    x, y, z = (float(component) for component in values)
    return (x, y, z)


@dataclass(frozen=True)
class HitSphere:
    """One volume record. `part` (the damage accumulator) and `hitzone_row` (the grid row) are
    different fields; an attack volume carries neither."""

    bone: int
    part: int
    hitzone_row: int
    radius: float
    shape: str = "sphere"
    offset: Vec = (0.0, 0.0, 0.0)
    far: Vec | None = None
    flags: int = 0

    @property
    def is_capsule(self) -> bool:
        return self.shape == "capsule"

    @property
    def is_marker(self) -> bool:
        return self.bone in hitzone.MARKER_BONES

    @classmethod
    def read(cls, doc: Doc) -> HitSphere:
        bone = doc.get("b")
        return cls(
            int(doc["bone"]),
            int(doc.get("part", 0)),
            int(doc.get("hitzone_row", 0)),
            float(doc.get("radius", 0.0)),
            str(doc.get("shape", "sphere")),
            _vec(doc.get("a", (0, 0, 0))),
            None if bone is None else _vec(bone),
            _address(doc.get("flags")) or 0,
        )


@dataclass(frozen=True)
class HitboxSet:
    """One sentinel-delimited run of volumes in the overlay; `species` are the ids whose row
    points at it."""

    address: int
    kind: str
    spheres: tuple[HitSphere, ...] = ()
    species: tuple[int, ...] = ()

    @property
    def parts(self) -> list[int]:
        return sorted({sphere.part for sphere in self.spheres})

    @property
    def bones(self) -> list[int]:
        return sorted({sphere.bone for sphere in self.spheres})

    @classmethod
    def read(cls, doc: Doc) -> HitboxSet:
        return cls(
            _address(doc.get("va")) or 0,
            str(doc.get("kind", "")),
            tuple(HitSphere.read(x) for x in doc.get("spheres", [])),
            tuple(int(x) for x in doc.get("species", [])),
        )


@dataclass(frozen=True)
class GridState:
    """One hitzone grid: rows of `hz.COLUMNS` percentages."""

    address: int
    rows: tuple[tuple[int, ...], ...]

    def value(self, row: int, column: str) -> int:
        return self.rows[row][hitzone.COLUMNS.index(column)]


@dataclass(frozen=True)
class PartIntel:
    """Where the host can be hit: the overlay's volume sets and the species grid. The grid is
    shared species data; `grid_note` says so."""

    present: bool = False
    sets: tuple[HitboxSet, ...] = ()
    states: tuple[GridState, ...] = ()
    columns: tuple[str, ...] = hitzone.COLUMNS
    column_provenance: Mapping[str, str] = field(default_factory=dict)
    species_row: int | None = None
    state_table: int | None = None
    grid_reason: str = ""
    grid_note: str = ""
    unclassified_runs: int = 0
    active_set_va: int | None = None
    """The set this species walks."""
    sphere_table_field: int | None = None
    """The u32 holding the pointer to it."""

    @property
    def has_grid(self) -> bool:
        return bool(self.states)

    @property
    def state_count(self) -> int:
        return len(self.states)

    @property
    def hurtboxes(self) -> list[HitboxSet]:
        return [hitbox_set for hitbox_set in self.sets if hitbox_set.kind == hitzone.HURTBOX]

    @property
    def active(self) -> HitboxSet | None:
        """The one set a weapon resolves against for this species."""
        return next(
            (hitbox_set for hitbox_set in self.sets if hitbox_set.address == self.active_set_va),
            None,
        )

    @property
    def capacity(self) -> int | None:
        """Records that fit in place: the active set's count."""
        active_set = self.active
        return None if active_set is None else len(active_set.spheres)

    def spheres(self) -> list[HitSphere]:
        """The active set's volumes; every hurtbox set's when the document names none."""
        active_set = self.active
        return list(active_set.spheres) if active_set is not None else self.all_spheres()

    def all_spheres(self) -> list[HitSphere]:
        return [sphere for hitbox_set in self.hurtboxes for sphere in hitbox_set.spheres]

    def parts(self) -> list[int]:
        return sorted({sphere.part for sphere in self.spheres()})

    def bones_of_part(self, part: int) -> list[int]:
        return sorted({sphere.bone for sphere in self.spheres() if sphere.part == part})

    def rows_of_part(self, part: int) -> list[int]:
        """A part's volumes may use several rows; all of them, never an average."""
        return sorted({sphere.hitzone_row for sphere in self.spheres() if sphere.part == part})

    def inferred_columns(self) -> list[str]:
        """Columns whose name is an inference, not read out of the game."""
        return [
            column
            for column in self.columns
            if self.column_provenance.get(column, "").startswith("inferred")
        ]

    @classmethod
    def read(cls, doc: Doc | None) -> PartIntel:
        if not doc or not doc.get("present"):
            return cls(grid_reason=(doc or {}).get("reason", "no parts block"))
        grid = doc.get("grid") or {}
        return cls(
            present=True,
            sets=tuple(HitboxSet.read(x) for x in doc.get("sets", [])),
            states=tuple(
                GridState(
                    _address(state.get("va")) or 0,
                    tuple(tuple(row) for row in state.get("rows", [])),
                )
                for state in grid.get("states", [])
            ),
            columns=tuple(grid.get("columns") or hitzone.COLUMNS),
            column_provenance=dict(grid.get("column_provenance") or {}),
            species_row=_address(grid.get("species_row")),
            state_table=_address(grid.get("state_table")),
            grid_reason="" if grid.get("present") else str(grid.get("reason", "")),
            grid_note=str(grid.get("note", "")),
            unclassified_runs=int(doc.get("unclassified_runs", 0)),
            active_set_va=_address(doc.get("active_set")),
            sphere_table_field=_address(doc.get("sphere_table_field")),
        )


@dataclass(frozen=True)
class AttackSet:
    """One attack volume set: `index` is what a record's volume field names; it is written in
    place, so `capacity` is its record count."""

    index: int
    address: int
    spheres: tuple[HitSphere, ...] = ()
    rigged: bool = True
    """Some record is on a real joint; else it hangs on the node's own position."""

    @property
    def capacity(self) -> int:
        return len(self.spheres)

    @property
    def bones(self) -> list[int]:
        return sorted(
            {sphere.bone for sphere in self.spheres if sphere.bone not in hitzone.MARKER_BONES}
        )

    def describe(self) -> str:
        return ", ".join(
            f"bone{sphere.bone}{'/cap' if sphere.is_capsule else ''} r={sphere.radius:g}"
            + (
                f" @{tuple(round(coordinate) for coordinate in sphere.offset)}"
                if any(sphere.offset)
                else ""
            )
            for sphere in self.spheres
        )

    @classmethod
    def read(cls, doc: Doc) -> AttackSet:
        spheres = tuple(HitSphere.read(x) for x in doc.get("spheres", []))
        rigged = doc.get(
            "rigged", any(sphere.bone not in hitzone.MARKER_BONES for sphere in spheres)
        )
        return cls(int(doc.get("index", 0)), _address(doc.get("va")) or 0, spheres, bool(rigged))


@dataclass(frozen=True)
class AttackRecord:
    """One attack record; `power`, `element` and `volume` are the measured levers."""

    id: int
    address: int
    power: int
    element: int
    volume: int
    kind: int = 0
    flags: int = 0
    angle: int = 0
    tag: int = 0
    status: int = 0
    amount: int = 0
    active: int = 0
    stun: int = 0
    raw: bytes = b""

    @property
    def is_blank(self) -> bool:
        """Record 0 is all zero in every overlay."""
        return not any(self.raw)

    def describe(self) -> str:
        return f"power {self.power}, element 0x{self.element:02X}, set {self.volume}"

    @classmethod
    def read(cls, doc: Doc) -> AttackRecord:
        return cls(
            int(doc["id"]),
            _address(doc.get("va")) or 0,
            int(doc.get("power", 0)),
            _address(doc.get("element")) or 0,
            int(doc.get("volume", 0)),
            int(doc.get("kind", 0)),
            _address(doc.get("flags")) or 0,
            int(doc.get("angle", 0)),
            _address(doc.get("tag")) or 0,
            int(doc.get("status", 0)),
            int(doc.get("amount", 0)),
            int(doc.get("active", 0)),
            int(doc.get("stun", 0)),
            bytes.fromhex(doc["raw"]) if doc.get("raw") else b"",
        )


@dataclass(frozen=True)
class AttackTable:
    """One (records, volume sets) pair the overlay registers; `primary` is the one handler
    literals index."""

    handle_va: int
    records_va: int
    volume_table_va: int | None
    primary: bool = False
    rigged: bool = True
    sets: tuple[AttackSet, ...] = ()
    attacks: tuple[AttackRecord, ...] = ()

    def set(self, index: int) -> AttackSet | None:
        return next((attack_set for attack_set in self.sets if attack_set.index == index), None)

    def attack(self, id: int) -> AttackRecord | None:
        """By record id, not list position."""
        return next((record for record in self.attacks if record.id == id), None)

    def volume_for(self, id: int) -> AttackSet | None:
        record = self.attack(id)
        return None if record is None else self.set(record.volume)

    def attacks_using(self, set_index: int) -> list[AttackRecord]:
        return [
            record for record in self.attacks if not record.is_blank and record.volume == set_index
        ]

    @classmethod
    def read(cls, doc: Doc) -> AttackTable:
        return cls(
            _address(doc.get("handle")) or 0,
            _address(doc.get("records")) or 0,
            _address(doc.get("volume_table")),
            bool(doc.get("primary")),
            bool(doc.get("rigged", True)),
            tuple(AttackSet.read(x) for x in doc.get("sets", [])),
            tuple(AttackRecord.read(x) for x in doc.get("attacks", [])),
        )


@dataclass(frozen=True)
class AttackIntel:
    """Where the host hits: its attack tables and the spawner its handlers call. `join` says
    whether the spawner-to-table join was measured (em75) or inferred."""

    present: bool = False
    reason: str = ""
    spawner: int | None = None
    join: str = ""
    join_provenance: str = ""
    id_offsets: Mapping[int, int] = field(default_factory=dict)
    """Entity species -> what it adds to a handler literal to get the record id."""
    field_provenance: Mapping[str, str] = field(default_factory=dict)
    tables: tuple[AttackTable, ...] = ()
    attack_sites: int = 0
    attack_sites_uncredited: int = 0
    note: str = ""

    @property
    def primary(self) -> AttackTable | None:
        return next(
            (table for table in self.tables if table.primary),
            self.tables[0] if self.tables else None,
        )

    @property
    def sets(self) -> list[AttackSet]:
        table = self.primary
        return [] if table is None else list(table.sets)

    @property
    def attacks(self) -> list[AttackRecord]:
        table = self.primary
        return [] if table is None else [record for record in table.attacks if not record.is_blank]

    def set(self, index: int) -> AttackSet | None:
        table = self.primary
        return None if table is None else table.set(index)

    def attack(self, id: int) -> AttackRecord | None:
        table = self.primary
        return None if table is None else table.attack(id)

    def capacity(self, set_index: int) -> int | None:
        attack_set = self.set(set_index)
        return None if attack_set is None else attack_set.capacity

    def id_offset(self, entity_species: int) -> int | None:
        """None for a species the overlay was not read for: never assume 0."""
        return self.id_offsets.get(entity_species)

    def records_for(
        self, literal_ids: Iterable[int], entity_species: int | None = None
    ) -> list[AttackRecord]:
        """The records handler literals reach for an entity of `entity_species` (default: the
        overlay's own, offset 0)."""
        off = 0 if entity_species is None else self.id_offset(entity_species)
        if off is None:
            return []
        found = (self.attack(literal_id + off) for literal_id in literal_ids)
        return [record for record in found if record is not None and not record.is_blank]

    def sets_for(self, literal_ids: Iterable[int], entity_species: int | None = None) -> list[int]:
        return sorted({record.volume for record in self.records_for(literal_ids, entity_species)})

    def attacks_using(self, set_index: int) -> list[AttackRecord]:
        table = self.primary
        return [] if table is None else table.attacks_using(set_index)

    @classmethod
    def read(cls, doc: Doc | None) -> AttackIntel:
        if not doc or not doc.get("present"):
            doc = doc or {}
            return cls(
                reason=str(doc.get("reason", "no attacks block")),
                spawner=_address(doc.get("spawner")),
            )
        return cls(
            present=True,
            spawner=_address(doc.get("spawner")),
            join=str(doc.get("join", "")),
            join_provenance=str(doc.get("join_provenance", "")),
            id_offsets={
                int(attack_id): int(offset)
                for attack_id, offset in (doc.get("id_offsets") or {}).items()
            },
            field_provenance=dict(doc.get("field_provenance") or {}),
            tables=tuple(AttackTable.read(table) for table in doc.get("tables", [])),
            attack_sites=int(doc.get("attack_sites", 0)),
            attack_sites_uncredited=int(doc.get("attack_sites_uncredited", 0)),
            note=str(doc.get("note", "")),
        )


class SpeciesIntel:
    """A species document, typed: `pair(main, sub)` and the joins over pairs, parts and
    attacks. `doc` is the document itself (`summarise(si.doc)`)."""

    def __init__(self, doc: Doc, source: str = "") -> None:
        self.doc = doc
        self.source = source
        self.host_species = int(doc.get("host_species", -1))
        self._pairs = {
            (pair.main, pair.sub): pair for pair in map(PairIntel.read, doc.get("pairs", []))
        }
        census = doc.get("census") or {}
        self.has_census = bool(census.get("present"))
        self.census_reason = str(census.get("reason", ""))
        self.census_transitions = int(census.get("transitions", 0))
        self.has_static = bool((doc.get("static") or {}).get("present"))
        self.main_states: list[Doc] = list(doc.get("main_states") or [])
        self.enumerated_mains = {
            int(main_state["main"])
            for main_state in self.main_states
            if main_state.get("enumerated")
        }
        self.unattributed_effects: list[Doc] = list(doc.get("unattributed_effects") or [])
        self.overlay: Doc = dict(doc.get("overlay") or {})
        self.chain: Doc = dict(doc.get("chain") or {})
        self.parts = PartIntel.read(doc.get("parts"))
        self.attacks = AttackIntel.read(doc.get("attacks"))
        self.has_events = "events" in doc
        self.events = events.read(doc.get("events"))
        """Executor entry -> its animation events; empty when the document predates them or the
        species' event function has no entry branches (`has_events` tells which)."""

    @classmethod
    def load(cls, path: str | Path) -> SpeciesIntel:
        file_path = Path(path)
        return cls(json.loads(file_path.read_text(encoding="utf-8")), str(file_path))

    def pair(self, main: int, sub: int) -> PairIntel | None:
        return self._pairs.get((main, sub))

    def __len__(self) -> int:
        return len(self._pairs)

    def __iter__(self) -> Iterator[PairIntel]:
        return iter(pair for _, pair in sorted(self._pairs.items()))

    def pairs_with_effects(self) -> list[PairIntel]:
        return [pair for pair in self if pair.effects]

    def budget_gated(self) -> list[PairIntel]:
        return [pair for pair in self if pair.budget.gated]

    def framed_effects(self) -> list[EffectRecipe]:
        """Every framed spawn, by frame: all unattributed, so the species' vocabulary rather
        than any one pair's."""
        out = [
            EffectRecipe.read(site)
            for unattributed in self.unattributed_effects
            for site in unattributed.get("sites", [])
            if site.get("frame") is not None
        ]
        return sorted(out, key=lambda record: (record.frame or 0, record.id))

    def bindable(self, main: int, sub: int, override: bool = False) -> Bind:
        """Refuses only a pair the census measured as never entered (forced, it survives one
        tick) and, from static intel, a sub the main's dispatcher does not have."""
        pair = self.pair(main, sub)
        if pair is None:
            if self.has_static and main in self.enumerated_mains:
                sub_states = next(
                    (
                        main_state.get("sub_states")
                        for main_state in self.main_states
                        if main_state["main"] == main
                    ),
                    None,
                )
                return Bind(
                    False,
                    BIND_NO_HANDLER,
                    f"main {main} dispatches {sub_states} sub_state(s) and {sub} is not one of "
                    "them — "
                    "act_set would land on nothing.",
                )
            return Bind(
                True,
                BIND_UNKNOWN_PAIR,
                f"nothing is known about ({main},{sub}): it is neither in the overlay's jump "
                "tables nor in the census.",
                unverified=True,
            )
        if pair.handler is None:
            return Bind(
                True,
                BIND_NO_HANDLER,
                f"the dispatcher's case for ({main},{sub}) runs inline and calls no handler, so "
                "nothing offline can say what it does.",
                unverified=True,
            )
        if pair.never_entered:
            why = (
                f"the census says the engine enters ({main},{sub}) ZERO times. Forced, it "
                "survives exactly one tick — 411 of 411 did."
            )
            return Bind(override, BIND_NEVER_ENTERED, why, overridden=override)
        if not pair.measured:
            extra = f" {self.census_reason}" if self.census_reason else ""
            return Bind(
                True,
                BIND_UNMEASURED,
                f"no census covers ({main},{sub}), so whether the engine ever enters it is "
                f"UNKNOWN — not zero.{extra}",
                unverified=True,
            )
        if pair.dwell_ticks and pair.dwell_ticks < MIN_DWELL_TICKS:
            return Bind(
                True,
                BIND_SHORT_DWELL,
                f"({main},{sub}) holds for only {pair.dwell_ticks:.1f} ticks "
                f"({pair.dwell_ticks / 2:.1f} s at 2 Hz) even when the ENGINE picks it.",
                unverified=True,
            )
        return Bind(
            True,
            BIND_OK,
            f"the engine entered ({main},{sub}) {pair.entered} time(s) and held it "
            f"{pair.dwell_ticks:.1f} tick(s).",
        )

    # the chain

    @property
    def has_chain(self) -> bool:
        return bool(self.chain) and any(pair.next is not None for pair in self)

    @property
    def hubs(self) -> list[Pair]:
        """Where most hand-offs land: the brain picks again there."""
        return [
            (int(main_action), int(sub_action))
            for main_action, sub_action in self.chain.get("hubs", [])
        ]

    def successors(self, main: int, sub: int) -> list[Handoff]:
        pair = self.pair(main, sub)
        return list(pair.next or ()) if pair is not None else []

    def predecessors(self, main: int, sub: int) -> list[PairIntel]:
        pair = self.pair(main, sub)
        if pair is None:
            return []
        return [
            predecessor
            for predecessor in (self.pair(*pair_key) for pair_key in pair.prev)
            if predecessor is not None
        ]

    def chain_from(self, main: int, sub: int, depth: int = 6) -> list[PairIntel]:
        """The pairs reachable by hand-offs, breadth first; hubs are terminals."""
        start = self.pair(main, sub)
        if start is None:
            return []
        hubs = set(self.hubs)
        seen = {(main, sub)}
        order, frontier = [start], [start]
        for _ in range(depth):
            nxt = []
            for pair in frontier:
                if (pair.main, pair.sub) in hubs and pair is not start:
                    continue
                for target in pair.successors:
                    successor = self.pair(*target)
                    if target in seen or successor is None:
                        continue
                    seen.add(target)
                    order.append(successor)
                    nxt.append(successor)
            frontier = nxt
            if not frontier:
                break
        return order

    def entries(self) -> list[PairIntel]:
        """Handled pairs nothing hands to: the brain's entry points."""
        return [
            pair
            for pair in self
            if pair.handler is not None and not pair.prev and pair.next is not None
        ]

    def pairs_hitting_with(
        self, set_index: int, entity_species: int | None = None
    ) -> list[PairIntel]:
        """Every pair whose handler spawns an attack that hits with volume set `set_index`."""
        attack_intel = self.attacks
        if not attack_intel.present:
            return []
        return [
            pair
            for pair in self
            if pair.attack_ids
            and set_index in attack_intel.sets_for(pair.attack_ids, entity_species)
        ]


@dataclass(frozen=True)
class HostSummary:
    """One overlay at the size a host chooser needs."""

    species: int
    pairs: int
    handled: int
    timed: int
    """Pairs whose handler tests fixed clip frames."""
    budget: int
    effects: int
    opaque_mains: int
    """Mains with no sub_state jump table: not enumerable, which is not absent."""

    @property
    def free_timing(self) -> int:
        return self.pairs - self.timed

    @classmethod
    def from_species_intel(cls, species_intel: SpeciesIntel) -> HostSummary:
        """The summary of one host species' intel."""
        return cls(
            species_intel.host_species,
            len(species_intel),
            sum(pair.handler is not None for pair in species_intel),
            sum(bool(pair.tested_frames) for pair in species_intel),
            len(species_intel.budget_gated()),
            len(species_intel.pairs_with_effects()),
            sum(not main_state.get("enumerated") for main_state in species_intel.main_states),
        )
