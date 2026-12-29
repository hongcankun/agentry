"""Shared fixtures and imports for the stdlib maintenance CLI tests."""

import argparse
import json
import sys
from copy import deepcopy
from pathlib import Path

# unittest discovery adds this directory, rather than scripts/, to sys.path.
REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "agentry.py"
sys.path.insert(0, str(SCRIPT.parent))
try:
    from agentry_lib import checkout as checkout
    from agentry_lib import cli as cli
    from agentry_lib import core as core
    from agentry_lib import inventory as inventory
    from agentry_lib import marketplace as marketplace
    from agentry_lib import packaging as packaging
    from agentry_lib import terminal as terminal
finally:
    sys.path.pop(0)


TOY_PLUGIN_LIST = """\
✓ code-review@agentry
    From marketplace: agentry
    description: ...
✗ spellcheck@internal
    From local: /tmp/spellcheck
other-thing
"""


SAMPLE_MANIFEST = {
    "name": "agentry",
    "version": "1.2.3",
    "description": "Test plugins",
    "owner": {"name": "Example", "url": "https://example.invalid"},
    "repository": "https://github.com/example/agentry.git",
    "license": "MIT",
    "homepage": "https://example.invalid/agentry",
    "plugins": [
        {
            "name": "code-review",
            "version": "0.1.0",
            "description": "Review changes",
            "category": "quality",
            "keywords": ["review"],
            "skills": ["code-review"],
            "agents": ["code-reviewer"],
            "rules": ["code-quality/code-review.md", "code-quality/code-style.md"],
        },
        {
            "name": "git-workflow",
            "version": "0.0.5",
            "description": "Branch and commit helpers",
            "skills": ["git-workflow"],
            "rules": ["vcs/conventional-commits.md"],
        },
    ],
}


SAMPLE_MANIFEST_TWO = {
    "name": "test-agentry",
    "version": "0.1.0",
    "description": "Unit test manifest",
    "owner": "tester",
    "repository": "https://github.com/tester/test-agentry.git",
    "plugins": [
        {
            "name": "a",
            "description": "plugin a",
            "skills": ["skill-one"],
            "agents": ["agent-one"],
            "commands": ["command-one"],
            "rules": ["code-quality/a.md", "shared.md"],
        },
        {
            "name": "b",
            "description": "plugin b",
            "skills": ["skill-two"],
            "commands": [],
            "rules": ["shared.md"],
        },
    ],
}


def _make_namespace(**kwargs):
    """Build an argparse.Namespace, filling the bare minimum defaults."""
    ns = argparse.Namespace()
    ns.tool = kwargs.pop("tool", "trae")
    ns.plugin = kwargs.pop("plugin", None)
    ns.component = kwargs.pop("component", None)
    ns.global_scope = kwargs.pop("global_scope", False)
    ns.project_dir = kwargs.pop("project_dir", None)
    ns.defaults = kwargs.pop("defaults", True)
    ns.color = kwargs.pop("color", "never")
    ns.dry_run = kwargs.pop("dry_run", False)
    ns.force = kwargs.pop("force", False)
    ns.yes = kwargs.pop("yes", False)
    ns.symlink = kwargs.pop("symlink", False)
    ns.source = kwargs.pop("source", None)
    ns.status = kwargs.pop("status", False)
    for k, v in kwargs.items():
        setattr(ns, k, v)
    return ns


class _FakeRepo:
    """Create a tiny checkout with a manifest/plugins/rules tree."""

    def __init__(self, tmp: Path, manifest=None):
        self.root = tmp
        self.manifest_dict = deepcopy(SAMPLE_MANIFEST_TWO if manifest is None else manifest)
        self.manifest_path = self.root / "agentry.json"
        self.manifest_path.write_text(json.dumps(self.manifest_dict), encoding="utf-8")
        self.plugins_dir = self.root / "plugins"
        self.rules_dir = self.root / "rules"
        for plugin in self.manifest_dict["plugins"]:
            base = self.plugins_dir / plugin["name"]
            for skill in plugin.get("skills", []):
                skill_dir = base / "skills" / skill
                skill_dir.mkdir(parents=True, exist_ok=True)
                (skill_dir / "SKILL.md").write_text(f"# {skill}\n", encoding="utf-8")
            for agent in plugin.get("agents", []):
                agent_dir = base / "agents"
                agent_dir.mkdir(parents=True, exist_ok=True)
                (agent_dir / f"{agent}.md").write_text(f"# {agent}\n", encoding="utf-8")
            for command in plugin.get("commands", []):
                command_dir = base / "commands"
                command_dir.mkdir(parents=True, exist_ok=True)
                (command_dir / f"{command}.md").write_text(f"# {command}\n", encoding="utf-8")
            for rule in plugin.get("rules", []):
                p = self.rules_dir / rule
                p.parent.mkdir(parents=True, exist_ok=True)
                if not p.exists():
                    p.write_text(f"---\ndescription: rule {rule}\n---\n\n# {rule}\n\nbody\n", encoding="utf-8")
        # Skill references (used by generate_skill_references) only apply if
        # a plugin declares them; add a tiny one so the generator produces output.
        self.manifest_dict["plugins"][0]["skillReferences"] = {"skill-one": ["code-quality/a.md"]}
        self.manifest_path.write_text(json.dumps(self.manifest_dict), encoding="utf-8")
