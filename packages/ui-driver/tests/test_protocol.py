# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from ui_driver.protocol import (
    ERRORS,
    METHODS,
    PROTOCOL,
    DriverError,
    Entry,
    check_request,
    decode,
    encode,
    entry_of,
    events_in,
    load_transcript,
    reply_of,
    request,
)


def test_a_request_round_trips() -> None:
    sent = request(7, "click", {"target": "studio/menu_file/save", "timeout": 2})
    line = encode(sent)
    assert "\n" not in line and decode(line) == sent
    assert check_request(decode(line)) == (
        "click",
        {"target": "studio/menu_file/save", "timeout": 2},
    )


def test_a_reply_round_trips() -> None:
    message = {"jsonrpc": "2.0", "id": 7, "result": {"target": "x"}, "idle": {"ok": True}}
    got = reply_of(decode(encode(message)))
    assert got.result == {"target": "x"} and got.idle == {"ok": True} and got.events is None


def test_an_error_reply_raises() -> None:
    error = DriverError("ambiguous", "two match", [1, 2])
    message = {"jsonrpc": "2.0", "id": 1, "error": error.payload()}
    with pytest.raises(DriverError) as raised:
        reply_of(decode(encode(message)))
    assert (raised.value.code, raised.value.message, raised.value.data) == (
        "ambiguous",
        "two match",
        [1, 2],
    )
    assert DriverError("timeout", "slow").payload() == {"code": "timeout", "message": "slow"}


def test_a_reply_without_result_is_a_protocol_error() -> None:
    with pytest.raises(DriverError, match="protocol"):
        reply_of({"jsonrpc": "2.0", "id": 1})


@pytest.mark.parametrize(
    ("line", "code"),
    [
        ("{", "protocol"),
        ("[1]", "protocol"),
        ('{"id": 1, "method": "tree"}', "protocol"),
        ('{"jsonrpc": "1.0", "method": "tree"}', "protocol"),
    ],
)
def test_decode_refuses(line: str, code: str) -> None:
    with pytest.raises(DriverError) as raised:
        decode(line)
    assert raised.value.code == code


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ({"jsonrpc": "2.0", "id": 1}, "protocol"),
        ({"jsonrpc": "2.0", "id": 1, "method": "tree", "params": [1]}, "bad_params"),
        ({"jsonrpc": "2.0", "id": 1, "method": "tap"}, "unsupported"),
        ({"jsonrpc": "2.0", "id": 1, "method": "tree", "params": {"deep": 1}}, "bad_params"),
    ],
)
def test_check_request_refuses(message: dict[str, object], code: str) -> None:
    with pytest.raises(DriverError) as raised:
        check_request(message)
    assert raised.value.code == code


def test_the_protocol_names() -> None:
    assert PROTOCOL == 1
    assert set(ERRORS) >= {"not_found", "ambiguous", "blocked_by_modal", "timeout", "protocol"}
    for name, method in METHODS.items():
        assert len(set(method.params)) == len(method.params), name
        if method.action:
            assert "timeout" in method.params, name


def test_a_transcript_entry_round_trips() -> None:
    entry = Entry(12.3456, request=request(1, "state"), extra={"note": "first"})
    back = entry_of(entry.line())
    assert back == Entry(12.346, request=request(1, "state"), extra={"note": "first"})


@pytest.mark.parametrize(
    "line",
    [
        "{",
        '{"request": {"jsonrpc": "2.0"}}',
        '{"at": 1}',
        '{"at": 1, "request": {"jsonrpc": "2.0"}, "reply": {"jsonrpc": "2.0"}}',
        '{"at": 1, "reply": {"id": 1}}',
    ],
)
def test_entry_of_refuses(line: str) -> None:
    with pytest.raises(ValueError):
        entry_of(line)


def test_load_transcript_names_the_bad_line(tmp_path: Path) -> None:
    path = tmp_path / "transcript.jsonl"
    good = Entry(1.0, reply={"jsonrpc": "2.0", "id": 1, "result": None}).line()
    path.write_text(f"{good}\n\n{{\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"transcript.jsonl:3: not JSON"):
        load_transcript(path)
    path.write_text(f"{good}\n\n", encoding="utf-8")
    assert len(load_transcript(path)) == 1


@pytest.mark.parametrize(
    "path",
    sorted((Path(__file__).parent / "transcripts").glob("*.jsonl")),
    ids=lambda path: path.name,
)
def test_the_corpus_loads_and_pairs(path: Path) -> None:
    entries = load_transcript(path)
    requests = [entry.request["id"] for entry in entries if entry.request is not None]
    replies = [entry.reply["id"] for entry in entries if entry.reply is not None]
    assert requests and requests == replies


def test_events_are_found_beside_the_result_or_inside_it() -> None:
    errors = {"errors": ["x"]}
    assert events_in({"result": {}, "events": errors}) == errors  # an action's
    assert events_in({"result": {"idle": {}, "events": errors}}) == errors  # a wait's
    assert events_in({"result": {"events": 3}}) == {}
    assert events_in({"result": "path"}) == {}
    assert reply_of({"result": {"events": errors}}).shown == errors
