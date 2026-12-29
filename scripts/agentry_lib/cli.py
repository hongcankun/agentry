"""Argument parsing and maintenance command dispatch."""

import argparse
from pathlib import Path

from . import checkout, core, inventory, packaging
from .core import Context


def add_color_arg(parser):
    parser.add_argument(
        "--color",
        nargs="?",
        const="always",
        choices=("auto", "always", "never"),
        default="auto",
        help="Colorize output: omitted is 'auto' (color only on a TTY); a bare --color means "
        "'always' (force color); --color never disables it. NO_COLOR is honored unless "
        "--color always is given.",
    )


def add_selection_args(parser, *, writes):
    """Add the tool/plugin/component/scope args shared by install/status/uninstall."""
    parser.add_argument(
        "--tool",
        choices=sorted(core.TOOL_TARGETS),
        help="Target AI coding tool. Optional when running interactively (you will be prompted); required otherwise.",
    )
    parser.add_argument(
        "--plugin",
        action="append",
        help="Plugin to act on (repeatable; default: all plugins).",
    )
    parser.add_argument(
        "--component",
        action="append",
        choices=core.COMPONENT_CHOICES,
        help="Component types to act on (repeatable; use 'all' for skills, agents, commands, "
        "and rules). Default: all components for checkout runs; rules only for marketplace "
        "runs, since skills, subagents, and commands are delivered by the plugin marketplace.",
    )
    parser.add_argument(
        "--global",
        dest="global_scope",
        action="store_true",
        help="Use the user/global dirs instead of the project dirs (default: project).",
    )
    parser.add_argument(
        "--project-dir",
        type=Path,
        default=Path.cwd(),
        help="Project root for project scope (default: current directory).",
    )
    parser.add_argument(
        "--defaults",
        action="store_true",
        help="Skip the interactive selection prompts (plugin/component"
        + ("/symlink" if writes else "")
        + ") and use their defaults. Flags you pass still override.",
    )
    add_color_arg(parser)


class _SubcommandHelpFormatter(argparse.HelpFormatter):
    """Drop the redundant metavar pseudo-line above the subcommand list."""

    def _format_action(self, action):
        parts = super()._format_action(action)
        if action.nargs == argparse.PARSER:
            parts = "\n".join(parts.split("\n")[1:])
        return parts


def main(
    argv=None,
    *,
    repo_root=None,
    manifest_name=core.DEFAULT_MANIFEST_NAME,
    prog=core.DEFAULT_PROG,
    brand=core.DEFAULT_BRAND,
):
    """Run a command with independent repository settings and terminal state.

    Keyword-only settings preserve the downstream wrapper interface. Every
    call starts fresh; argv defaults to sys.argv[1:].
    """
    ctx = Context(
        repo_root=core.DEFAULT_REPO_ROOT if repo_root is None else repo_root,
        manifest_name=manifest_name,
        prog=prog,
        brand=brand,
    )
    parser = argparse.ArgumentParser(
        prog=prog,
        description=f"{ctx.brand} maintenance CLI.",
        formatter_class=_SubcommandHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", title="commands", metavar="<command>")

    install_help = "Install selected plugins' components into a tool's directories."
    p_install = sub.add_parser("install", help=install_help, description=install_help)
    add_selection_args(p_install, writes=True)
    p_install.add_argument("--dry-run", action="store_true", help="Show what would be installed without writing.")
    p_install.add_argument("--force", action="store_true", help="Overwrite existing files at the destination.")
    p_install.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Assume yes: install missing and update stale items without prompting.",
    )
    p_install.add_argument(
        "--symlink",
        action="store_true",
        help="Symlink components back to this checkout instead of copying, so they track the "
        "source with no drift. The link target is relative. Not portable to Windows checkouts.",
    )
    p_install.add_argument(
        "--source",
        choices=("marketplace", "checkout"),
        default=None,
        help="Delivery channel for skills/subagents/commands (rules are copied either way). 'marketplace' "
        "orchestrates the tool CLI to add the marketplace and install plugins; it is user-scoped, "
        "so it forces --global and cannot be combined with --component. 'checkout' copies "
        "components from this checkout, touching no marketplace. Default: marketplace for a "
        "--global run with no --component, else checkout; passing --component selects checkout.",
    )
    p_install.set_defaults(func=checkout.cmd_install, status=False)

    status_help = "Report each item's install state without writing; exit 1 on drift."
    p_status = sub.add_parser("status", help=status_help, description=status_help)
    add_selection_args(p_status, writes=False)
    p_status.set_defaults(
        func=checkout.cmd_install,
        status=True,
        dry_run=False,
        force=False,
        yes=False,
        symlink=False,
        source=None,
    )

    uninstall_help = "Remove components this tool installed."
    p_uninstall = sub.add_parser("uninstall", help=uninstall_help, description=uninstall_help)
    add_selection_args(p_uninstall, writes=False)
    p_uninstall.add_argument("--dry-run", action="store_true", help="Show what would be removed without deleting.")
    p_uninstall.add_argument(
        "--force",
        action="store_true",
        help="Also remove drifted items (copied-stale/stale-link) that may not be ours.",
    )
    p_uninstall.add_argument(
        "--yes", "-y", action="store_true", help="Assume yes: remove owned items without prompting."
    )
    p_uninstall.add_argument(
        "--source",
        choices=("marketplace", "checkout"),
        default=None,
        help="Delivery channel to undo (rules are removed either way). 'marketplace' uninstalls "
        f"plugins via the tool CLI and removes the marketplace once no {ctx.brand} plugin remains; it "
        "is user-scoped, so it forces --global and cannot be combined with --component. 'checkout' "
        "removes only checkout-copied files. Default: marketplace for a --global run with no "
        "--component, else checkout; passing --component selects checkout.",
    )
    p_uninstall.set_defaults(func=checkout.cmd_uninstall, status=False, symlink=False)

    inventory_help = "Report manifest plugins, versions, and component membership."
    p_inventory = sub.add_parser("inventory", help=inventory_help, description=inventory_help)
    p_inventory.add_argument("--plugin", action="append", help="Plugin to report (repeatable; default: all plugins).")
    p_inventory.add_argument(
        "--component",
        action="append",
        choices=core.COMPONENT_CHOICES,
        help="Component types to report (repeatable; use 'all' for every component).",
    )
    p_inventory.add_argument("--details", action="store_true", help="Include component names below the summary table.")
    p_inventory.add_argument("--paths", action="store_true", help="Include canonical source paths.")
    p_inventory.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    add_color_arg(p_inventory)
    p_inventory.set_defaults(func=inventory.cmd_inventory)

    generate_help = f"Regenerate per-tool packaging from {core.manifest_label(ctx)}."
    p_generate = sub.add_parser("generate", help=generate_help, description=generate_help)
    p_generate.add_argument(
        "target",
        nargs="?",
        choices=("claude", "trae", "all"),
        default="all",
        metavar="<target>",
        help="Which packaging to generate: claude, trae, or all (default: all).",
    )
    p_generate.add_argument(
        "--check",
        action="store_true",
        help="Verify generated files are up to date without writing; exit 1 if not.",
    )
    add_color_arg(p_generate)
    p_generate.set_defaults(func=packaging.cmd_generate)

    validate_help = "Run repository consistency checks."
    p_validate = sub.add_parser("validate", help=validate_help, description=validate_help)
    add_color_arg(p_validate)
    p_validate.set_defaults(func=packaging.cmd_validate)

    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    return args.func(ctx, args)
