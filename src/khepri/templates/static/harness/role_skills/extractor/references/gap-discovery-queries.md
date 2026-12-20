# Gap Discovery Cypher Queries

These queries require the dual-encoding schema (typed direct edges + reified Claim nodes with HAS_SUBJECT/HAS_OBJECT). They are not possible with generic ABOUT edges. Check labels and edge types against `edge_constraints.yaml` before running.

## Pattern 1: Druggable gaps

Mechanistic neighbors (proteins, pathways within 2 hops) of the disease's core gene that have no drug targeting a disease they are linked to by any edge. Replace `<core gene CURIE>` with the gene's `NCBIGene:` id.

```cypher
MATCH (g:Gene {id:"<core gene CURIE>"})
      -[:ACTIVATES|INHIBITS|PART_OF*1..2]-(target)
WHERE target:Protein OR target:Pathway
AND NOT EXISTS {
  MATCH (d:Drug)-[:TREATS]->(dis:Disease)-[e]-(target)
}
RETURN target.id, target.name, labels(target)
```

Use case: therapeutic hypothesis generation. Finds candidates for drug repurposing or novel target identification.

## Pattern 2: Fragile evidence

High-strength claims backed by only one source — most vulnerable to publication bias or non-replication.

```cypher
MATCH (s)-[r:TREATS|CAUSES]->(o)
WHERE size(r.claim_ids) = 1
WITH s, r, o
MATCH (c:Claim {claim_id: r.claim_ids[0]})-[:EXTRACTED_FROM]->(p:Publication)
RETURN s.id, type(r) AS predicate, o.id,
       p.pmid, c.evidence_strength
ORDER BY c.evidence_strength DESC
```

Use case: prioritizes {{extractor.name}}'s literature search for corroborating or contradicting evidence. Highest-value targets for {{statistician.name}}'s bias assessment.

## Pattern 3: Disputed territory

Entity pairs where contradictory claims exist — the scientific frontier.

```cypher
MATCH (c1:Claim)-[:CONTRADICTS]-(c2:Claim)
WITH c1, c2
MATCH (c1)-[:HAS_SUBJECT]->(s)<-[:HAS_SUBJECT]-(c2),
      (c1)-[:HAS_OBJECT]->(o)<-[:HAS_OBJECT]-(c2)
MATCH (c1)-[:EXTRACTED_FROM]->(p1:Publication), (c2)-[:EXTRACTED_FROM]->(p2:Publication)
OPTIONAL MATCH (s)-[e1]->(o) WHERE c1.claim_id IN e1.claim_ids
OPTIONAL MATCH (s)-[e2]->(o) WHERE c2.claim_id IN e2.claim_ids
RETURN s.id, s.name,
       type(e1) AS pred1,
       type(e2) AS pred2,
       o.id, o.name,
       c1.evidence_strength AS str1,
       c2.evidence_strength AS str2,
       p1.pmid AS pmid1,
       p2.pmid AS pmid2
```

Use case: maps where the {{disease_short}} literature disagrees. These triples deserve the most rigorous bias assessment. Combined with {{verifier.name}}'s CONTRADICTS edges, this produces a disagreement map.
