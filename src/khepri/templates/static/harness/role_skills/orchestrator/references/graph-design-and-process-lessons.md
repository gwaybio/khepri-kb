# Graph design decisions and process pitfalls

## Time in the graph
- Claim files carry `source_date` and `source_year`; Publication nodes carry `year`. An edge's `first_reported` is derived from the earliest `source_date` among its claims. Check what the writer actually stores on Claim nodes (`node_schemas.yaml`, the builder) before promising a time slice.
- Two clocks, no history inside the graph: the paper clock is in the graph; the curation clock ("what had we accepted on date D") is a rebuild of the graph from the claim files at the git commit of D. Do not add event nodes, dated edge versions or snapshot storage.
- Seed nodes and edges have no claim and so no year unless the seed carries a date property; they appear in no time slice otherwise.

## Keep rare facts simple (standing steer)
- When a thing exists a handful of times (e.g. the few regulatory approvals for the disease), represent it as seed data with `source` and a date property on the edge. Do NOT propose a new evidence type, strength tuning, or harness for it. Count the instances before proposing machinery.
- Check an agent's proposed `evidence_type` and `evidence_strength` against `evidence_rubric.yaml` before relaying: a regulatory decision is not a clinical study, and a DOI field must never carry a URL. Choosing the number that makes a rule pass is the failure.
- A seed fact that is wrong (e.g. an unsourced trial summary) is removed by editing the seed. Every entity node is keyed by its CURIE in one `id` property; seed edges are keyed on subject, predicate, object and `result_polarity`; the builder reads the seeds and merges claims onto them.

## Consistency fixes and the temporal arc
- Before relaying an agent's graph "consistency fix", ask what it does to the temporal arc of knowledge: a fix that moves the only record of an approval back to "in trials" is a regression of knowledge.

## Applying changes to the live graph
- The graph is rebuilt in full from the seeds and `claims/accepted` by `uv run khepri build-graph`. Rehearse on a scratch instance first, then a live dry run, then the apply, each with {{pi_name}}'s go; schema first (`--schema-only`), because old constraints can block the build. Scratch rehearsals miss old constraints unless you load an export with them.
- The claim file is the source; an edit reaches the graph at the next rebuild, and `uv run khepri build-graph --check` reports whether the running graph equals a fresh build.
- A non-human gene is a valid Gene node: Gene is keyed on its NCBIGene `id` and `hgnc_id` is optional.
