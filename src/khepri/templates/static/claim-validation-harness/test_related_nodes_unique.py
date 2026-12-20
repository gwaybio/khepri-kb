"""related_nodes_unique_identifier (claim_contract v2.5): within one claim's related_nodes
each identifier appears at most once; a repeat (e.g. one CURIE labelled Gene and Mutation) FAILs.

Run:  uv run --extra dev pytest scientific-governance -q
"""
import copy
import json

import pytest

import claim_validator as cv
from harness_fixtures import corpus_files, load_fixture

SCHEMA, CONTRACT, RUBRIC, EDGES = cv.load_specs()
BASE = load_fixture("accepted_encodes.json")


def claim(status="accepted", nodes=None):
    c = copy.deepcopy(BASE)
    c["status"] = status
    if nodes is not None:
        c["related_nodes"] = nodes
    return c


def check(c, contract=None):
    return cv.validate_related_nodes_unique(c, contract or CONTRACT)


def with_rule(**kw):
    contract = copy.deepcopy(CONTRACT)
    contract["related_nodes_unique_identifier"].update(kw)
    return contract


def test_the_contract_block_is_what_the_tests_assume():
    assert CONTRACT["related_nodes_unique_identifier"]["enforcement"] == "FAIL"
    assert "applies_to" not in CONTRACT["related_nodes_unique_identifier"]


def test_unique_identifiers_pass():
    assert check(claim()) == []
    assert check(claim(nodes=[])) == [] and check({**claim(), "related_nodes": None}) == []


def test_one_identifier_with_two_labels_fails():
    nodes = [{"label": "Gene", "identifier": "NCBIGene:672"}, {"label": "Mutation", "identifier": "NCBIGene:672"}]
    msgs = check(claim(nodes=nodes))
    assert len(msgs) == 1 and msgs[0].startswith("Contract: related_nodes: identifier NCBIGene:672 appears 2 times")
    assert "Gene, Mutation" in msgs[0]


def test_the_same_identifier_twice_with_one_label_also_fails():
    nodes = [{"label": "Gene", "identifier": "NCBIGene:1"}, {"label": "Gene", "identifier": "NCBIGene:1"}]
    assert len(check(claim(nodes=nodes))) == 1


def test_two_different_identifiers_with_one_label_pass():
    assert check(claim(nodes=[{"label": "Gene", "identifier": "NCBIGene:1"}, {"label": "Gene", "identifier": "NCBIGene:2"}])) == []


def test_each_repeated_identifier_is_reported_once():
    nodes = [{"label": l, "identifier": i} for i in ("A:1", "B:2") for l in ("Gene", "Mutation")]
    assert len(check(claim(nodes=nodes))) == 2


@pytest.mark.parametrize("status", ["accepted", "pending", "rejected"])
def test_it_applies_to_every_status_because_the_block_has_no_applies_to(status):
    nodes = [{"label": "Gene", "identifier": "NCBIGene:672"}, {"label": "Mutation", "identifier": "NCBIGene:672"}]
    assert len(check(claim(status, nodes))) == 1


@pytest.mark.parametrize("level, prefix", [("FAIL", "Contract:"), ("WARN", "WARN:")])
def test_enforcement_is_read_from_the_contract(level, prefix):
    nodes = [{"label": "Gene", "identifier": "NCBIGene:672"}, {"label": "Mutation", "identifier": "NCBIGene:672"}]
    assert check(claim(nodes=nodes), with_rule(enforcement=level))[0].startswith(prefix)


def test_a_repeat_fails_a_whole_file_end_to_end_and_a_warn_level_does_not(tmp_path):
    c = claim(nodes=BASE["related_nodes"] + [{"label": "Mutation", "identifier": BASE["related_nodes"][0]["identifier"]}])
    p = tmp_path / "c.json"
    p.write_text(json.dumps(c))
    ok, msgs = cv.validate_file(p, SCHEMA, CONTRACT, RUBRIC, EDGES)
    assert not ok and any("appears 2 times" in m for m in msgs)
    ok2, msgs2 = cv.validate_file(p, SCHEMA, with_rule(enforcement="WARN"), RUBRIC, EDGES)
    assert any(m.startswith("WARN:") and "appears 2 times" in m for m in msgs2)


@pytest.mark.parametrize("bad", [None, {}, {"enforcement": "MAYBE"}, "FAIL"])
def test_a_missing_or_malformed_block_is_a_spec_error(bad):
    contract = {k: v for k, v in CONTRACT.items() if k != "related_nodes_unique_identifier"}
    if bad is not None:
        contract["related_nodes_unique_identifier"] = bad
    with pytest.raises(cv.SpecError):
        check(claim(), contract)


def test_the_corpus_has_no_repeated_identifiers():
    known = set()        # no known exceptions
    bad = set()
    for f in corpus_files():
        c = json.loads(f.read_text())
        if cv.validate_related_nodes_unique(c, CONTRACT):
            bad.add(f.stem)
    assert bad <= known, sorted(bad - known)
