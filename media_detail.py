import re

from PySide6.QtCore import QDate, QLocale, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QBoxLayout, QButtonGroup, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget,
)

from services import title, year
from trailer_player import TrailerPlayer, YOUTUBE_VIDEO_ID


def image_path(value):
    return value if re.fullmatch(r"/[\w.-]+", value or "") else ""


def portrait_icon(image, *, rectangular=False):
    size = QSize(264, 332) if rectangular else QSize(104, 104)
    portrait = QPixmap(size)
    portrait.fill(Qt.GlobalColor.transparent)
    with QPainter(portrait) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        circle = QPainterPath()
        if rectangular:
            circle.addRoundedRect(QRectF(portrait.rect()), 9, 9)
        else:
            circle.addEllipse(QRectF(portrait.rect()))
        painter.setClipPath(circle)
        painter.fillRect(portrait.rect(), QColor("#2c3b4d"))
        if image:
            cover = image.scaled(
                size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawPixmap((size.width() - cover.width()) // 2, 0, cover)
        else:
            painter.setBrush(QColor("#a8b8cb"))
            painter.setPen(Qt.PenStyle.NoPen)
            if rectangular:
                painter.drawEllipse(89, 73, 86, 86)
                painter.drawEllipse(43, 175, 178, 166)
            else:
                painter.drawEllipse(38, 23, 28, 28)
                painter.drawEllipse(22, 57, 60, 53)
    return QIcon(portrait)


class MovieHero(QWidget):
    def __init__(self):
        super().__init__()
        self.backdrop = QPixmap()
        self.cinematic = False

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
            shade.setColorAt(0, QColor(16, 20, 30, 15 if self.cinematic else 70))
            shade.setColorAt(0.62 if self.cinematic else 0.42, QColor(16, 20, 30, 26 if self.cinematic else 145))
            shade.setColorAt(1, QColor(9, 12, 18, 245) if self.cinematic else QColor(16, 20, 30, 250))
            painter.fillRect(self.rect(), shade)
            if self.cinematic:
                side = QLinearGradient(0, 0, self.width(), 0)
                side.setColorAt(0, QColor(9, 12, 18, 245))
                side.setColorAt(.45, QColor(9, 12, 18, 160))
                side.setColorAt(.73, QColor(9, 12, 18, 35))
                side.setColorAt(1, QColor(9, 12, 18, 0))
                painter.fillRect(self.rect(), side)


class Synopsis(QScrollArea):
    def __init__(self, label):
        super().__init__()
        self.setObjectName("mediaSynopsis")
        self.viewport().setObjectName("mediaSynopsisViewport")
        self.setAccessibleName("Sinopsis")
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMaximumWidth(1100)
        self.label = label
        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setWidget(label)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_height()

    def update_height(self):
        self.label.setMinimumHeight(0)
        full_width = max(1, self.contentsRect().width())
        text_height = self.label.heightForWidth(full_width)
        height_limit = self.label.fontMetrics().lineSpacing() * 5 + 2
        self.setFixedHeight(max(1, min(height_limit, text_height)))
        viewport_width = max(1, self.viewport().width())
        self.label.setMinimumHeight(max(0, self.label.heightForWidth(viewport_width)))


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
        self.actions = QBoxLayout(QBoxLayout.Direction.LeftToRight)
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
        self.overview_scroll = Synopsis(self.overview)
        self.facts = self.text("movieFacts")
        self.facts.setMaximumWidth(1100)
        self.facts.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        overview = QVBoxLayout()
        self.overview_layout = overview
        self.overview_heading = overview_heading
        self.hero_text = hero_text
        overview.setSpacing(9)
        overview.addWidget(overview_heading)
        overview.addWidget(self.overview_scroll)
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
        self.poster.setFixedSize(QSize(140, 210) if compact else QSize(214, 321))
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
        runtime = item.get("runtime") or next(iter(item.get("episode_run_time") or ()), None)
        seasons = item.get("number_of_seasons")
        duration = f"{runtime} min" if runtime else ""
        if seasons and not duration:
            duration = f"{seasons} {'temporada' if seasons == 1 else 'temporadas'}"
        date = QDate.fromString(item.get("release_date") or item.get("first_air_date") or "", Qt.DateFormat.ISODate)
        premiered = QLocale("es_ES").toString(date, "d 'de' MMMM 'de' yyyy") if date.isValid() else year(item)
        metadata = (premiered, duration, genres)
        self.movie_meta.setText("  ·  ".join(value for value in metadata if value))
        self.overview.setText(item.get("overview") or "Sin sinopsis disponible.")
        self.overview_scroll.update_height()
        self.overview_scroll.verticalScrollBar().setValue(0)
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
        trailers = self.trailers(item)
        self.trailer_key = trailers[0]["key"] if trailers else ""
        self.trailer_button.setVisible(bool(self.trailer_key))

    def trailers(self, item):
        trailers = [
            clip for clip in item.get("videos", {}).get("results", [])
            if clip.get("site") == "YouTube" and clip.get("type") == "Trailer"
            and YOUTUBE_VIDEO_ID.fullmatch(clip.get("key") or "")
        ]
        trailers.sort(key=lambda clip: (clip.get("iso_639_1") == "es", clip.get("official", False)), reverse=True)
        return trailers

    def open_video(self, key):
        if YOUTUBE_VIDEO_ID.fullmatch(key):
            player = TrailerPlayer(self.window(), key)
            player.show()
            player.raise_()

    def open_trailer(self):
        if self.trailer_key:
            self.open_video(self.trailer_key)


class CinemaPage(MediaPage):
    title_size = 43
    minimum_title_size = 24

    def __init__(self, go_back, filter_catalog, *, kind="movie", download=None, show_collection=None):
        super().__init__(go_back, download)
        self.kind = kind
        self.widget().setObjectName("cinemaDetail")
        self.hero.cinematic = True
        self.hero.setObjectName("cinemaHero")
        self.heading.setObjectName("cinemaTitle")
        self.heading.setStyleSheet(f"font-size: {self.title_size}px;")
        self.filter_catalog = filter_catalog
        self.trailer_button.setObjectName("discoverAction")
        self.download_button.setObjectName("cinemaDownload")
        self.actions.removeWidget(self.trailer_button)
        self.actions.insertWidget(0, self.trailer_button)
        if kind == "movie":
            self.watch_button = QPushButton("Ver película")
            self.watch_button.setObjectName("cinemaWatch")
            self.watch_button.setToolTip("Reproducir el vídeo de la biblioteca")
            self.watch_button.hide()
            self.actions.insertWidget(0, self.watch_button)
        self.original = self.text("movieFacts")
        self.rating = self.text("cinemaRating")
        title_block = QVBoxLayout()
        title_block.setSpacing(3)
        title_block.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.hero_text.takeAt(1)
        self.heading.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        title_block.addWidget(self.heading)
        if kind == "tv":
            original_row = QHBoxLayout()
            original_row.setSpacing(10)
            original_row.setAlignment(Qt.AlignmentFlag.AlignTop)
            self.original.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
            original_row.addWidget(self.original)
            self.series_status = self.text("seriesAiringStatus")
            self.series_status.hide()
            original_row.addWidget(self.series_status, alignment=Qt.AlignmentFlag.AlignVCenter)
            original_row.addStretch()
            title_block.addLayout(original_row)
        else:
            self.original.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
            title_block.addWidget(self.original)
        self.hero_text.insertLayout(1, title_block)
        self.hero_text.insertWidget(2, self.rating)
        self.hero_text.takeAt(0)
        self.movie_meta.hide()
        self.chips_widget = QWidget()
        self.chips_widget.setObjectName("cinemaChips")
        self.chips = QGridLayout(self.chips_widget)
        self.chips.setContentsMargins(0, 0, 0, 0)
        self.chips.setSpacing(6)
        self.chips.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.chip_labels = []
        self.hero_text.insertWidget(2, self.chips_widget)
        self.overview_layout.removeWidget(self.overview_scroll)
        self.overview_heading.hide()
        self.hero_text.insertWidget(self.hero_text.count() - 2, self.overview_scroll)
        self.overview_scroll.setMaximumWidth(590)
        self.overview_layout.removeWidget(self.facts)
        self.facts.hide()

        self.cast_panel = QWidget()
        self.cast_layout = QVBoxLayout(self.cast_panel)
        self.cast_layout.setContentsMargins(0, 0, 0, 0)
        self.cast_empty = self.text("muted")
        self.cast_empty.setText("Reparto no disponible.")
        self.cast_layout.addWidget(self.cast_empty)

        self.info_panel = QWidget()
        self.info_panel.setObjectName("cinemaInformation")
        self.info = QFormLayout(self.info_panel)
        self.info.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.info.setContentsMargins(20, 12, 16, 15)
        self.info.setHorizontalSpacing(14)
        self.info.setVerticalSpacing(3)
        heading = self.text("sectionTitle")
        heading.setText("Información")
        self.info.addRow(heading)
        self.fields = {}
        for symbol, label in (
            ("📅", "Estreno"), ("◷", "Duración"), ("🌐", "País"),
            ("💬", "Idioma original"), ("🎬", "Productora"), ("🖥️", "Resolución disponible"),
        ):
            if kind == "tv" and label in {"Duración", "Resolución disponible"}:
                continue
            field = self.text("cinemaField")
            self.fields[label] = field
            self.info.addRow(self.info_label(symbol, label), field)
        self.directors = QWidget()
        self.directors.setObjectName("cinemaDirectors")
        self.director_buttons = QVBoxLayout(self.directors)
        self.director_buttons.setContentsMargins(0, 0, 0, 3)
        self.director_buttons.setSpacing(3)
        producer_row, _ = self.info.getWidgetPosition(self.fields["Productora"])
        self.info.insertRow(producer_row, self.info_label("🎥", "Dirección"), self.directors)
        self.collection_id = None
        self.collection = None
        if show_collection:
            self.collection = QPushButton()
            self.collection.setObjectName("cinemaCollection")
            self.collection.clicked.connect(lambda: show_collection(self.collection_id) if self.collection_id else None)
            self.info.addRow(self.info_label("🎞", "Saga"), self.collection)
            self.info.setRowVisible(self.collection, False)
        if kind == "tv":
            self.season_count = self.text("cinemaField")
            self.info.addRow(self.info_label("▤", "Temporadas"), self.season_count)
        self.body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.body.addWidget(self.cast_panel, 3)
        self.body.addWidget(self.info_panel, 1)
        layout = self.widget().layout()
        layout.removeItem(self.overview_layout)
        layout.insertLayout(layout.count() - 1, self.body)
        self.related_layout = layout

    def info_label(self, symbol, label):
        row = QWidget()
        row.setObjectName("cinemaInfoLabel")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(9)
        icon = self.text("cinemaInfoIcon")
        icon.setText(symbol)
        icon.setFixedWidth(23)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        text = self.text("cinemaInfoName")
        text.setText(label)
        layout.addWidget(icon)
        layout.addWidget(text, 1)
        return row

    def attach_sections(self, cast, related):
        self.cast_layout.insertWidget(0, cast)
        self.related_layout.insertWidget(self.related_layout.count() - 1, related)

    def set_cast_available(self, available):
        self.cast_empty.setVisible(not available)

    def set_movie_available(self, available):
        self.watch_button.setVisible(available)

    def set_resolution(self, resolution):
        field = self.fields["Resolución disponible"]
        field.setText(resolution)
        self.info.setRowVisible(field, bool(resolution))
        self.layout_information()

    def set_collection(self, identifier=None, name=""):
        self.collection_id = identifier
        self.collection.setText(name)
        self.info.setRowVisible(self.collection, bool(identifier and name))
        self.layout_information()

    def adapt(self, compact):
        super().adapt(compact)
        if not compact:
            self.poster.setFixedSize(248, 372)
        self.fit_title()
        self.layout_information()
        self.layout_actions()
        self.layout_chips()

    def fit_title(self):
        text = self.heading.text()
        if not text:
            return
        margins = self.hero_layout.contentsMargins()
        content_margins = self.widget().layout().contentsMargins()
        width = (self.viewport().width() - margins.left() - margins.right()
                 - content_margins.left() - content_margins.right())
        if not self.compact:
            width -= self.poster.width() + self.hero_layout.spacing()
        width = max(1, width)
        font = self.heading.font()
        size = self.title_size
        font.setPixelSize(size)
        while size > self.minimum_title_size and QFontMetrics(font).horizontalAdvance(text) > width:
            size -= 1
            font.setPixelSize(size)
        style = f"font-size: {size}px;"
        if self.heading.styleSheet() != style:
            self.heading.setStyleSheet(style)
        self.heading.setMinimumHeight(max(0, self.heading.heightForWidth(width)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.layout_information()
        self.layout_actions()
        self.layout_chips()

    def layout_information(self):
        if not hasattr(self, "info_panel"):
            return
        available = self.viewport().width() - 9 - max(0, self.body.spacing())
        normal_width = available // 4
        widest = min(available * 45 // 100, available - 340)
        width = max(normal_width, self.info.minimumSize().width())
        if not self.compact:
            while width <= widest:
                height = self.info.heightForWidth(width)
                if 0 <= height <= 440:
                    self.body.setDirection(QBoxLayout.Direction.LeftToRight)
                    self.info_panel.setMinimumWidth(width if width > normal_width else 0)
                    return
                width += 24
        self.info_panel.setMinimumWidth(0)
        self.body.setDirection(QBoxLayout.Direction.BottomToTop)

    def layout_actions(self):
        margins = self.hero_layout.contentsMargins()
        available = self.viewport().width() - margins.left() - margins.right()
        buttons = [self.actions.itemAt(index).widget() for index in range(self.actions.count())]
        widths = [button.minimumSizeHint().width() for button in buttons if button and not button.isHidden()]
        required = sum(widths) + max(0, len(widths) - 1) * max(0, self.actions.spacing())
        vertical = self.viewport().width() < 450 or (self.compact and required > available)
        self.actions.setDirection(QBoxLayout.Direction.TopToBottom if vertical else QBoxLayout.Direction.LeftToRight)

    def layout_chips(self):
        while self.chips.count():
            self.chips.takeAt(0)
        width = self.viewport().width() - 55
        if not self.compact:
            width -= self.poster.width() + self.hero_layout.spacing()
        row, column, used = 0, 0, 0
        for chip in self.chip_labels:
            size = chip.sizeHint().width() + self.chips.spacing()
            if column and used + size > width:
                row, column, used = row + 1, 0, 0
            self.chips.addWidget(chip, row, column, Qt.AlignmentFlag.AlignLeft)
            column += 1
            used += size

    def show_media(self, item):
        super().show_media(item)
        self.facts.hide()
        original = item.get("original_title") or item.get("original_name") or title(item)
        self.original.setText(" · ".join(filter(None, (original, year(item)))))
        if self.kind == "tv":
            status = item.get("status")
            premiere = QDate.fromString(item.get("first_air_date") or "", Qt.DateFormat.ISODate)
            if status in {"Ended", "Canceled"}:
                status_key, status_label = "ended", "Terminada"
            elif (premiere.isValid() and premiere > QDate.currentDate()
                  or status in {"Planned", "In Production", "Pilot"}):
                status_key, status_label = "upcoming", "Próximo estreno"
            elif status == "Returning Series" or item.get("in_production"):
                status_key, status_label = "airing", "En emisión"
            else:
                status_key, status_label = "", ""
            self.series_status.setProperty("airingState", status_key)
            self.series_status.style().unpolish(self.series_status)
            self.series_status.style().polish(self.series_status)
            self.series_status.setText(status_label)
            self.series_status.setVisible(bool(status_label))
        votes = item.get("vote_count")
        locale = QLocale("es_ES")
        score = (f"{locale.toString(float(item['vote_average']), 'f', 1)} "
                 f"({locale.toString(votes)} votos)" if votes else "")
        self.rating.setText(f"★  {score} · TMDB" if score else "")
        self.rating.setVisible(bool(votes))
        runtime = item.get("runtime") or next(iter(item.get("episode_run_time") or ()), None)
        hours, minutes = divmod(runtime or 0, 60)
        duration = " ".join(part for part in (f"{hours} h" if hours else "", f"{minutes} min" if minutes else "") if part)
        genres = item.get("genres", [])
        for chip in self.chip_labels:
            self.chips.removeWidget(chip)
            chip.hide()
            chip.deleteLater()
        self.chip_labels = []
        filters = [(year(item), {"year": year(item)})] if year(item) else []
        filters.extend((genre["name"], {"genre": str(genre["id"])}) for genre in genres if genre.get("id"))
        for value, criteria in filters:
            chip = QPushButton(value)
            chip.setObjectName("cinemaChip")
            label = "películas" if self.kind == "movie" else "series"
            chip.setAccessibleName(f"Filtrar {label} por {value}")
            chip.setToolTip(f"Ver {label} · {value}")
            chip.clicked.connect(lambda _checked, selected=criteria: self.filter_catalog(self.kind, selected))
            self.chip_labels.append(chip)
        self.chips_widget.setVisible(bool(self.chip_labels))
        self.layout_chips()
        date = QDate.fromString(item.get("release_date") or item.get("first_air_date") or "", Qt.DateFormat.ISODate)
        language = item.get("original_language")
        language_name = (QLocale(language).nativeLanguageName() or language) if language else ""
        if language == "si":
            language_name = "Cingalés"
        countries = ", ".join(country["name"] for country in item.get("production_countries", []) if country.get("name"))
        if not countries:
            countries = ", ".join(item.get("origin_country") or ())
        values = {
            "Estreno": locale.toString(date, "d 'de' MMMM 'de' yyyy") if date.isValid() else "",
            "Duración": duration,
            "País": countries,
            "Idioma original": language_name,
            "Productora": ", ".join(company["name"] for company in item.get("production_companies", []) if company.get("name")),
        }
        for label, value in values.items():
            if label in self.fields:
                self.fields[label].setText(value or "Sin datos")
        self.show_directors(item.get("credits", {}).get("crew", []))
        if self.kind == "tv":
            count = item.get("number_of_seasons")
            self.season_count.setText(str(count) if count else "")
            self.info.setRowVisible(self.season_count, bool(count))
        self.layout_information()

    def show_directors(self, crew):
        self.show_people(self.directors, self.director_buttons, (person for person in crew
                         if person.get("job") == "Director"), "director")

    def show_people(self, row, layout, people, role):
        while layout.count():
            widget = layout.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        names = {person["id"]: person["name"] for person in people if person.get("id") and person.get("name")}
        label = "películas" if self.kind == "movie" else "series"
        for person_id, name in names.items():
            button = QPushButton(name)
            button.setObjectName("cinemaDirector")
            button.setAccessibleName(f"Ver {label} de {name}")
            button.clicked.connect(
                lambda _checked, identifier=person_id, person=name:
                self.filter_catalog(self.kind, {role: str(identifier)}, person)
            )
            layout.addWidget(button)
        self.info.setRowVisible(row, bool(names))

class DownloadedCheck(QWidget):
    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#078c0c"))
            painter.drawEllipse(QRectF(1, 1, 22, 22))
            pen = QPen(QColor("#ffffff"), 3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            check = QPainterPath()
            check.moveTo(6, 12)
            check.lineTo(10, 16)
            check.lineTo(18, 8)
            painter.drawPath(check)


class EpisodeCard(QWidget):
    def __init__(self, season, episode, download):
        super().__init__()
        self.setObjectName("episodeCard")
        self.image = QPixmap()
        self.still = QLabel()
        self.still.setObjectName("episodeStill")
        self.still.setText("Sin imagen")
        self.still.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.availability = DownloadedCheck(self.still)
        self.availability.setFixedSize(24, 24)
        self.availability.setAccessibleName("Descargado")
        self.availability.setToolTip("Descargado")
        self.availability.hide()
        self.body = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.body.setContentsMargins(14, 14, 14, 14)
        self.body.setSpacing(14)
        self.body.addWidget(self.still, alignment=Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        text = QWidget()
        text.setObjectName("episodeText")
        fields = QVBoxLayout(text)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setSpacing(7)
        number = episode["episode_number"]
        heading = f"T{season} · E{number}   {episode.get('name') or f'Episodio {number}'}"
        runtime = episode.get("runtime")
        metadata = " · ".join(filter(None, (f"{runtime} min" if runtime else "", self.formatted_date(episode.get("air_date")))))
        for name, value in (
            ("episodeTitle", heading),
            ("muted", metadata),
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
        self.body.addWidget(text, 1)
        button = QPushButton("↓")
        button.setObjectName("episodeDownload")
        button.setToolTip("Buscar en aMule")
        button.setAccessibleName(f"Buscar en aMule: {heading}")
        button.clicked.connect(download)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.play_button = QPushButton("▶")
        self.play_button.setObjectName("episodePlay")
        self.play_button.setAccessibleName(f"Reproducir: {heading}")
        self.play_button.setToolTip("Reproducir capítulo")
        self.play_button.hide()
        actions.addWidget(self.play_button)
        actions.addWidget(button)
        self.body.addLayout(actions)
        self.body.setAlignment(actions, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)

    def formatted_date(self, value):
        date = QDate.fromString(value or "", Qt.DateFormat.ISODate)
        return QLocale("es_ES").toString(date, "d MMM yyyy") if date.isValid() else ""

    def adapt(self, compact):
        self.body.setDirection(
            QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight
        )
        self.still.setFixedSize(QSize(192, 108) if compact else QSize(224, 126))
        self.availability.move(self.still.width() - self.availability.width() - 6, 6)
        self.set_still(self.image)

    def set_still(self, image):
        if image and not image.isNull():
            self.image = image
            self.still.setPixmap(image.scaled(
                self.still.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
            ))
            self.still.show()

    def set_availability(self, resolution):
        self.availability.setVisible(resolution is not None)
        self.play_button.setVisible(resolution is not None)
        self.resolution.setText(f"Resolución · {resolution}" if resolution else "")
        self.resolution.setVisible(bool(resolution))


class SeriesPage(CinemaPage):
    episode_play_requested = Signal(int, int, str)

    def __init__(self, go_back, load_season, download_episode, queue_artwork, request_series, request_season,
                 filter_catalog, show_collection):
        super().__init__(go_back, filter_catalog, kind="tv", show_collection=show_collection)
        self.season_section = QWidget()
        self.season_section.setObjectName("seasonBrowser")
        self.season_browser = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.season_section)
        self.season_browser.setContentsMargins(14, 14, 14, 14)
        self.season_browser.setSpacing(16)
        self.season_column = QWidget()
        season_column = QVBoxLayout(self.season_column)
        season_column.setContentsMargins(0, 0, 0, 0)
        season_column.addWidget(self.season_heading("Temporadas"))
        self.season_scroll, self.season_layout = self.make_season_scroll("Lista de temporadas")
        season_column.addWidget(self.season_scroll)
        episode_column = QWidget()
        episode_layout = QVBoxLayout(episode_column)
        episode_layout.setContentsMargins(0, 0, 0, 0)
        header = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.episode_header = header
        self.episode_heading = self.season_heading("")
        header.addWidget(self.episode_heading, 1)
        self.season_request = QPushButton("Solicitar temporada")
        self.season_request.clicked.connect(self.request_selected_season)
        header.addWidget(self.season_request)
        episode_layout.addLayout(header)
        self.episode_scroll, self.episode_layout = self.make_season_scroll("Lista de episodios")
        episode_layout.addWidget(self.episode_scroll)
        self.episode_status = self.text("muted")
        episode_layout.addWidget(self.episode_status)
        self.season_browser.addWidget(self.season_column, 1, Qt.AlignmentFlag.AlignTop)
        self.season_browser.addWidget(episode_column, 3)
        self.related_layout.insertWidget(self.related_layout.count() - 1, self.season_section)
        self.load_season = load_season
        self.download_episode = download_episode
        self.queue_artwork = queue_artwork
        self.request_season = request_season
        self.automatic = False
        self.series_request = QPushButton("Solicitar serie completa")
        self.series_request.setObjectName("cinemaDownload")
        self.series_request.clicked.connect(request_series)
        self.series_request.hide()
        self.actions.insertWidget(1, self.series_request)
        self.season_buttons = {}
        self.season_group = QButtonGroup(self)
        self.season_posters = {}
        self.season_labels = {}
        self.selected_season = None
        self.season_badges = {}
        self.loaded_seasons = {}
        self.episode_cards = []
        self.episode_resolutions = {}
        self.reset_seasons()
        self.adapt(False)

    def season_heading(self, text):
        heading = self.text("sectionTitle")
        heading.setText(text)
        return heading

    def make_season_scroll(self, name):
        scroll = QScrollArea()
        scroll.setObjectName("seasonScroll")
        scroll.setAccessibleName(name)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 6, 0)
        layout.setSpacing(7)
        scroll.setWidget(content)
        return scroll, layout

    def set_automatic(self, enabled):
        self.automatic = enabled
        self.series_request.setVisible(enabled)
        self.season_request.setVisible(enabled and self.selected_season is not None)

    def request_selected_season(self):
        if self.selected_season is not None:
            self.request_season(self.selected_season)

    def clear_rows(self, layout):
        while layout.count():
            widget = layout.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.deleteLater()

    def reset_seasons(self):
        for button in self.season_buttons.values():
            self.season_group.removeButton(button)
        self.season_buttons.clear()
        self.season_posters.clear()
        self.season_labels.clear()
        self.season_badges.clear()
        self.loaded_seasons.clear()
        self.episode_cards.clear()
        self.episode_resolutions.clear()
        self.selected_season = None
        self.season_request.hide()
        self.episode_status.clear()
        self.clear_rows(self.season_layout)
        self.clear_rows(self.episode_layout)
        self.season_section.hide()

    def show_seasons(self, seasons):
        ordered = sorted(seasons, key=lambda value: (value["season_number"] == 0, value["season_number"]))
        for season in ordered:
            number = season["season_number"]
            count = season.get("episode_count")
            name = season.get("name") or f"Temporada {number}"
            date = QDate.fromString(season.get("air_date") or "", Qt.DateFormat.ISODate)
            count_label = f"{count} {'episodio' if count == 1 else 'episodios'}" if count else ""
            if date.isValid() and date > QDate.currentDate():
                subtitle = f"Próximamente · {date.year()}"
            else:
                date_label = str(date.year()) if date.isValid() else ""
                subtitle = " · ".join(filter(None, (count_label, date_label))) or "Sin fecha"
            button = QPushButton(f"{name}\n{subtitle}")
            button.setObjectName("seasonToggle")
            button.setCheckable(True)
            button.setIconSize(QSize(40, 60))
            self.season_group.addButton(button)
            self.season_buttons[number] = button
            self.season_labels[number] = (name, count)
            button.clicked.connect(lambda _checked, current=number: self.select_season(current))
            path = image_path(season.get("poster_path"))
            if path:
                self.season_posters[number] = path
                image = self.queue_artwork(path)
                if image:
                    button.setIcon(QIcon(image))
            row = QWidget()
            row_layout = QVBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.addWidget(button, 1)
            badge_layout = QHBoxLayout(button)
            badge_layout.setContentsMargins(0, 0, 12, 0)
            badge_layout.addStretch()
            badge = QLabel(button)
            badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            badge.hide()
            self.season_badges[number] = badge
            badge_layout.addWidget(badge, alignment=Qt.AlignmentFlag.AlignVCenter)
            self.season_layout.addWidget(row)
        self.season_layout.addStretch()
        self.season_section.setVisible(bool(seasons))
        if ordered:
            self.select_season(ordered[0]["season_number"], request=False)

    def select_season(self, season, request=True):
        if season == self.selected_season and season in self.loaded_seasons:
            return
        self.selected_season = season
        self.season_buttons[season].setChecked(True)
        name, count = self.season_labels[season]
        suffix = f" ({count} {'episodio' if count == 1 else 'episodios'})" if count is not None else ""
        self.episode_heading.setText(f"{name}{suffix}")
        self.season_request.setVisible(self.automatic)
        self.episode_status.clear()
        if season in self.loaded_seasons:
            self.render_episodes(season, self.loaded_seasons[season])
        elif request:
            self.clear_rows(self.episode_layout)
            self.episode_cards.clear()
            self.load_season(season)

    def show_episodes(self, season, episodes):
        self.loaded_seasons[season] = episodes
        if season == self.selected_season:
            self.render_episodes(season, episodes)

    def render_episodes(self, season, episodes):
        self.clear_rows(self.episode_layout)
        self.episode_cards.clear()
        for episode in sorted(episodes, key=lambda value: value["episode_number"]):
            number = episode["episode_number"]
            card = EpisodeCard(season, episode, lambda _checked=False, target=(season, number): self.download_episode(target))
            card.play_button.clicked.connect(
                lambda _checked=False, number=number, name=episode.get("name") or f"Episodio {number}":
                self.episode_play_requested.emit(season, number, name)
            )
            card.adapt(self.compact)
            path = image_path(episode.get("still_path"))
            self.episode_cards.append((path, card, (season, number)))
            card.set_availability(self.episode_resolutions.get((season, number)))
            if path:
                card.set_still(self.queue_artwork(path))
            self.episode_layout.addWidget(card)
        if not episodes:
            empty = QLabel("No hay episodios en esta temporada.")
            empty.setObjectName("muted")
            self.episode_layout.addWidget(empty)
        self.episode_layout.addStretch()
        self.episode_scroll.verticalScrollBar().setValue(0)

    def adapt(self, compact):
        super().adapt(compact)
        self.season_browser.setDirection(QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight)
        self.episode_header.setDirection(QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight)
        self.season_scroll.setFixedHeight(172 if compact else 418)
        self.episode_scroll.setFixedHeight(365 if compact else 418)
        for _, card, _ in self.episode_cards:
            card.adapt(compact)

    def update_stills(self, paths, artwork):
        for season, path in self.season_posters.items():
            if path in paths:
                self.season_buttons[season].setIcon(QIcon(artwork[path]))
        for path, card, _ in self.episode_cards:
            if path in paths:
                card.set_still(artwork[path])

    def set_episode_resolutions(self, resolutions):
        self.episode_resolutions = resolutions
        for _, card, episode in self.episode_cards:
            card.set_availability(resolutions.get(episode))

    def set_season_availability(self, expected):
        local_seasons = {season for season, _ in self.episode_resolutions}
        for season, badge in self.season_badges.items():
            episodes = {episode for episode in expected if episode[0] == season}
            visible = bool(episodes) and season in local_seasons
            complete = episodes <= self.episode_resolutions.keys()
            badge.setObjectName("episodeAvailable" if complete else "seasonIncomplete")
            badge.style().unpolish(badge)
            badge.style().polish(badge)
            badge.setText(("Completa" if complete else "Incompleta") if visible else "")
            badge.setVisible(visible)
            button = self.season_buttons[season]
            if button.property("hasAvailability") != visible:
                button.setProperty("hasAvailability", visible)
                button.style().unpolish(button)
                button.style().polish(button)
