# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
import dataclasses
import tomllib
from pathlib import Path
from typing import Any

import pytest
from ui_driver import tasks
from ui_driver.tasks import Copy, Game, Start, Step, Success, TaskError

GOOD = """\
schema = 1
name = "demo"
app = "studio"
goal = "Do the thing."
needs = ["mhfu_data"]
budget = { actions = 10, minutes = 5 }

[start]
args = ["--workspace", "map"]
copy = [{ source = "brains/em75.toml", target = "brains/em75.toml" }]

[[success]]
schema = "map-document"
file = "{session}/map.toml"

[[success]]
file = "{session}/st098.json"
holds = "any([op for op in doc if op['op'] == 'collision'])"

[[step]]
method = "select"
params = { target = "studio/map/Areas/areas", item = "Base Camp" }

[[step]]
method = "click"
params = { target = { within = "studio/map/Game", role = "button", text = "Send" } }
"""
NAMES = frozenset({"studio/map/Areas/areas", "studio/map/Game", "studio/map/Game/push.*"})


def write(tmp_path: Path, text: str, name: str = "demo.toml") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_a_good_file_loads_and_is_sound(tmp_path: Path) -> None:
    task = tasks.load(write(tmp_path, GOOD))
    assert (task.name, task.app, task.budget.actions, task.start.args) == (
        "demo",
        "studio",
        10,
        ("--workspace", "map"),
    )
    assert task.start.copy[0].target == "brains/em75.toml" and len(task.step) == 2
    assert [each.kind for each in task.success] == ["schema", "holds"]
    assert tasks.problems(task, NAMES) == []


def broken(old: str, new: str) -> str:
    assert old in GOOD
    return GOOD.replace(old, new)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (broken("schema = 1\n", "schema = 2\n"), "schema must be 1"),
        (broken('app = "studio"\n', 'app = "studio"\nwho = 1\n'), "no who"),
        (broken('goal = "Do the thing."', 'goal = ""'), "goal must be a non-empty string"),
        (broken("actions = 10", "actions = 0"), "budget.actions"),
        (
            broken('args = ["--workspace", "map"]', "args = 3"),
            "start.args must be a list of strings",
        ),
        (
            broken(
                'copy = [{ source = "brains/em75.toml", target = "brains/em75.toml" }]', "copy = 4"
            ),
            "start.copy",
        ),
        (broken("params = { target", "params = 3\n#"), "params must be a table"),
        ("name = ", "Invalid value"),
    ],
)
def test_a_bad_file_names_its_fault(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(TaskError, match=message):
        tasks.load(write(tmp_path, text))


def test_a_section_that_is_not_a_table_is_refused(tmp_path: Path) -> None:
    with pytest.raises(TaskError, match="budget must be a table"):
        tasks.load(write(tmp_path, broken("budget = { actions = 10, minutes = 5 }", "budget = 3")))
    cut = GOOD.split("[[step]]")[0].replace("\n[start]", "step = 3\n\n[start]")
    with pytest.raises(TaskError, match="array of tables"):
        tasks.load(write(tmp_path, cut))
    with pytest.raises(TaskError, match="game.lane"):
        tasks.load(write(tmp_path, GOOD + "\n[game]\nlane = 'yes'\n"))
    with pytest.raises(TaskError, match="state must be a table"):
        tasks.load(write(tmp_path, GOOD + '\n[[success]]\nnode = "a"\nstate = 3\n'))


def sound(**changes: Any) -> tasks.Task:
    base = tasks.parse(tomllib.loads(GOOD))
    return dataclasses.replace(base, **changes)


def test_a_path_outside_the_golden_is_a_problem() -> None:
    step = Step("click", {"target": "studio/map/Nope"})
    found = tasks.problems(sound(step=(step,)), NAMES)
    assert found == ["step 1 (click): target 'studio/map/Nope' is not in the names golden"]


def test_a_keyed_path_folds_to_the_golden_wildcard() -> None:
    step = Step("click", {"target": "studio/map/Game/push.sky"})
    assert tasks.problems(sound(step=(step,)), NAMES) == []


def test_a_container_may_be_the_parent_of_a_golden_name() -> None:
    inside = Step("find", {"within": "studio/map", "role": "button"})
    assert tasks.problems(sound(step=(inside,)), NAMES) == []
    outside = Step("click", {"target": "studio/map"})  # a target must be a control itself
    assert tasks.problems(sound(step=(outside,)), NAMES)


def test_without_a_golden_paths_are_not_checked() -> None:
    step = Step("click", {"target": "studio/anything"})
    assert tasks.problems(sound(step=(step,)), None) == []


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"target": "w42"}, "is a ref"),
        ({"target": 3}, "must be a path or a query"),
        ({"target": {"within": "studio/map/Nope"}}, "target.within"),
        ({"deep": 1}, "takes no deep"),
        ({"for": {"target": "studio/map/Nope", "state": {}}}, "for.target"),
    ],
)
def test_a_step_that_cannot_be_sent_is_a_problem(params: dict[str, Any], message: str) -> None:
    method = "wait" if "for" in params else "click"
    found = tasks.problems(sound(step=(Step(method, params),)), NAMES)
    assert len(found) == 1 and message in found[0]


def test_an_unknown_method_is_a_problem() -> None:
    assert "no method" in tasks.problems(sound(step=(Step("poke"),)), NAMES)[0]


@pytest.mark.parametrize(
    ("success", "message"),
    [
        (Success(file="{session}/a"), "give schema+file"),
        (Success(command="x", node="y"), "give schema+file"),
        (Success(file="{nope}/a", holds="1"), "no field {nope}"),
        (Success(command="run {nope}"), "no field {nope}"),
        (Success(file="{session}/a", holds="1 +"), "not an expression"),
        (Success(node="studio/map/Nope"), "not in the names golden"),
        (Success(command="x", state={"enabled": True}), "state belongs to a node"),
    ],
)
def test_a_success_that_cannot_be_checked_is_a_problem(success: Success, message: str) -> None:
    found = tasks.problems(sound(success=(success,)), NAMES)
    assert any(message in each for each in found), found


def test_the_task_as_a_whole_is_checked() -> None:
    odd = sound(
        app="gimp",
        needs=("data",),
        game=Game(lane=True),
        success=(),
        step=(),
        start=Start(copy=(Copy("/abs", "../out"),), args=("{bad}",)),
    )
    found = "\n".join(tasks.problems(odd, NAMES))
    for want in (
        "app must be one of",
        "'data' is not one of",
        "go together",
        "at least one [[success]]",
        "at least one [[step]]",
        "start.copy.target",
        "start.copy.source",
        "no field {bad}",
    ):
        assert want in found


def test_the_names_golden_is_read_and_found_beside_the_app(tmp_path: Path) -> None:
    golden = tmp_path / "app" / "tests" / "ui" / "golden"
    golden.mkdir(parents=True)
    (golden / "names.txt").write_text("a/b\n\nc/d\n", encoding="utf-8")
    (tmp_path / "app" / "tasks").mkdir()
    task_file = tmp_path / "app" / "tasks" / "x.toml"
    assert tasks.golden_of(task_file) == golden / "names.txt"
    assert tasks.load_names(golden / "names.txt") == {"a/b", "c/d"}
    assert tasks.golden_of(tmp_path / "nowhere" / "tasks" / "x.toml") is None


def test_fill_replaces_the_fields() -> None:
    assert tasks.fill("{root}/x {lane}", root="R", lane=3) == "R/x 3"


def test_a_serve_helper_is_one_command_with_known_fields() -> None:
    odd = sound(game=Game(serve=("a {port}", "b {nope}")))
    found = "\n".join(tasks.problems(odd, NAMES))
    assert "game.serve takes one command" in found and "no field {nope}" in found
    assert tasks.problems(sound(game=Game(serve=("a {port}",))), NAMES) == []


def test_the_serve_table_loads(tmp_path: Path) -> None:
    text = GOOD + '\n[game]\nserve = ["python -m helper"]\n'
    assert tasks.load(write(tmp_path, text)).game.serve == ("python -m helper",)


def test_a_dialog_the_task_names_is_not_checked_against_the_golden() -> None:
    step = Step("type", {"target": "studio/save_document/fileNameEdit", "text": "x"})
    assert tasks.problems(sound(step=(step,)), NAMES)
    assert tasks.problems(sound(step=(step,), transient=("studio/save_document",)), NAMES) == []


def test_step_parameters_may_use_the_fields_and_only_those() -> None:
    ok = Step("type", {"target": "studio/map/Game", "text": "{session}/map.toml"})
    assert tasks.problems(sound(step=(ok,)), NAMES) == []
    bad = Step("type", {"target": "studio/map/Game", "text": ["{nope}"]})
    assert "no field {nope}" in tasks.problems(sound(step=(bad,)), NAMES)[0]


def test_fill_params_reaches_into_tables_and_lists() -> None:
    got = tasks.fill_params({"a": ["{lane}", {"b": "x{port}"}], "n": 1}, lane=3, port=9)
    assert got == {"a": ["3", {"b": "x9"}], "n": 1}


def test_a_transient_pattern_covers_keyed_controls() -> None:
    step = Step("click", {"target": "studio/map/Bar/crumb.3"})
    assert tasks.problems(sound(step=(step,)), NAMES)
    assert tasks.problems(sound(step=(step,), transient=("studio/map/Bar/crumb.*",)), NAMES) == []
