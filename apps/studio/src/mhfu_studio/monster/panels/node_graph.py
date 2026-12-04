# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""A node-graph view over NodeGraphQt that never owns the graph: the owner's document does.

The owner calls `GraphView.show(nodes, links)` after every edit (undo too); the view diffs by
node id and moves only what differs. A gesture comes out as an intent signal, one event-loop turn
late (so the owner may rebuild whatever the gesture touched), and the view holds the gesture's
change only until then: when no `show` came, the view goes back to what it last showed. A
refused edit therefore needs no code.

A node is compact: its title and a line or two of summary, no editors; what a node holds is
edited in the property bar (`properties.py`). NodeGraphQt's own model, commands and undo are
bypassed: its nodes are only items in a scene.

A `tree` canvas (the Brain tab's graph) flows down the page instead: ports at a node's top and
bottom, captions over the outputs, flags and chips from the owner's tags, no wires by hand.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from NodeGraphQt import BackdropNode, BaseNode, NodeGraph, Port
from NodeGraphQt.constants import LayoutDirectionEnum, PipeLayoutEnum
from NodeGraphQt.qgraphics.node_base import NodeItem
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QInputDevice,
    QKeyEvent,
    QMouseEvent,
    QNativeGestureEvent,
    QPainter,
    QPen,
    QShowEvent,
    QUndoCommand,
    QUndoStack,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsRectItem,
    QMenu,
    QStyleOptionGraphicsItem,
    QVBoxLayout,
    QWidget,
)

from mhfu_studio.monster.node_size import (
    FRAME_BOTTOM,
    FRAME_PAD,
    FRAME_TOP,
    NODE_W,
    SUMMARY_LINES,
    SUMMARY_X,
)
from mhfu_studio.shell.overlay import Color, Ink
from mhfu_studio.ui import kit, theme

Point = tuple[float, float]
#: a palette group: its title, and its kinds as (kind, title, tip)
PaletteGroup = tuple[str, Sequence[tuple[str, str, str]]]
#: a scroll without pixels moves this many pixels per angle unit (a notch of 120 is ~3 lines)
_ANGLE_PX = 0.5
#: the zoom per angle unit of a wheel, as NodeGraphQt has it, and the scale the canvas keeps to
_WHEEL = 1.001
_SCALE = (0.05, 3.0)
GLOW_WIDTH, GLOW_Z, GLOW_MUTED = 3.0, -1.5, 110
"""A lit frame's outline: its width, its depth (above a frame, under the nodes), and the alpha of
a muted frame's title."""
DIM, STAND_IN, FADED = 0.35, 0.8, 0.2
"""The opacity of a dimmed node, of a stand-in node, and of a wire faded back."""
PROXY_PX = 70.0
"""NodeGraphQt's on-screen node width under which a node hides its title and widgets."""
FIT_LEAST = 1.1 * PROXY_PX / NODE_W
"""The least scale a tree canvas fits to: its nodes stay above `PROXY_PX` wide."""
FLAG_W, CHIP_GAP, CHIP_PAD = 3.0, 4.0, 5.0
"""The width of a flagged node's outline, the gap between title-bar chips, and the room a chip
leaves round its text."""
FIT_SLACK = 1.02
"""What a fit to `FIT_LEAST` is scaled up by, for `fitInView`'s margin."""
TITLE_PAD, PORT_STEP, CAPTION_GAP = 16.0, 34.0, 10.0
"""A tree node's room round its title, the least spacing of its outputs, and the gap between two
captions."""
LINE_H, CAPTION_H, PORT_ROOM = 16.0, 14.0, 14.0
"""A tree node's link line, caption row, and the bottom edge's room for a port (its caption row
sits above it)."""


@dataclass(frozen=True)
class NodeSpec:
    """One node as the owner wants it drawn: a title, a `summary` of a line or two under it, a
    `badge` in its title bar, the `tip` it carries; `dim` draws it faded; `ref` draws a stand-in
    for a node shown elsewhere: dashed and a little faded.

    For a tree canvas: `captions` name each output (in `outputs` order) under the node, `link`
    is an underlined line of link text under the summary, `flag` outlines the node in the colour
    of that tag (`GraphView.set_tags`), and `marks` are chips in the title bar, each in its
    tag's colour."""

    id: str
    title: str
    role: str
    position: Point
    inputs: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    summary: str = ""
    badge: str = ""
    dim: bool = False
    tip: str = ""
    ref: bool = False
    captions: tuple[str, ...] = ()
    link: str = ""
    flag: str = ""
    marks: tuple[str, ...] = ()


@dataclass(frozen=True)
class FrameSpec:
    """A titled frame round the nodes `nodes` (ids), tinted by `role`. A `mark` follows the
    title, never cut; `muted` quiets the title, `lit` outlines the frame in the accent, a `flag`
    in the colour of that tag."""

    id: str
    title: str
    nodes: tuple[str, ...]
    role: str
    mark: str = ""
    muted: bool = False
    lit: bool = False
    flag: str = ""


@dataclass(frozen=True)
class LinkSpec:
    src: str
    src_port: str
    dst: str
    dst_port: str


# ---- NodeGraphQt, cut down to a scene of items -------------------------------------------- #


class _NoUndo(QUndoStack):
    """NodeGraphQt's undo stack, holding nothing: a command runs and is dropped."""

    def push(self, cmd: QUndoCommand) -> None:
        cmd.redo()

    def beginMacro(self, text: str) -> None:  # noqa: N802
        pass

    def endMacro(self) -> None:  # noqa: N802
        pass


class _Navigation(QObject):
    """The canvas as macOS canvas apps move: two-finger scroll pans; a pinch, Ctrl/Cmd+scroll and
    a mouse wheel zoom, within `_SCALE`. NodeGraphQt's own wheel zoom has no limit."""

    def __init__(self, viewer: Any) -> None:
        super().__init__(viewer)
        self._viewer = viewer
        viewer.viewport().installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if isinstance(event, QWheelEvent):
            if self._pad(event):
                self._pan(event.pixelDelta(), event.angleDelta())
            else:
                angle = event.angleDelta()
                self._zoom(_WHEEL ** (angle.y() or angle.x()), event.position().toPoint())
            return True
        if (
            isinstance(event, QNativeGestureEvent)
            and event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture
        ):
            self._zoom(1.0 + event.value(), event.position().toPoint())
            return True
        return False

    @staticmethod
    def _pad(event: QWheelEvent) -> bool:
        """A scroll from a touchpad (or any device sending pixels or phases), not zooming."""
        if event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier
        ):
            return False
        return (
            not event.pixelDelta().isNull()
            or event.phase() != Qt.ScrollPhase.NoScrollPhase
            or event.pointingDevice().type() == QInputDevice.DeviceType.TouchPad
        )

    def _pan(self, pixels: QPoint, angle: QPoint) -> None:
        """The content follows the fingers: the scene rect moves against them."""
        delta_x, delta_y = (
            (pixels.x(), pixels.y())
            if not pixels.isNull()
            else (angle.x() * _ANGLE_PX, angle.y() * _ANGLE_PX)
        )
        viewer = self._viewer
        scene_origin, scene_moved = (
            viewer.mapToScene(QPoint(0, 0)),
            viewer.mapToScene(QPoint(round(delta_x), round(delta_y))),
        )
        x, y, width, height = viewer.scene_rect()
        viewer.set_scene_rect(
            [
                x + scene_origin.x() - scene_moved.x(),
                y + scene_origin.y() - scene_moved.y(),
                width,
                height,
            ]
        )

    def _zoom(self, factor: float, anchor: QPoint) -> None:
        """Scales about `anchor` (view pixels); a canvas past a limit may still come back."""
        viewer = self._viewer
        now = viewer.transform().m11()
        low, high = min(_SCALE[0], now), max(_SCALE[1], now)
        scale = min(max(factor, low / now), high / now)
        viewer.scale(scale, scale, viewer.mapToScene(anchor))


class _Hover(QObject):
    """The node under the mouse, to `callback`, each time it changes; None off any node and while a
    button is held."""

    def __init__(
        self,
        viewer: Any,
        node_at: Callable[[QPoint], str | None],
        callback: Callable[[str | None], object],
    ) -> None:
        super().__init__(viewer)
        self._node_at, self._callback = node_at, callback
        self._now: str | None = None
        viewer.viewport().setMouseTracking(True)
        viewer.viewport().installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if isinstance(event, QMouseEvent) and event.type() == QEvent.Type.MouseMove:
            held = event.buttons() != Qt.MouseButton.NoButton
            self._tell(None if held else self._node_at(event.position().toPoint()))
        elif event.type() in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress, QEvent.Type.Wheel):
            self._tell(None)
        return False

    def _tell(self, node: str | None) -> None:
        if node != self._now:
            self._now = node
            self._callback(node)


def _tuples(body: QColor, edge: QColor) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """A node's body and edge colours as the (r, g, b, a) tuples NodeGraphQt takes."""
    return (
        (body.red(), body.green(), body.blue(), 255),
        (edge.red(), edge.green(), edge.blue(), 255),
    )


def wrap(text: str, metrics: QFontMetricsF, width: float, lines: int = SUMMARY_LINES) -> list[str]:
    """`text` in at most `lines` lines of `width`: words kept, the last line elided."""
    out: list[str] = []
    line = ""
    words = text.split()
    for index, word in enumerate(words):
        tried = f"{line} {word}".strip()
        if metrics.horizontalAdvance(tried) <= width or not line:
            line = tried
            continue
        out.append(line)
        line = word
        if len(out) == lines - 1:
            line = " ".join(words[index:])
            break
    if line:
        out.append(metrics.elidedText(line, Qt.TextElideMode.ElideRight, width))
    return out[:lines]


class _Item(NodeItem):  # type: ignore[misc]
    """A node's drawing: a summary under the title, a badge in the title bar, a dashed edge for a
    reference, and no renaming. It overrides `calc_size` (room for the summary, at least
    `NODE_W` wide), `paint` (draws those), `align_label` and `align_ports` (a tree's) and
    `mouseDoubleClickEvent`.

    A `tree` node has one input at the top middle and its outputs along the bottom edge, each
    with a caption above it; it is as wide as its title bar, chips and captions need."""

    badge = ""
    summary = ""
    ref = False
    #: the node's body and edge colours, for a reference's dashed edge
    body: QColor | None = None
    edge: QColor | None = None
    tree = False
    captions: tuple[str, ...] = ()
    link = ""
    #: the outline of a flagged node, and the chips in the title bar
    flag: QColor | None = None
    chips: tuple[tuple[str, QColor], ...] = ()

    @staticmethod
    def _font() -> QFont:
        font = QFont(QApplication.font())
        font.setPointSizeF(9.0)
        return font

    @staticmethod
    def _small(*, bold: bool = False, underline: bool = False) -> QFont:
        font = QFont(QApplication.font())
        font.setPointSizeF(8.0)
        font.setBold(bold)
        font.setUnderline(underline)
        return font

    def _lines(self, width: float) -> list[str]:
        return wrap(self.summary, QFontMetricsF(self._font()), width - 2 * SUMMARY_X)

    def _top(self) -> float:
        return float(self.text_item.boundingRect().height()) + 6.0

    def _chip_widths(self) -> list[float]:
        metrics = QFontMetricsF(self._small(bold=True))
        return [metrics.horizontalAdvance(text) + 2 * CHIP_PAD for text, _ in self.chips]

    def _right(self) -> float:
        """The room the chips and the badge take at the right of the title bar."""
        parts = self._chip_widths()
        if self.badge:
            parts.append(QFontMetricsF(self._small(bold=True)).horizontalAdvance(self.badge))
        return sum(parts) + CHIP_GAP * len(parts)

    def _tree_size(self) -> tuple[float, float]:
        metrics = QFontMetricsF(self._small())
        caps = max((metrics.horizontalAdvance(caption) for caption in self.captions), default=0.0)
        step = max(caps + CAPTION_GAP, PORT_STEP)
        width = max(
            NODE_W,
            float(self.text_item.boundingRect().width()) + self._right() + 2 * TITLE_PAD,
            (len(self.outputs) + 1) * step,
        )
        height = self._top() + len(self._lines(width)) * QFontMetricsF(self._font()).height()
        height += LINE_H * bool(self.link) + CAPTION_H * any(self.captions)
        return width, height + PORT_ROOM

    def calc_size(self, extra_width: float = 0.0, extra_height: float = 0.0) -> tuple[float, float]:
        if self.tree:
            return self._tree_size()
        width, height = super().calc_size(extra_width, extra_height)
        width = max(float(width), NODE_W)
        if not self.summary:
            return width, float(height)
        body = len(self._lines(width)) * QFontMetricsF(self._font()).height()
        return width, max(float(height), self._top() + body + 8.0)

    # NodeGraphQt calls this by keyword (h_offset=), so the name stays.
    # pylint: disable-next=override-argument-name
    def align_label(self, h_offset: float = 0.0, v_offset: float = 0.0) -> None:
        if not self.tree:
            super().align_label(h_offset, v_offset)
            return
        self.text_item.setPos(TITLE_PAD / 2 + h_offset, self.boundingRect().y() + v_offset)

    def align_ports(self, v_offset: float = 0.0) -> None:
        """A tree: the input at the top middle, the outputs spread along the bottom edge."""
        if not self.tree:
            super().align_ports(v_offset)
            return
        for ports, y in ((self.inputs, 0.0), (self.outputs, float(self.height))):
            for index, port in enumerate(ports):
                box = port.boundingRect()
                x = self.width * (index + 1) / (len(ports) + 1)
                port.setPos(x - box.width() / 2, y - box.height() / 2)

    def paint(
        self, painter: QPainter, option: QStyleOptionGraphicsItem, widget: QWidget | None
    ) -> None:
        super().paint(painter, option, widget)
        area = QRectF(self.boundingRect()).adjusted(1.0, 1.0, -1.0, -1.0)
        if self.ref and self.body is not None and self.edge is not None:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(self.body, 3.0))  # over the solid edge, then dashed
            painter.drawRoundedRect(area, 3.0, 3.0)
            painter.setPen(QPen(self.edge, 1.6, Qt.PenStyle.DashLine))
            painter.drawRoundedRect(area, 3.0, 3.0)
        if self.flag is not None:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(self.flag, FLAG_W))
            painter.drawRoundedRect(area.adjusted(1.0, 1.0, -1.0, -1.0), 3.0, 3.0)
        self._paint_text(painter)
        self._paint_title_bar(painter)
        if self.tree:
            self._paint_below(painter)

    def _paint_text(self, painter: QPainter) -> None:
        if not self.summary:
            return
        painter.setFont(self._font())
        painter.setPen(theme.color(Ink.TEXT))
        metrics = painter.fontMetrics()
        for index, text in enumerate(self._lines(self.width)):
            y = self._top() + (index + 1) * metrics.height() - metrics.descent()
            painter.drawText(QPointF(SUMMARY_X, y), text)

    def _paint_title_bar(self, painter: QPainter) -> None:
        """The badge at the right end of the title bar and the chips before it."""
        font = self._small(bold=True)
        painter.setFont(font)
        painter.setPen(theme.color(Ink.TEXT))
        right = self.width - 8.0
        if self.badge:
            area = QRectF(self.boundingRect()).adjusted(0.0, 3.0, -8.0, 0.0)
            painter.drawText(
                area, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, self.badge
            )
            right -= painter.fontMetrics().horizontalAdvance(self.badge) + CHIP_GAP
        high = painter.fontMetrics().height() + 2.0
        for (text, color), wide in reversed(
            list(zip(self.chips, self._chip_widths(), strict=True))
        ):
            chip = QRectF(right - wide, 3.0, wide, high)
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(chip, 3.0, 3.0)
            painter.setPen(theme.mark("ink"))  # the text a mark's fill is made for
            painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, text)
            right -= wide + CHIP_GAP

    def _paint_below(self, painter: QPainter) -> None:
        """A tree's link line under the summary, and a caption over each output."""
        height = QFontMetricsF(self._font()).height()
        if self.link:
            painter.setFont(self._small(underline=True))
            painter.setPen(theme.accent())
            y = self._top() + len(self._lines(self.width)) * height + LINE_H - 3.0
            painter.drawText(QPointF(SUMMARY_X, y), self.link)
        if not any(self.captions):
            return
        painter.setFont(self._small())
        painter.setPen(theme.text(muted=True))
        metrics = painter.fontMetrics()
        room = self.width / (len(self.outputs) + 1) - 2.0
        for port, text in zip(self.outputs, self.captions, strict=False):
            shown = metrics.elidedText(text, Qt.TextElideMode.ElideRight, round(room))
            centre = port.x() + port.boundingRect().width() / 2
            y = self.height - PORT_ROOM - 3.0
            painter.drawText(QPointF(centre - metrics.horizontalAdvance(shown) / 2, y), shown)

    def mouseDoubleClickEvent(self, event: Any) -> None:  # noqa: N802
        event.accept()  # NodeGraphQt would edit the title here; a title is the owner's
        viewer = self.viewer()
        if viewer is not None and event.button() == Qt.MouseButton.LeftButton:
            viewer.node_double_clicked.emit(self.id)


class _Node(BaseNode):  # type: ignore[misc]
    __identifier__ = "mhfu.studio"
    NODE_NAME = "node"

    def __init__(self) -> None:
        super().__init__(qgraphics_item=_Item)


#: the type NodeGraphQt files a `_Node` under, for its context menu
NODE_TYPE = f"{_Node.__identifier__}.{_Node.__name__}"


# ---- the view ----------------------------------------------------------------------------- #


@dataclass
class _Shown:
    """One node on the canvas, and what it was built from."""

    node: Any
    signature: tuple[object, ...]
    ins: dict[str, Any]
    outs: dict[str, Any]
    #: NodeGraphQt's own body and border colours, for a role with none
    base: tuple[Any, Any]
    tint: tuple[Any, Any] | None = None
    title: str | None = None
    #: what changes a node's size: a change of it redraws the node
    look: tuple[object, ...] = ()

    @property
    def view(self) -> Any:
        return self.node.view


def _signature(spec: NodeSpec) -> tuple[object, ...]:
    """What a node is built from: a change of it rebuilds the node, any other updates it."""
    return spec.inputs, spec.outputs


class GraphView(QWidget):
    """The canvas. Signals are the user's intents; none fires from `show`."""

    link_requested = Signal(str, str, str, str)
    unlink_requested = Signal(str, str, str, str)
    delete_requested = Signal(list)
    #: once per node at a drag's end, and once per frame (its top left)
    moved = Signal(str, float, float)
    frame_moved = Signal(str, float, float)
    create_requested = Signal(str, float, float)
    #: the id of the one frame selected, else of the one node, else `None`
    picked = Signal(object)
    #: the ids of the nodes selected, after any change of them
    selection_changed = Signal(list)
    #: a node was right-clicked: its id, and its (emptied) menu for the owner to fill
    menu_requested = Signal(str, QMenu)
    #: after the intents of one gesture, all of them: the owner applies what it collected and
    #: shows, still before the view would put the canvas back
    settled = Signal()
    #: a node was double-clicked, or Return pressed with one node selected: its id
    activated = Signal(str)
    #: the mouse came onto a node (its id) or off every node (`None`)
    hovered = Signal(object)

    def __init__(self, parent: QWidget | None = None, *, tree: bool = False) -> None:
        """A `tree` canvas flows down the page: a node's input is at its top, its outputs along
        its bottom, wires run at right angles, and the ports are locked, so the user cannot
        draw a wire."""
        super().__init__(parent)
        self._tree = tree
        self._least = FIT_LEAST if tree else 0.0
        self._graph = NodeGraph(undo_stack=_NoUndo())
        self._shown: dict[str, _Shown] = {}
        self._nodes: Sequence[NodeSpec] = ()
        self._links: Sequence[LinkSpec] = ()
        self._frames: Sequence[FrameSpec] = ()
        self._backdrops: dict[str, Any] = {}
        self._glows: list[QGraphicsRectItem] = []
        self._kept: set[str] = set()
        self._roles: Mapping[str, Color] = {}
        self._tags: Mapping[str, Color] = {}
        self._menus: list[QMenu] = []
        self._pending: list[tuple[Callable[[], None], bool]] = []
        self._wires: list[tuple[str, LinkSpec]] = []
        self._renders = 0
        self._busy = 0
        self._pick: str | None = None
        self._chosen: list[str] = []
        self._faded: Collection[LinkSpec] = frozenset()
        self._framed = False  # the first non-empty `show` frames its nodes

        viewer = kit.named(self._graph.viewer(), "canvas")
        if tree:
            self._graph.set_pipe_style(PipeLayoutEnum.ANGLE.value)
            # the viewer's direction only draws the wires; `_Item` lays its own ports out
            viewer.set_layout_direction(LayoutDirectionEnum.VERTICAL.value)
            # a repeat's loop wire is a cycle, and NodeGraphQt's check of one never ends
            self._graph.set_acyclic(False)
        self._navigation = _Navigation(viewer)
        self._hover = _Hover(viewer, self._node_at, self.hovered.emit)
        viewer.setMinimumSize(240, 160)
        for act in (viewer.qaction_for_undo(), viewer.qaction_for_redo()):
            act.setShortcuts([])  # else Ctrl+Z stops here, at an empty stack, not at the studio
            viewer.context_menus()["graph"].removeAction(act)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._graph.widget)
        viewer.scene().selectionChanged.connect(self._selection)
        self._graph.port_connected.connect(lambda inp, out: self._wired("link", inp, out))
        self._graph.port_disconnected.connect(lambda inp, out: self._wired("unlink", inp, out))
        viewer.moved_nodes.connect(self._dragged)
        # a command makes NodeGraphQt show a node's menu; `_prompt` empties it for the owner
        self._graph.context_nodes_menu().add_command("-", node_type=NODE_TYPE)
        self._graph.context_menu_prompt.connect(self._prompt)
        self._graph.node_double_clicked.connect(self._double)
        self.set_canvas(theme.current().view)

    @property
    def viewer(self) -> Any:
        return self._graph.viewer()

    # -- what the owner calls -- #

    def show(
        self,
        nodes: Sequence[NodeSpec] | None = None,
        links: Sequence[LinkSpec] = (),
        frames: Sequence[FrameSpec] = (),
        faded: Collection[LinkSpec] = (),
    ) -> None:
        """Draws `nodes`, `links` (`faded` ones dim) and `frames`, and no more than differs from
        what is drawn. Called bare it is `QWidget.show`."""
        if nodes is None:
            super().show()
            return
        self._apply(nodes, links, frames, faded)
        if nodes and self.isVisible():
            self._frame_once()

    def set_roles(self, colors: Mapping[str, Color]) -> None:
        """A node's colour by `NodeSpec.role`; a role not named keeps NodeGraphQt's grey."""
        self._roles = colors
        self._apply(self._nodes, self._links, self._frames, self._faded)

    def set_tags(self, colors: Mapping[str, Color]) -> None:
        """The colour of each tag a `NodeSpec.flag`, a `NodeSpec.marks` entry or a
        `FrameSpec.flag` names; a tag not named is not drawn."""
        self._tags = colors
        self._apply(self._nodes, self._links, self._frames, self._faded)

    def set_canvas(self, background: Color) -> None:
        """The canvas's fill, and its grid a shade off it."""
        background_color = theme.color(background)
        grid = (
            background_color.lighter(150)
            if background_color.lightness() < 128
            else background_color.darker(112)
        )
        self._graph.set_background_color(
            background_color.red(), background_color.green(), background_color.blue()
        )
        self._graph.set_grid_color(grid.red(), grid.green(), grid.blue())

    def set_palette(self, groups: Sequence[PaletteGroup]) -> None:
        """What the right-click menu offers to create: a submenu per group."""
        menu = self.viewer.context_menus()["graph"]
        menu.clear()
        for old in self._menus:
            old.deleteLater()
        self._menus = []
        for title, kinds in groups:
            sub = menu.addMenu(title)
            sub.setToolTipsVisible(True)
            self._menus.append(sub)
            for kind, name, tip in kinds:
                act = sub.addAction(name)
                act.setToolTip(tip)
                act.triggered.connect(lambda _=False, kind=kind: self._create(kind))

    def select(self, ids: Sequence[str]) -> None:
        """Selects exactly these nodes and frames, without a `picked`."""
        self._busy += 1
        try:
            self.viewer.scene().clearSelection()
            for node_id in ids:
                if node_id in self._shown:
                    self._shown[node_id].view.setSelected(True)
                elif node_id in self._backdrops:
                    self._backdrops[node_id].view.setSelected(True)
        finally:
            self._busy -= 1
        self._pick = self._picked()
        self._chosen = self.selected()

    def selected(self) -> list[str]:
        """The selected nodes' ids, in the order of the last `show`."""
        picked = {node.id for node in self.viewer.selected_nodes()}
        return [node.id for node in self._nodes if node.id in picked]

    def node_rect(self, node: str) -> QRectF | None:
        """Where a node is now, in scene units; None for an id not drawn."""
        shown = self._shown.get(node)
        return None if shown is None else QRectF(shown.view.sceneBoundingRect())

    def node_on_screen(self, node: str) -> QRect | None:
        """Where a node is drawn, in global pixels; None for an id not drawn."""
        rect = self.node_rect(node)
        if rect is None:
            return None
        viewer = self.viewer
        drawn = viewer.mapFromScene(rect).boundingRect()
        return QRect(viewer.viewport().mapToGlobal(drawn.topLeft()), drawn.size())

    def frame_rects(self) -> dict[str, QRectF]:
        """Where each frame is now, in scene units."""
        return {
            node_id: backdrop.view.sceneBoundingRect()
            for node_id, backdrop in self._backdrops.items()
        }

    def selected_frames(self) -> list[str]:
        """The selected frames' ids, in the order of the last `show`. Clicking a frame selects
        the nodes it holds as well."""
        return [
            node_id for node_id, backdrop in self._backdrops.items() if backdrop.view.isSelected()
        ]

    def frame(self, ids: Sequence[str]) -> None:
        """Centres the canvas on these nodes."""
        nodes = [self._shown[node_id].node for node_id in ids if node_id in self._shown]
        if nodes:
            self._graph.center_on(nodes)

    def fit(self, least: float | None = None) -> None:
        """Frames every node and frame. A tree keeps its nodes legible (the scale stays at
        `least`, by default `FIT_LEAST`) and shows the top left of a scope too big for that."""
        views = [shown.view for shown in self._shown.values()] + [
            backdrop.view for backdrop in self._backdrops.values()
        ]
        if not views:
            return
        self.viewer.zoom_to_nodes(views)
        floor = self._least if least is None else least
        if self.viewer.transform().m11() < floor:
            x, y, _, _ = self.viewer.scene_rect()
            viewport = self.viewer.viewport().size()
            keep = floor * FIT_SLACK  # `fitInView` leaves a margin, which would take it under
            self.viewer.set_scene_rect(
                [x - 8.0, y - 8.0, viewport.width() / keep, viewport.height() / keep]
            )

    def sizes(self) -> dict[str, tuple[float, float]]:
        """Each shown node's drawn width and height, in scene units."""
        out = {}
        for node_id, shown in self._shown.items():
            rect = shown.view.sceneBoundingRect()
            out[node_id] = (rect.width(), rect.height())
        return out

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        if self._shown:
            QTimer.singleShot(0, self, self._frame_once)

    def _frame_once(self) -> None:
        if not self._framed:
            self._framed = True
            self.fit()

    # -- drawing -- #

    def _apply(
        self,
        nodes: Sequence[NodeSpec],
        links: Sequence[LinkSpec],
        frames: Sequence[FrameSpec] = (),
        faded: Collection[LinkSpec] = (),
    ) -> None:
        self._check(nodes, links, frames)
        self._nodes, self._links, self._frames, self._faded = nodes, links, frames, faded
        self._renders += 1
        self._busy += 1
        self._lock(False)
        try:
            keep = set(self.selected())
            want = {node.id for node in nodes}
            for gone in [node_id for node_id in self._shown if node_id not in want]:
                self._drop(gone)
            for spec in nodes:
                have = self._shown.get(spec.id)
                if have is not None and have.signature != _signature(spec):
                    self._drop(spec.id)
                    have = None
                self._sync(have or self._make(spec), spec)
            self._relink(links)
            for link, pipe in self._pipes().items():
                pipe.setOpacity(FADED if link in faded else 1.0)
            self._frame(frames)
            for node_id in keep & want:
                if not self._shown[node_id].view.isSelected():
                    self._shown[node_id].view.setSelected(True)
        finally:
            self._lock(True)
            self._busy -= 1
        self._pick = self._picked()
        self._chosen = self.selected()

    def _lock(self, locked: bool) -> None:
        """A tree's ports are locked, which stops the user's wires; `_apply` unlocks them while
        it cuts and makes its own."""
        if not self._tree:
            return
        for shown in self._shown.values():
            for port in (*shown.node.input_ports(), *shown.node.output_ports()):
                port.set_locked(locked, connected_ports=False, push_undo=False)

    @staticmethod
    def _check(
        nodes: Sequence[NodeSpec], links: Sequence[LinkSpec], frames: Sequence[FrameSpec] = ()
    ) -> None:
        """Everything that could fail half way, before anything is drawn."""
        ports = {node.id: (set(node.inputs), set(node.outputs)) for node in nodes}
        if len(ports) != len(nodes):
            raise ValueError("two nodes share an id")
        for node in nodes:
            if len(ports[node.id][0]) != len(node.inputs) or len(ports[node.id][1]) != len(
                node.outputs
            ):
                raise ValueError(f"node {node.id}: a port name twice")
        for frame in frames:
            if not all(node_id in ports for node_id in frame.nodes):
                raise ValueError(f"frame {frame.id}: a node it holds is not listed")
        for link in links:
            if link.src not in ports or link.src_port not in ports[link.src][1]:
                raise ValueError(f"link from {link.src}.{link.src_port}: no such output")
            if link.dst not in ports or link.dst_port not in ports[link.dst][0]:
                raise ValueError(f"link to {link.dst}.{link.dst_port}: no such input")

    def _make(self, spec: NodeSpec) -> _Shown:
        node = _Node()
        node.NODE_NAME = spec.id  # unique: the graph then never renames a node
        node.model.id = node.view.id = spec.id
        node.view.tree = self._tree
        if self._tree:
            node.view.text_item.set_locked(True)  # a title is not edited in place
        # a side with one port needs no name on it; a tree's ports are named by its captions
        named_in = len(spec.inputs) > 1 and not self._tree
        named_out = len(spec.outputs) > 1 and not self._tree
        ins = {
            port_name: node.add_input(port_name, multi_input=True, display_name=named_in).view
            for port_name in spec.inputs
        }
        outs = {
            port_name: node.add_output(port_name, multi_output=True, display_name=named_out).view
            for port_name in spec.outputs
        }
        self._graph.add_node(node, pos=spec.position, selected=False, push_undo=False)
        base = (node.view.color, node.view.border_color)
        shown = _Shown(node, _signature(spec), ins, outs, base)
        self._shown[spec.id] = shown
        return shown

    def _drop(self, node_id: str) -> None:
        shown = self._shown.pop(node_id)
        for port in shown.node.input_ports() + shown.node.output_ports():
            port.clear_connections(push_undo=False, emit_signal=False)
        for port in shown.view.inputs + shown.view.outputs:  # a wire only the canvas had
            for pipe in list(port.connected_pipes):
                pipe.delete()
        self._graph.remove_node(shown.node, push_undo=False)

    def _sync(self, shown: _Shown, spec: NodeSpec) -> None:
        """Brings one node to `spec`, redrawing it when what sizes it changed."""
        view = shown.view
        look = (spec.captions, spec.link, spec.marks, spec.badge if self._tree else "")
        resized = shown.title != spec.title or view.summary != spec.summary or shown.look != look
        shown.look = look
        if shown.title != spec.title:
            shown.title = view.name = spec.title
        ink = self._tint(spec.role)
        tint = shown.base if ink is None else _tuples(*ink)
        if tint != shown.tint:
            shown.tint = tint
            view.color, view.border_color = tint
            view.body, view.edge = (None, None) if ink is None else ink
        if view.badge != spec.badge:
            view.badge = spec.badge
            view.update()
        view.ref = spec.ref
        view.captions, view.link = spec.captions, spec.link
        view.flag = self._tag(spec.flag)
        view.chips = tuple(
            (mark.upper(), color) for mark in spec.marks if (color := self._tag(mark)) is not None
        )
        view.setOpacity(DIM if spec.dim else STAND_IN if spec.ref else 1.0)
        x, y = view.xy_pos
        if abs(x - spec.position[0]) > 1e-3 or abs(y - spec.position[1]) > 1e-3:
            view.xy_pos = spec.position
        view.summary = spec.summary
        if resized:
            view.draw_node()
        view.update()
        view.setToolTip(spec.tip)  # after `draw_node`, which sets NodeGraphQt's own
        view.text_item.setToolTip("")  # NodeGraphQt's rename hint hides the node's tip

    def _tag(self, key: str) -> QColor | None:
        ink = self._tags.get(key) if key else None
        return None if ink is None else theme.color(ink)

    def _tint(self, role: str) -> tuple[QColor, QColor] | None:
        """A role's body and edge colours."""
        ink = self._roles.get(role)
        if ink is None:
            return None
        edge = theme.color(ink)
        return edge.darker(320), edge

    def _pipes(self) -> dict[LinkSpec, Any]:
        out: dict[LinkSpec, Any] = {}
        for node_id, shown in self._shown.items():
            for name, port in shown.outs.items():
                for pipe in list(port.connected_pipes):
                    target_port = pipe.input_port
                    key = LinkSpec(node_id, name, target_port.node.id, target_port.name)
                    if key in out:  # twice drawn
                        pipe.delete()
                    out[key] = pipe
        return out

    def _ports(self, link: LinkSpec) -> tuple[Port, Port]:
        return (
            self._shown[link.src].node.get_output(link.src_port),
            self._shown[link.dst].node.get_input(link.dst_port),
        )

    def _relink(self, links: Sequence[LinkSpec]) -> None:
        """Cuts and makes wires through the ports, so NodeGraphQt's model follows the canvas;
        `emit_signal=False` keeps them from reaching `_wired`."""
        have = self._pipes()
        want = set(links)
        for link in have.keys() - want:
            src, dst = self._ports(link)
            src.disconnect_from(dst, push_undo=False, emit_signal=False)
        for link in want - have.keys():
            src, dst = self._ports(link)
            if dst in src.connected_ports():  # the model holds a wire the canvas lost
                src.disconnect_from(dst, push_undo=False, emit_signal=False)
            src.connect_to(dst, push_undo=False, emit_signal=False)

    def _frame(self, frames: Sequence[FrameSpec]) -> None:
        """The frames, made again each time: titled backdrops round their nodes. A title is cut
        to the frame's width."""
        chosen = {*self.selected_frames(), *self._kept}
        self._kept = chosen if not frames else set()  # a pass with no frames keeps the choice
        for old in self._backdrops.values():
            self._graph.remove_node(old, push_undo=False)
        for glow in self._glows:
            self.viewer.scene().removeItem(glow)
        self._backdrops, self._glows = {}, []
        metrics = QFontMetricsF(QApplication.font())
        for frame in frames:
            node = BackdropNode()
            node.NODE_NAME = frame.id
            node.model.id = node.view.id = frame.id
            self._graph.add_node(node, pos=(0.0, 0.0), selected=False, push_undo=False)
            ink = self._roles.get(frame.role)
            if ink is not None:
                edge = theme.color(ink).darker(220)
                node.set_color(edge.red(), edge.green(), edge.blue())
            held = QRectF()
            for node_id in frame.nodes:
                held = held.united(self._shown[node_id].view.sceneBoundingRect())
            node.set_pos(held.left() - FRAME_PAD, held.top() - FRAME_TOP)
            node.set_size(held.width() + 2 * FRAME_PAD, held.height() + FRAME_TOP + FRAME_BOTTOM)
            room = node.view.width - 20.0 - metrics.horizontalAdvance(frame.mark)
            node.view.name = (
                metrics.elidedText(frame.title, Qt.TextElideMode.ElideRight, room) + frame.mark
            )
            if frame.muted:
                quiet = theme.text(muted=True)
                node.view.text_color = (quiet.red(), quiet.green(), quiet.blue(), GLOW_MUTED)
            if frame.lit or frame.flag:
                self._glows.append(self._glow(node.view.sceneBoundingRect(), self._tag(frame.flag)))
            if frame.id in chosen:
                node.view.setSelected(True)
            self._backdrops[frame.id] = node

    def _glow(self, rect: QRectF, color: QColor | None = None) -> QGraphicsRectItem:
        """An outline in `color` (the theme's accent) round a frame, drawn above it and under
        the nodes; it takes no clicks."""
        item = QGraphicsRectItem(rect)
        item.setPen(QPen(color or theme.accent(), GLOW_WIDTH))
        item.setZValue(GLOW_Z)
        item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.viewer.scene().addItem(item)
        return item

    # -- what the canvas tells -- #

    def _raise(self, callback: Callable[[], None], *, revert: bool = True) -> None:
        """Runs `callback` after the event that raised it; if it changed the canvas and `show` did
        not follow, the canvas goes back."""
        self._pending.append((callback, revert))
        if len(self._pending) == 1:
            QTimer.singleShot(0, self, self._flush)

    def _flush(self) -> None:
        pending, self._pending = self._pending, []
        seen = self._renders
        for callback, _ in pending:
            callback()
        self.settled.emit()
        if self._renders == seen and any(revert for _, revert in pending):
            self._apply(self._nodes, self._links, self._frames, self._faded)

    def _wired(self, kind: str, into: Port, out: Port) -> None:
        """NodeGraphQt applied a connect or a disconnect (a re-route is both, in one turn):
        they come out in order as the one intent each."""
        if self._busy:
            return
        self._wires.append((kind, LinkSpec(out.node().id, out.name(), into.node().id, into.name())))
        if len(self._wires) == 1:
            self._raise(self._tell_wires)

    def _tell_wires(self) -> None:
        wires, self._wires = self._wires, []
        for kind, link in wires:
            signal = self.link_requested if kind == "link" else self.unlink_requested
            signal.emit(link.src, link.src_port, link.dst, link.dst_port)

    def _dragged(self, moved: Mapping[Any, Any]) -> None:
        """`moved` is NodeGraphQt's {node item: where it was}, once per drag end."""
        positions = [(node.id, *node.xy_pos) for node in moved if node.id in self._shown]
        framed = set(self._backdrops)
        held = [(node.id, *node.xy_pos) for node in moved if node.id in framed]

        def emit() -> None:
            for node_id, x, y in positions:
                self.moved.emit(node_id, x, y)
            for node_id, x, y in held:
                self.frame_moved.emit(node_id, x, y)

        self._raise(emit)

    def _prompt(self, menu: Any, node: Any) -> None:
        """Just before a node's menu shows: it is emptied and the owner fills it."""
        if node is None or node.id not in self._shown:
            return
        sub = self._graph.context_nodes_menu().qmenu.get_menu(node.type_)
        if sub is not None:
            sub.clear()
            self.menu_requested.emit(node.id, sub)

    def _create(self, kind: str) -> None:
        x, y = self._graph.cursor_pos()
        self._raise(lambda: self.create_requested.emit(kind, x, y), revert=False)

    def _double(self, node: Any) -> None:
        if node.id in self._shown:
            self._raise(lambda: self.activated.emit(node.id), revert=False)

    def _node_at(self, point: QPoint) -> str | None:
        """The node drawn at viewport pixel `point`, whichever part of it is there."""
        views = {id(shown.view): node_id for node_id, shown in self._shown.items()}
        item = self.viewer.itemAt(point)
        while item is not None and id(item) not in views:
            item = item.parentItem()
        return None if item is None else views[id(item)]

    def _picked(self) -> str | None:
        frames, ids = self.selected_frames(), self.selected()
        if len(frames) == 1:
            return frames[0]
        return ids[0] if len(ids) == 1 else None

    def _selection(self) -> None:
        if not self._busy:
            self._raise(self._emit_picked, revert=False)

    def _emit_picked(self) -> None:
        now, ids = self._picked(), self.selected()
        if now != self._pick:
            self._pick = now
            self.picked.emit(now)
        if ids != self._chosen:
            self._chosen = ids
            self.selection_changed.emit(ids)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and not event.modifiers():
            self._delete_selected()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers():
            ids = self.selected()
            if len(ids) == 1:
                self._raise(lambda: self.activated.emit(ids[0]), revert=False)
                event.accept()
                return
        super().keyPressEvent(event)

    def _delete_selected(self) -> None:
        ids = [*self.selected(), *self.selected_frames()]
        cuts = [
            LinkSpec(
                pipe.output_port.node.id,
                pipe.output_port.name,
                pipe.input_port.node.id,
                pipe.input_port.name,
            )
            for pipe in self.viewer.selected_pipes()
        ]

        def emit() -> None:
            for link in cuts:
                self.unlink_requested.emit(link.src, link.src_port, link.dst, link.dst_port)
            if ids:
                self.delete_requested.emit(ids)

        if ids or cuts:
            self._raise(emit, revert=False)
