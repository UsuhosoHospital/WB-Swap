"""Hidden Windows launcher and Qt close checks, with no game or MOD access."""

import os
import sys
import tkinter as tk
import unittest
from threading import Event
from unittest.mock import Mock, patch

import native_app  # Set up the source launcher's local dependency paths.
import app
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow
from native_studio.document import State
from native_studio.session_ui import SessionUi


class Studio(QMainWindow):
    """Use the actual editor close handler without starting its asset loader."""

    closeEvent = SessionUi.closeEvent

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WA_DontShowOnScreen)
        self.doc = State()
        self.busy = False
        self.help_dialog = self.recovery = None
        self.closing = Event()
        self.close_workers = self.closing.set
        self.confirm = Mock(return_value=False)
        self.notice, self.pause = Mock(), Mock()
        self._draft_timer, self._draft_watch = QTimer(self), QTimer(self)
        self.parts_view, self.canvas, self.history_stack = Mock(), Mock(), Mock()


@unittest.skipUnless(sys.platform == "win32", "Win32 window ownership")
class StudioLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication(["test", "-platform", "offscreen"])
        cls.root = tk.Tk()
        cls.root.withdraw()
        cls.addClassCleanup(cls.root.destroy)

    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("WB_STUDIO_OWNER", None)
        a = self.launcher = app.App.__new__(app.App)
        a.root = tk.Toplevel(self.root)
        a.root.withdraw()
        self.addCleanup(lambda: a.root.destroy() if a.root.winfo_exists() else None)
        a.work, a.status = Mock(card=False), Mock()
        a.test, a.busy, a.check_task = True, False, None
        a.picked, a.items, a.active_slot = ["1605"], [], 0
        a.variants = lambda lid: []
        a.byid = {"1605": {"name": "테스트"}}
        a.dat = a.steam = a.mod = a.sk = a.backup = tk.StringVar(self.root)

    def launch(self, frozen=False):
        with patch.object(sys, "frozen", frozen, create=True), patch.object(
            app.subprocess, "Popen"
        ) as start:
            self.launcher.open_studio("1605")
        args, kwargs = start.call_args
        self.assertEqual(args[0][-1], "1605")
        self.assertEqual("--studio" in args[0], frozen)
        self.launcher.studio_loading.finish()
        return kwargs["env"]["WB_STUDIO_OWNER"]

    def studio(self, owner):
        os.environ["WB_STUDIO_OWNER"] = owner
        w = Studio()
        self.addCleanup(w.deleteLater)
        return w, native_app.watch_owner(w)

    def test_loading_blocks_repeat_launch_and_cleans_up_on_parent_close(self):
        a = self.launcher
        a.busy, a.discovering = True, True
        with patch.object(app.subprocess, "Popen") as start:
            a.open_studio("1605")
            loading = a.studio_loading
            self.assertTrue(a.root.tk.getboolean(a.root.attributes("-disabled")))
            self.assertEqual(a.wheel(Mock(delta=120)), "break")
            a.open_studio("1605")
            a.open_studio("1605")
            start.assert_called_once()
            self.assertIs(loading, a.studio_loading)
            self.assertNotIn(app.studio_launch.ENV, os.environ)
            self.assertIn(app.studio_launch.ENV, start.call_args.kwargs["env"])
            loading.finish()
            self.assertIsNone(a.studio_loading)
            self.assertFalse(a.root.tk.getboolean(a.root.attributes("-disabled")))
            a.busy = False
            a.open_studio("1605")
            self.assertEqual(start.call_count, 2)
            a.close()
            self.assertIsNone(a.studio_loading)
            self.assertFalse(a.root.winfo_exists())

    def test_only_this_window_and_all_its_editors(self):
        token = self.launch()
        self.assertEqual(self.launch(frozen=True), token)
        self.assertEqual(token, f"{os.getpid()}:{self.launcher.root.winfo_id()}")
        self.assertNotIn("WB_STUDIO_OWNER", os.environ)
        standalone = Studio()
        self.addCleanup(standalone.deleteLater)
        self.assertIsNone(native_app.watch_owner(standalone))
        first, timer = self.studio(token)
        second, other_timer = self.studio(token)
        unrelated, unrelated_timer = self.studio(f"{os.getpid()}:{self.root.winfo_id()}")
        self.launcher.busy = True
        with patch.object(app.messagebox, "showinfo"):
            self.launcher.close()
        timer.timeout.emit()
        self.assertFalse(first.closing.is_set())
        self.launcher.busy = False
        self.launcher.close()
        timer.setInterval(5)
        QTest.qWait(60)
        other_timer.timeout.emit()
        unrelated_timer.timeout.emit()
        self.assertTrue(first.closing.is_set() and second.closing.is_set())
        self.assertFalse(unrelated.closing.is_set() or standalone.closing.is_set())

    def test_late_start_busy_and_existing_dialog(self):
        token = self.launch()
        self.launcher.close()
        w, timer = self.studio(token)
        w.busy = True
        timer.timeout.emit()
        self.assertFalse(w.closing.is_set())
        w.busy = False
        dialog = QDialog(w)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.open()
        timer.timeout.emit()
        self.assertFalse(w.closing.is_set())
        dialog.reject()
        w.help_dialog = dialog
        dialog.open()
        timer.timeout.emit()
        self.assertFalse(dialog.isVisible())
        timer.timeout.emit()
        self.assertTrue(w.closing.is_set())

    def test_software_restart_keeps_owner(self):
        token = self.launch()
        w, timer = self.studio(token)
        w.backend = Mock(info={"leader": {"id": "1605"}})
        with patch.object(app.subprocess, "Popen") as restart:
            SessionUi.software_restart(w)
        env = restart.call_args.kwargs["env"]
        self.assertEqual(env["WB_STUDIO_OWNER"], token)
        self.assertEqual(env["QT_OPENGL"], "software")
        self.assertTrue(w.closing.is_set())
        timer.timeout.emit()
        self.assertFalse(timer.isActive())
        replacement, watcher = self.studio(env["WB_STUDIO_OWNER"])
        watcher.timeout.emit()
        self.assertFalse(replacement.closing.is_set())
        self.launcher.close()
        watcher.timeout.emit()
        self.assertTrue(replacement.closing.is_set())

    def test_unsaved_decline_detaches_and_accept_closes(self):
        token = self.launch()
        self.launcher.close()
        for accept in (False, True):
            with self.subTest(accept=accept):
                w, timer = self.studio(token)
                w.doc = State(dirty=True)
                w.confirm.return_value = accept
                timer.timeout.emit()
                self.assertFalse(timer.isActive())
                w.confirm.assert_called_once()
                self.assertEqual(w.closing.is_set(), accept)
                if not accept:
                    self.assertTrue(w.doc.unsaved)
                    self.assertNotIn("WB_STUDIO_OWNER", os.environ)
                    w.history_stack.clear.assert_not_called()
                    w.notice.assert_called_once()

    def test_recycled_handle_has_different_process(self):
        w, timer = self.studio(f"{os.getpid()+1}:{self.launcher.root.winfo_id()}")
        timer.timeout.emit()
        self.assertTrue(w.closing.is_set())


if __name__ == "__main__":
    unittest.main()
