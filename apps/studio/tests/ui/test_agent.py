# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`studio open --agent`: a subprocess served on its socket, and its adapter in process."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
from collections.abc import Callable, Hashable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from mhfu import inject
from mhfu_studio import cli
from mhfu_studio.monster.panels import handoffs, node_graph
from mhfu_studio.monster.panels.graph import Layout, Node
from mhfu_studio.monster.panels.node_graph import NodeSpec
from mhfu_studio.monster.workspace import MonsterWorkspace
from mhfu_studio.shell import places, testing
from mhfu_studio.shell.text import keys
from mhfu_studio.shell.workspace import Choice, Shelf, Warmup
from mhfu_studio.ui import dialogs
from mhfu_studio.ui.agent import StudioApp, confine, opener, start_args
from mhfu_studio.ui.testing import FakeWorkspace, gl_or_skip, no_gl_or_skip
from mhfu_studio.ui.view import HeadlessView
from mhfu_studio.ui.window import Window
from PySide6.QtCore import QSettings
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QWidget
from ui_driver.client import Client
from ui_driver.outline import walk
from ui_driver.protocol import PROTOCOL
from ui_driver.qt.serve import Driven
from ui_driver.qt.testing import off_thread
from ui_driver.transport import Session

from .conftest import assert_drawn

REAL_CONFIRM_REVERT = dialogs.confirm_revert
"""The revert question itself: the `asked` fixture answers it, one test needs the box."""
SLOW = 0.3
"""Seconds a `Warming` document warms up."""


class Warming(FakeWorkspace):
    """Its start page offers one document, which warms up for `SLOW` seconds first."""

    def __init__(self, document: Path) -> None:
        super().__init__("map", ".slow")
        self.offered = document

    def shown(self) -> Hashable | None:
        return None if self.doc is None else self.doc.path

    def start(self) -> Sequence[Shelf]:
        offered = Choice("Slow one", "Warms up, then opens", path=self.offered)
        return (Shelf("Documents", (offered,)),)

    def warmup(self, path: Path) -> Warmup | None:
        return Warmup("warming up", lambda: time.sleep(SLOW))


@pytest.fixture
def serve_window(tmp_path: Path) -> Iterator[Callable[[Window], Client]]:
    """`serve_window(window)`: an in-memory client of the driver over `window`."""
    session = Session(tmp_path / "session")
    session.root.mkdir()
    served: list[Driven] = []

    def serve(window: Window) -> Client:
        served.append(Driven(StudioApp(lambda start: window, start_args([])), session))
        return Client(served[-1].handle)

    yield serve
    for driven in served:
        driven.close()


def test_a_message_box_is_a_modal_the_agent_answers(
    make_window: Callable[..., Window],
    serve_window: Callable[[Window], Client],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(dialogs, "confirm_revert", REAL_CONFIRM_REVERT)
    window = make_window()
    studio = window.studio
    (tmp_path / "a.toml").write_text("")
    assert studio.open(tmp_path / "a.toml")
    studio.active.add_item()
    studio.changed()
    client = serve_window(window)

    def script() -> Any:
        asked = client.call("click", target={"role": "action", "text": "Revert"})
        modal = asked.events["modal"]
        answer = {"within": modal, "role": "button", "text": "Revert"}
        return asked, client.call("click", target=answer)

    asked, answered = off_thread(script)
    assert asked.events["modal"] is not None and asked.idle["ok"]
    assert (
        answered.events["modal"] is None
        and answered.events["message"] == "back to the saved a.toml"
    )
    assert not studio.active.document.dirty


def test_a_warm_up_holds_the_reply_and_is_named(
    make_window: Callable[..., Window], serve_window: Callable[[Window], Client], tmp_path: Path
) -> None:
    (tmp_path / "a.slow").write_text("")
    window = make_window(Warming(tmp_path / "a.slow"), FakeWorkspace("monster"))
    client = serve_window(window)

    def script() -> Any:
        tiles = client.call("find", text="Slow one", role="button").result
        started = client.call("click", target=tiles[0]["ref"], timeout=0.1)
        return started, client.call("wait").result, client.call("state").result

    started, waited, state = off_thread(script)
    assert not started.idle["ok"] and started.idle["busy"] == ["opening a.slow"]
    assert waited["idle"]["ok"] and waited["idle"]["ms"] + 100 >= SLOW * 1000 * 0.5
    assert state["document"] == {"name": "a.slow", "path": str(tmp_path / "a.slow"), "dirty": False}


def test_an_action_that_raises_is_an_error_event(
    make_window: Callable[..., Window],
    serve_window: Callable[[Window], Client],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(self: object, entry: str) -> None:
        raise RuntimeError("no edits")

    monkeypatch.setattr(testing.FakeDocument, "edit", refuse)
    window = make_window()
    client = serve_window(window)
    reply = off_thread(lambda: client.call("click", target={"role": "button", "text": "Add"}))
    assert reply.events["errors"][0] == {
        "source": "app",
        "count": 1,
        "message": "add item: RuntimeError: no edits",
    }
    assert window.studio.failures == 1


def test_state_says_the_studio(
    make_window: Callable[..., Window], serve_window: Callable[[Window], Client]
) -> None:
    window = make_window()
    client = serve_window(window)
    state = off_thread(lambda: (client.call("wait"), client.call("state").result)[1])
    assert state["workspace"] == "map" and state["busy"] == [] and state["modal"] is None
    assert state["hint"] == "select: Delete removes"
    delete = {"where": "Map view", "keys": keys(("Delete",)), "does": "Removes the picked item"}
    assert delete in state["shortcuts"]


def test_canvas_nodes_are_items(make_window: Callable[..., Window], qtbot: Any) -> None:
    window = make_window()
    adapter = StudioApp(lambda start: window, start_args([]))
    graph = node_graph.GraphView()
    qtbot.addWidget(graph)
    graph.show([NodeSpec("hit", "On hit", "trigger", (0, 0))])
    assert [(item.name, item.widget) for item in adapter.items(graph.viewer)] == [
        ("hit", graph.viewer.viewport())
    ]
    canvas = handoffs.GraphView(None)
    qtbot.addWidget(canvas)
    canvas.show_layout(Layout({(1, 2): Node((1, 2), ["bite"])}, width=100, height=50), fit=False)
    assert [(item.name, item.text) for item in adapter.items(canvas)] == [("1.2", "bite")]
    assert adapter.items(QWidget()) is None


def test_view_labels_are_items(make_window: Callable[..., Window], qtbot: Any) -> None:
    gl_or_skip()
    window = make_window()
    workspace = window.studio.active
    qtbot.waitUntil(lambda: workspace.viewport is not None, timeout=5000)
    adapter = StudioApp(lambda start: window, start_args([]))
    labels = adapter.items(window.view)
    assert adapter.role(window.view) == "view" and [item.text for item in labels] == ["map overlay"]
    assert labels[0].rect.center().toTuple() == (20, 100)


def test_a_shot_of_the_port_on_the_headless_view_is_drawn(
    make_window: Callable[..., Window],
    serve_window: Callable[[Window], Client],
    port: MonsterWorkspace,
    qtbot: Any,
) -> None:
    no_gl_or_skip()  # agent mode is offscreen
    gl_or_skip()
    window = make_window(port, FakeWorkspace("map", ".toml"))
    assert isinstance(window.view, HeadlessView)
    qtbot.waitUntil(lambda: port.viewport is not None, timeout=5000)
    client = serve_window(window)
    shot = Path(off_thread(lambda: client.call("shot", target="studio/view").result))
    assert_drawn(QImage(str(shot)), port)


def test_reset_builds_the_window_anew_on_cleared_settings(
    qtbot: Any, tmp_path: Path, asked: list[Any]
) -> None:
    settings = QSettings(str(tmp_path / "studio.ini"), QSettings.Format.IniFormat)
    adapter = StudioApp(opener(settings), start_args(["--size", "900x700"]))
    first = adapter.window
    settings.setValue("probe", 1)
    adapter.reset(["--workspace", "monster"])
    qtbot.addWidget(adapter.window)
    assert adapter.window is not first and adapter.state()["workspace"] == "monster"
    assert settings.value("probe") is None and adapter.info()["app"] == "studio"
    with pytest.raises(ValueError, match="does not take --nope"):
        adapter.reset(["--nope"])


@pytest.mark.parametrize(
    ("place", "folder"), [(places.BRAINS, "brains"), (places.DOCUMENTS, "documents")]
)
def test_the_agent_keeps_its_saves_in_its_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, place: places.Place, folder: str
) -> None:
    for each in places.SAVES:
        monkeypatch.delenv(each.env)
    confine(tmp_path / "session")
    assert places.path(place) == tmp_path / "session" / folder
    assert places.GUESS_FROM == tmp_path / "session"


def test_open_agent_runs_the_agent_not_the_window(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    got: list[tuple[Path, Any]] = []
    stub = types.ModuleType("mhfu_studio.ui.agent")
    stub.main = lambda root, start: got.append((root, start.size)) or 0  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mhfu_studio.ui.agent", stub)
    monkeypatch.setitem(sys.modules, "mhfu_studio.ui.app", None)  # the window never loads
    assert cli.main(["--agent", str(tmp_path), "open", "--size", "800x600"]) == 0
    assert cli.main(["open", "--agent", str(tmp_path)]) == 0
    assert got == [(tmp_path, (800, 600)), (tmp_path, None)]
    with pytest.raises(SystemExit):  # only the window is served
        cli.main(["--agent", str(tmp_path), "map", "exits"])
    assert len(got) == 2


# ---- a subprocess on its socket ---------------------------------------------------------- #


@pytest.fixture
def agent_dir() -> Iterator[Path]:
    """A session directory short enough for a Unix socket."""
    root = Path(tempfile.mkdtemp(prefix="studio-"))
    yield root / "session"
    shutil.rmtree(root, ignore_errors=True)


def environment() -> dict[str, str]:
    """The test's environment without a place, memory stick or lane of the user's."""
    hidden = {place.env for place in (*places.PLACES, places.BRAINS)} | {inject.LANE_ENV}
    env = {key: value for key, value in os.environ.items() if key not in hidden}
    env["QT_QPA_PLATFORM"] = "xcb"  # --agent goes offscreen whatever this says
    return env


def test_studio_open_agent_serves_its_window(agent_dir: Path) -> None:
    command = [sys.executable, "-c", "from mhfu_studio.cli import main; raise SystemExit(main())"]
    process = subprocess.Popen(
        [*command, "open", "--agent", str(agent_dir), "--size", "1200x800"],
        env=environment(),
        stdout=subprocess.DEVNULL,
    )
    try:
        with Client.session(agent_dir, timeout=60.0, reply_timeout=30.0) as client:
            drive(client, agent_dir)
        assert process.wait(30) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert not (agent_dir / "ready.json").exists()
    assert (agent_dir / "transcript.jsonl").read_text().count('"request"') >= 12


def drive(client: Client, agent_dir: Path) -> None:
    """Each method once against the no-data start page and two of the map's docks (with no
    data, no choice is on screen: `select` picks a dock tab)."""
    hello = client.call("hello", protocol=PROTOCOL).result
    assert hello["app"] == "studio" and hello["platform"] == "offscreen"
    assert window_size(client) == [1200, 800]
    roles = {node["role"] for node in walk(client.call("tree", all=True).result)}
    assert {"window", "menu", "action", "button", "view", "dock"} <= roles
    client.call("click", target="studio/switcher/choice.monster")
    assert client.call("state").result["workspace"] == "monster"
    client.call("click", target="studio/switcher/choice.map")
    for panel in ("document", "view"):  # View > Panels: a menu action in a submenu
        shown = client.call("click", target=f"studio/menu_panels/panel.{panel}")
        assert f"studio/map/{panel.capitalize()}" in shown.events["changed"]
    client.call("type", target="studio/map/Document/map_name", text="abc", replace=True)
    assert client.call("find", within="studio/map/Document", text="abc").result
    tabs = client.call("find", role="tab", text="View").result[0]["ref"]  # Qt's dock tabs
    client.call("select", target=tabs, item=0)
    assert client.call("items", target=tabs).result["current"] != "View"
    listed = "studio/map/Document/stages"
    assert client.call("drag", target=listed, **{"from": [5, 5], "to": [30, 20]}).idle["ok"]
    shot = Path(client.call("shot", target="window").result)
    assert shot.parent == agent_dir.resolve() / "shots"
    assert list(QImage(str(shot)).size().toTuple()) == window_size(client)  # docks grew it
    assert client.call("reset").idle["ok"]
    assert client.call("quit").result == {"closed": True}


def window_size(client: Client) -> list[int]:
    """The served window's width and height."""
    geometry: list[int] = client.call("tree", depth=0).result[0]["geometry"]
    return geometry[2:]
