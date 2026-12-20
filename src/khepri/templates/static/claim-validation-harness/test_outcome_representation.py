"""A claim without a triple (DESIGN.md A7) and no strength-based predicate (A2). The predicate says what the
paper found, evidence_strength stays a property of the claim: no predicate is chosen by strength.

Run:  uv run --extra dev pytest scientific-governance -q
Covers claims/schema.json and claim_validator.py (validate_no_triple). Offline.
"""
import copy
import json

import pytest

import claim_validator as cv  # pytest puts this directory on sys.path
from harness_fixtures import GROUNDER, corpus_files, load_fixture, pending_from_accepted

SCHEMA, CONTRACT, RUBRIC, EDGES = cv.load_specs()
ACCEPTED = load_fixture("accepted_encodes.json")
# A grounded pending claim built from the accepted fixture, not read from claims/pending/: claims in that
# folder move to accepted/rejected, which must not break these tests.
PENDING = pending_from_accepted(ACCEPTED)
NODES = [{"label": "BRCA1", "identifier": "HGNC:1100"}]


def run(claim, tmp_path, contract=None):
    p = tmp_path / "claim.json"
    p.write_text(json.dumps(claim))
    return cv.validate_file(p, SCHEMA, contract or CONTRACT, RUBRIC, EDGES)


def errors(msgs):
    return [m for m in msgs if not m.startswith("WARN:")]


def warns(msgs):
    return [m for m in msgs if m.startswith("WARN:")]


def only(claim, fn, contract=None):
    return fn(claim, contract or CONTRACT)


def grounded_without_triple(base=ACCEPTED, **kw):
    """A claim with a `grounded` event and no triple: it has no triple by design."""
    c = copy.deepcopy(base)
    c["semantic_triple"] = None
    c["related_nodes"] = copy.deepcopy(NODES)
    c["curation_history"] = c["curation_history"][:1] + [
        {"event": "grounded", "date": "2026-11-17", "agent": GROUNDER}] + c["curation_history"][1:]
    c.update(kw)
    return c


# ================================================ a claim without a triple (DESIGN.md A7)
def test_graph_representation_is_gone_from_the_schema_and_the_contract(tmp_path):
    assert "graph_representation" not in SCHEMA["properties"]
    assert "claim_only" not in CONTRACT
    assert not hasattr(cv, "validate_graph_representation")
    ok, msgs = run({**ACCEPTED, "graph_representation": "direct_edge"}, tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs), msgs


def test_a_grounded_claim_with_no_triple_and_related_nodes_passes(tmp_path):
    ok, msgs = run(grounded_without_triple(), tmp_path)
    assert ok, msgs


@pytest.mark.parametrize("nodes", [[], None])
def test_a_grounded_claim_with_no_triple_and_no_related_nodes_fails(nodes):
    c = grounded_without_triple()
    if nodes is None:
        del c["related_nodes"]
    else:
        c["related_nodes"] = nodes
    msgs = cv.validate_no_triple(c)
    assert len(msgs) == 1 and "non-empty related_nodes" in msgs[0]


@pytest.mark.parametrize("status", ["pending", "rejected"])
def test_a_null_triple_before_any_grounded_event_is_not_checked(status):
    c = {**copy.deepcopy(ACCEPTED), "semantic_triple": None, "related_nodes": [], "status": status}
    assert not any(e["event"] == "grounded" for e in c["curation_history"])
    assert cv.validate_no_triple(c) == []


@pytest.mark.parametrize("nodes", [[], None])
def test_an_accepted_claim_with_no_triple_and_no_related_nodes_fails_even_without_a_grounded_event(nodes, tmp_path):
    c = {**copy.deepcopy(ACCEPTED), "semantic_triple": None}
    assert not any(e["event"] == "grounded" for e in c["curation_history"])
    if nodes is None:
        c.pop("related_nodes", None)
    else:
        c["related_nodes"] = nodes
    msgs = cv.validate_no_triple(c)
    assert len(msgs) == 1 and "non-empty related_nodes" in msgs[0]
    ok, full = run(c, tmp_path)
    assert not ok and any("non-empty related_nodes" in m for m in errors(full))


def test_a_claim_with_a_triple_is_not_checked():
    assert cv.validate_no_triple(ACCEPTED) == []


def test_an_accepted_claim_with_no_triple_needs_no_marker(tmp_path):
    c = {**copy.deepcopy(ACCEPTED), "semantic_triple": None}
    ok, msgs = run(c, tmp_path)
    assert ok, msgs


# ============================================================== no strength-based predicate
def treats(strength, status="accepted"):
    c = copy.deepcopy(ACCEPTED)
    c["status"] = status
    c["evidence_strength"] = strength
    c["semantic_triple"] = {**c["semantic_triple"], "predicate": "TREATS"}
    return c


def test_the_contract_and_edge_constraints_carry_no_strength_gate_on_a_predicate():
    assert "treats_strength_threshold" not in CONTRACT
    assert "IN_CLINICAL_TRIALS_FOR" not in EDGES["edge_types"]
    assert "IN_CLINICAL_TRIALS_FOR" not in EDGES["predicate_mapping"]
    for name, spec in EDGES["edge_types"].items():
        assert "min_evidence_strength" not in spec and "max_evidence_strength" not in spec, name
    assert not hasattr(cv, "validate_treats_threshold")


@pytest.mark.parametrize("strength", [1, 2, 3, 4, 5])
def test_a_treats_claim_is_not_flagged_at_any_strength(strength, tmp_path):
    ok, msgs = run(treats(strength), tmp_path)
    assert not [m for m in msgs if "needs evidence_strength" in m or "IN_CLINICAL_TRIALS_FOR" in m], msgs


@pytest.mark.parametrize("status", ["accepted", "pending", "rejected"])
def test_a_treats_claim_at_strength_three_passes_the_predicate_checks_whatever_its_status(status, tmp_path):
    ok, msgs = run(treats(3, status=status), tmp_path)
    assert not [m for m in msgs if "TREATS" in m and "evidence_strength" in m], msgs


# ================================================================================ corpus
def test_the_corpus_has_zero_failures_and_no_strength_warns():
    flagged, failures = [], []
    for f in corpus_files():
        ok, msgs = cv.validate_file(f, SCHEMA, CONTRACT, RUBRIC, EDGES)
        if not ok:
            failures.append((f.name, errors(msgs)))
        if any("needs evidence_strength" in m for m in warns(msgs)):
            flagged.append(f.stem)
    assert failures == []
    assert flagged == []


# ==================================================================== predicate lists
def test_predicate_mapping_is_the_only_predicate_list_and_includes_adverse_event():
    assert "allowed_predicates" not in CONTRACT          # removed in v2.5: predicate_mapping is authoritative
    mapping = set(cv.normalize_predicate_mapping(EDGES))
    assert "HAS_ADVERSE_EVENT" in mapping and EDGES["predicate_mapping"]["HAS_ADVERSE_EVENT"] == "biolink:has_adverse_event"
