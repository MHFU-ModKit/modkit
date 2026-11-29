# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu_port import manifest
from mhfu_port.manifest import Clip, Hurtbox, ManifestError
from mhfu_studio.monster.document import PortDocument


def test_edit_undo_redo(doc):
    document = doc()
    assert not document.dirty and not document.can_undo()
    document.edit(lambda port_manifest: port_manifest.clips.__setitem__("idle", Clip(1)))
    assert document.dirty and "idle" in document.manifest.clips
    document.undo()
    assert not document.dirty and "idle" not in document.manifest.clips
    document.redo()
    assert document.dirty and document.manifest.clips["idle"].slot == 1


def test_refused_edit(doc):
    document = doc()
    with pytest.raises(ManifestError, match="part 9"):
        document.edit(
            lambda port_manifest: port_manifest.hurtboxes.append(Hurtbox(1, 10.0, part=9))
        )
    assert not document.dirty and not document.manifest.hurtboxes


def test_save_and_revert(doc):
    document = doc()
    document.edit(lambda port_manifest: port_manifest.clips.__setitem__("idle", Clip(1, 120, True)))
    path = document.save()
    assert not document.dirty and manifest.load(path).clips["idle"].frames == 120
    assert document.saved_manifest.clips["idle"].frames == 120
    document.edit(lambda port_manifest: port_manifest.clips.pop("idle"))
    document.revert()
    assert not document.dirty and "idle" in document.manifest.clips
    document.undo()
    assert document.dirty and "idle" not in document.manifest.clips


def test_no_path(make):
    document = PortDocument(make())
    with pytest.raises(ManifestError, match="no path"):
        document.save()


def test_findings(doc):
    document = doc('\n[clips.idle]\nslot = 1\n\n[moves.m]\nmain = 0\nsub = 1\nclip = "idle"\n')
    codes = {finding.code for finding in document.findings()}
    assert {"PAC_ABSENT", "INTEL_ABSENT"} <= codes
