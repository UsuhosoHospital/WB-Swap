"""Korean animation controls shared by the native preview windows."""

import re
from collections import Counter
from functools import partial
from itertools import accumulate

from PySide6.QtCore import QPoint, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSlider,
    QStyle,
    QStyleOptionSlider,
    QVBoxLayout,
    QWidget,
)

_LABELS = {
    "idle": "기본",
    "damage": "대미지",
    "lose": "패배",
    "hello": "인사",
    "thanks": "감사",
    "good": "칭찬",
    "sorry": "사과",
    "shock": "충격",
    "think": "생각",
    "excite": "진화 모션",
    "extra": "추가 동작",
    "result": "결과창",
    "win": "승리",
    "loop": "반복",
    "boss": "보스",
    "none": "표시 없음",
    "story": "스토리",
    "shop": "상점",
    "ai": "인공지능",
    "vs": "대전 시작",
    "start": "시작",
    "end": "종료",
    "attack": "공격",
    "wait": "대기",
    "normal": "일반",
    "left": "왼쪽",
    "right": "오른쪽",
    "a": "가",
    "b": "나",
    "c": "다",
    "d": "라",
}
_SPECIAL = {
    "09_excite_b": "진화 모션 B",
    "000": "초기 자세",
    "0_CK_Setup/08_BD_body_Setup": "몸통 초기 자세",
    "0_CK_Setup/09_BD_body_angle": "몸통 각도",
    "0_CK_Setup/tes_ef": "효과 확인 1",
    "0_CK_Setup/tes_ef2": "효과 확인 2",
    "0_check_tes_ef/idle_1P2": "대전 시작 확인 2",
    "0_check_tes_ef/idle_1P3": "대전 시작 확인 3",
}


def _words(raw):
    return re.findall(r"\d+p|[a-z]+|\d+|[가-힣]+", re.sub(r"^\d+_", "", raw.lower()))


def _word_label(word):
    if re.fullmatch(r"\d+p", word):
        return word[:-1] + "번 플레이어"
    return _LABELS.get(word, "기타 동작" if re.search("[a-z]", word) else word)


def _clip_title(raw):
    if "excite" in raw.lower():
        group = "진화 모션"
    elif re.fullmatch(r"idle_\d+p", raw, re.IGNORECASE):
        group = "대전 시작"
        raw = "vs_" + raw[5:]
    elif raw in _SPECIAL:
        group = "동작 확인"
    else:
        group = _LABELS.get(next(iter(_words(raw)), ""), "기타")
    if raw in _SPECIAL:
        return group, _SPECIAL[raw]
    words = _words(re.sub(r"^shop_\d+_", "shop_", raw))
    return group, " ".join(map(_word_label, words)) or "기타 동작"


class _MenuButton(QPushButton):
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Up, Qt.Key_Down):
            self.click()
            return
        super().keyPressEvent(event)


class _Scrubber(QSlider):
    """Jump to the pointer on a groove click and continue dragging."""

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            handle = self.style().subControlRect(
                QStyle.CC_Slider, opt, QStyle.SC_SliderHandle, self
            )
            if not handle.contains(event.position().toPoint()):
                self.setValue(
                    QStyle.sliderValueFromPosition(
                        self.minimum(),
                        self.maximum(),
                        round(event.position().x() - handle.width() / 2),
                        self.width() - handle.width(),
                        opt.upsideDown,
                    )
                )
        super().mousePressEvent(event)


class Timeline(QWidget):
    choose = Signal(str)
    seek = Signal(float)
    reset = Signal()
    toggle = Signal()
    speed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._groups = []
        self._names = ()
        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("timelineScroll")
        self._scroll.setFrameShape(QScrollArea.NoFrame)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._bar = QWidget()
        self._bar.setObjectName("timelineBar")
        self._scroll.setWidget(self._bar)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._scroll)
        self.setStyleSheet("""
            QScrollArea#timelineScroll { border: none; border-radius: 0; }
            #timelineBar { background: #202a39; }
            #timelineBar QPushButton, #timelineBar QComboBox, #timelineBar QLabel {
                font: 12px "Malgun Gothic"; color: #edf2ff; padding: 0; margin: 0;
            }
            #timelineBar QPushButton, #timelineBar QComboBox {
                background: #273446; border: 1px solid #41536b; border-radius: 5px;
            }
            #timelineBar QPushButton#main { border-top-right-radius: 0; border-bottom-right-radius: 0; }
            #timelineBar QPushButton#arrow {
                border-top-left-radius: 0; border-bottom-left-radius: 0; border-left: 0;
            }
            #timelineBar QPushButton[active="true"] { background: #36537b; border-color: #79abef; }
            #timelineBar QPushButton:hover, #timelineBar QPushButton:pressed { background: #476795; }
            #timelineBar QPushButton:focus { border-color: #a8cfff; }
            #timelineBar QPushButton#playing { border: 2px solid #ffd46c; }
            #timelineBar QComboBox { padding-left: 4px; }
            #timelineBar QSlider::groove:horizontal { height: 5px; background: #536177; border-radius: 2px; }
            #timelineBar QSlider::sub-page:horizontal { background: #79abef; }
            #timelineBar QSlider::handle:horizontal {
                width: 14px; margin: -5px 0; background: #80b8ff; border-radius: 7px;
            }
        """)
        self._reset = QPushButton("초기화", self._bar)
        self._reset.setToolTip(
            "0초로 정지합니다. 다시 재생할 때까지 다른 동작도 0초에 멈춥니다."
        )
        self._reset.clicked.connect(self.reset.emit)
        self._play = QPushButton(self._bar)
        self._play.clicked.connect(self.toggle.emit)
        self.set_playing(False)
        self._slider = _Scrubber(Qt.Horizontal, self._bar)
        self._slider.setAccessibleName("재생 위치")
        self._slider.valueChanged.connect(lambda ms: self.seek.emit(ms / 1000))
        self._clock = QLabel(self._bar)
        self._clock.setAlignment(Qt.AlignCenter)
        self._speed = QComboBox(self._bar)
        self._speed.setAccessibleName("재생 속도")
        for rate in (0.5, 1, 2):
            self._speed.addItem(f"{rate}×", rate)
        self._speed.setCurrentIndex(1)
        self._speed.currentIndexChanged.connect(
            lambda _: self.speed.emit(self._speed.currentData())
        )
        self._clock_width = 0
        self._duration = None
        self.set_time(0, 0)
        self._bar.setEnabled(False)

    def set_time(self, t: float, duration: float):
        duration = max(0, duration)
        t = min(duration, max(0, t))
        with QSignalBlocker(self._slider):
            self._slider.setRange(0, round(duration * 1000))
            self._slider.setValue(round(t * 1000))
        self._clock.setText(f"{t:.2f} / {duration:.2f}s")
        if duration == self._duration:
            return
        self._duration = duration
        width = (
            self._clock.fontMetrics().horizontalAdvance(
                f"{duration:.2f} / {duration:.2f}s"
            )
            + 4
        )
        if width != self._clock_width:
            self._clock_width = width
            self._reflow()

    def set_playing(self, playing: bool):
        self._play.setText("‖ SPACE" if playing else "▶ SPACE")
        self._play.setAccessibleName("일시 정지" if playing else "재생")
        role = "playing" if playing else ""
        if self._play.objectName() != role:
            self._play.setObjectName(role)
            self._play.style().unpolish(self._play)
            self._play.style().polish(self._play)
            self._play.update()

    def set_clips(self, clips: list[dict], active: str):
        names = tuple(clip["name"] for clip in clips)
        if names != self._names:
            self._names = names
            self._build_groups(names)
        self._bar.setEnabled(bool(names))
        for main, arrow, menu, items in self._groups:
            selected = active in items
            for button in (main, arrow):
                if button and button.property("active") != selected:
                    button.setProperty("active", selected)
                    button.style().unpolish(button)
                    button.style().polish(button)
                    button.update()
            if menu:
                for action in menu.actions():
                    action.setChecked(action.data() == active)
                label = items.get(active, "")
                suffix = label.replace(main.text(), "", 1).strip()
                arrow.full_text = f"{suffix} ▾" if suffix else "▾"
                arrow.setToolTip(label or arrow.accessibleName())
        self._reflow()

    def _build_groups(self, names):
        for main, arrow, menu, _ in self._groups:
            for button in (main, arrow):
                if button:
                    button.hide()
                    button.deleteLater()
        self._groups.clear()
        groups, counts = {}, Counter()
        for raw in names:
            group, label = _clip_title(raw)
            counts[label] += 1
            if counts[label] > 1:
                label += f" ({counts[label]})"
            groups.setdefault(group, {})[raw] = label
        for group, items in groups.items():
            first = next(iter(items))
            main = QPushButton(group, self._bar)
            main.setToolTip(items[first])
            main.clicked.connect(partial(self.choose.emit, first))
            arrow = menu = None
            if len(items) > 1:
                main.setObjectName("main")
                arrow = _MenuButton("▾", self._bar)
                arrow.setObjectName("arrow")
                arrow.setAccessibleName(group + " 목록")
                menu = QMenu(arrow)
                menu.setToolTipsVisible(True)
                for raw, label in items.items():
                    action = menu.addAction(label)
                    action.setData(raw)
                    action.setToolTip(raw)
                    action.setCheckable(True)
                menu.triggered.connect(lambda action: self.choose.emit(action.data()))
                arrow.clicked.connect(partial(self._open_menu, arrow, menu))
                arrow.show()
            main.show()
            self._groups.append((main, arrow, menu, items))

    @staticmethod
    def _open_menu(arrow, menu):
        size = menu.sizeHint()
        menu.popup(
            arrow.mapToGlobal(QPoint(arrow.width() - size.width(), -size.height() - 4))
        )
        menu.setActiveAction(
            next((a for a in menu.actions() if a.isChecked()), menu.actions()[0])
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow()

    def _reflow(self):
        width = self.width()
        compact = width <= 690
        gap = 3 if compact else 5
        slider = (
            max(42, min(90, int(width * 0.35) - 130))
            if compact
            else max(58, min(115, int(width * 0.15) - 60))
        )
        controls = (
            (self._reset, 46),
            (self._play, 68 if compact else 75),
            (self._slider, slider),
            (self._clock, self._clock_width),
            (self._speed, 54),
        )
        transport = sum(w for _, w in controls) + 4 * gap
        widths = []
        for index, (main, arrow, *_) in enumerate(self._groups):
            main_width = main.fontMetrics().horizontalAdvance(main.text()) + 9
            if arrow:
                hide_label = (
                    width <= 550
                    and len(self._groups) >= 2
                    and index >= len(self._groups) - 2
                )
                arrow.setText("▾" if hide_label else arrow.full_text)
                arrow.resize(
                    max(19, arrow.fontMetrics().horizontalAdvance(arrow.text()) + 6), 32
                )
                main_width += arrow.width()
            widths.append(main_width + gap)

        # Keep the transport at the bottom right. Prefer two buttons on the
        # last row over an orphan, then scroll only if neither row can fit.
        prefix = list(accumulate(widths, initial=0))
        split = 0
        required = prefix[-1] + transport
        if required > width - 12 and widths:

            def row_width(i):
                return max(prefix[i] - gap, prefix[-1] - prefix[i] + transport)

            split = min(
                range(1, len(prefix)),
                key=lambda i: (
                    max(0, row_width(i) + 12 - width),
                    abs(len(widths) - 2 - i),
                ),
            )
            required = row_width(split)
        inner = max(width - 12, required)
        bottom = 6 + (32 + gap if split else 0)
        self._bar.resize(inner + 12, bottom + 38)
        for start, end, y, space in (
            (0, split, 6, inner + gap),
            (split, len(widths), bottom, inner - transport),
        ):
            x = 6
            extra = min(12, (space - sum(widths[start:end])) // max(1, end - start))
            for i in range(start, end):
                main, arrow, *_ = self._groups[i]
                w = widths[i] + extra - gap
                main.setGeometry(x, y, w - (arrow.width() if arrow else 0), 32)
                if arrow:
                    arrow.move(x + w - arrow.width(), y)
                x += w + gap
        x = 6 + inner - transport
        for control, w in controls:
            control.setGeometry(x, bottom, w, 32)
            x += w + gap
        scroll_height = (
            self._scroll.horizontalScrollBar().sizeHint().height()
            if inner + 12 > width
            else 0
        )
        self.setFixedHeight(self._bar.height() + scroll_height)
