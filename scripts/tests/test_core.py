"""Tests for core maintenance behavior."""

import tempfile
import unittest
from pathlib import Path

from helpers import (
    _FakeRepo,
    core,
)


class LoadManifestTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = _FakeRepo(Path(self._tmp.name))
        self.ctx = core.Context(repo_root=self.repo.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_load_manifest_round_trips(self):
        m = core.load_manifest(self.ctx)
        self.assertEqual(m["name"], "test-agentry")
        self.assertEqual(len(m["plugins"]), 2)

    def test_load_manifest_missing_file_aborts(self):
        self.repo.manifest_path.unlink()
        with self.assertRaises(SystemExit):
            core.load_manifest(self.ctx)

    def test_load_manifest_invalid_json_aborts(self):
        self.repo.manifest_path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(SystemExit):
            core.load_manifest(self.ctx)

    def test_load_plugins_returns_list(self):
        self.assertEqual(core.load_plugins(self.ctx), self.repo.manifest_dict["plugins"])

    def test_select_plugins_all_when_none(self):
        self.assertEqual(
            core.select_plugins(self.repo.manifest_dict["plugins"], None), self.repo.manifest_dict["plugins"]
        )

    def test_select_plugins_specific_name(self):
        result = core.select_plugins(self.repo.manifest_dict["plugins"], "a")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["name"], "a")

    def test_select_plugins_multiple_names_preserves_manifest_order(self):
        result = core.select_plugins(self.repo.manifest_dict["plugins"], ["b", "a"])
        self.assertEqual([p["name"] for p in result], ["a", "b"])

    def test_select_plugins_dedupes_repeated_names(self):
        result = core.select_plugins(self.repo.manifest_dict["plugins"], ["a", "a"])
        self.assertEqual([p["name"] for p in result], ["a"])

    def test_select_plugins_unknown_aborts(self):
        with self.assertRaises(SystemExit):
            core.select_plugins(self.repo.manifest_dict["plugins"], "nope")

    def test_select_plugins_reports_all_unknown_names(self):
        with self.assertRaises(SystemExit) as cm:
            core.select_plugins(self.repo.manifest_dict["plugins"], ["nope", "missing"])
        self.assertIn("'nope'", str(cm.exception))
        self.assertIn("'missing'", str(cm.exception))
