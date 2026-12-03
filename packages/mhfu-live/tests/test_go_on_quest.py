# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import pytest
from mhfu.cli import main
from mhfu_live import Launcher, Session, boot, hall, quests


@pytest.fixture
def run(monkeypatch, fake, no_launcher_env):
    """`mhfu go-on-quest` on the fake, with the flows replaced by a log of what ran."""
    calls = []
    launched = []

    def launch(launcher, **kwargs):
        launched.append((launcher, kwargs))
        return Session.attach(fake.port, timeout=5)

    card = quests.Card(
        3, "Hunt the Velocidrome", "Hunt a Velocidrome", "", "", ("Velocidrome",), ""
    )
    monkeypatch.setattr(Session, "launch", launch)
    monkeypatch.setattr(boot, "to_village", lambda _, language: calls.append(("village", language)))
    monkeypatch.setattr(hall, "in_hall", lambda _: False)
    monkeypatch.setattr(hall, "enter", lambda _: calls.append(("enter hall",)) or True)
    monkeypatch.setattr(
        quests, "open_board", lambda _, rank, **kwargs: calls.append(("board", rank, kwargs))
    )
    monkeypatch.setattr(quests, "list_quests", lambda _: [card])

    def take(live_session, rank, name, **kwargs):
        kwargs.pop("log")
        calls.append(("take", rank, name, kwargs))
        return quests.Taken(card, 98 if kwargs["leave"] else None)

    monkeypatch.setattr(quests, "take", take)

    def run_command(*argv):
        calls.clear()
        return main(["go-on-quest", *argv]), calls, launched

    return run_command


def test_to_the_quest(run, capsys):
    code, calls, launched = run("--rank", "1", "--quest", "Velocidrome", "--docker")
    assert code == 0
    assert calls == [
        ("village", "english"),
        ("take", 1, "Velocidrome", {"board": "elder", "counter": "counter_low", "leave": True}),
    ]
    [(launcher, launch_kwargs)] = launched
    assert launcher == Launcher(docker=True)
    assert launch_kwargs == {"cold": True, "stop_on_exit": False}
    assert "area index 98" in capsys.readouterr().out


def test_until_village(run):
    code, calls, _ = run("--until", "village", "--language", "deutsch", "--stop")
    assert code == 0 and calls == [("village", "deutsch")]


def test_list_at_the_hall(run, capsys):
    code, calls, _ = run("--board", "hall", "--counter", "counter_high", "--list")
    assert code == 0
    assert calls[1:] == [
        ("enter hall",),
        ("board", 0, {"board": "hall", "counter": "counter_high"}),
    ]
    assert " 3  Hunt the Velocidrome" in capsys.readouterr().out


def test_no_depart(run):
    code, calls, _ = run("--quest", "velo", "--no-depart")
    assert code == 0
    assert calls[-1][3]["leave"] is False


@pytest.mark.parametrize("argv", [[], ["--slot", "1", "--list"]])
def test_refuses_before_booting(run, argv, capsys):
    code, calls, launched = run(*argv)
    assert code == 2 and not calls and not launched
    assert "mhfu go-on-quest:" in capsys.readouterr().err


def test_a_failure_is_one_line(run, monkeypatch, capsys):
    def take(live_session, rank, name, **kwargs):
        raise quests.NoContractError("no contract for 'velo' in 3 attempts")

    monkeypatch.setattr(quests, "take", take)
    code, _, _ = run("--quest", "velo")
    assert code == 1
    assert capsys.readouterr().err == "mhfu go-on-quest: no contract for 'velo' in 3 attempts\n"


def test_go_on_quest_stops_where_it_is_told(run, fake):
    seen = []
    session = Session.attach(fake.port, timeout=5)
    quests_calls = []
    for until in ("village", "board", "accepted"):
        quests_calls.append(
            quests.go_on_quest(session, until=until, quest="velo", rank=1, log=seen.append)
        )
    assert quests_calls[:2] == [None, None] and quests_calls[2].area is None
    assert "village" in seen
    with pytest.raises(ValueError, match="needs a quest name"):
        quests.go_on_quest(session, until="quest")
    session.close()
