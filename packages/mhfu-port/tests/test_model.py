# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import shutil
import subprocess
import sys

import numpy as np
import pytest
from mhfu_port.model import EFFECT_MODEL, MHFU, MHP3RD, Model, ModelError, effect_meshes
from mhfu_port.testing import model_pac
from mhp_formats import Pac, fu, pmo

BUNDLED = ("model", "fk", "motion", "mesh", "records", "constraints")
"""The modules a Blender extension imports: mhfu's standard-library modules (`mhfu.entries`)
but not its live chain, whose native wheels the extension cannot bundle."""
LIVE = ("ppsspp_debug", "psutil", "rabbitizer", "elftools")


def test_bundled_modules_import_without_the_live_chain():
    blocked = "".join(f"sys.modules[{module!r}] = None\n" for module in LIVE)
    imports = "".join(f"import mhfu_port.{module}\n" for module in BUNDLED)
    completed = subprocess.run(
        [sys.executable, "-c", f"import sys\n{blocked}{imports}"], capture_output=True, text=True
    )
    assert completed.returncode == 0, completed.stderr


def test_mhfu():
    model = Model.from_bytes(model_pac(), "t")
    assert model.game == MHFU and model.rig.joint_count == 3 and isinstance(model.anim, fu.Anim)
    (group,) = model.groups
    assert (group.vertex_count, group.face_count, group.material, group.texture) == (3, 1, 0, 0)
    assert np.allclose(group.positions[1], (0.0, 100.0, 50.0), atol=0.01)
    assert group.uvs is not None and np.allclose(group.uvs[1], (1.0, 0.0), atol=1e-3)
    (texture,) = model.textures
    assert (texture.width, texture.height) == (2, 2) and list(texture.rgba[4:8]) == [4, 5, 6, 7]
    walk, head = model.clips
    assert (walk.slot, walk.frames, walk.loop, walk.tracks) == (1, 10, True, 3)
    assert walk.whole_rig and walk.driven == (0, 1, 2) and walk.name == "clip_01"
    assert not head.whole_rig and head.driven == (2,) and "are partial" in model.notes[0]
    rot, loc = model.curves(1).pose(10.0)
    assert np.allclose(model.rig.world(rot, loc)[2, :3, 3], (50.0, 100.0, 0.0), atol=0.05)
    assert model.group_range(0) == (0, 3) and len(model.merged.positions) == model.vertex_count == 3


def test_names():
    model = Model.from_bytes(model_pac(), "t")
    model.rename({1: ["walk", "amble"]})
    assert (
        model.clip("walk") is model.clip(1) is model.clip("amble") and model.clip(1).name == "amble"
    )
    model.rename({})
    with pytest.raises(KeyError):
        model.clip("walk")


def test_refused():
    with pytest.raises(ModelError, match="not a model PAC"):
        Model.from_bytes(b"\0" * 32, "x")
    with pytest.raises(ModelError, match="no skeleton"):
        Model.from_bytes(Pac([b"abc" * 8]).to_bytes(), "x")
    with pytest.raises(ModelError, match="the skeleton is entry 1"):
        Model.from_bytes(model_pac(skeleton_at=1), "x")


def test_effect_meshes():
    model = pmo.Pmo([pmo.Mesh(), pmo.Mesh()], [pmo.Material()], (1.0, 1.0, 1.0), 1.0).to_bytes()
    assert effect_meshes(Pac([b""] * EFFECT_MODEL + [model])) == 2
    assert effect_meshes(Pac([b""] * 7)) == effect_meshes(Pac([b"abc"])) == 0


def test_from_path(tmp_path):
    path = tmp_path / "file_09999.bin"
    path.write_bytes(model_pac())
    model = Model.from_path(path)
    assert (model.name, model.path, model.pac) == ("file_09999", path, path.read_bytes())


def test_donor(mhp3rd_data, tmp_path):
    """The moveset is the emNNN file after the model PAC, or the one named."""
    model = Model.from_path(mhp3rd_data / "file_05248.bin")
    assert (
        model.game == MHP3RD
        and model.anim is None
        and model.record_to_bone
        and len(model.clips) > 40
    )
    assert not model.notes, model.notes
    renamed = tmp_path / "brute.pac"
    shutil.copy(mhp3rd_data / "file_05248.bin", renamed)
    with pytest.raises(ModelError, match="companion file"):
        Model.from_path(renamed)
    still = Model.from_path(renamed, geometry=mhp3rd_data / "file_05249.bin")
    assert not still.clips and len(still.groups) == len(model.groups)
    assert [note.split(":")[0] for note in still.notes] == [
        "brute.pac is not a file_NNNNN name",
        "no MHP3rd moveset was loaded",
    ]
    named = Model.from_path(renamed, mhp3rd_data / "file_05249.bin", mhp3rd_data / "file_05250.bin")
    assert [clip.frames for clip in named.clips] == [clip.frames for clip in model.clips]
    assert named.record_to_bone == model.record_to_bone and not named.notes
    assert model.pac is not None
    again = Model.from_bytes(model.pac, model.name, model.geometry, model.moveset)
    assert again.record_to_bone == model.record_to_bone and len(again.clips) == len(model.clips)
