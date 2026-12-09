import json
import sys
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from html import escape
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, QStandardPaths, QTimer, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
    QListView, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea,
    QSizePolicy, QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from automatic_requests import AutomaticRequests
from diagnostics import configure_diagnostics, describe_error, record_error
from library import LibraryInventory, available_resolutions, published_episodes, resolve_library_series, scan_libraries, series_status
from media_detail import MediaPage, SeriesPage, image_path, portrait_icon
from organizer import Organizer
from preferences import OptionsDialog, PreferenceStore
from services import Catalog, Mule, ServiceError, normalize, request, title, year


VERSION = "0.0.6-alpha"
ART_SIZE = QSize(200, 300)
AVAILABILITY_ROLE = Qt.ItemDataRole.UserRole + 1


def poster_path(item):
    return image_path(item.get("poster_path"))


def poster_icon(image, media_type, availability=""):
    movie = media_type == "movie"
    poster = QPixmap(ART_SIZE)
    poster.fill(Qt.GlobalColor.transparent)
    with QPainter(poster) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        frame = QPainterPath()
        frame.addRoundedRect(QRectF(poster.rect()), 9, 9)
        painter.setClipPath(frame)
        if image:
            cover = image.scaled(
                ART_SIZE, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawPixmap((poster.width() - cover.width()) // 2, (poster.height() - cover.height()) // 2, cover)
        else:
            painter.fillRect(poster.rect(), QColor("#29364c"))
            painter.setPen(QColor("#c1cde0"))
            painter.drawText(poster.rect(), Qt.AlignmentFlag.AlignCenter, "Sin póster")
        badge = QRectF(10, 10, 82 if movie else 57, 27)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#123c36" if movie else "#372958"))
        painter.drawRoundedRect(badge, 5, 5)
        painter.setPen(QColor("#a1f2d5" if movie else "#e2d6ff"))
        font = painter.font()
        font.setPixelSize(15)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, "Película" if movie else "Serie")
        if availability:
            ribbon = QRectF(10, poster.height() - 38, poster.width() - 20, 28)
            painter.setBrush(QColor("#143d31" if availability in {"Completa", "Descargada"} else "#46351d"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(ribbon, 5, 5)
            painter.setPen(QColor("#d4f7e6" if availability in {"Completa", "Descargada"} else "#fff0ce"))
            painter.drawText(ribbon, Qt.AlignmentFlag.AlignCenter, availability)
    return QIcon(poster)


def interface_icon(name):
    pixmap = QPixmap(48, 48)
    pixmap.fill(Qt.GlobalColor.transparent)
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(2, 2)
        painter.setPen(QPen(QColor("#c6e7de"), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if name == "explore":
            painter.drawEllipse(3, 3, 18, 18)
            compass = QPainterPath()
            compass.moveTo(16, 8)
            compass.lineTo(13.5, 13.5)
            compass.lineTo(8, 16)
            compass.lineTo(10.5, 10.5)
            compass.closeSubpath()
            painter.drawPath(compass)
        elif name == "movie":
            painter.drawRoundedRect(QRectF(3, 4, 18, 16), 2, 2)
            painter.drawLine(7, 4, 7, 20)
            painter.drawLine(17, 4, 17, 20)
            painter.drawLine(3, 12, 21, 12)
        elif name == "tv":
            painter.drawRoundedRect(QRectF(3, 4, 18, 13), 2, 2)
            painter.drawLine(12, 17, 12, 21)
            painter.drawLine(8, 21, 16, 21)
        elif name == "queue":
            painter.drawEllipse(3, 3, 18, 18)
            painter.drawLine(12, 7, 12, 12)
            painter.drawLine(12, 12, 16, 12)
        elif name == "library":
            painter.drawRoundedRect(QRectF(3, 5, 18, 15), 2, 2)
            painter.drawLine(3, 10, 21, 10)
            painter.drawLine(8, 15, 16, 15)
        elif name == "settings":
            for y, point in ((6, 9), (12, 15), (18, 11)):
                painter.drawLine(3, y, point - 2, y)
                painter.drawLine(point + 2, y, 21, y)
                painter.drawEllipse(point - 2, y - 2, 4, 4)
        elif name == "search":
            painter.drawEllipse(4, 4, 11, 11)
            painter.drawLine(14, 14, 20, 20)
        elif name == "user":
            painter.drawEllipse(8, 4, 8, 8)
            painter.drawArc(QRectF(4, 14, 16, 12), 0, 180 * 16)
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


class CarouselView(QListWidget):
    def wheelEvent(self, event):
        event.ignore()


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MuleHub")
        self.resize(1240, 800)
        self.setMinimumSize(480, 440)
        self.setStyleSheet(Path(__file__).with_name("catalog.qss").read_text(encoding="utf-8"))
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.artwork_executor = ThreadPoolExecutor(max_workers=4)
        self.library_executor = ThreadPoolExecutor(max_workers=2)
        self.library_scan_executor = ThreadPoolExecutor(max_workers=1)
        self.organizer_executor = ThreadPoolExecutor(max_workers=1)
        data = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
        data_directory = Path(data) / "MuleHub"
        configure_diagnostics(data_directory)
        self.organizer = Organizer(data_directory / "transfers.sqlite3")
        self.automatic = AutomaticRequests(data_directory / "requests.sqlite3", self.organizer)
        self.automatic_executor = ThreadPoolExecutor(max_workers=1)
        self.manual_executor = ThreadPoolExecutor(max_workers=1)
        self.manual_requests = {}
        self.automatic_job = None
        self.next_automatic_check = 0
        self.automatic_rows_rendered = None
        self.queue_executor = ThreadPoolExecutor(max_workers=1)
        self.queue_job = None
        self.queue_server = None
        self.queue_rows = {}
        self.next_queue_check = 0
        self.organizer_job = None
        self.next_organization = 0
        self.organization_requested = False
        self.inventory = LibraryInventory()
        self.library_result = None
        self.library_job = None
        self.library_scan_locations = ()
        self.library_refresh_pending = False
        self.library_error = ""
        self.coverage_jobs = {}
        self.coverage = {}
        self.library_series = {}
        self.library_nodes = {}
        self.artwork_jobs = {}
        self.artwork = {}
        self.catalog_pages = {}
        self.shelves = []
        self.kind = ""
        self.detail_item = None
        self.compact_layout = None
        self.compact_navigation = None
        self.poster_width = 136
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.finish_work)
        self.artwork_timer = QTimer(self)
        self.artwork_timer.setInterval(125)
        self.artwork_timer.timeout.connect(self.update_artwork)
        self.library_timer = QTimer(self)
        self.library_timer.setInterval(150)
        self.library_timer.timeout.connect(self.update_library)
        self.organizer_timer = QTimer(self)
        self.organizer_timer.setInterval(1000)
        self.organizer_timer.timeout.connect(self.update_organization)
        self.automatic_timer = QTimer(self)
        self.automatic_timer.setInterval(750)
        self.automatic_timer.timeout.connect(self.update_requests_page)

        self.store = PreferenceStore()
        self.preferences, warning = self.store.load()

        self.query = QLineEdit()
        self.query.setObjectName("catalogQuery")
        self.query.setPlaceholderText("Buscar películas o series")
        self.query.setClearButtonEnabled(True)
        self.query.returnPressed.connect(self.search_catalog)
        search_button = QPushButton()
        search_button.setObjectName("searchButton")
        search_button.setIcon(interface_icon("search"))
        search_button.setAccessibleName("Buscar")
        search_button.setToolTip("Buscar")
        search_button.clicked.connect(self.search_catalog)
        self.avatar = QLabel()
        self.avatar.setObjectName("avatar")
        self.avatar.setPixmap(interface_icon("user").pixmap(QSize(22, 22), self.devicePixelRatioF()))
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.avatar.setFixedSize(38, 38)
        self.avatar.setAccessibleName("Usuario")
        self.sidebar = QWidget()
        self.sidebar.setObjectName("sidebar")
        self.brand = QLabel("MuleHub")
        self.brand.setObjectName("brand")
        self.brand.setAccessibleName("MuleHub")
        navigation_layout = QVBoxLayout(self.sidebar)
        navigation_layout.setContentsMargins(10, 16, 10, 12)
        navigation_layout.setSpacing(8)
        navigation_layout.addWidget(self.brand)
        navigation_layout.addSpacing(15)
        self.navigation = QButtonGroup(self)
        self.nav_buttons = {}
        self.nav_labels = {}
        entries = (
            ("Descubrir", "", "explore"),
            ("Películas", "movie", "movie"),
            ("Series", "tv", "tv"),
            ("Biblioteca", "library", "library"),
            ("Solicitudes", "queue", "queue"),
            ("Ajustes", "settings", "settings"),
        )
        for label, kind, icon in entries:
            button = QPushButton(label)
            button.setObjectName("nav")
            button.setIcon(interface_icon(icon))
            button.setIconSize(QSize(21, 21))
            button.setAccessibleName(label)
            button.setToolTip(label)
            self.nav_labels[kind] = label
            self.nav_buttons[kind] = button
            if kind == "settings":
                button.clicked.connect(self.show_options)
            else:
                button.setCheckable(True)
                self.navigation.addButton(button)
                if kind == "queue":
                    button.clicked.connect(self.show_queue)
                elif kind == "library":
                    button.clicked.connect(self.show_library)
                else:
                    button.clicked.connect(lambda _checked, tab=kind: self.load_catalog(tab))
            navigation_layout.addWidget(button)
        navigation_layout.addStretch()
        self.nav_buttons[""].setChecked(True)
        query_layout = QHBoxLayout()
        query_layout.addWidget(self.query, 1)
        query_layout.addWidget(search_button)
        query_layout.addSpacing(4)
        query_layout.addWidget(self.avatar)

        self.pages = QStackedWidget()
        self.catalog_page = QScrollArea()
        self.catalog_page.setObjectName("catalogScroll")
        self.catalog_page.setWidgetResizable(True)
        self.catalog_page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.catalog_content = QWidget()
        self.catalog_page.setWidget(self.catalog_content)
        self.shelf_layout = QVBoxLayout(self.catalog_content)
        self.shelf_layout.setContentsMargins(0, 0, 10, 0)
        self.shelf_layout.setSpacing(22)
        self.shelf_layout.addStretch()
        self.pages.addWidget(self.catalog_page)

        self.search_page = QWidget()
        search_layout = QVBoxLayout(self.search_page)
        search_layout.setContentsMargins(0, 0, 0, 0)
        heading = QLabel("Resultados de búsqueda")
        heading.setObjectName("sectionTitle")
        self.results = self.make_card_view("Resultados de búsqueda")
        search_layout.addWidget(heading)
        search_layout.addWidget(self.results, 1)
        self.pages.addWidget(self.search_page)
        self.return_page = self.catalog_page

        self.queue_page = QWidget()
        queue_layout = QVBoxLayout(self.queue_page)
        queue_layout.setContentsMargins(0, 0, 0, 0)
        queue_header = QHBoxLayout()
        queue_heading = QLabel("Solicitudes")
        queue_heading.setObjectName("sectionTitle")
        refresh = QPushButton("Actualizar")
        refresh.clicked.connect(self.show_queue)
        queue_header.addWidget(queue_heading, 1)
        queue_header.addWidget(refresh)
        self.queue_list = QListWidget()
        self.queue_list.setAccessibleName("Cola de descargas de aMule")
        self.queue_list.setWordWrap(True)
        queue_layout.addLayout(queue_header)
        self.organization_status = QLabel()
        self.organization_status.setTextFormat(Qt.TextFormat.PlainText)
        self.organization_status.setWordWrap(True)
        self.organization_status.setObjectName("muted")
        queue_layout.addWidget(self.organization_status)
        self.automatic_heading = QLabel("Búsquedas en segundo plano")
        self.automatic_heading.setObjectName("muted")
        self.automatic_list = QListWidget()
        self.automatic_list.setAccessibleName("Solicitudes automáticas")
        self.automatic_list.setWordWrap(True)
        self.automatic_list.currentItemChanged.connect(self.update_review_button)
        self.review_button = QPushButton("Revisar resultados")
        self.review_button.setEnabled(False)
        self.review_button.clicked.connect(self.review_manual_search)
        queue_layout.addWidget(self.automatic_heading)
        queue_layout.addWidget(self.automatic_list, 1)
        queue_layout.addWidget(self.review_button, alignment=Qt.AlignmentFlag.AlignLeft)
        queue_layout.addWidget(QLabel("Cola de aMule"))
        queue_layout.addWidget(self.queue_list, 1)
        self.pages.addWidget(self.queue_page)

        self.library_page = QWidget()
        library_layout = QVBoxLayout(self.library_page)
        library_layout.setContentsMargins(0, 0, 0, 0)
        library_header = QHBoxLayout()
        library_heading = QLabel("Biblioteca local")
        library_heading.setObjectName("sectionTitle")
        library_header.addWidget(library_heading, 1)
        scan = QPushButton("Escanear")
        scan.clicked.connect(self.rescan_library)
        library_header.addWidget(scan)
        configure = QPushButton("Cambiar carpetas")
        configure.clicked.connect(self.show_options)
        library_header.addWidget(configure)
        self.verify_series_button = QPushButton("Comprobar serie")
        self.verify_series_button.setToolTip("Consultar en TMDB el título de la serie seleccionada")
        self.verify_series_button.clicked.connect(self.verify_library_series)
        self.verify_series_button.setEnabled(False)
        self.library_path = QLabel()
        self.library_path.setObjectName("muted")
        self.library_path.setTextFormat(Qt.TextFormat.PlainText)
        self.library_path.setWordWrap(True)
        self.library_tree = QTreeWidget()
        self.library_tree.setHeaderHidden(True)
        self.library_tree.setUniformRowHeights(True)
        self.library_tree.setAccessibleName("Películas y series de la biblioteca")
        self.library_tree.currentItemChanged.connect(self.update_verify_button)
        library_layout.addLayout(library_header)
        library_layout.addWidget(self.library_path)
        library_layout.addWidget(self.verify_series_button, alignment=Qt.AlignmentFlag.AlignLeft)
        library_layout.addWidget(self.library_tree, 1)
        self.pages.addWidget(self.library_page)

        self.cast_view = self.make_card_view("Reparto", horizontal=True, interactive=False)
        self.cast_view.setIconSize(QSize(104, 104))
        self.cast_view.setGridSize(QSize(140, 157))
        self.cast_view.setFixedHeight(161)
        self.recommendations = self.make_card_view("Recomendaciones", horizontal=True)
        self.cast_section = self.carousel("Reparto", self.cast_view)
        self.recommendations_section = self.carousel("Recomendaciones", self.recommendations)
        self.movie_page = MediaPage(
            self.back_to_catalog, lambda: self.find_download(),
            (self.cast_section, self.recommendations_section),
        )
        self.series_page = SeriesPage(
            self.back_to_catalog, self.load_episodes, self.find_download, self.queue_artwork,
            lambda: self.add_automatic_request(scope="series"),
            lambda season: self.add_automatic_request(scope="season", season=season),
        )
        self.series_page.set_automatic(self.preferences.auto_download)
        self.pages.addWidget(self.movie_page)
        self.pages.addWidget(self.series_page)

        hint = "Busca un título para empezar." if self.preferences.catalog_token else "Configura tu token de TMDB en Ajustes."
        self.status = QLabel(warning or hint)
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        credits = QPushButton("Créditos")
        credits.clicked.connect(self.show_credits)
        footer = QHBoxLayout()
        attribution = QLabel("This product uses the TMDB API but is not endorsed or certified by TMDB.")
        attribution.setObjectName("attribution")
        attribution.setWordWrap(True)
        footer.addWidget(attribution, 1)
        footer.addWidget(credits)
        self.controls = QWidget()
        controls_layout = QHBoxLayout(self.controls)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.setSpacing(0)
        controls_layout.addWidget(self.sidebar)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(16, 14, 16, 10)
        content_layout.setSpacing(14)
        content_layout.addLayout(query_layout)
        content_layout.addWidget(self.pages, 1)
        content_layout.addWidget(self.status)
        content_layout.addLayout(footer)
        controls_layout.addWidget(content, 1)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.controls)
        self.update_layout()
        if self.preferences.library_locations:
            self.scan_local_library()
        self.organizer_timer.start()
        self.automatic_timer.start()
        if self.preferences.catalog_token:
            QTimer.singleShot(0, lambda: self.load_catalog(""))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "series_page"):
            self.update_layout()

    def update_layout(self):
        sidebar_compact = self.width() < 820
        if sidebar_compact != self.compact_navigation:
            self.compact_navigation = sidebar_compact
            self.sidebar.setFixedWidth(60 if sidebar_compact else 174)
            self.brand.setText("M" if sidebar_compact else "MuleHub")
            self.brand.setAlignment(Qt.AlignmentFlag.AlignCenter if sidebar_compact else Qt.AlignmentFlag.AlignLeft)
            for key, button in self.nav_buttons.items():
                button.setText("" if sidebar_compact else self.nav_labels[key])
                button.setProperty("compact", sidebar_compact)
                button.style().unpolish(button)
                button.style().polish(button)
        content_width = self.width() - self.sidebar.width()
        compact = content_width < 790
        if compact != self.compact_layout:
            self.compact_layout = compact
            self.movie_page.adapt(compact)
            self.series_page.adapt(compact)
            if self.detail_item:
                self.show_poster(self.detail_item)
        if compact:
            width = 104 if content_width < 640 else 124
        else:
            width = max(146, min(200, content_width // 14 - 18))
        if self.poster_width != width:
            self.poster_width = width
            self.size_cards(self.results)
            self.size_cards(self.recommendations)
            for view in self.shelves:
                self.size_cards(view)

    def show_options(self):
        dialog = OptionsDialog(self, self.preferences, self.store)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            token_changed = self.preferences.catalog_token != dialog.preferences.catalog_token
            library_changed = self.preferences.library_locations != dialog.preferences.library_locations
            self.preferences = dialog.preferences
            self.series_page.set_automatic(self.preferences.auto_download)
            self.next_automatic_check = 0
            if self.pages.currentWidget() == self.queue_page:
                self.render_automatic_requests()
                self.next_queue_check = 0
            self.next_organization = 0
            self.status.setText("Ajustes guardados.")
            if token_changed or not self.shelves:
                self.catalog_pages.clear()
                if token_changed:
                    self.coverage = {key: value for key, value in self.coverage.items() if value is not None}
                    self.refresh_availability()
                if self.preferences.catalog_token and self.pages.currentWidget() != self.library_page:
                    self.load_catalog(self.kind)
            if library_changed:
                self.scan_local_library()
                if self.pages.currentWidget() == self.library_page:
                    self.render_library()

    def show_library(self):
        self.kind = ""
        self.nav_buttons["library"].setChecked(True)
        self.pages.setCurrentWidget(self.library_page)
        if self.library_result is None and self.library_job is None and self.preferences.library_locations:
            self.scan_local_library()
        self.render_library()

    def scan_local_library(self):
        locations = self.preferences.library_locations
        new_locations = locations != self.library_scan_locations
        if self.library_job is not None and not self.library_job.done():
            if not new_locations:
                # El escaneo en curso pudo empezar antes de que terminara el traslado.
                self.library_refresh_pending = True
                return
            self.library_job.cancel()
        if new_locations:
            self.library_result = None
            self.inventory = LibraryInventory()
        self.library_error = ""
        self.library_scan_locations = locations
        self.library_refresh_pending = False
        self.library_job = self.library_scan_executor.submit(scan_libraries, locations) if locations else None
        if self.library_job is not None:
            self.library_timer.start()
        if new_locations:
            self.refresh_availability()

    def rescan_library(self):
        if not self.preferences.library_locations:
            self.render_library()
            return
        self.scan_local_library()
        self.request_organization()
        self.status.setText("Escaneando la biblioteca local…")

    def update_library(self):
        changed = False
        if self.library_job is not None and self.library_job.done():
            job = self.library_job
            self.library_job = None
            if self.library_refresh_pending:
                self.scan_local_library()
            else:
                try:
                    self.library_result = job.result()
                    self.inventory = LibraryInventory(self.library_result.entries)
                except (ServiceError, OSError, ValueError, RuntimeError) as error:
                    record_error("Escaneo de la biblioteca", error)
                    self.library_error = str(error) if isinstance(error, ServiceError) else describe_error(error)
                if self.pages.currentWidget() == self.library_page:
                    self.render_library()
                changed = True
        for series_id, job in list(self.coverage_jobs.items()):
            if job.done():
                del self.coverage_jobs[series_id]
                try:
                    self.coverage[series_id] = job.result()
                except (ServiceError, KeyError, TypeError, ValueError):
                    self.coverage[series_id] = None
                changed = True
        if changed:
            self.refresh_availability()
        if not (self.library_job or self.coverage_jobs):
            self.library_timer.stop()

    def render_library(self):
        self.library_tree.clear()
        self.library_nodes.clear()
        locations = self.preferences.library_locations
        labels = {"movie": "Películas", "tv": "Series", "": "Biblioteca anterior"}
        self.library_path.setText("\n".join(f"{labels[kind]} · {path}" for path, kind in locations))
        if not locations:
            self.status.setText("Elige las carpetas de películas y series en Ajustes.")
        elif self.library_job is not None:
            self.status.setText("Escaneando la biblioteca local…")
        elif self.library_error:
            self.status.setText(self.library_error)
        elif self.library_result is not None:
            self.show_library_scan(self.library_result)

    def show_library_scan(self, result):
        groups = {
            "movie": QTreeWidgetItem(["Películas"]),
            "tv": QTreeWidgetItem(["Series"]),
            "unknown": QTreeWidgetItem(["Por revisar"]),
        }
        shows = {}
        seasons = {}
        counts = dict.fromkeys(groups, 0)
        for entry in result.entries:
            counts[entry.kind] += 1
            parent = groups[entry.kind]
            label = f"{entry.title} ({entry.year})" if entry.year else entry.title
            if entry.kind == "movie":
                label += " · Descargada"
            if entry.kind == "tv":
                key = normalize(entry.title), entry.year
                if key not in shows:
                    shows[key] = QTreeWidgetItem(parent, [label])
                    self.library_nodes[key] = shows[key], label
                    shows[key].setData(0, Qt.ItemDataRole.UserRole, (entry.title, entry.year))
                season_key = key, entry.season
                if season_key not in seasons:
                    season_name = f"Temporada {entry.season}" if entry.season else "Especiales"
                    seasons[season_key] = QTreeWidgetItem(shows[key], [season_name])
                parent = seasons[season_key]
                label = f"E{entry.episode:02} · {entry.path.name}"
            leaf = QTreeWidgetItem(parent, [label])
            leaf.setToolTip(0, escape(str(entry.path)))
        for kind, group in groups.items():
            if counts[kind]:
                group.setText(0, f"{group.text(0)} ({counts[kind]})" if kind != "tv" else f"Series ({len(shows)})")
                self.library_tree.addTopLevelItem(group)
                group.setExpanded(True)
        summary = (
            f"{counts['movie']} archivos de película · {len(shows)} series · "
            f"{counts['tv']} episodios · {counts['unknown']} por revisar."
        )
        self.status.setText(f"{summary} Carpetas inaccesibles: {result.unreadable}." if result.unreadable else summary)
        self.update_library_markers()

    def update_verify_button(self):
        item = self.library_tree.currentItem()
        self.verify_series_button.setEnabled(bool(item and item.data(0, Qt.ItemDataRole.UserRole)))

    def verify_library_series(self):
        item = self.library_tree.currentItem()
        selected = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        token = self.preferences.catalog_token
        if not token:
            self.status.setText("Configura el token de lectura de TMDB en Ajustes.")
            return
        if selected:
            name, release_year = selected
            key = normalize(name), release_year
            known_id = self.library_series.get(key)
            if known_id in self.coverage_jobs:
                self.status.setText("La serie ya se está comprobando.")
                return

            def verify():
                catalog = Catalog(token)
                series_id = known_id or resolve_library_series(catalog, name, release_year)
                return series_id, published_episodes(catalog, series_id)

            def show_verified(response):
                series_id, expected = response
                self.library_series[key] = series_id
                self.coverage[series_id] = expected
                self.refresh_availability()
                self.status.setText("Comprobación de episodios terminada." if expected else "TMDB no proporciona episodios emitidos suficientes.")

            self.run("Comparando los episodios con TMDB…", verify, show_verified)

    def update_library_markers(self):
        for key, (node, label) in self.library_nodes.items():
            series_id = self.library_series.get(key)
            aliases = {key} if series_id is None else {
                alias for alias, candidate in self.library_series.items() if candidate == series_id
            }
            entries = [
                entry for name, release_year in aliases for entry in self.inventory.by_title.get(("tv", name), ())
                if entry.year == release_year
            ]
            state = "Comprobando…" if series_id in self.coverage_jobs else series_status(entries, self.coverage.get(series_id))
            node.setText(0, f"{label} · {state}")

    def availability_for(self, item):
        matching = self.inventory.matching(item)
        if not matching:
            return ""
        if item["media_type"] == "movie":
            return "Descargada"
        series_id = item.get("id")
        for entry in matching:
            self.library_series[normalize(entry.title), entry.year] = series_id
        token = self.preferences.catalog_token
        if series_id and token and series_id not in self.coverage and series_id not in self.coverage_jobs:
            self.coverage_jobs[series_id] = self.library_executor.submit(published_episodes, Catalog(token), series_id)
            self.library_timer.start()
        return "Comprobando…" if series_id in self.coverage_jobs else series_status(matching, self.coverage.get(series_id))

    def refresh_availability(self):
        for view in (self.results, self.recommendations, *self.shelves):
            for index in range(view.count()):
                card = view.item(index)
                item = card.data(Qt.ItemDataRole.UserRole)
                state = self.availability_for(item)
                if card.data(AVAILABILITY_ROLE) != state:
                    card.setData(AVAILABILITY_ROLE, state)
                    card.setIcon(poster_icon(self.artwork.get(poster_path(item)), item["media_type"], state))
                    self.set_card_accessibility(card, item, state)
        if self.detail_item:
            self.mark_detail_availability(self.detail_item)
        self.update_library_markers()

    def mark_detail_availability(self, item):
        is_movie = item["media_type"] == "movie"
        page = self.movie_page if is_movie else self.series_page
        page.set_availability(self.availability_for(item))
        matching = self.inventory.matching(item)
        if is_movie:
            page.set_resolution(available_resolutions(matching))
        else:
            episodes = {}
            for entry in matching:
                episodes.setdefault((entry.season, entry.episode), []).append(entry)
            self.series_page.set_episode_resolutions({
                key: available_resolutions(entries) for key, entries in episodes.items()
            })

    def show_queue(self):
        self.kind = ""
        self.nav_buttons["queue"].setChecked(True)
        self.pages.setCurrentWidget(self.queue_page)
        self.render_automatic_requests()
        self.next_queue_check = 0
        self.update_amule_queue()

    def download_status(self, row):
        states = {
            "downloading": "Descargando", "waiting": "En espera", "hashing": "Verificando",
            "allocating": "Reservando espacio", "paused": "En pausa", "stopped": "Detenida",
            "completing": "Finalizando", "completed": "Completada", "erroneous": "Error",
            "insufficient_disk": "Espacio insuficiente",
        }
        state = states.get(row.get("status"), "Estado desconocido")
        percent = row.get("progress", {}).get("percent")
        progress = f" · {percent:.0f} %" if isinstance(percent, (int, float)) else ""
        return state + progress

    def show_downloads(self, rows):
        scroll = self.queue_list.verticalScrollBar().value()
        self.queue_list.clear()
        for row in rows:
            label = f"{row['name']}\n{self.download_status(row)}"
            item = QListWidgetItem(label)
            item.setToolTip(escape(label).replace("\n", "<br>"))
            self.queue_list.addItem(item)
        self.queue_list.verticalScrollBar().setValue(scroll)
        self.status.setText(f"Descargas en aMule: {len(rows)}." if rows else "La cola de aMule está vacía.")

    def update_requests_page(self):
        self.update_manual_searches()
        self.update_automatic_requests()
        if self.pages.currentWidget() == self.queue_page:
            self.update_amule_queue()

    def update_amule_queue(self):
        preferences = self.preferences
        if self.queue_server != preferences.mule_url:
            self.queue_rows = {}
            self.queue_list.clear()
        if self.queue_job is not None:
            if not self.queue_job.done():
                return
            job = self.queue_job
            self.queue_job = None
            self.next_queue_check = time.monotonic() + 10
            try:
                server, rows = job.result()
            except ServiceError as error:
                self.status.setText(str(error))
                return
            if server == preferences.mule_url:
                self.queue_server = server
                self.queue_rows = {row["hash"].lower(): row for row in rows}
                self.show_downloads(rows)
                self.render_automatic_requests()
                return
            self.next_queue_check = 0
        if not preferences.mule_password:
            self.status.setText("Configura la contraseña de amuleapi en Ajustes.")
            return
        if time.monotonic() >= self.next_queue_check:
            self.queue_server = preferences.mule_url
            self.queue_job = self.queue_executor.submit(
                lambda: (preferences.mule_url, Mule(preferences.mule_url, preferences.mule_password).downloads()),
            )

    def render_automatic_requests(self):
        labels = {
            "pending": "Pendiente", "working": "Buscando", "queued": "Enviada a aMule",
            "expanded": "Episodios preparados", "missing": "Sin resultados", "error": "Error",
            "local": "Ya descargada",
        }
        try:
            requests = self.automatic.rows(self.preferences.mule_url)
            moved = self.organizer.moved_files(self.preferences.mule_url) if requests else set()
        except (sqlite3.Error, OSError) as error:
            record_error("Lectura de solicitudes automáticas", error)
            self.automatic_heading.setText(describe_error(error))
            return
        heading = "Búsquedas en segundo plano"
        if not self.preferences.auto_download and any(row["state"] in {"pending", "working"} for row in requests):
            heading += " · En pausa en Ajustes"
        self.automatic_heading.setText(heading)
        active = self.queue_rows if self.queue_server == self.preferences.mule_url else {}
        signature = tuple(
            (
                row["id"], row["state"], row["note"], row["hash"] in moved,
                self.download_status(active[row["hash"]]) if row["hash"] in active else "",
            )
            for row in requests
        )
        manual_signature = tuple((key, entry["state"]) for key, entry in self.manual_requests.items())
        signature = self.preferences.mule_url, signature, manual_signature
        if signature == self.automatic_rows_rendered:
            return
        self.automatic_rows_rendered = signature
        selected = self.automatic_list.currentItem()
        selected_key = selected.data(Qt.ItemDataRole.UserRole) if selected else None
        scroll = self.automatic_list.verticalScrollBar().value()
        self.automatic_list.clear()
        if not requests and not self.manual_requests:
            self.automatic_list.addItem("Todavía no hay búsquedas.")
        for key, entry in reversed(self.manual_requests.items()):
            item = QListWidgetItem(f"{entry['name']}\n{entry['state']}")
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.automatic_list.addItem(item)
            if selected_key == key:
                self.automatic_list.setCurrentItem(item)
        for request in requests:
            item = json.loads(request["item"])
            name = title(item)
            if request["scope"] == "series":
                name += " · Serie completa"
            elif request["scope"] == "season":
                name += f" · Temporada {request['season']}"
            elif request["episode"] >= 0:
                name += f" · S{request['season']:02}E{request['episode']:02}"
            state = labels[request["state"]]
            if request["hash"] in moved:
                state = "En la biblioteca"
            elif request["hash"] in active and request["state"] == "queued":
                state = self.download_status(active[request["hash"]])
            if request["state"] == "working" and request["scope"] != "item":
                state = "Consultando episodios en TMDB"
            note = f" · {request['note']}" if request["note"] else ""
            self.automatic_list.addItem(f"{name}\n{state}{note}")
        self.automatic_list.verticalScrollBar().setValue(scroll)

    def selected_manual_search(self):
        item = self.automatic_list.currentItem()
        key = item.data(Qt.ItemDataRole.UserRole) if item else None
        return key, self.manual_requests.get(key)

    def update_review_button(self):
        _, entry = self.selected_manual_search()
        self.review_button.setEnabled(bool(entry and entry.get("result")))

    def review_manual_search(self):
        key, entry = self.selected_manual_search()
        if entry and entry.get("result"):
            self.confirm_download(entry["result"], request_key=key)

    def update_manual_searches(self):
        changed = False
        for entry in self.manual_requests.values():
            future = entry.get("future")
            if future is None or not future.done():
                continue
            entry["future"] = None
            changed = True
            try:
                result = future.result()
            except (ServiceError, OSError, KeyError, TypeError, ValueError) as error:
                record_error("Búsqueda manual en aMule", error)
                entry["state"] = str(error) if isinstance(error, ServiceError) else "No se pudo completar la búsqueda."
            else:
                if result[1]:
                    entry["result"] = result
                    entry["state"] = f"{len(result[1])} resultados · Listos para revisar"
                else:
                    entry["state"] = "Sin coincidencias"
        if changed and self.pages.currentWidget() == self.queue_page:
            self.render_automatic_requests()

    def add_automatic_request(self, episode=None, *, scope="item", season=None):
        item = self.detail_item
        preferences = self.preferences
        if not preferences.auto_download or item is None:
            return
        if not preferences.mule_password or (scope != "item" and not preferences.catalog_token):
            self.status.setText("Configura las credenciales de aMule y TMDB en Ajustes.")
            return
        try:
            added = self.automatic.add(preferences.mule_url, item, episode, scope=scope, season=season)
        except (OSError, sqlite3.Error) as error:
            record_error("Guardar solicitud automática", error)
            self.status.setText(describe_error(error))
            return
        self.status.setText("Solicitud registrada. Puedes seguirla en Solicitudes." if added else "La solicitud ya está registrada.")
        self.next_automatic_check = 0
        self.update_automatic_requests()

    def update_automatic_requests(self):
        if self.automatic_job is not None:
            if not self.automatic_job.done():
                if self.pages.currentWidget() == self.queue_page:
                    self.render_automatic_requests()
                return
            job = self.automatic_job
            self.automatic_job = None
            try:
                processed = job.result()
            except (OSError, sqlite3.Error) as error:
                record_error("Cola de búsquedas automáticas", error)
                self.automatic_heading.setText(describe_error(error))
                processed = False
            self.next_automatic_check = 0 if processed else time.monotonic() + 5
            if self.pages.currentWidget() == self.queue_page:
                self.render_automatic_requests()
        preferences = self.preferences
        if (preferences.auto_download and preferences.mule_password and self.automatic.database.is_file()
                and self.library_job is None
                and time.monotonic() >= self.next_automatic_check):
            self.automatic_job = self.automatic_executor.submit(
                self.automatic.next_job, preferences, self.inventory,
            )

    def show_credits(self):
        dialog = QMessageBox(self)
        dialog.setWindowTitle(f"Créditos de MuleHub {VERSION}")
        dialog.setText("Datos e imágenes de The Movie Database (TMDB).")
        dialog.setInformativeText("This product uses the TMDB API but is not endorsed or certified by TMDB.")
        logo = QPixmap(str(Path(__file__).with_name("tmdb.svg")))
        if not logo.isNull():
            dialog.setIconPixmap(logo.scaledToWidth(100, Qt.TransformationMode.SmoothTransformation))
        dialog.exec()

    def run(self, message, work, callback):
        if self.timer.isActive():
            return
        self.controls.setEnabled(False)
        self.operation = message.rstrip("…")
        self.status.setText(message)
        self.callback = callback
        self.future = self.executor.submit(work)
        self.timer.start()

    def finish_work(self):
        if not self.future.done():
            return
        self.timer.stop()
        self.controls.setEnabled(True)
        self.status.clear()
        try:
            self.callback(self.future.result())
        except ServiceError as error:
            self.status.setText(str(error))
        except (OSError, sqlite3.Error) as error:
            record_error(self.operation, error)
            self.status.setText(f"{self.operation}. {describe_error(error)}")
        except (KeyError, TypeError, ValueError, AttributeError):
            self.status.setText("La respuesta del servicio no tiene el formato esperado.")

    def search_catalog(self):
        query = self.query.text().strip()
        token = self.preferences.catalog_token
        if not token:
            self.status.setText("Configura el token de lectura de TMDB en Ajustes.")
            return
        if query:
            self.run(
                "Buscando en TMDB…",
                lambda: Catalog(token).search(query),
                self.show_results,
            )
        else:
            self.load_catalog(self.kind)

    def load_catalog(self, kind):
        token = self.preferences.catalog_token
        self.kind = kind
        self.nav_buttons[kind].setChecked(True)
        self.query.clear()
        if not token:
            self.status.setText("Configura el token de lectura de TMDB en Ajustes.")
            return
        if kind in self.catalog_pages:
            self.render_shelves(self.catalog_pages[kind])
        else:
            self.run(
                "Cargando catálogo de TMDB…",
                lambda: Catalog(token).shelves(kind),
                lambda shelves: self.show_catalog(kind, shelves),
            )

    def show_catalog(self, kind, shelves):
        self.catalog_pages[kind] = shelves
        self.render_shelves(shelves)

    def make_card_view(self, label, horizontal=False, interactive=True):
        view = CarouselView() if horizontal else QListWidget()
        view.setViewMode(QListView.ViewMode.IconMode)
        view.setResizeMode(QListView.ResizeMode.Adjust)
        view.setMovement(QListView.Movement.Static)
        view.setWordWrap(True)
        view.setAccessibleName(label)
        if interactive:
            view.itemClicked.connect(self.show_title)
            view.itemActivated.connect(self.show_title)
        view.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        if horizontal:
            view.setFlow(QListView.Flow.LeftToRight)
            view.setWrapping(False)
            view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            view.setHorizontalScrollMode(QListView.ScrollMode.ScrollPerPixel)
            view.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.size_cards(view)
        return view

    def size_cards(self, view):
        width = self.poster_width
        height = width * 3 // 2
        view.setIconSize(QSize(width, height))
        view.setGridSize(QSize(width + 18, height + 49))
        if not view.isWrapping():
            view.setFixedHeight(view.gridSize().height() + 4)

    def render_shelves(self, shelves):
        self.status.clear()
        while self.shelf_layout.count():
            old = self.shelf_layout.takeAt(0)
            if old.widget():
                old.widget().hide()
                old.widget().deleteLater()
        self.shelves.clear()
        for label, items in shelves:
            if not items:
                continue
            view = self.make_card_view(label, horizontal=True)
            self.fill_cards(view, items)
            self.shelves.append(view)
            self.shelf_layout.addWidget(self.carousel(label, view))
        self.shelf_layout.addStretch()
        self.catalog_page.verticalScrollBar().setValue(0)
        self.pages.setCurrentWidget(self.catalog_page)
        if not self.shelves:
            self.status.setText("No hay títulos disponibles en el catálogo.")

    def carousel(self, label, view):
        shelf = QWidget()
        layout = QVBoxLayout(shelf)
        layout.setContentsMargins(0, 0, 0, 0)
        heading = QLabel(label)
        heading.setObjectName("sectionTitle")
        header = QHBoxLayout()
        header.addWidget(heading, 1)
        for symbol, direction, action in (("‹", -1, "Anterior"), ("›", 1, "Siguiente")):
            button = QPushButton(symbol)
            button.setObjectName("carouselArrow")
            button.setAccessibleName(f"{action} en {label}")
            button.clicked.connect(lambda _checked, step=direction: self.scroll_shelf(view, step))
            header.addWidget(button)
            scroll = view.horizontalScrollBar()

            def update_arrow(*_args, bar=scroll, control=button, step=direction):
                edge = bar.minimum() if step < 0 else bar.maximum()
                control.setEnabled(bar.value() != edge)

            scroll.rangeChanged.connect(update_arrow)
            scroll.valueChanged.connect(update_arrow)
            update_arrow()
        layout.addLayout(header)
        layout.addWidget(view)
        return shelf

    def scroll_shelf(self, view, step):
        bar = view.horizontalScrollBar()
        width = view.gridSize().width()
        amount = max(1, view.viewport().width() // width - 1) * width
        bar.setValue(bar.value() + step * amount)

    def show_results(self, items):
        if self.kind:
            items = [item for item in items if item["media_type"] == self.kind]
        self.results.clear()
        self.fill_cards(self.results, items)
        self.nav_buttons[self.kind].setChecked(True)
        self.pages.setCurrentWidget(self.search_page)
        self.status.setText(f"Resultados: {len(items)}." if items else "No hay títulos que coincidan.")

    def fill_cards(self, view, items):
        placeholders = {kind: poster_icon(None, kind) for kind in ("movie", "tv")}
        for item in items:
            path = poster_path(item)
            media_type = item["media_type"]
            label = f"{title(item)}\n{year(item) or 'Sin año'}"
            image = self.artwork.get(path)
            state = self.availability_for(item)
            icon = poster_icon(image, media_type, state) if image or state else placeholders[media_type]
            card = QListWidgetItem(icon, label)
            card.setData(Qt.ItemDataRole.UserRole, item)
            card.setData(AVAILABILITY_ROLE, state)
            self.set_card_accessibility(card, item, state)
            view.addItem(card)
            self.queue_artwork(path)

    def set_card_accessibility(self, card, item, state):
        kind = "Película" if item["media_type"] == "movie" else "Serie"
        tooltip = f"{card.text()} · {kind}"
        if state:
            tooltip += f" · {state}"
        card.setData(Qt.ItemDataRole.AccessibleTextRole, tooltip.replace("\n", " · "))
        card.setToolTip(escape(tooltip).replace("\n", "<br>"))

    def queue_artwork(self, path):
        if path and path not in self.artwork and path not in self.artwork_jobs:
            self.artwork_jobs[path] = self.artwork_executor.submit(
                request, "https://image.tmdb.org/t/p/w185" + path, binary=True,
            )
            self.artwork_timer.start()
        return self.artwork.get(path)

    def update_artwork(self):
        updated = set()
        for path, future in list(self.artwork_jobs.items()):
            if not future.done():
                continue
            del self.artwork_jobs[path]
            image = QPixmap()
            try:
                if image.loadFromData(future.result()):
                    self.artwork[path] = image
                    updated.add(path)
            except ServiceError:
                continue
        for view in (self.results, self.recommendations, *self.shelves):
            for row in range(view.count()):
                card = view.item(row)
                item = card.data(Qt.ItemDataRole.UserRole)
                path = poster_path(item)
                if path in updated:
                    card.setIcon(poster_icon(self.artwork[path], item["media_type"], card.data(AVAILABILITY_ROLE)))
        for row in range(self.cast_view.count()):
            card = self.cast_view.item(row)
            path = card.data(Qt.ItemDataRole.UserRole)
            if path in updated:
                card.setIcon(portrait_icon(self.artwork[path]))
        self.series_page.update_stills(updated, self.artwork)
        if self.detail_item and poster_path(self.detail_item) in updated:
            self.show_poster(self.detail_item)
        while len(self.artwork) > 100:
            self.artwork.pop(next(iter(self.artwork)))
        if not self.artwork_jobs:
            self.artwork_timer.stop()

    def show_poster(self, item):
        page = self.movie_page if item["media_type"] == "movie" else self.series_page
        page.set_poster(self.queue_artwork(poster_path(item)))

    def back_to_catalog(self):
        self.pages.setCurrentWidget(self.return_page)
        self.status.clear()

    def show_title(self, card):
        if self.timer.isActive():
            return
        current_page = self.pages.currentWidget()
        if current_page not in (self.series_page, self.movie_page):
            self.return_page = current_page
        self.status.clear()
        item = card.data(Qt.ItemDataRole.UserRole)
        page = self.movie_page if item["media_type"] == "movie" else self.series_page
        if current_page == page and self.detail_item["id"] == item["id"]:
            return
        self.detail_item = item
        self.open_detail(item, page)

    def open_detail(self, item, page):
        page.set_backdrop(b"")
        page.show_media(item)
        self.mark_detail_availability(item)
        self.show_poster(item)
        movie = item["media_type"] == "movie"
        if movie:
            self.cast_view.clear()
            self.recommendations.clear()
            self.cast_section.hide()
            self.recommendations_section.hide()
        else:
            self.series_page.reset_seasons()
        self.pages.setCurrentWidget(page)
        page.verticalScrollBar().setValue(0)
        token = self.preferences.catalog_token

        def load():
            details = Catalog(token).get(
                f"{item['media_type']}/{item['id']}",
                append_to_response="credits,recommendations,videos" if movie else "videos",
            )
            path = image_path(details.get("backdrop_path") or item.get("backdrop_path"))
            backdrop = b""
            if path:
                try:
                    backdrop = request("https://image.tmdb.org/t/p/w1280" + path, binary=True)
                except ServiceError:
                    pass
            return {**item, **details}, backdrop

        self.run("Cargando ficha de TMDB…", load, lambda result: self.show_detail(result, page))

    def show_detail(self, result, page):
        item, backdrop = result
        self.detail_item = item
        page.show_media(item)
        self.mark_detail_availability(item)
        page.set_backdrop(backdrop)
        self.show_poster(item)
        if page == self.series_page:
            self.series_page.show_seasons(item.get("seasons", []))
            return
        cast = item.get("credits", {}).get("cast", [])[:18]
        for person in cast:
            path = image_path(person.get("profile_path"))
            label = "\n".join(filter(None, (person["name"], person.get("character"))))
            card = QListWidgetItem(portrait_icon(self.artwork.get(path)), label)
            card.setData(Qt.ItemDataRole.UserRole, path)
            card.setToolTip(escape(label).replace("\n", "<br>"))
            self.cast_view.addItem(card)
            self.queue_artwork(path)
        recommendations = [
            {**candidate, "media_type": "movie"}
            for candidate in item.get("recommendations", {}).get("results", [])
            if candidate["id"] != item["id"]
        ]
        self.fill_cards(self.recommendations, recommendations)
        self.cast_section.setVisible(bool(cast))
        self.recommendations_section.setVisible(bool(recommendations))

    def load_episodes(self, season):
        series_id = self.detail_item["id"]
        token = self.preferences.catalog_token
        self.run(
            "Cargando episodios…",
            lambda: Catalog(token).get(f"tv/{series_id}/season/{season}")["episodes"],
            lambda episodes: self.series_page.show_episodes(season, episodes),
        )

    def find_download(self, episode=None):
        item = self.detail_item
        if item is None or (item["media_type"] == "tv" and episode is None):
            return
        preferences = self.preferences
        if preferences.auto_download:
            self.add_automatic_request(episode)
            return
        if not preferences.mule_password:
            self.status.setText("Configura la contraseña de amuleapi en Ajustes.")
            return

        def find():
            mule = Mule(preferences.mule_url, preferences.mule_password)
            marker = f"S{episode[0]:02}E{episode[1]:02}" if episode else year(item)
            ranked = mule.find_media(
                item, episode, preferences.network, preferences.language, preferences.resolution,
            )
            return mule, ranked, marker, item, episode

        marker = f"S{episode[0]:02}E{episode[1]:02}" if episode else ""
        key = f"{preferences.mule_url}|{item['media_type']}|{item['id']}|{marker}"
        previous = self.manual_requests.get(key)
        if previous and (previous.get("future") or previous.get("result")):
            self.status.setText("La búsqueda ya está en Solicitudes.")
            return
        name = f"{title(item)} · {marker}" if marker else title(item)
        self.manual_requests[key] = {"name": name, "state": "Buscando en aMule…", "future": self.manual_executor.submit(find)}
        self.status.setText("Búsqueda en segundo plano. Puedes seguirla en Solicitudes.")

    def confirm_download(self, result, request_key=None):
        mule, rows, marker, item, episode = result
        if not rows:
            self.status.setText(f"No hay archivos que coincidan con la ficha {marker}.".strip())
            return
        dialog = QMessageBox(self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setWindowTitle("Descargar con aMule")
        dialog.setText("Selecciona un archivo. El recomendado aparece primero.")
        choices = QComboBox(dialog)
        for row in rows[:5]:
            sources = row["sources"]
            size = row["size_bytes"] / 1024**2
            choices.addItem(
                f"{row['name']} · {size:.0f} MiB · {sources['complete']}/{sources['total']} fuentes completas",
                row,
            )
        dialog.layout().addWidget(choices, dialog.layout().rowCount(), 0, 1, -1)
        dialog.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        dialog.button(QMessageBox.StandardButton.Ok).setText("Añadir a aMule")
        if dialog.exec() == QMessageBox.StandardButton.Ok:
            self.enqueue(mule, choices.currentData(), item, episode, request_key)

    def enqueue(self, mule, row, item, episode, request_key=None):
        def finish(result):
            if request_key is not None:
                self.manual_requests[request_key].update(state="Enviada a aMule", result=None)
                self.render_automatic_requests()
            self.download_queued(result)

        self.run(
            "Enviando el archivo a aMule…",
            lambda: self.organizer.enqueue(mule, row, item, episode),
            finish,
        )

    def download_queued(self, _result):
        self.status.setText("aMule aceptó el archivo en la cola de descargas.")
        self.request_organization()

    def request_organization(self):
        self.organization_requested = True
        self.update_organization()

    def update_organization(self):
        if self.organizer_job is not None:
            if not self.organizer_job.done():
                return
            job = self.organizer_job
            self.organizer_job = None
            self.next_organization = 0 if self.organization_requested else time.monotonic() + 15
            try:
                moved, problems = job.result()
            except (ServiceError, OSError, sqlite3.Error, KeyError, TypeError, ValueError) as error:
                record_error("Organización automática", error)
                detail = str(error) if isinstance(error, ServiceError) else describe_error(error)
                self.organization_status.setText(f"Organización automática. {detail}")
                return
            if moved:
                self.scan_local_library()
                if self.pages.currentWidget() == self.library_page:
                    self.status.setText("Traslado completo. Actualizando la biblioteca…")
                self.organization_status.setText(f"Trasladados a la biblioteca: {', '.join(moved)}")
            if problems:
                self.organization_status.setText("\n".join(problems))
            return
        if self.organization_requested or time.monotonic() >= self.next_organization:
            self.organization_requested = False
            self.organizer_job = self.organizer_executor.submit(self.organizer.organize, self.preferences)

    def closeEvent(self, event):
        if self.timer.isActive():
            self.status.setText("Espera a que termine la operación para cerrar MuleHub.")
            event.ignore()
            return
        self.executor.shutdown(wait=False)
        self.artwork_timer.stop()
        self.artwork_executor.shutdown(wait=False, cancel_futures=True)
        self.library_timer.stop()
        self.library_executor.shutdown(wait=False, cancel_futures=True)
        self.library_scan_executor.shutdown(wait=False, cancel_futures=True)
        self.organizer_timer.stop()
        self.organizer_executor.shutdown(wait=False, cancel_futures=True)
        self.automatic_timer.stop()
        self.automatic_executor.shutdown(wait=False, cancel_futures=True)
        self.manual_executor.shutdown(wait=False, cancel_futures=True)
        self.queue_executor.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)


if __name__ == "__main__":
    application = QApplication(sys.argv)
    application.setApplicationVersion(VERSION)
    window = Window()
    window.show()
    sys.exit(application.exec())
