"""Offscreen checks for the native editor's initial progress channel."""

import sys
import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import native_app
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QApplication, QProgressBar, QWidget
from native_studio.jobs import Command, Jobs


class Window(QWidget):
    """Use the real queued progress slot without loading assets or creating a GL context."""

    job_step = Signal(object, int, str)
    _progress = Jobs._progress

    def __init__(self):
        super().__init__()
        self.closing = Event()
        self.busy = True
        self._gl_failed = ""
        self.canvas = SimpleNamespace(ready=False)
        self.rig = self.fit_command = None
        self.notice, self.stop_btn = Mock(), Mock()
        self.progress_bar = QProgressBar(self)
        self.progress_bar.setRange(0, 0)
        self.job_step.connect(self._progress, Qt.QueuedConnection)
        self.command = Command(self, cancellable=False)


class StartupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(
            ["test", "-platform", "offscreen"]
        )

    def setUp(self):
        self.signal = Mock()
        self.w = Window()
        self.addCleanup(self.w.deleteLater)

    def watch(self):
        progress = native_app.StartupProgress(self.signal)
        progress.watch(self.w)
        self.addCleanup(progress.send, 255)
        return progress

    def test_queued_first_step_then_canvas_and_fit(self):
        w = self.w
        w.command.progress(6, "early")
        progress = self.watch()
        for value in (18, 55, 73, 94):
            w.command.progress(value, "loading")
        self.app.processEvents()
        expected = [call.send(n) for n in (4, 6, 18, 55, 73, 94)]
        self.assertEqual(self.signal.mock_calls, expected)
        w.busy, w.command, w.rig = False, None, object()
        progress.timer.timeout.emit()
        w.canvas.ready, w.fit_command = True, object()
        progress.timer.timeout.emit()
        self.assertEqual(self.signal.mock_calls, expected)
        w.fit_command = None
        progress.timer.timeout.emit()
        self.assertIsNone(progress.timer)
        w.progress_bar.setValue(60)
        progress.send(255)
        self.assertEqual(
            self.signal.mock_calls, expected + [call.send(100), call.close()]
        )

    def test_later_command_does_not_report_progress(self):
        progress = self.watch()
        self.w.command = Command(self.w)
        self.w.command.progress(55, "later")
        self.app.processEvents()
        self.assertEqual(self.signal.mock_calls, [call.send(4)])
        self.w.rig, self.w.canvas.ready = object(), True
        progress.timer.timeout.emit()
        self.assertEqual(
            self.signal.mock_calls, [call.send(4), call.send(100), call.close()]
        )

    def test_load_failure_graphics_failure_modal_and_close_release_launcher(self):
        for state in ("load", "graphics", "modal", "close"):
            with self.subTest(state=state):
                self.signal.reset_mock()
                self.w.busy = state != "load"
                self.w._gl_failed = "failed" if state == "graphics" else ""
                if state == "close":
                    self.w.closing.set()
                progress = self.watch()
                modal = object() if state == "modal" else None
                with patch.object(QApplication, "activeModalWidget", return_value=modal):
                    progress.timer.timeout.emit()
                self.assertEqual(
                    self.signal.mock_calls, [call.send(4), call.send(255), call.close()]
                )

    def test_exception_before_editor_creation(self):
        module = SimpleNamespace(child_signal=lambda: self.signal)
        with patch.dict(sys.modules, studio_launch=module), patch.object(
            native_app, "run_editor", side_effect=RuntimeError("startup")
        ):
            with self.assertRaisesRegex(RuntimeError, "startup"):
                native_app.main()
        self.assertEqual(
            self.signal.mock_calls, [call.send(4), call.send(255), call.close()]
        )

    def test_standalone_or_disconnected_launcher(self):
        standalone = native_app.StartupProgress(None)
        standalone.watch(self.w)
        self.assertIsNone(standalone.timer)
        self.signal.send.side_effect = [None, BrokenPipeError()]
        self.signal.close.side_effect = BrokenPipeError()
        progress = self.watch()
        self.w.progress_bar.setValue(6)
        self.assertIsNone(progress.timer)
        self.signal.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
