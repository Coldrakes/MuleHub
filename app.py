import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from services import Catalog, Mule, ServiceError, ranked_results, request, title, titles, year


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MuleHub")
        self.resize(960, 680)
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.items = []
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.finish_work)

        self.token = QLineEdit(os.getenv("TMDB_READ_TOKEN", ""))
        self.password = QLineEdit(os.getenv("AMULE_PASSWORD", ""))
        for field in (self.token, self.password):
            field.setEchoMode(QLineEdit.EchoMode.Password)
        self.url = QLineEdit(os.getenv("AMULE_URL", "http://127.0.0.1:4713"))
        self.network = QComboBox()
        self.network.addItems(["global", "kad", "local", "all"])
        self.language = QLineEdit()
        self.language.setPlaceholderText("Ej. castellano")
        self.resolution = QComboBox()
        self.resolution.addItems(["1080p", "720p", "2160p"])
        self.auto_download = QCheckBox("Añadir automáticamente si hay fuentes completas")
        settings = QFormLayout()
        for label, field in (
            ("Token de lectura de TMDB", self.token), ("URL de aMule", self.url),
            ("Contraseña de amuleapi", self.password), ("Red", self.network),
            ("Idioma preferido", self.language), ("Resolución preferida", self.resolution),
            ("Descarga", self.auto_download),
        ):
            settings.addRow(label, field)

        self.query = QLineEdit()
        self.query.setPlaceholderText("Título de una película o serie")
        self.query.returnPressed.connect(self.search_catalog)
        search_button = QPushButton("Buscar en TMDB")
        search_button.clicked.connect(self.search_catalog)
        search_bar = QHBoxLayout()
        search_bar.addWidget(self.query)
        search_bar.addWidget(search_button)

        self.results = QListWidget()
        self.results.currentRowChanged.connect(self.show_title)
        self.poster = QLabel()
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.season = QComboBox()
        self.season.currentIndexChanged.connect(self.load_episodes)
        self.episode = QComboBox()
        self.episode.currentIndexChanged.connect(self.update_download_button)
        self.download_button = QPushButton("Buscar archivo en aMule")
        self.download_button.setEnabled(False)
        self.download_button.clicked.connect(self.find_download)
        self.season.hide()
        self.episode.hide()
        details = QWidget()
        detail_layout = QVBoxLayout(details)
        for widget in (self.poster, self.summary, self.season, self.episode, self.download_button):
            detail_layout.addWidget(widget)
        detail_layout.addStretch()
        splitter = QSplitter()
        splitter.addWidget(self.results)
        splitter.addWidget(details)
        splitter.setSizes([370, 550])

        self.status = QLabel("Busca un título para empezar.")
        credits = QPushButton("Créditos")
        credits.clicked.connect(self.show_credits)
        footer = QHBoxLayout()
        footer.addWidget(QLabel("This product uses the TMDB API but is not endorsed or certified by TMDB."))
        footer.addStretch()
        footer.addWidget(credits)
        self.controls = QWidget()
        controls_layout = QVBoxLayout(self.controls)
        controls_layout.addLayout(settings)
        controls_layout.addLayout(search_bar)
        controls_layout.addWidget(splitter, 1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.controls, 1)
        layout.addWidget(self.status)
        layout.addLayout(footer)

    def show_credits(self):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Créditos de MuleHub")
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
        except (KeyError, TypeError, ValueError, AttributeError):
            self.status.setText("La respuesta del servicio no tiene el formato esperado.")

    def search_catalog(self):
        query = self.query.text().strip()
        token = self.token.text().strip()
        if query:
            self.run("Buscando en TMDB…", lambda: Catalog(token).search(query), self.show_results)

    def show_results(self, items):
        self.results.clear()
        self.items = items
        for item in items:
            kind = "Película" if item["media_type"] == "movie" else "Serie"
            self.results.addItem(f"{title(item)} · {year(item) or 'Sin año'} · {kind}")
        self.status.setText(f"{len(items)} resultados de TMDB.")

    def show_title(self, index):
        self.poster.clear()
        self.summary.clear()
        self.season.hide()
        self.episode.hide()
        self.season.blockSignals(True)
        self.season.clear()
        self.season.blockSignals(False)
        self.episode.clear()
        self.update_download_button()
        if index < 0:
            return
        item = self.items[index]
        original = item.get("original_title") or item.get("original_name")
        overview = item.get("overview") or "Sin sinopsis disponible."
        self.summary.setText(f"{original}\n\n{overview}" if original and original != title(item) else overview)
        token = self.token.text().strip()

        def load():
            seasons = []
            if item["media_type"] == "tv":
                seasons = Catalog(token).get(f"tv/{item['id']}")["seasons"]
            poster = item.get("poster_path") or ""
            if re.fullmatch(r"/[\w.-]+", poster):
                try:
                    return seasons, request("https://image.tmdb.org/t/p/w185" + poster, binary=True)
                except ServiceError:
                    pass
            return seasons, b""

        self.run("Cargando ficha…", load, self.show_details)

    def show_details(self, details):
        seasons, image = details
        poster = QPixmap()
        if image and poster.loadFromData(image):
            self.poster.setPixmap(poster.scaledToHeight(220, Qt.TransformationMode.SmoothTransformation))
        if seasons:
            self.season.show()
            self.episode.show()
            self.season.blockSignals(True)
            self.season.addItem("Selecciona una temporada")
            for season in seasons:
                self.season.addItem(season["name"], season["season_number"])
            self.season.blockSignals(False)

    def load_episodes(self):
        self.episode.clear()
        season = self.season.currentData()
        index = self.results.currentRow()
        if season is None or index < 0:
            return
        series_id = self.items[index]["id"]
        token = self.token.text().strip()
        self.run(
            "Cargando episodios…",
            lambda: Catalog(token).get(f"tv/{series_id}/season/{season}")["episodes"],
            self.show_episodes,
        )

    def show_episodes(self, episodes):
        self.episode.addItem("Selecciona un episodio")
        for episode in episodes:
            number = episode["episode_number"]
            self.episode.addItem(f"{number}. {episode['name']}", number)

    def update_download_button(self):
        index = self.results.currentRow()
        self.download_button.setEnabled(index >= 0 and (
            self.items[index]["media_type"] == "movie" or self.episode.currentData() is not None
        ))

    def find_download(self):
        item = self.items[self.results.currentRow()]
        episode = None
        if item["media_type"] == "tv":
            episode = self.season.currentData(), self.episode.currentData()
        network = self.network.currentText()
        language = self.language.text().strip()
        resolution = self.resolution.currentText()
        url, password = self.url.text().strip(), self.password.text()

        def find():
            mule = Mule(url, password)
            marker = f"S{episode[0]:02}E{episode[1]:02}" if episode else year(item)
            rows = {}
            for variant in titles(item):
                # El filtro local verifica el año o episodio con el nombre del archivo.
                query = f"{variant} {marker}".strip() if episode is None else variant
                for row in mule.search(query, network):
                    key = row["hash"].lower()
                    existing = rows.get(key)
                    if not existing or row["sources"]["total"] > existing["sources"]["total"]:
                        rows[key] = row
            return mule, ranked_results(rows.values(), item, episode, language, resolution), marker

        self.run("Buscando archivos en aMule. La búsqueda puede tardar hasta dos minutos…", find, self.confirm_download)

    def confirm_download(self, result):
        mule, rows, marker = result
        if not rows:
            self.status.setText(f"No hay archivos que coincidan con la ficha {marker}.".strip())
            return
        if self.auto_download.isChecked() and marker and rows[0]["sources"]["complete"] > 0:
            self.enqueue(mule, rows[0]["hash"])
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
                row["hash"],
            )
        dialog.layout().addWidget(choices, dialog.layout().rowCount(), 0, 1, -1)
        dialog.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        dialog.button(QMessageBox.StandardButton.Ok).setText("Añadir a aMule")
        if dialog.exec() == QMessageBox.StandardButton.Ok:
            self.enqueue(mule, choices.currentData())

    def enqueue(self, mule, file_hash):
        self.run(
            "Enviando el archivo a aMule…",
            lambda: mule.download(file_hash),
            lambda _: self.status.setText("aMule aceptó el archivo en la cola de descargas."),
        )

    def closeEvent(self, event):
        if self.timer.isActive():
            self.status.setText("Espera a que termine la operación para cerrar MuleHub.")
            event.ignore()
            return
        self.executor.shutdown(wait=False)
        super().closeEvent(event)


if __name__ == "__main__":
    application = QApplication(sys.argv)
    window = Window()
    window.show()
    sys.exit(application.exec())
