# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`mhfu brain` against a fake PPSSPP that holds em75's native script region."""

from types import SimpleNamespace

import mhfu_ai_script as script
import pytest
from mhfu import addresses
from mhfu import inject as sticks
from mhfu.cli import main
from mhfu.testing import words_text
from mhfu.views import layout
from mhfu.writes import Plan, Pushed
from mhfu_ai_script import brainfile, build, container
from mhfu_ai_script.editset import EditSet, set_args
from mhfu_ai_script.testing import ENTITY_BASE, FAKE_BASE, FAKE_SIZE, PUSH_ADDRESS
from mhfu_live import Launcher, Session, script_push
from mhfu_live.cli import brain
from ppsspp_debug.testing import ThreadedFake

ROW = 75
ROW_AT = int(addresses.SCRIPT_HEADERS) + ROW * int(addresses.SPECIES.stride)


@pytest.fixture(autouse=True)
def no_stick_env(monkeypatch, no_launcher_env):
    monkeypatch.delenv(sticks.MEMSTICK_ENV, raising=False)


@pytest.fixture
def emu(monkeypatch):
    emulator = ThreadedFake(base=FAKE_BASE, size=FAKE_SIZE)
    launched = []

    def launch(launcher, **kwargs):
        launched.append((launcher, kwargs))
        return Session.attach(emulator.fake.port, timeout=5)

    monkeypatch.setattr(Session, "launch", launch)
    emulator.launched = launched
    yield emulator
    emulator.close()


@pytest.fixture(scope="module")
def em75(game):
    scripts = script.Scripts(game, ROW)
    prog = script.lift.lift(scripts, ROW)
    [header] = prog.headers()
    pcs = sorted(
        insn.pc
        for routine in scripts.listing(header.address).routines.values()
        for insn in routine.insns
    )
    return scripts, prog, header.address, pcs


def play(emu, em75, *, words=True, monster=True):
    """The game in a quest: em75's native region, the row's header words, a Tigrex running it."""
    scripts, prog, address, pcs = em75
    emu.put(prog.base, scripts.ovl.read(prog.base, prog.end - prog.base))
    if words:
        emu.put(ROW_AT, words_text([address] * 17))
    if monster:
        raw = bytearray(0x800)
        for field, values in (
            (addresses.ENTITY.SPECIES, (ROW,)),
            (addresses.ENTITY.SCRIPT_HEADER, (address,)),
            (addresses.ENTITY.SCRIPT_PCS, tuple(pcs[:4])),
            (addresses.ENTITY.SCRIPT_CONTEXT, (0x00,)),
        ):
            layout(field.type).pack_into(raw, field, *values)
        emu.put(ENTITY_BASE, bytes(raw))
        emu.put(int(addresses.ENTITY_REGISTRY), words_text([0, ENTITY_BASE]))


def test_push_status_restore(emu, em75, game, capsys):
    play(emu, em75)
    data = ["--data", str(game.root), "--lane", "1"]
    assert main(["brain", "status", "--lane", "1"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "SCRIPT_PUSH: nothing pushed"
    assert out[1].startswith(
        f"slot  1  species  {ROW}  0x{ENTITY_BASE:08X}  native  context 0x00 pc 0x"
    )

    ticking = emu.trip(addresses.SCRIPT_TICK)
    assert main(["brain", "push", "75", *data]) == 0
    ticking.join()
    out = capsys.readouterr().out
    assert "stopped at SCRIPT_TICK" in out and "read back matches" in out
    assert f"entity 0x{ENTITY_BASE:08X} rebased" in out
    assert not emu.fake.stepping and not emu.fake.breakpoints

    assert main(["brain", "status", "--lane", "1"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert (
        out[0].startswith(f"SCRIPT_PUSH: row {ROW} id ")
        and f"image at 0x{PUSH_ADDRESS + 0x40:08X}" in out[0]
    )
    assert out[1] == f"row {ROW} runs it on map types 0-16"
    assert "  pushed  " in out[2]

    ticking = emu.trip(addresses.SCRIPT_TICK)
    assert main(["brain", "restore", "75", "--lane", "1"]) == 0
    ticking.join()
    assert "read back matches" in capsys.readouterr().out
    assert main(["brain", "status", "--lane", "1"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "SCRIPT_PUSH: nothing pushed" and "  native  " in out[1]
    assert {launcher for launcher, _ in emu.launched} == {Launcher(lane=1)}
    assert all(launch_kwargs == {"stop_on_exit": False} for _, launch_kwargs in emu.launched)


def _reports(level, code, out):
    return any(line.startswith(f"{level} ") and f"[{code}]" in line for line in out.splitlines())


def edited_text(prog, old, new):
    """em75's source with the first line reading `old` (stripped) changed to `new`."""
    lines = [line.text for line in script.source.render(prog)]
    line_index = next(line_index for line_index, text in enumerate(lines) if text.strip() == old)
    lines[line_index] = lines[line_index].replace(old, new)
    return "\n".join(lines) + "\n"


def test_push_an_edited_file(emu, em75, game, tmp_path, capsys):
    play(emu, em75)
    path = tmp_path / "em75.txt"
    path.write_text(edited_text(em75[1], "enter 0 1 0", "enter 3 0 0"))
    ticking = emu.trip(addresses.SCRIPT_TICK)
    assert main(["brain", "push", "75", str(path), "--data", str(game.root), "--lane", "1"]) == 0
    ticking.join()
    assert "read back matches" in capsys.readouterr().out
    assert emu.get(PUSH_ADDRESS, 4) == b"MHAI"


def test_an_edited_file_with_an_error_is_not_pushed(emu, em75, game, tmp_path, capsys):
    play(emu, em75)
    path = tmp_path / "em75.txt"
    path.write_text(edited_text(em75[1], "branch 8", "branch 9"))  # the weights add up to 33
    assert main(["brain", "push", "75", str(path), "--data", str(game.root), "--lane", "1"]) == 1
    assert _reports("error", "RANDOM_WEIGHTS", capsys.readouterr().out)
    assert emu.get(PUSH_ADDRESS, 16) == bytes(16) and not emu.launched


def test_push_onto_a_ports_number(emu, em75, game, capsys):
    """The number's row holds the family's words; its monster runs them."""
    play(emu, em75)
    _, _, address, _ = em75
    own_row = ROW_AT + (addresses.OWN_SPECIES - ROW) * addresses.SPECIES.stride
    emu.put(own_row, words_text([address] * 17))
    species = addresses.ENTITY.SPECIES
    emu.put(ENTITY_BASE + species, bytes([addresses.OWN_SPECIES]))
    ticking = emu.trip(addresses.SCRIPT_TICK)
    argv = ["brain", "push", "75", "--port", "--data", str(game.root), "--lane", "1"]
    assert main(argv) == 0
    ticking.join()
    out = capsys.readouterr().out
    assert f"entity 0x{ENTITY_BASE:08X} rebased" in out and "read back matches" in out
    assert emu.get(own_row, 68) != words_text([address] * 17)
    assert emu.get(ROW_AT, 68) == words_text([address] * 17), "the Tigrex's row stays"


@pytest.mark.parametrize("first", ["species", "port"])
def test_the_container_is_not_taken_from_under_the_other_row(emu, em75, game, capsys, first):
    """Both rows run the family's words; whichever was pushed keeps the container until its own
    restore."""
    play(emu, em75)
    _, _, address, _ = em75
    own_row = ROW_AT + (addresses.OWN_SPECIES - ROW) * addresses.SPECIES.stride
    emu.put(own_row, words_text([address] * 17))
    data = ["--data", str(game.root), "--lane", "1"]
    flags = {"species": [], "port": ["--port"]}
    held, other = flags.pop(first), *flags.values()
    lane = ["--lane", "1", "--timeout", "0.2"]
    assert main(["brain", "push", "75", *held, *data, "--timeout", "0.2"]) == 0
    before = emu.get(ROW_AT, 68), emu.get(own_row, 68), emu.get(PUSH_ADDRESS, 64)
    capsys.readouterr()
    for argv in (["push", "75", *other, *data], ["restore", "75", *other, *lane]):
        assert main(["brain", *argv]) == 1
        flag = "".join(f" {one}" for one in held)
        assert f"restore it first (mhfu brain restore {ROW}{flag})" in capsys.readouterr().err
    assert (emu.get(ROW_AT, 68), emu.get(own_row, 68), emu.get(PUSH_ADDRESS, 64)) == before
    assert main(["brain", "restore", "75", *held, *lane]) == 0
    assert emu.get(ROW_AT, 68) == words_text([address] * 17) == emu.get(own_row, 68)
    assert emu.get(PUSH_ADDRESS, 4) == bytes(4)


def test_port_is_refused_for_a_row_without_a_number(emu, em75, game, capsys):
    argv = ["brain", "restore", "1", "--port", "--lane", "1"]
    assert main(argv) == 1
    assert "only a port on row 75 has a number of its own" in capsys.readouterr().err


def test_push_a_sibling_row(emu, em75, game, capsys):
    play(emu, em75, monster=False)
    argv = ["brain", "push", "75", "--row", "76", "--data", str(game.root), "--lane", "1"]
    assert main(argv) == 1
    assert "none of row 76's header words" in capsys.readouterr().err


def test_push_outside_a_quest(emu, em75, game, capsys):
    play(emu, em75, words=False, monster=False)
    assert main(["brain", "push", "75", "--data", str(game.root)]) == 1
    assert "mhfu brain: none of row 75's header words" in capsys.readouterr().err
    assert emu.get(PUSH_ADDRESS, 16) == bytes(16)


def test_restore_without_a_push(emu, em75, capsys):
    play(emu, em75)
    assert main(["brain", "restore", "75", "--timeout", "0.2"]) == 1
    assert "mhfu brain: nothing is pushed" in capsys.readouterr().err


def test_a_failed_read_back_is_a_failed_command(emu, em75, game, monkeypatch, capsys):
    play(emu, em75, monster=False)
    monkeypatch.setattr(
        script_push, "push", lambda *_, **_kwargs: Pushed(Plan(()), 0.0, ["row 75 headers"])
    )
    assert main(["brain", "push", "75", "--data", str(game.root)]) == 1
    assert "read back DIFFERS at row 75 headers" in capsys.readouterr().out


def stick_of(em75):
    """em75's stick container, built from the lift directly."""
    _, prog, _, _ = em75
    return container.container(prog, script.asm.assemble(prog), 0, origin=False)


def test_build_a_stick_container(em75, game, tmp_path, capsys):
    out = tmp_path / "row.mhai"
    assert main(["brain", "build", "75", "--data", str(game.root), "-o", str(out)]) == 0
    assert out.read_bytes() == stick_of(em75)
    head = container.Head.parse(out.read_bytes())
    assert (
        capsys.readouterr().out == f"{out}: row 75 id {head.id:08X}, {len(stick_of(em75))} bytes\n"
    )
    assert (head.row, head.load) == (75, 0)


def test_build_an_edited_file(em75, game, tmp_path):
    path, out = tmp_path / "em75.txt", tmp_path / "row.mhai"
    path.write_text(edited_text(em75[1], "enter 0 1 0", "enter 3 0 0"))
    assert main(["brain", "build", "75", str(path), "--data", str(game.root), "-o", str(out)]) == 0
    built = container.Container.read(out.read_bytes())
    assert built.head.id != container.Container.read(stick_of(em75)).head.id


def test_an_edited_file_with_an_error_is_not_built(em75, game, tmp_path, capsys):
    path, out = tmp_path / "em75.txt", tmp_path / "row.mhai"
    path.write_text(edited_text(em75[1], "branch 8", "branch 9"))
    assert main(["brain", "build", "75", str(path), "--data", str(game.root), "-o", str(out)]) == 1
    assert _reports("error", "RANDOM_WEIGHTS", capsys.readouterr().out) and not out.exists()


@pytest.fixture
def psp(tmp_path):
    """A memory stick's PSP folder with the framework's mods directory."""
    root = tmp_path / "PSP"
    (root / sticks.MODS_SUBDIR).mkdir(parents=True)
    return root


def test_deploy_to_a_stick(em75, game, psp, capsys):
    argv = ["brain", "deploy", "75", "--data", str(game.root), "--stick", str(psp)]
    assert main(argv) == 0
    brain = psp / sticks.BRAIN_SUBDIR / sticks.brain_filename(75)
    mod = psp / sticks.MODS_SUBDIR / sticks.brain_module(75)
    assert brain.read_bytes() == stick_of(em75)
    assert sticks.brain_path(75) in mod.read_text()
    assert capsys.readouterr().out == f"wrote {brain}\nwrote {mod}\n"


def test_deploy_to_a_lanes_stick(em75, game, psp, monkeypatch):
    monkeypatch.setattr(
        brain, "Lane", lambda number: SimpleNamespace(stick=psp if number == 4 else None)
    )
    assert main(["brain", "deploy", "75", "--data", str(game.root), "--lane", "4"]) == 0
    assert (psp / sticks.BRAIN_SUBDIR / sticks.brain_filename(75)).read_bytes() == stick_of(em75)


def test_deploy_a_sibling_row(game, psp):
    argv = ["brain", "deploy", "75", "--row", "76", "--data", str(game.root), "--stick", str(psp)]
    assert main(argv) == 0
    assert (
        container.Head.parse(
            (psp / sticks.BRAIN_SUBDIR / sticks.brain_filename(76)).read_bytes()
        ).row
        == 76
    )


def test_deploy_without_the_framework(game, tmp_path, capsys):
    root = tmp_path / "PSP"
    root.mkdir()
    argv = ["brain", "deploy", "75", "--data", str(game.root), "--stick", str(root)]
    assert main(argv) == 1
    assert "mhfu brain: no framework mods directory" in capsys.readouterr().err
    assert list(root.iterdir()) == []


def test_an_edited_file_with_an_error_is_not_deployed(em75, game, psp, tmp_path):
    path = tmp_path / "em75.txt"
    path.write_text(edited_text(em75[1], "branch 8", "branch 9"))
    argv = ["brain", "deploy", "75", str(path), "--data", str(game.root), "--stick", str(psp)]
    assert main(argv) == 1
    assert not (psp / sticks.BRAIN_SUBDIR).exists()


def test_no_game(monkeypatch, capsys):
    def launch(launcher, **kwargs):
        raise TimeoutError("no game")

    monkeypatch.setattr(Session, "launch", launch)
    assert main(["brain", "status"]) == 1
    assert "mhfu brain: no game" in capsys.readouterr().err


def test_status_without_the_64_mb_mode(monkeypatch, capsys):
    short = ThreadedFake(base=FAKE_BASE, size=PUSH_ADDRESS - FAKE_BASE)
    monkeypatch.setattr(
        Session, "launch", lambda *_, **_kwargs: Session.attach(short.fake.port, timeout=5)
    )
    try:
        assert main(["brain", "status"]) == 0
        assert "PPSSPP's 64 MB mode" in capsys.readouterr().out
    finally:
        short.close()


def edit_75(em75, tmp_path, *, weights=None):
    """A brain file of em75 with its first enter changed, and the weights of its first random
    changed to `weights` (default: left alone); its path."""
    _, prog, _, _ = em75
    body = prog.routines()[0].body
    edit_set = EditSet.from_lift(prog)
    first = next(
        node
        for node in script.ir.walk(body)
        if isinstance(node, script.ir.Insn) and node.opcode.name == "enter"
    )
    set_args(edit_set, prog, first.id, sub=2)
    if weights:
        pick = next(
            node
            for node in script.ir.walk(body)
            if isinstance(node, script.ir.Block) and node.opcode.name == "random"
        )
        for arm, weight in zip(pick.arms, weights, strict=False):
            set_args(edit_set, prog, arm.id, weight=weight)
    brain_file = brainfile.new(75, "Tigrex")
    brain_file.put(edit_set)
    return brainfile.save(brain_file, tmp_path / "em75.toml")


def doc_id(em75, path, game):
    """The id the library gives the brain file's row 75."""
    return build.compile(brainfile.load(path), game, 75, lift=em75[1]).id


def test_build_from_a_doc(em75, game, tmp_path, capsys):
    doc, out = edit_75(em75, tmp_path), tmp_path / "row.mhai"
    assert (
        main(["brain", "build", "--doc", str(doc), "--data", str(game.root), "-o", str(out)]) == 0
    )
    built = container.Container.read(out.read_bytes())
    assert (
        built.head.id == doc_id(em75, doc, game) != container.Container.read(stick_of(em75)).head.id
    )
    assert (built.head.row, built.head.load) == (75, 0)
    assert (
        capsys.readouterr().out
        == f"{out}: row 75 id {built.head.id:08X}, {out.stat().st_size} bytes\n"
    )


def test_an_empty_doc_builds_the_games_container(em75, game, tmp_path):
    doc, out = tmp_path / "em75.toml", tmp_path / "row.mhai"
    brainfile.save(brainfile.new(75), doc)
    argv = ["brain", "build", "--doc", str(doc), "--data", str(game.root), "-o", str(out)]
    assert main(argv) == 0
    assert out.read_bytes() == stick_of(em75)


def test_a_doc_row_is_picked_by_row(em75, game, tmp_path):
    doc, out = tmp_path / "em75.toml", tmp_path / "row.mhai"
    brainfile.save(brainfile.new(75), doc)
    argv = ["brain", "build", "75", "--doc", str(doc), "--row", "76", "--data", str(game.root)]
    assert main([*argv, "-o", str(out)]) == 0
    assert container.Head.parse(out.read_bytes()).row == 76


def test_a_doc_with_an_error_is_refused(em75, game, tmp_path, capsys):
    arms = [9, 6, 2, 10, 2, 4]  # 33
    doc, out = edit_75(em75, tmp_path, weights=arms), tmp_path / "row.mhai"
    assert (
        main(["brain", "build", "--doc", str(doc), "--data", str(game.root), "-o", str(out)]) == 1
    )
    assert _reports("error", "RANDOM_WEIGHTS", capsys.readouterr().out) and not out.exists()


def test_a_doc_with_a_warning_is_built(em75, game, tmp_path, capsys):
    doc, out = edit_75(em75, tmp_path, weights=[0, 14]), tmp_path / "row.mhai"
    assert (
        main(["brain", "build", "--doc", str(doc), "--data", str(game.root), "-o", str(out)]) == 0
    )
    assert _reports("warning", "WEIGHT_ZERO", capsys.readouterr().out) and out.exists()


def test_a_doc_names_the_overlay(em75, game, tmp_path, capsys):
    doc = edit_75(em75, tmp_path)
    argv = ["brain", "build", "1", "--doc", str(doc), "--data", str(game.root), "-o", "x"]
    assert main(argv) == 1
    assert f"{doc} is em75's, not em1's" in capsys.readouterr().err


def test_a_doc_that_is_no_brain_file(game, tmp_path, capsys):
    doc = tmp_path / "em75.toml"
    doc.write_text("schema = 9\n")
    assert main(["brain", "build", "--doc", str(doc), "--data", str(game.root), "-o", "x"]) == 1
    assert f"{doc}: schema is 9" in capsys.readouterr().err


def test_a_doc_and_a_source_text_are_exclusive(tmp_path, capsys):
    argv = ["brain", "build", "75", "F.txt", "--doc", "em75.toml", "-o", str(tmp_path / "x")]
    with pytest.raises(SystemExit) as exit_error:
        main(argv)
    assert exit_error.value.code == 2 and "not allowed with" in capsys.readouterr().err


def test_an_overlay_or_a_doc_is_needed(game, tmp_path, capsys):
    assert main(["brain", "build", "--data", str(game.root), "-o", str(tmp_path / "x")]) == 1
    assert "name an em overlay" in capsys.readouterr().err


def test_deploy_a_doc(em75, game, psp, tmp_path, capsys):
    doc = edit_75(em75, tmp_path)
    argv = ["brain", "deploy", "--doc", str(doc), "--data", str(game.root), "--stick", str(psp)]
    assert main(argv) == 0
    brain = psp / sticks.BRAIN_SUBDIR / sticks.brain_filename(75)
    mod = psp / sticks.MODS_SUBDIR / sticks.brain_module(75)
    want = doc_id(em75, doc, game)
    assert container.Head.parse(brain.read_bytes()).id == want
    assert f"container {want:08X}" in mod.read_text()
    assert capsys.readouterr().out == f"wrote {brain}\nwrote {mod}\n"


def test_deploying_a_changed_doc_changes_the_mod(em75, game, psp, tmp_path):
    argv = ["brain", "deploy", "--doc", "", "--data", str(game.root), "--stick", str(psp)]
    mod = psp / sticks.MODS_SUBDIR / sticks.brain_module(75)
    texts = []
    for weights in ([8, 6], [6, 8]):
        argv[3] = str(edit_75(em75, tmp_path, weights=weights))
        assert main(argv) == 0
        texts.append(mod.read_text())
    assert texts[0] != texts[1]


def test_a_doc_with_an_error_is_not_deployed(em75, game, psp, tmp_path):
    doc = edit_75(em75, tmp_path, weights=[9, 6, 2, 10, 2, 4])
    argv = ["brain", "deploy", "--doc", str(doc), "--data", str(game.root), "--stick", str(psp)]
    assert main(argv) == 1
    assert not (psp / sticks.BRAIN_SUBDIR).exists()


def test_push_a_doc(emu, em75, game, tmp_path, capsys):
    play(emu, em75)
    doc = edit_75(em75, tmp_path)
    ticking = emu.trip(addresses.SCRIPT_TICK)
    argv = ["brain", "push", "--doc", str(doc), "--data", str(game.root), "--lane", "1"]
    assert main(argv) == 0
    ticking.join()
    assert "read back matches" in capsys.readouterr().out
    assert container.Head.parse(emu.get(PUSH_ADDRESS, 0x40)).id == doc_id(em75, doc, game)


def test_a_doc_with_an_error_is_not_pushed(emu, em75, game, tmp_path, capsys):
    play(emu, em75)
    doc = edit_75(em75, tmp_path, weights=[9, 6, 2, 10, 2, 4])
    argv = ["brain", "push", "--doc", str(doc), "--data", str(game.root), "--lane", "1"]
    assert main(argv) == 1
    assert _reports("error", "RANDOM_WEIGHTS", capsys.readouterr().out)
    assert emu.get(PUSH_ADDRESS, 16) == bytes(16) and not emu.launched


def test_status_shows_the_stick_container(emu, em75, capsys):
    play(emu, em75)
    _, _, address, _ = em75
    box = container.Container.read(stick_of(em75))
    base_address = FAKE_BASE + 0x50000
    placed = box.place(base_address + container.HEAD)
    emu.put(base_address, placed)
    moved = container.Container.read(placed).headers[address]
    emu.put(ENTITY_BASE + int(addresses.ENTITY.SCRIPT_HEADER), words_text([moved]))
    assert main(["brain", "status", "--lane", "1"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "SCRIPT_PUSH: nothing pushed"
    assert f"  stick {box.head.id:08X}  " in out[1] and "  native  " not in out[1]


def test_script_vets_a_doc(em75, game, tmp_path, capsys):
    doc = edit_75(em75, tmp_path)
    assert main(["script", "75", "--doc", str(doc), "--data", str(game.root)]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"row 75 id {doc_id(em75, doc, game):08X}, worst run ")
    assert out.endswith(f" of {script.budget.LIMIT}\n")


def test_script_shows_the_program_a_doc_builds(em75, game, tmp_path, capsys):
    doc, text = edit_75(em75, tmp_path), tmp_path / "em75.txt"
    argv = ["script", "--doc", str(doc), "--source", "-o", str(text), "--data", str(game.root)]
    assert main(argv) == 0
    native = [line.text for line in script.source.render(em75[1])]
    edited = text.read_text().splitlines()
    assert edited != native and sorted(edited) != sorted(native)
    assert sum(line.strip() == "enter 0 2 0" for line in edited) == 1 + sum(
        line.strip() == "enter 0 2 0" for line in native
    )


def test_script_refuses_a_doc_with_an_error(em75, game, tmp_path, capsys):
    doc = edit_75(em75, tmp_path, weights=[9, 6, 2, 10, 2, 4])
    assert main(["script", "75", "--doc", str(doc), "--data", str(game.root)]) == 1
    assert _reports("error", "RANDOM_WEIGHTS", capsys.readouterr().out)


def test_spans():
    assert brain.spans([0, 1, 2, 5, 7, 8, 16]) == "0-2, 5, 7-8, 16"
    assert brain.spans([3]) == "3" and brain.spans([]) == ""


def test_lines():
    box = container.Head(
        ROW, 0xA1B2C3D4, PUSH_ADDRESS + 0x40, (0x40, 8), (0x48, 0), (0x48, 0), (0x48, 0), (0x48, 0)
    )
    monster = script_push.Monster(2, ENTITY_BASE, ROW, True, 0x20, None)
    now = script_push.Status(True, box, False, {ROW: (0, 1, 2, 9)}, (monster,))
    assert brain.lines(now) == [
        f"SCRIPT_PUSH: row {ROW} id A1B2C3D4, 72 bytes, image at 0x{PUSH_ADDRESS + 0x40:08X}",
        f"row {ROW} runs it on map types 0-2, 9",
        f"slot  2  species  {ROW}  0x{ENTITY_BASE:08X}  pushed  context 0x20 pc -",
    ]
    staged = script_push.Monster(3, ENTITY_BASE, ROW, False, 0x00, None, box)
    now = script_push.Status(True, None, False, {}, (staged,))
    assert (
        brain.lines(now)[-1]
        == f"slot  3  species  {ROW}  0x{ENTITY_BASE:08X}  stick A1B2C3D4  context 0x00 pc -"
    )
    assert brain.lines(script_push.Status(True, None, True, {}, ())) == [
        "SCRIPT_PUSH: holds something that is no script container"
    ]


def test_the_status_names_a_claimed_numbers_monster_a_port():
    monster = script_push.Monster(2, ENTITY_BASE, int(addresses.OWN_SPECIES), False, 0, None)
    status = script_push.Status(True, None, False, {}, (monster,))
    assert brain.lines(status)[1].startswith(f"slot  2  port (Tigrex)  0x{ENTITY_BASE:08X}  native")
