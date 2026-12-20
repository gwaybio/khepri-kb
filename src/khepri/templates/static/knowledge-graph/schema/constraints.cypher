// Khepri-KB Neo4j Constraints. Run before the graph is built (khepri build-graph --schema applies this file).
// Every entity node is keyed by its CURIE in `id` (DESIGN.md G3a, node_schemas.yaml v2.0). Publication keeps the bare
// pmid and doi, Claim keeps claim_id.
// The first block drops the constraints that keyed entities on a name, symbol or identifier property. It is safe on a
// database that never had them (IF EXISTS).

DROP CONSTRAINT gene_symbol_unique IF EXISTS;
DROP CONSTRAINT protein_name_unique IF EXISTS;
DROP CONSTRAINT pathway_name_unique IF EXISTS;
DROP CONSTRAINT disease_name_unique IF EXISTS;
DROP CONSTRAINT drug_name_unique IF EXISTS;
DROP CONSTRAINT phenotype_hpo_unique IF EXISTS;
DROP CONSTRAINT mutation_hgvs_unique IF EXISTS;
DROP CONSTRAINT trial_nct_unique IF EXISTS;

CREATE CONSTRAINT gene_id_unique IF NOT EXISTS FOR (n:Gene) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT protein_id_unique IF NOT EXISTS FOR (n:Protein) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT pathway_id_unique IF NOT EXISTS FOR (n:Pathway) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT mutation_id_unique IF NOT EXISTS FOR (n:Mutation) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT phenotype_id_unique IF NOT EXISTS FOR (n:Phenotype) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT disease_id_unique IF NOT EXISTS FOR (n:Disease) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT drug_id_unique IF NOT EXISTS FOR (n:Drug) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT trial_id_unique IF NOT EXISTS FOR (n:ClinicalTrial) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT cellline_id_unique IF NOT EXISTS FOR (n:CellLine) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT animalmodel_id_unique IF NOT EXISTS FOR (n:AnimalModel) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT dataset_id_unique IF NOT EXISTS FOR (n:Dataset) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT publication_pmid_unique IF NOT EXISTS FOR (p:Publication) REQUIRE p.pmid IS UNIQUE;
CREATE CONSTRAINT publication_doi_unique IF NOT EXISTS FOR (p:Publication) REQUIRE p.doi IS UNIQUE;
CREATE CONSTRAINT claim_id_unique IF NOT EXISTS FOR (c:Claim) REQUIRE c.claim_id IS UNIQUE;
// Note: property existence constraints require Neo4j Enterprise Edition.
// Validation is handled by claims/schema.json + scientific-governance/claim-validation-harness/claim_validator.py
