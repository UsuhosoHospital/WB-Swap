"""Synthetic, in-memory checks for the missing-part policy in both import paths."""

import unittest
from concurrent.futures import CancelledError
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from native_studio import tools
from studio_pixels_test import quad, rect, scene, solid


def rig(regions, *, usage=None, refs=None, uvs=None):
    return SimpleNamespace(
        page="page.png",
        width=16,
        height=4,
        pma=True,
        regions=regions,
        refs=refs or {},
        usage=usage or {},
        uvs=uvs or {},
    )


class UnmatchedParts(unittest.TestCase):
    def setUp(self):
        self.page = solid(16, 4, (42, 10, 20, 77))
        self.donor = solid(16, 4, (0, 225, 10, 255))
        self.hit = rect("hit", 0, 0, 2, 4)

    def transfer(self, dst, src, scope=4, **options):
        before, donor = tools._png(self.page), tools._png(self.donor)
        target_files, donor_files = {"page.png": before}, {"page.png": donor}
        with patch("native_studio.rig.Rig", side_effect=(dst, src)):
            try:
                output = tools.transplant(target_files, donor_files, scope, **options)
            finally:
                self.assertEqual(target_files, {"page.png": before})
                self.assertEqual(donor_files, {"page.png": donor})
        return tools._image(output)

    def test_vs_default_keeps_missing_and_clear_respects_storage_and_padding(self):
        dst = rig([self.hit, rect("absent", 3, 1, 2, 5, 90)])
        src = rig([self.hit])
        expected = self.page.copy()
        expected[:, :2] = self.donor[:, :2]
        np.testing.assert_array_equal(self.transfer(dst, src), expected)
        expected[1:3, 3:8] = 0
        np.testing.assert_array_equal(
            self.transfer(dst, src, keep_unmatched=False), expected
        )

    def test_placement_clears_only_missing_exclusive_parts(self):
        regions = [
            rect(name, i * 4, 0, 4, 4)
            for i, name in enumerate(("face", "extra", "shared", "other"))
        ]
        dst = rig(regions)
        dst.clip_usage = lambda names: {"face": 1, "extra": 1, "shared": 3, "other": 2}
        meshes = scene(("face", quad(0, 0, 4, 4, (0, 0, 0.25, 1))))
        page, source = tools._png(self.page), tools._png(self.donor)
        for keep in (True, False):
            output, written, cleared = tools.place_on_motion(
                dst, page, source, (1, 0, 0), meshes, ["move"], keep_unmatched=keep
            )
            result = tools._image(output)
            self.assertEqual(written, {"face"})
            self.assertEqual(cleared, set() if keep else {"extra"})
            np.testing.assert_array_equal(result[:, 8:], self.page[:, 8:])
            np.testing.assert_array_equal(
                result[:, 4:8], self.page[:, 4:8] if keep else 0
            )
            self.assertTrue((result[:, :4, 3] == 77).all())
            self.assertTrue((result[:, :4, 0] == 0).all())
        self.assertEqual(source, tools._png(self.donor))
        self.assertEqual(page, tools._png(self.page))

    def test_no_pixel_change_rejected_before_clearing(self):
        dst = rig([self.hit, rect("extra", 4, 0, 4, 4)])
        dst.clip_usage = lambda names: {"hit": 1, "extra": 1}
        mesh = scene(("hit", quad(0, 0, 2, 4, (0, 0, 0.125, 1))))
        data = tools._png(self.donor)
        with self.assertRaisesRegex(ValueError, "바뀌는 픽셀"):
            tools.place_on_motion(
                dst, data, data, (1, 0, 0), mesh, ["move"], keep_unmatched=False
            )

    def test_partial_class_preserves_shared_adjacent_and_other_scene(self):
        dst = rig(
            [
                self.hit,
                rect("miss", 2, 0, 3, 4),
                rect("edge", 6, 0, 3, 4),
                rect("shared", 8, 0, 4, 4),
                rect("other", 12, 0, 4, 4),
            ],
            usage={"hit": 1, "miss": 1, "edge": 1, "shared": 3, "other": 2},
        )
        expected = self.page.copy()
        expected[:, :2] = self.donor[:, :2]
        expected[:, 2:5] = 0
        np.testing.assert_array_equal(
            self.transfer(dst, rig([self.hit]), 1, keep_unmatched=False), expected
        )

    def test_slot_match_and_ambiguous_donor_are_not_missing(self):
        key = ("skin", "slot", "face")
        dst = rig(
            [self.hit, rect("dup", 2, 0, 4, 4), rect("absent", 6, 0, 2, 4)],
            refs={key: "hit"},
        )
        src = rig(
            [
                rect("alternate", 0, 0, 2, 4),
                rect("dup", 2, 0, 4, 4),
                rect("dup", 7, 0, 4, 4),
            ],
            refs={key: "alternate"},
        )
        expected = self.page.copy()
        expected[:, :2] = self.donor[:, :2]
        expected[:, 6:8] = 0
        np.testing.assert_array_equal(
            self.transfer(dst, src, keep_unmatched=False), expected
        )

    def test_clear_preserves_aliased_duplicate_and_fully_blocked_regions(self):
        page = self.page.copy()
        regions = [
            self.hit,
            rect("dup", 2, 0, 3, 4),
            rect("dup", 6, 0, 2, 4),
            rect("alias1", 8, 0, 4, 4),
            rect("alias2", 8, 0, 4, 4),
            rect("blocked", 9, 0, 2, 4),
            rect("free", 11, 0, 3, 4),
        ]
        cleared = tools.clear_unmatched(
            page, regions, {}, {"hit"}, {r["name"] for r in regions}
        )
        self.assertEqual(cleared, {"free"})
        expected = self.page.copy()
        expected[:, 12:14] = 0
        np.testing.assert_array_equal(page, expected)

    def test_clear_respects_mesh_shape_and_neighbors(self):
        page = self.page.copy()
        regions = [
            rect("hit", 0, 0, 8, 4),
            rect("gap", 4, 0, 10, 4),
            rect("excluded", 11, 0, 5, 4),
        ]
        uvs = {
            name: quad(0, 0, 1, 1, (left / 16, 0, right / 16, 1))[:, 2:4].tobytes()
            for name, left, right in (
                ("hit", 0, 6),
                ("gap", 5, 13),
                ("excluded", 12, 16),
            )
        }
        cleared = tools.clear_unmatched(page, regions, uvs, {"hit"}, {"hit", "gap"})
        self.assertEqual(cleared, {"gap"})
        expected = self.page.copy()
        expected[:, 6:12] = 0
        np.testing.assert_array_equal(page, expected)

    def test_clear_uses_mesh_interior_and_reports_only_changes(self):
        page = self.page.copy()
        regions = [self.hit, rect("mesh", 3, 0, 8, 4), rect("empty", 12, 0, 4, 4)]
        uvs = {
            "mesh": quad(0, 0, 1, 1, (4 / 16, 0.25, 10 / 16, 0.75))[:, 2:4].tobytes()
        }
        page[:, 12:] = 0
        expected = page.copy()
        expected[1:3, 4:10] = 0
        args = page, regions, uvs, {"hit"}, {"mesh", "empty"}
        self.assertEqual(tools.clear_unmatched(*args), {"mesh"})
        self.assertEqual(tools.clear_unmatched(*args), set())
        np.testing.assert_array_equal(page, expected)

    def test_without_a_match_and_on_cancel_the_input_survives(self):
        page = self.page.copy()
        for matched in (set(), {"unknown"}):
            self.assertFalse(
                tools.clear_unmatched(page, [self.hit], {}, matched, {"hit"})
            )
        with self.assertRaisesRegex(ValueError, "공통 부품"):
            self.transfer(
                rig([self.hit]), rig([rect("other", 0, 0, 2, 4)]), keep_unmatched=False
            )

        def cancel():
            raise CancelledError()

        with self.assertRaises(CancelledError):
            tools.clear_unmatched(page, [self.hit], {}, {"hit"}, {"hit"}, cancel=cancel)
        np.testing.assert_array_equal(page, self.page)


if __name__ == "__main__":
    unittest.main()
