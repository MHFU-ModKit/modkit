# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import struct

import pytest
from mhfu import addresses
from mhfu.memory import Image
from mhfu.structs import FrameworkStatus

ALL_THREADS = {name: 1 for name in addresses.FW_THREAD.names}


def make_status(beats, layout=None):
    """A FrameworkStatus whose beats are `beats` (threads left out stay 0)."""
    raw = bytearray(addresses.FW_STATUS.size or 0)
    struct.pack_into("<2I", raw, 0, addresses.FW_CANARY, layout or addresses.FW_LAYOUT)
    for name, beat in beats.items():
        offset = addresses.FW_STATUS.BEATS + 4 * (addresses.FW_THREAD.number(name) - 1)
        struct.pack_into("<I", raw, offset, beat)
    return FrameworkStatus(Image(bytes(raw), 0x1000), 0x1000)


@pytest.fixture(name="status")
def status_factory():
    return make_status
