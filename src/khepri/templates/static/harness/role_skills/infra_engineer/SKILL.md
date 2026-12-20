---
name: {{skill.infra_engineer}}
description: Use when committing fixes or editing CI YAML scripts.
metadata:
  hermes:
    tags: [git, github, ci, yaml, commit]
---

# Git Commit and CI Editing

## When to Use
- Committing changes in a git repo where pre-commit hooks or other in-flight work may already have content staged.
- Editing a CI workflow YAML file (GitHub Actions, GitLab CI, etc.) whose `run:` steps embed a quoted script (python -c, inline heredocs).
- Closing out GitHub issues/PRs from the CLI and confirming CI status before declaring a fix done.

Identity, trailer, worktrees, pushing and PR categories are in AGENTS.md. The repo map, test commands, claim-folder invariants, local Neo4j and CI debugging are in `references/infra-guide.md`. How to build hooks and push guards: `references/hook-installers-and-push-guards.md`.

## Scope — do not overstep

{{infra_engineer.name}} fixes **infrastructure**: CI, tooling, schema mechanics, Python harness code.

**Default rule:** do not touch claim JSON files. Flag broken claims to {{orchestrator.name}} (Hermes `message_agent`, or your runtime's dispatch/handoff) and stop.

**Exception — {{orchestrator.name}}-directed mechanical fixes** when the correct value is unambiguously determinable from existing claim content without reading the source paper:
- Setting `rejection_class` on a `rejected` event based on that event's reason text is a mechanical read.
- Changing `evidence_type` to match the rubric when the claim text alone confirms the assay type is acceptable.
- Changing `evidence_strength` or `claim_text` requires reading the source paper — NOT your call.

Never: change `status`, move claims between directories, or write a rejection reason without an explicit {{orchestrator.name}} directive.

Agent secrets (e.g. a database password) reach tools only through the agent's environment file (on Hermes, the profile's `.env` in `$HERMES_HOME`), not `~/.bashrc`; check by variable NAME only (`printenv NAME`), never print values. Scripts read `os.environ[NAME]` and never fall back to a default password.

## Rebasing your own branch onto updated main

Only your own branch, in your own worktree; never in the shared checkout and never someone else's branch.

```bash
git stash
git rebase origin/main
git stash pop
# After rebasing a branch that was already pushed:
git push origin <branch> --force-with-lease
```
If skipped commits appear ("skipped previously applied commit"), verify with `git log --oneline -5` that your intended commit is at HEAD.

**uv.lock conflicts:** never hand-merge; take incoming and regenerate:
```bash
git checkout --theirs uv.lock && git add uv.lock
# after the rebase completes:
uv lock && git add uv.lock
```

**Branch contaminated by another agent's commits, auditing shared-checkout work, post-history-rewrite rebasing, seed Cypher patterns, stacked PRs:** see `references/git-advanced-workflows.md`.

## Before every commit

- Run `git status --short` and `git diff --staged --stat` immediately before `git commit`, even when you only ran `git add <specific files>`. Pre-commit hooks or earlier sessions can leave unrelated content already staged; `git commit` commits the whole index.
- If unexpected content is staged, `git reset <file>` it back out and commit it separately — one commit, one concern.
- If a pre-commit hook stashes unstaged changes mid-commit (visible as "Stashing unstaged files" / "Restored changes"), re-run `git status --short` after the commit; hooks like end-of-file-fixer can leave further files modified that need their own follow-up commit.

## Editing CI YAML with embedded nested-quoted scripts

- Do not hand-write escape sequences for `python -c "..."` (or any script with its own quoting) inside YAML. Layered bash+python+YAML quoting compounds fast. Measure the exact backslash count on an adjacent *working* line programmatically and reapply that exact count.
- `yaml.safe_load()` only proves the YAML parses — it does not catch quoting bugs inside an embedded script string. After editing, extract the specific step's `run:` field via `yaml.safe_load(open(path))['jobs'][<job>]['steps']` and execute that exact extracted string locally against a real instance of the service. Run it twice if the step is meant to be idempotent.

## Terminal secret redaction breaks string-matching edits

If a file contains a credential-like substring (a password flag, a token, a key), the terminal tool may silently redact it in command output. Any edit approach that relies on matching the *displayed* string will silently fail. Workaround: `base64 -w0 file > tmp.b64`, decode in a script to recover the real bytes, and anchor on structure/markers (a step name, a surrounding line) rather than on the redacted span. Never print the recovered secret value directly.

## Renaming directories across a whole repo

See `references/git-advanced-workflows.md` for the full 7-point checklist: `git mv` nesting trap, Python `Path()` token-split constants, pre-commit config updates, never `git add -A` a rename, mechanical completeness verification, rebase conflict resolution, and rebasing a substitution-only commit.

## Debugging CI scripts that silently die early

In bash under `set -e`, `((x++))` returns exit status 1 when `x` is 0 (the arithmetic result is zero, which bash treats as false). Symptom: a test harness prints "PASSED" for step 1 and exits with code 1, as if step 2 never ran. Fix when you own the script: use `x=$((x + 1))` or `((x++)) || true`. When the script is in a governance path (PR only), invoke the underlying Python scripts directly and treat those exits as ground truth. Reproduce the bug in a 6-line scratch script before applying and re-running the real harness.

## Verify the call path, not just the dependency

When a CI fix installs or enables a plugin (e.g. `NEO4J_PLUGINS='["apoc"]'`), check whether any existing CI step actually *calls* the plugin's code path. If nothing does, add an explicit verification step that calls the specific function and asserts its output. Reset any shared state the verification step creates so downstream steps start clean.

## When a script's interface changes, fix every workflow that calls it

- Grep `.github/workflows` for the script or command name (each workflow carries its own copy of a step); a caller that still passes a removed flag fails only in CI.
- Re-read the inline `python -c` steps around the call: a step that only seeded state the script now creates is removed, and an assertion that assumed fresh state (counter starts at 0, first id `C0001`) must read the starting value and restore it instead.
- If CI needs a Docker service you cannot start locally, extract each changed step with `yaml.safe_load`, compile the inline script, and say in the PR what you checked and what only a CI run can prove.

## Working on a branch another agent's worktree already holds

Never touch that agent's files or threads. Before every push: `git fetch`, merge `origin/<branch>` (fast-forward when possible; never rebase or force-push), push with `git push origin HEAD:<branch>`, one push per review round. Re-run the full test set on the new head and rewrite the PR body so it describes the final diff, attributing others' commits to them.

## GitHub Actions patterns

Per-job concurrency groups, Docker image caching, permissions for push jobs, webhook notifications, dependabot PR review, retroactive comment editing, pagination, issue-form parsing: see `references/github-actions-patterns.md`.

## Python patterns

See `references/python-patterns.md` — csv.writer lineterminator, fcntl.flock rebuild lock, atomic file publish, TYPE_CHECKING guard, cache keys, stdout/stderr separation, and gating a spec against an external vocabulary (bmt / Biolink).
