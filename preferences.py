import json
import os
from dataclasses import dataclass
from pathlib import Path

from keyring.backends.Windows import WinVaultKeyring, pywintypes
from keyring.errors import KeyringError
from PySide6.QtCore import QDir, QSettings, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)

from services import ServiceError, validate_mule_url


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
        for key in ("url", "network", "language", "resolution", "auto_download", "library_directory", "movies_directory", "series_directory"):
            self.settings.setValue(key, getattr(preferences, key))
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            raise ServiceError("Windows no pudo guardar las preferencias de la aplicación.")


class OptionsPage(QWidget):
    saved = Signal(object)

    def __init__(self, parent, preferences, store, scan_panel=None):
        super().__init__(parent)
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
        self.movies_directory = QLineEdit(preferences.movies_directory)
        self.series_directory = QLineEdit(preferences.series_directory)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Guardar")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reset_fields)
        settings = QWidget()
        layout = QFormLayout(settings)
        self.general_form = layout
        for label, field in (
            ("Token de lectura de TMDB", self.token), ("URL de aMule", self.url),
            ("Contraseña de amuleapi", self.password), ("Red", self.network),
            ("Idioma preferido", self.language), ("Resolución preferida", self.resolution),
            ("Descarga", self.auto_download),
        ):
            layout.addRow(label, field)
        self.open_web_button = QPushButton("Abrir interfaz web de aMule")
        self.open_web_button.setToolTip("Activa amuleapi y configura su contraseña Admin en los controles remotos de aMule.")
        self.open_web_button.clicked.connect(self.open_mule_web)
        layout.addRow("", self.open_web_button)
        for name, field in (("Carpeta de películas", self.movies_directory), ("Carpeta de series", self.series_directory)):
            field.setPlaceholderText(preferences.library_directory or name)
            field.setToolTip(r"Puedes escribir una ruta de red completa, por ejemplo \\servidor\biblioteca.")
            row = QHBoxLayout()
            row.addWidget(field, 1)
            browse = QPushButton("Examinar…")
            browse.setAutoDefault(False)
            browse.clicked.connect(lambda _checked, target=field, label=name: self.choose_directory(target, label))
            row.addWidget(browse)
            layout.addRow(name, row)
        self.tabs = QTabWidget()
        general_scroll = QScrollArea()
        general_scroll.setFrameStyle(0)
        general_scroll.setWidgetResizable(True)
        general_scroll.setWidget(settings)
        self.tabs.addTab(general_scroll, "General")
        if scan_panel is not None:
            self.tabs.addTab(scan_panel, "Escaneo de la biblioteca")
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
        if self.general_form.rowWrapPolicy() != wrap:
            self.general_form.setRowWrapPolicy(wrap)
        label = "Descarga automática" if compact else self.auto_download.toolTip()
        if self.auto_download.text() != label:
            self.auto_download.setText(label)
            self.open_web_button.setText("Abrir aMule web" if compact else "Abrir interfaz web de aMule")
            self.general_form.labelForField(self.token).setText("Token de TMDB" if compact else "Token de lectura de TMDB")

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
