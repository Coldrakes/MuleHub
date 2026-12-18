import re

from PySide6.QtCore import QUrl
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QLabel

from player_overlay import PlayerOverlay


YOUTUBE_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
PLAYER_ORIGIN = "https://mulehub.6433c980-fe0c-4d56-8230-58d312f405bc"


class TrailerPage(QWebEnginePage):
    def javaScriptConsoleMessage(self, level, message, line_number, source_id):
        if (level == self.JavaScriptConsoleMessageLevel.WarningMessageLevel
                and message == "Failed to create WebGPU Context Provider"):
            return
        super().javaScriptConsoleMessage(level, message, line_number, source_id)


class TrailerPlayer(PlayerOverlay):
    def __init__(self, parent, video_id):
        if not YOUTUBE_VIDEO_ID.fullmatch(video_id):
            raise ValueError("Identificador de vídeo de YouTube inválido.")

        super().__init__(parent, QWebEngineView())
        self.setAccessibleName("Tráiler de YouTube")
        self.pending_video = video_id

        self.player = self.video_view
        self.player.setPage(TrailerPage(self.player))
        self.player.setAccessibleName("Reproductor de YouTube")
        self.player.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)

        self.status = QLabel("Cargando tráiler…")
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        self.panel_layout.addWidget(self.status)

        self.player.loadFinished.connect(self.on_load_finished)
        self.player.titleChanged.connect(self.update_playback_power)
        self.player.renderProcessTerminated.connect(lambda *_args: self.set_video_playing(False))

    def update_playback_power(self, title):
        if title == "MuleHub:playing":
            self.set_video_playing(True)
        elif title == "MuleHub:idle":
            self.set_video_playing(False)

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
<iframe id="trailer" title="Reproductor de YouTube"
        allow="autoplay"
        referrerpolicy="strict-origin-when-cross-origin"
        src="https://www.youtube.com/embed/{video_id}?autoplay=1&amp;enablejsapi=1&amp;fs=0&amp;origin={PLAYER_ORIGIN}"></iframe>
<script>
function onYouTubeIframeAPIReady() {{
    new YT.Player("trailer", {{
        events: {{
            onReady: (event) => updatePlayback(event.target.getPlayerState()),
            onStateChange: (event) => updatePlayback(event.data),
            onError: () => {{ document.title = "MuleHub:idle"; }}
        }}
    }});
}}
function updatePlayback(state) {{
    if (state === YT.PlayerState.PLAYING) {{
        document.title = "MuleHub:playing";
    }} else if (state !== YT.PlayerState.BUFFERING) {{
        document.title = "MuleHub:idle";
    }}
}}
</script>
<script async src="https://www.youtube.com/iframe_api"></script>
</body>
</html>""",
            QUrl(f"{PLAYER_ORIGIN}/"),
        )

    def on_load_finished(self, ok):
        if not ok:
            self.set_video_playing(False)
        self.status.setText("" if ok else "No se pudo cargar el tráiler.")
        self.status.setVisible(not ok)
