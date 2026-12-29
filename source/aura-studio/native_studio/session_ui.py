"""Native actions which cross the boundary of the editor's in-memory document."""

from collections import Counter
from datetime import datetime
import logging
import os
from pathlib import Path
import subprocess
import sys
import traceback

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
)

from . import layout, shortcuts
from .backend import SlotConflict
from .document import SCENES, State
from .recovery import RecoverySession


class SessionUi:
    def show_shortcuts(self):
        if self.help_dialog is None:
            self.help_dialog = shortcuts.help_window(self)
        self.help_dialog.open()

    def details(self, text, title="상세 결과"):
        self._detail = title, text
        self.details_btn.setVisible(bool(text))
        self.details_btn.setToolTip(title)

    def show_details(self):
        title, info = self._detail
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        body = QVBoxLayout(dialog)
        body.addWidget(layout.label(title, "heading"))
        text = QPlainTextEdit(info)
        text.setReadOnly(True)
        body.addWidget(text)
        body.addWidget(layout.button("닫기", dialog.accept, "blue"))
        dialog.resize(min(640, self.width()), min(472, self.height() - 30))
        dialog.exec()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "right_scroll"):
            return
        width = event.size().width()
        view = 2 if width >= 1120 else 1 if width >= 840 else 0
        self.sub_title.setVisible(width >= 1050)
        self.who.setVisible(width >= 850)
        compact = width < 965
        self.undo_btn.setText("↶" if compact else "↶ 실행 취소")
        self.redo_btn.setText("↷" if compact else "↷ 다시 실행")
        self.undo_btn.setToolTip("실행 취소  Ctrl+Z")
        self.redo_btn.setToolTip("다시 실행  Ctrl+Shift+Z")
        self.save.setText("저장" if compact else "현재 모드에 저장")
        self.save_as.setText("번호 저장" if compact else "번호를 지정해 저장")
        if view == self._breakpoint:
            return
        self._breakpoint = view
        self.left_btn.setVisible(view != 2)
        self.right_btn.setVisible(view != 2)
        self.left.setVisible(view >= 1)
        self.right_scroll.setVisible(view == 2)
        self.center.show()
        self.panel_checks()

    def panel_checks(self):
        self.left_btn.setChecked(not self.left.isHidden())
        self.right_btn.setChecked(not self.right_scroll.isHidden())

    def panel(self, left, show=None):
        if self._breakpoint == 2:
            return
        side, other = (
            (self.left, self.right_scroll) if left else (self.right_scroll, self.left)
        )
        on = side.isHidden() if show is None else show
        if on:
            other.hide()
        side.setVisible(on)
        self.center.setVisible(self._breakpoint != 0 or not on)
        self.panel_checks()

    def setup_recovery_timer(self):
        self._draft_timer = QTimer(self)
        self._draft_timer.setSingleShot(True)
        self._draft_timer.setInterval(2000)
        self._draft_timer.timeout.connect(self._submit_draft)
        self._draft_watch = QTimer(self)
        self._draft_watch.setInterval(4000)
        self._draft_watch.timeout.connect(self.check_drafts)

    def init_recovery(self, lid):
        try:
            self.recovery = RecoverySession(lid, original=self.original)
        except Exception as e:
            self.notice(f"자동 복구를 시작하지 못했습니다 · {e}")
            return
        self._draft_watch.start()
        QTimer.singleShot(0, self.offer_recovery)

    def check_drafts(self):
        if self.recovery and not self.busy and (reason := self.recovery.take_error()):
            self.notice(reason)
            self.details(reason, "자동 복구 확인")

    def offer_recovery(self):
        if not self.recovery or self.closing.is_set():
            return
        try:
            drafts = self.recovery.candidates()
        except (OSError, ValueError) as e:
            return self.notice(f"자동 복구 목록을 확인하지 못했습니다 · {e}")
        for draft in drafts:
            when = datetime.fromtimestamp(draft.updated).strftime("%Y-%m-%d %H:%M")
            name = str(draft.slot) + "번" if draft.slot else "미지정"
            answer = QMessageBox.question(
                self,
                "자동 복구",
                f"{when} · {name} · {SCENES[draft.scene]}\n완료하지 않은 작업을 복구할까요?\n\n예를 누르면 별도 작업으로 엽니다. 아니요는 이 임시본을 버리고, 취소는 다음에 다시 묻습니다.",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                QMessageBox.Yes,
            )
            if answer == QMessageBox.Cancel:
                return
            if answer == QMessageBox.No:
                try:
                    self.recovery.discard(draft)
                except (OSError, ValueError) as e:
                    self.notice(f"임시본 상태가 바뀌었습니다 · {e}")
                continue

            def read():
                view = self.recovery.load(draft)
                doc = view[0]
                self.prepare_rows(doc.rows.values(), self.command.check)
                if doc.image:
                    self.textures.decode(doc.image)
                for k, png in doc.results.items():
                    rig = self.rig_for(k, doc)[0]
                    self.textures.decode(png, rig.pma)
                return view

            def restore(view):
                before = self.snapshot()
                try:
                    self.restore_view(view, True)
                except Exception:
                    self.restore_view(before, True)
                    raise
                self.record_edit(before)

                # Keep the old recovery copy until its replacement is durable.
                def replace():
                    self.recovery.save(*view)
                    self.recovery.discard(draft)

                self.job(
                    "복구본을 확인하는 중…",
                    replace,
                    lambda _: self.notice(
                        "편집을 복구했습니다. 번호를 지정해 저장하세요."
                    ),
                    cancel=False,
                )

            self.job("임시 작업을 불러오는 중…", read, restore)
            return

    def _submit_draft(self):
        if self.recovery:
            self.recovery.submit(*self.snapshot())

    def draft_changed(self):
        if self.recovery:
            if self.doc.unsaved:
                self._draft_timer.start()
            else:
                self._draft_timer.stop()
                self._submit_draft()

    def confirm(self, text):
        return (
            QMessageBox.question(
                self,
                "WB Swap 스킨 작업실",
                text,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def save_picker(self):
        answer = self.dialog("저장할 번호를 선택하세요", range(1, 6), confirm="저장")
        if answer:
            self.save_slot(answer[0])

    def reload_latest(self, n):
        if self.doc.unsaved and not self.confirm(
            "현재 편집을 비우고 최신 저장본을 읽을까요?"
        ):
            return
        self.read_epoch += 1
        self.slot_cache.drop(n)

        def read():
            info = self.backend.refresh_slot(n)
            if not self.exists(n, info):
                raise ValueError(
                    info.get("slotErrors", {}).get(
                        n, "이 번호에 읽을 수 있는 모드가 없습니다."
                    )
                )
            values = self.backend.load(n)
            self.prepare_rows(values, self.command.check)
            return values

        self.job(
            "최신 모드를 읽는 중…",
            read,
            lambda values: self.change(State().merge(n, values), reset=True),
        )

    def resolve_conflict(self, n, reason):
        self.pause()
        box = QMessageBox(self)
        box.setWindowTitle("저장할 모드가 변경되었습니다")
        box.setText(f"{n}번을 덮어쓰지 않고 현재 편집을 유지했습니다.")
        box.setInformativeText(str(reason))
        other = box.addButton("다른 번호에 저장", QMessageBox.AcceptRole)
        reload_button = box.addButton("최신본 불러오기", QMessageBox.ActionRole)
        keep = box.addButton("편집 계속", QMessageBox.RejectRole)
        box.setDefaultButton(keep)
        box.setEscapeButton(keep)
        box.exec()
        if box.clickedButton() is other:
            choices = [
                i
                for i in range(1, 6)
                if i != n and i not in self.backend.info.get("slotErrors", {})
            ]
            if not choices:
                return self.notice(
                    "저장 가능한 다른 번호가 없습니다. 저장 기록을 확인하세요."
                )
            choices.sort(key=lambda i: self.exists(i, self.backend.info))
            answer = self.dialog("다른 번호에 저장", choices, confirm="저장")
            if answer:
                self.save_slot(answer[0])
        elif box.clickedButton() is reload_button:
            self.reload_latest(n)

    def save_slot(self, n):
        if self.busy or self.some.isChecked():
            return
        if blocked := self.write_blocked():
            return self.notice(blocked)
        if not (self.doc.rows or self.doc.results):
            return self.notice("먼저 저장할 모드를 불러오거나 이미지를 배치하세요.")
        if not n:
            return self.save_picker()
        if problem := self.backend.info.get("slotErrors", {}).get(n):
            return self.error(
                f"{n}번을 보호 중입니다. 저장 기록에서 복원하거나 다른 번호를 선택하세요. · {problem}"
            )
        doc = self.doc
        expected = (
            doc.slot_revision
            if n == doc.slot
            else self.backend.info["revisions"].get(n, "")
        )
        rows = doc.output(self.rig_for)
        readonly = next((r["readOnly"] for r in rows if r.get("readOnly")), "")
        if readonly:
            return self.notice(readonly)
        sources = Counter(r.get("origin", "원본") for r in rows)
        mixed = len(sources) > 1 or any("+" in key for key in sources)
        warnings = []
        if doc.workspace_dirty:
            warnings.append(
                "배치하지 않은 입력 이미지나 위치 변경은 모드에 저장되지 않습니다."
            )
        if mixed:
            warnings.append(
                "여러 출처를 합쳐 저장합니다.\n"
                + "  ·  ".join(f"{key} {count}개" for key, count in sources.items())
            )
        if self.exists(n, self.backend.info):
            target = self.backend.info["slots"][n - 1]
            old = {r["resource"] for r in target}
            new = {r["resource"] for r in rows}
            warnings.append(f"추가 {len(new - old)}개 · 교체 {len(new & old)}개")
            missing = old - new
            if missing:
                warnings.append(
                    f"기존 {n}번에만 있는 파일 {len(missing)}개는 새 저장본에서 빠집니다."
                )
            warnings.append("기존 모드를 새 저장본으로 교체합니다.")
        if warnings and not self.confirm(
            "\n\n".join(warnings + [f"{n}번에 파일 {len(rows)}개를 저장할까요?"])
        ):
            return

        def saved(result):
            if isinstance(result, SlotConflict):
                return self.resolve_conflict(n, result)
            self._committed(
                n,
                result,
                doc,
                f"{n}번 모드 저장 완료 · 게임 적용은 WB Swap에서 진행하세요.",
            )

        self.read_epoch += 1

        def write():
            cmd = self.command
            try:
                return self.backend.save(
                    n,
                    rows,
                    expected_revision=expected,
                    cancel=cmd.check,
                    progress=cmd.progress,
                    begin_commit=cmd.begin_commit,
                )
            except SlotConflict as exc:
                return SlotConflict(str(exc))

        self.job("모드 파일 저장 중…", write, saved)

    def _committed(self, n, result, doc, message):
        # A committed disk write is never retried as the result of a UI error.
        self.slot_cache.drop(n)
        self.history_stack.clear()
        try:
            if result.rows:
                self.slot_cache.put(n, result.rows)
                self.doc = doc.after_save(n, result.rows, original=self.original)
            else:
                self.doc = State()
            if not doc.slot and not doc.rows and not doc.results:
                self.scene_key, self.tab = "class", 1
            self.draft_changed()
            self.refresh(True)
            self.headers()
        except Exception:
            self.details(traceback.format_exc(), "저장 후 화면 갱신 오류")
            self.notice(
                f"{n}번 파일 처리는 완료됐습니다. 화면 갱신에 실패해 다시 열어야 합니다."
            )
            return
        if result.refresh_error:
            self.details(result.refresh_error, "저장 이후 확인 사항")
            self.notice(message + " · 목록 갱신을 확인하세요.")
        else:
            if self.doc.workspace_dirty:
                message += " · 미배치 입력은 작업실에 남아 있습니다."
            self.notice(message)
        self.warm()

    def delete_slot(self):
        n = self.doc.slot
        warning = (
            "저장하지 않은 변경과 실행 취소 기록도 사라집니다.\n"
            if self.doc.unsaved
            else ""
        )
        if not n or not self.confirm(
            warning + f"모드 {n}의 기존 파일과 작업실 저장본을 휴지통으로 보낼까요?"
        ):
            return
        self.read_epoch += 1
        expected = self.doc.slot_revision
        self.job(
            "모드 삭제 중…",
            lambda: self.backend.delete(n, expected_revision=expected),
            lambda r: self._committed(
                n, r, State(), "선택한 모드를 휴지통으로 보냈습니다."
            ),
            cancel=False,
        )

    def previous_versions(self):
        answer = self.dialog("저장 기록을 볼 번호", range(1, 6), confirm="기록 확인")
        if not answer:
            return
        n = answer[0]
        self.job(
            "저장 기록 확인 중…",
            lambda: self.backend.history(n),
            lambda rows: self.version_list(n, rows),
        )

    def version_list(self, n, rows):
        d = QDialog(self)
        d.setWindowTitle(f"{n}번 모드 · 저장 기록")
        body = QVBoxLayout(d)
        body.addWidget(layout.label(f"{n}번 모드 저장 기록", "heading"))
        entries = QListWidget()
        body.addWidget(entries)
        for row in rows:
            when = datetime.fromtimestamp(row["created"]).strftime(
                "%Y-%m-%d   %H:%M:%S"
            )
            label = "현재" if row["current"] else "직전" if row["previous"] else "이전"
            entries.addItem(
                f"{label}    {when}    ·   {row['count']}개    ·   {row['size'] / 1048576:.1f} MiB"
            )
        if not rows:
            body.addWidget(layout.label("복원할 수 있는 저장 기록이 없습니다."))
        body.addWidget(
            layout.label(
                "기록 정리는 최근 3개와 1 GiB를 기준으로 오래된 기록을 휴지통으로 보냅니다. 현재와 직전 기록은 보호합니다.",
                "muted",
                True,
            )
        )
        actions = QDialogButtonBox()
        restore = actions.addButton("선택 복원", QDialogButtonBox.AcceptRole)
        prune = actions.addButton("기록 정리", QDialogButtonBox.ActionRole)
        latest = actions.addButton("최신 다시 읽기", QDialogButtonBox.ActionRole)
        actions.addButton("닫기", QDialogButtonBox.RejectRole)
        actions.accepted.connect(d.accept)
        actions.rejected.connect(d.reject)
        prune.clicked.connect(lambda: d.done(2))
        latest.clicked.connect(lambda: d.done(3))
        body.addWidget(actions)
        restore.setEnabled(False)
        entries.currentRowChanged.connect(
            lambda i: restore.setEnabled(i >= 0 and not rows[i]["current"])
        )
        prune.setEnabled(len(rows) > 2)
        d.resize(min(536, self.width() - 20), min(432, self.height() - 20))
        action = d.exec()
        if action == 2:
            if not self.confirm(
                f"{n}번의 오래된 저장 기록만 휴지통으로 보낼까요?\n현재와 직전 기록은 남습니다."
            ):
                return
            token = rows[0]["pointerToken"]
            self.job(
                "기록 정리 중…",
                lambda: self.backend.prune(n, expected_token=token),
                lambda count: self.notice(
                    f"오래된 저장 기록 {count}개를 휴지통으로 보냈습니다."
                ),
                cancel=False,
            )
        elif action == 3:
            self.reload_latest(n)
        elif action == QDialog.Accepted and entries.currentRow() >= 0:
            revision = rows[entries.currentRow()]["revision"]
            if not self.confirm(
                f"{n}번을 선택한 저장 시점으로 복원할까요?\n저장하지 않은 현재 작업과 실행 취소 기록은 사라집니다."
            ):
                return
            self.read_epoch += 1
            token = rows[entries.currentRow()]["pointerToken"]
            self.job(
                "모드 복원 중…",
                lambda: self.backend.restore(n, revision, expected_token=token),
                lambda r: self._committed(
                    n, r, State(), f"{n}번 저장 기록을 복원했습니다."
                ),
                cancel=False,
            )

    def gl_ready(self):
        if self.closing.is_set():
            return
        recovering = bool(self._gl_failed)
        self._gl_failed = ""
        if self.rig and not self.in_atlas:
            self.stage.setCurrentIndex(0)
            if recovering:
                self.headers()
            if not self.busy and self.tab in (1, 2) and self.placement_pending():
                self.auto_fit()

    def gl_error(self, message):
        if self.closing.is_set():
            return
        self._gl_failed = message
        logging.getLogger("wb.studio").error(self.diagnostics())
        self.pause()
        self.cancel_fit()
        self.gl_reason.setText(message)
        self.gl_retry.setEnabled(os.environ.get("QT_OPENGL") != "software")
        self.stage.setCurrentIndex(2)
        self.timeline.setEnabled(False)
        self.headers()
        self.details(self.diagnostics(), "그래픽 초기화 오류")
        self.notice("그래픽 초기화 실패 · 진단 정보와 소프트웨어 실행을 확인하세요.")

    def diagnostics(self):
        from PySide6.QtCore import qVersion

        return "\n".join(
            (
                self.windowTitle(),
                "Qt " + qVersion(),
                "OpenGL · " + self.canvas.driver,
                "표시 방식 · " + os.getenv("QT_OPENGL", "자동"),
                self._gl_failed,
            )
        )

    def copy_diagnostics(self):
        QApplication.clipboard().setText(self.diagnostics())
        self.notice("진단 정보를 복사했습니다.")

    def software_restart(self):
        if self.busy or self.doc.unsaved:
            return self.notice(
                "실행 중인 작업을 마치고 변경을 저장한 뒤 다시 시도하세요."
            )
        if not hasattr(self, "backend"):
            return self.notice("작업실 준비가 끝난 뒤 다시 시도하세요.")
        frozen = getattr(sys, "frozen", False)
        main = (
            "--studio"
            if frozen
            else str(Path(__file__).resolve().parents[1] / "native_app.py")
        )
        args = [sys.executable, main, str(self.backend.info["leader"]["id"])]
        if "--test" in sys.argv:
            args.append("--test")
        env = dict(
            os.environ,
            QT_OPENGL="software",
            WB_STUDIO_SLOT=str(self.doc.slot),
            PYINSTALLER_RESET_ENVIRONMENT="1",
        )
        try:
            subprocess.Popen(
                args, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
        except OSError as e:
            return self.error(str(e))
        self.close()

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
            self.notice("작업을 마친 뒤 닫을 수 있습니다.")
            return
        self.pause()
        if self.doc.unsaved and not self.confirm(
            "저장하지 않은 변경과 입력 위치를 버리고 닫을까요?"
        ):
            event.ignore()
            return
        self._draft_timer.stop()
        self._draft_watch.stop()
        self.close_workers()
        if self.recovery:
            try:
                self.recovery.close()
            except OSError:
                traceback.print_exc()
        self.parts_view.release_sources()
        self.canvas.rig = self.rig = None
        self.history_stack.clear()
        event.accept()
