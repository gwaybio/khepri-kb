"""domain_range_check (claim_contract v2.5): node types of a triple's subject and object
against the predicate's from/to lists in edge_constraints.yaml, read from related_nodes labels.

Run:  uv run --extra dev pytest scientific-governance -q
"""
import copy
import json

import pytest

import claim_validator as cv  # pytest puts this directory on sys.path
from harness_fixtures import corpus_files, load_fixture, seed_corpus

SCHEMA, CONTRACT, RUBRIC, EDGES = cv.load_specs()
ACCEPTED = load_fixture("accepted_encodes.json")    # BRCA1 ENCODES BRCA1 protein
S_ID, O_ID = ACCEPTED["semantic_triple"]["subject_id"], ACCEPTED["semantic_triple"]["object_id"]


def claim(predicate="ENCODES", subject=("Gene", S_ID), obj=("Protein", O_ID), status="accepted", extra_nodes=()):
    c = copy.deepcopy(ACCEPTED)
    c["status"] = status
    c["semantic_triple"] = {**c["semantic_triple"], "predicate": predicate, "subject_id": subject[1], "object_id": obj[1]}
    c["related_nodes"] = [{"label": subject[0], "identifier": subject[1]}, {"label": obj[0], "identifier": obj[1]},
                          *({"label": l, "identifier": i} for l, i in extra_nodes)]
    return c


def check(c, contract=None):
    return cv.validate_domain_range(c, contract or CONTRACT, EDGES)


def with_rule(**kw):
    contract = copy.deepcopy(CONTRACT)
    contract["domain_range_check"].update(kw)
    return contract


# The contract may run the type check at WARN (until a curator review promotes it) or at FAIL; the
# tests below read the level instead of assuming one.
LEVEL = CONTRACT["domain_range_check"]["enforcement"]
LEVEL_PREFIX = {"WARN": "WARN: domain/range", "FAIL": "Contract: domain/range"}[LEVEL]


def test_the_contract_block_is_what_the_tests_assume():
    rule = CONTRACT["domain_range_check"]
    assert rule["enforcement"] in ("WARN", "FAIL")
    assert (rule["missing_related_node"], rule["applies_to"]) == ("FAIL", ["accepted", "pending"])
    assert EDGES["edge_types"]["ACTIVATES"]["from"] == ["Protein"] and EDGES["edge_types"]["ACTIVATES"]["to"] == ["Protein", "Pathway"]


# ============================================================================ matching types
def test_a_claim_whose_labels_match_from_and_to_passes_silently():
    assert check(claim()) == []


def test_multi_valued_from_and_to_accept_any_listed_type():
    assert check(claim("ACTIVATES", ("Protein", "UniProtKB:P1"), ("Pathway", "R-HSA-1"))) == []
    assert check(claim("ACTIVATES", ("Protein", "UniProtKB:P1"), ("Protein", "UniProtKB:P2"))) == []
    assert check(claim("INHIBITS", ("Drug", "CHEBI:1"), ("Protein", "UniProtKB:P2"))) == []


# ============================================================================ violations
def test_a_gene_object_for_activates_is_flagged_at_the_contract_enforcement_level():
    msgs = check(claim("ACTIVATES", ("Protein", "UniProtKB:P38398"), ("Gene", "NCBIGene:5888")))
    assert len(msgs) == 1 and msgs[0].startswith(f"{LEVEL_PREFIX}: ACTIVATES object NCBIGene:5888")
    assert "['Gene']" in msgs[0] and "['Protein', 'Pathway']" in msgs[0]


def test_a_gene_subject_for_causes_is_flagged_on_the_subject_side():
    msgs = check(claim("CAUSES", ("Gene", "NCBIGene:675"), ("Disease", "MONDO:0007254")))
    assert len(msgs) == 1 and "CAUSES subject NCBIGene:675" in msgs[0] and "['Mutation']" in msgs[0]


def test_both_sides_wrong_gives_two_messages():
    assert len(check(claim("ACTIVATES", ("Gene", "NCBIGene:1"), ("Gene", "NCBIGene:2")))) == 2


def test_the_type_comes_from_related_nodes_not_from_the_curie_prefix():
    # a UniProtKB CURIE labelled Gene is a violation; an NCBIGene CURIE labelled Protein passes
    assert check(claim("ACTIVATES", ("Gene", "UniProtKB:P1"), ("Protein", "UniProtKB:P2")))
    assert check(claim("ACTIVATES", ("Protein", "NCBIGene:1"), ("Protein", "NCBIGene:2"))) == []


def test_a_node_with_several_labels_passes_if_any_label_is_allowed():
    c = claim("GENE_ASSOCIATED_WITH_CONDITION", ("Gene", "NCBIGene:672"), ("Disease", "MONDO:1"), extra_nodes=[("Mutation", "NCBIGene:672")])
    assert check(c) == []
    c2 = claim("ACTIVATES", ("Protein", "UniProtKB:P1"), ("Gene", "NCBIGene:3"), extra_nodes=[("Pathway", "NCBIGene:3")])
    assert check(c2) == []


# ============================================================================ enforcement
@pytest.mark.parametrize("level, prefix", [("WARN", "WARN: domain/range"), ("FAIL", "Contract: domain/range")])
def test_enforcement_is_read_from_the_contract(level, prefix):
    msgs = check(claim("ACTIVATES", ("Protein", "UniProtKB:P1"), ("Gene", "NCBIGene:3")), with_rule(enforcement=level))
    assert len(msgs) == 1 and msgs[0].startswith(prefix)


def test_a_warn_enforcement_lets_the_claim_pass_validation(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps(claim("ACTIVATES", ("Protein", "UniProtKB:P1"), ("Gene", "NCBIGene:3"))))
    ok, msgs = cv.validate_file(p, SCHEMA, with_rule(enforcement="WARN"), RUBRIC, EDGES)
    assert any(m.startswith("WARN: domain/range") for m in msgs), msgs
    # (other post-grounding rules may fail this synthetic claim; only the domain/range level matters)
    assert not any(m.startswith("Contract: domain/range") for m in msgs)


def test_a_fail_enforcement_rejects_the_claim_end_to_end(tmp_path):
    contract = with_rule(enforcement="FAIL")
    p = tmp_path / "c.json"
    p.write_text(json.dumps(claim("ACTIVATES", ("Protein", "UniProtKB:P1"), ("Gene", "NCBIGene:3"))))
    ok, msgs = cv.validate_file(p, SCHEMA, contract, RUBRIC, EDGES)
    assert not ok and any(m.startswith("Contract: domain/range") for m in msgs)


# ============================================================================ missing related node
@pytest.mark.parametrize("which", ["subject", "object"])
def test_a_curie_with_no_related_nodes_entry_is_a_fail_whatever_the_enforcement(which):
    c = claim()
    ident = S_ID if which == "subject" else O_ID
    c["related_nodes"] = [n for n in c["related_nodes"] if n["identifier"] != ident]
    for contract in (CONTRACT, with_rule(enforcement="WARN"), with_rule(enforcement="FAIL")):
        msgs = check(c, contract)
        assert len(msgs) == 1 and msgs[0].startswith("Contract: domain/range:") and f"{which} {ident} has no related_nodes entry" in msgs[0]


def test_empty_or_missing_related_nodes_means_both_curies_are_missing():
    for value in ([], None):
        c = claim()
        if value is None:
            del c["related_nodes"]
        else:
            c["related_nodes"] = value
        assert len(check(c)) == 2


def test_the_missing_node_level_is_read_from_the_contract():
    c = claim()
    c["related_nodes"] = c["related_nodes"][:1]
    msgs = check(c, with_rule(missing_related_node="WARN"))
    assert len(msgs) == 1 and msgs[0].startswith("WARN: domain/range")


# ============================================================================ exemptions
@pytest.mark.parametrize("status, checked", [("accepted", True), ("pending", True), ("rejected", False)])
def test_rejected_claims_are_exempt_and_the_statuses_come_from_the_contract(status, checked):
    c = claim("ACTIVATES", ("Protein", "UniProtKB:P1"), ("Gene", "NCBIGene:3"), status=status)
    assert bool(check(c)) is checked


def test_applies_to_is_read_from_the_contract():
    c = claim("ACTIVATES", ("Protein", "UniProtKB:P1"), ("Gene", "NCBIGene:3"), status="rejected")
    assert check(c, with_rule(applies_to=["accepted", "pending", "rejected"]))
    p = claim("ACTIVATES", ("Protein", "UniProtKB:P1"), ("Gene", "NCBIGene:3"), status="pending")
    assert check(p, with_rule(applies_to=["accepted"])) == []


def test_a_null_triple_is_skipped():
    c = {**claim(), "semantic_triple": None, "graph_representation": "claim_only"}
    assert check(c) == []
    assert check({k: v for k, v in claim().items() if k != "semantic_triple"}) == []


def test_a_predicate_without_an_edge_types_entry_is_left_to_the_predicate_check():
    assert check(claim("NOT_A_PREDICATE")) == []


# ============================================================================ spec errors
@pytest.mark.parametrize("bad", [None, {}, {"enforcement": "WARN", "applies_to": ["accepted"]},
                                 {"enforcement": "MAYBE", "missing_related_node": "FAIL", "applies_to": ["accepted"]},
                                 {"enforcement": "WARN", "missing_related_node": "FAIL", "applies_to": "accepted"}])
def test_a_contract_without_a_usable_block_is_a_spec_error_when_a_triple_is_present(bad):
    contract = {k: v for k, v in CONTRACT.items() if k != "domain_range_check"}
    if bad is not None:
        contract["domain_range_check"] = bad
    with pytest.raises(cv.SpecError):
        check(claim(), contract)
    assert check({**claim(), "semantic_triple": None}, contract) == []     # no triple: block not needed


def test_main_returns_2_when_the_block_is_missing(monkeypatch, tmp_path, capsys):
    contract = {k: v for k, v in CONTRACT.items() if k != "domain_range_check"}
    path = tmp_path / "claim_contract.yaml"
    path.write_text(cv.yaml.safe_dump(contract))
    monkeypatch.setattr(cv, "CONTRACT_PATH", path)
    seed_corpus(cv, monkeypatch, tmp_path)      # the block is read per claim, so the corpus must not be empty
    assert cv.main() == 2 and "domain_range_check" in capsys.readouterr().err


# ================================================================================== corpus
def corpus():
    out = {}
    for f in corpus_files():
        out[f.stem] = (json.loads(f.read_text()), cv.validate_file(f, SCHEMA, CONTRACT, RUBRIC, EDGES))
    return out


def test_the_corpus_domain_range_findings_are_exactly_the_known_ones():
    warn, fail = {}, {}
    for name, (c, (ok, msgs)) in corpus().items():
        for m in msgs:
            if "domain/range" in m:
                (warn if m.startswith("WARN:") else fail).setdefault(name, []).append(m)
    # No known exceptions: every claim in the corpus is type-correct and names both CURIEs in related_nodes.
    assert set(warn) == set(), sorted(warn)
    assert set(fail) == set(), sorted(fail)
    assert all(c["status"] != "rejected" for n, (c, _) in corpus().items() if n in warn or n in fail)


def test_every_corpus_claim_with_a_triple_has_both_curies_in_related_nodes():
    missing = []
    for name, (c, _) in corpus().items():
        t = c.get("semantic_triple")
        if t and c["status"] in ("accepted", "pending"):
            ids = {n["identifier"] for n in c.get("related_nodes") or []}
            if t["subject_id"] not in ids or t["object_id"] not in ids:
                missing.append(name)
    assert missing == [], missing
