"""Tests for checkout maintenance behavior."""

import filecmp
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import (
    SAMPLE_MANIFEST_TWO,
    _FakeRepo,
    _make_namespace,
    checkout,
    core,
    marketplace,
    terminal,
)


class InstallPlanAndStateTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _mkfile(self, path: Path, content: str = "content"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def test_plan_copies_deduplicates_across_plugins(self):
        # plan_copies iterates over the plugin list but deduplicates by
        # (component, name) so a rule shared by two plugins yields one entry.
        plugins = [
            {"name": "a", "skills": ["one"], "rules": ["shared.md"]},
            {"name": "b", "rules": ["shared.md"], "agents": ["bot"]},
        ]
        plan = core.plan_copies(self.ctx, plugins, ("skills", "agents", "rules"))
        # Exactly one entry per unique (component, name) tuple.
        components_seen = {}
        for component, _src, rel in plan:
            components_seen.setdefault(component, []).append(rel)
        self.assertEqual(sorted(components_seen["skills"]), ["one"])
        self.assertEqual(sorted(components_seen["agents"]), ["bot.md"])
        self.assertEqual(sorted(components_seen["rules"]), ["shared.md"])

    def test_plan_copies_respects_components_filter(self):
        plugins = [
            {"name": "a", "skills": ["one"], "agents": ["bot"], "rules": ["r"]},
        ]
        plan = core.plan_copies(self.ctx, plugins, ("rules",))
        components = {component for component, _src, _rel in plan}
        self.assertEqual(components, {"rules"})

    def test_classify_state_missing_when_absent(self):
        src = self.tmp / "source.md"
        dest = self.tmp / "dest.md"
        self._mkfile(src, "hi")
        self.assertEqual(checkout.classify_state(src, dest), "missing")

    def test_classify_state_copied_current_when_identical_file(self):
        src = self.tmp / "source.md"
        dest = self.tmp / "dest.md"
        self._mkfile(src, "hi")
        self._mkfile(dest, "hi")
        self.assertEqual(checkout.classify_state(src, dest), "copied-current")

    def test_classify_state_copied_stale_when_file_differs(self):
        src = self.tmp / "source.md"
        dest = self.tmp / "dest.md"
        self._mkfile(src, "hi")
        self._mkfile(dest, "bye")
        self.assertEqual(checkout.classify_state(src, dest), "copied-stale")

    def test_classify_state_linked_when_symlink_points_at_src(self):
        src = self.tmp / "source.md"
        dest = self.tmp / "dest.md"
        self._mkfile(src, "hi")
        dest.symlink_to(src)
        self.assertEqual(checkout.classify_state(src, dest), "linked")

    def test_classify_state_stale_link_when_symlink_points_elsewhere(self):
        src = self.tmp / "source.md"
        other = self.tmp / "other.md"
        dest = self.tmp / "dest.md"
        self._mkfile(src, "hi")
        self._mkfile(other, "other")
        dest.symlink_to(other)
        self.assertEqual(checkout.classify_state(src, dest), "stale-link")

    def test_classify_state_stale_when_dir_vs_file(self):
        src_dir = self.tmp / "src"
        src_dir.mkdir()
        self._mkfile(src_dir / "a.txt", "a")
        dest = self.tmp / "dest"
        self._mkfile(dest, "stale file where a dir should be")
        self.assertEqual(checkout.classify_state(src_dir, dest), "copied-stale")

    def test_classify_state_copied_current_on_equal_dirs(self):
        src_dir = self.tmp / "src"
        dest_dir = self.tmp / "dest"
        src_dir.mkdir()
        dest_dir.mkdir()
        self._mkfile(src_dir / "a.txt", "a")
        self._mkfile(src_dir / "sub" / "b.txt", "b")
        self._mkfile(dest_dir / "a.txt", "a")
        self._mkfile(dest_dir / "sub" / "b.txt", "b")
        self.assertEqual(checkout.classify_state(src_dir, dest_dir), "copied-current")

    def test_classify_state_copied_stale_on_unequal_dirs(self):
        src_dir = self.tmp / "src"
        dest_dir = self.tmp / "dest"
        src_dir.mkdir()
        dest_dir.mkdir()
        self._mkfile(src_dir / "a.txt", "a")
        self._mkfile(dest_dir / "a.txt", "different")
        self.assertEqual(checkout.classify_state(src_dir, dest_dir), "copied-stale")

    def test_dirs_equal_false_when_destination_has_extra_file(self):
        src_dir = self.tmp / "src"
        dest_dir = self.tmp / "dest"
        src_dir.mkdir()
        dest_dir.mkdir()
        self._mkfile(src_dir / "a.txt", "a")
        self._mkfile(dest_dir / "a.txt", "a")
        self._mkfile(dest_dir / "extra.txt", "extra")
        self.assertFalse(checkout.dirs_equal(src_dir, dest_dir))

    def test_action_verbs_and_action_state_set(self):
        for state in ("missing", "copied-stale", "stale-link"):
            self.assertTrue(checkout.needs_action(state))
        for state in ("linked", "copied-current"):
            self.assertFalse(checkout.needs_action(state))
        self.assertEqual(checkout.action_verb("missing"), "install")
        self.assertEqual(checkout.action_verb("copied-stale"), "update")

    def test_validate_path_fragment_rejects_parent_traversal(self):
        with self.assertRaises(SystemExit):
            core.validate_path_fragment("../outside", "rule path", allow_nested=True)

    def test_validate_path_fragment_rejects_empty_and_non_string(self):
        for value in ("", None):
            with self.subTest(value=value):
                with self.assertRaises(SystemExit):
                    core.validate_path_fragment(value, "rule path", allow_nested=True)

    def test_validate_path_fragment_rejects_nested_component_name(self):
        with self.assertRaises(SystemExit):
            core.validate_path_fragment("nested/skill", "skill name", allow_nested=False)

    def test_confined_path_rejects_escaped_destination(self):
        with self.assertRaises(SystemExit):
            core.confined_path(self.tmp / "base", "../outside", "destination")

    def test_confined_leaf_path_rejects_escaped_parent_symlink(self):
        base = self.tmp / "base"
        outside = self.tmp / "outside"
        base.mkdir()
        outside.mkdir()
        (base / "link-dir").symlink_to(outside)
        with self.assertRaises(SystemExit):
            core.confined_leaf_path(base, "link-dir/dest.md", "destination")

    def test_confined_leaf_path_preserves_leaf_symlink(self):
        base = self.tmp / "base"
        outside = self.tmp / "outside.md"
        link = base / "link.md"
        base.mkdir()
        self._mkfile(outside, "outside")
        link.symlink_to(outside)
        self.assertEqual(
            core.confined_leaf_path(base, "link.md", "destination"),
            link,
        )

    def test_install_one_copy_round_trip(self):
        src = self.tmp / "source.md"
        dest = self.tmp / "nested" / "dest.md"
        self._mkfile(src, "body")
        result = checkout.install_one(src, dest, dry_run=False, force=False, symlink=False, quiet=True)
        self.assertEqual(result, "installed")
        self.assertTrue(filecmp.cmp(src, dest, shallow=False))

    def test_install_one_symlink_round_trip(self):
        src = self.tmp / "source.md"
        dest = self.tmp / "link.md"
        self._mkfile(src, "body")
        checkout.install_one(src, dest, dry_run=False, force=False, symlink=True, quiet=True)
        self.assertTrue(dest.is_symlink())
        # The link resolves back to src.
        self.assertEqual(dest.resolve(), src.resolve())

    def test_install_one_skips_existing_without_force(self):
        src = self.tmp / "source.md"
        dest = self.tmp / "dest.md"
        self._mkfile(src, "new")
        self._mkfile(dest, "old")
        result = checkout.install_one(src, dest, dry_run=False, force=False, symlink=False, quiet=True)
        self.assertEqual(result, "skipped")
        self.assertEqual(dest.read_text(encoding="utf-8"), "old")

    def test_install_one_skips_identical_path_without_force(self):
        src = self.tmp / "source.md"
        self._mkfile(src, "body")
        result = checkout.install_one(src, src, dry_run=False, force=False, symlink=False, quiet=True)
        self.assertEqual(result, "skipped")
        self.assertEqual(src.read_text(encoding="utf-8"), "body")

    def test_install_one_overwrites_with_force(self):
        src = self.tmp / "source.md"
        dest = self.tmp / "dest.md"
        self._mkfile(src, "new")
        self._mkfile(dest, "old")
        result = checkout.install_one(src, dest, dry_run=False, force=True, symlink=False, quiet=True)
        self.assertEqual(result, "installed")
        self.assertEqual(dest.read_text(encoding="utf-8"), "new")

    def test_install_one_dry_run_writes_nothing(self):
        src = self.tmp / "source.md"
        dest = self.tmp / "dest.md"
        self._mkfile(src, "body")
        result = checkout.install_one(src, dest, dry_run=True, force=False, symlink=False, quiet=True)
        self.assertEqual(result, "installed")
        self.assertFalse(dest.exists())

    def test_install_one_force_replaces_directory_with_file(self):
        src = self.tmp / "source.md"
        dest = self.tmp / "dest"
        self._mkfile(src, "new")
        dest.mkdir()
        self._mkfile(dest / "old.txt", "old")
        result = checkout.install_one(src, dest, dry_run=False, force=True, symlink=False, quiet=True)
        self.assertEqual(result, "installed")
        self.assertTrue(dest.is_file())
        self.assertEqual(dest.read_text(encoding="utf-8"), "new")

    def test_remove_one_deletes_file(self):
        dest = self.tmp / "dest.md"
        self._mkfile(dest, "body")
        checkout.remove_one(dest, dry_run=False)
        self.assertFalse(dest.exists())

    def test_remove_one_deletes_directory(self):
        dest = self.tmp / "dest"
        self._mkfile(dest / "nested" / "body.md", "body")
        checkout.remove_one(dest, dry_run=False)
        self.assertFalse(dest.exists())

    def test_remove_one_deletes_symlink(self):
        target = self.tmp / "target.md"
        link = self.tmp / "link.md"
        self._mkfile(target, "body")
        link.symlink_to(target)
        checkout.remove_one(link, dry_run=False)
        self.assertFalse(link.exists())
        # The target of the link is untouched.
        self.assertTrue(target.exists())

    def test_remove_one_dry_run_is_a_noop(self):
        dest = self.tmp / "dest.md"
        self._mkfile(dest, "body")
        checkout.remove_one(dest, dry_run=True)
        self.assertTrue(dest.exists())


class DeliveryChannelTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()
        terminal.init_colors(self.ctx, False)

    def tearDown(self):
        terminal.init_colors(self.ctx, False)

    def test_resolve_marketplace_explicit_source(self):
        ns = _make_namespace(source="marketplace")
        self.assertTrue(checkout.resolve_marketplace(ns))
        self.assertTrue(ns.global_scope)

        ns = _make_namespace(source="checkout")
        self.assertFalse(checkout.resolve_marketplace(ns))

    def test_resolve_marketplace_default_global_is_marketplace(self):
        ns = _make_namespace(global_scope=True)
        self.assertTrue(checkout.resolve_marketplace(ns))

    def test_resolve_marketplace_default_project_is_checkout(self):
        ns = _make_namespace(global_scope=False)
        self.assertFalse(checkout.resolve_marketplace(ns))

    def test_resolve_marketplace_component_forces_checkout(self):
        # --component always selects checkout, regardless of --global.
        ns = _make_namespace(global_scope=True, component=["rules"])
        self.assertFalse(checkout.resolve_marketplace(ns))

    def test_resolve_marketplace_rejects_marketplace_plus_component(self):
        for component in ("skills", "agents", "commands", "rules"):
            ns = _make_namespace(source="marketplace", component=[component])
            with self.assertRaises(SystemExit):
                checkout.resolve_marketplace(ns)

    def test_resolve_marketplace_rejects_marketplace_plus_component_all(self):
        ns = _make_namespace(source="marketplace", component=["all"])
        with self.assertRaises(SystemExit):
            checkout.resolve_marketplace(ns)

    def test_resolve_selection_default_project_checkout_components(self):
        ns = _make_namespace()
        with mock.patch.object(checkout, "sys") as fake_sys:
            fake_sys.stdin.isatty.return_value = False
            fake_sys.stdout.isatty.return_value = False
            fake_sys.exit = sys.exit
            components = checkout.resolve_selection(self.ctx, ns, [{"name": "a"}], marketplace=False)
        self.assertEqual(components, set(core.COMPONENTS))

    def test_resolve_selection_default_global_checkout_components(self):
        ns = _make_namespace(global_scope=True, source="checkout")
        with mock.patch.object(checkout, "sys") as fake_sys:
            fake_sys.stdin.isatty.return_value = False
            fake_sys.stdout.isatty.return_value = False
            fake_sys.exit = sys.exit
            components = checkout.resolve_selection(self.ctx, ns, [{"name": "a"}], marketplace=False)
        self.assertEqual(components, set(core.COMPONENTS))

    def test_resolve_selection_default_marketplace_components(self):
        ns = _make_namespace(global_scope=True)
        with mock.patch.object(checkout, "sys") as fake_sys:
            fake_sys.stdin.isatty.return_value = False
            fake_sys.stdout.isatty.return_value = False
            fake_sys.exit = sys.exit
            components = checkout.resolve_selection(self.ctx, ns, [{"name": "a"}], marketplace=True)
        self.assertEqual(components, {"rules"})

    def test_resolve_selection_explicit_tool_required_when_non_interactive(self):
        ns = _make_namespace(tool=None)
        with mock.patch.object(checkout, "sys") as fake_sys:
            fake_sys.stdin.isatty.return_value = False
            fake_sys.stdout.isatty.return_value = False
            fake_sys.exit = lambda *a, **kw: (_ for _ in ()).throw(SystemExit())
            with self.assertRaises(SystemExit):
                checkout.resolve_selection(self.ctx, ns, [{"name": "a"}], marketplace=False)

    def test_resolve_selection_honors_explicit_component(self):
        ns = _make_namespace(component=["skills", "commands", "rules"])
        with mock.patch.object(checkout, "sys") as fake_sys:
            fake_sys.stdin.isatty.return_value = False
            fake_sys.stdout.isatty.return_value = False
            components = checkout.resolve_selection(self.ctx, ns, [{"name": "a"}], marketplace=False)
        self.assertEqual(components, {"skills", "commands", "rules"})

    def test_resolve_selection_expands_component_all(self):
        ns = _make_namespace(component=["all"])
        with mock.patch.object(checkout, "sys") as fake_sys:
            fake_sys.stdin.isatty.return_value = False
            fake_sys.stdout.isatty.return_value = False
            components = checkout.resolve_selection(self.ctx, ns, [{"name": "a"}], marketplace=False)
        self.assertEqual(components, set(core.COMPONENTS))

    def test_resolve_selection_component_all_dedupes_explicit_components(self):
        ns = _make_namespace(component=["all", "rules"])
        with mock.patch.object(checkout, "sys") as fake_sys:
            fake_sys.stdin.isatty.return_value = False
            fake_sys.stdout.isatty.return_value = False
            components = checkout.resolve_selection(self.ctx, ns, [{"name": "a"}], marketplace=False)
        self.assertEqual(components, set(core.COMPONENTS))

    def test_resolve_selection_interactive_prompts_for_tool_plugin_component_and_symlink(self):
        ns = _make_namespace(tool=None, defaults=False)
        choices = iter(["trae", ["a", "b"], ["rules"]])

        with (
            mock.patch.object(sys.stdin, "isatty", return_value=True),
            mock.patch.object(sys.stdout, "isatty", return_value=True),
            mock.patch.object(terminal, "confirm", side_effect=[False, True]),
            mock.patch.object(terminal, "choose", side_effect=lambda *a, **kw: next(choices)),
        ):
            components = checkout.resolve_selection(self.ctx, ns, [{"name": "a"}, {"name": "b"}], marketplace=False)

        self.assertEqual(ns.tool, "trae")
        self.assertEqual(ns.plugin, ["a", "b"])
        self.assertTrue(ns.symlink)
        self.assertEqual(components, {"rules"})

    def test_resolve_selection_interactive_plugin_prompt_is_multi_select(self):
        ns = _make_namespace(tool="trae", defaults=False)
        choices = iter([["a", "b"], ["rules"]])

        with (
            mock.patch.object(sys.stdin, "isatty", return_value=True),
            mock.patch.object(sys.stdout, "isatty", return_value=True),
            mock.patch.object(terminal, "confirm", side_effect=[False, True]),
            mock.patch.object(terminal, "choose", side_effect=lambda *a, **kw: next(choices)) as choose,
        ):
            components = checkout.resolve_selection(self.ctx, ns, [{"name": "a"}, {"name": "b"}], marketplace=False)

        self.assertEqual(ns.plugin, ["a", "b"])
        self.assertEqual(components, {"rules"})
        self.assertEqual(choose.call_args_list[0].args[1], "Which plugins?")
        self.assertTrue(choose.call_args_list[0].kwargs["multi"])

    def test_resolve_selection_interactive_plugin_all_keeps_default(self):
        ns = _make_namespace(tool="trae", defaults=False)
        choices = iter([["all"], ["rules"]])

        with (
            mock.patch.object(sys.stdin, "isatty", return_value=True),
            mock.patch.object(sys.stdout, "isatty", return_value=True),
            mock.patch.object(terminal, "confirm", side_effect=[False, True]),
            mock.patch.object(terminal, "choose", side_effect=lambda *a, **kw: next(choices)),
        ):
            components = checkout.resolve_selection(self.ctx, ns, [{"name": "a"}, {"name": "b"}], marketplace=False)

        self.assertIsNone(ns.plugin)
        self.assertEqual(components, {"rules"})


class InstallUninstallTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = _FakeRepo(Path(self._tmp.name))
        self.ctx = core.Context(repo_root=self.repo.root)
        terminal.init_colors(self.ctx, False)
        # Always run from an empty project dir so tests don't collide.
        self.project = self.tmp / "project"
        self.project.mkdir()
        # Patch stdout to avoid noise.
        self._patcher = mock.patch("builtins.print")
        self.print_mock = self._patcher.start()

    def tearDown(self):
        self._patcher.stop()
        terminal.init_colors(self.ctx, False)
        self._tmp.cleanup()

    def test_cmd_install_checkout_copies_rules(self):
        args = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            yes=True,
            dry_run=False,
        )
        checkout.cmd_install(self.ctx, args)
        # The "rules" target for trae is `.trae/rules` relative to the project.
        rule_a = self.project / ".trae" / "rules" / "code-quality" / "a.md"
        self.assertTrue(rule_a.exists(), f"expected {rule_a}")
        shared = self.project / ".trae" / "rules" / "shared.md"
        self.assertTrue(shared.exists())
        # Skills/agents are not copied because components=["rules"].
        skill_dir = self.project / ".trae" / "skills"
        self.assertFalse(skill_dir.exists())
        command_dir = self.project / ".trae" / "commands"
        self.assertFalse(command_dir.exists())

    def test_cmd_install_project_checkout_defaults_to_all_components(self):
        args = _make_namespace(
            tool="trae",
            plugin="a",
            project_dir=self.project,
            yes=True,
            dry_run=False,
        )
        checkout.cmd_install(self.ctx, args)
        expected = [
            self.project / ".trae" / "skills" / "skill-one" / "SKILL.md",
            self.project / ".trae" / "agents" / "agent-one.md",
            self.project / ".trae" / "commands" / "command-one.md",
            self.project / ".trae" / "rules" / "code-quality" / "a.md",
            self.project / ".trae" / "rules" / "shared.md",
        ]
        for path in expected:
            self.assertTrue(path.exists(), f"expected {path}")

    def test_cmd_install_checkout_copies_commands(self):
        args = _make_namespace(
            tool="trae",
            plugin="a",
            component=["commands"],
            project_dir=self.project,
            yes=True,
            dry_run=False,
        )
        checkout.cmd_install(self.ctx, args)
        command = self.project / ".trae" / "commands" / "command-one.md"
        self.assertTrue(command.exists(), f"expected {command}")
        self.assertEqual(command.read_text(encoding="utf-8"), "# command-one\n")

    def test_cmd_install_checkout_skips_identical_rerun(self):
        args = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            yes=True,
            dry_run=False,
        )
        # Run twice; second run is a no-op for writing.
        mtime_before = None
        checkout.cmd_install(self.ctx, args)
        target = self.project / ".trae" / "rules" / "code-quality" / "a.md"
        mtime_before = target.stat().st_mtime_ns
        checkout.cmd_install(self.ctx, args)
        self.assertEqual(target.stat().st_mtime_ns, mtime_before)

    def test_cmd_install_symlink_mode(self):
        args = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            yes=True,
            symlink=True,
            dry_run=False,
        )
        checkout.cmd_install(self.ctx, args)
        link = self.project / ".trae" / "rules" / "code-quality" / "a.md"
        self.assertTrue(link.is_symlink())
        # The resolved link must point at the canonical rule.
        canonical = self.repo.rules_dir / "code-quality" / "a.md"
        self.assertEqual(link.resolve(), canonical.resolve())

    def test_cmd_install_handles_existing_symlinked_rule(self):
        args = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            yes=True,
            symlink=True,
            dry_run=False,
        )
        checkout.cmd_install(self.ctx, args)
        args.dry_run = True
        checkout.cmd_install(self.ctx, args)
        link = self.project / ".trae" / "rules" / "code-quality" / "a.md"
        self.assertTrue(link.is_symlink())

    def test_cmd_install_dry_run_writes_nothing(self):
        args = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            yes=True,
            dry_run=True,
        )
        checkout.cmd_install(self.ctx, args)
        self.assertFalse((self.project / ".trae").exists())

    def test_cmd_install_rejects_traversing_rule_path(self):
        manifest = {
            **SAMPLE_MANIFEST_TWO,
            "plugins": [
                {
                    "name": "a",
                    "description": "plugin a",
                    "rules": ["../outside.md"],
                }
            ],
        }
        self.repo.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        args = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            yes=True,
            dry_run=False,
        )
        with self.assertRaises(SystemExit):
            checkout.cmd_install(self.ctx, args)
        self.assertFalse((self.project / ".trae").exists())
        self.assertFalse((self.project / "outside.md").exists())

    def test_cmd_install_rejects_missing_source_file(self):
        (self.repo.rules_dir / "code-quality" / "a.md").unlink()
        args = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            yes=True,
            dry_run=False,
        )
        with self.assertRaises(SystemExit):
            checkout.cmd_install(self.ctx, args)
        self.assertFalse((self.project / ".trae").exists())

    def test_cmd_uninstall_removes_components(self):
        args_install = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            yes=True,
            dry_run=False,
        )
        checkout.cmd_install(self.ctx, args_install)
        target = self.project / ".trae" / "rules" / "code-quality" / "a.md"
        self.assertTrue(target.exists())

        args_uninstall = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            yes=True,
            dry_run=False,
        )
        checkout.cmd_uninstall(self.ctx, args_uninstall)
        self.assertFalse(target.exists())

    def test_cmd_uninstall_refuses_to_remove_drifted_files_without_force(self):
        # Install, then modify the destination so it's no longer linked/current.
        args = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            yes=True,
            dry_run=False,
        )
        checkout.cmd_install(self.ctx, args)
        target = self.project / ".trae" / "rules" / "code-quality" / "a.md"
        target.write_text("DRIFTED", encoding="utf-8")
        checkout.cmd_uninstall(self.ctx, args)
        # Without --force, drifted files should be kept in place.
        self.assertTrue(target.exists())

        args_force = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            yes=True,
            force=True,
            dry_run=False,
        )
        checkout.cmd_uninstall(self.ctx, args_force)
        self.assertFalse(target.exists())

    def test_cmd_status_reports_without_writing(self):
        # On a fresh project dir every component is "missing", so status
        # reports drift and exits with 1 (per agentry.py's spec: exit 1
        # on drift). Most importantly, no files are written.
        args = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            status=True,
        )
        rv = checkout.cmd_install(self.ctx, args)
        self.assertFalse((self.project / ".trae").exists())
        self.assertEqual(rv, 1)

    def test_cmd_status_prints_marketplace_refresh_hint_after_summary(self):
        args = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            status=True,
        )

        def fake_run(binary, cmd_args, dry_run, capture=False):
            if "marketplace" in cmd_args:
                return True, "✓ test-agentry\n", ""
            return True, "", ""

        with (
            mock.patch.object(marketplace, "run_tool_command", side_effect=fake_run),
            mock.patch.object(marketplace, "resolve_tool_binary", return_value="/bin/fake"),
        ):
            checkout.cmd_install(self.ctx, args)
        lines = [terminal._strip_color(str(c.args[0])) for c in self.print_mock.call_args_list if c.args]
        summary_index = next(i for i, line in enumerate(lines) if "Summary:" in line)
        hint_index = next(i for i, line in enumerate(lines) if "Hint: refresh with" in line)
        self.assertGreater(hint_index, summary_index)
        self.assertIn("traecli plugin marketplace upgrade test-agentry", lines[hint_index])

    def test_cmd_install_marketplace_aborts_when_binary_missing_and_not_dry_run(self):
        args = _make_namespace(
            tool="trae",
            plugin="a",
            source="marketplace",
            project_dir=self.project,
            yes=True,
            dry_run=False,
        )
        with mock.patch.object(marketplace, "resolve_tool_binary", return_value=None):
            with self.assertRaises(SystemExit):
                checkout.cmd_install(self.ctx, args)

    def test_cmd_install_marketplace_dry_run_does_not_require_binary(self):
        # On --dry-run the installer tolerates a missing binary so the user
        # can preview a workflow that isn't set up yet.
        args = _make_namespace(
            tool="trae",
            plugin="a",
            source="marketplace",
            project_dir=self.project,
            yes=True,
            dry_run=True,
        )
        with mock.patch.object(marketplace, "resolve_tool_binary", return_value=None):
            rv = checkout.cmd_install(self.ctx, args)
        # No SystemExit raised; any clean return is acceptable.
        self.assertIn(rv, (0, None))

    def test_cmd_install_without_yes_skips_existing_in_non_interactive(self):
        # Install once with --yes, then run again without --yes and without
        # --force. The existing files must be left untouched (skipped), not
        # overwritten.
        args_first = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            yes=True,
            dry_run=False,
        )
        checkout.cmd_install(self.ctx, args_first)
        target = self.project / ".trae" / "rules" / "code-quality" / "a.md"
        self.assertTrue(target.exists())
        mtime_before = target.stat().st_mtime_ns

        args_second = _make_namespace(
            tool="trae",
            plugin="a",
            component=["rules"],
            project_dir=self.project,
            yes=False,
            dry_run=False,
        )
        checkout.cmd_install(self.ctx, args_second)
        self.assertEqual(target.stat().st_mtime_ns, mtime_before)

    def test_cmd_install_marketplace_happy_path_captures_output(self):
        """End-to-end marketplace install must pass capture=True to every run_tool_command call."""
        args = _make_namespace(
            tool="trae",
            plugin="a",
            source="marketplace",
            project_dir=self.project,
            yes=True,
            dry_run=True,
        )
        call_log = []

        def fake_run(binary, cmd_args, dry_run, capture=False):
            call_log.append((list(cmd_args), capture))
            return True, "", ""

        def fake_resolve(tool):
            return "/bin/fake"

        def fake_query_markets(binary):
            return True, set()  # marketplace not present

        def fake_query_installed(binary):
            return True, {}

        # Patch home to a temp dir so even if dry_run didn't prevent writes,
        # we wouldn't touch the real user home.
        fake_home = self.tmp / "fakehome"
        fake_home.mkdir()
        with (
            mock.patch.object(Path, "home", return_value=fake_home),
            mock.patch.object(marketplace, "run_tool_command", side_effect=fake_run),
            mock.patch.object(marketplace, "resolve_tool_binary", side_effect=fake_resolve),
            mock.patch.object(marketplace, "query_marketplaces", side_effect=fake_query_markets),
            mock.patch.object(marketplace, "query_installed_plugins", side_effect=fake_query_installed),
        ):
            rv = checkout.cmd_install(self.ctx, args)

        self.assertEqual(rv, 0)
        # Verify every run_tool_command call used capture=True
        for cmd_args, capture in call_log:
            self.assertTrue(capture, f"capture=True missing for {' '.join(cmd_args)}")
