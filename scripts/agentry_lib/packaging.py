"""Generated marketplaces, plugin metadata, and skill references."""

import json
import sys
from pathlib import Path

from . import core, terminal
from .core import Context


def generated_note(ctx: Context, tool):
    return f"GENERATED from {core.manifest_label(ctx)} by '{core.cli_name(ctx)} generate {tool}'. Do not edit by hand."


def serialize(data):
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def write_or_check(ctx: Context, path, content, check, changed):
    root = ctx.repo_root.resolve()
    path = path.resolve()
    if path != root and root not in path.parents:
        sys.exit(f"error: generated output escapes {ctx.repo_root}: {path}")
    existing = path.read_text(encoding="utf-8") if path.exists() else None
    if existing == content:
        return
    rel = path.relative_to(root)
    changed.append(str(rel))
    if check:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    print(f"wrote: {rel}")


def build_claude_marketplace(ctx: Context, manifest):
    catalog = {
        "$schema": "https://json.schemastore.org/claude-code-marketplace.json",
        "$generated": generated_note(ctx, "claude"),
        "name": manifest["name"],
        "description": manifest.get("description", ""),
    }
    if "version" in manifest:
        catalog["version"] = manifest["version"]
    catalog["owner"] = manifest.get("owner", {})
    catalog["metadata"] = {"pluginRoot": "./plugins"}
    catalog["plugins"] = []
    for plugin in manifest["plugins"]:
        plugin_name = core.validate_path_fragment(plugin["name"], "plugin name", allow_nested=False)
        entry = {
            "name": plugin_name,
            "source": f"./{plugin_name}",
            "description": plugin.get("description", ""),
        }
        if "version" in plugin:
            entry["version"] = plugin["version"]
        if "category" in plugin:
            entry["category"] = plugin["category"]
        if plugin.get("keywords"):
            entry["keywords"] = plugin["keywords"]
        catalog["plugins"].append(entry)
    return catalog


def build_claude_plugin_manifest(ctx: Context, manifest, plugin):
    plugin_name = core.validate_path_fragment(plugin["name"], "plugin name", allow_nested=False)
    out = {
        "$generated": generated_note(ctx, "claude"),
        "name": plugin_name,
        "description": plugin.get("description", ""),
    }
    if "version" in plugin:
        out["version"] = plugin["version"]
    if "owner" in manifest:
        out["author"] = manifest["owner"]
    for key in ("homepage", "repository", "license"):
        if key in manifest:
            out[key] = manifest[key]
    return out


def owner_string(manifest):
    """Trae's owner field is a string; derive it from the manifest owner."""
    owner = manifest.get("owner")
    if isinstance(owner, dict):
        return owner.get("name", "")
    return owner or ""


def build_trae_marketplace(ctx: Context, manifest):
    catalog = {
        "$generated": generated_note(ctx, "trae"),
        "name": manifest["name"],
        "owner": owner_string(manifest),
        "plugins": [],
    }
    for plugin in manifest["plugins"]:
        plugin_name = core.validate_path_fragment(plugin["name"], "plugin name", allow_nested=False)
        entry = {
            "name": plugin_name,
            "description": plugin.get("description", ""),
        }
        if "version" in plugin:
            entry["version"] = plugin["version"]
        entry["source"] = f"./plugins/{plugin_name}"
        catalog["plugins"].append(entry)
    return catalog


def generate_claude(ctx: Context, manifest, check, changed):
    write_or_check(ctx, ctx.claude_marketplace, serialize(build_claude_marketplace(ctx, manifest)), check, changed)
    for plugin in manifest["plugins"]:
        plugin_name = core.validate_path_fragment(plugin["name"], "plugin name", allow_nested=False)
        path = ctx.plugins_dir / plugin_name / ".claude-plugin" / "plugin.json"
        write_or_check(ctx, path, serialize(build_claude_plugin_manifest(ctx, manifest, plugin)), check, changed)


def generate_trae(ctx: Context, manifest, check, changed):
    write_or_check(ctx, ctx.trae_marketplace, serialize(build_trae_marketplace(ctx, manifest)), check, changed)


def strip_frontmatter(text):
    """Drop a leading YAML frontmatter block (--- ... ---) from rule content.

    A rule's frontmatter carries tool-specific load directives that are
    meaningless inside a skill reference, so the derived copy embeds the body
    only. Returns the text unchanged when there is no frontmatter.
    """
    if not text.startswith("---\n"):
        return text
    end = text.find("\n---\n", 4)
    if end == -1:
        return text
    return text[end + len("\n---\n") :].lstrip("\n")


EXCLUDE_BEGIN = "<!-- skill-reference:exclude:begin -->"


EXCLUDE_END = "<!-- skill-reference:exclude:end -->"


def strip_excluded_blocks(text):
    """Remove every ``EXCLUDE_BEGIN``..``EXCLUDE_END`` block from rule content.

    Markers must be paired; an unterminated begin marker is a content error, so
    fail loudly rather than guess where the block ends. Returns the text
    unchanged when no markers are present.
    """
    while EXCLUDE_BEGIN in text:
        start = text.index(EXCLUDE_BEGIN)
        close = text.find(EXCLUDE_END, start)
        if close == -1:
            sys.exit(f"error: unterminated '{EXCLUDE_BEGIN}' (missing '{EXCLUDE_END}')")
        text = text[:start].rstrip("\n") + "\n\n" + text[close + len(EXCLUDE_END) :].lstrip("\n")
    return text.rstrip("\n") + "\n"


def build_skill_reference(ctx: Context, rule_rel):
    """Build the derived skill-reference content for a canonical rule path.

    Strips the rule's frontmatter (tool-specific load directives) and any
    marker-fenced exclude blocks (maintainer-only prose), leaving the portable
    body, then prepends a note pointing back to the canonical source.
    """
    rule_path = core.validate_path_fragment(rule_rel, "skillReferences rule path", allow_nested=True)
    src = core.confined_path(ctx.rules_dir, rule_path, "skillReferences rule path")
    if not src.exists():
        sys.exit(f"error: skillReferences rule not found: {src}")
    note = (
        f"<!-- GENERATED from rules/{rule_path} by '{core.cli_name(ctx)} generate'. "
        "Do not edit by hand; edit the canonical rule. -->\n\n"
    )
    body = strip_excluded_blocks(strip_frontmatter(src.read_text(encoding="utf-8")))
    return note + body


def generate_skill_references(ctx: Context, manifest, check, changed):
    """Materialize each plugin's skillReferences into the skill's references/.

    The mapping in agentry.json associates a skill with canonical rule paths;
    this embeds a derived copy so the reference travels with the (copied)
    plugin, while the rule stays the single source of truth under rules/.
    """
    for plugin in manifest["plugins"]:
        plugin_name = core.validate_path_fragment(plugin["name"], "plugin name", allow_nested=False)
        for skill, rules in plugin.get("skillReferences", {}).items():
            skill_name = core.validate_path_fragment(skill, "skill name", allow_nested=False)
            for rule_rel in rules:
                rule_path = core.validate_path_fragment(rule_rel, "skillReferences rule path", allow_nested=True)
                dest = ctx.plugins_dir / plugin_name / "skills" / skill_name / "references" / Path(rule_path).name
                write_or_check(ctx, dest, build_skill_reference(ctx, rule_rel), check, changed)


def check_plugin_readmes(ctx: Context, manifest, missing):
    """Require each declared plugin to have a root README.md."""
    for plugin in manifest["plugins"]:
        plugin_name = core.validate_path_fragment(plugin["name"], "plugin name", allow_nested=False)
        readme = ctx.plugins_dir / plugin_name / "README.md"
        if not readme.is_file():
            missing.append(str(readme.relative_to(ctx.repo_root)))


def check_generated_packaging(ctx: Context, manifest, targets):
    """Return generated files that differ from the manifest-derived output."""
    changed = []
    for tool in targets:
        if tool == "claude":
            generate_claude(ctx, manifest, check=True, changed=changed)
        else:
            generate_trae(ctx, manifest, check=True, changed=changed)
    generate_skill_references(ctx, manifest, check=True, changed=changed)
    return changed


def cmd_generate(ctx: Context, args):
    """generate: regenerate Claude Code and/or Trae packaging from the manifest."""
    terminal.resolve_colors(ctx, args.color)
    manifest = core.load_manifest(ctx)
    targets = ("claude", "trae") if args.target == "all" else (args.target,)
    changed = []
    if args.check:
        changed = check_generated_packaging(ctx, manifest, targets)
    else:
        for tool in targets:
            if tool == "claude":
                generate_claude(ctx, manifest, check=False, changed=changed)
            else:
                generate_trae(ctx, manifest, check=False, changed=changed)
        # Derived skill references are tool-agnostic (identical content for
        # every tool), so generate them once regardless of the selected target.
        generate_skill_references(ctx, manifest, check=False, changed=changed)

    label = " + ".join(targets) if args.target == "all" else args.target
    if args.check:
        if changed:
            print(f"Out of date (run '{core.cli_name(ctx)} generate'):")
            for path in changed:
                print(f"  {path}")
            return 1
        print(f"{label} packaging is up to date.")
    elif not changed:
        print("Already up to date.")
    return 0


def cmd_validate(ctx: Context, args):
    """validate: run repository consistency checks."""
    terminal.resolve_colors(ctx, args.color)
    manifest = core.load_manifest(ctx)
    targets = ("claude", "trae")
    changed = check_generated_packaging(ctx, manifest, targets)
    missing = []
    check_plugin_readmes(ctx, manifest, missing)

    if changed or missing:
        if changed:
            print(f"Out of date (run '{core.cli_name(ctx)} generate'):")
            for path in changed:
                print(f"  {path}")
        if missing:
            print("Missing required plugin README files (author these manually):")
            for path in missing:
                print(f"  {path}")
        return 1
    print("Repository validation passed.")
    return 0
