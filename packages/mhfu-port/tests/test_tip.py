# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The tail tip of the shipped ports: mesh record 1, its map, and the weld the map makes."""

import numpy as np
import pytest
from mhfu import checkout
from mhfu_port import build, fk, manifest, motion, verify
from mhfu_port.build import Built

PORTS = checkout.ports()
WANT = {  # the map, the tip's first group, its cut face's group, seam vertices
    "zinogre": (((46, 42), (47, 42), (48, 43), (49, 44), (50, 45)), 175, 180, 33),
    "brute_tigrex": (((44, 42), (45, 42), (46, 43)), 86, 87, 18),
}
NATIVE_REACH = 408.0
"""Units the native Tigrex's tip reaches from its chain's root: where its dropped tail lies."""


@pytest.fixture(scope="module", params=sorted(WANT))
def port(request: pytest.FixtureRequest, data: object) -> tuple[str, Built, verify.Port]:
    built = build.build(manifest.load(PORTS / f"{request.param}.toml"), data)  # type: ignore[arg-type]
    return request.param, built, verify.Port(built.pac)


def _skin(ported: verify.Port, groups: range) -> fk.Skin:
    pos = [position for group in groups for position in ported.model.positions(group)]
    return fk.Skin(
        pos,
        [influence for group in groups for influence in ported.model.influences(group)],
        ported.rig.joint_count,
    )


def test_mesh_one(port):
    name, built, ported = port
    pairs, first, cut, _ = WANT[name]
    assert built.rig.tip is not None and built.rig.tip.pairs == pairs
    body, tip = ported.model.meshes
    assert len(body.groups) == first and len(ported.model.groups()) == cut + 1
    assert [group.material for group in tip.groups][-1] == 1
    assert not set(tip.materials) & set(body.materials)


def test_weld(port):
    """Every chain joint posed as its carrier welds the tip's seam onto the stump within 0.1 u,
    at bind and through the idle; unattached it lies hundreds of units away."""
    name, built, ported = port
    assert built.rig.tip is not None
    group_count = len(ported.model.meshes[0].groups)
    body, tip = (
        _skin(ported, range(group_count)),
        _skin(ported, range(group_count, len(ported.model.groups()))),
    )
    deformed = tip.apply(ported.rig.deform(fk.attach(ported.rig.bind_world, built.rig.tip.pairs)))
    gap = np.linalg.norm(deformed[:, None] - body.positions[None], axis=-1)
    seam = np.flatnonzero(gap.min(axis=1) < 0.5)
    partner = gap.argmin(axis=1)[seam]
    assert len(seam) == WANT[name][3]
    idle = ported.clip(1)
    assert idle is not None
    for frame in np.linspace(0, motion.frames(idle), 9):
        world = ported.rig.world(*fk.Curves(idle, ported.rig).pose(frame))
        stump = body.apply(ported.rig.deform(world))[partner]
        welded = tip.apply(ported.rig.deform(fk.attach(world, built.rig.tip.pairs)))[seam]
        assert np.linalg.norm(welded - stump, axis=1).max() < 0.1
        loose = tip.apply(ported.rig.deform(world))[seam]
        assert np.linalg.norm(loose - stump, axis=1).max() > 400


def test_drop_lies_at_its_root(port):
    """The dropped tail draws the chain from its root's bind: the tip lies about it, as close as
    the native's (`M·v`; the root sits at the origin, so `M·T(-bind_root)·v` reads the same)."""
    _, built, ported = port
    assert built.rig.tip is not None
    group_count = len(ported.model.meshes[0].groups)
    tip = _skin(ported, range(group_count, len(ported.model.groups())))
    root = ported.rig.bind_joints[built.rig.tip.pairs[0][0]]
    assert np.linalg.norm(root) < 1e-3
    assert np.linalg.norm(tip.positions - root, axis=1).max() < NATIVE_REACH
