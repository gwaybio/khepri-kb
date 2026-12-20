# Infrastructure guide (reference)

The procedure is in `SKILL.md`; this file holds the detail behind it.

## Repo structure (the parts you touch most)

```
{{slug}}/
├── .github/workflows/        # ci.yml (push + PR), update-stats.yml, pages.yml, cited-pmids.yml, biolink-mappings.yml
├── .github/ISSUE_TEMPLATE/   # .yml templates only, no stale .md
├── .github/CODEOWNERS        # lists every PI-only path
├── knowledge-graph/
│   ├── schema/*.cypher       # constraints, indexes
│   └── seeds/                # 0*.cypher seed data + entity_names.csv
├── scripts/                  # worktree, hook and sync scripts
├── scientific-governance/
│   ├── claim-validation-harness/  # governance (PR) — claim_validator.py, check_cypher.py,
│   │                               check_cited_pmids.py, check_biolink_mappings.py
│   ├── scientific-claim-rules/    # governance (PR) — claim_contract.yaml, evidence_rubric.yaml,
│   │                               edge_constraints.yaml, node_schemas.yaml
│   ├── required-graph-assertions/ # test DATA other agents write rows into
│   └── approved-graph-snapshots/  # snapshot approvals
└── claims/schema.json         # governance (PR) — the data contract
```

## Pull requests and direct pushes

The categories are in AGENTS.md "Pull requests". One technique: if you need the behavior of a governance file without changing it, write a thin wrapper in `scripts/` that *imports* from the governance module (e.g. `load_specs`/`validate_file` from `claim_validator.py`). Same validation logic, no governance edit, no PR.

## Running the checks locally

```bash
uv run khepri validate        # claim validator + claim-folder invariants
uv run pytest -q              # repo tests
uv run python scientific-governance/claim-validation-harness/claim_validator.py --file <claim.json>
```

**Prefix with `uv run`** (or activate the venv first): bare `python3` won't have `neo4j`/`jsonschema`/`pyyaml`. CI runs the same commands; read `.github/workflows/ci.yml` for the exact list.

## Claim folder invariants

`uv run khepri validate` checks that every claim is in the right folder and in only one folder.

## Local Neo4j for testing

Start a local or scratch Neo4j with APOC installed, export `NEO4J_URI` and `NEO4J_PASSWORD`, then:
```bash
uv run khepri build-graph --apply --schema   # on :7687 also needs KHEPRI_BUILD_LIVE=1
```

Check APOC is actually loaded before debugging a `uv run khepri ids accept` failure — it's a server plugin, not a pip package, so `pyproject.toml` can never fix a missing-APOC error:
```bash
uv run python -c "
import os
from neo4j import GraphDatabase
d = GraphDatabase.driver(os.environ['NEO4J_URI'], auth=('neo4j', os.environ['NEO4J_PASSWORD']))
print(d.session().run('RETURN apoc.version() AS v').single()['v'])
"
```

## CI debugging

```bash
gh run list --repo {{github_repo}} --limit 5
gh run watch <run_id> --repo {{github_repo}} --exit-status
gh run view <run_id> --repo {{github_repo}} --log | grep -i <step name or error>
```

- Scheduled or dispatch-only workflows: trigger on demand to verify a fix without waiting for the schedule: `gh workflow run <workflow>.yml --repo {{github_repo}}`
- Before trusting a multi-line `run: |` step you hand-edited, extract and run the *exact* parsed script locally:
  ```bash
  uv run python -c "
  import yaml
  doc = yaml.safe_load(open('.github/workflows/ci.yml'))
  for s in doc['jobs']['<job>']['steps']:
      if s.get('name') == '<step name>':
          open('step.sh','w').write(s['run'])
  "
  bash step.sh
  ```
  This catches YAML-escaping bugs (e.g. wrong backslash count in an embedded `python -c "..."` string) before they cost you a CI round-trip.
- A CI Neo4j container needs `-e NEO4J_PLUGINS='["apoc"]'` to download APOC at startup — without it, anything using `apoc.lock.nodes()` (claim id reservation) fails only in CI, never locally where your dev Neo4j already has the plugin.

## Pitfalls specific to a shared-checkout swarm

- **Pre-commit hooks can stash-and-modify files on a failed commit attempt** (trailing-whitespace / end-of-file-fixer). After any failed `git commit`, re-run `git status --short` before your next attempt — the hook may have "restored" files with trivial whitespace fixes applied, which you'll now see as unstaged changes to files you never touched.
- **Verify end-to-end, not just "doesn't error."** A green step that seeds the Counter node proves nothing about whether `apoc.lock.nodes()` works if nothing in that step reserves an id. Add an explicit verification step that reserves one, rather than trusting an unrelated step's green checkmark.
