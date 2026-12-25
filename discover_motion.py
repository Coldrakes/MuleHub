from math import cos, tau
from time import monotonic

from PySide6.QtCore import QEasingCurve, QEvent, QPersistentModelIndex, QRect, QVariantAnimation, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem


LOADING_ROLE = Qt.ItemDataRole.UserRole + 12


class DiscoverMotion(QStyledItemDelegate):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.hovered = QPersistentModelIndex()
        self.leaving = QPersistentModelIndex()
        self.amount = 0.0
        self.previous_amount = 0.0
        self.zoom = QVariantAnimation(self, duration=145, startValue=0.0, endValue=1.0)
        self.zoom.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.zoom.valueChanged.connect(self.update_zoom)
        self.view.viewport().setMouseTracking(True)
        self.view.viewport().installEventFilter(self)

    def detach(self):
        self.view.viewport().removeEventFilter(self)
        self.zoom.stop()

    def update_zoom(self, value):
        self.amount = value
        for index in (self.hovered, self.leaving):
            if index.isValid():
                self.view.viewport().update(self.view.visualRect(index))

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.MouseMove, QEvent.Type.Leave):
            index = QPersistentModelIndex()
            if event.type() == QEvent.Type.MouseMove:
                pointed = self.view.indexAt(event.position().toPoint())
                if pointed.data(Qt.ItemDataRole.UserRole):
                    index = QPersistentModelIndex(pointed)
            if index != self.hovered:
                if self.leaving.isValid():
                    self.view.viewport().update(self.view.visualRect(self.leaving))
                self.previous_amount = self.amount
                self.leaving, self.hovered = self.hovered, index
                self.zoom.stop()
                self.amount = 0.0
                self.zoom.start()
        return super().eventFilter(watched, event)

    def paint(self, painter, option, index):
        if index.data(LOADING_ROLE):
            phase = (cos(tau * (monotonic() / 1.65 - index.row() * .06)) + 1) / 2
            shade = round(26 + phase * 12)
            width, height = option.decorationSize.width(), option.decorationSize.height()
            rect = QRect(option.rect.center().x() - width // 2, option.rect.top() + 5, width, height)
            painter.save()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(shade, shade + 6, shade + 16))
            painter.drawRoundedRect(rect, 8, 8)
            painter.setBrush(QColor("#263043"))
            painter.drawRoundedRect(QRect(rect.left(), rect.bottom() + 12, width * 3 // 4, 8), 3, 3)
            painter.restore()
            return

        super().paint(painter, option, index)
        amount = self.amount if index == self.hovered else 0
        if index == self.leaving:
            amount = self.previous_amount * (1 - self.amount)
        if amount <= 0:
            return
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        decoration = self.view.style().subElementRect(QStyle.SubElement.SE_ItemViewItemDecoration, styled, self.view)
        if not decoration.isValid() or styled.icon.isNull():
            return
        dx = round(decoration.width() * amount * .02)
        dy = round(decoration.height() * amount * .02)
        painter.save()
        painter.setClipRect(option.rect)
        styled.icon.paint(painter, decoration.adjusted(-dx, -dy, dx, dy))
        painter.restore()
