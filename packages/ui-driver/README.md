# ui-driver

Drives the studio or the HUD offscreen the way a user would: a widget tree, clicks, typing and
screenshots over JSON lines, for agents and tests. Nothing is shown.

## Use

An app serves a session directory: `ready.json` once it serves, the socket `driver.sock` (one
client at a time), `transcript.jsonl`, `stderr.log`, `settings.ini` and `shots/`. The studio
serves with `studio open --agent DIR`. The CLI sends one request per call:

```bash
ui-driver call DIR hello '{"protocol": 1}'
ui-driver tree DIR --outline                    # one line per control, indented
ui-driver call DIR click '{"target": "studio/menu_file/save"}'
ui-driver --help                                # every method and its parameters
```

Requests and replies are JSON-RPC 2.0 lines. A target is a path (object names from the window
down), a ref from the tree (`w42`) or a query (`{"within": PATH, "role": "button", "text":
"Save"}`). Every action waits until the app is idle and replies with `idle` and `events`
(errors, warnings, modal, popup, message, changed). In pytest, `ui_driver.qt.local.LocalDriver`
drives a window in the test's own process.

## Tasks

A task file (TOML, schema `ui-task` 1, in `apps/<app>/tasks/`) is a goal for a reviewer, the checks
that judge it and one reference path of requests. `goal` is all a reviewer is told; `[[step]]` is
the path `run` replays; `[[success]]` is one of `schema` + `file` (a registry schema's loader),
`file` + `holds` (an expression over the loaded TOML or JSON as `doc`), `command` (exit 0) or `node`
(a control's state). `{session}`, `{lane}`, `{root}` and `{port}` stand for the session directory,
the lane, the checkout and the port a `game.serve` helper printed on its first line; `transient`
names controls that exist only while shown (a dialog), which no names golden lists.

```bash
ui-driver check apps/studio/tasks/*.toml        # schema, requests, every path in the names golden
ui-driver run TASK --session DIR [--lane N]     # copy, prepare, start the app, replay the steps
ui-driver run TASK --session DIR --no-steps     # start the app and leave it up for a reviewer
ui-driver report DIR --task TASK --out OUT      # metrics, success checks, transcript and shots
```

`run` and an app are heavy processes: run one at a time. `report` counts actions, lookups, error
replies by code, app errors (a failed job included), undos and silent actions (no change, message,
modal or popup) from the transcript; a request without a reply is an app error and fails the run.
It refuses an `OUT` inside a git work tree that does not ignore it.

## Licence

MIT.
