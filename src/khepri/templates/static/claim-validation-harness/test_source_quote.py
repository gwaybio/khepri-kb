"""Tests for the source_quote requirement in claim_validator.py.

Run:  uv run --extra dev pytest scientific-governance -q

The rule lives in claim_contract.yaml (`source_quote:`): new claims (the `extracted` event's date on or
after `required_from`) must carry a sane verbatim quote; earlier claims may omit it.
"""
import copy
import json
from datetime import date, timedelta

import pytest

import claim_validator as cv  # pytest puts this directory on sys.path
from harness_fixtures import CURATOR, EXTRACTOR, REPO, load_fixture, seed_corpus

SCHEMA, CONTRACT, RUBRIC, EDGES = cv.load_specs()
CUTOFF = CONTRACT["source_quote"]["required_from"]
CUTOFF_D = date.fromisoformat(CUTOFF)
BEFORE = (CUTOFF_D - timedelta(days=1)).isoformat()
AFTER = (CUTOFF_D + timedelta(days=30)).isoformat()
GOOD_QUOTE = "In vitro, purified BRCA1 protein bound BARD1 through its amino-terminal RING domain."


def base_claim(extraction_date, **overrides):
    """A fully valid accepted claim (the fixture) with the fields under test replaced."""
    claim = copy.deepcopy(load_fixture("accepted_encodes.json"))
    claim.pop("source_quote", None)
    # the `extracted` event carries the extraction date; the accepted event is dated after any date used here
    claim["curation_history"] = [{"event": "extracted", "date": extraction_date, "agent": EXTRACTOR},
                                 {"event": "accepted", "date": "2099-01-01", "agent": CURATOR}]
    claim.update(overrides)
    return claim


def run(claim, tmp_path):
    p = tmp_path / "claim.json"
    p.write_text(json.dumps(claim))
    return cv.validate_file(p, SCHEMA, CONTRACT, RUBRIC, EDGES)


def quote_errors(messages):
    return [m for m in messages if "source_quote" in m and not m.startswith("WARN:")]


def test_baseline_fixture_is_otherwise_valid(tmp_path):
    ok, msgs = run(base_claim(BEFORE, source_quote=GOOD_QUOTE), tmp_path)
    assert ok and not msgs, msgs


# ---- new claims: quote required -------------------------------------------------------
@pytest.mark.parametrize("missing", [None, "", "   ", "\n\t "])
def test_new_claim_without_usable_quote_fails(tmp_path, missing):
    ok, msgs = run(base_claim(AFTER, source_quote=missing), tmp_path)
    assert not ok
    assert quote_errors(msgs), msgs
    assert CUTOFF in quote_errors(msgs)[0]


def test_new_claim_with_key_absent_fails(tmp_path):
    ok, msgs = run(base_claim(AFTER), tmp_path)  # source_quote key not present at all
    assert not ok and quote_errors(msgs)


def test_new_claim_with_good_quote_passes(tmp_path):
    ok, msgs = run(base_claim(AFTER, source_quote=GOOD_QUOTE), tmp_path)
    assert ok, msgs
    assert not quote_errors(msgs)


def test_cutoff_day_itself_is_required_day_before_is_not(tmp_path):
    ok_on, msgs_on = run(base_claim(CUTOFF), tmp_path)
    ok_before, msgs_before = run(base_claim(BEFORE), tmp_path)
    assert not ok_on and quote_errors(msgs_on)
    assert ok_before and not quote_errors(msgs_before)
    assert any(m.startswith("WARN:") and "source_quote" in m for m in msgs_before)


def test_non_string_quote_is_rejected_by_schema(tmp_path):
    ok, msgs = run(base_claim(AFTER, source_quote=123), tmp_path)
    assert not ok
    assert any(m.startswith("Schema:") and "not of type" in m for m in msgs), msgs


def test_overlong_quote_still_rejected_by_schema(tmp_path):
    ok, msgs = run(base_claim(AFTER, source_quote="x" * 1001), tmp_path)
    assert not ok
    assert any(m.startswith("Schema:") and "too long" in m for m in msgs), msgs
    assert not quote_errors(msgs)  # schema failure short-circuits the contract checks


# ---- sanity checks -------------------------------------------------------------------
def test_too_short_quote_fails(tmp_path):
    ok, msgs = run(base_claim(AFTER, source_quote="BRCA1 binds BARD1."), tmp_path)
    assert not ok
    assert any("characters" in m for m in quote_errors(msgs)), msgs


def test_whitespace_padding_does_not_satisfy_min_length(tmp_path):
    ok, msgs = run(base_claim(AFTER, source_quote="   short   " + " " * 40), tmp_path)
    assert not ok and quote_errors(msgs)


@pytest.mark.parametrize("variant", [
    lambda t: t,                         # exact copy
    lambda t: t.upper(),                 # different case
    lambda t: "  " + t + "  ",           # padded
    lambda t: t.replace(" ", "  "),      # doubled spaces
    lambda t: t + ".",                   # added final period
    lambda t: t.rstrip(".") if t.endswith(".") else t,
])
def test_quote_equal_to_claim_text_fails(tmp_path, variant):
    base = base_claim(AFTER)
    base["source_quote"] = variant(base["claim_text"])
    ok, msgs = run(base, tmp_path)
    assert not ok
    assert any("identical to claim_text" in m for m in quote_errors(msgs)), msgs


def test_quote_that_merely_contains_claim_text_is_allowed(tmp_path):
    base = base_claim(AFTER)
    base["source_quote"] = "Importantly, " + base["claim_text"] + " (Figure 2)."
    ok, msgs = run(base, tmp_path)
    assert ok, msgs


def test_sanity_checks_also_apply_to_a_legacy_claim_that_supplies_a_quote(tmp_path):
    base = base_claim(BEFORE)
    base["source_quote"] = base["claim_text"]
    ok, msgs = run(base, tmp_path)
    assert not ok and quote_errors(msgs)


# ---- legacy claims -------------------------------------------------------------------
@pytest.mark.parametrize("value", [None, "", "   "])
def test_legacy_claim_without_quote_passes_with_a_warning(tmp_path, value):
    ok, msgs = run(base_claim(BEFORE, source_quote=value), tmp_path)
    assert ok, msgs                       # a legacy claim must never FAIL
    assert len(msgs) == 1 and msgs[0].startswith("WARN:") and CUTOFF in msgs[0], msgs


def test_legacy_claim_with_key_absent_passes_with_a_warning(tmp_path):
    ok, msgs = run(base_claim(BEFORE), tmp_path)
    assert ok and len(msgs) == 1 and msgs[0].startswith("WARN:")


def test_validator_last_line_is_the_totals_line(capsys, monkeypatch, tmp_path):
    """Scheduled health checks publish `tail -1` of the validator log as the result."""
    seed_corpus(cv, monkeypatch, tmp_path)
    cv.main()
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert "passed" in last and last.endswith("failed"), last


def test_legacy_claim_with_good_quote_passes(tmp_path):
    ok, msgs = run(base_claim(BEFORE, source_quote=GOOD_QUOTE), tmp_path)
    assert ok, msgs


# ---- a malformed extracted date must never be a way to dodge the requirement ----------
# The schema's date pattern catches most of these; the calendar-invalid ones reach the validator.
MALFORMED_DATES = [" 2026-12-02", "2026-12-02 ", "\t2026-12-02", "20261202", "2026-12-2",
                   "12/02/2026", "2026-13-45", "2026-02-30", "2026-12-02T10:00:00", "", "tomorrow"]


@pytest.mark.parametrize("bad", MALFORMED_DATES)
def test_malformed_extraction_date_without_quote_fails(tmp_path, bad):
    ok, msgs = run(base_claim(bad), tmp_path)
    assert not ok, f"{bad!r} was accepted as a legacy claim: {msgs}"
    assert not any(m.startswith("WARN:") and "legacy" in m for m in msgs), msgs


@pytest.mark.parametrize("bad", MALFORMED_DATES)
def test_malformed_extraction_date_is_reported_even_with_a_good_quote(tmp_path, bad):
    ok, msgs = run(base_claim(bad, source_quote=GOOD_QUOTE), tmp_path)
    assert not ok
    assert any(m.startswith("Schema:") or ("curation_history" in m and "YYYY-MM-DD" in m) for m in msgs), msgs


@pytest.mark.parametrize("bad", ["2026-13-45", "2026-02-30"])
def test_a_calendar_invalid_extracted_date_is_reported_by_the_history_check_and_counts_as_new(bad):
    claim = base_claim(bad, source_quote=GOOD_QUOTE)
    assert cv.source_quote_required(claim, CONTRACT)
    assert any("real YYYY-MM-DD" in m for m in cv.validate_dates(claim)), bad


def test_the_reported_bypass_leading_space_after_cutoff(tmp_path):
    """' 2026-12-02' sorts before '2026-12-01' as a string, so it used to pass as legacy."""
    ok, msgs = run(base_claim(" " + AFTER), tmp_path)
    assert not ok and (quote_errors(msgs) or any(m.startswith("Schema:") for m in msgs)), msgs
    assert cv.source_quote_required(base_claim(" " + AFTER), CONTRACT)


@pytest.mark.parametrize("bad", [None, 20261202, ["2026-12-02"], {"d": 1}])
def test_non_string_extraction_date_is_treated_as_new(bad):
    claim = base_claim(AFTER)
    claim["curation_history"][0]["date"] = bad
    assert cv.source_quote_required(claim, CONTRACT)
    assert quote_errors(cv.validate_source_quote(claim, CONTRACT))


def test_valid_dates_around_the_cutoff_are_unchanged(tmp_path):
    assert cv.source_quote_required(base_claim(CUTOFF), CONTRACT)
    assert cv.source_quote_required(base_claim(AFTER), CONTRACT)
    assert not cv.source_quote_required(base_claim(BEFORE), CONTRACT)
    assert not cv.source_quote_required(base_claim((CUTOFF_D - timedelta(days=14)).isoformat()), CONTRACT)


@pytest.mark.parametrize("cutoff", ["soon", "", " 2026-12-01", "20261201", "2026-13-01", None])
def test_malformed_cutoff_in_the_contract_is_a_loud_error(cutoff):
    broken = copy.deepcopy(CONTRACT)
    broken["source_quote"]["required_from"] = cutoff
    with pytest.raises(ValueError, match="required_from"):
        cv.source_quote_required(base_claim(AFTER), broken)


@pytest.mark.parametrize("quote", [None, "", GOOD_QUOTE])
@pytest.mark.parametrize("extraction", [BEFORE, AFTER])
def test_malformed_cutoff_raises_through_validate_file_whether_or_not_a_quote_is_present(
        tmp_path, quote, extraction):
    """A config typo must not hide behind claims that happen to carry a valid quote."""
    broken = copy.deepcopy(CONTRACT)
    broken["source_quote"]["required_from"] = "soon"
    p = tmp_path / "claim.json"
    p.write_text(json.dumps(base_claim(extraction, source_quote=quote)))
    with pytest.raises(ValueError, match="required_from"):
        cv.validate_file(p, SCHEMA, broken, RUBRIC, EDGES)


# ---- the cutoff is data, not code ----------------------------------------------------
def test_cutoff_comes_from_the_contract_file():
    later = copy.deepcopy(CONTRACT)
    later["source_quote"]["required_from"] = "2999-01-01"
    claim = base_claim(AFTER)
    assert cv.source_quote_required(claim, CONTRACT)
    assert not cv.source_quote_required(claim, later)
    # not required under the later cutoff: a missing quote is only a WARN, never an error
    assert all(m.startswith("WARN:") for m in cv.validate_source_quote(claim, later))


def test_contract_without_the_section_changes_nothing():
    stripped = {k: v for k, v in CONTRACT.items() if k != "source_quote"}
    assert cv.validate_source_quote(base_claim(AFTER), stripped) == []


def test_a_missing_extracted_event_is_treated_as_new_when_called_directly():
    claim = base_claim(AFTER)
    del claim["curation_history"]
    assert cv.source_quote_required(claim, CONTRACT)


# ---- the real repository -------------------------------------------------------------
def test_every_existing_claim_still_validates():
    failures = []
    for d in ("pending", "accepted", "rejected"):
        for p in sorted((REPO / "claims" / d).glob("*.json")):
            ok, msgs = cv.validate_file(p, SCHEMA, CONTRACT, RUBRIC, EDGES)
            if not ok:
                failures.append((p.name, msgs))
    assert not failures, failures


def test_all_existing_claims_predate_the_cutoff():
    """If this fails, someone extracted claims after the cutoff: they need a source_quote."""
    late = []
    for p in (REPO / "claims").glob("*/*.json"):
        c = json.loads(p.read_text())
        if cv.source_quote_required(c, CONTRACT) and not c.get("source_quote"):
            late.append(p.name)
    assert not late, late
