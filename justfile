# List available maintenance tasks.
default:
    @just --list

# Regenerate packaging and derived skill references.
generate:
    python3 scripts/agentry.py generate

# Check manifest, generated files, and required plugin READMEs.
check-packaging:
    python3 scripts/agentry.py validate

# Run maintenance CLI tests.
check-tests:
    python3 -m unittest discover scripts/tests

# Show the manifest-derived component inventory.
inventory:
    python3 scripts/agentry.py inventory --details

# Run all required repository checks.
check: check-packaging check-tests
