"""Tool CLI adapters and marketplace plugin orchestration."""

import shutil
import subprocess
import sys

from . import core, packaging, terminal
from .core import Context


def marketplace_refresh_hint(tool, name):
    """Return the native CLI command that refreshes marketplace metadata."""
    template = core.MARKETPLACE_REFRESH_COMMANDS.get(tool)
    if template is None:
        return None
    return template.format(name=name)


def marketplace_refresh_hint_line(ctx: Context, args, manifest, state):
    """Return the post-summary marketplace refresh hint, when state is known."""
    if not state or not state.get("mkt_ok"):
        return None
    mkt = marketplace_name(manifest)
    if mkt not in state.get("markets", set()):
        return None
    refresh = marketplace_refresh_hint(args.tool, mkt)
    if refresh is None:
        return None
    return f"{terminal.indent(ctx)}Hint: refresh with `{refresh}`"


def print_marketplace_refresh_hint(ctx: Context, args, manifest, state):
    """Print a dim post-summary hint for refreshing a configured marketplace."""
    line = marketplace_refresh_hint_line(ctx, args, manifest, state)
    if line:
        print(terminal.colorize(ctx, line, "dim"))


def derive_marketplace_source(ctx: Context, manifest):
    """Return the ``owner/repo`` marketplace source derived from the manifest.

    Prefers the ``repository`` URL (strips a host prefix and a trailing ``.git``);
    falls back to ``<owner>/<name>``. Fails loudly if neither yields ``owner/repo``.
    """
    repo = manifest.get("repository", "")
    if repo:
        path = repo.split("github.com/", 1)[-1].rstrip("/")
        if path.endswith(".git"):
            path = path[: -len(".git")]
        if path.count("/") == 1 and all(path.split("/")):
            return path
    owner = packaging.owner_string(manifest)
    name = manifest.get("name", "")
    if owner and name:
        return f"{owner}/{name}"
    sys.exit(
        f"error: cannot derive marketplace source from {core.manifest_label(ctx)} (need 'repository' or 'owner' + 'name')"
    )


def marketplace_name(manifest):
    return manifest["name"]


def plugin_ref(plugin_name, mkt_name):
    return f"{plugin_name}@{mkt_name}"


def agentry_plugin_names(manifest):
    return {p["name"] for p in manifest.get("plugins", [])}


def resolve_tool_binary(tool):
    """Return the tool's CLI binary path on PATH, or None if not found."""
    return shutil.which(core.TOOL_BINARIES[tool])


def run_tool_command(binary, cmd_args, dry_run, capture=False):
    """Run ``binary cmd_args`` without a shell. Return (ok, stdout, stderr).

    On --dry-run, skip execution and return ok=True without output; the caller
    prints an aligned "would …" preview row instead of the raw command. Never
    raises on a non-zero exit or a missing binary: the caller turns ok=False into
    a finding so a CLI failure cannot abort the file-handling step.
    """
    if dry_run:
        return True, "", ""
    argv = [binary, *cmd_args]
    try:
        proc = subprocess.run(argv, capture_output=capture, text=True, check=False)
    except (FileNotFoundError, OSError) as exc:
        return False, "", str(exc)
    return proc.returncode == 0, proc.stdout or "", proc.stderr or ""


def empty_plugin_state(binary=None):
    """Return the default read-only snapshot for tool plugin state."""
    return {"binary": binary, "markets": set(), "installed": {}, "mkt_ok": False, "list_ok": False}


def _parse_list_names(text):
    """Yield top-level entry names from a ``plugin list``/``marketplace list`` dump.

    Entry lines are non-indented and begin with a status glyph (✓/✗); detail lines
    are indented and skipped. Defensive: unexpected lines are ignored so a format
    drift degrades to "not present" rather than raising.
    """
    names = set()
    for raw in text.splitlines():
        if not raw.strip() or raw[:1].isspace():
            continue  # blank or indented detail line
        stripped = raw.strip()
        first = stripped.split(None, 1)[0]
        if first in ("✓", "✗"):
            rest = stripped[len(first) :].strip()
            if rest:
                names.add(rest.split()[0])
    return names


def _parse_plugin_origins(text):
    """Yield ``(name, origin)`` pairs from a ``plugin list`` dump.

    Plugin entries are introduced by a non-indented line starting with
    ``✓``/``✗`` followed by the plugin name. Immediately after (on any
    non-empty subsequent line starting with ``From``) is the origin:
    ``From local: <path>`` / ``From tar: <url>`` /
    ``From marketplace: <marketplace name> …``. ``From`` is followed by
    the origin token (up to the first colon); the token is lowered and
    returned as the origin. A plugin with no ``From`` line is skipped
    (callers treat absence as "not installed").
    """
    current = None
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        first = stripped.split(None, 1)[0]
        if first in ("✓", "✗"):
            rest = stripped[len(first) :].strip()
            current = rest.split()[0] if rest else None
            continue
        if stripped.lower().startswith("from ") and current is not None:
            rest = stripped.split(None, 1)[1]
            origin_value = rest.split(":", 1)[0].strip().lower()
            if origin_value in ("local", "tar", "marketplace"):
                origin = origin_value
            else:
                origin = "marketplace"
            yield current, origin
            current = None


def parse_installed_plugins(text):
    """Parse ``plugin list`` output into ``{name: origin_type}``.

    ``origin_type`` is one of ``local`` / ``marketplace`` / ``tar``.
    Callers can still test membership with ``name in installed`` (dict
    key lookup).
    """
    return dict(_parse_plugin_origins(text))


def parse_marketplaces(text):
    """Parse ``marketplace list`` output into a set of marketplace names."""
    return _parse_list_names(text)


def build_install_args(tool, ref, assume_yes):
    """Per-tool ``plugin install`` argv tail. trae takes --yes; claude --scope user.

    claude's install (unlike its uninstall/remove — see removal_confirm_flags) has
    no --yes and does not prompt for confirmation, so none is added; it installs at
    --scope user, matching the marketplace channel's user scope.
    """
    args = ["plugin", "install", ref]
    if tool == "trae" and assume_yes:
        args.append("--yes")
    elif tool == "claude":
        args += ["--scope", "user"]
    return args


def removal_confirm_flags(tool):
    """Non-interactive confirm flags for ``plugin uninstall`` / ``marketplace remove``.

    Once orchestrate_confirm has approved a removal, claude's uninstall/remove
    still abort on a non-TTY stdin/stdout unless ``--yes`` is passed, so add it.
    trae's removal commands take no such flag (they do not prompt), so add none.
    """
    return ["--yes"] if tool == "claude" else []


def query_marketplaces(binary):
    """Return (ok, names). ok is False when the CLI call failed (vs. genuinely empty)."""
    ok, out, _ = run_tool_command(binary, ["plugin", "marketplace", "list"], dry_run=False, capture=True)
    return ok, (parse_marketplaces(out) if ok else set())


def query_installed_plugins(binary):
    """Return (ok, names). ok is False when the CLI call failed (vs. genuinely empty)."""
    ok, out, _ = run_tool_command(binary, ["plugin", "list"], dry_run=False, capture=True)
    return ok, (parse_installed_plugins(out) if ok else set())


def orchestrate_confirm(ctx: Context, question, args, interactive, bulk=None):
    """Confirm a mutating CLI action, honoring --yes, --dry-run, and bulk.

    Returns True to proceed, and (as a side effect) may mutate ``bulk`` in the
    caller's scope via a shared mutable container — so callers pass
    ``bulk={'value': None}`` rather than a plain bool, and after the user
    types ``a``/``all`` or ``q``/``none`` every subsequent call short-circuits
    on that stored answer. This lets a single ``a``/``q`` answer cover every
    plugin (and the marketplace) in a phase, mirroring the file-loop's bulk
    semantics. ``--yes`` and ``--dry-run`` always short-circuit immediately.
    """
    if args.yes or args.force or args.dry_run:
        return True
    if bulk is not None and bulk["value"] is not None:
        return bulk["value"]
    if not interactive:
        return False
    # Interactive: use confirm_action so the user can pick "all" / "none" and
    # have it stick for the rest of the phase.
    answer = terminal.confirm_action(ctx, question)
    if answer in ("all", "none"):
        if bulk is not None:
            bulk["value"] = answer == "all"
        return answer == "all"
    return answer == "yes"


def report_plugin_state(ctx: Context, args, manifest, plugins, label_width=None):
    """Phase 1: print a "Plugins" section describing current state (read-only).

    Used by install, uninstall, and status. ``label_width`` is the shared
    tag-column width; when provided, plugin rows line up with the file rows
    rendered elsewhere in the same report. Returns a snapshot ``dict`` with
    ``binary`` (or ``None``), ``markets`` (set), ``installed`` (set), and
    their two ``*_ok`` flags — the same values the action phase needs, so a
    second round-trip to the tool CLI is avoided. Query results are gathered
    before the cyan ``Plugins`` header prints, so a slow CLI call never
    leaves a dangling header.
    """
    mkt = marketplace_name(manifest)
    binary = resolve_tool_binary(args.tool)
    snapshot = empty_plugin_state(binary)
    if binary is None:
        terminal.plugin_section_header(ctx)
        print(
            terminal.plugin_row(
                ctx,
                "unknown",
                f"marketplace {mkt}",
                width=label_width,
                note=f"{core.TOOL_BINARIES[args.tool]} not on PATH",
            )
        )
        for plugin in plugins:
            print(terminal.plugin_row(ctx, "unknown", plugin["name"], width=label_width, note="cannot query"))
        return snapshot
    mkt_ok, markets = query_marketplaces(binary)
    list_ok, installed = query_installed_plugins(binary)
    snapshot.update({"markets": markets, "installed": installed, "mkt_ok": mkt_ok, "list_ok": list_ok})
    terminal.plugin_section_header(ctx)
    if not mkt_ok:
        print(terminal.plugin_row(ctx, "unknown", f"marketplace {mkt}", width=label_width, note="query failed"))
    else:
        print(
            terminal.plugin_row(
                ctx,
                "added" if mkt in markets else "missing",
                f"marketplace {mkt}",
                width=label_width,
                note="marketplace" if mkt in markets else None,
            )
        )
    for plugin in plugins:
        name = plugin["name"]
        if not list_ok:
            print(terminal.plugin_row(ctx, "unknown", name, width=label_width, note="query failed"))
        elif name in installed:
            print(terminal.plugin_row(ctx, "installed", name, width=label_width, note=installed.get(name) or "unknown"))
        else:
            print(terminal.plugin_row(ctx, "missing", name, width=label_width, note="not installed"))
    return snapshot


def act_on_plugins_install(ctx: Context, args, manifest, plugins, interactive, action_width, state=None, bulk=None):
    """Phase 2 (install): prompt and execute marketplace + plugin installs.

    Returns ``(unresolved_count, action_rows)``. ``action_rows`` are pre-formatted
    aligned lines suitable for the "Changes" section (no header is printed here).
    ``action_width`` is the shared tag-column width so rows line up with file
    actions in the same section. Never exits on CLI error — a failed command
    becomes a "failed" row and increments the unresolved count (the caller folds
    it into the run's final verdict). ``state`` is the ``report_plugin_state``
    snapshot; when provided, it replaces the two list queries (saving one
    tool CLI round-trip each). ``bulk`` lets the caller carry over a file-loop
    "all"/"none" decision (``True``/``False``) so the user isn't re-prompted for
    every plugin after committing to all files.
    """
    if state is not None:
        binary = state["binary"]
        present = state["markets"]
        installed = state["installed"]
    else:
        binary = resolve_tool_binary(args.tool)
        if binary is None:
            return len(plugins) + 1, []
        _, present = query_marketplaces(binary)
        _, installed = query_installed_plugins(binary)
    if binary is None:
        return len(plugins) + 1, []
    source = derive_marketplace_source(ctx, manifest)
    mkt = marketplace_name(manifest)
    unresolved = 0
    rows = []

    # Marketplace: add if not present.
    ready = mkt in present
    if not ready:
        if orchestrate_confirm(
            ctx, f"{terminal.indent(ctx)}add marketplace '{mkt}' ({source})?", args, interactive, bulk=bulk
        ):
            ok, _, err = run_tool_command(binary, ["plugin", "marketplace", "add", source], args.dry_run, capture=True)
            if ok:
                ready = True
                label = "would add" if args.dry_run else "added"
                rows.append(
                    terminal.plugin_row(
                        ctx, label, f"marketplace {mkt}", action_width, source if not args.dry_run else None
                    )
                )
            else:
                unresolved += 1
                rows.append(
                    terminal.plugin_row(
                        ctx, "failed", f"marketplace {mkt}", action_width, err.strip() or "unknown error"
                    )
                )
        else:
            unresolved += 1
            rows.append(terminal.plugin_row(ctx, "skipped", f"marketplace {mkt}", action_width, "declined"))
            ready = False  # block plugin installs below; same semantics as failure

    if not ready and mkt not in present:
        # Marketplace is genuinely not ready — surface one line per plugin so
        # the caller's "acted" count reflects the intended scope.
        for plugin in plugins:
            unresolved += 1
            rows.append(terminal.plugin_row(ctx, "skipped", plugin["name"], action_width, "marketplace not ready"))
        return unresolved, rows

    # Plugin installs.
    for plugin in plugins:
        name = plugin["name"]
        # --force acts on every plugin (mirrors the file step), reinstalling an
        # already-installed plugin. It does not bypass the confirm below — that
        # gate is governed only by --yes.
        if name in installed and not args.force:
            continue  # already installed: no state change, no Changes row
        ref = plugin_ref(name, mkt)
        if not orchestrate_confirm(ctx, f"{terminal.indent(ctx)}install plugin '{ref}'?", args, interactive, bulk=bulk):
            unresolved += 1
            rows.append(terminal.plugin_row(ctx, "skipped", name, action_width, "declined"))
            continue
        # Confirm already passed, so tell trae's install not to prompt again.
        ok, _, err = run_tool_command(
            binary, build_install_args(args.tool, ref, assume_yes=True), args.dry_run, capture=True
        )
        if ok:
            label = "would install" if args.dry_run else "installed"
            rows.append(terminal.plugin_row(ctx, label, name, action_width))
        else:
            unresolved += 1
            rows.append(terminal.plugin_row(ctx, "failed", name, action_width, err.strip() or "unknown error"))
    return unresolved, rows


def act_on_plugins_uninstall(ctx: Context, args, manifest, plugins, interactive, action_width, state=None, bulk=None):
    """Phase 2 (uninstall): prompt and execute plugin + marketplace removal.

    Same return contract as ``act_on_plugins_install``:
    ``(unresolved_count, action_rows)``. ``state`` is the
    ``report_plugin_state`` snapshot; when provided, the "what remains"
    check uses it instead of re-querying, and the post-action re-query is
    skipped entirely (both the `installed - removed` is correct since only
    this function's removals ran in between). ``bulk`` carries over a
    file-loop "all"/"none" decision so the user isn't re-prompted for
    every plugin.
    """
    if state is not None:
        binary = state["binary"]
        list_ok = state["list_ok"]
        installed = set(state["installed"])
    else:
        binary = resolve_tool_binary(args.tool)
        if binary is None:
            return len(plugins) + 1, []
        list_ok, installed = query_installed_plugins(binary)
    if binary is None:
        return len(plugins) + 1, []
    mkt = marketplace_name(manifest)
    unresolved = 0
    rows = []

    removed = set()
    for plugin in plugins:
        name = plugin["name"]
        if list_ok and name not in installed:
            continue  # absent: no state change, no Changes row
        if not orchestrate_confirm(
            ctx, f"{terminal.indent(ctx)}uninstall plugin '{name}'?", args, interactive, bulk=bulk
        ):
            unresolved += 1
            rows.append(terminal.plugin_row(ctx, "skipped", name, action_width, "declined"))
            continue
        ok, _, err = run_tool_command(
            binary,
            ["plugin", "uninstall", name] + removal_confirm_flags(args.tool),
            args.dry_run,
            capture=True,
        )
        if ok:
            removed.add(name)
            label = "would remove" if args.dry_run else "removed"
            rows.append(terminal.plugin_row(ctx, label, name, action_width))
        else:
            unresolved += 1
            rows.append(terminal.plugin_row(ctx, "failed", name, action_width, err.strip() or "unknown error"))

    # Marketplace removal: only when no plugin from this catalog remains.
    remaining_ok, remaining = list_ok, (installed - removed) & agentry_plugin_names(manifest)
    if not remaining_ok:
        unresolved += 1
        rows.append(
            terminal.plugin_row(ctx, "kept", f"marketplace {mkt}", action_width, "could not verify remaining plugins")
        )
    elif remaining:
        rows.append(
            terminal.plugin_row(
                ctx,
                "kept",
                f"marketplace {mkt}",
                action_width,
                f"{len(remaining)} {ctx.brand} plugin(s) still installed",
            )
        )
    elif orchestrate_confirm(
        ctx,
        f"{terminal.indent(ctx)}no {ctx.brand} plugins remain; remove marketplace '{mkt}'?",
        args,
        interactive,
        bulk=bulk,
    ):
        ok, _, err = run_tool_command(
            binary,
            ["plugin", "marketplace", "remove", mkt] + removal_confirm_flags(args.tool),
            args.dry_run,
            capture=True,
        )
        if ok:
            label = "would remove" if args.dry_run else "removed"
            rows.append(
                terminal.plugin_row(ctx, label, f"marketplace {mkt}", action_width, f"no {ctx.brand} plugins remain")
            )
        else:
            unresolved += 1
            rows.append(
                terminal.plugin_row(ctx, "failed", f"marketplace {mkt}", action_width, err.strip() or "unknown error")
            )
    else:
        unresolved += 1
        rows.append(terminal.plugin_row(ctx, "kept", f"marketplace {mkt}", action_width, "declined"))
    return unresolved, rows
