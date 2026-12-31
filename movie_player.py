from PySide6.QtCore import QEvent, QSignalBlocker, QSizeF, QTimer, Qt, QUrl
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaMetaData, QMediaPlayer
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import QApplication, QBoxLayout, QComboBox, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from diagnostics import logger
from player_overlay import PlayerOverlay


def playback_time(milliseconds):
    hours, seconds = divmod(milliseconds // 1000, 3600)
    minutes, seconds = divmod(seconds, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


class MoviePlayer(PlayerOverlay):
    def __init__(self, parent, title, entries):
        super().__init__(parent, QGraphicsView())
        self.setAccessibleName(title)
        self.movie_title = title
        self.entries = entries
        self.previous_window_state = None
        self.closing_player = False

        self.media = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(0.7)
        self.media.setAudioOutput(self.audio)
        self.video_view.setAccessibleName("Vídeo de la película")
        self.video_view.setFrameStyle(0)
        self.video_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.video_view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.video_view.setBackgroundBrush(QBrush(QColor("black")))
        self.scene = QGraphicsScene(self.video_view)
        self.video_view.setScene(self.scene)
        self.video_item = QGraphicsVideoItem()
        self.scene.addItem(self.video_item)
        self.media.setVideoOutput(self.video_item)

        viewport = self.video_view.viewport()
        self.header = QWidget(viewport)
        self.header.setObjectName("movieHeader")
        self.header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.header_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.header)
        self.header_layout.setContentsMargins(12, 8, 12, 10)
        heading = QHBoxLayout()
        close = QPushButton("×")
        close.setAccessibleName("Cerrar reproductor")
        close.setToolTip("Cerrar reproductor")
        close.clicked.connect(self.close)
        heading.addWidget(close)
        self.title_label = QLabel()
        self.title_label.setObjectName("playingTitle")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        heading.addWidget(self.title_label, 1)
        self.header_layout.addLayout(heading, 1)
        options = QHBoxLayout()
        self.header_layout.addLayout(options)
        self.controls = QWidget(viewport)
        self.controls.setObjectName("movieControls")
        self.controls.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QVBoxLayout(self.controls)
        layout.setContentsMargins(12, 8, 12, 10)
        layout.setSpacing(6)
        if len(entries) > 1:
            versions = QComboBox()
            versions.setAccessibleName("Archivo de vídeo")
            versions.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            versions.setMinimumContentsLength(12)
            for entry in entries:
                versions.addItem(entry.path.name, str(entry.path))
            versions.currentIndexChanged.connect(self.play_file)
            options.addWidget(versions)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.hide()
        layout.addWidget(self.status)

        timeline = QHBoxLayout()
        self.elapsed = QLabel("00:00")
        self.duration = QLabel("00:00")
        self.position = QSlider(Qt.Orientation.Horizontal)
        self.position.setRange(0, 0)
        self.position.setAccessibleName("Posición de reproducción")
        self.position.setEnabled(False)
        self.position.valueChanged.connect(lambda seconds: self.media.setPosition(seconds * 1000))
        timeline.addWidget(self.elapsed)
        timeline.addWidget(self.position, 1)
        timeline.addWidget(self.duration)
        layout.addLayout(timeline)

        controls = QHBoxLayout()
        controls.addStretch()
        for caption, offset, description in (("−10 s", -10000, "Retroceder 10 segundos"),
                                             ("+10 s", 10000, "Avanzar 10 segundos")):
            button = QPushButton(caption)
            button.setAccessibleName(description)
            button.setToolTip(description)
            button.setEnabled(self.media.isSeekable())
            button.clicked.connect(lambda _checked, step=offset: self.seek_relative(step))
            self.media.seekableChanged.connect(button.setEnabled)
            controls.addWidget(button)
        self.play_button = QPushButton()
        self.play_button.setObjectName("moviePlay")
        self.update_play_button(QMediaPlayer.PlaybackState.StoppedState)
        self.play_button.clicked.connect(self.toggle_playback)
        controls.insertWidget(2, self.play_button)
        controls.addStretch()
        layout.addLayout(controls)

        options.addWidget(QLabel("Volumen"))
        volume = QSlider(Qt.Orientation.Horizontal)
        volume.setRange(0, 100)
        volume.setValue(70)
        volume.setAccessibleName("Volumen")
        volume.setFixedWidth(58)
        volume.valueChanged.connect(lambda value: self.audio.setVolume(value / 100))
        options.addWidget(volume)
        self.audio_tracks = QComboBox()
        self.audio_tracks.setAccessibleName("Pista de audio")
        self.subtitle_tracks = QComboBox()
        self.subtitle_tracks.setAccessibleName("Subtítulos")
        for label, field in (("Audio", self.audio_tracks), ("Subtítulos", self.subtitle_tracks)):
            field.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            field.setMinimumContentsLength(5)
            field.setToolTip(label)
            options.addWidget(field, 1)
        self.fullscreen_button = QPushButton("⛶")
        self.fullscreen_button.clicked.connect(self.toggle_fullscreen)
        self.update_fullscreen_button()
        options.addWidget(self.fullscreen_button)
        self.audio_tracks.currentIndexChanged.connect(
            lambda index: self.media.setActiveAudioTrack(self.audio_tracks.itemData(index)) if index >= 0 else None,
        )
        self.subtitle_tracks.currentIndexChanged.connect(
            lambda index: self.media.setActiveSubtitleTrack(self.subtitle_tracks.itemData(index)) if index >= 0 else None,
        )
        self.media.tracksChanged.connect(self.update_tracks)
        self.media.seekableChanged.connect(self.position.setEnabled)
        self.media.positionChanged.connect(self.update_position)
        self.media.durationChanged.connect(self.update_duration)
        self.media.playbackStateChanged.connect(self.update_play_button)
        self.media.mediaStatusChanged.connect(self.update_status)
        self.media.errorOccurred.connect(self.show_error)
        self.controls_timer = QTimer(self, singleShot=True, interval=2600)
        self.controls_timer.timeout.connect(self.hide_idle_controls)
        for target in (viewport, self.header, self.controls, *self.header.findChildren(QWidget), *self.controls.findChildren(QWidget)):
            target.setMouseTracking(True)
            target.installEventFilter(self)
        space = QShortcut(QKeySequence(Qt.Key.Key_Space), self.video_view)
        space.setContext(Qt.ShortcutContext.WidgetShortcut)
        space.activated.connect(self.toggle_playback)
        self.update_tracks()
        self.play_file(0)

    def showEvent(self, event):
        super().showEvent(event)
        self.video_view.setFocus()
        self.position_controls()
        self.reveal_controls()

    def eventFilter(self, watched, event):
        if hasattr(self, "controls_timer"):
            kind = event.type()
            if watched == self.video_view.viewport() and kind == QEvent.Type.Resize:
                self.position_controls()
            if kind in (QEvent.Type.Enter, QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress):
                if watched in (self.video_view.viewport(), self.controls, self.header) or (
                    isinstance(watched, QWidget) and (self.controls.isAncestorOf(watched) or self.header.isAncestorOf(watched))
                ):
                    self.reveal_controls()
            elif watched in (self.controls, self.header) and kind == QEvent.Type.Leave:
                self.controls_timer.start()
        return super().eventFilter(watched, event)

    def position_controls(self):
        viewport = self.video_view.viewport()
        self.video_item.setSize(QSizeF(viewport.size()))
        self.scene.setSceneRect(0, 0, viewport.width(), viewport.height())
        compact = viewport.width() < 740
        self.header_layout.setDirection(QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight)
        title_width = viewport.width() - 70 if compact else viewport.width() // 3
        self.title_label.setText(self.title_label.fontMetrics().elidedText(self.movie_title, Qt.TextElideMode.ElideRight, max(0, title_width)))
        self.title_label.setToolTip(self.movie_title)
        self.header.setGeometry(0, 0, viewport.width(), self.header.sizeHint().height())
        height = self.controls.sizeHint().height()
        self.controls.setGeometry(0, max(0, viewport.height() - height), viewport.width(), height)

    def reveal_controls(self):
        if self.controls.isHidden():
            self.header.show()
            self.header.raise_()
            self.controls.show()
            self.controls.raise_()
        self.controls_timer.start()

    def hide_idle_controls(self):
        if self.media.playbackState() != QMediaPlayer.PlaybackState.PlayingState or self.status.isVisible():
            return
        if self.controls.underMouse() or self.header.underMouse() or QApplication.activePopupWidget() or self.position.isSliderDown():
            self.controls_timer.start()
            return
        focus = QApplication.focusWidget()
        if focus and (self.controls.isAncestorOf(focus) or self.header.isAncestorOf(focus)):
            self.video_view.setFocus()
        self.controls.hide()
        self.header.hide()

    def cursor_over_video(self, position):
        if self.controls.underMouse() or self.header.underMouse() or QApplication.activePopupWidget():
            return False
        return super().cursor_over_video(position)

    def seek_relative(self, milliseconds):
        self.media.setPosition(max(0, min(self.media.duration(), self.media.position() + milliseconds)))

    def update_fullscreen_button(self):
        label = "Salir de pantalla completa" if self.fill_window else "Pantalla completa"
        self.fullscreen_button.setAccessibleName(label)
        self.fullscreen_button.setToolTip(label)
        self.fullscreen_button.setCheckable(True)
        self.fullscreen_button.setChecked(self.fill_window)

    def toggle_fullscreen(self):
        window = self.window()
        if self.fill_window:
            self.restore_window()
        else:
            self.previous_window_state = window.windowState()
            self.fill_window = True
            window.showFullScreen()
        margin = 0 if self.fill_window else 8
        self.panel_layout.setContentsMargins(margin, margin, margin, margin)
        if self.fill_window:
            self.layout().setContentsMargins(0, 0, 0, 0)
        else:
            self.layout().unsetContentsMargins()
        self.resize_video()
        self.update_fullscreen_button()
        self.reveal_controls()

    def restore_window(self):
        if self.previous_window_state is not None:
            self.fill_window = False
            self.window().setWindowState(self.previous_window_state)
            self.previous_window_state = None

    def dismiss(self):
        if self.fill_window:
            self.toggle_fullscreen()
        else:
            super().dismiss()

    def play_file(self, index):
        self.status.hide()
        self.play_button.setEnabled(True)
        self.media.setSource(QUrl.fromLocalFile(str(self.entries[index].path)))
        self.media.play()

    def toggle_playback(self):
        if self.media.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.media.pause()
        else:
            self.media.play()

    def update_play_button(self, state):
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.set_video_playing(playing)
        name = "Pausar" if playing else "Reproducir"
        self.play_button.setText("Ⅱ" if playing else "▶")
        self.play_button.setAccessibleName(name)
        self.play_button.setToolTip(name)
        if hasattr(self, "controls_timer"):
            self.reveal_controls()

    def update_duration(self, duration):
        self.duration.setText(playback_time(duration))
        with QSignalBlocker(self.position):
            self.position.setMaximum(duration // 1000)

    def update_position(self, position):
        self.elapsed.setText(playback_time(position))
        if not self.position.isSliderDown():
            with QSignalBlocker(self.position):
                self.position.setValue(position // 1000)

    def update_tracks(self):
        for label, field, tracks, active, optional in (
            ("Pista", self.audio_tracks, self.media.audioTracks(), self.media.activeAudioTrack(), False),
            ("Subtítulos", self.subtitle_tracks, self.media.subtitleTracks(), self.media.activeSubtitleTrack(), True),
        ):
            with QSignalBlocker(field):
                field.clear()
                if optional:
                    field.addItem("Desactivados", -1)
                for index, metadata in enumerate(tracks):
                    name = metadata.stringValue(QMediaMetaData.Key.Title) or metadata.stringValue(QMediaMetaData.Key.Language)
                    field.addItem(name or f"{label} {index + 1}", index)
                field.setCurrentIndex(field.findData(active))
                field.setEnabled(bool(tracks))

    def update_status(self, status):
        if self.closing_player:
            return
        if status == QMediaPlayer.MediaStatus.LoadingMedia:
            self.status.setText("Cargando vídeo…")
            self.status.show()
        elif status != QMediaPlayer.MediaStatus.InvalidMedia:
            self.status.hide()
        self.position_controls()

    def show_error(self, error, message):
        if self.closing_player:
            return
        logger.warning("Error de reproducción local: qt=%s", error.name)
        self.set_video_playing(False)
        self.status.setText(f"No se pudo reproducir el archivo. {message}")
        self.status.show()
        self.play_button.setEnabled(False)
        self.position_controls()
        self.reveal_controls()

    def closeEvent(self, event):
        self.closing_player = True
        self.media.stop()
        self.media.setSource(QUrl())
        self.restore_window()
        super().closeEvent(event)
