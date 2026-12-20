#!/usr/bin/env python3
"""Claim validator — PROTECTED (human-owned, do not modify via agent PR).

Validates claims in claims/pending/ against:
  - claims/schema.json (JSON Schema)
  - scientific-governance/scientific-claim-rules/claim_contract.yaml (claim type rules)
  - scientific-governance/scientific-claim-rules/evidence_rubric.yaml (strength/type consistency)
  - scientific-governance/scientific-claim-rules/edge_constraints.yaml (predicate + CURIE checks, post-grounding)
  - scientific-governance/scientific-claim-rules/node_schemas.yaml (entity CURIE prefix allowlists)

Agents write claims; this validator checks them. The validator is not modifiable
by agents without a PR reviewed and approved by the human PI.
"""
import argparse
import copy
import json
import re
import sys
from datetime import date
from pathlib import Path

try:
    import jsonschema
    import yaml
except ImportError:
    print("ERROR: jsonschema and pyyaml are missing. Run with: uv run python scientific-governance/claim-validation-harness/claim_validator.py")
    sys.exit(1)

REPO_ROOT = Path(__file__).parent.parent.parent
SCHEMA_PATH = REPO_ROOT / "claims" / "schema.json"
CONTRACT_PATH = REPO_ROOT / "scientific-governance" / "scientific-claim-rules" / "claim_contract.yaml"
RUBRIC_PATH = REPO_ROOT / "scientific-governance" / "scientific-claim-rules" / "evidence_rubric.yaml"
EDGE_CONSTRAINTS_PATH = REPO_ROOT / "scientific-governance" / "scientific-claim-rules" / "edge_constraints.yaml"
NODE_SCHEMAS_PATH = REPO_ROOT / "scientific-governance" / "scientific-claim-rules" / "node_schemas.yaml"
PENDING_DIR   = REPO_ROOT / "claims" / "pending"
SECONDARY_DIR = REPO_ROOT / "claims" / "secondary"
ACCEPTED_DIR  = REPO_ROOT / "claims" / "accepted"
REJECTED_DIR  = REPO_ROOT / "claims" / "rejected"

# CURIE format: PREFIX:identifier — no pipes, no whitespace.
# Valid:   NCBIGene:672  UniProtKB:P38398  MONDO:0005148  HP:0000822
# Invalid: NCBIGene:4974|NCBIGene:5921   (pipe-delimited multi-CURIE)
#          HGNC:7765 (space in identifier)
CURIE_RE = re.compile(r'^[A-Za-z][A-Za-z0-9._-]*:[^\s|]+$')


# --- predicate_mapping (edge_constraints.yaml v2.1) -----------------------------------------
# Each entry is EITHER a string ("biolink:treats") OR an object carrying qualifiers:
#   {biolink_predicate, qualified_predicate, object_aspect_qualifier, object_direction_qualifier}
# normalize_predicate_mapping() turns both into the object form and rejects anything else, so a
# typo in the spec fails loudly instead of silently dropping a qualifier.
BIOLINK_PREDICATE_RE = re.compile(r"^biolink:[a-z][a-z0-9_]*$")
QUALIFIER_KEYS = ("qualified_predicate", "object_aspect_qualifier", "object_direction_qualifier")
MAPPING_KEYS = ("biolink_predicate",) + QUALIFIER_KEYS
DEFAULT_POLARITY = "positive"


class SpecError(ValueError):
    """edge_constraints.yaml (or another spec file) is malformed. Raised, never swallowed."""


def normalize_predicate_mapping(edge_constraints):
    """Return {EDGE: {"biolink_predicate": ..., <qualifier>: ...}} for every predicate_mapping entry."""
    raw = edge_constraints.get("predicate_mapping")
    if not isinstance(raw, dict) or not raw:
        raise SpecError("edge_constraints.yaml: predicate_mapping must be a non-empty mapping")
    out = {}
    for edge, entry in raw.items():
        where = f"edge_constraints.yaml predicate_mapping[{edge}]"
        if isinstance(entry, str):
            entry = {"biolink_predicate": entry}
        elif not isinstance(entry, dict):
            raise SpecError(f"{where}: must be a string or an object, got {type(entry).__name__}")
        unknown = sorted(set(entry) - set(MAPPING_KEYS))
        if unknown:
            raise SpecError(f"{where}: unknown key(s) {unknown} (allowed: {list(MAPPING_KEYS)})")
        for key, val in entry.items():
            if not isinstance(val, str) or not val.strip():
                raise SpecError(f"{where}: {key} must be a non-empty string, got {val!r}")
        pred = entry.get("biolink_predicate")
        if pred is None:
            raise SpecError(f"{where}: object form needs biolink_predicate")
        if not BIOLINK_PREDICATE_RE.match(pred):
            raise SpecError(f"{where}: biolink_predicate {pred!r} must look like biolink:snake_case")
        qp = entry.get("qualified_predicate")
        if qp is not None and not BIOLINK_PREDICATE_RE.match(qp):
            raise SpecError(f"{where}: qualified_predicate {qp!r} must look like biolink:snake_case")
        out[edge] = dict(entry)
    return out


def claim_polarity(claim):
    """result_polarity of a claim: 'positive' unless semantic_triple says 'negative'."""
    triple = claim.get("semantic_triple") or {}
    return triple.get("result_polarity", DEFAULT_POLARITY)


def load_specs():
    schema = json.loads(SCHEMA_PATH.read_text())
    contract = yaml.safe_load(CONTRACT_PATH.read_text())
    rubric = yaml.safe_load(RUBRIC_PATH.read_text())
    edge_constraints = yaml.safe_load(EDGE_CONSTRAINTS_PATH.read_text())
    normalize_predicate_mapping(edge_constraints)      # a malformed spec stops everything here
    return schema, contract, rubric, edge_constraints


_NODE_SCHEMAS_CACHE: dict[tuple[Path, int, int, int], dict] = {}


def normalize_node_schemas(raw):
    """Return the label -> schema mapping from node_schemas.yaml, validating allowed_id_prefixes."""
    if not isinstance(raw, dict):
        raise SpecError("node_schemas.yaml: root must be a mapping")
    schemas = raw["node_schemas"] if "node_schemas" in raw else raw
    if not isinstance(schemas, dict) or not schemas:
        raise SpecError("node_schemas.yaml: node_schemas must be a non-empty mapping")
    for label, spec in schemas.items():
        if not isinstance(spec, dict):
            raise SpecError(f"node_schemas.yaml node_schemas[{label}]: must be a mapping")
        if "allowed_id_prefixes" in spec:
            prefixes = spec["allowed_id_prefixes"]
            if (not isinstance(prefixes, list) or not prefixes
                    or not all(isinstance(p, str) and p and not any(ch.isspace() for ch in p) for p in prefixes)):
                raise SpecError(
                    f"node_schemas.yaml node_schemas[{label}].allowed_id_prefixes: "
                    f"must be a non-empty list of non-empty strings without whitespace, got {prefixes!r}"
                )
    return schemas


def _load_node_schemas_cached(path=None):
    target = Path(path) if path is not None else NODE_SCHEMAS_PATH
    st = target.stat()
    key = (target.resolve(), st.st_mtime_ns, st.st_size, st.st_ino)
    cached = _NODE_SCHEMAS_CACHE.get(key)
    if cached is not None:
        return cached
    schemas = normalize_node_schemas(yaml.safe_load(target.read_text()))
    _NODE_SCHEMAS_CACHE[key] = schemas
    return schemas


def load_node_schemas(path=None):
    """Load and validate node_schemas.yaml (single source of truth for allowed_id_prefixes)."""
    return copy.deepcopy(_load_node_schemas_cached(path))


def validate_json_schema(claim, schema):
    errors = []
    validator = jsonschema.Draft7Validator(schema)
    for err in validator.iter_errors(claim):
        errors.append(f"Schema: {err.message}")
    return errors


def validate_claim_contract(claim, contract):
    errors = []
    claim_type = claim.get("claim_type")
    if claim_type not in contract["claim_types"]:
        return [f"Contract: unknown claim_type '{claim_type}'"]

    rules = contract["claim_types"][claim_type]
    strength = claim.get("evidence_strength", 0)
    min_strength = rules.get("min_evidence_strength", 1)
    if strength < min_strength:
        errors.append(f"Contract: evidence_strength {strength} below minimum {min_strength} for '{claim_type}'")

    evidence_type = claim.get("evidence_type")
    labels = contract.get("evidence_types")
    if not isinstance(labels, dict) or not labels:
        raise SpecError("claim_contract.yaml: evidence_types block (ECO id: label) is missing")
    if evidence_type is not None and evidence_type not in labels:
        errors.append(f"Contract: evidence_type '{evidence_type}' is not one of the ECO terms in "
                      f"claim_contract.yaml evidence_types: {sorted(labels)}")
    allowed = rules.get("allowed_evidence_types", [])
    if evidence_type and allowed and evidence_type not in allowed:
        errors.append(f"Contract: evidence_type '{evidence_type}' not allowed for '{claim_type}'. Allowed: {allowed}")

    # ID lifecycle rules: pending claims have pending_id, accepted have claim_id
    status = claim.get("status")
    claim_id = claim.get("claim_id")
    pending_id = claim.get("pending_id")
    if status == "pending":
        if claim_id is not None:
            errors.append(
                "Contract: pending claim must not have claim_id set "
                "(C#### is assigned only on acceptance)"
            )
        if not pending_id:
            errors.append(
                "Contract: pending claim must have pending_id set "
                "(8-char hex, generated by generate_pending_id())"
            )
    elif status == "accepted":
        if not claim_id or not re.fullmatch(r'C[0-9]{4,}', str(claim_id)):
            errors.append(
                f"Contract: accepted claim must have claim_id (C####+, 4 or more digits) set, got {claim_id!r}"
            )
    elif status == "rejected":
        # Accept both R####+ (new system) and C####+ (legacy — pre-two-stage-ID claims).
        # Legacy C#### rejected claims remain accepted; R####+
        # will be used for all rejections going forward.
        if not claim_id or not re.fullmatch(r'[CR][0-9]{4,}', str(claim_id)):
            errors.append(
                f"Contract: rejected claim must have claim_id set to "
                f"R####+ (new) or C####+ (legacy), got {claim_id!r}"
            )

    resurrected_from = claim.get("resurrected_from")
    if resurrected_from is not None and not re.fullmatch(r'R[0-9]{4,}', str(resurrected_from)):
        errors.append(
            f"Contract: resurrected_from must match R####+ (4 or more digits), got {resurrected_from!r}"
        )

    # Rejected claims must carry a rejection_class (on the latest rejected event) so the routing
    # decision (structural→grounder, biological→graph_builder) is unambiguous.
    if claim.get("status") == "rejected":
        rc = rejection_class(claim)
        if rc not in ("structural", "biological"):
            errors.append(
                f"Contract: status='{claim['status']}' requires rejection_class "
                f"to be 'structural' or 'biological', got {rc!r}"
            )

    return errors


def history_events(claim):
    """The well-formed entries of curation_history (dicts), in file order."""
    history = claim.get("curation_history")
    return [e for e in history if isinstance(e, dict)] if isinstance(history, list) else []


def rejection_class(claim):
    """The rejection_class of the claim's latest `rejected` event, or None. The only home of the rejection fields."""
    for event in reversed(history_events(claim)):
        if event.get("event") == "rejected":
            return event.get("rejection_class")
    return None


def extracted_date(claim):
    """The date of the claim's first `extracted` event, or None when there is none or it is malformed."""
    for event in history_events(claim):
        if event.get("event") == "extracted":
            return _parse_iso_date(event.get("date"))
    return None


def _norm_text(s):
    """Lower-case, collapse whitespace, drop one trailing period: for comparing quote to claim_text."""
    return re.sub(r"\s+", " ", str(s)).strip().lower().rstrip(".").strip()


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_iso_date(value):
    """Strict YYYY-MM-DD -> date, else None.

    The JSON Schema checks the shape of a date with a pattern, not its calendar validity, so a
    value such as 2026-13-45 reaches this code. Comparing
    them as raw strings is unsafe (" 2026-12-02" sorts before "2026-12-01" and would be
    treated as a legacy claim). date.fromisoformat alone is too lenient ("20261202").
    """
    if not isinstance(value, str) or not _ISO_DATE_RE.match(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _source_quote_cutoff(rule):
    """The contract's required_from as a date; a malformed value is a loud configuration error."""
    cutoff = _parse_iso_date(str(rule["required_from"]))
    if cutoff is None:
        raise ValueError(f"claim_contract.yaml source_quote.required_from is not YYYY-MM-DD: "
                         f"{rule['required_from']!r}")
    return cutoff


def source_quote_required(claim, contract):
    """True if this claim must carry a source_quote (extracted on/after the contract cutoff).

    A missing or malformed `extracted` event date is treated as NEW (strict), never as legacy, so a
    bad date cannot be used to dodge the requirement. validate_curation_history reports it.
    """
    rule = contract.get("source_quote")
    if not rule:
        return False
    extracted = extracted_date(claim)
    return extracted is None or extracted >= _source_quote_cutoff(rule)


def validate_source_quote(claim, contract):
    """source_quote must be present and sane for new claims; legacy claims may omit it.

    Does not check that the quote occurs in the paper (no paper text is stored in the repo).
    """
    rule = contract.get("source_quote")
    if not rule:
        return []
    _source_quote_cutoff(rule)  # fail on a malformed cutoff whether or not this claim has a quote
    quote = claim.get("source_quote")
    has_quote = isinstance(quote, str) and quote.strip() != ""
    date_errors = []
    if not has_quote:
        if source_quote_required(claim, contract):
            return date_errors + [
                f"Contract: source_quote is required for claims extracted on or after "
                f"{rule['required_from']} (copy the verbatim sentence from the paper); "
                f"got {quote!r}"
            ]
        # Legacy claim: not required and not backfilled, but visible so the gap can be worked down.
        return [
            f"WARN: source_quote missing (legacy claim extracted before "
            f"{rule['required_from']}; not required)"
        ]
    errors = list(date_errors)
    min_len = rule.get("min_length", 0)
    if len(quote.strip()) < min_len:
        errors.append(
            f"Contract: source_quote is only {len(quote.strip())} characters; "
            f"a verbatim sentence from the paper needs at least {min_len}"
        )
    if rule.get("must_differ_from_claim_text") and _norm_text(quote) == _norm_text(claim.get("claim_text", "")):
        errors.append(
            "Contract: source_quote is identical to claim_text; it must be the paper's own "
            "sentence, not a copy of the extracted claim"
        )
    return errors


PMID_RE = re.compile(r"PMID:[0-9]{6,8}")   # used with fullmatch: "$" would accept a trailing newline


def validate_source_tier(claim, contract):
    """source_tier / cited_pmids rules (claim_contract.yaml v2.2 source_tier block).

    FAIL: secondary without a non-empty cited_pmids; non-empty cited_pmids on a primary (or
          absent source_tier) claim; an entry that is not PMID: plus 6-8 digits; a secondary claim
          whose status is accepted (accept_claim() refuses it, and a file that got there some
          other way is still wrong); a secondary claim with evidence_strength above strength_cap;
          the two-way ECO rule: a secondary claim must have evidence_type `secondary_evidence_type`
          (ECO:0000033), and that type is only allowed on a secondary claim.
    Absent source_tier means primary.
    """
    errors = []
    tier = claim.get("source_tier", "primary")
    pmids = claim.get("cited_pmids")
    listed = pmids if isinstance(pmids, list) else []

    for entry in listed:
        if not isinstance(entry, str) or not PMID_RE.fullmatch(entry):
            errors.append(f"Contract: cited_pmids entry {entry!r} is not PMID: plus 6-8 digits")
    rule = contract.get("source_tier")
    secondary_type = rule.get("secondary_evidence_type") if isinstance(rule, dict) else None
    if not isinstance(secondary_type, str) or not secondary_type:
        raise SpecError("claim_contract.yaml: source_tier block with secondary_evidence_type is missing")
    if tier == "secondary":
        if claim.get("evidence_type") != secondary_type:
            errors.append(f"Contract: a source_tier secondary claim must have evidence_type "
                          f"{secondary_type} (got {claim.get('evidence_type')!r})")
        if not listed:
            errors.append("Contract: source_tier secondary requires a non-empty cited_pmids "
                          "(the primary paper(s) the review cites)")
        if claim.get("status") == "accepted":
            errors.append("Contract: a source_tier secondary claim cannot be accepted")
        if "strength_cap" not in rule:
            raise SpecError("claim_contract.yaml: source_tier block with strength_cap is missing")
        strength = claim.get("evidence_strength")
        # Real numbers, not only int: the schema (Draft 7) accepts the integer-valued 3.0 as an
        # integer, and isinstance(3.0, int) is False, which would skip the cap.
        if isinstance(strength, (int, float)) and not isinstance(strength, bool) \
                and strength > rule["strength_cap"]:
            errors.append(f"Contract: source_tier secondary claims are capped at evidence_strength "
                          f"{rule['strength_cap']} until confirmed (got {strength})")
    else:
        if claim.get("evidence_type") == secondary_type:
            errors.append(f"Contract: evidence_type {secondary_type} is only allowed on a "
                          f"source_tier secondary claim")
        if listed:
            errors.append("Contract: cited_pmids is only allowed when source_tier is secondary")
    return errors


def validate_no_triple(claim):
    """DESIGN.md A7: a claim may have no semantic_triple, and its entities are then in related_nodes.

    FAIL: semantic_triple null (or absent) with empty or missing related_nodes, when the claim has a
    `grounded` event in curation_history or its status is accepted: such a claim has no triple by
    design, and the entities that replace the triple must be listed. A pending claim with no
    `grounded` event only has not been grounded yet, and nothing is checked. There is no
    graph_representation field: the claim holds no instruction about how it enters the graph.
    """
    if claim.get("semantic_triple") is not None:
        return []
    grounded = any(e.get("event") == "grounded" for e in history_events(claim))
    if (grounded or claim.get("status") == "accepted") and not claim.get("related_nodes"):
        return ["Contract: a grounded or accepted claim with semantic_triple null needs non-empty related_nodes "
                "(its entities stand in for the triple)"]
    return []


def _history_rule(contract):
    rule = contract.get("curation_history")
    if (not isinstance(rule, dict) or not isinstance(rule.get("events"), list)
            or not isinstance(rule.get("status_after"), dict)
            or not isinstance(rule.get("accepted_by"), list)
            or not isinstance(rule.get("reason_required_for"), list)
            or set(rule["status_after"]) != set(rule["events"])):
        raise SpecError("claim_contract.yaml: curation_history block with events, status_after (one "
                        "entry per event), accepted_by and reason_required_for is missing or malformed")
    return rule


def validate_curation_history(claim, contract):
    """claim_contract.yaml `curation_history` (DESIGN.md A4).

    FAIL: the first event is not `extracted`; a date that is not a real YYYY-MM-DD or goes backwards;
          `status` not among the statuses the latest event allows (one rule: status is the result of
          the latest curation event); an `accepted` event by an agent outside accepted_by, or a status
          accepted with no `accepted` event; a rejection_class on a non-rejected event; an event that needs a
          reason (`resurrected`) without one.
    The schema already fixes the vocabulary and the entry fields.
    """
    rule = _history_rule(contract)
    events = history_events(claim)
    if not events:
        return []                         # the schema reports a missing or empty curation_history
    errors = []
    if events[0].get("event") != "extracted":
        errors.append(f"Contract: the first curation_history event must be 'extracted' "
                      f"(got {events[0].get('event')!r})")
    previous = None
    for i, event in enumerate(events):
        when = _parse_iso_date(event.get("date"))
        if when is not None:
            if previous is not None and when < previous:
                errors.append(f"Contract: curation_history[{i}] ({event.get('event')}, {event.get('date')}) "
                              f"is dated before the event above it")
            previous = when
        name = event.get("event")
        if name == "accepted" and event.get("agent") not in rule["accepted_by"]:
            errors.append(f"Contract: an 'accepted' event must be by one of {rule['accepted_by']} "
                          f"(got {event.get('agent')!r})")
        if name in rule["reason_required_for"] and not str(event.get("reason") or "").strip():
            errors.append(f"Contract: a '{name}' event needs a reason")
        if name != "rejected" and event.get("rejection_class") is not None:
            errors.append(f"Contract: rejection_class belongs on a 'rejected' event, not on '{name}'")
    latest = events[-1].get("event")
    allowed = rule["status_after"].get(latest)
    if allowed is not None and claim.get("status") not in allowed:
        errors.append(f"Contract: status {claim.get('status')!r} does not follow the latest curation_history "
                      f"event {latest!r} (allowed: {allowed})")
    if claim.get("status") == "accepted" and not any(e.get("event") == "accepted" for e in events):
        errors.append("Contract: status 'accepted' needs an 'accepted' event in curation_history")
    return errors


def expected_agent_type(claim, contract):
    """The agent_type the claim must store, from claim_contract.yaml `agent_type` and curation_history."""
    rule = contract.get("agent_type")
    if (not isinstance(rule, dict) or not all(isinstance(rule.get(k), str)
                                              for k in ("default", "human_checked", "human_written"))):
        raise SpecError("claim_contract.yaml: agent_type block with default, human_checked and "
                        "human_written is missing or malformed")
    events = history_events(claim)
    first = next((e for e in events if e.get("event") == "extracted"), None)
    if first is not None and first.get("agent") == "human":
        return rule["human_written"]
    if any(e.get("event") in ("verified", "accepted") and e.get("agent") == "human" for e in events):
        return rule["human_checked"]
    return rule["default"]


def validate_agent_type(claim, contract):
    """FAIL when the stored agent_type is not the one curation_history implies (DESIGN.md A6)."""
    expected = expected_agent_type(claim, contract)
    if claim.get("agent_type") is not None and claim["agent_type"] != expected:
        return [f"Contract: agent_type {claim['agent_type']!r} does not match curation_history "
                f"(expected {expected!r})"]
    return []


def validate_dates(claim):
    """source_date and every curation_history and literature_history date must be a real calendar date.

    The schema checks the shape (YYYY-MM-DD); this checks the calendar (2026-02-30 and 2026-13-45 fail).
    """
    errors = []
    if claim.get("source_date") is not None and _parse_iso_date(claim["source_date"]) is None:
        errors.append(f"Contract: source_date {claim['source_date']!r} is not a real YYYY-MM-DD date")
    for field in ("curation_history", "literature_history"):
        entries = claim.get(field)
        for i, entry in enumerate(entries if isinstance(entries, list) else []):
            if isinstance(entry, dict) and _parse_iso_date(entry.get("date")) is None:
                errors.append(f"Contract: {field}[{i}] date {entry.get('date')!r} is not a real YYYY-MM-DD date")
    return errors


def validate_source_year(claim):
    """source_year must equal the year of source_date."""
    when = _parse_iso_date(claim.get("source_date"))
    if when is not None and claim.get("source_year") is not None and claim["source_year"] != when.year:
        return [f"Contract: source_year {claim['source_year']} does not equal the year of source_date {claim['source_date']}"]
    return []


def validate_context(claim, contract):
    """DESIGN.md A5 context fields.

    FAIL: an identifier (organism_id, cell_line_id, cell_type_id, tissue_id, genotype_id, assay_id)
          without its text field; an organism that is `in_vitro` (a system, not an organism); a
          variant with a normalized form (genomic or MANE) but no tool, tool_version and date.
    One value per claim is the schema's: every context field is a single string (or one object).
    """
    pairs = contract.get("context_pairs")
    norm = contract.get("variant_normalization")
    if (not isinstance(pairs, dict) or not pairs or not isinstance(norm, dict)
            or not isinstance(norm.get("requires_when_normalized"), list)):
        raise SpecError("claim_contract.yaml: context_pairs and variant_normalization blocks are missing")
    errors = []
    for text_field, id_field in pairs.items():
        if claim.get(id_field) and not str(claim.get(text_field) or "").strip():
            errors.append(f"Contract: {id_field} is set but {text_field} is empty (the text is the paper's words)")
    organism = claim.get("organism")
    if isinstance(organism, str) and re.sub(r"[\s_-]+", "", organism).lower() == "invitro":
        errors.append("Contract: organism 'in_vitro' is not an organism (it describes the system); "
                      "use the organism the cells come from")
    variant = claim.get("variant")
    if isinstance(variant, dict):
        normalized = any(variant.get(k) for k in ("genomic_hgvs", "mane_c_hgvs", "mane_p_hgvs"))
        missing = [k for k in norm["requires_when_normalized"] if not variant.get(k)]
        if normalized and missing:
            errors.append(f"Contract: a normalized variant needs {missing} (the tool, its version and the date)")
    return errors


def validate_domain_range(claim, contract, edge_constraints):
    """claim_contract.yaml `domain_range_check`: the node types of a triple's subject and object
    must match the predicate's `from` and `to` lists in edge_constraints.yaml edge_types.

    The type of each CURIE is the `label` of the related_nodes entry whose `identifier` equals the
    CURIE (never a CURIE prefix). A node with several labels in one claim passes if any is allowed.
    - subject_id or object_id with no matching related_nodes entry: `missing_related_node`
      (FAIL in the contract; read from it).
    - a label outside from/to: `enforcement` (WARN or FAIL, read from the contract).
    Only claims whose status is in `applies_to` are checked (rejected claims are exempt), only
    when semantic_triple is non-null (claim-only claims have none), and only for a predicate that
    has an edge_types entry (an unknown predicate is the predicate check's finding).
    """
    triple = claim.get("semantic_triple")
    if not isinstance(triple, dict):
        return []
    rule = contract.get("domain_range_check")
    if (not isinstance(rule, dict) or rule.get("enforcement") not in ("WARN", "FAIL")
            or rule.get("missing_related_node") not in ("WARN", "FAIL")
            or not isinstance(rule.get("applies_to"), list)):
        raise SpecError("claim_contract.yaml: domain_range_check block with enforcement, "
                        "missing_related_node (WARN|FAIL) and applies_to is missing or malformed")
    if claim.get("status") not in rule["applies_to"]:
        return []
    edge = (edge_constraints.get("edge_types") or {}).get(triple.get("predicate"))
    if not isinstance(edge, dict) or not isinstance(edge.get("from"), list) or not isinstance(edge.get("to"), list):
        return []

    labels = {}
    for node in claim.get("related_nodes") or []:
        if isinstance(node, dict) and "identifier" in node:
            labels.setdefault(node["identifier"], set()).add(node.get("label"))

    def tag(level, text):
        return f"WARN: {text}" if level == "WARN" else f"Contract: {text}"

    messages = []
    for side, key, allowed in (("subject", "subject_id", edge["from"]), ("object", "object_id", edge["to"])):
        curie = triple.get(key)
        found = labels.get(curie)
        if not found:
            messages.append(tag(rule["missing_related_node"],
                                f"domain/range: {side} {curie} has no related_nodes entry with that identifier"))
        elif not found & set(allowed):
            messages.append(tag(rule["enforcement"],
                                f"domain/range: {triple.get('predicate')} {side} {curie} is labelled "
                                f"{sorted(map(str, found))} in related_nodes; edge_constraints allows {allowed}"))
    return messages


def validate_related_nodes_unique(claim, contract):
    """claim_contract.yaml `related_nodes_unique_identifier`: within one claim's related_nodes each
    identifier appears at most once; the same identifier with two labels (or twice with one) is
    a data-integrity error at the contract's `enforcement` level (FAIL).

    The block has no `applies_to`, and the rule is stated per claim, so it applies to every status.
    """
    rule = contract.get("related_nodes_unique_identifier")
    if not isinstance(rule, dict) or rule.get("enforcement") not in ("WARN", "FAIL"):
        raise SpecError("claim_contract.yaml: related_nodes_unique_identifier block with "
                        "enforcement (WARN|FAIL) is missing or malformed")
    seen = {}
    for node in claim.get("related_nodes") or []:
        if isinstance(node, dict) and "identifier" in node:
            seen.setdefault(node["identifier"], []).append(node.get("label"))
    messages = []
    for identifier, labels in seen.items():
        if len(labels) > 1:
            text = (f"related_nodes: identifier {identifier} appears {len(labels)} times "
                    f"(labels {', '.join(map(str, labels))}); each identifier may appear once")
            messages.append(f"WARN: {text}" if rule["enforcement"] == "WARN" else f"Contract: {text}")
    return messages


def validate_related_nodes_prefixes(claim, node_schemas):
    """node_schemas.yaml `allowed_id_prefixes`: every related_nodes entry whose label declares
    `allowed_id_prefixes` must carry an identifier starting with one of those exact prefixes
    (case-sensitive, followed by at least one character).

    Prefixes are read directly from node_schemas.yaml (single source of truth), in Biolink /
    RTX-KG2 / Monarch canonical priority order. Labels without `allowed_id_prefixes` (e.g.
    Dataset, Publication, Claim) are not restricted here. Applies to every claim status.
    """
    schemas = normalize_node_schemas(node_schemas)
    errors = []
    for node in claim.get("related_nodes") or []:
        if not isinstance(node, dict):
            continue
        label = node.get("label")
        identifier = node.get("identifier")
        if not isinstance(label, str):
            continue
        spec = schemas.get(label)
        if not isinstance(spec, dict) or "allowed_id_prefixes" not in spec:
            continue
        allowed = spec["allowed_id_prefixes"]
        if not isinstance(identifier, str) or not any(
            identifier.startswith(prefix) and len(identifier) > len(prefix)
            for prefix in allowed
        ):
            errors.append(
                f"Contract: related_nodes: {label} identifier {identifier!r} does not start with "
                f"an allowed prefix for {label} (allowed in priority order: {', '.join(allowed)}; "
                f"see node_schemas.yaml)"
            )
    return errors


def validate_rubric(claim, rubric):
    """evidence_rubric.yaml: the strength and the evidence_type must go together.

    The rubric is guidance, enforced at its own `enforcement` level (WARN now, FAIL once a curator
    review of the accepted claims confirms their strength and type pairings). Reports an
    evidence_type the strength's consistency_rules forbid, and one outside the strength's
    allowed_evidence_types.
    """
    level = rubric.get("enforcement")
    if level not in ("WARN", "FAIL"):
        raise SpecError("evidence_rubric.yaml: enforcement WARN|FAIL is missing or malformed")
    strength = claim.get("evidence_strength")
    evidence_type = claim.get("evidence_type")
    if strength is None or evidence_type is None:
        return []
    problems = []
    for rule in rubric.get("consistency_rules", []):
        if rule["evidence_strength"] == strength and evidence_type in rule.get("forbidden_evidence_types", []):
            problems.append(f"Rubric: '{evidence_type}' inconsistent with strength {strength}")
    allowed = (rubric.get("evidence_strength", {}).get(strength) or {}).get("allowed_evidence_types")
    if allowed and evidence_type not in allowed and not problems:
        problems.append(f"Rubric: '{evidence_type}' is not an expected evidence type at strength {strength} "
                        f"(expected {allowed})")
    return [f"WARN: {m}" if level == "WARN" else m for m in problems]


def retired_predicate_behaviour(retired, status):
    """FAIL / WARN / EXEMPT for a claim of `status` that uses a retired predicate.

    Driven by the entry's `validator_behaviour: {accepted, pending, rejected}` block. A status
    that block does not name (under_verification, verified) gets FAIL, the strict
    reading, so nothing slips through on a status the spec did not think about. Entries with no
    block keep the v2.0 rule: `transitional: true` is WARN, otherwise FAIL.
    """
    block = retired.get("validator_behaviour")
    if block is None:
        return "WARN" if retired.get("transitional") else "FAIL"
    if not isinstance(block, dict):
        raise SpecError("edge_constraints.yaml retired_edges: validator_behaviour must be a mapping")
    value = str(block.get(status, "FAIL")).upper()
    if value not in ("FAIL", "WARN", "EXEMPT"):
        raise SpecError(f"edge_constraints.yaml retired_edges: validator_behaviour {status}={value!r} "
                        "must be FAIL, WARN or EXEMPT")
    return value


def validate_post_grounding(claim, edge_constraints):
    """Checks that only run when semantic_triple is present (after the grounder grounds the claim).

    Three mechanical checks:
      1. subject_id / object_id must be single valid CURIEs (no pipes, no whitespace).
      2. predicate must be a biological predicate listed in predicate_mapping in
         scientific-governance/scientific-claim-rules/edge_constraints.yaml (string or object
         entries). A RETIRED predicate (retired_edges) is handled by that entry's
         validator_behaviour, keyed by claim status: FAIL, WARN or EXEMPT. ASSOCIATED_WITH is
         FAIL for accepted and pending claims and EXEMPT for rejected ones. Without a
         validator_behaviour block, `transitional: true` means WARN and anything else FAIL.
      3. related_nodes must not be empty when semantic_triple is populated.

    result_polarity (optional, positive|negative) is validated by claims/schema.json; absent
    means positive (see claim_polarity()).
    """
    errors = []
    warnings: list[str] = []
    triple = claim.get("semantic_triple")
    if not triple:
        return errors  # pre-grounding claim — skip all post-grounding checks

    # 1. CURIE format
    for field in ("subject_id", "object_id"):
        val = triple.get(field)
        if val and not CURIE_RE.match(val):
            errors.append(
                f"Grounding: {field} \"{val}\" is not a valid CURIE "
                f"(must match PREFIX:identifier — no pipes, no spaces)"
            )

    # 2. Predicate must exist in edge_constraints.yaml
    predicate = triple.get("predicate")
    # predicate_mapping is the authoritative list of *biological* predicates.
    # edge_types also holds structural claim-reification edges (HAS_SUBJECT,
    # HAS_OBJECT, EXTRACTED_FROM, SUPPORTS, ...) which are not valid claim predicates.
    allowed_predicates = set(normalize_predicate_mapping(edge_constraints))
    retired_edges = edge_constraints.get("retired_edges") or {}
    if predicate and predicate not in allowed_predicates:
        if predicate in retired_edges:
            behaviour = retired_predicate_behaviour(retired_edges[predicate], claim.get("status"))
            msg = (
                f"Grounding: predicate \"{predicate}\" is retired "
                f"({retired_edges[predicate].get('retired_in', 'v2.0')}) — "
                f"re-ground to a current predicate (see edge_constraints.yaml retired_edges)"
            )
            if behaviour == "WARN":
                warnings.append(msg)
            elif behaviour == "FAIL":
                errors.append(msg + f" [status={claim.get('status')}]")
            # EXEMPT: deliberately silent; the claim is already rejected
        else:
            errors.append(
                f"Grounding: predicate \"{predicate}\" not in edge_constraints.yaml predicate_mapping "
                f"(allowed: {', '.join(sorted(allowed_predicates))})"
            )

    # 3. related_nodes must not be empty when semantic_triple is set
    if not claim.get("related_nodes"):
        errors.append(
            "Grounding: semantic_triple is populated but related_nodes is empty — "
            "list at least the subject and object nodes"
        )

    # Prefix warnings with WARN: so callers can distinguish them from errors
    return errors + [f"WARN: {w}" for w in warnings]


def validate_file(path, schema, contract, rubric, edge_constraints, node_schemas=None):
    try:
        claim = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        return False, [f"JSON parse error: {e}"]
    resolved_node_schemas = _load_node_schemas_cached() if node_schemas is None else node_schemas
    messages = validate_json_schema(claim, schema)
    if not messages:
        messages += validate_claim_contract(claim, contract)
        messages += validate_source_quote(claim, contract)
        messages += validate_source_tier(claim, contract)
        messages += validate_no_triple(claim)
        messages += validate_curation_history(claim, contract)
        messages += validate_agent_type(claim, contract)
        messages += validate_dates(claim)
        messages += validate_source_year(claim)
        messages += validate_context(claim, contract)
        messages += validate_rubric(claim, rubric)
        messages += validate_post_grounding(claim, edge_constraints)
        messages += validate_domain_range(claim, contract, edge_constraints)
        messages += validate_related_nodes_unique(claim, contract)
        messages += validate_related_nodes_prefixes(claim, resolved_node_schemas)
    errors = [m for m in messages if not m.startswith("WARN:")]
    return len(errors) == 0, messages


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Validate claim JSON files against schema, contract, rubric, and edge constraints."
    )
    parser.add_argument(
        "--file",
        "--files",
        dest="files",
        nargs="+",
        type=Path,
        default=None,
        help="Explicit claim JSON file path(s) to validate (default: all files in claims/{pending,secondary,accepted,rejected}).",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        help="Optional positional claim JSON file path(s) to validate.",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args([] if argv is None else argv)

    try:
        schema, contract, rubric, edge_constraints = load_specs()
        node_schemas = load_node_schemas()
    except SpecError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    explicit_paths = []
    seen = set()
    for p in (args.files or []) + list(args.paths or []):
        key = str(p)
        if key not in seen:
            seen.add(key)
            explicit_paths.append(p)

    if explicit_paths:
        claim_files = [f for f in explicit_paths if f.name != ".gitkeep"]
    else:
        claim_files = sorted(
            list(PENDING_DIR.glob("*.json"))
            + list(SECONDARY_DIR.glob("*.json"))
            + list(ACCEPTED_DIR.glob("*.json"))
            + list(REJECTED_DIR.glob("*.json"))
        )
        claim_files = [f for f in claim_files if f.name != ".gitkeep"]

    if not claim_files:
        print("No claims to validate.")
        return 0

    passed = failed = 0
    for path in claim_files:
        if not path.is_file():
            print(f"  FAIL  {path}")
            print("        File not found")
            failed += 1
            continue
        try:
            ok, errors = validate_file(
                path, schema, contract, rubric, edge_constraints, node_schemas=node_schemas
            )
        except SpecError as e:       # a contract block this claim needs is missing or malformed
            print(f"ERROR: {path.name}: {e}", file=sys.stderr)
            return 2
        if ok:
            print(f"  PASS  {path.name}")
            for w in errors:          # on success these are WARN: messages only
                print(f"        {w}")
            passed += 1
        else:
            print(f"  FAIL  {path.name}")
            for e in errors:
                print(f"        {e}")
            failed += 1
    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
