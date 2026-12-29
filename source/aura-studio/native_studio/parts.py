"""Read-only native atlas browser for the active Spine motion."""

import numpy as np
from PySide6.QtCore import QBuffer, QIODevice, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSlider,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from .edits import _box

_NAMES = ("기준 모션", "입력 이미지", "모션 이식 결과")
_THUMB_LIMIT = 32 * 1024**2


def _unpack(image: QImage, region: dict, pma=False, cancel=None, *, straight=False) -> QImage:
    """Unpack an independent upright crop. Convert literal PMA only for PNG export."""
    if image.isNull():
        raise ValueError("아틀라스 이미지를 읽을 수 없습니다.")
    degrees = region.get("degrees", 0)
    x, y, right, bottom = _box(region, (image.width(), image.height()))
    part = image.copy(x, y, right - x, bottom - y)
    if pma:
        already_tagged = part.format() in (QImage.Format_ARGB32_Premultiplied, QImage.Format_RGBA8888_Premultiplied)
        if straight:
            part = part.convertToFormat(QImage.Format_RGBA8888)
            if not already_tagged:
                from .tools import _alpha

                pixels = np.frombuffer(part.bits(), np.uint8).reshape(part.height(), part.width(), 4)
                _alpha(pixels, False, cancel)
        elif not already_tagged:
            # Tell Qt these channels are already premultiplied. Converting to
            # a PMA format instead would multiply the color a second time.
            if part.format() == QImage.Format_ARGB32:
                part.reinterpretAsFormat(QImage.Format_ARGB32_Premultiplied)
            else:
                part = part.convertToFormat(QImage.Format_RGBA8888)
                part.reinterpretAsFormat(QImage.Format_RGBA8888_Premultiplied)
    return part.transformed(QTransform().rotate(degrees)) if degrees else part


def crop(png: bytes, region: dict, pma=False) -> bytes:
    """Return a separate, unscaled PNG of a packed atlas region."""
    return next(crop_many(png, (region,), pma=pma))


def crop_many(png: bytes, regions, pma=False, *, cancel=None):
    """Yield unscaled PNGs in region order, decoding the atlas only once."""
    image = QImage.fromData(png, "PNG")
    for region in regions:
        if cancel is not None:
            cancel()
        part = _unpack(image, region, pma=pma, cancel=cancel, straight=True)
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        if not part.save(buffer, "PNG"):
            raise ValueError("부품 PNG를 만들 수 없습니다.")
        data = bytes(buffer.data())
        del buffer, part
        yield data


def _checks():
    tile = QPixmap(18, 18)
    tile.fill(QColor("#1a2635"))
    painter = QPainter(tile)
    for offset in (0, 9):
        painter.fillRect(offset, offset, 9, 9, QColor("#223143"))
    painter.end()
    return QBrush(tile)


def _paint_image(painter, box, image, background):
    painter.fillRect(box, background)
    if image.isNull():
        painter.setPen(QColor("#8a9bae"))
        painter.drawText(box, Qt.AlignCenter, "—")
        return
    scale = min(box.width() / image.width(), box.height() / image.height())
    target = QRectF(0, 0, image.width() * scale, image.height() * scale)
    target.moveCenter(QRectF(box).center())
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.drawImage(target, image)


class _Detail(QDialog):
    def __init__(self, parent, image, title):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(title)
        self.image = image
        self.background = _checks()
        self.resize(parent.window().size() * 0.85)
        self.setMinimumSize(320, 240)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#101722"))
        _paint_image(painter, self.rect().adjusted(12, 12, -12, -46), self.image, self.background)
        painter.setPen(QColor("#edf2ff"))
        text = painter.fontMetrics().elidedText(self.windowTitle(), Qt.ElideMiddle, self.width() - 130)
        painter.drawText(0, self.height() - 43, self.width(), 42, Qt.AlignCenter, text + "　닫기 (Esc)")
        painter.end()

    def mousePressEvent(self, event):
        self.close()


class _Grid(QListWidget):
    enlarge = Signal(int, int)

    def __init__(self):
        super().__init__()
        self.setViewMode(QListWidget.IconMode)
        self.setMovement(QListWidget.Static)
        self.setResizeMode(QListWidget.Adjust)
        self.setUniformItemSizes(True)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setAccessibleName("Spine 부품 목록")
        self.tile = 154
        self.columns = (0,)

    def fit_tiles(self):
        width = max(80, self.viewport().width() - 2)
        count = len(self.columns)
        across = max(1, width // ((self.tile + 9) * count))
        cell = width // across
        self.setGridSize(QSize(cell, (cell - 10 - 4 * (count - 1)) // count + 52))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_tiles()

    def mouseDoubleClickEvent(self, event):
        pos = event.position().toPoint()
        index = self.indexAt(pos)
        if index.isValid() and event.button() == Qt.LeftButton:
            side = int(len(self.columns) == 2 and pos.x() > self.visualRect(index).center().x())
            self.enlarge.emit(index.row(), side)
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Enter, Qt.Key_Return) and self.currentRow() >= 0:
            self.enlarge.emit(self.currentRow(), 0)
            return
        super().keyPressEvent(event)


class _Tiles(QStyledItemDelegate):
    def __init__(self, view):
        super().__init__(view.grid)
        self.view = view
        self.background = _checks()

    def sizeHint(self, option, index):
        return self.view.grid.gridSize()

    def paint(self, painter, option, index):
        view = self.view
        region = view.rows[index.row()]
        columns = view.grid.columns
        width = (option.rect.width() - 10 - 4 * (len(columns) - 1)) // len(columns)
        selected = option.state & QStyle.State_Selected
        hover = option.state & QStyle.State_MouseOver
        border = "#86baff" if selected else "#91bdef" if hover else "#384760"
        painter.save()
        painter.setClipRect(option.rect)
        for side, source in enumerate(columns):
            x = option.rect.x() + 5 + (width + 4) * side
            y = option.rect.y() + 5
            box = QRect(x, y, width, option.rect.height() - 10)
            painter.fillRect(box, QColor(border))
            inset = 2 if selected else 1
            painter.fillRect(
                box.adjusted(inset, inset, -inset, -inset), QColor("#284973" if selected else "#202d3e")
            )
            image = view.thumbnail(index.row(), source)
            _paint_image(painter, QRect(x + 6, y + 6, width - 12, width - 12), image, self.background)
            present = region["name"] in view.visible_names
            dims = f"{region['width']} × {region['height']}"
            if present and not image.isNull():
                dims += " · 현재 표시"
            if image.isNull():
                dims = "대응 부품 없음"
            font = option.font
            for line, text, color in (
                (0, region["name"], "#edf2ff"),
                (1, dims, "#78dcc0" if present else "#b4cae2"),
            ):
                font.setPixelSize(12 - line)
                painter.setFont(font)
                painter.setPen(QColor(color))
                label = painter.fontMetrics().elidedText(text, Qt.ElideRight, width - 16)
                painter.drawText(
                    x + 8, y + width + 17 * line, width - 16, 17, Qt.AlignLeft | Qt.AlignVCenter, label
                )
        painter.restore()


class PartsView(QWidget):
    chosen = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.regions = []
        self.rows = []
        self.visible_names = set()
        self._sources = (None, None, None)
        self._pma = False
        self._decoder = None
        self._images = {}
        self._thumbs = {}
        self._thumb_bytes = 0
        self._tab = -1
        self.setObjectName("partsView")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet("""
            #partsView { background:#1a2432; }
            #partsView QLabel, #partsView QCheckBox { color:#b4cae2; font-size:13px; }
            #partsView QListWidget { background:#111924; border:0; }
            #partsView QLineEdit, #partsView QComboBox {
                color:#edf2ff; background:#202d3e; border:1px solid #384760;
                border-radius:4px; padding:4px 7px;
            }
            #partsView QComboBox QAbstractItemView { color:#edf2ff; background:#202d3e; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        header = QHBoxLayout()
        layout.addLayout(header)
        self.count = QLabel()
        self.search = QLineEdit()
        self.search.setPlaceholderText("부품 이름 검색")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(70)
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setRange(92, 312)
        self.zoom.setSingleStep(2)
        self.zoom.setValue(154)
        self.zoom.setFixedWidth(92)
        self.zoom.setAccessibleName("부품 크기")
        self.zoom.setToolTip("부품 크기")
        header.addWidget(QLabel("<b>Spine 부품</b>"))
        header.addWidget(self.count)
        header.addWidget(self.search, 1)
        header.addWidget(self.zoom)
        filters = QHBoxLayout()
        layout.addLayout(filters)
        self.origin = QLabel()
        self.visible_only = QCheckBox("현재 모션 부품만 보기")
        self.cross = QCheckBox("교차 보기")
        filters.addWidget(self.origin, 1)
        filters.addWidget(self.visible_only)
        filters.addWidget(self.cross)
        self.choices = QWidget()
        pair = QHBoxLayout(self.choices)
        pair.setContentsMargins(0, 0, 0, 0)
        self.left, self.right = QComboBox(), QComboBox()
        for label, combo in (("좌 선택", self.left), ("우 선택", self.right)):
            combo.addItems(_NAMES)
            combo.setAccessibleName(label)
            pair.addWidget(QLabel(label))
            pair.addWidget(combo, 1)
            combo.currentIndexChanged.connect(self._refresh)
        layout.addWidget(self.choices)
        self.grid = _Grid()
        self.grid.setItemDelegate(_Tiles(self))
        layout.addWidget(self.grid, 1)
        self.empty = QLabel("조건에 맞는 부품이 없습니다.")
        self.empty.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.empty, 1)
        self.foot = QLabel()
        self.foot.setWordWrap(True)
        layout.addWidget(self.foot)
        self.search.textChanged.connect(self._refresh)
        self.visible_only.toggled.connect(self._refresh)
        self.cross.toggled.connect(self._refresh)
        self.zoom.valueChanged.connect(self._resize)
        self.grid.itemClicked.connect(lambda item: self.chosen.emit(item.text()))
        self.grid.enlarge.connect(self._detail)
        self._refresh()

    def set_sources(
        self,
        regions,
        reference: bytes,
        input: bytes | None,
        result: bytes | None,
        visible: set[str],
        tab: int,
        pma=False,
        *,
        decoder=None,
    ):
        """Reuse the editor's prepared CPU textures when a shared decoder is available."""
        self.regions = list(regions)
        self.visible_names = set(visible)
        self._sources = (reference, input, result)
        self._pma = bool(pma)
        self._decoder = decoder
        self._images.clear()
        default = 1 if input else 2 if result else 0
        reset = tab != self._tab
        self._tab = tab
        if reset:
            self.cross.blockSignals(True)
            self.cross.setChecked(tab == 1)
            self.cross.blockSignals(False)
        for combo, fallback in ((self.left, 0), (self.right, default)):
            combo.blockSignals(True)
            for index, source in enumerate(self._sources):
                combo.model().item(index).setEnabled(bool(source))
            if reset or not self._sources[combo.currentIndex()]:
                combo.setCurrentIndex(fallback)
            combo.blockSignals(False)
        self._refresh()

    def release_sources(self):
        """Leave the grid without pinning old atlases, patches or their decoded copies."""
        self.grid.clear()
        self.rows.clear()
        self.regions.clear()
        self.visible_names.clear()
        self._sources = (None, None, None)
        self._decoder = None
        self._images.clear()
        self._thumbs.clear()
        self._thumb_bytes = 0

    def hideEvent(self, event):
        # Minimize/restore still needs the compressed sources.
        self._images.clear()
        self._thumbs.clear()
        self._thumb_bytes = 0
        super().hideEvent(event)

    def _resize(self, value):
        self.grid.tile = value
        self.grid.fit_tiles()

    def _refresh(self):
        pair = self.cross.isChecked()
        self.choices.setVisible(pair)
        columns = (
            (self.left.currentIndex(), self.right.currentIndex())
            if pair
            else ({2: 1, 3: 2}.get(self._tab, 0),)
        )
        self.origin.setText("교차 보기" if pair else _NAMES[columns[0]])
        self.foot.setText(
            "입력 이미지가 겹치지 않는 칸은 — 로 표시합니다. 더블클릭하면 크게 봅니다."
            if 1 in columns
            else "클릭하면 부품을 선택합니다. 더블클릭하면 크게 봅니다."
        )
        previous = self.grid.currentItem()
        active = previous.text() if previous else None
        self.grid.clear()
        self._thumbs.clear()
        self._thumb_bytes = 0
        self._images = {key: image for key, image in self._images.items() if key in columns}
        self.grid.columns = columns
        self.grid.fit_tiles()
        query = self.search.text().strip().casefold()
        self.rows = [
            r
            for r in self.regions
            if query in r["name"].casefold()
            and (not self.visible_only.isChecked() or r["name"] in self.visible_names)
        ]
        if not any(self._sources[i] for i in columns):
            self.rows.clear()
        for region in self.rows:
            item = QListWidgetItem(region["name"])
            item.setToolTip(f"{region['name']} · {region['width']} × {region['height']}")
            self.grid.addItem(item)
            if region["name"] == active:
                self.grid.setCurrentItem(item)
        self.grid.setVisible(bool(self.rows))
        self.empty.setVisible(not self.rows)
        self.count.setText(f"{len(self.rows)} / {len(self.regions)}")

    def _part(self, row, source):
        raw = self._sources[source]
        if not raw:
            return QImage()
        pma = self._pma and source != 1
        try:
            if source not in self._images:
                self._images[source] = self._decoder(raw, pma) if self._decoder else QImage.fromData(raw, "PNG")
            part = _unpack(self._images[source], self.rows[row], pma=pma)
        except ValueError:
            return QImage()
        if source == 1 and part.hasAlphaChannel():
            rgba = part
            if part.format() not in (QImage.Format_RGBA8888, QImage.Format_RGBA8888_Premultiplied):
                rgba = part.convertToFormat(QImage.Format_RGBA8888)
            if not np.frombuffer(rgba.constBits(), np.uint8)[3::4].any():
                return QImage()
        return part

    def thumbnail(self, row, source):
        # Called by the item delegate only for cells that actually need painting.
        key = (row, source)
        if key not in self._thumbs:
            part = self._part(row, source)
            if max(part.width(), part.height()) > 420:
                part = part.scaled(420, 420, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            cost = part.sizeInBytes()
            while self._thumbs and (len(self._thumbs) >= 128 or self._thumb_bytes + cost > _THUMB_LIMIT):
                self._thumb_bytes -= self._thumbs.pop(next(iter(self._thumbs))).sizeInBytes()
            self._thumbs[key] = part
            self._thumb_bytes += cost
        return self._thumbs[key]

    def _detail(self, row, side):
        source = self.grid.columns[side]
        part = self._part(row, source)
        if part.isNull():
            return
        name = self.rows[row]["name"]
        title = f"{_NAMES[source]} · {name} · {part.width()} × {part.height()}"
        self.chosen.emit(name)
        _Detail(self, part, title).open()
