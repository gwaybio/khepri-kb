"""Parameterized scientific governance & schema renderers for Khepri-KB."""
from __future__ import annotations

import json
from datetime import date

from khepri.config import KhepriConfig


def render_claim_schema(cfg: KhepriConfig) -> str:
    """Render `claims/schema.json` with dynamic agent enum and generic RefSeq HGVS patterns."""
    ext = cfg.agent("extractor")
    gnd = cfg.agent("grounder")
    cur = cfg.agent("curator")
    stat = cfg.agent("statistician")

    agent_handles = [a.handle for a in cfg.ordered_agents()] + ["human"]
    # Preserve order while deduplicating
    seen: set[str] = set()
    unique_handles = [h for h in agent_handles if not (h in seen or seen.add(h))]

    schema = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "title": f"{cfg.project.slug} Claim",
        "description": (
            f"A structured scientific claim extracted from primary literature about "
            f"{cfg.disease.name} biology or clinical outcomes"
        ),
        "type": "object",
        "required": [
            "claim_text",
            "claim_type",
            "evidence_strength",
            "evidence_type",
            "status",
            "curation_history",
            "source_date",
            "agent_type",
            "knowledge_level",
        ],
        "additionalProperties": False,
        "properties": {
            "claim_id": {
                "type": ["string", "null"],
                "pattern": "^[CR][0-9]{4,}$",
                "description": (
                    "Permanent C####+ ID (4+ digits) for accepted claims, R####+ for rejected "
                    "claims. Null while pending."
                ),
            },
            "pending_id": {
                "type": ["string", "null"],
                "pattern": "^[0-9a-f]{8}$",
                "description": f"8-char hex ID assigned at extraction by {ext.name}. Cleared on acceptance/rejection.",
            },
            "resurrected_from": {
                "type": ["string", "null"],
                "pattern": "^R[0-9]{4,}$",
                "description": "R####+ ID of a rejected claim resurrected by new evidence. Null for original claims.",
            },
            "claim_text": {"type": "string", "minLength": 20, "maxLength": 500},
            "claim_type": {
                "type": "string",
                "enum": [
                    "molecular_function",
                    "pathway_interaction",
                    "clinical_outcome",
                    "genetic_association",
                    "drug_response",
                    "phenotype_association",
                    "model_validation",
                ],
            },
            "evidence_strength": {"type": "integer", "minimum": 1, "maximum": 5},
            "evidence_type": {
                "type": "string",
                "enum": [
                    "ECO:0000180",
                    "ECO:0000179",
                    "ECO:0000178",
                    "ECO:0000181",
                    "ECO:0007672",
                    "ECO:0000044",
                    "ECO:0000034",
                    "ECO:0000033",
                ],
                "description": (
                    "Closed list of eight ECO terms defined in claim_contract.yaml evidence_types. "
                    "ECO:0000033 is exclusively for secondary claims."
                ),
            },
            "source_pmid": {
                "type": "string",
                "pattern": "^PMID:[0-9]+$",
                "description": "Source paper as PMID:12345678.",
            },
            "source_doi": {
                "type": "string",
                "pattern": "^DOI:10\\.\\S+$",
                "description": "Source paper as DOI:10.xxxx/yyyy.",
            },
            "source_title": {"type": ["string", "null"]},
            "source_year": {"type": ["integer", "null"], "minimum": 1880, "maximum": 2035},
            "source_date": {
                "type": "string",
                "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                "description": "ISO publication date (YYYY-MM-DD) from PubMed.",
            },
            "status": {
                "type": "string",
                "enum": ["pending", "under_verification", "verified", "accepted", "rejected"],
                "description": "Current lifecycle state; must match the latest curation_history event.",
            },
            "related_nodes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["label", "identifier"],
                    "properties": {
                        "label": {"type": "string"},
                        "identifier": {"type": "string"},
                        "edge_type": {"type": "string"},
                    },
                },
            },
            "notes": {"type": ["string", "null"]},
            "supporting_dois": {
                "type": "array",
                "description": f"Additional independent papers supporting this claim (PMID:... or DOI:...). Read by {stat.name}.",
                "items": {"type": "string", "pattern": "^(PMID:[0-9]+|DOI:10\\.\\S+)$"},
                "default": [],
            },
            "confidence_score": {
                "type": ["number", "null"],
                "minimum": 0.0,
                "maximum": 1.0,
                "description": f"Bias-adjusted confidence score (0-1) computed by {stat.name}. Null until scored.",
            },
            "independence_flags": {
                "type": "array",
                "description": "Notes on correlated evidence (same lab, cohort, or dataset).",
                "items": {"type": "string"},
                "default": [],
            },
            "semantic_triple": {
                "type": ["object", "null"],
                "description": "Structured predication grounded to canonical ontology CURIEs.",
                "properties": {
                    "subject": {"type": "string"},
                    "subject_id": {
                        "type": "string",
                        "description": "Canonical CURIE, e.g. NCBIGene:672 or UniProtKB:P38398",
                        "pattern": "^[A-Za-z][A-Za-z0-9._-]*:[^\\s|]+$",
                    },
                    "predicate": {
                        "type": "string",
                        "description": "Must match an edge type in edge_constraints.yaml predicate_mapping",
                    },
                    "object": {"type": "string"},
                    "object_id": {
                        "type": "string",
                        "pattern": "^[A-Za-z][A-Za-z0-9._-]*:[^\\s|]+$",
                    },
                    "result_polarity": {
                        "type": "string",
                        "enum": ["positive", "negative"],
                        "default": "positive",
                        "description": "Whether the study observed the effect (positive) or absence of effect (negative).",
                    },
                },
                "required": ["subject", "predicate", "object"],
                "additionalProperties": False,
            },
            "source_tier": {
                "type": "string",
                "enum": ["primary", "secondary"],
                "default": "primary",
                "description": "primary = original study (claims/pending, accepted, rejected); secondary = review restating cited_pmids (lives in claims/secondary/, excluded from graph and README stats, cannot be accepted).",
            },
            "cited_pmids": {
                "type": "array",
                "items": {"type": "string", "pattern": "^PMID:[0-9]{6,8}$"},
                "description": "Primary PMIDs restated by a secondary-source claim.",
            },
            "source_quote": {
                "type": ["string", "null"],
                "maxLength": 1000,
                "description": (
                    f"Verbatim sentence(s) from the source paper supporting this claim. "
                    f"Populated by {ext.name} at extraction and audited by {cur.name}."
                ),
            },
            "bel_notation": {
                "type": ["string", "null"],
                "description": "Optional Biological Expression Language notation.",
            },
            "curation_history": {
                "type": "array",
                "minItems": 1,
                "description": "Chronological agent audit trail (extracted -> grounded -> verified -> accepted/rejected).",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["event", "date", "agent"],
                    "properties": {
                        "event": {
                            "type": "string",
                            "enum": [
                                "extracted",
                                "grounded",
                                "verified",
                                "accepted",
                                "rejected",
                                "resurrected",
                            ],
                        },
                        "date": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"},
                        "agent": {"type": "string", "enum": unique_handles},
                        "reason": {"type": ["string", "null"]},
                        "rejection_class": {"type": "string", "enum": ["structural", "biological"]},
                    },
                    "if": {
                        "properties": {"event": {"const": "rejected"}},
                        "required": ["event"],
                    },
                    "then": {"required": ["rejection_class"]},
                },
            },
            "literature_history": {
                "type": "array",
                "description": "Chronological record of later papers reinforcing or contradicting this claim.",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["event", "pmid", "date"],
                    "properties": {
                        "event": {"type": "string", "enum": ["reinforced_by", "contradicted_by"]},
                        "pmid": {"type": "string", "pattern": "^PMID:[0-9]+$"},
                        "date": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"},
                    },
                },
            },
            "agent_type": {
                "type": "string",
                "enum": [
                    "text_mining_agent",
                    "manual_validation_of_automated_agent",
                    "manual_agent",
                ],
                "description": "Biolink agent_type derived from curation_history.",
            },
            "knowledge_level": {
                "type": "string",
                "enum": [
                    "observation",
                    "statistical_association",
                    "knowledge_assertion",
                    "prediction",
                    "not_provided",
                ],
                "description": f"Biolink knowledge_level assigned per claim by {ext.name}.",
            },
            "organism": {"type": ["string", "null"]},
            "organism_id": {"type": ["string", "null"], "pattern": "^NCBITaxon:[0-9]+$"},
            "cell_line": {"type": ["string", "null"]},
            "cell_line_id": {"type": ["string", "null"], "pattern": "^CVCL_[A-Z0-9]+$"},
            "cell_type": {"type": ["string", "null"]},
            "cell_type_id": {"type": ["string", "null"], "pattern": "^CL:[0-9]+$"},
            "tissue": {"type": ["string", "null"]},
            "tissue_id": {"type": ["string", "null"], "pattern": "^UBERON:[0-9]+$"},
            "genotype": {"type": ["string", "null"]},
            "genotype_id": {"type": ["string", "null"], "pattern": "^MGI:[0-9]+$"},
            "construct": {"type": ["string", "null"]},
            "assay": {"type": ["string", "null"]},
            "assay_id": {"type": ["string", "null"], "pattern": "^OBI:[0-9]+$"},
            "variant": {
                "type": ["object", "null"],
                "additionalProperties": False,
                "required": ["text", "reference_sequence"],
                "description": (
                    f"HGVS variant record. text and reference_sequence come verbatim from the paper; "
                    f"{gnd.name} fills genomic/MANE RefSeq HGVS normalization with tool, version, and date."
                ),
                "properties": {
                    "text": {"type": "string", "minLength": 1},
                    "reference_sequence": {"type": "string", "minLength": 1},
                    "genomic_hgvs": {"type": "string", "pattern": "^NC_[0-9]+\\.[0-9]+:g\\.\\S+$"},
                    "mane_c_hgvs": {"type": "string", "pattern": "^NM_[0-9]+\\.[0-9]+:c\\.\\S+$"},
                    "mane_p_hgvs": {"type": "string", "pattern": "^NP_[0-9]+\\.[0-9]+:p\\.\\S+$"},
                    "tool": {"type": "string", "minLength": 1},
                    "tool_version": {"type": "string", "minLength": 1},
                    "normalized_date": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"},
                },
            },
        },
        "anyOf": [{"required": ["source_pmid"]}, {"required": ["source_doi"]}],
    }
    return json.dumps(schema, indent=2) + "\n"


def render_claim_contract(cfg: KhepriConfig) -> str:
    cur = cfg.agent("curator")
    gnd = cfg.agent("grounder")
    gb = cfg.agent("graph_builder")
    today = date.today().isoformat()
    return f"""# TRUSTED SPECIFICATION — HUMAN-OWNED
# Only {cfg.project.pi_name} or {cur.name} may modify this file (PR required).
# Formal scientific contract defining a valid claim in {cfg.project.slug}.

version: "3.0"
authority: "{cfg.project.pi_name} + {cur.name}"
last_reviewed: "{today}"

claim_types:
  molecular_function:
    description: "What a molecule does (enzyme activity, binding, localization)"
    min_evidence_strength: 2
    allowed_evidence_types:
      - ECO:0000181
      - ECO:0000178
      - ECO:0000179
      - ECO:0007672
      - ECO:0000044
      - ECO:0000033
    required_related_node_labels: [Gene, Protein]

  pathway_interaction:
    description: "How molecules interact in a signaling pathway"
    min_evidence_strength: 2
    allowed_evidence_types:
      - ECO:0000181
      - ECO:0000178
      - ECO:0000179
      - ECO:0000033
    required_related_node_labels: [Pathway]

  clinical_outcome:
    description: "Treatment outcome, prognosis, or clinical phenotype"
    min_evidence_strength: 2
    required_fields: [source_year]
    allowed_evidence_types:
      - ECO:0000180
      - ECO:0000033
    required_related_node_labels: [Disease]

  genetic_association:
    description: "Genotype-phenotype association or mutation effect"
    min_evidence_strength: 2
    allowed_evidence_types:
      - ECO:0000180
      - ECO:0000181
      - ECO:0000179
      - ECO:0000033
    required_related_node_labels: [Phenotype]

  drug_response:
    description: "Drug efficacy, mechanism, or resistance"
    min_evidence_strength: 2
    required_fields: [source_year]
    allowed_evidence_types:
      - ECO:0000180
      - ECO:0000179
      - ECO:0000178
      - ECO:0000181
      - ECO:0000033
    required_related_node_labels: [Drug]

  phenotype_association:
    description: "Clinical features, frequency, or severity"
    min_evidence_strength: 1
    allowed_evidence_types:
      - ECO:0000180
      - ECO:0000034
      - ECO:0000033
    required_related_node_labels: [Phenotype, Disease]

  model_validation:
    description: "Validity or utility of a {cfg.disease.short_name} model (cell line, animal model)"
    min_evidence_strength: 2
    allowed_evidence_types:
      - ECO:0000179
      - ECO:0000178
      - ECO:0000181
      - ECO:0000033
    required_related_node_labels: [CellLine]

global_rules:
  - claim_text must be a declarative, falsifiable statement (<= 500 characters)
  - at least one of source_pmid or source_doi must be present
  - curation_history must start with an extracted event and carry date and agent on every event
  - evidence_strength must be consistent with evidence_type (see evidence_rubric.yaml)
  - semantic_triple.predicate must be a key in edge_constraints.yaml predicate_mapping
  - rejected claims must carry rejection_class ('structural' -> route to {gnd.name}, 'biological' -> record via {gb.name})
  - pending claims must have pending_id (8-char hex) and claim_id null
  - accepted claims must have claim_id C####+; rejected claims R####+
  - every claim extracted on or after source_quote.required_from must include a verbatim source_quote
  - source_date (YYYY-MM-DD) is required on every claim

source_quote:
  required_from: "2020-01-01"
  min_length: 20
  must_differ_from_claim_text: true

source_tier:
  field: source_tier
  type: string
  enum: [primary, secondary]
  optional: true
  default: primary
  cited_pmids:
    type: array
    items: string
    required_when: "source_tier == secondary"
    forbidden_when: "source_tier == primary or source_tier absent"
  acceptance_rule: >
    A claim with source_tier: secondary cannot be accepted.
  strength_cap: 2
  secondary_evidence_type: ECO:0000033

evidence_types:
  "ECO:0000180": clinical study evidence
  "ECO:0000179": animal model system study evidence
  "ECO:0000178": in vivo assay evidence
  "ECO:0000181": in vitro assay evidence
  "ECO:0007672": computational evidence
  "ECO:0000044": sequence similarity evidence
  "ECO:0000034": author statement without traceable support
  "ECO:0000033": author statement supported by traceable reference

curation_history:
  events: [extracted, grounded, verified, accepted, rejected, resurrected]
  status_after:
    extracted: [pending]
    grounded: [pending, under_verification]
    verified: [verified]
    accepted: [accepted]
    rejected: [rejected]
    resurrected: [pending]
  accepted_by: [{cur.handle}, human]
  reason_required_for: [resurrected]

agent_type:
  default: text_mining_agent
  human_checked: manual_validation_of_automated_agent
  human_written: manual_agent

context_pairs:
  organism: organism_id
  cell_line: cell_line_id
  cell_type: cell_type_id
  tissue: tissue_id
  genotype: genotype_id
  assay: assay_id

variant_normalization:
  requires_when_normalized: [tool, tool_version, normalized_date]

domain_range_check:
  source: edge_constraints.yaml edge_types (from/to lists)
  node_type_source: related_nodes labels (matched by identifier to subject_id/object_id)
  enforcement: FAIL
  applies_to: [accepted, pending]
  missing_related_node: FAIL

related_nodes_unique_identifier:
  rule: >
    Within a single claim's related_nodes array, each identifier value must appear at most once.
  enforcement: FAIL
"""


def render_evidence_rubric(cfg: KhepriConfig) -> str:
    cur = cfg.agent("curator")
    return f"""# TRUSTED SPECIFICATION — HUMAN-OWNED
# Only {cfg.project.pi_name} or {cur.name} may modify this file (PR required).
# Five-level evidence strength scale mapped to ECO terms in claim_contract.yaml.

version: "2.0"
authority: "{cfg.project.pi_name} + {cur.name}"
enforcement: WARN

evidence_strength:
  5:
    label: "Definitive"
    description: >
      Two or more independent studies showing the same result (independent replication), or
      foundational biochemical/clinical proof accepted as scientific consensus.
    examples:
      - "Pathogenic loss-of-function variants in a causal disease gene disrupt its canonical pathway"
    allowed_evidence_types: ["ECO:0000180", "ECO:0000181", "ECO:0000179", "ECO:0000178"]

  4:
    label: "Strong"
    description: >
      Single well-powered clinical trial, multiple independent cohort studies,
      or replicated preclinical studies in validated disease models.
    examples:
      - "Targeted therapy achieves durable objective response in a Phase 2/3 clinical trial"
    allowed_evidence_types: ["ECO:0000180", "ECO:0000181", "ECO:0000179"]

  3:
    label: "Moderate"
    description: >
      Preclinical evidence in validated models, small but well-designed clinical cohorts,
      or cross-validated computational predictions.
    allowed_evidence_types: ["ECO:0000179", "ECO:0000178", "ECO:0000181", "ECO:0000180", "ECO:0007672", "ECO:0000044"]

  2:
    label: "Preliminary"
    description: >
      Single small study, case reports, early-phase observations, or unvalidated predictions.
    allowed_evidence_types: ["ECO:0000180", "ECO:0000178", "ECO:0000181", "ECO:0007672", "ECO:0000044", "ECO:0000034", "ECO:0000033"]

  1:
    label: "Speculative"
    description: >
      Expert opinion, theoretical framework, or hypothesis not yet tested experimentally.
    allowed_evidence_types: ["ECO:0000034", "ECO:0000033", "ECO:0007672", "ECO:0000044"]

consistency_rules:
  - evidence_strength: 5
    forbidden_evidence_types: ["ECO:0000034", "ECO:0000033"]
  - evidence_strength: 4
    forbidden_evidence_types: ["ECO:0000034", "ECO:0000033"]
  - evidence_strength: 1
    forbidden_evidence_types: ["ECO:0000180", "ECO:0000181"]
"""


def render_edge_constraints(cfg: KhepriConfig) -> str:
    cur = cfg.agent("curator")
    stat = cfg.agent("statistician")
    gb = cfg.agent("graph_builder")
    return f"""# TRUSTED SPECIFICATION — HUMAN-OWNED
# Only {cfg.project.pi_name} or {cur.name} may modify this file (PR required).
# Typed edge vocabulary for the Biolink-compatible dual-encoding knowledge graph.

version: "2.2"
authority: "{cfg.project.pi_name} + {cur.name}"

edge_types:
  ENCODES:
    from: [Gene]
    to: [Protein]
    biolink_predicate: "biolink:has_gene_product"

  ACTIVATES:
    from: [Protein]
    to: [Protein, Pathway]
    biolink_predicate: "biolink:affects"
    qualifier_slots:
      qualified_predicate: "biolink:causes"
      object_aspect_qualifier: "activity"
      object_direction_qualifier: "increased"

  INHIBITS:
    from: [Drug, Protein]
    to: [Protein, Pathway]
    biolink_predicate: "biolink:affects"
    qualifier_slots:
      qualified_predicate: "biolink:causes"
      object_aspect_qualifier: "activity"
      object_direction_qualifier: "decreased"

  TREATS:
    from: [Drug]
    to: [Disease, Phenotype]
    biolink_predicate: "biolink:treats"

  BENEFICIAL_IN_MODELS_OF:
    from: [Drug]
    to: [Disease, Phenotype]
    biolink_predicate: "biolink:beneficial_in_models_for"

  TARGETS:
    from: [Drug]
    to: [Gene, Protein]
    biolink_predicate: "biolink:physically_interacts_with"

  CAUSES:
    from: [Mutation]
    to: [Disease, Phenotype]
    biolink_predicate: "biolink:causes"

  GENE_ASSOCIATED_WITH_CONDITION:
    from: [Gene, Mutation]
    to: [Phenotype, Disease]
    biolink_predicate: "biolink:gene_associated_with_condition"

  HAS_PHENOTYPE:
    from: [Disease]
    to: [Phenotype]
    biolink_predicate: "biolink:has_phenotype"

  PART_OF:
    from: [Gene, Protein]
    to: [Pathway]
    biolink_predicate: "biolink:part_of"

  HOMOLOGOUS_TO:
    from: [Protein, Gene]
    to: [Protein, Gene]
    biolink_predicate: "biolink:homologous_to"

  FOUND_IN:
    from: [Gene, Dataset]
    to: [Dataset, Gene]
    biolink_predicate: "biolink:has_sequence_location"

  HAS_ADVERSE_EVENT:
    from: [Drug]
    to: [Phenotype, Disease]
    biolink_predicate: "biolink:has_adverse_event"

  HAS_SUBJECT:
    from: [Claim]
    to: [Gene, Protein, Pathway, Mutation, Phenotype, Disease, Drug,
         ClinicalTrial, CellLine, AnimalModel, Dataset]
    biolink_predicate: null

  HAS_OBJECT:
    from: [Claim]
    to: [Gene, Protein, Pathway, Mutation, Phenotype, Disease, Drug,
         ClinicalTrial, CellLine, AnimalModel, Dataset]
    biolink_predicate: null

  EXTRACTED_FROM:
    from: [Claim]
    to: [Publication]
    biolink_predicate: null

  SUPPORTS:
    from: [Claim]
    to: [Claim]
    biolink_predicate: null

  CONTRADICTS:
    from: [Claim]
    to: [Claim]
    biolink_predicate: null

  VALIDATED_IN:
    from: [Claim]
    to: [CellLine, AnimalModel]
    biolink_predicate: null

retired_edges:
  ABOUT:
    reason: "Replaced by typed HAS_SUBJECT/HAS_OBJECT + direct entity edges"
    retired_in: "v2.0"

  ASSOCIATED_WITH:
    reason: >
      Split into GENE_ASSOCIATED_WITH_CONDITION and HAS_PHENOTYPE for Biolink compliance.
    retired_in: "v2.0"
    transitional: false
    validator_behaviour:
      accepted: FAIL
      pending: FAIL
      rejected: EXEMPT

edge_properties:
  result_polarity:
    description: '"positive" (default) or "negative". Part of the coalescing key.'
    type: string
    enum: [positive, negative]
    default: positive

  biolink_predicate:
    description: 'Canonical Biolink Model predicate CURIE (e.g. "biolink:treats").'
    type: string

  claim_ids:
    description: "Array of C#### claim IDs supporting this edge with matching polarity."
    type: array
    items: string

  opposing_claim_count:
    description: "Count of opposing-polarity claims on the same triple; maintained by {stat.name}."
    type: integer
    default: 0
    maintained_by: {stat.handle}

# Qualifiers live here; {gb.name} writes them onto graph edges during deterministic builds.
predicate_mapping:
  ENCODES: "biolink:has_gene_product"
  ACTIVATES:
    biolink_predicate: "biolink:affects"
    qualified_predicate: "biolink:causes"
    object_aspect_qualifier: "activity"
    object_direction_qualifier: "increased"
  INHIBITS:
    biolink_predicate: "biolink:affects"
    qualified_predicate: "biolink:causes"
    object_aspect_qualifier: "activity"
    object_direction_qualifier: "decreased"
  TREATS: "biolink:treats"
  BENEFICIAL_IN_MODELS_OF: "biolink:beneficial_in_models_for"
  TARGETS: "biolink:physically_interacts_with"
  CAUSES: "biolink:causes"
  GENE_ASSOCIATED_WITH_CONDITION: "biolink:gene_associated_with_condition"
  HAS_PHENOTYPE: "biolink:has_phenotype"
  PART_OF: "biolink:part_of"
  HOMOLOGOUS_TO: "biolink:homologous_to"
  FOUND_IN: "biolink:has_sequence_location"
  HAS_ADVERSE_EVENT: "biolink:has_adverse_event"

forbidden_patterns:
  - description: "Circular SUPPORTS edges not permitted"
    pattern: "(a:Claim)-[:SUPPORTS]->(b:Claim)-[:SUPPORTS]->(a)"
  - description: "Self-referential edges not permitted"
    pattern: "(a)-[r]->(a) WHERE type(r) <> 'PART_OF'"
"""


def render_node_schemas(cfg: KhepriConfig) -> str:
    cur = cfg.agent("curator")
    return f"""# TRUSTED SPECIFICATION — HUMAN-OWNED
# Only {cfg.project.pi_name} or {cur.name} may modify this file (PR required).
# Every entity node is keyed by its canonical CURIE in `id` (Biolink / RTX-KG2 compatible).

version: "2.1"
authority: "{cfg.project.pi_name} + {cur.name}"

node_schemas:
  Gene:
    required: [id, symbol]
    optional: [hgnc_id, chromosome, locus, description, ncbi_gene_id]
    unique_on: [id]
    allowed_id_prefixes: ["NCBIGene:", "HGNC:"]

  Protein:
    required: [id, name]
    optional: [uniprot_id, function_summary, molecular_weight_kda]
    unique_on: [id]
    allowed_id_prefixes: ["UniProtKB:", "UMLS:"]

  Pathway:
    required: [id, name]
    optional: [kegg_id, reactome_id, description]
    unique_on: [id]
    allowed_id_prefixes: ["REACT:", "GO:"]

  Mutation:
    required: [id]
    optional: [hgvs_cdna, hgvs_protein, clinvar_id, variant_class, clinical_significance]
    unique_on: [id]
    allowed_id_prefixes: ["NC_"]

  Phenotype:
    required: [id, name]
    optional: [hpo_id, onset, frequency_in_disease, severity]
    unique_on: [id]
    allowed_id_prefixes: ["HP:", "MP:", "ZP:", "FBcv:", "WBPhenotype:", "APO:", "FYPO:", "UPHENO:", "EFO:", "NCIT:"]

  Disease:
    required: [id, name]
    optional: [omim_id, mondo_id, orpha_id, icd10, prevalence]
    unique_on: [id]
    allowed_id_prefixes: ["MONDO:", "UMLS:"]

  Drug:
    required: [id, name]
    optional: [mechanism, approval_status, fda_indication, chembl_id, chebi_id, brand_name]
    unique_on: [id]
    allowed_id_prefixes: ["CHEBI:", "UNII:", "PUBCHEM.COMPOUND:", "UMLS:"]

  ClinicalTrial:
    required: [id, phase]
    optional: [nct_id, title, status, outcome_summary, enrollment, year_start]
    unique_on: [id]
    allowed_id_prefixes: ["CLINICALTRIALS:"]

  Publication:
    required: []
    optional: [pmid, doi, title, year, journal, first_author]
    unique_on: [pmid, doi]
    at_least_one_of: [pmid, doi]

  Claim:
    required: [claim_id, claim_text, evidence_strength, evidence_type, claim_type, status, source_date, knowledge_level, agent_type]
    optional: [source_year,
               organism, organism_id, cell_line, cell_line_id, cell_type, cell_type_id, tissue, tissue_id,
               genotype, genotype_id, construct, assay, assay_id,
               reinforced_by, contradicted_by, notes]
    unique_on: [claim_id]

  CellLine:
    required: [id, name]
    optional: [cellosaurus_id, disease_gene_status, tissue_origin, species]
    unique_on: [id]
    allowed_id_prefixes: ["CVCL_"]

  AnimalModel:
    required: [id, name, genotype_summary]
    optional: [background_strain, species, source]
    unique_on: [id]
    allowed_id_prefixes: ["MGI:"]

  Dataset:
    required: [id, name, source_url]
    optional: [description, version, access_type]
    unique_on: [id]
"""


def render_design_md(cfg: KhepriConfig) -> str:
    return f"""# Architecture Decision Record — {cfg.project.slug}

This knowledge base is built on the **Khepri-KB** architecture: a Git-backed,
evidence-graded biomedical knowledge graph compiled by specialized AI agents
under human-owned scientific governance.

## Core Principles

1. **Claim files are the source of truth:** Accepted claims live in `claims/accepted/C####.json`,
   pending claims in `claims/pending/pending_<hex>.json`, and rejected claims in
   `claims/rejected/R####.json`. The knowledge graph is deterministically rebuilt from these files.
2. **FETA two-stage separation:** Extraction of falsifiable claims with verbatim `source_quote`s
   ({cfg.agent("extractor").name}) is strictly separated from ontology CURIE grounding
   ({cfg.agent("grounder").name}) so ontology lookup noise never contaminates literature reading.
3. **Dual-encoding Biolink graph:** Every accepted claim with a `semantic_triple` produces both a
   Layer-1 direct typed entity edge (coalesced by `(subject_id, predicate, object_id, result_polarity)`)
   and a Layer-2 reified `Claim` node linked via `HAS_SUBJECT`, `HAS_OBJECT`, and `EXTRACTED_FROM`.
4. **Human-owned scientific governance:** Schema, contracts, rubrics, and validators live under
   `scientific-governance/` and `claims/schema.json` and require a PR approved by
   `@{cfg.project.pi_github}`.
5. **Auditability and attribution:** Every commit carries its agent identity and the PI co-author
   trailer (`{cfg.coauthor_trailer}`), enforced by local git hooks.
"""


def render_methods_md(cfg: KhepriConfig) -> str:
    ext = cfg.agent("extractor")
    gnd = cfg.agent("grounder")
    ver = cfg.agent("verifier")
    cur = cfg.agent("curator")
    gb = cfg.agent("graph_builder")
    stat = cfg.agent("statistician")
    return f"""# Methods — {cfg.project.slug}

## Disease Scope

- **Disease:** {cfg.disease.name} (`{cfg.disease.short_name}`)
- **MONDO ID:** `{cfg.disease.mondo_id or "TBD"}`
- **OMIM ID:** `{cfg.disease.omim_id or "TBD"}`
- **Core genes:** {", ".join(f"`{g}`" for g in cfg.disease.core_genes) if cfg.disease.core_genes else "TBD"}

## Multi-Agent Claim Pipeline

1. **Extraction ({ext.name}):** Reads full-text primary literature and writes falsifiable claims
   with verbatim `source_quote`s, `source_date`, ECO `evidence_type`, and `evidence_strength` into
   `claims/pending/pending_<hex>.json`.
2. **Ontology Grounding ({gnd.name}):** Maps free-text biological entities to canonical Biolink /
   RTX-KG2 CURIEs (`NCBIGene`, `UniProtKB`, `MONDO`, `HP`, `CHEBI`, `REACT`, `GO`, `CL`, `UBERON`)
   and populates `semantic_triple` and `related_nodes`.
3. **Adversarial Verification ({ver.name}):** Read-only audit of flagged or ambiguous claims against
   source tables, figures, and errata, returning structured `supported_ids`, `contradicted_ids`, and
   `unresolved_ids`.
4. **Curation ({cur.name}):** Assigns permanent `C####` (accepted) or `R####` (rejected) IDs and
   enforces scientific governance contracts.
5. **Deterministic Graph Build ({gb.name}):** Rebuilds the graph (Neo4j or LadybugDB) from `claims/accepted/`
   and `knowledge-graph/seeds/` via `khepri build-graph`.
6. **Confidence Scoring ({stat.name}):** Evaluates independent-DOI replication and publication bias
   (PET-PEESE / RoBMA-PSMA) across accumulated evidence.
"""
