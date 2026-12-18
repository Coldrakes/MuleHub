import ctypes
import sys
from time import monotonic

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtGui import QCursor, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget


ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def set_execution_state(flags):
    if sys.platform == "win32":
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint32(flags)))
    return True


class PlaybackPower:
    # Windows asocia la solicitud al hilo de interfaz, compartido por ambos reproductores.
    active_players = 0

    def __init__(self):
        self.active = False

    def set_active(self, active):
        if self.active == active:
            return
        if active:
            if not PlaybackPower.active_players and not set_execution_state(
                ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
            ):
                return
            PlaybackPower.active_players += 1
        else:
            PlaybackPower.active_players -= 1
            if not PlaybackPower.active_players:
                set_execution_state(ES_CONTINUOUS)
        self.active = active


class PlayerOverlay(QWidget):
    def __init__(self, parent, video_view, *, reserved_height=84):
        super().__init__(parent)
        self.video_view = video_view
        self.reserved_height = reserved_height
        self.fill_window = False
        self.playback_power = PlaybackPower()
        self.destroyed.connect(lambda _object=None, power=self.playback_power: power.set_active(False))
        self.cursor_hidden = False
        self.cursor_position = QCursor.pos()
        self.last_cursor_movement = monotonic()
        self.cursor_timer = QTimer(self, interval=100)
        self.cursor_timer.timeout.connect(self.update_cursor)
        self.setObjectName("playerOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        layout = QVBoxLayout(self)
        self.panel = QWidget(self)
        self.panel.setObjectName("playerPanel")
        self.panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout.addWidget(self.panel, alignment=Qt.AlignmentFlag.AlignCenter)
        self.panel_layout = QVBoxLayout(self.panel)
        self.panel_layout.setContentsMargins(8, 8, 8, 8)
        self.panel_layout.addWidget(video_view, alignment=Qt.AlignmentFlag.AlignHCenter)

        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(self.dismiss)
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())

    def eventFilter(self, watched, event):
        if watched == self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resize_video()

    def resize_video(self):
        if self.fill_window:
            self.video_view.setFixedSize(self.size())
            return
        width = min(1120, self.width() - 48, max(360, (self.height() - self.reserved_height) * 16 // 9))
        self.video_view.setFixedSize(max(200, width), max(200, width * 9 // 16))

    def dismiss(self):
        self.close()

    def set_video_playing(self, playing):
        self.playback_power.set_active(playing)
        if playing:
            if not self.cursor_timer.isActive():
                self.cursor_position = QCursor.pos()
                self.last_cursor_movement = monotonic()
                self.cursor_timer.start()
        else:
            self.cursor_timer.stop()
            self.restore_cursor()

    def cursor_over_video(self, position):
        widget = QApplication.widgetAt(position)
        return widget is not None and (widget == self.video_view or self.video_view.isAncestorOf(widget))

    def update_cursor(self):
        position = QCursor.pos()
        if position != self.cursor_position or not self.cursor_over_video(position):
            self.cursor_position = position
            self.last_cursor_movement = monotonic()
            self.restore_cursor()
        elif not self.cursor_hidden and monotonic() - self.last_cursor_movement >= 2.6:
            if QApplication.overrideCursor() is None:
                QApplication.setOverrideCursor(Qt.CursorShape.BlankCursor)
                self.cursor_hidden = True

    def restore_cursor(self):
        if self.cursor_hidden:
            QApplication.restoreOverrideCursor()
            self.cursor_hidden = False

    def hideEvent(self, event):
        self.restore_cursor()
        super().hideEvent(event)

    def closeEvent(self, event):
        self.set_video_playing(False)
        super().closeEvent(event)

    def mousePressEvent(self, event):
        if not self.panel.geometry().contains(event.position().toPoint()):
            self.close()
        event.accept()
