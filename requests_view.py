from math import ceil

from PySide6.QtCore import QAbstractTableModel, QEasingCurve, QModelIndex, QPropertyAnimation, QSignalBlocker, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QProgressBar,
    QSizePolicy, QStackedLayout, QTableView, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from services import video_resolution


TONES = {"error": "#ff9ba8", "pending": "#f8d58a", "active": "#8ce3c3", "done": "#a7bfd9"}
DOWNLOAD_STATES = {
    "downloading": ("Descargando", "active"), "waiting": ("En espera", "pending"),
    "hashing": ("Verificando", "active"), "allocating": ("Reservando espacio", "active"),
    "paused": ("En pausa", "pending"), "stopped": ("Detenida", "pending"),
    "completing": ("Finalizando", "active"), "completed": ("Completada", "done"),
    "moving": ("Moviendo a la biblioteca", "active"),
    "unassigned": ("Falta referencia", "error"), "pending_move": ("Pendiente de mover", "pending"),
    "move_error": ("Error de traslado", "error"),
    "missing_destination": ("Sin carpeta de destino", "pending"),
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


class SearchQueueModel(QAbstractTableModel):
    HEADERS = ("Título", "Estado", "Detalle")

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []
        self.positions = {}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        key, title, state, note, tone = self.rows[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return (title, state, note)[index.column()]
        if role == Qt.ItemDataRole.ForegroundRole and index.column() == 1:
            return QColor(TONES[tone])
        if role == Qt.ItemDataRole.UserRole and key[0] == "manual":
            return key[1]
        return None

    def update_rows(self, rows, positions):
        if positions != self.positions:
            self.beginResetModel()
            self.rows, self.positions = rows, positions
            self.endResetModel()
            return
        changed = [index for index, (old, new) in enumerate(zip(self.rows, rows)) if old != new]
        self.rows = rows
        if changed:
            self.dataChanged.emit(self.index(changed[0], 0), self.index(changed[-1], 2))


class SearchQueueTable(QTableView):
    def __init__(self):
        super().__init__()
        self.setModel(SearchQueueModel(self))
        self.setObjectName("requestTable")
        self.setAccessibleName("Peticiones de búsqueda")
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setWordWrap(False)
        self.verticalHeader().hide()
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(1, 150)

    def update_requests(self, rows):
        model = self.model()
        positions = {row[0]: index for index, row in enumerate(rows)}
        if positions == model.positions:
            model.update_rows(rows, positions)
            return
        current = self.currentIndex()
        selected = model.rows[current.row()][0] if current.isValid() else None
        top = self.rowAt(0)
        anchor = model.rows[top][0] if top >= 0 else None
        offset = self.rowViewportPosition(top) if top >= 0 else 0
        scroll = self.verticalScrollBar()
        position = scroll.value()
        model.update_rows(rows, positions)
        if selected in positions:
            self.selectRow(positions[selected])
        if anchor in positions:
            position = scroll.value() + self.rowViewportPosition(positions[anchor]) - offset
        scroll.setValue(position)


class QueueSection(QFrame):
    def __init__(self, heading, table, *actions, empty_text):
        super().__init__()
        self.setObjectName("queueSection")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 7, 10, 8)
        layout.setSpacing(5)
        header = QHBoxLayout()
        header.addWidget(heading, 1)
        heading.setObjectName("queueSectionHeading")
        for action in actions:
            action.setObjectName("queueSectionAction")
            header.addWidget(action)
        layout.addLayout(header)
        content = QWidget()
        stack = QStackedLayout(content)
        stack.setStackingMode(QStackedLayout.StackingMode.StackAll)
        table.setMinimumSize(0, 0)
        table.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setShowGrid(False)
        table.verticalHeader().setDefaultSectionSize(32)
        stack.addWidget(table)
        empty = QLabel(empty_text)
        empty.setObjectName("muted")
        empty.setWordWrap(True)
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        stack.addWidget(empty)
        stack.setCurrentWidget(empty)
        layout.addWidget(content, 1)
        self.setMinimumHeight(105)

        def update_empty(*_):
            if isValid(table) and isValid(empty) and table.model() is not None:
                empty.setVisible(table.model().rowCount() == 0)

        table.model().rowsInserted.connect(update_empty)
        table.model().rowsRemoved.connect(update_empty)
        table.model().modelReset.connect(update_empty)
        update_empty()


def partition_transfers(rows, unassigned, tracked, destinations, finished=()):
    downloads, library = {}, {}
    for row in rows:
        digest = row["hash"].lower()
        if row.get("status") != "completed":
            downloads[digest] = row
        elif digest not in finished:
            entry = tracked.get(digest)
            if digest in unassigned:
                status = "unassigned"
            elif entry and not entry["moved"]:
                status = ("move_error" if entry["problem"] else
                          "pending_move" if destinations.get(entry["kind"]) else "missing_destination")
            else:
                continue
            library[digest] = {**row, "status": status, "move_problem": entry["problem"] if entry else ""}
    return downloads, library


def byte_size(value):
    if not isinstance(value, (int, float)):
        return "—"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.2f} {unit}" if unit in ("GiB", "TiB") else f"{value:.0f} {unit}"
        value /= 1024


class SearchResultsDialog(QDialog):
    def __init__(self, parent, title, rows):
        super().__init__(parent)
        self.rows = rows
        self.setWindowTitle("Resultados de aMule")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        available = parent.screen().availableGeometry()
        self.resize(min(1100, available.width() - 48), min(660, available.height() - 90))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        heading = QLabel(title)
        heading.setObjectName("sectionTitle")
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setWordWrap(True)
        layout.addWidget(heading)
        count = "1 archivo" if len(rows) == 1 else f"{len(rows)} archivos"
        summary = QLabel(f"{count} · Ordenados por relevancia")
        summary.setObjectName("muted")
        layout.addWidget(summary)

        self.table = compact_table(("Nombre del archivo", "Calidad", "Tamaño", "Completas", "Fuentes"), "Resultados de aMule")
        self.table.horizontalHeaderItem(3).setToolTip("Fuentes que tienen el archivo completo")
        self.table.horizontalHeaderItem(4).setToolTip("Número total de fuentes")
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            sources = row["sources"]
            values = (
                row["name"], video_resolution(row["name"]) or "—", byte_size(row.get("size_bytes")),
                str(sources["complete"]), str(sources["total"]),
            )
            for column, value in enumerate(values):
                cell = table_item(value)
                if column:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(index, column, cell)
        layout.addWidget(self.table, 1)

        self.selection = QLabel()
        self.selection.setTextFormat(Qt.TextFormat.PlainText)
        self.selection.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.selection.setWordWrap(True)
        self.selection.setAccessibleName("Nombre completo del archivo seleccionado")
        layout.addWidget(self.selection)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        self.download_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.download_button.setText("Añadir a aMule")
        self.download_button.setObjectName("primary")
        self.download_button.setAutoDefault(False)
        self.download_button.setDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.table.itemSelectionChanged.connect(self.update_selection)
        if rows:
            self.table.selectRow(0)
        self.table.setFocus()
        self.update_selection()

    def selected_file(self):
        if not self.table.selectedItems():
            return None
        return self.rows[self.table.selectedItems()[0].row()]

    def update_selection(self):
        row = self.selected_file()
        self.selection.setText(row["name"] if row else "")
        self.download_button.setEnabled(row is not None)


class TransferTable(QTableWidget):
    def __init__(self, *, library=False):
        self.columns = ("name", "size", "progress", "speed", "sources", "state") if not library else (
            "name", "progress", "speed", "state", "remaining",
        )
        super().__init__(0, len(self.columns))
        titles = {"name": "Archivo", "size": "Tamaño", "progress": "Progreso", "speed": "Velocidad",
                  "sources": "Fuentes", "state": "Estado", "remaining": "Tiempo restante"}
        self.progress_column = self.columns.index("progress")
        self.setObjectName("requestTable")
        self.setAccessibleName("Traslados a la biblioteca" if library else "Descargas de aMule")
        self.setHorizontalHeaderLabels([titles[key] for key in self.columns])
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
        header.setSectionResizeMode(self.progress_column, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(self.progress_column, 120)
        self.hashes = ()

    def update_transfers(self, transfers):
        ordered = tuple(sorted(transfers, key=lambda digest: (
            transfers[digest].get("status") != "moving", transfers[digest]["name"].casefold(),
        )))
        if ordered != self.hashes:
            current = self.currentRow()
            selected = self.hashes[current] if 0 <= current < len(self.hashes) and self.selectedItems() else None
            scroll = self.verticalScrollBar()
            position = scroll.value()
            horizontal = self.horizontalScrollBar()
            horizontal_position = horizontal.value()
            previous = {
                digest: self.cellWidget(row, self.progress_column).value() for row, digest in enumerate(self.hashes)
            }
            with QSignalBlocker(self):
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
                    self.setCellWidget(row, self.progress_column, bar)
                self.hashes = ordered
        else:
            selected = None
            position = horizontal_position = None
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
            values = {"name": transfer["name"], "size": byte_size(transfer.get("size_bytes")),
                      "speed": f"{byte_size(speed)}/s" if speed else "—", "sources": source_count,
                      "state": state, "remaining": remaining}
            for column, key in enumerate(self.columns):
                if key == "progress":
                    continue
                value = values[key]
                cell = self.item(row, column)
                cell_tone = tone if key == "state" else ""
                if cell is None or cell.text() != value or cell.data(Qt.ItemDataRole.UserRole) != cell_tone:
                    cell = table_item(value, cell_tone)
                    cell.setData(Qt.ItemDataRole.UserRole, cell_tone)
                    self.setItem(row, column, cell)
                if key == "state":
                    cell.setToolTip(transfer.get("move_problem") or value)
            bar = self.cellWidget(row, self.progress_column)
            percent = (None if transfer.get("status") in {"unassigned", "pending_move", "move_error", "missing_destination"}
                       else (transfer.get("progress") or {}).get("percent"))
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
        if position is not None:
            if selected in ordered:
                self.selectRow(ordered.index(selected))
            self.verticalScrollBar().setValue(position)
            self.horizontalScrollBar().setValue(horizontal_position)
