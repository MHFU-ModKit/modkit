# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
from pathlib import Path

import pytest
from mhfu_sim import sandbox

TEXT = 'libs = ["_G", "table"]\nremoved = ["load", "rawget"]\n'


def test_parse_keeps_the_order(tmp_path: Path) -> None:
    (tmp_path / "sandbox.toml").write_text(TEXT, encoding="utf-8")
    box = sandbox.load(tmp_path / "sandbox.toml")
    assert (box.libs, box.removed) == (("_G", "table"), ("load", "rawget"))
    assert box.closed == ("coroutine", "io", "os", "string", "math", "utf8", "debug")


@pytest.mark.parametrize(
    ("text", "error"),
    [
        (TEXT + "extra = []\n", "the keys are"),
        (TEXT.replace('"load"', "1"), "removed is not a list of names"),
        (TEXT.replace('"load"', '"lo ad"'), "removed is not a list of names"),
        (TEXT.replace('"table"', '"_G"'), "libs names one twice"),
        (TEXT.replace('"table"', '"package"'), "package is not"),
        (TEXT.replace('"table"', '"socket"'), "socket is not"),
        (TEXT.replace('"_G", ', ""), "_G, is not opened"),
    ],
)
def test_parse_rejects(text: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        sandbox.parse(text)
