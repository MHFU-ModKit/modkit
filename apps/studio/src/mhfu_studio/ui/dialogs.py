# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The window's questions: file, text and colour dialogs and message boxes. Each is a named box
built by a function, so tests, bug hunting and the driver meet one seam; tests replace the `ask_*`
functions."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog,
    QDialog,
    QFileDialog,
    QInputDialog,
    QMessageBox,
    QWidget,
)

from mhfu_studio.shell import places
from mhfu_studio.shell.studio import doc_name
from mhfu_studio.shell.text import plain

if TYPE_CHECKING:
    from mhfu_studio.shell.studio import Studio
    from mhfu_studio.shell.workspace import Workspace

Answer = Literal["save", "discard", "cancel"]
ALL = "All files (*)"


def filters(workspaces: Iterable[Workspace]) -> str:
    """Their filter pairs ("Map document", "map.toml", ...) as one Qt filter."""
    out: list[str] = []
    for workspace in workspaces:
        pairs: Sequence[str] = workspace.filters
        for name, pattern in zip(pairs[::2], pairs[1::2], strict=True):
            filter_text = f"{name} ({pattern})"
            if filter_text not in out and filter_text != ALL:
                out.append(filter_text)
    return ";;".join([*out, ALL])


def _folder(studio: Studio) -> str:
    doc = studio.active.document
    path = None if doc is None else doc.path
    return str(path.parent if path is not None else Path.cwd())


def _run(box: QDialog) -> bool:
    accepted = bool(box.exec())
    box.deleteLater()
    return accepted


def file_box(
    parent: QWidget,
    name: str,
    title: str,
    start: str = "",
    *,
    name_filter: str = ALL,
    mode: QFileDialog.FileMode = QFileDialog.FileMode.ExistingFile,
    save: bool = False,
) -> QFileDialog:
    """A file or folder dialog named `name`; `start` is a folder, or a file to preselect."""
    box = QFileDialog(parent, title, start)
    box.setObjectName(name)
    box.setFileMode(mode)
    box.setNameFilter(name_filter)
    if save:
        box.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
    return box


def _chosen(box: QFileDialog) -> Path | None:
    return Path(box.selectedFiles()[0]) if _run(box) and box.selectedFiles() else None


def ask_open(parent: QWidget, studio: Studio) -> Path | None:
    """Any workspace's document; the active workspace's kind is offered first."""
    return _chosen(
        file_box(
            parent,
            "open_document",
            "Open a document",
            _folder(studio),
            name_filter=filters([studio.active, *studio.workspaces]),
        )
    )


def open_document(parent: QWidget, studio: Studio) -> None:
    """Asks for a document and opens it (`Studio.open_later`); says why when it did not open
    (a cancel is silent, a wait shows on the start page)."""
    path = ask_open(parent, studio)
    if path is not None and not studio.open_later(path) and studio.opening is None:
        if studio.message:
            warn(parent, "Not opened", plain(studio.message))


def ask_folder(parent: QWidget, place: places.Place) -> Path | None:
    """A folder for `place`, the dialog starting where it is now."""
    now = places.find(place).path
    return ask_directory(
        parent,
        "choose_place",
        f"Choose the {place.name}",
        str(now if now is not None else Path.home()),
    )


def ask_directory(parent: QWidget, name: str, title: str, start: str = "") -> Path | None:
    """A folder; None for Cancel."""
    return _chosen(file_box(parent, name, title, start, mode=QFileDialog.FileMode.Directory))


def ask_picture(parent: QWidget, title: str) -> Path | None:
    """A PNG; None for Cancel."""
    return _chosen(file_box(parent, "choose_picture", title, name_filter="PNG images (*.png)"))


def save_start(workspace: Workspace) -> Path:
    """Where Save As starts: the document's file, else what it suggests in the documents folder
    under the workspace's name (never the working directory, a source checkout)."""
    doc = workspace.document
    if doc is not None and doc.path is not None:
        return doc.path
    root = places.path(places.DOCUMENTS) / workspace.name
    return root / doc.suggested() if doc is not None else root


def _make_folder(folder: Path) -> list[Path]:
    """`folder` and the parents it needed (Qt starts only in a folder); those this call made."""
    made = [parent for parent in (folder, *folder.parents) if not parent.exists()]
    folder.mkdir(parents=True, exist_ok=True)
    return made


def _drop_if_empty(made: list[Path], chosen: Path | None) -> None:
    """The folders `_make_folder` made, innermost first, as far as they are still empty and the
    chosen file is not under them."""
    for folder in made:
        keep = chosen is not None and chosen.is_relative_to(folder)
        if not keep and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def ask_save_as(parent: QWidget, workspace: Workspace) -> Path | None:
    start = save_start(workspace)
    made = _make_folder(start.parent)
    chosen = None
    try:
        chosen = _chosen(
            file_box(
                parent,
                "save_document",
                f"Save {doc_name(workspace)} as",
                str(start),
                name_filter=filters([workspace]),
                mode=QFileDialog.FileMode.AnyFile,
                save=True,
            )
        )
        return chosen
    finally:
        _drop_if_empty(made, chosen)


def text_box(
    parent: QWidget, name: str, title: str, label: str, text: str = "", *, lines: bool = False
) -> QInputDialog:
    """A one-line (or, with `lines`, multi-line) text question named `name`."""
    box = QInputDialog(parent)
    box.setObjectName(name)
    box.setWindowTitle(title)
    box.setLabelText(label)
    box.setTextValue(text)
    if lines:
        box.setOption(QInputDialog.InputDialogOption.UsePlainTextEditForTextInput)
    return box


def ask_text(
    parent: QWidget, name: str, title: str, label: str, text: str = "", *, lines: bool = False
) -> str | None:
    """What the user typed; None for Cancel."""
    box = text_box(parent, name, title, label, text, lines=lines)
    return box.textValue() if _run(box) else None


def colour_box(parent: QWidget, name: str, title: str, start: QColor) -> QColorDialog:
    box = QColorDialog(start, parent)
    box.setObjectName(name)
    box.setWindowTitle(title)
    return box


def ask_colour(parent: QWidget, name: str, title: str, start: QColor) -> QColor | None:
    """A colour; None for Cancel."""
    box = colour_box(parent, name, title, start)
    return box.currentColor() if _run(box) else None


def unsaved_box(parent: QWidget, names: Sequence[str]) -> QMessageBox:
    """Save, Discard or Cancel for every document in `names` at once."""
    buttons = QMessageBox.StandardButton
    box = QMessageBox(
        QMessageBox.Icon.Question,
        "Unsaved edits",
        f"Save the edits to {', '.join(names)} first? Edits you don't save are lost.",
        buttons.Save | buttons.Discard | buttons.Cancel,
        parent,
    )
    box.setObjectName("unsaved")
    box.setDefaultButton(buttons.Save)
    return box


def confirm_unsaved(parent: QWidget, names: Sequence[str]) -> Answer:
    box = unsaved_box(parent, names)
    box.exec()
    got = box.standardButton(box.clickedButton()) if box.clickedButton() else None
    box.deleteLater()
    buttons = QMessageBox.StandardButton
    return "save" if got == buttons.Save else "discard" if got == buttons.Discard else "cancel"


def revert_box(parent: QWidget, name: str) -> QMessageBox:
    """Revert or Cancel for `name`; Cancel is the default, so Enter never discards."""
    buttons = QMessageBox.StandardButton
    box = QMessageBox(
        QMessageBox.Icon.Question,
        "Revert",
        f"Discard the unsaved edits to {name} and go back to the saved file?",
        buttons.Cancel,
        parent,
    )
    box.setObjectName("revert")
    box.addButton("Revert", QMessageBox.ButtonRole.DestructiveRole)
    box.setDefaultButton(buttons.Cancel)
    box.setEscapeButton(buttons.Cancel)
    return box


def confirm_revert(parent: QWidget, name: str) -> bool:
    box = revert_box(parent, name)
    box.exec()
    got = box.clickedButton()
    box.deleteLater()
    return got is not None and box.buttonRole(got) == QMessageBox.ButtonRole.DestructiveRole


def warn_box(parent: QWidget, title: str, text: str) -> QMessageBox:
    box = QMessageBox(QMessageBox.Icon.Warning, title, text, QMessageBox.StandardButton.Ok, parent)
    box.setObjectName("warning")
    return box


def warn(parent: QWidget, title: str, text: str) -> None:
    box = warn_box(parent, title, text)
    box.exec()
    box.deleteLater()
