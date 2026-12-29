"""Native editor. File and image processing run outside the GUI thread."""

import time
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QLineEdit,
    QListWidgetItem,
    QMainWindow,
    QVBoxLayout,
)
from . import edits, layout, tools, shortcuts
from .document import BITS, SCENES, State, by_kind, kind
from .history import History
from .image_link import ImageLink
from .jobs import Jobs
from .placement import Placement
from .motion_import import MotionImport
from .session_ui import SessionUi


class Editor(SessionUi, ImageLink, MotionImport, Placement, Jobs, QMainWindow):
    finished = Signal(object, object)
    job_step = Signal(object, int, str)
    preloaded = Signal(int, int, object)
    fit_done = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.setup_jobs()
        self.doc = State()
        self.history_stack = History()
        self.undo, self.redo = self.history_stack.undo, self.history_stack.redo
        self.recovery = self.help_dialog = None
        self.partial_slot = None
        self._drag = self._fit_key = self._fit_skipped = None
        self._after_fit = None
        self._breakpoint = None
        self._gl_failed = ""
        self._detail = ("", "")
        self.alignments = OrderedDict()
        self.last_projection = None
        self.selected = set()
        self.original = []
        self.busy = self.in_atlas = False
        self.playing = self.resume = False
        self.t = 0.0
        self.speed = 1.0
        self.clip = None
        self.scene_key = "class"
        self.tab = 1
        self.rig = self.image = self.display = None
        self.last_drag = 0
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.tick)
        self._fit_time_ms = 0
        self._seek_fit = QTimer(self)
        self._seek_fit.setSingleShot(True)
        self._seek_fit.setInterval(180)
        self._seek_fit.timeout.connect(self.fit_after_seek)
        layout.setup(self)
        self.textures = self.canvas.cache
        self.setup_recovery_timer()
        self.tool(False)
        self.change_opacity(35)
        self.scene_bar.hide()
        self.trash.hide()
        self.setAcceptDrops(True)
        self.file_list.itemDoubleClicked.connect(
            lambda it: self.apply_partial(
                not self.replace.isChecked(), self.file_list.row(it)
            )
        )
        self.file_list.itemChanged.connect(self.checked_count)
        self.replace.setToolTip("파일을 더블클릭할 때 켜면 교체하고 끄면 덧씌웁니다.")
        self.parts_view.search.textChanged.connect(self.filter.setText)
        self.filter.textChanged.connect(self.parts_view.search.setText)
        self.parts_view.visible_only.toggled.connect(self.visible_only.setChecked)
        self.visible_only.toggled.connect(self.parts_view.visible_only.setChecked)
        shortcuts.install(self)
        self.job(
            "기본 스킨과 모드를 읽는 중…", self.startup, self.started, cancel=False
        )

    def update_key_context(self, previous, new):
        shortcuts.update_context(self, new)

    def shortcut(self, fn):
        if self.busy or not self.rig or self.some.isChecked():
            return
        if isinstance(self.focusWidget(), (QLineEdit, QAbstractSpinBox)):
            return
        fn()

    def notice(self, text):
        self.status.setText(text)
        self.status.setToolTip(text)

    def error(self, text):
        self.pause()
        self.notice("확인 필요 · " + text)
        self.details(text, "확인 필요")

    def started(self, data):
        self.backend, self.original, n, first = data
        self.slot_cache.put(0, self.original)
        if n:
            self.slot_cache.put(n, first)
        leader = self.backend.info["leader"]
        title = leader["name"] + " · " + leader["id"]
        self.who.setText(title)
        self.base_title = "WB Swap 스킨 작업실  ·  " + title
        try:
            initial = State().merge(n, first)
            self.validate_changes(initial)
            self.doc = initial
            self.refresh()
        except Exception as exc:
            if not n:
                raise
            self.backend.info["slotError"] = (
                f"{n}번 모션 오류로 원본을 표시합니다 · {exc}"
            )
            self.doc = State()
            self.refresh()
        self.notice(
            self.backend.info.get("slotError")
            or "준비 완료  ·  Space로 재생하고 휠로 화면을 확대합니다."
        )
        self.warm()
        self.init_recovery(leader["id"])
        if failures := self.backend.info.get("slotErrors"):
            self.details(
                "\n".join(f"{i}번 · {e}" for i, e in failures.items()),
                "읽을 수 없는 모드",
            )
            self.notice("일부 모드는 손상되어 보호 중입니다. 상세 결과를 확인하세요.")

    def sync_combos(self):
        if self.rig:
            self.scene.setCurrentIndex(list(SCENES).index(self.scene_key))
            self.origin.setCurrentIndex(self.row.get("n", -1))
            self.inputs.setCurrentIndex(self._input_index)

    def write_blocked(self):
        return next(
            (str(r["readOnly"]) for r in self.doc.rows.values() if r.get("readOnly")),
            "",
        )

    def headers(self):
        enabled = not self.busy and self.rig is not None and not self.some.isChecked()
        reason = self.write_blocked()
        can_save = enabled and not reason and bool(self.doc.rows or self.doc.results)
        self.save.setEnabled(can_save and bool(self.doc.slot))
        self.save_as.setEnabled(can_save)
        self.save.setToolTip(reason or "현재 번호에 저장  Ctrl+S")
        self.save_as.setToolTip(reason or "저장할 번호 선택  Ctrl+Shift+S")
        self.history_btn.setEnabled(enabled)
        self.trash.setEnabled(enabled and bool(self.doc.pending_mask))
        self.trash.setToolTip("마지막 저장 이후의 결과만 폐기합니다.")
        self.undo_btn.setEnabled(enabled and bool(self.undo))
        self.redo_btn.setEnabled(enabled and bool(self.redo))
        self.delete.setEnabled(
            enabled
            and bool(self.doc.slot)
            and self.doc.slot in self.backend.info["deleteTokens"]
        )
        self.delete.setText(
            "현재 모드 [" + str(self.doc.slot) + "] 삭제"
            if self.doc.slot
            else "현재 모드 삭제"
        )
        if not hasattr(self, "backend"):
            return
        active = (
            getattr(self, "partial_slot", None)
            if self.some.isChecked()
            else self.doc.slot
        )
        for i, b in enumerate(self.slots):
            b.setEnabled(self.exists(i, self.backend.info))
            b.setToolTip(self.backend.info.get("slotErrors", {}).get(i, ""))
            b.setChecked(active == i)
        for k, b in self.scene_buttons.items():
            b.setEnabled(bool(self.doc.mask & BITS[k]))
            b.setChecked(k == self.scene_key)
        self.scene_bar.setVisible(self.tab == 3 and not self.in_atlas)
        if self.scene_bar.isVisible():
            self.scene_bar.adjustSize()
            self.scene_bar.raise_()
        self.trash.setVisible(self.tab == 3 and not self.in_atlas)
        missing = self.needs_picture_transfer()
        self.atlas_notice.setVisible(
            missing and self.tab in (1, 2) and not self.in_atlas and not self._gl_failed
        )
        layout.set_role(self.transplant_btn, "motionNeeded" if missing else "blue")
        self.atlas_btn.setChecked(self.in_atlas)
        for i, b in enumerate(self.tabs):
            b.setChecked(i == self.tab)
        r = self.tabs[3]
        r.setEnabled(bool(self.doc.mask))
        layout.set_role(r, "result" if self.doc.mask else "")
        mark = " *" if self.doc.unsaved else ""
        self.setWindowTitle(self.base_title + mark)
        self.scale.setEnabled(
            bool(self.image) and not self.in_atlas and not self.playing
        )
        self.split_btn.setEnabled(bool(self.image) and not self._gl_failed)
        self.export_note.setText(
            ("이식 결과" if self.tab == 3 else "기준 모션")
            + " 부품을 PNG로 추출합니다."
        )

    def rig_for(self, k, doc=None):
        doc = doc or self.doc
        row = by_kind(doc.rows.values(), k) or by_kind(self.original, k)
        if not row:
            raise ValueError("이 장면의 모션 파일을 찾지 못했습니다.")
        return self.rigs.rig(row["files"]), row

    def snapshot(self):
        return self.doc, self.scene_key, self.tab

    def restore_view(self, state, reset=False, *, still=None):
        self.doc, self.scene_key, self.tab = state
        self.refresh(reset, still=still)

    def change(self, doc, scene=None, tab=None, reset=False, *, still=None):
        key = scene or self.scene_key
        candidate, _ = self.rig_for(kind(key), doc)
        if not self.clips_for(candidate, key):
            if key == "excite" and self.clips_for(candidate, "class"):
                key = "class"
            else:
                raise ValueError("재생할 동작이 없습니다.")
        self.validate_changes(doc)
        before = self.snapshot()
        doc = doc.switch_scene(self.scene_key, key)
        try:
            self.restore_view(
                (doc, key, self.tab if tab is None else tab), reset, still=still
            )
        except Exception:
            self.restore_view(before, True)
            raise
        self.record_edit(before)

    def record_edit(self, before, coalesce=False):
        self.history_stack.record(before, self.snapshot(), coalesce)
        self.draft_changed()
        self.headers()

    def history(self, forward):
        if self.busy or self.some.isChecked():
            return
        self.finish_drag()
        self.last_drag = 0
        try:
            if self.history_stack.step(forward, self.snapshot(), self.restore_view):
                self.draft_changed()
                self.headers()
                self.notice("다시 실행했습니다." if forward else "실행을 취소했습니다.")
        except Exception as exc:
            self.error(str(exc))

    def validate_changes(self, doc):
        for resource, row in doc.rows.items():
            if self.doc.rows.get(resource) is row:
                continue
            k = row["kind"]
            if k in ("class", "vs"):
                rig, _ = self.rig_for(k, doc)
                self.canvas.decoded(edits.atlas_png(row["files"]), rig.pma)
            elif "input.png" in row["files"]:
                self.canvas.decoded(row["files"]["input.png"])

    def load_slot(self, n, force=False):
        if self.some.isChecked() and not force:

            def show(rows):
                self.partial_slot = n
                self.files_header.setText(
                    ("원본" if not n else str(n) + "번 모드") + " · 일부 불러오기"
                )
                with QSignalBlocker(self.file_list):
                    self.file_list.clear()
                    for row in rows:
                        it = QListWidgetItem(row["name"])
                        it.setToolTip(row["resource"])
                        it.setCheckState(Qt.Checked)
                        self.file_list.addItem(it)
                self.checked_count()
                self.headers()
                self.panel(False, show=True)

            return self.job(
                "파일 목록 확인 중…", lambda: self.backend.list_rows(n), show
            )
        if force and self.some.isChecked():
            return self.end_partial()
        warning = (
            f"저장하지 않은 편집에 {n}번 파일을 덮어씁니다. 입력 이미지와 위치 선택은 초기화됩니다. 계속할까요?"
            if n
            else "저장하지 않은 편집과 입력 위치를 비우고 원본을 불러올까요?"
        )
        if self.doc.unsaved and not self.confirm(warning):
            self.headers()
            return

        def loaded(rows):
            self.change(self.doc.merge(n, rows) if n else State(), reset=True)
            label = f"{n}번 모드" if n else "원본"
            reasons = [
                r["name"] + " · " + str(r["readOnly"])
                for r in rows
                if r.get("readOnly")
            ]
            if reasons:
                self.details("\n".join(reasons), "미리보기 전용 파일")
                return self.notice(
                    label + " · 저장할 수 없는 파일이 있습니다. 상세 결과를 확인하세요."
                )
            self.notice(
                label
                + " 불러오기 완료"
                + (
                    " · 이전 모드에서 유지한 파일이 있습니다."
                    if self.doc.rows_dirty
                    else ""
                )
            )

        self.fetch(n, loaded)

    def partial_ui(self, on):
        self.right.setCurrentIndex(int(on))
        self.partial_slot = None
        self.file_list.clear()
        self.files_header.setText("왼쪽에서 번호를 선택하세요")
        self.checked_count()
        if on:
            self.pause()
        self.back.setVisible(on)
        for control in (
            self.stage,
            self.edit_tools,
            self.atlas_btn,
            self.zoom,
            *self.tabs,
        ):
            control.setEnabled(not on)
        self.timeline.setEnabled(not on and not self.in_atlas)
        self.headers()

    def end_partial(self):
        self.all.setChecked(True)
        self.headers()
        if self.width() < 1120:
            self.panel(True, show=self.width() >= 840)

    def checked_count(self, *_):
        count = self.file_list.count()
        selected = sum(
            self.file_list.item(i).checkState() == Qt.Checked for i in range(count)
        )
        self.check_files.setChecked(bool(count) and count == selected)
        self.files_count.setText(f"선택 파일로  ·  {selected}/{count}개")

    def check_file_items(self, on):
        with QSignalBlocker(self.file_list):
            for i in range(self.file_list.count()):
                self.file_list.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.checked_count()

    def apply_partial(self, overlay, single=None):
        n = self.partial_slot
        indices = (
            [single]
            if single is not None
            else [
                i
                for i in range(self.file_list.count())
                if self.file_list.item(i).checkState() == Qt.Checked
            ]
        )
        if n is None or not indices:
            return self.notice("가져올 파일을 선택하세요.")
        if (
            self.doc.unsaved
            and (not overlay or self.doc.workspace_dirty)
            and not self.confirm("선택한 파일에 해당하는 편집과 입력을 교체할까요?")
        ):
            return
        doc = self.doc
        source_rows = self.backend.info["slots"][n - 1] if n else self.original

        def prepare(rows, cmd):
            new = doc.merge(
                n,
                rows,
                partial=True,
                overlay=overlay,
                original=self.original,
                cancel=cmd.check,
                source_rows=source_rows,
            )
            self.prepare_rows(
                [r for k, r in new.rows.items() if doc.rows.get(k) is not r], cmd.check
            )
            return new

        def apply(new):
            self.change(new, reset=True)
            self.end_partial()
            self.notice(f"선택한 파일 {len(indices)}개를 가져왔습니다.")

        self.fetch(n, apply, indices=indices, prepare=prepare)

    def selected_indices(self, n, kinds):
        rows = self.original if not n else self.backend.info["slots"][n - 1]
        return [i for i, r in enumerate(rows) if r["kind"] in kinds]

    def change_rig(self, n):
        k = kind(self.scene_key)
        if not self.allow_rig_change(k):
            self.sync_combos()
            return

        def apply(rows):
            row = by_kind(rows, k)
            if not row:
                raise ValueError("선택한 모션이 없습니다.")
            doc = self.doc.merge(n, [row], partial=True, original=self.original)
            self.change(self.motion_input(doc, self.scene_key), reset=True)

        self.fetch(n, apply, indices=self.selected_indices(n, {k}))

    def allow_rig_change(self, k):
        scope = 3 if k == "class" else 4
        return not self.doc.pending_mask & scope or self.confirm(
            "기준 모션을 바꾸면 이 모션에 배치한 미저장 결과가 사라집니다. 계속할까요?"
        )

    def choices(self, kind_key=None):
        return [0] + [
            i
            for i in range(1, 6)
            if self.exists(i, self.backend.info)
            and (not kind_key or by_kind(self.backend.info["slots"][i - 1], kind_key))
        ]

    def dialog(
        self, title, values=None, scenes=None, confirm="확인", *, with_unmatched=False
    ):
        self.pause()
        if values is not None and not values:
            return None
        d = QDialog(self)
        d.setWindowTitle(title)
        d.setMinimumWidth(385)
        l = QVBoxLayout(d)
        l.setContentsMargins(20, 18, 20, 18)
        l.setSpacing(13)
        l.addWidget(layout.label(title, "heading"))
        selector = QComboBox()
        if values is not None:
            for n in values:
                selector.addItem(f"{n}번 모드" if n else "원본", n)
            l.addWidget(selector)
        checks = {}
        if scenes is not None:
            for k, bit in BITS.items():
                check = QCheckBox(SCENES[k])
                check.setEnabled(bool(bit & scenes))
                check.setChecked(check.isEnabled())
                checks[k] = check
                l.addWidget(check)
            l.addWidget(
                layout.label(
                    "전투와 진화 중 하나만 고르면 공용 부품은 유지합니다.", wrap=True
                )
            )
        if with_unmatched:
            keep = self.unmatched_option()
            l.addWidget(keep)
        actions = QDialogButtonBox()
        actions.addButton("취소", QDialogButtonBox.RejectRole)
        actions.addButton(confirm, QDialogButtonBox.AcceptRole)
        actions.accepted.connect(d.accept)
        actions.rejected.connect(d.reject)
        l.addWidget(actions)
        status = d.exec()
        d.deleteLater()
        if status != QDialog.Accepted:
            return None
        result = (
            selector.currentData(),
            sum(BITS[k] for k, c in checks.items() if c.isChecked()),
        )
        return (*result, keep.isChecked()) if with_unmatched else result

    @staticmethod
    def unmatched_option():
        keep = QCheckBox("연결하지 못한 부품은 기존 그림 유지")
        keep.setChecked(True)
        keep.setToolTip(
            "끄면 선택 범위에서 연결되지 않은 부품은 투명하게 처리합니다. 다른 동작과 공유하는 영역은 보호합니다."
        )
        return keep

    def import_rig(self):
        self.pause()
        path = QFileDialog.getOpenFileName(
            self,
            "모션 파일 직접 열기 · 같은 폴더에 .atlas와 PNG가 필요합니다",
            "",
            "Spine 모션 (*.skel)",
        )[0]
        if not path:
            return
        source = Path(path)
        k = kind(self.scene_key)
        row = self.row

        def read():
            atlas = source.with_suffix(".atlas")
            raw = atlas.read_bytes()
            lines = raw.decode("utf-8-sig").strip().splitlines()
            name = lines[0].strip() if lines else ""
            if (
                not name.lower().endswith(".png")
                or name != Path(name).name
                or ":" in name
            ):
                raise ValueError("모션 파일과 같은 폴더의 PNG 한 장만 지원합니다.")
            files = {
                source.name: source.read_bytes(),
                atlas.name: raw,
                name: (atlas.parent / name).read_bytes(),
            }
            new = dict(
                resource=row["resource"],
                name=row["name"],
                kind=k,
                origin="직접 선택",
                files=files,
            )
            self.prepare_rows([new], self.command.check)
            return new

        def loaded(new):
            if not self.allow_rig_change(k):
                return
            self.change(self.doc.merge(self.doc.slot, [new], partial=True), reset=True)
            self.notice("모션 파일을 열었습니다. 저장하기 전에 기준 모션을 확인하세요.")

        self.job("모션을 확인하는 중…", read, loaded)

    def transplant_parts(self):
        answer = self.dialog(
            "다른 모드 부품 이식",
            sorted(set(self.choices("class") + self.choices("vs"))),
            7,
            "이식하기",
            with_unmatched=True,
        )
        if not answer:
            return
        n, mask, keep = answer
        if not mask:
            return self.notice("이식할 장면을 하나 이상 고르세요.")
        requests = [
            (k, mask & bits) for k, bits in (("class", 3), ("vs", 4)) if mask & bits
        ]
        doc = self.doc

        def prepare(rows, cmd):
            new = doc
            for k, bits in requests:
                donor = by_kind(rows, k)
                if donor is None:
                    raise ValueError(SCENES[k] + " 모션이 없는 모드입니다.")
                rig, target = self.rig_for(k, doc)
                if k in doc.results:
                    target = edits.with_png(target, doc.results[k])
                png = tools.transplant(
                    target["files"],
                    donor["files"],
                    bits,
                    keep_unmatched=keep,
                    cancel=cmd.check,
                )
                self.textures.decode(png, rig.pma)
                new = new.placed(k, png, bits)
            return new

        def finish(doc):
            key = (
                self.scene_key
                if BITS[self.scene_key] & mask
                else next(k for k, b in BITS.items() if mask & b)
            )
            self.change(doc, key, 3)
            self.notice("부품 이식 완료 · 저장 전 결과를 확인하세요.")

        self.fetch(
            n,
            finish,
            indices=self.selected_indices(n, {k for k, _ in requests}),
            prepare=prepare,
        )

    def discard(self):
        answer = self.dialog(
            "폐기할 모션을 선택하세요",
            scenes=self.doc.pending_mask,
            confirm="결과 폐기",
        )
        if not answer or not answer[1]:
            return
        doc = self.doc

        def prepare():
            new = doc.discard(answer[1], lambda k: self.rig_for(k, doc))
            for k, png in new.results.items():
                self.command.check()
                self.textures.decode(png, self.rig_for(k, new)[0].pma)
            return new

        def finish(new):
            k = self.scene_key
            if new.mask and not new.mask & BITS[k]:
                k = next(i for i, b in BITS.items() if new.mask & b)
            self.change(new, k, 3 if new.mask else 0)
            self.notice("선택한 결과를 폐기했습니다. Ctrl+Z로 되돌릴 수 있습니다.")

        self.job("선택한 결과를 되돌리는 중…", prepare, finish)

    @staticmethod
    def clips_for(rig, scene):
        return [
            c
            for c in rig.clips
            if scene == "vs" or ("excite" in c["name"].lower()) == (scene == "excite")
        ]

    def refresh(self, reset=False, *, still=None):
        self.pause()
        k = kind(self.scene_key)
        rig, row = self.rig_for(k)
        changed = self.rig is not rig
        if changed:
            self.cancel_fit()
            self.last_projection = None
            self._fit_key = self._fit_skipped = None
        self.rig, self.row = rig, row
        self.base = self.doc.reference(k, row)
        self.clips = self.clips_for(rig, self.scene_key)
        if not self.clips:
            raise ValueError("이 장면에는 동작이 없습니다.")
        current = self.clip and self.clip["name"]
        self.clip = next((c for c in self.clips if c["name"] == current), self.clips[0])
        if changed or current != self.clip["name"] or reset:
            self.t = 0.0
            self._fit_time_ms = 0
            self.cancel_fit()
            self.canvas.reset_view()
        self.scene.setCurrentIndex(list(SCENES).index(self.scene_key))
        for i, s in enumerate(SCENES):
            source = by_kind(self.doc.rows.values(), kind(s)) or by_kind(
                self.original, kind(s)
            )
            available = bool(source)
            if available and s != "vs" and k == "class":
                available = bool(self.clips_for(rig, s))
            self.scene.model().item(i).setEnabled(available)
        choices = self.choices(k)
        for i in range(6):
            self.origin.model().item(i).setEnabled(i in choices)
        self.origin.setCurrentIndex(row.get("n", -1))
        self.timeline.set_clips(self.clips, self.clip["name"])
        self.refresh_images(still)
        if changed:
            self.selected = {r["name"] for r in rig.regions}
            with QSignalBlocker(self.parts):
                self.parts.clear()
                for i, r in enumerate(rig.regions):
                    item = QListWidgetItem(r["name"])
                    item.setData(Qt.UserRole, i)
                    item.setCheckState(Qt.Checked)
                    self.parts.addItem(item)
            self.thumb.clear()
            self.part_title.clear()
        if self.tab == 3 and not self.doc.mask & BITS[self.scene_key]:
            self.tab = 0
        self.show_tab(self.tab)
        self.filter_parts()
        if self.parts.count() and self.parts.currentRow() < 0:
            self.parts.setCurrentRow(0)

    def show_tab(self, i):
        if not self.rig:
            return
        if self.tab != i:
            self._after_fit = None
        if i == 2:
            self.pause()
        if i == 3 and not self.doc.mask & BITS[self.scene_key]:
            if self.doc.mask:
                return self.choose_scene(
                    next(s for s, b in BITS.items() if self.doc.mask & b), 3
                )
            return self.notice("먼저 이미지를 배치하거나 부품을 이식하세요.")
        if i == 3 and self.comparing_stills:
            self.set_comparison(None)
        self.tab = i
        if self.in_atlas:
            self.parts_view.release_sources()
        self.in_atlas = False
        self.stage.setCurrentIndex(2 if self._gl_failed else 0)
        self.timeline.setEnabled(not self.some.isChecked() and not self._gl_failed)
        display = self.doc.results[kind(self.scene_key)] if i == 3 else self.base
        if self.display is not display or self.canvas.rig is not self.rig:
            self.canvas.set_rig(self.rig, display)
            self.display = display
        self.canvas.set_mode(i)
        self.draw_frame()
        if not self.comparing_stills:
            self.show_motion_placement()
        self.preview_part()
        self.headers()

    def show_motion_placement(self):
        if self.doc.place:
            self.cancel_fit()
            self._fit_key = self._fit_skipped = None
            self.place(self.doc.place)
            self.fit_label.setText("지정한 위치 유지")
        elif self.image and self.tab in (1, 2):
            if self._fit_key != self.fit_key():
                self.place((1.0, 0.0, 0.0))
            if self.placement_pending():
                self.auto_fit()
        elif not self.image:
            self.cancel_fit()
            self.fit_label.setText("입력 이미지 없음")

    def choose_scene(self, key, tab=None):
        if self.busy:
            return
        k = kind(key)
        row = by_kind(self.doc.rows.values(), k) or by_kind(self.original, k)
        if not row:
            self.sync_combos()
            return self.notice("이 장면의 모션 파일을 찾지 못했습니다.")
        rig = self.rigs.cached(row["files"])
        if rig is None:

            def prepare():
                self.prepare_rows([row], self.command.check)
                return self.rigs.rig(row["files"])

            return self.job(
                "장면 준비 중…", prepare, lambda r: self.switch_scene(key, tab, r)
            )
        self.switch_scene(key, tab, rig)

    def switch_scene(self, key, tab, rig):
        old = self.scene_key
        target = self.tab if tab is None else tab
        if target == 3 and not self.doc.mask & BITS[key]:
            target = 0
        if not self.clips_for(rig, key):
            self.scene.setCurrentIndex(list(SCENES).index(old))
            return self.notice("이 모션에는 해당 동작이 없습니다.")
        doc = self.motion_input(self.doc, key) if tab is None else self.doc
        if old == key and doc is self.doc and not self.comparing_stills:
            self.show_tab(target)
            return
        before = self.snapshot()
        self.scene_key = key
        self.tab = target
        self.doc = doc.switch_scene(old, key)
        try:
            self.refresh(reset=True)
        except Exception:
            self.restore_view(before)
            raise
        if before[0].image and not doc.image:
            self.record_edit(before)
        if self.resume and self.tab != 2:
            self.play()

    def pick_clip(self, name):
        c = next((a for a in self.clips if a["name"] == name), None)
        if c is None:
            return
        self.resume_motion_view()
        self.cancel_fit()
        self.clip = c
        self.t = 0.0
        self._fit_time_ms = 0
        self.timeline.set_clips(self.clips, name)
        self.draw_frame()
        self.filter_parts()
        if not self.doc.place and self.image and self.tab in (1, 2):
            self.auto_fit()
        if self.resume:
            self.play()

    def draw_frame(self, elapsed=None):
        self.canvas.show_frame(self.clip["name"], self.t, elapsed)
        self.timeline.set_time(self.t, self.clip["duration"])

    def tick(self):
        if not self.playing:
            return
        now = time.perf_counter()
        elapsed = (now - self.last_time) * self.speed
        self.t = (self.t + elapsed) % max(self.clip["duration"], 0.001)
        self.last_time = now
        try:
            self.draw_frame(elapsed)
        except Exception as exc:
            self.error(f"재생 중단 · {exc}")

    def seek(self, t):
        if not self.clip:
            return
        self.resume_motion_view()
        self.t = max(0.0, min(t, self.clip["duration"]))
        self.draw_frame()
        self.filter_parts()
        if not self.playing and not self.doc.place and not self.in_atlas:
            self.cancel_fit()
            self._fit_time_ms = round(self.t * 1000)
            if self.placement_pending() and self.tab in (1, 2):
                self._seek_fit.start()

    def fit_after_seek(self):
        if (
            not self.busy
            and not self.playing
            and not self.in_atlas
            and self.tab in (1, 2)
            and not self.closing.is_set()
            and self.placement_pending()
        ):
            self.auto_fit()

    def pause(self):
        self.timer.stop()
        self.canvas.playing = self.playing = False
        self.timeline.set_playing(False)
        if self.rig:
            self.filter_parts()
        if hasattr(self, "scale"):
            self.scale.setEnabled(bool(self.image) and not self.in_atlas)

    def play(self):
        if (
            self.busy
            or self.in_atlas
            or not self.clip
            or self._gl_failed
            or self.some.isChecked()
        ):
            return
        self.resume_motion_view()
        self.scale.setEnabled(False)
        if self.tab == 2:
            self.show_tab(0)
        self.playing = self.canvas.playing = self.resume = True
        self.last_time = time.perf_counter()
        self.timeline.set_playing(True)
        self.timer.start()

    def toggle(self):
        if self.playing:
            self.pause()
        else:
            self.play()

    def reset_time(self):
        self.pause()
        self.resume = False
        self.seek(0.0)

    def tool(self, hand):
        self.canvas.hand = hand
        self.layer.setChecked(not hand)
        self.hand.setChecked(hand)

    def change_opacity(self, n):
        self.canvas.opacity = 1 - n / 100

    def filter_parts(self, *_):
        if not self.rig:
            return
        text = self.filter.text().casefold()
        visible = self.visible_only.isChecked()
        found = 0
        for i in range(self.parts.count()):
            it = self.parts.item(i)
            hit = (
                not visible or it.text() in self.rig.visible
            ) and text in it.text().casefold()
            it.setHidden(not hit)
            found += int(hit)
        self.count.setText(f"{len(self.selected)}개 선택")
        self.check_all.setChecked(
            bool(found)
            and all(
                self.parts.item(i).isHidden()
                or self.parts.item(i).text() in self.selected
                for i in range(self.parts.count())
            )
        )

    def check_parts(self, on):
        with QSignalBlocker(self.parts):
            for i in range(self.parts.count()):
                item = self.parts.item(i)
                if not item.isHidden():
                    item.setCheckState(Qt.Checked if on else Qt.Unchecked)
                    (self.selected.add if on else self.selected.discard)(item.text())
        self.filter_parts()

    def part_changed(self, item):
        (
            self.selected.add
            if item.checkState() == Qt.Checked
            else self.selected.discard
        )(item.text())
        self.filter_parts()

    def select_part(self, name):
        matches = self.parts.findItems(name, Qt.MatchExactly)
        if matches:
            self.parts.setCurrentItem(matches[0])

    def preview_part(self, *_):
        item = self.parts.currentItem()
        if item is None or self.display is None:
            return
        region = self.rig.regions[item.data(Qt.UserRole)]
        pm = QPixmap.fromImage(self.canvas.atlas_part(region))
        self.thumb.setPixmap(
            pm.scaled(208, 98, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )
        self.part_title.setText(f"{item.text()} · {pm.width()} × {pm.height()}")
        self.part_title.setToolTip(item.text())
