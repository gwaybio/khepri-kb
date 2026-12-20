"""Entity CURIE prefix policy (node_schemas.yaml v2.1): every related_nodes entry whose
label defines `allowed_id_prefixes` in node_schemas.yaml must use one of those exact
case-sensitive prefixes (ordered by Biolink / RTX-KG2 / Monarch canonical priority).

Run:  uv run --extra dev pytest scientific-governance/claim-validation-harness/test_curie_prefixes.py -q
"""
import copy
import json

import pytest
import yaml

import claim_validator as cv
from harness_fixtures import FIXTURES, REPO, corpus_files, load_fixture

SCHEMA, CONTRACT, RUBRIC, EDGES = cv.load_specs()
NODE_SCHEMAS = cv.load_node_schemas()
BASE = load_fixture("accepted_encodes.json")

EXPECTED_PREFIXES = {
    "Gene": ["NCBIGene:", "HGNC:"],
    "Protein": ["UniProtKB:", "UMLS:"],
    "Pathway": ["REACT:", "GO:"],
    "Mutation": ["NC_"],
    "Phenotype": ["HP:", "MP:", "ZP:", "FBcv:", "WBPhenotype:", "APO:", "FYPO:", "UPHENO:", "EFO:", "NCIT:"],
    "Disease": ["MONDO:", "UMLS:"],
    "Drug": ["CHEBI:", "UNII:", "PUBCHEM.COMPOUND:", "UMLS:"],
    "ClinicalTrial": ["CLINICALTRIALS:"],
    "CellLine": ["CVCL_"],
    "AnimalModel": ["MGI:"],
}
UNRESTRICTED_LABELS = {"Publication", "Claim", "Dataset"}

VALID_EXAMPLES = [
    ("Gene", "NCBIGene:672"),
    ("Gene", "HGNC:1100"),
    ("Protein", "UniProtKB:P38398"),
    ("Protein", "UMLS:C1234567"),
    ("Pathway", "REACT:R-HSA-5673001"),
    ("Pathway", "GO:0000165"),
    ("Mutation", "NC_000017.11:g.43124030_43124031del"),
    ("Phenotype", "HP:0003002"),
    ("Phenotype", "MP:0002169"),
    ("Phenotype", "ZP:0000001"),
    ("Phenotype", "FBcv:0000358"),
    ("Phenotype", "WBPhenotype:0000535"),
    ("Phenotype", "APO:0000106"),
    ("Phenotype", "FYPO:0000013"),
    ("Phenotype", "UPHENO:0001001"),
    ("Phenotype", "EFO:0006521"),
    ("Phenotype", "NCIT:C17998"),
    ("Disease", "MONDO:0007254"),
    ("Disease", "UMLS:C0006142"),
    ("Drug", "CHEBI:83766"),
    ("Drug", "UNII:WOH1JD9AR8"),
    ("Drug", "PUBCHEM.COMPOUND:23725625"),
    ("Drug", "UMLS:C0001234"),
    ("ClinicalTrial", "CLINICALTRIALS:NCT02000622"),
    ("CellLine", "CVCL_0031"),
    ("AnimalModel", "MGI:1857198"),
]

INVALID_EXAMPLES = [
    ("Disease", "OMIM:604370"),
    ("Disease", "DOID:1612"),
    ("Disease", "MESH:D001943"),
    ("Drug", "DRUGBANK:DB09074"),
    ("Drug", "CHEMBL.COMPOUND:CHEMBL521686"),
    ("Drug", "RXNORM:1597582"),
    ("CellLine", "CELLOSAURUS:CVCL_0031"),
    ("CellLine", "CLO:0000001"),
    ("CellLine", "EFO:0002791"),
    ("Protein", "HGNC:1100"),
    ("Phenotype", "MONDO:0007254"),
    ("Gene", "ENSEMBL:ENSG00000012048"),
    ("Pathway", "KEGG:hsa04010"),
    ("Mutation", "rs12345"),
    ("ClinicalTrial", "NCT02000622"),
    ("AnimalModel", "NCBITaxon:10090"),
    # Case-sensitivity checks
    ("Drug", "chebi:83766"),
    ("Disease", "mondo:0007254"),
    ("Gene", "ncbigene:672"),
    ("Protein", "uniprotkb:P38398"),
    ("CellLine", "cvcl_0031"),
    ("Phenotype", "fbcv:0000358"),
    ("Phenotype", "wbphenotype:0000535"),
    ("Phenotype", "apo:0000106"),
    ("Phenotype", "fypo:0000013"),
    # Bare prefixes without local identifier
    ("Drug", "CHEBI:"),
    ("CellLine", "CVCL_"),
    ("Mutation", "NC_"),
]


def make_claim(nodes=None, status="accepted"):
    c = copy.deepcopy(BASE)
    c["status"] = status
    if nodes is not None:
        c["related_nodes"] = nodes
    return c


# ============================================================================ spec contract
def test_node_schemas_declares_ordered_allowed_id_prefixes_for_all_entity_labels():
    for label, prefixes in EXPECTED_PREFIXES.items():
        assert NODE_SCHEMAS[label]["allowed_id_prefixes"] == prefixes, label
    for label in UNRESTRICTED_LABELS:
        assert "allowed_id_prefixes" not in NODE_SCHEMAS[label], label
    assert set(NODE_SCHEMAS) == set(EXPECTED_PREFIXES) | UNRESTRICTED_LABELS


def test_every_declared_prefix_is_covered_by_valid_examples():
    covered = set()
    for label, ident in VALID_EXAMPLES:
        for prefix in EXPECTED_PREFIXES[label]:
            if ident.startswith(prefix):
                covered.add((label, prefix))
    expected_pairs = {(label, p) for label, ps in EXPECTED_PREFIXES.items() for p in ps}
    assert covered == expected_pairs


# ============================================================================ valid prefixes
@pytest.mark.parametrize("label, identifier", VALID_EXAMPLES)
def test_primary_and_fallback_prefixes_pass(label, identifier):
    c = make_claim(nodes=[{"label": label, "identifier": identifier, "edge_type": "HAS_OBJECT"}])
    assert cv.validate_related_nodes_prefixes(c, NODE_SCHEMAS) == []


def test_empty_missing_and_unrestricted_labels_pass():
    assert cv.validate_related_nodes_prefixes(make_claim(nodes=[]), NODE_SCHEMAS) == []
    assert cv.validate_related_nodes_prefixes({**make_claim(), "related_nodes": None}, NODE_SCHEMAS) == []
    assert cv.validate_related_nodes_prefixes(
        make_claim(nodes=[{"label": "Dataset", "identifier": "syn1234567"}]),
        NODE_SCHEMAS,
    ) == []


# ============================================================================ rejected prefixes
@pytest.mark.parametrize("label, identifier", INVALID_EXAMPLES)
def test_non_canonical_and_wrong_case_prefixes_fail_with_actionable_error(label, identifier):
    c = make_claim(nodes=[{"label": label, "identifier": identifier, "edge_type": "HAS_OBJECT"}])
    msgs = cv.validate_related_nodes_prefixes(c, NODE_SCHEMAS)
    assert len(msgs) == 1
    msg = msgs[0]
    assert msg.startswith("Contract: related_nodes:")
    assert label in msg
    assert identifier in msg
    assert ", ".join(EXPECTED_PREFIXES[label]) in msg


@pytest.mark.parametrize("status", ["accepted", "pending", "rejected"])
def test_prefix_policy_applies_to_every_claim_status(status):
    c = make_claim(nodes=[{"label": "Disease", "identifier": "OMIM:604370"}], status=status)
    msgs = cv.validate_related_nodes_prefixes(c, NODE_SCHEMAS)
    assert len(msgs) == 1 and "OMIM:604370" in msgs[0]


# ============================================================================ end-to-end validate_file
def test_validate_file_rejects_bad_prefix_with_five_arg_signature(tmp_path):
    c = make_claim(
        nodes=BASE["related_nodes"] + [{"label": "Disease", "identifier": "OMIM:604370", "edge_type": "HAS_OBJECT"}]
    )
    p = tmp_path / "bad_prefix.json"
    p.write_text(json.dumps(c))
    ok, msgs = cv.validate_file(p, SCHEMA, CONTRACT, RUBRIC, EDGES)
    assert not ok
    assert any("Disease" in m and "OMIM:604370" in m and "MONDO:, UMLS:" in m for m in msgs)


def test_validate_file_accepts_valid_fixture_with_five_arg_signature(tmp_path):
    p = tmp_path / "good.json"
    p.write_text(json.dumps(BASE))
    ok, msgs = cv.validate_file(p, SCHEMA, CONTRACT, RUBRIC, EDGES)
    assert ok, msgs


# ============================================================================ single source of truth
def test_node_schemas_is_single_source_of_truth_in_memory():
    c = make_claim(nodes=[{"label": "Disease", "identifier": "OMIM:604370"}])
    assert cv.validate_related_nodes_prefixes(c, NODE_SCHEMAS)

    custom = copy.deepcopy(NODE_SCHEMAS)
    custom["Disease"]["allowed_id_prefixes"] = ["OMIM:"]
    assert cv.validate_related_nodes_prefixes(c, custom) == []

    # Tightening removes previously accepted prefixes immediately
    strict = copy.deepcopy(NODE_SCHEMAS)
    strict["Disease"]["allowed_id_prefixes"] = ["MONDO:"]
    umls_claim = make_claim(nodes=[{"label": "Disease", "identifier": "UMLS:C0006142"}])
    assert cv.validate_related_nodes_prefixes(umls_claim, NODE_SCHEMAS) == []
    assert len(cv.validate_related_nodes_prefixes(umls_claim, strict)) == 1


def test_validate_file_reads_monkeypatched_node_schemas_yaml(monkeypatch, tmp_path):
    custom_doc = {"version": "2.1", "node_schemas": copy.deepcopy(NODE_SCHEMAS)}
    custom_doc["node_schemas"]["Gene"]["allowed_id_prefixes"] = ["CUSTOMGENE:"]
    spec_path = tmp_path / "node_schemas.yaml"
    spec_path.write_text(yaml.safe_dump(custom_doc))
    monkeypatch.setattr(cv, "NODE_SCHEMAS_PATH", spec_path)

    p = tmp_path / "claim.json"
    p.write_text(json.dumps(BASE))  # BASE has Gene NCBIGene:672
    ok, msgs = cv.validate_file(p, SCHEMA, CONTRACT, RUBRIC, EDGES)
    assert not ok
    assert any("NCBIGene:672" in m and "CUSTOMGENE:" in m for m in msgs)


@pytest.mark.parametrize(
    "bad_prefixes",
    [[], "MONDO:", [123], [""], ["MONDO: "], None],
)
def test_malformed_allowed_id_prefixes_raises_spec_error(bad_prefixes):
    broken = copy.deepcopy(NODE_SCHEMAS)
    broken["Disease"]["allowed_id_prefixes"] = bad_prefixes
    with pytest.raises(cv.SpecError):
        cv.validate_related_nodes_prefixes(make_claim(), broken)


def test_main_exits_2_when_node_schemas_is_malformed(monkeypatch, tmp_path, capsys):
    broken = tmp_path / "node_schemas.yaml"
    broken.write_text(yaml.safe_dump({"node_schemas": {"Disease": {"allowed_id_prefixes": []}}}))
    monkeypatch.setattr(cv, "NODE_SCHEMAS_PATH", broken)
    assert cv.main() == 2
    assert "allowed_id_prefixes" in capsys.readouterr().err


# ============================================================================ corpus & fixtures
def test_all_fixtures_pass_prefix_policy():
    failures = {}
    for f in sorted(FIXTURES.glob("*.json")):
        c = json.loads(f.read_text())
        errs = cv.validate_related_nodes_prefixes(c, NODE_SCHEMAS)
        if errs:
            failures[f.name] = errs
    assert failures == {}, failures


def test_entire_claim_corpus_passes_prefix_policy():
    failures = {}
    # A new repository has no claims yet: an empty corpus passes.
    for f in corpus_files():
        c = json.loads(f.read_text())
        errs = cv.validate_related_nodes_prefixes(c, NODE_SCHEMAS)
        if errs:
            failures[str(f.relative_to(REPO))] = errs
    assert failures == {}, failures
