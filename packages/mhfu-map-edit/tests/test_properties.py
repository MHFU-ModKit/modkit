# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Save and load of map documents, and malformed input to the loader."""

import tempfile
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from mhfu.points import PointError
from mhfu_map_edit.document import MANIFEST, DocumentError, MapDocument
from mhfu_map_edit.strategies import documents
from modkit_testing.mutations import byte_mutations

SCHEMA_CORPUS = sorted((Path(__file__).parent / "schema").glob("*/map.toml"))


def _content(doc: MapDocument) -> tuple[Any, ...]:
    """What a save keeps: the manifest table, each stage with its list, and the points."""
    stages = [(entry.number, entry.ops_file, entry.ops) for entry in doc.stages]
    return doc.name, doc.row, doc.description, doc.extra, stages, doc.points


@given(doc=documents())
def test_save_then_load_round_trip(doc: MapDocument) -> None:
    with tempfile.TemporaryDirectory() as folder:
        doc.save(Path(folder))
        back = MapDocument.load(Path(folder))
    assert _content(back) == _content(doc)
    assert back.shared_lists() == doc.shared_lists()
    assert all(
        (first.ops is second.ops) == (first.ops_file == second.ops_file)
        for first in back.stages
        for second in back.stages
    )


@given(doc=documents())
def test_saved_document_is_canonical(doc: MapDocument) -> None:
    with tempfile.TemporaryDirectory() as folder:
        first = doc.save(Path(folder)).read_bytes()
        MapDocument.load(Path(folder)).save(Path(folder))
        assert (Path(folder) / MANIFEST).read_bytes() == first


def _load_or_raise(folder: Path, manifest: bytes) -> None:
    (folder / MANIFEST).write_bytes(manifest)
    try:
        MapDocument.load(folder)
    except (DocumentError, PointError):
        pass


@given(data=st.data())
def test_malformed_manifest_loads_or_raises(data: st.DataObject) -> None:
    with tempfile.TemporaryDirectory() as folder:
        saved = data.draw(documents()).save(Path(folder)).read_bytes()
        _load_or_raise(Path(folder), data.draw(byte_mutations(saved)))


@pytest.mark.parametrize("path", SCHEMA_CORPUS, ids=lambda path: path.parent.name)
@given(data=st.data())
def test_corpus_manifest_malformed(path: Path, data: st.DataObject) -> None:
    with tempfile.TemporaryDirectory() as folder:
        for sibling in path.parent.iterdir():
            (Path(folder) / sibling.name).write_bytes(sibling.read_bytes())
        _load_or_raise(Path(folder), data.draw(byte_mutations(path.read_bytes())))


def test_invalid_utf8_is_a_document_error(tmp_path: Path) -> None:
    (tmp_path / MANIFEST).write_bytes(b"[map]\n\x80")
    with pytest.raises(DocumentError, match="utf-8"):
        MapDocument.load(tmp_path)
