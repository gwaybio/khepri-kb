---
name: {{slug}}-harness-changes
description: Use when changing agent roles, testing agent behavior or triaging PR review comments.
version: 1.0.0
author: {{orchestrator.name}} ({{slug}})
platforms: [linux]
tags: [{{slug}}, harness, refactor, behavior-check, review-triage]
---

# Changing and testing the agentic harness

Use when renaming a job, changing an agent's role, or testing how agents use souls, skills and AGENTS.md. The role skill does not hold the order of work for these, nor how to test agent behavior without side effects.

The souls, role skills and AGENTS.md are generated from `khepri.yaml` and the khepri templates (`.khepri/manifest.json` lists them). Change roles, names and handles in `khepri.yaml` and run `uv run khepri init . --refresh`; a change to the generated text itself belongs in khepri-kb, not in the generated file (a local edit blocks the next refresh).

## Rename or role change, in order

1. **Inventory first.** `grep -rIn -i <old term>` over the repo, excluding `.git`, `.venv`, caches and generated files; count per file. Read the lines before editing so every substitution can assert it matched exactly once.
2. **Verify what each doc claims against what runs or reads it** (workflow step, script, `grep` for readers). Descriptions of a job often claim behavior that never existed (a resync no job runs, a file that is not in the repo, phases that act on an always-empty folder). Delete or correct those instead of renaming them.
3. **One definition per number.** When two generated files disagree on a count, find both definitions, keep one function and import it in the other; add a test that pins the definition.
4. **Touch every place that states the role:** `khepri.yaml` (then refresh: souls, role skills, AGENTS.md, `.agents/` bridge), the README team table, issue templates (name, description, dropdown), the diagram, your agent runtime's own per-agent configuration, and the labels and titles of open issues that change owner (comment on each).
5. **Move references with the role.** When a reference changes owner, `git mv` it, then run `uv run khepri doctor`: it flags every skill path that no longer exists.
6. **Regenerate the diagram and read the PNG back** for the boxes whose text changed; crop by coordinates and confirm the crop shows the box you meant.
7. **Update the PR body** with one numbered item per change, then push by full refspec.

## Test a harness text change before merging

`uv run khepri eval-harness --base-ref origin/main --head-ref origin/<branch> --pr <N>` runs the golden scenarios against both versions of the harness text and reports which behaviors changed.

## Behavior check of all agents

See `references/behavior-check.md`.

## Reviewing automated PR comments

See `references/review-comment-triage.md`.

## Standing preferences from {{pi_name}} for this work

- Keep roles flexible: say who is in charge of an area, do not write rules for ambiguous cases. The orchestrator may still make small fixes; larger jobs are dispatched.
- Do not write who-may-merge-what rules ("X or Y may merge"); say whoever has the PR ready may merge it, and keep only the harness and governance PR requirement.
- When {{pi_name}} asks about a role or duty ("why does X lose this?"), answer from the record (who actually used it) and keep the duty until they decide; do not present a suggestion as done.
- "I'm asking, don't implement" and "add an issue, not now" mean answer or file only.
- When asked why something is dropped, show the evidence (who actually used it) and offer keep, improve or drop; do not drop on a guess.
- Prefer one shared mechanism over per-agent variants (one `role_skills/` folder in every profile, one identity rule).
