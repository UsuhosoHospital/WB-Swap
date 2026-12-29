"""Hidden Tk, including the exact same IPC from a separate Python process."""

import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import studio_launch as launch


@unittest.skipUnless(sys.platform == "win32", "Windows Tk and named mappings")
class Loading(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()
        cls.addClassCleanup(cls.root.destroy)

    def setUp(self):
        self.reset_launch()

    def reset_launch(self):
        self.done = Mock()
        self.opening = launch.Opening(self.root, "테스트", self.done)
        self.addCleanup(self.opening.finish)
        self.env = os.environ.copy()
        self.env.pop(launch.ENV, None)
        self.proc = Mock()
        self.proc.poll.return_value = None

    def locked(self):
        return self.root.tk.getboolean(self.root.attributes("-disabled"))

    def open(self):
        self.assertFalse(self.locked())
        self.opening.start(self.env, lambda: self.proc)
        self.assertTrue(self.locked())
        self.assertEqual(self.opening.panel.place_info()["anchor"], "sw")
        self.assertEqual(self.opening.fill.cget("bg"), "#73cbbe")
        self.assertEqual(self.opening.fill.master.cget("height"), 7)

    def tick(self):
        self.root.after_cancel(self.opening.timer)
        self.opening._poll()

    def child(self):
        with patch.dict(os.environ, self.env):
            signal = launch.child_signal()
            self.assertNotIn(launch.ENV, os.environ)
            return signal

    def test_other_process_reports_and_success_unlocks(self):
        self.open()
        subprocess.run([sys.executable, "-B", "-c",
                        "import studio_launch as s; c=s.child_signal(); "
                        "c.send(46); c.close()"],
                       cwd=Path(__file__).parent, env=self.env,
                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=15, check=True)
        self.tick()
        self.assertEqual(self.opening.percent, 46)
        self.assertTrue(self.locked())
        signal = self.child()
        signal.send(18)
        self.tick()
        self.assertEqual(self.opening.percent, 46)
        signal.send(100)
        signal.close()
        self.tick()
        self.assertEqual(self.opening.percent, 100)
        self.root.after(250, self.root.quit)
        self.root.mainloop()
        self.done.assert_called_once_with(None)
        self.assertFalse(self.locked())
        self.assertFalse(self.opening.panel.winfo_exists())
        self.assertIsNone(self.child())

    def test_early_exit_and_timeout_release(self):
        for cause in ("exit", "timeout", "abort"):
            with self.subTest(cause=cause):
                self.reset_launch()
                self.open()
                if cause == "exit":
                    self.proc.poll.return_value = 1
                elif cause == "abort":
                    signal = self.child()
                    signal.send(255)
                    signal.close()
                else:
                    self.opening.started -= launch.TIMEOUT + 1
                self.tick()
                self.opening.finish()
                self.done.assert_called_once()
                self.assertTrue(self.done.call_args.args[0])
                self.assertFalse(self.locked())
                self.assertFalse(self.opening.panel.winfo_exists())

    def test_launch_failure_and_existing_disabled_state(self):
        self.root.attributes("-disabled", True)
        self.addCleanup(self.root.attributes, "-disabled", False)
        self.opening.start(self.env, Mock(side_effect=OSError("cannot launch")))
        self.assertTrue(self.locked())
        self.assertIn("cannot launch", self.done.call_args.args[0])
        self.assertFalse(self.opening.panel.winfo_exists())

    def test_late_signal_cannot_unlock_next_launch(self):
        self.open()
        signal = self.child()
        self.opening.finish()
        self.assertFalse(self.locked())
        self.reset_launch()
        self.open()
        signal.send(100)
        signal.close()
        self.tick()
        self.assertTrue(self.locked())
        self.done.assert_not_called()
        self.assertEqual(self.opening.percent, 2)

    def test_invalid_or_missing_token_is_standalone(self):
        with patch.dict(os.environ, {launch.ENV: "broken"}):
            self.assertIsNone(launch.child_signal())
            self.assertIsNone(launch.child_signal())
