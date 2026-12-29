"""Native portable verification. Run once in a dedicated --test process."""

import hashlib
import math
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path


def _check(condition, message):
    if not condition:
        raise RuntimeError(message)


def _empty_slot(studio, number):
    temp = getattr(studio, "test_folder", None)
    _check(
        "--test" in sys.argv and isinstance(temp, tempfile.TemporaryDirectory),
        "The editor test folder was not initialized.",
    )
    root = Path(temp.name).resolve(strict=True)
    store = studio.studio_save
    _check(
        store.ROOT is not None and Path(store.ROOT).resolve() == root,
        "Refusing to write outside the isolated editor store.",
    )
    folder = store._slot(studio.lid, number)
    _check(
        folder.resolve() == root / studio.lid / str(number) and not folder.exists(),
        "The verification slot must be empty and inside the test folder.",
    )
    return folder


def _fingerprint(rows):
    return {
        (row["resource"], name): hashlib.sha256(data).digest()
        for row in rows
        for name, data in row["files"].items()
    }


def run():
    """Render, edit, save and reload the installed assets without opening a desktop window."""
    _check("--test" in sys.argv, "Native verification requires --test.")
    os.environ.update(WB_STUDIO_SLOT="0", WB_STUDIO_MOD="", WB_STUDIO_SK="")
    os.environ.pop("WB_STUDIO_CACHE_DIR", None)
    os.environ.pop("WB_STUDIO_RECOVERY_DIR", None)
    from PySide6.QtCore import QEventLoop, Qt
    from native_app import prepare_graphics, StartupProgress
    from studio_launch import child_signal
    from PySide6.QtWidgets import QApplication, QPushButton

    import studio

    from . import shortcuts
    from .document import State, by_kind
    from .editor import Editor
    from .edits import atlas_png

    slot = 4
    _check(
        QApplication.instance() is None, "Use a separate editor verification process."
    )
    prepare_graphics()
    app = QApplication([sys.argv[0]])
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)
    errors = []
    previous = sys.excepthook

    def exception(kind, value, tb):
        errors.append("".join(traceback.format_exception(kind, value, tb)))

    def invisible(widget):
        widget.setAttribute(Qt.WA_DontShowOnScreen)
        widget.setAttribute(Qt.WA_ShowWithoutActivating)
        widget.setWindowFlag(Qt.WindowDoesNotAcceptFocus)

    def wait(label, ready, timeout=45):
        deadline = time.monotonic() + timeout
        while True:
            app.processEvents(QEventLoop.AllEvents, 20)
            _check(not errors, "\n".join(errors))
            _check(not window._gl_failed, window._gl_failed)
            _check(
                not window.status.text().startswith("확인 필요"), window.status.text()
            )
            if ready():
                return
            _check(
                time.monotonic() < deadline,
                f"{label} timed out · {window.status.text()}",
            )
            time.sleep(0.01)

    def unexpected_prompt(text):
        raise RuntimeError("Unexpected verification prompt · " + text)

    sys.excepthook = exception
    window = None
    startup = StartupProgress(child_signal())
    try:
        window = Editor()
        startup.watch(window)
        invisible(window)
        window.confirm = unexpected_prompt
        window.resize(1240, 820)
        window.show()
        wait("Editor startup", lambda: not window.busy, 90)
        canvas = window.canvas
        _check(
            window.rig and window.image and not window.doc.unsaved, window.status.text()
        )
        _check(
            window.backend._studio is studio and not window.doc.slot,
            "Expected the original skin.",
        )
        _empty_slot(studio, slot)
        original = _fingerprint(window.original)
        baseline = atlas_png(by_kind(window.original, "class")["files"])
        wait("OpenGL initialization", lambda: canvas.ready, 8)
        wait("Automatic fit", lambda: window.fit_command is None)
        wait("Launch handshake", lambda: startup.signal is None, 5)
        key = window.fit_key()
        _check(
            key in window.alignments and window._fit_key == key, window.fit_label.text()
        )
        fitted = tuple(canvas.placement)
        _check(fitted[0] > 0 and all(map(math.isfinite, fitted)), "Invalid fit.")
        window.auto_fit()
        _check(
            window.fit_command is None and tuple(canvas.placement) == fitted,
            "The cached fit was not used.",
        )

        window.help_dialog = shortcuts.help_window(window)
        invisible(window.help_dialog)
        window.help_btn.click()
        _check(window.help_dialog.isVisible(), "Shortcut help did not open.")
        close = next(
            b
            for b in window.help_dialog.findChildren(QPushButton)
            if "닫기" in b.text()
        )
        close.click()
        _check(not window.help_dialog.isVisible(), "Shortcut help did not close.")
        # Dispatch the registered F1 signal without changing desktop focus.
        next(
            key for key in window.keys if key.key().toString() == "F1"
        ).activated.emit()
        _check(
            window.help_dialog.isVisible(),
            "The registered F1 shortcut did not open help.",
        )
        close.click()

        window.tabs[0].click()
        frame = canvas.grabFramebuffer()
        _check(
            window.tab == 0 and not frame.isNull() and canvas.context().isValid(),
            "No valid OpenGL framebuffer.",
        )
        # The editor background is a two-color checker. Check both the actual
        # widget framebuffer and a background-free rendering of the rig.
        sample = frame.scaled(80, 80)
        colors = {sample.pixel(x, y) for y in range(80) for x in range(80)}
        width, height, pixels = canvas.reference()
        covered = width * height - pixels[3::4].count(0)
        _check(len(colors) > 20 and covered > 1000, "The rendered pose was empty.")
        del pixels, frame
        window.timeline._play.click()
        wait("Playback", lambda: window.playing and window.t > 0.05, 5)
        _check(
            window.timeline._play.objectName() == "playing",
            "Playback highlight is missing.",
        )
        window.timeline._reset.click()
        _check(
            not window.playing
            and not window.resume
            and window.t == 0
            and not window.timeline._play.objectName(),
            "Playback did not reset.",
        )

        window.tabs[1].click()
        scale, x, y = fitted
        translated = (scale, x + 3, y + 2)
        window.move_layer(*translated)
        _check(
            window.doc.workspace_dirty and not window.doc.dirty,
            "Position edit was not tracked.",
        )
        window.undo_btn.click()
        _check(not window.doc.unsaved, "Undo did not restore the original.")
        window.redo_btn.click()
        _check(
            window.doc.place == translated and window.doc.unsaved,
            "Redo lost the position.",
        )
        window.split_btn.click()
        wait("Projection", lambda: not window.busy and window.fit_command is None, 80)
        _check(
            window.doc.dirty and not window.doc.workspace_dirty and window.tab == 3,
            window.status.text(),
        )
        result = window.doc.results["class"]
        decode = window.textures.decode
        pma = window.rig.pma
        _check(
            decode(result, pma) is decode(result, pma),
            "The decoded texture cache missed.",
        )
        _check(
            decode(result, pma) != decode(baseline, pma),
            "The projected pixels did not change.",
        )

        folder = _empty_slot(studio, slot)
        window.save_slot(slot)
        wait("Save", lambda: not window.busy, 110)
        revision = studio.studio_save.current(studio.lid, slot)
        _check(
            revision
            and (folder / "current.json").is_file()
            and window.doc.slot == slot
            and window.doc.slot_revision == revision
            and not window.doc.unsaved,
            "The test revision was not committed · " + window.status.text(),
        )
        _check(
            window.tab == 3
            and window.doc.references.get("class") == baseline
            and window.doc.results["class"] == result,
            "Saving lost the comparison or the result.",
        )
        window.tabs[0].click()
        _check(
            window.display == baseline,
            "The original comparison tab changed after saving.",
        )
        window.tabs[3].click()
        _check(
            window.display == result, "The edited comparison tab changed after saving."
        )
        window.slot_cache.drop(slot)
        window.load_slot(slot)
        wait("Reload", lambda: not window.busy)
        loaded = by_kind(window.doc.rows.values(), "class")
        _check(
            not window.doc.mask
            and not window.doc.unsaved
            and window.doc.slot_revision == revision
            and loaded
            and atlas_png(loaded["files"]) == result,
            "Reload changed the edited atlas.",
        )
        # Model an image-only mod in memory. A known marker must reach the
        # actual texture, rather than just the input/overlay preview.
        from io import BytesIO
        from PIL import Image

        picture = by_kind(window.original, "portrait")
        marker = BytesIO()
        Image.new("RGBA", (256, 256), (9, 247, 33, 255)).save(marker, "PNG")
        art = marker.getvalue()
        only = dict(
            picture, n=2, origin="2", files={"input.png": art}, sourceRevision=""
        )
        window.change(State().merge(2, [only]), "class", tab=1, reset=True)
        wait("Image-only mod", lambda: not window.busy and window.fit_command is None)
        _check(
            window.image_link.isChecked() and window.needs_picture_transfer(),
            "Missing atlas not detected.",
        )
        _check(window.image == art, "Wrong image for motion placement.")
        window.apply_tracks(0, [clip["name"] for clip in window.clips])
        wait("Image transfer", lambda: not window.busy, 110)
        _check(
            window.tab == 3 and window.base == baseline, "Comparison lost the original."
        )
        with Image.open(BytesIO(window.display)) as projection:
            marker_count = projection.tobytes().count(bytes((9, 247, 33, 255)))
        _check(marker_count > 100, "The working image did not reach the motion page.")
        window.undo_btn.click()
        _check(
            window.doc.needs_atlas("class") and not window.doc.results,
            "Motion undo failed.",
        )
        _check(
            _fingerprint(window.original) == original,
            "An original editor buffer was modified.",
        )
        return {
            "native": True,
            "opengl": True,
            "rendered_pixels": covered,
            "playback": True,
            "reset": True,
            "shortcuts": True,
            "fit": True,
            "cache": True,
            "dirty": True,
            "undo": True,
            "redo": True,
            "projected": True,
            "linked_input": True,
            "play_highlight": True,
            "transferred_pixels": marker_count,
            "saved": True,
            "compared": True,
            "reloaded": True,
            "original_unchanged": True,
        }
    finally:
        try:
            startup.send(255)
            if window is not None:
                window.confirm = lambda _: True
                if window.busy:
                    window.close_workers()
                    window.busy = False
                window.close()
                for pool in (window.warm_pool, window.fit_pool, window.pool):
                    pool.shutdown(wait=True, cancel_futures=True)
        finally:
            sys.excepthook = previous
