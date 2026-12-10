import re

from PySide6.QtCore import QDate, QLocale, QRectF, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from services import title, year


def image_path(value):
    return value if re.fullmatch(r"/[\w.-]+", value or "") else ""


def portrait_icon(image):
    portrait = QPixmap(104, 104)
    portrait.fill(Qt.GlobalColor.transparent)
    with QPainter(portrait) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        circle = QPainterPath()
        circle.addEllipse(QRectF(portrait.rect()))
        painter.setClipPath(circle)
        painter.fillRect(portrait.rect(), QColor("#2c3b4d"))
        if image:
            cover = image.scaled(
                QSize(104, 104), Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawPixmap((104 - cover.width()) // 2, 0, cover)
        else:
            painter.setBrush(QColor("#a8b8cb"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(38, 23, 28, 28)
            painter.drawEllipse(22, 57, 60, 53)
    return QIcon(portrait)


class MovieHero(QWidget):
    def __init__(self):
        super().__init__()
        self.backdrop = QPixmap()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            frame = QPainterPath()
            frame.addRoundedRect(QRectF(self.rect()), 14, 14)
            painter.setClipPath(frame)
            painter.fillRect(self.rect(), QColor("#192638"))
            if not self.backdrop.isNull():
                source_width = self.backdrop.width()
                source_height = self.backdrop.height()
                crop_width = min(source_width, source_height * self.width() / self.height())
                crop_height = min(source_height, source_width * self.height() / self.width())
                source = QRectF((source_width - crop_width) / 2, (source_height - crop_height) * 0.35,
                                crop_width, crop_height)
                painter.drawPixmap(QRectF(self.rect()), self.backdrop, source)
            shade = QLinearGradient(0, 0, 0, self.height())
            shade.setColorAt(0, QColor(16, 20, 30, 70))
            shade.setColorAt(0.42, QColor(16, 20, 30, 145))
            shade.setColorAt(1, QColor(16, 20, 30, 250))
            painter.fillRect(self.rect(), shade)


class MediaPage(QScrollArea):
    def __init__(self, go_back, download=None, sections=()):
        super().__init__()
        self.setObjectName("mediaPage")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 9, 0)
        layout.setSpacing(22)
        back = QPushButton("‹  Volver al catálogo")
        back.clicked.connect(go_back)
        layout.addWidget(back, alignment=Qt.AlignmentFlag.AlignLeft)

        self.hero = MovieHero()
        self.hero.setObjectName("movieHero")
        self.hero_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.hero)
        self.hero_layout.setContentsMargins(22, 18, 22, 20)
        self.hero_layout.setSpacing(20)
        self.compact = False
        self.poster = self.text("moviePoster")
        self.poster.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_layout.addWidget(self.poster, alignment=Qt.AlignmentFlag.AlignBottom)
        hero_text = QVBoxLayout()
        hero_text.addStretch()
        self.heading = self.text("movieTitle")
        self.movie_meta = self.text("movieMeta")
        hero_text.addWidget(self.heading)
        hero_text.addWidget(self.movie_meta)
        self.availability = self.text("movieMeta")
        self.availability.hide()
        hero_text.addWidget(self.availability)
        self.resolution = self.text("movieMeta")
        self.resolution.hide()
        hero_text.addWidget(self.resolution)
        self.download_button = QPushButton("Buscar en aMule")
        self.download_button.setObjectName("primary")
        if download is not None:
            self.download_button.clicked.connect(download)
        self.download_button.setVisible(download is not None)
        self.trailer_button = QPushButton("Ver tráiler")
        self.trailer_button.clicked.connect(self.open_trailer)
        self.trailer_key = ""
        self.actions = QHBoxLayout()
        self.actions.addWidget(self.download_button)
        self.actions.addWidget(self.trailer_button)
        self.actions.addStretch()
        hero_text.addSpacing(8)
        hero_text.addLayout(self.actions)
        self.hero_layout.addLayout(hero_text, 1)
        layout.addWidget(self.hero)

        overview_heading = QLabel("Resumen")
        overview_heading.setObjectName("sectionTitle")
        self.overview = self.text("movieOverview")
        self.overview.setMaximumWidth(1100)
        self.facts = self.text("movieFacts")
        self.facts.setMaximumWidth(1100)
        self.facts.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        overview = QVBoxLayout()
        overview.setSpacing(9)
        overview.addWidget(overview_heading)
        overview.addWidget(self.overview)
        overview.addWidget(self.facts)
        layout.addLayout(overview)
        for section in sections:
            layout.addWidget(section)
        layout.addStretch()
        self.setWidget(content)

    def text(self, name):
        label = QLabel()
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    def adapt(self, compact):
        self.compact = compact
        self.hero_layout.setDirection(
            QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight
        )
        self.poster.setFixedSize(QSize(114, 171) if compact else QSize(178, 267))
        self.hero_layout.setAlignment(self.poster, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
        self.fit_title()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "heading"):
            self.fit_title()

    def fit_title(self):
        width = self.viewport().width() - 53
        if not self.compact:
            width -= self.poster.width() + self.hero_layout.spacing()
        self.heading.setMinimumHeight(max(0, self.heading.heightForWidth(max(100, width))))

    def set_poster(self, image):
        if image:
            self.poster.setPixmap(image.scaled(
                self.poster.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
            ))
        else:
            self.poster.setText("Sin póster")

    def set_backdrop(self, data):
        self.hero.backdrop = QPixmap()
        if data:
            self.hero.backdrop.loadFromData(data)
        self.hero.update()

    def set_availability(self, state):
        self.availability.setText(state)
        self.availability.setVisible(bool(state))

    def set_resolution(self, resolution):
        self.resolution.setText(f"Resolución · {resolution}" if resolution else "")
        self.resolution.setVisible(bool(resolution))

    def show_media(self, item):
        self.heading.setText(title(item))
        self.fit_title()
        genres = ", ".join(genre["name"] for genre in item.get("genres", []))
        runtime = item.get("runtime")
        seasons = item.get("number_of_seasons")
        duration = f"{runtime} min" if runtime else ""
        if seasons:
            duration = f"{seasons} {'temporada' if seasons == 1 else 'temporadas'}"
        metadata = (year(item), duration, genres)
        self.movie_meta.setText("  ·  ".join(value for value in metadata if value))
        self.overview.setText(item.get("overview") or "Sin sinopsis disponible.")
        directors = ", ".join(person["name"] for person in item.get("credits", {}).get("crew", [])
                              if person.get("job") == "Director")
        original = item.get("original_title") or item.get("original_name")
        facts = []
        if original and original != title(item):
            facts.append(f"Título original · {original}")
        if directors:
            facts.append(f"Dirección · {directors}")
        creators = ", ".join(person["name"] for person in item.get("created_by", []))
        if creators:
            facts.append(f"Creación · {creators}")
        if item.get("vote_count"):
            facts.append(f"TMDB · {item['vote_average']:.1f}/10")
        self.facts.setText("\n".join(facts))
        self.facts.setVisible(bool(facts))
        trailers = [
            clip for clip in item.get("videos", {}).get("results", [])
            if clip.get("site") == "YouTube" and clip.get("type") == "Trailer"
            and re.fullmatch(r"[A-Za-z0-9_-]{11}", clip.get("key") or "")
        ]
        trailers.sort(key=lambda clip: clip.get("official", False), reverse=True)
        self.trailer_key = trailers[0]["key"] if trailers else ""
        self.trailer_button.setVisible(bool(self.trailer_key))

    def open_trailer(self):
        if self.trailer_key:
            QDesktopServices.openUrl(QUrl(f"https://www.youtube.com/watch?v={self.trailer_key}"))


class EpisodeCard(QWidget):
    def __init__(self, episode, download):
        super().__init__()
        self.setObjectName("episodeCard")
        self.image = QPixmap()
        self.still = QLabel()
        self.still.setObjectName("episodeStill")
        self.still.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.still.hide()
        self.availability = QLabel(self.still)
        self.availability.setObjectName("episodeAvailable")
        self.availability.move(6, 6)
        self.availability.hide()
        self.body = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.body.setContentsMargins(14, 14, 14, 14)
        self.body.setSpacing(14)
        text = QWidget()
        text.setObjectName("episodeText")
        fields = QVBoxLayout(text)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setSpacing(7)
        number = episode["episode_number"]
        heading = f"{number}. {episode.get('name') or f'Episodio {number}'}"
        for name, value in (
            ("episodeTitle", heading),
            ("muted", self.formatted_date(episode.get("air_date"))),
            ("episodeOverview", episode.get("overview")),
        ):
            if value:
                label = QLabel(value)
                label.setObjectName(name)
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True)
                fields.addWidget(label)
        self.resolution = QLabel()
        self.resolution.setObjectName("muted")
        self.resolution.hide()
        fields.addWidget(self.resolution)
        button = QPushButton("Buscar en aMule")
        button.setAccessibleName(f"Buscar en aMule: {heading}")
        button.clicked.connect(download)
        fields.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.body.addWidget(text, 1)
        self.body.addWidget(self.still, alignment=Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

    def formatted_date(self, value):
        date = QDate.fromString(value or "", Qt.DateFormat.ISODate)
        return QLocale("es_ES").toString(date, "d 'de' MMMM 'de' yyyy") if date.isValid() else ""

    def adapt(self, compact):
        self.body.setDirection(
            QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight
        )
        self.still.setFixedSize(QSize(152, 86) if compact else QSize(210, 118))
        self.set_still(self.image)

    def set_still(self, image):
        if image and not image.isNull():
            self.image = image
            self.still.setPixmap(image.scaled(
                self.still.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
            ))
            self.still.show()

    def set_availability(self, resolution):
        self.availability.setText("Descargado")
        self.availability.adjustSize()
        self.availability.setVisible(resolution is not None)
        self.still.setVisible(resolution is not None or not self.image.isNull())
        self.resolution.setText(f"Resolución · {resolution}" if resolution else "")
        self.resolution.setVisible(bool(resolution))


class SeriesPage(MediaPage):
    def __init__(self, go_back, load_season, download_episode, queue_artwork, request_series, request_season):
        self.season_section = QWidget()
        self.season_layout = QVBoxLayout(self.season_section)
        self.season_layout.setContentsMargins(0, 0, 0, 0)
        self.season_layout.setSpacing(8)
        super().__init__(go_back, sections=(self.season_section,))
        self.load_season = load_season
        self.download_episode = download_episode
        self.queue_artwork = queue_artwork
        self.request_season = request_season
        self.automatic = False
        self.series_request = QPushButton("Solicitar serie completa")
        self.series_request.setObjectName("primary")
        self.series_request.clicked.connect(request_series)
        self.series_request.hide()
        self.actions.insertWidget(0, self.series_request)
        self.season_requests = {}
        self.season_panels = {}
        self.season_badges = {}
        self.loaded_seasons = set()
        self.episode_cards = []
        self.episode_resolutions = {}
        self.reset_seasons()

    def set_automatic(self, enabled):
        self.automatic = enabled
        self.series_request.setVisible(enabled)
        for button in self.season_requests.values():
            button.setVisible(enabled)

    def reset_seasons(self):
        self.season_panels.clear()
        self.season_badges.clear()
        self.loaded_seasons.clear()
        self.episode_cards.clear()
        self.episode_resolutions.clear()
        self.season_requests.clear()
        while self.season_layout.count():
            widget = self.season_layout.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        heading = QLabel("Temporadas")
        heading.setObjectName("sectionTitle")
        self.season_layout.addWidget(heading)
        self.season_section.hide()

    def show_seasons(self, seasons):
        for season in sorted(seasons, key=lambda value: value["season_number"], reverse=True):
            number = season["season_number"]
            count = season.get("episode_count")
            name = season.get("name") or f"Temporada {number}"
            label = name if count is None else f"{name}  ·  {count} {'episodio' if count == 1 else 'episodios'}"
            button = QPushButton(f"+   {label}")
            button.setObjectName("seasonToggle")
            button.setCheckable(True)
            panel = QWidget()
            layout = QVBoxLayout(panel)
            layout.setContentsMargins(12, 0, 0, 6)
            layout.setSpacing(6)
            panel.hide()
            self.season_panels[number] = button, panel, layout
            button.toggled.connect(lambda expanded, season_id=number, text=label: self.toggle_season(season_id, text, expanded))
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.addWidget(button, 1)
            badge = QLabel()
            badge.hide()
            self.season_badges[number] = badge
            row_layout.addWidget(badge)
            request = QPushButton("Solicitar temporada")
            request.setAccessibleName(f"Solicitar {name}")
            request.clicked.connect(lambda _checked, current=number: self.request_season(current))
            request.setVisible(self.automatic)
            self.season_requests[number] = request
            row_layout.addWidget(request)
            self.season_layout.addWidget(row)
            self.season_layout.addWidget(panel)
        self.season_section.setVisible(bool(seasons))

    def toggle_season(self, season, label, expanded):
        button, panel, _ = self.season_panels[season]
        button.setText(f"{'−' if expanded else '+'}   {label}")
        panel.setVisible(expanded)
        if not expanded:
            return
        for number, (other, _, _) in self.season_panels.items():
            if number != season:
                other.setChecked(False)
        if season not in self.loaded_seasons:
            self.load_season(season)

    def show_episodes(self, season, episodes):
        _, _, layout = self.season_panels[season]
        for episode in sorted(episodes, key=lambda value: value["episode_number"], reverse=True):
            number = episode["episode_number"]
            card = EpisodeCard(episode, lambda _checked=False, target=(season, number): self.download_episode(target))
            card.adapt(self.compact)
            path = image_path(episode.get("still_path"))
            self.episode_cards.append((path, card, (season, number)))
            card.set_availability(self.episode_resolutions.get((season, number)))
            if path:
                card.set_still(self.queue_artwork(path))
            layout.addWidget(card)
        if not episodes:
            empty = QLabel("No hay episodios en esta temporada.")
            empty.setObjectName("muted")
            layout.addWidget(empty)
        self.loaded_seasons.add(season)

    def adapt(self, compact):
        super().adapt(compact)
        for _, card, _ in self.episode_cards:
            card.adapt(compact)

    def update_stills(self, paths, artwork):
        for path, card, _ in self.episode_cards:
            if path in paths:
                card.set_still(artwork[path])

    def set_episode_resolutions(self, resolutions):
        self.episode_resolutions = resolutions
        for _, card, episode in self.episode_cards:
            card.set_availability(resolutions.get(episode))

    def set_season_availability(self, expected):
        for season, badge in self.season_badges.items():
            episodes = {episode for episode in expected if episode[0] == season}
            complete = episodes <= self.episode_resolutions.keys()
            badge.setObjectName("episodeAvailable" if complete else "seasonIncomplete")
            badge.style().unpolish(badge)
            badge.style().polish(badge)
            badge.setText("Completa" if complete else "Incompleta")
            badge.setVisible(bool(episodes))
