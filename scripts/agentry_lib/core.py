"""Repository context, manifest selection, and confined component paths."""

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST_NAME = "agentry.json"
DEFAULT_PROG = "agentry.py"
DEFAULT_BRAND = "Agentry"


@dataclass
class Context:
    """Repository settings and terminal state belonging to one invocation.

    Derived paths always follow repo_root and manifest_name. A downstream
    catalog can reuse main() without changing another invocation's settings.
    """

    repo_root: Path = DEFAULT_REPO_ROOT
    manifest_name: str = DEFAULT_MANIFEST_NAME
    prog: str = DEFAULT_PROG
    brand: str = DEFAULT_BRAND
    colors: dict[str, str] = field(
        default_factory=lambda: dict.fromkeys(("green", "yellow", "red", "cyan", "dim", "reset"), "")
    )
    use_emoji: bool = False

    def __post_init__(self):
        self.repo_root = Path(self.repo_root).resolve()

    @property
    def manifest(self):
        return self.repo_root / self.manifest_name

    @property
    def plugins_dir(self):
        return self.repo_root / "plugins"

    @property
    def rules_dir(self):
        return self.repo_root / "rules"

    @property
    def claude_marketplace(self):
        return self.repo_root / ".claude-plugin" / "marketplace.json"

    @property
    def trae_marketplace(self):
        return self.repo_root / ".trae-plugin" / "marketplace.json"


def cli_name(ctx: Context):
    """Return the path-form CLI name used in generated provenance text.

    ``ctx.prog`` is the bare program name (``agentry.py``); generated artifacts and
    the ``generate --check`` hint refer to it by its in-repo path, so a
    downstream wrapper named ``downstream.py`` yields ``scripts/downstream.py``.
    """
    return f"scripts/{ctx.prog}"


def manifest_label(ctx: Context):
    """Return the active manifest filename (e.g. ``agentry.json``).

    Derived from the context's manifest path so generated provenance text and
    error messages name the manifest a downstream wrapper actually loaded.
    """
    return ctx.manifest.name


COMPONENTS = ("skills", "agents", "commands", "rules")


COMPONENT_CHOICES = COMPONENTS + ("all",)


COMPONENT_TITLE = {"rules": "Rules", "skills": "Skills", "agents": "Agents", "commands": "Commands"}


FILE_REPORT_TAGS = {"missing", "synced", "stale"}


PLUGIN_REPORT_TAGS = {
    "unknown",
    "added",
    "installed",
    "missing",
    "absent",
    "kept",
    "skipped",
    "failed",
}


PLUGIN_INSTALL_ACTION_TAGS = {"would install", "installed", "would add", "added"}


PLUGIN_REMOVE_ACTION_TAGS = {"would remove", "removed"}


# Component destinations relative to project root or home for global scope.
TOOL_TARGETS = {
    "claude": {
        "skills": ".claude/skills",
        "agents": ".claude/agents",
        "commands": ".claude/commands",
        "rules": ".claude/rules",
    },
    "trae": {
        "skills": ".trae/skills",
        "agents": ".trae/agents",
        "commands": ".trae/commands",
        "rules": ".trae/rules",
    },
}


# Resolve these executables on PATH at call time; invoke them without a shell.
TOOL_BINARIES = {"claude": "claude", "trae": "traecli"}


MARKETPLACE_REFRESH_COMMANDS = {
    "claude": "claude plugin marketplace update {name}",
    "trae": "traecli plugin marketplace upgrade {name}",
}


ACTION_STATES = ("missing", "copied-stale", "stale-link")


SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def load_manifest(ctx: Context):
    try:
        return json.loads(ctx.manifest.read_text(encoding="utf-8"))
    except FileNotFoundError:
        sys.exit(f"error: manifest not found at {ctx.manifest}")
    except json.JSONDecodeError as exc:
        sys.exit(f"error: invalid JSON in {ctx.manifest}: {exc}")


def load_plugins(ctx: Context):
    return load_manifest(ctx).get("plugins", [])


def plugin_selection_label(plugin_names):
    """Return a compact human label for the current plugin selection."""
    if not plugin_names:
        return "all"
    if isinstance(plugin_names, str):
        return plugin_names
    return ", ".join(dict.fromkeys(plugin_names))


def select_plugins(plugins, plugin_names):
    if not plugin_names:
        return plugins
    if isinstance(plugin_names, str):
        plugin_names = [plugin_names]

    requested = list(dict.fromkeys(plugin_names))
    available = {p.get("name") for p in plugins}
    unknown = [name for name in requested if name not in available]
    if unknown:
        names = ", ".join(p.get("name", "?") for p in plugins)
        quoted = ", ".join(f"'{name}'" for name in unknown)
        sys.exit(f"error: unknown plugin(s) {quoted}. Available: {names}")

    requested_set = set(requested)
    return [p for p in plugins if p.get("name") in requested_set]


def validate_path_fragment(value, label, *, allow_nested):
    """Return ``value`` after rejecting absolute or parent-traversing paths."""
    if not isinstance(value, str) or not value:
        sys.exit(f"error: unsafe {label}: {value!r}")
    path = Path(value)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        sys.exit(f"error: unsafe {label}: {value}")
    if not allow_nested and (len(path.parts) != 1 or not SAFE_NAME_RE.fullmatch(value)):
        sys.exit(f"error: unsafe {label}: {value}")
    return value


def confined_path(base, rel_path, label):
    """Join ``rel_path`` under ``base`` and fail if the resolved path escapes."""
    root = base.resolve()
    candidate = (base / rel_path).resolve()
    if candidate != root and root not in candidate.parents:
        sys.exit(f"error: {label} escapes {base}: {rel_path}")
    return candidate


def confined_leaf_path(base, rel_path, label):
    """Join a destination leaf under ``base`` without resolving the leaf itself."""
    path = base / rel_path
    root = base.resolve()
    parent = path.parent.resolve()
    if parent != root and root not in parent.parents:
        sys.exit(f"error: {label} escapes {base}: {rel_path}")
    return path


def plugin_component_entries(ctx: Context, plugin, components):
    """Yield (component, source, relative-destination) entries for one plugin."""
    plugin_name = validate_path_fragment(plugin["name"], "plugin name", allow_nested=False)
    if "skills" in components:
        for skill in plugin.get("skills", []):
            skill_name = validate_path_fragment(skill, "skill name", allow_nested=False)
            yield "skills", ctx.plugins_dir / plugin_name / "skills" / skill_name, skill_name
    if "agents" in components:
        for agent in plugin.get("agents", []):
            agent_name = validate_path_fragment(agent, "agent name", allow_nested=False)
            yield (
                "agents",
                ctx.plugins_dir / plugin_name / "agents" / f"{agent_name}.md",
                f"{agent_name}.md",
            )
    if "commands" in components:
        for command in plugin.get("commands", []):
            command_name = validate_path_fragment(command, "command name", allow_nested=False)
            yield (
                "commands",
                ctx.plugins_dir / plugin_name / "commands" / f"{command_name}.md",
                f"{command_name}.md",
            )
    if "rules" in components:
        for rule in plugin.get("rules", []):
            rule_path = validate_path_fragment(rule, "rule path", allow_nested=True)
            yield "rules", ctx.rules_dir / rule_path, rule_path


def plan_copies(ctx: Context, plugins, components):
    """Return a list of (component, src_path, rel_dest) tuples to install."""
    jobs = []
    seen = set()
    for plugin in plugins:
        for component, src, rel_dest in plugin_component_entries(ctx, plugin, components):
            key = (component, rel_dest)
            if key not in seen:
                seen.add(key)
                jobs.append((component, src, rel_dest))
    return jobs


def component_selection(component_args):
    """Expand optional --component values into the component set to report."""
    if component_args and "all" in component_args:
        return set(COMPONENTS)
    return set(component_args) if component_args else set(COMPONENTS)
