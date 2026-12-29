"""Hidden, synthetic desktop checks. Run in a separate process with --test."""

import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import native_app
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QListWidget,
    QPushButton,
)

from native_studio.editor import Editor
from native_studio.jobs import Command
from studio_motion_channels_test import curve, fixture


def png(w, h, color):
    buf = io.BytesIO()
    Image.new("RGBA", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


class Assets:
    """Small deterministic data, independent of local installation paths."""

    def __init__(self):
        self.seen = []
        files = {
            **fixture(bones=(curve(2, 1),)),
            "sheet.png": png(2, 2, (235, 100, 90, 255)),
        }
        self.rows = [
            dict(name="class_1605", resource="class", kind="class", files=files),
            dict(
                name="portrait",
                resource="portrait",
                kind="portrait",
                files={"input.png": png(64, 64, "blue")},
            ),
            dict(name="vs_1605", resource="vs", kind="vs", files=files),
        ]
        self.info = dict(
            leader={"name": "테스트", "id": "1605"},
            selectedSlot=0,
            slots=[self.rows, self.rows],
            deleteTokens={},
            revisions={},
            slotErrors={2: "읽기 오류"},
        )

    def list_rows(self, n):
        return self.info["slots"][n - 1] if n else self.rows

    def load(self, n, indices=None, cancel=None, progress=None):
        if cancel:
            cancel()
        self.seen.append((n, indices))
        return [
            dict(r, n=n, origin=str(n) if n else "원본", i=i, sourceRevision="")
            for i, r in enumerate(self.list_rows(n))
            if indices is None or i in indices
        ]

    def validate(self, n, rows, **kwargs):
        return rows


class TestWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            native_app.prepare_graphics()
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setQuitOnLastWindowClosed(False)

    def pump(self, delay=0.018):
        stop = time.monotonic() + 15
        end = time.monotonic() + delay
        while time.monotonic() < end or self.w.busy or self.w.fit_command:
            self.app.processEvents()
            self.assertLess(time.monotonic(), stop, self.w.status.text())
            if self.errors:
                raise self.errors[0]
            time.sleep(0.002)
        self.assertFalse(self.w._gl_failed, self.w._gl_failed)

    def setUp(self):
        self.errors = []
        self.scratch = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ,
                WB_STUDIO_RECOVERY_DIR=str(self.scratch),
                WB_STUDIO_CACHE_DIR=str(self.scratch / "cache"),
            )
        )
        self.enterContext(
            patch.object(sys, "excepthook", lambda k, e, t: self.errors.append(e))
        )
        self.enterContext(patch.object(Editor, "backend_factory", staticmethod(Assets)))
        w = self.w = Editor()
        w.setAttribute(Qt.WA_DontShowOnScreen)
        w.setAttribute(Qt.WA_ShowWithoutActivating)
        w.confirm = lambda _: True
        w.resize(1370, 820)
        w.show()
        self.addCleanup(self.close_window)
        self.pump(0.09)
        self.assertIsNotNone(w.rig, w.status.text())
        self.assertTrue(w.canvas.ready, w.canvas.driver)
        self.assertIsNotNone(w._fit_key, w.fit_label.text())

    def close_window(self):
        w = self.w
        if w.help_dialog:
            w.help_dialog.close()
        w.confirm = lambda _: True
        if w.busy:
            w.escape()
            self.pump()
        w.close()
        self.app.processEvents()
        w.deleteLater()
        self.assertFalse(self.errors)

    def test_shortcut_and_pinned_footer(self):
        w = self.w
        # Simulate focus only inside this hidden QApplication.
        QApplication.setActiveWindow(w)
        w.canvas.setFocus()
        self.pump()
        self.assertTrue(w.help_btn.isVisible())
        self.assertEqual(w.help_btn.text(), "단축키(F1)")
        QTest.keyClick(w, Qt.Key_F1)
        self.pump()
        self.assertTrue(
            w.help_dialog and w.help_dialog.isVisible(),
            "F1 shortcut did not open its dialog",
        )
        QApplication.setActiveWindow(w.help_dialog)
        QTest.keyClick(w.help_dialog, Qt.Key_Escape)
        self.pump()
        self.assertFalse(w.help_dialog.isVisible())
        w.help_btn.click()
        self.pump()
        self.assertTrue(w.help_dialog.isVisible())
        if where := os.environ.get("WB_TEST_SHOTS"):
            w.help_dialog.grab().save(str(Path(where) / "shortcuts.png"))
        w.help_dialog.close()
        QApplication.setActiveWindow(w)
        w.filter.setFocus()
        self.pump()
        QTest.keyClicks(w.filter, "v1h 3")
        self.assertEqual(w.filter.text(), "v1h 3")
        self.assertEqual(w.tab, 1)
        w.canvas.setFocus()
        self.pump()
        QTest.keyClick(w, Qt.Key_H)
        self.assertTrue(w.hand.isChecked())
        QTest.keyClick(w, Qt.Key_V)
        self.assertTrue(w.layer.isChecked())
        QTest.keyClick(w, Qt.Key_3)
        self.assertEqual(w.tab, 2)
        QTest.keyClick(w, Qt.Key_2)
        self.assertEqual(w.tab, 1)
        QTest.keyClick(w, Qt.Key_Space)
        self.assertTrue(w.playing)
        QTest.keyClick(w, Qt.Key_Space)
        self.assertFalse(w.playing)
        w.tool_scroll.verticalScrollBar().setValue(99999)
        self.assertTrue(w.help_btn.isVisible())
        self.assertGreater(
            w.help_btn.mapTo(w.left, w.help_btn.rect().center()).y(),
            w.left.height() - 80,
        )

    def test_minimum_sizes_and_dialog(self):
        w = self.w
        for width, height in [
            (1760, 1000),
            (1120, 680),
            (1097, 617),
            (890, 496),
            (670, 402),
        ]:
            w.resize(width, height)
            self.pump(0.04)
            self.assertLessEqual(w.width(), width)
            self.assertLessEqual(w.height(), height)
            self.assertLessEqual(
                w.zoom.mapTo(w.center, w.zoom.rect().topRight()).x(), w.center.width()
            )
            self.assertLessEqual(
                w.save_as.mapTo(w, w.save_as.rect().topRight()).x(), w.width()
            )
            if where := os.environ.get("WB_TEST_SHOTS"):
                w.grab().save(str(Path(where) / f"studio-{width}.png"))
            if width < 1120:
                w.panel(True, show=True)
                self.pump()
                self.assertTrue(w.help_btn.isVisible())
                w.panel(False, show=True)
                self.pump()
                self.assertTrue(w.right_scroll.isVisible())
                w.panel(False, show=False)
                self.assertTrue(w.center.isVisible())

    def test_motion_file_opens_directly_below_parts(self):
        w = self.w
        buttons = {b.text(): b for b in w.left.findChildren(QPushButton)}
        self.assertNotIn("모션 불러오기…", buttons)
        direct = buttons["모션 파일 직접 열기…"]
        parts = buttons["다른 모드 부품 이식"]
        self.assertEqual(w.transplant_btn.objectName(), "blue")
        self.assertEqual(parts.objectName(), direct.objectName())
        self.assertEqual(direct.objectName(), "")
        layout = parts.parentWidget().layout()
        self.assertEqual(layout.indexOf(direct), layout.indexOf(parts) + 1)
        self.assertGreaterEqual(direct.width(), direct.sizeHint().width())
        if where := os.environ.get("WB_TEST_SHOTS"):
            w.left.grab().save(str(Path(where) / "motion-file-direct.png"))

        original = w.doc
        source = self.scratch / "선택한 모션.skel"
        files = w.backend.rows[0]["files"]
        source.write_bytes(files["test.skel"])
        source.with_suffix(".atlas").write_bytes(files["test.atlas"])
        (self.scratch / "sheet.png").write_bytes(files["sheet.png"])
        with (
            patch.object(w, "dialog") as picker,
            patch.object(
                QFileDialog,
                "getOpenFileName",
                side_effect=[("", ""), (str(source), ""), (str(source), "")],
            ) as choose,
            patch.object(w, "allow_rig_change", side_effect=[False, True]) as confirm,
        ):
            direct.click()
            choose.assert_called_once()
            self.assertIn("*.skel", choose.call_args.args[3])
            confirm.assert_not_called()
            self.assertIs(w.doc, original)
            direct.click()
            self.pump()
            confirm.assert_called_once_with("class")
            self.assertIs(w.doc, original)
            direct.click()
            self.pump()
            picker.assert_not_called()
        self.assertEqual(w.row["origin"], "직접 선택")
        self.assertEqual(w.row["files"][source.name], files["test.skel"])
        self.assertEqual(w.row["files"]["sheet.png"], files["sheet.png"])
        self.assertEqual(source.read_bytes(), files["test.skel"])

    def test_missing_atlas_warning_and_import(self):
        w = self.w
        self.assertFalse(w.atlas_notice.isVisible())
        w.backend.info["slotErrors"].clear()
        w.backend.info["slots"][1] = [w.backend.rows[1]]
        w.load_slot(1)
        self.pump()
        self.assertFalse(w.atlas_notice.isVisible())
        w.load_slot(2)
        self.pump()
        self.assertEqual(w.doc.slot, 2)
        self.assertEqual(w.origin.currentIndex(), 1)
        self.assertEqual(w.transplant_btn.objectName(), "motionNeeded")
        warning = w.atlas_notice
        self.assertEqual(
            warning.text(),
            "이 모션에 사용할 분해본이 없습니다. [다른 모드 모션 이식]을 실행해주세요.",
        )
        for tab in (0, 1, 2, 1):
            w.show_tab(tab)
            self.pump()
            self.assertEqual(warning.isVisible(), tab in (1, 2))
        before = w.canvas.reference()
        warning.hide()
        self.assertEqual(w.canvas.reference(), before)
        w.headers()
        for width, height in ((1370, 820), (1120, 680), (890, 496), (670, 402)):
            w.resize(width, height)
            self.pump(0.05)
            self.assertTrue(warning.isVisible())
            self.assertTrue(w.canvas.rect().contains(warning.geometry()))
            self.assertLess(warning.x(), 15)
            self.assertLess(warning.y(), 15)
            self.assertGreaterEqual(
                warning.height(), warning.heightForWidth(warning.width())
            )
            self.assertIsNone(w.canvas.childAt(warning.geometry().center()))
            if where := os.environ.get("WB_TEST_SHOTS"):
                w.grab().save(str(Path(where) / f"missing-atlas-{width}.png"))
        w.resize(1370, 820)
        w.atlas_view()
        self.pump()
        self.assertFalse(warning.isVisible())
        w.atlas_view()
        self.pump()
        self.assertTrue(warning.isVisible())
        old_image = w.image
        original = w.original[0]["files"]["sheet.png"]
        inherited = w.row

        def import_set(dialog):
            dialog.setAttribute(Qt.WA_DontShowOnScreen)
            dialog.setAttribute(Qt.WA_ShowWithoutActivating)
            dialog.show()
            self.app.processEvents()
            donor = dialog.findChild(QComboBox)
            self.assertEqual(donor.currentData(), 0)
            checks = {c.text(): c for c in dialog.findChildren(QCheckBox)}
            self.assertTrue(
                checks["입력 이미지를 분해해 선택한 모션에 배치"].isChecked()
            )
            self.assertTrue(checks["연결하지 못한 부품은 기존 그림 유지"].isChecked())
            select_all = checks["전체 선택"]
            self.assertTrue(select_all.isChecked())
            clips = dialog.findChild(QListWidget)
            self.assertGreater(clips.count(), 1)
            self.assertTrue(
                all(
                    clips.item(i).checkState() == Qt.Checked
                    for i in range(clips.count())
                )
            )
            clips.item(0).setCheckState(Qt.Unchecked)
            self.assertFalse(select_all.isChecked())
            select_all.click()
            self.assertEqual(clips.item(0).checkState(), Qt.Checked)
            if where := os.environ.get("WB_TEST_SHOTS"):
                dialog.grab().save(str(Path(where) / "missing-atlas-import.png"))
            next(
                b
                for b in dialog.findChildren(QPushButton)
                if b.text() == "분해 후 이식"
            ).click()
            return dialog.result()

        with patch.object(QDialog, "exec", import_set):
            w.transplant_btn.click()
        self.pump()
        self.assertEqual(w.tab, 3, w.status.text())
        self.assertFalse(warning.isVisible())
        self.assertEqual(w.transplant_btn.objectName(), "blue")
        self.assertEqual(w.doc.slot, 2)
        self.assertEqual(old_image, w.image)
        self.assertEqual(w.row["n"], 0)
        self.assertEqual(w.base, original)
        self.assertEqual(w.display, w.doc.results["class"])
        mod = next(row for row in w.doc.output(w.rig_for) if row["kind"] == "class")
        self.assertEqual(mod["files"]["sheet.png"], w.display)
        with Image.open(io.BytesIO(w.display)) as image:
            self.assertIn((0, 0, 255, 255), {color for _, color in image.getcolors()})
        self.assertEqual(w.original[0]["files"]["sheet.png"], original)
        self.assertEqual(w.doc.discard(7, w.rig_for).rows["class"], inherited)
        w.history(False)
        self.pump()
        self.assertEqual(w.row, inherited)
        self.assertTrue(warning.isVisible())
        self.assertEqual(w.transplant_btn.objectName(), "motionNeeded")
        w.history(True)
        self.pump()
        self.assertFalse(warning.isVisible())
        self.assertEqual(w.transplant_btn.objectName(), "blue")
        w.choose_scene("vs")
        self.pump()
        w.show_tab(1)
        self.pump()
        self.assertTrue(warning.isVisible())
        self.assertEqual(w.transplant_btn.objectName(), "motionNeeded")
        w.load_slot(0)
        self.pump()
        self.assertFalse(warning.isVisible())
        self.assertEqual(w.transplant_btn.objectName(), "blue")

    def test_space_border_only_while_playing(self):
        w = self.w
        play = w.timeline._play

        def border():
            image = play.grab().toImage()
            return sum(
                image.pixelColor(x, y).name() == "#ffd46c"
                for x in range(image.width())
                for y in range(image.height())
            )

        self.assertEqual(border(), 0)
        play.click()
        self.pump()
        self.assertTrue(w.playing)
        self.assertGreater(border(), 60)
        w.pause()
        self.assertEqual(border(), 0)
        w.play()
        w.reset_time()
        self.assertEqual(border(), 0)

    def test_no_matching_input_never_inserts_donor_or_erases_old_work(self):
        w = self.w
        w.backend.info["slotErrors"].clear()
        w.backend.info["slots"][1] = [w.backend.rows[1]]
        w.load_slot(2)
        self.pump()
        self.assertTrue(w.doc.needs_atlas("class"))
        w.move_layer(1.0, 8000.0, 8000.0)
        before = w.snapshot()
        errors = []
        w.error = errors.append
        with (
            patch("native_studio.jobs.traceback.print_exc"),
            self.assertLogs("wb.studio"),
        ):
            w.apply_tracks(0, [c["name"] for c in w.clips])
            self.pump()
        self.assertTrue(any("겹치는 부품" in message for message in errors))
        self.assertEqual(w.snapshot(), before)
        self.assertNotIn("class", w.doc.rows)
        self.assertFalse(w.doc.results)

    def test_track_only_still_defaults_to_all_and_preserves_artwork(self):
        w = self.w
        before = w.snapshot()

        def inspect(dialog):
            checks = {c.text(): c for c in dialog.findChildren(QCheckBox)}
            self.assertTrue(checks["전체 선택"].isChecked())
            paint = checks["입력 이미지를 분해해 선택한 모션에 배치"]
            self.assertFalse(paint.isChecked())
            keep = checks["연결하지 못한 부품은 기존 그림 유지"]
            self.assertFalse(keep.isEnabled())
            paint.click()
            self.assertTrue(keep.isEnabled())
            return QDialog.Rejected

        with patch.object(QDialog, "exec", inspect):
            w.transplant()
        self.assertEqual(before, w.snapshot())

    def test_cold_scene_seek_and_drag(self):
        w = self.w
        w.warm_queue = []
        w.rigs.trim()
        w.choose_scene("vs")
        self.assertTrue(w.busy)
        self.pump()
        self.assertEqual(w.scene_key, "vs")
        w.seek(0.25)
        self.pump(0.25)
        self.assertEqual(w._fit_key, w.fit_key())
        self.assertEqual(w._fit_time_ms, round(w.t * 1000))
        w.move_layer(1.25, 8.0, 3.0)
        manual = w.canvas.placement
        w.seek(0.5)
        self.pump(0.25)
        self.assertEqual(w.canvas.placement, manual)
        self.assertFalse(w.fit_command)

    def test_save_conflict_preserves_edit(self):
        from native_studio.backend import SlotConflict

        w = self.w
        w.load_slot(1)
        self.pump()
        w.move_layer(1.25, 18.0, -2.0)
        saved = w.doc
        with (
            patch.object(
                w.backend,
                "save",
                create=True,
                side_effect=SlotConflict("다른 창에서 변경한 모드입니다."),
            ),
            patch.object(w, "resolve_conflict") as alert,
        ):
            w.save_slot(1)
            self.pump()
            alert.assert_called_once()
            self.assertEqual(alert.call_args.args[0], 1)
            self.assertIs(w.doc, saved)
            self.assertTrue(w.doc.unsaved)
        w.confirm = lambda _: False
        w.reload_latest(1)
        self.assertIs(w.doc, saved)
        self.assertFalse(w.busy)

    def test_input_position_undo_and_fallback(self):
        w = self.w
        self.assertGreater(sum(w.canvas.reference()[2][3::4]), 0)
        self.assertFalse(w.slots[2].isEnabled())
        self.assertFalse(w.back.isVisible())
        old = w.canvas.placement
        mid = (old[1] + old[0] * 32, old[2] + old[0] * 32)
        w.scale.setValue(200)
        self.assertAlmostEqual(w.doc.place[0], 2.0)
        self.assertAlmostEqual(w.doc.place[1] + 64, mid[0])
        self.assertAlmostEqual(w.doc.place[2] + 64, mid[1])
        self.assertTrue(w.doc.workspace_dirty)
        w.choose_scene("vs")
        self.pump()
        self.assertIsNone(w.doc.place)
        w.choose_scene("class")
        self.pump()
        self.assertIsNotNone(w.doc.place)
        w.history(False)
        self.pump()
        self.assertEqual(w.canvas.placement, old)
        w.start_drag()
        w.move_layer(1.0, 2.0, 4.0)
        w.move_layer(1.0, 3.0, 5.0)
        w.finish_drag()
        self.assertEqual(len(w.undo), 1)
        self.assertFalse(w.redo)
        w.confirm = lambda _: False
        before = w.doc
        w.load_slot(1)
        self.assertIs(w.doc, before)
        self.assertTrue(w.slots[0].isChecked())
        w.gl_error("test failure")
        self.assertEqual(w.stage.currentWidget(), w.gl_page)
        self.assertIn("test failure", w.diagnostics())
        w.gl_ready()
        self.pump()
        self.assertEqual(w.stage.currentWidget(), w.canvas)

    def test_selective_import_and_cancel(self):
        w = self.w
        w.some.setChecked(True)
        w.load_slot(1)
        self.pump()
        self.assertTrue(w.back.isVisible())
        self.assertFalse(w.edit_tools.isEnabled())
        w.check_file_items(False)
        w.file_list.item(1).setCheckState(Qt.Checked)
        self.assertFalse(w.check_files.isChecked())
        w.apply_partial(False)
        self.pump()
        self.assertIn((1, [1]), w.backend.seen)
        self.assertEqual(list(w.doc.rows), ["portrait"])
        before = w.doc
        w.some.setChecked(True)
        w.load_slot(0)
        self.pump()
        w.escape()
        self.assertIs(w.doc, before)
        self.assertTrue(w.edit_tools.isEnabled())
        cmd = Command(w)
        cmd.begin_commit()
        self.assertFalse(cmd.cancel())
        self.assertFalse(cmd.cancelled.is_set())

        def slow():
            while True:
                w.command.check()
                time.sleep(0.001)

        w.job("테스트", slow, lambda _: self.fail("cancelled result was published"))
        w.escape()
        self.pump()
        self.assertIs(w.doc, before)
        self.assertTrue(w.panes.isEnabled())


if __name__ == "__main__":
    unittest.main()
