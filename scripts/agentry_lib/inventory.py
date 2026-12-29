"""Manifest inventory construction and rendering."""

import json
import sys
from pathlib import Path

from . import core, terminal
from .core import Context


def inventory_entries(plugin, components, include_paths=False):
    """Return manifest component entries for one plugin."""
    entries = {component: [] for component in core.COMPONENTS}
    for component in core.COMPONENTS:
        if component not in components:
            continue
        for name in plugin.get(component, []):
            item = {"name": name}
            if include_paths:
                item["path"] = inventory_component_path(plugin, component, name)
            entries[component].append(item)
    return entries


def inventory_component_path(plugin, component, name):
    """Return the canonical source path for a manifest component entry."""
    plugin_name = core.validate_path_fragment(plugin["name"], "plugin name", allow_nested=False)
    if component == "skills":
        item_name = core.validate_path_fragment(name, "skill name", allow_nested=False)
        return str(Path("plugins") / plugin_name / "skills" / item_name)
    if component == "agents":
        item_name = core.validate_path_fragment(name, "agent name", allow_nested=False)
        return str(Path("plugins") / plugin_name / "agents" / f"{item_name}.md")
    if component == "commands":
        item_name = core.validate_path_fragment(name, "command name", allow_nested=False)
        return str(Path("plugins") / plugin_name / "commands" / f"{item_name}.md")
    if component == "rules":
        return str(Path("rules") / core.validate_path_fragment(name, "rule path", allow_nested=True))
    sys.exit(f"error: unknown component: {component}")


def build_inventory(manifest, plugins, components, include_paths=False):
    """Build a structured, read-only report from the canonical manifest."""
    report_plugins = []
    totals = {component: 0 for component in core.COMPONENTS}
    for plugin in plugins:
        component_items = inventory_entries(plugin, components, include_paths)
        for component, items in component_items.items():
            totals[component] += len(items)
        report_plugins.append(
            {
                "name": plugin.get("name", ""),
                "version": plugin.get("version", ""),
                "description": plugin.get("description", ""),
                "components": component_items,
            }
        )
    return {
        "name": manifest.get("name", ""),
        "version": manifest.get("version", ""),
        "repository": manifest.get("repository", ""),
        "plugins": report_plugins,
        "totals": {
            "plugins": len(report_plugins),
            "components": totals,
            "componentEntries": sum(totals.values()),
        },
    }


def inventory_count_cell(ctx: Context, count, width):
    """Right-align an inventory count and dim zeroes."""
    text = f"{count:>{width}}"
    return terminal.colorize(ctx, text, "dim") if count == 0 else text


def print_inventory_summary(ctx: Context, report, components):
    """Render a compact table for scanning plugin component counts."""
    totals = report["totals"]
    component_summary = ", ".join(
        f"{component}: {totals['components'][component]}" for component in core.COMPONENTS if component in components
    )
    title = report["name"] or ctx.brand
    version = f" {report['version']}" if report.get("version") else ""
    print(terminal.colorize(ctx, f"Inventory: {title}{version}", "cyan"))
    print(f"{terminal.indent(ctx)}plugins: {totals['plugins']}")
    print(f"{terminal.indent(ctx)}components: {totals['componentEntries']} ({component_summary})")
    if report.get("repository"):
        print(terminal.colorize(ctx, f"{terminal.indent(ctx)}repository: {report['repository']}", "dim"))

    columns = [("plugin", "name"), ("version", "version")]
    columns.extend((component, component) for component in core.COMPONENTS if component in components)
    widths = {}
    for label, key in columns:
        if key in core.COMPONENTS:
            values = [str(len(plugin["components"][key])) for plugin in report["plugins"]]
        else:
            values = [plugin.get(key, "") for plugin in report["plugins"]]
        widths[key] = max(len(label), *(len(value) for value in values)) if values else len(label)

    print()
    header = "  ".join(f"{label:<{widths[key]}}" for label, key in columns)
    print(terminal.colorize(ctx, f"{terminal.indent(ctx)}{header}", "dim"))
    for plugin in report["plugins"]:
        cells = []
        for _label, key in columns:
            if key in core.COMPONENTS:
                cells.append(inventory_count_cell(ctx, len(plugin["components"][key]), widths[key]))
            else:
                cells.append(f"{plugin.get(key, ''):<{widths[key]}}")
        print(f"{terminal.indent(ctx)}{'  '.join(cells)}")


def print_inventory_details(ctx: Context, report, components, include_paths=False):
    """Render expanded component membership for narrowed or detailed reports."""
    for plugin in report["plugins"]:
        print()
        version = f" {plugin['version']}" if plugin.get("version") else ""
        print(terminal.colorize(ctx, f"{terminal.indent(ctx)}{plugin['name']}{version}", "cyan"))
        if plugin.get("description"):
            print(terminal.colorize(ctx, f"{terminal.indent(ctx)}  {plugin['description']}", "dim"))
        for component in core.COMPONENTS:
            if component not in components:
                continue
            items = plugin["components"][component]
            label = core.COMPONENT_TITLE[component].lower()
            if not items:
                print(
                    f"{terminal.indent(ctx)}  {terminal.colorize(ctx, label, 'cyan')}: {terminal.colorize(ctx, '0', 'dim')}"
                )
                continue
            if include_paths:
                print(f"{terminal.indent(ctx)}  {terminal.colorize(ctx, label, 'cyan')}: {len(items)}")
                for item in items:
                    print(f"{terminal.indent(ctx)}    {item['name']} -> {terminal.colorize(ctx, item['path'], 'dim')}")
            else:
                names = ", ".join(item["name"] for item in items)
                print(f"{terminal.indent(ctx)}  {terminal.colorize(ctx, label, 'cyan')}: {len(items)} ({names})")


def print_inventory(ctx: Context, report, components, include_paths=False, details=False):
    """Render the human-readable component inventory."""
    if details or include_paths:
        print_inventory_summary(ctx, report, components)
        print_inventory_details(ctx, report, components, include_paths=include_paths)
    else:
        print_inventory_summary(ctx, report, components)


def cmd_inventory(ctx: Context, args):
    """inventory: report manifest plugins, versions, and component membership."""
    terminal.resolve_colors(ctx, args.color)
    manifest = core.load_manifest(ctx)
    plugins = core.select_plugins(manifest.get("plugins", []), args.plugin)
    components = core.component_selection(args.component)
    report = build_inventory(manifest, plugins, components, include_paths=args.paths)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print_inventory(ctx, report, components, include_paths=args.paths, details=args.details)
    return 0
