"""Tests for inventory maintenance behavior."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import (
    _FakeRepo,
    _make_namespace,
    core,
    inventory,
    terminal,
)


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = _FakeRepo(Path(self._tmp.name))
        self.ctx = core.Context(repo_root=self.repo.root)
        terminal.init_colors(self.ctx, False)

    def tearDown(self):
        terminal.init_colors(self.ctx, False)
        self._tmp.cleanup()

    def test_component_selection_defaults_to_all(self):
        self.assertEqual(core.component_selection(None), set(core.COMPONENTS))

    def test_component_selection_expands_all(self):
        self.assertEqual(core.component_selection(["skills", "all"]), set(core.COMPONENTS))

    def test_build_inventory_counts_selected_components(self):
        manifest = self.repo.manifest_dict
        plugins = core.select_plugins(manifest["plugins"], None)
        report = inventory.build_inventory(manifest, plugins, {"skills", "rules"}, include_paths=False)
        self.assertEqual(report["totals"]["plugins"], 2)
        self.assertEqual(report["totals"]["components"]["skills"], 2)
        self.assertEqual(report["totals"]["components"]["rules"], 3)
        self.assertEqual(report["totals"]["components"]["agents"], 0)
        self.assertEqual(report["totals"]["componentEntries"], 5)

    def test_build_inventory_includes_paths(self):
        plugin = self.repo.manifest_dict["plugins"][0]
        report = inventory.build_inventory(
            self.repo.manifest_dict,
            [plugin],
            {"skills", "commands", "rules"},
            include_paths=True,
        )
        components = report["plugins"][0]["components"]
        self.assertEqual(components["skills"][0]["path"], "plugins/a/skills/skill-one")
        self.assertEqual(components["commands"][0]["path"], "plugins/a/commands/command-one.md")
        self.assertEqual(components["rules"][0]["path"], "rules/code-quality/a.md")

    def test_inventory_count_cell_dims_zero_when_color_enabled(self):
        terminal.init_colors(self.ctx, True)
        self.assertEqual(inventory.inventory_count_cell(self.ctx, 0, 2), "\033[2m 0\033[0m")
        self.assertEqual(inventory.inventory_count_cell(self.ctx, 3, 2), " 3")

    def test_cmd_inventory_prints_summary_table_by_default(self):
        ns = _make_namespace(plugin=None, component=None, color="never", paths=False, details=False, json=False)
        with mock.patch("builtins.print") as pr:
            rv = inventory.cmd_inventory(self.ctx, ns)
        self.assertEqual(rv, 0)
        joined = "\n".join(str(c.args[0]) if c.args else "" for c in pr.call_args_list)
        self.assertIn("Inventory: test-agentry 0.1.0", joined)
        self.assertIn("plugin", joined)
        self.assertIn("version", joined)
        self.assertIn("skills", joined)
        self.assertIn("a", joined)
        self.assertIn("b", joined)
        self.assertNotIn("plugin a", joined)
        self.assertNotIn("skill-one", joined)

    def test_inventory_summary_title_falls_back_to_brand_when_name_empty(self):
        # When the manifest has no name, the title falls back to BRAND, so a
        # downstream catalog shows its own brand rather than the literal Agentry.
        report = {
            "name": "",
            "version": "",
            "plugins": [],
            "totals": {
                "plugins": 0,
                "componentEntries": 0,
                "components": {c: 0 for c in core.COMPONENTS},
            },
        }
        with mock.patch.object(self.ctx, "brand", "Downstream"), mock.patch("builtins.print") as pr:
            inventory.print_inventory_summary(self.ctx, report, set(core.COMPONENTS))
        joined = "\n".join(str(c.args[0]) if c.args else "" for c in pr.call_args_list)
        self.assertIn("Inventory: Downstream", joined)
        self.assertNotIn("Inventory: Agentry", joined)

    def test_cmd_inventory_details_prints_component_membership(self):
        ns = _make_namespace(plugin="a", component=["skills"], color="never", paths=False, details=True, json=False)
        with mock.patch("builtins.print") as pr:
            rv = inventory.cmd_inventory(self.ctx, ns)
        self.assertEqual(rv, 0)
        joined = "\n".join(str(c.args[0]) if c.args else "" for c in pr.call_args_list)
        self.assertIn("skills: 1 (skill-one)", joined)
        self.assertNotIn("agent-one", joined)

    def test_cmd_inventory_prints_json_report(self):
        ns = _make_namespace(plugin="a", component=["skills"], color="never", paths=True, details=False, json=True)
        with mock.patch("builtins.print") as pr:
            rv = inventory.cmd_inventory(self.ctx, ns)
        self.assertEqual(rv, 0)
        data = json.loads(pr.call_args.args[0])
        self.assertEqual(data["plugins"][0]["name"], "a")
        self.assertEqual(data["totals"]["components"]["skills"], 1)
        self.assertEqual(data["plugins"][0]["components"]["skills"][0]["path"], "plugins/a/skills/skill-one")
