from math import ceil

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QProgressBar, QTableWidget, QTableWidgetItem


TONES = {"error": "#ff9ba8", "pending": "#f8d58a", "active": "#8ce3c3", "done": "#a7bfd9"}
DOWNLOAD_STATES = {
    "downloading": ("Descargando", "active"), "waiting": ("En espera", "pending"),
    "hashing": ("Verificando", "active"), "allocating": ("Reservando espacio", "active"),
    "paused": ("En pausa", "pending"), "stopped": ("Detenida", "pending"),
    "completing": ("Finalizando", "active"), "completed": ("Completada", "done"),
    "moving": ("Moviendo a la biblioteca", "active"),
    "unassigned": ("Completa · Sin asignar", "pending"),
    "erroneous": ("Error", "error"), "insufficient_disk": ("Espacio insuficiente", "error"),
}


def compact_table(headers, name):
    table = QTableWidget(0, len(headers))
    table.setObjectName("requestTable")
    table.setAccessibleName(name)
    table.setHorizontalHeaderLabels(headers)
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setWordWrap(False)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(38)
    table.horizontalHeader().setStretchLastSection(False)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    table.horizontalHeader().setMinimumSectionSize(65)
    return table


def table_item(value, tone=""):
    item = QTableWidgetItem(value)
    item.setToolTip(value)
    if tone:
        item.setForeground(QColor(TONES[tone]))
    return item


def byte_size(value):
    if not isinstance(value, (int, float)):
        return "—"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.2f} {unit}" if unit in ("GiB", "TiB") else f"{value:.0f} {unit}"
        value /= 1024


class TransferTable(QTableWidget):
    def __init__(self):
        super().__init__(0, 7)
        self.setObjectName("requestTable")
        self.setAccessibleName("Descargas de aMule")
        self.setHorizontalHeaderLabels(("Nombre", "Tamaño", "Progreso", "Velocidad", "Fuentes", "Estado", "Tiempo restante"))
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setWordWrap(False)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(38)
        header = self.horizontalHeader()
        header.setMinimumSectionSize(67)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(2, 132)
        self.hashes = ()

    def update_transfers(self, transfers):
        ordered = tuple(sorted(transfers, key=lambda digest: (
            transfers[digest].get("status") != "moving", transfers[digest]["name"].casefold(),
        )))
        if ordered != self.hashes:
            previous = {
                digest: self.cellWidget(row, 2).value() for row, digest in enumerate(self.hashes)
            }
            self.setRowCount(0)
            self.setRowCount(len(ordered))
            for row, digest in enumerate(ordered):
                bar = QProgressBar()
                bar.setObjectName("transferProgress")
                bar.setRange(0, 1000)
                bar.setAccessibleName(f"Progreso de {transfers[digest]['name']}")
                bar.setValue(previous.get(digest, -1))
                bar.animation = QPropertyAnimation(bar, b"value", bar)
                bar.animation.setDuration(450)
                bar.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
                self.setCellWidget(row, 2, bar)
            self.hashes = ordered
        for row, digest in enumerate(ordered):
            transfer = transfers[digest]
            state, tone = DOWNLOAD_STATES.get(transfer.get("status"), ("Desconocido", "pending"))
            if transfer.get("low_id_blocked"):
                state, tone = "ID baja en ambos extremos", "pending"
            speed = transfer.get("speed_bytes_per_second")
            sources = transfer.get("sources") or {}
            if not speed and sources.get("total") == 0 and transfer.get("status") in {"waiting", "downloading"}:
                state, tone = "Sin fuentes", "pending"
            source_count = f"{sources.get('transferring', 0)} / {sources['total']}" if "total" in sources else "—"
            remaining = "—"
            if transfer.get("status") == "moving":
                seconds = transfer.get("remaining_seconds")
                if seconds is None:
                    remaining = "Calculando…"
                else:
                    minutes, seconds = divmod(ceil(seconds), 60)
                    remaining = f"{minutes} min {seconds:02} s" if minutes else f"{seconds} s"
            for column, value in (
                (0, transfer["name"]), (1, byte_size(transfer.get("size_bytes"))),
                (3, f"{byte_size(speed)}/s" if speed else "—"), (4, source_count), (5, state),
                (6, remaining),
            ):
                cell = self.item(row, column)
                cell_tone = tone if column == 5 else ""
                if cell is None or cell.text() != value or cell.data(Qt.ItemDataRole.UserRole) != cell_tone:
                    cell = table_item(value, cell_tone)
                    cell.setData(Qt.ItemDataRole.UserRole, cell_tone)
                    self.setItem(row, column, cell)
            bar = self.cellWidget(row, 2)
            percent = (transfer.get("progress") or {}).get("percent")
            if not isinstance(percent, (int, float)):
                bar.animation.stop()
                bar.setValue(-1)
                bar.setFormat("—")
                continue
            target = round(max(0, min(percent, 100)) * 10)
            bar.setFormat(f"{target / 10:g}%")
            if bar.value() < 0:
                bar.setValue(target)
            elif (
                bar.animation.state() != QPropertyAnimation.State.Running or bar.animation.endValue() != target
            ):
                bar.animation.stop()
                if bar.value() != target:
                    bar.animation.setStartValue(bar.value())
                    bar.animation.setEndValue(target)
                    bar.animation.start()
