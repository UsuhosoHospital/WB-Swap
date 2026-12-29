"""One short-lived Windows shared progress value for each studio launch."""

from contextlib import suppress
import mmap
import os
import re
import time
import uuid

ENV = "WB_STUDIO_START"
READY = 100
ABORTED = 255
TIMEOUT = 180
GREEN = "#73cbbe"


class _Signal:
    def __init__(self, token, *, create=False):
        # The second byte distinguishes an active parent from a stale token.
        self.data = mmap.mmap(-1, 2, tagname="Local\\WB_Swap_Start_" + token)
        if create:
            self.data[:] = b"\0\x01"
        elif not self.data[1]:
            self.data.close()
            raise ValueError("Inactive studio launch")

    def send(self, value):
        self.data[0] = value

    def read(self):
        return self.data[0]

    def close(self):
        self.data.close()


def parent_signal(env):
    token = env[ENV] = uuid.uuid4().hex
    return _Signal(token, create=True)


def child_signal():
    """Consume the token so restart helpers never inherit the launch."""
    token = os.environ.pop(ENV, "")
    if os.name == "nt" and re.fullmatch("[0-9a-f]{32}", token):
        with suppress(OSError, ValueError):
            return _Signal(token)
    return None


class Opening:
    """Guard the launcher until its own editor's first canvas is ready."""

    def __init__(self, root, name, on_finish):
        self.root, self.name, self.on_finish = root, name, on_finish
        self.signal = self.panel = self.timer = self.disabled = None
        self.percent = 2

    def start(self, env, spawn):
        import tkinter as tk

        try:
            self.signal = parent_signal(env)
            self.disabled = self.root.attributes("-disabled")
            self.root.attributes("-disabled", True)
            # Stay at the bottom of the window even when the main view scrolls.
            self.panel = tk.Frame(self.root, bg="#191f29", padx=14, pady=9)
            self.label = tk.Label(self.panel, bg="#191f29", fg="#eaf0fa",
                                  font=("맑은 고딕", 11, "bold"), anchor="w")
            self.label.pack(fill="x", pady=(0, 5))
            track = tk.Frame(self.panel, bg="#172334", height=7)
            track.pack(fill="x")
            self.fill = tk.Frame(track, bg=GREEN)
            self._show(self.percent)
            self.panel.place(anchor="sw", rely=1, relwidth=1)
            self.panel.lift()
            self.root.update_idletasks()
            self.started = time.monotonic()
            self.proc = spawn()
            self.timer = self.root.after(50, self._poll)
        except Exception as exc:
            self.finish("스킨 작업실을 열 수 없습니다. " + str(exc))

    def _show(self, value):
        self.percent = value
        self.label.configure(text=f"{self.name} 스킨 작업실 불러오는 중  {value}%")
        self.fill.place(relwidth=value/100, relheight=1)

    def _poll(self):
        self.timer = None
        if self.on_finish is None:
            return
        try:
            value = self.signal.read()
            if value == READY:
                self._show(READY)
                self.timer = self.root.after(130, self.finish)
            elif value == ABORTED or self.proc.poll() is not None:
                self.finish("스킨 작업실 준비가 중단되었습니다.")
            elif time.monotonic() - self.started >= TIMEOUT:
                self.finish("작업실 준비가 지연되어 입력을 다시 켰습니다. 열린 작업실을 확인해주세요.")
            else:
                if self.percent < value < READY:
                    self._show(value)
                self.timer = self.root.after(50, self._poll)
        except Exception as exc:
            self.finish("스킨 작업실의 시작 상태를 확인할 수 없습니다. " + str(exc))

    def finish(self, error=None):
        import tkinter as tk

        done, self.on_finish = self.on_finish, None
        if done is None:
            return
        if self.timer is not None:
            with suppress(tk.TclError):
                self.root.after_cancel(self.timer)
        if self.signal is not None:
            with suppress(OSError, ValueError):
                self.signal.close()
        if self.panel is not None:
            with suppress(tk.TclError):
                self.panel.destroy()
        if self.disabled is not None:
            with suppress(tk.TclError):
                self.root.attributes("-disabled", self.disabled)
        done(error)
