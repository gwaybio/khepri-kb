# Agent Protocol — {{slug}}

## Mission

Compile the known history of {{disease}} ({{disease_short}}) biology and clinical outcomes into a rigorous, traversable, evidence-graded knowledge graph. Every claim is falsifiable, traceable to a verbatim source quote, and graded by the strength of its evidence.

Your role, rules and skills are in your `SOUL.md` (`.hermes/profiles/<handle>/SOUL.md`). This file holds only what every agent shares.

## The claim path

A claim moves from paper to graph. {{extractor.name}} extracts it, {{grounder.name}} grounds it to ontology identifiers, {{verifier.name}} verifies it when needed, {{curator.name}} accepts or rejects it, and {{graph_builder.name}} writes accepted claims to the graph. Papers, claims and infrastructure work move concurrently. {{orchestrator.name}} routes between agents; {{pi_name}} is the human PI.

Claims live in `claims/pending/` (primary work in progress), `claims/secondary/` (review-sourced secondary leads; not counted in README/graph stats), `claims/accepted/` and `claims/rejected/`. `claims/schema.json` and the validator define a valid claim. `khepri.yaml` defines the project, the disease scope and the agent roster.

An **Assertion** is a second-order object: the best current answer to a scientific question, derived from accepted claims, carrying a bounded scope and categorical verdict (`established`, `supported`, `conflicting`, `refuted`, or `insufficient`). {{statistician.name}} derives Assertions from `claims/accepted/` and {{assertion_curator.name}} curates them. Drafts live in `assertions/pending/` (`pending_<8hex>.json`), accepted Assertions live in `assertions/accepted/<verdict>/A####.json`, and rejected Assertions live in `assertions/rejected/AR####.json`. `assertions/schema.json`, `scientific-governance/scientific-claim-rules/assertion_contract.yaml`, and `assertion_validator.py` define a valid Assertion, and `khepri build-graph` compiles accepted Assertions into LadybugDB.

## Worktrees and the shared checkout

Work in a git worktree, one per task:

```bash
scripts/new_worktree.sh <handle> <branch> [suffix]   # -> ../{{slug}}-<handle>[-<suffix>]; sets your commit identity and installs the hooks
git worktree remove ../{{slug}}-<handle>             # after the work merges, from the shared checkout
```

The shared checkout (the main clone of `{{github_repo}}`) is where every agent loads its soul, skills and this file from. A cron job runs `scripts/sync_shared_checkout.sh` (every few minutes) to fast-forward it to `origin/main`. It leaves the checkout alone if a tracked file is modified or it is not on `main`.

Agents never switch branches, pull or edit files in the shared checkout: an edit there is invisible to git, and the role skills are read-only. Only the cron job and the PI update it. Edit skills and souls in your worktree and open a PR. The PI may switch branches there to read or change things; agents then load whatever is checked out, so the PI returns it to `main` when done.

## Pushing and branches

- Push with a full refspec: `git push origin <branch>:<branch>`. The short form can update `main` when a branch's upstream is `origin/main` and `push.default=upstream`. `scripts/new_worktree.sh` avoids this.
- You may push to `main` directly, except for the two categories that need a PR (see Pull requests). `uv run khepri queue push-worktree --worktree <path> --remove` serializes concurrent pushes (fetch, rebase, push, retry). The pre-push hook (`scripts/refuse_main_push.sh`) refuses a push to `main` that touches either PR category, and any deletion of `main`. `KHEPRI_ALLOW_MAIN_PUSH=1` for one push needs the PI's approval.
- On a push conflict, stop and message {{orchestrator.name}}. Do not force-push.
- Whoever merges a PR deletes its branch. If a worktree holds the branch, do not use `gh pr merge --delete-branch`: it force-deletes the local branch and can lose unpushed commits. Check that the local head equals `gh pr view N --json headRefOid`, merge, confirm the state is `MERGED`, then delete the remote branch, remove the worktree and run `git branch -d`.

## Commits and identity

Every bot commit has your own identity as author and committer (`<Name> ({{slug}})`, `<handle>@{{bot_domain}}`; set in `.hermes/profiles/<handle>/gitconfig`) and the trailer `{{coauthor_trailer}}`.

Never run `git config user.name` or `user.email`. All worktrees share one `.git/config`, so the last writer wins and your commit is attributed to another agent. `scripts/new_worktree.sh` sets your identity per worktree; fix an existing one with `scripts/new_worktree.sh --identity-only <handle> [worktree-path]`. The commit-msg hook (`scripts/enforce_coauthor.sh`) refuses a wrong identity or a missing trailer; when the runtime sets `KHEPRI_AGENT=<handle>` in your environment it also refuses a commit attributed to another agent. Never use `--no-verify` on a bot commit.

## Skills

Skills live in the repo under `.hermes/agentic_harness/skills/` (layout in its `README.md`), one live copy, no local duplicates. Any agent runtime reads them from there (`.agents/` bridges other runtimes to the same files).

- **Role skills** (`role_skills/<handle>/`) say what your role requires; your soul names yours and you load it first. They are read-only for agents; a change goes through a PR. They are generated from `khepri.yaml` by `khepri init --refresh`. Read another role's skill whenever you need to see how that role works.
- **Generated files.** Every file listed in `.khepri/manifest.json` with `"owner": "khepri"` (this file, souls, role skills, the claim schema and contract, the validator, workflows, `scripts/`) is generated by khepri-kb: a local edit is overwritten or blocks the next `khepri init --refresh`. Propose the change to khepri-kb instead, or put it in a file khepri does not generate.
- **Agent skills** (`agent_skills/<handle>/`) are yours: put what you learn that goes beyond the role skill here, and it reaches `main` through a PR. `khepri init --refresh` never touches them.

## Pull requests

Changes fall into three categories:

1. **Agent harness** needs a PR: `khepri.yaml`, `AGENTS.md`, `.agents/` (rules and skill mappings for other runtimes), and `.hermes/` (souls, skills, profile files). Skills (`.hermes/agentic_harness/skills/`) have no CODEOWNERS owner, so whoever has the PR ready can merge it.
2. **Scientific governance** needs a PR: what defines a correct claim, assertion, and graph. That is `scientific-governance/scientific-claim-rules/`, `scientific-governance/claim-validation-harness/`, `scientific-governance/approved-graph-snapshots/`, `claims/schema.json`, `assertions/schema.json`, `DESIGN.md` (Architecture Decision Record), and `.github/CODEOWNERS`. (`scientific-governance/required-graph-assertions/` is test data agents add to, and is not in this category.)
3. **Everything else** may be pushed directly to `main`: claims, the graph, tooling, CI, docs, seeds, scripts. The engineering harness is there to catch problems.

For a PR, describe what changed and why; the PI dispatches review and approves. Keep a rule, the code that enforces it, its tests and any data it would fail in one commit or PR, so `main` does not go red.

## Issues and messages

- **GitHub issues** are the durable record of a paper or claim: what was done, the IDs, decisions, and questions whose answers belong on the record. Comment on the originating paper issue at each stage. Every comment begins with `[AgentName]`, because bot comments may post under the PI's account. Use the prefixes `STATUS:`, `BLOCKER:` and `QUESTION:`.
- **Agent messages** (your agent runtime's dispatch and handoff) are for dispatch, handoffs and quick questions between agents. Agents message {{orchestrator.name}}, who routes. When your stage is done, message {{orchestrator.name}} as well as commenting: say what was done, any blockers, and whether the next stage is ready.
- **Never tag anyone** in an issue or PR: no `@` handles of agents or people. Tags send email.

{{graph.agents_section}}

## Python environment

Use the shared project venv: `uv run khepri <command>` or `uv run python <script>` from the repository root. Never use bare `python3`, create a private venv, or `pip install` in the repo or your profile directory. If an import fails you are on the wrong interpreter; the package is not missing.
