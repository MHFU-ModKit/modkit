# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
from collections.abc import Callable
from typing import Any

import numpy as np
from mhfu.em.intel import AttackSet, HitSphere
from mhfu_port.manifest import Hitbox, Hurtbox
from mhfu_studio.monster.core.scene import Scene
from mhfu_studio.monster.render.hitboxes import (
    PART_COLORS,
    Volume,
    attack_volumes,
    capsule_surface,
    group_color,
    set_color,
    sphere_surface,
    volumes,
)

Lit = Callable[[Any, Any], int]


def test_surfaces_lie_on_the_radius() -> None:
    sphere = sphere_surface((10.0, -5.0, 2.0), 100.0)
    assert len(sphere) % 3 == 0 and np.allclose(
        np.linalg.norm(sphere - (10.0, -5.0, 2.0), axis=1), 100.0
    )
    start, end = np.zeros(3), np.array([30.0, 0.0, 300.0])
    capsule = capsule_surface(start, end, 50.0)
    fraction = np.clip(
        ((capsule - start) @ (end - start)) / float((end - start) @ (end - start)), 0.0, 1.0
    )
    assert np.allclose(
        np.linalg.norm(capsule - (start + fraction[:, None] * (end - start)), axis=1), 50.0
    )
    tri = fraction.reshape(-1, 3)
    assert ((tri.min(axis=1) < 0.05) & (tri.max(axis=1) > 0.95)).any(), "no tube"
    assert len(capsule_surface((1, 2, 3), (1, 2, 3), 10.0)) == len(sphere_surface((1, 2, 3), 10.0))


def test_adapters_group_by_set_and_part() -> None:
    volume_list = volumes(
        [
            Hitbox(bone=10, radius=150.0, set=2),
            Hitbox(bone=127, radius=300.0, set=5),
            Hitbox(bone=125, radius=0.0, set=2, shape="capsule", far=[0.0, 0.0, 0.0]),
            Hurtbox(bone=3, radius=1.0, part=6, hitzone_row=5),
            Hurtbox(bone=3, radius=1.0, part=9, shape="capsule", far=[1.0, 2.0, 3.0]),
        ]
    )
    assert [volume.group for volume in volume_list] == [2, 5, 2, 6, 1]
    assert [volume.part for volume in volume_list] == [0, 0, 0, 6, 1]
    assert (
        volume_list[1].is_node_space
        and volume_list[1].is_marker
        and not volume_list[2].is_node_space
    )
    assert volume_list[4].far == (1.0, 2.0, 3.0) and volume_list[3].far is None
    host = attack_volumes(
        [
            AttackSet(2, 0, (HitSphere(10, 0, 0, 150.0), HitSphere(18, 0, 0, 150.0))),
            AttackSet(11, 0, (HitSphere(35, 0, 0, 300.0),)),
        ]
    )
    assert [(volume.bone, volume.group) for volume in host] == [(10, 2), (18, 2), (35, 11)]
    assert volumes([HitSphere(4, 9, 2, 5.0)])[0].group == 1
    cols = [set_color(group) for group in range(56)]
    for index in range(56):
        for neighbour in range(index + 1, min(56, index + 4)):
            assert max(abs(x - y) for x, y in zip(cols[index], cols[neighbour], strict=True)) > 0.08
    assert group_color(9, "part") == group_color(1, "part")
    assert group_color(9, "set") != group_color(1, "set")


def test_part_0_has_a_colour() -> None:
    head = PART_COLORS[0]
    assert max(head) - min(head) > 0.3, "part 0 is the head, not a grey nobody"
    assert len(set(PART_COLORS)) == len(PART_COLORS)
    assert volumes([Hurtbox(bone=35, radius=230.0, part=0)])[0].group == 0


def test_hurtboxes_ride_the_pose(viewport: Any, rig: Scene, lit: Lit) -> None:
    monster_viewport = viewport
    monster_viewport.set_scene(rig)
    vols = [
        Volume(2, 97.0, 1, 2, (0.0, -30.0, 30.0), group=1),
        Volume(3, 65.0, 4, 5, (35.0, 0.0, 0.0), (0.0, 0.0, 180.0), group=4),
        Volume(rig.rig.joint_count + 5, 50.0, 7, group=7),
    ]

    def count() -> int:
        monster_viewport.draw()
        return lit(monster_viewport.target.read(), monster_viewport.background)

    monster_viewport.show_mesh = monster_viewport.show_skeleton = monster_viewport.show_ground = (
        False
    )
    assert count() == 0
    overlay = monster_viewport.set_hitboxes(vols)
    assert overlay is not None and monster_viewport.show_hitboxes
    assert len(overlay.orphans) == 1 and len(overlay.shown()) == 2 and count() > 0
    monster_viewport.set_pose(rig.clip(1), 0.0)
    before = overlay.world_centres().copy()
    monster_viewport.set_pose(rig.clip(1), 20.0)
    after = overlay.world_centres()
    assert not np.allclose(before, after)
    third_joint = monster_viewport.skeleton.positions[3]
    monster_viewport.set_pose(rig.clip(1), 0.0)
    j3_0 = monster_viewport.skeleton.positions[3]
    assert not np.allclose(after[1] - third_joint, before[1] - j3_0, atol=1e-6), "rotation ignored"

    overlay.set_visible([1])
    assert [volume.part for volume in overlay.shown()] == [1]
    one = count()
    overlay.set_visible(None)
    assert count() > one
    overlay.set_visible([1])
    outline = count()
    overlay.set_selected_group(1)
    filled = count()
    assert overlay.filled > 0 and filled > outline
    overlay.set_visible([4])
    dimmed = count()
    overlay.set_selected_group(None)
    assert count() > dimmed
    overlay.set_visible(None)
    overlay.set_selected_volume(1)
    count()
    assert overlay.filled > 0
    overlay.set_selected_volume(9)
    assert overlay.selected_volume is None

    overlay.set_selected_group(1)
    monster_viewport.set_reference_hitboxes(vols[:2])
    assert monster_viewport.reference is None
    ref = monster_viewport.set_reference(rig)
    assert ref.hitboxes is not None and ref.hitboxes.selected_group == 1
    shown = len(ref.hitboxes.shown())
    with_ref = count()
    monster_viewport.set_reference_hitboxes(None)
    assert monster_viewport.reference.hitboxes is None and with_ref > count()
    monster_viewport.clear_reference()
    monster_viewport.set_reference(rig)
    monster_viewport.set_reference_hitboxes(vols[:2])
    assert monster_viewport.reference.hitboxes.selected_group == 1
    assert len(monster_viewport.reference.hitboxes.shown()) == shown
    monster_viewport.clear_hitboxes()
    assert (
        monster_viewport.hitboxes is None
        and not monster_viewport.show_hitboxes
        and monster_viewport.reference.hitboxes is None
    )
    assert count() == 0


def test_attack_volumes_by_set(viewport: Any, rig: Scene, lit: Lit) -> None:
    monster_viewport = viewport
    monster_viewport.set_scene(rig)
    bone_count = rig.rig.joint_count
    vols = volumes(
        [
            Hitbox(bone=3, radius=150.0, set=2),
            Hitbox(bone=4, radius=120.0, set=2, shape="capsule", far=[0.0, 0.0, -200.0]),
            Hitbox(bone=6, radius=200.0, set=3),
            Hitbox(bone=127, radius=250.0, set=4),
            Hitbox(bone=125, radius=0.0, set=2, shape="capsule", far=[0.0, 0.0, 0.0]),
            Hitbox(bone=bone_count + 3, radius=50.0, set=2),
        ]
    )

    def count() -> int:
        monster_viewport.draw()
        return lit(monster_viewport.target.read(), monster_viewport.background)

    monster_viewport.show_mesh = monster_viewport.show_skeleton = monster_viewport.show_ground = (
        False
    )
    overlay = monster_viewport.set_attacks(vols)
    assert (
        overlay is not None
        and overlay.palette == "set"
        and monster_viewport.show_attacks
        and not monster_viewport.show_hitboxes
    )
    assert [volume.bone for volume in overlay.orphans] == [bone_count + 3]
    assert [volume.bone for volume in overlay.shown()] == [3, 4, 6, 127] and overlay.groups() == [
        2,
        3,
        4,
    ]
    centres = overlay.world_centres()
    assert np.allclose(centres[3], 0.0)
    everything = count()
    monster_viewport.set_pose(rig.clip(1), 0.0)
    centres_again = overlay.world_centres()
    assert np.allclose(centres_again[3], 0.0) and not np.allclose(centres[0], centres_again[0])
    overlay.set_visible([3])
    assert [volume.group for volume in overlay.shown()] == [3] and count() < everything
    overlay.set_visible(None)
    overlay.set_selected_group(2)
    monster_viewport.set_hitboxes(volumes([Hurtbox(bone=2, radius=90.0, part=1)]))
    both = count()
    monster_viewport.show_attacks = False
    assert count() < both
    monster_viewport.show_attacks = True
    monster_viewport.set_reference_attacks(vols[:3])
    ref = monster_viewport.set_reference(rig)
    assert ref.attacks is not None and ref.attacks.selected_group == 2
    monster_viewport.clear_attacks()
    assert monster_viewport.attacks is None and monster_viewport.reference.attacks is None
    monster_viewport.show_hitboxes = False
    monster_viewport.clear_reference()
    assert count() == 0
