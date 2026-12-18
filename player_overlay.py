from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QVBoxLayout, QWidget


class PlayerOverlay(QWidget):
    def __init__(self, parent, video_view, *, reserved_height=84):
        super().__init__(parent)
        self.video_view = video_view
        self.reserved_height = reserved_height
        self.fill_window = False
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

    def mousePressEvent(self, event):
        if not self.panel.geometry().contains(event.position().toPoint()):
            self.close()
        event.accept()
