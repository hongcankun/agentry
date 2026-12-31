---
name: skill-creation
description: Create and improve Agent Skills following the official specification and guides, with Agentry's additional requirements and preferences. Use when creating a skill, turning a repeatable workflow into one, extending an existing skill, or reviewing and fixing a skill package.
compatibility: Requires access to agentskills.io for current guidance. Automated format validation uses the skills-ref reference tool.
---

# Skill Creation

Follow the official Agent Skills specification and authoring guides. This skill adds task handling, delivery requirements, and a small set of Agentry conventions. Treat official format requirements, official recommendations, and Agentry additions separately.

## Official baseline

Read the [specification](https://agentskills.io/specification) and [authoring best practices](https://agentskills.io/skill-creation/best-practices) before creating, revising, or reviewing a skill. Follow their format rules and apply their writing guidance to the task; they are the source of truth for shared conventions and the general authoring process.

Load the relevant official guide when needed:

| Task                                             | Guide                                                                                          |
| ------------------------------------------------ | ---------------------------------------------------------------------------------------------- |
| Create a first skill                             | [Quickstart](https://agentskills.io/skill-creation/quickstart)                                 |
| Assess or improve skill discovery and triggering | [Optimizing skill descriptions](https://agentskills.io/skill-creation/optimizing-descriptions) |
| Add, modify, or review executable helpers        | [Using scripts in skills](https://agentskills.io/skill-creation/using-scripts)                 |
| Test behavior or measure an improvement          | [Evaluating skill output quality](https://agentskills.io/skill-creation/evaluating-skills)     |

If a source cannot be accessed, use an available copy with its provenance stated and report which current guidance could not be verified.

## Task handling

Determine whether the request is to **create**, **revise**, or **review**, and locate the target folder for an existing skill. Use the user's real tasks, supplied materials, and project context to establish scope. Infer routine defaults; clarify missing details that materially change the intended capability.

- **Create:** apply the official creation guidance to build the requested skill package.
- **Revise:** apply the relevant official guidance to the requested changes, editing in place and preserving unrelated content.
- **Review:** inspect the existing package and report findings. Modify files when repair is part of the request.

Read [Agentry additions](references/agentry-additions.md) when choosing names or instruction forms. Apply its requirements within the user's and project's instructions; use its preferences where they help the task. Additional restrictions must have a concrete benefit and remain compatible with the official format.

## Validation and review

Use the official [skills-ref reference tool](https://github.com/agentskills/agentskills/tree/main/skills-ref), following its installation instructions, for automated format checks:

```bash
skills-ref validate <skill-directory>
```

Check the package against the current specification as well: the reference tool's coverage does not establish complete compliance. If the tool is unavailable, inspect the package against the specification and report the automated check as unrun.

Use [the authoring checklist](references/authoring-checklist.md) to assess official compliance and Agentry requirements separately. Report preferences as suggestions. Fix issues within the requested scope and repeat the affected checks.

Apply the official execution and evaluation guidance as appropriate to the change. Distinguish format validation, authoring review, and observed task behavior in the result; claims of improved behavior need execution evidence.

## Delivery

- **Create or revise:** deliver the skill package, a brief explanation of the changes, and validation or evaluation evidence with any remaining gaps.
- **Review:** deliver prioritized findings with file and line, impact, suggested fix, and whether the basis is an official requirement, an official recommendation, or an Agentry addition. Include checks performed and a verdict of pass, pass with warnings, or request changes.
