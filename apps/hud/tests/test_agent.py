# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""`hud --agent`: the driver's subset over the window, in process (the loop on this thread, the
client on another) and as a subprocess against the fake quest; the task file's steps replayed."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import mhfu_hud
import pygame
import pytest
from mhfu_hud import testing
from mhfu_hud.agent import SERVED, Driven, FramePump, key_event
from mhfu_hud.app import HUDApp
from mhfu_hud.calibration import Calibration
from mhfu_hud.cli import parse
from mhfu_hud.edits import Edit, Kind
from mhfu_hud.reader import QUEST_MAP, MemoryReader
from mhfu_hud.state import Context
from mhfu_hud.testing import E
from mhfu_hud.writer import GameWriter
from ui_driver.client import Client
from ui_driver.outline import outline, walk
from ui_driver.protocol import PROTOCOL, DriverError
from ui_driver.server import Gone
from ui_driver.transport import Session

TASK = Path(mhfu_hud.__file__).parents[2] / "tasks" / "hud_stage_edit.toml"
LIMIT = 30.0
"""Seconds before a test's loop is ended for it."""


def drive(app: HUDApp, script: Callable[[Client], Any], root: Path) -> Any:
    """`script(client)` against `app`, whose loop runs here until the script ends."""
    session = Session(root / "session")
    session.root.mkdir()
    driven = Driven(app, session)
    done: dict[str, Any] = {}

    def run_script() -> None:
        try:
            done["result"] = script(Client(driven.handle))
        except BaseException as error:  # re-raised on the test's thread
            done["error"] = error
        finally:
            app.running = False

    thread = threading.Thread(target=run_script, name="driver-script")
    watchdog = threading.Timer(LIMIT, lambda: setattr(app, "running", False))
    watchdog.start()
    app.running = True
    thread.start()
    try:
        driven.run()
    finally:
        watchdog.cancel()
        thread.join(5.0)
    if "error" in done:
        raise done["error"]
    assert "result" in done, "the loop was ended by the time limit"
    return done["result"]


def paths(nodes: list[dict]) -> list[str]:
    return [node["path"] for node in walk(nodes)]


def test_hello_and_state(app, tmp_path):
    def script(client):
        hello = client.call("hello", protocol=PROTOCOL).result
        return hello, client.call("state").result

    hello, state = drive(app, script, tmp_path)
    assert hello["app"] == "hud" and hello["protocol"] == PROTOCOL
    assert hello["platform"] == "pygame-dummy" and hello["methods"] == list(SERVED)
    assert (state["workspace"], state["context"], state["forced"]) == ("live", "quest", None)
    assert state["writing"] is True and state["staged"] == 0 and state["busy"] == []
    assert any(row["keys"] == "F1" for row in state["shortcuts"])


def test_the_tree_is_the_regions(app, tmp_path):
    def script(client):
        return (
            client.call("tree").result,
            client.call("tree", root="live/roster", depth=0).result,
            client.call("find", text="tigrex", within="live/roster").result,
            client.call("find", role="panel").result,
        )

    tree, roster, found, panels = drive(app, script, tmp_path)
    (window,) = tree
    assert (window["path"], window["role"], window["children"][0]["path"]) == (
        "hud",
        "window",
        "live",
    )
    names = paths(tree)
    assert {"live/roster/monster.1", "live/roster/monster.2", "live/map/player"} <= set(names)
    assert names.count("live/roster") == 1
    assert roster[0]["text"].startswith("MONSTERS") and roster[0]["children"] == []
    assert [node["path"] for node in found] == ["live/roster/monster.1"]
    assert len(panels) > 8 and all(node["role"] == "panel" for node in panels)
    row = next(node for node in walk(tree) if node["path"] == "live/roster/monster.1")
    left, top, width, height = row["geometry"]
    assert width > 0 and height > 0 and 0 <= left < window["geometry"][2]
    assert row["state"]["selected"] is True and row["state"]["slot"] == 1
    text = outline(tree)
    assert 'monster.1 [row] "Tigrex"' in text and text.splitlines()[0].startswith("hud [window]")


def test_click_selects_and_reports_the_change(app, tmp_path):
    def script(client):
        return client.call("click", target="live/roster/monster.2")

    reply = drive(app, script, tmp_path)
    assert reply.idle["ok"] and reply.events["errors"] == []
    assert reply.events["changed"] == [
        "live/map/monster.1",
        "live/map/monster.2",
        "live/roster/monster.1",
        "live/roster/monster.2",
    ]
    assert app.layouts[Context.QUEST].selected == 1
    assert reply.result["target"]["path"] == "live/roster/monster.2"


def test_click_by_query_at_a_point_and_double(app, tmp_path):
    def script(client):
        by_query = client.call("click", target={"within": "live/map", "text": "Popo"})
        at = client.call("click", target="live/map", at=[2, 2])
        double = client.call("click", target="live/roster/monster.1", double=True)
        return by_query, at, double

    by_query, at, double = drive(app, script, tmp_path)
    assert by_query.result["target"]["path"] == "live/map/monster.2"
    assert at.result["at"][0] > 0 and double.idle["ok"]
    assert app.layouts[Context.QUEST].selected == 0


def test_a_scaled_window_maps_clicks_back(app, tmp_path):
    app.screen = app._make_window((1900, 1400), False)

    def script(client):
        client.call("wait", {"for": "idle"})
        return client.call("click", target="live/roster/monster.2")

    drive(app, script, tmp_path)
    assert app._blit_scale > 1.5 and app.layouts[Context.QUEST].selected == 1


def test_keys_switch_tabs_and_open_help(app, tmp_path):
    def script(client):
        client.call("key", keys="Tab")
        quest_prep = paths(client.call("tree").result)
        helped = client.call("key", keys="F1")
        with pytest.raises(DriverError) as error:
            client.call("click", target="quest_prep/header/writing")
        client.call("key", keys="F1")
        client.call("key", keys="Tab Tab")
        return quest_prep, helped, error.value

    quest_prep, helped, error = drive(app, script, tmp_path)
    assert {"quest_prep/picker", "quest_prep/header/writing"} <= set(quest_prep)
    assert helped.events["modal"] == "quest_prep/help/page"
    assert error.code == "blocked_by_modal" and not app.show_help
    assert app.tab == "live"


def test_errors(app, tmp_path):
    def script(client):
        codes = {}
        for label, method, params in (
            ("none", "click", {"target": "live/nothing"}),
            ("panel", "click", {"target": "live/roster"}),
            ("group", "click", {"target": "live"}),
            ("ambiguous", "click", {"target": {"role": "row"}}),
            ("query", "click", {"target": {"colour": "red"}}),
            ("target", "click", {}),
            ("item", "click", {"target": "live/roster/monster.1", "item": 1}),
            ("button", "click", {"target": "live/roster/monster.1", "button": "right"}),
            ("outside", "click", {"target": "live/map", "at": [9999, 1]}),
            ("shape", "click", {"target": "live/map", "at": [1]}),
            ("keys", "key", {}),
            ("key", "key", {"keys": "Ctrl+Nope"}),
            ("modifier", "key", {"keys": "Hyper+Z"}),
            ("keytarget", "key", {"keys": "Up", "target": "live/nothing"}),
            ("type", "type", {"target": "live/roster", "text": "x"}),
            ("select", "select", {"target": "live/roster", "item": 1}),
            ("drag", "drag", {"target": "live/map"}),
            ("scroll", "scroll", {"target": "live/map"}),
            ("items", "items", {"target": "live/roster"}),
            ("reset", "reset", {"args": ["--x"]}),
            ("depth", "tree", {"depth": "deep"}),
            ("wait", "wait", {"for": {"state": {}}}),
            ("waitstate", "wait", {"for": {"target": "live/roster", "state": 3}}),
            ("waitkind", "wait", {"for": 3}),
            ("shot", "shot", {"target": "live"}),
        ):
            with pytest.raises(DriverError) as error:
                client.call(method, params)
            codes[label] = error.value.code
        return codes

    assert drive(app, script, tmp_path) == {
        "none": "not_found",
        "panel": "not_interactive",
        "group": "not_interactive",
        "ambiguous": "ambiguous",
        "query": "bad_params",
        "target": "bad_params",
        "item": "bad_params",
        "button": "unsupported",
        "outside": "bad_params",
        "shape": "bad_params",
        "keys": "bad_params",
        "key": "bad_params",
        "modifier": "bad_params",
        "keytarget": "not_found",
        "type": "unsupported",
        "select": "unsupported",
        "drag": "unsupported",
        "scroll": "unsupported",
        "items": "unsupported",
        "reset": "bad_params",
        "depth": "bad_params",
        "wait": "bad_params",
        "waitstate": "bad_params",
        "waitkind": "bad_params",
        "shot": "not_interactive",
    }


def test_shots(app, tmp_path):
    def script(client):
        return (
            client.call("shot").result,
            client.call("shot", target="live/roster").result,
            client.call("shot", target="window").result,
        )

    canvas, roster, window = drive(app, script, tmp_path)
    assert pygame.image.load(canvas).get_size() == app.canvas.get_size()
    assert pygame.image.load(window).get_size() == app.canvas.get_size()
    assert pygame.image.load(roster).get_size() == (200, 278)
    assert Path(canvas).parent == tmp_path / "session" / "shots"


def test_wait_for_a_state_and_a_timeout(app, tmp_path):
    def script(client):
        client.call("key", keys="Tab")
        ready = client.call(
            "wait", {"for": {"target": "quest_prep/header/writing", "state": {"on": True}}}
        )
        gone = client.call(
            "wait", {"for": {"target": "quest_prep/edits/edit.0", "state": {"exists": False}}}
        )
        with pytest.raises(DriverError) as error:
            client.call(
                "wait",
                {
                    "for": {"target": "quest_prep/header/writing", "state": {"on": False}},
                    "timeout": 0.2,
                },
            )
        with pytest.raises(DriverError) as absent:
            client.call(
                "wait",
                {
                    "for": {"target": "quest_prep/edits/edit.0", "state": {"exists": True}},
                    "timeout": 0.2,
                },
            )
        return ready, gone, error.value, absent.value

    ready, gone, timeout, absent = drive(app, script, tmp_path)
    assert ready.result["ms"] >= 0 and gone.result["ms"] >= 0
    assert (timeout.code, absent.code) == ("timeout", "timeout")


def test_wait_for_a_change(app, reader, snaps, tmp_path):
    def script(client):
        flip = threading.Timer(0.3, lambda: setattr(reader, "snapshot", snaps["village"]))
        flip.start()
        try:
            return client.call("wait", {"for": "change", "timeout": 10})
        finally:
            flip.join()

    changed = drive(app, script, tmp_path)
    assert "live/status/row" in changed.result["events"]["changed"]


def test_reset_and_quit(app, writer, tmp_path):
    def script(client):
        client.call("key", keys="Tab")
        client.call("key", keys="F3")
        reset = client.call("reset")
        state = client.call("state").result
        closed = client.call("quit")
        return reset, state, closed

    writer.stage(Edit.for_species(Kind.SIZE, 0x4B))
    _, state, closed = drive(app, script, tmp_path)
    assert (state["workspace"], state["forced"], state["staged"]) == ("live", None, 0)
    assert closed.result == {"closed": True} and not app.running


def test_a_frame_that_raises_is_an_error_event(app, tmp_path, monkeypatch):
    def script(client):
        monkeypatch.setattr(app.layouts[Context.QUEST], "render", lambda *_: 1 / 0)
        reply = client.call("key", keys="F1")
        return reply, client.call("state").result

    reply, state = drive(app, script, tmp_path)
    assert reply.events["errors"] and "ZeroDivisionError" in reply.events["errors"][0]["message"]
    assert state["findings"]


def test_key_chords():
    assert key_event("Return") == (pygame.K_RETURN, 0, "")
    assert key_event("Ctrl+Shift+z") == (pygame.K_z, pygame.KMOD_CTRL | pygame.KMOD_SHIFT, "z")
    assert key_event("+")[0] == pygame.K_PLUS and key_event("Shift++")[1] == pygame.KMOD_SHIFT
    assert key_event("PgDn")[0] == pygame.K_PAGEDOWN and key_event("Esc")[0] == pygame.K_ESCAPE


def from_another_thread(call: Callable[[], Any]) -> dict[str, Any]:
    """`call()` on a thread of its own, joined; its result or its error."""
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["result"] = call()
        except BaseException as error:  # handed back to the test
            box["error"] = error

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(5.0)
    assert not thread.is_alive()
    return box


def test_the_pump_runs_calls_in_the_loop():
    pump = FramePump()
    ran = []
    thread = threading.Thread(target=lambda: ran.append(pump.run(lambda: 7, 5.0)))
    thread.start()
    while thread.is_alive():
        pump.drain()
        thread.join(0.01)
    assert ran == [7]
    assert pump.run(lambda: 8, 1.0) == 8  # on the loop's own thread: in place
    pump.pause(0.001)


def test_the_pump_raises_what_the_call_raised():
    pump = FramePump()
    box = {}
    thread = threading.Thread(
        target=lambda: box.update(from_another_thread(lambda: pump.run(lambda: 1 / 0, 5.0)))
    )
    thread.start()
    while thread.is_alive():
        pump.drain()
        thread.join(0.01)
    assert isinstance(box["error"], ZeroDivisionError)


def test_the_pump_times_out_and_stops():
    pump = FramePump()
    assert from_another_thread(lambda: pump.run(lambda: 1, 0.1))["error"].code == "timeout"
    waiting = threading.Thread(target=lambda: from_another_thread(lambda: pump.run(lambda: 1, 5.0)))
    waiting.start()
    pump.stop()
    waiting.join(5.0)
    assert not waiting.is_alive()
    assert isinstance(from_another_thread(lambda: pump.run(lambda: 1, 1.0))["error"], Gone)


# ---- the task, on the fake -------------------------------------------------------------- #


def staged_app(fake, tmp_path):
    """The real reader and writer on the fake quest, in a window."""
    sections = Calibration(tmp_path / "cal.json").section_map(QUEST_MAP)
    reader = MemoryReader(port=fake.port, poll_hz=20, sections=sections)
    writer = GameWriter(reader)
    reader.start()
    writer.start()
    app = HUDApp(reader, Calibration(tmp_path / "cal.json"), writer=writer, assets=tmp_path / "x")
    return app, reader, writer


def test_the_task_steps_against_the_fake(fake, tmp_path):
    steps = tomllib.loads(TASK.read_text(encoding="utf-8"))["step"]
    app, reader, writer = staged_app(fake, tmp_path)

    def script(client):
        return [client.call(step["method"], step["params"]) for step in steps]

    try:
        replies = drive(app, script, tmp_path)
    finally:
        writer.stop()
        reader.stop()
    assert len(replies) == len(steps) == 7
    assert [staged.edit.value for staged in writer.status.staged] == [1.05]
    assert fake.peek("3f", fake.tigrex + E.RENDER_SCALE) == pytest.approx((1.05,) * 3)
    assert fake.peek("3f", fake.popo + E.RENDER_SCALE) == pytest.approx((1.1,) * 3)


# ---- the command line ------------------------------------------------------------------- #


def spawn(*args: str, **kwargs: Any) -> subprocess.Popen:
    env = {**os.environ, "SDL_VIDEODRIVER": "x11", "XDG_CONFIG_HOME": kwargs.pop("home")}
    return subprocess.Popen([sys.executable, *args], env=env, text=True, **kwargs)


@pytest.fixture
def short_dir():
    """A session directory whose socket path fits a Unix socket, outside any repository."""
    root = Path(tempfile.mkdtemp(prefix="hud-"))
    yield root / "session"
    shutil.rmtree(root, ignore_errors=True)


def test_agent_over_the_socket_and_the_staged_size_lands(short_dir, tmp_path):
    """`python -m mhfu_hud.testing serve` and `hud --agent` as processes, the task's steps
    through the socket, `check` on the result; SDL is made to use its dummy driver."""
    steps = tomllib.loads(TASK.read_text(encoding="utf-8"))["step"]
    home = str(tmp_path / "home")
    serving = spawn(
        "-m", "mhfu_hud.testing", "serve", home=home, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    watchdog = threading.Timer(90.0, serving.kill)
    watchdog.start()
    hud = None
    try:
        port = int(serving.stdout.readline())
        hud = spawn(
            "-m",
            "mhfu_hud",
            "--agent",
            str(short_dir),
            "--port",
            str(port),
            "--poll-hz",
            "20",
            home=home,
        )
        with Client.session(short_dir, timeout=30, reply_timeout=30) as client:
            assert client.call("hello").result["platform"] == "pygame-dummy"
            for step in steps:
                client.call(step["method"], step["params"])
            assert client.call("shot").result.endswith(".png")
            client.call("quit")
        assert hud.wait(timeout=20) == 0
        assert testing.main(["check", "--port", str(port), "--size", "1.05"]) == 0
        assert testing.main(["check", "--port", str(port), "--size", "2.0"]) == 1
        transcript = (short_dir / "transcript.jsonl").read_text()
        assert json.loads(transcript.splitlines()[0])["request"]["method"] == "hello"
    finally:
        watchdog.cancel()
        for process in (hud, serving):
            if process is not None and process.poll() is None:
                process.kill()
                process.wait(5)
        serving.stdin.close()
        serving.stdout.close()


def test_agent_refuses_a_window(capsys):
    with pytest.raises(SystemExit):
        parse(["--agent", "x", "--shot", "y"])
    assert "--agent shows nothing" in capsys.readouterr().err
