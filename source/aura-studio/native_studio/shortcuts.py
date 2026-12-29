"""Shortcut registration and help share the same labels."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QDialog,
    QHBoxLayout,
    QVBoxLayout,
    QGridLayout,
    QLineEdit,
    QScrollArea,
)
from .layout import box, button, label


def bindings(w):
    return [
        (
            "작업과 저장",
            [
                ("Ctrl+S", "현재 모드에 저장", lambda: w.save_slot(w.doc.slot)),
                ("Ctrl+Shift+S", "번호를 지정해 저장", w.save_picker),
                ("Ctrl+Z", "실행 취소", lambda: w.history(False)),
                ("Ctrl+Shift+Z", "다시 실행", lambda: w.history(True)),
                ("Ctrl+Y", "다시 실행", lambda: w.history(True)),
                ("Esc", "작업 또는 선택 취소", w.escape),
                ("F1", "단축키 보기", w.show_shortcuts),
            ],
        ),
        (
            "보기와 재생",
            [
                ("1", "기준 모션", lambda: w.show_tab(0)),
                ("2", "겹쳐 보기", lambda: w.show_tab(1)),
                ("3", "입력 이미지", lambda: w.show_tab(2)),
                ("4", "모션 이식 결과", lambda: w.show_tab(3)),
                ("Space", "재생 · 일시 정지", w.toggle),
                ("Ctrl+0", "캔버스 배율과 위치 초기화", w.canvas.reset_view),
            ],
        ),
        (
            "캔버스에서",
            [
                ("V", "레이어 선택", lambda: w.tool(False)),
                ("H", "캔버스 선택", lambda: w.tool(True)),
                ("휠", "커서 위치를 중심으로 확대 · 축소", None),
                ("휠 드래그", "캔버스 이동", None),
                ("방향키", "선택 도구로 1px 이동", None),
                ("Shift+방향키", "선택 도구로 10px 이동", None),
            ],
        ),
    ]


def install(w):
    w.keys = []
    for _, items in bindings(w):
        for key, _, fn in items:
            if not fn:
                continue
            binding = QShortcut(QKeySequence(key), w)
            binding.setAutoRepeat(False)
            if key in ("Esc", "F1"):
                binding.activated.connect(fn)
            else:
                binding.activated.connect(lambda cb=fn: w.shortcut(cb))
            w.keys.append(binding)
    # Returning early in an activated callback still consumes the keystroke.
    # Disable the bindings while a text or scale editor owns keyboard input.
    QApplication.instance().focusChanged.connect(w.update_key_context)


def update_context(w, new):
    typing = isinstance(new, (QAbstractSpinBox, QLineEdit))
    for key in w.keys:
        if key.key().toString() not in ("Esc", "F1"):
            key.setEnabled(not typing)


def help_window(w):
    dlg = QDialog(w)
    if w.testAttribute(Qt.WA_DontShowOnScreen):
        dlg.setAttribute(Qt.WA_DontShowOnScreen)
    dlg.setWindowTitle("스킨 작업실 · 단축키")
    dlg.setObjectName("shortcutHelp")
    dlg.setStyleSheet("""
    QLabel#keyCap {background:#293951; border:1px solid #4c6888; border-radius:5px;
        color:#e8f4ff; font-size:13px; font-weight:600; padding:4px 9px;}
    QScrollArea {border:0;}
    """)
    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(18, 16, 18, 16)
    top = QHBoxLayout()
    top.addWidget(label("단축키", "title"))
    top.addStretch()
    top.addWidget(label("WB Swap   /   스킨 작업실", "muted"))
    layout.addLayout(top)
    scroller = QScrollArea()
    scroller.setWidgetResizable(True)
    content, sections = box(False, "panel", 14, 12)
    for name, items in bindings(w):
        group = QGridLayout()
        group.setVerticalSpacing(6)
        group.setHorizontalSpacing(16)
        group.setColumnMinimumWidth(0, 102)
        group.setColumnStretch(1, 1)
        group.addWidget(label(name, "gold"), 0, 0, 1, 2)
        for index, (key, title, _) in enumerate(items, 1):
            cap = label(key, "keyCap")
            cap.setAlignment(Qt.AlignCenter)
            group.addWidget(cap, index, 0)
            group.addWidget(label(title), index, 1)
        sections.addLayout(group)
    sections.addStretch()
    scroller.setWidget(content)
    layout.addWidget(scroller, 1)
    tip = label(
        "숫자와 문자 키는 입력란을 편집하는 동안 작동하지 않습니다.", "muted", True
    )
    layout.addWidget(tip)
    close = button("닫기  Esc", dlg.accept, "blue")
    close.setMinimumWidth(112)
    layout.addWidget(close, 0, Qt.AlignRight)
    QShortcut(QKeySequence("F1"), dlg).activated.connect(dlg.accept)
    area = w.screen().availableGeometry()
    dlg.resize(min(478, area.width() - 26), min(904, area.height() - 52))
    return dlg
