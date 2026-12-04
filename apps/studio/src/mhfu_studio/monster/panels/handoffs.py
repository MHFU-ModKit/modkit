# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The hand-off graph in the Actions panel's More: the base monster's actions as a graph of
which leads to which (`graph.build`), on a QGraphicsView.

Click a node to pick that action, as a row of the table does; drag a node to move it, the canvas
to pan (any button); the wheel zooms. Edge labels show only for the focused node's edges: all at
once, a five-node chain is unreadable."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from mhfu.em.intel import SpeciesIntel
from mhfu_port.manifest import Move
from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPolygonF,
    QResizeEvent,
    QShowEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsSceneHoverEvent,
    QGraphicsView,
    QStyleOptionGraphicsItem,
    QVBoxLayout,
    QWidget,
)

from mhfu_studio.monster import species
from mhfu_studio.monster.panels import graph
from mhfu_studio.monster.panels.graph import KINDS, NODE_H, NODE_W, Arrow, Layout, Node, Pair
from mhfu_studio.shell.overlay import Color, Ink
from mhfu_studio.ui import kit, theme

if TYPE_CHECKING:
    from mhfu_studio.monster.workspace import MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

Point = tuple[float, float]
#: the wheel's zoom range, and the range a fit may pick: text scales with the canvas, so a fit
#: stops where it stays legible and leaves the rest to a pan
ZOOM, FIT_ZOOM = (0.25, 2.5), (0.6, 1.25)
STEP = 1.12
#: scene room around the layout, so the canvas pans past its edges
MARGIN = 10000.0
PAD = 18.0
SCOPES = (
    ("moves", "Your moves"),
    ("selected", "Picked action"),
    ("attacks", "All attacks"),
)
SCOPE_TIPS = {
    "moves": "Starts at the actions your moves use, and follows where each goes",
    "selected": "Starts at the picked action, with the actions that lead into it",
    "attacks": "Every action that hits with an attack; actions that act alike are drawn once",
}
CANVAS_TIP = (
    "The base monster's actions; an arrow is where one goes when it ends. Click a box to pick"
    " that action and read where it goes; drag to move or pan, wheel to zoom."
)
#: the canvas's height inside the panel
CANVAS_HEIGHT = 340
WALK_TIP = (
    "Read from the base monster's code, not watched in the game. An action with no arrow out"
    " never ends by itself: the game enters it only its own way, which sets it up."
)
LEGEND: tuple[tuple[str, Color], ...] = (
    ("your move", KINDS["move"]),
    ("attacks", KINDS["attacks"]),
    ("brain picks", KINDS["hub"]),
    ("picked", Ink.SELECTION),
)


def _alpha(colour: QColor, alpha: float) -> QColor:
    colour.setAlphaF(colour.alphaF() * alpha)
    return colour


def bezier(
    start_point: Point, control_1: Point, control_2: Point, end_point: Point, fraction: float
) -> Point:
    remaining = 1.0 - fraction
    return (
        remaining**3 * start_point[0]
        + 3 * remaining * remaining * fraction * control_1[0]
        + 3 * remaining * fraction * fraction * control_2[0]
        + fraction**3 * end_point[0],
        remaining**3 * start_point[1]
        + 3 * remaining * remaining * fraction * control_1[1]
        + 3 * remaining * fraction * fraction * control_2[1]
        + fraction**3 * end_point[1],
    )


def curve(source: QRectF, dest: QRectF) -> tuple[Point, Point, Point, Point]:
    """An arrow's control points from `source` to `dest`: sideways between columns, else stacked."""
    if dest.left() > source.left() + NODE_W * 0.5:
        start_point, end_point = (
            (source.right(), source.center().y()),
            (dest.left(), dest.center().y()),
        )
        bend = max(30.0, (dest.left() - source.right()) * 0.5)
        return (
            start_point,
            (start_point[0] + bend, start_point[1]),
            (end_point[0] - bend, end_point[1]),
            end_point,
        )
    if dest.left() < source.left() - NODE_W * 0.5:
        start_point, end_point = (
            (source.left(), source.center().y()),
            (dest.right(), dest.center().y()),
        )
        bend = max(30.0, (source.left() - dest.right()) * 0.5)
        return (
            start_point,
            (start_point[0] - bend, start_point[1]),
            (end_point[0] + bend, end_point[1]),
            end_point,
        )
    down = dest.top() > source.top()
    start_point = (source.center().x(), source.bottom() if down else source.top())
    end_point = (dest.center().x(), dest.top() if down else dest.bottom())
    lift = 40.0 if down else -40.0
    return (
        start_point,
        (start_point[0], start_point[1] + lift),
        (end_point[0], end_point[1] - lift),
        end_point,
    )


class NodeItem(QGraphicsItem):
    """One pair; dragging it writes the layout's node, so the position outlives the panel."""

    def __init__(self, canvas: GraphView, node: Node) -> None:
        super().__init__()
        self.canvas, self.node = canvas, node
        self.edges: list[EdgeItem] = []
        flag = QGraphicsItem.GraphicsItemFlag
        self.setFlags(flag.ItemIsMovable | flag.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setZValue(1)
        self.setPos(node.x, node.y)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(-2, -2, NODE_W + 4, NODE_H + 4)

    def rect(self) -> QRectF:
        """In the scene."""
        return QRectF(self.pos().x(), self.pos().y(), NODE_W, NODE_H)

    def paint(
        self, painter: QPainter, opt: QStyleOptionGraphicsItem, widget: QWidget | None = None
    ) -> None:
        canvas, node = self.canvas, self.node
        edge, width = theme.color(KINDS[node.kind]), 1.0
        if node.pair == canvas.selected:
            edge, width = theme.color(Ink.HOT), 2.0
        if node.pair == canvas.picked:
            edge, width = theme.color(Ink.SELECTION), 2.5
        elif node.pair == canvas.hover and node.pair != canvas.selected:
            edge, width = theme.color(Ink.HOVER), 2.0
        box = QRectF(0, 0, NODE_W, NODE_H)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(canvas.palette().color(QPalette.ColorRole.Base))
        painter.drawRoundedRect(box, 6, 6)
        painter.setBrush(_alpha(theme.color(KINDS[node.kind]), 0.22))
        painter.setPen(QPen(edge, width))
        painter.drawRoundedRect(box, 6, 6)
        text, dim = canvas.palette().color(QPalette.ColorRole.Text), canvas.dim()
        painter.setFont(canvas.small)
        lod = QStyleOptionGraphicsItem.levelOfDetailFromTransform(painter.worldTransform())
        lines = node.lines[:1] if lod < 0.5 else node.lines[:3]
        for row, line in enumerate(lines):
            painter.setPen(text if row == 0 else dim)
            painter.drawText(
                QRectF(7, 4 + row * 16, NODE_W - 12, 16), Qt.AlignmentFlag.AlignLeft, line
            )
        if node.hub and lod >= 0.5:
            painter.setPen(dim)
            painter.drawText(QRectF(7, NODE_H - 17, NODE_W - 12, 16), 0, "brain picks next")

    def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value: Any) -> Any:  # noqa: N802
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self.node.x, self.node.y = self.pos().x(), self.pos().y()
            for edge in self.edges:
                edge.adjust()
        return super().itemChange(change, value)

    def hoverEnterEvent(self, event: QGraphicsSceneHoverEvent) -> None:  # noqa: N802
        self.canvas.set_hover(self.node.pair)

    def hoverLeaveEvent(self, event: QGraphicsSceneHoverEvent) -> None:  # noqa: N802
        if self.canvas.hover == self.node.pair:
            self.canvas.set_hover(None)


class EdgeItem(QGraphicsItem):
    """A hand-off; labelled only while one of its ends is focused."""

    def __init__(self, canvas: GraphView, arrow: Arrow, src: NodeItem, dst: NodeItem) -> None:
        super().__init__()
        self.canvas, self.arrow, self.src, self.dst = canvas, arrow, src, dst
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        #: where the label sits along the curve, staggered so a fan does not pile up
        self.label_along = 0.5
        self._ends: tuple[Point, Point, Point, Point] | None = None
        self._path = QPainterPath()
        src.edges.append(self)
        dst.edges.append(self)
        self.adjust()

    def adjust(self) -> None:
        self.prepareGeometryChange()
        source, path = self.src.rect(), QPainterPath()
        if self.src is self.dst:
            path.moveTo(source.right() - 10, source.top())
            path.cubicTo(
                source.right() + 24,
                source.top() - 26,
                source.right() - 44,
                source.top() - 26,
                source.right() - 30,
                source.top(),
            )
            self._ends = None
        else:
            self._ends = start_point, control_1, control_2, end_point = curve(
                source, self.dst.rect()
            )
            path.moveTo(*start_point)
            path.cubicTo(QPointF(*control_1), QPointF(*control_2), QPointF(*end_point))
        self._path = path

    @property
    def hot(self) -> bool:
        return self.canvas.focus in (self.arrow.src, self.arrow.dst)

    def boundingRect(self) -> QRectF:  # noqa: N802
        # room for the arrow head and a label beside the curve
        return self._path.boundingRect().adjusted(-12, -24, 300, 24)

    def paint(
        self, painter: QPainter, opt: QStyleOptionGraphicsItem, widget: QWidget | None = None
    ) -> None:
        canvas, arrow = self.canvas, self.arrow
        if self.hot:
            col, width = theme.color(Ink.SELECTION), 2.2
        elif canvas.selected in (arrow.src, arrow.dst):
            col, width = _alpha(theme.color(Ink.HOT), 0.85), 1.6
        else:
            col, width = _alpha(canvas.dim(), 0.6), 1.0
        pen = QPen(col, width)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(self._path)
        if self._ends is None:
            return
        start_point, control_1, control_2, end_point = self._ends
        self._head(painter, control_2, end_point, col)
        if self.hot and arrow.label:
            x, y = bezier(start_point, control_1, control_2, end_point, self.label_along)
            self._pill(
                painter,
                x,
                y - 9,
                arrow.label if len(arrow.label) < 44 else arrow.label[:41] + "...",
            )

    def _head(
        self, painter: QPainter, frm: Point, end: Point, col: QColor, size: float = 7.0
    ) -> None:
        delta_x, delta_y = end[0] - frm[0], end[1] - frm[1]
        length = (delta_x * delta_x + delta_y * delta_y) ** 0.5 or 1.0
        unit_x, unit_y = delta_x / length, delta_y / length
        base_x, base_y, half = end[0] - unit_x * size, end[1] - unit_y * size, size * 0.5
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(col)
        tri = [
            QPointF(*end),
            QPointF(base_x - unit_y * half, base_y + unit_x * half),
            QPointF(base_x + unit_y * half, base_y - unit_x * half),
        ]
        painter.drawPolygon(QPolygonF(tri))

    def _pill(self, painter: QPainter, x: float, y: float, text: str) -> None:
        """Text on a backing of its own, readable over arrows and boxes."""
        canvas = self.canvas
        painter.setFont(canvas.small)
        rect = painter.fontMetrics().boundingRect(text)
        box = QRectF(x - 4, y - 2, rect.width() + 8, rect.height() + 4)
        painter.setPen(QPen(_alpha(theme.color(Ink.SELECTION), 0.6), 1.0))
        painter.setBrush(_alpha(canvas.palette().color(QPalette.ColorRole.Base), 0.94))
        painter.drawRoundedRect(box, 4, 4)
        painter.setPen(canvas.palette().color(QPalette.ColorRole.Text))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)


class GraphView(QGraphicsView):
    """The canvas: nodes, arrows, the info box and the legend."""

    def __init__(self, panel: HandOffs) -> None:
        super().__init__()
        self.panel = panel
        kit.named(self, "canvas")
        self.setScene(QGraphicsScene(self))
        self.setToolTip(CANVAS_TIP)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.small = QFont(self.font())
        self.small.setPixelSize(11)
        self.mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self.mono.setPixelSize(11)
        self.lay: Layout | None = None
        self.nodes: dict[Pair, NodeItem] = {}
        self.edges: list[EdgeItem] = []
        self.selected: Pair | None = None
        self.picked: Pair | None = None
        self.hover: Pair | None = None
        self.info: tuple[SpeciesIntel, Mapping[str, Move]] | None = None
        self._press: tuple[Pair | None, QPointF] | None = None
        self._pan: QPointF | None = None
        self._fit_pending = False

    @property
    def focus(self) -> Pair | None:
        return self.picked if self.picked is not None else self.hover

    def dim(self) -> QColor:
        return self.palette().color(QPalette.ColorRole.PlaceholderText)

    def zoom(self) -> float:
        return self.transform().m11()

    # ---- content ----------------------------------------------------------------------- #

    def show_layout(self, lay: Layout, fit: bool) -> None:
        """Builds the items when `lay` is new; `fit` frames it once the view has a size, as
        does the first layout a view gets."""
        fit = fit or self.lay is None
        if lay is not self.lay:
            self.lay, self.hover = lay, None
            scene = self.scene()
            scene.clear()
            self.nodes = {key: NodeItem(self, node) for key, node in lay.nodes.items()}
            for item in self.nodes.values():
                scene.addItem(item)
            self.edges = [
                EdgeItem(self, arrow, self.nodes[arrow.src], self.nodes[arrow.dst])
                for arrow in lay.arrows
            ]
            for edge in self.edges:
                scene.addItem(edge)
            scene.setSceneRect(
                QRectF(0, 0, lay.width, lay.height).adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN)
            )
        if fit:
            self._fit_pending = True
            self._fit_if_sized()

    def set_state(self, selected: Pair | None, picked: Pair | None) -> None:
        if (selected, picked) != (self.selected, self.picked):
            self.selected, self.picked = selected, picked
            self.restyle()

    def set_hover(self, pair: Pair | None) -> None:
        if pair != self.hover:
            self.hover = pair
            self.restyle()

    def restyle(self) -> None:
        """The focused node's arrows on top, their labels staggered along the curves."""
        hot = 0
        for edge in self.edges:
            if edge.hot:
                edge.setZValue(3)
                edge.label_along = (0.30, 0.50, 0.70, 0.40, 0.60)[hot % 5]
                hot += 1
            else:
                edge.setZValue(0)
        self.scene().update()
        self.viewport().update()

    def nodes_rect(self) -> QRectF:
        lay = self.lay
        return QRectF() if lay is None else QRectF(0, 0, lay.width, lay.height)

    def fit(self) -> None:
        """Frames the whole layout at a zoom that keeps the text readable; what does not fit
        then is cut on the right and the bottom, so the roots stay in view."""
        rect = self.nodes_rect()
        if rect.isEmpty():
            return
        self.resetTransform()
        self.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)
        z = min(max(self.zoom(), FIT_ZOOM[0]), FIT_ZOOM[1])
        self.scale(z / self.zoom(), z / self.zoom())
        width, height = self.viewport().width() / z, self.viewport().height() / z
        x = rect.center().x() if rect.width() <= width else rect.left() + width / 2
        y = rect.center().y() if rect.height() <= height else rect.top() + height / 2
        self.centerOn(x, y)
        self._fit_pending = False

    def _fit_if_sized(self) -> None:
        if self._fit_pending and self.isVisible() and self.viewport().width() > 1:
            self.fit()

    def node_at(self, pos: QPointF) -> Pair | None:
        for item in self.items(pos.toPoint()):
            if isinstance(item, NodeItem):
                return item.node.pair
        return None

    # ---- input ------------------------------------------------------------------------- #

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        notches = event.angleDelta().y() / 120.0
        if notches:
            want = min(max(self.zoom() * STEP**notches, ZOOM[0]), ZOOM[1])
            factor = want / self.zoom()
            self.scale(factor, factor)
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            self._pan = event.position()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = (self.node_at(event.position()), event.position())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._pan is not None:
            delta = event.position() - self._pan
            self._pan = event.position()
            horizontal_bar, vertical_bar = self.horizontalScrollBar(), self.verticalScrollBar()
            horizontal_bar.setValue(horizontal_bar.value() - round(delta.x()))
            vertical_bar.setValue(vertical_bar.value() - round(delta.y()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._pan is not None and event.button() != Qt.MouseButton.LeftButton:
            self._pan = None
            self.viewport().unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and self._press is not None:
            pair, press_point = self._press
            self._press = None
            if (
                event.position() - press_point
            ).manhattanLength() < QApplication.startDragDistance():
                self.panel.pick(pair)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit_if_sized()

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        self._fit_if_sized()

    # ---- painting ---------------------------------------------------------------------- #

    def drawBackground(self, painter: QPainter, rect: QRectF | QRect) -> None:  # noqa: N802
        painter.fillRect(rect, self.palette().color(QPalette.ColorRole.Base))

    def drawForeground(self, painter: QPainter, rect: QRectF | QRect) -> None:  # noqa: N802
        """The info box and the legend, in view coordinates."""
        painter.save()
        painter.resetTransform()
        self._info_box(painter)
        self._legend(painter)
        painter.restore()

    def info_lines(self) -> tuple[list[str], bool]:
        """The focused node's hand-offs, or how to get them; and whether they are the hint."""
        pair, lay = self.focus, self.lay
        if self.info is None or lay is None or pair is None or self.info[0].pair(*pair) is None:
            return ["click a box to pick it and read where it goes"], True
        intel, moves = self.info
        return graph.info_lines(intel, pair, lay, moves), False

    def _info_box(self, painter: QPainter) -> None:
        lines, hint = self.info_lines()
        painter.setFont(self.mono)
        metrics = painter.fontMetrics()
        most = self.viewport().width() * 0.6
        lines = [metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(most)) for text in lines]
        line_height = metrics.height() + 2
        box_width = max(metrics.horizontalAdvance(text) for text in lines) + 20.0
        box = QRectF(
            self.viewport().width() - box_width - 8, 8, box_width, line_height * len(lines) + 12.0
        )
        painter.setPen(QPen(_alpha(self.dim(), 0.5), 1.0))
        painter.setBrush(_alpha(self.palette().color(QPalette.ColorRole.Base), 0.92))
        painter.drawRoundedRect(box, 6, 6)
        text = self.palette().color(QPalette.ColorRole.Text)
        for row, line_text in enumerate(lines):
            if hint:
                painter.setPen(self.dim())
            elif line_text.startswith("  ->"):
                painter.setPen(theme.color(Ink.HOT))
            else:
                painter.setPen(text)
            painter.drawText(
                QPointF(box.left() + 10, box.top() + 6 + metrics.ascent() + row * line_height),
                line_text,
            )

    def _legend(self, painter: QPainter) -> None:
        painter.setFont(self.small)
        metrics = painter.fontMetrics()
        x, y = 8.0, self.viewport().height() - 18.0
        for name, color in LEGEND:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.color(color))
            painter.drawRoundedRect(QRectF(x, y + 3, 10, 10), 2, 2)
            painter.setPen(self.dim())
            painter.drawText(QPointF(x + 14, y + 3 + metrics.ascent() - 1), name)
            x += 14 + metrics.horizontalAdvance(name) + 12


class HandOffs(QWidget):
    """The graph with its scope and view buttons; `sync()` re-reads the workspace."""

    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__()
        self.workspace, self.studio = workspace, studio
        act = studio.act
        self.scope = kit.Segmented(
            SCOPES,
            tip="Which actions the graph starts from",
            tips=SCOPE_TIPS,
            on=lambda scope: act("graph scope", lambda: workspace.graph.set_scope(scope))(),
            name="scope",
        )
        self.fit = kit.icon_button(
            "ph.arrows-in",
            tip="Fits the whole graph in view",
            on=lambda: self.canvas.fit(),
            name="fit_graph",
        )
        self.relayout = kit.icon_button(
            "ph.arrows-clockwise",
            tip="Puts every node back where the layout places it, undoing your drags",
            on=act("re-layout", lambda: workspace.graph.relayout()),
            name="relayout",
        )
        self.walk = kit.label(role="muted")
        self.walk.setToolTip(WALK_TIP)
        self.canvas = GraphView(self)
        self.note = kit.Empty("Nothing to draw", "")
        self.pages = kit.Pages(self.canvas, self.note)
        self.pages.setFixedHeight(CANVAS_HEIGHT)
        self.tools = kit.row(self.scope, self.fit, self.relayout, stretch=True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        for widget in (self.tools, self.walk, self.pages):
            lay.addWidget(widget)

    def pick(self, pair: Pair | None) -> None:
        """A click on a node picks its action (`select_action`); on empty canvas, only the
        info box lets go."""
        if pair is None:
            self.studio.act(
                "let go of node", lambda: setattr(self.workspace.graph, "picked", None)
            )()
        else:
            self.studio.act("pick action", lambda: self.workspace.select_action(*pair))()

    def sync(self) -> None:
        workspace = self.workspace
        manifest, intel = workspace.manifest, workspace.intel
        if manifest is None:
            return
        kit.put(self.scope, workspace.graph.scope)
        self.walk.setText(self._walk_line(intel))
        species_id = workspace.browsing_species or 0
        if intel is None:
            self.note.say(
                "No action data", f"There is no action data for {species.label(species_id)}."
            )
            self.pages.show_page(False)
            return
        moves = dict(manifest.moves)
        lay = workspace.graph.layout(intel, moves, workspace.pair)
        if lay.empty:
            self.note.say("Nothing to draw", lay.note)
            self.pages.show_page(False)
            return
        self.pages.show_page(True)
        self.canvas.info = (intel, moves)
        self.canvas.show_layout(lay, workspace.graph.fresh)
        workspace.graph.fresh = False
        self.canvas.set_state(workspace.pair, workspace.graph.picked)
        self.canvas.viewport().update()

    def _walk_line(self, intel: SpeciesIntel | None) -> str:
        name, sel = species.label(self.workspace.browsing_species or 0), self.workspace.pair
        if intel is None or not intel.has_chain:
            return f"{name}: where its actions lead is not known"
        if sel is not None and intel.pair(*sel) is not None:
            return graph.walk_line(intel, sel)
        hubs = " ".join(f"({main},{sub})" for main, sub in intel.hubs)
        return (
            f"{name}: an arrow is where an action goes when it ends; at {hubs} the brain picks"
            " the next one"
        )
