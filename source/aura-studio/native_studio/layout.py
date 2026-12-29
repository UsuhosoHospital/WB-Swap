from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QPushButton,
    QProgressBar,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
)

from .canvas import Canvas
from .document import SCENES
from .parts import PartsView
from .timeline import Timeline

STYLE = """
QMainWindow,QDialog{background:#101620}
QWidget{color:#ebf2ff;font: 14px "Malgun Gothic","Segoe UI",sans-serif}
QFrame#panel,QScrollArea{background:#19212d;border:1px solid #344458;border-radius:8px}
QScrollArea > QWidget > QWidget{background:#19212d}
QFrame#bar{background:#1b2533;border-radius:6px}
QFrame#partial{background:#987980;border:1px solid #ff435a;border-radius:7px}
QLabel#title{font-size:21px;font-weight:700}
QLabel#heading{font-size:16px;font-weight:700;color:#cfe6ff}
QLabel#muted{color:#a7bed7;font-size:12px}
QLabel#gold{color:#ffd46c;font-weight:600}
QLabel#status{color:#91d7ce}
QPushButton,QToolButton,QComboBox,QLineEdit,QDoubleSpinBox,QTextEdit,QPlainTextEdit{background:#233144;color:#eff5ff;border:1px solid #445976;border-radius:5px;padding:6px 9px}
QProgressBar{background:#172334;border-radius:4px;border:0;max-height:7px}
QProgressBar::chunk{background:#73cbbe;border-radius:4px}
QLabel#warning{color:#ffd48c}
QLabel#missingAtlas{color:#ff5d6b;background:transparent;border:1px solid #ff5363;border-radius:5px;padding:6px 9px;font-weight:600}
QFrame#shortFooter{background:#19212d;border-radius:6px}
QScrollArea#rightScroll{background:transparent;border:none}
QPushButton#shortKey{background:#263a51;border-color:#577aa2;color:#ddedff;font-weight:600}
QPushButton#shortKey:hover{background:#304c6d}
QPushButton:hover,QToolButton:hover,QComboBox:hover{border-color:#a8cbf5}
QPushButton:checked,QToolButton:checked,QPushButton#blue,QPushButton#motionNeeded{background:#2d496a;border-color:#467cb8}
QPushButton#motionNeeded{border-color:#ffd46c}
QPushButton#slot:checked,QPushButton#red{background:#982d43;border:1px solid #ec6470;font-weight:700}
QPushButton#save{border:1px solid #ffd46c;font-size:16px;font-weight:600;padding:7px 14px}
QPushButton#gold{border:1px solid #ffd46c;color:#ffd46c}
QPushButton#gold:checked,QPushButton#scene:checked{background:#ffd46c;border-color:#ffd46c;color:#141619;font-weight:700}
QPushButton#result{background:#ffedaa;color:#2b230b;border:1px dashed #ffc433}
QPushButton#result:checked{background:#ffda68}
QPushButton#delete{background:#3a2632;color:#ffcbd0;border:1px solid #a94c5f}
QPushButton#delete:hover{background:#642c40}
QPushButton:disabled,QComboBox:disabled{background:#192431;color:#66798e;border-color:#304052}
QListWidget,QComboBox QAbstractItemView,QMenu{background:#141c28;color:#d6e6fa;border:1px solid #34465d;border-radius:4px;selection-background-color:#36557a}
QListWidget::item{padding:4px}
QListWidget::item:selected,QMenu::item:selected{background:#36557a}
QRadioButton{color:#ffd46c;font-weight:600}
QCheckBox,QRadioButton{spacing:6px}
QScrollBar:vertical{background:#192330;width:11px}
QScrollBar::handle:vertical{background:#50617a;min-height:28px;border-radius:5px}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0}
QSplitter::handle{background:#101620}
"""


def button(text, fn=None, name="", toggle=False):
    b = QPushButton(text)
    if name:
        b.setObjectName(name)
    if fn:
        b.clicked.connect(lambda _=False: fn())
    b.setCheckable(toggle)
    b.setFocusPolicy(Qt.NoFocus)
    b.setCursor(Qt.PointingHandCursor)
    return b


def set_role(widget, name):
    if widget.objectName() != name:
        widget.setObjectName(name)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()


def label(text, name="muted", wrap=False):
    w = QLabel(text)
    w.setObjectName(name)
    w.setWordWrap(wrap)
    return w


def box(horizontal=False, name="", margin=0, space=7):
    w = QFrame()
    if name:
        w.setObjectName(name)
    l = (QHBoxLayout if horizontal else QVBoxLayout)(w)
    l.setContentsMargins(margin, margin, margin, margin)
    l.setSpacing(space)
    return w, l


def line(layout, *widgets):
    h = QHBoxLayout()
    h.setSpacing(6)
    for w in widgets:
        if w is None:
            h.addStretch()
        else:
            h.addWidget(w)
    layout.addLayout(h)
    return h


def setup(w):
    w.setStyleSheet(STYLE)
    w.setWindowTitle("WB Swap  ·  스킨 작업실")
    w.setMinimumSize(670, 402)
    area = w.screen().availableGeometry()
    w.resize(min(1760, area.width() - 20), min(1110, area.height() - 30))
    root, layout = box(margin=9, space=9)
    w.setCentralWidget(root)
    bar, h = box(True, "bar", 11, 12)
    icon = QLabel()
    icon.setPixmap(w.windowIcon().pixmap(32, 32))
    h.addWidget(icon)
    h.addWidget(label("WB Swap", "title"))
    w.sub_title = label("스킨 작업실", "heading")
    h.addWidget(w.sub_title)
    w.who = label("", "gold")
    h.addWidget(w.who)
    h.addStretch()
    w.left_btn = button("도구", lambda: w.panel(True), "", True)
    w.right_btn = button("부품", lambda: w.panel(False), "", True)
    h.addWidget(w.left_btn)
    h.addWidget(w.right_btn)
    w.left_btn.hide()
    w.right_btn.hide()
    w.undo_btn = button("↶ 실행 취소", lambda: w.history(False))
    w.redo_btn = button("↷ 다시 실행", lambda: w.history(True))
    w.save = button("현재 모드에 저장", lambda: w.save_slot(w.doc.slot), "save")
    w.save_as = button("번호를 지정해 저장", w.save_picker, "save")
    for b in (w.undo_btn, w.redo_btn, w.save, w.save_as):
        h.addWidget(b)
    layout.addWidget(bar)
    panes = QSplitter()
    panes.setHandleWidth(9)
    panes.setChildrenCollapsible(False)
    w.panes = panes
    layout.addWidget(panes, 1)
    side, l = box(margin=13, space=9)
    w.left, left_layout = box(space=6)
    w.left.setMinimumWidth(245)
    w.left.setMaximumWidth(350)
    scroll = w.tool_scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setMinimumWidth(244)
    scroll.setMaximumWidth(350)
    scroll.setWidget(side)
    left_layout.addWidget(scroll, 1)
    footer, foot = box(True, "shortFooter", 6, 5)
    w.history_btn = button("저장 기록", w.previous_versions)
    w.help_btn = button("단축키(F1)", w.show_shortcuts, "shortKey")
    foot.addWidget(w.history_btn, 1)
    foot.addWidget(w.help_btn, 1)
    left_layout.addWidget(footer)
    panes.addWidget(w.left)
    l.addWidget(label("모드 불러오기", "heading"))
    w.all = QRadioButton("전체 불러오기 모드")
    w.all.setChecked(True)
    w.some = QRadioButton("일부만 불러오기 모드")
    l.addWidget(w.all)
    l.addWidget(label("같은 파일은 교체하고 나머지는 유지합니다.", wrap=True))
    l.addWidget(w.some)
    l.addWidget(label("원본이나 번호를 누른 뒤 파일을 고르세요.", wrap=True))
    w.slots = [
        button(str(i) if i else "원본", lambda i=i: w.load_slot(i), "slot", True)
        for i in range(6)
    ]
    for b in w.slots:
        b.setStyleSheet("padding:6px 4px;")
    line(l, *w.slots)
    w.back = button("작업실로 복귀", w.end_partial, "blue")
    l.addWidget(w.back)
    w.back.hide()
    w.edit_tools, tools = box(space=9)
    l.addWidget(w.edit_tools)
    l = tools
    w.image_link = QCheckBox("연동")
    w.image_link.setChecked(True)
    w.image_link.setToolTip(
        "기준 모션을 고르면 장면에 맞는 이미지를 선택합니다.\n"
        "이미지를 고르면 기준 모드의 같은 그림과 비교합니다."
    )
    w.image_link.toggled.connect(w.toggle_image_link)
    w.inputs = QComboBox()
    w.inputs.setAccessibleName("비교할 이미지")
    w.inputs.setMinimumContentsLength(5)
    w.inputs.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    w.inputs.activated.connect(w.load_input)
    line(l, w.image_link, w.inputs).setStretch(1, 1)
    l.addSpacing(6)
    l.addWidget(label("01　기준 모션", "heading"))
    w.origin = QComboBox()
    w.origin.addItems(["원본", "1", "2", "3", "4", "5"])
    w.origin.activated.connect(w.change_rig)
    w.scene = QComboBox()
    w.scene.addItems(list(SCENES.values()))
    w.scene.activated.connect(lambda i: w.choose_scene(list(SCENES)[i]))
    line(l, w.origin, w.scene).setStretch(1, 1)
    w.transplant_btn = button("다른 모드 모션 이식", w.transplant, "blue")
    l.addWidget(w.transplant_btn)
    l.addWidget(button("다른 모드 부품 이식", w.transplant_parts))
    l.addWidget(button("모션 파일 직접 열기…", w.import_rig))
    w.rig_note = label("", "status", True)
    l.addWidget(w.rig_note)
    l.addWidget(label("02　분해할 이미지", "heading"))
    line(
        l,
        button("UI 초상화", lambda: w.builtin("portrait")),
        button("시작 정지", lambda: w.builtin("still")),
    )
    l.addWidget(button("이미지 파일 선택", w.open_picture))
    w.picture_name = label("", "muted", True)
    l.addWidget(w.picture_name)
    l.addWidget(label("03　선택 도구", "heading"))
    w.layer = button("레이어 선택 (V)", lambda: w.tool(False), "", True)
    w.hand = button("캔버스 선택 (H)", lambda: w.tool(True), "", True)
    for b in (w.layer, w.hand):
        b.setStyleSheet("font-size:13px;padding:6px 4px")
    line(l, w.layer, w.hand)
    line(
        l,
        label("위치 맞추기", "heading"),
        None,
        button("자동 맞춤", lambda: w.auto_fit(True), "blue"),
    )
    w.fit_label = label("자동 맞춤 준비 중", "status", True)
    l.addWidget(w.fit_label)
    w.scale = QDoubleSpinBox()
    w.scale.setDecimals(3)
    w.scale.setRange(0.001, 100000.0)
    w.scale.setSingleStep(1.0)
    w.scale.setSuffix(" %")
    w.scale.setValue(100)
    w.scale.setToolTip(
        "입력 이미지의 가로세로 비율을 유지하고 중심을 기준으로 확대·축소합니다."
    )
    w.scale.setKeyboardTracking(False)
    w.scale.valueChanged.connect(w.change_scale)
    line(l, label("이미지 배율"), None, w.scale)
    w.xy = label("")
    line(l, label("기준 겹침"), None, w.xy)
    w.opacity = QSlider(Qt.Horizontal)
    w.opacity.setRange(0, 100)
    w.opacity.setValue(35)
    w.opacity.valueChanged.connect(w.change_opacity)
    line(l, w.opacity, button("초기화", w.reset_position))
    l.addWidget(
        label(
            "휠로 확대·축소, 가운데 버튼으로 이동\\n방향키로 레이어를 1px씩 이동합니다.".replace(
                "\\n", "\n"
            ),
            wrap=True,
        )
    )
    w.guard = QCheckBox("색 차이가 큰 부분 보호")
    l.addWidget(w.guard)
    w.split_btn = button("현재 동작 자동 배치", w.split, "blue")
    l.addWidget(w.split_btn)
    l.addStretch()
    center, cl = box(False, "panel", 6, 5)
    center.setMinimumWidth(540)
    w.center = center
    panes.addWidget(center)
    tabs = QHBoxLayout()
    tabs.setSpacing(5)
    w.tabs = [
        button(s, lambda i=i: w.show_tab(i), "", True)
        for i, s in enumerate(
            ["기준 모션", "겹쳐 보기", "입력 이미지", "모션 이식 결과"]
        )
    ]
    for b in w.tabs:
        b.setStyleSheet("padding:6px 5px;font-size:13px")
        tabs.addWidget(b)
    w.trash = button("결과 폐기", w.discard, "delete")
    w.trash.setStyleSheet("padding:6px 4px;font-size:12px")
    tabs.addWidget(w.trash)
    tabs.addStretch()
    w.atlas_btn = button("분해본 보기", w.atlas_view, "gold", True)
    w.atlas_btn.setStyleSheet("padding:5px 6px;font-size:13px")
    tabs.addWidget(w.atlas_btn)
    w.zoom = button("100%", lambda: w.canvas.reset_view())
    w.zoom.setStyleSheet("font-size:12px;padding:4px")
    tabs.addWidget(w.zoom)
    cl.addLayout(tabs)
    w.stage = QStackedWidget()
    w.canvas = Canvas()
    w.canvas.zoomChanged.connect(lambda n: w.zoom.setText(str(n) + "%"))
    w.canvas.moved.connect(w.move_layer)
    w.canvas.gestureStarted.connect(w.start_drag)
    w.canvas.gestureFinished.connect(w.finish_drag)
    w.canvas.failed.connect(w.gl_error, Qt.QueuedConnection)
    w.canvas.initialized.connect(w.gl_ready, Qt.QueuedConnection)
    w.stage.addWidget(w.canvas)
    w.parts_view = PartsView()
    w.parts_view.chosen.connect(w.select_part)
    w.stage.addWidget(w.parts_view)
    w.gl_page, gl = box(False, "bar", 18, 14)
    gl.addStretch()
    gl.addWidget(label("모션 화면을 열 수 없습니다", "heading"))
    w.gl_reason = label("", "warning", True)
    gl.addWidget(w.gl_reason)
    gl.addWidget(
        label(
            "OpenGL 3.3 이상이 필요합니다. 그래픽 드라이버를 확인하거나 소프트웨어 렌더링으로 다시 실행하세요.",
            "muted",
            True,
        )
    )
    w.gl_retry = button("소프트웨어로 다시 실행", w.software_restart, "blue")
    line(gl, button("진단 정보 복사", w.copy_diagnostics), w.gl_retry, None)
    gl.addStretch()
    w.stage.addWidget(w.gl_page)
    cl.addWidget(w.stage, 1)
    w.scene_bar, row = box(True, "bar", 5, 4)
    w.scene_buttons = {}
    for k, title in SCENES.items():
        b = button(title, lambda k=k: w.choose_scene(k), "scene", True)
        row.addWidget(b)
        w.scene_buttons[k] = b
    w.scene_bar.setParent(w.canvas)
    w.scene_bar.move(10, 10)
    w.scene_bar.hide()
    # This overlay lives outside the rendered image, so it never enters
    # reference frames, alignment, or exported PNGs.
    overlay = QVBoxLayout(w.canvas)
    overlay.setSizeConstraint(QLayout.SetNoConstraint)
    overlay.setContentsMargins(10, 10, 10, 10)
    w.atlas_notice = label(
        "이 모션에 사용할 분해본이 없습니다. [다른 모드 모션 이식]을 실행해주세요.",
        "missingAtlas",
    )
    w.atlas_notice.setAttribute(Qt.WA_TransparentForMouseEvents)
    overlay.addWidget(w.atlas_notice)
    overlay.addStretch()
    w.atlas_notice.ensurePolished()
    w.atlas_notice.setMaximumWidth(w.atlas_notice.sizeHint().width() + 2)
    w.atlas_notice.setWordWrap(True)
    w.atlas_notice.hide()
    w.timeline = Timeline()
    w.timeline.choose.connect(w.pick_clip)
    w.timeline.seek.connect(w.seek)
    w.timeline.toggle.connect(w.toggle)
    w.timeline.reset.connect(w.reset_time)
    w.timeline.speed.connect(lambda s: setattr(w, "speed", s))
    cl.addWidget(w.timeline)
    w.right = QStackedWidget()
    w.right_scroll = QScrollArea()
    w.right_scroll.setObjectName("rightScroll")
    w.right_scroll.setWidgetResizable(True)
    w.right_scroll.setMinimumWidth(230)
    w.right_scroll.setMaximumWidth(380)
    w.right_scroll.setWidget(w.right)
    panes.addWidget(w.right_scroll)
    normal, r = box(False, "panel", 10, 7)
    w.right.addWidget(normal)
    w.count = label("")
    line(r, label("부품 목록", "heading"), None, w.count)
    w.check_all = QCheckBox("전체")
    w.check_all.clicked.connect(w.check_parts)
    w.visible_only = QCheckBox("현재 동작")
    w.visible_only.toggled.connect(w.filter_parts)
    line(r, w.check_all, None, w.visible_only)
    w.filter = QLineEdit()
    w.filter.setPlaceholderText("부품 이름 검색")
    w.filter.textChanged.connect(w.filter_parts)
    r.addWidget(w.filter)
    w.parts = QListWidget()
    w.parts.itemChanged.connect(w.part_changed)
    w.parts.currentItemChanged.connect(w.preview_part)
    r.addWidget(w.parts, 1)
    w.thumb = QLabel()
    w.thumb.setFixedHeight(102)
    w.thumb.setAlignment(Qt.AlignCenter)
    w.thumb.setStyleSheet("background:#101825;border-radius:5px")
    r.addWidget(w.thumb)
    w.part_title = label("", wrap=True)
    r.addWidget(w.part_title)
    w.export_btn = button("PNG 추출", w.export)
    line(r, button("부품 교체", w.replace_part), w.export_btn)
    w.export_note = label("", "muted", True)
    r.addWidget(w.export_note)
    w.delete = button("현재 모드 삭제", w.delete_slot, "delete")
    r.addWidget(w.delete)
    partial, p = box(False, "partial", 10, 8)
    w.right.addWidget(partial)
    w.files_header = label("일부만 불러오기", "heading")
    p.addWidget(w.files_header)
    w.check_files = QCheckBox("전체")
    w.check_files.clicked.connect(w.check_file_items)
    w.replace = QCheckBox("대체")
    w.replace.setChecked(True)
    line(p, w.check_files, w.replace)
    w.file_list = QListWidget()
    p.addWidget(w.file_list, 1)
    w.files_count = label("선택 파일로", "heading")
    p.addWidget(w.files_count)
    line(
        p,
        button("교체하기", lambda: w.apply_partial(False), "red"),
        button("덧씌우기", lambda: w.apply_partial(True), "red"),
    )
    p.addWidget(button("취소", w.end_partial))
    w.some.toggled.connect(w.partial_ui)
    panes.setStretchFactor(1, 1)
    panes.setSizes([284, max(565, w.width() - 611), 294])
    w.status = label("작업실 준비 중…", "status")
    w.status.setMinimumWidth(0)
    w.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    w.progress_bar = QProgressBar()
    w.progress_bar.setTextVisible(False)
    w.progress_bar.setFixedWidth(126)
    w.stop_btn = button("취소  Esc", w.escape, "delete")
    w.details_btn = button("상세 결과", w.show_details)
    for b in (w.progress_bar, w.stop_btn, w.details_btn):
        b.hide()
    line(layout, w.status, w.progress_bar, w.stop_btn, w.details_btn).setStretch(0, 1)
