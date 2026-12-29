"""Tests for downstream maintenance behavior."""

import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from helpers import (
    SCRIPT,
    _FakeRepo,
    cli,
    core,
)


class EntryPointIsolationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self._remove_vendor_modules)

    def _remove_vendor_modules(self):
        # Imported packages stay cached until explicitly removed, even after
        # their temporary checkout has been deleted.
        for name, module in list(sys.modules.items()):
            path = getattr(module, "__file__", None)
            if path and Path(path).resolve().is_relative_to(self.tmp):
                del sys.modules[name]

    def _copy_checkout(self, name):
        root = self.tmp / name
        root.mkdir()
        repo = _FakeRepo(root)
        repo.manifest_dict["name"] = name
        repo.manifest_path.write_text(json.dumps(repo.manifest_dict), encoding="utf-8")
        scripts = root / "scripts"
        scripts.mkdir()
        shutil.copy2(SCRIPT, scripts / "agentry.py")
        shutil.copytree(
            SCRIPT.parent / "agentry_lib", scripts / "agentry_lib", ignore=shutil.ignore_patterns("__pycache__")
        )
        return scripts / "agentry.py"

    def _load_entry(self, entry):
        spec = importlib.util.spec_from_file_location("vendor_entry", entry)
        module = importlib.util.module_from_spec(spec)
        original_path = sys.path[:]
        spec.loader.exec_module(module)
        self.assertEqual(sys.path, original_path)
        return module

    def test_two_checkouts_use_their_own_default_manifests(self):
        first = self._load_entry(self._copy_checkout("catalog-a"))
        second_entry = self._copy_checkout("catalog-b")
        second = self._load_entry(second_entry)
        # Loading the same entry again must also preserve its default root.
        repeated = self._load_entry(second_entry)
        for module, expected in [(first, "catalog-a"), (second, "catalog-b"), (repeated, "catalog-b")]:
            with self.subTest(catalog=expected):
                output = io.StringIO()
                with redirect_stdout(output):
                    rv = module.main(["inventory", "--json", "--color", "never"])
                self.assertEqual(rv, 0)
                self.assertEqual(json.loads(output.getvalue())["name"], expected)

    def test_two_checkouts_generate_only_under_their_own_roots(self):
        first_entry = self._copy_checkout("catalog-a")
        first = self._load_entry(first_entry)
        second_entry = self._copy_checkout("catalog-b")
        second = self._load_entry(second_entry)
        first_root = first_entry.parent.parent
        second_root = second_entry.parent.parent
        with redirect_stdout(io.StringIO()):
            self.assertEqual(first.main(["generate"]), 0)
        before = {p.relative_to(first_root): p.read_bytes() for p in first_root.rglob("*.json")}
        self.assertFalse((second_root / ".trae-plugin").exists())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(second.main(["generate"]), 0)
        self.assertEqual(before, {p.relative_to(first_root): p.read_bytes() for p in first_root.rglob("*.json")})
        for tool in ("claude", "trae"):
            generated = json.loads((second_root / f".{tool}-plugin" / "marketplace.json").read_text(encoding="utf-8"))
            self.assertEqual(generated["name"], "catalog-b")

    def test_explicit_root_keeps_each_checkouts_implementation(self):
        entries = [self._copy_checkout("catalog-a"), self._copy_checkout("catalog-b")]
        for entry, brand in zip(entries, ["First Engine", "Second Engine"]):
            settings = entry.parent / "agentry_lib" / "core.py"
            settings.write_text(
                settings.read_text(encoding="utf-8").replace('DEFAULT_BRAND = "Agentry"', f'DEFAULT_BRAND = "{brand}"'),
                encoding="utf-8",
            )
        engines = [self._load_entry(entry) for entry in entries]
        for engine, brand in zip(engines, ["First Engine", "Second Engine"]):
            with self.subTest(brand=brand):
                output = io.StringIO()
                with redirect_stdout(output), self.assertRaises(SystemExit) as cm:
                    engine.main(["--help"], repo_root=self.tmp)
                self.assertEqual(cm.exception.code, 0)
                self.assertIn(brand + " maintenance CLI.", output.getvalue())

    def test_failed_import_can_retry_without_reusing_partial_modules(self):
        first = self._load_entry(self._copy_checkout("catalog-a"))
        entry = self._copy_checkout("catalog-b")
        implementation = entry.parent / "agentry_lib" / "cli.py"
        original = implementation.read_text(encoding="utf-8")
        implementation.write_text('from . import core\nraise RuntimeError("broken vendor")\n', encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "broken vendor"):
            self._load_entry(entry)

        implementation.write_text(original, encoding="utf-8")
        settings = entry.parent / "agentry_lib" / "core.py"
        settings.write_text(
            settings.read_text(encoding="utf-8").replace(
                'DEFAULT_BRAND = "Agentry"', 'DEFAULT_BRAND = "Recovered Engine"'
            ),
            encoding="utf-8",
        )
        recovered = self._load_entry(entry)
        for engine, brand in [(first, "Agentry"), (recovered, "Recovered Engine")]:
            with self.subTest(brand=brand):
                output = io.StringIO()
                with redirect_stdout(output), self.assertRaises(SystemExit) as cm:
                    engine.main(["--help"])
                self.assertEqual(cm.exception.code, 0)
                self.assertIn(brand + " maintenance CLI.", output.getvalue())


class DownstreamSeamTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        # A fixture catalog whose manifest is intentionally NOT named
        # agentry.json, so a path leak back to the default manifest would fail.
        self.repo = _FakeRepo(self.tmp)
        self.manifest_name = "downstream.json"
        self.repo.manifest_path.rename(self.tmp / self.manifest_name)
        self.project = self.tmp / "project"
        self.project.mkdir()
        self._orig_argv = sys.argv[:]
        self._default_root = core.DEFAULT_REPO_ROOT

    def tearDown(self):
        sys.argv = self._orig_argv
        self._tmp.cleanup()

    def _run(self, *argv):
        """Run main() against the fixture catalog, swallowing stdout."""
        with redirect_stdout(io.StringIO()):
            return cli.main(
                list(argv),
                repo_root=self.tmp,
                manifest_name=self.manifest_name,
            )

    def test_generate_reads_injected_manifest_not_agentry_json(self):
        # No agentry.json exists in the fixture; generate must read the injected
        # manifest and write packaging under the injected root, not the submodule
        # dir.
        self.assertFalse((self.tmp / "agentry.json").exists())
        rv = self._run("generate")
        self.assertEqual(rv, 0)
        self.assertTrue((self.tmp / ".claude-plugin" / "marketplace.json").exists())
        self.assertTrue((self.tmp / ".trae-plugin" / "marketplace.json").exists())
        # The generated catalog reflects the fixture manifest's name.
        data = json.loads((self.tmp / ".trae-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(data["name"], self.repo.manifest_dict["name"])

    def test_install_writes_under_injected_root(self):
        rv = self._run(
            "install",
            "--tool",
            "trae",
            "--plugin",
            "a",
            "--component",
            "rules",
            "--yes",
            "--defaults",
            "--project-dir",
            str(self.project),
            "--color",
            "never",
        )
        self.assertEqual(rv, 0)
        self.assertTrue((self.project / ".trae" / "rules" / "code-quality" / "a.md").exists())

    def test_default_main_after_injected_run_resets_to_agentry_checkout(self):
        self._run("generate")
        report = self._inventory()
        expected = json.loads((self._default_root / "agentry.json").read_text(encoding="utf-8"))
        self.assertEqual(report["name"], expected["name"])
        self.assertEqual([p["name"] for p in report["plugins"]], [p["name"] for p in expected["plugins"]])

    def _inventory(self, **settings):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rv = cli.main(["inventory", "--json", "--color", "never"], **settings)
        self.assertEqual(rv, 0)
        return json.loads(buf.getvalue())

    def test_default_main_still_targets_agentry_checkout(self):
        sys.argv = ["agentry.py", "inventory", "--json", "--color", "never"]
        buf = io.StringIO()
        with redirect_stdout(buf):
            rv = cli.main()
        self.assertEqual(rv, 0)
        expected = json.loads((self._default_root / "agentry.json").read_text(encoding="utf-8"))
        self.assertEqual(json.loads(buf.getvalue())["name"], expected["name"])

    def test_inject_root_only_uses_default_manifest_name(self):
        default_manifest = self.tmp / "agentry.json"
        default_manifest.write_text((self.tmp / self.manifest_name).read_text(encoding="utf-8"), encoding="utf-8")
        report = self._inventory(repo_root=self.tmp)
        self.assertEqual(report["name"], self.repo.manifest_dict["name"])

    def test_inject_manifest_name_only_targets_default_root(self):
        with self.assertRaises(SystemExit) as cm:
            cli.main(["inventory"], manifest_name="other.json")
        self.assertIn(str(self._default_root / "other.json"), str(cm.exception))

    def test_prog_kwarg_sets_help_program_name(self):
        # The downstream program name must propagate into the usage/prog line.
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit):
            cli.main(["--help"], repo_root=self.tmp, manifest_name=self.manifest_name, prog="downstream")
        out = buf.getvalue()
        self.assertIn("usage: downstream", out)
        self.assertNotIn("agentry.py", out)

    def test_default_prog_is_agentry_py(self):
        # prog defaults to agentry.py in the usage line even when the manifest
        # name (which legitimately appears elsewhere in help) differs.
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit):
            cli.main(["--help"], repo_root=self.tmp, manifest_name=self.manifest_name)
        out = buf.getvalue()
        self.assertIn("usage: agentry.py", out)
        self.assertNotIn("usage: downstream", out)

    def test_brand_kwarg_sets_help_banner_and_run_header(self):
        # The downstream brand must replace "Agentry" in the help banner and in
        # the install/status/uninstall run-header title.
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit):
            cli.main(
                ["--help"],
                repo_root=self.tmp,
                manifest_name=self.manifest_name,
                prog="downstream.py",
                brand="Downstream",
            )
        help_out = buf.getvalue()
        self.assertIn("Downstream maintenance CLI.", help_out)
        self.assertNotIn("Agentry maintenance CLI.", help_out)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rv = cli.main(
                ["status", "--tool", "trae", "--defaults", "--project-dir", str(self.project), "--color", "never"],
                repo_root=self.tmp,
                manifest_name=self.manifest_name,
                prog="downstream.py",
                brand="Downstream",
            )
        header = buf.getvalue()
        self.assertEqual(rv, 1)  # fresh project: everything missing -> drift
        self.assertIn("Downstream — trae,", header)
        self.assertNotIn("Agentry — trae,", header)

    def test_default_brand_keeps_agentry_in_help_and_header(self):
        # With brand defaulted, help/header text stays "Agentry" even for an
        # injected downstream root, preserving Agentry's own output.
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit):
            cli.main(["--help"], repo_root=self.tmp, manifest_name=self.manifest_name)
        self.assertIn("Agentry maintenance CLI.", buf.getvalue())

    def test_generate_help_names_downstream_manifest(self):
        # The generate subcommand help must name the active manifest filename.
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit):
            cli.main(["generate", "--help"], repo_root=self.tmp, manifest_name=self.manifest_name, prog="downstream.py")
        out = buf.getvalue()
        self.assertIn("Regenerate per-tool packaging from downstream.json.", out)
        self.assertNotIn("agentry.json", out)

    def test_explicit_argv_overrides_sys_argv(self):
        # An explicit argv list must win over a poisoned sys.argv.
        sys.argv = ["agentry.py", "this-would-error"]
        rv = self._run("inventory", "--color", "never")
        self.assertEqual(rv, 0)

    def test_sequential_calls_keep_catalog_and_color_settings_independent(self):
        first = io.StringIO()
        with redirect_stdout(first):
            self.assertEqual(
                cli.main(
                    ["inventory", "--color", "always"],
                    repo_root=self.tmp,
                    manifest_name=self.manifest_name,
                    prog="first.py",
                    brand="First",
                ),
                0,
            )
        self.assertIn("\033[", first.getvalue())

        second_root = self.tmp / "second"
        second_root.mkdir()
        second_repo = _FakeRepo(second_root)
        second_repo.manifest_dict["name"] = "second-catalog"
        second_repo.manifest_path.write_text(json.dumps(second_repo.manifest_dict), encoding="utf-8")
        second = io.StringIO()
        with redirect_stdout(second):
            self.assertEqual(cli.main(["inventory", "--color", "never"], repo_root=second_root), 0)
        self.assertIn("second-catalog", second.getvalue())
        self.assertNotIn("Inventory: " + self.repo.manifest_dict["name"], second.getvalue())
        self.assertNotIn("\033[", second.getvalue())

    def test_entry_point_loads_by_file_path_without_changing_sys_path(self):
        original_path = sys.path[:]
        spec = importlib.util.spec_from_file_location("downstream_agentry", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(sys.path, original_path)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rv = module.main(["inventory", "--json"], repo_root=self.tmp, manifest_name=self.manifest_name)
        self.assertEqual(rv, 0)
        self.assertEqual(json.loads(buf.getvalue())["name"], self.repo.manifest_dict["name"])

    def test_vendored_entry_point_runs_from_an_unrelated_working_directory(self):
        vendor = self.tmp / "vendor" / "scripts"
        vendor.mkdir(parents=True)
        shutil.copy2(SCRIPT, vendor / "agentry.py")
        shutil.copytree(
            SCRIPT.parent / "agentry_lib", vendor / "agentry_lib", ignore=shutil.ignore_patterns("__pycache__")
        )
        # Isolated Python proves the wrapper finds its sibling package without
        # help from the checkout's cwd, PYTHONPATH, or cached imports.
        code = """
import importlib.util
import sys
spec = importlib.util.spec_from_file_location("vendor_agentry", sys.argv[1])
module = importlib.util.module_from_spec(spec)
original_path = sys.path[:]
spec.loader.exec_module(module)
assert sys.path == original_path
sys.exit(module.main(
    ["generate"], repo_root=sys.argv[2], manifest_name="downstream.json",
    prog="downstream.py", brand="Downstream",
))
"""
        result = subprocess.run(
            [sys.executable, "-I", "-c", code, str(vendor / "agentry.py"), str(self.tmp)],
            cwd=self.project,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        generated = json.loads((self.tmp / ".trae-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(generated["name"], self.repo.manifest_dict["name"])
        self.assertIn("scripts/downstream.py", generated["$generated"])
        self.assertFalse((vendor.parent / ".trae-plugin").exists())

    def test_cli_entry_point_uses_checkout_manifest_from_another_directory(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "inventory", "--json", "--color", "never"],
            cwd=self.project,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = json.loads((self._default_root / "agentry.json").read_text(encoding="utf-8"))
        self.assertEqual(json.loads(result.stdout)["name"], expected["name"])

    def test_generate_output_confinement_uses_injected_root(self):
        # Prove the write_or_check escape guard re-anchors to the INJECTED root.
        # A static "../.." rule path would be rejected earlier by
        # validate_path_fragment and never reach the output guard, so instead
        # symlink the skill's references/ dir to a location outside the injected
        # root: the rule path stays a valid fragment, but the resolved write
        # destination escapes, which only write_or_check (using the context root) can
        # catch. The fixture manifest already declares
        # skillReferences {"skill-one": ["code-quality/a.md"]}.
        escape_dir = self.tmp.parent
        refs = self.tmp / "plugins" / "a" / "skills" / "skill-one" / "references"
        refs.symlink_to(escape_dir, target_is_directory=True)
        with self.assertRaises(SystemExit) as cm:
            self._run("generate")
        self.assertIn("escapes", str(cm.exception))
        # Nothing was written through the escaping symlink.
        self.assertFalse((escape_dir / "a.md").exists())

    def test_missing_injected_manifest_aborts_with_manifest_error(self):
        (self.tmp / self.manifest_name).unlink()
        with self.assertRaises(SystemExit) as cm:
            self._run("inventory")
        self.assertIn("manifest not found", str(cm.exception))

    # --- generated provenance text names the active manifest/CLI -------------
    # The seam threads repo_root/manifest_name/prog through path resolution AND
    # the human-facing text baked into generated artifacts, so a downstream
    # catalog's files point a maintainer at its own manifest/CLI rather than the
    # (read-only, submodule) agentry.json / scripts/agentry.py.

    def _generated_blobs(self):
        """Return every generated artifact's text after a downstream generate."""
        return {
            "trae": (self.tmp / ".trae-plugin" / "marketplace.json").read_text(encoding="utf-8"),
            "claude": (self.tmp / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"),
            "plugin": (self.tmp / "plugins" / "a" / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"),
            "skillref": (self.tmp / "plugins" / "a" / "skills" / "skill-one" / "references" / "a.md").read_text(
                encoding="utf-8"
            ),
        }

    def _generate(self, *argv, prog="downstream.py"):
        """Run generate against the fixture as a downstream catalog named ``prog``."""
        buf = io.StringIO()
        with redirect_stdout(buf):
            rv = cli.main(list(argv), repo_root=self.tmp, manifest_name=self.manifest_name, prog=prog)
        return rv, buf.getvalue()

    def test_generated_text_names_downstream_manifest_and_cli(self):
        # The $generated banner (both marketplaces) and the skillReferences note
        # must name the injected manifest filename and downstream CLI path.
        rv, _ = self._generate("generate")
        self.assertEqual(rv, 0)
        blobs = self._generated_blobs()
        self.assertEqual(
            json.loads(blobs["trae"])["$generated"],
            "GENERATED from downstream.json by 'scripts/downstream.py generate trae'. Do not edit by hand.",
        )
        self.assertEqual(
            json.loads(blobs["claude"])["$generated"],
            "GENERATED from downstream.json by 'scripts/downstream.py generate claude'. Do not edit by hand.",
        )
        self.assertIn("by 'scripts/downstream.py generate'", blobs["skillref"])

    def test_generated_text_never_leaks_agentry_literals(self):
        # The negative guard: no generated artifact may reference Agentry's own
        # manifest filename or CLI path when a downstream catalog generated it.
        self._generate("generate")
        for label, blob in self._generated_blobs().items():
            self.assertNotIn("agentry.json", blob, f"agentry.json leaked into {label}")
            self.assertNotIn("scripts/agentry.py", blob, f"scripts/agentry.py leaked into {label}")

    def test_check_message_names_downstream_cli(self):
        # The `generate --check` "out of date" hint must point at the downstream
        # CLI so a maintainer runs the right command to refresh packaging.
        self._generate("generate")
        trae = self.tmp / ".trae-plugin" / "marketplace.json"
        trae.write_text(trae.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        rv, out = self._generate("generate", "--check")
        self.assertEqual(rv, 1)
        self.assertIn("run 'scripts/downstream.py generate'", out)
        self.assertNotIn("scripts/agentry.py", out)

    def test_default_prog_keeps_agentry_cli_in_generated_text(self):
        # With prog defaulted, generated text uses scripts/agentry.py while the
        # manifest name still follows the injected manifest: proves the manifest
        # label derives from the manifest path and the CLI name from prog, independently.
        self._generate("generate", prog=core.DEFAULT_PROG)
        self.assertEqual(
            json.loads((self.tmp / ".trae-plugin" / "marketplace.json").read_text(encoding="utf-8"))["$generated"],
            "GENERATED from downstream.json by 'scripts/agentry.py generate trae'. Do not edit by hand.",
        )
