python := ".venv/bin/python"

# List available maintenance tasks.
default:
    @just --list

# Install Python and Markdown development tools locally.
setup:
    python3 -m venv .venv
    "{{ python }}" -m pip install --upgrade "pip>=25.1"
    "{{ python }}" -m pip install --group dev
    npm --cache .npm-cache ci

_require-dev:
    @test -x "{{ python }}" || { echo "Missing development environment. Run: just setup" >&2; exit 1; }

# Check canonical Markdown and Python lint and formatting.
check-static: _require-dev
    npm run check:markdown
    "{{ python }}" -m ruff check scripts plugins
    "{{ python }}" -m ruff format --check scripts plugins

# Format canonical Markdown and apply safe Python lint fixes.
fix: _require-dev
    "{{ python }}" -m ruff check --fix scripts plugins
    "{{ python }}" -m ruff format scripts plugins
    npm run fix:markdown

# Regenerate packaging and derived skill references.
generate:
    python3 scripts/agentry.py generate

# Check manifest, generated files, and required plugin READMEs.
check-packaging:
    python3 scripts/agentry.py validate

# Run maintenance CLI tests.
check-tests:
    python3 -m unittest discover scripts/tests

# Measure maintenance scripts' branch coverage and write an HTML report.
check-coverage: _require-dev
    "{{ python }}" -m coverage run -m unittest discover scripts/tests
    "{{ python }}" -m coverage report
    "{{ python }}" -m coverage html

# Show the manifest-derived component inventory.
inventory:
    python3 scripts/agentry.py inventory --details

# Run all required repository checks.
check: check-static check-packaging check-tests check-coverage
