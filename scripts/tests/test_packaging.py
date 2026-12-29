"""Tests for packaging maintenance behavior."""

import json
import tempfile
import unittest
from pathlib import Path

from helpers import (
    SAMPLE_MANIFEST,
    _FakeRepo,
    _make_namespace,
    core,
    packaging,
    terminal,
)


class GenerationBuilderTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()

    def test_serialize_is_pretty_json_with_trailing_newline(self):
        self.assertEqual(packaging.serialize({"a": 1}), '{\n  "a": 1\n}\n')
        self.assertTrue(packaging.serialize({}).endswith("\n"))

    def test_owner_string_flattens_dict(self):
        self.assertEqual(packaging.owner_string({"owner": {"name": "E"}}), "E")
        self.assertEqual(packaging.owner_string({"owner": "plain"}), "plain")
        self.assertEqual(packaging.owner_string({}), "")

    def test_build_claude_marketplace_has_schema_and_plugins(self):
        catalog = packaging.build_claude_marketplace(self.ctx, SAMPLE_MANIFEST)
        self.assertEqual(catalog["name"], "agentry")
        self.assertEqual(catalog["version"], "1.2.3")
        self.assertEqual(catalog["metadata"]["pluginRoot"], "./plugins")
        names = [p["name"] for p in catalog["plugins"]]
        self.assertEqual(names, ["code-review", "git-workflow"])
        # Optional fields bubble through only when present.
        self.assertEqual(catalog["plugins"][0]["keywords"], ["review"])
        self.assertNotIn("keywords", catalog["plugins"][1])
        self.assertNotIn("category", catalog["plugins"][1])
        self.assertEqual(catalog["plugins"][0]["category"], "quality")

    def test_build_claude_plugin_manifest_inherits_author_and_urls(self):
        out = packaging.build_claude_plugin_manifest(self.ctx, SAMPLE_MANIFEST, SAMPLE_MANIFEST["plugins"][0])
        self.assertEqual(out["name"], "code-review")
        self.assertEqual(out["version"], "0.1.0")
        self.assertEqual(out["author"], SAMPLE_MANIFEST["owner"])
        self.assertEqual(out["repository"], SAMPLE_MANIFEST["repository"])
        self.assertEqual(out["homepage"], SAMPLE_MANIFEST["homepage"])
        self.assertEqual(out["license"], SAMPLE_MANIFEST["license"])

    def test_build_claude_plugin_manifest_no_owner(self):
        manifest_minus_owner = {k: v for k, v in SAMPLE_MANIFEST.items() if k != "owner"}
        out = packaging.build_claude_plugin_manifest(self.ctx, manifest_minus_owner, manifest_minus_owner["plugins"][0])
        self.assertNotIn("author", out)

    def test_build_trae_marketplace_uses_owner_string_and_path_source(self):
        catalog = packaging.build_trae_marketplace(self.ctx, SAMPLE_MANIFEST)
        self.assertEqual(catalog["owner"], "Example")
        self.assertEqual(catalog["plugins"][0]["source"], "./plugins/code-review")
        self.assertEqual(catalog["plugins"][1]["source"], "./plugins/git-workflow")

    def test_strip_frontmatter_noop_without_markers(self):
        text = "# Title\n\nBody\n"
        self.assertEqual(packaging.strip_frontmatter(text), text)

    def test_strip_frontmatter_drops_block_and_leading_newlines(self):
        text = "---\nkey: value\n---\n\n# Body\n"
        self.assertEqual(packaging.strip_frontmatter(text), "# Body\n")

    def test_strip_frontmatter_unterminated_noop(self):
        text = "---\nkey: value\n# Body\n"
        # Not a properly closed frontmatter block — text is returned unchanged.
        self.assertEqual(packaging.strip_frontmatter(text), text)

    def test_strip_excluded_blocks_drops_between_markers(self):
        body = (
            "# Title\n\nHello.\n\n"
            + packaging.EXCLUDE_BEGIN
            + "\nRelated stuff\n"
            + packaging.EXCLUDE_END
            + "\n\nMore.\n"
        )
        stripped = packaging.strip_excluded_blocks(body)
        self.assertIn("# Title", stripped)
        self.assertIn("Hello.", stripped)
        self.assertIn("More.", stripped)
        self.assertNotIn("Related stuff", stripped)
        self.assertNotIn(packaging.EXCLUDE_BEGIN, stripped)
        self.assertNotIn(packaging.EXCLUDE_END, stripped)
        # The output is normalized to a single trailing newline.
        self.assertTrue(stripped.endswith("\n"))
        self.assertFalse(stripped.endswith("\n\n"))

    def test_strip_excluded_blocks_unterminated_aborts(self):
        text = "body\n" + packaging.EXCLUDE_BEGIN + "\nnever closed\n"
        with self.assertRaises(SystemExit):
            packaging.strip_excluded_blocks(text)


class WriteOrCheckTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.ctx = core.Context(repo_root=self.tmp)

    def tearDown(self):
        self._tmp.cleanup()

    def test_writes_file_when_absent(self):
        dest = self.tmp / "a.json"
        changed = []
        packaging.write_or_check(self.ctx, dest, "{}", check=False, changed=changed)
        self.assertEqual(dest.read_text(encoding="utf-8"), "{}")
        self.assertEqual(changed, ["a.json"])

    def test_no_change_when_content_matches(self):
        dest = self.tmp / "a.json"
        dest.write_text("{}", encoding="utf-8")
        changed = []
        packaging.write_or_check(self.ctx, dest, "{}", check=False, changed=changed)
        self.assertEqual(changed, [])

    def test_check_mode_reports_drift_without_writing(self):
        dest = self.tmp / "a.json"
        dest.write_text("old", encoding="utf-8")
        changed = []
        packaging.write_or_check(self.ctx, dest, "new", check=True, changed=changed)
        # Content unchanged on disk, but drift is recorded.
        self.assertEqual(dest.read_text(encoding="utf-8"), "old")
        self.assertEqual(changed, ["a.json"])


class GenerationRoundTripTests(unittest.TestCase):
    def setUp(self):
        self.ctx = core.Context()
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = _FakeRepo(Path(self._tmp.name))
        self.ctx = core.Context(repo_root=self.repo.root)
        terminal.init_colors(self.ctx, False)

    def tearDown(self):
        terminal.init_colors(self.ctx, False)
        self._tmp.cleanup()

    def test_generate_claude_writes_marketplace_and_plugin_manifests(self):
        manifest = self.repo.manifest_dict
        changed = []
        packaging.generate_claude(self.ctx, manifest, check=False, changed=changed)
        marketplace_path = self.repo.root / ".claude-plugin" / "marketplace.json"
        self.assertTrue(marketplace_path.exists())
        data = json.loads(marketplace_path.read_text(encoding="utf-8"))
        self.assertEqual(data["name"], manifest["name"])
        # Every plugin gets a generated plugin.json.
        for plugin in manifest["plugins"]:
            p = self.repo.plugins_dir / plugin["name"] / ".claude-plugin" / "plugin.json"
            self.assertTrue(p.exists(), f"missing {p}")
            pd = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(pd["name"], plugin["name"])
            self.assertIn("GENERATED", pd.get("$generated", ""))

    def test_generate_claude_rejects_traversing_plugin_name(self):
        manifest = {
            **self.repo.manifest_dict,
            "plugins": [{"name": "../outside", "description": "bad"}],
        }
        with self.assertRaises(SystemExit):
            packaging.generate_claude(self.ctx, manifest, check=False, changed=[])
        self.assertFalse((self.repo.root.parent / "outside").exists())

    def test_generate_trae_writes_marketplace(self):
        manifest = self.repo.manifest_dict
        packaging.generate_trae(self.ctx, manifest, check=False, changed=[])
        p = self.repo.root / ".trae-plugin" / "marketplace.json"
        self.assertTrue(p.exists())
        data = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(data["owner"], "tester")
        self.assertEqual(data["plugins"][0]["source"], f"./plugins/{manifest['plugins'][0]['name']}")

    def test_build_skill_reference_strips_frontmatter_and_exclude_blocks(self):
        # Build a rule with frontmatter and an exclude block; verify both are gone.
        self.repo.rules_dir.joinpath("x.md").write_text(
            "---\nfoo: bar\n---\n\nhello\n\n<!-- skill-reference:exclude:begin -->\n"
            "secret\n<!-- skill-reference:exclude:end -->\n\nworld\n",
            encoding="utf-8",
        )
        text = packaging.build_skill_reference(self.ctx, "x.md")
        self.assertNotIn("foo: bar", text)
        self.assertNotIn("secret", text)
        self.assertIn("hello", text)
        self.assertIn("world", text)
        self.assertIn("GENERATED", text)

    def test_build_skill_reference_missing_rule_aborts(self):
        with self.assertRaises(SystemExit):
            packaging.build_skill_reference(self.ctx, "does/not/exist.md")

    def test_build_skill_reference_rejects_traversing_rule_path(self):
        with self.assertRaises(SystemExit):
            packaging.build_skill_reference(self.ctx, "../outside.md")

    def test_write_or_check_rejects_output_outside_repo(self):
        with self.assertRaises(SystemExit):
            packaging.write_or_check(self.ctx, self.repo.root.parent / "outside.json", "{}", check=False, changed=[])

    def test_generate_skill_references_materializes_derived_files(self):
        manifest = self.repo.manifest_dict
        packaging.generate_skill_references(self.ctx, manifest, check=False, changed=[])
        target = self.repo.plugins_dir / "a" / "skills" / "skill-one" / "references" / "a.md"
        self.assertTrue(target.exists())
        self.assertNotIn("foo: bar", target.read_text(encoding="utf-8"))

    def test_generate_skill_references_rejects_traversing_skill_name(self):
        manifest = {
            **self.repo.manifest_dict,
            "plugins": [
                {
                    "name": "a",
                    "description": "plugin a",
                    "skillReferences": {"../outside": ["code-quality/a.md"]},
                }
            ],
        }
        with self.assertRaises(SystemExit):
            packaging.generate_skill_references(self.ctx, manifest, check=False, changed=[])

    def test_check_plugin_readmes_reports_missing_manifest_plugin_readmes(self):
        changed = []
        packaging.check_plugin_readmes(self.ctx, self.repo.manifest_dict, changed)
        self.assertEqual(changed, ["plugins/a/README.md", "plugins/b/README.md"])

    def test_check_plugin_readmes_accepts_existing_manifest_plugin_readmes(self):
        for plugin in self.repo.manifest_dict["plugins"]:
            readme = self.repo.plugins_dir / plugin["name"] / "README.md"
            readme.write_text(f"# {plugin['name']}\n", encoding="utf-8")
        changed = []
        packaging.check_plugin_readmes(self.ctx, self.repo.manifest_dict, changed)
        self.assertEqual(changed, [])

    def test_cmd_generate_runs_end_to_end(self):
        ns = _make_namespace(target="all", check=False)
        # cmd_generate reads the context's manifest and writes under its root.
        rv = packaging.cmd_generate(self.ctx, ns)
        self.assertEqual(rv, 0)
        # Assert the files expected by the other tests are present.
        self.assertTrue((self.repo.root / ".claude-plugin" / "marketplace.json").exists())
        self.assertTrue((self.repo.root / ".trae-plugin" / "marketplace.json").exists())
