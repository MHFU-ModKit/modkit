# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Round trips and malformed input for manifests and MHP3rd AI scripts."""

import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from mhfu import checkout
from mhfu.files import Extracted
from mhfu_port import fixtures, manifest
from mhfu_port.brain import p3
from mhfu_port.manifest import Manifest, ManifestError
from mhfu_port.strategies import manifests, p3_brains, p3_routines
from modkit_testing.mutations import byte_mutations

p3rd = fixtures.p3rd


def _unlocated(nodes: list[Any]) -> list[Any]:
    """The tree without the addresses a decode gives it."""
    out = []
    for node in nodes:
        if isinstance(node, p3.Block):
            arms = [replace(arm, pc=None, body=_unlocated(arm.body)) for arm in node.arms]
            node = replace(node, pc=None, close=None, head=_unlocated(node.head), arms=arms)
        else:
            node = replace(node, pc=None)
        out.append(node)
    return out


@given(model=manifests())
def test_manifest_round_trip(model: Manifest) -> None:
    manifest.check(model)
    text = manifest.dumps(model)
    back = manifest.loads(text)
    assert back == model
    assert manifest.dumps(back) == text


def _load_or_raise(raw: bytes) -> None:
    """`manifest.load` of a file holding `raw`."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "port.toml"
        path.write_bytes(raw)
        try:
            manifest.load(path)
        except ManifestError:
            pass


@given(data=st.data())
def test_malformed_manifest_reads_or_raises(data: st.DataObject) -> None:
    raw = manifest.dumps(data.draw(manifests())).encode()
    _load_or_raise(data.draw(byte_mutations(raw)))


@given(routine=p3_routines())
def test_p3_routine_round_trip(routine: p3.Routine) -> None:
    back = p3.decode(p3.encode(routine), routine.address, routine.name)
    assert not back.problems
    assert _unlocated(back.body) == routine.body


@given(routine=p3_routines())
def test_p3_bytes_are_canonical(routine: p3.Routine) -> None:
    raw = p3.encode(routine)
    assert p3.encode(p3.decode(raw)) == raw


@given(data=st.data())
def test_p3_malformed_decodes(data: st.DataObject) -> None:
    raw = p3.encode(data.draw(p3_routines()))
    p3.decode(data.draw(byte_mutations(raw)))


@given(brain=p3_brains())
def test_p3_brain_routines_round_trip(brain: p3.Brain) -> None:
    for name, routine in brain.routines.items():
        back = p3.decode(p3.encode(routine), routine.address, name)
        assert _unlocated(back.body) == routine.body


# shipped manifests and, with the game, real routines: the same mutations of what exists

PORTS = sorted(checkout.ports().rglob("*.toml"))
SAMPLE_IDS = (23, 40, 62)


@pytest.mark.parametrize("path", PORTS, ids=lambda path: path.stem)
def test_shipped_manifest_round_trip(path: Path) -> None:
    model = manifest.load(path)
    manifest.check(model)
    assert manifest.loads(manifest.dumps(model)) == model


@pytest.mark.parametrize("path", PORTS, ids=lambda path: path.stem)
@given(data=st.data())
def test_shipped_manifest_malformed(path: Path, data: st.DataObject) -> None:
    _load_or_raise(data.draw(byte_mutations(path.read_bytes())))


def test_real_scripts_malformed(p3rd: Extracted) -> None:
    blobs = [
        p3.encode(routine)
        for ident in SAMPLE_IDS
        for routine in p3.lift(p3rd, ident).routines.values()
        if routine.ends and not routine.problems
    ]
    assert blobs

    @settings(deadline=None, max_examples=200)
    @given(st.sampled_from(blobs).flatmap(byte_mutations))
    def run(mutated: bytes) -> None:
        p3.decode(mutated)

    run()


def test_invalid_utf8_is_a_manifest_error(tmp_path: Path) -> None:
    path = tmp_path / "port.toml"
    path.write_bytes(b"[port]\n\x80")
    with pytest.raises(ManifestError, match="UTF-8"):
        manifest.load(path)
