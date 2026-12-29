"""Tests for source_tier and cited_pmids.

Run:  uv run --extra dev pytest scientific-governance -q
All offline. The PubMed check is exercised through an injected `fetch`; one extra test talks to
the real NCBI only when KHEPRI_LIVE_TESTS=1 is set, and skips itself when the network is unavailable.
"""
import copy
import json
import os
from pathlib import Path

import pytest

import check_cited_pmids as ccp
import claim_validator as cv  # pytest puts this directory on sys.path
from harness_fixtures import CURATOR, EXTRACTOR, REPO, load_fixture, pending_from_accepted, seed_corpus

SCHEMA, CONTRACT, RUBRIC, EDGES = cv.load_specs()
ACCEPTED = load_fixture("accepted_encodes.json")
# A grounded pending claim built from the accepted fixture, not read from claims/pending/: claims in that
# folder move to accepted/rejected, which must not break these tests.
PENDING = pending_from_accepted(ACCEPTED)
PMIDS = ["PMID:28578601", "PMID:123456", "PMID:12345678"]
BARE = [p.split(":")[1] for p in PMIDS]      # what PubMed is asked for


def run(claim, tmp_path, contract=None):
    p = tmp_path / "claim.json"
    p.write_text(json.dumps(claim))
    return cv.validate_file(p, SCHEMA, contract or CONTRACT, RUBRIC, EDGES)


def secondary(base=PENDING, pmids=None, strength=2, etype="ECO:0000033", **kw):
    c = copy.deepcopy(base)
    c.update({"source_tier": "secondary", "cited_pmids": PMIDS[:1] if pmids is None else pmids,
              "evidence_strength": strength, "evidence_type": etype, "claim_type": "phenotype_association"})
    c.update(kw)
    return c


def errors(msgs):
    return [m for m in msgs if not m.startswith("WARN:")]


def warns(msgs):
    return [m for m in msgs if m.startswith("WARN:")]


# ============================================================================ existing claims
def test_a_claim_without_source_tier_is_primary_and_validates(tmp_path):
    assert "source_tier" not in PENDING and "cited_pmids" not in PENDING
    ok, msgs = run(PENDING, tmp_path)
    assert ok, msgs


@pytest.mark.parametrize("extra", [{"source_tier": "primary"}, {"source_tier": "primary", "cited_pmids": []},
                                   {"cited_pmids": []}])
def test_primary_forms_are_valid(tmp_path, extra):
    ok, msgs = run({**PENDING, **extra}, tmp_path)
    assert ok, msgs


def corpus_problems(claims_dir):
    """(files checked, [problems]) over every claim file under claims_dir/*/: an accepted secondary-tier
    claim (never allowed), and any file the validator fails."""
    problems, files = [], sorted(Path(claims_dir).glob("*/*.json"))
    for f in files:
        claim = json.loads(f.read_text())
        if claim.get("source_tier", "primary") != "primary" and claim.get("status") == "accepted":
            problems.append(f"{f.name}: source_tier {claim['source_tier']!r}")
        ok, msgs = cv.validate_file(f, SCHEMA, CONTRACT, RUBRIC, EDGES)
        if not ok:
            problems.append(f"{f.name}: {errors(msgs)}")
    return len(files), problems


def test_the_corpus_has_no_accepted_secondary_claims_and_still_has_zero_failures():
    # No fixed folder counts: claims move between pending, accepted and rejected.
    n, problems = corpus_problems(REPO / "claims")     # a new repository has no claims yet: n may be 0
    assert problems == []


def test_the_corpus_check_does_fail_on_a_secondary_claim_or_a_broken_claim(tmp_path):
    for name in ("pending", "accepted", "rejected"):
        (tmp_path / name).mkdir()
    (tmp_path / "pending" / "ok.json").write_text(json.dumps(PENDING))
    assert corpus_problems(tmp_path) == (1, [])
    (tmp_path / "pending" / "sec.json").write_text(json.dumps({**secondary(), "status": "accepted"}))
    (tmp_path / "rejected" / "bad.json").write_text(json.dumps({**PENDING, "evidence_strength": 9}))
    n, problems = corpus_problems(tmp_path)
    assert n == 3 and len(problems) == 3
    assert any(p.startswith("sec.json: source_tier") for p in problems)
    assert any(p.startswith("bad.json:") for p in problems)


# ================================================================================== schema
def test_the_schema_declares_both_fields_as_optional():
    props = SCHEMA["properties"]
    assert props["source_tier"]["enum"] == ["primary", "secondary"]
    assert props["cited_pmids"]["type"] == "array" and props["cited_pmids"]["items"]["type"] == "string"
    assert not {"source_tier", "cited_pmids"} & set(SCHEMA["required"])


@pytest.mark.parametrize("bad", ["Secondary", "tertiary", "", None, True, 2, ["secondary"]])
def test_an_invalid_source_tier_is_a_schema_error(tmp_path, bad):
    ok, msgs = run({**PENDING, "source_tier": bad}, tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs), msgs


@pytest.mark.parametrize("bad", ["12345", "123456789", "123456", "PMID:12345", "PMID:123456789", "PMID:12345a", " PMID:123456", "pmid:123456", "", 123456, None, ["1"]])
def test_a_bad_cited_pmids_entry_is_a_schema_error(tmp_path, bad):
    ok, msgs = run(secondary(pmids=[bad]), tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs), (bad, msgs)


def test_a_trailing_newline_is_not_a_pmid_even_though_regex_dollar_would_allow_it(tmp_path):
    """Python's jsonschema applies `pattern` with re.search, where `$` also matches before a final
    newline, so the schema alone lets "123456\\n" through. The validator uses fullmatch."""
    ok, msgs = run(secondary(pmids=["PMID:123456\n"]), tmp_path)
    assert not ok and any("is not PMID: plus 6-8 digits" in m for m in errors(msgs)), msgs


def test_the_pubmed_check_also_rejects_a_trailing_newline(tmp_path):
    cited, problems = ccp.collect(write_claims(tmp_path, pending={"a": {"cited_pmids": ["PMID:123456\n"]}}))
    assert cited == {} and len(problems) == 1


def test_cited_pmids_must_be_a_list_not_a_string(tmp_path):
    ok, msgs = run(secondary(pmids="PMID:28578601"), tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs)


@pytest.mark.parametrize("pmid", ["PMID:123456", "PMID:1234567", "PMID:12345678"])
def test_six_to_eight_digits_are_accepted(tmp_path, pmid):
    ok, msgs = run(secondary(pmids=[pmid]), tmp_path)
    assert ok, msgs


# ============================================================================ validator rules
def test_a_well_formed_secondary_claim_passes(tmp_path):
    ok, msgs = run(secondary(), tmp_path)
    assert ok and not [m for m in msgs if "source_tier" in m], msgs


@pytest.mark.parametrize("pmids", [[], None])
def test_secondary_without_cited_pmids_fails(tmp_path, pmids):
    c = secondary(pmids=[])
    if pmids is None:
        c.pop("cited_pmids")
    ok, msgs = run(c, tmp_path)
    assert not ok and any("requires a non-empty cited_pmids" in m for m in errors(msgs)), msgs


@pytest.mark.parametrize("tier", [None, "primary"])
def test_primary_or_absent_with_cited_pmids_fails(tmp_path, tier):
    c = copy.deepcopy(PENDING)
    c["cited_pmids"] = PMIDS[:1]
    if tier:
        c["source_tier"] = tier
    ok, msgs = run(c, tmp_path)
    assert not ok and any("only allowed when source_tier is secondary" in m for m in errors(msgs)), msgs


def test_the_validator_function_itself_rejects_a_malformed_pmid_even_if_the_schema_were_loosened():
    c = secondary(pmids=["12345", "PMID1234567", PMIDS[0]])
    msgs = cv.validate_source_tier(c, CONTRACT)
    assert [m for m in msgs if "is not PMID: plus 6-8 digits" in m] and len(errors(msgs)) == 2


def test_a_secondary_claim_cannot_have_status_accepted(tmp_path):
    c = secondary(base=ACCEPTED, claim_type="phenotype_association")
    ok, msgs = run(c, tmp_path)
    assert not ok and any("cannot be accepted" in m for m in errors(msgs)), msgs
    assert not [m for m in cv.validate_source_tier(secondary(), CONTRACT) if "cannot be accepted" in m]


# --- strength cap FAIL; the evidence_type rule is the two-way ECO rule below ----------------------
@pytest.mark.parametrize("strength, fails", [(1, False), (2, False), (3, True), (5, True)])
def test_secondary_strength_above_the_cap_fails(tmp_path, strength, fails):
    ok, msgs = run(secondary(strength=strength), tmp_path)
    assert ok is (not fails), msgs
    assert bool([m for m in errors(msgs) if "capped at evidence_strength 2" in m]) is fails


@pytest.mark.parametrize("strength, fails", [(3.0, True), (5.0, True), (2.0, False), (1.0, False)])
def test_the_cap_applies_to_integer_valued_floats_too(tmp_path, strength, fails):
    """The schema accepts 3.0 as an integer, so the cap must not be skipped for floats."""
    c = secondary(strength=strength)
    assert not [m for m in cv.validate_source_tier(c, CONTRACT) if "Schema" in m]
    ok, msgs = run(c, tmp_path)
    assert ok is (not fails), msgs
    assert bool([m for m in errors(msgs) if "capped at evidence_strength 2" in m]) is fails


def test_the_cap_comparison_ignores_a_boolean_and_a_missing_strength():
    for bad in (True, None):
        assert not [m for m in cv.validate_source_tier(secondary(strength=bad), CONTRACT) if "capped" in m]


def test_the_cap_comes_from_the_contract_not_a_constant(tmp_path):
    contract = copy.deepcopy(CONTRACT)
    contract["source_tier"]["strength_cap"] = 3
    assert run(secondary(strength=3), tmp_path, contract)[0]
    contract["source_tier"]["strength_cap"] = 1
    assert not run(secondary(strength=2), tmp_path, contract)[0]


def test_a_primary_claim_is_never_capped_or_warned(tmp_path):
    ok, msgs = run({**PENDING, "evidence_strength": 5, "evidence_type": "ECO:0000181"}, tmp_path)
    assert not [m for m in msgs if "capped" in m or "ECO:0000033" in m], msgs


def test_a_contract_without_the_source_tier_block_is_a_spec_error_not_a_pass(tmp_path):
    contract = {k: v for k, v in CONTRACT.items() if k != "source_tier"}
    with pytest.raises(cv.SpecError):
        run(secondary(), tmp_path, contract)
    # the two-way ECO rule reads the block for every claim, primary included
    with pytest.raises(cv.SpecError):
        run(PENDING, tmp_path, contract)


def test_the_totals_line_is_still_last(capsys, monkeypatch, tmp_path):
    seed_corpus(cv, monkeypatch, tmp_path)
    assert cv.main() == 0
    assert capsys.readouterr().out.strip().splitlines()[-1].endswith("passed, 0 failed")


# ===================================================================== PubMed check (injected)
def write_claims(tmp_path, **by_folder):
    for folder, claims in by_folder.items():
        d = tmp_path / folder
        d.mkdir(exist_ok=True)
        for name, claim in claims.items():
            (d / f"{name}.json").write_text(json.dumps(claim))
    return tmp_path


def fake_pubmed(known, calls=None):
    def fetch(pmids):
        if calls is not None:
            calls.append(list(pmids))
        result = {"uids": [p for p in pmids]}
        for p in pmids:
            result[p] = {"uid": p, "title": "t"} if p in known else {"uid": p, "error": "cannot get document summary"}
        return {"result": result}
    return fetch


def test_no_cited_pmids_means_no_network_request(tmp_path, capsys):
    root = write_claims(tmp_path, pending={"a": {"claim_text": "x"}})
    calls = []
    assert ccp.main(["--claims-dir", str(root)], fetch=fake_pubmed(set(), calls)) == 0
    assert calls == [] and "no claim cites a PMID" in capsys.readouterr().out


def test_all_resolving_pmids_pass_in_one_request(tmp_path, capsys):
    root = write_claims(tmp_path, pending={"a": {"cited_pmids": PMIDS[:2]}, "b": {"cited_pmids": [PMIDS[0]]}})
    calls = []
    assert ccp.main(["--claims-dir", str(root)], fetch=fake_pubmed(set(BARE), calls)) == 0
    assert len(calls) == 1 and sorted(calls[0]) == sorted(BARE[:2])
    assert "OK, 2 distinct PMIDs resolve" in capsys.readouterr().out


def test_an_unresolvable_pmid_fails_and_names_the_claim_files(tmp_path, capsys):
    root = write_claims(tmp_path, pending={"a": {"cited_pmids": ["PMID:99999999", PMIDS[0]]}}, rejected={"R1": {"cited_pmids": ["PMID:99999999"]}})
    assert ccp.main(["--claims-dir", str(root)], fetch=fake_pubmed({BARE[0]})) == 1
    out = capsys.readouterr().out
    assert "FAIL  PMID 99999999 does not resolve in PubMed (cited by R1.json, a.json)" in out or \
           "(cited by a.json, R1.json)" in out
    assert BARE[0] not in out.split("cited_pmids check")[0]


def test_a_malformed_entry_fails_without_a_request(tmp_path, capsys):
    root = write_claims(tmp_path, pending={"a": {"cited_pmids": ["PMID:1", 5]}, "b": {"cited_pmids": "28578601"}})
    calls = []
    assert ccp.main(["--claims-dir", str(root)], fetch=fake_pubmed(set(), calls)) == 1
    out = capsys.readouterr().out
    assert calls == [] and out.count("FAIL") == 3 and "is not a list" in out


def test_batches_are_capped(tmp_path):
    many = [str(100000 + i) for i in range(250)]
    root = write_claims(tmp_path, pending={"a": {"cited_pmids": ["PMID:" + m for m in many]}})
    calls = []
    assert ccp.main(["--claims-dir", str(root)], fetch=fake_pubmed(set(many), calls)) == 0
    assert [len(c) for c in calls] == [100, 100, 50]


@pytest.mark.parametrize("answer", [{}, {"result": None}, {"error": "rate limit"}, [], {"result": {"uids": []}}])
def test_an_unusable_answer_is_cannot_run_or_unresolved_never_ok(tmp_path, capsys, answer):
    root = write_claims(tmp_path, pending={"a": {"cited_pmids": PMIDS[:1]}})
    rc = ccp.main(["--claims-dir", str(root)], fetch=lambda p: answer)
    assert rc in (1, 2) and "OK" not in capsys.readouterr().out


def test_a_network_failure_is_exit_2(tmp_path, capsys):
    root = write_claims(tmp_path, pending={"a": {"cited_pmids": PMIDS[:1]}})

    def boom(pmids):
        raise ccp.CannotRun("URLError: no network")
    assert ccp.main(["--claims-dir", str(root)], fetch=boom) == 2
    cap = capsys.readouterr()
    assert "URLError" in cap.err and cap.out.strip().endswith("could not run")


def test_a_missing_claims_dir_is_exit_2(tmp_path):
    assert ccp.main(["--claims-dir", str(tmp_path / "nope")], fetch=fake_pubmed(set())) == 2


def test_an_answer_for_a_different_uid_does_not_count_as_resolved(tmp_path):
    root = write_claims(tmp_path, pending={"a": {"cited_pmids": PMIDS[:1]}})
    def wrong(pmids):
        return {"result": {"uids": pmids, pmids[0]: {"uid": "1"}}}
    assert ccp.main(["--claims-dir", str(root)], fetch=wrong) == 1


def test_live_pubmed_knows_a_real_pmid_and_not_a_fake_one(tmp_path):
    if os.environ.get("KHEPRI_LIVE_TESTS") != "1":
        pytest.skip("network test: set KHEPRI_LIVE_TESTS=1 to run it")
    try:
        missing = ccp.unresolved(["28578601", "99999999"])
    except ccp.CannotRun as e:
        pytest.skip(f"NCBI unreachable: {e}")
    assert missing == ["99999999"]


# ======================================== the two-way ECO rule (DESIGN.md A6, claim_contract v3.0)
ALL_TYPES = sorted(CONTRACT["claim_types"])
SECONDARY_TYPE = "ECO:0000033"


def type_claim(claim_type, **kw):
    """A claim of `claim_type` that satisfies that type's other rules, so only evidence_type matters."""
    rules = CONTRACT["claim_types"][claim_type]
    base = {**PENDING, "claim_type": claim_type, "evidence_strength": max(rules.get("min_evidence_strength", 1), 1)}
    base.update(kw)
    return base


def evidence_type_errors(msgs):
    return [m for m in msgs if "not allowed for" in m]


def two_way_errors(msgs):
    return [m for m in msgs if "secondary" in m and ("must have evidence_type" in m or "only allowed on" in m)]


def test_the_contract_names_the_secondary_evidence_type_and_has_no_override():
    assert CONTRACT["source_tier"]["secondary_evidence_type"] == SECONDARY_TYPE
    assert "secondary_evidence_type_override" not in CONTRACT
    assert len(ALL_TYPES) == 7


@pytest.mark.parametrize("claim_type", ALL_TYPES)
def test_eco_0000033_is_allowed_for_every_claim_type(claim_type):
    assert SECONDARY_TYPE in CONTRACT["claim_types"][claim_type]["allowed_evidence_types"]


@pytest.mark.parametrize("claim_type", ALL_TYPES)
def test_a_secondary_claim_with_eco_0000033_passes_for_every_claim_type(tmp_path, claim_type):
    c = type_claim(claim_type, source_tier="secondary", cited_pmids=PMIDS[:1], evidence_type=SECONDARY_TYPE,
                   evidence_strength=2)
    msgs = cv.validate_claim_contract(c, CONTRACT) + cv.validate_source_tier(c, CONTRACT)
    assert evidence_type_errors(msgs) == [] and two_way_errors(msgs) == [], msgs


@pytest.mark.parametrize("other", ["ECO:0000180", "ECO:0000034", "ECO:0007672", "ECO:0000181"])
def test_a_secondary_claim_without_eco_0000033_fails(tmp_path, other):
    c = secondary(etype=other, claim_type="phenotype_association" if other != "ECO:0007672" else "molecular_function")
    msgs = cv.validate_source_tier(c, CONTRACT)
    assert len(two_way_errors(msgs)) == 1 and "must have evidence_type ECO:0000033" in two_way_errors(msgs)[0], msgs
    ok, full = run(c, tmp_path)
    assert not ok and two_way_errors(errors(full))


@pytest.mark.parametrize("extra", [{}, {"source_tier": "primary"}])
def test_eco_0000033_on_a_primary_or_absent_tier_claim_fails(tmp_path, extra):
    c = {**PENDING, "evidence_type": SECONDARY_TYPE, **extra}
    msgs = cv.validate_source_tier(c, CONTRACT)
    assert len(two_way_errors(msgs)) == 1 and "only allowed on a source_tier secondary claim" in two_way_errors(msgs)[0], msgs
    ok, full = run(c, tmp_path)
    assert not ok and two_way_errors(errors(full))


def test_a_secondary_claim_with_the_right_type_has_no_other_complaint(tmp_path):
    ok, msgs = run(secondary(), tmp_path)
    assert ok and two_way_errors(msgs) == [], msgs


def test_the_secondary_type_comes_from_the_contract_not_from_the_word_eco_0000033(tmp_path):
    contract = copy.deepcopy(CONTRACT)
    contract["source_tier"]["secondary_evidence_type"] = "ECO:0000034"
    assert two_way_errors(cv.validate_source_tier(secondary(etype="ECO:0000034"), contract)) == []
    assert two_way_errors(cv.validate_source_tier(secondary(etype=SECONDARY_TYPE), contract))


@pytest.mark.parametrize("bad", [None, "", 5])
def test_a_contract_without_a_usable_secondary_type_is_a_spec_error(bad):
    contract = copy.deepcopy(CONTRACT)
    if bad is None:
        del contract["source_tier"]["secondary_evidence_type"]
    else:
        contract["source_tier"]["secondary_evidence_type"] = bad
    with pytest.raises(cv.SpecError):
        cv.validate_source_tier(PENDING, contract)


def test_every_other_secondary_rule_still_applies(tmp_path):
    base = type_claim("drug_response", source_tier="secondary", cited_pmids=PMIDS[:1], evidence_type=SECONDARY_TYPE,
                      evidence_strength=2)
    assert run(base, tmp_path)[0]
    assert not run({**base, "cited_pmids": []}, tmp_path)[0]
    assert not run({**base, "evidence_strength": 3}, tmp_path)[0]
    assert not run({**base, "status": "accepted", "claim_id": "C9999", "pending_id": None,
                    "curation_history": [{"event": "extracted", "date": "2026-12-01", "agent": EXTRACTOR},
                                         {"event": "accepted", "date": "2026-12-02", "agent": CURATOR}]}, tmp_path)[0]
