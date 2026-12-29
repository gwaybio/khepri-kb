"""The claim structure of DESIGN.md Part A: history, dates, context, provenance, ECO evidence types.

Run:  uv run --extra dev pytest scientific-governance -q
Offline. Claims are built from fixtures/accepted_encodes.json, never from claims/.
"""
import copy
import json

import pytest

import claim_validator as cv  # pytest puts this directory on sys.path
from harness_fixtures import CURATOR, EXTRACTOR, GROUNDER, VERIFIER, load_fixture

SCHEMA, CONTRACT, RUBRIC, EDGES = cv.load_specs()
ACCEPTED = load_fixture("accepted_encodes.json")
PENDING = {**copy.deepcopy(ACCEPTED), "status": "pending", "claim_id": None, "pending_id": "035270cb",
           "curation_history": ACCEPTED["curation_history"][:1]}

ECO_LABELS = {"ECO:0000180": "clinical study evidence", "ECO:0000179": "animal model system study evidence",
              "ECO:0000178": "in vivo assay evidence", "ECO:0000181": "in vitro assay evidence",
              "ECO:0007672": "computational evidence", "ECO:0000044": "sequence similarity evidence",
              "ECO:0000034": "author statement without traceable support",
              "ECO:0000033": "author statement supported by traceable reference"}


def run(claim, tmp_path, contract=None, rubric=None):
    p = tmp_path / "claim.json"
    p.write_text(json.dumps(claim))
    return cv.validate_file(p, SCHEMA, contract or CONTRACT, rubric or RUBRIC, EDGES)


def errors(msgs):
    return [m for m in msgs if not m.startswith("WARN:")]


def with_history(base, *events):
    c = copy.deepcopy(base)
    c["curation_history"] = [dict(zip(("event", "date", "agent"), e[:3]), **(e[3] if len(e) > 3 else {})) for e in events]
    return c


# ============================================================================ the ECO list
def test_the_contract_lists_exactly_the_eight_eco_terms_with_their_exact_labels():
    assert CONTRACT["evidence_types"] == ECO_LABELS


def test_the_schema_enum_is_the_same_eight_ids():
    assert set(SCHEMA["properties"]["evidence_type"]["enum"]) == set(ECO_LABELS)
    assert SCHEMA["properties"]["evidence_type"]["type"] == "string"          # one value, not a list


@pytest.mark.parametrize("old", ["biochemical_proof", "rct", "cohort_study", "case_report", "computational",
                                 "preclinical_in_vivo", "preclinical_in_vitro", "systematic_review", "expert_opinion"])
def test_the_nine_old_words_are_gone(tmp_path, old):
    ok, msgs = run({**ACCEPTED, "evidence_type": old}, tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs)


def test_every_allowed_list_uses_only_listed_eco_terms_and_includes_0000033():
    for name, rules in CONTRACT["claim_types"].items():
        allowed = rules["allowed_evidence_types"]
        assert set(allowed) <= set(ECO_LABELS), name
        assert "ECO:0000033" in allowed, name
        assert len(allowed) == len(set(allowed)), name


def test_the_rubric_uses_only_listed_eco_terms():
    used = set()
    for level in RUBRIC["evidence_strength"].values():
        used |= set(level["allowed_evidence_types"])
    for rule in RUBRIC["consistency_rules"]:
        used |= set(rule["forbidden_evidence_types"])
    assert used <= set(ECO_LABELS)


def test_the_validator_rejects_an_evidence_type_missing_from_the_contract_block():
    contract = copy.deepcopy(CONTRACT)
    del contract["evidence_types"]["ECO:0000178"]
    msgs = cv.validate_claim_contract({**ACCEPTED, "evidence_type": "ECO:0000178", "claim_type": "pathway_interaction"}, contract)
    assert any("not one of the ECO terms" in m for m in msgs)
    contract2 = {k: v for k, v in CONTRACT.items() if k != "evidence_types"}
    with pytest.raises(cv.SpecError):
        cv.validate_claim_contract(ACCEPTED, contract2)


# ============================================================================ the rubric (a WARN)
def test_the_rubric_is_guidance_enforced_as_a_warn(tmp_path):
    assert RUBRIC["enforcement"] == "WARN"
    c = {**copy.deepcopy(ACCEPTED), "claim_type": "phenotype_association", "evidence_type": "ECO:0000034",
         "evidence_strength": 4}
    msgs = cv.validate_rubric(c, RUBRIC)
    assert msgs and all(m.startswith("WARN:") and "ECO:0000034" in m for m in msgs)
    ok, full = run(c, tmp_path)
    assert ok and any("Rubric" in m for m in full), full


def test_the_same_pairing_fails_when_the_rubric_is_promoted():
    rubric = copy.deepcopy(RUBRIC)
    rubric["enforcement"] = "FAIL"
    c = {**copy.deepcopy(ACCEPTED), "evidence_type": "ECO:0000034", "evidence_strength": 5}
    msgs = cv.validate_rubric(c, rubric)
    assert msgs and not any(m.startswith("WARN:") for m in msgs)


@pytest.mark.parametrize("bad", [None, "", "ERROR", "warn"])
def test_a_rubric_without_a_usable_enforcement_is_a_spec_error(bad):
    rubric = copy.deepcopy(RUBRIC)
    if bad is None:
        del rubric["enforcement"]
    else:
        rubric["enforcement"] = bad
    with pytest.raises(cv.SpecError):
        cv.validate_rubric(ACCEPTED, rubric)


@pytest.mark.parametrize("strength", [2, 3, 4, 5])
def test_eco_0000180_is_allowed_at_strengths_two_to_five(strength):
    assert cv.validate_rubric({**ACCEPTED, "evidence_type": "ECO:0000180", "evidence_strength": strength}, RUBRIC) == []


def test_eco_0000180_at_strength_one_and_eco_0000181_at_strength_four():
    assert cv.validate_rubric({**ACCEPTED, "evidence_type": "ECO:0000180", "evidence_strength": 1}, RUBRIC)
    assert cv.validate_rubric({**ACCEPTED, "evidence_type": "ECO:0000181", "evidence_strength": 4}, RUBRIC) == []
    assert cv.validate_rubric({**ACCEPTED, "evidence_type": "ECO:0000181", "evidence_strength": 1}, RUBRIC)


# ============================================================================ the history
EXTRACT = ("extracted", "2026-11-17", EXTRACTOR)


def test_the_fixture_is_valid(tmp_path):
    ok, msgs = run(ACCEPTED, tmp_path)
    assert ok, msgs


@pytest.mark.parametrize("old", ["extracted_by", "extraction_date", "verified_by", "verification_date",
                                 "curated_by", "curation_date", "graph_representation"])
def test_the_retired_fields_are_schema_errors(tmp_path, old):
    ok, msgs = run({**ACCEPTED, old: EXTRACTOR if old.endswith("_by") else "2026-11-17"}, tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs)


@pytest.mark.parametrize("missing", ["curation_history", "source_date", "agent_type"])
def test_the_new_required_fields(tmp_path, missing):
    c = {k: v for k, v in ACCEPTED.items() if k != missing}
    ok, msgs = run(c, tmp_path)
    assert not ok and any(missing in m for m in msgs)


def test_knowledge_level_is_required_by_the_schema(tmp_path):
    assert "knowledge_level" in SCHEMA["required"]
    ok, msgs = run({k: v for k, v in ACCEPTED.items() if k != "knowledge_level"}, tmp_path)
    assert not ok and any("knowledge_level" in m for m in msgs)


def test_an_empty_history_is_a_schema_error(tmp_path):
    ok, msgs = run({**ACCEPTED, "curation_history": []}, tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs)


@pytest.mark.parametrize("event", ["refuted", "retracted", "reviewed", "", None])
def test_the_curation_vocabulary_is_closed(tmp_path, event):
    c = with_history(PENDING, ("extracted", "2026-11-17", EXTRACTOR), (event, "2026-11-18", CURATOR))
    ok, msgs = run(c, tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs)


@pytest.mark.parametrize("event", ["extracted", "grounded", "verified", "accepted", "rejected", "resurrected"])
def test_each_curation_event_is_in_the_vocabulary(event):
    props = SCHEMA["properties"]["curation_history"]["items"]["properties"]["event"]["enum"]
    assert event in props and set(props) == set(CONTRACT["curation_history"]["events"])


def test_the_first_event_must_be_extracted():
    c = with_history(PENDING, ("grounded", "2026-11-17", GROUNDER))
    assert any("first curation_history event must be 'extracted'" in m for m in cv.validate_curation_history(c, CONTRACT))


def test_dates_must_be_real_and_never_go_backwards():
    back = with_history(ACCEPTED, EXTRACT, ("accepted", "2026-11-16", CURATOR))
    assert any("dated before" in m for m in cv.validate_curation_history(back, CONTRACT))
    bad = with_history(ACCEPTED, EXTRACT, ("accepted", "2026-02-30", CURATOR))
    assert any("real YYYY-MM-DD" in m for m in cv.validate_dates(bad))
    same_day = with_history(ACCEPTED, EXTRACT, ("accepted", "2026-11-17", CURATOR))
    assert cv.validate_curation_history(same_day, CONTRACT) == []


STATUS_CASES = [("extracted", "pending", True), ("extracted", "accepted", False), ("extracted", "rejected", False),
                ("grounded", "pending", True), ("grounded", "under_verification", True), ("grounded", "accepted", False),
                ("verified", "verified", True), ("verified", "pending", False),
                ("accepted", "accepted", True), ("accepted", "pending", False),
                ("rejected", "rejected", True), ("rejected", "accepted", False),
                ("resurrected", "pending", True), ("resurrected", "rejected", False)]


@pytest.mark.parametrize("event, status, ok", STATUS_CASES)
def test_status_equals_the_result_of_the_latest_event(event, status, ok):
    extra = {"rejection_class": "structural"} if event == "rejected" else {"reason": "PMID:123456 reports it"} if event == "resurrected" else {}
    agent = {"grounded": GROUNDER, "verified": VERIFIER}.get(event, CURATOR)
    c = with_history(PENDING, EXTRACT, (event, "2026-11-18", agent, extra))
    c["status"] = status
    msgs = [m for m in cv.validate_curation_history(c, CONTRACT) if "does not follow" in m]
    assert (msgs == []) is ok, msgs


def test_only_the_latest_event_decides_the_status():
    c = with_history(ACCEPTED, EXTRACT, ("accepted", "2026-11-18", CURATOR))
    assert not [m for m in cv.validate_curation_history(c, CONTRACT)]
    again = with_history(PENDING, EXTRACT, ("grounded", "2026-11-18", GROUNDER), ("grounded", "2026-11-19", GROUNDER))
    assert cv.validate_curation_history(again, CONTRACT) == []          # grounded may repeat


def test_status_accepted_needs_an_accepted_event_by_rey_or_a_human():
    no_event = with_history(ACCEPTED, EXTRACT, ("verified", "2026-11-18", CURATOR))
    assert any("needs an 'accepted' event" in m for m in cv.validate_curation_history(no_event, CONTRACT))
    by_dirk = with_history(ACCEPTED, EXTRACT, ("accepted", "2026-11-18", EXTRACTOR))
    assert any("'accepted' event must be by" in m for m in cv.validate_curation_history(by_dirk, CONTRACT))
    by_human = with_history({**ACCEPTED, "agent_type": "manual_validation_of_automated_agent"}, EXTRACT, ("accepted", "2026-11-18", "human"))
    assert cv.validate_curation_history(by_human, CONTRACT) == []


def rejected_claim(*events):
    c = {**copy.deepcopy(PENDING), "status": "rejected", "claim_id": "R0099", "pending_id": None}
    c["curation_history"] = [dict(zip(("event", "date", "agent"), EXTRACT))] + list(events)
    return c


REJECTED_EVENT = {"event": "rejected", "date": "2026-11-18", "agent": CURATOR, "rejection_class": "structural",
                  "reason": "Extracted from a review, not the primary paper"}


def test_the_rejection_fields_live_on_the_rejected_event_only(tmp_path):
    for top in ("rejection_class", "rejection_reason"):
        assert top not in SCHEMA["properties"]
        ok, msgs = run({**rejected_claim(REJECTED_EVENT), top: "structural"}, tmp_path)
        assert not ok and any(m.startswith("Schema:") for m in msgs), top
    ok, msgs = run(rejected_claim(REJECTED_EVENT), tmp_path)
    assert ok, msgs


def test_a_rejected_status_reads_its_class_from_the_latest_rejected_event():
    assert cv.rejection_class(rejected_claim(REJECTED_EVENT)) == "structural"
    later = {**REJECTED_EVENT, "date": "2026-11-19", "rejection_class": "biological"}
    assert cv.rejection_class(rejected_claim(REJECTED_EVENT, later)) == "biological"
    assert cv.rejection_class(PENDING) is None
    assert cv.validate_claim_contract(rejected_claim(REJECTED_EVENT), CONTRACT) == []
    msgs = cv.validate_claim_contract(rejected_claim({**REJECTED_EVENT, "rejection_class": None}), CONTRACT)
    assert any("requires rejection_class" in m for m in msgs)


def test_the_schema_requires_rejection_class_on_a_rejected_event(tmp_path):
    ok, msgs = run(rejected_claim({"event": "rejected", "date": "2026-11-18", "agent": CURATOR}), tmp_path)
    assert not ok and any(m.startswith("Schema:") and "rejection_class" in m for m in msgs)
    ok, msgs = run(rejected_claim({**REJECTED_EVENT, "rejection_class": "unclear"}), tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs)


def test_a_rejection_class_on_another_event_fails():
    c = with_history(PENDING, EXTRACT, ("grounded", "2026-11-18", GROUNDER, {"rejection_class": "structural"}))
    assert any("belongs on a 'rejected' event" in m for m in cv.validate_curation_history(c, CONTRACT))


def test_a_resurrected_event_needs_a_reason():
    c = with_history(PENDING, EXTRACT, ("resurrected", "2026-11-18", CURATOR))
    assert any("'resurrected' event needs a reason" in m for m in cv.validate_curation_history(c, CONTRACT))
    c = with_history(PENDING, EXTRACT, ("resurrected", "2026-11-18", CURATOR, {"reason": "PMID:34567890 reports the missing control"}))
    assert cv.validate_curation_history(c, CONTRACT) == []


@pytest.mark.parametrize("bad", [None, {}, {"events": []}, "x"])
def test_a_contract_without_a_usable_history_block_is_a_spec_error(bad):
    contract = {k: v for k, v in CONTRACT.items() if k != "curation_history"}
    if bad is not None:
        contract["curation_history"] = bad
    with pytest.raises(cv.SpecError):
        cv.validate_curation_history(ACCEPTED, contract)


def test_literature_history_is_pmid_and_date_only(tmp_path):
    entry = {"event": "reinforced_by", "pmid": "PMID:34567890", "date": "2024-05-01"}
    ok, msgs = run({**ACCEPTED, "literature_history": [entry]}, tmp_path)
    assert ok, msgs
    for bad in ({**entry, "event": "retracted"}, {**entry, "event": "refuted"}, {**entry, "pmid": "34567890"},
                {**entry, "claim_id": "C0001"}, {"event": "contradicted_by", "pmid": "PMID:1"}):
        ok, msgs = run({**ACCEPTED, "literature_history": [bad]}, tmp_path)
        assert not ok and any(m.startswith("Schema:") for m in msgs), bad


def test_literature_history_does_not_move_the_status(tmp_path):
    entry = {"event": "contradicted_by", "pmid": "PMID:34567890", "date": "2024-05-01"}
    ok, msgs = run({**ACCEPTED, "literature_history": [entry]}, tmp_path)
    assert ok and ACCEPTED["status"] == "accepted"


def test_refuted_is_no_longer_a_status(tmp_path):
    ok, msgs = run({**ACCEPTED, "status": "refuted"}, tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs)
    assert SCHEMA["properties"]["status"]["enum"] == ["pending", "under_verification", "verified", "accepted", "rejected"]


# ============================================================================ agent_type
@pytest.mark.parametrize("history, expected", [
    ([EXTRACT, ("accepted", "2026-11-18", CURATOR)], "text_mining_agent"),
    ([EXTRACT, ("verified", "2026-11-18", VERIFIER), ("accepted", "2026-11-19", CURATOR)], "text_mining_agent"),
    ([EXTRACT, ("verified", "2026-11-18", "human"), ("accepted", "2026-11-19", CURATOR)], "manual_validation_of_automated_agent"),
    ([EXTRACT, ("accepted", "2026-11-18", "human")], "manual_validation_of_automated_agent"),
    ([("extracted", "2026-11-17", "human"), ("accepted", "2026-11-18", CURATOR)], "manual_agent"),
    ([("extracted", "2026-11-17", "human"), ("accepted", "2026-11-18", "human")], "manual_agent"),
])
def test_agent_type_follows_the_history(history, expected):
    c = with_history(ACCEPTED, *history)
    assert cv.expected_agent_type(c, CONTRACT) == expected


def test_a_stored_agent_type_that_disagrees_with_the_history_fails():
    human = with_history(ACCEPTED, EXTRACT, ("accepted", "2026-11-18", "human"))
    assert any("does not match curation_history" in m for m in cv.validate_agent_type(human, CONTRACT))
    assert cv.validate_agent_type({**human, "agent_type": "manual_validation_of_automated_agent"}, CONTRACT) == []
    assert cv.validate_agent_type(ACCEPTED, CONTRACT) == []


def test_the_schema_lists_only_the_three_values_we_use(tmp_path):
    assert SCHEMA["properties"]["agent_type"]["enum"] == ["text_mining_agent", "manual_validation_of_automated_agent", "manual_agent"]
    ok, msgs = run({**ACCEPTED, "agent_type": "computational_model"}, tmp_path)
    assert not ok


@pytest.mark.parametrize("bad", [None, {}, {"default": "text_mining_agent"}])
def test_a_contract_without_the_agent_type_block_is_a_spec_error(bad):
    contract = {k: v for k, v in CONTRACT.items() if k != "agent_type"}
    if bad is not None:
        contract["agent_type"] = bad
    with pytest.raises(cv.SpecError):
        cv.validate_agent_type(ACCEPTED, contract)


# ============================================================================ knowledge_level
def test_the_schema_lists_the_five_values(tmp_path):
    assert SCHEMA["properties"]["knowledge_level"]["enum"] == [
        "observation", "statistical_association", "knowledge_assertion", "prediction", "not_provided"]
    for bad in ("text_co_occurrence", "logical_entailment", "Observation", ""):
        ok, msgs = run({**ACCEPTED, "knowledge_level": bad}, tmp_path)
        assert not ok and any(m.startswith("Schema:") for m in msgs), bad


def test_there_is_no_default_by_evidence_type_and_no_cutoff_any_more():
    assert not hasattr(cv, "default_knowledge_level") and not hasattr(cv, "validate_knowledge_level")
    assert "knowledge_level" not in CONTRACT


# ============================================================================ identifiers and dates
@pytest.mark.parametrize("field, good, bad", [
    ("source_pmid", "PMID:2116237", ["2116237", "pmid:2116237", "PMID:", "PMID: 2116237", "PMID:21a"]),
    ("source_doi", "DOI:10.1016/0092-8674(90)90024-9", ["10.1016/0092-8674(90)90024-9", "doi:10.1016/x", "DOI:11.1/x", "DOI:10.1016/a b"]),
    ("source_date", "1994-10-07", ["1994", "1994-10-7", "07/10/1994", " 1994-10-07", "1994-10-07T00:00"]),
])
def test_identifier_and_date_forms(tmp_path, field, good, bad):
    ok, msgs = run({**ACCEPTED, field: good}, tmp_path)
    assert ok, msgs
    for value in bad:
        ok, msgs = run({**ACCEPTED, field: value}, tmp_path)
        assert not ok and any(m.startswith("Schema:") for m in msgs), (field, value)


def test_supporting_dois_take_either_prefixed_form(tmp_path):
    ok, msgs = run({**ACCEPTED, "supporting_dois": ["PMID:123456", "DOI:10.1/x"]}, tmp_path)
    assert ok, msgs
    ok, msgs = run({**ACCEPTED, "supporting_dois": ["10.1/x"]}, tmp_path)
    assert not ok


def test_a_source_is_still_required(tmp_path):
    c = {k: v for k, v in ACCEPTED.items() if k not in ("source_pmid", "source_doi")}
    ok, msgs = run(c, tmp_path)
    assert not ok


# ============================================================================ context (A5)
CONTEXT_GOOD = {"organism": "mouse", "organism_id": "NCBITaxon:10090", "cell_line": "MCF-7", "cell_line_id": "CVCL_0031",
                "cell_type": "mammary epithelial cell", "cell_type_id": "CL:0002327", "tissue": "breast", "tissue_id": "UBERON:0000310",
                "genotype": "Nr5a1 tm1Enl", "genotype_id": "MGI:1857712", "construct": "BRCA1 BRCT fragment",
                "assay": "homologous recombination reporter assay", "assay_id": "OBI:0000070"}


def test_every_context_field_validates_with_its_identifier(tmp_path):
    ok, msgs = run({**ACCEPTED, **CONTEXT_GOOD}, tmp_path)
    assert ok, msgs


@pytest.mark.parametrize("field, bad", [
    ("organism_id", "9606"), ("organism_id", "NCBITaxon:human"), ("cell_line_id", "8916"), ("cell_line_id", "CVCL:8916"),
    ("cell_type_id", "UBERON:0002327"), ("cell_type_id", "CL:"), ("tissue_id", "CL:0000310"), ("tissue_id", "UBERON:breast"),
    ("genotype_id", "1861437"), ("assay_id", "EFO:0000001"), ("organism", 9606), ("construct", ["a", "b"])])
def test_a_malformed_context_value_is_a_schema_error(tmp_path, field, bad):
    ok, msgs = run({**ACCEPTED, **CONTEXT_GOOD, field: bad}, tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs)


@pytest.mark.parametrize("text, ident", [("organism", "organism_id"), ("cell_line", "cell_line_id"),
                                          ("cell_type", "cell_type_id"), ("tissue", "tissue_id"),
                                          ("genotype", "genotype_id"), ("assay", "assay_id")])
def test_an_identifier_needs_its_text(text, ident):
    c = {**copy.deepcopy(ACCEPTED), **CONTEXT_GOOD}
    c[text] = None
    msgs = cv.validate_context(c, CONTRACT)
    assert len(msgs) == 1 and ident in msgs[0]
    del c[text]
    assert len(cv.validate_context(c, CONTRACT)) == 1
    assert cv.validate_context({**c, ident: None}, CONTRACT) == []


def test_text_without_an_identifier_is_fine():
    assert cv.validate_context({**ACCEPTED, "organism": "yeast", "cell_line": "HeLa", "construct": "c.4110del"}, CONTRACT) == []


@pytest.mark.parametrize("value", ["in_vitro", "in vitro", "In Vitro", "in-vitro", " IN_VITRO "])
def test_in_vitro_is_not_an_organism(value):
    msgs = cv.validate_context({**ACCEPTED, "organism": value}, CONTRACT)
    assert len(msgs) == 1 and "not an organism" in msgs[0]


def test_a_real_organism_with_vitro_in_the_text_is_fine():
    assert cv.validate_context({**ACCEPTED, "organism": "human (primary cells cultured in vitro)"}, CONTRACT) == []


VARIANT = {"text": "c.68_69del", "reference_sequence": "not stated"}
NORMALIZED = {**VARIANT, "genomic_hgvs": "NC_000017.11:g.43124030_43124031del",
              "mane_c_hgvs": "NM_007294.4:c.68_69del", "mane_p_hgvs": "NP_009225.1:p.Glu23fs",
              "tool": "VariantValidator", "tool_version": "3.0.1", "normalized_date": "2026-12-06"}


def test_a_variant_as_written_validates(tmp_path):
    ok, msgs = run({**ACCEPTED, "variant": VARIANT}, tmp_path)
    assert ok, msgs
    ok, msgs = run({**ACCEPTED, "variant": NORMALIZED}, tmp_path)
    assert ok, msgs


@pytest.mark.parametrize("bad", [
    {"text": "c.1del"}, {"reference_sequence": "NM_007294.4"}, {**VARIANT, "extra": 1},
    # khepri's schema accepts any versioned RefSeq accession (no disease-gene transcript is pinned),
    # so the malformed forms are an unversioned accession, a missing accession and the wrong molecule type.
    {**VARIANT, "genomic_hgvs": "NC_000017:g.1del"}, {**VARIANT, "genomic_hgvs": "g.1del"},
    {**VARIANT, "genomic_hgvs": "NM_007294.4:c.1del"},
    {**VARIANT, "mane_c_hgvs": "NM_007294.4:p.1del"}, {**VARIANT, "mane_p_hgvs": "NP_009225:p.Met1del"},
    {**VARIANT, "text": ""}, {**VARIANT, "normalized_date": "06/12/2026"}])
def test_a_malformed_variant_is_a_schema_error(tmp_path, bad):
    ok, msgs = run({**ACCEPTED, "variant": bad}, tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs)


@pytest.mark.parametrize("drop", ["tool", "tool_version", "normalized_date"])
def test_a_normalized_variant_needs_its_tool_version_and_date(drop):
    v = {k: x for k, x in NORMALIZED.items() if k != drop}
    msgs = cv.validate_context({**ACCEPTED, "variant": v}, CONTRACT)
    assert len(msgs) == 1 and drop in msgs[0]
    assert cv.validate_context({**ACCEPTED, "variant": VARIANT}, CONTRACT) == []


def test_the_reference_sequence_is_never_filled_in():
    assert SCHEMA["properties"]["variant"]["required"] == ["text", "reference_sequence"]


@pytest.mark.parametrize("bad", [None, {}, {"context_pairs": {}}])
def test_a_contract_without_the_context_blocks_is_a_spec_error(bad):
    contract = {k: v for k, v in CONTRACT.items() if k not in ("context_pairs", "variant_normalization")}
    if bad:
        contract.update(bad)
    with pytest.raises(cv.SpecError):
        cv.validate_context(ACCEPTED, contract)


def test_in_vitro_is_not_in_the_old_organism_enum_any_more():
    assert "enum" not in SCHEMA["properties"]["organism"]


# ===================================================================== rubric at strength five
def test_strength_five_allows_the_clinical_and_experimental_types_because_it_depends_on_replication():
    assert RUBRIC["evidence_strength"][5]["allowed_evidence_types"] == ["ECO:0000180", "ECO:0000181", "ECO:0000179", "ECO:0000178"]
    for eco in ("ECO:0000180", "ECO:0000181", "ECO:0000179", "ECO:0000178"):
        assert cv.validate_rubric({**ACCEPTED, "evidence_type": eco, "evidence_strength": 5}, RUBRIC) == [], eco
    for eco in ("ECO:0000034", "ECO:0000033", "ECO:0007672", "ECO:0000044"):
        assert cv.validate_rubric({**ACCEPTED, "evidence_type": eco, "evidence_strength": 5}, RUBRIC), eco


# ===================================================================== calendar dates, source_year, null sources
@pytest.mark.parametrize("claim", [
    {"source_date": "2026-02-30"}, {"source_date": "2026-13-45"},
    {"curation_history": [{"event": "extracted", "date": "2026-02-30", "agent": EXTRACTOR}]},
    {"literature_history": [{"event": "reinforced_by", "pmid": "PMID:34567890", "date": "2026-04-31"}]}])
def test_every_date_must_be_a_real_calendar_date(claim, tmp_path):
    c = {**copy.deepcopy(ACCEPTED), **claim}
    assert len(cv.validate_dates(c)) == 1 and "real YYYY-MM-DD" in cv.validate_dates(c)[0]
    ok, msgs = run(c, tmp_path)
    assert not ok and any("real YYYY-MM-DD" in m for m in msgs)


def test_real_dates_pass_and_a_leap_day_is_real():
    assert cv.validate_dates({**ACCEPTED, "source_date": "2024-02-29"}) == []
    assert cv.validate_dates(ACCEPTED) == []


def test_source_year_must_equal_the_year_of_source_date(tmp_path):
    assert cv.validate_source_year(ACCEPTED) == []
    c = {**copy.deepcopy(ACCEPTED), "source_year": int(ACCEPTED["source_date"][:4]) + 1}
    assert len(cv.validate_source_year(c)) == 1
    ok, msgs = run(c, tmp_path)
    assert not ok and any("source_year" in m for m in msgs)


@pytest.mark.parametrize("year,date", [(1880, "1880-01-01"), (1882, "1882-01-01"), (1938, "1938-02-01")])
def test_historical_source_year_from_1880_onward_passes_validation(year, date, tmp_path):
    c = {**copy.deepcopy(ACCEPTED), "source_year": year, "source_date": date}
    assert cv.validate_json_schema(c, SCHEMA) == []
    ok, msgs = run(c, tmp_path)
    assert ok, msgs


def test_source_year_below_1880_fails_schema_validation(tmp_path):
    c = {**copy.deepcopy(ACCEPTED), "source_year": 1879, "source_date": "1879-01-01"}
    schema_errs = cv.validate_json_schema(c, SCHEMA)
    assert schema_errs and any("1879" in m or "source_year" in m for m in schema_errs)
    ok, msgs = run(c, tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs)


def test_a_claim_with_both_sources_null_fails_the_schema(tmp_path):
    ok, msgs = run({**copy.deepcopy(ACCEPTED), "source_pmid": None, "source_doi": None}, tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs)
    assert not run({k: v for k, v in ACCEPTED.items() if k not in ("source_pmid", "source_doi")}, tmp_path)[0]
    assert not run({**copy.deepcopy(ACCEPTED), "source_pmid": None}, tmp_path)[0]       # a null is not a source


# ===================================================================== sequential claim IDs (4+ digits)
@pytest.mark.parametrize("cid", ["C0001", "C9999", "C10000", "C1234567"])
def test_accepted_claim_id_allows_four_or_more_digits(cid, tmp_path):
    ok, msgs = run({**copy.deepcopy(ACCEPTED), "claim_id": cid}, tmp_path)
    assert ok, msgs


@pytest.mark.parametrize("rid", ["R0001", "R9999", "R10000", "R1234567"])
def test_rejected_claim_id_allows_four_or_more_digits(rid, tmp_path):
    c = {**rejected_claim(REJECTED_EVENT), "claim_id": rid}
    ok, msgs = run(c, tmp_path)
    assert ok, msgs


@pytest.mark.parametrize("rid", ["R0001", "R9999", "R10000", "R1234567"])
def test_resurrected_from_allows_four_or_more_digits(rid, tmp_path):
    c = {**copy.deepcopy(ACCEPTED), "claim_id": "C10000", "resurrected_from": rid}
    ok, msgs = run(c, tmp_path)
    assert ok, msgs


@pytest.mark.parametrize("bad_cid", ["C001", "C999", "R0001", "C10000\n", "C1000a"])
def test_accepted_claim_rejects_short_or_malformed_claim_id(bad_cid, tmp_path):
    ok, msgs = run({**copy.deepcopy(ACCEPTED), "claim_id": bad_cid}, tmp_path)
    assert not ok, (bad_cid, msgs)


@pytest.mark.parametrize("bad_rid", ["R001", "R123", "C001", "R10000\n", "R1000a"])
def test_rejected_claim_rejects_short_or_malformed_claim_id(bad_rid, tmp_path):
    c = {**rejected_claim(REJECTED_EVENT), "claim_id": bad_rid}
    ok, msgs = run(c, tmp_path)
    assert not ok, (bad_rid, msgs)


@pytest.mark.parametrize("bad_res", ["R001", "R123", "C10000", "R10000\n"])
def test_resurrected_from_rejects_short_or_malformed_id(bad_res, tmp_path):
    c = {**copy.deepcopy(ACCEPTED), "resurrected_from": bad_res}
    ok, msgs = run(c, tmp_path)
    assert not ok, (bad_res, msgs)
