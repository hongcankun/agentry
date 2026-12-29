"""Tests for cli maintenance behavior."""

import argparse
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import (
    _FakeRepo,
    cli,
    core,
    terminal,
)


class ArgparseTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()

    def _parser(self):
        parser = argparse.ArgumentParser(prog="agentry.py")
        sub = parser.add_subparsers(dest="command")
        add_selection_args = cli.add_selection_args
        add_color_arg = cli.add_color_arg

        p_install = sub.add_parser("install")
        add_selection_args(p_install, writes=True)
        p_install.add_argument("--dry-run", action="store_true")
        p_install.add_argument("--force", action="store_true")
        p_install.add_argument("--yes", "-y", action="store_true")
        p_install.add_argument("--symlink", action="store_true")
        p_install.add_argument("--source", choices=("marketplace", "checkout"))

        p_status = sub.add_parser("status")
        add_selection_args(p_status, writes=False)

        p_uninstall = sub.add_parser("uninstall")
        add_selection_args(p_uninstall, writes=False)
        p_uninstall.add_argument("--dry-run", action="store_true")
        p_uninstall.add_argument("--force", action="store_true")
        p_uninstall.add_argument("--yes", "-y", action="store_true")
        p_uninstall.add_argument("--source", choices=("marketplace", "checkout"))

        p_inventory = sub.add_parser("inventory")
        p_inventory.add_argument("--plugin", action="append")
        p_inventory.add_argument("--component", action="append", choices=core.COMPONENT_CHOICES)
        p_inventory.add_argument("--details", action="store_true")
        p_inventory.add_argument("--paths", action="store_true")
        p_inventory.add_argument("--json", action="store_true")
        add_color_arg(p_inventory)

        p_gen = sub.add_parser("generate")
        p_gen.add_argument("target", nargs="?", choices=("claude", "trae", "all"), default="all")
        p_gen.add_argument("--check", action="store_true")
        add_color_arg(p_gen)

        p_validate = sub.add_parser("validate")
        add_color_arg(p_validate)

        return parser

    def test_generate_parses_target_and_check_flag(self):
        args = self._parser().parse_args(["generate", "claude", "--check"])
        self.assertEqual(args.command, "generate")
        self.assertEqual(args.target, "claude")
        self.assertTrue(args.check)

    def test_generate_default_target_is_all(self):
        args = self._parser().parse_args(["generate"])
        self.assertEqual(args.target, "all")

    def test_validate_parses(self):
        args = self._parser().parse_args(["validate"])
        self.assertEqual(args.command, "validate")

    def test_install_parses_tool_and_global(self):
        args = self._parser().parse_args(["install", "--tool", "trae", "--global"])
        self.assertEqual(args.tool, "trae")
        self.assertTrue(args.global_scope)

    def test_unknown_command_rejected(self):
        with self.assertRaises(SystemExit):
            self._parser().parse_args(["nope"])

    def test_component_accumulates(self):
        args = self._parser().parse_args(
            ["install", "--tool", "claude", "--component", "skills", "--component", "agents"]
        )
        self.assertEqual(sorted(args.component), ["agents", "skills"])

    def test_plugin_accumulates(self):
        args = self._parser().parse_args(["install", "--tool", "claude", "--plugin", "b", "--plugin", "a"])
        self.assertEqual(args.plugin, ["b", "a"])

    def test_component_all_parses(self):
        args = self._parser().parse_args(["install", "--tool", "claude", "--component", "all"])
        self.assertEqual(args.component, ["all"])

    def test_inventory_parses_filters_and_output_flags(self):
        args = self._parser().parse_args(
            [
                "inventory",
                "--plugin",
                "a",
                "--component",
                "skills",
                "--details",
                "--paths",
                "--json",
            ]
        )
        self.assertEqual(args.command, "inventory")
        self.assertEqual(args.plugin, ["a"])
        self.assertEqual(args.component, ["skills"])
        self.assertTrue(args.details)
        self.assertTrue(args.paths)
        self.assertTrue(args.json)


class MainTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        # main() creates its context from arguments, so drive it through the
        # public seam (repo_root=self.tmp) rather than patching the globals. The
        # fixture manifest keeps the default name (agentry.json), so manifest_name
        # stays at its default.
        self.repo = _FakeRepo(self.tmp)
        self.ctx = core.Context(repo_root=self.repo.root)
        terminal.init_colors(self.ctx, False)
        self.project = self.tmp / "project"
        self.project.mkdir()
        self._patcher = mock.patch("builtins.print")
        self.print_mock = self._patcher.start()
        self._orig_argv = sys.argv[:]

    def tearDown(self):
        sys.argv = self._orig_argv
        self._patcher.stop()
        terminal.init_colors(self.ctx, False)
        self._tmp.cleanup()

    def _main(self, *argv):
        """Drive main() against the fixture checkout via the public seam."""
        sys.argv = ["agentry.py", *argv]
        return cli.main(repo_root=self.tmp)

    def test_main_generate_all_runs_to_completion(self):
        self.assertEqual(self._main("generate"), 0)
        self.assertTrue((self.tmp / ".claude-plugin" / "marketplace.json").exists())

    def test_main_generate_check_detects_drift(self):
        # Run once to generate, then mutate a generated file, then run
        # --check and confirm the return code.
        self._main("generate")
        target = self.tmp / ".claude-plugin" / "marketplace.json"
        target.write_text("DRIFTED", encoding="utf-8")
        self.assertEqual(self._main("generate", "--check"), 1)

    def test_main_generate_check_ignores_plugin_readmes(self):
        self._main("generate")
        self.print_mock.reset_mock()
        self.assertEqual(self._main("generate", "--check"), 0)
        out = "\n".join(str(call.args[0]) for call in self.print_mock.call_args_list if call.args)
        self.assertIn("packaging is up to date", out)
        self.assertNotIn("Missing required plugin README files", out)

    def test_main_validate_requires_plugin_readmes(self):
        self._main("generate")
        self.print_mock.reset_mock()
        self.assertEqual(self._main("validate"), 1)
        out = "\n".join(str(call.args[0]) for call in self.print_mock.call_args_list if call.args)
        self.assertIn("Missing required plugin README files", out)
        self.assertIn("plugins/a/README.md", out)
        self.assertNotIn("Out of date (run", out)
        for plugin in self.repo.manifest_dict["plugins"]:
            readme = self.repo.plugins_dir / plugin["name"] / "README.md"
            readme.write_text(f"# {plugin['name']}\n", encoding="utf-8")
        self.print_mock.reset_mock()
        self.assertEqual(self._main("validate"), 0)
        out = "\n".join(str(call.args[0]) for call in self.print_mock.call_args_list if call.args)
        self.assertIn("Repository validation passed.", out)

    def test_main_install_and_uninstall_checkout_default_flow(self):
        self.assertEqual(
            self._main(
                "install",
                "--tool",
                "trae",
                "--plugin",
                "a",
                "--component",
                "rules",
                "--yes",
                "--defaults",
                "--project-dir",
                str(self.project),
                "--color",
                "never",
            ),
            0,
        )
        self.assertTrue((self.project / ".trae" / "rules" / "code-quality" / "a.md").exists())

        self.assertEqual(
            self._main(
                "uninstall",
                "--tool",
                "trae",
                "--plugin",
                "a",
                "--component",
                "rules",
                "--yes",
                "--defaults",
                "--project-dir",
                str(self.project),
                "--color",
                "never",
            ),
            0,
        )
        self.assertFalse((self.project / ".trae" / "rules" / "code-quality" / "a.md").exists())

    def test_main_status_does_not_write(self):
        self._main(
            "status",
            "--tool",
            "trae",
            "--defaults",
            "--project-dir",
            str(self.project),
            "--color",
            "never",
        )
        self.assertFalse((self.project / ".trae").exists())

    def test_main_unknown_command_exits_nonzero(self):
        with self.assertRaises(SystemExit) as cm:
            self._main("nope")
        self.assertNotEqual(cm.exception.code, 0)
        self.assertNotEqual(cm.exception.code, None)

    def test_main_no_subcommand_prints_help_and_returns_zero(self):
        # When no subcommand is given, main() prints help and returns 0
        # (rather than erroring out).
        self.assertEqual(self._main(), 0)
