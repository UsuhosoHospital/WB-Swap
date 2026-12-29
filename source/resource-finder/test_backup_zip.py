import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from backup_zip import write_archive


class BackupZipTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.destination = self.root / "새 폴더" / "백업.zip"
        self.source = self.root / "sample.bin"
        self.source.write_bytes(b"original")
        self.files = {"모드/파일.bin": self.source}

    def test_unicode_zip64_manifest_and_progress(self):
        empty = self.root / "empty"
        empty.touch()
        self.files["data/empty"] = empty
        metadata = {"version": 1, "label": "모드 백업"}
        progress = []
        # Exercise ZIP64 headers and multiple blocks with tiny real files.
        with patch.object(zipfile, "ZIP64_LIMIT", 5), patch("backup_zip._CHUNK", 4):
            result = write_archive(self.destination, self.files, metadata,
                                   lambda *args: progress.append(args))
        self.assertEqual(result, self.destination)
        self.assertEqual(list(result.parent.iterdir()), [result])
        self.assertNotIn("files", metadata)
        with zipfile.ZipFile(result) as archive:
            self.assertEqual(archive.namelist(), [*self.files, "manifest.json"])
            self.assertEqual(archive.getinfo("모드/파일.bin").extract_version, 45)
            raw = archive.read("manifest.json")
            self.assertIn("모드 백업".encode("utf-8"), raw)
            records = []
            for name, path in self.files.items():
                data = path.read_bytes()
                self.assertEqual(archive.read(name), data)
                records.append({"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            self.assertEqual(json.loads(raw), {**metadata, "files": records})
        self.assertEqual(progress, [(stage, done, 8) for stage in ("백업 파일 작성 중", "백업 파일 검증 중")
                                    for done in (0, 4, 8)])

    def test_rejects_unsafe_paths_before_creating_output(self):
        for names in [("",), ("../a",), ("a/./b",), ("a//b",), ("a/",), ("/a",),
                      ("a\\b",), ("C" + ":/a",), ("a:stream",), ("a\x00b",), ("CON.txt",),
                      ("a. /b",), ("Manifest.JSON",), ("manifest.json/b",), ("A", "a"),
                      ("a/b", "A"), ("é", "e\u0301")]:
            with self.subTest(names=names), self.assertRaises(ValueError):
                write_archive(self.destination, dict.fromkeys(names, self.source), {})
        with self.assertRaises(ValueError):
            write_archive(self.destination, {"folder": self.root}, {})
        with self.assertRaises(FileNotFoundError):
            write_archive(self.destination, {"missing": self.root / "missing"}, {})
        self.assertFalse(self.destination.parent.exists())

    def test_no_space_does_not_start_writing(self):
        with patch("backup_zip.shutil.disk_usage", return_value=SimpleNamespace(free=8)):
            with self.assertRaisesRegex(OSError, "공간"):
                write_archive(self.destination, self.files, {})
        self.assertEqual(list(self.destination.parent.iterdir()), [])

    def test_never_overwrites_an_existing_or_competing_file(self):
        def publish_competitor(stage, done, total):
            if stage == "백업 파일 검증 중" and done == total:
                self.destination.write_bytes(b"competitor")

        for progress in (publish_competitor, None):
            with self.assertRaises(FileExistsError):
                write_archive(self.destination, self.files, {}, progress)
            self.assertEqual(self.destination.read_bytes(), b"competitor")
            self.assertEqual(list(self.destination.parent.iterdir()), [self.destination])

    def test_detects_late_changes_to_an_already_written_source(self):
        second = self.root / "second"
        second.write_bytes(b"second")
        self.files["second"] = second

        for change in ("modify", "remove"):
            def change_source(stage, done, total):
                if stage == "백업 파일 검증 중" and done == total:
                    if change == "modify":
                        self.source.write_bytes(b"modified")
                        os.utime(self.source, (1000000000, 1000000000))
                    else:
                        self.source.unlink()

            with self.subTest(change=change), self.assertRaises(OSError):
                write_archive(self.destination, self.files, {}, change_source)
            self.assertEqual(list(self.destination.parent.iterdir()), [])
            self.assertEqual(second.read_bytes(), b"second")

    def test_rejects_corruption_even_with_a_valid_zip_crc(self):
        def corrupt(stage, done, total):
            if stage == "백업 파일 검증 중" and done == 0:
                partial, = self.destination.parent.iterdir()
                with zipfile.ZipFile(partial) as archive:
                    raw = archive.read("manifest.json")
                with zipfile.ZipFile(partial, "w") as archive:
                    archive.writestr("모드/파일.bin", b"modified")
                    archive.writestr("manifest.json", raw)

        with self.assertRaisesRegex(OSError, "내용 검증"):
            write_archive(self.destination, self.files, {}, corrupt)
        self.assertEqual(list(self.destination.parent.iterdir()), [])
        self.assertEqual(self.source.read_bytes(), b"original")

    def test_failure_cleans_only_this_writers_temporary_file(self):
        self.destination.parent.mkdir()
        other = self.destination.parent / ".wb-unrelated.tmp"
        other.write_bytes(b"keep")

        def cancel(stage, done, total):
            if done:
                raise RuntimeError("cancel")

        with self.assertRaisesRegex(RuntimeError, "cancel"):
            write_archive(self.destination, self.files, {}, cancel)
        self.assertEqual(list(self.destination.parent.iterdir()), [other])
        self.assertEqual(other.read_bytes(), b"keep")
