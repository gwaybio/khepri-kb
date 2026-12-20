# Graph design decisions and process pitfalls

## Time in the graph
- Claim files carry `source_date` and `source_year`; Publication nodes carry `year`. An edge's `first_reported` is derived from the earliest `source_date` among its claims. Check what the writer actually stores on Claim nodes (`node_schemas.yaml`, the builder) before promising a time slice: where the Claim node carries no date, a time slice dates a claim through its Publication (DESIGN.md G2d).
- An as-of-year slice is a read-only query (there is no khepri command for it; write it against the built graph): an edge is in the slice if at least one of its `claim_ids` belongs to a claim dated at or before the cutoff.
- Two clocks, no history inside the graph (DESIGN.md B6): the paper clock is in the graph; the curation clock ("what had we accepted on date D") is a rebuild of the graph from the claim files at the git commit of D. Do not add event nodes, dated edge versions or snapshot storage.
- Seed nodes and edges have no claim and so no year, with one exception: a slice dates a claim-less seed edge by its ISO `approval_date` property, so give rare dated seed facts (approvals) that property. Every other seed node and edge appears in NO slice.

## Keep rare facts simple ({{pi_name}}'s standing steer)
- When a thing exists a handful of times (e.g. the few regulatory approvals for the disease), represent it as seed data with `source` and a date property on the edge. Do NOT propose a new evidence type, strength tuning, or harness for it. Count the instances before proposing machinery.
- Check an agent's proposed `evidence_type` and `evidence_strength` against `evidence_rubric.yaml` before relaying: a regulatory decision is not a clinical study, strength 4 means a single well-powered clinical study, several independent cohorts or replicated preclinical work (strength 5 needs independent replication), and a DOI field must never carry a URL. Choosing the number that makes a rule pass is the failure.
- Seeds stay: protected tests may assert seed facts against a bootstrapped graph, so read them before proposing to delete a seed. A seed fact that is wrong (e.g. an unsourced trial summary) is removed by editing the seed. Every entity node is keyed by its CURIE in one `id` property (DESIGN.md G3a, `node_schemas.yaml`).
- Seed nodes are keyed on `id` and edges on subject, predicate, object and `result_polarity`; the builder reads the seeds and merges claims onto them.

## Consistency fixes and the temporal arc
- Before relaying an agent's graph "consistency fix", ask what it does to the temporal arc of knowledge: a fix that moves the only record of an approval back to "in trials" is a regression of knowledge.

## Applying changes to the live graph
- The graph is rebuilt in full from the seeds and `claims/accepted` by `uv run khepri build-graph` (DESIGN.md G9); nothing replays migrations. Rehearse on a scratch instance first, then a live dry run, then the apply, each with {{pi_name}}'s go; schema first (`--schema-only`), because old constraints can block the build. Scratch rehearsals miss old constraints unless you load an export with them.
- The claim file is the source; an edit reaches the graph at the next rebuild, and `uv run khepri build-graph --check` reports whether the running graph equals a fresh build.
- A non-human gene (e.g. a yeast ortholog) is a valid Gene node: Gene is keyed on its NCBIGene `id` and `hgnc_id` is optional.

## Git / process pitfalls
- Local hooks and git config live outside the repository, so GitHub Actions runners never have them. Nightly jobs push to main from a fresh clone and are not affected by the hook; read the workflow file before accepting an agent's claim that a guard blocks CI or needs a bypass variable.
- `node_schemas.yaml` lives in `scientific-governance/scientific-claim-rules/`, so changes to it are scientific-governance PRs, even when an agent says it is not protected.
- Agents have pushed to main when asked for a PR; verify with `git log origin/main` after each agent report.
- Image-only paywalled PDFs: {{extractor.name}} needs the OCR extra (`uv sync --extra ocr`, ~4GB, in the extractor's worktree) and `uv run khepri clean-text --input <pdf> --force-ocr`; "verbatim" then means against OCR text, so gene names and numbers need a page-image check by {{verifier.name}} before claims are accepted.
