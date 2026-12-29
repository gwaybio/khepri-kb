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
                    "Permanent C####+ ID (4 or more digits, zero-padded to at least 4) for accepted "
                    "claims, R####+ for rejected claims. Null while pending."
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
                "description": (
                    "R####+ ID (4 or more digits, zero-padded to at least 4) of the rejected claim this "
                    "was resurrected from. Null for original claims."
                ),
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
                    "One term from the closed list of eight ECO terms in claim_contract.yaml evidence_types "
                    "(exact labels there). ECO:0000033 only on a secondary claim, and a secondary claim must "
                    "carry it (claim_validator.py)."
                ),
            },
            "source_pmid": {
                "type": "string",
                "pattern": "^PMID:[0-9]+$",
                "description": "The source paper as PMID:12345678.",
            },
            "source_doi": {
                "type": "string",
                "pattern": "^DOI:10\\.\\S+$",
                "description": "The source paper as DOI:10.xxxx/yyyy.",
            },
            "source_title": {"type": ["string", "null"]},
            "source_year": {"type": ["integer", "null"], "minimum": 1880, "maximum": 2035},
            "source_date": {
                "type": "string",
                "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                "description": (
                    "ISO publication date of the source paper (YYYY-MM-DD), from PubMed. The claim's primary "
                    "clock: what was known by a given date. source_year is the coarse form."
                ),
            },
            "status": {
                "type": "string",
                "enum": ["pending", "under_verification", "verified", "accepted", "rejected"],
                "description": (
                    "The current state. Must equal the state the latest curation_history event leads to "
                    "(claim_contract.yaml curation_history.status_after)."
                ),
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
                "description": (
                    f"Additional papers that support this claim, as PMID:... or DOI:.... Grows as evidence "
                    f"accumulates. {stat.name} reads this."
                ),
                "items": {"type": "string", "pattern": "^(PMID:[0-9]+|DOI:10\\.\\S+)$"},
                "default": [],
            },
            "confidence_score": {
                "type": ["number", "null"],
                "minimum": 0.0,
                "maximum": 1.0,
                "description": (
                    f"{stat.name}'s computed confidence (0-1), adjusted for publication bias. "
                    f"Null until {stat.name} has evaluated."
                ),
            },
            "independence_flags": {
                "type": "array",
                "description": "Notes on correlated evidence: same lab, same dataset, same first author.",
                "items": {"type": "string"},
                "default": [],
            },
            "semantic_triple": {
                "type": ["object", "null"],
                "description": "Structured predication grounded to ontology IDs. Subject-PREDICATE-object.",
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
                        "description": (
                            "Whether the paper found the effect (positive) or found that it does NOT hold "
                            "(negative, e.g. 'does not stimulate'). Optional; absent means positive, so existing "
                            "claims validate unchanged. The predicate stays the same and polarity inverts its "
                            "meaning. Part of the coalescing key (subject_id, predicate, object_id, "
                            "result_polarity): positive and negative evidence become separate edges. See "
                            "claim_contract.yaml (result_polarity rules)."
                        ),
                    },
                },
                "required": ["subject", "predicate", "object"],
                "additionalProperties": False,
            },
            "source_tier": {
                "type": "string",
                "enum": ["primary", "secondary"],
                "default": "primary",
                "description": (
                    "primary: extracted from the study itself (lives in claims/pending/, accepted/, or "
                    "rejected/). secondary: extracted from a review that restates another study's finding "
                    "(lives in claims/secondary/; excluded from graph and README stats); cited_pmids then "
                    "names the primary paper(s). Optional; absent means primary, so existing claims validate "
                    "unchanged. A secondary claim cannot be accepted (`khepri ids accept` refuses it). See "
                    "claim_contract.yaml source_tier."
                ),
            },
            "cited_pmids": {
                "type": "array",
                "items": {"type": "string", "pattern": "^PMID:[0-9]{6,8}$"},
                "description": (
                    "PMIDs of the primary paper(s) a secondary-source claim restates. Required and non-empty "
                    "when source_tier is secondary; absent or empty otherwise (enforced by claim_validator.py, "
                    "which needs the pair). Not supporting_dois: that field is independent evidence, a cited "
                    "paper is the thing the review restates. Each entry must resolve in PubMed "
                    "(check_cited_pmids.py, needs network)."
                ),
            },
            "source_quote": {
                "type": ["string", "null"],
                "maxLength": 1000,
                "description": (
                    f"Verbatim sentence(s) from the source paper that support this claim. Populated by "
                    f"{ext.name} at extraction. Used by {cur.name} for curation verification. Must be verbatim "
                    f"text, not a paraphrase. Max 1000 chars (one or two sentences). Optional in the schema, "
                    f"but REQUIRED (non-empty, at least 20 chars, not equal to claim_text) for claims whose "
                    f"extracted event is dated on or after source_quote.required_from in claim_contract.yaml; "
                    f"enforced by claim_validator.py because JSON Schema cannot compare dates. Earlier claims "
                    f"may be null or absent."
                ),
            },
            "bel_notation": {
                "type": ["string", "null"],
                "description": (
                    "Biological Expression Language notation. Optional for molecular_function and "
                    "pathway_interaction claims."
                ),
            },
            "curation_history": {
                "type": "array",
                "minItems": 1,
                "description": (
                    "What our agents did with this claim, oldest first. Closed vocabulary: extracted, grounded, "
                    "verified, accepted, rejected, resurrected. Each entry carries the date we acted and the agent."
                ),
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
                        "reason": {
                            "type": ["string", "null"],
                            "description": (
                                "Why we acted. On a rejected event this is the rejection reason; on a "
                                "resurrected event it is required and cites the new paper."
                            ),
                        },
                        "rejection_class": {
                            "type": "string",
                            "enum": ["structural", "biological"],
                            "description": (
                                f"Only on a rejected event, and there it is required: structural = encoding "
                                f"problem, route back to {gnd.name} for re-grounding. biological = biology wrong "
                                f"or unsupported. This is the only home of the rejection fields."
                            ),
                        },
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
                "description": (
                    f"What later papers did to this claim, oldest first. An entry is the PMID and the paper's "
                    f"own date, nothing else. reinforced_by or contradicted_by. {ext.name} appends, "
                    f"{cur.name} confirms."
                ),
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
                "description": (
                    "Biolink agent_type, restricted to the values we use. text_mining_agent unless a human "
                    "appears in curation_history (rule in claim_contract.yaml agent_type)."
                ),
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
                "description": (
                    f"Biolink knowledge_level, restricted to the values we use. {ext.name} sets it per claim "
                    f"from the wording; no default by evidence_type."
                ),
            },
            "organism": {
                "type": ["string", "null"],
                "description": (
                    "Organism in which the claim was demonstrated, as the paper gives it (free text). One value "
                    "per claim. Not 'in vitro': that describes the system, not an organism."
                ),
            },
            "organism_id": {
                "type": ["string", "null"],
                "pattern": "^NCBITaxon:[0-9]+$",
                "description": (
                    f"NCBI Taxonomy CURIE grounded by {gnd.name}: NCBITaxon:9606 human, 10090 mouse, "
                    f"4932 yeast species or 559292 strain S288C."
                ),
            },
            "cell_line": {
                "type": ["string", "null"],
                "description": "Cell line as the paper names it (free text).",
            },
            "cell_line_id": {
                "type": ["string", "null"],
                "pattern": "^CVCL_[A-Z0-9]+$",
                "description": (
                    "Cellosaurus accession, e.g. CVCL_0031 (MCF-7). Xenografts and primary cultures have none."
                ),
            },
            "cell_type": {
                "type": ["string", "null"],
                "description": (
                    f"Cell type in which the claim was demonstrated, as free text. {gnd.name} grounds to "
                    f"cell_type_id via Cell Ontology (CL). E.g. 'epithelial cell', 'astrocyte', 'T cell'."
                ),
            },
            "cell_type_id": {
                "type": ["string", "null"],
                "pattern": "^CL:[0-9]+$",
                "description": f"Cell Ontology CURIE grounded by {gnd.name}, e.g. CL:0000066 (epithelial cell).",
            },
            "tissue": {
                "type": ["string", "null"],
                "description": (
                    f"Tissue or anatomical context, as free text. {gnd.name} grounds to tissue_id via UBERON. "
                    f"E.g. 'liver', 'breast', 'skin'."
                ),
            },
            "tissue_id": {
                "type": ["string", "null"],
                "pattern": "^UBERON:[0-9]+$",
                "description": f"UBERON CURIE grounded by {gnd.name}, e.g. UBERON:0002107 (liver).",
            },
            "genotype": {
                "type": ["string", "null"],
                "description": "Genotype of an animal model, as the paper gives it (free text).",
            },
            "genotype_id": {
                "type": ["string", "null"],
                "pattern": "^MGI:[0-9]+$",
                "description": "MGI allele accession for the genotype (zygosity and Cre driver stay in the text).",
            },
            "construct": {
                "type": ["string", "null"],
                "description": "Mutant or engineered construct, as the paper gives it (free text, no identifier).",
            },
            "assay": {
                "type": ["string", "null"],
                "description": "Assay, as the paper gives it (free text).",
            },
            "assay_id": {
                "type": ["string", "null"],
                "pattern": "^OBI:[0-9]+$",
                "description": "Optional OBI identifier for the assay.",
            },
            "variant": {
                "type": ["object", "null"],
                "additionalProperties": False,
                "required": ["text", "reference_sequence"],
                "description": (
                    f"A variant, HGVS only (DESIGN.md A5). text and reference_sequence are as the paper wrote "
                    f"them (reference_sequence with its version, or 'not stated', never filled in). The rest is "
                    f"filled by {gnd.name}'s normalizer (`khepri normalize-variant`): genomic HGVS on the GRCh38 "
                    f"RefSeq chromosome (NC_...) and the MANE Select transcript and protein forms (NM_... / "
                    f"NP_...), with the tool, its version and the date."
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
    ext = cfg.agent("extractor")
    cur = cfg.agent("curator")
    gnd = cfg.agent("grounder")
    gb = cfg.agent("graph_builder")
    stat = cfg.agent("statistician")
    today = date.today().isoformat()
    return f"""# TRUSTED SPECIFICATION — HUMAN-OWNED
# Only {cfg.project.pi_name} or {cur.name} may modify this file (PR required).
# This is the formal contract that defines a valid claim in {cfg.project.slug}.
# Corresponds to AlphaProof Code's "trusted specification" role.
# Any claim failing these rules is rejected regardless of who wrote it.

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
    notes: >
      Gene nodes are sufficient for gene-level epidemiological claims
      (e.g. 'pathogenic variants in the gene occur in X% of patients').
      Mutation nodes (requiring hgvs_cdna) are reserved for specific
      variant-level claims. When ClinVar-derived claims arrive, revisit
      adding a GeneticVariantClass node type.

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
  - claim_text must be a declarative, falsifiable statement
  - claim_text must not exceed 500 characters
  - at least one of source_pmid or source_doi must be present
  - curation_history must be present, start with an `extracted` event by a registered agent or "human", and every event carries a date and an agent (see curation_history)
  - evidence_strength must be consistent with evidence_type (see evidence_rubric.yaml)
  - semantic_triple.predicate must be a key in edge_constraints.yaml predicate_mapping (Biolink-validated)
  - if status is 'rejected', the latest `rejected` event in curation_history must carry rejection_class 'structural' or 'biological' (the only home of the rejection fields)
  - rejection_class structural = encoding problem, route back to {gnd.name} for re-grounding
  - rejection_class biological = biology wrong or unsupported, {gb.name} writes to graph as a rejected claim
  - pending claims must have pending_id set (8-char hex); claim_id must be null
  - accepted claims must have claim_id set (C####+ pattern, 4 or more digits, zero-padded to at least 4); pending_id should be null
  - rejected claims must have claim_id set (R####+ pattern, 4 or more digits, zero-padded to at least 4); pending_id should be null
  - claims whose `extracted` event is dated on or after source_quote.required_from must have a non-empty source_quote (see source_quote section)
  - evidence_type is one of the eight ECO terms in `evidence_types`; ECO:0000033 only on a secondary claim, and a secondary claim must have ECO:0000033 (see source_tier)
  - source_date (the paper's publication date) is required on every claim
  - status must equal the state the latest curation_history event leads to (see curation_history)
  - agent_type must follow the agent_type rule

# source_quote: the paper's own words, so a reviewer can check the claim against the source.
# Required only for claims EXTRACTED on or after `required_from` (compared against the date of the claim's
# first `extracted` curation_history event, ISO YYYY-MM-DD). Claims extracted earlier are not required to have one: the
# validator WARNs (never FAILs) and they are NOT backfilled (that needs {ext.name} to re-read the papers). A quote that is present must pass
# the sanity checks below whatever the date. Whether the quote really occurs in the paper text
# is NOT checked: the validator has no paper text (see the {ext.name} role skill, references/guide.md, for a self-check).
source_quote:
  required_from: "2020-01-01"
  min_length: 20            # characters after stripping whitespace
  must_differ_from_claim_text: true   # compared ignoring case, whitespace and a final period

# result_polarity rules:
# - Optional field on semantic_triple. Values: "positive" (default), "negative".
# - Existing claims without result_polarity are treated as positive.
# - Negative claims describe absence of effect (e.g. "does NOT stimulate").
# - The predicate stays the same (ACTIVATES, INHIBITS, etc.); polarity inverts meaning.
# - Coalescing key: (subject_id, predicate, object_id, result_polarity).
#   Two edges when both polarities exist for the same triple.
# - result_polarity lives on:
#     1. semantic_triple in claim JSON (optional, default positive)
#     2. Claim node property in the graph (string, default "positive")
#     3. Layer 1 coalesced direct edge property (part of MERGE key)

# source_tier: distinguishes primary (extracted from the original study) from secondary
# (extracted from a review article restating another study's findings).
# ECO rule from DESIGN.md A6.
source_tier:
  field: source_tier
  type: string
  enum: [primary, secondary]
  optional: true          # absent = primary (all existing claims)
  default: primary

  # cited_pmids: the primary paper(s) the review cites for this claim.
  # Required and non-empty when source_tier is secondary.
  # Must be absent or empty when source_tier is primary (or absent).
  # Do NOT reuse supporting_dois: {stat.name} reads that for independent evidence,
  # and a cited paper is the thing the review restates, not independent support.
  cited_pmids:
    type: array
    items: string          # PMID:12345678 (prefix, 6-8 digits)
    required_when: "source_tier == secondary"
    forbidden_when: "source_tier == primary or source_tier absent"

  # Hard gate: a secondary claim cannot be accepted.
  # `khepri ids accept` must refuse any claim with source_tier == secondary.
  # This is the safety net that prevents accidental acceptance regardless
  # of whether agents follow the guide rules.
  acceptance_rule: >
    A claim with source_tier: secondary cannot be accepted.
    `khepri ids accept` must raise an error if source_tier == secondary.

  # Strength cap: unconfirmed secondary claims are capped at evidence_strength 2.
  strength_cap: 2

  # Two-way rule (DESIGN.md A6): a secondary claim must have evidence_type ECO:0000033
  # (author statement supported by traceable reference: the review restates a cited paper),
  # and ECO:0000033 is only allowed on a secondary claim. A claim with source_tier absent is primary.
  secondary_evidence_type: ECO:0000033

# Evidence types: a closed list of eight ECO (Evidence and Conclusion Ontology) terms, DESIGN.md A6.
# evidence_type is one string. These ids and labels are exact. The validator checks that evidence_type is one of
# these ids (and that the claim type allows it); `khepri lookup-ids` checks each id's label against ECO.
evidence_types:
  "ECO:0000180": clinical study evidence
  "ECO:0000179": animal model system study evidence
  "ECO:0000178": in vivo assay evidence          # living cells in culture, including yeast (not an animal study)
  "ECO:0000181": in vitro assay evidence         # cell-free assays on purified components
  "ECO:0007672": computational evidence
  "ECO:0000044": sequence similarity evidence    # homology claims; a descendant of ECO:0007672
  "ECO:0000034": author statement without traceable support
  "ECO:0000033": author statement supported by traceable reference   # secondary claims only

# Claim history (DESIGN.md A4). curation_history is what our agents did, in a closed vocabulary; the
# date is the date we acted. `status` is the state the latest event leads to: status_after lists the
# statuses each event allows. A rejected event carries rejection_class (and its reason); there are no
# top-level rejection fields. A `resurrected` event needs a reason (it cites the new paper). The agent of an
# accepted event is {cur.handle} or human. The first event is `extracted`, and dates never go backwards.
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
  # literature_history (reinforced_by, contradicted_by) is checked by claims/schema.json alone.

# agent_type (Biolink, DESIGN.md A6): manual_agent if a person extracted the claim; else
# manual_validation_of_automated_agent when a `human` verified or accepted event is in curation_history;
# else text_mining_agent. The stored value must equal the result.
agent_type:
  default: text_mining_agent
  human_checked: manual_validation_of_automated_agent
  human_written: manual_agent

# Context fields (DESIGN.md A5). Each identifier needs its text; `in_vitro` is not an organism.
context_pairs:
  organism: organism_id
  cell_line: cell_line_id
  cell_type: cell_type_id
  tissue: tissue_id
  genotype: genotype_id
  assay: assay_id
variant_normalization:
  # a normalized form (genomic or MANE) needs the tool, its version and the date
  requires_when_normalized: [tool, tool_version, normalized_date]

# Allowed predicates for semantic_triple.predicate.
# AUTHORITATIVE LIST: edge_constraints.yaml predicate_mapping keys.
# The validator checks against predicate_mapping in edge_constraints.yaml,
# not this file. Do not duplicate the list here, to prevent drift between
# two copies. See edge_constraints.yaml predicate_mapping for the current set.

# Domain and range check:
# The validator checks that semantic_triple subject and object node types
# match the predicate's from/to lists in edge_constraints.yaml.
# Node types are read from related_nodes: the entry whose identifier matches
# subject_id or object_id provides the label. If no matching entry exists,
# that is itself a FAIL (broken grounding).
domain_range_check:
  source: edge_constraints.yaml edge_types (from/to lists)
  node_type_source: related_nodes labels (matched by identifier to subject_id/object_id)
  enforcement: FAIL
  applies_to: [accepted, pending]  # rejected claims exempt
  missing_related_node: FAIL       # no related_node matching a triple CURIE is always FAIL
  note: >
    The validator reads each predicate's from and to lists from
    edge_constraints.yaml edge_types. For the claim's subject_id, it finds
    the related_nodes entry with matching identifier and reads its label;
    same for object_id. If the subject label is not in from, or the object
    label is not in to, the check fires at the enforcement level above.

# related_nodes identifier uniqueness:
# Each CURIE in related_nodes must appear at most once, with one label.
# A CURIE labelled both Gene and Mutation makes domain/range ambiguous.
# The validator FAILs any claim where the same identifier appears in
# related_nodes with different labels.
related_nodes_unique_identifier:
  rule: >
    Within a single claim's related_nodes array, each identifier value
    must appear at most once. If the same identifier appears with
    different labels, the validator FAILs the claim.
  enforcement: FAIL       # always FAIL — this is a data integrity rule, not phased
"""


def render_evidence_rubric(cfg: KhepriConfig) -> str:
    cur = cfg.agent("curator")
    return f"""# TRUSTED SPECIFICATION — HUMAN-OWNED
# Only {cfg.project.pi_name} or {cur.name} may modify this file (PR required).
# Defines the 5-level evidence strength scale used across all claims, in the ECO terms of
# claim_contract.yaml evidence_types (DESIGN.md A6).

version: "2.0"
authority: "{cfg.project.pi_name} + {cur.name}"

# The rubric is guidance. The validator reports a strength/type pairing that breaks it as a WARN,
# and moves to FAIL once a curator review of the accepted claims confirms their strength and type
# pairings. Set `enforcement: FAIL` then.
enforcement: WARN

evidence_strength:
  5:
    label: "Definitive"
    description: >
      Two or more independent studies showing the same result (independent replication), or
      foundational biochemical proof accepted as scientific consensus. Strength 5 depends on
      replication, not on evidence type (DESIGN.md A6), so strength 5 allows the clinical and
      experimental types and only the author statements are forbidden. Computational evidence is
      left out: it can predict but not replicate.
    examples:
      - "BRCA1 encodes a protein required for homologous recombination DNA repair"
      - "Pathogenic loss-of-function variants in a causal disease gene disrupt its canonical pathway"
    allowed_evidence_types: ["ECO:0000180", "ECO:0000181", "ECO:0000179", "ECO:0000178"]

  4:
    label: "Strong"
    description: >
      Single well-powered clinical study, multiple independent cohort studies,
      or replicated preclinical studies in validated models.
    examples:
      - "Targeted therapy achieves durable objective response in a Phase 3 clinical trial"
    allowed_evidence_types: ["ECO:0000180", "ECO:0000181", "ECO:0000179"]

  3:
    label: "Moderate"
    description: >
      Preclinical evidence in validated {cfg.disease.short_name} models, small but well-designed clinical studies,
      or cross-validated computational predictions.
    examples:
      - "Heterozygous knockout mice show increased pathway activity in the affected cell type"
    allowed_evidence_types: ["ECO:0000179", "ECO:0000178", "ECO:0000181", "ECO:0000180", "ECO:0007672", "ECO:0000044"]

  2:
    label: "Preliminary"
    description: >
      Single small study, case reports, early-phase clinical observations,
      or unvalidated computational predictions.
    allowed_evidence_types: ["ECO:0000180", "ECO:0000178", "ECO:0000181", "ECO:0007672", "ECO:0000044", "ECO:0000034", "ECO:0000033"]

  1:
    label: "Speculative"
    description: >
      Expert opinion, theoretical framework,
      or hypothesis not yet tested experimentally.
    allowed_evidence_types: ["ECO:0000034", "ECO:0000033", "ECO:0007672", "ECO:0000044"]

# ECO:0000180 is allowed at strengths 2 to 5 and the curator assigns strength from study quality,
# so nothing separates a randomized trial from a cohort study here. A secondary claim (ECO:0000033)
# is capped at strength 2 by claim_contract.yaml source_tier.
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
# Defines typed edge vocabulary for the dual-encoding knowledge graph.
# Each edge type maps to a Biolink predicate for interoperability.
#
# Dual encoding pattern:
#   Layer 1: (Entity) -[:PREDICATE {{claim_ids, biolink_predicate, ...}}]-> (Entity)
#   Layer 2: (Claim) -[:HAS_SUBJECT]-> (Entity), (Claim) -[:HAS_OBJECT]-> (Entity)
#
# Graph labels are short uppercase for Cypher readability.
# Each edge carries a biolink_predicate property for Translator/RTX-KG2 interop.
#
# Coalescing key: (subject_id, predicate, object_id, result_polarity).
# Two claims with the same triple but different polarity get separate edges.

version: "2.2"
authority: "{cfg.project.pi_name} + {cur.name}"

# --- Biological relationship edges (Layer 1 direct edges) ---
edge_types:

  # Gene → Protein
  ENCODES:
    from: [Gene]
    to: [Protein]
    biolink_predicate: "biolink:has_gene_product"

  # Protein activation / positive regulation
  ACTIVATES:
    from: [Protein]
    to: [Protein, Pathway]
    biolink_predicate: "biolink:affects"
    qualifier_slots:
      qualified_predicate: "biolink:causes"
      object_aspect_qualifier: "activity"
      object_direction_qualifier: "increased"

  # Drug / Protein inhibition / negative regulation
  INHIBITS:
    from: [Drug, Protein]
    to: [Protein, Pathway]
    biolink_predicate: "biolink:affects"
    qualifier_slots:
      qualified_predicate: "biolink:causes"
      object_aspect_qualifier: "activity"
      object_direction_qualifier: "decreased"

  # Drug treatment of disease
  TREATS:
    from: [Drug]
    to: [Disease, Phenotype]
    biolink_predicate: "biolink:treats"

  # Drug beneficial in preclinical models (evidence_strength 2-3)
  BENEFICIAL_IN_MODELS_OF:
    from: [Drug]
    to: [Disease, Phenotype]
    biolink_predicate: "biolink:beneficial_in_models_for"

  # Drug molecular target
  TARGETS:
    from: [Drug]
    to: [Gene, Protein]
    biolink_predicate: "biolink:physically_interacts_with"

  # Mutation causal relationship
  CAUSES:
    from: [Mutation]
    to: [Disease, Phenotype]
    biolink_predicate: "biolink:causes"

  # Gene / Mutation → Phenotype / Disease association
  GENE_ASSOCIATED_WITH_CONDITION:
    from: [Gene, Mutation]
    to: [Phenotype, Disease]
    biolink_predicate: "biolink:gene_associated_with_condition"

  # Disease → Phenotype manifestation
  HAS_PHENOTYPE:
    from: [Disease]
    to: [Phenotype]
    biolink_predicate: "biolink:has_phenotype"

  # Pathway membership
  PART_OF:
    from: [Gene, Protein]
    to: [Pathway]
    biolink_predicate: "biolink:part_of"

  # Sequence / functional homology
  HOMOLOGOUS_TO:
    from: [Protein, Gene]
    to: [Protein, Gene]
    biolink_predicate: "biolink:homologous_to"

  # Genomic containment (e.g. gene within intron of another gene)
  FOUND_IN:
    from: [Gene, Dataset]
    to: [Dataset, Gene]
    biolink_predicate: "biolink:has_sequence_location"

  # Drug safety: specific adverse events with reported incidence
  # Domain: Drug (or treatment). Range: Phenotype (the adverse event).
  # Biolink 4.4.4: domain "chemical or drug or treatment",
  # range "disease or phenotypic feature".
  # Use for individual AE claims with incidence data, NOT for summary
  # toxicity profiles (those are claim-only).
  HAS_ADVERSE_EVENT:
    from: [Drug]
    to: [Phenotype, Disease]
    biolink_predicate: "biolink:has_adverse_event"

  # --- Claim reification edges (Layer 2) ---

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

# --- Retired edges ---
retired_edges:
  ABOUT:
    reason: "Replaced by typed HAS_SUBJECT/HAS_OBJECT + direct entity edges"
    retired_in: "v2.0"

  ASSOCIATED_WITH:
    reason: >
      Split into GENE_ASSOCIATED_WITH_CONDITION (Gene/Mutation → Phenotype/Disease)
      and HAS_PHENOTYPE (Disease → Phenotype) for Biolink compliance.
    retired_in: "v2.0"
    transitional: false
    validator_behaviour:
      accepted: FAIL
      pending: FAIL
      rejected: EXEMPT  # already rejected; re-grounding fixes it if the claim is resurrected

# --- Edge properties ---
# These properties are written on Layer 1 direct edges in the graph.
edge_properties:

  result_polarity:
    description: >
      "positive" (default) or "negative". Part of the coalescing key:
      (subject_id, predicate, object_id, result_polarity). Positive and
      negative evidence produce separate edges between the same entity pair.
    type: string
    enum: [positive, negative]
    default: positive

  biolink_predicate:
    description: >
      Canonical Biolink Model predicate CURIE (e.g. "biolink:treats").
      Validated against bmt at CI time.
    type: string

  claim_ids:
    description: >
      Array of C#### claim IDs supporting this edge, same polarity.
      RTX-KG2 coalescing pattern.
    type: array
    items: string

  opposing_claim_count:
    description: >
      Integer count of claims on the same (subject, predicate, object)
      triple with the OPPOSITE polarity. 0 means no contradicting evidence.
      Maintained by {stat.name} during confidence assessment; not set at write time.
      Avoids cross-polarity queries at scoring time.
    type: integer
    default: 0
    maintained_by: {stat.handle}

# --- Predicate mapping table ---
# Graph label → Biolink predicate mapping for the validator and the graph builder.
# Each entry is EITHER a string (simple mapping) or an object (qualified mapping).
# bmt CI check validates every biolink_predicate value and qualifier value.
# Qualifiers live here, NOT in claim JSON — {gb.name} writes them at graph-write time.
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

version: "2.1"
authority: "{cfg.project.pi_name} + {cur.name}"

# DESIGN.md G3a: every entity node is keyed by its CURIE in one `id` property, with its name or symbol as a plain
# property, as in Biolink and RTX-KG2. Publication (pmid, doi) and Claim (claim_id) are not entities and keep their keys.
#
# The CURIE is the identifier a claim carries in related_nodes and semantic_triple (subject_id, object_id):
#   Gene NCBIGene:672 / Protein UniProtKB:P38398 / Disease MONDO:0007254 / Drug CHEBI:83766 / Phenotype HP:0003002.
# Each entity label with a defined identifier scheme declares `allowed_id_prefixes` in Biolink / RTX-KG2 / Monarch
# canonical priority order (primary prefix first; fallbacks only when an entity is absent from higher-priority
# vocabularies). claim_validator.py reads `allowed_id_prefixes` directly from this file (single source of truth)
# and enforces case-sensitive prefix matching on every claim's `related_nodes`.
# The other identifier properties (hgnc_id, ncbi_gene_id, uniprot_id, mondo_id, chebi_id, hpo_id, nct_id)
# are optional cross-references. Dataset has no scheme yet and no node.
node_schemas:
  # id: NCBIGene primary; HGNC fallback only for multi-gene loci/clusters lacking an NCBIGene ID.
  Gene:
    required: [id, symbol]
    optional: [hgnc_id, chromosome, locus, description, ncbi_gene_id]
    unique_on: [id]
    allowed_id_prefixes: ["NCBIGene:", "HGNC:"]
  # id: UniProtKB primary; UMLS fallback only for multi-subunit complexes absent from UniProt.
  Protein:
    required: [id, name]
    optional: [uniprot_id, function_summary, molecular_weight_kda]
    unique_on: [id]
    allowed_id_prefixes: ["UniProtKB:", "UMLS:"]
  # id: Reactome pathways as REACT:R-HSA-... (primary) and Gene Ontology biological processes as GO:...; kegg_id stays an optional property.
  Pathway:
    required: [id, name]
    optional: [kegg_id, reactome_id, description]
    unique_on: [id]
    allowed_id_prefixes: ["REACT:", "GO:"]
  # id: genomic HGVS on RefSeq NC_... (e.g. NC_000017.11:g....), as variant.genomic_hgvs holds it in the claim file (DESIGN.md A5).
  Mutation:
    required: [id]
    optional: [hgvs_cdna, hgvs_protein, clinvar_id, variant_class, clinical_significance]
    unique_on: [id]
    allowed_id_prefixes: ["NC_"]
  # id: Monarch/Biolink priority — HP human, MP mouse, ZP zebrafish, FBcv Drosophila, WBPhenotype C. elegans,
  # APO budding yeast, FYPO fission yeast, UPHENO cross-species, EFO/NCIT fallback only when absent from HPO.
  Phenotype:
    required: [id, name]
    optional: [hpo_id, onset, frequency_in_disease, severity]
    unique_on: [id]
    allowed_id_prefixes: ["HP:", "MP:", "ZP:", "FBcv:", "WBPhenotype:", "APO:", "FYPO:", "UPHENO:", "EFO:", "NCIT:"]
  # id: MONDO primary; UMLS fallback only for entities absent from MONDO.
  Disease:
    required: [id, name]
    optional: [omim_id, mondo_id, orpha_id, icd10, prevalence]
    unique_on: [id]
    allowed_id_prefixes: ["MONDO:", "UMLS:"]
  # id: Biolink/RTX-KG2 Node Normalizer order — CHEBI primary, UNII for biologics/metabolites,
  # PUBCHEM.COMPOUND for tool compounds, UMLS for viral/non-small-molecule therapeutics.
  Drug:
    required: [id, name]
    optional: [mechanism, approval_status, fda_indication, chembl_id, chebi_id, brand_name]
    unique_on: [id]
    allowed_id_prefixes: ["CHEBI:", "UNII:", "PUBCHEM.COMPOUND:", "UMLS:"]
  # id: CLINICALTRIALS:NCT... (Biolink's prefix; a bare NCT number is not a CURIE).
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
  # The Claim node copies these from the claim file (claims/schema.json) with the same names, except
  # reinforced_by and contradicted_by (G5b): lists of PMIDs ("PMID:...") taken from the claim's literature_history.
  # Context is carried here (G2b): the text as the paper gives it and its standard identifier.
  Claim:
    required: [claim_id, claim_text, evidence_strength, evidence_type, claim_type, status, source_date, knowledge_level, agent_type]
    optional: [source_year,
               organism, organism_id, cell_line, cell_line_id, cell_type, cell_type_id, tissue, tissue_id,
               genotype, genotype_id, construct, assay, assay_id,
               reinforced_by, contradicted_by, notes]
    unique_on: [claim_id]
  # id: bare Cellosaurus accession CVCL_..., matching cell_line_id (DESIGN.md A5) — blocks CELLOSAURUS:, CLO:, EFO: drift.
  CellLine:
    required: [id, name]
    optional: [cellosaurus_id, disease_gene_status, tissue_origin, species]
    unique_on: [id]
    allowed_id_prefixes: ["CVCL_"]
  # id: the MGI allele accession as genotype_id holds it (DESIGN.md A5).
  AnimalModel:
    required: [id, name, genotype_summary]
    optional: [background_strain, species, source]
    unique_on: [id]
    allowed_id_prefixes: ["MGI:"]
  # id: no scheme yet and no node; `id` stays required and the scheme is open.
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


_BACKEND_NAMES = {"ladybug": "LadybugDB", "neo4j": "Neo4j"}


def _graph_name(cfg: KhepriConfig) -> str:
    return " and ".join(_BACKEND_NAMES.get(b, b) for b in cfg.project.graph_backends)


def render_methods_md(cfg: KhepriConfig) -> str:
    ext = cfg.agent("extractor")
    gnd = cfg.agent("grounder")
    ver = cfg.agent("verifier")
    cur = cfg.agent("curator")
    gb = cfg.agent("graph_builder")
    stat = cfg.agent("statistician")
    return f"""# Methods — {cfg.project.slug}

This document describes the methodological foundations of the {cfg.project.slug} knowledge graph
pipeline and situates our approach relative to the state of the art.

## Disease Scope

- **Disease:** {cfg.disease.name} (`{cfg.disease.short_name}`)
- **MONDO ID:** `{cfg.disease.mondo_id or "TBD"}`
- **OMIM ID:** `{cfg.disease.omim_id or "TBD"}`
- **Core genes:** {", ".join(f"`{g}`" for g in cfg.disease.core_genes) if cfg.disease.core_genes else "TBD"}

---

## Claim extraction

### FETA two-stage protocol

The extraction protocol follows FETA (First Extract, Tag Afterwards) [1].

Stage 1 ({ext.name}) identifies candidate claim sentences from full text (PubMed/PMC
Open Access XML or local PDFs, fetched with `khepri fetch`) using heuristic pattern matching
followed by LLM review. For scanned historical PDFs lacking selectable text, extraction runs
through `marker-pdf` OCR (`khepri clean-text`), and {ver.name} can audit disputed quotes or numbers
directly against rendered PDF page images. No ontology grounding happens at
Stage 1 — LLMs hallucinate ontology identifiers when asked to extract and ground
simultaneously [1]. Each claim carries a verbatim `source_quote`, `source_date`, an ECO
`evidence_type` and an `evidence_strength`, and is written to `claims/pending/pending_<hex>.json`.

Stage 2 ({gnd.name}) grounds each extracted entity to a canonical CURIE using the
**SRI Name Resolver** and **SRI Node Normalizer** — constrained by the
priority-ordered Biolink/RTX-KG2/Monarch prefix allowlists in
`scientific-governance/scientific-claim-rules/node_schemas.yaml` (v2.1) —
alongside **RTX-KG2 TRAPI** [3] for edge-existence and corroborating source-count
checks, with a self-verification step to confirm every CURIE resolves to the
intended concept (`khepri lookup-ids`). {gnd.name} populates `semantic_triple` and `related_nodes`.

### Evidence retrieval and verification

The extract → verify → curate pipeline structure follows SciClaims [2],
which integrates claim extraction, PubMed evidence retrieval, and LLM-based
SUPPORT/REFUTE/NEI verdict into a single system. This pipeline uses separate
agents ({ext.name}, {gnd.name}, {ver.name}, {cur.name}) for each stage rather than a single model.

### Comparison to other approaches

| Method | Reference | Our use |
|--------|-----------|---------|
| FETA | Shlyk et al., HeaLing 2026 [1] | Extraction protocol |
| SciClaims | Ortega & Gómez-Pérez, EMNLP 2025 [2] | Pipeline structure |
| SemRep/SemMedDB | Kilicoglu et al. [5,6] | Predicate vocabulary; deprecated Dec 2024 |
| BEL | OpenBEL Community | Optional `bel_notation` field |
| Biolink Model | NCATS Translator | Edge type vocabulary |

### Pipeline design

The pipeline couples FETA extraction ({ext.name}/{gnd.name}) with claim verification
({ver.name}), PI-level curation ({cur.name}, who assigns permanent `C####` or `R####` IDs with
`khepri ids` and enforces the scientific governance contracts), deterministic full-graph rebuild
({_graph_name(cfg)}) from `claims/accepted/` and `knowledge-graph/seeds/` via `khepri build-graph`
({gb.name}), and statistical confidence assessment ({stat.name}). Each step is logged to Git and
tracked via GitHub issues.

---

## Knowledge graph backbone: RTX-KG2

We use RTX-KG2 [3] as our external knowledge oracle:

> Chamberlain MT et al. "RTX-KG2: a system for building a semantically standardized
> knowledge graph for translational biomedicine."
> *BMC Bioinformatics* 2023. PMID: 36604637

RTX-KG2 integrates 73+ sources (SemMedDB, UniProt, DrugBank, ChEMBL, DisGeNET,
OMIM, Orphanet, HPO, Reactome, GO, GTEx, STRING, and more) into a single
Biolink-compliant graph queryable via TRAPI at `https://kg2cploverdb.transltr.io/query`.

**We use external knowledge oracles for three distinct purposes:**
1. **{gnd.name}:** Entity grounding (name → canonical Biolink/Monarch CURIE via SRI Name Resolver + SRI Node Normalizer, enforced by `node_schemas.yaml` v2.1 prefix allowlists)
2. **{gnd.name} / {gb.name}:** Edge existence check — querying RTX-KG2 TRAPI to check whether RTX-KG2 already has a claimed relationship and how many sources support it
3. **{stat.name}:** Corroborating source enumeration for publication bias analysis —
   how many independent sources in RTX-KG2 support a claimed relationship?

**Periodic validation:** Because RTX-KG2 represents the aggregate literature up to
its last build, we periodically re-run {gnd.name}'s grounding on accepted claims to catch
any CURIE deprecations or ontology term merges.

---

## Publication bias and confidence scoring

Evidence_strength (1–5) is a human judgment about a **single paper**. It does not
account for the possibility that multiple confirmatory papers reflect publication bias,
same-lab replication, or correlated datasets.

We draw on the meta-analysis literature for a separate `confidence_score` [7,8,9]:

> Bartoš F et al. "Footprint of publication selection bias on meta-analyses in
> medicine, environmental sciences, psychology, and economics."
> *Research Synthesis Methods* 2024. DOI: 10.1002/jrsm.1703

> Langan D et al. "Rethinking publication bias analysis methods in clinical
> meta-analyses." *[PMC13244164]* 2026.

**{stat.name}'s approach:**
- N=1,2: confidence scoring premature; flag as "insufficient replication"
- N≥3: apply RoBMA-PSMA (Bayesian model averaging) if study precision estimates
  available; otherwise report descriptive heterogeneity
- N≥10: full PET-PEESE; Egger's test for small-study effects
- Always report both unadjusted and bias-adjusted estimates
- Flag `independence_flags` when correlated evidence is detected

**Key principle:** `confidence_score` is {stat.name}'s output, not a replacement for
`evidence_strength`. {cur.name} uses both when making curation decisions.

---

## References

1. Shlyk D, Montanelli S, Mesiti M, Hunter L. "Mind Your Steps in Biomedical Named Entity Recognition: First Extract, Tag Afterwards." *HeaLing 2026*, pp. 127–141. DOI: [10.18653/v1/2026.healing-1.11](https://doi.org/10.18653/v1/2026.healing-1.11)

2. Ortega R, Gómez-Pérez JM. "SciClaims: An End-to-End Generative System for Biomedical Claim Analysis." *EMNLP 2025 Demos*, pp. 141–154. DOI: [10.18653/v1/2025.emnlp-demos.11](https://doi.org/10.18653/v1/2025.emnlp-demos.11)

3. Chamberlain MT et al. "RTX-KG2: a system for building a semantically standardized knowledge graph for translational biomedicine." *BMC Bioinformatics* 2023. DOI: [10.1186/s12859-023-05311-2](https://doi.org/10.1186/s12859-023-05311-2)

4. Salem NM, White E, Bada M, Hunter L. "GAPMAP: Mapping Scientific Knowledge Gaps in Biomedical Literature Using Large Language Models." arXiv:2510.25055 (2025).

5. Kilicoglu H. "Broad-coverage biomedical relation extraction with SemRep." *BMC Bioinformatics* 2020. DOI: [10.1186/s12859-020-3517-7](https://doi.org/10.1186/s12859-020-3517-7)

6. Kilicoglu H, Shin D et al. "SemMedDB: a PubMed-scale repository of biomedical semantic predications." *Bioinformatics* 2012. DOI: [10.1093/bioinformatics/bts591](https://doi.org/10.1093/bioinformatics/bts591)

7. Ioannidis JPA. "Why Most Published Research Findings Are False." *PLOS Medicine* 2005. DOI: [10.1371/journal.pmed.0020124](https://doi.org/10.1371/journal.pmed.0020124)

8. Bartoš F et al. "Footprint of publication selection bias on meta-analyses in medicine, environmental sciences, psychology, and economics." *Research Synthesis Methods* 2024. DOI: [10.1002/jrsm.1703](https://doi.org/10.1002/jrsm.1703)

9. Langan D et al. "Rethinking publication bias analysis methods in clinical meta-analyses." PMC13244164 (2026).

10. Gargano MA et al. "The Human Phenotype Ontology in 2024." *Nucleic Acids Research* 2024. DOI: [10.1093/nar/gkad1005](https://doi.org/10.1093/nar/gkad1005)
"""


def render_governance_readme(cfg: KhepriConfig) -> str:
    """Render `scientific-governance/README.md`: the testing philosophy and the governance rule summary."""
    gnd = cfg.agent("grounder")
    ext = cfg.agent("extractor")
    cur = cfg.agent("curator")
    return f"""# Testing Framework — {cfg.project.slug}

This project adopts an agentic-aware testing philosophy drawing on two 2026 frameworks:

## Philosophy

### Problem: agents corrupt tests

When AI agents write both production code and test code, tests lose their protective value.
An agent optimizing for a passing suite can silently weaken a test — the test becomes a liability masquerading as an asset.

### Solution 1: Tests as Data (Vaccari, 2026)

Move the contract between humans and agents into *data*, not code.

- `scientific-governance/scientific-claim-rules/` — **TRUSTED**.
  Human-written YAML specifications.
  The formal contract.
- `scientific-governance/required-graph-assertions/` — **TEST DATA**.
  Agent-writable tables.
  Rows assert expected behavior.
- `scientific-governance/claim-validation-harness/` — **PROTECTED**.
  The validator and its tests.
  Changes need a PR.
- `scientific-governance/approved-graph-snapshots/` — **SNAPSHOTS**.
  Known-good graph states.
  Human approval required to update.

### Solution 2: Specification-first verification (AlphaProof Code, DeepMind, 2026)

Humans write the *specification* (what correctness means).
Agents prove compliance.

The specifications, the core of scientific governance:
1. `scientific-governance/scientific-claim-rules/claim_contract.yaml`
2. `scientific-governance/scientific-claim-rules/evidence_rubric.yaml`
3. `scientific-governance/scientific-claim-rules/edge_constraints.yaml`
4. `scientific-governance/scientific-claim-rules/node_schemas.yaml`

Anything outside these specifications is untrusted and checked mechanically.

## For agents: how to contribute tests

1. **Adding a claim or graph assertion**: add rows or YAML blocks under `scientific-governance/required-graph-assertions/`.
   Do not modify an existing header, assertion schema or the harness.
2. **Changes need a PR, never a direct push** (approved by @{cfg.project.pi_github}): `scientific-governance/scientific-claim-rules/`, `scientific-governance/claim-validation-harness/`, `scientific-governance/approved-graph-snapshots/`, `claims/schema.json`.

## Running tests

```bash
uv run khepri validate

# Unit tests for the validator rules (source_quote requirement etc.), also run in CI
uv run --extra dev pytest scientific-governance -q
```

## Biolink mappings, polarity and retired predicates (edge_constraints v2.1)

- **`predicate_mapping` entries** are either a string (`biolink:treats`) or an object with `biolink_predicate` and optional `qualified_predicate`, `object_aspect_qualifier`, `object_direction_qualifier`.
  Qualifiers live in the spec, never in claim JSON.
  A malformed entry (wrong type, unknown key, a predicate not written `biolink:snake_case`) stops the validator with exit 2 and a message naming the entry.
- **`result_polarity`** is an optional `positive` | `negative` field on `semantic_triple` in `claims/schema.json`.
  Absent means positive, so existing claims validate unchanged.
  The predicate stays the same; polarity inverts its meaning and is part of the coalescing key.
- **Retired predicates** follow the `validator_behaviour` block of their `retired_edges` entry, by claim status.
  `ASSOCIATED_WITH`: accepted FAIL, pending FAIL, rejected EXEMPT (silent).
  A status the block does not name (`under_verification`, `verified`) gets FAIL.
  An entry without the block keeps the v2.0 rule: `transitional: true` is WARN, otherwise FAIL.
- **Every mapping must exist in Biolink.**
  `check_biolink_mappings.py` resolves each `biolink_predicate` and `qualified_predicate` and each qualifier value in bmt, and checks that `edge_types` and `predicate_mapping` state the same mapping.
  It runs in the `biolink-mappings.yml` workflow on every pull request that touches the spec, and needs network once to download the pinned Biolink model:

```bash
uv run --with bmt --with pyyaml python scientific-governance/claim-validation-harness/check_biolink_mappings.py --expect-version 4.4.4
# exit 0 all resolve, 1 problems, 2 could not run. --edge-constraints PATH checks another copy.
```

## Secondary-source claims: source_tier and cited_pmids (claim_contract v2.2)

- `source_tier` (`primary` | `secondary`, optional, absent = primary) and `cited_pmids` (array of `PMID:` plus 6-8 digit strings) are top-level claim fields in `claims/schema.json`.
- `claim_validator.py` FAILs: secondary without a non-empty `cited_pmids`; `cited_pmids` on a primary or untiered claim; an entry that is not `PMID:` plus 6-8 digits; `evidence_type` other than `ECO:0000033` on a secondary claim, and `ECO:0000033` on a primary one; a secondary claim with `status: accepted`; a secondary claim with `evidence_strength` (integer-valued floats such as 3.0 included) above the contract's `source_tier.strength_cap` (2).
- `khepri ids accept` refuses a secondary claim before it takes a C#### number, and leaves the pending file in place.
- `check_cited_pmids.py` (network) checks that every `cited_pmids` entry resolves in PubMed, in the `cited-pmids.yml` workflow on pull requests that touch `claims/`.
  It makes no request when no claim cites a PMID.
  Exit 0 ok, 1 an entry does not resolve, 2 could not run.

```bash
uv run python scientific-governance/claim-validation-harness/check_cited_pmids.py [--claims-dir DIR]
```

### Claim structure (claim_contract v3.0, DESIGN.md Part A)

- **History.** `curation_history` (extracted, grounded, verified, accepted, rejected, resurrected; each entry has the date we acted and the agent) is the claim's audit trail. `literature_history` (reinforced_by, contradicted_by) holds a PMID and the paper's date. `status` must equal the state the latest curation event leads to (`curation_history.status_after` in the contract). Dates must be real and not go backwards, the first event is `extracted`, an `accepted` event is by {cur.handle} or human, a `rejected` event carries the claim's `rejection_class`, and a `resurrected` event carries a reason.
- **Dates and identifiers.** `source_date` (the paper's publication date) is required. Sources are `PMID:12345678` and `DOI:10.xxxx/yyyy`, also in `cited_pmids` and `supporting_dois`.
- **Evidence type.** `evidence_type` is one of eight ECO terms (`evidence_types` in the contract holds the exact labels). A secondary claim must have `ECO:0000033`, and `ECO:0000033` is only allowed on a secondary claim; the strength cap of 2 and "a secondary claim cannot be accepted" stay. The strength rubric is guidance reported as a WARN (`enforcement` in `evidence_rubric.yaml`).
- **Provenance.** `agent_type` is stored and must follow `curation_history` (text_mining_agent; manual_validation_of_automated_agent once a human verified or accepted it; manual_agent if a person extracted it). `knowledge_level` ({ext.name} sets it from the wording; no default) is required on every claim.
- **Context.** `organism`, `cell_line`, `cell_type`, `tissue`, `genotype`, `construct`, `assay` hold the paper's words; each has an identifier field where one exists, and an identifier needs its text. `organism` is not `in_vitro`. `variant` is an object (text and reference sequence as written, then {gnd.name}'s normalized forms with tool, version and date).
- **No triple.** A claim may have `semantic_triple` null. After a `grounded` event it then needs non-empty `related_nodes`. There is no `graph_representation` field.

### Domain/range check (claim_contract `domain_range_check`)

For accepted and pending claims (rejected exempt) with a non-null `semantic_triple`, the type of the subject and of the object must be in the predicate's `from` and `to` lists in `edge_constraints.yaml`.
The type of a CURIE is the `label` of the `related_nodes` entry whose `identifier` equals it (never a CURIE prefix); a node with several labels passes if any is allowed.
A CURIE with no matching `related_nodes` entry is a FAIL (`missing_related_node`); a type outside `from`/`to` is a WARN or FAIL by the contract's `enforcement`.
A contract without the `domain_range_check` block is a `SpecError` (exit 2).
Within one claim, each `related_nodes` identifier may appear only once (`related_nodes_unique_identifier`, always FAIL).

## Identifier rules

- **CURIE prefix allowlists (`node_schemas.yaml` v2.1):** Each entity label with a defined identifier scheme declares `allowed_id_prefixes` in Biolink / RTX-KG2 / Monarch canonical priority order, enforced case-sensitively by `claim_validator.py` on every claim's `related_nodes` (including model-organism phenotypes: `MP:`, `ZP:`, `FBcv:`, `WBPhenotype:`, `APO:`, and `FYPO:` alongside `HP:`, `UPHENO:`, `EFO:`, and `NCIT:`).
- **Sequential claim IDs (`claims/schema.json`):** Permanent IDs accept 4 or more digits (`^[CR][0-9]{{4,}}$`, zero-padded to at least 4: `C0001`–`C9999`, `C10000+`, and `R0001`–`R9999`, `R10000+`), with `resurrected_from` matching `^R[0-9]{{4,}}$`.
- **Historical `source_year` (`claims/schema.json`):** `source_year` minimum is `>= 1880` so foundational nineteenth-century literature validates cleanly.
"""


def render_assertion_schema(cfg: KhepriConfig) -> str:
    """Render `assertions/schema.json` for second-order scientific Assertions."""
    stat = cfg.agent("statistician")
    acur = cfg.agent("assertion_curator")
    schema = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$id": f"https://github.com/{cfg.project.github_repo}/blob/main/assertions/schema.json",
        "title": f"{cfg.project.slug} Assertion Record",
        "description": (
            f"Second-order scientific conclusion derived by {stat.name} from accepted claims "
            f"and curated by {acur.name}."
        ),
        "type": "object",
        "additionalProperties": False,
        "required": [
            "schema_version",
            "assertion_id",
            "status",
            "question",
            "statement",
            "scope",
            "verdict",
            "independent_study_count",
            "argument",
            "still_open",
            "derivation",
            "curation_history",
        ],
        "properties": {
            "schema_version": {"type": "string", "const": "1.0.0"},
            "assertion_id": {
                "type": "string",
                "pattern": "^(pending_[0-9a-f]{8}|A\\d{4,}|AR\\d{4,})$",
                "description": "Software-assigned ID: pending_<8hex> for drafts, A0001+ for accepted, AR0001+ for rejected.",
            },
            "status": {
                "type": "string",
                "enum": ["pending", "accepted", "rejected", "superseded"],
            },
            "question": {
                "type": "string",
                "minLength": 10,
                "description": "One-sentence scientific question naming population/system and outcome.",
            },
            "statement": {
                "type": "string",
                "minLength": 15,
                "description": "Bounded conclusion in 1-2 sentences carrying its own limits.",
            },
            "scope": {
                "type": "string",
                "minLength": 10,
                "description": "Explicitly states where the conclusion applies and where it does not.",
            },
            "verdict": {
                "type": "string",
                "enum": ["established", "supported", "conflicting", "refuted", "insufficient"],
            },
            "independent_study_count": {
                "type": "integer",
                "minimum": 0,
                "description": "Number of genuinely independent studies behind the verdict (not claims or papers).",
            },
            "argument": {
                "type": "array",
                "description": "Structured evidence items combining accepted claims toward the conclusion.",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["claim_id", "role", "contribution"],
                    "properties": {
                        "claim_id": {"type": "string", "pattern": "^C\\d{4,}$"},
                        "role": {
                            "type": "string",
                            "enum": ["supports", "challenges", "qualifies", "context"],
                        },
                        "contribution": {"type": "string", "minLength": 8},
                    },
                },
            },
            "still_open": {
                "type": "string",
                "minLength": 5,
                "description": "Explanations that remain open and what evidence would settle them.",
            },
            "derivation": {
                "type": "object",
                "additionalProperties": False,
                "required": ["trigger", "corpus_commit", "tools_run", "claims_read"],
                "properties": {
                    "trigger": {
                        "type": "string",
                        "enum": [
                            "asked_pi",
                            "asked_orchestrator",
                            "asked_user",
                            "paper_discussion",
                            "corpus_disagreement",
                            "claim_update",
                        ],
                    },
                    "source_issue": {"type": ["integer", "null"], "minimum": 1},
                    "corpus_commit": {"type": "string", "pattern": "^[0-9a-f]{7,40}$"},
                    "question_curies": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "pattern": "^[A-Za-z][A-Za-z0-9_.-]*:[A-Za-z0-9_.:-]+$",
                        },
                    },
                    "tools_run": {
                        "type": "array",
                        "minItems": 2,
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["method", "purpose", "args", "returned_claim_ids"],
                            "properties": {
                                "method": {
                                    "type": "string",
                                    "enum": ["search", "text", "entities", "study", "paths", "similar", "cluster"],
                                },
                                "purpose": {
                                    "type": "string",
                                    "enum": ["primary", "counter_search", "follow_up"],
                                },
                                "args": {"type": "object"},
                                "returned_claim_ids": {
                                    "type": "array",
                                    "items": {"type": "string", "pattern": "^C\\d{4,}$"},
                                },
                                "truncated": {"type": "boolean"},
                            },
                        },
                    },
                    "claims_read": {
                        "type": "array",
                        "items": {"type": "string", "pattern": "^C\\d{4,}$"},
                        "uniqueItems": True,
                    },
                },
            },
            "curation_history": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["event", "agent", "date"],
                    "properties": {
                        "event": {
                            "type": "string",
                            "enum": ["proposed", "returned", "revised", "accepted", "rejected", "superseded"],
                        },
                        "agent": {"type": "string", "minLength": 2},
                        "date": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"},
                        "note": {"type": "string"},
                    },
                },
            },
            "supersedes": {"type": ["string", "null"], "pattern": "^A\\d{4,}$"},
            "superseded_by": {"type": ["string", "null"], "pattern": "^A\\d{4,}$"},
            "notes": {"type": ["string", "null"]},
        },
    }
    return json.dumps(schema, indent=2) + "\n"


def render_assertion_contract(cfg: KhepriConfig) -> str:
    """Render `scientific-governance/scientific-claim-rules/assertion_contract.yaml`."""
    return f"""# Human-owned scientific governance contract for {cfg.project.slug} Assertions.
# Changes to this file require a PR and PI approval (see AGENTS.md & .github/CODEOWNERS).
schema_version: "1.0.0"

object_type: "Assertion"
counting_rule: "Count genuinely independent studies (independent cohorts, labs, datasets), never raw claim count or paper count."

verdicts:
  established:
    description: "Replicated in genuinely independent studies with no unexplained contrary evidence."
    min_independent_studies: 2
    min_supports_claims: 2
    allow_unexplained_challenges: false
  supported:
    description: "More than one independent study agrees (or a single strong scoped study with limits explicitly named)."
    min_independent_studies: 1
    min_supports_claims: 1
  conflicting:
    description: "Credible evidence on both sides, with the difference explained rather than averaged."
    min_independent_studies: 2
    min_supports_claims: 1
    min_challenges_claims: 1
  refuted:
    description: "The weight of the evidence is against the proposition."
    min_independent_studies: 1
    min_challenges_claims: 1
  insufficient:
    description: "Too little, or too dependent, evidence to answer the question; honest gap result."
    min_independent_studies: 0
    requires_still_open: true

evidence_roles:
  - supports
  - challenges
  - qualifies
  - context

triggers:
  - asked_pi
  - asked_orchestrator
  - asked_user
  - paper_discussion
  - corpus_disagreement
  - claim_update

lifecycle_statuses:
  - pending
  - accepted
  - rejected
  - superseded

curation_events:
  - proposed
  - returned
  - revised
  - accepted
  - rejected
  - superseded

id_patterns:
  pending: "^pending_[0-9a-f]{{8}}$"
  accepted: "^A\\\\d{{4,}}$"
  rejected: "^AR\\\\d{{4,}}$"

folder_layout:
  pending: "assertions/pending/pending_<8hex>.json"
  accepted: "assertions/accepted/<verdict>/A####.json"
  rejected: "assertions/rejected/AR####.json"
  require_accepted_verdict_subfolder: true

retrieval_requirements:
  required_primary_method: "search"
  allowed_methods:
    - search
    - text
    - entities
    - study
    - paths
    - similar
    - cluster
  allowed_purposes:
    - primary
    - counter_search
    - follow_up
  require_counter_search: true
  require_usable_primary_results_for_non_insufficient: true
  min_distinct_searches_if_empty: 2

prohibitions:
  forbid_confidence_score: true
  forbid_unverified_pmids: true
  require_all_cited_claims_accepted_at_commit: true
  require_all_cited_claims_in_claims_read: true
"""


def render_question_schema(cfg: KhepriConfig) -> str:
    """Render `questions/schema.json` for mined & curated scientific questions."""
    ext = cfg.agent("extractor")
    gnd = cfg.agent("grounder")
    schema = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$id": f"https://github.com/{cfg.project.github_repo}/blob/main/questions/schema.json",
        "title": f"{cfg.project.slug} Mined Scientific Question Record",
        "description": (
            f"Candidate {cfg.disease.short_name} scientific question mined from a paper Discussion/Conclusion, "
            "corpus disagreement, or user/PI prompt for the Assertion queue."
        ),
        "type": "object",
        "additionalProperties": False,
        "required": [
            "question_id",
            "question",
            "source_pmid",
            "source_year",
            "discussion_quote",
            "trigger",
            "status",
            "github_issue",
            "created_date",
        ],
        "properties": {
            "question_id": {
                "type": "string",
                "pattern": "^(?:[Qq]_[0-9a-f]{8}|Q\\d{4,})$",
                "description": "Deterministic candidate question ID (Q_<8hex>, q_<8hex>, or canonical Q0001).",
            },
            "question": {
                "type": "string",
                "minLength": 10,
                "description": f"Specific, well-formed {cfg.disease.short_name} scientific question.",
            },
            "source_pmid": {
                "type": ["string", "null"],
                "pattern": "^(PMID:)?\\d{5,9}$",
                "description": "PubMed ID of the originating paper (null for non-paper triggers).",
            },
            "source_year": {
                "type": ["integer", "null"],
                "minimum": 1900,
                "maximum": 2100,
                "description": "Publication year of the originating paper (null if unavailable).",
            },
            "source_issue": {
                "type": ["integer", "null"],
                "minimum": 1,
                "description": f"Originating [{ext.tag}] paper GitHub issue number, or null if not from an issue.",
            },
            "discussion_quote": {
                "type": ["string", "null"],
                "description": "Verbatim quote from the paper Discussion or Conclusion motivating the question.",
            },
            "trigger": {
                "type": "string",
                "enum": [
                    "paper_discussion",
                    "corpus_disagreement",
                    "asked_pi",
                    "asked_user",
                    "asked_orchestrator",
                ],
            },
            "status": {
                "type": "string",
                "enum": [
                    "raw",
                    "ready",
                    "merged",
                    "dropped",
                    "candidate",
                    "pending",
                    "queued",
                    "duplicate",
                    "rejected",
                ],
            },
            "github_issue": {
                "type": ["integer", "null"],
                "minimum": 1,
                "description": "GitHub [QUESTION] issue number once queued, or null while unqueued.",
            },
            "created_date": {
                "type": "string",
                "pattern": "^\\d{4}-\\d{2}-\\d{2}$",
                "description": "ISO-8601 date (YYYY-MM-DD) when the candidate was recorded.",
            },
            "target_entities": {
                "type": ["array", "null"],
                "description": "Ontology-grounded target entities referenced by the question.",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["name", "curie", "label"],
                    "properties": {
                        "name": {"type": "string", "minLength": 1},
                        "curie": {"type": ["string", "null"]},
                        "label": {"type": ["string", "null"]},
                    },
                },
            },
            "merged_into": {
                "type": ["string", "null"],
                "pattern": "^(?:[Qq]_[0-9a-f]{8}|Q\\d{4,})$",
            },
            "merged_sources": {
                "type": ["array", "null"],
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "source_pmid": {"type": ["string", "null"], "pattern": "^(PMID:)?\\d{5,9}$"},
                        "source_issue": {"type": ["integer", "null"], "minimum": 1},
                        "discussion_quote": {"type": ["string", "null"]},
                        "source_year": {"type": ["integer", "null"], "minimum": 1900, "maximum": 2100},
                    },
                },
            },
            "split_from": {
                "type": ["string", "null"],
                "pattern": "^(?:[Qq]_[0-9a-f]{8}|Q\\d{4,})$",
            },
            "drop_reason": {"type": ["string", "null"]},
            "corpus_claim_count": {"type": ["integer", "null"], "minimum": 0},
            "corpus_pmid_count": {"type": ["integer", "null"], "minimum": 0},
            "curated_by": {
                "type": ["string", "null"],
                "description": f"Agent or person who performed QC/grounding/dedup (e.g. '{gnd.handle}').",
            },
            "curated_date": {
                "type": ["string", "null"],
                "pattern": "^\\d{4}-\\d{2}-\\d{2}$",
            },
            "assertion_id": {"type": ["string", "null"]},
            "contributor_name": {"type": ["string", "null"]},
            "contributor_credentials": {"type": ["string", "null"]},
            "context": {"type": ["string", "null"]},
        },
    }
    return json.dumps(schema, indent=2) + "\n"


def render_questions_readme(cfg: KhepriConfig) -> str:
    """Render `questions/README.md`."""
    ext = cfg.agent("extractor")
    gnd = cfg.agent("grounder")
    stat = cfg.agent("statistician")
    acur = cfg.agent("assertion_curator")
    return f"""# Scientific Question Backlog (`questions/`)

`questions/backlog.jsonl` is the git-native, schema-validated backlog of open scientific questions for **{cfg.disease.name} ({cfg.disease.short_name})**.

## Pipeline

1. **Mining ({ext.name}):** Extracts open questions from paper Discussion/Conclusion sections (or `[QUESTION]` GitHub issues) as `status: "raw"` rows with verbatim `discussion_quote` provenance.
2. **Question QC ({gnd.name}):** Grounds `target_entities` to ontology CURIEs, deduplicates near-duplicates (`status: "merged"` with `merged_sources`), splits compound questions, drops fluff, and computes corpus readiness (`corpus_claim_count`, `corpus_pmid_count`) to promote rows to `status: "ready"`.
3. **Assertion Synthesis ({stat.name} -> {acur.name}):** Ready questions with sufficient corpus support enter the Assertion pipeline (`assertions/pending/` -> `assertions/accepted/<verdict>/A####.json`).

## Validation & CLI

```bash
uv run khepri questions validate-backlog
uv run khepri questions score-readiness
```
"""


