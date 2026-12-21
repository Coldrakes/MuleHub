import json
import signal
import sys
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from html import escape
from pathlib import Path
from threading import Event, Thread

from PySide6.QtCore import QDate, QEasingCurve, QLoggingCategory, QPoint, QPropertyAnimation, QRectF, QSize, QStandardPaths, QTimer, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QButtonGroup, QComboBox, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListView, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QStyledItemDelegate,
    QSizePolicy, QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from automatic_requests import AutomaticRequests
from diagnostics import configure_diagnostics, describe_error, record_error
from discover_motion import DiscoverMotion, LOADING_ROLE
from discover_view import DiscoverView
from library import (
    LibraryInventory, LibraryScan, available_resolutions, identify, load_library_index, published_episodes,
    resolve_library_series, save_library_index, series_status,
)
from library_metadata import fetch_details, fetch_image, filter_library_titles, load_local_metadata, main_cast, read_local_image
from media_detail import CinemaPage, SeriesPage, image_path, portrait_icon
from movie_player import MoviePlayer
from organizer import Organizer
from preferences import OptionsPage, PreferenceStore
from requests_view import TransferTable, compact_table, table_item
from series_collections import known_series_collection, load_franchise, load_franchise_parts
from services import Catalog, Mule, ServiceError, normalize, request, title, titles, year
from updates import RELEASES_URL, check_for_update
from version import VERSION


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
            painter.setBrush(QColor("#143d31" if availability in {"Completa", "Disponible"} else "#46351d"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(ribbon, 5, 5)
            painter.setPen(QColor("#d4f7e6" if availability in {"Completa", "Disponible"} else "#fff0ce"))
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


class PageLoadingOverlay(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.started = 0.0
        self.frames = QTimer(self, interval=16)
        self.frames.timeout.connect(self.update)
        self.setAccessibleName("Cargando página")
        self.hide()

    def start(self):
        self.started = time.monotonic()
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self.frames.start()

    def stop(self):
        self.frames.stop()
        self.hide()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor("#090c12"))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            center = self.rect().center()
            ring = QRectF(center.x() - 13, center.y() - 26, 26, 26)
            painter.setPen(QPen(QColor("#263449"), 3))
            painter.drawEllipse(ring)
            pen = QPen(QColor("#60a5fa"), 3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            angle = int((time.monotonic() - self.started) * 360) % 360
            painter.drawArc(ring, -angle * 16, -100 * 16)
            painter.setPen(QColor("#cbd5e1"))
            painter.drawText(0, center.y() + 8, self.width(), 24, Qt.AlignmentFlag.AlignCenter, "Cargando…")


class PageStack(QStackedWidget):
    def __init__(self):
        super().__init__()
        self.overlay = PageLoadingOverlay(self)
        self.waiting = False
        self.reveal = QTimer(self, singleShot=True, interval=145)
        self.reveal.timeout.connect(self.overlay.stop)
        self.currentChanged.connect(self.cover_transition)

    def cover_transition(self):
        self.overlay.start()
        if not self.waiting:
            self.reveal.start()

    def set_waiting(self, waiting):
        self.waiting = waiting
        if waiting:
            self.reveal.stop()
            self.cover_transition()
        else:
            self.reveal.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.overlay.setGeometry(self.rect())


class CarouselView(QListWidget):
    def wheelEvent(self, event):
        event.ignore()


class CastView(CarouselView):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.objectName() == "detailCast":
            height = max(166, self.viewport().height() - 59)
            width = round(height * 132 / 166)
            self.setIconSize(QSize(width, height))
            self.setGridSize(QSize(width + 22, height + 59))




class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MuleHub")
        self.resize(1240, 800)
        self.setMinimumSize(480, 440)
        self.setStyleSheet(Path(__file__).with_name("catalog.qss").read_text(encoding="utf-8"))
        self.stop_event = Event()
        self.workers_stopped = Event()
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.artwork_executor = ThreadPoolExecutor(max_workers=4)
        self.library_executor = ThreadPoolExecutor(max_workers=2)
        self.metadata_executor = ThreadPoolExecutor(max_workers=2)
        self.discover_executor = ThreadPoolExecutor(max_workers=4)
        self.local_metadata = {}
        self.local_records = {}
        self.local_metadata_jobs = {}
        self.local_metadata_job_ids = {}
        self.series_collections = {}
        self.series_collection_jobs = {}
        self.movie_franchises = {}
        self.movie_franchise_jobs = {}
        self.online_details = {}
        self.detail_backdrop_job = None
        self.detail_backdrops = {}
        self.episode_jobs = {}
        self.library_scan_executor = ThreadPoolExecutor(max_workers=1)
        self.library_index_executor = ThreadPoolExecutor(max_workers=1)
        self.library_index_job = None
        self.grouped_library_scan = None
        self.library_groups = {}
        self.library_identifiers = {}
        self.organizer_executor = ThreadPoolExecutor(max_workers=1)
        data = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
        data_directory = Path(data) / "MuleHub"
        self.library_index_path = data_directory / "library-index.json"
        configure_diagnostics(data_directory)
        self.organizer = Organizer(data_directory / "transfers.sqlite3", self.stop_event)
        self.automatic = AutomaticRequests(self.organizer, self.stop_event)
        self.automatic_executor = ThreadPoolExecutor(max_workers=1)
        self.manual_executor = ThreadPoolExecutor(max_workers=1)
        self.manual_requests = {}
        self.automatic_job = None
        self.next_automatic_check = 0
        self.next_blocked_check = 0
        self.automatic_rows_rendered = None
        self.queue_executor = ThreadPoolExecutor(max_workers=1)
        self.shutdown_timer = QTimer(self)
        self.shutdown_timer.setInterval(100)
        self.shutdown_timer.timeout.connect(self.finish_shutdown)
        self.queue_job = None
        self.queue_server = None
        self.queue_rows = {}
        self.shown_move = None
        self.next_queue_check = 0
        self.organizer_job = None
        self.next_organization = 0
        self.organization_requested = False
        self.inventory = LibraryInventory()
        self.library_result = None
        self.library_additions = {}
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
        self.poster_width = 180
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
        locations = self.preferences.library_locations
        if locations:
            try:
                cached_scan = load_library_index(self.library_index_path, locations)
            except (OSError, ValueError, TypeError, KeyError) as error:
                record_error("Lectura del índice de la biblioteca", error)
            else:
                if cached_scan is not None:
                    self.library_result = cached_scan
                    self.inventory = LibraryInventory(cached_scan.entries)
                    self.library_scan_locations = locations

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
        self.avatar.setFixedSize(44, 44)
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
                button.setCheckable(True)
                self.navigation.addButton(button)
                button.clicked.connect(self.show_options)
            else:
                button.setCheckable(True)
                self.navigation.addButton(button)
                if kind == "queue":
                    button.clicked.connect(self.show_queue)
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

        self.pages = PageStack()
        self.catalog_page = QScrollArea()
        self.catalog_page.setObjectName("catalogScroll")
        self.catalog_page.setWidgetResizable(True)
        self.catalog_page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.catalog_content = QWidget()
        self.catalog_content.setObjectName("discoverCanvas")
        self.catalog_page.setWidget(self.catalog_content)
        self.shelf_layout = QVBoxLayout(self.catalog_content)
        self.shelf_layout.setContentsMargins(0, 0, 10, 0)
        self.shelf_layout.setSpacing(22)
        self.shelf_layout.addStretch()
        self.pages.addWidget(self.catalog_page)

        self.search_page = QWidget()
        self.search_page.setObjectName("discoverCanvas")
        search_layout = QVBoxLayout(self.search_page)
        search_layout.setContentsMargins(0, 0, 0, 0)
        self.results_heading = QLabel("Resultados de búsqueda")
        self.results_heading.setTextFormat(Qt.TextFormat.PlainText)
        self.results_heading.setWordWrap(True)
        self.results_heading.setObjectName("sectionTitle")
        self.results = self.make_card_view("Resultados de búsqueda")
        self.results_header = QHBoxLayout()
        self.results_header.addWidget(self.results_heading, 1)
        search_layout.addLayout(self.results_header)
        search_layout.addWidget(self.results, 1)
        self.pages.addWidget(self.search_page)
        self.available_page = QWidget()
        available_layout = QVBoxLayout(self.available_page)
        available_layout.setContentsMargins(0, 0, 0, 0)
        self.available_heading = QLabel()
        self.available_heading.setObjectName("sectionTitle")
        self.library_totals = QLabel()
        self.library_totals.setObjectName("muted")
        self.available_results = self.make_card_view("Títulos disponibles")
        available_layout.addWidget(self.available_heading)
        available_layout.addWidget(self.library_totals)
        available_layout.addWidget(self.available_results, 1)
        self.pages.addWidget(self.available_page)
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
        queue_layout.addLayout(queue_header)
        self.organization_status = QLabel()
        self.organization_status.setTextFormat(Qt.TextFormat.PlainText)
        self.organization_status.setWordWrap(True)
        self.organization_status.setObjectName("muted")
        queue_layout.addWidget(self.organization_status)
        self.automatic_heading = QLabel("Peticiones de búsqueda")
        self.automatic_heading.setObjectName("muted")
        self.batch_summary = QLabel()
        self.batch_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.batch_summary.setWordWrap(True)
        self.batch_summary.hide()
        self.search_table = compact_table(("Título", "Estado", "Detalle"), "Peticiones de búsqueda")
        self.search_table.horizontalHeader().setSectionResizeMode(2, self.search_table.horizontalHeader().ResizeMode.Stretch)
        self.search_table.currentItemChanged.connect(self.update_review_button)
        self.review_button = QPushButton("Revisar resultados")
        self.review_button.setEnabled(False)
        self.review_button.clicked.connect(self.review_manual_search)
        queue_layout.addWidget(self.automatic_heading)
        queue_layout.addWidget(self.batch_summary)
        queue_layout.addWidget(self.search_table)
        queue_layout.addWidget(self.review_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.download_heading = QLabel("Descargas de aMule · Actualización cada minuto")
        self.download_heading.setObjectName("muted")
        self.download_heading.setWordWrap(True)
        download_header = QHBoxLayout()
        download_header.addWidget(self.download_heading, 1)
        self.scan_download_button = QPushButton("Escanear fichero")
        self.scan_download_button.setEnabled(False)
        self.scan_download_button.clicked.connect(self.scan_completed_download)
        download_header.addWidget(self.scan_download_button)
        queue_layout.addLayout(download_header)
        self.download_table = TransferTable()
        self.download_table.itemSelectionChanged.connect(self.update_scan_download_button)
        queue_layout.addWidget(self.download_table, 1)
        self.pages.addWidget(self.queue_page)

        self.scan_panel = QWidget(self)
        self.scan_panel.hide()
        library_layout = QVBoxLayout(self.scan_panel)
        library_layout.setContentsMargins(0, 0, 0, 0)
        library_header = QHBoxLayout()
        library_heading = QLabel("Escaneo de la biblioteca")
        library_heading.setObjectName("sectionTitle")
        library_header.addWidget(library_heading, 1)
        scan = QPushButton("Escanear")
        scan.clicked.connect(self.rescan_library)
        library_header.addWidget(scan)
        self.scan_status = QLabel()
        self.scan_status.setWordWrap(True)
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
        library_layout.addWidget(self.scan_status)
        library_layout.addWidget(self.verify_series_button, alignment=Qt.AlignmentFlag.AlignLeft)
        library_layout.addWidget(self.library_tree, 1)
        self.settings_page = OptionsPage(self, self.preferences, self.store, self.scan_panel)
        self.settings_page.saved.connect(self.apply_preferences)
        self.add_update_settings()
        self.add_credits_settings()
        self.pages.addWidget(self.settings_page)

        self.cast_view = self.make_card_view("Reparto", horizontal=True, interactive=False, view_class=CastView)
        self.cast_view.itemClicked.connect(self.find_cast_member)
        self.cast_view.itemActivated.connect(self.find_cast_member)
        self.cast_view.setObjectName("detailCast")
        self.cast_view.setIconSize(QSize(132, 166))
        self.cast_view.setGridSize(QSize(154, 225))
        self.cast_view.setMaximumHeight(16777215)
        self.cast_view.setMinimumHeight(229)
        self.cast_view.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.recommendations = self.make_card_view("Recomendaciones", horizontal=True)
        self.recommendations.setObjectName("detailRelated")
        self.cast_section = self.carousel("Reparto principal", self.cast_view)
        self.recommendations_section = self.carousel("Recomendaciones", self.recommendations)
        self.movie_page = CinemaPage(
            self.back_to_catalog, self.filter_media_catalog, download=lambda: self.find_download(),
            show_collection=self.open_collection,
        )
        self.movie_page.watch_button.clicked.connect(self.play_local_movie)
        self.series_page = SeriesPage(
            self.back_to_catalog, self.load_episodes, self.find_download, self.queue_artwork,
            lambda: self.add_automatic_request(scope="series"),
            lambda season: self.add_automatic_request(scope="season", season=season),
            self.filter_media_catalog,
            self.open_collection,
        )
        self.series_page.set_automatic(self.preferences.auto_download)
        self.series_page.episode_play_requested.connect(self.play_local_episode)
        self.pages.addWidget(self.movie_page)
        self.pages.addWidget(self.series_page)
        self.collection_context = None
        self.collection_page = QWidget()
        self.collection_page.setObjectName("discoverCanvas")
        collection_layout = QVBoxLayout(self.collection_page)
        collection_layout.setContentsMargins(0, 0, 0, 0)
        collection_back = QPushButton("‹  Volver a la ficha")
        collection_back.clicked.connect(self.back_from_collection)
        self.collection_heading = QLabel()
        self.collection_heading.setTextFormat(Qt.TextFormat.PlainText)
        self.collection_heading.setWordWrap(True)
        self.collection_heading.setObjectName("sectionTitle")
        self.collection_header = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.collection_header.addWidget(self.collection_heading, 1)
        collection_actions = QHBoxLayout()
        collection_actions.addWidget(collection_back)
        clear_collection = QPushButton("Quitar filtro")
        clear_collection.clicked.connect(lambda: self.leave_collection())
        collection_actions.addWidget(clear_collection)
        self.collection_header.addLayout(collection_actions)
        collection_layout.addLayout(self.collection_header)
        self.collection_summary = QLabel()
        self.collection_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.collection_summary.setWordWrap(True)
        collection_layout.addWidget(self.collection_summary)
        self.collection_cards = self.make_card_view("Títulos de la saga")
        self.style_discover_cards(self.collection_cards)
        self.collection_cards.verticalScrollBar().valueChanged.connect(self.queue_visible_discover_artwork)
        collection_layout.addWidget(self.collection_cards, 1)
        self.pages.addWidget(self.collection_page)

        hint = "Busca un título para empezar." if self.preferences.catalog_token else "Configura tu token de TMDB en Ajustes."
        self.status = QLabel(warning or hint)
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        self.update_notice = QPushButton("Actualización disponible")
        self.update_notice.hide()
        self.update_notice.clicked.connect(self.show_update_settings)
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
        self.discover = DiscoverView(self, interface_icon)
        self.results_header.addWidget(self.discover.clear_person)
        query_layout.insertWidget(2, self.discover.button)
        content_layout.addWidget(self.discover.selector)
        search_layout.addWidget(self.discover.more, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.catalog_page.verticalScrollBar().valueChanged.connect(self.queue_visible_discover_artwork)
        self.results.verticalScrollBar().valueChanged.connect(self.queue_visible_discover_artwork)
        self.page_body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.page_body.addWidget(self.pages, 1)
        self.page_body.addWidget(self.discover.panel)
        content_layout.addLayout(self.page_body, 1)
        self.discover.update_visibility()
        content_layout.addWidget(self.status)
        content_layout.addWidget(self.update_notice, alignment=Qt.AlignmentFlag.AlignRight)
        controls_layout.addWidget(content, 1)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.controls)
        self.update_layout()
        self.organizer_timer.start()
        self.request_organization()
        if self.preferences.library_locations:
            self.scan_local_library()
            self.queue_library_metadata()
        self.automatic_timer.start()
        QTimer.singleShot(3000, self.start_update_check)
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
            self.page_body.setDirection(QBoxLayout.Direction.BottomToTop if compact else QBoxLayout.Direction.LeftToRight)
            self.collection_header.setDirection(QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight)
            self.movie_page.adapt(compact)
            self.series_page.adapt(compact)
            if self.detail_item:
                self.show_poster(self.detail_item)
        if compact:
            width = 134 if content_width < 640 else 160
        else:
            width = max(188, min(242, content_width // 12 - 4))
        if self.poster_width != width:
            self.poster_width = width
            self.size_cards(self.results)
            self.size_cards(self.available_results)
            self.size_cards(self.recommendations)
            self.size_cards(self.collection_cards)
            for view in self.shelves:
                self.size_cards(view)
        if hasattr(self, "discover"):
            panel = self.discover.panel
            if compact:
                panel.setMinimumWidth(0)
                panel.setMaximumWidth(16777215)
                panel.setFixedHeight(max(145, min(300, self.height() * 2 // 5)))
            else:
                panel.setFixedWidth(min(285, max(170, (content_width - 35) // 2)))
                panel.setMinimumHeight(0)
                panel.setMaximumHeight(16777215)
            QTimer.singleShot(0, self.queue_visible_discover_artwork)
            QTimer.singleShot(0, self.discover.fill_result_viewport)

    def show_options(self):
        self.kind = ""
        self.nav_buttons["settings"].setChecked(True)
        self.pages.setCurrentWidget(self.settings_page)
        self.status.clear()
        self.render_library()

    def apply_preferences(self, preferences):
        token_changed = self.preferences.catalog_token != preferences.catalog_token
        library_changed = self.preferences.library_locations != preferences.library_locations
        self.preferences = preferences
        self.series_page.set_automatic(preferences.auto_download)
        self.next_automatic_check = 0
        self.next_queue_check = 0
        self.next_organization = 0
        if token_changed:
            self.catalog_pages.clear()
            for job in self.local_metadata_jobs.values():
                job.cancel()
            self.local_metadata_jobs.clear()
            self.local_metadata_job_ids.clear()
            self.local_metadata.clear()
            for job in self.series_collection_jobs.values():
                job.cancel()
            self.series_collection_jobs.clear()
            self.series_collections.clear()
            for job in self.movie_franchise_jobs.values():
                job.cancel()
            self.movie_franchise_jobs.clear()
            self.movie_franchises.clear()
            self.online_details.clear()
            for job in self.episode_jobs.values():
                job.cancel()
            self.episode_jobs.clear()
            self.movie_page.set_collection()
            self.series_page.set_collection()
            self.coverage = {key: value for key, value in self.coverage.items() if value is not None}
            self.refresh_availability()
        if library_changed:
            self.local_records.clear()
            self.local_metadata.clear()
            for job in self.local_metadata_jobs.values():
                job.cancel()
            self.local_metadata_jobs.clear()
            self.local_metadata_job_ids.clear()
            self.scan_local_library()
            self.render_library()

    def scan_local_library(self):
        locations = self.preferences.library_locations
        new_locations = locations != self.library_scan_locations
        if self.library_job is not None:
            if not new_locations:
                # El escaneo en curso pudo empezar antes de que terminara el traslado.
                self.library_refresh_pending = True
                return
            self.library_job.cancel()
        if new_locations:
            self.library_result = None
            self.library_additions.clear()
            self.inventory = LibraryInventory()
        self.library_error = ""
        self.library_scan_locations = locations
        self.library_refresh_pending = False
        self.library_job = self.library_scan_executor.submit(self.organizer.scan_library, locations) if locations else None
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
        self.scan_status.setText("Escaneando la biblioteca local…")

    def update_library(self):
        changed = False
        if self.library_job is not None and self.library_job.done():
            job = self.library_job
            self.library_job = None
            refresh_pending = self.library_refresh_pending
            try:
                self.apply_library_entries(job.result(), self.library_additions.values())
                self.local_metadata = {key: item for key, item in self.local_metadata.items() if item}
                self.queue_library_metadata()
            except (ServiceError, OSError, ValueError, RuntimeError, sqlite3.Error) as error:
                record_error("Escaneo de la biblioteca", error)
                self.library_error = str(error) if isinstance(error, ServiceError) else describe_error(error)
            self.library_additions.clear()
            if self.pages.currentWidget() == self.settings_page:
                self.render_library()
            if self.pages.currentWidget() == self.available_page:
                self.show_available()
            changed = True
            if refresh_pending:
                self.scan_local_library()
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
        self.update_available_metadata()
        self.update_series_collections()
        self.update_movie_franchises()
        self.update_episode_jobs()
        if not (self.library_job or self.coverage_jobs or self.local_metadata_jobs
                or self.series_collection_jobs or self.movie_franchise_jobs or self.episode_jobs):
            self.library_timer.stop()

    def render_library(self):
        self.library_tree.clear()
        self.library_nodes.clear()
        locations = self.preferences.library_locations
        labels = {"movie": "Películas", "tv": "Series", "": "Biblioteca anterior"}
        self.library_path.setText("\n".join(f"{labels[kind]} · {path}" for path, kind in locations))
        if not locations:
            self.scan_status.setText("Guarda las carpetas de películas y series en General.")
        elif self.library_job is not None:
            self.scan_status.setText("Escaneando la biblioteca local…")
        elif self.library_error:
            self.scan_status.setText(self.library_error)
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
                label += " · Disponible"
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
        self.scan_status.setText(f"{summary} Carpetas inaccesibles: {result.unreadable}." if result.unreadable else summary)
        self.update_library_markers()

    def update_verify_button(self):
        item = self.library_tree.currentItem()
        self.verify_series_button.setEnabled(bool(item and item.data(0, Qt.ItemDataRole.UserRole)))

    def verify_library_series(self):
        item = self.library_tree.currentItem()
        selected = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        token = self.preferences.catalog_token
        if not token:
            self.scan_status.setText("Configura el token de lectura de TMDB en General.")
            return
        if selected:
            name, release_year = selected
            key = normalize(name), release_year
            known_id = self.library_series.get(key)
            if known_id in self.coverage_jobs:
                self.scan_status.setText("La serie ya se está comprobando.")
                return

            def verify():
                catalog = Catalog(token, self.stop_event)
                series_id = known_id or resolve_library_series(catalog, name, release_year)
                return series_id, published_episodes(catalog, series_id)

            def show_verified(response):
                series_id, expected = response
                self.library_series[key] = series_id
                self.coverage[series_id] = expected
                self.refresh_availability()
                self.scan_status.setText("Comprobación de episodios terminada." if expected else "TMDB no proporciona episodios emitidos suficientes.")

            self.run("Comparando los episodios con TMDB…", verify, show_verified, status=self.scan_status)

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

    def availability_for(self, item, *, check_seasons=False):
        matching = self.inventory.matching(item)
        if not matching and not check_seasons:
            return ""
        if item["media_type"] == "movie":
            return "Disponible"
        series_id = item.get("id")
        if not series_id:
            return "En biblioteca"
        for entry in matching:
            self.library_series[normalize(entry.title), entry.year] = series_id
        token = self.preferences.catalog_token
        if series_id and token and series_id not in self.coverage and series_id not in self.coverage_jobs:
            self.coverage_jobs[series_id] = self.library_executor.submit(
                published_episodes, Catalog(token, self.stop_event), series_id,
            )
            self.library_timer.start()
        if not matching:
            return ""
        return "Comprobando…" if series_id in self.coverage_jobs else series_status(matching, self.coverage.get(series_id))

    def refresh_availability(self):
        for view in (self.results, self.available_results, self.recommendations, self.collection_cards, *self.shelves):
            for index in range(view.count()):
                card = view.item(index)
                item = card.data(Qt.ItemDataRole.UserRole)
                if item is None:
                    continue
                state = self.availability_for(item)
                if card.data(AVAILABILITY_ROLE) != state:
                    card.setData(AVAILABILITY_ROLE, state)
                    card.setIcon(self.catalog_card_icon(item, state))
                    self.set_card_accessibility(card, item, state)
        if self.detail_item:
            self.mark_detail_availability(self.detail_item)
        self.update_library_markers()

    def mark_detail_availability(self, item):
        is_movie = item["media_type"] == "movie"
        matching = self.inventory.matching(item)
        if is_movie:
            self.movie_page.set_movie_available(bool(matching))
            self.movie_page.set_resolution(available_resolutions(matching))
        else:
            self.availability_for(item, check_seasons=True)
            episodes = {}
            for entry in matching:
                episodes.setdefault((entry.season, entry.episode), []).append(entry)
            self.series_page.set_episode_resolutions({
                key: available_resolutions(entries) for key, entries in episodes.items()
            })
            self.series_page.set_season_availability(self.coverage.get(item.get("id")) or ())

    def play_local_movie(self):
        item = self.detail_item
        if self.pages.currentWidget() != self.movie_page or not item or item["media_type"] != "movie":
            return
        entries = self.inventory.matching(item)
        if not entries:
            self.movie_page.set_movie_available(False)
            self.status.setText("La película ya no figura en la biblioteca local.")
            return
        self.play_library_video(title(item), entries)

    def play_local_episode(self, season, episode, name):
        item = self.detail_item
        if self.pages.currentWidget() != self.series_page or not item or item["media_type"] != "tv":
            return
        entries = [entry for entry in self.inventory.matching(item)
                   if (entry.season, entry.episode) == (season, episode)]
        if not entries:
            self.status.setText("El capítulo ya no figura en la biblioteca local.")
            return
        self.play_library_video(f"{title(item)} · T{season} E{episode} · {name}", entries)

    def play_library_video(self, video_title, entries):
        preferred = self.preferences.resolution
        resolutions = available_resolutions(entries).split(" · ")
        ordered = [preferred, *(resolution for resolution in resolutions if resolution != preferred)]
        entries.sort(key=lambda entry: (ordered.index(entry.resolution) if entry.resolution in ordered else len(ordered),
                                        str(entry.path).casefold()))
        player = MoviePlayer(self, video_title, entries)
        player.show()
        player.raise_()

    def show_queue(self):
        self.kind = ""
        self.nav_buttons["queue"].setChecked(True)
        self.pages.setCurrentWidget(self.queue_page)
        self.render_automatic_requests()
        self.render_downloads()
        self.next_queue_check = 0
        self.update_amule_queue()

    def show_downloads(self, rows, unassigned):
        self.queue_rows = {}
        for row in rows:
            digest = row["hash"].lower()
            if digest in unassigned:
                self.queue_rows[digest] = {**row, "status": "unassigned"}
            elif row.get("status") != "completed":
                self.queue_rows[digest] = row
        self.render_downloads()
        self.status.clear()

    def render_downloads(self):
        transfers = self.queue_rows.copy() if self.queue_server == self.preferences.mule_url else {}
        moving = self.organizer.moving
        if moving and moving[0] == self.preferences.mule_url.rstrip("/") + "/api/v1/":
            _, digest, row = moving
            transfers[digest] = row
        self.shown_move = moving
        self.download_table.update_transfers(transfers)
        self.update_scan_download_button()
        self.download_heading.setText(f"Descargas de aMule ({len(transfers)}) · Cola actualizada cada minuto")

    def selected_download(self):
        row = self.download_table.currentRow()
        if 0 <= row < len(self.download_table.hashes) and self.download_table.selectedItems():
            return self.download_table.hashes[row]
        return ""

    def update_scan_download_button(self):
        digest = self.selected_download()
        self.scan_download_button.setEnabled(self.queue_rows.get(digest, {}).get("status") == "unassigned")

    def scan_completed_download(self):
        digest = self.selected_download()
        row = self.queue_rows.get(digest, {})
        if row.get("status") != "unassigned":
            return
        detected = identify(Path(row["name"]), ())
        query, ok = QInputDialog.getText(
            self, "Escanear fichero", "Título de la película o serie en TMDB",
            text=detected.title if detected and detected.kind != "unknown" else "",
        )
        if not ok or not query.strip():
            return
        preferences = self.preferences
        self.run(
            "Buscando títulos en TMDB…",
            lambda: Catalog(preferences.catalog_token, self.stop_event).search(query.strip()),
            lambda results: self.choose_download_assignment(preferences, digest, detected, results),
        )

    def choose_download_assignment(self, preferences, digest, detected, results):
        if not results:
            self.status.setText("TMDB no encontró títulos. Prueba con otro nombre.")
            return
        choices = [
            f"{title(item)} ({year(item) or 'sin año'}) · "
            f"{'Película' if item['media_type'] == 'movie' else 'Serie'} · TMDB {item['id']}"
            for item in results
        ]
        selection, ok = QInputDialog.getItem(self, "Asignar descarga", "Película o serie", choices, editable=False)
        if not ok:
            return
        item = results[choices.index(selection)]
        episode = None
        if item["media_type"] == "tv":
            season, ok = QInputDialog.getInt(
                self, "Asignar episodio", "Temporada", detected.season if detected and detected.season is not None else 1, 0,
            )
            if not ok:
                return
            number, ok = QInputDialog.getInt(
                self, "Asignar episodio", "Episodio", (detected.episode if detected else None) or 1, 1,
            )
            if not ok:
                return
            episode = season, number

        def assign():
            if episode:
                season, number = episode
                episodes = Catalog(preferences.catalog_token, self.stop_event).get(
                    f"tv/{item['id']}/season/{season}",
                )["episodes"]
                if not any(value["episode_number"] == number for value in episodes):
                    raise ServiceError("El episodio seleccionado no existe en esa temporada.")
            self.organizer.assign_completed(preferences, digest, item, episode)

        def assigned(_result):
            self.queue_rows.pop(digest, None)
            self.render_downloads()
            self.status.setText("Archivo asignado. Pendiente de trasladar a la biblioteca.")
            self.request_organization()

        self.run("Asignando el archivo a la biblioteca…", assign, assigned)

    def update_requests_page(self):
        self.update_manual_searches()
        self.update_automatic_requests()
        if self.pages.currentWidget() == self.queue_page:
            self.update_amule_queue()

    def update_amule_queue(self):
        preferences = self.preferences
        if self.queue_server != preferences.mule_url:
            self.queue_rows = {}
            self.download_table.update_transfers({})
        if self.queue_job is not None:
            if not self.queue_job.done():
                return
            job = self.queue_job
            self.queue_job = None
            self.next_queue_check = time.monotonic() + 60
            try:
                server, rows, unassigned = job.result()
            except (ServiceError, OSError, sqlite3.Error) as error:
                self.status.setText(str(error) if isinstance(error, ServiceError) else describe_error(error))
                return
            if server == preferences.mule_url:
                self.queue_server = server
                self.show_downloads(rows, unassigned)
                self.render_automatic_requests()
                return
            self.next_queue_check = 0
        if not preferences.mule_password:
            self.status.setText("Configura la contraseña de amuleapi en Ajustes.")
            return
        if time.monotonic() >= self.next_queue_check:
            self.queue_server = preferences.mule_url
            self.queue_job = self.queue_executor.submit(self.read_download_queue, preferences)

    def read_download_queue(self, preferences):
        mule = Mule(preferences.mule_url, preferences.mule_password, self.stop_event)
        rows = mule.downloads_with_connectivity()
        return preferences.mule_url, rows, self.organizer.unassigned_downloads(mule.base, rows)

    def render_automatic_requests(self):
        labels = {
            "pending": ("Pendiente", "pending"), "working": ("Buscando", "active"),
            "missing": ("Sin resultados", "pending"), "error": ("Error", "error"),
            "replacing": ("Buscando alternativa", "active"),
        }
        try:
            requests = self.automatic.rows(self.preferences.mule_url)
        except (sqlite3.Error, OSError) as error:
            record_error("Lectura de solicitudes automáticas", error)
            self.automatic_heading.setText(describe_error(error))
            return
        heading = "Peticiones de búsqueda"
        if not self.preferences.auto_download and any(row["state"] in {"pending", "working"} for row in requests):
            heading += " · En pausa en Ajustes"
        rows = []
        server_prefix = self.preferences.mule_url + "|"
        for key, entry in reversed(self.manual_requests.items()):
            if not key.startswith(server_prefix) or entry.get("hash"):
                continue
            tone = entry.get("tone", "active")
            state = "Error" if tone == "error" else "Para revisar" if entry.get("result") else "Búsqueda manual"
            rows.append((key, entry["name"], state, entry["state"], tone))
        for request in requests:
            request_state = request["state"]
            if request_state not in labels:
                continue
            item = json.loads(request["item"])
            name = title(item)
            if request["scope"] == "series":
                name += " · Serie completa"
            elif request["scope"] == "season":
                name += f" · Temporada {request['season']}"
            elif request["episode"] >= 0:
                name += f" · S{request['season']:02}E{request['episode']:02}"
            state, tone = labels[request_state]
            if request_state == "working" and request["scope"] != "item":
                state = "Consultando TMDB"
            rows.append((None, name, state, request["note"], tone))
        self.automatic_heading.setText(f"{heading} ({len(rows)})")
        if rows == self.automatic_rows_rendered:
            return
        self.automatic_rows_rendered = rows
        selected_key, _ = self.selected_manual_search()
        scroll = self.search_table.verticalScrollBar().value()
        self.search_table.clearContents()
        self.search_table.setRowCount(len(rows))
        self.search_table.setFixedHeight(34 + min(6, max(1, len(rows))) * 31)
        for index, (key, name, state, note, tone) in enumerate(rows):
            item = table_item(name)
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.search_table.setItem(index, 0, item)
            self.search_table.setItem(index, 1, table_item(state, tone))
            self.search_table.setItem(index, 2, table_item(note))
            if key and key == selected_key:
                self.search_table.setCurrentCell(index, 0)
        self.search_table.verticalScrollBar().setValue(scroll)
        self.update_review_button()

    def selected_manual_search(self):
        item = self.search_table.item(self.search_table.currentRow(), 0)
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
                entry.update(
                    state=str(error) if isinstance(error, ServiceError) else "No se pudo completar la búsqueda.",
                    tone="error",
                )
            else:
                if result[1]:
                    entry["result"] = result
                    entry["state"] = f"{len(result[1])} resultados · Listos para revisar"
                else:
                    entry.update(state="Sin coincidencias", tone="pending")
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
        self.batch_summary.hide()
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
            while not self.automatic.notices.empty():
                notice = self.automatic.notices.get_nowait()
                self.batch_summary.setText(notice)
                self.batch_summary.show()
                if self.pages.currentWidget() != self.queue_page:
                    self.status.setText(notice)
            if self.pages.currentWidget() == self.queue_page:
                self.render_automatic_requests()
        preferences = self.preferences
        if (preferences.auto_download and preferences.mule_password
                and self.library_job is None
                and time.monotonic() >= self.next_automatic_check):
            check_blocked = time.monotonic() >= self.next_blocked_check
            if check_blocked:
                self.next_blocked_check = time.monotonic() + 15
            self.automatic_job = self.automatic_executor.submit(
                self.automatic.next_job, preferences, self.inventory, check_blocked,
            )

    def add_update_settings(self):
        self.update_job = None
        self.available_update = None
        self.update_timer = QTimer(self)
        self.update_timer.setInterval(200)
        self.update_timer.timeout.connect(self.finish_update_check)
        self.update_panel = QWidget()
        layout = QVBoxLayout(self.update_panel)
        layout.addWidget(QLabel(f"Versión instalada · {VERSION}"))
        row = QHBoxLayout()
        row.addWidget(QLabel("Canal"))
        self.update_channel = QComboBox()
        self.update_channel.addItem("Beta", "beta")
        self.update_channel.addItem("Estable", "stable")
        default = "beta" if "-" in VERSION else "stable"
        channel = self.store.settings.value("update_channel", default, type=str)
        if channel == "alpha":
            channel = "beta"
            self.store.settings.setValue("update_channel", channel)
        self.update_channel.setCurrentIndex(max(0, self.update_channel.findData(channel)))
        self.update_channel.currentIndexChanged.connect(self.change_update_channel)
        row.addWidget(self.update_channel)
        self.check_updates_button = QPushButton("Buscar actualizaciones")
        self.check_updates_button.clicked.connect(self.start_update_check)
        row.addWidget(self.check_updates_button)
        row.addStretch()
        layout.addLayout(row)
        self.update_status = QLabel()
        self.update_status.setWordWrap(True)
        self.update_status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.update_status)
        self.update_notes = QPlainTextEdit()
        self.update_notes.setReadOnly(True)
        self.update_notes.hide()
        layout.addWidget(self.update_notes)
        actions = QHBoxLayout()
        releases_button = QPushButton("Abrir versiones en GitHub")
        releases_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(RELEASES_URL)))
        actions.addWidget(releases_button)
        self.update_release_button = QPushButton("Ver versión en GitHub")
        self.update_release_button.clicked.connect(lambda: self.open_update_link("release_url"))
        self.update_installer_button = QPushButton("Descargar instalador")
        self.update_installer_button.clicked.connect(lambda: self.open_update_link("installer_url"))
        for button in (self.update_release_button, self.update_installer_button):
            button.hide()
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        layout.addStretch()
        self.settings_page.tabs.addTab(self.update_panel, "Actualizaciones")

    def show_update_settings(self):
        self.show_options()
        self.settings_page.tabs.setCurrentWidget(self.update_panel)

    def change_update_channel(self):
        self.store.settings.setValue("update_channel", self.update_channel.currentData())
        self.start_update_check()

    def start_update_check(self):
        if self.stop_event.is_set() or self.update_job is not None:
            return
        self.show_update_result(None, "Consultando GitHub…")
        self.update_channel.setEnabled(False)
        self.check_updates_button.setEnabled(False)
        self.update_job = self.metadata_executor.submit(check_for_update, VERSION, self.update_channel.currentData())
        self.update_timer.start()

    def finish_update_check(self):
        if not self.update_job.done():
            return
        job, self.update_job = self.update_job, None
        self.update_timer.stop()
        self.check_updates_button.setEnabled(True)
        self.update_channel.setEnabled(True)
        try:
            update = job.result()
        except ServiceError as error:
            self.show_update_result(None, str(error))
            return
        self.show_update_result(update, f"MuleHub {update.version} disponible." if update
                                else "No hay instaladores más recientes en este canal.")

    def show_update_result(self, update, message):
        self.available_update = update
        self.update_status.setText(message)
        self.update_notes.setPlainText(update.notes if update else "")
        self.update_notes.setVisible(bool(update and update.notes))
        for button in (self.update_notice, self.update_release_button, self.update_installer_button):
            button.setVisible(update is not None)

    def open_update_link(self, field):
        if self.available_update:
            QDesktopServices.openUrl(QUrl(getattr(self.available_update, field)))

    def add_credits_settings(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        heading = QLabel(f"MuleHub {VERSION}")
        heading.setObjectName("sectionTitle")
        layout.addWidget(heading)
        logo = QPixmap(str(Path(__file__).with_name("tmdb.svg")))
        if not logo.isNull():
            logo_label = QLabel()
            logo_label.setPixmap(logo.scaledToWidth(100, Qt.TransformationMode.SmoothTransformation))
            layout.addWidget(logo_label)
        layout.addWidget(QLabel("Datos e imágenes de The Movie Database (TMDB)."))
        attribution = QLabel("This product uses the TMDB API but is not endorsed or certified by TMDB.")
        attribution.setWordWrap(True)
        layout.addWidget(attribution)
        layout.addStretch()
        self.settings_page.tabs.addTab(page, "Créditos")

    def run(self, message, work, callback, *, status=None, page_loading=False):
        if self.stop_event.is_set() or self.timer.isActive():
            return
        self.controls.setEnabled(False)
        self.operation = message.rstrip("…")
        self.operation_status = self.status if status is None else status
        self.operation_status.setText(message)
        self.callback = callback
        self.operation_page_loading = page_loading
        if page_loading:
            self.pages.set_waiting(True)
        self.future = self.executor.submit(work)
        self.timer.start()

    def finish_work(self):
        if not self.future.done():
            return
        self.timer.stop()
        self.controls.setEnabled(True)
        status = self.operation_status
        page_loading = self.operation_page_loading
        status.clear()
        try:
            self.callback(self.future.result())
        except ServiceError as error:
            status.setText(str(error))
        except (OSError, sqlite3.Error) as error:
            record_error(self.operation, error)
            status.setText(f"{self.operation}. {describe_error(error)}")
        except (KeyError, TypeError, ValueError, AttributeError):
            status.setText("La respuesta del servicio no tiene el formato esperado.")
        finally:
            if page_loading and not (self.timer.isActive() and self.operation_page_loading):
                self.pages.set_waiting(False)

    def search_catalog(self):
        query = self.query.text().strip()
        if self.kind in ("movie", "tv"):
            self.show_available()
            return
        if self.discover.active():
            self.discover.refresh()
            return
        token = self.preferences.catalog_token
        if not token:
            self.status.setText("Configura el token de lectura de TMDB en Ajustes.")
            return
        if query:
            self.run(
                "Buscando en TMDB…",
                lambda: Catalog(token, self.stop_event).search(query),
                self.show_results,
            )
        else:
            self.load_catalog(self.kind)

    def load_catalog(self, kind):
        self.kind = kind
        self.nav_buttons[kind].setChecked(True)
        self.query.clear()
        self.discover.update_visibility()
        if not kind:
            self.pages.setCurrentWidget(self.catalog_page)
            self.discover.update_visibility()
            self.discover.refresh()
            return
        if self.library_result is None and self.library_job is None and self.preferences.library_locations:
            self.scan_local_library()
        self.show_available()

    def filter_media_catalog(self, kind, criteria, person_name=""):
        self.discover.open_media_filters(kind, criteria, person_name)
        self.load_catalog("")

    def find_cast_member(self, card):
        if self.timer.isActive() or self.pages.currentWidget() not in (self.movie_page, self.series_page):
            return
        person_id = card.data(Qt.ItemDataRole.UserRole + 1)
        if isinstance(person_id, int) and person_id > 0:
            name = card.text().splitlines()[0]
            self.filter_media_catalog(self.detail_item["media_type"], {"actor": str(person_id)}, name)

    def grouped_library(self):
        if self.grouped_library_scan is not self.library_result:
            groups = {}
            identifiers = {}
            for entry in self.library_result.entries if self.library_result else ():
                if entry.kind in ("movie", "tv"):
                    key = entry.kind, normalize(entry.title), entry.year
                    groups.setdefault(key, []).append(entry)
                    if entry.tmdb_id is not None:
                        identifiers[key] = entry.tmdb_id
            self.library_groups = groups
            for key, identifier in identifiers.items():
                if self.library_identifiers.get(key) != identifier and self.local_metadata.get(key) is None:
                    self.local_metadata.pop(key, None)
            self.library_identifiers = identifiers
            self.grouped_library_scan = self.library_result
        return self.library_groups

    def library_titles(self, kind):
        found = {}
        for key, entries in self.grouped_library().items():
            if key[0] != kind:
                continue
            entry = entries[0]
            item = self.local_metadata.get(key)
            if item:
                found[("tmdb", item["id"])] = item
            else:
                found[key] = {
                    "media_type": kind,
                    "title" if kind == "movie" else "name": entry.title,
                    "release_date" if kind == "movie" else "first_air_date": entry.year,
                }
        return sorted(found.values(), key=lambda item: normalize(title(item)))

    def show_available(self):
        kind = self.kind
        self.available_heading.setText(self.nav_labels[kind])
        query = normalize(self.query.text())
        local_titles = self.library_titles(kind)
        self.library_totals.setText(f"{self.nav_labels[kind]}: {len(local_titles)}")
        items = [item for item in local_titles
                 if not query or any(query in variant for variant in titles(item))]
        items = filter_library_titles(items, self.discover.library_filters[kind])
        self.update_library_cards(items)
        self.pages.setCurrentWidget(self.available_page)
        if self.library_job is not None:
            self.status.setText("Escaneando la biblioteca local…")
        elif not self.preferences.library_locations:
            self.status.setText("Configura las carpetas de la biblioteca en Ajustes.")
        elif self.library_error:
            self.status.setText(self.library_error)
        elif self.library_result and self.library_result.unreadable:
            self.status.setText(f"Carpetas inaccesibles: {self.library_result.unreadable}.")
        else:
            self.status.setText("" if items else "No hay títulos que coincidan.")

    def update_library_cards(self, items):
        view = self.available_results

        def item_key(item):
            return (item["media_type"], item.get("id"), normalize(title(item)) if not item.get("id") else "",
                    year(item) if not item.get("id") else "")

        wanted = {item_key(item) for item in items}
        existing = {}
        for row in reversed(range(view.count())):
            card = view.item(row)
            key = item_key(card.data(Qt.ItemDataRole.UserRole))
            if key in wanted:
                existing[key] = card
            else:
                view.takeItem(row)
        for row, item in enumerate(items):
            card = existing.get(item_key(item))
            if card is None:
                view.insertItem(row, self.make_catalog_card(view, item))
            else:
                if card.data(Qt.ItemDataRole.UserRole) != item:
                    view.takeItem(view.row(card))
                    view.insertItem(row, self.make_catalog_card(view, item))
                elif view.row(card) != row:
                    view.insertItem(row, view.takeItem(view.row(card)))

    def queue_library_metadata(self):
        if self.library_result is None or self.stop_event.is_set():
            return
        token = self.preferences.catalog_token
        catalog = Catalog(token, self.stop_event) if token else None
        for key, entries in self.grouped_library().items():
            identifier = self.library_identifiers.get(key)
            cached = self.local_metadata.get(key)
            if identifier is not None and cached and cached.get("id") != identifier:
                self.local_metadata.pop(key, None)
                self.local_records.pop(key, None)
            if key in self.local_metadata or key in self.local_metadata_jobs:
                continue
            folders = sorted({entry.path.parent for entry in entries})
            selected = {"id": identifier, "media_type": key[0]} if identifier is not None else None
            self.local_metadata_jobs[key] = self.metadata_executor.submit(
                load_local_metadata, key, folders, catalog, entries[0].title, self.stop_event,
                selected=selected,
            )
            self.local_metadata_job_ids[key] = identifier
        if self.local_metadata_jobs:
            self.library_timer.start()

    def register_local_metadata(self, key, record):
        identifier = self.library_identifiers.get(key)
        if record and identifier is not None and record[0]["item"]["id"] != identifier:
            return False
        self.local_metadata[key] = record[0]["item"] if record else None
        if record:
            self.local_records[key] = record
            data, _ = record
            if key[0] == "tv" and data["seasons"]:
                today = QDate.currentDate().toString(Qt.DateFormat.ISODate)
                self.coverage[data["item"]["id"]] = {
                    (int(number), episode["episode_number"])
                    for number, episodes in data["seasons"].items() if int(number) > 0
                    for episode in episodes if episode.get("air_date") and episode["air_date"] <= today
                }
        return True

    def local_record(self, item):
        return self.local_records.get(self.local_record_key(item))

    def local_record_key(self, item):
        for entry in self.inventory.matching(item):
            key = entry.kind, normalize(entry.title), entry.year
            record = self.local_records.get(key)
            if record and record[0]["item"]["id"] == item.get("id"):
                return key
        return None

    def update_available_metadata(self):
        changed = False
        for key, job in list(self.local_metadata_jobs.items()):
            if not job.done():
                continue
            del self.local_metadata_jobs[key]
            requested_id = self.local_metadata_job_ids.pop(key, None)
            try:
                record = job.result()
            except (ServiceError, OSError, KeyError, TypeError, ValueError) as error:
                record_error("Datos de títulos de la biblioteca", error)
                record = None
            if (record is None and self.library_identifiers.get(key) != requested_id
                    or not self.register_local_metadata(key, record)):
                self.local_metadata.pop(key, None)
                self.queue_library_metadata()
                continue
            changed |= record is not None
            if (record and key[0] == "tv" and self.pages.currentWidget() == self.series_page
                    and self.detail_item and self.detail_item.get("id") == record[0]["item"]["id"]
                    and "aggregate_credits" in record[0]["item"]
                    and "aggregate_credits" not in self.detail_item):
                self.detail_item = {**self.detail_item, "aggregate_credits": record[0]["item"]["aggregate_credits"]}
                self.render_main_cast(self.detail_item, self.series_page)
        if not changed:
            return
        if self.pages.currentWidget() == self.available_page:
            scroll = self.available_results.verticalScrollBar()
            position = scroll.value()
            self.show_available()
            self.available_results.doItemsLayout()
            scroll.setValue(position)
        self.refresh_availability()

    def make_card_view(self, label, horizontal=False, interactive=True, view_class=None):
        view = (view_class or (CarouselView if horizontal else QListWidget))()
        view.cards_by_poster = None

        def invalidate_posters(*_):
            view.cards_by_poster = None

        model = view.model()
        model.rowsInserted.connect(invalidate_posters)
        model.rowsRemoved.connect(invalidate_posters)
        model.modelReset.connect(invalidate_posters)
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
        view.setGridSize(QSize(width + 20, height + 62))
        if not view.isWrapping():
            view.setFixedHeight(view.gridSize().height() + 4)

    def render_shelves(self, shelves, *, discover=False):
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
            if discover:
                view = self.add_discover_shelf(label)
            else:
                view = self.make_card_view(label, horizontal=True)
                self.shelves.append(view)
                self.shelf_layout.addWidget(self.carousel(label, view))
            self.fill_cards(view, items)
        self.shelf_layout.addStretch()
        self.catalog_page.verticalScrollBar().setValue(0)
        self.pages.setCurrentWidget(self.catalog_page)
        if not self.shelves and not discover:
            self.status.setText("No hay títulos disponibles en el catálogo.")

    def add_discover_shelf(self, label):
        view = self.make_card_view(label, horizontal=True)
        self.style_discover_cards(view)
        view.motion_scroll = QPropertyAnimation(view.horizontalScrollBar(), b"value", view)
        view.motion_scroll.setEasingCurve(QEasingCurve.Type.OutCubic)
        view.motion_scroll.setDuration(230)
        view.horizontalScrollBar().valueChanged.connect(self.queue_visible_discover_artwork)
        self.shelves.append(view)
        self.shelf_layout.insertWidget(len(self.shelves) - 1, self.carousel(label, view))
        return view

    def add_discover_placeholder(self, view=None):
        if view is None:
            view = self.add_discover_shelf("Descubrir")
        for _ in range(7):
            tile = QListWidgetItem(" ")
            tile.setData(LOADING_ROLE, True)
            tile.setFlags(Qt.ItemFlag.NoItemFlags)
            view.addItem(tile)

    def style_discover_cards(self, view):
        if view.objectName() != "discoverCards":
            view.setObjectName("discoverCards")
            view.setItemDelegate(DiscoverMotion(view))

    def queue_visible_discover_artwork(self, *_):
        if self.stop_event.is_set():
            return
        page = self.pages.currentWidget()
        if page == self.collection_page:
            views = (self.collection_cards,)
        elif self.discover.active():
            views = self.shelves if page == self.catalog_page else (self.results,)
        else:
            return
        for view in views:
            if not view.isVisible():
                continue
            viewport = view.viewport()
            if page == self.catalog_page:
                top = viewport.mapTo(page.viewport(), QPoint()).y()
                if top >= page.viewport().height() or top + viewport.height() <= 0:
                    continue
            for index in range(view.count()):
                card = view.item(index)
                item = card.data(Qt.ItemDataRole.UserRole)
                if item and viewport.rect().intersects(view.visualItemRect(card)):
                    self.queue_artwork(poster_path(item))

    def carousel(self, label, view):
        shelf = QWidget()
        layout = QVBoxLayout(shelf)
        layout.setContentsMargins(0, 0, 0, 0)
        heading = QLabel(label)
        heading.setObjectName("sectionTitle")
        view.carousel_heading = heading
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
        animation = getattr(view, "motion_scroll", None)
        if animation is None:
            bar.setValue(bar.value() + step * amount)
            return
        destination = animation.endValue() if animation.state() == QPropertyAnimation.State.Running else bar.value()
        animation.stop()
        animation.setStartValue(bar.value())
        animation.setEndValue(max(bar.minimum(), min(bar.maximum(), destination + step * amount)))
        animation.start()

    def show_results(self, items):
        self.results_heading.setText("Resultados de búsqueda")
        self.discover.clear_person.hide()
        if self.kind:
            items = [item for item in items if item["media_type"] == self.kind]
        self.results.clear()
        if self.results.objectName() == "discoverCards":
            delegate = self.results.itemDelegate()
            delegate.detach()
            self.results.setItemDelegate(QStyledItemDelegate(self.results))
            delegate.deleteLater()
            self.results.setObjectName("")
        self.fill_cards(self.results, items)
        self.nav_buttons[self.kind].setChecked(True)
        self.pages.setCurrentWidget(self.search_page)
        self.status.setText(f"Resultados: {len(items)}." if items else "No hay títulos que coincidan.")

    def fill_cards(self, view, items):
        discover = view.objectName() == "discoverCards"
        placeholders = {kind: poster_icon(None, kind) for kind in ("movie", "tv")}
        for item in items:
            view.addItem(self.make_catalog_card(view, item, placeholders))
        if discover:
            QTimer.singleShot(0, self.queue_visible_discover_artwork)

    def make_catalog_card(self, view, item, placeholders=None):
        discover = view.objectName() == "discoverCards"
        path = poster_path(item)
        label = f"{title(item)}\n{year(item) or 'Sin año'}"
        if (discover or view.objectName() == "detailRelated") and item.get("vote_count"):
            label += f"  ·  ★ {item['vote_average']:.1f}".replace(".", ",")
        state = self.availability_for(item)
        if not discover:
            self.queue_artwork(path, item)
        if state or path in self.artwork or placeholders is None:
            icon = self.catalog_card_icon(item, state)
        else:
            icon = placeholders[item["media_type"]]
        card = QListWidgetItem(icon, label)
        card.setData(Qt.ItemDataRole.UserRole, item)
        card.setData(AVAILABILITY_ROLE, state)
        self.set_card_accessibility(card, item, state)
        return card

    def catalog_card_icon(self, item, state):
        return poster_icon(self.artwork.get(poster_path(item)), item["media_type"], state)

    def set_card_accessibility(self, card, item, state):
        kind = "Película" if item["media_type"] == "movie" else "Serie"
        tooltip = f"{card.text()} · {kind}"
        if state:
            tooltip += f" · {state}"
        card.setData(Qt.ItemDataRole.AccessibleTextRole, tooltip.replace("\n", " · "))
        card.setToolTip(escape(tooltip).replace("\n", "<br>"))

    def queue_artwork(self, path, item=None):
        if path and path not in self.artwork and path not in self.artwork_jobs:
            record = self.local_record(item) if item else None
            self.artwork_jobs[path] = self.artwork_executor.submit(self.load_artwork, path, record)
            self.artwork_timer.start()
        return self.artwork.get(path)

    @staticmethod
    def load_artwork(path, record):
        image = QImage.fromData(read_local_image(record[1], "poster")) if record else QImage()
        if image.isNull():
            image = QImage.fromData(request("https://image.tmdb.org/t/p/w185" + path, binary=True))
        return image

    def update_artwork(self):
        backdrop_job = self.detail_backdrop_job
        if backdrop_job and backdrop_job[1].done():
            path, job = backdrop_job
            self.detail_backdrop_job = None
            backdrop = job.result()
            if backdrop:
                self.detail_backdrops[path] = backdrop
                if len(self.detail_backdrops) > 8:
                    self.detail_backdrops.pop(next(iter(self.detail_backdrops)))
            page = self.pages.currentWidget()
            if (page in (self.movie_page, self.series_page) and self.detail_item
                    and self.detail_item.get("backdrop_path") == path):
                page.set_backdrop(backdrop)
        updated = set()
        for path, future in list(self.artwork_jobs.items()):
            if not future.done():
                continue
            del self.artwork_jobs[path]
            try:
                image = future.result()
                if not image.isNull():
                    self.artwork[path] = QPixmap.fromImage(image)
                    updated.add(path)
            except ServiceError:
                continue
        if not self.artwork_jobs and not self.detail_backdrop_job:
            self.artwork_timer.stop()
        if not updated:
            return
        for view in (self.results, self.available_results, self.recommendations, self.collection_cards, *self.shelves):
            if view.cards_by_poster is None:
                cards = {}
                for row in range(view.count()):
                    card = view.item(row)
                    item = card.data(Qt.ItemDataRole.UserRole)
                    if item is not None and (path := poster_path(item)):
                        cards.setdefault(path, []).append(card)
                view.cards_by_poster = cards
            for path in updated:
                for card in view.cards_by_poster.get(path, ()):
                    item = card.data(Qt.ItemDataRole.UserRole)
                    card.setIcon(self.catalog_card_icon(item, card.data(AVAILABILITY_ROLE)))
        for row in range(self.cast_view.count()):
            card = self.cast_view.item(row)
            path = card.data(Qt.ItemDataRole.UserRole)
            if path in updated:
                card.setIcon(portrait_icon(self.artwork[path], rectangular=True))
        self.series_page.update_stills(updated, self.artwork)
        if self.detail_item and poster_path(self.detail_item) in updated:
            self.show_poster(self.detail_item)
        while len(self.artwork) > 100:
            self.artwork.pop(next(iter(self.artwork)))

    def show_poster(self, item):
        page = self.movie_page if item["media_type"] == "movie" else self.series_page
        page.set_poster(self.queue_artwork(poster_path(item), item))

    def back_to_catalog(self):
        if self.return_page == self.available_page:
            self.show_available()
            return
        self.pages.setCurrentWidget(self.return_page)
        self.status.clear()

    def open_collection(self, collection_id):
        if self.pages.currentWidget() not in (self.movie_page, self.series_page) or not self.detail_item:
            return
        kind = self.detail_item["media_type"]
        collections = self.series_collections if kind == "tv" else self.movie_franchises
        collection = collections.get(collection_id)
        if not collection:
            return
        previous = self.collection_context if self.return_page == self.collection_page else None
        if previous and previous["data"] is collection:
            self.display_collection({**previous, "visible_kind": kind})
            return
        token = self.preferences.catalog_token
        origin, return_page = self.detail_item, self.return_page

        def loaded(collection):
            self.display_collection({
                "id": collection_id, "kind": kind, "data": collection,
                "origin": origin, "return_page": return_page, "previous": previous,
            })

        if "parts" in collection:
            loaded(collection)
            return

        def loaded_parts(result):
            collection.update(result)
            for part in collection["parts"]:
                index = self.series_collections if part["media_type"] == "tv" else self.movie_franchises
                if "groups" in collection or not index.get(part["id"]):
                    index[part["id"]] = collection
            loaded(collection)

        self.run(
            "Cargando títulos de la saga…",
            lambda: load_franchise_parts(Catalog(token, self.stop_event), collection, origin),
            loaded_parts, page_loading=True,
        )

    def show_movie_franchise(self, movie_id):
        collection = self.movie_franchises.get(movie_id)
        if collection:
            self.movie_page.set_collection(movie_id, collection["name"])
        else:
            self.movie_page.set_collection()

    def update_movie_franchises(self):
        for movie_id, job in tuple(self.movie_franchise_jobs.items()):
            if not job.done():
                continue
            del self.movie_franchise_jobs[movie_id]
            try:
                collection = job.result()
            except (ServiceError, OSError, KeyError, TypeError, ValueError) as error:
                record_error("Consulta de franquicia de películas", error)
                continue
            existing = self.movie_franchises.get(movie_id)
            if not existing or "parts" not in existing:
                self.movie_franchises[movie_id] = collection
            if self.pages.currentWidget() == self.movie_page and self.detail_item:
                self.show_movie_franchise(self.detail_item.get("id"))

    def show_series_collection(self, series_id):
        if series_id not in self.series_collections:
            known = known_series_collection(series_id)
            if known:
                for identifier in known["ids"]:
                    self.series_collections[identifier] = known
        collection = self.series_collections.get(series_id)
        if collection:
            self.series_page.set_collection(series_id, collection["name"])
        else:
            self.series_page.set_collection()

    def update_series_collections(self):
        for series_id, job in tuple(self.series_collection_jobs.items()):
            if not job.done():
                continue
            del self.series_collection_jobs[series_id]
            try:
                collection = job.result()
            except (ServiceError, OSError, KeyError, TypeError, ValueError) as error:
                record_error("Consulta de saga de series", error)
                continue
            existing = self.series_collections.get(series_id)
            if not existing or "parts" not in existing:
                self.series_collections[series_id] = collection
                if collection:
                    for identifier in collection.get("ids", ()):
                        if not self.series_collections.get(identifier):
                            self.series_collections[identifier] = collection
            if self.pages.currentWidget() == self.series_page and self.detail_item:
                self.show_series_collection(self.detail_item.get("id"))

    def display_collection(self, context):
        self.collection_context = context
        collection = context["data"]
        kind = context.get("visible_kind", context["kind"])
        label = "Series" if kind == "tv" else "Películas"
        date_key = "first_air_date" if kind == "tv" else "release_date"
        parts = [
            {**part, "media_type": kind} for part in collection.get("parts", [])
            if part.get("id") and part.get("media_type", context["kind"]) == kind
        ]
        parts.sort(key=lambda part: (not part.get(date_key), part.get(date_key) or "", title(part)))
        self.collection_heading.setText(collection.get("name") or f"Saga de {label.lower()}")
        self.collection_summary.setText(collection.get("overview") or f"{label} en la saga: {len(parts)}")
        self.collection_cards.clear()
        self.fill_cards(self.collection_cards, parts)
        self.collection_cards.verticalScrollBar().setValue(0)
        self.pages.setCurrentWidget(self.collection_page)
        self.discover.update_visibility()
        self.status.setText("" if parts else "No hay títulos disponibles para esta saga.")

    def leave_collection(self, kind=None):
        context = self.collection_context
        if context is None:
            return
        self.discover.open_media_filters(kind or context.get("visible_kind", context["kind"]), {})
        self.load_catalog("")
        self.collection_context = None

    def back_from_collection(self):
        if not self.collection_context or self.timer.isActive():
            return
        context = self.collection_context
        self.collection_context = context["previous"]
        if self.collection_context:
            self.display_collection(self.collection_context)
        self.return_page = context["return_page"]
        self.detail_item = context["origin"]
        page = self.series_page if context["kind"] == "tv" else self.movie_page
        self.open_detail(self.detail_item, page)

    def show_title(self, card):
        if self.timer.isActive():
            return
        current_page = self.pages.currentWidget()
        if current_page not in (self.series_page, self.movie_page):
            self.return_page = current_page
        self.status.clear()
        item = card.data(Qt.ItemDataRole.UserRole)
        if not item:
            return
        if not item.get("id"):
            self.show_local_title(item)
            return
        page = self.movie_page if item["media_type"] == "movie" else self.series_page
        if current_page == page and self.detail_item.get("id") == item["id"]:
            return
        self.detail_item = item
        self.open_detail(item, page)

    def show_local_title(self, item):
        token = self.preferences.catalog_token
        kind = item["media_type"]
        page = self.movie_page if kind == "movie" else self.series_page

        def display(match):
            self.detail_item = match or item
            self.open_detail(self.detail_item, page)

        key = kind, normalize(title(item)), year(item)
        self.queue_library_metadata()
        job = self.local_metadata_jobs.get(key)
        if job:
            def use_record(record):
                self.register_local_metadata(key, record)
                display(self.local_metadata.get(key))

            def lookup_local():
                try:
                    return job.result()
                except (ServiceError, OSError, ValueError, KeyError, TypeError) as error:
                    record_error("Datos de títulos de la biblioteca", error)
                    return None

            self.run("Cargando datos de la biblioteca…", lookup_local, use_record, page_loading=True)
            return
        if self.local_metadata.get(key):
            display(self.local_metadata[key])
            return
        if token and key not in self.library_identifiers:
            def lookup():
                return Catalog(token, self.stop_event).find_exact(kind, title(item), year(item))

            self.run("Buscando la ficha en TMDB…", lookup, display, page_loading=True)
        else:
            display(None)

    def open_detail(self, item, page):
        page.set_backdrop(b"")
        page.show_media(item)
        self.mark_detail_availability(item)
        self.show_poster(item)
        movie = item["media_type"] == "movie"
        resolved = bool(item.get("id"))
        self.cast_view.clear()
        self.recommendations.clear()
        self.cast_section.hide()
        self.recommendations_section.hide()
        self.recommendations.carousel_heading.setText("Películas similares" if movie else "Series similares")
        page.attach_sections(self.cast_section, self.recommendations_section)
        page.set_cast_available(False)
        if movie:
            page.download_button.setVisible(resolved)
            self.show_movie_franchise(item.get("id"))
        else:
            self.series_page.reset_seasons()
            self.series_page.set_automatic(resolved and self.preferences.auto_download)
            self.show_series_collection(item.get("id"))
        self.pages.setCurrentWidget(page)
        page.verticalScrollBar().setValue(0)
        if not resolved:
            self.status.setText("Título de la biblioteca local sin ficha asociada en TMDB.")
            return
        key = self.local_record_key(item)
        record = self.local_records.get(key)
        token = self.preferences.catalog_token
        if record:
            data, path = record
            self.show_detail((data["item"], read_local_image(path, "backdrop")), page)
            if (not movie and token and "aggregate_credits" not in data["item"]
                    and key not in self.local_metadata_jobs):
                catalog = Catalog(token, self.stop_event)
                self.local_metadata_jobs[key] = self.metadata_executor.submit(
                    load_local_metadata, key, [path.parent.parent], catalog, title(item), self.stop_event,
                    refresh_cast=True,
                )
                self.local_metadata_job_ids[key] = data["item"]["id"] if key in self.library_identifiers else None
                self.library_timer.start()
            return
        cached = self.online_details.get((item["media_type"], item["id"]))
        if cached:
            self.show_online_detail(cached, page, token)
        else:
            self.run(
                "Cargando ficha de TMDB…",
                lambda: fetch_details(Catalog(token, self.stop_event), item),
                lambda details: self.show_online_detail(details, page, token),
                page_loading=True,
            )

    def show_online_detail(self, item, page, token):
        self.online_details[item["media_type"], item["id"]] = item
        if len(self.online_details) > 24:
            self.online_details.pop(next(iter(self.online_details)))
        path = image_path(item.get("backdrop_path"))
        backdrop = self.detail_backdrops.get(path, b"")
        if path and not backdrop and (not self.detail_backdrop_job or self.detail_backdrop_job[0] != path):
            if self.detail_backdrop_job:
                self.detail_backdrop_job[1].cancel()
            self.detail_backdrop_job = (path, self.discover_executor.submit(fetch_image, path, "w1280"))
            self.artwork_timer.start()
        self.show_detail((item, backdrop), page)
        matching = self.inventory.matching(item) if page == self.movie_page else []
        if matching and token:
            entry = matching[0]
            key = entry.kind, normalize(entry.title), entry.year
            folders = sorted({match.path.parent for match in matching
                              if (normalize(match.title), match.year) == key[1:]})
            previous = self.local_metadata_jobs.get(key)

            def load_selected():
                if previous:
                    # Espera a que termine el guardado previo para que prevalezca la ficha seleccionada.
                    try:
                        previous.result()
                    except (ServiceError, OSError, KeyError, TypeError, ValueError):
                        pass
                return load_local_metadata(
                    key, folders, Catalog(token, self.stop_event), entry.title, self.stop_event,
                    selected=item, details=item,
                )

            self.local_metadata_jobs[key] = self.metadata_executor.submit(load_selected)
            self.local_metadata_job_ids[key] = self.library_identifiers.get(key)
            self.library_timer.start()

    def show_detail(self, result, page):
        item, backdrop = result
        self.detail_item = item
        page.show_media(item)
        if page == self.movie_page:
            movie_id = item["id"]
            token = self.preferences.catalog_token
            if token and movie_id not in self.movie_franchises and movie_id not in self.movie_franchise_jobs:
                self.movie_franchise_jobs[movie_id] = self.discover_executor.submit(
                    load_franchise, Catalog(token, self.stop_event), item,
                )
                self.library_timer.start()
            self.show_movie_franchise(movie_id)
        if page == self.series_page:
            page.show_seasons(item.get("seasons", []))
            series_id = item["id"]
            token = self.preferences.catalog_token
            if token and series_id not in self.series_collections and series_id not in self.series_collection_jobs:
                self.series_collection_jobs[series_id] = self.discover_executor.submit(
                    load_franchise, Catalog(token, self.stop_event), item,
                )
                self.library_timer.start()
        self.mark_detail_availability(item)
        page.set_backdrop(backdrop)
        self.show_poster(item)
        self.render_main_cast(item, page)
        related = item.get("similar", {}).get("results") or item.get("recommendations", {}).get("results", [])
        recommendations = [
            {**candidate, "media_type": item["media_type"]}
            for candidate in related
            if candidate["id"] != item["id"]
        ]
        self.fill_cards(self.recommendations, recommendations)
        self.recommendations_section.setVisible(bool(recommendations))
        if page == self.series_page and page.selected_season is not None:
            self.load_episodes(page.selected_season)

    def render_main_cast(self, item, page):
        self.cast_view.clear()
        cast = main_cast(item)
        movie = page == self.movie_page
        for person in cast:
            path = image_path(person.get("profile_path"))
            label = "\n".join(filter(None, (person["name"], person.get("character"))))
            card = QListWidgetItem(portrait_icon(self.artwork.get(path), rectangular=True), label)
            card.setData(Qt.ItemDataRole.UserRole, path)
            card.setData(Qt.ItemDataRole.UserRole + 1, person.get("id"))
            media = "películas" if movie else "series"
            card.setData(Qt.ItemDataRole.AccessibleTextRole, f"Ver {media} de {person['name']}")
            card.setToolTip(escape(label).replace("\n", "<br>"))
            self.cast_view.addItem(card)
            self.queue_artwork(path)
        self.cast_section.setVisible(bool(cast))
        page.set_cast_available(bool(cast))

    def load_episodes(self, season):
        series_id = self.detail_item["id"]
        record = self.local_record(self.detail_item)
        if record and str(season) in record[0]["seasons"]:
            self.series_page.show_episodes(season, record[0]["seasons"][str(season)])
            return
        token = self.preferences.catalog_token
        self.series_page.episode_status.setText("Cargando episodios…")
        key = series_id, season
        if key not in self.episode_jobs:
            self.episode_jobs[key] = self.discover_executor.submit(
                lambda: Catalog(token, self.stop_event).get(f"tv/{series_id}/season/{season}")["episodes"],
            )
            self.library_timer.start()

    def update_episode_jobs(self):
        for key, job in tuple(self.episode_jobs.items()):
            if not job.done():
                continue
            del self.episode_jobs[key]
            series_id, season = key
            if (self.pages.currentWidget() != self.series_page or not self.detail_item
                    or self.detail_item.get("id") != series_id):
                continue
            selected = season == self.series_page.selected_season
            try:
                episodes = job.result()
            except (ServiceError, OSError, KeyError, TypeError, ValueError) as error:
                if selected:
                    self.series_page.episode_status.setText(str(error) if isinstance(error, ServiceError)
                                                           else "No se pudieron cargar los episodios.")
                continue
            if selected:
                self.series_page.episode_status.clear()
            self.series_page.show_episodes(season, episodes)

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

        inventory = self.inventory
        def find():
            if any((episode is None or (entry.season, entry.episode) == episode) and entry.path.is_file()
                   for entry in inventory.matching(item)):
                raise ServiceError("El archivo ya está en la biblioteca.")
            mule = Mule(preferences.mule_url, preferences.mule_password, self.stop_event)
            marker = f"S{episode[0]:02}E{episode[1]:02}" if episode else year(item)
            transfers = mule.downloads()
            if episode in self.automatic.queued_media(preferences.mule_url, item, transfers):
                raise ServiceError("El archivo ya está en la cola de aMule.")
            ranked = mule.find_media(
                item, episode, preferences.network, preferences.language, preferences.resolution,
                exclude={row["hash"].lower() for row in transfers if row.get("status") != "completed"},
                allow_redownload=True,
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
                self.manual_requests[request_key].update(state="Enviada a aMule", result=None, hash=row["hash"].lower())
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

    def apply_library_entries(self, scan, additions):
        entries = {entry.path: entry for entry in scan.entries}
        entries.update((entry.path, entry) for entry in additions)
        result = LibraryScan(list(entries.values()), scan.unreadable)
        changed = result != self.library_result
        job = self.library_index_job
        retry = job is not None and job.done() and not job.cancelled() and not job.result()
        if not changed and not retry:
            return
        if changed:
            self.library_result = result
            self.inventory = LibraryInventory(result.entries)
        if self.library_scan_locations and not self.stop_event.is_set():
            if job is not None:
                job.cancel()
            self.library_index_job = self.library_index_executor.submit(
                self.persist_library_index, self.library_scan_locations, result,
            )

    def persist_library_index(self, locations, result):
        try:
            save_library_index(self.library_index_path, locations, result)
        except OSError as error:
            record_error("Guardado del índice de la biblioteca", error)
            return False
        return True

    def update_incorporated_files(self):
        additions = {}
        changed_queue = False
        while not self.organizer.incorporated.empty():
            server, digest, root, entry = self.organizer.incorporated.get_nowait()
            if server == self.preferences.mule_url.rstrip("/") + "/api/v1/":
                changed_queue |= self.queue_rows.pop(digest, None) is not None
            if (root, entry.kind) in self.preferences.library_locations:
                additions[entry.path] = entry
        if self.pages.currentWidget() == self.queue_page and (
            changed_queue or self.organizer.moving is not self.shown_move
        ):
            self.render_downloads()
        if not additions:
            return
        if self.library_job is not None:
            self.library_additions.update(additions)
        self.apply_library_entries(self.library_result or LibraryScan([], 0), additions.values())
        self.queue_library_metadata()
        if self.pages.currentWidget() == self.settings_page:
            self.render_library()
        if self.pages.currentWidget() == self.available_page:
            self.show_available()
        self.refresh_availability()

    def update_organization(self):
        if self.stop_event.is_set():
            return
        self.update_incorporated_files()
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
                self.update_incorporated_files()
                self.organization_status.setText(f"Trasladados a la biblioteca: {', '.join(moved)}")
            if problems:
                self.organization_status.setText("\n".join(problems))
            return
        if self.organization_requested or time.monotonic() >= self.next_organization:
            self.organization_requested = False
            self.organizer_job = self.organizer_executor.submit(self.organizer.organize, self.preferences)

    def closeEvent(self, event):
        if self.workers_stopped.is_set():
            super().closeEvent(event)
            return
        event.ignore()
        if self.stop_event.is_set():
            return
        self.stop_event.set()
        self.controls.setEnabled(False)
        self.status.setText("Cerrando MuleHub. Cancelando operaciones en segundo plano…")
        for timer in (self.timer, self.artwork_timer, self.library_timer, self.organizer_timer,
                      self.discover.timer, self.discover.debounce, self.discover.loading_motion,
                      self.automatic_timer, self.update_timer):
            timer.stop()
        executors = (
            self.executor, self.artwork_executor, self.library_executor, self.metadata_executor, self.discover_executor,
            self.library_scan_executor, self.organizer_executor, self.automatic_executor,
            self.manual_executor, self.queue_executor,
        )
        for executor in executors:
            executor.shutdown(wait=False, cancel_futures=True)
        self.library_index_executor.shutdown(wait=False)

        def wait_workers():
            for executor in executors:
                executor.shutdown(wait=True)
            self.library_index_executor.shutdown(wait=True)
            self.workers_stopped.set()

        Thread(target=wait_workers, name="mulehub-shutdown").start()
        self.shutdown_timer.start()

    def finish_shutdown(self):
        if self.workers_stopped.is_set():
            self.shutdown_timer.stop()
            self.close()


if __name__ == "__main__":
    QLoggingCategory.setFilterRules(
        "qt.multimedia.ffmpeg.info=false\n"
        "qt.multimedia.ffmpeg.mediadataholder.info=false"
    )
    application = QApplication(sys.argv)
    application.setApplicationVersion(VERSION)
    window = Window()
    signal.signal(signal.SIGINT, lambda _signal, _frame: QTimer.singleShot(0, window.close))
    window.showMaximized()
    sys.exit(application.exec())
