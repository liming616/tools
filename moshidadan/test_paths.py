"""统一数据目录与旧文件迁移测试。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import paths


class DataDirectoryTest(unittest.TestCase):
    def test_environment_override_creates_data_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "moshidadan"
            with mock.patch.dict(
                os.environ,
                {"MOSHIDADAN_DATA_DIR": str(target)},
                clear=False,
            ):
                self.assertEqual(paths.data_dir(), str(target))
            self.assertTrue(target.is_dir())

    def test_packaged_runtime_uses_configured_default_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "moshidadan"
            with mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(paths, "is_frozen", return_value=True), \
                    mock.patch.object(paths, "PACKAGED_DATA_DIR", str(target)):
                self.assertEqual(paths.data_dir(), str(target))
            self.assertTrue(target.is_dir())


class LegacyMigrationTest(unittest.TestCase):
    def test_migration_copies_runtime_files_and_keeps_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            legacy = base / "legacy"
            target = base / "target"
            legacy.mkdir()
            for name in ("config.json", "collected_data.json", "admin_data.json"):
                (legacy / name).write_text(name, encoding="utf-8")

            copied = paths.migrate_legacy_data_files(target, legacy)

            self.assertEqual(
                set(copied),
                {"config.json", "collected_data.json", "admin_data.json"},
            )
            for name in copied:
                self.assertEqual(
                    (target / name).read_text(encoding="utf-8"),
                    name,
                )
                self.assertTrue((legacy / name).exists())
            self.assertTrue((target / ".migration_v1_completed").exists())

    def test_migration_does_not_overwrite_target_or_repeat(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            legacy = base / "legacy"
            target = base / "target"
            legacy.mkdir()
            target.mkdir()
            (legacy / "config.json").write_text("legacy", encoding="utf-8")
            (target / "config.json").write_text("target", encoding="utf-8")

            first = paths.migrate_legacy_data_files(target, legacy)
            second = paths.migrate_legacy_data_files(target, legacy)

            self.assertEqual(first, [])
            self.assertEqual(second, [])
            self.assertEqual(
                (target / "config.json").read_text(encoding="utf-8"),
                "target",
            )
