"""WB Swap standalone skin studio. Direct Python services, native Qt widgets and OpenGL."""

import os
import sys
import logging
from contextlib import suppress
from logging.handlers import RotatingFileHandler
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if not getattr(sys, "frozen", False):
    sys.path[:0] = [
        str(p)
        for p in (
            ROOT.parent / "resource-finder",
        )
        if p.is_dir()
    ]


def prepare_graphics():
    """Configure the matching Qt OpenGL implementation before QApplication."""
    from PySide6 import QtCore
    from PySide6.QtGui import QSurfaceFormat

    software = os.environ.get("QT_OPENGL", "").lower() == "software"
    if software:
        if sys.platform == "win32":
            dll = Path(QtCore.__file__).parent / "opengl32sw.dll"
            if dll.is_file():
                os.environ["QT_OPENGL_DLL"] = str(dll)
        QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_UseSoftwareOpenGL)
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.CoreProfile)
    fmt.setSwapInterval(1)
    QSurfaceFormat.setDefaultFormat(fmt)


def install_log():
    log = logging.getLogger("wb.studio")
    if log.handlers:
        return log
    try:
        directory = (
            Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
            / "WB Swap/logs"
        )
        directory.mkdir(parents=True, exist_ok=True)
        writer = RotatingFileHandler(
            directory / "studio.log",
            maxBytes=1024 * 1024,
            backupCount=2,
            encoding="utf-8",
        )
        writer.setFormatter(logging.Formatter("%(asctime)s  %(message)s"))
        log.addHandler(writer)
    except OSError:
        log.addHandler(logging.NullHandler())
    log.propagate = False
    return log


def watch_owner(window):
    """Follow only the WB Swap window that launched this editor, including restarts."""
    owner = os.environ.get("WB_STUDIO_OWNER")
    if not owner or sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication

    try:
        pid, handle = map(int, owner.split(":"))
    except ValueError:
        return
    if pid <= 0 or handle <= 0:
        return

    # The Tk window disappears on actual close, even if its workers are still
    # exiting. Check both IDs so a recycled window handle cannot keep us open.
    timer = QTimer(window)

    def check():
        if window.closing.is_set():
            timer.stop()
            return
        current = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(
            wintypes.HWND(handle), ctypes.byref(current)
        )
        if current.value == pid or window.busy:
            return
        modal = QApplication.activeModalWidget()
        if modal is not None:
            if modal is window.help_dialog:
                modal.close()
            return
        # Stop before closeEvent enters its own modal confirmation loop.
        # Declining keeps the editor usable without another prompt or a stale
        # owner when the user later restarts with software rendering.
        timer.stop()
        if window.doc.unsaved and window.isVisible():
            window.setWindowState(window.windowState() & ~Qt.WindowMinimized)
            window.raise_()
            window.activateWindow()
            QApplication.alert(window)
        if not window.close():
            os.environ.pop("WB_STUDIO_OWNER", None)
            window.notice("WB Swap이 종료되었습니다. 작업실에서 편집을 계속할 수 있습니다.")

    timer.timeout.connect(check)
    timer.start(350)
    return timer


class StartupProgress:
    """Report just the initial command and readiness to the launching WB Swap."""

    def __init__(self, signal):
        self.signal = signal
        self.timer = self.window = self.command = None
        self.send(4)

    def watch(self, window):
        if self.signal is None:
            return
        from PySide6.QtCore import QTimer

        self.window, self.command = window, window.command
        # The worker may have emitted its first job_step inside Editor.__init__.
        # Its queued GUI slot updates the bar only once the event loop runs.
        window.progress_bar.valueChanged.connect(self._progress)
        self.timer = QTimer(window)
        self.timer.timeout.connect(self._check)
        self.timer.start(60)

    def _progress(self, value):
        if self.window.command is self.command and 6 <= value <= 94:
            self.send(value)

    def _check(self):
        from PySide6.QtWidgets import QApplication

        w = self.window
        if (
            w.closing.is_set()
            or w._gl_failed
            or QApplication.activeModalWidget() is not None
        ):
            self.send(255)
        elif w.busy and w.command is self.command:
            return
        elif w.rig is None:
            self.send(255)
        elif w.canvas.ready and w.fit_command is None:
            self.send(100)

    def send(self, value):
        if self.signal is None:
            return
        try:
            self.signal.send(value)
        except (OSError, ValueError):
            # The launcher may have closed while the editor was starting.
            pass
        else:
            if value < 100:
                return
        signal, self.signal = self.signal, None
        if self.timer is not None:
            self.timer.stop()
            self.timer.deleteLater()
            self.window.progress_bar.valueChanged.disconnect(self._progress)
            self.timer = self.window = self.command = None
        with suppress(OSError, ValueError):
            signal.close()


def main():
    from studio_launch import child_signal

    startup = StartupProgress(child_signal())
    try:
        return run_editor(startup)
    finally:
        # Also release the launcher if setup raises before the GUI loop starts.
        startup.send(255)


def run_editor(startup):
    import ctypes

    import leader_ui
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "WBSwap.NativeSkinStudio"
        )
    prepare_graphics()
    log = install_log()
    app = QApplication([sys.argv[0]])
    app.setApplicationName("WB Swap 스킨 작업실")
    app.setWindowIcon(QIcon(str(leader_ui.ASSETS / "app-icon.ico")))
    app.setStyle("Fusion")
    from native_studio.editor import Editor

    window = Editor()

    def report(kind, error, tb):
        startup.send(255)
        log.error("스킨 작업실 예외", exc_info=(kind, error, tb))
        if sys.stderr:
            traceback.print_exception(kind, error, tb)
        window.error(str(error))

    sys.excepthook = report
    startup.watch(window)
    window.show()
    watch_owner(window)
    return app.exec()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        install_log().exception("스킨 작업실 시작 실패")
        if sys.stderr:
            raise
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None, traceback.format_exc(), "WB Swap 스킨 작업실", 0x10
        )
        sys.exit(1)
