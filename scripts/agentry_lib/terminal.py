"""Terminal formatting, interactive prompts, and shared reports."""

import os
import re
import shutil
import sys

from . import core
from .core import Context


def init_colors(ctx: Context, enabled):
    """Set color and emoji state, clearing prior settings when disabled."""
    ctx.use_emoji = enabled
    ctx.colors = dict.fromkeys(ctx.colors, "")
    if enabled:
        ctx.colors.update(
            green="\033[32m",
            yellow="\033[33m",
            red="\033[31m",
            cyan="\033[36m",
            dim="\033[2m",
            reset="\033[0m",
        )


def colorize(ctx: Context, text, color):
    code = ctx.colors[color]
    return f"{code}{text}{ctx.colors['reset']}" if code else text


def _strip_color(text):
    """Remove ANSI color escape sequences from ``text``.

    Used when probing a pre-formatted row for its tag (e.g. in the
    Summary counter).
    """
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def prompt_rows(text):
    """Return how many terminal rows text occupies after line wrapping."""
    width = max(1, shutil.get_terminal_size(fallback=(80, 24)).columns)
    rows = 0
    for line in _strip_color(text).splitlines() or [""]:
        rows += max(1, (len(line) + width - 1) // width)
    return rows


def erase_tty_rows(rows):
    """Erase the last rows from a TTY and flush so cleanup is immediate."""
    if sys.stdout.isatty():
        sys.stdout.write(f"\033[{rows}F\033[J")
        sys.stdout.flush()


def indent(ctx: Context):
    # Body lines (report rows, detail, prompts, actions) indent to align under
    # the header text. With the 📦 prefix (2 cols + space) that is 3, else 2.
    return "   " if ctx.use_emoji else "  "


STATE_COLOR = {
    "missing": "yellow",
    "linked": "green",
    "copied-current": "green",
    "copied-stale": "red",
    "stale-link": "red",
}


def resolve_colors(ctx: Context, choice):
    """Map the --color choice to a bool and initialize the color/emoji state."""
    if choice == "always":
        use_color = True
    elif choice == "never":
        use_color = False
    else:
        use_color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    init_colors(ctx, use_color)
    return use_color


def report_line(ctx: Context, state, rel, width):
    """Aligned status line for the report pass; rel is the dest path under base.

    width is the shared label column width so report tags line up with the
    action labels printed later.
    """
    tags = {
        "missing": "missing",
        "linked": "synced",
        "copied-current": "synced",
        "copied-stale": "stale",
        "stale-link": "stale",
    }
    notes = {
        "linked": "linked",
        "copied-current": "copied",
        "copied-stale": "differs from source",
        "stale-link": "points elsewhere",
    }
    # Pad before coloring so ANSI codes don't break column alignment.
    tag = colorize(ctx, f"{tags[state]:<{width}}", STATE_COLOR[state])
    line = f"{indent(ctx)}{tag} {rel}"
    if state in notes:
        line += colorize(ctx, f"  ({notes[state]})", "dim")
    return line


PLUGIN_TAG_COLOR = {
    "added": "green",
    "installed": "green",
    "removed": "green",
    "would add": "green",
    "would install": "green",
    "would remove": "green",
    "missing": "yellow",
    "absent": "yellow",
    "skipped": "yellow",
    "kept": "yellow",
    "unknown": "yellow",
    "failed": "red",
}


def plugin_row(ctx: Context, tag, name, width=None, note=None):
    """Aligned, colored row for the marketplace/plugin section.

    Mirrors ``report_line`` so plugin rows read like file rows: a padded
    color tag, the entity name, then an optional dim note. ``width`` is the
    tag-column width; when omitted it is sized to the longest state-phase
    tag (``unknown`` / ``missing`` / ``installed`` / …), which is all most
    call sites need. Action-phase call sites (the "Changes" block) pass a
    shared width so plugin and file action rows line up. Pad before
    coloring so ANSI codes do not throw off alignment.
    """
    if width is None:
        width = max(
            len(t)
            for t in (
                "unknown",
                "missing",
                "absent",
                "added",
                "installed",
                "removed",
                "kept",
                "skipped",
                "failed",
            )
        )
    cell = colorize(ctx, f"{tag:<{width}}", PLUGIN_TAG_COLOR.get(tag, "cyan"))
    line = f"{indent(ctx)}{cell} {name}"
    if note:
        line += colorize(ctx, f"  ({note})", "dim")
    return line


def plugin_section_header(ctx: Context):
    """Print the cyan section header shared by the marketplace/plugin reports.

    The tool name is already shown in the run header above, so it is omitted here.
    """
    print(colorize(ctx, f"{indent(ctx)}Plugins", "cyan"))


def print_grouped_report(ctx: Context, plan, label_width):
    """Print the file report rows grouped under a cyan per-component header.

    ``plan`` rows are ``(component, src, dest, rel, state)``. Groups preserve the
    fixed COMPONENT order and are separated by a blank line, mirroring the
    "Plugins" section so every part of the report is a labeled group.
    """
    by_component = {}
    for row in plan:
        by_component.setdefault(row[0], []).append(row)
    first = True
    for component in core.COMPONENTS:
        rows = by_component.get(component)
        if not rows:
            continue
        if not first:
            print()
        first = False
        print(colorize(ctx, f"{indent(ctx)}{core.COMPONENT_TITLE[component]}", "cyan"))
        for _, _, _, rel, state in rows:
            print(report_line(ctx, state, rel, label_width))


def confirm(ctx: Context, question, default):
    """Prompt y/n on a TTY. Callers must only invoke this when interactive.

    The prompt line is fully erased after answering (on a TTY); the choice is
    surfaced later in the run header, not left on screen here.
    """
    suffix = "[Y/n]" if default else "[y/N]"
    prompt = f"{colorize(ctx, question, 'cyan')} {colorize(ctx, suffix, 'dim')} "
    reply = input(prompt).strip().lower()
    erase_tty_rows(prompt_rows(prompt))
    if not reply:
        return default
    return reply in ("y", "yes")


def confirm_action(ctx: Context, question):
    """Per-item action prompt; returns 'yes', 'no', 'all', or 'none'.

    'all'/'none' let the caller apply the same answer to every remaining item
    without prompting again. Only call when interactive. Self-erases on a TTY.
    """
    replies = {
        "": "yes",
        "y": "yes",
        "yes": "yes",
        "n": "no",
        "no": "no",
        "a": "all",
        "all": "all",
        "q": "none",
        "none": "none",
    }
    prompt = f"{colorize(ctx, question, 'cyan')} {colorize(ctx, '[Y/n/a/q]', 'dim')} "
    printed = 0
    while True:
        reply = input(prompt).strip().lower()
        printed += prompt_rows(prompt)
        if reply in replies:
            break
        error = colorize(ctx, "error: answer y (yes), n (no), a (yes to all), or q (no to all)", "red")
        print(error)
        printed += prompt_rows(error)
    erase_tty_rows(printed)
    return replies[reply]


def choose(ctx: Context, question, options, default=None, multi=False):
    """Prompt the user to pick one of options. Only call when interactive.

    If default (an option value) is given, it is marked in the list and chosen
    when the user enters an empty line. With multi=True the user may pick several
    (comma/space-separated numbers or names) and a list is returned. The whole
    prompt block is erased after answering (on a TTY); the choice is surfaced
    later in the run header.
    """
    printed = 0  # lines emitted, so we can erase them after the choice

    def emit(line=""):
        nonlocal printed
        print(line)
        printed += 1

    def resolve(token):
        # Map a single token (1-based index or name) to an option, or None.
        if token.isdigit() and 1 <= int(token) <= len(options):
            return options[int(token) - 1]
        return token if token in options else None

    emit(colorize(ctx, question, "cyan"))
    for i, option in enumerate(options, 1):
        marker = colorize(ctx, " (default)", "dim") if option == default else ""
        emit(f"  {colorize(ctx, str(i), 'cyan')}) {option}{marker}")
    hint = colorize(ctx, f"[1-{len(options)}]" + (", comma-separated" if multi else ""), "dim")
    prompt = f"{colorize(ctx, 'Choose', 'cyan')} {hint}: "
    while True:
        reply = input(prompt).strip()
        printed += prompt_rows(prompt)
        if not reply and default is not None:
            choice = [default] if multi else default
        elif multi:
            tokens = [t for t in reply.replace(",", " ").split() if t]
            resolved = [resolve(t) for t in tokens]
            if not tokens or None in resolved:
                emit(colorize(ctx, f"error: choose number(s) 1-{len(options)} or name(s)", "red"))
                continue
            # De-dupe while preserving order.
            choice = list(dict.fromkeys(resolved))
        elif resolve(reply) is not None:
            choice = resolve(reply)
        else:
            emit(colorize(ctx, f"error: choose a number 1-{len(options)} or a name", "red"))
            continue
        break
    # Move to the start of the question line and clear to end of screen,
    # fully erasing the prompt block.
    erase_tty_rows(printed)
    return choice


def file_action_labels(action, args):
    """Return the action labels this run may emit for file changes."""
    if action == "install":
        if args.dry_run:
            return ["would install", "would update"]
        return ["linked"] if args.symlink else ["installed", "updated"]
    return ["would remove"] if args.dry_run else ["removed"]


def report_label_width(action, args):
    """Shared tag-column width for plugin/file state and action rows."""
    all_labels = (
        set(file_action_labels(action, args))
        | core.FILE_REPORT_TAGS
        | core.PLUGIN_REPORT_TAGS
        | core.PLUGIN_INSTALL_ACTION_TAGS
        | core.PLUGIN_REMOVE_ACTION_TAGS
    )
    return max(len(t) for t in all_labels)


def print_run_header(ctx: Context, args, base, scope, components, action, channel=None):
    """Print the common title/detail block for install/status/uninstall."""
    title = ("📦 " if ctx.use_emoji else "") + f"{ctx.brand} — {args.tool}, {scope} scope ({base})"
    print(colorize(ctx, title, "cyan"))
    detail = [f"plugin: {core.plugin_selection_label(args.plugin)}", f"components: {', '.join(sorted(components))}"]
    if channel is not None:
        detail.append(f"source: {channel}")
    if action == "install":
        detail.append(f"mode: {'symlink' if args.symlink else 'copy'}")
    print(colorize(ctx, indent(ctx) + " · ".join(detail), "dim"))
    print()


def print_no_files_message(ctx: Context, plan):
    """Tell the user when a selection has no file-delivered components."""
    if not plan:
        print(colorize(ctx, indent(ctx) + "No files for the given selection.", "dim"))


def print_changes(ctx: Context, acted, first_prompt):
    """Print the common Changes section and preserve legacy blank-line behavior."""
    if acted:
        if first_prompt:
            print()
        print(colorize(ctx, f"{indent(ctx)}Changes", "cyan"))
        for line in acted:
            print(line)
        print()
    elif first_prompt:
        print()


def plugin_action_tag(row, label_width):
    """Extract the padded action tag from a formatted plugin action row."""
    content = _strip_color(row).lstrip()
    if not content:
        return ""
    return content[:label_width].strip()


def merge_plugin_install_counts(counts, plugin_action_rows, label_width):
    """Fold plugin install rows into the shared install summary counters."""
    for row in plugin_action_rows:
        if plugin_action_tag(row, label_width) in core.PLUGIN_INSTALL_ACTION_TAGS:
            counts["installed"] += 1


def merge_plugin_remove_counts(counts, plugin_action_rows, label_width):
    """Fold plugin removal rows into the shared uninstall summary counters."""
    for row in plugin_action_rows:
        if plugin_action_tag(row, label_width) in core.PLUGIN_REMOVE_ACTION_TAGS:
            counts["removed"] += 1
