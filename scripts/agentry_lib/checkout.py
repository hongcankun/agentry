"""Checkout installation, removal, and read-only status orchestration."""

import filecmp
import os
import shutil
import sys
from pathlib import Path

from . import core, terminal
from . import marketplace as marketplace_api
from .core import Context


def dirs_equal(a, b):
    """Recursively compare two directory trees by content (skills are dirs)."""
    # ignore=[] overrides filecmp.DEFAULT_IGNORES (which hides .git, CVS, etc.)
    # so packaged dotfiles inside a skill are compared and cannot mask drift.
    cmp = filecmp.dircmp(a, b, ignore=[], hide=[os.curdir, os.pardir])
    if cmp.left_only or cmp.right_only or cmp.funny_files:
        return False
    # shallow=False forces content comparison, not just stat (size/mtime).
    _, mismatch, errors = filecmp.cmpfiles(a, b, cmp.common_files, shallow=False)
    if mismatch or errors:
        return False
    return all(dirs_equal(Path(a) / sub, Path(b) / sub) for sub in cmp.common_dirs)


def classify_state(src, dest):
    """Classify an installed dest against its canonical src.

    Returns one of: 'missing', 'linked', 'copied-current', 'copied-stale',
    'stale-link'. Symlinks are checked before exists() because a broken link
    reports exists()==False and would otherwise look 'missing'.
    """
    if dest.is_symlink():
        target = (dest.parent / os.readlink(dest)).resolve()
        return "linked" if target == src.resolve() else "stale-link"
    if not dest.exists():
        return "missing"
    if src.is_dir() != dest.is_dir():
        return "copied-stale"
    if src.is_dir():
        return "copied-current" if dirs_equal(src, dest) else "copied-stale"
    return "copied-current" if filecmp.cmp(src, dest, shallow=False) else "copied-stale"


def needs_action(state):
    return state in core.ACTION_STATES


def action_verb(state):
    return "install" if state == "missing" else "update"


def install_one(src, dest, dry_run, force, symlink, quiet=False):
    """Copy or symlink src to dest. Returns 'installed' or 'skipped'."""
    # Safety: never let dest operations touch the source itself (e.g. when dest
    # is an existing symlink pointing back into the source tree).
    if dest.is_symlink():
        link_target = (dest.parent / os.readlink(dest)).resolve()
        same = link_target == src.resolve()
    else:
        same = dest.exists() and dest.resolve() == src.resolve()
    if same and not force:
        if not quiet:
            print(f"skip (already linked/identical): {dest}")
        return "skipped"

    exists = dest.exists() or dest.is_symlink()
    if exists and not force:
        if not quiet:
            print(f"skip (exists): {dest}  [use --force to overwrite]")
        return "skipped"
    if dry_run:
        if not quiet:
            print(f"{'would link' if symlink else 'would copy'}: {src}  ->  {dest}")
        return "installed"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if exists:
        if dest.is_symlink() or dest.is_file():
            dest.unlink()
        else:
            shutil.rmtree(dest)
    if symlink:
        # Relative target so the link survives the repo being moved.
        dest.symlink_to(os.path.relpath(src, dest.parent))
        if not quiet:
            print(f"linked: {dest}  ->  {src}")
    elif src.is_dir():
        shutil.copytree(src, dest)
        if not quiet:
            print(f"installed: {dest}")
    else:
        shutil.copy2(src, dest)
        if not quiet:
            print(f"installed: {dest}")
    return "installed"


def remove_one(dest, dry_run):
    """Delete an installed dest (symlink, file, or dir tree)."""
    if dry_run:
        return
    if dest.is_symlink() or dest.is_file():
        dest.unlink()
    else:
        shutil.rmtree(dest)


def resolve_marketplace(args):
    """Decide the delivery channel from the command line. Returns True for marketplace_api.

    Two channels deliver a plugin's skills/subagents/commands: the marketplace
    (the tool's own plugin system) and the checkout (copied from this repo).
    Rules are copied in either. ``--source`` picks one explicitly; otherwise
    naming ``--component`` implies checkout (those files come from the checkout),
    and failing that a ``--global`` run uses the marketplace while a project-scope
    run uses the checkout. Marketplace plugins are inherently user-scoped, so
    that channel forces ``--global`` (its rules follow to the user dirs).
    ``--source marketplace`` therefore cannot be combined with an explicit
    ``--component``. Decided before any interactive prompt, so the component
    prompt can be skipped on the marketplace channel.
    """
    if args.source == "marketplace" and args.component is not None:
        sys.exit(
            "error: --source marketplace installs plugins via the tool CLI; it cannot copy "
            "--component files. Use '--source checkout' (or drop --source) to copy components."
        )
    if args.source is not None:
        marketplace = args.source == "marketplace"
    else:
        marketplace = args.component is None and args.global_scope
    if marketplace:
        args.global_scope = True  # marketplace plugins are user-scoped; rules follow
    return marketplace


def resolve_selection(ctx: Context, args, all_plugins, marketplace, removing=False):
    """Resolve tool/plugin/component (and symlink) via prompts when interactive.

    Shared by install/status/uninstall. ``removing`` and ``args.status`` tailor
    which prompts apply: symlink only affects writes, so it is skipped for both.
    On the marketplace channel components do not apply (the tool delivers them),
    so that prompt is skipped and only rules are copied. Returns the components set.
    """
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    args._interactive = interactive

    if args.tool is None:
        if not interactive:
            sys.exit("error: --tool is required when not running interactively")
        args.tool = terminal.choose(ctx, "Which tool?", sorted(core.TOOL_TARGETS))

    writes = not getattr(args, "status", False) and not removing
    default_components = set(core.COMPONENTS) if not marketplace else {"rules"}

    # On the marketplace channel, components do not apply to a *write* (the tool
    # delivers skills/agents/commands; only rules are copied), so never prompt
    # for them — pin to rules and exclude them from the "use defaults?" shortcut below.
    # status is read-only: components only pick which file types it reports, so
    # it stays promptable on either channel.
    component_unset = args.component is None and (not marketplace or getattr(args, "status", False))

    # Offer a single shortcut up front: if any selection is still unset and we'd
    # otherwise prompt for each, ask once whether to just use the defaults.
    # Accepting is equivalent to --defaults.
    unset = args.plugin is None or component_unset or (writes and not args.symlink)
    if interactive and not args.defaults and unset:
        comps = ", ".join(sorted(args.component)) if args.component else ", ".join(sorted(default_components))
        defaults_desc = [f"plugin: {core.plugin_selection_label(args.plugin)}", f"components: {comps}"]
        if writes:
            defaults_desc.append(f"mode: {'symlink' if args.symlink else 'copy'}")
        args.defaults = terminal.confirm(ctx, f"Use defaults ({' · '.join(defaults_desc)})?", default=True)

    # Selection prompts fire interactively unless --defaults uses each default.
    ask_optional = interactive and not args.defaults

    if args.plugin is None and ask_optional:
        picked = terminal.choose(
            ctx, "Which plugins?", ["all"] + [p["name"] for p in all_plugins], default="all", multi=True
        )
        if "all" not in picked:
            args.plugin = picked

    if component_unset and ask_optional:
        args.component = terminal.choose(
            ctx,
            "Which components?",
            ["rules", "skills", "agents", "commands", "all"],
            default="all" if default_components == set(core.COMPONENTS) else "rules",
            multi=True,
        )

    if writes and not args.symlink and ask_optional:
        args.symlink = terminal.confirm(ctx, "Symlink instead of copy?", default=False)

    if args.component and "all" in args.component:
        return set(core.COMPONENTS)
    return set(args.component) if args.component else default_components


def run_scope(args):
    """Return (base_path, scope_label) for the selected project/global scope."""
    if args.global_scope:
        return Path.home(), "global"
    return args.project_dir.resolve(), "project"


def delivery_channel(args, marketplace):
    """Return the write channel label, or None for read-only status."""
    if getattr(args, "status", False):
        return None
    return "marketplace" if marketplace else "checkout"


def should_report_plugins(args, marketplace):
    """Plugin state is useful only for status or marketplace-channel writes."""
    return getattr(args, "status", False) or marketplace


def selected_file_plan(ctx: Context, args, base, components):
    """Build classified file-copy plan rows for the selected plugin/components."""
    base = base.resolve()
    plugins = core.select_plugins(core.load_plugins(ctx), args.plugin)
    jobs = core.plan_copies(ctx, plugins, components)
    if not jobs:
        return []

    targets = core.TOOL_TARGETS[args.tool]
    plan = []
    for component, src, rel_dest in jobs:
        if not src.exists():
            sys.exit(f"error: source missing: {src}")
        dest_base = base / targets[component]
        dest = core.confined_leaf_path(dest_base, rel_dest, f"{component} destination")
        rel = dest.relative_to(base)
        state = classify_state(src, dest)
        plan.append((component, src, dest, rel, state))
    return plan


def print_header(ctx: Context, args, base, components, action, section=None, channel=None):
    """Print the run header, optional plugin-state section, and plan file jobs.

    ``section`` is an optional callback that renders the plugin/marketplace
    state block (the "Plugins" section) after the title line. It is called
    with a single ``label_width`` argument — the shared tag-column width used
    for every report row in the run, so plugin rows line up with file rows.
    The header and section are printed first so the section still renders
    when there are no file jobs (e.g. a rules-less plugin on the marketplace
    channel, whose work is the section). ``channel`` is the resolved delivery
    channel ("marketplace"/"checkout"); omitted for read-only status.

    Returns ``(plan, label_width)``. ``plan`` is the list of file rows as
    ``(component, src, dest, rel, state)``; ``label_width`` is the
    shared tag-column width to use when rendering grouped-report rows and
    action rows later.
    """
    _, scope = run_scope(args)
    terminal.print_run_header(ctx, args, base, scope, components, action, channel)
    label_width = terminal.report_label_width(action, args)

    if section is not None:
        section(label_width)
        print()

    plan = selected_file_plan(ctx, args, base, components)
    terminal.print_no_files_message(ctx, plan)
    return plan, label_width


def suppress_missing_binary_dry_run_unresolved(args, plugin_state, unresolved):
    """Do not count unavailable tool-CLI state as skipped during dry-run previews."""
    if args.dry_run and plugin_state is not None and plugin_state.get("binary") is None:
        return 0
    return unresolved


def cmd_install(ctx: Context, args):
    """install / status: classify, report, then write (unless --status)."""
    terminal.resolve_colors(ctx, args.color)
    all_plugins = core.load_plugins(ctx)
    marketplace = resolve_marketplace(args)
    components = resolve_selection(ctx, args, all_plugins, marketplace)
    interactive = args._interactive

    # Two-phase plugin section: state (rendered inside print_header as the
    # "Plugins" report block), then action rows merged into the shared
    # "Changes" section after the file action loop. On the checkout channel,
    # no plugin actions run (skills/agents/commands come from the checkout), so the
    # Plugins section is also skipped — it is pure tool CLI status and only
    # adds latency on a file-only run.
    manifest = core.load_manifest(ctx)
    selected = core.select_plugins(all_plugins, args.plugin)
    plugin_unresolved = 0
    plugin_state = {"snapshot": None}

    def section(lw):
        plugin_state["snapshot"] = marketplace_api.report_plugin_state(ctx, args, manifest, selected, label_width=lw)

    base, _ = run_scope(args)
    channel = delivery_channel(args, marketplace)
    # The Plugins section only runs for commands that actually depend on
    # plugin/marketplace state: status (always reports it), install on the
    # marketplace channel, and uninstall on the marketplace channel. A
    # file-only checkout run otherwise has no tool CLI to query and skipping
    # it saves ~2s.
    if should_report_plugins(args, marketplace):
        section_cb = section
    else:
        section_cb = None
    plan, label_width = print_header(
        ctx, args, base, components, "status" if args.status else "install", section_cb, channel
    )
    if plan is None:
        return 0

    # Guard a missing tool binary *after* print_header so the report (the
    # useful part of a dry-run or status run) still prints; the hard error
    # only blocks CLI-driven writes. On --dry-run we keep going even if the
    # binary isn't installed so the user can preview what the tool would do
    # once it is.
    if marketplace and not args.status and not args.dry_run:
        binary = marketplace_api.resolve_tool_binary(args.tool)
        if binary is None:
            sys.exit(
                f"error: '{core.TOOL_BINARIES[args.tool]}' not found on PATH. Install it, or pass "
                "'--source checkout' to copy components from this checkout instead."
            )
    terminal.print_grouped_report(ctx, plan, label_width)

    counts = {"current": 0, "installed": 0, "updated": 0, "skipped": 0}
    acted = []
    first_prompt = True
    bulk = {"value": None}
    for component, src, dest, rel, state in plan:
        action_needed = needs_action(state)
        if not action_needed and not args.force:
            counts["current"] += 1
            continue
        if args.status:
            continue

        verb = action_verb(state)
        if args.force or args.yes:
            act = True
        elif bulk["value"] is not None:
            act = bulk["value"]
        elif interactive and not args.dry_run:
            if first_prompt:
                print()
                first_prompt = False
            answer = terminal.confirm_action(ctx, f"{terminal.indent(ctx)}{verb} {component} '{rel}'?")
            if answer in ("all", "none"):
                bulk["value"] = answer == "all"
                act = bulk["value"]
            else:
                act = answer == "yes"
        else:
            act = args.dry_run

        if not act:
            counts["skipped"] += 1
            continue
        install_one(src, dest, args.dry_run, force=True, symlink=args.symlink, quiet=True)
        if args.dry_run:
            label = f"would {verb}"
        elif args.symlink:
            label = "linked"
        else:
            label = "installed" if state == "missing" else "updated"
        acted.append(f"{terminal.indent(ctx)}{terminal.colorize(ctx, f'{label:<{label_width}}', 'green')} {rel}")
        counts["installed" if state == "missing" else "updated"] += 1

    # Phase 2: plugin actions after file actions. Rules ship via files
    # (above), skills/agents/commands via plugins — so the Changes section lists
    # file work first (deterministic from the plan), then plugin work
    # (in plugin selection order). The missing-binary case is guarded above.
    if marketplace and not args.status:
        plugin_unresolved, plugin_action_rows = marketplace_api.act_on_plugins_install(
            ctx,
            args,
            manifest,
            selected,
            interactive,
            label_width,
            state=plugin_state["snapshot"],
            bulk=bulk,
        )
        # On --dry-run, a missing tool binary (reported in the state phase as
        # "unknown") is unavailable info, not a declined action.
        plugin_unresolved = suppress_missing_binary_dry_run_unresolved(
            args, plugin_state["snapshot"], plugin_unresolved
        )
        acted.extend(plugin_action_rows)
        terminal.merge_plugin_install_counts(counts, plugin_action_rows, label_width)

    terminal.print_changes(ctx, acted, first_prompt)

    linked = 0 if args.force else sum(1 for *_, state in plan if state == "linked")
    current_label = f"{counts['current']} synced"
    if linked:
        current_label += terminal.colorize(ctx, f" ({linked} linked)", "dim")
    if args.status:
        drift = sum(1 for *_, state in plan if needs_action(state))
        parts = [terminal.colorize(ctx, current_label, "green")]
        if drift:
            stale = any(state in ("copied-stale", "stale-link") for *_, state in plan)
            parts.append(terminal.colorize(ctx, f"{drift} need attention", "red" if stale else "yellow"))
    else:
        iv = "would install" if args.dry_run else "installed"
        uv = "would update" if args.dry_run else "updated"
        parts = [
            terminal.colorize(ctx, current_label, "green"),
            terminal.colorize(ctx, f"{counts['installed']} {iv}", "green"),
            terminal.colorize(ctx, f"{counts['updated']} {uv}", "green"),
        ]
        if counts["skipped"] or plugin_unresolved:
            parts.append(terminal.colorize(ctx, f"{counts['skipped'] + plugin_unresolved} skipped", "dim"))
    unresolved = (args.status and any(needs_action(s) for *_, s in plan)) or (
        not args.status and (counts["skipped"] > 0 or plugin_unresolved > 0)
    )
    mark = ("⚠️  " if unresolved else "✅ ") if ctx.use_emoji else ""
    print(mark + terminal.colorize(ctx, "Summary: ", "cyan") + ", ".join(parts))
    if should_report_plugins(args, marketplace):
        marketplace_api.print_marketplace_refresh_hint(ctx, args, manifest, plugin_state["snapshot"])

    if args.status and any(needs_action(state) for *_, state in plan):
        return 1
    return 0


def cmd_uninstall(ctx: Context, args):
    """uninstall: remove components this tool installed (owned copies/links)."""
    terminal.resolve_colors(ctx, args.color)
    all_plugins = core.load_plugins(ctx)
    marketplace = resolve_marketplace(args)
    components = resolve_selection(ctx, args, all_plugins, marketplace, removing=True)
    interactive = args._interactive
    manifest = core.load_manifest(ctx)
    selected = core.select_plugins(all_plugins, args.plugin)
    plugin_unresolved = 0

    # Phase 1: capture the query snapshot for the action phase to reuse,
    # and print the Plugins section. On a file-only checkout run, skip the
    # section entirely — no tool CLI to query, so no plugin state to report.
    plugin_state = {"snapshot": None}

    def section(lw):
        plugin_state["snapshot"] = marketplace_api.report_plugin_state(ctx, args, manifest, selected, label_width=lw)

    base, _ = run_scope(args)
    channel = delivery_channel(args, marketplace)
    section_cb = section if marketplace else None
    plan, label_width = print_header(ctx, args, base, components, "uninstall", section_cb, channel)
    if plan is None:
        return 0

    if marketplace and not args.dry_run:
        binary = marketplace_api.resolve_tool_binary(args.tool)
        if binary is None:
            sys.exit(
                f"error: '{core.TOOL_BINARIES[args.tool]}' not found on PATH. Install it, or pass "
                "'--source checkout' to manage only checkout-copied files."
            )
    terminal.print_grouped_report(ctx, plan, label_width)

    counts = {"absent": 0, "removed": 0, "skipped": 0}
    acted = []
    first_prompt = True
    bulk = {"value": None}
    for component, src, dest, rel, state in plan:
        if state == "missing":
            counts["absent"] += 1
            continue
        owned = state in ("linked", "copied-current")
        if not owned and not args.force:
            kept_tag = terminal.colorize(ctx, f"{'kept':<{label_width}}", "yellow")
            acted.append(
                f"{terminal.indent(ctx)}{kept_tag} {rel}"
                + terminal.colorize(ctx, "  (drifted; use --force to remove)", "dim")
            )
            counts["skipped"] += 1
            continue

        if args.yes or args.force:
            act = True
        elif bulk["value"] is not None:
            act = bulk["value"]
        elif interactive and not args.dry_run:
            if first_prompt:
                print()
                first_prompt = False
            answer = terminal.confirm_action(ctx, f"{terminal.indent(ctx)}remove {component} '{rel}'?")
            if answer in ("all", "none"):
                bulk["value"] = answer == "all"
                act = bulk["value"]
            else:
                act = answer == "yes"
        else:
            act = args.dry_run

        if not act:
            counts["skipped"] += 1
            continue
        remove_one(dest, args.dry_run)
        label = "would remove" if args.dry_run else "removed"
        acted.append(f"{terminal.indent(ctx)}{terminal.colorize(ctx, f'{label:<{label_width}}', 'green')} {rel}")
        counts["removed"] += 1

    if marketplace:
        plugin_unresolved, plugin_action_rows = marketplace_api.act_on_plugins_uninstall(
            ctx,
            args,
            manifest,
            selected,
            interactive,
            label_width,
            state=plugin_state["snapshot"],
            bulk=bulk,
        )
        # On --dry-run, a missing tool binary (reported in the state phase as
        # "unknown") is unavailable info, not a declined action.
        plugin_unresolved = suppress_missing_binary_dry_run_unresolved(
            args, plugin_state["snapshot"], plugin_unresolved
        )
        acted.extend(plugin_action_rows)
        terminal.merge_plugin_remove_counts(counts, plugin_action_rows, label_width)

    terminal.print_changes(ctx, acted, first_prompt)

    rv = "would remove" if args.dry_run else "removed"
    parts = [
        terminal.colorize(ctx, f"{counts['removed']} {rv}", "green"),
        terminal.colorize(ctx, f"{counts['absent']} absent", "dim"),
    ]
    if counts["skipped"] or plugin_unresolved:
        parts.append(terminal.colorize(ctx, f"{counts['skipped'] + plugin_unresolved} kept/skipped", "yellow"))
    unresolved = counts["skipped"] > 0 or plugin_unresolved > 0
    mark = ("⚠️  " if unresolved else "✅ ") if ctx.use_emoji else ""
    print(mark + terminal.colorize(ctx, "Summary: ", "cyan") + ", ".join(parts))
    return 0
