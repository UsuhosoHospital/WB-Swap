"""Synthetic motion placement, undo and draft recovery without a game installation."""

import json
import unittest
from dataclasses import replace
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import native_app  # noqa: F401 - use the desktop app's local dependencies
from native_studio.document import State
from native_studio.edits import atlas_png
from native_studio.history import History
from native_studio.recovery import RecoverySession
from studio_document_test import picture, png, red, rig_row


def tracks(row, data):
    files = {**row["files"], "demo.skel": data}
    return dict(row, files=files, motionTransfer=True)


class MotionStateTests(unittest.TestCase):
    def setUp(self):
        self.portrait = dict(picture(png(10)), sourceRevision="b" * 32)
        self.original = rig_row(png(2, 3, 4), origin="원본")
        self.first = dict(rig_row(png(1, 1, 1)), sourceRevision="a" * 32)
        self.base = State().merge(2, [self.portrait])
        self.inherited = State().merge(1, [self.first]).merge(2, [self.portrait])
        self.paint = png(8, 9, 10)

    def test_implicit_and_inherited_rigs_restore_without_exporting_donor(self):
        for before in (self.base, self.inherited):
            with self.subTest(inherited=before.rows_dirty):
                result = before.placed_motion(self.original, self.paint, 1, "class")
                self.assertEqual(result.slot, 2)
                self.assertEqual(result.slot_revision, "b" * 32)
                self.assertEqual(result.rows_dirty, before.rows_dirty)
                self.assertTrue(result.dirty)
                self.assertFalse(result.needs_atlas("class"))
                self.assertTrue(result.needs_atlas("excite"))
                self.assertTrue(result.needs_atlas("vs"))
                row = result.rows["demo/class"]
                self.assertEqual(result.reference("class", row), png(2, 3, 4))
                out = {r["kind"]: r for r in result.output(None)}
                self.assertEqual(atlas_png(out["class"]["files"]), self.paint)
                self.assertEqual(out["portrait"], self.portrait)
                self.assertEqual(result.discard(1, None), before)
                self.assertEqual(self.original["files"]["page.png"], png(2, 3, 4))

    def test_history_and_input_ownership_across_shared_regions(self):
        before = self.base.with_picture(png(20), "선택", "class")
        before = before.moved((2, -3, 4), "class")
        before = before.switch_scene("class", "excite").moved((1.5, 1, 2), "excite")
        edit = before.placed_motion(self.original, self.paint, 3, "excite")
        self.assertEqual(edit.used_mask, 2)
        self.assertEqual(edit.pending_mask, 3)
        self.assertTrue(edit.workspace_dirty)
        self.assertEqual(edit.place, (1.5, 1, 2))
        self.assertEqual(edit.switch_scene("excite", "class").place, (2, -3, 4))
        history, seen = History(), []
        a, b = (before, "excite", 1), (edit, "excite", 3)
        history.record(a, b)
        history.step(False, b, seen.append)
        history.step(True, a, seen.append)
        self.assertEqual(seen, [a, b])
        self.assertEqual(edit.discard(3, None), before)

    def test_partial_discard_keeps_donor_until_last_pending_scene(self):
        rig = SimpleNamespace(
            usage={"battle": 1, "evolution": 2, "shared": 3},
            regions=[
                {"name": name, "x": i, "y": 0, "width": 1, "height": 1}
                for i, name in enumerate(("battle", "evolution", "shared"))
            ],
        )
        edit = self.inherited.placed_motion(self.original, self.paint, 3, "class")
        updated = tracks(self.original, b"new tracks")
        edit = edit.placed_motion(updated, self.paint, 2, "excite")
        partial = edit.discard(1, lambda k: (rig, edit.rows["demo/class"]))
        self.assertEqual(red(partial.results["class"]), [2, 9, 10])
        self.assertEqual(partial.rows["demo/class"], updated)
        self.assertEqual(partial.used_mask, 2)
        self.assertEqual(partial.discard(2, None), self.inherited)

    def test_save_and_next_track_edit_restore_the_committed_pixels_and_rig(self):
        before = self.inherited.with_picture(png(20), "선택", "class")
        edit = before.placed_motion(self.original, self.paint, 1, "class")
        self.assertFalse(edit.workspace_dirty)
        items = [dict(r, sourceRevision="c" * 32) for r in edit.output(None)]
        saved = edit.after_save(2, items)
        self.assertFalse(saved.prior_rigs)
        self.assertFalse(saved.unsaved)
        row = saved.rows["demo/class"]
        self.assertEqual(saved.reference("class", row), png(2, 3, 4))
        self.assertEqual(atlas_png(row["files"]), self.paint)
        self.assertEqual(saved.slot_revision, "c" * 32)
        for target in (row, tracks(row, b"new")):
            followup = saved.placed_motion(target, png(5, 6, 7), 1, "class")
            self.assertEqual(followup.discard(1, None), saved)

    def test_independent_replacements_keep_other_rig_rollback(self):
        vs = rig_row(png(12), "vs", "원본")
        edit = self.base.placed_motion(self.original, self.paint, 1, "class")
        both = edit.placed_motion(vs, png(13), 4, "vs")
        self.assertEqual(both.discard(4, None), edit)
        changed = tracks(self.original, b"explicit track edit")
        explicit = both.with_row(changed)
        self.assertEqual(explicit.discard(7, None), self.base.with_row(changed))
        merged = both.merge(1, [self.first], partial=True)
        self.assertEqual(
            merged.discard(4, None), self.base.merge(1, [self.first], partial=True)
        )
        fresh = picture(png(14))
        self.assertEqual(
            edit.merge(3, [fresh]).discard(1, None), State().merge(3, [fresh])
        )

    def test_bad_scene_and_inconsistent_rollback_are_rejected(self):
        for bits, scene in ((1, "vs"), (4, "vs"), (2, "class"), (1, None)):
            with self.assertRaises(ValueError):
                self.base.placed_motion(self.original, self.paint, bits, scene)
        wrong = dict(self.original, resource=self.portrait["resource"])
        with self.assertRaises(ValueError):
            self.base.placed_motion(wrong, self.paint, 1, "class")
        edit = self.base.placed_motion(self.original, self.paint, 1, "class")
        for bad in ({"vs": None}, {"class": dict(self.first, resource="other")}, []):
            with self.assertRaises(ValueError):
                replace(edit, prior_rigs=bad)
        with self.assertRaises(TypeError):
            edit.prior_rigs["class"] = self.first

    def test_recovered_placement_can_be_discarded_and_legacy_drafts_load(self):
        for before in (self.base, self.inherited):
            with TemporaryDirectory() as root:
                edit = before.placed_motion(self.original, self.paint, 1, "class")
                writer = RecoverySession("1234", root)
                writer.save(edit, "class", 3)
                writer.close(keep=True)
                reader = RecoverySession("1234", root)
                try:
                    (draft,) = reader.candidates()
                    restored, scene, tab = reader.load(draft)
                    self.assertEqual((scene, tab), ("class", 3))
                    self.assertEqual(restored.discard(1, None), replace(before, slot=0))
                    path = writer.folder / "draft.json"
                    data = json.loads(path.read_bytes())
                    if prior := data["state"]["prior_rigs"]["class"]:
                        prior["files"] = {"page.png": "invalid"}
                        path.write_text(json.dumps(data), "utf-8")
                        with self.assertRaises(ValueError):
                            reader.load(draft)
                    data["state"]["prior_rigs"] = {"vs": None}
                    path.write_text(json.dumps(data), "utf-8")
                    with self.assertRaises(ValueError):
                        reader.load(draft)
                    del data["state"]["prior_rigs"]
                    path.write_text(json.dumps(data), "utf-8")
                    legacy, _, _ = reader.load(draft)
                    self.assertFalse(legacy.prior_rigs)
                finally:
                    reader.close()


if __name__ == "__main__":
    unittest.main()
