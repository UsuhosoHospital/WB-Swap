"""Exercise main-window damaged-slot handling without opening a window or applying a MOD."""

import queue
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import app
import core


def value(initial):
    var = Mock()
    var.get.return_value = initial
    return var


class StudioDamage(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(core, "HOME", self.root / "state"))
        self.enterContext(
            patch.object(
                core, "prepare", side_effect=AssertionError("unexpected staging")
            )
        )
        self.enterContext(
            patch.object(
                core,
                "guard_game_closed",
                side_effect=AssertionError("unexpected game check"),
            )
        )
        self.enterContext(
            patch.object(
                core.Catalog, "scan", side_effect=AssertionError("unexpected game scan")
            )
        )
        self.folder = self.root / ".wb-swap/leader-studio/1605/3"
        self.revision = "a" * 32
        core.write_json(self.folder / "current.json", {"revision": self.revision})
        (self.broken,) = core.studio_items(None, self.root)
        self.healthy = {
            "source": str(self.root / "ok/leader/0.bundle"),
            "source_sha": "a" * 64,
            "old_hash": "ok",
            "stable_name": "UI/mock_1224",
            "status": "분류 완료",
            "leader_id": "1224",
        }
        self.a = a = app.App.__new__(app.App)
        a.root = Mock()
        a.test = True
        a.work = Mock(card=False)
        a.leaders = [
            {
                "id": key,
                "name": name,
                "hideWithMaleAnimal": False,
                "releaseLabel": "demo",
            }
            for key, name in (("1605", "A"), ("1224", "B"))
        ]
        a.byid = {c["id"]: c for c in a.leaders}
        a.library = [self.broken]
        a.mod, a.sk, a.backup = (
            value(str(self.root)),
            value(""),
            value(str(self.root / "backup")),
        )
        a.dat, a.steam = value(""), value("")
        a.hide_male, a.hide_unowned = value(False), value(True)
        a.selected, a.picked, a.active_slot = "1605", ["1605"], 2
        a.selected_slots, a.slot_folders, a.disabled = {"1605": 2}, {}, set()
        a.variant_source, a.catalog, a.base, a.check_task = None, None, None, None
        a.items, a.plans, a.file_display_rows, a.icon_cells = [], [], [], []
        a.checks, a.studio_seen, a.sessions = {}, {}, {}
        a.slots = [Mock() for _ in range(5)]
        a.busy = a.discovering = False
        a.jobs = queue.Queue()
        for attr in (
            "status",
            "status_label",
            "apply_button",
            "restore_button",
            "missing_label",
            "file_empty",
            "dds_notice",
            "summary",
            "counts",
            "detail",
            "unclassified_button",
            "run",
            "render_roster",
            "refresh_connected_dds",
            "refresh_dds_faces",
            "start_checks",
            "filter_changed",
            "save_prefs",
            "mark_applied",
        ):
            setattr(a, attr, Mock())

    def test_error_remains_visible_and_can_open_studio_but_not_apply(self):
        a = self.a
        self.assertEqual([c["id"] for c in a.visible_leaders()], ["1605"])
        a.focus_leader()
        a.render_files()
        self.assertFalse(a.items)
        self.assertEqual(a.slots[2].configure.call_args.kwargs["text"], "3!")
        self.assertEqual(a.slots[2].configure.call_args.kwargs["state"], "normal")
        self.assertIn(
            self.broken["studio_error"], a.file_empty.configure.call_args.kwargs["text"]
        )
        self.assertEqual(a.apply_button.configure.call_args.kwargs["state"], "disabled")
        self.assertIn("3번", a.tooltip(a.leaders[0]))
        a.apply()
        self.assertIn("점검 필요", a.status.set.call_args.args[0])
        a.apply_picked()
        a.run.assert_not_called()
        with patch.object(app.studio_launch.Opening, "start", lambda _, env, spawn: spawn()), patch.object(app.subprocess, "Popen") as launch:
            a.open_studio("1605")
        self.assertEqual(launch.call_args.kwargs["env"]["WB_STUDIO_SLOT"], "3")

    def test_explicit_healthy_alternative_and_damaged_slot_are_both_inspectable(self):
        a = self.a
        a.library += [dict(self.healthy, leader_id="1605", studio_slot=1)]
        a.render_files = Mock()
        a.choose_slot(0)
        self.assertEqual(a.items[0]["studio_slot"], 1)
        self.assertEqual(a.selected_slots["1605"], 0)
        a.choose_slot(1)  # vacant
        self.assertEqual(a.active_slot, 0)
        a.choose_slot(2)
        self.assertEqual(a.active_slot, 2)
        self.assertFalse(a.items)
        self.assertTrue(a.picked_variant("1605")["error"])
        a.apply()
        a.run.assert_not_called()

    def test_retry_repair_without_replacing_marker_or_pointer(self):
        a = self.a
        a.library = []
        a.studio_seen[("1605", 3)] = ("previous", "stamp")
        a.refresh_selection = Mock()
        changes, checks, errors = app.read_studio_updates(
            self.root, None, None, a.studio_seen, a.library
        )
        self.assertTrue(errors)
        a.merge_studio(changes, checks)
        self.assertNotIn(("1605", 3), a.studio_seen)
        self.assertTrue(a.variants()[2]["error"])
        data = b"synthetic bundle"
        row = dict(
            self.healthy,
            source="0.bundle",
            leader_id="1605",
            studio_slot=3,
            source_sha=core.digest(data),
            stable_name="UI/mock_1605",
        )
        revision = self.folder / self.revision
        core.write_json(revision / "items.json", [row])
        (revision / "0.bundle").write_bytes(data)
        changes, checks, errors = app.read_studio_updates(
            self.root, None, None, a.studio_seen, a.library
        )
        self.assertFalse(errors)
        a.merge_studio(changes, checks)
        self.assertTrue(a.studio_seen[("1605", 3)])
        self.assertEqual(len(a.library), 1)
        self.assertEqual(a.variants()[2]["items"][0]["source_sha"], core.digest(data))

    def test_mixed_manual_selection_skips_only_damaged_leader(self):
        a = self.a
        a.library.append(self.healthy)
        a.catalog = SimpleNamespace(signature="temporary")
        a.picked = ["1224", "1605"]
        a.render_files()
        self.assertEqual(a.apply_button.configure.call_args.kwargs["state"], "normal")
        a.run.side_effect = lambda work, done: done(work())
        a.confirm_batch = Mock(return_value=True)

        def apply_good(_cat, _base, items, *args, **kwargs):
            self.assertEqual(items, [self.healthy])
            self.assertTrue(kwargs["confirm"]({"skipped": 0}))
            return {"sessions": {}, "leaders": 1, "restored": [], "skipped": []}

        with (
            patch.object(core, "guard_game_closed"),
            patch.object(core.Catalog, "scan", return_value=a.catalog),
            patch.object(
                app.workflow, "apply_enabled", side_effect=apply_good
            ) as apply,
        ):
            a.apply()
            apply.assert_called_once()
        preview = a.confirm_batch.call_args.args[0]
        self.assertEqual(
            preview["studio_errors"], {"1605": self.broken["studio_error"]}
        )
        self.assertEqual(preview["skipped"], 1)
        self.assertIn("점검 필요 1명", a.status.set.call_args.args[0])

    def test_new_studio_slot_blocks_a_previously_selected_import(self):
        a = self.a
        a.library = [self.healthy]
        a.selected, a.picked, a.active_slot = "1224", ["1224"], 0
        a.catalog = SimpleNamespace(signature="temporary")
        a.run.side_effect = lambda work, done: done(work())
        pointer = self.root / ".wb-swap/leader-studio/1224/1/current.json"
        core.write_json(pointer, {"revision": "b" * 32})
        with (
            patch.object(core.Catalog, "scan", return_value=a.catalog),
            patch.object(app.workflow, "apply_enabled") as apply,
        ):
            for kind in ("bundle", "dds"):
                with self.subTest(kind=kind):
                    a.items = [dict(self.healthy, kind=kind)]
                    with self.assertRaises(ValueError):
                        a.apply()
            apply.assert_not_called()

    def test_new_studio_slot_during_confirmation_stops_manual_batch(self):
        a = self.a
        a.library = [self.healthy]
        a.picked = ["1224"]
        a.catalog = SimpleNamespace(signature="temporary")
        a.run.side_effect = lambda work, done: done(work())

        def accept(_counts):
            pointer = self.root / ".wb-swap/leader-studio/1224/1/current.json"
            core.write_json(pointer, {"revision": "b" * 32})
            return True

        a.confirm_batch = Mock(side_effect=accept)
        with (
            patch.object(core, "guard_game_closed"),
            patch.object(core.Catalog, "scan", return_value=a.catalog),
            patch.object(
                app.workflow,
                "apply_enabled",
                side_effect=lambda *args, **kwargs: kwargs["confirm"]({"skipped": 0}),
            ),
            self.assertRaises(ValueError),
        ):
            a.apply_picked()
        a.confirm_batch.assert_called_once()

    def test_confirmation_and_completion_distinguish_damage_from_missing_backup(self):
        a = self.a
        errors = {"1605": self.broken["studio_error"]}
        counts = {
            "replace": 0,
            "same": 0,
            "restore": 0,
            "clean": 0,
            "copy": 0,
            "delete": 0,
            "generic": 0,
            "skipped": 2,
            "studio_errors": errors,
        }
        answer = queue.Queue()
        with patch.object(app.messagebox, "askokcancel", return_value=False) as dialog:
            a.confirm_dialog(counts, answer)
            text = dialog.call_args.args[1]
            self.assertIn("백업이 없어 복원에서 제외한 리더 1명", text)
            self.assertIn(self.broken["studio_error"], text)
        self.assertFalse(answer.get_nowait())
        result = {
            "sessions": {},
            "leaders": 0,
            "changed": 0,
            "cleaned": 0,
            "skipped": ["1605", "1224"],
            "studio_errors": errors,
        }
        a.scanned((None, None, a.library, result))
        message = a.status.set.call_args.args[0]
        self.assertIn("점검 필요 1명", message)
        self.assertIn("백업 없음 1명", message)
        a.mark_applied.assert_not_called()


if __name__ == "__main__":
    unittest.main()
