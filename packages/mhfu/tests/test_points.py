# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import tomllib

import pytest
from mhfu import points

WALL = points.Point("wall", 97, (11000.0, 360.0, 5000.0), note="Tigrex gets stuck")
LEDGE = points.Point("ledge", 99, (15400.0, 0.0, 7950.0), "climb", 157.0)


def test_round_trip():
    assert points.parse(points.dump([WALL, LEDGE])) == [WALL, LEDGE]
    assert "kind" not in points.dump([WALL])[0]


def test_load(tmp_path):
    (tmp_path / "map.toml").write_text(
        '[map]\nname = "snow"\n\n[[point]]\nname = "ledge"\nstage = 99\n'
        'at = [15400, 0, 7950]\nkind = "climb"\nheading = 157\n'
    )
    assert points.load(tmp_path) == [LEDGE]
    assert points.load(tmp_path / "map.toml")[0].ground_point == (15400.0, 7950.0)


def test_no_points(tmp_path):
    (tmp_path / "map.toml").write_text('[map]\nname = "x"\n')
    assert points.load(tmp_path) == []


@pytest.mark.parametrize(
    ("table", "match"),
    [
        ({"stage": 97, "at": [0, 0, 0]}, "name"),
        ({"name": "a", "stage": True, "at": [0, 0, 0]}, "stage"),
        ({"name": "a", "stage": 999, "at": [0, 0, 0]}, "no stage"),
        ({"name": "a", "stage": 97, "at": [0, 0]}, "at"),
        ({"name": "a", "stage": 97, "at": [0, 0, 0], "kind": "door"}, "kind"),
        ({"name": "a", "stage": 97, "at": [0, 0, 0], "kind": "climb"}, "heading"),
        ({"name": "a", "stage": 97, "at": [0, 0, 0], "heading": 3}, "heading"),
        ({"name": "a", "stage": 97, "at": [0, 0, 0], "colour": 1}, "unknown"),
        ({"name": " a", "stage": 97, "at": [0, 0, 0]}, "padded"),
    ],
)
def test_bad_tables(table, match):
    with pytest.raises(points.PointError, match=match):
        points.parse([table])


def test_names_are_unique():
    with pytest.raises(points.PointError, match="twice: wall"):
        points.parse(points.dump([WALL, WALL]))


def test_bad_toml(tmp_path):
    (tmp_path / "map.toml").write_text("[map\n")
    with pytest.raises(points.PointError, match="map.toml"):
        points.load(tmp_path)


def test_find():
    assert points.find([WALL, LEDGE], "ledge") is LEDGE
    with pytest.raises(KeyError, match="known: wall"):
        points.find([WALL], "door")


def test_parse_reads_toml():
    data = tomllib.loads('[[point]]\nname = "p"\nstage = 98\nat = [1, 2.5, 3]\n')
    assert points.parse(data["point"]) == [points.Point("p", 98, (1.0, 2.5, 3.0))]


def test_on_stage(monkeypatch):
    frames = {97: ("snow",), 106: ("snow",), 98: ("camp",)}
    monkeypatch.setattr(points, "frame", lambda game, stage: frames[stage])
    night = points.Point("n", 106, (0.0, 0.0, 0.0))
    camp = points.Point("c", 98, (0.0, 0.0, 0.0))
    assert points.on_stage([WALL, night, camp], 97, game=object()) == [WALL, night]
    assert points.on_stage([WALL, night, camp], 97, game=None) == [WALL]


def test_frame_of_the_snowy_twins():
    game = pytest.importorskip("mhfu.files").Extracted
    try:
        found_game = game.find()
    except FileNotFoundError:
        pytest.skip("MHFU_DATA is not set")
    assert (
        points.frame(found_game, 97)
        == points.frame(found_game, 106)
        != points.frame(found_game, 98)
    )
