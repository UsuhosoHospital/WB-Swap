"""Foreground commands, speculative reads and byte-budgeted editor resources."""

from concurrent.futures import CancelledError, ThreadPoolExecutor, TimeoutError
from threading import Event, Lock
import sys
import logging
import traceback
from PySide6.QtCore import Qt, QTimer

from . import edits
from .backend import Backend
from .document import State
from .resources import Slots, RigStore, MIB, TOTAL, WORKSPACE, private_bytes


class Command:
    def __init__(self, editor, cancellable=True):
        self.cancelled = Event()
        self.cancellable = cancellable
        self.editor = editor
        self._fence = Lock()

    def cancel(self):
        with self._fence:
            if not self.cancellable:
                return False
            self.cancelled.set()
            return True

    def begin_commit(self):
        with self._fence:
            self.check()
            self.cancellable = False
        self.progress(98, "저장본을 확정하는 중…")

    def check(self):
        if self.cancelled.is_set():
            raise CancelledError()

    def progress(self, value, message):
        self.check()
        self.editor.job_step.emit(self, value, message)


class Jobs:
    def setup_jobs(self):
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="studio-action")
        self.warm_pool = ThreadPoolExecutor(1, thread_name_prefix="studio-idle")
        self.fit_pool = ThreadPoolExecutor(1, thread_name_prefix="studio-fit")
        self.closing = Event()
        self.command = self.fit_command = None
        self.preloading = None
        self.read_epoch = 0
        self.slot_cache = Slots()
        self.rigs = RigStore()
        self.finished.connect(self.completed, Qt.QueuedConnection)
        self.job_step.connect(self._progress, Qt.QueuedConnection)
        self.preloaded.connect(self._preloaded, Qt.QueuedConnection)
        self.fit_done.connect(self.finish_fit, Qt.QueuedConnection)

    def _progress(self, command, value, message):
        if command is not self.command or command.cancelled.is_set():
            return
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(value)
        self.stop_btn.setVisible(command.cancellable)
        self.notice(message)

    def job(self, text, work, done, *, cancel=True):
        if self.busy or self.closing.is_set():
            return
        self.cancel_fit()
        self.command = cmd = Command(self, cancel)
        self.busy = True
        self.pause()
        self.panes.setEnabled(False)
        self.panes.setCursor(Qt.BusyCursor)
        self.stop_btn.setEnabled(True)
        self.stop_btn.setVisible(cancel)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
        self.notice(text)
        self.headers()

        def run():
            cmd.check()
            result = work()
            cmd.check()
            return result

        fut = self.pool.submit(run)
        fut.add_done_callback(lambda f: self.finished.emit(f, done))

    def completed(self, f, done):
        cmd, self.command = self.command, None
        self.busy = False
        self.panes.setEnabled(True)
        self.panes.unsetCursor()
        self.stop_btn.hide()
        self.progress_bar.hide()
        self.notice("준비 완료")
        try:
            cmd.check()
            done(f.result())
        except CancelledError:
            self.sync_combos()
            self.notice("취소했습니다. 기존 작업을 유지합니다.")
        except Exception as exc:
            self.sync_combos()
            self.error(str(exc))
            logging.getLogger("wb.studio").exception("작업 오류")
            if sys.stderr:
                traceback.print_exc()
            if not self.rig:
                self.details(traceback.format_exc(), "시작 오류")
        if not self.rig:
            self.panes.setEnabled(False)
        self.headers()
        if not self.busy:
            self.trim_memory()
            # The command may have cancelled an automatic fit while reading.
            if (
                self.rig
                and self.image
                and self.tab in (1, 2)
                and self.placement_pending()
            ):
                self.auto_fit()

    def escape(self):
        if self.busy:
            if self.command and self.command.cancel():
                self.stop_btn.setEnabled(False)
                self.notice("현재 단계를 마치고 취소합니다…")
            else:
                self.notice("파일을 확정하는 동안은 취소할 수 없습니다.")
        elif self.fit_command:
            self.cancel_fit()
            self._fit_skipped = self.fit_key()
            self.fit_label.setText("맞춤 취소 · 기존 위치 유지")
        elif self.some.isChecked():
            self.end_partial()
        elif self.in_atlas:
            self.show_tab(self.tab)
        elif self.playing:
            self.pause()

    def prepare_rows(self, rows, check):
        # Called off the GUI thread. QImage is safe here. Widget operations,
        # QPixmap and GPU upload remain on the GUI thread.
        for row in rows:
            check()
            files = row["files"]
            if row["kind"] in ("class", "vs"):
                rig = self.rigs.rig(files)
                self.textures.decode(edits.atlas_png(files), rig.pma)
            elif "input.png" in files:
                self.textures.decode(files["input.png"])
        check()

    def startup(self):
        cmd = self.command
        cmd.progress(6, "리더와 저장 기록 확인 중…")
        data = self.backend_factory()
        slot = data.info["selectedSlot"]
        first = []
        cmd.progress(18, "게임 원본과 선택한 모드 불러오는 중…")
        if slot and self.exists(slot, data.info):
            with ThreadPoolExecutor(1, thread_name_prefix="selected") as worker:
                initial = worker.submit(data.load, slot)
                rows = data.load(0)
                try:
                    first = initial.result()
                except Exception as exc:
                    data.info["slotError"] = (
                        f"{slot}번 모드를 열 수 없어 원본을 표시합니다 · {exc}"
                    )
        else:
            rows = data.load(0)
        cmd.progress(55, "원본 뼈대와 이미지 준비 중…")
        primary = ("class", "portrait")
        self.prepare_rows([r for r in rows if r["kind"] in primary], cmd.check)
        if first:
            try:
                cmd.progress(73, "선택한 모드의 부품과 모션 확인 중…")
                self.prepare_rows(first, cmd.check)
                State().merge(slot, first)
            except CancelledError:
                raise
            except Exception as exc:
                data.info["slotError"] = (
                    f"{slot}번 모션 오류로 원본을 표시합니다 · {exc}"
                )
                first = []
        cmd.progress(94, "캔버스 준비 중…")
        return data, rows, slot if first else 0, first

    @staticmethod
    def backend_factory():
        import studio

        lid = next((arg for arg in sys.argv[1:] if arg.isdigit()), "1605")
        studio.configure(lid, testing="--test" in sys.argv)
        return Backend()

    @staticmethod
    def exists(n, info):
        return not n or (
            n not in info.get("slotErrors", {})
            and n <= len(info["slots"])
            and bool(info["slots"][n - 1])
        )

    def warm(self):
        self.read_epoch += 1
        self.warm_queue = [0] + [
            n
            for n in range(1, 6)
            if self.exists(n, self.backend.info) and self.slot_cache.get(n) is None
        ]
        QTimer.singleShot(100, self._next_warm)

    def _next_warm(self):
        if self.closing.is_set() or not self.warm_queue or self.preloading is not None:
            return
        if self.busy or self.playing:
            QTimer.singleShot(500, self._next_warm)
            return
        if private_bytes() >= WORKSPACE or self.slot_cache.limit <= 0:
            return
        n, epoch = self.warm_queue.pop(0), self.read_epoch

        def check():
            if self.closing.is_set() or epoch != self.read_epoch:
                raise CancelledError()

        def read():
            check()
            rows = self.original if not n else self.backend.load(n, cancel=check)
            self.prepare_rows(
                [r for r in rows if n or r["kind"] in ("vs", "still")], check
            )
            return rows

        f = self.warm_pool.submit(read)
        self.preloading = n, epoch, f
        f.add_done_callback(
            lambda done: (
                None if self.closing.is_set() else self.preloaded.emit(n, epoch, done)
            )
        )

    def _preloaded(self, n, epoch, future):
        self.preloading = None
        if self.closing.is_set():
            return
        if (
            n
            and epoch == self.read_epoch
            and not future.cancelled()
            and not future.exception()
        ):
            self.slot_cache.put(n, future.result())
        self.trim_memory()
        QTimer.singleShot(100, self._next_warm)

    def fetch(self, n, cb, *, indices=None, prepare=None):
        if self.busy:
            return
        if n in getattr(self, "warm_queue", ()):
            self.warm_queue.remove(n)
        reading = self.preloading
        pending = (
            reading[2]
            if reading and reading[:2] == (n, self.read_epoch) and indices is None
            else None
        )
        old = self.slot_cache.get(n) if indices is None else None

        def finish(result):
            rows, extra = result
            if indices is None:
                self.slot_cache.put(n, rows)
            cb(extra if prepare else rows)

        def load():
            cmd = self.command
            cmd.progress(10, "모드 파일 확인 중…")

            def progress(done, total):
                cmd.progress(
                    10 + int(done * 42 / total), f"모드 파일 확인 중 · {done}/{total}"
                )

            if pending:
                while not pending.done():
                    cmd.check()
                    try:
                        pending.result(0.08)
                    except TimeoutError:
                        pass
                rows = self.backend.validate(
                    n, pending.result(), cancel=cmd.check, progress=progress
                )
            elif old is not None:
                rows = self.backend.validate(
                    n, old, cancel=cmd.check, progress=progress
                )
            else:
                rows = self.backend.load(
                    n, indices, cancel=cmd.check, progress=progress
                )
            cmd.progress(55, "이미지와 모션 준비 중…")
            self.prepare_rows(rows, cmd.check)
            extra = prepare(rows, cmd) if prepare else None
            cmd.progress(97, "화면에 반영하는 중…")
            return rows, extra

        self.job("파일을 불러오는 중…", load, finish)

    def trim_memory(self):
        usage = private_bytes()
        if usage < WORKSPACE:
            return
        if not self.in_atlas:
            self.parts_view.release_sources()
            self.last_projection = None
        self.alignments.clear()
        self.textures.trim(192 * MIB)
        self.rigs.trim(96 * MIB)
        self.slot_cache.trim(256 * MIB)
        if usage > TOTAL - 512 * MIB:
            self.slot_cache.trim()
            self.textures.trim()
            self.rigs.trim()
            self.read_epoch += 1
            self.warm_queue = []
            self.fit_label.setToolTip(
                "메모리 사용량이 높아 미리 읽기를 멈췄습니다. 편집 중인 파일은 유지됩니다."
            )

    def close_workers(self):
        self.closing.set()
        self.read_epoch += 1
        self.cancel_fit()
        for pool in (self.warm_pool, self.fit_pool, self.pool):
            pool.shutdown(wait=False, cancel_futures=True)
        self.rigs.trim()
        self.textures.trim()
        self.slot_cache.trim()
