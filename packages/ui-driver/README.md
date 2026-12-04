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

## Licence

MIT.
