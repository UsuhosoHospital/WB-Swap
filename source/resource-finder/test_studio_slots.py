"""WB Swap integration tests. No real game or MOD directories are needed."""
from pathlib import Path
import json, tempfile, unittest
from unittest.mock import Mock, patch
import core, specialk_mods, wb_workflow as workflow


class StudioSlots(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        h = patch.object(core, "HOME", self.root / "home")
        h.start()
        self.addCleanup(h.stop)
        self.mods = self.root / "mods"
        self.folder = self.mods / ".wb-swap/leader-studio/1605/5"
        self.revision = "a" * 32
        self.directory = self.folder / self.revision
        self.directory.mkdir(parents=True)
        self.cat = Mock(byhash={})
        self.cat.resolve.return_value = {"hash": "CURRENT"}
        core.write_json(self.folder / "current.json", {"revision": self.revision})
        self.data = b"sample"
        (self.directory / "0.bundle").write_bytes(self.data)
        self.row = dict(source="0.bundle", source_sha=core.digest(self.data), old_hash="OLD",
                        studio_slot=5, leader_id="1605", status="분류 완료", stable_name="Prefabs/LeaderSkin/class_1605")
        self.index = self.directory / "items.json"
        core.write_json(self.index, [self.row])

    def test_sparse_selection(self):
        items = core.scan_mods(self.cat, self.mods, b"base")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["target_hash"], "CURRENT")
        self.assertEqual(Path(items[0]["source"]), self.directory / "0.bundle")
        versions = workflow.ordered_variants(items,"1605")
        self.assertEqual(len(versions), 5)
        for i in range(4):
            self.assertFalse(workflow.available_slot(versions,i))
            self.assertEqual(workflow.selected_slot(versions,i),4)
        self.assertTrue(workflow.available_slot(versions,4))
        self.assertEqual(workflow.ordered_variants(items,"1224"), [])

    def test_existing_number_is_replaced_and_other_is_kept(self):
        natural = []
        for package in ("first","second"):
            natural.append(dict(self.row,studio_slot=None,package=str(self.root / package),source_sha=package))
        order = [i["package"] for i in reversed(natural)]
        versions = workflow.ordered_variants(natural + [dict(self.row,studio_slot=1)],"1605",order)
        self.assertEqual([v["folder"] for v in versions],order)
        self.assertEqual(versions[0]["items"][0]["studio_slot"],1)
        self.assertEqual(versions[1]["items"],natural[:1])

    def test_invalid_index_and_missing_file_fail_before_apply(self):
        for change in (dict(source="../0.bundle"),dict(leader_id="1224"),dict(studio_slot=4),
                       dict(source_sha="invalid"),dict(source="2.bundle"),dict(stable_name="UI/abc_1604")):
            core.write_json(self.index, [dict(self.row,**change)])
            with self.subTest(change=change):
                items = core.scan_mods(self.cat, self.mods, b"base")
                self.assertEqual(len(items), 1)
                self.assertTrue(items[0].get("studio_error"))
                versions = workflow.ordered_variants(items, "1605")
                self.assertFalse(workflow.available_slot(versions, 4))
                self.assertTrue(versions[4]["error"])
                with self.assertRaises(ValueError):
                    core.studio_items(self.cat, self.mods, only=("1605", 5))

    def test_damage_masks_import_and_skips_only_the_selected_slot(self):
        self.index.write_bytes(b"")
        ordinary = dict(self.row, studio_slot=None, source=str(self.mods/"a"/"hash"),
                        package=str(self.mods/"existing"))
        items = core.studio_items(self.cat, self.mods) + [ordinary]
        order = ["", "", "", "", ordinary["package"]]
        versions = workflow.ordered_variants(items, "1605", order)
        self.assertEqual(versions[4]["items"], [])
        self.assertEqual(workflow.selected_slot(versions, 4), 4)
        with patch.object(core, "guard_game_closed"), patch.object(core, "prepare") as prepare:
            result = workflow.apply_enabled(self.cat, b"", items, set(), {"1605":4},
                                            {"1605":order}, self.root/"backups")
        prepare.assert_not_called()
        self.assertIn("1605", result["studio_errors"])

    def test_scan_keeps_healthy_siblings_and_retries_repaired_files(self):
        broken = self.folder.parent/"2"
        core.write_json(broken/"current.json", {"revision":"f"*32})
        all_rows = core.scan_mods(self.cat, self.mods, b"base")
        versions = workflow.ordered_variants(all_rows, "1605")
        self.assertTrue(versions[1].get("error"))
        self.assertTrue(workflow.available_slot(versions,4))
        changes, errors = core.studio_changes(self.cat, self.mods, {}, [])
        self.assertTrue(errors)
        self.assertIsNone(changes["1605",2].token)
        self.assertTrue(changes["1605",5].rows)

    def test_changed_pointer_is_seen_without_a_second_notification(self):
        marker = {"change":"d"*32, "action":"save", "slot":5, "leader_id":"1605", "removed":[]}
        core.write_json(self.folder/"change.json",marker)
        changes,errors = core.studio_changes(self.cat,self.mods,{},[])
        old = changes["1605",5]
        self.assertFalse(errors)
        latest = self.folder/("b"*32)
        core.write_json(latest/"items.json", [self.row])
        (latest/"0.bundle").write_bytes(self.data)
        core.write_json(self.folder/"current.json", {"revision":latest.name})
        changes,errors = core.studio_changes(self.cat,self.mods,{("1605",5):old.token},old.rows)
        self.assertFalse(errors)
        self.assertEqual(Path(changes["1605",5].rows[0]["source"]).parent,latest)
        with self.assertRaises(ValueError):
            core.studio_store.guard_active(old.rows[0])

    def test_manual_import_cannot_hide_new_or_damaged_slot(self):
        guard=core.studio_store.guard_selection
        imported=[dict(source="legacy",leader_id="1605")]
        guard("", "1605", 5, imported)
        guard(self.mods, "1605", 4, imported)
        guard(self.mods, "1605", 5, core.studio_items(self.cat,self.mods))
        with self.assertRaises(ValueError):
            guard(self.mods,"1605",5,imported)
        (self.folder/"current.json").write_bytes(b"")
        with self.assertRaises(ValueError):
            guard(self.mods,"1605",5,imported)

    def test_only_current_dds_is_visible(self):
        (self.directory/"deadbeef.dds").write_bytes(self.data)
        (self.folder/"stale.dds").write_bytes(b"old")
        core.write_json(self.index, [dict(self.row,source="deadbeef.dds",kind="dds",stable_name="DDS/deadbeef.dds")])
        self.assertEqual(specialk_mods.scan(self.mods), [])
        items=core.scan_mods(self.cat,self.mods,b"base")
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]["kind"],"dds")
