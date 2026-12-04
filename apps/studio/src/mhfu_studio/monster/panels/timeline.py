# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 sp00ktober
"""The Timeline: the transport at the engine's rate, the base monster's action's frames on the
clip, and an own move's attack windows under it; above them, the steps of its sequence.

The RATE is the action's (one monster plays some actions at 2.0, others at 2.4); the clip owns
only its SPAN. A gate past the clip's last frame never runs: the strip runs on past the end,
shaded, and draws it hollow there (at the far edge when it lies further out than a third of the
clip). The attack lanes share the strip's frames (`x_of`, `frame_at`); a drag on them is
`authoring.WindowDrag`'s."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING

from mhfu_port.manifest import MOVE_ATTACKS
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QHelpEvent, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QSizePolicy, QStackedWidget, QToolTip, QVBoxLayout, QWidget

from mhfu_studio.monster.align import EFFECT, GATE, IMPACT, OURS, WINDOW, Marker
from mhfu_studio.monster.authoring import EDGE_PX
from mhfu_studio.monster.panels.common import ATTACK, MARKERS
from mhfu_studio.monster.panels.sequence import SequenceBar
from mhfu_studio.monster.panels.widgets import NoScene
from mhfu_studio.monster.render.playback import GAME_HZ, OBSERVED_SPEEDS
from mhfu_studio.shell.overlay import Ink
from mhfu_studio.shell.text import plain
from mhfu_studio.ui import kit, theme

if TYPE_CHECKING:
    from mhfu_studio.monster.workspace import MonsterWorkspace
    from mhfu_studio.shell.studio import Studio

LEGEND = (
    (GATE, "hit check"),
    (WINDOW, "timing window"),
    (EFFECT, "base monster's effect"),
    (OURS, "your effect"),
    (IMPACT, "impact"),
)
STRIP_TIP = (
    "The clip's frames; click or drag to scrub, hover a mark to read it. Marks are the base"
    " monster's frames for the picked action (hit checks, timing windows, effects) and your"
    " clip's impact; a hollow one past the end is never reached."
)
#: the strip's height and the legend's under it
STRIP_H, LEGEND_H = 26.0, 18.0
#: the most frames past the clip's end the strip shows, as a share of the clip
OVERRUN = 1 / 3
#: playback redraws this often (ms) while it plays
TICK = 33
#: an attack lane's height
LANE_HEIGHT = 18.0
LANES_TIP = (
    "The move's attacks, one lane each: drag on the empty lane to add one (a click adds one"
    " without an end), drag an edge or the span to move it, click one to pick it, Delete"
    " removes it. Lit while the playhead is inside: the attack is out. A dashed line is where"
    " the move's Length ends it."
)
#: the strip's inset at either end, in points
INSET = 3.0


def x_of(frame: float, span: float, width: float) -> float:
    """Where clip frame `frame` sits on a strip `width` points wide showing `span` frames."""
    return INSET + (width - 2 * INSET) * min(frame, span) / max(span, 1e-9)


def frame_at(x: float, span: float, width: float) -> float:
    return (x - INSET) / max(width - 2 * INSET, 1.0) * span


class FrameStrip(QWidget):
    """The clip's frames, the action's markers and the playhead; a drag scrubs."""

    def __init__(self, seek: Callable[[float], None]) -> None:
        super().__init__()
        self._seek = seek
        self.markers: list[Marker] = []
        self.end = 0.0
        self.phase = 0.0
        self.setToolTip(STRIP_TIP)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(int(STRIP_H + LEGEND_H))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def show_frames(self, markers: list[Marker], end: float, phase: float) -> None:
        if (markers, end, phase) != (self.markers, self.end, self.phase):
            self.markers, self.end, self.phase = list(markers), end, phase
            self.update()

    @property
    def span(self) -> float:
        """The clip, and on past its end to the last marker, within `OVERRUN`."""
        last = max((marker.frame for marker in self.markers), default=0.0)
        return max(min(last, self.end * (1 + OVERRUN)), self.end, 1.0)

    def x_of(self, frame: float) -> float:
        return x_of(frame, self.span, self.width())

    def frame_at(self, x: float) -> float:
        return max(0.0, min(frame_at(x, self.span, self.width()), self.end))

    def marker_at(self, x: float, y: float) -> Marker | None:
        if not 0 <= y <= STRIP_H:
            return None
        near = [
            (abs(self.x_of(marker.frame) - x), index) for index, marker in enumerate(self.markers)
        ]
        distance, index = min(near, default=(99.0, -1))
        return self.markers[index] if distance < 6 else None

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = float(self.width())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.color(theme.current().view))
        painter.drawRoundedRect(QRectF(0, 0, width, STRIP_H), 4, 4)
        if self.span > self.end:  # past the clip: frames the engine never plays
            shade = theme.color(Ink.SHADOW)
            shade.setAlphaF(shade.alphaF() * 0.6)
            painter.setBrush(shade)
            painter.drawRect(QRectF(self.x_of(self.end), 0, width - self.x_of(self.end), STRIP_H))
        for marker in self.markers:
            x, col = self.x_of(marker.frame), theme.color(MARKERS[marker.kind])
            if marker.unreachable:
                painter.setPen(QPen(col, 1.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(QRectF(x - 2, 3, 4, STRIP_H - 6))
            else:
                painter.setPen(QPen(col, 2.0))
                painter.drawLine(QPointF(x, 1), QPointF(x, STRIP_H - 1))
        self._labels(painter)
        painter.setPen(QPen(theme.color(Ink.TEXT), 2.0))  # the playhead, over the picture's colour
        x = self.x_of(self.phase)
        painter.drawLine(QPointF(x, 0), QPointF(x, STRIP_H))
        self._legend(painter)
        painter.end()

    def _labels(self, painter: QPainter) -> None:
        """Placed, not just drawn: close gates overprint into a smear. The impact goes first,
        it is the answer the strip exists to give."""
        font = painter.font()
        font.setPixelSize(10)
        painter.setFont(font)
        font_metrics = painter.fontMetrics()
        taken: list[tuple[float, float]] = []
        for marker in sorted(
            self.markers, key=lambda marker: (marker.kind != IMPACT, marker.frame)
        ):
            text_width = font_metrics.horizontalAdvance(marker.label)
            x = self.x_of(marker.frame) + 3.0
            if x + text_width > self.width():  # no room on the right: on the left
                x -= text_width + 6.0
            if any(x < right and x + text_width > left for left, right in taken):
                continue
            taken.append((x - 2.0, x + text_width + 2.0))
            # on a chip of the picture's shadow: the strip is mid-grey in a light theme
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.color(Ink.SHADOW))
            painter.drawRoundedRect(
                QRectF(x - 2.0, 2.0, text_width + 4.0, font_metrics.height() + 1.0), 3.0, 3.0
            )
            painter.setPen(theme.color(MARKERS[marker.kind]))
            painter.drawText(QPointF(x, 3 + font_metrics.ascent()), marker.label)

    def _legend(self, painter: QPainter) -> None:
        font_metrics = painter.fontMetrics()
        x, y = 2.0, STRIP_H + 4
        for kind, name in LEGEND:
            if not any(marker.kind == kind for marker in self.markers):
                continue
            painter.setPen(QPen(theme.color(MARKERS[kind]), 3.0))
            painter.drawLine(QPointF(x, y + 2), QPointF(x, y + 11))
            painter.setPen(self.palette().color(self.foregroundRole()))
            painter.drawText(QPointF(x + 6, y + font_metrics.ascent()), name)
            x += 6 + font_metrics.horizontalAdvance(name) + 14

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip and isinstance(event, QHelpEvent):
            marker = self.marker_at(event.x(), event.y())
            if marker is None:
                QToolTip.showText(event.globalPos(), STRIP_TIP, self)
            else:
                never = "\npast the clip's last frame: never reached" if marker.unreachable else ""
                tip = plain(f"frame {marker.frame:g}: {marker.detail or marker.label}{never}")
                QToolTip.showText(event.globalPos(), tip, self)
            return True
        return super().event(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.end > 0:
            self._seek(self.frame_at(event.position().x()))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.buttons() & Qt.MouseButton.LeftButton and self.end > 0:
            self._seek(self.frame_at(event.position().x()))


class AttackLanes(QWidget):
    """The selected own move's attack windows, one lane each and one to add on, on the strip's
    frames; the playhead runs through them."""

    def __init__(self, workspace: MonsterWorkspace, studio: Studio, strip: FrameStrip) -> None:
        super().__init__()
        self.workspace, self.studio, self.strip = workspace, studio, strip
        self.setToolTip(LANES_TIP)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def lanes(self) -> int:
        move_def = self.workspace.own_move()
        attack_count = 0 if move_def is None else len(move_def.attacks)
        return attack_count + (attack_count < MOVE_ATTACKS)

    def fit(self) -> None:
        self.setFixedHeight(int(LANE_HEIGHT * max(self.lanes(), 1)) + 2)

    def frame_of(self, x: float) -> float:
        return frame_at(x, self.strip.span, self.width())

    def x_of(self, frame: float) -> float:
        return x_of(frame, self.strip.span, self.width())

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        workspace, painter = self.workspace, QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        move_def = workspace.own_move()
        if move_def is None:
            painter.end()
            return
        width, end = float(self.width()), float(workspace.window_frames())
        live = set(workspace.live_windows())
        drag = workspace.windows.grab
        font = painter.font()
        font.setPixelSize(10)
        painter.setFont(font)
        for lane in range(self.lanes()):
            top = lane * LANE_HEIGHT + 1
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.color(theme.current().view))
            painter.drawRoundedRect(QRectF(0, top, width, LANE_HEIGHT - 2), 3, 3)
            attack = move_def.attacks[lane] if lane < len(move_def.attacks) else None
            if drag is not None and drag.index == (lane if attack is not None else None):
                attack = workspace.windows.preview
            if attack is None:
                painter.setPen(self.palette().color(self.foregroundRole()))
                painter.drawText(
                    QRectF(6, top, width - 12, LANE_HEIGHT - 2),
                    Qt.AlignmentFlag.AlignVCenter,
                    f"drag here to add attack {workspace.window_id()}",
                )
                continue
            x_start, x_end = (
                self.x_of(attack.frame),
                self.x_of(end if attack.end is None else attack.end),
            )
            fill = theme.color(Ink.HOT) if lane in live else theme.color(ATTACK)
            if attack.end is None:  # it lives as its record says: drawn open
                fill.setAlphaF(fill.alphaF() * 0.45)
            painter.setBrush(fill)
            picked = lane == workspace.picked_window
            painter.setPen(QPen(theme.color(Ink.SELECTION), 2.0) if picked else Qt.PenStyle.NoPen)
            painter.drawRoundedRect(
                QRectF(x_start, top + 1, max(x_end - x_start, 3.0), LANE_HEIGHT - 4), 3, 3
            )
            lit = lane in live  # dark on the lit fill
            painter.setPen(theme.color(theme.current().view) if lit else theme.color(Ink.TEXT))
            tail = " →" if attack.end is None else ""
            painter.drawText(QPointF(x_start + 4, top + LANE_HEIGHT - 6), f"{attack.id}{tail}")
        viewport = workspace.viewport
        if viewport is not None and viewport.clip is not None and move_def.length is not None:
            x = self.x_of(move_def.length * viewport.playback.speed)  # Length is AI frames
            painter.setPen(QPen(theme.color(Ink.WARNING), 1.5, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        painter.setPen(QPen(theme.color(Ink.TEXT), 2.0))
        if viewport is not None and viewport.clip is not None:
            x = self.x_of(viewport.playback.phase)
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        painter.end()

    def _lane_and_frame(self, event: QMouseEvent) -> tuple[int, float]:
        pos = event.position()
        return int(pos.y() // LANE_HEIGHT), self.frame_of(pos.x())

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        lane, frame = self._lane_and_frame(event)
        slop = EDGE_PX * self.strip.span / max(self.width() - 2 * INSET, 1.0)
        self.studio.act("attack window", lambda: self.workspace.press_window(lane, frame, slop))()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.workspace.windows.dragging:
            self.workspace.windows.move(self._lane_and_frame(event)[1])
            self.update()
            return
        lane, frame = self._lane_and_frame(event)
        move_def = self.workspace.own_move()
        part = None
        if move_def is not None:
            self.workspace.windows.frames = self.workspace.window_frames()
            slop = EDGE_PX * self.strip.span / max(self.width() - 2 * INSET, 1.0)
            got = self.workspace.windows.part_at(move_def.attacks, lane, frame, slop)
            part = None if got is None else got[1]
        edge = part in ("start", "end")
        self.setCursor(Qt.CursorShape.SizeHorCursor if edge else Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.workspace.windows.dragging:
            frame = self._lane_and_frame(event)[1]
            self.studio.act("attack window", lambda: self.workspace.windows.release(frame))()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.studio.act("remove attack", self.workspace.remove_window)()
        elif event.key() == Qt.Key.Key_Escape and self.workspace.windows.dragging:
            self.workspace.windows.cancel()
            self.update()
        else:
            super().keyPressEvent(event)


class TimelinePanel(kit.Panel):
    def __init__(self, workspace: MonsterWorkspace, studio: Studio) -> None:
        super().__init__()
        self.workspace, self.studio = workspace, studio
        act = studio.act
        self.rewind = kit.icon_button(
            "ph.skip-back",
            tip="Back to the clip's first frame (Home)",
            on=act("rewind", workspace.rewind),
            name="rewind",
        )
        self.back = kit.icon_button(
            "ph.caret-left",
            tip="One game frame back; the cursor moves by the speed (Left arrow)",
            on=act("step back", lambda: workspace.step(-1)),
            name="back",
        )
        self.play = kit.icon_button(
            "ph.play",
            tip="Plays the clip at the game's own 30 frames a second, or pauses it (Space)",
            on=act("play", workspace.play_pause),
            name="play",
        )
        self.fwd = kit.icon_button(
            "ph.caret-right",
            tip="One game frame on; the cursor moves by the speed (Right arrow)",
            on=act("step", lambda: workspace.step(1)),
            name="fwd",
        )
        self.frame = kit.label(role="mono", wrap=False)
        self.frame.setMinimumWidth(self.frame.fontMetrics().horizontalAdvance("frame 000.0 / 000"))
        self.loop = kit.check(
            "Loop",
            tip="Starts over at the end instead of stopping, as the engine runs a looping clip",
            on=lambda checked: act("loop", lambda: self._set("loop", checked))(),
            name="loop",
        )
        self.in_place = kit.check(
            "In place",
            tip="Holds the body where the clip starts, so one that travels (a charge, a leap)"
            " plays on the spot. Changes only the view, not the port.",
            on=lambda checked: act("in place", lambda: self._in_place(checked))(),
            name="in_place",
        )
        self.speed = kit.number(
            tip="Clip frames played per game frame. The action sets it, not the clip: one"
            " monster plays some actions at 2.0, others at 2.4.",
            value=2.0,
            step=0.1,
            decimals=2,
            low=0.05,
            high=4.0,
            suffix=" f/frame",
            on=lambda value: act("speed", lambda: self._set("speed", value))(),
            name="speed",
        )
        presets = [
            kit.button(
                f"{speed:.1f}",
                name="preset." + f"{speed:.1f}".replace(".", "_"),
                tip=f"Speed {speed:g}, a rate the game plays actions at",
                on=act("speed", partial(self._set, "speed", speed)),
            )
            for speed in OBSERVED_SPEEDS
        ]
        self.strip = FrameStrip(lambda frame: act("scrub", lambda: workspace.seek(frame))())
        self.lanes = AttackLanes(workspace, studio, self.strip)
        self.attack_id = kit.integer(
            tip="The picked attack's record id; with none picked, the id the next one drawn gets",
            low=0,
            high=0xFFFF,
            on=lambda value: act("attack id", lambda: self._set_id(value))(),
            name="attack_id",
        )
        self.attack_what = kit.label(role="muted", wrap=False)
        self.attack_live = kit.label(role="mono", wrap=False)
        self.remove = kit.button(
            "Remove",
            tip="Removes the picked attack from the move (Delete on the lanes)",
            on=act("remove attack", workspace.remove_window),
            icon="ph.trash",
            name="remove",
        )
        self.hint = kit.label(
            "No marks yet: pick an action in Actions to see the base monster's frames here.",
            role="hint",
        )
        self.timing = kit.label(role="muted")
        self.timing.setToolTip(
            "How long the clip runs: its length in frames (the clip's) divided by the speed"
            " (the action's) at the game's 30 frames a second"
        )
        self.travel = kit.label(role="muted")
        self.travel.setToolTip("How far the body moves over the clip: start to end, and at most")
        self.impact = kit.button(
            "Set impact here",
            tip="Records the frame on screen as this clip's impact frame in the manifest: where"
            " its hit lands. Actions checks it against the base monster's hit checks.",
            on=act("set impact", workspace.set_impact_here),
            icon="ph.target",
            name="impact",
        )
        self.impact_note = kit.label(role="muted", wrap=False)

        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        self.steps = SequenceBar(workspace, studio)
        lay.addWidget(self.steps)
        lay.addWidget(
            kit.row(
                self.rewind, self.back, self.play, self.fwd, self.frame, self.loop,
                self.in_place, stretch=True,
            )
        )  # fmt: skip
        lay.addWidget(self.strip)
        lay.addWidget(self.lanes)
        self.attack_row = kit.row(
            kit.label("Attack", role="muted"),
            self.attack_id,
            self.attack_what,
            self.remove,
            self.attack_live,
            stretch=True,
        )
        lay.addWidget(self.attack_row)
        lay.addWidget(self.hint)
        self.impact_row = kit.row(self.impact, self.impact_note, stretch=True)
        lay.addWidget(self.impact_row)
        self.more = kit.More(
            tip="The playback speed, how long the clip runs and how far it goes", name="more"
        )
        self.more.body.addWidget(
            kit.row(kit.label("Speed", role="muted"), self.speed, *presets, stretch=True)
        )
        self.more.body.addWidget(self.timing)
        self.more.body.addWidget(self.travel)
        lay.addWidget(self.more)
        lay.addStretch(1)
        self.no_scene = NoScene(studio)
        self.no_clip = kit.Empty(
            "No clip playing", "Pick an action in Actions, or a clip in Clips, and it plays here."
        )
        self.empty = QStackedWidget()
        self.empty.addWidget(self.no_scene)
        self.empty.addWidget(self.no_clip)
        self.pages = kit.Pages(page, self.empty)
        self.body.addWidget(self.pages)
        self._playing: bool | None = None
        self.timer = QTimer(self)
        self.timer.setInterval(TICK)
        self.timer.timeout.connect(self._tick)

    def _set_id(self, value: int) -> None:
        """The picked window's id, else the next one's."""
        workspace = self.workspace
        if workspace.picked_window is None:
            workspace.next_window_id = value
        else:
            workspace.set_window(workspace.picked_window, id=value)

    def _set(self, what: str, value: float | bool) -> None:
        viewport = self.workspace.viewport
        if viewport is not None and viewport.clip is not None:
            setattr(viewport.playback, what, value)

    def _in_place(self, enabled: bool) -> None:
        if self.workspace.viewport is not None:
            self.workspace.viewport.strip_root = enabled

    def sync(self) -> None:
        workspace = self.workspace
        viewport = workspace.viewport
        clip = None if viewport is None else viewport.clip
        self.pages.show_page(clip is not None)
        if viewport is None or clip is None:
            self.empty.setCurrentWidget(
                self.no_scene if viewport is None or viewport.scene is None else self.no_clip
            )
            self.timer.stop()
            return
        playback = viewport.playback
        if playback.playing != self._playing:
            self._playing = playback.playing
            theme.bind(self.play, "ph.pause" if playback.playing else "ph.play")
        kit.put(self.loop, playback.loop)
        kit.put(self.in_place, viewport.strip_root)
        kit.put(self.speed, playback.speed)
        self._show_phase()
        self._sequence()
        self._attacks()
        self.hint.setVisible(not workspace.markers and workspace.own_move_on_screen() is None)
        self.timing.setText(
            f"{playback.duration:.2f} s: {playback.end:.0f} frames at {playback.speed:.2f} per "
            "game frame,"
            f" {GAME_HZ:g} a second"
        )
        net, peak = workspace.travel(clip.slot)
        self.travel.setText(
            f"travels {net:.0f} start to end, {peak:.0f} at most"
            + ("" if net >= 1.0 else " (on the spot)")
        )
        found = workspace.manifest_clip(clip.slot)
        self.impact_row.setVisible(workspace.manifest is not None)
        impact_frame = None if found is None else found[1].impact_frame
        self.impact_note.setText(
            "no impact frame yet" if impact_frame is None else f"impact at {impact_frame}"
        )
        if playback.playing:
            self.timer.start()
        else:
            self.timer.stop()

    def _sequence(self) -> None:
        """The picked move's steps above the transport, when it has company."""
        workspace = self.workspace
        steps = workspace.sequence_of()
        self.steps.setVisible(len(steps) > 1)
        self.steps.show_steps(
            [workspace.step_of(step_name) for step_name in steps] if len(steps) > 1 else [],
            workspace.move,
        )

    def _attacks(self) -> None:
        """The lanes and the picked attack's row, while an own move's clip is on screen."""
        workspace = self.workspace
        on_screen = workspace.own_move_on_screen() is not None
        self.lanes.setVisible(on_screen)
        self.attack_row.setVisible(on_screen)
        if not on_screen:
            return
        self.lanes.fit()
        move_def = workspace.own_move()
        index = workspace.picked_window
        attack = None if move_def is None or index is None else move_def.attacks[index]
        kit.put(self.attack_id, workspace.window_id() if attack is None else attack.id)
        rec = workspace.attack_record(workspace.window_id() if attack is None else attack.id)
        what = "no record" if rec is None else f"power {rec.power}, hit group {rec.volume}"
        span = (
            ""
            if attack is None
            else f"frames {attack.frame}-{'' if attack.end is None else attack.end}, "
        )
        self.attack_what.setText(
            f"{span}{what}" + ("" if attack is not None else ", the next drawn")
        )
        self.remove.setEnabled(attack is not None)
        self._show_live()

    def _show_live(self) -> None:
        workspace, move_def = self.workspace, self.workspace.own_move()
        live = (
            []
            if move_def is None
            else [move_def.attacks[index].id for index in workspace.live_windows()]
        )
        self.attack_live.setText("out: " + ", ".join(map(str, live)) if live else "no attack out")
        self.lanes.update()

    def _show_phase(self) -> None:
        viewport = self.workspace.viewport
        if viewport is None or viewport.clip is None:
            return
        playback = viewport.playback
        self.frame.setText(f"frame {playback.phase:.1f} / {playback.end:.0f}")
        self.impact.setText(f"Set impact = frame {round(playback.phase)}")
        self.strip.show_frames(self.workspace.markers, playback.end, playback.phase)
        if self.lanes.isVisible():
            self._show_live()

    def _tick(self) -> None:
        """The playhead follows playback; a stop by itself (the end, no loop) re-syncs, and so
        does a played sequence going on to its next step."""
        if self.workspace.take_stepped():
            self.studio.changed()
        viewport = self.workspace.viewport
        if viewport is None or viewport.clip is None or not viewport.playback.playing:
            self.timer.stop()
            self.sync()
            return
        self._show_phase()
