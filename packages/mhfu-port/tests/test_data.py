# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu_port.data import Data


def test_find(tmp_path, monkeypatch):
    for game in ("fu", "p3rd"):
        (tmp_path / game / "data_files").mkdir(parents=True)
    monkeypatch.setenv("MHFU_DATA", str(tmp_path / "fu"))
    monkeypatch.setenv("MHP3RD_DATA", str(tmp_path / "p3rd" / "data_files"))
    data = Data.find()
    assert (data.mhfu.root, data.p3rd.root) == (tmp_path / "fu", tmp_path / "p3rd")
    monkeypatch.delenv("MHP3RD_DATA")
    data = Data.find({"MHFU_DATA": tmp_path / "p3rd"})
    assert data.mhfu.root == tmp_path / "p3rd"
    for missing in (lambda: data.p3rd, lambda: data.ready("mhp3rd")):
        with pytest.raises(FileNotFoundError, match="--p3rd-data or set MHP3RD_DATA"):
            missing()
    Data(data.mhfu, data.mhfu).ready("mhp3rd")
    monkeypatch.delenv("MHFU_DATA")
    alone = Data.find({"MHP3RD_DATA": tmp_path / "p3rd"})
    assert alone.p3rd.root == tmp_path / "p3rd"
    for missing in (lambda: alone.mhfu, lambda: alone.ready("mhp3rd")):
        with pytest.raises(FileNotFoundError, match="--data or set MHFU_DATA"):
            missing()
