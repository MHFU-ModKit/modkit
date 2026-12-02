# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""Round trips and malformed input for programs, containers and brain files."""

import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from mhfu import checkout
from mhfu.files import Extracted
from mhfu_ai_script import asm, brainfile, container, edit, editset, ir, lift, parse, source
from mhfu_ai_script.brainfile import BrainFileError
from mhfu_ai_script.container import Container, ContainerError
from mhfu_ai_script.disasm import SENTINEL, Scripts
from mhfu_ai_script.strategies import brain_files, containers, programs
from mhfu_ai_script.testing import PROGRAM_BASE, native
from modkit_testing.mutations import byte_mutations


def _read_or_raise(error: type[Exception], read: Callable[..., Any], *args: Any) -> None:
    """Any input either reads or raises `error`; no other exception, no hang."""
    try:
        read(*args)
    except error:
        pass


def _text(program: Any) -> str:
    return "\n".join(line.text for line in source.render(program))


@given(program=programs())
def test_source_round_trip(program: Any) -> None:
    assert parse.parse(_text(program)) == program


@given(data=st.data())
def test_malformed_source_reads_or_raises(data: st.DataObject) -> None:
    raw = _text(data.draw(programs())).encode()
    mutated = data.draw(byte_mutations(raw)).decode(errors="replace")
    _read_or_raise(parse.ParseError, parse.parse, mutated)


@given(program=programs())
def test_lift_reads_what_assemble_wrote(program: Any) -> None:
    program = native(program, pc_ids=True)
    image = asm.assemble(program).data

    def read(address: int) -> int:
        offset = address - PROGRAM_BASE
        return image[offset] if 0 <= offset < len(image) else SENTINEL

    for routine in program.routines():
        assert routine.address is not None
        assert lift.routine(read, routine.address, program.row)[0] == routine.body


@given(box=containers())
def test_container_round_trip(box: Container) -> None:
    assert Container.read(box.place(box.load)) == box


@given(box=containers())
def test_container_bytes_are_canonical(box: Container) -> None:
    raw = box.place(box.load)
    assert Container.read(raw).place(box.load) == raw


@given(data=st.data())
def test_malformed_container_reads_or_raises(data: st.DataObject) -> None:
    box = data.draw(containers())
    _read_or_raise(ContainerError, Container.read, data.draw(byte_mutations(box.place(box.load))))


@given(brain_file=brain_files())
def test_brain_file_round_trip(brain_file: brainfile.BrainFile) -> None:
    text = brainfile.dumps(brain_file)
    back = brainfile.loads(text)
    assert back == brain_file
    assert brainfile.dumps(back) == text


def _load_or_raise(raw: bytes) -> None:
    """`brainfile.load` of a file holding `raw`."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "em75.toml"
        path.write_bytes(raw)
        _read_or_raise(BrainFileError, brainfile.load, path)


@given(data=st.data())
def test_malformed_brain_file_reads_or_raises(data: st.DataObject) -> None:
    raw = brainfile.dumps(data.draw(brain_files())).encode()
    _load_or_raise(data.draw(byte_mutations(raw)))


# shipped brain files and, with the game, a real row: the same mutations of what exists

BRAINS = sorted(checkout.path("brains").glob("em*.toml"))
REAL_EM = 75


@pytest.mark.parametrize("path", BRAINS, ids=lambda path: path.stem)
@given(data=st.data())
def test_shipped_brain_file_malformed(path: Path, data: st.DataObject) -> None:
    _load_or_raise(data.draw(byte_mutations(path.read_bytes())))


def test_real_row_malformed(game: Extracted) -> None:
    program = lift.lift(Scripts(game, REAL_EM), REAL_EM)
    blobs = {
        "text": _text(program).encode(),
        "container": container.container(program, asm.assemble(program)),
    }
    readers = {
        "text": lambda raw: _read_or_raise(
            parse.ParseError, parse.parse, raw.decode(errors="replace")
        ),
        "container": lambda raw: _read_or_raise(ContainerError, Container.read, raw),
    }

    @settings(deadline=None, max_examples=100)
    @given(
        st.sampled_from(sorted(blobs)).flatmap(
            lambda kind: byte_mutations(blobs[kind]).map(lambda raw: (kind, raw))
        )
    )
    def run(case: tuple[str, bytes]) -> None:
        readers[case[0]](case[1])

    run()


def test_crlf_in_a_note_survives_a_save() -> None:
    brain_file = brainfile.new(75)
    brain_file.put(editset.EditSet(1, "ab" * 20, notes={"base_0": "a\r\nb"}))
    assert brainfile.loads(brainfile.dumps(brain_file)) == brain_file


def test_invalid_utf8_is_a_brain_file_error(tmp_path: Path) -> None:
    path = tmp_path / "em75.toml"
    path.write_bytes(b"schema = 1\n\x80")
    with pytest.raises(BrainFileError, match="UTF-8"):
        brainfile.load(path)


def test_native_keeps_a_blob_out_of_the_padding() -> None:
    body = [edit.if_("if_provoked", then=[]), edit.insn("goto_base")]
    program = ir.Program(0, PROGRAM_BASE, [ir.Routine("r0", body), ir.Blob(b"\0")])
    for node in program.nodes():
        node.id = program.fresh()
    program = native(program, pc_ids=True)
    image = asm.assemble(program).data
    routine = program.routines()[0]
    assert routine.address is not None
    read = lambda address: image[address - PROGRAM_BASE]  # noqa: E731
    assert lift.routine(read, routine.address, 0)[0] == routine.body
