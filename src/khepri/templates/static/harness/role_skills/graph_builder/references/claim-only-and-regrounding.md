# Claims without a triple and re-grounded claims

## Claims without a triple (DESIGN.md A7, G4)
The builder links the Claim to every entity in `related_nodes` with HAS_OBJECT and writes no summary edge, so the claim is not on any entity-to-entity edge. A claim with no triple cannot have a HAS_SUBJECT link (the build stops). Nothing to do per claim: the file is the record.

## Re-grounded claims
When {{grounder.name}} changes a claim's triple or `related_nodes` in the claim file, rebuild. The old links and edges are not edited: the build replaces the whole graph, so nothing is left over. A claim with a changed predicate or polarity ends up on its new edge only.

## Entities with no seed node
The builder creates the entity node from the claim's `related_nodes` identifier, with the name from `knowledge-graph/seeds/entity_names.csv` or, failing that, the id alone, and counts it as `id_only`. Adding a name means adding an `id,name` row to that file.

## Testing
Use a dry run (no flag) or `--check`; both roll back.
