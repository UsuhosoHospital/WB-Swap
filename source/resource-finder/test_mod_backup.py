"""Exercise discovery and real ZIP creation using only temporary mod trees."""

from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

import mod_backup


class ModBackupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.mods = self.root / "모드 번들"
        self.mods.mkdir()
        self.data = self.root / "app/data"
        self.dat = self.root / "Persistent/dat"
        self.sk = self.root / "Special K"
        self.profile = self.sk / "Profiles/Shadowverse Worlds Beyond"
        self.textures = self.profile / "SK_Res/inject/textures"
        self.backup = self.root / "보관"
        self.folders = dict(mod=self.mods, sk="", data=self.data, backup=self.backup, dat=self.dat)
        self.selection = {"disabled": ["1605"], "slots": {"1605": 5}}

    @staticmethod
    def put(path, payload):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        return path

    def members(self, prefix, root, entries):
        return {f"{prefix}/{name}": self.put(root / name, payload) for name, payload in entries.items()}

    def check_backup(self, expected, counts, **overrides):
        folders = {**self.folders, **overrides}
        original = {name: path.read_bytes() for name, path in expected.items()}
        target, files, info = mod_backup.collect(**folders)
        self.assertEqual(target, folders["backup"] / mod_backup.FOLDER)
        self.assertEqual(files, expected)
        self.assertEqual(info["counts"], counts)
        path, count, textures = mod_backup.create(version="test", selection=self.selection, **folders)
        self.assertEqual(path.parent, target)
        self.assertRegex(path.name, r"^WB_Swap_Mods_\d{8}-\d{6}-[0-9a-f]+\.zip$")
        self.assertEqual((count, textures), (len(expected), counts.get("special_k", 0)))
        with zipfile.ZipFile(path) as archive:
            self.assertCountEqual(archive.namelist(), [*expected, "manifest.json"])
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["schema"], 1)
            self.assertEqual(manifest["version"], "test")
            self.assertIsNotNone(datetime.fromisoformat(manifest["created"]).tzinfo)
            self.assertEqual(manifest["selection"], self.selection)
            self.assertEqual(manifest["counts"], counts)
            self.assertEqual(manifest["locations"], info["locations"])
            self.assertCountEqual(manifest["files"], [
                {"path": key, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
                for key, raw in original.items()
            ])
            for name, source in expected.items():
                self.assertEqual(archive.read(name), original[name], name)
                self.assertEqual(source.read_bytes(), original[name], name)
        return path

    def test_extensionless_bundles_source_zip_game_and_previous_backups(self):
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as source:
            source.writestr("pack/0.bundle", b"UnityFS\0source")
        expected = self.members("mod_bundle", self.mods, {
            "리더/AB/ABCDEF0123456789": b"UnityFS\0raw",
            "renamed.other": b"UnityFS\0renamed",
            "cards/0.bundle": b"UnityFS\0card",
            "리더/원본.zip": package.getvalue(),
            "mixed/7fffffff.dds": b"DDS mixed",
        })
        game = self.mods / "Persistent/dat"
        self.put(game / "AB/original", b"UnityFS\0game")
        self.put(game / "original.dds", b"DDS game")
        self.put(self.mods / "notes.txt", b"personal")
        self.put(self.mods / "arbitrary", b"UnityFSx")
        self.put(self.mods / "WB_Swap_Mods_20260101-000000-1234abcd.zip", package.getvalue())
        self.put(self.mods / mod_backup.FOLDER / "old-renamed.zip", package.getvalue())
        for suffix in ("tmp", "lock", "pending", "before", "orphan"):
            self.put(self.mods / f"part.{suffix}", b"UnityFS\0transient")
        first = self.check_backup(expected, {"bundle": 5}, dat=game, backup=self.mods)
        snapshot = first.read_bytes()
        second = self.check_backup(expected, {"bundle": 5}, dat=game, backup=self.mods)
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), snapshot)

    def test_all_studio_revisions_without_lock_or_staging_files(self):
        slot = ".wb-swap/leader-studio/1605/5"
        old, current = "a" * 32, "b" * 32
        expected = self.members("mod_bundle", self.mods, {
            f"{slot}/current.json": json.dumps({"revision": current}).encode(),
            f"{slot}/{old}/0.bundle": b"UnityFS\0old",
            f"{slot}/{old}/items.json": b"[]",
            f"{slot}/{current}/0.bundle": b"UnityFS\0new",
            f"{slot}/{current}/state.bin": b"state",
            f"{slot}/{current}/items.json": b"[]",
            f"{slot}/{current}/ab12cd34.dds": b"DDS saved",
        })
        self.put(self.mods / slot / "save.lock", b"locked")
        self.put(self.mods / slot / ".staging/0.bundle", b"UnityFS\0partial")
        self.put(self.mods / slot / current / "state.bin.tmp", b"partial")
        self.put(self.mods / ".wb-swap/tmp/unused.bundle", b"UnityFS\0stale")
        self.check_backup(expected, {"studio": len(expected)})

    def test_special_k_only_preserves_duplicate_basenames_and_subfolders(self):
        expected = self.members("SpecialK/textures", self.textures, {
            "abc12345.dds": b"DDS root",
            "한글/abc12345.dds": b"DDS nested",
            "other/deep/abc12345.DDS": b"DDS deep",
        })
        self.put(self.textures / "notes.txt", b"ignore")
        self.put(self.textures / "images.zip", b"ignore")
        self.put(self.profile / "abc12345.dds", b"outside textures")
        self.check_backup(expected, {"special_k": 3}, mod="", sk=self.sk, dat="")

    def test_same_name_in_three_distinct_sources_is_kept_separately(self):
        data = self.mods / "app/data"
        expected = self.members("mod_bundle", self.mods, {"abc12345.dds": b"DDS bundle"})
        expected.update(self.members("SpecialK/textures", self.textures, {"abc12345.dds": b"DDS active"}))
        expected.update(self.members("data", data, {"leader-custom/1605/abc12345.dds": b"DDS custom"}))
        self.put(data / "backups/cards/old/abc12345.dds", b"DDS game backup")
        counts = {"bundle": 1, "special_k": 1, "custom_leaders": 1}
        self.check_backup(expected, counts, data=data, sk=self.textures)

    def test_custom_and_disabled_mods_with_an_unused_special_k_profile(self):
        self.profile.mkdir(parents=True)
        expected = self.members("data", self.data, {
            "cards/custom/22/00000001.dds": b"DDS card",
            "leader-custom/1605/0.bundle": b"UnityFS\0custom",
            "leader-custom/1605/original/00000002.dds": b"DDS original",
            "backups/specialk-disabled/1007/00000003.dds": b"DDS disabled",
            "cards/disabled.json": b'["22"]',
            "state/specialk-installed.json": b"{}",
        })
        self.put(self.data / "backups/cards/old/0.bundle", b"UnityFS\0game copy")
        self.put(self.data / "thumbs-v1/preview.dds", b"DDS cache")
        self.put(self.dat.parent / ".wb-swap/cards-disabled.json", b"[]")
        counts = {"custom_cards": 1, "custom_leaders": 2, "disabled_special_k": 1, "settings": 2}
        for sk in (self.profile, self.textures):
            with self.subTest(sk=sk):
                self.check_backup(expected, counts, mod="", sk=sk)
                self.assertFalse(self.textures.exists())

    def test_nested_special_k_and_pending_lists_preserved_once(self):
        nested = self.mods / "profile/inject/textures"
        expected = self.members("SpecialK/textures", nested, {"old/skin.dds": b"DDS skin"})
        expected.update(self.members("data", self.data, {"cards/pending-0123456789abcdef.json": b'["test"]'}))
        self.put(self.data / "cards/index.json", b"cache")
        self.put(self.data / "cards/pending-invalid.json", b"bad")
        self.check_backup(expected, {"special_k": 1, "settings": 1}, sk=nested)

    def test_catalog_mirror_and_disabled_fallback_are_stored_once(self):
        catalog = b"current"
        rel = ".wb-swap/resource-lists/" + hashlib.sha256(catalog).hexdigest() + ".manifest"
        older = b'{"old":1}'
        old_rel = ".wb-swap/resource-lists/" + hashlib.sha256(older).hexdigest() + ".cards.json"
        expected = self.members("mod_bundle", self.mods, {"0.bundle": b"UnityFS\0mod", rel: catalog})
        self.put(self.dat.parent / rel, catalog)
        self.put(self.mods / ".wb-swap/resource-lists/other.json", b"ignore")
        expected.update(self.members("Persistent", self.dat.parent, {
            old_rel: older, ".wb-swap/cards-disabled.json": b'["22"]',
        }))
        self.check_backup(expected, {"bundle": 1, "catalog": 2, "settings": 1})

    def test_settings_and_empty_folders_alone_do_not_produce_backups(self):
        self.profile.mkdir(parents=True)
        self.put(self.data / "cards/disabled.json", b"[]")
        for settings in ({}, {"mod": "", "sk": self.profile}, {"mod": "", "sk": ""}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                mod_backup.create(version="test", selection={}, **{**self.folders, **settings})
        self.assertFalse(self.textures.exists())
        self.assertFalse(self.backup.exists())

    def test_missing_sources_and_unsafe_destinations_are_rejected(self):
        self.put(self.mods / "0.bundle", b"UnityFS\0mod")
        self.put(self.dat / "0.bundle", b"UnityFS\0game")
        nested = self.backup / mod_backup.FOLDER / "sources"
        self.put(nested / "0.bundle", b"UnityFS\0other")
        for settings, error in [
            ({"mod": self.root / "missing"}, FileNotFoundError),
            ({"sk": self.root / "missing"}, FileNotFoundError),
            ({"mod": self.dat}, ValueError),
            ({"backup": self.dat}, ValueError),
            ({"mod": nested}, ValueError),
            ({"backup": "relative"}, ValueError),
        ]:
            with self.subTest(settings=settings), self.assertRaises(error):
                mod_backup.collect(**{**self.folders, **settings})
        self.assertFalse(list(self.root.rglob("*.zip")))
