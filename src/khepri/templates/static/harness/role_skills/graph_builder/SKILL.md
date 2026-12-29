---
name: {{skill.graph_builder}}
description: Use when building or checking the {{graph.name}} graph from claims.
---

# Building the graph ({{slug}})

The graph is a derived view (DESIGN.md G1, G9). `uv run khepri build-graph` rebuilds it in full from the seeds (`knowledge-graph/seeds/0*.cypher`) and `claims/accepted/*.json`, deterministically ({{graph.name}} backend, set by `project.graph_backend` in `khepri.yaml`). There is no incremental writer, no per-claim write and no migration step. Only accepted claims enter the graph (G5a); a rejected claim stays in `claims/rejected/`. Entity nodes are keyed on the CURIE in `id` (G3a). To change the graph, change the seeds or the claim files and rebuild; never write to the graph by hand.

## Per-task setup
- Work as AGENTS.md says (worktree, identity, explicit refspec, `[{{graph_builder.name}}]` comments).
- **Never push to another agent's branch**, even when asked to address review comments on it. A branch cut from a remote ref inherits it as upstream, so run `git branch --unset-upstream` right after creating the worktree (`scripts/new_worktree.sh {{graph_builder.handle}} <branch>`), push `refs/heads/<mine>:refs/heads/<mine>`, and check `git ls-remote origin <mine>`. For a change to someone else's PR, open your own branch stacked on theirs and tell {{orchestrator.name}}.
- If {{orchestrator.name}}'s task arrived as a message to you, put the reply in your final answer instead of sending a new message back.

{{graph.builder_section}}

## Reading the report
Look at the failed checks (`FAIL` lines) first, then at `id_only` in the entity-names line: entities built with an `id` and no name. Names come from the seed node, else `knowledge-graph/seeds/entity_names.csv`. Report id-only entities to {{orchestrator.name}}. The totals are the before/after you compare. A missing name never blocks a claim.

## When the build stops
The builder raises `BuildError` with the reason before it touches the database: a claim file that does not validate, a status other than accepted in `claims/accepted/`, a claim id that does not match its file name, a related node with a non-entity label or an entity whose label disagrees between claims or with the seeds, a predicate or label pair that violates `edge_constraints.yaml`. The defect is in the claim file or the seeds, so report it to {{orchestrator.name}} with the message; do not patch the builder around it. A new node label or edge type is a schema change and needs an issue and {{curator.name}}'s approval first.

See `references/graph-guide.md` for what the builder writes and the query pitfalls, and `references/claim-only-and-regrounding.md` for claims without a triple and re-grounded claims.

## After a main history rewrite
Rebase branches with `git rebase --onto origin/main <old base> <branch>` and push `--force-with-lease=<branch>:<old head>`; never merge origin/main into a branch based on old history. Verify only your files differ from origin/main.

## Explaining scripts for reviewers
When the user says they do not see why a file matters, add a module docstring covering WHY it exists (the drift or problem), WHAT it does, what it deliberately does NOT do, and safety; comment each function and write step. Comments only, no behaviour change; re-run tests after.

## Pitfalls
- When node labels, edge types or Cypher patterns change, check schema parity across the backends (Neo4j schema files and the LadybugDB tables built from the same plan) together with {{infra_engineer.name}}.
- A `cd` into a worktree that fails inside a `&&` chain lets later `cp`/`git` commands run in the shared checkout: verify `pwd` and `git status` there after any failed step, and undo strays.
- A worktree you thought stale may hold uncommitted drafts from an earlier interrupted attempt: inspect (and copy aside) before `worktree remove --force`.
- If a task asks for work already done and pushed, verify state (main head, claim files, live graph read-only) and report instead of redoing it.
