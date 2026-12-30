<p align="center">
  <img src="docs/logo.png" alt="khepri-kb logo" width="220" />
</p>

# khepri-kb

**A disease-agnostic agentic AI harness for compiling biomedical primary literature into evidence-graded, Biolink-compatible knowledge graphs.**

Named after **Khepri** — the scarab beetle rolling the sun across the horizon — `khepri-kb` turns a fresh GitHub repository into a complete, self-auditing multi-agent literature curation system in minutes. Every claim is falsifiable, linked to a verbatim source quote, grounded to canonical ontology CURIEs, validated in CI, and deterministically compiled into an embedded LadybugDB property graph (with optional Neo4j support).

`khepri-kb` abstracts and generalizes the agentic harness pioneered in [nf1-swarm](https://github.com/gwaybio/nf1-swarm).

---

## Why Khepri-KB?

Biomedical knowledge for rare and complex diseases lives fragmented across decades of primary literature. Building a high-trust knowledge base with AI agents requires more than prompts — it requires **scientific governance and engineering guardrails**:

- **FETA two-stage pipeline:** Separates literature extraction (`extractor`, verbatim quotes + ECO evidence types) from ontology CURIE grounding (`grounder`, RTX-KG2 / Biolink / OLS4), followed by read-only adversarial verification (`verifier`) and PI-level curation (`curator`).
- **Assertions, Question QC & MCP Oracle (v0.2.0):** Mines open questions from paper Discussions into git-native `questions/backlog.jsonl`, synthesizes bounded-scope categorical Assertions (`established`, `supported`, `conflicting`, `refuted`, `insufficient`) via deterministic hybrid RRF search and adversarial `counter_search`, curates them independently (`assertion_curator`), and exposes the compiled LadybugDB graph through an 11-tool read-only Model Context Protocol (MCP) oracle (`khepri mcp`).
- **Git as the source of truth:** Claims live as JSON files in `claims/{pending,secondary,accepted,rejected}/` (review-sourced secondary leads are kept apart and excluded from stats) and Assertions live in `assertions/{pending,accepted/<verdict>,rejected}/`, protected by JSON Schema + YAML governance contracts, per-worktree bot attribution hooks, and `CODEOWNERS` PR gates.
- **Zero-collision parallelism:** Serialized `flock` worktree pushes and atomic `C####`/`R####` ID counters allow multiple papers to move concurrently without merge conflicts or duplicate IDs.
- **Living observability out of the box:** Automated GitHub Actions update README KPI stats (including unique triples), generate three live literature figures (timeline CDF with disease milestones, NIH iCite & OpenAlex subfield CDF, 5-year Open Access vs. paywalled coverage), and publish a responsive GitHub Pages site.

---

## Quickstart

### 1. Install `khepri-kb`

```bash
uv tool install git+https://github.com/gwaybio/khepri-kb.git
# or add to a project with uv:
uv add git+https://github.com/gwaybio/khepri-kb.git
```

Once releases are on PyPI (`.github/workflows/release.yml`, triggered by a `vX.Y.Z` tag), `uv add khepri-kb` works too. The import package is `khepri`; an unrelated PyPI project is also named `khepri`, so don't install both in one environment.

### 2. Initialize a new disease knowledge base

Create a `khepri.yaml` (or pass CLI flags directly):

```bash
khepri init ./tsc-kb \
  --slug tsc-kb \
  --disease "Tuberous Sclerosis Complex" \
  --short-name TSC \
  --repo myorg/tsc-kb \
  --pi-name "Jane Doe" \
  --pi-email "jane@example.org" \
  --pi-github "janedoe" \
  --mondo MONDO:0001734 \
  --genes TSC1 TSC2
```

### 3. Verify health, configure GitHub labels, and seed your first papers

```bash
cd tsc-kb
uv sync --extra dev --extra docs
uv run khepri doctor
uv run khepri github-setup
uv run khepri seed --pmids 8269512 9242607 --dry-run
```

---

## Declarative Configuration (`khepri.yaml`)

Every scaffolded repository stores its disease scope, milestones, scope-drift terms, and agent roster in a single file (`khepri.yaml`). Generic default role names are used out of the box, and any role can be renamed with a one-line override:

```yaml
version: 1
project:
  slug: tsc-kb
  github_repo: myorg/tsc-kb
  pi_name: Jane Doe
  pi_email: jane@example.org
  pi_github: janedoe
disease:
  name: Tuberous Sclerosis Complex
  short_name: TSC
  mondo_id: MONDO:0001734
  core_genes: [TSC1, TSC2]
  milestones:
    - year: 1993
      label: TSC2 gene cloned
    - year: 1997
      label: TSC1 gene cloned
    - year: 2010
      label: Everolimus FDA approval
agents:
  orchestrator: Orchestrator      # Rename to any persona name, e.g. "Atlas"
  extractor: Extractor            # e.g. "Scout"
  grounder: Grounder
  verifier: Verifier
  curator: Curator
  statistician: Statistician
  graph_builder: Graph Builder
  infra_engineer: Infra Engineer
  devops: DevOps
```

## Upgrading an existing repository (`khepri init . --refresh`)

The same command applies `khepri.yaml` edits (e.g. renamed agents) and upgrades a repository to the installed khepri-kb. Upgrade the package first, preview, then apply:

```bash
uv lock --upgrade-package khepri-kb && uv sync
uv run khepri init . --refresh --dry-run     # plan only: what is created, updated, kept, removed, and why
uv run khepri init . --refresh               # apply; then `khepri doctor`, `pytest -q`, review `git diff`, commit
```

It is generic: it does not apply hand-written patches, it re-renders every file khepri generates and compares, file by file, using `.khepri/manifest.json` (commit it), which records the khepri version and a hash of every file khepri last wrote.

| File class | Examples | On refresh |
|---|---|---|
| **khepri-owned** | `AGENTS.md`, souls, role skills, `claims/schema.json`, `claim_contract.yaml`, validator, workflows, `scripts/`, Cypher schema, site assets | Rewritten to the current template. **Blocked** if edited since khepri wrote it (or uncommitted in git); `--force` backs it up to `.khepri/backup/` and replaces it. |
| **PI-owned** | `README.md`, `DESIGN.md`, `METHODS.md`, `pyproject.toml`, `evidence_rubric.yaml`, `edge_constraints.yaml`, `node_schemas.yaml`, `CODEOWNERS` | Updated only if never edited; otherwise kept and reported as drift (`--propose` writes the new template to `.khepri/proposed/` to diff). `.gitignore` and the khepri-kb dependency only get missing lines/extras added. |
| **Not generated** | `claims/`, seeds, `literature/`, `agent_skills/`, `logs/`, your own workflows and scripts | Never read or written. |

Also: files an older khepri generated but no longer does are removed if unedited (kept with a warning if edited); legacy layouts are migrated (`knowledge_graph/` → `knowledge-graph/`, `swarm_memory/` run log → `logs/`) unless both old and new exist; refresh refuses to downgrade (manifest newer than the installed khepri) without `--force`. Repos created before the manifest existed get a warning that local edits cannot be detected: review `git diff` before committing.

---

## Graph backends

Set `project.graph_backend` in `khepri.yaml` (or `khepri init --graph-backend`):

- `ladybug` (default, also for a `khepri.yaml` without the key): an embedded single-file LadybugDB database at `knowledge-graph/<slug>.lbug` (`uv sync --extra ladybug`); no server, built in a temp dir and swapped in only when every check passes.
- `neo4j`: a Neo4j server; `NEO4J_URI` / `NEO4J_PASSWORD` from the environment, live writes gated by `KHEPRI_BUILD_LIVE=1`. 
- `both`: both databases from the same claims. `khepri build-graph` builds LadybugDB unless you pass `--backend neo4j` (or `--backend all`).

Both are built from the same plan (`claims/accepted/` + `knowledge-graph/seeds/`) and run the same checks. Claim IDs never need the database: `khepri ids accept|reject` uses a local lock-guarded counter shared by every worktree.

## PR-Agent review setup

Generated repositories include `.github/workflows/pr-agent.yml`, an LLM code review of pull requests ([The-PR-Agent/pr-agent](https://github.com/The-PR-Agent/pr-agent), bring your own key). Until a key is configured the job passes with a warning, "PR-Agent not configured", and links back here. To turn it on:

1. Get an API key. **Either** a Google AI Studio key (https://aistudio.google.com/apikey) **or** an Anthropic Console key (https://console.anthropic.com/settings/keys). If both are set, Gemini is used.
2. In the disease repository go to **Settings → Secrets and variables → Actions → Secrets → New repository secret**. Name it `GEMINI_API_KEY` or `ANTHROPIC_API_KEY` and paste the key. From the command line:
   ```bash
   gh secret set GEMINI_API_KEY --repo <owner>/<repo>      # prompts for the value
   ```
3. Optional: override the model with the repository **variables** `PR_AGENT_MODEL` (e.g. `anthropic/claude-sonnet-4-6`) and `PR_AGENT_FALLBACK_MODELS` (a JSON list).
4. Test it: comment `/review` on an open PR, or add the `review` label.

It runs automatically once when a non-draft PR from the same repository is opened or marked ready, and on demand via `/review`, `/improve`, `/describe` or `/ask` comments from owners, members and collaborators. Never on pushes or fork PRs. Reviewer instructions, including the repository's khepri invariants, are in `.pr_agent.toml`.

## Default Agent Roles

| Role | Default Handle | Responsibility |
|---|---|---|
| `orchestrator` | `orchestrator` | Issue board routing, workflow coordination, audit & stats |
| `extractor` | `extractor` | FETA Stage 1: primary literature extraction with verbatim quotes |
| `grounder` | `grounder` | FETA Stage 2: ontology CURIE grounding (Biolink / RTX-KG2) |
| `verifier` | `verifier` | Read-only adversarial fact-checking (`supported` / `contradicted` / `unresolved`) |
| `curator` | `curator` | PI-level curation (`C####` accepted / `R####` rejected) |
| `statistician` | `statistician` | Evidence synthesis: bounded-scope categorical Assertions via hybrid RRF & adversarial `counter_search` |
| `assertion_curator` | `assertion-curator` | Independent Assertion curation (`A####` accepted / `AR####` rejected) against `assertion_contract.yaml` |
| `graph_builder` | `graph-builder` | Deterministic LadybugDB / Neo4j graph rebuilds from `claims/accepted/` and `assertions/accepted/` |
| `infra_engineer` | `infra-engineer` | Validators, lookup helpers, and seed data |
| `devops` | `devops` | GitHub Actions, hooks, stats/plots, and GitHub Pages |

---

## CLI Reference

```text
khepri init <dir>         Scaffold a new disease knowledge base (or --refresh [--dry-run] [--propose] [--force] to upgrade one)
khepri github-setup       Create standard issue labels on GitHub
khepri seed               PubMed-verify, deduplicate, and open paper-reading issues
khepri doctor             Audit config, governance files, profiles, and validator health
khepri validate           Run JSON Schema, claim contract, rubric, and folder invariant checks
khepri stats              Refresh README.md KPI table (claims, unique triples, papers)
khepri plots              Regenerate timeline CDF, iCite/OpenAlex fields CDF, and OA stacked chart
khepri pages              Build static GitHub Pages site from README.md
khepri ids                pending hex ID; accept/reject a claim (C####/R#### from a local lock-guarded counter); resurrect
khepri assertion-ids      Assign Assertion IDs and lifecycle transitions (accept/reject/return)
khepri questions          Manage the git-native question backlog (validate, score-readiness, record-mined, ingest)
khepri search             Deterministic fused RRF, entity, path, text, and cluster search over accepted claims
khepri evidence-packet    Emit selected accepted claims and same-publication context at a Git revision
khepri similar-assertions Nominate candidate duplicate Assertion pairs by wording and shared claims
khepri mcp                Run the 11-tool read-only LadybugDB Model Context Protocol (MCP) oracle server
khepri queue              list-ready, dedup-check, queue-cited, rescue-paywalled, record-processed, push-worktree, log-run
khepri build-graph        Deterministically dry-run, check, or apply claims & Assertions to the graph (LadybugDB or Neo4j)
khepri verify-paper       Verify a PMID / DOI / free-text query against PubMed before queueing it
khepri fetch              Fetch metadata + full text (local PDF, PMC, Europe PMC, Unpaywall, bioRxiv)
khepri clean-text         PDF / PMC article -> markdown, optional OCR (`uv sync --extra ocr`)
khepri lookup-ids         Resolve a claim's taxon, cell line/type, tissue, assay, allele, ECO IDs to labels
khepri batch-ground       Batch ontology CURIE resolution via SRI Name Resolver, Node Normalizer, and OLS4
khepri normalize-variant  HGVS -> GRCh38 genomic + MANE Select c./p. via VariantValidator
khepri check-review-batch Verify curator disposition coverage against an expected list of pending claim IDs
khepri refresh-entity-names Backfill missing names in knowledge-graph/seeds/entity_names.csv
khepri sync-authors       Sync OpenAlex author & institution credit tables for processed papers
khepri eval-harness       A/B behavioural eval of harness text between two git refs
khepri close-graphed-issues  Close paper issues whose claims are all accepted and in the graph (auto after live --apply)
```

## License

BSD-3-Clause. See [LICENSE](LICENSE).
