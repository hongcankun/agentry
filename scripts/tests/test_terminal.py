"""Tests for terminal maintenance behavior."""

import os
import shutil
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from helpers import (
    _FakeRepo,
    _make_namespace,
    checkout,
    core,
    marketplace,
    terminal,
)


class ColorTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()

    def test_init_colors_disabled_leaves_ansi_empty(self):
        terminal.init_colors(self.ctx, False)
        self.assertEqual(terminal.colorize(self.ctx, "hello", "green"), "hello")

    def test_disabling_colors_clears_previous_color_and_emoji_state(self):
        terminal.init_colors(self.ctx, True)
        terminal.init_colors(self.ctx, False)
        self.assertEqual(terminal.colorize(self.ctx, "hello", "green"), "hello")
        self.assertEqual(terminal.indent(self.ctx), "  ")

    def test_color_state_is_independent_between_contexts(self):
        terminal.init_colors(self.ctx, True)
        other = core.Context()
        self.assertEqual(terminal.colorize(other, "hello", "green"), "hello")
        self.assertIn("\033[32m", terminal.colorize(self.ctx, "hello", "green"))

    def test_init_colors_enabled_populates_ansi(self):
        terminal.init_colors(self.ctx, True)
        self.assertIn("\033[32m", terminal.colorize(self.ctx, "x", "green"))

    def test_strip_color_removes_ansi(self):
        terminal.init_colors(self.ctx, True)
        colored = terminal.colorize(self.ctx, "row", "green")
        self.assertNotEqual(colored, "row")
        self.assertEqual(terminal._strip_color(colored), "row")

    def test_prompt_rows_counts_wrapped_rows(self):
        with mock.patch.object(shutil, "get_terminal_size", return_value=os.terminal_size((10, 24))):
            self.assertEqual(terminal.prompt_rows("short"), 1)
            self.assertEqual(terminal.prompt_rows("0123456789x"), 2)
            self.assertEqual(terminal.prompt_rows("one\n0123456789x"), 3)

    def test_indent_depends_on_emoji_flag(self):
        terminal.init_colors(self.ctx, False)
        no_emoji = terminal.indent(self.ctx)
        terminal.init_colors(self.ctx, True)
        with_emoji = terminal.indent(self.ctx)
        self.assertEqual(len(no_emoji), 2)
        self.assertEqual(len(with_emoji), 3)

    def test_resolve_colors_never_is_false(self):
        self.assertFalse(terminal.resolve_colors(self.ctx, "never"))

    def test_resolve_colors_always_is_true(self):
        self.assertTrue(terminal.resolve_colors(self.ctx, "always"))


class PromptTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()
        terminal.init_colors(self.ctx, False)

    def tearDown(self):
        terminal.init_colors(self.ctx, False)

    @contextmanager
    def _redirect_tty(self, isatty=True):
        stdin = mock.MagicMock(isatty=lambda: isatty)
        stdout = mock.MagicMock(isatty=lambda: isatty)
        with mock.patch.object(sys, "stdin", stdin), mock.patch.object(sys, "stdout", stdout):
            yield {"stdin": stdin, "stdout": stdout}

    def test_confirm_default_true_accepts_empty(self):
        with self._redirect_tty(isatty=False), mock.patch("builtins.input", return_value=""):
            self.assertTrue(terminal.confirm(self.ctx, "ok?", default=True))

    def test_confirm_default_false_accepts_empty(self):
        with self._redirect_tty(isatty=False), mock.patch("builtins.input", return_value=""):
            self.assertFalse(terminal.confirm(self.ctx, "ok?", default=False))

    def test_confirm_yes_and_no(self):
        with self._redirect_tty(isatty=False), mock.patch("builtins.input", return_value="y"):
            self.assertTrue(terminal.confirm(self.ctx, "ok?", default=False))
        with self._redirect_tty(isatty=False), mock.patch("builtins.input", return_value="N"):
            self.assertFalse(terminal.confirm(self.ctx, "ok?", default=True))

    def test_confirm_flushes_tty_erase(self):
        with self._redirect_tty(isatty=True) as streams, mock.patch("builtins.input", return_value=""):
            self.assertTrue(terminal.confirm(self.ctx, "ok?", default=True))
        streams["stdout"].write.assert_called_with("\033[1F\033[J")
        streams["stdout"].flush.assert_called_once()

    def test_confirm_erases_wrapped_prompt_rows(self):
        with (
            self._redirect_tty(isatty=True) as streams,
            mock.patch("builtins.input", return_value=""),
            mock.patch.object(shutil, "get_terminal_size", return_value=os.terminal_size((20, 24))),
        ):
            self.assertTrue(
                terminal.confirm(
                    self.ctx,
                    "Use defaults (plugin: all · components: agents, commands, rules, skills · mode: copy)?",
                    default=True,
                )
            )
        rows = int(streams["stdout"].write.call_args.args[0].removeprefix("\033[").split("F", 1)[0])
        self.assertGreater(rows, 1)
        streams["stdout"].flush.assert_called_once()

    def test_confirm_action_maps_all_variants(self):
        for user_input, expected in [
            ("", "yes"),
            ("y", "yes"),
            ("yes", "yes"),
            ("n", "no"),
            ("no", "no"),
            ("a", "all"),
            ("all", "all"),
            ("q", "none"),
            ("none", "none"),
        ]:
            with self._redirect_tty(isatty=False), mock.patch("builtins.input", return_value=user_input):
                self.assertEqual(terminal.confirm_action(self.ctx, "?"), expected)

    def test_confirm_action_rejects_invalid_until_valid(self):
        inputs = iter(["maybe", "never", "y"])
        with self._redirect_tty(isatty=False), mock.patch("builtins.input", lambda *a, **kw: next(inputs)):
            self.assertEqual(terminal.confirm_action(self.ctx, "?"), "yes")

    def test_confirm_action_flushes_tty_erase(self):
        with self._redirect_tty(isatty=True) as streams, mock.patch("builtins.input", return_value="a"):
            self.assertEqual(terminal.confirm_action(self.ctx, "?"), "all")
        streams["stdout"].write.assert_called_with("\033[1F\033[J")
        streams["stdout"].flush.assert_called_once()

    def test_choose_picks_by_index(self):
        with self._redirect_tty(isatty=False), mock.patch("builtins.input", return_value="2"):
            self.assertEqual(terminal.choose(self.ctx, "?", ["a", "b", "c"]), "b")

    def test_choose_picks_by_name(self):
        with self._redirect_tty(isatty=False), mock.patch("builtins.input", return_value="b"):
            self.assertEqual(terminal.choose(self.ctx, "?", ["a", "b", "c"]), "b")

    def test_choose_rejects_invalid_until_valid(self):
        inputs = iter(["99", "b"])
        with self._redirect_tty(isatty=False), mock.patch("builtins.input", lambda *a, **kw: next(inputs)):
            self.assertEqual(terminal.choose(self.ctx, "?", ["a", "b", "c"]), "b")

    def test_choose_default_when_empty(self):
        with self._redirect_tty(isatty=False), mock.patch("builtins.input", return_value=""):
            self.assertEqual(terminal.choose(self.ctx, "?", ["a", "b", "c"], default="b"), "b")

    def test_choose_flushes_tty_erase(self):
        with self._redirect_tty(isatty=True) as streams, mock.patch("builtins.input", return_value="2"):
            self.assertEqual(terminal.choose(self.ctx, "?", ["a", "b", "c"]), "b")
        streams["stdout"].write.assert_called_with("\033[5F\033[J")
        streams["stdout"].flush.assert_called_once()

    def test_choose_multi_parses_comma_and_space(self):
        with self._redirect_tty(isatty=False), mock.patch("builtins.input", return_value="1, 3"):
            self.assertEqual(terminal.choose(self.ctx, "?", ["a", "b", "c"], multi=True), ["a", "c"])
        with self._redirect_tty(isatty=False), mock.patch("builtins.input", return_value="b c"):
            self.assertEqual(terminal.choose(self.ctx, "?", ["a", "b", "c"], multi=True), ["b", "c"])

    def test_choose_multi_rejects_invalid_until_valid(self):
        inputs = iter(["zero", "99", "1"])
        with self._redirect_tty(isatty=False), mock.patch("builtins.input", lambda *a, **kw: next(inputs)):
            self.assertEqual(terminal.choose(self.ctx, "?", ["a", "b"], multi=True), ["a"])

    def test_orchestrate_confirm_short_circuits_on_yes_force_dry_run(self):
        for flag in ("yes", "force", "dry_run"):
            ns = _make_namespace(**{flag: True})
            self.assertTrue(marketplace.orchestrate_confirm(self.ctx, "?", ns, interactive=True))

    def test_orchestrate_confirm_respects_bulk_all(self):
        ns = _make_namespace()
        bulk = {"value": True}
        self.assertTrue(marketplace.orchestrate_confirm(self.ctx, "?", ns, interactive=True, bulk=bulk))
        bulk = {"value": False}
        self.assertFalse(marketplace.orchestrate_confirm(self.ctx, "?", ns, interactive=True, bulk=bulk))

    def test_orchestrate_confirm_non_interactive_without_short_circuit_is_false(self):
        ns = _make_namespace()
        self.assertFalse(marketplace.orchestrate_confirm(self.ctx, "?", ns, interactive=False))

    def test_orchestrate_confirm_interactive_uses_confirm_action_for_all(self):
        ns = _make_namespace()
        with self._redirect_tty(isatty=False), mock.patch("builtins.input", return_value="a"):
            bulk = {"value": None}
            self.assertTrue(marketplace.orchestrate_confirm(self.ctx, "?", ns, interactive=True, bulk=bulk))
            # Subsequent calls short-circuit using the stored bulk value.
            self.assertTrue(marketplace.orchestrate_confirm(self.ctx, "?", ns, interactive=True, bulk=bulk))


class ReportRenderingTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = _FakeRepo(Path(self._tmp.name))
        self.ctx = core.Context(repo_root=self.repo.root)
        terminal.init_colors(self.ctx, False)

    def tearDown(self):
        terminal.init_colors(self.ctx, False)
        self._tmp.cleanup()

    def test_report_line_has_state_and_rel(self):
        line = terminal.report_line(self.ctx, "missing", "rules/x.md", 10)
        self.assertIn("missing", terminal._strip_color(line))
        self.assertIn("x.md", terminal._strip_color(line))

    def test_report_line_stale_includes_note(self):
        # "copied-stale" is the internal state; the rendered tag is "stale"
        # with a "differs from source" note appended.
        line = terminal.report_line(self.ctx, "copied-stale", "skills/a", 10)
        self.assertIn("differs from source", terminal._strip_color(line))

    def test_report_line_stale_link_includes_note(self):
        line = terminal.report_line(self.ctx, "stale-link", "rules/a.md", 10)
        self.assertIn("points elsewhere", terminal._strip_color(line))

    def test_plugin_row_pads_tag_and_includes_note(self):
        line = terminal.plugin_row(self.ctx, "installed", "p", width=10, note="marketplace")
        content = terminal._strip_color(line)
        # The leading indentation is stripped, so the first word is the tag.
        self.assertEqual(content.strip().split(" ")[0], "installed")
        self.assertIn("p", content)
        self.assertIn("marketplace", content)

    def test_plugin_row_default_width_fits_longest_tag(self):
        # Default width accommodates the longest declared state-phase tag
        # ("unknown" / "missing" / "installed" / …), so a short tag like
        # "added" is padded to at least the longest tag's width.
        line = terminal.plugin_row(self.ctx, "added", "p")
        # The tag column is delimited from the name by a single space. We
        # reconstruct the tag column by taking everything before " p".
        content = terminal._strip_color(line).strip()
        tag_col = content.split(" p", 1)[0]
        # "unknown" is the longest tag in the default list — 7 chars.
        self.assertGreaterEqual(len(tag_col), 7)

    def test_marketplace_refresh_hint_uses_native_cli_commands(self):
        self.assertEqual(
            marketplace.marketplace_refresh_hint("claude", "agentry"),
            "claude plugin marketplace update agentry",
        )
        self.assertEqual(
            marketplace.marketplace_refresh_hint("trae", "agentry"),
            "traecli plugin marketplace upgrade agentry",
        )

    def test_marketplace_refresh_hint_unknown_tool_is_none(self):
        self.assertIsNone(marketplace.marketplace_refresh_hint("unknown", "agentry"))

    def test_marketplace_refresh_hint_line_only_when_marketplace_present(self):
        args = _make_namespace(tool="trae")
        manifest = {"name": "test-agentry"}
        self.assertIsNone(marketplace.marketplace_refresh_hint_line(self.ctx, args, manifest, None))
        self.assertIsNone(
            marketplace.marketplace_refresh_hint_line(self.ctx, args, manifest, {"mkt_ok": False, "markets": set()})
        )
        self.assertIsNone(
            marketplace.marketplace_refresh_hint_line(self.ctx, args, manifest, {"mkt_ok": True, "markets": set()})
        )
        line = marketplace.marketplace_refresh_hint_line(
            self.ctx, args, manifest, {"mkt_ok": True, "markets": {"test-agentry"}}
        )
        self.assertIn("traecli plugin marketplace upgrade test-agentry", line)

    def test_print_grouped_report_writes_all_states(self):
        # Fabricate a plan; we only care about print() output.
        plan = [
            ("rules", None, None, "rules/a.md", "missing"),
            ("skills", None, None, "skills/a", "copied-current"),
            ("agents", None, None, "agents/a.md", "copied-stale"),
            ("commands", None, None, "commands/a.md", "copied-current"),
            ("rules", None, None, "rules/b.md", "linked"),
            ("rules", None, None, "rules/c.md", "stale-link"),
        ]
        with mock.patch("builtins.print") as pr:
            terminal.print_grouped_report(self.ctx, plan, 10)
            joined = "\n".join(str(c.args[0]) if c.args else "" for c in pr.call_args_list)
        for token in ("missing", "synced", "stale", "rules", "skills", "agents", "commands"):
            self.assertIn(token, joined)

    def test_print_header_returns_plan_and_label_width(self):
        args = _make_namespace(
            tool="trae", plugin="a", component=["rules"], project_dir=Path(self._tmp.name), dry_run=True
        )
        plan, lw = checkout.print_header(self.ctx, args, Path(self._tmp.name), {"rules"}, "install")
        self.assertIsInstance(lw, int)
        self.assertGreater(lw, 0)
        # Plugin "a" declares rule code-quality/a.md, so the plan must include it.
        rels = [str(rel) for _, _, _, rel, _ in plan]
        self.assertTrue(any("a.md" in r for r in rels))
