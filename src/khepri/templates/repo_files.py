"""Parameterized repository, GitHub Actions, site, and literature file renderers."""
from __future__ import annotations

import json
from datetime import date

from khepri.config import KhepriConfig


def render_pyproject_toml(cfg: KhepriConfig) -> str:
    pkg_name = cfg.project.slug
    return f"""[project]
name = "{pkg_name}"
version = "0.1.0"
description = "Evidence-graded biomedical knowledge graph for {cfg.disease.name} ({cfg.disease.short_name}), powered by Khepri-KB."
readme = "README.md"
requires-python = ">=3.11"
dependencies = [
    "{cfg.project.khepri_spec}",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0",
]
docs = [
    "matplotlib>=3.9",
    "numpy>=2.0",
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
"""


def render_codeowners(cfg: KhepriConfig) -> str:
    owner = f"@{cfg.project.pi_github}"
    return f"""# Human-owned scientific governance and agent harness files require PI approval.
/khepri.yaml                                      {owner}
/AGENTS.md                                        {owner}
/DESIGN.md                                        {owner}
/.github/CODEOWNERS                               {owner}
/claims/schema.json                               {owner}
/scientific-governance/scientific-claim-rules/    {owner}
/scientific-governance/claim-validation-harness/  {owner}
/scientific-governance/approved-graph-snapshots/  {owner}
/.hermes/profiles/                                {owner}
/.agents/                                         {owner}
"""


def render_agents_md(cfg: KhepriConfig) -> str:
    ext = cfg.agent("extractor")
    gnd = cfg.agent("grounder")
    ver = cfg.agent("verifier")
    cur = cfg.agent("curator")
    gb = cfg.agent("graph_builder")
    stat = cfg.agent("statistician")
    orch = cfg.agent("orchestrator")

    return f"""# Agent Protocol — {cfg.project.slug}

## Mission

Compile the known history of **{cfg.disease.name}** (`{cfg.disease.short_name}`) biology and clinical
outcomes into a rigorous, traversable, evidence-graded knowledge graph. Every claim is falsifiable,
traceable to a verbatim source quote, and graded by the strength of its evidence.

Your role, rules, and skills live in `.hermes/profiles/<handle>/SOUL.md`.

## The Claim Path

A claim moves from paper to graph: **{ext.name}** extracts it, **{gnd.name}** grounds it to ontology
CURIEs, **{ver.name}** audits it when needed, **{cur.name}** accepts or rejects it, **{gb.name}**
builds the Neo4j graph deterministically, and **{stat.name}** scores confidence as independent
evidence accumulates. **{orch.name}** coordinates routing; **{cfg.project.pi_name}** is the human PI.

Claims live in `claims/pending/`, `claims/accepted/`, and `claims/rejected/`. `claims/schema.json`
and `scientific-governance/claim-validation-harness/claim_validator.py` define a valid claim.

## Worktrees & Shared Checkout

Work in a dedicated git worktree, one per task:

```bash
scripts/new_worktree.sh <handle> <branch> [suffix]
```

Never switch branches, pull, or edit files directly in the shared checkout.

## Pushing & Protected Paths

- Push branches with a full refspec: `git push origin <branch>:<branch>`.
- Changes to the **agent harness** (`khepri.yaml`, `AGENTS.md`, `.agents/`, `.hermes/`) and
  **scientific governance** (`scientific-governance/scientific-claim-rules/`,
  `scientific-governance/claim-validation-harness/`, `scientific-governance/approved-graph-snapshots/`,
  `claims/schema.json`, `DESIGN.md`, `.github/CODEOWNERS`) MUST reach `main` through a pull request.
- Claims, literature logs, stats, and non-governance tooling may be pushed via
  `uv run khepri queue push-worktree --worktree <path> --remove`.
- Never force-push and never use `--no-verify` on a bot commit.

## Commits & Identity

Every bot commit uses your per-worktree identity (`<Name> ({cfg.project.slug}) <handle@{cfg.project.bot_domain}>`)
and includes the trailer:

```text
{cfg.coauthor_trailer}
```

Never run plain `git config user.name` or `git config user.email` — all worktrees share `.git/config`.

## Issues & Comments

- Comment on the originating paper issue at each stage starting with `[AgentName]` and using
  `STATUS:`, `BLOCKER:`, or `QUESTION:`.
- Never `@`-tag people or agents in issues or PRs.

## Neo4j & Python Environment

- Neo4j URI `{cfg.project.neo4j_uri}`, user `{cfg.project.neo4j_user}`. Password comes strictly from
  `NEO4J_PASSWORD` (never hardcoded, no fallback).
- Always run Python through `uv run ...` (never bare `python3`).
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
3. **Deterministic graph construction:** **{gb.name}** rebuilds [Neo4j](https://neo4j.com/)
   transactionally from `claims/accepted/` so claim JSON files remain the sole source of truth,
   while **{stat.name}** scores publication bias and independent replication.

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


def render_workflow_ci() -> str:
    return """name: CI

on:
  push:
    branches: [main]
  pull_request:
    branches: [main]

jobs:
  validate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
      - run: uv sync --extra dev
      - name: Validate claims and folder invariants
        run: uv run khepri validate
      - name: Run harness tests
        run: uv run pytest -q || test $? -eq 5
"""


def render_workflow_update_stats() -> str:
    return """name: Update Stats & Literature Figures

on:
  workflow_dispatch:
  push:
    branches: [main]
    paths:
      - "claims/**"
      - "literature/processed.md"
  schedule:
    - cron: "0 6 * * *"

permissions:
  contents: write

jobs:
  update:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
      - run: uv sync --extra docs
      - name: Refresh README KPI stats
        run: uv run khepri stats
      - name: Regenerate literature figures
        run: uv run khepri plots
      - name: Commit updated stats and figures
        run: |
          if git status --porcelain README.md literature/ | grep -q .; then
            git config user.name "github-actions[bot]"
            git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
            git add README.md literature/
            git commit -m "chore(stats): refresh README stats and literature figures"
            git push
          fi
"""


def render_workflow_pages() -> str:
    return """name: Deploy GitHub Pages

on:
  workflow_dispatch:
  push:
    branches: [main]
    paths:
      - "README.md"
      - "docs/**"
      - "literature/*.png"
      - "site/**"
      - "khepri.yaml"

permissions:
  contents: read
  pages: write
  id-token: write

concurrency:
  group: pages
  cancel-in-progress: true

jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
      - run: uv sync
      - name: Build static site from README.md
        run: uv run khepri pages --output _site
      - uses: actions/upload-pages-artifact@v3
        with:
          path: _site

  deploy:
    needs: build
    runs-on: ubuntu-latest
    environment:
      name: github-pages
      url: ${{ steps.deployment.outputs.page_url }}
    steps:
      - id: deployment
        uses: actions/deploy-pages@v4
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
