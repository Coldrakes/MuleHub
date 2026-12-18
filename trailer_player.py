import re

from PySide6.QtCore import QEvent, Qt, QUrl
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


YOUTUBE_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
PLAYER_ORIGIN = "https://mulehub.6433c980-fe0c-4d56-8230-58d312f405bc"


class TrailerPage(QWebEnginePage):
    def javaScriptConsoleMessage(self, level, message, line_number, source_id):
        if (level == self.JavaScriptConsoleMessageLevel.WarningMessageLevel
                and message == "Failed to create WebGPU Context Provider"):
            return
        super().javaScriptConsoleMessage(level, message, line_number, source_id)


class TrailerPlayer(QWidget):
    def __init__(self, parent, video_id):
        super().__init__(parent)
        if not YOUTUBE_VIDEO_ID.fullmatch(video_id):
            raise ValueError("Identificador de vídeo de YouTube inválido.")

        self.setObjectName("trailerOverlay")
        self.setAccessibleName("Tráiler de YouTube")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.pending_video = video_id

        layout = QVBoxLayout(self)
        self.panel = QWidget(self)
        self.panel.setObjectName("trailerPanel")
        self.panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout.addWidget(self.panel, alignment=Qt.AlignmentFlag.AlignCenter)
        panel_layout = QVBoxLayout(self.panel)
        panel_layout.setContentsMargins(8, 8, 8, 8)
        self.player = QWebEngineView(self.panel)
        self.player.setPage(TrailerPage(self.player))
        self.player.setAccessibleName("Reproductor de YouTube")
        self.player.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
        panel_layout.addWidget(self.player)

        self.status = QLabel("Cargando tráiler…")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        panel_layout.addWidget(self.status)

        self.player.loadFinished.connect(self.on_load_finished)
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(self.close)
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())

    def eventFilter(self, watched, event):
        if watched == self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = min(1120, self.width() - 48, max(360, (self.height() - 84) * 16 // 9))
        self.player.setFixedSize(max(200, width), max(200, width * 9 // 16))

    def mousePressEvent(self, event):
        if not self.panel.geometry().contains(event.position().toPoint()):
            self.close()
        event.accept()

    def closeEvent(self, event):
        self.player.stop()
        super().closeEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.player.setFocus()
        video_id = self.pending_video
        if video_id is None:
            return
        self.pending_video = None
        # La página contenedora aporta el origen de MuleHub al iframe de YouTube.
        self.player.setHtml(
            f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="referrer" content="strict-origin-when-cross-origin">
<style>
html, body {{ margin: 0; width: 100%; height: 100%; background: #000; }}
iframe {{ display: block; width: 100%; height: 100%; border: 0; }}
</style>
</head>
<body>
<iframe title="Reproductor de YouTube"
        allow="autoplay"
        referrerpolicy="strict-origin-when-cross-origin"
        src="https://www.youtube.com/embed/{video_id}?autoplay=1&amp;fs=0&amp;origin={PLAYER_ORIGIN}"></iframe>
</body>
</html>""",
            QUrl(f"{PLAYER_ORIGIN}/"),
        )

    def on_load_finished(self, ok):
        self.status.setText("" if ok else "No se pudo cargar el tráiler.")
        self.status.setVisible(not ok)
