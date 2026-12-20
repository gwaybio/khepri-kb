"""Tests for result_polarity, predicate_mapping formats, retired-predicate behaviour, bmt check.

Run:  uv run --extra dev pytest scientific-governance -q
Everything is offline. The `live_bmt` test downloads the pinned Biolink model, so it runs only when
KHEPRI_LIVE_TESTS=1 is set, and skips itself if the download is impossible.
"""
import copy
import json
import os

import pytest
import yaml

import check_biolink_mappings as cbm
import claim_validator as cv  # pytest puts this directory on sys.path
from harness_fixtures import REPO, corpus_files, load_fixture, pending_from_accepted, seed_corpus

SCHEMA, CONTRACT, RUBRIC, EDGES = cv.load_specs()


def run(claim, tmp_path, edges=None):
    p = tmp_path / "claim.json"
    p.write_text(json.dumps(claim))
    return cv.validate_file(p, SCHEMA, CONTRACT, RUBRIC, edges or EDGES)


def with_polarity(claim, value):
    c = copy.deepcopy(claim)
    c["semantic_triple"]["result_polarity"] = value
    return c


def errors_of(msgs):
    return [m for m in msgs if not m.startswith("WARN:")]


ACCEPTED = load_fixture("accepted_encodes.json")           # ENCODES, accepted
ACTIVATES = load_fixture("accepted_activates.json")          # ACTIVATES (object-form mapping), accepted
REJECTED = load_fixture("rejected_associated_with.json")           # ASSOCIATED_WITH, rejected
PENDING = pending_from_accepted(ACCEPTED)   # a grounded pending claim (built, not read from claims/pending/, which changes)


# ===================================================================== result_polarity
@pytest.mark.parametrize("value", ["positive", "negative"])
def test_both_polarities_validate(tmp_path, value):
    ok, msgs = run(with_polarity(ACCEPTED, value), tmp_path)
    assert ok, msgs


def test_absent_polarity_is_valid_and_means_positive(tmp_path):
    assert "result_polarity" not in ACCEPTED["semantic_triple"]
    ok, msgs = run(ACCEPTED, tmp_path)
    assert ok, msgs
    assert cv.claim_polarity(ACCEPTED) == "positive"
    assert cv.claim_polarity(with_polarity(ACCEPTED, "negative")) == "negative"
    assert cv.claim_polarity({"semantic_triple": None}) == "positive"      # ungrounded claim


def test_the_schema_declares_the_default_and_the_enum():
    prop = SCHEMA["properties"]["semantic_triple"]["properties"]["result_polarity"]
    assert prop["enum"] == ["positive", "negative"] and prop["default"] == "positive"
    assert "result_polarity" not in SCHEMA["properties"]["semantic_triple"]["required"]


@pytest.mark.parametrize("bad", ["Positive", "NEGATIVE", "maybe", "", None, True, 1, ["negative"]])
def test_invalid_polarity_is_rejected(tmp_path, bad):
    ok, msgs = run(with_polarity(ACCEPTED, bad), tmp_path)
    assert not ok and any(m.startswith("Schema:") for m in msgs), msgs


def test_polarity_on_an_ungrounded_claim_does_not_exist_to_check(tmp_path):
    c = copy.deepcopy(PENDING)
    c["semantic_triple"] = None
    ok, msgs = run(c, tmp_path)
    assert ok, msgs


def test_qualifiers_are_still_NOT_allowed_in_claim_json(tmp_path):
    """Qualifiers live in predicate_mapping; the graph builder writes them at graph time."""
    for key in cv.QUALIFIER_KEYS + ("biolink_predicate", "polarity"):
        c = copy.deepcopy(ACTIVATES)
        c["semantic_triple"][key] = "activity"
        ok, msgs = run(c, tmp_path)
        assert not ok and any("Additional properties" in m for m in msgs), (key, msgs)


def test_a_negative_claim_keeps_the_same_predicate(tmp_path):
    c = with_polarity(ACTIVATES, "negative")
    assert c["semantic_triple"]["predicate"] == "ACTIVATES"
    ok, msgs = run(c, tmp_path)
    assert ok, msgs


# ================================================================ predicate_mapping formats
def test_normalize_handles_string_and_object_entries():
    m = cv.normalize_predicate_mapping(EDGES)
    assert m["ENCODES"] == {"biolink_predicate": "biolink:has_gene_product"}
    assert m["TREATS"] == {"biolink_predicate": "biolink:treats"}
    assert m["ACTIVATES"] == {
        "biolink_predicate": "biolink:affects", "qualified_predicate": "biolink:causes",
        "object_aspect_qualifier": "activity", "object_direction_qualifier": "increased"}
    assert m["INHIBITS"]["object_direction_qualifier"] == "decreased"
    assert set(m) == set(EDGES["predicate_mapping"])


def edges_with(**entries):
    e = copy.deepcopy(EDGES)
    e["predicate_mapping"].update(entries)
    return e


@pytest.mark.parametrize("entry, needle", [
    (42, "string or an object"),
    (["biolink:treats"], "string or an object"),
    (None, "string or an object"),
    ({"qualified_predicate": "biolink:causes"}, "needs biolink_predicate"),
    ({"biolink_predicate": "biolink:affects", "object_aspect": "activity"}, "unknown key"),
    ({"biolink_predicate": "biolink:affects", "object_aspect_qualifier": ""}, "non-empty string"),
    ({"biolink_predicate": "biolink:affects", "object_direction_qualifier": 3}, "non-empty string"),
    ({"biolink_predicate": "affects"}, "biolink:snake_case"),
    ({"biolink_predicate": "biolink:Affects"}, "biolink:snake_case"),
    ({"biolink_predicate": "biolink:has gene product"}, "biolink:snake_case"),
    ({"biolink_predicate": "biolink:affects", "qualified_predicate": "causes"}, "biolink:snake_case"),
    ("has gene product", "biolink:snake_case"),
    ("", "non-empty"),
])
def test_malformed_mapping_entries_raise_a_clear_spec_error(entry, needle):
    with pytest.raises(cv.SpecError) as exc:
        cv.normalize_predicate_mapping(edges_with(BAD=entry))
    assert needle in str(exc.value) and "BAD" in str(exc.value)


@pytest.mark.parametrize("spec", [{}, {"predicate_mapping": {}}, {"predicate_mapping": None}, {"predicate_mapping": ["x"]}])
def test_missing_or_empty_mapping_is_a_spec_error(spec):
    with pytest.raises(cv.SpecError):
        cv.normalize_predicate_mapping(spec)


def test_a_claim_using_an_object_form_predicate_validates(tmp_path):
    ok, msgs = run(ACTIVATES, tmp_path)           # real spec: ACTIVATES is an object entry
    assert ok, msgs
    only_string = copy.deepcopy(EDGES)            # same predicate in string form: also fine
    only_string["predicate_mapping"]["ACTIVATES"] = "biolink:affects"
    assert run(ACTIVATES, tmp_path, only_string)[0]


def test_a_predicate_missing_from_the_mapping_still_fails(tmp_path):
    c = copy.deepcopy(ACCEPTED)
    c["semantic_triple"]["predicate"] = "DOES_NOT_EXIST"
    ok, msgs = run(c, tmp_path)
    assert not ok and any("not in edge_constraints.yaml predicate_mapping" in m for m in msgs)


def test_a_malformed_spec_stops_the_validator_with_exit_2(monkeypatch, capsys):
    bad = edges_with(BAD={"biolink_predicate": "biolink:affects", "typo_qualifier": "x"})
    real_load = yaml.safe_load
    monkeypatch.setattr(cv.yaml, "safe_load", lambda text: bad if "predicate_mapping" in text else real_load(text))
    assert cv.main() == 2
    assert "unknown key" in capsys.readouterr().err


# ============================================================ ASSOCIATED_WITH per status
def retired_variant(base, status, claim_id=None):
    c = copy.deepcopy(base)
    c["status"] = status
    c["semantic_triple"]["predicate"] = "ASSOCIATED_WITH"
    if claim_id:
        c["claim_id"] = claim_id
    return c


def test_associated_with_FAILS_for_accepted(tmp_path):
    ok, msgs = run(retired_variant(ACCEPTED, "accepted"), tmp_path)
    assert not ok and any("ASSOCIATED_WITH" in m and "retired" in m for m in errors_of(msgs)), msgs


def test_associated_with_FAILS_for_pending(tmp_path):
    ok, msgs = run(retired_variant(PENDING, "pending"), tmp_path)
    assert not ok and any("ASSOCIATED_WITH" in m for m in errors_of(msgs)), msgs


def test_associated_with_is_EXEMPT_for_rejected_and_silent(tmp_path):
    assert REJECTED["semantic_triple"]["predicate"] == "ASSOCIATED_WITH"
    ok, msgs = run(REJECTED, tmp_path)
    assert ok, msgs
    assert not [m for m in msgs if "ASSOCIATED_WITH" in m], msgs


@pytest.mark.parametrize("status", ["under_verification", "verified"])
def test_statuses_the_spec_does_not_name_get_the_strict_reading(tmp_path, status):
    ok, msgs = run(retired_variant(PENDING, status), tmp_path)
    assert not ok and any("ASSOCIATED_WITH" in m for m in errors_of(msgs)), (status, msgs)


def test_every_other_retired_predicate_without_a_behaviour_block_is_a_plain_failure(tmp_path):
    c = copy.deepcopy(ACCEPTED)
    c["semantic_triple"]["predicate"] = "ABOUT"
    ok, msgs = run(c, tmp_path)
    assert not ok and any("ABOUT" in m for m in errors_of(msgs))


def spec_with_retired(**fields):
    e = copy.deepcopy(EDGES)
    e["retired_edges"]["ASSOCIATED_WITH"] = {"retired_in": "v2.0", **fields}
    return e


def test_the_old_transitional_rule_is_kept_for_entries_without_a_behaviour_block(tmp_path):
    e = spec_with_retired(transitional=True)
    ok, msgs = run(retired_variant(ACCEPTED, "accepted"), tmp_path, e)
    assert ok and any(m.startswith("WARN:") and "ASSOCIATED_WITH" in m for m in msgs), msgs
    ok, msgs = run(retired_variant(ACCEPTED, "accepted"), tmp_path, spec_with_retired(transitional=False))
    assert not ok


def test_the_behaviour_block_drives_the_outcome(tmp_path):
    warn = spec_with_retired(validator_behaviour={"accepted": "WARN", "pending": "EXEMPT", "rejected": "FAIL"})
    ok, msgs = run(retired_variant(ACCEPTED, "accepted"), tmp_path, warn)
    assert ok and any(m.startswith("WARN:") for m in msgs)
    ok, msgs = run(retired_variant(PENDING, "pending"), tmp_path, warn)
    assert ok and not [m for m in msgs if "ASSOCIATED_WITH" in m]
    ok, msgs = run(REJECTED, tmp_path, warn)
    assert not ok


def test_an_unknown_behaviour_value_is_a_spec_error_not_a_pass(tmp_path):
    with pytest.raises(cv.SpecError):
        run(REJECTED, tmp_path, spec_with_retired(validator_behaviour={"rejected": "IGNORE"}))


def test_behaviour_values_are_case_insensitive(tmp_path):
    e = spec_with_retired(validator_behaviour={"rejected": "exempt"})
    assert run(REJECTED, tmp_path, e)[0]


# ================================================================= the corpus must not regress
# Floors, not exact counts: a new repository starts with no claims, and pending can drain to 0 as claims are curated.
EXPECTED_AT_LEAST = {"accepted": 0, "pending": 0, "secondary": 0, "rejected": 0}


def test_whole_corpus_still_has_zero_failures_and_the_expected_counts(tmp_path):
    seen = {}
    failures = []
    for folder in EXPECTED_AT_LEAST:
        files = sorted((REPO / "claims" / folder).glob("*.json"))
        seen[folder] = len(files)
        for f in files:
            ok, msgs = cv.validate_file(f, SCHEMA, CONTRACT, RUBRIC, EDGES)
            if not ok:
                failures.append((f.name, errors_of(msgs)))
    assert all(seen[k] >= n for k, n in EXPECTED_AT_LEAST.items()), seen
    assert failures == []


def test_any_claim_carrying_result_polarity_uses_valid_schema_enum():
    """Every corpus claim carrying result_polarity uses a valid schema enum value."""
    allowed = set(SCHEMA["properties"]["semantic_triple"]["properties"]["result_polarity"]["enum"])
    assert allowed
    for f in corpus_files():
        claim = json.loads(f.read_text())
        triple = claim.get("semantic_triple")
        if triple and "result_polarity" in triple:
            val = triple["result_polarity"]
            assert isinstance(val, str) and val in allowed, (f.name, val)
            assert cv.claim_polarity(claim) == val, f.name


def test_the_totals_line_is_still_last(capsys, monkeypatch, tmp_path):
    """Scheduled health checks publish `tail -1` of the validator log."""
    total = seed_corpus(cv, monkeypatch, tmp_path)
    assert cv.main() == 0
    assert capsys.readouterr().out.strip().splitlines()[-1] == f"{total} passed, 0 failed"


# ======================================================================= bmt check
class FakeBiolink:
    """The three answers BmtBiolink gives, from small tables, so these tests need no network."""
    PREDICATES = {"biolink:has_gene_product", "biolink:affects", "biolink:causes", "biolink:treats",
                  "biolink:physically_interacts_with",
                  "biolink:beneficial_in_models_for", "biolink:gene_associated_with_condition",
                  "biolink:has_phenotype", "biolink:located_in", "biolink:orthologous_to",
                  "biolink:expressed_in", "biolink:participates_in", "biolink:interacts_with",
                  "biolink:part_of", "biolink:subclass_of", "biolink:related_to"}
    SLOTS = {"qualified predicate": None,
             "object aspect qualifier": ["activity", "abundance", "expression"],
             "object direction qualifier": ["increased", "upregulated", "decreased", "downregulated"]}

    def __init__(self, version="4.4.4", extra_predicates=()):
        self._v = version
        self.PREDICATES = self.PREDICATES | set(extra_predicates)

    def version(self):
        return self._v

    def is_predicate(self, curie):
        return curie in self.PREDICATES

    def slot_range(self, slot):
        return (slot in self.SLOTS), self.SLOTS.get(slot)


class Everything(FakeBiolink):
    """Resolves every predicate in the spec, so a test can isolate one problem."""
    def __init__(self, edges, **kw):
        names = {cv.normalize_predicate_mapping(edges)[k]["biolink_predicate"] for k in edges["predicate_mapping"]}
        super().__init__(extra_predicates=names, **kw)


def test_the_real_spec_passes_against_the_fake_model():
    assert cbm.check_mappings(EDGES, Everything(EDGES)) == []


V20 = {"ENCODES": "biolink:encodes", "ACTIVATES": "biolink:activates",
       "INHIBITS": "biolink:inhibits", "TARGETS": "biolink:targets"}


def test_the_four_v20_mappings_would_have_been_caught():
    old = copy.deepcopy(EDGES)
    for edge, bad in V20.items():
        old["predicate_mapping"][edge] = bad
        old["edge_types"][edge]["biolink_predicate"] = bad
        old["edge_types"][edge].pop("qualifier_slots", None)
    problems = cbm.check_mappings(old, Everything(EDGES))
    assert {p.split("]")[0].split("[")[1] for p in problems if "is not a Biolink predicate" in p} == set(V20)


def test_a_bad_qualifier_value_is_caught():
    for key, bad in (("object_aspect_qualifier", "activty"), ("object_direction_qualifier", "up")):
        e = copy.deepcopy(EDGES)
        e["predicate_mapping"]["ACTIVATES"][key] = bad
        e["edge_types"]["ACTIVATES"]["qualifier_slots"][key] = bad
        problems = cbm.check_mappings(e, Everything(e))
        assert len(problems) == 1 and key in problems[0] and repr(bad) in problems[0], problems


def test_a_qualified_predicate_that_is_not_a_predicate_is_caught():
    e = copy.deepcopy(EDGES)
    e["predicate_mapping"]["ACTIVATES"]["qualified_predicate"] = "biolink:causez"
    e["edge_types"]["ACTIVATES"]["qualifier_slots"]["qualified_predicate"] = "biolink:causez"
    problems = cbm.check_mappings(e, Everything(e))
    assert len(problems) == 1 and "qualified_predicate biolink:causez is not a Biolink predicate" in problems[0]


def test_a_qualifier_slot_that_biolink_does_not_have_is_caught():
    class NoAspect(Everything):
        SLOTS = {k: v for k, v in FakeBiolink.SLOTS.items() if k != "object aspect qualifier"}
    problems = cbm.check_mappings(EDGES, NoAspect(EDGES))
    assert any("object_aspect_qualifier is not a Biolink slot" in p for p in problems), problems


def test_malformed_entries_are_reported_not_raised():
    e = edges_with(BAD={"biolink_predicate": "biolink:affects", "oops": "x"})
    assert any("unknown key" in p for p in cbm.check_mappings(e, FakeBiolink()))


def test_edge_types_and_predicate_mapping_must_agree():
    e = copy.deepcopy(EDGES)
    e["edge_types"]["TREATS"]["biolink_predicate"] = "biolink:related_to"
    e["edge_types"]["INHIBITS"]["qualifier_slots"]["object_direction_qualifier"] = "increased"   # drift
    del e["edge_types"]["ACTIVATES"]["qualifier_slots"]
    problems = cbm.check_mappings(e, Everything(EDGES))
    assert any(p.startswith("TREATS:") for p in problems)
    assert any(p.startswith("INHIBITS:") and "qualifier_slots" in p for p in problems)
    assert any(p.startswith("ACTIVATES:") and "qualifier_slots" in p for p in problems)
    e2 = copy.deepcopy(EDGES)
    del e2["edge_types"]["TREATS"]
    assert any("no matching entry in edge_types" in p for p in cbm.check_mappings(e2, Everything(EDGES)))


def test_an_edge_type_whose_mapping_was_removed_is_caught():
    e = copy.deepcopy(EDGES)
    del e["predicate_mapping"]["TREATS"]
    problems = cbm.check_mappings(e, Everything(EDGES))
    assert problems == ["edge_types[TREATS]: has biolink_predicate 'biolink:treats' but no entry in predicate_mapping"]


def test_structural_edge_types_with_a_null_predicate_need_no_mapping():
    nulls = [k for k, v in EDGES["edge_types"].items() if not v.get("biolink_predicate")]
    assert nulls, "the spec has no structural edge types to exercise this"
    assert not set(nulls) & set(EDGES["predicate_mapping"])
    assert cbm.check_mappings(EDGES, Everything(EDGES)) == []


def write_spec(tmp_path, edges):
    p = tmp_path / "edge_constraints.yaml"
    p.write_text(yaml.safe_dump(edges))
    return str(p)


def test_main_exit_codes_and_messages(tmp_path, capsys):
    assert cbm.main(["--edge-constraints", write_spec(tmp_path, EDGES)], biolink=Everything(EDGES)) == 0
    out = capsys.readouterr().out
    assert f"OK, all {len(EDGES['predicate_mapping'])} mappings resolve (Biolink Model 4.4.4)" in out

    broken = copy.deepcopy(EDGES)
    broken["predicate_mapping"]["ENCODES"] = "biolink:encodes"
    broken["edge_types"]["ENCODES"]["biolink_predicate"] = "biolink:encodes"
    assert cbm.main(["--edge-constraints", write_spec(tmp_path, broken)], biolink=FakeBiolink()) == 1
    out = capsys.readouterr().out
    assert "FAIL  predicate_mapping[ENCODES]" in out and out.strip().splitlines()[-1].startswith("Biolink mapping check: ")


def test_expected_version_is_enforced(tmp_path, capsys):
    spec = write_spec(tmp_path, EDGES)
    assert cbm.main(["--edge-constraints", spec, "--expect-version", "4.4.4"], biolink=Everything(EDGES)) == 0
    assert cbm.main(["--edge-constraints", spec, "--expect-version", "4.4.4"], biolink=Everything(EDGES, version="4.5.0")) == 1
    assert "expected 4.4.4" in capsys.readouterr().out


def test_cannot_run_is_exit_2_never_ok(tmp_path, capsys):
    class Boom(FakeBiolink):
        def version(self):
            raise ConnectionError("no network")
    assert cbm.main(["--edge-constraints", write_spec(tmp_path, EDGES)], biolink=Boom()) == 2
    cap = capsys.readouterr()
    assert "ConnectionError" in cap.err and cap.out.strip().endswith("could not run")
    assert cbm.main(["--edge-constraints", str(tmp_path / "missing.yaml")], biolink=FakeBiolink()) == 2


@pytest.fixture(scope="module")
def live_bmt():
    if os.environ.get("KHEPRI_LIVE_TESTS") != "1":
        pytest.skip("network test: set KHEPRI_LIVE_TESTS=1 to run it")
    try:
        return cbm.BmtBiolink()
    except Exception as e:  # no network, or bmt not installed
        pytest.skip(f"bmt could not load the Biolink Model: {type(e).__name__}")


def test_live_bmt_accepts_the_real_spec_at_the_pinned_version(live_bmt):
    assert live_bmt.version() == "4.4.4"
    assert cbm.check_mappings(EDGES, live_bmt) == []
    assert live_bmt.slot_range("object direction qualifier") == (True, ["increased", "upregulated", "decreased", "downregulated"])
    assert not live_bmt.is_predicate("biolink:encodes")           # the v2.0 mistake


def test_live_bmt_catches_the_four_v2_0_mappings(live_bmt):
    old = copy.deepcopy(EDGES)
    for edge, bad in V20.items():
        old["predicate_mapping"][edge] = bad
        old["edge_types"][edge]["biolink_predicate"] = bad
        old["edge_types"][edge].pop("qualifier_slots", None)
    problems = cbm.check_mappings(old, live_bmt)
    bad = {p.split("]")[0].split("[")[1] for p in problems if "is not a Biolink predicate" in p}
    assert bad == set(V20)
