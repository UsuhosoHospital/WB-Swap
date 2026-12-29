"""Hidden software-GL checks with synthetic, differently ordered image inventories."""

import io
import unittest
from copy import deepcopy
from unittest.mock import patch

import studio_window_test as windows
from native_studio.canvas import fit_frame
from native_studio.document import SCENES
from native_studio.placement import Placement


def picture(name, kind, color, bottom=None):
    image = windows.Image.new("RGBA", (128, 64), color)
    if bottom:
        image.paste(bottom, (0, 32, 128, 64))
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return {
        "name": name,
        "kind": kind,
        "resource": "demo/" + name,
        "files": {"input.png": buf.getvalue()},
    }


class ComparisonAssets(windows.Assets):
    def __init__(self):
        super().__init__()
        combat, _, vs = self.rows
        files = combat["files"]
        files["test.skel"] = files["test.skel"].replace(b"untouched", b"excite_up")
        self.rows = [
            combat,
            picture("portrait", "portrait", "pink"),
            vs,
            picture("still", "still", "orange"),
            picture("badge", "image", "white"),
            picture("banner", "image", "yellow"),
        ]
        working = [
            combat,
            picture("portrait", "portrait", "navy"),
            vs,
            picture("still", "still", "purple"),
            picture("badge", "image", "brown"),
            picture("banner", "image", "blue"),
        ]
        reference = [
            picture("badge", "image", "black"),
            vs,
            picture("portrait", "portrait", "green"),
            picture("banner", "image", "red", "lime"),
            combat,
            picture("still", "still", "cyan"),
        ]
        self.info.update(
            slots=[
                working,
                reference,
                [picture("portrait", "portrait", "magenta")],
                [combat, reference[0], vs],
            ],
            slotErrors={},
        )


class TestImageLink(unittest.TestCase):
    # Reuse the isolated cache, recovery directory, event pump, and hidden window.
    pump = windows.TestWindow.pump
    close_window = windows.TestWindow.close_window

    @classmethod
    def setUpClass(cls):
        windows.TestWindow.setUpClass()
        cls.app = windows.TestWindow.app

    def setUp(self):
        with patch.object(windows, "Assets", ComparisonAssets):
            windows.TestWindow.setUp(self)
        self.w.load_slot(1)
        self.pump()

    def choose(self, combo, index):
        self.assertGreaterEqual(index, 0)
        combo.setCurrentIndex(index)
        combo.activated.emit(index)
        self.pump()

    def select_image(self, name):
        self.choose(self.w.inputs, self.w.inputs.findText(name))

    def scene(self, key):
        self.choose(self.w.scene, list(SCENES).index(key))

    def test_same_resource_pixels_in_reference_overlay_and_input(self):
        w = self.w
        self.assertTrue(w.image_link.isChecked())
        self.assertLess(w.image_link.geometry().right(), w.inputs.geometry().left())
        self.choose(w.origin, 2)
        atlas, files = w.base, deepcopy(w.backend.info["slots"])
        output = w.doc.output(w.rig_for)
        self.select_image("banner")
        self.assertIn((2, [3]), w.backend.seen)
        self.assertEqual(w.doc.slot, 1)
        self.assertEqual(w.origin.currentIndex(), 2)
        self.assertTrue(w.comparing_stills)
        self.assertEqual(w.tab, 1)
        self.assertEqual(w.image, files[0][5]["files"]["input.png"])
        self.assertEqual(w.canvas.placement, (10.9375, 0.0, 350.0))
        width, height, pixels = w.canvas.reference()

        def pixel(y):
            start = 4 * (round(height * y) * width + width // 2)
            return tuple(pixels[start : start + 4])

        self.assertEqual(pixel(0.1)[3], 0)
        self.assertEqual(pixel(0.4), (255, 0, 0, 255))
        self.assertEqual(pixel(0.6), (0, 255, 0, 255))
        self.assertEqual(pixel(0.9)[3], 0)
        w.opacity.setValue(50)
        for tab, expected in ((0, (255, 0, 0)), (1, (128, 0, 128)), (2, (0, 0, 255))):
            w.show_tab(tab)
            self.pump()
            screen = w.canvas.grabFramebuffer()
            color = screen.pixelColor(screen.width() // 2, round(screen.height() * 0.4))
            for actual, want in zip(color.getRgb()[:3], expected, strict=True):
                self.assertAlmostEqual(actual, want, delta=1)
        self.assertIs(w.base, atlas)
        self.assertEqual(w.doc.output(w.rig_for), output)
        self.assertEqual(w.backend.info["slots"], files)

    def test_linked_motion_source_and_scene_release_the_dropdown_pin(self):
        w = self.w
        self.select_image("banner")
        self.choose(w.origin, 2)
        self.assertFalse(w.comparing_stills)
        self.assertEqual(w.inputs.currentText(), "portrait")
        self.assertEqual(w.image, w.doc.rows["demo/portrait"]["files"]["input.png"])
        self.select_image("badge")
        self.scene("vs")
        self.assertFalse(w.comparing_stills)
        self.assertEqual(w.inputs.currentText(), "still")
        self.assertEqual(w.image, w.doc.rows["demo/still"]["files"]["input.png"])
        self.select_image("banner")
        self.scene("excite")
        self.assertEqual(w.inputs.currentText(), "portrait")
        self.select_image("badge")
        self.scene("excite")
        self.assertFalse(w.comparing_stills)
        self.assertEqual(w.inputs.currentText(), "portrait")
        w.load_slot(3)
        self.pump()
        self.scene("vs")
        self.assertEqual(w.inputs.currentText(), "portrait")
        self.assertEqual(w.image, w.backend.info["slots"][2][0]["files"]["input.png"])

    def test_unlink_pins_image_and_external_file_is_always_preserved(self):
        w = self.w
        w.image_link.click()
        self.scene("vs")
        self.assertEqual(w.inputs.currentText(), "portrait")
        self.select_image("badge")
        self.assertFalse(w.comparing_stills)
        selected = w.image
        self.choose(w.origin, 2)
        self.scene("class")
        self.assertIs(w.image, selected)
        self.assertEqual(w.inputs.currentText(), "badge")
        w.image_link.click()
        self.pump()
        self.assertTrue(w.comparing_stills)
        w.image_link.click()
        self.pump()
        self.assertFalse(w.comparing_stills)
        self.assertIs(w.image, selected)
        w.image_link.click()
        self.pump()
        file = self.scratch / "manual.png"
        file.write_bytes(selected)
        w.open_picture(file)
        self.pump()
        self.choose(w.origin, 2)
        self.scene("vs")
        self.assertFalse(w.comparing_stills)
        self.assertEqual(w.inputs.currentIndex(), -1)
        self.assertEqual(w.picture_name.text(), "manual.png")
        self.assertEqual(w.image, selected)
        self.assertEqual(file.read_bytes(), selected)

    def test_missing_image_and_cancel_never_show_an_unrelated_resource(self):
        w = self.w
        self.choose(w.origin, 0)
        self.select_image("banner")
        self.assertTrue(w.comparing_stills)
        self.choose(w.origin, 4)
        self.select_image("banner")
        self.assertFalse(w.comparing_stills)
        self.assertEqual(w.tab, 2)
        self.assertIn("같은 이미지가 없어", w.status.text())
        self.assertEqual(w.inputs.currentText(), "banner")
        self.choose(w.origin, 2)
        previous = w.doc
        index = w.inputs.findText("badge")
        w.inputs.setCurrentIndex(index)
        w.inputs.activated.emit(index)
        w.escape()
        self.pump()
        self.assertIs(w.doc, previous)
        self.assertEqual(w.inputs.currentText(), "portrait")
        self.assertFalse(w.comparing_stills)

    def test_still_positions_never_replace_motion_positions_or_pending_results(self):
        w = self.w
        self.choose(w.origin, 2)
        w.move_layer(1.25, -3, 8)
        w.change(w.doc.placed("class", w.base, 1), tab=3)
        previous, history = w.doc, len(w.undo)
        self.select_image("portrait")
        self.assertIs(w.doc, previous)
        self.assertEqual(len(w.undo), history)
        w.move_layer(2.5, 9, 4)
        w.show_tab(0)
        w.show_tab(1)
        self.assertEqual(w.canvas.placement, (2.5, 9, 4))
        self.assertEqual(w.doc.place, (1.25, -3, 8))
        w.reset_position()
        self.assertEqual(w.canvas.placement, fit_frame(128, 64))
        w.auto_fit(True)
        self.pump()
        self.assertGreater(w.canvas.placement[0], 0)
        self.assertEqual(w.doc.place, (1.25, -3, 8))
        self.assertEqual(w.doc.pending_mask, 1)
        w.show_tab(3)
        self.assertFalse(w.comparing_stills)
        self.assertEqual(w.canvas.placement, w.doc.place)
        for action in ("atlas_view", "split"):
            self.select_image("portrait")
            with patch.object(Placement, action) as task:
                getattr(w, action)()
                task.assert_called_once()
                self.assertFalse(w.comparing_stills)
                self.assertEqual(w.canvas.placement, w.doc.place)
        self.select_image("portrait")
        w.play()
        self.assertFalse(w.comparing_stills)
        self.assertTrue(w.playing)
        self.assertEqual(w.canvas.placement, w.doc.place)
        w.pause()


if __name__ == "__main__":
    unittest.main()
