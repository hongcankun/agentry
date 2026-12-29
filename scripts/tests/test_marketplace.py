"""Tests for marketplace maintenance behavior."""

import io
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from helpers import (
    TOY_PLUGIN_LIST,
    _FakeRepo,
    _make_namespace,
    core,
    marketplace,
    terminal,
)


class MarketplaceSourceTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()

    def test_https_repo_url_strips_host_and_git_suffix(self):
        manifest = {"repository": "https://github.com/example/agentry.git"}
        self.assertEqual(marketplace.derive_marketplace_source(self.ctx, manifest), "example/agentry")

    def test_https_repo_url_without_dot_git(self):
        manifest = {"repository": "https://github.com/example/agentry/"}
        self.assertEqual(marketplace.derive_marketplace_source(self.ctx, manifest), "example/agentry")

    def test_owner_and_name_used_when_repository_has_no_github_host(self):
        # Non-github-host URLs (e.g. internal Git, self-hosted) cannot be
        # parsed for owner/repo — fall back to the manifest's own fields.
        manifest = {"repository": "https://git.corp.invalid/team/agentry", "owner": "example", "name": "agentry"}
        self.assertEqual(marketplace.derive_marketplace_source(self.ctx, manifest), "example/agentry")

    def test_falls_back_to_owner_slash_name(self):
        manifest = {"owner": "example", "name": "agentry"}
        self.assertEqual(marketplace.derive_marketplace_source(self.ctx, manifest), "example/agentry")

    def test_missing_both_aborts(self):
        manifest = {"name": "agentry"}  # no repository, no owner
        with self.assertRaises(SystemExit):
            marketplace.derive_marketplace_source(self.ctx, manifest)

    def test_missing_both_error_names_active_manifest(self):
        # The abort message must name the active manifest filename (via
        # manifest_label()), so a downstream catalog's error points at its own
        # manifest rather than the hardcoded agentry.json.
        manifest = {"name": "x"}  # no repository, no owner
        with mock.patch.object(self.ctx, "manifest_name", "downstream.json"):
            with self.assertRaises(SystemExit) as cm:
                marketplace.derive_marketplace_source(self.ctx, manifest)
        self.assertIn("downstream.json", str(cm.exception))
        self.assertNotIn("agentry.json", str(cm.exception))

    def test_plugin_ref_and_name_helpers(self):
        manifest = {
            "name": "agentry",
            "plugins": [{"name": "a"}, {"name": "b"}],
        }
        self.assertEqual(marketplace.marketplace_name(manifest), "agentry")
        self.assertEqual(marketplace.plugin_ref("code-review", "agentry"), "code-review@agentry")
        self.assertEqual(marketplace.agentry_plugin_names(manifest), {"a", "b"})


class ParsePluginListTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()

    def test_parse_installed_plugins_groups_by_origin(self):
        result = marketplace.parse_installed_plugins(TOY_PLUGIN_LIST)
        self.assertEqual(result["code-review@agentry"], "marketplace")
        self.assertEqual(result["spellcheck@internal"], "local")
        # A plugin with no ``From`` line is skipped (caller treats it as
        # "not installed" for the purposes of origin-based decisions).
        self.assertNotIn("other-thing", result)

    def test_parse_installed_plugins_unknown_origin_defaults_to_marketplace(self):
        text = "✓ code-review@agentry\n    From registry: agentry\n"
        result = marketplace.parse_installed_plugins(text)
        self.assertEqual(result["code-review@agentry"], "marketplace")

    def test_parse_installed_plugins_empty(self):
        self.assertEqual(marketplace.parse_installed_plugins(""), {})
        self.assertEqual(marketplace.parse_installed_plugins("\n\n  \n"), {})

    def test_parse_list_names_extracts_top_level_glyph_lines(self):
        text = "✓ agentry\n✗ other\n  detail line\n"
        self.assertEqual(marketplace.parse_marketplaces(text), {"agentry", "other"})

    def test_parse_list_names_ignores_indented_detail(self):
        text = "✓ agentry\n  from github.com/foo/bar\n✗ second\n"
        names = marketplace.parse_marketplaces(text)
        self.assertEqual(names, {"agentry", "second"})

    def test_build_install_args_differ_per_tool(self):
        # trae gets --yes when asked; claude gets --scope user.
        self.assertEqual(
            marketplace.build_install_args("trae", "code@agentry", True),
            ["plugin", "install", "code@agentry", "--yes"],
        )
        self.assertEqual(
            marketplace.build_install_args("trae", "code@agentry", False),
            ["plugin", "install", "code@agentry"],
        )
        self.assertEqual(
            marketplace.build_install_args("claude", "code@agentry", True),
            ["plugin", "install", "code@agentry", "--scope", "user"],
        )

    def test_removal_confirm_flags_only_for_claude(self):
        self.assertEqual(marketplace.removal_confirm_flags("claude"), ["--yes"])
        self.assertEqual(marketplace.removal_confirm_flags("trae"), [])


class RunToolCommandTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()

    def test_dry_run_is_noop_without_side_effects(self):
        ok, out, err = marketplace.run_tool_command(
            "/bin/definitely-not-a-real-binary", ["anything"], dry_run=True, capture=True
        )
        self.assertTrue(ok)
        self.assertEqual(out, "")
        self.assertEqual(err, "")

    def test_missing_binary_returns_ok_false_without_raising(self):
        # Passing a binary that does not exist must not blow up; the CLI
        # surface contract is "return ok=False with a diagnostic in stderr".
        binary = str(Path(__file__).with_name("definitely-not-real"))
        ok, out, err = marketplace.run_tool_command(binary, ["list"], dry_run=False, capture=True)
        self.assertFalse(ok)
        self.assertEqual(out, "")
        self.assertTrue(err)  # non-empty diagnostic string

    def test_capture_true_passes_capture_output_to_subprocess(self):
        with mock.patch.object(
            subprocess, "run", return_value=mock.MagicMock(returncode=0, stdout="out", stderr="err")
        ) as sr:
            ok, out, err = marketplace.run_tool_command("/bin/echo", ["hi"], dry_run=False, capture=True)
        sr.assert_called_once()
        self.assertTrue(sr.call_args.kwargs.get("capture_output"))
        self.assertTrue(ok)
        self.assertEqual(out, "out")
        self.assertEqual(err, "err")

    def test_capture_false_does_not_pass_capture_output(self):
        with mock.patch.object(
            subprocess, "run", return_value=mock.MagicMock(returncode=0, stdout=None, stderr=None)
        ) as sr:
            ok, out, err = marketplace.run_tool_command("/bin/echo", ["hi"], dry_run=False, capture=False)
        sr.assert_called_once()
        self.assertFalse(sr.call_args.kwargs.get("capture_output", False))
        self.assertTrue(ok)
        self.assertEqual(out, "")
        self.assertEqual(err, "")


class PluginOrchestrationTests(unittest.TestCase):
    """Mock the tool-CLI gateway and drive report_plugin_state / act_on_*."""

    def setUp(self):
        self.ctx = core.Context()
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = _FakeRepo(Path(self._tmp.name))
        self.ctx = core.Context(repo_root=self.repo.root)
        terminal.init_colors(self.ctx, False)

    def tearDown(self):
        terminal.init_colors(self.ctx, False)
        self._tmp.cleanup()

    def _run_patch(self, stdout_by_cmd):
        def fake_subprocess(argv, *args, **kwargs):
            key = " ".join(argv[1:])
            out, code = stdout_by_cmd.get(key, ("", 0))
            m = mock.MagicMock()
            m.returncode = code
            m.stdout = out
            m.stderr = ""
            return m

        return mock.patch.object(subprocess, "run", side_effect=fake_subprocess)

    def test_query_marketplaces_parses_list(self):
        out = "✓ test-agentry\n✓ other\n"
        with mock.patch.object(marketplace, "run_tool_command", return_value=(True, out, "")):
            ok, names = marketplace.query_marketplaces("/bin/fake")
        self.assertTrue(ok)
        self.assertEqual(names, {"test-agentry", "other"})

    def test_query_installed_plugins_parses_name_and_origin(self):
        out = "✓ a\n    From marketplace: test-agentry\n✓ c\n    From local: /tmp/c\n"
        with mock.patch.object(marketplace, "run_tool_command", return_value=(True, out, "")):
            ok, installed = marketplace.query_installed_plugins("/bin/fake")
        self.assertTrue(ok)
        self.assertEqual(installed["a"], "marketplace")
        self.assertEqual(installed["c"], "local")

    def test_resolve_tool_binary_uses_shutil_which(self):
        # Not found -> None
        with mock.patch.object(shutil, "which", return_value=None):
            self.assertIsNone(marketplace.resolve_tool_binary("trae"))
        # Found -> returns the resolved path
        with mock.patch.object(shutil, "which", return_value="/usr/bin/traecli"):
            self.assertEqual(marketplace.resolve_tool_binary("trae"), "/usr/bin/traecli")

    def test_report_plugin_state_returns_snapshot_when_binary_missing(self):
        args = _make_namespace(tool="trae")
        manifest = self.repo.manifest_dict
        plugins = manifest["plugins"]
        with mock.patch.object(marketplace, "resolve_tool_binary", return_value=None), mock.patch("builtins.print"):
            snap = marketplace.report_plugin_state(self.ctx, args, manifest, plugins)
        self.assertIsNone(snap["binary"])
        self.assertEqual(snap["markets"], set())
        self.assertEqual(snap["installed"], {})
        self.assertFalse(snap["mkt_ok"])
        self.assertFalse(snap["list_ok"])

    def test_report_plugin_state_populates_markets_and_installed(self):
        args = _make_namespace(tool="trae")
        manifest = self.repo.manifest_dict
        plugins = manifest["plugins"]

        def fake_run(binary, cmd_args, dry_run, capture=False):
            if "marketplace" in cmd_args:
                return True, "✓ test-agentry\n", ""
            return True, "✓ a\n    From marketplace: test-agentry\n", ""

        with (
            mock.patch.object(marketplace, "run_tool_command", side_effect=fake_run),
            mock.patch.object(marketplace, "resolve_tool_binary", return_value="/bin/fake"),
            mock.patch("builtins.print"),
        ):
            snap = marketplace.report_plugin_state(self.ctx, args, manifest, plugins)
        self.assertIn("test-agentry", snap["markets"])
        self.assertIn("a", snap["installed"])

    def test_report_plugin_state_marks_query_failures_unknown(self):
        args = _make_namespace(tool="trae")
        manifest = self.repo.manifest_dict

        def fake_run(binary, cmd_args, dry_run, capture=False):
            return False, "", "failed"

        with (
            mock.patch.object(marketplace, "run_tool_command", side_effect=fake_run),
            mock.patch.object(marketplace, "resolve_tool_binary", return_value="/bin/fake"),
            mock.patch("builtins.print") as pr,
        ):
            snap = marketplace.report_plugin_state(self.ctx, args, manifest, manifest["plugins"])

        self.assertFalse(snap["mkt_ok"])
        self.assertFalse(snap["list_ok"])
        text = "\n".join(terminal._strip_color(str(c.args[0])) for c in pr.call_args_list if c.args)
        self.assertIn("query failed", text)

    def test_act_on_plugins_install_happy_path_yes(self):
        args = _make_namespace(tool="trae", yes=True, dry_run=False)
        manifest = self.repo.manifest_dict
        plugins = [plugins for plugins in manifest["plugins"] if plugins["name"] == "a"]
        snapshot = {
            "binary": "/bin/fake",
            "markets": {"test-agentry"},
            "installed": {},
            "mkt_ok": True,
            "list_ok": True,
        }
        call_log = []

        def fake_run(binary, cmd_args, dry_run, capture=False):
            call_log.append(cmd_args)
            return True, "", ""

        with mock.patch.object(marketplace, "run_tool_command", side_effect=fake_run):
            unresolved, rows = marketplace.act_on_plugins_install(
                self.ctx, args, manifest, plugins, interactive=False, action_width=15, state=snapshot
            )
        self.assertEqual(unresolved, 0)
        text = "\n".join(terminal._strip_color(r) for r in rows)
        self.assertIn("installed", text)
        # The marketplace is already present, so only plugin install commands
        # are expected — no "marketplace add".
        self.assertTrue(any("install" in " ".join(cmd) for cmd in call_log))

    def test_act_on_plugins_install_missing_marketplace_adds_it(self):
        args = _make_namespace(tool="trae", yes=True, dry_run=False)
        manifest = {
            "name": "test-agentry",
            "owner": "tester",
            "repository": "https://example.invalid/t/test-agentry.git",
            "plugins": [{"name": "a"}],
        }
        snapshot = {
            "binary": "/bin/fake",
            "markets": set(),  # marketplace not added yet
            "installed": {},
            "mkt_ok": True,
            "list_ok": True,
        }
        commands = []

        def fake_run(binary, cmd_args, dry_run, capture=False):
            commands.append(list(cmd_args))
            # Simulate the tool committing the marketplace: after a
            # successful "marketplace add", the marketplace is present.
            if cmd_args[:3] == ["plugin", "marketplace", "add"]:
                snapshot["markets"].add(manifest["name"])
            return True, "", ""

        with mock.patch.object(marketplace, "run_tool_command", side_effect=fake_run):
            unresolved, rows = marketplace.act_on_plugins_install(
                self.ctx, args, manifest, manifest["plugins"], interactive=False, action_width=15, state=snapshot
            )
        self.assertEqual(unresolved, 0)
        joined = " ".join(" ".join(c) for c in commands)
        self.assertIn("marketplace add", joined)
        self.assertIn("plugin install", joined)

    def test_act_on_plugins_install_adds_marketplace_and_installs_plugins_without_snapshot_mutation(self):
        """Plugins install after marketplace add even when the pre-action snapshot is not mutated.

        This guards against a regression where ``ready`` was never set to ``True``
        after a successful marketplace add, so the ``mkt not in present`` check
        (against the unchanged pre-action snapshot) caused all plugins to be
        skipped with "marketplace not ready".
        """
        args = _make_namespace(tool="trae", yes=True, dry_run=False)
        manifest = {
            "name": "test-agentry",
            "owner": "tester",
            "repository": "https://example.invalid/t/test-agentry.git",
            "plugins": [{"name": "a"}],
        }
        snapshot = {
            "binary": "/bin/fake",
            "markets": set(),  # marketplace not added yet
            "installed": {},
            "mkt_ok": True,
            "list_ok": True,
        }
        commands = []

        def fake_run(binary, cmd_args, dry_run, capture=False):
            commands.append(list(cmd_args))
            # Deliberately do NOT mutate snapshot["markets"] — the real CLI
            # updates its own state, but our pre-action snapshot is frozen.
            # The fix must track readiness via the ``ready`` flag, not by
            # relying on the snapshot being mutated.
            return True, "", ""

        with mock.patch.object(marketplace, "run_tool_command", side_effect=fake_run):
            unresolved, rows = marketplace.act_on_plugins_install(
                self.ctx, args, manifest, manifest["plugins"], interactive=False, action_width=15, state=snapshot
            )
        self.assertEqual(unresolved, 0)
        joined = " ".join(" ".join(c) for c in commands)
        self.assertIn("marketplace add", joined)
        self.assertIn("plugin install", joined)
        text = "\n".join(terminal._strip_color(r) for r in rows)
        self.assertNotIn("marketplace not ready", text)

    def test_act_on_plugins_install_declined_marketplace_skips_plugins(self):
        args = _make_namespace(tool="trae", yes=False, dry_run=False)
        manifest = self.repo.manifest_dict
        snapshot = {
            "binary": "/bin/fake",
            "markets": set(),
            "installed": {},
            "mkt_ok": True,
            "list_ok": True,
        }
        with (
            mock.patch.object(marketplace, "orchestrate_confirm", return_value=False),
            mock.patch.object(marketplace, "run_tool_command") as run,
        ):
            unresolved, rows = marketplace.act_on_plugins_install(
                self.ctx, args, manifest, manifest["plugins"], interactive=False, action_width=15, state=snapshot
            )
        run.assert_not_called()
        self.assertEqual(unresolved, 1 + len(manifest["plugins"]))
        text = "\n".join(terminal._strip_color(r) for r in rows)
        self.assertIn("declined", text)
        self.assertIn("marketplace not ready", text)

    def test_act_on_plugins_install_failed_command_increments_unresolved(self):
        args = _make_namespace(tool="trae", yes=True, dry_run=False)
        manifest = self.repo.manifest_dict
        plugins = [p for p in manifest["plugins"] if p["name"] == "a"]
        snapshot = {
            "binary": "/bin/fake",
            "markets": {"test-agentry"},
            "installed": {},
            "mkt_ok": True,
            "list_ok": True,
        }

        def fake_run(binary, cmd_args, dry_run, capture=False):
            return False, "", "nope"

        with mock.patch.object(marketplace, "run_tool_command", side_effect=fake_run):
            unresolved, rows = marketplace.act_on_plugins_install(
                self.ctx, args, manifest, plugins, interactive=False, action_width=15, state=snapshot
            )
        self.assertGreater(unresolved, 0)
        text = "\n".join(terminal._strip_color(r) for r in rows)
        self.assertIn("failed", text)

    def test_act_on_plugins_install_skips_already_installed_without_force(self):
        args = _make_namespace(tool="trae", yes=True, dry_run=False)
        manifest = self.repo.manifest_dict
        snapshot = {
            "binary": "/bin/fake",
            "markets": {"test-agentry"},
            "installed": {"a": "marketplace"},
            "mkt_ok": True,
            "list_ok": True,
        }
        with mock.patch.object(marketplace, "run_tool_command") as run:
            unresolved, rows = marketplace.act_on_plugins_install(
                self.ctx, args, manifest, [manifest["plugins"][0]], interactive=False, action_width=15, state=snapshot
            )
        run.assert_not_called()
        self.assertEqual(unresolved, 0)
        self.assertEqual(rows, [])

    def test_act_on_plugins_uninstall_skips_absent_and_removes_present(self):
        args = _make_namespace(tool="trae", yes=True, dry_run=False)
        manifest = self.repo.manifest_dict
        plugins = manifest["plugins"]
        snapshot = {
            "binary": "/bin/fake",
            "markets": {"test-agentry"},
            "installed": {"a": "marketplace"},  # only "a" installed
            "mkt_ok": True,
            "list_ok": True,
        }
        calls = []

        def fake_run(binary, cmd_args, dry_run, capture=False):
            calls.append(list(cmd_args))
            return True, "", ""

        with mock.patch.object(marketplace, "run_tool_command", side_effect=fake_run):
            unresolved, rows = marketplace.act_on_plugins_uninstall(
                self.ctx, args, manifest, plugins, interactive=False, action_width=15, state=snapshot
            )
        self.assertEqual(unresolved, 0)
        text = "\n".join(terminal._strip_color(r) for r in rows)
        # plugin "a" is removed; plugin "b" was absent so no row.
        self.assertIn("removed", text)
        self.assertIn("a", text)
        # Plugin b is still absent (no remove command issued for it), but the
        # marketplace should remain because plugin "a" wasn't the last one —
        # wait: both plugins declared and only "a" was installed, so after
        # removal, no Agentry plugins remain. Marketplace should be removed.
        joined = " ".join(" ".join(c) for c in calls)
        self.assertIn("marketplace remove", joined)

    def test_act_on_plugins_uninstall_keeps_marketplace_when_other_agentry_plugins_remain(self):
        args = _make_namespace(tool="trae", yes=True, dry_run=False)
        manifest = self.repo.manifest_dict
        # Remove plugin "a" only; "b" is still installed -> marketplace stays.
        plugins = [p for p in manifest["plugins"] if p["name"] == "a"]
        snapshot = {
            "binary": "/bin/fake",
            "markets": {"test-agentry"},
            "installed": {"a": "marketplace", "b": "marketplace"},
            "mkt_ok": True,
            "list_ok": True,
        }
        calls = []

        def fake_run(binary, cmd_args, dry_run, capture=False):
            calls.append(list(cmd_args))
            return True, "", ""

        with mock.patch.object(marketplace, "run_tool_command", side_effect=fake_run):
            unresolved, rows = marketplace.act_on_plugins_uninstall(
                self.ctx, args, manifest, plugins, interactive=False, action_width=15, state=snapshot
            )
        self.assertEqual(unresolved, 0)
        joined = " ".join(" ".join(c) for c in calls)
        self.assertNotIn("marketplace remove", joined)
        text = "\n".join(terminal._strip_color(r) for r in rows)
        self.assertIn("kept", text)
        self.assertIn("marketplace", text)

    def test_act_on_plugins_uninstall_declined_plugin_keeps_marketplace(self):
        args = _make_namespace(tool="trae", yes=False, dry_run=False)
        manifest = self.repo.manifest_dict
        plugins = [manifest["plugins"][0]]
        snapshot = {
            "binary": "/bin/fake",
            "markets": {"test-agentry"},
            "installed": {"a": "marketplace"},
            "mkt_ok": True,
            "list_ok": True,
        }
        with (
            mock.patch.object(marketplace, "orchestrate_confirm", return_value=False),
            mock.patch.object(marketplace, "run_tool_command") as run,
        ):
            unresolved, rows = marketplace.act_on_plugins_uninstall(
                self.ctx, args, manifest, plugins, interactive=False, action_width=15, state=snapshot
            )
        run.assert_not_called()
        self.assertEqual(unresolved, 1)
        text = "\n".join(terminal._strip_color(r) for r in rows)
        self.assertIn("declined", text)
        self.assertIn("Agentry plugin(s) still installed", text)

    def test_act_on_plugins_uninstall_remaining_note_honors_brand(self):
        # The "<brand> plugin(s) still installed" note must read the active
        # brand, so a downstream catalog's removal report names its own catalog.
        args = _make_namespace(tool="trae", yes=False, dry_run=False)
        manifest = self.repo.manifest_dict
        plugins = [manifest["plugins"][0]]
        snapshot = {
            "binary": "/bin/fake",
            "markets": {"test-agentry"},
            "installed": {"a": "marketplace"},
            "mkt_ok": True,
            "list_ok": True,
        }
        with (
            mock.patch.object(self.ctx, "brand", "Downstream"),
            mock.patch.object(marketplace, "orchestrate_confirm", return_value=False),
            mock.patch.object(marketplace, "run_tool_command"),
        ):
            _, rows = marketplace.act_on_plugins_uninstall(
                self.ctx, args, manifest, plugins, interactive=False, action_width=15, state=snapshot
            )
        text = "\n".join(terminal._strip_color(r) for r in rows)
        self.assertIn("Downstream plugin(s) still installed", text)
        self.assertNotIn("Agentry plugin(s) still installed", text)

    def test_act_on_plugins_uninstall_failed_plugin_keeps_marketplace(self):
        args = _make_namespace(tool="trae", yes=True, dry_run=False)
        manifest = self.repo.manifest_dict
        plugins = [manifest["plugins"][0]]
        snapshot = {
            "binary": "/bin/fake",
            "markets": {"test-agentry"},
            "installed": {"a": "marketplace"},
            "mkt_ok": True,
            "list_ok": True,
        }

        def fake_run(binary, cmd_args, dry_run, capture=False):
            return False, "", "boom"

        with mock.patch.object(marketplace, "run_tool_command", side_effect=fake_run):
            unresolved, rows = marketplace.act_on_plugins_uninstall(
                self.ctx, args, manifest, plugins, interactive=False, action_width=15, state=snapshot
            )
        self.assertEqual(unresolved, 1)
        text = "\n".join(terminal._strip_color(r) for r in rows)
        self.assertIn("failed", text)
        self.assertIn("boom", text)
        self.assertIn("Agentry plugin(s) still installed", text)

    def test_act_on_plugins_uninstall_keeps_marketplace_when_remaining_unknown(self):
        args = _make_namespace(tool="trae", yes=True, dry_run=False)
        manifest = self.repo.manifest_dict
        snapshot = {
            "binary": "/bin/fake",
            "markets": {"test-agentry"},
            "installed": {"a": "marketplace"},
            "mkt_ok": True,
            "list_ok": False,
        }

        with mock.patch.object(marketplace, "run_tool_command", return_value=(True, "", "")):
            unresolved, rows = marketplace.act_on_plugins_uninstall(
                self.ctx, args, manifest, [manifest["plugins"][0]], interactive=False, action_width=15, state=snapshot
            )
        self.assertEqual(unresolved, 1)
        text = "\n".join(terminal._strip_color(r) for r in rows)
        self.assertIn("could not verify remaining plugins", text)

    def test_act_on_plugins_install_passes_capture_true(self):
        """Marketplace add and plugin install must both capture tool output."""
        args = _make_namespace(tool="trae", yes=True, dry_run=False)
        manifest = {
            "name": "test-agentry",
            "owner": "tester",
            "repository": "https://example.invalid/t/test-agentry.git",
            "plugins": [{"name": "a"}],
        }
        snapshot = {
            "binary": "/bin/fake",
            "markets": set(),  # marketplace not present, so add runs
            "installed": {},
            "mkt_ok": True,
            "list_ok": True,
        }
        with mock.patch.object(marketplace, "run_tool_command", return_value=(True, "", "")) as run:
            marketplace.act_on_plugins_install(
                self.ctx, args, manifest, manifest["plugins"], interactive=False, action_width=15, state=snapshot
            )
        calls = run.call_args_list
        self.assertEqual(len(calls), 2)
        # First call: marketplace add — must have capture=True
        self.assertTrue(calls[0].kwargs.get("capture"), f"capture=True missing for {' '.join(calls[0].args[1])}")
        # Second call: plugin install — must also have capture=True
        self.assertTrue(calls[1].kwargs.get("capture"), f"capture=True missing for {' '.join(calls[1].args[1])}")

    def test_act_on_plugins_uninstall_passes_capture_true(self):
        """Plugin uninstall and marketplace remove must both capture tool output."""
        args = _make_namespace(tool="trae", yes=True, dry_run=False)
        manifest = self.repo.manifest_dict
        snapshot = {
            "binary": "/bin/fake",
            "markets": {"test-agentry"},
            "installed": {"a": "marketplace"},
            "mkt_ok": True,
            "list_ok": True,
        }
        with mock.patch.object(marketplace, "run_tool_command", return_value=(True, "", "")) as run:
            marketplace.act_on_plugins_uninstall(
                self.ctx, args, manifest, [manifest["plugins"][0]], interactive=False, action_width=15, state=snapshot
            )
        calls = run.call_args_list
        self.assertEqual(len(calls), 2)
        # First call: plugin uninstall — must have capture=True
        self.assertTrue(calls[0].kwargs.get("capture"), f"capture=True missing for {' '.join(calls[0].args[1])}")
        # Second call: marketplace remove — must have capture=True
        self.assertTrue(calls[1].kwargs.get("capture"), f"capture=True missing for {' '.join(calls[1].args[1])}")

    def test_act_on_plugins_install_suppresses_tool_stdout(self):
        """Tool CLI stdout must not bleed into Agentry's printed output."""
        args = _make_namespace(tool="trae", yes=True, dry_run=False)
        manifest = self.repo.manifest_dict
        plugins = [p for p in manifest["plugins"] if p["name"] == "a"]
        snapshot = {
            "binary": "/bin/fake",
            "markets": {"test-agentry"},
            "installed": {},
            "mkt_ok": True,
            "list_ok": True,
        }

        def fake_run(binary, cmd_args, dry_run, capture=False):
            # Simulate a noisy tool that prints to stdout when not captured
            if not capture:
                print("TOOL NOISE: installing plugin")
            return True, "tool stdout line", "tool stderr line"

        buf = io.StringIO()
        with mock.patch.object(marketplace, "run_tool_command", side_effect=fake_run), redirect_stdout(buf):
            unresolved, rows = marketplace.act_on_plugins_install(
                self.ctx, args, manifest, plugins, interactive=False, action_width=15, state=snapshot
            )
        output = buf.getvalue()
        self.assertNotIn("TOOL NOISE", output)
        self.assertNotIn("tool stdout line", output)
        # Agentry's own structured rows should still be present when printed
        for row in rows:
            print(terminal._strip_color(row), file=buf)
        self.assertIn("installed", buf.getvalue())
