from datetime import date

from PySide6.QtCore import QLocale, QObject, QPoint, QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel,
    QMenu, QPushButton, QScrollArea, QVBoxLayout, QWidget, QWidgetAction,
)

from diagnostics import record_error
from discover_catalog import DiscoverCatalog, PERSON_ROLES
from discover_motion import LOADING_ROLE
from library_metadata import library_filter_options
from services import ServiceError, title, year


COMBINED_TV_GENRE_NAMES = {
    10759: "Acción y aventura",
    10765: "Ciencia ficción y fantasía",
    10768: "Guerra y política",
}


class GenreComboBox(QComboBox):
    def __init__(self):
        super().__init__()
        self.addItem("Cualquier género")
        self.setAccessibleName("Seleccionar géneros")
        self.menu = QMenu(self)

    def showPopup(self):
        self.menu.setMinimumWidth(self.width())
        self.menu.popup(self.mapToGlobal(QPoint(0, self.height())))


class GenrePicker(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        self.trigger = GenreComboBox()
        self.clear = QPushButton("×")
        self.clear.setAccessibleName("Quitar todos los géneros")
        self.clear.setToolTip("Quitar todos los géneros")
        self.clear.clicked.connect(self.clear_selection)
        header.addWidget(self.trigger, 1)
        header.addWidget(self.clear)
        layout.addLayout(header)
        self.chips = QVBoxLayout()
        self.chips.setSpacing(4)
        layout.addLayout(self.chips)
        self.options = {}
        self.refresh_chips()

    def populate(self, genres, selected):
        self.trigger.menu.clear()
        self.options.clear()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(220)
        scroll.setFixedHeight(min(260, max(44, len(genres) * 32)))
        choices = QWidget()
        layout = QVBoxLayout(choices)
        for genre in genres:
            key = str(genre["id"])
            name = COMBINED_TV_GENRE_NAMES.get(int(key), genre["name"])
            option = QCheckBox(name.replace("&", "&&"))
            option.setChecked(key in selected)
            option.toggled.connect(self.refresh_chips)
            self.options[key] = option
            layout.addWidget(option)
        layout.addStretch()
        scroll.setWidget(choices)
        action = QWidgetAction(self.trigger.menu)
        action.setDefaultWidget(scroll)
        self.trigger.menu.addAction(action)
        self.trigger.setEnabled(bool(genres))
        self.refresh_chips()

    def selected(self):
        return [key for key, option in self.options.items() if option.isChecked()]

    def clear_selection(self):
        for option in self.options.values():
            with QSignalBlocker(option):
                option.setChecked(False)
        self.refresh_chips()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self.refresh_chips()

    def refresh_chips(self):
        while self.chips.count():
            row = self.chips.takeAt(0).layout()
            while row.count():
                widget = row.takeAt(0).widget()
                if widget:
                    widget.hide()
                    widget.deleteLater()
        selected = self.selected()
        self.trigger.setItemText(0, "Elegir géneros" if selected else "Cualquier género")
        self.clear.setVisible(bool(selected))
        row = None
        used = 0
        for key in selected:
            option = self.options[key]
            chip = QPushButton(f"{option.text()}  ×")
            chip.setAccessibleName(f"Quitar {option.text().replace('&&', '&')}")
            chip.clicked.connect(lambda _checked, checkbox=option: checkbox.setChecked(False))
            width = chip.sizeHint().width() + 4
            if row is None or used + width > self.width():
                row = QHBoxLayout()
                row.setSpacing(4)
                self.chips.addLayout(row)
                row.addStretch()
                used = 0
            row.insertWidget(row.count() - 1, chip)
            used += width


class DiscoverFilters(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setObjectName("discoverFilters")
        self.setWidgetResizable(True)
        self.setFixedWidth(285)
        self.content = QWidget()
        self.setWidget(self.content)
        layout = QVBoxLayout(self.content)
        header = QHBoxLayout()
        heading = QLabel("Filtros")
        heading.setObjectName("sectionTitle")
        header.addWidget(heading, 1)
        close = QPushButton("×")
        close.setAccessibleName("Cerrar filtros")
        close.clicked.connect(self.hide)
        header.addWidget(close)
        layout.addLayout(header)
        fields = QFormLayout()
        fields.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        self.genres = GenrePicker()
        self.year = QComboBox()
        self.year.setAccessibleName("Año de estreno")
        self.audio = QComboBox()
        self.country = QComboBox()
        self.order = QComboBox()
        for value, text in (("popularity", "Popularidad"), ("rating", "Valoración"),
                            ("votes", "Número de votos"),
                            ("date", "Fecha de estreno"), ("title", "Título")):
            self.order.addItem(text, value)
        for name, field in (("Géneros", self.genres), ("Año de estreno", self.year),
                            ("Idioma original", self.audio),
                            ("País de origen", self.country), ("Ordenar por", self.order)):
            fields.addRow(name, field)
        layout.addLayout(fields)
        self.reset = QPushButton("Restablecer")
        self.apply = QPushButton("Aplicar filtros")
        self.apply.setObjectName("discoverAction")
        layout.addWidget(self.reset)
        layout.addWidget(self.apply)
        layout.addStretch()
        self.hide()

    def populate(self, metadata, values):
        self.genres.populate(metadata["genres"], set(values.get("genre", "").split("|")))
        for field, key, label, rows, code in (
            (self.audio, "audio", "Cualquier idioma", metadata["languages"], "iso_639_1"),
            (self.country, "country", "Cualquier país", metadata["countries"], "iso_3166_1"),
        ):
            field.clear()
            field.addItem(label, "")
            names = [
                ("Cingalés" if code == "iso_639_1" and row[code] == "si"
                 else row.get("native_name") or row["english_name"], row[code])
                for row in rows
            ]
            for name, value in sorted(names):
                field.addItem(name, value)
            field.setCurrentIndex(max(0, field.findData(values.get(key, ""))))
        selected_year = values.get("year", "")
        self.year.clear()
        self.year.addItem("Cualquier año", "")
        for release_year in range(date.today().year, 1873, -1):
            self.year.addItem(str(release_year), str(release_year))
        self.year.setCurrentIndex(max(0, self.year.findData(selected_year)))
        self.order.setCurrentIndex(max(0, self.order.findData(values.get("sort", "popularity"))))

    def values(self, default_sort="popularity"):
        order = self.order.currentData()
        fields = {
            "genre": "|".join(self.genres.selected()),
            "year": self.year.currentData(),
            "audio": self.audio.currentData(), "country": self.country.currentData(),
            "sort": order if order != default_sort else "",
        }
        return {key: value for key, value in fields.items() if value}


class DiscoverView(QObject):
    def __init__(self, window, icon):
        super().__init__(window)
        self.window = window
        self.media = "movie"
        self.filters = {}
        self.library_filters = {"movie": {}, "tv": {}}
        self.person_name = ""
        self.catalog = None
        self.metadata = {}
        self.jobs = {}
        self.result_page = 1
        self.has_more = False
        self.auto_paused = False
        self.empty_pages = 0
        self.entries = {}
        self.timer = QTimer(self, interval=100)
        self.timer.timeout.connect(self.update)
        self.loading_motion = QTimer(self, interval=55)
        self.loading_motion.timeout.connect(self.animate_loading)
        self.debounce = QTimer(self, interval=350, singleShot=True)
        self.debounce.timeout.connect(self.refresh)
        window.query.textEdited.connect(self.schedule_search)

        self.button = QPushButton()
        self.button.setObjectName("discoverAction")
        self.button.setIcon(icon("settings"))
        self.button.setAccessibleName("Filtros")
        self.button.setToolTip("Filtros")
        self.button.clicked.connect(self.toggle_filters)
        self.panel = DiscoverFilters()
        self.panel.apply.clicked.connect(self.apply_filters)
        self.panel.reset.clicked.connect(self.reset_filters)
        self.selector = QWidget()
        self.selector.setObjectName("discoverSelector")
        layout = QHBoxLayout(self.selector)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch()
        self.group = QButtonGroup(self)
        self.content_buttons = {}
        for media, name in (("movie", "Películas"), ("tv", "Series")):
            option = QPushButton(icon(media), name)
            option.setObjectName("discoverChoice")
            option.setCheckable(True)
            option.setChecked(media == self.media)
            option.clicked.connect(lambda _checked, kind=media: self.change_kind(kind))
            self.group.addButton(option)
            self.content_buttons[media] = option
            layout.addWidget(option)
        layout.addStretch()
        self.more = QPushButton("Cargar más")
        self.more.setObjectName("discoverAction")
        self.more.clicked.connect(self.load_more)
        self.more.hide()
        self.clear_person = QPushButton("Quitar filtro")
        self.clear_person.clicked.connect(self.remove_person)
        self.clear_person.hide()
        window.pages.currentChanged.connect(self.update_visibility)
        window.results.verticalScrollBar().valueChanged.connect(self.load_at_scroll_edge)

    def active(self):
        return self.window.kind == "" and self.window.pages.currentWidget() in (
            self.window.catalog_page, self.window.search_page,
        )

    def update_visibility(self, *_):
        active = self.active()
        self.panel.hide()
        context = self.window.collection_context
        collection = context is not None and self.window.pages.currentWidget() == self.window.collection_page
        self.selector.setVisible(active or collection)
        selected = context.get("visible_kind", context["kind"]) if collection else self.media
        self.content_buttons[selected].setChecked(True)
        self.button.setVisible(active or self.in_library())
        if not active:
            self.panel.hide()
            self.debounce.stop()
            self.timer.stop()
            self.loading_motion.stop()
        else:
            if self.jobs:
                self.timer.start()
                self.loading_motion.start()
            QTimer.singleShot(0, self.window.queue_visible_discover_artwork)

    def schedule_search(self):
        if self.active():
            self.debounce.start()

    def change_kind(self, kind):
        if self.window.pages.currentWidget() == self.window.collection_page:
            context = self.window.collection_context
            if context is not None and kind != context.get("visible_kind", context["kind"]):
                if any(part.get("media_type") == kind for part in context["data"].get("parts", [])):
                    self.window.display_collection({**context, "visible_kind": kind})
                else:
                    self.window.leave_collection(kind)
            return
        if kind != self.media:
            self.media = kind
            self.panel.hide()
            self.refresh()

    def open_media_filters(self, kind, criteria, person_name=""):
        self.media = kind
        self.content_buttons[kind].setChecked(True)
        self.filters = criteria.copy()
        self.person_name = person_name
        self.panel.hide()

    def remove_person(self):
        for role in PERSON_ROLES:
            self.filters.pop(role, None)
        self.person_name = ""
        self.refresh()

    def submit(self, key, function, callback, on_error=None):
        if key in self.jobs:
            return
        self.jobs[key] = self.window.discover_executor.submit(function), callback, on_error
        self.timer.start()
        self.loading_motion.start()

    def animate_loading(self):
        for view in self.window.shelves:
            first = view.item(0)
            if view.isVisible() and first and first.data(LOADING_ROLE):
                view.viewport().update()
        if "results" in self.jobs and self.window.results.isVisible():
            self.window.results.viewport().update()

    def remove_result_placeholders(self):
        view = self.window.results
        while view.count() and view.item(view.count() - 1).data(LOADING_ROLE):
            view.takeItem(view.count() - 1)

    def update(self):
        for key, (future, callback, on_error) in tuple(self.jobs.items()):
            if not future.done():
                continue
            if key not in self.jobs:
                continue
            del self.jobs[key]
            try:
                value = future.result()
            except (ServiceError, OSError, ValueError, KeyError) as error:
                record_error("Consulta de Descubrir", error)
                if self.active():
                    self.window.status.setText(str(error))
                    if on_error:
                        on_error()
                    if key == "results":
                        self.auto_paused = True
                        self.remove_result_placeholders()
                        self.more.setText("Reintentar")
                        self.more.show()
                continue
            if self.active():
                callback(value)
        if not self.jobs:
            self.timer.stop()
            self.loading_motion.stop()

    def refresh(self):
        self.debounce.stop()
        if not self.active():
            return
        for key, (future, _, _) in tuple(self.jobs.items()):
            if key != "filters":
                future.cancel()
                del self.jobs[key]
        token = self.window.preferences.catalog_token
        if not token:
            self.window.status.setText("Configura el token de lectura de TMDB en Ajustes.")
            return
        if self.catalog is None or self.catalog.token != token:
            self.catalog = DiscoverCatalog(token, self.window.stop_event)
            self.metadata.clear()
        self.term = self.window.query.text().strip()
        self.more.hide()
        self.has_more = False
        self.clear_person.setVisible(bool(self.person_name))
        label = "Películas" if self.media == "movie" else "Series"
        if self.filters.get("director"):
            heading = f"{label} dirigidas por {self.person_name}"
        elif self.person_name:
            heading = f"{label} de {self.person_name}"
        elif self.term or self.filters:
            heading = "Resultados de búsqueda"
        else:
            heading = f"{label} populares"
        self.window.results_heading.setText(heading)
        self.entries.clear()
        self.result_page = 1
        self.empty_pages = 0
        self.auto_paused = False
        self.window.results.clear()
        self.window.style_discover_cards(self.window.results)
        self.window.pages.setCurrentWidget(self.window.search_page)
        self.has_more = True
        self.load_more()

    def can_load_more(self):
        return (self.active() and self.window.pages.currentWidget() == self.window.search_page
                and self.has_more and "results" not in self.jobs
                and not self.window.stop_event.is_set() and not self.debounce.isActive())

    def fill_result_viewport(self):
        if not self.can_load_more() or self.auto_paused:
            return
        view = self.window.results
        cell = view.gridSize()
        columns = max(1, view.viewport().width() // cell.width())
        rows = max(1, (view.viewport().height() + cell.height() - 1) // cell.height())
        if len(self.entries) < max(21, columns * rows):
            self.load_more()
        else:
            self.load_at_scroll_edge(view.verticalScrollBar().value())

    def load_at_scroll_edge(self, value):
        if not self.can_load_more() or self.auto_paused:
            return
        view = self.window.results
        maximum = view.verticalScrollBar().maximum()
        if maximum and value >= maximum - view.viewport().height():
            self.load_more()

    def load_more(self):
        if not self.catalog or not self.can_load_more():
            return
        if self.auto_paused:
            self.auto_paused = False
            self.empty_pages = 0
        kind, catalog = self.media, self.catalog
        query = {"q": self.term, "page": str(self.result_page), **self.filters}
        self.more.hide()
        self.window.status.setText("Buscando títulos en TMDB…" if self.term or self.filters
                                   else "Cargando títulos populares de TMDB…")
        def loaded(payload):
            added = []
            for item in payload["results"]:
                if item["id"] not in self.entries:
                    entry = {**item, "media_type": kind}
                    self.entries[item["id"]] = entry
                    added.append(entry)
            view = self.window.results
            scroll = view.verticalScrollBar()
            position = scroll.value()
            with QSignalBlocker(scroll):
                self.remove_result_placeholders()
                if self.term and added:
                    values = list(self.entries.values())
                    order = self.filters.get("sort", "popularity")
                    key = {"date": "release_date" if kind == "movie" else "first_air_date",
                           "rating": "vote_average", "votes": "vote_count", "popularity": "popularity"}.get(order)
                    values.sort(key=(lambda item: title(item).casefold()) if order == "title"
                                else (lambda item: item.get(key) or ("" if order == "date" else 0)),
                                reverse=order != "title")
                    new_ids = {item["id"] for item in added}
                    for row, item in enumerate(values):
                        if item["id"] in new_ids:
                            view.insertItem(row, self.window.make_catalog_card(view, item))
                    QTimer.singleShot(0, self.window.queue_visible_discover_artwork)
                elif added:
                    self.window.fill_cards(view, added)
                view.doItemsLayout()
                scroll.setValue(position)
            self.has_more = self.result_page < min(500, payload["total_pages"])
            self.result_page += 1
            self.empty_pages = 0 if added else self.empty_pages + 1
            self.auto_paused = self.has_more and self.empty_pages >= 3
            self.more.setText("Cargar más")
            self.more.setVisible(self.auto_paused)
            if self.auto_paused:
                status = "Las últimas páginas no contienen más coincidencias. Puedes seguir buscando."
            elif self.entries:
                status = f"Resultados cargados: {len(self.entries)}."
            elif self.has_more:
                status = "Buscando más coincidencias…"
            else:
                status = "No hay títulos que coincidan."
            self.window.status.setText(status)
            if self.has_more and not self.auto_paused and not added:
                QTimer.singleShot(0, self.load_more)
            else:
                QTimer.singleShot(0, self.fill_result_viewport)

        self.submit("results", lambda: catalog.results(kind, query), loaded)
        view = self.window.results
        columns = max(1, view.viewport().width() // max(1, view.gridSize().width()))
        rows = view.viewport().height() // max(1, view.gridSize().height()) + 2
        self.window.add_discover_placeholder(view, columns * rows)

    def toggle_filters(self):
        if self.panel.isVisible():
            self.panel.hide()
            return
        if self.in_library():
            self.populate_library_filters(self.library_filters[self.window.kind])
            self.panel.show()
            return
        if self.catalog is None:
            self.window.status.setText("Configura el token de lectura de TMDB en Ajustes.")
            return
        kind, catalog = self.media, self.catalog
        if kind in self.metadata:
            self.panel.populate(self.metadata[kind], self.filters)
            self.panel.show()
            return
        self.window.status.setText("Cargando filtros de TMDB…")

        def loaded(metadata):
            self.metadata[kind] = metadata
            if self.active() and self.media == kind:
                self.window.status.clear()
                self.toggle_filters()

        self.submit("filters", lambda: catalog.metadata(kind), loaded)

    def apply_filters(self):
        if self.in_library():
            self.library_filters[self.window.kind] = self.panel.values(default_sort="title")
            self.panel.hide()
            self.window.show_available()
            return
        people = {role: self.filters[role] for role in PERSON_ROLES if role in self.filters}
        self.filters = {**self.panel.values(), **people}
        self.panel.hide()
        self.refresh()

    def reset_filters(self):
        if self.in_library():
            self.populate_library_filters({})
        else:
            self.panel.populate(self.metadata[self.media], {})

    def in_library(self):
        return self.window.pages.currentWidget() == self.window.available_page

    def populate_library_filters(self, values):
        options = library_filter_options(self.window.library_titles(self.window.kind))
        for row in options["languages"]:
            row["native_name"] = QLocale(row["iso_639_1"]).nativeLanguageName()
        self.panel.populate(options, {"sort": "title", **values})
