# Agentry additions

These additions supplement the official Agent Skills specification and authoring guides. Requirements apply when using this skill, subject to the user's and project's instructions. Preferences allow task-specific judgment. Neither category changes the official format.

## Requirements

### Name the capability

Use a capability or activity name such as `code-review`, or a topic name such as `git-workflow`. Reserve actor-role names such as `code-reviewer` for subagents. This distinction helps users and agents identify which kind of extension they are selecting.

This is an Agentry naming convention. A role name can still satisfy the official name syntax.

### Make additional constraints explicit

When adding a restriction beyond official guidance, state its scope, whether it is required or preferred, and the concrete problem it addresses. Retain it only when that benefit justifies the extra constraint. This keeps project-specific choices from becoming unexplained universal rules.

## Preferences

### Match instruction form to an observed problem

When a known failure needs more guidance, consider the following forms:

| Known problem                                      | Suggested addition                                                      |
| -------------------------------------------------- | ----------------------------------------------------------------------- |
| An agent skips a rule it already understands       | A focused prohibition with a short self-check for the observed shortcut |
| An output buries the result or has the wrong shape | A positive output contract stating what to include and in what order    |
| An output omits a required element                 | An explicit slot in the output template                                 |
| An instruction is applied in the wrong situation   | A condition tied to an observable fact                                  |

The official guides already recommend templates, checklists, and conditional resource loading. This mapping helps choose among those techniques for a specific problem; it does not require adding all of them. Explain non-obvious choices briefly so the agent can apply them beyond the example.

### Keep terminology stable

Prefer one term for each concept throughout the package. Explain necessary aliases where they are introduced. Stable terms reduce ambiguity between instructions, templates, and script arguments.
