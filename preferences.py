import json
import os
from dataclasses import dataclass
from os import scandir
from pathlib import Path

from keyring.backends.Windows import WinVaultKeyring, pywintypes
from keyring.errors import KeyringError
from PySide6.QtCore import QDir, QSettings, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QGroupBox, QLabel, QLineEdit, QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)

from diagnostics import SEARCH_RESULTS_LOG
from services import Catalog, Mule, ServiceError, validate_mule_url


NETWORKS = ("global", "kad", "local", "all")
RESOLUTIONS = ("1080p", "720p", "2160p")
DEFAULT_URL = "http://127.0.0.1:4713"


@dataclass(frozen=True)
class Preferences:
    token: str = ""
    password: str = ""
    url: str = ""
    network: str = NETWORKS[0]
    language: str = ""
    resolution: str = RESOLUTIONS[0]
    auto_download: bool = False
    allow_other_languages: bool = False
    save_search_results: bool = False
    library_directory: str = ""
    movies_directory: str = ""
    series_directory: str = ""

    @property
    def library_locations(self):
        return tuple((path, kind) for path, kind in (
            (self.movies_directory, "movie"), (self.series_directory, "tv"),
        ) if path) or (((self.library_directory, ""),) if self.library_directory else ())

    @property
    def catalog_token(self):
        return self.token or os.getenv("TMDB_READ_TOKEN", "").strip()

    @property
    def mule_password(self):
        return self.password or os.getenv("AMULE_PASSWORD", "")

    @property
    def mule_url(self):
        return self.url or os.getenv("AMULE_URL", "").strip() or DEFAULT_URL


class PreferenceStore:
    service = "MuleHub"
    account = "credentials"

    def __init__(self):
        self.settings = QSettings("MuleHub", "MuleHub")
        self.vault = WinVaultKeyring()

    def load(self):
        warning = ""
        try:
            data = self.vault.get_password(self.service, self.account)
            secrets = json.loads(data) if data else {}
            token = secrets.get("token", "")
            password = secrets.get("password", "")
            if not isinstance(token, str) or not isinstance(password, str):
                raise ValueError
        except (KeyringError, OSError, pywintypes.error, ValueError, AttributeError):
            token = password = ""
            warning = "No se pudieron leer las credenciales de Windows."
        network = self.settings.value("network", NETWORKS[0], type=str)
        resolution = self.settings.value("resolution", RESOLUTIONS[0], type=str)
        return Preferences(
            token=token,
            password=password,
            url=self.settings.value("url", "", type=str),
            network=network if network in NETWORKS else NETWORKS[0],
            language=self.settings.value("language", "", type=str),
            resolution=resolution if resolution in RESOLUTIONS else RESOLUTIONS[0],
            auto_download=self.settings.value("auto_download", False, type=bool),
            allow_other_languages=self.settings.value("allow_other_languages", False, type=bool),
            save_search_results=self.settings.value("save_search_results", False, type=bool),
            library_directory=self.settings.value("library_directory", "", type=str),
            movies_directory=self.settings.value("movies_directory", "", type=str),
            series_directory=self.settings.value("series_directory", "", type=str),
        ), warning

    def save(self, preferences, previous):
        if (preferences.token, preferences.password) != (previous.token, previous.password):
            try:
                # Una sola entrada sustituye ambas credenciales, incluso al borrar un campo.
                data = json.dumps({"token": preferences.token, "password": preferences.password})
                self.vault.set_password(self.service, self.account, data)
            except (KeyringError, OSError, pywintypes.error, ValueError):
                raise ServiceError("No se pudieron guardar las credenciales en Windows.") from None
        for key in ("url", "network", "language", "resolution", "auto_download", "allow_other_languages", "save_search_results",
                    "library_directory", "movies_directory", "series_directory"):
            self.settings.setValue(key, getattr(preferences, key))
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            raise ServiceError("Windows no pudo guardar las preferencias de la aplicación.")


class OptionsPage(QWidget):
    saved = Signal(object)

    def __init__(self, parent, preferences, store, scan_panel=None):
        super().__init__(parent)
        self.parent_window = parent
        self.preferences = preferences
        self.store = store
        self.token = QLineEdit(preferences.token)
        self.password = QLineEdit(preferences.password)
        for field in (self.token, self.password):
            field.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText("Usa TMDB_READ_TOKEN si el campo está vacío")
        self.password.setPlaceholderText("Usa AMULE_PASSWORD si el campo está vacío")
        self.url = QLineEdit(preferences.url)
        self.url.setPlaceholderText(preferences.mule_url)
        self.network = QComboBox()
        self.network.addItems(NETWORKS)
        self.network.setCurrentText(preferences.network)
        self.language = QLineEdit(preferences.language)
        self.language.setPlaceholderText("Ej. castellano")
        self.resolution = QComboBox()
        self.resolution.addItems(RESOLUTIONS)
        self.resolution.setCurrentText(preferences.resolution)
        self.auto_download = QCheckBox("Descargar el mejor resultado sin confirmación")
        self.auto_download.setToolTip(self.auto_download.text())
        self.auto_download.setChecked(preferences.auto_download)
        self.allow_other_languages = QCheckBox("Descargar en otros idiomas")
        self.allow_other_languages.setChecked(preferences.allow_other_languages)
        self.allow_other_languages.setToolTip("Si falta el idioma preferido, prioriza la versión original.")
        self.save_search_results = QCheckBox("Guardar resultados de búsquedas")
        self.save_search_results.setChecked(preferences.save_search_results)
        self.save_search_results.setToolTip("Registra las consultas, los nombres de archivo y la selección para depuración.")
        self.movies_directory = QLineEdit(preferences.movies_directory)
        self.series_directory = QLineEdit(preferences.series_directory)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Guardar")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reset_fields)
        self.tabs = QTabWidget()
        self.forms = []
        library = self.add_settings_tab("Biblioteca")
        folders = self.add_settings_group(library, "Carpetas")
        downloads = self.add_settings_group(self.add_settings_tab("Descargas"), "Selección de archivos")
        connections = self.add_settings_tab("Conexiones")
        tmdb = self.add_settings_group(connections, "TMDB")
        mule = self.add_settings_group(connections, "aMule")
        tmdb.addRow("Token de TMDB", self.token)
        self.add_check(tmdb, "Probar conexión con TMDB", self.check_tmdb)
        for label, field in (
            ("URL de aMule", self.url), ("Contraseña de amuleapi", self.password), ("Red de búsqueda", self.network),
        ):
            mule.addRow(label, field)
        self.add_check(mule, "Probar conexión con aMule", self.check_mule)
        for label, field in (
            ("Idioma preferido", self.language), ("Resolución preferida", self.resolution),
        ):
            downloads.addRow(label, field)
        downloads.addRow(self.auto_download)
        downloads.addRow(self.allow_other_languages)
        language_order = QLabel("Idioma preferido → versión original → otro idioma disponible.")
        language_order.setWordWrap(True)
        language_order.setObjectName("muted")
        self.allow_other_languages.toggled.connect(language_order.setVisible)
        downloads.addRow(language_order)
        downloads.addRow(self.save_search_results)
        language_order.setVisible(preferences.allow_other_languages)
        self.open_web_button = QPushButton("Abrir interfaz web de aMule")
        self.open_web_button.setToolTip("Activa amuleapi y configura su contraseña Admin en los controles remotos de aMule.")
        self.open_web_button.clicked.connect(self.open_mule_web)
        mule.addRow(self.open_web_button)
        for name, field in (("Carpeta de películas", self.movies_directory), ("Carpeta de series", self.series_directory)):
            field.setPlaceholderText(preferences.library_directory or name)
            field.setToolTip(r"Puedes escribir una ruta de red completa, por ejemplo \\servidor\biblioteca.")
            row = QHBoxLayout()
            row.addWidget(field, 1)
            browse = QPushButton("Examinar…")
            browse.setAutoDefault(False)
            browse.clicked.connect(lambda _checked, target=field, label=name: self.choose_directory(target, label))
            row.addWidget(browse)
            folders.addRow(name, row)
            self.add_check(folders, f"Comprobar {name.lower()}",
                           lambda status, target=field: self.check_folder(target, status))
        if scan_panel is not None:
            scan_panel.setMinimumHeight(300)
            library.insertWidget(library.count() - 1, scan_panel, 1)
            scan_panel.show()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        heading = QLabel("Ajustes")
        heading.setObjectName("sectionTitle")
        outer.addWidget(heading)
        outer.addWidget(self.tabs)
        self.message = QLabel()
        self.message.setWordWrap(True)
        outer.addWidget(self.message)
        outer.addWidget(buttons)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 1155
        wrap = QFormLayout.RowWrapPolicy.WrapAllRows if compact else QFormLayout.RowWrapPolicy.DontWrapRows
        for form in self.forms:
            form.setRowWrapPolicy(wrap)
        label = "Descarga automática" if compact else self.auto_download.toolTip()
        if self.auto_download.text() != label:
            self.auto_download.setText(label)
            self.open_web_button.setText("Abrir aMule web" if compact else "Abrir interfaz web de aMule")

    def add_settings_tab(self, label):
        scroll = QScrollArea()
        scroll.setFrameStyle(0)
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.addStretch()
        scroll.setWidget(content)
        self.tabs.addTab(scroll, label)
        return layout

    def add_settings_group(self, page, label):
        group = QGroupBox(label)
        form = QFormLayout(group)
        self.forms.append(form)
        page.insertWidget(page.count() - 1, group)
        return form

    def add_diagnostics(self, directory):
        layout = self.add_settings_group(self.add_settings_tab("Diagnóstico"), "Registros de la sesión")
        for label, filename in (
            ("Abrir registro de errores", "mulehub.log"),
            ("Abrir registro de solicitudes", "mulehub-solicitudes.log"),
            ("Abrir resultados de búsquedas", SEARCH_RESULTS_LOG),
        ):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked, path=directory / filename: self.open_log(path))
            layout.addRow(button)

    def open_log(self, path):
        if not path.is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.message.setText("No se pudo abrir el registro de esta sesión.")

    def add_check(self, form, label, check):
        button = QPushButton(label)
        status = QLabel()
        status.setWordWrap(True)
        status.setTextFormat(Qt.TextFormat.PlainText)
        button.clicked.connect(lambda: check(status))
        form.addRow(button)
        form.addRow(status)

    def run_check(self, label, work, status):
        self.parent_window.run(f"Comprobando {label}…", work, status.setText, status=status)

    def check_tmdb(self, status):
        token = self.token.text().strip() or os.getenv("TMDB_READ_TOKEN", "").strip()
        if not token:
            status.setText("Introduce el token de lectura de TMDB.")
            return

        def verify():
            Catalog(token, self.parent_window.stop_event).get("genre/movie/list")
            return "TMDB responde correctamente."

        self.run_check("TMDB", verify, status)

    def check_mule(self, status):
        candidate = Preferences(url=self.url.text().strip(), password=self.password.text())

        def verify():
            mule = Mule(candidate.mule_url, candidate.mule_password, self.parent_window.stop_event)
            mule.downloads()
            return "aMule responde y permite consultar la cola de descargas."

        self.run_check("aMule", verify, status)

    def check_folder(self, field, status):
        path = field.text().strip()
        if not path and not (self.movies_directory.text().strip() or self.series_directory.text().strip()):
            path = self.preferences.library_directory
        if not path or not Path(path).is_absolute():
            status.setText("Indica una ruta absoluta para comprobarla.")
            return

        def verify():
            try:
                with scandir(path) as entries:
                    next(entries, None)
            except OSError:
                return "No se puede leer la carpeta. Comprueba la ruta y los permisos de acceso."
            return "Carpeta accesible para lectura."

        self.run_check("la carpeta", verify, status)

    def open_mule_web(self):
        url = self.url.text().strip() or self.preferences.mule_url
        try:
            validate_mule_url(url)
        except ServiceError as error:
            self.message.setText(str(error))
            return
        if not QDesktopServices.openUrl(QUrl(url)):
            self.message.setText("Windows no pudo abrir el navegador.")

    def reset_fields(self):
        preferences = self.preferences
        self.token.setText(preferences.token)
        self.password.setText(preferences.password)
        self.url.setText(preferences.url)
        self.network.setCurrentText(preferences.network)
        self.language.setText(preferences.language)
        self.resolution.setCurrentText(preferences.resolution)
        self.auto_download.setChecked(preferences.auto_download)
        self.allow_other_languages.setChecked(preferences.allow_other_languages)
        self.save_search_results.setChecked(preferences.save_search_results)
        self.movies_directory.setText(preferences.movies_directory)
        self.series_directory.setText(preferences.series_directory)
        self.message.clear()

    def choose_directory(self, field, label):
        entered = field.text().strip()
        # Windows resuelve las rutas UNC y las unidades asignadas desde el selector nativo.
        initial = QDir.toNativeSeparators(entered) if Path(entered).is_absolute() else QDir.homePath()
        directory = QFileDialog.getExistingDirectory(self, f"Elegir {label.lower()}", initial)
        if directory:
            field.setText(QDir.toNativeSeparators(directory))

    def save(self):
        movies = self.movies_directory.text().strip()
        series = self.series_directory.text().strip()
        preferences = Preferences(
            token=self.token.text().strip(),
            password=self.password.text(),
            url=self.url.text().strip(),
            network=self.network.currentText(),
            language=self.language.text().strip(),
            resolution=self.resolution.currentText(),
            auto_download=self.auto_download.isChecked(),
            allow_other_languages=self.allow_other_languages.isChecked(),
            save_search_results=self.save_search_results.isChecked(),
            library_directory="" if movies or series else self.preferences.library_directory,
            movies_directory=movies,
            series_directory=series,
        )
        try:
            validate_mule_url(preferences.mule_url)
            if any(path and not Path(path).is_absolute() for path in (movies, series)):
                raise ServiceError("Indica rutas absolutas para las carpetas de películas y series.")
            self.store.save(preferences, self.preferences)
        except ServiceError as error:
            self.message.setText(str(error))
            return
        self.preferences = preferences
        self.message.setText("Ajustes guardados.")
        self.saved.emit(preferences)
