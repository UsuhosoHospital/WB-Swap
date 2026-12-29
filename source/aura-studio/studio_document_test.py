"""Document, history and recovery tests using only synthetic pixels and temporary folders."""

import io
import json
import os
import subprocess
import sys
import threading
import unittest
from concurrent.futures import CancelledError
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from native_studio import recovery
from native_studio.document import State
from native_studio.edits import atlas_png
from native_studio.history import History
from native_studio.recovery import RecoverySession


def png(*values):
    stream = io.BytesIO()
    im = Image.new("RGBA", (len(values), 1))
    im.putdata([(v, 0, 0, 255) for v in values])
    im.save(stream, "PNG")
    return stream.getvalue()


def red(data):
    with Image.open(io.BytesIO(data)) as im:
        return list(im.getchannel("R").tobytes())


def rig_row(data, kind="class", origin="1"):
    return {
        "resource": "demo/" + kind,
        "name": kind,
        "kind": kind,
        "origin": origin,
        "files": {
            "page.png": data,
            "demo.skel": b"skeleton",
            "demo.atlas": b"page.png\n",
        },
    }


def picture(data):
    return {
        "resource": "demo/picture",
        "name": "portrait",
        "kind": "portrait",
        "files": {"input.png": data},
    }


def view(doc):
    return doc, "class", 1


class DocumentTests(unittest.TestCase):
    def test_source_atlas_presence_survives_inherited_rows_and_tracks_each_scene(self):
        first = [rig_row(png(1)), rig_row(png(2), "vs")]
        full = State().merge(1, first)
        self.assertEqual(full.missing_atlases, 0)
        stills = [
            picture(png(3)),
            dict(picture(png(4)), resource="vs_low", kind="still"),
        ]
        for prior in (State(), full):
            missing = prior.merge(2, stills)
            self.assertTrue(
                all(missing.needs_atlas(s) for s in ("class", "excite", "vs"))
            )
            self.assertFalse(missing.merge(0, []).needs_atlas("vs"))
            with_class = missing.merge(1, first[:1], partial=True)
            self.assertFalse(with_class.needs_atlas("class"))
            self.assertFalse(with_class.needs_atlas("excite"))
            self.assertTrue(with_class.needs_atlas("vs"))
            self.assertTrue(missing.needs_atlas("class"))
            with_vs = missing.merge(1, first[1:], partial=True)
            self.assertTrue(with_vs.needs_atlas("class"))
            self.assertFalse(with_vs.needs_atlas("vs"))
            self.assertFalse(missing.with_row(first[0]).needs_atlas("class"))
            self.assertEqual(missing.after_save(3, first).missing_atlases, 0)
            self.assertEqual(full.after_save(2, stills).missing_atlases, 7)

    def test_pending_atlas_and_partial_input(self):
        portrait = picture(png(9))
        motion = rig_row(png(1))
        fresh = State()
        imported = fresh.merge(2, [portrait], partial=True, source_rows=[portrait])
        self.assertTrue(imported.needs_atlas("class"))
        covered = imported.placed("class", png(2), 1)
        self.assertFalse(covered.needs_atlas("class"))
        self.assertTrue(covered.needs_atlas("excite"))
        self.assertTrue(
            covered.discard(1, lambda k: (None, motion)).needs_atlas("class")
        )
        selectable = fresh.merge(
            1, [portrait], partial=True, source_rows=[portrait, motion]
        )
        self.assertFalse(selectable.needs_atlas("class"))
        self.assertTrue(selectable.needs_atlas("vs"))
        for invalid in (True, 2, 5, -1):
            with self.assertRaises(ValueError):
                State(missing_atlases=invalid)

    def test_input_and_export_do_not_mutate_history(self):
        original = png(1)
        row = rig_row(original)
        row["sourceSnapshot"] = {"bytes": b"bundle", "names": ["a"]}
        state = State().merge(1, [row])
        row["files"]["page.png"] = png(2)
        row["sourceSnapshot"]["names"].append("b")
        frozen = state.rows["demo/class"]
        self.assertIs(atlas_png(frozen["files"]), original)
        self.assertEqual(frozen["sourceSnapshot"]["names"], ("a",))
        with self.assertRaises(TypeError):
            frozen["files"]["page.png"] = b"x"
        with self.assertRaises(TypeError):
            frozen["sourceSnapshot"].clear()
        exported = state.output(None)
        exported[0]["files"].clear()
        exported[0]["sourceSnapshot"]["names"].clear()
        self.assertEqual(atlas_png(frozen["files"]), original)
        self.assertEqual(frozen["sourceSnapshot"]["names"], ("a",))

    def test_full_import_keeps_unmatched_resources_and_results(self):
        base = State().merge(
            1, [rig_row(png(1)), picture(png(2)), rig_row(png(3), "vs")]
        )
        edited = base.placed("class", png(4), 3).placed("vs", png(5), 4)
        merged = edited.merge(2, [rig_row(png(6))])
        self.assertEqual(merged.slot, 2)
        self.assertEqual(merged.mask, 4)
        self.assertEqual(merged.pending_mask, 4)
        self.assertEqual(set(merged.results), {"vs"})
        self.assertIs(merged.rows["demo/picture"], base.rows["demo/picture"])
        self.assertTrue(merged.dirty)
        self.assertEqual(edited.mask, 7)
        self.assertFalse(merged.merge(0, []).rows)

    def test_slot_revision_is_not_taken_from_a_partial_import_or_retained_row(self):
        first = dict(rig_row(png(1)), sourceRevision="a" * 32)
        second = dict(picture(png(2)), sourceRevision="b" * 32)
        self.assertIsNone(State().slot_revision)
        self.assertEqual(State().merge(1, [picture(png(0))]).slot_revision, "")
        selected = State().merge(1, [first])
        imported = selected.merge(2, [second], partial=True)
        self.assertEqual(imported.slot_revision, first["sourceRevision"])
        merged = selected.merge(2, [second])
        self.assertEqual(merged.slot_revision, second["sourceRevision"])
        self.assertEqual(len(merged.rows), 2)
        committed = merged.after_save(
            2, [dict(row, sourceRevision="c" * 32) for row in (first, second)]
        )
        self.assertEqual(committed.slot_revision, "c" * 32)
        self.assertIsNone(committed.merge(0, []).slot_revision)
        with self.assertRaises(ValueError):
            State().merge(1, [first, second])
        history = History()
        history.record(view(imported), view(merged))
        calls = []
        history.step(False, view(merged), calls.append)
        self.assertEqual(calls[0][0].slot_revision, first["sourceRevision"])
        history.step(True, view(imported), calls.append)
        self.assertEqual(calls[1][0].slot_revision, second["sourceRevision"])

    def test_overlay_keeps_the_current_result_and_rejects_mismatched_layouts(self):
        old, paint = png(1), png(2)
        state = State().placed("class", paint, 1)
        buf = io.BytesIO()
        Image.new("RGBA", (1, 1)).save(buf, "PNG")
        transparent = rig_row(buf.getvalue(), origin="2")
        new = state.merge(
            2, [transparent], partial=True, overlay=True, original=[rig_row(old)]
        )
        self.assertEqual(red(atlas_png(new.rows["demo/class"]["files"])), [2])
        self.assertEqual(new.mask, 0)
        self.assertTrue(new.dirty)
        bad = rig_row(png(3))
        bad["files"]["demo.atlas"] += b"size: 1,1"
        with self.assertRaises(ValueError):
            state.merge(3, [bad], partial=True, overlay=True, original=[rig_row(old)])
        self.assertIs(state.results["class"], paint)

    def test_cancel_during_overlay_leaves_input_and_previous_result_untouched(self):
        first, second = rig_row(png(1)), rig_row(png(2))
        doc = State().merge(1, [first]).placed("class", png(3), 1)
        check = Mock(side_effect=[None, CancelledError()])
        with self.assertRaises(CancelledError):
            doc.merge(2, [second], partial=True, overlay=True, cancel=check)
        self.assertEqual(check.call_count, 2)
        self.assertEqual(doc.rows["demo/class"]["files"], first["files"])
        self.assertEqual(doc.results["class"], png(3))
        self.assertEqual(second["files"]["page.png"], png(2))

    def test_compare_original_but_discard_to_last_save(self):
        a, b, c, d = (png(i) for i in range(4))
        painted = State().placed("class", b, 1)
        saved = painted.after_save(1, [rig_row(b)], original=[rig_row(a)])
        self.assertEqual(saved.mask, 1)
        self.assertEqual(saved.pending_mask, 0)
        self.assertIs(saved.discard(7, None), saved)
        self.assertFalse(saved.unsaved)
        restored = saved.placed("class", c, 1).discard(1, None)
        base = restored.rows["demo/class"]
        self.assertIs(restored.reference("class", base), a)
        self.assertIs(restored.results["class"], b)
        self.assertIs(atlas_png(base["files"]), b)
        self.assertIs(atlas_png(restored.output(lambda k: (None, base))[0]["files"]), b)
        self.assertFalse(restored.unsaved)
        saved_again = restored.placed("class", d, 1).after_save(2, [rig_row(d)])
        self.assertIs(saved_again.reference("class", saved_again.rows["demo/class"]), a)
        self.assertIs(
            saved_again.placed("class", c, 1).discard(7, None).results["class"], d
        )

    def test_partial_discard_preserves_shared_regions_and_other_pending_scene(self):
        a, b, c = png(1, 2, 3, 4), png(5, 6, 7, 8), png(9, 10, 11, 12)
        regions = [
            {"name": name, "x": i, "y": 0, "width": 1, "height": 1}
            for i, name in enumerate(("battle", "evolve", "shared", "unused"))
        ]
        rig = SimpleNamespace(
            usage={"battle": 1, "evolve": 2, "shared": 3}, regions=regions
        )
        saved = (
            State()
            .merge(1, [rig_row(a)])
            .placed("class", b, 3)
            .after_save(1, [rig_row(b)])
        )
        updated = saved.placed("class", c, 3).placed("class", c, 1, part_name="unused")
        partial = updated.discard(1, lambda k: (rig, saved.rows["demo/class"]))
        self.assertEqual(red(partial.results["class"]), [5, 10, 11, 8])
        self.assertEqual(partial.pending_mask, 2)
        self.assertEqual(partial.mask, 3)
        self.assertTrue(partial.dirty)
        self.assertEqual(partial.discard(2, None).results["class"], b)
        self.assertFalse(partial.discard(2, None).dirty)

    def test_discard_does_not_clear_unrelated_motion_changes(self):
        base = State().merge(1, [rig_row(png(1))])
        edit = base.placed("class", png(2), 1)
        updated = edit.with_row(dict(base.rows["demo/class"], motionTransfer=True))
        self.assertTrue(updated.discard(1, None).dirty)
        self.assertTrue(updated.discard(1, None).rows["demo/class"]["motionTransfer"])

    def test_positions_are_scene_specific_and_require_one_positive_scale(self):
        pos1, pos2 = (1.5, 4, -2), (0.25, 7, 11)
        current = (
            State().moved(pos1, "class").switch_scene("class", "vs").moved(pos2, "vs")
        )
        self.assertEqual(current.switch_scene("vs", "class").place, pos1)
        other = current.switch_scene("vs", "excite")
        self.assertIsNone(other.place)
        self.assertEqual(other.switch_scene("excite", "vs").place, pos2)
        for pos in (
            (0, 0, 0),
            (-1, 0, 0),
            (1, 2, 3, 4),
            (1, float("nan"), 0),
            (True, 0, 0),
        ):
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                current.moved(pos, "class")

    def test_draft_input_is_separate_from_mod_dirty(self):
        state = (
            State()
            .merge(1, [rig_row(png(1))])
            .with_picture(png(2), "윤곽.png", "class")
        )
        self.assertTrue(state.workspace_dirty)
        self.assertFalse(state.dirty)
        self.assertNotIn("input.png", state.output(None)[0]["files"])
        self.assertTrue(state.after_save(1, [rig_row(png(1))]).unsaved)
        layer = state.moved((1.5, 2, 3), "class")
        unrelated = layer.placed("class", png(3), 1)
        self.assertTrue(unrelated.workspace_dirty)
        applied = layer.placed("class", png(4), 1, consume_input=True)
        self.assertFalse(applied.workspace_dirty)
        self.assertTrue(applied.discard(1, None).workspace_dirty)
        self.assertFalse(applied.after_save(1, [rig_row(png(4))]).unsaved)
        moved_again = applied.moved((1, 5, 2), "class")
        self.assertTrue(moved_again.after_save(1, [rig_row(png(4))]).workspace_dirty)

    def test_shared_part_paint_uses_only_the_current_input_position(self):
        a, b = (1, 0, 1), (2, 3, 4)
        doc = State().with_picture(png(1), "demo", "class").moved(a, "class")
        doc = doc.switch_scene("class", "excite").moved(b, "excite")
        doc = doc.with_row(rig_row(png(2)))
        self.assertEqual(doc.place, b)
        doc = doc.placed("class", png(3), 3, consume_input="excite")
        self.assertTrue(doc.workspace_dirty)
        self.assertEqual(doc.used_mask, 2)
        self.assertTrue(doc.after_save(1, [rig_row(png(3))]).workspace_dirty)
        doc = doc.switch_scene("excite", "class")
        self.assertEqual(doc.place, a)
        self.assertFalse(
            doc.placed("class", png(4), 3, consume_input="class").workspace_dirty
        )
        with self.assertRaises(ValueError):
            doc.placed("class", png(5), 3, consume_input="vs")


class HistoryTests(unittest.TestCase):
    def test_failed_refresh_rolls_back_both_stacks(self):
        hist = History()
        a = view(State())
        b = view(State().moved((2, 1, 0), "class"))
        hist.record(a, b)
        calls = []

        def render(snapshot):
            calls.append(snapshot)
            if snapshot is a:
                raise ValueError("bad frame")

        with self.assertRaisesRegex(ValueError, "bad frame"):
            hist.step(False, b, render)
        self.assertEqual(calls, [a, b])
        self.assertEqual(list(hist.undo), [a])
        self.assertFalse(hist.redo)

    def test_new_drag_after_undo_discards_redo_even_during_coalescing(self):
        hist = History()
        a, b, c, d = (view(State().moved((1, x, 0), "class")) for x in range(4))
        hist.record(a, b)
        hist.record(b, c)
        hist.step(False, c, lambda s: None)
        hist.record(b, d, coalesce=True)
        self.assertEqual(list(hist.undo), [a, b])
        self.assertFalse(hist.redo)
        hist.record(d, c, coalesce=True)
        self.assertEqual(list(hist.undo), [a, b])

    def test_combined_capacity_excludes_current_and_shared_buffers(self):
        hist = History(max_steps=3, max_bytes=8)
        a, b, c, d, e = [view(State(image=bytes([i]) * 4)) for i in range(5)]
        hist.record(a, b)
        hist.record(b, c)
        hist.record(c, d)
        self.assertEqual(list(hist.undo), [b, c])
        self.assertEqual(hist.used_bytes, 8)
        hist.step(False, d, lambda s: None)
        self.assertEqual(hist.used_bytes, 8)
        self.assertEqual(list(hist.undo), [b])
        self.assertEqual(list(hist.redo), [d])
        hist.step(True, c, lambda s: None)
        hist.record(d, e)
        self.assertEqual(list(hist.undo), [c, d])
        hist.clear()
        for i in range(10):
            hist.record(view(replace(a[0], caption=str(i))), b)
        self.assertEqual(hist.used_bytes, 4)
        self.assertEqual(len(hist.undo), 3)
        hist.record(view(State(image=b"over limit")), b)
        self.assertFalse(hist.undo)
        self.assertEqual(hist.used_bytes, 0)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.input = (
            State(slot=2)
            .with_picture(png(19), "분해 입력.png", "class")
            .moved((2, -1, 9), "class")
        )

    def session(self, leader="1234", **kwargs):
        session = RecoverySession(leader, self.root, **kwargs)
        self.addCleanup(session.close)
        return session

    def test_active_sessions_are_isolated_and_recovery_requires_save_as(self):
        active, other = self.session(), self.session()
        active.save(self.input, "class", 1)
        self.assertFalse(other.candidates())
        active.close(keep=True)
        self.assertFalse(self.session("5678").candidates())
        (draft,) = other.candidates()
        self.assertEqual(draft.slot, 2)
        recovered, scene, tab = other.load(draft)
        self.assertEqual((scene, tab), ("class", 1))
        self.assertEqual(recovered, replace(self.input, slot=0))
        other.save(recovered, scene, tab)
        other.discard(draft)
        self.assertFalse(active.folder.exists())
        other.close()
        self.assertFalse(other.folder.exists())

    def test_atlas_warning_and_legacy_draft(self):
        for legacy in (False, True):
            writer, reader = self.session(), self.session()
            writer.save(self.input, "class", 1)
            writer.close(keep=True)
            if legacy:
                path = writer.folder / "draft.json"
                data = json.loads(path.read_bytes())
                del data["state"]["missing_atlases"]
                path.write_text(json.dumps(data), "utf-8")
            (draft,) = reader.candidates()
            restored, _, _ = reader.load(draft)
            self.assertTrue(restored.needs_atlas("class"))
            self.assertTrue(restored.needs_atlas("vs"))
            reader.discard(draft)
            reader.close()

    def test_abrupt_process_exit_releases_lock_and_leaves_a_readable_draft(self):
        script = """
import os, sys
from native_studio.recovery import RecoverySession
from native_studio.document import State
s = RecoverySession("1234", sys.argv[1])
s.save(State().with_picture(bytes.fromhex(sys.argv[2]), "sample.png", "class"), "class", 1)
os._exit(23)
"""
        # The child only imports the document layer and uses this test's temp root.
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join(str(path) for path in sys.path if path)
        child = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                script,
                str(self.root),
                self.input.image.hex(),
            ],
            cwd=Path(__file__).parent,
            check=False,
            env=env,
            timeout=20,
            capture_output=True,
        )
        self.assertEqual(child.returncode, 23, child.stderr)
        other = self.session()
        (draft,) = other.candidates()
        self.assertEqual(other.load(draft)[0].image, self.input.image)

    def test_recover_source_snapshot_edited_original_and_saved_comparison(self):
        origin = rig_row(png(10), "vs", "원본")
        active = self.session(original=[origin])
        saved = rig_row(png(5))
        saved.update(
            sourceSnapshot={"content": b"snapshot", "name": "demo"},
            sourceRevision="a" * 32,
        )
        doc = (
            State()
            .merge(1, [rig_row(png(2))])
            .placed("class", png(5), 1)
            .after_save(1, [saved])
        )
        doc = doc.placed("class", png(6), 1).placed("vs", png(11), 4)
        active.submit(doc, "vs", 3)
        active.close(keep=True)
        reader = self.session()
        restored, scene, tab = reader.load(reader.candidates()[0])
        self.assertEqual((scene, tab), ("vs", 3))
        self.assertIsNone(restored.slot_revision)
        self.assertEqual(restored.rows["demo/class"]["sourceRevision"], "a" * 32)
        self.assertEqual(
            restored.rows["demo/class"]["sourceSnapshot"]["content"], b"snapshot"
        )
        self.assertEqual(restored.rows["demo/vs"]["files"], origin["files"])
        self.assertEqual(restored.references["class"], png(2))
        self.assertEqual(restored.discard(7, None).results["class"], png(5))

    def test_recovery_preserves_implicit_rig_until_original_changes(self):
        original = rig_row(png(10), "class", "원본")
        active = self.session(original=[original])
        active.save(State().placed("class", png(11), 1), "class", 3)
        active.close(keep=True)
        same = self.session(original=[original])
        (draft,) = same.candidates()
        doc, _, _ = same.load(draft)
        self.assertFalse(doc.rows)
        self.assertFalse(doc.discard(1, None).output(None))
        updated = self.session(original=[rig_row(png(20), "class", "원본")])
        doc, _, _ = updated.load(draft)
        self.assertEqual(doc.rows["demo/class"]["files"], original["files"])

    def test_hash_cache_does_not_pin_bytes_and_repairs_unexpected_blob_changes(self):
        active = self.session()
        image = self.input.image
        count = sys.getrefcount(image)
        active.save(self.input, "class", 1)
        self.assertEqual(sys.getrefcount(image), count)
        (path,) = active.folder.glob("*.blob")
        path.write_bytes(b"z" * len(image))
        os.utime(path, (1000, 1000))
        active.save(self.input, "class", 1)
        self.assertEqual(path.read_bytes(), image)

    def test_failed_thread_start_is_reported_and_next_write_still_runs(self):
        active = self.session()
        with patch.object(
            threading.Thread, "start", side_effect=RuntimeError("worker refused")
        ):
            active.submit(self.input, "class", 1)
        self.assertIn("worker refused", active.take_error())
        active.submit(self.input, "class", 1)
        active.flush()
        self.assertTrue((active.folder / "draft.json").is_file())

    def test_content_deduplication_and_corruption_detection(self):
        session = self.session()
        doc = self.input.merge(1, [picture(self.input.image)], partial=True)
        session.save(doc, "class", 1)
        files = list(session.folder.glob("*.blob"))
        self.assertEqual(len(files), 1)
        session.close(keep=True)
        other = self.session()
        (draft,) = other.candidates()
        restored, _, _ = other.load(draft)
        self.assertIs(
            restored.image, restored.rows["demo/picture"]["files"]["input.png"]
        )
        files[0].write_bytes(b"x" * len(self.input.image))
        with self.assertRaises(ValueError):
            other.load(draft)

    def test_interrupted_commit_keeps_previous_manifest(self):
        active = self.session()
        active.save(self.input, "class", 1)
        real_replace = os.replace

        def interrupt(src, dest):
            if Path(dest).name == "draft.json":
                raise OSError("simulated interruption")
            real_replace(src, dest)

        with patch.object(recovery.os, "replace", side_effect=interrupt):
            active.submit(self.input.with_picture(png(2), "other", "vs"), "vs", 2)
            active.flush()
            self.assertIn("simulated interruption", active.take_error())
            self.assertFalse(active.take_error())
        active.close(keep=True)
        other = self.session()
        self.assertEqual(other.load(other.candidates()[0])[0].image, self.input.image)

    def test_latest_edit_wins_and_clean_state_removes_old_draft(self):
        active = self.session()
        started, resume = threading.Event(), threading.Event()
        store = active._store
        writes = []

        def slow(doc, scene, tab):
            writes.append(doc.caption)
            started.set()
            if not resume.wait(5):
                raise TimeoutError()
            store(doc, scene, tab)

        with patch.object(active, "_store", side_effect=slow):
            active.submit(self.input, "class", 1)
            self.assertTrue(started.wait(5))
            active.submit(replace(self.input, caption="second"), "vs", 2)
            active.submit(replace(self.input, caption="third"), "excite", 1)
            resume.set()
            active.flush()
        self.assertEqual(writes, [self.input.caption, "third"])
        self.assertFalse(active.take_error())
        active.submit(State(), "class", 0)
        active.flush()
        self.assertFalse((active.folder / "draft.json").exists())
        self.assertFalse(list(active.folder.glob("*.blob")))

    def test_bad_schema_path_and_transform_rejected_without_touching_unrelated_file(
        self,
    ):
        active = self.session()
        active.save(self.input, "class", 1)
        extra = active.folder / "user.png"
        extra.write_bytes(png(2))
        active.close(keep=True)
        reader = self.session()
        (draft,) = reader.candidates()
        path = active.folder / "draft.json"
        original = json.loads(path.read_bytes())
        broken = json.loads(path.read_bytes())
        broken["state"]["image"]["$blob"] = "../user.png"
        path.write_text(json.dumps(broken), "utf-8")
        with self.assertRaises(ValueError):
            reader.load(draft)
        broken = json.loads(json.dumps(original))
        broken["state"]["place"] = [-1, 0, 0]
        path.write_text(json.dumps(broken), "utf-8")
        with self.assertRaises(ValueError):
            reader.load(draft)
        path.write_text(json.dumps({**original, "schema": 999}), "utf-8")
        self.assertFalse(reader.candidates())
        self.assertTrue(reader.take_error())
        path.write_text(json.dumps(original), "utf-8")
        reader.discard(draft)
        self.assertEqual(extra.read_bytes(), png(2))
        with self.assertRaises(ValueError):
            self.session("../unsafe")


if __name__ == "__main__":
    unittest.main()
