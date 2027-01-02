"""Parameterized repository, GitHub Actions, site, and literature file renderers."""
from __future__ import annotations

import json
import re
from datetime import date

from khepri.config import KhepriConfig


def _khepri_dependency(cfg: KhepriConfig) -> str:
    """khepri-kb dependency spec, with the ladybug extra when the repo uses the embedded backend."""
    spec = cfg.project.khepri_spec
    if "ladybug" not in cfg.project.graph_backends or "[" in spec.split("@", 1)[0]:
        return spec
    name, sep, rest = spec.partition(" @")
    return f"{name.strip()}[ladybug]{sep}{rest}" if sep else f"{spec.strip()}[ladybug]"


def _graph_link(cfg: KhepriConfig) -> str:
    names = {"ladybug": "LadybugDB (embedded, single-file)", "neo4j": "[Neo4j](https://neo4j.com/)"}
    return " and ".join(names[b] for b in cfg.project.graph_backends)


def render_pyproject_toml(cfg: KhepriConfig) -> str:
    pkg_name = cfg.project.slug
    return f"""[project]
name = "{pkg_name}"
version = "0.1.0"
description = "Evidence-graded biomedical knowledge graph for {cfg.disease.name} ({cfg.disease.short_name}), powered by Khepri-KB."
readme = "README.md"
requires-python = ">=3.11"
dependencies = [
    "{_khepri_dependency(cfg)}",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0",
]
docs = [
    "matplotlib>=3.9",
    "numpy>=2.0",
    "networkx>=3.0",
    "scipy>=1.13",
]
literature = [
    "matplotlib>=3.9",
    "numpy>=2.0",
    "jupyter>=1.0",
]

[tool.pytest.ini_options]
testpaths = ["tests", "scientific-governance/claim-validation-harness"]
"""


def render_gitignore() -> str:
    return """__pycache__/
*.py[cod]
.venv/
.pytest_cache/
_site/
*.egg-info/
dist/
build/
.DS_Store
literature/paywalled_pdfs/
.env
*.lbug
*.lbug.*
claims/.khepri-claim-counters.*
assertions/.khepri_assertion_*
.khepri/proposed/
.khepri/backup/
"""


def render_codeowners(cfg: KhepriConfig) -> str:
    owner = f"@{cfg.project.pi_github}"
    return f"""# Human-owned scientific governance and agent harness files require PI approval.
/khepri.yaml                                      {owner}
/AGENTS.md                                        {owner}
/DESIGN.md                                        {owner}
/.github/CODEOWNERS                               {owner}
/claims/schema.json                               {owner}
/assertions/schema.json                           {owner}
/scientific-governance/scientific-claim-rules/    {owner}
/scientific-governance/claim-validation-harness/  {owner}
/scientific-governance/approved-graph-snapshots/  {owner}
/.hermes/profiles/                                {owner}
/.agents/                                         {owner}
"""


def render_citation_cff(cfg: KhepriConfig) -> str:
    today = date.today().isoformat()
    parts = cfg.project.pi_name.strip().split()
    given = " ".join(parts[:-1]) if len(parts) > 1 else cfg.project.pi_name
    family = parts[-1] if parts else cfg.project.pi_name
    return f"""cff-version: 1.2.0
title: "{cfg.project.slug}: An Agentic AI Knowledge Graph for {cfg.disease.name}"
message: "If you use this knowledge base or its claim corpus, please cite it as below."
type: dataset
authors:
  - given-names: "{given}"
    family-names: "{family}"
    email: "{cfg.project.pi_email}"
repository-code: "https://github.com/{cfg.project.github_repo}"
license: BSD-3-Clause
date-released: "{today}"
references:
  - type: software
    title: "Khepri-KB: Disease-Agnostic Agentic Biomedical Knowledge Graph Harness"
    repository-code: "https://github.com/gwaybio/khepri-kb"
  - type: article
    title: "RTX-KG2: a system for building a semantically standardized knowledge graph for translational biomedicine"
    authors:
      - family-names: "Wood"
        given-names: "Erica C."
    journal: "BMC Bioinformatics"
    year: 2022
    doi: "10.1186/s12859-022-04932-3"
"""


def render_readme_md(cfg: KhepriConfig) -> str:
    ext = cfg.agent("extractor")
    gnd = cfg.agent("grounder")
    ver = cfg.agent("verifier")
    cur = cfg.agent("curator")
    gb = cfg.agent("graph_builder")
    stat = cfg.agent("statistician")
    acur = cfg.agent("assertion_curator")
    orch = cfg.agent("orchestrator")

    summary = (
        cfg.disease.summary
        or f"An agentic AI knowledge base compiling the primary biomedical literature of {cfg.disease.name} ({cfg.disease.short_name}) into an evidence-graded, Biolink-compatible knowledge graph."
    )
    genes_note = (
        f" Core genes in scope include {', '.join(f'`{g}`' for g in cfg.disease.core_genes)}."
        if cfg.disease.core_genes
        else ""
    )

    agent_rows = "\n".join(
        f"| **{a.name}** (`{a.handle}`) | `{a.role}` | {a.description} |"
        for a in cfg.ordered_agents()
    )

    return f"""<p align="center">
  <img src="docs/logo.png" alt="{cfg.project.slug} logo" width="160" />
</p>

# {cfg.project.slug}

{summary}

<!-- STATS_START -->
| 🧬 Accepted claims | 🔗 Unique triples | ⏳ Pending claims | 📄 Papers processed | 🕐 Updated |
|:-----------------:|:-----------------:|:-----------------:|:-------------------:|:----------:|
| 0 | 0 | 0 | 0 | TBD |
<!-- STATS_END -->

Papers processed is also shown as an approximate share of the PubMed literature for this disease (the NCBI count for `disease.pubmed_query` in `khepri.yaml`, cached in `literature/pubmed_total.json` and refreshed every 30 days).

> **What is a claim vs. a triple?**
> - A **claim** is a single falsifiable scientific finding extracted from one paper — complete with a verbatim quote, publication date, ECO evidence type, experimental context, and strength grade (`claims/accepted/C####.json`).
> - A **triple** is a standardized `(subject, predicate, object, polarity)` relationship grounded to canonical ontology CURIEs (e.g., `NCBIGene`, `UniProtKB`, `MONDO`, `HP`, `CHEBI`) so multiple independent claims coalesce onto one traversable knowledge graph edge.

## Mission: Compiling {cfg.disease.short_name} Biology into a Traversable Knowledge Graph

Biomedical knowledge about **{cfg.disease.name}** is scattered across decades of clinical reports,
molecular assays, model-organism studies, and therapeutic trials.{genes_note} `{cfg.project.slug}`
compiles those primary findings into a version-controlled, evidence-graded, queryable knowledge
graph where every edge traces back to verbatim published evidence.

## Why Now

Manual literature curation cannot keep pace with biomedical publishing, while naive LLM summaries
hallucinate citations and flatten experimental context. Agentic AI — paired with strict schema
contracts, deterministic ontology grounding, adversarial verification, and Git-backed provenance —
makes continuous, auditable compilation of an entire disease literature tractable for the first time.

## How the Harness Works

`{cfg.project.slug}` is powered by **[Khepri-KB](https://github.com/gwaybio/khepri-kb)** and uses
GitHub issues, isolated git worktrees, and CI validators as a formal engineering harness:

1. **FETA two-stage extraction & grounding:** **{ext.name}** extracts falsifiable claims with
   verbatim `source_quote`s; **{gnd.name}** grounds entities to Biolink / [RTX-KG2](https://doi.org/10.1186/s12859-022-04932-3)
   ontology CURIEs.
2. **Adversarial verification & curation:** **{ver.name}** audits flagged claims read-only against
   primary sources; **{cur.name}** assigns permanent `C####` (accepted) or `R####` (rejected) IDs.
3. **Deterministic graph construction:** **{gb.name}** rebuilds the {_graph_link(cfg)} graph
   from `claims/accepted/` and `assertions/accepted/` so JSON files remain the sole source of truth.
4. **Second-order Assertions & Question QC:** **{stat.name}** synthesizes accepted claims into
   scoped, verdict-graded Assertions (`established`, `supported`, `conflicting`, `refuted`,
   `insufficient`), and **{acur.name}** independently curates them.

### Assertions

<!-- ASSERTION_STATS_START -->
#### Questions & Assertions

| 📚 Papers Mined | ❓ Questions (ready / raw) | ✅ Accepted Assertions | ⏳ Pending Assertions | 🚫 Rejected Assertions |
|:---------------:|:--------------------------:|:----------------------:|:---------------------:|:----------------------:|
| 0 | 0 (0 / 0) | 0 | 0 | 0 |

#### Assertion Verdicts

| ✅ Established | 📈 Supported | ⚖️ Conflicting | ❌ Refuted | 🔍 Insufficient (Gaps) | 📊 Total |
|:--------------:|:------------:|:--------------:|:----------:|:----------------------:|:--------:|
| 0 | 0 | 0 | 0 | 0 | 0 |
<!-- ASSERTION_STATS_END -->

## Knowledge Graph

### Graph stats

<!-- GRAPH_STATS_START -->
| 🕸️ Total nodes | 🧪 Biological entities | 🔀 Total edges | 🧭 Typed biological edges | 🔖 Entity links |
|:--------------:|:----------------------:|:--------------:|:-------------------------:|:---------------:|
| 0 | 0 | 0 | 0 | 0 |
<!-- GRAPH_STATS_END -->

- **Nodes** are claims, publications and biological entities; **entities** are the grounded genes, variants, phenotypes, diseases, chemicals, cell types and so on.
- **Typed biological edges** are the entity-to-entity relationships that claims support; **entity links** connect each claim to the entities it mentions.

![{cfg.project.slug} Biological Entity Network](docs/graph_hairball.png)

![{cfg.project.slug} Knowledge Graph Composition](docs/graph_composition.png)

Computed from the deterministic graph plan (accepted claims plus seeds), so the figures match either graph backend.

## Agent Roster

All agent roles are configured declaratively in [`khepri.yaml`](khepri.yaml) (and can be renamed at
any time via `khepri init . --refresh`):

| Agent | Role | Responsibility |
|---|---|---|
{agent_rows}

## Literature Coverage

Once papers are processed, `uv run khepri plots` (and `.github/workflows/update-stats.yml`)
automatically regenerates three live corpus figures in `literature/`:

- `literature/papers_by_year_cdf.png` — Cumulative publication history across time and disease milestones.
- `literature/papers_by_field_cdf.png` — Two-panel breakdown by NIH iCite translational domain and OpenAlex primary subfield.
- `literature/papers_by_access_stacked.png` — 5-year Open Access (PMC) vs. paywalled literature coverage.

### Corpus health and scope drift

![{cfg.project.slug} Scope Drift Health Check](docs/scope_drift.png)

Each processed paper is classified as core {cfg.disease.short_name}, overlap, or drift using the `disease.scope_drift` vocabulary in `khepri.yaml`. The figure flags any {cfg.disease.scope_drift.bin_size}-paper window where drift exceeds {cfg.disease.scope_drift.threshold_pct}%.

## Quickstart

```bash
# Install dependencies (including Khepri-KB runtime)
uv sync --extra dev --extra docs

# Verify harness health
uv run khepri doctor

# Seed initial PubMed IDs into the GitHub issue queue
uv run khepri seed --pmids 12345678 --dry-run

# Validate claims, refresh README stats, regenerate plots, and build GitHub Pages
uv run khepri validate
uv run khepri stats
uv run khepri plots
uv run khepri pages
```

Coordinated by **{orch.name}** under the scientific governance of **{cfg.project.pi_name}** (`@{cfg.project.pi_github}`).
"""


def render_issue_template_paper_read(cfg: KhepriConfig) -> str:
    ext = cfg.agent("extractor")
    gnd = cfg.agent("grounder")
    orch = cfg.agent("orchestrator")
    return f"""name: Paper Reading Queue
description: Queue a primary or review paper for {ext.name} to read and extract claims.
title: "[{ext.tag}] Read: "
labels: ["paper", "{ext.handle}", "pending"]
body:
  - type: input
    id: title
    attributes:
      label: Paper title
    validations:
      required: true
  - type: input
    id: pmid
    attributes:
      label: PMID
      placeholder: "12345678"
    validations:
      required: true
  - type: input
    id: doi
    attributes:
      label: DOI
      placeholder: "10.xxxx/yyyy"
  - type: dropdown
    id: source
    attributes:
      label: Source
      options:
        - PubMed / PMC
        - PDF upload
        - Preprint
  - type: dropdown
    id: paper_type
    attributes:
      label: Paper type
      options:
        - "Primary research: extract claims"
        - "Review / guideline: queue cited primary papers"
  - type: textarea
    id: focus
    attributes:
      label: Focus (optional)
      placeholder: "Provenance, full-text PMC link, or specific questions."
  - type: input
    id: directed_by
    attributes:
      label: Directed by
      value: "{orch.name}"
  - type: checkboxes
    id: checklist
    attributes:
      label: "{ext.name} checklist"
      options:
        - label: "Check `literature/processed.md` — paper not already read"
        - label: "Extract falsifiable {cfg.disease.short_name} claims with verbatim `source_quote` (`semantic_triple` null for {gnd.name})"
        - label: "Run `uv run khepri validate` — all PASS"
        - label: "Post `[{ext.name}] STATUS:` comment with extracted pending IDs"
"""


UPDATE_STATS_WORKFLOW_NAME = "Update README stats"

# Paths an `update-stats.yml` run may rewrite; staged only when present.
STATS_OUTPUT_PATHS = (
    "README.md",
    "claims/provenance.csv",
    "literature/pubmed_total.json",
    "knowledge-graph/seeds/entity_names.csv",
    "docs/graph_hairball.png",
    "docs/graph_composition.png",
    "docs/scope_drift.png",
    "literature/papers_by_year_cdf.png",
    "literature/papers_by_field_cdf.png",
    "literature/papers_by_access_stacked.png",
    "literature/paper_access.csv",
    "literature/paper_fields.csv",
)


def _fill(template: str, **values: str) -> str:
    """Substitute ``<<key>>`` tokens (workflow YAML is full of ``${{ }}``, so no f-strings)."""
    for key, value in values.items():
        template = template.replace(f"<<{key}>>", value)
    left = re.search(r"<<[a-z_]+>>", template)
    if left:
        raise ValueError(f"unfilled template token {left.group(0)}")
    return template


def _backends(cfg: KhepriConfig | None) -> list[str]:
    return list(cfg.project.graph_backends) if cfg is not None else ["neo4j"]


_NEO4J_START_STEPS = """      - name: Neo4j password (repository secret, else an ephemeral one for this throwaway container)
        env:
          NEO4J_PASSWORD_SECRET: ${{ secrets.NEO4J_PASSWORD }}
        run: |
          pw="${NEO4J_PASSWORD_SECRET:-}"
          if [ -z "$pw" ]; then pw="$(openssl rand -hex 16)"; fi
          echo "::add-mask::$pw"
          echo "NEO4J_PASSWORD=$pw" >> "$GITHUB_ENV"
          # .neo4j-version (if present) pins the server version; image tags can't use env in services:.
          echo "NEO4J_VERSION=$(cat .neo4j-version 2>/dev/null || echo 5)" >> "$GITHUB_ENV"

      - name: Cache Neo4j Docker image
        uses: actions/cache@v6
        with:
          path: /tmp/neo4j-image.tar
          key: neo4j-${{ env.NEO4J_VERSION }}-community

      - name: Start Neo4j
        run: |
          if [ -f /tmp/neo4j-image.tar ]; then
            docker load -i /tmp/neo4j-image.tar
          else
            docker pull "neo4j:${NEO4J_VERSION}-community"
            docker save "neo4j:${NEO4J_VERSION}-community" -o /tmp/neo4j-image.tar
          fi
          docker run -d --name neo4j -p 7687:7687 -p 7474:7474 \\
            -e NEO4J_AUTH="neo4j/${NEO4J_PASSWORD}" \\
            "neo4j:${NEO4J_VERSION}-community"
          echo "Waiting for Neo4j..."
          for i in $(seq 1 30); do
            docker exec neo4j cypher-shell -u neo4j -p "$NEO4J_PASSWORD" "RETURN 1" >/dev/null 2>&1 && echo "ready" && break
            sleep 3
          done
"""

_NEO4J_BUILD_STEPS = """      - name: Build the Neo4j graph from claims/accepted (throwaway container)
        env:
          KHEPRI_BUILD_LIVE: "1"   # the builder refuses port 7687 without it; this container is a throwaway
        run: uv run khepri build-graph --backend neo4j --apply --schema --no-close-issues

      - name: Check the Neo4j graph matches a fresh build
        run: uv run khepri build-graph --backend neo4j --check
"""

_LADYBUG_BUILD_RUN = """          uv run khepri build-graph --backend ladybug --apply --output "$RUNNER_TEMP/ci.lbug"
          uv run khepri build-graph --backend ladybug --check --output "$RUNNER_TEMP/ci.lbug"
          rm -rf "$RUNNER_TEMP"/ci.lbug*
"""


def render_workflow_ci(cfg: KhepriConfig | None = None) -> str:
    """Path-aware CI: claim-only changes validate only the changed claims; code changes run tests.

    Pushes to main and pull requests are classified by the paths they touch. A claim-only change
    runs `khepri validate --files <changed claims>` (folder invariants still cover every folder);
    code, tests, specs, `khepri.yaml` or workflow changes run the full validator, `pytest`, and
    the schema/spec sanity checks. Graph checks run for the backends listed in `khepri.yaml`.
    """
    backends = _backends(cfg)
    ladybug_step = ""
    if "ladybug" in backends:
        ladybug_step = """
      - name: LadybugDB full-corpus build + determinism check
        if: >-
          github.event_name == 'workflow_dispatch' ||
          needs.changes.outputs.claims_accepted == 'true' ||
          needs.changes.outputs.code_or_specs == 'true' ||
          needs.changes.outputs.graph_or_seeds == 'true'
        run: |
""" + _LADYBUG_BUILD_RUN
    neo4j_job = ""
    if "neo4j" in backends:
        neo4j_job = """
  graph-health:
    name: Neo4j graph build
    needs: changes
    if: github.event_name == 'workflow_dispatch' || needs.changes.outputs.graph_or_seeds == 'true'
    runs-on: ubuntu-latest
    timeout-minutes: 15
    concurrency:
      group: ci-graph-${{ github.ref }}
      cancel-in-progress: true
    env:
      NEO4J_URI: bolt://localhost:7687

    steps:
      - uses: actions/checkout@v7

""" + _NEO4J_START_STEPS + """
      - uses: astral-sh/setup-uv@v7
        with:
          enable-cache: true

      - name: Install dependencies
        run: uv sync

""" + _NEO4J_BUILD_STEPS
    return _fill(CI_TEMPLATE, ladybug_step=ladybug_step, neo4j_job=neo4j_job)


CI_TEMPLATE = """name: CI

# Path-aware: claim-only changes validate only the changed claim files; code, tests, specs,
# khepri.yaml or workflow changes run the full validator and the test suite.
# Generated by khepri (`khepri init --refresh` rewrites it); edit the template in khepri-kb.

on:
  push:
    branches: [main]
  pull_request:
    branches: [main]
  workflow_dispatch:

jobs:
  changes:
    name: Detect changed paths
    runs-on: ubuntu-latest
    timeout-minutes: 5
    outputs:
      claims_any: ${{ steps.filter.outputs.claims_any }}
      claims_accepted: ${{ steps.filter.outputs.claims_accepted }}
      code_or_specs: ${{ steps.filter.outputs.code_or_specs }}
      graph_or_seeds: ${{ steps.filter.outputs.graph_or_seeds }}

    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0

      - name: Classify changed paths
        id: filter
        env:
          EVENT_NAME: ${{ github.event_name }}
          BEFORE: ${{ github.event_name == 'pull_request' && github.event.pull_request.base.sha || github.event.before }}
          AFTER: ${{ github.sha }}
        run: |
          claims_any=false
          claims_accepted=false
          code_or_specs=false
          graph_or_seeds=false

          if [ "$EVENT_NAME" = "workflow_dispatch" ] || \\
             [ -z "$BEFORE" ] || \\
             [ "$BEFORE" = "0000000000000000000000000000000000000000" ] || \\
             ! git cat-file -e "${BEFORE}^{commit}" 2>/dev/null; then
            claims_any=true
            claims_accepted=true
            code_or_specs=true
            graph_or_seeds=true
          else
            while IFS= read -r f; do
              [ -z "$f" ] && continue
              case "$f" in
                claims/*) claims_any=true ;;
              esac
              case "$f" in
                claims/accepted/*) claims_accepted=true ;;
              esac
              case "$f" in
                scripts/*|tests/*|scientific-governance/*|pyproject.toml|uv.lock|khepri.yaml|.github/workflows/ci.yml|claims/schema.json|AGENTS.md|.agents/*|.hermes/*|.khepri/*)
                  code_or_specs=true
                  ;;
              esac
              case "$f" in
                knowledge-graph/*|.neo4j-version)
                  graph_or_seeds=true
                  ;;
              esac
            done < <(git diff --name-only "$BEFORE" "$AFTER")
          fi

          echo "claims_any=$claims_any" >> "$GITHUB_OUTPUT"
          echo "claims_accepted=$claims_accepted" >> "$GITHUB_OUTPUT"
          echo "code_or_specs=$code_or_specs" >> "$GITHUB_OUTPUT"
          echo "graph_or_seeds=$graph_or_seeds" >> "$GITHUB_OUTPUT"
          echo "Changed flags: claims_any=$claims_any claims_accepted=$claims_accepted code_or_specs=$code_or_specs graph_or_seeds=$graph_or_seeds"

  validate:
    name: Validate claims & schema
    needs: changes
    if: >-
      github.event_name == 'workflow_dispatch' ||
      needs.changes.outputs.claims_any == 'true' ||
      needs.changes.outputs.code_or_specs == 'true' ||
      needs.changes.outputs.graph_or_seeds == 'true'
    runs-on: ubuntu-latest
    timeout-minutes: 15
    concurrency:
      group: ci-validate-${{ github.ref }}
      cancel-in-progress: true

    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0

      - uses: astral-sh/setup-uv@v7
        with:
          enable-cache: true

      - name: Install dependencies
        run: uv sync --extra dev

      - name: Validate claims (changed claims only, unless code/specs changed)
        env:
          EVENT_NAME: ${{ github.event_name }}
          BEFORE: ${{ github.event_name == 'pull_request' && github.event.pull_request.base.sha || github.event.before }}
          CODE_OR_SPECS: ${{ needs.changes.outputs.code_or_specs }}
        run: |
          if [ "$EVENT_NAME" = "workflow_dispatch" ] || \\
             [ "$CODE_OR_SPECS" = "true" ] || \\
             [ -z "$BEFORE" ] || \\
             [ "$BEFORE" = "0000000000000000000000000000000000000000" ] || \\
             ! git cat-file -e "${BEFORE}^{commit}" 2>/dev/null; then
            uv run khepri validate
          else
            mapfile -t changed_claims < <(
              git diff --name-only --diff-filter=ACMR "$BEFORE" HEAD -- \\
                'claims/pending/*.json' 'claims/secondary/*.json' 'claims/accepted/*.json' 'claims/rejected/*.json'
            )
            if [ "${#changed_claims[@]}" -eq 0 ]; then
              echo "No added/modified claim JSON files: falling back to a full scan"
              uv run khepri validate
            else
              echo "Validating ${#changed_claims[@]} changed claim file(s)"
              uv run khepri validate --files "${changed_claims[@]}"
            fi
          fi

      - name: Validate Assertions and Question backlog
        run: |
          if [ -f scientific-governance/claim-validation-harness/assertion_validator.py ]; then
            uv run python scientific-governance/claim-validation-harness/assertion_validator.py
          fi
          if [ -f questions/backlog.jsonl ]; then
            uv run khepri questions validate-backlog
          fi

      - name: Harness and validator tests
        if: github.event_name == 'workflow_dispatch' || needs.changes.outputs.code_or_specs == 'true'
        run: uv run pytest -q

      - name: Validate YAML specs and claims/schema.json
        if: github.event_name == 'workflow_dispatch' || needs.changes.outputs.code_or_specs == 'true'
        run: |
          uv run python - << 'EOF'
          import json, sys
          from pathlib import Path
          import jsonschema, yaml
          errors = []
          for f in sorted(Path("scientific-governance/scientific-claim-rules").glob("*.yaml")):
              try:
                  yaml.safe_load(f.read_text())
                  print(f"  OK  {f}")
              except yaml.YAMLError as e:
                  errors.append(f"{f}: {e}")
          try:
              jsonschema.Draft7Validator.check_schema(json.loads(Path("claims/schema.json").read_text()))
              print("  OK  claims/schema.json is a valid JSON Schema")
          except Exception as e:
              errors.append(f"claims/schema.json: {e}")
          for e in errors:
              print(f"FAIL {e}", file=sys.stderr)
          sys.exit(1 if errors else 0)
          EOF
<<ladybug_step>><<neo4j_job>>"""


def render_workflow_update_stats(cfg: KhepriConfig | None = None) -> str:
    """Nightly README stats, entity names and figures, pushed with a fetch/reset/retry loop."""
    if cfg is not None:
        stat = cfg.agent("statistician")
        git_name = stat.git_name(cfg.project.slug)
        git_email = stat.git_email(cfg.project.bot_domain)
        trailer = f' \\\n              -m "{cfg.coauthor_trailer}"'
    else:
        git_name = "github-actions[bot]"
        git_email = "41898282+github-actions[bot]@users.noreply.github.com"
        trailer = ""
    return _fill(
        UPDATE_STATS_TEMPLATE,
        name=UPDATE_STATS_WORKFLOW_NAME,
        git_name=git_name,
        git_email=git_email,
        trailer=trailer,
        paths=" ".join(STATS_OUTPUT_PATHS),
    )


UPDATE_STATS_TEMPLATE = """name: <<name>>

# Generated by khepri (`khepri init --refresh` rewrites it); edit the template in khepri-kb.

on:
  schedule:
    - cron: '0 3 * * *'   # 03:00 UTC daily
  workflow_dispatch:
    inputs:
      fast_stats_only:
        description: "Skip slow plots/API refreshes and only update README tables + claims/provenance.csv"
        required: false
        default: false
        type: boolean

concurrency:
  group: update-stats
  cancel-in-progress: false

jobs:
  update-stats:
    name: Recompute stats, entity names and figures
    runs-on: ubuntu-latest
    timeout-minutes: 20
    permissions:
      contents: write   # push the stats/figures commit to main
      issues: read      # scope drift reads the paper-reading issues

    steps:
      - uses: actions/checkout@v7

      - uses: astral-sh/setup-uv@v7
        with:
          enable-cache: true

      - name: Install dependencies
        run: |
          if [ "${{ inputs.fast_stats_only }}" = "true" ]; then
            uv sync
          else
            uv sync --extra docs
          fi

      - name: Generate plots and refresh entity names in parallel
        if: ${{ !inputs.fast_stats_only }}
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          set -uo pipefail
          rm -rf /tmp/stats_stage /tmp/stats_logs
          mkdir -p /tmp/stats_stage /tmp/stats_logs
          : > /tmp/update_stats.out

          # Copy entity_names.csv into staging so refresh-entity-names never races with graph plots
          if [ -f knowledge-graph/seeds/entity_names.csv ]; then
            cp knowledge-graph/seeds/entity_names.csv /tmp/stats_stage/entity_names.csv
          fi

          # 1. Entity name backfill (non-fatal on transient external API failure)
          (
            uv run --no-sync khepri refresh-entity-names --apply --csv /tmp/stats_stage/entity_names.csv
          ) > /tmp/stats_logs/entity_names.log 2>&1 &
          pid_names=$!

          # 2. Literature corpus figures + CSV caches
          (
            uv run --no-sync khepri plots --only literature
          ) > /tmp/stats_logs/lit_plots.log 2>&1 &
          pid_lit=$!

          # 3. Knowledge graph overview figures (hairball + composition)
          (
            uv run --no-sync khepri plots --only graph
          ) > /tmp/stats_logs/graph_plots.log 2>&1 &
          pid_graph=$!

          # 4. Scope drift figure (non-fatal on transient NCBI/GitHub outage)
          (
            uv run --no-sync khepri plots --only scope-drift
          ) > /tmp/stats_logs/scope_drift.log 2>&1 &
          pid_scope=$!

          rc_names=0; wait "$pid_names" || rc_names=$?
          rc_lit=0;   wait "$pid_lit"   || rc_lit=$?
          rc_graph=0; wait "$pid_graph" || rc_graph=$?
          rc_scope=0; wait "$pid_scope" || rc_scope=$?

          for label_log in "refresh-entity-names:$rc_names:entity_names.log" "plots-literature:$rc_lit:lit_plots.log" "plots-graph:$rc_graph:graph_plots.log" "plots-scope-drift:$rc_scope:scope_drift.log"; do
            IFS=: read -r lbl rc lf <<< "$label_log"
            echo "=== ${lbl} (exit=${rc}) ===" | tee -a /tmp/update_stats.out
            cat "/tmp/stats_logs/${lf}" | tee -a /tmp/update_stats.out
            if [ "$rc" -ne 0 ]; then
              echo "::warning::${lbl} failed transiently (exit=${rc}); keeping existing outputs where applicable."
            fi
          done

          if [ "$rc_names" -ne 0 ]; then
            rm -f /tmp/stats_stage/entity_names.csv
          fi

          # Snapshot generated figures/caches into /tmp/stats_stage so push retries never recompute them
          for p in docs/graph_hairball.png docs/graph_composition.png docs/scope_drift.png literature/papers_by_year_cdf.png literature/papers_by_field_cdf.png literature/papers_by_access_stacked.png literature/paper_access.csv literature/paper_fields.csv; do
            if [ -f "$p" ]; then
              mkdir -p "/tmp/stats_stage/$(dirname "$p")"
              cp "$p" "/tmp/stats_stage/$p"
            fi
          done

      - name: Update stats and push with retry
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          git config user.name "<<git_name>>"
          git config user.email "<<git_email>>"

          max_attempts=5
          for attempt in 1 2 3 4 5; do
            if [ "$attempt" -gt 1 ]; then
              git fetch origin main
              git reset --hard origin/main
            fi

            if [ "${{ inputs.fast_stats_only }}" != "true" ]; then
              if [ -f /tmp/stats_stage/entity_names.csv ]; then
                mkdir -p knowledge-graph/seeds
                cp /tmp/stats_stage/entity_names.csv knowledge-graph/seeds/entity_names.csv
              fi
              for p in docs/graph_hairball.png docs/graph_composition.png docs/scope_drift.png literature/papers_by_year_cdf.png literature/papers_by_field_cdf.png literature/papers_by_access_stacked.png literature/paper_access.csv literature/paper_fields.csv; do
                if [ -f "/tmp/stats_stage/$p" ]; then
                  mkdir -p "$(dirname "$p")"
                  cp "/tmp/stats_stage/$p" "$p"
                fi
              done
            fi

            uv run --no-sync khepri stats | tee -a /tmp/update_stats.out

            for p in <<paths>>; do
              if [ -e "$p" ]; then git add -- "$p"; fi
            done

            if git diff --cached --quiet; then
              echo "No changes to commit"
              break
            fi

            git commit \\
              -m "chore(stats): update knowledge base progress $(date -u +%Y-%m-%d)"<<trailer>>

            if git push origin HEAD:main; then
              break
            fi

            if [ "$attempt" -lt "$max_attempts" ]; then
              delay=$((attempt * 2))
              echo "Push failed on attempt ${attempt}/${max_attempts}; retrying in ${delay}s..."
              sleep "$delay"
            else
              echo "ERROR: failed to push stats update to main after ${max_attempts} attempts" >&2
              exit 1
            fi
          done

          if [ -f /tmp/update_stats.out ]; then
            {
              echo "## README stats update"
              echo ""
              echo '```text'
              cat /tmp/update_stats.out
              echo '```'
            } >> "$GITHUB_STEP_SUMMARY"
          fi
"""


def render_workflow_pages(cfg: KhepriConfig | None = None) -> str:
    """GitHub Pages build/deploy; rebuilds after the stats workflow and weekly (fresh hairball GIF)."""
    return _fill(PAGES_TEMPLATE, stats_name=UPDATE_STATS_WORKFLOW_NAME)


PAGES_TEMPLATE = """name: Deploy GitHub Pages

# Generated by khepri (`khepri init --refresh` rewrites it); edit the template in khepri-kb.

on:
  push:
    branches: [main]
    paths:
      - 'README.md'
      - 'docs/**'
      - 'literature/*.png'
      - 'site/**'
      - 'khepri.yaml'
      - '.github/workflows/pages.yml'
  workflow_run:
    workflows: ["<<stats_name>>"]
    types: [completed]
  schedule:
    - cron: '0 4 * * 0'   # weekly Sunday 04:00 UTC rebuild (fresh rotating graph GIF)
  workflow_dispatch:

concurrency:
  group: pages
  cancel-in-progress: false

permissions:
  contents: read
  pages: write
  id-token: write

jobs:
  build:
    name: Build static site
    if: github.event_name != 'workflow_run' || github.event.workflow_run.conclusion == 'success'
    runs-on: ubuntu-latest
    timeout-minutes: 10

    steps:
      - name: Checkout main
        uses: actions/checkout@v7
        with:
          ref: main

      - name: Set up uv
        uses: astral-sh/setup-uv@v7
        with:
          enable-cache: true

      - name: Build Pages site from README.md
        run: uv run --extra docs khepri pages --output _site --hairball-3d

      - name: Configure Pages
        uses: actions/configure-pages@v6

      - name: Upload Pages artifact
        uses: actions/upload-pages-artifact@v5
        with:
          path: _site

  deploy:
    name: Deploy to GitHub Pages
    needs: build
    runs-on: ubuntu-latest
    timeout-minutes: 5
    environment:
      name: github-pages
      url: ${{ steps.deployment.outputs.page_url }}

    steps:
      - name: Deploy to GitHub Pages
        id: deployment
        uses: actions/deploy-pages@v5
"""


def render_workflow_cited_pmids() -> str:
    return """name: Check Cited PMIDs

on:
  pull_request:
    paths:
      - "claims/**"
  workflow_dispatch:

jobs:
  cited-pmids:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
      - run: uv sync
      - run: uv run python scientific-governance/claim-validation-harness/check_cited_pmids.py
"""


def render_workflow_biolink() -> str:
    return """name: Check Biolink Mappings

on:
  pull_request:
    paths:
      - "scientific-governance/scientific-claim-rules/edge_constraints.yaml"
  workflow_dispatch:

jobs:
  biolink:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
      - run: uv run --with bmt --with pyyaml python scientific-governance/claim-validation-harness/check_biolink_mappings.py
"""


def render_site_template_html(cfg: KhepriConfig) -> str:
    return """<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{{PAGE_TITLE}}</title>
  <meta name="description" content="{{META_DESCRIPTION}}" />
  <meta name="theme-color" content="#0d1117" />
  <meta property="og:type" content="website" />
  <meta property="og:title" content="{{PAGE_TITLE}}" />
  <meta property="og:description" content="{{META_DESCRIPTION}}" />
  <meta property="og:url" content="{{SITE_URL}}" />
  <meta property="og:image" content="{{OG_IMAGE_URL}}" />
  <link rel="icon" type="image/svg+xml" href="{{FAVICON_DATA_URI}}" />
  <script>
    (function () {
      try {
        var saved = localStorage.getItem("khepri-kb-theme");
        if (saved === "light" || saved === "dark") {
          document.documentElement.setAttribute("data-theme", saved);
        }
      } catch (_) {}
    })();
  </script>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet" />
  <link rel="stylesheet" href="assets/style.css" />
</head>
<body id="top">
  <a class="skip-link" href="#main-content">Skip to content</a>

  <header class="site-header">
    <div class="header-inner">
      <a class="brand" href="#top" aria-label="{{TITLE_PLAIN}} home">
        <span class="brand-mark" aria-hidden="true">
          <img src="docs/logo.png" alt="" width="28" height="28" style="border-radius:50%;display:block;" />
        </span>
        <span class="brand-name">{{TITLE_PLAIN}}</span>
      </a>
      <nav class="top-nav" aria-label="Primary navigation">
        <a href="{{REPO_URL}}" target="_blank" rel="noopener noreferrer">GitHub</a>
        <a href="{{REPO_URL}}/tree/main/claims/accepted" target="_blank" rel="noopener noreferrer">Claims</a>
        <a href="{{REPO_URL}}/blob/main/METHODS.md" target="_blank" rel="noopener noreferrer">Methods</a>
        <a href="{{REPO_URL}}/tree/main/scientific-governance" target="_blank" rel="noopener noreferrer">Governance</a>
      </nav>
      <button class="theme-toggle" id="theme-toggle" type="button" aria-label="Switch theme" title="Toggle light / dark theme">
        <svg class="icon-sun" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
          <circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2m-7.07-17.07 1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2m-15.66 5.66-1.41 1.41m12.73-12.73-1.41 1.41" />
        </svg>
        <svg class="icon-moon" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
          <path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" />
        </svg>
      </button>
    </div>
  </header>

  <section class="hero" aria-labelledby="hero-title">
    <div class="hero-glow" aria-hidden="true"></div>
    <div class="hero-grid-bg" aria-hidden="true"></div>
    <div class="hero-inner">
      <div class="hero-badge">
        <span class="badge-dot" aria-hidden="true"></span>
        <span>Open {{DISEASE_SHORT}} Knowledge Graph &middot; Powered by Khepri-KB</span>
      </div>
      <h1 id="hero-title" class="hero-title">{{HERO_TITLE_HTML}}</h1>
      {{HERO_LEAD_HTML}}
      <div class="hero-actions">
        <a class="btn btn-primary" href="{{REPO_URL}}" target="_blank" rel="noopener noreferrer"><span>Explore on GitHub</span></a>
        <a class="btn btn-secondary" href="{{REPO_URL}}/tree/main/claims/accepted" target="_blank" rel="noopener noreferrer"><span>Browse Accepted Claims</span></a>
        <a class="btn btn-ghost" href="{{REPO_URL}}/blob/main/METHODS.md" target="_blank" rel="noopener noreferrer"><span>Read Methods</span></a>
      </div>
      {{HERO_STATS}}
    </div>
  </section>

  <main id="main-content" class="page-layout">
    <div class="content-column">
      {{MOBILE_TOC}}
      <article class="prose">
        {{CONTENT}}
      </article>
    </div>
    {{DESKTOP_TOC}}
  </main>

  <footer class="site-footer">
    <div class="footer-inner">
      <div class="footer-meta">
        <span class="footer-dot" aria-hidden="true"></span>
        <span>Rendered automatically from <code>README.md</code> &middot; Built with Khepri-KB</span>
      </div>
      <div class="footer-links">
        <a href="{{REPO_URL}}" target="_blank" rel="noopener noreferrer">GitHub</a>
        <a href="{{REPO_URL}}/blob/main/README.md" target="_blank" rel="noopener noreferrer">README.md</a>
        <a href="{{REPO_URL}}/blob/main/CITATION.cff" target="_blank" rel="noopener noreferrer">CITATION.cff</a>
      </div>
    </div>
  </footer>

  <div class="lightbox" id="lightbox" role="dialog" aria-modal="true" aria-label="Enlarged figure preview" hidden>
    <div class="lightbox-backdrop" data-lightbox-close></div>
    <div class="lightbox-dialog">
      <button class="lightbox-close" type="button" data-lightbox-close aria-label="Close enlarged figure">&times;</button>
      <img class="lightbox-img" id="lightbox-img" src="" alt="" />
      <p class="lightbox-caption" id="lightbox-caption"></p>
    </div>
  </div>

  <script type="module" src="assets/app.js"></script>
</body>
</html>
"""


def render_processed_md(cfg: KhepriConfig) -> str:
    return (
        f"# Processed Literature — {cfg.disease.short_name}\n\n"
        "| Paper | PMID | Claims extracted | Date processed | Claim IDs |\n"
        "|-------|------|-----------------|----------------|-----------|\n"
    )


def render_literature_notebook(cfg: KhepriConfig) -> str:
    nb = {
        "cells": [
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": [
                    f"# {cfg.disease.short_name} Literature Analysis\n\n",
                    "Regenerates the live literature coverage figures using `khepri.core.plots`.\n",
                ],
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": [
                    "from pathlib import Path\n",
                    "from khepri.config import load_config\n",
                    "from khepri.core.plots import generate_all_literature_plots\n\n",
                    "repo_root = Path('..').resolve()\n",
                    "cfg = load_config(repo_root)\n",
                    "summary = generate_all_literature_plots(repo_root, cfg, fetch_missing=True)\n",
                    "summary\n",
                ],
            },
        ],
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.11"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    return json.dumps(nb, indent=2) + "\n"


def render_workflow_daily_health(cfg: KhepriConfig | None = None) -> str:
    """Daily full-corpus health check: graph build + check for each backend, full claim validation."""
    backends = _backends(cfg)
    graph_steps = ""
    env = ""
    if "neo4j" in backends:
        env = "    env:\n      NEO4J_URI: bolt://localhost:7687\n"
        graph_steps += "\n" + _NEO4J_BUILD_STEPS
    if "ladybug" in backends:
        graph_steps += "\n      - name: LadybugDB full-corpus build + determinism check\n        run: |\n" + _LADYBUG_BUILD_RUN
    extractor_tag = cfg.agent("extractor").tag if cfg is not None else "EXTRACTOR"
    return _fill(
        DAILY_HEALTH_TEMPLATE,
        env=env,
        neo4j_start=("\n" + _NEO4J_START_STEPS) if "neo4j" in backends else "",
        graph_steps=graph_steps,
        backends=", ".join(backends),
        extractor_tag=extractor_tag,
    )


DAILY_HEALTH_TEMPLATE = """name: Daily Graph Health

# Generated by khepri (`khepri init --refresh` rewrites it); edit the template in khepri-kb.

on:
  schedule:
    - cron: '0 8 * * *'   # 08:00 UTC daily
  workflow_dispatch:

jobs:
  health:
    name: Knowledge graph health
    runs-on: ubuntu-latest
    timeout-minutes: 15
<<env>>
    steps:
      - uses: actions/checkout@v7
<<neo4j_start>>
      - uses: astral-sh/setup-uv@v7
        with:
          enable-cache: true

      - name: Install dependencies
        run: uv sync
<<graph_steps>>
      - name: Full claim validation (every folder)
        id: health
        if: always()
        run: |
          set +e
          uv run khepri validate 2>&1 | tee /tmp/validation.log
          rc=${PIPESTATUS[0]}
          set -e
          for d in pending secondary accepted rejected; do
            echo "${d}_count=$(find "claims/$d" -name '*.json' 2>/dev/null | wc -l | tr -d ' ')" >> "$GITHUB_OUTPUT"
          done
          echo "validation=$(tail -n 1 /tmp/validation.log | tr -d '|')" >> "$GITHUB_OUTPUT"
          if [ "$rc" -ne 0 ]; then
            echo "Claim validation failed (rc=$rc)"
            exit 1
          fi

      - name: Post health summary
        if: always()
        env:
          ACCEPTED: ${{ steps.health.outputs.accepted_count }}
          PENDING: ${{ steps.health.outputs.pending_count }}
          SECONDARY: ${{ steps.health.outputs.secondary_count }}
          REJECTED: ${{ steps.health.outputs.rejected_count }}
          VALIDATION: ${{ steps.health.outputs.validation }}
          RUN_URL: ${{ github.server_url }}/${{ github.repository }}/actions/runs/${{ github.run_id }}
        run: |
          {
            echo "## Daily Health Check"
            echo ""
            echo "| Metric | Value |"
            echo "|--------|-------|"
            echo "| Graph backend(s) | <<backends>> |"
            echo "| Accepted claims | ${ACCEPTED} |"
            echo "| Pending claims | ${PENDING} |"
            echo "| Secondary leads | ${SECONDARY} |"
            echo "| Rejected claims | ${REJECTED} |"
            echo "| Claim validation | ${VALIDATION} |"
            echo "| Run | ${RUN_URL} |"
          } >> "$GITHUB_STEP_SUMMARY"

  close-graphed-issues:
    name: Close graphed [<<extractor_tag>>] issues
    needs: health
    runs-on: ubuntu-latest
    timeout-minutes: 25
    permissions:
      contents: read
      issues: write

    steps:
      - uses: actions/checkout@v7

      - uses: astral-sh/setup-uv@v7
        with:
          enable-cache: true

      - name: Install dependencies
        run: uv sync

      - name: Close graphed [<<extractor_tag>>] issues
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          # Drains up to 250 eligible graphed paper issues per nightly run with polite pacing.
          # If GitHub's secondary rate limit triggers (rate_limited=True), log the summary and
          # exit 0 so daily health does not page spuriously; remaining issues drain next night.
          set +e
          uv run khepri close-graphed-issues \\
            --apply --limit 5000 --max-close 250 --delay 1.5 \\
            > /tmp/close_graphed_issues.json
          rc=$?
          set -e

          uv run python - "$rc" <<'PY'
          import json
          import os
          import sys
          from pathlib import Path

          rc = int(sys.argv[1])
          out_path = Path("/tmp/close_graphed_issues.json")
          summary_path = os.environ.get("GITHUB_STEP_SUMMARY")

          try:
              data = json.loads(out_path.read_text(encoding="utf-8"))
          except Exception as exc:
              print(f"ERROR: failed to parse close_graphed_issues JSON output (rc={rc}): {exc}", file=sys.stderr)
              if out_path.exists():
                  print(out_path.read_text(encoding="utf-8", errors="replace"), file=sys.stderr)
              sys.exit(rc or 1)

          eligible = data.get("eligible", 0)
          closed = data.get("closed_count", 0)
          remaining = data.get("remaining_eligible", max(0, eligible - closed))
          errors = data.get("errors", [])
          rate_limited = bool(data.get("rate_limited", False))

          print(
              f"close_graphed_issues ({data.get('mode', 'apply')}): "
              f"eligible={eligible}, closed={closed}, remaining={remaining}, "
              f"errors={len(errors)}, rate_limited={rate_limited}"
          )
          for err in errors:
              print(f"  ERROR #{err.get('number')} (PMID:{err.get('pmid')}): {err.get('error')}", file=sys.stderr)

          if summary_path:
              lines = [
                  "## Close Graphed [<<extractor_tag>>] Issues",
                  "",
                  "| Metric | Value |",
                  "|--------|-------|",
                  f"| Eligible | {eligible} |",
                  f"| Closed | {closed} |",
                  f"| Remaining eligible | {remaining} |",
                  f"| Errors | {len(errors)} |",
                  f"| Rate limited | {rate_limited} |",
                  "",
              ]
              with open(summary_path, "a", encoding="utf-8") as fh:
                  fh.write("\\n".join(lines))

          if rc != 0:
              if rate_limited:
                  print(
                      "::notice::GitHub secondary rate limit reached while closing graphed issues; "
                      f"closed={closed}, remaining_eligible={remaining} will drain on the next nightly run."
                  )
                  sys.exit(0)
              sys.exit(rc)
          PY
"""


def render_dependabot() -> str:
    """Weekly grouped dependency updates: one Python PR and one GitHub Actions PR per week."""
    return """version: 2
updates:
  # Python dependencies: ALL updates in one PR per week, never more
  - package-ecosystem: "pip"
    directory: "/"
    schedule:
      interval: "weekly"
      day: "monday"
      time: "08:00"
    labels: ["infrastructure", "dependencies"]
    commit-message:
      prefix: "deps"
    groups:
      all-python:
        patterns: ["*"]

  # GitHub Actions: ALL action updates in one PR per week
  - package-ecosystem: "github-actions"
    directory: "/"
    schedule:
      interval: "weekly"
      day: "monday"
      time: "08:00"
    labels: ["infrastructure", "dependencies"]
    commit-message:
      prefix: "ci"
    groups:
      all-actions:
        patterns: ["*"]
"""


def render_pre_commit_config() -> str:
    """Pre-commit hooks for human commits (agents run the same checks via `khepri validate`)."""
    return """# Pre-commit hooks for human commits.
# Install: uvx pre-commit install   (or `uv run pre-commit install` if pre-commit is in your dev extra)
# Run manually: uvx pre-commit run --all-files
# Generated by khepri (`khepri init --refresh` rewrites it); edit the template in khepri-kb.

repos:
  - repo: https://github.com/pre-commit/pre-commit-hooks
    rev: v5.0.0
    hooks:
      - id: check-json
        name: Validate JSON files
      - id: check-yaml
        name: Validate YAML files
      - id: trailing-whitespace
      - id: end-of-file-fixer
      - id: mixed-line-ending

  - repo: local
    hooks:
      - id: validate-claims
        name: Validate changed claims
        entry: uv run khepri validate --files
        language: system
        pass_filenames: true
        files: "^claims/(pending|secondary|accepted|rejected)/.*\\\\.json$"

      - id: validate-claim-schema
        name: Validate claims/schema.json
        entry: uv run python -c "import json,jsonschema; jsonschema.Draft7Validator.check_schema(json.loads(open('claims/schema.json').read())); print('schema OK')"
        language: system
        pass_filenames: false
        files: "^claims/schema\\\\.json$"

      - id: validate-assertions
        name: Validate Assertions
        entry: uv run python scientific-governance/claim-validation-harness/assertion_validator.py
        language: system
        pass_filenames: true
        files: "^assertions/(pending|accepted|rejected)/.*\\\\.json$"

      - id: validate-question-backlog
        name: Validate questions/backlog.jsonl
        entry: uv run khepri questions validate-backlog
        language: system
        pass_filenames: false
        files: "^questions/(backlog\\\\.jsonl|schema\\\\.json)$"

      - id: check-cypher
        name: Check Cypher for semicolons in strings
        entry: uv run python scientific-governance/claim-validation-harness/check_cypher.py
        language: system
        pass_filenames: false
        files: "\\\\.cypher$"

      - id: install-commit-msg-hook
        name: Install co-author commit-msg hook
        entry: bash -c 'h="$(cd "$(git rev-parse --git-common-dir)" && pwd)/hooks" && mkdir -p "$h" && cp scripts/enforce_coauthor.sh "$h/commit-msg" && chmod +x "$h/commit-msg"'
        language: system
        pass_filenames: false
        always_run: true
        stages: [pre-commit]
"""


# Default PR-Agent models per provider; override with the repository *variables* PR_AGENT_MODEL
# and PR_AGENT_FALLBACK_MODELS (a JSON list) without editing the generated workflow.
PR_AGENT_DEFAULT_MODELS = {
    "gemini": ("gemini/gemini-3.8-flash", '["gemini/gemini-3.5-flash-lite"]'),
    "anthropic": ("anthropic/claude-sonnet-4-6", '["anthropic/claude-haiku-4-5-20251001"]'),
}


def render_workflow_pr_agent() -> str:
    """PR review with The-PR-Agent/pr-agent (MIT, BYOK); API keys come only from repository secrets."""
    gm, gf = PR_AGENT_DEFAULT_MODELS["gemini"]
    am, af = PR_AGENT_DEFAULT_MODELS["anthropic"]
    return _fill(PR_AGENT_TEMPLATE, gemini_model=gm, gemini_fallback=gf, anthropic_model=am, anthropic_fallback=af)


PR_AGENT_TEMPLATE = """name: PR Agent

# PR review via The-PR-Agent/pr-agent (MIT, BYOK). Configuration: .pr_agent.toml.
# Generated by khepri (`khepri init --refresh` rewrites it); edit the template in khepri-kb.
#
# Triggers:
#   1. Automatic (/review once): pull_request [opened, ready_for_review] for non-draft,
#      same-repo PRs only. Never on synchronize/push, reopened, drafts, or fork PRs.
#   2. On-demand comment: a PR comment starting with /review, /improve, /describe or /ask
#      from an OWNER, MEMBER or COLLABORATOR.
#   3. On-demand label: applying the `review` label to a same-repo PR runs /review only
#      (pull_request triggers never fire on issues, so the paper-queue `review` label is unaffected).
#
# Repository secrets (Settings -> Secrets and variables -> Actions -> Secrets), set EITHER ONE:
#   - GEMINI_API_KEY     Google AI Studio key (default model <<gemini_model>>)
#   - ANTHROPIC_API_KEY  Anthropic Console key (default model <<anthropic_model>>)
#   If both are set, GEMINI_API_KEY is preferred. GITHUB_TOKEN is provided by Actions.
#   With neither set, the job passes with a warning instead of reviewing. Setup guide:
#   https://github.com/gwaybio/khepri-kb#pr-agent-review-setup
# Optional repository variables (Settings -> Secrets and variables -> Actions -> Variables):
#   - PR_AGENT_MODEL            override the model, e.g. anthropic/claude-sonnet-4-6
#   - PR_AGENT_FALLBACK_MODELS  override the fallbacks as a JSON list, e.g. ["anthropic/claude-haiku-4-5-20251001"]

on:
  issue_comment:
    types: [created]
  pull_request:
    types: [opened, ready_for_review, labeled]

permissions:
  contents: read
  issues: write
  pull-requests: write

concurrency:
  group: pr-agent-${{ github.event.pull_request.number || github.event.issue.number }}
  cancel-in-progress: false

jobs:
  pr_agent:
    name: PR-Agent review
    runs-on: ubuntu-latest
    timeout-minutes: 10
    if: >-
      github.event.sender.type != 'Bot' && (
        (
          github.event_name == 'issue_comment' &&
          github.event.issue.pull_request &&
          (
            github.event.comment.author_association == 'OWNER' ||
            github.event.comment.author_association == 'MEMBER' ||
            github.event.comment.author_association == 'COLLABORATOR'
          ) &&
          (
            startsWith(github.event.comment.body, '/review') ||
            startsWith(github.event.comment.body, '/improve') ||
            startsWith(github.event.comment.body, '/describe') ||
            startsWith(github.event.comment.body, '/ask')
          )
        ) ||
        (
          github.event_name == 'pull_request' &&
          github.event.pull_request.head.repo.full_name == github.repository &&
          (
            (
              (github.event.action == 'opened' || github.event.action == 'ready_for_review') &&
              !github.event.pull_request.draft
            ) ||
            (
              github.event.action == 'labeled' &&
              github.event.label.name == 'review'
            )
          )
        )
      )

    steps:
      - name: Select LLM provider from repository secrets
        id: provider
        env:
          HAS_GEMINI: ${{ secrets.GEMINI_API_KEY != '' }}
          HAS_ANTHROPIC: ${{ secrets.ANTHROPIC_API_KEY != '' }}
          MODEL_OVERRIDE: ${{ vars.PR_AGENT_MODEL }}
          FALLBACK_OVERRIDE: ${{ vars.PR_AGENT_FALLBACK_MODELS }}
        run: |
          set -euo pipefail
          if [ "$HAS_GEMINI" = "true" ]; then
            model="<<gemini_model>>"
            fallback='<<gemini_fallback>>'
            echo "Using Google AI Studio provider (GEMINI_API_KEY)"
          elif [ "$HAS_ANTHROPIC" = "true" ]; then
            model="<<anthropic_model>>"
            fallback='<<anthropic_fallback>>'
            echo "Using Anthropic provider (ANTHROPIC_API_KEY)"
          else
            msg="PR-Agent review skipped: neither GEMINI_API_KEY nor ANTHROPIC_API_KEY is set as a repository secret. Setup: https://github.com/gwaybio/khepri-kb#pr-agent-review-setup"
            echo "::warning title=PR-Agent not configured::$msg"
            echo "$msg" >> "$GITHUB_STEP_SUMMARY"
            echo "enabled=false" >> "$GITHUB_OUTPUT"
            exit 0
          fi
          echo "enabled=true" >> "$GITHUB_OUTPUT"
          if [ -n "${MODEL_OVERRIDE:-}" ]; then model="$MODEL_OVERRIDE"; fi
          if [ -n "${FALLBACK_OVERRIDE:-}" ]; then fallback="$FALLBACK_OVERRIDE"; fi
          echo "model=$model" >> "$GITHUB_OUTPUT"
          echo "fallback=$fallback" >> "$GITHUB_OUTPUT"
          echo "Model: $model (fallbacks: $fallback)"

      - name: Run PR-Agent
        if: steps.provider.outputs.enabled == 'true'
        # Pinned to The-PR-Agent/pr-agent release v0.51.0
        uses: The-PR-Agent/pr-agent@e34269a5faca6de7c5ef29b0a8eee417ee3019d0
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          config.model: ${{ steps.provider.outputs.model }}
          config.fallback_models: ${{ steps.provider.outputs.fallback }}
          GOOGLE_AI_STUDIO.GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
          GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
          ANTHROPIC.KEY: ${{ secrets.ANTHROPIC_API_KEY }}
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
          github_action_config.pr_actions: '["opened", "ready_for_review", "labeled"]'
          github_action_config.auto_review: "true"
          github_action_config.auto_describe: "false"
          github_action_config.auto_improve: "false"
          github_action_config.handle_push_trigger: "false"
"""


def render_pr_agent_toml(cfg: KhepriConfig) -> str:
    """`.pr_agent.toml`: reviewer settings plus this repository's khepri invariants."""
    pi = cfg.project.pi_name
    return f"""# PR-Agent configuration for {cfg.project.slug} (The-PR-Agent/pr-agent, MIT, BYOK)
#
# Model selection lives in .github/workflows/pr-agent.yml, which uses whichever repository secret
# is configured (GEMINI_API_KEY or ANTHROPIC_API_KEY; the repository variable PR_AGENT_MODEL
# overrides the model). Never put an API key in this file.
# Generated by khepri (`khepri init --refresh` rewrites it); edit the template in khepri-kb.

[config]
output_run_details = true
publish_output_progress = false
verbosity_level = 0

[github_action_config]
# Auto-review once when a non-draft, same-repo PR is opened or marked ready for review;
# never auto-run on push/synchronize, reopened, drafts, or fork PRs.
# On-demand: labeling a same-repo PR with `review` runs /review only; manual /review,
# /improve, /describe, and /ask PR comments from OWNER/MEMBER/COLLABORATOR are also supported.
pr_actions = ["opened", "ready_for_review", "labeled"]
auto_review = true
auto_describe = false
auto_improve = false
handle_push_trigger = false

[pr_reviewer]
require_score_review = false
require_tests_review = true
require_estimate_effort_to_review = true
require_security_review = true
require_can_be_split_review = false
require_ticket_analysis_review = true
inline_key_issues = true
persistent_comment = true
persistent_finding_state = true
show_previous_findings_summary = true
num_max_findings = 6
min_finding_confidence = 7
enable_help_text = false
enable_review_labels_security = false
enable_review_labels_effort = false

extra_instructions = \"\"\"\\
Focus on real bugs, security risks, and drift from this repository's invariants. Skip stylistic nitpicks.

Check these {cfg.project.slug} invariants whenever relevant:
1. Three PR categories (see AGENTS.md and .github/CODEOWNERS):
   - Category 1 (Agent Harness, PR required, {pi} approves): AGENTS.md, .agents/.
   - Category 2 (Scientific Governance, PR required, {pi} approves): khepri.yaml, scientific-governance/scientific-claim-rules/, scientific-governance/claim-validation-harness/, scientific-governance/approved-graph-snapshots/, claims/schema.json, DESIGN.md, .github/CODEOWNERS.
   - Category 3 (Everything else): claims, graph seeds, CI, docs, tests.
2. Generated files: AGENTS.md, claims/schema.json, claim_contract.yaml, the claim validator, .github/workflows/, .github/ISSUE_TEMPLATE/, scripts/*.sh and this file are rendered by khepri-kb and rewritten by `khepri init --refresh`. Flag hand edits to them: the change belongs upstream in khepri-kb.
3. Claims: claims/{{pending,secondary,accepted,rejected}}/ JSON files are the only source of truth for the graph; every claim keeps a verbatim source_quote, and only `uv run khepri ids accept|reject` assigns C####/R#### IDs.
4. Python environment: all repo commands and CI steps use `uv run khepri ...`, `uv run python` or `uv run pytest`, never bare `python3`, private venvs, or `pip install`.
5. Git worktree and bot identity hygiene: scripts/docs must never instruct agents to edit/pull in the shared checkout, run `git config user.name` or `user.email`, pass `--no-verify`, or force-push to `main`.
6. No user or agent tagging: generated GitHub comments, workflow YAML comments, and scripts must not emit at-mentions (tagging handles sends email).
7. Secrets hygiene: `NEO4J_PASSWORD` and API keys only come from environment variables or GitHub secrets, never hardcoded and never given a fallback default value.
8. Documentation drift: when a PR changes governance rules, schemas, workflows, or push guards, flag human-facing docs (README.md, DESIGN.md, METHODS.md, scientific-governance/README.md) left out of sync.
\"\"\"

[pr_code_suggestions]
committable_code_suggestions = false
extra_instructions = \"\"\"\\
Only suggest concrete bug fixes, security fixes, or invariant-enforcement improvements.
Skip formatting/style nitpicks, and never include at-mention handles in suggestions.
\"\"\"

[pr_description]
publish_labels = false
generate_ai_title = false
add_original_user_description = true
enable_help_text = false
enable_help_comment = false

[pr_questions]
enable_help_text = false

[ignore]
glob = [
  "uv.lock",
  "claims/provenance.csv",
]
"""


def _claim_types(cfg: KhepriConfig) -> list[str]:
    from khepri.templates.governance import render_claim_schema

    return list(json.loads(render_claim_schema(cfg))["properties"]["claim_type"]["enum"])


_STRENGTH_OPTIONS = (
    '        - "5 — Definitive (independent replication, or foundational proof accepted as consensus)"\n'
    '        - "4 — Strong (well-powered clinical study, replicated cohort)"\n'
    '        - "3 — Moderate (validated preclinical, small clinical)"\n'
    '        - "2 — Preliminary (single study, case report)"\n'
    '        - "1 — Speculative (expert opinion, hypothesis)"\n'
)


def render_issue_template_claim(cfg: KhepriConfig) -> str:
    ext, gnd, ver = cfg.agent("extractor"), cfg.agent("grounder"), cfg.agent("verifier")
    cur, gb = cfg.agent("curator"), cfg.agent("graph_builder")
    types = "".join(f"        - {t}\n" for t in _claim_types(cfg))
    verified = (
        f'        - label: "Verified — {ver.name} confirmed (if requested)"\n' if cfg.project.include_verifier else ""
    )
    return f"""name: "Claim: Lifecycle Tracking"
description: "Track a single claim from extraction through graph insertion."
title: "[CLAIM] "
labels: ["claim", "pending"]
body:
  - type: input
    id: claim_id
    attributes:
      label: Claim ID
      description: "The pending ID (from `uv run khepri ids pending`), or the C#### ID once accepted."
      placeholder: "e.g. pending_1a2b3c4d or C0042"
    validations:
      required: true

  - type: textarea
    id: claim_text
    attributes:
      label: Claim text
      description: "Declarative, falsifiable statement. Max 500 chars."
      placeholder: "e.g. Loss of the disease gene increases downstream pathway activity in patient-derived cells"
    validations:
      required: true

  - type: dropdown
    id: claim_type
    attributes:
      label: Claim type
      options:
{types}    validations:
      required: true

  - type: dropdown
    id: evidence_strength
    attributes:
      label: Evidence strength
      options:
{_STRENGTH_OPTIONS}    validations:
      required: true

  - type: input
    id: source
    attributes:
      label: Source (PMID or DOI)
      placeholder: "PMID:12345678 or DOI:10.xxxx/yyyy"
    validations:
      required: true

  - type: input
    id: extracting_agent
    attributes:
      label: Extracted by
      placeholder: "{ext.handle}"
    validations:
      required: true

  - type: checkboxes
    id: status
    attributes:
      label: Lifecycle status
      options:
        - label: "Extracted — JSON in claims/pending/ ({ext.name})"
        - label: "Grounded — semantic_triple set ({gnd.name})"
        - label: "Validated — passes `uv run khepri validate`"
{verified}        - label: "Curated — {cur.name} accepted (C#### assigned)"
        - label: "In graph — {gb.name} rebuilt the graph"
"""


def render_issue_template_curation(cfg: KhepriConfig) -> str:
    cur, gb, orch = cfg.agent("curator"), cfg.agent("graph_builder"), cfg.agent("orchestrator")
    return f"""name: "Curation: {cur.name} Review Session"
description: "Batch curation request for {cur.name} to review pending claims."
title: "[{cur.tag}] Curate: "
labels: ["curation", "{cur.handle}", "pending"]
body:
  - type: textarea
    id: claim_ids
    attributes:
      label: Pending claim IDs to review
      placeholder: "pending_1a2b3c4d, pending_5e6f7a8b"
    validations:
      required: true

  - type: textarea
    id: context
    attributes:
      label: Context
      description: "Any background {orch.name} wants {cur.name} to consider"
      placeholder: "These claims all come from one trial paper. Focus on whether the evidence strength assignments are correct."

  - type: dropdown
    id: priority
    attributes:
      label: Priority
      options:
        - High — blocking graph insertion
        - Normal
    validations:
      required: true

  - type: checkboxes
    id: checklist
    attributes:
      label: "{cur.name} checklist"
      options:
        - label: Review each claim JSON in claims/pending/
        - label: Check evidence_strength against scientific-governance/scientific-claim-rules/evidence_rubric.yaml
        - label: "Accept: `uv run khepri ids accept <pending_id>` (assigns C####, moves to claims/accepted/), hand off to {gb.name}, close the claim issue"
        - label: "Reject: `uv run khepri ids reject <pending_id>` records the rejected event with its rejection_class and reason; close with an explanation"
        - label: Spot-check 1 accepted claim at random for audit
        - label: Comment on this issue with an accept/reject summary
"""


def render_issue_template_engineering(cfg: KhepriConfig) -> str:
    eng, orch = cfg.agent("infra_engineer"), cfg.agent("orchestrator")
    return f"""name: "Engineering: {eng.name}"
description: "Assign {eng.name} to fix scientific infrastructure: validator, claim tooling, grounding and fetch code, seeds, databases."
title: "[{eng.tag}] "
labels: ["engineering", "{eng.handle}", "pending"]
body:
  - type: dropdown
    id: area
    attributes:
      label: Area
      options:
        - Graph build / seeds / Cypher
        - CI/CD workflows
        - Graph database
        - Python tooling (fetcher, extractor, validator)
        - Testing harness (non-spec code only)
        - Dependencies / environment
        - Documentation
        - Other
    validations:
      required: true

  - type: textarea
    id: description
    attributes:
      label: Description
      description: "What is broken or needs building? Include error messages, CI run URLs, or file paths."
    validations:
      required: true

  - type: textarea
    id: diagnosis
    attributes:
      label: "Diagnosis (from {orch.name})"
      description: "What {orch.name} believes the root cause is. {eng.name} should verify before acting."
      placeholder: "e.g. the seed loader drops the first statement when a seed file starts with comments. See the failing CI run."

  - type: input
    id: directed_by
    attributes:
      label: Directed by
      value: "{orch.name}"
    validations:
      required: true

  - type: checkboxes
    id: checklist
    attributes:
      label: "{eng.name} checklist"
      options:
        - label: Reproduce the failure locally or confirm via CI logs
        - label: Fix root cause (not just symptoms)
        - label: Run affected tests locally (`uv run pytest -q`) before pushing
        - label: "If touching the agent harness (AGENTS.md, .agents/) or scientific governance (khepri.yaml, scientific-governance/ rules, harness, snapshots, claims/schema.json, .github/CODEOWNERS): open a PR, do NOT push directly to main"
        - label: "If the file is generated by khepri (`khepri init --refresh` rewrites it): fix it upstream in khepri-kb instead"
        - label: "Commit with message: fix(<area>): <description>"
        - label: Comment on this issue with what was changed and why
        - label: Confirm CI is green after the fix
"""


def render_issue_template_graph_task(cfg: KhepriConfig) -> str:
    gb, cur = cfg.agent("graph_builder"), cfg.agent("curator")
    return f"""name: "Graph Task: {gb.name}"
description: "Graph building, analysis, schema changes, or exploration."
title: "[{gb.tag}] "
labels: ["graph", "{gb.handle}", "pending"]
body:
  - type: dropdown
    id: task_type
    attributes:
      label: Task type
      options:
        - Write claims to graph
        - Graph analysis (centrality, community, paths)
        - Schema change (new node label or edge type)
        - Query development
        - Migration
        - Exploration
    validations:
      required: true

  - type: textarea
    id: description
    attributes:
      label: Description
      placeholder: "What needs to happen and why"
    validations:
      required: true

  - type: textarea
    id: claim_ids
    attributes:
      label: Claim IDs (if writing to graph)
      placeholder: "C0042, C0043 (must be in claims/accepted/)"

  - type: checkboxes
    id: schema_change
    attributes:
      label: If schema change
      options:
        - label: "GitHub issue opened + {cur.name} approved before proceeding"
        - label: Migration file created in knowledge-graph/migrations/
        - label: edge_constraints.yaml or node_schemas.yaml updated (governance PR)
        - label: "Specs approved by {cfg.project.pi_name} or {cur.name}"
"""


def render_issue_template_verification(cfg: KhepriConfig) -> str:
    ver, orch = cfg.agent("verifier"), cfg.agent("orchestrator")
    return f"""name: "Verification: {ver.name} Deep-Dive"
description: "Assign {ver.name} to verify a specific claim against primary sources and raw data."
title: "[{ver.tag}] Verify: "
labels: ["verification", "{ver.handle}", "pending"]
body:
  - type: input
    id: claim_id
    attributes:
      label: Claim ID
      placeholder: "e.g. pending_1a2b3c4d or C0042"
    validations:
      required: true

  - type: textarea
    id: claim_text
    attributes:
      label: Claim text
      placeholder: "Paste the claim text from the JSON file"
    validations:
      required: true

  - type: dropdown
    id: current_strength
    attributes:
      label: Current evidence strength
      options:
        - "5 — Definitive"
        - "4 — Strong"
        - "3 — Moderate"
        - "2 — Preliminary"
        - "1 — Speculative"
    validations:
      required: true

  - type: textarea
    id: verification_task
    attributes:
      label: What to verify
      placeholder: "e.g. Confirm the reported pathway activation using the raw GEO dataset cited in the paper."
    validations:
      required: true

  - type: input
    id: directed_by
    attributes:
      label: Directed by
      value: "{orch.name}"
    validations:
      required: true

  - type: checkboxes
    id: checklist
    attributes:
      label: "{ver.name} checklist"
      options:
        - label: Search the graph for existing corroborating/conflicting claims
        - label: Pull raw data if available (disease data portals, GEO, DepMap, GitHub)
        - label: Run computational analysis if applicable
        - label: Report SUPPORTED / CONTRADICTED / INCONCLUSIVE
        - label: Comment on this issue with finding + confidence + evidence (read-only audit; no claim edits)
"""


def render_issue_template_question(cfg: KhepriConfig) -> str:
    stat = cfg.agent("statistician")
    acur = cfg.agent("assertion_curator")
    orch = cfg.agent("orchestrator")
    return f"""name: "[QUESTION] Scientific question for {stat.name} (Assertion Tier)"
description: Submit a {cfg.disease.short_name} scientific question to inform future research & Assertion waves.
title: "[QUESTION] "
labels: ["question", "{stat.handle}"]
body:
  - type: markdown
    attributes:
      value: |
        Submit a scientific question about {cfg.disease.name} ({cfg.disease.short_name}).
        Your question will be logged to inform future literature waves and Assertion synthesis ({stat.name} -> {acur.name}).

  - type: textarea
    id: question
    attributes:
      label: Scientific question
      description: State one specific {cfg.disease.short_name} question (ideally naming the population/model and outcome).
    validations:
      required: true

  - type: dropdown
    id: trigger
    attributes:
      label: Source / trigger
      options:
        - asked_user
        - asked_pi ({cfg.project.pi_name})
        - asked_orchestrator ({orch.name})
        - paper_discussion
        - corpus_disagreement
    validations:
      required: true

  - type: input
    id: contributor_name
    attributes:
      label: Contributor name or handle (optional — for credit)
      description: Leave blank to remain anonymous.
    validations:
      required: false

  - type: input
    id: contributor_credentials
    attributes:
      label: Contributor role, affiliation, or ORCID (optional — for credit)
    validations:
      required: false

  - type: textarea
    id: context
    attributes:
      label: Additional context or references (optional)
      description: Any relevant PMIDs, trial names, or clinical context.
    validations:
      required: false
"""


def render_workflow_sync_authors(cfg: KhepriConfig) -> str:
    return f"""name: Sync author credits (OpenAlex)

# Weekly OpenAlex author & institution credit sync for processed papers.
# Generated by khepri (`khepri init --refresh` rewrites it); edit the template in khepri-kb.

on:
  schedule:
    - cron: "0 7 * * 0"
  workflow_dispatch:

permissions:
  contents: write

jobs:
  sync-authors:
    runs-on: ubuntu-latest
    timeout-minutes: 20
    steps:
      - uses: actions/checkout@v7
      - uses: astral-sh/setup-uv@v7
        with:
          enable-cache: true
      - name: Install dependencies
        run: uv sync
      - name: Sync OpenAlex author metadata
        run: uv run khepri sync-authors --apply
      - name: Commit updated author tables
        run: |
          git config user.name "github-actions[bot]"
          git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
          git add literature/authors.jsonl literature/institutions.jsonl literature/paper_authors.jsonl 2>/dev/null || true
          if ! git diff --cached --quiet; then
            git commit -m "chore(literature): sync OpenAlex author credits"
            git push origin main
          fi
"""


def github_automation_files(cfg: KhepriConfig) -> list[tuple[str, str]]:
    """(destination, content) for every khepri-owned GitHub automation file (rewritten on --refresh).

    Includes the existing ci/update-stats/pages/paper_read files so the scaffold can take the
    whole set from here. verification.yml is only emitted when the verifier role is enabled.
    """
    wf = ".github/workflows"
    it = ".github/ISSUE_TEMPLATE"
    files = [
        (f"{wf}/ci.yml", render_workflow_ci(cfg)),
        (f"{wf}/update-stats.yml", render_workflow_update_stats(cfg)),
        (f"{wf}/pages.yml", render_workflow_pages(cfg)),
        (f"{wf}/daily-health.yml", render_workflow_daily_health(cfg)),
        (f"{wf}/sync-authors.yml", render_workflow_sync_authors(cfg)),
        (f"{wf}/pr-agent.yml", render_workflow_pr_agent()),
        (f"{wf}/cited-pmids.yml", render_workflow_cited_pmids()),
        (f"{wf}/biolink-mappings.yml", render_workflow_biolink()),
        (".github/dependabot.yml", render_dependabot()),
        (".pre-commit-config.yaml", render_pre_commit_config()),
        (".pr_agent.toml", render_pr_agent_toml(cfg)),
        (f"{it}/paper_read.yml", render_issue_template_paper_read(cfg)),
        (f"{it}/claim.yml", render_issue_template_claim(cfg)),
        (f"{it}/curation.yml", render_issue_template_curation(cfg)),
        (f"{it}/engineering.yml", render_issue_template_engineering(cfg)),
        (f"{it}/graph_task.yml", render_issue_template_graph_task(cfg)),
        (f"{it}/question.yml", render_issue_template_question(cfg)),
    ]
    if cfg.project.include_verifier:
        files.append((f"{it}/verification.yml", render_issue_template_verification(cfg)))
    return files
