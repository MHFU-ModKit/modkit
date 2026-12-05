# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A fake app for the runner's tests: `python fake_app.py SESSION [--crash|--hang] [ARGS]` serves
SESSION like `studio open --agent` and leaves on `quit`, or after a bounded time."""

import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, TypeVar

from ui_driver.protocol import DriverError
from ui_driver.server import Dispatcher, Settle, Transcript
from ui_driver.transport import Served, Session

Result = TypeVar("Result")
LIFETIME = 30.0


class Backend:
    """Acts on any path but `studio/gone`; `studio/boom` raises an app error."""

    def __init__(self, done: threading.Event) -> None:
        self.done = done
        self.errors: list[str] = []

    def info(self) -> dict[str, Any]:
        return {"app": "fake", "version": "0", "platform": "none", "gl": None}

    def methods(self) -> list[str]:
        return ["hello", "tree", "click", "quit"]

    def query(self, method: str, params: Mapping[str, Any]) -> Any:
        return [{"path": params["root"], "state": {"enabled": True}, "children": []}]

    def act(self, method: str, params: Mapping[str, Any]) -> Any:
        if method == "quit":
            self.done.set()
        elif params.get("target") == "studio/gone":
            raise DriverError("not_found", "no control at studio/gone")
        elif params.get("target") == "studio/boom":
            self.errors.append("boom")
        return {"target": params.get("target")}

    def mark(self) -> int:
        return 0

    def settle(self, mark: Any) -> Settle:
        return Settle(True)

    def events(self, mark: Any) -> dict[str, Any]:
        errors, self.errors = self.errors, []
        return {"errors": errors, "changed": ["studio/save"]}

    def holds(self, condition: Mapping[str, Any]) -> bool:
        return True


class Pump:
    def run(self, call: Callable[[], Result], timeout: float) -> Result:
        return call()

    def pause(self, seconds: float) -> None:
        time.sleep(seconds)


def main(argv: list[str]) -> int:
    root = Path(argv[0])
    if "--crash" in argv:
        print("fake app crashing", file=sys.stderr)
        return 3
    if "--hang" in argv:
        time.sleep(LIFETIME)
        return 0
    done = threading.Event()
    session = Session(root).create()
    dispatcher = Dispatcher(Backend(done), Pump(), Transcript(session.transcript))
    served = Served(session, dispatcher.handle).start("fake")
    (root / "args.txt").write_text(" ".join(argv[1:]), encoding="utf-8")
    done.wait(LIFETIME)
    served.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
