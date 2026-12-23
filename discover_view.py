from PySide6.QtCore import QLocale, QObject, QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from diagnostics import record_error
from discover_catalog import DiscoverCatalog, PERSON_ROLES
from discover_motion import LOADING_ROLE
from library_metadata import library_filter_options
from services import ServiceError, title, year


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
        self.genres = QListWidget()
        self.genres.setAccessibleName("Géneros")
        self.genres.setFixedHeight(146)
        self.year = QSpinBox()
        self.year.setRange(999, 9999)
        self.year.setSpecialValueText("Cualquier año")
        self.rating = QDoubleSpinBox()
        self.rating.setRange(0, 10)
        self.rating.setDecimals(1)
        self.rating.setSingleStep(.1)
        self.rating.setSpecialValueText("Cualquier valoración")
        self.audio = QComboBox()
        self.country = QComboBox()
        self.order = QComboBox()
        for value, text in (("popularity", "Popularidad"), ("rating", "Valoración"),
                            ("date", "Fecha de estreno"), ("title", "Título")):
            self.order.addItem(text, value)
        for name, field in (("Géneros", self.genres), ("Año de estreno", self.year),
                            ("Valoración mínima", self.rating), ("Idioma original", self.audio),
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
        self.genres.clear()
        genres = values.get("genre", "").split("|")
        for genre in metadata["genres"]:
            item = QListWidgetItem(genre["name"])
            item.setData(Qt.ItemDataRole.UserRole, str(genre["id"]))
            item.setCheckState(Qt.CheckState.Checked if str(genre["id"]) in genres else Qt.CheckState.Unchecked)
            self.genres.addItem(item)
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
        self.year.setValue(int(values.get("year", 999)))
        self.rating.setValue(float(values.get("rating", 0)))
        self.order.setCurrentIndex(max(0, self.order.findData(values.get("sort", "popularity"))))

    def values(self, default_sort="popularity"):
        selected = [self.genres.item(index) for index in range(self.genres.count())]
        order = self.order.currentData()
        fields = {
            "genre": "|".join(item.data(Qt.ItemDataRole.UserRole) for item in selected
                              if item.checkState() == Qt.CheckState.Checked),
            "year": str(self.year.value()) if self.year.value() > 999 else "",
            "rating": str(self.rating.value()) if self.rating.value() else "",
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
        views = (*self.window.shelves, self.window.results)
        for view in views:
            first = view.item(0)
            if view.isVisible() and first and first.data(LOADING_ROLE):
                view.viewport().update()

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
                        if self.result_page == 1:
                            self.window.results.clear()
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
        else:
            heading = "Resultados de búsqueda"
        self.window.results_heading.setText(heading)
        if self.term or self.filters:
            self.entries.clear()
            self.result_page = 1
            self.empty_pages = 0
            self.auto_paused = False
            self.window.results.clear()
            self.window.style_discover_cards(self.window.results)
            self.window.pages.setCurrentWidget(self.window.search_page)
            self.has_more = True
            self.load_more()
            return
        self.window.pages.setCurrentWidget(self.window.catalog_page)
        kind = self.media
        catalog = self.catalog
        if ("discover", kind) in self.window.catalog_pages:
            self.window.render_shelves(self.window.catalog_pages["discover", kind], discover=True)
            return
        self.window.render_shelves([], discover=True)
        self.window.add_discover_placeholder()
        self.window.status.setText("Cargando catálogo de TMDB…")
        def failed():
            status = self.window.status.text()
            self.window.render_shelves([], discover=True)
            self.window.status.setText(status)

        self.submit("sections", lambda: catalog.sections(kind), lambda sections: self.load_shelves(kind, sections), failed)

    def load_shelves(self, kind, sections):
        catalog = self.catalog
        self.window.render_shelves([], discover=True)
        rows = {}
        for section, label in sections:
            view = self.window.add_discover_shelf(label)
            self.window.add_discover_placeholder(view)

            def loaded(items, key=section, target=view):
                rows[key] = [{**item, "media_type": kind} for item in items]
                target.clear()
                self.window.fill_cards(target, rows[key])
                if len(rows) == len(sections):
                    self.window.catalog_pages["discover", kind] = [(name, rows[key]) for key, name in sections]
                    self.window.status.clear()

            def unavailable(target=view):
                target.clear()
                item = QListWidgetItem("Categoría no disponible")
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                target.addItem(item)

            self.submit(f"shelf-{section}", lambda key=section: catalog.shelf(kind, key), loaded, unavailable)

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

    def load_at_scroll_edge(self, value):
        if not self.can_load_more() or self.auto_paused:
            return
        view = self.window.results
        maximum = view.verticalScrollBar().maximum()
        if maximum and value >= maximum - view.gridSize().height() // 2:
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
        self.window.status.setText("Buscando títulos en TMDB…")
        if self.result_page == 1:
            self.window.results.clear()
            self.window.add_discover_placeholder(self.window.results)

        def loaded(payload):
            previous_count = len(self.entries)
            for item in payload["results"]:
                self.entries[item["id"]] = {**item, "media_type": kind}
            values = list(self.entries.values())
            if self.term:
                order = self.filters.get("sort", "popularity")
                key = {"date": "release_date" if kind == "movie" else "first_air_date",
                       "rating": "vote_average", "popularity": "popularity"}.get(order)
                values.sort(key=(lambda item: title(item).casefold()) if order == "title"
                            else (lambda item: item.get(key) or ("" if order == "date" else 0)),
                            reverse=order != "title")
            view = self.window.results
            scroll = view.verticalScrollBar()
            position = scroll.value()
            with QSignalBlocker(scroll):
                view.setUpdatesEnabled(False)
                try:
                    view.clear()
                    self.window.fill_cards(view, values)
                    view.doItemsLayout()
                    scroll.setValue(position)
                finally:
                    view.setUpdatesEnabled(True)
            self.has_more = self.result_page < min(500, payload["total_pages"])
            self.result_page += 1
            self.empty_pages = self.empty_pages + 1 if len(values) == previous_count else 0
            self.auto_paused = self.has_more and self.empty_pages >= 3
            self.more.setText("Cargar más")
            self.more.setVisible(self.auto_paused)
            if self.auto_paused:
                status = "Las últimas páginas no contienen más coincidencias. Puedes seguir buscando."
            elif values:
                status = f"Resultados cargados: {len(values)}."
            elif self.has_more:
                status = "Buscando más coincidencias…"
            else:
                status = "No hay títulos que coincidan."
            self.window.status.setText(status)
            if self.has_more and not self.auto_paused and len(values) == previous_count:
                QTimer.singleShot(0, self.load_more)
            else:
                QTimer.singleShot(0, self.fill_result_viewport)

        self.submit("results", lambda: catalog.results(kind, query), loaded)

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
