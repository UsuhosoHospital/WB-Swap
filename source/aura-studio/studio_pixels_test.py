"""Native pixel regressions, using only in-memory artwork and temporary directories."""

import json
import os
import tempfile
import unittest
from concurrent.futures import CancelledError
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import native_app  # noqa: F401 - use the same local dependencies as the desktop app
import cv2 as cv
import numpy as np

import feature_fit
import studio_cache
from native_studio import edits, parts, tools


def rect(name, x, y, w, h, angle=0):
    return dict(name=name, x=x, y=y, width=w, height=h, degrees=angle)


def quad(x, y, w, h, uv=(0, 0, 1, 1)):
    # View coordinates use top-left origin. Spine Y runs upwards.
    u, v, u2, v2 = uv
    points = [(x, -y, u, v), (x + w, -y, u2, v), (x + w, -y - h, u2, v2), (x, -y - h, u, v2)]
    return np.array([(*points[i], 1, 1, 1, 1) for i in (0, 1, 2, 2, 3, 0)], "<f4")


def scene(*draws):
    return [(name, vertices.tobytes()) for name, vertices in draws], (700, -700, 1400)


def solid(width, height, color=(0, 0, 0, 255)):
    return np.full((height, width, 4), color, np.uint8)


class ArtworkTests(unittest.TestCase):
    def test_4k_detail_survives_a_quarter_scale_view(self):
        # Four independently colored source pixels occupy one visibility cell.
        art = solid(4096, 16)
        art[:, :, 0] = np.arange(4096) % 256
        art[:, ::2, 2] = 255
        art[::2, :, 1] = 255
        data = tools._png(art)
        source = bytearray(data)
        meshes = scene(("face", quad(17, 31, 1024, 4)))
        touched = set()
        result = tools.project(tools._png(solid(4096, 16)), source, (.25, 17, 31), meshes, touched=touched)
        np.testing.assert_array_equal(tools._image(result), art)
        self.assertEqual(touched, {"face"})
        self.assertEqual(source, data)

    def test_subpixel_alpha_and_minification(self):
        image = solid(64, 64, (250, 105, 12, 0))
        image[:, ::2] = (9, 70, 220, 255)
        before = image.copy()
        result = tools._place(image, 16, 16, .25, 0, 0)
        expected = solid(16, 16, (9, 70, 220, 128))
        np.testing.assert_array_equal(result, expected)
        mesh = scene(("body", quad(0, 0, 16, 16)))
        patch_png = tools.project(tools._png(solid(16, 16)), tools._png(image), (.25, 0, 0), mesh)
        np.testing.assert_array_equal(tools._image(patch_png), expected)
        half_pixel = tools._place(image, 64, 64, 1, -.5, 0)
        np.testing.assert_array_equal(half_pixel[:, :-1], solid(63, 64, (9, 70, 220, 128)))
        np.testing.assert_array_equal(image, before)

    def test_uniform_scale_or_rejection(self):
        art = solid(2, 4, (100, 120, 140, 255))
        placed = tools._place(art, 12, 16, 2, 3, 4)
        yy, xx = np.nonzero(placed[..., 3])
        self.assertEqual((xx.min(), xx.max(), yy.min(), yy.max()), (3, 6, 4, 11))
        png = tools._png(art)
        for s in (-1, 0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                tools.project(png, png, (s, 0, 0), scene())
            with self.assertRaises(ValueError):
                tools._place(art, 10, 10, s, 0, 0)

    def test_occlusion_and_excluded_cell_protection(self):
        page = tools._png(solid(16, 8))
        art = tools._png(solid(16, 8, (61, 82, 188, 255)))
        back = quad(0, 0, 8, 8, (0, 0, .5, 1))
        front = quad(0, 0, 8, 8, (.5, 0, 1, 1))
        touched = set()
        patch_png = tools.project(page, art, (1, 0, 0), scene(("back", back), ("front", front)),
                                  selected={"back"}, touched=touched)
        self.assertFalse(tools._image(patch_png).any())
        self.assertFalse(touched)
        regions = [rect("back", 0, 0, 16, 8), rect("front", 8, 0, 8, 8)]
        meshes = scene(("back", quad(0, 0, 16, 8)))
        png = tools.project(page, art, (1, 0, 0), meshes, selected={"back"}, regions=regions, touched=touched)
        pixels = tools._image(png)
        self.assertTrue(pixels[:, :8, 3].all())
        self.assertFalse(pixels[:, 8:].any())
        self.assertEqual(touched, {"back"})
        touched.clear()
        tools.project(page, art, (1, 0, 0), meshes, regions=regions, touched=touched)
        self.assertEqual(touched, {"back", "front"})

    def test_mesh_coverage_and_alias_rejection(self):
        a, b = rect("a", 0, 0, 8, 4), rect("b", 2, 0, 6, 4)
        regions = [a, b]
        uvs = {
            "a": quad(0, 0, 1, 1, (0, 0, .75, 1))[:, 2:4].tobytes(),
            "b": quad(0, 0, 1, 1, (.5, 0, 1, 1))[:, 2:4].tobytes(),
        }
        before = solid(8, 4)
        new = solid(8, 4, (255, 5, 7, 200))
        page, art = tools._png(before), tools._png(new)
        result = edits.replace_region(page, a, art, regions=regions, uvs=uvs)
        expected = before.copy()
        expected[:, :4] = new[:, :4]
        np.testing.assert_array_equal(tools._image(result), expected)
        only_a = edits.replace_region(page, a, art, regions=[a], uvs=uvs)
        expected[:, :6] = new[:, :6]
        np.testing.assert_array_equal(tools._image(only_a), expected)
        with self.assertRaisesRegex(ValueError, "공유"):
            edits.replace_region(page, a, art, regions=[a, dict(a, name="alias")])
        np.testing.assert_array_equal(tools._image(page), before)

    def test_valid_pma_roundtrip_every_channel_value(self):
        p = solid(256, 256)
        p[:, :, 3] = np.arange(256)[:, None]
        p[:, :, :3] = np.minimum(p[..., 3:], np.arange(256)[None, :, None])
        before = p.copy()
        tools._alpha(p, False)
        tools._alpha(p, True)
        np.testing.assert_array_equal(p, before)

    def test_rotated_external_png_and_pma_roundtrip(self):
        new = solid(5, 3, (255, 15, 199, 255))
        new[..., 3] = (0, 1, 128, 254, 255)
        new[1, :, 0] = 50
        expected = new.copy()
        expected[..., :3] = (new[..., :3].astype(np.uint16) * new[..., 3:] + 127) // 255
        raw = tools._png(new)
        for degrees in (0, 90, 180, 270):
            for pma in (False, True):
                with self.subTest(degrees=degrees, pma=pma):
                    region = rect("flower", 2, 3, 5, 3, degrees)
                    base = solid(12, 11, (5, 7, 13, 90))
                    page = tools._png(base)
                    result = edits.replace_region(page, region, raw, pma=pma, regions=[region])
                    packed = np.rot90(expected if pma else new, degrees // 90)
                    check = base.copy()
                    check[3:3 + len(packed), 2:2 + packed.shape[1]] = packed
                    np.testing.assert_array_equal(tools._image(result), check)
                    extracted = parts.crop(result, region, pma=pma)
                    self.assertEqual(edits.replace_region(result, region, extracted, pma=pma), result)
                    np.testing.assert_array_equal(tools._image(raw), new)
                    np.testing.assert_array_equal(tools._image(page), base)

    def test_chunked_composite_preserves_exact_alpha(self):
        rng = np.random.default_rng(109)
        old = rng.integers(0, 256, (31, 37, 4), np.uint8)
        new = rng.integers(0, 256, old.shape, np.uint8)
        new[:, :3, 3] = 0
        for pma in (False, True):
            target = old.copy()
            if pma:
                tools._alpha(target, True)
            expected = target.copy()
            mask = (new[..., 3] > 0) & (target[..., 3] > 0)
            dst, src = target[mask].astype(np.float32), new[mask].astype(np.float32)
            a, b = dst[:, 3:] / 255, src[:, 3:] / 255
            color = dst[:, :3] if pma else dst[:, :3] * a
            straight = (color * (1 - b) + src[:, :3] * b) / (b + a * (1 - b))
            expected[..., :3][mask] = np.rint(straight * a if pma else straight).clip(0, 255)
            with patch.object(tools, "_BLOCK_PIXELS", 53):
                result = tools.composite(tools._png(target), tools._png(new), pma)
            np.testing.assert_array_equal(tools._image(result), expected)

    def test_opaque_patch_and_straight_color_guard_against_pma(self):
        page = solid(24, 16, (0, 0, 42, 42))
        opaque = solid(24, 16, (1, 2, 255, 255))
        mesh = scene(("a", quad(0, 0, 24, 16)))
        patch_png = tools.project(tools._png(page), tools._png(opaque), (1, 0, 0), mesh,
                                  guard=True, pma=True)
        np.testing.assert_array_equal(tools._image(patch_png), opaque)
        for pma in (False, True):
            baked = tools.composite(tools._png(page), patch_png, pma)
            expected = opaque.copy()
            expected[..., 3] = 42
            if pma:
                tools._alpha(expected, True)
            np.testing.assert_array_equal(tools._image(baked), expected)
        opposite = tools._png(solid(24, 16, (255, 255, 0, 255)))
        blocked = tools.project(tools._png(page), opposite, (1, 0, 0), mesh, guard=True, pma=True)
        self.assertFalse(tools._image(blocked).any())

    def test_overlay_across_strip_boundary_and_shared_restore(self):
        def row(origin, content):
            return {"kind": "class", "origin": origin, "files": {
                "p.atlas": b"p.png\nsize:1024,300\npma:true\n", "p.png": tools._png(content),
            }}
        page = solid(1024, 300, (5, 32, 64, 128))
        layer = solid(1024, 300, (60, 50, 5, 128))
        layer[255:258, :50] = (255, 255, 255, 0)
        old, new = row("1", page), row("2", layer)
        out = edits.overlay_files(old, new)
        expected = solid(1024, 300, (62, 66, 37, 192))
        expected[255:258, :50] = page[255:258, :50]
        png = edits.atlas_png(out["files"])
        np.testing.assert_array_equal(tools._image(png), expected)
        original = edits.atlas_png(old["files"])
        np.testing.assert_array_equal(tools._image(original), page)
        self.assertEqual(out["origin"], "1+2")
        cells = [rect("battle", 0, 0, 200, 300), rect("alias", 400, 0, 200, 300),
                 rect("shared", 500, 0, 400, 300)]
        restored = edits.restore_scene(original, png, cells, {"battle", "alias"})
        expected[:, :200] = page[:, :200]
        np.testing.assert_array_equal(tools._image(restored), expected)

    def test_export_pma_and_cancel_before_publish(self):
        region = rect("a", 0, 0, 2, 1)
        files = {"p.atlas": b"p.png\nsize:2,1\npma:true\na\nbounds:0,0,2,1",
                 "p.png": tools._png(solid(2, 1, (128, 32, 0, 128)))}
        with tempfile.TemporaryDirectory() as root:
            folder = edits.export_parts(root, files, [region], {"a"})
            meta = json.loads((folder / "layout.json").read_text("utf8"))
            png = (folder / meta["regions"][0]["n"]).read_bytes()
            np.testing.assert_array_equal(tools._image(png), solid(2, 1, (255, 64, 0, 128)))
            self.assertTrue(meta["sourcePma"])
            self.assertFalse(meta["pma"])
            with self.assertRaises(CancelledError):
                edits.export_parts(root, files, [region], {"a"}, cancel=self.cancel)
            self.assertEqual(list(Path(root).iterdir()), [folder])

    @staticmethod
    def cancel():
        raise CancelledError()

    def test_worker_cancellation(self):
        png = tools._png(solid(2, 2))
        for fn, args in ((tools.project, (png, png, (1, 0, 0), scene())),
                         (tools.composite, (png, png)), (tools.transplant, ({}, {})),
                         (tools.fit_info, (png, png)), (edits.replace_region, (png, {}, png))):
            with self.assertRaises(CancelledError):
                fn(*args, cancel=self.cancel)

    def test_cancel_mid_export_leaves_no_partial_folder(self):
        regions = [rect("left", 0, 0, 1, 1), rect("right", 1, 0, 1, 1)]
        files = {"p.png": tools._png(solid(2, 1))}
        with tempfile.TemporaryDirectory() as root:
            def stop_after_first_file():
                if any(Path(root).rglob("*.png")):
                    raise CancelledError()
            with self.assertRaises(CancelledError):
                edits.export_parts(root, files, regions, {"left", "right"}, cancel=stop_after_first_file)
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_partial_transplant_preserves_shared_cells_and_alpha_zero(self):
        rects = [rect("battle", 0, 0, 2, 2), rect("both", 2, 0, 2, 2)]
        common = dict(page="page.png", width=4, height=2, regions=rects, refs={}, uvs={},
                      usage={"battle": 1, "both": 3})
        dst = SimpleNamespace(pma=True, **common)
        src = SimpleNamespace(pma=False, **common)
        source = solid(4, 2, (255, 140, 35, 0))
        page = solid(4, 2, (20, 50, 65, 255))
        with patch("native_studio.rig.Rig", side_effect=(dst, src)):
            result = tools.transplant({"page.png": tools._png(page)}, {"page.png": tools._png(source)}, 1)
        expected = page.copy()
        expected[:, :2] = 0
        np.testing.assert_array_equal(tools._image(result), expected)


class PartsViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(["parts-test", "-platform", "offscreen"])

    def test_lifetime_and_pma_preview(self):
        view = parts.PartsView()
        try:
            region = rect("a", 0, 0, 4, 4)
            base = tools._png(solid(4, 4, (0, 32, 128, 128)))
            hidden = tools._png(solid(4, 4, (255, 255, 255, 0)))
            view.set_sources([region], base, hidden, None, {"a"}, 1, pma=True)
            self.assertEqual(view.thumbnail(0, 0).pixelColor(0, 0).getRgb(), (255, 64, 0, 128))
            self.assertTrue(view.thumbnail(0, 1).isNull())
            self.assertEqual(len(view._images), 2)
            view.cross.setChecked(False)
            self.assertEqual(set(view._images), {0})
            view.release_sources()
            self.assertFalse(view._images or view._thumbs or view.rows)
            self.assertFalse(any(view._sources))
            self.assertEqual(view._thumb_bytes, 0)
        finally:
            view.close()
            self.app.processEvents()

    def test_editor_cpu_textures_are_shared_and_tagged_once(self):
        from PySide6.QtGui import QImage
        from native_studio.canvas import _decode
        from native_studio.resources import TextureStore

        reads = []
        def decode(raw, pma):
            reads.append(pma)
            return _decode(raw, pma)

        store = TextureStore(decode)
        region = rect("a", 0, 0, 2, 2)
        atlas = tools._png(solid(2, 2, (0, 32, 128, 128)))
        patch_png = tools._png(solid(2, 2, (0, 64, 255, 128)))
        raw = store.decode(atlas, True)
        user = store.decode(patch_png, False)
        self.assertEqual(raw.format(), QImage.Format_RGBA8888)
        self.assertEqual(user.format(), QImage.Format_RGBA8888_Premultiplied)
        memory_before = bytes(raw.constBits())
        view = parts.PartsView()
        try:
            view.set_sources([region], atlas, patch_png, atlas, {"a"}, 1, pma=True, decoder=store.decode)
            for channel in (0, 1, 2):
                preview = view.thumbnail(0, channel)
                self.assertEqual(preview.format(), QImage.Format_RGBA8888_Premultiplied)
                self.assertEqual(bytes(preview.constBits()), bytes((128, 32, 0, 128)) * 4)
                self.assertEqual(preview.pixelColor(0, 0).getRgb(), (255, 64, 0, 128))
            self.assertIs(view._images[0], raw)
            self.assertIs(view._images[1], user)
            self.assertEqual(reads, [True, False])
            exported = parts._unpack(raw, region, pma=True, straight=True)
            self.assertEqual(bytes(exported.constBits()), bytes((255, 64, 0, 128)) * 4)
            self.assertEqual(raw.format(), QImage.Format_RGBA8888)
            self.assertEqual(bytes(raw.constBits()), memory_before)
            view.release_sources()
            self.assertIsNone(view._decoder)
        finally:
            view.close()
            self.app.processEvents()


class NativeFitTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, WB_STUDIO_CACHE_DIR=self.root))

    def test_raw_fbo_fallback_cache_and_validation(self):
        ref = np.zeros((64, 64, 4), np.uint8)
        ref[16:26, 10:30] = (30, 90, 125, 255)
        src = tools._png(solid(10, 5))
        pixels = cv.cvtColor(ref, cv.COLOR_BGRA2RGBA).tobytes()
        raw = (64, 64, pixels)
        info = tools.fit_info(raw, src)
        self.assertEqual(info["place"], (2 * 1400 / 64, 10 * 1400 / 64, 16 * 1400 / 64))
        self.assertEqual(info["method"], "bounds")
        self.assertFalse(info["cached"])
        with patch.object(tools, "_image", side_effect=AssertionError("decoded on cache hit")):
            self.assertEqual(tools.fit_info(raw, src), dict(info, cached=True))
        with patch.object(studio_cache, "_FIT_VERSION", b"changed"):
            self.assertFalse(tools.fit_info(raw, src)["cached"])
        self.assertEqual(tools.fit_info(raw, src, force=True), info)
        self.assertEqual(tools.fit(tools._png(ref), src), info["place"])
        self.assertFalse(studio_cache.write_placement(b"z" * 32,
                         dict(place=(-1, 0, 0), method="bounds", inliers=0, total=0)))
        with self.assertRaises(ValueError):
            tools.fit_info((64, 64, pixels[:-1]), src)

    def test_in_memory_features_and_provenance(self):
        rng = np.random.default_rng(712)
        src = np.zeros((1200, 1200, 4), np.uint8)
        for x, y, r in rng.integers((35, 35, 5), (1165, 1165, 22), (350, 3)):
            cv.circle(src, (int(x), int(y)), int(r), (*map(int, rng.integers(30, 250, 3)), 255), -1)
        ref = cv.resize(src, (600, 600), interpolation=cv.INTER_AREA)
        ref[0, 0] = (70, 77, 80, 0)
        before = ref.copy()
        ref.setflags(write=False)
        self.assertGreater(feature_fit.match(ref, ref)["inliers"], 20)
        np.testing.assert_array_equal(before, ref)
        raw = (600, 600, cv.cvtColor(ref, cv.COLOR_BGRA2RGBA).tobytes())
        info = tools.fit_info(raw, tools._png(src))
        self.assertEqual(info["method"], "sift")
        self.assertGreater(info["inliers"], 20)
        self.assertAlmostEqual(info["place"][0], 1400 / 1200, delta=.01)
        self.assertLess(max(map(abs, info["place"][1:])), 2)
        self.assertTrue(tools.fit_info(raw, tools._png(src))["cached"])


if __name__ == "__main__":
    unittest.main()
